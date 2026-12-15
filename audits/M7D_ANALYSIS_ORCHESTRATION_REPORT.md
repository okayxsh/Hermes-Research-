# M7D — Statistical Analysis, Four-GPU Orchestration and Experiment Management: Report

Date: 2026-11-28 · M7C commit: `5dfbf875359f49a675bd6060479bb10e51b42a68` · **M7D is not committed.**
Designation of every execution: **SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE.**
Package: `manifests/M7D_PACKAGE.json` (`c8ea6d462106b224a3929dc22e6bab4e86b39967c416a7a3bcc15607e3b00c6a`, 33 entries). Spec: `protocol/RQ2_ORCHESTRATION_AND_ANALYSIS_SPEC.md`. Runbook
and M7E requirements: `docs/RQ2_M7E_RUNBOOK.md`. Validation: `results/m7d/m7d-validation-summary.json`.

**Verdict: PASS (engineering scope).** All mandatory M7D tests pass, and M7C was committed and re-verified after the
commit. Real-hardware items stay unvalidated by design (§9).

## 1. M7C checkpoint
* **Focused review fixes** (made before the commit, re-tested, documented in the M7C report). They concern claim
  takeover, foreign attempts and the exclusive worker lock. E06 could not reveal them because its two worker processes
  ran sequentially:
  1. `recover` took over every worker's claims; now it takes over only this worker's own;
  2. a resuming worker closed other workers' in-flight attempts; now it closes only its own;
  3. the worker lock was not exclusive; now it is O_EXCL.
* **Amendment-aware M5S regressions** (`tests/m7c/test_m7c_amendments.py`); the originals are unchanged:
  * A01 (S08): every original property holds for the M5S package, and the M5S identity `929b7aff…` is recomputed from
    preserved bytes;
  * A02 (V04): the pinned checkpoint is an ancestor, and no protected file was modified, deleted or renamed;
  * A03: tampering is detected.
* **Commit and re-verification.** Committed as `feat(rq2): implement paired evaluation runners and portable dependency
  bundle`, not pushed. The pre-commit native run had one failure, E07, caused only by 6 untracked additive regression
  files. The post-commit rerun (`results/m7c/postcommit-native`) passed 7/7, with no network attempts.
* **Line endings.** Validation-summary hashes are LF-normalised, so a git checkout cannot break them. The M7D test
  runner writes LF.

## 2. Statistics (`src/analysis/rq2_analysis.py`, known answers in `tests/m7d/test_m7d_stats.py`)
* **Contrasts:** FULL−EMPTY, FULL−BLANKED, BLANKED−EMPTY, FULL−FAMILY_REMOVED and FAMILY_REMOVED−EMPTY on V;
  FULL−EMPTY, NATIVE−FULL, NATIVE−RANDOM_K, RANDOM_K−FULL and (Option B) FULL−BLANKED on H. Pairing is on `pair_id`,
  with pairwise completeness.
* **Reported per contrast:** completion rates, paired risk differences, CR1 template intervals with t(G−1), discordant
  tasks, secondary McNemar, effective counts and design effect, per-family results (held-out pick-two suppressed),
  per-replicate results, and a separate policy-level summary.
* **Aggregation:** seeds are averaged within task, draws within replicate, and replicates per task. They are never
  counted as task observations.
* **Configuration:** weighting is explicit (task or equal-family).
* **Sensitivities:** stratified CR1 with t(G−H), CR2, unstratified bootstrap, pick-two exclusion, equal-family weights
  excluding pick-two, floorplan exclusion with a confounding warning, missing bounds, and per-replicate estimates.
* **Hypothesis tests:** studentised sign-flip with its assumptions checked; Option A/B hierarchy with Holm (labelled
  PROPOSED); equivalence refused without an approved margin.
