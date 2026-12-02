#!/usr/bin/env python3
"""Validate the stationary IPv6 UDP experiment against its remote-host PPP PCAP."""
import argparse
import ipaddress
import math
import struct
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

from analyze_pcap import packets


def addr(value):
    return str(ipaddress.IPv6Address(value))


def decode(frame):
    """Return the UDP five-tuple and sizes, or a separately counted control type."""
    if frame[:2] != b'\x00\x57':
        return None, 0, 0, f'PPP 0x{frame[:2].hex()}'
    ip = frame[2:]
    if len(ip) < 40 or ip[0] >> 4 != 6 or len(ip) != 40 + int.from_bytes(ip[4:6], 'big'):
        raise ValueError('Malformed or truncated IPv6 packet')
    src, dst = addr(ip[8:24]), addr(ip[24:40])
    proto = ip[6]
    if proto == 58:
        if len(ip) < 44:
            raise ValueError('Truncated ICMPv6')
        return None, 0, 0, f'ICMPv6 type {ip[40]}'
    if proto != 17:
        raise ValueError(f'Unexpected IPv6 next header {proto}; this test expects plain UDP or ICMPv6 (no extension headers)')
    if len(ip) < 48:
        raise ValueError('Truncated UDP')
    sport, dport, length, _ = struct.unpack('!HHHH', ip[40:48])
    if length != len(ip) - 40:
        raise ValueError('Invalid UDP length')
    return (src, dst, proto, sport, dport), len(ip), length - 8, None


def require(condition, message):
    if not condition:
        raise ValueError(message)


