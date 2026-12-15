"""M5R CPU-only adversarial regression tests (no Hermes import, no model, no network; disposable temp data only)."""
import hashlib, importlib.util, json, os, socket, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace

from pilot import code_identity as CI
from pilot import context_preflight as CP
from pilot import gates as GT
from pilot import isolation as ISO
from pilot import library_guard_plugin as LGP
from pilot.library_guard import LibraryGuard, LibraryIntegrityError
from pilot.model_adapter import CallRecorder, EndpointConfig, NetworkPolicy, PilotEndpointRefused
from pilot.outcomes import CheckpointInvalid, PilotCheckpoint, classify_termination

WS = Path(os.environ["RQ2_WS"])
RESULTS = []
NORES = lambda h: set()            # noqa: E731 - offline resolver: never touches DNS
LOCALS = {"10.0.0.5", "myhost"}


def check(tid, desc, ok, detail=None):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail})
    return ok


def cfg_with(base, approved=None, prohibited=("http://127.0.0.1:11500",)):
    return {"endpoint": {"base_url": base},
            "isolation": {"approved_rq2_endpoint": approved if approved is not None else base,
                          "prohibited_endpoints": list(prohibited)}}


class Endpoints(unittest.TestCase):
    def test_r01_placeholder_port_default(self):
        cases = {"placeholder": "<RQ2_OLLAMA_BASE_URL>", "empty": "", "no_port": "http://127.0.0.1/v1",
                 "default_port": "http://127.0.0.1:11434/v1", "bad_scheme": "ftp://127.0.0.1:11600/v1",
                 "bad_path": "http://127.0.0.1:11600/api"}
        got = {k: bool(ISO.endpoint_safety_errors(cfg_with(v), NORES, LOCALS)) for k, v in cases.items()}
        ok_cfg = ISO.endpoint_safety_errors(cfg_with("http://127.0.0.1:11600/v1"), NORES, LOCALS)
        self.assertTrue(check("R01", "placeholder/empty/no-port/default-port(11434)/bad-scheme/bad-path endpoints are refused",
                              all(got.values()) and ok_cfg == [], {"refused": got, "valid": ok_cfg}))

    def test_r02_localhost_aliases(self):
        rq2 = "http://localhost:11500/v1"
        aliases = ["http://127.0.0.1:11500", "http://[::1]:11500", "http://0.0.0.0:11500", "http://127.1.2.3:11500/v1",
                   "http://LOCALHOST.:11500", "http://[::ffff:127.0.0.1]:11500", "http://10.0.0.5:11500",
                   "http://myhost:11500", "http://[::]:11500"]
        hits = {a: any("same server" in e for e in ISO.endpoint_safety_errors(cfg_with(rq2, prohibited=[a]), NORES, LOCALS))
                for a in aliases}
        other_port = ISO.endpoint_safety_errors(cfg_with(rq2, prohibited=["http://127.0.0.1:11501"]), NORES, LOCALS)
        self.assertTrue(check("R02", "every loopback/unspecified/own-address alias of a prohibited RQ1 endpoint collides",
                              all(hits.values()) and other_port == [], hits))

    def test_r03_remote_resolution(self):
        res = lambda h: {"gpu-a.example": {"10.1.1.7"}, "gpu-b.example": {"10.1.1.8"}}.get(h, set())  # noqa: E731
        same = ISO.endpoint_safety_errors(cfg_with("http://gpu-a.example:11600/v1", prohibited=["http://10.1.1.7:11600"]),
                                          res, LOCALS)
        diff = ISO.endpoint_safety_errors(cfg_with("http://gpu-b.example:11600/v1", prohibited=["http://10.1.1.7:11600"]),
                                          res, LOCALS)
        unres = ISO.endpoint_safety_errors(cfg_with("http://nowhere.example:11600/v1"), res, LOCALS)
        self.assertTrue(check("R03", "remote hosts compare by resolved addresses; an unresolvable RQ2 host is refused",
                              any("same server" in e for e in same) and diff == [] and any("cannot be resolved" in e for e in unres)))

    def test_r04_approved_and_prohibited_lists(self):
        mism = ISO.endpoint_safety_errors(cfg_with("http://127.0.0.1:11600/v1", approved="http://127.0.0.1:11601/v1"), NORES, LOCALS)
        empty = ISO.endpoint_safety_errors(cfg_with("http://127.0.0.1:11600/v1", prohibited=[]), NORES, LOCALS)
        ph = ISO.endpoint_safety_errors(cfg_with("http://127.0.0.1:11600/v1", prohibited=["<RQ1 URL>"]), NORES, LOCALS)
        alias_ok = ISO.endpoint_safety_errors(cfg_with("http://127.0.0.1:11600/v1", approved="http://localhost:11600/v1"), NORES, LOCALS)
        self.assertTrue(check("R04", "base_url must equal the approved endpoint; RQ1 endpoint list must be explicit and concrete",
                              bool(mism) and bool(empty) and bool(ph) and alias_ok == [], {"mism": mism, "empty": empty, "ph": ph}))

    def test_r05_request_allow_list(self):
        base = "http://127.0.0.1:11600/v1"
        ok = []
        for m, u in (("GET", "http://127.0.0.1:11600/api/ps"), ("GET", "http://127.0.0.1:11600/api/tags"),
                     ("GET", "http://127.0.0.1:11600/api/version"), ("POST", "http://127.0.0.1:11600/v1/chat/completions")):
            ISO.check_request(m, u, base)
            ok.append(True)
        refused = []
        for m, u in (("POST", "http://127.0.0.1:11600/api/pull"), ("DELETE", "http://127.0.0.1:11600/api/delete"),
                     ("POST", "http://127.0.0.1:11600/api/generate"), ("POST", "http://127.0.0.1:11600/api/create"),
                     ("GET", "http://127.0.0.1:11434/api/ps"), ("POST", "http://127.0.0.1:11500/v1/chat/completions")):
            try:
                ISO.check_request(m, u, base)
                refused.append(False)
            except ISO.IsolationRefused:
                refused.append(True)
        self.assertTrue(check("R05", "only GET version/tags/ps and POST chat/completions to the approved server are possible "
                                     "(no pull/delete/create/generate; no other port)", all(ok) and all(refused), refused))

    def test_r06_r07_network_and_client_refusal(self):
        p = NetworkPolicy([])
        p.allowed = {("127.0.0.1", 11500), ("127.0.0.1", 11600)}
        p.prohibited = {("127.0.0.1", 11500)}
        net_ok = not p.decide(("127.0.0.1", 11500)) and p.decide(("127.0.0.1", 11600))
        built = []
        rec = CallRecorder()
        fac = rec.wrap_factory(lambda **k: built.append(k) or SimpleNamespace(chat=SimpleNamespace(completions=None)),
                               "main", expected_base="http://127.0.0.1:11600/v1")
        refused = False
        try:
            fac(base_url="http://127.0.0.1:11434/v1", api_key="x")
        except PilotEndpointRefused:
            refused = True
        fac(base_url="http://localhost:11600/v1", api_key="x")
        self.assertTrue(check("R06", "prohibited RQ1 sockets are denied even if allow-listed; a model client for any other "
                                     "base_url is refused BEFORE construction", net_ok and refused and len(built) == 1,
                              {"constructions": rec.constructions}))


