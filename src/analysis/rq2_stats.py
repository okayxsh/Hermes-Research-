"""RQ2 reference statistics (M5S; PROPOSED, NOT FROZEN). Stdlib only; validated on synthetic fixtures (tests/m5s).

Implements the estimators and tests named in protocol/RQ2_REVISED_STATISTICAL_ANALYSIS_PROPOSAL.md so the formulas are
executable before any outcome exists. Nothing here reads RQ2 outcomes; nothing here is a frozen analysis.
"""
from __future__ import annotations

import itertools, math, random
from collections import defaultdict

# ------------------------------------------------------------------ outcome scoring (SAP §6)
SUCCESS = {"env_success"}
SCIENTIFIC_FAILURE = {"env_failure", "action_limit", "max_iterations_exhausted", "agent_ended_incomplete",
                      "malformed_tool_call_termination"}
INFRASTRUCTURE = {"environment_start_error", "environment_error", "model_transport_error", "agent_runtime_error",
                  "success_unobservable"}
VIOLATION = {"protocol_violation_skill_mutation"}


def score(termination_reason: str):
    """1 = verified success, 0 = scientific failure, None = missing evidence (infrastructure or protocol violation).
    A protocol violation is never a success, whatever the environment reported (classification already overrides)."""
    if termination_reason in VIOLATION or termination_reason in INFRASTRUCTURE:
        return None
    if termination_reason in SUCCESS:
        return 1
    if termination_reason in SCIENTIFIC_FAILURE:
        return 0
    raise ValueError(f"unknown termination reason {termination_reason!r}")


# ------------------------------------------------------------------ paired differences (SAP §1)
def task_means(rows, condition):
    """rows: dicts {task, template, stratum, condition, y (1/0/None)}. Mean of the non-missing seeds per task."""
    acc = defaultdict(list)
    meta = {}
    for r in rows:
        if r["condition"] == condition and r["y"] is not None:
            acc[r["task"]].append(r["y"])
            meta[r["task"]] = (r["template"], r.get("stratum"))
    return {t: (sum(v) / len(v), *meta[t]) for t, v in acc.items()}


def paired_diffs(rows, a, b):
    """Pairwise-complete task-level differences Y(a) - Y(b): (task, template, stratum, d)."""
    ma, mb = task_means(rows, a), task_means(rows, b)
    return [(t, ma[t][1], ma[t][2], ma[t][0] - mb[t][0]) for t in sorted(set(ma) & set(mb))]


def estimate(diffs):
    return sum(d for *_, d in diffs) / len(diffs) if diffs else None


def clusters(diffs):
    """template -> (stratum, [d, ...])"""
    out = {}
    for _, tpl, st, d in diffs:
        out.setdefault(tpl, (st, []))[1].append(d)
    return out


# ------------------------------------------------------------------ t quantile (for the small-sample cluster-robust CI)
def _betacf(a, b, x, itmax=300, eps=3e-14):
    qab, qap, qam = a + b, a + 1, a - 1
    c, d = 1.0, 1 - qab * x / qap
    d = 1 / (d if abs(d) > 1e-300 else 1e-300)
    h = d
    for m in range(1, itmax + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1 + aa * d
        d = 1 / (d if abs(d) > 1e-300 else 1e-300)
        c = 1 + aa / (c if abs(c) > 1e-300 else 1e-300)
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1 + aa * d
        d = 1 / (d if abs(d) > 1e-300 else 1e-300)
        c = 1 + aa / (c if abs(c) > 1e-300 else 1e-300)
        de = d * c
        h *= de
        if abs(de - 1) < eps:
            break
    return h


def _betainc(a, b, x):
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    lbt = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x)
    if x < (a + 1) / (a + b + 2):
        return math.exp(lbt) * _betacf(a, b, x) / a
    return 1 - math.exp(lbt) * _betacf(b, a, 1 - x) / b


def t_cdf(t, df):
    x = df / (df + t * t)
    p = 0.5 * _betainc(df / 2, 0.5, x)
    return 1 - p if t > 0 else p


def t_ppf(q, df):
    lo, hi = -50.0, 50.0
    for _ in range(200):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if t_cdf(mid, df) < q else (lo, mid)
    return (lo + hi) / 2


# ------------------------------------------------------------------ interval estimators
def cluster_robust_ci(diffs, alpha=0.05):
    """Mean of task differences with a CR1 cluster-robust SE over templates and a t(G-1) interval (few-cluster fallback).
    Var = G/(G-1) * sum_c (S_c - n_c*dbar)^2 / n^2."""
    cl = clusters(diffs)
    n, G = len(diffs), len(cl)
    if G < 2:
        return {"estimate": estimate(diffs), "ci": None, "clusters": G, "note": "fewer than 2 clusters: no interval"}
    dbar = estimate(diffs)
    v = G / (G - 1) * sum((sum(ds) - len(ds) * dbar) ** 2 for _, ds in cl.values()) / n ** 2
    se = math.sqrt(v)
    q = t_ppf(1 - alpha / 2, G - 1)
    return {"estimate": dbar, "se": se, "df": G - 1, "ci": [dbar - q * se, dbar + q * se], "clusters": G, "tasks": n,
            "naive_task_se": math.sqrt(sum((d - dbar) ** 2 for *_, d in diffs) / (n - 1) / n) if n > 1 else None}


