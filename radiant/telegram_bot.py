"""
Telegram bot interface for Radiant.

Provides feature-equivalent functionality to the TUI/CLI through Telegram.
"""

import asyncio
import logging
import os
from typing import Optional

import httpx
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

logger = logging.getLogger(__name__)


def status_emoji(status: str) -> str:
    """Return emoji for task status."""
    return {
        "running": "⏳",
        "waiting_for_input": "❓",
        "completed": "✅",
    }.get(status, "•")


def phase_emoji(phase: str) -> str:
    """Return emoji for task phase."""
    return {
        "planning": "📋",
        "implementation": "🔨",
        "testing": "🧪",
        "review": "👀",
        "pr": "🚀",
        "finished": "✅",
    }.get(phase or "", "")


def truncate(s: str, max_len: int) -> str:
    """Truncate string with ellipsis."""
    if not s:
        return ""
    if len(s) <= max_len:
        return s
    return s[: max_len - 3] + "..."


def escape_markdown(text: str) -> str:
    """Escape special characters for Telegram MarkdownV2."""
    special_chars = ['_', '*', '[', ']', '(', ')', '~', '`', '>', '#', '+', '-', '=', '|', '{', '}', '.', '!']
    for char in special_chars:
        text = text.replace(char, f'\\{char}')
    return text


