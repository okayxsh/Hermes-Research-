"""Shared helpers for M3 tests (imported after run_m3.py has set up the isolated home and sys.path)."""
import hashlib, json, os, shutil, time
from pathlib import Path

OUT = Path(os.environ["RQ2_M3_OUT"])
WS = Path(os.environ["RQ2_WS"])
HOME = Path(os.environ["HERMES_HOME"])
SKILLS = HOME / "skills"
M2_CLEAN = WS / "results" / "m2" / "run-A-1" / "home" / "skills"   # READ-ONLY source of the clean adopted library
RESULTS = []


def inside(p: Path) -> Path:
    rp = p.resolve()
    rp.relative_to(HOME.resolve())          # never touch anything outside this run's home
    return rp


def sha_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def m2_clean_fingerprint() -> str:
    """Fingerprint of the clean M2 library: .usage.json + every SKILL.md (read-only)."""
    h = hashlib.sha256()
    h.update(sha_file(M2_CLEAN / ".usage.json").encode())
    for d in sorted(p for p in M2_CLEAN.iterdir() if p.is_dir() and p.name.startswith("rq1-")):
        h.update(f"{d.name}:{sha_file(d / 'SKILL.md')}\n".encode())
    return h.hexdigest()


def copy_m2_library(pause_every: int = 10, pause_s: float = 0.5) -> list:
    """Disposable copy of the clean M2 library (skill dirs + .usage.json only), paced. Returns slugs."""
    assert "rq2-workspace" in str(HOME.resolve())
    SKILLS.mkdir(parents=True, exist_ok=True)
    slugs = sorted(p.name for p in M2_CLEAN.iterdir() if p.is_dir() and p.name.startswith("rq1-"))
    for i, s in enumerate(slugs, 1):
        (SKILLS / s).mkdir()
        with open(SKILLS / s / "SKILL.md", "xb") as f:
            f.write((M2_CLEAN / s / "SKILL.md").read_bytes())
        if i % pause_every == 0:
            time.sleep(pause_s)
    with open(SKILLS / ".usage.json", "xb") as f:
        f.write((M2_CLEAN / ".usage.json").read_bytes())
    return slugs


def fixture_text(name: str) -> str:
    return (f"---\nname: {name}\ndescription: \"M3 synthetic fixture {name}\"\n---\n"
            f"Synthetic fixture skill for virtual-clock verification. No research content.")


def make_fixture(name: str) -> None:
    d = inside(SKILLS / name)
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(fixture_text(name), encoding="utf-8")


def record(tid, title, inp, expected, observed, note="", verdict=None):
    v = verdict or ("PASS" if expected == observed else "FAIL")
    RESULTS.append({"id": tid, "title": title, "input": inp, "expected": expected, "observed": observed,
                    "verdict": v, "note": note})
    return v


def remove(p: Path) -> None:
    p = inside(p)
    if p.is_dir():
        shutil.rmtree(p)
    elif p.exists():
        p.unlink()
