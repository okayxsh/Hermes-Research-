# RQ2 AIPC command reference (M7E)

For: the operator on the AIPC. Run every command from the extracted `rq2-workspace/` directory.

Conventions:
- Set the wrapper once per shell:

  ```sh
  export RQ2_PYTHON=<rq2-venv>/bin/python
  R="sh scripts/m7e/rq2.sh"
  ```
- `<...>` marks a value to fill in.
- Exit codes: 0 ok, 2 failed check, 3 refused, 4 worker halted before an episode (safe to `--recover`).

## A. Read-only discovery

| What | Command |
|---|---|
| GPU UUIDs, usage, processes | `nvidia-smi --query-gpu=index,uuid,name,memory.used,memory.total,utilization.gpu --format=csv` and `nvidia-smi --query-compute-apps=pid,gpu_uuid,used_memory --format=csv` |
| RQ1 / Ollama processes and ports | `ps -eo pid,user,etime,args \| grep -i [o]llama` and `ss -ltnp 2>/dev/null \| grep -i ollama` |
| Environment of a server process (its GPU and model store) | `tr '\0' '\n' < /proc/<pid>/environ \| grep -E 'CUDA_VISIBLE_DEVICES\|OLLAMA_'`, only for your own processes |
| Full read-only discovery report | `$R discover --models-dir <rq2-model-store> --alfworld-data <alfworld-dir> --python python3.14 > ~/rq2-discovery-$(date +%F).json` |
| Model manifest identity without loading the model | `$R discover --models-dir <rq2-model-store> --model <tag> --hash-model-blob` |
| Python, compilers, Ollama | `python3.14 --version; gcc --version; g++ --version; cmake --version; OLLAMA_HOST=127.0.0.1:<RQ2_PORT> ollama --version` |
| Disk space | `df -h <rq2-dir> <rq2-model-store>` |

## B. Deployment verification

```sh
sha256sum -c rq2-deploy-<id>.zip.sha256          # B1 compare with the hash in the release record (out of band)
mkdir ~/rq2 && cd ~/rq2 && unzip -q ../rq2-deploy-<id>.zip && cd rq2-workspace
python3.14 -E -B scripts/m7e/rq2ctl.py verify --deployed            # B2 (before the venv exists, any python3.14)
python3.14 -m venv ~/rq2-venv && . ~/rq2-venv/bin/activate && export RQ2_PYTHON=~/rq2-venv/bin/python   # B3 dedicated, ACTIVATED
$R deps                                           # before install: NOT READY, lists every missing pin
# B3 install (ONLY after the hermes-source-and-packaging approval): 64 exact packages, no resolver, low priority,
# two CPUs (fast-downward-textworld runs `make -j<all cores>`; jericho runs `make -j 4`); needs PyPI access
nice -n 19 taskset -c 0,1 pip install --no-deps \
  anyio==4.14.2 certifi==2026.10.19 distro==1.9.0 h11==0.16.0 httpcore==1.0.9 httpx==0.28.1 idna==3.19 \
  jiter==0.16.0 openai==2.24.0 pydantic==2.13.4 pydantic-core==2.46.4 pyyaml==6.0.3 ruamel.yaml==0.18.16 \
  sniffio==1.3.1 snowballstemmer==3.1.1 tqdm==4.70.0 typing-extensions==4.16.0 \
  -r deploy/requirements-rq2-py314.txt > ~/rq2-pip-install.log 2>&1; echo "pip exit $?"
pip check
$R deps                                           # B4 must print "verdict": "OK"
$R verify --deployed                              # again, with the venv interpreter
$RQ2_PYTHON -E -B scripts/m7e/run_tests.py results/m7e/aipc-smoke-pure test_m7e_pure        # B5 CPU smoke
$RQ2_PYTHON -E -B scripts/m7e/run_tests.py results/m7e/aipc-smoke-freeze --hermes test_m7e_freeze
$RQ2_PYTHON -E -B scripts/m7d/run_tests.py results/m7d/aipc-smoke-pure test_m7d_stats test_m7d_archival test_m7d_orchestration
```

