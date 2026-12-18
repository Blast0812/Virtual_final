"""Low-privilege guest-side runner; never install this as a host code executor."""
import json
import ctypes
import os
import resource
import selectors
import signal
import subprocess
import sys
import time

MAX_OUTPUT = 65536


def execute(code, timeout):
    started = time.monotonic()
    child = subprocess.Popen(
        ['/usr/bin/python3', '-I', '-u', '-c', code],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        cwd='/workspace', start_new_session=True,
        env={'PATH': '/usr/bin:/bin', 'HOME': '/home/sandbox', 'LANG': 'C.UTF-8'},
    )
    selector = selectors.DefaultSelector()
    for stream, label in [(child.stdout, 'stdout'), (child.stderr, 'stderr')]:
        os.set_blocking(stream.fileno(), False)
        selector.register(stream, selectors.EVENT_READ, label)
    output = {'stdout': bytearray(), 'stderr': bytearray()}
    reason = None
    total = 0
    deadline = started + timeout
    while selector.get_map():
        if time.monotonic() >= deadline:
            reason = 'timeout'
            break
        for key, _ in selector.select(min(0.1, max(0, deadline-time.monotonic()))):
            chunk = os.read(key.fd, 8192)
            if not chunk:
                selector.unregister(key.fileobj)
                continue
            take = min(len(chunk), MAX_OUTPUT-total)
            output[key.data].extend(chunk[:take])
            total += take
            if take < len(chunk):
                reason = 'output_limit'
                break
        if reason:
            break
    if reason is None:
        try:
            child.wait(timeout=max(0.01, deadline-time.monotonic()))
        except subprocess.TimeoutExpired:
            reason = 'timeout'
    # The surrounding systemd unit also kills escaped process groups/cgroups.
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    child.wait(timeout=2)
    elapsed = time.monotonic()-started
    selector.close()
    return {'stdout': output['stdout'].decode('utf-8', errors='replace'),
            'stderr': output['stderr'].decode('utf-8', errors='replace'),
            'exit_code': child.returncode, 'termination_reason': reason,
            'guest_execution_seconds': elapsed, 'guest_profile': guest_profile()}


def guest_profile():
    """Inner (Guest-side) resource use. Measured after the child exits, outside the timed path.
    rusage_* = the submitted Python process only; cgroup_* = this whole transient unit
    (runner + child), read from the unit's own cgroup v2 files."""
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    profile = {'rusage_user_s': usage.ru_utime, 'rusage_sys_s': usage.ru_stime,
               'rusage_maxrss_kib': usage.ru_maxrss,
               'rusage_read_blocks': usage.ru_inblock, 'rusage_write_blocks': usage.ru_oublock,
               'rusage_vol_ctx_switches': usage.ru_nvcsw, 'rusage_invol_ctx_switches': usage.ru_nivcsw}
    try:
        relative = open('/proc/self/cgroup').read().strip().split('::', 1)[1]
        base = '/sys/fs/cgroup' + relative
        cpu = dict(line.split() for line in open(base + '/cpu.stat'))
        profile.update(cgroup_cpu_usage_s=int(cpu['usage_usec']) / 1e6,
                       cgroup_cpu_user_s=int(cpu['user_usec']) / 1e6,
                       cgroup_cpu_system_s=int(cpu['system_usec']) / 1e6)
        for name, key in (('memory.peak', 'cgroup_memory_peak_bytes'), ('pids.peak', 'cgroup_pids_peak')):
            try:
                profile[key] = int(open(base + '/' + name).read())
            except (OSError, ValueError):
                profile[key] = None
        read = write = 0
        try:
            for line in open(base + '/io.stat'):
                fields = dict(f.split('=') for f in line.split()[1:])
                read += int(fields.get('rbytes', 0))
                write += int(fields.get('wbytes', 0))
            profile.update(cgroup_io_read_bytes=read, cgroup_io_write_bytes=write)
        except OSError:
            profile.update(cgroup_io_read_bytes=None, cgroup_io_write_bytes=None)
    except (OSError, IndexError, KeyError, ValueError) as error:
        profile['cgroup_error'] = type(error).__name__
    return profile


def main():
    if os.getuid() != 10001:
        raise RuntimeError('Runner must execute as sandbox UID 10001')
    request = json.load(sys.stdin)
    os.umask(0o077)
    # Enforce and verify NNP explicitly; systemd's property alone was insufficient
    # in the WSL unprivileged-container smoke test.
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.argtypes = [ctypes.c_int] + [ctypes.c_ulong]*4
    libc.prctl.restype = ctypes.c_int
    if libc.prctl(38, 1, 0, 0, 0) != 0 or libc.prctl(39, 0, 0, 0, 0) != 1:
        raise OSError(ctypes.get_errno(), 'Cannot enforce NoNewPrivs')
    print(json.dumps(execute(request['code'], request['timeout_seconds'])))


if __name__ == '__main__':
    main()
