# M7E release hardening report (2026-11-29)

For: the researcher and Hani. **SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE.**
- No scientific result exists. The M6 pilot has not run, nothing is frozen, and `manifests/RQ2_APPROVALS.json` is empty.
- Nothing was installed, no GPU inference ran, the AIPC was not contacted, RQ1 was not modified and nothing was pushed.

Baseline: release commit `5df0ef02406ca43ca34ce60e9d93b30c83857613`. This report is committed with the hardening changes. The commit SHA, the rebuilt archive and its verification are recorded after the commit, in `results/m7e/release-hardened/RELEASE_REPORT.md`.

## 1. Scope

Only the five issues in the brief:
1. code-enforced protocol freeze;
2. approvals-register integrity;
3. dependency decisions;
4. release reproducibility;
5. validation and checkpoint.

No other features were added and no broader audit was run.

## 2. Protocol freeze enforced in code

**Before:** the freeze was re-verified only at the held-out gate. Valuation, streams and state generation could start before any freeze.

**Now:** the new module `src/production/protocol_freeze.py` (M7E package) does the verification. A confirmatory run is any experiment designated `experimental`.

**What a freeze must satisfy.** It is recomputed at every entry point and verifies only if all of these hold:

| Check | Requirement |
|---|---|
| Register | well formed: entry fields, real dates, no placeholders, unique ids |
| Rules | `protocol/RQ2_PRESPECIFIED_RULES.md` exists, is non-empty, and has no TODO/TBD/PLACEHOLDER |
| Configuration | approvals name the current experiment, V, H, stream, library-state and analysis configuration hashes as exact 64-hex tokens |
| Pilot | the deployment record names a valid finished M6 university pilot |
| Freeze | `freeze_manifest()` is recomputed (protocol incl. rules, configurations, packages M7A–M7E, pilot, task files, pool, model, data identities, R, D). A **standing** `protocol-freeze` approval must name the experiment id **and** that hash. Superseded, stale or contradictory approvals do not count |

**Where it is enforced:**

| Entry point | Mechanism |
|---|---|
| `build base_states / native_states / random_k`, `worker valuation / streams / heldout` | `ExperimentE._require()`: verify the freeze; every ancestor stage must carry the same attestation; stamp the stage (`FREEZE.json`) |
| `export` (confirmatory analysis) | `export_results()`: the freeze, every stage stamp, and every committed record's `provenance.protocol_freeze`; the attestation goes into `report.json` and `COMPLETENESS.json` |
| `BackendEvalRunnerE` used directly | `gates()` refuses first (nothing else runs) without an issued `FreezeVerification` for that evaluation configuration; the attestation enters the run binding and every record |
| `LiveStreamRunnerE` used directly | refuses before building anything; the attestation enters the stream binding |
| a real `StageBackend` (any runner, including the unchanged M7D `BackendEvalRunner`) | `pre_episode_errors()` refuses before any measurement or request without a verification for the frozen digest |
| the M7D controller / `scripts/m7d/rq2ctl.py` | cannot load a confirmatory configuration: it must declare `"protocol_freeze": "required"`, which the M7D `ExperimentConfig` rejects |

**Stamps.** Outputs with no valid stamp report `unfrozen` and never count. That covers outputs:
- produced outside the controller;
- produced under another freeze;
- produced under an approval that was later edited or removed.

A deterministic plan without results (for example the held-out plan written by `heldout-check`) is not an output and may be stamped.

**Unaffected:** the M6 pilot (no reference to the freeze in `src/pilot` or `scripts/pilot`), discovery, `deps`, `verify`, `workers`, worker preflight, and synthetic-validation experiments. A9 is not part of the freeze and remains specific to held-out access.

**Residual** (documented in risk R3):
- The unchanged M7D `ProductionBackend` (not a `StageBackend`) can be driven from hand-written Python. Its outputs carry no stamp and never count.
- `rq2_analysis.analyse()` is a pure function and writes no confirmatory record.
- The in-process verification guards against bypass by ordinary callers, not against deliberately altered code inside the same process.

## 3. Approvals-register integrity

**Finding.** Excluding the register from `verify --deployed` code integrity does not weaken authorisation:
- the register is data only: never executed, in no package identity, not in the freeze hash;
- it authorises only through approvals naming exact hashes.

**Strengthened at this step:**
- **Exact-token matching.** Freeze and A9 approvals now match exact 64-hex tokens; the old substring match accepted a hash embedded in a longer hex string. The new check also requires the experiment id.
- **Strict register read.** A missing or malformed register is now reported instead of being silently treated as empty.
- **Supersession rules.** Stale and contradictory freezes refuse. A later-dated freeze supersedes an earlier one; a same-day amendment must name the id it supersedes.
- **Stamp protection.** Editing or removing an approval after a stage ran under it voids that stage.

