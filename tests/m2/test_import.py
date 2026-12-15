"""M2 importer + native validation tests (stdlib unittest; real Hermes 0.22.5 code; no model, no network).

Run ONLY via scripts/m2/run_m2_tests.py, which sets an isolated HERMES_HOME per process.
  mode A = pure importer checks + CLEAN STARTING LIBRARY (import, adopt, inspect; NO skill_view)
  mode B = DISPOSABLE COPY (import, adopt, then skill_view all 50 + archive/restore fixture) and a
           repeatability comparison against mode A's snapshot.
Every check records input / expected / observed / verdict to results.jsonl.
"""
import hashlib, json, os, sys, time, unittest
from datetime import datetime, timezone
from pathlib import Path

MODE = os.environ["RQ2_M2_MODE"]
OUT = Path(os.environ["RQ2_M2_OUT"])
REF = Path(os.environ["RQ2_M2_REF"]) if os.environ.get("RQ2_M2_REF") else None
WS = Path(os.environ["RQ2_WS"])
HOME = Path(os.environ["HERMES_HOME"])
SKILLS = HOME / "skills"
LIB = WS / "library" / "rq1-native-v1" / "skills"
EXPECTED_DIGEST = os.environ["RQ2_M2_LIBRARY_DIGEST"]
RESULTS = []

from corpus import importer as imp                       # noqa: E402
import tools.skill_usage as su                            # noqa: E402
import tools.skills_tool as st                            # noqa: E402
import tools.skills_tool_dedup as dedup                   # noqa: E402
from tools.skill_manager_tool import _validate_name, _validate_frontmatter, _validate_content_size  # noqa: E402

PKGS, STATS = imp.build_all(WS)
BY_SLUG = {p["slug"]: p for p in PKGS}
INPUT_FILES = [imp.SOURCE_POOL_REL, imp.LIBRARIES_REL]
INPUT_HASHES_BEFORE = {r: hashlib.sha256((WS / r).read_bytes()).hexdigest() for r in INPUT_FILES}


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def import_into_home() -> None:
    """Copy the generated packages into the isolated home (paced, sequential, refuses overwrite)."""
    assert "rq2-workspace" in str(HOME.resolve()), "HERMES_HOME must be inside the RQ2 workspace"
    SKILLS.mkdir(parents=True, exist_ok=True)
    for i, p in enumerate(sorted(PKGS, key=lambda p: p["slug"]), 1):
        d = SKILLS / p["slug"]
        d.mkdir()
        with open(d / "SKILL.md", "xb") as f:
            f.write((LIB / p["slug"] / "SKILL.md").read_bytes())
        if i % 10 == 0:
            time.sleep(0.5)


def listed() -> list:
    return json.loads(st.skills_list()).get("skills", [])


def body_of(content: str) -> str:
    """Body after the closing frontmatter fence (content is the full SKILL.md text)."""
    if not content.startswith("---\n"):
        return content
    end = content.index("\n---\n", 3)
    return content[end + len("\n---\n"):]


class Base(unittest.TestCase):
    maxDiff = None

    def check(self, tid, title, inp, expected, observed, note=""):
        ok = expected == observed
        RESULTS.append({"id": tid, "mode": MODE, "title": title, "input": inp, "expected": expected,
                        "observed": observed, "verdict": "PASS" if ok else "FAIL", "note": note})
        self.assertEqual(expected, observed, f"{tid} {title}")

    def observe(self, tid, title, inp, observed, note=""):
        RESULTS.append({"id": tid, "mode": MODE, "title": title, "input": inp, "expected": None,
                        "observed": observed, "verdict": "OBSERVED", "note": note})


def setUpModule():
    import_into_home()


