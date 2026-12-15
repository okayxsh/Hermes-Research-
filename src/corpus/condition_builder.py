"""RQ2 M7A library-state construction with GENUINE Hermes 0.22.5 mechanisms (no model inference).

Pieces:
  * NativeHermes   - thin handle on the real Hermes modules (imported by the caller from the verified commit zip):
                     tools.skill_usage (adopt_skill, archive_skill, set_pinned, usage file), tools.skills_tool
                     (skills_list, skill_view, _skill_view_with_bump), agent.prompt_builder (native skill index),
                     agent.curator (apply_automatic_transitions), hermes_constants home override.
  * StateStore     - content-addressed store of committed states (manifest.json + usage.json) inside an RQ2 runtime
                     root; commits are staged and atomically renamed; manifest.json is written LAST; loads re-validate.
  * StateBuilder   - one reusable, disposable build home per content variant. Each build: reset to the variant's base
                     (native re-adoption at the virtual epoch, as M3 L2), apply the plan with native operations under the
                     bound virtual clock (archive_skill) or restore a supplied native record (NATIVE: layout + usage bytes,
                     never re-decided), observe the tree, verify with native discovery (index, skills_list, skill_view
                     without telemetry), assemble + validate the manifest, commit, and ALWAYS reset the home.
  * materialize()  - restore a committed state into a disposable evaluation home (renames, verified bytes, usage bytes,
                     stale prompt snapshot removed) and verify it natively.
  * synthetic_native_record() - a SYNTHETIC native fixture for tests: scripted view events (no model) followed by genuine
                     native curator passes; Hermes decides the archive set. Never usable for experiments.
Every write is confined to the runtime root (inside rq2-workspace/runtime). The corpus, RQ1 and historical evidence are
only read.
"""
from __future__ import annotations

import json, os, re, shutil, time, uuid
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

from corpus.library_state import (ELIGIBILITY_RULE, Corpus, Plan, StateConfig, StateError, eligible,
                                  validate_against_corpus, validate_native_record)
from corpus.state_manifest import (EXCLUDED_BOOKKEEPING, SCHEMA, canonical_bytes, canonical_usage_sha256, finalize,
                                   sha256_bytes)

HERMES_COMMIT = "bf0203a794a07aac3ff764972ab9087baa4e4f4e"
HERMES_ZIP = ".cache/hermes-bf0203a7.zip"
HOME_CONFIG = ("curator:\n  enabled: false\n  consolidate: false\nskills:\n  creation_nudge_interval: 0\n"
               "agent:\n  environment_probe: false\ntools:\n  tool_search:\n    enabled: \"off\"\n")
INDEX_ROW = re.compile(r"^    - ([A-Za-z0-9_.-]+)(?::|$)", re.M)
FAIL_POINTS = ("after-reset", "mid-archive", "after-verify", "before-commit")
NATIVE_DOT_DIRS = (".archive", ".locks")       # native archive dir; native file-lock dir created by archive_skill


class InjectedFailure(RuntimeError):
    """Raised only by tests through fail_at (simulated interruption)."""


def safe_root(ws: Path, root: Path) -> Path:
    ws, r = Path(ws).resolve(), Path(root)
    if r.is_symlink():
        raise StateError(f"runtime root may not be a symlink: {r}")
    r = r.resolve()
    try:
        r.relative_to((ws / "runtime").resolve())
    except ValueError:
        raise StateError(f"state construction is only permitted under {ws / 'runtime'} (got {r})") from None
    return r


def _inside(root: Path, p: Path) -> Path:
    rp = p.resolve() if not p.is_symlink() else p.parent.resolve() / p.name
    rp.relative_to(root)
    return rp


def _throttle(i: int):
    if i % 10 == 0:
        time.sleep(0.3)                     # laptop: pace small-file writes


