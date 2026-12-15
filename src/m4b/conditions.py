"""Skill-library conditions restored into ONE fixed, model-visible Hermes home path (engineering fixtures only).

Conditions (M4B engineering fixtures, NOT experimental conditions):
  full      - all 50 adopted RQ1 skills live
  masked    - one selected skill absent from the live tree (moved to a parking dir outside the skills tree)
  archived  - that skill archived by NATIVE Hermes (tools.skill_usage.archive_skill under the virtual clock)
Each condition has a FROZEN state captured once: the live-tree layout + exact .usage.json bytes. Before every
episode, `restore(condition)` moves skill dirs into the required layout (renames only, no copies) and rewrites
.usage.json from the frozen bytes, then verifies the condition fingerprint. The home PATH never changes, so
model-visible paths are identical across conditions; only the underlying state is reset.
"""
from __future__ import annotations

import hashlib, json, time
from pathlib import Path

from m4b.eventlog import atomic_write_bytes


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class ConditionManager:
    def __init__(self, home: Path, parking: Path, slugs: list, skill_usage, clock_cls, bind_clock, epoch):
        self.home, self.skills, self.parking = home, home / "skills", parking
        self.archive = self.skills / ".archive"
        self.slugs, self.su = sorted(slugs), skill_usage
        self.clock_cls, self.bind_clock, self.epoch = clock_cls, bind_clock, epoch
        self.frozen: dict = {}

    # ---------- layout helpers (renames inside the fixed home only) ----------
    def _where(self, slug):
        for base, tag in ((self.skills, "live"), (self.archive, "archived"), (self.parking, "parked")):
            if (base / slug / "SKILL.md").exists():
                return tag
        return None

    def _move(self, slug, to):
        src = {"live": self.skills, "archived": self.archive, "parked": self.parking}[self._where(slug)] / slug
        dst = {"live": self.skills, "archived": self.archive, "parked": self.parking}[to] / slug
        if src != dst:
            dst.parent.mkdir(parents=True, exist_ok=True)
            src.rename(dst)

    def layout(self) -> dict:
        return {s: self._where(s) for s in self.slugs}

    def fingerprint(self) -> str:
        """Hash of (slug, location, SKILL.md sha) for all slugs + .usage.json bytes."""
        h = hashlib.sha256()
        for s in self.slugs:
            loc = self._where(s)
            base = {"live": self.skills, "archived": self.archive, "parked": self.parking}[loc]
            h.update(f"{s}:{loc}:{_sha((base / s / 'SKILL.md').read_bytes())}\n".encode())
        h.update(self.su._usage_file().read_bytes())
        return h.hexdigest()

    # ---------- building frozen conditions ----------
    def build(self, selected: str) -> dict:
        """Create the three frozen conditions. Starts from native re-adoption of all slugs at the virtual epoch."""
        for s in self.slugs:
            self._move(s, "live")
        self.su.save_usage({})
        clock = self.clock_cls()
        with self.bind_clock(clock, self.su):
            for s in self.slugs:
                ok, _ = self.su.adopt_skill(s)
                if not ok:
                    raise RuntimeError(f"adopt failed: {s}")
                time.sleep(0.01)
        full_usage = self.su._usage_file().read_bytes()
        self.frozen["full"] = {"layout": self.layout(), "usage": full_usage}
        # masked: selected skill parked (records untouched: the skill simply is not installed in the live tree)
        self.frozen["masked"] = {"layout": {**self.layout(), selected: "parked"}, "usage": full_usage}
        # archived: NATIVE archival of the selected skill, at the virtual epoch
        with self.bind_clock(clock, self.su):
            ok, msg = self.su.archive_skill(selected)
        if not ok:
            raise RuntimeError(f"native archive failed: {msg}")
        self.frozen["archived"] = {"layout": self.layout(), "usage": self.su._usage_file().read_bytes()}
        for name in self.frozen:
            self.restore(name)
            self.frozen[name]["fingerprint"] = self.fingerprint()
        return {n: {"fingerprint": f["fingerprint"], "usage_sha256": _sha(f["usage"]),
                    "selected_location": f["layout"][selected]} for n, f in self.frozen.items()}

    def restore(self, name: str) -> str:
        f = self.frozen[name]
        for s, loc in f["layout"].items():
            self._move(s, loc)
        atomic_write_bytes(self.su._usage_file(), f["usage"])
        fp = self.fingerprint()
        if "fingerprint" in f and fp != f["fingerprint"]:
            raise RuntimeError(f"condition {name} restore mismatch")
        return fp
