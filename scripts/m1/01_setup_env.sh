#!/usr/bin/env bash
# M1 isolated environment setup. Everything is created inside the RQ2 workspace:
#   .tools/uv            pinned uv binary (checksum-verified)
#   vendor/hermes-0.21.2 detached worktree @ 939e45c9 (official NousResearch repo)
#   vendor/hermes-0.22.5 detached worktree @ bf0203a7
#   .venvs/h0212, .venvs/h0225   per-revision venvs from each revision's own uv.lock
#   .cache/              uv cache, pycache prefix
# Hermes itself is NOT installed; tests import it via PYTHONPATH so vendor trees stay pristine.
set -euo pipefail
W="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$W"
export UV_CACHE_DIR="$W/.cache/uv" UV_PYTHON_INSTALL_DIR="$W/.cache/uv-python" UV_NO_CONFIG=1 UV_PYTHON_DOWNLOADS=never
UV_VERSION=0.11.14
UV_TGZ="uv-x86_64-unknown-linux-gnu.tar.gz"
mkdir -p .tools .cache
if [ ! -x .tools/uv ]; then
  base="https://github.com/astral-sh/uv/releases/download/${UV_VERSION}"
  curl -fsSL -o ".cache/${UV_TGZ}" "${base}/${UV_TGZ}"
  curl -fsSL -o ".cache/${UV_TGZ}.sha256" "${base}/${UV_TGZ}.sha256"
  (cd .cache && sha256sum -c "${UV_TGZ}.sha256")
  tar -xzf ".cache/${UV_TGZ}" -C .cache
  cp ".cache/uv-x86_64-unknown-linux-gnu/uv" .tools/uv
fi
.tools/uv --version

SRC="$W/vendor/hermes-agent.git-src"
declare -A REV=( [0.21.2]=939e45c91d751fadd94dcd1b873ac3cb44846213 [0.22.5]=bf0203a794a07aac3ff764972ab9087baa4e4f4e )
declare -A VENV=( [0.21.2]=h0212 [0.22.5]=h0225 )
for v in 0.21.2 0.22.5; do
  sha="${REV[$v]}"; wt="$W/vendor/hermes-$v"
  if [ ! -d "$wt" ]; then
    git -C "$SRC" -c core.longpaths=true worktree add --detach "$wt" "$sha"
  fi
  got="$(git -C "$wt" rev-parse HEAD)"
  [ "$got" = "$sha" ] || { echo "HEAD mismatch for $v: $got"; exit 1; }
  test -z "$(git -C "$wt" status --porcelain)" || { echo "worktree $v not clean"; exit 1; }
  test -f "$wt/uv.lock" || { echo "no uv.lock in $v"; exit 1; }
  venv="$W/.venvs/${VENV[$v]}"
  if [ ! -x "$venv/bin/python" ]; then
    .tools/uv venv --python /usr/bin/python3.12 "$venv"
  fi
  req="$W/.cache/requirements-$v.txt"
  # Export the revision's own frozen lock (core deps, no dev, no project itself).
  (cd "$wt" && "$W/.tools/uv" export --frozen --no-dev --no-emit-project --no-hashes --python 3.12 -o "$req" >/dev/null)
  VIRTUAL_ENV="$venv" .tools/uv pip install --python "$venv/bin/python" -r "$req" --quiet
  VIRTUAL_ENV="$venv" .tools/uv pip freeze --python "$venv/bin/python" > "$W/.cache/freeze-$v.txt"
  test -z "$(git -C "$wt" status --porcelain)" || { echo "worktree $v dirtied by setup"; exit 1; }
  echo "$v ok: HEAD=$got tree=$(git -C "$wt" rev-parse HEAD^{tree}) packages=$(wc -l < "$W/.cache/freeze-$v.txt")"
done
