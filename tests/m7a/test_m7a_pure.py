"""M7A pure tests: planning, manifests, identity, RANDOM-k, configuration and guards (NO Hermes import; simulated
discovery data where a manifest needs it - these tests never claim native behaviour)."""
import json, os, shutil, tempfile, unittest
from pathlib import Path

from corpus import library_state as LS
from corpus import state_manifest as SM
from corpus.condition_builder import StateStore, assemble_manifest, safe_root

WS = Path(os.environ["RQ2_WS"])
RT = Path(os.environ["RQ2_M7A_RUNTIME"])
RESULTS = []
CORPUS = LS.Corpus.load(WS)
CFG_D = json.loads((WS / "scripts/m7a/configs/library-state.PROPOSED.json").read_text(encoding="utf-8"))
CFG = LS.StateConfig.from_dict(CFG_D, CORPUS)
HERMES = {"hermes_commit": "bf0203a794a07aac3ff764972ab9087baa4e4f4e", "hermes_zip": ".cache/hermes-bf0203a7.zip",
          "hermes_zip_sha256": "0" * 64}


def check(tid, desc, ok, detail=None, kind="pure"):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail, "kind": kind})
    return ok


def fake_manifest(plan, cfg=CFG, usage=b'{"a": {"state": "active"}}'):
    """Manifest from SIMULATED observation (pure test helper; no native discovery)."""
    obs = {s: {"location": "archived" if s in plan.archived else "live", **CORPUS.record(s, plan.variant)} for s in CORPUS.slugs}
    avail = [s for s in CORPUS.slugs if s not in plan.archived]
    disc = {"prompt": "\n".join(f"    - {s}: x" for s in avail), "indexed": avail, "listed": avail, "viewable": avail}
    return assemble_manifest(plan, CORPUS, cfg, obs, usage, disc, {"epoch": "2026-01-01T00:00:00+00:00"}, HERMES)


def raises(fn, exc=LS.StateError):
    try:
        fn()
    except exc:
        return True
    return False


class Corpus(unittest.TestCase):
    def test_p01_corpus_and_provenance(self):
        fams = {f: len(CORPUS.members(f)) for f in SM.FAMILIES}
        with tempfile.TemporaryDirectory() as d:                     # tampered copy of ONE skill + manifest entry
            ws = Path(d)
            man = json.loads((WS / LS.M2_MANIFEST).read_text(encoding="utf-8"))
            s0 = man["skills"][0]
            (ws / "manifests").mkdir()
            (ws / LS.LIBRARY_DIR / s0["slug"]).mkdir(parents=True)
            (ws / LS.LIBRARY_DIR / s0["slug"] / "SKILL.md").write_bytes(CORPUS.texts[s0["slug"]].encode() + b" tampered")
            (ws / LS.M2_MANIFEST).write_text(json.dumps({**man, "skills": [s0]}), encoding="utf-8")
            tamper = raises(lambda: LS.Corpus.load(ws))
            (ws / LS.LIBRARY_DIR / s0["slug"] / "SKILL.md").write_bytes(CORPUS.texts[s0["slug"]].encode())
            (ws / LS.M2_MANIFEST).write_text(json.dumps({**man, "skills": [{**s0, "task_family": "heat_and_place"}]}), encoding="utf-8")
            wrong_family = raises(lambda: LS.Corpus.load(ws))
            (ws / LS.M2_MANIFEST).write_text(json.dumps({**man, "skills": [s0]}), encoding="utf-8")
            subset_digest = raises(lambda: LS.Corpus.load(ws))       # digest of a 1-skill library != recorded digest
        ok = (len(CORPUS.slugs) == 50 and CORPUS.corpus_id == LS.EXPECTED_LIBRARY_DIGEST and tamper and wrong_family
              and subset_digest and fams == {"look_at_object": 4, "pick_and_place": 11, "clean_and_place": 9,
                                             "cool_and_place": 3, "heat_and_place": 15, "pick_two_and_place": 8})
        self.assertTrue(check("P01", "corpus = 50 skills verified byte-exact against M2 (digest ee2f24b1...); families from "
                                     "source-task provenance (4/11/9/3/15/8); a tampered file, a family that contradicts "
                                     "its source task, or a partial library is refused", ok, fams))


