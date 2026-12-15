"""M4A native integration fixtures: genuine Hermes AIAgent sessions + scripted fake model + virtual clock,
on a DISPOSABLE copy of the M2 library re-adopted under the bound clock (M3 Stage 6 L2 procedure).

Each fixture = one or more FRESH AIAgent sessions. Every check records input/expected/observed/verdict; a
checkpoint file is written after each fixture; before/after .usage.json snapshots are saved per fixture.
"""
import hashlib, json, os, shutil, time, unittest
from datetime import timedelta
from pathlib import Path

OUT = Path(os.environ["RQ2_M4A_OUT"])
WS = Path(os.environ["RQ2_WS"])
HOME = Path(os.environ["HERMES_HOME"])
SKILLS = HOME / "skills"
M2_CLEAN = WS / "results" / "m2" / "run-A-1" / "home" / "skills"
LIB = WS / "library" / "rq1-native-v1" / "skills"
RESULTS = []
NET_ATTEMPTS = []      # replaced by the runner's guard list


def _fp_m2():
    h = hashlib.sha256((M2_CLEAN / ".usage.json").read_bytes())
    for d in sorted(p for p in M2_CLEAN.iterdir() if p.is_dir() and p.name.startswith("rq1-")):
        h.update(f"{d.name}:{hashlib.sha256((d / 'SKILL.md').read_bytes()).hexdigest()}\n".encode())
    return h.hexdigest()


FP_M2_BEFORE = _fp_m2()
SKILLS.mkdir(parents=True)
SLUGS = sorted(p.name for p in M2_CLEAN.iterdir() if p.is_dir() and p.name.startswith("rq1-"))
for i, s in enumerate(SLUGS, 1):                              # disposable copy, paced
    (SKILLS / s).mkdir()
    (SKILLS / s / "SKILL.md").write_bytes((M2_CLEAN / s / "SKILL.md").read_bytes())
    if i % 10 == 0:
        time.sleep(0.5)

import tools.skill_usage as su                                    # noqa: E402
from workload.virtual_clock import VirtualClock, bind_native_clock, EPOCH  # noqa: E402
from agentproof.fake_model import response, tool_call             # noqa: E402
import agent_harness as H                                          # noqa: E402

DAY = timedelta(days=1)
TARGET, ARCH = SLUGS[0], SLUGS[1]
CLOCK = VirtualClock()


def body_of(slug):
    t = (LIB / slug / "SKILL.md").read_text(encoding="utf-8")
    return t[t.index("\n---\n", 3) + 5:]


def snapshot(label):
    b = su._usage_file().read_bytes()
    (OUT / f"usage-{label}.json").write_bytes(b)
    return json.loads(b)


def checkpoint(fid):
    p = OUT / "checkpoint.json"
    done = json.loads(p.read_text()) if p.exists() else {"completed": []}
    done["completed"].append(fid)
    p.write_text(json.dumps(done, indent=1), encoding="utf-8")


def session(label, script, task_id, user="Use the skill library."):
    return H.run_session(script=script, user_message=user, task_id=task_id, clock=CLOCK, skill_usage=su,
                         session_label=label, out_dir=OUT)


def changed(before, after):
    return sorted(n for n in set(before) | set(after) if before.get(n) != after.get(n))


