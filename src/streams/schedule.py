"""RQ2 M7B workload scheduling (pure; no Hermes). SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE.

A stream configuration (schema rq2-stream-config-v1) fixes the virtual epoch, horizon, Poisson arrival rate, family
mix, curator-pass interval, replicates, base seed, task pool and episode policy. Every value is PROPOSED until
approved; the experimental designation is refused unless status is APPROVED with recorded approval ids.

make_schedule() turns (config, replicate, pool) into a deterministic event list:
  * arrivals: for each virtual day d, n ~ Poisson(lambda) (Knuth, seeded); each arrival gets a uniform second-of-day,
    a family drawn from the normalised weights, and the next task of that family from a seeded per-family shuffle
    (without replacement within a stream);
  * curator passes at k * interval days (k >= 1, <= horizon);
  * order: by (virtual seconds, kind) with tasks BEFORE a pass at the same instant, then by draw sequence;
  * event ids e00001.. are assigned after sorting; the schedule hash covers the config hash, replicate and events.
stream_id = "st-" + 12 hex of sha256(config hash | replicate) + "-r<replicate>" (globally unique per config+replicate).
"""
from __future__ import annotations

import hashlib, json, math, random, re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from corpus.state_manifest import FAMILIES, canonical_bytes, sha256_bytes

TASK_TYPE_FAMILY = {"pick_and_place_simple": "pick_and_place", "pick_two_obj_and_place": "pick_two_and_place",
                    "look_at_obj_in_light": "look_at_object", "pick_clean_then_place_in_recep": "clean_and_place",
                    "pick_heat_then_place_in_recep": "heat_and_place", "pick_cool_then_place_in_recep": "cool_and_place"}
SYNTH_RE = re.compile(r"^synthetic-s:(?P<family>[a-z_]+)/t(?P<n>\d{4})$")
REAL_RE = re.compile(r"^train:(?P<type>[a-z_]+)-[^/]+/trial_[^/]+$")
EPISODE_MODES = ("native-tools", "agent-scripted")
POLICIES = ("family-oracle-first-n", "family-oracle-all", "none")
DESIGNATION_BANNER = "SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE"


class ScheduleError(ValueError):
    pass


def _sha(obj) -> str:
    return sha256_bytes(canonical_bytes(obj))


