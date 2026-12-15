#!/usr/bin/env bash
# Check for a stray clone created outside the workspace by an earlier mis-quoted command.
for d in "$HOME/vendor" "/vendor" "$PWD/vendor"; do
  if [ -e "$d" ]; then
    echo "FOUND: $d"; ls -la --time-style=full-iso "$d"
    [ -d "$d/hermes-agent.git-src/.git" ] && git -C "$d/hermes-agent.git-src" remote get-url origin
  else
    echo "absent: $d"
  fi
done
