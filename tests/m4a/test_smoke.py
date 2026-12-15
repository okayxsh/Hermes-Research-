"""M4A smoke: can ONE genuine Hermes agent session run on this machine with the scripted fake model?"""
import json, os, unittest
from datetime import timedelta
from pathlib import Path

OUT = Path(os.environ["RQ2_M4A_OUT"])
HOME = Path(os.environ["HERMES_HOME"])
RESULTS = []

import tools.skill_usage as su                                    # noqa: E402
from workload.virtual_clock import VirtualClock, bind_native_clock, EPOCH  # noqa: E402
from agentproof.fake_model import response, tool_call             # noqa: E402
import agent_harness as H                                          # noqa: E402

BODY = "Synthetic smoke body: open the drawer, then take the key."


def setUpModule():
    sk = HOME / "skills"
    for n in ("smoke-a", "smoke-b", "smoke-c"):
        (sk / n).mkdir(parents=True)
        (sk / n / "SKILL.md").write_text(f"---\nname: {n}\ndescription: \"Smoke fixture {n}\"\n---\n{BODY} ({n})",
                                         encoding="utf-8")


class Smoke(unittest.TestCase):
    def test_one_session(self):
        clock = VirtualClock()
        with bind_native_clock(clock, su):
            for n in ("smoke-a", "smoke-b", "smoke-c"):
                su.adopt_skill(n)
        clock.set(EPOCH + timedelta(days=1))
        script = [response(tool_calls=[tool_call("call_1", "skills_list", {})]),
                  response(tool_calls=[tool_call("call_2", "skill_view", {"name": "smoke-b"})]),
                  response(content="Done: loaded smoke-b.")]
        tr = H.run_session(script=script, user_message="Find and load the smoke-b skill.", task_id="smoke-task-1",
                           clock=clock, skill_usage=su, session_label="smoke", out_dir=OUT)
        res = H.tool_results(tr)
        rec = su.get_record("smoke-b")
        obs = {"final_response": tr["final_response"], "api_mode": tr["api_mode"],
               "model_calls": len(tr["model_requests"]), "tool_calls": [n for n, _ in res],
               "body_in_tool_result": any(n == "skill_view" and BODY in (c or "") for n, c in res),
               "view_count": rec["view_count"], "use_count": rec["use_count"], "last_viewed_at": rec["last_viewed_at"],
               "tools_offered": tr["model_requests"][0]["tools_offered"] if tr["model_requests"] else None,
               "net_attempts": len(getattr(__import__(__name__), "NET_ATTEMPTS", []))}
        RESULTS.append({"id": "SMOKE", "title": "one genuine AIAgent session", "input": "skills_list -> skill_view -> final",
                        "expected": None, "observed": obs, "verdict": "OBSERVED", "note": ""})
        self.assertEqual("Done: loaded smoke-b.", tr["final_response"])
