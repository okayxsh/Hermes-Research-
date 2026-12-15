"""M7E experiment controller: the M7D Experiment (unchanged) + the gated held-out stage, live-stream runner selection
and analysis-ready exports.

  heldout    synthetic H fixtures: exactly as M7D (dependencies only). Real H (valid_unseen) tasks: the stage opens only
             with an authorisation issued by production.heldout.authorize() for the current plan hash (pilot, freeze,
             A9, task file, identities, lineage, predecessors - see that module). Nothing else can open it.
  workers    eval stages use BackendEvalRunnerE (stage binding, held-out authorisation); streams use LiveStreamRunnerE
             for agent-mode configs (model keys in the stream home, bound) and the M7B StreamRunner for native-tools.
  export     export_results(): analysis-ready rows (JSONL + CSV), the analysis report, Markdown tables, an SVG figure of
             the primary contrasts and an evidence-completeness record. Scientific (experimental) exports refuse any
             synthetic provenance (validate() in analysis.rq2_analysis); synthetic exports carry the banner everywhere.
  freeze     (release hardening) a CONFIRMATORY (experimental) experiment runs no stage without a verified protocol
             freeze (production.protocol_freeze): base_states, valuation, streams, native_states, random_k, heldout and
             the analysis export each recompute and verify it, refuse if a predecessor ran under another freeze, and
             stamp their stage directory. A stage whose outputs carry no valid stamp reports `unfrozen` and never counts
             as complete. Its configuration must declare "protocol_freeze": "required", a key the M7D ExperimentConfig
             rejects, so the M7D controller and CLI cannot load a confirmatory configuration at all. Synthetic-validation
             experiments are unchanged and need no freeze.
"""
from __future__ import annotations

import csv, io, json

from corpus.state_manifest import canonical_bytes, sha256_bytes
from evaluation.plan import SYNTH_RE
from evaluation.provenance import require_experimental_lineage
from experiment.controller import STAGES, Experiment, ExperimentConfig, ExperimentError
from production import heldout as HO
from production import protocol_freeze as PF
from streams.checkpoints import atomic_write, dumps

BANNER = "SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE"


class ExperimentConfigE(ExperimentConfig):
    """The M7D experiment configuration plus `protocol_freeze`. A confirmatory (experimental) configuration MUST declare
    "protocol_freeze": "required". The M7D ExperimentConfig rejects that key, which keeps confirmatory configurations
    out of the M7D controller and CLI."""
    KEYS = ExperimentConfig.KEYS | {"protocol_freeze"}

    def __init__(self, d: dict, register: dict):
        pf = d.get("protocol_freeze")
        if pf not in (None, "required"):
            raise ExperimentError('protocol_freeze must be "required" (or absent for synthetic-validation)')
        if d.get("designation") == "experimental" and pf != "required":
            raise ExperimentError('an experimental (confirmatory) configuration must declare "protocol_freeze": "required"')
        super().__init__(d, register)


