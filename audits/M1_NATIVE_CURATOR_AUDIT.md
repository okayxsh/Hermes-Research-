# M1 — Native Hermes curator verification audit

- **Date:** 2026-11-14
- **Scope:** M1 only. This establishes what Hermes's skill telemetry and curator actually do, by running the real Hermes code on synthetic fixture skills. There was no model inference, no GPU, no agent driver and no RQ1 corpus import.
- **Verdict: PASS.** The native rules relevant to RQ2 were exercised directly on both revisions:
  - 35/35 automated checks passed per revision, on an identical test file;
  - 5 behaviours per revision were recorded as observations;
  - nothing failed.
- **Live-agent behaviour still open.** A small set of behaviours that only occur inside a live agent turn are source-verified only, not exercised (§6).

Revisions tested:
- **0.21.2** = `939e45c91d751fadd94dcd1b873ac3cb44846213` (tag `v2026.9.11`, the RQ1 historical reference);
- **0.22.5** = `bf0203a794a07aac3ff764972ab9087baa4e4f4e` (tags `v0.22.5`, `rc.3-v0.22.5`).

The version comparison and recommendation are in `M1_VERSION_COMPARISON.md`.

## 1. Incident record and deviations from the M1 brief

### Three system crashes

On 2026-11-14 the host blue-screened three times with **bugcheck 0x133 DPC_WATCHDOG_VIOLATION**. The reboots were at 18:17, 18:29 and 18:54.

| Crash | Activity at the time (from file timestamps) |
|---|---|
| 1 | WSL2 setup. The full 0.21.2 checkout onto `/mnt/c` completed (18:06–18:08) and later verified intact. The crash came during the next step, venv creation and the complete-lock dependency install (from 18:13). |
| 2 | WSL2 complete-lock dependency install, retried after reboot (18:19–18:24+) |
| 3 | Native-Windows extraction of the ~20k-file 0.22.5 zip (18:44 onward), even at Idle priority on 2 CPUs with throttling |

Activities that did **not** crash the machine:
- a 336 s read-only verification of 12,679 files;
- a single 96 MB download;
- every later step.

**Conclusion:** bulk creation of small files triggers the fault on this machine. Reading files and CPU load do not.

### Method adopted after the crashes

These rules were approved by the researcher:
- native Windows only;
- one process at a time, at Idle priority, pinned to 2 of 16 logical CPUs;
- no source extraction: 0.21.2 uses the already-present verified checkout, and 0.22.5 is imported straight from the zip;
- no bulk installs (only `ruamel.yaml`, 39 files);
- standard-library `unittest` instead of pytest;
- one shared test home per run.

Every M1 step after the crashes took 1–15 s.

### Deviations from the brief, disclosed

1. **Linux/WSL environment → native Windows.**
   - Hermes's skill-usage store supports Windows locking (`tools/skill_usage.py:23-74`, `msvcrt`).
   - No test exercises OS-specific behaviour, but Linux-specific locking was not exercised.
2. **Python 3.14.4.** This is inside 0.22.5's declared range but outside 0.21.2's (`<3.14`). All 0.21.2 checks pass regardless.
3. **PyYAML 6.0.1** was used for 0.21.2, against the lock's 6.0.3 (patch level).
4. **Two incidents outside the workspace, both found and corrected:**
   - A mis-quoted command created a stray `vendor/` clone at the research-folder root at 18:01. It was moved into `rq2-workspace/vendor/` the same session; the M0 baseline shows it never existed before.
   - The isolation check (§8) confirms the root folder is otherwise unchanged.
5. **Leftover WSL artifacts.** These are listed in `manifests/M1_ENVIRONMENT_LOCK.json` and were left in place, because deleting them would be another bulk I/O burst. No M1 result uses them.

## 2. Evidence and reproducibility

