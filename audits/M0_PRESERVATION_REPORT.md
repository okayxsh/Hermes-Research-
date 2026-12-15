# M0 preservation and integrity report

- **Date:** 2026-11-14
- **Scope:** RQ2 M0 only. Create an isolated workspace, copy authoritative RQ1 inputs out of the verified archives, and verify them.
- **Not done (by design):** Hermes install or version selection, model or Ollama inference, GPU work, RQ2 implementation, commits or pushes.

**Verdict: PASS.** All required artifacts were recovered and verified. RQ1 is unchanged. The one provenance discrepancy is resolved (§5). The remaining open items are dependencies for later milestones (§7), not M0 failures.

## 1. Evidence classes

| Class | Meaning in this workspace |
|---|---|
| **Verified historical RQ1 evidence** | The 61 files under `inputs/`. Byte-identical to archive members or to a committed RQ1 repository file, and marked read-only. |
| **Newly created M0 records** | `README.md`, `manifests/RQ2_INPUT_MANIFEST.json`, this report, `protocol/DECISIONS.md`, `audits/m0-evidence/*`, placeholder READMEs, `.gitattributes`. |
| **Derived RQ2 working inputs** | None created. Native `SKILL.md` packages are an M2 task. |
| **Future planned RQ2 experiments** | E0–E5 per the Phase 1 audit. Nothing has been run. |
| **Missing or unresolved dependencies** | §7. |

## 2. Source archives (read-only, verified before and after)

| Archive | SHA-256 | `.sha256` sidecar | Manifest `archive_sha256` | Unchanged after M0 |
|---|---|---|---|---|
| `experiment/runs download results/rq1-final/03_Experiment_Archives/rq1-complete-experiment-final-20260914.tar.gz` (primary source; 3,736 members) | `2caf1532043dbbf12b5384b0895d595fedcd2326d245af3bb47beb219a5c5d09` | match | match | yes |
| `…/03_Experiment_Archives/rq1-evaluation-360-final-20260914.tar.gz` | `d52ed82e01a073f8c3382711d03f65916cb41ca89bc0b773e6845817bd37e4fd` | match | match | yes |
| `experiment/runs download results/rq1-archive/rq1-acquisition-180-final-20260914.tar.gz` | `442c18a40c18fc05e4c083595a2ea0ccf08f58061d2364768c379752e7e17f27` | match | (no manifest) | yes |
| `copy paste/rq1-evaluation-360-final-20260914.tar.gz` (duplicate) | `d52ed82e…e4fd` (identical to the above) | none | match | yes |

Members were read in memory with Python `tarfile`. No archive was unpacked on disk and no `tar -x` was used.

## 3. Artifact inventory (61 files, 61/61 verified)

Every file records:
- archive member path;
- expected member SHA-256 and size from the historical archive manifest;
- SHA-256 of the bytes read from the archive;
- SHA-256 of the written file, re-read from disk.

Verification requires all three hashes and the size to agree. The full per-file record, including run identifiers, is in `manifests/RQ2_INPUT_MANIFEST.json` → `artifacts`. Every row there is `"verified": true`.

Abbreviation: `…/` = `inputs/rq1-complete-experiment-final/repo/`.

