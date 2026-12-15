"""M3 Stage 6 — the 50 adopted RQ1 skills (M2) under virtual time, on a DISPOSABLE copy only.

Compares two initialisation routes:
  (a) rebase: rewrite created_at from the real adoption time to the epoch (one synthetic field; refuses if any
      activity exists) — workload.virtual_clock.rebase_adopted_library
  (b) native re-adoption: drop the records (= M2's pre-adoption state) and call native adopt_skill for all 50
      while the virtual clock is bound, so Hermes itself stamps created_at = epoch.
Then: half the skills are viewed at day 20 (disposable copy only), a pass at epoch+30d archives the never-used
half, and native discovery is checked. The clean M2 library is fingerprinted before and after.
"""
import hashlib, json, time, unittest
from datetime import timedelta

import m3_common as C
from m3_common import record, RESULTS  # noqa: F401

FP_BEFORE = C.m2_clean_fingerprint()
SLUGS = C.copy_m2_library()

import tools.skill_usage as su                      # noqa: E402
import tools.skills_tool as st                      # noqa: E402
import agent.curator as cur                         # noqa: E402
from workload.virtual_clock import (VirtualClock, bind_native_clock, evaluate, rebase_adopted_library,  # noqa: E402
                                    EPOCH, ZERO_ACTIVITY)

DAY = timedelta(days=1)


def usage_bytes():
    return su._usage_file().read_bytes()


def readopt_under_clock(clock):
    su.save_usage({})                                   # = M2 pre-adoption state (records absent)
    with bind_native_clock(clock, su):
        for s in SLUGS:
            ok, _ = su.adopt_skill(s)
            assert ok, s
            time.sleep(0.02)


def restore_tree():
    for a in su.list_archived_skill_names():
        if not (C.SKILLS / a).exists():
            C.inside(C.SKILLS / ".archive" / a).rename(C.inside(C.SKILLS / a))


class Stage6(unittest.TestCase):
    maxDiff = None

    def chk(self, tid, title, inp, expected, observed, note=""):
        record(tid, title, inp, expected, observed, note)
        self.assertEqual(expected, observed, f"{tid} {title}")

    def test_L1_rebase_route(self):
        clock = VirtualClock()
        before = su.load_usage()
        rebase_adopted_library(su, SLUGS, clock)
        after = su.load_usage()
        changed_fields = sorted({k for s in SLUGS for k in after[s] if after[s][k] != before[s].get(k)})
        self.chk("L1", "rebase route: only created_at changes (real adoption time -> epoch); zero activity everywhere",
                 "rebase_adopted_library(50 records)",
                 {"changed_fields": ["created_at"], "created_at_epoch": 50, "zero_activity": 50},
                 {"changed_fields": changed_fields,
                  "created_at_epoch": sum(after[s]["created_at"] == EPOCH.isoformat() for s in SLUGS),
                  "zero_activity": sum(all(after[s].get(k) == v for k, v in ZERO_ACTIVITY.items()) for s in SLUGS)})

    def test_L2_native_readoption_route_is_reproducible(self):
        c1 = VirtualClock()
        readopt_under_clock(c1)
        b1 = usage_bytes()
        recs = su.load_usage()
        c2 = VirtualClock()
        readopt_under_clock(c2)
        b2 = usage_bytes()
        self.chk("L2", "native re-adoption under the bound clock creates 50 clean records stamped at the epoch by Hermes "
                 "itself, and repeating it gives a byte-identical .usage.json", "drop records; adopt_skill x50 (twice)",
                 {"records": 50, "created_by_agent": 50, "created_at_epoch": 50, "zero_activity": 50,
                  "first_seen_null": 50, "byte_identical_repeat": True},
                 {"records": len(recs), "created_by_agent": sum(r["created_by"] == "agent" for r in recs.values()),
                  "created_at_epoch": sum(r["created_at"] == EPOCH.isoformat() for r in recs.values()),
                  "zero_activity": sum(all(r.get(k) == v for k, v in ZERO_ACTIVITY.items()) for r in recs.values()),
                  "first_seen_null": sum(r.get("first_seen_at") is None for r in recs.values()),
                  "byte_identical_repeat": b1 == b2},
                 note=f".usage.json sha256 = {hashlib.sha256(b1).hexdigest()}")
        (C.OUT / "virtual-start-usage.json").write_bytes(b1)

    def test_L3_discovery_after_virtual_archival(self):
        clock = VirtualClock()
        readopt_under_clock(clock)
        keep = SLUGS[::2]                                   # 25 skills used at day 20
        drop = SLUGS[1::2]                                  # 25 never used
        with bind_native_clock(clock, su):
            clock.set(EPOCH + 20 * DAY)
            for i, s in enumerate(keep):
                st._skill_view_with_bump({"name": s}, task_id=f"l3-{i}")
                time.sleep(0.02)
            clock.set(EPOCH + 30 * DAY)
            counts = evaluate(cur, clock)
        listed = {s["name"] for s in json.loads(st.skills_list()).get("skills", [])}
        viewable_kept = sum(bool(json.loads(st._skill_view_with_bump({"name": s}, task_id="l3-chk")).get("success"))
                            for s in keep[:5])
        viewable_dropped = sum(bool(json.loads(st._skill_view_with_bump({"name": s}, task_id="l3-chk2")).get("success"))
                               for s in drop[:5])
        self.chk("L3", "at virtual day 30 the 25 never-used skills are archived and vanish from native discovery; the 25 "
                 "used on day 20 stay listed and viewable", "re-adopt at epoch; view 25 at day 20; pass at day 30",
                 {"archived": 25, "listed_kept": 25, "listed_dropped": 0, "viewable_kept_sample": 5,
                  "viewable_dropped_sample": 0},
                 {"archived": counts["archived"], "listed_kept": len(listed & set(keep)),
                  "listed_dropped": len(listed & set(drop)), "viewable_kept_sample": viewable_kept,
                  "viewable_dropped_sample": viewable_dropped})
        restore_tree()

    def test_L9_m2_clean_library_unchanged(self):
        self.chk("L9", "the clean M2 adopted library (results/m2/run-A-1/home) is unchanged", "fingerprint before/after",
                 {"unchanged": True}, {"unchanged": C.m2_clean_fingerprint() == FP_BEFORE})
