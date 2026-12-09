#!/usr/bin/env bash
# Job Hunter AI — launcher
#
# Usage:
#   ./run.sh run                    Start a full job hunt cycle
#   ./run.sh check                  Check environment
#   ./run.sh login linkedin         Save LinkedIn session (manual browser login)
#   ./run.sh login indeed           Save Indeed session
#   ./run.sh login computrabajo     Save Computrabajo session
#   ./run.sh login status           Show saved session status
#   ./run.sh login clear linkedin   Delete a saved session
#   ./run.sh history                Show run history
#   ./run.sh applications           Show application history
#   ./run.sh status                 Show current run status
#   ./run.sh cancel                 Cancel running cycle
#   ./run.sh config                 Show active configuration

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$SCRIPT_DIR/.venv"

if [[ ! -d "$VENV" ]]; then
  echo "Virtual environment not found at $VENV"
  echo "Run: python3 -m venv .venv && .venv/bin/pip install -r agent/requirements.txt"
  exit 1
fi

exec "$VENV/bin/python" -m agent.cli.main "$@"
