# Radiant

Task runner using Claude Agent SDK. Instead of a human guiding an AI through a task, the AI guides AI through the tasks reducing the amount of manual intervention that is required in intermediate steps.

## Architecture

Planner receives a task from the user, plans the work and creates prompts for workers to complete the task, and then scrutinizes the result before user can manually intervene. Planning stage requires approval and AI can ask clarifying questions or user can intervene at this stage.

Radiant processes tasks through four phases:

1. **Planning** - Understand the request, explore the codebase, create implementation plan with subtasks
2. **Implementation** - Workers execute subtasks sequentially, fixing failures if needed
3. **Testing** - Run tests and verify the implementation works correctly
4. **Review** - Review completed work and provide final summary

The planning stage requires user approval. AI can ask clarifying questions, or the user can provide feedback to revise the plan.

### Components

- **API Server** (`radiant/api.py`) - FastAPI REST API for task CRUD
- **Planner** (`radiant/planner.py`) - Background loop that advances tasks through phases
- **Database** (`radiant/db.py`) - SQLite with SQLAlchemy for task persistence
- **TUI** (`radiant-tui/`) - Rust terminal UI built with ratatui

## Task Flow

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              USER INTERACTION                               │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│  CLI: radiant ask "question"  ──►  POST /tasks  ──►  db.create_task()       │
│                                                      (status=running,       │
│                                                       phase=planning)       │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                           PLANNER LOOP (every 5s)                           │
│  ┌────────────────────────────────────────────────────────────────────────┐ │
│  │  db.get_tasks_needing_attention()                                      │ │
│  │  Returns: status=running AND pending_question IS NULL                  │ │
│  │                                                                        │ │
│  │  For root tasks: all matching tasks                                    │ │
│  │  For subtasks: only lowest-order incomplete subtask per parent         │ │
│  └────────────────────────────────────────────────────────────────────────┘ │
│                                    │                                        │
│                                    ▼                                        │
│  ┌────────────────────────────────────────────────────────────────────────┐ │
│  │  For each task: _advance_task(task)                                    │ │
│  │    1. Check for running subtasks → skip parent if any running          │ │
│  │    2. _build_prompt(task) based on task.phase or parent_id             │ │
│  │    3. Call Claude via ClaudeSDKClient with prompt + MCP tools          │ │
│  │    4. _process_messages() → _handle_tool_call()                        │ │
│  └────────────────────────────────────────────────────────────────────────┘ │
└─────────────────────────────────────────────────────────────────────────────┘
```

## Phase Transitions

```
                              ROOT TASK PHASES
                              ════════════════

    ┌──────────┐     submit_plan()    ┌─────────────────┐
    │ PLANNING │ ───────────────────► │ WAITING (plan)  │
    └──────────┘                      └─────────────────┘
         │                                    │
         │ (if plan exists)                   │ user sends "approve"
         │                                    ▼
         │                            ┌──────────────┐
         └───────────────────────────►│   PLANNING   │ (with plan)
                                      └──────────────┘
                                            │
                                            │ set_phase("implementation")
                                            ▼
                                     ┌────────────────┐
                                     │ IMPLEMENTATION │ ◄─────────────┐
                                     └────────────────┘               │
                                            │                         │
                                            │ delegate_task() x N     │
                                            │ (creates subtasks       │
                                            │  with order 1,2,3...)   │
                                            │                         │
                                            │ set_phase("testing")    │
                                            ▼                         │
                                      ┌───────────┐                   │
                                      │  TESTING  │                   │
                                      └───────────┘                   │
                                            │                         │
                      ┌─────────────────────┴─────────────────────┐   │
                      │                                           │   │
                      ▼ tests fail                                ▼   │
               set_phase("implementation")                  set_phase("review")
                      │                                           │
                      └───────────────────────────────────────────┘
                                                                  │
                                                                  ▼
                                                           ┌──────────┐
                                                           │  REVIEW  │
                                                           └──────────┘
                                                                  │
                                                                  │ respond_to_user()
                                                                  ▼
                                                           ┌───────────┐
                                                           │ COMPLETED │
                                                           └───────────┘


                              SUBTASK EXECUTION
                              ═════════════════

    Subtasks have parent_id set and phase=None.
    They get a worker prompt (not phase-based prompts).

    ┌─────────────┐     task_complete()     ┌───────────┐
    │   RUNNING   │ ──────────────────────► │ COMPLETED │
    └─────────────┘                         └───────────┘
          │
          │ task_error()
          ▼
    ┌───────────┐
    │  FAILED   │ (status=completed with error set)
    └───────────┘

    Subtasks run sequentially by order field.
    Only the lowest-order incomplete subtask runs at a time.
