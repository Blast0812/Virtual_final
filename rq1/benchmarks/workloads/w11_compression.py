# W11 compression: zlib compress/decompress of generated text; cf. SeBS "compression" benchmark.
import hashlib, json, random, time, zlib
rng = random.Random(11)
words = ["sandbox", "agent", "container", "virtual", "machine", "python", "kernel", "data",
         "tool", "workspace", "latency", "recovery", "isolation", "benchmark", "result"]
text = " ".join(rng.choice(words) + str(rng.randrange(1000)) for _ in range(800_000)).encode()
t = time.perf_counter()
packed = zlib.compress(text, 6)
unpacked = zlib.decompress(packed)
dt = time.perf_counter() - t
print(json.dumps({"workload": "compression", "params": {"input_bytes": len(text), "level": 6},
                  "result": {"ratio": round(len(text) / len(packed), 4)},
                  "valid": hashlib.sha256(unpacked).digest() == hashlib.sha256(text).digest(),
                  "compute_seconds": dt}))
