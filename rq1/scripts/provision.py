"""Trusted administrator only: provision the two project-owned Incus sandboxes."""
import argparse
import json
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
RESULTS = ROOT / 'results'
PROJECT = 'ai-sandbox'
POOL = 'aisandbox-dir'
NETWORK = 'aisbx0'
INSTANCES = {'container': 'python-container', 'vm': 'python-vm'}


def run(args, *, data=None, check=True, timeout=600):
    result = subprocess.run(args, input=data, text=True, capture_output=True, timeout=timeout)
    RESULTS.mkdir(exist_ok=True)
    with (RESULTS / 'provision.jsonl').open('a', encoding='utf-8') as log:
        log.write(json.dumps({'time': time.time(), 'command': args,
                              'returncode': result.returncode,
                              'stdout': result.stdout, 'stderr': result.stderr}) + '\n')
    print('$', ' '.join(args), flush=True)
    print((result.stdout + result.stderr)[-5000:], flush=True)
    if check and result.returncode:
        raise RuntimeError(f'Command failed ({result.returncode}): {args}')
    return result


def incus(*args, **kwargs):
    return run(['incus', '--project', PROJECT, *args], **kwargs)


def bootstrap():
    run(['systemctl', 'start', 'incus'])
    run(['incus', 'admin', 'waitready', '--timeout=60'])
    run(['incus', 'version'])
    projects = json.loads(run(['incus', 'project', 'list', '--format=json']).stdout)
    if any(p['name'] == PROJECT for p in projects):
        raise RuntimeError('Project already exists; inspect it instead of overwriting.')
    run(['incus', 'storage', 'create', POOL, 'dir'])
    run(['incus', 'network', 'create', NETWORK, 'ipv4.address=auto',
         'ipv4.nat=true', 'ipv6.address=none'])
    run(['incus', 'project', 'create', PROJECT, '-c', 'features.images=false'])
    incus('profile', 'device', 'add', 'default', 'root', 'disk', 'path=/', f'pool={POOL}')
    incus('profile', 'device', 'add', 'default', 'eth0', 'nic', f'network={NETWORK}', 'name=eth0')
    incus('profile', 'set', 'default', 'limits.cpu=2', 'limits.memory=2GiB')
    incus('list', '--format=json')
    run(['incus', 'storage', 'show', POOL])
    run(['incus', 'network', 'show', NETWORK])
    incus('profile', 'show', 'default')


def create(runtime):
    name = INSTANCES[runtime]
    start = time.monotonic()
    args = ['init', 'images:ubuntu/24.04', name, '-c', 'user.ai-sandbox=owned']
    if runtime == 'vm':
        args += ['--vm', '-d', 'root,size=8GiB']
    else:
        args += ['-c', 'security.privileged=false', '-c', 'limits.processes=256']
    incus(*args)
    start_and_prepare(runtime, started=start, includes_image_download=True)


def start_and_prepare(runtime, *, started=None, includes_image_download=False):
    name = INSTANCES[runtime]
    if incus('config', 'get', name, 'user.ai-sandbox').stdout.strip() != 'owned':
        raise RuntimeError('Refusing to start an unowned instance')
    start = time.monotonic() if started is None else started
    incus('start', name)
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        result = incus('exec', name, '--', 'true', check=False, timeout=20)
        if result.returncode == 0:
            break
        time.sleep(3)
    else:
        raise RuntimeError(f'{name}: guest agent / exec not ready')
    elapsed = time.monotonic() - start
    with (RESULTS / 'create-to-exec-ready.jsonl').open('a') as f:
        f.write(json.dumps({'runtime': runtime, 'seconds': elapsed,
                            'includes_image_download': includes_image_download}) + '\n')
    prepare(runtime)


def prepare(runtime):
    name = INSTANCES[runtime]
    if incus('config', 'get', name, 'user.ai-sandbox').stdout.strip() != 'owned':
        raise RuntimeError('Refusing to modify an instance without ownership marker')
    # Only fixed administrator code reaches the root guest shell.
    script = '''set -eu
export DEBIAN_FRONTEND=noninteractive
if ! command -v python3 >/dev/null 2>&1; then
  apt-get update
  apt-get install -y --no-install-recommends python3 ca-certificates
fi
if ! id sandbox >/dev/null 2>&1; then
  useradd --uid 10001 --create-home --shell /usr/sbin/nologin sandbox
fi
install -d -o sandbox -g sandbox -m 700 /workspace
install -d -o root -g root -m 755 /usr/local/lib/ai-sandbox
python3 --version
id sandbox
cat /etc/os-release
'''
    incus('exec', name, '--', 'sh', '-s', data=script)
    refresh_runner(runtime)
    # Guest has no network device during submitted-code execution.
    config = next(item for item in json.loads(incus('list', '--format=json').stdout)
                  if item['name'] == name)
    if config.get('devices', {}).get('eth0') != {'type': 'none'}:
        incus('config', 'device', 'add', name, 'eth0', 'none')
    incus('exec', name, '--', 'ip', 'route')
    incus('config', 'show', name, '--expanded')
    incus('info', name)


def refresh_runner(runtime):
    name = INSTANCES[runtime]
    if incus('config', 'get', name, 'user.ai-sandbox').stdout.strip() != 'owned':
        raise RuntimeError('Refusing to update an unowned instance')
    runner = ROOT / 'sandbox' / 'guest_runner.py'
    incus('file', 'push', str(runner), f'{name}/usr/local/lib/ai-sandbox/runner.py',
          '--uid=0', '--gid=0', '--mode=0644')


def restart(runtime):
    name = INSTANCES[runtime]
    if incus('config', 'get', name, 'user.ai-sandbox').stdout.strip() != 'owned':
        raise RuntimeError('Refusing to restart an unowned instance')
    incus('stop', name, '--timeout=30')
    start_and_prepare(runtime)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['bootstrap', 'create', 'start', 'restart', 'prepare', 'runner', 'inspect'])
    parser.add_argument('--runtime', choices=INSTANCES)
    args = parser.parse_args()
    if args.phase == 'bootstrap':
        bootstrap()
    elif args.phase in {'create', 'start', 'restart', 'prepare', 'runner'}:
        if args.runtime is None:
            parser.error('--runtime is required')
        {'create': create, 'start': start_and_prepare, 'restart': restart,
         'prepare': prepare, 'runner': refresh_runner}[args.phase](args.runtime)
    else:
        incus('list', '--format=json')
        for name in INSTANCES.values():
            incus('config', 'show', name, '--expanded', check=False)


if __name__ == '__main__':
    main()