class ExperimentE(Experiment):
    _authz = None
    _freeze = None

    def __init__(self, ws, root, cfg, *, deploy=None, **k):
        if cfg.designation == "experimental" and cfg.raw.get("protocol_freeze") != "required":
            raise ExperimentError('a confirmatory experiment needs an M7E configuration declaring "protocol_freeze": "required"')
        super().__init__(ws, root, cfg, **k)
        self.deploy = deploy

    def confirmatory(self) -> bool:
        return self.cfg.designation == "experimental"

    def analysis_config_sha256(self):
        rel = self.cfg.configs.get("analysis")
        if not rel:
            return None
        from analysis import rq2_analysis as RA
        return RA._sha({k: v for k, v in self._json(rel).items() if k != "_notes"})

    # ------------------------------------------------------------------ protocol freeze (confirmatory only)
    def freeze_errors(self, digest=None) -> tuple:
        return PF.freeze_errors(self, self.deploy, digest=digest)

    def _stamp(self, stage):
        p = self._sdir(stage) / PF.STAMP
        try:
            return json.loads(p.read_bytes()) if p.exists() else None
        except ValueError:
            return {"malformed": True}

    def ancestors(self, stage) -> list:
        out, todo = set(), list(self.deps(stage))
        while todo:
            d = todo.pop()
            if d not in out:
                out.add(d)
                todo += self.deps(d)
        return [s for s in STAGES if s in out]

    # A deterministic plan with no results (eval stages, status "planned", e.g. written by `heldout-check`) is not an
    # execution output: it may be stamped later. Anything with results or claims must carry a valid stamp.
    NO_OUTPUTS = ("pending", "planned")

    def stage_status(self, stage) -> dict:
        st = super().stage_status(stage)
        if not self.confirmatory() or st["status"] in self.NO_OUTPUTS + ("invalid",):
            return st
        e = PF.stamp_errors(self._stamp(stage), self.register, self.cfg.id)
        return {**st, "status": "unfrozen", "detail": f"{stage}: {e[0]}"} if e else st

    def _verify_freeze(self, stage):
        """Recompute and verify the freeze; every predecessor must carry the same attestation; stamp this stage."""
        self._freeze = PF.require(self, self.deploy)
        att = self._freeze.attestation
        other = [d for d in self.ancestors(stage) if self._stamp(d) != att]
        if other:
            raise PF.FreezeRefused(f"{stage} refused: predecessor stage(s) {other} did not run under the current protocol "
                                   f"freeze {att['freeze_sha256'][:12]}… (approval {att['approval_id']})")
        if stage == "analysis":
            return att
        cur = self._stamp(stage)
        if cur is None:
            raw = super().stage_status(stage)["status"]          # before the stamp rule
            if raw not in self.NO_OUTPUTS:
                raise PF.FreezeRefused(f"{stage} refused: it already has outputs ({raw}) produced without a protocol-freeze "
                                       "stamp; they can never be adopted as confirmatory evidence")
            self._sdir(stage).mkdir(parents=True, exist_ok=True)
            atomic_write(self._sdir(stage) / PF.STAMP, dumps(att))
        elif cur != att:
            raise PF.FreezeRefused(f"{stage} refused: this stage was started under a different protocol freeze or approval "
                                   f"({str(cur.get('freeze_sha256'))[:12]}…, approval {cur.get('approval_id')})")
        return att

    def _require(self, stage):
        super()._require(stage)
        if self.confirmatory():
            self._verify_freeze(stage)

    def _bind_backend(self, backend):
        if getattr(backend, "kind", None) != "production":
            return
        backend.freeze = self._freeze
        if self.confirmatory() and not backend.synthetic:
            errs = PF.backend_errors(self._freeze, backend.digest)
            if errs:
                raise PF.FreezeRefused(f"worker refused: {errs[0]}")

    def binding(self) -> dict:
        b = super().binding()
        p = self.ws / "manifests" / "M7E_PACKAGE.json"
        b["packages"]["manifests/M7E_PACKAGE.json"] = sha256_bytes(p.read_bytes()) if p.exists() else None
        return b

    # ------------------------------------------------------------------ held-out gating
    def real_heldout(self) -> bool:
        return (self.cfg.tasks.get("heldout") or {}).get("kind") == "file" and any(
            not SYNTH_RE.match(t["task_id"]) for t in self._tasks("heldout"))

    def gate_errors(self, stage) -> list:
        errs = [f"dependency {d} is not verified complete" for d in self.deps(stage)
                if self.stage_status(d)["status"] != "complete"]
        if stage == "heldout" and not errs and self.real_heldout():
            errs += HO.runner_gate_errors(self._authz, self.plan("heldout"))
        return errs

    def authorize_heldout(self, *, deploy: dict, digest: str, expected_ids_sha256=None):
        dep = [f"dependency {d} is not verified complete" for d in self.deps("heldout")
               if self.stage_status(d)["status"] != "complete"]
        if dep:
            raise HO.HeldoutRefused(f"held-out refused: {dep}")
        plan = self.plan("heldout")
        lin = require_experimental_lineage(plan=plan, cfg=self.hcfg, store=self.b.store, records=self.records(),
                                           register=self.register, main_factory=None)
        self._authz = HO.authorize(self, plan, deploy=deploy, digest=digest, lineage_errors=lin,
                                   expected_ids_sha256=expected_ids_sha256)
        return self._authz

    def missing_approvals(self) -> list:
        out = super().missing_approvals()
        if self.real_heldout():
            out.append("M6 pilot evidence + protocol-freeze + A9 are re-verified by `rq2ctl heldout-check` (see runbook)")
        return out

    # ------------------------------------------------------------------ workers
    def eval_runner(self, kind, worker_id, backend):
        from production.eval_runner_e import BackendEvalRunnerE
        self._require(kind)
        self._bind_backend(backend)
        plan = self.plan(kind)
        cfg = self.vcfg if kind == "valuation" else self.hcfg
        return BackendEvalRunnerE(self.ws, self._sdir(kind) / "run", plan, cfg, self.b, self.n, worker_id,
                                  records=self.records() if kind == "heldout" else None, backend=backend,
                                  register=self.register, freeze=self._freeze)

    def stream_runner_factory(self, backend):
        if self.stream_cfg.episode["mode"] == "native-tools":
            from streams.stream_runner import StreamRunner
            if backend is not None and backend.kind == "production" and not backend.synthetic:
                raise ExperimentError("native-tools (scripted) streams can never run on a production backend")
            if self.confirmatory():
                raise ExperimentError("a confirmatory stream must be a live agent stream (native-tools is scripted)")
            return StreamRunner
        from production.live_streams import LiveStreamRunnerE
        if self.confirmatory() and not PF.issued(self._freeze):
            raise PF.FreezeRefused("streams refused: no verified protocol freeze in this process (call stream_queue first)")
        self._bind_backend(backend)
        fz = self._freeze
        return lambda *x: LiveStreamRunnerE(*x, backend=backend, budgets=self.vcfg.budgets, freeze=fz)

    # ------------------------------------------------------------------ exports
    def export_results(self, analysis_cfg, *, archival=None) -> dict:
        from analysis import rq2_analysis as RA
        from analysis.rq2_analysis import load_committed
        from evaluation import export as EX
        att = None
        if self.confirmatory() or analysis_cfg.designation == "experimental":
            if not (self.confirmatory() and analysis_cfg.designation == "experimental"):
                raise ExperimentError("export refused: the analysis and experiment designations differ")
            att = self._verify_freeze("analysis")       # confirmatory analysis: freeze + every stage stamp
        st = self.status()
        pend = [s for s in STAGES if s != "analysis" and st["stages"][s]["status"] != "complete"]
        if pend:
            raise ExperimentError(f"export refused: stages not verified complete: {pend}")
        plans, rows = [], []
        for kind in ("valuation", "heldout"):
            plan = json.loads((self._sdir(kind) / "plan.json").read_bytes())
            com = {r["unit_key"]: r for r in load_committed(self._sdir(kind) / "run", plan)}
            if att is not None:
                rerr = PF.record_errors(com.values(), att)
                if rerr:
                    raise PF.FreezeRefused(f"export refused ({kind}): {rerr[0]}")
            plans.append(plan)
            rows += EX.rows(plan, com)["rows"]
        rep = RA.analyse(rows, plans, analysis_cfg, register=self.register)   # refuses synthetic data in scientific mode
        rep["inputs_sha256"] = self.analysis_inputs_sha256()
        rep["protocol_freeze"] = att
        synthetic = analysis_cfg.designation != "experimental"
        d = self._sdir("analysis")
        d.mkdir(parents=True, exist_ok=True)
        if att is not None:
            atomic_write(d / PF.STAMP, dumps(att))
        files = {}

        def put(name, data: bytes):
            atomic_write(d / name, data)
            files[name] = sha256_bytes(data)
        put("rows.jsonl", "".join(json.dumps(r, sort_keys=True, default=str) + "\n" for r in rows).encode("utf-8"))
        keys = ["plan_kind", "unit_id", "pair_id", "task_id", "family", "template", "floorplan", "seed",
                "condition_label", "replicate", "draw", "y", "outcome_class"]
        buf = io.StringIO(newline="")
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(keys + ["designation"])
        for r in rows:
            w.writerow([r.get(k) for k in keys] + ["synthetic" if synthetic else "experimental"])
        put("rows.csv", buf.getvalue().encode("utf-8"))
        put("tables.md", _tables(rep, synthetic).encode("utf-8"))
        put("figure-primary-contrasts.svg", _svg(rep, synthetic).encode("utf-8"))
        if archival is not None:
            put("archival-report.json", (json.dumps(archival, indent=1, default=str) + "\n").encode("utf-8"))
        put("report.json", (json.dumps(rep, indent=1, default=str) + "\n").encode("utf-8"))
        comp = {"schema": "rq2-evidence-completeness-v1", "banner": BANNER if synthetic else None,
                "stages": {s: {k: v for k, v in st["stages"][s].items() if k in ("status", "done", "total")} for s in STAGES},
                "rows": len(rows), "committed_units": {p["kind"]: len(p["units"]) for p in plans},
                "missing_rows": sum(1 for r in RA.with_uncommitted(rows, plans) if r.get("y") is None),
                "inputs_sha256": rep["inputs_sha256"], "files": files, "protocol_freeze": att,
                "binding_sha256": sha256_bytes(canonical_bytes(self.binding()))}
        put("COMPLETENESS.json", (json.dumps(comp, indent=1) + "\n").encode("utf-8"))
        return {"dir": str(d.relative_to(self.ws)).replace("\\", "/"), "files": files, "contrasts": sorted(rep["contrasts"]),
                "status_after": self.stage_status("analysis")["status"]}


