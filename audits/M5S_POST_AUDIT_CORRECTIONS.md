# M5S — Post-audit scientific corrections and pre-M6 readiness

- **Date:** 2026-11-15.
- **Scope:** CPU-only laptop work. One process at a time, Idle priority, 2 logical CPUs.
- **Not done:** no model, GPU, ALFWorld science, M6, protocol freeze, approvals, commits or RQ1 changes.
- **Baseline:** Git checkpoint `8d78f688aed18bea5477f486aa22644596df7ac6`, clean tree; M5R package `cc34aef6…` verified before any edit.

## Verdict: PASS (laptop-verifiable scope)

**M6 is technically ready apart from unverified university facts.** It cannot start until:
- the four approvals are recorded by a human;
- Phase A and Phase B have run.

The machine-readable summary is `results/m5s/m5s-validation-summary.json`.

## 1. Audit traceability

- **The M5Q final audit is not a file.** It was delivered in-session on 2026-11-15, as the response to the "M5Q final independent scientific audit" brief. No M5Q file exists in the workspace (M5R references only).
- That full text was available to this milestone. Each of its claims was re-checked against the repository rather than assumed.
- **40 findings** are dispositioned in `manifests/M5S_ACTION_AND_DECISION_MATRIX.json`. Each has a class (FIX_NOW / DESIGN_AMENDMENT / UNIVERSITY_VERIFICATION / POST_M6 / DATASET_LIMITATION / OPTIONAL), an evidence path and an acceptance criterion.

## 2. Corrections to the M5Q audit itself (found by re-checking)

1. **Hypergeometric claim.**
   - M5Q said RANDOM-k's expected AER/VaR "follows exactly from a hypergeometric". That holds only for per-unit wipe-out probabilities and expected counts or sums.
   - Ratios and value-weighted statistics need conditional-randomisation simulation, with value uncertainty propagated. Test T05 confirms this.
2. **Stratified template bootstrap and BCa.**
   - M5Q proposed a floorplan-stratified template bootstrap with BCa as the primary interval.
   - FloorPlan219 has only 2 templates, a degenerate stratum (flagged in T02).
   - Primary is now a CR1 cluster-robust standard error with t(38); the bootstrap and BCa are sensitivity analyses only. Synthetic coverage (T03) was 0.93 for CR1/t and 0.92 for the bootstrap.
3. **Sign-flip test.** M5Q did not state its assumption. The test is exact only for the sharp/symmetric null, needs randomised condition order, and could be broken by server prefix-cache order effects. It is studentised, with the assumptions stated (SAP §1).
4. **"Five families".** No miscount exists: H has six families (13/19/26/16/18/2; T06). M5P's "5 families" means the five estimable ones under its A2 alternative. The M5S proposal retains pick-two in the overall estimand.
5. **Room-type labels** for floorplans 10/219/308/424 are an AI2-THOR naming convention, not verified from data. They are now labelled as such.
6. **Equivalence heuristic.** M5Q's "point estimate at least 2Δ" condition is a design choice, not a standard. It is labelled as such.
7. **The GPU fix is not only documentation.** M5Q recommended a manual procedure for M6 plus a later code fix. M5S implemented the code fix now, because the procedural fallback depended on operator judgement.

## 3. Scientific corrections (PROPOSED — NOT FROZEN; none approved)

