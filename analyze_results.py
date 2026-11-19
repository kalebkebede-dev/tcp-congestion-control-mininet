#!/usr/bin/env python3
"""
Analyze the Reno / CUBIC / BBR results saved by run_experiments.py.

Reads results/manifest.csv and the iperf3 JSON file for every flow, then writes:

  analysis/flows.csv              one row per flow: throughput, retransmits, RTT
  analysis/single_summary.csv     mean/std over the repeated runs, per algorithm + condition
  analysis/competing_summary.csv  mean/std for each flow of each competing pair
  analysis/fairness_runs.csv      Jain's fairness index for every competing run
  analysis/fairness_summary.csv   mean/std of Jain's index per pair + condition
  analysis/plots/*.png            graphs

Fields used from each iperf3 JSON file:
  throughput   end.sum_received.bits_per_second    (what the receiver got)
  retransmits  end.sum_sent.retransmits            (count for the whole 30 s run)
  RTT          end.streams[0].sender.mean_rtt      (microseconds)
  time series  intervals[i].streams[0] -> bytes, rtt             (every 0.5 s)

Jain's fairness index for a pair: (x1 + x2)^2 / (2 * (x1^2 + x2^2)), x = throughput.
1.0 = perfectly even split, 0.5 = one flow got everything.

Std is the sample standard deviation across the runs of one condition (5 runs).

Runs anywhere with Python 3 + pandas + matplotlib (no Mininet or root needed):

  python3 analyze_results.py
  python3 analyze_results.py --trace bbr-bbr 100 0       # time-series plot for another pair
"""

import argparse
import json
import os

import matplotlib
matplotlib.use('Agg')  # only writing PNG files, no window needed
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.abspath(__file__))

ALGOS = ['reno', 'cubic', 'bbr']
NAMES = {'reno': 'Reno', 'cubic': 'CUBIC', 'bbr': 'BBR'}
PAIRS = ['reno-reno', 'cubic-cubic', 'bbr-bbr', 'reno-cubic', 'reno-bbr', 'cubic-bbr']
METRICS = ['throughput_mbps', 'mean_rtt_ms', 'retransmits']

MSS_BYTES = 1448  # iperf3's tcp_mss_default, the same in every run

# Each algorithm keeps the same color and marker in every plot.
COLORS = {'reno': '#2a78d6', 'cubic': '#eb6834', 'bbr': '#1baf7a'}
MARKERS = {'reno': 'o', 'cubic': 's', 'bbr': '^'}
FAIRNESS_COLOR = '#6250d6'  # not an algorithm color, fairness is about the pair

SURFACE = '#fcfcfb'
INK = '#0b0b0b'
INK_2 = '#52514e'
MUTED = '#898781'
GRID = '#e1e0d9'
AXIS = '#c3c2b7'


# --------------------------------------------------------------------------
# Loading the data
# --------------------------------------------------------------------------

def read_iperf(path):
    """The summary numbers we use from one iperf3 JSON file."""
    with open(path) as f:
        end = json.load(f)['end']
    sender = end['streams'][0]['sender']
    return dict(
        cc_used=end.get('sender_tcp_congestion'),
        throughput_mbps=end['sum_received']['bits_per_second'] / 1e6,
        retransmits=end['sum_sent']['retransmits'],
        mean_rtt_ms=sender['mean_rtt'] / 1000.0,
        min_rtt_ms=sender['min_rtt'] / 1000.0,
        max_rtt_ms=sender['max_rtt'] / 1000.0,
    )


def read_intervals(path):
    """
    Data sent so far and RTT of one flow over time (iperf3 reports every 0.5 s).

    The 0.5 s samples come from the sender and count data handed to the kernel,
    which iperf3 does in bursts about once a second, so a single sample reads
    0 or 15-21 Mbps on a 10 Mbps link. The running total of data sent doesn't
    depend on when the bursts happen, and its slope is the throughput.
    """
    with open(path) as f:
        intervals = json.load(f)['intervals']
    rows = [dict(time_s=0.0, sent_mb=0.0, rtt_ms=np.nan)]
    sent = 0
    for iv in intervals:
        s = iv['streams'][0]
        sent += s['bytes']
        rows.append(dict(time_s=s['end'], sent_mb=sent / 1e6, rtt_ms=s['rtt'] / 1000.0))
    return pd.DataFrame(rows)


