"""RQ2 GPU-pilot gate runner (M5P, hardened in M5R and M5S). Runs EXACTLY ONE gate per invocation; never starts the next one.

Usage (one process at a time, low priority):
  python -E scripts/pilot/run_gate.py <config.json> <G0|G1|...|G8>
  python -E scripts/pilot/run_gate.py <config.json> --status
  python -E scripts/pilot/run_gate.py <config.json> --record-amendment "<reason>" "<approver>"
Internal (spawned by G7 only):  ... <config.json> --g7-child <attempt-dir> <kill|resume>

Order of checks on EVERY invocation (fail closed; exit 3 = refused before any work):
  1. executed code == the package manifest named by pilot.code_identity.MANIFEST (M5S)
  2. university mode: endpoint safety (placeholder / default port 11434 / approved mismatch / RQ1 collision)
     BEFORE any network policy, import of Hermes or request    (pilot.isolation)
  3. network allow-list = approved endpoint only; RQ1 endpoints always denied
  4. run state bound to config hash AND code identity (changes need a new run id or a recorded amendment)
  5. university live gates (G2 G4 G6 G7): approvals register, isolation evidence and MEASURED server/GPU identity
  6. G4/G6/G7: G2's context/GPU preflight must be PASS and the loaded model is re-checked right before starting
  7. (M5S) positive GPU placement: the RQ2 server must be bound to the approved GPU UUID (G0 and every live gate);
     residency on that UUID is verified around the first controlled load at G2 and re-checked (or re-verified around
     a reload) before G4/G6/G7. Residency is never claimed before a load.        (pilot.gpu_placement)
Exit codes: 0 PASS/PARTIAL, 2 FAIL/ERROR, 3 REFUSED/BLOCKED.
"""
import hashlib, json, os, re, shutil, subprocess, sys, time, traceback, urllib.request, uuid
from datetime import timedelta
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
ORIG_HOME = Path.home()                                  # captured BEFORE HOME/USERPROFILE are redirected
sys.dont_write_bytecode = True
sys.path.insert(0, str(WS / "src"))
from pilot import gates as GT                           # noqa: E402
from pilot import identity as ID                        # noqa: E402
from pilot import isolation as ISO                      # noqa: E402
from pilot import code_identity as CI                   # noqa: E402
from pilot import context_preflight as CP               # noqa: E402
from pilot import gpu_placement as GP                   # noqa: E402
from pilot.model_adapter import (CallRecorder, EndpointConfig, KILL_EXIT_CODE, NetworkPolicy, endpoint_identity,  # noqa: E402
                                 hermes_config_yaml, served_context, split_realtime, contract_check)
from m4b.eventlog import atomic_write_json, atomic_write_bytes  # noqa: E402

RUNTIME = WS / "runtime" / "pilot"
HOME, PARK, CWD, USER = RUNTIME / "home", RUNTIME / "parking", RUNTIME / "cwd", RUNTIME / "user"
M2_CLEAN = WS / "results" / "m2" / "run-A-1" / "home" / "skills"
FIXTURE_TASK, FIXTURE_PREFER = "fake-pick-and-place-m4b", ["go to countertop 1", "take target", "complete task"]
MOCK_BASE = "http://127.0.0.1:9/v1"                      # never contacted: the mock client replaces the SDK client
EXPECTED_TOOLS = ["alfworld_status", "alfworld_step", "skill_manage", "skill_view", "skills_list"]
G1_EXPECTED = {"m1": {"PASS": 35, "run": 35}, "m3-s1": {"PASS": 7}, "m3-s3": {"PASS": 9}, "m3-parity": {"PASS": 5},
               "m4a": {"PASS": 9}, "m4b": {"PASS": 16}}
PLUGINS = {"rq2-alfworld": ("RQ2 pilot in-process bridge to RQ1 ALFWorld tools.", "m4b.alfworld_plugin"),
           "rq2-library-guard": ("RQ2 pilot: vetoes skill_manage (read-only skill library).", "pilot.library_guard_plugin")}
THINKING_POLICIES = ("native-default-record", "approved-override")


# ------------------------------------------------------------------ configuration
def load_config(path):
    raw = Path(path).read_bytes()
    cfg = json.loads(raw)
    errs = []
    if cfg.get("schema") != "rq2-pilot-config-v1":
        errs.append("schema must be rq2-pilot-config-v1")
    e = dict(cfg["endpoint"])
    approved = e.pop("approved_digest", None)
    ep = EndpointConfig(**e)
    errs += ep.validate()
    mode = cfg.get("mode")
    if mode == "university-pilot":
        if ep.kind != "ollama" or cfg["alfworld"]["kind"] != "real":
            errs.append("university-pilot requires endpoint.kind=ollama and alfworld.kind=real")
        if not (isinstance(approved, str) and re.fullmatch(r"[0-9a-f]{64}", approved)):
            errs.append(f"endpoint.approved_digest is {approved!r}: the full 64-hex Ollama digest approved under D2 is required")
        if (cfg.get("thinking") or {}).get("policy") not in THINKING_POLICIES:
            errs.append(f"thinking.policy must be one of {THINKING_POLICIES} (approval area thinking-mode)")
    elif mode == "offline-validation":
        if ep.kind != "mock" or cfg["alfworld"]["kind"] != "fake" or ep.base_url != MOCK_BASE:
            errs.append(f"offline-validation requires endpoint.kind=mock, base_url={MOCK_BASE} and alfworld.kind=fake")
    else:
        errs.append(f"unknown mode {mode!r}")
    if len(cfg.get("pilot_tasks", [])) != 6 or any(not t.startswith("valid_seen:") for t in cfg.get("pilot_tasks", [])):
        errs.append("pilot_tasks must be the 6 valid_seen pool-P tasks")
    return cfg, ep, approved, errs, hashlib.sha256(raw).hexdigest()


def wspath(p):
    q = Path(p)
    return q if q.is_absolute() else (WS / q).resolve()


def hermes_src(cfg):
    return str(wspath(cfg["hermes_zip"]) / f"hermes-agent-{ID.HERMES_COMMIT}")


