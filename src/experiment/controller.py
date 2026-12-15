"""RQ2 M7D experiment controller: stage DAG, deterministic planning, evidence-verified completion, resume, binding.

Stages and dependencies (an arrow = "must be VERIFIED complete first"):
  base_states -> valuation
  base_states -> streams      (+ valuation unless concurrent execution is approved for the scientific plan)
  streams -> native_states -> random_k
  native_states, random_k -> heldout   (+ gates: protocol freeze and A9 for real held-out tasks; M7C refuses real H)
  valuation, heldout, random_k -> analysis
A stage is complete ONLY when its outputs re-verify from disk every time status is computed (committed results
against their commit markers, stream terminal records against their done markers and run summaries, states against
the M7A store and their source records). Nothing is ever marked complete by a flag, so a partially executed
experiment can never look complete. The experiment is bound (EXPERIMENT_BINDING.json) to its configuration hashes and
to the M7A/M7B/M7C/M7D package identities and the pilot identity; a changed binding refuses to resume.
"""
from __future__ import annotations

import hashlib, json
from pathlib import Path

from corpus import library_state as LS
from corpus.state_manifest import FAMILIES, canonical_bytes, sha256_bytes
from evaluation import plan as P
from evaluation.provenance import anchored, heldout_gate, load_register
from experiment.scheduler import WorkQueue
from streams.checkpoints import atomic_write, dumps
from streams.schedule import StreamConfig, build_task_pool, make_schedule

SCHEMA = "rq2-experiment-config-v1"
STAGES = ("base_states", "valuation", "streams", "native_states", "random_k", "heldout", "analysis")
PACKAGES = ["manifests/M7A_PACKAGE.json", "manifests/M7B_PACKAGE.json", "manifests/M7C_PACKAGE.json",
            "manifests/M7D_PACKAGE.json", "manifests/M7C_PILOT_PACKAGE.json"]


class ExperimentError(RuntimeError):
    pass


def _file_sha(p: Path):
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


class ExperimentConfig:
    KEYS = {"schema", "status", "designation", "experiment_id", "program", "configs", "tasks", "schedule", "approvals", "_notes"}

    def __init__(self, d: dict, register: dict):
        if d.get("schema") != SCHEMA:
            raise ExperimentError(f"experiment configuration schema must be {SCHEMA}")
        bad = sorted(set(d) - self.KEYS)
        if bad:
            raise ExperimentError(f"unknown experiment configuration keys: {bad}")
        self.raw, self.sha256 = d, sha256_bytes(canonical_bytes({k: v for k, v in d.items() if k != "_notes"}))
        self.id, self.status, self.designation = d["experiment_id"], d.get("status"), d.get("designation")
        if not str(self.id).replace("-", "").isalnum():
            raise ExperimentError("experiment_id must be alphanumeric (dashes allowed)")
        if self.designation not in ("synthetic-validation", "experimental") or self.status not in ("PROPOSED", "APPROVED"):
            raise ExperimentError("designation synthetic-validation|experimental and status PROPOSED|APPROVED required")
        if self.designation == "experimental" and not (self.status == "APPROVED" and anchored(register, "experiment-config", self.sha256)):
            raise ExperimentError("an experimental experiment needs status APPROVED and a recorded approval naming its hash")
        pr = d.get("program") or {}
        self.R, self.D = pr.get("replicates"), pr.get("random_draws")
        if not (isinstance(self.R, int) and 1 <= self.R <= 10 and isinstance(self.D, int) and 1 <= self.D <= 5):
            raise ExperimentError("program.replicates (1..10) and program.random_draws (1..5) are required")
        self.program = pr.get("name", "minimum")
        sch = d.get("schedule") or {}
        self.concurrent = bool(sch.get("valuation_concurrent_with_streams"))
        if self.concurrent and not anchored(register, "schedule-concurrency", self.sha256):
            raise ExperimentError("valuation concurrently with streams is allowed only if a recorded approval of the "
                                  "scientific plan permits it (area schedule-concurrency)")
        self.configs, self.tasks = d["configs"], d["tasks"]


