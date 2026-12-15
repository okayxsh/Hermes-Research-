"""RQ2 M7A library-state planning (pure: no Hermes import, no writes).

* Corpus: the 50 imported RQ1 skills, verified byte-exact against manifests/M2_SKILL_IMPORT_MANIFEST.json, with family
  membership taken from verified SOURCE-TASK provenance (the task-type prefix of source_task_id must agree with the
  recorded task_family; titles are never used).
* Plans for the six conditions (FULL, EMPTY, BLANKED, FAMILY_REMOVED, NATIVE, RANDOM_K): which skills are archived,
  which content variant each skill carries, where the usage records come from, and the eligibility rule.
* Semantic validation of a manifest against the corpus (validate_against_corpus) and the experimental-use guard.
Scientific quantities (seeds, draws, protected list, virtual times) come from a configuration whose values are
PROPOSED until approved; this module never treats them as final.
"""
from __future__ import annotations

import hashlib, json, random
from dataclasses import dataclass, field
from pathlib import Path

from corpus.blanked import blank_skill_md, split_skill_md
from corpus.state_manifest import (CONDITIONS, FAMILIES, NATIVE_KINDS, ManifestError, canonical_bytes, sha256_bytes,
                                   validate_structure)

FAMILY_BY_TASK_TYPE = {"pick_and_place_simple": "pick_and_place", "pick_two_obj_and_place": "pick_two_and_place",
                       "look_at_obj_in_light": "look_at_object", "pick_clean_then_place_in_recep": "clean_and_place",
                       "pick_heat_then_place_in_recep": "heat_and_place", "pick_cool_then_place_in_recep": "cool_and_place"}
M2_MANIFEST = "manifests/M2_SKILL_IMPORT_MANIFEST.json"
LIBRARY_DIR = "library/rq1-native-v1/skills"
EXPECTED_LIBRARY_DIGEST = "ee2f24b1594c8b36bff5be42778f21e48fed7fca2663d67c019cbed261aa3cf5"
ELIGIBILITY_RULE = ("eligible = every imported research skill that is curator-manageable (adopted, created_by=agent) and "
                    "not protected; protected = configured protected slugs (pinned natively). Bundled/hub/external skills "
                    "are never part of the experimental library (none are installed).")


class StateError(ValueError):
    """Any invalid plan, configuration, manifest or state (fail closed)."""


class SyntheticStateRefused(StateError):
    pass


def _parts(text: str):
    fm, body = split_skill_md(text)
    desc = next((l.split(":", 1)[1].strip().strip('"') for l in fm.splitlines() if l.startswith("description:")), None)
    if desc is None:
        raise StateError("SKILL.md frontmatter has no description")
    return fm, body, desc


def skill_hashes(text: str) -> dict:
    fm, body, desc = _parts(text)
    return {"skill_md_sha256": sha256_bytes(text.encode("utf-8")), "frontmatter_sha256": sha256_bytes(fm.encode("utf-8")),
            "body_sha256": sha256_bytes(body.encode("utf-8")), "description_sha256": sha256_bytes(desc.encode("utf-8"))}


