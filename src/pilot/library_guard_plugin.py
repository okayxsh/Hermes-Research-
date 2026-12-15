"""RQ2 Hermes user plugin `rq2-library-guard`: vetoes skill_manage through Hermes's NATIVE pre_tool_call contract
(hermes_cli/plugins.py: a hook returning {"action": "block", "message": ...} makes the message the tool result and the
tool never runs). The tool schema the model sees is unchanged (skill_manage is still offered); only execution is
refused, so the agent-facing interface stays native.

Observed in M5R with genuine Hermes 0.22.5 (results/m5r/mutation-check-4): a callback EXCEPTION is turned into an error
tool result and the tool is NOT executed. Remaining fail-open paths (why library_guard.post_check/rebuild exist): a
plugin that is never loaded (e.g. an unparsable plugin.yaml is skipped with only a log warning; seen in M5R) and an
exception in Hermes's outer hook dispatcher ("failures never block"). The session runner refuses to start a
conversation unless STATE["registered"]; the post-episode integrity check catches anything that still gets through.
Every skill_manage request (blocked or not) is recorded as an attempt with its action and target.

`STATE["test_raise"]` / `STATE["test_disable"]` are in-process switches used ONLY by the offline fault-injection
checks to simulate a failed or missing guard; they are not reachable from config or the environment.
"""
from __future__ import annotations

BLOCKED_TOOLS = ("skill_manage",)
MESSAGE = ("BLOCKED by the RQ2 experiment protocol: the skill library is read-only during episodes, so skill_manage "
           "is disabled. You can still use skills_list and skill_view.")
STATE = {"registered": False, "attempts": [], "test_raise": False, "test_disable": False}


def guard(tool_name=None, args=None, **kwargs):
    if STATE["test_raise"]:
        raise RuntimeError("TEST: simulated guard-hook failure")
    try:
        if tool_name in BLOCKED_TOOLS:
            a = args if isinstance(args, dict) else {}
            blocked = not STATE["test_disable"]
            STATE["attempts"].append({"tool": tool_name, "action": a.get("action"), "name": a.get("name"),
                                      "operations": len(a.get("operations") or []) or None,
                                      "task_id": kwargs.get("task_id"), "tool_call_id": kwargs.get("tool_call_id"),
                                      "blocked": blocked})
            return {"action": "block", "message": MESSAGE} if blocked else None
        return None
    except Exception:  # noqa: BLE001 - an internal guard error blocks (fail closed inside the guard)
        return {"action": "block", "message": MESSAGE}


def register(ctx) -> None:
    ctx.register_hook("pre_tool_call", guard)
    STATE["registered"] = True
