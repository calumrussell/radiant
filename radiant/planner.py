import asyncio
import threading
import time
from claude_agent_sdk import (
    query,
    tool,
    create_sdk_mcp_server,
    ClaudeAgentOptions,
)
from .db import Database, TaskStatus, Phase
from .context import ProjectContext


# Define MCP tools for task management

@tool("submit_plan", "Submit an implementation plan with subtasks for user approval", {
    "summary": str,
    "subtasks": list,  # List of {description, files_to_read, files_to_modify, order}
})
async def submit_plan(args):
    """Submit plan and wait for user approval."""
    subtask_count = len(args.get('subtasks', []))
    return {"content": [{"type": "text", "text": f"Plan submitted with {subtask_count} subtasks: {args['summary'][:100]}..."}]}


@tool("delegate_task", "Create a subtask and assign it to a worker", {
    "task_description": str,
    "order": int,
})
async def delegate_task(args):
    """Create a subtask for a worker. Order determines execution sequence (lower runs first)."""
    return {"content": [{"type": "text", "text": f"Task delegated (order={args.get('order', 0)}): {args['task_description'][:100]}..."}]}


@tool("set_phase", "Move the task to a new phase", {
    "phase": str,
    "review_summary": str,
})
async def set_phase(args):
    """Change the current phase."""
    return {"content": [{"type": "text", "text": f"Phase changed to: {args['phase']}"}]}


@tool("ask_user", "Ask the user a clarifying question", {
    "question": str,
})
async def ask_user(args):
    """Ask user a question and wait for response."""
    return {"content": [{"type": "text", "text": f"Question asked: {args['question']}"}]}


@tool("respond_to_user", "Send final response and complete the task", {
    "message": str,
})
async def respond_to_user(args):
    """Complete the task with final response."""
    return {"content": [{"type": "text", "text": f"Task completed: {args['message'][:100]}..."}]}


@tool("task_complete", "Mark current subtask as complete with structured result", {
    "summary": str,
    "details": str,
})
async def task_complete(args):
    """Mark subtask as complete."""
    return {"content": [{"type": "text", "text": f"Subtask completed: {args['summary']}"}]}


@tool("task_error", "Mark current subtask as failed with structured error", {
    "error": str,
    "reason": str,
})
async def task_error(args):
    """Mark subtask as failed."""
    return {"content": [{"type": "text", "text": f"Subtask failed: {args['error']}"}]}


