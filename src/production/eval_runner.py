"""Backend-aware evaluation runner (M7D). Subclasses the committed M7C EvalRunner WITHOUT modifying it.

Everything scientific is inherited unchanged: plans, claims, exactly-once commits, resume, retry classification, the
library guard, the provenance guard. What changes is WHERE an episode runs: the backend supplies endpoint, model
client, environment bridge, task mapping and the per-episode guards. Real execution stays fail-closed:
  * an experimental plan needs the full M7C lineage guard AND backend.preflight_errors() == [] AND a non-injected
    production backend; the M7C held-out gate still refuses real H tasks;
  * a synthetic plan never runs against a real (non-injected) production backend (no GPU time on fixtures);
  * a failed per-episode guard (model not resident / placement not verified) halts the worker before the episode:
    nothing is committed and the unit stays claimable.
"""
from __future__ import annotations

import json
from datetime import timedelta

from analysis.rq2_stats import score
from corpus.state_manifest import sha256_bytes
from evaluation import runner as R
from evaluation.mock_policy import SkillAwareMock
from evaluation.provenance import heldout_gate, load_register, require_experimental_lineage
from production.backends import MockBackend, WorkerHalt
from streams.checkpoints import atomic_write, dumps

PRODUCTION_FILES = ["src/production/backends.py", "src/production/eval_runner.py"]


