"""Local prototype API: bearer token -> fixed sandbox; no caller-selected commands."""
import argparse
import hmac
import http.server
import json
import math
import os
import pathlib
import re
import subprocess
import threading
import time
import uuid

CONFIG = pathlib.Path('/var/lib/ai-sandbox/sessions.json')
LIFECYCLE_CONFIG = pathlib.Path('/var/lib/ai-sandbox/lifecycle.json')  # L3b: one lifecycle token per runtime
GOLDEN = {'container': 'l3-golden-container', 'vm': 'l3-golden-vm'}
LIFECYCLE_PROFILE = 'l3-sandbox'  # 2 vCPU, 2 GiB, dir pool, no network device
LIFECYCLE_MARK = 'l3b'
MAX_LIVE = 4
READY_LIMIT_S = 180
SANDBOX_ID = re.compile(r'^l3b-[cv]-[0-9a-f]{8}$')
MAX_BODY = 32768


def validate_request(body):
    if not isinstance(body, dict) or set(body) - {'code', 'timeout_seconds'}:
        raise ValueError('Allowed fields: code, timeout_seconds')
    code = body.get('code')
    timeout = body.get('timeout_seconds', 5)
    if not isinstance(code, str) or not code or len(code.encode('utf-8')) > 24000:
        raise ValueError('code must be a non-empty UTF-8 string of at most 24000 bytes')
    if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout) or not 0.1 <= timeout <= 10):
        raise ValueError('timeout_seconds must be between 0.1 and 10')
    return {'code': code, 'timeout_seconds': timeout}


CLOCK_TICKS = os.sysconf('SC_CLK_TCK') if hasattr(os, 'sysconf') else 100  # unit tests run on Windows


def qemu_pid(session):
    """PID of the VM's QEMU process (cached; refreshed if the VM restarted)."""
    pid = session.get('_pid')
    if not pid or not os.path.exists(f'/proc/{pid}'):
        state = subprocess.run(['incus', 'query', f"/1.0/instances/{session['instance']}/state?project=ai-sandbox"],
                               capture_output=True, text=True, timeout=10)
        pid = json.loads(state.stdout)['pid']
        session['_pid'] = pid
    return pid


def host_sample(session):
    """Outer (Host-side) cumulative counters for the whole instance.
    container: its Incus cgroup (lxc.payload.*); vm: the QEMU process (/proc/<pid>)."""
    if session['runtime'] == 'container':
        base = pathlib.Path('/sys/fs/cgroup/lxc.payload.ai-sandbox_' + session['instance'])
        cpu = dict(line.split() for line in (base / 'cpu.stat').read_text().splitlines())
        read = write = 0
        for line in (base / 'io.stat').read_text().splitlines():
            fields = dict(f.split('=') for f in line.split()[1:])
            read += int(fields.get('rbytes', 0))
            write += int(fields.get('wbytes', 0))
        return {'cpu_s': int(cpu['usage_usec']) / 1e6,
                'memory_bytes': int((base / 'memory.current').read_text()),
                'io_read_bytes': read, 'io_write_bytes': write}
    pid = qemu_pid(session)
    stat = pathlib.Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
    status = dict(line.split(':', 1) for line in pathlib.Path(f'/proc/{pid}/status').read_text().splitlines())
    io = dict(line.split(': ') for line in pathlib.Path(f'/proc/{pid}/io').read_text().splitlines())
    return {'cpu_s': (int(stat[11]) + int(stat[12])) / CLOCK_TICKS,  # utime + stime
            'memory_bytes': int(status['VmRSS'].split()[0]) * 1024,
            'io_read_bytes': int(io['read_bytes']), 'io_write_bytes': int(io['write_bytes'])}


def host_profile(session, before, after):
    if before is None or after is None:
        return {'error': 'host sample unavailable'}
    return {'host_cpu_s': after['cpu_s'] - before['cpu_s'],
            'host_memory_before_bytes': before['memory_bytes'],
            'host_memory_after_bytes': after['memory_bytes'],
            'host_io_read_bytes': after['io_read_bytes'] - before['io_read_bytes'],
            'host_io_write_bytes': after['io_write_bytes'] - before['io_write_bytes'],
            'source': 'container cgroup' if session['runtime'] == 'container' else 'qemu process'}


