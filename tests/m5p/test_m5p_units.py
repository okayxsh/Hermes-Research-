"""M5P CPU-only unit tests (no Hermes import, no network, no model): adapter recording/classification/contract checks,
gate state machine, gate criteria, probes and mock policies. Run via scripts/m5p/run_unit_tests.py."""
import json, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace

from pilot import gates as GT
from pilot import mock_endpoint as MK
from pilot import probes as PR
from pilot.model_adapter import (CallRecorder, EndpointConfig, NetworkPolicy, PilotTransportError, call_stats,
                                 classify_error, contract_check, endpoint_identity, hermes_config_yaml, served_context,
                                 split_realtime)

RESULTS = []
TOOLS = [{"type": "function", "function": {"name": "alfworld_step", "parameters": {
    "type": "object", "properties": {"episode_id": {"type": "string"}, "action": {"type": "string"}},
    "required": ["episode_id", "action"], "additionalProperties": False}}},
         {"type": "function", "function": {"name": "skills_list", "parameters": {"type": "object", "properties": {}}}}]
EP = EndpointConfig(base_url="http://127.0.0.1:11434/v1", model="gemma4:12b", seed=1)


def check(tid, desc, ok, detail=None):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail})
    return ok


class Inner:
    """Fake SDK client: returns or raises whatever the test queues."""
    def __init__(self, items):
        self.items, self.chat = list(items), SimpleNamespace(completions=self)
        self.base_url = "http://inner"

    def create(self, **kw):
        it = self.items.pop(0)
        if isinstance(it, BaseException):
            raise it
        return it(kw) if callable(it) else it


def kw(**over):
    d = {"model": "gemma4:12b", "messages": [{"role": "user", "content": "please take the next action now"}],
         "tools": TOOLS, "temperature": 0.0,
         "max_tokens": 2048, "seed": 1, "timeout": 1800.0}
    d.update(over)
    return d


class HTTPErr(Exception):
    def __init__(self, code):
        super().__init__(f"HTTP {code}")
        self.status_code = code


class APITimeoutError(Exception):
    pass


