"""RQ2 M7D performance analysis over M7C evaluation rows (rq2-eval-row-v1). PROPOSED methodology, NOT FROZEN.

Builds on the M5S reference estimators (analysis.rq2_stats, unchanged) and adds what the SAP needs on real row sets:
  * task-level aggregation: seeds are repeated measures (averaged); RANDOM draws are averaged WITHIN their NATIVE
    replicate; replicates are averaged per task (final-state estimand) - nothing repeated is treated as an independent
    task observation;
  * paired contrasts with pairwise completeness (FULL-EMPTY, FULL-BLANKED, FULL-FAMILY_REMOVED(own family),
    BLANKED-EMPTY, FAMILY_REMOVED-EMPTY, NATIVE-FULL, NATIVE-RANDOM_K, RANDOM_K-FULL);
  * explicit, configurable weighting (task-weighted = the pool's own mix, or equal-family) and estimators:
      primary  CR1 over templates, t(G-1)                         (SAP §1; residuals about the overall estimate)
      sens.    floorplan-stratified CR1, t(G-H)                   (floorplans as FIXED strata; flags 1-template strata)
      sens.    CR2 (Bell-McCaffrey leverage adjustment, intercept model), t(G-1)
      sens.    unstratified template bootstrap (percentile)
  * policy-level (between-stream) summary kept SEPARATE from the final-state estimate;
  * missingness: outcome classes per condition, planned-but-not-committed units, Clopper-Pearson infrastructure rates,
    differential-missingness flag, worst/best bounds (bounds fill uncommitted units too);
  * studentised template sign-flip test with its assumptions checked (order randomisation, order effect, attainable p);
  * the proposed hypothesis hierarchy (Option A / B) with Holm, marked PROPOSED unless its approval is recorded;
  * equivalence / noninferiority: refused unless enabled by a recorded approval with a justified margin.
Nothing here generalises to unseen floorplans; results are conditional on the floorplans in the pool.
"""
from __future__ import annotations

import hashlib, json, math
from collections import defaultdict

from analysis import rq2_stats as RS

BANNER = "SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE"
PICK_TWO = "pick_two_and_place"
CONTRASTS = {                     # name -> (pool kind, A, B)
    "FULL-EMPTY:V": ("valuation", "FULL", "EMPTY"), "FULL-BLANKED:V": ("valuation", "FULL", "BLANKED"),
    "BLANKED-EMPTY:V": ("valuation", "BLANKED", "EMPTY"), "FULL-FAMILY_REMOVED:V": ("valuation", "FULL", "FAMILY_REMOVED"),
    "FAMILY_REMOVED-EMPTY:V": ("valuation", "FAMILY_REMOVED", "EMPTY"),
    "FULL-EMPTY:H": ("heldout", "FULL", "EMPTY"), "NATIVE-FULL:H": ("heldout", "NATIVE", "FULL"),
    "NATIVE-RANDOM_K:H": ("heldout", "NATIVE", "RANDOM_K"), "RANDOM_K-FULL:H": ("heldout", "RANDOM_K", "FULL"),
    "FULL-BLANKED:H": ("heldout", "FULL", "BLANKED"),
}
ROLES = {"G-H": "FULL-EMPTY:H", "G-C": "FULL-BLANKED:H", "Q2a": "NATIVE-FULL:H", "Q2b": "NATIVE-RANDOM_K:H"}


class AnalysisError(ValueError):
    pass


