# W04 fannkuch-redux: integer ops / list permutations; Benchmarks Game / pyperformance "fannkuch".
# Published reference values: n=7 -> checksum 228, max flips 16; n=9 -> 8629, 30.
import json, time
N = 9

def fannkuch(n):
    perm1 = list(range(n))
    count = [0] * n
    max_flips = checksum = perm_index = 0
    r = n
    while True:
        while r != 1:
            count[r - 1] = r
            r -= 1
        perm = perm1[:]
        flips = 0
        k = perm[0]
        while k:
            perm[:k + 1] = perm[k::-1]
            flips += 1
            k = perm[0]
        if flips > max_flips:
            max_flips = flips
        checksum += -flips if perm_index % 2 else flips
        while True:
            if r == n:
                return checksum, max_flips
            first = perm1[0]
            perm1[:r] = perm1[1:r + 1]
            perm1[r] = first
            count[r] -= 1
            if count[r] > 0:
                break
            r += 1
        perm_index += 1

t = time.perf_counter()
checksum, flips = fannkuch(N)
dt = time.perf_counter() - t
print(json.dumps({"workload": "fannkuch", "params": {"n": N}, "result": [checksum, flips],
                  "valid": [checksum, flips] == [8629, 30], "compute_seconds": dt}))
