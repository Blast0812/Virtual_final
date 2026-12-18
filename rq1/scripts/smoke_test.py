"""Trusted end-to-end acceptance test; reads tokens locally but never logs them."""
import csv
import argparse
import importlib.util
import json
import pathlib
import subprocess
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / 'results'
spec = importlib.util.spec_from_file_location('client', ROOT / 'sandbox/client.py')
client = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client)


def post(token, body):
    request = urllib.request.Request('http://127.0.0.1:8765/v1/execute',
              data=json.dumps(body).encode(),
              headers={'Authorization': 'Bearer '+token, 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', choices=['container', 'vm'])
    args = parser.parse_args()
    sessions = json.loads(pathlib.Path('/var/lib/ai-sandbox/sessions.json').read_text())
    if args.runtime:
        sessions = [s for s in sessions if s['runtime'] == args.runtime]
    OUT.mkdir(exist_ok=True)
    records = []
    benchmarks = []
    def record(runtime, test, result):
        records.append({'runtime': runtime, 'test': test, 'result': result})
        with (OUT / 'smoke-history.jsonl').open('a', encoding='utf-8') as log:
            log.write(json.dumps({'time': time.time(), **records[-1]})+'\n')
        (OUT / 'smoke-results.json').write_text(json.dumps(records, indent=2), encoding='utf-8')
        short = dict(result)
        if len(short.get('stdout', '')) > 1000:
            short['stdout'] = short['stdout'][:100] + '... [truncated in console only]'
        print(runtime, test, json.dumps(short), flush=True)

    assert post('invalid', {'code': 'print(1)'})[0] == 401
    for session in sessions:
        runtime, token = session['runtime'], session['token']
        def execute(label, code, timeout=5):
            result = client.execute_python(code, token=token, timeout_seconds=timeout)
            record(runtime, label, result)
            return result
        for body in ({'code': 'print(1)', 'instance': 'host'},
                     {'code': 'print(1)', 'timeout_seconds': 999},
                     {'code': 'x'*24001}):
            status, body_result = post(token, body)
            record(runtime, 'reject_invalid_request', {'status': status, **body_result})
            assert status == 400
        result = execute('hello', 'print("Hello from AI Agent Sandbox")')
        assert result['stdout'] == 'Hello from AI Agent Sandbox\n' and result['exit_code'] == 0
        result = execute('identity', '''import os, sys, json, pathlib
cg = pathlib.Path('/sys/fs/cgroup') / pathlib.Path('/proc/self/cgroup').read_text().strip().split('::', 1)[1].lstrip('/')
print(json.dumps({'uid': os.getuid(), 'gid': os.getgid(), 'cwd': os.getcwd(),
 'python': sys.version.split()[0], 'kernel': os.uname().release,
 'host_mount_present': pathlib.Path('/mnt/c/Users').exists(),
 'incus_socket_present': pathlib.Path('/var/lib/incus/unix.socket').exists(),
 'network_devices': sorted(p.name for p in pathlib.Path('/sys/class/net').iterdir()),
 'execution_memory_max': (cg/'memory.max').read_text().strip(),
 'execution_pids_max': (cg/'pids.max').read_text().strip(),
 'no_new_privs': next(s for s in pathlib.Path('/proc/self/status').read_text().splitlines() if s.startswith('NoNewPrivs:'))}))''')
        identity = json.loads(result['stdout'])
        assert identity['uid'] == 10001 and identity['gid'] == 10001
        assert identity['cwd'] == '/workspace' and identity['python'] == '3.12.3'
        assert not identity['host_mount_present'] and not identity['incus_socket_present']
        assert identity['network_devices'] == ['lo']
        assert identity['execution_memory_max'] == str(512*1024*1024)
        assert identity['execution_pids_max'] == '64'
        assert identity['no_new_privs'].split()[-1] == '1'
        result = execute('write_workspace', f"from pathlib import Path; Path('/workspace/session.txt').write_text('{runtime}'); print('workspace writable')")
        assert result['exit_code'] == 0
        result = execute('readonly_root', "from pathlib import Path; Path('/etc/ai-sandbox-probe').write_text('forbidden')")
        assert result['exit_code'] != 0 and ('PermissionError' in result['stderr'] or 'Read-only' in result['stderr'])
        result = execute('python_error', "import sys; print('expected stderr', file=sys.stderr); raise ValueError('controlled test')")
        assert result['exit_code'] != 0 and 'expected stderr' in result['stderr']
        for repeat in range(1, 4):
            result = execute('primes_'+str(repeat), (ROOT/'examples/primes.py').read_text())
            answer = json.loads(result['stdout'])
            assert result['exit_code'] == 0 and answer['primes_below_100000'] == 9592
            benchmarks.append({'runtime': runtime, 'repeat': repeat,
                'primes': answer['primes_below_100000'],
                'guest_compute_seconds': answer['guest_compute_seconds'],
                'guest_execution_seconds': result['guest_execution_seconds'],
                'host_tool_latency_seconds': result['host_tool_latency_seconds']})
        result = execute('timeout', 'import time; time.sleep(10)', 0.5)
        assert result['termination_reason'] == 'timeout'
        result = execute('output_limit', "while True: print('x'*4096)")
        assert result['termination_reason'] == 'output_limit'
        assert len(result['stdout'].encode()) + len(result['stderr'].encode()) <= 65536
        # Escaping a POSIX process group must not escape systemd's service cgroup.
        result = execute('descendant_cleanup', '''import subprocess, sys
subprocess.Popen([sys.executable, '-c', "import time,pathlib; time.sleep(1); pathlib.Path('/workspace/escaped-marker').write_text('bad')"],
                 start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print('spawned child')''')
        assert result['exit_code'] == 0
        time.sleep(1.3)
        result = execute('descendant_cleanup_check', "from pathlib import Path; print(Path('/workspace/escaped-marker').exists())")
        assert result['stdout'] == 'False\n'
    for session in sessions:
        result = client.execute_python("from pathlib import Path; print(Path('/workspace/session.txt').read_text())", token=session['token'])
        record(session['runtime'], 'workspace_isolation', result)
        assert result['stdout'] == session['runtime']+'\n'
    with (OUT / 'rq1-smoke.csv').open('w', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=list(benchmarks[0]))
        writer.writeheader()
        writer.writerows(benchmarks)
    inspect = subprocess.run(['incus', '--project', 'ai-sandbox', 'list', '--format=json'],
                             text=True, capture_output=True, check=True)
    (OUT / 'instances.json').write_text(inspect.stdout)
    print('PASS:', len(records), 'acceptance records;', len(benchmarks), 'smoke workload measurements', flush=True)


if __name__ == '__main__':
    main()
