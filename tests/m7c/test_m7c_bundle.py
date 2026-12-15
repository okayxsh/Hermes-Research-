"""M7C: byte-exact RQ1 bridge bundle, hash-verified import, pilot-package amendment and LOCAL transfer simulation.
No Hermes import; import behaviour is checked in separate `python -I -B` processes. Linux deployment is NOT validated
here (only a byte-exact archive round trip on this Windows laptop). SYNTHETIC — ENGINEERING VALIDATION ONLY."""
import hashlib, json, os, shutil, subprocess, sys, tarfile, unittest
from pathlib import Path

WS = Path(os.environ["RQ2_WS"])
RT = Path(os.environ["RQ2_M7C_RUNTIME"])
RESULTS = []
MAN = json.loads((WS / "manifests/RQ1_BRIDGE_BUNDLE.json").read_text(encoding="utf-8"))
ROOT = WS / MAN["bundle_root"]
RQ1_SRC = WS.parent / "experiment" / "rq1-protocol-migration" / "src"
PROBE = ("import sys, json; sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1])\n"
         "pre = sys.argv[2] if len(sys.argv) > 2 else ''\n"
         "if pre: sys.path.insert(0, pre)\n"
         "if len(sys.argv) > 3 and sys.argv[3] == 'preimport': import rq1\n"
         "try:\n"
         "    import m4b.env_bridge as EB\n"
         "    from pilot import rq1_bundle as B\n"
         "    extra = None\n"
         "    if len(sys.argv) > 3 and sys.argv[3] == 'unauthorised':\n"
         "        try:\n"
         "            import rq1.cli\n"
         "            extra = 'imported'\n"
         "        except B.BundleError as e:\n"
         "            extra = 'refused: ' + str(e)[:80]\n"
         "    r = B.loaded_report()\n"
         "    print(json.dumps({'ok': r['ok'], 'errors': r['errors'], 'modules': r['modules'], 'extra': extra}))\n"
         "except Exception as e:\n"
         "    print(json.dumps({'exception': type(e).__name__, 'message': str(e)[:200]}))\n")
TRANSFER = ["bundles", "manifests/RQ1_BRIDGE_BUNDLE.json", "src/pilot/rq1_bundle.py", "src/m4b"]


def check(tid, desc, ok, detail=None, kind="pure+subprocess"):
    RESULTS.append({"id": tid, "desc": desc, "verdict": "PASS" if ok else "FAIL", "detail": detail, "kind": kind})
    return ok


def sha(b):
    return hashlib.sha256(b).hexdigest()


def git(*a):
    return subprocess.run(["git", "-C", str(WS), *a], capture_output=True, text=True)


def probe(src, pre="", mode=""):
    r = subprocess.run([sys.executable, "-I", "-B", "-c", PROBE, str(src), pre, mode], capture_output=True, text=True,
                       creationflags=0x00000040 if os.name == "nt" else 0)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return {"exception": "no output", "stderr": r.stderr[-300:]}


def transfer_copy(name):
    """Byte-exact archive round trip (tar) of exactly the files the bridge import needs; no sibling RQ1 repository."""
    base = RT / name
    tar_p = base / "rq2-transfer.tar"
    base.mkdir(parents=True)
    with tarfile.open(tar_p, "w") as t:
        for rel in TRANSFER:
            t.add(WS / rel, arcname=f"rq2-workspace/{rel}",
                  filter=lambda ti: None if "__pycache__" in ti.name else ti)
    dest = base / "machine-b"
    with tarfile.open(tar_p) as t:
        t.extractall(dest, filter="data")
    return dest / "rq2-workspace"


