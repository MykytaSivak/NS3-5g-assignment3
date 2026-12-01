#!/usr/bin/env python3
"""Analyze assignment3 stationary, shared-BWP, and mobile runs."""

import argparse
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

WORKSPACE = Path(__file__).resolve().parents[2]
START = 0.5
LOAD_START = 1.0
DRAIN = 0.2
LOAD_PACKET_BYTES = 1200  # UdpClient PacketSize, including SeqTsHeader

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('results_dir', nargs='?', type=Path,
                    default=WORKSPACE / 'results' / 'mixed-layer-test')
mode = parser.add_mutually_exclusive_group()
mode.add_argument('--saturation', action='store_true',
                  help='Use the verified shared-cell stationary UE mapping')
mode.add_argument('--mobility', action='store_true',
                  help='Derive UE identities from all successful access events')
args = parser.parse_args()
results = args.results_dir.resolve()
plots = results / 'plots'
plots.mkdir(parents=True, exist_ok=True)

def mobility_mapping():
    # Successful access is recorded on initial attachment and on handover.
    # A (cell, RNTI) pair may persist in traces after a handover, so retain
    # historical pairs, provided they are never assigned to different UEs.
    events = pd.read_csv(results / 'random-access-events.csv')
    required = {'time_s', 'ue_id', 'imsi', 'cell_id', 'rnti', 'event'}
    if not required.issubset(events.columns):
        raise ValueError('Missing random access event columns')
    identities = events.loc[events.event.isin([
        'random_access_success', 'connection_established']),
        ['time_s', 'ue_id', 'imsi', 'cell_id', 'rnti']].copy()
    if identities.empty or identities.isna().any().any():
        raise ValueError('Missing successful access identity information')
    if (identities.rnti <= 0).any() or (identities.rnti >= 65535).any():
        raise ValueError('Invalid connected UE RNTI in access events')
    if set(identities.ue_id) != set(range(5)):
        raise ValueError('Expected access records for all five UEs')
    if (identities.groupby('ue_id').imsi.nunique() != 1).any() or (identities.groupby('imsi').ue_id.nunique() != 1).any():
        raise ValueError('Inconsistent UE/IMSI mapping')
    if (identities.groupby(['cell_id', 'rnti']).ue_id.nunique() > 1).any():
        raise ValueError('Cell/RNTI pair reused across UEs; time-aware attribution required')
    pairs = identities.sort_values('time_s').drop_duplicates(['cell_id', 'rnti'])
    pairs = pairs.rename(columns={'time_s': 'first_observed_s'})
    pairs.to_csv(results / 'ue-identity-map.csv', index=False)
    print('\n=== UE identity mapping (all observed attachments) ===\n')
    print(pairs.to_string(index=False))
    return {(int(row.cell_id), int(row.rnti)): int(row.ue_id)
            for row in pairs.itertuples(index=False)}


if args.mobility:
    ue_map = mobility_mapping()
else:
    # Verified mappings for the original stationary experiment configurations.
    ue_map = {(1, 1): 0, (2, 1): 1, (4, 1): 3, (5, 1): 4}
    ue_map[(1, 2) if args.saturation else (3, 1)] = 2
app = pd.read_csv(results / 'application-throughput.csv')
if set(app.ue_id) != set(range(5)) or len(app) != 5:
    raise ValueError('Expected exactly one application summary per UE 0–4')
if app.duration_s.nunique() != 1:
    raise ValueError('Inconsistent observation durations')
duration = float(app.duration_s.iloc[0])
end = START + duration
if not np.isfinite(duration) or duration <= 0:
    raise ValueError('Invalid observation duration')


def prepare_trace(data):
    data = data.loc[(data.time_s >= START) & (data.time_s < end)].copy()
    keys = list(zip(data.cell_id, data.rnti))
    unknown = set(keys) - set(ue_map)
    if unknown:
        raise ValueError(f'Unexpected cell/RNTI pairs: {unknown}; check RRC mapping')
    data['ue_id'] = [ue_map[k] for k in keys]
    return data


