#!/usr/bin/env bash
# Build and install the ETSI TETRA speech codec binaries (Linux / macOS / MSYS2).
# Usage: scripts/install_tetra_codec.sh [path/to/en_30039502v010301p0.zip]
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if command -v python3 >/dev/null 2>&1; then
  PYTHON=python3
elif command -v python >/dev/null 2>&1; then
  PYTHON=python
else
  echo "python3 is required to run the codec installer." >&2
  exit 1
fi

exec "${PYTHON}" "${ROOT_DIR}/tetraear/tools/install_tetra_codec.py" "$@"
