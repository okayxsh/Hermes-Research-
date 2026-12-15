"""M7E complete end-to-end SYNTHETIC study through the REAL operator entry points (scripts/m7e/rq2ctl.py subprocesses):
original corpus -> FULL/EMPTY/BLANKED/FAMILY_REMOVED -> independent valuation (2 workers, 2 processes) -> 2 live
activity streams (2 processes, one claim each, injected production transport, genuine Hermes episodes + native curator)
-> NATIVE terminal states -> matched RANDOM-k -> synthetic held-out evaluation (2 workers) -> statistical analysis ->
exports. Nothing is precomputed: every stage consumes the previous stage's verified artifacts, which the test re-checks.
Also: premature starts/exports refused, a partial experiment never reported complete, a missing committed result
detected, missing dependencies reported, scripted transport refused for experimental configurations.
SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE.
Run: scripts/m7e/run_tests.py <out> --hermes test_m7e_rehearsal"""
import hashlib, json, os, shutil, subprocess, sys, unittest
from pathlib import Path

WS = Path(os.environ["RQ2_WS"])
RT = Path(os.environ["RQ2_M7E_RUNTIME"])
OUT = Path(os.environ["RQ2_M7E_OUT"])
RESULTS = []
EXPF = "scripts/m7e/configs/rehearsal/experiment.json"
ROOT = str((RT / "exp").relative_to(WS)).replace("\\", "/")
LOG = []


def check(tid, desc, ok, detail=None, kind="rehearsal-cli"):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail, "kind": kind})
    return ok


def cli(*args, exp=EXPF):
    cmd = [sys.executable, "-E", "-B", str(WS / "scripts/m7e/rq2ctl.py"), *args]
    if args[0] in ("config", "build", "worker", "status", "release", "export", "freeze-manifest"):
        cmd += ["--experiment", exp, "--root", ROOT]
    p = subprocess.run(cmd, cwd=str(WS), capture_output=True, text=True, encoding="utf-8")
    body = None
    starts = [i + 1 for i in range(len(p.stdout)) if p.stdout.startswith("\n{", i)]
    for start in [0] + starts[::-1]:
        try:
            body = json.loads(p.stdout[start:])
            break
        except ValueError:
            continue
    if body is None:
        body = p.stdout[-1500:] + p.stderr[-1500:]
    LOG.append({"args": list(args), "exit": p.returncode, "out": body if isinstance(body, str) else
                {k: body[k] for k in list(body)[:6]},
                "stderr_tail": [l for l in p.stderr.splitlines() if "alfworld_" not in l and "display.cute" not in l][-25:]
                if p.returncode not in (0, 3) else None})
    (OUT / "rehearsal-cli-log.json").write_text(json.dumps(LOG, indent=1, default=str), encoding="utf-8", newline="\n")
    return p.returncode, body


def status():
    return cli("status", "--json")[1]


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


