# W10 file_io: sequential write+fsync / read-back and small-file metadata ops in /workspace
# (fio/dd-style, cf. Felter et al. 2015; FunctionBench "dd"). Read-back may hit the guest page cache.
import hashlib, json, os, shutil, time
FILES, FILE_MIB, SMALL = 8, 8, 2000
work = os.path.join(os.getcwd(), "rq1-scratch-io")
os.makedirs(work, exist_ok=True)
chunk = (bytes(range(256)) * 4096)  # 1 MiB deterministic block
t0 = time.perf_counter()
for i in range(FILES):
    with open(os.path.join(work, "big%d.bin" % i), "wb") as f:
        for _ in range(FILE_MIB):
            f.write(chunk)
        f.flush()
        os.fsync(f.fileno())
t1 = time.perf_counter()
h = hashlib.sha256()
for i in range(FILES):
    with open(os.path.join(work, "big%d.bin" % i), "rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
t2 = time.perf_counter()
small = b"x" * 4096
for i in range(SMALL):
    with open(os.path.join(work, "s%d" % i), "wb") as f:
        f.write(small)
total = 0
for i in range(SMALL):
    p = os.path.join(work, "s%d" % i)
    total += os.stat(p).st_size
    os.remove(p)
t3 = time.perf_counter()
shutil.rmtree(work)
mib = FILES * FILE_MIB
expected = hashlib.sha256(chunk * mib).hexdigest()
print(json.dumps({"workload": "file_io", "params": {"files": FILES, "file_mib": FILE_MIB, "small_files": SMALL},
                  "result": {"seq_write_mib_s": mib / (t1 - t0), "seq_read_mib_s": mib / (t2 - t1),
                             "small_file_ops_s": 2 * SMALL / (t3 - t2)},
                  "phases": {"seq_write_fsync": t1 - t0, "seq_read": t2 - t1, "small_files": t3 - t2},
                  "valid": h.hexdigest() == expected and total == SMALL * 4096,
                  "compute_seconds": t3 - t0}))