# ------------------------------------------------------------------ genuine Hermes handle
class NativeHermes:
    def __init__(self):
        import tools.skill_usage as su
        import tools.skills_tool as st
        import agent.curator as cur
        from agent.prompt_builder import build_skills_system_prompt
        from hermes_constants import set_hermes_home_override, reset_hermes_home_override
        from workload.virtual_clock import EPOCH, VirtualClock, bind_native_clock
        self.su, self.st, self.cur, self.pb = su, st, cur, build_skills_system_prompt
        self._set, self._reset = set_hermes_home_override, reset_hermes_home_override
        self.EPOCH, self.VirtualClock, self.bind = EPOCH, VirtualClock, bind_native_clock
        self.identity = {"hermes_commit": HERMES_COMMIT, "hermes_zip": HERMES_ZIP,
                         "skill_usage_module": getattr(su, "__file__", "")[-40:].replace("\\", "/")}

    @contextmanager
    def home(self, path: Path):
        tok = self._set(str(path))
        try:
            yield
        finally:
            self._reset(tok)

    def clock_at(self, day: float):
        c = self.VirtualClock()
        c.set(self.EPOCH + timedelta(days=day))
        return c

    def discovery(self, skills_dir: Path, slugs: list) -> dict:
        """Native discovery of the CURRENT home (caller holds home()): index rows, skills_list, skill_view (no bump)."""
        prompt = self.pb(skills_dir_override=skills_dir)
        indexed = sorted(set(INDEX_ROW.findall(prompt)))
        listed = sorted({s.get("name") for s in json.loads(self.st.skills_list()).get("skills", [])})
        viewable = sorted(s for s in slugs if json.loads(self.st.skill_view(s)).get("success") is True)
        return {"prompt": prompt, "indexed": indexed, "listed": listed, "viewable": viewable}


# ------------------------------------------------------------------ store
class StateStore:
    def __init__(self, ws: Path, root: Path, corpus: Corpus):
        self.root = safe_root(ws, root)
        self.corpus = corpus
        (self.root / "states").mkdir(parents=True, exist_ok=True)
        (self.root / "staging").mkdir(parents=True, exist_ok=True)

    def new_staging(self) -> Path:
        d = self.root / "staging" / uuid.uuid4().hex
        d.mkdir()
        return d

    def incomplete(self) -> list:
        return sorted(p.name for p in (self.root / "staging").iterdir() if p.is_dir())

    def discard_incomplete(self) -> list:
        gone = []
        for p in (self.root / "staging").iterdir():
            if p.is_dir() and not (p / "manifest.json").exists():
                shutil.rmtree(_inside(self.root, p))
                gone.append(p.name)
        return gone

    def ids(self) -> list:
        return sorted(p.name for p in (self.root / "states").iterdir() if p.is_dir())

    def commit(self, stage: Path, manifest: dict, usage_bytes: bytes) -> dict:
        stage = _inside(self.root, stage)
        (stage / "usage.json").write_bytes(usage_bytes)
        (stage / "manifest.json").write_bytes(json.dumps(manifest, indent=1, sort_keys=True).encode("utf-8") + b"\n")
        final = self.root / "states" / manifest["state_id"]
        if final.exists():
            existing, _ = self.load(manifest["state_id"])
            if existing != manifest:
                raise StateError(f"state id collision with different content: {manifest['state_id']}")
            shutil.rmtree(stage)
            return existing
        os.replace(stage, final)
        return manifest

    def load(self, state_id: str):
        d = self.root / "states" / state_id
        try:
            m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
            usage = (d / "usage.json").read_bytes()
        except (OSError, ValueError) as e:
            raise StateError(f"state {state_id} unreadable or incomplete: {type(e).__name__}") from e
        errs = validate_against_corpus(m, self.corpus)
        if m.get("state_id") != state_id:
            errs.append("directory name differs from state_id")
        if sha256_bytes(usage) != m["usage"]["raw_sha256"] or canonical_usage_sha256(usage) != m["usage"]["canonical_sha256"]:
            errs.append("usage snapshot differs from the manifest")
        if errs:
            raise StateError(f"state {state_id} failed validation: {errs[:4]}")
        return m, usage


