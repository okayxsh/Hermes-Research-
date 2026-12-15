# RUNBOOK: RQ2 on the university WSL machine (clone to M6 to tier decision)

PROPOSED, 2026-12-11. For the human operator (Yash). An agent may help read output but **never edits `manifests/RQ2_APPROVALS.json`** and never signs. Nothing here has been run on the WSL machine. RQ2 may use a GPU only after RQ1's run has finished and the university has confirmed the reservation in writing. Do not touch RQ1's processes, ports, GPUs or model store.

**Two directories, on purpose.** `CLONE` = the git clone (documents, `tools/`, `design-v3/`). `WS` = the extracted deployment archive (the verified code that runs). Run the experiment from `WS`. Do **not** run `rq2ctl verify --deployed` inside `CLONE`: four result files differ there by line endings only, and `.cache/` (Hermes zip) is not in git.

```sh
CLONE=~/rq2-clone;  WS=~/rq2/rq2-workspace;  RQ2_PORT=<non-11434 port>;  RQ2=http://127.0.0.1:$RQ2_PORT
RELEASE_COMMIT=<40-hex commit the author recorded when pushing; keep it outside the repo>
ARCHIVE=~/rq2-deploy-3666e4e24796.zip      # copied by the author (scp/USB); NOT in git (97 MB)
```
Only the analysis code in `CLONE/design-v3/analysis_v3/` decides confirmatory results. **Never use the `hierarchy` block of a released `report.json`** (it still has the old gate).

**Order note.** Approval 2 (`hermes-source-and-packaging`) must exist **before** the installs in step 3; approvals 1, 3, 4 need step 4's measurements. So step 5 is done in two parts: 5a before step 3, 5b after step 4.

## 1. Clone and identity
```sh
git clone <PRIVATE_REPO_URL> $CLONE && cd $CLONE && git checkout <TAG>
git rev-parse HEAD            # must equal $RELEASE_COMMIT
git status --porcelain        # must print nothing
```
Expected: hashes equal, clean tree. **STOP** if they differ (wrong checkout or tampering); do not continue.