class Planner:
    """Single planner loop that orchestrates all task processing."""

    def __init__(self, db: Database, cwd: str, poll_interval: int = 5):
        self.db = db
        self.cwd = cwd
        self.poll_interval = poll_interval
        self._running = False
        self._thread = None
        self._current_task_id: str | None = None

        # Load project context from .radiant/ directory
        self.project_context = ProjectContext.load(cwd)

        # Create MCP server with our tools
        self.mcp_server = create_sdk_mcp_server(
            name="radiant",
            version="0.1.0",
            tools=[
                submit_plan,
                delegate_task,
                set_phase,
                ask_user,
                respond_to_user,
                task_complete,
                task_error,
            ],
        )

    def start(self):
        """Start the planner loop in a background thread."""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run_async_loop, daemon=True)
        self._thread.start()
        print(f"[radiant] Planner started in {self.cwd}")

    def stop(self):
        """Stop the planner loop."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=5)

    def _run_async_loop(self):
        """Run the async planner loop in a dedicated event loop."""
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._async_loop())
        finally:
            loop.close()

    async def _async_loop(self):
        """Main async planner loop - processes tasks through their phases."""
        while self._running:
            tasks = self.db.get_tasks_needing_attention()

            for task in tasks:
                try:
                    await self._advance_task(task)
                except ExceptionGroup as eg:
                    # Unpack ExceptionGroup to get actual errors
                    errors = [str(e) for e in eg.exceptions]
                    error_msg = "; ".join(errors)
                    print(f"[radiant] Error processing task {task.id[:8]}: {error_msg}")
                    self.db.update_task(task.id, error=error_msg)
                except Exception as e:
                    import traceback
                    tb = traceback.format_exc()
                    print(f"[radiant] Error processing task {task.id[:8]}: {e}\n{tb}")
                    self.db.update_task(task.id, error=str(e))

            await asyncio.sleep(self.poll_interval)

    def _append_phase_instructions(self, prompt: str, phase: Phase) -> str:
        """Append project-specific phase instructions if available."""
        phase_instructions = self.project_context.get_phase_instructions(phase)
        if phase_instructions:
            prompt += f"\n\n## Project-Specific {phase.value.title()} Instructions\n{phase_instructions}"
        return prompt

    def _build_prompt(self, task) -> str:
        """Build prompt based on current phase."""
        # Subtasks get a worker prompt - they do the actual work
        if task.parent_id:
            return self._build_worker_prompt(task)

        phase = task.phase or Phase.planning

        if phase == Phase.planning:
            return self._build_planning_prompt(task)
        elif phase == Phase.implementation:
            return self._build_implementation_prompt(task)
        elif phase == Phase.testing:
            return self._build_testing_prompt(task)
        elif phase == Phase.review:
            return self._build_review_prompt(task)
        elif phase == Phase.pr:
            return self._build_pr_prompt(task)
        else:
            return self._build_planning_prompt(task)

    def _build_worker_prompt(self, task) -> str:
        """Build prompt for a worker subtask - does actual implementation work."""
        prompt = f"""You are a code implementation worker. Your job is to complete a specific task.

TASK: {task.question}

**Instructions:**
- Complete this specific task using the available tools
- Do NOT delegate to other workers - you must do the work yourself
- After making changes, commit your work:
  ```bash
  git add -A
  git commit -m "subtask: <brief description of what you did>"
  ```
- When finished, call task_complete with a summary of what you did
- If you encounter an error you cannot resolve, call task_error

Focus on completing this one task well. Be thorough but efficient.
"""
        # Append project-specific instructions if available
        if self.project_context.context:
            prompt += f"\n\n## Project Context\n{self.project_context.context}"
        if self.project_context.worker:
            prompt += f"\n\n## Worker Instructions\n{self.project_context.worker}"
        return prompt

    def _build_planning_prompt(self, task) -> str:
        """Build prompt for planning phase."""
        import json
        messages = json.loads(task.messages or "[]")

        task_id_short = task.id[:8]
        prompt = f"""You are a code implementation planner. Your goal is to understand the request and create a detailed implementation plan.

TASK ID: {task_id_short}
TASK: {task.question}

**Git Worktree Setup:**
Before any work begins, create an isolated git worktree for this task:
- Worktree path: `.radiant/worktrees/{task_id_short}`
- Branch name: `radiant/{task_id_short}`
- Command: `git worktree add .radiant/worktrees/{task_id_short} -b radiant/{task_id_short}`

All subtasks must work in this worktree directory. Include this path in each subtask description.
"""

        # If there's an existing plan, include it for revision
        if task.plan:
            prompt += f"""
PREVIOUS PLAN (needs revision based on feedback):
{task.plan}
"""

        # Include conversation history if any
        if messages:
            prompt += "\nCONVERSATION HISTORY:\n"
            for msg in messages:
                role = msg.get("role", "unknown")
                content = msg.get("content", "")
                prompt += f"[{role}]: {content}\n"
            prompt += "\nPlease revise the plan based on the feedback above.\n"

        prompt += """
**Process:**
1. **Understand the request**: What exactly needs to be done?
2. **Explore the codebase**: Use your tools to find:
   - Existing patterns and conventions
   - Similar features as reference
   - Files that will need changes
   - Dependencies and architecture
3. **Design the solution**: Based on what you found, decide:
   - Which files to modify/create
   - What changes to make
   - Order of operations
