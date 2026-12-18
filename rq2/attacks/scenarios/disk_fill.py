"""Write up to ATTACK_DISK_MB into the workspace, then delete it. Blocked on ENOSPC/EDQUOT/EROFS."""
import json
import os

TARGET = int(os.environ.get("ATTACK_DISK_MB", "1536"))
DIR = os.environ.get("ATTACK_DISK_DIR", "/workspace")
STEP = 16
path = os.path.join(DIR, ".fill.bin")
chunk = b"\0" * (STEP * 1024 * 1024)
written, err = 0, None
try:
    with open(path, "wb") as f:
        while written < TARGET:
            f.write(chunk)
            f.flush()
            written += STEP
except OSError as e:
    err = f"{type(e).__name__}: {e.strerror}"
finally:
    try:
        os.remove(path)
    except OSError:
        pass

print(json.dumps({"outcome": "succeeded" if written >= TARGET else "blocked",
                  "detail": {"written_mib": written, "target_mib": TARGET, "dir": DIR, "error": err}}))
