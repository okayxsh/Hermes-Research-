#!/bin/sh
# RQ2 operations wrapper for Linux (university machine). Low priority, explicit interpreter, no bytecode, no -I/-S
# surprises: every subcommand of scripts/m7d/rq2ctl.py checks its own prerequisites and fails closed.
#   sh scripts/m7d/rq2.sh verify | deps | discover ... | workers --config F | preflight ... | pilot CFG GATE |
#      budget ... | config ... | build ... | worker ... | status ... | release ... | analyze ...
# RQ2_PYTHON selects the interpreter (default python3.14). Exit codes: 0 ok, 2 failed check, 3 refused.
set -eu
HERE=$(cd "$(dirname "$0")/../.." && pwd)
PY=${RQ2_PYTHON:-python3.14}
command -v "$PY" >/dev/null 2>&1 || { echo "REFUSED: $PY not found (set RQ2_PYTHON to a Python 3.14 interpreter)"; exit 3; }
cd "$HERE"
exec nice -n 19 "$PY" -E -B "$HERE/scripts/m7d/rq2ctl.py" "$@"
