#!/usr/bin/env bash
# M1: inspect the official Hermes clone inside the RQ2 workspace (read-only on the clone).
set -euo pipefail
W="$(cd "$(dirname "$0")/../.." && pwd)"
SRC="$W/vendor/hermes-agent.git-src"
cd "$SRC"
echo "remote: $(git remote get-url origin)"
for c in 939e45c91d751fadd94dcd1b873ac3cb44846213 bf0203a794a07aac3ff764972ab9087baa4e4f4e; do
  echo "== $c"
  echo "type: $(git cat-file -t "$c")"
  git log -1 --format='commit %H%ndate %ad%nsubject %s' --date=iso-strict "$c"
  echo "tags: $(git tag --points-at "$c" | tr '\n' ' ')"
  echo "tree: $(git rev-parse "$c^{tree}")"
  git show "$c:pyproject.toml" | grep -nE '^(name|version|requires-python|dynamic)' || true
  echo "-- dependencies block:"
  git show "$c:pyproject.toml" | awk '/^dependencies *= *\[/{f=1} f{print} f&&/^\]/{exit}'
done
