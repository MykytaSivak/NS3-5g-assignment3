#!/usr/bin/env python3
"""Analyze Assignment 3 ns-3 IPv4/PPP captures and cross-check FlowMonitor."""
import argparse
import csv
import ipaddress
import struct
import xml.etree.ElementTree as ET
from collections import defaultdict, Counter
from pathlib import Path

HOST = '1.0.0.2'
UES = {f'7.0.0.{i+2}': i for i in range(5)}
MAGIC = {b'\xd4\xc3\xb2\xa1': ('<', 10**6), b'\xa1\xb2\xc3\xd4': ('>', 10**6),
         b'\x4d\x3c\xb2\xa1': ('<', 10**9), b'\xa1\xb2\x3c\x4d': ('>', 10**9)}


def packets(path):
    with path.open('rb') as f:
        h = f.read(24)
        if len(h) != 24 or h[:4] not in MAGIC:
            raise ValueError(f'{path}: expected classic PCAP')
        endian, scale = MAGIC[h[:4]]
        major, minor, _, _, snap, link = struct.unpack(endian + 'HHIIII', h[4:])
        if (major, minor) != (2, 4) or link != 9 or snap == 0:
            raise ValueError(f'{path}: expected PCAP 2.4, PPP link type 9')
        while header := f.read(16):
            if len(header) != 16:
                raise ValueError('Incomplete PCAP record header')
            sec, fraction, captured, original = struct.unpack(endian + 'IIII', header)
            if not 0 < captured <= snap or captured != original or fraction >= scale:
                raise ValueError('Invalid or truncated PCAP record')
            frame = f.read(captured)
            if len(frame) != captured:
                raise ValueError('Incomplete PCAP frame')
            yield sec + fraction / scale, frame


def decode(frame):
    # ns-3 PppHeader contains a two-byte protocol field, not Ethernet framing.
    if frame[:2] != b'\x00\x21':
        raise ValueError('Expected ns-3 PPP IPv4 protocol 0x0021')
    ip = frame[2:]
    if len(ip) < 20 or ip[0] >> 4 != 4:
        raise ValueError('Invalid IPv4 header')
    ihl = (ip[0] & 15) * 4
    length = int.from_bytes(ip[2:4], 'big')
    if not 20 <= ihl <= length == len(ip):
        raise ValueError('Unexpected IPv4 packet length')
    if int.from_bytes(ip[6:8], 'big') & 0x3fff:
        raise ValueError('Fragmented IPv4 requires reassembly; not supported')
    src, dst = (str(ipaddress.IPv4Address(ip[i:i+4])) for i in (12, 16))
    proto = ip[9]
    transport = ip[ihl:]
    flags = 0
    if proto == 17:
        if len(transport) < 8 or int.from_bytes(transport[4:6], 'big') != len(transport):
            raise ValueError('Invalid UDP length')
        header = 8
    elif proto == 6:
        if len(transport) < 20:
            raise ValueError('Invalid TCP header')
        header = (transport[12] >> 4) * 4
        if not 20 <= header <= len(transport):
            raise ValueError('Invalid TCP data offset')
        flags = transport[13]
    else:
        return (src, dst, proto, 0, 0), length, 0, flags
    sport, dport = struct.unpack('!HH', transport[:4])
    return (src, dst, proto, sport, dport), length, len(transport) - header, flags


def direction(key):
    src, dst, *_ = key
    if src == HOST and dst in UES:
        return UES[dst], 'DL'
    if dst == HOST and src in UES:
        return UES[src], 'UL'
    return -1, 'other'


def xml_stats(folder):
    choices = [p for p in (folder/'baseline-flowmon.xml', folder/'mixed-flowmon.xml') if p.is_file()]
    if len(choices) != 1:
        raise ValueError(f'{folder}: expected exactly one baseline or mixed FlowMonitor XML')
    root = ET.parse(choices[0]).getroot()
    stats = {f.get('flowId'): f.attrib for f in root.findall('./FlowStats/Flow')}
    result = {}
    for node in root.findall('./Ipv4FlowClassifier/Flow'):
        a = node.attrib
        key = (a['sourceAddress'], a['destinationAddress'], int(a['protocol']),
               int(a['sourcePort']), int(a['destinationPort']))
        if key in result:
            raise ValueError('Duplicate FlowMonitor tuple')
        result[key] = stats[a['flowId']]
    if not result:
        raise ValueError('No IPv4 FlowMonitor flows')
    return result


