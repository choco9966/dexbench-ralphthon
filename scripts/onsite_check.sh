#!/usr/bin/env bash
# Site gates G1, G2, G3, G5, G4 in order (or the ones named: scripts/onsite_check.sh G3; G6 only when named). Writes runs/onsite/report.json.
# Needs harness.toml (container, repo_in_container, host_out_root, container_out_root) and, for G5,
# OPENAI_API_KEY in the environment.
set -euo pipefail
cd "$(dirname "$0")/.."
exec uv run python -m harness.onsite "$@"
