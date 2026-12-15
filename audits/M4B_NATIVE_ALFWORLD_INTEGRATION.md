# M4B — Native ALFWorld episode integration (engineering)

- **Date:** 2026-11-14.
- **Scope:** M4B only. Hermes's genuine agent runtime is connected to RQ1's ALFWorld tool infrastructure, with a minimal reproducible episode driver. It was CPU-only, with a scripted fake model: no LLM inference, no GPU, no confirmatory experiment.
- **Hermes:** 0.22.5 at `bf0203a7`, provisional.

**Verdict: PASS, for simulated-environment validation.**
- All 9 completion criteria are met **against RQ1's deterministic `FakeALFWorldAdapter`**: 16/16 checks in two runs, forward and reverse condition order.
- **Real ALFWorld was NOT tested.** ALFWorld and TextWorld aren't installed in any local Python and there's no game data. M4B forbade large installs, so no real-task smoke test was possible. That is reported separately and not claimed.

## 1. Integration path (Stages 1–2)

**Chain:**
1. **Native Hermes `AIAgent`**, the same entrypoint and seams as M4A;
2. **native `skills_list` / `skill_view`**;
3. **Hermes plugin manager**, which loads the user plugin `<HERMES_HOME>/plugins/rq2-alfworld` (`plugins.enabled`);
4. **`alfworld_step` / `alfworld_status`**, registered by `ctx.register_tool` with **RQ1's exact schemas** (`rq1.hermes.plugin_runtime.TOOL_SCHEMAS`);
5. **RQ1 `EpisodeManager` + `FakeALFWorldAdapter`**, imported **read-only**;
6. observations go back as Hermes tool results;
7. the driver reads the **verified outcome** from the environment.

**What's reused unchanged from RQ1:**
- the `EpisodeManager` (episode ownership, action budget, terminal detection, raw logs);
- the `FakeALFWorldAdapter`;
- the request, correlation and response models;
- the tool schemas.

**What's not reused:**
- RQ1's localhost HTTP hop (`LocalBridgeClient` → `rq1.bridge.app`). The handlers call the same `EpisodeManager` methods in-process, which also keeps the network guard simple: 0 attempts.
- RQ1's `register_plugin` itself. It requires `HERMES_ENABLE_PROJECT_PLUGINS` and an HTTP bridge, so the RQ2 plugin registers the same schemas against the in-process bridge instead.

**No writes to RQ1:** imports run with `sys.dont_write_bytecode`. There are **0** `.pyc` files for Python 3.14 in the RQ1 repo, and the metadata check shows 0 files modified.

**Model-facing tools:** `alfworld_step`, `alfworld_status`, `skills_list`, `skill_view`, `skill_manage` (T01). `start`, `abort` and `reset` stay with the driver, so the initial state is controlled.

**Runtime adaptations, all documented:**
- **Deterministic environment episode IDs.** `rq1.bridge.episode_manager.uuid4` is rebound at runtime during `start` to `uuid5(fixed namespace, hermes_task_id)`. The RQ1 file is unchanged.
- **Episode binding.** Tool calls may address only the active episode of the current task. Anything else returns `error_type: episode_binding` and never reaches the environment (T07).

## 2. Episode driver (Stage 3; `src/m4b/episode_driver.py`)

For each episode, the driver:
1. restores the frozen condition (fixed home path);
2. creates a fresh virtual clock at the spec's virtual time;
3. starts the environment itself;
4. creates a **fresh `AIAgent`** with task id `rq2-m4b::<episode_id>::<condition>`, unique for every episode and condition;
5. runs the scripted model;
6. reads the outcome from `EpisodeManager.status` after the conversation;
7. aborts if the episode isn't terminal;
8. writes atomic logs;
9. marks the checkpoint complete.

**Termination reasons:** `env_success`, `action_limit`, `env_failure`, `agent_ended_incomplete`. **The model's final text is never used as the outcome.** In T05 the model said "I think I am done." and the episode was recorded as a failure.

**Configuration:**
- `curator.enabled: false`, `consolidate: false`, `creation_nudge_interval: 0`, `skip_background_review`, `skip_memory`, `skip_context_files`, `tool_search` off;
- no bundled skills;
- the skill library is initialised explicitly by native re-adoption at the epoch;
- budgets: environment action limit per spec, and `max_iterations` 12.

## 3. Test results (Stage 6; `tests/m4b/test_m4b_episodes.py`)

**Runs:**
- `results/m4b/suite-forward-2` (order full → masked → archived): **16/16 PASS**, 30 s.
- `results/m4b/suite-reverse` (archived → masked → full): **16/16 PASS**, 30 s.
- Superseded: `suite-forward` (15/16), whose T01 expectation had an unsorted tool list (a test bug; the observed registration was correct); and `smoke-run-1`, a single-episode smoke test.

