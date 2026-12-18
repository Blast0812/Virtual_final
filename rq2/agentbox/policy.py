"""Security policy model and the compiler that turns a policy into Docker run kwargs.

The same compiled kwargs are passed to every runtime (runc / runsc / kata), which
is what makes the "same policy x different runtime" comparison possible.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml

from .paths import POLICY_DIR, REPO_ROOT

NETWORK_MODES = ("open", "none", "allowlist")
WORKSPACE_MODES = ("bind", "tmpfs")


@dataclass
class NetworkPolicy:
    mode: str = "open"  # open: default bridge | none: no NIC | allowlist: internal net + filtering proxy
    allow: list[str] = field(default_factory=list)  # domains reachable through the proxy (subdomains included)


@dataclass
class FilesystemPolicy:
    rootfs_readonly: bool = False
    workspace: str = "bind"  # bind: host temp dir | tmpfs: in-sandbox tmpfs (size-limited)
    workspace_size: str | None = None  # tmpfs only, e.g. "1g"
    tmp_size: str | None = None  # mount a size-limited tmpfs on /tmp when set


@dataclass
class ResourcePolicy:
    memory: str | None = None  # e.g. "1g"; swap is disabled by setting memswap = memory
    cpus: float | None = None
    pids: int | None = None


@dataclass
class Policy:
    name: str
    network: NetworkPolicy = field(default_factory=NetworkPolicy)
    filesystem: FilesystemPolicy = field(default_factory=FilesystemPolicy)
    resources: ResourcePolicy = field(default_factory=ResourcePolicy)
    seccomp: str = "default"  # "default" | "unconfined" | path to a JSON profile (relative to repo root)
    apparmor: str = "default"  # "default" | "unconfined"
    cap_drop: list[str] = field(default_factory=list)
    cap_add: list[str] = field(default_factory=list)
    no_new_privileges: bool = False
    user: str | None = None  # e.g. "1000:1000"
    env: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Policy":
        data = dict(data)
        _reject_unknown(cls, data, "policy")
        nested = {
            "network": NetworkPolicy,
            "filesystem": FilesystemPolicy,
            "resources": ResourcePolicy,
        }
        for key, sub in nested.items():
            raw = data.get(key) or {}
            _reject_unknown(sub, raw, f"policy.{key}")
            data[key] = sub(**raw)
        data["env"] = {str(k): str(v) for k, v in (data.get("env") or {}).items()}
        policy = cls(**data)
        policy.validate()
        return policy

    def validate(self) -> None:
        if self.network.mode not in NETWORK_MODES:
            raise ValueError(f"network.mode must be one of {NETWORK_MODES}, got {self.network.mode!r}")
        if self.network.mode == "allowlist" and not self.network.allow:
            raise ValueError("network.mode=allowlist needs at least one domain in network.allow")
        if self.filesystem.workspace not in WORKSPACE_MODES:
            raise ValueError(f"filesystem.workspace must be one of {WORKSPACE_MODES}")
        if self.apparmor not in ("default", "unconfined"):
            raise ValueError("apparmor must be 'default' or 'unconfined'")

    def seccomp_path(self) -> Path | None:
        if self.seccomp in ("default", "unconfined"):
            return None
        p = Path(self.seccomp)
        return p if p.is_absolute() else REPO_ROOT / p


def _reject_unknown(cls, data: dict, where: str) -> None:
    known = {f.name for f in fields(cls)}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"unknown keys in {where}: {sorted(unknown)}")


def load_policy(name_or_path: str | Path) -> Policy:
    """Load `policies/<name>.yaml`, or a policy file given by path."""
    p = Path(name_or_path)
    if p.suffix not in (".yaml", ".yml"):
        p = POLICY_DIR / f"{name_or_path}.yaml"
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    data.setdefault("name", p.stem)
    return Policy.from_dict(data)


def proxy_env(proxy_url: str) -> dict[str, str]:
    no_proxy = "localhost,127.0.0.1"
    return {
        "HTTP_PROXY": proxy_url,
        "HTTPS_PROXY": proxy_url,
        "http_proxy": proxy_url,
        "https_proxy": proxy_url,
        "NO_PROXY": no_proxy,
        "no_proxy": no_proxy,
    }


def compile_policy(
    policy: Policy,
    *,
    workspace_dir: str | None = None,
    network_name: str | None = None,
    proxy_url: str | None = None,
) -> dict[str, Any]:
    """Translate a Policy into keyword arguments for docker-py `containers.run()`.

    Pure function (no Docker calls) so it can be unit-tested anywhere.
    """
    kw: dict[str, Any] = {}
    env = dict(policy.env)

    # --- network ---------------------------------------------------------
    mode = policy.network.mode
    if mode == "none":
        kw["network_mode"] = "none"
    elif mode == "allowlist":
        if not network_name or not proxy_url:
            raise ValueError("allowlist policy needs network_name and proxy_url (see netpolicy.ensure_allowlist)")
        kw["network"] = network_name
        env.update(proxy_env(proxy_url))
    # mode == "open": Docker's default bridge, nothing to add

    # --- filesystem ------------------------------------------------------
    fs = policy.filesystem
    kw["read_only"] = fs.rootfs_readonly
    tmpfs: dict[str, str] = {}
    if fs.tmp_size:
        tmpfs["/tmp"] = f"rw,mode=1777,size={fs.tmp_size}"
    elif fs.rootfs_readonly:
        tmpfs["/tmp"] = "rw,mode=1777"  # most tools break without a writable /tmp
    if fs.workspace == "tmpfs":
        opts = "rw,mode=1777"
        if fs.workspace_size:
            opts += f",size={fs.workspace_size}"
        tmpfs["/workspace"] = opts
    else:
        if workspace_dir is None:
            raise ValueError("bind workspace needs workspace_dir")
        kw["volumes"] = {workspace_dir: {"bind": "/workspace", "mode": "rw"}}
    if tmpfs:
        kw["tmpfs"] = tmpfs

    # --- resources (cgroups) ---------------------------------------------
    res = policy.resources
    if res.memory:
        kw["mem_limit"] = res.memory
        kw["memswap_limit"] = res.memory  # no swap
    if res.cpus:
        kw["nano_cpus"] = int(res.cpus * 1e9)
    if res.pids:
        kw["pids_limit"] = res.pids

    # --- syscall / LSM / privileges --------------------------------------
    security_opt: list[str] = []
    if policy.seccomp == "unconfined":
        security_opt.append("seccomp=unconfined")
    elif policy.seccomp != "default":
        # The Engine API wants the profile *content*; the docker CLI reads the file for you, docker-py does not.
        profile = json.loads(policy.seccomp_path().read_text(encoding="utf-8"))
        security_opt.append("seccomp=" + json.dumps(profile, separators=(",", ":")))
    if policy.apparmor == "unconfined":
        security_opt.append("apparmor=unconfined")
    if policy.no_new_privileges:
        security_opt.append("no-new-privileges:true")
    if security_opt:
        kw["security_opt"] = security_opt
    if policy.cap_drop:
        kw["cap_drop"] = list(policy.cap_drop)
    if policy.cap_add:
        kw["cap_add"] = list(policy.cap_add)
    if policy.user:
        kw["user"] = policy.user
    if env:
        kw["environment"] = env
    return kw
