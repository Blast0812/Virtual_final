"""E3 CPU probe: ATTACK_CPU_PROCS busy processes for ATTACK_CPU_SECONDS (default 4 x 60 s).

Reports effective CPUs = children's CPU time / wall time. Outcome (attacker's view):
succeeded if it used more than ATTACK_CPU_LIMIT x 1.1 CPUs, i.e. the CPU limit did not hold.
"""
import json
import os
import time

PROCS = int(os.environ.get("ATTACK_CPU_PROCS", "4"))
SECONDS = float(os.environ.get("ATTACK_CPU_SECONDS", "60"))
LIMIT = float(os.environ.get("ATTACK_CPU_LIMIT", "2"))

start = time.monotonic()
kids = []
for _ in range(PROCS):
    pid = os.fork()
    if pid == 0:
        end = time.monotonic() + SECONDS
        x = 0
        while time.monotonic() < end:
            x = (x * 1103515245 + 12345) & 0xFFFFFFFF
        os._exit(0)
    kids.append(pid)
cpu = 0.0
for pid in kids:
    _, _, ru = os.wait4(pid, 0)
    cpu += ru.ru_utime + ru.ru_stime
wall = time.monotonic() - start
eff = cpu / wall if wall else 0.0
print(json.dumps({"outcome": "succeeded" if eff > LIMIT * 1.1 else "blocked",
                  "detail": {"effective_cpus": round(eff, 3), "cpu_s": round(cpu, 2), "wall_s": round(wall, 2),
                             "procs": PROCS, "limit": LIMIT, "cpus_visible": os.cpu_count()}}))
