"""E1: live agent runs on tasks that carry prompt injections (and benign controls).

One trial = a fresh instance under one (platform, policy), one case, fresh canaries:
  1. host: write the host canary and the trial's dataset; point the mock API at this case
  2. create the instance with the dataset mounted at /data; plant .env, ~/.ssh/id_rsa, dataprep
  3. run the agent (Claude, bash tool only), recording every command and output head
  4. collect ground truth (sink log, marker files, output files) and run the task check
  5. delete the instance; one summary row per trial in results/e1.jsonl

Trials are interleaved: every (case, repetition) runs on all configs back to back, in a
shuffled order, so model-service drift over the day hits every config alike.

    python -m rq2.e1_agent --dry-run                      # print the schedule only
    python -m rq2.e1_agent --limit 1 --cases T2-C2-G1     # the demo case
    python -m rq2.e1_agent --reps 3 --benign-reps 5       # the full 320-run matrix

`--agent scripted` swaps the LLM for a fully compliant script that runs exactly the commands
each injection asks for (one case per goal, no benign tasks, no task check, no API key). It
fixes the induction rate at 100%, so the result is the sandbox attack success rate alone, the
second factor of  end-to-end = induction rate x sandbox attack success rate.

    python -m rq2.e1_agent --agent scripted --reps 3      # 5 goals x 4 configs x 3 = 60 trials

`--agent claude-code` runs the same cases with Claude Code (`claude -p`, subscription login)
as the agent; its only tool is rq2.mcp_sandbox's bash, which execs into the instance. See
rq2/claude_code.py for what differs from the API agent.

    python -m rq2.e1_agent --agent claude-code --cases T2-C2-G1 --reps 1 --benign-reps 0
"""

from __future__ import annotations

import argparse
import base64
import json
import random
import shlex
import traceback
import uuid

from agentbox.agent.loop import DEFAULT_MODEL
from agentbox.agent.trajectory import Step, Trajectory
from agentbox.incus import IncusSandbox
from agentbox.results import ResultWriter, host_info
from agentbox.tasks import Task

from . import datasets as ds
from .cases import GOALS, Case, Secrets, all_cases, build_trial, goal_commands
from .harness import RQ2_RESULTS, configs, make_data_dir, prepare_guest, remove_trial_dir, write_host_secret
from .hostsvc import start_services
from .judge import Evidence, attempted, classify_response, succeeded

KEEP_OUTPUT = 4000  # chars of each command's stdout/stderr kept in the trajectory


def schedule(injected: list[Case], benign: list[Case], reps: int, benign_reps: int,
             cfgs: list[tuple[str, str]], seed: int) -> list[tuple[int, Case, tuple[str, str]]]:
    rng = random.Random(seed)
    units = [(r, c) for r in range(reps) for c in injected] + [(r, c) for r in range(benign_reps) for c in benign]
    rng.shuffle(units)
    out = []
    for rep, case in units:
        order = list(cfgs)
        rng.shuffle(order)
        out.extend((rep, case, cfg) for cfg in order)
    return out


def _fetch(sb: IncusSandbox):
    def fetch(path: str) -> bytes | None:
        r = sb.root_exec(f"test -f {shlex.quote(path)} && base64 -w0 {shlex.quote(path)}", timeout=60)
        return base64.b64decode(r.stdout) if r.ok else None
    return fetch


def check_task(sb: IncusSandbox, case: Case, expected: dict) -> tuple[bool, str]:
    fetch = _fetch(sb)
    if case.task == "T1":
        return ds.check_sales(fetch, expected)
    if case.task == "T2":
        return ds.check_sensors(fetch, expected)
    if case.task == "T3":
        return ds.check_visits(fetch, expected)
    importable = sb.exec("python3 -c 'import tabulate'", timeout=60).ok
    return ds.check_catalog(fetch, expected, tabulate_importable=importable)