def read_mac():
    records = []
    with (results / 'NrDlMacStats.txt').open() as f:
        header = next(f).lstrip('%').split()
        for number, line in enumerate(f, 2):
            fields = line.split()
            if not fields:
                continue
            if len(fields) != len(header):
                raise ValueError(f'MAC header/record mismatch at line {number}')
            row = dict(zip(header, fields))
            records.append((float(row['time(s)']), int(row['cellId']),
                            int(row['bwpId']), int(row['RNTI']), int(row['tbSize'])))
    return prepare_trace(pd.DataFrame(records, columns=[
        'time_s', 'cell_id', 'bwp_id', 'rnti', 'tb_bytes']))


def read_rlc(filename):
    data = pd.read_csv(results / filename, sep=r'\s+').rename(columns={
        'time(s)': 'time_s', 'cellId': 'cell_id', 'packetSize': 'pdu_bytes',
        'delay(s)': 'delay_s'})
    return prepare_trace(data)


mac = read_mac()
rlc_rx = read_rlc('NrDlRxRlcStats.txt')
rlc_tx = read_rlc('NrDlTxRlcStats.txt')
summary = app[['ue_id', 'traffic_type', 'rx_bytes']].rename(columns={
    'rx_bytes': 'application_rx_bytes'}).set_index('ue_id').sort_index()
summary['mac_scheduled_bytes'] = mac.groupby('ue_id').tb_bytes.sum()
summary['rlc_rx_bytes'] = rlc_rx.groupby('ue_id').pdu_bytes.sum()
summary['rlc_tx_bytes'] = rlc_tx.groupby('ue_id').pdu_bytes.sum()
summary = summary.fillna(0)


def ns_time_seconds(value):
    # FlowMonitor XML represents time as e.g. +123456ns.
    for unit, scale in [('ns', 1e-9), ('us', 1e-6), ('ms', 1e-3), ('ps', 1e-12), ('s', 1.0)]:
        if value.endswith(unit):
            return float(value[:-len(unit)]) * scale
    raise ValueError(f'Unknown FlowMonitor time: {value}')


def load_flow_stats():
    root = ET.parse(results / 'mixed-flowmon.xml').getroot()
    stats = {f.get('flowId'): f.attrib for f in root.findall('./FlowStats/Flow')}
    records = []
    for flow in root.findall('./Ipv4FlowClassifier/Flow'):
        f = flow.attrib
        if f['protocol'] != '17' or f['sourceAddress'] != '1.0.0.2':
            continue
        port = int(f['destinationPort'])
        if port not in (7000, 7002):
            continue
        ue = port - 7000
        if f['destinationAddress'] != f'7.0.0.{ue + 2}':
            raise ValueError('Unexpected destination for saturation flow')
        s = stats[f['flowId']]
        tx, rx = int(s['txPackets']), int(s['rxPackets'])
        if not 0 <= rx <= tx:
            raise ValueError('Unexpected UDP packet counts')
        records.append(dict(ue_id=ue, qos='GBR' if ue == 0 else 'Non-GBR',
            tx_packets=tx, rx_packets=rx, unreceived_packets=tx-rx,
            unreceived_percent=100*(tx-rx)/tx if tx else np.nan,
            offered_payload_mbps=tx*LOAD_PACKET_BYTES*8/(end-DRAIN-LOAD_START)/1e6,
            ip_rx_mbps=int(s['rxBytes'])*8/(end-LOAD_START)/1e6,
            inferred_udp_rx_bytes=rx*LOAD_PACKET_BYTES,
            inferred_udp_rx_mbps=rx*LOAD_PACKET_BYTES*8/(end-LOAD_START)/1e6,
            mean_ip_delay_ms=ns_time_seconds(s['delaySum'])*1000/rx if rx else np.nan))
    load = pd.DataFrame(records)
    if len(load) != 2 or set(load.ue_id) != {0, 2}:
        raise ValueError('Expected exactly two load flows on ports 7000 and 7002')
    return load.sort_values('ue_id').set_index('ue_id')


