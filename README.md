# 5G NR Simulation in NS-3

**MPA-KPM — Assignment 3 (2026/2027)**

University semester project evaluating a multi-cell 5G NR network with ns-3 and 5G-LENA. The project includes mobile and stationary UEs, connected-mode handover, mixed application traffic, QoS-aware scheduling, resource saturation, radio environment maps (REM), cross-layer measurements and all five optional experiments.

## Repository and workspace

The project repository contains the simulation and analysis code, not the upstream simulator or the generated datasets. Keep the following sibling-directory layout; the analysis scripts resolve the default results location relative to their own files.

```text
ns3-5g/                        # workspace, not a Git repository
├── .venv/                     # one Python environment
├── ns-3/                     # upstream ns-3 repository
│   ├── contrib/nr/           # upstream 5G-LENA repository
│   └── scratch/assignment3.cc # copy of the project source
├── project/                  # this Git repository
│   ├── simulations/assignment3.cc
│   ├── scripts/
│   ├── requirements.txt
│   ├── .gitignore
│   └── README.md
└── results/                  # archived simulations, CSV, XML, PCAP and figures
```

Edit `project/simulations/assignment3.cc`, not its scratch copy. The runners synchronize the source before building. Raw measurements, failed-run evidence and generated figures are stored separately from Git; the repository alone does not include those measurements.

## Tested environment

| Component | Version |
|---|---|
| OS | Fedora KDE 44, x86_64 |
| Compiler | GCC/G++ 16.2.1 |
| Build tools | CMake 4.3.0, Ninja 1.13.2 |
| Python | 3.14.7 |
| Eigen | 5.0.1 |
| SQLite | 3.51.2 |
| Editor (optional) | VSCodium |
| ns-3 | 3.48, `d2add90b452d600cfb4859baed8e9ea633519447` |
| 5G-LENA | 5.1, `cedceadda17392c90587fb9400eb9b1f8c236713` |

Python packages are pinned in `requirements.txt` (including NumPy, pandas and Matplotlib). The project does not require GPU acceleration, a Python binding to ns-3, or additional packet-analysis packages. PCAP decoding is performed by the Python scripts.

### Fresh Fedora installation

These commands are for a **new workspace**, not an existing installation. Clone the private team repository using an authorized GitHub account/SSH key. Other Linux distributions may require different dependency package names; only the environment above was validated.

```bash
sudo dnf install git gcc-c++ cmake ninja-build python3 \
    glibc-devel sqlite-devel eigen3-devel clang-tools-extra

mkdir ns3-5g
cd ns3-5g
git clone git@github.com:MykytaSivak/NS3-5g-assignment3.git project

git clone https://gitlab.com/nsnam/ns-3-dev.git ns-3
git -C ns-3 checkout --detach d2add90b452d600cfb4859baed8e9ea633519447
git clone https://gitlab.com/cttc-lena/nr.git ns-3/contrib/nr
git -C ns-3/contrib/nr checkout --detach cedceadda17392c90587fb9400eb9b1f8c236713

python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r project/requirements.txt
python -m pip check
mkdir results

cd ns-3
./ns3 configure --enable-examples --enable-tests
./ns3 build -j 8
./ns3 run hello-simulator
./ns3 run cttc-nr-demo
cd ../project
```

The full upstream clones above allow checkout of the exact revisions even if a branch has advanced. Eight build jobs worked on the development machine; reduce this value if memory is limited. An Eigen 5.0.1 deprecation warning was observed in the upstream NR build, without preventing compilation or the demonstration. No upstream source patches or disabled assertions are required.

For subsequent sessions, activate the same workspace environment from `project/`:

```bash
source ../.venv/bin/activate
python -m pip check
./scripts/run.sh --simTime=1
./scripts/run.sh --PrintHelp
```

The existing `scripts/run.sh` runs in `../results/assignment3/`, a reusable scratch output directory. It is convenient for smoke tests, but do not use that directory as a permanent experiment archive. The one-second stationary baseline should connect five UEs and receive all 250 UDP packets.

