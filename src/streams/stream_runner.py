"""RQ2 M7B longitudinal activity-stream runner. SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE.

One StreamRunner = one stream (config + replicate) in its OWN directory: home, lock, binding, checkpoints, attempts,
episode evidence and terminal record. Episodes inside a stream are strictly sequential; independent streams share
nothing and can run in separate worker processes (scripts/m7b/run_stream.py runs exactly one stream per process).
The Hermes home override and the virtual-clock binding are process-global, so two streams must never interleave in one
process.

Lifecycle (protocol/RQ2_STREAM_LIFECYCLE_SPEC.md, implemented):
  init     materialize the M7A root state (FULL) into the stream home, verify natively, commit ckpt 0
  resume   verify binding (config, schedule, pool, root state, corpus, engine code, Hermes zip) and the hash chain;
           quarantine uncommitted checkpoint files; restore the home EXACTLY to the last committed checkpoint
           (discarding any uncommitted telemetry); record unfinished attempts as aborted
  task     attempt record -> genuine episode at the event's virtual time -> stream guard -> commit -> attempt completed
  pass     attempt record -> genuine native curator pass (apply_automatic_transitions(now=t)) -> stream guard incl.
           reference-policy parity -> commit with pre/post identities and transitions -> attempt completed
  terminal native state record kind "m7b-stream" (deterministic fields only) for corpus.library_state.plan_native()
Violations stop the stream (STOPPED marker), roll the home back to the last checkpoint and are never committed.
"""
from __future__ import annotations

import hashlib, json, os, shutil
from datetime import datetime
from pathlib import Path

from corpus.condition_builder import HERMES_COMMIT, HOME_CONFIG, safe_root
from corpus.library_state import validate_native_record
from corpus.state_manifest import canonical_bytes, sha256_bytes
from streams import stream_guard as G
from streams.checkpoints import AttemptLog, CheckpointError, CheckpointStore, atomic_write, dumps
from streams.episodes import AgentEpisode, InjectedInterruption, NativeToolEpisode
from streams.schedule import DESIGNATION_BANNER, build_task_pool, make_schedule

ENGINE_FILES = ["src/streams/schedule.py", "src/streams/stream_guard.py", "src/streams/checkpoints.py",
                "src/streams/episodes.py", "src/streams/stream_runner.py", "src/corpus/library_state.py",
                "src/corpus/state_manifest.py", "src/corpus/condition_builder.py", "src/policies/native_reference.py",
                "src/workload/virtual_clock.py", "src/m4b/episode_driver.py", "src/m4b/hermes_session.py",
                "src/m4b/env_bridge.py", "src/m4b/alfworld_plugin.py", "src/agentproof/fake_model.py",
                "src/pilot/library_guard_plugin.py"]
FAIL_POINTS = ("before-episode", "during-episode", "after-episode", "before-pass", "during-pass", "after-pass",
               "during-checkpoint-publication", "after-checkpoint")


class StreamError(RuntimeError):
    pass


def engine_identity(ws: Path) -> str:
    return sha256_bytes(canonical_bytes({f: sha256_bytes((Path(ws) / f).read_bytes()) for f in ENGINE_FILES}))