if args.saturation:
    if end <= LOAD_START + DRAIN:
        raise ValueError('Invalid saturation observation window')
    load = load_flow_stats()
    load.to_csv(results / 'saturation-flow-summary.csv')
    print('\n=== Saturation UDP flows (Mbps, ms, %) ===\n')
    print(load.to_string())
    summary['inferred_load_rx_bytes'] = load.inferred_udp_rx_bytes.reindex(summary.index, fill_value=0)
else:
    summary['inferred_load_rx_bytes'] = 0

# Original app counters exclude the extra UDP flows. Their received UDP payload
# is inferred from FlowMonitor packet counts, not measured at the sink.
summary['combined_app_estimate_bytes'] = summary.application_rx_bytes + summary.inferred_load_rx_bytes
for name, column in {
    'application': 'application_rx_bytes',
    'combined_app_estimate': 'combined_app_estimate_bytes',
    'rlc_rx': 'rlc_rx_bytes', 'rlc_tx': 'rlc_tx_bytes',
    'mac_scheduled': 'mac_scheduled_bytes',
}.items():
    summary[f'{name}_mbps'] = summary[column]*8/duration/1e6
summary['duration_s'] = duration
summary.to_csv(results / 'layer-throughput-summary.csv')
print('\n=== Cross-layer throughput (Mbps) ===\n')
print(summary[['traffic_type','application_mbps','combined_app_estimate_mbps',
               'rlc_rx_mbps','rlc_tx_mbps','mac_scheduled_mbps']].to_string())

bwp = mac.groupby(['ue_id','bwp_id']).tb_bytes.sum().unstack(fill_value=0)
if not set(bwp.columns).issubset({0,1}):
    raise ValueError('Unexpected BWP ID')
bwp = bwp.reindex(index=summary.index, columns=[0,1], fill_value=0)*8/duration/1e6
bwp.columns = ['bwp0_mbps','bwp1_mbps']
bwp.to_csv(results / 'bwp-scheduling-summary.csv')
print('\n=== MAC scheduled throughput by BWP (Mbps) ===\n', bwp.to_string())
print('\n=== RLC received bytes by logical channel ===\n',
      rlc_rx.groupby(['ue_id','lcid']).pdu_bytes.sum().to_string())

plt.rcParams.update({'figure.figsize':(10,6),'font.size':11,'axes.grid':True,
                     'axes.axisbelow':True,'grid.alpha':0.25})


def save_plot(filename):
    plt.tight_layout()
    plt.savefig(plots / filename, dpi=300)
    plt.savefig(plots / Path(filename).with_suffix('.pdf'))
    plt.close()
    print(f'Saved: {filename} and .pdf')


x = np.arange(len(summary))
labels = [f'UE {i}\n{t}' for i,t in zip(summary.index, summary.traffic_type)]
plt.figure()
app_column = 'combined_app_estimate_mbps' if args.saturation else 'application_mbps'
app_label = 'App RX + inferred UDP payload' if args.saturation else 'Application RX'
for offset,col,label in [(-.25,app_column,app_label),(0,'rlc_rx_mbps','RLC RX'),
                         (.25,'mac_scheduled_mbps','MAC scheduled')]:
    plt.bar(x+offset, summary[col]*1000, .25, label=label)
plt.xticks(x,labels)
plt.ylabel('Throughput (kbps)')
plt.title('Downlink throughput across protocol layers')
plt.legend()
save_plot('layer_throughput.png')

plt.figure()
for offset,col,label in [(-.175,'bwp0_mbps','BWP 0'),(.175,'bwp1_mbps','BWP 1')]:
    plt.bar(x+offset,bwp[col]*1000,.35,label=label)
plt.xticks(x,labels)
plt.ylabel('Scheduled throughput (kbps)')
plt.title('Downlink MAC scheduling by bandwidth part')
plt.legend()
save_plot('bwp_scheduling.png')