| Issue | Resolution | Where |
|---|---|---|
| A. Four held-out floorplans | Template = cluster (each of the 39 templates lies in one floorplan; verified). Floorplans are fixed strata. Primary CI: CR1/t(G−1). Studentised sign-flip p-value with assumptions. Bootstrap and BCa only as sensitivity analyses. Generalisation wording. Disclosure of RQ1 template/floorplan overlap (12/39 templates, 4/4 floorplans, 0 task IDs). Sensitivities, with FP10 exclusion labelled "removes all cool and heat tasks" | protocol proposal §2; SAP §1, §8 |
| B. Pick-two (2 tasks, FP424) | Retained in overall H; 92-task sensitivity; no standalone claim; no reweighting; value judged from V (23 tasks, 22 scenes); bias direction disclosed | SAP §8 |
| C. Redundancy and valuation | Four units, each with the claims it can and cannot support (individual / cluster / family / archived set). Additivity never assumed. Clusters labelled text similarity, not functional equivalence. M uses family and archived-set units; cluster LOO (771) and individual LOO (1,137) are in S or optional | protocol proposal §4–5; budget |
| D. Controls | FULL, EMPTY, BLANKED, FAMILY-REMOVED, NATIVE, RANDOM-k defined. What FULL − EMPTY (library *presence*, including the 5,011-character instruction block) and FULL − BLANKED (procedural content under a placebo) each measure. Residual differences listed | protocol proposal §3 |
| SAP 1–7 | Paired task-level estimands with pairwise completeness. Coverage-loss error replaces the "any member archived" AER. VaR-as-sum-of-LOO dropped. Matched RANDOM-k with a conditional randomisation null. Gatekeeping options A and B (not approved). Seven outcome classes, with violation overriding success, K = 2 retries, differential missingness and bounds. Equivalence removed from the primary analysis, with six conditions stated for an optional objective. No invented pilot discordance | SAP §1–7 |
| Program | Formulas re-derived and reproduced by script (N_M = 1,288 + 270λ; N_S = 3,277 + 270λ). Non-redundancy table. GPU-hours vs wall-clock. Feasibility rule from G6 throughput and a written reservation. Budget-only scope by default. H untouched until freeze | budget |
| Claim narrowing | M answers the original RQ2 only at the family-coverage and archival-state level; stated explicitly (DECISION D-RQ) | protocol proposal §1; budget §7 |

**BLANKED validity (genuine Hermes 0.22.5 from the zip; no model; `results/m5s/blanked-check-1/summary.json`):**
- the native index is byte-identical for FULL and BLANKED;
- EMPTY's index is the empty string;
- `skill_view` succeeds for 50/50 skills in both conditions, with identical frontmatter, identical telemetry and 0 warnings;
- the only differing returned field is `skill_dir`, an artifact of using two different home paths in the check.

**Not established:**
- token parity: characters are matched within 12 per skill, but there are 26% fewer words, and no tokenizer is available offline;
- behavioural neutrality of the placebo sentence.

Both are to be measured.

## 4. Engineering corrections

**Positive GPU placement** (`src/pilot/gpu_placement.py`, wired into `scripts/pilot/run_gate.py`):
- The approved full GPU UUID must appear verbatim in the `rq1-safe-isolation` approval. An index or MIG device is refused, and an RQ1 GPU as the reservation is refused.
- The RQ2 server's `CUDA_VISIBLE_DEVICES` must equal that UUID exactly. This is checked at G0 and every live gate.
- G0 records that residency is **not** verifiable before a load.
- At G2, snapshots are taken before the first probe and after the probes and sentinel.
  - In `process` mode, positive attribution requires an RQ2-family PID on the approved UUID holding ≥ 0.9 × `size_vram`, and nothing foreign there.
  - In `binding-and-delta` mode, which needs approval, the requirements are: the binding, an idle and unloaded baseline, the memory delta, and quiet other GPUs, including RQ1's.
  - The verdict is a mandatory check in the G2 preflight; the context and offload checks remain.
- Before G4/G6/G7, the placement is re-checked. A reload is re-verified around the warm-up. Evidence is written to gate reports.
- The runner never starts, stops or unloads models (M5R R11 still passes).

**Pilot package:**
- New identity `manifests/M5S_PILOT_PACKAGE.json`, `929b7aff143e1f009930afae1f109c6d20c391c710371b404a346a1b7b788c74` (35 files).
- Changed files: `scripts/pilot/run_gate.py` and `src/pilot/code_identity.py` (manifest constant). Added: `src/pilot/gpu_placement.py`.
- The M5R versions are archived byte-exact in `archive/m5r-pilot-package/`, and their hashes are verified against the unchanged M5R manifest. M5R results stay attributable to `cc34aef6…`.
- Old run states bound to M5R code are refused for resume, as designed.