```

## MCP Tools

Custom tools provided to Claude via in-process MCP server:

| Tool | Description | Effect |
|------|-------------|--------|
| `submit_plan` | Submit implementation plan for approval | Sets `plan`, `status=waiting_for_input`, `pending_question` |
| `delegate_task` | Create a subtask with order | Creates child task with `parent_id`, `order` |
| `set_phase` | Move to a new phase | Updates `phase`, appends to `review_notes` |
| `ask_user` | Ask user a clarifying question | Sets `status=waiting_for_input`, `pending_question` |
| `respond_to_user` | Complete task with final response | Sets `status=completed`, `result` |
| `task_complete` | Mark subtask as complete | Sets `status=completed`, `result` |
| `task_error` | Mark subtask as failed | Sets `status=completed`, `error`, `result` |

## Environment Variables

Radiant supports multiple LLM providers and allows configuring different models for planner and worker agents.

### Provider Configuration

| Variable | Description | Default |
|----------|-------------|---------|
| `RADIANT_PROVIDER` | LLM provider to use: `claude` or `openrouter` | `claude` |
| `RADIANT_PLANNER_MODEL` | Model for the planner agent | Provider default |
| `RADIANT_WORKER_MODEL` | Model for worker agents | Provider default |

### OpenRouter Configuration

When using `RADIANT_PROVIDER=openrouter`:

| Variable | Description | Required |
|----------|-------------|----------|
| `OPENROUTER_API_KEY` | Your OpenRouter API key | Yes |
| `OPENROUTER_MODEL` | Default model if planner/worker models not set | No (defaults to `anthropic/claude-sonnet-4`) |

### Example: Using OpenRouter with different models

```bash
export RADIANT_PROVIDER=openrouter
export OPENROUTER_API_KEY=sk-or-...
export RADIANT_PLANNER_MODEL=anthropic/claude-sonnet-4
export RADIANT_WORKER_MODEL=anthropic/claude-3.5-haiku
radiant server --repo /path/to/repo
```

### Example: Using Claude SDK with different models

```bash
export RADIANT_PLANNER_MODEL=claude-opus-4-5-20250514
export RADIANT_WORKER_MODEL=claude-sonnet-4-20250514
radiant server --repo /path/to/repo
```

## Usage

### Start the server
```bash
cd /Users/calumrussell/Dev/radiant
source venv/bin/activate
radiant server
```

### Start the TUI
```bash
cd /Users/calumrussell/Dev/radiant/radiant-tui
cargo run
```

### CLI commands
```bash
radiant ask "your question"     # Create a task
radiant tasks                   # List all tasks
radiant status <task_id>        # Get task details
radiant message <task_id> "msg" # Send message/approval
radiant watch <task_id>         # Watch task progress
```

## Project Configuration

Radiant loads project-specific context from `.radiant/` directory in your repository. This allows you to provide custom instructions for each phase.

Phase-specific instructions are appended to the default prompts, giving the AI project-specific context while retaining standard behavior.

### Directory Structure

```
.radiant/
├── context.md           # General project context (optional)
└── phases/
    ├── planning.md      # Instructions for planning phase
    ├── implementation.md # Instructions for implementation phase
    ├── testing.md       # Instructions for testing phase
    └── review.md        # Instructions for review phase
```

### Example: testing.md

```markdown
## Testing Environment
- Run tests with `pytest tests/ -v`
- Integration tests require Docker: `docker compose up -d test-db`
- Set `TEST_ENV=true` before running

## Test Coverage
- Maintain minimum 80% coverage
- Run `pytest --cov=src --cov-fail-under=80`
```

