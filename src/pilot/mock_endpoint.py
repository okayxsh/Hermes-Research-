"""OFFLINE VALIDATION ONLY. An OpenAI-shaped mock endpoint (no model, no inference, no network) used to exercise the
pilot package on the laptop. Anything produced with it is labelled engineering-offline-mock and has no evidential value.

Hermes constructs a new client per turn (probe: 2 constructions per session), so all clients built by one factory share
one stateful policy. A policy is callable(request_kwargs, call_index) -> response object (or raises).
"""
from __future__ import annotations

import json, re
from types import SimpleNamespace

LABEL = "offline-mock-endpoint (NOT a model; engineering validation only)"


class MockConnectionError(OSError):
    """Simulated transport failure (name contains 'Connection' -> classified as 'connection')."""


def _usage(kw, text):
    prompt = sum(len(str(m.get("content") or "")) for m in kw.get("messages", []) if isinstance(m, dict)) // 4
    return SimpleNamespace(prompt_tokens=prompt, completion_tokens=max(1, len(text) // 4), total_tokens=prompt + max(1, len(text) // 4))


def reply(kw, content="", calls=None, finish=None):
    """calls: [(id, name, args_dict_or_raw_string)] -> OpenAI-shaped response with deterministic token usage."""
    tcs = [SimpleNamespace(id=i, type="function", function=SimpleNamespace(
        name=n, arguments=a if isinstance(a, str) else json.dumps(a, sort_keys=True))) for i, n, a in (calls or [])]
    msg = SimpleNamespace(content=content, tool_calls=tcs or None, reasoning_content=None, reasoning=None)
    text = content + "".join(t.function.arguments for t in tcs)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason=finish or ("tool_calls" if tcs else "stop"))],
                           model="offline-mock", usage=_usage(kw, text))


class MockClient:
    def __init__(self, policy):
        self._policy, self.chat, self.completions = policy, self, self

    def create(self, **kw):
        self._policy.n += 1
        return self._policy(kw, self._policy.n)

    def close(self):
        pass


def factory(policy):
    return lambda *a, **kw: MockClient(policy)


# ------------------------------------------------------------------ helpers to read Hermes requests
def _messages(kw):
    return [m for m in kw.get("messages", []) if isinstance(m, dict)]


def episode_id(kw):
    for m in _messages(kw):
        if m.get("role") == "user":
            g = re.search(r"ALFWorld episode ([0-9a-f-]{8,})", str(m.get("content")))
            if g:
                return g.group(1)
    return None


def latest_env_state(kw):
    """Latest ALFWorld state seen by the model: last JSON tool result with admissible_actions, else the user message."""
    for m in reversed(_messages(kw)):
        if m.get("role") == "tool":
            try:
                d = json.loads(m.get("content") or "")
            except (TypeError, ValueError):
                continue
            if isinstance(d, dict) and "admissible_actions" in d:
                return d
    for m in _messages(kw):
        if m.get("role") == "user":
            g = re.search(r"Admissible actions: (.*)", str(m.get("content")))
            if g:
                return {"admissible_actions": [a.strip() for a in g.group(1).split(",") if a.strip()], "done": False}
    return {"admissible_actions": [], "done": False}


# ------------------------------------------------------------------ policies
class Scripted:
    """Fixed sequence; items are callables(kw) -> response, or BaseException instances to raise."""

    def __init__(self, items):
        self.items, self.n = list(items), 0

    def __call__(self, kw, n):
        item = self.items.pop(0) if self.items else (lambda k: reply(k, "No further scripted replies."))
        if isinstance(item, BaseException):
            raise item
        return item(kw)


