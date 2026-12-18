"""Install reviewed gateway source and private session tokens inside WSL."""
import json
import os
import pathlib
import secrets
import shutil
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]


def main():
    if os.getuid() != 0:
        raise RuntimeError('Administrator required')
    target = pathlib.Path('/opt/ai-sandbox')
    target.mkdir(mode=0o755, exist_ok=True)
    shutil.copyfile(ROOT / 'sandbox/gateway.py', target / 'gateway.py')
    os.chmod(target / 'gateway.py', 0o644)
    state = pathlib.Path('/var/lib/ai-sandbox')
    state.mkdir(mode=0o700, exist_ok=True)
    session_path = state / 'sessions.json'
    if not session_path.exists():
        sessions = [{'id': runtime + '-demo', 'runtime': runtime,
                     'instance': 'python-' + runtime, 'token': secrets.token_urlsafe(32)}
                    for runtime in ('container', 'vm')]
        fd = os.open(session_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as file:
            json.dump(sessions, file)
    lifecycle_path = state / 'lifecycle.json'
    if not lifecycle_path.exists():  # L3b: agent-managed lifecycle, one scoped token per runtime
        owners = [{'id': runtime + '-lifecycle', 'runtime': runtime, 'token': secrets.token_urlsafe(32)}
                  for runtime in ('container', 'vm')]
        fd = os.open(lifecycle_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as file:
            json.dump(owners, file)
    service = pathlib.Path('/etc/systemd/system/ai-sandbox-gateway.service')
    service.write_text('''[Unit]
Description=Local AI Sandbox Python Gateway prototype
After=incus.service
Requires=incus.service

[Service]
Type=simple
ExecStart=/usr/bin/python3 -I /opt/ai-sandbox/gateway.py
User=root
UMask=0077
Restart=on-failure
RestartSec=2

[Install]
WantedBy=multi-user.target
''')
    subprocess.run(['systemctl', 'daemon-reload'], check=True)
    # Start for this session, without enabling an additional boot service.
    subprocess.run(['systemctl', 'restart', 'ai-sandbox-gateway'], check=True)
    print('Gateway started on WSL 127.0.0.1:8765; tokens remain private in', session_path)


if __name__ == '__main__':
    main()
