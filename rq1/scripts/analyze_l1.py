"""Analyze L1 results: medians, bootstrap 95% CIs, VM/Container ratios, Mann-Whitney U, per-round
consistency, Host-sampler memory, and three static figures.
Usage: python -B scripts/analyze_l1.py results/l1-formal
"""
import glob
import json
import pathlib
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from scipy.stats import mannwhitneyu  # noqa: E402

COLORS = {'container': '#257de0', 'vm': '#f47230'}  # validated default categorical slots 1-2
TEXT, TEXT2, GRID = '#191919', '#666666', '#e5e5e5'
ORDER = ['noop', 'primes', 'file_io', 'sqlite', 'compression', 'json', 'nbody', 'csv_analysis', 'binary_trees']
RNG = np.random.default_rng(2026)
METRICS = {'compute_s': 'compute time (s)', 'client_rtt_s': 'round-trip time (s)',
           'per_call_overhead_s': 'per-call overhead (s)', 'host_cpu_over_guest_cpu': 'Host CPU / Guest CPU'}


def boot_ci(x, stat=np.median, n=2000):
    x = np.asarray(x, float)
    s = [stat(RNG.choice(x, len(x))) for _ in range(n)]
    return np.percentile(s, [2.5, 97.5])


def ratio_ci(a, b, n=2000):
    a, b = np.asarray(a, float), np.asarray(b, float)
    s = [np.median(RNG.choice(b, len(b))) / np.median(RNG.choice(a, len(a))) for _ in range(n)]
    return np.percentile(s, [2.5, 97.5])


