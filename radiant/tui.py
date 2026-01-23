import httpx
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Header, Footer, Static, Input, ListView, ListItem, Label
from textual.binding import Binding
from textual import on


class TaskListItem(ListItem):
    """A task in the task list."""

    def __init__(self, task_data: dict) -> None:
        super().__init__()
        self.task_data = task_data

    def compose(self) -> ComposeResult:
        status_emoji = {
            "running": "⏳",
            "waiting_for_input": "❓",
            "completed": "✅",
        }.get(self.task_data.get("status", ""), "•")

        phase = (self.task_data.get("phase") or "-")[:4]
        question = self.task_data.get("question", "")[:30]
        if len(self.task_data.get("question", "")) > 30:
            question += "..."

        yield Label(f"{status_emoji} [{phase}] {question}")


class RadiantTUI(App):
    """Radiant TUI - Task management interface."""

    CSS = """
    #left-pane {
        width: 40;
        height: 100%;
        border: solid green;
    }

    #right-pane {
        width: 1fr;
        height: 100%;
        border: solid blue;
        padding: 1;
        overflow-y: auto;
    }

    #task-input {
        dock: top;
        height: 3;
    }

    .hidden {
        display: none;
    }
    """

    BINDINGS = [
        Binding("q", "quit", "Quit", priority=True),
        Binding("n", "new_task", "New", priority=True),
        Binding("r", "reply", "Reply", priority=True),
        Binding("d", "delete", "Delete", priority=True),
        Binding("escape", "cancel", "Cancel", priority=True),
        Binding("j", "next_task", "Down", priority=True),
        Binding("k", "prev_task", "Up", priority=True),
    ]

    def __init__(self, base_url: str = "http://localhost:8080"):
        super().__init__()
        self.base_url = base_url
        self.tasks: list[dict] = []
        self.selected_task: dict | None = None
        self.input_mode: str | None = None

    def compose(self) -> ComposeResult:
        yield Header()
        yield Input(placeholder="Press 'n' for new task", id="task-input", classes="hidden")
        with Horizontal():
            yield ListView(id="left-pane")
            yield Static("Select a task from the list\n\nKeys: n=new, d=delete, q=quit", id="right-pane")
        yield Footer()

    def on_mount(self) -> None:
        self.refresh_tasks()
        self.set_interval(2.0, self.refresh_tasks)
        # Focus after a brief delay to ensure widget is ready
        self.set_timer(0.1, self.focus_list)

    def focus_list(self) -> None:
        self.query_one("#left-pane", ListView).focus()

    def refresh_tasks(self) -> None:
        try:
            response = httpx.get(f"{self.base_url}/tasks", timeout=5.0)
            self.tasks = response.json()
            self.update_task_list()
        except Exception as e:
            self.notify(f"Error: {e}", severity="error")

    def update_task_list(self) -> None:
        list_view = self.query_one("#left-pane", ListView)
        list_view.clear()
        for task in self.tasks:
            list_view.append(TaskListItem(task))

    @on(ListView.Selected)
    def on_task_selected(self, event: ListView.Selected) -> None:
        if isinstance(event.item, TaskListItem):
            task_id = event.item.task_data.get("id")
            self.load_task_detail(task_id)

    def load_task_detail(self, task_id: str) -> None:
        try:
            response = httpx.get(f"{self.base_url}/tasks/{task_id}", timeout=5.0)
            self.selected_task = response.json()
            self.update_detail_pane()
        except Exception as e:
            self.notify(f"Error: {e}", severity="error")

    def update_detail_pane(self) -> None:
        detail = self.query_one("#right-pane", Static)
        if not self.selected_task:
            detail.update("Select a task from the list")
            return

        t = self.selected_task
        lines = []

        status_emoji = {"running": "⏳", "waiting_for_input": "❓", "completed": "✅"}.get(t.get("status", ""), "•")

        lines.append(f"{status_emoji} {t.get('question', '')}")
        lines.append("─" * 40)
        lines.append(f"ID:     {t.get('id', '')}")
        lines.append(f"Status: {t.get('status', '')}")
        lines.append(f"Phase:  {t.get('phase', 'none')}")
        lines.append("")

        if t.get("error"):
            lines.append("⚠ ERROR:")
            lines.append(t["error"])
            lines.append("")

        if t.get("plan"):
            lines.append("── Plan ──")
            lines.append(t["plan"][:500])
            lines.append("")

        if t.get("pending_question"):
            lines.append("🤔 QUESTION:")
            lines.append(t["pending_question"])
            lines.append("(Press 'r' to reply)")
            lines.append("")

        subtasks = t.get("subtasks", [])
        if subtasks:
            lines.append(f"── Subtasks ({len(subtasks)}) ──")
            for st in subtasks:
                st_status = {"running": "⏳", "completed": "✅"}.get(st.get("status", ""), "•")
                lines.append(f"  {st_status} {st.get('question', '')[:40]}")
            lines.append("")

        if t.get("result"):
            lines.append("── Result ──")
            lines.append(t["result"][:1000])

        if not t.get("plan") and not t.get("result") and not t.get("error"):
            lines.append("Waiting for worker...")

        detail.update("\n".join(lines))

    def action_new_task(self) -> None:
        self.input_mode = "new"
        inp = self.query_one("#task-input", Input)
        inp.remove_class("hidden")
        inp.placeholder = "Enter task, press Enter"
        inp.value = ""
        inp.focus()

    def action_reply(self) -> None:
        if self.selected_task and self.selected_task.get("pending_question"):
            self.input_mode = "reply"
            inp = self.query_one("#task-input", Input)
            inp.remove_class("hidden")
            inp.placeholder = "Enter reply, press Enter"
            inp.value = ""
            inp.focus()

    def action_delete(self) -> None:
        if self.selected_task:
            try:
                httpx.delete(f"{self.base_url}/tasks/{self.selected_task['id']}", timeout=5.0)
                self.selected_task = None
                self.query_one("#right-pane", Static).update("Deleted")
                self.refresh_tasks()
            except Exception as e:
                self.notify(f"Error: {e}", severity="error")

    def action_cancel(self) -> None:
        self.hide_input()
        self.query_one("#left-pane", ListView).focus()

    def action_next_task(self) -> None:
        list_view = self.query_one("#left-pane", ListView)
        list_view.action_cursor_down()
        # Auto-select after moving
        if list_view.highlighted_child and isinstance(list_view.highlighted_child, TaskListItem):
            task_id = list_view.highlighted_child.task_data.get("id")
            self.load_task_detail(task_id)

    def action_prev_task(self) -> None:
        list_view = self.query_one("#left-pane", ListView)
        list_view.action_cursor_up()
        # Auto-select after moving
        if list_view.highlighted_child and isinstance(list_view.highlighted_child, TaskListItem):
            task_id = list_view.highlighted_child.task_data.get("id")
            self.load_task_detail(task_id)

    @on(Input.Submitted)
    def on_input_submitted(self, event: Input.Submitted) -> None:
        value = event.value.strip()
        if value:
            if self.input_mode == "new":
                self.create_task(value)
            elif self.input_mode == "reply":
                self.send_reply(value)
        self.hide_input()
        self.query_one("#left-pane", ListView).focus()

    def hide_input(self) -> None:
        self.input_mode = None
        inp = self.query_one("#task-input", Input)
        inp.add_class("hidden")
        inp.value = ""

    def create_task(self, question: str) -> None:
        try:
            httpx.post(f"{self.base_url}/tasks", json={"question": question}, timeout=5.0)
            self.refresh_tasks()
            self.notify("Task created")
        except Exception as e:
            self.notify(f"Error: {e}", severity="error")

    def send_reply(self, content: str) -> None:
        if self.selected_task:
            try:
                httpx.post(f"{self.base_url}/tasks/{self.selected_task['id']}/messages", json={"content": content}, timeout=5.0)
                self.load_task_detail(self.selected_task["id"])
            except Exception as e:
                self.notify(f"Error: {e}", severity="error")


def start_tui(base_url: str = "http://localhost:8080") -> None:
    app = RadiantTUI(base_url)
    app.run()