* **Known answers:**
  * S01: Δ = 1/3 with CR1 Var = (4/3)(10/9)/36, identical to the M5S estimator;
  * S02: equal-family 2/9, family exclusion 1/2, hand CR2, stratified df 2;
  * S03: nested draws 0.25/3, NATIVE−FULL −0.5/3, per replicate 0.5/3 and 0;
  * S04: on the H structure, df 38 primary, 35 stratified, and the 2-template floorplan flagged;
  * S05: worst/best bounds including uncommitted units, Clopper–Pearson reference values;
  * S06: Holm textbook example;
  * S07: exact sign-flip p = 2/8.
* **Dependence review (spec §2.4).** The SAP CR1 is conservative under fixed strata (kept as primary; stratified
  version as sensitivity). Most importantly: **NATIVE and RANDOM states are common shocks across tasks**, so template
  intervals are conditional on the realised terminal states and draws. Policy-level claims need between-stream
  variation (R = 3 gives 2 df), and random-archival variability belongs to the Q1 randomisation test.

## 3. Archival effectiveness (`src/analysis/archival.py`)
* **Coverage:** groups are lost only when every member is unavailable. Exact hypergeometric quantities are separated
  from simulated ones (A02: P = 0.0582 for 3 of 50 at k = 20; 0 if a member is protected).
* **Family values and Q1:** family values come from V with template CIs and bootstrap draws. The Q1 test uses the
  same value rule for T and its null (an SAP clarification), excludes degenerate replicates, and reports value
  uncertainty as a p-value distribution.
* **What is never reported:** a value-at-risk sum or individual-skill importance (A03).
* **Separation:** final-state results and the trajectory (passes, reactivations, demand vs activity) are reported
  separately (A04).

## 4. Missing outcomes and provenance
`validate()` refuses all of the following before computing anything (S08):
* duplicate units, rows outside the plan, and plan/model/state-hash mismatches;
* mixed engine, pilot or model identities, and model or budget differences across plans;
* inconsistent y or outcome class;
* corrupted committed results;
* in scientific mode: synthetic provenance, unanchored configurations and broken ancestry.
Condition-specific state differences pass. Uncommitted planned units become explicit missing rows and are never
silently omitted.

## 5. Orchestration (`src/experiment/controller.py`)
* **DAG:** base states → V → streams → NATIVE → RANDOM-k → H (gated) → analysis. Completion is re-verified from disk
  every time.
* **Binding:** the experiment configuration, the stage configurations, the M7A–M7D packages and the pilot identity.
  Plans are deterministic.
* **N01**, with genuine Hermes episodes, ran the whole synthetic experiment to `complete`:
  * the four premature stage starts were refused;
  * two workers split V;
  * two stream replicates ran through the claim queue;
  * the partial state was never reported as complete;
  * a changed configuration refused to resume.

## 6. Four-GPU readiness
* **Workers:** 1–4 workers. Each needs an approved GPU UUID, a dedicated endpoint, its own model store and runtime
  root, and evidence. Refused (O01): RQ1 resources, port 11434, shared or nested resources, unapproved workers, GPUs
  that have disappeared.
* **Scheduling:** independent units use exclusive per-unit claims. A stream is one claim, so its episodes run
  sequentially. Decisions are recorded.
* **Concurrency tests:**
  * O02: 4 simulated workers on 24 items, each executed exactly once. This test found and fixed a Windows unlink race
    and a claim-after-done window.
  * O03: per-stream episodes strictly ordered and never overlapping.
* No perfect scaling is assumed (one request per server; streams are a sequential critical path).

## 7. Recovery and isolation
* **Release needs evidence; timeouts and heartbeats never suffice.**
  * O04: a live process cannot be released; a remote claim needs an attestation naming host and pid.
  * O05: only the dead worker's attempt is closed.
* **N04, with genuine episodes:**
  * a GPU that disappears halts the worker before the next episode, and a restart is refused at preflight;
  * the heartbeat release is refused and the attestation release accepted;
  * a different worker completes the plan exactly once. The plan binding is worker-independent.
