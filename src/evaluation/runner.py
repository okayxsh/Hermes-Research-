"""RQ2 M7C valuation / held-out evaluation runner. SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE.

Reuses, unchanged: the pilot episode driver (src/pilot/driver.py: fresh genuine Hermes AIAgent per attempt, environment-
verified outcome, M5R library guard, outcome classes with violation precedence), the M4B in-process FakeALFWorld bridge,
the offline mock endpoint, M7A state materialization, and the M7B attempt log.

Per unit (one task x seed x condition):
  claim (O_EXCL, per unit) -> attempt record -> restore the FROZEN M7A state into this worker's fixed evaluation home
  (materialize + pilot LibraryGuard freeze/rebuild_and_verify) -> genuine episode -> classify (M5S SAP classes) ->
  infrastructure failures retried up to retry.infrastructure_max_retries; scientific failures NEVER retried;
  protocol violation => committed as missing + STOPPED -> commit: unit result (atomic) then an O_EXCL commit marker
  holding its sha256 (exactly-once; a second commit of the same unit is refused) -> attempt completed -> release claim.
Resume verifies the binding (plan, config, engine/pilot/M7A identities) and every committed result; corrupted or missing
committed results fail closed. Workers are isolated: own evaluation home, endpoint, environment bridge, pilot checkpoint,
episode artifacts and lock; the plan's commit area is shared and safe across worker processes.
Real models, real ALFWorld and real held-out tasks are NOT executable here (provenance guard + gates refuse them).
"""
from __future__ import annotations

import hashlib, json, os, shutil
from datetime import timedelta
from pathlib import Path

from analysis.rq2_stats import score
from corpus.condition_builder import safe_root
from corpus.state_manifest import canonical_bytes, sha256_bytes
from evaluation.mock_policy import SkillAwareMock
from evaluation.plan import BANNER, EvalConfig
from evaluation.provenance import heldout_gate, load_register, require_experimental_lineage
from streams.checkpoints import AttemptLog, atomic_write, dumps

ENGINE_FILES = ["src/evaluation/plan.py", "src/evaluation/provenance.py", "src/evaluation/runner.py",
                "src/evaluation/mock_policy.py", "src/evaluation/export.py", "src/pilot/driver.py",
                "src/pilot/session.py", "src/pilot/outcomes.py", "src/pilot/library_guard.py", "src/pilot/mock_endpoint.py",
                "src/corpus/condition_builder.py", "src/analysis/rq2_stats.py"]
FAIL_POINTS = ("before-episode", "after-restore", "after-episode", "between-result-and-commit", "after-commit")
PLUGINS = {"rq2-alfworld": ("RQ2 evaluation bridge to RQ1 FakeALFWorld tools.", "m4b.alfworld_plugin"),
           "rq2-library-guard": ("RQ2: vetoes skill_manage (read-only skill library).", "pilot.library_guard_plugin")}
FIXTURE_TASK = "fake-pick-and-place-m4b"
INFRA = {"environment_start_error", "environment_error", "model_transport_error", "agent_runtime_error", "success_unobservable"}


class EvalError(RuntimeError):
    pass


class DuplicateResult(EvalError):
    pass


class InjectedInterruption(RuntimeError):
    """Test-only simulated crash."""


def engine_identity(ws: Path) -> str:
    return sha256_bytes(canonical_bytes({f: sha256_bytes((Path(ws) / f).read_bytes()) for f in ENGINE_FILES}))


class _Restore:
    def __init__(self, runner):
        self.r = runner

    def restore(self, state_id):
        return self.r._restore(state_id)