# ============================== mode A ==============================
@unittest.skipUnless(MODE == "A", "mode A only")
class A_CleanLibrary(Base):
    def test_A01_deterministic_build(self):
        again, _ = imp.build_all(WS)
        on_disk = [(LIB / p["slug"] / "SKILL.md").read_bytes() == p["skill_md"] for p in PKGS]
        self.check("A01", "two in-memory builds are byte-identical, equal the on-disk library, and the digest is stable",
                   "build_all(ws) x2 vs library/rq1-native-v1",
                   {"rebuild_identical": True, "on_disk_identical": 50, "digest": EXPECTED_DIGEST},
                   {"rebuild_identical": [p["skill_md"] for p in PKGS] == [p["skill_md"] for p in again],
                    "on_disk_identical": sum(on_disk), "digest": imp.library_digest(PKGS)})

    def test_A02_original_body_integrity(self):
        ok = 0
        for p in PKGS:
            m = p["mapping"]
            emb = p["skill_md"][m["added_prefix_bytes"]:]
            ok += (sha(emb) == m["original_body_sha256"] and m["added_suffix_bytes"] == 0
                   and sha(f"TITLE: {m['original_title']}\nBODY: {emb.decode('utf-8')}".encode()) == m["original_text_sha256"])
        self.check("A02", "every package = recorded prefix + ORIGINAL body bytes (nothing appended); title+body recompose "
                   "the original RQ1 text hash", "50 packages", {"intact": 50}, {"intact": ok})

    def test_A03_native_validators(self):
        bad = []
        for p in PKGS:
            c = p["skill_md"].decode("utf-8")
            errs = [_validate_name(p["slug"]), _validate_frontmatter(c, new_skill=True), _validate_content_size(c)]
            d = p["mapping"]["description"]
            if any(errs) or len(d) > imp.NATIVE_DESC_LIMIT or len(p["slug"]) > imp.NATIVE_NAME_MAX:
                bad.append({"slug": p["slug"], "errs": errs, "desc_len": len(d)})
        shortened = sum(p["mapping"]["description_transform"]["shortened"] for p in PKGS)
        self.check("A03", "Hermes's own validators accept every package as a NEW skill (name rule, frontmatter, 60-char "
                   "description budget, size)", "tools.skill_manager_tool._validate_* @bf0203a7",
                   {"invalid": [], "descriptions_shortened": 0}, {"invalid": bad, "descriptions_shortened": shortened})

    def test_A03b_shortening_rule(self):
        long_title = "Collect several household objects and then carefully move all of them to the destination"
        d, rule = imp.describe(long_title)
        self.check("A03b", "deterministic word-boundary shortening for titles over 60 chars (not triggered by the RQ1 corpus)",
                   long_title, {"len_ok": True, "word_boundary": True, "rule": "word_boundary_cut", "repeatable": True},
                   {"len_ok": len(d) <= 60, "word_boundary": long_title.startswith(d) and long_title[len(d)] == " ",
                    "rule": rule["rule"], "repeatable": imp.describe(long_title) == (d, rule)})

    def test_A04_provenance_mapping(self):
        maps = [p["mapping"] for p in PKGS]
        need = {"slug", "source_skill_id", "pool_index", "task_family", "source_task_id", "original_title",
                "original_text_sha256", "original_body_sha256", "description", "description_transform",
                "skill_md_sha256", "historical_provenance", "rq1_library_membership", "duplicate_title_group_size"}
        self.check("A04", "provenance mapping complete: unique slugs and source ids, duplicate titles visible, never "
                   "labelled as natively Hermes-generated", "50 mappings",
                   {"rows": 50, "missing_fields": 0, "unique_slugs": 50, "unique_source_ids": 50,
                    "duplicate_title_groups": 9, "natively_generated_by_hermes_any": False,
                    "slug_derived_from_id": 50},
                   {"rows": len(maps), "missing_fields": sum(1 for m in maps if not need <= set(m)),
                    "unique_slugs": len({m["slug"] for m in maps}), "unique_source_ids": len({m["source_skill_id"] for m in maps}),
                    "duplicate_title_groups": len(STATS["duplicate_title_groups"]),
                    "natively_generated_by_hermes_any": any(m["historical_provenance"]["natively_generated_by_hermes"] for m in maps),
                    "slug_derived_from_id": sum(m["slug"] == "rq1-" + m["source_skill_id"][6:] for m in maps)})

    def test_A05_to_A09_import_adopt_clean_state(self):
        # A05 discovery before adoption (listing never touches telemetry: M1 T01)
        names = sorted(s["name"] for s in listed())
        descs = {s["name"]: s.get("description") for s in listed()}
        self.check("A05", "all 50 packages are discoverable via native skills_list with the recorded descriptions",
                   "fresh home + 50 packages", {"count": 50, "names_match": True, "descriptions_match": True,
                                               "usage_file_created_by_listing": False},
                   {"count": len(names), "names_match": names == sorted(BY_SLUG),
                    "descriptions_match": all(descs.get(s) == BY_SLUG[s]["mapping"]["description"] for s in BY_SLUG),
                    "usage_file_created_by_listing": su._usage_file().exists()})
        # A06 unmanaged before adoption
        unmanaged = set(su.list_unmanaged_skill_names())
        self.check("A06", "before adoption all 50 are unmanaged (invisible to the curator)", "no .usage.json",
                   {"managed": 0, "unmanaged_rq1": 50},
                   {"managed": len(su.list_agent_created_skill_names()), "unmanaged_rq1": len(unmanaged & set(BY_SLUG))})
        # A07 adoption (native mechanism), timestamps recorded separately
        adoption = {}
        for slug in sorted(BY_SLUG):
            t0 = datetime.now(timezone.utc).isoformat()
            ok, msg = su.adopt_skill(slug)
            adoption[slug] = {"ok": ok, "message": msg, "called_at_utc": t0}
            time.sleep(0.1)
        managed = set(su.list_agent_created_skill_names())
        self.check("A07", "native adopt_skill succeeds for all 50 and makes them curator-managed",
                   "skill_usage.adopt_skill(slug) x50", {"adopt_ok": 50, "managed": 50, "curated_report_rows": 50},
                   {"adopt_ok": sum(a["ok"] for a in adoption.values()), "managed": len(managed & set(BY_SLUG)),
                    "curated_report_rows": len([r for r in su.curated_report() if r["name"] in BY_SLUG])})
        # A08 clean initial activity state
        usage = su.load_usage()
        clean_fields = {"created_by": "agent", "use_count": 0, "view_count": 0, "last_used_at": None,
                        "last_viewed_at": None, "patch_count": 0, "patch_generation": 0, "last_patched_at": None,
                        "state": "active", "pinned": False, "archived_at": None}
        dirty = [s for s in BY_SLUG if any(usage.get(s, {}).get(k) != v for k, v in clean_fields.items())]
        for s in BY_SLUG:
            adoption[s]["record_created_at"] = usage.get(s, {}).get("created_at")
            adoption[s]["record_first_seen_at"] = usage.get(s, {}).get("first_seen_at")
        self.check("A08", "after adoption every record is clean: no use/view/patch history, active, unpinned; created_by "
                   "is the curator opt-in flag only", "50 adopted records",
                   {"records": 50, "not_clean": [], "extra_records": []},
                   {"records": len([s for s in usage if s in BY_SLUG]), "not_clean": dirty,
                    "extra_records": sorted(set(usage) - set(BY_SLUG))})
        (OUT / "adoption-timestamps.json").write_text(json.dumps(
            {"note": "REAL wall-clock adoption times (created_at written by Hermes). NOT experiment/virtual time.",
             "adoption": adoption}, indent=1), encoding="utf-8")
        self.observe("A08t", "adoption wall-clock span (created_at)", "50 adoptions",
                     {"first": min(a["record_created_at"] for a in adoption.values()),
                      "last": max(a["record_created_at"] for a in adoption.values())},
                     note="recorded separately in adoption-timestamps.json; not the experiment's virtual clock")
        # A09 packages unchanged inside the home; no extra files added by Hermes
        same = sum((SKILLS / s / "SKILL.md").read_bytes() == BY_SLUG[s]["skill_md"] for s in BY_SLUG)
        extra = [str(p.relative_to(SKILLS)) for s in BY_SLUG for p in (SKILLS / s).rglob("*") if p.name != "SKILL.md"]
        self.check("A09", "after import+adoption, packages in the home are byte-identical and no extra files exist",
                   "50 skill dirs", {"identical": 50, "extra_files": []}, {"identical": same, "extra_files": extra})
        snap = {"skills_list": sorted((s["name"], s.get("description")) for s in listed()),
                "records_without_timestamps": {s: {k: v for k, v in usage[s].items() if k not in ("created_at",)}
                                               for s in sorted(BY_SLUG)}}
        (OUT / "clean-library-snapshot.json").write_text(json.dumps(snap, indent=1, default=str), encoding="utf-8")

    def test_A10_inputs_unchanged(self):
        after = {r: hashlib.sha256((WS / r).read_bytes()).hexdigest() for r in INPUT_FILES}
        ro = all(not os.access(WS / r, os.W_OK) for r in INPUT_FILES)
        self.check("A10", "historical M0 inputs used by the importer are unchanged and still read-only", str(INPUT_FILES),
                   {"unchanged": True, "read_only": True, "pool_sha256": imp.SOURCE_POOL_SHA256},
                   {"unchanged": after == INPUT_HASHES_BEFORE, "read_only": ro, "pool_sha256": after[imp.SOURCE_POOL_REL]})