def model_label(cfg, ep, approved):
    if ep.kind == "mock":
        from pilot.mock_endpoint import LABEL
        return LABEL
    return f"ollama:{ep.model} @ {ep.base_url} (approved digest {approved})"


def low_priority_kwargs():
    if os.name == "nt":
        return {"creationflags": 0x00000040}                 # IDLE_PRIORITY_CLASS
    return {"preexec_fn": lambda: os.nice(10)}


def make_http(ep):
    """GET/POST helpers that refuse anything but the 4 allow-listed requests to the approved endpoint."""
    def fetch_json(url, timeout=15):
        ISO.check_request("GET", url, ep.base_url)
        with urllib.request.urlopen(url, timeout=timeout) as r:     # noqa: S310 - allow-listed endpoint only
            return json.loads(r.read().decode("utf-8"))

    def post_json(url, payload, timeout=600):
        ISO.check_request("POST", url, ep.base_url)
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:     # noqa: S310
            return json.loads(r.read().decode("utf-8"))
    return fetch_json, post_json


def root_url(ep):
    u = ep.base_url.rstrip("/")
    return u[:-3] if u.endswith("/v1") else u


def evidence_for(cfg):
    p = (cfg.get("isolation") or {}).get("evidence_file")
    if ISO.is_placeholder(p):
        return None, "isolation.evidence_file not set"
    path = wspath(p)
    try:
        path.relative_to(WS)
    except ValueError:
        return None, "isolation.evidence_file must be inside rq2-workspace"
    ev = ISO.load_json(path)
    return ev, None if ev is not None else f"isolation evidence file unreadable: {p}"


def rq1_local_ports(cfg):
    ports = []
    for p in (cfg.get("isolation") or {}).get("prohibited_endpoints") or []:
        try:
            pe = ISO.parse_endpoint(p)
            if ISO.canonical_host(pe["host"]) == ISO.LOCAL:
                ports.append(pe["port"])
        except ISO.IsolationRefused:
            continue
    return ports


def live_preflight_errors(cfg, ep):
    """University live-inference precondition: recorded approvals + declared isolation evidence that matches the
    MEASURED server process and GPU usage. Any gap refuses the gate."""
    reg = ISO.load_json(WS / "manifests" / "RQ2_APPROVALS.json") or {}
    errs = ISO.approvals_errors(cfg, reg)
    ev, msg = evidence_for(cfg)
    if msg:
        return errs + [msg]
    port = ISO.parse_endpoint(ep.base_url)["port"]
    errs += ISO.evidence_errors(ev, port)
    errs += GP.config_errors(ev, reg, cfg.get("approvals") or {})          # M5S: approved UUID named in the approval
    if not errs:
        measured = ISO.collect_measurements(port, rq1_local_ports(cfg))
        errs += ISO.measurement_errors(ev, measured, ep.num_ctx)
        errs += GP.binding_errors(ev, measured)                           # M5S: server bound to exactly that UUID
    return errs


# ------------------------------------------------------------------ runtime (G2..G7)
def setup_runtime(cfg, ep):
    if RUNTIME.exists():
        RUNTIME.resolve().relative_to((WS / "runtime").resolve())
        shutil.rmtree(RUNTIME)
    for d in (HOME / "skills", PARK, CWD, USER):
        d.mkdir(parents=True)
    (HOME / "config.yaml").write_text(hermes_config_yaml(ep, tuple(PLUGINS)), encoding="utf-8")
    for name, (desc, module) in PLUGINS.items():
        plug = HOME / "plugins" / name
        plug.mkdir(parents=True)
        # description is JSON-quoted: an unquoted ': ' made Hermes silently skip the plugin (found by the M5R check)
        (plug / "plugin.yaml").write_text(f"name: {name}\nversion: \"0.2.0\"\ndescription: {json.dumps(desc)}\n",
                                          encoding="utf-8")
        (plug / "__init__.py").write_text(f'"""RQ2 user plugin loaded by Hermes\'s own plugin manager."""\n'
                                          f"from {module} import register  # noqa: F401\n", encoding="utf-8")
    slugs = sorted(p.name for p in M2_CLEAN.iterdir() if p.is_dir() and p.name.startswith("rq1-"))
    for i, s in enumerate(slugs, 1):
        (HOME / "skills" / s).mkdir()
        (HOME / "skills" / s / "SKILL.md").write_bytes((M2_CLEAN / s / "SKILL.md").read_bytes())
        if i % 10 == 0:
            time.sleep(0.3)
    os.environ.update({"HERMES_HOME": str(HOME), "HOME": str(USER), "USERPROFILE": str(USER), "RQ2_WS": str(WS)})
    for k in list(os.environ):
        if k.endswith("_API_KEY") or k.endswith("_TOKEN") or k.endswith("_BASE_URL") or k == "OLLAMA_HOST":
            del os.environ[k]
    extra = [hermes_src(cfg)] + ([str(wspath(cfg["deps_path"]))] if cfg.get("deps_path") else [])
    sys.path[:0] = extra


def hermes_stack(out=None):
    import types
    import tools.skill_usage as su
    from workload.virtual_clock import VirtualClock, bind_native_clock, EPOCH
    from m4b.conditions import ConditionManager
    from pilot import driver as DR, env_backends as EBK, session as PS, mock_endpoint as MK
    from pilot.library_guard import LibraryGuard
    slugs = sorted(p.name for p in (HOME / "skills").iterdir() if p.is_dir() and p.name.startswith("rq1-"))
    cond = ConditionManager(HOME, PARK, slugs, su, VirtualClock, bind_native_clock, EPOCH)
    frozen = cond.build(slugs[0])
    guard = LibraryGuard(HOME / "skills", RUNTIME)
    cond.restore("full")
    snap = guard.freeze("full")                          # the pilot uses only the FULL condition
    if out is not None:
        atomic_write_json(out / "library-snapshot-full.json", snap)
    return types.SimpleNamespace(su=su, VirtualClock=VirtualClock, EPOCH=EPOCH, cond=cond, frozen=frozen, DR=DR,
                                 EBK=EBK, PS=PS, MK=MK, slugs=slugs, guard=guard)


