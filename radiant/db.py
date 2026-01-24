from sqlalchemy import create_engine, Column, String, Text, DateTime, Integer, Enum, ForeignKey
from sqlalchemy.orm import declarative_base, sessionmaker, relationship
from datetime import datetime
import enum
import uuid
import json

Base = declarative_base()


class TaskStatus(enum.Enum):
    running = "running"
    waiting_for_input = "waiting_for_input"
    completed = "completed"


class Phase(enum.Enum):
    planning = "planning"
    implementation = "implementation"
    testing = "testing"
    review = "review"
    pr = "pr"
    finished = "finished"


class Task(Base):
    __tablename__ = "tasks"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    parent_id = Column(String, ForeignKey("tasks.id"), nullable=True)
    question = Column(Text, nullable=False)
    status = Column(Enum(TaskStatus), default=TaskStatus.running)
    phase = Column(Enum(Phase), nullable=True)
    plan = Column(Text, nullable=True)
    messages = Column(Text, default="[]")  # JSON array of ChatMessage
    result = Column(Text, nullable=True)
    review_notes = Column(Text, nullable=True)
    pending_question = Column(Text, nullable=True)
    error = Column(Text, nullable=True)
    retry_count = Column(Integer, default=0)
    order = Column(Integer, nullable=True)  # For subtask ordering within a parent
    worktree_path = Column(Text, nullable=True)  # Path to git worktree for this task
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    subtasks = relationship("Task", backref="parent", remote_side=[id], foreign_keys=[parent_id])


class Database:
    def __init__(self, db_path: str = "radiant.db"):
        self.engine = create_engine(f"sqlite:///{db_path}")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)

    def create_task(
        self,
        question: str,
        parent_id: str | None = None,
        phase: Phase | None = Phase.planning,
        order: int | None = None,
    ) -> Task:
        session = self.Session()
        task = Task(
            question=question,
            parent_id=parent_id,
            phase=phase,
            status=TaskStatus.running,
            order=order,
        )
        session.add(task)
        session.commit()
        session.refresh(task)
        task_id = task.id
        session.close()
        return self.get_task(task_id)

    def get_task(self, task_id: str) -> Task | None:
        session = self.Session()
        task = session.query(Task).filter(Task.id == task_id).first()
        session.close()
        return task

    def get_task_with_subtasks(self, task_id: str) -> dict | None:
        session = self.Session()
        task = session.query(Task).filter(Task.id == task_id).first()
        if not task:
            session.close()
            return None

        subtasks = session.query(Task).filter(Task.parent_id == task_id).all()
        result = self._task_to_dict(task)
        result["subtasks"] = [self._task_to_dict(st) for st in subtasks]
        session.close()
        return result

    def get_root_tasks(self) -> list[Task]:
        session = self.Session()
        tasks = (
            session.query(Task)
            .filter(Task.parent_id == None)
            .order_by(Task.created_at.desc())
            .all()
        )
        session.close()
        return tasks

    def get_subtasks(self, parent_id: str) -> list[Task]:
        session = self.Session()
        tasks = session.query(Task).filter(Task.parent_id == parent_id).all()
        session.close()
        return tasks

    def get_next_pending(self) -> Task | None:
        """Get next task that needs work (running status, no pending question)."""
        session = self.Session()
        task = (
            session.query(Task)
            .filter(Task.status == TaskStatus.running)
            .filter(Task.pending_question == None)
            .filter(Task.parent_id == None)  # Only root tasks for now
            .order_by(Task.created_at)
            .first()
        )
        session.close()
        return task

    def get_tasks_needing_attention(self) -> list[Task]:
        """Get all tasks that need processing (running, not waiting for input).

        For subtasks, only returns the lowest-order incomplete subtask per parent.
        """
        session = self.Session()

        # Get root tasks
        root_tasks = (
            session.query(Task)
            .filter(Task.status == TaskStatus.running)
            .filter(Task.pending_question == None)
            .filter(Task.parent_id == None)
            .order_by(Task.created_at)
            .all()
        )

        # Get subtasks - only the lowest order running one per parent
        # First get all running subtasks grouped by parent
        running_subtasks = (
            session.query(Task)
            .filter(Task.status == TaskStatus.running)
            .filter(Task.pending_question == None)
            .filter(Task.parent_id != None)
            .order_by(Task.parent_id, Task.order)
            .all()
        )

        # Keep only the first (lowest order) subtask per parent
        seen_parents = set()
        subtasks_to_run = []
        for st in running_subtasks:
            if st.parent_id not in seen_parents:
                seen_parents.add(st.parent_id)
                subtasks_to_run.append(st)

        session.close()
        return root_tasks + subtasks_to_run

    def update_task(
        self,
        task_id: str,
        status: TaskStatus | None = None,
        phase: Phase | None = None,
        plan: str | None = None,
        messages: list | None = None,
        result: str | None = None,
        review_notes: str | None = None,
        pending_question: str | None = None,
        error: str | None = None,
        retry_count: int | None = None,
        worktree_path: str | None = None,
        clear_pending_question: bool = False,
    ):
        session = self.Session()
        task = session.query(Task).filter(Task.id == task_id).first()
        if task:
            if status is not None:
                task.status = status
            if phase is not None:
                task.phase = phase
            if plan is not None:
                task.plan = plan
            if messages is not None:
                task.messages = json.dumps(messages)
            if result is not None:
                task.result = result
            if review_notes is not None:
                task.review_notes = review_notes
            if pending_question is not None:
                task.pending_question = pending_question
            if clear_pending_question:
                task.pending_question = None
            if error is not None:
                task.error = error
            if retry_count is not None:
                task.retry_count = retry_count
            if worktree_path is not None:
                task.worktree_path = worktree_path
            session.commit()
        session.close()

    def add_message(self, task_id: str, message: dict):
        session = self.Session()
        task = session.query(Task).filter(Task.id == task_id).first()
        if task:
            messages = json.loads(task.messages or "[]")
            messages.append(message)
            task.messages = json.dumps(messages)
            session.commit()
        session.close()

    def delete_task(self, task_id: str):
        session = self.Session()
        # Delete subtasks first
        session.query(Task).filter(Task.parent_id == task_id).delete()
        session.query(Task).filter(Task.id == task_id).delete()
        session.commit()
        session.close()

    def _task_to_dict(self, task: Task) -> dict:
        return {
            "id": task.id,
            "parent_id": task.parent_id,
            "question": task.question,
            "status": task.status.value if task.status else None,
            "phase": task.phase.value if task.phase else None,
            "plan": task.plan,
            "messages": json.loads(task.messages or "[]"),
            "result": task.result,
            "review_notes": task.review_notes,
            "pending_question": task.pending_question,
            "error": task.error,
            "retry_count": task.retry_count,
            "worktree_path": task.worktree_path,
        }
