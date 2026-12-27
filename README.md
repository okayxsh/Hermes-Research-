# Code for "When Should an Agent Forget? Evaluating Inactivity-Based Skill Archival in Persistent LLM Agents"

This branch holds the experiment code that ran the study's confirmatory stages.

- `src/pilot/driver.py` and `src/m4b/episode_driver.py` include the prompt amendment of 17 December 2026: one sentence added to the task message.
- The manifests in `manifests/` describe the version before that amendment. The amended package identities are: pilot
  `0185b650aa59b3b122dd4265bcec819681a43db678f7614f3f2b8e9a957dbd9a`, M7B `66d32a75403b5e91105aa98d8a5b871c706a19cdfceb834c253198d7ce2cfff7`,
  M7C `e42cf7c83a6786d44b1484ceb4687b4a1387895d09818efa35d0d21e4238576f`, M7D `c699ed4b3f4f0d44205f52bca4011a426a1b561b8f953cc97f6ff78046ade9a8`,
  M7E `a17276f63d5111dd30d81f324781cd5fb8a60c5245713b66d61e2dce03f17021`.
- The analysis driver, model files, ALFWorld data, Hermes Agent source and results are not included.
- Licence: MIT (see `LICENSE`).

**Everything below is the project status of 29 November 2026, kept as history.** It predates the experiment and uses an earlier wording of the
research question.

---

# RQ2 workspace — skill curation value (JAAMAS paper)

**Research question (RQ2):** How accurately do autonomous skill curation systems reflect actual skill value, and what is the measurable impact on task performance when low-frequency but high-importance skills are incorrectly archived?

Target venue: *Autonomous Agents and Multi-Agent Systems* (JAAMAS). **Hard deadline: everything (experiments, analysis, manuscript, co-author review) completed by 19 December 2026** (supersedes 31 December).

## Current status (M7E, 2026-11-29)

**No RQ2 scientific result exists. The M6 real-model pilot has not run. The protocol is PROPOSED, not frozen. `manifests/RQ2_APPROVALS.json` is empty.**

| Layer | State |
|---|---|
| M7A library states, M7B streams, M7C paired evaluation | committed (`79a0b4f`, `394a485`, `5dfbf87`) |
| M7D statistics, orchestration, multi-worker scheduling | committed (`82cf6c6`) |
| M7E production integration and deployment readiness | stage-bound production backend; gated held-out adapter (fails closed); production live streams; real V/S task files; deployment archive and verifier; Python 3.14 environment specification; deadline scenarios; complete synthetic rehearsal through the CLI. Report: [audits/M7E_FINAL_INTEGRATION_REPORT.md](audits/M7E_FINAL_INTEGRATION_REPORT.md) (§12: release checkpoint). Release hardening: [audits/M7E_RELEASE_HARDENING_REPORT.md](audits/M7E_RELEASE_HARDENING_REPORT.md) |
| Deployment-ready (verified on this laptop with injected transport and synthetic data) | everything above |
| Hardware-validated (AIPC) | **nothing yet**: Linux install, ALFWorld 0.4.2 on Python 3.14, the real Ollama endpoint, GPU placement, throughput and held-out access are all pending |

**Protocol order (release checkpoint):** the primary protocol is frozen at the end of stage E, **before** any confirmatory valuation, stream or held-out run. Every adaptive decision is written down before the freeze. A9 (held-out access) comes immediately before held-out. Since release hardening this order is **enforced in code**: every confirmatory command and runner refuses until the freeze verifies ([risk R3](docs/RQ2_RELEASE_RISKS.md)).

**Operators start here:**
- [docs/RQ2_AIPC_DEPLOYMENT_RUNBOOK.md](docs/RQ2_AIPC_DEPLOYMENT_RUNBOOK.md)
- [docs/RQ2_AIPC_COMMAND_REFERENCE.md](docs/RQ2_AIPC_COMMAND_REFERENCE.md)
- [docs/RQ2_LIVE_EXECUTION_RECOVERY_GUIDE.md](docs/RQ2_LIVE_EXECUTION_RECOVERY_GUIDE.md)
- [docs/RQ2_CODEX_DEPLOYMENT_PROMPT.md](docs/RQ2_CODEX_DEPLOYMENT_PROMPT.md) (template; the filled-in copy travels with the archive)

