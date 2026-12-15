# University GPU pilot (M6) checklist — M5P edition

> **SUPERSEDED (M5S, 2026-11-15): historical M5P record.** Unsafe or outdated here: the GPU is chosen by `<rq2-gpu>` (use the full **UUID**); the server lacks `OLLAMA_MODELS` (a separate store) and `OLLAMA_NUM_PARALLEL=1`; sharing RQ1's model store is suggested as an option (it is now refused); there is no positive GPU-placement check. Current procedure: `docs/RQ2_M6_SAFE_EXECUTION.md`.


This replaces the M5A checklist for execution. `docs/UNIVERSITY_GPU_PILOT_CHECKLIST.md` is kept unchanged as the M5A design record.

- **Commands assume a Linux shell on the university machine.**
- **Never assume it matches the laptop.**
- **Stop at the first FAIL or BLOCKED.** Every output is engineering/feasibility data (`scientific_use: prohibited`).

## 0. Approvals needed before G0 (see `manifests/M5P_OPEN_DECISIONS.json`)

- [ ] **D2 / A8a:**
  - the model tag and the **full 64-hex digest**;
  - `num_ctx` 65,536. Hermes 0.22.5 refuses anything under 64,000; this was measured.
- [ ] **D1:** run from the verified Hermes commit zip, `.cache/hermes-bf0203a7.zip` (sha256 `1577fbf33dead6912895e2bdb1b85ea72b11179647be77160de55f98d4678016`).
- [ ] **A8c:** thinking-mode handling. Either accept the native default (nothing sent), or approve an exact `extra_request_overrides` entry.

## A. Protect RQ1 first

- [ ] Ask the researcher which RQ1 jobs, GPUs, Ollama servers and directories are live (for example the engineering-500 continuation).
- [ ] **Do not restart, reconfigure or load models into an RQ1 Ollama server.** RQ2 uses its **own** instance (§C4) on a GPU RQ1 isn't using.
- [ ] Fill in `rq1_protection` in the pilot config:
  - `protected_paths`: RQ1 code and archives that must not change. G0 fingerprints them and G8 compares.
  - `live_paths`: RQ1 output directories that a running job may change. These are only scanned for RQ2-named files.
- [ ] Record `nvidia-smi` before G0 and after G8.

## B. Layout and transfer

1. Create an RQ2-only root `$R`, outside every RQ1 path, with exactly this layout. The bridge code resolves RQ1 relative to the workspace, and the directory name `rq2-workspace` is checked:

   ```text
   $R/rq2-workspace/                                   # this workspace
   $R/experiment/rq1-protocol-migration/src/rq1/...    # read-only snapshot of the laptop's RQ1 src (hash-checked)
   $R/experiment/runpod-preparation-clone/.git/worktrees/rq1-protocol-migration/HEAD
                                                       # one small text file, read by the unchanged M4B suite (G1)
   ```

2. Transfer `rq2-workspace/` **including** `.cache/hermes-bf0203a7.zip`. **Exclude:**
   - `vendor/`, `.venvs/`, `.tools/`, `.deps/`, `runtime/` and `.cache/uv*`;
   - `.deps/`: those are laptop-only Windows packages.
3. Copy the laptop's `experiment/rq1-protocol-migration/src` to `$R/experiment/rq1-protocol-migration/src`, and the HEAD ref file to the path above. Then `chmod -R a-w` both.
4. Verify:

   ```sh
   cd $R/rq2-workspace
   python3 -E scripts/m5p/verify_transfer.py results/pilot/transfer-verify.json
   ```

   It must print `"ok": true`. It re-hashes:
   - the 61 M0 inputs;
   - the M2 library and the 50 adopted skills;
   - the M5P package and reused modules;
   - the Hermes zip;
   - the 11 imported RQ1 modules;
   - the HEAD ref file.

## C. Software (check before installing; install only into an RQ2-only venv)

1. **Python:** 3.11–3.14.

   ```sh
   python3 -m venv $R/venv
   PY=$R/venv/bin/python
   ```

2. **Hermes runtime dependencies,** at the versions pinned in the zip's `uv.lock`:
   - `openai==2.24.0`, `httpx==0.28.1`, `pydantic==2.13.4`, `ruamel.yaml==0.18.16`, `snowballstemmer==3.1.1`, `pyyaml==6.0.3`;
   - G0 lists pinned vs installed. Anything else Hermes imports surfaces as a G1 failure. Install only what is missing, and record each install.
