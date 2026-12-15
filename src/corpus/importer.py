"""RQ2 M2 — deterministic importer: RQ1 raw skill pool -> native Hermes skill packages.

Design (see audits/M2_SKILL_IMPORT_AUDIT.md):
  * one package per source skill: <out>/skills/<slug>/SKILL.md
  * slug = "rq1-" + the 16 hex chars of the original skill_id ("skill_<hex>"); underscores are not
    allowed in native names (Hermes VALID_NAME_RE = ^[a-z0-9][a-z0-9._-]*$, max 64 chars)
  * SKILL.md bytes = FRONTMATTER + ORIGINAL BODY (UTF-8, LF, nothing appended), where
        FRONTMATTER = "---\\nname: <slug>\\ndescription: <json-quoted description>\\n---\\n"
  * description = original title when it fits the 60-char native budget; otherwise the title is cut
    at the last word boundary that fits (rule recorded per skill; applies to 0 of the 50 RQ1 titles)
  * provenance is NOT written into packages (the model must see only native fields); it lives in the
    import manifest
Pure functions + a CLI. No Hermes import is needed to generate packages.
"""
from __future__ import annotations

import hashlib, json, re, sys, time
from pathlib import Path

IMPORTER_VERSION = "rq2-m2-importer-1"
NATIVE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")   # mirrors tools/skill_manager_tool.py VALID_NAME_RE @bf0203a7
NATIVE_NAME_MAX = 64                                       # MAX_NAME_LENGTH @bf0203a7
NATIVE_DESC_LIMIT = 60                                     # SKILL_PROMPT_DESC_LIMIT @bf0203a7 (new-skill budget)
SOURCE_POOL_SHA256 = "58990cf8ed8e30899c738aca6f29c4c206005db9e50348e2336f1a8ea5ea292a"   # M0 manifest
SOURCE_POOL_HASH = "7fb4b72df6f197bd097e79ae346e5ad6498efc24ed6aa6b30c63408daf1196ba"
SOURCE_POOL_REL = ("inputs/rq1-complete-experiment-final/repo/artifacts/acquisition-closeout/"
                   "rq1-acquisition-240-final/final-skill-pool-50.json")
LIBRARIES_REL = "inputs/rq1-complete-experiment-final/repo/artifacts/evaluation-libraries/libraries-0030f89e76c6bc4c.json"


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def slug_for(skill_id: str) -> str:
    m = re.fullmatch(r"skill_([0-9a-f]{16})", skill_id)
    if not m:
        raise ValueError(f"unexpected skill_id format: {skill_id!r}")
    slug = f"rq1-{m.group(1)}"
    if not (NATIVE_NAME_RE.match(slug) and len(slug) <= NATIVE_NAME_MAX):
        raise ValueError(f"slug {slug!r} violates native name rules")
    return slug


def describe(title: str) -> tuple[str, dict]:
    """Native description from the original title. Deterministic word-boundary shortening if > limit."""
    if "\n" in title or "\r" in title:
        raise ValueError("title contains a newline")
    if len(title) <= NATIVE_DESC_LIMIT:
        return title, {"rule": "title_verbatim", "shortened": False}
    words, kept = title.split(" "), ""
    for w in words:
        cand = (kept + " " + w) if kept else w
        if len(cand) > NATIVE_DESC_LIMIT:
            break
        kept = cand
    short = kept if kept else title[:NATIVE_DESC_LIMIT]
    return short, {"rule": "word_boundary_cut" if kept else "hard_cut", "shortened": True,
                   "original_len": len(title), "dropped_suffix": title[len(short):]}


def frontmatter_bytes(slug: str, description: str) -> bytes:
    return ("---\n" f"name: {slug}\n" f"description: {json.dumps(description, ensure_ascii=False)}\n" "---\n").encode("utf-8")


def build_package(skill: dict) -> dict:
    """One source skill record -> {slug, skill_md bytes, mapping}. Raises on any integrity problem."""
    text, title, body = skill["text"], skill["title"], skill["body"]
    if sha256(text.encode("utf-8")) != skill["text_sha256"]:
        raise ValueError(f"{skill['skill_id']}: text_sha256 mismatch")
    if text != f"TITLE: {title}\nBODY: {body}":
        raise ValueError(f"{skill['skill_id']}: text != TITLE/BODY composition")
    if not body.strip():
        raise ValueError(f"{skill['skill_id']}: empty body")
    slug = slug_for(skill["skill_id"])
    desc, rule = describe(title)
    fm = frontmatter_bytes(slug, desc)
    body_b = body.encode("utf-8")
    md = fm + body_b
    assert md[len(fm):] == body_b
    return {"slug": slug, "skill_md": md, "mapping": {
        "slug": slug, "source_skill_id": skill["skill_id"], "pool_index": skill["pool_index"],
        "task_family": skill["task_family"], "source_task_id": skill["source_task_id"],
        "source_run_key": skill.get("source_run_key"), "source_attempt_id": skill.get("source_attempt_id"),
        "source_created_at": skill["created_at"], "original_title": title,
        "original_text_sha256": skill["text_sha256"], "original_body_sha256": sha256(body_b),
        "original_body_chars": len(body), "description": desc, "description_transform": rule,
        "added_prefix_bytes": len(fm), "added_prefix_sha256": sha256(fm), "added_suffix_bytes": 0,
        "skill_md_sha256": sha256(md), "skill_md_bytes": len(md),
        "historical_provenance": {"origin": "rq1-custom-acquisition-loop",
                                  "generation_protocol": skill["provenance"].get("generation_protocol"),
                                  "model": skill["provenance"].get("model"),
                                  "natively_generated_by_hermes": False},
    }}


