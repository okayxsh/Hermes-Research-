"""M5R runner-level fail-closed check: the REAL gate runner (subprocess, low priority) refuses unsafe university
configurations and invalid resumes with exit code 3, BEFORE any Hermes import, model client or request.

All configs are disposable copies of the shipped template written under <out>/configs; crafted run states live under
results/pilot/m5r-refusal-* (RQ2-owned, disposable). No server is contacted: every refusal happens before networking,
and nothing listens on the example ports on this laptop. Usage: python -E scripts/m5r/runner_refusal_check.py <out-dir>
"""
import hashlib, json, os, subprocess, sys
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
out = Path(sys.argv[1]).resolve()
out.relative_to(WS)
if out.exists():
    sys.exit(f"REFUSING: {out} exists")
(out / "configs").mkdir(parents=True)
sys.dont_write_bytecode = True
RG = WS / "scripts" / "pilot" / "run_gate.py"
LOW = {"creationflags": 0x40} if os.name == "nt" else {"preexec_fn": lambda: os.nice(10)}
TEMPLATE = json.loads((WS / "scripts/pilot/configs/university-pilot.TEMPLATE.json").read_text(encoding="utf-8"))
IDENT = json.loads((WS / "manifests/M5R_PILOT_PACKAGE.json").read_text(encoding="utf-8"))["identity_sha256"]


def cfg(name, run_id, base=None, approved=None, prohibited=None):
    c = json.loads(json.dumps(TEMPLATE))
    c["run_id"] = run_id
    if base is not None:
        c["endpoint"]["base_url"] = base
        c["isolation"]["approved_rq2_endpoint"] = approved if approved is not None else base
    if prohibited is not None:
        c["isolation"]["prohibited_endpoints"] = prohibited
    p = out / "configs" / f"{name}.json"
    p.write_text(json.dumps(c, indent=1), encoding="utf-8")
    return p


def run(config, gate):
    p = subprocess.run([sys.executable, "-E", str(RG), str(config), gate], capture_output=True, text=True, **LOW)
    return {"exit": p.returncode, "stdout": p.stdout.strip()[:600], "stderr_tail": p.stderr.strip()[-300:]}


def craft_state(run_id, config, identity, gates):
    d = WS / "results" / "pilot" / run_id
    d.mkdir(parents=True, exist_ok=False)
    st = {"schema": "rq2-pilot-state-v2", "mode": "university-pilot", "data_class": "crafted refusal fixture",
          "config_sha256": hashlib.sha256(Path(config).read_bytes()).hexdigest(), "code_identity_sha256": identity,
          "amendments": [], "created_utc": "fixture", "stopped": None,
          "gates": {g: {"verdict": "PASS", "report": "fixture", "report_sha256": "fixture", "attempt": 1} for g in gates}}
    (d / "pilot-state.json").write_text(json.dumps(st, indent=1), encoding="utf-8")
    return d


ok_base, rq1 = "http://127.0.0.1:11600/v1", ["http://127.0.0.1:11500"]
cases = {
    "E1_template_unedited_placeholders": (cfg("e1", "m5r-refusal-e1"), "G0", "placeholder"),
    "E2_default_ollama_port_11434": (cfg("e2", "m5r-refusal-e2", "http://127.0.0.1:11434/v1", prohibited=rq1), "G0", "11434"),
    "E3_prohibited_rq1_via_localhost_alias": (cfg("e3", "m5r-refusal-e3", "http://localhost:11500/v1", prohibited=rq1), "G0", "same server"),
    "E4_prohibited_rq1_via_ipv6_loopback": (cfg("e4", "m5r-refusal-e4", "http://[::1]:11500/v1", prohibited=rq1), "G0", "same server"),
    "E5_base_url_not_the_approved_endpoint": (cfg("e5", "m5r-refusal-e5", ok_base, approved="http://127.0.0.1:11601/v1",
                                                  prohibited=rq1), "G0", "approved_rq2_endpoint"),
    "E6_no_rq1_endpoints_declared": (cfg("e6", "m5r-refusal-e6", ok_base, prohibited=[]), "G0", "prohibited_endpoints"),
}
rows = {}
for name, (c, gate, needle) in cases.items():
    r = run(c, gate)
    rows[name] = {**r, "expected_text": needle,
                  "refused_before_any_run_state": r["exit"] == 3 and "REFUSED" in r["stdout"] and needle in r["stdout"]
                  and not (WS / "results" / "pilot" / json.loads(Path(c).read_text(encoding="utf-8"))["run_id"]).exists()}
# E7: safe endpoint, G0/G1 recorded PASS, but no approvals / isolation evidence -> live gate G2 refused
c7 = cfg("e7", "m5r-refusal-e7", ok_base, prohibited=rq1)
d7 = craft_state("m5r-refusal-e7", c7, IDENT, ["G0", "G1"])
r7 = run(c7, "G2")
rows["E7_live_gate_without_approvals_or_isolation_evidence"] = {
    **r7, "refused": r7["exit"] == 3 and "live inference not permitted" in r7["stdout"] and "approval" in r7["stdout"]
    and not (d7 / "G2").exists()}
# E8: run started under different code (tampered / changed package) -> refused on resume
c8 = cfg("e8", "m5r-refusal-e8", ok_base, prohibited=rq1)
d8 = craft_state("m5r-refusal-e8", c8, "0" * 64, ["G0"])
r8 = run(c8, "G1")
rows["E8_resume_after_code_change"] = {**r8, "refused": r8["exit"] == 3 and "executable code changed" in r8["stdout"]
                                       and not (d8 / "G1").exists()}
# E9: a pre-M5R run state (M5P offline run 2, read-only) cannot be resumed under the new package
r9 = run(WS / "scripts/pilot/configs/offline-validation.json", "--status")
rows["E9_pre_m5r_state_not_resumable"] = {**r9, "refused": r9["exit"] == 3 and "no recorded code identity" in r9["stdout"]}
checks = {k: bool(v.get("refused_before_any_run_state", v.get("refused"))) for k, v in rows.items()}
rep = {"schema": "rq2-m5r-runner-refusal-v1", "verdict": "PASS" if all(checks.values()) else "FAIL", "checks": checks,
       "rows": rows, "code_identity": IDENT,
       "note": "refusals precede network policy install (endpoint cases) or any request (live-gate case)"}
(out / "runner-refusal.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
print(json.dumps({"verdict": rep["verdict"], "checks": checks}, indent=1))
