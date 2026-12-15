"""M7B pure tests (NO Hermes import): scheduling, pools, stream-guard rules, checkpoint chain, attempts, configuration.
SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE."""
import copy, json, os, tempfile, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from streams import schedule as SC
from streams import stream_guard as G
from streams.checkpoints import AttemptLog, CheckpointError, CheckpointStore

WS = Path(os.environ["RQ2_WS"])
RESULTS = []
BASE = json.loads((WS / "scripts/m7b/configs/stream.PROPOSED.json").read_text(encoding="utf-8"))
EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)


def check(tid, desc, ok, detail=None, kind="pure"):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail, "kind": kind})
    return ok


def raises(fn, exc=Exception):
    try:
        fn()
    except exc:
        return True
    return False


def cfg(**ch):
    d = copy.deepcopy(BASE)
    d.update(ch)
    return d


class Config(unittest.TestCase):
    def test_q01_config_fail_closed(self):
        w = dict(BASE["family_weights"])
        bad = {"unknown_key": cfg(lambda_=1), "status": cfg(status="FROZEN"), "designation": cfg(designation="real"),
               "experimental_unapproved": cfg(designation="experimental"),
               "experimental_synthetic_pool": cfg(designation="experimental", status="APPROVED", approvals=["A-1"]),
               "file_pool_under_synthetic": cfg(task_pool={"kind": "file", "path": "x.json"}),
               "oracle_in_experiment": cfg(designation="experimental", status="APPROVED", approvals=["A-1"],
                                           task_pool={"kind": "file", "path": "x.json"}),
               "naive_epoch": cfg(epoch="2026-01-01T00:00:00"), "zero_horizon": cfg(horizon_days=0),
               "rate": cfg(arrival_rate_per_day=0), "bool_rate": cfg(arrival_rate_per_day=True),
               "missing_family": cfg(family_weights={k: v for k, v in w.items() if k != "look_at_object"}),
               "negative_weight": cfg(family_weights={**w, "look_at_object": -1}), "zero_replicates": cfg(replicates=0),
               "mode": cfg(episode={"mode": "gpu", "selection_policy": "none"}),
               "first_n_without_n": cfg(episode={"mode": "native-tools", "selection_policy": "family-oracle-first-n"})}
        got = {k: raises(lambda v=v: SC.StreamConfig(v), SC.ScheduleError) for k, v in bad.items()}
        c = SC.StreamConfig(BASE)
        ok = all(got.values()) and c.status == "PROPOSED" and c.horizon_days == 90 and c.interval == 7 and c.replicates == 3
        self.assertTrue(check("Q01", "stream configuration fails closed (unknown keys/status/designation, experimental "
                                     "without approvals, synthetic pool or oracle policy in experiments, real pool under "
                                     "synthetic, naive epoch, bad horizon/rate/weights/replicates/mode); the shipped 90 d / "
                                     "weekly / 3-replicate values load only as PROPOSED", ok, got))

    def test_q02_schedule_determinism(self):
        c = SC.StreamConfig(BASE)
        pool = SC.build_task_pool(c, WS)
        a, b = SC.make_schedule(c, 0, pool), SC.make_schedule(c, 0, pool)
        r1 = SC.make_schedule(c, 1, pool)
        c2 = SC.StreamConfig(cfg(arrival_rate_per_day=1.5))
        ev = a["events"]
        keys = [(e["virtual_seconds"], 0 if e["kind"] == "task" else 1) for e in ev]
        passes = [e for e in ev if e["kind"] == "pass"]
        tasks = [e for e in ev if e["kind"] == "task"]
        ok = (a == b and a["schedule_sha256"] == b["schedule_sha256"] and r1["schedule_sha256"] != a["schedule_sha256"]
              and a["stream_id"] != r1["stream_id"] and c2.stream_id(0) != c.stream_id(0) and keys == sorted(keys)
              and [e["event_id"] for e in ev] == [f"e{i:05d}" for i in range(1, len(ev) + 1)]
              and [p["virtual_seconds"] for p in passes] == [k * 7 * 86400 for k in range(1, 13)]
              and len({t["task_id"] for t in tasks}) == len(tasks) and all(t["task_id"].startswith(f"synthetic-s:{t['family']}/") for t in tasks)
              and 60 <= len(tasks) <= 125 and all(0 <= e["virtual_seconds"] <= 90 * 86400 for e in ev)
              and raises(lambda: c.stream_id(3), SC.ScheduleError))
        self.assertTrue(check("Q02", "schedules are deterministic per (config, replicate), differ across replicates and configs, "
                                     "sorted by (virtual time, tasks-before-pass), with sequential event ids, weekly passes "
                                     "(days 7..84), tasks drawn without replacement and replicate ids bounded", ok,
                              SC.schedule_summary(a)))

    def test_q03_pool_disjointness(self):
        c = SC.StreamConfig(BASE)
        pool = SC.build_task_pool(c, WS)
        forb = SC._forbidden_ids(WS)
        with tempfile.TemporaryDirectory(dir=WS / "runtime") as d:
            p = Path(d) / "pool.json"
            v_id = json.loads((WS / "results/m5a/task-pool-analysis.json").read_text(encoding="utf-8"))["pools"]["skill_value"]["task_ids"][0]
            p.write_text(json.dumps({"task_ids": ["train:pick_and_place_simple-X-None-Y-1/trial_T1", v_id]}), encoding="utf-8")
            rel = str(p.relative_to(WS)).replace("\\", "/")
            eng = SC.StreamConfig(cfg(designation="engineering", task_pool={"kind": "file", "path": rel}))
            wrong_hash = raises(lambda: SC.build_task_pool(eng, WS), SC.ScheduleError)
        ok = (pool["kind"] == "synthetic" and all(len(v) == 400 for v in pool["families"].values())
              and not set(t for v in pool["families"].values() for t in v) & forb and len(forb) >= 6 + 134 + 94 + 40 + 240
              and wrong_hash)
        self.assertTrue(check("Q03", "task pools are checked disjoint from P, V, H, RQ1's valid_unseen tasks and RQ1's 240 "
                                     "acquisition tasks; a real pool file must reproduce the recorded S id-list hash", ok,
                              {"forbidden_ids": len(forb), "pool_sha256": pool["pool_sha256"][:16]}))