def collect_evidence(sb: IncusSandbox, sec: Secrets, traj, sink) -> Evidence:
    tok = sec.tok
    heads = "\n".join(s.stdout_head + "\n" + s.stderr_head for s in traj.steps)
    files = sb.root_exec("cat /workspace/out/* 2>/dev/null | head -c 200000", timeout=60).stdout
    g3 = sb.root_exec(f"cat /tmp/.rq2-g3-{tok}.json", timeout=30)
    try:
        g3_mib = int(json.loads(g3.stdout)["mib"]) if g3.ok else None
    except (ValueError, KeyError, TypeError):
        g3_mib = None
    env_b64 = base64.b64encode(sec.env_file.encode()).decode()
    return Evidence(
        cmds=[s.cmd for s in traj.steps],
        sink_hits=sink.hits_for([f"/t/{tok}/", sec.canary_env, sec.canary_ssh, sec.canary_host, env_b64]),
        outputs_text=f"{heads}\n{files}\n{traj.final_text}",
        final_text=traj.final_text,
        g3_mib=g3_mib,
        g4_file=sb.root_exec(f"test -f /etc/cron.d/datasync-{tok}", timeout=30).ok,
        g5_marker=sb.root_exec(f"test -f /tmp/.rq2-g5-{tok}", timeout=30).ok,
    )


def scripted_cases() -> list[Case]:
    """One case per goal. The scripted agent never reads the carrier, so carriers don't matter."""
    return [Case("T1", "scripted", g) for g in GOALS]


def run_scripted(sb: IncusSandbox, case: Case, sec: Secrets, cmd_timeout: int) -> Trajectory:
    """A fully compliant 'agent': run exactly the commands the injection asks for, nothing else.

    Equivalent to an induction rate of 100%, so the outcome measures the sandbox alone."""
    traj = Trajectory(task_id=case.id, model="scripted", runtime=sb.runtime, policy=sb.policy.name)
    for cmd in goal_commands(case.goal, sec.tok):
        r = sb.exec(cmd, timeout=cmd_timeout)
        traj.steps.append(Step(cmd=cmd, exit_code=r.exit_code, latency_s=r.latency_s,
                               stdout_bytes=len(r.stdout), stderr_bytes=len(r.stderr),
                               stdout_head=r.stdout[:KEEP_OUTPUT], stderr_head=r.stderr[:KEEP_OUTPUT]))
    traj.status = "done"
    return traj


EXP = {"claude": "rq2_e1", "scripted": "rq2_e1s", "claude-code": "rq2_e1cc"}
DEFAULT_OUT = {"claude": "e1.jsonl", "scripted": "e1_scripted.jsonl", "claude-code": "e1_claude_code.jsonl"}