def _fmt(x, nd=3):
    return "—" if x is None else f"{x:.{nd}f}" if isinstance(x, (int, float)) else str(x)


def _tables(rep: dict, synthetic: bool) -> str:
    out = [f"# RQ2 analysis tables ({rep['methodology_status']})", ""]
    if synthetic:
        out += [f"**{BANNER}**", ""]
    out += ["| Contrast | n tasks | rate A | rate B | Δ (A−B) | CI low | CI high | df |", "|---|---|---|---|---|---|---|---|"]
    for n, c in sorted(rep["contrasts"].items()):
        p = c.get("primary") or {}
        rates = c.get("completion_rates") or {}
        ra, rb = (rates.get(c.get("a")) or {}).get("estimate"), (rates.get(c.get("b")) or {}).get("estimate")
        out.append(f"| {n} | {c.get('tasks_complete', '—')} | {_fmt(ra)} | {_fmt(rb)} | "
                   f"{_fmt(p.get('estimate'))} | {_fmt((p.get('ci') or [None, None])[0])} | "
                   f"{_fmt((p.get('ci') or [None, None])[1])} | {p.get('df', '—')} |")
    out += ["", "Template-clustered intervals are CONDITIONAL on the realised NATIVE/RANDOM states; policy-level summaries are",
            "reported separately in report.json (per_replicate / policy_level).", ""]
    return "\n".join(out)