@dataclass(frozen=True)
class Corpus:
    ws: Path
    texts: dict            # slug -> original SKILL.md text (verified)
    family: dict           # slug -> family (verified from source-task provenance)
    corpus_id: str         # M2 library digest, recomputed
    m2_manifest_sha256: str

    @property
    def slugs(self) -> list:
        return sorted(self.texts)

    def text(self, slug: str, variant: str) -> str:
        if slug not in self.texts:
            raise StateError(f"unknown skill identifier {slug!r}")
        if variant == "original":
            return self.texts[slug]
        if variant == "blanked":
            return blank_skill_md(self.texts[slug])
        raise StateError(f"unknown content variant {variant!r}")

    def record(self, slug: str, variant: str) -> dict:
        return {"family": self.family[slug], "content_variant": variant, **skill_hashes(self.text(slug, variant))}

    def members(self, fam: str) -> list:
        if fam not in FAMILIES:
            raise StateError(f"unknown task family {fam!r} (expected one of {FAMILIES})")
        return sorted(s for s, f in self.family.items() if f == fam)

    @classmethod
    def load(cls, ws: Path) -> "Corpus":
        ws = Path(ws)
        raw = (ws / M2_MANIFEST).read_bytes()
        man = json.loads(raw)
        texts, fam, lines = {}, {}, []
        for s in man["skills"]:
            slug = s["slug"]
            p = ws / LIBRARY_DIR / slug / "SKILL.md"
            b = p.read_bytes()
            if sha256_bytes(b) != s["skill_md_sha256"]:
                raise StateError(f"corpus file differs from the M2 manifest: {slug}")
            ttype = s["source_task_id"].split(":", 1)[-1].split("/")[0].split("-")[0]
            if FAMILY_BY_TASK_TYPE.get(ttype) != s["task_family"]:
                raise StateError(f"{slug}: task_family {s['task_family']!r} disagrees with source task type {ttype!r}")
            texts[slug] = b.decode("utf-8")
            fam[slug] = s["task_family"]
            lines.append(f"{slug}\t{s['skill_md_sha256']}\n")
        extra = sorted(p.name for p in (ws / LIBRARY_DIR).iterdir() if p.is_dir()) if (ws / LIBRARY_DIR).is_dir() else []
        if extra != sorted(texts):
            raise StateError("library directory and M2 manifest list different skills")
        digest = sha256_bytes("".join(sorted(lines)).encode("utf-8"))
        if digest != man["library"]["digest"] or digest != EXPECTED_LIBRARY_DIGEST:
            raise StateError(f"library digest {digest} != recorded {man['library']['digest']}")
        return cls(ws, texts, fam, digest, sha256_bytes(raw))


# ------------------------------------------------------------------ configuration (PROPOSED values)
@dataclass(frozen=True)
class StateConfig:
    status: str                  # "PROPOSED" until approved; experimental use requires "APPROVED"
    designation: str             # synthetic-validation | engineering | experimental
    protected: tuple = ()
    archive_virtual_day: int = 0  # virtual day at which non-NATIVE archives are applied (bookkeeping archived_at)
    random_base_seed: int = 0
    approvals: tuple = ()
    raw_sha256: str = ""

    @classmethod
    def from_dict(cls, d: dict, corpus: Corpus) -> "StateConfig":
        if not isinstance(d, dict) or d.get("schema") != "rq2-library-state-config-v1":
            raise StateError("configuration schema must be rq2-library-state-config-v1")
        known = {"schema", "status", "designation", "protected", "archive_virtual_day", "random_base_seed", "approvals", "_notes"}
        unknown = sorted(set(d) - known)
        if unknown:
            raise StateError(f"unknown configuration keys: {unknown}")
        status, desig = d.get("status"), d.get("designation")
        if status not in ("PROPOSED", "APPROVED"):
            raise StateError(f"configuration status {status!r} must be PROPOSED or APPROVED")
        if desig not in ("synthetic-validation", "engineering", "experimental"):
            raise StateError(f"unknown designation {desig!r}")
        if desig == "experimental" and (status != "APPROVED" or not d.get("approvals")):
            raise StateError("experimental designation requires status APPROVED and recorded approval ids")
        prot = d.get("protected", [])
        if not isinstance(prot, list) or any(p not in corpus.texts for p in prot) or len(set(prot)) != len(prot):
            raise StateError(f"protected list must contain known, distinct skill ids: {prot}")
        day, seed = d.get("archive_virtual_day", 0), d.get("random_base_seed", 0)
        if not isinstance(day, int) or day < 0 or not isinstance(seed, int) or seed < 0:
            raise StateError("archive_virtual_day and random_base_seed must be non-negative integers")
        return cls(status, desig, tuple(sorted(prot)), day, seed, tuple(d.get("approvals") or ()),
                   sha256_bytes(canonical_bytes(d)))

    def summary(self) -> dict:
        return {"status": self.status, "config_sha256": self.raw_sha256, "protected": list(self.protected),
                "archive_virtual_day": self.archive_virtual_day, "random_base_seed": self.random_base_seed,
                "values_are": "PROPOSED (not approved)" if self.status != "APPROVED" else "APPROVED"}


# ------------------------------------------------------------------ plans
@dataclass(frozen=True)
class Plan:
    condition: str
    params: dict
    archived: tuple
    variant: str                         # one content variant for the whole library
    usage_source: str                    # "adopted-epoch" | "native-record"
    parent_state_id: str | None = None
    matched_native_state_id: str | None = None
    random: dict | None = None
    native_record: dict | None = field(default=None, compare=False)


def eligible(corpus: Corpus, cfg: StateConfig) -> list:
    return sorted(set(corpus.slugs) - set(cfg.protected))


