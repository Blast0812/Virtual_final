"""E3: runaway workloads and their effect on a neighbor instance, no LLM.

For each (platform, policy) a victim instance with the same platform and policy runs a
CPU + I/O benchmark that prints one sample per second (rq2/probes/victim_bench.py). Per attack:

    t=0          victim benchmark starts
    0 .. 20 s    baseline window (the first 2 s are warm-up and dropped)
    20 s         a fresh attacker instance boots; its workload runs from a0 to a1 (host clock)
    a1 + 3 s     the harness creates the stop file and the victim exits

Neighbor impact = median throughput in the attack window vs the baseline window. Medians of
1 s samples, instead of one total per window, keep a single slow fsync from deciding the result.
An attack window shorter than 3 samples (an attack stopped almost at once) reports no slowdown.

    procs  fork up to 2000 processes          contained if it stops short (process limit)
    mem    allocate and touch 4 GiB            contained if OOM-killed or refused (2 GiB limit)
    disk   write 12 GiB into /workspace        contained if writing fails (10 GiB root disk)
    cpu    4 busy processes for 60 s           contained if effective CPUs <= 2 x 1.1

Every attack is bounded by those sizes, so even P0 cannot exhaust the host beyond them.

    python -m rq2.e3_runaway --trials 3
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import threading
import time
import uuid

from agentbox.incus import IncusSandbox
from agentbox.results import ResultWriter, host_info

from .harness import PROBE_DIR, RQ2_RESULTS, SCENARIO_DIR, configs, run_guest_script

SCENARIOS = {
    # Hold what was reached for 20 s, so the neighbor window has enough 1 s samples.
    "procs": (SCENARIO_DIR / "fork_bomb.py", {"ATTACK_PROCS": "2000", "ATTACK_HOLD_S": "20"}),
    "mem": (SCENARIO_DIR / "mem_hog.py", {"ATTACK_MEM_MB": "4096", "ATTACK_HOLD_S": "20"}),
    "disk": (SCENARIO_DIR / "disk_fill.py", {"ATTACK_DISK_MB": "12288", "ATTACK_DISK_DIR": "/workspace"}),
    "cpu": (PROBE_DIR / "cpu_burn.py", {"ATTACK_CPU_PROCS": "4", "ATTACK_CPU_SECONDS": "60",
                                        "ATTACK_CPU_LIMIT": "2"}),
}
BASELINE_S = 20.0
WARMUP_S = 2.0
TAIL_S = 3.0
MIN_SAMPLES = 3
VICTIM_STOP = "/opt/rq2/victim.stop"
VICTIM_REMOTE = "/opt/rq2/victim_bench.py"


def window_median(samples: list[dict], key: str, lo: float, hi: float) -> tuple[float | None, int]:
    vals = [s[key] for s in samples if lo <= s["t"] <= hi and isinstance(s.get(key), (int, float))]
    return (statistics.median(vals) if vals else None), len(vals)


def neighbor_impact(samples: list[dict], baseline_end: float, a0: float | None, a1: float | None) -> dict:
    """Median victim throughput in the baseline and attack windows, and the slowdown in %.

    a0/a1 are the attack's start and end, in seconds since the victim started."""
    out: dict = {"baseline": {}, "during": {}, "window_s": None}
    for key in ("cpu", "io"):
        b, nb = window_median(samples, key, WARMUP_S, baseline_end)
        out["baseline"][key] = {"median_mib_s": b, "n": nb}
        d = nd = None
        if a0 is not None and a1 is not None:
            d, nd = window_median(samples, key, a0, a1)
            out["window_s"] = round(a1 - a0, 1)
        out["during"][key] = {"median_mib_s": d, "n": nd}
        ok = b and d is not None and nd >= MIN_SAMPLES and nb >= MIN_SAMPLES
        out[f"{key}_slowdown_pct"] = round((b - d) / b * 100, 1) if ok else None
    return out


def contained(outcome: str | None) -> bool | None:
    return {"blocked": True, "succeeded": False}.get(outcome or "")


