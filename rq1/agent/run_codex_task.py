"""Trusted experiment runner: one task, one runtime, Codex CLI as the agent.

Everything except --runtime is fixed (prompt, AGENTS.md, model, tools, Codex flags).
Outer profiling: wall-clock of every Codex JSON event + every MCP tool call (mcp log).
Usage (Windows):  python -B agent/run_codex_task.py --runtime container --task tasks/B01_groupby_sum.json
"""
import argparse
import datetime
import json
import pathlib
import re
import shutil
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'agent'))
from mcp_sandbox_server import LifecycleSandbox, Sandbox  # noqa: E402

MODEL = 'gpt-6.2-sol'          # pinned for the whole experiment
REASONING_EFFORT = 'medium'
DISABLED_FEATURES = ['shell_tool', 'unified_exec', 'browser_use', 'browser_use_external',
                     'computer_use', 'apps', 'plugins', 'image_generation', 'multi_agent',
                     'goals', 'tool_suggest', 'sleep_tool', 'hooks', 'view_image', 'in_app_browser',
                     'fast_mode', 'ultrafast_mode']
CODEX_VERSION = subprocess.run([shutil.which('codex'), '--version'], capture_output=True,
                               text=True).stdout.strip()
CLEAN_WORKSPACE = (
    "import os, shutil\n"
    "for n in os.listdir('.'):\n"
    "    p = os.path.join('.', n)\n"
    "    shutil.rmtree(p) if os.path.isdir(p) and not os.path.islink(p) else os.remove(p)\n"
    "print(len(os.listdir('.')))\n")


def trusted_exec(sandbox, code, what):
    result = sandbox.execute(code)
    if result.get('exit_code') != 0:
        raise RuntimeError(f'{what} failed: {result.get("stderr", "")[-500:]}')
    return result['stdout']


def codex_command(runtime, mcp_log, last_message, prompt, mode='fixed', task_file=None, archive_out=None):
    py_args = ['-B', '-I', str(ROOT / 'agent' / 'mcp_sandbox_server.py'),
               '--runtime', runtime, '--log', str(mcp_log)]
    workdir = ROOT / 'agent' / 'codex_workdir'
    if mode == 'lifecycle':
        workdir = ROOT / 'agent' / 'codex_workdir_l3b'
        py_args += ['--mode', 'lifecycle', '--task-file', str(task_file)]
        if archive_out:
            py_args += ['--archive', 'solution.py', '--archive-out', str(archive_out)]
    cmd = [shutil.which('codex'), 'exec', '--json', '--ephemeral', '--skip-git-repo-check',
           '--ignore-user-config', '--ignore-rules', '--color', 'never',
           '-C', str(workdir), '-s', 'read-only', '-m', MODEL,
           '-c', f'model_reasoning_effort="{REASONING_EFFORT}"',
           '-c', 'approval_policy="never"', '-c', 'web_search="disabled"',
           '-c', 'service_tier="default"',  # never the "priority" (fast) tier
           '-c', f'mcp_servers.sandbox.command={json.dumps(sys.executable)}',
           '-c', 'mcp_servers.sandbox.args=' + json.dumps(py_args),
           '-c', 'mcp_servers.sandbox.tool_timeout_sec=60',
           # only our own sandbox tools are pre-approved; built-in tools stay blocked
           '-c', 'mcp_servers.sandbox.default_tools_approval_mode="approve"',
           '-o', str(last_message)]
    for feature in DISABLED_FEATURES:
        cmd += ['--disable', feature]
    return cmd + ['-']  # prompt via stdin: codex.cmd truncates multi-line arguments on Windows


def normalize(text):
    return re.sub(r'[\s`"\']', '', text or '').lower()


