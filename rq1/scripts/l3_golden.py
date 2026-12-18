"""Trusted administrator only (root in WSL): build the L3 golden images from the cached base images.
Base image -> temporary build instance -> same preparation as the fixed sandboxes -> publish -> delete build instance.
Never touches python-container / python-vm. Usage: python3 scripts/l3_golden.py [--force]
"""
import argparse
import json
import pathlib
import subprocess
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / 'results' / 'l3'
PROJECT = 'ai-sandbox'
POOL = 'aisandbox-dir'
PROFILE = 'l3-sandbox'
MARK = 'l3'
BASE = {'container': '39a353ac5c84', 'vm': '5b79e51553ec'}  # Ubuntu noble 20261212_07:42, cached locally
GOLDEN = {'container': 'l3-golden-container', 'vm': 'l3-golden-vm'}

PREPARE = '''set -eu
command -v python3 >/dev/null
id sandbox >/dev/null 2>&1 || useradd --uid 10001 --create-home --shell /usr/sbin/nologin sandbox
install -d -o sandbox -g sandbox -m 700 /workspace
install -d -o root -g root -m 755 /usr/local/lib/ai-sandbox
'''


def run(args, *, data=None, check=True, timeout=600):
    r = subprocess.run(args, input=data, text=True, capture_output=True, timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f'{args}: {r.returncode} {r.stderr[-1500:]}')
    return r


def incus(*args, **kw):
    return run(['incus', '--project', PROJECT, *args], **kw)


def ensure_profile():
    """Same fixed spec as the existing sandboxes: 2 vCPU, 2 GiB, root on the dir pool, no network device."""
    names = [p['name'] for p in json.loads(incus('profile', 'list', '--format=json').stdout)]
    if PROFILE not in names:
        incus('profile', 'create', PROFILE)
        incus('profile', 'set', PROFILE, 'limits.cpu=2', 'limits.memory=2GiB')
        incus('profile', 'device', 'add', PROFILE, 'root', 'disk', 'path=/', f'pool={POOL}')
        incus('profile', 'device', 'add', PROFILE, 'eth0', 'none')


def init_args(image, name, runtime):
    args = ['init', image, name, '--no-profiles', '-p', PROFILE, '-c', f'user.ai-sandbox={MARK}']
    if runtime == 'vm':
        args += ['--vm', '-d', 'root,size=8GiB']
    else:
        args += ['-c', 'security.privileged=false', '-c', 'limits.processes=256']
    return args


def wait_exec(name, limit=240):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        if incus('exec', name, '--', 'true', check=False, timeout=20).returncode == 0:
            return
        time.sleep(0.2)
    raise RuntimeError(f'{name}: exec not ready after {limit}s')


def prepare(name):
    """The same steps provision.py applies to the fixed sandboxes (network removal is in the profile)."""
    incus('exec', name, '--', 'sh', '-s', data=PREPARE)
    incus('file', 'push', str(ROOT / 'sandbox' / 'guest_runner.py'),
          f'{name}/usr/local/lib/ai-sandbox/runner.py', '--uid=0', '--gid=0', '--mode=0644')


def build(runtime, force):
    alias = GOLDEN[runtime]
    existing = run(['incus', 'image', 'list', '--project', 'default', '--format=json']).stdout
    if any(a['name'] == alias for i in json.loads(existing) for a in i.get('aliases', [])):
        if not force:
            print(f'{alias} exists; skip (use --force to rebuild)')
            return None
        run(['incus', 'image', 'delete', '--project', 'default', alias])
    name = f'l3-build-{runtime}'
    t = {}
    t0 = time.monotonic()
    incus(*init_args(BASE[runtime], name, runtime))
    t['create_s'] = time.monotonic() - t0
    t0 = time.monotonic()
    incus('start', name)
    wait_exec(name)
    t['start_to_exec_s'] = time.monotonic() - t0
    t0 = time.monotonic()
    prepare(name)
    t['prepare_s'] = time.monotonic() - t0
    # Each clone gets its own machine id; nothing else is left behind in the image.
    incus('exec', name, '--', 'sh', '-c', 'truncate -s 0 /etc/machine-id; rm -rf /workspace/* /tmp/*; sync')
    incus('stop', name, '--timeout=60')
    t0 = time.monotonic()
    out = incus('publish', name, '--alias', alias, f'description=L3 golden {runtime} (base {BASE[runtime]}, sandbox user, runner, no NIC)',
                timeout=1800).stdout
    t['publish_s'] = time.monotonic() - t0
    incus('delete', name)
    record = {'runtime': runtime, 'alias': alias, 'base_fingerprint': BASE[runtime], 'fingerprint': out.strip().rsplit(' ', 1)[-1],
              'timings': t, 'built_at': time.time()}
    print(json.dumps(record))
    return record


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--force', action='store_true')
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    ensure_profile()
    with open(OUT / 'golden-build.jsonl', 'a', encoding='utf-8') as f:
        for runtime in ('container', 'vm'):
            rec = build(runtime, args.force)
            if rec:
                f.write(json.dumps(rec) + '\n')
    print(run(['incus', 'image', 'list', '--project', 'default', '-f', 'compact']).stdout)


if __name__ == '__main__':
    main()
