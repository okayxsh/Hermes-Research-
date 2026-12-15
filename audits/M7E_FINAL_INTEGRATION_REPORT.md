# M7E — Final integration, deployment package and execution readiness: report

Date: 2026-11-29 · M7D commit: `82cf6c6b77933d823d1342c10adacaf369d31a94` · M7E is committed at the release checkpoint (§12).
Every execution in this milestone: **SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE.**
- Package: `manifests/M7E_PACKAGE.json` (`64e441e2c35eef17e47686c1d628bac262ccb901f417185f89647e631e74e406`, 38 entries). During the validation runs in §8–§9 it was `b07c251bd128c24a2e990f9d9265a6d4121c0f4b680b54d84707adcb57c02036`; §12 lists the four files that changed.
- Validation: `results/m7e/m7e-validation-summary.json`.

**Verdict: PASS (local engineering).** All twelve completion criteria hold locally. Two qualifications:
- **Hardware validation:** nothing is validated on hardware yet (§10).
- **Dependencies:** one dependency risk needs approval before installation (§7).

## 1. M7D verification and commit
- **Focused review:** pairing, conditional vs policy inference, claims, stream sequencing, recovery, stage DAG, package identity and synthetic-provenance guards.
- **Before the commit:** the M7D package identity re-verified and the M7C amendment checks A01–A03 passed (`results/m7c/precommit-m7d-amendments`).
- **Commit:** `82cf6c6` `feat(rq2): implement statistical analysis and multi-worker orchestration`, not pushed.
- **Review findings:** all concern the production path and are fixed in new M7E files (no M7A–M7D file changed):

| ID | M7D defect | M7E fix |
|---|---|---|
| F1 | `env_task` refused every `train` id, so no real stream could run | `production/stage_backend.py`: one stage, one split |
| F2 | One bridge allowed `{valid_seen, train}` for every stage | StageBackend binds V→valid_seen, streams→train, H→valid_unseen (gated) |
| F3/F5 | The scripted policy object was built and passed in production | Production `main_factory` is always None; `make_policy` exists only for injected clients |
| F4 | The stream home had no model keys (default streaming, no `ollama_num_ctx`), giving streams a different served context from V/H | `production/live_streams.py`: the evaluation homes' config, bound by hash and re-verified on every resume |
| F6 | No executable held-out path (M7C refusal; controller passed freeze=None) | `production/heldout.py` + `eval_runner_e.py` + `controller_e.py` |
| F7 | Worker stdout mixed Hermes display output with the JSON result | Worker output goes to stderr; stdout carries one JSON result |
| F8 | The first draft put task files under the V04-protected `inputs/` (caught by the M7C regression) | Moved to `tasks/` |

## 2. Production execution paths (connected; injected transport only)
- **M6 pilot:** unchanged M5S/M7C `run_gate.py`, through `rq2ctl pilot`.
- **V, H:** `BackendEvalRunnerE` with a production `StageBackend`: preflight, per-episode placement guard and the real ALFWorld split.
- **Streams:** `LiveStreamRunnerE`, which runs the M7B lifecycle, not the isolated evaluation guard.
- **NATIVE and RANDOM-k:** `build native_states` and `build random_k` from the verified stream records.
- **Exports:** `rq2ctl export` writes rows JSONL/CSV, the report, Markdown tables, an SVG figure and `COMPLETENESS.json`.
- **Task files:** real V and S files are rebuilt from recorded identifiers and reproduce the recorded hashes:
  - `tasks/valuation-V.json`: 134 tasks;
  - `tasks/streams-S.json`: 3313 tasks.
- **Synthetic labels:** every injected run says `injected test transport`. Experimental configurations refuse `--synthetic-transport`.

## 3. Gated held-out adapter (implemented; locked)
- **Gates (all must hold):** stage = heldout; experimental designation; predecessors verified complete; and a re-verified M6 pilot, meaning all of:
  - university mode, not stopped;
  - G0–G8 PASS (descriptive gates may be PARTIAL);
  - every report hash matches;
  - the pilot config is unchanged and ran the same model digest.
- **Freeze and A9:**
  - a protocol-freeze approval naming the **recomputed** freeze hash (protocol files, configs, task files, packages, pilot, model, data identities);
  - an A9 approval naming the plan hash, the H task-file hash **and** the held-out index identity.
- **Task file and identity:**
  - the H task file reproduces the recorded M5A hash and equals the plan's tasks;
  - the frozen digest equals the worker's digest;
  - M7C `require_experimental_lineage` is empty;
  - `RQ1_VALID_UNSEEN_ACCESS` is not pre-set.
