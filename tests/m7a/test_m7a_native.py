"""M7A tests with GENUINE Hermes 0.22.5 (commit zip; no model, no network). Every check here exercises the real native
adopt_skill / archive_skill / set_pinned, the native skill index (agent.prompt_builder), skills_list / skill_view and, for
the NATIVE fixture, agent.curator.apply_automatic_transitions. Scripted skill_view events stand in for a model.
Run: scripts/m7a/run_tests.py <out> --hermes test_m7a_native"""
import hashlib, json, os, subprocess, unittest
from pathlib import Path

from corpus import library_state as LS
from corpus import state_manifest as SM
from corpus.condition_builder import FAIL_POINTS, InjectedFailure, NativeHermes, StateBuilder

WS = Path(os.environ["RQ2_WS"])
RT = Path(os.environ["RQ2_M7A_RUNTIME"])
OUT = Path(os.environ["RQ2_M7A_OUT"])
ORIG_HERMES = Path(os.environ["RQ2_ORIG_HOME"]) / ".hermes"
RESULTS = []
CORPUS = LS.Corpus.load(WS)
CFG_D = json.loads((WS / "scripts/m7a/configs/library-state.PROPOSED.json").read_text(encoding="utf-8"))
CFG = LS.StateConfig.from_dict(CFG_D, CORPUS)
N = NativeHermes()
A = StateBuilder(WS, RT / "engine-a", CORPUS, CFG, N)
S = {}
M2_CLEAN = WS / "results/m2/run-A-1/home/skills"
VIEWED = CORPUS.slugs[::2]                         # synthetic activity: 25 skills viewed on virtual day 20
UNVIEWED = CORPUS.slugs[1::2]


def tree_hash(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file():
            h.update(p.relative_to(root).as_posix().encode() + b"\0" + hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


LIB_BEFORE = tree_hash(WS / LS.LIBRARY_DIR)
M2_BEFORE = tree_hash(M2_CLEAN)
HERMES_HOME_EXISTED = ORIG_HERMES.exists()


def check(tid, desc, ok, detail=None, kind="native-hermes"):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail, "kind": kind})
    return ok


def nv(m):
    return m["native_verification"]


def usage(builder, m):
    return json.loads(builder.store.load(m["state_id"])[1])