def safe_sample(session):
    try:
        return host_sample(session)
    except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError):
        return None


def execute(session, request):
    unit = 'aisbx-' + uuid.uuid4().hex
    command = ['incus', '--project', 'ai-sandbox', 'exec', session['instance'],
               '--mode=non-interactive', '--', 'systemd-run', '--quiet', '--pipe',
               '--wait', '--collect', '--service-type=exec', '--unit=' + unit]
    properties = {
        'User': '10001', 'Group': '10001', 'WorkingDirectory': '/workspace',
        'RuntimeMaxSec': str(request['timeout_seconds'] + 3),
        'KillMode': 'control-group', 'MemoryMax': '512M', 'TasksMax': '64',
        'CPUQuota': '200%', 'LimitFSIZE': '16M', 'LimitNOFILE': '64',
        'NoNewPrivileges': 'yes', 'RestrictSUIDSGID': 'yes',
        'ProtectSystem': 'strict', 'ReadWritePaths': '/workspace',
        'ProtectHome': 'yes', 'PrivateTmp': 'yes', 'PrivateDevices': 'yes',
        'ProtectControlGroups': 'yes', 'ProtectKernelTunables': 'yes',
        'ProtectKernelModules': 'yes', 'CapabilityBoundingSet': '',
        'UMask': '0077',
    }
    command += ['--property=' + key + '=' + value for key, value in properties.items()]
    command += ['/usr/bin/python3', '-I', '/usr/local/lib/ai-sandbox/runner.py']
    before = safe_sample(session)  # outside the timed region
    started = time.monotonic()
    try:
        result = subprocess.run(command, input=json.dumps(request), text=True,
                                capture_output=True, timeout=request['timeout_seconds'] + 12)
    except subprocess.TimeoutExpired:
        # Stop the remote unit too; terminating the CLI alone is insufficient.
        subprocess.run(['incus', '--project', 'ai-sandbox', 'exec', session['instance'],
                        '--', 'systemctl', 'stop', unit], timeout=10, capture_output=True)
        raise RuntimeError('Execution transport timed out; guest unit stopped')
    if result.returncode:
        raise RuntimeError('Guest execution service failed: ' + result.stderr[-2000:])
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        raise RuntimeError('Invalid response from guest runner') from None
    latency = time.monotonic()-started
    payload.update(runtime=session['runtime'], session_id=session['id'],
                   host_tool_latency_seconds=latency,
                   host_profile=host_profile(session, before, safe_sample(session)))
    return payload


def incus_cmd(*args, timeout=300):
    return subprocess.run(['incus', '--project', 'ai-sandbox', *args], capture_output=True, text=True, timeout=timeout)


def owned_sandboxes(owner):
    data = json.loads(incus_cmd('list', '--format=json', timeout=30).stdout)
    return {i['name']: i['status'] for i in data
            if i['config'].get('user.ai-sandbox') == LIFECYCLE_MARK
            and i['config'].get('user.ai-sandbox.owner') == owner['id']}


def sandbox_status(owner, sandbox_id):
    """Status of a sandbox this lifecycle token created; anything else is reported as unknown."""
    if not isinstance(sandbox_id, str) or not SANDBOX_ID.match(sandbox_id):
        raise ValueError('unknown sandbox_id')
    r = subprocess.run(['incus', 'query', f'/1.0/instances/{sandbox_id}?project=ai-sandbox'],
                       capture_output=True, text=True, timeout=30)
    if r.returncode:
        raise ValueError('unknown sandbox_id')
    info = json.loads(r.stdout)
    if (info['config'].get('user.ai-sandbox') != LIFECYCLE_MARK
            or info['config'].get('user.ai-sandbox.owner') != owner['id']):
        raise ValueError('unknown sandbox_id')
    return info['status']


