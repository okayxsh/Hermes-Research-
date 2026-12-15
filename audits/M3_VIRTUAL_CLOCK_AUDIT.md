# M3 — Virtual clock audit (Hermes 0.22.5 native curator)

- **Date:** 2026-11-14.
- **Scope:** M3 only, infrastructure validation; not a research experiment. There was no model, no GPU, no agent conversation and no task workload.
- **Hermes:** 0.22.5 at `bf0203a794a07aac3ff764972ab9087baa4e4f4e`, imported from the verified commit zip. This is the provisional engineering target, not frozen.
- **Native defaults tested:** stale after 14 d, archive after 30 d.
  - Consolidation was off by default and never invoked.
  - The background skill review was never triggered: no agent turns ran.
  - The automatic curator was never invoked: transitions were called directly with an explicit `now`.

**Verdict: PASS.** Every timestamp that influences a native archival decision is controlled. All bookkeeping timestamps are either controlled or explicitly accounted for (§3).

**Evidence:**

| Stage | Checks | Time | Location |
|---|---|---|---|
| Stage 1 | 7/7 | 74 s | `results/m3/stage1-run-1` |
| Stage 3 | 9/9 | 13 s | `results/m3/stage3-run-1` |
| Stage 6 | 4/4 | 32 s | `results/m3/stage6-run-1` |
| Parity | 1,120/1,120 cases, 25 schedules | — | `M3_ARCHIVAL_PARITY_REPORT.md` |

## 1. Stage 1: the `first_seen_at` question, established by experiment

| ID | Finding | Value |
|---|---|---|
| S1-01 | Before any curator pass, all 50 adopted RQ1 skills have `first_seen_at = null` and `created_at` = the **real** adoption time. Native defaults: stale 14 d, archive 30 d. | 50/50 null; all `created_at` on 2026-11-14 |
| S1-02 | A native pass at an injected virtual `now` (2026-01-01Z) **does not touch** `first_seen_at` or `created_at` of adopted skills, and seeds nothing. | `seeded` 0; 5/5 unchanged |
| S1-03 | The fallback anchor for never-used adopted skills is `created_at`. Relative to each skill's own `created_at`: +14 d − 1 s gives active (grace), +14 d gives stale, +30 d gives archived. | as stated |
| S1-04 | `first_seen_at` is **not read by the decision**. Forcing it to `created_at + 100 d` did not prevent archival at `created_at + 30 d`. | archived; value preserved |
| S1-05 | **Real-clock substitution exists, but only for bundled skills.** On the first pass a never-used bundled skill is re-anchored: **both `first_seen_at` and `created_at` are overwritten with real UTC**, ignoring the injected `now`. This happens once; a second pass leaves it alone. | Source: `tools/skill_usage.py:421-430` (`reanchor_clock`) and `:412-418` (`seed_record_if_missing`); trigger in `agent/curator.py:237-242` |
| S1-07 | Repeated passes inside the grace window never move an adopted skill's anchor. | `created_at` unchanged; `first_seen_at` null |

**Conclusion.** The clock reset suspected in M2 **does not apply to the 50 adopted RQ1 skills**. It applies only to Hermes's bundled skills, which RQ2 excludes. For adopted skills the decision-relevant real-clock value is `created_at`, the real adoption time. The virtual-clock system sets it in virtual time instead (§2, Stage 6).

## 2. Virtual-time strategy (`src/workload/virtual_clock.py`, sha256 `49100e1c…`)

1. **Fixed synthetic epoch:** `2026-01-01T00:00:00Z`. `VirtualClock` is timezone-aware and settable, and it **refuses to go backwards**.
2. **Evaluation time.** Every curator pass calls the native `agent.curator.apply_automatic_transitions(now=clock.now())`, Hermes's own injection parameter. `evaluate()` never passes `None`, so Hermes can't fall back to the real clock.
3. **Bookkeeping stamps.**
   - `bind_native_clock(clock, tools.skill_usage)` rebinds the single module attribute `tools.skill_usage._now_iso` to the virtual clock for the duration of a `with` block, then restores the original function object and verifies the restore.
   - All native stamping inside `skill_usage` reads `_now_iso` as a module global at call time: `created_at` (new records and adoption), `last_viewed_at`, `last_used_at`, `last_patched_at`, `archived_at` and `first_seen_at`.
   - **No Hermes source file is modified.** This is a scoped runtime binding, documented here and enforced by a guard against nesting.
