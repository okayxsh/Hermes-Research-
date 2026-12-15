"""M7E gated held-out (valid_unseen, H) adapter. Real execution stays LOCKED until every gate below passes.

The M7C heldout_gate() refuses real H tasks unconditionally ("M7C does not execute real held-out tasks"). M7E replaces
that refusal - for the held-out stage only, in new code; M7C files are unchanged - by an explicit authorisation:

  1  stage        plan kind heldout, experiment + plan designated experimental, the worker's backend stage is heldout
  2  predecessors base_states, valuation, streams, native_states, random_k all VERIFIED complete (controller, from disk)
  3  M6 pilot     a university-mode pilot run whose state is not stopped, whose G0..G8 verdicts are PASS (descriptive
                  gates PASS/PARTIAL), whose every gate report re-hashes to the recorded sha, and whose pilot config
                  (re-hashed) names the same approved model digest as this worker
  4  freeze       the protocol-freeze candidate manifest is RECOMPUTED now (protocol files, experiment + stage + analysis
                  configs, task files, packages, pilot identity, pilot state, model, Hermes, data identities); the
                  STANDING protocol-freeze approval of this experiment must name the experiment id and that hash as exact
                  tokens (production.protocol_freeze.freeze_approval: superseded, stale or contradictory approvals do not
                  count; any later change to a frozen input invalidates the freeze). The full confirmatory freeze
                  (rules file, configuration approvals, register integrity) is also enforced by the controller
  5  A9           a recorded a9-valid-unseen-access approval naming, as exact 64-hex tokens, the held-out PLAN hash, the
                  held-out TASK FILE hash and the expected held-out INDEX identity
  6  task file    the H task file reproduces the recorded M5A held-out id-list hash and equals the plan's tasks
  7  model/config the backend's approved digest equals the frozen digest; evaluation config anchored (lineage guard)
  8  lineage      require_experimental_lineage() (M7C, unchanged) is empty: no synthetic state, record, pool or adapter
  9  process      RQ1_VALID_UNSEEN_ACCESS must NOT already be set (nothing may have opened valid_unseen before this)
Only authorize() can issue a HeldoutAuthorization (registered in-process and bound to one plan hash); heldout_bridge()
refuses anything else. The bridge then sets RQ1's own purpose variable (scientific-evaluation), builds the RQ1 index,
requires its identity to equal the A9-named identity, allows ONLY the valid_unseen split and logs every access through
RQ1's log_unseen_access(). The M6 pilot never imports this module and needs neither the freeze nor A9 (no circularity:
the freeze manifest includes the finished pilot, never the reverse).
"""
from __future__ import annotations

import hashlib, json, os, re
from dataclasses import dataclass
from pathlib import Path

from corpus.state_manifest import canonical_bytes, sha256_bytes

UNSEEN_ENV = "RQ1_VALID_UNSEEN_ACCESS"
PURPOSE = "scientific-evaluation"
FREEZE_AREA, A9_AREA = "protocol-freeze", "a9-valid-unseen-access"
RQ1_RECORDED_UNSEEN_INDEX_IDENTITY = "1fed84c7154bb095232fc1bb7ff98872e8c35866c34a129a59782d9a980f517e"  # M5A inputs (RQ1)
PREDECESSORS = ("base_states", "valuation", "streams", "native_states", "random_k")
PILOT_GATES = ["G0", "G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8"]
PILOT_MANDATORY = {"G0", "G1", "G2", "G3", "G4", "G7", "G8"}
_ISSUED: dict = {}


class HeldoutRefused(RuntimeError):
    pass


def _sha_file(p: Path):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest() if Path(p).exists() else None


def _real_approval(a: dict) -> bool:
    return isinstance(a, dict) and all(str(a.get(k) or "").strip() and "<" not in str(a.get(k)) and
                                       "TODO" not in str(a.get(k)).upper() for k in ("id", "approver", "date", "decision"))


def _names(text: str, needle: str) -> bool:
    """A 64-hex needle must appear as an exact token (a hash embedded in a longer hex string is not named)."""
    if needle and re.fullmatch(r"[0-9a-fA-F]{64}", needle):
        from production import protocol_freeze as PF
        return PF.names_hash(text, needle)
    return bool(needle) and needle in str(text)


