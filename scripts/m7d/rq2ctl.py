"""rq2ctl — the single RQ2 operations command (M7D). Every subcommand checks its prerequisites and fails closed.

  verify        package identities (M7A/M7B/M7C/M7D, pilot, RQ1 bundle), Hermes zip, Python, clean committed code
  deps          pinned dependency versions (Hermes uv.lock) vs this interpreter; writes nothing
  discover      READ-ONLY university environment discovery (delegates to scripts/m5s/phase_a_discovery.py)
  workers       validate the 1..4-worker configuration against approvals (static; --measure on Linux adds GPU presence)
  preflight     one worker's full production preflight (endpoint safety, approvals, evidence vs measured, digest, data)
  pilot         one M6 pilot gate (delegates to scripts/pilot/run_gate.py; never starts the next gate)
  budget        deadline/resource plan from MEASURED pilot timings (or labelled HYPOTHETICAL seconds)
  config        load an experiment configuration: every stage config, binding and missing approvals
  build         run a CPU stage (base_states | native_states | random_k) once its dependencies are verified
  worker        run one worker on one stage (valuation | streams | heldout); production backend only, fail-closed
  status        compact progress (phone-friendly); --json for machines
  release       release a dead worker's claim with evidence (process-gone | operator-attestation), never by timeout
  analyze       export committed rows and run the PROPOSED analysis (synthetic or approved)
Exit codes: 0 ok, 2 failed check, 3 refused (prerequisite missing).
Usage: python -E -B scripts/m7d/rq2ctl.py <subcommand> [options]   (start under nice -n 19 / Idle priority)
"""
import argparse, hashlib, json, os, platform, subprocess, sys
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
COMMIT = "bf0203a794a07aac3ff764972ab9087baa4e4f4e"
HERMES = WS / ".cache" / "hermes-bf0203a7.zip" / f"hermes-agent-{COMMIT}"
sys.dont_write_bytecode = True
sys.path.insert(0, str(WS / "src"))
CODE_PATHS = ["src", "scripts", "bundles", "manifests", "tests", ".gitattributes"]
PACKAGE_BUILDERS = {"M7A": "scripts/m7a/build_package_manifest.py", "M7B": "scripts/m7b/build_package_manifest.py",
                    "M7C": "scripts/m7c/build_package_manifest.py", "M7D": "scripts/m7d/build_package_manifest.py"}


def out(obj, code=0):
    print(json.dumps(obj, indent=1, default=str))
    return code


