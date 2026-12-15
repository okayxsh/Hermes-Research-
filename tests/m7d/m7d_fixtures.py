"""Synthetic plan/row fixtures for M7D analysis tests (pure; no Hermes). SYNTHETIC — ENGINEERING VALIDATION ONLY."""
import hashlib, json, random

BANNER = "SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE"
MODEL = {"kind": "offline-mock", "label": "fixture"}
BUDGETS = {"action_limit": 6, "max_iterations": 12}


def _sha(o):
    return hashlib.sha256(json.dumps(o, sort_keys=True).encode()).hexdigest()


def cond_of(label):
    c = label.split(":")[0]
    return {"RANDOM": "RANDOM_K"}.get(c, c)


def make_plan(kind, tasks, labels_for, *, seeds=(0,), order_seed=1, designation="synthetic-validation", model=None):
    """labels_for(task) -> labels. tasks: [{task_id, family, template, floorplan}]"""
    model = model or MODEL
    cat = {}
    units = []
    pid = "ep-" + _sha([kind, [t["task_id"] for t in tasks], list(seeds)])[:16]
    for t in tasks:
        for s in seeds:
            labels = list(labels_for(t))
            random.Random(f"{order_seed}|{t['task_id']}|{s}").shuffle(labels)
            for i, l in enumerate(labels):
                parts = l.split(":")
                cat.setdefault(l, {"state_id": "ls-" + _sha(l)[:20], "state_hash": _sha(["state", l]), "condition": cond_of(l),
                                   "replicate": int(parts[1][1:]) if parts[0] in ("NATIVE", "RANDOM") else None,
                                   "draw": int(parts[2][1:]) if parts[0] == "RANDOM" else None,
                                   "stream_id": f"st-{parts[1]}" if parts[0] in ("NATIVE", "RANDOM") else None,
                                   "matched_native_state_id": ("ls-" + _sha(f"NATIVE:{parts[1]}")[:20]) if parts[0] == "RANDOM" else None})
                uid = f"{pid}:{t['task_id']}:{s}:{l}"
                units.append({"unit_id": uid, "unit_key": "u-" + hashlib.sha256(uid.encode()).hexdigest()[:16],
                              "pair_id": f"{t['task_id']}:{s}", "task_id": t["task_id"], "family": t["family"],
                              "template": t["template"], "floorplan": t["floorplan"], "seed": s, "condition_label": l,
                              "order_in_pair": i, "state_id": cat[l]["state_id"]})
    plan = {"schema": "rq2-eval-plan-v1", "plan_id": pid, "kind": kind, "config_sha256": _sha(["cfg", kind]),
            "catalog": cat, "tasks": tasks, "seeds": list(seeds), "designation": designation,
            "model_identity_sha256": _sha(model), "model": model, "environment": {"kind": "fake-alfworld-fixture"},
            "budgets": BUDGETS, "units": units}
    plan["plan_sha256"] = _sha(plan)
    return plan


def rows(plan, yfun, *, designation="synthetic-validation", engine="e" * 64, pilot="p" * 64, skip=()):
    """yfun(unit) -> 1 | 0 | 'infra' | 'violation'. Units in skip are not committed."""
    out = []
    for u in plan["units"]:
        if (skip(u) if callable(skip) else u["unit_id"] in skip):
            continue
        c = plan["catalog"][u["condition_label"]]
        y = yfun(u)
        oc = {1: "success", 0: "scientific_failure", "infra": "infrastructure", "violation": "protocol_violation"}[y]
        yy = y if y in (0, 1) else None
        out.append({"schema": "rq2-eval-row-v1", "plan_id": plan["plan_id"], "plan_kind": plan["kind"], **{k: u[k] for k in (
            "unit_id", "pair_id", "task_id", "family", "template", "floorplan", "seed", "order_in_pair", "condition_label",
            "state_id")}, "condition": c["condition"], "stream_id": c["stream_id"], "replicate": c["replicate"],
                    "draw": c["draw"], "matched_native_state_id": c["matched_native_state_id"], "state_hash": c["state_hash"],
                    "y": yy, "outcome_class": oc, "termination_reason": oc, "missing": yy is None,
                    "missing_reason": None if yy is not None else ("infrastructure_retries_exhausted" if y == "infra" else "protocol_violation"),
                    "n_attempts": 1, "library": {},
                    "provenance": {"plan_sha256": plan["plan_sha256"], "config_sha256": plan["config_sha256"],
                                   "model_identity_sha256": plan["model_identity_sha256"], "engine_identity_sha256": engine,
                                   "pilot_identity_sha256": pilot, "state_designation": designation},
                    "designation": designation, "banner": BANNER if designation != "experimental" else None})
    return out


def h_structure():
    """Synthetic stand-in with the H pool's DEPENDENCE STRUCTURE only (94 tasks, 39 templates, 4 floorplans with
    23/7/7/2 templates; 25 templates of 3 trials). No real task ids, no outcomes."""
    sizes = [3] * 25 + [2] * 5 + [1] * 9                       # 75 + 10 + 9 = 94
    strata = ["fp0"] * 23 + ["fp1"] * 7 + ["fp2"] * 7 + ["fp3"] * 2
    fams = ["look_at_object", "pick_and_place", "clean_and_place", "cool_and_place", "heat_and_place"]
    tasks = []
    for g, (n, fp) in enumerate(zip(sizes, strata)):
        fam = "pick_two_and_place" if g in (37, 38) else fams[g % 5]   # the two pick-two tasks share the 2-template floorplan
        for _ in range(n):
            tasks.append({"task_id": f"synthetic-h:{fam}/tpl{g}/{fp}/t{len(tasks)}", "family": fam, "template": f"{fam}/tpl{g}",
                          "floorplan": fp})
    return tasks