class Native(unittest.TestCase):
    def test_n01_full(self):
        m = A.build(LS.plan_full(CORPUS, CFG))
        u = usage(A, m)
        S["full"] = m
        ok = (len(m["available"]) == 50 and m["archived"] == [] and nv(m)["index_rows"] == 50 and nv(m)["skills_list"] == 50
              and nv(m)["skill_view_ok"] == 50 and all(m["skills"][s]["skill_md_sha256"] == hashlib.sha256(CORPUS.texts[s].encode()).hexdigest()
                                                     for s in CORPUS.slugs)
              and len(u) == 50 and all(r.get("created_by") == "agent" and r.get("created_at") == "2026-01-01T00:00:00+00:00"
                                       and r.get("state") == "active" for r in u.values()))
        self.assertTrue(check("N01", "FULL: all 50 research skills live, byte-exact, natively indexed, listed and viewable; "
                                     "records natively adopted at the virtual epoch", ok, {"state_id": m["state_id"], **nv(m)}))

    def test_n02_empty(self):
        m = A.build(LS.plan_empty(CORPUS, CFG))
        u = usage(A, m)
        S["empty"] = m
        ok = (m["archived"] == CORPUS.slugs and nv(m)["index_empty"] and nv(m)["index_rows"] == 0 and nv(m)["skills_list"] == 0
              and nv(m)["skill_view_ok"] == 0 and all(r.get("state") == "archived" for r in u.values())
              and all(m["skills"][s]["location"] == "archived" for s in CORPUS.slugs)
              and all(m["skills"][s]["skill_md_sha256"] == S["full"]["skills"][s]["skill_md_sha256"] for s in CORPUS.slugs))
        self.assertTrue(check("N02", "EMPTY: all 50 research skills archived by native archive_skill (moved, not deleted; bytes "
                                     "unchanged); the native index is the empty string (the whole Skills block disappears), "
                                     "nothing listed or viewable; no other skill exists in the home", ok,
                              {"state_id": m["state_id"], **nv(m)}))

    def test_n03_blanked(self):
        m = A.build(LS.plan_blanked(CORPUS, CFG))
        f = S["full"]
        same_disc = all(m["skills"][s][h] == f["skills"][s][h] for s in CORPUS.slugs for h in ("frontmatter_sha256", "description_sha256"))
        bodies = all(m["skills"][s]["body_sha256"] != f["skills"][s]["body_sha256"] for s in CORPUS.slugs)
        S["blanked"] = m
        ok = (nv(m)["index_sha256"] == nv(f)["index_sha256"] and nv(m)["index_rows"] == 50 and nv(m)["skill_view_ok"] == 50
              and same_disc and bodies and m["token_parity"].startswith("not measured")
              and m["condition_params"]["placebo"].startswith("corpus.blanked.PLACEBO_SENTENCE"))
        self.assertTrue(check("N03", "BLANKED: native index text byte-identical to FULL; names/descriptions/frontmatter "
                                     "identical; every body replaced only by the provisional M5S placebo transform; all 50 "
                                     "viewable; token parity recorded as NOT measured (no behavioural-neutrality claim)", ok,
                              {"state_id": m["state_id"], "index_sha256_equal_full": nv(m)["index_sha256"] == nv(f)["index_sha256"]}))

    def test_n04_family_removed(self):
        got = {}
        S["fam"] = {}
        for fam in SM.FAMILIES:
            m = A.build(LS.plan_family_removed(CORPUS, CFG, fam))
            mem = CORPUS.members(fam)
            S["fam"][fam] = m
            got[fam] = (m["archived"] == mem and nv(m)["index_rows"] == 50 - len(mem) and nv(m)["skill_view_ok"] == 50 - len(mem)
                        and m["available"] == sorted(set(CORPUS.slugs) - set(mem)))
        self.assertTrue(check("N04", "FAMILY_REMOVED for all six families: exactly the provenance members are natively archived "
                                     "and absent from the native index, listing and skill_view; all other skills stay", all(got.values()),
                              {f: [len(S["fam"][f]["archived"]), S["fam"][f]["state_id"]] for f in SM.FAMILIES}))

    def test_n05_native_fixture_and_restore(self):
        rec = A.synthetic_native_record({s: [20] for s in VIEWED}, [7, 14, 21, 28, 35], 35)
        S["record"] = rec
        m = A.build(LS.plan_native(CORPUS, CFG, rec))
        S["native"] = m
        rep = A.materialize(m["state_id"], A.root / "eval" / "h1")
        u = json.loads(rec["usage_json"])
        ok = (rec["archived"] == sorted(UNVIEWED) and m["archived"] == rec["archived"] and m["designation"] == "synthetic-validation"
              and m["native_source"]["kind"] == "synthetic-native-fixture" and nv(m)["index_rows"] == 25
              and m["usage"]["raw_sha256"] == hashlib.sha256(rec["usage_json"].encode()).hexdigest()
              and all(u[s].get("view_count", 0) >= 1 for s in VIEWED) and rep["available"] == 25
              and raises_refused(m))
        self.assertTrue(check("N05", "NATIVE: a synthetic fixture whose archive set was decided by the genuine curator (scripted "
                                     "views of 25 skills on day 20; native passes on days 7..35 archived exactly the 25 never "
                                     "used, by the 30-day grace rule) is restored byte-exactly (layout + usage) without "
                                     "re-deciding, verified natively, materialized into a separate evaluation home, and refused "
                                     "for experimental use", ok, {"state_id": m["state_id"], "archived": len(rec["archived"]),
                                                                  "pass_counts": rec["provenance"]["pass_counts"]}))

    def test_n06_random_k(self):
        nat = S["native"]
        ms = [A.build(LS.plan_random_k(CORPUS, CFG, nat, d)) for d in range(3)]
        again = A.build(LS.plan_random_k(CORPUS, CFG, nat, 0))
        S["random"] = ms
        ok = (all(m["archived_count"] == nat["archived_count"] and m["eligible"] == nat["eligible"]
                  and set(m["archived"]) <= set(nat["eligible"]) and nv(m)["index_rows"] == 50 - nat["archived_count"]
                  and m["matched_native_state_id"] == nat["state_id"] and m["random"]["sampled"] == m["archived"] for m in ms)
              and again["state_id"] == ms[0]["state_id"] and len({m["state_id"] for m in ms}) == 3)
        self.assertTrue(check("N06", "RANDOM_K: three seeded draws matched to the NATIVE state (same eligible population, same "
                                     "k = 25, sampled without replacement, natively archived and undiscoverable); the same draw "
                                     "rebuilds to the same state id; the draws differ", ok,
                              {"ids": [m["state_id"] for m in ms], "k": nat["archived_count"]}))

    def test_n07_protected(self):
        heat0 = CORPUS.members("heat_and_place")[0]
        p = sorted([heat0, next(s for s in UNVIEWED if s != heat0)])
        cfg = LS.StateConfig.from_dict({**CFG_D, "protected": p}, CORPUS)
        C = StateBuilder(WS, RT / "engine-c", CORPUS, cfg, N)
        emp = C.build(LS.plan_empty(CORPUS, cfg))
        heat = C.build(LS.plan_family_removed(CORPUS, cfg, "heat_and_place"))
        views = {s: [20] for s in VIEWED if s not in p}
        rec = C.synthetic_native_record(views, [7, 14, 21, 28, 35], 35)
        nat = C.build(LS.plan_native(CORPUS, cfg, rec))
        draws = [C.build(LS.plan_random_k(CORPUS, cfg, nat, d)) for d in range(3)]
        ids_before, inc_before = C.store.ids(), C.store.incomplete()
        forced = LS.Plan("EMPTY", {}, tuple(CORPUS.slugs), "original", "adopted-epoch")
        try:
            C.build(forced)
            refused = False
        except LS.StateError:
            refused = True
        ok = (len(emp["archived"]) == 48 and sorted(emp["available"]) == p
              and heat["archived"] == sorted(set(CORPUS.members("heat_and_place")) - set(p))
              and not set(p) & set(rec["archived"]) and all(not set(p) & set(d["archived"]) for d in draws)
              and nat["eligible"] == sorted(set(CORPUS.slugs) - set(p)) and refused
              and C.store.ids() == ids_before and C.store.incomplete() == inc_before
              and all(json.loads(rec["usage_json"])[s].get("pinned") is True for s in p))
        self.assertTrue(check("N07", "protected (natively pinned) skills: EMPTY archives 48 and keeps them; FAMILY_REMOVED "
                                     "keeps the protected member; the genuine curator never archived them; RANDOM_K never "
                                     "samples them; a plan archiving them is refused before any native call (Hermes's own "
                                     "archive_skill does not check pins, so the builder enforces it)", ok,
                              {"protected": p, "native_archived": len(rec["archived"])}))

    def test_n08_isolation_and_cache(self):
        full2, emp2 = A.build(LS.plan_full(CORPUS, CFG)), A.build(LS.plan_empty(CORPUS, CFG))
        seq = [S["fam"]["heat_and_place"], S["blanked"], S["full"], S["native"], S["empty"], S["random"][1]]
        reps = [A.materialize(m["state_id"], A.root / "eval" / "h1") for m in seq]
        base_ok = (A._home("original") / "skills" / ".usage.json").read_bytes() == A._base_file("original").read_bytes()
        ok = (full2["state_id"] == S["full"]["state_id"] and emp2["state_id"] == S["empty"]["state_id"]
              and [r["available"] for r in reps] == [35, 50, 50, 25, 0, 25] and base_ok)
        self.assertTrue(check("N08", "no contamination: rebuilding FULL/EMPTY after 15 other builds gives identical state ids; "
                                     "one evaluation home switched through FAMILY_REMOVED -> BLANKED -> FULL -> NATIVE -> EMPTY "
                                     "-> RANDOM_K verifies every time against the recorded native index (no stale prompt "
                                     "cache); the build home is back at its base", ok,
                              {"materializations": [[r["state_id"], r["available"], r["writes"], r["renames"]] for r in reps]}))

    def test_n09_interrupted_builds(self):
        ids0, inc0 = A.store.ids(), set(A.store.incomplete())
        out = {}
        for i, fp in enumerate(FAIL_POINTS):
            plan = LS.plan_random_k(CORPUS, CFG, S["native"], 10 + i)
            try:
                A.build(plan, fail_at=fp)
                out[fp] = "NOT INTERRUPTED"
            except InjectedFailure:
                out[fp] = {"committed": A.store.ids() != ids0, "dirty_marker": A._dirty("original").exists()}
        inc1 = set(A.store.incomplete()) - inc0
        full3 = A.build(LS.plan_full(CORPUS, CFG))
        resumed = A.build(LS.plan_random_k(CORPUS, CFG, S["native"], 10))
        gone = A.store.discard_incomplete()
        ok = (all(v == {"committed": False, "dirty_marker": False} for v in out.values()) and len(inc1) == len(FAIL_POINTS)
              and full3["state_id"] == S["full"]["state_id"] and resumed["state_id"] in A.store.ids()
              and set(gone) >= inc1 and A.store.incomplete() == [])
        self.assertTrue(check("N09", "interrupted builds (after reset, mid native archive, after verification, before commit) "
                                     "commit nothing, leave only an incomplete staging dir without a manifest, restore the "
                                     "build home, and the same plan then builds normally; incomplete dirs are discardable", ok, out))

    def test_n10_reproducible_across_roots(self):
        B = StateBuilder(WS, RT / "engine-b-other-path", CORPUS, CFG, N)
        pairs = {"FULL": (B.build(LS.plan_full(CORPUS, CFG)), S["full"]),
                 "EMPTY": (B.build(LS.plan_empty(CORPUS, CFG)), S["empty"]),
                 "FAMILY_cool": (B.build(LS.plan_family_removed(CORPUS, CFG, "cool_and_place")), S["fam"]["cool_and_place"]),
                 "NATIVE": (B.build(LS.plan_native(CORPUS, CFG, S["record"])), S["native"])}
        pairs["RANDOM_K_d0"] = (B.build(LS.plan_random_k(CORPUS, CFG, pairs["NATIVE"][0], 0)), S["random"][0])
        got = {k: a["state_id"] == b["state_id"] for k, (a, b) in pairs.items()}
        self.assertTrue(check("N10", "state identity is machine/path independent: a second runtime root at a different path "
                                     "reproduces FULL, EMPTY, FAMILY_REMOVED, NATIVE and RANDOM_K with identical state ids", all(got.values()), got))

    def test_n11_tampered_build_home(self):
        s = CORPUS.slugs[0]
        f = A._home("original") / "skills" / s / "SKILL.md"
        orig = f.read_bytes()
        f.write_bytes(orig + b"\nInjected extra procedure.")
        ids = A.store.ids()
        res = {}
        for step in ("tampered", "after"):
            try:
                A.build(LS.plan_full(CORPUS, CFG))
                res[step] = "built"
            except LS.StateError as e:
                res[step] = str(e)[:90]
        f.write_bytes(orig)
        ok = ("content mutated" in res["tampered"] and "mid-build" in res["after"] and A.store.ids() == ids)
        self.assertTrue(check("N11", "a mutated skill body in a build home is detected before any state is produced; the home is "
                                     "then locked (mid-build marker) so no further state can be built from it until it is "
                                     "rebuilt from the verified corpus in a fresh root", ok, res))

    def test_n12_preservation(self):
        CORPUS2 = LS.Corpus.load(WS)
        protected = ["inputs", "library", "results/m1", "results/m2", "results/m3", "results/m4a", "results/m4b", "results/m5a",
                     "results/m5p", "results/m5r", "results/m5s", "results/pilot", "audits", "archive", "src/pilot", "scripts/pilot",
                     "manifests", ":(exclude)manifests/M7A_PACKAGE.json", ":(exclude)audits/M7A_LIBRARY_STATE_ENGINE_REPORT.md"]
        st = subprocess.run(["git", "-C", str(WS), "status", "--porcelain", "--untracked-files=all", "--"] + protected,
                            capture_output=True, text=True)
        ok = (tree_hash(WS / LS.LIBRARY_DIR) == LIB_BEFORE and tree_hash(M2_CLEAN) == M2_BEFORE
              and CORPUS2.corpus_id == CORPUS.corpus_id and st.returncode == 0 and st.stdout.strip() == ""
              and ORIG_HERMES.exists() == HERMES_HOME_EXISTED)
        ev = OUT / "state-manifests"
        ev.mkdir(exist_ok=True)
        for sid in A.store.ids():
            (ev / f"{sid}.json").write_bytes((A.store.root / "states" / sid / "manifest.json").read_bytes())
        (ev / "synthetic-native-record.json").write_text(json.dumps(S["record"], indent=1, sort_keys=True), encoding="utf-8")
        self.assertTrue(check("N12", "the 50-skill corpus and the M2 clean home are byte-unchanged; no M0-M5S evidence, pilot "
                                     "code or manifest changed (git); the real ~/.hermes was never created or touched", ok,
                              {"git": st.stdout.strip()[:400], "real_hermes_home_exists": ORIG_HERMES.exists()}))


def raises_refused(m):
    try:
        LS.require_experimental(m)
    except LS.SyntheticStateRefused:
        return True
    return False


if __name__ == "__main__":
    unittest.main()