**Not claimed:** cryptographic authentication. No signing is implemented. Whoever can write the file can add an entry (risk R7).

## 4. Dependency decisions

- The three overrides (spaCy 3.8.18, confection 1.3.4, weasel 1.0.1) are recorded as accepted **candidates for controlled compatibility testing**. That is neither installation approval nor certification.
- `docs/RQ2_DEPENDENCY_APPROVAL_SHEET.md` now holds:
  - §7: the exact 11-step installation and validation procedure;
  - §8: failure recovery (remove only the RQ2 venv; never substitute versions);
  - §9: the contingency if Python 3.14 cannot support ALFWorld: C1 targeted pin, C2 stop before confirmatory runs, C3 ALFWorld out of process on 3.11, C4 all of RQ2 on 3.11.
- Nothing in §9 is implemented. A replacement architecture is built only if a recorded failure establishes the need.

## 5. Release reproducibility (the four line-ending files)

**Evidence:** `results/m7e/release-hardening/eol-investigation.json`, produced by `eol_investigation.py`.

The four files:
- `results/m2/run-A-1/home/skills/.usage.json`
- `results/m5a/task-pool-analysis.json`
- `results/m5a/toolcall-gate-tests.log`
- `results/m5p/design-review-numbers.json`

**What happened:**
- All four were written with CRLF line endings before the first checkpoint commit `8d78f688`.
- Git stored LF blobs (`text=auto eol=lf`); `git ls-files --eol` shows `i/lf w/crlf`.
- Removing the CRs reproduces each blob.

**The CRLF bytes are the authentic ones.**
- M5P recorded `task-pool-analysis.json` as `121468be…`, which matches the CRLF working copy.
- No record names an LF blob hash.
- A fresh clone therefore yields content-identical but not byte-identical copies.

**Handling:**
- The files are preserved unchanged.
- `scripts/m7e/make_deploy_archive.py` now writes `commit_identity` into the sidecar, with each archived tracked file classified as byte-identical to the blob, line-endings-only, or content differs (a refusal).
- The sidecar's state text claims byte identity only for the first class.

## 6. Changes and identities

**Modified:**
- `src/production/{heldout,eval_runner_e,live_streams,stage_backend}.py`
- `src/experiment/controller_e.py`
- `scripts/m7e/{rq2ctl,make_deploy_archive,build_package_manifest}.py`
- `scripts/m7e/configs/experiment.production.TEMPLATE.json`
- `tests/m7e/{m7e_fixtures,test_m7e_pure,test_m7e_native}.py`
- `manifests/M7E_PACKAGE.json`
- `README.md`
- seven `docs/` files: runbook, command reference, checklist, recovery guide, risks, dependency sheet, Codex template

**Added:**
- `src/production/protocol_freeze.py`
- `tests/m7e/test_m7e_freeze.py`
- `results/m7e/release-hardening/`
- `results/m7e/hardening-{pure,freeze,native,rehearsal}-1/`
- this report

**Identities:**
- M7E package: `e6aa6754bcdef0fc999fbdb1c93474a79bc0fdf47c32c4d0c7d2de0a7a6ef6bb` (40 entries; was `64e441e2…`).
- No M7A–M7D or pilot file changed, and their identities are unchanged.

**Test-baseline updates (M7E-owned tests only):**
- V01 also allows this report as an uncommitted protected-path addition.
- E07 now compares against the committed M7E baseline. It allows only M7E-owned files, docs and the README to differ, and still verifies the M7D package, the pilot identity, the RQ1 sources and the empty register.
- H01/H02 fixture freeze approvals now name the experiment id.

**Defect found and fixed before the commit:**
- The first version of the adoption guard treated the held-out `plan.json` written by `heldout-check` as an unstamped output.
- It would have refused every real held-out run after the A9 check.
- Plans without results are now adoptable, covered by an F02 case.

## 7. Validation (fresh evidence paths; Idle priority, 2 CPUs, one process at a time)

| Run | Result | Network attempts |
|---|---|---|
| `results/m7e/hardening-pure-1` (M7E pure) | 11/11 PASS | 0 |
| `results/m7e/hardening-freeze-1` (new F01–F06) | 6/6 PASS | 0 |
| `results/m7e/hardening-native-1` (genuine Hermes) | 7/7 PASS | 0 |
| `results/m7e/hardening-rehearsal-1` (complete synthetic study through the CLI) | 1/1 PASS (R01; 27 CLI processes, every exit as expected: 0 ok, 3 for the deliberately premature/refused calls, 2 for laptop `deps`; no unexplained worker exit) | 0 |

Not validated: anything on Linux or the AIPC (risk R5).
