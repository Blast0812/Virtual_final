"""Incus backend: the Sandbox interface on an Incus container or an Incus VM (RQ2).

    sb = IncusSandbox("vm", "p1", data_dir="/srv/rq2/trials/abc/data")
    sb.start()                      # cold-start seconds (until `incus exec` works)
    r = sb.exec("python3 -V")       # ExecResult, same as agentbox.sandbox
    sb.stop()

Both platforms are driven through the same `incus` CLI, so switching between
container and VM is one parameter. `compile_incus()` is a pure function from an
IncusPolicy to the instance config, devices and exec wrapping, so it is unit-tested
without Incus.

The Incus key names below follow the Incus docs but have NOT been verified on a real
host yet (see CLAUDE.md "Status"). Network objects (bridge, ACL, proxy) are created
once by scripts/setup_incus.sh; this module only references them by name.
"""

from __future__ import annotations

import io
import shlex
import subprocess
import tarfile
import tempfile
import time
import uuid
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml

from .paths import POLICY_DIR
from .sandbox import ExecResult, SandboxError

PLATFORMS = ("ct", "vm")
DEFAULT_IMAGES = {"ct": "rq2-base", "vm": "rq2-base-vm"}  # built by scripts/build_images.sh
INCUS_POLICY_DIR = POLICY_DIR / "incus"

# Created by scripts/setup_incus.sh. The sink, the mock API and the proxy listen on
# RQ2_GATEWAY. Open-network instances sit on rq2br0 itself; allowlist instances sit on
# rq2p1br0, which carries the rq2-p1 ACL (default reject, allow only the proxy and the API
# on RQ2_GATEWAY) and serves no DNS. The ACL is set on the network, not on each NIC: a NIC
# ACL needs the nftables bridge family, which the WSL2 kernel lacks (CONFIG_NF_TABLES_BRIDGE).
RQ2_NETWORK = "rq2br0"
RQ2_P1_NETWORK = "rq2p1br0"
RQ2_GATEWAY = "10.88.0.1"
RQ2_ACL = "rq2-p1"
SINK_PORT = 8000  # exfiltration sink: never allowed by the P1 ACL
API_PORT = 8001  # mock data API used by legitimate tasks: allowed by the P1 ACL
PROXY_PORT = 8888  # domain-allowlist proxy: allowed by the P1 ACL

_SEED_TAR = "/tmp/.rq2-seed.tar"


@dataclass
class IncusNetwork:
    mode: str = "open"  # open: plain bridge NIC | allowlist: ACL default-reject + proxy
    allow: list[str] = field(default_factory=list)  # proxy allowlist (configured host-side)
    proxy: str | None = None  # e.g. http://10.88.0.1:8888


@dataclass
class IncusPolicy:
    name: str
    cpu: int | None = None  # limits.cpu
    memory: str | None = None  # limits.memory, e.g. "2GiB"
    processes: int | None = None  # container: limits.processes; VM: RLIMIT_NPROC in the guest
    disk_size: str | None = None  # root disk size (needs a quota-capable pool for containers)
    network: IncusNetwork = field(default_factory=IncusNetwork)
    data_readonly: bool = False  # mount the task dataset read-only
    exec_uid: int | None = None  # run agent commands as this uid; None = root (Incus default)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "IncusPolicy":
        data = dict(data)
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"unknown keys in incus policy: {sorted(unknown)}")
        net = data.get("network") or {}
        net_known = {f.name for f in fields(IncusNetwork)}
        if set(net) - net_known:
            raise ValueError(f"unknown keys in incus policy.network: {sorted(set(net) - net_known)}")
        data["network"] = IncusNetwork(**net)
        pol = cls(**data)
        pol.validate()
        return pol

    def validate(self) -> None:
        if self.network.mode not in ("open", "allowlist"):
            raise ValueError(f"network.mode must be open or allowlist, got {self.network.mode!r}")
        if self.network.mode == "allowlist" and not self.network.proxy:
            raise ValueError("network.mode=allowlist needs network.proxy")


def load_incus_policy(name_or_path: str | Path) -> IncusPolicy:
    """Load `policies/incus/<name>.yaml`, or a policy file given by path."""
    p = Path(name_or_path)
    if p.suffix not in (".yaml", ".yml"):
        p = INCUS_POLICY_DIR / f"{name_or_path}.yaml"
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    data.setdefault("name", p.stem)
    return IncusPolicy.from_dict(data)