class Experiment:
    def __init__(self, ws, root, cfg: ExperimentConfig, *, builder, native, corpus, register=None):
        self.ws, self.cfg, self.b, self.n, self.corpus = Path(ws).resolve(), cfg, builder, native, corpus
        self.register = register if register is not None else load_register(self.ws)
        self.dir = Path(root).resolve() / "experiments" / cfg.id
        self.dir.relative_to((self.ws / "runtime").resolve())
        self.scfg = LS.StateConfig.from_dict(self._json(cfg.configs["state"]), corpus)
        self.stream_cfg = StreamConfig({**self._json(cfg.configs["stream"]), "replicates": cfg.R})
        self.vcfg = P.EvalConfig(self._json(cfg.configs["valuation"]))
        self.hcfg = P.EvalConfig(self._json(cfg.configs["heldout"]))
        if {self.vcfg.designation, self.hcfg.designation, self.stream_cfg.designation} != {cfg.designation}:
            raise ExperimentError("every stage configuration must carry the experiment's designation")
        if self.vcfg.model_identity_sha256 != self.hcfg.model_identity_sha256 or self.vcfg.budgets != self.hcfg.budgets:
            raise ExperimentError("valuation and held-out must use the identical model configuration and budgets")

    def _json(self, rel):
        return json.loads((self.ws / rel).read_text(encoding="utf-8"))

    def _sdir(self, stage):
        return self.dir / "stages" / stage

    # ------------------------------------------------------------------ binding
    def binding(self) -> dict:
        from pilot import code_identity as CI
        return {"schema": "rq2-experiment-binding-v1", "experiment_id": self.cfg.id, "experiment_config_sha256": self.cfg.sha256,
                "configs": {k: _file_sha(self.ws / v) for k, v in sorted(self.cfg.configs.items()) if v},
                "packages": {p: _file_sha(self.ws / p) for p in PACKAGES},
                "pilot_identity_sha256": CI.current_identity(self.ws)["identity_sha256"],
                "designation": self.cfg.designation, "replicates": self.cfg.R, "random_draws": self.cfg.D}

    def bind(self):
        bp = self.dir / "EXPERIMENT_BINDING.json"
        cur = self.binding()
        if bp.exists():
            old = json.loads(bp.read_bytes())
            if old != cur:
                diff = sorted(k for k in cur if old.get(k) != cur[k])
                raise ExperimentError(f"experiment binding changed ({diff}): code or configuration differs from the bound run")
        else:
            self.dir.mkdir(parents=True, exist_ok=True)
            atomic_write(bp, dumps(cur))
        return cur

    # ------------------------------------------------------------------ planning
    def deps(self, stage):
        return {"base_states": [], "valuation": ["base_states"],
                "streams": ["base_states"] + ([] if self.cfg.concurrent else ["valuation"]),
                "native_states": ["streams"], "random_k": ["native_states"], "heldout": ["native_states", "random_k"],
                "analysis": ["valuation", "heldout", "random_k"]}[stage]

    def stream_items(self):
        return [f"stream:r{r}" for r in range(self.cfg.R)]

    def stream_ids(self):
        pool = build_task_pool(self.stream_cfg, self.ws)
        return {r: make_schedule(self.stream_cfg, r, pool)["stream_id"] for r in range(self.cfg.R)}

    def _tasks(self, kind):
        t = self.cfg.tasks[kind]
        if t["kind"] == "synthetic":
            return P.synthetic_tasks(kind, t["per_family"])[: t.get("limit")]
        return self._json(t["file"])["tasks"]

    def _states(self, stage):
        p = self._sdir(stage) / "states.json"
        return json.loads(p.read_bytes()) if p.exists() else None

    def records(self) -> dict:
        out, ids = {}, self.stream_ids()
        for r, sid in ids.items():
            p = self._sdir("streams") / "run" / "streams" / sid / "terminal-native-record.json"
            if p.exists():
                out[f"NATIVE:r{r}"] = json.loads(p.read_bytes())          # the file IS the m7b-stream record
        return out

    def catalog(self, kind) -> dict:
        base = self._states("base_states") or {}
        cat = {}
        labels = (["FULL", "EMPTY", "BLANKED"] + [f"FAMILY_REMOVED:{f}" for f in FAMILIES]) if kind == "valuation" else ["FULL", "EMPTY"]
        for l in labels:
            cat[l] = self.b.store.load(base[l])[0]
        if kind == "heldout":
            for l, sid in sorted({**(self._states("native_states") or {}), **(self._states("random_k") or {})}.items()):
                cat[l] = self.b.store.load(sid)[0]
        return cat

    def plan(self, kind) -> dict:
        p = self._sdir(kind) / "plan.json"
        cfg = self.vcfg if kind == "valuation" else self.hcfg
        recs = self.records() if kind == "heldout" else {}
        new = P.build_plan(cfg, self._tasks(kind), self.catalog(kind), recs)
        if p.exists():
            old = json.loads(p.read_bytes())
            if old["plan_sha256"] != new["plan_sha256"]:
                raise ExperimentError(f"{kind} plan changed since it was first written (deterministic planning violated)")
            return old
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(p, dumps(new))
        return new

    # ------------------------------------------------------------------ verification
    def stage_status(self, stage) -> dict:
        try:
            return getattr(self, f"_st_{stage}")()
        except (OSError, ValueError, KeyError, LS.StateError, P.PlanError) as e:
            return {"status": "invalid", "detail": f"{type(e).__name__}: {str(e)[:200]}"}

    def _verify_states(self, stage, want_labels):
        st = self._states(stage)
        if st is None:
            return {"status": "pending", "done": 0, "total": len(want_labels)}
        missing = [l for l in want_labels if l not in st]
        for l, sid in st.items():
            m, _ = self.b.store.load(sid)                      # re-validates hash and corpus
            if m["condition"] != P.LABEL_CONDITION.get(l.split(":")[0], l.split(":")[0]):
                return {"status": "invalid", "detail": f"{l} is a {m['condition']} state"}
        return {"status": "complete" if not missing else "partial", "done": len(want_labels) - len(missing), "total": len(want_labels)}

    def _st_base_states(self):
        return self._verify_states("base_states", ["FULL", "EMPTY", "BLANKED"] + [f"FAMILY_REMOVED:{f}" for f in FAMILIES])

    def _eval_status(self, kind):
        from analysis.rq2_analysis import load_committed
        p = self._sdir(kind) / "plan.json"
        if not p.exists():
            return {"status": "pending", "done": 0, "total": None}
        plan = json.loads(p.read_bytes())
        run = self._sdir(kind) / "run"
        com = load_committed(run, plan) if (run / "eval-runs" / plan["plan_id"]).exists() else []
        classes = {}
        for r in com:
            classes[r["final"]["outcome_class"]] = classes.get(r["final"]["outcome_class"], 0) + 1
        stopped = (run / "eval-runs" / plan["plan_id"] / "STOPPED").exists()
        n = len(plan["units"])
        return {"status": "stopped" if stopped else "complete" if len(com) == n else "partial" if com else "planned",
                "done": len(com), "total": n, "outcome_classes": classes, "plan_id": plan["plan_id"]}

    def _st_valuation(self):
        return self._eval_status("valuation")

    def _st_heldout(self):
        return self._eval_status("heldout")

    def _st_streams(self):
        q = WorkQueue(self._sdir("streams") / "queue", self.stream_items())
        ids = self.stream_ids()
        done, per = 0, {}
        for r, sid in ids.items():
            item = f"stream:r{r}"
            d = self._sdir("streams") / "run" / "streams" / sid
            term, summ = d / "terminal-native-record.json", d / "run-summary.json"
            ok = False
            if q.is_done(item) and term.exists() and summ.exists():
                mark = json.loads((q.root / "done" / f"{item.replace(':', '__')}.json").read_bytes())
                tsha = _file_sha(term)
                ok = mark["output_sha256"] == tsha == json.loads(summ.read_bytes()).get("terminal_record_sha256")
                if not ok:
                    return {"status": "invalid", "detail": f"{item}: terminal record does not match its done marker"}
            per[item] = "complete" if ok else ("claimed" if q.claim_of(item) else "stopped" if (d / "STOPPED").exists() else
                                               "in-progress" if d.exists() else "pending")
            done += ok
        return {"status": "complete" if done == len(ids) else "stopped" if "stopped" in per.values() else
                "partial" if done or any(v != "pending" for v in per.values()) else "pending",
                "done": done, "total": len(ids), "streams": per}

    def _st_native_states(self):
        st = self._states("native_states")
        if st is None:
            return {"status": "pending", "done": 0, "total": self.cfg.R}
        recs = self.records()
        for l, sid in st.items():
            m, _ = self.b.store.load(sid)
            if (m.get("native_source") or {}).get("record_sha256") != sha256_bytes(canonical_bytes(recs.get(l))):
                return {"status": "invalid", "detail": f"{l}: state not built from the verified stream record"}
        return self._verify_states("native_states", [f"NATIVE:r{r}" for r in range(self.cfg.R)])

    def _st_random_k(self):
        st = self._states("random_k")
        nat = self._states("native_states") or {}
        if st is None:
            return {"status": "pending", "done": 0, "total": self.cfg.R * self.cfg.D}
        for l, sid in st.items():
            m, _ = self.b.store.load(sid)
            if m.get("matched_native_state_id") != nat.get(f"NATIVE:{l.split(':')[1]}"):
                return {"status": "invalid", "detail": f"{l}: not matched to its NATIVE replicate"}
        return self._verify_states("random_k", [f"RANDOM:r{r}:d{d}" for r in range(self.cfg.R) for d in range(self.cfg.D)])

    def _st_analysis(self):
        p = self._sdir("analysis") / "report.json"
        if not p.exists():
            return {"status": "pending"}
        rep = json.loads(p.read_bytes())
        return {"status": "complete" if rep.get("inputs_sha256") == self.analysis_inputs_sha256() else "stale",
                "report": str(p.relative_to(self.ws)).replace("\\", "/")}

    def analysis_inputs_sha256(self):
        from analysis.rq2_analysis import load_committed
        parts = []
        for kind in ("valuation", "heldout"):
            plan = json.loads((self._sdir(kind) / "plan.json").read_bytes())
            parts.append(sorted(r["unit_id"] + ":" + sha256_bytes(canonical_bytes(r)) for r in load_committed(self._sdir(kind) / "run", plan)))
        return sha256_bytes(canonical_bytes(parts))

    # ------------------------------------------------------------------ gates and overview
    def gate_errors(self, stage) -> list:
        errs = [f"dependency {d} is not verified complete" for d in self.deps(stage)
                if self.stage_status(d)["status"] != "complete"]
        if stage == "heldout" and not errs:
            errs += heldout_gate(self.plan("heldout"), self.register, None)
        return errs

    def status(self) -> dict:
        st = {s: self.stage_status(s) for s in STAGES}
        blocked = {s: [f"dependency {d} is not verified complete" for d in self.deps(s) if st[d]["status"] != "complete"]
                   for s in STAGES if st[s]["status"] != "complete"}
        complete = all(v["status"] == "complete" for v in st.values())
        return {"experiment_id": self.cfg.id, "designation": self.cfg.designation, "stages": st,
                "blocked": {k: v for k, v in blocked.items() if v}, "complete": complete,
                "current_stage": next((s for s in STAGES if st[s]["status"] != "complete"), None),
                "missing_approvals": self.missing_approvals()}

    def missing_approvals(self) -> list:
        need = [("experiment-config", self.cfg.sha256), ("evaluation-config", self.vcfg.config_sha256),
                ("evaluation-config", self.hcfg.config_sha256), ("stream-config", self.stream_cfg.config_sha256),
                ("library-state-config", self.scfg.raw_sha256),
                ("protocol-freeze", None), ("a9-valid-unseen-access", None), ("gpu-allocation", None), ("analysis-config", None)]
        out = []
        for area, sha in need:
            if sha is None:
                if not any(a.get("area") == area for a in self.register.get("approvals", []) if isinstance(a, dict)):
                    out.append(area)
            elif not anchored(self.register, area, sha):
                out.append(f"{area} ({sha[:12]}…)")
        return out

    # ------------------------------------------------------------------ CPU stages (deterministic, local)
    def build_base_states(self):
        self._require("base_states")
        out = {"FULL": self.b.build(LS.plan_full(self.corpus, self.scfg))["state_id"],
               "EMPTY": self.b.build(LS.plan_empty(self.corpus, self.scfg))["state_id"],
               "BLANKED": self.b.build(LS.plan_blanked(self.corpus, self.scfg))["state_id"]}
        for f in FAMILIES:
            out[f"FAMILY_REMOVED:{f}"] = self.b.build(LS.plan_family_removed(self.corpus, self.scfg, f))["state_id"]
        self._write_states("base_states", out)

    def build_native_states(self):
        self._require("native_states")
        recs = self.records()
        self._write_states("native_states", {f"NATIVE:r{r}": self.b.build(LS.plan_native(self.corpus, self.scfg, recs[f"NATIVE:r{r}"]))["state_id"]
                                             for r in range(self.cfg.R)})

    def build_random_k(self):
        self._require("random_k")
        nat = self._states("native_states")
        out = {}
        for r in range(self.cfg.R):
            nm = self.b.store.load(nat[f"NATIVE:r{r}"])[0]
            for d in range(self.cfg.D):
                out[f"RANDOM:r{r}:d{d}"] = self.b.build(LS.plan_random_k(self.corpus, self.scfg, nm, d))["state_id"]
        self._write_states("random_k", out)

    def _require(self, stage):
        errs = self.gate_errors(stage)
        if errs:
            raise ExperimentError(f"{stage} refused: {errs[:4]}")
        if self.stage_status(stage)["status"] == "complete":
            raise ExperimentError(f"{stage} is already verified complete")

    def _write_states(self, stage, mapping):
        p = self._sdir(stage) / "states.json"
        if p.exists() and json.loads(p.read_bytes()) != mapping:
            raise ExperimentError(f"{stage}: rebuilt states differ from the recorded ones")
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(p, dumps(mapping))

    # ------------------------------------------------------------------ worker-executed stages
    def eval_runner(self, kind, worker_id, backend):
        from production.eval_runner import BackendEvalRunner
        self._require(kind)
        plan = self.plan(kind)
        cfg = self.vcfg if kind == "valuation" else self.hcfg
        return BackendEvalRunner(self.ws, self._sdir(kind) / "run", plan, cfg, self.b, self.n, worker_id,
                                 records=self.records() if kind == "heldout" else None, backend=backend,
                                 register=self.register)

    def stream_queue(self):
        self._require("streams")
        return WorkQueue(self._sdir("streams") / "queue", self.stream_items())

    def run_stream_item(self, queue, item, worker: dict, make_runner):
        """Execute ONE claimed stream replicate to its terminal record (sequential episodes) and mark it done."""
        r = int(item.split(":r")[1])
        full_id = self._states("base_states")["FULL"]
        fm, fu = self.b.store.load(full_id)
        runner = make_runner(self.ws, self._sdir("streams") / "run", self.corpus, self.stream_cfg, r, self.n, fm, fu)
        out = runner.run(recover_lock=bool(worker.get("recover")))
        term = runner.dir / "terminal-native-record.json"
        queue.done(item, worker, _file_sha(term))
        return out
