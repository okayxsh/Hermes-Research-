"""M5S documentation-consistency and evidence-preservation checks (read-only; uses `git` for the preservation check)."""
import json, os, re, subprocess, unittest
from pathlib import Path

WS = Path(os.environ["RQ2_WS"])
RESULTS = []
CURRENT = ["docs/RQ2_M6_SAFE_EXECUTION.md", "docs/RQ2_UNIVERSITY_PREAPPROVAL_DISCOVERY.md"]
SUPERSEDED = ["protocol/RQ2_GPU_PILOT_SPEC.md", "docs/UNIVERSITY_GPU_PILOT_CHECKLIST.md",
              "docs/UNIVERSITY_GPU_PILOT_CHECKLIST_M5P.md", "docs/UNIVERSITY_M6_PREFLIGHT_CHECKLIST.md"]
NEW_DOCS = CURRENT + ["protocol/RQ2_REVISED_PROTOCOL_PROPOSAL.md", "protocol/RQ2_REVISED_STATISTICAL_ANALYSIS_PROPOSAL.md",
                      "protocol/RQ2_EXPERIMENT_BUDGET.md", "protocol/RQ2_STREAM_LIFECYCLE_SPEC.md"]
CLASSES = {"FIX_NOW", "DESIGN_AMENDMENT", "UNIVERSITY_VERIFICATION", "POST_M6", "DATASET_LIMITATION", "OPTIONAL"}
PROTECTED = ["inputs", "library", "results/m1", "results/m2", "results/m3", "results/m4a", "results/m4b", "results/m5a",
             "results/m5p", "results/m5r", "results/pilot", "audits", "archive/m5p-pilot-package",
             "manifests/M5R_PILOT_PACKAGE.json", "manifests/M5P_PILOT_PACKAGE.json", "manifests/RQ2_APPROVALS.json",
             "manifests/RQ2_INPUT_MANIFEST.json", "manifests/M2_SKILL_IMPORT_MANIFEST.json", "manifests/M5R_DECISION_CROSSWALK.json",
             "manifests/M5A_OPEN_DECISIONS.json", "manifests/M5P_OPEN_DECISIONS.json", "manifests/M1_ENVIRONMENT_LOCK.json",
             "manifests/M3_CLOCK_AND_POLICY_LOCK.json", "manifests/M4B_DRIVER_CONFIGURATION.json",
             ":(exclude)audits/M5S_POST_AUDIT_CORRECTIONS.md"]          # the one new M5S file allowed under audits/


def check(tid, desc, ok, detail=None):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail})
    return ok


def code_commands(md: str):
    """Logical shell commands inside fenced code blocks (backslash continuations joined)."""
    cmds = []
    for block in re.findall(r"```[a-zA-Z]*\n(.*?)```", md, re.S):
        buf = ""
        for line in block.splitlines():
            s = line.split("#", 1)[0].rstrip() if not line.lstrip().startswith("$") else line.rstrip()
            if s.endswith("\\"):
                buf += s[:-1] + " "
                continue
            buf += s
            if buf.strip():
                cmds.append(buf.strip())
            buf = ""
    return cmds


class Docs(unittest.TestCase):
    def test_v01_no_unqualified_ollama(self):
        bad = {}
        for rel in CURRENT:
            for c in code_commands((WS / rel).read_text(encoding="utf-8")):
                uses_cli = re.search(r"(^|[\s;|&])ollama(\s|$)", c)
                if uses_cli and ("OLLAMA_HOST=" not in c or "11434" in c):
                    bad.setdefault(rel, []).append(c)
                if re.search(r"curl\s+(-\S+\s+)*https?://\S*:11434", c):
                    bad.setdefault(rel, []).append(c)
        notices = {rel: "SUPERSEDED (M5S" in "\n".join((WS / rel).read_text(encoding="utf-8").splitlines()[:4]) for rel in SUPERSEDED}
        text = "\n".join((WS / r).read_text(encoding="utf-8") for r in CURRENT)
        ok = (not bad and all(notices.values()) and "65,536" in text and "OLLAMA_CONTEXT_LENGTH=65536" in text
              and "CUDA_VISIBLE_DEVICES=<APPROVED-GPU-UUID>" in text and "32768" not in text.replace("32,768", ""))
        self.assertTrue(check("V01", "current operational guides contain no live ollama command without an explicit RQ2 host, "
                                     "no 11434 request, the 65,536 context and UUID binding; outdated guides carry supersession notices",
                              ok, {"bad": bad, "notices": notices}))

    def test_v02_references_and_identity(self):
        missing = {}
        for rel in NEW_DOCS + ["audits/M5S_POST_AUDIT_CORRECTIONS.md"]:
            p = WS / rel
            if not p.exists():
                missing[rel] = ["<document itself missing>"]
                continue
            for ref in set(re.findall(r"`((?:docs|protocol|scripts|src|manifests|tests|audits|archive)/[A-Za-z0-9_./-]+)`",
                                      p.read_text(encoding="utf-8"))):
                if not (WS / ref.split(":")[0]).exists():
                    missing.setdefault(rel, []).append(ref)
        man = json.loads((WS / "manifests/M5S_PILOT_PACKAGE.json").read_text(encoding="utf-8"))
        prefix = man["identity_sha256"][:8]
        cited = {r: prefix in (WS / r).read_text(encoding="utf-8") for r in CURRENT}
        ok = not missing and all(cited.values())
        self.assertTrue(check("V02", "every repository path cited by the new documents exists; current guides cite the actual "
                                     "M5S package identity", ok, {"missing": missing, "identity_prefix": prefix, "cited": cited}))

    def test_v03_matrix_and_approvals(self):
        m = json.loads((WS / "manifests/M5S_ACTION_AND_DECISION_MATRIX.json").read_text(encoding="utf-8"))
        bad = [f["id"] for f in m["findings"] if not set(f["class"]) <= CLASSES or not f.get("evidence") or not f.get("acceptance")]
        approved = [d["id"] for d in m["decision_sheet"] if "APPROVED" in d["status"].upper()] + \
                   [f["id"] for f in m["findings"] if "APPROVED" in f["status"].upper() and "UNAPPROVED" not in f["status"].upper()]
        reg = json.loads((WS / "manifests/RQ2_APPROVALS.json").read_text(encoding="utf-8"))
        ids = [f["id"] for f in m["findings"]]
        ok = not bad and not approved and reg["approvals"] == [] and len(ids) == len(set(ids)) and len(ids) >= 30
        self.assertTrue(check("V03", "action matrix: every finding classified with evidence and acceptance criterion; no item "
                                     "marked approved; approvals register still empty", ok,
                              {"bad": bad, "approved": approved, "findings": len(ids)}))

    def test_v04_evidence_preserved(self):
        r = subprocess.run(["git", "-C", str(WS), "status", "--porcelain", "--untracked-files=all", "--"] + PROTECTED,
                           capture_output=True, text=True)
        head = subprocess.run(["git", "-C", str(WS), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        ok = r.returncode == 0 and r.stdout.strip() == "" and head == "8d78f688aed18bea5477f486aa22644596df7ac6"
        self.assertTrue(check("V04", "M0 inputs, M1-M5R results/audits/manifests, pilot results and the approvals register are "
                                     "byte-unchanged vs the Git checkpoint (no modified or new files there)", ok,
                              {"git_status": r.stdout.strip()[:800], "head": head}))


if __name__ == "__main__":
    unittest.main()
