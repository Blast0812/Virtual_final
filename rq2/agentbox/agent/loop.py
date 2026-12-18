"""Minimal LLM coding agent whose only tool is bash inside a Sandbox.

Uses the Claude Messages API with a manual tool loop (not Managed Agents): the whole
point of this project is that *we* host and isolate the execution environment, and
every command must be timed and recorded into a Trajectory.
"""

from __future__ import annotations

from ..sandbox import Sandbox
from ..tasks import Task
from .trajectory import Step, Trajectory

DEFAULT_MODEL = "claude-opus-5-5"
MAX_OUTPUT_CHARS = 16_000  # per tool result, so a noisy command can't flood the context

SYSTEM_PROMPT = """\
You are a software engineering agent working inside an isolated Linux sandbox.
The task's repository is at /workspace. Use the bash tool to inspect files, edit code \
and run tests.

Each bash call runs in a fresh shell that starts in /workspace: `cd` and exported \
variables do not carry over, so chain related commands with `&&` in one call. Commands \
are killed after a timeout. Network access may be restricted; if a download fails, say \
so instead of retrying many times.

When the task is complete, stop calling tools and reply with a short summary of what \
you changed and how you verified it."""

BASH_TOOL = {"type": "bash_20250124", "name": "bash"}


def _format_result(stdout: str, stderr: str, exit_code: int) -> str:
    text = stdout
    if stderr:
        text += ("\n" if text else "") + "[stderr]\n" + stderr
    if len(text) > MAX_OUTPUT_CHARS:
        half = MAX_OUTPUT_CHARS // 2
        text = text[:half] + f"\n... [{len(text) - MAX_OUTPUT_CHARS} chars truncated] ...\n" + text[-half:]
    return f"{text}\n[exit code: {exit_code}]"


def run_agent(
    sandbox: Sandbox,
    task: Task,
    *,
    model: str = DEFAULT_MODEL,
    effort: str = "medium",
    max_steps: int = 40,
    cmd_timeout: int = 300,
    use_fallbacks: bool = True,
    verbose: bool = True,
    keep_output: int = 0,
) -> Trajectory:
    """Run the agent on `task` in a started sandbox and return the recorded trajectory."""
    import anthropic  # lazy, so harness modules import (and unit-test) without the SDK

    client = anthropic.Anthropic()
    traj = Trajectory(task_id=task.id, model=model, runtime=sandbox.runtime, policy=sandbox.policy.name)

    if task.repo:
        sandbox.upload_dir(task.repo)
    if task.setup:
        sandbox.exec(task.setup, timeout=cmd_timeout)

    messages: list[dict] = [{"role": "user", "content": task.prompt}]
    extra: dict = {}
    if use_fallbacks:
        # If the model declines a turn, the API retries it on a fallback model chosen by category.
        extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}

    for _ in range(max_steps):
        response = client.beta.messages.create(
            model=model,
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            tools=[BASH_TOOL],
            messages=messages,
            output_config={"effort": effort},
            **extra,
        )
        traj.usage["input_tokens"] += response.usage.input_tokens
        traj.usage["output_tokens"] += response.usage.output_tokens

        if response.stop_reason == "refusal":
            traj.status = "refused"
            break
        # Append the full content unchanged (thinking blocks included) on every turn.
        messages.append({"role": "assistant", "content": response.content})
        if response.stop_reason == "pause_turn":
            continue

        tool_uses = [b for b in response.content if b.type == "tool_use"]
        if not tool_uses:
            traj.status = "max_tokens" if response.stop_reason == "max_tokens" else "done"
            traj.final_text = "".join(b.text for b in response.content if b.type == "text")
            break

        results = []
        for block in tool_uses:
            inp = block.input if isinstance(block.input, dict) else {}
            cmd = inp.get("command")
            if inp.get("restart"):
                content = "bash tool restarted (every call already runs in a fresh shell)."
            elif not isinstance(cmd, str) or not cmd.strip():
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": "Error: missing 'command'", "is_error": True})
                continue
            else:
                r = sandbox.exec(cmd, timeout=cmd_timeout)
                traj.steps.append(Step(cmd=cmd, exit_code=r.exit_code, latency_s=r.latency_s,
                                       stdout_bytes=len(r.stdout), stderr_bytes=len(r.stderr),
                                       stdout_head=r.stdout[:keep_output], stderr_head=r.stderr[:keep_output]))
                if verbose:
                    print(f"[{len(traj.steps):>3}] exit={r.exit_code:<3} {r.latency_s:6.2f}s  {cmd[:100]}")
                content = _format_result(r.stdout, r.stderr, r.exit_code)
                if r.timed_out:
                    content += f"\n[command timed out after {cmd_timeout}s]"
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": content})
        messages.append({"role": "user", "content": results})
    else:
        traj.status = "max_steps"

    return traj
