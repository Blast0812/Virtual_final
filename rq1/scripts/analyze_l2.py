"""Analyze L2 (agent end-to-end) results: per task x runtime time split, correctness, tool-call profiles,
VM/Container ratios with bootstrap CIs, Mann-Whitney U, Plus usage, and three static figures.
Usage: python -B scripts/analyze_l2.py results/agent-l2-formal
"""
import json
import pathlib
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from scipy.stats import mannwhitneyu  # noqa: E402

from analyze_l1 import COLORS, GRID, TEXT, TEXT2, boot_ci, paired_bars, ratio_ci, style  # noqa: E402

TASKS = ['A01_primes', 'A03_binary_trees', 'A06_file_io', 'B01_groupby_sum', 'B05_join', 'B06_missing_trend',
         'C03_prime_fib', 'C04_separate_paren_groups', 'C05_fib4']


def load(folder):
    runs = [json.loads(line) for line in open(folder / 'summary.jsonl', encoding='utf-8')]
    calls = []
    for r in runs:
        f = folder / r['run_id'] / 'mcp_calls.jsonl'
        for line in open(f, encoding='utf-8') if f.exists() else []:
            c = json.loads(line)
            g, h = c.get('guest_profile') or {}, c.get('host_profile') or {}
            guest_cpu = g.get('cgroup_cpu_usage_s')
            calls.append({'run_id': r['run_id'], 'task_id': r['task_id'], 'group': r['group'], 'runtime': r['runtime'],
                          'tool': c['tool'], 'ok': c.get('ok'), 'client_rtt_s': c.get('client_rtt_s'),
                          'guest_exec_s': c.get('guest_execution_seconds'),
                          'per_call_overhead_s': (c['client_rtt_s'] - c['guest_execution_seconds'])
                          if c.get('client_rtt_s') is not None and c.get('guest_execution_seconds') is not None else None,
                          'guest_cpu_s': guest_cpu, 'guest_mem_peak_mib': (g.get('cgroup_memory_peak_bytes') or 0) / 2**20,
                          'host_cpu_s': h.get('host_cpu_s'),
                          'host_cpu_over_guest_cpu': h['host_cpu_s'] / guest_cpu
                          if h.get('host_cpu_s') is not None and guest_cpu and guest_cpu > 0.05 else None,
                          'termination_reason': c.get('termination_reason')})
    df = pd.DataFrame(runs)
    u = pd.json_normalize(df['usage'].apply(lambda x: x or {}))
    df = pd.concat([df.drop(columns=['usage']), u.add_prefix('tok_')], axis=1)
    df['sandbox_share_pct'] = df.tool_rtt_sum_s / df.agent_total_s * 100
    return df, pd.DataFrame(calls)


def usage_delta(folder):
    u = [json.loads(line) for line in open(folder / 'usage.jsonl', encoding='utf-8')]
    reset = lambda a, b: abs(b['five_hour_resets_at'] - a['five_hour_resets_at']) > 60  # timestamps jitter by 1-2 s
    five = sum(b['five_hour_used_pct'] if reset(a, b) else max(b['five_hour_used_pct'] - a['five_hour_used_pct'], 0)
               for a, b in zip(u, u[1:]))
    return {'reads': len(u), 'weekly_start': u[0]['weekly_used_pct'], 'weekly_end': u[-1]['weekly_used_pct'],
            'five_hour_points_used': five, 'five_hour_resets': sum(reset(a, b) for a, b in zip(u, u[1:])),
            'minutes': round((u[-1]['read_at'] - u[0]['read_at']) / 60, 1)}


def dots(table, path, title, xlabel, note, value_fmt='{:.2f}'):
    fig, ax = plt.subplots(figsize=(7.8, 5.2), dpi=150)
    style(ax)
    series = {rt: (COLORS[rt], 1, [tuple(table.loc[(t, rt)]) if (t, rt) in table.index else None for t in TASKS])
              for rt in ('container', 'vm')}
    paired_bars(ax, TASKS, series, xlabel, title, value_fmt)
    fig.text(0.01, 0.01, note, color=TEXT2, fontsize=8)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(path)
    plt.close(fig)


def med_ci(df, key, metric):
    out = {}
    for k, g in df.groupby(key):
        x = g[metric].dropna().to_numpy()
        if len(x):
            lo, hi = boot_ci(x)
            out[k] = (np.median(x), lo, hi)
    return pd.DataFrame(out, index=['median', 'lo', 'hi']).T