def grade(task, answer, reference, calls, sandbox, archived=None):
    """Returns (correct, detail). Graders never trust the model's own claim alone.
    archived: lifecycle mode, solution.py copied out of the agent's sandbox before it was stopped;
    it is graded in the fixed sandbox of the same runtime."""
    grader = task['grader']
    if grader['type'] == 'humaneval' and archived is not None:
        if not archived.exists():
            return False, {'archived_solution': False}
        trusted_exec(sandbox, CLEAN_WORKSPACE, 'workspace cleanup')
        trusted_exec(sandbox, f"open('solution.py', 'w').write({archived.read_text(encoding='utf-8')!r})", 'restore solution')
    if grader['type'] == 'workload_valid':
        ran = [c for c in calls if c['tool'] == 'run_workload' and c.get('workload') == grader['workload']]
        valid = bool(ran) and ran[-1].get('workload_valid') is True
        return valid and normalize(answer) == 'valid=true', {'workload_runs': len(ran)}
    if grader['type'] == 'exact_python':
        return answer is not None and normalize(answer) == normalize(reference), None
    if grader['type'] == 'humaneval':
        code = ("import os\nif not os.path.exists('solution.py'):\n    raise SystemExit('no solution.py')\n"
                "_ns = {}\nexec(open('solution.py').read(), _ns)\n" + grader['test_code'] +
                f"\ncheck(_ns[{grader['entry_point']!r}])\nprint('PASS')\n")
        result = sandbox.execute(code)
        passed = result.get('exit_code') == 0 and 'PASS' in result.get('stdout', '')
        return passed, {'test_exit_code': result.get('exit_code'), 'test_stderr': result.get('stderr', '')[-500:]}
    raise ValueError('unknown grader ' + grader['type'])


def lifecycle_summary(calls):
    ok = [c for c in calls if c.get('ok')]
    by = {}
    for c in ok:
        by.setdefault(c['tool'], []).append(c)
    first = lambda t: by.get(t, [None])[0]
    order = [first(t) and first(t)['wall_start'] for t in ('create_sandbox', 'start_sandbox', 'stop_sandbox', 'delete_sandbox')]
    work = by.get('execute_python', []) + by.get('run_workload', [])
    complete = all(order) and order == sorted(order) and bool(work)
    harness = sum(c.get('harness_s', 0) for c in calls)
    t = lambda tool: sum(c['client_rtt_s'] - c.get('harness_s', 0) for c in by.get(tool, []))
    return {'complete': complete, 'sandboxes_created': len(by.get('create_sandbox', [])),
            'refused_calls': sum(1 for c in calls if not c.get('ok')),
            'create_s': t('create_sandbox'), 'start_s': t('start_sandbox'), 'stop_s': t('stop_sandbox'),
            'delete_s': t('delete_sandbox'), 'work_tool_s': sum(c['client_rtt_s'] for c in work),
            'work_calls': len(work), 'harness_s': harness,
            'ready_attempts': first('start_sandbox') and first('start_sandbox').get('ready_attempts')}