class Native(unittest.TestCase):
    maxDiff = None
    transcripts = {}

    @classmethod
    def setUpClass(cls):
        su.save_usage({})                                           # M2 pre-adoption state, then native re-adoption
        with bind_native_clock(CLOCK, su):
            for s in SLUGS:
                su.adopt_skill(s)
                time.sleep(0.02)
        cls.start = snapshot("00-start")

    def chk(self, tid, title, inp, expected, observed, note=""):
        RESULTS.append({"id": tid, "title": title, "input": inp, "expected": expected, "observed": observed,
                        "verdict": "PASS" if expected == observed else "FAIL", "note": note})
        self.assertEqual(expected, observed, f"{tid} {title}")

    def test_F01_discovery_view_and_counters(self):
        before = snapshot("F01-before")
        CLOCK.set(EPOCH + DAY)
        tr = session("F01", [response(tool_calls=[tool_call("f01-1", "skills_list", {})]),
                             response(tool_calls=[tool_call("f01-2", "skill_view", {"name": TARGET})]),
                             response(content="F01 done.")], task_id="m4a-task-F01")
        Native.transcripts["F01"] = tr
        after = snapshot("F01-after")
        res = H.tool_results(tr)
        listed = json.loads(res[0][1]).get("skills", []) if res and res[0][0] == "skills_list" else []
        viewed = json.loads(res[1][1]) if len(res) > 1 else {}
        sp = H.system_prompt(tr)
        rec = after[TARGET]
        self.chk("F01", "genuine session: model-issued skills_list returns the 50 native RQ1 skills; model-issued skill_view "
                 "returns the ORIGINAL body into the conversation; only the target's counters change, at virtual time",
                 f"skills_list -> skill_view({TARGET}) -> final; virtual t = epoch+1d",
                 {"final": "F01 done.", "tool_sequence": ["skills_list", "skill_view"], "listed_rq1": 50,
                  "view_success": True, "body_in_tool_result": True, "target_view_count": 1, "target_use_count": 1,
                  "target_last_viewed_at": (EPOCH + DAY).isoformat(), "changed_records": [TARGET]},
                 {"final": tr["final_response"], "tool_sequence": [n for n, _ in res],
                  "listed_rq1": sum(s["name"].startswith("rq1-") for s in listed),
                  "view_success": bool(viewed.get("success")), "body_in_tool_result": body_of(TARGET) in (viewed.get("content") or ""),
                  "target_view_count": rec["view_count"], "target_use_count": rec["use_count"],
                  "target_last_viewed_at": rec["last_viewed_at"], "changed_records": changed(before, after)})
        self.chk("F01b", "index visibility vs body loading: the system prompt carries the skill INDEX (target name visible) "
                 "but NOT the target's body; the body reaches the model only through the skill_view tool result",
                 "system prompt of F01", {"target_name_in_system_prompt": True, "target_body_in_system_prompt": False,
                                          "index_entries_without_any_view": True},
                 {"target_name_in_system_prompt": TARGET in sp, "target_body_in_system_prompt": body_of(TARGET) in sp,
                  "index_entries_without_any_view": sum(s in sp for s in SLUGS) >= 1 and before == self.start})
        checkpoint("F01")

    def test_F02_repeat_view_same_task_is_deduped(self):
        before = snapshot("F02-before")
        CLOCK.set(EPOCH + 2 * DAY)
        tr = session("F02", [response(tool_calls=[tool_call("f02-1", "skill_view", {"name": TARGET})]),
                             response(tool_calls=[tool_call("f02-2", "skill_view", {"name": TARGET})]),
                             response(content="F02 done.")], task_id="m4a-task-F02")
        after = snapshot("F02-after")
        res = H.tool_results(tr)
        second = json.loads(res[1][1]) if len(res) > 1 else {}
        self.chk("F02", "two model-issued views in ONE task: first counts, second returns the native dedup stub and does not "
                 "count", f"skill_view x2 ({TARGET}), task m4a-task-F02, t = epoch+2d",
                 {"second_is_dedup": True, "view_count": 2, "use_count": 2, "changed_records": [TARGET]},
                 {"second_is_dedup": bool(second.get("dedup")), "view_count": after[TARGET]["view_count"],
                  "use_count": after[TARGET]["use_count"], "changed_records": changed(before, after)})
        checkpoint("F02")

    def test_F03_new_task_counts_again(self):
        CLOCK.set(EPOCH + 3 * DAY)
        session("F03a", [response(tool_calls=[tool_call("f03-1", "skill_view", {"name": TARGET})]),
                         response(content="F03a done.")], task_id="m4a-task-F03")
        a = snapshot("F03a-after")[TARGET]
        CLOCK.set(EPOCH + 3 * DAY + timedelta(hours=1))
        tr_b = session("F03b", [response(tool_calls=[tool_call("f03-2", "skill_view", {"name": TARGET})]),
                                response(content="F03b done.")], task_id="m4a-task-F02")   # REUSED task id
        b = snapshot("F03b-after")[TARGET]
        reused = json.loads(H.tool_results(tr_b)[0][1])
        self.chk("F03", "a new task counts a view again; REUSING an earlier task id in a fresh session is deduped "
                 "(the dedup cache is process-wide, keyed by task id)",
                 "fresh session task F03 -> view; fresh session reusing task F02 -> view",
                 {"after_new_task": [3, 3], "reused_task_is_dedup": True, "after_reused_task": [3, 3]},
                 {"after_new_task": [a["view_count"], a["use_count"]], "reused_task_is_dedup": bool(reused.get("dedup")),
                  "after_reused_task": [b["view_count"], b["use_count"]]},
                 note="M4B must use a unique task id per episode")
        checkpoint("F03")

    def test_F04_archived_skill_inaccessible_in_fresh_session(self):
        prior_sp = H.system_prompt(Native.transcripts["F01"])
        CLOCK.set(EPOCH + 4 * DAY)
        with bind_native_clock(CLOCK, su):
            ok, _ = su.archive_skill(ARCH)                          # native archival (the function the curator uses)
        before = snapshot("F04-before")
        CLOCK.set(EPOCH + 5 * DAY)
        tr = session("F04", [response(tool_calls=[tool_call("f04-1", "skills_list", {})]),
                             response(tool_calls=[tool_call("f04-2", "skill_view", {"name": ARCH})]),
                             response(content="F04 done.")], task_id="m4a-task-F04")
        after = snapshot("F04-after")
        res = H.tool_results(tr)
        listed = [s["name"] for s in json.loads(res[0][1]).get("skills", [])]
        view = json.loads(res[1][1])
        sp = H.system_prompt(tr)
        self.chk("F04", "after native archival, a FRESH session neither lists, indexes nor opens the archived skill (no stale "
                 "index), and its record is not bumped", f"archive_skill({ARCH}) at epoch+4d; fresh session at epoch+5d",
                 {"archived_ok": True, "in_prior_session_index": True, "in_skills_list": False, "in_system_prompt": False,
                  "view_success": False, "listed_count": 49, "changed_records": []},
                 {"archived_ok": ok, "in_prior_session_index": ARCH in prior_sp, "in_skills_list": ARCH in listed,
                  "in_system_prompt": ARCH in sp, "view_success": bool(view.get("success")), "listed_count": len(listed),
                  "changed_records": changed(before, after)})
        checkpoint("F04")

    def test_F05_background_activity_disabled(self):
        trs = [json.loads((OUT / f"transcript-{k}.json").read_text(encoding="utf-8")) for k in ("F01", "F02", "F03a", "F03b", "F04")]
        live = sorted(p.name for p in SKILLS.iterdir() if p.is_dir() and not p.name.startswith("."))
        usage = su.load_usage()
        self.chk("F05", "background activity stays off across all sessions: nudge interval 0, no background-review spawn, "
                 "no curator run/state, no new skills or records",
                 "5 genuine sessions", {"nudge_intervals": [0, 0, 0, 0, 0], "review_spawns": 0, "curator_state_exists": False,
                                        "live_skill_dirs": 49, "records": 50, "non_rq1_records": []},
                 {"nudge_intervals": [t["skill_nudge_interval"] for t in trs],
                  "review_spawns": sum(len(t["background_review_spawn_calls"]) for t in trs),
                  "curator_state_exists": (SKILLS / ".curator_state").exists(), "live_skill_dirs": len(live),
                  "records": len(usage), "non_rq1_records": sorted(n for n in usage if not n.startswith("rq1-"))})
        checkpoint("F05")

    def test_F06_virtual_clock_integrity(self):
        usage = su.load_usage()
        allowed = {EPOCH.isoformat(), (EPOCH + DAY).isoformat(), (EPOCH + 2 * DAY).isoformat(),
                   (EPOCH + 3 * DAY).isoformat(), (EPOCH + 3 * DAY + timedelta(hours=1)).isoformat(),
                   (EPOCH + 4 * DAY).isoformat(), (EPOCH + 5 * DAY).isoformat()}
        stamps = [(n, k, r.get(k)) for n, r in usage.items()
                  for k in ("created_at", "last_used_at", "last_viewed_at", "last_patched_at", "archived_at", "first_seen_at")
                  if r.get(k) is not None]
        bad = [s for s in stamps if s[2] not in allowed]
        t = usage[TARGET]
        self.chk("F06", "every timestamp written during genuine agent sessions is a virtual session time (no real-clock "
                 "path bypassed the M3 binding)", "all fields of all 50 records",
                 {"non_virtual_stamps": [], "target_last_viewed_at": (EPOCH + 3 * DAY).isoformat(),
                  "arch_archived_at": (EPOCH + 4 * DAY).isoformat(), "created_at_epoch": 50},
                 {"non_virtual_stamps": bad, "target_last_viewed_at": t["last_viewed_at"],
                  "arch_archived_at": usage[ARCH]["archived_at"],
                  "created_at_epoch": sum(r["created_at"] == EPOCH.isoformat() for r in usage.values())},
                 note="F03b (reused task) was deduped, so the last counted view is F03a at epoch+3d")
        checkpoint("F06")

    def test_F07_session_isolation_and_network(self):
        trs = {k: json.loads((OUT / f"transcript-{k}.json").read_text(encoding="utf-8")) for k in ("F01", "F02", "F03a", "F03b", "F04")}
        first_roles = {k: [m.get("role") for m in t["model_requests"][0]["messages"]] for k, t in trs.items()}
        foreign = {k: [m.get("tool_call_id") for r in t["model_requests"] for m in r["messages"]
                       if m.get("role") == "tool" and not str(m.get("tool_call_id", "")).startswith(k[:3].lower())]
                   for k, t in trs.items()}
        self.chk("F07", "every fresh session starts from system+user only and never sees another session's tool calls; no "
                 "outbound network attempt was made", "5 transcripts + runner network guard",
                 {"first_request_roles": {k: ["system", "user"] for k in trs}, "foreign_tool_messages": {k: [] for k in trs},
                  "network_attempts": 0},
                 {"first_request_roles": first_roles, "foreign_tool_messages": foreign,
                  "network_attempts": len(globals().get("NET_ATTEMPTS", []))})
        checkpoint("F07")

    def test_F99_m2_library_unchanged(self):
        self.chk("F99", "the clean M2 library is unchanged", "fingerprint", {"unchanged": True}, {"unchanged": _fp_m2() == FP_M2_BEFORE})
        checkpoint("F99")
