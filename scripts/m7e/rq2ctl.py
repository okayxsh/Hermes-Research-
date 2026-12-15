"""rq2ctl (M7E) — the RQ2 operations command for deployment and execution. Extends the M7D rq2ctl (unchanged) and is
the ONLY command operators use from M7E on. Every subcommand checks its prerequisites and fails closed.

  verify          package identities M7A..M7E + pilot + RQ1 bundle import probe + Hermes zip + Python 3.14 + line endings;
                  in a git checkout: no uncommitted code; in an extracted deployment archive (--deployed): every file
                  equals DEPLOY_FILES.json and no code file is extra (the approvals register, a human record written
                  on the target, is reported instead of byte-checked)
  deps            pinned Hermes set (uv.lock) + the RQ2 ALFWorld set (deploy/requirements-rq2-py314.txt) vs this
                  interpreter; ALFWorld/TextWorld import probe; writes nothing
  discover        READ-ONLY environment discovery (M5S phase-A script): GPUs, processes, endpoints, disk, data, models
  workers         1..4-worker configuration vs approvals (static; --measure adds GPU presence on Linux)
  preflight       one worker's production preflight for one stage (endpoint, approvals, evidence vs MEASURED, digest, data)
  pilot           one M6 pilot gate (scripts/pilot/run_gate.py; never starts the next gate)
  tasks           write the real V task file / S pool file from recorded identifiers (H: counts + hashes only)
  budget          M7D deadline plan from MEASURED pilot timings (or labelled HYPOTHETICAL seconds)
  scenarios       M7E GPU-hours vs calendar scenarios (1-4 GPUs, 8h/16h/24h access, partial availability)
  config          experiment configuration, binding, missing approvals
  build           CPU stage: base_states | native_states | random_k
  worker          one worker on one stage (valuation | streams | heldout); production StageBackend, fail-closed;
                  --synthetic-transport (synthetic-validation experiments ONLY) = injected transport rehearsal
  freeze-manifest compute the protocol-freeze CANDIDATE hash (freezes nothing; a human approval naming it does) and
                  report whether a confirmatory freeze currently verifies (`confirmatory_freeze`)
  heldout-check   evaluate every held-out authorisation gate WITHOUT opening valid_unseen
  status          compact progress (phone-friendly) or --json
  release         release a dead worker's claim with evidence (process-gone | operator-attestation), never by timeout
  export          analysis-ready exports + analysis + tables + figure + completeness (all stages verified complete)
Confirmatory (experimental) experiments: build, worker and export need --deploy and refuse unless the protocol freeze
verifies (production.protocol_freeze). A malformed approvals register refuses every confirmatory command.
Exit codes: 0 ok, 2 failed check, 3 refused (prerequisite missing), 4 worker halted before an episode (safe to recover).
Usage: sh scripts/m7e/rq2.sh <subcommand> [options]   (nice -n 19, Python 3.14, -E -B)
"""
import argparse, contextlib, hashlib, importlib.util, json, os, platform, subprocess, sys
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
sys.path.insert(0, str(WS / "src"))
_spec = importlib.util.spec_from_file_location("rq2ctl_m7d", WS / "scripts" / "m7d" / "rq2ctl.py")
D = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(D)
out = D.out
PACKAGE_BUILDERS = {**D.PACKAGE_BUILDERS, "M7E": "scripts/m7e/build_package_manifest.py"}
SYNTH_BANNER = "SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE"


# ------------------------------------------------------------------ verify / deps
# The researcher records approvals in this file ON THE TARGET, so it legitimately changes after deployment. It is reported
# (as deployed / changed) but is not part of code integrity; it must still exist. Every other deployed file is byte-checked.
MUTABLE_RECORDS = ("manifests/RQ2_APPROVALS.json",)


