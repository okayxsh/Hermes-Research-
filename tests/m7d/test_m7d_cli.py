"""M7D operator CLI (scripts/m7d/rq2ctl.py) driven as an operator would, in subprocesses (no network, no GPU, no
inference; only refusal paths for live commands). SYNTHETIC — ENGINEERING VALIDATION ONLY."""
import json, os, subprocess, sys, unittest
from pathlib import Path

WS = Path(os.environ["RQ2_WS"])
RT = Path(os.environ["RQ2_M7D_RUNTIME"])
RESULTS = []
CTL = str(WS / "scripts" / "m7d" / "rq2ctl.py")


def check(tid, desc, ok, detail=None, kind="cli-subprocess"):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail, "kind": kind})
    return ok


def ctl(*args):
    env = {k: v for k, v in os.environ.items() if not (k.endswith("_API_KEY") or k.endswith("_TOKEN"))}
    p = subprocess.run([sys.executable, "-E", "-B", CTL, *args], capture_output=True, text=True, cwd=str(WS), env=env,
                       timeout=900, creationflags=0x00000040 if os.name == "nt" else 0)
    try:
        js = json.loads(p.stdout)
    except ValueError:
        js = None
    return p.returncode, js, p.stdout, p.stderr[-800:]


def rel(p):
    return str(Path(p).relative_to(WS)).replace("\\", "/")


