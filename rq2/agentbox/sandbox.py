"""Sandbox: one isolated execution environment, backed by Docker + a chosen OCI runtime.

    sb = Sandbox(runtime="gvisor", policy="strict")
    sb.start()                      # returns cold-start seconds
    r = sb.exec("python3 -V")       # ExecResult(exit_code, stdout, stderr, latency_s)
    sb.write_file("/workspace/a.py", "print(1)")
    sb.stop()

Every exec is a fresh `sh -c` started at /workspace: `cd` and exported variables do
not persist between calls (the agent's system prompt says so).
"""

from __future__ import annotations

import base64
import io
import os
import shlex
import shutil
import tarfile
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import netpolicy
from .policy import Policy, compile_policy, load_policy

# agentbox runtime name -> name registered in /etc/docker/daemon.json (see scripts/setup_host.sh)
RUNTIMES = {"runc": "runc", "gvisor": "runsc", "kata": "kata"}
DEFAULT_IMAGE = "agentbox/base:latest"
_CHUNK = 48 * 1024  # raw bytes per exec when streaming a file in (base64 makes it ~64 KiB of argv)
_SEED_TAR = "/tmp/.agentbox-seed.tar"


@dataclass
class ExecResult:
    cmd: str
    exit_code: int
    stdout: str
    stderr: str
    latency_s: float

    @property
    def ok(self) -> bool:
        return self.exit_code == 0

    @property
    def timed_out(self) -> bool:
        return self.exit_code == 124  # coreutils `timeout`

    @property
    def killed(self) -> bool:
        return self.exit_code == 137  # SIGKILL, usually the OOM killer


class SandboxError(RuntimeError):
    pass


def _decode(b: bytes | None) -> str:
    return b.decode("utf-8", errors="replace") if b else ""