def load_flows(manifest_path):
    """The manifest with each flow's iperf3 metrics added as columns."""
    flows = pd.read_csv(manifest_path)
    # The single-flow rows were written as "10" and the competing rows as
    # "10.0", so make sure every setting is a number before grouping on it.
    for col in ['bw_mbps', 'delay_ms', 'base_rtt_ms', 'loss_pct', 'run', 'flow']:
        flows[col] = pd.to_numeric(flows[col])

    failed = ~flows['ok'].astype(bool)
    if failed.any():
        print('Skipping %d flows marked as failed in the manifest' % failed.sum())
        flows = flows[~failed]

    metrics = pd.DataFrame([read_iperf(os.path.join(ROOT, p)) for p in flows['json_file']],
                           index=flows.index)
    flows = flows.join(metrics)

    wrong_cc = flows[flows['cc_used'] != flows['algo']]
    if len(wrong_cc):
        print('WARNING: %d flows used a different algorithm than the manifest says:' % len(wrong_cc))
        print(wrong_cc[['json_file', 'algo', 'cc_used']].to_string(index=False))

    # Fixed order (Reno first as the baseline) for tables and plot legends.
    flows['algo'] = pd.Categorical(flows['algo'], ALGOS, ordered=True)
    flows['label'] = pd.Categorical(flows['label'], ALGOS + PAIRS, ordered=True)
    return flows


# --------------------------------------------------------------------------
# Statistics
# --------------------------------------------------------------------------

def summarize(df, keys):
    """Mean and std of each metric across the repeated runs of each group."""
    grouped = df.groupby(keys, observed=True)
    out = grouped[METRICS].agg(['mean', 'std'])
    out.columns = ['%s_%s' % col for col in out.columns]
    out['runs'] = grouped.size()
    return out.reset_index()


def fairness_per_run(compete):
    """Throughput of both flows and Jain's index for every competing run."""
    runs = compete.pivot_table(index=['label', 'base_rtt_ms', 'loss_pct', 'run'],
                               columns='flow', values='throughput_mbps', observed=True)
    runs.columns = ['flow%d_mbps' % c for c in runs.columns]
    incomplete = runs.isna().any(axis=1)
    if incomplete.any():
        print('WARNING: skipping %d competing runs that are missing a flow' % incomplete.sum())
        runs = runs[~incomplete]

    x1, x2 = runs['flow1_mbps'], runs['flow2_mbps']
    runs['total_mbps'] = x1 + x2
    runs['jain'] = (x1 + x2) ** 2 / (2 * (x1 ** 2 + x2 ** 2))
    return runs.reset_index()


def fairness_summary(runs):
    return (runs.groupby(['label', 'base_rtt_ms', 'loss_pct'], observed=True)
            .agg(jain_mean=('jain', 'mean'), jain_std=('jain', 'std'),
                 total_mbps_mean=('total_mbps', 'mean'), total_mbps_std=('total_mbps', 'std'),
                 runs=('jain', 'count'))
            .reset_index())


def mathis_mbps(rtt_ms, loss_pct, bw):
    """Mathis et al. model for Reno, MSS/RTT * 1.22/sqrt(p), capped at the link rate."""
    p = np.asarray(loss_pct, dtype=float) / 100.0
    with np.errstate(divide='ignore'):
        rate = MSS_BYTES * 8 / (np.asarray(rtt_ms) / 1000.0) * 1.22 / np.sqrt(p) / 1e6
    return np.minimum(rate, bw)


# --------------------------------------------------------------------------
# Plots
# --------------------------------------------------------------------------