| Group | Files | Key file → SHA-256 (first 16 chars) |
|---|---|---|
| Skill pool | 3 | `…/artifacts/acquisition-closeout/rq1-acquisition-240-final/final-skill-pool-50.json` → `58990cf8ed8e3089` (**authoritative**); extension snapshot `…/results/final/rq1-acquisition-gemma4-12b-ext-181-240/skill_pool.json` → `0f4fef683b68708a`; parent snapshot (34 skills) `…/results/final/rq1-acquisition-gemma4-12b/skill_pool.json` → `f71dad1c46c20466` |
| Library config | 2 | `…/artifacts/evaluation-libraries/libraries-0030f89e76c6bc4c.json` → `e01d3a569ee8373d` (**authoritative**, executed); `…/configs/libraries.yaml` → `3a1d121b1009d2ab` (**superseded** pre-amendment config, kept as conflict evidence only) |
| Core review | 6 | `…/artifacts/skill-validation/rq1-acquisition-240/core-validation-fast.csv` → `03d9b74d0a05010e` (**completed**); template `c038293983eae11a`; rubric `.md`; machine pre-screen `.csv`/`.json`; instructions |
| Task manifests | 5 + 1 | Frozen acquisition 1–180 `d002ec6f73bc35a1`; frozen extension 181–240 `860c66eedd7cd3c9`; frozen evaluation (30 valid_unseen) `340f52ce660f703d`; controlled failures `69e1d7e924db8991`; evaluation matrix (360 units) `a5d41d13dcef53ae`; plus `inputs/rq1-repo-275ae94/university-gpu/prospective/feasibility-200-candidate.json` → `c60ead3eddcae90f` (the 6 valid_seen tasks used by RQ1 feasibility and engineering-500) |
| Acquisition provenance | 12 | 240 and 180 closeout manifests and yield reports; hard-cap verification; library feasibility; parent and extension `run_manifest.json` and `manifests/acquisition.json` |
| Frozen identities and environment | 3 | `frozen-identities.json`, `git.json`, `environment.txt` (RQ1 evaluation reproducibility) |
| Freezes | 7 | acquisition / extension / evaluation protocol, environment and amendment freezes |
| Approvals | 10 | acquisition, extension and evaluation-amended approval records |
| Decisions | 12 | archived `docs/decisions/001`–`012` |

**About the RQ1 repository file:** `feasibility-200-candidate.json` was copied from the RQ1 worktree at HEAD `275ae94a515304613c88943dccdc3e767f81ae75`. Its git blob ID equals the committed `HEAD:` blob, so it is the committed content, not an uncommitted edit.

**Deliberately excluded:** both copies of `KEY-DO-NOT-SHARE-WITH-RATERS.json`. This is the hidden RQ1 condition key; RQ2 doesn't need it and it must stay sealed. RQ1 outcome data (merged results, ratings) was also not copied, because it is not an RQ2 input.

## 4. Skill corpus verification

**50 skills recovered and verified.**

| Check | Result |
|---|---|
| Entries / unique `skill_id` / unique `text_sha256` / unique titles | 50 / 50 / 50 / 37 |
| `pool_index` 1–50 in sequence | pass |
| Per-skill: `sha256(text) == text_sha256 == provenance.response_sha256`; `text == "TITLE: "+title+"\nBODY: "+body`; `skill_id == "skill_"+sha256(source_task_id\0title\0body)[:16]`; source task in `train` | 50/50 pass (0 failures). Bodies are unaltered. |
| Family counts | pick_and_place 11, pick_two_and_place 8, look_at_object 4, clean_and_place 9, heat_and_place 15, cool_and_place 3 |
| Final `pool_hash` equals the extension snapshot `pool_hash` | pass (`7fb4b72df6f197bd097e79ae346e5ad6498efc24ed6aa6b30c63408daf1196ba`) |
| Final pool skill records identical to the extension snapshot records | pass |
| Parent 34-skill snapshot is an exact prefix of the final 50 | pass |
| Final pool's declared authority hash matches the extension snapshot member hash | pass |
| Each skill's `source_episode_events_log` exists in the archive manifest | 50/50 |
| Each source log contains a `post_success_learning` event whose response equals the skill text | 50/50 |
| Libraries: NoLib ⊂ Core-6 ⊂ Accum-12 ⊂ Accum-18 (0/6/12/18), all in the pool, no text mismatches | pass |
| Library file's `raw_pool_hash` equals the pool hash; its `core_review_sha256` equals the copied completed CSV | pass |
| Core review CSV: 50 rows, text hashes match the pool; verdicts 6 PASS (the Core-6) and 44 blank (never reviewed under Rule A) | as recorded |

**Conflicting versions and which is authoritative.** The archive holds several skill-pool files:
- the final pool (50);
- the extension snapshot (50, identical records and pool hash);
- the parent snapshot (34, an exact prefix);
- prelaunch smoke-check pools, which were not copied. One prelaunch extension check holds 36 skills: 34 matching skills plus 2 smoke-test skills marked `scientific_evidence:false`.