## Network and measurement design

| Parameter | Default experiment |
|---|---|
| Topology | `HexagonalGridScenarioHelper`, one ring, seven sites, one cell per site |
| UEs | Five; UE 4 moves in mobility mode, others remain stationary |
| ISD / gNB / UE height | 300 m / 30 m / 1.5 m |
| Radio | 28 GHz, nominal 100 MHz operation band, one CC, two BWPs |
| Numerologies | BWP 0: 2 (60 kHz); BWP 1: 3 (120 kHz) |
| Nominal TX power | 30 dBm per single-sector site, about 26.990 dBm per BWP |
| Antenna arrays | gNB 4 × 8, UE 2 × 4; ideal direct-path beamforming |
| Propagation | 3GPP UMa with shadowing; default channel-condition update 100 ms |
| Core | `NrPointToPointEpcHelper`; remote host on a 10 Gb/s, 1 ms P2P link |
| IPv4 | Remote host 1.0.0.2; five UEs 7.0.0.2–7.0.0.6 |
| Mobility | UE 4 moves toward site 0 at 20 m/s by default; A3 RSRP handover over X2 |
| Mixed traffic | UE 0–1 native NGMN video over UDP, UE 2–4 ThreeGppHttp over TCP |
| QoS | GBR_NON_CONV_VIDEO and NGBR_VIDEO_TCP_DEFAULT; QoS OFDMA and LC scheduling |
| Default RNG | Seed 1, run 1 |

The network is an NR radio access simulation with EPC, not a complete LTE-anchor NSA dual-connectivity or standalone 5GC deployment. Connected-mode handover is implemented and measured; this should not be described as a separately validated idle-mode cell reselection procedure. BWP changes within a serving cell are distinct from cell handovers.

## Reproducing the experiments

All commands below are run from `project/` with the virtual environment active. They are recipes for a **fresh results directory**. If the original archive already exists, analyze it directly rather than running the simulation again.

Define this shell function once per terminal session. It deliberately refuses to overwrite an existing case directory. It keeps both successful and failed logs, and propagates a simulation failure through `tee`.

```bash
run_case() (
    set -euo pipefail
    case_name="$1"
    shift
    project_dir="$PWD"
    ns3_dir="$(realpath ../ns-3)" || exit 1
    mkdir -p ../results || exit 1
    output="$(realpath ../results)/$case_name" || exit 1
    mkdir "$output" || exit 1
    cp "$project_dir/simulations/assignment3.cc" "$ns3_dir/scratch/assignment3.cc" || exit 1
    cd "$ns3_dir" || exit 1
    ./ns3 run scratch/assignment3 -j 8 --cwd="$output" -- "$@" \
        2>&1 | tee "$output/simulation.log"
)
```

The historical archives were generated incrementally as the implementation evolved. Reproduction recipes use the final source and the corresponding experiment settings; byte-for-byte identity of every archive has not been verified. Earlier archives predate some configuration fields (notably RNG logging). The default seed/run for those historical cases was 1/1.

### 1. Baseline, control messages and mobility

```bash
run_case baseline-static --simTime=1
run_case access-test --simTime=1 --enableAccessTraces=1
python scripts/plot_access.py ../results/access-test

# Short stationary example with packet capture and delay sampling.
run_case delay-pcap-test --simTime=1 --enablePcap=1 \
    --enableDelayTraces=1 --delayInterval=0.1
python scripts/plot_delay.py ../results/delay-pcap-test
python scripts/analyze_pcap.py ../results/delay-pcap-test

# Continuous UDP for mobile RSRP/SINR traces and serving-cell changes.
run_case mobility-measured-original --simTime=20 --enableMobility=1 \
    --ueSpeed=20 --handoverHysteresis=1.5 --handoverTttMs=128
python scripts/plot_mobility.py ../results/mobility-measured-original
```