class Bundle(unittest.TestCase):
    def test_b01_bundle_bytes(self):
        pilot5 = json.loads((WS / "manifests/M5S_PILOT_PACKAGE.json").read_text(encoding="utf-8"))["files"]
        pins = {k[len("rq1:src/"):]: v for k, v in pilot5.items() if k.startswith("rq1:src/")}
        files = MAN["files"]
        disk = {rel: sha((ROOT / rel).read_bytes()) for rel in files}
        src = {rel: sha((RQ1_SRC / rel).read_bytes()) for rel in files}
        attrs = {rel: git("check-attr", "text", "--", f"{MAN['bundle_root']}/{rel}").stdout.strip().endswith(": unset") for rel in files}
        stored = {rel: git("hash-object", f"--path={MAN['bundle_root']}/{rel}", str(ROOT / rel)).stdout.strip()
                  == git("hash-object", "--no-filters", str(ROOT / rel)).stdout.strip() for rel in files}
        ok = (len(files) == 22 and disk == files and src == files and all(files[k] == v for k, v in pins.items())
              and len(pins) == 11 and all(attrs.values()) and all(stored.values())
              and all(b"\r\n" in (ROOT / rel).read_bytes() for rel in files))
        self.assertTrue(check("B01", "the bundle holds the full 22-file executed RQ1 closure byte-exact (CRLF preserved), equal to "
                                     "the RQ1 sources and to all 11 M5S pins; .gitattributes marks it -text and git stores its "
                                     "bytes without any line-ending filter", ok,
                              {"files": len(files), "newly_hashed": MAN["m5s_pilot_identity_cross_check"]["previously_unhashed_but_executed"]}))

    def test_b02_transfer_simulation(self):
        copy = transfer_copy("transfer-ok")
        r = probe(copy / "src")
        root = (copy / MAN["bundle_root"]).resolve()
        inside = all(Path(f).resolve().is_relative_to(root) for f in r.get("modules", {}).values())
        hashes = all(sha(Path(f).read_bytes()) == MAN["files"][Path(f).resolve().relative_to(root).as_posix()]
                     for f in r.get("modules", {}).values())
        ok = (r.get("ok") is True and not r.get("errors") and len(r.get("modules", {})) >= 10 and inside and hashes
              and not (copy.parent / "experiment").exists())
        self.assertTrue(check("B02", "a byte-exact tar round trip of only the needed files, extracted with NO sibling RQ1 "
                                     "repository, imports the bridge entirely from the verified bundle (every loaded rq1 "
                                     "module inside the copy's bundle and hash-equal to the manifest)", ok,
                              {"modules": len(r.get("modules", {})), "errors": r.get("errors"), "exception": r.get("exception")}))

    def test_b03_adversarial(self):
        out = {}
        lf = transfer_copy("transfer-lf")
        p = lf / MAN["bundle_root"] / "rq1/bridge/models.py"
        p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n"))          # what a platform LF checkout would produce
        out["lf_converted_file"] = probe(lf / "src")
        shadow = RT / "shadow"
        (shadow / "rq1" / "bridge").mkdir(parents=True)
        (shadow / "rq1" / "__init__.py").write_text("SHADOW = True\n", encoding="utf-8")
        (shadow / "rq1" / "bridge" / "__init__.py").write_text("raise SystemExit('shadow rq1 executed')\n", encoding="utf-8")
        out["shadow_first_on_path"] = probe(WS / "src", str(shadow))
        out["preimported_rq1"] = probe(WS / "src", str(shadow), "preimport")
        out["unauthorised_module"] = probe(WS / "src", "", "unauthorised")
        pyc = transfer_copy("transfer-pyc")
        cache = pyc / MAN["bundle_root"] / "rq1" / "bridge" / "__pycache__"
        cache.mkdir()
        (cache / f"episode_manager.cpython-{sys.version_info.major}{sys.version_info.minor}.pyc").write_bytes(b"\x00" * 64)
        out["planted_pyc_ignored"] = probe(pyc / "src")
        ok = (out["lf_converted_file"].get("exception") == "BundleError" and "does not match" in out["lf_converted_file"].get("message", "")
              and out["shadow_first_on_path"].get("ok") is True
              and out["preimported_rq1"].get("exception") == "BundleError"
              and str(out["unauthorised_module"].get("extra", "")).startswith("refused")
              and out["planted_pyc_ignored"].get("ok") is True)
        self.assertTrue(check("B03", "fail closed: an LF-converted bundle file is refused; a shadow rq1 package first on sys.path "
                                     "is never executed (the verified finder wins); rq1 imported before the bundle is refused; an "
                                     "unlisted rq1 module is refused; a planted .pyc is ignored (code compiles from verified "
                                     "bytes)", ok, {k: {kk: v.get(kk) for kk in ("ok", "exception", "message", "extra")} for k, v in out.items()}))

    def test_b04_pilot_amendment(self):
        sys.path.insert(0, str(WS / "src"))
        from pilot import code_identity as CI
        m7c = CI.load_manifest(WS)
        m5s_unchanged = (git("rev-parse", "HEAD:manifests/M5S_PILOT_PACKAGE.json").stdout.strip()
                         == git("hash-object", "--no-filters", str(WS / "manifests/M5S_PILOT_PACKAGE.json")).stdout.strip())
        arch = {rel: sha((WS / v["archive"]).read_bytes()) == v["m5s_sha256"]
                for rel, v in m7c["previous_package"]["archived_m5s_code"].items()}
        bundle_keys = [k for k in m7c["files"] if k.startswith("rq1-bundle:")]
        ok = (CI.MANIFEST == "manifests/M7C_PILOT_PACKAGE.json" and CI.compare(CI.current_identity(WS), m7c) == []
              and len(bundle_keys) == 22 and not any(k.startswith("rq1:") for k in m7c["files"])
              and all(v["m5s"] == v["bundle"] for v in m7c["rq1_pins_preserved"].values())
              and m7c["previous_package"]["identity_sha256"] == "929b7aff143e1f009930afae1f109c6d20c391c710371b404a346a1b7b788c74"
              and arch and all(arch.values()) and m5s_unchanged
              and sorted(m7c["changes_from_m5s"]["changed"]) == ["src/m4b/env_bridge.py", "src/pilot/code_identity.py"])
        self.assertTrue(check("B04", "explicit pilot-package amendment: the M7C identity verifies, covers the 22 bundle files + "
                                     "manifest instead of 11 sibling-repo files, preserves every M5S RQ1 pin; the M5S manifest "
                                     "is unchanged and both replaced M5S files are archived byte-exact", ok,
                              {"identity": m7c["identity_sha256"], "archived": arch}))


if __name__ == "__main__":
    unittest.main()
