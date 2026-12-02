#!/usr/bin/env python3
"""Summarize initial RRC random access and control-message trace observations."""
import argparse
from pathlib import Path
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

WORKSPACE = Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('results_dir', nargs='?', type=Path,
                    default=WORKSPACE / 'results' / 'access-test')
args = parser.parse_args()
results = args.results_dir.resolve()
plots = results / 'plots'
plots.mkdir(parents=True, exist_ok=True)

events = pd.read_csv(results / 'random-access-events.csv')
required = {'time_s', 'ue_id', 'imsi', 'cell_id', 'rnti', 'event'}
if not required.issubset(events.columns) or events.empty:
    raise ValueError('Missing or empty random access measurements')
if events[['time_s', 'ue_id', 'imsi', 'cell_id', 'rnti']].isna().any().any():
    raise ValueError('Incomplete random access records')
events = events.sort_values('time_s', kind='stable')
rows = []
for ue_id, group in events.groupby('ue_id', sort=True):
    # First initial-access success, paired with the latest preceding start
    # not already terminated by a failure. Later handovers are not included.
    start = None
    success = None
    failures = 0
    attempts = 0
    for event in group.itertuples(index=False):
        if event.event == 'random_access_start':
            start = event.time_s
            attempts += 1
        elif event.event in ('random_access_error', 'random_access_failure'):
            failures += 1
            start = None
        elif event.event == 'random_access_success':
            success = event
            break
    established = group[group.event == 'connection_established']
    if success is not None:
        established = established[established.time_s >= success.time_s]
    else:
        established = established.iloc[0:0]
    rows.append(dict(ue_id=ue_id, imsi=group.imsi.iloc[0],
                     cell_id=success.cell_id if success is not None else group.cell_id.iloc[0],
                     rnti=success.rnti if success is not None else None,
                     attempts_before_first_success=attempts,
                     failures_before_first_success=failures,
                     access_start_ms=start * 1000 if start is not None else None,
                     access_success_ms=success.time_s * 1000 if success is not None else None,
                     access_duration_ms=(success.time_s - start) * 1000
                     if success is not None and start is not None else None,
                     connection_established_ms=established.time_s.iloc[0] * 1000
                     if not established.empty else None))
summary = pd.DataFrame(rows)
summary.to_csv(results / 'random-access-summary.csv', index=False)
print('\n=== Initial random access (ms) ===\n')
print(summary.to_string(index=False))
print(f'\nSuccessful UEs: {summary.access_success_ms.notna().sum()}/{len(summary)} observed UEs')
if summary.access_duration_ms.isna().any():
    print('Warning: at least one UE lacks a matched start/success pair.')

# Parse only the timestamp and final message-type token. Entity is a
# multi-word field and MAC headers can differ from their record layout.
expected = {
    f'{direction}{entity}{layer}CtrlMsgsTrace.txt': f'{entity} {layer.upper()} {"RX" if direction == "Rxed" else "TX"}'
    for direction in ('Rxed', 'Txed')
    for entity in ('Gnb', 'Ue')
    for layer in ('Mac', 'Phy')
}
records = []
for filename, interface in expected.items():
    path = results / filename
    if not path.is_file():
        print(f'Not present: {filename} (not assumed to be zero events)')
        continue
    with path.open() as file:
        for lineno, line in enumerate(file, 1):
            fields = line.split()
            if not fields or fields[0].lower() == 'time':
                continue
            try:
                timestamp = float(fields[0])
            except ValueError as exc:
                raise ValueError(f'{filename}:{lineno}: invalid timestamp') from exc
            if len(fields) < 3:
                raise ValueError(f'{filename}:{lineno}: incomplete trace row')
            records.append((filename, interface, timestamp, fields[-1]))
if not records:
    raise ValueError('No control-message records found')
ctrl = pd.DataFrame(records, columns=['trace_file', 'interface', 'time_s', 'message_type'])
counts = (ctrl.groupby(['trace_file', 'interface', 'message_type'])
          .size().rename('record_count').reset_index())
counts.to_csv(results / 'control-message-counts.csv', index=False)
print('\n=== Control-message trace counts (not unique air messages) ===\n')
pivot = counts.pivot_table(index='message_type', columns='interface',
                           values='record_count', aggfunc='sum', fill_value=0)
print(pivot.to_string())
print(f'\nTotal observed trace records: {len(ctrl)}')

plt.rcParams.update({'font.size': 10, 'axes.grid': True, 'axes.axisbelow': True,
                     'grid.alpha': .25, 'figure.dpi': 120})
def save(fig, name):
    fig.tight_layout()
    for ext in ('png', 'pdf'):
        fig.savefig(plots / f'{name}.{ext}', dpi=300, bbox_inches='tight')
    plt.close(fig)
    print(f'Saved: {name}.png and .pdf')

fig, ax = plt.subplots(figsize=(8, 4.5))
valid = summary.dropna(subset=['access_start_ms', 'access_success_ms'])
if not valid.empty:
    ax.barh(valid.ue_id, valid.access_duration_ms, left=valid.access_start_ms,
            label='Random access procedure')
    ax.scatter(valid.access_success_ms, valid.ue_id, marker='o', label='Success', zorder=3)
ax.set_yticks(summary.ue_id, [f'UE {i}' for i in summary.ue_id])
ax.invert_yaxis()
ax.set(xlabel='Simulation time (ms)', title='Initial random access timeline')
if not valid.empty:
    ax.legend()
save(fig, 'random_access_timeline')

fig, ax = plt.subplots(figsize=(8, 4.5))
ax.bar(valid.ue_id, valid.access_duration_ms)
ax.set_xticks(summary.ue_id, [f'UE {i}' for i in summary.ue_id])
ax.set(ylabel='Duration (ms)', title='Initial random access duration per UE')
save(fig, 'random_access_duration')

ax = pivot.plot.bar(figsize=(12, 6), stacked=True)
ax.set(title='Control-message observations by interface', xlabel='Message type',
       ylabel='Trace records (not unique messages)')
ax.legend(title='Trace interface', fontsize=8)
ax.tick_params(axis='x', labelrotation=35)
save(ax.figure, 'control_message_counts')
print(f'\nResults saved to: {results}')