class StreamConfig:
    KEYS = {"schema", "status", "designation", "epoch", "horizon_days", "arrival_rate_per_day", "family_weights",
            "curator_pass_interval_days", "replicates", "base_seed", "task_pool", "episode", "approvals", "_notes"}

    def __init__(self, d: dict):
        if not isinstance(d, dict) or d.get("schema") != "rq2-stream-config-v1":
            raise ScheduleError("stream configuration schema must be rq2-stream-config-v1")
        unknown = sorted(set(d) - self.KEYS)
        if unknown:
            raise ScheduleError(f"unknown stream configuration keys: {unknown}")
        self.status, self.designation = d.get("status"), d.get("designation")
        if self.status not in ("PROPOSED", "APPROVED"):
            raise ScheduleError(f"status {self.status!r} must be PROPOSED or APPROVED")
        if self.designation not in ("synthetic-validation", "engineering", "experimental"):
            raise ScheduleError(f"unknown designation {self.designation!r}")
        if self.designation == "experimental" and (self.status != "APPROVED" or not d.get("approvals")):
            raise ScheduleError("experimental streams require status APPROVED and recorded approval ids")
        try:
            self.epoch = datetime.fromisoformat(d["epoch"])
        except (KeyError, TypeError, ValueError) as e:
            raise ScheduleError(f"epoch must be an ISO-8601 timestamp: {e}") from e
        if self.epoch.tzinfo is None or self.epoch.utcoffset() != timedelta(0):
            raise ScheduleError("epoch must be timezone-aware UTC")
        self.horizon_days = d.get("horizon_days")
        self.rate = d.get("arrival_rate_per_day")
        self.interval = d.get("curator_pass_interval_days")
        self.replicates = d.get("replicates")
        self.base_seed = d.get("base_seed")
        for name, v, lo in (("horizon_days", self.horizon_days, 1), ("curator_pass_interval_days", self.interval, 1),
                            ("replicates", self.replicates, 1), ("base_seed", self.base_seed, 0)):
            if not isinstance(v, int) or isinstance(v, bool) or v < lo:
                raise ScheduleError(f"{name} must be an integer >= {lo}")
        if not isinstance(self.rate, (int, float)) or isinstance(self.rate, bool) or not (0 < self.rate <= 50):
            raise ScheduleError("arrival_rate_per_day must be a number in (0, 50]")
        w = d.get("family_weights")
        if not isinstance(w, dict) or set(w) != set(FAMILIES) or any(not isinstance(x, (int, float)) or x < 0 for x in w.values()) \
                or sum(w.values()) <= 0:
            raise ScheduleError(f"family_weights must give a non-negative weight for each of {FAMILIES}")
        tot = float(sum(w.values()))
        self.weights = {f: w[f] / tot for f in FAMILIES}
        tp = d.get("task_pool")
        if not isinstance(tp, dict) or tp.get("kind") not in ("synthetic", "file"):
            raise ScheduleError("task_pool.kind must be synthetic or file")
        if tp["kind"] == "synthetic" and (not isinstance(tp.get("per_family"), int) or tp["per_family"] < 1):
            raise ScheduleError("synthetic task_pool needs per_family >= 1")
        if tp["kind"] == "file" and self.designation == "synthetic-validation":
            raise ScheduleError("a real task-pool file may not be used under the synthetic-validation designation")
        if tp["kind"] == "synthetic" and self.designation == "experimental":
            raise ScheduleError("a synthetic task pool can never be used for an experimental stream")
        self.pool = tp
        ep = d.get("episode")
        if not isinstance(ep, dict) or ep.get("mode") not in EPISODE_MODES or ep.get("selection_policy") not in POLICIES:
            raise ScheduleError(f"episode.mode must be one of {EPISODE_MODES} and selection_policy one of {POLICIES}")
        if ep["selection_policy"] == "family-oracle-first-n" and (not isinstance(ep.get("n"), int) or ep["n"] < 1):
            raise ScheduleError("family-oracle-first-n needs n >= 1")
        if ep["selection_policy"].startswith("family-oracle") and self.designation == "experimental":
            raise ScheduleError("family-oracle selection is a synthetic stand-in for a model and is refused for experiments")
        self.episode = ep
        self.approvals = tuple(d.get("approvals") or ())
        self.raw = d
        self.config_sha256 = _sha({k: v for k, v in d.items() if k != "_notes"})

    def replicate_seed(self, r: int) -> int:
        if not isinstance(r, int) or not 0 <= r < self.replicates:
            raise ScheduleError(f"replicate {r!r} outside 0..{self.replicates - 1}")
        return int(hashlib.sha256(f"rq2-stream|{self.base_seed}|{self.config_sha256}|{r}".encode()).hexdigest()[:16], 16)

    def stream_id(self, r: int) -> str:
        self.replicate_seed(r)
        return f"st-{hashlib.sha256(f'{self.config_sha256}|{r}'.encode()).hexdigest()[:12]}-r{r}"

    def rarity(self) -> dict:
        """Expected inter-arrival days per family (1/(lambda*p_f)); 'rare' if above 30 days (D8b; descriptive)."""
        out = {}
        for f, p in self.weights.items():
            ia = math.inf if p == 0 else 1.0 / (self.rate * p)
            out[f] = {"share": round(p, 6), "expected_interarrival_days": None if ia == math.inf else round(ia, 3),
                      "rare_by_family_rule": ia > 30}
        return out


# ------------------------------------------------------------------ task pools and disjointness
def _forbidden_ids(ws: Path) -> set:
    d = json.loads((ws / "results/m5a/task-pool-analysis.json").read_text(encoding="utf-8"))
    out = set()
    for k in ("pilot_engineering", "skill_value", "held_out"):
        out |= set(d["pools"][k]["task_ids"])
    out |= set(d["excluded_rq1_valid_unseen"])
    for rel in ("inputs/rq1-complete-experiment-final/repo/artifacts/task_manifests/frozen/acquisition-b64c383e0f335b90.json",
                "inputs/rq1-complete-experiment-final/repo/artifacts/task_manifests/frozen_extension/acquisition-extension-4b9e3c8cda4dd809.json"):
        m = json.loads((ws / rel).read_text(encoding="utf-8"))
        out |= {f"{t['split']}:{t['source_identifier']}" for t in m["tasks"]}
    return out


