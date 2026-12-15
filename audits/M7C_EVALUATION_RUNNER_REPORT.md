# M7C — Valuation and Held-Out Evaluation Runners: Report

Date: 2026-11-28 · Baseline: M7B commit `394a4850174707f735fb191c973dbecff6896247` · M7C is **not committed**.
Designation of every execution: **SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE.**

**Verdict: PASS (engineering scope).** All M7C tests pass. Every regression passes except two M5S checks, which fail
because the pilot package was superseded (expected, explained in §7). Linux transfer, real models, GPUs and real tasks
remain unvalidated by design.

Identities: M7C package `4da19a06ef458892a2fcf4daf5dfa12ed35ca313627c101447d4691548a819bc` (21 entries) ·
amended pilot package `bf3decca7112cf9e7e559a5e1755f4e581644ce327c2341abf70d072ebacc8ea` (48 files) ·
evaluation engine identity: recorded in every BINDING.json (changes with `src/evaluation/runner.py`).

**Checkpoint review (M7D step 1, before commit).** The focused review found three multi-worker hazards that E06 could
not reveal (its two worker processes ran one after the other), all fixed in `src/evaluation/runner.py`:
1. `recover` took over unit claims of ANY worker; now only this worker's own crashed claims are taken over;
2. a resuming worker closed every unfinished attempt as aborted, including another live worker's in-flight attempt;
   now it closes only its own;
3. the worker lock was not exclusive; it is now created with O_EXCL (a second process with the same worker id is
   refused), and the claim owner is written in the same exclusive create.
E05 was extended to cover all three. The two expected M5S regression failures got amendment-aware replacements in
`tests/m7c/test_m7c_amendments.py` (A01–A03; §7); the original tests are unchanged.
Design reference: `protocol/RQ2_EVALUATION_IMPLEMENTATION_SPEC.md`.

## 1. Line-ending deployment blocker

Problem: the pilot imported RQ1 bridge code from the sibling RQ1 worktree. Those files are CRLF. A platform checkout
could rewrite them and break the pilot identity. Worse, closure discovery showed that the pilot actually executes
**22** RQ1 files, while the M5S identity hashed only **11**. The other 11 executed without being hashed, and the import
used `sys.path.append`, so a shadow `rq1` package could win.

Resolution:
* `scripts/m7c/build_rq1_bundle.py` discovers the import closure in an isolated `python -I -B` process. It copies the 22
  files byte-exact into `bundles/rq1-bridge/src/`, checks them against the RQ1 sources and all 11 M5S pins, and writes
  `manifests/RQ1_BRIDGE_BUNDLE.json`. All 22 files are CRLF and are preserved as CRLF.
* `.gitattributes`: `bundles/** -text`. Git stores and checks out the bytes unchanged (B01 confirms that
  `hash-object --path` equals `--no-filters`).
* `src/pilot/rq1_bundle.py`: a meta-path finder at `sys.meta_path[0]` serves only manifest-listed rq1 modules. It
  re-verifies sha256 at load time and compiles from those bytes, never from a `.pyc`. It refuses a pre-imported rq1, an
  unlisted module or a mismatched file.
* `src/m4b/env_bridge.py` installs the bundle instead of appending the RQ1 path. `src/pilot/code_identity.py` hashes the
  bundle manifest and all 22 bundle files. Both M5S originals are archived byte-exact under `archive/m5s-pilot-package/`.
  `tests/m4b/m4b_setup.py` reads the bundle manifest (original archived under `archive/m7c-replaced/`).
* Explicit package amendment `manifests/M7C_PILOT_PACKAGE.json` (`scripts/m7c/build_pilot_package.py`) records
  `changes_from_m5s` (2 changed, 24 added, 11 removed) and preserves every M5S RQ1 pin. It names the M5S identity
  `929b7aff…` as its predecessor. `manifests/M5S_PILOT_PACKAGE.json` is unchanged.
* RQ1 was only read. Its worktree `.git` points at a OneDrive path, so `git status` cannot be run there. Byte equality of
  all 22 closure files with the bundle is verified instead (E07).

Transfer evidence (local only): a tar round trip of just the needed files, extracted with **no** sibling RQ1, imports
the bridge entirely from the verified bundle (B02). The finder fails closed on an LF-converted file, a shadow package, a
pre-import or an unlisted module, and ignores a planted `.pyc` (B03). **Linux deployment is not validated.**

