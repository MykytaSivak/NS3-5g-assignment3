#!/usr/bin/env python3
"""Summarize three paired original/tuned integrated NR experiments."""
import argparse
from pathlib import Path
import re
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from compare_integrated import read_run

CONFIGS = [('Original', 1.5, 128), ('Tuned', 3.0, 256)]
METRICS = {
    'successful_handovers': 'Successful handovers',
    'mobile_handovers': 'UE 4 successful handovers',
    'application_kbps': 'Aggregate application throughput (kbps)',
    'unreceived_percent': 'Unreceived downlink IP packets (%)',
    'mean_ip_delay_ms': 'Packet-weighted mean downlink IP delay (ms)',
    'http_ues_with_data': 'HTTP UEs receiving application data',
}


def load(root, run, config, hysteresis, ttt):
    suffix = '' if run == 1 else f'-run{run}'
    name = f'integrated-{config.lower()}{suffix}'
    folder = root / name
    log = (folder / 'simulation.log').read_text()
    rng = re.search(r'\[RNG\] Seed: (\d+) \| Run: (\d+)', log)
    if (rng and tuple(map(int, rng.groups())) != (1, run)) or (not rng and run != 1):
        raise ValueError(f'Unexpected RNG settings: {folder}')
    geometry = re.search(r'^User device positions:\s*\n((?:UE \d+: [^\n]+\n){5})', log, re.M)
    if not geometry:
        raise ValueError(f'Missing geometry: {folder}')
    # Reuse the existing validated XML, access-event and layer cross-checks.
    frame, _ = read_run(root, config, name, hysteresis, ttt)
    if not np.allclose(frame.simulation_duration_s, 30):
        raise ValueError(f'Expected a 30-second experiment: {folder}')
    status = re.findall(r'^UE (\d+) \| Cell ID: (\d+) \| Status: CONNECTED', log, re.M)
    if len(status) != 5 or {int(ue) for ue, _ in status} != set(range(5)):
        raise ValueError(f'Unexpected final connection status: {folder}')
    for ue, cell in status:
        if int(frame.loc[frame.ue_id == int(ue), 'final_cell'].iloc[0]) != int(cell):
            raise ValueError(f'Final cell mismatch: {folder}, UE {ue}')
    frame.insert(0, 'rng_run', run)
    tx, rx = int(frame.tx_packets.sum()), int(frame.rx_packets.sum())
    observed = frame.rx_packets > 0
    if not np.isfinite(frame.loc[observed, 'mean_ip_delay_ms']).all():
        raise ValueError(f'Missing delay for received packets: {folder}')
    weighted_delay = float(np.average(frame.loc[observed, 'mean_ip_delay_ms'],
                                     weights=frame.loc[observed, 'rx_packets'])) if rx else np.nan
    summary = dict(rng_run=run, configuration=config,
                   successful_handovers=int(frame.successful_handovers.sum()),
                   mobile_handovers=int(frame.loc[frame.ue_id == 4, 'successful_handovers'].iloc[0]),
                   application_kbps=frame.application_kbps.sum(),
                   tx_packets=tx, rx_packets=rx, unreceived_packets=tx-rx,
                   unreceived_percent=100*(tx-rx)/tx if tx else np.nan,
                   mean_ip_delay_ms=weighted_delay,
                   http_ues_with_data=int(((frame.ue_id >= 2) & (frame.application_kbps > 0)).sum()),
                   connected_ues=len(status))
    return frame, summary, geometry.group(1).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results-dir', type=Path,
                        default=Path(__file__).resolve().parents[2] / 'results')
    root = parser.parse_args().results_dir.resolve()
    per_ue, rows = [], []
    for run in (1, 2, 3):
        positions = []
        for config, hysteresis, ttt in CONFIGS:
            frame, summary, geometry = load(root, run, config, hysteresis, ttt)
            per_ue.append(frame)
            rows.append(summary)
            positions.append(geometry)
        if positions[0] != positions[1]:
            raise ValueError(f'Initial UE geometry differs within RNG run {run}')
    per_ue = pd.concat(per_ue, ignore_index=True)
    totals = pd.DataFrame(rows)
    stats = (totals.melt(id_vars='configuration', value_vars=list(METRICS),
                         var_name='metric', value_name='value')
             .groupby(['configuration', 'metric'], sort=False)['value']
             .agg(['count', 'mean', 'std']).reset_index())
    paired = totals.pivot(index='rng_run', columns='configuration', values=list(METRICS))
    differences = paired.xs('Tuned', level=1, axis=1) - paired.xs('Original', level=1, axis=1)
    paired_stats = differences.agg(['count', 'mean', 'std']).T.rename_axis('metric').reset_index()
    out = root / 'repetition-overview'
    plots = out / 'plots'
    plots.mkdir(parents=True, exist_ok=True)
    per_ue.to_csv(out / 'repetition-per-ue.csv', index=False)
    totals.to_csv(out / 'repetition-per-run.csv', index=False)
    stats.to_csv(out / 'repetition-statistics.csv', index=False)
    differences.to_csv(out / 'repetition-paired-differences.csv')
    paired_stats.to_csv(out / 'repetition-paired-statistics.csv', index=False)
    print('\n=== Per-run totals ===\n' + totals.round(3).to_string(index=False))
    print('\n=== Per-configuration mean and sample SD ===\n' + stats.round(3).to_string(index=False))
    print('\n=== Paired differences (Tuned minus Original) ===\n' + differences.round(3).to_string())
    print('\n=== Paired difference statistics ===\n' + paired_stats.round(3).to_string(index=False))
    empty = per_ue.loc[(per_ue.ue_id >= 2) & (per_ue.application_kbps == 0),
                      ['rng_run', 'configuration', 'ue_id', 'tx_packets', 'rx_packets', 'mean_ip_delay_ms']]
    if not empty.empty:
        print('\n=== HTTP UEs with no received application bytes ===\n' + empty.to_string(index=False))
    plt.rcParams.update({'font.size': 11, 'axes.grid': True, 'axes.axisbelow': True,
                         'grid.alpha': .25, 'pdf.fonttype': 42})
    for metric, ylabel in METRICS.items():
        fig, ax = plt.subplots(figsize=(7.5, 4.8))
        for i, (config, _, _) in enumerate(CONFIGS):
            subset = totals[totals.configuration == config].sort_values('rng_run')
            ax.bar(subset.rng_run + (i-.5)*.34, subset[metric], .34, label=config)
        ax.set(xticks=[1, 2, 3], xlabel='RNG run (seed = 1)', ylabel=ylabel, ylim=(0, None))
        ax.legend()
        fig.tight_layout()
        for ext in ('png', 'pdf'):
            fig.savefig(plots / f'{metric}.{ext}', dpi=300, bbox_inches='tight')
        plt.close(fig)
        print(f'Saved: {metric}.png and .pdf')
    print(f'\nResults saved to: {out}')
    print('Three paired realizations; sample SD (ddof=1), descriptive statistics only.')
    print('Run-level delay is weighted by received IP packets; configuration means weight runs equally.')
    print('Zero application throughput is retained; no TX means undefined unreceived percentage.')
    print('No received packets means undefined delay, not zero. TCP ACKs are included in IP delay.')
    print('Run 1 predates RNG logging; seed/run 1 inferred from the previous source defaults.')


if __name__ == '__main__':
    main()
