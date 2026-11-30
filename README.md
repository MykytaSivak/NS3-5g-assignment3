
# 5G NR Simulation in NS-3

## MPA-KPM — Assignment 3 (2026/2027)

University semester project focused on simulating and
evaluating a 5G NR network using NS-3 and 5G-LENA.

## Objectives

- Configure a network with multiple gNodeBs and UEs.
- Implement stationary and mobile user equipment.
- Evaluate handover and radio signal quality.
- Simulate video streaming and web browsing.
- Compare GBR and non-GBR traffic under congestion.
- Analyze throughput, latency and packet loss.
- Generate radio environment maps.

## Project structure

- `simulations/` — C++ simulation source code
- `scripts/` — Python analysis and visualization
- `report/` — Project documentation
- `requirements.txt` — Python dependencies

## Development environment

- Linux
- NS-3
- 5G-LENA
- C++
- Python
- Git
- CMake

## Project status

## Tested development environment

- OS: Fedora KDE 44 (x86_64)
- GCC/G++: 16.2.1
- CMake: 4.3.0
- Ninja: 1.13.2
- Python: 3.14.7
- Eigen: 5.0.1
- SQLite: 3.51.2
- Editor: VSCodium

### Simulator versions

- NS-3: 3.48
- NS-3 commit: d2add90b452d600cfb4859baed8e9ea633519447
- 5G-LENA: 5.1
- 5G-LENA commit: cedceadda17392c90587fb9400eb9b1f8c236713

### Fedora dependencies

```bash
sudo dnf install git gcc-c++ cmake ninja-build python3 \
    glibc-devel sqlite-devel eigen3-devel clang-tools-extra
```

### Validation

- NS-3 compilation: successful
- 5G-LENA compilation: successful
- hello-simulator: passed
- cttc-nr-demo: passed
- Python dependency check: passed

### Known issues

Eigen 5.0.1 produces a deprecation warning during
5G-LENA compilation. Compilation and the NR demonstration
complete successfully without source modifications.