"""M3 Stage 3 — native boundary & eligibility verification of Hermes 0.22.5 under the VIRTUAL clock.

All activity is produced by NATIVE calls (skill_view handler, bump_use, bump_patch, adopt_skill, set_pinned,
restore_skill) while tools.skill_usage._now_iso is bound to the virtual clock; every curator pass uses
apply_automatic_transitions(now=virtual). Thresholds are the native 0.22.5 defaults (no config.yaml).
"""
import json, os, time, unittest
from datetime import timedelta

import m3_common as C
from m3_common import record, RESULTS  # noqa: F401

import tools.skill_usage as su                      # noqa: E402
import tools.skills_tool as st                      # noqa: E402
import agent.curator as cur                         # noqa: E402
from workload.virtual_clock import VirtualClock, bind_native_clock, evaluate, initialise_records, EPOCH  # noqa: E402

DAY = timedelta(days=1)
SEC = timedelta(seconds=1)
NAMES = ["fx-a", "fx-b", "fx-c", "fx-d", "fx-e", "fx-f"]
_task = [0]


def setUpModule():
    C.SKILLS.mkdir(parents=True, exist_ok=True)
    for n in NAMES + ["fx-cron", "fx-adopt"]:
        C.make_fixture(n)
    import cron.jobs as cj
    cj.create_job(prompt="M3 fixture job (never runs)", schedule="1d", skills=["fx-cron"], paused=True,
                  paused_reason="M3 cron-protection fixture")


def view(n):
    _task[0] += 1
    return json.loads(st._skill_view_with_bump({"name": n}, task_id=f"s3-{_task[0]}"))


def state(n):
    return su.get_record(n)["state"]


def restore_all():
    for a in su.list_archived_skill_names():
        dest = C.SKILLS / a
        if not dest.exists():
            C.inside(C.SKILLS / ".archive" / a).rename(C.inside(dest))
        else:
            C.remove(C.SKILLS / ".archive" / a)


