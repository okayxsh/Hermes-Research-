# RQ2 release risks (release checkpoint, 2026-11-29; updated at release hardening, 2026-11-29)

For: the researcher and Hani, and the AIPC operator. Each risk states what is known, what is not, and what is already in place.

| ID | Risk | Status |
|---|---|---|
| R1 | Unexplained worker exit (no traceback) | **Unresolved**; mitigated by logging and a stop rule |
| R2 | Python 3.14 dependency compatibility | **Open**. The overrides are accepted as compatibility-test candidates; procedure and contingency are in the dependency sheet §7–§9 |
| R3 | The freeze-before-confirmatory order was procedural, not code-enforced | **Resolved** at release hardening: enforced in code; residuals listed |
| R4 | Deployed verification failed once approvals existed | **Resolved** at the release checkpoint; enforcement is unaffected (R7) |
| R5 | Nothing is hardware-validated | Open; all of it is pending on the AIPC |
| R6 | Four historical result files are not byte-identical to their git blobs (line endings) | **Documented**; files preserved unchanged; archive claims corrected |
| R7 | Approvals are not cryptographically authenticated | **Open by design**; mitigated by exact-hash binding, stamps and fail-closed register checks |

## R1 — Unexplained worker exit (UNRESOLVED)

**What happened.** The run was development rehearsal `dev-rehearsal-3` (2026-11-28), on the laptop: Windows, Python 3.14.4, genuine Hermes 0.22.5 and injected synthetic transport.
- One valuation worker process ended **during an episode** of unit `u-92b429bed8eec94c`.
- No Python traceback was captured.
- Nothing was committed for that unit, and its claim remained.
- The test then failed downstream: `native_states` was never built.

**Recovery worked as designed.**
- `--recover` recorded attempt `a1` as `aborted` ("process interrupted before commit; nothing committed").
- The unit was later committed exactly once, and valuation completed 24/24.

Evidence: `results/m7e/dev-rehearsal-3/` (test log). The run's runtime tree, with the aborted-attempt record, is retained at `runtime/m7e/dev-rehearsal-3/`; it is git-ignored and not in the archive.

**Not known: the cause.** None of these is ruled out:
- a crash inside a native extension (which leaves no Python traceback);
- the process being killed by the operating system;
- an exception whose output went to a stream that was not captured at the time;
- a Windows-specific subprocess or console problem.

Nothing has run on Linux, so there is no evidence either way there.

**Recurrence.** No worker process has exited unexpectedly in any later full rehearsal:
- `dev-rehearsal-4`: every CLI process exited 0 or 3 and every stage completed. The test failed only on its expectation for the third stream worker, which was later corrected.
- `final-rehearsal` and `final-rehearsal-2`: passed.
- The release-checkpoint rehearsal `release-rehearsal-1` (see the release record).
- The release-hardening rehearsal `hardening-rehearsal-1`.

Five runs without a recurrence do not show the cause is gone.

**Impact if it recurs on the AIPC:**
- **Committed results:** none. Commits are exactly-once and the aborted attempt is recorded.
- **Schedule:** the episode's time is lost.
- **Science:** the episode counts as an infrastructure failure within the K = 2 extra attempts. If exits correlated with a condition (for example, longer FULL-library contexts), they could cause differential missingness; the 2 pp differential-missingness flag in the analysis would show it.

**In place:**
- Every worker's stderr is appended to `runtime/logs/<worker>-<stage>.err`, with its exit code and UTC time (runbook stage F).
- The recovery guide has a row for this case: collect the log, exit code, `dmesg` and `nvidia-smi`, then `--recover`.
- A prespecified stop rule: after the 2nd exit on one worker or the 3rd in total, stop all workers and report.

**What would resolve it:** a captured stderr, exit status and kernel log from a recurrence. It is never handled by retrying scientific failures.

## R2 — Python 3.14 dependency compatibility (OPEN)

The mismatch:
- RQ1 ran ALFWorld 0.4.2 only on Python 3.11.13.
- Hermes 0.22.5's exact pins apply only to Python ≥ 3.14.

ALFWorld therefore runs on a Python version it has never run on in this project. Full detail is in [RQ2_DEPENDENCY_APPROVAL_SHEET.md](RQ2_DEPENDENCY_APPROVAL_SHEET.md).

