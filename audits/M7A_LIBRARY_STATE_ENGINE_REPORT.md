# M7A — Library-state construction engine and experimental controls

- **Date:** 2026-11-27.
- **Scope:** CPU-only laptop work. One process at a time, Idle priority, 2 logical CPUs. No model, GPU, ALFWorld or held-out access. No protocol freeze, approvals, push or M7B. **M7A is not committed.**
- **Baseline:** M5S, which had been left uncommitted, was regression-tested and committed locally as `7a61c092f20a3a00beb9cd5a64ed1403e1717f50` ("chore(rq2): checkpoint M5S scientific corrections and pilot safeguards", 66 files, no attribution trailer).

## Verdict: PASS (synthetic validation scope)

All six PROPOSED library conditions can be constructed reproducibly with genuine Hermes 0.22.5 mechanisms. They are verified through native discovery, fail closed on invalid input, are isolated from one another, and hand off to M7B through a defined native-state record.

No result here is scientific evidence. Every state built is designated `synthetic-validation` under a PROPOSED configuration, and `require_experimental()` refuses all of them.

## 1. Phase 0–1: state recovery and the M5S checkpoint

**Recovery:**
- HEAD was `8d78f688…`, with exactly the 29 M5S entries uncommitted (66 files).
- No file had changed since the M5S validation summary.
- The pilot identity `929b7aff…` verified.

**Regression on new paths:**
- M5S suites 24/24 (`results/m5s/precommit-20261127-unit-tests`): placement fail-closed S01–S08, discovery, statistics, and preservation V04.
- M5R 20/20 (`results/m5s/precommit-20261127-m5r-regression`): library-mutation guards R12, R13 and R17.

**Staged-file review:** no secrets (only the deliberate fake values in the discovery fixtures), no binaries, nothing over 1 MB, nothing from the ignored vendor, deps or runtime folders.

**Noted risk:** Git's `core.autocrlf` may rewrite line endings on a future Windows checkout. The pilot and M7A identities hash working-tree bytes, so verify them after any transfer.

## 2. Design decisions

1. **Two reusable build homes, not one home per state.** There is one disposable, isolated build home per content variant (original, blanked). Each build resets the home to its base, applies native operations, observes, verifies, commits, and resets again.
   - This avoids writing 50 files per state on a laptop with a history of crashes under small-file I/O.
   - It is still isolated: N08 rebuilds FULL and EMPTY after 15 other builds with identical IDs.
2. **The base is native re-adoption at the virtual epoch** (M3 L2, byte-reproducible). Protected skills are pinned natively.
3. **NATIVE is restored, never decided.** The engine accepts a native state record (archived set plus exact usage bytes) and reproduces it.
   - The test fixtures are produced by the **genuine** `apply_automatic_transitions` acting on scripted `skill_view` events. In the trace, day 14 marked all 50 stale, day 21 reactivated the 25 viewed skills, and day 35 archived the 25 never-used skills.
   - Fixtures are labelled `synthetic-native-fixture` and can never be designated experimental.
4. **Identity is a canonical content hash.**
   - It covers the layout, `SKILL.md` and frontmatter, body and description hashes, canonical usage records, the source corpus, the Hermes zip hash and native-verification digests.
   - It excludes real-clock bookkeeping: the curator ledger and backups, `.locks/`, the prompt snapshot, the suppression list, and mtimes.
   - Manifests may contain no machine paths, and IDs are reproduced across two runtime roots (N10).
5. **Transactional store.** Each commit is staged, the manifest is written last, and the directory is renamed atomically. Commits are idempotent. A build-home lock marker blocks reuse after an incomplete reset.
6. **Materialization** into evaluation homes for M7C verifies both the manifest and the native index recorded at build time, which detects stale prompt caches.

## 3. Native findings (genuine Hermes 0.22.5)

- `archive_skill` **does not check pins**; only the curator's automatic transitions honour them. The builder therefore refuses to archive protected skills before any native call. The curator was verified not to archive pinned skills (N07: 23 archived, both pins kept).
- `archive_skill` creates `skills/.locks/`, writes `skills/.curator_ledger.jsonl` and `HERMES_HOME/.curator_backups/` (real clock), and sets the archived directory's mtime to wall time. All of these are recorded as excluded bookkeeping.
  - The first native test run tripped over `.locks/`: the reset check counted it as an unknown skill, and the build-home lock then blocked the rest of the run, as designed. Hidden directories are now handled by an explicit allow-list (`.archive`, `.locks`); any other hidden directory is refused.