- **Authorisation token:** only `authorize()` issues it. It is registered in-process and bound to one plan.
- **The bridge then:**
  - sets RQ1's own purpose gate (`scientific-evaluation`);
  - requires the index identity to equal the A9 one;
  - allows only `valid_unseen`;
  - logs access through RQ1's `log_unseen_access`.
- **Tests:**
  - H01: positive path on fabricated fixtures.
  - H02: 28 fail-closed cases, including forged tokens, another plan's token, a stale freeze after a protocol edit, a placeholder approver, an undated or mis-filed A9, a tampered pilot report and a wrong data identity.
  - H03: no circular gates. The pilot code never references the freeze or A9; the freeze includes the finished pilot.
- **Not touched:** real held-out contents were never inspected. The H task file is built only on the AIPC and prints only counts and hashes.

## 4. Live-stream integration
Verified with genuine Hermes episodes (E01–E05):
- native skill usage accumulates across episodes;
- events follow the virtual clock in order, with native curator passes between them;
- a stream is strictly sequential, and independent streams ran in separate CLI processes, one claim each;
- an unauthorised mutation STOPS the stream permanently;
- a crash before a commit resumes on another worker with committed events byte-identical, the attempt recorded as aborted, and the **same terminal record** as the uninterrupted stream;
- a changed home config or a corrupted checkpoint refuses the resume;
- a GPU lost mid-stream halts the worker before the next episode, and another worker completes the stream.

Scripted selection is impossible in production: episodes record `selection: model`, or `scripted-mock (SYNTHETIC)` when injected.

## 5. Portable deployment package
| Item | Value |
|---|---|
| Archive | `runtime/deploy/m7e/rq2-deploy-b406a36f86ee.zip` (git-ignored; 101,622,305 bytes) |
| Archive SHA-256 | `096c313b49b72939db053114235ba7ac2b3202dd002885546dc7a9065c1bda3c` |
| Contents | 399 files plus `DEPLOY_FILES.json` (`b406a36f…`; copy in `results/m7e/deploy/`) |
| State | PRE-COMMIT CANDIDATE, **superseded** at the release checkpoint (§12): files changed, so the archive rebuilt from the commit has a new hash |

- **Contents:** code, tests, scripts, the byte-exact 22-file RQ1 bundle, manifests, protocol, docs, library, task files and the Hermes zip.
- **Required inputs:** only the M0 RQ1 inputs the code reads (5 files) and the results it needs (M5A pools, the M2 clean home, M5P design numbers).
- **Excluded:** credentials, weights, homes, venvs, `.deps/`, `runtime/`, bulk results, audits, other RQ1 artefacts (approvals, rater/validation data) and any H task file.
- **Isolated extraction (`results/m7e/deploy/archive-verification.json`):** **PASS**.
  - 0 mismatches and 0 unlisted entries.
  - `verify --deployed` passes: M7A–M7E, pilot, Hermes zip, and the RQ1 bundle imported from the extracted tree's own 22 files.
  - The CPU smoke tests passed 9 and skipped 1 (V01, which needs git).
- **Tamper check:** a CRLF-converted bundle file and a modified M7E file both fail `verify --deployed`, and the restored tree passes.
- **Scope:** this proves byte integrity and independence from the sibling RQ1 repository. It does **not** prove Linux compatibility.

## 6. Linux environment preparation
`deploy/requirements-rq2-py314.txt` (generated by `scripts/m7e/make_requirements.py`) is the exact specification. The plan is one Python 3.14 venv: the Hermes pins first, then this file with `--no-deps`, then `pip check`, then `rq2ctl deps` (which includes an ALFWorld import probe).

## 7. Dependency readiness (laptop: NOT READY, as expected; AIPC: pending)
**Conflict found:**
- RQ1 ran ALFWorld 0.4.2 on **Python 3.11.13**, and its lock is limited to 3.11.
- Hermes 0.22.5's exact pins apply only to Python ≥ 3.14.

**PyPI check (2026-11-29):**
- Every compiled ALFWorld dependency at RQ1's versions has a cp314 Linux wheel, **except spaCy 3.8.14**. 3.8.18 has one, so it is a proposed override.
- `fast-downward-textworld` 20.6.4 and `jericho` 3.3.1 are **source-only**: they need a compiler on the AIPC, as they did for RQ1.
- 7 overlaps (anyio, certifi, idna, pydantic, pydantic-core, tqdm, typing-extensions) are resolved in favour of Hermes's exact pins and listed in the file header.

**Controlled resolution (needs the `hermes-source-and-packaging` approval):** Python 3.14 with the spaCy override, building the two packages from source. If a build fails, stop and report; do not switch versions ad hoc.

