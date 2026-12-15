"""M4B smoke: one scripted successful episode through the genuine Hermes agent + RQ1 ALFWorld fixture tools."""
import json, unittest
import m4b_setup as S

RESULTS = []


class Smoke(unittest.TestCase):
    def test_one_episode(self):
        bridge, cond, frozen, ckpt = S.make_env()
        r = S.run(S.spec("smoke-success", "full", "script_success", S.script_success, day=1), bridge, cond, ckpt)
        RESULTS.append({"id": "SMOKE", "title": "one native ALFWorld episode", "input": "script_success",
                        "expected": None, "observed": {"outcome": r["verified_outcome"], "tools": r["tools_offered_first_request"],
                                                       "viewed": r["skills_viewed"], "actions": r["env_actions"],
                                                       "activity": r["skill_activity_changes"]},
                        "verdict": "OBSERVED", "note": json.dumps(frozen)[:400]})
        self.assertTrue(r["verified_outcome"]["success"])