def make_bridge(cfg, st, log_root, kind):
    if kind == "fake":
        return st.EBK.fake_bridge(log_root), None
    br, report, _ = st.EBK.real_bridge(log_root, wspath(cfg["alfworld"]["data_dir"]),
                                        expected_identity=cfg["alfworld"]["expected_data_identity"])
    return br, report


def mock_endpoint(ep, **over):
    d = {k: getattr(ep, k) for k in ("temperature", "max_tokens", "num_ctx", "seed", "api_max_retries", "auto_recovery_cycles")}
    d.update(over)
    return EndpointConfig(base_url=MOCK_BASE, model="rq2-scripted-fake", kind="mock", **d)


def episode_specs(cfg, st, phase, tasks, *, action_limit, max_iterations, real, first_day=1):
    specs = []
    for i, t in enumerate(tasks):
        specs.append(st.DR.PilotEpisodeSpec(
            episode_id=f"{phase.lower()}-{i + 1:02d}", condition="full", env_task_id=t if real else FIXTURE_TASK,
            split="valid_seen" if real else "fixture", seed=0, action_limit=action_limit,
            virtual_time=st.EPOCH + timedelta(days=first_day + i), max_iterations=max_iterations, run_id=cfg["run_id"],
            phase=phase, identities={"hermes_commit": ID.HERMES_COMMIT, "intended_task_id": t,
                                     "intended_family": st.EBK.family_of_task_id(t),
                                     "condition_fingerprint_full": st.frozen["full"]["fingerprint"],
                                     "library_snapshot_sha256": st.guard.manifest("full")["snapshot_sha256"],
                                     "code_identity_sha256": os.environ.get("RQ2_PILOT_CODE_IDENTITY")}))
    return specs


def run_specs(cfg, st, ep, approved, bridge, out, items, *, kill_after=None):
    """items: [(spec, endpoint, policy-or-None)]. policy None => Hermes's real client (university)."""
    ckpt = st.DR.PilotCheckpoint(out / "checkpoint.json")
    results = []
    for spec, e, policy in items:
        rec = CallRecorder(kill_after_main_calls=kill_after)
        r = st.DR.run_pilot_episode(spec, bridge=bridge, conditions=st.cond, skill_usage=st.su, clock_cls=st.VirtualClock,
                                    out_dir=out / "episodes", ckpt=ckpt, cwd=str(CWD), endpoint=e, recorder=rec,
                                    model_label=model_label(cfg, e, approved), data_class=GT.MODES[cfg["mode"]],
                                    main_factory=None if policy is None else st.MK.factory(policy),
                                    skills_root=HOME / "skills", library_guard=st.guard)
        results.append(r)
    return results, ckpt


def faults(cfg, key, i):
    return {int(k): v for k, v in cfg.get("offline_mock", {}).get(key, {}).get(str(i), {}).items()}


def placement_snapshot(cfg, ep, fetch_json):
    """Measured server/GPU state + /api/ps at this instant (read-only)."""
    port = ISO.parse_endpoint(ep.base_url)["port"]
    return GP.snapshot(ISO.collect_measurements(port, rq1_local_ports(cfg)), fetch_json(root_url(ep) + "/api/ps"),
                       ep.model, GT.now_utc())


def live_episode_guard(cfg, ep, approved, state, evidence_sink=None):
    """G4/G6/G7 (university): G2 preflight (context + offload + positive GPU placement) must be PASS; re-check the
    loaded model and its placement right before starting. A reload (model unloaded since G2) is a new controlled load:
    placement is re-verified from before/after snapshots around it. Evidence goes to evidence_sink (gate report)."""
    g2 = json.loads((WS / state.data["gates"]["G2"]["report"]).read_text(encoding="utf-8"))
    pf = g2.get("context_gpu_preflight") or {}
    if pf.get("verdict") != "PASS":
        return ["G2 context/GPU/model preflight is not PASS"]
    g2_placement = pf.get("gpu_placement") or {}
    if g2_placement.get("verdict") != "PASS":
        return ["G2 positive GPU placement is not PASS"]
    ev, msg = evidence_for(cfg)
    if msg:
        return [msg]
    sink = evidence_sink if evidence_sink is not None else {}
    fetch_json, post_json = make_http(ep)
    before = placement_snapshot(cfg, ep, fetch_json)
    if not before["measured"].get("supported"):
        return ["server/GPU state not measurable before live episodes: placement cannot be verified"]
    errs = CP.recheck_loaded(before["ps"], ep.model, approved, ep.num_ctx)
    if errs and "not loaded" in errs[0]:      # warm-up: one 1-token request to the APPROVED server loads the model
        post_json(ep.base_url.rstrip("/") + "/chat/completions",
                  {"model": ep.model, "messages": [{"role": "user", "content": "ok"}], "max_tokens": 1,
                   "temperature": 0.0, "stream": False})
        after = placement_snapshot(cfg, ep, fetch_json)
        placement = GP.evaluate(evidence=ev, before=before, after=after, model=ep.model)
        sink.update({"kind": "reload-reverified", "before": before, "after": after, "placement": placement})
        errs = CP.recheck_loaded(fetch_json(root_url(ep) + "/api/ps"), ep.model, approved, ep.num_ctx)
        if placement["verdict"] != "PASS":
            errs.append("GPU placement after reload not positively verified: "
                        + ", ".join(k for k, v in placement["checks"].items() if not v))
    else:
        rec = GP.recheck(evidence=ev, g2_placement=g2_placement, current=before, model=ep.model)
        sink.update({"kind": "recheck-loaded", "snapshot": before, "placement_recheck_errors": rec})
        errs += rec
    return errs


