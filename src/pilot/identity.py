"""G0/G8 identity and isolation evidence (read-only; stdlib only).

Collected, never assumed:
  * Hermes code identity: the verified commit zip (sha256 locked in manifests/M1_ENVIRONMENT_LOCK.json) or a git checkout;
  * dependency versions installed vs pinned in Hermes's own uv.lock;
  * the RQ1 modules RQ2 imports read-only (hashes, so a moved/changed RQ1 snapshot is detected);
  * metadata fingerprints of RQ1-protected paths (G8 compares pre vs post; live RQ1 output dirs are only scanned for
    RQ2-named intrusions, because a running RQ1 job legitimately changes them).
"""
from __future__ import annotations

import hashlib, importlib.metadata as md, os, platform, re, sys, zipfile
from pathlib import Path

HERMES_COMMIT = "bf0203a794a07aac3ff764972ab9087baa4e4f4e"
HERMES_ZIP_SHA256 = "1577fbf33dead6912895e2bdb1b85ea72b11179647be77160de55f98d4678016"
ZIP_PREFIX = f"hermes-agent-{HERMES_COMMIT}/"
PIN_PACKAGES = ["openai", "httpx", "httpcore", "pydantic", "pydantic-core", "anyio", "jiter", "distro", "sniffio",
                "tqdm", "typing-extensions", "ruamel-yaml", "snowballstemmer", "pyyaml", "certifi", "h11", "idna"]
RQ1_IMPORTED = ["src/rq1/bridge/episode_manager.py", "src/rq1/bridge/environment.py", "src/rq1/bridge/models.py",
                "src/rq1/bridge/adapters/alfworld_v042.py", "src/rq1/bridge/adapters/base.py",
                "src/rq1/bridge/adapters/capabilities.py", "src/rq1/bridge/adapters/task_index.py",
                "src/rq1/bridge/adapters/unseen_access.py", "src/rq1/hermes/plugin_runtime.py",
                "src/rq1/recovery/models.py", "src/rq1/recovery/state_digest.py"]


def sha256_file(p: Path, block: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(block), b""):
            h.update(b)
    return h.hexdigest()


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def pinned_versions(hermes_zip: Path, names=PIN_PACKAGES) -> dict:
    text = zipfile.ZipFile(hermes_zip).read(ZIP_PREFIX + "uv.lock").decode("utf-8")
    out = {}
    for n in names:
        m = re.search(r'\[\[package\]\]\nname = "' + re.escape(n) + r'"\nversion = "([^"]+)"', text)
        out[n] = m.group(1) if m else None
    return out


def installed_versions(names=PIN_PACKAGES) -> dict:
    have = {_norm(d.metadata["Name"]): d.version for d in md.distributions() if d.metadata["Name"]}
    return {n: have.get(_norm(n)) for n in names}


def hermes_identity(hermes_zip: Path | None, checkout: Path | None = None) -> dict:
    out = {"expected_commit": HERMES_COMMIT}
    if hermes_zip is not None:
        z = Path(hermes_zip)
        out.update(kind="zip", path=str(z), exists=z.is_file(),
                   sha256=sha256_file(z) if z.is_file() else None, expected_sha256=HERMES_ZIP_SHA256)
        out["match"] = out["sha256"] == HERMES_ZIP_SHA256
    if checkout is not None:
        head = None
        g = Path(checkout) / ".git" / "HEAD"
        if g.is_file():
            ref = g.read_text().strip()
            if ref.startswith("ref: "):
                rp = Path(checkout) / ".git" / ref[5:]
                head = rp.read_text().strip() if rp.is_file() else None
            else:
                head = ref
        out["checkout"] = {"path": str(checkout), "head": head, "match": head == HERMES_COMMIT}
    return out


def python_identity() -> dict:
    v = sys.version_info
    return {"version": sys.version.split()[0], "executable": sys.executable, "platform": platform.platform(),
            "supported_by_hermes": (3, 11) <= (v.major, v.minor) < (3, 15)}


def rq1_snapshot(rq1_repo: Path) -> dict:
    return {p: (sha256_file(rq1_repo / p) if (rq1_repo / p).is_file() else None) for p in RQ1_IMPORTED}


def fingerprint(paths: list, max_files: int = 200_000) -> dict:
    """{path: {rel: [size, mtime_ns]}} metadata only (no content reads)."""
    out = {}
    for root in paths:
        r, entries, n = Path(root), {}, 0
        if r.is_file():
            st = r.stat()
            out[str(r)] = {".": [st.st_size, st.st_mtime_ns]}
            continue
        for dp, dns, fns in os.walk(r):
            dns.sort()
            for fn in sorted(fns):
                fp = Path(dp) / fn
                try:
                    st = fp.stat()
                except OSError:
                    continue
                entries[fp.relative_to(r).as_posix()] = [st.st_size, st.st_mtime_ns]
                n += 1
                if n >= max_files:
                    entries["__truncated__"] = [n, 0]
                    break
        out[str(r)] = entries
    return out


def intrusions(paths: list, needle: str = "rq2") -> list:
    """Files/dirs whose NAME contains `needle` inside RQ1 live paths (RQ2 must never write there)."""
    hits = []
    for root in paths:
        for dp, dns, fns in os.walk(root):
            for n in dns + fns:
                if needle in n.lower():
                    hits.append(str(Path(dp) / n))
    return hits


def hermes_home_ok(hermes_home: str, workspace: Path) -> dict:
    h = Path(hermes_home).resolve()
    real_user = Path.home() / ".hermes"
    return {"hermes_home": str(h), "inside_workspace": str(h).startswith(str(workspace.resolve())),
            "is_user_default": h == real_user.resolve() if real_user.exists() else False}


if __name__ == "__main__":      # python -E -m pilot.identity <hermes-zip>  (prints pinned vs installed)
    import json
    zp = Path(sys.argv[1])
    print(json.dumps({"pinned_in_uv_lock": pinned_versions(zp), "installed": installed_versions(),
                      "python": python_identity()}, indent=1))