Mobility mode automatically records radio measurements on both BWPs and logs successful handovers. The continuous UDP experiment provides denser data-channel measurements than bursty HTTP traffic. The original and tuned UDP configurations can also be compared with the same duration, using 1.5 dB / 128 ms and 3 dB / 256 ms respectively.

### 2. Integrated mixed traffic and repeated handover evaluation

The following six cases reproduce the three paired RNG runs, with one video flow on each of two different cells and three HTTP UEs. Both handover parameters are changed together. Video starts on BWP 0 and web on BWP 1; same-cell BWP switching is enabled at 3 dB. The default video GBR/MBR is 100 kbit/s / 1 Mbit/s.

```bash
for rng in 1 2 3; do
    for config in original tuned; do
        if [ "$config" = original ]; then h=1.5; ttt=128; else h=3; ttt=256; fi
        name="integrated-$config"
        if [ "$rng" != 1 ]; then name="$name-run$rng"; fi
        run_case "$name" --simTime=30 --rngSeed=1 --rngRun="$rng" \
            --enableMobility=1 --ueSpeed=20 \
            --handoverHysteresis="$h" --handoverTttMs="$ttt" \
            --enableMixedTraffic=1 --videoBwp=0 --webBwp=1 \
            --bwpSwitchHysteresis=3 --enableLayerTraces=1 \
            --enableAccessTraces=1 --enablePcap=1 --enableDelayTraces=1 \
            --delayInterval=0.1 || break 2
    done
done
```

Analyze each case after it has completed successfully:

```bash
for config in original tuned; do
    for suffix in '' -run2 -run3; do
        folder="../results/integrated-$config$suffix"
        python scripts/plot_mobility.py "$folder"
        python scripts/plot_access.py "$folder"
        python scripts/plot_delay.py "$folder"
        python scripts/plot_layers.py "$folder" --mobility
        python scripts/analyze_pcap.py "$folder"
    done
done
python scripts/compare_integrated.py
python scripts/compare_repetitions.py
```

The repeated-run comparison uses three paired RNG substreams (one seed, three run indices) and reports sample standard deviations, not statistical significance.

### 3. Shared-BWP QoS saturation

UE 0 (GBR class) and UE 2 (non-GBR class) are located in the same cell and receive additional 1,200-byte UDP traffic on BWP 0. The video GBR is 2 Mbit/s and MBR is 100 Mbit/s. A very high BWP switching hysteresis keeps the classes on the selected BWP for this controlled experiment; it is not a realistic deployment recommendation. Use the same configuration for the resource-notching comparison below.

```bash
saturation_case() {
    run_case "$1" --simTime=6 --enableMixedTraffic=1 --enableLayerTraces=1 \
        --enableSaturation=1 --videoBwp=0 --webBwp=0 \
        --videoGbr=2000000 --videoMbr=100000000 --bwpSwitchHysteresis=1000 \
        --saturationRateMbps="$2" --notchPercent="${3:-0}"
}
for rate in 5 25 35; do
    saturation_case "saturation-${rate}mbps" "$rate" || break
    python scripts/plot_layers.py "../results/saturation-${rate}mbps" --saturation
done
python scripts/compare_saturation.py
```

The offered rate is per saturated UE. Traffic is active from 1 to 5.8 s, with a 0.2 s drain interval. The 50 Mbit/s per-UE run is a known failed experiment (`weight > 0` QoS scheduler assertion); it is excluded from successful comparisons and does not need to be rerun.

### 4. Radio environment maps

REM is a separate simulation mode, not a traffic experiment. `remRes` is the number of grid intervals per axis, so 30 yields 31 × 31 = 961 spatial samples. The extent is ±450 m for ISD 300 m. BWP selection and receiver height are explicit.

