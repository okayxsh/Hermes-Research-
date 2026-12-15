"""RQ2 M7B stream guard (pure): the MANDATORY integrity rules for longitudinal streams.

Separate from (and never a replacement for) the pilot's src/pilot/library_guard.py, which restores frozen usage before
each isolated episode and stays unchanged. Here legitimate telemetry CARRIES FORWARD:

  contents C   every SKILL.md byte-identical to the stream's root state for the whole stream (bodies, descriptions)
  layout L     live vs archived; may change ONLY inside a native curator pass, and only to match the new states
  usage U      episode:  only view_count / use_count (non-decreasing ints) and last_viewed_at / last_used_at (== the
                         episode's virtual time) may change, and only for LIVE skills; no records added or removed
               pass:     only `state` (and `archived_at` == pass time when archiving) may change; every state change must
                         equal the independent M3 reference policy (src/policies/native_reference.py)
Native bookkeeping outside the decision path (.locks/, .curator_ledger.jsonl, .curator_suppressed) is tolerated but
never trusted; any other unknown entry, symlink or extra skill directory is a violation.
"""
from __future__ import annotations

import hashlib, json
from datetime import datetime, timedelta
from pathlib import Path

from policies.native_reference import RefSkill, ReferencePolicy

USAGE = ".usage.json"
ALLOWED_TOP = {".archive", ".locks", USAGE, ".curator_ledger.jsonl", ".curator_suppressed"}
EPISODE_COUNTERS = ("view_count", "use_count")
EPISODE_STAMPS = ("last_viewed_at", "last_used_at")
STALE_DAYS, ARCHIVE_DAYS = 14, 30          # Hermes 0.22.5 native defaults (M1/M3); the mechanism under study


def is_native_lock(p: Path) -> bool:
    """Top-level native file locks (e.g. .usage.json.lock written by bump_view); volatile, never trusted or hashed."""
    return p.is_file() and p.name.endswith(".lock")


class StreamViolation(RuntimeError):
    """An unauthorised change: the stream must stop (and roll back to its last committed checkpoint)."""


def snapshot(skills_dir: Path, slugs: list) -> dict:
    """Layout + content hashes of the live tree; unknown entries and symlinks are reported."""
    sk = Path(skills_dir)
    layout, contents, problems = {}, {}, []
    for p in sorted(sk.iterdir()):
        if p.is_symlink():
            problems.append(f"symlink: {p.name}")
        elif p.name not in ALLOWED_TOP and p.name not in slugs and not is_native_lock(p):
            problems.append(f"unknown entry: {p.name}")
    arch = sk / ".archive"
    if arch.exists():
        for p in sorted(arch.iterdir()):
            if p.name not in slugs:
                problems.append(f"unknown archived entry: {p.name}")
    for s in slugs:
        live, arc = sk / s / "SKILL.md", arch / s / "SKILL.md"
        if live.exists() == arc.exists():
            problems.append(f"{s}: must be in exactly one of live/archived")
            continue
        d = (sk if live.exists() else arch) / s
        extra = sorted(x.name for x in d.iterdir() if x.name != "SKILL.md")
        if extra:
            problems.append(f"{s}: unexpected files {extra[:3]}")
        layout[s] = "live" if live.exists() else "archived"
        contents[s] = hashlib.sha256((d / "SKILL.md").read_bytes()).hexdigest()
    return {"layout": layout, "contents": contents, "problems": problems}


def layout_sha(layout: dict) -> str:
    return hashlib.sha256(json.dumps(layout, sort_keys=True).encode()).hexdigest()


def content_errors(snap: dict, expected_contents: dict) -> list:
    errs = list(snap["problems"])
    errs += [f"{s}: SKILL.md changed" for s, h in expected_contents.items() if snap["contents"].get(s) != h]
    return errs


def episode_errors(prev_u: dict, new_u: dict, prev_layout: dict, new_layout: dict, t_iso: str) -> tuple:
    """-> (errors, telemetry_changes). Usage dicts are parsed .usage.json."""
    errs, tele = [], []
    if new_layout != prev_layout:
        errs.append("layout changed during an episode")
    if set(new_u) != set(prev_u):
        errs.append("usage records added or removed during an episode")
    for s in sorted(set(prev_u) & set(new_u)):
        a, b = prev_u[s], new_u[s]
        if a == b:
            continue
        if prev_layout.get(s) != "live":
            errs.append(f"{s}: telemetry changed for a skill that is not live")
        for k in sorted(set(a) | set(b)):
            if a.get(k) == b.get(k):
                continue
            if k in EPISODE_COUNTERS and isinstance(a.get(k), int) and isinstance(b.get(k), int) and b[k] > a[k]:
                tele.append({"skill": s, "field": k, "from": a[k], "to": b[k]})
            elif k in EPISODE_STAMPS and b.get(k) == t_iso:
                tele.append({"skill": s, "field": k, "to": t_iso})
            else:
                errs.append(f"{s}.{k}: {a.get(k)!r} -> {b.get(k)!r} is not permitted episode telemetry")
    return errs, tele


def _dt(v):
    return None if v in (None, "") else datetime.fromisoformat(v)


def reference_transitions(prev_u: dict, prev_layout: dict, now: datetime) -> list:
    pol = ReferencePolicy(STALE_DAYS, ARCHIVE_DAYS)
    for s, r in prev_u.items():
        pol.add(RefSkill(name=s, managed=r.get("created_by") == "agent", created=_dt(r.get("created_at")),
                         pinned=bool(r.get("pinned")), use_count=int(r.get("use_count") or 0),
                         view_count=int(r.get("view_count") or 0), patch_count=int(r.get("patch_count") or 0),
                         last_used=_dt(r.get("last_used_at")), last_viewed=_dt(r.get("last_viewed_at")),
                         last_patched=_dt(r.get("last_patched_at")), state=r.get("state", "active"),
                         in_live_tree=prev_layout.get(s) == "live"))
    return sorted(pol.evaluate(now))


def pass_errors(prev_u: dict, new_u: dict, prev_layout: dict, new_layout: dict, now: datetime) -> tuple:
    """-> (errors, transitions[(skill, from, to)], filesystem_moves, reference_transitions)."""
    errs, trans, moves = [], [], []
    now_iso = now.isoformat()
    if set(new_u) != set(prev_u):
        errs.append("usage records added or removed during a pass")
    for s in sorted(set(prev_u) & set(new_u)):
        a, b = prev_u[s], new_u[s]
        for k in sorted(set(a) | set(b)):
            if a.get(k) == b.get(k):
                continue
            if k == "state":
                trans.append((s, a.get("state"), b.get("state")))
            elif k == "archived_at" and b.get("state") == "archived" and b.get(k) == now_iso:
                pass
            else:
                errs.append(f"{s}.{k}: {a.get(k)!r} -> {b.get(k)!r} is not a permitted pass change")
    for s in sorted(new_layout):
        if prev_layout.get(s) != new_layout[s]:
            moves.append((s, prev_layout.get(s), new_layout[s]))
    want_moves = sorted((s, "live", "archived") for s, f, t in trans if t == "archived")
    if sorted(moves) != want_moves:
        errs.append(f"filesystem moves {moves[:3]} do not match archival state changes {want_moves[:3]}")
    if any(s for s, f, t in trans if f == "archived"):
        errs.append("a pass restored an archived skill (not part of the inactivity rule)")
    ref = reference_transitions(prev_u, prev_layout, now)
    if sorted(trans) != ref:
        errs.append(f"native transitions differ from the reference policy: native {sorted(trans)[:3]} vs reference {ref[:3]}")
    return errs, sorted(trans), moves, ref
