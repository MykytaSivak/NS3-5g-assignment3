#!/usr/bin/env python3
"""Compare completed shared-BWP load experiments using plot_layers.py summaries.

Run from project/: python scripts/compare_saturation.py
No simulator execution or modification of raw measurements is performed.
"""

import argparse
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results-dir", type=Path,
                        default=Path(__file__).resolve().parents[2] / "results")
    parser.add_argument("--loads", nargs="+", type=int, default=[5, 25, 35],
                        help="Successful offered rates per UE in Mbps")
    args = parser.parse_args()
    root = args.results_dir.resolve()
    rates = sorted(set(args.loads))
    if not rates or min(rates) <= 0:
        raise ValueError("Offered rates must be positive")

    records = []
    window = None
    for rate in rates:
        directory = root / f"saturation-{rate}mbps"
        flows = pd.read_csv(directory / "saturation-flow-summary.csv")
        slots = pd.read_csv(directory / "slot-usage-summary.csv")
        if len(flows) != 2 or set(flows.qos) != {"GBR", "Non-GBR"}:
            raise ValueError(f"Expected two QoS classes in {directory}")
        if len(slots) != 1:
            raise ValueError(f"Expected one slot summary in {directory}")
        if not np.allclose(flows.offered_payload_mbps, rate, rtol=0.01):
            raise ValueError(f"Offered rate differs from folder name: {directory}")
        s = slots.iloc[0]
        current_window = (int(s.cell_id), int(s.bwp_id), float(s.start_s), float(s.end_s))
        if window is None:
            window = current_window
        elif current_window != window:
            raise ValueError("Experiments use different cells, BWPs or observation windows")
        if not 0 <= s.used_rb_symbols <= s.available_rb_symbols or s.available_rb_symbols <= 0:
            raise ValueError(f"Invalid resource counts in {directory}")
        occupancy = 100 * s.used_rb_symbols / s.available_rb_symbols
        if not np.isclose(occupancy, s.weighted_occupancy_percent):
            raise ValueError(f"Inconsistent occupancy in {directory}")
        row = dict(offered_per_ue_mbps=rate,
                   total_offered_mbps=2 * rate,
                   cell_id=int(s.cell_id), bwp_id=int(s.bwp_id),
                   load_start_s=float(s.start_s), load_stop_s=float(s.end_s),
                   occupancy_percent=occupancy,
                   nearly_full_slots_percent=float(s.slots_at_least_90_percent),
                   empty_slots_percent=float(s.empty_data_slots_percent))
        for qos, prefix in [("GBR", "gbr"), ("Non-GBR", "ngbr")]:
            f = flows.loc[flows.qos == qos].iloc[0]
            tx, rx = int(f.tx_packets), int(f.rx_packets)
            if tx <= 0 or not 0 <= rx <= tx:
                raise ValueError(f"Invalid packet counts in {directory}")
            row.update({f"{prefix}_ue_id": int(f.ue_id),
                        f"{prefix}_tx_packets": tx,
                        f"{prefix}_rx_packets": rx,
                        f"{prefix}_udp_rx_mbps": float(f.inferred_udp_rx_mbps),
                        f"{prefix}_ip_rx_mbps": float(f.ip_rx_mbps),
                        f"{prefix}_unreceived_percent": 100 * (tx-rx)/tx,
                        f"{prefix}_mean_ip_delay_ms": float(f.mean_ip_delay_ms)})
        row["combined_udp_rx_mbps"] = row["gbr_udp_rx_mbps"] + row["ngbr_udp_rx_mbps"]
        records.append(row)

    data = pd.DataFrame(records)
    out = root / "saturation-overview"
    plots = out / "plots"
    plots.mkdir(parents=True, exist_ok=True)
    data.to_csv(out / "saturation-combined.csv", index=False)
    print("\n=== Load sweep summary ===\n")
    print(data[["offered_per_ue_mbps", "occupancy_percent", "gbr_udp_rx_mbps",
                "ngbr_udp_rx_mbps", "combined_udp_rx_mbps", "gbr_unreceived_percent",
                "ngbr_unreceived_percent"]].round(3).to_string(index=False))

    plt.rcParams.update({"figure.figsize": (8, 5), "font.size": 11,
                         "axes.grid": True, "axes.axisbelow": True,
                         "grid.alpha": 0.25, "pdf.fonttype": 42})
    x = data.offered_per_ue_mbps.to_numpy()

    def new_plot(title, ylabel, percent=False):
        fig, ax = plt.subplots()
        ax.set(title=title, xlabel="Offered UDP load per UE (Mbps)", ylabel=ylabel)
        ax.set_xticks(x)
        if percent:
            ax.set_ylim(0, 100)
        return fig, ax

    def save(fig, ax, name):
        # Set the lower bound after plotting so non-percentage axes autoscale.
        if ax.get_autoscaley_on():
            ax.relim()
            ax.autoscale_view()
            ax.set_ylim(bottom=0)
        ax.legend(loc="best")
        fig.tight_layout()
        for ext in ("png", "pdf"):
            fig.savefig(plots / f"{name}.{ext}", dpi=300, bbox_inches="tight")
        plt.close(fig)
        print(f"Saved: {name}.png and .pdf")

    fig, ax = new_plot("Shared BWP resource occupancy", "Occupancy (%)", True)
    ax.plot(x, data.occupancy_percent, "o-", label="Weighted RB-symbol occupancy")
    ax.plot(x, data.nearly_full_slots_percent, "s--", label="Slots at least 90% occupied")
    ax.plot(x, data.empty_slots_percent, "^:", label="Empty data slots")
    save(fig, ax, "resource_occupancy")

    fig, ax = new_plot("Received UDP throughput by QoS class", "Throughput (Mbps)")
    ax.plot(x, data.gbr_udp_rx_mbps, "o-", label="GBR (inferred UDP payload)")
    ax.plot(x, data.ngbr_udp_rx_mbps, "s-", label="Non-GBR (inferred UDP payload)")
    ax.plot(x, x, "k--", label="Offered per UE")
    save(fig, ax, "qos_throughput")

    fig, ax = new_plot("Aggregate offered and received UDP throughput", "Throughput (Mbps)")
    ax.plot(x, data.total_offered_mbps, "k--", label="Combined offered load")
    ax.plot(x, data.combined_udp_rx_mbps, "o-", label="Combined received (inferred)")
    save(fig, ax, "aggregate_throughput")

    fig, ax = new_plot("UDP packets not received by simulation end", "Unreceived packets (%)", True)
    ax.plot(x, data.gbr_unreceived_percent, "o-", label="GBR")
    ax.plot(x, data.ngbr_unreceived_percent, "s-", label="Non-GBR")
    save(fig, ax, "qos_unreceived")

    fig, ax = new_plot("Mean IP delay of received UDP packets", "Mean delay (ms)")
    ax.plot(x, data.gbr_mean_ip_delay_ms, "o-", label="GBR")
    ax.plot(x, data.ngbr_mean_ip_delay_ms, "s-", label="Non-GBR")
    save(fig, ax, "qos_delay")

    print(f"\nResults saved to: {out}")
    print("Only successful runs included; no error bars (one run per load).")
    print("UDP receive rates include the 0.2 s drain in their denominator;")
    print("offered rates and occupancy use the active transmission interval.")


if __name__ == "__main__":
    main()
