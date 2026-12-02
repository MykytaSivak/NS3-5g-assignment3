#!/usr/bin/env python3
"""Validate extended traffic-generator measurements and plot application workloads."""
import argparse
from collections import Counter
from pathlib import Path
import xml.etree.ElementTree as ET

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from analyze_pcap import packets, decode, direction

MODELS = ['NGMN_WEB', 'NGMN_FTP', 'NGMN_VIDEO', 'NGMN_GAMING', 'NGMN_VOIP']


def require(condition, message):
    if not condition:
        raise ValueError(message)


def save(fig, folder, name):
    for suffix in ('png', 'pdf'):
        fig.savefig(folder / f'{name}.{suffix}', dpi=250, bbox_inches='tight')
    plt.close(fig)
    print(f'Saved: {name}.png and .pdf')


def xml_time_ms(value):
    for suffix, scale in [('ns', 1e-6), ('us', 1e-3), ('ms', 1), ('s', 1000)]:
        if value.endswith(suffix):
            return float(value[:-len(suffix)]) * scale
    raise ValueError(f'Unsupported time: {value}')


def xml_flows(folder):
    root = ET.parse(folder/'traffic-generator-flowmon.xml').getroot()
    stats = {f.get('flowId'): f.attrib for f in root.findall('./FlowStats/Flow')}
    result = {}
    for f in root.findall('./Ipv4FlowClassifier/Flow'):
        a = f.attrib
        k = (a['sourceAddress'], a['destinationAddress'], int(a['protocol']),
             int(a['sourcePort']), int(a['destinationPort']))
        require(k not in result, 'Duplicate XML flow tuple')
        result[k] = stats[a['flowId']]
    require(bool(result), 'No XML flows')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', nargs='?', type=Path,
                        default=Path(__file__).resolve().parents[2]/'results'/'traffic-generators-test')
    folder = parser.parse_args().folder.resolve()
    summary = pd.read_csv(folder/'traffic-generator-summary.csv').sort_values('ue_id').reset_index(drop=True)
    series = pd.read_csv(folder/'traffic-generator-timeseries.csv')
    pages = pd.read_csv(folder/'web-page-bursts.csv').sort_values('page_id').reset_index(drop=True)
    require(summary.ue_id.tolist() == list(range(5)) and summary.traffic_type.tolist() == MODELS,
            'Expected one row for each of the five generators')
    require(summary.destination_port.tolist() == list(range(8000, 8005)), 'Unexpected ports')
    require(summary.transport.iloc[0] in ('TCP','UDP') and summary.transport.iloc[1:].tolist() == ['TCP','UDP','UDP','UDP'], 'Unexpected transports')
    require((summary.connected == 1).all(), 'Not all UEs connected')
    require((summary.tx_app_bytes > 0).all() and (summary.rx_app_bytes > 0).all(), 'Inactive generator')
    require((summary.rx_app_bytes <= summary.tx_app_bytes).all(), 'App RX exceeds TX')
    require((summary.ip_tx_packets >= summary.ip_rx_packets).all() and (summary.ip_rx_packets > 0).all(), 'Invalid IP counts')
    require((summary.ip_tx_packets-summary.ip_rx_packets == summary.ip_unreceived_packets).all(), 'IP counts disagree')
    require((summary.start_s < summary.source_stop_s).all() and (summary.source_stop_s < summary.end_s).all(), 'Invalid observation window')
    require(np.allclose(summary.app_rx_mbps, summary.rx_app_bytes*8/((summary.end_s-summary.start_s)*1e6)), 'Throughput inconsistent')
    require(not series.duplicated(['ue_id','time_s']).any(), 'Duplicate samples')
    require(set(series.ue_id) == set(range(5)), 'Missing/extra UE in time series')
    intervals = []
    for r in summary.itertuples():
        s = series[series.ue_id == r.ue_id].sort_values('time_s').copy()
        require((s.traffic_type == r.traffic_type).all(), 'Time-series model mismatch')
        require(np.isclose(s.time_s.iloc[-1], r.end_s), 'Missing final sample')
        require(s[['tx_app_bytes','rx_app_bytes']].iloc[-1].tolist() == [r.tx_app_bytes,r.rx_app_bytes], 'Final sample differs from summary')
        s['interval_s'] = s.time_s.diff()
        for side in ('tx','rx'):
            delta = s[f'{side}_app_bytes'].diff()
            require((delta.dropna() >= 0).all(), 'Counter decreased')
            s[f'{side}_kbps'] = delta*8/(s.interval_s*1000)
        intervals.append(s)
    rates = pd.concat(intervals, ignore_index=True)
    require(len(pages)>0 and pages.page_id.tolist()==list(range(1,len(pages)+1)), 'Missing page records')
    require((pages.main_object_bytes+pages.embedded_bytes==pages.page_bytes).all(), 'Page size mismatch')
    require(pages.main_object_bytes.between(10000,30000).all() and pages.embedded_objects.between(2,6).all(), 'Page size outside configured range')
    require(((pages.embedded_bytes>=2000*pages.embedded_objects)&(pages.embedded_bytes<=12000*pages.embedded_objects)).all(), 'Embedded size outside configured range')
    done = pages.send_complete_s.notna()
    require(done.any() and (pages.send_complete_s[done]>=pages.start_s[done]).all(), 'No valid completed bursts')
    require(pages.reading_pause_s[done].between(1,3).all(), 'Invalid reading pause')
    require(pages.loc[~done,'reading_pause_s'].isna().all(), 'Unexpected pause for unfinished burst')
    require(np.allclose(pages.start_s.iloc[1:], (pages.send_complete_s+pages.reading_pause_s).iloc[:-1], atol=1e-8), 'Page schedule inconsistent')
    pages['source_burst_complete'] = done
    # Fixed 1000-byte writes round nominal page targets up. Not receiver completion.
    pages['rounded_target_bytes'] = ((pages.page_bytes+999)//1000)*1000
    stats = xml_flows(folder)
    capture = Counter(); cap_bytes = Counter(); payload_bytes = Counter(); flags_count = Counter()
    for _, frame in packets(folder/'remote-host.pcap'):
        k, size, payload, flags = decode(frame)
        capture[k]+=1; cap_bytes[k]+=size; payload_bytes[k]+=payload
        if k[2]==6 and flags&2:
            flags_count[k, 'SYN_ACK' if flags&16 else 'SYN']+=1
    pcap_rows=[]
    for k in sorted(set(stats)|set(capture)):
        ue, d = direction(k)
        if d not in ('DL','UL'):
            continue
        s=stats.get(k); side='tx' if d=='DL' else 'rx'
        expected=int(s[side+'Packets']) if s else None
        expected_bytes=int(s[side+'Bytes']) if s else None
        pcap_rows.append(dict(ue_id=ue,direction=d,protocol=k[2],source_ip=k[0],destination_ip=k[1],source_port=k[3],destination_port=k[4],capture_packets=capture[k],capture_ip_bytes=cap_bytes[k],capture_payload_bytes=payload_bytes[k],xml_packets=expected,xml_ip_bytes=expected_bytes,match=(capture[k]==expected and cap_bytes[k]==expected_bytes),syn=flags_count[k,'SYN'],syn_ack=flags_count[k,'SYN_ACK']))
    pcap=pd.DataFrame(pcap_rows)
    for r in summary.itertuples():
        matches=[s for k,s in stats.items() if direction(k)==(r.ue_id,'DL') and k[4]==r.destination_port and k[2]==(6 if r.transport=='TCP' else 17)]
        tx=sum(int(s['txPackets']) for s in matches); rx=sum(int(s['rxPackets']) for s in matches)
        require((tx,rx)==(r.ip_tx_packets,r.ip_rx_packets), f'XML counts differ for UE {r.ue_id}')
        require(np.isclose(sum(xml_time_ms(s['delaySum']) for s in matches)/rx,r.mean_ip_delay_ms), f'XML delay differs for UE {r.ue_id}')
    summary['app_rx_to_tx_percent']=100*summary.rx_app_bytes/summary.tx_app_bytes
    summary['ip_unreceived_percent']=100*summary.ip_unreceived_packets/summary.ip_tx_packets
    summary['app_rx_kbps']=summary.app_rx_mbps*1000
    summary.to_csv(folder/'traffic-analysis-summary.csv',index=False)
    rates.to_csv(folder/'traffic-interval-rates.csv',index=False)
    pages.to_csv(folder/'web-burst-analysis.csv',index=False)
    pcap.to_csv(folder/'traffic-pcap-crosscheck.csv',index=False)
    plot=folder/'plots'; plot.mkdir(exist_ok=True)
    labels=[s.removeprefix('NGMN_') for s in MODELS]; x=np.arange(5)
    fig,ax=plt.subplots(figsize=(8,4)); ax.bar(x-.18,summary.tx_app_bytes/1000,.36,label='Submitted'); ax.bar(x+.18,summary.rx_app_bytes/1000,.36,label='Received'); ax.set(xticks=x,xticklabels=labels,ylabel='Application bytes (kB)',title='Traffic-generator application totals'); ax.legend(); save(fig,plot,'traffic_application_bytes')
    for column,ylabel,name in [('app_rx_kbps','Received application throughput (kbps)','traffic_throughput'),('mean_ip_delay_ms','Mean received IP packet delay (ms)','traffic_delay'),('ip_unreceived_percent','Unreceived IP packets (%)','traffic_unreceived')]:
        fig,ax=plt.subplots(figsize=(8,4)); ax.bar(labels,summary[column]); ax.set(ylabel=ylabel); ax.grid(axis='y',alpha=.2); save(fig,plot,name)
    fig,axes=plt.subplots(5,1,figsize=(10,9),sharex=True)
    for i,ax in enumerate(axes):
        s=rates[rates.ue_id==i]; ax.step(s.time_s,s.rx_kbps,where='pre',label='RX'); ax.step(s.time_s,s.tx_kbps,where='pre',alpha=.5,label='TX'); ax.set_ylabel(labels[i]+'\nkbps'); ax.grid(alpha=.2)
    axes[0].legend(); axes[-1].set_xlabel('Simulation time (s)'); fig.tight_layout(); save(fig,plot,'traffic_timeseries')
    fig,ax=plt.subplots(figsize=(9,4));
    for r in pages.itertuples():
        if r.source_burst_complete:
            ax.barh(r.page_id,r.send_complete_s-r.start_s,left=r.start_s,color='tab:blue'); ax.barh(r.page_id,r.reading_pause_s,left=r.send_complete_s,color='0.8')
        else:
            ax.barh(r.page_id,summary.source_stop_s.iloc[0]-r.start_s,left=r.start_s,color='tab:orange',alpha=.35,hatch='//')
    ax.set(xlabel='Simulation time (s)',ylabel='Page ID',yticks=pages.page_id,title='Web source bursts and reading pauses (not page reception)'); ax.invert_yaxis(); save(fig,plot,'web_burst_timeline')
    print('\n=== Generator results ===\n'+summary[['traffic_type','tx_app_bytes','rx_app_bytes','app_rx_kbps','app_rx_to_tx_percent','ip_unreceived_percent','mean_ip_delay_ms']].to_string(index=False,float_format=lambda x:f'{x:.3f}'))
    print(f'\nWeb pages: {len(pages)}; completed source bursts: {done.sum()}; nominal total: {pages.page_bytes.sum()} bytes; completed nominal total: {pages.loc[done,"page_bytes"].sum()} bytes')
    print(f'PCAP: {sum(capture.values())} records; {len(pcap)} remote-host flow tuples; mismatches: {(~pcap.match).sum()}')
    if not pcap.match.all():
        print(pcap.loc[~pcap.match].to_string(index=False))
    print(f'Results saved to: {folder}')
    print('TX means submitted bytes; TCP byte gaps are not packet-loss estimates. IP delay includes TCP control packets. Throughput includes the drain interval. Different workloads, UEs and startup times; descriptive comparison only.')
    require(pcap.match.all(), 'PCAP/XML differences require investigation')
    print('PASS: all five generators and PCAP/XML consistency verified.')


if __name__=='__main__':
    main()
