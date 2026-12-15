"""M1 native curator behaviour tests (stdlib unittest; real Hermes code, no model, no network).

Run ONLY through scripts/m1/run_native_tests.py, which pins the Hermes source on sys.path, creates a
fresh isolated HERMES_HOME inside the RQ2 workspace and records every check to results.jsonl.

Time control: native ``apply_automatic_transitions(now=...)`` / ``should_run_now(now=...)`` where the
code accepts it; elsewhere usage records are written in Hermes's own on-disk format with chosen
timestamps. Vendor source is never modified or monkeypatched, except one sentinel ``run_agent``
module (T43) that records whether a model fork would have been started.

Each check records: id, title, input, expected, observed, verdict (PASS/FAIL/OBSERVED/UNVERIFIED).
OBSERVED = behaviour recorded where no version-specific expectation was asserted.
"""
import json, os, shutil, sys, time, types, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

LABEL = os.environ["RQ2_M1_LABEL"]               # "0.21.2" | "0.22.5"
OUT = Path(os.environ["RQ2_M1_OUT"])
HOME = Path(os.environ["HERMES_HOME"])
SKILLS = HOME / "skills"
RESULTS = []
NOW = datetime(2026, 11, 1, 12, 0, 0, tzinfo=timezone.utc)     # injected "virtual now" for transitions

# Version-specific expectations. Values for 0.22.5 come from source reading (Phase-1 audit); where no
# expectation is known, the check is recorded as OBSERVED.
EXPECT = {
    "0.21.2": {"stale": 30, "archive": 90, "interval": 168, "min_idle": 2.0, "consolidate": False,
               "enabled": True, "prune_builtins": True, "zero_threshold": 0},
    "0.22.5": {"stale": 14, "archive": 30, "prune_builtins": False, "consolidate": False, "enabled": True,
               "zero_threshold": 14},
}[LABEL]

FIXTURES = ["fx-alpha", "fx-beta", "fx-gamma", "fx-delta", "fx-epsilon", "fx-zeta"]


def fixture_text(name: str) -> str:
    return (f"---\nname: {name}\ndescription: M1 synthetic fixture {name}.\n---\n"
            f"# {name}\n\nSynthetic fixture skill for native curator verification. No research content.\n")


def iso(dt: datetime) -> str:
    return dt.isoformat()


def ago(days: float = 0, seconds: float = 0) -> str:
    return iso(NOW - timedelta(days=days, seconds=seconds))


def _inside(p: Path) -> Path:
    rp = p.resolve()
    rp.relative_to(HOME.resolve())        # raises if a helper ever targets a path outside the test home
    return rp


# ---------------- lazily imported Hermes modules ----------------
import tools.skill_usage as su                      # noqa: E402
import tools.skills_tool as st                      # noqa: E402
import tools.skills_tool_dedup as dedup             # noqa: E402
import agent.curator as cur                         # noqa: E402
from tools import skill_provenance as prov          # noqa: E402


def usage_file() -> Path:
    return su._usage_file()


def write_usage(data: dict) -> None:
    p = _inside(usage_file())
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")


def clear_usage() -> None:
    p = _inside(usage_file())
    if p.exists():
        p.unlink()


def rec(**kw) -> dict:
    r = su._empty_record()
    r.update(kw)
    return r


def config(text: str = "") -> None:
    p = _inside(HOME / "config.yaml")
    if text:
        p.write_text(text, encoding="utf-8")
        t = time.time_ns() + 1_000_000
        os.utime(p, ns=(t, t))             # guarantee a new mtime so Hermes's config cache invalidates
    elif p.exists():
        p.unlink()


def restore_archived() -> None:
    """Move any archived fixture dirs back to the live tree (plain rename; test cleanup only)."""
    arch = SKILLS / ".archive"
    if arch.exists():
        for d in list(arch.iterdir()):
            if d.is_dir():
                base = d.name.split("-2026")[0] if d.name.count("-") > 1 and d.name[-14:].isdigit() else d.name
                dest = _inside(SKILLS / base)
                if not dest.exists():
                    _inside(d).rename(dest)
                else:
                    shutil.rmtree(_inside(d))


def rewrite_fixture(name: str) -> None:
    d = _inside(SKILLS / name)
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(fixture_text(name), encoding="utf-8")


def remove_path(p: Path) -> None:
    p = _inside(p)
    if p.is_dir():
        shutil.rmtree(p)
    elif p.exists():
        p.unlink()


def state_of(name: str) -> dict:
    return su.get_record(name)