def load_pool(ws: Path) -> tuple[list[dict], dict]:
    raw = (ws / SOURCE_POOL_REL).read_bytes()
    if sha256(raw) != SOURCE_POOL_SHA256:
        raise ValueError("source pool file hash differs from the M0-verified hash")
    pool = json.loads(raw.decode("utf-8"))
    if pool["pool_hash"] != SOURCE_POOL_HASH or pool["pool_size"] != 50:
        raise ValueError("pool_hash / pool_size mismatch")
    skills = [e["skill"] for e in sorted(pool["entries"], key=lambda e: e["pool_index"])]
    extra = {e["skill"]["skill_id"]: {"family_chronological_rank": e["family_chronological_rank"],
                                       "origin": e["origin"], "logical_acquisition_index": e["logical_acquisition_index"]}
             for e in pool["entries"]}
    return skills, extra


def build_all(ws: Path) -> tuple[list[dict], dict]:
    skills, extra = load_pool(ws)
    libs = json.loads((ws / LIBRARIES_REL).read_text(encoding="utf-8"))["libraries"]
    membership = {n: {(i["skill_id"] if isinstance(i, dict) else i) for i in (v.get("skills", v) if isinstance(v, dict) else v)}
                  for n, v in libs.items()}
    pkgs = [build_package(s) for s in skills]
    slugs = [p["slug"] for p in pkgs]
    if len(set(slugs)) != len(slugs):
        raise ValueError("duplicate slugs")
    title_count: dict[str, int] = {}
    for p in pkgs:
        title_count[p["mapping"]["original_title"]] = title_count.get(p["mapping"]["original_title"], 0) + 1
    for p in pkgs:
        m = p["mapping"]
        m.update(extra[m["source_skill_id"]])
        m["rq1_library_membership"] = sorted(n for n in ("Core-6", "Accum-12", "Accum-18") if m["source_skill_id"] in membership.get(n, set()))
        m["duplicate_title_group_size"] = title_count[m["original_title"]]
    return pkgs, {"skills": len(pkgs), "unique_slugs": len(set(slugs)),
                  "duplicate_title_groups": {t: c for t, c in sorted(title_count.items()) if c > 1}}


def write_library(pkgs: list[dict], out: Path, pace_every: int = 10, pause_s: float = 0.5) -> None:
    """Write packages sequentially and paced (low disk pressure). Refuses an existing output dir."""
    if out.exists():
        raise FileExistsError(f"refusing to overwrite {out}")
    (out / "skills").mkdir(parents=True)
    for i, p in enumerate(pkgs, 1):
        d = out / "skills" / p["slug"]
        d.mkdir()
        with open(d / "SKILL.md", "xb") as f:
            f.write(p["skill_md"])
        if i % pace_every == 0:
            time.sleep(pause_s)


def library_digest(pkgs: list[dict]) -> str:
    """Order-independent digest of the whole package set: sha256 over sorted 'slug\\tsha256' lines."""
    return sha256("".join(f"{p['slug']}\t{sha256(p['skill_md'])}\n" for p in sorted(pkgs, key=lambda p: p["slug"])).encode())


if __name__ == "__main__":   # python -E importer.py <rq2-workspace> <out-dir>
    ws, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    out.relative_to(ws)
    pkgs, stats = build_all(ws)
    again, _ = build_all(ws)                     # determinism: a second in-memory build must be byte-identical
    if [p["skill_md"] for p in pkgs] != [p["skill_md"] for p in again]:
        raise SystemExit("NON-DETERMINISTIC BUILD")
    write_library(pkgs, out)
    for p in pkgs:                               # read-back verification
        if (out / "skills" / p["slug"] / "SKILL.md").read_bytes() != p["skill_md"]:
            raise SystemExit(f"read-back mismatch: {p['slug']}")
    print(json.dumps({"written": len(pkgs), "library_digest": library_digest(pkgs), **stats}))
