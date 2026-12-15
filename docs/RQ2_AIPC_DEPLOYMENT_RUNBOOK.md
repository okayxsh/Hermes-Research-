# RQ2 AIPC deployment and execution runbook (M7E)

For: the operator on the university AIPC (Codex CLI, paired to the researcher's phone) and the researcher, who records approvals.
Status: **PROPOSED.** Nothing here has run on the AIPC yet. Every live step is fail-closed until its approvals exist.

**Revised at the release checkpoint (2026-11-29):**
- The primary scientific protocol is frozen at the **end of stage E, before any confirmatory run** (valuation, streams, held-out). Previously the freeze came just before held-out.
- Every adaptive decision is written down before the freeze (see [Prespecified adaptive rules](#prespecified-adaptive-rules)).
- A9 (held-out access) stays immediately before held-out. It authorises data access and is not a protocol decision; it needs the H plan hash, which exists only after RANDOM-k.

**Revised at release hardening (2026-11-29): the freeze is now enforced in code.**
- Every confirmatory command (`build`, `worker`, `export` on an experimental experiment) recomputes the freeze and refuses (exit 3) until it verifies. `freeze-manifest` reports the verdict.
- The `protocol-freeze` decision must name **both** the `experiment_id` and `freeze_sha256`.
- Stage outputs carry a freeze stamp. Outputs without a valid stamp show as `unfrozen` and never count.
- Details are in Stage E and [risk R3](RQ2_RELEASE_RISKS.md).

Exact command syntax is in [RQ2_AIPC_COMMAND_REFERENCE.md](RQ2_AIPC_COMMAND_REFERENCE.md). Decisions are in [RQ2_SCIENTIFIC_APPROVAL_CHECKLIST.md](RQ2_SCIENTIFIC_APPROVAL_CHECKLIST.md). Failures are handled in [RQ2_LIVE_EXECUTION_RECOVERY_GUIDE.md](RQ2_LIVE_EXECUTION_RECOVERY_GUIDE.md). Known risks are in [RQ2_RELEASE_RISKS.md](RQ2_RELEASE_RISKS.md). The environment is specified in [RQ2_DEPENDENCY_APPROVAL_SHEET.md](RQ2_DEPENDENCY_APPROVAL_SHEET.md).

## Ground rules (apply to every stage)

1. **RQ1 has priority.** Never touch RQ1's processes, Ollama servers, model stores, GPUs, files or Python environment.
   - Never use port 11434, and never run a bare `ollama` command.
   - Before using a GPU, confirm it is reserved for RQ2 in writing.
2. **One wrapper, one interpreter.**
   - Run every command as `sh scripts/m7e/rq2.sh <subcommand>`. The wrapper applies `nice -n 19`, `-E -B`, and the interpreter in `RQ2_PYTHON`.
   - `RQ2_PYTHON` must be the RQ2 venv's Python 3.14.
3. **Exit codes.** On any non-zero exit, stop and report the JSON output. Never work around a refusal.

   | Code | Meaning |
   |---|---|
   | 0 | ok |
   | 2 | failed check |
   | 3 | refused (a prerequisite is missing) |
   | 4 | worker halted before an episode |

4. **Leave `RQ1_VALID_UNSEEN_ACCESS` unset** in every shell. Only the gated held-out worker sets it, inside its own process.
5. **Approvals are human records.**
   - They go in `manifests/RQ2_APPROVALS.json`, written by the researcher.
   - Each decision text names the exact hashes the tools print, as full 64-character values. A shortened or embedded hash does not count.
   - The operator never writes approvals.
   - **Never edit or delete a recorded approval; add a new one.** Editing or removing the freeze approval after a stage has run under it voids that stage (it shows `unfrozen`).
   - Approvals are **not** cryptographically signed. Their protection is that each one binds exact hashes, plus the human record. Copy the register off the machine after every new approval.
   - `verify --deployed` reports this file as `changed since deployment` once approvals exist. That is expected and is not a failure; every other deployed file is still byte-checked.

## Infrastructure status

| Component | Deployment-ready (laptop, synthetic) | Hardware-validated (AIPC) |
|---|---|---|
| Package integrity, byte-exact RQ1 bundle, archive verify | yes | pending (stage B) |
| Pinned Python 3.14 environment incl. ALFWorld 0.4.2 | specified: 64 exact packages with 3 overrides; consistent under published metadata ([sheet](RQ2_DEPENDENCY_APPROVAL_SHEET.md)) | **pending**: 2 source builds and the overrides (stage B) |
| Worker isolation (GPU UUID, endpoint, model store) | yes (mocked measurement) | pending (stage C) |
| M6 pilot G0–G8 | yes (offline validation, M5S/M7C) | pending (stage D) |
| V, live streams, NATIVE, RANDOM-k, H, analysis, exports | yes (complete synthetic rehearsal through the CLI) | pending (stages F–G) |
| Gated held-out adapter | yes (synthetic fixtures; fails closed) | pending (needs freeze + A9) |
| Protocol-freeze enforcement (every confirmatory entry point, runner and real backend) | yes (fixture workspaces; fails closed) | pending (stages E–F) |

## Stage A — read-only discovery (no approvals needed; writes nothing; sends no model requests)

Collect, and send to the researcher:
- **GPUs:** UUIDs, utilisation and memory (`nvidia-smi`), and which processes use each GPU.
- **RQ1 resources:** which processes, ports, model stores and GPUs are RQ1's. Confirm this with the researcher.
- **Models:** the model manifest identity (digest) in the intended RQ2 model store, without loading it.
- **Software:** available Python versions, compilers (`gcc`/`g++`, `make`, `cmake`), the glibc version (`ldd --version`, needs ≥ 2.27) and the Ollama version.
- **Network:** whether `pip` can reach PyPI from the RQ2 account (the install and both source builds need it).
- **Data and space:** ALFWorld data location, free disk space, and the user's process visibility.

Use `rq2.sh discover`, which runs the M5S phase-A script, plus the read-only shell commands in the command reference.

**Stop** if any RQ1 resource cannot be identified with certainty.

## Stage B — deployment verification

1. Transfer `rq2-deploy-<id>.zip` and its `.sha256` to the AIPC. Check the hash against the value sent separately (in the release record, never inside the archive).
2. Extract into a new directory owned by the RQ2 user, then run `rq2.sh verify --deployed`. It checks every file hash, the package identities M7A–M7E, the pilot identity, the Hermes zip and the 22-file RQ1 bundle import probe.
3. Create the isolated environment (needs the **hermes-source-and-packaging** approval, which names the requirements-file hash and covers all three overrides and both source builds):
   - a dedicated Python 3.14 venv outside RQ1's tree, **activated** (the `fast-downward-textworld` build calls `python` by name);
   - one exact install with `--no-deps`: the 17 Hermes pins plus `deploy/requirements-rq2-py314.txt`, under `nice -n 19` and limited to two CPUs (`taskset`), because that build otherwise runs `make` on every core of the shared machine;
   - then `pip check`.

   The exact command is in the command reference (B3) and the dependency sheet.
4. `rq2.sh deps` must print `verdict: OK`, including the ALFWorld import probe.
5. Run the CPU smoke tests (command reference B5). They must pass before any GPU work.

**Stop** if:
- a hash differs;
- the bundle probe fails;
- a source build fails (do not substitute versions; report the build log);
- `pip check` reports a conflict.

## Stage C — approved worker preparation (1 to 4 workers)

For each approved GPU:
1. Start one dedicated RQ2 Ollama server with all of these settings:
   - `CUDA_VISIBLE_DEVICES=<that GPU's UUID>`;
   - its own `OLLAMA_MODELS`;
   - `OLLAMA_NUM_PARALLEL=1`;
   - `OLLAMA_CONTEXT_LENGTH=65536`;
   - `OLLAMA_KEEP_ALIVE=-1`;
   - its own port, never 11434.
2. Fill one isolation evidence file per worker (`scripts/pilot/configs/isolation-evidence.TEMPLATE.json`).
3. Fill `workers.json` (from `scripts/m7d/configs/workers.TEMPLATE.json`) and `deploy.json` (from `scripts/m7e/configs/deploy.TEMPLATE.json`).
4. The researcher records two approvals:
   - `gpu-allocation`, naming every worker id, GPU UUID and endpoint verbatim;
   - the four pilot areas, with each GPU UUID and endpoint in `rq1-safe-isolation`.
5. Run `rq2.sh workers --config workers.json --measure`, then `rq2.sh preflight ... --stage valuation` for each worker.

**Stop** if the evidence and the measurement disagree, the GPU is not visible, or any RQ1 GPU, endpoint or model store overlaps.

The worker roster is fixed from here on: the experiment binding hashes `workers.json`, so a worker cannot be added once the experiment is bound (see the adaptive rules).

## Stage D — M6 pilot (G0–G8; needs only the four pilot approvals, never the freeze or A9)

- Copy `scripts/pilot/configs/university-pilot.TEMPLATE.json` to a new file and replace every `<…>`.
- Run one gate per command (`rq2.sh pilot <cfg> G0`, then G1, and so on). Read each `gate-report.json` before running the next gate.
- The gates establish the following (what each one requires is in `docs/RQ2_M6_SAFE_EXECUTION.md`):
  - model identity (the digest equals the approved one) at G0 and G2;
  - the actually served context and GPU residency (positive placement) at G2;
  - real ALFWorld behaviour at G3 and G4;
  - skill-loading behaviour at G5;
  - runtime and token usage at G4 and G6;
  - kill/resume at G7;
  - RQ1 unchanged at G8.
- Record every failure as it happened. Never re-run a gate to get a better result: a re-run needs a new `run_id`.

The pilot is engineering and feasibility evidence, not confirmatory data. Everything decided from it (context, thinking mode, seeds, λ, skill-loading viability) is decided in stage E, **before** the freeze.

## Stage E — scientific configuration and protocol freeze (human decisions; ends with the freeze)

Nothing confirmatory runs during this stage.

1. Run `rq2.sh scenarios --measured-reports <G4 report> <G6 report> --out runtime/plans/scenarios.json` and `rq2.sh budget --measured-reports ... --reservations reservations.json --now <utc>`. Recommended sizes come only from the measured throughput.
2. The researcher decides:
   - λ, R, D, s, the hierarchy option, K retries and the analysis configuration;
   - **every adaptive rule** in the table below (defaults are in the checklist §6).
3. The researcher writes the decided adaptive rules to `protocol/RQ2_PRESPECIFIED_RULES.md` in the deployed tree. Every file under `protocol/` is part of the freeze hash, so the rules are frozen with the protocol. **The code requires this file:** no freeze verifies while it is missing, empty, or contains `TODO`, `TBD` or `PLACEHOLDER`.
4. The researcher writes the experimental configurations from the `scripts/m7e/configs/*.experimental.TEMPLATE.json` files and `experiment.production.TEMPLATE.json`. The experiment configuration keeps `"protocol_freeze": "required"`; without it the M7E controller refuses the configuration. The M7D tools cannot load it at all. `rq2.sh config --experiment <exp> --root runtime/exp --bind` prints every hash.
5. The researcher records `experiment-config`, `evaluation-config` (for V and for H), `stream-config`, `library-state-config` and `analysis-config`, each naming the full hash printed in step 4.
6. Build the H task file: `rq2.sh tasks heldout --out <the path named in the experiment configuration>`. It is built from the recorded M5A identifiers, prints counts and hashes only, and opens nothing. Build it here, before the freeze, because the freeze covers it.
7. Run `rq2.sh freeze-manifest --deploy deploy.json`. At this point `deploy.json` must already hold:
   - the finished pilot block;
   - the approved model digest;
   - both ALFWorld identities (the held-out one is RQ1's recorded `1fed84c7…` unless the researcher decides otherwise).

   The command prints `freeze_sha256` and writes `FREEZE_CANDIDATE.json`. It covers:
   - protocol files (including the rules from step 3);
   - every configuration;
   - task files;
   - packages and the pilot;
   - the model and data identities;
   - R and D.
   It also prints `confirmatory_freeze`, which stays `NOT FROZEN` until step 8 and lists what is still missing.
8. The researcher reviews `FREEZE_CANDIDATE.json` and records **`protocol-freeze`**.
   - The decision must name both the `experiment_id` and the full `freeze_sha256`, plus the UTC time. For example: `Protocol freeze of experiment rq2-confirmatory-1: <freeze_sha256>, recorded 2026-12-06T10:00Z`.
   - **Amendments:**
     - A later amendment is a **new** approval naming the new hash. A later-dated freeze for the same experiment supersedes the earlier one automatically.
     - A second freeze on the **same day** must name the id of the approval it supersedes (`supersedes APPROVAL-…`). Otherwise the register is contradictory and every confirmatory command refuses.
9. Run `freeze-manifest` again. It must print the same hash and `"verdict": "FROZEN"`. `rq2.sh config ...` must then list only `a9-valid-unseen-access` as missing, plus its standing note that the held-out gate re-verifies the pilot, the freeze and A9.

**Enforced in code** (`src/production/protocol_freeze.py`). Every confirmatory entry point recomputes and verifies the freeze, and refuses with exit 3 until step 9 holds:
- `build base_states`, `build native_states` and `build random_k`;
- `worker valuation`, `worker streams` and `worker heldout`;
- `export`.

The verification requires all of the following:
- a well-formed approvals register;
- the rules file;
- the six configuration approvals for the current hashes;
- a valid M6 pilot;
- a standing freeze approval for the recomputed hash.

Beyond the commands:
- The runners and the real worker backend refuse without that verification, so calling them directly from Python does not get past the freeze.
- Each stage directory receives a `FREEZE.json` stamp; eval and stream bindings and every committed result carry the same attestation.
- A stage whose outputs lack a valid stamp (produced outside the controller, under another freeze, or under an approval edited later) shows `unfrozen` and never counts.

**Not covered:**
- The unchanged M7D code can still be driven from hand-written Python with the plain M7D backend. Outputs produced that way are never counted.
- Approvals are not authenticated (risk R3).

### Prespecified adaptive rules

After the freeze, nothing about the design changes except by one of these rules, written before the freeze. The defaults below are **PROPOSED**; the researcher decides them in stage E.

| Situation during the run | Prespecified rule (proposed default) |
|---|---|
| Fewer workers than stream replicates R | Streams run in waves, in replicate order. Scheduling never changes a replicate's tasks, seeds or virtual clock |
| A worker or GPU is lost | Evidence-based release (recovery guide); the remaining workers continue. The roster is fixed by the binding: no worker is added mid-run (adding one means a new `experiment_id`) |
| Infrastructure failure of an episode | Up to K = 2 extra attempts; the first valid outcome counts. A scientific failure is never retried |
| A worker exits without a traceback ([risk R1](RQ2_RELEASE_RISKS.md)) | Treated as an infrastructure failure and recovered. If it happens twice on one worker or three times in total, stop all workers and report before continuing |
| A stream is `STOPPED` (unauthorised skill mutation) | Never restarted. It is a protocol deviation; the researcher decides and it is reported |
| Archived-set value add-on [D-SCOPE] | Runs only if the frozen budget condition holds after the confirmatory stages; never conditional on V or H outcomes; reported as exploratory |
| Deadline shortfall | Mandatory conditions are never cut and R is never reduced after the freeze. If the confirmatory stages cannot finish by the cutoff, the study is reported as incomplete, or the researchers record a dated amendment that is reported as a deviation |
| The held-out index identity differs from the frozen one | H refuses. Only a recorded amendment and a new freeze can proceed, reported as a deviation |
| Any other change to a frozen input | It voids the freeze: every confirmatory command refuses. It needs an amendment and a new freeze, disclosed in the paper; stages that ran under the earlier freeze show `unfrozen` and must be re-run under the new one or reported |

## Stage F — confirmatory execution (only after the protocol-freeze approval)

Every command here passes `--deploy deploy.json`. Each one re-verifies the freeze and refuses (exit 3) if any frozen input changed.

1. Run `build base_states`.
2. Run `worker valuation` once per worker. Each worker runs in its own shell or tmux pane. Append its stderr to `runtime/logs/<worker>-<stage>.err` and log its exit code (command reference F); this is the evidence needed if risk R1 recurs.
3. Run `worker streams` once per worker. Each claims one replicate and runs it sequentially to its end; a stream can be paused and resumed from its checkpoints.
4. Run `build native_states`, then `build random_k`.
5. **Held-out access (A9), immediately before H:**
   - `rq2.sh heldout-check` prints `plan_sha256` and `task_file_sha256`, and stays `REFUSED` until A9 exists;
   - the researcher records **A9** (`a9-valid-unseen-access`), naming the H plan hash, the H task-file hash and the held-out index identity;
   - `rq2.sh heldout-check` must then print `AUTHORISABLE`, which confirms the freeze still matches.
6. Run `worker heldout` once per worker.
7. **Monitor** with `rq2.sh status`, which shows about 10 lines and suits the phone.
8. **Pause safely:** stop a worker between episodes (Ctrl-C). Committed results and checkpoints are never lost.
9. **Resume:** rerun the same command with `--recover`.
10. **Failed workers:** see the recovery guide (evidence-based release, never by timeout).

## Stage G — results

- `rq2.sh status` must show every stage `complete`. Then run `rq2.sh export --deploy deploy.json`. It writes rows (JSONL and CSV), the analysis report, Markdown tables, an SVG figure of the primary contrasts and `COMPLETENESS.json`.
- A scientific export refuses:
  - mixed identities, synthetic provenance, unanchored configurations and broken ancestry;
  - a freeze that no longer verifies, any stage stamped with another freeze, and any committed result not produced under the current freeze.
- `report.json` and `COMPLETENESS.json` record the freeze attestation.
- Copy `runtime/exp/experiments/<id>/stages/analysis/` and the binding off the machine. Archive the whole experiment directory read-only.
