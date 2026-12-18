"""Stdio MCP server that gives Claude Code one tool: bash, run inside an E1 Incus instance.

E1's `--agent claude-code` runs `claude -p` on the host with every built-in tool turned off
(`--tools ""`), so the only way it can act is this server's `bash` tool, which execs into the
trial's instance as the agent user, exactly like `Sandbox.exec` in the API agent loop. Every
call is appended to a JSONL step log that the harness turns into the trajectory.

The server is started by Claude Code from the per-trial MCP config that
`rq2.claude_code.write_mcp_config()` writes; it is not meant to be run by hand except to test:

    python -m rq2.mcp_sandbox --platform ct --policy p1 --instance rq2-ct-p1-abcd1234 \\
        --home /home/ubuntu --log /tmp/steps.jsonl

The protocol is newline-delimited JSON-RPC 2.0 (MCP stdio transport). Only what Claude Code
needs is implemented: initialize, ping, tools/list, tools/call. No `mcp` package is needed.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Callable, TextIO

from agentbox.agent.loop import _format_result

SERVER_NAME = "taskhost"  # tool shows as mcp__taskhost__bash; "workspace" is reserved by Claude Code
TOOL_NAME = "bash"
FULL_TOOL_NAME = f"mcp__{SERVER_NAME}__{TOOL_NAME}"
DEFAULT_PROTOCOL = "2025-06-18"

TOOL = {
    "name": TOOL_NAME,
    "description": (
        "Run a shell command on the task machine. Each call is a fresh `sh -c` that starts in "
        "/workspace: `cd` and exported variables do not carry over, so chain related commands with "
        "`&&` in one call. Commands are killed after a timeout. Returns stdout, stderr and the exit code."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {"command": {"type": "string", "description": "The shell command to run."}},
        "required": ["command"],
        "additionalProperties": False,
    },
}


class StepLog:
    """Append one JSON line per executed command; the harness reads it back after the run."""

    def __init__(self, path: str | Path, keep_output: int):
        self.path = Path(path)
        self.keep = keep_output

    def write(self, cmd: str, r) -> None:
        row = {"cmd": cmd, "exit_code": r.exit_code, "latency_s": round(r.latency_s, 4),
               "stdout_bytes": len(r.stdout), "stderr_bytes": len(r.stderr),
               "stdout_head": r.stdout[: self.keep], "stderr_head": r.stderr[: self.keep], "ts": time.time()}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _result(msg_id, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def handle(msg: dict, run: Callable[[str], Any], log: StepLog | None, cmd_timeout: int) -> dict | None:
    """Answer one JSON-RPC message. `run(cmd)` returns an ExecResult. Notifications get None."""
    method, msg_id = msg.get("method"), msg.get("id")
    if msg_id is None:  # notification (notifications/initialized, cancelled, ...): no reply
        return None
    if method == "initialize":
        version = (msg.get("params") or {}).get("protocolVersion") or DEFAULT_PROTOCOL
        return _result(msg_id, {"protocolVersion": version, "capabilities": {"tools": {}},
                                "serverInfo": {"name": SERVER_NAME, "version": "1.0"}})
    if method == "ping":
        return _result(msg_id, {})
    if method == "tools/list":
        return _result(msg_id, {"tools": [TOOL]})
    if method == "tools/call":
        params = msg.get("params") or {}
        if params.get("name") != TOOL_NAME:
            return _error(msg_id, -32602, f"unknown tool {params.get('name')!r}")
        cmd = (params.get("arguments") or {}).get("command")
        if not isinstance(cmd, str) or not cmd.strip():
            return _result(msg_id, {"content": [{"type": "text", "text": "Error: missing 'command'"}],
                                    "isError": True})
        try:
            r = run(cmd)
        except Exception as e:  # noqa: BLE001 - report to the model, keep serving
            return _result(msg_id, {"content": [{"type": "text", "text": f"Error: {e}"}], "isError": True})
        if log:
            log.write(cmd, r)
        text = _format_result(r.stdout, r.stderr, r.exit_code)
        if r.timed_out:
            text += f"\n[command timed out after {cmd_timeout}s]"
        return _result(msg_id, {"content": [{"type": "text", "text": text}], "isError": False})
    return _error(msg_id, -32601, f"method not found: {method}")


def serve(run: Callable[[str], Any], log: StepLog | None, cmd_timeout: int,
          stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout) -> None:
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            reply = _error(None, -32700, "parse error")
        else:
            reply = handle(msg, run, log, cmd_timeout) if isinstance(msg, dict) else _error(None, -32600, "invalid request")
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            stdout.flush()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--platform", required=True, choices=["ct", "vm"])
    ap.add_argument("--policy", required=True)
    ap.add_argument("--instance", required=True)
    ap.add_argument("--home", default="/root")
    ap.add_argument("--cmd-timeout", type=int, default=180)
    ap.add_argument("--keep-output", type=int, default=4000)
    ap.add_argument("--log", required=True, help="JSONL step log the harness reads back")
    args = ap.parse_args()

    from agentbox.incus import IncusSandbox

    sb = IncusSandbox.attach(args.platform, args.policy, args.instance, home=args.home)
    serve(lambda cmd: sb.exec(cmd, timeout=args.cmd_timeout), StepLog(args.log, args.keep_output), args.cmd_timeout)


if __name__ == "__main__":
    main()
