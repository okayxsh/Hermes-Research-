"""RQ2 M4A — deterministic scripted fake model for Hermes's REAL agent loop.

Plugs in ONLY at Hermes's own documented test seam: `agent.process_bootstrap.OpenAI` (agent_runtime_helpers.py
calls it lazily "so tests can patch it"; Hermes's own tests do exactly this, e.g. tests/agent/test_acp_provider_rails.py).
Response objects mirror Hermes's own test helper shape (tests/agent/test_413_compression.py::_mock_response):
non-streaming chat-completions objects with `choices[0].message.{content, tool_calls, reasoning, reasoning_content}`.

The fake makes NO network calls and contains NO Hermes logic: it returns a fixed script of responses, in order,
and records every request the real loop sends (messages + offered tool names) for the transcript.
"""
from __future__ import annotations

import copy, json
from types import SimpleNamespace


def tool_call(call_id: str, name: str, arguments: dict) -> SimpleNamespace:
    return SimpleNamespace(id=call_id, type="function",
                           function=SimpleNamespace(name=name, arguments=json.dumps(arguments, sort_keys=True)))


def response(content: str = "", tool_calls: list | None = None) -> SimpleNamespace:
    msg = SimpleNamespace(content=content, tool_calls=tool_calls or None, reasoning_content=None, reasoning=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="tool_calls" if tool_calls else "stop")],
                           model="rq2-scripted-fake", usage=None)


class ScriptExhausted(RuntimeError):
    pass


class _Completions:
    def __init__(self, script: list, log: list):
        self._script, self._log = list(script), log

    def create(self, **kwargs):
        tools = [t.get("function", {}).get("name") for t in (kwargs.get("tools") or []) if isinstance(t, dict)]
        self._log.append({"call_index": len(self._log), "stream": kwargs.get("stream"),
                          "messages": copy.deepcopy(kwargs.get("messages")), "tools_offered": sorted(t for t in tools if t)})
        if not self._script:
            raise ScriptExhausted("scripted fake model has no more responses")
        return self._script.pop(0)


class ScriptedClient:
    """Minimal OpenAI-client stand-in: `.chat.completions.create(**kw)` plus `.close()`."""

    def __init__(self, script: list):
        self.requests: list = []
        self.chat = SimpleNamespace(completions=_Completions(script, self.requests))
        self.closed = False

    def close(self):
        self.closed = True


def factory(client: ScriptedClient):
    """Replacement for agent.process_bootstrap.OpenAI: ignores credentials/base_url, returns the scripted client."""
    def _openai(**_kwargs):
        return client
    return _openai
