"""L3a (root in WSL, no LLM): sandbox lifecycle create -> start -> ready -> stop -> delete, with 1/2/4 parallel instances.
ready = the first successful noop through the same execution path the Gateway uses (gateway.execute: systemd-run
as UID 10001 + runner.py), so a VM only counts as ready when the agent tool would actually work.
Only creates/deletes instances named l3-* carrying user.ai-sandbox=l3; never touches python-container / python-vm.
Usage: python3 scripts/l3_lifecycle.py --rounds 20 --warmup 1 --levels 1,2,4 --seed 2031 --out results/l3/l3a
"""
import argparse
import csv
import json
import os
import pathlib
import random
import subprocess
import sys
import threading
import time
import uuid

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'sandbox'))
sys.path.insert(0, str(ROOT / 'scripts'))
import gateway  # noqa: E402
from l3_golden import BASE, GOLDEN, MARK, incus, init_args, prepare, wait_exec  # noqa: E402

TICKS = os.sysconf('SC_CLK_TCK')
SETTLE_S = 10
FIELDS = ['round', 'warmup', 'variant', 'runtime', 'parallel', 'index', 'instance', 'create_s', 'start_cmd_s', 'prepare_s',
          'start_to_ready_s', 'create_to_ready_s', 'ready_attempts', 'first_exec_s', 'boot_host_cpu_s',
          'host_mem_ready_mib', 'host_mem_settled_mib', 'stop_s', 'stop_forced', 'delete_s', 'lifecycle_total_s',
          'group_all_ready_s', 'group_memavail_drop_mib', 'group_host_cpu_busy_s', 'error', 't_wall_start']


def host_state():
    mem = dict(line.split(':', 1) for line in open('/proc/meminfo'))
    cpu = [int(x) for x in open('/proc/stat').readline().split()[1:]]
    return {'memavail_mib': int(mem['MemAvailable'].split()[0]) / 1024,
            'busy_s': (sum(cpu) - cpu[3] - cpu[4]) / TICKS}


def instance_up(row, image, variant, t_group, ready_times):
    name, runtime = row['instance'], row['runtime']
    session = {'id': name, 'runtime': runtime, 'instance': name}
    t0 = time.monotonic()
    incus(*init_args(image, name, runtime), timeout=600)
    row['create_s'] = time.monotonic() - t0
    t1 = time.monotonic()
    incus('start', name, timeout=300)
    row['start_cmd_s'] = time.monotonic() - t1
    if variant == 'base':
        wait_exec(name)
        t2 = time.monotonic()
        prepare(name)
        row['prepare_s'] = time.monotonic() - t2
    attempts, deadline = 0, t1 + 300
    while True:
        attempts += 1
        try:
            payload = gateway.execute(session, {'code': 'pass', 'timeout_seconds': 5})
            if payload.get('exit_code') == 0:
                break
        except (RuntimeError, OSError, subprocess.SubprocessError):
            pass
        if time.monotonic() > deadline:
            raise RuntimeError('not ready after 300 s')
        time.sleep(0.1)
    now = time.monotonic()
    row.update(start_to_ready_s=now - t1, create_to_ready_s=now - t0, ready_attempts=attempts,
               first_exec_s=payload['host_tool_latency_seconds'])
    ready_times.append(now - t_group)
    sample = gateway.host_sample(session)  # since the instance started: its boot CPU cost
    row['boot_host_cpu_s'] = sample['cpu_s']
    row['host_mem_ready_mib'] = sample['memory_bytes'] / 2**20
    return session


def instance_down(row):
    name = row['instance']
    t0 = time.monotonic()
    forced = incus('stop', name, '--timeout=60', check=False, timeout=120).returncode != 0
    if forced:
        incus('stop', name, '--force', timeout=120)
    row['stop_s'], row['stop_forced'] = time.monotonic() - t0, forced
    t1 = time.monotonic()
    incus('delete', name, timeout=300)
    row['delete_s'] = time.monotonic() - t1


