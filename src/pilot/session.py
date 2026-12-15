"""One GENUINE Hermes 0.22.5 AIAgent session for the pilot (fresh agent per call), real or mock endpoint.

Differs from src/m4b/hermes_session.py (unchanged, fake-model only) in exactly two ways:
  1. the model client comes from an injected factory (real `openai` SDK via Hermes's own lazy proxy, or the offline mock)
     and is wrapped by the CallRecorder at BOTH client seams (main + auxiliary);
  2. AIAgent receives the endpoint's real provider settings (http base_url, max_tokens, request_overrides).
Everything else is M4B: skills tool modules imported explicitly (zip-import accommodation; harmless on a normal install),
virtual clock bound to tools.skill_usage, background review recorded and never spawned, models.dev fetch stubbed (A8d).
"""
from __future__ import annotations

import time, traceback

import agent.process_bootstrap as pb
import agent.auxiliary_client as aux
import agent.models_dev as md
import tools.skills_tool            # noqa: F401  (zip-import accommodation, M4A §2)
import tools.skill_manager_tool     # noqa: F401
from workload.virtual_clock import bind_native_clock

TOOLSETS = ["skills", "alfworld_experiment"]
_ORIGINAL = {"main": pb.OpenAI, "auxiliary": aux.OpenAI}     # Hermes's lazy SDK proxies (real client at university)


class GuardNotActive(RuntimeError):
    """M5R: the rq2-library-guard plugin was not loaded by Hermes; no conversation may start (fail closed)."""


def run(*, endpoint, recorder, user_message, task_id, clock, skill_usage, cwd, max_iterations,
        main_factory=None, aux_factory=None, toolsets=None, require_guard: bool = True) -> dict:
    from run_agent import AIAgent
    from pilot import library_guard_plugin as LGP
    saved = [(pb, "OpenAI", pb.OpenAI), (aux, "OpenAI", aux.OpenAI), (md, "fetch_models_dev", md.fetch_models_dev)]
    pb.OpenAI = recorder.wrap_factory(main_factory or _ORIGINAL["main"], "main", expected_base=endpoint.base_url)
    aux.OpenAI = recorder.wrap_factory(aux_factory or _ORIGINAL["auxiliary"], "auxiliary", expected_base=endpoint.base_url)
    md.fetch_models_dev = lambda *a, **k: {}
    recorder.begin_session()
    spawn_calls, t0, result, err, info = [], time.time(), None, None, {}
    try:
        with bind_native_clock(clock, skill_usage):
            agent = AIAgent(**endpoint.agent_kwargs(cwd=cwd, max_iterations=max_iterations,
                                                    toolsets=toolsets or TOOLSETS))
            if hasattr(agent, "_spawn_background_review"):
                agent._spawn_background_review = lambda *a, **k: spawn_calls.append(sorted(k))
            info = {"api_mode": getattr(agent, "api_mode", None), "provider": getattr(agent, "provider", None),
                    "valid_tool_names": sorted(getattr(agent, "valid_tool_names", []) or []),
                    "skill_nudge_interval": getattr(agent, "_skill_nudge_interval", None),
                    "disable_streaming": getattr(agent, "_disable_streaming", None),
                    "ollama_num_ctx": getattr(agent, "_ollama_num_ctx", None),
                    "compressor_context_length": getattr(getattr(agent, "context_compressor", None), "context_length", None),
                    "api_max_retries": getattr(agent, "_api_max_retries", None),
                    "auto_recovery_cycles": getattr(agent, "_auto_recovery_cycles", None),
                    "library_guard_registered": LGP.STATE["registered"]}
            if require_guard and not LGP.STATE["registered"]:
                raise GuardNotActive("rq2-library-guard plugin not loaded by Hermes; refusing to start the conversation")
            try:
                result = agent.run_conversation(user_message, task_id=task_id)
            except Exception as e:  # noqa: BLE001 - an agent-runtime error is an infrastructure outcome, recorded
                err = {"type": type(e).__name__, "message": str(e)[:500], "traceback_tail": traceback.format_exc().splitlines()[-6:]}
    except GuardNotActive:
        raise
    except Exception as e:  # noqa: BLE001 - construction failure (e.g. context floor) is recorded, not hidden
        err = {"type": type(e).__name__, "message": str(e)[:500], "phase": "agent_init",
               "traceback_tail": traceback.format_exc().splitlines()[-6:]}
    finally:
        for obj, name, old in saved:
            setattr(obj, name, old)
    return {**info, "background_review_spawn_calls": spawn_calls, "session_error": err,
            "final_response": (result or {}).get("final_response"), "messages": (result or {}).get("messages", []),
            "result_keys": sorted(result) if isinstance(result, dict) else None,
            "model_calls": recorder.session_calls(), "wall_seconds": round(time.time() - t0, 2)}


def tool_results(transcript) -> list:
    names, out = {}, []
    for m in transcript["messages"]:
        if not isinstance(m, dict):
            continue
        if m.get("role") == "assistant":
            for tc in m.get("tool_calls") or []:
                if isinstance(tc, dict):
                    names[tc.get("id")] = (tc.get("function") or {}).get("name"), (tc.get("function") or {}).get("arguments")
        if m.get("role") == "tool":
            n, a = names.get(m.get("tool_call_id"), (None, None))
            out.append({"tool": n, "arguments": a, "content": m.get("content")})
    return out