class Base(unittest.TestCase):
    maxDiff = None

    def check(self, tid, title, inp, expected, observed, note=""):
        ok = expected == observed
        RESULTS.append({"id": tid, "version": LABEL, "title": title, "input": inp, "expected": expected,
                        "observed": observed, "verdict": "PASS" if ok else "FAIL", "note": note})
        self.assertEqual(expected, observed, f"{tid} {title}")

    def observe(self, tid, title, inp, observed, note=""):
        RESULTS.append({"id": tid, "version": LABEL, "title": title, "input": inp, "expected": None,
                        "observed": observed, "verdict": "OBSERVED", "note": note})

    def unverified(self, tid, title, reason):
        RESULTS.append({"id": tid, "version": LABEL, "title": title, "input": None, "expected": None,
                        "observed": None, "verdict": "UNVERIFIED", "note": reason})
        self.skipTest(reason)

    def setUp(self):
        time.sleep(0.05)                    # gentle pacing between tests (low disk pressure)
        config("")
        clear_usage()
        restore_archived()
        dedup.reset_skill_view_dedup()


def setUpModule():
    assert "rq2-workspace" in str(HOME.resolve()), "HERMES_HOME must be inside the RQ2 workspace"
    assert su._skills_dir().resolve() == SKILLS.resolve(), "Hermes skills dir must resolve inside test home"
    SKILLS.mkdir(parents=True, exist_ok=True)
    for n in FIXTURES:
        rewrite_fixture(n)


# =====================================================================================
class T0_Telemetry(Base):
    def test_T01_skills_list_does_not_touch_telemetry(self):
        before = usage_file().exists()
        out = json.loads(st.skills_list())
        names = sorted(s["name"] for s in out.get("skills", []))
        self.check("T01", "skills_list leaves .usage.json untouched and lists fixtures", "skills_list()",
                   {"usage_file_created": False, "fixtures_listed": True},
                   {"usage_file_created": (not before) and usage_file().exists(),
                    "fixtures_listed": all(n in names for n in FIXTURES)})

    def test_T02_skill_view_bumps_view_and_use(self):
        r = json.loads(st._skill_view_with_bump({"name": "fx-alpha"}, task_id="task-A"))
        s = state_of("fx-alpha")
        self.check("T02", "skill_view (registered handler) bumps view_count AND use_count", "view fx-alpha task-A",
                   {"success": True, "view_count": 1, "use_count": 1, "last_viewed_at_set": True,
                    "last_used_at_set": True, "created_by": None},
                   {"success": r.get("success"), "view_count": s["view_count"], "use_count": s["use_count"],
                    "last_viewed_at_set": bool(s["last_viewed_at"]), "last_used_at_set": bool(s["last_used_at"]),
                    "created_by": s["created_by"]},
                   note="telemetry is recorded for unmanaged skills too (created_by stays None)")

    def test_T03_repeat_view_same_task_is_deduped(self):
        st._skill_view_with_bump({"name": "fx-alpha"}, task_id="task-A")
        r2 = json.loads(st._skill_view_with_bump({"name": "fx-alpha"}, task_id="task-A"))
        s = state_of("fx-alpha")
        self.check("T03", "repeat view in same task returns dedup stub and does not bump", "2x view task-A",
                   {"second_is_dedup": True, "view_count": 1, "use_count": 1},
                   {"second_is_dedup": bool(r2.get("dedup")), "view_count": s["view_count"], "use_count": s["use_count"]})

    def test_T04_dedup_reset_allows_bump(self):
        st._skill_view_with_bump({"name": "fx-alpha"}, task_id="task-A")
        dedup.reset_skill_view_dedup("task-A")          # what context compression calls
        st._skill_view_with_bump({"name": "fx-alpha"}, task_id="task-A")
        s = state_of("fx-alpha")
        self.check("T04", "after reset_skill_view_dedup (compression), a repeat view bumps again",
                   "view, reset, view (task-A)", {"view_count": 2, "use_count": 2},
                   {"view_count": s["view_count"], "use_count": s["use_count"]})

    def test_T05_different_task_bumps(self):
        st._skill_view_with_bump({"name": "fx-alpha"}, task_id="task-A")
        st._skill_view_with_bump({"name": "fx-alpha"}, task_id="task-B")
        s = state_of("fx-alpha")
        self.check("T05", "views in different tasks each bump", "view task-A, view task-B",
                   {"view_count": 2, "use_count": 2}, {"view_count": s["view_count"], "use_count": s["use_count"]})

    def test_T06_no_task_id_never_deduped(self):
        st._skill_view_with_bump({"name": "fx-alpha"})
        st._skill_view_with_bump({"name": "fx-alpha"})
        s = state_of("fx-alpha")
        self.check("T06", "views without task_id are never deduped", "2x view, no task_id",
                   {"view_count": 2, "use_count": 2}, {"view_count": s["view_count"], "use_count": s["use_count"]})

    def test_T07_changed_file_defeats_dedup(self):
        st._skill_view_with_bump({"name": "fx-beta"}, task_id="task-C")
        p = _inside(SKILLS / "fx-beta" / "SKILL.md")
        p.write_text(fixture_text("fx-beta") + "\nExtra line changes size.\n", encoding="utf-8")
        try:
            st._skill_view_with_bump({"name": "fx-beta"}, task_id="task-C")
            s = state_of("fx-beta")
        finally:
            rewrite_fixture("fx-beta")
        self.check("T07", "a modified skill file is re-served and re-counted in the same task",
                   "view, edit file, view (task-C)", {"view_count": 2, "use_count": 2},
                   {"view_count": s["view_count"], "use_count": s["use_count"]})

    def test_T08_failed_view_records_nothing(self):
        r = json.loads(st._skill_view_with_bump({"name": "fx-missing"}, task_id="task-D"))
        self.check("T08", "viewing a non-existent skill fails and writes no record", "view fx-missing",
                   {"success": False, "record_written": False},
                   {"success": bool(r.get("success")), "record_written": "fx-missing" in su.load_usage()})