**Laptop:** `rq2ctl deps` correctly reports NOT READY (no `openai`, no `alfworld`).

## 8. End-to-end synthetic rehearsal (`results/m7e/final-rehearsal-2`, 380 s)
**Through `rq2ctl` subprocesses** (every step is a real CLI invocation):
1. base states;
2. V on 2 workers (10 + 14 units);
3. 2 live streams, one per process, with a third worker refused;
4. NATIVE ×2, then matched RANDOM-k ×2;
5. synthetic H on 2 workers (6 + 6);
6. export, after which status reports `complete`.

**Re-verified from disk:**
- NATIVE states are built from the stream terminal records;
- RANDOM-k states are matched to their NATIVE replicate;
- the H catalog uses those states;
- the analysis inputs are current;
- live mode, model keys and synthetic labels are present everywhere.

**Refusals confirmed:** premature V, streams and export; export with a missing committed result; scripted transport for an experimental configuration. The freeze candidate is deterministic.

**Outputs:** `rehearsal-report.json`, `rehearsal-tables.md`, `rehearsal-figure-primary-contrasts.svg`, `rehearsal-COMPLETENESS.json`, `rehearsal-rows.csv` and `rehearsal-cli-log.json`.

## 9. Tests
| Run | Result |
|---|---|
| `results/m7e/final-pure-2` (H01–H03 held-out, B01 stage binding, T01 task files, S01 scenarios, A01 adversarial config, A02 scientific analysis on synthetic, D01 archive corruption, V01 V04 for M7E) | 10/10 PASS |
| `results/m7e/final-native-2` (E01–E07, genuine Hermes 0.22.5, 0 network attempts) | 7/7 PASS |
| `results/m7e/final-rehearsal-2` (R01, CLI end to end) | 1/1 PASS |
| Pre-relocation final runs (`final-pure`, `final-native`, `final-rehearsal`) | 9/9, 7/7, 1/1 PASS |
| Regressions: M7D pure (`results/m7d/regression-m7e-pure`) / M7C amendments (`results/m7c/regression-m7e-amendments-2`) | 21/21, 3/3 PASS |
| Smoke inside the extracted archive | 9 PASS, 1 skipped (V01: not a git checkout) |

**Adversarial coverage (brief §9):**

| Brief §9 item | Covered by |
|---|---|
| Model digest | E06, H02 |
| Package identity | tamper check |
| Line endings | D01, tamper check |
| Missing dependencies | R01 `deps` |
| Unauthorised / duplicate GPU, RQ1 endpoint collision, missing approvals, unfrozen configuration | A01 |
| Synthetic laundering | A02, H02, R01 |
| Unauthorised held-out | H01–H02, B01, E06 |
| Corrupted checkpoints | E03 |
| Duplicate claims | A01 |
| Interruption and recovery | E02, E05 |
| Missing results, premature completion | R01 |
| Scientific analysis on synthetic data | A02 |

**Development failures** (kept under `results/m7e/dev-*`): all are explained in the summary.
- **Unexplained (dev-rehearsal-3):** one valuation worker process ended mid-episode without a captured traceback. The cause is **not identified**. Resume and `--recover` completed the plan exactly once. It did not recur in 3 later full rehearsals, and stderr is now logged.
- **Expected failure:** while M7E is uncommitted, the committed M7C A02 test flags this report, an uncommitted file under `audits/`. M7E V01 re-asserts the same V04 rule (PASS), and A02 passes again after the M7E commit.

## 10. Hardware-validated vs deployment-ready
**Deployment-ready** (laptop, synthetic): every component in §2–§8.

