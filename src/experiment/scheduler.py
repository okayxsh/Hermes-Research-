"""RQ2 multi-worker scheduling primitives (M7D): exclusive claims, recorded decisions, evidence-based release.

Work items are coarse and deterministic: one item per independent valuation/held-out unit (the M7C runner's own per-unit
claims) and ONE item per longitudinal stream replicate (a stream's episodes always run sequentially inside one claim).
  * claim:    O_EXCL file holding {worker, host, pid, process start time, gpu, endpoint}; two workers can never hold the
              same item; every decision is recorded as its own O_EXCL file under schedule/ (append-only, no shared log).
  * order:    items are offered in a fixed deterministic order (plan order); which worker took which item is recorded.
  * done:     O_EXCL marker with the verified output hash; a done item is never offered again.
  * release:  a claim is NEVER removed because a heartbeat expired. Accepted evidence:
                process-gone           the claim's host is this host and the probe shows that pid is not running, or
                                       that it now belongs to a different process (start time differs);
                operator-attestation   a named operator states the worker is gone; refused if the probe shows the
                                       claimed process alive on this host.
              The claim is moved aside with its evidence (never deleted); attempt histories are untouched, and for M7C
              evaluation units the dead worker's open attempts are closed as aborted with the evidence.
"""
from __future__ import annotations

import json, os, socket, time
from pathlib import Path


class ClaimError(RuntimeError):
    pass


class ReleaseRefused(ClaimError):
    pass