# ------------------------------------------------------------------ gates
def g0(cfg, ep, approved, errs, out, state):
    uni = cfg["mode"] == "university-pilot"
    zp = wspath(cfg["hermes_zip"])
    checks, info = {}, {}
    info["config_errors"] = errs
    checks["configuration_valid"] = not errs
    info["code_identity_sha256"] = os.environ.get("RQ2_PILOT_CODE_IDENTITY")
    checks["code_identity_matches_package_manifest"] = bool(info["code_identity_sha256"])
    info["hermes"] = ID.hermes_identity(zp)
    checks["hermes_zip_is_verified_commit"] = info["hermes"].get("match") is True
    info["python"] = ID.python_identity()
    checks["python_supported"] = info["python"]["supported_by_hermes"]
    pinned = ID.pinned_versions(zp) if zp.is_file() else {}
    if cfg.get("deps_path"):                                  # private deps dir (laptop) holds dist-info too
        sys.path.insert(0, str(wspath(cfg["deps_path"])))
    inst = ID.installed_versions()
    info["dependencies"] = {"pinned_in_hermes_uv_lock": pinned, "installed": inst,
                            "mismatches_to_review": {n: [pinned.get(n), inst.get(n)] for n in pinned
                                                     if inst.get(n) and pinned.get(n) != inst.get(n)}}
    required = ["httpx", "pyyaml", "ruamel-yaml", "snowballstemmer"] + (["openai"] if uni else [])
    info["dependencies"]["required"] = required
    checks["required_packages_present"] = all(inst.get(n) for n in required)
    info["rq1_snapshot_sha256"] = ID.rq1_snapshot(wspath(cfg["rq1_repo"]))
    checks["valid_unseen_access_not_set"] = not os.environ.get("RQ1_VALID_UNSEEN_ACCESS")
    info["planned_hermes_home"] = ID.hermes_home_ok(str(HOME), WS)
    checks["hermes_home_inside_workspace"] = info["planned_hermes_home"]["inside_workspace"]
    info["user_hermes_dir_exists_pre"] = (ORIG_HOME / ".hermes").exists()
    if uni:
        reg = ISO.load_json(WS / "manifests" / "RQ2_APPROVALS.json") or {}
        info["approvals_errors"] = ISO.approvals_errors(cfg, reg)
        checks["approvals_recorded_for_all_four_areas"] = not info["approvals_errors"]
        ev, msg = evidence_for(cfg)
        port = ISO.parse_endpoint(ep.base_url)["port"]
        info["isolation_evidence_errors"] = [msg] if msg else ISO.evidence_errors(ev, port)
        checks["isolation_evidence_valid"] = not info["isolation_evidence_errors"]
        measured = ISO.collect_measurements(port, rq1_local_ports(cfg))
        info["measured_server_and_gpu"] = measured
        info["measurement_errors"] = ISO.measurement_errors(ev or {}, measured, ep.num_ctx)
        checks["running_server_and_gpu_match_evidence"] = not info["measurement_errors"]
        info["gpu_placement_config_errors"] = GP.config_errors(ev or {}, reg, cfg.get("approvals") or {})
        checks["approved_gpu_uuid_named_in_isolation_approval"] = not info["gpu_placement_config_errors"]
        info["gpu_binding_errors"] = GP.binding_errors(ev or {}, measured)
        checks["rq2_server_bound_to_approved_gpu_uuid"] = not info["gpu_binding_errors"]
        info["gpu_residency"] = ("NOT VERIFIABLE AT G0: no model is loaded. Residency on the approved UUID is verified "
                                 "around the first controlled load at G2 (pilot.gpu_placement).")
        fetch_json, _ = make_http(ep)
        info["ollama"] = endpoint_identity(ep.base_url, ep.model, fetch_json)
        checks["model_present_on_endpoint"] = info["ollama"]["model_present"]
        checks["model_digest_equals_approved"] = bool(info["ollama"]["digest"]) and info["ollama"]["digest"] == approved
        from pilot import env_backends as EBK
        try:
            import importlib.metadata as md
            info["alfworld_version"] = md.version("alfworld")
        except Exception as e:  # noqa: BLE001
            info["alfworld_version"] = f"absent ({type(e).__name__})"
        checks["alfworld_0_4_2"] = info["alfworld_version"] == "0.4.2"
        index = EBK.build_real_index(wspath(cfg["alfworld"]["data_dir"]))
        info["data_identity"] = index.identity
        checks["data_identity_matches_rq1_acquisition_freeze"] = index.identity == cfg["alfworld"]["expected_data_identity"]
        pools = json.loads((WS / "results" / "m5a" / "task-pool-analysis.json").read_text(encoding="utf-8"))["pools"]
        p_res = EBK.resolve_tasks(index, cfg["pilot_tasks"])
        v_res = EBK.resolve_tasks(index, pools["skill_value"]["task_ids"])
        info["pool_P"] = p_res
        info["pool_V_unresolved"] = {k: v for k, v in v_res.items() if not v["ok"]}
        checks["pool_P_all_loadable_one_per_family"] = (all(v["ok"] for v in p_res.values())
                                                        and len({v.get("family") for v in p_res.values()}) == 6)
        checks["pool_V_all_loadable"] = not info["pool_V_unresolved"]
        info["pool_H"] = "not checked: valid_unseen access is refused by design in the pilot (A9)"
    else:
        info["ollama"] = info["alfworld"] = info["isolation"] = \
            "not applicable (offline-validation: mock endpoint, fake environment)"
    prot = [str(wspath(p)) for p in cfg["rq1_protection"]["protected_paths"]]
    fp = ID.fingerprint(prot)
    atomic_write_json(out / "rq1-fingerprint-pre.json", fp)
    info["rq1_protected_paths"] = prot
    info["rq1_fingerprint_files"] = {k: len(v) for k, v in fp.items()}
    checks["rq1_protected_paths_exist"] = all(Path(p).exists() for p in prot)
    return {"verdict": "PASS" if all(checks.values()) else "FAIL", "checks": checks, "info": info}


