"""Run the L2 agent suite: tasks x runtimes x repeats, interleaved in a seeded random order,
with a Codex plan-usage check before every run (stops early to protect the user's quota).
Usage: python -B agent/run_batch.py --repeats 5 --out results/agent-l2-pilot
"""
import argparse
import json
import pathlib
import random
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'agent'))
from codex_usage import read_usage  # noqa: E402
from sampler_ctl import host_sampler  # noqa: E402

TASKS = ['A01_primes', 'A03_binary_trees', 'A06_file_io',
         'B01_groupby_sum', 'B05_join', 'B06_missing_trend',
         'C03_prime_fib', 'C04_separate_paren_groups', 'C05_fib4']
RUNTIMES = ['container', 'vm']


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--repeats', type=int, default=5)
    parser.add_argument('--out', type=pathlib.Path, default=ROOT / 'results' / 'agent-l2-pilot')
    parser.add_argument('--seed', type=int, default=2026)
    parser.add_argument('--max-weekly-pct', type=float, default=80)
    parser.add_argument('--max-five-hour-pct', type=float, default=90)
    parser.add_argument('--mode', choices=['fixed', 'lifecycle'], default='fixed')
    parser.add_argument('--tasks', help='comma-separated subset of task ids (default: all 9)')
    args = parser.parse_args()
    tasks = args.tasks.split(',') if args.tasks else TASKS
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    usage_log = args.out / 'usage.jsonl'
    rng = random.Random(args.seed)
    plan = []
    for repeat in range(1, args.repeats + 1):
        block = [(t, r) for t in tasks for r in RUNTIMES]
        rng.shuffle(block)  # interleave runtimes/tasks within each repeat block
        plan += [(t, r, repeat) for t, r in block]
    (args.out / 'plan.json').write_text(json.dumps(plan, indent=0), encoding='utf-8')

    with host_sampler(args.out / 'host_samples.jsonl'):
        return run_plan(args, plan, usage_log)


def run_plan(args, plan, usage_log):
    for index, (task, runtime, repeat) in enumerate(plan, 1):
        usage = read_usage()
        usage.update(index=index, before=f'{task}/{runtime}/r{repeat}')
        with usage_log.open('a', encoding='utf-8') as f:
            f.write(json.dumps(usage) + '\n')
        if (usage['weekly_used_pct'] >= args.max_weekly_pct
                or usage['five_hour_used_pct'] >= args.max_five_hour_pct or usage['rate_limit_reached']):
            print(f'STOP before run {index}/{len(plan)}: usage {usage}', flush=True)
            return 2
        print(f'[{index}/{len(plan)}] {task} {runtime} r{repeat} '
              f'(5h {usage["five_hour_used_pct"]}%, week {usage["weekly_used_pct"]}%)', flush=True)
        result = subprocess.run([sys.executable, '-B', str(ROOT / 'agent' / 'run_codex_task.py'),
                                 '--runtime', runtime, '--task', str(ROOT / 'tasks' / f'{task}.json'),
                                 '--repeat', str(repeat), '--out', str(args.out), '--mode', args.mode],
                                capture_output=True, text=True, encoding='utf-8')
        tail = (result.stdout or result.stderr).strip().splitlines()[-9:]
        print('   ' + ' '.join(l.strip() for l in tail), flush=True)
    usage = read_usage()
    usage.update(index=len(plan) + 1, before='end')
    with usage_log.open('a', encoding='utf-8') as f:
        f.write(json.dumps(usage) + '\n')
    print(f'DONE {len(plan)} runs; final usage 5h {usage["five_hour_used_pct"]}%, '
          f'week {usage["weekly_used_pct"]}%', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