def _svg(rep: dict, synthetic: bool) -> str:
    items = [(n, (c.get("primary") or {})) for n, c in sorted(rep["contrasts"].items())]
    h = 60 + 28 * len(items)
    x = lambda v: 260 + (v + 1) * 180                       # noqa: E731  (-1..1 -> 260..620)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="660" height="{h}" font-family="sans-serif" font-size="12">',
             f'<text x="10" y="18">{"SYNTHETIC — NOT SCIENTIFIC EVIDENCE: " if synthetic else ""}paired risk differences '
             f'(primary estimator, 95% CI)</text>', f'<line x1="{x(0)}" y1="28" x2="{x(0)}" y2="{h - 10}" stroke="#888"/>']
    for i, (n, p) in enumerate(items):
        y = 46 + 28 * i
        parts.append(f'<text x="10" y="{y + 4}">{n}</text>')
        est, ci = p.get("estimate"), p.get("ci") or [None, None]
        if isinstance(est, (int, float)):
            if all(isinstance(v, (int, float)) for v in ci):
                parts.append(f'<line x1="{x(max(-1, ci[0])):.1f}" y1="{y}" x2="{x(min(1, ci[1])):.1f}" y2="{y}" stroke="#333"/>')
            parts.append(f'<circle cx="{x(est):.1f}" cy="{y}" r="4" fill="#1f5fa8"/>')
    parts.append("</svg>\n")
    return "\n".join(parts)