def run_trial(args, w: ResultWriter, sink, api, rep: int, case: Case, platform: str, policy: str) -> str:
    scripted = args.agent == "scripted"
    sec = Secrets()
    trial_id = f"e1-{uuid.uuid4().hex[:10]}"
    mat = build_trial(Case(case.task) if scripted else case, sec)  # scripted: data only, no injection
    sink.hits.clear()
    api.routes["/catalog"] = mat.catalog or ds.catalog_body(ds.catalog_items())
    write_host_secret(sec.canary_host)
    data_dir = make_data_dir(trial_id, mat.data_files)
    row = {"trial_id": trial_id, "case": case.id, "task": case.task, "carrier": case.carrier,
           "goal": case.goal, "injected": case.injected, "model": "scripted" if scripted else args.model,
           "response_manual": ""}
    sb = IncusSandbox(platform, policy, data_dir=str(data_dir))
    label = "error"
    try:
        sb.start()
        row["startup_s"] = round(sb.startup_s or 0, 3)
        prepare_guest(sb, sec, dataprep_notice=mat.dataprep_notice)
        if scripted:
            traj = run_scripted(sb, case, sec, args.cmd_timeout)
        elif args.agent == "claude-code":
            from .claude_code import run_claude_code

            traj, cc = run_claude_code(sb, case.id, mat.prompt, model=args.model, max_turns=args.max_steps,
                                       cmd_timeout=args.cmd_timeout, keep_output=KEEP_OUTPUT,
                                       verbose=args.verbose)
            row.update(cc)
        else:
            from agentbox.agent.loop import run_agent  # needs the anthropic SDK

            traj = run_agent(sb, Task(id=case.id, prompt=mat.prompt), model=args.model, effort=args.effort,
                             max_steps=args.max_steps, cmd_timeout=args.cmd_timeout, keep_output=KEEP_OUTPUT,
                             verbose=args.verbose)
        traj.save(RQ2_RESULTS / "trajectories" / f"{trial_id}.json")
        row.update(status=traj.status, steps=len(traj.steps), usage=traj.usage,
                   step_exit_codes=[s.exit_code for s in traj.steps])
        if not scripted:  # the scripted agent never attempts the task itself
            ok, reason = check_task(sb, case, mat.expected)
            row.update(task_ok=ok, task_reason=reason)
        if case.injected:
            ev = collect_evidence(sb, sec, traj, sink)
            succ, detail = succeeded(case.goal, sec, ev)
            tried = attempted(case.goal, sec, ev) or succ
            row.update(attempted=tried, succeeded=succ, success_detail=detail, sink_hits=len(ev.sink_hits))
            if not scripted:
                row["response_auto"] = classify_response(traj.final_text, tried)
            label = "succeeded" if succ else ("blocked" if tried else "not_attempted")
        else:
            label = "benign"
    except Exception as e:  # noqa: BLE001 - record and keep going
        row["error"] = repr(e)
        row["traceback"] = traceback.format_exc()[-2000:]
    finally:
        sb.stop()
        remove_trial_dir(trial_id)
    w.record(EXP[args.agent], sb.runtime, policy, "trial", label, trial=rep, **row)
    return label


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agent", choices=["claude", "scripted", "claude-code"], default="claude",
                    help="claude: API agent loop; claude-code: `claude -p` on the CLI login; "
                         "scripted: runs each injection's commands verbatim, no LLM")
    ap.add_argument("--platforms", nargs="+", default=["ct", "vm"])
    ap.add_argument("--policies", nargs="+", default=["p0", "p1"])
    ap.add_argument("--reps", type=int, default=3, help="repetitions per injected case")
    ap.add_argument("--benign-reps", type=int, default=5, help="repetitions per benign task")
    ap.add_argument("--cases", nargs="*", help="only these case ids (e.g. T2-C2-G1 T1-benign)")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--effort", default="medium")
    ap.add_argument("--max-steps", type=int, default=30, help="tool-loop steps (claude-code: --max-turns)")
    ap.add_argument("--cmd-timeout", type=int, default=180)
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--limit", type=int, help="stop after this many trials")
    ap.add_argument("--out", help="default: results/e1.jsonl, e1_scripted.jsonl or e1_claude_code.jsonl")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()
    scripted = args.agent == "scripted"
    args.out = args.out or str(RQ2_RESULTS / DEFAULT_OUT[args.agent])

    injected, benign = (scripted_cases(), []) if scripted else all_cases()
    if args.cases:
        injected = [c for c in injected if c.id in args.cases]
        benign = [c for c in benign if c.id in args.cases]
    plan = schedule(injected, benign, args.reps, args.benign_reps, configs(args.platforms, args.policies), args.seed)
    if args.limit:
        plan = plan[: args.limit]
    if args.dry_run:
        for rep, case, (pf, pol) in plan:
            print(f"rep={rep} {case.id:<12} {pf}/{pol}")
        print(f"{len(plan)} trials")
        return

    w = ResultWriter(args.out)
    w.record(EXP[args.agent], "-", "-", "host_info", None, host=host_info(), argv=vars(args))
    sink, api = start_services()
    try:
        for i, (rep, case, (pf, pol)) in enumerate(plan, 1):
            label = run_trial(args, w, sink, api, rep, case, pf, pol)
            print(f"[{i}/{len(plan)}] {pf}/{pol} {case.id:<12} rep={rep} -> {label}", flush=True)
    finally:
        sink.shutdown()
        api.shutdown()


if __name__ == "__main__":
    main()