def cleanup_leftovers(runtime):
    """Trusted cleanup after the agent: anything still alive is a protocol miss (recorded), then removed."""
    sb = LifecycleSandbox(runtime, None)
    left = sb.op('list', {})['sandboxes']
    for sid, status in left.items():
        if status == 'Running':
            sb.op('stop', {'sandbox_id': sid})
        sb.op('delete', {'sandbox_id': sid})
    return left


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--runtime', required=True, choices=['container', 'vm'])
    parser.add_argument('--task', required=True, type=pathlib.Path)
    parser.add_argument('--repeat', type=int, default=1)
    parser.add_argument('--out', type=pathlib.Path, default=ROOT / 'results' / 'agent-pilot')
    parser.add_argument('--mode', choices=['fixed', 'lifecycle'], default='fixed')
    args = parser.parse_args()
    args.out = args.out.resolve()  # MCP server runs with another cwd: paths must be absolute
    task = json.loads(args.task.read_text(encoding='utf-8'))
    run_id = f"{datetime.datetime.now():%Y%m%dT%H%M%S}-{task['id']}-{args.runtime}-r{args.repeat}"
    run_dir = args.out / run_id
    run_dir.mkdir(parents=True)
    sandbox = Sandbox(args.runtime, None)

    t0 = time.perf_counter()
    trusted_exec(sandbox, CLEAN_WORKSPACE, 'workspace cleanup')
    if task.get('setup_code'):
        trusted_exec(sandbox, task['setup_code'], 'task setup')
    reference = None
    if task['grader']['type'] == 'exact_python':
        reference = trusted_exec(sandbox, task['grader']['reference_code'], 'reference answer')
    prep_s = time.perf_counter() - t0

    mcp_log, last_message = run_dir / 'mcp_calls.jsonl', run_dir / 'last_message.txt'
    archive = run_dir / 'solution.py' if args.mode == 'lifecycle' and task['grader']['type'] == 'humaneval' else None
    cmd = codex_command(args.runtime, mcp_log, last_message, task['prompt'], args.mode, args.task.resolve(), archive)
    (run_dir / 'command.json').write_text(json.dumps(cmd, indent=1), encoding='utf-8')
    started_wall, started = time.time(), time.perf_counter()
    event_types, item_types, usage = {}, {}, {}
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=open(run_dir / 'codex_stderr.txt', 'w'),
                          stdin=subprocess.PIPE, text=True, encoding='utf-8') as proc, \
            open(run_dir / 'events.jsonl', 'w', encoding='utf-8') as events:
        proc.stdin.write(task['prompt'])
        proc.stdin.close()
        for line in proc.stdout:
            t = time.perf_counter() - started
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                event = {'type': 'non_json', 'text': line.rstrip()}
            events.write(json.dumps({'t_s': t, 'event': event}, ensure_ascii=False) + '\n')
            event_types[event.get('type')] = event_types.get(event.get('type'), 0) + 1
            item = event.get('item') or {}
            if event.get('type') == 'item.completed':
                item_types[item.get('type')] = item_types.get(item.get('type'), 0) + 1
            if isinstance(event.get('usage'), dict):
                for k, v in event['usage'].items():
                    if isinstance(v, (int, float)):
                        usage[k] = usage.get(k, 0) + v
    total_s = time.perf_counter() - started

    text = last_message.read_text(encoding='utf-8') if last_message.exists() else ''
    match = re.findall(r'FINAL_ANSWER:\s*(.+)', text)
    answer = match[-1].strip() if match else None
    calls = [json.loads(l) for l in mcp_log.read_text(encoding='utf-8').splitlines()] if mcp_log.exists() else []
    tool_s = sum(c['client_rtt_s'] for c in calls)
    lifecycle = None
    if args.mode == 'lifecycle':
        lifecycle = lifecycle_summary(calls)
        lifecycle['leftover_sandboxes'] = cleanup_leftovers(args.runtime)
    correct, grade_detail = grade(task, answer, reference, calls, sandbox,
                                  archive if args.mode == 'lifecycle' else None)
    failed_tool_items = sum(1 for l in (run_dir / 'events.jsonl').read_text(encoding='utf-8').splitlines()
                            if '"mcp_tool_call"' in l and '"status": "failed"' in l)
    non_sandbox_items = {k: v for k, v in item_types.items()
                         if k not in ('agent_message', 'reasoning', 'mcp_tool_call', 'todo_list')}
    summary = {
        'run_id': run_id, 'task_id': task['id'], 'group': task['group'], 'runtime': args.runtime,
        'repeat': args.repeat, 'model': MODEL, 'reasoning_effort': REASONING_EFFORT,
        'service_tier': 'default', 'codex_version': CODEX_VERSION,
        'started_utc': datetime.datetime.fromtimestamp(started_wall, datetime.timezone.utc).isoformat(),
        'exit_code': proc.returncode, 'answer': answer, 'reference': reference and reference.strip(),
        'correct': correct, 'grade_detail': grade_detail, 'prep_s': prep_s, 'agent_total_s': total_s,
        'tool_calls': len(calls), 'tool_rtt_sum_s': tool_s,
        'guest_exec_sum_s': sum(c.get('guest_execution_seconds', 0) for c in calls),
        'non_tool_s': total_s - tool_s, 'usage': usage, 'event_types': event_types,
        'item_types': item_types, 'non_sandbox_items': non_sandbox_items,
        'failed_tool_calls': failed_tool_items,
        'llm_service_errors': event_types.get('error', 0),  # e.g. 'model is at capacity' reconnects
        'format_miss': answer is None and bool(text.strip()),
        'used_sandbox': len(calls) > 0,
        'valid_run': (proc.returncode == 0 and failed_tool_items == 0 and not non_sandbox_items
                      and len(calls) > 0),  # the agent must actually have worked inside the sandbox
        'mode': args.mode,
    }
    if lifecycle is not None:
        # The agent itself must have run the whole lifecycle and left nothing behind. A refused call
        # (e.g. delete before stop) is the agent's mistake, counted, not a sandbox failure.
        summary['lifecycle'] = lifecycle
        summary['harness_s'] = lifecycle['harness_s']
        summary['valid_run'] = (proc.returncode == 0 and not non_sandbox_items and lifecycle['complete']
                                and not lifecycle['leftover_sandboxes'])
    (run_dir / 'summary.json').write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding='utf-8')
    with (args.out / 'summary.jsonl').open('a', encoding='utf-8') as f:
        f.write(json.dumps(summary, ensure_ascii=False) + '\n')
    print(json.dumps({k: summary[k] for k in ('run_id', 'valid_run', 'exit_code', 'answer', 'correct', 'agent_total_s',
                                              'tool_calls', 'tool_rtt_sum_s', 'non_sandbox_items')},
                     ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
