"""Trusted (root, inside WSL): sample Host-side resource use of both sandboxes every 0.5 s.
Writes JSONL: wall time, per-instance cumulative CPU seconds / memory / I/O, Host MemAvailable and CPU.
Usage: python3 scripts/host_sampler.py --out results/<dir>/host_samples.jsonl [--seconds N]
Stop with Ctrl+C or SIGTERM."""
import argparse
import json
import pathlib
import signal
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'sandbox'))
from gateway import safe_sample  # noqa: E402  (same counters the Gateway uses per call)

SESSIONS = [{'runtime': 'container', 'instance': 'python-container'},
            {'runtime': 'vm', 'instance': 'python-vm'}]


def host_counters():
    meminfo = dict(line.split(':', 1) for line in open('/proc/meminfo'))
    cpu = [int(x) for x in open('/proc/stat').readline().split()[1:]]
    return {'mem_available_bytes': int(meminfo['MemAvailable'].split()[0]) * 1024,
            'mem_total_bytes': int(meminfo['MemTotal'].split()[0]) * 1024,
            'cpu_busy_ticks': sum(cpu) - cpu[3] - cpu[4], 'cpu_total_ticks': sum(cpu)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', required=True, type=pathlib.Path)
    parser.add_argument('--interval', type=float, default=0.5)
    parser.add_argument('--seconds', type=float, default=0, help='0 = until stopped')
    parser.add_argument('--stop-file', type=pathlib.Path, help='stop when this file appears')
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    running = [True]
    signal.signal(signal.SIGTERM, lambda *_: running.__setitem__(0, False))
    end = time.monotonic() + args.seconds if args.seconds else None
    next_tick = time.monotonic()
    with args.out.open('a', encoding='utf-8') as f:
        try:
            while (running[0] and (end is None or time.monotonic() < end)
                   and not (args.stop_file and args.stop_file.exists())):
                row = {'t_wall': time.time(), 'host': host_counters()}
                for s in SESSIONS:
                    row[s['runtime']] = safe_sample(s)
                f.write(json.dumps(row) + '\n')
                f.flush()
                next_tick += args.interval
                time.sleep(max(0, next_tick - time.monotonic()))
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
