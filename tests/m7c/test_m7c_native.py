"""M7C tests with GENUINE Hermes 0.22.5 (commit zip): fresh AIAgent per attempt via the unchanged pilot driver, the
offline mock model (pilot.mock_endpoint + evaluation.mock_policy, NO inference), the RQ1 FakeALFWorld fixture through
the verified bundle, M7A state materialization and genuine M7B stream records.
SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE (outcome differences are scripted by construction).
Run: scripts/m7c/run_tests.py <out> --hermes test_m7c_native"""
import copy, hashlib, json, os, subprocess, sys, unittest
from pathlib import Path

from corpus import library_state as LS
from corpus.condition_builder import NativeHermes, StateBuilder
from corpus.state_manifest import FAMILIES
from evaluation import export as EX
from evaluation import plan as P
from evaluation.runner import DuplicateResult, EvalError, EvalRunner, InjectedInterruption
from streams.schedule import StreamConfig
from streams.stream_runner import StreamRunner

WS = Path(os.environ["RQ2_WS"])
RT = Path(os.environ["RQ2_M7C_RUNTIME"])
OUT = Path(os.environ["RQ2_M7C_OUT"])
ORIG_HERMES = Path(os.environ["RQ2_ORIG_HOME"]) / ".hermes"
RESULTS = []
CORPUS = LS.Corpus.load(WS)
SCFG_PATH = "scripts/m7a/configs/library-state.PROPOSED.json"
SCFG = LS.StateConfig.from_dict(json.loads((WS / SCFG_PATH).read_text(encoding="utf-8")), CORPUS)
N = NativeHermes()
M = StateBuilder(WS, RT / "m7a", CORPUS, SCFG, N)
STATES = {"FULL": M.build(LS.plan_full(CORPUS, SCFG)), "EMPTY": M.build(LS.plan_empty(CORPUS, SCFG)),
          "BLANKED": M.build(LS.plan_blanked(CORPUS, SCFG))}
for _f in FAMILIES:
    STATES[f"FAMILY_REMOVED:{_f}"] = M.build(LS.plan_family_removed(CORPUS, SCFG, _f))
SBASE = json.loads((WS / "scripts/m7b/configs/stream.PROPOSED.json").read_text(encoding="utf-8"))
SCONF = StreamConfig({**SBASE, "horizon_days": 35, "arrival_rate_per_day": 0.4, "replicates": 2,
                      "task_pool": {"kind": "synthetic", "per_family": 50},
                      "episode": {"mode": "native-tools", "selection_policy": "family-oracle-first-n", "n": 1}})
FULL_U = M.store.load(STATES["FULL"]["state_id"])[1]
RECORDS = {}
for _r in range(2):
    _o = StreamRunner(WS, RT / "streams", CORPUS, SCONF, _r, N, STATES["FULL"], FULL_U).run()
    RECORDS[f"NATIVE:r{_r}"] = _o["terminal"]["record"]
    STATES[f"NATIVE:r{_r}"] = M.build(LS.plan_native(CORPUS, SCFG, RECORDS[f"NATIVE:r{_r}"]))
for _r, _ds in ((0, (0, 1)), (1, (0,))):
    for _d in _ds:
        STATES[f"RANDOM:r{_r}:d{_d}"] = M.build(LS.plan_random_k(CORPUS, SCFG, STATES[f"NATIVE:r{_r}"], _d))
VC = P.EvalConfig({**json.loads((WS / "scripts/m7c/configs/valuation.PROPOSED.json").read_text(encoding="utf-8")),
                   "budgets": {"action_limit": 6, "max_iterations": 12}})
HC = P.EvalConfig({**json.loads((WS / "scripts/m7c/configs/heldout.PROPOSED.json").read_text(encoding="utf-8")),
                   "budgets": {"action_limit": 6, "max_iterations": 12}})
VCAT = {k: v for k, v in STATES.items() if not k.startswith(("NATIVE:", "RANDOM:"))}
HCAT = {k: v for k, v in STATES.items() if k in ("FULL", "EMPTY") or k.startswith(("NATIVE:", "RANDOM:"))}
S = {}


def check(tid, desc, ok, detail=None, kind="native-hermes"):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail, "kind": kind})
    return ok


def rel(p):
    return str(Path(p).relative_to(WS)).replace("\\", "/")


def outcome_view(committed):
    return {k: (v["final"]["y"], v["final"]["termination_reason"], v["final"]["outcome_class"]) for k, v in committed.items()}