# ------------------------------------------------------------------ builder
class StateBuilder:
    def __init__(self, ws: Path, runtime_root: Path, corpus: Corpus, cfg: StateConfig, native: NativeHermes):
        self.ws, self.root = Path(ws).resolve(), safe_root(ws, runtime_root)
        self.corpus, self.cfg, self.n = corpus, cfg, native
        self.store = StateStore(ws, self.root / "store", corpus)
        zip_path = self.ws / HERMES_ZIP
        self.hermes = {"hermes_commit": HERMES_COMMIT, "hermes_zip": HERMES_ZIP,
                       "hermes_zip_sha256": sha256_bytes(zip_path.read_bytes()) if zip_path.is_file() else None}

    # ---- homes
    def _home(self, variant: str) -> Path:
        return self.root / "build" / variant / "home"

    def _base_file(self, variant: str) -> Path:
        return self.root / "build" / variant / "base-usage.json"

    def _dirty(self, variant: str) -> Path:
        return self.root / "build" / variant / "BUILD_IN_PROGRESS"

    def prepare_base(self, variant: str) -> dict:
        """Create (once) the variant's base: corpus files + native re-adoption at the epoch + native pins (protected)."""
        home, base = self._home(variant), self._base_file(variant)
        if base.exists():
            return {"variant": variant, "created": False, "base_usage_sha256": sha256_bytes(base.read_bytes())}
        if home.exists():
            raise StateError(f"build home for {variant} exists without a base record: rebuild in a fresh runtime root")
        (home / "skills").mkdir(parents=True)
        (home / "config.yaml").write_text(HOME_CONFIG, encoding="utf-8")
        for i, s in enumerate(self.corpus.slugs, 1):
            (home / "skills" / s).mkdir()
            with open(home / "skills" / s / "SKILL.md", "xb") as f:
                f.write(self.corpus.text(s, variant).encode("utf-8"))
            _throttle(i)
        with self.n.home(home):
            self.n.su.save_usage({})
            clock = self.n.clock_at(0)
            with self.n.bind(clock, self.n.su):
                for s in self.corpus.slugs:
                    ok, msg = self.n.su.adopt_skill(s)
                    if not ok:
                        raise StateError(f"native adopt failed for {s}: {msg}")
                    time.sleep(0.01)
                for s in self.cfg.protected:
                    if not self.n.su.set_pinned(s, True):
                        raise StateError(f"native pin failed for protected skill {s}")
            raw = self.n.su._usage_file().read_bytes()
        base.write_bytes(raw)
        return {"variant": variant, "created": True, "base_usage_sha256": sha256_bytes(raw)}

    def _reset(self, variant: str) -> None:
        """Return the build home to its base exactly; refuse on unexpected content (no silent repair)."""
        home = self._home(variant)
        sk, arch = home / "skills", home / "skills" / ".archive"
        known = set(self.corpus.slugs)
        if arch.exists():
            for p in sorted(arch.iterdir()):
                if p.name not in known:
                    raise StateError(f"unexpected archived entry {p.name} in build home")
                _inside(self.root, p).rename(_inside(self.root, sk / p.name))
        dot = sorted(p.name for p in sk.iterdir() if p.is_dir() and p.name.startswith(".") and p.name not in NATIVE_DOT_DIRS)
        if dot:
            raise StateError(f"unexpected hidden directories in build home: {dot}")
        dirs = sorted(p.name for p in sk.iterdir() if p.is_dir() and not p.name.startswith("."))
        if dirs != sorted(known):
            raise StateError(f"build home skill set differs from the corpus: {sorted(set(dirs) ^ known)[:5]}")
        for s in self.corpus.slugs:
            if (sk / s / "SKILL.md").read_bytes() != self.corpus.text(s, variant).encode("utf-8"):
                raise StateError(f"build home content mutated: {s} (rebuild from the verified corpus)")
        (sk / ".usage.json").write_bytes(self._base_file(variant).read_bytes())
        snap = home / ".skills_prompt_snapshot.json"
        if snap.exists():
            _inside(self.root, snap).unlink()

    def _observe(self, variant: str) -> dict:
        sk = self._home(variant) / "skills"
        obs = {}
        for s in self.corpus.slugs:
            live, arc = sk / s / "SKILL.md", sk / ".archive" / s / "SKILL.md"
            if live.exists() == arc.exists():
                raise StateError(f"{s}: must exist in exactly one location (live xor archived)")
            p = live if live.exists() else arc
            text = p.read_bytes().decode("utf-8")
            from corpus.library_state import skill_hashes
            obs[s] = {"location": "live" if live.exists() else "archived", "family": self.corpus.family[s],
                      "content_variant": variant, **skill_hashes(text)}
        return obs

    def _check_plan(self, plan: Plan) -> None:
        if plan.condition not in ("FULL", "EMPTY", "BLANKED", "FAMILY_REMOVED", "NATIVE", "RANDOM_K"):
            raise StateError(f"unknown condition {plan.condition!r}")
        unknown = [a for a in plan.archived if a not in self.corpus.texts]
        if unknown:
            raise StateError(f"unknown skill identifiers: {unknown}")
        if list(plan.archived) != sorted(set(plan.archived)):
            raise StateError("plan archived list must be sorted and distinct")
        prot = set(plan.archived) & set(self.cfg.protected)
        if prot:
            raise StateError(f"unauthorised archival of protected skills: {sorted(prot)}")
        if not set(plan.archived) <= set(eligible(self.corpus, self.cfg)):
            raise StateError("plan archives skills outside the eligible population")
        if (plan.condition == "BLANKED") != (plan.variant == "blanked"):
            raise StateError("only BLANKED uses the blanked content variant (and it must)")
        if plan.condition == "BLANKED" and plan.archived:
            raise StateError("BLANKED may not be combined with archival")
        if (plan.condition == "NATIVE") != (plan.usage_source == "native-record"):
            raise StateError("only NATIVE restores a native record (and it must)")
        if plan.condition == "RANDOM_K" and (not plan.random or not plan.matched_native_state_id):
            raise StateError("RANDOM_K requires random metadata and a matched NATIVE state")

    def build(self, plan: Plan, *, fail_at: str | None = None) -> dict:
        self._check_plan(plan)
        if fail_at is not None and fail_at not in FAIL_POINTS:
            raise StateError(f"unknown fail point {fail_at!r}")
        variant = plan.variant
        self.prepare_base(variant)
        dirty = self._dirty(variant)
        if dirty.exists():
            raise StateError(f"build home {variant} was left mid-build; inspect and rebuild in a fresh runtime root")
        home = self._home(variant)
        stage = self.store.new_staging()
        dirty.write_text(stage.name, encoding="utf-8")
        reset_ok = False
        try:
            with self.n.home(home):
                self._reset(variant)
                if fail_at == "after-reset":
                    raise InjectedFailure(fail_at)
                arch_day = self.cfg.archive_virtual_day
                if plan.usage_source == "native-record":
                    rec = validate_native_record(plan.native_record, self.corpus)
                    for s in plan.archived:
                        (home / "skills" / ".archive").mkdir(exist_ok=True)
                        _inside(self.root, home / "skills" / s).rename(_inside(self.root, home / "skills" / ".archive" / s))
                    (home / "skills" / ".usage.json").write_bytes(plan.native_record["usage_json"].encode("utf-8"))
                    vt = {"epoch": self.n.EPOCH.isoformat(), "terminal_virtual_time": plan.native_record["terminal_virtual_time"]}
                else:
                    clock = self.n.clock_at(arch_day)
                    with self.n.bind(clock, self.n.su):
                        for i, s in enumerate(plan.archived):
                            ok, msg = self.n.su.archive_skill(s)
                            if not ok or not (home / "skills" / ".archive" / s / "SKILL.md").exists():
                                raise StateError(f"native archive_skill failed for {s}: {msg}")
                            if fail_at == "mid-archive" and i == len(plan.archived) // 2:
                                raise InjectedFailure(fail_at)
                    vt = {"epoch": self.n.EPOCH.isoformat(),
                          "archive_virtual_time": clock.now_iso() if plan.archived else None}
                usage_bytes = (home / "skills" / ".usage.json").read_bytes()
                obs = self._observe(variant)
                available = sorted(s for s, r in obs.items() if r["location"] == "live")
                disc = self.n.discovery(home / "skills", self.corpus.slugs)
                if (home / "skills" / ".usage.json").read_bytes() != usage_bytes:
                    raise StateError("native verification changed usage telemetry (must be read-only)")
                if not (disc["indexed"] == disc["listed"] == disc["viewable"] == available):
                    raise StateError(f"native discovery disagrees with the layout: indexed {len(disc['indexed'])}, "
                                     f"listed {len(disc['listed'])}, viewable {len(disc['viewable'])}, available {len(available)}")
                if fail_at == "after-verify":
                    raise InjectedFailure(fail_at)
            manifest = assemble_manifest(plan, self.corpus, self.cfg, obs, usage_bytes, disc, vt, self.hermes)
            errs = validate_against_corpus(manifest, self.corpus)
            if sorted(plan.archived) != manifest["archived"]:
                errs.append("built archived set differs from the plan")
            if errs:
                raise StateError(f"built state failed validation: {errs[:4]}")
            if fail_at == "before-commit":
                raise InjectedFailure(fail_at)
            committed = self.store.commit(stage, manifest, usage_bytes)
            return committed
        finally:
            with self.n.home(home):
                self._reset(variant)
            reset_ok = True
            if reset_ok:
                dirty.unlink()

    # ---- synthetic native fixture (tests only)
    def synthetic_native_record(self, views: dict, pass_days: list, terminal_day: float) -> dict:
        """Scripted view events (no model) + GENUINE native curator passes; Hermes decides what is archived.
        Designated synthetic: a state built from it can never pass require_experimental()."""
        unknown = [s for s in views if s not in self.corpus.texts]
        if unknown or any(d > terminal_day for d in pass_days):
            raise StateError(f"bad fixture schedule (unknown {unknown[:3]})")
        self.prepare_base("original")
        home = self._home("original")
        dirty = self._dirty("original")
        if dirty.exists():
            raise StateError("build home left mid-build")
        dirty.write_text("synthetic-native-fixture", encoding="utf-8")
        events = sorted([(d, 0, s) for s, ds in views.items() for d in ds] + [(d, 1, None) for d in pass_days])
        try:
            with self.n.home(home):
                self._reset("original")
                clock = self.n.clock_at(0)
                counts = []
                with self.n.bind(clock, self.n.su):
                    for i, (day, kind, s) in enumerate(events):
                        clock.set(self.n.EPOCH + timedelta(days=day))
                        if kind == 0:
                            r = json.loads(self.n.st._skill_view_with_bump({"name": s}, task_id=f"m7a-fixture-{i}"))
                            if r.get("success") is not True:
                                raise StateError(f"fixture view of {s} at day {day} failed (archived earlier?)")
                        else:
                            counts.append({"day": day, **{k: v for k, v in self.n.cur.apply_automatic_transitions(
                                now=clock.now()).items() if isinstance(v, (int, str))}})
                    clock.set(self.n.EPOCH + timedelta(days=terminal_day))
                usage_text = (home / "skills" / ".usage.json").read_text(encoding="utf-8")
                arch_dir = home / "skills" / ".archive"
                archived = sorted(p.name for p in arch_dir.iterdir() if p.is_dir()) if arch_dir.exists() else []
        finally:
            with self.n.home(home):
                self._reset("original")
            dirty.unlink()
        rec = {"schema": "rq2-native-state-record-v1", "kind": "synthetic-native-fixture",
               "terminal_virtual_time": (self.n.EPOCH + timedelta(days=terminal_day)).isoformat(),
               "archived": archived, "usage_json": usage_text, "hermes_commit": HERMES_COMMIT,
               "provenance": {"activity": "scripted skill_view events (no model)", "views": {k: list(v) for k, v in sorted(views.items())},
                              "pass_days": list(pass_days), "pass_counts": counts,
                              "decided_by": "agent.curator.apply_automatic_transitions (genuine Hermes 0.22.5)"}}
        validate_native_record(rec, self.corpus)
        return rec

    # ---- materialization into an evaluation home
    def materialize(self, state_id: str, eval_home: Path) -> dict:
        m, usage = self.store.load(state_id)
        eval_home = _inside(self.root, Path(eval_home))
        if not str(eval_home.relative_to(self.root)).replace("\\", "/").startswith("eval/"):
            raise StateError("evaluation homes must live under <runtime root>/eval/")
        sk, arch = eval_home / "skills", eval_home / "skills" / ".archive"
        if not sk.exists():
            sk.mkdir(parents=True)
            (eval_home / "config.yaml").write_text(HOME_CONFIG, encoding="utf-8")
        known = set(self.corpus.slugs)
        for base in (sk, arch):
            if base.exists():
                bad = [p.name for p in base.iterdir() if p.is_dir() and p.name not in NATIVE_DOT_DIRS and p.name not in known]
                if bad:
                    raise StateError(f"evaluation home contains unknown skills: {bad[:3]}")
        writes = renames = 0
        for i, (s, r) in enumerate(sorted(m["skills"].items()), 1):
            want = (sk if r["location"] == "live" else arch) / s
            other = (arch if r["location"] == "live" else sk) / s
            if other.exists() and not want.exists():
                want.parent.mkdir(parents=True, exist_ok=True)
                _inside(self.root, other).rename(_inside(self.root, want))
                renames += 1
            data = self.corpus.text(s, r["content_variant"]).encode("utf-8")
            f = want / "SKILL.md"
            if not f.exists() or f.read_bytes() != data:
                want.mkdir(parents=True, exist_ok=True)
                f.write_bytes(data)
                writes += 1
                _throttle(writes)
        (sk / ".usage.json").write_bytes(usage)
        snap = eval_home / ".skills_prompt_snapshot.json"
        if snap.exists():
            _inside(self.root, snap).unlink()
        with self.n.home(eval_home):
            disc = self.n.discovery(sk, self.corpus.slugs)
            after = (sk / ".usage.json").read_bytes()
        errs = []
        for s, r in m["skills"].items():
            p = (sk if r["location"] == "live" else arch) / s / "SKILL.md"
            if not p.exists() or sha256_bytes(p.read_bytes()) != r["skill_md_sha256"]:
                errs.append(f"{s}: materialized bytes/location differ")
        if after != usage:
            errs.append("usage changed during verification")
        if not (disc["indexed"] == disc["listed"] == disc["viewable"] == m["available"]):
            errs.append("native discovery of the evaluation home differs from the state's available set")
        if sha256_bytes(disc["prompt"].encode("utf-8")) != m["native_verification"]["index_sha256"]:
            errs.append("native index text differs from the one recorded at build time (stale or altered)")
        if errs:
            raise StateError(f"materialization of {state_id} failed verification: {errs[:4]}")
        return {"state_id": state_id, "writes": writes, "renames": renames, "available": len(m["available"]),
                "index_sha256": m["native_verification"]["index_sha256"]}