3. **ALFWorld:** 0.4.2 must be importable from `$PY`.
   - The data root must contain `json_2.1.1/` and `logic/`.
   - G0 recomputes the index identity and requires `41e62268…40e4`, RQ1's acquisition-freeze identity (`inputs/.../freezes/acquisition-environment-freeze.json`).
4. **Ollama, a dedicated RQ2 instance:**

   ```sh
   CUDA_VISIBLE_DEVICES=<rq2-gpu> OLLAMA_HOST=127.0.0.1:11435 OLLAMA_CONTEXT_LENGTH=65536 ollama serve   # in tmux
   curl -s http://127.0.0.1:11435/api/version
   curl -s http://127.0.0.1:11435/api/tags     # copy the FULL digest of gemma4:12b; it must equal the approved one
   ```

   - **Do not `ollama pull` a different tag.**
   - If `OLLAMA_CONTEXT_LENGTH` isn't supported by this Ollama version, stop: a derived Modelfile changes the model identity (A8b) and needs approval.
   - Whether the RQ2 instance may share RQ1's model store **read-only** is a question for the researcher.

## D. Configure

```sh
cp scripts/pilot/configs/university-pilot.TEMPLATE.json scripts/pilot/configs/university-pilot.json
```

Then edit these fields:
- `endpoint.base_url`: `http://127.0.0.1:11435/v1`
- `approved_digest`
- `alfworld.data_dir`
- `rq1_protection`
- `run_id` (optional)

Then record the config hash:

```sh
sha256sum scripts/pilot/configs/university-pilot.json
```

**Notes:**
- The run is bound to this hash, so any later edit needs a new `run_id`.
- **Never set `RQ1_VALID_UNSEEN_ACCESS`** in an RQ2 shell. G0 checks this, and the pilot refuses `valid_unseen` (A9).

## E. Run the gates, one command at a time, inside tmux

`$PY -E scripts/pilot/run_gate.py scripts/pilot/configs/university-pilot.json <GATE>`, prefixed with `nice -n 10`.

| Gate | GPU | What it does | Stop if |
|---|---|---|---|
| G0 | none | Identity: zip sha, Python, dependencies, RQ1 snapshot, Ollama version and digest, ALFWorld 0.4.2, data identity, P (6) and V (134) loadable, RQ1 pre-fingerprint, no unseen access | any check false |
| G1 | none | Runs the M1, M3 (S1, S3, parity batch 0), M4A and M4B suites unchanged from the zip. Expects 35, 7, 9, 5, 9 and 16 PASS | any suite differs |
| G2 | short | 20 probes through genuine Hermes and the real model. Request contract (temperature 0, `max_tokens` 2048, non-streaming, 5 tools). **Served context ≥ 64,000** (`/api/ps`) | < 18/20 (PARTIAL also stops: A7), any contract violation, context unverified |
| G3 | none | Scripted model plus **real ALFWorld** on P[0]: invalid action, admissible actions, budget of 4, terminal state from the environment | any check false |
| G4 | yes | 6 P tasks, FULL condition, real model, 50 actions / 60 iterations. At least 5 of 6 without infrastructure failure, valid-call rate ≥ 90%, outcomes from the environment, virtual stamps, isolation. Records `skill_manage` calls and skill-tree writes (A13) and auxiliary calls (A12) | criteria false |
| G5 | none | Skill-use description from the G4 transcripts. PARTIAL (0 views) does not stop G6–G8, but prompt design then REQUIRES APPROVAL | — |
| G6 | yes | 2 tasks × 2 seeds. Episode, call and token runtimes **measured**, plus seed agreement | measurements missing |
| G7 | short | Child 1 is hard-killed after 3 model calls; child 2 resumes as attempt 2; child 3 must not duplicate anything | any check false |
| G8 | none | RQ1 protected fingerprint unchanged, no RQ2 files in RQ1 live paths, no `~/.hermes`, RQ1 modules unchanged | any check false |

- **Status at any time:** `$PY -E scripts/pilot/run_gate.py <config> --status`.
- **What the runner does after each gate:** it prints the next allowed command and **never runs it**.
- **What happens on a failure:**
  - after any mandatory FAIL or ERROR, the run is STOPPED;
  - copy `results/pilot/<run_id>/` off the machine and report;
  - start a new `run_id` only after review.

## F. After G8

- [ ] Run `--status` and copy `results/pilot/<run_id>/` off the machine with `sha256sum` of every file.
- [ ] Record `nvidia-smi` and stop the RQ2 Ollama instance. **No V, S or H episodes, and no protocol freeze**, without explicit approval of the M5P amendments.