def setup_style():
    plt.rcParams.update({
        'figure.facecolor': SURFACE, 'axes.facecolor': SURFACE, 'savefig.facecolor': SURFACE,
        'font.family': 'sans-serif',
        'font.sans-serif': ['Segoe UI', 'Helvetica', 'Arial', 'DejaVu Sans'],
        'font.size': 10, 'axes.titlesize': 10.5, 'figure.titlesize': 12.5,
        'text.color': INK, 'axes.titlecolor': INK, 'axes.labelcolor': INK_2,
        'xtick.color': AXIS, 'ytick.color': AXIS,
        'xtick.labelcolor': INK_2, 'ytick.labelcolor': INK_2,
        'axes.edgecolor': AXIS, 'axes.spines.top': False, 'axes.spines.right': False,
        'axes.grid': True, 'axes.grid.axis': 'y', 'axes.axisbelow': True,
        'grid.color': GRID, 'grid.linewidth': 0.8,
        'lines.linewidth': 2, 'lines.solid_capstyle': 'round', 'lines.solid_joinstyle': 'round',
        'legend.frameon': False,
    })


DASHED = (0, (4, 3))
DOTTED = (0, (1, 2))


def ref_line(ax, x, y, label, style=DASHED):
    """Thin gray reference line (link rate, model, base RTT), never data."""
    ax.plot(x, y, color=MUTED, linewidth=1.2, linestyle=style, label=label, zorder=1)


def pct(v):
    return '%g%%' % v


def pair_name(label, sep=' vs '):
    a, b = label.split('-')
    return NAMES[a] + sep + NAMES[b]


def save(fig, path):
    fig.savefig(path, dpi=180)
    plt.close(fig)
    print('  wrote', os.path.relpath(path, ROOT))


def plot_single(summary, metric, x, ylabel, title, path, bw):
    """
    One panel per value of the other variable, one line per algorithm,
    error bars = std over the runs. x is 'base_rtt_ms' or 'loss_pct'.
    """
    panel = 'loss_pct' if x == 'base_rtt_ms' else 'base_rtt_ms'
    panel_values = sorted(summary[panel].unique())
    x_values = sorted(summary[x].unique())

    fig, axes = plt.subplots(1, len(panel_values), figsize=(11, 3.9),
                             sharey=True, layout='constrained')
    # Shift each algorithm a little sideways so error bars that land on the
    # same value don't hide each other.
    dodge = 0.015 * (max(x_values) - min(x_values))
    smooth = np.linspace(min(x_values), max(x_values), 400)

    for ax, pv in zip(axes, panel_values):
        part = summary[summary[panel] == pv]
        for i, algo in enumerate(ALGOS):
            a = part[part['algo'] == algo].sort_values(x)
            ax.errorbar(a[x] + (i - 1) * dodge, a[metric + '_mean'], yerr=a[metric + '_std'],
                        color=COLORS[algo], marker=MARKERS[algo], markersize=7,
                        markeredgecolor=SURFACE, markeredgewidth=1.5,
                        capsize=3, elinewidth=1.2, label=NAMES[algo], zorder=3)

        # Reference lines that help read the numbers.
        if metric == 'throughput_mbps':
            ref_line(ax, smooth, np.full_like(smooth, bw), '%g Mbps bottleneck' % bw)
            if x == 'base_rtt_ms' and pv > 0:
                ref_line(ax, smooth, mathis_mbps(smooth, pv, bw), 'Mathis model (Reno)', DOTTED)
            elif x == 'loss_pct':
                ref_line(ax, smooth, mathis_mbps(pv, smooth, bw), 'Mathis model (Reno)', DOTTED)
        elif metric == 'mean_rtt_ms':
            base = smooth if x == 'base_rtt_ms' else np.full_like(smooth, pv)
            ref_line(ax, smooth, base, 'Base RTT (empty queue)')
            ref_line(ax, smooth, 2 * base, 'Base RTT + full buffer', DOTTED)

        ax.set_xticks(x_values)
        if x == 'loss_pct':
            ax.set_xticklabels([pct(v) for v in x_values])
            ax.set_xlabel('Random packet loss')
            ax.set_title('Base RTT %g ms' % pv)
        else:
            ax.set_xlabel('Base RTT (ms)')
            ax.set_title('Loss %s' % pct(pv))

    axes[0].set_ylabel(ylabel)
    axes[0].set_ylim(bottom=0)
    handles, labels = axes[0].get_legend_handles_labels()
    if metric == 'throughput_mbps' and x == 'base_rtt_ms':
        # The 0% panel has no Mathis line, so take the legend from the last one.
        handles, labels = axes[-1].get_legend_handles_labels()
    fig.legend(handles, labels, loc='outside lower center', ncol=len(labels))
    fig.suptitle(title)
    save(fig, path)


