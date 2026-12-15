"""RQ2 M7B durable checkpoints and attempt records (pure file logic; no Hermes).

Checkpoint chain: ckpt-<index:06d>.json files, each carrying the previous checkpoint's sha256 (hash chain), written
with write-tmp + fsync + os.replace. A single COMMITTED pointer {"index", "sha256"} is replaced atomically AFTER the
checkpoint file exists; it is the ONLY source of truth. A checkpoint file beyond the pointer (crash between the two
writes) is an uncommitted orphan: it is quarantined on resume, never trusted.
Attempt records: attempts/<event_id>.a<n>.<started|completed|aborted|violation>.json; attempt ids are
"<stream_id>:<event_id>:a<n>" (globally unique per stream config + replicate). Attempts are never deleted, so an
interrupted external (model) attempt stays on record even though its state change is discarded.
"""
from __future__ import annotations

import hashlib, json, os
from pathlib import Path


class CheckpointError(RuntimeError):
    pass


def atomic_write(path: Path, data: bytes) -> str:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return hashlib.sha256(data).hexdigest()


def dumps(obj) -> bytes:
    return json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=True).encode("ascii") + b"\n"


class CheckpointStore:
    POINTER = "COMMITTED"

    def __init__(self, stream_dir: Path):
        self.dir = Path(stream_dir) / "checkpoints"
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, i: int) -> Path:
        return self.dir / f"ckpt-{i:06d}.json"

    def pointer(self):
        p = self.dir / self.POINTER
        if not p.exists():
            return None
        try:
            v = json.loads(p.read_bytes())
            if not isinstance(v.get("index"), int) or not isinstance(v.get("sha256"), str):
                raise ValueError("bad pointer fields")
            return v
        except (OSError, ValueError) as e:
            raise CheckpointError(f"COMMITTED pointer unreadable: {e}") from e

    def load_chain(self) -> list:
        """Verify every committed checkpoint and the hash chain; return the committed records (index order)."""
        ptr = self.pointer()
        if ptr is None:
            return []
        recs, prev = [], None
        for i in range(ptr["index"] + 1):
            p = self._path(i)
            try:
                b = p.read_bytes()
                r = json.loads(b)
            except (OSError, ValueError) as e:
                raise CheckpointError(f"checkpoint {i} missing or unreadable: {e}") from e
            if r.get("index") != i or r.get("prev_sha256") != prev:
                raise CheckpointError(f"checkpoint {i} breaks the hash chain")
            prev = hashlib.sha256(b).hexdigest()
            recs.append(r)
        if prev != ptr["sha256"]:
            raise CheckpointError("COMMITTED pointer does not match the last checkpoint")
        return recs

    def orphans(self) -> list:
        ptr = self.pointer()
        last = -1 if ptr is None else ptr["index"]
        return sorted(p.name for p in self.dir.glob("ckpt-*.json") if int(p.stem.split("-")[1]) > last)

    def quarantine_orphans(self) -> list:
        moved = []
        q = self.dir / "uncommitted"
        for name in self.orphans():
            q.mkdir(exist_ok=True)
            os.replace(self.dir / name, q / f"{name}.{len(list(q.iterdir()))}")
            moved.append(name)
        return moved

    def commit(self, record: dict, *, fail_between=None) -> dict:
        ptr = self.pointer()
        idx = 0 if ptr is None else ptr["index"] + 1
        if self.orphans():
            raise CheckpointError("uncommitted checkpoint files present; resume must quarantine them first")
        rec = {**record, "index": idx, "prev_sha256": None if ptr is None else ptr["sha256"]}
        data = dumps(rec)
        sha = atomic_write(self._path(idx), data)
        if fail_between is not None:
            fail_between()                       # test hook: crash after the file, before the pointer
        atomic_write(self.dir / self.POINTER, dumps({"index": idx, "sha256": sha}))
        return rec


class AttemptLog:
    def __init__(self, stream_dir: Path, stream_id: str):
        self.dir = Path(stream_dir) / "attempts"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.stream_id = stream_id

    def count(self, event_id: str) -> int:
        return len(list(self.dir.glob(f"{event_id}.a*.started.json")))

    def start(self, event_id: str, payload: dict) -> str:
        n = self.count(event_id) + 1
        aid = f"{self.stream_id}:{event_id}:a{n}"
        p = self.dir / f"{event_id}.a{n}.started.json"
        if p.exists():
            raise CheckpointError(f"attempt record already exists: {p.name}")
        atomic_write(p, dumps({"attempt_id": aid, "event_id": event_id, "attempt": n, **payload}))
        return aid

    def finish(self, attempt_id: str, outcome: str, payload: dict) -> None:
        if outcome not in ("completed", "aborted", "violation"):
            raise CheckpointError(f"unknown attempt outcome {outcome!r}")
        event_id, n = attempt_id.split(":")[-2], attempt_id.split(":a")[-1]
        atomic_write(self.dir / f"{event_id}.a{n}.{outcome}.json", dumps({"attempt_id": attempt_id, "outcome": outcome, **payload}))

    def unfinished(self) -> list:
        out = []
        for p in sorted(self.dir.glob("*.started.json")):
            base = p.name[: -len(".started.json")]
            if not any((self.dir / f"{base}.{o}.json").exists() for o in ("completed", "aborted", "violation")):
                out.append(json.loads(p.read_bytes())["attempt_id"])
        return out

    def summary(self) -> dict:
        names = [p.name for p in self.dir.glob("*.json")]
        return {o: sum(n.endswith(f".{o}.json") for n in names) for o in ("started", "completed", "aborted", "violation")}
