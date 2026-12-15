"""Amendment-aware versions of the two M5S regression checks that the M7C pilot-package amendment superseded.

The original tests are NOT modified and still fail by design:
  * S08 (tests/m5s/test_m5s_placement.py) asserts CI.MANIFEST == M5S_PILOT_PACKAGE.json (now the M7C amendment);
  * V04 (tests/m5s/test_m5s_docs.py) pins HEAD to the M5R checkpoint 8d78f688.
A01 re-asserts EVERY original S08 property against the preserved history (the M5S identity must still be reproducible
from preserved bytes) and adds the amendment chain; A02 re-asserts V04 (the protected evidence is byte-unchanged vs the
pinned checkpoint) without requiring HEAD to equal it: the checkpoint must be an ancestor and later history may only ADD
files. A03 shows the reconstruction fails closed. Pure + git; no Hermes. SYNTHETIC — ENGINEERING VALIDATION ONLY."""
import ast, hashlib, json, os, subprocess, sys, unittest
from pathlib import Path

WS = Path(os.environ["RQ2_WS"])
sys.path.insert(0, str(WS / "src"))
from pilot import code_identity as CI          # noqa: E402

RESULTS = []
M5R_ID = "cc34aef6dae29adf25307d5938f996d6ef4e496b484f80ff8ee8a8e4e56b65ad"
M5S_ID = "929b7aff143e1f009930afae1f109c6d20c391c710371b404a346a1b7b788c74"
V04_PIN = "8d78f688aed18bea5477f486aa22644596df7ac6"
CURRENT_MILESTONE_ADDITIONS = {"audits/M7C_EVALUATION_RUNNER_REPORT.md", "audits/M7D_ANALYSIS_ORCHESTRATION_REPORT.md"}


def check(tid, desc, ok, detail=None, kind="pure+git"):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail, "kind": kind})
    return ok


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def git(*a):
    return subprocess.run(["git", "-C", str(WS), *a], capture_output=True, text=True)