- **Corrected at this checkpoint:** the M7E specification would have failed `pip check` on the AIPC. spaCy 3.8.18 requires `confection>=1.3.4` and `weasel>=1.0.1`, but RQ1's 1.3.3 and 1.0.0 were pinned. Two further overrides fix it, and a metadata check of all 64 packages is now consistent.
- **Residual risks:**
  - **Source builds on 3.14.** `jericho` relies on setuptools' `distutils` shim. `fast-downward-textworld` calls `python` by name and needs `g++`, `make` and CMake.
  - **Runtime behaviour** of ALFWorld, TextWorld and spaCy at these versions on 3.14 is untested. The first behavioural check is M6 G3/G4.
  - **The exact Hermes pin set has never been installed.** The laptop matched 7 of 17 pins, and the real OpenAI-client path never ran.
  - **AIPC platform needs:** glibc ≥ 2.27 and outbound PyPI access.
- **In place:**
  - one exact `--no-deps` install, then `pip check`, then `rq2ctl deps`;
  - stop at the first failure;
  - no version substitution without a new approval.
- **Release hardening:**
  - The overrides are accepted as **candidates for controlled compatibility testing**. That is neither approval to install nor certification.
  - The exact install, validation and failure-recovery procedure, and the contingency if Python 3.14 cannot host ALFWorld (C1–C4), are in the dependency sheet §7–§9.
  - No replacement architecture is implemented. One is built only if a recorded compatibility failure establishes the need.

## R3 — The protocol freeze precedes confirmatory runs (RESOLVED at release hardening)

**Before:** the code re-verified the freeze only at the held-out gate. Nothing stopped valuation or streams from starting before a freeze was recorded.

**Now** (`src/production/protocol_freeze.py`, wired into `experiment/controller_e.py`, `production/eval_runner_e.py`, `production/live_streams.py`, `production/stage_backend.py` and `scripts/m7e/rq2ctl.py`):
- **Entry points.** Every confirmatory entry point recomputes and verifies the freeze, and refuses (exit 3) unless it holds:
  - base states, valuation, streams, NATIVE and RANDOM-k generation, held-out and the analysis export.
  - "Holds" means: a well-formed register, the prespecified-rules file, the six configuration approvals for the current hashes, a valid M6 pilot, and a standing `protocol-freeze` approval naming the experiment id and the recomputed hash.
- **Direct use.** Calling the runners and the real backend directly does not get past it:
  - `BackendEvalRunnerE` and `LiveStreamRunnerE` refuse without an in-process verification issued by `protocol_freeze.require()`;
  - a real `StageBackend` refuses every episode before any measurement or request. That also stops the unchanged M7D runner when it is given a `StageBackend`.
- **Stamps.** Every stage directory, eval and stream binding and committed result carries the freeze attestation. Outputs without a valid stamp report `unfrozen` and never count:
  - outputs produced outside the controller, before the freeze or under another freeze;
  - outputs produced under an approval that was later edited or removed.
- **M7D is locked out.** A confirmatory configuration must declare `"protocol_freeze": "required"`. The M7D controller and CLI reject that key, so they cannot load a confirmatory configuration at all.
- **Unaffected:** the M6 pilot, discovery, worker preflight and synthetic testing need no freeze. A9 stays held-out specific.
- **Evidence:** `tests/m7e/test_m7e_freeze.py` (F01–F06).

**Residual:**
- The unchanged M7D `ProductionBackend` (not a `StageBackend`) could still be driven from hand-written Python. Its outputs carry no stamp and are never counted by status, downstream stages or the export.
- `analysis.rq2_analysis.analyse()` is a pure function. Calling it directly computes numbers but writes no confirmatory record.
- The in-process verification is a guard against bypass by ordinary callers, not against code deliberately altered inside the same process.

## R4 — Deployed verification versus recorded approvals (RESOLVED)

**The defect.** The archive hash-locked `manifests/RQ2_APPROVALS.json`. Once the researcher recorded the first approval on the AIPC, `verify --deployed` would have failed for good. The runbook calls for it after incidents, and the operator stops on any non-zero exit.

