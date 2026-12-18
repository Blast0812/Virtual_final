"""Egress allowlist: an internal Docker network plus a filtering HTTP(S) proxy.

    sandbox ──(internal net, no route out)──▶ agentbox-proxy-<policy> ──(bridge)──▶ internet
                                               tinyproxy, domain allowlist

The sandbox only gets HTTP(S) through the proxy. Raw TCP/UDP and DNS for external
names fail because the internal network has no gateway. The proxy always runs on
runc: it is trusted infrastructure, not the thing under test, so the same network
policy applies identically to runc, gVisor and Kata sandboxes.
"""

from __future__ import annotations

from .policy import Policy

PROXY_IMAGE = "agentbox/proxy:latest"
PROXY_PORT = 8888
LABEL = "agentbox"


def network_name(policy: Policy) -> str:
    return f"agentbox-int-{policy.name}"


def proxy_name(policy: Policy) -> str:
    return f"agentbox-proxy-{policy.name}"


def ensure_allowlist(client, policy: Policy) -> tuple[str, str]:
    """Create (or reuse) the internal network and proxy for `policy`.

    Returns (network_name, proxy_url). Idempotent: a proxy whose allowlist no
    longer matches the policy is recreated.
    """
    import docker

    net_name = network_name(policy)
    try:
        net = client.networks.get(net_name)
    except docker.errors.NotFound:
        net = client.networks.create(net_name, driver="bridge", internal=True, labels={LABEL: "1"})

    pname = proxy_name(policy)
    domains = " ".join(policy.network.allow)
    proxy = None
    try:
        proxy = client.containers.get(pname)
        if proxy.labels.get("agentbox.allow") != domains:
            proxy.remove(force=True)
            proxy = None
        elif proxy.status != "running":
            proxy.start()
    except docker.errors.NotFound:
        proxy = None

    if proxy is None:
        proxy = client.containers.run(
            PROXY_IMAGE,
            name=pname,
            detach=True,
            network="bridge",
            environment={"ALLOW_DOMAINS": domains},
            labels={LABEL: "1", "agentbox.allow": domains},
        )
        net.connect(proxy)
    return net_name, f"http://{pname}:{PROXY_PORT}"


def teardown_all(client) -> int:
    """Remove every container and network carrying the agentbox label."""
    removed = 0
    for c in client.containers.list(all=True, filters={"label": LABEL}):
        c.remove(force=True)
        removed += 1
    for n in client.networks.list(filters={"label": LABEL}):
        n.remove()
        removed += 1
    return removed
