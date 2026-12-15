# M5A — Readiness report and December scope

- **Date:** 2026-11-14.
- **Scope:** a CPU-only research-design milestone. No real-model inference, no real ALFWorld, no scientific outcomes.

**Verdict: PASS (design milestone).**
- Contrasts and estimands are defined.
- Split roles are separated (provisional pools; university checks listed).
- Assumptions are identified (`manifests/M5A_OPEN_DECISIONS.json`).
- A bounded pilot is fully specified with gates and thresholds.
- The transfer checklist is actionable.
- Live dependencies remain labelled UNVERIFIED.
- Evidence is preserved (§4).

## 1. Readiness audit (verified against the M0–M4B artifacts)

| Component | Status | Evidence |
|---|---|---|
| Preserved RQ1 inputs and 50-skill corpus | **Verified working** | M0: 61/61 hashes; M2: 50 packages, digest `ee2f24b1…` |
| Native curator semantics (0.22.5) | **Verified working** (native code, synthetic fixtures) | M1 35/35; M3 S1 7/7, S3 9/9 |
| Virtual clock and independent reference policy | **Verified working** | M3: 1,120/1,120 parity cases, 0 leaks, byte-identical re-run |
| Native skill import and adoption | **Verified working** | M2 16/16; M3 L2 byte-identical virtual start state |
| Genuine Hermes agent loop (skills) | **Scripted model only** | M4A 9/9 (two deterministic runs) |
| Hermes ↔ RQ1 ALFWorld tools, episode driver, conditions, logging, checkpoint | **Scripted model + FakeALFWorld only** | M4B 16/16 in both orders; 36/36 artifacts identical |
| Real-model adapter (Ollama / gemma4:12b through Hermes's provider path, `openai` SDK present) | **Missing / UNVERIFIED** | Not implemented or run. `openai` is not installed on the laptop |
| Real tool-calling by the model | **UNVERIFIED** | Gate validator only (`src/pilot/toolcall_gate.py`, 2 CPU tests, 8 classes) |
| Real ALFWorld 0.4.2 (`alfworld_v042` adapter) through the driver | **Missing / UNVERIFIED** | ALFWorld/TextWorld not installed locally; no game data |
| Task pools | **Provisional / UNVERIFIED** | Built from RQ1 manifest identifiers; university data-root identity unchecked |
| Hermes install on the university machine | **UNVERIFIED** | The prospective file reports only the version string "0.22.5" |
| Zip-import accommodations (discovery scan, M4A §2) | Laptop-only | Must be disabled on a normal install (G1) |

**A live-model or real-environment dependency is never marked ready because scripted tests passed.**

## 2. What M5A produced

- **Protocol drafts:** `protocol/RQ2_PROTOCOL_DRAFT.md`, `RQ2_TASK_SPLIT_PLAN.md`, `RQ2_EXPERIMENT_DESIGN.md`, `RQ2_STATISTICAL_ANALYSIS_PLAN.md`, `RQ2_GPU_PILOT_SPEC.md`.
- **Open decisions:** `manifests/M5A_OPEN_DECISIONS.json`, 19 entries, each PROPOSED, UNVERIFIED or REQUIRES APPROVAL.
- **Checklist:** `docs/UNIVERSITY_GPU_PILOT_CHECKLIST.md`.
- **Pool analysis:** `scripts/m5a/task_pool_analysis.py` writes `results/m5a/task-pool-analysis.json`. It reads identifiers only; no outcomes.
- **Pilot tool-call gate:** `src/pilot/toolcall_gate.py` and `tests/m5a/test_toolcall_gate.py` (2/2 pass, `results/m5a/toolcall-gate-tests.log`).

**Key design facts found in M5A:**
- The held-out pool H has **94 tasks** but only **4 scenes**, and those are the same 4 scenes RQ1's evaluation used, because `valid_unseen` has only 4 scenes.
- H has **2 pick-two tasks**, so pick-two is non-estimable in H (D10b).
- All pools are disjoint by task ID, and from the 50 skill-source tasks.

## 3. December scope (deadline 2026-12-31): dependency-aware plan

**Essential for a minimum defensible JAAMAS paper:**
1. native agent behaviour on real tasks;
2. independent causal value (cluster removal on V);
3. authentic native inactivity archival from activity streams;
4. matched RANDOM-k;
5. held-out paired evaluation on H;
6. reproducible analysis from saved logs.

**Deferrable:**
- description-salience experiments;
- the value-aware oracle;
- daily-cadence and uniform-mix sensitivities;
- threshold sensitivity grids;
- LLM consolidation;
- the 0.21.2 comparison;
- additional models.

**Dependency order.** Calendar weeks are indicative only: **no GPU runtime is assumed until G6 measures it.**

| Step | Depends on | Indicative window |
|---|---|---|
| Approve D1/D2/D4/D9/D10b/D13/D15; transfer workspace | — | week of 16 Nov |
| Pilot G0–G1 (no GPU), then G2 (probes) | approvals; university access | week of 16 Nov |
| Implement the real-model adapter and the real-adapter path (M5B), reviewed | G2 ≥ PARTIAL | week of 16–23 Nov |
| Pilot G3–G8 | M5B | week of 23 Nov |
| Freeze pools, schedule and SAP; power simulation | G6 | end of Nov |
| Value estimation (V) **in parallel with** activity streams (S) | freeze | early–mid Dec |
| Held-out evaluation (H): FULL / NATIVE / RANDOM-k | NATIVE states frozen | mid Dec |
| Analysis and writing | all of the above | from mid Dec |

**Main schedule risk.** If G2 fails, or G5 shows no skill use, the confirmatory design can't proceed as planned. The fallback REQUIRES APPROVAL; it's not decided here.

## 4. Preservation

M5A created only new files in `protocol/`, `docs/`, `scripts/m5a/`, `src/pilot/`, `tests/m5a/`, `results/m5a/`, `manifests/M5A_OPEN_DECISIONS.json` and this report. It also made small edits to `README.md` and `protocol/DECISIONS.md`, which are living documents. Verification results are in `audits/m5a-evidence-*`.
