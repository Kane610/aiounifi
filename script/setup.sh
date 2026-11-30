#!/usr/bin/env bash
# Setup the repository.

set -euo pipefail

cd "$(dirname "$0")/.."

if ! REQUIRED_PYTHON="$(
    grep -E '^requires-python[[:space:]]*=' pyproject.toml |
        grep -Eo '[0-9]+\.[0-9]+' | head -n1
)"; then
    printf '%s\n' "Could not derive the required Python version from pyproject.toml." >&2
    exit 1
fi

if command -v uv >/dev/null 2>&1; then
    UV_BIN="$(command -v uv)"
elif [ -x "$PWD/.venv/bin/uv" ]; then
    UV_BIN="$PWD/.venv/bin/uv"
elif [ -x "$PWD/venv/bin/uv" ]; then
    UV_BIN="$PWD/venv/bin/uv"
elif [ -x "$HOME/.local/bin/uv" ]; then
    UV_BIN="$HOME/.local/bin/uv"
else
    printf '%s\n' "Installing uv for the current user..."
    if command -v curl >/dev/null 2>&1; then
        curl -LsSf https://astral.sh/uv/install.sh | sh
    elif command -v wget >/dev/null 2>&1; then
        wget -qO- https://astral.sh/uv/install.sh | sh
    else
        printf '%s\n' "Install uv, curl, or wget before running setup." >&2
        exit 1
    fi
    UV_BIN="$HOME/.local/bin/uv"
    if [ ! -x "$UV_BIN" ]; then
        printf '%s\n' "uv was installed but was not found at $UV_BIN." >&2
        exit 1
    fi
fi

export UV_PYTHON_INSTALL_DIR="$PWD/.uv-python"
export UV_PROJECT_ENVIRONMENT="$PWD/.venv"
if [ -L "$UV_PYTHON_INSTALL_DIR" ]; then
    printf '%s\n' "Existing .uv-python is a symlink; refusing to alter it." >&2
    exit 1
fi
"$UV_BIN" python install --upgrade --no-bin "$REQUIRED_PYTHON"
PYTHON_BIN="$("$UV_BIN" python find --no-project --system --managed-python "$REQUIRED_PYTHON")"

if [ -e "$UV_PROJECT_ENVIRONMENT" ] || [ -L "$UV_PROJECT_ENVIRONMENT" ]; then
    if [ -L "$UV_PROJECT_ENVIRONMENT" ] ||
        [ ! -f "$UV_PROJECT_ENVIRONMENT/pyvenv.cfg" ] ||
        [ ! -x "$UV_PROJECT_ENVIRONMENT/bin/python" ]; then
        printf '%s\n' "Existing .venv is not a regular virtual environment; refusing to replace it." >&2
        exit 1
    fi
    EXISTING_BASE="$("$UV_PROJECT_ENVIRONMENT/bin/python" -c 'import os, sys; print(os.path.realpath(sys._base_executable))')"
    MANAGED_BASE="$("$PYTHON_BIN" -c 'import os, sys; print(os.path.realpath(sys.executable))')"
    if [ "$EXISTING_BASE" != "$MANAGED_BASE" ]; then
        printf '%s\n' "Existing .venv uses a different interpreter; preserve or remove it manually before retrying." >&2
        exit 1
    fi
fi

"$UV_BIN" sync --locked --all-extras --inexact --python "$PYTHON_BIN"
"$UV_BIN" run --locked --no-sync pre-commit install --install-hooks
