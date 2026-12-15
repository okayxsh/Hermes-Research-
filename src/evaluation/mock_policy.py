"""OFFLINE VALIDATION ONLY: a reactive scripted stand-in for a model in M7C evaluation episodes (no inference).

Reads Hermes's own requests (pilot.mock_endpoint helpers): call 1 lists skills; call 2 views the first listed skill of
the task's family (provenance ORACLE - a real model cannot see families); then it drives the FakeALFWorld fixture, taking
the fixture's success path only if a skill was viewed AND its body is procedural (not the BLANKED placebo). Condition
differences in synthetic outcomes are therefore SCRIPTED BY CONSTRUCTION: they exercise pairing, recording and export,
and are never evidence about skills. `faults` injects pilot.mock_endpoint fault replies at given call indices.
"""
from __future__ import annotations

import json

from corpus.blanked import PLACEBO_SENTENCE
from pilot import mock_endpoint as MK

SUCCESS_PATH = ["go to countertop 1", "take target", "complete task"]


def _last_tool(kw):
    for m in reversed([m for m in kw.get("messages", []) if isinstance(m, dict)]):
        if m.get("role") == "tool":
            try:
                return json.loads(m.get("content") or "")
            except (TypeError, ValueError):
                return {}
    return {}


class SkillAwareMock:
    def __init__(self, family_members, faults=None):
        self.members, self.faults, self.n = set(family_members), dict(faults or {}), 0
        self.stage, self.viewed, self.procedural, self.inner = 0, None, False, None

    def __call__(self, kw, n):
        if n in self.faults:
            return MK.ReactiveALFWorld(faults={n: self.faults[n]})(kw, n)
        if self.stage == 0:
            self.stage = 1
            return MK.reply(kw, calls=[(f"l{n}", "skills_list", {})])
        if self.stage == 1:
            self.stage = 2
            listed = sorted(s.get("name") for s in (_last_tool(kw).get("skills") or []) if isinstance(s, dict))
            pick = next((s for s in listed if s in self.members), None)
            if pick:
                self.viewed = pick
                return MK.reply(kw, calls=[(f"v{n}", "skill_view", {"name": pick})])
        if self.stage == 2:
            self.stage = 3
            if self.viewed:
                r = _last_tool(kw)
                self.procedural = bool(r.get("success")) and PLACEBO_SENTENCE not in str(r.get("content", ""))
        if self.inner is None:
            self.inner = MK.ReactiveALFWorld(prefer=SUCCESS_PATH if self.procedural else [], check_status=False,
                                             invalid_action=None)
        return self.inner(kw, n)