class Plans(unittest.TestCase):
    def test_p02_conditions(self):
        full, blk, emp = LS.plan_full(CORPUS, CFG), LS.plan_blanked(CORPUS, CFG), LS.plan_empty(CORPUS, CFG)
        fam = {f: LS.plan_family_removed(CORPUS, CFG, f) for f in SM.FAMILIES}
        union = sorted(s for p in fam.values() for s in p.archived)
        prot = LS.StateConfig.from_dict({**CFG_D, "protected": CORPUS.members("heat_and_place")[:2]}, CORPUS)
        heat_p = LS.plan_family_removed(CORPUS, prot, "heat_and_place")
        ok = (full.archived == () and blk.archived == () and blk.variant == "blanked" and len(emp.archived) == 50
              and union == CORPUS.slugs and all(list(fam[f].archived) == CORPUS.members(f) for f in SM.FAMILIES)
              and raises(lambda: LS.plan_family_removed(CORPUS, CFG, "pick_three")) and len(heat_p.archived) == 13
              and len(LS.plan_empty(CORPUS, prot).archived) == 48)
        self.assertTrue(check("P02", "plans: FULL/BLANKED archive nothing; EMPTY archives all eligible; the six FAMILY_REMOVED "
                                     "sets equal provenance membership and partition the corpus; unknown families refused; "
                                     "protected skills are never in an archive plan", ok,
                              {f: len(p.archived) for f, p in fam.items()}))

    def test_p03_random_k(self):
        nat = fake_manifest(LS.Plan("NATIVE", {}, tuple(CORPUS.slugs[1::3]), "original", "native-record"))
        a = LS.random_k_draw(nat, 7, 0)
        b = LS.random_k_draw(nat, 7, 0)
        draws = [LS.random_k_draw(nat, 7, d)["sampled"] for d in range(6)]
        other_seed = LS.random_k_draw(nat, 8, 0)["sampled"]
        prot_cfg = LS.StateConfig.from_dict({**CFG_D, "protected": CORPUS.slugs[:5]}, CORPUS)
        nat_p = fake_manifest(LS.Plan("NATIVE", {}, tuple(CORPUS.slugs[6:20]), "original", "native-record"), cfg=prot_cfg)
        pp = [LS.random_k_draw(nat_p, 7, d)["sampled"] for d in range(20)]
        big = json.loads(json.dumps(nat))
        big["archived_count"] = 51
        ok = (a == b and a["k"] == nat["archived_count"] == len(a["sampled"]) and len({tuple(x) for x in draws}) >= 5
              and other_seed != a["sampled"] and all(set(x) <= set(nat["eligible"]) and len(x) == nat["archived_count"] for x in draws)
              and not any(set(x) & set(CORPUS.slugs[:5]) for x in pp) and all(len(x) == 14 for x in pp)
              and raises(lambda: LS.random_k_draw(big, 7, 0))
              and raises(lambda: LS.random_k_draw({**nat, "condition": "FULL"}, 7, 0))
              and raises(lambda: LS.random_k_draw(nat, 7, -1)))
        self.assertTrue(check("P03", "RANDOM_K: same eligible population and k as the matched NATIVE state; deterministic for a "
                                     "fixed (seed, state, draw); different draws/seeds give different valid draws; protected "
                                     "skills never sampled; k > population, non-NATIVE match and negative draws refused", ok,
                              {"k": a["k"], "derived_seed": a["derived_seed"], "distinct_draws": len({tuple(x) for x in draws})}))

    def test_p04_config_fail_closed(self):
        bad = {"unknown_key": {**CFG_D, "lambda": 1}, "status": {**CFG_D, "status": "FINAL"},
               "experimental_unapproved": {**CFG_D, "designation": "experimental"},
               "experimental_no_ids": {**CFG_D, "designation": "experimental", "status": "APPROVED"},
               "unknown_protected": {**CFG_D, "protected": ["rq1-nope"]}, "dup_protected": {**CFG_D, "protected": [CORPUS.slugs[0]] * 2},
               "negative_seed": {**CFG_D, "random_base_seed": -1}, "schema": {**CFG_D, "schema": "x"}}
        got = {k: raises(lambda v=v: LS.StateConfig.from_dict(v, CORPUS)) for k, v in bad.items()}
        ok = all(got.values()) and CFG.status == "PROPOSED" and CFG.summary()["values_are"].startswith("PROPOSED")
        self.assertTrue(check("P04", "configuration fails closed (unknown keys, statuses, experimental without approval ids, "
                                     "unknown/duplicate protected ids, negative seeds); shipped values are PROPOSED", ok, got))