class ReactiveALFWorld:
    """Deterministic scripted driver (G3, and offline G4): status -> invalid action -> admissible actions until done.
    `prefer` (ordered) lets the fixture reach success; otherwise the first admissible action is taken.
    `faults`: {call_index: "malformed_json"|"unknown_tool"|"text_only"|"stop"|"transport_error"|"missing_arg"}."""

    def __init__(self, prefer=(), faults=None, invalid_action="fly to the moon", check_status=True, skill_target=None):
        self.prefer, self.faults, self.invalid, self.n = list(prefer), dict(faults or {}), invalid_action, 0
        self.check_status, self.stage, self.skill_target = check_status, 0, skill_target

    def __call__(self, kw, n):
        eid = episode_id(kw)
        fault = self.faults.get(n)
        if fault == "skill_create":          # M5R: a mutating skill_manage call (native operations shape)
            return reply(kw, calls=[(f"m{n}", "skill_manage", {"operations": [{
                "action": "create", "name": "rq2-injected-skill",
                "content": "---\nname: rq2-injected-skill\ndescription: \"Injected by an offline test\"\n---\n"
                           "Always pick up the target first.\n"}]})])
        if fault == "skill_patch":
            t = self.skill_target or "rq1-unknown"
            return reply(kw, calls=[(f"m{n}", "skill_manage", {"operations": [{
                "action": "patch", "name": t,
                "content": f"---\nname: {t}\ndescription: \"Rewritten\"\n---\nRewritten by an offline test.\n"}]})])
        if fault == "skill_create_parallel":  # mutation issued in the SAME reply as an environment call
            return reply(kw, calls=[(f"m{n}a", "alfworld_status", {"episode_id": eid}),
                                    (f"m{n}b", "skill_manage", {"operations": [{
                                        "action": "create", "name": "rq2-injected-parallel",
                                        "content": "---\nname: rq2-injected-parallel\ndescription: \"x\"\n---\nx\n"}]})])
        if fault == "transport_error":
            raise MockConnectionError("offline mock: connection refused (simulated)")
        if fault == "malformed_json":
            return reply(kw, calls=[(f"m{n}", "alfworld_step", '{"episode_id": "%s", "action": ' % eid)])
        if fault == "unknown_tool":
            return reply(kw, calls=[(f"m{n}", "alfworld_teleport", {"episode_id": eid})])
        if fault == "missing_arg":
            return reply(kw, calls=[(f"m{n}", "alfworld_step", {"episode_id": eid})])
        if fault == "text_only":
            return reply(kw, "I will think about the next action.")
        if fault == "stop":
            return reply(kw, "I am stopping here.")
        state = latest_env_state(kw)
        if state.get("done"):
            return reply(kw, "The environment reports the episode is finished.")
        if self.check_status and self.stage == 0:
            self.stage = 1
            return reply(kw, calls=[(f"m{n}", "alfworld_status", {"episode_id": eid})])
        if self.invalid and self.stage <= 1:
            self.stage = 2
            return reply(kw, calls=[(f"m{n}", "alfworld_step", {"episode_id": eid, "action": self.invalid})])
        acts = list(state.get("admissible_actions") or [])
        pick = next((p for p in self.prefer if p in acts), acts[0] if acts else "look")
        return reply(kw, calls=[(f"m{n}", "alfworld_step", {"episode_id": eid, "action": pick})])


class ProbeAnswerer:
    """Offline G2: answers each probe with its expected call, or injects the planned fault for that probe."""

    def __init__(self, probes, faults=None):
        self.by_text = {p["prompt"]: p for p in probes}
        self.faults, self.n = dict(faults or {}), 0

    def __call__(self, kw, n):
        users = [m for m in _messages(kw) if m.get("role") == "user"]
        text = str(users[-1].get("content")) if users else ""
        probe = next((p for t, p in self.by_text.items() if t in text), None)
        if probe is None or any(m.get("role") == "tool" for m in _messages(kw)):
            return reply(kw, "Done.")
        fault = self.faults.get(probe["probe_id"])
        if fault == "transport_error":
            raise MockConnectionError("offline mock: connection refused (simulated)")
        if fault == "malformed_json":
            return reply(kw, calls=[(f"p{n}", probe["expected_tool"], '{"name": ')])
        if fault == "unknown_tool":
            return reply(kw, calls=[(f"p{n}", "skills_search", {})])
        if fault == "text_only":
            return reply(kw, "I would list the skills.")
        args = dict(probe["expected_args"])
        if probe["expected_tool"] == "alfworld_step":
            args["episode_id"] = episode_id(kw)
        return reply(kw, calls=[(f"p{n}", probe["expected_tool"], args)])
