import argparse
import os
import sys
import time
import httpx
import uvicorn
from .db import Database
from .tui import start_tui
from .telegram_bot import start_telegram_bot


def main():
    parser = argparse.ArgumentParser(description="Radiant - Autonomous task runner")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # API server (includes planner)
    server_parser = subparsers.add_parser("server", help="Start the API server with planner")
    server_parser.add_argument("--port", type=int, default=8080)
    server_parser.add_argument("--host", type=str, default="0.0.0.0")
    server_parser.add_argument("--repo", type=str, default=".", help="Path to the repository to work in")

    # TUI
    tui_parser = subparsers.add_parser("tui", help="Start the TUI interface")
    tui_parser.add_argument("--url", type=str, default="http://localhost:8080")

    # Telegram bot
    telegram_parser = subparsers.add_parser("telegram", help="Start the Telegram bot interface")
    telegram_parser.add_argument("--token", type=str, help="Telegram bot token (or set TELEGRAM_BOT_TOKEN env var)")
    telegram_parser.add_argument("--url", type=str, default="http://localhost:8080")

    # Ask (create task)
    ask_parser = subparsers.add_parser("ask", help="Create a new task")
    ask_parser.add_argument("question", nargs="+", type=str)
    ask_parser.add_argument("--url", type=str, default="http://localhost:8080")

    # List tasks
    list_parser = subparsers.add_parser("tasks", help="List all tasks")
    list_parser.add_argument("--url", type=str, default="http://localhost:8080")
    subparsers.add_parser("list", help="List all tasks (alias for tasks)")

    # Status (get task details)
    status_parser = subparsers.add_parser("status", help="Get task status and details")
    status_parser.add_argument("task_id", type=str)
    status_parser.add_argument("--url", type=str, default="http://localhost:8080")

    # Watch task
    watch_parser = subparsers.add_parser("watch", help="Watch task until complete")
    watch_parser.add_argument("task_id", type=str)
    watch_parser.add_argument("--url", type=str, default="http://localhost:8080")

    # Message (send reply)
    msg_parser = subparsers.add_parser("message", help="Send a message/reply to a task")
    msg_parser.add_argument("task_id", type=str)
    msg_parser.add_argument("content", nargs="+", type=str)
    msg_parser.add_argument("--url", type=str, default="http://localhost:8080")

    # Alias for message
    msg_alias = subparsers.add_parser("msg", help="Send a message (alias)")
    msg_alias.add_argument("task_id", type=str)
    msg_alias.add_argument("content", nargs="+", type=str)
    msg_alias.add_argument("--url", type=str, default="http://localhost:8080")

    # Interactive mode
    interactive_parser = subparsers.add_parser("interactive", help="Interactive mode for a task")
    interactive_parser.add_argument("task_id", type=str)
    interactive_parser.add_argument("--url", type=str, default="http://localhost:8080")

    # Alias
    i_parser = subparsers.add_parser("i", help="Interactive mode (alias)")
    i_parser.add_argument("task_id", type=str)
    i_parser.add_argument("--url", type=str, default="http://localhost:8080")

    # Delete task
    delete_parser = subparsers.add_parser("delete", help="Delete a task")
    delete_parser.add_argument("task_id", type=str)
    delete_parser.add_argument("--url", type=str, default="http://localhost:8080")

    rm_parser = subparsers.add_parser("rm", help="Delete a task (alias)")
    rm_parser.add_argument("task_id", type=str)
    rm_parser.add_argument("--url", type=str, default="http://localhost:8080")

    args = parser.parse_args()

    # Get URL from env if set
    base_url = os.environ.get("RADIANT_URL", getattr(args, "url", "http://localhost:8080"))

    if args.command == "server":
        # Set repo path for the API module to pick up
        repo_path = os.path.abspath(args.repo)
        os.environ["RADIANT_REPO"] = repo_path
        print(f"[radiant] Starting server for repo: {repo_path}")
        uvicorn.run("radiant.api:app", host=args.host, port=args.port, reload=False)

    elif args.command == "tui":
        start_tui(base_url)

    elif args.command == "telegram":
        token = args.token or os.environ.get("TELEGRAM_BOT_TOKEN")
        if not token:
            print("Error: Telegram bot token required. Set TELEGRAM_BOT_TOKEN env var or use --token")
            sys.exit(1)
        start_telegram_bot(token, base_url)

    elif args.command == "ask":
        question = " ".join(args.question)
        create_task(base_url, question)

    elif args.command in ("tasks", "list"):
        list_tasks(base_url)

    elif args.command == "status":
        get_task_status(base_url, args.task_id)

    elif args.command == "watch":
        watch_task(base_url, args.task_id)

    elif args.command in ("message", "msg"):
        content = " ".join(args.content)
        send_message(base_url, args.task_id, content)

    elif args.command in ("interactive", "i"):
        interactive_mode(base_url, args.task_id)

    elif args.command in ("delete", "rm"):
        delete_task(base_url, args.task_id)


def status_emoji(status: str) -> str:
    return {
        "running": "⏳",
        "waiting_for_input": "❓",
        "completed": "✅",
    }.get(status, "•")


def truncate(s: str, max_len: int) -> str:
    if len(s) <= max_len:
        return s
    return s[:max_len] + "..."


def resolve_task_id(base_url: str, short_id: str) -> str:
    """Resolve a short task ID to full ID."""
    if len(short_id) > 16:
        return short_id

    try:
        response = httpx.get(f"{base_url}/tasks", timeout=5.0)
        tasks = response.json()
        for t in tasks:
            if t["id"].startswith(short_id):
                return t["id"]
    except Exception:
        pass

    return short_id


