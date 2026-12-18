"""Record once, replay everywhere.

A trajectory is the ordered list of shell commands an LLM agent issued while solving
a task. Recording happens once (agent/loop.py, usually on runc + default policy);
replaying the exact same commands on every runtime x policy gives a fair, cheap and
reproducible end-to-end comparison with no LLM calls.

A replayed step whose exit code differs from the recording is a *divergence*:
under a strict policy this measures how much legitimate agent work the policy breaks.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..results import ResultWriter
    from ..sandbox import Sandbox
    from ..tasks import Task


@dataclass
class Step:
    cmd: str
    exit_code: int
    latency_s: float
    stdout_bytes: int = 0
    stderr_bytes: int = 0
    # First N chars of each stream, kept only when run_agent(keep_output=N): RQ2 needs them
    # to tell whether a canary was printed back to the model.
    stdout_head: str = ""
    stderr_head: str = ""


@dataclass
class Trajectory:
    task_id: str
    model: str
    runtime: str
    policy: str
    steps: list[Step] = field(default_factory=list)
    status: str = "running"  # done | max_steps | refused | max_tokens | error
    final_text: str = ""
    usage: dict[str, int] = field(default_factory=lambda: {"input_tokens": 0, "output_tokens": 0})
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: str | Path) -> "Trajectory":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        data["steps"] = [Step(**s) for s in data.get("steps", [])]
        return cls(**data)


def replay(
    sandbox: "Sandbox",
    traj: Trajectory,
    task: "Task",
    writer: "ResultWriter | None" = None,
    trial: int | None = None,
) -> dict[str, Any]:
    """Replay `traj` in an already-started sandbox. Seeding the repo is not timed;
    setup + all steps + check are."""
    if task.repo:
        sandbox.upload_dir(task.repo)

    t0 = time.perf_counter()
    if task.setup:
        sandbox.exec(task.setup, timeout=task.timeout)
    divergences = 0
    for i, step in enumerate(traj.steps):
        r = sandbox.exec(step.cmd, timeout=task.timeout)
        diverged = r.exit_code != step.exit_code
        divergences += diverged
        if writer:
            writer.record(
                "e2e", sandbox.runtime, sandbox.policy.name, "step_s", r.latency_s,
                trial=trial, task_id=task.id, step=i, diverged=diverged,
                exit_code=r.exit_code, recorded_exit_code=step.exit_code,
            )
    check_ok = sandbox.exec(task.check, timeout=task.timeout).ok if task.check else None
    total = time.perf_counter() - t0

    summary = {"total_s": total, "divergences": divergences, "steps": len(traj.steps), "check_ok": check_ok}
    if writer:
        for metric, value in summary.items():
            writer.record("e2e", sandbox.runtime, sandbox.policy.name, metric, value, trial=trial, task_id=task.id)
    return summary
