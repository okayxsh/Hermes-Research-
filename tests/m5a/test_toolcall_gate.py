"""CPU tests for the pilot tool-call gate (crafted replies only; no model, no Hermes)."""
import json, sys, unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from pilot.toolcall_gate import classify_reply, gate  # noqa: E402

SCHEMAS = {
    "skill_view": {"parameters": {"type": "object", "properties": {"name": {"type": "string"}, "file_path": {"type": "string"}}, "required": ["name"]}},
    "alfworld_step": {"parameters": {"type": "object", "properties": {"episode_id": {"type": "string"}, "action": {"type": "string"}},
                                     "required": ["episode_id", "action"], "additionalProperties": False}},
}


def call(name, args):
    return NS(id="x", type="function", function=NS(name=name, arguments=args if isinstance(args, str) else json.dumps(args)))


class Gate(unittest.TestCase):
    def test_classes(self):
        cases = {
            "valid_tool_call": NS(content="", tool_calls=[call("skill_view", {"name": "rq1-abc"})]),
            "unknown_tool": NS(content="", tool_calls=[call("web_search", {"q": "x"})]),
            "malformed_arguments_json": NS(content="", tool_calls=[call("skill_view", "{name: rq1}")]),
            "missing_required_argument": NS(content="", tool_calls=[call("alfworld_step", {"episode_id": "e"})]),
            "unexpected_argument": NS(content="", tool_calls=[call("alfworld_step", {"episode_id": "e", "action": "look", "x": 1})]),
            "wrong_argument_type": NS(content="", tool_calls=[call("skill_view", {"name": 7})]),
            "text_only": NS(content="I would call skill_view now.", tool_calls=None),
            "empty": {"content": "", "tool_calls": []},
        }
        for expected, msg in cases.items():
            self.assertEqual(expected, classify_reply(msg, SCHEMAS)[0]["class"], expected)

    def test_gate_threshold(self):
        ok = [[{"class": "valid_tool_call", "tool": "skill_view"}]] * 9
        bad = [[{"class": "text_only", "tool": None}]]
        self.assertEqual("GO", gate(ok + bad, expected_tools=["skill_view"], min_valid_rate=0.9)["decision"])
        self.assertEqual("NO-GO", gate(ok[:8] + bad * 2, expected_tools=["skill_view"], min_valid_rate=0.9)["decision"])
        wrong_tool = [[{"class": "valid_tool_call", "tool": "alfworld_step"}]] * 10
        self.assertEqual("NO-GO", gate(wrong_tool, expected_tools=["skill_view"], min_valid_rate=0.9)["decision"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