def create_task(base_url: str, question: str):
    try:
        response = httpx.post(
            f"{base_url}/tasks",
            json={"question": question},
            timeout=5.0
        )
        if response.status_code in (200, 201, 202):
            print("✓ Task submitted. Use 'radiant tasks' to see it.")
        else:
            print(f"Error: {response.text}")
    except Exception as e:
        print(f"Error: {e}")


def list_tasks(base_url: str):
    try:
        response = httpx.get(f"{base_url}/tasks", timeout=5.0)
        tasks = response.json()

        if not tasks:
            print("No tasks. Use 'radiant ask <question>' to create one.")
            return

        print("Tasks:")
        print("-" * 60)
        for t in tasks:
            emoji = status_emoji(t.get("status", ""))
            task_id = t.get("id", "")[:8]
            question = truncate(t.get("question", ""), 50)
            print(f"{emoji} [{task_id}] {question}")
    except Exception as e:
        print(f"Error: {e}")


def get_task_status(base_url: str, task_id: str):
    full_id = resolve_task_id(base_url, task_id)

    try:
        response = httpx.get(f"{base_url}/tasks/{full_id}", timeout=5.0)
        if response.status_code == 404:
            print("Task not found")
            return

        task = response.json()

        print()
        print(f"{status_emoji(task.get('status', ''))} Task: {task.get('question', '')}")
        print(f"   ID: {task.get('id', '')}")
        print(f"   Status: {task.get('status', '')}")
        if task.get("phase"):
            print(f"   Phase: {task.get('phase')}")

        if task.get("plan"):
            print()
            print("Plan:")
            print("-" * 60)
            print(task["plan"])
            print("-" * 60)

        if task.get("pending_question"):
            print()
            print("   ┌─────────────────────────────────────────────────────────")
            print("   │ 🤔 Question from planner:")
            print(f"   │ {task['pending_question']}")
            print("   │")
            print(f"   │ Reply with: radiant message {task.get('id', '')[:8]} <your answer>")
            print("   └─────────────────────────────────────────────────────────")
        print()

        subtasks = task.get("subtasks", [])
        if subtasks:
            print("Subtasks:")
            for st in subtasks:
                emoji = status_emoji(st.get("status", ""))
                st_id = st.get("id", "")[:8]
                st_q = truncate(st.get("question", ""), 40)
                print(f"  {emoji} [{st_id}] {st_q}")
                if st.get("result"):
                    for line in st["result"].split("\n"):
                        print(f"       {line}")
            print()

        if task.get("result"):
            print("Result:")
            print("-" * 60)
            print(task["result"])

        if task.get("error"):
            print()
            print("Error:")
            print("-" * 60)
            print(task["error"])

    except Exception as e:
        print(f"Error: {e}")


def watch_task(base_url: str, task_id: str):
    full_id = resolve_task_id(base_url, task_id)

    print(f"Watching task {full_id[:8]} (Ctrl+C to stop)...")
    print()

    last_status = ""

    try:
        while True:
            try:
                response = httpx.get(f"{base_url}/tasks/{full_id}", timeout=5.0)
                if response.status_code == 404:
                    print("Task not found")
                    return

                task = response.json()

                phase = task.get("phase") or "-"
                subtasks = task.get("subtasks", [])
                current = f"{task.get('status')}:{phase}:{len(subtasks)}"

                if current != last_status:
                    now = time.strftime("%H:%M:%S")
                    print(f"[{now}] {task.get('status')} ({phase}) - {len(subtasks)} subtasks")

                    for st in subtasks:
                        emoji = status_emoji(st.get("status", ""))
                        print(f"  {emoji} {truncate(st.get('question', ''), 50)}")

                    last_status = current

                if task.get("status") == "completed":
                    print("\nTask finished!")
                    if task.get("result"):
                        print("\nResult:")
                        print("-" * 60)
                        print(task["result"])
                    return

            except Exception as e:
                print(f"Error: {e}")

            time.sleep(2)
    except KeyboardInterrupt:
        print("\nStopped watching.")


def send_message(base_url: str, task_id: str, content: str):
    full_id = resolve_task_id(base_url, task_id)

    try:
        response = httpx.post(
            f"{base_url}/tasks/{full_id}/messages",
            json={"content": content},
            timeout=5.0
        )
        if response.status_code == 200:
            print("✓ Message sent")
        elif response.status_code == 404:
            print("Task not found")
        else:
            print(f"Error: {response.text}")
    except Exception as e:
        print(f"Error: {e}")


def interactive_mode(base_url: str, task_id: str):
    full_id = resolve_task_id(base_url, task_id)

    print(f"Interactive mode for task {full_id[:8]}")
    print("Commands: /status, /quit")
    print("-" * 40)

    try:
        while True:
            try:
                user_input = input("> ").strip()
            except EOFError:
                break

            if not user_input:
                continue

            if user_input in ("/quit", "/exit"):
                print("Bye!")
                return
            elif user_input == "/status":
                get_task_status(base_url, full_id)
            else:
                send_message(base_url, full_id, user_input)
    except KeyboardInterrupt:
        print("\nBye!")


def delete_task(base_url: str, task_id: str):
    full_id = resolve_task_id(base_url, task_id)

    try:
        response = httpx.delete(f"{base_url}/tasks/{full_id}", timeout=5.0)
        if response.status_code == 200:
            print("✓ Task deleted")
        elif response.status_code == 404:
            print("Task not found")
        else:
            print(f"Error: {response.text}")
    except Exception as e:
        print(f"Error: {e}")


if __name__ == "__main__":
    main()
