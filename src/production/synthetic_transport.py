"""SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE.

Injected transport for laptop rehearsals of the PRODUCTION code path (StageBackend preflight, per-episode placement
guard, Hermes agent loop, stage/split binding): mocked /api/tags /api/ps, mocked nvidia-smi + /proc measurements (the
M5S placement fixtures), the FakeALFWorld fixture environment and the offline scripted model client. Because hooks are
injected, every backend built here is structurally synthetic (ProductionBackend.synthetic is True): it can never serve
an experimental plan, and every record it produces says "injected test transport".
Used only by `rq2ctl worker ... --synthetic-transport`, which refuses any experiment not designated synthetic-validation.
"""
from __future__ import annotations

import copy, json, os, sys
from pathlib import Path

AREAS = ("model-identity-and-context", "hermes-source-and-packaging", "thinking-mode", "rq1-safe-isolation")
ENDPOINT = "http://127.0.0.1:11600/v1"


def _t5(ws: Path):
    os.environ.setdefault("RQ2_WS", str(ws))
    p = str(Path(ws) / "tests" / "m5s")
    if p not in sys.path:
        sys.path.insert(0, p)
    import test_m5s_placement as T5          # M5S placement fixtures (its tests are not run)
    return T5


def fixture(ws: Path, worker_id: str, runtime_root: Path) -> tuple:
    """(worker, deploy, register) fixtures. The register lives IN MEMORY only (never written to RQ2_APPROVALS.json)."""
    T5 = _t5(ws)
    ev_p = Path(runtime_root) / "synthetic-evidence.json"
    ev_p.parent.mkdir(parents=True, exist_ok=True)
    ev_p.write_text(json.dumps({**T5.evidence(), "rq2_ollama": {"port": 11600, "models_dir": "/srv/rq2/models",
                                                                "num_parallel": 1}}, indent=1), encoding="utf-8")
    worker = {"worker_id": worker_id, "gpu_uuid": T5.RQ2, "endpoint": ENDPOINT, "models_dir": "/srv/rq2/models",
              "runtime_root": str(Path(runtime_root).relative_to(Path(ws).resolve())).replace("\\", "/"),
              "isolation_evidence": str(ev_p.resolve().relative_to(Path(ws).resolve())).replace("\\", "/")}
    deploy = {"model": {"name": T5.MODEL, "approved_digest": "a" * 64, "num_ctx": 65536},
              "alfworld": {"data_dir": "/srv/alfworld", "expected_data_identity": "synthetic"},
              "approvals": {a: f"SYNTHETIC-{a}" for a in AREAS}, "rq1_endpoints": ["http://127.0.0.1:11500/v1"]}
    reg = {"approvals": [{"id": f"SYNTHETIC-{a}", "area": a, "approver": "synthetic fixture", "date": "2026-11-29",
                          "decision": f"SYNTHETIC FIXTURE (in memory, never written) {T5.RQ2} {ENDPOINT}"} for a in AREAS]}
    return worker, deploy, reg


def hooks(ws: Path, state: dict | None = None) -> dict:
    T5 = _t5(ws)
    from pilot import env_backends as EBK
    from pilot import mock_endpoint as MK
    st = state if state is not None else {"loaded": False, "gpu_present": True, "posts": 0}

    def measure(port, rq1):
        st["calls"] = st.get("calls", 0) + 1
        if st.get("vanish_at") and st["calls"] >= st["vanish_at"]:
            st["gpu_present"] = False
        m = T5.measured(rq2_mem="8500" if st["loaded"] else "300", apps=copy.deepcopy(T5.LOADED_APPS) if st["loaded"] else None)
        if not st["gpu_present"]:
            m["gpus"] = [g for g in m["gpus"] if g["uuid"] != T5.RQ2]
        return m

    def http(url, timeout=15):
        if url.endswith("/api/tags"):
            return {"models": [{"name": T5.MODEL, "digest": st.get("digest", "a" * 64)}]}
        if url.endswith("/api/version"):
            return {"version": "0.0-synthetic"}
        if url.endswith("/api/ps"):
            return T5.ps(st["loaded"])
        raise AssertionError(f"unexpected synthetic request {url}")

    def post(url, payload, timeout=600):
        st["posts"] += 1
        st["loaded"] = True
        return {}
    http.post = post
    env = lambda log_root, probe_only=False: None if probe_only else EBK.fake_bridge(log_root)   # noqa: E731
    return {"http": http, "measure": measure, "env": env, "client": lambda policy: MK.factory(policy),
            "clock": lambda: "2026-11-29T00:00:00Z", "_state": st}


def backend(ws: Path, stage: str, worker_id: str, runtime_root: Path, state: dict | None = None):
    from production.stage_backend import StageBackend
    w, d, reg = fixture(ws, worker_id, runtime_root)
    h = hooks(ws, state)
    st = h.pop("_state")
    be = StageBackend(ws, w, d, reg, stage=stage, **h)
    assert be.synthetic, "an injected backend must be synthetic"
    return be, w, reg, st