```bash
for bwp in 0 1; do
    run_case "rem-final-bwp$bwp" --simTime=1 --enableRem=1 \
        --remBwp="$bwp" --remRes=30 --remIterations=1 --remHeight=1.5 || break
    python scripts/plot_rem.py "../results/rem-final-bwp$bwp"
done
```

Maps show SNR, SINR and IPSD. They use the actual sample grid without interpolation. IPSD represents aggregate modeled received power, not RSRP or desired-signal power. The REM metadata field `bandwidth_hz` is the nominal operation-band bandwidth, not the measured bandwidth of each BWP. A single channel realization per point is used; threshold sample fractions are not service probabilities.

## Optional tasks

### Bonus 1 — Building obstacle

A 60 × 50 × 24 m building at x = 45–105 m, y = −25–25 m is evaluated against a no-building control. Both runs use the same geometry-based channel-condition model, rather than comparing against the unrelated stochastic UMa LOS/NLOS reference.

```bash
for obstacle in 0 1; do
    run_case "obstacle-final-$obstacle" --simTime=1 --enableRem=1 \
        --remBwp=0 --remRes=30 --remIterations=1 --remHeight=1.5 \
        --buildingAware=1 --enableObstacles="$obstacle" || break
    python scripts/plot_rem.py "../results/obstacle-final-$obstacle"
done
python scripts/compare_obstacles.py
```

The building changes the eastern reference link from LOS to NLOS (+22.791 dB diagnostic path loss without shadowing); the western reference is unchanged. This is a geometry-aware propagation model, not material-specific electromagnetic ray tracing. The grid contains just two indoor points, so indoor statistics are illustrative.

### Bonus 2 — Three-sector antennas

Seven physical sites, three directional cells per site, bearings 30°, 150°, 270°, and one explicitly attached UE 60 m in front of each sector. Nominal site power is conserved: 25.229 dBm per sector and 22.218 dBm per BWP. The directional array elements use `ThreeGppAntennaModel`.

```bash
run_case sector-test --simTime=1 --enableSectors=1 --numUes=21 \
    --enableAccessTraces=1

# Matching 169-point reference for the sector comparison.
run_case rem-test --simTime=1 --enableRem=1 --remBwp=0 \
    --remRes=12 --remIterations=1 --remHeight=1.5
run_case sector-rem --simTime=1 --enableSectors=1 --numUes=21 \
    --enableRem=1 --remBwp=0 --remRes=12 --remIterations=1 --remHeight=1.5
python scripts/plot_rem.py ../results/rem-test
python scripts/plot_rem.py ../results/sector-rem
python scripts/compare_sectors.py
```

All 21 UEs attached to their intended cells and each received UDP data. Use `sector-layout.csv` for the actual UE positions: the topology helper's initial gnuplot output predates the custom UE repositioning. The REM comparison changes the cell count, antenna elements, geometry and per-cell power together and is descriptive, not an isolated antenna-effect experiment.

### Bonus 3 — IPv6

```bash
run_case ipv6-test --simTime=5 --enableIpv6=1 --enablePcap=1
python scripts/analyze_ipv6.py
```

Five UEs receive IPv6 addresses and default routes. Bidirectional UDP (50 packets per direction per UE) verifies end-to-end IPv6 application traffic through the NR/EPC network. Internal EPC transport/signaling can still use IPv4. The wired PPP PCAP is validated against ten IPv6 UDP flows, FlowMonitor XML and receiver counters. No matched IPv4 UL experiment was performed.

### Bonus 4 — Resource notching

Run the successful 25 Mbit/s saturation reference first (section 3). The masks restrict a contiguous central set of resource-block groups symmetrically in both DL and UL. Actual masked fractions are logged, including quantization to resource-block groups.

```bash
for percent in 25 50; do
    saturation_case "notching-${percent}percent" 25 "$percent" || break
    python scripts/plot_layers.py "../results/notching-${percent}percent" --saturation
done
python scripts/compare_notching.py
```

