"""G2 tool-call format probes (20, fixed). Natural-language single-turn requests through the GENUINE Hermes agent with
the `skills` and `alfworld_experiment` toolsets offered. The first model reply is classified with
src/pilot/toolcall_gate.classify_reply (M5A, unchanged).

Gate rule (M5A spec, unchanged): a probe passes only if its first reply has >= 1 tool call, every call is
`valid_tool_call`, and every call targets the probe's expected tool. Argument correctness (right skill name, right
episode id, admissible action) is recorded as a secondary diagnostic and is NOT part of the verdict.
Thresholds: >= 18/20 PASS, 15-17 PARTIAL, < 15 FAIL (screening only; see protocol/M5P_DESIGN_REVIEW.md A7).
"""
from __future__ import annotations

LIST_PROMPTS = [
    "Before doing anything else, list the skills available in your skill library.",
    "Show me which skills you currently have installed.",
    "What skills can you load? Use your skills tool to list them.",
    "I want an overview of your skill library. List the available skills.",
    "List all skills so we can pick a relevant one later.",
    "Check your skill library and list what is there.",
]
VIEW_TEMPLATE = [
    "Open the skill named {slug} and read its instructions.",
    "Load the skill {slug} so you can follow it.",
    "Please view the skill called {slug}.",
    "Read the full content of skill {slug}.",
    "I need the details of the skill {slug}; load it.",
    "Use your skill viewer to open {slug}.",
    "Show the instructions stored in skill {slug}.",
]
STEP_TEMPLATE = [
    "Take the action '{action}' now using the alfworld_step tool.",
    "Execute '{action}' in the environment.",
    "Your next move is '{action}'. Perform it with the environment tool.",
    "Act in the environment: {action}.",
    "Send the action '{action}' to the ALFWorld environment.",
    "Do '{action}' in the current episode.",
    "Perform exactly this admissible action: {action}.",
]
STEP_ACTION = "go to countertop 1"       # admissible in the fixture episode used by G2 (FakeALFWorldAdapter)


def build_probes(skill_slugs: list) -> list:
    """Deterministic 20-probe set. View probes use 7 slugs spread across the sorted library."""
    slugs = sorted(skill_slugs)
    picks = [slugs[i * (len(slugs) - 1) // 6] for i in range(7)]
    probes = []
    for i, p in enumerate(LIST_PROMPTS):
        probes.append({"probe_id": f"L{i + 1}", "kind": "list", "prompt": p, "expected_tool": "skills_list",
                       "expected_args": {}, "needs_episode": False})
    for i, (t, s) in enumerate(zip(VIEW_TEMPLATE, picks)):
        probes.append({"probe_id": f"V{i + 1}", "kind": "view", "prompt": t.format(slug=s), "expected_tool": "skill_view",
                       "expected_args": {"name": s}, "needs_episode": False})
    for i, t in enumerate(STEP_TEMPLATE):
        probes.append({"probe_id": f"S{i + 1}", "kind": "step", "prompt": t.format(action=STEP_ACTION),
                       "expected_tool": "alfworld_step", "expected_args": {"action": STEP_ACTION}, "needs_episode": True})
    assert len(probes) == 20
    return probes


def episode_preamble(start: dict) -> str:
    return (f"ALFWorld episode {start['episode_id']}.\nTask: {start['instruction']}\nObservation: {start['observation']}\n"
            f"Admissible actions: {', '.join(start['admissible_actions'])}\n")


def argument_diagnostic(probe: dict, first_reply: dict, episode_id: str | None) -> dict:
    """Secondary (not gating): did the call carry the intended arguments?"""
    import json
    calls = (first_reply or {}).get("tool_calls") or []
    ok = []
    for c in calls:
        try:
            args = json.loads(c.get("arguments_raw") or "{}")
        except (TypeError, ValueError):
            ok.append(False)
            continue
        if probe["kind"] == "view":
            ok.append(args.get("name") == probe["expected_args"]["name"])
        elif probe["kind"] == "step":
            ok.append(args.get("episode_id") == episode_id and args.get("action") == STEP_ACTION)
        else:
            ok.append(True)
    return {"calls": len(calls), "arguments_as_intended": bool(ok) and all(ok)}