def _load_builder(rel):
    import importlib.util
    spec = importlib.util.spec_from_file_location(Path(rel).stem + "_" + hashlib.sha1(rel.encode()).hexdigest()[:6], WS / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def hermes_path():
    sys.path[:0] = [str(HERMES), str(WS / ".deps" / "py314-h0225")]


# ------------------------------------------------------------------ verify / deps / discover
def cmd_verify(a):
    from pilot import code_identity as CI
    from pilot import identity as ID
    res, bad = {}, []
    for name, rel in PACKAGE_BUILDERS.items():
        man_p = WS / "manifests" / f"{name}_PACKAGE.json"
        if not man_p.exists():
            res[name] = "manifest missing"
            bad.append(name)
            continue
        cur = _load_builder(rel).current()
        ok = cur["identity_sha256"] == json.loads(man_p.read_text(encoding="utf-8"))["identity_sha256"]
        res[name] = "ok" if ok else "MISMATCH"
        bad += [] if ok else [name]
    pc = CI.compare(CI.current_identity(WS), CI.load_manifest(WS))
    res["pilot"] = "ok" if not pc else pc[:5]
    bad += ["pilot"] if pc else []
    hz = ID.hermes_identity(WS / ".cache" / "hermes-bf0203a7.zip")
    res["hermes_zip"] = "ok" if hz.get("match") else "MISMATCH"
    bad += [] if hz.get("match") else ["hermes_zip"]
    res["python"] = platform.python_version()
    if sys.version_info[:2] != (3, 14):
        bad.append("python 3.14 required")
    g = subprocess.run(["git", "-C", str(WS), "status", "--porcelain", "--", *CODE_PATHS], capture_output=True, text=True)
    head = subprocess.run(["git", "-C", str(WS), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    res["git_head"], res["uncommitted_code"] = head, [l for l in g.stdout.splitlines()][:20]
    if g.returncode != 0 or (res["uncommitted_code"] and not a.allow_dirty):
        bad.append("code differs from the committed version (deploy only committed code)")
    probe = ("import sys, json; sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1])\n"
             "import m4b.env_bridge\nfrom pilot import rq1_bundle as B\nr = B.loaded_report()\n"
             "print(json.dumps({'ok': r['ok'], 'modules': len(r['modules']), 'errors': r['errors'][:3]}))")
    bp = subprocess.run([sys.executable, "-I", "-B", "-c", probe, str(WS / "src")], capture_output=True, text=True)
    try:
        res["rq1_bundle_import"] = json.loads(bp.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        res["rq1_bundle_import"] = {"ok": False, "stderr": bp.stderr[-300:]}
    if not res["rq1_bundle_import"].get("ok"):
        bad.append("RQ1 bundle import probe failed (line endings changed in transfer?)")
    eol = subprocess.run([sys.executable, "-E", "-B", str(WS / "scripts/m7b/check_line_endings.py")], capture_output=True, text=True)
    res["line_endings"] = "ok" if '"verdict": "OK"' in eol.stdout and "MISMATCH" not in eol.stdout else eol.stdout[-400:]
    res["platform"] = platform.platform()
    return out({"verify": res, "failed": bad}, 2 if bad else 0)


def cmd_deps(a):
    from pilot import identity as ID
    pins = ID.pinned_versions(WS / ".cache" / "hermes-bf0203a7.zip")
    probe = ("import json,sys; sys.path[:0]=sys.argv[1:3]; sys.path.insert(0, sys.argv[3]);"
             "from pilot import identity as ID; print(json.dumps(ID.installed_versions()))")
    # -E (not -I): the same interpreter environment the RQ2 runners use (user site-packages included)
    p = subprocess.run([sys.executable, "-E", "-B", "-c", probe, str(HERMES), str(WS / ".deps/py314-h0225"), str(WS / "src")],
                       capture_output=True, text=True)
    have = json.loads(p.stdout) if p.returncode == 0 else {}
    diff = {k: {"pinned": v, "installed": have.get(k)} for k, v in pins.items() if have.get(k) != v}
    imp = subprocess.run([sys.executable, "-E", "-B", "-c",
                          "import sys; sys.path[:0]=sys.argv[1:3]; import openai, httpx, yaml, pydantic; import run_agent; print('ok')",
                          str(HERMES), str(WS / ".deps/py314-h0225")], capture_output=True, text=True)
    req = "".join(f"{k}=={v}\n" for k, v in sorted(pins.items()) if v)
    return out({"pinned": pins, "mismatches": diff, "hermes_import": imp.stdout.strip() or imp.stderr[-300:],
                "requirements_for_this_platform": req,
                "note": "install exactly these versions into a dedicated venv for Python 3.14 if anything mismatches"},
               2 if diff or "ok" not in imp.stdout else 0)


def cmd_discover(a):
    cmd = [sys.executable, "-I", "-B", str(WS / "scripts/m5s/phase_a_discovery.py"), "--rq2-workspace", str(WS)] + a.rest
    return subprocess.call(cmd)


# ------------------------------------------------------------------ workers / preflight
def _register():
    from evaluation.provenance import load_register
    return load_register(WS)


def cmd_workers(a):
    from experiment import workers as W
    cfg = W.load(WS, a.config)
    gpus = None
    if a.measure:
        from pilot import isolation as ISO
        m = ISO.collect_measurements(0, [])
        gpus = [g.get("uuid") for g in m.get("gpus") or []] if m.get("supported") else []
    errs = W.validate(cfg, _register(), available_gpus=gpus)
    return out({"workers": [w.get("worker_id") for w in cfg.get("workers", [])], "errors": errs,
                "config_sha256": W.config_sha256(cfg)}, 3 if errs else 0)


def _backend(a, register=None):
    from experiment import workers as W
    from production.backends import ProductionBackend
    wc = W.load(WS, a.workers)
    reg = register if register is not None else _register()
    errs = W.validate(wc, reg)
    if errs:
        raise SystemExit(out({"refused": "workers configuration invalid", "errors": errs}, 3))
    w = next((x for x in wc["workers"] if x["worker_id"] == a.worker), None)
    if w is None:
        raise SystemExit(out({"refused": f"worker {a.worker} not configured"}, 3))
    deploy = json.loads((WS / a.deploy).read_text(encoding="utf-8"))
    return ProductionBackend(WS, w, {**deploy, "rq1_endpoints": wc["rq1"]["endpoints"]}, reg), w


def cmd_preflight(a):
    hermes_path()
    be, _ = _backend(a)
    errs = be.preflight_errors()
    return out({"worker": a.worker, "preflight_errors": errs, "verdict": "PASS" if not errs else "REFUSED"}, 3 if errs else 0)


def cmd_pilot(a):
    return subprocess.call([sys.executable, "-E", str(WS / "scripts/pilot/run_gate.py"), a.config, a.gate])


# ------------------------------------------------------------------ budget
def cmd_budget(a):
    from experiment import budget as B
    if a.measured_reports:
        walls, infra, n = [], 0, 0
        for rp in a.measured_reports:
            rep = json.loads((WS / rp).read_text(encoding="utf-8"))
            for t in rep.get("timings") or rep.get("episode_timings") or []:
                if isinstance(t.get("wall_seconds"), (int, float)):
                    walls.append(t["wall_seconds"])
            for r in rep.get("results") or []:
                n += 1
                infra += r.get("outcome_class") == "infrastructure"
        tp = B.measured_throughput(walls, infra / n if n else 0.0)
        if tp["source"] != "measured":
            return out({"refused": "fewer than 5 measured episode timings", "throughput": tp}, 3)
    elif a.hypothetical_seconds:
        tp = B.hypothetical_throughput(a.hypothetical_seconds, a.rho)
    else:
        return out({"refused": "give --measured-reports (pilot G4/G6 gate reports) or --hypothetical-seconds"}, 3)
    res = json.loads((WS / a.reservations).read_text(encoding="utf-8"))["reservations"] if a.reservations else []
    plan = B.plan(WS, now_utc=a.now, deadline_utc=a.deadline, analysis_reserve_hours=a.analysis_reserve_hours,
                  reservations=res, throughput=tp, R=a.R, D=a.D, s=a.s, program=a.program, concurrent=a.concurrent)
    return out(plan, 0 if plan.get("chosen_lambda") else 2)


# ------------------------------------------------------------------ experiment
def _experiment(a):
    hermes_path()
    from corpus import library_state as LS
    from corpus.condition_builder import NativeHermes, StateBuilder
    from experiment.controller import Experiment, ExperimentConfig
    reg = _register()
    cfg = ExperimentConfig(json.loads((WS / a.experiment).read_text(encoding="utf-8")), reg)
    corpus = LS.Corpus.load(WS)
    scfg = LS.StateConfig.from_dict(json.loads((WS / cfg.configs["state"]).read_text(encoding="utf-8")), corpus)
    root = WS / a.root
    builder = StateBuilder(WS, root / "m7a", corpus, scfg, NativeHermes())
    return Experiment(WS, root, cfg, builder=builder, native=builder.n, corpus=corpus, register=reg)


def cmd_config(a):
    ex = _experiment(a)
    b = ex.bind() if a.bind else ex.binding()
    return out({"experiment": ex.cfg.id, "designation": ex.cfg.designation, "binding": b,
                "missing_approvals": ex.missing_approvals()})


def cmd_build(a):
    ex = _experiment(a)
    ex.bind()
    getattr(ex, {"base_states": "build_base_states", "native_states": "build_native_states", "random_k": "build_random_k"}[a.stage])()
    return out({"stage": a.stage, "status": ex.stage_status(a.stage)})


def cmd_worker(a):
    """Production worker: network allow-list = this worker's endpoint only; RQ1 endpoints always denied."""
    from pilot import isolation as ISO
    from pilot.model_adapter import NetworkPolicy
    from experiment.scheduler import LocalProbe, register_worker
    ex = _experiment(a)
    ex.bind()
    be, w = _backend(a)
    u = ISO.parse_endpoint(w["endpoint"])
    NetworkPolicy([(u["host"], u["port"])], ISO.prohibited_socket_addresses(
        {"isolation": {"prohibited_endpoints": be.d["rq1_endpoints"]}})).install()
    user = (WS / w["runtime_root"] / "user").resolve()
    user.relative_to((WS / "runtime").resolve())
    user.mkdir(parents=True, exist_ok=True)
    os.environ.update({"HOME": str(user), "USERPROFILE": str(user)})
    probe = LocalProbe()
    if a.stage in ("valuation", "heldout"):
        rn = ex.eval_runner(a.stage, a.worker, be)
        register_worker(rn.root, rn.plan["plan_id"], a.worker, probe.me(), w["gpu_uuid"], w["endpoint"])
        return out(rn.run(recover=a.recover, max_units=a.max_units))
    from production.streams import LiveStreamRunner
    q = ex.stream_queue()
    me = {"worker": a.worker, **probe.me(), "gpu": w["gpu_uuid"], "endpoint": w["endpoint"], "recover": a.recover}
    item = q.next_for(me)
    if item is None:
        return out({"streams": "nothing to claim"})
    mk = lambda *x: LiveStreamRunner(*x, backend=be, budgets=ex.vcfg.budgets)   # noqa: E731
    return out({"item": item, "result": ex.run_stream_item(q, item, me, mk).get("terminal", {}).get("record_sha256")})


def cmd_status(a):
    ex = _experiment(a)
    st = ex.status()
    if a.json:
        return out(st)
    lines = [f"RQ2 {st['experiment_id']} [{st['designation']}] stage={st['current_stage']} complete={st['complete']}"]
    for s, v in st["stages"].items():
        extra = ""
        if v.get("total") is not None:
            extra = f" {v.get('done')}/{v.get('total')}"
        if v.get("outcome_classes"):
            extra += " " + ",".join(f"{k}={n}" for k, n in sorted(v["outcome_classes"].items()))
        if v.get("streams"):
            extra += " " + " ".join(f"{k.split(':')[1]}={x}" for k, x in v["streams"].items())
        lines.append(f"  {s:<14}{v['status']}{extra}")
    for s, why in st["blocked"].items():
        lines.append(f"  blocked {s}: {why[0]}")
    if st["missing_approvals"]:
        areas = sorted({m.split(" ")[0] for m in st["missing_approvals"]})
        line = f"  missing approvals ({len(st['missing_approvals'])}):"
        for a_ in areas:                                     # wrapped for a phone screen
            if len(line) + len(a_) + 2 > 78:
                lines.append(line)
                line = "    "
            line += f" {a_},"
        lines.append(line.rstrip(","))
    print("\n".join(lines))
    return 0


def cmd_release(a):
    from experiment.scheduler import LocalProbe, ReleaseRefused, WorkQueue, release_eval_unit
    ev = json.loads(a.evidence)
    try:
        if a.unit_key:
            ex = _experiment(a)
            plan = ex.plan(a.stage)
            r = release_eval_unit(ex._sdir(a.stage) / "run", plan["plan_id"], a.unit_key, ev, LocalProbe(), a.by)
        else:
            ex = _experiment(a)
            r = WorkQueue(ex._sdir("streams") / "queue", ex.stream_items()).release(a.item, ev, LocalProbe(), a.by)
    except ReleaseRefused as e:
        return out({"refused": str(e)}, 3)
    return out({"released": r})


def cmd_analyze(a):
    from analysis import rq2_analysis as RA
    from analysis.rq2_analysis import load_committed
    ex = _experiment(a)
    cfg = RA.AnalysisConfig(json.loads((WS / ex.cfg.configs["analysis"]).read_text(encoding="utf-8")), ex.register)
    plans, rows = [], []
    from evaluation import export as EX
    for kind in ("valuation", "heldout"):
        plan = json.loads((ex._sdir(kind) / "plan.json").read_bytes())
        com = {r["unit_key"]: r for r in load_committed(ex._sdir(kind) / "run", plan)}
        plans.append(plan)
        rows += EX.rows(plan, com)["rows"]
    rep = RA.analyse(rows, plans, cfg, register=ex.register)
    rep["inputs_sha256"] = ex.analysis_inputs_sha256()
    p = ex._sdir("analysis") / "report.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rep, indent=1, default=str), encoding="utf-8")
    return out({"report": str(p.relative_to(WS)), "contrasts": sorted(rep["contrasts"])})


def main():
    ap = argparse.ArgumentParser(prog="rq2ctl")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("verify")
    s.add_argument("--allow-dirty", action="store_true", help="development only; never for deployment")
    sub.add_parser("deps")
    s = sub.add_parser("discover")
    s.add_argument("rest", nargs=argparse.REMAINDER)
    s = sub.add_parser("workers")
    s.add_argument("--config", required=True)
    s.add_argument("--measure", action="store_true")
    for name in ("preflight",):
        s = sub.add_parser(name)
        for k in ("--workers", "--deploy", "--worker"):
            s.add_argument(k, required=True)
    s = sub.add_parser("pilot")
    s.add_argument("config")
    s.add_argument("gate")
    s = sub.add_parser("budget")
    s.add_argument("--measured-reports", nargs="*")
    s.add_argument("--hypothetical-seconds", type=float)
    s.add_argument("--rho", type=float, default=0.05)
    s.add_argument("--reservations")
    s.add_argument("--now", required=True)
    s.add_argument("--deadline", default="2026-12-19T23:59:00+00:00")
    s.add_argument("--analysis-reserve-hours", type=float, default=48.0)
    s.add_argument("--R", type=int, default=3)
    s.add_argument("--D", type=int, default=1)
    s.add_argument("--s", type=int, default=1)
    s.add_argument("--program", choices=("minimum", "stronger"), default="minimum")
    s.add_argument("--concurrent", action="store_true")
    for name in ("config", "build", "worker", "status", "release", "analyze"):
        s = sub.add_parser(name)
        s.add_argument("--experiment", required=True)
        s.add_argument("--root", required=True, help="runtime/... experiment root")
        if name == "config":
            s.add_argument("--bind", action="store_true")
        if name == "build":
            s.add_argument("stage", choices=("base_states", "native_states", "random_k"))
        if name == "worker":
            s.add_argument("stage", choices=("valuation", "streams", "heldout"))
            for k in ("--workers", "--deploy", "--worker"):
                s.add_argument(k, required=True)
            s.add_argument("--max-units", type=int)
            s.add_argument("--recover", action="store_true")
        if name == "status":
            s.add_argument("--json", action="store_true")
        if name == "release":
            s.add_argument("--stage", choices=("valuation", "heldout"))
            s.add_argument("--unit-key")
            s.add_argument("--item")
            s.add_argument("--evidence", required=True, help='JSON, e.g. {"kind": "process-gone"}')
            s.add_argument("--by", required=True)
    a = ap.parse_args()
    return globals()[f"cmd_{a.cmd}"](a)


if __name__ == "__main__":
    sys.exit(main())
