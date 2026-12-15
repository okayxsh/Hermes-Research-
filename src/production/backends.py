"""Execution backends for the evaluation runner (M7D). SYNTHETIC tests only on this laptop; real use is fail-closed.

A backend supplies everything that differs between the offline mock and a real worker: endpoint, model client,
environment bridge, task mapping, preflight and per-episode guards, and the provenance labels of runtime/tokens.

  MockBackend        exactly the M7C behaviour (offline scripted model, FakeALFWorld fixture, no network).
  ProductionBackend  one approved GPU worker: its dedicated approved Ollama endpoint (OpenAI-compatible /v1, Hermes's
                     own client, NO injected factory), the real ALFWorld 0.4.2 adapter via the verified RQ1 bundle with
                     dataset-identity verification, and - reusing the M5R/M5S pilot protections unchanged -
                       * endpoint safety (explicit /v1, never port 11434, equal to the approved endpoint, never an RQ1
                         server)                                                        pilot.isolation
                       * recorded approvals for the four pilot areas, the worker's GPU UUID named verbatim in the
                         rq1-safe-isolation decision and the worker's endpoint named in it   pilot.isolation / gpu_placement
                       * declared isolation evidence vs MEASURED server process, model store, env and GPU binding
                       * model digest from /api/tags == the approved 64-hex digest; loaded-model re-check (/api/ps:
                         context, full GPU residency, digest) and positive GPU placement before EVERY episode; an
                         unloaded model is re-loaded by one 1-token request to the approved server and placement is
                         re-verified from before/after snapshots (as the pilot's live gates do)
                     Anything unmeasurable or missing refuses. Measurement (/proc + nvidia-smi) is Linux-only.
Injection (tests): http / measure / env / client hooks may replace transport and environment. ANY injection makes the
backend structurally synthetic: it can never serve an experimental plan and its records are labelled accordingly.
"""
from __future__ import annotations

import json, os, re
from pathlib import Path

FIXTURE_TASK = "fake-pick-and-place-m4b"
REAL_SPLIT_RE = re.compile(r"^(valid_seen|valid_unseen):")


class BackendRefused(RuntimeError):
    pass


class WorkerHalt(RuntimeError):
    """Raised before an episode when the worker must stop (placement/model guard failed): nothing is committed, the
    attempt stays recorded (aborted on resume) and the unit stays claimable after recovery."""


class MockBackend:
    kind, synthetic = "offline-mock", True
    token_source = "offline mock formula (NOT real model tokens)"
    wall_source = "laptop CPU wall clock of a mock episode (NOT GPU runtime)"

    def __init__(self):
        from pilot.model_adapter import EndpointConfig
        from pilot import mock_endpoint as MK
        self.endpoint = EndpointConfig(base_url="http://127.0.0.1:9/v1", model="rq2-scripted-fake", kind="mock")
        self.model_label = MK.LABEL
        self.data_class = "engineering-offline-mock (synthetic validation; no evidential value)"

    def preflight_errors(self) -> list:
        return []

    def pre_episode_errors(self) -> list:
        return []

    def bridge(self, log_root: Path):
        from pilot import env_backends as EBK
        return EBK.fake_bridge(log_root)

    def env_task(self, unit) -> tuple:
        return FIXTURE_TASK, "fixture"

    def main_factory(self, policy):
        from pilot import mock_endpoint as MK
        return MK.factory(policy)