def save(path, rows):
    if not rows:
        raise ValueError(f'No rows for {path}')
    with path.open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def analyze(folder):
    flows = defaultdict(Counter)
    first, last = {}, {}
    times = []
    for t, frame in packets(folder/'remote-host.pcap'):
        key, ip_bytes, payload, flags = decode(frame)
        c = flows[key]
        c.update(packets=1, ip_bytes=ip_bytes, ppp_bytes=len(frame),
                 transport_payload_bytes=payload)
        if key[2] == 6:
            c.update(tcp_syn=int(bool(flags & 2)), tcp_fin=int(bool(flags & 1)),
                     tcp_rst=int(bool(flags & 4)),
                     tcp_ack_no_payload=int(payload == 0 and bool(flags & 16) and not flags & 7))
        first[key] = min(first.get(key, t), t)
        last[key] = max(last.get(key, t), t)
        times.append(t)
    if not times:
        raise ValueError('Empty capture')
    stats = xml_stats(folder)
    rows = []
    grouped = defaultdict(Counter)
    fields = ['packets', 'ip_bytes', 'ppp_bytes', 'transport_payload_bytes',
              'tcp_syn', 'tcp_fin', 'tcp_rst', 'tcp_ack_no_payload']
    mismatches = 0
    for key in sorted(set(flows) | set(stats)):
        src, dst, proto, sport, dport = key
        ue, d = direction(key)
        protocol = {6: 'TCP', 17: 'UDP'}.get(proto, str(proto))
        c = flows.get(key, Counter())
        grouped[ue, d, protocol].update(c)
        s = stats.get(key)
        side = 'tx' if d == 'DL' else 'rx' if d == 'UL' else ''
        expected = int(s[side+'Packets']) if s is not None and side else None
        expected_bytes = int(s[side+'Bytes']) if s is not None and side else None
        diff = c['packets'] - expected if expected is not None else None
        diff_bytes = c['ip_bytes'] - expected_bytes if expected_bytes is not None else None
        if side and (expected is None or diff or diff_bytes):
            mismatches += 1
        rows.append(dict(ue_id=ue, direction=d, protocol=protocol, source_ip=src,
                         destination_ip=dst, source_port=sport, destination_port=dport,
                         **{k:c[k] for k in fields}, first_s=first.get(key), last_s=last.get(key),
                         flowmonitor_side=side, flowmonitor_packets=expected,
                         flowmonitor_ip_bytes=expected_bytes, packet_difference=diff,
                         ip_byte_difference=diff_bytes))
    totals = [dict(ue_id=ue, direction=d, protocol=p, **{k:c[k] for k in fields})
              for (ue, d, p), c in sorted(grouped.items())]
    save(folder/'pcap-flow-summary.csv', rows)
    save(folder/'pcap-ue-summary.csv', totals)
    print(f'\n=== {folder.name} ===')
    print(f'Capture: {len(times)} records; timestamps {min(times):.6f}–{max(times):.6f} s')
    print(f'{"UE":>3} {"Dir":>5} {"Proto":>5} {"Packets":>8} {"IP bytes":>12} {"L4 payload":>12} {"ACK-only":>9}')
    for r in totals:
        print(f'{r["ue_id"]:3} {r["direction"]:>5} {r["protocol"]:>5} {r["packets"]:8} '
              f'{r["ip_bytes"]:12} {r["transport_payload_bytes"]:12} {r["tcp_ack_no_payload"]:9}')
    print(f'FlowMonitor cross-check: {mismatches} unmatched/different remote-host flow tuples')
    for r in rows:
        if r['flowmonitor_side'] and (r['flowmonitor_packets'] is None or r['packet_difference'] or r['ip_byte_difference']):
            print('  Difference:', r['source_ip'], r['source_port'], '->', r['destination_ip'],
                  r['destination_port'], 'packets:', r['packet_difference'], 'IP bytes:', r['ip_byte_difference'])
    print('Saved pcap-flow-summary.csv and pcap-ue-summary.csv')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folders', nargs='*', type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]/'results'
    for folder in args.folders or [root/n for n in ('delay-pcap-test', 'integrated-original', 'integrated-tuned')]:
        analyze(folder)
    print('\nRemote-host wired capture: DL observations are outgoing, UL observations incoming.')
    print('Transport payload includes application protocol headers and any retransmitted bytes.')
    print('A capture/FlowMonitor difference is a diagnostic, not a radio packet-loss estimate.')


if __name__ == '__main__':
    main()
