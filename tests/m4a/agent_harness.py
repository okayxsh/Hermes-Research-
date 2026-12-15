"""M4A harness: run ONE genuine Hermes AIAgent session against the scripted fake model, under the virtual clock.

Real components: run_agent.AIAgent (agent.agent_init.init_agent), AIAgent.run_conversation (agent/conversation_loop.py
+ agent/turn_*), model_tools tool discovery/dispatch, tools.skills_tool handlers, prompt builder skill index.
Replaced: ONLY agent.process_bootstrap.OpenAI (-> ScriptedClient) and agent.models_dev.fetch_models_dev (-> {}),
both documented Hermes test seams. Nothing else in Hermes is patched.
"""
import json, os, time
from pathlib import Path

import agent.process_bootstrap as pb
from agentproof.fake_model import ScriptedClient, factory
from workload.virtual_clock import bind_native_clock

# ZIP-IMPORT ACCOMMODATION (documented in audits/M4A_NATIVE_AGENT_PROOF.md): tools.registry.discover_builtin_tools
# finds tool modules by globbing Path(__file__).parent (tools/*.py). Hermes is imported from the commit zip here (no
# extraction, to protect this laptop), so that glob sees no files. We import the skills-toolset modules ourselves;
# their OWN module-level registry.register(...) calls then register skills_list / skill_view / skill_manage exactly
# as discovery would. Only the directory scan is bypassed; registration, toolset resolution and dispatch are native.
import tools.skills_tool          # noqa: E402,F401  (registers skills_list, skill_view)
import tools.skill_manager_tool   # noqa: E402,F401  (registers skill_manage)
from tools.registry import registry as _registry  # noqa: E402


def registered_skill_tools():
    names = []
    for n in ("skills_list", "skill_view", "skill_manage"):
        try:
            if _registry.get_entry(n) is not None:
                names.append(n)
        except Exception:
            if n in getattr(_registry, "_tools", {}):
                names.append(n)
    return names

CWD = os.environ["RQ2_M4A_CWD"]


class _Restore:
    def __init__(self):
        self.items = []

    def set(self, obj, name, value):
        self.items.append((obj, name, getattr(obj, name)))
        setattr(obj, name, value)

    def undo(self):
        for obj, name, old in reversed(self.items):
            setattr(obj, name, old)


def run_session(*, script, user_message, task_id, clock, skill_usage, session_label, out_dir: Path,
                max_iterations=6):
    """Create a FRESH AIAgent, run one conversation under the bound virtual clock, return a transcript dict."""
    from run_agent import AIAgent
    import agent.models_dev as md
    client = ScriptedClient(script)
    r = _Restore()
    r.set(pb, "OpenAI", factory(client))
    r.set(md, "fetch_models_dev", lambda *a, **k: {})
    spawn_calls = []
    t0 = time.time()
    try:
        with bind_native_clock(clock, skill_usage):
            agent = AIAgent(model="rq2-scripted-fake", api_key="rq2-fake-key", base_url="acp://rq2-scripted-fake",
                            platform="cli", max_iterations=max_iterations, quiet_mode=True,
                            enabled_toolsets=["skills"], skip_context_files=True, skip_memory=True,
                            skip_background_review=True, cwd=CWD)
            orig_spawn = getattr(agent, "_spawn_background_review", None)
            if orig_spawn is not None:
                agent._spawn_background_review = lambda *a, **k: spawn_calls.append({"args": len(a), "kwargs": sorted(k)})
            result = agent.run_conversation(user_message, task_id=task_id)
            nudge = getattr(agent, "_skill_nudge_interval", None)
            api_mode = getattr(agent, "api_mode", None)
            valid_tools = sorted(getattr(agent, "valid_tool_names", []) or [])
    finally:
        r.undo()
    msgs = result.get("messages", []) if isinstance(result, dict) else []
    transcript = {
        "session": session_label, "task_id": task_id, "virtual_time": clock.now_iso(),
        "api_mode": api_mode, "valid_tool_names": valid_tools, "skill_nudge_interval": nudge,
        "background_review_spawn_calls": spawn_calls, "final_response": (result or {}).get("final_response"),
        "model_requests": client.requests, "messages": msgs, "seconds": round(time.time() - t0, 2),
    }
    with open(out_dir / f"transcript-{session_label}.json", "w", encoding="utf-8") as f:
        json.dump(transcript, f, indent=1, ensure_ascii=False, default=str)
    return transcript


def tool_results(transcript):
    """[(tool_name, content)] of role=tool messages, in order (name resolved from the preceding assistant call)."""
    names = {}
    out = []
    for m in transcript["messages"]:
        if m.get("role") == "assistant":
            for tc in m.get("tool_calls") or []:
                fn = tc.get("function", {}) if isinstance(tc, dict) else {}
                names[tc.get("id") if isinstance(tc, dict) else None] = fn.get("name")
        if m.get("role") == "tool":
            out.append((names.get(m.get("tool_call_id")), m.get("content")))
    return out


def system_prompt(transcript):
    for req in transcript["model_requests"]:
        for m in req.get("messages") or []:
            if m.get("role") == "system":
                return m.get("content") or ""
    return ""