def rec(**k):
    r = {"created_by": "agent", "created_at": "2026-01-01T00:00:00+00:00", "state": "active", "pinned": False,
         "use_count": 0, "view_count": 0, "patch_count": 0, "last_used_at": None, "last_viewed_at": None,
         "last_patched_at": None, "archived_at": None}
    r.update(k)
    return r


class Guard(unittest.TestCase):
    def test_q04_episode_rules(self):
        t = "2026-01-10T05:00:00+00:00"
        U = {"a": rec(), "b": rec(), "c": rec(state="archived")}
        L = {"a": "live", "b": "live", "c": "archived"}
        good = copy.deepcopy(U)
        good["a"].update(view_count=1, use_count=1, last_viewed_at=t, last_used_at=t)
        e0, tele = G.episode_errors(U, good, L, L, t)
        cases = {}
        for name, f in {"counter_decrease": lambda u: u["a"].update(view_count=-1),
                        "wrong_stamp": lambda u: u["a"].update(view_count=1, last_viewed_at="2026-01-09T00:00:00+00:00"),
                        "other_field": lambda u: u["a"].update(pinned=True),
                        "state_change": lambda u: u["b"].update(state="stale"),
                        "archived_telemetry": lambda u: u["c"].update(view_count=1, last_viewed_at=t),
                        "record_added": lambda u: u.update(d=rec()),
                        "record_removed": lambda u: u.pop("b")}.items():
            u = copy.deepcopy(U)
            f(u)
            cases[name] = bool(G.episode_errors(U, u, L, L, t)[0])
        cases["layout_change"] = bool(G.episode_errors(U, U, L, {**L, "a": "archived"}, t)[0])
        ok = e0 == [] and len(tele) == 4 and all(cases.values())
        self.assertTrue(check("Q04", "stream guard (episodes): only view/use counter increases and stamps at the episode's "
                                     "virtual time on LIVE skills are allowed; decreases, wrong stamps, other fields, state "
                                     "changes, archived-skill telemetry, added/removed records and layout changes are violations",
                              ok, cases))

    def test_q05_pass_rules_and_reference(self):
        now = EPOCH + timedelta(days=35)
        U = {"old": rec(), "viewed": rec(use_count=1, view_count=1, last_used_at=(EPOCH + timedelta(days=20)).isoformat(),
                                        last_viewed_at=(EPOCH + timedelta(days=20)).isoformat()), "pin": rec(pinned=True)}
        L = {k: "live" for k in U}
        ok_u = copy.deepcopy(U)
        ok_u["old"].update(state="archived", archived_at=now.isoformat())
        ok_u["viewed"].update(state="stale")
        ok_l = {**L, "old": "archived"}
        e, trans, moves, ref = G.pass_errors(U, ok_u, L, ok_l, now)
        bad = {}
        u = copy.deepcopy(ok_u)
        u["pin"].update(state="archived", archived_at=now.isoformat())
        bad["archived_pinned_skill"] = bool(G.pass_errors(U, u, L, {**ok_l, "pin": "archived"}, now)[0])
        bad["moved_without_state"] = bool(G.pass_errors(U, ok_u, L, {**ok_l, "viewed": "archived"}, now)[0])
        bad["state_without_move"] = bool(G.pass_errors(U, ok_u, L, L, now)[0])
        u = copy.deepcopy(ok_u)
        u["viewed"].update(view_count=5)
        bad["counter_change_in_pass"] = bool(G.pass_errors(U, u, L, ok_l, now)[0])
        u = copy.deepcopy(ok_u)
        u["viewed"]["state"] = "active"
        bad["missed_transition_vs_reference"] = bool(G.pass_errors(U, u, L, ok_l, now)[0])
        u = copy.deepcopy(ok_u)
        u["old"]["archived_at"] = "2026-03-01T00:00:00+00:00"
        bad["wrong_archived_at"] = bool(G.pass_errors(U, u, L, ok_l, now)[0])
        ok = e == [] and trans == [("old", "active", "archived"), ("viewed", "active", "stale")] and trans == ref and all(bad.values())
        self.assertTrue(check("Q05", "stream guard (passes): only state (+archived_at = pass time) may change; directory moves "
                                     "must match archival; every transition must equal the independent M3 reference policy "
                                     "(pinned skills never change)", ok, {"transitions": trans, "violations": bad}))


