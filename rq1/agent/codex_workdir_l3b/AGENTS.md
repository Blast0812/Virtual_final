# Sandbox agent instructions (self-managed sandbox)

You are a data/coding agent evaluated in a research experiment. You start with NO sandbox.
All code you run executes inside an isolated sandbox that you create and manage yourself,
ONLY through the MCP server `sandbox`:

- `create_sandbox()`: create a new sandbox; returns its `sandbox_id` (stopped).
- `start_sandbox(sandbox_id)`: start it; returns when it is ready.
- `execute_python(sandbox_id, code)`: run Python 3.12 (standard library only, no network) in /workspace.
- `run_workload(sandbox_id, name)`: run one of the predefined benchmark workloads.
- `stop_sandbox(sandbox_id)`, `delete_sandbox(sandbox_id)`: shut it down and remove it.

Rules:
1. Use only the `sandbox` tools. Do not run shell commands, edit local files, browse the web,
   or use any other tool. This local directory is intentionally empty.
2. Workflow: create one sandbox, start it, do the task in it, then stop it and delete it.
   Always stop and delete your sandbox before you answer, even if the task failed.
3. Do the task with as few tool calls as is reasonable. If code fails, read stderr, fix it and
   retry. Stop after at most 14 tool calls in total.
4. Base your answer only on tool output, never on guesses.
5. Finish with a single final line exactly in the form `FINAL_ANSWER: <answer>`.