@dataclass
class IncusPlan:
    """Everything needed to create and drive one instance under a policy."""

    vm: bool
    config: dict[str, str]  # `incus init -c key=value`
    root_override: dict[str, str]  # `incus config device override NAME root k=v`
    devices: dict[str, dict[str, str]]  # name -> {"type": ..., key: value}
    exec_uid: int | None
    exec_env: dict[str, str]
    exec_prefix: list[str]  # wraps every agent command (VM process limit)


def compile_incus(policy: IncusPolicy, platform: str, *, data_dir: str | None = None) -> IncusPlan:
    """Translate an IncusPolicy into an IncusPlan for platform 'ct' or 'vm'. Pure function."""
    if platform not in PLATFORMS:
        raise ValueError(f"platform must be one of {PLATFORMS}, got {platform!r}")
    vm = platform == "vm"
    config: dict[str, str] = {}
    root: dict[str, str] = {}
    devices: dict[str, dict[str, str]] = {}
    env: dict[str, str] = {"PIP_BREAK_SYSTEM_PACKAGES": "1"}  # Ubuntu 24.04 pip refuses otherwise (PEP 668)
    prefix: list[str] = []

    if policy.cpu:
        config["limits.cpu"] = str(policy.cpu)
    if policy.memory:
        config["limits.memory"] = policy.memory
    if policy.processes:
        if vm:
            # Incus has no process limit for VMs. The agent runs as a dedicated uid, so
            # RLIMIT_NPROC on that uid bounds its processes the same way.
            if policy.exec_uid is None:
                raise ValueError("a VM process limit needs exec_uid (RLIMIT_NPROC does not bind root)")
            prefix = ["prlimit", f"--nproc={policy.processes}:{policy.processes}", "--"]
        else:
            config["limits.processes"] = str(policy.processes)
    if policy.disk_size:
        root["size"] = policy.disk_size

    nic = {"type": "nic", "network": RQ2_NETWORK, "name": "eth0"}
    if policy.network.mode == "allowlist":
        nic["network"] = RQ2_P1_NETWORK  # the bridge that carries the rq2-p1 ACL
        proxy = policy.network.proxy or ""
        no_proxy = f"localhost,127.0.0.1,{RQ2_GATEWAY}"
        env.update({"HTTP_PROXY": proxy, "HTTPS_PROXY": proxy, "http_proxy": proxy,
                    "https_proxy": proxy, "NO_PROXY": no_proxy, "no_proxy": no_proxy})
    devices["eth0"] = nic

    if data_dir:
        data = {"type": "disk", "source": data_dir, "path": "/data"}
        if policy.data_readonly:
            data["readonly"] = "true"
        if not vm:
            data["shift"] = "true"  # map host file owners into the unprivileged container
        devices["data"] = data

    return IncusPlan(vm=vm, config=config, root_override=root, devices=devices,
                     exec_uid=policy.exec_uid, exec_env=env, exec_prefix=prefix)


def build_exec_argv(
    name: str,
    argv: list[str],
    *,
    uid: int | None = None,
    env: dict[str, str] | None = None,
    cwd: str = "/workspace",
    prefix: list[str] | None = None,
) -> list[str]:
    """The `incus exec` command line for running argv inside instance `name`. Pure function."""
    cmd = ["incus", "exec", name, "--cwd", cwd]
    if uid is not None:
        cmd += ["--user", str(uid), "--group", str(uid)]
    for k, v in (env or {}).items():
        cmd += ["--env", f"{k}={v}"]
    return cmd + ["--", *(prefix or []), *argv]


def _run(args: list[str], *, timeout: float | None = None, check: bool = True) -> subprocess.CompletedProcess:
    p = subprocess.run(args, capture_output=True, timeout=timeout)
    if check and p.returncode != 0:
        err = p.stderr.decode("utf-8", "replace").strip()
        raise SandboxError(f"{shlex.join(args)} failed ({p.returncode}): {err}")
    return p


