#!/usr/bin/env python3
"""Compare single- and triple-sector REM deployments and sector connectivity."""
import argparse
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Wedge
import numpy as np
import pandas as pd

WORKSPACE = Path(__file__).resolve().parents[2]
KEYS = ['x_m', 'y_m', 'z_m']
METRICS = {'snr_db': 'SNR (dB)', 'sinr_db': 'SINR (dB)',
           'ipsd_dbm': 'IPSD (dBm)'}
COLORS = {0: '#377eb8', 1: '#26966c', 2: '#d88735'}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def load_rem(folder, n_gnb, n_ue):
    c = pd.read_csv(folder / 'rem-config.csv')
    require(len(c) == 1, f'{folder}: expected one configuration')
    c = c.iloc[0]
    d = pd.read_csv(folder / 'rem-samples.csv')[KEYS + list(METRICS)]
    p = pd.read_csv(folder / 'rem-positions.csv')
    require(np.isfinite(d.to_numpy()).all(), f'{folder}: nonfinite samples')
    require(not d.duplicated(KEYS[:2]).any(), f'{folder}: duplicate coordinates')
    xs, ys = (np.sort(d[k].unique()) for k in KEYS[:2])
    require(len(xs) == len(ys) == int(c.resolution)+1 and len(d) == len(xs)*len(ys),
            f'{folder}: incomplete grid')
    require(np.allclose(d.z_m, c.height_m) and np.allclose(
        [xs[0], xs[-1], ys[0], ys[-1]], [c.x_min_m, c.x_max_m, c.y_min_m, c.y_max_m]),
        f'{folder}: grid disagrees with configuration')
    require(p.node_type.value_counts().to_dict() == {'gNB': n_gnb, 'UE': n_ue},
            f'{folder}: unexpected node counts')
    require(not p.duplicated(['node_type','node_index']).any() and
            np.isfinite(p[KEYS].to_numpy()).all(), f'{folder}: invalid node positions')
    return c, d, p


