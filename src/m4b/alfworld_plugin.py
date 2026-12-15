"""RQ2 Hermes plugin body: registers RQ1's ALFWorld tools through Hermes's GENUINE plugin API.

Loaded by Hermes's own plugin manager from <HERMES_HOME>/plugins/rq2-alfworld/ (user plugin source, enabled via
config `plugins.enabled`). Tool schemas are RQ1's exact `alfworld_step` / `alfworld_status` definitions
(rq1.hermes.plugin_runtime.TOOL_SCHEMAS). Only step/status are exposed to the model; start/abort/reset stay with the
episode driver so the initial state is controlled. Hooks record pre/post tool calls and native skill lifecycle facts
into the current episode's event log.
"""
from __future__ import annotations

import json

from m4b import env_bridge as EB

TOOLSET = "alfworld_experiment"
MODEL_TOOLS = ("alfworld_step", "alfworld_status")
STATE = {"bridge": None, "sink": None, "registered": [], "hooks": []}


def bind(bridge: "EB.InProcessBridge", sink) -> None:
    """Driver binds the process bridge and the current episode's event sink (callable(event, payload))."""
    STATE["bridge"], STATE["sink"] = bridge, sink


def _emit(event: str, payload: dict) -> None:
    if STATE["sink"] is not None:
        STATE["sink"](event, payload)


def _err(kind: str, message: str, status: int | None = None) -> str:
    return json.dumps({"success": False, "error_type": kind, "error": message, "status_code": status}, sort_keys=True)


def _handler(tool_name: str):
    def handle(params, **kwargs):
        bridge = STATE["bridge"]
        task_id = kwargs.get("task_id")
        try:
            if bridge is None:
                return _err("no_bridge", "environment bridge not bound")
            episode_id = str((params or {}).get("episode_id", ""))
            bridge.check_binding(episode_id, task_id)
            if tool_name == "alfworld_step":
                resp = bridge.step(episode_id, str(params.get("action", "")))
            else:
                resp = bridge.status(episode_id)
            out = {"success": True, **resp}
        except EB.EpisodeBindingError as e:
            out = json.loads(_err("episode_binding", str(e)))
        except EB.BridgeError as e:
            out = json.loads(_err("bridge_error", str(e), getattr(e, "status_code", None)))
        _emit("env_tool_result", {"tool": tool_name, "params": dict(params or {}), "result": out,
                                  "hermes_task_id": task_id})
        return json.dumps(out, sort_keys=True)
    return handle


def _pre(tool_name, args=None, **kwargs):
    _emit("hermes_pre_tool_call", {"tool": tool_name, "args": dict(args or {}), "task_id": kwargs.get("task_id")})


def _post(tool_name, args=None, result=None, **kwargs):
    _emit("hermes_post_tool_call", {"tool": tool_name, "task_id": kwargs.get("task_id"),
                                    "result_chars": len(result or "")})


def _lifecycle(action, skill_name, provenance=None, **kwargs):
    _emit("native_skill_lifecycle", {"action": action, "skill_name": skill_name, "provenance": provenance,
                                     "task_id": kwargs.get("task_id"), "use_count": kwargs.get("use_count")})


def register(ctx) -> None:
    for name in MODEL_TOOLS:
        schema = EB.RQ1_TOOL_SCHEMAS[name]
        ctx.register_tool(name=name, toolset=TOOLSET, schema=schema, handler=_handler(name))
        STATE["registered"].append(name)
    for hook, fn in (("pre_tool_call", _pre), ("post_tool_call", _post), ("on_skill_lifecycle", _lifecycle)):
        ctx.register_hook(hook, fn)
        STATE["hooks"].append(hook)