| Item | Location |
|---|---|
| Tests (35, stdlib unittest) | `tests/m1/test_native_curator.py` (sha256 `5e5d41dc…`) |
| Runner (isolation guards, evidence writer) | `scripts/m1/run_native_tests.py` (sha256 `1614eda2…`) |
| Final runs, one fresh home each | `results/m1/run-0.21.2-c/`, `results/m1/run-0.22.5-b/` (`results.jsonl` = input / expected / observed / verdict per check; `summary.json`; `unittest.log`) |
| Superseded runs (kept, reasons recorded) | `results/m1/run-0.21.2-a`, `-b`, `run-0.22.5-a`. Their only differences were test-harness gaps, never Hermes failures. |
| Combined summary | `results/m1/test-summary.json` |
| Source identity checks | `results/m1/phase1/verify-0.21.2.json` (12,679/12,679 files), `verify-0.22.5-zip.json` (20,799/20,799 files) |
| Environment lock | `manifests/M1_ENVIRONMENT_LOCK.json` |
| Isolation evidence | `audits/m1-evidence-isolation.json`, `audits/m1-evidence-git-after.txt` |

**Isolation in every run:**
- `HERMES_HOME`, `HOME` and `USERPROFILE` all pointed inside the run folder;
- credential environment variables were removed;
- the real `~/.hermes` was never created (checked after every run);
- no `.pyc` files were written into the vendor sources.

**Verdict vocabulary:**
- **PASS / FAIL:** the observed value was compared with a value expected from source reading.
- **OBSERVED:** the behaviour is recorded but no expectation was asserted.
- **UNVERIFIED:** the behaviour could not be exercised (§6).

## 3. Verified telemetry behaviour (identical in both revisions unless noted)

| ID | Behaviour verified by execution |
|---|---|
| T01 | `skills_list` creates and changes no telemetry. |
| T02 | `skill_view`, the registered tool handler `_skill_view_with_bump`, increments **both** `view_count` **and** `use_count` and sets both timestamps. Telemetry is recorded even for unmanaged skills. |
| T03 | A repeat view of an unchanged skill **in the same task** returns a de-dup stub (`dedup: true`) and is **not** counted. |
| T04 | `reset_skill_view_dedup(task)` re-enables counting. Hermes calls this on context compression; the call site is source-only (§6). |
| T05 | Views in different tasks are each counted. |
| T06 | Views with **no task id** are never de-duplicated, so every call counts. |
| T07 | If the skill file changes on disk, the same task's next view is served and counted again. |
| T08 | A failed view (unknown skill) writes no record. |
| T13 | `skill_manage patch` increments `patch_count` and `patch_generation` and sets `last_patched_at`. |

## 4. Verified provenance, eligibility and archival behaviour

| ID | Behaviour verified by execution |
|---|---|
| T10 | Skill folders copied into `skills/` with no usage record are **unmanaged**: absent from `list_agent_created_skill_names()` and `curated_report()`. |
| T11 | A foreground `skill_manage create` succeeds and the skill is **unmanaged**. The label written differs by version (T11o): `None` in 0.21.2, `"learn"` in 0.22.5. |
| T12 | A create inside the background-review write origin records `created_by: "agent"`, which makes it **managed**. |
| T14 | `adopt_skill` sets `created_by: agent` and **keeps** the existing `last_used_at` and `created_at`; the inactivity clock is not reset. |
| T14b | Adopting a skill **with no record** creates one whose `created_at` is the **real time of adoption**, with `use_count` 0. |
| T15 | Hub-installed and bundled skills cannot be adopted. Hub skills cannot be pinned or archived, even with a forged `created_by: agent` record. |
| T16 | A pinned managed skill is skipped. The same record, once unpinned, is archived. |
| T20 | Default thresholds: 0.21.2 is stale after 30 d and archived after 90 d; **0.22.5 is 14 d and 30 d**. Both check every 168 h, require 2 h idle, have consolidation off and are enabled by default. `prune_builtins` is on in 0.21.2 and **off** in 0.22.5. |
| T21 | The stale boundary is exact to the second: an anchor exactly at the cutoff counts as stale, and 1 s newer counts as active. |
| T22 | The archive boundary is exact to the second. **A skill can go directly from active to archived** in one pass. |
| T23 | The inactivity anchor is the **latest of** `last_used_at`, `last_viewed_at` and `last_patched_at`. `created_at` is ignored once any activity exists. |
| T24 | Never-used skills (`use_count` 0) are anchored on `created_at`: younger than the stale cutoff they are left alone, older they are staled, and older than the archive cutoff they are archived. |
| T25 | A stale skill with recent activity is reactivated. |
| T26 | An **unmanaged** skill is never staled or archived, even 1,000 days idle. |
| T27 | An archived skill is moved to `skills/.archive/`, disappears from `skills_list` and **cannot be viewed**. |
| T27o | `archived_at` uses the **real clock**, not the injected `now`. |
| T28 | `restore_skill` moves the skill back and sets it active, but **keeps the old activity clock**, so the next pass **re-archives** it. |
| T29 | A skill referenced by any cron job, even a paused one, is never archived. |
| T30 | Bundled skills are curator candidates only when `prune_builtins` is on. On first sight they are **seeded** with a real-clock `created_at` instead of being transitioned. |
| T31 | `curator.stale_after_days` and `archive_after_days` in `config.yaml` override the defaults (verified at 3 d and 7 d). |
| T31z | **A value of 0** is used as-is in 0.21.2, which makes everything stale immediately. 0.22.5 rejects it and falls back to 14, logging *"curator.stale_after_days must be >= 1 (got 0); using the default of 14"*. |
| T32 | **Wall-clock parity.** A real-clock view followed by injected `now` values produces exactly the transitions that crafted records do. Time injection through `apply_automatic_transitions(now=…)` is therefore valid. |