def save(fig, out, name):
    for ext in ('png', 'pdf'):
        fig.savefig(out / f'{name}.{ext}', dpi=300)
    plt.close(fig)
    print(f'Saved: {name}.png and .pdf')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--results-dir', type=Path, default=WORKSPACE/'results')
    root = ap.parse_args().results_dir.resolve()
    c0,d0,p0 = load_rem(root/'rem-test',7,5)
    c1,d1,p1 = load_rem(root/'sector-rem',21,21)
    fields = ['bwp','resolution','iterations','height_m','x_min_m','x_max_m',
              'y_min_m','y_max_m','frequency_hz','bandwidth_hz']
    pd.testing.assert_series_equal(c0[fields], c1[fields], check_dtype=False)
    for field, expected in [('channel_condition','Default'), ('obstacles_enabled',0),
                            ('rng_seed',1),('rng_run',1)]:
        require(c1[field] == expected, f'Unexpected sector REM {field}')
        if field in c0.index:
            require(c0[field] == expected, f'Unexpected reference REM {field}')
        else:
            print(f'Reference REM lacks {field}; assumed historical default {expected}.')
    require(np.isclose(c0.tx_power_per_bwp_dbm,c1.tx_power_per_bwp_dbm+10*np.log10(3),atol=1e-5),
            'Nominal per-site BWP power differs')
    paired = d0.merge(d1,on=KEYS,how='outer',suffixes=('_single','_triple'),
                      validate='one_to_one',indicator=True)
    require((paired._merge=='both').all(),'REM coordinates differ')
    paired = paired.drop(columns='_merge').sort_values(['y_m','x_m'])
    layout = pd.read_csv(root/'sector-test'/'sector-layout.csv').sort_values('ue_id').reset_index(drop=True)
    rem_layout = pd.read_csv(root/'sector-rem'/'sector-layout.csv').sort_values('ue_id').reset_index(drop=True)
    pd.testing.assert_frame_equal(layout,rem_layout)
    require(len(layout)==21 and layout.site_id.nunique()==7 and
            not layout.duplicated(['site_id','sector_id']).any() and
            set(layout.sector_id)=={0,1,2} and layout.cell_id.nunique()==21 and
            layout.ue_id.nunique()==21 and layout.gnb_index.nunique()==21, 'Invalid sector layout')
    require(np.isfinite(layout.to_numpy()).all(),'Nonfinite layout values')
    require(np.allclose(layout.bearing_deg, layout.sector_id*120+30),'Unexpected sector bearings')
    require(np.allclose(layout.bwp_tx_dbm,c1.tx_power_per_bwp_dbm),'Sector power mismatch')
    require(np.allclose(layout.cell_tx_dbm,layout.bwp_tx_dbm+10*np.log10(2)) and
            np.allclose(layout.site_tx_dbm,layout.cell_tx_dbm+10*np.log10(3)), 'Power split mismatch')
    angle = np.deg2rad(layout.bearing_deg)
    require(np.allclose(layout.ue_x_m-layout.gnb_x_m,60*np.cos(angle),atol=1e-5) and
            np.allclose(layout.ue_y_m-layout.gnb_y_m,60*np.sin(angle),atol=1e-5), 'UEs not on planned bearings')
    for kind, idx, prefix in [('gNB','gnb_index','gnb'),('UE','ue_id','ue')]:
        a = layout.sort_values(idx)
        b = p1[p1.node_type==kind].sort_values('node_index')
        require(np.array_equal(a[idx],b.node_index) and np.allclose(
            a[[f'{prefix}_{k}' for k in KEYS]],b[KEYS],atol=1e-5), 'REM positions disagree with layout')
    attachments = pd.read_csv(root/'sector-test'/'sector-attachments.csv')
    data = layout.merge(attachments,on=['ue_id','site_id','sector_id'],validate='one_to_one')
    require(len(attachments)==len(data)==21 and (data.cell_id==data.expected_cell_id).all() and
            (data.actual_cell_id==data.expected_cell_id).all() and (data.connected==1).all() and
            (data.matched_cell==1).all(), 'Not all intended sectors connected')
    require((data.tx_packets==50).all() and (data.rx_packets>0).all() and
            (data.rx_packets<=data.tx_packets).all(), 'Invalid packet counts or no delivery')
    data['delivery_percent']=100*data.rx_packets/data.tx_packets
    out = root/'sector-overview'; plots=out/'plots'; plots.mkdir(parents=True,exist_ok=True)
    data.to_csv(out/'sector-connectivity.csv',index=False)
    for key in ('bearing_deg','site_id'):
        g=data.groupby(key).agg(sectors=('cell_id','size'),tx_packets=('tx_packets','sum'),rx_packets=('rx_packets','sum')).reset_index()
        g['delivery_percent']=100*g.rx_packets/g.tx_packets
        g.to_csv(out/f'sector-by-{key}.csv',index=False)
        print(f'\n=== Delivery by {key} ===\n{g.to_string(index=False,float_format=lambda x:f"{x:.3f}")}')
    print(f'\nTotal: {data.rx_packets.sum()}/{data.tx_packets.sum()} received ({100*data.rx_packets.sum()/data.tx_packets.sum():.3f}%)')
    xs,ys=(np.sort(paired[k].unique()) for k in KEYS[:2])
    def decorate(ax, triple, label=True):
        if triple:
            for site,g in layout.groupby('site_id'):
                x,y=g.gnb_x_m.mean(),g.gnb_y_m.mean()
                for r in g.itertuples():
                    ax.add_patch(Wedge((x,y),50,r.bearing_deg-60,r.bearing_deg+60,
                        facecolor=COLORS[r.sector_id],edgecolor='white',alpha=.65,lw=.7,zorder=4))
                ax.scatter(x,y,c='white',edgecolors='black',s=30,zorder=5)
                if label: ax.annotate(f'Site {site}',(x,y),xytext=(0,-12),textcoords='offset points',ha='center',fontsize=8,bbox=dict(facecolor='white',alpha=.85,edgecolor='none',pad=1),zorder=6)
            ax.scatter(layout.ue_x_m,layout.ue_y_m,c='orange',edgecolors='black',s=20,zorder=5,label='UE')
        else:
            for kind,marker,color in [('gNB','^','white'),('UE','o','orange')]:
                n=p0[p0.node_type==kind]
                ax.scatter(n.x_m,n.y_m,c=color,marker=marker,edgecolors='black',s=30,zorder=4,label=kind)
        ax.set(xlabel='x (m)',ylabel='y (m)',aspect='equal',xlim=(xs[0],xs[-1]),ylim=(ys[0],ys[-1]))
    stats=[]; thresholds=[]
    for metric,unit in METRICS.items():
        a,b=(paired[f'{metric}_{s}'] for s in ('single','triple'))
        paired[f'{metric}_change_db']=b-a
        for name,v in [('Single',a),('Triple',b)]:
            stats.append(dict(metric=metric,deployment=name,samples=len(v),minimum=v.min(),p05=v.quantile(.05),median=v.median(),mean=v.mean(),p95=v.quantile(.95),maximum=v.max()))
        if metric=='sinr_db':
            for t in (-5,0,5,10):
                f0=100*(a>=t).mean(); f1=100*(b>=t).mean()
                thresholds.append(dict(threshold_db=t,single_percent=f0,triple_percent=f1,change_pp=f1-f0))
        fig,axes=plt.subplots(1,2,figsize=(11,5.7),layout='constrained')
        for ax,s,title,v in zip(axes,('single','triple'),('Single sector — 7 cells','Three sectors — 21 cells'),(a,b)):
            grid=paired.pivot(index='y_m',columns='x_m',values=f'{metric}_{s}').reindex(index=ys,columns=xs)
            mesh=ax.pcolormesh(xs,ys,grid,shading='nearest',cmap='viridis',vmin=min(a.min(),b.min()),vmax=max(a.max(),b.max()))
            decorate(ax,s=='triple'); ax.set_title(title)
        fig.colorbar(mesh,ax=axes,label=unit,shrink=.8)
        fig.suptitle(f'{unit} — BWP 0, shared scale; sector wedges show orientation')
        save(fig,plots,f'sector_{metric}_comparison')
    paired.to_csv(out/'sector-paired-rem.csv',index=False)
    stats=pd.DataFrame(stats); stats.to_csv(out/'sector-rem-summary.csv',index=False)
    thresholds=pd.DataFrame(thresholds); thresholds.to_csv(out/'sector-sinr-thresholds.csv',index=False)
    fig,ax=plt.subplots(figsize=(8,8),layout='constrained'); decorate(ax,True)
    for r in data.itertuples():
        ax.annotate(f'{r.cell_id}: {r.rx_packets}/50',(r.ue_x_m,r.ue_y_m),xytext=(6,6),textcoords='offset points',fontsize=8,bbox=dict(facecolor='white',edgecolor='none',alpha=.9,pad=1))
    ax.set_title('Sector topology and UDP reception (cell ID: received/sent)')
    save(fig,plots,'sector_topology')
    fig,ax=plt.subplots(figsize=(10,4.5),layout='constrained')
    data=data.sort_values('cell_id')
    ax.bar(data.cell_id,data.delivery_percent,color=[COLORS[i] for i in data.sector_id]); ax.set(xticks=data.cell_id,ylim=(0,105),xlabel='Cell ID',ylabel='Packet delivery (%)',title='UDP packet delivery by sector'); ax.axhline(100,color='black',ls='--',lw=.8)
    save(fig,plots,'sector_packet_delivery')
    print('\n=== REM spatial statistics ===\n'+stats.to_string(index=False,float_format=lambda x:f'{x:.3f}'))
    print('\n=== SINR threshold sample fractions ===\n'+thresholds.to_string(index=False,float_format=lambda x:f'{x:.3f}'))
    print(f'\nResults saved to: {out}')
    print('Descriptive deployment comparison only: antennas, cell count, geometry and per-cell power differ.')
    print('One realization per point; threshold fractions are not service probabilities. IPSD is total received power.')


if __name__=='__main__':
    main()
