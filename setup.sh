#!/usr/bin/env bash
# One-time setup. Safe to run again: it never overwrites your .env.
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"
if ! "$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
  echo "Python 3.11 or newer is needed. Run: PYTHON=/path/to/python ./setup.sh" >&2
  exit 1
fi

# Two environments: your agent and the MCP servers need different mcp versions.
for dir in . mcp; do
  echo "Installing packages for $dir ..."
  [ -x "$dir/.venv/bin/python" ] || "$PYTHON" -m venv "$dir/.venv"
  "$dir/.venv/bin/python" -m pip install --quiet --disable-pip-version-check -r "$dir/requirements.txt"
done

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env. Add your API keys to it before Phase 1."
fi

echo "Starting the MCP servers and listing their tools ..."
.venv/bin/python list_tools.py --names-only

echo "Checking the mock data ..."
mcp/.venv/bin/python smoke_test.py

echo
echo "Setup done. Next: open this folder in Claude Code and follow prompts/README.md"