def run_group(rnd, warmup, variant, runtime, n):
    image = GOLDEN[runtime] if variant == 'golden' else BASE[runtime]
    tag = uuid.uuid4().hex[:4]
    rows = [{'round': rnd, 'warmup': warmup, 'variant': variant, 'runtime': runtime, 'parallel': n, 'index': i,
             'instance': f'l3-{runtime[0]}-{rnd}-{n}-{i}-{tag}', 'error': '', 't_wall_start': time.time()}
            for i in range(n)]
    sessions, ready_times, errors = {}, [], []
    before = host_state()
    t_group = time.monotonic()

    def up(row):
        try:
            sessions[row['instance']] = instance_up(row, image, variant, t_group, ready_times)
        except Exception as e:  # recorded, never hidden
            row['error'] = f'up: {e}'[:300]
            errors.append(e)

    threads = [threading.Thread(target=up, args=(r,)) for r in rows]
    [t.start() for t in threads]
    [t.join() for t in threads]
    all_ready = max(ready_times) if len(ready_times) == n else None
    time.sleep(SETTLE_S)
    for row in rows:
        s = sessions.get(row['instance'])
        if s:
            row['host_mem_settled_mib'] = gateway.safe_sample(s)['memory_bytes'] / 2**20
    after_ready = host_state()

    def down(row):
        try:
            instance_down(row)
        except Exception as e:
            row['error'] += f' down: {e}'[:300]

    threads = [threading.Thread(target=down, args=(r,)) for r in rows]
    [t.start() for t in threads]
    [t.join() for t in threads]
    for row in rows:  # safety net: remove anything of ours left behind
        if incus('info', row['instance'], check=False).returncode == 0:
            incus('delete', row['instance'], '--force', check=False)
        if not row['error'] and row.get('delete_s') is not None:
            row['lifecycle_total_s'] = row['create_to_ready_s'] + row['stop_s'] + row['delete_s']
        row.update(group_all_ready_s=all_ready,
                   group_memavail_drop_mib=before['memavail_mib'] - after_ready['memavail_mib'],
                   group_host_cpu_busy_s=after_ready['busy_s'] - before['busy_s'])
    return rows


def leftovers():
    data = json.loads(incus('list', '--format=json').stdout)
    return [i['name'] for i in data if i['name'].startswith('l3-') and i['config'].get('user.ai-sandbox') == MARK]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--rounds', type=int, default=20)
    ap.add_argument('--warmup', type=int, default=1)
    ap.add_argument('--levels', default='1,2,4')
    ap.add_argument('--runtimes', default='container,vm')
    ap.add_argument('--variant', choices=['golden', 'base'], default='golden')
    ap.add_argument('--seed', type=int, default=2031)
    ap.add_argument('--out', default=str(ROOT / 'results' / 'l3' / 'l3a'))
    args = ap.parse_args()
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name in leftovers():
        incus('delete', name, '--force')
    stamp = time.strftime('%Y%m%dT%H%M%S')
    levels = [int(x) for x in args.levels.split(',')]
    runtimes = args.runtimes.split(',')
    json.dump({**vars(args), 'stamp': stamp, 'settle_s': SETTLE_S, 'golden': GOLDEN, 'base': BASE,
               'kernel': os.uname().release, 'incus': incus('version').stdout.strip()},
              open(out / f'config-{args.variant}-{stamp}.json', 'w'), indent=1)
    path = out / f'l3a-{args.variant}-{stamp}.csv'
    rng = random.Random(args.seed)
    with open(path, 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for rnd in range(1 - args.warmup, args.rounds + 1):
            plan = [(rt, n) for rt in runtimes for n in levels]
            rng.shuffle(plan)
            for rt, n in plan:
                rows = run_group(rnd, rnd <= 0, args.variant, rt, n)
                w.writerows(rows)
                f.flush()
                ok = [r for r in rows if not r['error']]
                print(f'round {rnd} {rt} x{n}: ready ' +
                      ', '.join(f"{r['create_to_ready_s']:.2f}s" for r in ok) +
                      (f" | errors {len(rows) - len(ok)}: {rows[0]['error']}" if len(ok) < len(rows) else ''), flush=True)
    left = leftovers()
    print('wrote', path, '| leftover l3 instances:', left)


if __name__ == '__main__':
    main()