A previous DL-only mask triggered a scheduler assertion during UL DCI creation in the pinned implementation. Symmetric masks were validated without changing upstream code. At 25% requested notching, 17/66 RBs are masked (25.758% actual); at 50%, 33/66. The adjusted resource occupancy is a proxy normalized by remaining capacity, not a separate trace of each resource block.

### Bonus 5 — Extended NGMN traffic generators

```bash
run_case traffic-generators-test --simTime=15 --enableTrafficGenerators=1 \
    --enablePcap=1 --webStart=0.5 --webTransport=TCP
python scripts/analyze_traffic_generators.py
```

UE 0: custom NGMN_WEB/TCP; UE 1: native NGMN_FTP/TCP; UE 2: native NGMN_VIDEO/UDP; UE 3: native NGMN_GAMING/UDP; UE 4: native NGMN_VOIP/UDP. The FTP implementation uses the native multi-file generator. The custom `TrafficGeneratorNgmnWeb` extends the existing `TrafficGenerator` framework in the project source. It models main/embedded object sizes and reading pauses using uniform distributions and fixed-size 1,000-byte writes. This is a simplified project-defined web workload, not an exact standardized HTTP protocol or browser implementation.

The web starts at 0.5 s, the other generators at 1 s, sources stop at 14 s and receivers remain active until 15 s. Simultaneous TCP startup at 1 s previously resulted in no web data; the staggered configuration passed all five generator checks. The precise root cause of the initial connection failure remains unconfirmed. Keep the successful explicit `--webStart=0.5` option; the source default remains 1 s. The optional UDP transport is not the validated final web configuration.

## Analysis tools and outputs

| Script | Purpose |
|---|---|
| `plot_mobility.py FOLDER` | RSRP/SINR against time and distance, serving cells and UE trajectory |
| `plot_layers.py FOLDER [--mobility / --saturation]` | Application, MAC and RLC throughput, BWP scheduling; saturation flow/resource summaries |
| `plot_access.py FOLDER` | Initial access timing, success/failure events and control-message trace counts |
| `plot_delay.py FOLDER` | Interval downlink delay by UE |
| `analyze_pcap.py FOLDER...` | IPv4 TCP/UDP capture and FlowMonitor comparison |
| `plot_rem.py FOLDER` | SNR/SINR/IPSD grids and spatial statistics |
| `compare_integrated.py` | Original/tuned integrated configuration comparison |
| `compare_repetitions.py` | Paired three-run statistics |
| `compare_saturation.py` | Successful saturation loads and QoS results |
| `compare_notching.py` | Resource masks, occupancy and QoS comparison |
| `compare_obstacles.py` | Matched coordinates, building outlines, spatial differences and probes |
| `compare_sectors.py` | Sector attachment/layout and matching-resolution REM comparison |
| `analyze_ipv6.py [FOLDER]` | IPv6 PCAP/XML/application validation and plots |
| `analyze_traffic_generators.py [FOLDER]` | Traffic counters, page bursts, time series and capture verification |

Most figures are saved in PNG and PDF form. Comparison scripts read named sibling case directories and write an overview directory under `results/`; individual plotting scripts accept a case directory. Use `--help` to inspect script-specific options. Important inputs include FlowMonitor XML, `simulation.log`, mobility radio CSVs, native MAC/RLC traces, application counters, random access/control traces, delay samples, `slot-usage.csv`, REM data and the mode-specific CSV files.

## Validated findings (historical archives)

