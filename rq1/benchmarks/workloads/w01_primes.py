# W01 primes: the handoff's fixed CPU workload (count primes below N by trial division).
import json, time
N = 100_000
t = time.perf_counter()
count = 0
for n in range(2, N):
    if all(n % d for d in range(2, int(n ** 0.5) + 1)):
        count += 1
dt = time.perf_counter() - t
print(json.dumps({"workload": "primes", "params": {"n": N}, "result": count,
                  "valid": count == 9592, "compute_seconds": dt}))