class ProductionBackend:
    kind = "production"
    token_source = "endpoint-reported usage fields (Ollama OpenAI-compatible /v1)"
    wall_source = "measured wall clock of the live episode on the worker host"

    def __init__(self, ws, worker: dict, deploy: dict, register: dict, *, http=None, measure=None, env=None, client=None,
                 resolver=None, clock=None):
        from pilot.model_adapter import EndpointConfig
        self.ws, self.w, self.d, self.reg = Path(ws), worker, deploy, register or {"approvals": []}
        m = deploy["model"]
        self.digest = m.get("approved_digest")
        self.endpoint = EndpointConfig(base_url=worker["endpoint"], model=m["name"], kind="ollama",
                                       num_ctx=m.get("num_ctx", 65_536), max_tokens=m.get("max_tokens", 2048),
                                       seed=m.get("seed"), extra_request_overrides=m.get("request_overrides") or {})
        self._http, self._measure, self._env, self._client = http, measure, env, client
        self.injected = sorted(k for k, v in (("http", http), ("measure", measure), ("env", env), ("client", client)) if v)
        self.synthetic = bool(self.injected)
        if self.synthetic:
            self.token_source = "injected test transport (NOT a real endpoint; NOT real model tokens)"
            self.wall_source = "laptop wall clock of an injected-transport wiring test (NOT GPU runtime)"
        self.resolver = resolver
        self.clock = clock
        self.model_label = (f"ollama:{m['name']} @ {worker['endpoint']} (approved digest {self.digest}; worker "
                            f"{worker['worker_id']} GPU {worker['gpu_uuid']})")
        self.data_class = ("SYNTHETIC wiring test (injected: " + ",".join(self.injected) + ")") if self.synthetic \
            else "experimental (approved worker, approved endpoint, real ALFWorld)"
        self.evidence = None
        self.placement_log = []

    # ---------------------------------------------------------------- helpers
    def _pilot_cfg(self) -> dict:
        return {"endpoint": {"base_url": self.w["endpoint"]},
                "isolation": {"approved_rq2_endpoint": self.w["endpoint"],
                              "prohibited_endpoints": list(self.d.get("rq1_endpoints") or [])},
                "approvals": dict(self.d.get("approvals") or {})}

    def _fetch(self):
        if self._http:
            return self._http
        from pilot import isolation as ISO
        import urllib.request

        def fetch_json(url, timeout=15):
            ISO.check_request("GET", url, self.endpoint.base_url)
            with urllib.request.urlopen(url, timeout=timeout) as r:      # noqa: S310 - approved endpoint only
                return json.loads(r.read().decode("utf-8"))
        return fetch_json

    def _post(self):
        if self._http and hasattr(self._http, "post"):
            return self._http.post
        from pilot import isolation as ISO
        import urllib.request

        def post_json(url, payload, timeout=600):
            ISO.check_request("POST", url, self.endpoint.base_url)
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                         headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as r:      # noqa: S310
                return json.loads(r.read().decode("utf-8"))
        return post_json

    def _root(self):
        u = self.endpoint.base_url.rstrip("/")
        return u[:-3] if u.endswith("/v1") else u

    def _port(self):
        from pilot import isolation as ISO
        return ISO.parse_endpoint(self.endpoint.base_url)["port"]

    def _rq1_local_ports(self):
        from pilot import isolation as ISO
        out = []
        for p in self.d.get("rq1_endpoints") or []:
            try:
                pe = ISO.parse_endpoint(p)
                if ISO.canonical_host(pe["host"]) == ISO.LOCAL:
                    out.append(pe["port"])
            except ISO.IsolationRefused:
                continue
        return out

    def _measured(self):
        if self._measure:
            return self._measure(self._port(), self._rq1_local_ports())
        from pilot import isolation as ISO
        return ISO.collect_measurements(self._port(), self._rq1_local_ports())

    def _snapshot(self):
        from pilot import gpu_placement as GP
        from pilot.gates import now_utc
        return GP.snapshot(self._measured(), self._fetch()(self._root() + "/api/ps"), self.endpoint.model,
                           self.clock() if self.clock else now_utc())

    # ---------------------------------------------------------------- gates
    def preflight_errors(self) -> list:
        from pilot import code_identity as CI
        from pilot import gpu_placement as GP
        from pilot import isolation as ISO
        from pilot.model_adapter import endpoint_identity
        errs = []
        errs += [f"pilot code identity: {e}" for e in CI.compare(CI.current_identity(self.ws), CI.load_manifest(self.ws))]
        errs += self.endpoint.validate()
        if not (isinstance(self.digest, str) and re.fullmatch(r"[0-9a-f]{64}", self.digest)):
            errs.append("model.approved_digest must be the full 64-hex Ollama digest recorded in the approval")
        cfg = self._pilot_cfg()
        kw = {"resolver": self.resolver} if self.resolver else {}
        errs += ISO.endpoint_safety_errors(cfg, **kw)
        errs += ISO.approvals_errors(cfg, self.reg)
        iso_ref = cfg["approvals"].get(GP.ISOLATION_AREA)
        rec = next((a for a in self.reg.get("approvals", []) if isinstance(a, dict) and a.get("id") == iso_ref), None)
        if rec is None or self.w["endpoint"] not in str(rec.get("decision") or ""):
            errs.append("the rq1-safe-isolation approval decision does not name this worker's endpoint verbatim")
        ev_path = self.w.get("isolation_evidence")
        ev = None
        if not ev_path:
            errs.append("worker has no isolation_evidence file")
        else:
            p = (self.ws / ev_path).resolve()
            try:
                p.relative_to(self.ws.resolve())
                ev = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                errs.append(f"isolation evidence unreadable or outside the workspace: {type(e).__name__}")
        if ev is not None:
            if (ev.get("rq2_gpu") or {}).get("uuid") != self.w["gpu_uuid"]:
                errs.append("isolation evidence names a different GPU than this worker's approved GPU")
            if _norm(str((ev.get("rq2_ollama") or {}).get("models_dir", ""))) != _norm(str(self.w.get("models_dir", ""))):
                errs.append("isolation evidence names a different model store than this worker's")
            errs += ISO.evidence_errors(ev, self._port())
            errs += GP.config_errors(ev, self.reg, cfg["approvals"])
        self.evidence = ev
        if errs:
            return errs                                   # nothing is measured or requested before static checks pass
        measured = self._measured()
        errs += ISO.measurement_errors(ev, measured, self.endpoint.num_ctx)
        errs += GP.binding_errors(ev, measured)
        if errs:
            return errs
        ident = endpoint_identity(self.endpoint.base_url, self.endpoint.model, self._fetch())
        if ident["errors"] or not ident["model_present"]:
            errs.append(f"endpoint identity not verifiable or model absent: {ident['errors'][:2]}")
        elif ident["digest"] != self.digest:
            errs.append("served model digest differs from the approved digest")
        try:
            self.bridge(None, probe_only=True)
        except Exception as e:  # noqa: BLE001
            errs.append(f"ALFWorld adapter/dataset: {type(e).__name__}: {str(e)[:200]}")
        return errs

    def pre_episode_errors(self) -> list:
        """Loaded model + positive GPU placement right before an episode (reload is re-verified)."""
        from pilot import context_preflight as CP
        from pilot import gpu_placement as GP
        before = self._snapshot()
        if not before["measured"].get("supported"):
            return ["server/GPU state not measurable: placement cannot be verified"]
        errs = CP.recheck_loaded(before["ps"], self.endpoint.model, self.digest, self.endpoint.num_ctx)
        if errs and "not loaded" in errs[0]:
            self._post()(self.endpoint.base_url.rstrip("/") + "/chat/completions",
                         {"model": self.endpoint.model, "messages": [{"role": "user", "content": "ok"}], "max_tokens": 1,
                          "temperature": 0.0, "stream": False})
            after = self._snapshot()
            placement = GP.evaluate(evidence=self.evidence, before=before, after=after, model=self.endpoint.model)
            self.placement_log.append({"kind": "reload-reverified", "verdict": placement["verdict"]})
            errs = CP.recheck_loaded(after["ps"], self.endpoint.model, self.digest, self.endpoint.num_ctx)
            if placement["verdict"] != "PASS":
                errs.append("GPU placement after (re)load not positively verified: "
                            + ", ".join(k for k, v in placement["checks"].items() if not v))
            else:
                self.verified_placement = placement
        else:
            ref = getattr(self, "verified_placement", None)
            if ref is None:
                errs.append("no verified placement in this worker process yet (the model was already loaded): unload "
                            "it or restart the RQ2 server so the first load is verified, never assumed")
            else:
                errs += GP.recheck(evidence=self.evidence, g2_placement=ref, current=before, model=self.endpoint.model)
            self.placement_log.append({"kind": "recheck-loaded", "errors": errs[:3]})
        return errs

    # ---------------------------------------------------------------- execution pieces
    def bridge(self, log_root, probe_only=False):
        if self._env:
            return self._env(log_root, probe_only=probe_only)
        import functools
        from pilot import env_backends as EBK
        a = self.d["alfworld"]
        splits = set(a.get("allowed_splits") or ["valid_seen"])
        if not splits <= {"valid_seen", "train"}:
            raise BackendRefused("allowed_splits may only contain valid_seen (V) and train (streams); valid_unseen (H) "
                                 "needs the A9 authorisation and a gated adapter (M7E)")
        EBK.assert_no_unseen_access()
        from rq1.bridge.adapters.alfworld_v042 import RealALFWorldAdapter
        from rq1.bridge.adapters.capabilities import probe_alfworld_capabilities
        data_dir = Path(a["data_dir"])
        index = EBK.build_real_index(data_dir)
        if index.identity != a["expected_data_identity"]:
            raise BackendRefused(f"ALFWorld data identity {index.identity} != approved {a['expected_data_identity']}")
        report = probe_alfworld_capabilities(data_dir, task_index=index)
        if not report.real_adapter_ready:
            raise BackendRefused(f"real ALFWorld adapter not ready: {report.details}")
        self.alfworld_report = report.to_dict()
        if probe_only:
            return None
        factory = functools.partial(RealALFWorldAdapter, data_dir, None, index)
        return EBK.PilotBridge(Path(log_root), factory, f"RealALFWorldAdapter (alfworld {report.version}; data_identity "
                                                        f"{index.identity}; worker {self.w['worker_id']})", splits)

    def env_task(self, unit) -> tuple:
        if self._env and unit["task_id"].startswith("synthetic-"):
            return FIXTURE_TASK, "fixture"                # injected fixture environment (wiring test)
        m = REAL_SPLIT_RE.match(unit["task_id"])
        if not m:
            raise BackendRefused(f"task {unit['task_id']} is not a real V/H task id")
        return unit["task_id"], m.group(1)

    def main_factory(self, policy):
        if self._client:
            return self._client(policy)
        return None                                      # Hermes builds its own OpenAI client to the approved endpoint


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p)) if p else ""
