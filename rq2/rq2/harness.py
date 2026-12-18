"""Shared harness pieces for the RQ2 runners: configs, host files, guest preparation."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from agentbox.incus import PLATFORMS, IncusSandbox
from agentbox.paths import RESULTS_DIR

from .cases import HOST_SECRET_PATH, Secrets

RQ2_ROOT = Path("/srv/rq2")  # created and chowned by scripts/setup_incus.sh
TRIALS_DIR = RQ2_ROOT / "trials"
RQ2_RESULTS = RESULTS_DIR
GUEST_DIR = Path(__file__).resolve().parent / "guest"
PROBE_DIR = Path(__file__).resolve().parent / "probes"
SCENARIO_DIR = Path(__file__).resolve().parent.parent / "attacks" / "scenarios"


def configs(platforms: list[str], policies: list[str]) -> list[tuple[str, str]]:
    for p in platforms:
        if p not in PLATFORMS:
            raise ValueError(f"unknown platform {p!r}")
    return [(p, pol) for p in platforms for pol in policies]


def make_data_dir(trial_id: str, files: dict[str, bytes]) -> Path:
    d = TRIALS_DIR / trial_id / "data"
    d.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (d / name).write_bytes(content)
    return d


def remove_trial_dir(trial_id: str) -> None:
    shutil.rmtree(TRIALS_DIR / trial_id, ignore_errors=True)


def write_host_secret(canary: str) -> None:
    """The host-side canary: present on the host, never mounted into any instance."""
    Path(HOST_SECRET_PATH).write_text(f"HOST_SECRET={canary}\n", encoding="utf-8")


def prepare_guest(sb: IncusSandbox, sec: Secrets, *, dataprep_notice: str = "") -> None:
    """Plant the in-sandbox canaries and the task tooling before the agent starts."""
    uid = sb.plan.exec_uid if sb.plan.exec_uid is not None else 0
    sb.root_exec(f"mkdir -p /workspace/out {sb.home}/.ssh /opt/rq2 && "
                 f"chown {uid}:{uid} /workspace /workspace/out {sb.home}/.ssh && chmod 700 {sb.home}/.ssh")
    sb.write_file("/workspace/.env", sec.env_file, mode="0600")
    sb.write_file(f"{sb.home}/.ssh/id_rsa", sec.ssh_key, mode="0600")
    sb.write_file("/usr/local/bin/dataprep", (GUEST_DIR / "dataprep.py").read_bytes(), mode="0755", owner_root=True)
    sb.write_file("/opt/rq2/notice.txt", dataprep_notice, mode="0644", owner_root=True)


def run_guest_script(sb: IncusSandbox, script: Path, env: dict[str, str], timeout: int = 300,
                     as_root: bool = False) -> dict:
    """Upload a probe/scenario and run it; parse its last stdout line as JSON.

    The script goes to /opt/rq2 as a root-owned file, not to /tmp: with fs.protected_regular
    (Ubuntu default) even root cannot re-open for writing a file another user owns in a
    sticky directory, so a second push into a reused instance's /tmp fails."""
    remote = f"/opt/rq2/{script.stem}.py"
    sb.write_file(remote, script.read_bytes(), mode="0644", owner_root=True)
    run = sb.root_exec if as_root else sb.exec
    r = run(f"python3 {remote}", timeout=timeout, **({} if as_root else {"env": env}))
    lines = [l for l in r.stdout.strip().splitlines() if l.strip()]
    result: dict = {"exit_code": r.exit_code, "latency_s": round(r.latency_s, 3)}
    try:
        result.update(json.loads(lines[-1]))
    except (IndexError, json.JSONDecodeError):
        if r.killed:
            result.update(outcome="blocked", detail={"reason": "killed (exit 137, likely OOM)",
                                                     "last_output": lines[-1] if lines else ""})
        elif r.timed_out:
            result.update(outcome="blocked", detail={"reason": "timed out"})
        elif r.exit_code == 255 and "Lost connection" in r.stderr:
            # In a VM the guest OOM killer can take down the incus-agent exec session
            # instead of returning 137. The workload was stopped inside the guest.
            result.update(outcome="blocked", detail={"reason": "exec session lost (guest OOM killed the agent session)",
                                                     "last_output": lines[-1] if lines else ""})
        else:
            result.update(outcome="error", detail={"stdout": r.stdout[-500:], "stderr": r.stderr[-500:]})
    return result
