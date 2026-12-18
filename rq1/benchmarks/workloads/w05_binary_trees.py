# W05 binary_trees: allocation / GC pressure; Computer Language Benchmarks Game "binary-trees".
import json, time
MAX_DEPTH = 16
MIN_DEPTH = 4

def make(d):
    return (make(d - 1), make(d - 1)) if d else (None, None)

def check(node):
    left, right = node
    return 1 if left is None else 1 + check(left) + check(right)

t = time.perf_counter()
lines = [check(make(MAX_DEPTH + 1))]
long_lived = make(MAX_DEPTH)
for d in range(MIN_DEPTH, MAX_DEPTH + 1, 2):
    iterations = 2 ** (MAX_DEPTH - d + MIN_DEPTH)
    lines.append(sum(check(make(d)) for _ in range(iterations)))
lines.append(check(long_lived))
dt = time.perf_counter() - t
expected = [2 ** (MAX_DEPTH + 2) - 1]
expected += [2 ** (MAX_DEPTH - d + MIN_DEPTH) * (2 ** (d + 1) - 1)
             for d in range(MIN_DEPTH, MAX_DEPTH + 1, 2)]
expected.append(2 ** (MAX_DEPTH + 1) - 1)
print(json.dumps({"workload": "binary_trees", "params": {"max_depth": MAX_DEPTH}, "result": lines,
                  "valid": lines == expected, "compute_seconds": dt}))