# =====================================================================================
class T1_Provenance(Base):
    def test_T10_copied_skill_is_unmanaged(self):
        self.check("T10", "skills copied into skills/ (no record) are unmanaged and invisible to the curator",
                   "6 fixture dirs, empty .usage.json",
                   {"managed": [], "unmanaged_includes_fixtures": True, "curated_report": []},
                   {"managed": su.list_agent_created_skill_names(),
                    "unmanaged_includes_fixtures": all(n in su.list_unmanaged_skill_names() for n in FIXTURES),
                    "curated_report": [r["name"] for r in su.curated_report()]})

    def test_T11_foreground_create_is_unmanaged(self):
        from tools.skill_manager_tool import skill_manage
        content = ("---\nname: fx-made-fg\ndescription: M1 fixture made by skill_manage.\n---\n"
                   "# fx-made-fg\n\nBody line for patch test.\n")
        if (SKILLS / "fx-made-fg").exists():
            remove_path(SKILLS / "fx-made-fg")
        r = json.loads(skill_manage(action="create", name="fx-made-fg", content=content))
        s = state_of("fx-made-fg")
        self.check("T11", "foreground skill_manage create succeeds and the skill is NOT curator-managed",
                   "skill_manage create (foreground origin)", {"success": True, "managed": False},
                   {"success": bool(r.get("success")), "managed": su.is_curator_managed("fx-made-fg")},
                   note=str(r.get("error", ""))[:200])
        self.observe("T11o", "created_by label written for a foreground create", "skill_manage create (foreground)",
                     {"created_by": s["created_by"]}, note="0.21.2 source: None; any non-'agent' value is unmanaged")

    def test_T12_background_review_create_is_managed(self):
        from tools.skill_manager_tool import skill_manage
        content = ("---\nname: fx-made-bg\ndescription: M1 fixture made in review context.\n---\n"
                   "# fx-made-bg\n\nBody.\n")
        if (SKILLS / "fx-made-bg").exists():
            remove_path(SKILLS / "fx-made-bg")
        tok = prov.set_current_write_origin(prov.BACKGROUND_REVIEW)
        try:
            r = json.loads(skill_manage(action="create", name="fx-made-bg", content=content))
        finally:
            prov.reset_current_write_origin(tok)
        s = state_of("fx-made-bg")
        self.check("T12", "create inside background-review origin records created_by=agent (managed)",
                   "skill_manage create with write origin=background_review",
                   {"success": True, "created_by": "agent", "managed": True},
                   {"success": bool(r.get("success")), "created_by": s["created_by"],
                    "managed": su.is_curator_managed("fx-made-bg")}, note=str(r.get("error", ""))[:200])

    def test_T13_patch_bumps_patch_counters(self):
        from tools.skill_manager_tool import skill_manage
        if not (SKILLS / "fx-made-fg").exists():
            self.test_T11_foreground_create_is_unmanaged()
            clear_usage()
        r = json.loads(skill_manage(action="patch", name="fx-made-fg", old_string="Body line for patch test.",
                                    new_string="Body line for patch test (patched)."))
        s = state_of("fx-made-fg")
        self.check("T13", "skill_manage patch bumps patch_count/patch_generation and last_patched_at",
                   "skill_manage patch", {"success": True, "patch_count": 1, "patch_generation": 1, "last_patched_at_set": True},
                   {"success": bool(r.get("success")), "patch_count": s["patch_count"],
                    "patch_generation": s["patch_generation"], "last_patched_at_set": bool(s["last_patched_at"])},
                   note=str(r.get("error", ""))[:200])

    def test_T14_adopt_marks_managed_without_resetting_clock(self):
        write_usage({"fx-beta": rec(created_by=None, use_count=2, last_used_at=ago(40), created_at=ago(60))})
        ok, msg = su.adopt_skill("fx-beta")
        s = state_of("fx-beta")
        self.check("T14", "curator adopt sets created_by=agent and keeps the existing inactivity clock",
                   "record last_used 40d ago; adopt_skill(fx-beta)",
                   {"ok": True, "created_by": "agent", "last_used_at": ago(40), "created_at": ago(60), "managed": True},
                   {"ok": ok, "created_by": s["created_by"], "last_used_at": s["last_used_at"],
                    "created_at": s["created_at"], "managed": su.is_curator_managed("fx-beta")}, note=msg)

    def test_T14b_adopt_without_record_starts_clock_at_adoption(self):
        before = datetime.now(timezone.utc)
        ok, _ = su.adopt_skill("fx-gamma")
        s = state_of("fx-gamma")
        created = su._parse_iso_timestamp(s["created_at"])
        self.check("T14b", "adopting a skill with no record creates one whose created_at is the wall-clock adoption time",
                   "no record; adopt_skill(fx-gamma)",
                   {"ok": True, "created_by": "agent", "use_count": 0, "created_at_is_wallclock_now": True},
                   {"ok": ok, "created_by": s["created_by"], "use_count": s["use_count"],
                    "created_at_is_wallclock_now": created is not None and abs((created - before).total_seconds()) < 120},
                   note="RQ2 import implication: adopted imported skills start their inactivity clock at adoption")

    def test_T15_adopt_refuses_hub_and_bundled_and_pin_rules(self):
        for n in ("fx-hub", "fx-bundled"):
            rewrite_fixture(n)
        try:
            (SKILLS / ".hub").mkdir(exist_ok=True)
            _inside(SKILLS / ".hub" / "lock.json").write_text(
                json.dumps({"installed": {"fx-hub": {"install_path": "fx-hub"}}}), encoding="utf-8")
            _inside(SKILLS / ".bundled_manifest").write_text("fx-bundled:0000\n", encoding="utf-8")
            hub_ok, _ = su.adopt_skill("fx-hub")
            bun_ok, _ = su.adopt_skill("fx-bundled")
            hub_pin = su.set_pinned("fx-hub", True)
            write_usage({"fx-hub": rec(created_by="agent", use_count=1, last_used_at=ago(400))})
            hub_managed = "fx-hub" in su.list_agent_created_skill_names()
            hub_archive_ok, hub_msg = su.archive_skill("fx-hub")
            self.check("T15", "hub-installed and bundled skills cannot be adopted; hub skills cannot be pinned or archived "
                       "even with a created_by=agent record", "fx-hub in .hub/lock.json; fx-bundled in .bundled_manifest",
                       {"adopt_hub": False, "adopt_bundled": False, "pin_hub": False, "hub_in_managed_list": False,
                        "archive_hub": False},
                       {"adopt_hub": hub_ok, "adopt_bundled": bun_ok, "pin_hub": hub_pin,
                        "hub_in_managed_list": hub_managed, "archive_hub": hub_archive_ok}, note=hub_msg)
        finally:
            for p in (SKILLS / ".hub", SKILLS / ".bundled_manifest", SKILLS / "fx-hub", SKILLS / "fx-bundled"):
                remove_path(p)

    def test_T16_pin_exempts_from_archival(self):
        write_usage({"fx-delta": rec(created_by="agent", use_count=1, last_used_at=ago(400))})
        pin_ok = su.set_pinned("fx-delta", True)
        c1 = cur.apply_automatic_transitions(now=NOW)
        pinned_state = state_of("fx-delta")["state"]
        su.set_pinned("fx-delta", False)
        c2 = cur.apply_automatic_transitions(now=NOW)
        self.check("T16", "a pinned managed skill is skipped; once unpinned the same record is archived",
                   "fx-delta last_used 400d ago; pin, transition, unpin, transition",
                   {"pin_ok": True, "pinned_state": "active", "pinned_archived": 0, "unpinned_archived": 1,
                    "final_state": "archived"},
                   {"pin_ok": pin_ok, "pinned_state": pinned_state, "pinned_archived": c1["archived"],
                    "unpinned_archived": c2["archived"], "final_state": state_of("fx-delta")["state"]})