* **M7C isolation fixes**: see §1.

## 8. Production adapter integration (implemented; live execution locked)
* **ProductionBackend** reuses the pilot's checks unchanged:
  * endpoint safety;
  * the four approvals, with GPU UUID and endpoint named verbatim;
  * isolation evidence vs the measured server and GPU binding;
  * approved digest via `/api/tags`;
  * ALFWorld dataset identity and readiness, with `valid_seen`/`train` only and `valid_unseen` refused;
  * per-episode `/api/ps` re-check and positive GPU placement, including one verified warm-up load (persisted per
    worker);
  * endpoint-reported token usage (withheld if incomplete), per-call latency and wall time.
* Hermes's own client is used against the approved endpoint, and the worker installs a socket allow-list.
* **BackendEvalRunner** and **LiveStreamRunner** subclass the committed runners. No M7A–M7C file changed (N05:
  `git diff` empty). N03 found that live streams lacked the worker preflight; fixed.
* **Local validation is injected-transport only (O08, N02, N03):**
  * injection makes the backend structurally synthetic;
  * a synthetic plan is refused on a real backend;
  * the real path is refused on this laptop (no `/proc`).
* **Deployment:**
  * `rq2ctl` covers every stage, with fail-closed prerequisites;
  * `rq2.sh` is the Linux wrapper;
  * `make_deploy_package.py` builds the package (git bundle of the committed HEAD + sha-verified Hermes zip +
    manifest; refused while code is uncommitted);
  * `rq2ctl verify` includes the RQ1 bundle import probe (C01–C05).
* **Finding:** `rq2ctl deps` shows the laptop has **no `openai` SDK** and several packages below the Hermes `uv.lock`
  pins (anyio, tqdm, typing-extensions, pyyaml, certifi, idna; jiter, distro and sniffio absent). Offline runs never
  build the real client, so nothing so far depended on them. A real worker needs the pinned set on the target (an M7E
  requirement).

## 9. Test results

| Run | Result |
|---|---|
| `results/m7d/final-pure` (S01–S09 statistics, A01–A04 archival, O01–O08 orchestration/production gating) | 21/21 PASS |
| `results/m7d/final-cli-2` (C01–C05 operator CLI and deployment package) | 5/5 PASS |
| `results/m7d/final-native` (N01–N05, genuine Hermes 0.22.5, 580 s, 0 network attempts) | 5/5 PASS |
| `results/m7c/postcommit-native` (M7C E01–E07 after the commit) | 7/7 PASS |
| Regressions: M7C pure + amendments + bundle / M7A pure / M7B pure | 14/14, 10/10, 7/7 PASS |
| Regression M5S | 22 PASS, 2 expected FAIL (S08, V04; amendment-aware A01/A02 pass) |

No tests were skipped. Earlier development runs (kept under `results/m7d/dev-*`, `final-cli`) failed for the defects
listed in the validation summary, all fixed:
* the scheduler unlink race;
* the claim-after-done window;
* missing stage directories;
* live streams without preflight;
* the status line length;
* the `deps` probe isolation;
* two test-expectation errors.
Synthetic examples are in `results/m7d/examples/`.

## 10. Not validated
* Linux deployment and the bundle transfer on the target.
* The real Ollama request contract, endpoint token fields, and `/proc` + `nvidia-smi` measurement.
* Positive placement on a real load.
* ALFWorld 0.4.2 data identity and adapter readiness.
* Throughput.
* More than two concurrent worker *processes* (threads simulate four).
* Held-out access, which stays refused until A9, the protocol freeze and the M7E gated adapter.

## 11. Preservation
* No tracked file differs from the M7C commit.
* The M7C package and the amended pilot identity verify.
* RQ1 equals the bundle and was only read.
* The approvals register is unchanged and empty.
* `~/.hermes` is absent.
* Not done: no university contact, inference, GPU use, push or protocol freeze.
* All runs used Idle priority on two CPUs, one process at a time.