def _sha(o) -> str:
    return hashlib.sha256(json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


# ------------------------------------------------------------------ configuration
class AnalysisConfig:
    KEYS = {"schema", "status", "designation", "alpha", "weighting", "replicate_completeness", "hierarchy", "sign_flip",
            "bootstrap", "missing", "sensitivities", "equivalence", "approvals", "_notes"}

    def __init__(self, d: dict, register: dict | None = None):
        if d.get("schema") != "rq2-analysis-config-v1":
            raise AnalysisError("analysis configuration schema must be rq2-analysis-config-v1")
        bad = sorted(set(d) - self.KEYS)
        if bad:
            raise AnalysisError(f"unknown analysis configuration keys: {bad}")
        self.raw = d
        self.sha256 = _sha({k: v for k, v in d.items() if k != "_notes"})
        self.status, self.designation = d.get("status"), d.get("designation")
        if self.status not in ("PROPOSED", "APPROVED") or self.designation not in ("synthetic-validation", "experimental"):
            raise AnalysisError("status PROPOSED|APPROVED and designation synthetic-validation|experimental required")
        self.alpha = d.get("alpha", 0.05)
        self.weighting = d.get("weighting", "task")
        if self.weighting not in ("task", "equal-family"):
            raise AnalysisError("weighting must be task or equal-family")
        self.rep_complete = d.get("replicate_completeness", "all")
        if self.rep_complete not in ("all", "available"):
            raise AnalysisError("replicate_completeness must be all or available")
        self.hierarchy = d.get("hierarchy") or {"option": "A"}
        if self.hierarchy.get("option") not in ("A", "B"):
            raise AnalysisError("hierarchy.option must be A or B")
        self.sign_flip = {"n_mc": 20000, "seed": 20261215, "exact_max_clusters": 16, **(d.get("sign_flip") or {})}
        self.bootstrap = {"B": 2000, "seed": 20261215, **(d.get("bootstrap") or {})}
        self.missing = {"differential_threshold": 0.02, **(d.get("missing") or {})}
        self.sens = {"exclude_families": [PICK_TWO], "equal_family_exclude": [PICK_TWO], "exclude_floorplans": [],
                     **(d.get("sensitivities") or {})}
        reg = register or {"approvals": []}
        anchored = _anchored(reg, "analysis-config", self.sha256)
        self.approved = self.status == "APPROVED" and anchored
        if self.designation == "experimental" and not self.approved:
            raise AnalysisError("experimental analysis requires status APPROVED and a recorded approval naming this "
                                "configuration hash (area analysis-config)")
        eq = d.get("equivalence") or {}
        self.equivalence = None
        if eq.get("enabled"):
            m, just = eq.get("margin"), str(eq.get("justification") or "").strip()
            if not (isinstance(m, (int, float)) and 0 < m < 1 and len(just) >= 40):
                raise AnalysisError("equivalence needs a numeric margin in (0,1) and a written justification")
            if not _anchored(reg, "equivalence-margin", f"{self.sha256}"):
                raise AnalysisError("equivalence/noninferiority is disabled: no recorded approval of the margin "
                                    "(area equivalence-margin) naming this configuration hash")
            self.equivalence = {"margin": float(m), "justification": just}
        self.hierarchy_approved = self.approved and _anchored(reg, "hypothesis-hierarchy", self.sha256)


def _anchored(register, area, sha):
    return any(isinstance(a, dict) and a.get("area") == area and sha and sha in str(a.get("decision") or "")
               and all(str(a.get(k) or "").strip() and "<" not in str(a.get(k)) for k in ("approver", "date"))
               for a in (register or {}).get("approvals", []))


# ------------------------------------------------------------------ row validation
def load_committed(run_dir, plan) -> list:
    """Committed results of one plan, verified against their commit markers (no Hermes needed)."""
    from pathlib import Path
    d = Path(run_dir) / "eval-runs" / plan["plan_id"]
    out, seen = [], set()
    for c in sorted((d / "commits").glob("*.json")):
        meta = json.loads(c.read_bytes())
        res = d / "units" / f"{c.stem}.json"
        if not res.exists() or hashlib.sha256(res.read_bytes()).hexdigest() != meta.get("result_sha256"):
            raise AnalysisError(f"committed result {c.stem} is missing or corrupted")
        rec = json.loads(res.read_bytes())
        if rec["unit_key"] != c.stem or rec["unit_id"] in seen:
            raise AnalysisError(f"duplicate or misfiled committed unit {c.stem}")
        seen.add(rec["unit_id"])
        out.append(rec)
    return out


def validate(rows: list, plans: list, cfg: AnalysisConfig, *, register=None, lineage_errors=None) -> dict:
    """Fail-closed checks before any number is computed. lineage_errors: callable(plan) -> [errors] (mandatory in
    experimental mode: M7C provenance.require_experimental_lineage bound to the store and stream records)."""
    errs, warn = [], []
    by_plan = {p["plan_id"]: p for p in plans}
    units = {u["unit_id"]: (p, u) for p in plans for u in p["units"]}
    seen = set()
    ident = defaultdict(set)
    for r in rows:
        if r.get("schema") != "rq2-eval-row-v1":
            errs.append(f"row schema {r.get('schema')!r}")
            continue
        if r["unit_id"] in seen:
            errs.append(f"duplicate committed unit {r['unit_id']}")
        seen.add(r["unit_id"])
        if r["unit_id"] not in units:
            errs.append(f"row {r['unit_id']} is not a unit of any supplied plan")
            continue
        p, u = units[r["unit_id"]]
        for k in ("pair_id", "task_id", "condition_label", "state_id", "seed", "family", "template", "floorplan"):
            if r.get(k) != u.get(k):
                errs.append(f"{r['unit_id']}: {k} disagrees with the plan")
        pv = r["provenance"]
        if pv["plan_sha256"] != p["plan_sha256"] or pv["config_sha256"] != p["config_sha256"]:
            errs.append(f"{r['unit_id']}: plan/config hash disagrees with the plan")
        if pv["model_identity_sha256"] != p["model_identity_sha256"]:
            errs.append(f"{r['unit_id']}: model identity disagrees with the plan")
        if r.get("state_hash") != p["catalog"][r["condition_label"]]["state_hash"]:
            errs.append(f"{r['unit_id']}: state hash disagrees with the plan catalog")
        for k in ("engine_identity_sha256", "pilot_identity_sha256", "model_identity_sha256"):
            ident[k].add(pv[k])
        if (r["y"] is None) != bool(r["missing"]) or (r["y"] is not None and r["y"] not in (0, 1)):
            errs.append(f"{r['unit_id']}: y/missing inconsistent")
        oc = r["outcome_class"]
        if (oc == "success") != (r["y"] == 1) or (oc == "scientific_failure") != (r["y"] == 0):
            errs.append(f"{r['unit_id']}: outcome class {oc} inconsistent with y={r['y']}")
        synth = (r.get("designation") != "experimental" or r.get("banner") or pv.get("state_designation") != "experimental")
        if cfg.designation == "experimental" and synth:
            errs.append(f"{r['unit_id']}: synthetic provenance refused in scientific analysis")
    for k, v in ident.items():
        if len(v) > 1:
            errs.append(f"incompatible experiment identities: {len(v)} distinct {k}")
    models = {_sha(p["model"]) for p in plans}
    budgets = {_sha(p["budgets"]) for p in plans}
    if len(models) > 1 or len(budgets) > 1:
        errs.append("inconsistent model configuration or budgets across plans")
    if cfg.designation == "experimental":
        reg = register or {"approvals": []}
        for p in plans:
            if p.get("designation") != "experimental":
                errs.append(f"plan {p['plan_id']} is not experimental")
            if not _anchored(reg, "evaluation-config", p["config_sha256"]):
                errs.append(f"plan {p['plan_id']}: evaluation configuration hash not named in a recorded approval")
            if lineage_errors is None:
                errs.append("experimental analysis requires the ancestry check (lineage_errors)")
            else:
                errs += [f"plan {p['plan_id']}: {e}" for e in lineage_errors(p)]
    planned = [u for p in plans for u in p["units"]]
    not_committed = sorted(u["unit_id"] for u in planned if u["unit_id"] not in seen)
    if not_committed:
        warn.append(f"{len(not_committed)} planned units were never committed (counted as missing, never omitted)")
    return {"errors": errs, "warnings": warn, "not_committed": not_committed, "plans": sorted(by_plan),
            "rows": len(rows), "planned_units": len(planned)}


def with_uncommitted(rows: list, plans: list) -> list:
    """Rows plus one missing pseudo-row per planned-but-uncommitted unit (outcome_class 'not_committed')."""
    have = {r["unit_id"] for r in rows}
    extra = []
    for p in plans:
        for u in p["units"]:
            if u["unit_id"] not in have:
                c = p["catalog"][u["condition_label"]]
                extra.append({**{k: u[k] for k in ("unit_id", "pair_id", "task_id", "family", "template", "floorplan", "seed",
                                                   "condition_label", "order_in_pair")},
                              "plan_kind": p["kind"], "condition": c["condition"], "replicate": c["replicate"],
                              "draw": c["draw"], "y": None, "missing": True, "missing_reason": "not_committed",
                              "outcome_class": "not_committed"})
    return list(rows) + extra


# ------------------------------------------------------------------ task-level aggregation
def _label_parts(label):
    p = label.split(":")
    return p[0], (int(p[1][1:]) if len(p) > 1 and p[0] in ("NATIVE", "RANDOM") else None), \
        (int(p[2][1:]) if len(p) > 2 and p[0] == "RANDOM" else None)


class Table:
    """Per task: meta + per-label mean over non-missing seeds."""

    def __init__(self, rows, kind):
        self.meta, acc = {}, defaultdict(list)
        self.order = defaultdict(dict)                      # pair_id -> label -> order_in_pair
        for r in rows:
            if r.get("plan_kind", kind) != kind:
                continue
            self.meta[r["task_id"]] = {"template": r["template"], "floorplan": r["floorplan"], "family": r["family"]}
            self.order[r["pair_id"]][r["condition_label"]] = r.get("order_in_pair")
            if r["y"] is not None:
                acc[(r["task_id"], r["condition_label"])].append(r["y"])
        self.m = {k: sum(v) / len(v) for k, v in acc.items()}
        labels = {lab for (_, lab) in acc} | {r["condition_label"] for r in rows if r.get("plan_kind", kind) == kind}
        self.replicates = sorted({_label_parts(l)[1] for l in labels if l.startswith("NATIVE:")})
        self.draws = defaultdict(list)
        for l in labels:
            c, r, d = _label_parts(l)
            if c == "RANDOM":
                self.draws[r].append(d)
        for r in self.draws:
            self.draws[r] = sorted(set(self.draws[r]))

    def get(self, t, label):
        return self.m.get((t, label))

    def arm(self, t, cond, r=None):
        """Task mean of one arm. NATIVE/RANDOM_K need a replicate; RANDOM_K averages its draws (needs >= 1 observed)."""
        if cond == "FAMILY_REMOVED":
            return self.get(t, f"FAMILY_REMOVED:{self.meta[t]['family']}")
        if cond == "NATIVE":
            return self.get(t, f"NATIVE:r{r}")
        if cond == "RANDOM_K":
            v = [self.get(t, f"RANDOM:r{r}:d{d}") for d in self.draws.get(r, [])]
            v = [x for x in v if x is not None]
            return sum(v) / len(v) if v else None
        return self.get(t, cond)


def _replicated(cond):
    return cond in ("NATIVE", "RANDOM_K")


def task_diffs(tab: Table, a: str, b: str, *, replicates=None, completeness="all") -> tuple:
    """[(task, template, floorplan, family, d)] with pairwise completeness, plus drop counts. Arms that vary by replicate
    are differenced within replicate first, then averaged over replicates (draws already averaged within replicate)."""
    reps = replicates if replicates is not None else tab.replicates
    out, dropped = [], 0
    for t in sorted(tab.meta):
        if _replicated(a) or _replicated(b):
            ds = []
            for r in reps:
                x, y = tab.arm(t, a, r), tab.arm(t, b, r)
                ds.append(None if x is None or y is None else x - y)
            ok = [d for d in ds if d is not None]
            if not ok or (completeness == "all" and len(ok) != len(reps)):
                dropped += 1
                continue
            d = sum(ok) / len(ok)
        else:
            x, y = tab.arm(t, a), tab.arm(t, b)
            if x is None or y is None:
                dropped += 1
                continue
            d = x - y
        m = tab.meta[t]
        out.append((t, m["template"], m["floorplan"], m["family"], d))
    return out, dropped


# ------------------------------------------------------------------ estimators
def weights(diffs, scheme="task", exclude_families=()):
    keep = [x for x in diffs if x[3] not in set(exclude_families)]
    if not keep:
        return [], []
    if scheme == "task":
        return keep, [1 / len(keep)] * len(keep)
    fam = defaultdict(int)
    for x in keep:
        fam[x[3]] += 1
    return keep, [1 / (len(fam) * fam[x[3]]) for x in keep]


def cr(diffs, w, *, alpha=0.05, strata=None, kind="CR1"):
    """Weighted linear estimator sum(w*d) with cluster(=template)-robust variance.
    kind CR1: G/(G-1)*sum_c S_c^2, S_c = sum_{j in c} w_j (d_j - mu); reference t(G-1).
    strata (index into the diff tuple, e.g. 2 = floorplan): residuals about stratum means, variance
      sum_h G_h/(G_h-1) sum_{c in h} S_c^2, reference t(G-H); strata with one cluster contribute no variance (flagged).
    kind CR2 (task weights only): S_c^2 / (1 - n_c/n) without the G/(G-1) factor (Bell-McCaffrey, intercept model)."""
    if not diffs:
        return {"estimate": None, "ci": None, "note": "no complete tasks"}
    est = sum(wi * x[4] for wi, x in zip(w, diffs))
    G_tpl = defaultdict(list)
    for wi, x in zip(w, diffs):
        G_tpl[x[1]].append((wi, x))
    G = len(G_tpl)
    if G < 2:
        return {"estimate": est, "ci": None, "clusters": G, "note": "fewer than 2 clusters: no interval"}
    mu = {None: est}
    if strata is not None:
        acc = defaultdict(lambda: [0.0, 0.0])
        for wi, x in zip(w, diffs):
            acc[x[strata]][0] += wi * x[4]
            acc[x[strata]][1] += wi
        mu = {h: s / ws for h, (s, ws) in acc.items()}
    S = {}
    for c, members in G_tpl.items():
        S[c] = sum(wi * (x[4] - mu[x[strata] if strata is not None else None]) for wi, x in members)
    flags = []
    if strata is None:
        if kind == "CR2":
            if len(set(w)) != 1:
                raise AnalysisError("CR2 implemented for task weights only")
            n = len(diffs)
            var = sum(S[c] ** 2 / (1 - len(G_tpl[c]) / n) for c in S)
        else:
            var = G / (G - 1) * sum(v * v for v in S.values())
        df = G - 1
    else:
        by_h = defaultdict(list)
        for c, members in G_tpl.items():
            hs = {x[strata] for _, x in members}
            if len(hs) != 1:
                raise AnalysisError(f"template {c} spans several strata: clusters must nest in strata")
            by_h[hs.pop()].append(c)
        var = 0.0
        for h, cs in by_h.items():
            if len(cs) < 2:
                flags.append(f"stratum {h} has {len(cs)} cluster: its within-stratum variance is not estimable (0 used)")
                continue
            var += len(cs) / (len(cs) - 1) * sum(S[c] ** 2 for c in cs)
            if len(cs) < 3:
                flags.append(f"stratum {h} has only {len(cs)} clusters (1 df)")
        df = G - len(by_h)
    se = math.sqrt(var)
    if df < 1:
        return {"estimate": est, "ci": None, "se": se, "df": df, "clusters": G, "flags": flags, "note": "no degrees of freedom"}
    q = RS.t_ppf(1 - alpha / 2, df)
    n = len(diffs)
    naive = (sum((x[4] - est) ** 2 for x in diffs) / (n - 1) / n) if (n > 1 and len(set(w)) == 1) else None
    return {"estimate": est, "se": se, "df": df, "ci": [est - q * se, est + q * se], "half_width": q * se, "clusters": G,
            "tasks": n, "estimator": kind + ("-stratified" if strata is not None else ""), "flags": flags,
            "design_effect": (var / naive) if naive else None,
            "effective_tasks": (n * naive / var) if naive and var > 0 else None}


def classify(res):
    """superior / inferior / inconclusive at the achieved precision (never 'equivalent')."""
    if not res or res.get("ci") is None:
        return "not estimable"
    lo, hi = res["ci"]
    return "superior" if lo > 0 else "inferior" if hi < 0 else f"inconclusive at achieved precision (half-width {res['half_width']:.3f})"


def sign_flip(diffs, w, *, n_mc, seed, exact_max_clusters):
    """Studentised sign-flip over template sums of the weighted differences (the M5S test, applied to sum_c w*d)."""
    n = len(diffs)
    scaled = [(x[0], x[1], x[2], x[4] * wi * n) for wi, x in zip(w, diffs)]
    return RS.sign_flip_test(scaled, n_mc=n_mc, seed=seed, exact_max_clusters=exact_max_clusters)


def sign_flip_assumptions(tab: Table, a: str, b: str, diffs, alpha, test) -> dict:
    """Checks the sign-flip test's design assumptions: condition order randomised within pairs (exchangeability), no
    detectable order effect (descriptive), and that p <= alpha is attainable with the non-zero clusters available."""
    first_a, first_b = 0, 0
    d_by_order = {"a_first": [], "b_first": []}
    dmap = {x[0]: x[4] for x in diffs}
    for pid, orders in tab.order.items():
        la = [o for l, o in orders.items() if _arm_of(l) == a and o is not None]
        lb = [o for l, o in orders.items() if _arm_of(l) == b and o is not None]
        if not la or not lb:
            continue
        task = pid.rsplit(":", 1)[0]
        if min(la) < min(lb):
            first_a += 1
            if task in dmap:
                d_by_order["a_first"].append(dmap[task])
        else:
            first_b += 1
            if task in dmap:
                d_by_order["b_first"].append(dmap[task])
    m = first_a + first_b
    nz = test.get("nonzero_clusters", 0)
    min_p = 2 / 2 ** nz if nz else 1.0
    mean = lambda v: sum(v) / len(v) if v else None    # noqa: E731
    flags = []
    if m and (first_a == 0 or first_b == 0):
        flags.append("condition order never varies between the two arms: exchangeability is not supported by design")
    if min_p > alpha:
        flags.append(f"with {nz} non-zero clusters the smallest attainable two-sided p is {min_p:.4f} > alpha")
    return {"pairs_with_order": m, "a_first": first_a, "b_first": first_b,
            "mean_diff_a_first": mean(d_by_order["a_first"]), "mean_diff_b_first": mean(d_by_order["b_first"]),
            "min_attainable_p": min_p, "null": "sharp/symmetric null exact; weak (mean-zero) null only asymptotically",
            "flags": flags, "assumptions_supported": not flags}


def _arm_of(label):
    c = label.split(":")[0]
    return {"RANDOM": "RANDOM_K"}.get(c, c)


def holm(pvals: dict, alpha: float) -> dict:
    items = sorted(((p, k) for k, p in pvals.items() if p is not None), key=lambda x: x[0])
    m, out, stop = len(items), {}, False
    for i, (p, k) in enumerate(items):
        thr = alpha / (m - i)
        rej = (not stop) and p <= thr
        stop = stop or not rej
        out[k] = {"p": p, "threshold": thr, "reject": rej, "adjusted_p": min(1.0, max(min(1.0, (m - j) * items[j][0]) for j in range(i + 1)))}
    for k, p in pvals.items():
        if p is None:
            out[k] = {"p": None, "reject": False, "note": "not available"}
    return out


def hierarchy(cfg: AnalysisConfig, p: dict) -> dict:
    """Option A: gate G-H, then Holm over {Q2a, Q2b, Q1}. Option B: G-H, then G-C, then Holm. Descriptive until approved."""
    a = cfg.alpha
    steps, ok = [], True
    gates = ["G-H"] + (["G-C"] if cfg.hierarchy["option"] == "B" else [])
    for g in gates:
        rej = ok and p.get(g) is not None and p[g] <= a
        steps.append({"test": g, "p": p.get(g), "alpha": a, "reject": rej, "tested": ok})
        ok = rej
    fam = {k: p.get(k) for k in ("Q2a", "Q2b", "Q1")}
    h = holm(fam, a) if ok else {k: {"p": v, "reject": False, "tested": False} for k, v in fam.items()}
    return {"option": cfg.hierarchy["option"], "gates": steps, "holm": h, "family_tested": ok,
            "status": "APPROVED" if cfg.hierarchy_approved else
            "PROPOSED — NOT APPROVED: decisions below are descriptive, not confirmatory",
            "note": "failure to reject is never equivalence"}


def tost(res, margin):
    """Equivalence by TOST = the (1-2alpha) CI inside (-margin, margin). Caller must pass a (1-2alpha) interval."""
    if res.get("ci") is None:
        return {"equivalent": False, "note": "not estimable"}
    lo, hi = res["ci"]
    return {"equivalent": -margin < lo and hi < margin, "ci": res["ci"], "margin": margin}


# ------------------------------------------------------------------ missingness
def clopper_pearson(x, n, alpha=0.05):
    if n == 0:
        return [0.0, 1.0]

    def inv(target, a, b):
        lo, hi = 0.0, 1.0
        for _ in range(100):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if RS._betainc(a, b, mid) < target else (lo, mid)
        return (lo + hi) / 2
    lo = 0.0 if x == 0 else inv(alpha / 2, x, n - x + 1)
    hi = 1.0 if x == n else inv(1 - alpha / 2, x + 1, n - x)
    return [lo, hi]


def missingness(rows_all, kind, cfg) -> dict:
    per = defaultdict(lambda: defaultdict(int))
    for r in rows_all:
        if r.get("plan_kind") != kind:
            continue
        per[_arm_of(r["condition_label"])][r["outcome_class"]] += 1
    out = {}
    for arm, c in sorted(per.items()):
        n = sum(c.values())
        infra = c.get("infrastructure", 0)
        out[arm] = {"counts": dict(c), "n": n, "infrastructure_rate": infra / n if n else None,
                    "infrastructure_rate_cp95": clopper_pearson(infra, n),
                    "missing_rate": (n - c.get("success", 0) - c.get("scientific_failure", 0)) / n if n else None}
    return out


def bounds(rows_all, kind, a, b, cfg, tab_fn):
    def fill(fa, fb):
        r2 = []
        for r in rows_all:
            if r.get("plan_kind") != kind:
                continue
            arm = _arm_of(r["condition_label"])
            y = r["y"] if r["y"] is not None else (fa if arm == a else fb if arm == b else None)
            r2.append({**r, "y": y})
        return tab_fn(r2)
    return {"worst": fill(0, 1), "best": fill(1, 0)}


# ------------------------------------------------------------------ main entry
def contrast(rows_all, name, cfg: AnalysisConfig, *, exclude_families=(), exclude_floorplans=(), weighting=None,
             replicates=None, with_tests=True) -> dict:
    kind, a, b = CONTRASTS[name]
    use = [r for r in rows_all if r.get("plan_kind") == kind and r["floorplan"] not in set(exclude_floorplans)]
    tab = Table(use, kind)
    diffs, dropped = task_diffs(tab, a, b, replicates=replicates, completeness=cfg.rep_complete)
    keep, w = weights(diffs, weighting or cfg.weighting, exclude_families)
    res = cr(keep, w, alpha=cfg.alpha)
    out = {"contrast": name, "pool": kind, "a": a, "b": b, "weighting": weighting or cfg.weighting,
           "excluded_families": list(exclude_families), "excluded_floorplans": list(exclude_floorplans),
           "primary": res, "classification": classify(res),
           "tasks_complete": len(keep), "tasks_dropped_incomplete": dropped,
           "templates": len({x[1] for x in keep}), "floorplans": sorted({x[2] for x in keep}),
           "replicates": (replicates if replicates is not None else tab.replicates) if (_replicated(a) or _replicated(b)) else None,
           "draws_per_replicate": {r: len(ds) for r, ds in tab.draws.items()} if "RANDOM_K" in (a, b) else None,
           "discordant_tasks": {"a_better": sum(x[4] > 0 for x in keep), "b_better": sum(x[4] < 0 for x in keep),
                                "tied": sum(x[4] == 0 for x in keep)}}
    if not (_replicated(a) or _replicated(b)):
        b_, c_ = 0, 0                                         # seed-level pairs (exact McNemar; ignores clustering)
        for t in {x[0] for x in keep}:
            ya = [r["y"] for r in use if r["task_id"] == t and _arm_of(r["condition_label"]) == a and r["y"] is not None
                  and (a != "FAMILY_REMOVED" or r["condition_label"] == f"FAMILY_REMOVED:{tab.meta[t]['family']}")]
            yb = [r["y"] for r in use if r["task_id"] == t and _arm_of(r["condition_label"]) == b and r["y"] is not None
                  and (b != "FAMILY_REMOVED" or r["condition_label"] == f"FAMILY_REMOVED:{tab.meta[t]['family']}")]
            if len(ya) == len(yb) == 1:
                b_ += ya[0] > yb[0]
                c_ += ya[0] < yb[0]
        out["mcnemar_secondary"] = {"b": b_, "c": c_, "p": RS.exact_mcnemar(b_, c_),
                                    "note": "task-level, s=1 only; ignores template clustering (secondary)"}
    if with_tests and keep:
        sf = sign_flip(keep, w, **cfg.sign_flip)
        out["sign_flip"] = sf
        out["sign_flip_assumptions"] = sign_flip_assumptions(tab, a, b, keep, cfg.alpha, sf)
    rates = {}
    for arm in (a, b):
        vals = []
        for t in tab.meta:
            if _replicated(arm):
                v = [tab.arm(t, arm, r) for r in tab.replicates]
                v = [x for x in v if x is not None]
                if v:
                    vals.append((t, tab.meta[t]["template"], tab.meta[t]["floorplan"], tab.meta[t]["family"], sum(v) / len(v)))
            elif tab.arm(t, arm) is not None:
                vals.append((t, tab.meta[t]["template"], tab.meta[t]["floorplan"], tab.meta[t]["family"], tab.arm(t, arm)))
        k2, w2 = weights(vals, weighting or cfg.weighting, exclude_families)
        rates[arm] = cr(k2, w2, alpha=cfg.alpha)
    out["completion_rates"] = rates
    return out


def analyse(rows: list, plans: list, cfg: AnalysisConfig, *, register=None, lineage_errors=None, q1_p=None) -> dict:
    v = validate(rows, plans, cfg, register=register, lineage_errors=lineage_errors)
    if v["errors"]:
        raise AnalysisError(f"analysis refused: {v['errors'][:6]}")
    allr = with_uncommitted(rows, plans)
    kinds = {p["kind"] for p in plans}
    present = {(r.get("plan_kind"), _arm_of(r["condition_label"])) for r in allr}
    names = [n for n, (k, a, b) in CONTRASTS.items() if k in kinds and (k, a) in present and (k, b) in present]
    out = {"schema": "rq2-analysis-report-v1", "banner": BANNER if cfg.designation != "experimental" else None,
           "designation": cfg.designation, "analysis_config_sha256": cfg.sha256, "methodology_status":
           "APPROVED" if cfg.approved else "PROPOSED — NOT FROZEN", "validation": v,
           "inference_scope": "conditional on the floorplans in the pool; no generalisation to unseen floorplans",
           "contrasts": {}, "sensitivity": {}, "per_family": {}, "per_replicate": {}, "policy_level": {}, "missing": {}}
    for n in names:
        kind, a, b = CONTRASTS[n]
        c = contrast(allr, n, cfg)
        tab_fn = lambda r2, n=n: contrast(r2, n, cfg, with_tests=False)["primary"].get("estimate")   # noqa: E731
        c["missing_bounds"] = bounds(allr, kind, a, b, cfg, tab_fn)
        out["contrasts"][n] = c
        out["sensitivity"][n] = _sensitivities(allr, n, cfg, c)
        out["per_family"][n] = _per_family(allr, n, cfg)
        if _replicated(a) or _replicated(b):
            reps = Table([r for r in allr if r.get("plan_kind") == kind], kind).replicates
            per = {f"r{r}": contrast(allr, n, cfg, replicates=[r], with_tests=False)["primary"] for r in reps}
            out["per_replicate"][n] = per
            ests = [p["estimate"] for p in per.values() if p.get("estimate") is not None]
            R = len(ests)
            pl = {"replicates": R, "mean_of_replicates": sum(ests) / R if R else None,
                  "scope": "archival-POLICY (trajectory) claim: needs between-stream variation; reported separately from "
                           "the final-state estimate, which is conditional on the realised terminal states"}
            if R >= 2:
                m = sum(ests) / R
                sd = math.sqrt(sum((e - m) ** 2 for e in ests) / (R - 1))
                q = RS.t_ppf(1 - cfg.alpha / 2, R - 1)
                pl.update({"between_replicate_sd": sd, "ci_t_R_minus_1": [m - q * sd / math.sqrt(R), m + q * sd / math.sqrt(R)],
                           "warning": f"R={R}: between-stream interval has {R - 1} df; it ignores task sampling and is "
                                      "low-precision"})
            else:
                pl["warning"] = "fewer than 2 replicates: no policy-level uncertainty"
            out["policy_level"][n] = pl
    for k in kinds:
        out["missing"][k] = missingness(allr, k, cfg)
        rates = [x["infrastructure_rate"] for x in out["missing"][k].values() if x["infrastructure_rate"] is not None]
        diff = (max(rates) - min(rates)) if rates else 0.0
        out["missing"][k]["_differential"] = {"max_minus_min_infrastructure_rate": diff,
                                              "threshold": cfg.missing["differential_threshold"],
                                              "bounds_co_primary": diff > cfg.missing["differential_threshold"]}
    p = {role: (out["contrasts"].get(cn) or {}).get("sign_flip", {}).get("p") for role, cn in ROLES.items()}
    p["Q1"] = q1_p
    out["hierarchy"] = hierarchy(cfg, p)
    if cfg.equivalence:
        out["equivalence"] = {n: tost(contrast(allr, n, _alpha(cfg, 2 * cfg.alpha), with_tests=False)["primary"],
                                      cfg.equivalence["margin"]) for n in out["contrasts"]}
    else:
        out["equivalence"] = "disabled (no approved margin): nonsignificance is never reported as equivalence"
    return out


def _alpha(cfg, a):
    c = AnalysisConfig.__new__(AnalysisConfig)
    c.__dict__.update(cfg.__dict__)
    c.alpha = a
    return c


def _sensitivities(allr, n, cfg, base):
    kind, a, b = CONTRASTS[n]
    s = {}
    ex = cfg.sens["exclude_families"]
    if ex:
        s[f"exclude_families:{','.join(ex)}"] = contrast(allr, n, cfg, exclude_families=ex, with_tests=False)["primary"]
    s["equal_family_excluding:" + ",".join(cfg.sens["equal_family_exclude"])] = contrast(
        allr, n, cfg, weighting="equal-family", exclude_families=cfg.sens["equal_family_exclude"], with_tests=False)["primary"]
    for fp in cfg.sens["exclude_floorplans"]:
        r = contrast(allr, n, cfg, exclude_floorplans=[fp], with_tests=False)
        fams_all = defaultdict(int)
        fams_left = defaultdict(int)
        for row in {x["task_id"]: x for x in allr if x.get("plan_kind") == kind}.values():
            fams_all[row["family"]] += 1
            if row["floorplan"] != fp:
                fams_left[row["family"]] += 1
        lost = sorted(f for f in fams_all if fams_left[f] == 0)
        halved = sorted(f for f in fams_all if 0 < fams_left[f] <= fams_all[f] / 2)
        r["primary"]["confounding_warning"] = (
            f"excluding floorplan {fp} changes the task mix: families removed entirely {lost}, families at most halved "
            f"{halved}; the difference from the primary estimate is not a floorplan effect")
        s[f"exclude_floorplan:{fp}"] = r["primary"]
    tab = Table([r for r in allr if r.get("plan_kind") == kind], kind)
    diffs, _ = task_diffs(tab, a, b, completeness=cfg.rep_complete)
    keep, w = weights(diffs, cfg.weighting)
    s["floorplan_stratified_CR1"] = cr(keep, w, alpha=cfg.alpha, strata=2)
    if cfg.weighting == "task":
        s["CR2"] = cr(keep, w, alpha=cfg.alpha, kind="CR2")
    if keep:
        bs = RS.cluster_bootstrap_ci([(x[0], x[1], x[2], x[4]) for x in keep], B=cfg.bootstrap["B"],
                                     seed=cfg.bootstrap["seed"], alpha=cfg.alpha, stratified=False)
        s["template_bootstrap_unstratified"] = {**bs, "note": "percentile; treats templates as i.i.d. (floorplan mix random)"}
    return s


def _per_family(allr, n, cfg):
    kind, a, b = CONTRASTS[n]
    tab = Table([r for r in allr if r.get("plan_kind") == kind], kind)
    diffs, _ = task_diffs(tab, a, b, completeness=cfg.rep_complete)
    out = {}
    for f in sorted({x[3] for x in diffs}):
        fd = [x for x in diffs if x[3] == f]
        if kind == "heldout" and f == PICK_TWO:
            out[f] = {"tasks": len(fd), "estimate": None,
                      "note": "suppressed: no standalone held-out pick-two claim (2 tasks in H); value comes from V"}
            continue
        r = cr(fd, [1 / len(fd)] * len(fd), alpha=cfg.alpha)
        r["role"] = "descriptive (per-family)"
        out[f] = r
    return out
