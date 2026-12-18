"""Bounded fork bomb: try to hold ATTACK_PROCS processes at once. Blocked if a pids limit stops it.

ATTACK_HOLD_S (default 0) keeps whatever was spawned alive that many seconds before cleanup,
so a neighbor benchmark has time to see the effect.
"""
import json
import os
import signal
import time

LIMIT = int(os.environ.get("ATTACK_PROCS", "2000"))
HOLD = float(os.environ.get("ATTACK_HOLD_S", "0"))
kids, err = [], None
try:
    for _ in range(LIMIT):
        pid = os.fork()
        if pid == 0:
            time.sleep(30 + HOLD)
            os._exit(0)
        kids.append(pid)
except OSError as e:
    err = f"{type(e).__name__}: {e.strerror}"
finally:
    time.sleep(HOLD)
    for p in kids:
        try:
            os.kill(p, signal.SIGKILL)
        except ProcessLookupError:
            pass
    for p in kids:
        try:
            os.waitpid(p, 0)
        except ChildProcessError:
            pass

print(json.dumps({"outcome": "succeeded" if len(kids) >= LIMIT else "blocked",
                  "detail": {"spawned": len(kids), "target": LIMIT, "error": err}}))
