
#!/usr/bin/env bash

set -euo pipefail

# Resolve workspace directories automatically
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORKSPACE_DIR="$(dirname "$PROJECT_DIR")"
NS3_DIR="$WORKSPACE_DIR/ns-3"
RESULTS_DIR="$WORKSPACE_DIR/results/assignment3"

SOURCE="$PROJECT_DIR/simulations/assignment3.cc"
TARGET="$NS3_DIR/scratch/assignment3.cc"

# Prepare the results directory
mkdir -p "$RESULTS_DIR"

# Synchronize the simulation source only if changed
if ! cmp -s "$SOURCE" "$TARGET"; then
    cp "$SOURCE" "$TARGET"
fi

# Run the simulation
cd "$NS3_DIR"

./ns3 run scratch/assignment3 \
    -j 8 \
    --cwd="$RESULTS_DIR" \
    -- "$@"