4. **Activity events go through native code** under the bound clock:
   - the registered `skill_view` handler `_skill_view_with_bump`, which counts as both view and use;
   - `bump_use`, Hermes's preload and cron load path;
   - `bump_patch`, the telemetry call that `skill_manage` makes; it doesn't edit file content;
   - `adopt_skill`, `set_pinned` and `restore_skill`.
5. **Starting state.**
   - Records are created by Hermes's own `_empty_record()` under the bound clock (`initialise_records`), so `created_at` = epoch with zero activity.
   - For the M2 library, **native re-adoption under the bound clock** (Stage 6 L2) is the recommended route. Hermes itself stamps `created_at` = epoch, and the result is **byte-identical on repetition**: the `.usage.json` sha256 is `e8e52e821efc7cc7316985c9ef2b89315e6f1e1caf16346af02370dc700da7ae`, saved at `results/m3/stage6-run-1/virtual-start-usage.json`.
   - The alternative `rebase_adopted_library` changes only `created_at`, from real adoption time to epoch. It is the one synthetic field edit, and it refuses records that have any activity (L1).
   - **No usage history is manufactured** in either route.

## 3. Time-source inventory, all accounted for

| Source | Field / use | Decision input? | Controlled by |
|---|---|---|---|
| `apply_automatic_transitions(now=…)` | evaluation time | **Yes** | explicit virtual `now` |
| `skill_usage._now_iso` | `last_used_at`, `last_viewed_at`, `last_patched_at` | **Yes** | `bind_native_clock` (Stage 3 B02–B05, parity leak check) |
| `skill_usage._now_iso` | `created_at` (never-used anchor) | **Yes** | bound clock at record creation or adoption (B07, L2) |
| `skill_usage._now_iso` | `archived_at` | No (bookkeeping) | bound clock: virtual when bound (B09) |
| `skill_usage._now_iso` | `first_seen_at` | No for adopted skills (S1-04); bundled only | bound clock if bound; bundled skills out of scope |
| `datetime.now` in `archive_skill` | collision-suffix **folder name** only | No | not controlled; irrelevant (no collisions in the tests) |
| `skill_ledger` | audit ledger entries | No | not controlled; bookkeeping only |
| `should_run_now` / `run_curator_review` | scheduling and run state | No; not called | automatic curator not invoked |
| `run_curator_review` claim lock | lock staleness | No; not called | — |

**Parity leak check.** After each of the 25 schedules, every `created_at` and `last_*_at` in the native store was checked to lie inside `[epoch, epoch + horizon]`. Result: **0 leaks**.

## 4. Native boundary and eligibility results under virtual time (Stage 3, 9/9 PASS)

All thresholds are **inclusive**: idle ≥ threshold counts as past it. Boundaries are exact to the second.

| ID | Case | Result |
|---|---|---|
| B01 | Never-viewed (anchor = epoch) | 14 d − 1 s: active (grace) · 14 d: stale · 14 d + 1 s: stale · 30 d − 1 s: stale · 30 d: **archived** · 40 d: archived |
| B02 | Recently viewed | active at +1 d and +14 d − 1 s |
| B03 | Frequently viewed but recently inactive, vs rarely viewed but recently active | 20 views, last on day 19, gives **archived** at day 51 (idle 32 d). 1 view on day 50 stays **active**. |
| **B04** | **Different lifetime view counts (26 / 2 / 1), identical last-activity time** | **Identical decisions at every pass:** active, stale, stale, archived, archived |
| B05 | Patched but never used | anchors on `last_patched_at`; grace until 14 d; archived at 30 d |
| B06 | Pinned / unmanaged / cron-referenced / plain managed, after 130 idle days | first three untouched; managed one archived |
| B07 | Native adoption under the bound clock | `created_at` = virtual adoption time; drives the transitions (active, stale, archived) |
| B08 | Archived, then restored | Archived skills leave the live tree and can't be viewed. Restore makes them active **with the old clock**, so they are re-archived on the next pass. A restored skill that is then used survives. |
| B09 | `archived_at` while bound | virtual (`2026-01-31T00:00:00+00:00`) |

