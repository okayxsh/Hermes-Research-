# M4A — Minimal native Hermes agent integration proof

- **Date:** 2026-11-14.
- **Scope:** M4A only. This is a CPU-only proof that Hermes's **real agent runtime** discovers, views and uses the native skill tools under controlled telemetry and isolation. It used a deterministic scripted fake model. There was no Gemma, Ollama, ALFWorld, GPU or real task.
- **Hermes:** 0.22.5 at `bf0203a794a07aac3ff764972ab9087baa4e4f4e`, the provisional target.

**Verdict: PASS.**
- 9/9 checks passed in each of two independent runs (`results/m4a/native-run-1`, `native-run-2`).
- Results are deterministic across those runs: 14/14 transcripts and usage snapshots identical after documented normalisation (§6).
- 0 network attempts.
- RQ1 and M0–M3 are unchanged (§8).

**Machine-readable results:** `results/m4a/m4a-summary.json`. Per-check rows are in `results/m4a/native-run-*/results.jsonl`, identical in both runs (sha256 `df51ce68…`).

## 1. The real entrypoint (Step 1)

| Element | Real Hermes component (0.22.5) |
|---|---|
| Agent construction | `run_agent.AIAgent(...)` (`run_agent.py:236-283`), a forwarder to `agent.agent_init.init_agent` |
| Conversation | `AIAgent.run_conversation(user_message, task_id=…)`, which runs `agent/conversation_loop.py` and the `agent/turn_*` phases |
| Tool schemas offered to the model | `model_tools.get_tool_definitions`, filtered by `enabled_toolsets=["skills"]`, giving `skills_list`, `skill_view` and `skill_manage` |
| Tool registration | Module-level `registry.register(...)` in `tools/skills_tool.py` (`skills_list`, `skill_view` → `_skill_view_with_bump`) and `tools/skill_manager_tool.py` (`skill_manage`) |
| Tool dispatch | `agent/tool_executor.py` (imports `tools.tool_search` on every dispatch) → `tools.registry` → handler |
| Model client | `agent._create_openai_client` → `agent.process_bootstrap.OpenAI`, a lazy SDK proxy that the source comments say is "resolved at call time so tests can patch it" (`agent_runtime_helpers.py:2087`) |
| Dedup identity | `task_id` passed into `run_conversation` reaches `_skill_view_with_bump(task_id=…)`. The dedup cache (`tools/skills_tool_dedup.py`) is **process-wide**, keyed by task id. |
| Session reset | A fresh `AIAgent` instance per session. The system prompt, including the skill index, is rebuilt per agent. |
| Fake model accepted? | **Yes**, at Hermes's own test seam, exactly as Hermes's test suite does (`tests/agent/test_acp_provider_rails.py:54`). An `acp://` base URL selects the non-streaming chat-completions path (`api_mode = chat_completions`, recorded). |

No custom agent loop was written. Hermes's own loop issued every tool call.

## 2. What was replaced, and why (complete list)

| Replaced | With | Reason |
|---|---|---|
| `agent.process_bootstrap.OpenAI` | `src/agentproof/fake_model.py` scripted client (sha256 `d9e3c598…`) | Hermes's documented test seam for the model client. The fake returns a fixed script and records every request. It has no network access and contains no Hermes logic. |
| `agent.models_dev.fetch_models_dev` | returns `{}` | Hermes's test seam; prevents a model-metadata network fetch |
| `tools.skill_usage._now_iso` | M3 `bind_native_clock` | virtual time (§5) |
| `AIAgent._spawn_background_review` (per instance) | a no-op call recorder | Instrumentation only. Hermes **never** called it (0 calls). |
| Tool discovery **directory scan** | explicit `import tools.skills_tool, tools.skill_manager_tool` | **Zip-import accommodation.** `tools/registry.py:135-140` globs `tools/*.py` on disk. Hermes is imported from the commit zip here to avoid a bulk extraction on this laptop, so the glob sees no files. Importing the two skills-toolset modules runs their **own** `registry.register` calls, unchanged. Only the folder scan is bypassed. |
| `socket.connect` / `create_connection` | blocking guard and recorder | proves no external calls: **0 attempts** |

**Hermes config** in the isolated home: `curator.enabled: false`, `curator.consolidate: false`, `skills.creation_nudge_interval: 0`, `agent.environment_probe: false`, `tools.tool_search.enabled: "off"`.

**Agent arguments:** `enabled_toolsets=["skills"]`, `skip_context_files`, `skip_memory`, `skip_background_review`, `max_iterations=6`, `cwd=<run>/cwd`.

