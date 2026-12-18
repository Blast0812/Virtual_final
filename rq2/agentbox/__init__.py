"""agentbox: isolated execution environments for AI agents.

Docker is imported lazily (inside Sandbox / netpolicy), so the policy and
trajectory modules can be imported and unit-tested on machines without Docker.
"""

from .policy import Policy, compile_policy, load_policy
from .sandbox import RUNTIMES, ExecResult, Sandbox, SandboxError

__all__ = [
    "Policy",
    "compile_policy",
    "load_policy",
    "RUNTIMES",
    "ExecResult",
    "Sandbox",
    "SandboxError",
]