class Manifests(unittest.TestCase):
    def test_p05_identity(self):
        plan = LS.plan_family_removed(CORPUS, CFG, "cool_and_place")
        m1, m2 = fake_manifest(plan), fake_manifest(plan)
        shuffled = json.loads(json.dumps(m1, sort_keys=False))
        reordered = dict(reversed(list(shuffled.items())))
        other = fake_manifest(LS.plan_family_removed(CORPUS, CFG, "look_at_object"))
        ok = (m1 == m2 and m1["state_id"] == m2["state_id"] and SM.content_hash(reordered) == m1["state_hash"]
              and other["state_id"] != m1["state_id"] and LS.validate_against_corpus(m1, CORPUS) == []
              and m1["state_id"].startswith("ls-") and not SM.machine_paths(m1))
        self.assertTrue(check("P05", "state identity is a canonical content hash: equal inputs give equal ids, key order is "
                                     "irrelevant, different states differ; no machine paths in manifests", ok,
                              {"state_id": m1["state_id"]}))

    def test_p06_validation_fail_closed(self):
        base = fake_manifest(LS.plan_full(CORPUS, CFG))
        s0 = CORPUS.slugs[0]

        def mut(f):
            m = json.loads(json.dumps(base))
            f(m)
            return SM.finalize(m)
        cases = {
            "tampered_hash": {**base, "state_hash": "0" * 64},
            "body_mutation": mut(lambda m: m["skills"][s0].update(body_sha256="1" * 64)),
            "description_mutation": mut(lambda m: m["skills"][s0].update(description_sha256="2" * 64)),
            "wrong_family": mut(lambda m: m["skills"][s0].update(family="heat_and_place" if m["skills"][s0]["family"] != "heat_and_place" else "look_at_object")),
            "unknown_skill": mut(lambda m: m["skills"].update({"rq1-unknown": m["skills"][s0]})),
            "full_with_archive": mut(lambda m: (m["skills"][s0].update(location="archived"), m["available"].remove(s0),
                                                m["archived"].append(s0), m.update(archived_count=1))),
            "machine_path": mut(lambda m: m["source"].update(corpus_manifest="C:\\Users\\x\\M2.json")),
            "unknown_condition": mut(lambda m: m.update(condition="HALF")),
            "blanked_body_in_full": mut(lambda m: m["skills"][s0].update(CORPUS.record(s0, "blanked"))),
            "random_meta_on_full": mut(lambda m: m.update(random={"k": 0, "sampled": []})),
            "protected_archived": mut(lambda m: (m["skills"][s0].update(location="archived"), m["available"].remove(s0),
                                                 m["archived"].append(s0), m.update(archived_count=1, protected=[s0]))),
            "synthetic_native_as_experimental": SM.finalize({**fake_manifest(LS.Plan("NATIVE", {}, (), "original", "native-record")),
                                                            "designation": "experimental",
                                                            "native_source": {"kind": "synthetic-native-fixture"}}),
            "missing_fields": {k: v for k, v in base.items() if k != "usage"},
        }
        got = {k: bool(LS.validate_against_corpus(v, CORPUS)) for k, v in cases.items()}
        blk = fake_manifest(LS.plan_blanked(CORPUS, CFG))
        ok = all(got.values()) and LS.validate_against_corpus(blk, CORPUS) == [] and LS.validate_against_corpus(base, CORPUS) == []
        self.assertTrue(check("P06", "manifests fail closed on tampered identity, unauthorised body/description changes, wrong "
                                     "families, unknown skills, archives in FULL, machine paths, unknown conditions, blanked "
                                     "bodies outside BLANKED, misplaced random metadata, archived protected skills, synthetic "
                                     "native states labelled experimental and missing fields; BLANKED's transform is the one "
                                     "authorised mutation", ok, got))

    def test_p07_experimental_guard(self):
        syn = fake_manifest(LS.plan_full(CORPUS, CFG))
        appr = SM.finalize({**syn, "designation": "experimental", "config": {**syn["config"], "status": "APPROVED"}})
        prop = SM.finalize({**syn, "designation": "experimental"})
        fix = SM.finalize({**appr, "native_source": {"kind": "synthetic-native-fixture"}})
        ok = (raises(lambda: LS.require_experimental(syn), LS.SyntheticStateRefused)
              and raises(lambda: LS.require_experimental(prop), LS.SyntheticStateRefused)
              and raises(lambda: LS.require_experimental(fix), LS.SyntheticStateRefused)
              and not raises(lambda: LS.require_experimental(appr), LS.SyntheticStateRefused))
        self.assertTrue(check("P07", "real scientific execution refuses synthetic-validation states, states built from a "
                                     "PROPOSED configuration and states derived from synthetic native fixtures", ok))

    def test_p08_native_record_validation(self):
        import copy
        usage = {s: {"state": "active", "pinned": False} for s in CORPUS.slugs}
        a = CORPUS.slugs[3]
        good = {"schema": "rq2-native-state-record-v1", "kind": "synthetic-native-fixture", "terminal_virtual_time": "2026-02-05T00:00:00+00:00",
                "archived": [a], "usage_json": json.dumps({**usage, a: {"state": "archived", "pinned": False}}),
                "hermes_commit": "x", "provenance": {}}
        bad = {"schema": {**good, "schema": "v0"}, "kind": {**good, "kind": "handmade"},
               "list_vs_usage": {**good, "archived": []}, "unknown": {**good, "archived": sorted([a, "rq1-zzz"])},
               "missing_record": {**good, "usage_json": json.dumps({k: v for k, v in usage.items() if k != a})},
               "pinned_archived": {**good, "usage_json": json.dumps({**usage, a: {"state": "archived", "pinned": True}})},
               "bad_json": {**good, "usage_json": "{"}}
        got = {k: raises(lambda v=v: LS.validate_native_record(copy.deepcopy(v), CORPUS)) for k, v in bad.items()}
        ok = all(got.values()) and LS.validate_native_record(good, CORPUS)["archived"] == [a]
        self.assertTrue(check("P08", "native state records (the M7B hand-off) are refused when malformed, of unknown kind, "
                                     "inconsistent with their own usage records, incomplete or archiving pinned skills", ok, got))

    def test_p09_paths_and_store(self):
        bad_roots = {"workspace_root": WS, "inputs": WS / "inputs", "library": WS / "library", "results": WS / "results" / "m7a",
                     "outside": WS.parent / "experiment"}
        got = {k: raises(lambda v=v: safe_root(WS, v)) for k, v in bad_roots.items()}
        st = StateStore(WS, RT / "pure-store", CORPUS)
        m = fake_manifest(LS.plan_full(CORPUS, CFG))
        usage = b'{"a": {"state": "active"}}'
        stage = st.new_staging()
        c = st.commit(stage, m, usage)
        again = st.commit(st.new_staging(), m, usage)                      # idempotent re-commit
        d = st.root / "states" / m["state_id"]
        orig = (d / "manifest.json").read_bytes()
        (d / "usage.json").write_bytes(b'{"a": {"state": "archived"}}')
        corrupt_usage = raises(lambda: st.load(m["state_id"]))
        (d / "usage.json").write_bytes(usage)
        (d / "manifest.json").write_bytes(orig.replace(b'"FULL"', b'"EMPTY"', 1))
        corrupt_manifest = raises(lambda: st.load(m["state_id"]))
        (d / "manifest.json").write_bytes(b"{not json")
        unreadable = raises(lambda: st.load(m["state_id"]))
        (d / "manifest.json").write_bytes(orig)
        restored = st.load(m["state_id"])[0] == m
        ok = all(got.values()) and c == m and again == m and corrupt_usage and corrupt_manifest and unreadable and restored \
            and raises(lambda: st.load("ls-doesnotexist"))
        self.assertTrue(check("P09", "construction is refused outside rq2-workspace/runtime (workspace root, inputs, library, "
                                     "results, RQ1); commits are idempotent; corrupted usage, altered or unreadable manifests "
                                     "and unknown ids fail closed on load", ok, got))


class Identity(unittest.TestCase):
    def test_p10_package_identities(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("m7a_pkg", WS / "scripts/m7a/build_package_manifest.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        man = json.loads((WS / "manifests/M7A_PACKAGE.json").read_text(encoding="utf-8"))
        cur = mod.current()
        from pilot import code_identity as CI
        pilot_ok = CI.compare(CI.current_identity(WS), CI.load_manifest(WS)) == []
        ok = (cur["files"] == man["files"] and cur["identity_sha256"] == man["identity_sha256"] and pilot_ok
              and man["pilot_package_unchanged"]["identity_sha256"] == "929b7aff143e1f009930afae1f109c6d20c391c710371b404a346a1b7b788c74")
        self.assertTrue(check("P10", "M7A package manifest matches the engine, tests, runner and PROPOSED config; the M5S "
                                     "pilot package is untouched and still verifies (929b7aff...)", ok,
                              {"m7a_identity": cur["identity_sha256"], "pilot_verifies": pilot_ok}))


if __name__ == "__main__":
    unittest.main()
