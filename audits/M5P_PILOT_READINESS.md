# M5P — GPU pilot execution readiness

- **Dates:** 2026-11-14 to 2026-11-15.
- **Scope:** CPU-only.
  - No GPU, no Gemma, no real model inference.
  - No ALFWorld or TextWorld installed.
  - No package installs.
  - No commits, and no changes to RQ1 or to M0–M5A artifacts. README and `protocol/DECISIONS.md` are living documents and received additive edits.
- **Laptop safety:** every process ran at Idle priority on 2 logical CPUs, one at a time. No instability.

## Verdict: PASS (CPU-only readiness milestone). The pilot is **not yet runnable**: four approvals are pending (§6)

The pilot package exists and runs gate by gate. Offline it shows fail-fast blocking, fault classification, kill/resume without duplication, and M4B parity. All of it ran through genuine Hermes 0.22.5 with a mock endpoint.

Three things are **UNVERIFIED** until the university gates:
- the real model behind the `openai` SDK;
- real ALFWorld;
- the served context window.

Mock data is labelled `engineering-offline-mock` and `scientific_use: prohibited`, and has no evidential value.

| Component | Status | Evidence |
|---|---|---|
| Hermes HTTP (OpenAI-compatible) provider path with `model.streaming: false` | **Verified offline**: non-streaming calls, exact request keys recorded | `results/m5p/probe-http-path/probe.json` |
| 64,000-token context floor | **Verified**: `num_ctx` 32,768 makes `AIAgent` init raise | same |
| Recording adapter (main and auxiliary seams), tool-call classification, error taxonomy, request contract | **Verified offline** (unit tests and gates) | `results/m5p/unit-tests-2/`, G2/G4 reports |
| Pilot episode driver (attempts, infrastructure vs task outcomes, skill-write detection) | **Verified offline**; M4B parity 10/10 | `results/m5p/parity-m4b/parity.json` |
| Gate runner G0–G8 (state binding, prerequisites, stop rule, no progression) | **Verified offline** | `results/pilot/offline-validation-2/`, `results/m5p/m5p-test-summary.json` |
| Real `openai` SDK client and HTTP to Ollama | **UNVERIFIED** (SDK not installed; mocked at Hermes's seam) | first exercised at G0/G2 |
| Real ALFWorld through `RealALFWorldAdapter` (index injection, identity check, `valid_seen` only) | **UNVERIFIED**: written against RQ1's API (read-only review), never executed | first exercised at G0 (index/identity) and G3 |
| Served context window ≥ 64,000 | **UNVERIFIED**: Hermes sends no `num_ctx` | G2 `/api/ps` check |

## 1. What was built

- **Stage 1, design review:**
  - `protocol/M5P_DESIGN_REVIEW.md`: amendments A1–A13, each REQUIRES APPROVAL or PROPOSED;
  - `scripts/m5p/design_review_numbers.py` writes `results/m5p/design-review-numbers.json`.
- **Stage 2, model adapter:**
  - `src/pilot/model_adapter.py`: endpoint config, `config.yaml` keys, lossless recorder, contract check, error taxonomy, network allow-list, Ollama identity and served-context probes;
  - `src/pilot/session.py`: genuine `AIAgent` session;
  - `src/pilot/mock_endpoint.py`: offline only;
  - `scripts/m5p/probe_http_path.py`.
- **Stage 3, real ALFWorld:**
  - `src/pilot/env_backends.py`: `PilotBridge` (M4B bridge plus injected adapter factory and split policy);
  - RQ1 `RealALFWorldAdapter` with an immutable index built once per process;
  - identity must equal `41e62268…` (RQ1 acquisition freeze);
  - the pilot refuses `valid_unseen` and refuses to run while `RQ1_VALID_UNSEEN_ACCESS` is set.
- **Stage 4, gate runner:**
  - `src/pilot/gates.py` (pure rules), `scripts/pilot/run_gate.py` (one gate per call), `src/pilot/driver.py`, `src/pilot/probes.py` (20 fixed probes), `src/pilot/identity.py`;
  - configs `scripts/pilot/configs/{offline-validation, offline-validation-g0-fail, university-pilot.TEMPLATE}.json`.
- **Stage 5, offline validation:**
  - `tests/m5p/test_m5p_units.py`;
  - `scripts/m5p/{run_unit_tests, parity_m4b, env_fault_check, build_test_summary, verify_locks}.py`.
- **Stage 6, deployment:**
  - `docs/UNIVERSITY_GPU_PILOT_CHECKLIST_M5P.md`;
  - `scripts/m5p/verify_transfer.py`;
  - `manifests/M5P_PILOT_PACKAGE.json` (hashes of the package, reused modules, imported RQ1 modules and the M4B-suite HEAD file);
  - `manifests/M5P_OPEN_DECISIONS.json`.

## 2. Test results (all offline; machine-readable: `results/m5p/m5p-test-summary.json`)

**Unit tests:** 18/18 PASS, twice (`unit-tests-1`, and `unit-tests-2` after the G3 fix); 0 network attempts.

**Hermes HTTP-path probe:**
- With `ollama_num_ctx` 65,536, the agent reported: `api_mode` = `chat_completions`, `_disable_streaming` = True, `_ollama_num_ctx` = 65,536, compressor context 65,536.
- Request keys: `model`, `messages`, `tools`, `max_tokens`, `temperature`, `seed`, `timeout`. There is **no `num_ctx` and no `extra_body`**.
- 2 client constructions per session; 0 network attempts.
- With 32,768: ValueError at init.

**Offline gate run `offline-validation-2`** (mock endpoint plus FakeALFWorld, with planned faults). Overall **PARTIAL**, as expected, because of G5:

| Gate | Verdict | What was exercised |
|---|---|---|
| G0 | PASS | Zip sha, Python, dependencies (laptop version drifts recorded, not hidden), RQ1 snapshot = manifest, no unseen access, RQ1 pre-fingerprint (619 files, metadata only) |
| G1 | PASS (dry run) | Suite commands and scripts validated. The suites themselves ran in M1–M4B; they are **executed** only in university mode |
| G2 | PASS, 18/20 | Planned faults: V3 malformed JSON (Hermes refused to execute it) and S5 text-only. Contract: 0 violations over 38 calls (`temperature` 0.0, `max_tokens` 2048, non-streaming, 5 tools) |
| G3 | PASS | Status, then an invalid action (`action_valid` false), then admissible actions; terminated at `action_limit` = 4. Outcome from the environment; observations recorded |
| G4 | PASS | 6 episodes; 5/6 without infrastructure failure; valid tool calls 22/24 = 0.917 (95% CP [0.73, 0.99]). Terminations: 3 `env_success`, 2 `agent_ended_incomplete`, 1 `model_transport_error`. 0 auxiliary calls, 0 `skill_manage` calls, no skill-tree writes |
| G5 | PARTIAL | 0 skill views: the mock never loads skills. This is the correct descriptive behaviour, and it did not block G6 |
| G6 | PASS | 10 episodes measured. Labelled "offline mock (NOT GPU runtime…)". Seed runs identical (deterministic mock) |
| G7 | PASS | Child 1 hard-exited (code 86) after 3 model calls, leaving no result and the episode incomplete. Child 2 resumed as attempt 2 (new task id `…::a2`, new environment episode) to `env_success`. Child 3 changed nothing (same result hash, attempts = 2) |
| G8 | PASS | RQ1 fingerprint unchanged, no intrusions, no `~/.hermes`, RQ1 modules unchanged. The runner printed "NO FURTHER GATE" |

**Superseded run `offline-validation-1`:**
- G3 **FAILED** for real: the pilot driver had dropped per-action observation text from its result record. M4B's driver keeps it.
- The run stopped. A later G4 call and a G3 retry were both refused ("run STOPPED after G3 failed").
- The driver was fixed and the G3 check tightened to require non-empty observation text. The unit tests were re-run, and the gates re-ran under a new run id.

**Negative path and refusals** (re-run when the summary was built):
- `num_ctx` 32,768: G0 FAIL (configuration invalid), then G1 BLOCKED (exit code 3).
- G9 BLOCKED, "no progression beyond G8" (exit 3).
- Re-running a passed G0: BLOCKED (exit 3).
- `--status` works (exit 0).

**M4B parity** against reference `E1-success`: 10/10 equal. That includes byte-identical `.usage.json` before and after the episode, the same condition fingerprint, the same environment actions and observations, and the same virtual-time telemetry. 0 network attempts.

**Environment faults:**
- An adapter start failure gives `environment_start_error`, with 0 model calls.
- A mid-episode adapter crash reaches the model as `bridge_error` 500 and gives `environment_error`.
- Both are infrastructure failures, never task outcomes and never success.
- All 21 offline reports and results carry `scientific_use: prohibited`.

## 3. Hermes 0.22.5 behaviour observed with genuine Hermes (relevant to the real pilot)

1. **Malformed tool-call JSON ends the turn.** Hermes logs "Truncated tool call arguments detected… refusing to execute" and the conversation ends. With a real model, one malformed call costs the whole episode, recorded as `agent_ended_incomplete`. G4 measures how often.
2. **An unknown tool name** is returned to the model as an error, and the episode continues.
3. **When `max_iterations` is reached,** Hermes asks the model for a summary: one extra call per G2 probe.
4. **No `num_ctx` is sent** on the custom OpenAI-compatible path, so the server's own window applies (A8b).
5. **The `skills` toolset offers `skill_manage`** (A13).

## 4. Unresolved scientific concerns (details: `protocol/M5P_DESIGN_REVIEW.md`)

- **A3, valuation precision.** 33 value units. Per-unit CIs at V sizes are about ±0.18, so most units will be "uncertain" unless effects are large.
- **A5, equivalence claims.** With n ≈ 92, a margin of Δ = 0.05 is unattainable unless discordance is below about 9%.
- **A6, rarity.** The family-level rarity rule is empty for λ ≥ 0.5/day. Low frequency must be defined at skill level from observed loads.
- **A11, thin corpus.** The skills are one sentence long (median 20 words), so the design needs an EMPTY-library positive control.
- **A1/A2, held-out pool.** H covers 4 scenes, and pick-two has n = 2 there.
- **A4, applicability restriction.** It is an assumption, not a measurement.
- **A7, G2 adequacy.** G2 is a screen only: P(pass | true rate 0.90) = 0.68.
- **A9/A13, governance.** `valid_unseen` access and `skill_manage` both need decisions.

## 5. University prerequisites (details: `docs/UNIVERSITY_GPU_PILOT_CHECKLIST_M5P.md`)

1. **Layout.** `$R/rq2-workspace` (name required) contains the Hermes zip. Alongside it:
   - `$R/experiment/rq1-protocol-migration/src` (read-only snapshot);
   - the M4B-suite HEAD ref file.
   - `verify_transfer.py` must report `ok`.
2. **An RQ2-only virtual environment** with the Hermes-pinned `openai` 2.24.0, `httpx`, `pydantic`, `ruamel.yaml`, `snowballstemmer` and `pyyaml`.
3. **ALFWorld 0.4.2,** with a data root whose identity is `41e62268…40e4`.
4. **A dedicated RQ2 Ollama instance** (own port, own GPU) started with `OLLAMA_CONTEXT_LENGTH=65536`.
   - **Never restart or reconfigure an RQ1 server.**
   - Whether it may share RQ1's model store read-only is a question for the researcher.

## 6. Blockers and approval decisions (`manifests/M5P_OPEN_DECISIONS.json`)

**Before G0:**
1. **D2/A8a:** the model digest (full 64 hex) and `num_ctx` 65,536.
2. **D1:** Hermes identity = the verified commit zip.
3. **A8c:** thinking-mode control.
4. A8b is PROPOSED (served context verified at G2).

**Engineering defaults E1–E9 (PROPOSED):**
- `streaming: false`;
- retries 3, auto-recovery 0;
- `models.dev` stubbed;
- network allow-list;
- G2 uses the fixture environment for step probes;
- budgets;
- attempt-unique ids;
- layout;
- run binding.

**Before M7 (not needed for the pilot):** A1–A7 and A9–A13.

## 7. Exact first commands for M6 (on the university machine, after §5 and the approvals)

```sh
cd $R/rq2-workspace
$PY -E scripts/m5p/verify_transfer.py results/pilot/transfer-verify.json        # must print "ok": true
cp scripts/pilot/configs/university-pilot.TEMPLATE.json scripts/pilot/configs/university-pilot.json
#   fill: endpoint.base_url (RQ2 instance), endpoint.approved_digest, alfworld.data_dir, rq1_protection
sha256sum scripts/pilot/configs/university-pilot.json                         # record; the run is bound to it
nice -n 10 $PY -E scripts/pilot/run_gate.py scripts/pilot/configs/university-pilot.json G0
nice -n 10 $PY -E scripts/pilot/run_gate.py scripts/pilot/configs/university-pilot.json G1
nice -n 10 $PY -E scripts/pilot/run_gate.py scripts/pilot/configs/university-pilot.json G2
```

- **One gate per command.** Read each `gate-report.json` before running the next.
- **On any FAIL, ERROR or BLOCKED, stop** and copy `results/pilot/<run_id>/` off the machine.

## 8. Preservation (verified at the end of M5P)

- **RQ1 git record:** byte-identical to `audits/m0-evidence/after-git.txt` (`audits/m5p-evidence-git-after.txt`).
  - Read-only, with `--no-optional-locks`. The RQ1 worktree index was last modified 2026-11-08.
  - **Note:** the worktree's `.git` pointer file references a stale OneDrive path (`C:/Users/yashs/OneDrive/Desktop/...`). This is pre-existing. Git must be pointed at the worktree gitdir explicitly.
- **Isolation check** (`audits/m5p-evidence-isolation.json`):
  - M0 inputs 61/61; archives 4/4;
  - 4,915 files outside the workspace: 0 added, removed or modified;
  - no real `~/.hermes`.
  - Its python git sub-check reports false again: the known M1 bug, superseded by the byte-identical record above.
- **Files outside `rq2-workspace` newer than M5P's first file:** 0 (`audits/m5p-evidence-newer-outside.txt`).
- **Locked workspace files** from the M1–M4B manifests and summaries: 36/36 unchanged (`audits/m5p-evidence-locks.json`).
- **RQ1 bytecode:** 399 pre-existing `.pyc` files (cpython-310/311/312, newest 2026-11-08) and 0 cpython-314, so RQ2 wrote none.
- **Workspace bytecode:** M5P removed the 2 cache files it had created (`src/pilot`, `scripts/pilot`). The two pre-M5P cache files from M2/M3 were left untouched.
- **Script edits after their runs:** `parity_m4b.py` and `env_fault_check.py` gained `sys.dont_write_bytecode = True`. There is no behavioural change.
- **Runtime directories:** `runtime/pilot` and `runtime/m5p-probe` remain, like `runtime/m4b`. They are excluded from transfer.
- **Transfer self-check:** `verify_transfer.py` was run after the final rebuild of `manifests/M5P_PILOT_PACKAGE.json`; its result is in `results/m5p/transfer-verify-laptop.json`.

**M5P ends here. M6 was not started.**
