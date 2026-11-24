#!/usr/bin/env bash
# Rebuild the three XES3G5M injection graphs, train simpleKT/GKT/GIKT on them,
# then export paired train-only and full-log predictions for GKT and GIKT.
# Run from any directory. Requires CUDA PyTorch and data/processed/xes3g5m.parquet.
set -euo pipefail
cd "$(dirname "$0")/.."
python scripts/gpu_round3_open_analyses.py "$@"