def approvals_naming(register: dict, area: str, *needles: str) -> list:
    return [a for a in (register or {}).get("approvals", []) if _real_approval(a) and a.get("area") == area
            and all(_names(str(a["decision"]), n) for n in needles)]


# ------------------------------------------------------------------ task file
def recorded_heldout_ids_sha256(ws: Path) -> str:
    return json.loads((Path(ws) / "results/m5a/task-pool-analysis.json").read_text(encoding="utf-8"))["pools"]["held_out"]["task_ids_sha256"]


def task_file_errors(ws: Path, rel: str, plan: dict, expected_ids_sha256: str | None = None) -> list:
    from evaluation.plan import PlanError, verify_task
    p = Path(ws) / rel
    try:
        tasks = json.loads(p.read_text(encoding="utf-8"))["tasks"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        return [f"held-out task file unreadable: {type(e).__name__}"]
    errs = []
    ids = sorted(t["task_id"] for t in tasks)
    want = expected_ids_sha256 or recorded_heldout_ids_sha256(ws)
    if hashlib.sha256("\n".join(ids).encode()).hexdigest() != want:
        errs.append("held-out task file does not reproduce the recorded held-out id-list hash")
    for t in tasks:
        try:
            verify_task(t, "heldout")
        except PlanError as e:
            errs.append(str(e)[:120])
            break
    if sorted({t["task_id"] for t in plan["tasks"]}) != ids:
        errs.append("the held-out plan's tasks differ from the held-out task file")
    return errs


# ------------------------------------------------------------------ M6 pilot
def pilot_errors(ws: Path, pilot: dict, digest: str) -> list:
    """pilot = {"run_dir": results/pilot/<run_id>, "config": <pilot config path>} (workspace-relative)."""
    ws = Path(ws)
    if not pilot or not pilot.get("run_dir") or not pilot.get("config"):
        return ["no M6 pilot run named (deploy.pilot.run_dir / deploy.pilot.config)"]
    sp = ws / pilot["run_dir"] / "pilot-state.json"
    try:
        st = json.loads(sp.read_text(encoding="utf-8"))
        raw = (ws / pilot["config"]).read_bytes()
        cfg = json.loads(raw)
    except (OSError, ValueError) as e:
        return [f"M6 pilot state/config unreadable: {type(e).__name__}"]
    errs = []
    if st.get("mode") != "university-pilot":
        errs.append(f"M6 pilot mode is {st.get('mode')!r}, not university-pilot (offline validation is not a pilot)")
    if st.get("stopped"):
        errs.append(f"M6 pilot run is STOPPED after {st['stopped']}")
    if hashlib.sha256(raw).hexdigest() != st.get("config_sha256"):
        errs.append("M6 pilot config differs from the config the pilot ran with")
    if (cfg.get("endpoint") or {}).get("approved_digest") != digest:
        errs.append("the M6 pilot ran a different model digest than this worker's approved digest")
    for g in PILOT_GATES:
        rec = (st.get("gates") or {}).get(g) or {}
        ok = rec.get("verdict") == "PASS" or (g not in PILOT_MANDATORY and rec.get("verdict") == "PARTIAL")
        if not ok:
            errs.append(f"M6 pilot gate {g} is {rec.get('verdict')!r}")
            continue
        if _sha_file(ws / str(rec.get("report", ""))) != rec.get("report_sha256"):
            errs.append(f"M6 pilot gate {g} report is missing or changed since it was recorded")
    return errs


# ------------------------------------------------------------------ protocol freeze
def protocol_files(ws: Path) -> dict:
    root = Path(ws) / "protocol"
    return {p.relative_to(ws).as_posix(): _sha_file(p) for p in sorted(root.rglob("*")) if p.is_file()}


def freeze_manifest(ex, deploy: dict) -> dict:
    """The protocol-freeze CANDIDATE: computing it freezes nothing; only a recorded human approval naming its hash does."""
    ws = Path(ex.ws)
    b = ex.binding()
    m = deploy.get("model") or {}
    pilot = deploy.get("pilot") or {}
    tasks = {k: (_sha_file(ws / v["file"]) if v.get("kind") == "file" else f"synthetic:{v.get('per_family')}")
             for k, v in sorted(ex.cfg.tasks.items())}
    pool = ex.stream_cfg.pool
    man = {"schema": "rq2-protocol-freeze-candidate-v1", "experiment_id": ex.cfg.id,
           "experiment_config_sha256": ex.cfg.sha256, "stage_configs": b["configs"], "packages": b["packages"],
           "m7e_package": _sha_file(ws / "manifests/M7E_PACKAGE.json"), "pilot_identity_sha256": b["pilot_identity_sha256"],
           "protocol_files": protocol_files(ws), "tasks": tasks,
           "stream_pool": _sha_file(ws / pool["path"]) if pool.get("kind") == "file" else "synthetic",
           "pilot": {"run_dir": pilot.get("run_dir"), "config_sha256": _sha_file(ws / pilot["config"]) if pilot.get("config") else None,
                     "state_sha256": _sha_file(ws / pilot["run_dir"] / "pilot-state.json") if pilot.get("run_dir") else None},
           "model": {"name": m.get("name"), "approved_digest": m.get("approved_digest"), "num_ctx": m.get("num_ctx")},
           "hermes_commit": "bf0203a794a07aac3ff764972ab9087baa4e4f4e",
           "alfworld": {k: (deploy.get("alfworld") or {}).get(k) for k in ("expected_data_identity", "expected_heldout_index_identity")},
           "replicates": ex.cfg.R, "random_draws": ex.cfg.D}
    return {**man, "freeze_sha256": sha256_bytes(canonical_bytes(man))}


# ------------------------------------------------------------------ authorisation
@dataclass(frozen=True)
class HeldoutAuthorization:
    plan_sha256: str
    freeze_sha256: str
    a9_approval_id: str
    freeze_approval_id: str
    heldout_index_identity: str
    task_file_sha256: str
    ws: str


def authorization_errors(ex, plan: dict, *, deploy: dict, digest: str, lineage_errors: list, stage: str = "heldout",
                         expected_ids_sha256: str | None = None) -> tuple:
    """(errors, context). Pure checks over files + the register; nothing is opened in valid_unseen."""
    errs, ctx = [], {}
    if os.environ.get(UNSEEN_ENV):
        errs.append(f"{UNSEEN_ENV} is already set in this process: valid_unseen may have been opened outside the gate")
    if stage != "heldout" or plan.get("kind") != "heldout":
        errs.append("the held-out adapter serves only the held-out stage")
    if ex.cfg.designation != "experimental" or plan.get("designation") != "experimental":
        errs.append("held-out execution requires the experimental designation (experiment and plan)")
    for s in PREDECESSORS:
        st = ex.stage_status(s)["status"]
        if st != "complete":
            errs.append(f"predecessor stage {s} is {st}, not verified complete")
    errs += pilot_errors(ex.ws, deploy.get("pilot") or {}, digest)
    from production import protocol_freeze as PF
    fm = freeze_manifest(ex, deploy)
    ctx["freeze_sha256"] = fm["freeze_sha256"]
    ferr, fz = PF.freeze_approval(ex.register, ex.cfg.id, fm["freeze_sha256"])
    errs += ferr
    if fm["model"]["approved_digest"] != digest:
        errs.append("the worker's approved digest differs from the frozen model digest")
    hcfg = ex.cfg.tasks.get("heldout") or {}
    if hcfg.get("kind") != "file":
        errs.append("real held-out execution needs a held-out task FILE (synthetic task sets never reach valid_unseen)")
        tf_sha = None
    else:
        tf_sha = _sha_file(Path(ex.ws) / hcfg["file"])
        errs += task_file_errors(ex.ws, hcfg["file"], plan, expected_ids_sha256)
    ident = (deploy.get("alfworld") or {}).get("expected_heldout_index_identity")
    if not (isinstance(ident, str) and len(ident) == 64):
        errs.append("deploy.alfworld.expected_heldout_index_identity (64-hex) is required")
    a9 = approvals_naming(ex.register, A9_AREA, plan.get("plan_sha256", ""), tf_sha or "", ident or "")
    if not a9:
        errs.append("no recorded A9 authorisation naming the held-out plan hash, the held-out task-file hash AND the "
                    "expected held-out index identity")
    errs += [f"lineage: {e}" for e in lineage_errors]
    ctx.update({"a9": a9[0]["id"] if a9 else None, "freeze": fz["id"] if fz else None, "identity": ident,
                "task_file_sha256": tf_sha})
    return errs, ctx


def authorize(ex, plan: dict, **kw) -> HeldoutAuthorization:
    errs, ctx = authorization_errors(ex, plan, **kw)
    if errs:
        raise HeldoutRefused(f"held-out execution refused ({len(errs)}): {errs[:6]}")
    a = HeldoutAuthorization(plan["plan_sha256"], ctx["freeze_sha256"], ctx["a9"], ctx["freeze"], ctx["identity"],
                             ctx["task_file_sha256"], str(ex.ws))
    _ISSUED[id(a)] = a
    return a


def issued(a) -> bool:
    return isinstance(a, HeldoutAuthorization) and _ISSUED.get(id(a)) is a


def runner_gate_errors(authz, plan: dict) -> list:
    if not issued(authz):
        return ["no held-out authorisation issued by production.heldout.authorize() in this process"]
    if authz.plan_sha256 != plan["plan_sha256"]:
        return ["the held-out authorisation was issued for a different plan"]
    return []


# ------------------------------------------------------------------ bridge
def heldout_bridge(authz, backend, log_root, probe_only=False, *, index_builder=None, capability_probe=None,
                   adapter_cls=None):
    """valid_unseen bridge; only for an issued authorisation. Hooks exist for synthetic fixture tests only."""
    if not issued(authz):
        raise HeldoutRefused("held-out bridge requested without an authorisation issued by authorize()")
    import functools
    from pilot import env_backends as EBK
    prev = os.environ.get(UNSEEN_ENV)
    if prev not in (None, PURPOSE):
        raise HeldoutRefused(f"{UNSEEN_ENV}={prev!r} is not the scientific-evaluation purpose")
    os.environ[UNSEEN_ENV] = PURPOSE                     # RQ1's own, logged purpose gate (unseen_access.py)
    from rq1.bridge.adapters.unseen_access import allowed_real_splits, log_unseen_access
    if "valid_unseen" not in allowed_real_splits():
        raise HeldoutRefused("RQ1 does not recognise the valid_unseen purpose")
    a = backend.d["alfworld"]
    data_dir = Path(a["data_dir"])
    if index_builder is None:
        from rq1.bridge.adapters.task_index import build_task_index as index_builder
    index = index_builder(data_dir)
    if index.identity != authz.heldout_index_identity:
        raise HeldoutRefused(f"held-out index identity {index.identity} != the A9-approved {authz.heldout_index_identity}")
    if capability_probe is None:
        from rq1.bridge.adapters.capabilities import probe_alfworld_capabilities as capability_probe
    report = capability_probe(data_dir, task_index=index)
    if not report.real_adapter_ready:
        raise HeldoutRefused(f"real ALFWorld adapter not ready: {report.details}")
    log_dir = Path(log_root) if log_root is not None else Path(backend.ws) / "runtime" / "heldout-preflight"
    log_unseen_access(log_dir / "unseen-access.jsonl", operation="heldout-bridge-open" if not probe_only else "heldout-probe",
                      detail=f"plan {authz.plan_sha256[:16]} freeze {authz.freeze_sha256[:16]} a9 {authz.a9_approval_id}")
    if probe_only:
        return None
    if adapter_cls is None:
        from rq1.bridge.adapters.alfworld_v042 import RealALFWorldAdapter as adapter_cls
    factory = functools.partial(adapter_cls, data_dir, None, index)
    return EBK.PilotBridge(Path(log_root), factory, f"RealALFWorldAdapter held-out (index {index.identity}; plan "
                                                    f"{authz.plan_sha256[:12]}; worker {backend.w['worker_id']})",
                           {"valid_unseen"})