**Not validated, all pending on the AIPC:**
- the Linux environment install;
- the real Ollama request contract, served context, token usage, `/proc` and `nvidia-smi` measurement, and positive GPU placement;
- ALFWorld 0.4.2 data identity and readiness, and the held-out index identity (proposed: RQ1's recorded `1fed84c7…`);
- throughput;
- truly concurrent worker processes (the rehearsal ran them one after another);
- real held-out access (locked).

## 11. Preservation
- **Tracked files:** none differs from `82cf6c6` except the brief-required README status update.
- **Package identities:** M7A–M7D and the pilot identity verify.
- **RQ1:** sources equal the bundle and were only read.
- **Approvals register:** empty.
- **Hermes home:** `~/.hermes` is absent.
- **Execution:** one process at a time, Idle priority, 2 CPUs.
- **Not done:** no university contact, inference, GPU use, protocol freeze, push or M6.
- **Deliverables:**
  - [docs/RQ2_AIPC_DEPLOYMENT_RUNBOOK.md](../docs/RQ2_AIPC_DEPLOYMENT_RUNBOOK.md)
  - [docs/RQ2_AIPC_COMMAND_REFERENCE.md](../docs/RQ2_AIPC_COMMAND_REFERENCE.md)
  - [docs/RQ2_SCIENTIFIC_APPROVAL_CHECKLIST.md](../docs/RQ2_SCIENTIFIC_APPROVAL_CHECKLIST.md)
  - [docs/RQ2_LIVE_EXECUTION_RECOVERY_GUIDE.md](../docs/RQ2_LIVE_EXECUTION_RECOVERY_GUIDE.md)
  - [docs/RQ2_CODEX_DEPLOYMENT_PROMPT.md](../docs/RQ2_CODEX_DEPLOYMENT_PROMPT.md)
  - `results/m7e/deadline-scenarios.json`

## 12. Release checkpoint (2026-11-29, before the M7E commit)

Brief: final local release checkpoint. These changes were made after the validation in §8–§9 and before the M7E commit. The commit SHA and the final archive cannot be recorded inside the commit, so they are in the post-commit release record `results/m7e/release/`.

### Changes

1. **Protocol order (documents only).** The runbook, command reference, checklist, recovery guide, README and the Codex prompt template now freeze the primary protocol at the **end of stage E, before any confirmatory valuation, stream or held-out run**:
   - every adaptive decision is a rule written before the freeze;
   - the H task file is built before the freeze, because the freeze covers it;
   - A9 stays immediately before H.

   The held-out gate already recomputes the freeze hash. The order before V and streams is procedural ([risk R3](../docs/RQ2_RELEASE_RISKS.md)). `docs/RQ2_M7E_RUNBOOK.md` (M7D record) carries a supersession notice; its content is unchanged.
2. **Dependency specification corrected.** spaCy 3.8.18 declares `confection>=1.3.4` and `weasel>=1.0.1`, which RQ1's locked 1.3.3 and 1.0.0 violate, so `pip check` would have failed on the AIPC.
   - §7 checked wheel availability, not declared requirements, which is why it missed this.
   - Two PROPOSED overrides were added in `make_requirements.py`, and `deploy/requirements-rq2-py314.txt` was regenerated (`e3a3a52f…`).
   - A metadata check of all 64 packages for CPython 3.14 on Linux x86_64 is now consistent: only the two known source builds remain (`results/m7e/dependency-check/`).
   - The install is one `--no-deps` command in an activated venv, under `nice` and `taskset`.
   - The generator's docstring overstated how far the Hermes pins had been validated; the laptop had 7 of 17 at the exact version. It has been corrected.
   - Full sheet: [docs/RQ2_DEPENDENCY_APPROVAL_SHEET.md](../docs/RQ2_DEPENDENCY_APPROVAL_SHEET.md).
3. **Deployed verification fixed** ([risk R4](../docs/RQ2_RELEASE_RISKS.md)). `verify --deployed` hash-locked `manifests/RQ2_APPROVALS.json`, so it would have failed once the researcher recorded an approval on the AIPC.
   - The register is now reported under `deployed_files.mutable_records` and must still exist.
   - Every other deployed file is still byte-checked.
   - New test D02.
4. **Risks documented:** [docs/RQ2_RELEASE_RISKS.md](../docs/RQ2_RELEASE_RISKS.md). The worker exit in `dev-rehearsal-3` (R1) remains **unexplained**. Worker stderr is now logged per stage, and a prespecified stop rule applies.

### Identity and re-validation

- **Package identity:** M7E `b07c251b…` became `64e441e2c35eef17e47686c1d628bac262ccb901f417185f89647e631e74e406`.
  - Changed entries: `scripts/m7e/rq2ctl.py`, `scripts/m7e/make_requirements.py`, `deploy/requirements-rq2-py314.txt`, `tests/m7e/test_m7e_pure.py`.
  - `src/` is unchanged.
  - M7A–M7D, the pilot identity and the RQ1 bundle are unchanged and verify.
- **Re-validation on the final code** (Idle priority, 2 CPUs, one process at a time):

  | Run | Result |
  |---|---|
  | `results/m7e/release-pure-1` | 11/11 PASS (adds D02) |
  | `results/m7e/release-native-1` | 7/7 PASS, genuine Hermes, 233.65 s, 0 network attempts |
  | `results/m7e/release-rehearsal-1` | 1/1 PASS, 432.91 s, 27 CLI processes, exits only 0, 2 (`deps`, laptop) or 3 (deliberate refusals); no unexpected worker exit |
  | `rq2ctl verify --allow-dirty` | every identity ok |

- **Archive:** the §5 candidate (`096c313b…`) is superseded, because its file bytes differ (the files above plus two new documents). The archive is rebuilt from the commit.