class BackendEvalRunner(R.EvalRunner):
    def __init__(self, *a, backend=None, register=None, **k):
        super().__init__(*a, **k)
        self.backend = backend or MockBackend()
        self.register = register
        self.binding["backend"] = {"kind": self.backend.kind, "synthetic": self.backend.synthetic,   # worker-independent:
                                   "model": self.backend.endpoint.model,                           # any approved worker
                                   "approved_digest": getattr(self.backend, "digest", None)}       # may resume the plan
        self.binding["production_identity_sha256"] = sha256_bytes(json.dumps(
            {f: sha256_bytes((self.ws / f).read_bytes()) for f in PRODUCTION_FILES}, sort_keys=True).encode())

    def gates(self) -> list:
        reg = self.register if self.register is not None else load_register(self.ws)
        errs = heldout_gate(self.plan, reg, None)
        if self.plan["designation"] == "experimental":
            errs += require_experimental_lineage(plan=self.plan, cfg=self.cfg, store=self.b.store, records=self.records,
                                                 register=reg, main_factory=None)
            if self.backend.kind != "production" or self.backend.synthetic:
                errs.append(f"experimental plans need a non-injected production backend (got {self.backend.kind}, "
                            f"synthetic={self.backend.synthetic})")
            else:
                errs += self.backend.preflight_errors()
        elif self.backend.kind == "production" and not self.backend.synthetic:
            errs.append("a synthetic-validation plan never runs on a real production backend")
        elif self.backend.kind == "production":
            errs += self.backend.preflight_errors()        # injected wiring test: the same preflight code path
        return errs

    def _prepare(self):
        from pilot.library_guard import LibraryGuard
        from pilot.model_adapter import hermes_config_yaml
        import os
        self.ep = self.backend.endpoint
        if not (self.home / "skills").exists():
            (self.home / "skills").mkdir(parents=True)
            (self.home / "config.yaml").write_text(hermes_config_yaml(self.ep, tuple(R.PLUGINS)), encoding="utf-8")
            for name, (desc, mod) in R.PLUGINS.items():
                p = self.home / "plugins" / name
                p.mkdir(parents=True)
                (p / "plugin.yaml").write_text(f"name: {name}\nversion: \"0.2.0\"\ndescription: {json.dumps(desc)}\n", encoding="utf-8")
                (p / "__init__.py").write_text(f"from {mod} import register  # noqa: F401\n", encoding="utf-8")
        os.environ["HERMES_HOME"] = str(self.home)
        for d in ("episodes", "env-logs", "cwd"):
            (self.wdir / d).mkdir(parents=True, exist_ok=True)
        self._bridge = self._bridge or self.backend.bridge(self.wdir / "env-logs")
        self._guard = self._guard or LibraryGuard(self.home / "skills", self.b.root)
        vp = self.wdir / "verified-placement.json"
        if vp.exists() and getattr(self.backend, "verified_placement", None) is None and self.backend.kind == "production":
            self.backend.verified_placement = json.loads(vp.read_bytes())

    def _episode(self, unit, aid, fault: dict) -> dict:
        from pilot import driver as DR
        from pilot import library_guard_plugin as LGP
        from pilot.model_adapter import CallRecorder
        from pilot.outcomes import PilotCheckpoint
        perr = self.backend.pre_episode_errors()
        if perr:
            raise WorkerHalt(f"pre-episode guard failed on worker {self.worker}: {perr[:3]}")
        if getattr(self.backend, "verified_placement", None) is not None:
            atomic_write(self.wdir / "verified-placement.json", dumps(self.backend.verified_placement))
        b = self.cfg.budgets
        epi = f"{unit['unit_key']}-a{aid.rsplit(':a', 1)[1]}"
        env_task, split = self.backend.env_task(unit)
        spec = DR.PilotEpisodeSpec(episode_id=epi, condition=unit["state_id"], env_task_id=env_task, split=split,
                                   seed=unit["seed"], action_limit=b["action_limit"], max_iterations=b["max_iterations"],
                                   virtual_time=self.n.EPOCH + timedelta(days=1), run_id=self.plan["plan_id"], phase="M7D",
                                   identities={"unit_id": unit["unit_id"], "attempt_id": aid, "state_id": unit["state_id"],
                                               "worker": self.worker, "backend": self.backend.kind})
        policy = SkillAwareMock(self.b.corpus.members(unit["family"]), faults=fault.get("model_faults"))
        factory = self.backend.main_factory(policy)
        bridge = self._bridge
        start_orig = bridge.start
        if fault.get("env_start_error"):
            def boom(*a, **k):
                raise RuntimeError("simulated environment start failure (test)")
            bridge.start = boom
        LGP.STATE["test_disable"] = bool(fault.get("disable_guard"))
        try:
            res = DR.run_pilot_episode(spec, bridge=bridge, conditions=R._Restore(self), skill_usage=self.n.su,
                                       clock_cls=self.n.VirtualClock, out_dir=self.wdir / "episodes",
                                       ckpt=PilotCheckpoint(self.wdir / "pilot-checkpoint.json"), cwd=str(self.wdir / "cwd"),
                                       endpoint=self.ep, recorder=CallRecorder(), model_label=self.backend.model_label,
                                       data_class=self.backend.data_class, main_factory=factory,
                                       skills_root=self.home / "skills", library_guard=self._guard)
        finally:
            bridge.start = start_orig
            LGP.STATE["test_disable"] = False
        reason = res["verified_outcome"]["termination_reason"]
        calls = [json.loads(l) for l in (self.wdir / "episodes" / f"{epi}.model-calls.jsonl").read_text(encoding="utf-8").splitlines() if l]
        main = [c for c in calls if c.get("origin") == "main"]
        last_cls = [v.get("class") for v in (main[-1].get("classification") or [])] if main else []
        if reason == "agent_ended_incomplete" and "malformed_arguments_json" in last_cls:
            reason = "malformed_tool_call_termination"
        y = score(reason)
        oc = ("protocol_violation" if reason == "protocol_violation_skill_mutation" else
              "infrastructure" if reason in R.INFRA else "success" if y == 1 else "scientific_failure")
        rt_p = self.wdir / "episodes" / f"{epi}.nonhashed-realtime.json"
        rt = json.loads(rt_p.read_bytes()) if rt_p.exists() else {}
        lat = [c.get("wall_seconds") for c in rt.get("model_call_wall") or [] if isinstance(c.get("wall_seconds"), (int, float))]
        no_usage = sum(1 for c in calls if (c.get("response") or {}).get("usage") is None)
        att = {"attempt_id": aid, "episode_id": epi, "termination_reason": reason, "outcome_class": oc, "y": y,
               "result_file": f"workers/{self.worker}/episodes/{epi}.result.json",
               "result_sha256": sha256_bytes((self.wdir / "episodes" / f"{epi}.result.json").read_bytes())}
        return {"attempt": att, "result": res, "wall": rt.get("wall_seconds"),
                "latency": {"calls": len(lat), "sum_seconds": sum(lat) if lat else None, "max_seconds": max(lat) if lat else None},
                "calls_without_usage": no_usage}

    def _record(self, unit, attempts, last) -> dict:
        rec = super()._record(unit, attempts, last)
        tok = dict(rec["measurements"]["token_usage"])
        tok["source"] = self.backend.token_source
        if last.get("calls_without_usage"):
            tok.update({"prompt": None, "completion": None,
                        "note": f"{last['calls_without_usage']} call(s) returned no usage: totals not reported"})
        rec["measurements"]["token_usage"] = tok
        rec["measurements"]["wall_seconds"]["source"] = self.backend.wall_source
        rec["measurements"]["model_call_latency"] = last.get("latency")
        rec["provenance"]["backend"] = {"kind": self.backend.kind, "synthetic": self.backend.synthetic,
                                        "model_label": self.backend.model_label, "worker": self.worker,
                                        "injected": getattr(self.backend, "injected", None)}
        return rec
