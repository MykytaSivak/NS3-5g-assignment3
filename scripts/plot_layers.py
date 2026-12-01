
#!/usr/bin/env python3

from pathlib import Path
import argparse

import numpy as np
import pandas as pd

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt


# =====================================================
# Configuration
# =====================================================

WORKSPACE = Path(__file__).resolve().parents[2]

parser = argparse.ArgumentParser(
    description="Compare application, RLC and MAC throughput"
)

parser.add_argument(
    "results_dir",
    nargs="?",
    type=Path,
    default=WORKSPACE / "results" / "mixed-layer-test",
)

args = parser.parse_args()

RESULTS = args.results_dir.resolve()
PLOTS = RESULTS / "plots"

PLOTS.mkdir(parents=True, exist_ok=True)

START_TIME = 0.5

# Valid only for our stationary five-UE experiment
CELL_TO_UE = {
    1: 0,
    2: 1,
    3: 2,
    4: 3,
    5: 4,
}


# =====================================================
# Load application measurements
# =====================================================

app = pd.read_csv(
    RESULTS / "application-throughput.csv"
)

if app["duration_s"].nunique() != 1:
    raise ValueError("Inconsistent observation durations")

duration = float(app["duration_s"].iloc[0])
END_TIME = START_TIME + duration


# =====================================================
# Load MAC scheduling measurements
# =====================================================

mac_records = []

with open(RESULTS / "NrDlMacStats.txt") as file:
    next(file)

    for line_number, line in enumerate(file, start=2):
        fields = line.split()

        if not fields:
            continue

        if len(fields) not in (13, 15):
            raise ValueError(
                f"Unexpected MAC format on line {line_number}"
            )

        # Only use fields with identifiable positions.
        # Avoid ambiguous HARQ, NDI, RV and MCS columns.
        mac_records.append({
            "time_s": float(fields[0]),
            "cell_id": int(fields[1]),
            "bwp_id": int(fields[2]),
            "rnti": int(fields[4]),
            "tb_bytes": int(fields[-1]),
        })

mac = pd.DataFrame(mac_records)


# =====================================================
# Load RLC measurements
# =====================================================

rlc_rx = pd.read_csv(
    RESULTS / "NrDlRxRlcStats.txt",
    sep=r"\s+",
)

rlc_tx = pd.read_csv(
    RESULTS / "NrDlTxRlcStats.txt",
    sep=r"\s+",
)

rlc_columns = {
    "time(s)": "time_s",
    "cellId": "cell_id",
    "packetSize": "pdu_bytes",
    "delay(s)": "delay_s",
}

rlc_rx = rlc_rx.rename(columns=rlc_columns)
rlc_tx = rlc_tx.rename(columns=rlc_columns)


# =====================================================
# Apply common observation window and UE mapping
# =====================================================

def prepare_trace(data):
    data = data[
        (data["time_s"] >= START_TIME)
        & (data["time_s"] < END_TIME)
    ].copy()

    data["ue_id"] = data["cell_id"].map(CELL_TO_UE)

    if data["ue_id"].isna().any():
        raise ValueError(
            "Unexpected cell ID in stationary experiment"
        )

    # Reject ambiguous mappings with multiple RNTIs per cell
    rnti_counts = data.groupby("cell_id")["rnti"].nunique()

    if (rnti_counts > 1).any():
        raise ValueError(
            "Multiple RNTIs per cell; UE mapping is ambiguous"
        )

    return data


mac = prepare_trace(mac)
rlc_rx = prepare_trace(rlc_rx)
rlc_tx = prepare_trace(rlc_tx)


# =====================================================
# Calculate throughput
# =====================================================

summary = app[
    ["ue_id", "traffic_type", "rx_bytes"]
].copy()

summary = summary.rename(columns={
    "rx_bytes": "application_rx_bytes",
})

summary = summary.set_index("ue_id")

summary["mac_scheduled_bytes"] = (
    mac.groupby("ue_id")["tb_bytes"].sum()
)

summary["rlc_rx_bytes"] = (
    rlc_rx.groupby("ue_id")["pdu_bytes"].sum()
)

summary["rlc_tx_bytes"] = (
    rlc_tx.groupby("ue_id")["pdu_bytes"].sum()
)

summary = summary.fillna(0)