def g1(cfg, ep, approved, errs, out, state):
    src = hermes_src(cfg)
    deps = str(wspath(cfg["deps_path"])) if cfg.get("deps_path") else "-"
    py = [sys.executable, "-E"]
    suites = {
        "m1": py + [str(WS / "scripts/m1/run_native_tests.py"), "0.22.5", ID.HERMES_COMMIT, src, deps, str(out / "m1")],
        "m3-s1": py + [str(WS / "scripts/m3/run_m3.py"), "test_stage1_first_seen", str(out / "m3-s1")],
        "m3-s3": py + [str(WS / "scripts/m3/run_m3.py"), "test_stage3_boundaries", str(out / "m3-s3")],
        "m3-parity": py + [str(WS / "scripts/m3/run_m3.py"), "test_parity", str(out / "m3-parity"), "batch=0", "size=5"],
        "m4a": py + [str(WS / "scripts/m4a/run_m4a.py"), "test_native_agent", str(out / "m4a")],
        "m4b": py + [str(WS / "scripts/m4b/run_m4b.py"), "test_m4b_episodes", str(out / "m4b"), "order=full,masked,archived"],
    }
    rows = {}
    for name, cmd in suites.items():
        scripts_ok = Path(cmd[2]).is_file()
        if cfg["mode"] == "offline-validation":
            rows[name] = {"command": cmd[2:], "script_exists": scripts_ok, "executed": False,
                          "note": "dry-run: suites already executed on this laptop in M1-M4B (results/m1..m4b)",
                          "ok": scripts_ok}
            continue
        t0 = time.time()
        p = subprocess.run(cmd, capture_output=True, text=True, **low_priority_kwargs())
        summ = json.loads((out / name / "summary.json").read_text(encoding="utf-8")) if (out / name / "summary.json").exists() else {}
        exp = G1_EXPECTED[name]
        verdicts, ut = summ.get("check_verdicts", {}), summ.get("unittest", {})
        ok = (p.returncode == 0 and ut.get("was_successful") is True and verdicts.get("PASS") == exp["PASS"]
              and not verdicts.get("FAIL") and not verdicts.get("ERROR") and ut.get("run", exp.get("run")) == exp.get("run", ut.get("run")))
        rows[name] = {"command": cmd[2:], "returncode": p.returncode, "unittest": ut, "check_verdicts": verdicts,
                      "expected": exp, "ok": ok, "seconds": round(time.time() - t0, 1),
                      "stdout_tail": p.stdout[-800:], "stderr_tail": p.stderr[-800:]}
        if not ok:
            break                                         # fail fast: later suites are not run
    return {"verdict": "PASS" if len(rows) == len(suites) and all(r["ok"] for r in rows.values()) else "FAIL",
            "suites": rows, "execution": "dry-run" if cfg["mode"] == "offline-validation" else "executed"}


def g2(cfg, ep, approved, errs, out, state):
    from pilot import probes as PR
    setup_runtime(cfg, ep)
    st = hermes_stack(out)
    import rq1.bridge.episode_manager as RQ1EM
    from m4b import alfworld_plugin as AP
    uni = cfg["mode"] == "university-pilot"
    probes = PR.build_probes(st.slugs)
    policy = None if uni else st.MK.ProbeAnswerer(probes, cfg.get("offline_mock", {}).get("g2_faults", {}))
    rec = CallRecorder()
    bridge = st.EBK.fake_bridge(out / "env-logs")          # probes only need a tool target; G3 tests real ALFWorld
    rows, all_calls = [], []
    placement_before = None
    if uni:                                                 # M5S: baseline BEFORE the first controlled load (probe 1)
        fetch_json0, _ = make_http(ep)
        placement_before = placement_snapshot(cfg, ep, fetch_json0)
    for p in probes:
        st.cond.restore("full")
        st.guard.rebuild_and_verify("full")
        clock = st.VirtualClock()
        clock.set(st.EPOCH + timedelta(days=1))
        task_id = f"rq2-pilot::{cfg['run_id']}::G2::{p['probe_id']}"
        AP.bind(bridge, None)
        eid, msg = None, p["prompt"]
        if p["needs_episode"]:
            orig = RQ1EM.uuid4
            RQ1EM.uuid4 = lambda: str(uuid.uuid5(st.DR.ID_NAMESPACE, task_id))
            try:
                start = bridge.start(env_task_id=FIXTURE_TASK, split="fixture", seed=11, action_limit=10,
                                     hermes_task_id=task_id, run_id=f"rq2-pilot-{cfg['run_id']}", attempt_id=p["probe_id"])
            finally:
                RQ1EM.uuid4 = orig
            eid, msg = start["episode_id"], PR.episode_preamble(start) + p["prompt"]
        tr = st.PS.run(endpoint=ep, recorder=rec, user_message=msg, task_id=task_id, clock=clock, skill_usage=st.su,
                       cwd=str(CWD), max_iterations=cfg["budgets"]["g2_max_iterations"],
                       main_factory=None if policy is None else st.MK.factory(policy))
        if bridge.active is not None:
            try:
                if not bridge.status(bridge.active["episode_id"])["done"]:
                    bridge.abort(bridge.active["episode_id"], "probe finished")
            finally:
                bridge.release()
        AP.bind(bridge, None)
        main = [c for c in tr["model_calls"] if c["origin"] == "main"]
        first = main[0] if main else None
        rows.append({"probe_id": p["probe_id"], "kind": p["kind"], "expected_tool": p["expected_tool"],
                     "first_classification": first["classification"] if first and first["response"] else None,
                     "error": (first or {}).get("error") or tr.get("session_error"),
                     "argument_diagnostic": PR.argument_diagnostic(p, (first or {}).get("response"), eid),
                     "finish_reason": ((first or {}).get("response") or {}).get("finish_reason"),
                     "main_calls": len(main), "session_wall_seconds": tr["wall_seconds"]})
        all_calls += tr["model_calls"]
    contract = contract_check(all_calls, ep, EXPECTED_TOOLS)
    if uni:
        fetch_json, post_json = make_http(ep)
        served = {"required": True, **served_context(ep.base_url, ep.model, fetch_json)}
        ev, _ = evidence_for(cfg)
        sentinel = CP.run_sentinel(lambda u, pl, to: post_json(u, pl, to), ep.base_url, ep.model,
                                   target_tokens=cfg.get("preflight", {}).get("sentinel_target_tokens", 48_000),
                                   seed=ep.seed, num_ctx=ep.num_ctx)
        after = placement_snapshot(cfg, ep, fetch_json)     # ONE measurement feeds both the preflight and placement
        preflight = CP.evaluate(ps=after["ps"], model=ep.model, approved_digest=approved,
                                num_ctx=ep.num_ctx, sentinel=sentinel,
                                measured=after["measured"], evidence=ev or {},
                                probe_calls=all_calls)
        placement = GP.evaluate(evidence=ev or {}, before=placement_before, after=after, model=ep.model)
        placement["snapshots"] = {"before_first_load": placement_before, "after_probes_and_sentinel": after}
        preflight = GP.merge_into_preflight(preflight, placement)
    else:
        served = {"required": False, "note": "offline-validation (mock endpoint)"}
        preflight = {"verdict": "NOT APPLICABLE (offline-validation; enforced only in university mode)"}
    hashed, rt = split_realtime(all_calls)
    atomic_write_bytes(out / "g2-model-calls.jsonl", "".join(json.dumps(c, sort_keys=True, default=str) + "\n"
                                                             for c in hashed).encode("utf-8"))
    atomic_write_json(out / "g2-nonhashed-realtime.json", rt)
    res = GT.eval_g2(rows, pass_n=cfg["thresholds"]["g2_pass"], partial_n=cfg["thresholds"]["g2_partial"],
                     served_ctx=served, contract_violations=contract["violations"])
    if uni and preflight["verdict"] != "PASS":
        res["blockers"].append("context/GPU/model preflight FAILED: " +
                               ", ".join(k for k, v in preflight["checks"].items() if not v))
        res["verdict"] = "FAIL"
    return {**res, "rows": rows, "request_contract": contract, "served_context": served,
            "context_gpu_preflight": preflight,
            "first_request_example": next((c["request"] for c in all_calls if "messages" in c["request"]), None)}


