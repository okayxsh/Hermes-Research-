"""RQ2 M7C evaluation plans (pure; no Hermes). SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE.

An evaluation configuration (rq2-eval-config-v1) + task list + a CATALOG of M7A library states -> a deterministic,
paired experimental plan:
  valuation (pool V):  FULL, EMPTY, BLANKED, FAMILY_REMOVED(task family) [+ optional NATIVE/RANDOM archived-set arms]
  held-out  (pool H):  FULL, EMPTY, NATIVE(r) for every stream replicate, RANDOM-k(r, d) for every matched draw
Every (task, seed) is one PAIR BLOCK containing all its conditions; the execution order inside a block is a seeded
permutation (order_seed, task, seed). Model configuration, budgets and environment are identical across a block.
Unit id = <plan_id>:<task_id>:<seed>:<condition label>; unit_key = "u-" + 16 hex (file-name safe).
Family-level removal results are never converted into individual-skill importance.
"""
from __future__ import annotations

import hashlib, json, random, re

from corpus.state_manifest import FAMILIES, canonical_bytes, sha256_bytes

BANNER = "SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE"
SYNTH_RE = re.compile(r"^synthetic-(?P<k>[vh]):(?P<family>[a-z_]+)/(?P<template>tpl\d+)/(?P<floorplan>fp\d+)/t(?P<n>\d+)$")
TYPE_FAMILY = {"pick_and_place_simple": "pick_and_place", "pick_two_obj_and_place": "pick_two_and_place",
               "look_at_obj_in_light": "look_at_object", "pick_clean_then_place_in_recep": "clean_and_place",
               "pick_heat_then_place_in_recep": "heat_and_place", "pick_cool_then_place_in_recep": "cool_and_place"}
REAL_RE = re.compile(r"^(?P<split>valid_seen|valid_unseen):(?P<template>(?P<type>[a-z_]+)-[^/]+)-(?P<scene>\d+)/trial_[^/]+$")
MOCK_MODELS, REAL_MODELS = ("offline-mock",), ("ollama",)
FIXTURE_ENVS, REAL_ENVS = ("fake-alfworld-fixture",), ("alfworld-0.4.2",)


class PlanError(ValueError):
    pass


def _sha(o) -> str:
    return sha256_bytes(canonical_bytes(o))


class EvalConfig:
    KEYS = {"schema", "status", "designation", "kind", "task_source", "seeds", "budgets", "retry", "order_seed", "model",
            "environment", "conditions", "approvals", "_notes"}

    def __init__(self, d: dict):
        if not isinstance(d, dict) or d.get("schema") != "rq2-eval-config-v1":
            raise PlanError("evaluation configuration schema must be rq2-eval-config-v1")
        bad = sorted(set(d) - self.KEYS)
        if bad:
            raise PlanError(f"unknown evaluation configuration keys: {bad}")
        self.status, self.designation, self.kind = d.get("status"), d.get("designation"), d.get("kind")
        if self.status not in ("PROPOSED", "APPROVED") or self.designation not in ("synthetic-validation", "experimental"):
            raise PlanError("status must be PROPOSED|APPROVED and designation synthetic-validation|experimental")
        if self.kind not in ("valuation", "heldout"):
            raise PlanError("kind must be valuation or heldout")
        ts, model, env = d.get("task_source") or {}, d.get("model") or {}, d.get("environment") or {}
        if ts.get("kind") not in ("synthetic", "pool"):
            raise PlanError("task_source.kind must be synthetic or pool")
        if model.get("kind") not in MOCK_MODELS + REAL_MODELS or env.get("kind") not in FIXTURE_ENVS + REAL_ENVS:
            raise PlanError("unknown model or environment adapter kind")
        if self.designation == "synthetic-validation":
            if ts["kind"] != "synthetic" or model["kind"] not in MOCK_MODELS or env["kind"] not in FIXTURE_ENVS:
                raise PlanError("synthetic-validation requires synthetic tasks, the offline mock model and the fixture environment")
        else:
            if self.status != "APPROVED" or not d.get("approvals"):
                raise PlanError("experimental evaluation requires status APPROVED and recorded approval ids")
            if ts["kind"] != "pool" or model["kind"] not in REAL_MODELS or env["kind"] not in REAL_ENVS:
                raise PlanError("experimental evaluation refuses synthetic tasks, mock models and fixture environments")
        seeds, b, r = d.get("seeds"), d.get("budgets") or {}, d.get("retry") or {}
        if not isinstance(seeds, list) or not seeds or len(set(seeds)) != len(seeds) or any(not isinstance(s, int) or s < 0 for s in seeds):
            raise PlanError("seeds must be a non-empty list of distinct non-negative integers")
        for k in ("action_limit", "max_iterations"):
            if not isinstance(b.get(k), int) or b[k] < 1:
                raise PlanError(f"budgets.{k} must be a positive integer")
        if not isinstance(r.get("infrastructure_max_retries"), int) or not 0 <= r["infrastructure_max_retries"] <= 5:
            raise PlanError("retry.infrastructure_max_retries must be an integer in 0..5")
        if not isinstance(d.get("order_seed"), int) or d["order_seed"] < 0:
            raise PlanError("order_seed must be a non-negative integer")
        self.task_source, self.seeds, self.budgets, self.retry, self.model, self.environment = ts, seeds, b, r, model, env
        self.order_seed = d["order_seed"]
        self.conditions = d.get("conditions") or {}
        self.approvals = tuple(d.get("approvals") or ())
        self.raw = d
        self.config_sha256 = _sha({k: v for k, v in d.items() if k != "_notes"})
        self.model_identity_sha256 = _sha(model)