def style(ax):
    for side in ('top', 'right'):
        ax.spines[side].set_visible(False)
    for side in ('left', 'bottom'):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=TEXT2, labelsize=9)
    ax.grid(axis='x', color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def paired_bars(ax, labels, series, xlabel, title, value_fmt='{:.2f}'):
    """Grouped horizontal bars: series = {name: (color, alpha, [(median, lo, hi) or None per label])}."""
    k = len(series)
    h = 0.8 / k
    for j, (name, (color, alpha, pts)) in enumerate(series.items()):
        dy = (j - (k - 1) / 2) * h
        for i, p in enumerate(pts):
            if p is None or np.isnan(p[0]):
                continue
            m, lo, hi = p
            ax.barh(i + dy, m, height=h, color=color, alpha=alpha, edgecolor='white', linewidth=2,
                    label=name if i == next(n for n, q in enumerate(pts) if q is not None) else None)
            ax.plot([lo, hi], [i + dy] * 2, color=TEXT, linewidth=1)
            ax.annotate(value_fmt.format(m), (max(m, hi), i + dy), xytext=(4, 0), textcoords='offset points',
                        va='center', color=TEXT2, fontsize=7)
    ax.set_yticks(range(len(labels)), labels, color=TEXT)
    ax.invert_yaxis()
    ax.set_xlim(0, None)
    ax.set_xlabel(xlabel, color=TEXT2, fontsize=9)
    ax.set_title(title, loc='left', color=TEXT, fontsize=11)
    ax.legend(frameon=False, loc='lower right', fontsize=9, labelcolor=TEXT)


def dot_plot(summary, metric, path, title, xlabel, skip=()):
    fig, ax = plt.subplots(figsize=(7.5, 4.6), dpi=150)
    style(ax)
    names = [w for w in ORDER if w in summary.workload.unique() and w not in skip]
    series = {}
    for rt in ('container', 'vm'):
        pts = []
        for w in names:
            r = summary[(summary.workload == w) & (summary.runtime == rt) & (summary.metric == metric)]
            pts.append(None if r.empty else (r.median_.iloc[0], r.ci_low.iloc[0], r.ci_high.iloc[0]))
        series[rt] = (COLORS[rt], 1, pts)
    paired_bars(ax, names, series, xlabel, title)
    fig.text(0.01, 0.01, 'bar = median, black line = bootstrap 95% CI, n = 90 per bar', color=TEXT2, fontsize=8)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(path)
    plt.close(fig)


def ratio_plot(ratio, metric, path, title, xlabel):
    r = ratio[ratio.metric == metric].set_index('workload')
    names = [w for w in ORDER if w in r.index and w != 'noop']
    fig, ax = plt.subplots(figsize=(7.5, 4.2), dpi=150)
    style(ax)
    ax.axvline(1.0, color=TEXT2, linewidth=1)
    for i, w in enumerate(names):
        lo, m, hi = r.loc[w, 'ratio_ci_low'], r.loc[w, 'vm_over_container'], r.loc[w, 'ratio_ci_high']
        ax.barh(i, m - 1, left=1, height=0.6, color=COLORS['vm'] if m > 1 else COLORS['container'],
                edgecolor='white', linewidth=2)
        ax.plot([lo, hi], [i, i], color=TEXT, linewidth=1)
        ax.annotate(f'{m:.3f}', (hi if m > 1 else lo, i), xytext=(5 if m > 1 else -5, 0), textcoords='offset points',
                    va='center', ha='left' if m > 1 else 'right', color=TEXT2, fontsize=8)
    ax.set_yticks(range(len(names)), names, color=TEXT)
    ax.invert_yaxis()
    ax.set_xlim(min(r.loc[names, 'ratio_ci_low'].min(), 1) - 0.03, max(r.loc[names, 'ratio_ci_high'].max(), 1) + 0.04)
    ax.set_xlabel(xlabel, color=TEXT2, fontsize=9)
    ax.set_title(title, loc='left', color=TEXT, fontsize=11)
    fig.text(0.01, 0.01, 'bar = ratio of medians measured from 1.0 (left of 1 = VM faster), black line = bootstrap 95% CI, '
             'n = 90 per runtime', color=TEXT2, fontsize=8)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(path)
    plt.close(fig)


def memory_figure(samples_files, path):
    rows = []
    for f in samples_files:
        for line in open(f, encoding='utf-8'):
            d = json.loads(line)
            for rt in ('container', 'vm'):
                if d.get(rt):
                    rows.append({'file': f, 't': d['t_wall'], 'runtime': rt, 'mib': d[rt]['memory_bytes'] / 2**20})
    df = pd.DataFrame(rows)
    fig, ax = plt.subplots(figsize=(7.5, 3.6), dpi=150)
    style(ax)
    ax.grid(axis='y', color=GRID, linewidth=0.8)
    ax.grid(axis='x', visible=False)
    first = df.file.iloc[0]
    for rt in ('container', 'vm'):
        d = df[(df.file == first) & (df.runtime == rt)]
        ax.plot((d.t - d.t.min()) / 60, d.mib, color=COLORS[rt], linewidth=2)
        ax.annotate(f'{rt}  {d.mib.median():.0f} MiB', ((d.t.max() - d.t.min()) / 60, d.mib.iloc[-1]),
                    xytext=(6, 0), textcoords='offset points', va='center', color=TEXT, fontsize=9)
    ax.set_ylim(0, None)
    ax.set_xlabel('minutes into round 1', color=TEXT2, fontsize=9)
    ax.set_ylabel('Host-side memory (MiB)', color=TEXT2, fontsize=9)
    ax.set_title('Host memory held by each sandbox during the L1 run (0.5 s samples)', loc='left', color=TEXT, fontsize=11)
    fig.text(0.01, 0.01, 'container = cgroup memory.current; vm = QEMU process RSS (different definitions)', color=TEXT2, fontsize=8)
    fig.tight_layout(rect=(0, 0.03, 0.9, 1))
    fig.savefig(path)
    plt.close(fig)
    return df.groupby('runtime').mib.describe()[['count', '50%', 'min', 'max']]


def main():
    folder = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else 'results/l1-formal')
    files = sorted(glob.glob(str(folder / 'rq1-l1-*.csv')))
    df = pd.concat([pd.read_csv(f) for f in files])
    df = df[df.warmup == False]  # noqa: E712
    invalid = df[df.valid != True]  # noqa: E712
    df = df[df.valid == True]  # noqa: E712
    rows, ratios = [], []
    for w in ORDER:
        for metric in METRICS:
            per = {}
            for rt in ('container', 'vm'):
                x = df[(df.workload == w) & (df.runtime == rt)][metric].dropna().to_numpy()
                per[rt] = x
                if len(x) == 0:
                    rows.append({'workload': w, 'runtime': rt, 'metric': metric, 'n': 0,
                                 'median_': np.nan, 'ci_low': np.nan, 'ci_high': np.nan})
                    continue
                lo, hi = boot_ci(x)
                q1, q3 = np.percentile(x, [25, 75])
                rows.append({'workload': w, 'runtime': rt, 'metric': metric, 'n': len(x), 'median_': np.median(x),
                             'ci_low': lo, 'ci_high': hi, 'iqr_low': q1, 'iqr_high': q3,
                             'p95': np.percentile(x, 95), 'cv_pct': x.std() / x.mean() * 100 if x.mean() else np.nan})
            if len(per['container']) and len(per['vm']):
                lo, hi = ratio_ci(per['container'], per['vm'])
                ratios.append({'workload': w, 'metric': metric,
                               'vm_over_container': np.median(per['vm']) / np.median(per['container']),
                               'ratio_ci_low': lo, 'ratio_ci_high': hi,
                               'mannwhitney_p': mannwhitneyu(per['container'], per['vm']).pvalue})
    summary, ratio = pd.DataFrame(rows), pd.DataFrame(ratios)
    rounds = (df.groupby(['round', 'workload', 'runtime']).per_call_overhead_s.median()
              .unstack('round').round(4))
    out = folder / 'analysis'
    out.mkdir(exist_ok=True)
    summary.to_csv(out / 'summary.csv', index=False)
    ratio.to_csv(out / 'ratios.csv', index=False)
    rounds.to_csv(out / 'per_round_overhead_median.csv')
    dot_plot(summary, 'per_call_overhead_s', out / 'fig1_per_call_overhead.png',
             'Per-call overhead of execute_python (round trip minus compute)', 'seconds')
    dot_plot(summary, 'host_cpu_over_guest_cpu', out / 'fig2_host_cpu_over_guest_cpu.png',
             'Host CPU spent per unit of Guest CPU', 'Host CPU / Guest CPU (1.0 = no extra cost)', skip=('noop',))
    ratio_plot(ratio, 'compute_s', out / 'fig3_compute_ratio.png',
               'Compute time inside the sandbox: VM relative to Container', 'VM / Container (median ratio; < 1 = VM faster)')
    mem = memory_figure(sorted(glob.glob(str(folder / 'host-samples-*.jsonl'))), out / 'fig4_host_memory.png')
    print('files:', len(files), '| measured rows:', len(df), '| invalid rows:', len(invalid))
    print('rounds:', sorted(df['round'].unique()))
    pd.set_option('display.width', 200)
    print(ratio.round(4).to_string(index=False))
    print(mem.round(1))
    print('per-round per-call overhead medians:\n', rounds)


if __name__ == '__main__':
    main()
