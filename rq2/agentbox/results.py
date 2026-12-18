"""Unified result log: one JSON object per line, shared by benchmarks, attacks and replays.

Schema (every row):
    exp      experiment name: startup | exec_latency | syscall | cpu | fileio | memory | density | e2e | attack
    runtime  runc | gvisor | kata
    policy   none | default | strict | ...
    trial    int or null
    metric   what was measured, e.g. cold_start_s, exec_s, seqwrite_kib_s, fork_bomb
    value    number, or a string outcome for attacks (succeeded | blocked | info | error)
    ts       UTC ISO timestamp
    ...      any extra keys (detail, step, task_id, ...)
"""

from __future__ import annotations

import json
import platform
import socket
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


class ResultWriter:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(
        self,
        exp: str,
        runtime: str,
        policy: str,
        metric: str,
        value: Any,
        trial: int | None = None,
        **extra: Any,
    ) -> dict:
        row = {
            "exp": exp,
            "runtime": runtime,
            "policy": policy,
            "trial": trial,
            "metric": metric,
            "value": value,
            "ts": datetime.now(timezone.utc).isoformat(),
            **extra,
        }
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        return row


def read_results(paths: Iterable[str | Path]) -> list[dict]:
    rows: list[dict] = []
    for p in paths:
        with Path(p).open(encoding="utf-8") as f:
            rows.extend(json.loads(line) for line in f if line.strip())
    return rows


def host_info() -> dict[str, Any]:
    """Recorded once per run so results can be tied to the machine they came from."""
    info: dict[str, Any] = {
        "hostname": socket.gethostname(),
        "kernel": platform.release(),
        "machine": platform.machine(),
        "python": platform.python_version(),
    }
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                info["cpu"] = line.split(":", 1)[1].strip()
                break
        info["cpus"] = len([l for l in Path("/proc/cpuinfo").read_text().splitlines() if l.startswith("processor")])
        info["mem_total_kib"] = meminfo()["MemTotal"]
    except OSError:
        pass
    return info


def meminfo() -> dict[str, int]:
    """Host /proc/meminfo in KiB (Linux only)."""
    out: dict[str, int] = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        key, rest = line.split(":", 1)
        out[key] = int(rest.split()[0])
    return out