# ------------------------------------------------------------------ tasks
def synthetic_tasks(kind: str, per_family: int, templates: int = 2, floorplans: int = 2) -> list:
    k = {"valuation": "v", "heldout": "h"}[kind]
    out = []
    for f in FAMILIES:
        for n in range(per_family):
            out.append({"task_id": f"synthetic-{k}:{f}/tpl{n % templates}/fp{(n // templates) % floorplans}/t{n}",
                        "family": f, "template": f"{f}/tpl{n % templates}", "floorplan": f"fp{(n // templates) % floorplans}",
                        "split": "synthetic"})
    return out


def verify_task(t: dict, kind: str) -> None:
    m = SYNTH_RE.match(t["task_id"])
    if m:
        if m.group("k") != {"valuation": "v", "heldout": "h"}[kind] or m.group("family") != t["family"] \
                or t["template"] != f"{m.group('family')}/{m.group('template')}" or t["floorplan"] != m.group("floorplan"):
            raise PlanError(f"synthetic task fields disagree with its id: {t['task_id']}")
        return
    m = REAL_RE.match(t["task_id"])
    if not m or TYPE_FAMILY.get(m.group("type")) != t["family"]:
        raise PlanError(f"task family does not match the task id's type: {t['task_id'][:80]}")
    if (kind == "valuation") != (m.group("split") == "valid_seen"):
        raise PlanError("valuation uses valid_seen (V) and held-out uses valid_unseen (H) tasks only")


# ------------------------------------------------------------------ catalog
LABEL_CONDITION = {"RANDOM": "RANDOM_K"}                  # label prefix -> M7A manifest condition (others are equal)

def labels_for(kind: str, task: dict, catalog: dict, cfg: EvalConfig) -> list:
    if kind == "valuation":
        out = ["FULL", "EMPTY", "BLANKED", f"FAMILY_REMOVED:{task['family']}"]
        if cfg.conditions.get("include_archived_set"):
            out += sorted(l for l in catalog if l.startswith(("NATIVE:", "RANDOM:")))
        return out
    return ["FULL", "EMPTY"] + sorted(l for l in catalog if l.startswith("NATIVE:")) + sorted(l for l in catalog if l.startswith("RANDOM:"))


