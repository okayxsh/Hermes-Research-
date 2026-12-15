"""RQ2 M7C analysis-ready export for M7D (no inference; no statistics). Schema rq2-eval-row-v1, one row per committed unit:

  plan_id, plan_kind, unit_id, pair_id (task:seed), task_id, family, template, floorplan, seed, order_in_pair,
  condition_label, condition, state_id, state_hash, stream_id, replicate, draw, matched_native_state_id,
  y (1 / 0 / null), outcome_class (success | scientific_failure | infrastructure | protocol_violation),
  termination_reason, missing, missing_reason, n_attempts,
  library {available_count, archived_count, task_family_members, task_family_available, task_family_wiped, content_variant},
  provenance {plan_sha256, config_sha256, model_identity_sha256, engine_identity_sha256, pilot_identity_sha256,
              state_designation}, designation, banner
Rows are only exported for COMMITTED units; units never committed are listed separately as `not_committed`.
"""
from __future__ import annotations

import json
from pathlib import Path

FIELDS = ("plan_id", "plan_kind", "unit_id", "pair_id", "task_id", "family", "template", "floorplan", "seed", "order_in_pair",
          "condition_label", "condition", "state_id", "stream_id", "replicate", "draw", "matched_native_state_id")


def rows(plan: dict, committed: dict) -> dict:
    out, missing = [], []
    for u in plan["units"]:
        rec = committed.get(u["unit_key"])
        if rec is None:
            missing.append(u["unit_id"])
            continue
        f = rec["final"]
        out.append({"schema": "rq2-eval-row-v1", **{k: rec.get(k) for k in FIELDS},
                    "state_hash": rec["provenance"]["state_hash"], "y": f["y"], "outcome_class": f["outcome_class"],
                    "termination_reason": f["termination_reason"], "missing": f["missing"], "missing_reason": f["missing_reason"],
                    "n_attempts": len(rec["attempts"]), "library": rec["library"],
                    "provenance": {k: rec["provenance"][k] for k in ("plan_sha256", "config_sha256", "model_identity_sha256",
                                                                     "engine_identity_sha256", "pilot_identity_sha256",
                                                                     "state_designation")},
                    "designation": plan["designation"], "banner": rec.get("banner")})
    return {"rows": out, "not_committed": missing}


def write_jsonl(path: Path, exported: dict) -> int:
    data = "".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in exported["rows"])
    Path(path).write_bytes(data.encode("utf-8"))
    return len(exported["rows"])
