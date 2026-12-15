"""M5A: PROVISIONAL RQ2 task pools from RQ1 manifests' task identifiers ONLY (no outcomes are read).

Inputs (read-only): M0-copied frozen RQ1 manifests (acquisition 1-180, extension 181-240, evaluation 30),
the M0-copied feasibility-200 candidate (6 valid_seen tasks) and the RQ1 valid_seen proposal index
(rq1-evidence-audit-20261030-v2/original-proposal.json, outside the workspace, read-only). These manifests list every
json_2.1.1 entry of their split as either a selected task or an exclusion with a reason, so they double as task indexes
for the RQ1 data root (data_root_identity recorded). Output: results/m5a/task-pool-analysis.json.

IDENTIFIERS parsed from 'source_identifier' = "<task_type>-<object>-<mrecep>-<recep>-<scene>/trial_<id>":
  template = "<task_type>-<object>-<mrecep>-<recep>"   scene = "<scene>" (FloorPlan number)
All pools are PROPOSED / UNVERIFIED: availability must be re-checked on the university ALFWorld data root.
"""
import hashlib, json, random, re, sys
from collections import Counter
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
ROOT = WS.parent
TM = WS / "inputs/rq1-complete-experiment-final/repo/artifacts/task_manifests"
SRC = {"train_acq180": TM / "frozen/acquisition-b64c383e0f335b90.json",
       "train_ext60": TM / "frozen_extension/acquisition-extension-4b9e3c8cda4dd809.json",
       "valid_unseen_eval30": TM / "frozen_evaluation/evaluation-amended-b83a2ecacba19992.json",
       "valid_seen_index": ROOT / "rq1-evidence-audit-20261030-v2/original-proposal.json"}
FEAS = WS / "inputs/rq1-repo-275ae94/university-gpu/prospective/feasibility-200-candidate.json"
M2 = WS / "manifests/M2_SKILL_IMPORT_MANIFEST.json"
PAT = re.compile(r"^(?P<template>[a-z_]+-[^-/]+-[^-/]+-[^-/]+)-(?P<scene>\d+)/trial_(?P<trial>[^/]+)$")
FAMILY = {"pick_and_place_simple": "pick_and_place", "pick_two_obj_and_place": "pick_two_and_place",
          "look_at_obj_in_light": "look_at_object", "pick_clean_then_place_in_recep": "clean_and_place",
          "pick_heat_then_place_in_recep": "heat_and_place", "pick_cool_then_place_in_recep": "cool_and_place"}


def parse(ident):
    m = PAT.match(ident)
    if not m:
        return None
    t = m.group("template")
    return {"source_identifier": ident, "template": t, "scene": int(m.group("scene")), "family": FAMILY.get(t.split("-")[0])}


def from_source(src):            # 'json_2.1.1/<split>/<ident>/traj_data.json' -> (split, ident)
    parts = src.split("/")
    return parts[1], "/".join(parts[2:4])


def load(p):
    d = json.loads(p.read_text(encoding="utf-8"))
    sel = [(t["split"], t["source_identifier"]) for t in d["tasks"]]
    exc = [((*from_source(e["source"]),) if "source" in e else tuple(e["task_id"].split(":", 1))) + (e["reason"],)
           for e in d["exclusions"]]       # extension manifest keys some exclusions by task_id "<split>:<ident>"
    return d, sel, exc


index = {}            # (split, ident) -> {"available": bool, "rq1_role": [...]} built from all manifests
meta = {}
for name, p in SRC.items():
    d, sel, exc = load(p)
    meta[name] = {"file": str(p.relative_to(ROOT)), "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                  "split": d["split"], "data_root_identity": d["data_root_identity"], "alfworld_version": d["alfworld_version"],
                  "selected": len(sel), "exclusions": dict(Counter(r for *_, r in exc))}
    for split, ident in sel:
        e = index.setdefault((split, ident), {"available": True, "rq1_roles": set()})
        e["available"] = True
        e["rq1_roles"].add({"train_acq180": "rq1_acquisition", "train_ext60": "rq1_acquisition",
                            "valid_unseen_eval30": "rq1_evaluation", "valid_seen_index": "rq1_feasibility_proposal"}[name])
    for split, ident, reason in exc:
        e = index.setdefault((split, ident), {"available": True, "rq1_roles": set()})
        if reason == "missing_game_file":
            e["available"] = False
        if reason.startswith("replaced_before_freeze"):
            e["rq1_roles"].add("rq1_evaluation_candidate_oracle_checked")
