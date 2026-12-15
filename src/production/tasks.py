"""M7E real task files, rebuilt deterministically from RECORDED identifiers (no environment access, no outcomes).

  V  valuation  {"tasks": [...]}   the 134 valid_seen ids of results/m5a pools.skill_value (hash re-verified)
  S  streams    {"task_ids": [...]} the 3313 train ids of pools.activity_stream, reconstructed with the M5A rule from the
                two M0-copied RQ1 train manifests (every train entry is listed there as selected or excluded); the
                recorded id-list hash must be reproduced exactly
  H  held-out   {"tasks": [...]}   the 94 valid_unseen ids of pools.held_out. Built only on request (`rq2ctl tasks
                heldout`), which prints counts and hashes, never ids; nothing in valid_unseen is opened.
Each V/H task carries family / template / floorplan parsed from its id (template = "<type>-<object>-<mrecep>-<recep>",
floorplan = "FloorPlan<scene>"), matching evaluation.plan.REAL_RE and the M5A design numbers.
"""
from __future__ import annotations

import hashlib, json, re
from pathlib import Path

from evaluation.plan import REAL_RE, TYPE_FAMILY

TM = "inputs/rq1-complete-experiment-final/repo/artifacts/task_manifests"
TRAIN_MANIFESTS = (f"{TM}/frozen/acquisition-b64c383e0f335b90.json",
                   f"{TM}/frozen_extension/acquisition-extension-4b9e3c8cda4dd809.json")
PAT = re.compile(r"^(?P<template>[a-z_]+-[^-/]+-[^-/]+-[^-/]+)-(?P<scene>\d+)/trial_(?P<trial>[^/]+)$")


class TaskFileError(ValueError):
    pass


def _pools(ws):
    return json.loads((Path(ws) / "results/m5a/task-pool-analysis.json").read_text(encoding="utf-8"))["pools"]


def _sha_ids(ids):
    return hashlib.sha256("\n".join(ids).encode()).hexdigest()


def _task(tid: str) -> dict:
    m = REAL_RE.match(tid)
    if not m or TYPE_FAMILY.get(m.group("type")) is None:
        raise TaskFileError(f"unparsable task id {tid[:60]!r}")
    return {"task_id": tid, "family": TYPE_FAMILY[m.group("type")], "template": m.group("template"),
            "floorplan": f"FloorPlan{int(m.group('scene'))}"}


def _eval_file(ws, pool: str, split: str) -> dict:
    p = _pools(ws)[pool]
    ids = p["task_ids"]
    if _sha_ids(ids) != p["task_ids_sha256"] or not all(t.startswith(split + ":") for t in ids):
        raise TaskFileError(f"recorded {pool} ids do not reproduce their hash / split")
    tasks = [_task(t) for t in ids]
    return {"schema": "rq2-task-file-v1", "pool": pool, "split": split, "source": "results/m5a/task-pool-analysis.json",
            "task_ids_sha256": p["task_ids_sha256"], "n": len(tasks), "tasks": tasks}


def valuation_file(ws) -> dict:
    return _eval_file(ws, "skill_value", "valid_seen")


def heldout_file(ws) -> dict:
    return _eval_file(ws, "held_out", "valid_unseen")


def stream_pool_file(ws) -> dict:
    ws = Path(ws)
    index = {}
    for rel in TRAIN_MANIFESTS:
        d = json.loads((ws / rel).read_text(encoding="utf-8"))
        for t in d["tasks"]:
            index.setdefault((t["split"], t["source_identifier"]), {"available": True, "roles": set()})["roles"].add("rq1_acquisition")
        for e in d["exclusions"]:
            if "source" in e:
                parts = e["source"].split("/")
                split, ident = parts[1], "/".join(parts[2:4])
            else:
                split, ident = e["task_id"].split(":", 1)
            row = index.setdefault((split, ident), {"available": True, "roles": set()})
            if e["reason"] == "missing_game_file":
                row["available"] = False
            if e["reason"].startswith("replaced_before_freeze"):
                row["roles"].add("rq1_evaluation_candidate_oracle_checked")
    ids = sorted(f"{s}:{i}" for (s, i), r in index.items()
                 if s == "train" and PAT.match(i) and r["available"] and not r["roles"])
    want = _pools(ws)["activity_stream"]["task_ids_sha256"]
    if _sha_ids(ids) != want:
        raise TaskFileError("reconstructed stream pool does not reproduce the recorded activity-stream id-list hash")
    return {"schema": "rq2-stream-pool-v1", "pool": "activity_stream", "split": "train", "task_ids_sha256": want,
            "n": len(ids), "task_ids": ids}


def write(ws, kind: str, out_rel: str) -> dict:
    ws = Path(ws)
    doc = {"valuation": valuation_file, "streams": stream_pool_file, "heldout": heldout_file}[kind](ws)
    p = (ws / out_rel).resolve()
    p.relative_to(ws.resolve())
    data = (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode("utf-8")
    if p.exists() and p.read_bytes() != data:
        raise TaskFileError(f"{out_rel} exists with different content (never overwritten)")
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        p.write_bytes(data)
    return {"kind": kind, "file": out_rel, "n": doc["n"], "file_sha256": hashlib.sha256(data).hexdigest(),
            "task_ids_sha256": doc["task_ids_sha256"]}
