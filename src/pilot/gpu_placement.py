"""M5S positive GPU-placement verification for the university pilot (fail closed; pure functions, no I/O).

M5Q found that M5R only detected *conflicting* GPU usage: an empty or PID-namespaced `nvidia-smi` process list made the
check pass vacuously, and the server's CUDA_VISIBLE_DEVICES was recorded but never compared. This module requires
POSITIVE evidence that the RQ2 model is resident on the explicitly approved GPU UUID.

What can be verified when:
  * G0 / every live gate (before any load): the approved UUID is well formed, is not an RQ1 GPU, is named in the
    `rq1-safe-isolation` approval decision, and the RQ2 server process is BOUND to exactly that UUID
    (CUDA_VISIBLE_DEVICES == the UUID). Residency is NOT verifiable before a model load.
  * G2 (first controlled load) and any later reload: residency, from a snapshot taken before the load and one after.
  * G4/G6/G7 (model already loaded): a re-check against the G2 record (same server process, still resident).

Two attribution modes (declared in the isolation evidence as `placement_mode`, covered by the isolation approval):
  * "process" (default, preferred): `nvidia-smi --query-compute-apps` must show a process of the RQ2 server's process
    family on the approved UUID holding >= MIN_ATTRIBUTION x the model's VRAM size, no RQ2 process on any other GPU,
    and no foreign process on the approved GPU.
  * "binding-and-delta" (only where process identity is not visible, e.g. a PID namespace): the server must be bound to
    the UUID, the model must NOT be loaded before the load, the approved GPU must be idle before it, its memory must rise
    by >= MIN_ATTRIBUTION x VRAM size, every other GPU must stay within a tolerance, and no foreign process may be visible
    on the approved GPU. A memory change alone is never accepted without the binding and the idle baseline.
Anything missing, unparsable or ambiguous is a failure. Nothing here starts, stops, loads or unloads a model.
"""
from __future__ import annotations

import re