## 2. Archive and corpus identity
```sh
sha256sum $ARCHIVE            # must be 48cff5963b5660c5b9ae7edd16420bbf0267f7b8d6c45e8d49c97d540c0ae9e4
cat $ARCHIVE.sha256           # same value (also confirm the value out of band with the author)
mkdir -p ~/rq2 && cd ~/rq2 && unzip -q $ARCHIVE && cd $WS
python3.14 -E -B scripts/m7e/rq2ctl.py verify --deployed     # every M7A..M7E, pilot, hermes_zip entry "ok"; mismatched_or_missing []
python3 $CLONE/tools/preflight_wsl.py --clone $CLONE --extracted $WS --archive $ARCHIVE --expect-commit $RELEASE_COMMIT --out ~/rq2-preflight-1.json
```
Expected from preflight: A1, B1, B1b, B2, B3, B4, B5, B6 PASS (B6: all 50 skill texts hash-match and the pool file's own pool hash is `7fb4b72df6f197bd097e79ae346e5ad6498efc24ed6aa6b30c63408daf1196ba`). B7 is UNVERIFIED here and is verified by G0. E1 FAIL is expected until you sign. **STOP** on any FAIL in A/B.

## 3. Python 3.14 environment (after approval 2 is recorded: step 5a)
```sh
python3.14 --version && gcc --version && g++ --version && cmake --version     # compiler needed for two source builds
python3.14 -m venv ~/rq2-venv && . ~/rq2-venv/bin/activate && export RQ2_PYTHON=~/rq2-venv/bin/python
R="sh scripts/m7e/rq2.sh"
$R deps                                           # before install: NOT READY, lists every missing pin
nice -n 19 taskset -c 0,1 pip install --no-deps \
  anyio==4.14.2 certifi==2026.10.19 distro==1.9.0 h11==0.16.0 httpcore==1.0.9 httpx==0.28.1 idna==3.19 \
  jiter==0.16.0 openai==2.24.0 pydantic==2.13.4 pydantic-core==2.46.4 pyyaml==6.0.3 ruamel.yaml==0.18.16 \
  sniffio==1.3.1 snowballstemmer==3.1.1 tqdm==4.70.0 typing-extensions==4.16.0 \
  -r deploy/requirements-rq2-py314.txt > ~/rq2-pip-install.log 2>&1; echo "pip exit $?"
pip check; $R deps                                # must print "verdict": "OK"
$R verify --deployed
```
Only the dedicated RQ2 venv; never `--user`, never system packages, never RQ1's environment. Expected: pip exit 0, `pip check` clean, `deps` verdict OK. **STOP and keep `~/rq2-pip-install.log`** if anything fails; follow `docs/RQ2_DEPENDENCY_APPROVAL_SHEET.md` §8 (remove only `~/rq2-venv`, never retry with other versions or without `--no-deps`). ALFWorld 0.4.2 on 3.14 has never been run: a failure here is a known timeline risk (contingencies C1-C4 are not implemented).

## 4. Read-only discovery (no model load)
```sh
nvidia-smi --query-gpu=index,uuid,pci.bus_id,name,memory.used,memory.total,utilization.gpu --format=csv > ~/rq2-gpus.csv
nvidia-smi --query-compute-apps=pid,gpu_uuid,used_memory --format=csv > ~/rq2-gpu-procs.csv
ps -eo pid,user,etime,args | grep -i [o]llama ; ss -ltnp 2>/dev/null | grep -i ollama     # which servers/ports/GPUs RQ1 holds
# for each ollama PID that is YOURS: tr '\0' '\n' < /proc/<pid>/environ | grep -E 'CUDA_VISIBLE_DEVICES|OLLAMA_'
df -h $WS <rq2-model-store>
$R discover --models-dir <rq2-model-store> --alfworld-data <alfworld-dir> --python python3.14 > ~/rq2-discovery-$(date +%F).json
$R discover --models-dir <rq2-model-store> --model gemma4:12b --hash-model-blob               # digest/manifest/tokenizer blob, no load
# dedicated RQ2 server on ONE approved GPU (one only for M6), never port 11434, never RQ1's store:
CUDA_VISIBLE_DEVICES=<GPU-UUID> OLLAMA_MODELS=<rq2-model-store> OLLAMA_HOST=127.0.0.1:$RQ2_PORT OLLAMA_NUM_PARALLEL=1 \
  OLLAMA_CONTEXT_LENGTH=65536 OLLAMA_KEEP_ALIVE=24h nohup ollama serve > ~/rq2-ollama.log 2>&1 &
curl -s $RQ2/api/version ; curl -s $RQ2/api/tags ; curl -s $RQ2/api/ps          # the only manual requests allowed; never /api/generate, never `ollama run/pull/rm/stop`
python3 $CLONE/tools/preflight_wsl.py --clone $CLONE --extracted $WS --archive $ARCHIVE --expect-commit $RELEASE_COMMIT \
   --rq2-endpoint $RQ2 --alfworld-data <alfworld-dir> --rq2-python $RQ2_PYTHON --out ~/rq2-preflight-2.json
```
Save: `rq2-gpus.csv`, `rq2-gpu-procs.csv`, the discovery JSON, `rq2-preflight-2.json`. Record: GPU count and free memory (a candidate GPU has <= 1,024 MiB used and a written reservation), which GPUs RQ1 holds, the CUDA index to PCI bus to UUID mapping, the full 64-hex digest of `gemma4:12b`, Ollama version. Served context cannot be verified until G2 loads the model (`/api/ps` is empty before): preflight F3 UNVERIFIED is expected. **STOP** if `gemma4:12b` is absent from the RQ2 store, no GPU is free, or the model store is RQ1's.

## 5. Approvals (the author, in person)
Read `design-v3/APPROVAL_CHECKLIST.md`, `PRE_M6_DECISION_RULES.md`, `REVISED_STATISTICAL_ANALYSIS_PLAN.md`. The author writes each entry (`APPROVAL-YYYYMMDD-n`: area, decision, approver, role, date, evidence) into `$WS/manifests/RQ2_APPROVALS.json` by hand. **An agent never creates or edits entries.**
- **5a, before step 3:** `hermes-source-and-packaging` (Hermes 0.22.5 `bf0203a7`; zip sha256 `1577fbf33dead6912895e2bdb1b85ea72b11179647be77160de55f98d4678016`; requirements file `deploy/requirements-rq2-py314.txt` sha256 `e3a3a52fd41773f27dd35511386b392df6425ed650f9833e547ef12ab46e7ec4`; archive sha256 `48cff5963b5660c5b9ae7edd16420bbf0267f7b8d6c45e8d49c97d540c0ae9e4`; the pilot package identity printed by `rq2ctl verify --deployed`).
- **5b, after step 4 (minimum before M6):** `model-identity-and-context` (full digest, context), `thinking-mode`, `rq1-safe-isolation` (full GPU UUID, endpoint, model store, RQ1 prohibited list, placement mode). Plus the hash of the final PRE_M6 rules text recorded before G0 (decision PI-2).
Expected: preflight E1 PASS (all four areas present). Not needed yet: configs, freeze, A9.

## 6. M6 pilot
```sh
mkdir -p runtime/pilot-configs && cp scripts/pilot/configs/university-pilot.TEMPLATE.json runtime/pilot-configs/university-pilot.json
```
Fill **every** `<...>`: `endpoint.base_url` (= `$RQ2/v1`), `endpoint.approved_digest`, `isolation.approved_rq2_endpoint` (same URL), `isolation.prohibited_endpoints` (RQ1's real endpoint(s), confirmed by you), `isolation.evidence_file` (copy of `isolation-evidence.TEMPLATE.json`), `thinking.policy`, the four `approvals` ids, `alfworld.data_dir`, `rq1_repo`, `rq1_protection` paths, `run_id` (new for every attempt). **Change these template values:** `budgets.g4_max_iterations` 60 to **100**, `budgets.g6_seed_tasks` 2 to **6** (keep `g4_action_limit` 50, `num_ctx` 65536, all thresholds unchanged). Any `<...>` left makes the runner refuse. Then, one gate per command, reading each report before the next:
```sh
$R pilot runtime/pilot-configs/university-pilot.json G0     # then G1 G2 G3 G4 G5 G6 G7 G8
$RQ2_PYTHON -E scripts/pilot/run_gate.py runtime/pilot-configs/university-pilot.json --status
```
- Expected duration: G0, G1, G3, G8 minutes without inference; G2 20 probes (first model load); G4 6 episodes, G6 12, G7 1-2: about 2-6 GPU-hours in total at 300-900 s per episode (hypothetical). Plan about 24 h for the window.
- Monitor in another shell: `watch -n 30 nvidia-smi`, `tail -f ~/rq2-ollama.log`, `ls -t results/pilot/<run_id>/*/` and `gate-report.json` of the running gate. RQ1's GPUs must stay unchanged (G8 checks).
- Logs/reports: `$WS/results/pilot/<run_id>/<gate>/` (`gate-report.json`, model-call logs, `*nonhashed-realtime.json`).
- **Protect results after every gate:** copy `results/pilot/<run_id>/` off the machine, and `sha256sum` it; never delete or edit a failed run; a failed run stays as evidence.
- **Stop rules (enforced in code, do not weaken):** any mandatory gate (G0-G4, G7, G8) not PASS sets the run to STOPPED; any REFUSED/FAIL/ERROR, protocol_violation, placement FAIL, RQ1 GPU or process change, or digest mismatch: stop, copy the run directory, report. Never rerun a gate to get a better result. Any config or code change needs a new `run_id` (and rerun of G0-G8); a changed model digest needs a new approval too.
- **Interruption/resume:** run `--status`. If the machine or shell died mid-gate, the runner stops on a corrupt checkpoint rather than skipping (M5R); do not edit checkpoints. Whether to re-issue the same gate command or start a new `run_id` depends on the status output: UNVERIFIED here. Ask before improvising.
- **Safe stop:** only between gates (after a gate prints its verdict). Mid-gate, send SIGINT to the gate process only, then `--status`; never `kill -9` the Ollama server unless you started it, never stop anything of RQ1's. (Mid-gate behaviour UNVERIFIED except for G7's deliberate kill/resume.)
- Zero skill loading (G5 PARTIAL): follow `PRE_M6_DECISION_RULES.md` §5; do not improvise a prompt.

## 6b. Real concurrency test (needed before more than one confirmatory worker, and before `schedule-concurrency`)
The single-worker M6 pilot says nothing about two or four workers sharing a host. Nothing in the repository has run on concurrent GPUs. The test is `design-v3/gpu-audit/M6_CONCURRENCY_TEST_PLAN.md`; the harness is `tools/m6_concurrency_harness.py` (written, **not yet executed anywhere**; read its header first). In short: valid_seen tasks only, FULL state, stages T1 (1 worker), T2 (2 workers), T3 (4 workers, or 3), canary probes, per-episode placement and context checks, cross-talk checks, stop conditions. Run it after G4 passes and before the tier decision; add a worker only after the stage below it passed. Its record (`runtime/m6-concurrency/<run_id>/`) is copied off the machine and hashed like any pilot run. Its measured contention factor `c(N)` goes into `phase_model.py` and `tier_select.py` (`design-v3/gpu-audit/PHASE_PARALLELISM_AND_BUDGET.md`).
```sh
python3.14 -B $CLONE/tools/m6_concurrency_harness.py --help      # dry help only; the real run needs the approvals of section 5
```
**Enabling `schedule-concurrency` (valuation concurrent with streams) is allowed only if T2 (and T3 for 4 workers) passed.** Without it the shipped default runs valuation, then streams, then held-out, and the 4th GPU idles while the 3 streams run (about 3.8x on 4 GPUs for program A instead of 4x; with contention measured at M6 the loss is larger). Decide before the freeze, because it changes the experiment-config hash (`PROPOSED_PRESPECIFIED_RULES.md` rule 5.13).

## 7. After the pilot: throughput and tier
Compute the 18 per-episode `wall_seconds` (from `results/pilot/<run_id>/G4` and `G6` `*nonhashed-realtime.json`) and `t_plan`, with no code outside the stdlib:
```sh
python3 $CLONE/tools/tier_select.py select --pilot-dir $WS/results/pilot/<run_id> --gpus <usable continuously available RQ2 GPUs> \
  --start <planned confirmatory start, UTC ISO> --uplift <author decision> --daily-hours 24 --json ~/rq2-tier-decision.json
```
Check the printed note: it should say 18 timings and 6 per-task keys; if the grouping differs, pass the six per-task means yourself with `--wall-seconds` (comma separated). The tool copies `budget.measured_throughput` (upper-80% bootstrap x 1.25) and the stage schedule of `src/experiment/budget.py`; the project's own `rq2ctl scenarios/budget --measured-reports` expects a `timings` list the gate reports lack (known defect), so do not use it. Also run `python3 $CLONE/tools/tier_select.py table --lead-hours 42` for the calendar view and compare with `design-v3/SCHEDULE_AFTER_RQ1.md`. **The tier is chosen once, by throughput and GPU access only; never after seeing any result.** Record inputs and output.

## 8. Tier decision and freeze (stop BEFORE any confirmatory launch)
1. Decide the tier (A, R1, R2, R3, partial study, or later submission) with the author's written rule; if R2/R3 or partial, resolve the OPEN items in `PROPOSED_PRESPECIFIED_RULES.md` §7 first.
2. Write `protocol/RQ2_PRESPECIFIED_RULES.md` (final text from the draft; no unfinished-work marker words; every OPEN resolved) and the five configs from `scripts/m7e/configs/*.TEMPLATE.json` into `runtime/approved-configs/`.
3. `E="--experiment runtime/approved-configs/experiment.json --root runtime/exp"`; `$R config $E --bind` prints every hash; record `experiment-config`, `evaluation-config` (V and H), `stream-config`, `library-state-config`, `analysis-config` (name the sha256 of `hierarchy_v3.py`, `run_v3.py` and `device_balance_v3.py`), `gpu-allocation`, and, only if section 6b passed and the concurrent configuration is wanted, `schedule-concurrency` (names the experiment-config hash and the concurrency-test record hash): by hand.
4. `$R tasks heldout --out runtime/approved-configs/heldout-H.json` (counts and hashes only; nothing in valid_unseen is opened).
5. `$R freeze-manifest $E --deploy deploy.json` prints `freeze_sha256` (NOT FROZEN); you review `FREEZE_CANDIDATE.json`, record `protocol-freeze` naming the `experiment_id`, the full hash and the UTC time; rerun: same hash and `"verdict": "FROZEN"`.
6. Submit the confirmatory registration (`design-v3/PREREGISTRATION_PACKAGE.md` Part 2) only after step 5 and before any confirmatory episode. Nothing is submitted by an agent.
7. **STOP here** unless launching is intended. **A9** (`a9-valid-unseen-access`) is needed only before held-out access: after `$R build random_k`, `$R heldout-check` prints the H plan hash and task-file hash (REFUSED until A9); you record A9 naming both and the held-out index identity; then `heldout-check` must print `AUTHORISABLE`. The confirmatory commands themselves (`build`, `worker`, `export`) are in `docs/RQ2_AIPC_COMMAND_REFERENCE.md` §F-G and are not part of this runbook.

## 8b. Multi-worker operation: known defects D1 and D2 and the required workarounds
Two defects of the hashed engine (`design-v3/gpu-audit/GPU_DEFECT_GAP_LIST.md`) are handled by procedure, because changing `src/` would break the bundle hashes and need a rebuild and re-approval. Both were reproduced on a stubbed episode, not on GPUs.
- **D1, duplicate execution.** A worker reads the list of committed units once at start-up, so a slower worker can claim and fully re-run a unit another worker already committed, then fail with `DuplicateResult`. Exact consequences (`design-v3/gpu-audit/test_d1_duplicate_semantics.py`): no duplicate row and no overwrite (the first committed result stays); the duplicate does **not** use the first run's retries, but runs its own retry loop (up to K + 1 = 3 real episodes of GPU time) before failing; the worker process exits; its claim file stays; its last attempt stays open and is later closed as `completed` ("commit found on resume") although its result was discarded.
- **D2, STOPPED not seen.** `STOPPED` is read only at worker start-up, so after a protocol violation the other running workers keep committing units.
Procedure (rules 5.14 of the prespecified rules):
1. Start worker 1 alone; start the others only after `eval-runs/<plan>/BINDING.json` exists (avoids the first-start race on the shared files, defect D3).
2. Run each valuation/held-out worker as a loop of single-unit invocations, which re-reads the commits every time (narrows D1; in my synthetic repeat it did not close it: 1 duplicate in 5 runs). UNVERIFIED snippet, not run:
```sh
W=runtime/approved-configs/workers.json
while out=$($R worker valuation $E --worker g0 --workers $W --deploy deploy.json --max-units 1 | tail -n 1); do
  echo "$out" | python3 -c 'import sys,json; sys.exit(0 if json.loads(sys.stdin.read())["result"]["executed"] else 1)' || break
done
```
   (`valuation` becomes `heldout` for the held-out stage; keep one loop per worker id.)
3. Watch for `eval-runs/<plan>/STOPPED` (`watch -n 30 ls runtime/exp/experiments/<id>/stages/*/run/eval-runs/*/STOPPED`). If it appears, stop the other workers (only processes you started) and report.
4. If a worker dies with `DuplicateResult` or any other exit: do not delete anything. Rerun the same worker id with `--recover`; if the process is gone for good, `$R release ... --evidence '{"kind":"process-gone"}' --by <you>`. Count the event.
5. Record per stage: number of duplicate executions (units with attempt numbers above the committed record's), `STOPPED` events, recoveries, and which worker ran each unit (it is in every committed record).
6. **Disclosure text for the paper** (already in manuscript V0.2 Section 9, "Parallel execution"): fill the counts from step 5.

## 9. Analysis on real results
```sh
cd $CLONE/design-v3/analysis_v3 && python3.14 -B -m unittest test_hierarchy_v3 test_device_balance_v3 test_run_v3_device   # 40 tests must pass first
$R export $E --deploy deploy.json                       # produces rows.jsonl/csv, report.json, tables.md, COMPLETENESS.json (freeze attested)
python3.14 -B $CLONE/design-v3/analysis_v3/run_v3.py $WS/runtime/exp/experiments/<id>/stages/analysis/report.json \
  --units $WS/runtime/exp/experiments/<id>/stages/valuation/run --units $WS/runtime/exp/experiments/<id>/stages/heldout/run
```
`--units` is required (the run roots that contain `eval-runs/<plan>/commits`; paths UNVERIFIED on a real run). **Device gate:** every committed unit must carry a worker id and a full GPU UUID (read from `provenance.backend.model_label`), one worker must map to one UUID, and no unit may come from a synthetic backend. Anything else is a hard fail (exit 3, no decisions file written). An arm that ran mostly on one GPU writes the decisions marked NOT INTERPRETABLE (exit 2).
`run_v3.py` writes `report.v3-decisions.json` next to `report.json` and flags the superseded `hierarchy` block; use only the v3 file for Q2a, Q2b and the null-presence wording. Locate `report.json` under `stages/analysis` (path UNVERIFIED on a real export).

## If something fails
| Symptom | Likely cause | Action |
|---|---|---|
| Commit/tag hash differs | wrong checkout, force-push, tampering | stop; reclone; compare with the author's record |
| Archive sha256 differs | corrupt copy | recopy; compare out of band; never extract a mismatching archive |
| `verify --deployed` mismatches | wrong archive or files edited after extract | re-extract into a fresh directory; do not edit the extracted code |
| `rq2ctl deps` not OK / pip fails | missing compiler, wheel or network, Python < 3.14 | keep logs; delete only `~/rq2-venv`; DEPENDENCY_APPROVAL_SHEET §8; do not change versions |
| `gemma4:12b` missing in RQ2 store | not copied | stop; the author arranges a copy into the RQ2 store (never `ollama pull`, never use or modify RQ1's store) |
| A worker exits with `DuplicateResult` | known defect D1 (section 8b) | do not delete anything; rerun the worker id with `--recover`; count the event; check that the unit has exactly one committed row |
| Other workers keep running after `STOPPED` appears | known defect D2 (section 8b) | stop the other workers you started; report |
| `run_v3.py` exits 3 with "HARD FAIL" | device identity missing, mixed, or synthetic; or a corrupted committed unit | do not interpret anything; find the unit ids it prints; never edit the records |
| Served context < 64,000 or no `context_length` | server not started with `OLLAMA_CONTEXT_LENGTH=65536`, or an older Ollama | G2 FAILs by design; restart the RQ2 server correctly; new `run_id`; do not lower the minimum |
| CPU offload (`size_vram` < `size`) | model does not fit the GPU | G2 FAIL; needs a bigger or freer GPU; new approval and run_id |
| GPU busy or changes on an RQ1 GPU | sharing with RQ1 | stop; wait for a quiet window or a different reserved GPU; never run during RQ1 job starts or stops |
| Endpoint refused | port 11434, placeholder, or RQ1 URL in config | fix the config; new `run_id` |
| G0 refuses on approvals | register entry missing, wrong area, placeholder, or digest differs | the author fixes the entry; agent never edits it |
| ALFWorld/data identity mismatch at G0 | wrong data root or version | stop; report; do not reuse RQ1's environment |
| Preflight shows UNVERIFIED | item can only be checked at G0/G2 | expected for B7, F3, G2; not a blocker by itself |
