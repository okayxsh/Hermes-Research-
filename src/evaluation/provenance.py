"""RQ2 M7C provenance protection and held-out gates (pure + store reads; no Hermes).

require_experimental_lineage() closes the M7B finding that M7A's require_experimental() does not inspect upstream record
provenance. It CALLS the M7A guard (never weakens it) and adds:
  * re-validation of every state from the M7A store (tampered manifests fail: hash + corpus checks);
  * full ancestry: parent_state_id, matched_native_state_id, the NATIVE state's m7b-stream record and that record's root
    state, recursively;
  * structural synthetic markers that a designation edit cannot remove: synthetic-native-fixture records, synthetic
    stream pools, synthetic task ids, the offline mock model / fixture environment and any injected mock factory;
  * ANCHORING: every configuration hash (evaluation, library-state, stream) must appear verbatim in the decision text of
    a recorded approval (manifests/RQ2_APPROVALS.json, written only by humans) of the right area. Relabelling an artifact
    and re-finalising its hash therefore never yields an experimental artifact without a human approval naming it.
heldout_gate() refuses real held-out (valid_unseen) execution unless a protocol-freeze approval and the A9 authorisation
are recorded; M7C never loads real held-out tasks even when the gate passes.
"""
from __future__ import annotations

import json
from pathlib import Path

from corpus import library_state as LS
from corpus.state_manifest import canonical_bytes, sha256_bytes
from evaluation.plan import SYNTH_RE

AREAS = {"evaluation": "evaluation-config", "state": "library-state-config", "stream": "stream-config",
         "freeze": "protocol-freeze", "a9": "a9-valid-unseen-access"}


def load_register(ws: Path) -> dict:
    try:
        return json.loads((Path(ws) / "manifests" / "RQ2_APPROVALS.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"approvals": []}


def anchored(register: dict, area: str, sha: str) -> bool:
    return any(isinstance(a, dict) and a.get("area") == area and sha and sha in str(a.get("decision") or "")
               and all(str(a.get(k) or "").strip() and "<" not in str(a.get(k)) for k in ("approver", "date"))
               for a in (register or {}).get("approvals", []))


def heldout_gate(plan: dict, register: dict, frozen_protocol_sha256: str | None) -> list:
    errs = []
    real = any(not SYNTH_RE.match(t["task_id"]) for t in plan["tasks"])
    if plan["kind"] != "heldout" or not real:
        return errs
    if plan["designation"] != "experimental":
        errs.append("real held-out tasks require the experimental designation")
    if not frozen_protocol_sha256 or not anchored(register, AREAS["freeze"], frozen_protocol_sha256):
        errs.append("no recorded protocol-freeze approval naming the frozen protocol hash")
    if not any(isinstance(a, dict) and a.get("area") == AREAS["a9"] and plan["plan_sha256"] in str(a.get("decision") or "")
               for a in register.get("approvals", [])):
        errs.append("no recorded A9 authorisation naming this held-out plan")
    errs.append("M7C does not execute real held-out tasks (synthetic fixtures only)") if not errs else None
    return errs


def _state_lineage(store, state_id: str, register: dict, records: dict, seen: set, errs: list) -> None:
    if state_id in seen:
        return
    seen.add(state_id)
    try:
        m, _ = store.load(state_id)                         # hash + corpus validation (tampering fails here)
    except LS.StateError as e:
        errs.append(f"{state_id}: {e}")
        return
    try:
        LS.require_experimental(m)                          # the M7A guard, unchanged
    except LS.SyntheticStateRefused as e:
        errs.append(f"{state_id}: {e}")
    if not anchored(register, AREAS["state"], (m.get("config") or {}).get("config_sha256", "")):
        errs.append(f"{state_id}: library-state configuration hash not named in any recorded approval")
    for parent in (m.get("parent_state_id"), m.get("matched_native_state_id")):
        if parent:
            _state_lineage(store, parent, register, records, seen, errs)
    ns = m.get("native_source")
    if m["condition"] == "NATIVE":
        if not ns or ns.get("kind") != "m7b-stream":
            errs.append(f"{state_id}: NATIVE state not built from an m7b-stream record")
            return
        rec = next((r for r in records.values() if sha256_bytes(canonical_bytes(r)) == ns.get("record_sha256")), None)
        if rec is None:
            errs.append(f"{state_id}: its stream record is missing (provenance cannot be verified)")
            return
        p = rec.get("provenance") or {}
        if p.get("designation") != "experimental":
            errs.append(f"{state_id}: stream record designated {p.get('designation')!r}")
        if p.get("pool_kind") != "file":
            errs.append(f"{state_id}: stream ran on a {p.get('pool_kind')!r} task pool")
        if not anchored(register, AREAS["stream"], p.get("config_sha256", "")):
            errs.append(f"{state_id}: stream configuration hash not named in any recorded approval")
        if p.get("root_state_id"):
            _state_lineage(store, p["root_state_id"], register, records, seen, errs)
        else:
            errs.append(f"{state_id}: stream record has no root state")


def require_experimental_lineage(*, plan: dict, cfg, store, records: dict, register: dict, main_factory=None) -> list:
    """Empty list = every artifact, ancestor and adapter may be used for real scientific execution."""
    errs = []
    if cfg.designation != "experimental" or plan.get("designation") != "experimental":
        errs.append("evaluation configuration/plan is not designated experimental")
    if cfg.status != "APPROVED" or not anchored(register, AREAS["evaluation"], cfg.config_sha256):
        errs.append("evaluation configuration hash not named in any recorded approval")
    if cfg.model.get("kind") != "ollama" or main_factory is not None:
        errs.append("a mock/scripted model adapter (or injected model factory) is refused for experiments")
    if cfg.environment.get("kind") != "alfworld-0.4.2":
        errs.append("the fixture environment is refused for experiments")
    if any(SYNTH_RE.match(t["task_id"]) for t in plan["tasks"]):
        errs.append("synthetic task fixtures are refused for experiments")
    seen = set()
    for label, e in sorted(plan["catalog"].items()):
        _state_lineage(store, e["state_id"], register, records, seen, errs)
    return errs
