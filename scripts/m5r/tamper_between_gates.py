"""M5R: a code/identity change BETWEEN gates of a live (offline) run is refused; byte-exact restoration is accepted.

The runner compares the executed code with manifests/M5R_PILOT_PACKAGE.json. Here one recorded hash is flipped (what
the runner sees after any source edit), the next gate is attempted (must exit 3, nothing written), the manifest bytes
are restored and verified, and `--status` must work again. No source file is touched.
Usage: python -E scripts/m5r/tamper_between_gates.py <config> <next-gate> <out.json>
"""
import hashlib, json, os, subprocess, sys
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
cfg_path, gate, out = sys.argv[1], sys.argv[2], Path(sys.argv[3]).resolve()
out.relative_to(WS)
if out.exists():
    sys.exit(f"REFUSING: {out} exists")
MAN = WS / "manifests" / "M5R_PILOT_PACKAGE.json"
RG = WS / "scripts" / "pilot" / "run_gate.py"
LOW = {"creationflags": 0x40} if os.name == "nt" else {"preexec_fn": lambda: os.nice(10)}
run_id = json.loads(Path(cfg_path).read_text(encoding="utf-8"))["run_id"]
gate_dir = WS / "results" / "pilot" / run_id / gate


def run(g):
    p = subprocess.run([sys.executable, "-E", str(RG), cfg_path, g], capture_output=True, text=True, **LOW)
    return {"exit": p.returncode, "stdout": p.stdout.strip()[:500]}


original = MAN.read_bytes()
sha0 = hashlib.sha256(original).hexdigest()
man = json.loads(original)
victim = "src/pilot/driver.py"
man["files"][victim] = "f" * 64
try:
    MAN.write_bytes((json.dumps(man, indent=1) + "\n").encode("utf-8"))
    tampered = run(gate)
    created_while_tampered = gate_dir.exists()
finally:
    MAN.write_bytes(original)
restored_ok = hashlib.sha256(MAN.read_bytes()).hexdigest() == sha0
after = run("--status")
checks = {"gate_refused_while_code_differs": tampered["exit"] == 3 and "does not match" in tampered["stdout"]
          and victim in tampered["stdout"],
          "nothing_written_for_refused_gate": not created_while_tampered,
          "manifest_restored_byte_exact": restored_ok,
          "run_usable_again_after_restoration": after["exit"] == 0}
rep = {"schema": "rq2-m5r-tamper-between-gates-v1", "verdict": "PASS" if all(checks.values()) else "FAIL",
       "checks": checks, "tampered_attempt": tampered, "status_after_restore": after, "victim": victim}
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(rep, indent=1), encoding="utf-8")
print(json.dumps({"verdict": rep["verdict"], "checks": checks}, indent=1))
