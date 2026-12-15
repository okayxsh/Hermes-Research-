"""RQ2 pilot G2 fail-fast gate: classify a model reply's tool calls against the offered tool schemas (pure function).

Used BEFORE any full episode: if the real model cannot emit valid Hermes-compatible tool calls on short probes, the
pilot stops (no GPU time is spent on full episodes). Works on OpenAI-format chat-completion messages (dicts or objects).

Classes per reply: valid_tool_call | unknown_tool | malformed_arguments_json | missing_required_argument |
unexpected_argument | wrong_argument_type | text_only | empty
"""
from __future__ import annotations

import json

_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list}


def _get(obj, key, default=None):
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def classify_reply(message, schemas: dict) -> list:
    """Return one verdict dict per tool call (or a single text_only/empty verdict). schemas: {name: json_schema}."""
    calls = _get(message, "tool_calls") or []
    if not calls:
        text = (_get(message, "content") or "").strip()
        return [{"class": "text_only" if text else "empty", "tool": None}]
    out = []
    for c in calls:
        fn = _get(c, "function") or {}
        name, raw = _get(fn, "name"), _get(fn, "arguments")
        if name not in schemas:
            out.append({"class": "unknown_tool", "tool": name})
            continue
        try:
            args = json.loads(raw) if isinstance(raw, str) else (raw or {})
            if not isinstance(args, dict):
                raise ValueError
        except (ValueError, TypeError):
            out.append({"class": "malformed_arguments_json", "tool": name})
            continue
        params = schemas[name].get("parameters", {})
        props, required = params.get("properties", {}), params.get("required", [])
        missing = [r for r in required if r not in args]
        extra = [k for k in args if k not in props] if params.get("additionalProperties") is False else []
        badtype = [k for k, v in args.items() if k in props and props[k].get("type") in _TYPES
                   and not (isinstance(v, _TYPES[props[k]["type"]]) and not (props[k]["type"] == "integer" and isinstance(v, bool)))]
        cls = ("missing_required_argument" if missing else "unexpected_argument" if extra
               else "wrong_argument_type" if badtype else "valid_tool_call")
        out.append({"class": cls, "tool": name, "missing": missing, "unexpected": extra, "wrong_type": badtype})
    return out


def gate(verdict_lists: list, *, expected_tools: list, min_valid_rate: float) -> dict:
    """Aggregate probe verdicts. A probe passes only if ALL its calls are valid and use an expected tool."""
    passed = [all(v["class"] == "valid_tool_call" and v["tool"] in expected_tools for v in vs) for vs in verdict_lists]
    rate = sum(passed) / len(passed) if passed else 0.0
    classes = {}
    for vs in verdict_lists:
        for v in vs:
            classes[v["class"]] = classes.get(v["class"], 0) + 1
    return {"probes": len(passed), "probes_passed": sum(passed), "valid_rate": rate, "class_counts": classes,
            "decision": "GO" if rate >= min_valid_rate else "NO-GO"}