def plan_full(corpus, cfg):
    return Plan("FULL", {}, (), "original", "adopted-epoch")


def plan_blanked(corpus, cfg):
    return Plan("BLANKED", {"placebo": "corpus.blanked.PLACEBO_SENTENCE (provisional, D-BLANK not approved)"}, (), "blanked",
                "adopted-epoch")


def plan_empty(corpus, cfg):
    return Plan("EMPTY", {}, tuple(eligible(corpus, cfg)), "original", "adopted-epoch")


def plan_family_removed(corpus, cfg, family: str):
    members = corpus.members(family)
    return Plan("FAMILY_REMOVED", {"family": family, "family_members": members},
                tuple(sorted(set(members) - set(cfg.protected))), "original", "adopted-epoch")


def validate_native_record(rec: dict, corpus: Corpus) -> dict:
    """A terminal NATIVE state as emitted by the native curator (M7B stream, or a synthetic native fixture here)."""
    need = ("schema", "kind", "terminal_virtual_time", "archived", "usage_json", "hermes_commit", "provenance")
    if not isinstance(rec, dict) or any(k not in rec for k in need) or rec["schema"] != "rq2-native-state-record-v1":
        raise StateError("native state record malformed (schema rq2-native-state-record-v1 with fields " + ", ".join(need) + ")")
    if rec["kind"] not in NATIVE_KINDS:
        raise StateError(f"unknown native record kind {rec['kind']!r}")
    arch = rec["archived"]
    if not isinstance(arch, list) or arch != sorted(set(arch)) or any(a not in corpus.texts for a in arch):
        raise StateError("native record archived list must be sorted, distinct, known skill ids")
    try:
        usage = json.loads(rec["usage_json"])
    except (TypeError, ValueError) as e:
        raise StateError(f"native record usage_json invalid: {e}") from e
    if set(usage) != set(corpus.slugs):
        raise StateError("native record usage must hold exactly one record per research skill")
    by_state = sorted(s for s, r in usage.items() if (r or {}).get("state") == "archived")
    if by_state != arch:
        raise StateError("native record archived list disagrees with the usage records' archived state")
    pinned = sorted(s for s, r in usage.items() if (r or {}).get("pinned"))
    if set(pinned) & set(arch):
        raise StateError("native record archived a pinned (protected) skill")
    return {"archived": arch, "usage": usage, "pinned": pinned}


def plan_native(corpus, cfg, rec: dict, parent_state_id: str | None = None):
    v = validate_native_record(rec, corpus)
    if sorted(cfg.protected) != v["pinned"]:
        raise StateError(f"native record pinned set {v['pinned']} != configured protected {list(cfg.protected)}")
    return Plan("NATIVE", {"native_kind": rec["kind"], "terminal_virtual_time": rec["terminal_virtual_time"]},
                tuple(v["archived"]), "original", "native-record", parent_state_id=parent_state_id, native_record=rec)


def random_k_draw(native_manifest: dict, base_seed: int, draw: int) -> dict:
    """Matched RANDOM-k: same eligible population as the matched NATIVE state, same k, uniform without replacement,
    seed derived deterministically from (base seed, native state id, draw)."""
    if native_manifest.get("condition") != "NATIVE":
        raise StateError("RANDOM-k must be matched to a NATIVE state manifest")
    if not isinstance(draw, int) or draw < 0 or not isinstance(base_seed, int) or base_seed < 0:
        raise StateError("draw and base_seed must be non-negative integers")
    population = list(native_manifest["eligible"])
    k = native_manifest["archived_count"]
    if k > len(population):
        raise StateError("k exceeds the eligible population")
    material = f"rq2-random-k|{base_seed}|{native_manifest['state_id']}|{draw}"
    derived = int(hashlib.sha256(material.encode()).hexdigest()[:16], 16)
    sampled = sorted(random.Random(derived).sample(population, k))
    return {"base_seed": base_seed, "draw": draw, "derived_seed": derived, "seed_material": material,
            "population_sha256": sha256_bytes(canonical_bytes(population)), "population_size": len(population),
            "k": k, "sampled": sampled, "method": "random.Random(derived_seed).sample(sorted eligible population, k)"}


def plan_random_k(corpus, cfg, native_manifest: dict, draw: int):
    if sorted(native_manifest["protected"]) != sorted(cfg.protected):
        raise StateError("RANDOM-k configuration protected set differs from the matched NATIVE state's")
    r = random_k_draw(native_manifest, cfg.random_base_seed, draw)
    return Plan("RANDOM_K", {"k": r["k"], "draw": draw}, tuple(r["sampled"]), "original", "adopted-epoch",
                matched_native_state_id=native_manifest["state_id"], random=r)


