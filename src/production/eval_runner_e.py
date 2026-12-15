"""M7E evaluation runner: the M7D BackendEvalRunner with the stage binding and the gated held-out authorisation.

Differences (everything else - plans, claims, exactly-once commits, resume, retries, guards - is inherited unchanged):
  * the backend must be a StageBackend (or the offline MockBackend) whose stage equals the plan kind;
  * real held-out (valid_unseen) plans: instead of the M7C blanket refusal, an authorisation issued by
    production.heldout.authorize() for THIS plan hash is required, plus the full M7C experimental lineage guard and the
    worker preflight. Synthetic held-out fixtures behave exactly as in M7C/M7D (no valid_unseen);
  * in production the main model factory must be None (Hermes's own client; no scripted policy reaches the model);
  * (release hardening) an experimental (confirmatory) plan needs a FreezeVerification issued by
    production.protocol_freeze.require() for this evaluation configuration. Without it gates() refuses before anything
    else runs (no preflight, no endpoint contact). The attestation enters the run binding (a run started under another
    freeze cannot be resumed) and every committed record (provenance.protocol_freeze), so the export can prove every row
    was produced under the current freeze.
"""
from __future__ import annotations

from evaluation.plan import SYNTH_RE
from evaluation.provenance import heldout_gate, load_register, require_experimental_lineage
from production import heldout as HO
from production import protocol_freeze as PF
from production.backends import BackendRefused
from production.eval_runner import BackendEvalRunner

KIND_STAGE = {"valuation": "valuation", "heldout": "heldout"}


class BackendEvalRunnerE(BackendEvalRunner):
    def __init__(self, *a, freeze=None, **k):
        super().__init__(*a, **k)
        self.freeze = freeze
        if self.plan["designation"] == "experimental":
            self.binding["protocol_freeze"] = freeze.attestation if PF.issued(freeze) else None

    def gates(self) -> list:
        if self.plan["designation"] == "experimental":
            ferr = PF.runner_errors(self.freeze, eval_config_sha256=self.plan["config_sha256"])
            if ferr:
                return ferr
        stage = getattr(self.backend, "stage", None)
        if self.backend.kind == "production" and stage != KIND_STAGE[self.plan["kind"]]:
            return [f"backend stage {stage!r} does not match the {self.plan['kind']} plan"]
        real_h = self.plan["kind"] == "heldout" and any(not SYNTH_RE.match(t["task_id"]) for t in self.plan["tasks"])
        if not real_h:
            return super().gates()
        reg = self.register if self.register is not None else load_register(self.ws)
        errs = []
        if self.backend.kind != "production" or self.backend.synthetic:
            errs.append("real held-out tasks need a non-injected production backend")
        errs += HO.runner_gate_errors(getattr(self.backend, "authz", None), self.plan)
        errs += require_experimental_lineage(plan=self.plan, cfg=self.cfg, store=self.b.store, records=self.records,
                                             register=reg, main_factory=None)
        if not errs:
            errs += self.backend.preflight_errors()
        # the M7C gate stays the documentation of WHY M7C alone refuses; its blanket message is the only one dropped
        authz = getattr(self.backend, "authz", None)
        errs += [e for e in heldout_gate(self.plan, reg, getattr(authz, "freeze_sha256", None))
                 if "M7C does not execute" not in e]
        return errs

    def _episode(self, unit, aid, fault: dict) -> dict:
        if self.backend.kind == "production" and not self.backend.synthetic and self.backend.main_factory(object()) is not None:
            raise BackendRefused("a production backend returned a model factory: only Hermes's own client may run")
        return super()._episode(unit, aid, fault)

    def _record(self, unit, attempts, last) -> dict:
        rec = super()._record(unit, attempts, last)
        if self.plan["designation"] == "experimental":
            rec["provenance"]["protocol_freeze"] = self.freeze.attestation if PF.issued(self.freeze) else None
        return rec