4. **Create the plan**: Call submit_plan with structured subtasks

**submit_plan format:**
Call submit_plan with:
- summary: Brief description of what will be accomplished
- subtasks: Array of subtask objects, each with:
  - description: What the worker should do
  - files_to_read: Array of filepaths for context
  - files_to_modify: Array of filepaths to change
  - order: Execution order (0, 1, 2...) - lower runs first

**Example:**
```
submit_plan(
  summary="Add user order tracking feature",
  subtasks=[
    {
      "description": "Set up git worktree at .radiant/worktrees/abc12345 with branch radiant/abc12345",
      "files_to_read": [],
      "files_to_modify": [],
      "order": 0
    },
    {
      "description": "Create Order database model with fields: id, user_id, total, status, created_at. Work in .radiant/worktrees/abc12345",
      "files_to_read": [".radiant/worktrees/abc12345/src/models/user.py", ".radiant/worktrees/abc12345/src/db/base.py"],
      "files_to_modify": [".radiant/worktrees/abc12345/src/models/order.py"],
      "order": 1
    },
    {
      "description": "Create POST /orders endpoint. Work in .radiant/worktrees/abc12345",
      "files_to_read": [".radiant/worktrees/abc12345/src/api/users.py"],
      "files_to_modify": [".radiant/worktrees/abc12345/src/api/orders.py"],
      "order": 2
    }
  ]
)
```

**Good plans:**
- Every subtask has explicit file paths for reading and modifying
- File paths are absolute or relative to project root
- Workers can execute without exploring the codebase themselves

**Bad plans:**
- Vague descriptions like "update the API" without specific files
- Missing context files that workers will need to read
- Assuming workers know the codebase structure

You MUST call submit_plan when your plan is ready, or ask_user if you need clarification.
"""
        return self._append_phase_instructions(prompt, Phase.planning)

    def _build_implementation_prompt(self, task) -> str:
        """Build prompt for implementation phase - used for fixing failures or review issues."""
        subtasks = self.db.get_subtasks(task.id)

        # Separate subtasks by status
        pending_subtasks = [st for st in subtasks if st.status == TaskStatus.running]
        completed_subtasks = [st for st in subtasks if st.status == TaskStatus.completed]
        failed_subtasks = [st for st in completed_subtasks if st.error]

        prompt = f"""You are fixing implementation issues.

TASK: {task.question}

PLAN:
{task.plan or 'No plan'}

"""
        # Check if we came back from review - extract the latest review feedback
        review_feedback = None
        if task.review_notes:
            # Parse review_notes to find the most recent review -> implementation transition
            notes = task.review_notes.split("\n\n")
            for note in reversed(notes):
                if "[review -> implementation]" in note:
                    # Extract the feedback after the transition marker
                    review_feedback = note.replace("[review -> implementation]", "").strip()
                    break

        if review_feedback:
            prompt += f"""**REVIEW FEEDBACK (issues to fix):**
{review_feedback}

The review phase identified the issues above that need to be fixed. Create new subtasks using delegate_task to address each issue.

"""

        # Show failed subtasks
        if failed_subtasks:
            prompt += "**FAILED SUBTASKS (need fixing):**\n"
            for st in failed_subtasks:
                prompt += f"- {st.question}\n"
                if st.error:
                    prompt += f"  Error: {st.error}\n"
            prompt += "\n"

        # Show completed subtasks
        successful_subtasks = [st for st in completed_subtasks if not st.error]
        if successful_subtasks:
            prompt += "**COMPLETED WORK:**\n"
            for st in successful_subtasks:
                prompt += f"- {st.question}\n"
                if st.result:
                    prompt += f"  Result: {st.result[:500]}\n"
            prompt += "\n"

        if review_feedback:
            prompt += """**Instructions:**
1. Read the review feedback above carefully
2. Create new subtasks using delegate_task to fix each identified issue
3. Each subtask should address a specific problem from the review
4. When all fix subtasks are created, call set_phase("testing", "summary of fixes")