def v04_protected():
    tree = ast.parse((WS / "tests/m5s/test_m5s_docs.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "PROTECTED" for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError("PROTECTED not found in test_m5s_docs.py")


def reconstruct_m5s(m5s, m7c, override=None):
    """Hash every M5S-listed file from PRESERVED bytes: archived copies for replaced files, the byte-exact bundle for the
    rq1: entries, the workspace otherwise. Returns (per-file mismatches, recomputed identity)."""
    archived = m7c["previous_package"]["archived_m5s_code"]
    bundle = json.loads((WS / CI.RQ1_BUNDLE_MANIFEST).read_text(encoding="utf-8"))
    files = {}
    for k in m5s["files"]:
        if k in archived:
            p = WS / archived[k]["archive"]
        elif k.startswith("rq1:src/"):
            p = WS / bundle["bundle_root"] / k[len("rq1:src/"):]
        elif k.startswith("hermes:"):
            p = WS / k[len("hermes:"):]
        else:
            p = WS / k
        files[k] = sha(p) if p.is_file() else None
    files.update(override or {})
    bad = sorted(k for k in m5s["files"] if files[k] != m5s["files"][k])
    return bad, hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


class Amendments(unittest.TestCase):
    def test_a01_s08_amendment_aware(self):
        m5r = json.loads((WS / "manifests/M5R_PILOT_PACKAGE.json").read_text(encoding="utf-8"))
        m5s = json.loads((WS / "manifests/M5S_PILOT_PACKAGE.json").read_text(encoding="utf-8"))
        m7c = CI.load_manifest(WS)
        # --- every original S08 property, evaluated on the M5S package itself
        arch_m5r = {rel: sha(WS / "archive/m5r-pilot-package" / rel) == m5r["files"][rel]
                    for rel in m5s.get("changes_from_m5r", {}).get("changed", [])}
        bad, recomputed = reconstruct_m5s(m5s, m7c)
        original = (m5r["identity_sha256"] == M5R_ID and m5s["previous_package"]["identity_sha256"] == m5r["identity_sha256"]
                    and m5s["identity_sha256"] == M5S_ID != m5r["identity_sha256"] and arch_m5r and all(arch_m5r.values())
                    and "src/pilot/gpu_placement.py" in m5s["changes_from_m5r"]["added"]
                    and bad == [] and recomputed == M5S_ID)
        m5s_blob = git("rev-parse", "7a61c09:manifests/M5S_PILOT_PACKAGE.json").stdout.strip()
        unchanged = m5s_blob == git("hash-object", "--no-filters", str(WS / "manifests/M5S_PILOT_PACKAGE.json")).stdout.strip()
        # --- the amendment chain: M5S -> M7C, every difference declared
        a, b = set(m5s["files"]), set(m7c["files"])
        ch = m7c["changes_from_m5s"]
        changed = sorted(k for k in a & b if m5s["files"][k] != m7c["files"][k])
        chain = (CI.MANIFEST == "manifests/M7C_PILOT_PACKAGE.json" and CI.compare(CI.current_identity(WS), m7c) == []
                 and m7c["previous_package"]["identity_sha256"] == M5S_ID and m7c["identity_sha256"] != M5S_ID
                 and sorted(ch["changed"]) == changed and sorted(ch["added"]) == sorted(b - a)
                 and sorted(ch["removed"]) == sorted(a - b)
                 and all(m7c["files"].get("rq1-bundle:" + k[len("rq1:src/"):]) == v for k, v in m5s["files"].items()
                         if k.startswith("rq1:")))
        self.assertTrue(check("A01", "S08, amendment-aware: every original S08 property holds for the M5S package (M5R manifest "
                                     "and identity unchanged, replaced M5R files archived byte-exact, gpu_placement added) AND "
                                     "the M5S identity is still reproducible from preserved bytes (archives + bundle + "
                                     "workspace); the M5S manifest is byte-identical to its commit; the active M7C amendment "
                                     "verifies, names M5S as predecessor and declares exactly the changed/added/removed "
                                     "entries; every M5S RQ1 pin equals its bundle entry", original and unchanged and chain,
                              {"original_s08_properties": original, "m5s_manifest_unchanged": unchanged, "chain": chain,
                               "reconstruction_mismatches": bad, "recomputed": recomputed}))

    def test_a02_v04_amendment_aware(self):
        prot = v04_protected()
        anc = git("merge-base", "--is-ancestor", V04_PIN, "HEAD").returncode == 0
        hist = [l.split("\t") for l in git("diff", "--name-status", "--no-renames", V04_PIN, "HEAD", "--", *prot).stdout.splitlines() if l]
        work = [l.split("\t") for l in git("diff", "--name-status", "--no-renames", "HEAD", "--", *prot).stdout.splitlines() if l]
        untracked = [l[3:] for l in git("status", "--porcelain", "--untracked-files=all", "--", *prot).stdout.splitlines()
                     if l.startswith("?? ")]
        non_add = [x for x in hist + work if x[0] != "A"]
        hist_added = sorted(x[1] for x in hist if x[0] == "A")
        ok = (anc and non_add == [] and all(p.startswith("audits/") for p in hist_added)
              and set(untracked) <= CURRENT_MILESTONE_ADDITIONS)
        self.assertTrue(check("A02", "V04, amendment-aware: the pinned M5R checkpoint is an ancestor of HEAD, and no file under the "
                                     "V04 protected paths that existed there was modified, deleted or renamed, neither in later "
                                     "commits nor in the working tree; later history only added milestone audit reports; "
                                     "untracked additions are limited to the current milestone's report", ok,
                              {"ancestor": anc, "non_additive_changes": non_add, "added_in_history": hist_added,
                               "untracked": untracked}))

    def test_a03_fails_closed(self):
        m5s = json.loads((WS / "manifests/M5S_PILOT_PACKAGE.json").read_text(encoding="utf-8"))
        m7c = CI.load_manifest(WS)
        k = "src/m4b/env_bridge.py"
        bad1, id1 = reconstruct_m5s(m5s, m7c, {k: "0" * 64})                       # a corrupted archive
        bad2, id2 = reconstruct_m5s(m5s, m7c, {"rq1:src/rq1/bridge/models.py": None})  # a missing bundle file
        tampered = json.loads(json.dumps(m7c))
        tampered["files"]["src/pilot/driver.py"] = "f" * 64
        ok = (bad1 == [k] and id1 != M5S_ID and bad2 == ["rq1:src/rq1/bridge/models.py"] and id2 != M5S_ID
              and CI.compare(CI.current_identity(WS), tampered) != [])
        self.assertTrue(check("A03", "fail closed: a corrupted archived M5S file or a missing bundle file breaks the M5S "
                                     "reconstruction, and a tampered amendment manifest no longer verifies", ok,
                              {"corrupted_archive": bad1, "missing_bundle_file": bad2}))


if __name__ == "__main__":
    unittest.main()