# ------------------------------------------------------------------ semantic validation
def validate_against_corpus(m: dict, corpus: Corpus) -> list:
    errs = validate_structure(m)
    if errs:
        return errs
    sk = m["skills"]
    if set(sk) != set(corpus.texts):
        return [f"skill set differs from the corpus (unknown: {sorted(set(sk) - set(corpus.texts))[:3]}, "
                f"missing: {sorted(set(corpus.texts) - set(sk))[:3]})"]
    if m["source"].get("corpus_id") != corpus.corpus_id:
        errs.append("source corpus identity differs")
    variants = {r["content_variant"] for r in sk.values()}
    for s, r in sk.items():
        if r["family"] != corpus.family[s]:
            errs.append(f"{s}: family {r['family']} != provenance {corpus.family[s]}")
        exp = corpus.record(s, r["content_variant"])
        for h in ("skill_md_sha256", "frontmatter_sha256", "body_sha256", "description_sha256"):
            if r[h] != exp[h]:
                errs.append(f"{s}: unexpected {h} for variant {r['content_variant']} (unauthorised mutation)")
    c, ar = m["condition"], set(m["archived"])
    elig = set(m["eligible"])
    if c != "BLANKED" and variants != {"original"}:
        errs.append(f"{c}: only BLANKED may carry transformed bodies")
    if c == "BLANKED" and variants != {"blanked"}:
        errs.append("BLANKED: every body must carry the placebo transform")
    if c in ("FULL", "BLANKED") and ar:
        errs.append(f"{c}: no skill may be archived")
    if c == "EMPTY" and ar != elig:
        errs.append("EMPTY: every eligible research skill must be archived")
    if c == "FAMILY_REMOVED":
        f = m["condition_params"].get("family")
        if f not in FAMILIES:
            errs.append(f"FAMILY_REMOVED: unknown family {f!r}")
        elif ar != set(corpus.members(f)) - set(m["protected"]):
            errs.append("FAMILY_REMOVED: archived set must be exactly the family's (unprotected) members")
    if c == "NATIVE" and (not m["native_source"] or m["native_source"].get("kind") not in NATIVE_KINDS):
        errs.append("NATIVE: native_source missing")
    if c == "NATIVE" and m["native_source"] and m["native_source"].get("kind") == "synthetic-native-fixture" \
            and m["designation"] != "synthetic-validation":
        errs.append("NATIVE built from a synthetic fixture must be designated synthetic-validation")
    if c == "RANDOM_K":
        r = m["random"] or {}
        if not m["matched_native_state_id"] or sorted(r.get("sampled", [])) != sorted(ar) or r.get("k") != len(ar):
            errs.append("RANDOM_K: sampled ids, k and the matched NATIVE state must agree with the archived set")
    elif m["random"] is not None:
        errs.append(f"{c}: random metadata only allowed for RANDOM_K")
    if c != "NATIVE" and m["native_source"] is not None:
        errs.append(f"{c}: native_source only allowed for NATIVE")
    return errs


def require_experimental(m: dict) -> None:
    """Guard for real scientific execution (M7C runners must call it): synthetic or unapproved states are refused."""
    if m.get("designation") != "experimental":
        raise SyntheticStateRefused(f"state {m.get('state_id')} is designated {m.get('designation')!r}, not experimental")
    if (m.get("config") or {}).get("status") != "APPROVED":
        raise SyntheticStateRefused(f"state {m.get('state_id')} was built from an unapproved (PROPOSED) configuration")
    if (m.get("native_source") or {}).get("kind") == "synthetic-native-fixture":
        raise SyntheticStateRefused("state derives from a synthetic native fixture")


def check_condition(c: str) -> str:
    if c not in CONDITIONS:
        raise StateError(f"unknown condition {c!r}")
    return c


__all__ = ["Corpus", "StateConfig", "Plan", "StateError", "SyntheticStateRefused", "ManifestError", "plan_full",
           "plan_blanked", "plan_empty", "plan_family_removed", "plan_native", "plan_random_k", "random_k_draw",
           "validate_native_record", "validate_against_corpus", "require_experimental", "eligible", "skill_hashes",
           "ELIGIBILITY_RULE", "check_condition"]