## 2. What the runners do

* **Plans** (`src/evaluation/plan.py`). A fail-closed `rq2-eval-config-v1` config, verified task ids/families, catalog
  validation and deterministic paired plans: one pair block per task × seed, seeded within-block order, unique unit and
  attempt ids, and one model config, budget and environment per plan.
  Valuation: FULL, EMPTY, BLANKED, own-family FAMILY_REMOVED, plus optional archived-set arms.
  Held-out: FULL, EMPTY, NATIVE per stream replicate, RANDOM-k per matched draw.
* **Runner** (`src/evaluation/runner.py`). Per unit: claim → attempt record → restore the frozen M7A state into the
  worker's fixed home (library guard rebuild-and-verify before every episode) → genuine pilot episode → SAP outcome class
  → bounded infrastructure retry → exactly-once commit. A protocol violation commits the unit as missing and STOPS the
  plan.
* **Result record.** Task/family/template/floorplan, condition/state, replicate/draw, model identity, seed, environment
  outcome, action and main-call counts, skills listed/viewed, tool errors, reply classes, integrity, attempts and failure
  class. Tokens and wall time are labelled as mock formula / laptop CPU; nothing is fabricated as real.
* **Export** (`src/evaluation/export.py`): `rq2-eval-row-v1` rows plus a `not_committed` list. Synthetic examples are in
  `results/m7c/examples/` (24 valuation rows, 21 held-out rows).
* **CLI** `scripts/m7c/run_eval.py`: one worker per process with outbound network blocked and HOME/HERMES_HOME inside the
  run root. PROPOSED configs are in `scripts/m7c/configs/`.

## 3. Synthetic-provenance gap

`src/evaluation/provenance.py::require_experimental_lineage` calls the unchanged M7A `require_experimental` and adds four
checks:
* store re-validation, which catches tampered manifests;
* recursive ancestry through parent, matched NATIVE, stream record and root state;
* structural synthetic markers: fixture records, synthetic pools, synthetic task ids, mock model, fixture environment,
  injected model factory;
* approval anchoring: each configuration hash must appear in a human-recorded approval of the right area in
  `manifests/RQ2_APPROVALS.json`, which is still empty.

C04 shows that relabelling and re-hashing (laundering) is refused even with a test-fixture register. C05 covers NATIVE
ancestry. `heldout_gate` refuses real H tasks without a protocol-freeze and an A9 approval, and M7C refuses them even then
(C06). The runner also refuses every experimental plan in M7C.

## 4. Test results

| Run | Result |
|---|---|
| `results/m7c/final-bundle-2` (B01–B04) | 4/4 PASS |
| `results/m7c/final-pure` (C01–C07) | 7/7 PASS |
| `results/m7c/final-amendments` (A01–A03) | 3/3 PASS |
| `results/m7c/final-native` (E01–E07, after the review fixes) | 6/7: E07 FAIL pre-commit only because the 6 new regression files under `results/m7a/`, `results/m7b/` were untracked (additive; no committed file changed). Re-run after the commit: see M7D |
| `results/m7c/final-bundle`, `dev-pure-2` (before the review fixes) | 4/4, 7/7 PASS |
| `results/m7c/dev-pure-1` | 3 PASS, 4 errors: real defect found (M7A names the condition `RANDOM_K`, the validator compared `RANDOM`); fixed via `LABEL_CONDITION` |
| `results/m7c/dev-native-1` (E01–E07, genuine Hermes 0.22.5, 399 s, 0 network attempts; before the review fixes) | 7/7 PASS |
| Regression M5R (bundle import) | 20/20 PASS |
| Regression M4B episodes (genuine Hermes, bundle import) | 16/16 PASS |
| Regression M7A pure / M7B pure | 10/10, 7/7 PASS |
| Regression M5S placement/discovery/stats/docs | 22 PASS, 2 expected FAIL (§7) |
| M7B line-ending checker | OK |

No tests were skipped.