class Adapter(unittest.TestCase):
    def test_u01_endpoint_validation(self):
        bad = EndpointConfig(base_url="http://x/v1", model="m", num_ctx=32768).validate()
        hot = EndpointConfig(base_url="http://x/v1", model="m", temperature=0.7).validate()
        url = EndpointConfig(base_url="ollama://x", model="m").validate()
        ok = (any("64000" in e for e in bad) and any("temperature" in e for e in hot) and any("http" in e for e in url)
              and EP.validate() == [])
        self.assertTrue(check("U01", "num_ctx<64000, temperature!=0 and non-http base_url are rejected", ok,
                              {"bad": bad, "hot": hot, "url": url}))

    def test_u02_config_yaml(self):
        y = hermes_config_yaml(EP)
        need = ["streaming: false", "ollama_num_ctx: 65536", "context_length: 65536", "api_max_retries: 3",
                "auto_recovery_cycles: 0", "enabled: false", "creation_nudge_interval: 0", "- rq2-alfworld",
                'enabled: "off"']
        self.assertTrue(check("U02", "pilot config.yaml carries M4B controls + transport/context keys",
                              all(n in y for n in need), y))

    def test_u03_recording_verbatim(self):
        rec = CallRecorder()
        raw = '{"action": "go to countertop 1", "episode_id": "e1"}'
        resp = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content=None, tool_calls=[SimpleNamespace(id="c1", type="function",
                                                      function=SimpleNamespace(name="alfworld_step", arguments=raw))],
            reasoning_content=None), finish_reason="tool_calls")], model="gemma4:12b",
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20, total_tokens=120))
        client = rec.wrap_factory(lambda **k: Inner([resp]), "main")(base_url="http://x/v1", api_key="k")
        out = client.chat.completions.create(**kw())
        c = rec.calls[0]
        ok = (out is resp and c["response"]["tool_calls"][0]["arguments_raw"] == raw
              and c["response"]["finish_reason"] == "tool_calls" and c["response"]["usage"]["prompt_tokens"] == 100
              and c["classification"][0]["class"] == "valid_tool_call" and c["request"]["temperature"] == 0.0
              and c["request"]["tools_offered"] == ["alfworld_step", "skills_list"] and client.base_url == "http://inner"
              and "messages" in c["request"] and rec.constructions[0]["origin"] == "main")
        self.assertTrue(check("U03", "recorder keeps request/response/tool-call arguments verbatim and delegates attributes", ok, c))

    def test_u04_reply_classes(self):
        rec = CallRecorder()
        k = kw(messages=[{"role": "user", "content": "go"}])
        items = [MK.reply(k, calls=[("a", "alfworld_step", '{"episode_id": ')]),
                 MK.reply(k, calls=[("b", "alfworld_teleport", {})]),
                 MK.reply(k, calls=[("c", "alfworld_step", {"episode_id": "e"})]),
                 MK.reply(k, calls=[("d", "alfworld_step", {"episode_id": "e", "action": "x", "extra": 1})]),
                 MK.reply(k, calls=[("e", "alfworld_step", {"episode_id": 5, "action": "x"})]),
                 MK.reply(k, "just text"), MK.reply(k, "")]
        cl = rec.wrap_factory(lambda **_: Inner(items), "main")()
        for _ in items:
            cl.chat.completions.create(**k)
        got = [c["classification"][0]["class"] for c in rec.calls]
        want = ["malformed_arguments_json", "unknown_tool", "missing_required_argument", "unexpected_argument",
                "wrong_argument_type", "text_only", "empty"]
        self.assertTrue(check("U04", "malformed / unsupported / incomplete tool calls are classified, not crashed on",
                              got == want, got))

    def test_u05_streaming_refused(self):
        rec = CallRecorder()
        cl = rec.wrap_factory(lambda **_: Inner([]), "main")()
        with self.assertRaises(PilotTransportError):
            cl.chat.completions.create(**kw(stream=True))
        self.assertTrue(check("U05", "a streaming request violates the transport contract and is recorded",
                              rec.calls[0]["error"]["kind"] == "contract"))

    def test_u06_errors_recorded_and_reraised(self):
        rec = CallRecorder()
        errs = [APITimeoutError("t"), MK.MockConnectionError("refused"), HTTPErr(503), HTTPErr(404), ValueError("x")]
        cl = rec.wrap_factory(lambda **_: Inner(list(errs)), "main")()
        raised = 0
        for _ in errs:
            try:
                cl.chat.completions.create(**kw())
            except Exception:  # noqa: BLE001
                raised += 1
        kinds = [c["error"]["kind"] for c in rec.calls]
        ok = raised == 5 and kinds == ["timeout", "connection", "server_error", "client_error", "other"]
        self.assertTrue(check("U06", "model errors are classified (timeout/connection/5xx/4xx/other) and re-raised to Hermes",
                              ok, kinds))

    def test_u07_contract(self):
        rec = CallRecorder()
        good = MK.reply(kw(), "ok")
        cl = rec.wrap_factory(lambda **_: Inner([good, good, good, good]), "main")()
        cl.chat.completions.create(**kw())
        cl.chat.completions.create(**kw(temperature=0.8))
        cl.chat.completions.create(**kw(max_tokens=4096, model="other"))
        cl.chat.completions.create(**kw(tools=TOOLS[:1]))
        res = contract_check(rec.calls, EP, ["alfworld_step", "skills_list"])
        v = res["violations"]
        ok = (len(v) == 4 and "temperature" in v[0] and any("max_tokens" in x for x in v) and any("model" in x for x in v)
              and any("tools" in x for x in v) and res["num_ctx_sent_in_request"] is False)
        self.assertTrue(check("U07", "request-contract check flags temperature/max_tokens/model/tool-set deviations", ok, res))

    def test_u08_09_realtime_and_stats(self):
        rec = CallRecorder()
        k = kw()
        items = [MK.reply(k, calls=[("a", "alfworld_step", {"episode_id": "e", "action": "look"})]),
                 MK.reply(k, calls=[("b", "alfworld_step", '{"x": ')]), MK.reply(k, "done"), HTTPErr(500)]
        cl = rec.wrap_factory(lambda **_: Inner(items), "main")()
        for _ in range(3):
            cl.chat.completions.create(**k)
        try:
            cl.chat.completions.create(**k)
        except HTTPErr:
            pass
        hashed, rt = split_realtime(rec.calls)
        s = call_stats(rec.calls)
        ok = (all("wall_seconds" not in h and "wall_start" not in h for h in hashed) and len(rt) == 4
              and all("wall_seconds" in r for r in rt) and s["tool_calls_total"] == 2 and s["tool_calls_valid"] == 1
              and s["main_calls"] == 4 and len(s["model_errors"]) == 1 and s["tokens"]["prompt"] > 0)
        self.assertTrue(check("U08", "real-clock timings are split out of hashed records; stats count only tool-call replies",
                              ok, s))

    def test_u10_network_policy(self):
        p = NetworkPolicy([])
        p.allowed = {("127.0.0.1", 11434)}
        ok = p.decide(("127.0.0.1", 11434)) and not p.decide(("127.0.0.1", 80)) and not p.decide(("8.8.8.8", 443))
        self.assertTrue(check("U10", "network allow-list admits only the model endpoint", ok))

    def test_u11_identity_probes(self):
        tags = {"models": [{"name": "gemma4:12b", "digest": "a" * 64, "details": {"quantization_level": "Q4_K_M"}}]}

        def fetch(url):
            if url.endswith("/api/version"):
                return {"version": "0.9.9"}
            if url.endswith("/api/tags"):
                return tags
            if url.endswith("/api/ps"):
                return {"models": [{"name": "gemma4:12b", "context_length": 65536}]}
            raise OSError("no")
        ident = endpoint_identity("http://h:11434/v1", "gemma4:12b", fetch)
        ctx = served_context("http://h:11434/v1", "gemma4:12b", fetch)
        miss = endpoint_identity("http://h:11434/v1", "other:1b", fetch)
        err = served_context("http://h:11434/v1", "gemma4:12b", lambda u: (_ for _ in ()).throw(OSError("down")))
        ok = (ident["digest"] == "a" * 64 and ident["ollama_version"] == "0.9.9" and ctx["context_length"] == 65536
              and not miss["model_present"] and err["context_length"] is None and "error" in err)
        self.assertTrue(check("U11", "Ollama identity/digest and served context are read from the server, never assumed", ok))


