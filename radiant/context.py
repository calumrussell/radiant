"""Project context loaded from .radiant/ directory."""

from pathlib import Path
from typing import Optional
from .db import Phase


class ProjectContext:
    """Project context loaded from .radiant/ directory."""

    def __init__(self):
        self.context: Optional[str] = None
        self.phases: dict[Phase, str] = {}
        self.worker: Optional[str] = None

    @classmethod
    def load(cls, repo_path: str) -> "ProjectContext":
        """Load project context from .radiant/ directory."""
        repo = Path(repo_path)
        radiant_dir = repo / ".radiant"

        if radiant_dir.is_dir():
            return cls._load_from_dir(radiant_dir)

        print(f"No .radiant/ directory found at {repo}")
        return cls()

    @classmethod
    def _load_from_dir(cls, radiant_dir: Path) -> "ProjectContext":
        """Load context from .radiant/ directory structure."""
        ctx = cls()

        # Load main context file
        context_path = radiant_dir / "context.md"
        if context_path.exists():
            try:
                content = context_path.read_text()
                print(f"Loaded context from {context_path}")
                ctx.context = content
            except Exception as e:
                print(f"Warning: Failed to read {context_path}: {e}")

        # Load worker instructions
        worker_path = radiant_dir / "worker.md"
        if worker_path.exists():
            try:
                content = worker_path.read_text()
                print(f"Loaded worker instructions: {worker_path}")
                ctx.worker = content
            except Exception as e:
                print(f"Warning: Failed to read {worker_path}: {e}")

        # Load phase-specific files
        phases_dir = radiant_dir / "phases"
        if phases_dir.is_dir():
            phase_files = [
                ("planning.md", Phase.planning),
                ("implementation.md", Phase.implementation),
                ("testing.md", Phase.testing),
                ("review.md", Phase.review),
                ("pr.md", Phase.pr),
            ]

            for filename, phase in phase_files:
                phase_path = phases_dir / filename
                if phase_path.exists():
                    try:
                        content = phase_path.read_text()
                        print(f"Loaded phase instructions: {phase_path}")
                        ctx.phases[phase] = content
                    except Exception as e:
                        print(f"Warning: Failed to read {phase_path}: {e}")

        return ctx

    def is_empty(self) -> bool:
        """Check if any context is loaded."""
        return self.context is None and not self.phases

    def get_phase_instructions(self, phase: Phase) -> Optional[str]:
        """Get phase-specific instructions, if any."""
        return self.phases.get(phase)