# =====================================================================================
class T2_Transitions(Base):
    def test_T20_default_thresholds(self):
        prune_fn = getattr(cur, "get_prune_builtins", None)
        obs = {"stale": cur.get_stale_after_days(), "archive": cur.get_archive_after_days(),
               "interval": cur.get_interval_hours(), "min_idle": cur.get_min_idle_hours(),
               "consolidate": cur.get_consolidate(), "enabled": cur.is_enabled(),
               # 0.22.5 removed agent.curator.get_prune_builtins; the setting is read in tools.skill_usage
               "prune_builtins": prune_fn() if prune_fn else su._prune_builtins_enabled()}
        self.observe("T20f", "where the prune_builtins setting is read", "introspection",
                     {"agent.curator.get_prune_builtins_exists": prune_fn is not None,
                      "tools.skill_usage._prune_builtins_enabled_exists": hasattr(su, "_prune_builtins_enabled")})
        exp = {k: EXPECT[k] for k in obs if k in EXPECT}
        self.check("T20", "native default curator settings (no config.yaml)", "no config.yaml",
                   exp, {k: obs[k] for k in exp})
        self.observe("T20o", "all default curator settings as observed", "no config.yaml", obs)

    def _boundary(self, days, label, tid):
        S, A = cur.get_stale_after_days(), cur.get_archive_after_days()
        write_usage({
            "fx-alpha": rec(created_by="agent", use_count=1, last_used_at=ago(days)),
            "fx-beta": rec(created_by="agent", use_count=1, last_used_at=ago(days, seconds=-1)),
            "fx-gamma": rec(created_by="agent", use_count=1, last_used_at=ago(days, seconds=1)),
        })
        counts = cur.apply_automatic_transitions(now=NOW)
        return S, A, counts, {n: state_of(n)["state"] for n in ("fx-alpha", "fx-beta", "fx-gamma")}

    def test_T21_stale_boundary(self):
        S = cur.get_stale_after_days()
        _, _, counts, states = self._boundary(S, "stale", "T21")
        self.check("T21", f"stale boundary at exactly stale_after_days ({S}d): at cutoff -> stale, 1s newer -> active, "
                   "1s older -> stale", "last_used at S days exactly / -1s / +1s; now injected",
                   {"fx-alpha": "stale", "fx-beta": "active", "fx-gamma": "stale"}, states)

    def test_T22_archive_boundary_and_direct_archive(self):
        A = cur.get_archive_after_days()
        _, _, counts, states = self._boundary(A, "archive", "T22")
        self.check("T22", f"archive boundary at exactly archive_after_days ({A}d): at cutoff -> archived (directly from "
                   "active), 1s newer -> stale, 1s older -> archived", "last_used at A days / -1s / +1s; all active",
                   {"fx-alpha": "archived", "fx-beta": "stale", "fx-gamma": "archived"}, states)

    def test_T23_latest_activity_precedence(self):
        A = cur.get_archive_after_days()
        write_usage({
            "fx-alpha": rec(created_by="agent", use_count=1, last_used_at=ago(A + 10), last_viewed_at=ago(1), view_count=1),
            "fx-beta": rec(created_by="agent", use_count=1, last_used_at=ago(A + 10), last_patched_at=ago(1), patch_count=1),
            "fx-gamma": rec(created_by="agent", use_count=3, last_used_at=ago(A + 10), created_at=ago(1)),
        })
        cur.apply_automatic_transitions(now=NOW)
        self.check("T23", "anchor = latest of used/viewed/patched; created_at is ignored once any activity exists",
                   "old use + recent view | old use + recent patch | old use + recent created_at",
                   {"fx-alpha": "active", "fx-beta": "active", "fx-gamma": "archived"},
                   {n: state_of(n)["state"] for n in ("fx-alpha", "fx-beta", "fx-gamma")})

    def test_T24_never_used_grace(self):
        S, A = cur.get_stale_after_days(), cur.get_archive_after_days()
        write_usage({
            "fx-alpha": rec(created_by="agent", use_count=0, created_at=ago(S - 1)),
            "fx-beta": rec(created_by="agent", use_count=0, created_at=ago(S + 1)),
            "fx-gamma": rec(created_by="agent", use_count=0, created_at=ago(A + 1)),
        })
        cur.apply_automatic_transitions(now=NOW)
        self.check("T24", "never-used skills anchor on created_at: younger than stale cutoff -> untouched, "
                   "older -> stale, older than archive cutoff -> archived",
                   "use_count 0; created S-1 / S+1 / A+1 days ago",
                   {"fx-alpha": "active", "fx-beta": "stale", "fx-gamma": "archived"},
                   {n: state_of(n)["state"] for n in ("fx-alpha", "fx-beta", "fx-gamma")})

    def test_T25_reactivation(self):
        write_usage({"fx-alpha": rec(created_by="agent", use_count=2, last_used_at=ago(1), state="stale")})
        c = cur.apply_automatic_transitions(now=NOW)
        self.check("T25", "a stale skill with recent activity is reactivated", "state stale, last_used 1d ago",
                   {"state": "active", "reactivated": 1}, {"state": state_of("fx-alpha")["state"], "reactivated": c["reactivated"]})

    def test_T26_unmanaged_never_transitions(self):
        write_usage({"fx-alpha": rec(created_by=None, use_count=1, last_used_at=ago(1000))})
        c = cur.apply_automatic_transitions(now=NOW)
        self.check("T26", "an unmanaged skill (created_by None) is never staled or archived, however old",
                   "unmanaged, last_used 1000d ago",
                   {"checked": 0, "state": "active", "dir_present": True},
                   {"checked": c["checked"], "state": state_of("fx-alpha")["state"],
                    "dir_present": (SKILLS / "fx-alpha").exists()})

    def test_T27_archived_skill_is_hidden_and_unviewable(self):
        write_usage({"fx-epsilon": rec(created_by="agent", use_count=1, last_used_at=ago(500))})
        cur.apply_automatic_transitions(now=NOW)
        listed = [s["name"] for s in json.loads(st.skills_list()).get("skills", [])]
        view = json.loads(st._skill_view_with_bump({"name": "fx-epsilon"}, task_id="task-E"))
        s = state_of("fx-epsilon")
        self.check("T27", "an archived skill moves to skills/.archive/, disappears from skills_list and cannot be viewed",
                   "fx-epsilon last_used 500d ago; transition",
                   {"state": "archived", "in_archive_dir": True, "live_dir_present": False, "listed": False,
                    "view_success": False, "archived_at_set": True},
                   {"state": s["state"], "in_archive_dir": "fx-epsilon" in su.list_archived_skill_names(),
                    "live_dir_present": (SKILLS / "fx-epsilon").exists(), "listed": "fx-epsilon" in listed,
                    "view_success": bool(view.get("success")), "archived_at_set": bool(s["archived_at"])})
        at = su._parse_iso_timestamp(s["archived_at"])
        self.observe("T27o", "archived_at uses the wall clock, not the injected now", f"now injected = {iso(NOW)}",
                     {"archived_at": s["archived_at"],
                      "equals_injected_now": at is not None and abs((at - NOW).total_seconds()) < 1},
                     note="virtual-clock implication: archived_at must not be used as experiment time")

    def test_T28_restore_keeps_clock_and_is_rearchived(self):
        write_usage({"fx-epsilon": rec(created_by="agent", use_count=1, last_used_at=ago(500))})
        cur.apply_automatic_transitions(now=NOW)
        ok, msg = su.restore_skill("fx-epsilon")
        s1 = state_of("fx-epsilon")
        c2 = cur.apply_automatic_transitions(now=NOW)
        s2 = state_of("fx-epsilon")
        self.check("T28", "restore returns the dir and sets active, but keeps the old activity clock, so the next pass "
                   "re-archives it", "archive, restore_skill, transition again",
                   {"restore_ok": True, "state_after_restore": "active", "archived_at_after_restore": None,
                    "last_used_unchanged": True, "rearchived": 1, "final_state": "archived"},
                   {"restore_ok": ok, "state_after_restore": s1["state"], "archived_at_after_restore": s1["archived_at"],
                    "last_used_unchanged": s1["last_used_at"] == ago(500), "rearchived": c2["archived"],
                    "final_state": s2["state"]}, note=msg)

    def test_T29_cron_reference_exempts(self):
        try:
            import cron.jobs as cj
        except Exception as e:
            self.unverified("T29", "cron-referenced skills are exempt", f"cron.jobs import failed: {e!r}"[:200])
        write_usage({"fx-zeta": rec(created_by="agent", use_count=1, last_used_at=ago(500))})
        try:
            job = cj.create_job(prompt="M1 fixture job (never runs)", schedule="1d", skills=["fx-zeta"],
                                paused=True, paused_reason="M1 test fixture")
            refs = sorted(cj.referenced_skill_names())
            c = cur.apply_automatic_transitions(now=NOW)
            self.check("T29", "a skill referenced by any cron job (even paused) is never archived",
                       "paused cron job referencing fx-zeta; fx-zeta last_used 500d ago",
                       {"referenced": True, "state": "active", "archived": 0},
                       {"referenced": "fx-zeta" in refs, "state": state_of("fx-zeta")["state"], "archived": c["archived"]},
                       note=f"job id {job.get('id') if isinstance(job, dict) else job}")
        finally:
            jobs_file = Path(cj._current_cron_store().jobs_file) if hasattr(cj, "_current_cron_store") else HOME / "cron" / "jobs.json"
            remove_path(jobs_file)

    def test_T30_prune_builtins_and_first_sight_seeding(self):
        rewrite_fixture("fx-bundled")
        _inside(SKILLS / ".bundled_manifest").write_text("fx-bundled:0000\n", encoding="utf-8")
        try:
            config("curator:\n  prune_builtins: false\n")
            off = {"eligible": su.is_curation_eligible("fx-bundled"), "managed": "fx-bundled" in su.list_agent_created_skill_names()}
            config("curator:\n  prune_builtins: true\n")
            on = {"eligible": su.is_curation_eligible("fx-bundled"), "managed": "fx-bundled" in su.list_agent_created_skill_names()}
            before = datetime.now(timezone.utc)
            c = cur.apply_automatic_transitions(now=NOW)
            seeded = state_of("fx-bundled")
            created = su._parse_iso_timestamp(seeded["created_at"])
            self.check("T30", "bundled skills are curation candidates only with prune_builtins; on first sight they are "
                       "seeded (not transitioned) with a wall-clock created_at",
                       "fx-bundled in .bundled_manifest; prune_builtins false then true; transition",
                       {"off": {"eligible": False, "managed": False}, "on": {"eligible": True, "managed": True},
                        "seeded": 1, "seed_created_at_is_wallclock": True},
                       {"off": off, "on": on, "seeded": c["seeded"],
                        "seed_created_at_is_wallclock": created is not None and abs((created - before).total_seconds()) < 120})
        finally:
            config("")
            for p in (SKILLS / ".bundled_manifest", SKILLS / "fx-bundled"):
                remove_path(p)
            su.forget("fx-bundled")

    def test_T31_config_override_and_zero(self):
        config("curator:\n  stale_after_days: 3\n  archive_after_days: 7\n")
        got = (cur.get_stale_after_days(), cur.get_archive_after_days())
        write_usage({"fx-alpha": rec(created_by="agent", use_count=1, last_used_at=ago(4)),
                     "fx-beta": rec(created_by="agent", use_count=1, last_used_at=ago(8)),
                     "fx-gamma": rec(created_by="agent", use_count=1, last_used_at=ago(2))})
        cur.apply_automatic_transitions(now=NOW)
        states = {n: state_of(n)["state"] for n in ("fx-alpha", "fx-beta", "fx-gamma")}
        self.check("T31", "config.yaml curator.stale_after_days / archive_after_days override the defaults",
                   "stale 3d, archive 7d; activity 4d / 8d / 2d ago",
                   {"thresholds": [3, 7], "fx-alpha": "stale", "fx-beta": "archived", "fx-gamma": "active"},
                   {"thresholds": list(got), **states})
        config("curator:\n  stale_after_days: 0\n")
        z = cur.get_stale_after_days()
        if "zero_threshold" in EXPECT:
            self.check("T31z", "stale_after_days: 0 is used as-is (0.21.2) / falls back to the default (0.22.5)",
                       "stale_after_days: 0", {"stale_after_days": EXPECT["zero_threshold"]}, {"stale_after_days": z})
        else:
            self.observe("T31z", "stale_after_days: 0 handling", "stale_after_days: 0", {"stale_after_days": z})

    def test_T32_wallclock_parity(self):
        S, A = cur.get_stale_after_days(), cur.get_archive_after_days()
        st._skill_view_with_bump({"name": "fx-alpha"})          # REAL wall-clock bump
        real_now = datetime.now(timezone.utc)
        su.mark_agent_created("fx-alpha")
        cur.apply_automatic_transitions(now=real_now + timedelta(days=S - 1))
        s1 = state_of("fx-alpha")["state"]
        cur.apply_automatic_transitions(now=real_now + timedelta(days=S + 1))
        s2 = state_of("fx-alpha")["state"]
        cur.apply_automatic_transitions(now=real_now + timedelta(days=A + 1))
        s3 = state_of("fx-alpha")["state"]
        self.check("T32", "parity: a REAL wall-clock view followed by injected 'now' values gives the same transitions as "
                   "crafted records", "real view; now = real+S-1d, real+S+1d, real+A+1d",
                   {"S-1": "active", "S+1": "stale", "A+1": "archived"}, {"S-1": s1, "S+1": s2, "A+1": s3})


