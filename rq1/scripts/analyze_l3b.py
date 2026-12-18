"""Analyze L3b (agent-managed lifecycle): per task x runtime time split (LLM / lifecycle / work tools),
comparison with L2 on the same tasks, Plus usage, two static figures.
Usage: python -B scripts/analyze_l3b.py results/agent-l3b-formal results/agent-l2-formal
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

from analyze_l1 import COLORS, TEXT, TEXT2, boot_ci, ratio_ci, style  # noqa: E402
from analyze_l2 import usage_delta  # noqa: E402

GRAY = '#c9c9c9'


def load(folder):
    rows = []
    for line in open(folder / 'summary.jsonl', encoding='utf-8'):
        r = json.loads(line)
        lc = r.get('lifecycle') or {}
        rows.append({**{k: r[k] for k in ('run_id', 'task_id', 'runtime', 'valid_run', 'correct', 'agent_total_s',
                                          'tool_calls', 'tool_rtt_sum_s', 'format_miss')},
                     **{f'lc_{k}': v for k, v in lc.items() if not isinstance(v, dict)},
                     'leftovers': len(lc.get('leftover_sandboxes') or {}),
                     'in_tok': (r.get('usage') or {}).get('input_tokens'),
                     'out_tok': (r.get('usage') or {}).get('output_tokens')})
    df = pd.DataFrame(rows)
    df['lifecycle_s'] = df.lc_create_s + df.lc_start_s + df.lc_stop_s + df.lc_delete_s
    df['llm_codex_s'] = df.agent_total_s - df.tool_rtt_sum_s
    df['lifecycle_share_pct'] = df.lifecycle_s / df.agent_total_s * 100
    return df


def main():
    folder = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else 'results/agent-l3b-formal')
    l2_folder = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else 'results/agent-l2-formal')
    out = folder / 'analysis'
    out.mkdir(exist_ok=True)
    df = load(folder)
    valid = df[df.valid_run == True]  # noqa: E712
    tasks = sorted(df.task_id.unique())
    l2 = pd.DataFrame([json.loads(l) for l in open(l2_folder / 'summary.jsonl', encoding='utf-8')])
    l2 = l2[(l2.valid_run == True) & l2.task_id.isin(tasks)]  # noqa: E712

    agg = valid.groupby(['task_id', 'runtime']).agg(
        n=('run_id', 'size'), correct=('correct', 'sum'), total=('agent_total_s', 'median'),
        create=('lc_create_s', 'median'), start=('lc_start_s', 'median'), stop=('lc_stop_s', 'median'),
        delete=('lc_delete_s', 'median'), lifecycle=('lifecycle_s', 'median'), work_tools=('lc_work_tool_s', 'median'),
        harness=('lc_harness_s', 'median'), llm_codex=('llm_codex_s', 'median'),
        lifecycle_share_pct=('lifecycle_share_pct', 'median'), tool_calls=('tool_calls', 'median'),
        refused=('lc_refused_calls', 'sum'))
    agg['l2_total'] = l2.groupby(['task_id', 'runtime']).agent_total_s.median()
    agg['added_vs_l2'] = agg.total - agg.l2_total
    agg.round(3).to_csv(out / 'per_task_runtime.csv')

    ratios = []
    for t in tasks + ['ALL']:
        sel = valid if t == 'ALL' else valid[valid.task_id == t]
        for m in ('agent_total_s', 'lifecycle_s', 'llm_codex_s'):
            a = sel[sel.runtime == 'container'][m].to_numpy()
            b = sel[sel.runtime == 'vm'][m].to_numpy()
            if len(a) and len(b):
                lo, hi = ratio_ci(a, b)
                ratios.append({'task_id': t, 'metric': m, 'container_median': np.median(a), 'vm_median': np.median(b),
                               'vm_minus_container_s': np.median(b) - np.median(a),
                               'vm_over_container': np.median(b) / np.median(a), 'ci_low': lo, 'ci_high': hi,
                               'mannwhitney_p': mannwhitneyu(a, b).pvalue})
    ratios = pd.DataFrame(ratios)
    ratios.round(4).to_csv(out / 'ratios.csv', index=False)

    # fig1: where the time goes (median parts), per task x runtime
    fig, ax = plt.subplots(figsize=(7.8, 4.3), dpi=150)
    style(ax)
    labels = []
    for i, ((t, rt), r) in enumerate(agg.iterrows()):
        ax.barh(i, r.llm_codex, color=GRAY, height=0.7, edgecolor='white', linewidth=2)
        ax.barh(i, r.lifecycle, left=r.llm_codex, color=COLORS[rt], height=0.7, edgecolor='white', linewidth=2)
        ax.barh(i, r.work_tools + r.harness, left=r.llm_codex + r.lifecycle, color='#191919', height=0.7,
                edgecolor='white', linewidth=2)
        ax.annotate(f'{r.lifecycle:.1f}s lifecycle', (r.llm_codex + r.lifecycle + r.work_tools + r.harness, i),
                    xytext=(6, 0), textcoords='offset points', va='center', color=TEXT2, fontsize=8)
        labels.append(f"{t} · {'C' if rt == 'container' else 'VM'}")
    ax.set_yticks(range(len(labels)), labels, color=TEXT, fontsize=8)
    ax.invert_yaxis()
    ax.set_xlabel('median seconds', color=TEXT2, fontsize=9)
    ax.set_title('Agent-managed sandbox: where the time goes', loc='left', color=TEXT, fontsize=11)
    handles = [plt.Rectangle((0, 0), 1, 1, color=GRAY, label='LLM + Codex'),
               plt.Rectangle((0, 0), 1, 1, color=COLORS['container'], label='lifecycle, container'),
               plt.Rectangle((0, 0), 1, 1, color=COLORS['vm'], label='lifecycle, vm'),
               plt.Rectangle((0, 0), 1, 1, color='#191919', label='code execution')]
    ax.legend(handles=handles, frameon=False, loc='upper center', bbox_to_anchor=(0.45, -0.16), ncol=4, fontsize=8, labelcolor=TEXT)
    ax.set_xlim(0, ax.get_xlim()[1] * 1.12)
    fig.text(0.01, 0.01, 'lifecycle = create + start-to-ready + stop + delete; n = 5 runs per bar',
             color=TEXT2, fontsize=8)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.subplots_adjust(bottom=0.26)
    fig.savefig(out / 'fig1_time_breakdown.png')
    plt.close(fig)

    # fig2: end-to-end time, L2 (sandbox already running) vs L3b (agent creates its own)
    fig, ax = plt.subplots(figsize=(7.8, 4.2), dpi=150)
    style(ax)
    rows = [(t, rt) for t in tasks for rt in ('container', 'vm')]
    for i, (t, rt) in enumerate(rows):
        for dy, src, alpha, name in ((-0.2, l2, 0.35, 'L2: sandbox already running (n = 10)'),
                                     (0.2, valid, 1, 'L3b: agent creates its own (n = 5)')):
            x = src[(src.task_id == t) & (src.runtime == rt)].agent_total_s.to_numpy()
            if not len(x):
                continue
            lo, hi = boot_ci(x)
            m = np.median(x)
            ax.barh(i + dy, m, height=0.4, color=COLORS[rt], alpha=alpha, edgecolor='white', linewidth=2)
            ax.plot([lo, hi], [i + dy] * 2, color=TEXT, linewidth=1)
            ax.annotate(f'{m:.1f}', (max(m, hi), i + dy), xytext=(4, 0), textcoords='offset points', va='center',
                        color=TEXT2, fontsize=7)
    ax.set_yticks(range(len(rows)), [f"{t} · {'C' if rt == 'container' else 'VM'}" for t, rt in rows], color=TEXT, fontsize=8)
    ax.invert_yaxis()
    ax.set_xlim(0, None)
    ax.set_xlabel('agent end-to-end seconds', color=TEXT2, fontsize=9)
    ax.set_title('Sandbox already running (L2) vs agent creates its own (L3b)', loc='left', color=TEXT, fontsize=11)
    handles = [plt.Rectangle((0, 0), 1, 1, color=TEXT2, alpha=0.35, label='L2: sandbox already running (n = 10)'),
               plt.Rectangle((0, 0), 1, 1, color=TEXT2, label='L3b: agent creates its own (n = 5)')]
    ax.legend(handles=handles, frameon=False, loc='upper right', fontsize=8, labelcolor=TEXT)
    fig.text(0.01, 0.01, 'bar = median, black line = bootstrap 95% CI; pale = L2, solid = L3b; blue = container, orange = vm',
             color=TEXT2, fontsize=8)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(out / 'fig2_l2_vs_l3b.png')
    plt.close(fig)

    overview = {'runs': len(df), 'valid': int(len(valid)), 'correct_of_valid': int(valid.correct.sum()),
                'invalid_runs': df[df.valid_run != True].run_id.tolist(),  # noqa: E712
                'refused_calls': int(df.lc_refused_calls.sum()), 'leftovers': int(df.leftovers.sum()),
                'extra_sandboxes': int((df.lc_sandboxes_created > 1).sum()),
                'usage': usage_delta(folder)}
    (out / 'overview.json').write_text(json.dumps(overview, indent=1, default=float), encoding='utf-8')
    pd.set_option('display.width', 250)
    print(json.dumps(overview, indent=1, default=float))
    print(agg.round(2).to_string())
    print(ratios.round(3).to_string(index=False))


if __name__ == '__main__':
    main()