**Decisions:** [docs/RQ2_SCIENTIFIC_APPROVAL_CHECKLIST.md](docs/RQ2_SCIENTIFIC_APPROVAL_CHECKLIST.md) and [docs/RQ2_DEPENDENCY_APPROVAL_SHEET.md](docs/RQ2_DEPENDENCY_APPROVAL_SHEET.md). **Risks:** [docs/RQ2_RELEASE_RISKS.md](docs/RQ2_RELEASE_RISKS.md). Use only `sh scripts/m7e/rq2.sh`.

## History (M0–M5S)

**M0 (preservation), M1 (native curator verification), M2 (native skill corpus import), M3 (virtual clock and native archival parity), M4A (minimal native agent integration proof) and M4B (native ALFWorld episode integration, simulated environment) are complete. No RQ2 experiment has been run.**

- **Current RQ wording** (M5A brief; the wording above is the original): "How well does inactivity-based skill archival preserve skills with measurable future utility, and what is its causal impact on downstream task success relative to no archival and matched random archival?"
- **M5S (post-audit corrections; CPU-only; nothing approved):**
  - **Positive, fail-closed GPU placement:** UUID binding at G0 and every live gate; residency verified around the first controlled load at G2; re-check or re-verification before G4/G6/G7. New pilot package [manifests/M5S_PILOT_PACKAGE.json](manifests/M5S_PILOT_PACKAGE.json) (`929b7aff…`). The replaced M5R files are archived byte-exact in `archive/m5r-pilot-package/`.
  - **Read-only Phase A discovery utility and procedure:** [docs/RQ2_UNIVERSITY_PREAPPROVAL_DISCOVERY.md](docs/RQ2_UNIVERSITY_PREAPPROVAL_DISCOVERY.md).
  - **Current execution guide:** [docs/RQ2_M6_SAFE_EXECUTION.md](docs/RQ2_M6_SAFE_EXECUTION.md). Older guides carry supersession notices.
  - **PROPOSED (not frozen) revisions:**
    - protocol: BLANKED and FAMILY-REMOVED controls; family/set-level valuation; coverage-loss error;
    - SAP: template-cluster CR1 inference; no equivalence in the primary analysis;
    - budget;
    - stream-telemetry lifecycle spec.

    All are in [protocol/](protocol/).
  - **Matrix:** [manifests/M5S_ACTION_AND_DECISION_MATRIX.json](manifests/M5S_ACTION_AND_DECISION_MATRIX.json).
  - **Report:** [audits/M5S_POST_AUDIT_CORRECTIONS.md](audits/M5S_POST_AUDIT_CORRECTIONS.md).
- **M5R (pre-M6 critical remediation; CPU-only; nothing approved):** the pilot runner now refuses (exit 3, before any network or model call):
  - unsafe or RQ1 Ollama endpoints;
  - live gates without recorded approvals ([manifests/RQ2_APPROVALS.json](manifests/RQ2_APPROVALS.json), empty) or measured isolation evidence;
  - changed code (identity [manifests/M5R_PILOT_PACKAGE.json](manifests/M5R_PILOT_PACKAGE.json));
  - G4 without a passing context/GPU preflight.
  - `skill_manage` is vetoed; any effective library mutation is `protocol_violation_skill_mutation`, and the library is rebuilt from a frozen snapshot.
  - Report: [audits/M5R_CRITICAL_REMEDIATION_REPORT.md](audits/M5R_CRITICAL_REMEDIATION_REPORT.md). Checklist: [docs/UNIVERSITY_M6_PREFLIGHT_CHECKLIST.md](docs/UNIVERSITY_M6_PREFLIGHT_CHECKLIST.md). Decision crosswalk: [manifests/M5R_DECISION_CROSSWALK.json](manifests/M5R_DECISION_CROSSWALK.json).