Native highlights:
* **E01.** 24 valuation episodes. FULL y = 1 ×6; EMPTY, BLANKED and FAMILY_REMOVED y = 0 ×6 each. This is scripted by
  the mock (success requires viewing a procedural skill of the task's family) and is not evidence.
* **E02.** 21 held-out episodes from genuine M7B stream records (k = 46 and 44 archived). Archive counts, eligible
  populations and stream ids match per replicate.
* **E03.** Crash at each of the 5 points, then resume. 4 attempts recorded as aborted, the post-commit one not re-run,
  7/7 committed once, outcomes equal to the uninterrupted run. An unacknowledged leftover lock is refused.
* **E04.** Environment-start failure retried (2 attempts → success). Transport failure ×3 attempts → missing
  `infrastructure_retries_exhausted`. A malformed tool call is a scientific failure with 1 attempt. A protocol violation
  is missing and STOPs the plan; a later run refuses.
* **E05.** Re-run executes 0 units. A duplicate commit, a corrupted result, a changed engine identity and a changed
  config are all refused. A foreign claim is skipped, also under `recover`; a foreign in-flight attempt stays open; a
  second process with a live worker id is refused.
* **E06.** Two worker processes (wA 3 units, wB 4 units) with separate homes. Outcomes equal the single-worker reference.
* **E07.** Git shows no change to committed evidence or engine code. RQ1 equals the bundle. 19 rq1 modules loaded, all
  from the bundle. The pilot identity verifies. `~/.hermes` is absent.

## 5. Native vs simulated

Genuine: the Hermes 0.22.5 `AIAgent` loop, skills tools, prompt builder, `skill_usage`, plugins and veto, M7A
materialization, M7B streams, and the RQ1 FakeALFWorld fixture via the verified bundle. Simulated: the model (offline
scripted mock, including transport and malformed-JSON faults), the environment (fixture task), tasks (synthetic ids),
the environment-start failure (patched `bridge.start`), the failed veto (`library_guard_plugin.STATE["test_disable"]`)
and crashes (`InjectedInterruption`).

## 6. Integrity and preservation

Nothing committed in M0–M7B was overwritten (E07 git check). New regression outputs are additive
(`results/m7a/regression-20261128-m7c-pure/`, `results/m7b/regression-20261128-m7c-pure/`). Replaced files are
archived byte-exact. No RQ1 writes, no university contact, no inference, no GPU, no real held-out task, no approvals
written, no protocol freeze, no push. All runs used Idle priority and two-CPU affinity, one at a time.

## 7. Expected regression failures and their amendment-aware replacements

The originals are unchanged and still fail by design:
* **M5S S08** asserts that the pilot identity manifest is `M5S_PILOT_PACKAGE.json`. It is now the explicitly amended
  `M7C_PILOT_PACKAGE.json`.
* **M5S V04** pins HEAD to the M5R checkpoint `8d78f688`.

`tests/m7c/test_m7c_amendments.py` re-asserts them without weakening them:
* **A01 (S08).** Every original S08 property holds for the M5S package, AND the M5S identity `929b7aff…` is recomputed
  from preserved bytes (archived replaced files + bundle + workspace). The M5S manifest is byte-identical to its commit.
  The M7C amendment verifies, names M5S as predecessor and declares exactly the changed/added/removed entries.
* **A02 (V04).** The pinned checkpoint is an ancestor of HEAD. No file under V04's protected paths that existed there
  was modified, deleted or renamed, either in later commits or in the working tree. Later history only added milestone
  audit reports.
* **A03.** A corrupted archive, a missing bundle file or a tampered amendment manifest each break the check.

## 8. Remaining blockers / open items

1. Linux transfer of the bundle is unvalidated. Run B01–B03 on the target before any episode.
2. Real-model token and GPU-runtime capture is not implemented; nothing exists to read under the mock.
3. All configuration values are PROPOSED: K = 2, budgets, order seed, and seeds `[0]`. `RQ2_APPROVALS.json` is empty, so
   no experimental execution is possible, by design.
4. The real Ollama / ALFWorld 0.4.2 adapters are not wired to the runner. Under M7C they are refused outright.
5. Only two local worker processes were exercised. The four-GPU layout is designed (spec §8) but not deployed.
6. The new regression directories under `results/m7a` and `results/m7b` are untracked until M7C is committed. Re-running
   M7B S10 or M7C E07 before then will flag them, as happened with the M7B pre-commit check.

## 9. M7D needs

The row schema and pairing rules are in spec §11. Pair on `pair_id`. Nest RANDOM draws within NATIVE replicates through
`matched_native_state_id`, and treat the replicate as the stream-level unit. Cluster on template, floorplan and family.
Treat `missing` / `not_committed` as distinct kinds of missingness. Refuse synthetic-designated rows for scientific
results. Require constant config, engine and pilot identities. Implement the SAP inference without changing this export.
