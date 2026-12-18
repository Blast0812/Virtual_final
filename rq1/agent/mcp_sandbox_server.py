"""MCP (stdio) tool server that gives an LLM agent a limited interface to ONE sandbox.

The runtime (container | vm) is fixed by the trusted experiment runner via --runtime;
the model cannot choose it. Every call is profiled on the outer (Host/controller) side
and appended to --log as JSONL. Tools:
  - execute_python(code): run model-written Python in the sandbox's /workspace
  - run_workload(name):   run one of our fixed benchmark workloads
With --mode lifecycle (L3b) the agent starts with NO sandbox and manages its own through
create_sandbox / start_sandbox / stop_sandbox / delete_sandbox; execute_python and run_workload then
take a sandbox_id. Image, size and network are fixed by the Gateway; the model never picks them.
"""
import argparse
import hashlib
import json
import pathlib
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
WORKLOADS = {
    'primes': 'w01_primes.py', 'nbody': 'w02_nbody.py', 'binary_trees': 'w05_binary_trees.py',
    'json': 'w07_json.py', 'csv_analysis': 'w08_csv_analysis.py', 'sqlite': 'w09_sqlite.py',
    'file_io': 'w10_file_io.py', 'compression': 'w11_compression.py',
}
TOKEN_DIR = r'\\wsl.localhost\Ubuntu\home\blastb\.config\ai-sandbox'
GATEWAY = 'http://127.0.0.1:8765/v1/execute'
LIFECYCLE = 'http://127.0.0.1:8765/v1/sandboxes/'
TIMEOUT_SECONDS = 10

TOOLS = [
    {
        'name': 'execute_python',
        'description': ('Run Python 3.12 code in your isolated sandbox and return stdout, stderr '
                        'and exit_code. Working directory is /workspace (writable). Standard '
                        'library only, no network, 10 second time limit per call.'),
        'inputSchema': {'type': 'object', 'properties': {'code': {'type': 'string'}},
                        'required': ['code'], 'additionalProperties': False},
    },
    {
        'name': 'run_workload',
        'description': ('Run one of the predefined benchmark workloads in your sandbox. The output '
                        'is a JSON line whose "valid" field says whether the result was correct.'),
        'inputSchema': {'type': 'object',
                        'properties': {'name': {'type': 'string', 'enum': sorted(WORKLOADS)}},
                        'required': ['name'], 'additionalProperties': False},
    },
]

SID = {'sandbox_id': {'type': 'string', 'description': 'id returned by create_sandbox'}}
LIFECYCLE_TOOLS = [
    {'name': 'create_sandbox',
     'description': ('Create a new isolated Python sandbox (fixed image and size, no network). Returns its '
                     'sandbox_id. The new sandbox is stopped; start it before use.'),
     'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False}},
    {'name': 'start_sandbox',
     'description': 'Start a sandbox. Returns when it is ready to run code.',
     'inputSchema': {'type': 'object', 'properties': SID, 'required': ['sandbox_id'], 'additionalProperties': False}},
    {'name': 'execute_python',
     'description': TOOLS[0]['description'],
     'inputSchema': {'type': 'object', 'properties': {**SID, 'code': {'type': 'string'}},
                     'required': ['sandbox_id', 'code'], 'additionalProperties': False}},
    {'name': 'run_workload',
     'description': TOOLS[1]['description'],
     'inputSchema': {'type': 'object', 'properties': {**SID, 'name': {'type': 'string', 'enum': sorted(WORKLOADS)}},
                     'required': ['sandbox_id', 'name'], 'additionalProperties': False}},
    {'name': 'stop_sandbox',
     'description': 'Stop a running sandbox.',
     'inputSchema': {'type': 'object', 'properties': SID, 'required': ['sandbox_id'], 'additionalProperties': False}},
    {'name': 'delete_sandbox',
     'description': 'Delete a stopped sandbox and everything in it.',
     'inputSchema': {'type': 'object', 'properties': SID, 'required': ['sandbox_id'], 'additionalProperties': False}},
]


class Sandbox:
    def __init__(self, runtime, log_path):
        self.runtime = runtime
        self.token = (pathlib.Path(TOKEN_DIR) / f'{runtime}.token').read_text().strip()
        self.log_path = pathlib.Path(log_path) if log_path else None

    def execute(self, code):
        body = json.dumps({'code': code, 'timeout_seconds': TIMEOUT_SECONDS}).encode()
        request = urllib.request.Request(GATEWAY, data=body, method='POST', headers={
            'Authorization': 'Bearer ' + self.token, 'Content-Type': 'application/json'})
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS + 20) as response:
            return json.load(response)

    def call(self, tool, args):
        if tool == 'execute_python':
            code = args.get('code')
            if not isinstance(code, str) or not code:
                raise ValueError('code must be a non-empty string')
            workload = None
        elif tool == 'run_workload':
            workload = args.get('name')
            if workload not in WORKLOADS:
                raise ValueError('unknown workload; choose one of ' + ', '.join(sorted(WORKLOADS)))
            code = (ROOT / 'benchmarks' / 'workloads' / WORKLOADS[workload]).read_text(encoding='utf-8')
        else:
            raise ValueError('unknown tool ' + str(tool))
        record = {'tool': tool, 'runtime': self.runtime, 'workload': workload,
                  'code_sha256': hashlib.sha256(code.encode()).hexdigest(),
                  'code_bytes': len(code.encode()), 'wall_start': time.time()}
        started = time.perf_counter()
        try:
            result = self.execute(code)
            record['ok'] = True
        except urllib.error.HTTPError as e:
            result = {'error': f'HTTP {e.code}', 'detail': e.read().decode(errors='replace')[:2000]}
            record['ok'] = False
        except OSError as e:
            result = {'error': type(e).__name__, 'detail': str(e)}
            record['ok'] = False
        record['client_rtt_s'] = time.perf_counter() - started
        for key in ('exit_code', 'termination_reason', 'guest_execution_seconds',
                    'host_tool_latency_seconds', 'guest_profile', 'host_profile', 'error'):
            if key in result:
                record[key] = result[key]
        if workload and result.get('stdout'):
            try:
                record['workload_valid'] = json.loads(result['stdout'].strip().splitlines()[-1]).get('valid')
            except (json.JSONDecodeError, IndexError, AttributeError):
                record['workload_valid'] = None
        if tool == 'execute_python':
            record['code'] = code  # kept for later trace replay (L3); never sent anywhere else
        self.log(record)
        visible = {k: result[k] for k in ('stdout', 'stderr', 'exit_code', 'termination_reason',
                                          'error', 'detail') if k in result}
        return visible, not record['ok']

    def log(self, record):
        if self.log_path:
            with self.log_path.open('a', encoding='utf-8') as f:
                f.write(json.dumps(record, ensure_ascii=False) + '\n')


