# M7B — Longitudinal activity streams and native archival

> **SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE.**

- **Date:** 2026-11-28.
- **Scope:** CPU-only laptop work. One process at a time, Idle priority, 2 logical CPUs. No model inference, GPU, real ALFWorld, held-out access, university contact, approvals, protocol freeze, push or M7C. **M7B is not committed.**

## Verdict: PASS (synthetic engineering scope)

## 1. M7A checkpoint

**Focused pre-commit checks:**
- M7A pure 10/10 (`results/m7a/precommit-20261128-pure`): package identity P10 and the synthetic-use guard P07.
- Genuine Hermes 12/12 (`results/m7a/precommit-20261128-native`): isolation N08 and corpus/evidence preservation N12.

**Line endings:**
- **RQ2 files.** 620 tracked files have CRLF working copies with LF in the repository: Python `write_text` on Windows, normalised by `core.autocrlf`. All RQ2 identity-hashed source files are LF on disk. `.gitattributes` now pins `* text=auto eol=lf`, keeping `inputs/** -text` and `manifests/*.json -text` **last** so historical bytes remain exact. After the change, `git status` showed no other file changing.
- **RQ1 files.** The real exposure is outside this repository: 11 RQ1 modules hashed by the pilot identity are CRLF in the laptop's RQ1 working copy (`scripts/m7b/check_line_endings.py`). RQ1 is not modified; see §6.

**Commit:** `79a0b4f37c4b2ee0d66cde8e16c721601983899e`, "feat(rq2): implement deterministic native library-state engine", 88 files including `.gitattributes`. No attribution trailer, not pushed.

**Left untouched:** the five externally modified RQ1 approval-packet files.

## 2. Implemented

`protocol/RQ2_STREAM_IMPLEMENTATION_SPEC.md` gives the details:
- deterministic, configurable scheduling with schedule identities and task-pool disjointness;
- a separate, mandatory stream guard with reference-policy parity;
- hash-chained transactional checkpoints and attempt records;
- native-tool and genuine-agent episode executors;
- genuine native curator passes with pre/post identities, eligible and protected sets, newly stale, reactivated and archived skills, and filesystem moves;
- crash recovery;
- violation containment;
- terminal `m7b-stream` records for M7A;
- one-stream-per-process execution.

## 3. Native findings (genuine Hermes 0.22.5)

- Native `bump_view` writes a top-level `skills/.usage.json.lock`. The first native run's stream guard treated it as an unknown entry and stopped the stream (fail-closed). It is now explicitly tolerated as volatile, matching the M5R pilot guard's `*.lock` rule.
- Measured native field changes:
  - a view changes `view_count`, `use_count`, `last_viewed_at` and `last_used_at`;
  - a pass changes `state`, plus `archived_at` set to the pass time when archiving;
  - the task and session IDs go to lifecycle events, not the record;
  - `skill_view` de-duplication is keyed on the task ID, hence attempt-unique Hermes task IDs.
- Every native pass in every stream matched the independent M3 reference policy.

## 4. Tests

| Suite | Kind | Result |
|---|---|---|
| `results/m7b/final-pure` + `final-pure-2` (after the line-ending checker refinement) Q01–Q07 | Pure (no Hermes) | 7/7, 7/7 |
| `results/m7b/final-native` S01–S10 | **Genuine Hermes** (native tools and curator; one genuine AIAgent stream); scripted selection, FakeALFWorld | 10/10, 0 network attempts, 409 s |
| `results/m7a/regression-20261128-m7b-pure` | M7A pure | 10/10 |
| `results/m7b/regression-m5r` | M5R pilot safety | 20/20 |
| `results/m7b/regression-m5s` | M5S placement, discovery, statistics | 20/20 |

**Superseded development runs:**
- `dev-native-1`: 8 errors and 2 failures. Root cause: the `.usage.json.lock` finding above. The guard stopped the first event of each stream, which cascaded through the dependent tests.
- `dev-native-2`: 9/10. Only S01 failed. Its 40-day reference workload never produced a stale skill that was viewed again before a later pass, so no reactivation could be observed. Native behaviour was correct; this was a test-design assumption. The horizon was set to 50 days, and the final run observed reactivations on days 35 and 49.
- `dev-pure-1`: 7/7.

**Skipped:**
- `test_m5s_docs`: it pins the pre-M5S-commit HEAD;
- the M5R runner-refusal script: it rewrites committed evidence;
- the M7A native suite after the commit: its code is unchanged; S06–S09 exercise it again.

**Mapping to the required validation:**

| Requirement | Checks |
|---|---|
| Deterministic scheduling | Q02 |
| Persistent telemetry | S01, S09 |
| Virtual time | S01: every stamp is a scheduled time; every `archived_at` a pass time |
| Native archival transitions and parity | S01, Q05 |
| Protected skills | S08, Q05 |
| Mutation containment | S04, Q04 |
| Crash recovery | S02, Q06 |
| Fail-closed resume | S03 |
| Stream isolation and separate processes | S05, S09 |
| M7A compatibility and RANDOM-k | S06–S08 |
| Synthetic-use restrictions | Q01, S06 |
| Historical evidence preservation | S10 |

## 5. Key results (synthetic)

- **Reference stream:**
  - 50 days, 37 events, 7 passes;
  - native passes marked 42, 2, 2 and 2 skills stale, reactivated 4 and 2, and archived 38 and 2 (40 total);
  - discovery shrank as skills were archived.
- **Crash recovery:**
  - interruptions at events e00001, e00002, e00003, e00005 (pass), e00009 (pass), e00013 (pass), e00034 (during publication) and e00035 (after publication);
  - 44 attempts started, 7 aborted, 37 completed (one recovered post-commit), and 1 orphan checkpoint quarantined;
  - the terminal record is byte-identical to the uninterrupted stream's, and maps to the same M7A NATIVE state (`ls-4d7661663146b26f7946`).
- **RANDOM-k:** three matched draws, each with k = 40 and the same eligible population.
- **Edge cases:**
  - zero archive: 54 events, k = 0;
  - full-eligible archive: k = 48 of 48 with 2 pins never archived.
- **Genuine agent stream** in a separate process: 14 events, 12 fresh AIAgent episodes, all verified `env_success`, with telemetry carried forward.

## 6. Preservation and remaining blockers

**Preservation:**
- No committed M0–M7A file, historical evidence or manifest changed (S10, git).
- The pilot guard is byte-identical to the M5S package.
- The pilot and M7A identities verify.
- No file outside `rq2-workspace` changed since the M7A commit.
- `~/.hermes` does not exist.
- All stream state is under the git-ignored `runtime/m7b/`.

**Remaining blockers and limitations:**
1. **RQ1 line endings (M6 blocker, not fixable here without touching RQ1).** The pilot identity's 11 RQ1 modules are CRLF in the laptop's RQ1 working copy. Options, which need a decision:
   - transfer them byte-exact with the RQ2 workspace and verify with `verify_transfer.py` and `check_line_endings.py` on the server; or
   - re-pin the pilot identity on the server's LF copy through an approved amendment.
2. Selection policies are synthetic, so the real-model skill-loading rate is unknown until G5.
3. Agent mode uses one fixture task.
4. Usefulness is never measured in streams.
5. All quantities are PROPOSED: horizon, λ, weights, cadence, replicates, seeds, draws, the protected list and the placebo text. No experimental configuration exists.