def main():
    folder = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else 'results/agent-l2-formal')
    out = folder / 'analysis'
    out.mkdir(exist_ok=True)
    df, calls = load(folder)
    valid = df[df.valid_run == True]  # noqa: E712

    agg = valid.groupby(['task_id', 'runtime']).agg(
        n=('run_id', 'size'), correct=('correct', 'sum'), format_miss=('format_miss', 'sum'),
        total_med=('agent_total_s', 'median'), total_p90=('agent_total_s', lambda x: np.percentile(x, 90)),
        tool_med=('tool_rtt_sum_s', 'median'), non_tool_med=('non_tool_s', 'median'),
        share_med_pct=('sandbox_share_pct', 'median'), calls_med=('tool_calls', 'median'),
        calls_min=('tool_calls', 'min'), calls_max=('tool_calls', 'max'),
        in_tok_med=('tok_input_tokens', 'median'), out_tok_med=('tok_output_tokens', 'median')).reindex(TASKS, level=0)
    agg.round(3).to_csv(out / 'per_task_runtime.csv')

    ratios = []
    for t in TASKS:
        for metric in ('agent_total_s', 'tool_rtt_sum_s', 'non_tool_s'):
            a = valid[(valid.task_id == t) & (valid.runtime == 'container')][metric].to_numpy()
            b = valid[(valid.task_id == t) & (valid.runtime == 'vm')][metric].to_numpy()
            if len(a) and len(b):
                lo, hi = ratio_ci(a, b)
                ratios.append({'task_id': t, 'metric': metric, 'vm_over_container': np.median(b) / np.median(a),
                               'ci_low': lo, 'ci_high': hi, 'mannwhitney_p': mannwhitneyu(a, b).pvalue})
    ratios = pd.DataFrame(ratios)
    ratios.round(4).to_csv(out / 'ratios.csv', index=False)

    calls_valid = calls[calls.run_id.isin(valid.run_id)]
    call_summary = calls_valid.groupby(['group', 'runtime']).agg(
        n_calls=('run_id', 'size'), rtt_med=('client_rtt_s', 'median'), guest_exec_med=('guest_exec_s', 'median'),
        overhead_med=('per_call_overhead_s', 'median'), host_over_guest_cpu_med=('host_cpu_over_guest_cpu', 'median'),
        guest_mem_peak_mib_med=('guest_mem_peak_mib', 'median'),
        timeouts=('termination_reason', lambda x: int((x == 'timeout').sum())))
    call_summary.round(4).to_csv(out / 'tool_calls_by_group.csv')
    overall_overhead = {rt: med_ci(calls_valid[calls_valid.runtime == rt], 'runtime', 'per_call_overhead_s').iloc[0].tolist()
                        for rt in ('container', 'vm')}

    dots(med_ci(valid, ['task_id', 'runtime'], 'agent_total_s'), out / 'fig1_agent_total_time.png',
         'Agent end-to-end time per task (Codex + sandbox)', 'seconds',
         'bar = median, black line = bootstrap 95% CI, n = 10 runs per bar', '{:.1f}')
    dots(med_ci(valid, ['task_id', 'runtime'], 'sandbox_share_pct'), out / 'fig2_sandbox_share.png',
         'Share of end-to-end time spent in sandbox tool calls', '% of agent time',
         'bar = median, black line = 95% CI; share = sum of tool round trips / agent total; the rest is the LLM and Codex',
         '{:.1f}%')
    stack = valid.groupby(['task_id', 'runtime'])[['tool_rtt_sum_s', 'non_tool_s']].median().reindex(TASKS, level=0)
    fig, ax = plt.subplots(figsize=(7.8, 4.8), dpi=150)
    style(ax)
    labels = []
    for i, ((t, rt), r) in enumerate(stack.iterrows()):
        ax.barh(i, r.non_tool_s, color='#c9c9c9', height=0.7, edgecolor='white', linewidth=2)
        ax.barh(i, r.tool_rtt_sum_s, left=r.non_tool_s, color=COLORS[rt], height=0.7, edgecolor='white', linewidth=2)
        labels.append(f'{t} · {rt[:2].upper() if rt == "vm" else "C"}')
    ax.set_yticks(range(len(labels)), labels, color=TEXT, fontsize=8)
    ax.invert_yaxis()
    ax.set_xlabel('median seconds', color=TEXT2, fontsize=9)
    ax.set_title('Where the agent time goes: LLM/Codex (gray) vs sandbox tools (color)', loc='left', color=TEXT, fontsize=11)
    handles = [plt.Rectangle((0, 0), 1, 1, color='#c9c9c9', label='LLM + Codex (non-tool)'),
               plt.Rectangle((0, 0), 1, 1, color=COLORS['container'], label='sandbox tools, container'),
               plt.Rectangle((0, 0), 1, 1, color=COLORS['vm'], label='sandbox tools, vm')]
    ax.legend(handles=handles, frameon=False, loc='lower right', fontsize=8, labelcolor=TEXT)
    fig.text(0.01, 0.01, 'medians of each part; C = container, VM = vm; n = 10 runs per bar', color=TEXT2, fontsize=8)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(out / 'fig3_time_breakdown.png')
    plt.close(fig)

    usage = usage_delta(folder)
    report = {'runs': len(df), 'valid_runs': int(len(valid)), 'invalid_runs': df[df.valid_run != True].run_id.tolist(),  # noqa: E712
              'correct_of_valid': int(valid.correct.sum()), 'format_miss': int(valid.format_miss.sum()),
              'llm_service_errors': int(df.llm_service_errors.sum()), 'tool_calls': int(len(calls_valid)),
              'per_call_overhead_median_ci': overall_overhead,
              'sandbox_share_pct_median': valid.groupby('runtime').sandbox_share_pct.median().round(2).to_dict(),
              'agent_total_median': valid.groupby('runtime').agent_total_s.median().round(2).to_dict(),
              'usage': usage}
    json.dump(report, open(out / 'overview.json', 'w', encoding='utf-8'), indent=1, default=float)
    pd.set_option('display.width', 220)
    print(json.dumps(report, indent=1, default=float))
    print(agg.round(2).to_string())
    print(ratios.round(3).to_string(index=False))
    print(call_summary.round(3).to_string())


if __name__ == '__main__':
    main()