class State(unittest.TestCase):
    def _state(self, d, mode="offline-validation", sha="c1"):
        return GT.PilotState(Path(d) / "s.json", mode, sha)

    def test_u12_state_machine(self):
        with tempfile.TemporaryDirectory() as d:
            s = self._state(d)
            seq = []
            try:
                s.check_runnable("G1")
            except GT.GateBlocked:
                seq.append("G1-blocked-before-G0")
            s.record("G0", "PASS", "r", "x", 1)
            s.check_runnable("G1")
            seq.append(s.next_allowed())
            try:
                s.check_runnable("G0")
            except GT.GateBlocked:
                seq.append("G0-not-rerun")
            for g in ("G1", "G2", "G3", "G4"):
                s.record(g, "PASS", "r", "x", 1)
            s.record("G5", "PARTIAL", "r", "x", 1)
            s.check_runnable("G6")
            seq.append(s.next_allowed())
            s.record("G6", "PASS", "r", "x", 1)
            s.record("G7", "PASS", "r", "x", 1)
            s.record("G8", "PASS", "r", "x", 1)
            seq.append(s.next_allowed())
            seq.append(s.overall())
            try:
                s.check_runnable("G9")
            except GT.GateBlocked:
                seq.append("G9-refused")
            for mode, sha, tag in (("university-pilot", "c1", "mode-mismatch"), ("offline-validation", "c2", "config-changed")):
                try:
                    self._state(d, mode, sha)
                except GT.GateBlocked:
                    seq.append(tag)
        with tempfile.TemporaryDirectory() as d:
            s = self._state(d)
            s.record("G0", "PASS", "r", "x", 1)
            s.record("G1", "FAIL", "r", "x", 1)
            for g in ("G1", "G2"):
                try:
                    s.check_runnable(g)
                except GT.GateBlocked:
                    seq.append(f"{g}-blocked-after-fail")
            seq.append(s.next_allowed())
            seq.append(s.overall())
        want = ["G1-blocked-before-G0", "G1", "G0-not-rerun", "G6", None, "PARTIAL", "G9-refused", "mode-mismatch",
                "config-changed", "G1-blocked-after-fail", "G2-blocked-after-fail", None, "FAIL"]
        self.assertTrue(check("U12", "gate order enforced; mandatory failure stops the run; no progression beyond G8; "
                                     "state bound to mode and config", seq == want, seq))


def _row(i, cls="valid_tool_call", tool="skills_list", exp="skills_list"):
    return {"probe_id": f"P{i}", "expected_tool": exp, "first_classification": [{"class": cls, "tool": tool}]}


def _res(eid, reason, *, env_success=None, valid=5, total=5, stamps=None, contract=(), task=None):
    infra = reason in GT.INFRA_OUTCOMES
    return {"episode_id": eid, "task_id": task or f"t-{eid}", "virtual_time": "2026-01-02T00:00:00+00:00",
            "verified_outcome": {"termination_reason": reason, "outcome_valid": not infra, "env_reported_success": env_success,
                                 "success": reason == "env_success" and env_success is True},
            "model_call_stats": {"tool_calls_total": total, "tool_calls_valid": valid, "auxiliary_calls": 0},
            "skill_activity_changes": stamps or {}, "request_contract": {"violations": list(contract)},
            "skills_viewed": [], "skills_listed": None, "env_task_id": "x", "identities": {}}


