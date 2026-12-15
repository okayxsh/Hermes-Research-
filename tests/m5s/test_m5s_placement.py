"""M5S CPU-only tests: positive, fail-closed GPU placement (mocked nvidia-smi / /proc / Ollama; no network, no Hermes)."""
import copy, hashlib, importlib.util, json, os, socket, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace

from pilot import code_identity as CI
from pilot import gpu_placement as GP
from pilot import isolation as ISO
from pilot.model_adapter import EndpointConfig

WS = Path(os.environ["RQ2_WS"])
RESULTS = []
RQ2 = "GPU-11111111-2222-3333-4444-555555555555"
RQ1 = "GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
OTHER = "GPU-99999999-8888-7777-6666-555555555555"
MODEL = "gemma4:12b"
SIZE = 8_000_000_000                         # /api/ps bytes; = 7629.4 MiB


def check(tid, desc, ok, detail=None):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail})
    return ok


def evidence(mode=None, rq2=RQ2):
    ev = {"schema": "rq2-isolation-evidence-v1", "rq2_gpu": {"uuid": rq2, "reservation_reference": "SLURM-1"},
          "rq1_gpus": [{"uuid": RQ1}], "rq2_ollama": {"port": 11600, "models_dir": "/srv/rq2/models", "num_parallel": 1},
          "rq1_ollama": [{"port": 11500, "models_dir": "/srv/rq1/models"}], "recorded_by": "op", "recorded_utc": "2026-12-01T10:00:00Z"}
    if mode:
        ev["placement_mode"] = mode
    return ev


def measured(*, rq2_mem="300", rq1_mem="9000", other_mem="200", apps=None, cvd=RQ2, pid=200, environ=True):
    env = {"OLLAMA_MODELS": "/srv/rq2/models", "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_CONTEXT_LENGTH": "65536"}
    if cvd is not None:
        env["CUDA_VISIBLE_DEVICES"] = cvd
    return {"supported": True, "rq1_pids": [100],
            "rq2_process": {"pid": pid, "cmdline": "/usr/bin/ollama serve", "environ": env if environ else None},
            "rq2_process_family": [pid, pid + 1], "rq1_process_family": [100, 101],
            "gpus": [{"uuid": RQ1, "memory_used_mib": rq1_mem}, {"uuid": RQ2, "memory_used_mib": rq2_mem},
                     {"uuid": OTHER, "memory_used_mib": other_mem}],
            "gpu_apps": [{"pid": 101, "gpu_uuid": RQ1, "used_memory_mib": "8800"}] if apps is None else apps}


def ps(loaded=True, size=SIZE, vram=SIZE):
    return {"models": [{"name": MODEL, "context_length": 65536, "size": size, "size_vram": vram, "digest": "a" * 64}]} \
        if loaded else {"models": []}


LOADED_APPS = [{"pid": 101, "gpu_uuid": RQ1, "used_memory_mib": "8800"}, {"pid": 201, "gpu_uuid": RQ2, "used_memory_mib": "8200"}]


def snap(m, p):
    return GP.snapshot(m, p, MODEL, "2026-12-01T10:00:00Z")


def good_pair():
    return snap(measured(), ps(False)), snap(measured(rq2_mem="8500", apps=copy.deepcopy(LOADED_APPS)), ps())


def verdict(ev, before, after):
    return GP.evaluate(evidence=ev, before=before, after=after, model=MODEL)["verdict"]