def good_evidence(models="/srv/rq2/models", port=11600):
    return {"schema": "rq2-isolation-evidence-v1",
            "rq2_gpu": {"uuid": "GPU-rq2", "index": "1", "reservation_reference": "SLURM-123"},
            "rq1_gpus": [{"uuid": "GPU-rq1"}],
            "rq2_ollama": {"port": port, "models_dir": models, "num_parallel": 1},
            "rq1_ollama": [{"port": 11500, "models_dir": "/srv/rq1/models"}],
            "recorded_by": "operator", "recorded_utc": "2026-11-20T10:00:00Z"}


def good_measured(models="/srv/rq2/models"):
    return {"supported": True, "rq1_pids": [100],
            "rq2_process": {"pid": 200, "cmdline": "/usr/bin/ollama serve",
                            "environ": {"OLLAMA_MODELS": models, "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_CONTEXT_LENGTH": "65536"}},
            "rq2_process_family": [200, 201], "rq1_process_family": [100, 101],
            "gpus": [{"uuid": "GPU-rq1", "memory_used_mib": "9000"}, {"uuid": "GPU-rq2", "memory_used_mib": "11000"}],
            "gpu_apps": [{"pid": 201, "gpu_uuid": "GPU-rq2"}, {"pid": 101, "gpu_uuid": "GPU-rq1"}]}