**Scientific implication (B03, B04).** The native policy is purely **recency-based**. Lifetime use frequency has **no effect** on the decision except through the zero-use grace rule. RQ2's "low-frequency" construct must be expressed as inactivity relative to the 14/30-day thresholds (DECISIONS D3).

## 5. Stage 6: the M2 library under virtual time (disposable copies only; 4/4 PASS)

- **L1:** the rebase route changes only `created_at` (50/50 at epoch); zero activity for all.
- **L2:** native re-adoption under the bound clock gives 50 clean records stamped at the epoch, and a repeat is byte-identical.
- **L3:** at virtual day 30, the 25 never-used skills are archived and disappear from `skills_list`; a 5-skill sample can't be viewed. The 25 used on day 20 stay listed and viewable.
- **L9:** the clean M2 library `results/m2/run-A-1/home` is unchanged (fingerprint of `.usage.json` plus all 50 `SKILL.md` files).

**Replaying native usage events under virtual time is feasible without modifying Hermes's source.** Native view, use and patch calls made under the bound clock stamp virtual times; this was shown in Stage 3, Stage 6 and all 1,120 parity cases. The M4 agent driver will need to hold the binding while it advances the clock between episodes.

## 6. Resource use and stability

- Every run used **one process at a time**, Idle priority, CPU affinity `0x3` (2 of 16 logical CPUs).
- Writes were paced (sleep every 10 copies; 20 ms per native operation; 0.3 s between schedules).
- Run times: Stage 1 74 s, Stage 3 13 s, Stage 6 32 s, parity batches 15–36 s each (6 runs including the reproducibility re-run).
- No instability, no crash, no timeouts.
- **Largest single write burst:** copying the M2 library, about 101 small files.
- Nothing else was extracted, installed or recursively scanned in `vendor/`.

## 7. Preservation evidence

- M0 inputs: 61/61 SHA-256 hashes unchanged and read-only.
- RQ1 archives: 4/4 unchanged.
- RQ1 git state: byte-identical to the M0 record (`audits/m3-evidence-git-after.txt`).
- Outside the workspace: 4,915 files, 0 added, removed or modified (`audits/m3-evidence-isolation.json`).
- M1 and M2 evidence: 0 files modified since M3 began (`results/m1`, `results/m2`, M1/M2 audits and manifests, `tests/m1`, `tests/m2`, `library/`, `src/corpus`).
- The clean M2 library fingerprint was unchanged in both Stage 1 and Stage 6.
- No real `~/.hermes` was created.

## 8. Remaining scientific risks

1. **Purely recency-based curation** (B03, B04). The "fire-extinguisher" error can only arise from inactivity, never from low lifetime frequency on its own. The RQ wording must reflect this (D3).
2. **The virtual clock depends on one module-attribute binding.** A future Hermes version could stamp time through another path. The leak check (§3) must be re-run in the final environment and on every Hermes version change.
3. **Patch events in the parity runs used `bump_patch`, not file-editing `skill_manage`.** File edits also defeat view de-duplication (M1 T07). M4 must decide whether edits are allowed in the experiment.
4. **Bundled skills re-anchor on the real clock** (S1-05). The experiment must contain **no bundled skills**, or set `prune_builtins: false`, the 0.22.5 default.
5. **Not covered:** live-agent paths (the background reviewer, the compression reset inside real turns), and Linux locking.

## 9. Prerequisites for M4 (native agent driver)

1. **Researcher decisions:**
   - **D1:** confirm 0.22.5 and the university install's commit.
   - **D3:** the recency construct.
   - **D7:** the virtual-time mapping, i.e. how many virtual hours or days one episode advances, the evaluation cadence, and which thresholds to use (defaults 14/30, or explicitly configured ones).
   - **D8:** the task-stream distribution.
   - **D11:** background agents off.
2. **Starting state:** a virtual-time starting library made by native re-adoption under the bound clock (L2 procedure).
3. **The driver must:**
   - hold `bind_native_clock` for the whole run;
   - advance the clock only forward;
   - pass `now=` explicitly to every curator pass;
   - keep `curator.enabled: false` with transitions called explicitly;
   - set `skills.creation_nudge_interval: 0`;
   - leave consolidation off.
4. **Model tool-calling capability is still unverified.** It needs a GPU pilot (M6), under the existing low-load rules.