def g3(cfg, ep, approved, errs, out, state):
    setup_runtime(cfg, ep)
    st = hermes_stack(out)
    real = cfg["mode"] == "university-pilot"
    bridge, cap = make_bridge(cfg, st, out / "env-logs", "real" if real else "fake")
    b = cfg["budgets"]
    spec = episode_specs(cfg, st, "G3", cfg["pilot_tasks"][:1], action_limit=b["g3_action_limit"],
                         max_iterations=b["g3_max_iterations"], real=real)[0]
    scripted = mock_endpoint(ep)                       # G3 = scripted fake model (no GPU) + the configured environment
    results, _ = run_specs(cfg, st, scripted, approved, bridge, out, [(spec, scripted, st.MK.ReactiveALFWorld())])
    r = results[0]
    events = [json.loads(x) for x in (out / "episodes" / f"{spec.episode_id}.events.jsonl").read_text(encoding="utf-8").splitlines()]
    res = GT.eval_g3(r, events, b["g3_action_limit"])
    return {**res, "env_backend": bridge.backend, "capability_report": cap, "result_file": f"episodes/{spec.episode_id}.result.json"}


def _episode_items(cfg, st, ep, phase, tasks, *, real, key, seeds=None, first_day=1):
    b = cfg["budgets"]
    specs = episode_specs(cfg, st, phase, tasks, action_limit=b["g4_action_limit"], max_iterations=b["g4_max_iterations"],
                          real=real, first_day=first_day)
    items = []
    for i, s in enumerate(specs, 1):
        e = ep if real else mock_endpoint(ep)
        if seeds:
            e = EndpointConfig(**{**e.__dict__, "seed": seeds[i - 1]})
        pol = None if real else st.MK.ReactiveALFWorld(prefer=FIXTURE_PREFER, faults=faults(cfg, key, i))
        items.append((s, e, pol))
    return items


def g4(cfg, ep, approved, errs, out, state):
    setup_runtime(cfg, ep)
    st = hermes_stack(out)
    real = cfg["mode"] == "university-pilot"
    bridge, cap = make_bridge(cfg, st, out / "env-logs", "real" if real else "fake")
    pre_user = (ORIG_HOME / ".hermes").exists()
    results, _ = run_specs(cfg, st, ep, approved, bridge, out,
                           _episode_items(cfg, st, ep, "G4", cfg["pilot_tasks"], real=real, key="g4_faults"))
    spawns = sum(len(json.loads((out / "episodes" / f"{r['episode_id']}.transcript.json").read_text(encoding="utf-8"))
                     .get("background_review_spawn_calls") or []) for r in results)
    res = GT.eval_g4(results, min_clean=cfg["thresholds"]["g4_min_clean_episodes"],
                     min_rate=cfg["thresholds"]["g4_min_valid_tool_call_rate"],
                     home_ok=ID.hermes_home_ok(os.environ["HERMES_HOME"], WS)["inside_workspace"],
                     user_hermes_created=(not pre_user and (ORIG_HOME / ".hermes").exists()), background_spawns=spawns)
    return {**res, "env_backend": bridge.backend, "capability_report": cap,
            "skill_library_writes": {r["episode_id"]: r["skill_library_writes"] for r in results},
            "skill_manage_calls": sum(r["skill_manage_calls"] for r in results),
            "results": [f"episodes/{r['episode_id']}.result.json" for r in results]}


def _gate_dir(state, gate):
    rep = state.data["gates"][gate]["report"]
    return (WS / rep).parent


def g5(cfg, ep, approved, errs, out, state):
    d = _gate_dir(state, "G4") / "episodes"
    results = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(d.glob("*.result.json"))]
    man = json.loads((WS / "manifests" / "M2_SKILL_IMPORT_MANIFEST.json").read_text(encoding="utf-8"))
    fam = {s["slug"]: s["task_family"] for s in man["skills"]}
    intended = {r["env_task_id"] + "|" + r["episode_id"]: r["identities"].get("intended_family") for r in results}
    for r in results:                                     # family of the INTENDED pilot task (fixture in offline mode)
        r["env_task_id"] = r["env_task_id"] + "|" + r["episode_id"]
    res = GT.eval_g5(results, fam, lambda key: intended.get(key))
    return {**res, "source": str(d.relative_to(WS))}