def plot_fairness(summary, path):
    """Jain's index per pair: one panel per base RTT, one bar per loss rate."""
    rtts = sorted(summary['base_rtt_ms'].unique())
    losses = sorted(summary['loss_pct'].unique())
    fig, axes = plt.subplots(1, len(rtts), figsize=(11, 4.2), sharey=True, layout='constrained')
    x = np.arange(len(PAIRS))
    width = 0.8 / len(losses)
    # Same hue for every bar, darker = more loss.
    alphas = np.linspace(0.45, 1.0, len(losses))

    for ax, rtt in zip(axes, rtts):
        for i, loss in enumerate(losses):
            part = (summary[(summary['base_rtt_ms'] == rtt) & (summary['loss_pct'] == loss)]
                    .set_index('label').reindex(PAIRS))
            ax.bar(x + (i - (len(losses) - 1) / 2) * width, part['jain_mean'], width,
                   yerr=part['jain_std'], color=FAIRNESS_COLOR, alpha=alphas[i],
                   edgecolor=SURFACE, linewidth=1.5, label='%s loss' % pct(loss),
                   error_kw=dict(ecolor=INK_2, elinewidth=1.2, capsize=3))
        ax.axhline(0.5, color=MUTED, linewidth=1.2, linestyle=DASHED,
                   label='0.5 = one flow gets everything')
        ax.set_xticks(x, [pair_name(p, '\nvs ') for p in PAIRS])
        ax.tick_params(axis='x', length=0)
        ax.set_title('Base RTT %g ms' % rtt)
        ax.set_ylim(0, 1.05)

    axes[0].set_ylabel("Jain's fairness index (1 = fair)")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc='outside lower center', ncol=len(labels))
    fig.suptitle("Competing flows: Jain's fairness index (mean ± std over runs)")
    save(fig, path)


def plot_share(comp_summary, bw, path):
    """How the bottleneck was split: each pair's two flows stacked, colored by algorithm."""
    rtts = sorted(comp_summary['base_rtt_ms'].unique())
    losses = sorted(comp_summary['loss_pct'].unique())
    fig, axes = plt.subplots(len(losses), len(rtts), figsize=(11, 7.2),
                             sharex=True, sharey=True, layout='constrained', squeeze=False)
    x = np.arange(len(PAIRS))

    for r, loss in enumerate(losses):
        for c, rtt in enumerate(rtts):
            ax = axes[r][c]
            part = comp_summary[(comp_summary['base_rtt_ms'] == rtt)
                                & (comp_summary['loss_pct'] == loss)]
            for i, label in enumerate(PAIRS):
                bottom = 0.0
                for _, f in part[part['label'] == label].sort_values('flow').iterrows():
                    # White edge = the gap between the two flows of the same pair.
                    ax.bar(i, f['throughput_mbps_mean'], 0.6, bottom=bottom,
                           color=COLORS[f['algo']], edgecolor=SURFACE, linewidth=2)
                    bottom += f['throughput_mbps_mean']
            ax.axhline(bw, color=MUTED, linewidth=1.2, linestyle=DASHED)
            ax.set_title('Base RTT %g ms, loss %s' % (rtt, pct(loss)))
            ax.set_xticks(x, [pair_name(p, '\nvs ') for p in PAIRS])
            ax.tick_params(axis='x', length=0)
        axes[r][0].set_ylabel('Throughput (Mbps)')

    handles = [plt.Rectangle((0, 0), 1, 1, color=COLORS[a]) for a in ALGOS]
    handles.append(plt.Line2D([], [], color=MUTED, linewidth=1.2, linestyle=DASHED))
    labels = [NAMES[a] for a in ALGOS] + ['%g Mbps bottleneck' % bw]
    fig.legend(handles, labels, loc='outside lower center', ncol=len(labels))
    fig.suptitle('Competing flows: how the bottleneck is split (mean of each flow; '
                 'flow 1 bottom, flow 2 top)')
    save(fig, path)


