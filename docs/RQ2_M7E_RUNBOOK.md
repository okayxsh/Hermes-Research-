# RQ2 deployment and operations runbook (prepared in M7D for M7E)

> **SUPERSEDED (M7E release checkpoint, 2026-11-29): historical M7D record.** Do not operate from this file. It freezes the protocol only before held-out. The current procedure freezes it at the end of stage E, before any confirmatory valuation or stream run, with every adaptive decision prespecified. Use `docs/RQ2_AIPC_DEPLOYMENT_RUNBOOK.md` and `docs/RQ2_AIPC_COMMAND_REFERENCE.md`.

For: the operator (Codex CLI on the university AIPC) and the researcher who records approvals.
Status: **PROPOSED.** Nothing here has run on the university machine. Every live step is fail-closed until its
approvals exist. RQ1 has priority on the machine. Do not start anything while RQ1 is running on the GPU you intend to
use, and never touch RQ1's servers, model store, GPUs or files.

All commands run from the workspace root through the wrapper, which uses `nice -n 19`, Python 3.14 and no bytecode:
`sh scripts/m7d/rq2.sh <subcommand> ...`. Exit codes: 0 ok, 2 failed check, 3 refused (a prerequisite is missing).
Stop at any non-zero exit and report it. Never work around a refusal.

