#!/usr/bin/env python3
"""Plot packet-weighted downlink IP delay per UE in reception windows."""

import argparse
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


def main():
    workspace = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('results_dir', nargs='?', type=Path,
                        default=workspace / 'results' / 'delay-pcap-test')
    results = parser.parse_args().results_dir.resolve()
    data = pd.read_csv(results / 'ue-delay-over-time.csv')
    required = {'window_start_s', 'window_end_s', 'ue_id', 'cell_id_at_end',
                'rx_packets', 'delay_sum_ms', 'mean_delay_ms'}
    if data.empty or not required.issubset(data.columns):
        raise ValueError('Missing or empty delay measurements')
    data = data.sort_values(['ue_id', 'window_start_s'])
    counts = data['rx_packets']
    positive = counts > 0
    if ((counts < 0).any() or (counts % 1 != 0).any()
            or (data['delay_sum_ms'] < 0).any()
            or (data['window_end_s'] <= data['window_start_s']).any()
            or data.duplicated(['ue_id', 'window_start_s']).any()):
        raise ValueError('Invalid delay-window records')
    if (data.loc[~positive, 'mean_delay_ms'].notna().any()
            or (data.loc[~positive, 'delay_sum_ms'] != 0).any()
            or not np.allclose(data.loc[positive, 'mean_delay_ms'],
                               data.loc[positive, 'delay_sum_ms'] / counts[positive])):
        raise ValueError('Inconsistent per-window delay statistics')
    for ue, group in data.groupby('ue_id'):
        if (not np.isclose(group['window_start_s'].iloc[0], 0)
                or not np.allclose(group['window_start_s'].iloc[1:].to_numpy(),
                                   group['window_end_s'].iloc[:-1].to_numpy())):
            raise ValueError(f'Non-contiguous windows for UE {ue}')
    data['midpoint_s'] = (data['window_start_s'] + data['window_end_s']) / 2
    summary = data.groupby('ue_id').agg(
        rx_packets=('rx_packets', 'sum'),
        delay_sum_ms=('delay_sum_ms', 'sum'),
        windows=('rx_packets', 'size'),
        nonempty_windows=('rx_packets', lambda x: (x > 0).sum()),
    )
    summary['mean_delay_ms'] = summary['delay_sum_ms'].div(
        summary['rx_packets'].replace(0, np.nan))
    summary.to_csv(results / 'ue-delay-summary.csv')
    print('\n=== Packet-weighted mean downlink IP delay ===\n')
    print(summary.to_string())
    plots = results / 'plots'
    plots.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({'font.size': 11, 'axes.grid': True, 'grid.alpha': .25})

    def save(fig, name):
        fig.tight_layout()
        for ext in ('png', 'pdf'):
            fig.savefig(plots / f'{name}.{ext}', dpi=300, bbox_inches='tight')
        plt.close(fig)
        print(f'Saved: {name}.png and .pdf')

    fig, ax = plt.subplots(figsize=(10, 5.5))
    for ue, group in data.groupby('ue_id'):
        ax.plot(group['midpoint_s'], group['mean_delay_ms'], marker='.',
                markersize=4, linewidth=1.2, label=f'UE {ue}')
    ax.set(xlabel='Simulation time (s), window midpoint',
           ylabel='Mean downlink IP packet delay (ms)',
           title='Per-UE delay in reception windows')
    ax.set_ylim(bottom=0)
    ax.legend(ncol=2)
    save(fig, 'ue_delay_over_time')

    fig, ax = plt.subplots(figsize=(10, 5.5))
    for ue, group in data.groupby('ue_id'):
        ax.plot(group['midpoint_s'], group['rx_packets'], marker='.',
                markersize=4, linewidth=1.2, label=f'UE {ue}')
    ax.set(xlabel='Simulation time (s), window midpoint',
           ylabel='Received IP packets per window',
           title='Per-UE reception counts')
    ax.set_ylim(bottom=0)
    ax.legend(ncol=2)
    save(fig, 'ue_rx_packets_over_time')

    print('\nEmpty windows are missing delay values, not zero delay.')
    print('Delay includes downlink TCP/UDP IP packets, including TCP ACKs.')
    print(f'Results saved to: {results}')


if __name__ == '__main__':
    main()