**If B3 or B4 fails:** stop and follow the recovery procedure in the [dependency sheet §8](RQ2_DEPENDENCY_APPROVAL_SHEET.md#8-failure-recovery):
- Keep `~/rq2-pip-install.log` and the `pip check` / `deps` output.
- Remove **only** the RQ2 venv:

  ```sh
  deactivate; rm -rf ~/rq2-venv
  ```
- Report. Never retry with other versions or without `--no-deps`.

## C. Approved worker preparation (repeat per GPU; g0..g3)

```sh
# one RQ2 Ollama server per approved GPU; never port 11434; never RQ1's model store
CUDA_VISIBLE_DEVICES=<GPU-UUID> OLLAMA_MODELS=<store-gN> OLLAMA_HOST=127.0.0.1:<PORT-N> OLLAMA_NUM_PARALLEL=1 \
  OLLAMA_CONTEXT_LENGTH=65536 OLLAMA_KEEP_ALIVE=-1 nohup ollama serve > runtime/workers/gN/ollama.log 2>&1 &
curl -s http://127.0.0.1:<PORT-N>/api/tags          # digest check only; never /api/generate by hand
cp scripts/m7d/configs/workers.TEMPLATE.json workers.json        # fill: worker_id, gpu_uuid, endpoint, models_dir, evidence
cp scripts/m7e/configs/deploy.TEMPLATE.json deploy.json          # fill: model, digest, alfworld, approvals, pilot
$R workers --config workers.json --measure
$R preflight --workers workers.json --deploy deploy.json --worker gN --stage valuation
```

## D. M6 pilot (one gate per command; read the report before the next)

```sh
cp scripts/pilot/configs/university-pilot.TEMPLATE.json runtime/pilot-configs/university-pilot.json   # fill every <...>
$R pilot runtime/pilot-configs/university-pilot.json G0      # then G1 ... G8, one at a time
$RQ2_PYTHON -E scripts/pilot/run_gate.py runtime/pilot-configs/university-pilot.json --status
```

Reports are written to `results/pilot/<run_id>/<gate>/gate-report.json`. Copy that directory off the machine after each gate.

## E. Scientific configuration and protocol freeze (nothing confirmatory runs before E7)

```sh
E="--experiment runtime/approved-configs/experiment.json --root runtime/exp"
$R scenarios --measured-reports results/pilot/<run_id>/G4/gate-report.json results/pilot/<run_id>/G6/gate-report.json \
   --start <UTC start> --out runtime/plans/scenarios.json
$R budget --measured-reports <G4 report> <G6 report> --reservations reservations.json --now <UTC now> [--program stronger]
# E1 researcher writes protocol/RQ2_PRESPECIFIED_RULES.md (adaptive rules; frozen with the protocol)
# E2 researcher writes runtime/approved-configs/{experiment,valuation,heldout,stream,analysis}.json from scripts/m7e/configs/
$R config $E --bind                                                # E3 prints every hash to approve; researcher records them
$R tasks heldout --out runtime/approved-configs/heldout-H.json     # E4 the path named in experiment.json; counts + hashes only
$R freeze-manifest $E --deploy deploy.json                         # E5 prints freeze_sha256 (NOT a freeze); verdict NOT FROZEN
# E6 researcher reviews runtime/exp/experiments/<id>/FREEZE_CANDIDATE.json and records protocol-freeze; the decision names
#    the experiment_id AND the full freeze_sha256 (+ UTC time). Same-day re-freeze: also name the superseded approval id.
$R freeze-manifest $E --deploy deploy.json                         # E7 SAME hash and "verdict": "FROZEN"; log the UTC time
$R config $E                                                       # missing: only a9-valid-unseen-access (+ standing held-out note)
```

Before E7 prints `FROZEN`, every confirmatory command below refuses with exit 3: `build`, `worker` and `export` on the experimental experiment. The refusal is enforced in code.

## F. Confirmatory execution (only after E7)

```sh
E="--experiment runtime/approved-configs/experiment.json --root runtime/exp"
D="--deploy deploy.json"
W="--workers workers.json $D"
mkdir -p runtime/logs
$R build base_states $E $D                                          # re-verifies the freeze; stamps the stage
$R worker valuation $E $W --worker g0 2>>runtime/logs/g0-valuation.err; echo "g0 valuation exit $? $(date -u +%FT%TZ)"
$R worker streams   $E $W --worker g0 2>>runtime/logs/g0-streams.err;   echo "g0 streams exit $? $(date -u +%FT%TZ)"
#   one shell/tmux pane per worker (g0..g3); each streams call claims ONE replicate and runs it to its end
$R build native_states $E $D
$R build random_k $E $D
$R heldout-check $E $W --worker g0     # REFUSED until A9; prints plan_sha256 + task_file_sha256 for the A9 decision (opens nothing)
# researcher records a9-valid-unseen-access naming plan_sha256, task_file_sha256 and the held-out index identity
$R heldout-check $E $W --worker g0     # must print AUTHORISABLE (also re-verifies pilot + freeze)
$R worker heldout $E $W --worker g0 2>>runtime/logs/g0-heldout.err; echo "g0 heldout exit $? $(date -u +%FT%TZ)"
$R status $E                                                        # phone-friendly; --json; `unfrozen` = never counts
$R worker <stage> $E $W --worker gN --recover                       # resume after an interruption
$R release $E --stage valuation --unit-key <u-...> --evidence '{"kind":"process-gone"}' --by <name>
```

## G. Results

```sh
$R status $E          # every stage must be complete
$R export $E --deploy deploy.json   # rows.jsonl/.csv, report.json, tables.md, figure, COMPLETENESS.json (+ freeze attestation)
tar czf ~/rq2-results-$(date +%F).tgz runtime/exp/experiments/<id>/EXPERIMENT_BINDING.json runtime/exp/experiments/<id>/stages/analysis
```