class StreamRunner:
    def __init__(self, ws, run_root, corpus, stream_cfg, replicate, native, root_manifest: dict, root_usage: bytes):
        self.ws, self.root = Path(ws).resolve(), safe_root(ws, run_root)
        self.corpus, self.cfg, self.r, self.n = corpus, stream_cfg, replicate, native
        if root_manifest.get("condition") != "FULL" or root_manifest["archived"]:
            raise StreamError("a stream must start from a committed M7A FULL state")
        if sha256_bytes(root_usage) != root_manifest["usage"]["raw_sha256"]:
            raise StreamError("root usage bytes differ from the root state manifest")
        self.root_m, self.root_u = root_manifest, root_usage
        self.pool = build_task_pool(stream_cfg, ws)
        self.sched = make_schedule(stream_cfg, replicate, self.pool)
        self.sid = self.sched["stream_id"]
        self.dir = self.root / "streams" / self.sid
        self.home = self.dir / "home"
        self.contents = {s: r["skill_md_sha256"] for s, r in root_manifest["skills"].items()}
        self.binding = {"schema": "rq2-stream-binding-v1", "stream_id": self.sid, "replicate": replicate,
                        "config_sha256": stream_cfg.config_sha256, "schedule_sha256": self.sched["schedule_sha256"],
                        "pool_sha256": self.pool["pool_sha256"], "root_state_id": root_manifest["state_id"],
                        "root_usage_sha256": root_manifest["usage"]["raw_sha256"], "corpus_id": corpus.corpus_id,
                        "engine_identity_sha256": engine_identity(ws), "hermes_commit": HERMES_COMMIT,
                        "hermes_zip_sha256": root_manifest["source"].get("hermes_zip_sha256"),
                        "designation": stream_cfg.designation, "banner": DESIGNATION_BANNER}

    # ------------------------------------------------------------------ files and locks
    def _inside(self, p: Path) -> Path:
        rp = p.resolve() if not p.is_symlink() else p.parent.resolve() / p.name
        rp.relative_to(self.dir.resolve())
        return rp

    def _lock(self, recover: bool) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        lock = self.dir / "STREAM.lock"
        if (self.dir / "STOPPED").exists():
            raise StreamError(f"stream {self.sid} is STOPPED: {(self.dir / 'STOPPED').read_text(encoding='utf-8')[:200]}")
        if lock.exists():
            if not recover:
                raise StreamError(f"stream {self.sid} is locked (another runner, or a crashed one: resume with recover_lock)")
            prev = lock.read_text(encoding="utf-8")
            atomic_write(self.dir / f"lock-recovered-{len(list(self.dir.glob('lock-recovered-*')))}.json",
                         dumps({"previous_lock": prev, "note": "stale lock explicitly recovered by the operator"}))
            lock.unlink()
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps({"pid": os.getpid(), "stream_id": self.sid}))

    def _unlock(self):
        lock = self.dir / "STREAM.lock"
        if lock.exists():
            lock.unlink()

    # ------------------------------------------------------------------ home
    def _write_home(self):
        if self.home.exists():
            shutil.rmtree(self._inside(self.home))          # only a never-committed (crashed) init home is wiped
        (self.home / "skills").mkdir(parents=True)
        agent = self.cfg.episode["mode"] == "agent-scripted"
        cfg = HOME_CONFIG + ("plugins:\n  enabled:\n  - rq2-alfworld\n  - rq2-library-guard\n" if agent else "")
        (self.home / "config.yaml").write_text(cfg, encoding="utf-8")
        if agent:
            for name, desc, mod in (("rq2-alfworld", "RQ2 stream bridge to RQ1 FakeALFWorld tools.", "m4b.alfworld_plugin"),
                                    ("rq2-library-guard", "RQ2: vetoes skill_manage (read-only skill library).", "pilot.library_guard_plugin")):
                p = self.home / "plugins" / name
                p.mkdir(parents=True)
                (p / "plugin.yaml").write_text(f"name: {name}\nversion: \"0.2.0\"\ndescription: {json.dumps(desc)}\n", encoding="utf-8")
                (p / "__init__.py").write_text(f"from {mod} import register  # noqa: F401\n", encoding="utf-8")
            (self.dir / "cwd").mkdir(exist_ok=True)
        for i, s in enumerate(self.corpus.slugs, 1):
            (self.home / "skills" / s).mkdir()
            (self.home / "skills" / s / "SKILL.md").write_bytes(self.corpus.text(s, "original").encode("utf-8"))
            if i % 10 == 0:
                import time
                time.sleep(0.3)
        (self.home / "skills" / G.USAGE).write_bytes(self.root_u)

    def _restore(self, ck: dict) -> dict:
        """Home := exactly the committed checkpoint (layout, contents, usage bytes). Unknown entries are removed."""
        sk, arch = self.home / "skills", self.home / "skills" / ".archive"
        removed = []
        for p in sorted(sk.iterdir()):
            if p.name not in G.ALLOWED_TOP and p.name not in self.contents and not G.is_native_lock(p):
                (shutil.rmtree if p.is_dir() and not p.is_symlink() else os.unlink)(self._inside(p))
                removed.append(p.name)
        if arch.exists():
            for p in sorted(arch.iterdir()):
                if p.name not in self.contents:
                    shutil.rmtree(self._inside(p)) if p.is_dir() else os.unlink(self._inside(p))
                    removed.append(".archive/" + p.name)
        for s, loc in ck["layout"].items():
            want, other = (sk if loc == "live" else arch) / s, (arch if loc == "live" else sk) / s
            if other.exists() and not want.exists():
                want.parent.mkdir(exist_ok=True)
                os.replace(self._inside(other), self._inside(want))
            for extra in [x for x in want.iterdir() if x.name != "SKILL.md"] if want.exists() else []:
                (shutil.rmtree if extra.is_dir() else os.unlink)(self._inside(extra))
                removed.append(f"{s}/{extra.name}")
            data = self.corpus.text(s, "original").encode("utf-8")
            if not (want / "SKILL.md").exists() or (want / "SKILL.md").read_bytes() != data:
                (want / "SKILL.md").write_bytes(data)
                removed.append(f"{s}/SKILL.md restored")
        (sk / G.USAGE).write_bytes(ck["usage_json"].encode("utf-8"))
        snap = self.home / ".skills_prompt_snapshot.json"
        if snap.exists():
            os.unlink(self._inside(snap))
        s = G.snapshot(sk, self.corpus.slugs)
        if G.content_errors(s, self.contents) or s["layout"] != ck["layout"]:
            raise StreamError("home could not be restored to the committed checkpoint")
        return {"restored_from_index": ck["index"], "repairs": removed}

    def _state(self):
        s = G.snapshot(self.home / "skills", self.corpus.slugs)
        u_text = (self.home / "skills" / G.USAGE).read_text(encoding="utf-8")
        return s, u_text, json.loads(u_text)

    # ------------------------------------------------------------------ run
    def run(self, *, recover_lock=False, fail: dict | None = None, stop_after_events=None, mutate=None) -> dict:
        fail = fail or {}
        if fail and fail.get("point") not in FAIL_POINTS:
            raise StreamError(f"unknown fail point {fail.get('point')!r}")
        self._lock(recover_lock)
        try:
            out = self._run(fail, stop_after_events, mutate)
        except InjectedInterruption:
            raise                                             # simulated crash: the lock stays (as after a real crash)
        except BaseException:
            self._unlock()
            raise
        self._unlock()
        return out

    def _executor(self):
        if self.cfg.episode["mode"] == "native-tools":
            return NativeToolEpisode(self.n, self.corpus, self.cfg.episode)
        return AgentEpisode(self.n, self.corpus, self.cfg.episode, self.dir / "episodes", str(self.dir / "cwd"),
                            lambda: G.layout_sha(G.snapshot(self.home / "skills", self.corpus.slugs)["layout"]))

    def _run(self, fail, stop_after_events, mutate):
        store, log = CheckpointStore(self.dir), AttemptLog(self.dir, self.sid)
        bpath = self.dir / "BINDING.json"
        resume = {}
        try:
            chain = store.load_chain()
        except CheckpointError as e:
            raise StreamError(f"checkpoint chain invalid: {e}") from e
        if not chain:
            if store.orphans():
                resume["quarantined"] = store.quarantine_orphans()
            atomic_write(bpath, dumps(self.binding)) if not bpath.exists() else None
            if json.loads(bpath.read_bytes()) != self.binding:
                raise StreamError("binding differs from the stored binding (changed configuration, schedule, code or root)")
            self._write_home()
            with self.n.home(self.home):
                disc = self.n.discovery(self.home / "skills", self.corpus.slugs)
            if not (disc["indexed"] == disc["listed"] == disc["viewable"] == self.root_m["available"]):
                raise StreamError("stream home does not natively expose the root state's skills")
            s, u_text, _ = self._state()
            if G.content_errors(s, self.contents):
                raise StreamError("stream home content differs from the root state")
            chain = [store.commit({"kind": "init", "event_id": None, "event_index": 0, "t": self.cfg.epoch.isoformat(),
                                   "layout": s["layout"], "layout_sha256": G.layout_sha(s["layout"]), "usage_json": u_text,
                                   "usage_sha256": sha256_bytes(u_text.encode()), "stream_id": self.sid,
                                   "native_index_sha256": sha256_bytes(disc["prompt"].encode())})]
        else:
            stored = json.loads(bpath.read_bytes()) if bpath.exists() else None
            if stored != self.binding:
                diff = sorted(k for k in set(stored or {}) | set(self.binding) if (stored or {}).get(k) != self.binding.get(k))
                raise StreamError(f"binding mismatch on resume (changed: {diff})")
            resume["quarantined"] = store.quarantine_orphans()
            resume.update(self._restore(chain[-1]))
            resume["aborted_attempts"], resume["recovered_completed_attempts"] = [], []
            committed_aids = {c.get("attempt_id"): c["index"] for c in chain if c.get("attempt_id")}
            for aid in log.unfinished():
                if aid in committed_aids:                     # crash after the commit, before the attempt record
                    log.finish(aid, "completed", {"checkpoint_index": committed_aids[aid],
                                                  "note": "commit found in the verified chain on resume"})
                    resume["recovered_completed_attempts"].append(aid)
                else:
                    log.finish(aid, "aborted", {"reason": "process interrupted before commit; state change discarded on resume",
                                                "resumed_from_index": chain[-1]["index"]})
                    resume["aborted_attempts"].append(aid)
        last = chain[-1]
        events = self.sched["events"]
        done = last["event_index"]
        ex = self._executor()
        ran = 0
        for idx in range(done + 1, len(events) + 1):
            if stop_after_events is not None and ran >= stop_after_events:
                return {"stream_id": self.sid, "status": "paused", "committed_event_index": idx - 1, "resume": resume}
            ev = events[idx - 1]
            last = self._event(store, log, ex, ev, idx, last, fail, mutate)
            ran += 1
        return {"stream_id": self.sid, "status": "completed", "committed_event_index": last["event_index"],
                "terminal": self._terminal(store), "resume": resume, "attempts": log.summary()}

    def _fail(self, fail, point, ev):
        if fail.get("point") == point and fail.get("event_id") in (ev["event_id"], None):
            raise InjectedInterruption(f"{point} at {ev['event_id']}")

    def _violation(self, log, aid, last, errs, ev):
        log.finish(aid, "violation", {"errors": errs[:20]})
        rep = self._restore(last)
        atomic_write(self.dir / "STOPPED", dumps({"reason": "protocol_violation_skill_mutation", "event_id": ev["event_id"],
                                                 "errors": errs[:20], "rolled_back_to_index": last["index"], "rollback": rep}))
        raise G.StreamViolation(f"stream {self.sid} stopped at {ev['event_id']}: {errs[:3]}")

    def _event(self, store, log, ex, ev, idx, last, fail, mutate):
        t = datetime.fromisoformat(ev["virtual_time"])
        prev_s = {"layout": last["layout"]}
        prev_u = json.loads(last["usage_json"])
        aid = log.start(ev["event_id"], {"kind": ev["kind"], "virtual_time": ev["virtual_time"]})
        clock = self.n.VirtualClock()
        clock.set(t)
        if ev["kind"] == "task":
            self._fail(fail, "before-episode", ev)
            env_home = os.environ.get("HERMES_HOME")
            try:
                if ex.mode == "agent-scripted":
                    os.environ["HERMES_HOME"] = str(self.home)
                with self.n.home(self.home):
                    res = ex.run(event=ev, attempt_id=aid, home=self.home, clock=clock,
                                 fail_after_views=1 if fail.get("point") == "during-episode" and fail.get("event_id") in (ev["event_id"], None) else None)
            finally:
                if env_home is not None:
                    os.environ["HERMES_HOME"] = env_home
            if mutate is not None:
                mutate(self.home, ev)                        # test hook: a failed guard / rogue write
            self._fail(fail, "after-episode", ev)
            s, u_text, new_u = self._state()
            errs = G.content_errors(s, self.contents)
            e2, tele = G.episode_errors(prev_u, new_u, prev_s["layout"], s["layout"], ev["virtual_time"])
            errs += e2
            if errs:
                self._violation(log, aid, last, errs, ev)
            body = {"kind": "task", "episode": res, "telemetry_changes": tele}
        else:
            self._fail(fail, "before-pass", ev)
            with self.n.home(self.home), self.n.bind(clock, self.n.su):
                counts = self.n.cur.apply_automatic_transitions(now=t)
            self._fail(fail, "during-pass", ev)
            s, u_text, new_u = self._state()
            errs = G.content_errors(s, self.contents)
            e2, trans, moves, ref = G.pass_errors(prev_u, new_u, prev_s["layout"], s["layout"], t)
            errs += e2
            if errs:
                self._violation(log, aid, last, errs, ev)
            pinned = sorted(k for k, r in new_u.items() if r.get("pinned"))
            body = {"kind": "pass", "pass_index": ev["pass_index"],
                    "pre_identity": {"layout_sha256": last["layout_sha256"], "usage_sha256": last["usage_sha256"]},
                    "post_identity": {"layout_sha256": G.layout_sha(s["layout"]), "usage_sha256": sha256_bytes(u_text.encode())},
                    "eligible": sorted(set(self.corpus.slugs) - set(pinned)), "protected": pinned,
                    "newly_stale": sorted(a for a, f, to in trans if to == "stale"),
                    "reactivated": sorted(a for a, f, to in trans if f == "stale" and to == "active"),
                    "archived": sorted(a for a, f, to in trans if to == "archived"),
                    "filesystem_moves": [list(m) for m in moves], "reference_parity": True,
                    "native_counts": {k: v for k, v in counts.items() if isinstance(v, (int, str))}}
            self._fail(fail, "after-pass", ev)
        rec = {**body, "event_id": ev["event_id"], "event_index": idx, "attempt_id": aid, "t": ev["virtual_time"],
               "layout": s["layout"], "layout_sha256": G.layout_sha(s["layout"]), "usage_json": u_text,
               "usage_sha256": sha256_bytes(u_text.encode()), "stream_id": self.sid}
        hook = (lambda: self._fail(fail, "during-checkpoint-publication", ev))
        committed = store.commit(rec, fail_between=hook)
        self._fail(fail, "after-checkpoint", ev)
        log.finish(aid, "completed", {"checkpoint_index": committed["index"]})
        return committed

    # ------------------------------------------------------------------ terminal state
    def _terminal(self, store) -> dict:
        chain = store.load_chain()
        last = chain[-1]
        usage = json.loads(last["usage_json"])
        archived = sorted(s for s, loc in last["layout"].items() if loc == "archived")
        if archived != sorted(s for s, r in usage.items() if r.get("state") == "archived"):
            raise StreamError("terminal layout and usage archive states disagree")
        passes = [{"event_id": c["event_id"], "t": c["t"], "newly_stale": c["newly_stale"], "reactivated": c["reactivated"],
                   "archived": c["archived"]} for c in chain if c["kind"] == "pass"]
        tasks = [c for c in chain if c["kind"] == "task"]
        demand, viewed = {}, {}
        for c in tasks:
            demand[c["episode"]["demand_family"]] = demand.get(c["episode"]["demand_family"], 0) + 1
            for v in c["episode"]["viewed"]:
                viewed[v["skill"]] = viewed.get(v["skill"], 0) + (1 if v["success"] else 0)
        rec = {"schema": "rq2-native-state-record-v1", "kind": "m7b-stream",
               "terminal_virtual_time": self.sched["terminal_virtual_time"], "archived": archived,
               "usage_json": last["usage_json"], "hermes_commit": HERMES_COMMIT,
               "provenance": {"stream_id": self.sid, "replicate": self.r, "replicate_seed": self.sched["replicate_seed"],
                              "config_sha256": self.cfg.config_sha256, "schedule_sha256": self.sched["schedule_sha256"],
                              "pool_kind": self.pool["kind"], "root_state_id": self.root_m["state_id"],
                              "committed_events": len(chain) - 1,
                              "pass_log_sha256": sha256_bytes(canonical_bytes(passes)), "passes": passes,
                              "demand_by_family": dict(sorted(demand.items())), "native_view_events_by_skill": dict(sorted(viewed.items())),
                              "usefulness": "not measured in streams", "designation": self.cfg.designation,
                              "banner": DESIGNATION_BANNER,
                              "decided_by": "agent.curator.apply_automatic_transitions (genuine Hermes 0.22.5) on stream telemetry"}}
        validate_native_record(rec, self.corpus)
        data = dumps(rec)
        p = self.dir / "terminal-native-record.json"
        if p.exists() and p.read_bytes() != data:
            raise StreamError("an existing terminal record differs from the recomputed one")
        atomic_write(p, data)
        run = {"stream_id": self.sid, "chain_head_sha256": store.pointer()["sha256"], "checkpoints": len(chain),
               "attempts": AttemptLog(self.dir, self.sid).summary(), "terminal_record_sha256": sha256_bytes(data)}
        atomic_write(self.dir / "run-summary.json", dumps(run))
        return {"record": rec, "record_sha256": sha256_bytes(data), "run": run}
