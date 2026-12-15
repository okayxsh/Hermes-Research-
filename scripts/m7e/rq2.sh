#!/bin/sh
# RQ2 operations wrapper (M7E) for Linux (university machine). Low priority, explicit interpreter, no bytecode.
# Every subcommand of scripts/m7e/rq2ctl.py checks its own prerequisites and fails closed (see its docstring).
#   sh scripts/m7e/rq2.sh verify [--deployed] | deps | discover ... | workers ... | preflight ... | pilot CFG GATE |
#      tasks KIND --out F | budget ... | scenarios ... | config ... | build ... | worker ... | freeze-manifest ... |
#      heldout-check ... | status ... | release ... | export ...
# RQ2_PYTHON selects the interpreter (default: the RQ2 venv's python, else python3.14).
# Exit codes: 0 ok, 2 failed check, 3 refused, 4 worker halted before an episode (rerun with --recover after the fix).
set -eu
HERE=$(cd "$(dirname "$0")/../.." && pwd)
PY=${RQ2_PYTHON:-python3.14}
command -v "$PY" >/dev/null 2>&1 || { echo "REFUSED: $PY not found (set RQ2_PYTHON to the RQ2 Python 3.14 venv)"; exit 3; }
cd "$HERE"
exec nice -n 19 "$PY" -E -B "$HERE/scripts/m7e/rq2ctl.py" "$@"
