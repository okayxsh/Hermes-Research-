"""M3 Stage 1 — first_seen_at / anchor behaviour of Hermes 0.22.5 on a DISPOSABLE copy of the M2 clean library.

No source changes, no clock patching here: this stage observes NATIVE behaviour with injected `now` only.
To limit archive events, 45 of the 50 adopted skills are pinned during timing passes; 5 stay unpinned.
"""
import json, os, time, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import m3_common as C
from m3_common import record, RESULTS  # noqa: F401  (runner reads RESULTS)

FP_BEFORE = C.m2_clean_fingerprint()
SLUGS = C.copy_m2_library()

import tools.skill_usage as su        # noqa: E402
import agent.curator as cur           # noqa: E402

UTC = timezone.utc
TEST5 = SLUGS[:5]
PINNED45 = SLUGS[5:]


def rec(name):
    return su.get_record(name)


def parse(ts):
    return su._parse_iso_timestamp(ts)


class Stage1(unittest.TestCase):
    maxDiff = None

    def chk(self, tid, title, inp, expected, observed, note=""):
        v = record(tid, title, inp, expected, observed, note)
        self.assertEqual(expected, observed, f"{tid} {title}")

    @classmethod
    def setUpClass(cls):
        cls.created = {s: parse(rec(s)["created_at"]) for s in SLUGS}
        cls.defaults = (cur.get_stale_after_days(), cur.get_archive_after_days())

    def test_S1_01_initial_state(self):
        recs = {s: rec(s) for s in SLUGS}
        self.chk("S1-01", "before any curator pass: first_seen_at is null on all 50 adopted records; created_at = real "
                 "adoption time; native defaults stale=14d archive=30d",
                 "disposable copy of results/m2/run-A-1",
                 {"first_seen_null": 50, "created_at_real_2026_11_14": 50, "defaults": [14, 30]},
                 {"first_seen_null": sum(r.get("first_seen_at") is None for r in recs.values()),
                  "created_at_real_2026_11_14": sum(parse(r["created_at"]).date().isoformat() == "2026-11-14" for r in recs.values()),
                  "defaults": list(self.defaults)})

    def test_S1_02_pass_with_virtual_now_does_not_touch_anchor(self):
        for s in PINNED45:
            su.set_pinned(s, True)
            time.sleep(0.02)
        before = {s: dict(rec(s)) for s in TEST5}
        virt = datetime(2026, 1, 1, tzinfo=UTC)          # synthetic epoch (BEFORE the real adoption time)
        c = cur.apply_automatic_transitions(now=virt)
        after = {s: rec(s) for s in TEST5}
        self.chk("S1-02", "a native pass with an injected virtual now (2026-01-01) leaves first_seen_at null and created_at "
                 "unchanged for adopted (non-bundled) skills; nothing seeded", "apply_automatic_transitions(now=2026-01-01Z)",
                 {"seeded": 0, "first_seen_still_null": 5, "created_at_unchanged": 5, "states": ["active"] * 5},
                 {"seeded": c["seeded"], "first_seen_still_null": sum(a.get("first_seen_at") is None for a in after.values()),
                  "created_at_unchanged": sum(after[s]["created_at"] == before[s]["created_at"] for s in TEST5),
                  "states": [after[s]["state"] for s in TEST5]},
                 note=f"counts={c}; virtual now precedes real adoption, so every anchor lies in the 'future'")

    def test_S1_03_fallback_anchor_is_created_at(self):
        # Use each skill's OWN real created_at as the reference (anchor = created_at for never-active skills)
        s0, s1, s2 = TEST5[0], TEST5[1], TEST5[2]
        S, A = self.defaults
        results = {}
        for s, offset, label in ((s0, timedelta(days=S) - timedelta(seconds=1), "S-1s"),
                                 (s1, timedelta(days=S), "S"),
                                 (s2, timedelta(days=A), "A")):
            others = [x for x in TEST5 if x != s]
            for x in others:
                su.set_pinned(x, True)
            cur.apply_automatic_transitions(now=self.created[s] + offset)
            for x in others:
                su.set_pinned(x, False)
            results[label] = rec(s)["state"]
            time.sleep(0.05)
        self.chk("S1-03", "never-used adopted skills fall back to created_at (the real adoption time) as their inactivity "
                 "anchor: created+S-1s -> active (grace), created+S -> stale, created+A -> archived",
                 "per-skill now = its own created_at + offset", {"S-1s": "active", "S": "stale", "A": "archived"}, results)

    def test_S1_04_first_seen_at_is_ignored_by_the_decision(self):
        s = TEST5[3]
        data = su.load_usage()
        fake_first_seen = (self.created[s] + timedelta(days=100)).isoformat()
        data[s]["first_seen_at"] = fake_first_seen       # synthetic input: does the decision read it?
        su.save_usage(data)
        for x in TEST5:
            if x != s:
                su.set_pinned(x, True)
        cur.apply_automatic_transitions(now=self.created[s] + timedelta(days=self.defaults[1]))
        r = rec(s)
        self.chk("S1-04", "a first_seen_at value does NOT enter the inactivity anchor for adopted skills (decision uses "
                 "last activity, else created_at)", f"first_seen_at forced to created+100d; now = created+{self.defaults[1]}d",
                 {"state": "archived", "first_seen_at_preserved": True},
                 {"state": r["state"], "first_seen_at_preserved": r.get("first_seen_at") == fake_first_seen})

    def test_S1_05_bundled_reanchor_uses_real_clock_once(self):
        name = "fx-bundled"
        C.make_fixture(name)
        (C.SKILLS / ".bundled_manifest").write_text(f"{name}:0000\n", encoding="utf-8")
        cfg = C.HOME / "config.yaml"
        cfg.write_text("curator:\n  prune_builtins: true\n", encoding="utf-8")
        t = time.time_ns() + 1_000_000
        os.utime(cfg, ns=(t, t))
        data = su.load_usage()
        old_created = "2025-06-01T00:00:00+00:00"
        data[name] = {**su._empty_record(), "created_at": old_created}    # bundled record without activity/first_seen
        su.save_usage(data)
        for s in SLUGS:
            su.set_pinned(s, True)
        virt = datetime(2026, 1, 1, tzinfo=UTC)
        real_before = datetime.now(UTC)
        c1 = cur.apply_automatic_transitions(now=virt)
        r1 = rec(name)
        c2 = cur.apply_automatic_transitions(now=virt + timedelta(days=5))
        r2 = rec(name)
        fs = parse(r1.get("first_seen_at"))
        self.chk("S1-05", "BUNDLED never-used skills are re-anchored once: first_seen_at AND created_at are overwritten with "
                 "REAL UTC (not the injected now); a later pass leaves the anchor alone",
                 "bundled fixture, created_at 2025-06-01, prune_builtins true, now = 2026-01-01Z then +5d",
                 {"first_pass_seeded": 1, "first_seen_is_real_now": True, "first_seen_is_virtual_now": False,
                  "created_at_overwritten_to_first_seen": True, "second_pass_seeded": 0, "anchor_unchanged_by_second_pass": True},
                 {"first_pass_seeded": c1["seeded"],
                  "first_seen_is_real_now": fs is not None and abs((fs - real_before).total_seconds()) < 120,
                  "first_seen_is_virtual_now": fs == virt,
                  "created_at_overwritten_to_first_seen": r1["created_at"] == r1.get("first_seen_at"),
                  "second_pass_seeded": c2["seeded"],
                  "anchor_unchanged_by_second_pass": (r2["created_at"], r2.get("first_seen_at")) == (r1["created_at"], r1.get("first_seen_at"))},
                 note=f"first_seen_at={r1.get('first_seen_at')}; real clock at pass ~{real_before.isoformat()}")
        cfg.unlink()
        C.remove(C.SKILLS / ".bundled_manifest")

    def test_S1_06_repeated_passes_do_not_move_adopted_anchors(self):
        s = TEST5[4]
        su.set_pinned(s, False)          # S1-05 pinned everything; this skill must be evaluated
        before = rec(s)
        for x in TEST5:
            if x != s:
                su.set_pinned(x, True)
        for d in (1, 3, 7, 13):
            cur.apply_automatic_transitions(now=self.created[s] + timedelta(days=d))
        after = rec(s)
        self.chk("S1-07", "several passes inside the grace window never rewrite created_at or first_seen_at of an adopted skill",
                 "4 passes at created+1/3/7/13d", {"created_at_same": True, "first_seen_null": True, "state": "active"},
                 {"created_at_same": after["created_at"] == before["created_at"],
                  "first_seen_null": after.get("first_seen_at") is None, "state": after["state"]})

    def test_S1_99_m2_library_untouched(self):
        self.chk("S1-99", "the clean M2 adopted library was not modified by this stage", "fingerprint before/after",
                 {"unchanged": True}, {"unchanged": C.m2_clean_fingerprint() == FP_BEFORE})
