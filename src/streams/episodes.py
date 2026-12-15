"""RQ2 M7B episode executors for activity streams. SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE.

Both executors act on the CURRENT stream home (no condition reset) through genuine Hermes 0.22.5 code, with the virtual
clock bound at the event time and an attempt-unique Hermes task id (skill_view de-duplication is keyed on task id):

  NativeToolEpisode  native tools.skills_tool.skills_list (discovery) then native _skill_view_with_bump (viewing = load,
                     which bumps view and use telemetry) for the skills chosen by a SCRIPTED selection policy. No model.
  AgentEpisode       a genuine Hermes AIAgent session (fresh agent) driven by the scripted fake model (agentproof), with
                     the RQ1 FakeALFWorldAdapter tools loaded by Hermes's own plugin manager (M4B episode driver, reused
                     unchanged through a non-resetting conditions adapter). The verified outcome comes from the fixture
                     environment. NOT real ALFWorld; every stream task maps to the single M4B fixture task.

Selection policies are synthetic stand-ins for a model: family-oracle-* uses the skill's provenance family, which a real
model cannot see. Records separate four quantities: task DEMAND (family of the arriving task), skill DISCOVERY (what
the native index/listing offered), skill VIEWING (native load events) and causal USEFULNESS (never measured in
streams: it needs removal contrasts, M7C).
"""
from __future__ import annotations

import json


class InjectedInterruption(RuntimeError):
    """Test-only simulated crash."""


def select(policy: dict, listed: list, family_members: list) -> list:
    mem = [s for s in listed if s in set(family_members)]
    kind = policy["selection_policy"]
    if kind == "none":
        return []
    if kind == "family-oracle-all":
        return mem
    if kind == "family-oracle-first-n":
        return mem[: policy["n"]]
    raise ValueError(f"unknown selection policy {kind!r}")


class NativeToolEpisode:
    mode = "native-tools"

    def __init__(self, native, corpus, policy: dict):
        self.n, self.corpus, self.policy = native, corpus, policy

    def run(self, *, event: dict, attempt_id: str, home, clock, fail_after_views=None) -> dict:
        st = self.n.st
        hermes_task_id = f"rq2-m7b::{attempt_id}"
        with self.n.bind(clock, self.n.su):
            listed = sorted(s.get("name") for s in json.loads(st.skills_list()).get("skills", []))
            chosen = select(self.policy, listed, self.corpus.members(event["family"]))
            viewed = []
            for i, s in enumerate(chosen):
                if fail_after_views is not None and i == fail_after_views:
                    raise InjectedInterruption(f"interrupted during episode after {i} views")
                r = json.loads(st._skill_view_with_bump({"name": s}, task_id=hermes_task_id))
                viewed.append({"skill": s, "success": r.get("success") is True, "dedup_stub": bool(r.get("dedup"))})
        return {"mode": self.mode, "hermes_task_id": hermes_task_id, "demand_family": event["family"],
                "task_id": event["task_id"], "discovered": len(listed),
                "discovered_family_members": len([s for s in listed if s in set(self.corpus.members(event["family"]))]),
                "viewed": viewed, "outcome": None, "usefulness": "not measured (requires removal contrasts; M7C)",
                "selection_policy": self.policy}


class _NoResetConditions:
    """M4B driver adapter: the stream (not the driver) owns library state, so restore() changes NOTHING."""
    def __init__(self, fingerprint):
        self.fingerprint = fingerprint

    def restore(self, name):
        return self.fingerprint()


class AgentEpisode:
    mode = "agent-scripted"

    def __init__(self, native, corpus, policy: dict, out_dir, cwd: str, fingerprint):
        from m4b import episode_driver as D
        from m4b.env_bridge import InProcessBridge
        from m4b.eventlog import Checkpoint
        from agentproof.fake_model import response, tool_call
        self.n, self.corpus, self.policy = native, corpus, policy
        self.D, self.response, self.tool_call = D, response, tool_call
        self.out = out_dir
        self.out.mkdir(parents=True, exist_ok=True)
        self.bridge = InProcessBridge(self.out / "env-logs")
        self.ckpt = Checkpoint(self.out / "m4b-checkpoint.json")
        self.cwd = cwd
        self.cond = _NoResetConditions(fingerprint)

    def run(self, *, event: dict, attempt_id: str, home, clock, fail_after_views=None) -> dict:
        listed = sorted(s.get("name") for s in json.loads(self.n.st.skills_list()).get("skills", []))
        chosen = select(self.policy, listed, self.corpus.members(event["family"]))
        R, T = self.response, self.tool_call

        def script(eid):
            out = [R(tool_calls=[T("c0", "skills_list", {})])]
            out += [R(tool_calls=[T(f"v{i}", "skill_view", {"name": s})]) for i, s in enumerate(chosen)]
            out += [R(tool_calls=[T("s1", "alfworld_step", {"episode_id": eid, "action": "go to countertop 1"})]),
                    R(tool_calls=[T("s2", "alfworld_step", {"episode_id": eid, "action": "take target"})]),
                    R(tool_calls=[T("s3", "alfworld_step", {"episode_id": eid, "action": "complete task"})]),
                    R(content="Done.")]
            return out
        episode_id = attempt_id.replace(":", "__")          # file-name safe on Windows; still attempt-unique
        spec = self.D.EpisodeSpec(episode_id=episode_id, condition="stream", env_task_id="fake-pick-and-place-m4b",
                                  seed=11, action_limit=10, virtual_time=clock.now(), script_name="stream-scripted",
                                  script_fn=script, max_iterations=len(chosen) + 6,
                                  identities={"stream_event": event["event_id"], "demand_family": event["family"]})
        r = self.D.run_episode(spec, bridge=self.bridge, conditions=self.cond, skill_usage=self.n.su,
                               clock_cls=self.n.VirtualClock, out_dir=self.out, ckpt=self.ckpt, cwd=self.cwd,
                               epoch=self.n.EPOCH)
        return {"mode": self.mode, "hermes_task_id": spec.task_id, "demand_family": event["family"],
                "task_id": event["task_id"], "discovered": len(listed), "chosen": chosen,
                "viewed": [{"skill": v["name"], "success": v["success"], "dedup_stub": v["dedup"]} for v in r["skills_viewed"]],
                "outcome": r["verified_outcome"], "env_backend": r["env_backend"],
                "usefulness": "not measured (requires removal contrasts; M7C)", "selection_policy": self.policy}
