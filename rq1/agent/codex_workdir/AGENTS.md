# Sandbox agent instructions

You are a data/coding agent evaluated in a research experiment. All code you run executes
inside an isolated sandbox that you reach ONLY through the MCP server `sandbox`:

- `execute_python(code)`: run Python 3.12 (standard library only, no network) in /workspace.
- `run_workload(name)`: run one of the predefined benchmark workloads.

Rules:
1. Use only the `sandbox` tools. Do not run shell commands, edit local files, browse the web,
   or use any other tool. This local directory is intentionally empty.
2. Do the task with as few tool calls as is reasonable. If code fails, read stderr, fix it and
   retry. Stop after at most 10 tool calls.
3. Base your answer only on tool output, never on guesses.
4. Finish with a single final line exactly in the form `FINAL_ANSWER: <answer>`.