def plot_trace(flows, fair_runs, label, rtt, loss, bw, out_dir, run=None):
    """Data sent and RTT over time for both flows of one competing run."""
    sel = fair_runs[(fair_runs['label'] == label) & np.isclose(fair_runs['base_rtt_ms'], rtt)
                    & np.isclose(fair_runs['loss_pct'], loss)]
    if sel.empty:
        print('No competing runs for %s at base RTT %g ms, loss %g%%' % (label, rtt, loss))
        return
    if run is None:
        # Use the run whose fairness is closest to the average for this condition.
        run = int(sel.loc[(sel['jain'] - sel['jain'].mean()).abs().idxmin(), 'run'])

    pair = flows[(flows['mode'] == 'compete') & (flows['label'] == label)
                 & np.isclose(flows['base_rtt_ms'], rtt) & np.isclose(flows['loss_pct'], loss)
                 & (flows['run'] == run)].sort_values('flow')

    fig, (ax_tp, ax_rtt) = plt.subplots(2, 1, figsize=(10, 6.2), sharex=True,
                                        layout='constrained')
    same_algo = pair['algo'].nunique() == 1
    t_end = 0.0
    for _, f in pair.iterrows():
        ts = read_intervals(os.path.join(ROOT, f['json_file']))
        t_end = max(t_end, ts['time_s'].max())
        # Same color for both flows of a same-algorithm pair, so dash flow 2.
        style = (0, (5, 2)) if same_algo and f['flow'] == 2 else '-'
        name = 'Flow %d: %s (%.2f Mbps average)' % (f['flow'], NAMES[f['algo']],
                                                    f['throughput_mbps'])
        ax_tp.plot(ts['time_s'], ts['sent_mb'], color=COLORS[f['algo']], linestyle=style,
                   label=name, zorder=3)
        ax_rtt.plot(ts['time_s'], ts['rtt_ms'], color=COLORS[f['algo']], linestyle=style,
                    zorder=3)  # no label: the top legend already names the flows

    # What one flow would send if it had the whole link: bw Mbps * t s / 8 = MB.
    t = np.array([0.0, t_end])
    ref_line(ax_tp, t, bw * t / 8, 'Whole %g Mbps link, for comparison' % bw)
    ax_rtt.axhline(rtt, color=MUTED, linewidth=1.2, linestyle=DASHED,
                   label='Base RTT (empty queue)')
    ax_rtt.axhline(2 * rtt, color=MUTED, linewidth=1.2, linestyle=DOTTED,
                   label='Base RTT + full buffer')
    ax_tp.set_title('Data sent over time (steeper line = higher throughput)')
    ax_tp.set_ylabel('Data sent so far (MB)')
    ax_rtt.set_ylabel('RTT seen by sender (ms)')
    ax_rtt.set_xlabel('Time (s)')
    ax_tp.set_ylim(bottom=0)
    ax_rtt.set_ylim(bottom=0)
    ax_tp.legend(loc='upper left')
    ax_rtt.legend(loc='lower right', ncol=2)
    fig.suptitle('%s, base RTT %g ms, %s loss (run %d)'
                 % (pair_name(label), rtt, pct(loss), run))
    save(fig, os.path.join(out_dir, 'trace_%s_rtt%g_loss%g_run%d.png' % (label, rtt, loss, run)))


# --------------------------------------------------------------------------
# Console output
# --------------------------------------------------------------------------

def print_table(df, index, columns, metric, title, fmt='%.2f'):
    """Print a 'mean ± std' table, e.g. algorithm x condition."""
    cells = df.copy()
    cells['cell'] = [(fmt + ' ± ' + fmt) % (m, s)
                     for m, s in zip(cells[metric + '_mean'], cells[metric + '_std'])]
    table = cells.pivot_table(index=index, columns=columns, values='cell',
                              aggfunc='first', observed=True)
    print('\n' + title)
    print(table.to_string())


