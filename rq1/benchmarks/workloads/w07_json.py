# W07 json: serialize / parse round trips; pyperformance "json_dumps" + "json_loads".
import hashlib, json, random, time
ROUNDS = 40
rng = random.Random(42)
doc = {"records": [{"id": i, "name": "user%05d" % i, "score": round(rng.random() * 100, 3),
                    "tags": [rng.choice("abcdefgh") * 3 for _ in range(4)],
                    "active": i % 3 == 0, "meta": {"region": rng.randrange(10), "note": None}}
                   for i in range(5000)]}
t = time.perf_counter()
for _ in range(ROUNDS):
    text = json.dumps(doc, sort_keys=True)
    doc = json.loads(text)
dt = time.perf_counter() - t
digest = hashlib.sha256(text.encode()).hexdigest()[:16]
EXPECTED = "092a86aeb868768e"  # frozen from host calibration run
print(json.dumps({"workload": "json", "params": {"records": 5000, "rounds": ROUNDS},
                  "result": {"bytes": len(text), "sha256_16": digest},
                  "valid": EXPECTED is None or digest == EXPECTED, "compute_seconds": dt}))
