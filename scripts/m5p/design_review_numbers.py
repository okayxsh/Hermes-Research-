"""M5P Stage 1: numbers behind the scientific design review (CPU-only, stdlib, reads ~52 small files; no outcomes).

Inputs (read-only): manifests/M2_SKILL_IMPORT_MANIFEST.json, library/rq1-native-v1/skills/*/SKILL.md,
results/m5a/task-pool-analysis.json. Output: results/m5p/design-review-numbers.json (refuses to overwrite).
Runtime references are RQ1's historical custom-loop timings (NOT Hermes-native; Hermes-native time is unmeasured until G6).
Usage: python -E design_review_numbers.py
"""
import difflib, hashlib, itertools, json, math, statistics, sys
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
OUT = WS / "results" / "m5p" / "design-review-numbers.json"
if OUT.exists():
    sys.exit(f"REFUSING: {OUT} exists")
man = json.loads((WS / "manifests" / "M2_SKILL_IMPORT_MANIFEST.json").read_text(encoding="utf-8"))
pools = json.loads((WS / "results" / "m5a" / "task-pool-analysis.json").read_text(encoding="utf-8"))["pools"]
FAMS = ["look_at_object", "pick_and_place", "clean_and_place", "cool_and_place", "heat_and_place", "pick_two_and_place"]

# ---------------- A. corpus and near-duplicate clusters (D9 rule, PROPOSED cut 0.90) ----------------
skills = []
for s in man["skills"]:
    b = (WS / "library" / "rq1-native-v1" / "skills" / s["slug"] / "SKILL.md").read_bytes()
    assert hashlib.sha256(b).hexdigest() == s["skill_md_sha256"], s["slug"]
    body = b[s["added_prefix_bytes"]: len(b) - s["added_suffix_bytes"]]
    assert hashlib.sha256(body).hexdigest() == s["original_body_sha256"], s["slug"]
    skills.append({"slug": s["slug"], "family": s["task_family"], "title": s["original_title"],
                   "body": body.decode("utf-8")})
pairs = {}
for a, b in itertools.combinations(range(len(skills)), 2):
    pairs[(a, b)] = difflib.SequenceMatcher(None, skills[a]["body"], skills[b]["body"]).ratio()


