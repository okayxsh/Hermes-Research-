"""RQ2 worker configuration (rq2-workers-config-v1): 1..4 independent GPU workers, fail closed.

Each worker: worker_id, gpu_uuid (full UUID), endpoint (its OWN dedicated Ollama /v1 server), models_dir (its own model
store), runtime_root (its own Hermes homes and logs, under runtime/), isolation_evidence (filled pilot evidence file).
Refused: more than 4 or no workers; duplicate ids, GPUs, endpoints (same server by canonical host + port), model stores
or runtime roots (also nested ones); any RQ1 GPU, RQ1 endpoint or RQ1 model store (all must be listed explicitly); a GPU
that is not present (when a measured GPU list is supplied); and any worker not named verbatim (id, GPU UUID and endpoint)
in a recorded `gpu-allocation` approval. Nothing here assumes that four GPUs are available.
"""
from __future__ import annotations

import hashlib, json, os, re
from pathlib import Path

SCHEMA = "rq2-workers-config-v1"
ALLOCATION_AREA = "gpu-allocation"
UUID_RE = re.compile(r"^GPU-[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")


def _norm(p):
    return os.path.normcase(os.path.normpath(str(p)))


def _nested(a, b):
    a, b = _norm(a), _norm(b)
    return a == b or a.startswith(b.rstrip("\\/") + os.sep) or b.startswith(a.rstrip("\\/") + os.sep)


def config_sha256(cfg: dict) -> str:
    return hashlib.sha256(json.dumps({k: v for k, v in cfg.items() if k != "_notes"}, sort_keys=True).encode()).hexdigest()


def validate(cfg: dict, register: dict, *, resolver=None, local_addrs=None, available_gpus=None) -> list:
    from pilot import isolation as ISO
    errs = []
    if not isinstance(cfg, dict) or cfg.get("schema") != SCHEMA:
        return [f"workers configuration schema must be {SCHEMA}"]
    ws = cfg.get("workers")
    if not isinstance(ws, list) or not 1 <= len(ws) <= 4:
        return ["1 to 4 workers must be configured"]
    rq1 = cfg.get("rq1") or {}
    for k in ("gpu_uuids", "endpoints", "models_dirs"):
        if not isinstance(rq1.get(k), list) or not rq1[k] or any(ISO.is_placeholder(x) for x in rq1[k]):
            errs.append(f"rq1.{k} must list RQ1's {k.replace('_', ' ')} explicitly (confirmed with the researcher)")
    kw = {k: v for k, v in (("resolver", resolver), ("local_addrs", local_addrs)) if v is not None}
    seen = {"id": set(), "uuid": set()}
    for i, w in enumerate(ws):
        tag = f"worker[{i}] {w.get('worker_id')!r}"
        for k in ("worker_id", "gpu_uuid", "endpoint", "models_dir", "runtime_root", "isolation_evidence"):
            if ISO.is_placeholder(w.get(k)):
                errs.append(f"{tag}: {k} missing")
        if errs and any(e.startswith(tag) for e in errs):
            continue
        if not ID_RE.match(w["worker_id"]):
            errs.append(f"{tag}: worker_id must be lowercase alphanumeric/dash")
        if not UUID_RE.match(w["gpu_uuid"]):
            errs.append(f"{tag}: gpu_uuid must be a full GPU UUID (indices and MIG devices are refused)")
        if w["gpu_uuid"] in set(rq1.get("gpu_uuids") or []):
            errs.append(f"{tag}: GPU {w['gpu_uuid']} is an RQ1 GPU")
        if available_gpus is not None and w["gpu_uuid"] not in set(available_gpus):
            errs.append(f"{tag}: GPU {w['gpu_uuid']} is not present/available on this machine now")
        for key, val in (("id", w["worker_id"]), ("uuid", w["gpu_uuid"])):
            if val in seen[key]:
                errs.append(f"{tag}: duplicate {key} {val}")
            seen[key].add(val)
        if not str(w["runtime_root"]).replace("\\", "/").startswith("runtime/"):
            errs.append(f"{tag}: runtime_root must be inside runtime/")
        others = [x["endpoint"] for j, x in enumerate(ws) if j != i and not ISO.is_placeholder(x.get("endpoint"))]
        pcfg = {"endpoint": {"base_url": w["endpoint"]},
                "isolation": {"approved_rq2_endpoint": w["endpoint"],
                              "prohibited_endpoints": list(rq1.get("endpoints") or []) + others}}
        errs += [f"{tag}: {e}" for e in ISO.endpoint_safety_errors(pcfg, **kw)]
        for md in rq1.get("models_dirs") or []:
            if _nested(w["models_dir"], md):
                errs.append(f"{tag}: model store overlaps an RQ1 model store")
        for j, x in enumerate(ws):
            if j > i and not ISO.is_placeholder(x.get("models_dir")) and _nested(w["models_dir"], x["models_dir"]):
                errs.append(f"{tag}: model store overlaps worker {x.get('worker_id')!r}")
            if j > i and not ISO.is_placeholder(x.get("runtime_root")) and _nested(w["runtime_root"], x["runtime_root"]):
                errs.append(f"{tag}: runtime root overlaps worker {x.get('worker_id')!r}")
        recs = [a for a in (register or {}).get("approvals", []) if isinstance(a, dict) and a.get("area") == ALLOCATION_AREA
                and all(str(a.get(k) or "").strip() and "<" not in str(a.get(k)) for k in ("approver", "date"))]
        if not any(all(v in str(a.get("decision") or "") for v in (w["worker_id"], w["gpu_uuid"], w["endpoint"])) for a in recs):
            errs.append(f"{tag}: no recorded {ALLOCATION_AREA} approval names this worker id, GPU UUID and endpoint verbatim")
    return errs


def load(ws: Path, path: str) -> dict:
    return json.loads((Path(ws) / path).read_text(encoding="utf-8"))