# ------------------------------------------------------------------ process identity / liveness
def process_start(pid: int):
    """Process start time token (Linux /proc stat field 22; Windows creation FILETIME); None if unavailable."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        return int(stat.rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        pass
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.windll.kernel32
            h = k32.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return None
            c, e, kt, ut = (wintypes.FILETIME() for _ in range(4))
            ok = k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(kt), ctypes.byref(ut))
            code = wintypes.DWORD()
            alive = k32.GetExitCodeProcess(h, ctypes.byref(code)) and code.value == 259     # STILL_ACTIVE
            k32.CloseHandle(h)
            return (c.dwHighDateTime << 32 | c.dwLowDateTime) if ok and alive else None
        except Exception:  # noqa: BLE001
            return None
    return None


class LocalProbe:
    def __init__(self, host=None):
        self.host = host or socket.gethostname()

    def me(self) -> dict:
        pid = os.getpid()
        return {"host": self.host, "pid": pid, "start": process_start(pid)}

    def status(self, host, pid, start) -> str:
        if host != self.host:
            return "unknown"                                  # another machine: not verifiable from here
        cur = process_start(pid)
        if cur is None:
            return "dead"
        if start is not None and cur != start:
            return "dead"                                      # pid reused by a different process
        return "alive"


def _excl_write(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    with os.fdopen(fd, "wb") as f:
        f.write(json.dumps(obj, sort_keys=True).encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())


def _unlink(path: Path, tries: int = 200) -> None:
    """Remove a file; on Windows a concurrent reader holds a sharing lock for a moment, so retry briefly (bounded)."""
    for i in range(tries):
        try:
            path.unlink()
            return
        except FileNotFoundError:
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.005)


def _safe(item: str) -> str:
    return item.replace(":", "__").replace("/", "_")


class WorkQueue:
    def __init__(self, root: Path, items: list):
        self.root = Path(root)
        self.items = list(items)                               # deterministic order
        for d in ("claims", "done", "released", "schedule"):
            (self.root / d).mkdir(parents=True, exist_ok=True)

    def _claim_path(self, item):
        return self.root / "claims" / f"{_safe(item)}.json"

    def claim_of(self, item):
        p = self._claim_path(item)
        try:
            return json.loads(p.read_bytes())
        except (OSError, ValueError):
            return None

    def is_done(self, item):
        return (self.root / "done" / f"{_safe(item)}.json").exists()

    def _record(self, decision: dict):
        _excl_write(self.root / "schedule" / f"{time.time_ns():020d}-{decision['worker']}-{_safe(decision['item'])}-"
                                             f"{decision['decision']}.json", decision)

    def claim(self, item: str, worker: dict) -> bool:
        if self.is_done(item):
            return False
        try:
            _excl_write(self._claim_path(item), {"item": item, **worker, "claimed_utc": time.time()})
        except FileExistsError:
            return False
        if self.is_done(item):                        # finished between our check and our claim: done is written
            _unlink(self._claim_path(item))           # BEFORE the old claim is removed, so this re-check is reliable
            return False
        self._record({"item": item, "worker": worker["worker"], "decision": "claimed"})
        return True

    def next_for(self, worker: dict, eligible=lambda item: True):
        for it in self.items:                         # the exclusive create decides; no racy pre-read of claims
            if not self.is_done(it) and eligible(it) and self.claim(it, worker):
                return it
        return None

    def done(self, item: str, worker: dict, output_sha256: str):
        c = self.claim_of(item)
        if not c or c.get("worker") != worker["worker"]:
            raise ClaimError(f"{item}: cannot complete an item this worker does not hold")
        _excl_write(self.root / "done" / f"{_safe(item)}.json", {"item": item, "worker": worker["worker"],
                                                                 "output_sha256": output_sha256})
        _unlink(self._claim_path(item))
        self._record({"item": item, "worker": worker["worker"], "decision": "done"})

    def release(self, item: str, evidence: dict, probe, by: str) -> dict:
        c = self.claim_of(item)
        if c is None:
            raise ReleaseRefused(f"{item}: no claim to release")
        check_release_evidence(c, evidence, probe)
        n = len(list((self.root / "released").glob(f"{_safe(item)}.*.json"))) + 1
        _excl_write(self.root / "released" / f"{_safe(item)}.{n}.json", {"claim": c, "evidence": evidence, "by": by})
        _unlink(self._claim_path(item))
        self._record({"item": item, "worker": by, "decision": "released", "from": c.get("worker")})
        return c


def check_release_evidence(claim: dict, evidence: dict, probe) -> None:
    kind = (evidence or {}).get("kind")
    st = probe.status(claim.get("host"), claim.get("pid"), claim.get("start"))
    if kind in ("heartbeat-expired", "timeout", None):
        raise ReleaseRefused("an expired heartbeat or timeout is not evidence that the worker stopped")
    if kind == "process-gone":
        if st != "dead":
            raise ReleaseRefused(f"process-gone not verified (probe status {st!r}; only verifiable on the claim's host)")
        return
    if kind == "operator-attestation":
        if st == "alive":
            raise ReleaseRefused("the claimed process is alive on this host: attestation refused")
        if not all(str(evidence.get(k) or "").strip() for k in ("operator", "statement", "utc")):
            raise ReleaseRefused("operator-attestation needs operator, statement and utc")
        if str(claim.get("pid")) not in evidence["statement"] or str(claim.get("host")) not in evidence["statement"]:
            raise ReleaseRefused("the attestation statement must name the claimed host and pid")
        return
    raise ReleaseRefused(f"unknown evidence kind {kind!r}")


# ------------------------------------------------------------------ M7C evaluation-unit claims
def worker_identity_path(run_dir: Path, plan_id: str, worker: str) -> Path:
    return Path(run_dir) / "eval-runs" / plan_id / "workers" / f"{worker}.identity.json"


def register_worker(run_dir: Path, plan_id: str, worker: str, ident: dict, gpu: str | None, endpoint: str | None):
    p = worker_identity_path(run_dir, plan_id, worker)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({**ident, "worker": worker, "gpu_uuid": gpu, "endpoint": endpoint}), encoding="utf-8")


def release_eval_unit(run_dir: Path, plan_id: str, unit_key: str, evidence: dict, probe, by: str) -> dict:
    """Release a dead worker's M7C unit claim: claim moved aside with evidence, its open attempts closed as aborted."""
    from streams.checkpoints import AttemptLog
    d = Path(run_dir) / "eval-runs" / plan_id
    claim = d / "claims" / f"{unit_key}.lock"
    if not claim.exists():
        raise ReleaseRefused(f"{unit_key}: no claim")
    owner = claim.read_text(encoding="utf-8").strip()
    ip = worker_identity_path(run_dir, plan_id, owner)
    ident = json.loads(ip.read_bytes()) if ip.exists() else {"host": None, "pid": None, "start": None}
    check_release_evidence({**ident, "worker": owner}, evidence, probe)
    n = len(list((d / "claims").glob(f"{unit_key}.lock.released-*"))) + 1
    _excl_write(d / "claims" / f"{unit_key}.lock.released-{n}", {"owner": owner, "identity": ident, "evidence": evidence,
                                                                 "by": by})
    claim.unlink()
    log = AttemptLog(d, plan_id)
    closed = []
    for aid in log.unfinished():
        key, k = aid.split(":")[-2], aid.split(":a")[-1]
        if key != unit_key:
            continue
        sp = d / "attempts" / f"{key}.a{k}.started.json"
        if json.loads(sp.read_bytes()).get("worker") == owner:
            log.finish(aid, "aborted", {"reason": "worker gone; claim released with evidence", "evidence": evidence, "by": by})
            closed.append(aid)
    return {"owner": owner, "closed_attempts": closed}
