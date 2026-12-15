#!/bin/zsh
set -euo pipefail

SCRIPT_DIR="${0:A:h}"
exec "$SCRIPT_DIR/.venv/bin/python" -m quiz_helper.cli.prepare "$@"