| ID | Check | Result |
|---|---|---|
| T01 | Hermes's plugin manager loaded the RQ2 plugin (`alfworld_status`, `alfworld_step`, plus 3 hooks); the model is offered ALFWorld and skill tools together | PASS |
| T02 | Model-issued `alfworld_step` reaches RQ1's `EpisodeManager`; every observation appears in the Hermes conversation | PASS |
| T03 | Scripted success: `done`, `success`, `env_success`, 3 actions | PASS |
| T04 | Invalid action returns `action_valid: false` to the model; the episode continues to success | PASS |
| T05 | Scripted failure: the action budget gives `action_limit`, success false | PASS |
| T06 | Agent stops early: the driver aborts and records `agent_ended_incomplete` | PASS |
| T07 | Call to a foreign episode is refused (`episode_binding`); the environment is untouched | PASS |
| T08 | Unique Hermes task ids and environment episode ids for all episodes | PASS |
| T09 | Every episode starts a fresh conversation (system + user) and never contains another episode's ids | PASS |
| T10 | **Conditions.** `full`: the selected skill is listed (50), indexed and viewable. `masked` and `archived`: it's neither listed (49), indexed nor viewable. The retained skill is viewable in all three. | PASS |
| T11 | Each condition starts from its frozen `.usage.json` bytes; only the skills actually viewed change, so **no counter leakage** | PASS |
| T12 | The model-visible `skill_dir` path is identical across conditions (fixed home) | PASS |
| T13 | Every event and every skill-telemetry stamp carries the episode's virtual time | PASS |
| T14 | Background review never spawned; nudge interval 0; the curator never ran; no new skills | PASS |
| T15 | **Checkpoint recovery.** An injected crash before the result write leaves **no result record**; the checkpoint says `started` and `resume_plan` reports it **INCOMPLETE**. A resumed run completes it with a verified success. | PASS |
| T16 | 0 outbound network attempts | PASS |

**Determinism and order independence:** all **36 hashed artifacts are byte-identical** between the forward and reverse runs, in separate processes. That's the result, transcript, event log and readable transcript for each of the 9 episodes. `checks.jsonl` and all checkpoint result hashes are identical too.

## 4. Logs and checkpoints (Stage 5)

**Per episode, in `results/m4b/<run>/`:**
- `<id>.result.json`: identities (Hermes commit, RQ1 worktree ref and file hashes, RQ2 file hashes, model, backend), condition and fingerprint, environment task and episode ids, virtual time, verified outcome, skills listed and viewed, skill activity changes, environment actions, observations and errors, and usage, transcript and event hashes;
- `<id>.transcript.json` and a human-readable `<id>.transcript.md`;
- `<id>.events.jsonl` (virtual timestamps);
- `<id>.nonhashed-realtime.json` (wall seconds and Hermes's history-message real timestamps, kept out of all hashes);
- `checkpoint.json`.

All writes are atomic (temp file, `fsync`, `os.replace`). An episode is `started` before the agent runs and `complete` only after its verified result is written. **A crash can never produce a success record** (T15). RQ1's raw environment logs go to `<run>/env-logs` (real-clock bookkeeping, not hashed).

## 5. Resource use and stability

- **Execution:** one process at a time, Idle priority, affinity `0x3`.
- **Per run:** the fixed home is recreated (50 skills copied in paced batches, plus a 2-file plugin); 9 genuine sessions; about 30 s.
- **Total:** 4 processes in M4B (smoke, 3 suites).
- No installs, no extraction, no instability.

## 6. Preservation

- M0 inputs: 61/61 unchanged and read-only.
- RQ1 archives: 4/4 unchanged.
- RQ1 git: byte-identical (`audits/m4b-evidence-git-after.txt`).
- Outside the workspace, **including the whole RQ1 repository**: 4,915 files, 0 added, removed or modified, 0 new `.pyc` files (`audits/m4b-evidence-isolation.json`).
- **All 80 hashes recorded in the M1–M4A locks and summaries match.**
- 0 M0–M4A evidence files modified during M4B.
- No real `~/.hermes`.

## 7. Remaining integration risks

1. **Real ALFWorld untested.** The real adapter (`alfworld_v042`) needs ALFWorld, TextWorld and game data, plus an action-validation and admissible-actions path the fake adapter only approximates.
2. **Real model tool calling unverified.** A real model must emit Hermes-compatible `alfworld_step` / `skill_view` calls. Free text, malformed arguments and multi-call turns are untested.
3. **The in-process bridge skips RQ1's HTTP layer.** Behaviour specific to that layer (timeouts, correlation headers) isn't exercised.
4. **Zip-import accommodations** (from M4A) still apply locally. A normal Hermes install on the university machine would use native discovery.
5. **The skill index text is part of the system prompt.** Masked and archived conditions change the prompt, which is exactly the intended manipulation, but prompt-length effects should be considered in the analysis design.
6. **Process-wide state:** the dedup cache and plugin manager. Unique task ids and per-episode restores handle it; a long scheduler should consider fresh processes per block.

## 8. Required before the real-model GPU pilot

1. **Researcher decisions:**
   - D1: confirm the university Hermes install is commit `bf0203a7`, and re-run the M1/M3/M4A/M4B suites there;
   - D3, D7, D8, D10: recency framing, virtual-time mapping and cadence, task stream, and splits;
   - model choice.
2. **Real ALFWorld on the university machine:** install there (not on this laptop), run one real-task smoke test through this exact driver (`rq1.bridge.adapters.alfworld_v042`), and verify admissible actions, terminal detection and the action budget.
3. **A real-model adapter at the same client seam,** with tool-call format validation, malformed-call handling and timeouts. A short scripted-vs-real parity check on one fixture episode.
4. **Scheduler design:** cadence of curator passes under the virtual clock, fresh process per block, and checkpointed resumption, building on `src/m4b/episode_driver.py` without changing its result contract.
5. **The same low-load execution rules** on any laptop runs.