def build_task_pool(cfg: StreamConfig, ws: Path) -> dict:
    """family -> sorted task ids; checked disjoint from P, V, H, RQ1's evaluation and RQ1's acquisition tasks."""
    ws = Path(ws)
    if cfg.pool["kind"] == "synthetic":
        n = cfg.pool["per_family"]
        pool = {f: [f"synthetic-s:{f}/t{i:04d}" for i in range(n)] for f in FAMILIES}
        kind = "synthetic"
    else:
        p = (ws / cfg.pool["path"]).resolve()
        p.relative_to(ws.resolve())
        doc = json.loads(p.read_text(encoding="utf-8"))
        ids = doc.get("task_ids") if isinstance(doc, dict) else None
        if not isinstance(ids, list) or len(ids) != len(set(ids)):
            raise ScheduleError("task pool file must contain a list of distinct task_ids")
        rec = json.loads((ws / "results/m5a/task-pool-analysis.json").read_text(encoding="utf-8"))["pools"]["activity_stream"]["task_ids_sha256"]
        if hashlib.sha256("\n".join(ids).encode()).hexdigest() != rec:
            raise ScheduleError("task pool file does not reproduce the recorded activity-stream (S) id-list hash")
        pool = {f: [] for f in FAMILIES}
        for t in ids:
            m = REAL_RE.match(t)
            fam = TASK_TYPE_FAMILY.get(m.group("type")) if m else None
            if fam is None:
                raise ScheduleError(f"unparsable train task id {t[:80]!r}")
            pool[fam].append(t)
        pool = {f: sorted(v) for f, v in pool.items()}
        kind = "file"
    allids = [t for v in pool.values() for t in v]
    clash = sorted(set(allids) & _forbidden_ids(ws))
    if clash:
        raise ScheduleError(f"task pool overlaps P/V/H or RQ1-consumed tasks: {clash[:3]}")
    for f, v in pool.items():
        for t in v:
            m = SYNTH_RE.match(t) if kind == "synthetic" else None
            if kind == "synthetic" and (not m or m.group("family") != f):
                raise ScheduleError(f"synthetic id {t!r} does not encode family {f}")
    return {"kind": kind, "families": pool, "pool_sha256": _sha(pool),
            "disjointness": "checked against P, V, H, RQ1 valid_unseen evaluation/replacements and RQ1 acquisition (240)"}


# ------------------------------------------------------------------ schedule
def _poisson(rng: random.Random, lam: float) -> int:
    L, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= L:
            return k
        k += 1


def make_schedule(cfg: StreamConfig, replicate: int, pool: dict) -> dict:
    seed = cfg.replicate_seed(replicate)
    rng = random.Random(seed)
    fam = pool["families"]
    queues = {f: list(fam[f]) for f in FAMILIES}
    for f in FAMILIES:
        random.Random(f"{seed}|{f}").shuffle(queues[f])
    cum, acc = [], 0.0
    for f in FAMILIES:
        acc += cfg.weights[f]
        cum.append((acc, f))
    raw, seq = [], 0
    for day in range(cfg.horizon_days):
        for _ in range(_poisson(rng, cfg.rate)):
            sec = day * 86400 + rng.randrange(86400)
            u = rng.random() * acc
            f = next(ff for c, ff in cum if u < c)
            if not queues[f]:
                raise ScheduleError(f"task pool exhausted for family {f} (increase the pool or lower the rate)")
            raw.append((sec, 0, seq, {"kind": "task", "family": f, "task_id": queues[f].pop(0)}))
            seq += 1
    k = 1
    while k * cfg.interval <= cfg.horizon_days:
        raw.append((k * cfg.interval * 86400, 1, seq, {"kind": "pass", "pass_index": k}))
        seq += 1
        k += 1
    raw.sort(key=lambda x: (x[0], x[1], x[2]))
    events = []
    for i, (sec, _, _, body) in enumerate(raw, 1):
        t = cfg.epoch + timedelta(seconds=sec)
        events.append({"event_id": f"e{i:05d}", "virtual_seconds": sec, "virtual_time": t.isoformat(), **body})
    sid = cfg.stream_id(replicate)
    sched = {"schema": "rq2-stream-schedule-v1", "stream_id": sid, "replicate": replicate, "replicate_seed": seed,
             "config_sha256": cfg.config_sha256, "pool_sha256": pool["pool_sha256"], "pool_kind": pool["kind"],
             "epoch": cfg.epoch.isoformat(), "horizon_days": cfg.horizon_days,
             "terminal_virtual_time": (cfg.epoch + timedelta(days=cfg.horizon_days)).isoformat(),
             "events": events, "designation": cfg.designation, "banner": DESIGNATION_BANNER if cfg.designation != "experimental" else None}
    sched["schedule_sha256"] = _sha({k: v for k, v in sched.items()})
    return sched


def schedule_summary(s: dict) -> dict:
    tasks = [e for e in s["events"] if e["kind"] == "task"]
    by = {}
    for e in tasks:
        by[e["family"]] = by.get(e["family"], 0) + 1
    return {"stream_id": s["stream_id"], "events": len(s["events"]), "tasks": len(tasks),
            "passes": sum(e["kind"] == "pass" for e in s["events"]), "tasks_by_family": by,
            "schedule_sha256": s["schedule_sha256"]}
