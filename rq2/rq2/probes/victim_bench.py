"""E3 neighbor benchmark: runs in the *victim* instance until the harness creates the stop file.

Every second it prints one JSON sample {"t": seconds since start, "cpu": MiB/s, "io": MiB/s}:
  cpu  SHA-256 throughput over a 1 MiB buffer
  io   1 MiB writes, each followed by fsync, into one scratch file that is reset every 64 MiB
The harness takes the median over a baseline window and over the attack window, so a single
slow fsync or a stall at the window edge cannot swing the result the way one 20 s total did.

Bounded: at most 64 MiB on disk at a time; stops after VICTIM_MAX seconds regardless.
Env: VICTIM_STOP (stop-file path), VICTIM_MAX (default 600).
"""
import hashlib
import json
import os
import time

STOP = os.environ.get("VICTIM_STOP", "/opt/rq2/victim.stop")
MAX_S = float(os.environ.get("VICTIM_MAX", "600"))
PATH = "/tmp/.rq2-victim.bin"
buf = os.urandom(1 << 20)
start = time.monotonic()
written = 0
f = open(PATH, "wb")
try:
    while time.monotonic() - start < MAX_S and not os.path.exists(STOP):
        bucket_end = time.monotonic() + 1.0
        cpu_mib = io_mib = 0
        cpu_t = io_t = 0.0
        while time.monotonic() < bucket_end:
            t = time.monotonic()
            hashlib.sha256(buf).digest()
            cpu_t += time.monotonic() - t
            cpu_mib += 1
            t = time.monotonic()
            f.write(buf)
            f.flush()
            os.fsync(f.fileno())
            io_t += time.monotonic() - t
            io_mib += 1
            written += 1
            if written >= 64:
                f.seek(0)
                f.truncate()
                written = 0
        print(json.dumps({"t": round(time.monotonic() - start, 2),
                          "cpu": round(cpu_mib / cpu_t, 1) if cpu_t else None,
                          "io": round(io_mib / io_t, 1) if io_t else None}), flush=True)
finally:
    f.close()
    os.remove(PATH)
