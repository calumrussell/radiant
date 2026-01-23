import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import json
from .db import Database, TaskStatus
from .planner import Planner

# Get repo path from environment, default to cwd
REPO_PATH = os.environ.get("RADIANT_REPO", os.getcwd())

db = Database()
planner = Planner(db, cwd=REPO_PATH)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: start the planner
    planner.start()
    yield
    # Shutdown: stop the planner
    planner.stop()


app = FastAPI(title="Radiant", description="Autonomous task runner", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class CreateTaskRequest(BaseModel):
    question: str


class SendMessageRequest(BaseModel):
    content: str


def format_plan(plan_json: str | None) -> str | None:
    """Format a JSON plan into readable text."""
    if not plan_json:
        return None
    try:
        plan = json.loads(plan_json)

        # Check if it's the new structured format
        if not isinstance(plan, dict) or "subtasks" not in plan:
            # Not structured format, return as-is
            return plan_json

        lines = []

        # Summary
        if summary := plan.get("summary"):
            lines.append(f"## Summary\n{summary}\n")

        # Subtasks - handle case where it's a JSON string
        subtasks = plan.get("subtasks", [])
        if isinstance(subtasks, str):
            try:
                subtasks = json.loads(subtasks)
            except json.JSONDecodeError:
                subtasks = []
        if subtasks and isinstance(subtasks, list):
            lines.append("## Subtasks\n")
            for i, st in enumerate(subtasks, 1):
                if not isinstance(st, dict):
                    # Skip malformed subtasks
                    continue
                desc = st.get("description", "No description")
                files_read = st.get("files_to_read", [])
                files_modify = st.get("files_to_modify", [])
                order = st.get("order", i - 1)

                lines.append(f"### {i}. {desc}")
                if files_read and isinstance(files_read, list):
                    lines.append(f"   Read: {', '.join(files_read)}")
                if files_modify and isinstance(files_modify, list):
                    lines.append(f"   Modify: {', '.join(files_modify)}")
                lines.append(f"   Order: {order}")
                lines.append("")

        return "\n".join(lines) if lines else plan_json
    except (json.JSONDecodeError, TypeError, AttributeError):
        # If it's not valid JSON or has unexpected structure, return as-is
        return plan_json


class TaskSummary(BaseModel):
    id: str
    question: str
    status: str
    phase: str | None
    plan: str | None
    result: str | None
    pending_question: str | None
    error: str | None


class SubtaskResponse(BaseModel):
    id: str
    question: str
    status: str
    result: str | None
    error: str | None
    messages: list


class TaskDetailResponse(BaseModel):
    id: str
    question: str
    status: str
    phase: str | None
    plan: str | None
    result: str | None
    review_notes: str | None
    pending_question: str | None
    error: str | None
    subtasks: list[SubtaskResponse]


@app.get("/tasks")
def list_tasks() -> list[TaskSummary]:
    tasks = db.get_root_tasks()
    return [
        TaskSummary(
            id=t.id,
            question=t.question,
            status=t.status.value if t.status else "running",
            phase=t.phase.value if t.phase else None,
            plan=format_plan(t.plan),
            result=t.result,
            pending_question=t.pending_question,
            error=t.error,
        )
        for t in tasks
    ]


@app.post("/tasks")
def create_task(req: CreateTaskRequest) -> dict:
    task = db.create_task(req.question)
    return {"message": "Task is being created. Use GET /tasks to see it.", "status": "accepted"}


@app.get("/tasks/{task_id}")
def get_task(task_id: str) -> TaskDetailResponse:
    data = db.get_task_with_subtasks(task_id)
    if not data:
        raise HTTPException(status_code=404, detail="Task not found")

    subtasks = [
        SubtaskResponse(
            id=st["id"],
            question=st["question"],
            status=st["status"],
            result=st["result"],
            error=st["error"],
            messages=st["messages"],
        )
        for st in data.get("subtasks", [])
    ]

    return TaskDetailResponse(
        id=data["id"],
        question=data["question"],
        status=data["status"],
        phase=data["phase"],
        plan=format_plan(data["plan"]),
        result=data["result"],
        review_notes=data["review_notes"],
        pending_question=data["pending_question"],
        error=data["error"],
        subtasks=subtasks,
    )


@app.post("/tasks/{task_id}/messages")
def send_message(task_id: str, req: SendMessageRequest) -> dict:
    task = db.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    # Add user message to conversation
    db.add_message(task_id, {"role": "user", "content": req.content})

    # Clear pending question and set back to running
    db.update_task(
        task_id,
        status=TaskStatus.running,
        clear_pending_question=True,
    )

    return {"status": "message sent"}


@app.delete("/tasks/{task_id}")
def delete_task(task_id: str):
    db.delete_task(task_id)
    return {"status": "deleted"}