def post(url, token, body, timeout):
    request = urllib.request.Request(url, data=json.dumps(body).encode(), method='POST', headers={
        'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


class LifecycleSandbox(Sandbox):
    """L3b: the agent manages its own sandboxes. Trusted harness hooks (logged separately, never shown):
    setup_code runs right after a successful start (task data, like cloning a repo); archive copies one
    file out of /workspace right before stop, so the result can be graded after the sandbox is gone."""

    def __init__(self, runtime, log_path, setup_code=None, archive=None, archive_out=None):
        self.runtime = runtime
        self.token = (pathlib.Path(TOKEN_DIR) / f'{runtime}-lifecycle.token').read_text().strip()
        self.log_path = pathlib.Path(log_path) if log_path else None
        self.setup_code, self.archive, self.archive_out = setup_code, archive, archive_out

    def op(self, name, body):
        return post(LIFECYCLE + name, self.token, body, 300)

    def harness_exec(self, sandbox_id, code):
        return self.op('execute', {'sandbox_id': sandbox_id, 'code': code, 'timeout_seconds': TIMEOUT_SECONDS})

    def call(self, tool, args):
        names = {t['name'] for t in LIFECYCLE_TOOLS}
        if tool not in names:
            raise ValueError('unknown tool ' + str(tool))
        sandbox_id = args.get('sandbox_id')
        workload, code = None, None
        if tool == 'execute_python':
            code = args.get('code')
            if not isinstance(code, str) or not code:
                raise ValueError('code must be a non-empty string')
        elif tool == 'run_workload':
            workload = args.get('name')
            if workload not in WORKLOADS:
                raise ValueError('unknown workload; choose one of ' + ', '.join(sorted(WORKLOADS)))
            code = (ROOT / 'benchmarks' / 'workloads' / WORKLOADS[workload]).read_text(encoding='utf-8')
        record = {'tool': tool, 'runtime': self.runtime, 'sandbox_id': sandbox_id, 'workload': workload,
                  'wall_start': time.time()}
        if code is not None:
            record.update(code_sha256=hashlib.sha256(code.encode()).hexdigest(), code_bytes=len(code.encode()))
        started = time.perf_counter()
        try:
            if tool == 'stop_sandbox' and self.archive:
                t = time.perf_counter()
                try:
                    got = self.harness_exec(sandbox_id, f"import os\nn={self.archive!r}\n"
                                            "print(open(n).read() if os.path.exists(n) else '', end='')")
                    if got.get('exit_code') == 0 and got.get('stdout'):
                        pathlib.Path(self.archive_out).write_text(got['stdout'], encoding='utf-8')
                        record['harness_archived'] = True
                except (urllib.error.HTTPError, OSError):
                    record['harness_archived'] = False
                record['harness_s'] = time.perf_counter() - t
            if tool in ('execute_python', 'run_workload'):
                result = self.op('execute', {'sandbox_id': sandbox_id, 'code': code, 'timeout_seconds': TIMEOUT_SECONDS})
            else:
                body = {} if tool == 'create_sandbox' else {'sandbox_id': sandbox_id}
                result = self.op(tool.split('_')[0], body)
            record['ok'] = True
            if tool == 'start_sandbox' and self.setup_code:
                t = time.perf_counter()
                setup = self.harness_exec(sandbox_id, self.setup_code)
                record['harness_s'] = time.perf_counter() - t
                record['harness_setup_exit_code'] = setup.get('exit_code')
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors='replace')[:2000]
            try:
                detail = json.loads(detail).get('error', detail)
            except (json.JSONDecodeError, AttributeError):
                pass
            result = {'error': f'HTTP {e.code}', 'detail': detail}
            record['ok'] = False
        except OSError as e:
            result = {'error': type(e).__name__, 'detail': str(e)}
            record['ok'] = False
        record['client_rtt_s'] = time.perf_counter() - started
        for key in ('exit_code', 'termination_reason', 'guest_execution_seconds', 'host_tool_latency_seconds',
                    'guest_profile', 'host_profile', 'error', 'detail', 'seconds', 'ready_attempts', 'forced'):
            if key in result:
                record[key] = result[key]
        if tool == 'create_sandbox' and 'sandbox_id' in result:
            record['sandbox_id'] = result['sandbox_id']
        if workload and result.get('stdout'):
            try:
                record['workload_valid'] = json.loads(result['stdout'].strip().splitlines()[-1]).get('valid')
            except (json.JSONDecodeError, IndexError, AttributeError):
                record['workload_valid'] = None
        if tool == 'execute_python':
            record['code'] = code
        self.log(record)
        visible = {k: result[k] for k in ('sandbox_id', 'status', 'stdout', 'stderr', 'exit_code',
                                          'termination_reason', 'error', 'detail') if k in result}
        return visible, not record['ok']


def respond(message_id, result=None, error=None):
    message = {'jsonrpc': '2.0', 'id': message_id}
    if error:
        message['error'] = error
    else:
        message['result'] = result
    sys.stdout.write(json.dumps(message) + '\n')
    sys.stdout.flush()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--runtime', required=True, choices=['container', 'vm'])
    parser.add_argument('--log')
    parser.add_argument('--mode', choices=['fixed', 'lifecycle'], default='fixed')
    parser.add_argument('--task-file', help='lifecycle mode: task JSON whose setup_code the harness applies after start')
    parser.add_argument('--archive', help='lifecycle mode: /workspace file the harness copies out before stop')
    parser.add_argument('--archive-out')
    args = parser.parse_args()
    if args.mode == 'lifecycle':
        task = json.loads(pathlib.Path(args.task_file).read_text(encoding='utf-8')) if args.task_file else {}
        sandbox = LifecycleSandbox(args.runtime, args.log, task.get('setup_code'), args.archive, args.archive_out)
        tools = LIFECYCLE_TOOLS
    else:
        sandbox, tools = Sandbox(args.runtime, args.log), TOOLS
    for line in sys.stdin:
        if not line.strip():
            continue
        message = json.loads(line)
        method, message_id = message.get('method'), message.get('id')
        if message_id is None:
            continue  # notification
        if method == 'initialize':
            respond(message_id, {
                'protocolVersion': message.get('params', {}).get('protocolVersion', '2025-06-18'),
                'capabilities': {'tools': {}},
                'serverInfo': {'name': 'ai-sandbox', 'version': '0.1'}})
        elif method == 'tools/list':
            respond(message_id, {'tools': tools})
        elif method == 'tools/call':
            params = message.get('params', {})
            try:
                visible, is_error = sandbox.call(params.get('name'), params.get('arguments') or {})
            except ValueError as e:
                visible, is_error = {'error': str(e)}, True
            respond(message_id, {'content': [{'type': 'text', 'text': json.dumps(visible, ensure_ascii=False)}],
                                 'isError': is_error})
        elif method == 'ping':
            respond(message_id, {})
        else:
            respond(message_id, error={'code': -32601, 'message': 'Method not found'})


if __name__ == '__main__':
    main()
