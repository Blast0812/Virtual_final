# W08 csv_analysis: generate -> write -> parse -> group-by analysis of a CSV file in /workspace.
# Modeled on agent data-analysis tasks (InfiAgent-DABench style) using only the stdlib csv module.
import csv, hashlib, json, os, random, shutil, statistics, time
ROWS = 200_000
work = os.path.join(os.getcwd(), "rq1-scratch-csv")
os.makedirs(work, exist_ok=True)
path = os.path.join(work, "sales.csv")
REGIONS = ["north", "south", "east", "west", "central"]
CATEGORIES = ["books", "games", "tools", "food", "toys", "music", "garden", "sports"]
phase = {}
t0 = time.perf_counter()
rng = random.Random(2026)
with open(path, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["order_id", "month", "region", "category", "qty", "unit_price", "discount"])
    for i in range(ROWS):
        w.writerow([i, rng.randint(1, 12), rng.choice(REGIONS), rng.choice(CATEGORIES),
                    rng.randint(1, 20), "%.2f" % rng.uniform(1, 500), rng.choice([0, 0, 0.05, 0.1, 0.2])])
t1 = time.perf_counter()
with open(path, newline="") as f:
    rows = list(csv.DictReader(f))
t2 = time.perf_counter()
revenue_by_region, prices_by_cat, orders_by_month = {}, {}, {}
for r in rows:
    rev = int(r["qty"]) * float(r["unit_price"]) * (1 - float(r["discount"]))
    revenue_by_region[r["region"]] = revenue_by_region.get(r["region"], 0.0) + rev
    prices_by_cat.setdefault(r["category"], []).append(float(r["unit_price"]))
    orders_by_month[r["month"]] = orders_by_month.get(r["month"], 0) + 1
answer = {
    "revenue_by_region": {k: round(v, 2) for k, v in sorted(revenue_by_region.items())},
    "median_price_by_category": {k: round(statistics.median(v), 2) for k, v in sorted(prices_by_cat.items())},
    "top_month": max(orders_by_month.items(), key=lambda kv: (kv[1], kv[0]))[0],
}
t3 = time.perf_counter()
size = os.path.getsize(path)
shutil.rmtree(work)
digest = hashlib.sha256(json.dumps(answer, sort_keys=True).encode()).hexdigest()[:16]
EXPECTED = "7eef9a4579bc4dc2"  # frozen from host calibration run
print(json.dumps({"workload": "csv_analysis", "params": {"rows": ROWS},
                  "result": {"file_bytes": size, "sha256_16": digest, "top_month": answer["top_month"]},
                  "phases": {"generate_write": t1 - t0, "read_parse": t2 - t1, "analyze": t3 - t2},
                  "valid": EXPECTED is None or digest == EXPECTED, "compute_seconds": t3 - t0}))