def analyze(folder):
    addresses = pd.read_csv(folder/'ipv6-addresses.csv').set_index('ue_id')
    require(addresses.index.is_unique, 'Duplicate UE address records')
    flows = pd.read_csv(folder/'ipv6-flow-summary.csv')
    require(set(addresses.index) == set(range(5)), 'Expected five UE addresses')
    for col in ('ue_ipv6', 'remote_ipv6', 'gateway_ipv6'):
        addresses[col] = addresses[col].map(addr)
    require(addresses.ue_ipv6.nunique() == 5 and addresses.remote_ipv6.nunique() == 1
            and addresses.gateway_ipv6.nunique() == 1, 'Invalid address assignment')
    require(len(flows) == 10 and set(zip(flows.ue_id, flows.direction)) ==
            {(u, d) for u in range(5) for d in ('DL', 'UL')}, 'Expected ten distinct UE/direction rows')
    expected = {}
    for r in flows.itertuples(index=False):
        a = addresses.loc[r.ue_id]
        dl = r.direction == 'DL'
        src, dst = (a.remote_ipv6, a.ue_ipv6) if dl else (a.ue_ipv6, a.remote_ipv6)
        require((addr(r.source_ipv6), addr(r.destination_ipv6), r.destination_port) ==
                (src, dst, (5000 if dl else 6000) + r.ue_id), 'Address or port mismatch')
        require(r.connected == 1 and r.tx_packets == r.offered_packets == 50 and
                0 < r.rx_packets <= r.tx_packets and r.rx_packets == r.app_rx_packets and
                r.unreceived_packets == r.tx_packets - r.rx_packets and
                math.isclose(r.delivery_percent, 100*r.rx_packets/r.tx_packets, abs_tol=1e-7) and
                math.isfinite(r.mean_ip_delay_ms), 'Invalid application/FlowMonitor summary')
        expected[src, dst, r.destination_port] = r

    # Compare exact five-tuples from the IPv6 classifier, including IP bytes.
    root = ET.parse(folder/'ipv6-flowmon.xml').getroot()
    stats = {f.get('flowId'): f.attrib for f in root.findall('./FlowStats/Flow')}
    xml = {}
    for f in root.findall('./Ipv6FlowClassifier/Flow'):
        a = f.attrib
        k = (addr(a['sourceAddress']), addr(a['destinationAddress']), int(a['protocol']),
             int(a['sourcePort']), int(a['destinationPort']))
        if k[2] == 17:
            require(k not in xml, 'Duplicate UDP classifier tuple')
            xml[k] = stats[a['flowId']]
    require(bool(xml), 'No IPv6 UDP FlowMonitor entries')

    captured = defaultdict(Counter)
    other = Counter()
    n = 0
    for _, frame in packets(folder/'remote-host-ipv6.pcap'):
        n += 1
        key, ip_bytes, payload, control = decode(frame)
        if control is not None:
            other[control] += 1
            continue
        captured[key].update(packets=1, ip_bytes=ip_bytes, udp_payload_bytes=payload,
                             unexpected_size=int(payload != 1000))
    require(n > 0, 'Empty PCAP')
    groups = defaultdict(Counter)
    details = []
    for k in sorted(set(xml) | set(captured)):
        src, dst, _, sport, dport = k
        group = (src, dst, dport)
        r = expected.get(group)
        require(r is not None, f'Unexpected IPv6 UDP tuple {k}')
        require(k in xml, f'Captured tuple missing from FlowMonitor: {k}')
        s, c = xml[k], captured.get(k, Counter())
        side = 'tx' if r.direction == 'DL' else 'rx'
        tx, rx = int(s['txPackets']), int(s['rxPackets'])
        expected_count, expected_bytes = int(s[side+'Packets']), int(s[side+'Bytes'])
        require(c['packets'] == expected_count and c['ip_bytes'] == expected_bytes and
                c['unexpected_size'] == 0, f'PCAP/FlowMonitor mismatch: {k}')
        groups[group].update(xml_tx=tx, xml_rx=rx, **c)
        details.append(dict(ue_id=r.ue_id, direction=r.direction, source_ipv6=src,
                            destination_ipv6=dst, source_port=sport, destination_port=dport,
                            capture_packets=c['packets'], capture_ip_bytes=c['ip_bytes'],
                            capture_udp_payload_bytes=c['udp_payload_bytes'], flowmonitor_side=side,
                            flowmonitor_packets=expected_count, flowmonitor_ip_bytes=expected_bytes))

    rows = []
    for group, r in expected.items():
        c = groups[group]
        require(c['xml_tx'] == r.tx_packets and c['xml_rx'] == r.rx_packets,
                f'XML/CSV mismatch for UE {r.ue_id} {r.direction}')
        count = r.tx_packets if r.direction == 'DL' else r.rx_packets
        require(c['packets'] == count, 'Capture/summary mismatch')
        rows.append(dict(ue_id=r.ue_id, direction=r.direction, tx_packets=r.tx_packets,
                         rx_packets=r.rx_packets, app_rx_packets=r.app_rx_packets,
                         capture_packets=c['packets'], capture_udp_payload_bytes=c['udp_payload_bytes'],
                         delivery_percent=r.delivery_percent, mean_ip_delay_ms=r.mean_ip_delay_ms))
    results = pd.DataFrame(rows).sort_values(['ue_id', 'direction'])
    summary = []
    for d, g in results.groupby('direction'):
        tx, rx = g.tx_packets.sum(), g.rx_packets.sum()
        summary.append(dict(direction=d, tx_packets=tx, rx_packets=rx, unreceived_packets=tx-rx,
                            capture_packets=g.capture_packets.sum(), delivery_percent=100*rx/tx,
                            mean_ip_delay_ms=(g.rx_packets*g.mean_ip_delay_ms).sum()/rx))
    totals = pd.DataFrame(summary)
    pd.DataFrame(details).to_csv(folder/'ipv6-pcap-flow-summary.csv', index=False)
    results.to_csv(folder/'ipv6-pcap-ue-summary.csv', index=False)
    totals.to_csv(folder/'ipv6-direction-summary.csv', index=False)
    pd.DataFrame(sorted(other.items()), columns=['frame_type','records']).to_csv(folder/'ipv6-pcap-other.csv', index=False)
    plots = folder/'plots'
    plots.mkdir(exist_ok=True)
    for metric, ylabel, name in [('delivery_percent','Packet delivery (%)','ipv6_delivery'),
                                 ('mean_ip_delay_ms','Mean received IP packet delay (ms)','ipv6_delay')]:
        fig, ax = plt.subplots(figsize=(8, 4.5))
        results.pivot(index='ue_id', columns='direction', values=metric)[['DL','UL']].plot.bar(ax=ax, rot=0)
        ax.set(xlabel='UE ID', ylabel=ylabel, title='IPv6 UDP: downlink and uplink')
        if metric == 'delivery_percent':
            ax.set_ylim(0, 105)
        ax.grid(axis='y', alpha=.25)
        fig.tight_layout()
        for suffix in ('png','pdf'):
            fig.savefig(plots/f'{name}.{suffix}', dpi=300)
        plt.close(fig)
        print(f'Saved: {name}.png and .pdf')
    print(f'Capture: {n} records; IPv6 UDP: {sum(c["packets"] for c in captured.values())}; other: {dict(other)}')
    print('\n=== Per-UE IPv6 verification ===\n'+results.to_string(index=False, float_format=lambda x:f'{x:.3f}'))
    print('\n=== Direction totals ===\n'+totals.to_string(index=False, float_format=lambda x:f'{x:.3f}'))
    print('PASS: all ten IPv6 UDP flows match PCAP, FlowMonitor XML and CSV/application counters.')
    print('DL capture is remote-host TX; UL capture is remote-host RX. This is not an air-interface trace.')
    print('Results saved to:', folder.resolve())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path, nargs='?', default=Path(__file__).resolve().parents[2]/'results'/'ipv6-test')
    analyze(parser.parse_args().folder)


if __name__ == '__main__':
    main()