def _timing(out_dir, r):
    rt = json.loads((out_dir / f"{r['episode_id']}.nonhashed-realtime.json").read_text(encoding="utf-8"))
    return {"episode_id": r["episode_id"], "wall_seconds": rt.get("wall_seconds"),
            "call_seconds": [c.get("wall_seconds") for c in rt.get("model_call_wall", [])],
            "tokens": r["model_call_stats"]["tokens"]}


def g6(cfg, ep, approved, errs, out, state):
    setup_runtime(cfg, ep)
    st = hermes_stack(out)
    real = cfg["mode"] == "university-pilot"
    bridge, _ = make_bridge(cfg, st, out / "env-logs", "real" if real else "fake")
    b = cfg["budgets"]
    tasks = cfg["pilot_tasks"][:b["g6_seed_tasks"]]
    pairs = [(t, s) for t in tasks for s in b["g6_seeds"]]
    items = _episode_items(cfg, st, ep, "G6", [t for t, _ in pairs], real=real, key="g6_faults",
                           seeds=[s for _, s in pairs], first_day=20)
    results, _ = run_specs(cfg, st, ep, approved, bridge, out, items)
    g4d = _gate_dir(state, "G4") / "episodes"
    g4r = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(g4d.glob("*.result.json"))]
    timings = [_timing(g4d, r) for r in g4r] + [_timing(out / "episodes", r) for r in results]
    seed_runs = {}
    for (t, s), r in zip(pairs, results):
        seed_runs.setdefault(t, []).append([a["action"] for a in r["env_actions"]])
    res = GT.eval_g6(timings, seed_runs, timing_source="real model (university GPU)" if real
                     else "offline mock (NOT GPU runtime; laptop CPU timing of a mock)")
    return {**res, "seed_outcomes": {f"{t}|seed={s}": r["verified_outcome"]["termination_reason"]
                                     for (t, s), r in zip(pairs, results)}}


def g7(cfg, ep, approved, errs, out, state, cfg_path):
    base = [sys.executable, "-E", str(Path(__file__).resolve()), cfg_path, "--g7-child", str(out)]
    eid = "g7-01"
    obs = {"episode_id": eid, "expected_kill_code": KILL_EXIT_CODE}
    p1 = subprocess.run(base + ["kill"], capture_output=True, text=True, **low_priority_kwargs())
    obs["kill_exit_code"], obs["kill_stderr_tail"] = p1.returncode, p1.stderr[-600:]
    from m4b.eventlog import Checkpoint as PilotCheckpoint     # read-only use here: stdlib-only import in the parent
    ck = PilotCheckpoint(out / "checkpoint.json")
    obs["result_after_kill"] = (out / "episodes" / f"{eid}.result.json").exists()
    obs["incomplete_after_kill"] = ck.resume_plan(out / "episodes")["incomplete"]
    obs["killed_attempt_result"] = None if not obs["result_after_kill"] else "PRESENT"
    p2 = subprocess.run(base + ["resume"], capture_output=True, text=True, **low_priority_kwargs())
    obs["resume_exit_code"], obs["resume_stderr_tail"] = p2.returncode, p2.stderr[-600:]
    ck = PilotCheckpoint(out / "checkpoint.json")
    plan = ck.resume_plan(out / "episodes")
    obs["complete_after_resume"] = plan["complete"]
    obs["attempts_after_resume"] = ck.data["episodes"].get(eid, {}).get("attempts")
    obs["task_ids"] = ck.data["episodes"].get(eid, {}).get("task_ids")
    obs["env_episode_dirs_after_resume"] = len(list((out / "env-logs").glob("*.jsonl")))
    sha1 = ck.data["episodes"].get(eid, {}).get("result_sha256")
    p3 = subprocess.run(base + ["resume"], capture_output=True, text=True, **low_priority_kwargs())
    ck = PilotCheckpoint(out / "checkpoint.json")
    obs["rerun_exit_code"] = p3.returncode
    obs["result_sha_stable"] = sha1 is not None and ck.data["episodes"][eid]["result_sha256"] == sha1
    obs["attempts_after_rerun"] = ck.data["episodes"][eid]["attempts"]
    if obs["complete_after_resume"]:
        r = json.loads((out / "episodes" / f"{eid}.result.json").read_text(encoding="utf-8"))
        obs["resumed_result"] = {"attempt": r["attempt"], "task_id": r["task_id"], "verified_outcome": r["verified_outcome"]}
    return {**GT.eval_g7(obs), "observations": obs}


def g7_child(cfg, ep, approved, out, mode):
    setup_runtime(cfg, ep)
    st = hermes_stack()
    real = cfg["mode"] == "university-pilot"
    bridge, _ = make_bridge(cfg, st, out / "env-logs", "real" if real else "fake")
    items = _episode_items(cfg, st, ep, "G7", cfg["pilot_tasks"][:1], real=real, key="g7_faults")
    run_specs(cfg, st, ep, approved, bridge, out, items,
              kill_after=cfg["budgets"]["g7_kill_after_main_calls"] if mode == "kill" else None)
    return 0


def g8(cfg, ep, approved, errs, out, state):
    g0dir = _gate_dir(state, "G0")
    pre = json.loads((g0dir / "rq1-fingerprint-pre.json").read_text(encoding="utf-8"))
    g0rep = json.loads((g0dir / "gate-report.json").read_text(encoding="utf-8"))
    post = ID.fingerprint([str(wspath(p)) for p in cfg["rq1_protection"]["protected_paths"]])
    hits = ID.intrusions([str(wspath(p)) for p in cfg["rq1_protection"].get("live_paths", [])])
    created = (not g0rep["info"]["user_hermes_dir_exists_pre"]) and (ORIG_HOME / ".hermes").exists()
    res = GT.eval_g8(pre, post, hits, created)
    snap = ID.rq1_snapshot(wspath(cfg["rq1_repo"]))
    res["checks"]["rq1_imported_code_unchanged_since_g0"] = snap == g0rep["info"]["rq1_snapshot_sha256"]
    res["verdict"] = "PASS" if all(res["checks"].values()) else "FAIL"
    return res