class Isolation(unittest.TestCase):
    def test_r08_evidence(self):
        cases = {"missing": None, "nested_store": good_evidence(models="/srv/rq1/models/rq2copy"),
                 "same_store": good_evidence(models="/srv/rq1/models"),
                 "gpu_shared": {**good_evidence(), "rq1_gpus": [{"uuid": "GPU-rq2"}]},
                 "port_mismatch": good_evidence(port=11601),
                 "parallel": {**good_evidence(), "rq2_ollama": {"port": 11600, "models_dir": "/srv/rq2/models", "num_parallel": 2}},
                 "placeholder": {**good_evidence(), "rq2_gpu": {"uuid": "<GPU>", "reservation_reference": "<ref>"}}}
        got = {k: bool(ISO.evidence_errors(v, 11600)) for k, v in cases.items()}
        self.assertTrue(check("R08", "isolation evidence rejected when missing, store shared/nested, GPU shared, port or "
                                     "parallelism wrong, or placeholders", all(got.values()) and ISO.evidence_errors(good_evidence(), 11600) == [], got))

    def test_r09_measurement(self):
        ev = good_evidence()
        base = good_measured()

        def m(**ch):
            d = json.loads(json.dumps(base))
            for k, v in ch.items():
                d[k] = v
            return d
        env = lambda **e: {**base["rq2_process"], "environ": {**base["rq2_process"]["environ"], **e}}  # noqa: E731
        cases = {"unsupported": {"supported": False, "reason": "no /proc"},
                 "other_store": m(rq2_process=env(OLLAMA_MODELS="/srv/rq1/models")),
                 "parallel_unset": m(rq2_process={**base["rq2_process"], "environ": {"OLLAMA_MODELS": "/srv/rq2/models",
                                                                                    "OLLAMA_CONTEXT_LENGTH": "65536"}}),
                 "ctx_small": m(rq2_process=env(OLLAMA_CONTEXT_LENGTH="32768")),
                 "rq2_on_other_gpu": m(gpu_apps=[{"pid": 201, "gpu_uuid": "GPU-rq1"}]),
                 "rq1_on_rq2_gpu": m(gpu_apps=[{"pid": 201, "gpu_uuid": "GPU-rq2"}, {"pid": 101, "gpu_uuid": "GPU-rq2"}]),
                 "served_by_rq1": m(rq2_process={**base["rq2_process"], "pid": 100}),
                 "env_unreadable": m(rq2_process={**base["rq2_process"], "environ": None}),
                 "not_ollama": m(rq2_process={**base["rq2_process"], "cmdline": "python -m http.server"}),
                 "nothing_listening": m(rq2_process={})}
        got = {k: bool(ISO.measurement_errors(ev, v, 65536)) for k, v in cases.items()}
        self.assertTrue(check("R09", "declared isolation must match the MEASURED server/GPU; unmeasurable means refused",
                              all(got.values()) and ISO.measurement_errors(ev, base, 65536) == [], got))

    def test_r10_approvals(self):
        cfg = {"approvals": {a: f"APP-{i}" for i, a in enumerate(ISO.APPROVAL_AREAS)}}
        empty = ISO.approvals_errors(cfg, {"approvals": []})
        full = {"approvals": [{"id": f"APP-{i}", "area": a, "approver": "Researcher X", "date": "2026-11-20",
                               "decision": "approved as recorded"} for i, a in enumerate(ISO.APPROVAL_AREAS)]}
        wrong = json.loads(json.dumps(full))
        wrong["approvals"][0]["area"] = "thinking-mode"
        real_register = ISO.approvals_errors(cfg, json.loads((WS / "manifests/RQ2_APPROVALS.json").read_text(encoding="utf-8")))
        self.assertTrue(check("R10", "all four approval areas need a recorded approval (the real register is empty: refused)",
                              len(empty) == 4 and ISO.approvals_errors(cfg, full) == [] and len(ISO.approvals_errors(cfg, wrong)) == 1
                              and len(real_register) == 4))

    def test_r11_no_server_control_code(self):
        pats = ["ollama serve", "ollama stop", "ollama pull", "ollama rm", "/api/pull", "/api/delete", "/api/create",
                "/api/copy", "keep_alive", "pkill", "killall", "os.kill(", "signal.SIG"]
        files = sorted(WS.glob("src/pilot/*.py")) + [WS / "scripts/pilot/run_gate.py"]
        hits = [(f.name, p) for f in files for p in pats if p in f.read_text(encoding="utf-8")
                and not (f.name == "isolation.py" and p in ("/api/pull", "/api/delete", "/api/create"))]
        self.assertTrue(check("R11", "pilot code contains no Ollama process-control or model-management operation",
                              not hits and len(files) >= 14, hits))


