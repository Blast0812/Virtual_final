"""Administrator: give a trusted local controller only scoped execution tokens."""
import argparse
import json
import os
import pathlib
import pwd


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('user')
    args = parser.parse_args()
    user = pwd.getpwnam(args.user)
    if user.pw_uid == 0:
        parser.error('Choose the unprivileged controller user')
    directory = pathlib.Path(user.pw_dir) / '.config/ai-sandbox'
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chown(directory, user.pw_uid, user.pw_gid)
    os.chmod(directory, 0o700)
    sessions = json.loads(pathlib.Path('/var/lib/ai-sandbox/sessions.json').read_text())
    lifecycle = pathlib.Path('/var/lib/ai-sandbox/lifecycle.json')
    entries = [(s['runtime'] + '.token', s) for s in sessions]
    if lifecycle.exists():
        entries += [(o['runtime'] + '-lifecycle.token', o) for o in json.loads(lifecycle.read_text())]
    for filename, session in entries:
        target = directory / filename
        if os.path.lexists(target):
            print('Already issued, left unchanged:', target)
            continue
        # Exclusive creation avoids overwriting a user-controlled path or symlink.
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as file:
            file.write(session['token'])
            os.fchown(file.fileno(), user.pw_uid, user.pw_gid)
        print('Scoped execution token saved:', target)


if __name__ == '__main__':
    main()