# ============================== mode B ==============================
@unittest.skipUnless(MODE == "B", "mode B only")
class B_DisposableCopy(Base):
    @classmethod
    def setUpClass(cls):
        for slug in sorted(BY_SLUG):
            su.adopt_skill(slug)
            time.sleep(0.05)

    def test_B01_repeatability_vs_clean_library(self):
        ref = json.loads((REF / "clean-library-snapshot.json").read_text(encoding="utf-8"))
        usage = su.load_usage()
        mine = {"skills_list": sorted((s["name"], s.get("description")) for s in listed()),
                "records_without_timestamps": {s: {k: v for k, v in usage[s].items() if k not in ("created_at",)}
                                               for s in sorted(BY_SLUG)}}
        mine = json.loads(json.dumps(mine, default=str))
        self.check("B01", "a second fresh isolated home reproduces the clean adopted library exactly (except real "
                   "adoption timestamps)", "home B vs home A snapshot",
                   {"skills_list_equal": True, "records_equal": True},
                   {"skills_list_equal": mine["skills_list"] == ref["skills_list"],
                    "records_equal": mine["records_without_timestamps"] == ref["records_without_timestamps"]})

    def test_B02_view_all_bodies_match(self):
        dedup.reset_skill_view_dedup()
        bad, served_full_file = [], 0
        for slug in sorted(BY_SLUG):
            r = json.loads(st._skill_view_with_bump({"name": slug}, task_id=f"m2-{slug}"))
            m = BY_SLUG[slug]["mapping"]
            content = r.get("content") or ""
            served_full_file += content.encode("utf-8") == BY_SLUG[slug]["skill_md"]
            body = body_of(content)
            if not (r.get("success") and r.get("name") == slug and r.get("description") == m["description"]
                    and hashlib.sha256(body.encode("utf-8")).hexdigest() == m["original_body_sha256"]):
                bad.append({"slug": slug, "success": r.get("success"), "name": r.get("name")})
            time.sleep(0.05)
        self.check("B02", "native skill_view opens all 50; served body is byte-identical to the original RQ1 body",
                   "skill_view x50 (disposable home)", {"failed": [], "served_full_file_unchanged": 50},
                   {"failed": bad, "served_full_file_unchanged": served_full_file},
                   note="served content == full SKILL.md bytes, so Hermes preprocessing changed nothing")

    def test_B03_views_mutate_counters_only_here(self):
        usage = su.load_usage()
        self.check("B03", "the verification views DID bump counters in the disposable home (expected), which is why the "
                   "clean library (home A) was never viewed", "after B02",
                   {"skills_with_use_count_1": 50, "skills_with_view_count_1": 50},
                   {"skills_with_use_count_1": sum(usage[s]["use_count"] == 1 for s in BY_SLUG),
                    "skills_with_view_count_1": sum(usage[s]["view_count"] == 1 for s in BY_SLUG)})

    def test_B04_archive_restore_fixture(self):
        pick = sorted(BY_SLUG)[:2]
        arch = [su.archive_skill(s)[0] for s in pick]
        names_after = {s["name"] for s in listed()}
        views_after = [bool(json.loads(st._skill_view_with_bump({"name": s}, task_id="m2-arch")).get("success")) for s in pick]
        rest = [su.restore_skill(s)[0] for s in pick]
        names_rest = {s["name"] for s in listed()}
        dedup.reset_skill_view_dedup()
        bodies = [hashlib.sha256(body_of(json.loads(st._skill_view_with_bump({"name": s}, task_id="m2-rest"))["content"])
                                 .encode()).hexdigest() == BY_SLUG[s]["mapping"]["original_body_sha256"] for s in pick]
        self.check("B04", "archived imported skills disappear from listing and cannot be viewed; restored ones return "
                   "intact", f"archive_skill/restore_skill on {pick}",
                   {"archived": [True, True], "listed_while_archived": False, "viewable_while_archived": [False, False],
                    "restored": [True, True], "listed_after_restore": True, "body_intact_after_restore": [True, True]},
                   {"archived": arch, "listed_while_archived": any(s in names_after for s in pick),
                    "viewable_while_archived": views_after, "restored": rest,
                    "listed_after_restore": all(s in names_rest for s in pick), "body_intact_after_restore": bodies})

    def test_B05_no_duplicate_identifiers(self):
        names = [s["name"] for s in listed()]
        self.check("B05", "native listing has 50 unique identifiers and nothing else", "skills_list",
                   {"count": 50, "unique": 50, "non_rq1": []},
                   {"count": len(names), "unique": len(set(names)), "non_rq1": sorted(n for n in names if n not in BY_SLUG)})