class EvalRunner:
    def __init__(self, ws, run_root, plan: dict, cfg: EvalConfig, builder, native, worker_id: str, *, records=None):
        from pilot import code_identity as CI
        self.ws, self.root = Path(ws).resolve(), safe_root(ws, run_root)
        if plan.get("plan_sha256") != sha256_bytes(canonical_bytes({k: v for k, v in plan.items() if k != "plan_sha256"})):
            raise EvalError("plan hash does not match its content")
        if plan["config_sha256"] != cfg.config_sha256:
            raise EvalError("evaluation configuration does not match the plan")
        if not worker_id.replace("-", "").isalnum():
            raise EvalError("worker id must be alphanumeric (dashes allowed)")
        self.plan, self.cfg, self.b, self.n, self.worker = plan, cfg, builder, native, worker_id
        self.records = records or {}
        self.dir = self.root / "eval-runs" / plan["plan_id"]
        self.wdir = self.dir / "workers" / worker_id
        self.home = builder.root / "eval" / f"{plan['plan_id']}-{worker_id}"
        self.binding = {"schema": "rq2-eval-binding-v1", "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"],
                        "config_sha256": cfg.config_sha256, "engine_identity_sha256": engine_identity(self.ws),
                        "pilot_identity_sha256": CI.load_manifest(self.ws)["identity_sha256"],
                        "m7a_identity_sha256": json.loads((self.ws / "manifests/M7A_PACKAGE.json").read_text(encoding="utf-8"))["identity_sha256"],
                        "designation": plan["designation"], "banner": BANNER}
        self.states = {}
        self._frozen, self._guard, self._bridge, self._fail_now = set(), None, None, None

    # ------------------------------------------------------------------ gates
    def gates(self) -> list:
        reg = load_register(self.ws)
        errs = heldout_gate(self.plan, reg, None)
        if self.plan["designation"] == "experimental":
            errs += require_experimental_lineage(plan=self.plan, cfg=self.cfg, store=self.b.store, records=self.records,
                                                 register=reg, main_factory=None)
            errs.append("real model / ALFWorld adapters are not executable in M7C")
        return errs

    # ------------------------------------------------------------------ worker home
    def _prepare(self):
        from pilot.model_adapter import EndpointConfig, hermes_config_yaml
        self.ep = EndpointConfig(base_url="http://127.0.0.1:9/v1", model="rq2-scripted-fake", kind="mock")
        if not (self.home / "skills").exists():
            (self.home / "skills").mkdir(parents=True)
            (self.home / "config.yaml").write_text(hermes_config_yaml(self.ep, tuple(PLUGINS)), encoding="utf-8")
            for name, (desc, mod) in PLUGINS.items():
                p = self.home / "plugins" / name
                p.mkdir(parents=True)
                (p / "plugin.yaml").write_text(f"name: {name}\nversion: \"0.2.0\"\ndescription: {json.dumps(desc)}\n", encoding="utf-8")
                (p / "__init__.py").write_text(f"from {mod} import register  # noqa: F401\n", encoding="utf-8")
        os.environ["HERMES_HOME"] = str(self.home)        # one worker per process: plugins load from this home
        for d in ("episodes", "env-logs", "cwd"):
            (self.wdir / d).mkdir(parents=True, exist_ok=True)
        from pilot import env_backends as EBK
        from pilot.library_guard import LibraryGuard
        self._bridge = self._bridge or EBK.fake_bridge(self.wdir / "env-logs")
        self._guard = self._guard or LibraryGuard(self.home / "skills", self.b.root)

    def _variant(self, state_id):
        m = self.states.setdefault(state_id, self.b.store.load(state_id)[0])
        want = next(iter({r["content_variant"] for r in m["skills"].values()}))
        mark = self.home / ".rq2-active-variant"
        cur = mark.read_text(encoding="utf-8") if mark.exists() else "original"
        if cur != want:                                   # swap whole skill trees (2 renames) instead of 50 rewrites
            os.replace(self.home / "skills", self.home / f"skills.{cur}")
            parked = self.home / f"skills.{want}"
            if parked.exists():
                os.replace(parked, self.home / "skills")
            else:
                (self.home / "skills").mkdir()
            mark.write_text(want, encoding="utf-8")
        return m

    def _restore(self, state_id):
        self._variant(state_id)
        rep = self.b.materialize(state_id, self.home)
        if state_id not in self._frozen:
            self._guard.freeze(state_id)
            self._frozen.add(state_id)
        if self._fail_now == "after-restore":
            raise InjectedInterruption("interrupted after the frozen state was restored")
        return rep["index_sha256"]

    # ------------------------------------------------------------------ commits
    def _paths(self, key):
        return self.dir / "units" / f"{key}.json", self.dir / "commits" / f"{key}.json"

    def committed(self) -> dict:
        out = {}
        for c in sorted((self.dir / "commits").glob("*.json")):
            meta = json.loads(c.read_bytes())
            res, _ = self._paths(c.stem)
            if not res.exists() or sha256_bytes(res.read_bytes()) != meta["result_sha256"]:
                raise EvalError(f"committed result {c.stem} is missing or corrupted")
            out[c.stem] = json.loads(res.read_bytes())
        return out

    def _commit(self, unit, record):
        res, mark = self._paths(unit["unit_key"])
        data = dumps(record)
        if mark.exists():
            raise DuplicateResult(f"{unit['unit_key']} already committed")
        sha = atomic_write(res, data)
        if self._fail_now == "between-result-and-commit":
            raise InjectedInterruption("interrupted between result and commit marker")
        try:
            fd = os.open(mark, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError as e:
            raise DuplicateResult(f"{unit['unit_key']} committed concurrently by another worker") from e
        with os.fdopen(fd, "wb") as f:
            f.write(dumps({"unit_id": unit["unit_id"], "result_sha256": sha, "worker": self.worker}))
            f.flush()
            os.fsync(f.fileno())

    # ------------------------------------------------------------------ run
    def run(self, *, recover=False, max_units=None, fail=None, faults=None) -> dict:
        errs = self.gates()
        if errs:
            raise EvalError(f"execution refused: {errs[:4]}")
        for d in ("units", "commits", "claims", "attempts", "workers"):
            (self.dir / d).mkdir(parents=True, exist_ok=True)
        if (self.dir / "STOPPED").exists():
            raise EvalError(f"plan is STOPPED: {(self.dir / 'STOPPED').read_text(encoding='utf-8')[:200]}")
        bp = self.dir / "BINDING.json"
        if bp.exists() and json.loads(bp.read_bytes()) != self.binding:
            stored = json.loads(bp.read_bytes())
            raise EvalError(f"binding mismatch (changed: {sorted(k for k in self.binding if stored.get(k) != self.binding[k])})")
        if not bp.exists():
            atomic_write(bp, dumps(self.binding))
            atomic_write(self.dir / "PLAN.json", dumps(self.plan))
        lock = self.dir / "workers" / f"{self.worker}.lock"
        if recover:                                       # operator asserts this worker id's previous process is gone
            lock.write_text(json.dumps({"pid": os.getpid(), "recovered": True}), encoding="utf-8")
        else:
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError as e:
                raise EvalError(f"worker {self.worker} is locked (running elsewhere or crashed: use recover)") from e
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps({"pid": os.getpid()}))
        log = AttemptLog(self.dir, self.plan["plan_id"])
        summary = {"executed": 0, "skipped_committed": 0, "skipped_claimed": 0, "aborted_on_resume": [], "stopped": False}
        try:
            done = self.committed()
            for aid in log.unfinished():
                if self._attempt_worker(log, aid) != self.worker:
                    continue                              # another worker's attempt: never closed by this worker
                if aid.split(":")[-2] in done:
                    log.finish(aid, "completed", {"note": "commit found on resume"})
                else:
                    log.finish(aid, "aborted", {"reason": "process interrupted before commit; nothing committed"})
                    summary["aborted_on_resume"].append(aid)
            self._prepare()
            for unit in self.plan["units"]:
                key = unit["unit_key"]
                if key in done:
                    summary["skipped_committed"] += 1
                    continue
                if max_units is not None and summary["executed"] >= max_units:
                    break
                claim = self.dir / "claims" / f"{key}.lock"
                try:
                    fd = os.open(claim, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                    os.write(fd, self.worker.encode("utf-8"))     # owner recorded in the same exclusive create
                    os.close(fd)
                except FileExistsError:
                    owner = claim.read_text(encoding="utf-8").strip() if claim.exists() else ""
                    if not (recover and owner == self.worker):   # only this worker's own crashed claim is taken over
                        summary["skipped_claimed"] += 1
                        continue
                rec = self._unit(unit, log, fail or {}, (faults or {}).get(key, {}))
                claim.unlink()
                summary["executed"] += 1
                if rec["final"]["outcome_class"] == "protocol_violation":
                    atomic_write(self.dir / "STOPPED", dumps({"reason": "protocol_violation", "unit_id": unit["unit_id"]}))
                    summary["stopped"] = True
                    break
        except InjectedInterruption:
            raise                                         # simulated crash: worker lock and claim stay
        except BaseException:
            lock.unlink(missing_ok=True)
            raise
        lock.unlink(missing_ok=True)
        summary["committed_total"] = len(self.committed())
        summary["units_total"] = len(self.plan["units"])
        return summary

    @staticmethod
    def _attempt_worker(log, aid):
        key, n = aid.split(":")[-2], aid.split(":a")[-1]
        try:
            return json.loads((log.dir / f"{key}.a{n}.started.json").read_bytes()).get("worker")
        except (OSError, ValueError):
            return None

    def _fail(self, fail, point, unit):
        hit = fail.get("point") == point and fail.get("unit_key") in (unit["unit_key"], None)
        if hit and point == "after-restore":
            self._fail_now = point
            return
        if hit:
            raise InjectedInterruption(f"{point} at {unit['unit_key']}")

    def _unit(self, unit, log, fail, faults) -> dict:
        attempts = []
        k = self.cfg.retry["infrastructure_max_retries"]
        while True:
            self._fail_now = None
            aid = log.start(unit["unit_key"], {"unit_id": unit["unit_id"], "worker": self.worker})
            self._fail(fail, "before-episode", unit)
            self._fail(fail, "after-restore", unit)
            if fail.get("point") in ("between-result-and-commit",) and fail.get("unit_key") in (unit["unit_key"], None):
                self._fail_now = "between-result-and-commit"
            n_att = len(attempts) + 1
            r = self._episode(unit, aid, faults.get(n_att, {}))
            self._fail(fail, "after-episode", unit)
            attempts.append(r["attempt"])
            if r["attempt"]["outcome_class"] == "infrastructure" and n_att <= k:
                log.finish(aid, "aborted", {"reason": "infrastructure failure; bounded retry", "termination": r["attempt"]["termination_reason"]})
                continue
            break
        rec = self._record(unit, attempts, r)
        self._commit(unit, rec)
        self._fail(fail, "after-commit", unit)
        log.finish(aid, "violation" if rec["final"]["outcome_class"] == "protocol_violation" else "completed",
                   {"result": rec["final"]})
        return rec

    def _episode(self, unit, aid, fault: dict) -> dict:
        from pilot import driver as DR
        from pilot import library_guard_plugin as LGP
        from pilot import mock_endpoint as MK
        from pilot.model_adapter import CallRecorder
        from pilot.outcomes import PilotCheckpoint
        b = self.cfg.budgets
        epi = f"{unit['unit_key']}-a{aid.rsplit(':a', 1)[1]}"
        spec = DR.PilotEpisodeSpec(episode_id=epi, condition=unit["state_id"], env_task_id=FIXTURE_TASK, split="fixture",
                                   seed=unit["seed"], action_limit=b["action_limit"], max_iterations=b["max_iterations"],
                                   virtual_time=self.n.EPOCH + timedelta(days=1), run_id=self.plan["plan_id"], phase="M7C",
                                   identities={"unit_id": unit["unit_id"], "attempt_id": aid, "state_id": unit["state_id"]})
        policy = SkillAwareMock(self.b.corpus.members(unit["family"]), faults=fault.get("model_faults"))
        bridge = self._bridge
        start_orig = bridge.start
        if fault.get("env_start_error"):
            def boom(*a, **k):
                raise RuntimeError("simulated environment start failure (test)")
            bridge.start = boom
        LGP.STATE["test_disable"] = bool(fault.get("disable_guard"))      # test-only: simulate a failed veto
        try:
            res = DR.run_pilot_episode(spec, bridge=bridge, conditions=_Restore(self), skill_usage=self.n.su,
                                       clock_cls=self.n.VirtualClock, out_dir=self.wdir / "episodes",
                                       ckpt=PilotCheckpoint(self.wdir / "pilot-checkpoint.json"), cwd=str(self.wdir / "cwd"),
                                       endpoint=self.ep, recorder=CallRecorder(), model_label=MK.LABEL,
                                       data_class="engineering-offline-mock (M7C synthetic validation; no evidential value)",
                                       main_factory=MK.factory(policy), skills_root=self.home / "skills",
                                       library_guard=self._guard)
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
              "infrastructure" if reason in INFRA else "success" if y == 1 else "scientific_failure")
        rt_p = self.wdir / "episodes" / f"{epi}.nonhashed-realtime.json"
        wall = json.loads(rt_p.read_bytes()).get("wall_seconds") if rt_p.exists() else None
        att = {"attempt_id": aid, "episode_id": epi, "termination_reason": reason, "outcome_class": oc, "y": y,
               "result_file": f"workers/{self.worker}/episodes/{epi}.result.json",
               "result_sha256": sha256_bytes((self.wdir / "episodes" / f"{epi}.result.json").read_bytes())}
        return {"attempt": att, "result": res, "wall": wall}

    def _record(self, unit, attempts, last) -> dict:
        res, final = last["result"], last["attempt"]
        st = self.states.get(unit["state_id"]) or self.b.store.load(unit["state_id"])[0]
        cat = self.plan["catalog"][unit["condition_label"]]
        fam_members = self.b.corpus.members(unit["family"])
        fam_live = [s for s in fam_members if s in set(st["available"])]
        oc = final["outcome_class"]
        missing = oc in ("infrastructure", "protocol_violation")
        return {"schema": "rq2-eval-unit-result-v1", "banner": BANNER if self.plan["designation"] != "experimental" else None,
                **{k: unit[k] for k in ("unit_id", "unit_key", "pair_id", "task_id", "family", "template", "floorplan", "seed",
                                        "condition_label", "order_in_pair", "state_id")},
                "plan_id": self.plan["plan_id"], "plan_kind": self.plan["kind"], "worker": self.worker,
                "condition": cat["condition"], "stream_id": cat["stream_id"], "replicate": cat["replicate"],
                "draw": cat["draw"], "matched_native_state_id": cat["matched_native_state_id"],
                "final": {"y": final["y"], "outcome_class": oc, "termination_reason": final["termination_reason"],
                          "missing": missing, "missing_reason": ("infrastructure_retries_exhausted" if oc == "infrastructure"
                                                                 else "protocol_violation" if oc == "protocol_violation" else None)},
                "attempts": attempts,
                "measurements": {"action_count": res["verified_outcome"]["action_count"], "action_limit": res["verified_outcome"]["action_limit"],
                                 "model_calls_main": res["model_call_stats"]["main_calls"], "max_iterations": self.cfg.budgets["max_iterations"],
                                 "skills_listed": res["skills_listed"], "skills_viewed": res["skills_viewed"],
                                 "tool_errors": res["tool_errors"], "reply_classes": res["model_call_stats"]["reply_classes"],
                                 "token_usage": {"source": "offline mock formula (NOT real model tokens)", **res["model_call_stats"]["tokens"]},
                                 "wall_seconds": {"value": last["wall"], "source": "laptop CPU wall clock of a mock episode (NOT GPU runtime)"}},
                "integrity": {"library_guard": res["library_guard"], "skill_library_writes": res["skill_library_writes"],
                              "skill_mutation_attempts": res["skill_mutation_attempts"],
                              "skill_mutations_effective": res["skill_mutations_effective"]},
                "library": {"available_count": len(st["available"]), "archived_count": st["archived_count"],
                            "task_family_members": len(fam_members), "task_family_available": len(fam_live),
                            "task_family_wiped": not fam_live, "content_variant": next(iter({r["content_variant"] for r in st["skills"].values()}))},
                "provenance": {"plan_sha256": self.plan["plan_sha256"], "config_sha256": self.cfg.config_sha256,
                               "model_identity_sha256": self.plan["model_identity_sha256"], "model": self.plan["model"],
                               "environment": self.plan["environment"], "state_hash": st["state_hash"],
                               "state_designation": st["designation"], "engine_identity_sha256": self.binding["engine_identity_sha256"],
                               "pilot_identity_sha256": self.binding["pilot_identity_sha256"]}}
