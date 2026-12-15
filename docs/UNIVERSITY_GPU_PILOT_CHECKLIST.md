# University GPU pilot — transfer and environment checklist

> **SUPERSEDED (M5S, 2026-11-15): historical M5A record.** Do not record the Ollama version or digest with bare `ollama` commands (they default to port 11434, probably RQ1's). Use the read-only Phase A procedure in `docs/RQ2_UNIVERSITY_PREAPPROVAL_DISCOVERY.md`, then `docs/RQ2_M6_SAFE_EXECUTION.md`.


Tick each item; record evidence paths in `results/pilot/G0/identity.json`. **Never assume the university machine matches this laptop.**

## A. Before touching anything (protect RQ1)

- [ ] Confirm with the researcher which RQ1 jobs, GPUs and directories are live (for example the engineering-500 continuation). **RQ2 must not use those GPUs, directories or Hermes homes.**
- [ ] Pick an RQ2-only root, e.g. `<scratch>/rq2/`, outside every RQ1 path. Record it.
- [ ] Record a read-only fingerprint of RQ1's directories (path, size, mtime) for a post-pilot comparison (G8).
- [ ] Request a dedicated GPU, or agree a time window. Record `nvidia-smi` before and after.

## B. Transfer the RQ2 workspace

- [ ] Transfer `rq2-workspace/`, **excluding** `vendor/`, `.venvs/`, `.tools/`, `.cache/uv*`, `runtime/` and the partial `vendor/hermes-0.22.5`. Include `.cache/hermes-bf0203a7.zip` only if Hermes isn't installed there.
- [ ] Verify integrity after transfer: re-hash the M0 inputs (`manifests/RQ2_INPUT_MANIFEST.json`, 61 files) and the M2 library (`manifests/M2_SKILL_IMPORT_MANIFEST.json`, 50 packages, digest `ee2f24b1…`). Check the M1/M3/M4A/M4B locked hashes.
- [ ] Keep the RQ2 workspace's own git repository local; no pushes (no remote is configured).

## C. Software identity (check before installing; install nothing that already exists)

- [ ] Python version for Hermes: record it. 0.22.5 declares `>=3.11,<3.15`.
- [ ] Hermes: if already installed, record `git rev-parse HEAD`. **It must be `bf0203a794a07aac3ff764972ab9087baa4e4f4e`**, or stop and ask (DECISIONS D1). If not installed, install exactly that commit into an **RQ2-only** environment.
- [ ] Pinned dependencies present? `openai`, `ruamel.yaml`, `snowballstemmer`, `pyyaml` (check `pip freeze` against Hermes's `uv.lock`). Install only what's missing, into the RQ2 environment.
- [ ] ALFWorld: `alfworld` 0.4.2 importable? Data root and `json_2.1.1` present? Record the data-root identity and compare it with the RQ1 manifests' `data_root_identity`.
- [ ] Ollama: record the version. `gemma4:12b` present? Record the **digest**; it must equal the approved digest (D2). Don't pull a different tag silently.

## D. Isolation

- [ ] `HERMES_HOME` set to a **fixed** RQ2 path (for example `<rq2-root>/runtime/home`), **never** `~/.hermes` and never an RQ1 profile.
- [ ] `HOME`/`USERPROFILE` for RQ2 processes point inside the RQ2 root, so no personal config or skills are visible.
- [ ] Config: `curator.enabled: false`, `consolidate: false`, `skills.creation_nudge_interval: 0`, `tools.tool_search.enabled: "off"`, `plugins.enabled: [rq2-alfworld]`, no bundled skills, `prune_builtins` default (false).
- [ ] One RQ2 process at a time against the RQ2 home. Never run two conditions against the same home concurrently.
- [ ] Unique Hermes task id per episode (driver format `rq2-<phase>::<episode_id>::<condition>`). Fresh `AIAgent` per episode.

## E. Durability

- [ ] Run inside `tmux`/`screen`. Results and checkpoints on persistent storage, not `/tmp`.
- [ ] Checkpoint convention (`src/m4b/eventlog.py`): atomic writes; `started` → `complete(result_sha256)`; `resume_plan()` before every restart.
- [ ] Copy `results/pilot/` off the machine after each gate (with hashes).

## F. Gate order (see `protocol/RQ2_GPU_PILOT_SPEC.md`)

G0 identity → G1 native re-verification (no GPU) → G2 tool-call probes (stop if < 90%) → G3 real ALFWorld with the scripted model → G4 six real-model episodes → G5 skill-use description → G6 runtime → G7 kill/resume → G8 RQ1 untouched.