class Eval(unittest.TestCase):
    def test_e01_valuation(self):
        plan = P.build_plan(VC, P.synthetic_tasks("valuation", 1), VCAT)
        rn = EvalRunner(WS, RT / "eval", plan, VC, M, N, "w1")
        summ = rn.run()
        com = rn.committed()
        ex = EX.rows(plan, com)
        S["v_plan"], S["v_runner"] = plan, rn
        by = {}
        for r in com.values():
            by.setdefault(r["condition"], []).append(r)
        fam_ok = all(r["library"]["task_family_wiped"] and r["library"]["task_family_available"] == 0 for r in by["FAMILY_REMOVED"])
        guard_ok = all(r["integrity"]["library_guard"]["rebuild_before"] is not None
                       and not (r["integrity"]["skill_mutations_effective"] or {}).get("violation") for r in com.values())
        aids = [a["attempt_id"] for r in com.values() for a in r["attempts"]]
        ok = (summ["committed_total"] == 24 == len(plan["units"]) and len(ex["rows"]) == 24 and not ex["not_committed"]
              and fam_ok and guard_ok and len(set(aids)) == len(aids)
              and all(r["measurements"]["skills_listed"] == [] for r in by["EMPTY"])
              and all(r["library"]["content_variant"] == "blanked" for r in by["BLANKED"])
              and all(r["final"]["outcome_class"] in ("success", "scientific_failure") for r in com.values())
              and all(r["measurements"]["token_usage"]["source"].startswith("offline mock") for r in com.values())
              and {r["final"]["y"] for r in by["FULL"]} == {1})
        self.assertTrue(check("E01", "valuation (6 families x FULL/EMPTY/BLANKED/own FAMILY_REMOVED): 24 genuine Hermes episodes "
                                     "on frozen, guard-verified M7A states; family removal wipes the task family's skills; EMPTY "
                                     "lists none; BLANKED carries placebo bodies; unique attempt ids; mock token counts labelled "
                                     "as mock; analysis rows exported", ok,
                              {"summary": summ, "y_by_condition": {c: [r["final"]["y"] for r in rs] for c, rs in by.items()}}))
        EX.write_jsonl(OUT / "example-valuation-rows.jsonl", ex)

    def test_e02_heldout(self):
        plan = P.build_plan(HC, P.synthetic_tasks("heldout", 1)[:3], HCAT, RECORDS)
        rn = EvalRunner(WS, RT / "eval", plan, HC, M, N, "w1", records=RECORDS)
        summ = rn.run()
        com = rn.committed()
        ex = EX.rows(plan, com)
        nat = {r: STATES[f"NATIVE:r{r}"] for r in (0, 1)}
        rows = ex["rows"]
        match = all(row["library"]["archived_count"] == nat[row["replicate"]]["archived_count"] for row in rows
                    if row["condition"] in ("NATIVE", "RANDOM_K"))
        prov = all(row["stream_id"] == RECORDS[f"NATIVE:r{row['replicate']}"]["provenance"]["stream_id"] for row in rows
                   if row["condition"] in ("NATIVE", "RANDOM_K"))
        pairs = {}
        for row in rows:
            pairs.setdefault(row["pair_id"], set()).add(row["condition_label"])
        ok = (summ["committed_total"] == 21 and len(rows) == 21 and match and prov
              and all(v == set(HCAT) for v in pairs.values()) and all(STATES[k]["eligible"] == nat[int(k[8])]["eligible"]
                                                                      for k in HCAT if k.startswith("RANDOM:")))
        self.assertTrue(check("E02", "held-out (synthetic fixtures; FULL, EMPTY, NATIVE per genuine M7B stream replicate, matched "
                                     "RANDOM-k draws): archive counts and eligible populations match per replicate, stream "
                                     "provenance flows into every row, every pair holds all 7 conditions", ok,
                              {"summary": summ, "k": {r: nat[r]["archived_count"] for r in nat}}))
        EX.write_jsonl(OUT / "example-heldout-rows.jsonl", ex)
        S["h_plan"] = plan

    def test_e03_crash_recovery(self):
        plan = P.build_plan(HC, P.synthetic_tasks("heldout", 1)[:1], HCAT, RECORDS)
        ref = EvalRunner(WS, RT / "eval-ref", plan, HC, M, N, "w1", records=RECORDS)
        ref.run()
        refv = outcome_view(ref.committed())
        units = plan["units"]
        points = ["before-episode", "after-restore", "after-episode", "between-result-and-commit", "after-commit"]
        got, refused = [], None
        for i, pt in enumerate(points):
            rn = EvalRunner(WS, RT / "eval-int", plan, HC, M, N, "w1", records=RECORDS)
            if i == 1:
                try:
                    rn.run()
                    refused = False
                except EvalError as e:
                    refused = "locked" in str(e)
            try:
                rn.run(recover=i > 0, fail={"point": pt, "unit_key": units[i]["unit_key"]})
                got.append((pt, "NOT INTERRUPTED"))
            except InjectedInterruption:
                got.append((pt, units[i]["unit_key"]))
        rn = EvalRunner(WS, RT / "eval-int", plan, HC, M, N, "w1", records=RECORDS)
        summ = rn.run(recover=True)
        com = rn.committed()
        att = {p.name.split(".")[1] for p in (rn.dir / "attempts").glob("*.aborted.json")}
        n_ab = len(list((rn.dir / "attempts").glob("*.aborted.json")))
        S["recovery_plan"] = plan
        ok = (all(g[1] != "NOT INTERRUPTED" for g in got) and refused and summ["committed_total"] == len(units)
              and outcome_view(com) == refv and len(list((rn.dir / "commits").glob("*.json"))) == len(units) and n_ab == 4
              and len({a["attempt_id"] for r in com.values() for a in r["attempts"]}) == sum(len(r["attempts"]) for r in com.values()))
        self.assertTrue(check("E03", "crash recovery: interruptions before an episode, after the state restore, after the episode, "
                                     "between result and commit marker, and after commit are resumed (explicit recovery of the "
                                     "crashed worker's lock; an unacknowledged lock is refused); 4 interrupted attempts stay "
                                     "recorded as aborted, the post-commit one is not re-run, every unit is committed exactly "
                                     "once and outcomes equal the uninterrupted run", ok,
                              {"interrupted": got, "summary": summ, "aborted_attempts": n_ab}))

    def test_e04_retries_and_classes(self):
        for t in P.synthetic_tasks("heldout", 1)[1:]:        # first task whose randomized order ends on a non-fault unit
            plan = P.build_plan(HC, [t], HCAT, RECORDS)
            last = plan["units"][-1]["condition_label"]
            if last not in ("FULL", "NATIVE:r0", "NATIVE:r1"):
                break
        u = {x["condition_label"]: x for x in plan["units"]}
        faults = {u["FULL"]["unit_key"]: {1: {"env_start_error": True}},
                  u["NATIVE:r0"]["unit_key"]: {n: {"model_faults": {1: "transport_error", 2: "transport_error", 3: "transport_error",
                                                                     4: "transport_error"}} for n in (1, 2, 3)},
                  u["NATIVE:r1"]["unit_key"]: {1: {"model_faults": {3: "malformed_json"}}},
                  u[last]["unit_key"]: {1: {"disable_guard": True, "model_faults": {3: "skill_create"}}}}
        if last in ("FULL", "NATIVE:r0", "NATIVE:r1"):
            self.skipTest("plan order placed a fault unit last; adjust fixture")
        rn = EvalRunner(WS, RT / "eval-faults", plan, HC, M, N, "w1", records=RECORDS)
        summ = rn.run(faults=faults)
        com = rn.committed()
        c = {v["condition_label"]: v for v in com.values()}
        try:
            EvalRunner(WS, RT / "eval-faults", plan, HC, M, N, "w1", records=RECORDS).run()
            stopped_refuses = False
        except EvalError as e:
            stopped_refuses = "STOPPED" in str(e)
        ok = (c["FULL"]["final"]["outcome_class"] != "infrastructure" and len(c["FULL"]["attempts"]) == 2
              and c["FULL"]["attempts"][0]["termination_reason"] == "environment_start_error"
              and c["NATIVE:r0"]["final"]["missing_reason"] == "infrastructure_retries_exhausted" and len(c["NATIVE:r0"]["attempts"]) == 3
              and c["NATIVE:r1"]["final"]["termination_reason"] == "malformed_tool_call_termination" and c["NATIVE:r1"]["final"]["y"] == 0
              and len(c["NATIVE:r1"]["attempts"]) == 1
              and c[last]["final"]["outcome_class"] == "protocol_violation" and c[last]["final"]["y"] is None
              and summ["stopped"] and stopped_refuses
              and all(len(v["attempts"]) == 1 for k, v in c.items() if v["final"]["outcome_class"] == "scientific_failure"))
        self.assertTrue(check("E04", "classification: an environment-start failure is retried and then recorded with both attempts; "
                                     "persistent model-transport failures exhaust K=2 retries (3 attempts) and are committed as "
                                     "missing; a malformed tool call is a scientific failure (never retried); scientific "
                                     "failures are never retried; an effective library mutation is a protocol violation that "
                                     "overrides the environment outcome, is committed as missing and STOPS the plan", ok,
                              {k: (v["final"], len(v["attempts"])) for k, v in c.items()}))

    def test_e05_duplicates_corruption_binding_claims(self):
        rn = S["v_runner"]
        again = EvalRunner(WS, RT / "eval", S["v_plan"], VC, M, N, "w1").run()
        com = rn.committed()
        k0 = next(iter(com))
        unit = next(u for u in S["v_plan"]["units"] if u["unit_key"] == k0)
        dup = False
        try:
            rn._commit(unit, com[k0])
        except DuplicateResult:
            dup = True
        res = rn.dir / "units" / f"{k0}.json"
        b = res.read_bytes()
        res.write_bytes(b.replace(b'"y": 1', b'"y": 0', 1) if b'"y": 1' in b else b + b" ")
        try:
            EvalRunner(WS, RT / "eval", S["v_plan"], VC, M, N, "w1").run()
            corrupt = False
        except EvalError as e:
            corrupt = "corrupted" in str(e)
        res.write_bytes(b)
        bp = rn.dir / "BINDING.json"
        bb = bp.read_bytes()
        bd = json.loads(bb)
        bd["engine_identity_sha256"] = "0" * 64
        bp.write_bytes(json.dumps(bd).encode())
        try:
            EvalRunner(WS, RT / "eval", S["v_plan"], VC, M, N, "w1").run()
            binding = False
        except EvalError as e:
            binding = "binding mismatch" in str(e)
        bp.write_bytes(bb)
        changed_cfg = False
        try:
            EvalRunner(WS, RT / "eval", S["v_plan"], P.EvalConfig({**VC.raw, "order_seed": 7}), M, N, "w1")
        except EvalError as e:
            changed_cfg = "does not match the plan" in str(e)
        plan = P.build_plan(HC, P.synthetic_tasks("heldout", 1)[2:3], HCAT, RECORDS)
        cl = EvalRunner(WS, RT / "eval-claims", plan, HC, M, N, "w1", records=RECORDS)
        (cl.dir / "claims").mkdir(parents=True, exist_ok=True)
        (cl.dir / "claims" / f"{plan['units'][0]['unit_key']}.lock").write_text("other-worker", encoding="utf-8")
        cs = cl.run(max_units=1)
        k0c = plan["units"][0]["unit_key"]                 # a live foreign worker's in-flight attempt on the claimed unit
        (cl.dir / "attempts" / f"{k0c}.a1.started.json").write_text(json.dumps(
            {"attempt_id": f"{plan['plan_id']}:{k0c}:a1", "event_id": k0c, "attempt": 1, "worker": "other-worker"}), encoding="utf-8")
        cr = EvalRunner(WS, RT / "eval-claims", plan, HC, M, N, "w1", records=RECORDS).run(recover=True, max_units=1)
        foreign_open = not any((cl.dir / "attempts" / f"{k0c}.a1.{o}.json").exists() for o in ("completed", "aborted", "violation"))
        (cl.dir / "workers" / "w1.lock").write_text("{}", encoding="utf-8")       # a second live process with the same id
        try:
            EvalRunner(WS, RT / "eval-claims", plan, HC, M, N, "w1", records=RECORDS).run(max_units=1)
            excl = False
        except EvalError as e:
            excl = "locked" in str(e)
        (cl.dir / "workers" / "w1.lock").unlink()
        ok = (again["executed"] == 0 and again["skipped_committed"] == 24 and dup and corrupt and binding and changed_cfg
              and cs["skipped_claimed"] == 1 and k0c not in cl.committed() and cr["skipped_claimed"] == 1
              and cr["executed"] == 1 and k0c not in cl.committed() and foreign_open and excl)
        self.assertTrue(check("E05", "a completed plan re-runs nothing; a second commit of a unit is refused; a corrupted committed "
                                     "result, changed engine identity (binding) and changed configuration fail closed; a unit "
                                     "claimed by another worker is skipped, not duplicated, even under recover; another worker's "
                                     "in-flight attempt is never closed by a resuming worker; a second process with a live "
                                     "worker id is refused (exclusive lock)", ok,
                              {"rerun": again, "claims_run": cs, "recover_run": cr}))

    def test_e06_worker_processes(self):
        plan = S["recovery_plan"]
        pp = RT / "plans" / "recovery-plan.json"
        pp.parent.mkdir(parents=True, exist_ok=True)
        pp.write_text(json.dumps(plan), encoding="utf-8")
        cp = RT / "plans" / "heldout-config.json"
        cp.write_text(json.dumps(HC.raw), encoding="utf-8")
        rp = RT / "plans" / "records.json"
        rp.write_text(json.dumps(RECORDS), encoding="utf-8")
        outs = []
        for w, mx in (("wA", 3), ("wB", None)):
            cmd = [sys.executable, "-E", "-B", str(WS / "scripts/m7c/run_eval.py"), "--plan", rel(pp), "--config", rel(cp),
                   "--worker", w, "--run-root", rel(RT / "eval-workers"), "--builder-root", rel(M.root),
                   "--state-config", SCFG_PATH, "--records", rel(rp)] + (["--max-units", str(mx)] if mx else [])
            p = subprocess.run(cmd, capture_output=True, text=True, cwd=str(WS), timeout=1500,
                               creationflags=0x00000040 if os.name == "nt" else 0)
            lines = [l for l in p.stdout.splitlines() if l.startswith("{")]
            outs.append((p.returncode, json.loads(lines[-1]) if lines else None, p.stderr[-600:]))
        rn = EvalRunner(WS, RT / "eval-workers", plan, HC, M, N, "wC", records=RECORDS)
        com = rn.committed()
        workers = {v["worker"] for v in com.values()}
        ref = outcome_view(EvalRunner(WS, RT / "eval-ref", plan, HC, M, N, "w1", records=RECORDS).committed())
        homes = [M.root / "eval" / f"{plan['plan_id']}-{w}" for w in ("wA", "wB")]
        ok = (all(o[0] == 0 for o in outs) and outs[0][1]["executed"] == 3 and outs[1][1]["skipped_committed"] == 3
              and len(com) == len(plan["units"]) and workers == {"wA", "wB"} and outcome_view(com) == ref
              and all(h.exists() for h in homes) and outs[0][1]["pid"] != outs[1][1]["pid"] != os.getpid()
              and all(o[1]["network_attempts"] == 0 for o in outs))
        self.assertTrue(check("E06", "two worker PROCESSES with separate evaluation homes, endpoints, environment bridges and locks "
                                     "share one plan: worker A commits 3 units, worker B resumes and commits the rest without "
                                     "duplicates; outcomes equal the single-worker reference", ok,
                              {"workers": [(o[0], o[1]) for o in outs], "stderr": [o[2][-200:] for o in outs if o[0]]}))

    def test_e07_preservation(self):
        prot = ["inputs", "library", "results/m1", "results/m2", "results/m3", "results/m4a", "results/m4b", "results/m5a",
                "results/m5p", "results/m5r", "results/m5s", "results/m7a", "results/m7b", "results/pilot", "audits",
                "src/corpus", "src/streams", "src/policies", "src/workload", "scripts/m7a", "scripts/m7b", "tests/m7a", "tests/m7b",
                "manifests/M5S_PILOT_PACKAGE.json", "manifests/M5R_PILOT_PACKAGE.json", "manifests/M7A_PACKAGE.json",
                "manifests/M7B_PACKAGE.json", "manifests/RQ2_APPROVALS.json", "manifests/M2_SKILL_IMPORT_MANIFEST.json",
                ":(exclude)audits/M7C_EVALUATION_RUNNER_REPORT.md"]
        st = subprocess.run(["git", "-C", str(WS), "status", "--porcelain", "--untracked-files=all", "--"] + prot,
                            capture_output=True, text=True)
        bundle = json.loads((WS / "manifests/RQ1_BRIDGE_BUNDLE.json").read_text(encoding="utf-8"))
        rq1 = WS.parent / "experiment" / "rq1-protocol-migration" / "src"
        rq1_same = all(hashlib.sha256((rq1 / k).read_bytes()).hexdigest() == v for k, v in bundle["files"].items())
        sys.path.insert(0, str(WS / "src"))
        from pilot import code_identity as CI
        from pilot import rq1_bundle as RB
        rep = RB.loaded_report()
        ok = (st.returncode == 0 and st.stdout.strip() == "" and rq1_same and not ORIG_HERMES.exists()
              and CI.compare(CI.current_identity(WS), CI.load_manifest(WS)) == [] and rep["ok"] and len(rep["modules"]) >= 10)
        self.assertTrue(check("E07", "no committed M0-M7B evidence, engine code or earlier manifest changed (git); the RQ1 sources "
                                     "are byte-identical to the bundle (RQ1 only read); every rq1 module loaded in this genuine "
                                     "Hermes process came from the verified bundle; the amended pilot identity verifies; the "
                                     "real ~/.hermes was never created", ok, {"git": st.stdout.strip()[:400], "rq1_modules": len(rep["modules"])}))


if __name__ == "__main__":
    unittest.main()