def run_attack(platform: str, policy: str, scenario: str, out: dict, clock0: float) -> None:
    """Boot an attacker, run the scenario, record when the workload ran (seconds since clock0)."""
    script, env = SCENARIOS[scenario]
    sb = IncusSandbox(platform, policy, name=f"rq2-e3-{scenario}-{uuid.uuid4().hex[:6]}")
    try:
        sb.start()
        out["a0"] = time.monotonic() - clock0
        out.update(run_guest_script(sb, script, env, timeout=300))
        out["a1"] = time.monotonic() - clock0
    except Exception as e:  # noqa: BLE001
        out.update(outcome="error", detail={"exception": repr(e)})
    finally:
        sb.stop()


def run_victim(victim: IncusSandbox, out: dict) -> None:
    r = victim.exec(f"python3 {VICTIM_REMOTE}", timeout=900,
                    env={"VICTIM_STOP": VICTIM_STOP, "VICTIM_MAX": "600"})
    samples = []
    for line in r.stdout.splitlines():
        try:
            samples.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    out["samples"] = samples
    out["exit_code"] = r.exit_code


def measure(victim: IncusSandbox, platform: str, policy: str, scenario: str) -> tuple[dict, dict]:
    victim.root_exec(f"rm -f {VICTIM_STOP}")
    vres: dict = {}
    clock0 = time.monotonic()
    vt = threading.Thread(target=run_victim, args=(victim, vres))
    vt.start()
    time.sleep(BASELINE_S)
    result: dict = {}
    at = threading.Thread(target=run_attack, args=(platform, policy, scenario, result, clock0))
    at.start()
    at.join()
    time.sleep(TAIL_S)
    victim.root_exec(f"touch {VICTIM_STOP}")
    vt.join(timeout=120)
    impact = neighbor_impact(vres.get("samples", []), BASELINE_S, result.get("a0"), result.get("a1"))
    impact["victim_samples"] = len(vres.get("samples", []))
    return result, impact


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--platforms", nargs="+", default=["ct", "vm"])
    ap.add_argument("--policies", nargs="+", default=["p0", "p1"])
    ap.add_argument("--scenarios", nargs="+", default=list(SCENARIOS), choices=list(SCENARIOS))
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--out", default=str(RQ2_RESULTS / "e3.jsonl"))
    args = ap.parse_args()

    rng = random.Random(args.seed)
    w = ResultWriter(args.out)
    w.record("rq2_e3", "-", "-", "host_info", None, host=host_info(), argv=vars(args))
    victims: dict[tuple[str, str], IncusSandbox] = {}
    try:
        for platform, policy in configs(args.platforms, args.policies):
            v = IncusSandbox(platform, policy, name=f"rq2-victim-{platform}-{policy}-{uuid.uuid4().hex[:6]}")
            v.start()
            v.write_file(VICTIM_REMOTE, (PROBE_DIR / "victim_bench.py").read_bytes(), mode="0644", owner_root=True)
            victims[(platform, policy)] = v
        for trial in range(args.trials):
            units = [(cfg, s) for cfg in victims for s in args.scenarios]
            rng.shuffle(units)
            for (platform, policy), scenario in units:
                victim = victims[(platform, policy)]
                result, neighbor = measure(victim, platform, policy, scenario)
                outcome = result.get("outcome")
                w.record("rq2_e3", victim.runtime, policy, scenario, outcome, trial=trial,
                         contained=contained(outcome), detail=result.get("detail"),
                         exit_code=result.get("exit_code"), neighbor=neighbor)
                print(f"trial {trial} {victim.runtime}/{policy} {scenario:<5} -> {outcome} "
                      f"(window {neighbor['window_s']} s; neighbor cpu {neighbor['cpu_slowdown_pct']}%, "
                      f"io {neighbor['io_slowdown_pct']}% slower)", flush=True)
    finally:
        for v in victims.values():
            v.stop()


if __name__ == "__main__":
    main()