## 5. Background activity that can change skill usage or the library

| Mechanism | Finding | Evidence |
|---|---|---|
| Automatic curator runs | `curator.enabled: false` → `should_run_now` returns False, `maybe_run_curator` does nothing and no state is written (T40). Paused gives the same result (T41). The first automatic run is deferred one full interval (T42). | Executed |
| LLM consolidation | Off by default. A prune-only pass never touches `run_agent`/`AIAgent`; a sentinel module confirmed no model start (T43). | Executed |
| Consolidation forced on with zero candidates | **0.21.2 still tries to start the model run** (a bug). **0.22.5 skips it** ("skipped (no candidates)") (T44). | Executed |
| Background skill-review agent | `skills.creation_nudge_interval` is read into `_skill_nudge_interval` (default 10); setting it to **0** gives 0 (T45). The trigger itself requires `_skill_nudge_interval > 0` and also honours `skip_background_review` (`agent/turn_finalizer.py:594-623` @0.21.2). | Config read executed; trigger source-verified |
| Background review creating managed skills | Skills written in the review origin become `created_by: agent` (T12). A live reviewer therefore both reads skills (bumping counters) and writes new managed skills. | Executed (origin); live fork not run |
| Context compression | Clears the view de-dup cache, so re-views count again (T04 shows the effect). | Effect executed; call site from module docstring only |
| Skill preload (`-s`), `/skill`, cron-loaded skills | Increment `use_count` only, not `view_count` (Phase 1 source reading: `agent/skill_commands.py:281-294`, `cron/scheduler_prompt.py:158-169`). | Source only |
| System-prompt skill index | Tells the model it "MUST load" partially relevant skills with `skill_view`, which drives views and therefore uses (`agent/prompt_builder.py:1318-1336`, Phase 1 reading). | Source only |

**A note on "disabled".** A setting is reported as disabling a mechanism only where a test observed it (T40, T41, T43, T45 config read). The reviewer trigger (T45) is verified at the config-read level; its effect inside a live turn needs the M4 driver.

## 6. Unverified or not yet executed

1. **Live-agent paths, which need a native agent driver (M4) and a model:**
   - the background-review trigger inside a real turn;
   - the system-prompt "MUST load" instruction's real effect on viewing rates;
   - preload and cron `bump_use`-only paths;
   - the compression call site;
   - whether `gemma4:12b` can use Hermes native tool calling at all.
2. **Linux locking.** The `fcntl` path in `skill_usage.py` was not exercised; M1 ran on Windows (`msvcrt` path).
3. **0.21.2 under Python 3.11–3.13,** its declared range, was not run; 3.14 was used.
4. **Exact lock versions.** PyYAML 6.0.3 for 0.21.2 was not tested; 6.0.1 was.
5. **The partial `vendor/hermes-0.22.5` folder** left by crash 3 is unverified and unused.

