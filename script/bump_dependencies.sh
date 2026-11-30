#!/usr/bin/env bash
set -eu

SCRIPT_DIR="$(CDPATH= cd "$(dirname "$0")" && pwd)"
if command -v uv >/dev/null 2>&1; then
    MAINTENANCE_UV="$(command -v uv)"
elif [ -x "$SCRIPT_DIR/../.venv/bin/uv" ]; then
    MAINTENANCE_UV="$SCRIPT_DIR/../.venv/bin/uv"
elif [ -x "$SCRIPT_DIR/../venv/bin/uv" ]; then
    MAINTENANCE_UV="$SCRIPT_DIR/../venv/bin/uv"
else
    printf '%s\n' "uv is required. Run ./script/setup.sh first." >&2
    exit 1
fi
export MAINTENANCE_UV
exec "$MAINTENANCE_UV" run --script "$SCRIPT_DIR/_maintenance.py" "$@"
