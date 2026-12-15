# M3 — Native vs reference archival parity report

**Result: 1,120 / 1,120 transition cases agree, with 0 mismatches and 0 real-clock leaks, over 25 seeded schedules in 5 batches.** A re-run of batch 0 from the same seeds produced a byte-identical trace file.

## 1. What was compared

- **Native:** Hermes 0.22.5 (`bf0203a7`), using real handlers under `bind_native_clock` with `apply_automatic_transitions(now=virtual)` (`tests/m3/test_parity.py`, sha256 `5865ecdc…`).
- **Reference:** `src/policies/native_reference.py` (sha256 `48b70899…`).
  - **Independent of Hermes.** Its only imports are `__future__`, `dataclasses`, `datetime` and `typing`; this was checked statically by AST in `parity-coverage.json`.
  - It is written from the rule statement R1–R8 established empirically in M1 and Stage 1, with its own data model (`RefSkill`) and arithmetic: idle duration compared with thresholds, rather than cutoff timestamps compared with anchors.
- **A test case** is one skill × one curator pass. Each skill is compared on `state`, presence in the live tree, `use_count`, `view_count` and `patch_count`. Per-pass transition counts (stale / archived / reactivated) are compared too.
- **Schedules** (`src/workload/schedules.py`, sha256 `587188d2…`), seeds 0–24:
  - 8 synthetic skills each;
  - roles drawn per seed: managed, pinned or unmanaged, with `fx-07` always cron-referenced;
  - kinds by `seed mod 8`:

| Kind | What it contains |
|---|---|
| `all_idle` | no activity; passes at S−1 s, S, A−1 s, A, A+5 d |
| `all_busy` | frequent view/use/patch to day 120; 4 passes |
| `boundary` | staggered single activities; passes at exactly last-activity + {S−1 s, S, S+1 s, A−1 s, A, A+1 s}; plus never-used anchors at the epoch |
| `random` | mixed none / rare / frequent rates over 60–150 days; 4 random passes; 50 % include a restore-all-archived event |

- **Ordering rule** (fixed, documented): at equal timestamps, events come before restores, which come before passes. Events aimed at a skill that is not in the live tree are dropped by **both** sides, each deciding from its own state.

## 2. Results by batch

| Batch | Seeds | Cases | Mismatches | Leaks | Traces sha256 |
|---|---|---|---|---|---|
| 00 | 0–4 | 264 | 0 | 0 | `3b2dfffaf0195a2ab62de69d9c9d8920caef5a9e0c796dc6c2c7761f52ff9393` |
| 01 | 5–9 | 168 | 0 | 0 | `d459b68771397979f581324d5e283a1e11458e91509a6177d4460d8815f38039` |
| 02 | 10–14 | 256 | 0 | 0 | `d0a2b6357710f22e8072969715fc0e63a44e66bc6553815910018fb2798e939f` |
| 03 | 15–19 | 264 | 0 | 0 | `0415227fb422d309f1902c1dc68b729eb42bbd624f38a816e818f2555d5e2535` |
| 04 | 20–24 | 168 | 0 | 0 | `0fd61010bbb8add9e208b6db121785f4bb1daab1eeb9823a35d055c91833a608` |
| **Total** | **25 schedules, 140 passes** | **1,120** | **0** | **0** | |
| Re-run 00 | 0–4 | 264 | 0 | 0 | identical to batch 00 |

`mismatches.jsonl` was never created, because no mismatch occurred. Had one occurred, every one would have been preserved, and the reference simulator was never adjusted to agree.

## 3. Coverage (`results/m3/parity/parity-coverage.json`)

| Required scenario | Coverage |
|---|---|
| Mixed activity frequencies | 60 random-kind passes; 133 cases with ≥ 5 views |
| Long inactivity | `all_idle` passes up to A+5 d; random horizons up to 150 d + 40 d |
| Multiple curator passes | 140 passes (4–12 per schedule) |
| Exact threshold boundaries | 48 passes in boundary schedules (±1 s around S and A), plus `all_idle` boundary passes |
| No-activity schedules | 4 `all_idle` schedules (seeds 0, 8, 16, 24) |
| Protected skills | 116 pinned cases, 140 cron-referenced cases |
| Unmanaged skills | 100 cases |
| Restored skills | 11 schedules with restore events; 8 restored-then-re-evaluated cases |
| Different view and patch histories | 60 patched-but-never-used cases; 133 cases with ≥ 5 views; never-viewed cases in every `all_idle` schedule (the maximum view count was not tabulated) |
| Every managed skill archived | 23 passes |
| No skill archived | 54 passes |
| Transitions exercised | 129 archive, 86 stale, 11 reactivation |
| Final states | 611 active, 231 stale, 278 archived cases |

## 4. Reproducibility

Everything is reproducible from `make_schedule(seed)` for seeds 0–24 and the recorded code hashes: `scripts/m3/run_m3.py test_parity <dir> batch=<b> size=5`. Batch 0 was re-run and gave byte-identical traces. Each batch writes a resumable `checkpoint.json` after every schedule.

## 5. Limits of this parity evidence

- **Bundled-skill seeding and re-anchoring are out of scope** for the reference (RQ2 uses no bundled skills). Native behaviour there is characterised in Stage 1 (S1-05).
- **Patch events use the native telemetry call `bump_patch`,** not file-editing `skill_manage`.
- **Thresholds were the native defaults (14/30 d) only.** Configured thresholds were verified natively in M1 (T31), but not under parity.
- **Agreement shows the reference reproduces native behaviour on this workload family.** It isn't a proof for every possible workload. Re-run the parity suite on any Hermes version change.