def clusters(cut, same_family=True, use_title=True):
    parent = list(range(len(skills)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for (a, b), r in pairs.items():
        if same_family and skills[a]["family"] != skills[b]["family"]:
            continue
        if (use_title and skills[a]["title"] == skills[b]["title"]) or (cut is not None and r >= cut):
            parent[find(a)] = find(b)
    groups = {}
    for i in range(len(skills)):
        groups.setdefault(find(i), []).append(i)
    units = list(groups.values())
    per_family = {f: sum(1 for u in units if skills[u[0]]["family"] == f) for f in FAMS}
    return {"units": len(units), "multi_member_clusters": sum(1 for u in units if len(u) > 1),
            "largest": max(len(u) for u in units), "units_per_family": per_family,
            "skills_per_family": {f: sum(1 for s in skills if s["family"] == f) for f in FAMS},
            "clusters": [[skills[i]["slug"] for i in u] for u in sorted(units, key=lambda u: (-len(u), u)) if len(u) > 1]}


rule = {f"cut_{c:.2f}": clusters(c) for c in (0.75, 0.80, 0.85, 0.90, 0.95)}
rule["title_only"] = clusters(None)
rule["cross_family_pairs_ratio_ge_0.90"] = sum(1 for (a, b), r in pairs.items()
                                               if r >= 0.90 and skills[a]["family"] != skills[b]["family"])
lens = [len(s["body"]) for s in skills]
corpus = {"skills": len(skills), "body_chars": {"min": min(lens), "median": statistics.median(lens), "max": max(lens),
                                                "mean": round(statistics.mean(lens), 1)},
          "body_words_median": statistics.median(len(s["body"].split()) for s in skills),
          "identical_title_groups": sum(1 for _, g in itertools.groupby(sorted(s["title"] for s in skills))
                                        if len(list(g)) > 1),
          "pairs_ratio_ge_0.75": sum(1 for r in pairs.values() if r >= 0.75),
          "pairs_ratio_ge_0.90": sum(1 for r in pairs.values() if r >= 0.90)}

# ---------------- B. valuation workload (episodes; FULL runs shared per task x seed) ----------------
RQ1_SECONDS = {"mean": 156, "median": 139, "p95": 366, "max": 597,
               "source": "RQ1 historical custom direct-Ollama loop, 360 episodes (NOT Hermes-native)"}
V = pools["skill_value"]["families"]


def hours(eps):
    return {k: round(eps * RQ1_SECONDS[k] / 3600, 1) for k in ("median", "mean", "p95")}


valuation = []
u90 = rule["cut_0.90"]["units_per_family"]
U = rule["cut_0.90"]["units"]
for seeds in (1, 2):
    for label, cap in (("all V tasks per family", None), ("cap 12 tasks per family", 12), ("cap 8 tasks per family", 8)):
        restricted = sum(min(V[f], cap or V[f]) * seeds * (1 + u90[f]) for f in FAMS)
        cross = U * 4 * seeds                       # seeded cross-family check: 4 other-family tasks per unit
        valuation.append({"seeds": seeds, "task_rule": label, "family_restricted_episodes": restricted,
                          "plus_cross_family_check_episodes": restricted + cross,
                          "unrestricted_all_units_on_all_V_episodes": sum(min(V[f], cap or V[f]) for f in FAMS) * seeds * (1 + U),
                          "family_restricted_gpu_hours_at_rq1_reference": hours(restricted),
                          "unrestricted_gpu_hours_at_rq1_reference": hours(sum(min(V[f], cap or V[f]) for f in FAMS) * seeds * (1 + U))})

# ---------------- C. 90-day workload scenarios ----------------
S = pools["activity_stream"]["families"]
nS = sum(S.values())
pf = {f: S[f] / nS for f in FAMS}
workload = []
for lam in (0.25, 0.4, 0.5, 1, 2, 4):
    rare = [f for f in FAMS if 1 / (lam * pf[f]) > 30]
    for R in (3, 5):
        eps = round(lam * 90 * R)
        workload.append({"lambda_per_virtual_day": lam, "replicates_R": R, "stream_episodes": eps,
                         "gpu_hours_at_rq1_reference": hours(eps), "rare_families_family_level_rule": rare,
                         "expected_interarrival_days_by_family": {f: round(1 / (lam * pf[f]), 1) for f in FAMS}})
H = pools["held_out"]["families"]
nH = sum(H.values())
held_out = []
for seeds in (1, 2):
    for R, D in ((3, 1), (3, 2), (5, 2)):
        conds = 1 + R + R * D
        held_out.append({"seeds": seeds, "R": R, "random_draws_D": D, "conditions_without_positive_control": conds,
                         "episodes": nH * seeds * conds, "episodes_with_empty_library_positive_control": nH * seeds * (conds + 1),
                         "gpu_hours_at_rq1_reference": hours(nH * seeds * (conds + 1))})

# ---------------- D. 20-probe gate operating characteristic and exact intervals ----------------


def binom_tail(n, k, p):                          # P(X >= k)
    return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k, n + 1))


def cp_interval(x, n, alpha=0.05):
    def solve(f, lo=0.0, hi=1.0):
        for _ in range(200):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if f(mid) else (lo, mid)
        return (lo + hi) / 2
    lower = 0.0 if x == 0 else solve(lambda p: binom_tail(n, x, p) < alpha / 2)
    upper = 1.0 if x == n else solve(lambda p: (1 - binom_tail(n, x + 1, p)) > alpha / 2)
    return [round(lower, 3), round(upper, 3)]


gate = {"n": 20, "pass_rule": ">= 18", "partial_rule": "15-17",
        "P(pass) by true valid rate": {str(p): round(binom_tail(20, 18, p), 3) for p in (0.7, 0.8, 0.85, 0.9, 0.95, 0.99)},
        "P(at least partial) by true valid rate": {str(p): round(binom_tail(20, 15, p), 3) for p in (0.6, 0.7, 0.8, 0.9)},
        "clopper_pearson_95_by_successes": {str(x): cp_interval(x, 20) for x in range(14, 21)},
        "g4_scale_example": {f"{x}/{n}": cp_interval(x, n) for x, n in ((270, 300), (180, 200), (540, 600))}}

out = {"schema": "rq2-m5p-design-review-numbers-v1", "data_class": "design arithmetic (no outcomes)",
       "inputs_sha256": {p: hashlib.sha256((WS / p).read_bytes()).hexdigest() for p in
                         ("manifests/M2_SKILL_IMPORT_MANIFEST.json", "results/m5a/task-pool-analysis.json")},
       "corpus": corpus, "clusters": rule, "valuation_workload": valuation, "stream_workload": workload,
       "held_out_workload": held_out, "pool_family_counts": {k: pools[k]["families"] for k in pools},
       "runtime_reference": RQ1_SECONDS, "probe_gate": gate}
OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps(out, indent=1), encoding="utf-8")
print(json.dumps({"corpus": corpus, "units_by_cut": {k: v["units"] for k, v in rule.items() if isinstance(v, dict)},
                  "units_per_family_0.90": u90, "gate": gate["P(pass) by true valid rate"]}, indent=1))