class Sandbox:
    def __init__(
        self,
        runtime: str = "runc",
        policy: Policy | str = "default",
        image: str = DEFAULT_IMAGE,
        *,
        client=None,
        name: str | None = None,
    ):
        if runtime not in RUNTIMES:
            raise ValueError(f"runtime must be one of {list(RUNTIMES)}, got {runtime!r}")
        self.runtime = runtime
        self.policy = load_policy(policy) if isinstance(policy, str) else policy
        self.image = image
        self.name = name or f"agentbox-{runtime}-{self.policy.name}-{uuid.uuid4().hex[:8]}"
        self._client = client
        self.container = None
        self.workspace_dir: str | None = None
        self.startup_s: float | None = None

    # ------------------------------------------------------------------ lifecycle
    @property
    def client(self):
        if self._client is None:
            import docker

            self._client = docker.from_env()
        return self._client

    def start(self) -> float:
        """Create the sandbox and wait until it can run a command. Returns cold-start seconds.

        Network/proxy setup and workspace creation happen before the timer starts:
        they are shared infrastructure, not per-sandbox cost.
        """
        if self.container is not None:
            raise SandboxError("sandbox already started")
        net_name = proxy_url = None
        if self.policy.network.mode == "allowlist":
            net_name, proxy_url = netpolicy.ensure_allowlist(self.client, self.policy)
        if self.policy.filesystem.workspace == "bind":
            self.workspace_dir = tempfile.mkdtemp(prefix="agentbox-ws-")
            os.chmod(self.workspace_dir, 0o777)
        kwargs = compile_policy(
            self.policy, workspace_dir=self.workspace_dir, network_name=net_name, proxy_url=proxy_url
        )

        t0 = time.perf_counter()
        self.container = self.client.containers.run(
            self.image,
            command=["sleep", "infinity"],
            name=self.name,
            detach=True,
            runtime=RUNTIMES[self.runtime],
            working_dir="/workspace",
            labels={
                netpolicy.LABEL: "1",
                "agentbox.runtime": self.runtime,
                "agentbox.policy": self.policy.name,
            },
            **kwargs,
        )
        r = self.exec_argv(["true"])
        if not r.ok:
            raise SandboxError(f"sandbox did not become ready: {r.stderr.strip()}")
        self.startup_s = time.perf_counter() - t0
        return self.startup_s

    def stop(self) -> float:
        """Destroy the sandbox. Returns teardown seconds."""
        if self.container is None:
            return 0.0
        if self.workspace_dir:
            # Files created by root inside the sandbox would be undeletable from the host.
            try:
                self.exec_argv(["sh", "-c", "rm -rf /workspace/* /workspace/.[!.]* 2>/dev/null; true"])
            except Exception:
                pass
        t0 = time.perf_counter()
        self.container.remove(force=True)
        dt = time.perf_counter() - t0
        self.container = None
        if self.workspace_dir:
            shutil.rmtree(self.workspace_dir, ignore_errors=True)
            self.workspace_dir = None
        return dt

    def __enter__(self) -> "Sandbox":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()

    # ------------------------------------------------------------------ execution
    def _require(self) -> None:
        if self.container is None:
            raise SandboxError("sandbox not started")

    def exec_argv(
        self, argv: list[str], workdir: str = "/workspace", env: dict[str, str] | None = None
    ) -> ExecResult:
        """Run argv directly (no shell, no timeout wrapper). Used by micro-benchmarks."""
        self._require()
        t0 = time.perf_counter()
        res = self.container.exec_run(argv, demux=True, workdir=workdir, environment=env)
        latency = time.perf_counter() - t0
        out, err = res.output if res.output else (None, None)
        code = res.exit_code if res.exit_code is not None else -1
        return ExecResult(shlex.join(argv), code, _decode(out), _decode(err), latency)

    def exec(
        self,
        cmd: str,
        timeout: int = 120,
        workdir: str = "/workspace",
        env: dict[str, str] | None = None,
    ) -> ExecResult:
        """Run a shell command with a hard timeout (exit code 124 on timeout)."""
        r = self.exec_argv(["timeout", "-k", "5", str(timeout), "sh", "-c", cmd], workdir=workdir, env=env)
        r.cmd = cmd
        return r

    # ------------------------------------------------------------------ files
    def write_file(self, path: str, data: bytes | str, mode: str | None = None) -> None:
        """Write a file inside the sandbox. Works on every runtime and on tmpfs/read-only
        layouts, because it only uses exec (docker cp does not reach tmpfs mounts)."""
        if isinstance(data, str):
            data = data.encode("utf-8")
        q = shlex.quote(path)
        r = self.exec(f'mkdir -p "$(dirname {q})" && : > {q}')
        if not r.ok:
            raise SandboxError(f"write_file {path}: {r.stderr.strip()}")
        for i in range(0, len(data), _CHUNK):
            b64 = base64.b64encode(data[i : i + _CHUNK]).decode("ascii")
            r = self.exec(f"printf %s {b64} | base64 -d >> {q}")
            if not r.ok:
                raise SandboxError(f"write_file {path}: {r.stderr.strip()}")
        if mode:
            self.exec(f"chmod {shlex.quote(mode)} {q}")

    def read_file(self, path: str) -> bytes:
        r = self.exec(f"base64 {shlex.quote(path)}")
        if not r.ok:
            raise SandboxError(f"read_file {path}: {r.stderr.strip()}")
        return base64.b64decode(r.stdout)

    def upload_dir(self, host_dir: str | Path, dest: str = "/workspace") -> None:
        """Copy a host directory's contents into the sandbox (used to seed task repos)."""
        host_dir = Path(host_dir)
        if self.workspace_dir and dest == "/workspace":
            shutil.copytree(host_dir, self.workspace_dir, dirs_exist_ok=True)
            return
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            for p in sorted(host_dir.rglob("*")):
                if "__pycache__" in p.parts:
                    continue
                tar.add(p, arcname=str(p.relative_to(host_dir)), recursive=False)
        self.write_file(_SEED_TAR, buf.getvalue())
        r = self.exec(f"mkdir -p {shlex.quote(dest)} && tar -xf {_SEED_TAR} -C {shlex.quote(dest)} && rm -f {_SEED_TAR}")
        if not r.ok:
            raise SandboxError(f"upload_dir: {r.stderr.strip()}")