class Criteria(unittest.TestCase):
    def test_u13_g2(self):
        def run(n_valid, **kw):
            rows = [_row(i) for i in range(n_valid)] + [_row(i, "text_only", None) for i in range(n_valid, 20)]
            return GT.eval_g2(rows, **kw)["verdict"]
        wrong_tool = GT.eval_g2([_row(i, tool="skill_view") for i in range(20)])["probes_passed"]
        low_ctx = GT.eval_g2([_row(i) for i in range(20)], served_ctx={"required": True, "context_length": 32768})["verdict"]
        unk_ctx = GT.eval_g2([_row(i) for i in range(20)], served_ctx={"required": True, "context_length": None})["verdict"]
        contract = GT.eval_g2([_row(i) for i in range(20)], contract_violations=["x"])["verdict"]
        cp = GT.clopper_pearson(18, 20)
        got = [run(20), run(18), run(17), run(15), run(14), wrong_tool, low_ctx, unk_ctx, contract,
               round(cp[0], 2), round(cp[1], 2)]
        self.assertTrue(check("U13", "G2 thresholds 18/15 (unchanged), wrong-tool calls fail a probe, served context and "
                                     "request contract can block", got == ["PASS", "PASS", "PARTIAL", "PARTIAL", "FAIL", 0,
                                                                          "FAIL", "FAIL", "FAIL", 0.68, 0.99], got))

    def test_u14_g4(self):
        vt = "2026-01-02T00:00:00+00:00"
        base = [_res("e1", "env_success", env_success=True), _res("e2", "action_limit", env_success=False),
                _res("e3", "agent_ended_incomplete"), _res("e4", "model_transport_error", valid=2, total=2),
                _res("e5", "env_failure", env_success=False), _res("e6", "env_success", env_success=True,
                                                                   stamps={"s": {"last_viewed_at": [None, vt]}})]
        r = GT.eval_g4(base)
        two_infra = GT.eval_g4(base[:4] + [_res("e5", "environment_error"), base[5]])
        low_rate = GT.eval_g4([_res(f"e{i}", "env_success", env_success=True, valid=8, total=9) for i in range(6)])
        exact = GT.eval_g4([_res(f"e{i}", "env_success", env_success=True, valid=9, total=10) for i in range(6)])
        fake_success = GT.eval_g4(base[:5] + [dict(_res("e6", "agent_ended_incomplete"),
                                                   verified_outcome={"termination_reason": "agent_ended_incomplete",
                                                                     "outcome_valid": True, "env_reported_success": None,
                                                                     "success": True})])
        real_clock = GT.eval_g4(base[:5] + [_res("e6", "env_success", env_success=True,
                                                 stamps={"s": {"last_viewed_at": [None, "2026-11-15T10:00:00+00:00"]}})])
        dup = GT.eval_g4([_res(f"e{i}", "env_success", env_success=True, task="same") for i in range(6)])
        got = [r["verdict"], r["clean_episodes"], r["task_success_recorded_not_a_criterion"], two_infra["verdict"],
               low_rate["verdict"], exact["verdict"], fake_success["verdict"], real_clock["verdict"], dup["verdict"]]
        self.assertTrue(check("U14", "G4: infrastructure failures are not task failures; incomplete is never success; success "
                                     "only from the environment; 90% rate boundary; virtual stamps; unique task ids",
                              got == ["PASS", 5, 2, "FAIL", "FAIL", "PASS", "FAIL", "FAIL", "FAIL"], got))

    def test_u15_g6(self):
        t = [{"episode_id": f"e{i}", "wall_seconds": w, "call_seconds": [1.0, 2.0], "tokens": {"prompt": 10, "completion": 2}}
             for i, w in enumerate([100, 120, 140, 160, 180, 400])]
        r = GT.eval_g6(t, {"a": [["x", "y"], ["x", "y"]], "b": [["x"], ["z"]]}, timing_source="unit-test")
        miss = GT.eval_g6(t[:5] + [{"episode_id": "e5", "wall_seconds": None}], {"a": [[], []]}, timing_source="u")
        ok = (r["verdict"] == "PASS" and r["episode_seconds"]["median"] == 150.0 and r["episode_seconds"]["max"] == 400
              and r["seed_agreement"]["a"]["identical_action_sequences"] and not r["seed_agreement"]["b"]["identical_action_sequences"]
              and r["timing_source"] == "unit-test" and miss["verdict"] == "FAIL")
        self.assertTrue(check("U15", "G6 runtime statistics come only from recorded measurements; missing ones fail", ok, r))

    def test_u16_17_g7_g8(self):
        good = {"episode_id": "g7-01", "expected_kill_code": 86, "kill_exit_code": 86, "result_after_kill": False,
                "incomplete_after_kill": ["g7-01"], "resume_exit_code": 0, "complete_after_resume": ["g7-01"],
                "attempts_after_resume": 2, "task_ids": ["a1", "a2"], "env_episode_dirs_after_resume": 2,
                "rerun_exit_code": 0, "result_sha_stable": True, "attempts_after_rerun": 2, "killed_attempt_result": None}
        bad = dict(good, result_after_kill=True, killed_attempt_result="PRESENT")
        g8_ok = GT.eval_g8({"r": {"a": [1, 2]}}, {"r": {"a": [1, 2]}}, [], False)
        g8_bad = GT.eval_g8({"r": {"a": [1, 2]}}, {"r": {"a": [1, 3]}}, [], False)
        g8_int = GT.eval_g8({}, {}, ["/rq1/live/rq2-file"], False)
        got = [GT.eval_g7(good)["verdict"], GT.eval_g7(bad)["verdict"], g8_ok["verdict"], g8_bad["verdict"], g8_int["verdict"]]
        self.assertTrue(check("U16", "G7 kill/resume criteria and G8 RQ1 fingerprint/intrusion criteria",
                              got == ["PASS", "FAIL", "PASS", "FAIL", "FAIL"], got))

    def test_u20_g3(self):
        res = {"verified_outcome": {"done": True, "termination_reason": "action_limit", "outcome_valid": True,
                                    "action_count": 4, "success": False, "env_reported_success": False},
               "env_actions": [{"action": "x", "action_valid": False, "observation": "Nothing happens."},
                               {"action": "look", "action_valid": True, "observation": "You see"}]}
        events = [{"event": "env_start", "payload": {"response": {"observation": "o", "admissible_actions": ["look"]}}}]
        ok_v = GT.eval_g3(res, events, 4)["verdict"]
        claimed = json.loads(json.dumps(res))
        claimed["verified_outcome"]["success"] = True
        bad_v = GT.eval_g3(claimed, events, 4)["verdict"]
        over = json.loads(json.dumps(res))
        over["verified_outcome"]["action_count"] = 5
        self.assertTrue(check("U20", "G3: budget, invalid-action and terminal checks; success must come from the environment",
                              [ok_v, bad_v, GT.eval_g3(over, events, 4)["verdict"]] == ["PASS", "FAIL", "FAIL"]))


