#!/usr/bin/env python3
"""Compare matched building-aware REMs without interpolating spatial samples."""
import argparse
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from matplotlib.colors import TwoSlopeNorm
import numpy as np
import pandas as pd

WORKSPACE = Path(__file__).resolve().parents[2]
KEYS = ['x_m', 'y_m', 'z_m']
METRICS = {'snr_db': ('SNR', 'dB'), 'sinr_db': ('SINR', 'dB'),
           'ipsd_dbm': ('IPSD (total received power)', 'dBm')}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load(folder, enabled):
    config = pd.read_csv(folder / 'rem-config.csv')
    require(len(config) == 1, f'{folder}: expected one configuration row')
    c = config.iloc[0]
    require(c.channel_condition == 'Buildings' and int(c.obstacles_enabled) == enabled,
            f'{folder}: unexpected channel condition or obstacle setting')
    data = pd.read_csv(folder / 'rem-samples.csv')[KEYS + list(METRICS)]
    require(np.isfinite(data.to_numpy()).all(), f'{folder}: nonfinite sample values')
    require(not data.duplicated(KEYS[:2]).any(), f'{folder}: duplicate grid coordinates')
    xs, ys = [np.sort(data[k].unique()) for k in KEYS[:2]]
    res = int(c.resolution)
    require(len(xs) == len(ys) == res + 1 and len(data) == len(xs)*len(ys),
            f'{folder}: incomplete or unexpected grid')
    require(np.allclose(data.z_m, c.height_m) and np.allclose(
        [xs[0], xs[-1], ys[0], ys[-1]], [c.x_min_m, c.x_max_m, c.y_min_m, c.y_max_m]),
        f'{folder}: grid does not match configuration')
    positions = pd.read_csv(folder / 'rem-positions.csv').sort_values(['node_type', 'node_index']).reset_index(drop=True)
    buildings = pd.read_csv(folder / 'obstacle-buildings.csv')
    require(len(buildings) == enabled, f'{folder}: unexpected building count')
    probes = pd.read_csv(folder / 'obstacle-link-probes.csv')
    require(len(probes) == 2 and set(probes.probe) == {'east', 'west'}, f'{folder}: invalid probe records')
    return c, data, positions, buildings, probes


