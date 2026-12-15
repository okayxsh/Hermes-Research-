"""M5R skill-library integrity: frozen per-condition snapshots, pre-episode rebuild + verification, post-episode
classification of every change as allowed viewing telemetry or a prohibited mutation.

Layering (no single mechanism is trusted):
  1. prevention  - pilot.library_guard_plugin vetoes skill_manage via Hermes's native pre_tool_call hook
                   (fail-open in Hermes if the hook raises; therefore never relied on alone);
  2. detection   - post_check() compares the whole skill tree and every usage-record field with the frozen snapshot;
  3. containment - rebuild() restores the frozen state (removing unknown files/dirs) before every episode and after a
                   violation; verify() must then report zero differences or the episode does not start.
All writes/deletions are confined to `allowed_root` (the disposable RQ2 runtime) and refuse symlinks.

Allowed telemetry (from tools/skill_usage.py bump_view/bump_use): view_count / use_count may increase;
last_viewed_at / last_used_at may change ONLY to the episode's virtual time. Every other field, file, directory or
usage record change is a mutation. Lock files (*.lock, .locks/) are volatile and ignored (never deleted).
"""
from __future__ import annotations

import hashlib, json, os
from pathlib import Path

TELEMETRY_COUNTERS = ("view_count", "use_count")
TELEMETRY_STAMPS = ("last_viewed_at", "last_used_at")
USAGE = ".usage.json"


class LibraryIntegrityError(RuntimeError):
    pass