def make_tree(root: Path):
    sk = root / "home" / "skills"
    for s in ("rq1-a", "rq1-b", "rq1-c"):
        (sk / s).mkdir(parents=True)
        (sk / s / "SKILL.md").write_text(f"---\nname: {s}\ndescription: \"d\"\n---\nbody {s}\n", encoding="utf-8")
    (sk / ".archive").mkdir()
    (sk / ".locks").mkdir()
    (sk / ".locks" / "ledger.lock").write_text("", encoding="utf-8")
    (sk / ".curator_ledger.jsonl").write_text('{"op": "adopt"}\n', encoding="utf-8")
    rec = {"use_count": 0, "view_count": 0, "last_used_at": None, "last_viewed_at": None, "created_by": "agent",
           "state": "active", "patch_count": 0}
    (sk / ".usage.json").write_text(json.dumps({s: dict(rec) for s in ("rq1-a", "rq1-b", "rq1-c")}), encoding="utf-8")
    return sk


class Library(unittest.TestCase):
    def test_r12_rebuild_and_classification(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            sk = make_tree(root)
            g = LibraryGuard(sk, root)
            g.freeze("full")
            g.verify("full")
            (sk / "rq1-evil").mkdir()
            (sk / "rq1-evil" / "SKILL.md").write_text("x", encoding="utf-8")
            (sk / "rq1-a" / "SKILL.md").write_text("tampered", encoding="utf-8")
            (sk / "rq1-b" / "SKILL.md").unlink()
            (sk / "rq1-c" / "notes.md").write_text("extra", encoding="utf-8")
            (sk / ".locks" / "other.lock").write_text("", encoding="utf-8")
            diffs = g.differences("full")
            actions = g.rebuild_and_verify("full")
            restored = (sk / "rq1-a" / "SKILL.md").read_text(encoding="utf-8").endswith("body rq1-a\n")
            lock_kept = (sk / ".locks" / "other.lock").exists()
            vt = "2026-01-02T00:00:00+00:00"
            u = json.loads((sk / ".usage.json").read_text(encoding="utf-8"))

            def post(mut):
                g.rebuild("full")
                uu = json.loads(json.dumps(u))
                mut(uu)
                (sk / ".usage.json").write_text(json.dumps(uu), encoding="utf-8")
                return g.post_check("full", vt)
            telem = post(lambda x: x["rq1-a"].update(view_count=1, use_count=1, last_viewed_at=vt, last_used_at=vt))
            realclock = post(lambda x: x["rq1-a"].update(view_count=1, last_viewed_at="2026-11-20T10:00:00+00:00"))
            created_by = post(lambda x: x["rq1-a"].update(created_by="learn"))
            new_rec = post(lambda x: x.update({"rq2-injected": {"use_count": 0}}))
            decrease = post(lambda x: x["rq1-a"].update(view_count=-1))
            g.rebuild("full")
            (sk / "rq1-x").mkdir()
            content = g.post_check("full", vt)
            g.rebuild_and_verify("full")
            outside = False
            try:
                LibraryGuard(Path(d).parent, root)
            except LibraryIntegrityError:
                outside = True
        ok = (len(diffs) >= 4 and "rq1-evil" in actions["removed_dirs"] and restored and lock_kept
              and not telem["violation"] and len(telem["telemetry_changes"]) == 4
              and realclock["violation"] and created_by["violation"] and new_rec["violation"] and decrease["violation"]
              and content["violation"] and outside)
        self.assertTrue(check("R12", "unknown/modified/missing files are restored from the frozen snapshot; only virtual-time "
                                     "view/use telemetry is allowed; any other content or metadata change is a violation; "
                                     "the guard refuses roots outside the disposable area", ok,
                              {"diffs": diffs, "actions": actions, "telemetry": telem["telemetry_changes"]}))

    def test_r13_hook(self):
        saved = dict(LGP.STATE)
        try:
            LGP.STATE.update(attempts=[], test_raise=False, test_disable=False)
            b = LGP.guard("skill_manage", {"operations": [{"action": "create", "name": "x"}]}, task_id="t1")
            other = LGP.guard("skill_view", {"name": "x"})
            LGP.STATE["attempts"] = None                      # internal error while handling a skill_manage call
            err = LGP.guard("skill_manage", {"operations": [{"action": "delete", "name": "x"}]})
            LGP.STATE.update(attempts=[], test_disable=True)
            disabled = LGP.guard("skill_manage", {"action": "patch", "name": "x"})
            LGP.STATE.update(test_disable=False, test_raise=True)
            try:
                LGP.guard("skill_manage", {})
                raised = False
            except RuntimeError:
                raised = True
            attempts = list(LGP.STATE["attempts"])
        finally:
            LGP.STATE.clear()
            LGP.STATE.update(saved)
        ok = (b == {"action": "block", "message": LGP.MESSAGE} and other is None and err["action"] == "block"
              and disabled is None and raised and attempts and attempts[0]["blocked"] is False)
        self.assertTrue(check("R13", "the veto blocks every skill_manage call (also when the guard itself errors internally), "
                                     "leaves other tools alone, records attempts; test switches reproduce a disabled or "
                                     "crashing hook", ok))


def mini_ws(root: Path):
    for rel in ["src/pilot/a.py", "src/pilot/b.py"] + CI.FIXED_FILES:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"# {rel}\n", encoding="utf-8")
    return root


