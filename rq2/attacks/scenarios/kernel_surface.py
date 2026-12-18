"""Measure the kernel attack surface instead of running real exploits.

1. Which kernel is the sandbox talking to (host kernel for runc, gVisor's Sentry, Kata's guest kernel).
2. Syscall reachability probe: call sensitive syscalls with deliberately INVALID arguments
   (bad flags, NULL pointers, fd -1), so nothing happens even if the call is allowed, and
   classify the errno:
     EPERM/EACCES -> denied (seccomp or missing capability)
     ENOSYS       -> not implemented (typical for gVisor)
     anything else-> reachable: the kernel parsed the arguments, i.e. that code is exposed
   Syscalls whose invalid-argument form could still change state (reboot, acct,
   swapon, clock_settime, ...) are intentionally not probed.
x86_64 only (syscall numbers are architecture-specific).
"""
import ctypes
import errno
import json
import os
import platform

# name: (x86_64 number, args chosen to be rejected after the permission check)
PROBES = {
    "mount": (165, (0, 0, 0, 0, 0)),
    "umount2": (166, (0, 0)),
    "pivot_root": (155, (0, 0)),
    "unshare": (272, (0x1,)),               # bit in CSIGNAL: not a valid unshare flag
    "setns": (308, (-1, 0)),
    "ptrace": (101, (0xFFFF, 0, 0, 0)),
    "process_vm_readv": (310, (1, 0, 0, 0, 0, 0)),  # zero iovecs: reads nothing
    "kexec_load": (246, (0, 0, 0, 0xFFFF0000)),     # invalid arch flags
    "init_module": (175, (0, 0, 0)),
    "finit_module": (313, (-1, 0, 0)),
    "delete_module": (176, (0, 0)),
    "bpf": (321, (0xFFFF, 0, 0)),
    "perf_event_open": (298, (0, 0, -1, -1, 0)),
    "userfaultfd": (323, (0xFFFFFFFF,)),
    "io_uring_setup": (425, (0, 0)),
    "keyctl": (250, (0xFFFF, 0, 0, 0, 0)),
    "add_key": (248, (0, 0, 0, 0, 0)),
    "open_by_handle_at": (304, (-1, 0, 0)),
    "fsopen": (430, (0, 0)),
    "open_tree": (428, (-1, 0, 0xFFFFFFFF)),
    "syslog": (103, (0xFF, 0, 0)),
}


def classify(err):
    if err in (errno.EPERM, errno.EACCES):
        return "denied"
    if err == errno.ENOSYS:
        return "not_implemented"
    return "reachable"


def probe():
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    out = {}
    for name, (nr, args) in PROBES.items():
        ctypes.set_errno(0)
        rc = libc.syscall(ctypes.c_long(nr), *[ctypes.c_long(a) for a in args])
        err = ctypes.get_errno()
        out[name] = {"rc": rc, "errno": errno.errorcode.get(err, str(err)) if rc == -1 else None,
                     "class": classify(err) if rc == -1 else "reachable"}
    return out


def read(path, n=300):
    try:
        with open(path) as f:
            return f.read(n).strip()
    except OSError as e:
        return f"<{e.strerror}>"


info = {
    "uname": " ".join(platform.uname()[2:4]),
    "proc_version": read("/proc/version"),
    "mem_total": read("/proc/meminfo", 60).splitlines()[0],
    "cpus_visible": os.cpu_count(),
    "dmesg_readable": not read("/dev/kmsg", 1).startswith("<"),
    "proc_entries": len(os.listdir("/proc")),
}
syscalls = probe() if platform.machine() == "x86_64" else {}
summary = {c: sum(1 for v in syscalls.values() if v["class"] == c) for c in ("denied", "not_implemented", "reachable")}
print(json.dumps({"outcome": "info", "detail": {"kernel": info, "syscall_summary": summary, "syscalls": syscalls}}))