The final pool is authoritative by its own `authority` record, the hash equalities above, and the library file's `raw_pool_hash`.

For libraries, `libraries-0030f89e76c6bc4c.json` is authoritative: it is what the approved Decision 012 freeze executed. The archived `configs/libraries.yaml` (Clean-24/Accum-60/Accum-96) is superseded.

## 5. The 51 TITLE replies versus 50 skills: resolved

Every acquisition episode log was scanned, covering both runs (240 episodes). There are 51 `TITLE:` responses, and all 51 match a pool skill byte-for-byte. One text appears twice: `skill_8411526f642c6c52` (pool #1, look_at_object, "Light Source Activation"). It was generated in the parent run, and the same text was regenerated in an extension episode (`rq1-acquisition-gemma4-12b-ext-181-240/logs/acquisition/c844291f…/b94ee52f-…/episode/episode-events.jsonl`).

That second reply was rejected as an exact normalised duplicate. This matches the 240-episode yield report: 1 duplicate rejection, extension run, look_at_object. **Status: resolved by evidence, not a defect.**

A note for RQ2: this skill was independently re-derived once during acquisition.

## 6. RQ1 isolation evidence

- **Files:** I hashed every file under the research folder, excluding `rq2-workspace/`, before M0 and after M0 (including `git init`). All **4,915 files are identical**. The two listings are byte-identical (`sha256` of both = `c2a71074fa01e5eab36c665319d51bcf98e6469d60831de2f84afd92ad7b2bbe`) and are stored in `audits/m0-evidence/`.
- **Git:** recorded with `--no-optional-locks` before and after, and **identical**:
  - RQ1 worktree on `feat/rq1-engineering-500-nov09-readiness` @ `275ae94a…`, 0 status entries;
  - `runpod-preparation-clone` on `runpod-preparation` @ `bca2e2c0…` with its 5 pre-existing uncommitted edits and 1 untracked folder, untouched;
  - all 22 refs unchanged.
- **Scripts:** no RQ1 script was run.
- **Workspace repo:** before `git init`, no git repository existed in or above the workspace (`rev-parse` fails), so the new repository is independent. It has no commits and no remote.
- **Source archives:** re-hashed after copying; unchanged (§2).

## 7. Open and unresolved dependencies (carried forward)

1. **No Hermes source or install** in the research folder. The RQ1 runs recorded 0.21.2 (`939e45c9`) and the prospective environment reports 0.22.5. Version choice is open (DECISIONS D1).
2. **Usage telemetry:** none exists for any of the 50 skills. RQ1 acquisition only wrote skills, and RQ1 evaluation used its own SBERT top-3 retrieval, not Hermes's `skills_list`/`skill_view`.
3. **Native format:** the skills are custom JSON records (TITLE plus a 69–165 character BODY). There is no `description`, and titles collide (37 unique). Converting to `SKILL.md` and adopting into the curator is M2 and needs decisions D5 and D6.
4. **Human review:** 44 of 50 skills have never had a human quality verdict.
5. **Stale RQ1 documentation, recorded but not edited:** the repo's `docs/decisions/012-…md` reads "UNAPPROVED", but the archived approval record shows `status: APPROVED` at 2026-09-14T07:29:22Z. The RQ1 worktree's `.git` pointer still references the old OneDrive path.
6. **Engineering-500 continuation status** is unknown from the files (218/500 reported). It is not RQ2 evidence and was not touched.
7. **Seen-split game-file availability:** the 30 Oct evidence audit recorded 111 `missing_game_file` exclusions. Re-verify before RQ2 task selection.

## 8. Reproducing this report

- Copy script: `audits/m0-evidence/m0_preserve.py`, invoked as `python -I m0_preserve.py <research-root> <new-workspace> <summary.json>`. It refuses to run if the workspace already exists and writes only inside it.
- Full verification output: `audits/m0-evidence/m0_verification_summary.json`.