class RadiantTelegramBot:
    """Telegram bot for interacting with Radiant."""

    def __init__(self, token: str, api_url: str = "http://localhost:8080"):
        self.token = token
        self.api_url = api_url
        self.application: Optional[Application] = None
        # Track which task each user is currently viewing/interacting with
        self.user_context: dict[int, dict] = {}
        # Track tasks being watched for updates
        self.watched_tasks: dict[str, set[int]] = {}  # task_id -> set of chat_ids
        self._watch_task: Optional[asyncio.Task] = None

    async def _api_get(self, endpoint: str) -> Optional[dict | list]:
        """Make GET request to Radiant API."""
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(f"{self.api_url}{endpoint}", timeout=10.0)
                if response.status_code == 200:
                    return response.json()
                elif response.status_code == 404:
                    return None
                else:
                    logger.error(f"API error: {response.status_code} - {response.text}")
                    return None
        except Exception as e:
            logger.error(f"API request failed: {e}")
            return None

    async def _api_post(self, endpoint: str, data: dict) -> tuple[bool, str]:
        """Make POST request to Radiant API."""
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    f"{self.api_url}{endpoint}",
                    json=data,
                    timeout=10.0
                )
                if response.status_code in (200, 201, 202):
                    return True, response.text
                else:
                    return False, response.text
        except Exception as e:
            logger.error(f"API request failed: {e}")
            return False, str(e)

    async def _api_delete(self, endpoint: str) -> tuple[bool, str]:
        """Make DELETE request to Radiant API."""
        try:
            async with httpx.AsyncClient() as client:
                response = await client.delete(f"{self.api_url}{endpoint}", timeout=10.0)
                if response.status_code == 200:
                    return True, "Deleted"
                elif response.status_code == 404:
                    return False, "Not found"
                else:
                    return False, response.text
        except Exception as e:
            logger.error(f"API request failed: {e}")
            return False, str(e)

    def _resolve_task_id(self, tasks: list, short_id: str) -> Optional[str]:
        """Resolve short task ID to full UUID."""
        if len(short_id) > 16:
            return short_id
        for t in tasks:
            if t["id"].startswith(short_id):
                return t["id"]
        return None

    def _get_user_context(self, user_id: int) -> dict:
        """Get or create user context."""
        if user_id not in self.user_context:
            self.user_context[user_id] = {"current_task": None}
        return self.user_context[user_id]

    async def cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /start command."""
        welcome = (
            "👋 *Welcome to Radiant\\!*\n\n"
            "I'm your autonomous task runner powered by Claude\\.\n\n"
            "*Commands:*\n"
            "• `/ask <task>` \\- Create a new task\n"
            "• `/tasks` \\- List all tasks\n"
            "• `/status <id>` \\- View task details\n"
            "• `/msg <id> <message>` \\- Send message to task\n"
            "• `/approve <id>` \\- Approve a task's plan\n"
            "• `/delete <id>` \\- Delete a task\n"
            "• `/watch <id>` \\- Watch task for updates\n"
            "• `/unwatch <id>` \\- Stop watching task\n\n"
            "You can also reply to any task message to send a response\\."
        )
        await update.message.reply_text(welcome, parse_mode="MarkdownV2")

    async def cmd_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /help command."""
        await self.cmd_start(update, context)

    async def cmd_ask(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /ask command - create a new task."""
        if not context.args:
            await update.message.reply_text(
                "Usage: `/ask <your task description>`",
                parse_mode="MarkdownV2"
            )
            return

        question = " ".join(context.args)
        success, response = await self._api_post("/tasks", {"question": question})

        if success:
            # Fetch tasks to get the new task ID
            tasks = await self._api_get("/tasks")
            if tasks:
                # Find the most recent task matching our question
                for t in reversed(tasks):
                    if t.get("question") == question:
                        task_id = t["id"][:8]
                        keyboard = [[
                            InlineKeyboardButton("📋 View Status", callback_data=f"status:{t['id']}"),
                            InlineKeyboardButton("👁 Watch", callback_data=f"watch:{t['id']}")
                        ]]
                        reply_markup = InlineKeyboardMarkup(keyboard)
                        await update.message.reply_text(
                            f"✅ Task created\\!\n\n"
                            f"*ID:* `{task_id}`\n"
                            f"*Question:* {escape_markdown(truncate(question, 100))}",
                            parse_mode="MarkdownV2",
                            reply_markup=reply_markup
                        )
                        return

            await update.message.reply_text("✅ Task submitted. Use /tasks to see it.")
        else:
            await update.message.reply_text(f"❌ Failed to create task: {response}")

    async def cmd_tasks(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /tasks command - list all tasks."""
        tasks = await self._api_get("/tasks")

        if tasks is None:
            await update.message.reply_text("❌ Failed to fetch tasks. Is the server running?")
            return

        if not tasks:
            await update.message.reply_text(
                "No tasks yet\\. Use `/ask <question>` to create one\\.",
                parse_mode="MarkdownV2"
            )
            return

        lines = ["*📋 Tasks:*\n"]
        keyboard = []

        for t in tasks:
            emoji = status_emoji(t.get("status", ""))
            p_emoji = phase_emoji(t.get("phase"))
            task_id = t.get("id", "")[:8]
            question = truncate(t.get("question", ""), 40)
            phase = t.get("phase") or ""

            line = f"{emoji} `{task_id}` {p_emoji} {escape_markdown(question)}"
            if phase:
                line += f" \\[{escape_markdown(phase)}\\]"
            lines.append(line)

            # Add button for each task
            keyboard.append([
                InlineKeyboardButton(
                    f"{emoji} {task_id}",
                    callback_data=f"status:{t['id']}"
                )
            ])

        reply_markup = InlineKeyboardMarkup(keyboard) if keyboard else None
        await update.message.reply_text(
            "\n".join(lines),
            parse_mode="MarkdownV2",
            reply_markup=reply_markup
        )

    async def cmd_status(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /status command - get task details."""
        if not context.args:
            await update.message.reply_text(
                "Usage: `/status <task_id>`",
                parse_mode="MarkdownV2"
            )
            return

        short_id = context.args[0]
        await self._send_task_status(update.message.chat_id, short_id, context)

    async def _send_task_status(
        self,
        chat_id: int,
        short_id: str,
        context: ContextTypes.DEFAULT_TYPE,
        message_id: Optional[int] = None
    ) -> None:
        """Send task status to chat."""
        # Resolve task ID
        tasks = await self._api_get("/tasks")
        if tasks is None:
            text = "❌ Failed to fetch tasks."
            if message_id:
                await context.bot.edit_message_text(text, chat_id=chat_id, message_id=message_id)
            else:
                await context.bot.send_message(chat_id, text)
            return

        full_id = self._resolve_task_id(tasks, short_id)
        if not full_id:
            text = f"❌ Task `{short_id}` not found."
            if message_id:
                await context.bot.edit_message_text(text, chat_id=chat_id, message_id=message_id, parse_mode="MarkdownV2")
            else:
                await context.bot.send_message(chat_id, text, parse_mode="MarkdownV2")
            return

        task = await self._api_get(f"/tasks/{full_id}")
        if task is None:
            text = "❌ Task not found."
            if message_id:
                await context.bot.edit_message_text(text, chat_id=chat_id, message_id=message_id)
            else:
                await context.bot.send_message(chat_id, text)
            return

        await self._format_and_send_task(chat_id, task, context, message_id)

    async def _format_and_send_task(
        self,
        chat_id: int,
        task: dict,
        context: ContextTypes.DEFAULT_TYPE,
        message_id: Optional[int] = None
    ) -> None:
        """Format and send task details."""
        status = task.get("status", "")
        phase = task.get("phase") or ""
        task_id = task.get("id", "")
        short_id = task_id[:8]

        # Build message
        lines = [
            f"{status_emoji(status)} *Task:* {escape_markdown(truncate(task.get('question', ''), 100))}",
            f"*ID:* `{short_id}`",
            f"*Status:* {escape_markdown(status)}",
        ]

        if phase:
            lines.append(f"*Phase:* {phase_emoji(phase)} {escape_markdown(phase)}")

        # Plan
        if task.get("plan"):
            plan_preview = truncate(task["plan"], 500)
            lines.append(f"\n📋 *Plan:*\n```\n{plan_preview}\n```")

        # Pending question
        if task.get("pending_question"):
            lines.append(f"\n🤔 *Question:*\n_{escape_markdown(task['pending_question'])}_")

        # Subtasks
        subtasks = task.get("subtasks", [])
        if subtasks:
            lines.append(f"\n*Subtasks:* \\({len(subtasks)}\\)")
            for st in subtasks[:5]:  # Show max 5 subtasks
                emoji = status_emoji(st.get("status", ""))
                st_q = truncate(st.get("question", ""), 50)
                lines.append(f"  {emoji} {escape_markdown(st_q)}")
            if len(subtasks) > 5:
                lines.append(f"  _\\.\\.\\.and {len(subtasks) - 5} more_")

        # Result
        if task.get("result"):
            result_preview = truncate(task["result"], 300)
            lines.append(f"\n✅ *Result:*\n```\n{result_preview}\n```")

        # Error
        if task.get("error"):
            error_preview = truncate(task["error"], 200)
            lines.append(f"\n❌ *Error:*\n```\n{error_preview}\n```")

        # Build keyboard
        keyboard = []

        # Action buttons based on status
        if status == "waiting_for_input" and task.get("pending_question"):
            if "plan" in task.get("pending_question", "").lower() or task.get("plan"):
                keyboard.append([
                    InlineKeyboardButton("✅ Approve", callback_data=f"approve:{task_id}"),
                    InlineKeyboardButton("💬 Reply", callback_data=f"reply:{task_id}")
                ])
            else:
                keyboard.append([
                    InlineKeyboardButton("💬 Reply", callback_data=f"reply:{task_id}")
                ])

        # Standard buttons
        row = []
        if task_id in self.watched_tasks and chat_id in self.watched_tasks.get(task_id, set()):
            row.append(InlineKeyboardButton("🔕 Unwatch", callback_data=f"unwatch:{task_id}"))
        else:
            row.append(InlineKeyboardButton("👁 Watch", callback_data=f"watch:{task_id}"))

        row.append(InlineKeyboardButton("🔄 Refresh", callback_data=f"refresh:{task_id}"))
        keyboard.append(row)

        keyboard.append([
            InlineKeyboardButton("🗑 Delete", callback_data=f"delete:{task_id}")
        ])

        reply_markup = InlineKeyboardMarkup(keyboard)
        text = "\n".join(lines)

        try:
            if message_id:
                await context.bot.edit_message_text(
                    text,
                    chat_id=chat_id,
                    message_id=message_id,
                    parse_mode="MarkdownV2",
                    reply_markup=reply_markup
                )
            else:
                await context.bot.send_message(
                    chat_id,
                    text,
                    parse_mode="MarkdownV2",
                    reply_markup=reply_markup
                )
        except Exception as e:
            # Fallback to plain text if markdown fails
            logger.warning(f"Markdown parsing failed: {e}")
            plain_text = text.replace("\\", "").replace("*", "").replace("_", "").replace("`", "")
            if message_id:
                await context.bot.edit_message_text(
                    plain_text,
                    chat_id=chat_id,
                    message_id=message_id,
                    reply_markup=reply_markup
                )
            else:
                await context.bot.send_message(chat_id, plain_text, reply_markup=reply_markup)

    async def cmd_msg(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /msg command - send message to task."""
        if len(context.args) < 2:
            await update.message.reply_text(
                "Usage: `/msg <task_id> <message>`",
                parse_mode="MarkdownV2"
            )
            return

        short_id = context.args[0]
        content = " ".join(context.args[1:])

        # Resolve task ID
        tasks = await self._api_get("/tasks")
        if tasks is None:
            await update.message.reply_text("❌ Failed to fetch tasks.")
            return

        full_id = self._resolve_task_id(tasks, short_id)
        if not full_id:
            await update.message.reply_text(f"❌ Task `{short_id}` not found.", parse_mode="MarkdownV2")
            return

        success, response = await self._api_post(f"/tasks/{full_id}/messages", {"content": content})

        if success:
            await update.message.reply_text(f"✅ Message sent to task `{short_id}`", parse_mode="MarkdownV2")
            # Update user context
            user_ctx = self._get_user_context(update.effective_user.id)
            user_ctx["current_task"] = full_id
        else:
            await update.message.reply_text(f"❌ Failed to send message: {response}")

    async def cmd_approve(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /approve command - approve task plan."""
        if not context.args:
            await update.message.reply_text(
                "Usage: `/approve <task_id>`",
                parse_mode="MarkdownV2"
            )
            return

        short_id = context.args[0]

        # Resolve task ID
        tasks = await self._api_get("/tasks")
        if tasks is None:
            await update.message.reply_text("❌ Failed to fetch tasks.")
            return

        full_id = self._resolve_task_id(tasks, short_id)
        if not full_id:
            await update.message.reply_text(f"❌ Task `{short_id}` not found.", parse_mode="MarkdownV2")
            return

        success, response = await self._api_post(f"/tasks/{full_id}/messages", {"content": "approve"})

        if success:
            await update.message.reply_text(f"✅ Plan approved for task `{short_id}`", parse_mode="MarkdownV2")
        else:
            await update.message.reply_text(f"❌ Failed to approve: {response}")

    async def cmd_delete(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /delete command - delete a task."""
        if not context.args:
            await update.message.reply_text(
                "Usage: `/delete <task_id>`",
                parse_mode="MarkdownV2"
            )
            return

        short_id = context.args[0]

        # Resolve task ID
        tasks = await self._api_get("/tasks")
        if tasks is None:
            await update.message.reply_text("❌ Failed to fetch tasks.")
            return

        full_id = self._resolve_task_id(tasks, short_id)
        if not full_id:
            await update.message.reply_text(f"❌ Task `{short_id}` not found.", parse_mode="MarkdownV2")
            return

        success, response = await self._api_delete(f"/tasks/{full_id}")

        if success:
            # Remove from watched tasks
            if full_id in self.watched_tasks:
                del self.watched_tasks[full_id]
            await update.message.reply_text(f"✅ Task `{short_id}` deleted", parse_mode="MarkdownV2")
        else:
            await update.message.reply_text(f"❌ Failed to delete: {response}")

    async def cmd_watch(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /watch command - watch task for updates."""
        if not context.args:
            await update.message.reply_text(
                "Usage: `/watch <task_id>`",
                parse_mode="MarkdownV2"
            )
            return

        short_id = context.args[0]
        chat_id = update.message.chat_id

        # Resolve task ID
        tasks = await self._api_get("/tasks")
        if tasks is None:
            await update.message.reply_text("❌ Failed to fetch tasks.")
            return

        full_id = self._resolve_task_id(tasks, short_id)
        if not full_id:
            await update.message.reply_text(f"❌ Task `{short_id}` not found.", parse_mode="MarkdownV2")
            return

        # Add to watched tasks
        if full_id not in self.watched_tasks:
            self.watched_tasks[full_id] = set()
        self.watched_tasks[full_id].add(chat_id)

        await update.message.reply_text(
            f"👁 Now watching task `{short_id}`\\. You'll receive updates on status changes\\.",
            parse_mode="MarkdownV2"
        )

    async def cmd_unwatch(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /unwatch command - stop watching task."""
        if not context.args:
            await update.message.reply_text(
                "Usage: `/unwatch <task_id>`",
                parse_mode="MarkdownV2"
            )
            return

        short_id = context.args[0]
        chat_id = update.message.chat_id

        # Resolve task ID
        tasks = await self._api_get("/tasks")
        if tasks is None:
            await update.message.reply_text("❌ Failed to fetch tasks.")
            return

        full_id = self._resolve_task_id(tasks, short_id)
        if not full_id:
            await update.message.reply_text(f"❌ Task `{short_id}` not found.", parse_mode="MarkdownV2")
            return

        # Remove from watched tasks
        if full_id in self.watched_tasks:
            self.watched_tasks[full_id].discard(chat_id)
            if not self.watched_tasks[full_id]:
                del self.watched_tasks[full_id]

        await update.message.reply_text(
            f"🔕 Stopped watching task `{short_id}`",
            parse_mode="MarkdownV2"
        )

    async def callback_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle inline keyboard callbacks."""
        query = update.callback_query
        await query.answer()

        data = query.data
        if ":" not in data:
            return

        action, task_id = data.split(":", 1)
        chat_id = query.message.chat_id
        message_id = query.message.message_id

        if action == "status" or action == "refresh":
            await self._send_task_status(chat_id, task_id, context, message_id)

        elif action == "approve":
            success, response = await self._api_post(f"/tasks/{task_id}/messages", {"content": "approve"})
            if success:
                await query.answer("✅ Plan approved!")
                await self._send_task_status(chat_id, task_id, context, message_id)
            else:
                await query.answer(f"❌ Failed: {response[:50]}")

        elif action == "watch":
            if task_id not in self.watched_tasks:
                self.watched_tasks[task_id] = set()
            self.watched_tasks[task_id].add(chat_id)
            await query.answer("👁 Now watching this task")
            await self._send_task_status(chat_id, task_id, context, message_id)

        elif action == "unwatch":
            if task_id in self.watched_tasks:
                self.watched_tasks[task_id].discard(chat_id)
                if not self.watched_tasks[task_id]:
                    del self.watched_tasks[task_id]
            await query.answer("🔕 Stopped watching")
            await self._send_task_status(chat_id, task_id, context, message_id)

        elif action == "delete":
            success, response = await self._api_delete(f"/tasks/{task_id}")
            if success:
                if task_id in self.watched_tasks:
                    del self.watched_tasks[task_id]
                await context.bot.edit_message_text(
                    f"🗑 Task `{task_id[:8]}` deleted",
                    chat_id=chat_id,
                    message_id=message_id,
                    parse_mode="MarkdownV2"
                )
            else:
                await query.answer(f"❌ Failed: {response[:50]}")

        elif action == "reply":
            # Store context for reply
            user_ctx = self._get_user_context(query.from_user.id)
            user_ctx["current_task"] = task_id
            user_ctx["awaiting_reply"] = True
            await context.bot.send_message(
                chat_id,
                f"💬 Reply to task `{task_id[:8]}`:\n\nSend your message now\\. It will be forwarded to the task\\.",
                parse_mode="MarkdownV2"
            )

    async def message_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle regular text messages (for replies)."""
        user_id = update.effective_user.id
        user_ctx = self._get_user_context(user_id)

        if user_ctx.get("awaiting_reply") and user_ctx.get("current_task"):
            task_id = user_ctx["current_task"]
            content = update.message.text

            success, response = await self._api_post(f"/tasks/{task_id}/messages", {"content": content})

            if success:
                await update.message.reply_text(
                    f"✅ Message sent to task `{task_id[:8]}`",
                    parse_mode="MarkdownV2"
                )
            else:
                await update.message.reply_text(f"❌ Failed to send: {response}")

            user_ctx["awaiting_reply"] = False
        else:
            # Treat as new task if it looks like a question/request
            await update.message.reply_text(
                "Use `/ask <task>` to create a new task, or `/help` for all commands\\.",
                parse_mode="MarkdownV2"
            )

    async def _watch_loop(self, application: Application) -> None:
        """Background loop to check watched tasks for updates."""
        last_states: dict[str, dict] = {}

        while True:
            try:
                await asyncio.sleep(5)  # Check every 5 seconds

                if not self.watched_tasks:
                    continue

                tasks = await self._api_get("/tasks")
                if tasks is None:
                    continue

                # Create a map of task IDs to tasks
                task_map = {t["id"]: t for t in tasks}

                for task_id, chat_ids in list(self.watched_tasks.items()):
                    if task_id not in task_map:
                        # Task was deleted
                        for chat_id in chat_ids:
                            try:
                                await application.bot.send_message(
                                    chat_id,
                                    f"🗑 Watched task `{task_id[:8]}` was deleted",
                                    parse_mode="MarkdownV2"
                                )
                            except Exception as e:
                                logger.warning(f"Failed to notify chat {chat_id}: {e}")
                        del self.watched_tasks[task_id]
                        continue

                    task = task_map[task_id]

                    # Get full task details
                    full_task = await self._api_get(f"/tasks/{task_id}")
                    if full_task is None:
                        continue

                    # Check for state changes
                    current_state = {
                        "status": full_task.get("status"),
                        "phase": full_task.get("phase"),
                        "pending_question": full_task.get("pending_question"),
                        "subtask_count": len(full_task.get("subtasks", [])),
                        "completed_subtasks": sum(
                            1 for st in full_task.get("subtasks", [])
                            if st.get("status") == "completed"
                        ),
                    }

                    last_state = last_states.get(task_id, {})

                    if current_state != last_state:
                        # State changed, notify watchers
                        last_states[task_id] = current_state

                        # Skip initial state
                        if not last_state:
                            continue

                        # Build notification message
                        emoji = status_emoji(current_state["status"])
                        p_emoji = phase_emoji(current_state["phase"])

                        notification = f"🔔 *Task Update* `{task_id[:8]}`\n\n"
                        notification += f"{emoji} Status: {escape_markdown(current_state['status'] or '')}\n"

                        if current_state["phase"]:
                            notification += f"{p_emoji} Phase: {escape_markdown(current_state['phase'])}\n"

                        if current_state["subtask_count"] > 0:
                            notification += f"📦 Subtasks: {current_state['completed_subtasks']}/{current_state['subtask_count']}\n"

                        if current_state["pending_question"]:
                            notification += f"\n🤔 *Action needed:* _{escape_markdown(truncate(current_state['pending_question'], 100))}_"

                        keyboard = [[
                            InlineKeyboardButton("📋 View", callback_data=f"status:{task_id}"),
                        ]]

                        if current_state["pending_question"]:
                            if "plan" in current_state["pending_question"].lower():
                                keyboard[0].append(
                                    InlineKeyboardButton("✅ Approve", callback_data=f"approve:{task_id}")
                                )
                            else:
                                keyboard[0].append(
                                    InlineKeyboardButton("💬 Reply", callback_data=f"reply:{task_id}")
                                )

                        reply_markup = InlineKeyboardMarkup(keyboard)

                        for chat_id in chat_ids:
                            try:
                                await application.bot.send_message(
                                    chat_id,
                                    notification,
                                    parse_mode="MarkdownV2",
                                    reply_markup=reply_markup
                                )
                            except Exception as e:
                                logger.warning(f"Failed to notify chat {chat_id}: {e}")

                        # Remove completed tasks from watch list
                        if current_state["status"] == "completed":
                            del self.watched_tasks[task_id]

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Watch loop error: {e}")

    async def post_init(self, application: Application) -> None:
        """Post-initialization callback to start background tasks."""
        self._watch_task = asyncio.create_task(self._watch_loop(application))

    async def post_shutdown(self, application: Application) -> None:
        """Post-shutdown callback to cleanup."""
        if self._watch_task:
            self._watch_task.cancel()
            try:
                await self._watch_task
            except asyncio.CancelledError:
                pass

    def run(self) -> None:
        """Run the bot."""
        # Build application
        self.application = (
            Application.builder()
            .token(self.token)
            .post_init(self.post_init)
            .post_shutdown(self.post_shutdown)
            .build()
        )

        # Add handlers
        self.application.add_handler(CommandHandler("start", self.cmd_start))
        self.application.add_handler(CommandHandler("help", self.cmd_help))
        self.application.add_handler(CommandHandler("ask", self.cmd_ask))
        self.application.add_handler(CommandHandler("tasks", self.cmd_tasks))
        self.application.add_handler(CommandHandler("list", self.cmd_tasks))
        self.application.add_handler(CommandHandler("status", self.cmd_status))
        self.application.add_handler(CommandHandler("msg", self.cmd_msg))
        self.application.add_handler(CommandHandler("message", self.cmd_msg))
        self.application.add_handler(CommandHandler("approve", self.cmd_approve))
        self.application.add_handler(CommandHandler("delete", self.cmd_delete))
        self.application.add_handler(CommandHandler("rm", self.cmd_delete))
        self.application.add_handler(CommandHandler("watch", self.cmd_watch))
        self.application.add_handler(CommandHandler("unwatch", self.cmd_unwatch))
        self.application.add_handler(CallbackQueryHandler(self.callback_handler))
        self.application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.message_handler))

        # Run
        logger.info(f"Starting Telegram bot, connecting to API at {self.api_url}")
        self.application.run_polling(allowed_updates=Update.ALL_TYPES)


def start_telegram_bot(token: str, api_url: str = "http://localhost:8080") -> None:
    """Start the Telegram bot."""
    logging.basicConfig(
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        level=logging.INFO
    )
    bot = RadiantTelegramBot(token, api_url)
    bot.run()