def _deployed_errors() -> dict:
    man_p = WS / "DEPLOY_FILES.json"
    if not man_p.exists():
        return {"errors": ["DEPLOY_FILES.json missing: not an extracted deployment archive"]}
    man = json.loads(man_p.read_text(encoding="utf-8"))
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()   # noqa: E731
    bad = [rel for rel, h in man["files"].items()
           if rel not in MUTABLE_RECORDS and (not (WS / rel).is_file() or sha(WS / rel) != h)]
    records = {rel: ("MISSING" if not (WS / rel).is_file() else "as deployed" if sha(WS / rel) == man["files"][rel]
                     else "changed since deployment (human approval records; not part of code integrity)")
               for rel in MUTABLE_RECORDS if rel in man["files"]}
    extra = []
    for top in ("src", "scripts", "bundles", "manifests", "tests"):
        for p in (WS / top).rglob("*"):
            if p.is_file() and "__pycache__" not in p.parts and p.relative_to(WS).as_posix() not in man["files"]:
                extra.append(p.relative_to(WS).as_posix())
    return {"files": len(man["files"]), "mismatched_or_missing": bad[:20], "extra_code_files": extra[:20],
            "mutable_records": records,
            "errors": (["deployment files differ from DEPLOY_FILES.json"] if bad else [])
                      + (["extra code files present"] if extra else [])
                      + [f"{rel} is missing" for rel, s in records.items() if s == "MISSING"]}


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
        ok = D._load_builder(rel).current()["identity_sha256"] == json.loads(man_p.read_text(encoding="utf-8"))["identity_sha256"]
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
    if a.deployed:
        res["deployed_files"] = _deployed_errors()
        bad += res["deployed_files"]["errors"]
    else:
        g = subprocess.run(["git", "-C", str(WS), "status", "--porcelain", "--", *D.CODE_PATHS], capture_output=True, text=True)
        res["git_head"] = subprocess.run(["git", "-C", str(WS), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        res["uncommitted_code"] = g.stdout.splitlines()[:20]
        if g.returncode != 0 or (res["uncommitted_code"] and not a.allow_dirty):
            bad.append("code differs from the committed version (deploy only committed code), or not a git checkout "
                       "(use --deployed for an extracted archive)")
    probe = ("import sys, json; sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1])\n"
             "import m4b.env_bridge\nfrom pilot import rq1_bundle as B\nr = B.loaded_report()\n"
             "i = B._STATE['installed'] or {}\n"
             "print(json.dumps({'ok': r['ok'], 'modules': len(r['modules']), 'files': i.get('files'), "
             "'root': i.get('bundle_root'), 'errors': r['errors'][:3]}))")
    bp = subprocess.run([sys.executable, "-I", "-B", "-c", probe, str(WS / "src")], capture_output=True, text=True)
    try:
        res["rq1_bundle_import"] = json.loads(bp.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        res["rq1_bundle_import"] = {"ok": False, "stderr": bp.stderr[-300:]}
    rb = res["rq1_bundle_import"]
    if not rb.get("ok") or rb.get("files") != 22 or not Path(str(rb.get("root") or "/nonexistent")).resolve().is_relative_to(WS):
        bad.append("RQ1 bundle import probe failed (22 modules from THIS tree required; line endings changed in transfer?)")
    if a.deployed:      # no git attributes in an archive: byte-exactness is proven by DEPLOY_FILES.json + package identities
        res["line_endings"] = "covered by the byte-exact DEPLOY_FILES.json and package-identity checks"
    else:
        eol = subprocess.run([sys.executable, "-E", "-B", str(WS / "scripts/m7b/check_line_endings.py")], capture_output=True, text=True)
        res["line_endings"] = "ok" if '"verdict": "OK"' in eol.stdout and "MISMATCH" not in eol.stdout else eol.stdout[-400:]
        if res["line_endings"] != "ok":
            bad.append("line-ending check failed")
    res["platform"] = platform.platform()
    return out({"verify": res, "failed": bad}, 2 if bad else 0)


def cmd_deps(a):
    from pilot import identity as ID
    pins = ID.pinned_versions(WS / ".cache" / "hermes-bf0203a7.zip")
    lock = {}
    for line in (WS / "deploy" / "requirements-rq2-py314.txt").read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if "==" in line:
            k, v = line.split("==", 1)
            lock[k.strip().lower().replace("_", "-")] = v.split(";")[0].strip()
    probe = ("import json, importlib.metadata as M\nout={}\nfor d in M.distributions():\n"
             " out[d.metadata['Name'].lower().replace('_','-')] = d.version\nprint(json.dumps(out))")
    p = subprocess.run([sys.executable, "-E", "-B", "-c", probe], capture_output=True, text=True)
    have = json.loads(p.stdout) if p.returncode == 0 else {}
    hermes_bad = {k: {"pinned": v, "installed": have.get(k.lower().replace("_", "-"))} for k, v in pins.items()
                  if v and have.get(k.lower().replace("_", "-")) != v}
    rq2_bad = {k: {"locked": v, "installed": have.get(k)} for k, v in lock.items() if have.get(k) != v}
    imp = subprocess.run([sys.executable, "-E", "-B", "-c",
                          "import sys; sys.path[:0]=sys.argv[1:3]; import openai, httpx, yaml, pydantic; import run_agent; print('hermes ok')",
                          str(D.HERMES), str(WS / ".deps/py314-h0225")], capture_output=True, text=True)
    alf = subprocess.run([sys.executable, "-E", "-B", "-c",
                          "import alfworld, textworld; from alfworld.agents.environment.alfred_tw_env import AlfredTWEnv; "
                          "print('alfworld ok', textworld.__version__)"], capture_output=True, text=True)
    ok = not hermes_bad and not rq2_bad and "hermes ok" in imp.stdout and "alfworld ok" in alf.stdout
    return out({"python": platform.python_version(), "hermes_pins_mismatched": hermes_bad, "rq2_lock_mismatched": rq2_bad,
                "hermes_import": imp.stdout.strip() or imp.stderr[-300:],
                "alfworld_import": alf.stdout.strip() or alf.stderr[-300:],
                "install_hint": "python3.14 -m venv <rq2-venv>; <rq2-venv>/bin/pip install --require-hashes is not used "
                                "(no hashes recorded): install EXACTLY deploy/requirements-rq2-py314.txt after its approval",
                "verdict": "OK" if ok else "NOT READY"}, 0 if ok else 2)


# ------------------------------------------------------------------ experiment + backends
def _experiment(a):
    D.hermes_path()
    from corpus import library_state as LS
    from corpus.condition_builder import NativeHermes, StateBuilder
    from experiment.controller import ExperimentError
    from experiment.controller_e import ExperimentConfigE, ExperimentE
    from production import protocol_freeze as PF
    raw = json.loads((WS / a.experiment).read_text(encoding="utf-8"))
    reg, rerr = PF.read_register(WS)
    if rerr and raw.get("designation") == "experimental":
        raise ExperimentError(f"approvals register unusable for a confirmatory experiment: {rerr[:4]}")
    cfg = ExperimentConfigE(raw, reg)
    corpus = LS.Corpus.load(WS)
    scfg = LS.StateConfig.from_dict(json.loads((WS / cfg.configs["state"]).read_text(encoding="utf-8")), corpus)
    root = WS / a.root
    builder = StateBuilder(WS, root / "m7a", corpus, scfg, NativeHermes())
    deploy = _deploy(a) if getattr(a, "deploy", None) else None
    return ExperimentE(WS, root, cfg, builder=builder, native=builder.n, corpus=corpus, register=reg, deploy=deploy)


D._experiment = _experiment                       # M7D status/config/build/release now use the M7E controller


def _deploy(a):
    return json.loads((WS / a.deploy).read_text(encoding="utf-8"))


def _stage_backend(a, stage, register=None):
    from experiment import workers as W
    from production.stage_backend import StageBackend
    wc = W.load(WS, a.workers)
    reg = register if register is not None else D._register()
    errs = W.validate(wc, reg)
    if errs:
        raise SystemExit(out({"refused": "workers configuration invalid", "errors": errs}, 3))
    w = next((x for x in wc["workers"] if x["worker_id"] == a.worker), None)
    if w is None:
        raise SystemExit(out({"refused": f"worker {a.worker} not configured"}, 3))
    return StageBackend(WS, w, {**_deploy(a), "rq1_endpoints": wc["rq1"]["endpoints"]}, reg, stage=stage), w


def cmd_preflight(a):
    D.hermes_path()
    be, _ = _stage_backend(a, a.stage)
    if a.stage == "heldout":
        return out({"refused": "held-out preflight runs inside `heldout-check` / the held-out worker (needs the authorisation)"}, 3)
    errs = be.preflight_errors()
    return out({"worker": a.worker, "stage": a.stage, "preflight_errors": errs, "verdict": "PASS" if not errs else "REFUSED"},
               3 if errs else 0)


def cmd_worker(a):
    from experiment.controller import ExperimentError
    from experiment.scheduler import LocalProbe, register_worker
    from pilot import isolation as ISO
    from pilot.model_adapter import NetworkPolicy
    from production.backends import BackendRefused, WorkerHalt
    from production.heldout import HeldoutRefused
    ex = _experiment(a)
    try:
        ex.bind()
        if a.synthetic_transport:
            if ex.cfg.designation != "synthetic-validation":
                return out({"refused": "--synthetic-transport is only for synthetic-validation experiments"}, 3)
            from production import synthetic_transport as ST
            rt = (WS / "runtime" / "synthetic-workers" / ex.cfg.id / a.worker).resolve()
            be, w, _, _ = ST.backend(WS, a.stage, a.worker, rt)
            rq1 = be.d["rq1_endpoints"]
        else:
            if a.stage == "heldout" and ex.real_heldout():
                be0, w = _stage_backend(a, "heldout")
                authz = ex.authorize_heldout(deploy=_deploy(a), digest=be0.digest)
                be, w = _stage_backend(a, "heldout")
                be.authz = authz
            else:
                be, w = _stage_backend(a, a.stage)
            rq1 = be.d["rq1_endpoints"]
        u = ISO.parse_endpoint(w["endpoint"])
        NetworkPolicy([(u["host"], u["port"])], ISO.prohibited_socket_addresses({"isolation": {"prohibited_endpoints": rq1}})).install()
        user = (WS / w["runtime_root"] / "user").resolve()
        user.relative_to((WS / "runtime").resolve())
        user.mkdir(parents=True, exist_ok=True)
        os.environ.update({"HOME": str(user), "USERPROFILE": str(user)})
        probe = LocalProbe()
        if a.stage in ("valuation", "heldout"):
            rn = ex.eval_runner(a.stage, a.worker, be)
            register_worker(rn.root, rn.plan["plan_id"], a.worker, probe.me(), w["gpu_uuid"], w["endpoint"])
            with contextlib.redirect_stdout(sys.stderr):      # Hermes display output -> stderr; stdout = one JSON result
                res = rn.run(recover=a.recover, max_units=a.max_units)
            return out({"stage": a.stage, "worker": a.worker, "synthetic": be.synthetic, "result": res,
                        "banner": SYNTH_BANNER if be.synthetic else None})
        q = ex.stream_queue()
        me = {"worker": a.worker, **probe.me(), "gpu": w["gpu_uuid"], "endpoint": w["endpoint"], "recover": a.recover}
        item = q.next_for(me)
        if item is None:
            return out({"streams": "nothing to claim"})
        with contextlib.redirect_stdout(sys.stderr):
            res = ex.run_stream_item(q, item, me, ex.stream_runner_factory(be))
        return out({"stage": "streams", "worker": a.worker, "item": item, "synthetic": be.synthetic,
                    "terminal_record_sha256": res.get("terminal", {}).get("record_sha256"),
                    "banner": SYNTH_BANNER if be.synthetic else None})
    except WorkerHalt as e:
        return out({"halted": str(e)[:500], "next": "fix the cause, then rerun this command with --recover"}, 4)
    except (BackendRefused, HeldoutRefused, ExperimentError) as e:
        return out({"refused": str(e)[:800]}, 3)


def cmd_tasks(a):
    from production import tasks as T
    try:
        r = T.write(WS, a.kind, a.out)
    except T.TaskFileError as e:
        return out({"refused": str(e)}, 3)
    return out(r)


def cmd_freeze_manifest(a):
    from production import heldout as HO
    from production import protocol_freeze as PF
    ex = _experiment(a)
    fm = HO.freeze_manifest(ex, _deploy(a))
    p = ex.dir / "FREEZE_CANDIDATE.json"
    ex.dir.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(fm, indent=1) + "\n", encoding="utf-8", newline="\n")
    errs, ctx = PF.freeze_errors(ex, _deploy(a))
    verdict = ("not required (synthetic-validation)" if not ctx["required"] else
               {"verdict": "FROZEN" if not errs else "NOT FROZEN", "approval_id": ctx.get("approval_id"), "errors": errs[:12]})
    return out({"freeze_candidate": str(p.relative_to(WS)), "freeze_sha256": fm["freeze_sha256"],
                "experiment_id": ex.cfg.id, "confirmatory_freeze": verdict,
                "note": "Computing this hash freezes nothing. The researcher freezes by recording a protocol-freeze approval "
                        "whose decision names BOTH the experiment_id and this hash. Any later change to a listed file "
                        "changes the hash and voids that approval. Confirmatory commands refuse until the verdict is FROZEN."})


def cmd_heldout_check(a):
    from evaluation.provenance import require_experimental_lineage
    from production import heldout as HO
    ex = _experiment(a)
    be, _ = _stage_backend(a, "heldout")
    dep = [d for d in ex.deps("heldout") if ex.stage_status(d)["status"] != "complete"]
    if dep:
        return out({"heldout": "BLOCKED", "incomplete_dependencies": dep}, 3)
    plan = ex.plan("heldout")
    lin = require_experimental_lineage(plan=plan, cfg=ex.hcfg, store=ex.b.store, records=ex.records(),
                                       register=ex.register, main_factory=None)
    from production import protocol_freeze as PF
    errs, ctx = HO.authorization_errors(ex, plan, deploy=_deploy(a), digest=be.digest, lineage_errors=lin)
    ferr, _ = PF.freeze_errors(ex, _deploy(a), digest=be.digest)
    errs += [f"freeze: {e}" for e in ferr if e not in errs]
    return out({"heldout": "AUTHORISABLE" if not errs else "REFUSED", "errors": errs, "plan_sha256": plan["plan_sha256"],
                "freeze_sha256": ctx.get("freeze_sha256"), "task_file_sha256": ctx.get("task_file_sha256"),
                "note": "valid_unseen was NOT opened; the A9 decision must name plan_sha256, task_file_sha256 and "
                        "deploy.alfworld.expected_heldout_index_identity verbatim"}, 0 if not errs else 3)


def cmd_export(a):
    from analysis import rq2_analysis as RA
    from experiment.controller import ExperimentError
    ex = _experiment(a)
    try:
        cfg = RA.AnalysisConfig(json.loads((WS / ex.cfg.configs["analysis"]).read_text(encoding="utf-8")), ex.register)
        if cfg.designation != ex.cfg.designation:
            return out({"refused": "analysis configuration designation differs from the experiment's"}, 3)
        r = ex.export_results(cfg)
    except (ExperimentError, RA.AnalysisError) as e:
        return out({"refused": str(e)[:800]}, 3)
    return out(r)


def cmd_scenarios(a):
    from experiment import budget as B
    from experiment import scenarios as SC
    meas = None
    if a.measured_reports:
        walls = []
        for rp in a.measured_reports:
            rep = json.loads((WS / rp).read_text(encoding="utf-8"))
            walls += [t["wall_seconds"] for t in rep.get("timings") or rep.get("episode_timings") or []
                      if isinstance(t.get("wall_seconds"), (int, float))]
        meas = B.measured_throughput(walls, 0.0)
        if meas["source"] != "measured":
            return out({"refused": "fewer than 5 measured episode timings", "throughput": meas}, 3)
    t = SC.table(WS, start_utc=a.start, final_utc=a.final, reserve_hours=a.reserve_hours, measured=meas)
    if a.out:
        p = (WS / a.out).resolve()
        p.relative_to(WS.resolve())
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(t, indent=1) + "\n", encoding="utf-8", newline="\n")
    if a.json:
        return out(t)
    rows = [s for s in t["scenarios"] if s["availability"] == 1.0 and s["rho"] == 0.05]
    print(f"experiment cutoff {t['experiment_cutoff_utc'][:16]} ({t['throughput_source']}; rho 0.05, full availability)")
    for r in rows:
        best = r["by_lambda"].get(str(r["chosen_lambda"])) if r["chosen_lambda"] else r["by_lambda"]["0.5"]
        print(f"  {r['source'][:4]} {r['seconds_per_episode']:>5.0f}s {r['gpus']}GPU {r['access']:<20} "
              f"{r['verdict']:<28} {best['calendar_days']:>5}d gpu-h {best['gpu_hours']}")
    return 0


def main():
    ap = argparse.ArgumentParser(prog="rq2ctl")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("verify")
    s.add_argument("--allow-dirty", action="store_true", help="development only; never for deployment")
    s.add_argument("--deployed", action="store_true", help="extracted deployment archive (no git): verify DEPLOY_FILES.json")
    sub.add_parser("deps")
    s = sub.add_parser("discover")
    s.add_argument("rest", nargs=argparse.REMAINDER)
    s = sub.add_parser("workers")
    s.add_argument("--config", required=True)
    s.add_argument("--measure", action="store_true")
    s = sub.add_parser("preflight")
    for k in ("--workers", "--deploy", "--worker"):
        s.add_argument(k, required=True)
    s.add_argument("--stage", choices=("valuation", "streams", "heldout"), default="valuation")
    s = sub.add_parser("pilot")
    s.add_argument("config")
    s.add_argument("gate")
    s = sub.add_parser("tasks")
    s.add_argument("kind", choices=("valuation", "streams", "heldout"))
    s.add_argument("--out", required=True)
    s = sub.add_parser("budget")
    s.add_argument("--measured-reports", nargs="*")
    s.add_argument("--hypothetical-seconds", type=float)
    s.add_argument("--rho", type=float, default=0.05)
    s.add_argument("--reservations")
    s.add_argument("--now", required=True)
    s.add_argument("--deadline", default="2026-12-19T23:59:00+00:00")
    s.add_argument("--analysis-reserve-hours", type=float, default=96.0)
    s.add_argument("--R", type=int, default=3)
    s.add_argument("--D", type=int, default=1)
    s.add_argument("--s", type=int, default=1)
    s.add_argument("--program", choices=("minimum", "stronger"), default="minimum")
    s.add_argument("--concurrent", action="store_true")
    s = sub.add_parser("scenarios")
    s.add_argument("--measured-reports", nargs="*")
    s.add_argument("--start", default="2026-12-05T08:00:00+00:00")
    s.add_argument("--final", default="2026-12-19T23:59:00+00:00")
    s.add_argument("--reserve-hours", type=float, default=96.0)
    s.add_argument("--out")
    s.add_argument("--json", action="store_true")
    for name in ("config", "build", "worker", "status", "release", "export", "freeze-manifest", "heldout-check"):
        s = sub.add_parser(name)
        s.add_argument("--experiment", required=True)
        s.add_argument("--root", required=True, help="runtime/... experiment root")
        if name == "config":
            s.add_argument("--bind", action="store_true")
        if name == "build":
            s.add_argument("stage", choices=("base_states", "native_states", "random_k"))
        if name in ("build", "export"):
            s.add_argument("--deploy", help="deployment record; REQUIRED for a confirmatory (experimental) experiment")
        if name == "worker":
            s.add_argument("stage", choices=("valuation", "streams", "heldout"))
            s.add_argument("--worker", required=True)
            s.add_argument("--workers")
            s.add_argument("--deploy")
            s.add_argument("--max-units", type=int)
            s.add_argument("--recover", action="store_true")
            s.add_argument("--synthetic-transport", action="store_true",
                           help="injected transport rehearsal; synthetic-validation experiments only")
        if name in ("freeze-manifest", "heldout-check"):
            s.add_argument("--deploy", required=True)
        if name == "heldout-check":
            s.add_argument("--workers", required=True)
            s.add_argument("--worker", required=True)
        if name == "status":
            s.add_argument("--json", action="store_true")
        if name == "release":
            s.add_argument("--stage", choices=("valuation", "heldout"))
            s.add_argument("--unit-key")
            s.add_argument("--item")
            s.add_argument("--evidence", required=True, help='JSON, e.g. {"kind": "process-gone"}')
            s.add_argument("--by", required=True)
    a = ap.parse_args()
    if a.cmd == "worker" and not a.synthetic_transport and not (a.workers and a.deploy):
        return out({"refused": "worker needs --workers and --deploy (or --synthetic-transport for a synthetic rehearsal)"}, 3)
    fn = globals().get(f"cmd_{a.cmd.replace('-', '_')}") or getattr(D, f"cmd_{a.cmd}")
    from corpus.library_state import StateError
    from evaluation.plan import PlanError
    from experiment.controller import ExperimentError
    from streams.schedule import ScheduleError
    try:
        return fn(a)
    except (ExperimentError, PlanError, StateError, ScheduleError) as e:
        return out({"refused": f"{type(e).__name__}: {str(e)[:800]}"}, 3)


if __name__ == "__main__":
    sys.exit(main())