measurements = {
    "application": "application_rx_bytes",
    "rlc_rx": "rlc_rx_bytes",
    "rlc_tx": "rlc_tx_bytes",
    "mac_scheduled": "mac_scheduled_bytes",
}

for layer, column in measurements.items():
    summary[f"{layer}_mbps"] = (
        summary[column] * 8.0 / duration / 1e6
    )

summary["duration_s"] = duration

summary.to_csv(
    RESULTS / "layer-throughput-summary.csv"
)

print("\n=== Cross-layer throughput (Mbps) ===\n")

print(summary[[
    "traffic_type",
    "application_mbps",
    "rlc_rx_mbps",
    "rlc_tx_mbps",
    "mac_scheduled_mbps",
]].to_string())


# =====================================================
# Analyze scheduled traffic by BWP
# =====================================================

bwp = mac.groupby(
    ["ue_id", "bwp_id"]
)["tb_bytes"].sum().unstack(fill_value=0)

bwp = bwp.reindex(
    index=summary.index,
    columns=[0, 1],
    fill_value=0,
)

bwp = bwp * 8.0 / duration / 1e6

bwp.columns = ["bwp0_mbps", "bwp1_mbps"]

bwp.to_csv(
    RESULTS / "bwp-scheduling-summary.csv"
)

print("\n=== MAC scheduled throughput by BWP (Mbps) ===\n")
print(bwp.to_string())

print("\n=== RLC received bytes by logical channel ===\n")

print(
    rlc_rx.groupby(
        ["ue_id", "lcid"]
    )["pdu_bytes"].sum().to_string()
)


# =====================================================
# Plotting configuration
# =====================================================

plt.rcParams.update({
    "figure.figsize": (10, 6),
    "figure.dpi": 120,
    "font.size": 11,
    "axes.grid": True,
    "axes.axisbelow": True,
    "grid.alpha": 0.25,
})


def save_plot(filename):
    plt.tight_layout()
    plt.savefig(PLOTS / filename, dpi=300)
    plt.close()

    print(f"Saved: {filename}")


# =====================================================
# Plot 1: Cross-layer throughput comparison
# =====================================================

x = np.arange(len(summary))
width = 0.25

plt.figure()

plt.bar(
    x - width,
    summary["application_mbps"] * 1000,
    width,
    label="Application RX",
)

plt.bar(
    x,
    summary["rlc_rx_mbps"] * 1000,
    width,
    label="RLC RX",
)

plt.bar(
    x + width,
    summary["mac_scheduled_mbps"] * 1000,
    width,
    label="MAC scheduled",
)

plt.xticks(
    x,
    [
        f"UE {i}\n{traffic}"
        for i, traffic in zip(
            summary.index,
            summary["traffic_type"],
        )
    ],
)

plt.ylabel("Throughput (kbps)")
plt.title("Downlink throughput across protocol layers")
plt.legend()

save_plot("layer_throughput.png")


# =====================================================
# Plot 2: Scheduled throughput by bandwidth part
# =====================================================

plt.figure()

plt.bar(
    x - 0.175,
    bwp["bwp0_mbps"] * 1000,
    0.35,
    label="BWP 0",
)

plt.bar(
    x + 0.175,
    bwp["bwp1_mbps"] * 1000,
    0.35,
    label="BWP 1",
)

plt.xticks(
    x,
    [f"UE {i}" for i in summary.index],
)

plt.ylabel("Scheduled throughput (kbps)")
plt.title("Downlink MAC scheduling by bandwidth part")
plt.legend()

save_plot("bwp_scheduling.png")


# =====================================================
# Plot 3: RLC transmission and reception
# =====================================================

plt.figure()

plt.bar(
    x - 0.175,
    summary["rlc_tx_mbps"] * 1000,
    0.35,
    label="RLC TX",
)

plt.bar(
    x + 0.175,
    summary["rlc_rx_mbps"] * 1000,
    0.35,
    label="RLC RX",
)

plt.xticks(
    x,
    [f"UE {i}" for i in summary.index],
)

plt.ylabel("Throughput (kbps)")
plt.title("Downlink RLC transmission and reception")
plt.legend()

save_plot("rlc_throughput.png")

print(f"\nObservation duration: {duration} s")
print(f"Results saved to: {RESULTS}")
