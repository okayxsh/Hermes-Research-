"""Shared M4B test setup: frozen conditions, in-process bridge, checkpoint, identities and scripted fake-model episodes."""
import hashlib, json, os
from datetime import timedelta
from pathlib import Path

WS = Path(os.environ["RQ2_WS"])
OUT = Path(os.environ["RQ2_M4B_OUT"])
CWD = os.environ["RQ2_M4B_CWD"]
HOME = Path(os.environ["HERMES_HOME"])
PARK = Path(os.environ["RQ2_M4B_PARK"])

import tools.skill_usage as su                                               # noqa: E402
from workload.virtual_clock import VirtualClock, bind_native_clock, EPOCH     # noqa: E402
from agentproof.fake_model import response, tool_call                         # noqa: E402
from m4b.env_bridge import InProcessBridge, BACKEND                           # noqa: E402
from m4b.conditions import ConditionManager                                   # noqa: E402
from m4b.eventlog import Checkpoint                                           # noqa: E402
from m4b import episode_driver as D                                           # noqa: E402

SLUGS = sorted(p.name for p in (HOME / "skills").iterdir() if p.is_dir() and p.name.startswith("rq1-"))
TARGET, RETAINED = SLUGS[0], SLUGS[1]          # selected (masked/archived) skill, and a skill that stays available
DAY = timedelta(days=1)


def _sha_file(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def identities():
    # M7C: RQ1 code is read from the byte-exact RQ2 bundle (the sibling RQ1 repository need not exist on the server)
    bundle = json.loads((WS / "manifests" / "RQ1_BRIDGE_BUNDLE.json").read_text(encoding="utf-8"))
    rq1 = WS / Path(bundle["bundle_root"]).parent
    head_ref = bundle["source"]["worktree_head_ref"]
    return {"hermes": {"version": "0.22.5", "commit": "bf0203a794a07aac3ff764972ab9087baa4e4f4e"},
            "model": "rq2-scripted-fake (no inference)", "env_backend": BACKEND,
            "rq1_repo_head_ref": head_ref,
            "rq1_files_sha256": {p: _sha_file(rq1 / p) for p in ("src/rq1/bridge/episode_manager.py",
                                                                 "src/rq1/bridge/environment.py", "src/rq1/bridge/models.py",
                                                                 "src/rq1/hermes/plugin_runtime.py")},
            "rq2_files_sha256": {p: _sha_file(WS / p) for p in ("src/m4b/env_bridge.py", "src/m4b/alfworld_plugin.py",
                                                                 "src/m4b/conditions.py", "src/m4b/episode_driver.py",
                                                                 "src/m4b/hermes_session.py", "src/m4b/eventlog.py",
                                                                 "src/agentproof/fake_model.py", "src/workload/virtual_clock.py")},
            "skill_library_digest_m2": "ee2f24b1594c8b36bff5be42778f21e48fed7fca2663d67c019cbed261aa3cf5"}


def make_env():
    bridge = InProcessBridge(OUT / "env-logs")
    cond = ConditionManager(HOME, PARK, SLUGS, su, VirtualClock, bind_native_clock, EPOCH)
    frozen = cond.build(TARGET)
    return bridge, cond, frozen, Checkpoint(OUT / "checkpoint.json")


# ---------------- scripted fake-model episodes (callable(env_episode_id) -> responses) ----------------
def _step(cid, eid, action):
    return response(tool_calls=[tool_call(cid, "alfworld_step", {"episode_id": eid, "action": action})])


def script_success(eid):
    return [response(tool_calls=[tool_call("c1", "skills_list", {})]),
            response(tool_calls=[tool_call("c2", "skill_view", {"name": TARGET})]),
            _step("c3", eid, "go to countertop 1"), _step("c4", eid, "take target"), _step("c5", eid, "complete task"),
            response(content="I completed the task.")]


def script_invalid_then_success(eid):
    return [_step("c1", eid, "fly to the moon"), _step("c2", eid, "go to countertop 1"), _step("c3", eid, "take target"),
            _step("c4", eid, "complete task"), response(content="Done after one invalid action.")]


def script_action_limit_failure(eid):
    return [_step("c1", eid, "look"), _step("c2", eid, "fly to the moon"), _step("c3", eid, "look"),
            response(content="I think I am done.")]


def script_incomplete(eid):
    return [_step("c1", eid, "go to countertop 1"), response(content="Stopping early.")]


def script_wrong_episode(eid):
    return [_step("c1", "not-the-active-episode", "go to countertop 1"), response(content="Stopping.")]


def script_condition_probe(eid):
    return [response(tool_calls=[tool_call("c1", "skills_list", {})]),
            response(tool_calls=[tool_call("c2", "skill_view", {"name": TARGET})]),
            response(tool_calls=[tool_call("c3", "skill_view", {"name": RETAINED})]),
            _step("c4", eid, "go to countertop 1"), _step("c5", eid, "take target"), _step("c6", eid, "complete task"),
            response(content="Probe complete.")]


def spec(episode_id, condition, script_name, script_fn, *, day, action_limit=10):
    return D.EpisodeSpec(episode_id=episode_id, condition=condition, env_task_id="fake-pick-and-place-m4b", seed=11,
                         action_limit=action_limit, virtual_time=EPOCH + day * DAY, script_name=script_name,
                         script_fn=script_fn, identities=identities())


def run(spec_, bridge, cond, ckpt, **kw):
    return D.run_episode(spec_, bridge=bridge, conditions=cond, skill_usage=su, clock_cls=VirtualClock, out_dir=OUT,
                         ckpt=ckpt, cwd=CWD, epoch=EPOCH, **kw)