- **M5P (GPU pilot execution readiness; CPU-only; nothing approved):**
  - a gate-by-gate pilot package: `scripts/pilot/run_gate.py` (one gate per call, G0–G8, fail-fast, no auto-progression), with code in [src/pilot/](src/pilot/);
  - real-model adapter (Hermes's own HTTP provider path plus a lossless call recorder) and a real-ALFWorld bridge (RQ1 adapter, read-only);
  - offline validation through genuine Hermes with a mock endpoint (not a model):
    - unit tests 18/18;
    - full gate sequence;
    - negative paths;
    - M4B parity 10/10;
    - environment-fault classification.
  - Design review with 13 proposed amendments: [protocol/M5P_DESIGN_REVIEW.md](protocol/M5P_DESIGN_REVIEW.md); open items: [manifests/M5P_OPEN_DECISIONS.json](manifests/M5P_OPEN_DECISIONS.json).
  - University checklist: [docs/UNIVERSITY_GPU_PILOT_CHECKLIST_M5P.md](docs/UNIVERSITY_GPU_PILOT_CHECKLIST_M5P.md). Report: [audits/M5P_PILOT_READINESS.md](audits/M5P_PILOT_READINESS.md).
  - **The real model and real ALFWorld remain UNVERIFIED.** M6 needs approvals first; Hermes 0.22.5 refuses `num_ctx` < 64,000.
- **M5A (design only, nothing frozen):**
  - protocol drafts in [protocol/](protocol/) (`RQ2_PROTOCOL_DRAFT.md`, task splits, experiment design, SAP, GPU pilot spec);
  - open decisions in [manifests/M5A_OPEN_DECISIONS.json](manifests/M5A_OPEN_DECISIONS.json);
  - university checklist in [docs/UNIVERSITY_GPU_PILOT_CHECKLIST.md](docs/UNIVERSITY_GPU_PILOT_CHECKLIST.md);
  - readiness audit in [audits/M5A_READINESS_REPORT.md](audits/M5A_READINESS_REPORT.md).
  - The real model and real ALFWorld remain UNVERIFIED.
- **M4B:** the genuine Hermes agent calls RQ1's ALFWorld tools (loaded by Hermes's own plugin manager; RQ1's `EpisodeManager` and `FakeALFWorldAdapter` imported read-only) through a minimal episode driver.
  - 16/16 checks pass in both condition orders, with 36/36 artifacts byte-identical.
  - **Real ALFWorld has not been tested** (not installed).
  - Audit: [audits/M4B_NATIVE_ALFWORLD_INTEGRATION.md](audits/M4B_NATIVE_ALFWORLD_INTEGRATION.md)
  - Configuration: [manifests/M4B_DRIVER_CONFIGURATION.json](manifests/M4B_DRIVER_CONFIGURATION.json)

- **M4A:** genuine Hermes `AIAgent` sessions with a scripted fake model (Hermes's own test seam) discover, view and use the native skill tools under the virtual clock. 9/9 checks pass in two deterministic runs, with 0 network attempts.
  - Audit: [audits/M4A_NATIVE_AGENT_PROOF.md](audits/M4A_NATIVE_AGENT_PROOF.md)
  - Results: [results/m4a/m4a-summary.json](results/m4a/m4a-summary.json)

- **M3:** a deterministic virtual clock (`src/workload/virtual_clock.py`) and an independent reference policy (`src/policies/native_reference.py`). Native and reference agree on 1,120/1,120 transition cases, with 0 real-clock leaks.
  - Audit: [audits/M3_VIRTUAL_CLOCK_AUDIT.md](audits/M3_VIRTUAL_CLOCK_AUDIT.md)
  - Parity report: [audits/M3_ARCHIVAL_PARITY_REPORT.md](audits/M3_ARCHIVAL_PARITY_REPORT.md)
  - Lock: [manifests/M3_CLOCK_AND_POLICY_LOCK.json](manifests/M3_CLOCK_AND_POLICY_LOCK.json) Nothing here is RQ2 task-performance evidence.

- **M0:** verified byte-identical copies of the historical RQ1 inputs.
  - Report: [audits/M0_PRESERVATION_REPORT.md](audits/M0_PRESERVATION_REPORT.md)
  - Manifest: [manifests/RQ2_INPUT_MANIFEST.json](manifests/RQ2_INPUT_MANIFEST.json)
- **M1:** Hermes's native skill telemetry and curator rules, exercised on synthetic fixtures at 0.21.2 and 0.22.5 (35/35 checks pass on each).
  - Audit: [audits/M1_NATIVE_CURATOR_AUDIT.md](audits/M1_NATIVE_CURATOR_AUDIT.md)
  - Version comparison: [audits/M1_VERSION_COMPARISON.md](audits/M1_VERSION_COMPARISON.md)
  - Environment lock: [manifests/M1_ENVIRONMENT_LOCK.json](manifests/M1_ENVIRONMENT_LOCK.json)
  - Results: [results/m1/test-summary.json](results/m1/test-summary.json)
- **M2:** the 50 RQ1 skills as native Hermes packages in [library/rq1-native-v1/](library/rq1-native-v1/) (digest `ee2f24b1…`), adopted into a clean, never-viewed starting home `results/m2/run-A-1/home`. 16/16 checks pass.
  - Audit: [audits/M2_SKILL_IMPORT_AUDIT.md](audits/M2_SKILL_IMPORT_AUDIT.md)
  - Manifest: [manifests/M2_SKILL_IMPORT_MANIFEST.json](manifests/M2_SKILL_IMPORT_MANIFEST.json)
  - Importer: [src/corpus/importer.py](src/corpus/importer.py)
- **Open scientific decisions:** [protocol/DECISIONS.md](protocol/DECISIONS.md). D5 (import) and D6 (description rule) were directed in the M2 brief; the rest are open.

**Machine safety rule (mandatory).** This laptop blue-screens (0x133) under bulk small-file writes. Run one process at a time, at Idle priority on 2 CPUs. Never extract source trees or bulk-install packages; import Hermes 0.22.5 straight from the zip. Details are in the M1 audit §1.

## Boundaries

- RQ2 is a separate study from RQ1. RQ1 lives in `../experiment/` and is **read-only from here**. Never write into RQ1 worktrees, archives, results or GPU-run directories.
- Historical RQ1 evaluations and the RQ1 engineering-500 run are **not** RQ2 evidence.
- RQ1 never ran a native Hermes agent session. Its skills were written by a custom controller into JSON, not as Hermes `SKILL.md` packages, and no skill-usage telemetry exists. RQ2 must generate its own native usage data.

## Layout

| Path | Contents | Rule |
|---|---|---|
| `inputs/` | Immutable copies of RQ1 source data, at their original archive member paths (files are marked read-only) | Never edit. Derived working inputs go elsewhere and must cite the source hash. |
| `manifests/` | Source identities, hashes and provenance | Regenerate only by script; never hand-edit hashes. |
| `protocol/` | Experimental decisions and methodology | Decisions are recorded as approved only with a named human approver and a date. |
| `src/` | Reserved for RQ2 implementation (M2+) | — |
| `tests/` | `tests/m1/` holds the native curator regression tests (stdlib unittest) | Run only through `scripts/m1/run_native_tests.py` |
| `scripts/` | M1 helper scripts (see `scripts/m1/README.md`) | Low-impact launch only |
| `vendor/` | Official Hermes clone and the verified 0.21.2 checkout (gitignored) | Never edit vendor source |
| `.cache/`, `.deps/` | 0.22.5 commit zip, private `ruamel.yaml` (gitignored) | Identities in `manifests/M1_ENVIRONMENT_LOCK.json` |
| `results/` | Future RQ2-only results | Never place RQ1 outputs here. |
| `audits/` | Reproducibility and integrity reports | — |
| `manuscript/` | Future JAAMAS paper materials | — |

## Key inputs

- `inputs/rq1-complete-experiment-final/repo/artifacts/acquisition-closeout/rq1-acquisition-240-final/final-skill-pool-50.json` is the **authoritative raw 50-skill pool** (pool_hash `7fb4b72df6f197bd097e79ae346e5ad6498efc24ed6aa6b30c63408daf1196ba`).
- `inputs/rq1-complete-experiment-final/repo/artifacts/evaluation-libraries/libraries-0030f89e76c6bc4c.json` is the executed RQ1 libraries file (NoLib, Core-6, Accum-12, Accum-18; Decision 012, Rule A).
- `inputs/rq1-complete-experiment-final/repo/artifacts/skill-validation/rq1-acquisition-240/core-validation-fast.csv` is the **completed** Core review: 6 PASS and 44 not reviewed.
- Task manifests list the tasks RQ1 has already consumed, which RQ2 must exclude: `artifacts/task_manifests/frozen*/` and `inputs/rq1-repo-275ae94/university-gpu/prospective/feasibility-200-candidate.json`.

Source archives were verified against their `.sha256` sidecars and archive manifests before and after copying. The hidden RQ1 rater condition key (`KEY-DO-NOT-SHARE-WITH-RATERS.json`) was deliberately **not** copied.
