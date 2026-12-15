"""M7B tests with GENUINE Hermes 0.22.5 (commit zip; no model, no network): native skills_list / skill_view telemetry,
native curator passes (apply_automatic_transitions) under the bound virtual clock, M7A native state construction, and
one genuine AIAgent stream (scripted fake model + FakeALFWorld fixture) in a separate worker process.
SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE.
Run: scripts/m7b/run_tests.py <out> --hermes test_m7b_native"""
import copy, hashlib, json, os, subprocess, sys, unittest
from datetime import datetime
from pathlib import Path

from corpus import library_state as LS
from corpus.condition_builder import NativeHermes, StateBuilder
from streams import stream_guard as G
from streams.episodes import InjectedInterruption
from streams.schedule import StreamConfig
from streams.stream_runner import FAIL_POINTS, StreamError, StreamRunner

WS = Path(os.environ["RQ2_WS"])
RT = Path(os.environ["RQ2_M7B_RUNTIME"])
OUT = Path(os.environ["RQ2_M7B_OUT"])
ORIG_HERMES = Path(os.environ["RQ2_ORIG_HOME"]) / ".hermes"
RESULTS = []
CORPUS = LS.Corpus.load(WS)
SCFG_PATH = "scripts/m7a/configs/library-state.PROPOSED.json"
SCFG_D = json.loads((WS / SCFG_PATH).read_text(encoding="utf-8"))
SCFG = LS.StateConfig.from_dict(SCFG_D, CORPUS)
PROT = sorted([CORPUS.members("heat_and_place")[0], CORPUS.members("look_at_object")[0]])
SCFG_P = LS.StateConfig.from_dict({**SCFG_D, "protected": PROT}, CORPUS)
N = NativeHermes()
M = StateBuilder(WS, RT / "m7a-engine", CORPUS, SCFG, N)
MP = StateBuilder(WS, RT / "m7a-engine-protected", CORPUS, SCFG_P, N)
FULL = M.build(LS.plan_full(CORPUS, SCFG))
FULL_U = M.store.load(FULL["state_id"])[1]
FULLP = MP.build(LS.plan_full(CORPUS, SCFG_P))
FULLP_U = MP.store.load(FULLP["state_id"])[1]
BASE = json.loads((WS / "scripts/m7b/configs/stream.PROPOSED.json").read_text(encoding="utf-8"))
UNIFORM = {f: 1 for f in BASE["family_weights"]}


def conf(**ch):
    d = copy.deepcopy(BASE)
    d.update({"task_pool": {"kind": "synthetic", "per_family": 100}})
    d.update(ch)
    return d


CFG_X = conf(horizon_days=50, arrival_rate_per_day=0.6)     # 50 d: passes on days 42/49 can reactivate day-35 stale skills
CFG_Z = conf(horizon_days=35, arrival_rate_per_day=1.0, family_weights=UNIFORM, replicates=1,
             episode={"mode": "native-tools", "selection_policy": "family-oracle-all"})
CFG_F = conf(horizon_days=35, arrival_rate_per_day=0.3, replicates=1, episode={"mode": "native-tools", "selection_policy": "none"})
CFG_MUT = conf(horizon_days=10, arrival_rate_per_day=1.0, replicates=2)
CFG_A = conf(horizon_days=15, arrival_rate_per_day=0.4, replicates=1,
             episode={"mode": "agent-scripted", "selection_policy": "family-oracle-first-n", "n": 1})
S = {}


def check(tid, desc, ok, detail=None, kind="native-hermes"):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail, "kind": kind})
    return ok


def runner(d, r, root, full=None, full_u=None):
    return StreamRunner(WS, root, CORPUS, StreamConfig(d), r, N, full or FULL, full_u or FULL_U)


def chain_of(rn):
    from streams.checkpoints import CheckpointStore
    return CheckpointStore(rn.dir).load_chain()


