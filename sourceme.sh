#!/bin/bash
# sourceme.sh — Activate the project environment and load .env variables
# Usage: source sourceme.sh   (must be sourced, not executed)
#
# First-time setup:
#   uv venv              — create the virtual environment
#   uv sync              — install all dependencies from pyproject.toml

set -e

PROJECT_HOME="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Exported so that every Python program finds the package in src/, not only manage.py and pytest.
# Windows Python needs a Windows-style path, with ";" between entries.
if command -v cygpath >/dev/null 2>&1; then
    export PYTHONPATH="$(cygpath -w "$PROJECT_HOME/src")${PYTHONPATH:+;$PYTHONPATH}"
else
    export PYTHONPATH="$PROJECT_HOME/src${PYTHONPATH:+:$PYTHONPATH}"
fi

export PROJECT_HOME
echo "PROJECT_HOME: $PROJECT_HOME"
echo "PYTHONPATH: $PYTHONPATH"

export UV_CACHE_DIR=$PROJECT_HOME/.uv_cache
export UV_PYTHON_INSTALL_DIR=$PROJECT_HOME/.uv_python

# Keep every cache and temporary file inside the project folder, so nothing from this
# project is written to the C: drive. All of these folders are ignored by git.
export PIP_CACHE_DIR=$PROJECT_HOME/.pip_cache
export NPM_CONFIG_CACHE=$PROJECT_HOME/.npm_cache
export PRE_COMMIT_HOME=$PROJECT_HOME/.pre_commit_cache
export RUFF_CACHE_DIR=$PROJECT_HOME/.ruff_cache
export MYPY_CACHE_DIR=$PROJECT_HOME/.mypy_cache
export PLAYWRIGHT_BROWSERS_PATH=$PROJECT_HOME/.playwright_browsers
export COREPACK_HOME=$PROJECT_HOME/.corepack
export XDG_CACHE_HOME=$PROJECT_HOME/.cache
mkdir -p "$UV_CACHE_DIR" "$UV_PYTHON_INSTALL_DIR" "$PIP_CACHE_DIR" "$NPM_CONFIG_CACHE" \
    "$PRE_COMMIT_HOME" "$PLAYWRIGHT_BROWSERS_PATH" "$COREPACK_HOME" "$XDG_CACHE_HOME" \
    "$PROJECT_HOME/.tmp"

# Temporary files. Windows programs read TEMP/TMP, bash and Linux tools read TMPDIR.
export TMPDIR=$PROJECT_HOME/.tmp
if command -v cygpath >/dev/null 2>&1; then
    export TEMP="$(cygpath -w "$PROJECT_HOME/.tmp")"
else
    export TEMP="$PROJECT_HOME/.tmp"
fi
export TMP="$TEMP"

cd "$PROJECT_HOME" || exit

# Activate virtual environment
if [ -f ".venv/Scripts/activate" ]; then
    # Windows Git Bash path
    source ".venv/Scripts/activate"
elif [ -f ".venv/bin/activate" ]; then
    # Linux / macOS path
    source ".venv/bin/activate"
else
    echo "❌  Virtual environment not found. Run: uv venv"
    uv venv
fi


# Load .env variables into shell (skips comments and empty lines)
if [ -f ".env" ]; then
    while read -r line; do
        # Strip carriage return (Windows line endings)
        line="${line//$'\r'/}"
        # Skip comments and empty lines
        [[ "$line" =~ ^\s*# ]] && continue
        [[ -z "${line// }" ]] && continue
        # Split on first = only
        key="${line%%=*}"
        value="${line#*=}"
        # Strip surrounding quotes from value
        value="${value#\"}" ; value="${value%\"}"
        value="${value#\'}" ; value="${value%\'}"
        # Skip if key is empty or contains spaces (malformed)
        [[ -z "$key" || "$key" == *" "* ]] && continue
        export "$key=$value"
    done < .env
    echo "✅  .env loaded"
else
    echo "⚠️  .env file not found. Copy .env.example to .env and fill in your keys."
fi

echo "✅  Virtual environment activated: $(python --version)"
echo "📁  Working directory: $(pwd)"

# Sync dependencies from pyproject.toml
echo "🔄  Syncing dependencies with uv..."
uv sync --all-extras
echo "✅  Dependencies synced"