def lifecycle(owner, op, body, sessions):
    """Fixed lifecycle operations; the caller never chooses image, size, network or commands."""
    runtime = owner['runtime']
    started = time.monotonic()
    if op == 'list':
        return {'sandboxes': owned_sandboxes(owner)}
    if op == 'create':
        if body:
            raise ValueError('create takes no fields')
        if len(owned_sandboxes(owner)) >= MAX_LIVE:
            raise ValueError(f'at most {MAX_LIVE} sandboxes may exist at once; delete one first')
        name = f'l3b-{runtime[0]}-{uuid.uuid4().hex[:8]}'
        args = ['init', GOLDEN[runtime], name, '--no-profiles', '-p', LIFECYCLE_PROFILE,
                '-c', f'user.ai-sandbox={LIFECYCLE_MARK}', '-c', f"user.ai-sandbox.owner={owner['id']}"]
        args += (['--vm', '-d', 'root,size=8GiB'] if runtime == 'vm'
                 else ['-c', 'security.privileged=false', '-c', 'limits.processes=256'])
        r = incus_cmd(*args, timeout=600)
        if r.returncode:
            raise RuntimeError('create failed: ' + r.stderr[-500:])
        return {'sandbox_id': name, 'status': 'stopped', 'seconds': time.monotonic() - started}
    if op == 'execute':
        request = validate_request({k: v for k, v in body.items() if k != 'sandbox_id'})
    elif set(body) != {'sandbox_id'}:
        raise ValueError('expected exactly one field: sandbox_id')
    sandbox_id = body.get('sandbox_id')
    status = sandbox_status(owner, sandbox_id)
    session = sessions.setdefault(sandbox_id, {'id': sandbox_id, 'runtime': runtime, 'instance': sandbox_id})
    if op == 'start':
        if status == 'Running':
            raise ValueError('sandbox is already running')
        r = incus_cmd('start', sandbox_id)
        if r.returncode:
            raise RuntimeError('start failed: ' + r.stderr[-500:])
        attempts = 0
        while True:  # ready = the execution path below actually works (VM: guest agent up)
            attempts += 1
            try:
                if execute(session, {'code': 'pass', 'timeout_seconds': 5}).get('exit_code') == 0:
                    break
            except (RuntimeError, OSError, subprocess.SubprocessError):
                pass
            if time.monotonic() - started > READY_LIMIT_S:
                raise RuntimeError('sandbox did not become ready')
            time.sleep(0.1)
        return {'sandbox_id': sandbox_id, 'status': 'ready', 'seconds': time.monotonic() - started,
                'ready_attempts': attempts}
    if op == 'execute':
        if status != 'Running':
            raise ValueError('sandbox is not running; start it first')
        return execute(session, request)
    if op == 'stop':
        if status != 'Running':
            raise ValueError('sandbox is not running')
        forced = incus_cmd('stop', sandbox_id, '--timeout=60', timeout=120).returncode != 0
        if forced and incus_cmd('stop', sandbox_id, '--force', timeout=120).returncode:
            raise RuntimeError('stop failed')
        session.pop('_pid', None)
        return {'sandbox_id': sandbox_id, 'status': 'stopped', 'seconds': time.monotonic() - started, 'forced': forced}
    if op == 'delete':
        if status == 'Running':
            raise ValueError('stop the sandbox before deleting it')
        r = incus_cmd('delete', sandbox_id)
        if r.returncode:
            raise RuntimeError('delete failed: ' + r.stderr[-500:])
        sessions.pop(sandbox_id, None)
        return {'sandbox_id': sandbox_id, 'status': 'deleted', 'seconds': time.monotonic() - started}
    raise ValueError('unknown operation')


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = 'AISandboxPrototype/1'

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def send_json(self, status, value):
        encoded = json.dumps(value, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(encoded)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self):
        if self.path == '/health':
            self.send_json(200, {'status': 'ok', 'scope': 'local prototype'})
        else:
            self.send_json(404, {'error': 'Not found'})

    def do_POST(self):
        if self.path.startswith('/v1/sandboxes/'):
            self.do_lifecycle(self.path[len('/v1/sandboxes/'):])
            return
        if self.path != '/v1/execute':
            self.send_json(404, {'error': 'Not found'})
            return
        bearer = self.headers.get('Authorization', '').encode('utf-8')
        session = next((s for s in self.server.sessions
                        if hmac.compare_digest(bearer, ('Bearer ' + s['token']).encode())), None)
        if session is None:
            self.send_json(401, {'error': 'Invalid session token'})
            return
        if self.headers.get('Transfer-Encoding'):
            self.send_json(400, {'error': 'Transfer-Encoding is unsupported'})
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= MAX_BODY:
                self.send_json(413, {'error': 'Body must be between 1 and 32768 bytes'})
                return
            if self.headers.get_content_type() != 'application/json':
                raise ValueError('Content-Type must be application/json')
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError('Incomplete body')
            request = validate_request(json.loads(raw))
        except (ValueError, UnicodeError, TimeoutError) as error:
            self.send_json(400, {'error': str(error)})
            return
        lock = self.server.locks[session['id']]
        if not lock.acquire(blocking=False):
            self.send_json(409, {'error': 'Session is busy'})
            return
        try:
            self.send_json(200, execute(session, request))
        except (RuntimeError, subprocess.SubprocessError, OSError) as error:
            self.send_json(502, {'error': str(error)})
        finally:
            lock.release()

    def read_json_body(self, allow_empty=False):
        if self.headers.get('Transfer-Encoding'):
            raise ValueError('Transfer-Encoding is unsupported')
        length = int(self.headers.get('Content-Length', '0'))
        if allow_empty and length == 0:
            return {}
        if not 0 < length <= MAX_BODY:
            raise ValueError('Body must be between 1 and 32768 bytes')
        if self.headers.get_content_type() != 'application/json':
            raise ValueError('Content-Type must be application/json')
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise ValueError('Incomplete body')
        body = json.loads(raw)
        if not isinstance(body, dict):
            raise ValueError('Body must be a JSON object')
        return body

    def do_lifecycle(self, op):
        if op not in {'create', 'start', 'execute', 'stop', 'delete', 'list'}:
            self.send_json(404, {'error': 'Not found'})
            return
        bearer = self.headers.get('Authorization', '').encode('utf-8')
        owner = next((o for o in self.server.lifecycle_owners
                      if hmac.compare_digest(bearer, ('Bearer ' + o['token']).encode())), None)
        if owner is None:
            self.send_json(401, {'error': 'Invalid lifecycle token'})
            return
        try:
            body = self.read_json_body(allow_empty=True)
        except (ValueError, UnicodeError, TimeoutError) as error:
            self.send_json(400, {'error': str(error)})
            return
        key = body.get('sandbox_id') if isinstance(body.get('sandbox_id'), str) else owner['id']
        with self.server.locks_guard:
            lock = self.server.lifecycle_locks.setdefault(key, threading.Lock())
        if not lock.acquire(blocking=False):
            self.send_json(409, {'error': 'Sandbox is busy'})
            return
        try:
            self.send_json(200, lifecycle(owner, op, body, self.server.lifecycle_sessions))
        except ValueError as error:
            self.send_json(400, {'error': str(error)})
        except (RuntimeError, subprocess.SubprocessError, OSError) as error:
            self.send_json(502, {'error': str(error)})
        finally:
            lock.release()

    def log_message(self, format, *args):
        # Request paths/status only; never log bearer tokens or submitted code.
        super().log_message(format, *args)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8765)
    args = parser.parse_args()
    sessions = json.loads(CONFIG.read_text())
    for session in sessions:
        if session['runtime'] not in {'container', 'vm'} or session['instance'] not in {
                'python-container', 'python-vm'}:
            raise ValueError('Unexpected instance in trusted configuration')
    server = http.server.ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    server.sessions = sessions
    server.locks = {s['id']: threading.Lock() for s in sessions}
    owners = json.loads(LIFECYCLE_CONFIG.read_text()) if LIFECYCLE_CONFIG.exists() else []
    for owner in owners:
        if owner['runtime'] not in GOLDEN:
            raise ValueError('Unexpected runtime in lifecycle configuration')
    server.lifecycle_owners = owners
    server.lifecycle_sessions = {}
    server.lifecycle_locks = {}
    server.locks_guard = threading.Lock()
    server.serve_forever()


if __name__ == '__main__':
    main()