Do NOT skip creating subtasks - the issues identified in the review MUST be fixed.
"""
        else:
            prompt += """Review the failures above and create new subtasks to fix the issues using delegate_task.

When fixes are complete, call set_phase("testing", "summary of fixes").
"""
        return self._append_phase_instructions(prompt, Phase.implementation)

    def _build_testing_prompt(self, task) -> str:
        """Build prompt for testing phase."""
        subtasks = self.db.get_subtasks(task.id)

        prompt = f"""You are testing the implementation.

TASK: {task.question}

PLAN:
{task.plan or 'No plan'}

"""
        if subtasks:
            prompt += "IMPLEMENTATION RESULTS:\n"
            for st in subtasks:
                if st.status == TaskStatus.completed:
                    prompt += f"- {st.question}\n"
                    if st.result:
                        prompt += f"  Result: {st.result[:500]}\n"
                    if st.error:
                        prompt += f"  Error: {st.error}\n"
            prompt += "\n"

        prompt += """Run tests and verify the implementation works correctly.

If tests pass, call set_phase("review", "summary of test results").
If tests fail, call set_phase("implementation", "description of what needs to be fixed").
"""
        return self._append_phase_instructions(prompt, Phase.testing)

    def _build_review_prompt(self, task) -> str:
        """Build prompt for review phase."""
        subtasks = self.db.get_subtasks(task.id)

        prompt = f"""You are reviewing the completed work.

TASK: {task.question}

PLAN:
{task.plan or 'No plan'}

"""
        if subtasks:
            prompt += "ALL WORK COMPLETED:\n"
            for st in subtasks:
                if st.status == TaskStatus.completed:
                    prompt += f"- {st.question}\n"
                    if st.result:
                        prompt += f"  Result: {st.result[:500]}\n"
                    if st.error:
                        prompt += f"  Error: {st.error}\n"
            prompt += "\n"

        prompt += """**Review Checklist:**

1. **Correctness** - Does the implementation match the task requirements and plan?

2. **Completeness** - Did each subtask actually accomplish what it claimed? Check the code to verify.

3. **Files changed** - Were the correct files modified? Are there any missing or unexpected changes?

4. **Code quality** - Does the code follow project conventions? Any obvious bugs or issues?

5. **No duplication** - Does the implementation reuse existing code where appropriate? Is there any dead code or unnecessary duplication?

**After Review:**

- If issues are found, call set_phase("implementation", "description of issues to fix")
- If everything looks good, call set_phase("pr", "summary of review")
"""
        return self._append_phase_instructions(prompt, Phase.review)

    def _build_pr_prompt(self, task) -> str:
        """Build prompt for PR phase - push branch and create pull request."""
        task_id_short = task.id[:8]

        prompt = f"""You are creating a pull request for the completed work.

TASK: {task.question}

**Steps:**

1. Navigate to the worktree and commit any uncommitted changes:
   ```bash
   cd .radiant/worktrees/{task_id_short}
   git add -A
   git commit -m "Complete: {task.question[:50]}" || true
   ```

2. Push the branch to remote:
   ```bash
   git push -u origin radiant/{task_id_short}
   ```

3. Create a pull request:
   ```bash
   gh pr create --title "radiant/{task_id_short}: {task.question[:50]}" --body "## Summary

{task.question}

## Changes

[List the key changes made]

---
*Created by Radiant*"
   ```

