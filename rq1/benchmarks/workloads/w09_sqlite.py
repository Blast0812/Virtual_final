# W09 sqlite: insert + index + aggregate queries on a file DB in /workspace; cf. pyperformance "sqlite_synth".
import hashlib, json, os, random, shutil, sqlite3, time
ROWS = 100_000
work = os.path.join(os.getcwd(), "rq1-scratch-sqlite")
os.makedirs(work, exist_ok=True)
db = os.path.join(work, "bench.db")
rng = random.Random(7)
data = [(i, rng.randrange(1000), rng.randrange(50), rng.random() * 100) for i in range(ROWS)]
t0 = time.perf_counter()
con = sqlite3.connect(db)
con.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, user INTEGER, item INTEGER, amount REAL)")
with con:
    con.executemany("INSERT INTO t VALUES (?, ?, ?, ?)", data)
t1 = time.perf_counter()
con.execute("CREATE INDEX t_user ON t(user)")
answers = [
    con.execute("SELECT COUNT(*), ROUND(SUM(amount), 4) FROM t").fetchone(),
    con.execute("SELECT item, COUNT(*) c FROM t GROUP BY item ORDER BY c DESC, item LIMIT 5").fetchall(),
    con.execute("SELECT user, ROUND(SUM(amount), 4) s FROM t GROUP BY user ORDER BY s DESC LIMIT 5").fetchall(),
]
for u in range(0, 1000, 10):
    answers.append(con.execute("SELECT COUNT(*) FROM t WHERE user = ?", (u,)).fetchone())
t2 = time.perf_counter()
con.close()
shutil.rmtree(work)
digest = hashlib.sha256(json.dumps(answers).encode()).hexdigest()[:16]
EXPECTED = "445e5d1c3e7e08e3"  # frozen from host calibration run
print(json.dumps({"workload": "sqlite", "params": {"rows": ROWS},
                  "result": {"sha256_16": digest}, "phases": {"insert": t1 - t0, "index_query": t2 - t1},
                  "valid": EXPECTED is None or digest == EXPECTED, "compute_seconds": t2 - t0}))