class Placement(unittest.TestCase):
    def test_s01_process_mode(self):
        b, a = good_pair()
        good = GP.evaluate(evidence=evidence(), before=b, after=a, model=MODEL)

        def after(**k):
            return snap(measured(**{"rq2_mem": "8500", "apps": copy.deepcopy(LOADED_APPS), **k}), ps())
        cases = {
            "no_processes_visible": verdict(evidence(), b, after(apps=[])),
            "pid_namespace_mismatch": verdict(evidence(), b, after(apps=[{"pid": 777001, "gpu_uuid": RQ2, "used_memory_mib": "8200"}])),
            "rq2_runner_on_rq1_gpu": verdict(evidence(), b, after(apps=[{"pid": 201, "gpu_uuid": RQ1, "used_memory_mib": "8200"}])),
            "rq2_split_across_gpus": verdict(evidence(), b, after(apps=LOADED_APPS + [{"pid": 201, "gpu_uuid": OTHER, "used_memory_mib": "100"}])),
            "attribution_too_small": verdict(evidence(), b, after(apps=[{"pid": 201, "gpu_uuid": RQ2, "used_memory_mib": "2000"}])),
            "used_memory_not_available": verdict(evidence(), b, after(apps=[{"pid": 201, "gpu_uuid": RQ2, "used_memory_mib": "[N/A]"}])),
            "foreign_process_on_approved_gpu": verdict(evidence(), b, after(apps=LOADED_APPS + [{"pid": 999, "gpu_uuid": RQ2, "used_memory_mib": "50"}])),
            "model_not_loaded_after": verdict(evidence(), b, snap(measured(apps=copy.deepcopy(LOADED_APPS)), ps(False))),
            "cpu_offload": verdict(evidence(), b, snap(measured(apps=copy.deepcopy(LOADED_APPS)), ps(vram=SIZE // 2))),
            "server_restarted_between_snapshots": verdict(evidence(), b, after(pid=300, apps=[{"pid": 301, "gpu_uuid": RQ2, "used_memory_mib": "8200"}])),
            "cvd_is_index": verdict(evidence(), snap(measured(cvd="1"), ps(False)), after(cvd="1")),
            "cvd_unset": verdict(evidence(), snap(measured(cvd=None), ps(False)), after(cvd=None)),
            "cvd_list": verdict(evidence(), snap(measured(cvd=f"{RQ2},{OTHER}"), ps(False)), after(cvd=f"{RQ2},{OTHER}")),
            "cvd_other_uuid": verdict(evidence(), snap(measured(cvd=OTHER), ps(False)), after(cvd=OTHER)),
            "environ_unreadable": verdict(evidence(), snap(measured(environ=False), ps(False)), after(environ=False)),
            "no_before_snapshot": verdict(evidence(), None, a),
            "unsupported_measurement": verdict(evidence(), b, snap({"supported": False}, ps())),
            "approved_is_rq1_gpu": verdict(evidence(rq2=RQ1), b, a),
        }
        ok = good["verdict"] == "PASS" and all(v == "FAIL" for v in cases.values())
        self.assertTrue(check("S01", "process mode: PASS only with the RQ2 runner visibly on the approved UUID holding the "
                                     "model; every ambiguous or wrong configuration FAILS", ok,
                              {"good": good["checks"], "cases": cases}))

    def test_s02_binding_mode(self):
        ev = evidence("binding-and-delta")
        ns = [{"pid": 4242, "gpu_uuid": RQ1, "used_memory_mib": "8800"}]            # PIDs from another namespace
        b = snap(measured(apps=[]), ps(False))
        a = snap(measured(rq2_mem="8400", apps=[]), ps())
        good = GP.evaluate(evidence=ev, before=b, after=a, model=MODEL)
        cases = {
            "memory_delta_alone_without_binding": verdict(ev, snap(measured(cvd=None, apps=[]), ps(False)), snap(measured(rq2_mem="8400", cvd=None, apps=[]), ps())),
            "model_already_loaded_before": verdict(ev, snap(measured(rq2_mem="8400", apps=[]), ps()), a),
            "approved_gpu_busy_before": verdict(ev, snap(measured(rq2_mem="5000", apps=[]), ps(False)), snap(measured(rq2_mem="13000", apps=[]), ps())),
            "delta_too_small": verdict(ev, b, snap(measured(rq2_mem="2300", apps=[]), ps())),
            "rq1_gpu_memory_rose_during_load": verdict(ev, b, snap(measured(rq2_mem="8400", rq1_mem="12000", apps=[]), ps())),
            "other_gpu_rose_during_load": verdict(ev, b, snap(measured(rq2_mem="8400", other_mem="3000", apps=[]), ps())),
            "foreign_visible_pid_on_approved": verdict(ev, b, snap(measured(rq2_mem="8400", apps=[{"pid": 4242, "gpu_uuid": RQ2, "used_memory_mib": "8100"}]), ps())),
            "rq1_gpu_unmeasured_after": verdict(ev, b, snap({**measured(rq2_mem="8400", apps=[]), "gpus": [{"uuid": RQ2, "memory_used_mib": "8400"}, {"uuid": OTHER, "memory_used_mib": "200"}]}, ps())),
        }
        ns_ok = verdict(ev, snap(measured(apps=ns), ps(False)), snap(measured(rq2_mem="8400", apps=ns), ps())) == "PASS"
        ok = good["verdict"] == "PASS" and ns_ok and all(v == "FAIL" for v in cases.values())
        self.assertTrue(check("S02", "binding-and-delta: a memory change is accepted only with the UUID binding, an unloaded "
                                     "idle baseline, an attributable delta and quiet other GPUs (incl. RQ1's)", ok,
                              {"good": good["checks"], "namespaced_pids_elsewhere_pass": ns_ok, "cases": cases}))

    def test_s03_config_and_rq1_reservation(self):
        reg = {"approvals": [{"id": "APP-ISO", "area": "rq1-safe-isolation", "approver": "Researcher X", "date": "2026-12-01",
                              "decision": f"Dedicated RQ2 GPU {RQ2}; RQ2-only Ollama on 11600; separate store"}]}
        cfg = {"rq1-safe-isolation": "APP-ISO"}
        good = GP.config_errors(evidence(), reg, cfg)
        cases = {
            "index_not_uuid": GP.config_errors(evidence(rq2="1"), reg, cfg),
            "mig_device": GP.config_errors(evidence(rq2="MIG-11111111-2222-3333-4444-555555555555"), reg, cfg),
            "rq1_gpu_as_rq2_reservation": GP.config_errors({**evidence(), "rq1_gpus": [{"uuid": RQ2}]}, reg, cfg),
            "no_isolation_approval": GP.config_errors(evidence(), {"approvals": []}, cfg),
            "approval_without_uuid": GP.config_errors(evidence(), {"approvals": [{**reg["approvals"][0], "decision": "dedicated GPU 1"}]}, cfg),
            "binding_mode_not_approved": GP.config_errors(evidence("binding-and-delta"), reg, cfg),
            "unknown_mode": GP.config_errors(evidence("trust-me"), reg, cfg),
        }
        iso_rq1 = ISO.evidence_errors({**evidence(), "rq1_gpus": [{"uuid": RQ2}]}, 11600)
        ok = good == [] and all(cases.values()) and any("RQ1" in e for e in iso_rq1)
        self.assertTrue(check("S03", "an RQ1 GPU, an index, a MIG device or a UUID not named in the isolation approval is "
                                     "refused as the RQ2 reservation", ok, {"cases": cases, "isolation_evidence": iso_rq1}))

    def test_s04_recheck_and_merge(self):
        b, a = good_pair()
        g2 = GP.evaluate(evidence=evidence(), before=b, after=a, model=MODEL)
        now = snap(measured(rq2_mem="8500", apps=copy.deepcopy(LOADED_APPS)), ps())
        cases = {
            "restarted": GP.recheck(evidence=evidence(), g2_placement=g2, current=snap(measured(pid=300, apps=[{"pid": 301, "gpu_uuid": RQ2, "used_memory_mib": "8200"}]), ps()), model=MODEL),
            "unloaded": GP.recheck(evidence=evidence(), g2_placement=g2, current=snap(measured(), ps(False)), model=MODEL),
            "moved": GP.recheck(evidence=evidence(), g2_placement=g2, current=snap(measured(apps=[{"pid": 201, "gpu_uuid": OTHER, "used_memory_mib": "8200"}]), ps()), model=MODEL),
            "g2_not_pass": GP.recheck(evidence=evidence(), g2_placement={"verdict": "FAIL"}, current=now, model=MODEL),
        }
        pf_pass = {"verdict": "PASS", "checks": {"x": True}}
        merged_fail = GP.merge_into_preflight(pf_pass, {"verdict": "FAIL"})
        merged_cpfail = GP.merge_into_preflight({"verdict": "FAIL", "checks": {"served_context": False}}, g2)
        merged_ok = GP.merge_into_preflight(pf_pass, g2)
        ok = (GP.recheck(evidence=evidence(), g2_placement=g2, current=now, model=MODEL) == [] and all(cases.values())
              and merged_fail["verdict"] == "FAIL" and merged_cpfail["verdict"] == "FAIL" and merged_ok["verdict"] == "PASS")
        self.assertTrue(check("S04", "pre-episode re-check refuses a restarted server, an unloaded or moved model; a failed "
                                     "placement fails the G2 preflight while context/offload checks stay mandatory", ok, cases))

    def test_s05_static(self):
        src = (WS / "src/pilot/gpu_placement.py").read_text(encoding="utf-8")
        bad = [p for p in ("import socket", "import subprocess", "urlopen", "ollama serve", "keep_alive", "/api/generate",
                           "/api/chat", "os.kill(", "open(") if p in src]
        self.assertTrue(check("S05", "gpu_placement is pure: no I/O, network, process control or model loading code", not bad, bad))


def load_runner():
    spec = importlib.util.spec_from_file_location("run_gate_m5s_test", WS / "scripts" / "pilot" / "run_gate.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class FakeServer:
    """Mocked RQ2 Ollama: /api/ps state + a warm-up POST that 'loads' the model onto a chosen GPU."""
    def __init__(self, loaded, land_on=RQ2):
        self.loaded, self.land_on, self.posts, self.gets = loaded, land_on, [], []

    def http(self, ep):
        def fetch(url, timeout=15):
            self.gets.append(url)
            assert url.endswith("/api/ps"), url
            return ps(self.loaded)

        def post(url, payload, timeout=600):
            self.posts.append(url)
            self.loaded = True
            return {"choices": [{"message": {"content": "ok"}}]}
        return fetch, post

    def measure(self, port, rq1_ports, run=None):
        if not self.loaded:
            return measured()
        apps = [{"pid": 101, "gpu_uuid": RQ1, "used_memory_mib": "8800"}, {"pid": 201, "gpu_uuid": self.land_on, "used_memory_mib": "8200"}]
        return measured(rq2_mem="8500" if self.land_on == RQ2 else "300", apps=apps)


class Runner(unittest.TestCase):
    def _guard(self, RG, server, g2_placement, tmp):
        rep = Path(tmp) / "g2.json"
        rep.write_text(json.dumps({"context_gpu_preflight": {"verdict": "PASS", "gpu_placement": g2_placement}}), encoding="utf-8")
        st = SimpleNamespace(data={"gates": {"G2": {"report": str(rep)}}})
        RG.make_http, RG.evidence_for = server.http, (lambda cfg: (evidence(), None))
        RG.ISO.collect_measurements = server.measure
        sink = {}
        ep = EndpointConfig(base_url="http://127.0.0.1:11600/v1", model=MODEL)
        errs = RG.live_episode_guard({"isolation": {"prohibited_endpoints": ["http://127.0.0.1:11500"]}}, ep, "a" * 64, st, sink)
        return errs, sink

    def test_s06_live_episode_guard(self):
        attempts = []
        orig_connect, orig_collect = socket.socket.connect, ISO.collect_measurements
        socket.socket.connect = lambda self, a, *x, **k: attempts.append(a)
        try:
            b, a = good_pair()
            g2 = GP.evaluate(evidence=evidence(), before=b, after=a, model=MODEL)
            out = {}
            with tempfile.TemporaryDirectory() as d:
                RG = load_runner()
                rep = Path(d) / "g2-old.json"
                rep.write_text(json.dumps({"context_gpu_preflight": {"verdict": "PASS"}}), encoding="utf-8")
                out["g2_without_placement"] = RG.live_episode_guard({}, EndpointConfig(base_url="http://127.0.0.1:11600/v1", model=MODEL),
                                                                    "a" * 64, SimpleNamespace(data={"gates": {"G2": {"report": str(rep)}}}))
                RG = load_runner(); s = FakeServer(True)
                out["loaded_good"] = self._guard(RG, s, g2, d) + (len(s.posts),)
                RG = load_runner(); s = FakeServer(False)
                out["reload_good"] = self._guard(RG, s, g2, d) + (len(s.posts),)
                RG = load_runner(); s = FakeServer(False, land_on=RQ1)
                out["reload_on_rq1_gpu"] = self._guard(RG, s, g2, d) + (len(s.posts),)
        finally:
            socket.socket.connect, ISO.collect_measurements = orig_connect, orig_collect
        ok = (out["g2_without_placement"] == ["G2 positive GPU placement is not PASS"]
              and out["loaded_good"][0] == [] and out["loaded_good"][1].get("kind") == "recheck-loaded" and out["loaded_good"][2] == 0
              and out["reload_good"][0] == [] and out["reload_good"][1]["placement"]["verdict"] == "PASS" and out["reload_good"][2] == 1
              and any("placement after reload" in e for e in out["reload_on_rq1_gpu"][0]) and not attempts)
        self.assertTrue(check("S06", "pre-episode guard: refuses a pre-M5S G2 report without placement; re-checks a loaded "
                                     "model; re-verifies placement around a reload and refuses a reload onto an RQ1 GPU; "
                                     "evidence recorded; zero real network attempts", ok,
                              {k: (v[0], v[1].get("kind") if isinstance(v, tuple) else None) if isinstance(v, tuple) else v
                               for k, v in out.items()}))

    def test_s07_live_preflight_binding(self):
        RG = load_runner()
        reg = {"approvals": [{"id": f"A{i}", "area": ar, "approver": "Researcher X", "date": "2026-12-01",
                              "decision": f"approved; GPU {RQ2}"} for i, ar in enumerate(ISO.APPROVAL_AREAS)]}
        cfg = {"approvals": {ar: f"A{i}" for i, ar in enumerate(ISO.APPROVAL_AREAS)},
               "isolation": {"prohibited_endpoints": ["http://127.0.0.1:11500"]}}
        orig_load, orig_collect = ISO.load_json, ISO.collect_measurements
        ep = EndpointConfig(base_url="http://127.0.0.1:11600/v1", model=MODEL)
        out = {}
        try:
            RG.ISO.load_json = lambda p: reg if str(p).endswith("RQ2_APPROVALS.json") else orig_load(p)
            RG.evidence_for = lambda c: (evidence(), None)
            for name, m in (("good", measured()), ("cvd_index", measured(cvd="1")), ("cvd_unset", measured(cvd=None))):
                RG.ISO.collect_measurements = lambda port, rq1, run=None, _m=m: _m
                out[name] = RG.live_preflight_errors(cfg, ep)
            bad = json.loads(json.dumps(reg))
            bad["approvals"][3]["decision"] = "approved; dedicated GPU"
            RG.ISO.load_json = lambda p: bad if str(p).endswith("RQ2_APPROVALS.json") else orig_load(p)
            RG.ISO.collect_measurements = lambda port, rq1, run=None: measured()
            out["approval_without_uuid"] = RG.live_preflight_errors(cfg, ep)
        finally:
            ISO.load_json, ISO.collect_measurements = orig_load, orig_collect
        ok = (out["good"] == [] and any("CUDA_VISIBLE_DEVICES" in e for e in out["cvd_index"])
              and any("CUDA_VISIBLE_DEVICES" in e for e in out["cvd_unset"])
              and any("does not name the approved GPU UUID" in e for e in out["approval_without_uuid"]))
        self.assertTrue(check("S07", "every live gate requires the RQ2 server bound to exactly the approved UUID, and the "
                                     "UUID named in the isolation approval (checked before any load)", ok, out))


class Identity(unittest.TestCase):
    def test_s08_package_identity(self):
        m5r = json.loads((WS / "manifests/M5R_PILOT_PACKAGE.json").read_text(encoding="utf-8"))
        m5s = CI.load_manifest(WS)
        real = CI.compare(CI.current_identity(WS), m5s)
        arch = {rel: hashlib.sha256((WS / "archive/m5r-pilot-package" / rel).read_bytes()).hexdigest() == m5r["files"][rel]
                for rel in (m5s or {}).get("changes_from_m5r", {}).get("changed", [])}
        ok = (CI.MANIFEST == "manifests/M5S_PILOT_PACKAGE.json" and real == []
              and m5r["identity_sha256"] == "cc34aef6dae29adf25307d5938f996d6ef4e496b484f80ff8ee8a8e4e56b65ad"
              and m5s["previous_package"]["identity_sha256"] == m5r["identity_sha256"]
              and m5s["identity_sha256"] != m5r["identity_sha256"] and arch and all(arch.values())
              and "src/pilot/gpu_placement.py" in m5s["changes_from_m5r"]["added"])
        self.assertTrue(check("S08", "new M5S package identity verifies; the M5R manifest is unchanged and every replaced M5R "
                                     "file is archived byte-exact", ok, {"real": real, "archived": arch,
                                                                         "changes": (m5s or {}).get("changes_from_m5r")}))


if __name__ == "__main__":
    unittest.main()