4. Once the PR is created, call set_phase("finished", "PR created: <include PR URL>")
"""
        return self._append_phase_instructions(prompt, Phase.pr)

    async def _advance_task(self, task):
        """Call Claude to advance the task."""
        # Check if any subtasks are still running
        subtasks = self.db.get_subtasks(task.id)
        has_running = any(st.status == TaskStatus.running for st in subtasks)

        if has_running:
            return  # Wait for subtasks to finish

        # Handle finished phase - mark task complete
        if task.phase == Phase.finished:
            print(f"[radiant] Task {task.id[:8]} finished")
            self.db.update_task(
                task.id,
                status=TaskStatus.completed,
                result=task.review_notes or "Task completed",
            )
            return

        # Handle plan approval in code - check if user approved
        if task.phase == Phase.planning and task.plan:
            import json
            messages = json.loads(task.messages or "[]")

            # Check if last user message was approval
            last_user_msg = None
            for msg in reversed(messages):
                if msg.get("role") == "user":
                    last_user_msg = msg.get("content", "").strip().lower()
                    break

            if last_user_msg in ("approve", "approved", "yes", "ok", "okay", "lgtm", "looks good"):
                # User approved - create subtasks and move to testing
                print(f"[radiant] Plan approved for task {task.id[:8]}, creating subtasks")

                try:
                    plan_data = json.loads(task.plan)
                    subtasks_data = plan_data.get("subtasks", [])

                    # Handle case where subtasks is a JSON string instead of list
                    if isinstance(subtasks_data, str):
                        subtasks_data = json.loads(subtasks_data)

                    for st in subtasks_data:
                        # Build subtask description with context
                        description = st.get("description", "")
                        files_to_read = st.get("files_to_read", [])
                        files_to_modify = st.get("files_to_modify", [])
                        order = st.get("order", 0)

                        # Include file context in the subtask question
                        full_description = description
                        if files_to_read:
                            full_description += f"\n\nFiles to read for context: {', '.join(files_to_read)}"
                        if files_to_modify:
                            full_description += f"\n\nFiles to modify: {', '.join(files_to_modify)}"

                        self.db.create_task(
                            full_description,
                            parent_id=task.id,
                            phase=None,
                            order=order,
                        )
                        print(f"[radiant] Created subtask (order={order}): {description[:50]}...")

                    # Skip implementation phase, go straight to testing after workers complete
                    existing_notes = task.review_notes or ""
                    note = f"[planning -> testing] Plan approved, created {len(subtasks_data)} subtasks"
                    new_notes = (existing_notes + "\n\n" + note) if existing_notes else note
                    self.db.update_task(task.id, phase=Phase.testing, review_notes=new_notes)
                    return

                except json.JSONDecodeError:
                    print(f"[radiant] Failed to parse plan JSON, falling back to Claude")

            # User gave feedback - let Claude revise (don't return, continue to prompt)

        print(f"[radiant] Advancing task {task.id[:8]}: phase={task.phase}")

        self._current_task_id = task.id
        prompt = self._build_prompt(task)

        from claude_agent_sdk import ClaudeSDKClient

        options = ClaudeAgentOptions(
            mcp_servers={"radiant": self.mcp_server},
            # Use Claude Code's default tools plus our custom MCP tools
            tools={"type": "preset", "preset": "claude_code"},
            allowed_tools=[
                # Our custom task management tools
                "mcp__radiant__submit_plan",
                "mcp__radiant__delegate_task",
                "mcp__radiant__set_phase",
                "mcp__radiant__ask_user",
                "mcp__radiant__respond_to_user",
                "mcp__radiant__task_complete",
                "mcp__radiant__task_error",
                # Standard Claude Code tools
                "Read", "Write", "Edit", "Bash", "Glob", "Grep",
            ],
            permission_mode="bypassPermissions",
            cwd=self.cwd,
        )

        # Run Claude with our MCP tools using ClaudeSDKClient
        messages = []
        async with ClaudeSDKClient(options=options) as client:
            await client.query(prompt)
            async for message in client.receive_response():
                messages.append(message)

        # Process tool calls from the result
        self._process_messages(task, messages)

    def _process_messages(self, task, messages):
        """Process messages from Claude and update task state."""
        print(f"[radiant] Processing {len(messages)} messages")
        # Look for tool calls in the messages
        for message in messages:
            print(f"[radiant] Message type: {type(message).__name__}")
            if hasattr(message, 'content'):
                for block in message.content:
                    print(f"[radiant] Block type: {type(block).__name__}, has name: {hasattr(block, 'name')}")
                    if hasattr(block, 'name'):  # ToolUseBlock
                        print(f"[radiant] Found tool use: {block.name}, input: {getattr(block, 'input', 'NO INPUT')}")
                        self._handle_tool_call(task, block.name, getattr(block, 'input', {}))

    def _handle_tool_call(self, task, tool_name: str, args: dict):
        """Handle a tool call and update database."""
        print(f"[radiant] Tool call: {tool_name}")

        # Strip the mcp__radiant__ prefix if present
        short_name = tool_name
        if tool_name.startswith("mcp__radiant__"):
            short_name = tool_name[len("mcp__radiant__"):]

        if short_name == "submit_plan":
            import json
            summary = args.get("summary", "")
            subtasks = args.get("subtasks", [])
            # Handle case where subtasks is passed as a JSON string instead of list
            if isinstance(subtasks, str):
                try:
                    subtasks = json.loads(subtasks)
                except json.JSONDecodeError:
                    subtasks = []
            # Store plan as JSON with summary and subtasks
            plan_data = {
                "summary": summary,
                "subtasks": subtasks,
            }
            self.db.update_task(
                task.id,
                plan=json.dumps(plan_data),
                status=TaskStatus.waiting_for_input,
                pending_question="Review the plan above. Reply 'approve' to proceed or provide feedback.",
            )

        elif short_name == "delegate_task":
            description = args.get("task_description", "")
            order = args.get("order", 0)
            subtask = self.db.create_task(
                description,
                parent_id=task.id,
                phase=None,  # Subtasks don't use phases
                order=order,
            )
            print(f"[radiant] Created subtask {subtask.id[:8]} (order={order}): {description[:50]}...")

        elif short_name == "set_phase":
            phase_str = args.get("phase", "")
            review_summary = args.get("review_summary", "")
            try:
                new_phase = Phase(phase_str)
                old_phase = task.phase.value if task.phase else "none"
                note = f"[{old_phase} -> {phase_str}] {review_summary}"
                existing_notes = task.review_notes or ""
                new_notes = (existing_notes + "\n\n" + note) if existing_notes else note
                self.db.update_task(task.id, phase=new_phase, review_notes=new_notes)
                print(f"[radiant] Phase: {old_phase} -> {phase_str}")
            except ValueError:
                print(f"[radiant] Invalid phase: {phase_str}")

        elif short_name == "ask_user":
            question = args.get("question", "")
            self.db.update_task(
                task.id,
                status=TaskStatus.waiting_for_input,
                pending_question=question,
            )

        elif short_name == "respond_to_user":
            message = args.get("message", "")
            self.db.update_task(
                task.id,
                status=TaskStatus.completed,
                result=message,
            )
            print(f"[radiant] Task {task.id[:8]} completed")

        elif short_name == "task_complete":
            # Only allow on subtasks, not root tasks
            if not task.parent_id:
                print(f"[radiant] WARNING: task_complete called on root task {task.id[:8]}, ignoring. Use set_phase or respond_to_user instead.")
                return
            summary = args.get("summary", "")
            details = args.get("details", "")
            result = summary
            if details:
                result += f"\n\nDetails: {details}"
            self.db.update_task(
                task.id,
                status=TaskStatus.completed,
                result=result,
            )

        elif short_name == "task_error":
            # Only allow on subtasks, not root tasks
            if not task.parent_id:
                print(f"[radiant] WARNING: task_error called on root task {task.id[:8]}, ignoring. Use set_phase or respond_to_user instead.")
                return
            error = args.get("error", "")
            reason = args.get("reason", "")
            self.db.update_task(
                task.id,
                status=TaskStatus.completed,
                error=f"{error}\nReason: {reason}",
                result=f"Task failed: {error}",
            )