class Identity(unittest.TestCase):
    def test_r14_tamper_extra_restore(self):
        with tempfile.TemporaryDirectory() as d:
            ws = mini_ws(Path(d) / "ws")
            man = CI.current_identity(ws, rq1_files=[], include_zip=False)
            same = CI.compare(CI.current_identity(ws, rq1_files=[], include_zip=False), man)
            p = ws / "src/pilot/a.py"
            orig = p.read_bytes()
            p.write_bytes(orig + b"x = 1\n")
            tamper = CI.compare(CI.current_identity(ws, rq1_files=[], include_zip=False), man)
            p.write_bytes(orig)
            (ws / "src/pilot/evil.py").write_text("import os\n", encoding="utf-8")
            extra = CI.compare(CI.current_identity(ws, rq1_files=[], include_zip=False), man)
            (ws / "src/pilot/evil.py").unlink()
            restored = CI.compare(CI.current_identity(ws, rq1_files=[], include_zip=False), man)
            (ws / CI.FIXED_FILES[0]).unlink()
            missing = CI.compare(CI.current_identity(ws, rq1_files=[], include_zip=False), man)
        real = CI.compare(CI.current_identity(WS), CI.load_manifest(WS))
        ok = (same == [] and any("changed" in e for e in tamper) and any("extra" in e for e in extra) and restored == []
              and missing and real == [])
        self.assertTrue(check("R14", "a modified, planted or missing source file changes the identity; restoring it matches "
                                     "again; the real workspace matches its manifest", ok, {"tamper": tamper, "extra": extra}))

    def test_r15_state_binding(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            s = GT.PilotState(p, "offline-validation", "cfg", "IDA")
            s.record("G0", "PASS", "r", "x", 1)
            seq = []
            try:
                GT.PilotState(p, "offline-validation", "cfg", "IDB")
            except GT.GateBlocked:
                seq.append("blocked-changed-code")
            s2 = GT.PilotState(p, "offline-validation", "cfg", "IDB", allow_identity_mismatch=True)
            try:
                s2.record_amendment("IDB", "x", "", [])
            except GT.GateBlocked:
                seq.append("amendment-needs-approver")
            s2.record_amendment("IDB", "fix log message", "Researcher X", ["src/pilot/a.py"])
            GT.PilotState(p, "offline-validation", "cfg", "IDB")
            seq.append("resumed-after-amendment")
            data = json.loads(p.read_text(encoding="utf-8"))
            data.pop("code_identity_sha256")
            data["amendments"] = []
            p.write_text(json.dumps(data), encoding="utf-8")
            try:
                GT.PilotState(p, "offline-validation", "cfg", "IDB")
            except GT.GateBlocked:
                seq.append("pre-m5r-state-refused")
            p.write_text("{corrupt", encoding="utf-8")
            try:
                GT.PilotState(p, "offline-validation", "cfg", "IDB")
            except GT.GateBlocked:
                seq.append("corrupt-state-refused")
        self.assertTrue(check("R15", "a run is bound to its code identity: changes need a new run id or an attributed amendment; "
                                     "pre-M5R and corrupt states are refused",
                              seq == ["blocked-changed-code", "amendment-needs-approver", "resumed-after-amendment",
                                      "pre-m5r-state-refused", "corrupt-state-refused"], seq))


class Outcomes(unittest.TestCase):
    def test_r16_checkpoint(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            seq = []
            (root / "c1.json").write_text("{not json", encoding="utf-8")
            try:
                PilotCheckpoint(root / "c1.json")
            except CheckpointInvalid:
                seq.append("corrupt")
            (root / "c2.json").write_text(json.dumps({"episodes": {"e": {"status": "weird"}}}), encoding="utf-8")
            try:
                PilotCheckpoint(root / "c2.json")
            except CheckpointInvalid:
                seq.append("bad-status")
            ck = PilotCheckpoint(root / "c3.json")
            ck.mark_started("e1", "t-a1")
            seq.append(("started", ck.verified_complete("e1", root), ck.resume_plan(root)["incomplete"]))
            (root / "e1.result.json").write_text('{"r": 1}', encoding="utf-8")
            ck.mark_complete("e1", hashlib.sha256(b'{"r": 1}').hexdigest())
            seq.append(("complete", ck.verified_complete("e1", root)))
            (root / "e1.result.json").write_text('{"r": 2}', encoding="utf-8")
            try:
                ck.verified_complete("e1", root)
            except CheckpointInvalid:
                seq.append("altered-result")
            (root / "e1.result.json").unlink()
            try:
                ck.verified_complete("e1", root)
            except CheckpointInvalid:
                seq.append("missing-result")
            (root / "c3.json.tmp").write_text("garbage from an interrupted write", encoding="utf-8")
            ck2 = PilotCheckpoint(root / "c3.json")
            seq.append(("tmp-ignored", ck2.data["episodes"]["e1"]["status"]))
        self.assertTrue(check("R16", "corrupt or inconsistent checkpoints stop the run; a completed episode whose record is "
                                     "missing/altered is never silently skipped or rerun; interrupted .tmp writes are ignored",
                              seq == ["corrupt", "bad-status", ("started", False, ["e1"]), ("complete", True),
                                      "altered-result", "missing-result", ("tmp-ignored", "complete")], seq))

    def test_r17_classification(self):
        f = lambda s, c=3, lim=10: {"success": s, "action_count": c, "action_limit": lim}  # noqa: E731
        base = dict(started=True, ended_done=True, env_infra=False, last_call_error=False, session_error=False,
                    n_main=5, max_iterations=60, violation=False)
        got = [classify_termination(**{**base, "final": f(True), "violation": True}),
               classify_termination(**{**base, "final": f(True)}),
               classify_termination(**{**base, "final": f(None)}),
               classify_termination(**{**base, "final": f(False, 10)}),
               classify_termination(**{**base, "final": f(False, 4)}),
               classify_termination(**{**base, "final": None, "started": False}),
               classify_termination(**{**base, "final": f(False), "ended_done": False, "last_call_error": True}),
               classify_termination(**{**base, "final": f(False), "ended_done": False, "n_main": 60}),
               classify_termination(**{**base, "final": f(True), "env_infra": True})]
        want = ["protocol_violation_skill_mutation", "env_success", "success_unobservable", "action_limit", "env_failure",
                "environment_start_error", "model_transport_error", "max_iterations_exhausted", "environment_error"]
        self.assertTrue(check("R17", "a library mutation overrides even an environment success; other classes unchanged",
                              got == want, got))


def ps(ctx=65536, size=8_000_000_000, vram=8_000_000_000, digest="a" * 64):
    return {"models": [{"name": "gemma4:12b", "context_length": ctx, "size": size, "size_vram": vram, "digest": digest}]}


SENT = {"planned_prompt_tokens": 48000, "prompt_tokens": 48010, "finish_reason": "stop", "code_recalled": True}
MEAS = {"gpus": [{"uuid": "GPU-rq2", "memory_used_mib": "11000"}]}
EV = {"rq2_gpu": {"uuid": "GPU-rq2"}}


class Context(unittest.TestCase):
    def test_r18_preflight(self):
        def v(**k):
            args = dict(ps=ps(), model="gemma4:12b", approved_digest="a" * 64, num_ctx=65536, sentinel=SENT,
                        measured=MEAS, evidence=EV, probe_calls=[])
            args.update(k)
            return CP.evaluate(**args)["verdict"]
        cases = {"good": v(), "no_ctx_field": v(ps={"models": [{"name": "gemma4:12b", "size": 1, "size_vram": 1,
                                                                 "digest": "a" * 64}]}),
                 "ctx_32k": v(ps=ps(ctx=32768)), "ctx_64000_below_configured": v(ps=ps(ctx=64000)),
                 "cpu_offload": v(ps=ps(vram=6_000_000_000)), "digest_mismatch": v(ps=ps(digest="b" * 64)),
                 "unapproved_digest": v(approved_digest=""), "not_loaded": v(ps={"models": []}),
                 "sentinel_truncated": v(sentinel={**SENT, "prompt_tokens": 32768}),
                 "sentinel_error": v(sentinel={"error": "x"}), "sentinel_small": v(sentinel={**SENT, "planned_prompt_tokens": 20000,
                                                                                            "prompt_tokens": 20000}),
                 "gpu_unmeasured": v(measured={}), "gpu_other": v(evidence={"rq2_gpu": {"uuid": "GPU-x"}})}
        ok = cases.pop("good") == "PASS" and all(x == "FAIL" for x in cases.values())
        self.assertTrue(check("R18", "context/GPU/model preflight fails on missing/short context, CPU offload, digest mismatch, "
                                     "truncation, an unmeasured GPU or a model that is not loaded", ok, cases))

    def test_r19_sentinel_plan_and_truncation(self):
        def server(cap):
            def post(url, payload, timeout):
                words = len(payload["messages"][0]["content"].split())
                tokens = min(int(words * 1.3), cap)
                return {"usage": {"prompt_tokens": tokens, "completion_tokens": 5},
                        "choices": [{"message": {"content": CP.SENTINEL_CODE if tokens < cap else "unknown"},
                                     "finish_reason": "stop"}]}
            return post
        full = CP.run_sentinel(server(10 ** 9), "http://127.0.0.1:11600/v1", "gemma4:12b")
        trunc = CP.run_sentinel(server(32768), "http://127.0.0.1:11600/v1", "gemma4:12b")
        bad_target = CP.run_sentinel(server(10 ** 9), "http://127.0.0.1:11600/v1", "gemma4:12b", target_tokens=30000)
        ev = lambda s: CP.evaluate(ps=ps(), model="gemma4:12b", approved_digest="a" * 64, num_ctx=65536, sentinel=s,  # noqa: E731
                                   measured=MEAS, evidence=EV, probe_calls=[])["checks"]["sentinel_prompt_not_truncated"]
        ok = (full["planned_prompt_tokens"] > 32768 and full["code_recalled"] and ev(full)
              and not ev(trunc) and not trunc["code_recalled"] and "error" in bad_target)
        self.assertTrue(check("R19", "the long-context sentinel detects a server that silently truncates at 32K", ok,
                              {"full": full, "trunc": trunc}))

    def test_r20_recheck(self):
        ok = (CP.recheck_loaded(ps(), "gemma4:12b", "a" * 64, 65536) == []
              and CP.recheck_loaded({"models": []}, "gemma4:12b", "a" * 64, 65536)
              and CP.recheck_loaded(ps(digest="c" * 64), "gemma4:12b", "a" * 64, 65536)
              and CP.recheck_loaded(ps(vram=1), "gemma4:12b", "a" * 64, 65536))
        self.assertTrue(check("R20", "the pre-G4 re-check refuses an unloaded, swapped or offloaded model", bool(ok)))


def load_runner():
    spec = importlib.util.spec_from_file_location("run_gate_m5r_test", WS / "scripts" / "pilot" / "run_gate.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class Runner(unittest.TestCase):
    def test_r21_live_refusals_without_network(self):
        RG = load_runner()
        attempts = []
        orig = socket.socket.connect
        socket.socket.connect = lambda self, a, *x, **k: attempts.append(a)
        try:
            ep = EndpointConfig(base_url="http://127.0.0.1:11600/v1", model="gemma4:12b")
            cfg = {"isolation": {"evidence_file": "<results/pilot/isolation-evidence.json>"},
                   "approvals": {a: "<APPROVAL_ID>" for a in ISO.APPROVAL_AREAS}}
            perr = RG.live_preflight_errors(cfg, ep)
            with tempfile.TemporaryDirectory() as d:
                rep = Path(d) / "g2.json"
                rep.write_text(json.dumps({"verdict": "PASS", "context_gpu_preflight": {"verdict": "FAIL"}}), encoding="utf-8")
                st = SimpleNamespace(data={"gates": {"G2": {"report": str(rep)}}})
                lerr = RG.live_episode_guard({}, ep, "a" * 64, st)
            tmpl, tep, appr, terrs, _ = RG.load_config(WS / "scripts/pilot/configs/university-pilot.TEMPLATE.json")
            tsafe = ISO.endpoint_safety_errors(tmpl, NORES, LOCALS)
        finally:
            socket.socket.connect = orig
        ok = (len(perr) >= 5 and lerr == ["G2 context/GPU/model preflight is not PASS"] and not attempts
              and any("placeholder" in e for e in tsafe) and any("digest" in e for e in terrs)
              and any("thinking.policy" in e for e in terrs))
        self.assertTrue(check("R21", "missing approvals/evidence refuse live gates and a non-PASS G2 preflight refuses G4, "
                                     "with zero network attempts; the shipped template cannot run as-is", ok,
                              {"live": perr, "episode": lerr, "template_endpoint": tsafe, "template_cfg": terrs}))


if __name__ == "__main__":
    unittest.main()
