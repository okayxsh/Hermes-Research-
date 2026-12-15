"""One GENUINE Hermes AIAgent session (fresh agent) with skills + RQ1 ALFWorld toolsets, scripted fake model.

Same seams as M4A (audits/M4A_NATIVE_AGENT_PROOF.md): agent.process_bootstrap.OpenAI -> ScriptedClient,
agent.models_dev.fetch_models_dev -> {}, tools.skill_usage._now_iso bound to the virtual clock. Skills-toolset modules are
imported explicitly (zip-import accommodation); the ALFWorld tools come from Hermes's OWN plugin manager loading the
RQ2 user plugin from <HERMES_HOME>/plugins/rq2-alfworld (enabled in config).
"""
from __future__ import annotations

import time

import agent.process_bootstrap as pb
import tools.skills_tool            # noqa: F401  (zip-import accommodation, see M4A §2)
import tools.skill_manager_tool     # noqa: F401
from agentproof.fake_model import ScriptedClient, factory
from workload.virtual_clock import bind_native_clock

TOOLSETS = ["skills", "alfworld_experiment"]


def run(*, script, user_message, task_id, clock, skill_usage, cwd, max_iterations):
    from run_agent import AIAgent
    import agent.models_dev as md
    client = ScriptedClient(script)
    saved = [(pb, "OpenAI", pb.OpenAI), (md, "fetch_models_dev", md.fetch_models_dev)]
    pb.OpenAI = factory(client)
    md.fetch_models_dev = lambda *a, **k: {}
    spawn_calls, t0 = [], time.time()
    try:
        with bind_native_clock(clock, skill_usage):
            agent = AIAgent(model="rq2-scripted-fake", api_key="rq2-fake-key", base_url="acp://rq2-scripted-fake",
                            platform="cli", max_iterations=max_iterations, quiet_mode=True, enabled_toolsets=TOOLSETS,
                            skip_context_files=True, skip_memory=True, skip_background_review=True, cwd=cwd)
            if hasattr(agent, "_spawn_background_review"):
                agent._spawn_background_review = lambda *a, **k: spawn_calls.append(sorted(k))
            result = agent.run_conversation(user_message, task_id=task_id)
            info = {"api_mode": getattr(agent, "api_mode", None),
                    "valid_tool_names": sorted(getattr(agent, "valid_tool_names", []) or []),
                    "skill_nudge_interval": getattr(agent, "_skill_nudge_interval", None)}
    finally:
        for obj, name, old in saved:
            setattr(obj, name, old)
    return {**info, "background_review_spawn_calls": spawn_calls,
            "final_response": (result or {}).get("final_response"), "messages": (result or {}).get("messages", []),
            "model_requests": client.requests, "wall_seconds": round(time.time() - t0, 2)}


def tool_results(transcript):
    names, out = {}, []
    for m in transcript["messages"]:
        if m.get("role") == "assistant":
            for tc in m.get("tool_calls") or []:
                if isinstance(tc, dict):
                    names[tc.get("id")] = (tc.get("function") or {}).get("name"), (tc.get("function") or {}).get("arguments")
        if m.get("role") == "tool":
            n, a = names.get(m.get("tool_call_id"), (None, None))
            out.append({"tool": n, "arguments": a, "content": m.get("content")})
    return out