class Rehearsal(unittest.TestCase):
    def test_r01_complete_synthetic_study(self):
        ex_dir = RT / "exp" / "experiments" / "rq2-m7e-rehearsal"
        st = {}
        refused = {}
        c, b = cli("config", "--bind")
        st["bind"] = c == 0 and b["designation"] == "synthetic-validation"
        st0 = status()
        refused["valuation_before_base_states"] = cli("worker", "valuation", "--worker", "g0", "--synthetic-transport")[0] == 3
        st["base_states"] = cli("build", "base_states")[0] == 0
        refused["streams_before_valuation"] = cli("worker", "streams", "--worker", "g0", "--synthetic-transport")[0] == 3
        refused["no_backend_flags"] = cli("worker", "valuation", "--worker", "g0")[0] == 3
        c1, v1 = cli("worker", "valuation", "--worker", "g0", "--synthetic-transport", "--max-units", "10")
        mid = status()
        c2, v2 = cli("worker", "valuation", "--worker", "g1", "--synthetic-transport")
        refused["export_before_complete"] = cli("export")[0] == 3
        s0 = cli("worker", "streams", "--worker", "g0", "--synthetic-transport")
        s1 = cli("worker", "streams", "--worker", "g1", "--synthetic-transport")
        s2 = cli("worker", "streams", "--worker", "g2", "--synthetic-transport")
        st["native"] = cli("build", "native_states")[0] == 0
        st["random_k"] = cli("build", "random_k")[0] == 0
        h1 = cli("worker", "heldout", "--worker", "g0", "--synthetic-transport", "--max-units", "6")
        pre = status()
        h2 = cli("worker", "heldout", "--worker", "g1", "--synthetic-transport")
        ce, exp_ = cli("export")
        final = status()
        # ---------------- artifact consumption (re-verified from disk, never assumed)
        stages = ex_dir / "stages"
        nat = json.loads((stages / "native_states/states.json").read_bytes())
        rnd = json.loads((stages / "random_k/states.json").read_bytes())
        hplan = json.loads((stages / "heldout/plan.json").read_bytes())
        m7a = RT / "exp" / "m7a"
        manifests = {}
        for p in list(m7a.glob("states/*/manifest.json")) + list(m7a.glob("*/states/*/manifest.json")):
            try:
                m = json.loads(p.read_bytes())
                manifests[m["state_id"]] = m
            except (ValueError, KeyError):
                continue
        streams = sorted((stages / "streams/run/streams").iterdir())
        term_shas = {sha(d / "terminal-native-record.json") for d in streams}
        nat_src = {manifests[s]["native_source"]["record_sha256"] for s in nat.values()} if all(s in manifests for s in nat.values()) else set()
        from corpus.state_manifest import canonical_bytes, sha256_bytes
        recs = {sha256_bytes(canonical_bytes(json.loads((d / "terminal-native-record.json").read_bytes()))) for d in streams}
        matched = all(manifests.get(s, {}).get("matched_native_state_id") == nat[f"NATIVE:{l.split(':')[1]}"] for l, s in rnd.items())
        cat_ids = {e["state_id"] for e in hplan["catalog"].values()}
        rep = json.loads((stages / "analysis/report.json").read_bytes())
        comp = json.loads((stages / "analysis/COMPLETENESS.json").read_bytes())
        done_marks = [json.loads(p.read_bytes()) for p in sorted((stages / "streams/queue/done").glob("*.json"))]
        ck_text = "".join(p.read_text(encoding="utf-8") for d in streams for p in sorted((d / "checkpoints").glob("ckpt-*.json")))
        cfg_ok = all(b"ollama_num_ctx: 65536" in (d / "home" / "config.yaml").read_bytes() for d in streams)
        consumption = {
            "native_states_from_stream_records": bool(nat_src) and nat_src <= recs and len(nat) == 2,
            "random_k_matched_to_native": matched and len(rnd) == 2,
            "heldout_catalog_uses_native_and_random": set(nat.values()) <= cat_ids and set(rnd.values()) <= cat_ids,
            "analysis_inputs_current": final["stages"]["analysis"]["status"] == "complete",
            "streams_by_two_worker_processes": sorted(m["worker"] for m in done_marks) == ["g0", "g1"],
            "live_mode_recorded": ck_text.count('"agent-live"') >= 2 and "injected test transport" in ck_text and cfg_ok,
            "exports_written": all(f in comp["files"] for f in ("rows.csv", "rows.jsonl", "tables.md", "report.json",
                                                                 "figure-primary-contrasts.svg")),
            "banner_everywhere": comp["banner"] and rep["banner"] and "SYNTHETIC" in (stages / "analysis/tables.md").read_text(encoding="utf-8")}
        # ---------------- missing committed result is detected (then restored byte-exact)
        vrun = stages / "valuation/run/eval-runs"
        commit = sorted(vrun.rglob("commits/*.json"))[0]
        saved = commit.read_bytes()
        aside = commit.with_suffix(".aside")
        commit.rename(aside)
        broken = status()
        refused["export_with_missing_result"] = cli("export")[0] == 3
        aside.rename(commit)
        restored = status()
        missing_detected = broken["stages"]["valuation"]["status"] != "complete" and not broken["complete"] \
            and restored["complete"] and commit.read_bytes() == saved
        # ---------------- freeze candidate, dependencies, experimental refusal
        f1, f2 = cli("freeze-manifest", "--deploy", "scripts/m7e/configs/deploy.TEMPLATE.json"), \
            cli("freeze-manifest", "--deploy", "scripts/m7e/configs/deploy.TEMPLATE.json")
        dep_code, dep = cli("deps")
        xexp = RT / "experimental.json"
        xexp.write_text(json.dumps({**json.loads((WS / EXPF).read_text(encoding="utf-8")), "designation": "experimental",
                                    "status": "APPROVED", "experiment_id": "x-exp"}), encoding="utf-8")
        refused["experimental_without_approval"] = cli("worker", "valuation", "--worker", "g0", "--synthetic-transport",
                                                       exp=str(xexp.relative_to(WS)).replace("\\", "/"))[0] == 3
        for name in ("report.json", "tables.md", "figure-primary-contrasts.svg", "COMPLETENESS.json", "rows.csv"):
            shutil.copy2(stages / "analysis" / name, OUT / f"rehearsal-{name}")
        ok = (all(st.values()) and all(refused.values()) and all(consumption.values()) and missing_detected
              and not st0["complete"] and st0["current_stage"] == "base_states"
              and c1 == 0 and v1["result"]["executed"] == 10 and mid["stages"]["valuation"]["status"] == "partial" and not mid["complete"]
              and c2 == 0 and s0[0] == 0 and s1[0] == 0 and s0[1]["item"] != s1[1]["item"]
              and (s2[1].get("streams") == "nothing to claim" or (s2[0] == 3 and "already verified complete" in s2[1].get("refused", "")))
              and h1[0] == 0 and not pre["complete"] and h2[0] == 0 and ce == 0 and final["complete"]
              and f1[0] == 0 and f1[1]["freeze_sha256"] == f2[1]["freeze_sha256"]
              and dep_code == 2 and dep.get("verdict") == "NOT READY")
        (OUT / "rehearsal-cli-log.json").write_text(json.dumps(LOG, indent=1, default=str), encoding="utf-8", newline="\n")
        self.assertTrue(check("R01", "complete synthetic study through the operator CLI (11 worker/build processes): base "
                                     "states -> valuation split over 2 workers -> 2 live streams in 2 processes (one claim "
                                     "each, a third worker finds nothing) -> NATIVE -> matched RANDOM-k -> held-out over 2 "
                                     "workers -> analysis + exports; every stage consumed the previous stage's verified "
                                     "artifacts; premature starts/exports refused; partial states never complete; a missing "
                                     "committed result is detected; freeze candidate deterministic; laptop dependencies "
                                     "reported NOT READY; scripted transport refused for an experimental configuration",
                              ok, {"stages": st, "refused": refused, "consumption": consumption,
                                   "missing_detected": missing_detected, "final": {k: v["status"] for k, v in final["stages"].items()},
                                   "deps": {k: dep.get(k) for k in ("verdict", "hermes_import", "alfworld_import")} if isinstance(dep, dict) else dep,
                                   "freeze_sha256": f1[1].get("freeze_sha256") if isinstance(f1[1], dict) else None}))


if __name__ == "__main__":
    unittest.main()