**One dependency added:** `snowballstemmer==3.1.1`, approved by the researcher.
- It is pinned in 0.22.5's core dependencies.
- It is imported unconditionally on **every** native tool dispatch (`agent/tool_executor.py:365, 414` → `tools/tool_search_catalog.py:14`). Turning `tool_search` off does not avoid it (smoke run 3).
- Install: 46 files into `.deps/py314-h0225`; RECORD sha256 `ddb457ad…`.

**Path to a working smoke test** (all runs kept):

| Run | Outcome |
|---|---|
| smoke-run-1 | no tools registered (the zip scan) |
| smoke-run-2 | `No module named 'snowballstemmer'` |
| smoke-run-3 | the same, with tool_search off |
| smoke-run-4 | full success |

## 3. Integration fixtures (`tests/m4a/test_native_agent.py`, sha256 `91f09bc4…`)

**Setup:**
- a disposable copy of the M2 library (50 skills, copied in paced batches);
- records removed and **natively re-adopted under the bound virtual clock** (M3 L2 procedure): 50 clean records with `created_at` = epoch.

Each fixture runs **fresh** `AIAgent` sessions, and the virtual clock only moves forward.

| ID | Check | Result |
|---|---|---|
| F01 | Model calls `skills_list` and gets the 50 RQ1 skills. Model calls `skill_view(rq1-007525793be23a9c)` and the **original body arrives in the tool result inside the conversation**. Target counters go 0 → 1 view / 1 use, with `last_viewed_at` = 2026-01-02T00:00:00Z (virtual). **Only the target record changed.** | PASS |
| F01b | **Index visibility vs body loading.** The system prompt contains the skill **index** (the target's name) but **not** its body; the body reaches the model only through `skill_view`. Index visibility caused no telemetry. | PASS |
| F02 | Two model-issued views in one task: the first counts (→ 2/2); the second returns the native dedup stub (`dedup: true`) and doesn't count | PASS |
| F03 | A new task id in a fresh session counts again (→ 3/3). **Reusing an earlier task id in a fresh session is still deduped**, because the cache is process-wide. | PASS (design finding for M4B) |
| F04 | After native `archive_skill`, a **fresh** session doesn't list it (49 listed), doesn't index it in the system prompt even though the earlier session's prompt did, so there's **no stale index**, and can't view it. Its record is not bumped. | PASS |
| F05 | Across all 5 sessions: `_skill_nudge_interval` = 0 every time, 0 background-review spawns, no curator state written, no new skills or records | PASS |
| F06 | Every timestamp in all 50 records is a virtual session time: `created_at` = epoch (50/50), the target's last view = epoch + 3 d, and `archived_at` = epoch + 4 d. **No real-clock values.** | PASS |
| F07 | Every fresh session's first request holds only `system` and `user` messages; no session saw another's tool calls; 0 network attempts | PASS |
| F99 | The clean M2 library (`results/m2/run-A-1`) is unchanged | PASS |

**Evidence per fixture:**
- `transcript-<F>.json`: every model request (messages and tools offered), every tool call and result, the final response, `api_mode`, valid tool names, nudge interval and spawn calls;
- `usage-<F>-before/after.json`: before and after skill-usage snapshots;
- `checkpoint.json`: written after each fixture.

## 4. Additional time paths in the real runtime (Step 4)

- **No bypass of the M3 binding.** A source search found no module importing `skill_usage._now_iso` by name. The modules that import `bump_use` (`agent/skill_commands.py`, `cron/scheduler_prompt.py`) call the function, which reads the bound attribute. The other `_now_iso`/`_utc_now_iso` helpers in `gateway/*`, `agent/trace_upload.py`, `agent/shell_hooks.py` and `hermes_cli/update_receipt.py` are unrelated bookkeeping.
- **New real-clock path, bookkeeping only.** Hermes stamps its **own conversation-history messages** with real `time.time()` (`messages[].timestamp`).
  - These stamps are **not sent to the model**: model-facing messages carry only `content`, `role`, `tool_call_id` and `tool_calls`.
  - They are not skill telemetry and don't affect curation.
- **Model-facing path dependence.** The `skill_view` result includes the skill's **absolute `skill_dir` path**, which contains the `HERMES_HOME` location. Identical experiment arms must use an identical home path, or the model sees different text.

## 5. Virtual-clock compatibility

M3's `bind_native_clock` held across complete agent sessions:
- all skill telemetry was stamped in virtual time (F01, F06);
- `archived_at` was stamped in virtual time (F06);
- re-adoption stamped `created_at` = epoch for all 50 records.

**No real-clock value reached any skill record.**

## 6. Determinism

Two independent runs, each with a fresh home, were compared. **14/14 files identical** (`results/m4a/determinism-compare.json`).

| Run | Checks | Network attempts | Time |
|---|---|---|---|
| native-run-1 | 9/9 PASS | 0 | 26.8 s |
| native-run-2 | 9/9 PASS | 0 | 26.3 s |

Normalisation, all documented:
- the absolute run-folder path becomes `<RUN>`, in plain, forward-slash, JSON-escaped and doubly-escaped forms;
- the wall-clock `seconds` field is dropped;
- Hermes's conversation-history `messages[].timestamp` is dropped (§4).

Every model request, tool result, counter and virtual timestamp is otherwise identical.

## 7. Resource use and stability

- **Execution:** one process at a time, Idle priority, affinity `0x3` (2 of 16 logical CPUs).
- **Writes:** paced, about 101 small files per run; the largest burst was the library copy.
- **Run times:** smoke runs 12–14 s; full fixture runs about 27 s each; probes 5–7 s.
- **Install:** one approved package (46 files, 6 s).
- No instability.

## 8. Preservation

- M0 inputs: 61/61 unchanged and read-only.
- RQ1 archives: 4/4 unchanged.
- RQ1 git state: byte-identical to the M0 record (`audits/m4a-evidence-git-after.txt`).
- Outside the workspace: 4,915 files, 0 added, removed or modified (`audits/m4a-evidence-isolation.json`).
- **All 71 hashes recorded in the M1, M2 and M3 locks match.** That covers M1 helpers and tests, the M2 importer and all 50 skill packages, and the M3 modules, tests and coverage file.
- No real `~/.hermes`.

**Incident, corrected.** During M4A I edited two M1 helper scripts, `scripts/m1/probe_imports.py` (target-list and no-stub options) and `scripts/m1/zip_grep.py` (UTF-8 output). Both were **restored byte-exactly**, and their hashes match the M1 lock. The modified versions used in M4A are kept as `scripts/m4a/probe_imports_m4a.py` and `scripts/m4a/zip_grep_utf8.py`.

## 9. Remaining integration blockers and risks

1. **Real model tool calling is unverified.** Whether `gemma4:12b` (or the chosen model) produces Hermes-compatible tool calls through a real provider is untested. That needs a small GPU pilot.
2. **Zip discovery accommodation.** In a normal installed environment (the university machine) the discovery scan works as designed. With the experiment limited to the skills toolset the accommodation is equivalent, but M4B must state which toolsets are enabled. The ALFWorld plugin tools register through a separate path.
3. **The dedup cache is process-wide** (F03). The M4B driver must give every episode a unique task id, or run each episode in a fresh process.
4. **Path-dependent model-facing content** (§4). M4B needs a fixed `HERMES_HOME` path across arms.
5. **Live-turn mechanisms not yet exercised:** context compression (which resets dedup) and long multi-turn tasks. The background reviewer's trigger was never reachable, because the nudge interval is 0 and `skip_background_review` is set.
6. **Environment caveats:** native Windows, Python 3.14.4, Linux locking unverified.

## 10. What M4B needs to implement

1. **An ALFWorld tool surface inside the same genuine session.** Either reuse RQ1's `alfworld-experiment` plugin (`register_plugin`, real registry dispatch) or an equivalent toolset, enabled together with `skills`.
2. **An episode driver** that, per episode:
   - creates a fresh `AIAgent` with a **unique task id**;
   - holds `bind_native_clock`, advancing virtual time per the approved mapping (D7);
   - logs transcripts, tool calls and usage snapshots;
   - leaves `curator.enabled: false` and calls `apply_automatic_transitions(now=…)` explicitly on the approved cadence.
3. **The same config:** `creation_nudge_interval: 0`, consolidation off, `skip_background_review`, `skip_memory`, `skip_context_files`, `tool_search` off, a fixed `HERMES_HOME` path, and no bundled skills.
4. **A real-model adapter** (Ollama or OpenAI-compatible) at the same client seam, validated first with the scripted fake for parity with M4A, then a small GPU feasibility pilot (M6) under the low-load rules.
5. **Researcher decisions still open:**
   - D1: confirm the university install's commit;
   - D3: the recency framing;
   - D7: the virtual-time mapping and cadence;
   - D8: the task stream;
   - D10: task splits.