def _volatile(rel: str) -> bool:
    return rel.endswith(".lock") or rel.startswith(".locks/") or rel == ".locks" or rel.endswith(".tmp")


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class LibraryGuard:
    def __init__(self, skills_root: Path, allowed_root: Path):
        self.root = Path(skills_root).resolve()
        self.allowed = Path(allowed_root).resolve()
        if not self.root.is_relative_to(self.allowed):
            raise LibraryIntegrityError(f"skills root {self.root} is outside the disposable root {self.allowed}")
        self.frozen: dict = {}

    # ---------- scanning ----------
    def _scan(self):
        files, dirs, links = {}, set(), []
        for dp, dns, fns in os.walk(self.root, followlinks=False):
            d = Path(dp)
            for n in list(dns):
                p = d / n
                rel = p.relative_to(self.root).as_posix()
                if p.is_symlink():
                    links.append(rel)
                    dns.remove(n)
                elif not _volatile(rel):
                    dirs.add(rel)
            for n in fns:
                p = d / n
                rel = p.relative_to(self.root).as_posix()
                if p.is_symlink():
                    links.append(rel)
                elif not _volatile(rel) and rel != USAGE:
                    files[rel] = p.read_bytes()
        usage = (self.root / USAGE).read_bytes() if (self.root / USAGE).exists() else None
        return files, dirs, links, usage

    def freeze(self, condition: str) -> dict:
        files, dirs, links, usage = self._scan()
        if links:
            raise LibraryIntegrityError(f"symlinks in the skill tree: {links[:5]}")
        if usage is None:
            raise LibraryIntegrityError("no .usage.json to freeze")
        self.frozen[condition] = {"files": files, "dirs": dirs, "usage": usage}
        return self.manifest(condition)

    def manifest(self, condition: str) -> dict:
        f = self.frozen[condition]
        return {"condition": condition, "files": {k: _sha(v) for k, v in sorted(f["files"].items())},
                "dirs": sorted(f["dirs"]), "usage_sha256": _sha(f["usage"]),
                "snapshot_sha256": _sha(json.dumps([{k: _sha(v) for k, v in sorted(f["files"].items())},
                                                    sorted(f["dirs"]), _sha(f["usage"])]).encode())}

    # ---------- comparison ----------
    def differences(self, condition: str, *, include_usage: bool = True) -> list:
        fz = self.frozen[condition]
        files, dirs, links, usage = self._scan()
        diff = [f"symlink present: {x}" for x in links]
        diff += [f"unknown file: {k}" for k in sorted(set(files) - set(fz["files"]))]
        diff += [f"missing file: {k}" for k in sorted(set(fz["files"]) - set(files))]
        diff += [f"modified file: {k}" for k in sorted(set(files) & set(fz["files"])) if files[k] != fz["files"][k]]
        diff += [f"unknown dir: {k}" for k in sorted(dirs - fz["dirs"])]
        diff += [f"missing dir: {k}" for k in sorted(fz["dirs"] - dirs)]
        if include_usage and usage != fz["usage"]:
            diff.append("usage metadata differs from the frozen snapshot")
        return diff

    def verify(self, condition: str) -> None:
        d = self.differences(condition)
        if d:
            raise LibraryIntegrityError(f"skill library != frozen '{condition}' snapshot: {d[:8]}")

    # ---------- containment ----------
    def _inside(self, p: Path) -> Path:
        rp = p.resolve() if not p.is_symlink() else p.parent.resolve() / p.name
        if not rp.is_relative_to(self.root) or not self.root.is_relative_to(self.allowed):
            raise LibraryIntegrityError(f"refusing to touch {p}: outside the disposable skill root")
        return rp

    def rebuild(self, condition: str) -> dict:
        fz = self.frozen[condition]
        files, dirs, links, _ = self._scan()
        actions = {"removed_links": [], "removed_files": [], "removed_dirs": [], "restored_files": []}
        for rel in links:
            p = self._inside(self.root / rel)
            p.unlink()
            actions["removed_links"].append(rel)
        for rel in sorted(set(files) - set(fz["files"])):
            self._inside(self.root / rel).unlink()
            actions["removed_files"].append(rel)
        for rel in sorted(dirs - fz["dirs"], key=lambda r: -r.count("/")):
            p = self._inside(self.root / rel)
            for dp, dns, fns in os.walk(p, topdown=False):          # only volatile leftovers can remain here
                for n in fns:
                    self._inside(Path(dp) / n).unlink()
                for n in dns:
                    self._inside(Path(dp) / n).rmdir()
            p.rmdir()
            actions["removed_dirs"].append(rel)
        for rel in sorted(fz["dirs"]):
            self._inside(self.root / rel).mkdir(parents=True, exist_ok=True)
        for rel, data in sorted(fz["files"].items()):
            p = self._inside(self.root / rel)
            if not p.exists() or p.read_bytes() != data:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
                actions["restored_files"].append(rel)
        self._inside(self.root / USAGE).write_bytes(fz["usage"])
        return actions

    def rebuild_and_verify(self, condition: str) -> dict:
        actions = self.rebuild(condition)
        self.verify(condition)
        return actions

    # ---------- post-episode classification ----------
    def post_check(self, condition: str, virtual_time: str) -> dict:
        fz = self.frozen[condition]
        content = self.differences(condition, include_usage=False)
        metadata, telemetry = [], []
        try:
            before = json.loads(fz["usage"])
            after = json.loads((self.root / USAGE).read_bytes())
        except (OSError, ValueError) as e:
            return {"content_mutations": content, "metadata_mutations": [f"usage metadata unreadable: {e}"],
                    "telemetry_changes": [], "violation": True}
        for s in sorted(set(after) - set(before)):
            metadata.append(f"new usage record: {s}")
        for s in sorted(set(before) - set(after)):
            metadata.append(f"usage record removed: {s}")
        for s in sorted(set(before) & set(after)):
            b, a = before[s], after[s]
            if not isinstance(a, dict) or not isinstance(b, dict):
                metadata.append(f"{s}: record not an object")
                continue
            for k in sorted(set(a) | set(b)):
                if a.get(k) == b.get(k):
                    continue
                if k in TELEMETRY_COUNTERS and isinstance(a.get(k), int) and isinstance(b.get(k), int) and a[k] > b[k]:
                    telemetry.append(f"{s}.{k} {b[k]}->{a[k]}")
                elif k in TELEMETRY_STAMPS and a.get(k) == virtual_time:
                    telemetry.append(f"{s}.{k} -> {virtual_time}")
                else:
                    metadata.append(f"{s}.{k}: {b.get(k)!r} -> {a.get(k)!r}")
        return {"content_mutations": content, "metadata_mutations": metadata, "telemetry_changes": telemetry,
                "violation": bool(content or metadata)}
