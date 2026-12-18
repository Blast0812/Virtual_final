"""Start/stop the WSL Host sampler (scripts/host_sampler.py, root) from a Windows experiment runner."""
import contextlib
import pathlib
import subprocess
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]


def to_wsl(path):
    p = pathlib.Path(path).resolve()
    return '/mnt/' + p.drive[0].lower() + p.as_posix()[2:]


@contextlib.contextmanager
def host_sampler(out_jsonl, interval=0.5):
    out_jsonl = pathlib.Path(out_jsonl).resolve()
    stop = out_jsonl.with_suffix('.stop')
    stop.unlink(missing_ok=True)
    proc = subprocess.Popen(['wsl', '-d', 'Ubuntu', '-u', 'root', '--exec', 'python3',
                             to_wsl(ROOT / 'scripts' / 'host_sampler.py'), '--out', to_wsl(out_jsonl),
                             '--interval', str(interval), '--stop-file', to_wsl(stop)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.5)  # let the first samples land before the experiment starts
    try:
        yield out_jsonl
    finally:
        time.sleep(1.0)  # a trailing sample after the last run
        stop.touch()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
        stop.unlink(missing_ok=True)