def tree_hash(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file():
            h.update(p.relative_to(root).as_posix().encode() + b"\0" + hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def write_cfg(name, d):
    p = RT / "configs" / f"{name}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d), encoding="utf-8")
    return str(p.relative_to(WS)).replace("\\", "/")


def cli(cfg_rel, r, root_rel, store, state_id, state_cfg):
    cmd = [sys.executable, "-E", "-B", str(WS / "scripts/m7b/run_stream.py"), "--config", cfg_rel, "--replicate", str(r),
           "--run-root", root_rel, "--root-store", store, "--root-state-id", state_id, "--state-config", state_cfg]
    p = subprocess.run(cmd, capture_output=True, text=True, cwd=str(WS), timeout=1500,
                       creationflags=0x00000040 if os.name == "nt" else 0)
    lines = [l for l in p.stdout.splitlines() if l.startswith("{")]
    return p.returncode, (json.loads(lines[-1]) if lines else None), p.stderr[-1500:]


def rel(p: Path) -> str:
    return str(p.relative_to(WS)).replace("\\", "/")


class Streams(unittest.TestCase):
    def test_s01_reference_stream(self):
        rn = runner(CFG_X, 0, RT / "streams-ref")
        out = rn.run()
        ch = chain_of(rn)
        rec = out["terminal"]["record"]
        S.update(ref=rn, ref_out=out, ref_chain=ch)
        ev = rn.sched["events"]
        usage = json.loads(rec["usage_json"])
        views, last = {}, {}
        for c in ch:
            if c["kind"] == "task":
                for v in c["episode"]["viewed"]:
                    if v["success"]:
                        views[v["skill"]] = views.get(v["skill"], 0) + 1
                        last[v["skill"]] = c["t"]
        live_before = []
        for a, b in zip(ch, ch[1:]):
            if b["kind"] == "task":
                live_before.append(b["episode"]["discovered"] == sum(1 for l in a["layout"].values() if l == "live"))
        times = {e["virtual_time"] for e in ev}
        pass_times = {e["virtual_time"] for e in ev if e["kind"] == "pass"}
        stamps_ok = all(r.get(k) is None or r[k] in times for r in usage.values() for k in ("last_viewed_at", "last_used_at"))
        arch_ok = all(r.get("archived_at") in pass_times for r in usage.values() if r.get("state") == "archived")
        passes = [c for c in ch if c["kind"] == "pass"]
        ok = (out["status"] == "completed" and [c["event_id"] for c in ch[1:]] == [e["event_id"] for e in ev]
              and [c["event_index"] for c in ch] == list(range(len(ev) + 1))
              and all(usage[s]["view_count"] == views.get(s, 0) and usage[s]["use_count"] == views.get(s, 0) for s in usage)
              and all(usage[s]["last_viewed_at"] == last.get(s) for s in usage) and all(live_before)
              and stamps_ok and arch_ok and out["attempts"] == {"started": len(ev), "completed": len(ev), "aborted": 0, "violation": 0}
              and sum(len(p["archived"]) for p in passes) == len(rec["archived"]) > 0
              and any(p["newly_stale"] for p in passes) and any(p["reactivated"] for p in passes)
              and all(p["reference_parity"] and len(p["filesystem_moves"]) == len(p["archived"]) for p in passes))
        self.assertTrue(check("S01", "reference stream: every scheduled event committed exactly once in order; native telemetry "
                                     "carries forward (terminal view/use counts and last-view stamps equal the committed view "
                                     "events); discovery shrinks as skills are archived; every stamp is a scheduled virtual time "
                                     "and every archived_at a pass time; native passes marked stale, reactivated and archived "
                                     "skills with reference-policy parity and matching directory moves", ok,
                              {"events": len(ev), "archived": len(rec["archived"]),
                               "passes": [[p["t"][:10], len(p["newly_stale"]), len(p["reactivated"]), len(p["archived"])] for p in passes]}))

    def test_s02_crash_recovery(self):
        ref = S["ref"]
        ev = ref.sched["events"]
        tasks, passes = [e for e in ev if e["kind"] == "task"], [e for e in ev if e["kind"] == "pass"]
        plan = sorted([("before-episode", tasks[0]), ("during-episode", tasks[1]), ("after-episode", tasks[2]),
                       ("before-pass", passes[0]), ("during-pass", passes[1]), ("after-pass", passes[2]),
                       ("during-checkpoint-publication", tasks[-3]), ("after-checkpoint", tasks[-2])],
                      key=lambda x: x[1]["event_id"])
        root = RT / "streams-int"
        got, refused_lock = [], None
        for i, (pt, e) in enumerate(plan):
            rn = runner(CFG_X, 0, root)
            if i == 1:
                try:
                    rn.run(recover_lock=False)
                    refused_lock = False
                except StreamError as exc:
                    refused_lock = "locked" in str(exc)
            try:
                rn.run(recover_lock=i > 0, fail={"point": pt, "event_id": e["event_id"]})
                got.append((pt, "NOT INTERRUPTED"))
            except InjectedInterruption:
                got.append((pt, e["event_id"]))
        rn = runner(CFG_X, 0, root)
        out = rn.run(recover_lock=True)
        ch = chain_of(rn)
        S["int_out"] = out
        log_dir = rn.dir / "attempts"
        aborted = sorted(p.name.split(".")[0] for p in log_dir.glob("*.aborted.json"))
        quarantined = list((rn.dir / "checkpoints" / "uncommitted").glob("*"))
        ok = (all(g[1] != "NOT INTERRUPTED" for g in got) and set(p for p, _ in plan) == set(FAIL_POINTS) and refused_lock
              and out["terminal"]["record_sha256"] == S["ref_out"]["terminal"]["record_sha256"]
              and [c["event_id"] for c in ch] == [c["event_id"] for c in S["ref_chain"]]
              and [c["usage_sha256"] for c in ch] == [c["usage_sha256"] for c in S["ref_chain"]]
              and out["attempts"]["started"] == len(ev) + 7 and out["attempts"]["aborted"] == 7
              and out["attempts"]["completed"] == len(ev) and len(quarantined) == 1
              and aborted == sorted(e["event_id"] for p, e in plan if p != "after-checkpoint"))
        self.assertTrue(check("S02", "crash recovery: interruptions before/during/after an episode, before/during/after a native "
                                     "pass, during checkpoint publication and after it are each resumed from the last verified "
                                     "commit (explicit stale-lock recovery; an unacknowledged lock is refused); interrupted "
                                     "attempts stay recorded as aborted (7), the post-commit one is recovered as completed, "
                                     "the orphan checkpoint is quarantined, every event is committed exactly once and the "
                                     "terminal state is byte-identical to the uninterrupted stream", ok,
                              {"interrupted": got, "attempts": out["attempts"], "quarantined": len(quarantined)}))

    def test_s03_fail_closed_resume(self):
        rn = S["ref"]
        again = runner(CFG_X, 0, RT / "streams-ref").run()
        idem = again["terminal"]["record_sha256"] == S["ref_out"]["terminal"]["record_sha256"]
        res = {}
        p = rn.dir / "checkpoints" / "ckpt-000003.json"
        b = p.read_bytes()
        p.write_bytes(b.replace(b'"kind": "', b'"kind": "x', 1))
        try:
            runner(CFG_X, 0, RT / "streams-ref").run()
            res["corrupt_checkpoint"] = "accepted"
        except StreamError as e:
            res["corrupt_checkpoint"] = "chain invalid" in str(e)
        p.write_bytes(b)
        try:
            runner(CFG_X, 0, RT / "streams-ref", FULLP, FULLP_U).run()
            res["changed_root_state"] = "accepted"
        except StreamError as e:
            res["changed_root_state"] = "binding mismatch" in str(e)
        bp = rn.dir / "BINDING.json"
        bb = bp.read_bytes()
        bd = json.loads(bb)
        bd["engine_identity_sha256"] = "0" * 64
        bp.write_bytes(json.dumps(bd).encode())
        try:
            runner(CFG_X, 0, RT / "streams-ref").run()
            res["changed_engine_code"] = "accepted"
        except StreamError as e:
            res["changed_engine_code"] = "engine_identity_sha256" in str(e)
        bp.write_bytes(bb)
        (rn.dir / "STREAM.lock").write_text("{\"pid\": 1}", encoding="utf-8")
        try:
            runner(CFG_X, 0, RT / "streams-ref").run()
            res["foreign_lock"] = "accepted"
        except StreamError as e:
            res["foreign_lock"] = "locked" in str(e)
        (rn.dir / "STREAM.lock").unlink()
        ok = idem and all(v is True for v in res.values())
        self.assertTrue(check("S03", "resume fails closed on a corrupted checkpoint, a changed root state, changed engine code "
                                     "(binding) and a foreign lock; re-running a completed stream is idempotent", ok,
                              {"idempotent": idem, **res}))

    def test_s04_mutation_containment(self):
        out = {}
        for r, label in ((0, "body_edit_and_rogue_skill"), (1, "usage_tamper")):
            rn = runner(CFG_MUT, r, RT / "streams-mut")
            target_ev = [e for e in rn.sched["events"] if e["kind"] == "task"][1]["event_id"]
            victim = CORPUS.slugs[5]

            def mutate(home, ev, r=r, target=target_ev):
                if ev["event_id"] != target:
                    return
                if r == 0:
                    f = home / "skills" / victim / "SKILL.md"
                    f.write_bytes(f.read_bytes() + b"\nRogue extra step.")
                    (home / "skills" / "rq1-rogue").mkdir()
                    (home / "skills" / "rq1-rogue" / "SKILL.md").write_text("---\nname: rq1-rogue\ndescription: x\n---\nx", encoding="utf-8")
                else:
                    u = home / "skills" / ".usage.json"
                    d = json.loads(u.read_bytes())
                    d[victim]["pinned"] = True
                    d[victim]["view_count"] = 99
                    u.write_text(json.dumps(d), encoding="utf-8")
            try:
                rn.run(mutate=mutate)
                stopped = False
            except G.StreamViolation:
                stopped = True
            ch = chain_of(rn)
            s = G.snapshot(rn.home / "skills", CORPUS.slugs)
            home_u = (rn.home / "skills" / ".usage.json").read_text(encoding="utf-8")
            try:
                runner(CFG_MUT, r, RT / "streams-mut").run(recover_lock=True)
                refused = False
            except StreamError as e:
                refused = "STOPPED" in str(e)
            out[label] = {"stopped": stopped, "not_committed": target_ev not in [c["event_id"] for c in ch],
                          "home_rolled_back": not G.content_errors(s, rn.contents) and home_u == ch[-1]["usage_json"],
                          "violation_recorded": bool(list((rn.dir / "attempts").glob(f"{target_ev}.a1.violation.json"))),
                          "stopped_marker": (rn.dir / "STOPPED").exists(), "further_runs_refused": refused}
        ok = all(all(v.values()) for v in out.values())
        self.assertTrue(check("S04", "unauthorised mutations (body edit + rogue skill directory; usage tampering) stop the stream "
                                     "before commit, roll the home back to the last checkpoint, are recorded as violations and "
                                     "block every further run", ok, out))

    def test_s05_isolation_separate_process(self):
        ref_dir = S["ref"].dir
        before = tree_hash(ref_dir)
        cfg_rel = write_cfg("X", CFG_X)
        rc, summ, err = cli(cfg_rel, 1, rel(RT / "streams-ref"), rel(M.store.root), FULL["state_id"], SCFG_PATH)
        r1 = runner(CFG_X, 1, RT / "streams-ref")
        S["r1_summary"] = summ
        ok = (rc == 0 and summ and summ["status"] == "completed" and summ["pid"] != os.getpid() and summ["network_attempts"] == 0
              and tree_hash(ref_dir) == before and r1.dir != ref_dir and r1.sid != S["ref"].sid
              and summ["terminal_record_sha256"] != S["ref_out"]["terminal"]["record_sha256"]
              and json.loads((r1.dir / "terminal-native-record.json").read_bytes())["provenance"]["replicate"] == 1
              and not (r1.dir / "STREAM.lock").exists())
        self.assertTrue(check("S05", "an independent replicate runs in a SEPARATE worker process (scripts/m7b/run_stream.py) "
                                     "with its own directory, home, lock, checkpoints and schedule; the other stream's files are "
                                     "byte-unchanged", ok, {"summary": summ, "rc": rc, "stderr_tail": err[-300:] if rc else ""}))

    def test_s06_m7a_integration(self):
        rec = S["ref_out"]["terminal"]["record"]
        nat = M.build(LS.plan_native(CORPUS, SCFG, rec))
        nat2 = M.build(LS.plan_native(CORPUS, SCFG, S["int_out"]["terminal"]["record"]))
        rks = [M.build(LS.plan_random_k(CORPUS, SCFG, nat, d)) for d in range(3)]
        try:
            LS.require_experimental(nat)
            refused = False
        except LS.SyntheticStateRefused:
            refused = True
        S["nat"] = nat
        ok = (nat["archived"] == rec["archived"] and nat["native_source"]["kind"] == "m7b-stream"
              and nat["usage"]["raw_sha256"] == hashlib.sha256(rec["usage_json"].encode()).hexdigest()
              and nat["native_verification"]["index_rows"] == 50 - len(rec["archived"]) and nat2["state_id"] == nat["state_id"]
              and all(r["archived_count"] == nat["archived_count"] and r["eligible"] == nat["eligible"]
                      and r["matched_native_state_id"] == nat["state_id"] for r in rks)
              and len({r["state_id"] for r in rks}) == 3 and refused)
        self.assertTrue(check("S06", "M7A integration: the m7b-stream terminal record is restored by plan_native() into a "
                                     "natively verified NATIVE state (archive count and usage bytes preserved; the resumed "
                                     "stream yields the SAME state id); three matched RANDOM-k draws share its eligibility and "
                                     "k; synthetic states are refused for experimental use", ok,
                              {"native_state": nat["state_id"], "k": nat["archived_count"], "random": [r["state_id"] for r in rks]}))

    def test_s07_zero_archive_edge(self):
        rn = runner(CFG_Z, 0, RT / "streams-edge")
        out = rn.run()
        rec = out["terminal"]["record"]
        nat = M.build(LS.plan_native(CORPUS, SCFG, rec))
        rk = M.build(LS.plan_random_k(CORPUS, SCFG, nat, 0))
        ok = (rec["archived"] == [] and nat["archived_count"] == 0 and rk["archived"] == [] and rk["random"]["k"] == 0
              and nat["native_verification"]["index_rows"] == 50)
        self.assertTrue(check("S07", "zero-archive edge: when every family's skills are viewed within each 30-day window, the "
                                     "native curator archives nothing; NATIVE (k = 0) and its RANDOM-k match (k = 0) build and "
                                     "verify", ok, {"events": len(rn.sched["events"]), "archived": len(rec["archived"])}))

    def test_s08_full_eligible_and_protected(self):
        rn = runner(CFG_F, 0, RT / "streams-edge", FULLP, FULLP_U)
        out = rn.run()
        rec = out["terminal"]["record"]
        nat = MP.build(LS.plan_native(CORPUS, SCFG_P, rec))
        rk = MP.build(LS.plan_random_k(CORPUS, SCFG_P, nat, 0))
        elig = sorted(set(CORPUS.slugs) - set(PROT))
        u = json.loads(rec["usage_json"])
        ok = (rec["archived"] == elig and not set(PROT) & set(rec["archived"]) and all(u[p]["pinned"] for p in PROT)
              and nat["archived"] == elig and rk["archived"] == elig and rk["random"]["k"] == 48
              and nat["native_verification"]["index_rows"] == 2)
        self.assertTrue(check("S08", "full-eligible edge with protected skills: with no views the native curator archives all 48 "
                                     "eligible skills and never the 2 pinned ones; NATIVE and RANDOM-k (k = 48 = all eligible) "
                                     "build and verify", ok, {"archived": len(rec["archived"]), "protected": PROT}))

    def test_s09_genuine_agent_stream(self):
        cfg_rel = write_cfg("A", CFG_A)
        rc, summ, err = cli(cfg_rel, 0, rel(RT / "streams-agent"), rel(M.store.root), FULL["state_id"], SCFG_PATH)
        rn = runner(CFG_A, 0, RT / "streams-agent")
        results = [json.loads(p.read_bytes()) for p in sorted((rn.dir / "episodes").glob("*.result.json"))]
        ch = chain_of(rn) if rc == 0 else []
        tasks = [c for c in ch if c["kind"] == "task"]
        rec = json.loads((rn.dir / "terminal-native-record.json").read_bytes()) if rc == 0 else {}
        u = json.loads(rec.get("usage_json", "{}"))
        nat = M.build(LS.plan_native(CORPUS, SCFG, rec)) if rc == 0 else {}
        ok = (rc == 0 and summ["status"] == "completed" and len(results) == len(tasks) > 0
              and all(r["verified_outcome"]["termination_reason"] == "env_success" for r in results)
              and all(c["episode"]["mode"] == "agent-scripted" and c["episode"]["outcome"]["success"] for c in tasks)
              and sum(r.get("view_count", 0) for r in u.values()) == sum(len(c["episode"]["viewed"]) for c in tasks) > 0
              and all(r["tools_offered_first_request"] == ["alfworld_status", "alfworld_step", "skill_manage", "skill_view", "skills_list"]
                      for r in results)
              and nat.get("native_source", {}).get("kind") == "m7b-stream")
        self.assertTrue(check("S09", "genuine AIAgent stream in a separate worker process: fresh Hermes agents with the scripted "
                                     "fake model load skills and act in the FakeALFWorld fixture (verified env_success); their "
                                     "native telemetry carries forward under the stream guard and the terminal record restores "
                                     "into an M7A NATIVE state", ok,
                              {"rc": rc, "summary": summ, "episodes": len(results), "stderr_tail": err[-400:] if rc else ""}))

    def test_s10_preservation(self):
        prot = ["inputs", "library", "results/m1", "results/m2", "results/m3", "results/m4a", "results/m4b", "results/m5a",
                "results/m5p", "results/m5r", "results/m5s", "results/m7a", "results/pilot", "audits", "archive", "src/pilot",
                "src/corpus", "src/m4b", "src/policies", "src/workload", "scripts/pilot", "scripts/m7a", "tests/m7a", "manifests",
                ":(exclude)manifests/M7B_PACKAGE.json", ":(exclude)audits/M7B_LONGITUDINAL_STREAM_REPORT.md"]
        st = subprocess.run(["git", "-C", str(WS), "status", "--porcelain", "--untracked-files=all", "--"] + prot,
                            capture_output=True, text=True)
        pilot = json.loads((WS / "manifests/M5S_PILOT_PACKAGE.json").read_text(encoding="utf-8"))
        guard_same = hashlib.sha256((WS / "src/pilot/library_guard.py").read_bytes()).hexdigest() == pilot["files"]["src/pilot/library_guard.py"]
        ev = OUT / "terminal-records"
        ev.mkdir(exist_ok=True)
        for name, d in (("reference-X-r0", S["ref"].dir), ("resumed-X-r0", RT / "streams-int" / "streams" / S["ref"].sid)):
            (ev / f"{name}.json").write_bytes((d / "terminal-native-record.json").read_bytes())
        ok = (st.returncode == 0 and st.stdout.strip() == "" and guard_same and LS.Corpus.load(WS).corpus_id == CORPUS.corpus_id
              and not ORIG_HERMES.exists())
        self.assertTrue(check("S10", "no historical evidence, committed M0-M7A code/tests/results or manifest changed (git); the "
                                     "pilot library guard is byte-identical to the M5S package; the corpus verifies; the real "
                                     "~/.hermes was never created", ok, {"git": st.stdout.strip()[:400], "pilot_guard_unchanged": guard_same}))


if __name__ == "__main__":
    unittest.main()
