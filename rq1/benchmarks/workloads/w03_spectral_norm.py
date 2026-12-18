# W03 spectral_norm: float/loops; Computer Language Benchmarks Game / pyperformance "spectral_norm".
import json, time
N = 200

def a(i, j):
    return 1.0 / ((i + j) * (i + j + 1) // 2 + i + 1)

def av(u):
    return [sum(a(i, j) * uj for j, uj in enumerate(u)) for i in range(len(u))]

def atv(u):
    return [sum(a(j, i) * uj for j, uj in enumerate(u)) for i in range(len(u))]

def atav(u):
    return atv(av(u))

t = time.perf_counter()
u = [1.0] * N
for _ in range(10):
    v = atav(u)
    u = atav(v)
vbv = sum(ue * ve for ue, ve in zip(u, v))
vv = sum(ve * ve for ve in v)
value = (vbv / vv) ** 0.5
dt = time.perf_counter() - t
result = "%.9f" % value
EXPECTED = "1.274223601"  # frozen from host calibration run (n=100 reference: 1.274219991)
print(json.dumps({"workload": "spectral_norm", "params": {"n": N}, "result": result,
                  "valid": EXPECTED is None or result == EXPECTED, "compute_seconds": dt}))
