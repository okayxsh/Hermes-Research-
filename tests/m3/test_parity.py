"""M3 Stage 5 — native Hermes 0.22.5 vs independent reference simulator, over seeded schedules.

One batch per process: seeds [batch*size, (batch+1)*size). A 'case' = one skill x one curator pass.
Native side: real handlers (skill_view handler, bump_use, bump_patch, restore_skill) + native transitions with
injected now, inside bind_native_clock(). Reference side: src/policies/native_reference.py (no Hermes import).
Outputs (in the run dir): traces.jsonl, mismatches.jsonl, checkpoint.json, batch-summary.json.
"""
import json, os, shutil, time, unittest
from datetime import timedelta

import m3_common as C
from m3_common import record, RESULTS  # noqa: F401

import tools.skill_usage as su                      # noqa: E402
import tools.skills_tool as st                      # noqa: E402
import agent.curator as cur                         # noqa: E402
from workload.virtual_clock import VirtualClock, bind_native_clock, evaluate, initialise_records, EPOCH  # noqa: E402
from workload.schedules import make_schedule, SKILLS, CRON_SKILL  # noqa: E402
from policies.native_reference import ReferencePolicy, RefSkill  # noqa: E402

BATCH = int(os.environ.get("RQ2_M3_BATCH", "0"))
SIZE = int(os.environ.get("RQ2_M3_SIZE", "5"))
SEEDS = list(range(BATCH * SIZE, (BATCH + 1) * SIZE))
TRACES, MISMATCH, CKPT = C.OUT / "traces.jsonl", C.OUT / "mismatches.jsonl", C.OUT / "checkpoint.json"


def setUpModule():
    C.SKILLS.mkdir(parents=True, exist_ok=True)
    for n in SKILLS:
        C.make_fixture(n)
    import cron.jobs as cj
    cj.create_job(prompt="M3 fixture job (never runs)", schedule="1d", skills=[CRON_SKILL], paused=True,
                  paused_reason="M3 cron-protection fixture")


def live(n):
    return (C.SKILLS / n / "SKILL.md").exists()


def reset_tree():
    arch = C.SKILLS / ".archive"
    if arch.exists():
        for d in list(arch.iterdir()):
            if d.is_dir():
                base = d.name if d.name in SKILLS else next((s for s in SKILLS if d.name.startswith(s + "-")), None)
                if base and not live(base):
                    C.inside(d).rename(C.inside(C.SKILLS / base))
                else:
                    C.remove(d)
    for n in SKILLS:
        if not live(n):
            C.make_fixture(n)


def native_snapshot():
    out = {}
    for n in SKILLS:
        r = su.get_record(n)
        out[n] = {"state": r["state"], "in_live_tree": live(n), "use_count": r["use_count"],
                  "view_count": r["view_count"], "patch_count": r["patch_count"]}
    return out


def leak_check(max_t):
    """Every decision timestamp must lie inside [epoch, epoch+max_t] (i.e. virtual, not the real 2026-11 clock)."""
    leaks = []
    hi = EPOCH + timedelta(seconds=max_t)
    for n, r in su.load_usage().items():
        for k in ("created_at", "last_used_at", "last_viewed_at", "last_patched_at"):
            v = su._parse_iso_timestamp(r.get(k))
            if v is not None and not (EPOCH <= v <= hi):
                leaks.append({"skill": n, "field": k, "value": r.get(k)})
    return leaks


