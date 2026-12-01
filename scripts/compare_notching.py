#!/usr/bin/env python3
"""Compare completed 25 Mbps/UE shared-BWP notching experiments.

Uses archived plot_layers.py summaries and raw slot traces. The adjusted
occupancy denominator is a proxy: SlotDataStats also includes Msg3, and
this trace cannot prove which frequency indices were actually allocated.
"""
import argparse
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


def require(condition, message):
    if not condition:
        raise ValueError(message)


def one_row(path, **kwargs):
    frame = pd.read_csv(path, **kwargs)
    require(len(frame) == 1, f'Expected one row: {path}')
    return frame.iloc[0]


def read_experiment(folder, requested):
    require('Simulation completed successfully.' in (folder / 'simulation.log').read_text(),
            f'No successful completion in {folder}')
    f = pd.read_csv(folder / 'saturation-flow-summary.csv')
    require(len(f) == 2 and set(zip(f.ue_id, f.qos)) == {(0, 'GBR'), (2, 'Non-GBR')},
            f'Unexpected competing flows: {folder}')
    require(np.allclose(f.offered_payload_mbps, 25), f'Offered load mismatch: {folder}')
    require((f.tx_packets == 12500).all() and (f.rx_packets >= 0).all()
            and (f.rx_packets <= f.tx_packets).all(), f'Unexpected packet counts: {folder}')
    require(np.allclose(f.inferred_udp_rx_mbps, f.rx_packets * 1200 * 8 / 5 / 1e6),
            f'Unexpected UDP receive-rate denominator: {folder}')
    s = one_row(folder / 'slot-usage-summary.csv')
    require((s.cell_id, s.bwp_id) == (1, 0) and np.allclose([s.start_s, s.end_s], [1, 5.8]),
            f'Unexpected cell, BWP or interval: {folder}')
    slots = pd.read_csv(folder / 'slot-usage.csv')
    slots = slots.loc[(slots.time_s >= s.start_s) & (slots.time_s < s.end_s)].copy()
    require(len(slots) == s.slot_records and not slots.time_s.duplicated().any(),
            f'Slot count or timestamp mismatch: {folder}')
    require((slots.cell_id == 1).all() and (slots.bwp_id == 0).all(), f'Mixed slot scope: {folder}')
    require((slots.available_rb == 66).all(), f'Unexpected physical RB count: {folder}')
    slots['physical_units'] = slots.available_rb * slots.available_symbols
    require(((slots.used_reg >= 0) & (slots.used_reg <= slots.physical_units)).all(),
            f'Invalid slot resource counts: {folder}')
    slots = slots.loc[slots.physical_units > 0].copy()
    require(len(slots) == s.eligible_slots and len(slots) > 0, f'Eligible slots mismatch: {folder}')
    require(slots.physical_units.sum() == s.available_rb_symbols and
            slots.used_reg.sum() == s.used_rb_symbols, f'Slot summary mismatch: {folder}')
    total_rb = 66
    if requested:
        c = one_row(folder / 'notching-config.csv', dtype={'dl_mask': str, 'ul_mask': str})
        require(c.requested_percent == requested and (c.cell_id, c.bwp_id) == (1, 0)
                and c.direction == 'DL+UL' and c.time_s <= s.start_s,
                f'Unexpected notching configuration: {folder}')
        mask = c.dl_mask
        require(mask == c.ul_mask and set(mask) <= {'0', '1'} and len(mask) == c.total_rbg,
                f'Invalid or asymmetric mask: {folder}')
        require(c.phy_rb == total_rb and c.rb_per_rbg == 1 and c.total_rbg == total_rb,
                f'Unexpected RB/RBG geometry: {folder}')
        available_rb = mask.count('1')
        notched_rb = mask.count('0')
        require(0 < available_rb <= total_rb and notched_rb == c.notched_rb == c.notched_rbg
                and available_rb == c.available_dl_rb == c.available_ul_rb
                and available_rb == c.available_dl_rbg == c.available_ul_rbg,
                f'Mask counts disagree: {folder}')
        require(notched_rb == (17 if requested == 25 else 33), f'Unexpected notch count: {folder}')
        require(np.isclose(c.actual_percent, 100 * notched_rb / total_rb),
                f'Actual notch percentage mismatch: {folder}')
    else:
        require(not (folder / 'notching-config.csv').exists(), 'Reference must be the archived no-notch run')
        mask = '1' * total_rb
        available_rb = total_rb
        notched_rb = 0
    slots['adjusted_units'] = available_rb * slots.available_symbols
    physical = 100 * slots.used_reg.sum() / slots.physical_units.sum()
    adjusted = 100 * slots.used_reg.sum() / slots.adjusted_units.sum()
    require(np.isclose(physical, s.weighted_occupancy_percent), f'Occupancy mismatch: {folder}')
    row = dict(requested_percent=requested, actual_percent=100 * notched_rb / total_rb,
               total_rb=total_rb, available_rb=available_rb, notched_rb=notched_rb,
               mask=mask, offered_per_ue_mbps=25, cell_id=1, bwp_id=0,
               physical_rb_symbols=int(slots.physical_units.sum()),
               adjusted_rb_symbols=int(slots.adjusted_units.sum()),
               used_rb_symbols=int(slots.used_reg.sum()), physical_occupancy_percent=physical,
               adjusted_occupancy_proxy_percent=adjusted,
               physical_slots_ge90_percent=100 * (slots.used_reg >= .9 * slots.physical_units).mean(),
               adjusted_slots_ge90_proxy_percent=100 * (slots.used_reg >= .9 * slots.adjusted_units).mean(),
               slots_above_adjusted_capacity_percent=100 * (slots.used_reg > slots.adjusted_units).mean(),
               empty_slots_percent=100 * (slots.used_reg == 0).mean())
    for qos, prefix in [('GBR', 'gbr'), ('Non-GBR', 'ngbr')]:
        flow = f.loc[f.qos == qos].iloc[0]
        tx, rx = int(flow.tx_packets), int(flow.rx_packets)
        row.update({f'{prefix}_tx_packets': tx, f'{prefix}_rx_packets': rx,
                    f'{prefix}_udp_rx_mbps': float(flow.inferred_udp_rx_mbps),
                    f'{prefix}_unreceived_percent': 100 * (tx-rx)/tx,
                    f'{prefix}_mean_ip_delay_ms': float(flow.mean_ip_delay_ms)})
    row['combined_udp_rx_mbps'] = row['gbr_udp_rx_mbps'] + row['ngbr_udp_rx_mbps']
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results-dir', type=Path, default=Path(__file__).resolve().parents[2] / 'results')
    args = parser.parse_args()
    root = args.results_dir.resolve()
    data = pd.DataFrame([read_experiment(root / folder, p) for p, folder in
                         [(0, 'saturation-25mbps'), (25, 'notching-25percent'), (50, 'notching-50percent')]])
    data['combined_udp_change_percent'] = 100 * (data.combined_udp_rx_mbps / data.combined_udp_rx_mbps.iloc[0] - 1)
    out = root / 'notching-overview'
    plots = out / 'plots'
    plots.mkdir(parents=True, exist_ok=True)
    data.to_csv(out / 'notching-combined.csv', index=False)
    print('\n=== Notching and throughput ===\n')
    print(data[['requested_percent', 'actual_percent', 'available_rb', 'gbr_udp_rx_mbps',
                'ngbr_udp_rx_mbps', 'combined_udp_rx_mbps', 'combined_udp_change_percent']].round(3).to_string(index=False))
    print('\n=== Resource occupancy ===\n')
    print(data[['requested_percent', 'physical_occupancy_percent', 'adjusted_occupancy_proxy_percent',
                'physical_slots_ge90_percent', 'adjusted_slots_ge90_proxy_percent',
                'slots_above_adjusted_capacity_percent', 'empty_slots_percent']].round(3).to_string(index=False))
    print('\n=== QoS performance ===\n')
    print(data[['requested_percent', 'gbr_unreceived_percent', 'ngbr_unreceived_percent',
                'gbr_mean_ip_delay_ms', 'ngbr_mean_ip_delay_ms']].round(3).to_string(index=False))
    plt.rcParams.update({'figure.figsize': (8, 5), 'font.size': 11, 'axes.grid': True,
                         'axes.axisbelow': True, 'grid.alpha': .25, 'pdf.fonttype': 42})
    x = data.actual_percent.to_numpy()
    def plot(name, title, ylabel, series):
        fig, ax = plt.subplots()
        for col, label, style in series:
            ax.plot(x, data[col], style, label=label)
        ax.set(title=title, xlabel='Actual notched RBs (%)', ylabel=ylabel)
        ax.set_xticks(x, [f'{v:.2f}%' for v in x])
        ax.set_ylim(bottom=0)
        ax.legend(loc='best')
        fig.tight_layout()
        for ext in ('png', 'pdf'):
            fig.savefig(plots / f'{name}.{ext}', dpi=300, bbox_inches='tight')
        plt.close(fig)
        print(f'Saved: {name}.png and .pdf')
    plot('notching_throughput', 'Received UDP throughput under notching', 'Throughput (Mbps)', [
        ('gbr_udp_rx_mbps', 'GBR', 'o-'), ('ngbr_udp_rx_mbps', 'Non-GBR', 's-'),
        ('combined_udp_rx_mbps', 'Combined', '^-')])
    plot('notching_unreceived', 'UDP packets not received by simulation end', 'Unreceived packets (%)', [
        ('gbr_unreceived_percent', 'GBR', 'o-'), ('ngbr_unreceived_percent', 'Non-GBR', 's-')])
    plot('notching_delay', 'Mean IP delay of received UDP packets', 'Mean delay (ms)', [
        ('gbr_mean_ip_delay_ms', 'GBR', 'o-'), ('ngbr_mean_ip_delay_ms', 'Non-GBR', 's-')])
    plot('notching_occupancy', 'Shared BWP resource occupancy (DL + UL)', 'Occupancy (%)', [
        ('physical_occupancy_percent', 'Physical RB-symbol denominator', 'o-'),
        ('adjusted_occupancy_proxy_percent', 'Unnotched denominator (proxy)', 's--')])
    plot('notching_slot_activity', 'Shared BWP slot activity', 'Slots (%)', [
        ('physical_slots_ge90_percent', 'At least 90% of physical capacity', 'o-'),
        ('adjusted_slots_ge90_proxy_percent', 'At least 90% of adjusted capacity (proxy)', 's--'),
        ('empty_slots_percent', 'Empty data slots', '^:')])
    print(f'\nResults saved to: {out}')
    print('One random realization per configuration; descriptive comparison only.')
    print('Adjusted occupancy and slot thresholds are proxies, not per-RB mask verification.')
    print('Msg3 and other allocation types may not follow the data mask; values are not clipped.')
    print('UDP payload rates include 0.2 s drain; mean IP delays exclude unreceived packets.')


if __name__ == '__main__':
    main()