# --------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--manifest', default=os.path.join(ROOT, 'results', 'manifest.csv'))
    ap.add_argument('--out', default=os.path.join(ROOT, 'analysis'), help='output folder')
    ap.add_argument('--trace', nargs=3, metavar=('PAIR', 'RTT_MS', 'LOSS_PCT'),
                    default=['reno-bbr', '100', '0.5'],
                    help='competing run to plot over time (default: reno-bbr 100 0.5)')
    ap.add_argument('--trace-run', type=int, default=None,
                    help='run number for --trace (default: the most typical run)')
    args = ap.parse_args()

    plots = os.path.join(args.out, 'plots')
    os.makedirs(plots, exist_ok=True)
    setup_style()

    flows = load_flows(args.manifest)
    single = flows[flows['mode'] == 'single']
    compete = flows[flows['mode'] == 'compete']
    bw = float(flows['bw_mbps'].max())
    print('Loaded %d flows: %d single-flow runs, %d competing runs (%d flows)'
          % (len(flows), len(single), len(compete) // 2, len(compete)))

    single_sum = summarize(single, ['algo', 'base_rtt_ms', 'loss_pct'])
    comp_sum = summarize(compete, ['label', 'base_rtt_ms', 'loss_pct', 'flow', 'algo'])
    fair_runs = fairness_per_run(compete)
    fair_sum = fairness_summary(fair_runs)

    flows.drop(columns=['cc_used']).to_csv(os.path.join(args.out, 'flows.csv'), index=False)
    single_sum.to_csv(os.path.join(args.out, 'single_summary.csv'), index=False)
    comp_sum.to_csv(os.path.join(args.out, 'competing_summary.csv'), index=False)
    fair_runs.to_csv(os.path.join(args.out, 'fairness_runs.csv'), index=False)
    fair_sum.to_csv(os.path.join(args.out, 'fairness_summary.csv'), index=False)

    print('\nPlots:')
    for x, x_name in (('base_rtt_ms', 'rtt'), ('loss_pct', 'loss')):
        by = 'base RTT' if x == 'base_rtt_ms' else 'packet loss'
        plot_single(single_sum, 'throughput_mbps', x, 'Throughput (Mbps)',
                    'Single flow: throughput vs %s (mean ± std over runs)' % by,
                    os.path.join(plots, 'single_throughput_vs_%s.png' % x_name), bw)
        plot_single(single_sum, 'mean_rtt_ms', x, 'Mean RTT seen by sender (ms)',
                    'Single flow: measured RTT vs %s (mean ± std over runs)' % by,
                    os.path.join(plots, 'single_rtt_vs_%s.png' % x_name), bw)
        plot_single(single_sum, 'retransmits', x, 'Retransmissions per 30 s run',
                    'Single flow: retransmissions vs %s (mean ± std over runs)' % by,
                    os.path.join(plots, 'single_retransmits_vs_%s.png' % x_name), bw)
    plot_fairness(fair_sum, os.path.join(plots, 'competing_fairness.png'))
    plot_share(comp_sum, bw, os.path.join(plots, 'competing_throughput_share.png'))
    label, rtt, loss = args.trace[0], float(args.trace[1]), float(args.trace[2])
    plot_trace(flows, fair_runs, label, rtt, loss, bw, plots, args.trace_run)

    print_table(single_sum, ['base_rtt_ms', 'algo'], 'loss_pct', 'throughput_mbps',
                'Single flow throughput (Mbps), columns = loss %')
    print_table(single_sum, ['base_rtt_ms', 'algo'], 'loss_pct', 'mean_rtt_ms',
                'Single flow mean RTT (ms), columns = loss %', fmt='%.1f')
    print_table(single_sum, ['base_rtt_ms', 'algo'], 'loss_pct', 'retransmits',
                'Single flow retransmissions per run, columns = loss %', fmt='%.0f')
    print_table(fair_sum, 'label', ['base_rtt_ms', 'loss_pct'], 'jain',
                "Jain's fairness index, columns = (base RTT ms, loss %)", fmt='%.3f')
    print_table(comp_sum, ['label', 'flow', 'algo'], ['base_rtt_ms', 'loss_pct'],
                'throughput_mbps', 'Competing flow throughput (Mbps), columns = (base RTT ms, loss %)')
    print('\nTables written to', os.path.relpath(args.out, ROOT))


if __name__ == '__main__':
    main()