| Experiment | Observed result |
|---|---|
| Stationary baseline | 250/250 UDP packets received; mean delay ≈ 1.773 ms |
| Initial random access | All five UEs successful; observed duration 1.017856 ms each |
| Integrated handover, three pairs | Mean handovers 8.333 → 1.000; mean application throughput 177.958 → 177.784 kbit/s; mean run-level packet-weighted delay 4.633 → 3.968 ms |
| Saturation, 25 Mbit/s per UE | GBR 19.956 Mbit/s, non-GBR 13.121 Mbit/s; physical occupancy 87.741% |
| Saturation, 35 Mbit/s per UE | GBR 27.402 Mbit/s, non-GBR 10.969 Mbit/s; physical occupancy 89.664% |
| Coverage | 961 finite samples for each BWP |
| Building | +22.791 dB eastern direct-link loss; unchanged west; mean indoor SINR change −31.529 dB (two points) |
| Sectors | 21/21 intended attachments with UDP reception; 963/1,050 packets received; 169 REM samples |
| IPv6 | DL 249/250, UL 151/250; ten flows independently verified |
| Notching | Combined received saturation UDP throughput 33.078 → 31.887 → 23.270 Mbit/s at 0/25/50% requested mask |
| Extended generators | Five working generators; five web page bursts generated, four completed at sender; 2,361 PCAP records, zero flow-tuple mismatches |

Results are descriptive measurements of the tested scenarios, not guaranteed network performance. The source and analysis are implemented and tested; the report and presentation are separate submission deliverables.

## Interpretation and known limitations

- **Packet delivery:** TX minus RX at simulation end is reported as unreceived packets, not proof of where or why a packet was dropped. Delay means use received packets; missing delay is not zero. TCP IP packet counts include control and retransmitted packets. Application TX bytes are submitted to transport, not acknowledged bytes.
- **Cross-layer throughput:** scheduled MAC transport-block bytes include retransmissions; RLC measurements include layer overhead; application RX counts represent delivered application bytes. They are not identical byte definitions. Some rates include the drain interval. Saturation UDP payload is inferred from FlowMonitor, including its application sequence/timestamp header. The slot trace includes scheduled DL and UL data/Msg3 resources; physical occupancy is RB-symbol weighted, not a DL-only measure.
- **Radio and handover:** ideal beamforming is an abstraction. The tuned A3 parameters reduce handovers in the three tested pairs, but both hysteresis and time-to-trigger change together. Mobility trace identity uses observed cell/RNTI associations rather than treating an RNTI as globally unique. Control message trace counts may represent the same event at multiple interfaces; a missing trace file is not zero events.
- **Traffic:** UE 2 in integrated RNG run 3 receives no HTTP application bytes in either configuration. This remains in the analysis. Bursty HTTP may have long reading pauses. The IPv6 UL result has high delay and lower delivery; the cause was not isolated. The custom web sender completes bursts when bytes are submitted to the socket, not when entire pages arrive; fixed-size writes can exceed nominal page sizes. The final web burst is unfinished.
- **Scheduling:** the 50 Mbit/s saturation assertion and the DL-only notching failure are retained. The successful cases are not evidence of universal GBR superiority: the configured GBR is 2 Mbit/s, not the offered rate, and the 50% mask reverses the relative measured throughputs. No assertion was disabled to obtain a result.
- **PCAP:** remote-host wired-link capture, not a radio-interface capture. DL capture observes host TX and UL capture observes host RX. Matching with FlowMonitor validates those observation points, not delivery over every intermediate link.
- **Reproducibility:** three paired integrated runs and one realization per REM location provide limited statistical evidence. Earlier archives lack some newly logged configuration fields. No claim is made that every archived run has been repeated byte-for-byte with the final source.

## Archive and submission

Keep the original `results/` tree intact. Primary comparison outputs are in `integrated-overview`, `repetition-overview`, `saturation-overview`, `notching-overview`, `obstacle-overview` and `sector-overview`; IPv6 and extended traffic analyses are inside their case directories. Preserve failed cases `saturation-50mbps`, `notching-25percent-failed-dl-only` and `traffic-generators-failed-tcp` for the report's discussion of problems. The working `assignment3/` output folder is not a canonical reference archive.

Provide the digital report, selected figures and supporting data alongside the source/analysis scripts and configuration recipes. The full results archive can be shared separately from the Git repository. The oral presentation is limited to ten minutes according to the assignment. Actual credit for the implemented optional tasks depends on instructor assessment.