class Stage3(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        time.sleep(0.1)
        restore_all()
        self.S, self.A = cur.get_stale_after_days(), cur.get_archive_after_days()
        self.clock = VirtualClock()
        initialise_records(su, {n: True for n in NAMES + ["fx-cron"]}, self.clock)

    def chk(self, tid, title, inp, expected, observed, note=""):
        record(tid, title, inp, expected, observed, note)
        self.assertEqual(expected, observed, f"{tid} {title}")

    def passes(self, n, base, offsets):
        """Evaluate at base+offset for each offset (ascending); return the state after each pass."""
        out = []
        for off in offsets:
            self.clock.set(base + off)
            evaluate(cur, self.clock)
            out.append(state(n))
        return out

    def test_B01_never_viewed(self):
        S, A = self.S * DAY, self.A * DAY
        with bind_native_clock(self.clock, su):
            got = self.passes("fx-a", EPOCH, [S - SEC, S, S + SEC, A - SEC, A, A + 10 * DAY])
        self.chk("B01", "never-viewed adopted skill (anchor = created_at = epoch): S-1s active (grace), S stale, S+1s stale, "
                 "A-1s stale, A archived, A+10d archived", "no activity; passes at epoch+offset",
                 ["active", "stale", "stale", "stale", "archived", "archived"], got)

    def test_B02_recently_viewed(self):
        S = self.S * DAY
        with bind_native_clock(self.clock, su):
            t = EPOCH + 40 * DAY
            self.clock.set(t)
            view("fx-a")
            got = self.passes("fx-a", t, [DAY, S - SEC])
        self.chk("B02", "a skill viewed recently stays active until S", "view at day 40; passes at +1d, +S-1s",
                 ["active", "active"], got)

    def test_B03_frequent_then_inactive_vs_rare_recent(self):
        S, A = self.S * DAY, self.A * DAY
        with bind_native_clock(self.clock, su):
            for d in range(20):                           # fx-a: 20 views on days 0..19, then silence
                self.clock.set(EPOCH + d * DAY)
                view("fx-a")
            self.clock.set(EPOCH + 50 * DAY)              # fx-b: a single view on day 50
            view("fx-b")
            last_a = EPOCH + 19 * DAY
            self.clock.set(EPOCH + 51 * DAY)
            evaluate(cur, self.clock)
            got = {"fx-a_at_day51": state("fx-a"), "fx-b_at_day51": state("fx-b"),
                   "fx-a_views": su.get_record("fx-a")["view_count"], "fx-b_views": su.get_record("fx-b")["view_count"]}
        self.chk("B03", "frequently viewed but recently inactive (20 views, last day 19) is ARCHIVED at day 51 "
                 "(idle 32d >= 30d); rarely viewed but recently active (1 view, day 50) stays ACTIVE",
                 "fx-a 20 views days 0-19; fx-b 1 view day 50; pass at day 51",
                 {"fx-a_at_day51": "archived", "fx-b_at_day51": "active", "fx-a_views": 20, "fx-b_views": 1}, got,
                 note=f"fx-a idle = {(EPOCH + 51 * DAY - last_a).days}d")

    def test_B04_identical_last_activity_different_view_counts(self):
        S, A = self.S * DAY, self.A * DAY
        last = EPOCH + 10 * DAY
        with bind_native_clock(self.clock, su):
            for d in range(25):                           # fx-a: 25 views ending at `last`
                self.clock.set(EPOCH + timedelta(seconds=d * 3600))
                view("fx-a")
            for n in ("fx-a", "fx-b", "fx-c"):            # the SAME final timestamp for all three
                pass
            self.clock.set(EPOCH + 5 * DAY)
            view("fx-b")                                  # fx-b: 2 views total, last at `last`
            self.clock.set(last)
            view("fx-a"), view("fx-b"), view("fx-c")      # fx-c: exactly 1 view, at `last`
            counts = {n: su.get_record(n)["view_count"] for n in ("fx-a", "fx-b", "fx-c")}
            seq = {n: [] for n in ("fx-a", "fx-b", "fx-c")}
            for off in (S - SEC, S, A - SEC, A, A + 3 * DAY):
                self.clock.set(last + off)
                evaluate(cur, self.clock)
                for n in seq:
                    seq[n].append(state(n))
        self.chk("B04", "skills with DIFFERENT lifetime view counts but IDENTICAL last-activity time receive IDENTICAL "
                 "archival decisions at every pass", "view counts 26 / 2 / 1, all last viewed at day 10",
                 {"view_counts": {"fx-a": 26, "fx-b": 2, "fx-c": 1}, "identical_decisions": True,
                  "sequence": ["active", "stale", "stale", "archived", "archived"]},
                 {"view_counts": counts, "identical_decisions": seq["fx-a"] == seq["fx-b"] == seq["fx-c"],
                  "sequence": seq["fx-c"]})

    def test_B05_patched_only_skill(self):
        S, A = self.S * DAY, self.A * DAY
        t = EPOCH + 30 * DAY
        with bind_native_clock(self.clock, su):
            self.clock.set(t)
            su.bump_patch("fx-d")
            got = self.passes("fx-d", t, [S - SEC, S, A - SEC, A])
            uc = su.get_record("fx-d")["use_count"]
        self.chk("B05", "a patched-but-never-used skill anchors on last_patched_at; grace (use_count 0) holds until S",
                 "bump_patch at day 30; passes at +S-1s, +S, +A-1s, +A",
                 {"states": ["active", "stale", "stale", "archived"], "use_count": 0}, {"states": got, "use_count": uc})

    def test_B06_pinned_unmanaged_cron(self):
        A = self.A * DAY
        initialise_records(su, {"fx-a": True, "fx-b": False, "fx-cron": True, "fx-c": True}, self.clock)
        with bind_native_clock(self.clock, su):
            su.set_pinned("fx-a", True)
            self.clock.set(EPOCH + A + 100 * DAY)
            counts = evaluate(cur, self.clock)
        got = {n: [state(n), (C.SKILLS / n).exists()] for n in ("fx-a", "fx-b", "fx-cron", "fx-c")}
        self.chk("B06", "130 days idle: pinned, unmanaged and cron-referenced skills are untouched; a plain managed skill "
                 "is archived", "fx-a pinned, fx-b unmanaged, fx-cron cron-referenced, fx-c managed; pass at A+100d",
                 {"fx-a": ["active", True], "fx-b": ["active", True], "fx-cron": ["active", True], "fx-c": ["archived", False]},
                 got, note=f"counts={counts}")

    def test_B07_adopted_under_virtual_clock(self):
        data = su.load_usage()
        data.pop("fx-adopt", None)
        su.save_usage(data)
        with bind_native_clock(self.clock, su):
            self.clock.set(EPOCH + 2 * DAY)
            ok, _ = su.adopt_skill("fx-adopt")             # native adoption, stamped by the VIRTUAL clock
            r = su.get_record("fx-adopt")
            got = self.passes("fx-adopt", EPOCH + 2 * DAY, [self.S * DAY - SEC, self.S * DAY, self.A * DAY])
        self.chk("B07", "native adopt_skill under the bound virtual clock stamps created_at = virtual time (no rebasing "
                 "needed) and that anchor drives the transitions", "adopt at epoch+2d; passes at +S-1s, +S, +A",
                 {"adopt_ok": True, "created_at": (EPOCH + 2 * DAY).isoformat(), "use_count": 0,
                  "states": ["active", "stale", "archived"]},
                 {"adopt_ok": ok, "created_at": r["created_at"], "use_count": r["use_count"], "states": got})

    def test_B08_archived_then_restored(self):
        A = self.A * DAY
        with bind_native_clock(self.clock, su):
            self.clock.set(EPOCH + DAY)
            view("fx-e")
            self.clock.set(EPOCH + DAY + A)
            evaluate(cur, self.clock)
            archived = (state("fx-e"), (C.SKILLS / "fx-e").exists(), bool(view("fx-e").get("success")))
            self.clock.set(EPOCH + DAY + A + DAY)
            ok, _ = su.restore_skill("fx-e")
            after_restore = (state("fx-e"), (C.SKILLS / "fx-e").exists(), su.get_record("fx-e")["archived_at"])
            self.clock.set(EPOCH + DAY + A + 2 * DAY)
            evaluate(cur, self.clock)
            rearchived = state("fx-e")
            # restore again, then USE it: it should survive the next pass
            self.clock.set(EPOCH + DAY + A + 3 * DAY)
            su.restore_skill("fx-e")
            view("fx-e")
            self.clock.set(EPOCH + DAY + A + 4 * DAY)
            evaluate(cur, self.clock)
            used_after_restore = state("fx-e")
            archived_at_virtual = su.get_record("fx-e").get("archived_at")
        self.chk("B08", "archived skills leave the live tree and cannot be viewed; restore returns them ACTIVE with the OLD "
                 "clock, so the next pass re-archives them; a restored skill that is used again survives",
                 "view day 1; pass at day 1+A; restore; pass; restore+view; pass",
                 {"archived": ["archived", False, False], "restore_ok": True, "after_restore": ["active", True, None],
                  "rearchived": "archived", "used_after_restore": "active"},
                 {"archived": list(archived), "restore_ok": ok, "after_restore": list(after_restore),
                  "rearchived": rearchived, "used_after_restore": used_after_restore},
                 note=f"archived_at under bound clock = {archived_at_virtual}")

    def test_B09_bookkeeping_archived_at_is_virtual_when_bound(self):
        A = self.A * DAY
        with bind_native_clock(self.clock, su):
            self.clock.set(EPOCH + A)
            evaluate(cur, self.clock)                       # fx-a never used -> archived at epoch+A
            at = su.get_record("fx-a")["archived_at"]
        self.chk("B09", "with the clock bound, even the bookkeeping archived_at is stamped in virtual time",
                 "pass at epoch+A", {"archived_at": (EPOCH + A).isoformat()}, {"archived_at": at})