def run_schedule(sch):
    reset_tree()
    S, A = sch["stale_days"], sch["archive_days"]
    roles = {s["name"]: s["role"] for s in sch["skills"]}
    clock = VirtualClock()
    initialise_records(su, {n: roles[n] != "unmanaged" for n in SKILLS}, clock)
    ref = ReferencePolicy(S, A)
    for n in SKILLS:
        ref.add(RefSkill(n, managed=roles[n] != "unmanaged", created=EPOCH, pinned=roles[n] == "pinned",
                         cron_protected=roles[n] == "cron"))
    cases = fails = 0
    max_t = 0
    with bind_native_clock(clock, su):
        for n in SKILLS:
            if roles[n] == "pinned":
                su.set_pinned(n, True)
        for i, (t, op, n) in enumerate(sch["timeline"]):
            clock.set(EPOCH + timedelta(seconds=t))
            max_t = max(max_t, t)
            vt = clock.now()
            if op in ("view", "use", "patch"):
                if live(n):                                   # native decides from its own tree
                    if op == "view":
                        st._skill_view_with_bump({"name": n}, task_id=f"m3-{sch['seed']}-{i}")
                    elif op == "use":
                        su.bump_use(n)
                    else:
                        su.bump_patch(n)
                if ref.skills[n].in_live_tree:                # reference decides from its own state
                    ref.event(op, n, vt)
            elif op == "restore_archived":
                for a in su.list_archived_skill_names():
                    if a in SKILLS:
                        su.restore_skill(a)
                for s in ref.skills.values():
                    if not s.in_live_tree:
                        ref.event("restore", s.name, vt)
            elif op == "pass":
                ncounts = evaluate(cur, clock)
                rchanges = ref.evaluate(vt)
                nat, exp = native_snapshot(), ref.snapshot()
                rc = {"marked_stale": sum(1 for c in rchanges if c[2] == "stale" and c[1] == "active"),
                      "archived": sum(1 for c in rchanges if c[2] == "archived"),
                      "reactivated": sum(1 for c in rchanges if c[2] == "active")}
                nc = {k: ncounts[k] for k in ("marked_stale", "archived", "reactivated")}
                with open(TRACES, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"seed": sch["seed"], "kind": sch["kind"], "pass_t": t, "native": nat,
                                        "reference": exp, "native_counts": nc, "reference_counts": rc}) + "\n")
                for name in SKILLS:
                    cases += 1
                    if nat[name] != exp[name]:
                        fails += 1
                        with open(MISMATCH, "a", encoding="utf-8") as f:
                            f.write(json.dumps({"seed": sch["seed"], "kind": sch["kind"], "pass_t": t, "skill": name,
                                                "role": roles[name], "native": nat[name], "reference": exp[name]}) + "\n")
                if nc != rc:
                    with open(MISMATCH, "a", encoding="utf-8") as f:
                        f.write(json.dumps({"seed": sch["seed"], "pass_t": t, "count_mismatch": True,
                                            "native_counts": nc, "reference_counts": rc}) + "\n")
                    fails += 1
            time.sleep(0.02)
    leaks = leak_check(max_t)
    return cases, fails, leaks


class Parity(unittest.TestCase):
    def test_batch(self):
        done = json.loads(CKPT.read_text()) if CKPT.exists() else {"completed": [], "cases": 0, "fails": 0, "leaks": 0}
        for seed in SEEDS:
            if seed in done["completed"]:
                continue
            sch = make_schedule(seed)
            cases, fails, leaks = run_schedule(sch)
            record(f"P-{seed:03d}", f"schedule seed {seed} ({sch['kind']}): native vs reference over {cases} cases",
                   {"seed": seed, "kind": sch["kind"], "events": sum(1 for e in sch["timeline"] if e[1] != "pass"),
                    "passes": sum(1 for e in sch["timeline"] if e[1] == "pass")},
                   {"case_mismatches": 0, "realclock_leaks": 0},
                   {"case_mismatches": fails, "realclock_leaks": len(leaks)},
                   note=json.dumps(leaks[:3]) if leaks else "")
            done["completed"].append(seed)
            done["cases"] += cases
            done["fails"] += fails
            done["leaks"] += len(leaks)
            CKPT.write_text(json.dumps(done, indent=1), encoding="utf-8")
            time.sleep(0.3)
        (C.OUT / "batch-summary.json").write_text(json.dumps({"batch": BATCH, "seeds": SEEDS, **done}, indent=1),
                                                    encoding="utf-8")
        self.assertEqual(0, done["fails"], "native/reference mismatches (see mismatches.jsonl)")
        self.assertEqual(0, done["leaks"], "real-clock leaks into decision fields")