# =====================================================================================
class T3_BackgroundActivity(Base):
    def setUp(self):
        super().setUp()
        p = cur._state_file()
        if p.exists():
            remove_path(p)

    def test_T40_disabled_curator_never_runs(self):
        config("curator:\n  enabled: false\n")
        r1 = cur.should_run_now(now=NOW)
        r2 = cur.maybe_run_curator()
        self.check("T40", "curator.enabled: false -> should_run_now False, maybe_run_curator None, no state seeded",
                   "enabled false", {"should_run_now": False, "maybe_run": None, "state_file_created": False},
                   {"should_run_now": r1, "maybe_run": r2, "state_file_created": cur._state_file().exists()})

    def test_T41_paused_curator_never_runs(self):
        cur.set_paused(True)
        r1 = cur.should_run_now(now=NOW)
        r2 = cur.maybe_run_curator()
        self.check("T41", "paused curator never runs", "set_paused(True)",
                   {"should_run_now": False, "maybe_run": None}, {"should_run_now": r1, "maybe_run": r2})

    def test_T42_first_run_is_deferred_one_interval(self):
        r1 = cur.should_run_now(now=NOW)
        seeded = cur.load_state().get("last_run_at")
        r2 = cur.should_run_now(now=NOW + timedelta(hours=cur.get_interval_hours()))
        self.check("T42", "first observation seeds last_run_at and defers; runs only after interval_hours",
                   "enabled default; now, then now+interval", {"first": False, "seeded_at": iso(NOW), "after_interval": True},
                   {"first": r1, "seeded_at": seeded, "after_interval": r2})

    def _sentinel(self):
        calls = []
        mod = types.ModuleType("run_agent")

        def _ga(name):
            calls.append(name)
            raise RuntimeError(f"M1 sentinel: run_agent.{name} accessed (model fork would start)")
        mod.__getattr__ = _ga
        return mod, calls

    def test_T43_consolidation_off_never_forks(self):
        mod, calls = self._sentinel()
        old = sys.modules.get("run_agent")
        sys.modules["run_agent"] = mod
        try:
            res = cur.run_curator_review(synchronous=True, dry_run=True)
            summary = cur.load_state().get("last_run_summary") or ""
        finally:
            sys.modules.pop("run_agent", None)
            if old is not None:
                sys.modules["run_agent"] = old
        self.check("T43", "with consolidation at its default (off) a curator pass never touches run_agent/AIAgent",
                   "run_curator_review(synchronous, dry_run); sentinel run_agent module",
                   {"run_agent_accessed": False, "summary_mentions_consolidation_off": True},
                   {"run_agent_accessed": bool(calls), "summary_mentions_consolidation_off": "consolidation off" in summary})

    def test_T44_consolidation_on_with_zero_candidates(self):
        mod, calls = self._sentinel()
        old = sys.modules.get("run_agent")
        sys.modules["run_agent"] = mod
        try:
            cur.run_curator_review(synchronous=True, dry_run=True, consolidate=True)
            summary = cur.load_state().get("last_run_summary") or ""
        finally:
            sys.modules.pop("run_agent", None)
            if old is not None:
                sys.modules["run_agent"] = old
        self.observe("T44", "consolidation forced ON with zero managed skills: does Hermes still try to fork a model?",
                     "run_curator_review(consolidate=True, dry_run); no managed skills; sentinel run_agent",
                     {"run_agent_accessed": bool(calls), "summary": summary[:200]},
                     note="source reading predicted a 0.21.2 bug: the no-candidate check looks for text the renderer "
                          "never emits, so the fork is attempted anyway")

    def test_T45_background_review_disable_key(self):
        try:
            import agent.agent_init as ai
        except Exception as e:
            self.unverified("T45", "skills.creation_nudge_interval controls the background skill-review trigger",
                            f"agent.agent_init import failed: {e!r}"[:200])
        # Stand-in agent: run_budget_seconds preset (so the budget branch is skipped) and the environment probe
        # disabled in config (otherwise _apply_agent_section warms it with background subprocesses).
        d0 = types.SimpleNamespace(run_budget_seconds=1)
        d1 = types.SimpleNamespace(run_budget_seconds=1)
        no_probe = {"agent": {"environment_probe": False}}
        errs = []
        for d, cfg in ((d0, dict(no_probe)), (d1, {**no_probe, "skills": {"creation_nudge_interval": 0}})):
            try:
                ai._apply_agent_section(d, cfg)
            except Exception as e:                  # later, unrelated fields; the nudge interval is set first
                errs.append(repr(e)[:150])
        self.check("T45", "skills.creation_nudge_interval is read into _skill_nudge_interval (default 10; 0 disables the "
                   "background skill-review trigger, which requires > 0 per agent/turn_finalizer.py)",
                   "_apply_agent_section({}) and with creation_nudge_interval: 0",
                   {"default": 10, "disabled": 0},
                   {"default": getattr(d0, "_skill_nudge_interval", None), "disabled": getattr(d1, "_skill_nudge_interval", None)},
                   note="the trigger expression itself runs inside a live agent turn; that part is source-verified only"
                        + (f"; later-field errors: {errs}" if errs else ""))