def save(fig, plots, name):
    for ext in ('png', 'pdf'):
        fig.savefig(plots / f'{name}.{ext}', dpi=300)
    plt.close(fig)
    print(f'Saved: {name}.png and .pdf')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results-dir', type=Path, default=WORKSPACE / 'results')
    args = parser.parse_args()
    root = args.results_dir.resolve()
    c0, d0, p0, _, q0 = load(root / 'obstacle-final-0', 0)
    c1, d1, p1, buildings, q1 = load(root / 'obstacle-final-1', 1)
    pd.testing.assert_series_equal(c0.drop('obstacles_enabled'), c1.drop('obstacles_enabled'))
    pd.testing.assert_frame_equal(p0, p1)
    data = d0.merge(d1, on=KEYS, how='outer', suffixes=('_control', '_building'),
                    validate='one_to_one', indicator=True)
    require((data._merge == 'both').all(), 'Control and obstacle coordinates differ')
    data = data.drop(columns='_merge').sort_values(['y_m', 'x_m']).reset_index(drop=True)
    b = buildings.iloc[0]
    require(b.x_min_m < b.x_max_m and b.y_min_m < b.y_max_m and b.z_min_m < b.z_max_m,
            'Invalid building bounds')
    data['inside_building'] = (data.x_m.between(b.x_min_m, b.x_max_m) &
                               data.y_m.between(b.y_min_m, b.y_max_m) &
                               data.z_m.between(b.z_min_m, b.z_max_m))
    probes = q0.merge(q1, on=['probe', 'gnb_id', *KEYS, 'frequency_hz'],
                      suffixes=('_control', '_building'), validate='one_to_one')
    require(len(probes) == 2, 'Probe coordinates or frequencies differ')
    probes['additional_pathloss_db'] = probes.pathloss_db_building - probes.pathloss_db_control
    require(np.isfinite(probes.additional_pathloss_db).all(), 'Invalid probe path loss')
    out = root / 'obstacle-overview'
    plots = out / 'plots'
    plots.mkdir(parents=True, exist_ok=True)
    xs, ys = [np.sort(data[k].unique()) for k in KEYS[:2]]

    def mesh(ax, col, **kwargs):
        grid = data.pivot(index='y_m', columns='x_m', values=col).reindex(index=ys, columns=xs)
        return ax.pcolormesh(xs, ys, grid.to_numpy(), shading='nearest', **kwargs)

    def decorate(ax, outline=True, reference=False):
        for kind, marker, color in [('gNB', '^', 'white'), ('UE', 'o', 'orange')]:
            n = p0[p0.node_type == kind]
            ax.scatter(n.x_m, n.y_m, marker=marker, c=color, edgecolors='black', s=32,
                       linewidths=.6, zorder=3, label=kind)
        if outline:
            ax.add_patch(Rectangle((b.x_min_m, b.y_min_m), b.x_max_m-b.x_min_m,
                b.y_max_m-b.y_min_m, fill=False, edgecolor='black', linewidth=1.6,
                linestyle='--' if reference else '-', zorder=4,
                label='Future building footprint' if reference else 'Building footprint'))
        ax.set(xlabel='x (m)', ylabel='y (m)', aspect='equal',
               xlim=(c0.x_min_m, c0.x_max_m), ylim=(c0.y_min_m, c0.y_max_m))

    rows, coverage, extrema = [], [], []
    for metric, (label, unit) in METRICS.items():
        a, z, delta = metric+'_control', metric+'_building', metric+'_delta_db'
        data[delta] = data[z] - data[a]
        lo, hi = min(data[a].min(), data[z].min()), max(data[a].max(), data[z].max())
        if lo == hi:
            lo, hi = lo-.5, hi+.5
        fig, axes = plt.subplots(1, 2, figsize=(11, 5.5), constrained_layout=True)
        for ax, col, title, ref in zip(axes, [a, z], ['Without building', 'With building'], [True, False]):
            im = mesh(ax, col, cmap='viridis', vmin=lo, vmax=hi)
            decorate(ax, reference=ref)
            ax.set_title(title)
            ax.legend(loc='lower left', fontsize=7)
        fig.colorbar(im, ax=axes, label=f'{label} ({unit})', shrink=.85)
        fig.suptitle(f'{label} — matched BWP {int(c0.bwp)} REMs (common scale)')
        save(fig, plots, 'obstacle_'+metric+'_comparison')
        limit = max(float(data[delta].abs().max()), .01)
        fig, ax = plt.subplots(figsize=(7, 6), constrained_layout=True)
        im = mesh(ax, delta, cmap='RdBu', norm=TwoSlopeNorm(vmin=-limit, vcenter=0, vmax=limit))
        decorate(ax)
        ax.legend(loc='lower left', fontsize=8)
        fig.colorbar(im, ax=ax, label='Building minus control (dB)', shrink=.85)
        ax.set_title(f'{label} change — BWP {int(c0.bwp)}')
        save(fig, plots, 'obstacle_'+metric+'_difference')
        for name, group in [('all', data), ('inside_building', data[data.inside_building]),
                            ('outdoor', data[~data.inside_building])]:
            if group.empty:
                continue
            diff = group[delta]
            rows.append(dict(metric=metric, region=name, samples=len(group),
                control_mean=group[a].mean(), building_mean=group[z].mean(),
                mean_change_db=diff.mean(), median_change_db=diff.median(),
                p05_change_db=diff.quantile(.05), p95_change_db=diff.quantile(.95),
                min_change_db=diff.min(), max_change_db=diff.max(),
                samples_decreased_ge3db=int((diff <= -3).sum()),
                samples_increased_ge3db=int((diff >= 3).sum())))
            for kind, idx in [('largest_decrease', diff.idxmin()), ('largest_increase', diff.idxmax())]:
                r = data.loc[idx]
                extrema.append(dict(metric=metric, region=name, extremum=kind,
                    x_m=r.x_m, y_m=r.y_m, z_m=r.z_m, inside_building=r.inside_building,
                    control=r[a], building=r[z], change_db=r[delta]))
            if metric == 'sinr_db':
                for threshold in (-5, 0, 5, 10):
                    before, after = 100*(group[a] >= threshold).mean(), 100*(group[z] >= threshold).mean()
                    coverage.append(dict(region=name, samples=len(group), threshold_db=threshold,
                                         control_percent=before, building_percent=after, change_pp=after-before))
    fig, ax = plt.subplots(figsize=(6, 4), constrained_layout=True)
    probes = probes.sort_values('probe')
    ax.bar(probes.probe, probes.additional_pathloss_db, color=['#b34c43', '#397f71'])
    ax.set(ylabel='Additional path loss (dB)', title='Direct-link UMa probes (no shadowing)')
    ax.bar_label(ax.containers[0], fmt='%.2f', padding=3)
    ax.set_ylim(min(0, probes.additional_pathloss_db.min()*1.1), max(1, probes.additional_pathloss_db.max()*1.18))
    save(fig, plots, 'obstacle_probe_attenuation')
    summary, coverage, extrema = pd.DataFrame(rows), pd.DataFrame(coverage), pd.DataFrame(extrema)
    for name, frame in [('obstacle-paired-samples', data), ('obstacle-spatial-summary', summary),
                        ('obstacle-sinr-thresholds', coverage), ('obstacle-spatial-extrema', extrema),
                        ('obstacle-probe-summary', probes)]:
        frame.to_csv(out / f'{name}.csv', index=False)
    fmt = lambda x: f'{x:.3f}'
    print(f'\nMatched spatial samples: {len(data)}; inside building: {data.inside_building.sum()}')
    print('\n=== Direct-link probes ===\n'+probes[['probe','condition_control','condition_building','additional_pathloss_db']].to_string(index=False,float_format=fmt))
    print('\n=== Paired spatial statistics ===\n'+summary.to_string(index=False,float_format=fmt))
    print('\n=== SINR threshold sample fractions (not service guarantees) ===\n'+coverage.to_string(index=False,float_format=fmt))
    print('\n=== Largest changes at matched coordinates ===\n'+extrema[extrema.region == 'all'].to_string(index=False,float_format=fmt))
    print(f'\nResults saved to: {out}')
    print('One channel realization per point; differences include modeled fading/interference changes.')
    print('IPSD is total received power, not RSRP. Grid fractions are not service probabilities.')
    print('No spatial interpolation; indoor/ outdoor classified by the building geometry at receiver height.')


if __name__ == '__main__':
    main()
