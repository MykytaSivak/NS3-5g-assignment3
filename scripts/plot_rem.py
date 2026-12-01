#!/usr/bin/env python3
"""Plot actual 5G-LENA CoverageArea REM samples; no spatial interpolation."""

import argparse
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

WORKSPACE = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results_dir", nargs="?", type=Path,
                        default=WORKSPACE / "results" / "rem-test")
    args = parser.parse_args()
    root = args.results_dir.resolve()
    config = pd.read_csv(root / "rem-config.csv")
    if len(config) != 1:
        raise ValueError("Expected exactly one REM configuration record")
    c = config.iloc[0]
    bwp = int(c.bwp)
    res = int(c.resolution)
    raw = pd.read_csv(root / f"nr-rem-assignment3-bwp{bwp}.out",
                      sep=r"\s+", header=None, comment="#")
    if raw.shape[1] not in (6, 7):
        raise ValueError(f"Unexpected REM format: {raw.shape[1]} columns")
    # The published helper writes x, y, z, SNR, SINR, IPSD, [SIR].
    # SIR is not used: CoverageArea need not populate it.
    data = raw.iloc[:, :6].copy()
    data.columns = ["x_m", "y_m", "z_m", "snr_db", "sinr_db", "ipsd_dbm"]
    data = data.apply(pd.to_numeric, errors="raise")
    if not np.isfinite(data[["x_m", "y_m", "z_m"]].to_numpy()).all():
        raise ValueError("Nonfinite coordinates in REM output")
    if not np.allclose(data.z_m, c.height_m):
        raise ValueError("REM output receiver height does not match configuration")
    if data.duplicated(["x_m", "y_m"]).any():
        raise ValueError("Duplicate REM grid coordinates")
    xs = np.sort(data.x_m.unique())
    ys = np.sort(data.y_m.unique())
    # Versions may define resolution as intervals or number of samples.
    if len(xs) not in (res, res + 1) or len(ys) not in (res, res + 1):
        raise ValueError(f"Unexpected grid: {len(xs)} x {len(ys)} for resolution {res}")
    if len(data) != len(xs) * len(ys):
        raise ValueError("Incomplete REM grid; do not analyze partial output")
    if not np.allclose([xs[0], xs[-1], ys[0], ys[-1]],
                       [c.x_min_m, c.x_max_m, c.y_min_m, c.y_max_m], atol=0.01):
        raise ValueError("REM grid bounds do not match configuration")
    positions = pd.read_csv(root / "rem-positions.csv")
    if not set(positions.node_type).issubset({"gNB", "UE"}):
        raise ValueError("Unexpected node type in positions file")
    if not np.isfinite(positions[["x_m", "y_m", "z_m"]].to_numpy()).all():
        raise ValueError("Invalid node coordinates")
    plots = root / "plots"
    plots.mkdir(parents=True, exist_ok=True)
    metrics = [
        ("snr_db", "SNR (dB)", "Best SNR", "rem_snr"),
        ("sinr_db", "SINR (dB)", "SINR under modeled interference", "rem_sinr"),
        ("ipsd_dbm", "Aggregated received power (dBm)", "Aggregated received power (IPSD)", "rem_ipsd"),
    ]
    stats = []
    for column, unit, title, filename in metrics:
        values = data[column].to_numpy()
        finite = values[np.isfinite(values)]
        if len(finite) == 0:
            raise ValueError(f"No finite values for {column}")
        stats.append({"metric": column, "grid_points": len(values),
                      "finite_points": len(finite), "min": finite.min(),
                      "p05": np.percentile(finite, 5), "median": np.median(finite),
                      "mean": finite.mean(), "p95": np.percentile(finite, 95),
                      "max": finite.max()})
        grid = data.pivot(index="y_m", columns="x_m", values=column).reindex(index=ys, columns=xs)
        fig, ax = plt.subplots(figsize=(8, 7), constrained_layout=True)
        mesh = ax.pcolormesh(xs, ys, np.ma.masked_invalid(grid.to_numpy()),
                             shading="nearest", cmap="viridis")
        fig.colorbar(mesh, ax=ax, label=unit, shrink=0.86)
        for kind, marker, color in [("gNB", "^", "white"), ("UE", "o", "orange")]:
            nodes = positions[positions.node_type == kind]
            ax.scatter(nodes.x_m, nodes.y_m, marker=marker, c=color,
                       edgecolors="black", s=60 if kind == "gNB" else 25,
                       label=kind, zorder=3)
            if kind == "gNB":
                for node in nodes.itertuples():
                    ax.annotate(f"gNB {node.node_index}", (node.x_m, node.y_m),
                                xytext=(5, 6), textcoords="offset points", fontsize=8,
                                color="black", bbox=dict(facecolor="white", alpha=.8, edgecolor="none", pad=1))
        ax.set(xlabel="x (m)", ylabel="y (m)", aspect="equal",
               xlim=(c.x_min_m, c.x_max_m), ylim=(c.y_min_m, c.y_max_m),
               title=f"{title} — BWP {bwp}\nCoverageArea, z={c.height_m:g} m, {int(c.iterations)} realization(s)/point")
        ax.legend(loc="upper right")
        for ext in ("png", "pdf"):
            fig.savefig(plots / f"{filename}.{ext}", dpi=300)
        plt.close(fig)
        print(f"Saved: {filename}.png and .pdf")
    data.to_csv(root / "rem-samples.csv", index=False)
    summary = pd.DataFrame(stats)
    summary.to_csv(root / "rem-summary.csv", index=False)
    print(f"\nBWP {bwp}: {len(xs)} x {len(ys)} = {len(data)} sampled positions")
    print(summary.to_string(index=False, float_format=lambda x: f"{x:.3f}"))
    print("\nIPSD is total received power from modeled transmitters, not RSRP or desired-signal power.")
    print("Statistics are over spatial samples, in the reported dB/dBm units.")
    print(f"Results saved to: {root}")


if __name__ == "__main__":
    main()