GATE_FNS = {"G0": g0, "G1": g1, "G2": g2, "G3": g3, "G4": g4, "G5": g5, "G6": g6, "G8": g8}


# ------------------------------------------------------------------ main
def refuse(msg, code=3):
    print(f"REFUSED: {msg}")
    return code


def main():
    cfg_path, gate = sys.argv[1], sys.argv[2]
    try:                                                   # 1. executed code == shipped package
        ident = CI.verify_or_raise(WS)
    except CI.CodeIdentityError as e:
        return refuse(str(e))
    os.environ["RQ2_PILOT_CODE_IDENTITY"] = ident["identity_sha256"]
    cfg, ep, approved, errs, cfg_sha = load_config(cfg_path)
    uni = cfg["mode"] == "university-pilot"
    if uni:                                                # 2. endpoint safety before ANY network activity
        serr = ISO.endpoint_safety_errors(cfg)
        if serr:
            return refuse("unsafe RQ2 endpoint configuration: " + " | ".join(serr))
    allowed = []
    if uni:
        u = ISO.parse_endpoint(ep.base_url)
        allowed = [(u["host"], u["port"])]
    policy = NetworkPolicy(allowed, ISO.prohibited_socket_addresses(cfg) if uni else set()).install()   # 3.
    if gate == "--g7-child":
        return g7_child(cfg, ep, approved, Path(sys.argv[3]), sys.argv[4])
    run_dir = WS / "results" / "pilot" / cfg["run_id"]
    if gate == "--record-amendment":
        try:
            st0 = GT.PilotState(run_dir / "pilot-state.json", cfg["mode"], cfg_sha, ident["identity_sha256"],
                                allow_identity_mismatch=True)
            if not st0.path.exists():
                return refuse("no such run to amend")
            rec = st0.record_amendment(ident["identity_sha256"], sys.argv[3], sys.argv[4], [])
        except GT.GateBlocked as e:
            return refuse(str(e))
        print(json.dumps({"amendment_recorded": rec}, indent=1))
        return 0
    try:                                                   # 4. run bound to config + code identity
        state = GT.PilotState(run_dir / "pilot-state.json", cfg["mode"], cfg_sha, ident["identity_sha256"])
    except GT.GateBlocked as e:
        return refuse(str(e))
    if gate == "--status":
        print(json.dumps({"gates": state.data["gates"], "stopped": state.data["stopped"], "overall": state.overall(),
                          "next_allowed": state.next_allowed(), "code_identity": state.bound_identity(),
                          "amendments": state.data.get("amendments", [])}, indent=1))
        return 0
    try:
        state.check_runnable(gate)
    except GT.GateBlocked as e:
        return refuse(str(e))
    live_evidence = {}
    if uni and gate in GT.LIVE_GATES:                      # 5. approvals + isolation evidence + measured identity
        perr = live_preflight_errors(cfg, ep)
        if perr:
            return refuse("live inference not permitted: " + " | ".join(perr))
        if gate in ("G4", "G6", "G7"):                     # 6./7. context/GPU preflight + loaded-model + placement
            try:
                lerr = live_episode_guard(cfg, ep, approved, state, live_evidence)
            except Exception as e:  # noqa: BLE001
                lerr = [f"loaded-model re-check failed: {type(e).__name__}: {e}"]
            if lerr:
                return refuse("live episodes not permitted: " + " | ".join(lerr))
    if not state.path.exists():
        state.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(state.path, state.data)          # bind the identity at the first runnable gate
    attempt = 1 + len(list((run_dir / gate).glob("attempt-*"))) if (run_dir / gate).exists() else 1
    out = run_dir / gate / f"attempt-{attempt}"
    out.mkdir(parents=True)
    t0 = time.time()
    try:
        rep = g7(cfg, ep, approved, errs, out, state, cfg_path) if gate == "G7" else GATE_FNS[gate](cfg, ep, approved, errs, out, state)
    except Exception as e:  # noqa: BLE001 - an exception is a recorded ERROR (treated like FAIL), never hidden
        rep = {"verdict": "ERROR", "error": f"{type(e).__name__}: {str(e)[:800]}",
               "traceback_tail": traceback.format_exc().splitlines()[-12:]}
    rep.update({"schema": "rq2-pilot-gate-report-v2", "gate": gate, "attempt": attempt, "run_id": cfg["run_id"],
                "mode": cfg["mode"], "data_class": GT.MODES[cfg["mode"]], "scientific_use": "prohibited",
                "config_sha256": cfg_sha, "code_identity_sha256": ident["identity_sha256"],
                "wall_seconds_measured": round(time.time() - t0, 2),
                "network_attempts": policy.attempts[:300], "finished_utc": GT.now_utc()})
    if live_evidence:                                      # M5S: placement evidence observed right before this gate
        rep["pre_gate_placement_evidence"] = live_evidence
    sha = atomic_write_json(out / "gate-report.json", rep)
    state.record(gate, rep["verdict"], str((out / "gate-report.json").relative_to(WS).as_posix()), sha, attempt)
    print(json.dumps({"gate": gate, "verdict": rep["verdict"], "mode": cfg["mode"],
                      "report": str((out / "gate-report.json").relative_to(WS)), "overall_so_far": state.overall()}))
    if rep["verdict"] in ("FAIL", "ERROR"):
        for k in ("error", "blockers", "checks"):
            if rep.get(k):
                print(f"{k}: {json.dumps(rep[k], default=str)[:1500]}")
    nxt = state.next_allowed()
    if gate == "G8" or nxt is None:
        print("NO FURTHER GATE. The pilot ends here: no V/S/H work and no protocol freeze without explicit approval.")
    else:
        print(f"Next allowed gate (NOT started): python -E scripts/pilot/run_gate.py {cfg_path} {nxt}")
    return 0 if rep["verdict"] in ("PASS", "PARTIAL") else 2


if __name__ == "__main__":
    sys.exit(main())
