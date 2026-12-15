"""RQ2 M3 — deterministic virtual time for Hermes 0.22.5's native skill curator.

Time sources in the native curator path (verified in M3 Stage 1 and by source inventory @bf0203a7):

  DECISION INPUTS (must be virtual)
    * evaluation time  -> agent.curator.apply_automatic_transitions(now=...)   [native injection parameter]
    * last_used_at / last_viewed_at / last_patched_at -> stamped by tools.skill_usage._now_iso()
    * created_at (never-used fallback anchor)          -> stamped by tools.skill_usage._now_iso() when a
      record is created (adopt / first telemetry / _empty_record)
  BOOKKEEPING (not read by the decision)
    * archived_at (set_state)                         -> tools.skill_usage._now_iso()
    * first_seen_at (seed / bundled re-anchor)        -> tools.skill_usage._now_iso()  [bundled skills only]
    * archive-collision folder suffix                 -> datetime.now (folder NAME only)
    * skill-ledger entries, curator run state, claim locks -> real clock (not used by transitions)

Mechanism:
  1. `now=` is always passed explicitly (never None) to apply_automatic_transitions.
  2. `bind_native_clock()` rebinds the MODULE ATTRIBUTE tools.skill_usage._now_iso to this clock for the
     duration of a `with` block. All native stamping inside skill_usage resolves `_now_iso` as a module global
     at call time, so every decision-relevant stamp takes virtual time. Hermes source files are NOT modified;
     the original function object is restored on exit (and verified).
  3. Records for adopted skills are (re)initialised at the virtual epoch with zero activity (no usage is
     manufactured): `created_at = epoch` is the only synthetic input, replacing the real adoption time.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

UTC = timezone.utc
EPOCH = datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)

DECISION_FIELDS = ("last_used_at", "last_viewed_at", "last_patched_at", "created_at")
BOOKKEEPING_FIELDS = ("archived_at", "first_seen_at")
ZERO_ACTIVITY = {"use_count": 0, "view_count": 0, "patch_count": 0, "patch_generation": 0,
                 "last_reused_patch_generation": 0, "last_used_at": None, "last_viewed_at": None,
                 "last_patched_at": None, "state": "active", "pinned": False, "archived_at": None}


class VirtualClock:
    """A settable, monotonic, timezone-aware UTC clock."""

    def __init__(self, epoch: datetime = EPOCH):
        if epoch.tzinfo is None:
            raise ValueError("epoch must be timezone-aware")
        self.epoch = epoch
        self._t = epoch

    def now(self) -> datetime:
        return self._t

    def now_iso(self) -> str:
        return self._t.isoformat()

    def set(self, t: datetime) -> None:
        if t.tzinfo is None:
            raise ValueError("time must be timezone-aware")
        if t < self._t:
            raise ValueError(f"virtual time may not go backwards ({t} < {self._t})")
        self._t = t

    def at(self, seconds: float) -> datetime:
        """Absolute virtual time `seconds` after the epoch."""
        return self.epoch + timedelta(seconds=seconds)

    def set_offset(self, seconds: float) -> datetime:
        self.set(self.at(seconds))
        return self._t


@contextmanager
def bind_native_clock(clock: VirtualClock, skill_usage_module):
    """Route Hermes's bookkeeping clock (tools.skill_usage._now_iso) to `clock` inside the block."""
    original = skill_usage_module._now_iso
    if getattr(original, "_rq2_virtual", False):
        raise RuntimeError("native clock already bound (nested binding is not allowed)")

    def _virtual_now_iso() -> str:
        return clock.now_iso()
    _virtual_now_iso._rq2_virtual = True
    skill_usage_module._now_iso = _virtual_now_iso
    try:
        yield clock
    finally:
        skill_usage_module._now_iso = original
        if skill_usage_module._now_iso is not original:
            raise RuntimeError("failed to restore tools.skill_usage._now_iso")


def evaluate(curator_module, clock: VirtualClock) -> dict:
    """One native curator transition pass at virtual time (never lets Hermes default to the real clock)."""
    return curator_module.apply_automatic_transitions(now=clock.now())


def initialise_records(skill_usage_module, managed: dict, clock: VirtualClock) -> dict:
    """(Re)initialise native records at the virtual epoch with ZERO activity.

    managed: {name: True (curator-managed via created_by='agent') | False (unmanaged, created_by None)}
    Uses Hermes's own _empty_record() under the bound virtual clock, so created_at == epoch.
    """
    data = {}
    with bind_native_clock(clock, skill_usage_module):
        for name, is_managed in managed.items():
            rec = skill_usage_module._empty_record()
            rec.update(ZERO_ACTIVITY)
            rec["created_by"] = "agent" if is_managed else None
            data[name] = rec
    skill_usage_module.save_usage(data)
    return data


def rebase_adopted_library(skill_usage_module, names, clock: VirtualClock) -> dict:
    """For a copy of the M2 adopted library: move each record's created_at from the REAL adoption time to the
    virtual epoch. Refuses if any record already carries activity (no history may exist or be invented)."""
    data = skill_usage_module.load_usage()
    for n in names:
        r = data[n]
        if any(r.get(k) not in (0, None) for k in ("use_count", "view_count", "patch_count",
                                                     "last_used_at", "last_viewed_at", "last_patched_at")):
            raise ValueError(f"{n}: record has activity; refusing to rebase")
        if r.get("created_by") != "agent":
            raise ValueError(f"{n}: not adopted")
        r["created_at"] = clock.epoch.isoformat()
    skill_usage_module.save_usage(data)
    return data
