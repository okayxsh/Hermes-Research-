"""RQ2 M7A library-state manifests: canonical serialisation, stable identity, structural validation (pure; no I/O).

Identity rule: state_hash = sha256(canonical JSON of the manifest WITHOUT state_hash/state_id); state_id = "ls-" + the
first 20 hex digits. Canonical JSON = sorted keys, (",", ":") separators, ASCII, no NaN/inf. A manifest may contain no
machine-specific absolute path and no wall-clock timestamp (only virtual times), so equivalent inputs give equal IDs
on any machine. Semantic validation against the corpus lives in corpus.library_state.validate_against_corpus.
"""
from __future__ import annotations

import hashlib, json, re

SCHEMA = "rq2-library-state-v1"
CONDITIONS = ("FULL", "EMPTY", "BLANKED", "FAMILY_REMOVED", "NATIVE", "RANDOM_K")
FAMILIES = ("look_at_object", "pick_and_place", "clean_and_place", "cool_and_place", "heat_and_place", "pick_two_and_place")
DESIGNATIONS = ("synthetic-validation", "engineering", "experimental")
LOCATIONS = ("live", "archived")
VARIANTS = ("original", "blanked")
NATIVE_KINDS = ("synthetic-native-fixture", "m7b-stream")
EXCLUDED_BOOKKEEPING = (".curator_ledger.jsonl", ".curator_backups/", ".skills_prompt_snapshot.json", ".curator_suppressed",
                        "skills/.locks/ (native file locks)", "file and directory mtimes")
_ID_FIELDS = ("state_hash", "state_id")
_PATH_RE = re.compile(r"(^[A-Za-z]:[\\/])|(^/(home|Users|mnt|tmp|var|srv|root|opt)/)|(\\\\)|(rq2-workspace)")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class ManifestError(ValueError):
    pass


def canonical_bytes(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def content_hash(manifest: dict) -> str:
    return sha256_bytes(canonical_bytes({k: v for k, v in manifest.items() if k not in _ID_FIELDS}))


def finalize(manifest: dict) -> dict:
    m = {k: v for k, v in manifest.items() if k not in _ID_FIELDS}
    h = content_hash(m)
    return {**m, "state_hash": h, "state_id": "ls-" + h[:20]}


def canonical_usage_sha256(usage_bytes: bytes) -> str:
    """Hash of the PARSED .usage.json (key order and whitespace do not matter; values do)."""
    try:
        data = json.loads(usage_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise ManifestError(f"usage snapshot is not valid JSON: {e}") from e
    if not isinstance(data, dict):
        raise ManifestError("usage snapshot is not a JSON object")
    return sha256_bytes(canonical_bytes(data))


def machine_paths(obj, where="$") -> list:
    """Every string that looks like a machine-specific path (refused in manifests)."""
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            out += machine_paths(v, f"{where}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out += machine_paths(v, f"{where}[{i}]")
    elif isinstance(obj, str) and _PATH_RE.search(obj):
        out.append(f"{where}={obj[:80]}")
    return out


def validate_structure(m: dict) -> list:
    """Schema-level checks that need no corpus. Returns a list of errors (empty = structurally valid)."""
    if not isinstance(m, dict):
        return ["manifest is not an object"]
    errs = []
    req = ("schema", "designation", "condition", "condition_params", "parent_state_id", "matched_native_state_id", "source",
           "skills", "available", "archived", "protected", "eligible", "eligibility_rule", "archived_count", "usage",
           "virtual_time", "random", "native_source", "config", "excluded_bookkeeping", "native_verification",
           "state_hash", "state_id")
    missing = [k for k in req if k not in m]
    if missing:
        return [f"missing fields: {missing}"]
    if m["schema"] != SCHEMA:
        errs.append(f"schema {m['schema']!r} != {SCHEMA}")
    if m["designation"] not in DESIGNATIONS:
        errs.append(f"unknown designation {m['designation']!r}")
    if m["condition"] not in CONDITIONS:
        errs.append(f"unknown condition {m['condition']!r}")
    sk = m["skills"]
    if not isinstance(sk, dict) or not sk:
        return errs + ["skills must be a non-empty object"]
    for slug, r in sk.items():
        if not isinstance(r, dict):
            errs.append(f"{slug}: record not an object")
            continue
        if r.get("location") not in LOCATIONS:
            errs.append(f"{slug}: bad location {r.get('location')!r}")
        if r.get("content_variant") not in VARIANTS:
            errs.append(f"{slug}: bad content_variant {r.get('content_variant')!r}")
        if r.get("family") not in FAMILIES:
            errs.append(f"{slug}: bad family {r.get('family')!r}")
        for h in ("skill_md_sha256", "body_sha256", "description_sha256", "frontmatter_sha256"):
            if not isinstance(r.get(h), str) or not _HEX64.match(r[h]):
                errs.append(f"{slug}: {h} is not a sha256")
    for key in ("available", "archived", "protected", "eligible"):
        v = m[key]
        if not isinstance(v, list) or v != sorted(set(v)):
            errs.append(f"{key} must be a sorted list without duplicates")
    if not errs:
        av, ar = set(m["available"]), set(m["archived"])
        if av & ar:
            errs.append(f"available and archived overlap: {sorted(av & ar)[:5]}")
        if av | ar != set(sk):
            errs.append("available + archived must equal the skill set")
        if any(sk[s]["location"] != ("live" if s in av else "archived") for s in sk):
            errs.append("skill locations disagree with available/archived lists")
        if set(m["protected"]) & ar:
            errs.append(f"protected skills archived: {sorted(set(m['protected']) & ar)}")
        if not ar <= set(m["eligible"]):
            errs.append(f"archived skills outside the eligible population: {sorted(ar - set(m['eligible']))[:5]}")
        if set(m["eligible"]) != set(sk) - set(m["protected"]):
            errs.append("eligible must equal all skills minus protected")
        if m["archived_count"] != len(ar):
            errs.append(f"archived_count {m['archived_count']} != {len(ar)}")
    u = m["usage"]
    if not isinstance(u, dict) or not all(isinstance(u.get(k), str) and _HEX64.match(u[k]) for k in ("canonical_sha256", "raw_sha256")):
        errs.append("usage must carry canonical_sha256 and raw_sha256")
    if m["excluded_bookkeeping"] != list(EXCLUDED_BOOKKEEPING):
        errs.append("excluded_bookkeeping must list exactly the documented bookkeeping exclusions")
    paths = machine_paths({k: v for k, v in m.items() if k not in _ID_FIELDS})
    if paths:
        errs.append(f"machine-specific paths in manifest: {paths[:3]}")
    if m.get("state_hash") != content_hash(m) or m.get("state_id") != "ls-" + str(m.get("state_hash"))[:20]:
        errs.append("state_hash/state_id do not match the manifest content")
    return errs