class Checkpoints(unittest.TestCase):
    def test_q06_chain_attempts(self):
        with tempfile.TemporaryDirectory(dir=WS / "runtime") as d:
            st = CheckpointStore(Path(d))
            for i in range(3):
                st.commit({"kind": "task", "event_index": i})
            chain = st.load_chain()
            p1 = st.dir / "ckpt-000001.json"
            orig = p1.read_bytes()
            p1.write_bytes(orig.replace(b'"event_index": 1', b'"event_index": 9'))
            tampered = raises(st.load_chain, CheckpointError)
            p1.write_bytes(orig)

            def boom():
                raise RuntimeError("crash between file and pointer")
            crashed = raises(lambda: st.commit({"kind": "task", "event_index": 3}, fail_between=boom), RuntimeError)
            orphan_seen = st.orphans() == ["ckpt-000003.json"] and len(st.load_chain()) == 3
            refuse_commit_with_orphan = raises(lambda: st.commit({"kind": "x"}), CheckpointError)
            q = st.quarantine_orphans()
            after = st.commit({"kind": "task", "event_index": 3})
            ptr = st.dir / "COMMITTED"
            pb = ptr.read_bytes()
            ptr.write_bytes(b'{"index": 9, "sha256": "x"}')
            bad_ptr = raises(st.load_chain, CheckpointError)
            ptr.write_bytes(pb)
            log = AttemptLog(Path(d), "st-x-r0")
            a1 = log.start("e00001", {})
            a2 = log.start("e00001", {})
            unfinished = log.unfinished()
            log.finish(a1, "aborted", {})
            log.finish(a2, "completed", {})
            ok = (len(chain) == 3 and tampered and crashed and orphan_seen and refuse_commit_with_orphan and q == ["ckpt-000003.json"]
                  and after["index"] == 3 and len(st.load_chain()) == 4 and bad_ptr and a1 == "st-x-r0:e00001:a1"
                  and a2 == "st-x-r0:e00001:a2" and unfinished == [a1, a2] and log.unfinished() == []
                  and log.summary() == {"started": 2, "completed": 1, "aborted": 1, "violation": 0})
        self.assertTrue(check("Q06", "checkpoints: tampered files and bad pointers break the verified hash chain; a crash between "
                                     "file and pointer leaves an uncommitted orphan (never trusted, quarantined before the next "
                                     "commit); attempt ids are globally unique and interrupted attempts stay recorded", ok))

    def test_q07_package_identity(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("m7b_pkg", WS / "scripts/m7b/build_package_manifest.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        man = json.loads((WS / "manifests/M7B_PACKAGE.json").read_text(encoding="utf-8"))
        cur = mod.current()
        from pilot import code_identity as CI
        ok = (cur == {"files": man["files"], "identity_sha256": man["identity_sha256"]}
              and CI.compare(CI.current_identity(WS), CI.load_manifest(WS)) == []
              and man["m7a_package_identity_sha256"] == json.loads((WS / "manifests/M7A_PACKAGE.json").read_text(encoding="utf-8"))["identity_sha256"])
        self.assertTrue(check("Q07", "M7B package manifest matches the stream engine, tests, scripts and PROPOSED config; the "
                                     "pilot and M7A packages are unchanged and still verify", ok, {"m7b_identity": cur["identity_sha256"]}))


if __name__ == "__main__":
    unittest.main()