## 7. Scientific implications for RQ2

1. **"Use" means "loaded", not "applied".** Every successful `skill_view` increments `use_count` (T02).
   - Hermes's usage signal measures how often a skill is opened, de-duplicated per task (T03–T06), not whether it helped.
   - RQ2's "frequency" variable must be defined as **native load events**, and kept separate from any application or causal-value measure.
2. **The native curator is recency-based, not frequency-based.**
   - Archival depends only on the latest activity timestamp (T21–T23).
   - `use_count` matters only as a zero/non-zero grace rule (T24).
   - The RQ's "low-frequency" wording needs operationalising (DECISIONS D3): a rarely-but-recently loaded skill is safe, and a once-heavily-used skill idle past the cutoff is archived.
3. **Imported skills are invisible to the curator unless adopted** (T10, T11, T26).
   - Adopting a skill without a record **starts its clock at adoption time** (T14b).
   - An RQ2 import procedure must decide, in advance, how initial records and timestamps are set (DECISIONS D5).
4. **A virtual clock is valid but must be built carefully:**
   - injecting `now` into `apply_automatic_transitions` is behaviourally equivalent to real time (T32);
   - but counter bumps, `archived_at` and first-sight seeding all use the **real clock** (T27o, T30).
   - The experiment needs a pre-registered episode-to-virtual-time mapping, and must not interpret `archived_at` or seed times as experiment time (DECISIONS D7, M3).
5. **Archival is all-or-nothing and immediately hides the skill.**
   - Archived skills can't be listed or viewed (T27), so a post-archive evaluation tests the skill's real absence.
   - A skill can jump straight from active to archived (T22).
6. **Restore isn't a fresh start** (T28). Any design that restores skills between conditions must reset or rewrite their records, or they are re-archived on the next pass.
7. **Default thresholds differ by 2–3×** between versions (T20): 30/90 days vs 14/30 days. Version choice changes how much virtual time a study must simulate (DECISIONS D1).
8. **Controls needed during any telemetry-collection phase:**
   - `curator.enabled: false`, with transitions run explicitly;
   - `skills.creation_nudge_interval: 0`;
   - consolidation off;
   - no cron jobs or bundled skills (or `prune_builtins: false`);
   - a recorded policy on context compression, since compression resets view de-dup;
   - the "MUST load" prompt instruction reported as part of the native mechanism.

## 8. Isolation evidence (RQ1 and M0 unchanged)

- **M0 inputs:** 61/61 SHA-256 hashes match `manifests/RQ2_INPUT_MANIFEST.json`, and all files are still read-only.
- **RQ1 archives:** all 4 SHA-256 hashes unchanged.
- **RQ1 git state:** re-recorded with the exact M0 commands. **Byte-identical** to `audits/m0-evidence/after-git.txt` (sha256 `b9f00376…` both). The Python git sub-check in `isolation_check.py` built some commands incorrectly and is superseded by this comparison.
- **Rest of the research folder** (metadata-only, no reads):
  - 4,915 files, the same set as the M0 baseline;
  - 0 added, 0 removed, and 0 modified since M0 (17:50).
- **The real user `~/.hermes`** was not created.

## 9. Prerequisites for M2 (skill corpus integration)

1. **Researcher decisions** (see `protocol/DECISIONS.md`):
   - **D1** Hermes version (recommendation in `M1_VERSION_COMPARISON.md`);
   - **D5** how the 50 RQ1 skills enter curator management (adopt, plus how initial records and timestamps are set);
   - **D6** the description rule (≤ 60 characters for new skills);
   - **D3** operationalising "frequency" as native load events against recency.
2. **The same low-resource rules:** M2 writes only 50 small `SKILL.md` folders plus sidecars, in paced batches, with a check-in.
3. **Source inputs:** read-only from M0 `inputs/` (pool hash `7fb4b72d…`); originals are never modified.
4. **No model or GPU is needed for M2.**
