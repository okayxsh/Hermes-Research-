"""RQ2 M3 — independent reference model of Hermes's native inactivity curator (0.22.5 rules).

INDEPENDENCE: this module imports nothing from Hermes. It is written from the rule statement below, which was
established empirically in M1 (T20-T32) and M3 Stage 1, not by calling the native implementation.

Rule statement (per evaluation at virtual time `now`, thresholds S = stale days, A = archive days, S < A):
  R1  Only skills that are curator-MANAGED and present in the live skill tree are evaluated.
  R2  Pinned or cron-referenced skills are skipped (no change).
  R3  anchor = the latest of (last_used, last_viewed, last_patched) if any exists, else created.
  R4  idle = now - anchor  (exact, to the second; thresholds are inclusive: idle >= S means 'past S').
  R5  Grace: if use_count == 0 and idle < S, the skill is left alone, except a STALE skill becomes ACTIVE.
  R6  else if idle >= A and state != archived       -> ARCHIVED (moved out of the live tree; may skip STALE)
  R7  else if idle >= S and state == active         -> STALE
  R8  else if idle <  S and state == stale          -> ACTIVE (reactivated)
Events:
  view  -> view_count+1, use_count+1, last_viewed = last_used = t   (native skill_view counts as use)
  use   -> use_count+1, last_used = t                                 (preload / cron load path)
  patch -> patch_count+1, last_patched = t
  restore (only if archived) -> back in the live tree, state ACTIVE, activity clock UNCHANGED
Bundled-skill seeding/re-anchoring is OUT OF SCOPE (RQ2 uses no bundled skills).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

ACTIVE, STALE, ARCHIVED = "active", "stale", "archived"


@dataclass
class RefSkill:
    name: str
    managed: bool
    created: datetime
    pinned: bool = False
    cron_protected: bool = False
    use_count: int = 0
    view_count: int = 0
    patch_count: int = 0
    last_used: Optional[datetime] = None
    last_viewed: Optional[datetime] = None
    last_patched: Optional[datetime] = None
    state: str = ACTIVE
    in_live_tree: bool = True

    def anchor(self) -> datetime:
        stamps = [t for t in (self.last_used, self.last_viewed, self.last_patched) if t is not None]
        return max(stamps) if stamps else self.created


@dataclass
class ReferencePolicy:
    stale_days: int
    archive_days: int
    skills: dict = field(default_factory=dict)

    def __post_init__(self):
        if not (0 < self.stale_days < self.archive_days):
            raise ValueError("require 0 < stale_days < archive_days")

    def add(self, s: RefSkill) -> None:
        self.skills[s.name] = s

    # ---------------- events ----------------
    def event(self, kind: str, name: str, t: datetime) -> None:
        s = self.skills[name]
        if kind == "view":
            s.view_count += 1
            s.use_count += 1
            s.last_viewed = s.last_used = t
        elif kind == "use":
            s.use_count += 1
            s.last_used = t
        elif kind == "patch":
            s.patch_count += 1
            s.last_patched = t
        elif kind == "restore":
            if s.state == ARCHIVED and not s.in_live_tree:
                s.in_live_tree = True
                s.state = ACTIVE
        else:
            raise ValueError(f"unknown event kind {kind!r}")

    # ---------------- evaluation ----------------
    def evaluate(self, now: datetime) -> list:
        """Apply R1-R8 to every skill; return [(name, from_state, to_state)] for changes."""
        S, A = timedelta(days=self.stale_days), timedelta(days=self.archive_days)
        changes = []
        for name in sorted(self.skills):
            s = self.skills[name]
            if not (s.managed and s.in_live_tree):                 # R1
                continue
            if s.pinned or s.cron_protected:                       # R2
                continue
            idle = now - s.anchor()                                # R3, R4
            before = s.state
            if s.use_count == 0 and idle < S:                      # R5
                if s.state == STALE:
                    s.state = ACTIVE
            elif idle >= A and s.state != ARCHIVED:                # R6
                s.state, s.in_live_tree = ARCHIVED, False
            elif idle >= S and s.state == ACTIVE:                  # R7
                s.state = STALE
            elif idle < S and s.state == STALE:                    # R8
                s.state = ACTIVE
            if s.state != before:
                changes.append((name, before, s.state))
        return changes

    def snapshot(self) -> dict:
        return {n: {"state": s.state, "in_live_tree": s.in_live_tree, "use_count": s.use_count,
                    "view_count": s.view_count, "patch_count": s.patch_count}
                for n, s in sorted(self.skills.items())}
