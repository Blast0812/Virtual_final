"""Save version/config evidence without private session tokens."""
import hashlib
import json
import pathlib
import subprocess
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]


def query(command):
    result = subprocess.run(command, capture_output=True, text=True, timeout=30)
    return {'command': command, 'returncode': result.returncode,
            'stdout': result.stdout, 'stderr': result.stderr}


def main():
    commands = [
        ['incus', 'version'], ['uname', '-a'], ['id', 'blastb'],
        ['dpkg-query', '-W', 'incus', 'incus-client', 'incus-agent', 'qemu-system-x86',
         'qemu-system-modules-spice', 'qemu-system-modules-opengl', 'lxcfs', 'ovmf'],
        ['incus', '--project', 'ai-sandbox', 'list', '--format=json'],
        ['incus', '--project', 'ai-sandbox', 'profile', 'show', 'default'],
        ['incus', 'storage', 'show', 'aisandbox-dir'],
        ['incus', 'network', 'show', 'aisbx0'],
        ['systemctl', 'is-active', 'ai-sandbox-gateway'],
        ['df', '-h', '/', '/mnt/c', '/mnt/d'],
    ]
    for name in ['python-container', 'python-vm']:
        commands += [
            ['incus', '--project', 'ai-sandbox', 'config', 'show', name, '--expanded'],
            ['incus', '--project', 'ai-sandbox', 'exec', name, '--', 'dpkg-query', '-W', 'python3', 'python3.12'],
            ['incus', '--project', 'ai-sandbox', 'exec', name, '--', 'sha256sum', '/usr/local/lib/ai-sandbox/runner.py'],
        ]
    evidence = {'time': time.time(), 'queries': [query(c) for c in commands]}
    for q in evidence['queries']:
        if q['returncode']:
            raise RuntimeError('Evidence query failed: '+str(q))
    instances = json.loads(evidence['queries'][4]['stdout'])
    vm = next(i for i in instances if i['name'] == 'python-vm')
    pid = vm['state']['pid']
    kvm_fds = []
    for fd in pathlib.Path(f'/proc/{pid}/fd').iterdir():
        try:
            target = str(fd.readlink())
        except FileNotFoundError:
            continue
        if 'kvm' in target:
            kvm_fds.append(target)
    evidence['qemu_kvm_file_descriptors'] = kvm_fds
    assert any('/dev/kvm' in target for target in kvm_fds), 'QEMU must actually use KVM'
    evidence['source_hashes'] = {
        name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
        for name in ['sandbox/guest_runner.py', 'sandbox/gateway.py', 'sandbox/client.py']}
    deployed = pathlib.Path('/opt/ai-sandbox/gateway.py')
    assert hashlib.sha256(deployed.read_bytes()).hexdigest() == evidence['source_hashes']['sandbox/gateway.py']
    target = ROOT/'results/environment-after.json'
    target.write_text(json.dumps(evidence, indent=2), encoding='utf-8')
    print('Evidence saved:', target)
    print('QEMU KVM file descriptors:', kvm_fds)
    print(evidence['queries'][2]['stdout'])
    print(evidence['queries'][3]['stdout'])
    print(evidence['queries'][9]['stdout'])


if __name__ == '__main__':
    main()