feas = json.loads(FEAS.read_text(encoding="utf-8"))
feas_ids = sorted({t.split(":", 1)[1] for t in re.findall(r"valid_seen:[^\"]+", json.dumps(feas))})
for ident in feas_ids:
    index.setdefault(("valid_seen", ident), {"available": True, "rq1_roles": set()})["rq1_roles"].add("rq1_feasibility_engineering500")
skill_sources = sorted({s["source_task_id"].split(":", 1)[1] for s in json.loads(M2.read_text(encoding="utf-8"))["skills"]})

rows = []
for (split, ident), e in index.items():
    p = parse(ident)
    if p:
        rows.append({"split": split, **p, "available": e["available"], "rq1_roles": sorted(e["rq1_roles"]),
                     "is_skill_source": split == "train" and ident in skill_sources})


def pool(fn):
    return sorted((r for r in rows if fn(r)), key=lambda r: (r["split"], r["source_identifier"]))


used = lambda r: bool(r["rq1_roles"]) and r["rq1_roles"] != ["rq1_feasibility_proposal"]
P_pilot = pool(lambda r: r["split"] == "valid_seen" and r["available"] and "rq1_feasibility_engineering500" in r["rq1_roles"])
P_value = pool(lambda r: r["split"] == "valid_seen" and r["available"] and "rq1_feasibility_engineering500" not in r["rq1_roles"])
P_stream = pool(lambda r: r["split"] == "train" and r["available"] and not used(r))
P_held = pool(lambda r: r["split"] == "valid_unseen" and r["available"] and not used(r))
excluded_unseen = pool(lambda r: r["split"] == "valid_unseen" and r["available"] and used(r))


def ov(a, b, key):
    return len({r[key] for r in a} & {r[key] for r in b})


src_rows = [r for r in rows if r["is_skill_source"]]
pools = {"pilot_engineering": P_pilot, "skill_value": P_value, "activity_stream": P_stream, "held_out": P_held}
overlap = {}
names = list(pools)
for i, a in enumerate(names):
    for b in names[i + 1:]:
        overlap[f"{a}__{b}"] = {"task_id": ov(pools[a], pools[b], "source_identifier"),
                                "template": ov(pools[a], pools[b], "template"), "scene": ov(pools[a], pools[b], "scene")}
    overlap[f"{a}__skill_sources"] = {"task_id": ov(pools[a], src_rows, "source_identifier"),
                                      "template": ov(pools[a], src_rows, "template"), "scene": ov(pools[a], src_rows, "scene")}
held_vs_rq1eval = {"task_id": ov(P_held, excluded_unseen, "source_identifier"), "template": ov(P_held, excluded_unseen, "template"),
                   "scene": ov(P_held, excluded_unseen, "scene")}
out = {"schema": "rq2-m5a-task-pool-analysis-v1", "status": "PROPOSED / UNVERIFIED (identifiers only; no outcomes read)",
       "inputs": meta, "skill_source_tasks": len(skill_sources), "skill_sources_found_in_index": len(src_rows),
       "split_totals": {s: {"index_entries": sum(1 for r in rows if r["split"] == s),
                            "available": sum(1 for r in rows if r["split"] == s and r["available"]),
                            "rq1_used_available": sum(1 for r in rows if r["split"] == s and r["available"] and used(r))}
                        for s in ("train", "valid_seen", "valid_unseen")},
       "pools": {k: {"n": len(v), "families": dict(Counter(r["family"] for r in v)), "scenes": len({r["scene"] for r in v}),
                     "templates": len({r["template"] for r in v}),
                     "task_ids": [f"{r['split']}:{r['source_identifier']}" for r in v] if k != "activity_stream" else None,
                     "task_ids_sha256": hashlib.sha256("\n".join(f"{r['split']}:{r['source_identifier']}" for r in v).encode()).hexdigest()}
                 for k, v in pools.items()},
       "excluded_rq1_valid_unseen": [f"valid_unseen:{r['source_identifier']}" for r in excluded_unseen],
       "overlap": overlap, "held_out_vs_rq1_evaluation_tasks": held_vs_rq1eval}
dst = WS / "results/m5a/task-pool-analysis.json"
dst.parent.mkdir(parents=True, exist_ok=True)
dst.write_text(json.dumps(out, indent=1), encoding="utf-8")
print(json.dumps({"split_totals": out["split_totals"], "pools": {k: {kk: v[kk] for kk in ("n", "families", "scenes", "templates")} for k, v in out["pools"].items()},
                  "skill_sources_found": out["skill_sources_found_in_index"], "overlap": overlap, "held_vs_rq1eval": held_vs_rq1eval}, indent=1))
