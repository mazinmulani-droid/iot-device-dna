#!/usr/bin/env bash
# One-command start for IoT Device DNA.  Usage: ./run.sh [--reset] [--no-sim] [--no-browser]
set -euo pipefail
cd "$(dirname "$0")"
VENV="${VENV:-$HOME/.venvs/iot-device-dna}"   # kept outside the project (iCloud-safe)

if [ ! -x "$VENV/bin/python" ]; then
  echo "> creating virtual environment in $VENV"
  if command -v uv >/dev/null 2>&1; then
    uv venv --python 3.12 "$VENV" && uv pip install --python "$VENV/bin/python" -r requirements.txt
  else
    PY=$(command -v python3.12 || command -v python3.11 || command -v python3.10 || true)
    [ -z "$PY" ] && { echo "Python 3.10+ is required (or install uv: pip install --user uv)"; exit 1; }
    "$PY" -m venv "$VENV" && "$VENV/bin/pip" install -q -r requirements.txt
  fi
fi
exec "$VENV/bin/python" -m scripts.run_all "$@"