def cluster_bootstrap_ci(diffs, *, B=10000, seed=20261215, alpha=0.05, stratified=True, min_stratum_clusters=3):
    """Percentile CI from resampling templates (within strata if stratified). Strata with < min_stratum_clusters clusters
    are reported as degenerate; the caller must then use the unstratified bootstrap or cluster_robust_ci instead."""
    cl = clusters(diffs)
    strata = defaultdict(list)
    for tpl, (st, ds) in cl.items():
        strata[st if stratified else None].append(ds)
    degenerate = sorted(str(s) for s, cs in strata.items() if len(cs) < min_stratum_clusters) if stratified else []
    rng = random.Random(seed)
    stats = []
    for _ in range(B):
        tot, cnt = 0.0, 0
        for cs in strata.values():
            for _ in range(len(cs)):
                ds = cs[rng.randrange(len(cs))]
                tot += sum(ds)
                cnt += len(ds)
        stats.append(tot / cnt)
    stats.sort()
    lo, hi = stats[int(math.floor(alpha / 2 * B))], stats[min(B - 1, int(math.ceil((1 - alpha / 2) * B)) - 1)]
    distinct = len(set(round(s, 12) for s in stats))
    return {"estimate": estimate(diffs), "ci": [lo, hi], "B": B, "seed": seed, "stratified": stratified,
            "degenerate_strata": degenerate, "distinct_bootstrap_values": distinct,
            "valid": not degenerate}


# ------------------------------------------------------------------ tests
def sign_flip_test(diffs, *, n_mc=100000, seed=20261215, studentized=True, exact_max_clusters=20):
    """Two-sided randomization test over template-level summed differences (sharp/symmetric null). Exact enumeration for
    <= exact_max_clusters non-zero clusters, Monte Carlo (+1 corrected) otherwise. Studentized statistic by default."""
    sums = [sum(ds) for _, ds in clusters(diffs).values()]
    nz = [s for s in sums if s != 0]
    if not nz:
        return {"p": 1.0, "method": "all cluster sums zero", "clusters": len(sums)}

    def stat(v):
        m = sum(v) / len(v)
        if not studentized:
            return abs(m)
        sd = math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1)) if len(v) > 1 else 0.0
        return abs(m) / (sd / math.sqrt(len(v))) if sd > 0 else (math.inf if m != 0 else 0.0)
    obs = stat(sums)
    zeros = [0.0] * (len(sums) - len(nz))
    if len(nz) <= exact_max_clusters:
        ge = tot = 0
        for signs in itertools.product((1, -1), repeat=len(nz)):
            tot += 1
            ge += stat([s * x for s, x in zip(signs, nz)] + zeros) >= obs - 1e-12
        return {"p": ge / tot, "method": "exact", "clusters": len(sums), "nonzero_clusters": len(nz)}
    rng = random.Random(seed)
    ge = sum(stat([x if rng.random() < 0.5 else -x for x in nz] + zeros) >= obs - 1e-12 for _ in range(n_mc))
    return {"p": (ge + 1) / (n_mc + 1), "method": "monte-carlo", "n_mc": n_mc, "clusters": len(sums), "nonzero_clusters": len(nz)}


def exact_mcnemar(b, c):
    """Two-sided exact McNemar on discordant counts (task-level, s = 1; ignores clustering: secondary only)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)


# ------------------------------------------------------------------ RANDOM-k coverage null (SAP §4)
def wipeout_prob(N, k, m):
    """P(all m members of a unit are archived) when k of N eligible skills are archived uniformly without replacement."""
    if m > k:
        return 0.0
    return math.comb(N - m, k - m) / math.comb(N, k)


def expected_wipeouts(N, k, unit_sizes):
    """Exact expectation of the number of fully archived units (linearity of expectation)."""
    return sum(wipeout_prob(N, k, m) for m in unit_sizes)


def random_k_null(skills, units, k, *, draws=20000, seed=20261215, values=None):
    """Monte Carlo conditional-randomization null for RANDOM-k given the eligible set and k: distribution of the number
    of fully archived units and (if values given: unit -> sampled value list for uncertainty propagation) of the summed
    value of wiped units. Ratios and value-weighted statistics need this; only per-unit probabilities and expected
    counts have closed forms."""
    rng = random.Random(seed)
    skills = list(skills)
    out_n, out_v = [], []
    for i in range(draws):
        arch = set(rng.sample(skills, k))
        wiped = [u for u, mem in units.items() if set(mem) <= arch]
        out_n.append(len(wiped))
        if values:
            out_v.append(sum(values[u][i % len(values[u])] for u in wiped))
    return {"wiped_counts": out_n, "wiped_values": out_v or None}


def upper_tail_p(observed, null):
    return (sum(x >= observed for x in null) + 1) / (len(null) + 1)


# ------------------------------------------------------------------ missing outcomes (SAP §6)
def missing_bounds(rows, a, b):
    """Worst/best-case bounds for Y(a)-Y(b) over tasks with at least one observed seed in either condition:
    worst: missing a -> 0, missing b -> 1; best: the reverse."""
    def means(fill_a, fill_b):
        r2 = []
        for r in rows:
            if r["condition"] in (a, b):
                y = r["y"] if r["y"] is not None else (fill_a if r["condition"] == a else fill_b)
                r2.append({**r, "y": y})
        return estimate(paired_diffs(r2, a, b))
    return {"worst": means(0, 1), "best": means(1, 0), "complete_case": estimate(paired_diffs(rows, a, b))}


def half_width(pi_d, n, alpha=0.05, deff=1.0):
    """Planning half-width for a paired binary mean difference near 0: z * sqrt(pi_d * deff / n). Hypothetical inputs only."""
    z = {0.05: 1.959964, 0.10: 1.644854}[alpha]
    return z * math.sqrt(pi_d * deff / n)