def validate_catalog(kind: str, catalog: dict, records: dict) -> list:
    """catalog: label -> M7A manifest; records: NATIVE label -> the m7b-stream terminal record it was built from."""
    errs = []
    need = ["FULL", "EMPTY"] + (["BLANKED"] + [f"FAMILY_REMOVED:{f}" for f in FAMILIES] if kind == "valuation" else [])
    errs += [f"catalog lacks {l}" for l in need if l not in catalog]
    if kind == "heldout" and not any(l.startswith("NATIVE:") for l in catalog):
        errs.append("held-out catalog needs at least one NATIVE replicate")
    base = catalog.get("FULL")
    for label, m in sorted(catalog.items()):
        cond = label.split(":")[0]
        if m.get("condition") != LABEL_CONDITION.get(cond, cond):
            errs.append(f"{label}: manifest condition {m.get('condition')} does not match the label")
        if base and (m["source"]["corpus_id"] != base["source"]["corpus_id"] or m["protected"] != base["protected"]
                     or m["eligible"] != base["eligible"]):
            errs.append(f"{label}: corpus, eligible population or protected set differs from FULL")
        if set(m["protected"]) & set(m["archived"]):
            errs.append(f"{label}: a protected skill is archived")
        if cond == "FAMILY_REMOVED" and m["condition_params"].get("family") != label.split(":", 1)[1]:
            errs.append(f"{label}: state removes family {m['condition_params'].get('family')}")
        if cond == "NATIVE":
            rec = records.get(label)
            r = int(label.split(":r", 1)[1])
            if (m.get("native_source") or {}).get("kind") != "m7b-stream":
                errs.append(f"{label}: NATIVE state is not built from an m7b-stream record")
            elif rec is None or sha256_bytes(canonical_bytes(rec)) != m["native_source"]["record_sha256"]:
                errs.append(f"{label}: the supplied stream record is not the one this state was built from")
            elif rec["provenance"].get("replicate") != r:
                errs.append(f"{label}: stream record is replicate {rec['provenance'].get('replicate')}")
        if cond == "RANDOM":
            _, rr, dd = label.split(":")
            nat = catalog.get(f"NATIVE:{rr}")
            rnd = m.get("random") or {}
            if nat is None or m.get("matched_native_state_id") != nat["state_id"]:
                errs.append(f"{label}: not matched to NATIVE:{rr}")
            elif m["archived_count"] != nat["archived_count"] or m["eligible"] != nat["eligible"] or m["protected"] != nat["protected"]:
                errs.append(f"{label}: archive count, eligible population or protected set differs from NATIVE:{rr}")
            if rnd.get("draw") != int(dd[1:]):
                errs.append(f"{label}: random draw is {rnd.get('draw')}")
    return errs


def _entry(label, m, records):
    rec = records.get(label) or records.get("NATIVE:" + label.split(":")[1]) if label.startswith(("NATIVE:", "RANDOM:")) else None
    prov = (rec or {}).get("provenance") or {}
    return {"state_id": m["state_id"], "state_hash": m["state_hash"], "condition": m["condition"],
            "stream_id": prov.get("stream_id"), "replicate": prov.get("replicate"),
            "draw": (m.get("random") or {}).get("draw"), "matched_native_state_id": m.get("matched_native_state_id"),
            "archived_count": m["archived_count"], "available": m["available"], "protected": m["protected"],
            "eligible_sha256": _sha(m["eligible"]), "family_removed": m["condition_params"].get("family"),
            "designation": m["designation"]}


def build_plan(cfg: EvalConfig, tasks: list, catalog: dict, records: dict | None = None) -> dict:
    records = records or {}
    for t in tasks:
        verify_task(t, cfg.kind)
    if len({t["task_id"] for t in tasks}) != len(tasks):
        raise PlanError("duplicate task ids")
    errs = validate_catalog(cfg.kind, catalog, records)
    if errs:
        raise PlanError(f"invalid state catalog: {errs[:4]}")
    cat = {l: _entry(l, m, records) for l, m in sorted(catalog.items())}
    core = {"kind": cfg.kind, "config_sha256": cfg.config_sha256, "catalog": cat, "tasks": tasks, "seeds": cfg.seeds}
    plan_id = "ep-" + _sha(core)[:16]
    units = []
    for t in tasks:
        for s in cfg.seeds:
            labels = labels_for(cfg.kind, t, catalog, cfg)
            rng = random.Random(int(hashlib.sha256(f"{cfg.order_seed}|{t['task_id']}|{s}".encode()).hexdigest()[:16], 16))
            order = labels[:]
            rng.shuffle(order)
            for i, label in enumerate(order):
                uid = f"{plan_id}:{t['task_id']}:{s}:{label}"
                units.append({"unit_id": uid, "unit_key": "u-" + hashlib.sha256(uid.encode()).hexdigest()[:16],
                              "pair_id": f"{t['task_id']}:{s}", "task_id": t["task_id"], "family": t["family"],
                              "template": t["template"], "floorplan": t["floorplan"], "seed": s, "condition_label": label,
                              "order_in_pair": i, "state_id": cat[label]["state_id"]})
    plan = {"schema": "rq2-eval-plan-v1", "plan_id": plan_id, **core, "designation": cfg.designation,
            "model_identity_sha256": cfg.model_identity_sha256, "model": cfg.model, "environment": cfg.environment,
            "budgets": cfg.budgets, "retry": cfg.retry, "order_seed": cfg.order_seed, "units": units,
            "banner": BANNER if cfg.designation != "experimental" else None}
    plan["plan_sha256"] = _sha(plan)
    return plan