UUID_RE = re.compile(r"^GPU-[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
MODES = ("process", "binding-and-delta")
ISOLATION_AREA = "rq1-safe-isolation"
MIB = 1024 * 1024
THRESHOLDS = {"min_attribution_fraction": 0.9,     # attributed MiB >= 0.9 x /api/ps size_vram
              "other_gpu_tolerance_mib": 512,      # binding mode: max |delta| allowed on any other GPU during the load
              "idle_baseline_mib": 1024}           # binding mode: approved GPU must be at most this busy before the load


def _int(x):
    try:
        return int(str(x).strip())
    except (TypeError, ValueError):
        return None


def approved_uuid(evidence: dict):
    return ((evidence or {}).get("rq2_gpu") or {}).get("uuid")


def mode_of(evidence: dict) -> str:
    return (evidence or {}).get("placement_mode") or "process"


def config_errors(evidence: dict, register: dict, approvals_cfg: dict) -> list:
    """Static checks (no measurement): UUID form, mode, not an RQ1 GPU, and named in the isolation approval."""
    errs, uuid = [], approved_uuid(evidence)
    if not isinstance(uuid, str) or not UUID_RE.match(uuid.strip()):
        errs.append(f"rq2_gpu.uuid {uuid!r} is not a full GPU UUID (GPU-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx; "
                    "indices and MIG devices are refused)")
    mode = mode_of(evidence)
    if mode not in MODES:
        errs.append(f"placement_mode {mode!r} must be one of {MODES}")
    rq1 = {(g or {}).get("uuid") for g in ((evidence or {}).get("rq1_gpus") or []) if isinstance(g, dict)}
    if uuid in rq1:
        errs.append("the approved RQ2 GPU is listed as an RQ1 GPU")
    ref = (approvals_cfg or {}).get(ISOLATION_AREA)
    rec = next((a for a in (register or {}).get("approvals", []) if isinstance(a, dict) and a.get("id") == ref), None)
    if rec is None or rec.get("area") != ISOLATION_AREA:
        errs.append("no recorded rq1-safe-isolation approval to bind the GPU UUID to")
    else:
        text = str(rec.get("decision") or "")
        if not isinstance(uuid, str) or uuid not in text:
            errs.append("the rq1-safe-isolation approval decision does not name the approved GPU UUID verbatim")
        if mode == "binding-and-delta" and "binding-and-delta" not in text:
            errs.append("placement_mode binding-and-delta is not named in the rq1-safe-isolation approval decision")
    return errs


def binding_errors(evidence: dict, measured: dict) -> list:
    """The RQ2 server must be bound to exactly the approved UUID. Verifiable before any load (G0)."""
    uuid = approved_uuid(evidence)
    if not measured or not measured.get("supported"):
        return ["GPU binding not measurable (no /proc or nvidia-smi)"]
    p = measured.get("rq2_process") or {}
    if not p.get("pid"):
        return ["no RQ2 server process found on the RQ2 port"]
    env = p.get("environ")
    if not isinstance(env, dict):
        return ["RQ2 server environment unreadable: CUDA_VISIBLE_DEVICES cannot be verified"]
    cvd = str(env.get("CUDA_VISIBLE_DEVICES", "")).strip()
    errs = []
    if cvd != uuid:
        errs.append(f"RQ2 server CUDA_VISIBLE_DEVICES={cvd!r} is not exactly the approved UUID "
                    "(an index, a list, or unset is refused)")
    if uuid not in {g.get("uuid") for g in measured.get("gpus") or []}:
        errs.append("the approved GPU UUID is not present in nvidia-smi output")
    return errs


def ps_entry(ps: dict, model: str):
    for m in (ps or {}).get("models", []):
        if m.get("name") == model or m.get("model") == model:
            return m
    return None


def snapshot(measured: dict, ps: dict, model: str, utc: str = None) -> dict:
    e = ps_entry(ps, model)
    return {"utc": utc, "measured": measured or {}, "ps": ps or {}, "model_loaded": bool(e), "ps_entry": e}


def _gpu_mem(snap: dict) -> dict:
    return {g.get("uuid"): _int(g.get("memory_used_mib")) for g in (snap.get("measured") or {}).get("gpus") or []}


def _apps(snap: dict) -> list:
    return [a for a in (snap.get("measured") or {}).get("gpu_apps") or []]


def _family(snap: dict) -> set:
    m = snap.get("measured") or {}
    p = (m.get("rq2_process") or {}).get("pid")
    return set(m.get("rq2_process_family") or ([p] if p else []))


def _vram_mib(snap: dict):
    e = snap.get("ps_entry") or {}
    v = e.get("size_vram")
    return v / MIB if isinstance(v, int) and v > 0 else None


def _process_checks(evidence: dict, snap: dict, th: dict) -> tuple:
    uuid, fam, apps, vram = approved_uuid(evidence), _family(snap), _apps(snap), _vram_mib(snap)
    mine = [a for a in apps if a.get("pid") in fam]
    on_ok = [a for a in mine if a.get("gpu_uuid") == uuid]
    used = [_int(a.get("used_memory_mib")) for a in on_ok]
    attributed = sum(u for u in used if u is not None) if used and all(u is not None for u in used) else None
    foreign = [a for a in apps if a.get("gpu_uuid") == uuid and a.get("pid") not in fam]
    checks = {
        "rq2_process_visible_in_nvidia_smi": bool(mine),
        "rq2_processes_only_on_approved_gpu": bool(mine) and all(a.get("gpu_uuid") == uuid for a in mine),
        "rq2_memory_attributed_to_approved_gpu": attributed is not None and vram is not None
        and attributed >= th["min_attribution_fraction"] * vram,
        "no_foreign_process_on_approved_gpu": not foreign,
    }
    return checks, {"rq2_apps": mine, "attributed_mib": attributed, "model_vram_mib": vram,
                    "foreign_apps_on_approved_gpu": foreign}


def evaluate(*, evidence: dict, before: dict, after: dict, model: str, thresholds: dict = None) -> dict:
    """Full positive verification around a controlled load (G2, or a reload before G4/G6/G7)."""
    th = {**THRESHOLDS, **(thresholds or {})}
    uuid, mode = approved_uuid(evidence), mode_of(evidence)
    b_mem, a_mem = _gpu_mem(before or {}), _gpu_mem(after or {})
    deltas = {u: (a_mem.get(u) - b_mem[u]) if isinstance(a_mem.get(u), int) and isinstance(b_mem.get(u), int) else None
              for u in set(b_mem) | set(a_mem)}
    rq1 = {(g or {}).get("uuid") for g in ((evidence or {}).get("rq1_gpus") or []) if isinstance(g, dict)}
    e = (after or {}).get("ps_entry") or {}
    b_pid = ((before or {}).get("measured", {}).get("rq2_process") or {}).get("pid")
    a_pid = ((after or {}).get("measured", {}).get("rq2_process") or {}).get("pid")
    checks = {
        "mode_valid": mode in MODES,
        "approved_uuid_valid": isinstance(uuid, str) and bool(UUID_RE.match(uuid)),
        "approved_gpu_not_rq1": uuid not in rq1,
        "before_snapshot_taken": bool(before) and bool((before or {}).get("measured", {}).get("supported")),
        "server_bound_before": not binding_errors(evidence, (before or {}).get("measured")),
        "server_bound_after": not binding_errors(evidence, (after or {}).get("measured")),
        "same_server_process_before_and_after": bool(b_pid) and b_pid == a_pid,
        "model_loaded_after": bool((after or {}).get("model_loaded")),
        "model_fully_in_vram_after": isinstance(e.get("size"), int) and isinstance(e.get("size_vram"), int)
        and e["size_vram"] >= e["size"] > 0,
    }
    detail = {"mode": mode, "approved_uuid": uuid, "memory_before_mib": b_mem, "memory_after_mib": a_mem,
              "memory_delta_mib": deltas, "rq1_gpu_deltas_mib": {u: deltas.get(u) for u in rq1},
              "server_pid_before": b_pid, "server_pid_after": a_pid}
    if mode == "process":
        pc, pdet = _process_checks(evidence, after or {}, th)
        checks.update(pc)
        detail.update(pdet)
        detail["note"] = "process mode: residency attributed by process identity; RQ1-GPU deltas recorded as evidence"
    else:
        vram = _vram_mib(after or {})
        fam = _family(after or {})
        foreign = [a for a in _apps(after or {}) if a.get("gpu_uuid") == uuid and a.get("pid") not in fam]
        others = {u: d for u, d in deltas.items() if u != uuid}
        checks.update({
            "model_not_loaded_before": (before or {}).get("model_loaded") is False,
            "approved_gpu_idle_before": isinstance(b_mem.get(uuid), int) and b_mem[uuid] <= th["idle_baseline_mib"],
            "approved_gpu_delta_attributed": isinstance(deltas.get(uuid), int) and vram is not None
            and deltas[uuid] >= th["min_attribution_fraction"] * vram,
            "other_gpus_unchanged_within_tolerance": bool(others) is False or all(
                isinstance(d, int) and abs(d) <= th["other_gpu_tolerance_mib"] for d in others.values()),
            "no_foreign_visible_process_on_approved_gpu": not foreign,
        })
        detail.update({"model_vram_mib": vram, "foreign_apps_on_approved_gpu": foreign,
                       "note": "binding-and-delta: attribution = UUID binding + idle baseline + delta + quiet other GPUs"})
    return {"verdict": "PASS" if all(checks.values()) else "FAIL", "checks": checks, "detail": detail,
            "thresholds": th, "residency_verified_after_controlled_load": all(checks.values())}


def recheck(*, evidence: dict, g2_placement: dict, current: dict, model: str, thresholds: dict = None) -> list:
    """Model still loaded (no reload): confirm the G2-verified placement still holds. Returns errors."""
    th = {**THRESHOLDS, **(thresholds or {})}
    errs = []
    if (g2_placement or {}).get("verdict") != "PASS":
        return ["G2 positive GPU placement is not PASS"]
    errs += binding_errors(evidence, (current or {}).get("measured"))
    pid = ((current or {}).get("measured", {}).get("rq2_process") or {}).get("pid")
    if pid != (g2_placement.get("detail") or {}).get("server_pid_after"):
        errs.append("RQ2 server process differs from the one verified at G2 (restart): placement must be re-verified")
    if not (current or {}).get("model_loaded"):
        errs.append("model not loaded (re-verification needs a controlled reload)")
        return errs
    uuid = approved_uuid(evidence)
    if mode_of(evidence) == "process":
        pc, _ = _process_checks(evidence, current, th)
        errs += [f"placement re-check failed: {k}" for k, v in pc.items() if not v]
    else:
        vram, mem = _vram_mib(current), _gpu_mem(current).get(uuid)
        fam = _family(current)
        if not (isinstance(mem, int) and vram is not None and mem >= th["min_attribution_fraction"] * vram):
            errs.append("approved GPU memory no longer accounts for the loaded model")
        if any(a.get("gpu_uuid") == uuid and a.get("pid") not in fam for a in _apps(current)):
            errs.append("a foreign process is visible on the approved GPU")
    return errs


def merge_into_preflight(preflight: dict, placement: dict) -> dict:
    """G2: positive placement becomes a mandatory preflight check; the context/offload checks stay mandatory."""
    out = dict(preflight)
    out["checks"] = {**preflight.get("checks", {}), "gpu_placement_positively_verified": placement.get("verdict") == "PASS"}
    out["gpu_placement"] = placement
    out["verdict"] = "PASS" if all(out["checks"].values()) else "FAIL"
    return out
