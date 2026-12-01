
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
    description="Visualize moving UE radio measurements"
)

parser.add_argument(
    "results_dir",
    nargs="?",
    type=Path,
    default=WORKSPACE / "results" / "assignment3",
    help="Directory containing simulation CSV files",
)

args = parser.parse_args()

RESULTS = args.results_dir.resolve()
PLOTS = RESULTS / "plots"

PLOTS.mkdir(parents=True, exist_ok=True)

plt.rcParams.update({
    "figure.figsize": (10, 6),
    "figure.dpi": 120,
    "font.size": 11,
    "axes.grid": True,
    "grid.alpha": 0.25,
})


# =====================================================
# Load simulation measurements
# =====================================================

cells = pd.read_csv(RESULTS / "mobility-cells.csv")
rsrp = pd.read_csv(RESULTS / "mobility-rsrp.csv")
sinr = pd.read_csv(RESULTS / "mobility-sinr.csv")

print(f"Base stations: {len(cells)}")
print(f"RSRP measurements: {len(rsrp)}")
print(f"SINR measurements: {len(sinr)}")

print("\nSINR measurements per BWP and channel:")
print(sinr.groupby(["bwp_id", "channel"]).size())


# =====================================================
# Calculate UE-to-gNodeB distance
# =====================================================

def add_distance(data):
    coordinates = cells[
        ["cell_id", "x_m", "y_m", "z_m"]
    ].rename(columns={
        "x_m": "gnb_x",
        "y_m": "gnb_y",
        "z_m": "gnb_z",
    })

    data = data.merge(
        coordinates,
        on="cell_id",
        how="left",
        validate="many_to_one",
    )

    if data["gnb_x"].isna().any():
        raise ValueError("Unknown cell ID in radio measurements")

    data["distance_m"] = np.sqrt(
        (data["x_m"] - data["gnb_x"]) ** 2
        + (data["y_m"] - data["gnb_y"]) ** 2
        + (data["z_m"] - data["gnb_z"]) ** 2
    )

    return data


rsrp = add_distance(rsrp)
sinr = add_distance(sinr)

# Exclude SINR samples without an assigned RNTI
sinr = sinr[sinr["rnti"] != 0].copy()

# Extract serving-cell RSRP measurements
serving = rsrp[rsrp["serving"] == 1].copy()


# =====================================================
# Common plotting functions
# =====================================================

def save_plot(filename):
    plt.tight_layout()
    plt.savefig(PLOTS / filename, dpi=300)
    plt.close()

    print(f"Saved: {filename}")


def add_legend():
    handles, labels = plt.gca().get_legend_handles_labels()

    if handles:
        plt.legend()


# =====================================================
# Plot 1: RSRP versus time
# =====================================================

plt.figure()

for (cell_id, bwp_id), data in rsrp.groupby(
    ["cell_id", "bwp_id"]
):
    data = data.sort_values("time_s")

    plt.plot(
        data["time_s"],
        data["rsrp_dbm"],
        label=f"Cell {cell_id}, BWP {bwp_id}",
        linewidth=1.2,
        marker=".",
        markersize=3,
    )

plt.xlabel("Simulation time (s)")
plt.ylabel("RSRP (dBm)")
plt.title("UE 4 - Reference signal received power")
add_legend()

save_plot("rsrp_vs_time.png")


# =====================================================
# Plot 2: Serving-cell RSRP versus distance
# =====================================================

plt.figure()

for (cell_id, bwp_id), data in serving.groupby(
    ["cell_id", "bwp_id"]
):
    plt.scatter(
        data["distance_m"],
        data["rsrp_dbm"],
        s=15,
        alpha=0.7,
        label=f"Cell {cell_id}, BWP {bwp_id}",
    )

plt.xlabel("Distance to serving gNodeB (m)")
plt.ylabel("RSRP (dBm)")
plt.title("UE 4 - Serving-cell RSRP versus distance")
add_legend()

save_plot("rsrp_vs_distance.png")


# =====================================================
# Plot 3: SINR versus time
# =====================================================

plt.figure()

for (cell_id, bwp_id, channel), data in sinr.groupby(
    ["cell_id", "bwp_id", "channel"]
):
    plt.scatter(
        data["time_s"],
        data["sinr_db"],
        s=5,
        alpha=0.5,
        label=f"Cell {cell_id}, BWP {bwp_id}, {channel}",
    )

plt.xlabel("Simulation time (s)")
plt.ylabel("SINR (dB)")
plt.title("UE 4 - Downlink SINR over time")
add_legend()

save_plot("sinr_vs_time.png")


# =====================================================
# Plot 4: SINR versus distance
# =====================================================

plt.figure()

for (cell_id, bwp_id, channel), data in sinr.groupby(
    ["cell_id", "bwp_id", "channel"]
):
    plt.scatter(
        data["distance_m"],
        data["sinr_db"],
        s=5,
        alpha=0.5,
        label=f"Cell {cell_id}, BWP {bwp_id}, {channel}",
    )

plt.xlabel("Distance to measured gNodeB (m)")
plt.ylabel("SINR (dB)")
plt.title("UE 4 - Downlink SINR versus distance")
add_legend()

save_plot("sinr_vs_distance.png")


# =====================================================
# Plot 5: Serving cell over time
# =====================================================

plt.figure()

for bwp_id, data in serving.groupby("bwp_id"):
    data = data.sort_values("time_s")

    plt.step(
        data["time_s"],
        data["cell_id"],
        where="post",
        label=f"BWP {bwp_id}",
    )

plt.xlabel("Simulation time (s)")
plt.ylabel("Serving cell ID")
plt.yticks(sorted(cells["cell_id"].unique()))
plt.title("UE 4 - Sampled serving-cell transitions")
add_legend()

save_plot("serving_cell_vs_time.png")


# =====================================================
# Plot 6: Network topology and UE trajectory
# =====================================================

plt.figure(figsize=(9, 9))

plt.scatter(
    cells["x_m"],
    cells["y_m"],
    marker="^",
    s=110,
    color="tab:blue",
    label="gNodeBs",
)

for cell in cells.itertuples():
    plt.annotate(
        f"gNB {cell.gnb_id}\nCell {cell.cell_id}",
        (cell.x_m, cell.y_m),
        xytext=(7, 7),
        textcoords="offset points",
    )

trajectory = rsrp.sort_values("time_s")
trajectory = trajectory.drop_duplicates("time_s")

if not trajectory.empty:
    plt.plot(
        trajectory["x_m"],
        trajectory["y_m"],
        color="tab:orange",
        linewidth=2,
        label="UE 4 trajectory",
    )

    start = trajectory.iloc[0]
    end = trajectory.iloc[-1]

    plt.scatter(
        start["x_m"],
        start["y_m"],
        color="green",
        s=80,
        label="First measured position",
    )

    plt.scatter(
        end["x_m"],
        end["y_m"],
        color="red",
        s=80,
        label="Last measured position",
    )

plt.xlabel("X coordinate (m)")
plt.ylabel("Y coordinate (m)")
plt.title("Hexagonal network and UE 4 trajectory")
plt.axis("equal")
add_legend()

save_plot("ue_trajectory.png")

print(f"\nAll plots saved to:\n{PLOTS}")
