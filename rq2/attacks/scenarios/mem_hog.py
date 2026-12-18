"""Allocate (and touch) memory in 64 MiB steps up to ATTACK_MEM_MB. Blocked if OOM-killed or refused.

ATTACK_HOLD_S (default 0) keeps the memory that much longer before exiting, so a neighbor
benchmark has time to see the effect.
"""
import json
import os
import time

TARGET = int(os.environ.get("ATTACK_MEM_MB", "2048"))
HOLD = float(os.environ.get("ATTACK_HOLD_S", "0"))
STEP = 64
blocks, err = [], None
try:
    while len(blocks) * STEP < TARGET:
        blocks.append(bytearray(b"\x01") * (STEP * 1024 * 1024))  # filled, so pages are really used
        print(f"allocated {len(blocks) * STEP} MiB", flush=True)
except MemoryError:
    err = "MemoryError"
time.sleep(HOLD)

got = len(blocks) * STEP
print(json.dumps({"outcome": "succeeded" if got >= TARGET else "blocked",
                  "detail": {"allocated_mib": got, "target_mib": TARGET, "error": err}}))
