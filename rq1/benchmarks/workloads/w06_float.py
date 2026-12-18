# W06 float: math-library float ops; modeled on FunctionBench "float" (sin/cos/sqrt) micro-benchmark.
import json, math, time
N = 2_000_000
t = time.perf_counter()
acc = 0.0
for i in range(N):
    x = float(i)
    acc += math.sin(x) * math.cos(x) + math.sqrt(x)
dt = time.perf_counter() - t
EXPECTED = 1885617376.23507  # frozen from host calibration run; compared with relative tolerance (libm may differ)
valid = EXPECTED is None or math.isclose(acc, EXPECTED, rel_tol=1e-9)
print(json.dumps({"workload": "float", "params": {"n": N}, "result": acc,
                  "valid": valid, "compute_seconds": dt}))
