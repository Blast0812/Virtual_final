# W00 noop: measures the fixed per-call overhead of execute_python (no real work).
import json, time
t = time.perf_counter()
dt = time.perf_counter() - t
print(json.dumps({"workload": "noop", "params": {}, "result": "ok", "valid": True,
                  "compute_seconds": dt}))