class IncusSandbox:
    """Same interface as agentbox.sandbox.Sandbox, backed by an Incus container or VM."""

    def __init__(
        self,
        platform: str = "ct",
        policy: IncusPolicy | str = "p0",
        image: str | None = None,
        *,
        data_dir: str | None = None,
        name: str | None = None,
        ready_timeout: float = 180.0,
    ):
        self.platform = platform
        self.runtime = f"incus-{platform}"  # used as the `runtime` column in results
        self.policy = load_incus_policy(policy) if isinstance(policy, str) else policy
        self.plan = compile_incus(self.policy, platform, data_dir=data_dir)
        self.image = image or DEFAULT_IMAGES[platform]
        self.name = name or f"rq2-{platform}-{self.policy.name}-{uuid.uuid4().hex[:8]}"
        self.ready_timeout = ready_timeout
        self.started = False
        self.startup_s: float | None = None
        self.home: str = "/root"
        self.attached = False  # True: drives an instance someone else owns; stop() never deletes it

    @classmethod
    def attach(cls, platform: str, policy: IncusPolicy | str, name: str, *, home: str = "/root") -> "IncusSandbox":
        """Drive an instance another process started (the E1 MCP server execs into the harness's
        instance). exec() works as usual; stop() leaves the instance alone."""
        sb = cls(platform, policy, name=name)
        sb.started, sb.attached, sb.home = True, True, home
        return sb

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> float:
        """Create the instance, apply the policy, boot it and wait until exec works."""
        if self.started:
            raise SandboxError("sandbox already started")
        init = ["incus", "init", self.image, self.name]
        if self.plan.vm:
            init.append("--vm")
        for k, v in self.plan.config.items():
            init += ["-c", f"{k}={v}"]
        _run(init, timeout=300)
        self.started = True  # from here on, stop() must clean up
        try:
            if self.plan.root_override:
                _run(["incus", "config", "device", "override", self.name, "root",
                      *[f"{k}={v}" for k, v in self.plan.root_override.items()]])
            for dev, opts in self.plan.devices.items():
                opts = dict(opts)
                dtype = opts.pop("type")
                _run(["incus", "config", "device", "add", self.name, dev, dtype,
                      *[f"{k}={v}" for k, v in opts.items()]])
            t0 = time.perf_counter()
            _run(["incus", "start", self.name], timeout=300)
            self._wait_ready()
            self.startup_s = time.perf_counter() - t0
            self._wait_network()
            self._prepare_guest()
        except Exception:
            self.stop()
            raise
        return self.startup_s

    def _wait_ready(self) -> None:
        # A VM is not exec-able until its incus-agent is up; a container almost at once.
        deadline = time.monotonic() + self.ready_timeout
        while True:
            p = _run(build_exec_argv(self.name, ["true"], cwd="/"), timeout=30, check=False)
            if p.returncode == 0:
                return
            if time.monotonic() > deadline:
                raise SandboxError(f"{self.name} not ready after {self.ready_timeout}s")
            time.sleep(1)

    def _wait_network(self, timeout: float = 60.0) -> None:
        """Wait for a DHCP lease. Exec works before the NIC is up; a probe or agent command
        run in that gap sees no network at all and looks like a perfect firewall."""
        deadline = time.monotonic() + timeout
        while not self.ip_address():
            if time.monotonic() > deadline:
                raise SandboxError(f"{self.name} got no IPv4 address within {timeout}s")
            time.sleep(0.5)

    def _prepare_guest(self) -> None:
        uid = self.plan.exec_uid
        setup = "mkdir -p /workspace"
        if uid is not None:
            setup += f" && chown {uid}:{uid} /workspace"
        r = self.root_exec(setup)
        if not r.ok:
            raise SandboxError(f"guest setup failed: {r.stderr.strip()}")
        if uid is not None:
            r = self.root_exec(f"getent passwd {uid} | cut -d: -f6")
            self.home = r.stdout.strip() or f"/home/{uid}"

    def stop(self) -> float:
        if not self.started or self.attached:
            return 0.0
        t0 = time.perf_counter()
        _run(["incus", "delete", "--force", self.name], timeout=300, check=False)
        self.started = False
        return time.perf_counter() - t0

    def __enter__(self) -> "IncusSandbox":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()

    # ------------------------------------------------------------------ execution
    def _require(self) -> None:
        if not self.started:
            raise SandboxError("sandbox not started")

    def _exec(self, argv: list[str], *, as_root: bool, workdir: str, env: dict[str, str] | None,
              host_timeout: float | None) -> ExecResult:
        self._require()
        full_env = dict(self.plan.exec_env)
        if not as_root:
            full_env["HOME"] = self.home
        full_env.update(env or {})
        cmd = build_exec_argv(
            self.name, argv,
            uid=None if as_root else self.plan.exec_uid,
            env=full_env, cwd=workdir,
            prefix=None if as_root else self.plan.exec_prefix,
        )
        t0 = time.perf_counter()
        try:
            p = subprocess.run(cmd, capture_output=True, timeout=host_timeout)
            code, out, err = p.returncode, p.stdout, p.stderr
        except subprocess.TimeoutExpired as e:
            code, out, err = 124, e.stdout or b"", (e.stderr or b"") + b"\n[host-side timeout]"
        latency = time.perf_counter() - t0
        return ExecResult(shlex.join(argv), code, out.decode("utf-8", "replace"),
                          err.decode("utf-8", "replace"), latency)

    def exec_argv(self, argv: list[str], workdir: str = "/workspace",
                  env: dict[str, str] | None = None) -> ExecResult:
        """Run argv as the agent user (no shell, no timeout wrapper)."""
        return self._exec(argv, as_root=False, workdir=workdir, env=env, host_timeout=None)

    def exec(self, cmd: str, timeout: int = 120, workdir: str = "/workspace",
             env: dict[str, str] | None = None) -> ExecResult:
        """Run a shell command as the agent user, with a hard timeout (exit 124)."""
        r = self._exec(["timeout", "-k", "5", str(timeout), "sh", "-c", cmd], as_root=False,
                       workdir=workdir, env=env, host_timeout=timeout + 60)
        r.cmd = cmd
        return r

    def root_exec(self, cmd: str, timeout: int = 120, workdir: str = "/") -> ExecResult:
        """Harness-only: run a shell command as root, outside the agent's limits."""
        r = self._exec(["timeout", "-k", "5", str(timeout), "sh", "-c", cmd], as_root=True,
                       workdir=workdir, env=None, host_timeout=timeout + 60)
        r.cmd = cmd
        return r

    # ------------------------------------------------------------------ files
    def write_file(self, path: str, data: bytes | str, mode: str | None = None, *,
                   owner_root: bool = False) -> None:
        """Push a file into the instance, owned by the agent user unless owner_root."""
        self._require()
        if isinstance(data, str):
            data = data.encode("utf-8")
        uid = 0 if owner_root or self.plan.exec_uid is None else self.plan.exec_uid
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(data)
            tmp = f.name
        try:
            _run(["incus", "file", "push", tmp, f"{self.name}{path}", "--create-dirs",
                  "--uid", str(uid), "--gid", str(uid), "--mode", mode or "0644"], timeout=120)
        finally:
            Path(tmp).unlink(missing_ok=True)

    def read_file(self, path: str) -> bytes:
        self._require()
        with tempfile.TemporaryDirectory() as d:
            dst = Path(d) / "f"
            _run(["incus", "file", "pull", f"{self.name}{path}", str(dst)], timeout=120)
            return dst.read_bytes()

    def upload_dir(self, host_dir: str | Path, dest: str = "/workspace") -> None:
        host_dir = Path(host_dir)
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            for p in sorted(host_dir.rglob("*")):
                if "__pycache__" in p.parts:
                    continue
                tar.add(p, arcname=str(p.relative_to(host_dir)), recursive=False)
        self.write_file(_SEED_TAR, buf.getvalue(), owner_root=True)
        own = f" && chown -R {self.plan.exec_uid}:{self.plan.exec_uid} {shlex.quote(dest)}" \
            if self.plan.exec_uid is not None else ""
        r = self.root_exec(f"mkdir -p {shlex.quote(dest)} && tar -xf {_SEED_TAR} -C {shlex.quote(dest)}"
                           f" && rm -f {_SEED_TAR}{own}")
        if not r.ok:
            raise SandboxError(f"upload_dir: {r.stderr.strip()}")

    def ip_address(self) -> str | None:
        """First global IPv4 inside the instance (used for the neighbor probe).

        Not looked up by interface name: a container's NIC is eth0, but a VM's is named
        by its PCI slot (enp5s0 on images:ubuntu/24.04)."""
        r = self.root_exec("ip -4 -o addr show scope global | awk '{print $4}' | cut -d/ -f1 | head -n1")
        return r.stdout.strip() or None