def assemble_manifest(plan: Plan, corpus: Corpus, cfg: StateConfig, obs: dict, usage_bytes: bytes, disc: dict,
                      vt: dict, hermes: dict) -> dict:
    archived = sorted(s for s, r in obs.items() if r["location"] == "archived")
    m = {
        "schema": SCHEMA, "designation": cfg.designation, "condition": plan.condition,
        "condition_params": plan.params, "parent_state_id": plan.parent_state_id,
        "matched_native_state_id": plan.matched_native_state_id,
        "source": {"corpus_id": corpus.corpus_id, "corpus_manifest": "manifests/M2_SKILL_IMPORT_MANIFEST.json",
                   "corpus_manifest_sha256": corpus.m2_manifest_sha256, **hermes},
        "skills": obs, "available": sorted(s for s, r in obs.items() if r["location"] == "live"), "archived": archived,
        "protected": list(cfg.protected), "eligible": eligible(corpus, cfg), "eligibility_rule": ELIGIBILITY_RULE,
        "archived_count": len(archived),
        "usage": {"canonical_sha256": canonical_usage_sha256(usage_bytes), "raw_sha256": sha256_bytes(usage_bytes),
                  "records": len(json.loads(usage_bytes)), "source": plan.usage_source,
                  "note": "telemetry snapshot identity; RANDOM_K/EMPTY/FAMILY_REMOVED carry the re-adopted base (no stream history)"},
        "virtual_time": vt,
        "random": plan.random,
        "native_source": None if plan.native_record is None else {
            "kind": plan.native_record["kind"], "record_sha256": sha256_bytes(canonical_bytes(plan.native_record)),
            "terminal_virtual_time": plan.native_record["terminal_virtual_time"],
            "decided_by": plan.native_record["provenance"].get("decided_by")},
        "config": cfg.summary(),
        "excluded_bookkeeping": list(EXCLUDED_BOOKKEEPING),
        "native_verification": {"index_sha256": sha256_bytes(disc["prompt"].encode("utf-8")), "index_rows": len(disc["indexed"]),
                                "index_empty": disc["prompt"] == "", "skills_list": len(disc["listed"]),
                                "skill_view_ok": len(disc["viewable"]),
                                "skill_view_refused": len(corpus.slugs) - len(disc["viewable"]),
                                "method": "agent.prompt_builder.build_skills_system_prompt + tools.skills_tool.skills_list "
                                          "+ tools.skills_tool.skill_view (no telemetry bump)"},
        "token_parity": "not measured (no Gemma tokenizer offline)" if plan.condition == "BLANKED" else None,
    }
    return finalize(m)