**Phase A discovery** (`scripts/m5s/phase_a_discovery.py`): stdlib only; prints JSON; writes nothing; sockets are blocked; a fixed subprocess allow-list is enforced; secrets and full command lines are never printed; ollama is only ever run as `--version` against an unreachable host, and only on request. It can be streamed over ssh, so nothing is created on the workstation. Procedure: `docs/RQ2_UNIVERSITY_PREAPPROVAL_DISCOVERY.md`.

**Documentation:**
- New current guide: `docs/RQ2_M6_SAFE_EXECUTION.md`.
- Prominent supersession notices were added (+3 lines each; content untouched) to:
  - `protocol/RQ2_GPU_PILOT_SPEC.md`: `num_ctx` 32768; bare `ollama` commands that default to 11434;
  - the M5A and M5P checklists;
  - the M5R checklist: GPU index;
  - the four M5A protocol drafts.
- The decision register received an M5S section (append-only). The README status was updated.
- The isolation-evidence template now documents `placement_mode` and the UUID requirement.

**Stream telemetry:** specified in `protocol/RQ2_STREAM_LIFECYCLE_SPEC.md`:
- the exact current guard behaviour;
- checkpointed (C, L, U, t, E) state with a hash chain;
- the per-task telemetry rule;
- idempotent curator passes;
- crash recovery without double counting;
- nine required M7 tests.

The pilot guard is **unchanged**.

**Analysis reference code:** `src/analysis/rq2_stats.py` (stdlib), validated only on synthetic fixtures. It is not part of the pilot package.

## 5. Tests

| Suite | Result |
|---|---|
| M5S placement S01–S08 (mocked `nvidia-smi`, `/proc`, Ollama) | see the summary JSON |
| M5S discovery D01–D06 (fake `/proc`, store, `nvidia-smi`) | see the summary JSON |
| M5S statistics and budget T01–T06 (synthetic) | see the summary JSON |
| M5S documents and preservation V01–V04 | see the summary JSON |
| M5R regression `tests/m5r` (20) against M5S code | see the summary JSON |
| Real runner, unedited template, G0 | REFUSED before network; nothing written |
| BLANKED native-format check (genuine Hermes) | see §3 |

**Superseded development runs:**
- `results/m5s/scratch-discovery-1` and `-2`: 4 errors from a case-sensitive `.EXE` allow-list match, then 1 failure from a test-side normalisation bug; both fixed.
- `scratch-placement-1`, `scratch-discovery-3` and `scratch-stats-1` are the first passing runs.
- The final evidence is the `final-*` runs named in the summary.

**Not run:**
- `scripts/m5r/runner_refusal_check.py`: it rewrites committed `results/pilot/m5r-refusal-*` states (finding Q-F10). Its coverage is replaced by R21, S06/S07 and the template smoke test.
- Anything needing live hardware: real `nvidia-smi` and `/proc` behaviour, `/api/ps` fields, the sentinel, ALFWorld, the `openai` SDK.

## 6. Unresolved or pending

- University facts: Phase A, G0–G2.
- Token parity of BLANKED.
- Pilot-dependent decisions: λ, R/D/s, D15, A12, the A13 rate.
- M7 implementation: streams, state builder, valuation runner, H runner and frozen analysis.
- All approvals: see the decision sheet.

## 7. Preservation

- The Git checkpoint is intact: HEAD is unchanged, and nothing was committed.
- M0 inputs, M1–M5R results, audits and manifests, the pilot results and the approvals register are unchanged (test V04).
- RQ1 module hashes in the M5S package equal those in M5R.
- No file outside `rq2-workspace` was modified (see the summary JSON).
- Disposable BLANKED homes are under the git-ignored `runtime/m5s-blanked-check/`.
