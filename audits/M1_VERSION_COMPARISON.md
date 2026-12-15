# M1 — Hermes 0.21.2 vs 0.22.5: native skill and curator comparison

- **Date:** 2026-11-14.
- **Basis:** the same 35-check test file (sha256 `5e5d41dc…`) run against both revisions in fresh isolated homes. Both give 35 PASS and 5 OBSERVED; see `results/m1/test-summary.json`.
- **Source identity:**
  - 0.21.2 checkout: 12,679/12,679 files match commit `939e45c9`;
  - 0.22.5 zip: 20,799/20,799 files match commit `bf0203a7`.
- **Status:** this is a **recommendation only**. The Hermes version for RQ2 is decision D1 in `protocol/DECISIONS.md` and remains **OPEN** until the researcher approves it.

## 1. Measured differences

These come from running both revisions.

| Aspect | 0.21.2 (`939e45c9`) | 0.22.5 (`bf0203a7`) | Check |
|---|---|---|---|
| Default `stale_after_days` / `archive_after_days` | **30 / 90** | **14 / 30** | T20, T20o |
| Default `prune_builtins` (bundled skills are curation candidates) | **true** | **false** | T20 |
| Location of the prune-builtins getter | `agent.curator.get_prune_builtins` and `tools.skill_usage._prune_builtins_enabled` | `tools.skill_usage._prune_builtins_enabled` only | T20f |
| Threshold of `0` | accepted; everything is immediately stale | rejected; falls back to the default (14), with a warning that values must be ≥ 1 | T31z |
| `created_by` written by a foreground `skill_manage create` | `None` | `"learn"` | T11o |
| Consolidation forced on with zero managed skills | **attempts the model fork anyway (bug)** | correctly skipped ("skipped (no candidates)") | T44 |
| Third-party libraries loaded by the skill/curator modules | PyYAML | ruamel.yaml (Hermes's YAML layer, `hermes_yaml.py`) | env snapshots |

T27o (`archived_at` uses the real clock) differs only in its timestamp value; the behaviour is the same in both.

## 2. Measured equivalences

Both revisions behave the same on all of these:
- telemetry: T01–T08, T13 — `skill_view` counts as both view and use, with identical de-dup rules;
- provenance: T10, T12, T14, T14b — unmanaged by default, managed via background review or adopt, and adopting without a record starts the clock;
- protections: T15, T16, T29 — hub, bundled, pin and cron;
- transition rules and second-exact boundaries: T21–T26;
- archive hiding and restore-then-re-archive: T27, T28;
- bundled-skill seeding: T30;
- config overrides: T31;
- wall-clock parity: T32;
- curator gating: T40–T43 — disabled, paused, first-run deferral, consolidation off by default;
- the background-reviewer config key: T45.

## 3. Differences known from source reading only (not exercised in M1)

From the Phase 1 audit:
- 0.22.5 adds a `first_seen_at` field and re-anchors bundled skills' clocks;
- it adds a run-claim lock;
- curator backups are taken only before consolidation passes (`keep` 2 instead of 5);
- view de-dup is applied after the view and is disabled inside the background-review fork, so every fork view counts.

None of these was run in M1. The background-review difference matters only if the reviewer is enabled; the recommended setup disables it.

## 4. Assessment by criterion

| Criterion | 0.21.2 | 0.22.5 |
|---|---|---|
| Curator eligibility rules | Same managed-skill logic. Bundled skills curatable by default, so they must be excluded or turned off. | Same logic. Bundled skills **not** curatable by default, so the default is cleaner for an experiment. |
| Default inactivity thresholds | 30/90 d, so a longer virtual time span must be simulated | 14/30 d, which is shorter |
| Usage/view telemetry | Identical (measured) | Identical (measured); reviewer-fork de-dup differs (source only) |
| Archive/restore semantics | Identical (measured) | Identical (measured) |
| Configuration and background control | Same keys. A zero threshold is silently accepted, so a misconfiguration can archive everything. | Same keys. Values below 1 fall back with a warning, which guards against a degenerate config. |
| Known defects relevant to RQ2 | Zero-candidate consolidation fork (irrelevant if consolidation stays off) | None found in M1 |
| Integration complexity | Standard dependencies for Python 3.11–3.13. **Declared incompatible with 3.14**, though M1 ran on 3.14. | Core dependency markers target Python ≥ 3.14 (earlier Pythons are bridged by Hermes's own tooling). Needs `ruamel.yaml`. |
| Link to RQ1 | Same version string as the RQ1 runs. But RQ1 used Hermes **only as a tool registry**: no native skill tools, no curator. So continuity is nominal, not behavioural. | The prospective university environment file reports **0.22.5**, so RQ2 would not need an older Hermes installed on shared hardware. |
| Reproducibility and scientific validity | Fully characterised for the tested surface | Fully characterised for the tested surface; safer defaults; bug fixed |

## 5. Recommendation: 0.22.5 (`bf0203a7`), pending researcher approval (D1)

**Reasons:**
1. **Behaviour that matters to RQ2 is identical** across the measured surface, so choosing 0.22.5 loses no characterised behaviour.
2. **Safer experimental defaults.** `prune_builtins` is off, and thresholds are bounded at 1 or more. A configuration slip can't silently archive bundled skills or the whole library.
3. **The consolidation bug is fixed**, so an accidental model fork can't happen with no candidates.
4. **Matches the environment RQ2 is expected to run in.** The university GPU environment reports 0.22.5.
5. **RQ1 continuity isn't a real reason to prefer 0.21.2.** RQ1 never exercised the native skill tools or the curator.

**Conditions before freezing:**
- **Confirm the commit, not just the version string.** Check that the university install is exactly commit `bf0203a7`; the prospective file reports only the string "0.22.5".
- **Re-run the M1 suite** (`scripts/m1/run_native_tests.py`) in the final execution environment, on that environment's Python and dependency versions, and archive the result.
- **Record the `created_by: "learn"` label for foreground creates.** It doesn't change eligibility (only `"agent"` is managed), but corpus-import code must not assume `None`.
- **Fix the thresholds and virtual-time mapping explicitly in the protocol** (D7). Don't rely on either version's defaults.
- **If 0.21.2 is chosen instead:**
  - set `curator.prune_builtins: false`;
  - never set a zero threshold;
  - keep consolidation off, because of the zero-candidate bug;
  - run it on Python 3.11–3.13 for the final study, which is its declared range.