class ProbesAndMocks(unittest.TestCase):
    def test_u18_probes(self):
        slugs = [f"rq1-{i:016x}" for i in range(50)]
        p = PR.build_probes(slugs)
        kinds = [x["kind"] for x in p]
        diag = PR.argument_diagnostic(p[6], {"tool_calls": [{"arguments_raw": json.dumps({"name": p[6]["expected_args"]["name"]})}]}, None)
        ok = (len(p) == 20 and kinds.count("list") == 6 and kinds.count("view") == 7 and kinds.count("step") == 7
              and len({x["prompt"] for x in p}) == 20 and {x["expected_tool"] for x in p} == {"skills_list", "skill_view", "alfworld_step"}
              and diag["arguments_as_intended"])
        self.assertTrue(check("U18", "20 fixed probes (6 list / 7 view / 7 step), unique prompts, expected tools", ok))

    def test_u19_mock_policies(self):
        user = {"role": "user", "content": "ALFWorld episode 0f0e0d0c-aaaa-bbbb-cccc-000000000001.\nAdmissible actions: look, go to countertop 1"}
        pol = MK.ReactiveALFWorld(prefer=["go to countertop 1"], faults={4: "malformed_json", 5: "transport_error"})
        seq = []
        msgs = [user]
        for n in range(1, 4):
            r = pol({"messages": msgs}, n)
            seq.append(r.choices[0].message.tool_calls[0].function.name + ":" +
                       json.loads(r.choices[0].message.tool_calls[0].function.arguments).get("action", "-"))
        r4 = pol({"messages": msgs}, 4)
        try:
            pol({"messages": msgs}, 5)
            raised = False
        except MK.MockConnectionError:
            raised = True
        cls = classify_error(MK.MockConnectionError("x"))["kind"]
        ok = (seq == ["alfworld_status:-", "alfworld_step:fly to the moon", "alfworld_step:go to countertop 1"]
              and r4.choices[0].message.tool_calls[0].function.arguments.endswith(": ") and raised and cls == "connection")
        self.assertTrue(check("U19", "offline mock policies are deterministic and inject the planned faults", ok, seq))


if __name__ == "__main__":
    unittest.main()