**The fix** (in `scripts/m7e/rq2ctl.py`):
- The register is reported under `deployed_files.mutable_records` as `as deployed` or `changed since deployment`.
- It must still exist.
- Every other deployed file is still byte-checked.

Test D02 covers four cases: the register unchanged, recorded approvals, a tampered package manifest, and a deleted register.

**Release hardening: excluding the register from code integrity does not weaken authorisation** (test F05):
- The register is data only. Nothing executes it; it is in no package identity and not in the freeze hash.
- Its only power is through approvals that name exact 64-character hashes of the content they authorise. A malformed register refuses every confirmatory command.

See R7.

## R6 — Four historical result files: byte identity versus semantic equivalence (DOCUMENTED)

**Files:**
- `results/m2/run-A-1/home/skills/.usage.json`
- `results/m5a/task-pool-analysis.json`
- `results/m5a/toolcall-gate-tests.log`
- `results/m5p/design-review-numbers.json`

**Cause.**
- All four were written on Windows with CRLF line endings before the first checkpoint commit (`8d78f688`, 2026-11-15).
- Under `.gitattributes` (`text=auto`, `eol=lf`), git stored LF-normalised blobs. It never rewrites working files on `add`, so the working copies kept their original CRLF bytes.
- `git ls-files --eol` shows `i/lf w/crlf` for each. Removing the CRs reproduces each blob exactly.

**Which bytes are authentic.** The CRLF working copies.
- `results/m5p/design-review-numbers.json` records the SHA-256 of `results/m5a/task-pool-analysis.json` as `121468be…`, which is the CRLF working copy's hash.
- No record anywhere names the LF blob hashes.
- Evidence: `results/m7e/release-hardening/eol-investigation.json`.

**Consequences.**
- A fresh `git clone` produces LF copies. Their bytes do **not** reproduce the hash recorded in M5P; their content is identical.
- The deployment archive carries the working-copy (CRLF) bytes. It is therefore byte-identical to the recorded evidence and to what every laptop test read, but **not** byte-identical to the git blobs for these four files.
- Every consumer parses them as JSON or reads them as logs, and the state identities hash parsed JSON, so nothing behaves differently.

**Handling.**
- The files are preserved unchanged. Renormalising them would destroy the recorded bytes, and they are protected paths.
- The archive builder now records, per file, whether archived bytes are byte-identical to the committed blob, differ only in line endings, or differ in content (a refusal).
- Release records claim byte identity only for the first category.

## R7 — Approvals are not cryptographically authenticated (OPEN BY DESIGN)

`manifests/RQ2_APPROVALS.json` is a human-maintained record. No signature is implemented and none is claimed: whoever can write the file can add an entry, and the code cannot tell a researcher's entry from anyone else's.

What the code does guarantee (tests F01–F05):
- **Binding.** An approval authorises only the exact 64-character hashes its decision names. A truncated hash, a hash inside a longer string, the wrong area, or a freeze approval naming no or another experiment id does not count.
- **Invalidation.** Any change to a frozen input changes the freeze hash and voids the approval. Editing or removing a freeze approval after a stage ran under it voids that stage (`unfrozen`).
- **Fail-closed register checks.** Each of the following refuses every confirmatory command:
  - a missing, non-JSON or structurally malformed register;
  - an entry with a placeholder, a missing field or an impossible date;
  - duplicate ids;
  - stale freezes (a later freeze for the same experiment names another hash);
  - contradictory freezes (same day, different hashes, none superseded explicitly).
- **No widening.** Unrelated edits to the register never authorise a changed configuration.

**Mitigation (procedure):**
- Only the researchers write the register.
- Each entry names its evidence (email or meeting note).
- The register is copied off the machine after every new approval. Freeze stamps record the approval's canonical hash, so a later change is detectable against that copy.

## R5 — Nothing is hardware-validated (OPEN)

Pending on the AIPC:
- the Linux install;
- the real Ollama request contract, served context, token usage, `/proc` and `nvidia-smi` measurement, and positive GPU placement;
- ALFWorld data identity and the held-out index identity;
- throughput (every deadline figure is hypothetical until the M6 pilot measures it);
- truly concurrent worker processes;
- real held-out access.