| # | Stage | Command | Fail-closed prerequisites |
|---|---|---|---|
| 1 | Package transfer | on the laptop after the M7D commit: `python -E -B scripts/m7d/make_deploy_package.py runtime/deploy-<date>`; on the target: the `on_target` lines of `DEPLOY_MANIFEST.json` (git clone of `rq2.bundle`, copy the Hermes zip into `.cache/`) | code committed (otherwise refused); zip sha = pilot identity |
| 2 | Repository and package verification | `rq2.sh verify` | M7A–M7D package identities, amended pilot identity (covers the 22-file RQ1 bundle), Hermes zip sha, Python 3.14, LF/CRLF checker, **RQ1 bundle import probe** (fails if a transfer changed line endings), no uncommitted code |
| 3 | Environment discovery (read-only) | `rq2.sh discover --models-dir <dir> --alfworld-data <dir> > ~/rq2-phase-a-<date>.json` | none; writes nothing; no HTTP; no model load |
| 4 | Dependency setup | `rq2.sh deps` → install exactly `requirements_for_this_platform` into a dedicated Python 3.14 venv (needs the `hermes-source-and-packaging` approval and network access to the package index, arranged with the researcher) → `rq2.sh deps` again | pinned versions from the Hermes `uv.lock`; Hermes import probe |
| 5 | GPU/endpoint isolation | start ONE RQ2 Ollama server per approved GPU (see `docs/RQ2_M6_SAFE_EXECUTION.md`: `CUDA_VISIBLE_DEVICES=<UUID>`, own `OLLAMA_MODELS`, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_CONTEXT_LENGTH>=65536`, `OLLAMA_KEEP_ALIVE=-1`, own port ≠ 11434); fill one isolation evidence file per worker; fill `workers.json` from `scripts/m7d/configs/workers.TEMPLATE.json` and `deploy.json` from `deploy.TEMPLATE.json`; then `rq2.sh workers --config workers.json --measure` and `rq2.sh preflight --workers workers.json --deploy deploy.json --worker g0` (repeat per worker) | approvals: four pilot areas (with each GPU UUID and endpoint named in `rq1-safe-isolation`) and `gpu-allocation` naming every worker; evidence vs MEASURED server and GPU; approved digest; ALFWorld data identity |
| 6 | M6 pilot | `python3.14 -E scripts/pilot/run_gate.py <university-pilot.json> G0`, then the next gate only when told (`rq2.sh pilot <cfg> <gate>` is the same) | unchanged M5S/M7C pilot gates; one gate per invocation |
| 7 | Throughput measurement | `rq2.sh budget --measured-reports <G4 report> <G6 report> --reservations reservations.json --now <utc> [--program stronger]` | ≥ 5 measured episode timings; only WRITTEN reservations count; reports "MINIMUM PROGRAM DOES NOT FIT" explicitly |
| 8 | Approved configuration loading | researcher writes the experimental stage configs and the experiment config, and records approvals; operator runs `rq2.sh config --experiment <exp.json> --root runtime/exp --bind` | every config hash named in a recorded approval (`experiment-config`, `evaluation-config` ×2, `stream-config`, `library-state-config`, `analysis-config`); `missing_approvals` must be empty except `a9-valid-unseen-access` and `protocol-freeze` before step 11 |
| 9 | Library states | `rq2.sh build base_states --experiment <exp.json> --root runtime/exp` | binding unchanged; dependency verification |
| 10 | V stage and streams | per approved worker, in its own shell: `rq2.sh worker valuation --experiment ... --root ... --workers workers.json --deploy deploy.json --worker g<i>`; after V is complete (unless concurrency is approved): `rq2.sh worker streams ...` per worker (each claims ONE replicate and runs it to the end), then `rq2.sh build native_states ...` and `rq2.sh build random_k ...` | worker preflight at start; per-episode model/placement guard; a worker halts BEFORE an episode on any guard failure |
| 11 | Confirmatory held-out execution | only after the protocol freeze and the A9 authorisation are recorded, AND the M7E held-out adapter gate exists (see M7E requirements): `rq2.sh worker heldout ...` per worker | `heldout_gate`: experimental designation, protocol-freeze approval naming the frozen protocol hash, A9 approval naming the plan hash; currently refused by design |
| 12 | Progress monitoring | `rq2.sh status --experiment <exp.json> --root runtime/exp` (about 10 lines, phone-friendly) or `--json` | read-only |
| 13 | Interrupted-run recovery | same worker, same id: rerun its command with `--recover`. Dead worker (crash, lost node): `rq2.sh release --experiment ... --root ... --stage valuation --unit-key <u-…> --evidence '{"kind":"process-gone"}' --by <name>` on the worker's host, or `{"kind":"operator-attestation","operator":"<name>","utc":"<utc>","statement":"<host> pid <pid> ..."}` from elsewhere; streams: `--item stream:r<r>`. Then any approved worker continues | never released on a timeout or heartbeat; a live process is never released; attempt histories and commits are preserved |
| 14 | Final verification and export | `rq2.sh status` must show every stage `complete`; then `rq2.sh analyze --experiment ... --root ...` | committed results re-verified against commit markers; scientific mode refuses synthetic provenance, unanchored configs, mixed identities and broken ancestry |

## Exact remaining M7E requirements

1. **Commit M7D**, then build the deployment package from the committed HEAD (`make_deploy_package.py`) and verify it on
   the target (stage 2). The RQ1 bundle import probe must pass on Linux. This is the first real Linux validation.
2. **Linux dependency set**: build a Python 3.14 venv with the pinned versions (`rq2ctl deps`) and record the result.
   The laptop's `.deps/` is not portable proof. M7D found that the laptop has **no `openai` SDK** (and jiter, distro,
   sniffio are absent; anyio, tqdm, typing-extensions, pyyaml, certifi, idna are below the Hermes `uv.lock` pins).
   Offline runs never construct the real client, so none of the M0–M7D evidence depended on them. A real worker
   cannot run without `openai==2.24.0` and the rest of the pinned set: `rq2ctl deps` must exit 0 on the target.
3. **Held-out access adapter (gated)**: `pilot.env_backends` refuses `valid_unseen` everywhere by design (A9). M7E must
   add an explicitly gated held-out bridge that accepts `valid_unseen` only when:
   * the A9 approval names the held-out plan hash;
   * the protocol-freeze approval names the frozen protocol hash;
   * the M7C `heldout_gate` is relaxed from "never" to "only with both approvals".
   This is a recorded amendment of the M7C provenance module and the pilot package, with the M5S/M7C precedent:
   archive the replaced files and keep the previous identities.
4. **Experimental stream configuration**: the M7B schema accepts `agent-scripted` + `selection_policy: none` for live
   streams (the model selects; `LiveStreamRunner` records `agent-live`). M7E should decide whether to add an explicit
   `agent-live` mode to the stream schema (a recorded M7B amendment) or approve the current mapping as is.
5. **Real task files**: V (`valid_seen`, 134) and S (`train`) task lists as `{"tasks": [...]}` files, with family,
   template and floorplan for each task, reproducing the recorded pool hashes. H stays unloaded until A9.
6. **Measured inputs to approval**: G4/G6 throughput → `rq2ctl budget`, then the researcher's decisions: λ, R, D, s,
   add-ons, hierarchy option, analysis configuration, and K retries.
7. **Approvals to record (researcher only)**: the four pilot areas (with every worker's GPU UUID and endpoint),
   `gpu-allocation`, `experiment-config`, `evaluation-config` (V and H), `stream-config`, `library-state-config`,
   `analysis-config`, `hypothesis-hierarchy` (if confirmatory), `schedule-concurrency` (only if wanted), then
   `protocol-freeze` and `a9-valid-unseen-access` before H.
8. **University-only verifications**: `/proc` + `nvidia-smi` measurement, positive GPU placement on a real load, the
   real Ollama request contract, endpoint-reported token usage, ALFWorld 0.4.2 data identity and adapter readiness. All
   of these are exercised locally only with injected transport and measurement.
