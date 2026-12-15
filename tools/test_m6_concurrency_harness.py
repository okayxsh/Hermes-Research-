"""Unit tests for the PURE checks of m6_concurrency_harness (no GPU, no Hermes, no network). The real path is not tested here.
Run: py -3.14 -B -m unittest test_m6_concurrency_harness   (from tools/)"""
import unittest

import m6_concurrency_harness as H

D = "a" * 64
U0, U1, RQ1 = "GPU-0", "GPU-1", "GPU-R"
PS = {"context_length": 65536, "size": 100, "size_vram": 100, "digest": D}


def rec(w, u, task="valid_seen:t1", **k):
    r = {"worker": w, "gpu_uuid": u, "task": task, "episode_id": f"run-{w}:m6c-01", "ps": dict(PS), "guard_errors": [],
         "model_label": f"ollama:x (approved digest {D}; worker {w} GPU {u})", "canary": {"nonce": f"CANARY-{w}-1", "reply": f"CANARY-{w}-1"}}
    r.update(k)
    return r


class Pure(unittest.TestCase):
    def test_rotate(self):
        self.assertEqual(H.rotate([1, 2, 3, 4], 1), [2, 3, 4, 1])
        self.assertEqual(H.rotate([1, 2, 3], 3), [1, 2, 3])

    def test_nonce_unique_and_tagged(self):
        a, b = H.make_nonce("g0"), H.make_nonce("g0")
        self.assertNotEqual(a, b)
        self.assertTrue(a.startswith("CANARY-g0-"))

    def test_placement(self):
        self.assertEqual(H.check_placement([rec("g0", U0)], D), [])
        bad = [rec("g0", U0, ps={**PS, "context_length": 32768}), rec("g1", U1, ps={**PS, "size_vram": 60}),
               rec("g0", U0, ps={**PS, "digest": "b" * 64}), rec("g1", U1, guard_errors=["x"]),
               rec("g1", U1, model_label="ollama:x (worker g1 GPU GPU-0)")]
        self.assertEqual(len(H.check_placement(bad, D)), 5)

    def test_canary(self):
        a, b = rec("g0", U0), rec("g1", U1)
        self.assertEqual(H.check_canary([a, b]), [])
        b["canary"]["reply"] = "CANARY-g1-1 CANARY-g0-1"
        out = H.check_canary([a, b])
        self.assertTrue(any("CROSS-TALK" in x for x in out))
        a["canary"]["reply"] = "something else"
        self.assertTrue(any("lacks its own nonce" in x for x in H.check_canary([a, b])))
        self.assertTrue(any("no canary" in x for x in H.check_canary([rec("g0", U0, canary=None)])))

    def test_isolation_scan(self):
        ident = {"g0": ["http://127.0.0.1:11601/v1", U0], "g1": ["http://127.0.0.1:11602/v1", U1]}
        ok = {"g0": [("a.json", "uses http://127.0.0.1:11601/v1 on GPU-0")], "g1": [("b.json", "http://127.0.0.1:11602/v1")]}
        self.assertEqual(H.check_isolation(ok, ident), [])
        leak = {"g0": [("a.json", "oops http://127.0.0.1:11602/v1")], "g1": []}
        self.assertEqual(len(H.check_isolation(leak, ident)), 1)

    def test_unique_episode_ids(self):
        a, b = rec("g0", U0), rec("g1", U1, episode_id="run-g0:m6c-01")
        self.assertEqual(len(H.check_unique([a, b])), 1)
        self.assertEqual(H.check_unique([rec("g0", U0), rec("g1", U1)]), [])

    def test_samples(self):
        gp = {U0: {"used": 20000, "total": 49000}, U1: {"used": 20000, "total": 49000}, RQ1: {"used": 30000, "total": 49000}}
        s = {"gpus": gp, "apps": [{"pid": 10, "gpu_uuid": U0}, {"pid": 11, "gpu_uuid": U1}], "families": {"g0": [10], "g1": [11]}}
        base = {RQ1: 30000}
        self.assertEqual(H.check_samples([s], {"g0": U0, "g1": U1}, [RQ1], base), [])
        foreign = {**s, "apps": s["apps"] + [{"pid": 99, "gpu_uuid": U0}]}
        self.assertEqual(len(H.check_samples([foreign], {"g0": U0, "g1": U1}, [RQ1], base)), 1)
        onrq1 = {**s, "apps": s["apps"] + [{"pid": 11, "gpu_uuid": RQ1}]}
        self.assertTrue(any("RQ1 GPU" in x for x in H.check_samples([onrq1], {"g0": U0, "g1": U1}, [RQ1], base)))
        moved = {**s, "gpus": {**gp, RQ1: {"used": 31000, "total": 49000}}}
        self.assertTrue(any("memory moved 1000" in x for x in H.check_samples([moved], {"g0": U0, "g1": U1}, [RQ1], base)))
        tight = {**s, "gpus": {**gp, U0: {"used": 46000, "total": 49000}}}
        self.assertTrue(any("free VRAM" in x for x in H.check_samples([tight], {"g0": U0, "g1": U1}, [RQ1], base)))

    def test_stop_reasons(self):
        ok = {"g0": {"infra": 1, "current_started": 1000.0}}
        self.assertEqual(H.stop_reasons(ok, 1500.0, 1000.0), [])
        self.assertTrue(any("over 900" in x for x in H.stop_reasons(ok, 1901.0, 1000.0)))
        self.assertTrue(any("infrastructure" in x for x in H.stop_reasons({"g0": {"infra": 2}}, 1.0, 0.0)))
        self.assertTrue(any("4 hours" in x for x in H.stop_reasons({}, 15001.0, 0.0)))
        self.assertTrue(any("valid_unseen" in x for x in H.stop_reasons({"g0": {"valid_unseen": True}}, 1.0, 0.0)))
        self.assertTrue(any("violation" in x for x in H.stop_reasons({"g0": {"violation": True}}, 1.0, 0.0)))

    def test_contention_known_answer(self):
        s = {1: {"a": [100.0], "b": [200.0]}, 2: {"a": [120.0, 120.0], "b": [240.0]}}
        c = H.contention(s, 2)
        self.assertAlmostEqual(c["c"], 1.2)
        self.assertEqual(c["tasks"], 2)
        self.assertLessEqual(c["ci95"][0], 1.2 + 1e-9)
        self.assertGreaterEqual(c["ci95"][1], 1.2 - 1e-9)
        self.assertIsNone(H.contention({1: {"a": [1.0]}, 2: {}}, 2)["c"])

    def test_marginal_rule(self):
        self.assertTrue(H.marginal_ok(1.0, 1, 1.2, 2))            # 2/1.2 - 1 = 0.667
        self.assertFalse(H.marginal_ok(1.2, 2, 2.6, 3))           # 3/2.6 - 2/1.2 < 0.25

    def test_verdict_pass_and_fail(self):
        st = {"records": [rec("g0", U0), rec("g1", U1)], "approved_digest": D, "assigned": {"g0": U0, "g1": U1}, "infra": {"g0": 0, "g1": 0}}
        self.assertTrue(H.verdict(st)["pass"])
        st["records"][1]["canary"]["reply"] = "CANARY-g0-1"
        self.assertFalse(H.verdict(st)["pass"])
        self.assertTrue(H.verdict(st)["manual"])

    def test_cli_help_and_no_gpu_import_at_load(self):
        with self.assertRaises(SystemExit):
            H.main(["--help"])


if __name__ == "__main__":
    unittest.main()