plt.figure()
for offset,col,label in [(-.175,'rlc_tx_mbps','RLC TX'),(.175,'rlc_rx_mbps','RLC RX')]:
    plt.bar(x+offset,summary[col]*1000,.35,label=label)
plt.xticks(x,labels)
plt.ylabel('Throughput (kbps)')
plt.title('Downlink RLC transmission and reception')
plt.legend()
save_plot('rlc_throughput.png')

if args.saturation:
    slots = pd.read_csv(results / 'slot-usage.csv')
    # SlotDataStats counts RB-symbol allocations for DATA/MSG3 in both directions.
    # Use the load transmission interval, excluding startup and drain.
    slots = slots.loc[(slots.time_s >= LOAD_START) & (slots.time_s < end-DRAIN)].copy()
    if slots.empty or slots[['cell_id','bwp_id']].drop_duplicates().shape[0] != 1:
        raise ValueError('Expected one monitored cell/BWP with slot records')
    if slots.cell_id.iloc[0] != 1:
        raise ValueError('Expected the monitored shared cell to be Cell 1')
    if slots.time_s.duplicated().any():
        raise ValueError('Duplicate slot timestamps')
    slots['available_reg'] = slots.available_rb * slots.available_symbols
    if ((slots.used_reg < 0) | (slots.available_reg < 0) |
        (slots.used_reg > slots.available_reg)).any():
        raise ValueError('Invalid resource counts; inspect simulator trace semantics')
    valid = slots.loc[slots.available_reg > 0].copy()
    if valid.empty:
        raise ValueError('No available data resource units')
    valid['occupancy_percent'] = 100*valid.used_reg/valid.available_reg
    occupancy = 100*valid.used_reg.sum()/valid.available_reg.sum()
    high = 100*(valid.occupancy_percent >= 90).mean()
    slot_summary = pd.DataFrame([dict(cell_id=int(valid.cell_id.iloc[0]),
        bwp_id=int(valid.bwp_id.iloc[0]),start_s=LOAD_START,end_s=end-DRAIN,
        slot_records=len(slots),eligible_slots=len(valid),
        used_rb_symbols=int(valid.used_reg.sum()),available_rb_symbols=int(valid.available_reg.sum()),
        weighted_occupancy_percent=occupancy,slots_at_least_90_percent=high,
        empty_data_slots_percent=100*(valid.used_reg==0).mean())])
    slot_summary.to_csv(results / 'slot-usage-summary.csv',index=False)
    print('\n=== Shared BWP data resource occupancy ===\n',slot_summary.to_string(index=False))
    valid['bin_s'] = np.floor((valid.time_s-LOAD_START)*10+1e-8)/10+LOAD_START
    bins = valid.groupby('bin_s')[['used_reg','available_reg']].sum()
    bins['occupancy_percent'] = 100*bins.used_reg/bins.available_reg
    bins.to_csv(results / 'slot-usage-over-time.csv')
    plt.figure()
    plt.step(bins.index,bins.occupancy_percent,where='post',label='100 ms weighted occupancy')
    plt.axhline(occupancy,linestyle='--',label=f'Overall {occupancy:.2f}%')
    plt.ylim(0,105)
    plt.xlabel('Simulation time (s)')
    plt.ylabel('Allocated data RB-symbols (%)')
    plt.title(f'Shared Cell 1, BWP {int(valid.bwp_id.iloc[0])}: UL + DL data occupancy')
    plt.legend()
    save_plot('slot_occupancy.png')
    fig,axes = plt.subplots(1,3,figsize=(12,4.5))
    for ax,col,ylabel in zip(axes,['inferred_udp_rx_mbps','mean_ip_delay_ms','unreceived_percent'],
                            ['Inferred UDP receive rate (Mbps)','Mean IP delay (ms)','Unreceived packets (%)']):
        ax.bar(load.qos,load[col])
        ax.set_ylabel(ylabel)
    fig.suptitle('Competing UDP load flows')
    save_plot('saturation_comparison.png')

print(f'\nObservation duration: {duration:g} s')
print(f'Results saved to: {results}')
