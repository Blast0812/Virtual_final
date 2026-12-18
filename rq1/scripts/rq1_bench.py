"""L1: fixed workloads, no LLM. Container vs VM, interleaved in a seeded random order.

Per call it records outer timing (client RTT, Gateway), inner timing (guest), inner resources
(guest_profile) and outer resources (host_profile); a Host sampler runs every 0.5 s alongside.
Usage (Windows):  python -B scripts/rq1_bench.py --rounds 1 --repeats 5 --warmup 3 --out results/l1-pilot
"""
import argparse
import csv
import datetime
import hashlib
import json
import pathlib
import platform
import random
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'agent'))
from mcp_sandbox_server import Sandbox  # noqa: E402
from sampler_ctl import host_sampler  # noqa: E402

WORKLOADS = {'noop': 'w00_noop.py', 'primes': 'w01_primes.py', 'nbody': 'w02_nbody.py',
             'binary_trees': 'w05_binary_trees.py', 'json': 'w07_json.py',
             'csv_analysis': 'w08_csv_analysis.py', 'sqlite': 'w09_sqlite.py',
             'file_io': 'w10_file_io.py', 'compression': 'w11_compression.py'}
RUNTIMES = ['container', 'vm']
FIELDS = ['round', 'order_index', 'runtime', 'workload', 'repeat', 'warmup', 't_wall_start',
          'valid', 'exit_code', 'termination_reason', 'compute_s', 'guest_exec_s', 'host_tool_s',
          'client_rtt_s', 'per_call_overhead_s',
          'guest_rusage_user_s', 'guest_rusage_sys_s', 'guest_rusage_maxrss_kib',
          'guest_rusage_read_blocks', 'guest_rusage_write_blocks',
          'guest_cgroup_cpu_usage_s', 'guest_cgroup_memory_peak_bytes', 'guest_cgroup_pids_peak',
          'host_cpu_s', 'host_memory_before_bytes', 'host_memory_after_bytes',
          'host_io_read_bytes', 'host_io_write_bytes', 'host_cpu_over_guest_cpu',
          'workload_sha256', 'error']


def one_call(sandbox, code):
    started_wall, started = time.time(), time.perf_counter()
    try:
        result = sandbox.execute(code)
    except OSError as error:
        return started_wall, time.perf_counter() - started, {'error': f'{type(error).__name__}: {error}'}
    return started_wall, time.perf_counter() - started, result


def row_for(meta, started_wall, rtt, result, sha):
    out = {}
    if result.get('exit_code') == 0 and result.get('stdout'):
        try:
            out = json.loads(result['stdout'].strip().splitlines()[-1])
        except json.JSONDecodeError:
            pass
    g, h = result.get('guest_profile') or {}, result.get('host_profile') or {}
    compute = out.get('compute_seconds')
    guest_cpu = (g.get('rusage_user_s') or 0) + (g.get('rusage_sys_s') or 0)
    row = dict(meta, t_wall_start=started_wall, valid=out.get('valid'),
               exit_code=result.get('exit_code'), termination_reason=result.get('termination_reason'),
               compute_s=compute, guest_exec_s=result.get('guest_execution_seconds'),
               host_tool_s=result.get('host_tool_latency_seconds'), client_rtt_s=rtt,
               per_call_overhead_s=rtt - compute if compute is not None else None,
               workload_sha256=sha, error=result.get('error') or h.get('error'),
               host_cpu_over_guest_cpu=(h['host_cpu_s'] / guest_cpu
                                        if guest_cpu > 0.05 and 'host_cpu_s' in h else None))
    for k in ('rusage_user_s', 'rusage_sys_s', 'rusage_maxrss_kib', 'rusage_read_blocks',
              'rusage_write_blocks', 'cgroup_cpu_usage_s', 'cgroup_memory_peak_bytes', 'cgroup_pids_peak'):
        row['guest_' + k] = g.get(k)
    for k in ('host_cpu_s', 'host_memory_before_bytes', 'host_memory_after_bytes',
              'host_io_read_bytes', 'host_io_write_bytes'):
        row[k] = h.get(k)
    return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--rounds', type=int, default=1, help='repeat the whole schedule (e.g. after WSL restarts)')
    parser.add_argument('--repeats', type=int, default=5, help='measured calls per workload x runtime per round')
    parser.add_argument('--warmup', type=int, default=3, help='discarded calls per workload x runtime per round')
    parser.add_argument('--seed', type=int, default=2026)
    parser.add_argument('--round-start', type=int, default=1, help='label of the first round (rounds run in separate WSL boots)')
    parser.add_argument('--workloads', default=','.join(WORKLOADS))
    parser.add_argument('--out', type=pathlib.Path, default=ROOT / 'results' / 'l1-pilot')
    args = parser.parse_args()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    names = args.workloads.split(',')
    codes = {n: (ROOT / 'benchmarks' / 'workloads' / WORKLOADS[n]).read_text(encoding='utf-8') for n in names}
    shas = {n: hashlib.sha256(c.encode()).hexdigest() for n, c in codes.items()}
    sandboxes = {r: Sandbox(r, None) for r in RUNTIMES}
    rng = random.Random(args.seed)
    stamp = f'{datetime.datetime.now():%Y%m%dT%H%M%S}'
    csv_path = args.out / f'rq1-l1-{stamp}.csv'
    (args.out / f'config-{stamp}.json').write_text(json.dumps({
        'args': {k: str(v) for k, v in vars(args).items()}, 'workload_sha256': shas,
        'controller': platform.platform(), 'python': platform.python_version()}, indent=1), encoding='utf-8')
    with host_sampler(args.out / f'host-samples-{stamp}.jsonl'), \
            csv_path.open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        for rnd in range(args.round_start, args.round_start + args.rounds):
            # warm-up block, then measured blocks; each block shuffled -> runtimes interleaved
            schedule = []
            for rep in range(-args.warmup + 1, args.repeats + 1):
                block = [(n, r) for n in names for r in RUNTIMES]
                rng.shuffle(block)
                schedule += [(n, r, rep) for n, r in block]
            for index, (name, runtime, rep) in enumerate(schedule, 1):
                started_wall, rtt, result = one_call(sandboxes[runtime], codes[name])
                meta = {'round': rnd, 'order_index': index, 'runtime': runtime, 'workload': name,
                        'repeat': rep, 'warmup': rep <= 0}
                writer.writerow(row_for(meta, started_wall, rtt, result, shas[name]))
                f.flush()
                if index % 20 == 0 or index == len(schedule):
                    print(f'round {rnd}: {index}/{len(schedule)}', flush=True)
    print('wrote', csv_path)


if __name__ == '__main__':
    main()