- EMPTY's native index is the empty string: the whole Skills block, including the "MUST load" instruction, is absent. BLANKED's index is byte-identical to FULL's (`0ca1a696…`).

## 4. Tests

| Suite | Kind | Result |
|---|---|---|
| `results/m7a/final-pure` P01–P10 | Pure (no Hermes; simulated discovery data where a manifest needs it) | 10/10 PASS |
| `results/m7a/final-native` N01–N12 | **Genuine Hermes** (adopt, archive, pin, index, `skills_list`, `skill_view`, curator) with scripted views, no model | 12/12 PASS, 0 network attempts, 254 s |
| `results/m7a/regression-m5r` | M5R pilot safety (pure) | 20/20 PASS |
| `results/m7a/regression-m5s` | M5S placement, discovery, statistics | 20/20 PASS |

**Not run, and why:**
- `test_m5s_docs`: V04 pins the superseded HEAD `8d78f688`. It is expected to fail after the M5S commit and does not indicate a regression. Its preservation intent is covered by N12.
- The M5R runner-refusal script: it rewrites committed evidence.

**Superseded development runs:**
- `results/m7a/dev-native-1`: 1 failure + 9 errors. Cause: the `.locks/` reset check described in §3, which then cascaded through the build-home lock; plus a test-side duplicate protected slug. Both are fixed.
- `dev-pure-1` and `dev-native-2`: first passing runs.

**Mapping of the 18 required checks:**

| # | Requirement | Checks |
|---|---|---|
| 1 | FULL preserves the 50 | N01 |
| 2 | EMPTY removes only the research skills | N02 |
| 3–4 | BLANKED index parity and transform-only bodies | N03, P06 |
| 5 | Six FAMILY_REMOVED states | N04, P02 |
| 6 | NATIVE restore | N05 |
| 7–9 | RANDOM-k matching, determinism, seeds | N06, P03 |
| 10 | Protected skills | N07, P02, P03 |
| 11 | Archived skills not discoverable | N02, N04–N06 |
| 12 | Reproducible identity | P05, N10 |
| 13–14 | Malformed input and corruption fail closed | P04, P06, P08, P09, N11 |
| 15 | Isolation | N08 |
| 16 | Corpus unchanged | N12 |
| 17 | Interrupted builds | N09 |
| 18 | No RQ1 or evidence writes | N12, plus the outside-workspace scan |

## 5. Preservation and integrity

- **Git:** HEAD is `7a61c09…`. M7A adds only new untracked files under `src/corpus/`, `tests/m7a/`, `scripts/m7a/`, `protocol/`, `manifests/M7A_PACKAGE.json`, `audits/`, and `results/m7a/`.
- **Unchanged:**
  - no protected path changed (inputs, library, results M1–M5S and pilot, audits, archive, pilot code, manifests);
  - the corpus and the M2 clean home are byte-unchanged (N12);
  - the pilot package still verifies (`929b7aff…`, P10);
  - the real `~/.hermes` does not exist and was never created.
- **Outside the workspace:** 5 files changed since the M5S commit. All are in `06_Papers_and_Publications/Reviews/2026-11-28_RQ1_Human_Evaluation_Approval_Packet/` and are timestamped 09:25–09:27. That is after the commit (09:25:24) and before the first M7A write (09:30); in that window M7A only read files. They were **not written by M7A**, probably by another session or by the researcher. Left untouched and reported.
- **Disposable state:** all of it lives under the git-ignored `runtime/m7a/`.

## 6. Remaining scientific decisions (none approved)

- D-BLANK (placebo text);
- D13-REPL (number of RANDOM-k draws D and the base seed);
- the protected list (currently empty);
- `archive_virtual_day`;
- D-RQ (family-level claim scope);
- D4 (the coverage-loss error);
- every M5S decision-sheet item;
- the four M6 approval areas.

## 7. Remaining M7B requirements

- A stateful stream runner per `protocol/RQ2_STREAM_LIFECYCLE_SPEC.md`: checkpoint chain, telemetry carry-forward, idempotent passes, crash recovery, and the nine required tests.
- It emits `rq2-native-state-record-v1` records with `kind = "m7b-stream"`, consumed by `plan_native()` (spec §7).
- The pilot guard stays unchanged.
