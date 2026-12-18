import json
import time

started = time.perf_counter()
count = 0
for n in range(2, 100000):
    if all(n % d for d in range(2, int(n**0.5) + 1)):
        count += 1
print(json.dumps({'primes_below_100000': count,
                  'guest_compute_seconds': time.perf_counter()-started}))