class CLI(unittest.TestCase):
    def test_c01_verify_and_deps(self):
        c_dirty, js_dirty, *_ = ctl("verify")
        c_dev, js_dev, *_ = ctl("verify", "--allow-dirty")
        c_deps, js_deps, *_ = ctl("deps")
        v = (js_dev or {}).get("verify", {})
        ok = (c_dev == 0 and all(v.get(k) == "ok" for k in ("M7A", "M7B", "M7C", "M7D", "pilot", "hermes_zip", "line_endings"))
              and v.get("rq1_bundle_import", {}).get("ok") is True and v["rq1_bundle_import"]["modules"] >= 10
              and c_dirty == 2 and any("committed" in f for f in (js_dirty or {}).get("failed", []))
              and js_deps is not None and "requirements_for_this_platform" in js_deps)
        self.assertTrue(check("C01", "rq2ctl verify checks every package identity (M7A-M7D, pilot, RQ1 bundle via the pilot "
                                     "identity), the Hermes zip, Python 3.14 and line endings, and REFUSES uncommitted code "
                                     "(deployment must use committed code); rq2ctl deps reports pinned versions and a "
                                     "requirements list for a fresh platform", ok,
                              {"dev": v, "dirty_failed": (js_dirty or {}).get("failed"), "deps_mismatches": (js_deps or {}).get("mismatches"),
                               "hermes_import": (js_deps or {}).get("hermes_import")}))

    def test_c02_budget(self):
        res = RT / "cli-res.json"
        res.write_text(json.dumps({"reservations": [{"gpu_uuid": "GPU-11111111-2222-3333-4444-555555555550",
                                                     "start_utc": "2026-12-05T00:00:00+00:00",
                                                     "end_utc": "2026-12-17T00:00:00+00:00", "efficiency": 0.85}]}), encoding="utf-8")
        c1, js1, *_ = ctl("budget", "--hypothetical-seconds", "300", "--reservations", rel(res), "--now", "2026-12-05T00:00:00+00:00")
        c2, js2, *_ = ctl("budget", "--now", "2026-12-05T00:00:00+00:00")
        c3, js3, *_ = ctl("budget", "--hypothetical-seconds", "900", "--reservations", rel(res), "--now", "2026-12-05T00:00:00+00:00")
        ok = (js1 is not None and js1["throughput"]["source"] == "HYPOTHETICAL" and js1["status"].startswith("PROPOSED")
              and c2 == 3 and c3 == 2 and "DOES NOT FIT" in js3["verdict"])
        self.assertTrue(check("C02", "rq2ctl budget: refuses without throughput; labels hypothetical throughput; one recorded "
                                     "GPU reservation from 5 Dec at 300 s/episode vs 900 s/episode shows the deadline "
                                     "verdict explicitly", ok, {"300s": {k: js1.get(k) for k in ("chosen_lambda", "verdict")},
                                                               "900s": js3.get("verdict")}))

    def test_c03_live_commands_refused(self):
        c1, js1, *_ = ctl("workers", "--config", "scripts/m7d/configs/workers.TEMPLATE.json")
        c2, js2, *_ = ctl("preflight", "--workers", "scripts/m7d/configs/workers.TEMPLATE.json", "--deploy",
                          "scripts/m7d/configs/deploy.TEMPLATE.json", "--worker", "g0")
        c3, js3, *_ = ctl("worker", "valuation", "--experiment", "scripts/m7d/configs/experiment.synthetic.PROPOSED.json",
                          "--root", rel(RT / "cli-exp"), "--workers", "scripts/m7d/configs/workers.TEMPLATE.json", "--deploy",
                          "scripts/m7d/configs/deploy.TEMPLATE.json", "--worker", "g0")
        ok = c1 == 3 and js1["errors"] and c2 == 3 and c3 != 0
        self.assertTrue(check("C03", "live commands fail closed on this laptop: the worker template (placeholders, no "
                                     "approvals) is refused by `workers`, `preflight` and `worker` before any network, GPU or "
                                     "Hermes activity", ok, {"workers_errors": (js1 or {}).get("errors", [])[:3],
                                                             "preflight": js2, "worker_rc": c3}))

    def test_c04_status_and_config(self):
        c1, js1, *_ = ctl("config", "--experiment", "scripts/m7d/configs/experiment.synthetic.PROPOSED.json", "--root",
                          rel(RT / "cli-exp"))
        c2, _, txt, err = ctl("status", "--experiment", "scripts/m7d/configs/experiment.synthetic.PROPOSED.json", "--root",
                              rel(RT / "cli-exp"))
        c3, js3, *_ = ctl("status", "--json", "--experiment", "scripts/m7d/configs/experiment.synthetic.PROPOSED.json", "--root",
                          rel(RT / "cli-exp"))
        lines = txt.splitlines()
        ok = (c1 == 0 and js1["missing_approvals"] and c2 == 0 and lines[0].startswith("RQ2 rq2-synthetic-1")
              and "complete=False" in lines[0] and any("blocked heldout" in l for l in lines)
              and any("missing approvals" in l for l in lines) and max(len(l) for l in lines) < 200
              and js3["complete"] is False and js3["current_stage"] == "base_states")
        self.assertTrue(check("C04", "rq2ctl status prints a compact phone-readable summary (stage, per-stage progress, "
                                     "blocked stages, missing approvals) and --json for machines; config lists the binding "
                                     "and every missing approval", ok, {"status_text": lines[:12], "stderr": err[-300:]}))


    def test_c05_deploy_package(self):
        mk = [sys.executable, "-E", "-B", str(WS / "scripts" / "m7d" / "make_deploy_package.py")]
        real = subprocess.run(mk + [str(RT / "deploy-real")], capture_output=True, text=True, cwd=str(WS))
        dry = subprocess.run(mk + [str(RT / "deploy-dry"), "--dry-run"], capture_output=True, text=True, cwd=str(WS))
        man = json.loads((RT / "deploy-dry" / "DEPLOY_MANIFEST.json").read_text(encoding="utf-8")) if dry.returncode == 0 else {}
        sh = (WS / "scripts" / "m7d" / "rq2.sh").read_bytes()
        ok = (real.returncode != 0 and "uncommitted" in (real.stdout + real.stderr) and not (RT / "deploy-real").exists()
              and dry.returncode == 0 and man.get("dry_run") is True and man.get("files") == {}
              and len(man.get("hermes_zip_sha256", "")) == 64 and "M7D_PACKAGE.json" in man.get("packages", {})
              and b"\r\n" not in sh and sh.startswith(b"#!/bin/sh"))
        self.assertTrue(check("C05", "deployment package: refused while code is uncommitted (only committed code ships); the "
                                     "dry run writes a manifest with the commit, the sha-verified Hermes zip hash, package "
                                     "identities and target-side verification commands; the Linux wrapper is LF-only POSIX sh",
                              ok, {"real_rc": real.returncode, "manifest_keys": sorted(man)}))


if __name__ == "__main__":
    unittest.main()
