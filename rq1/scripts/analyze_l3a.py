"""Analyze L3a lifecycle results: per runtime x parallel medians + bootstrap CIs, VM/Container ratios,
Mann-Whitney U, golden vs base-image variant, and four static figures.
Usage: python -B scripts/analyze_l3a.py results/l3/l3a
"""
import glob
import pathlib
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from scipy.stats import mannwhitneyu  # noqa: E402

from analyze_l1 import COLORS, GRID, TEXT, TEXT2, boot_ci, paired_bars, ratio_ci, style  # noqa: E402

METRICS = ['create_s', 'start_to_ready_s', 'create_to_ready_s', 'stop_s', 'delete_s', 'lifecycle_total_s',
           'first_exec_s', 'boot_host_cpu_s', 'host_mem_settled_mib', 'group_all_ready_s',
           'memavail_drop_per_instance_mib', 'host_cpu_busy_per_instance_s']
PHASES = [('create_s', 'create'), ('start_to_ready_s', 'start → ready'), ('stop_s', 'stop'), ('delete_s', 'delete')]


def summarize(df):
    rows, ratios = [], []
    for n in sorted(df.parallel.unique()):
        for m in METRICS:
            per = {}
            for rt in ('container', 'vm'):
                x = df[(df.parallel == n) & (df.runtime == rt)][m].dropna().to_numpy(float)
                per[rt] = x
                if len(x):
                    lo, hi = boot_ci(x)
                    rows.append({'parallel': n, 'runtime': rt, 'metric': m, 'n': len(x), 'median': np.median(x),
                                 'ci_low': lo, 'ci_high': hi, 'p95': np.percentile(x, 95), 'max': x.max()})
            if len(per['container']) and len(per['vm']):
                lo, hi = ratio_ci(per['container'], per['vm'])
                ratios.append({'parallel': n, 'metric': m,
                               'vm_over_container': np.median(per['vm']) / np.median(per['container']),
                               'ci_low': lo, 'ci_high': hi, 'mannwhitney_p': mannwhitneyu(per['container'], per['vm']).pvalue})
    return pd.DataFrame(rows), pd.DataFrame(ratios)


def get(s, n, rt, m):
    r = s[(s.parallel == n) & (s.runtime == rt) & (s.metric == m)]
    return r.iloc[0] if len(r) else None


def fig_vs_parallel(s, metric, path, title, ylabel, note):
    fig, ax = plt.subplots(figsize=(7.2, 4.2), dpi=150)
    style(ax)
    ax.grid(axis='x', visible=False)
    ax.grid(axis='y', color=GRID, linewidth=0.8)
    levels = sorted(s.parallel.unique())
    for rt in ('container', 'vm'):
        pts = [get(s, n, rt, metric) for n in levels]
        xs = [n for n, p in zip(levels, pts) if p is not None]
        ys = [p['median'] for p in pts if p is not None]
        ax.plot(xs, ys, color=COLORS[rt], linewidth=2, marker='o', markersize=7, markeredgecolor='white', markeredgewidth=1.5)
        for n, p in zip(levels, pts):
            if p is not None:
                ax.plot([n, n], [p['ci_low'], p['ci_high']], color=COLORS[rt], linewidth=2, alpha=0.6)
        ax.annotate(f'{rt}  {ys[-1]:.1f}', (xs[-1], ys[-1]), xytext=(8, 0), textcoords='offset points', va='center',
                    color=TEXT, fontsize=9)
    ax.set_xticks(levels, [f'{n} at once' for n in levels], color=TEXT)
    ax.set_xlim(levels[0] - 0.4, levels[-1] + 1.0)
    ax.set_ylim(0, None)
    ax.set_ylabel(ylabel, color=TEXT2, fontsize=9)
    ax.set_title(title, loc='left', color=TEXT, fontsize=11)
    fig.text(0.01, 0.01, note, color=TEXT2, fontsize=8)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(path)
    plt.close(fig)


def fig_phases(s, path):
    fig, ax = plt.subplots(figsize=(7.2, 3.8), dpi=150)
    style(ax)
    series = {}
    for rt in ('container', 'vm'):
        pts = []
        for m, _ in PHASES:
            p = get(s, 1, rt, m)
            pts.append(None if p is None else (p['median'], p['ci_low'], p['ci_high']))
        series[rt] = (COLORS[rt], 1, pts)
    paired_bars(ax, [label for _, label in PHASES], series, 'seconds', 'Lifecycle phases, one sandbox at a time',
                '{:.2f}s')
    fig.text(0.01, 0.01, 'bar = median, black line = bootstrap 95% CI, n = 20; ready = first successful noop through the Gateway path',
             color=TEXT2, fontsize=8)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(path)
    plt.close(fig)


def main():
    folder = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else 'results/l3/l3a')
    out = folder / 'analysis'
    out.mkdir(exist_ok=True)
    df = pd.concat([pd.read_csv(f) for f in glob.glob(str(folder / 'l3a-*.csv'))])
    df['error'] = df['error'].fillna('')
    errors = df[df.error != '']
    df['memavail_drop_per_instance_mib'] = df.group_memavail_drop_mib / df.parallel
    df['host_cpu_busy_per_instance_s'] = df.group_host_cpu_busy_s / df.parallel
    golden = df[(df.variant == 'golden') & (df.warmup == False) & (df.error == '')]  # noqa: E712
    base = df[(df.variant == 'base') & (df.error == '')]
    s, r = summarize(golden)
    s.round(4).to_csv(out / 'summary.csv', index=False)
    r.round(4).to_csv(out / 'ratios.csv', index=False)
    if len(base):
        b = base.groupby('runtime')[['create_s', 'prepare_s', 'start_to_ready_s', 'create_to_ready_s']].median()
        b.round(3).to_csv(out / 'base_variant.csv')
    fig_phases(s, out / 'fig1_phases.png')
    fig_vs_parallel(s, 'group_all_ready_s', out / 'fig2_all_ready_vs_parallel.png',
                    'Time until every sandbox in the batch is ready', 'seconds from first create',
                    'median of 20 rounds; vertical line = bootstrap 95% CI; ready = first successful noop')
    fig_vs_parallel(s, 'boot_host_cpu_s', out / 'fig3_boot_cpu.png',
                    'Host CPU spent booting one sandbox (start → ready)', 'CPU seconds per sandbox',
                    'container = its cgroup cpu usage; vm = QEMU process utime + stime')
    fig_vs_parallel(s, 'host_mem_settled_mib', out / 'fig4_host_memory.png',
                    'Host memory held by one idle, ready sandbox', 'MiB per sandbox',
                    f'sampled 10 s after ready; container = cgroup memory.current, vm = QEMU RSS (different definitions)')
    pd.set_option('display.width', 220)
    print('rows:', len(df), '| golden measured:', len(golden), '| base:', len(base), '| errors:', len(errors))
    if len(errors):
        print(errors[['round', 'runtime', 'parallel', 'error']].to_string())
    print(s.pivot_table(index=['metric', 'parallel'], columns='runtime', values='median').round(3).to_string())
    print(r[['parallel', 'metric', 'vm_over_container', 'ci_low', 'ci_high', 'mannwhitney_p']].round(4).to_string(index=False))
    if len(base):
        print('base-image variant (median):\n', b.round(3))
    print('stop forced:', int(df.stop_forced.fillna(False).astype(bool).sum()))


if __name__ == '__main__':
    main()
