#!/usr/bin/env python3
"""Compare the archived original and tuned integrated NR experiments."""

import argparse
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

UES = list(range(5))
RUNS = [('Original', 'integrated-original', 1.5, 128),
        ('Tuned', 'integrated-tuned', 3.0, 256)]


def indexed(path):
    frame = pd.read_csv(path).set_index('ue_id').sort_index()
    if list(frame.index) != UES:
        raise ValueError(f'Expected exactly UE 0–4 in {path}')
    return frame


def read_run(root, label, name, hysteresis, ttt):
    folder = root / name
    log = (folder / 'simulation.log').read_text()
    if 'Simulation completed successfully.' not in log:
        raise ValueError(f'Incomplete simulation: {folder}')
    app = indexed(folder / 'application-throughput.csv')
    layer = indexed(folder / 'layer-throughput-summary.csv')
    delay = indexed(folder / 'ue-delay-summary.csv')
    duration = float(app.duration_s.iloc[0])
    end = duration + 0.5
    if duration <= 0 or not np.allclose(app.duration_s, duration):
        raise ValueError(f'Invalid observation duration: {folder}')
    if not np.allclose(layer.duration_s, duration):
        raise ValueError(f'Inconsistent layer observation duration: {folder}')
    if not np.allclose(layer.application_mbps, app.throughput_mbps):
        raise ValueError(f'Application summary mismatch: {folder}')
    events = pd.read_csv(folder / 'random-access-events.csv')
    success = events[events.event == 'random_access_success'].sort_values('time_s')
    if set(success.ue_id) != set(UES):
        raise ValueError(f'Missing access events: {folder}')
    counts = dict.fromkeys(UES, 0)
    imsi_to_ue = dict(zip(success.imsi, success.ue_id))
    for match in re.finditer(r'\[HANDOVER SUCCESS\][^\n]*?IMSI:\s*(\d+)', log):
        counts[imsi_to_ue[int(match.group(1))]] += 1
    if any(len(success[success.ue_id == ue]) != counts[ue] + 1 for ue in UES):
        raise ValueError(f'Handover/access counts disagree: {folder}')
    xml = ET.parse(folder / 'mixed-flowmon.xml').getroot()
    stats = {f.attrib['flowId']: f.attrib for f in xml.findall('./FlowStats/Flow')}
    ip = {ue: dict(tx=0, rx=0, bytes=0) for ue in UES}
    for flow in xml.findall('./Ipv4FlowClassifier/Flow'):
        f = flow.attrib
        if f['sourceAddress'] != '1.0.0.2':
            continue
        for ue in UES:
            if f['destinationAddress'] != f'7.0.0.{ue+2}':
                continue
            # Match the scenario's video UDP and HTTP TCP downlink flows.
            if not ((ue < 2 and f['protocol'] == '17' and int(f['destinationPort']) == 6000+ue)
                    or (ue >= 2 and f['protocol'] == '6' and int(f['sourcePort']) == 80)):
                continue
            s = stats[f['flowId']]
            ip[ue]['tx'] += int(s['txPackets'])
            ip[ue]['rx'] += int(s['rxPackets'])
            ip[ue]['bytes'] += int(s['rxBytes'])
    rows = []
    for ue in UES:
        tx, rx = ip[ue]['tx'], ip[ue]['rx']
        if not 0 <= rx <= tx or rx != int(delay.loc[ue, 'rx_packets']):
            raise ValueError(f'IP packet count mismatch in {folder}, UE {ue}')
        rows.append(dict(configuration=label, hysteresis_db=hysteresis, ttt_ms=ttt,
                         ue_id=ue, traffic_type=app.loc[ue, 'traffic_type'],
                         simulation_duration_s=end, observation_duration_s=duration,
                         successful_handovers=counts[ue],
                         final_cell=int(success[success.ue_id == ue].iloc[-1].cell_id),
                         tx_packets=tx, rx_packets=rx,
                         unreceived_percent=100*(tx-rx)/tx if tx else np.nan,
                         mean_ip_delay_ms=delay.loc[ue, 'mean_delay_ms'],
                         nonempty_delay_windows=int(delay.loc[ue, 'nonempty_windows']),
                         application_kbps=1000*app.loc[ue, 'throughput_mbps'],
                         rlc_rx_kbps=1000*layer.loc[ue, 'rlc_rx_mbps'],
                         mac_scheduled_kbps=1000*layer.loc[ue, 'mac_scheduled_mbps'],
                         ip_rx_kbps=ip[ue]['bytes']*8/duration/1000))
    # Success events identify the new serving cell; no claim about interruption length.
    mobile = success[success.ue_id == 4][['time_s', 'cell_id']].copy()
    mobile.loc[len(events)+1] = [end, mobile.cell_id.iloc[-1]]
    return pd.DataFrame(rows), mobile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results-dir', type=Path,
                        default=Path(__file__).resolve().parents[2] / 'results')
    root = parser.parse_args().results_dir.resolve()
    results = [read_run(root, *run) for run in RUNS]
    data = pd.concat([r[0] for r in results], ignore_index=True)
    if data.simulation_duration_s.nunique() != 1:
        raise ValueError('Different simulation durations')
    out = root / 'integrated-overview'
    plots = out / 'plots'
    plots.mkdir(parents=True, exist_ok=True)
    data.to_csv(out / 'integrated-per-ue.csv', index=False)
    totals = data.groupby('configuration', sort=False).agg(
        successful_handovers=('successful_handovers', 'sum'),
        total_application_kbps=('application_kbps', 'sum'),
        tx_packets=('tx_packets', 'sum'), rx_packets=('rx_packets', 'sum'))
    totals['unreceived_percent'] = 100*(totals.tx_packets-totals.rx_packets)/totals.tx_packets
    totals.to_csv(out / 'integrated-summary.csv')
    print('\n=== Integrated comparison ===\n', totals.round(3).to_string())
    print('\n=== Per-UE comparison ===\n', data[['configuration', 'ue_id', 'successful_handovers',
          'application_kbps', 'mean_ip_delay_ms', 'unreceived_percent']].round(3).to_string(index=False))
    plt.rcParams.update({'font.size': 11, 'axes.grid': True, 'axes.axisbelow': True,
                         'grid.alpha': .25, 'pdf.fonttype': 42})

    def save(fig, name):
        fig.tight_layout()
        for ext in ('png', 'pdf'):
            fig.savefig(plots / f'{name}.{ext}', dpi=300, bbox_inches='tight')
        plt.close(fig)
        print(f'Saved: {name}.png and .pdf')

    for col, ylabel, title in [
        ('successful_handovers', 'Successful handovers', 'Handover count per UE'),
        ('application_kbps', 'Received throughput (kbps)', 'Application throughput per UE'),
        ('mean_ip_delay_ms', 'Mean downlink IP delay (ms)', 'Packet-weighted mean delay per UE'),
        ('unreceived_percent', 'Unreceived packets (%)', 'Packets not received by simulation end')]:
        fig, ax = plt.subplots(figsize=(8, 4.8))
        for i, (label, *_rest) in enumerate(RUNS):
            values = data.loc[data.configuration == label, col]
            ax.bar(np.array(UES)+(i-.5)*.36, values, .36, label=label)
        ax.set(xticks=UES, xticklabels=[f'UE {i}' for i in UES], ylabel=ylabel, title=title)
        ax.set_ylim(bottom=0)
        ax.legend()
        save(fig, col)
    fig, ax = plt.subplots(figsize=(9, 4.8))
    for (label, *_), (_, mobile) in zip(RUNS, results):
        ax.step(mobile.time_s, mobile.cell_id, where='post', label=label)
    ax.set(xlabel='Simulation time (s)', ylabel='Serving cell ID',
           yticks=range(1, 8), title='UE 4 serving cell after successful access')
    ax.legend()
    save(fig, 'mobile_serving_cell_comparison')
    print(f'\nResults saved to: {out}')
    print('Single run per configuration; no confidence intervals. IP rates include drain time.')
    print('Mean delay excludes undelivered packets. UE 4 has very sparse HTTP receptions.')


if __name__ == '__main__':
    main()
