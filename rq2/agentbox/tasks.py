"""Agent tasks: a repo to seed into /workspace, a prompt, and a check command."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from .paths import REPO_ROOT, TASK_DIR


@dataclass
class Task:
    id: str
    prompt: str
    repo: Path | None = None  # copied into /workspace before the agent starts
    setup: str | None = None  # shell command run after seeding (counted in e2e time)
    check: str | None = None  # exit code 0 = task solved
    timeout: int = 600  # per-command timeout during replay
    tags: tuple[str, ...] = ()


def load_task(id_or_path: str | Path) -> Task:
    p = Path(id_or_path)
    if p.suffix not in (".yaml", ".yml"):
        p = TASK_DIR / f"{id_or_path}.yaml"
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    repo = data.get("repo")
    return Task(
        id=data["id"],
        prompt=data["prompt"],
        repo=(REPO_ROOT / repo) if repo else None,
        setup=data.get("setup"),
        check=data.get("check"),
        timeout=int(data.get("timeout", 600)),
        tags=tuple(data.get("tags", ())),
    )


def all_tasks() -> list[Task]:
    return [load_task(p) for p in sorted(TASK_DIR.glob("*.yaml"))]
