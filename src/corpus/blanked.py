"""BLANKED content placebo for RQ2 skills (M5S; PROPOSED control, not approved).

Keeps the native discovery interface byte-identical (the YAML frontmatter, i.e. name + description, is copied verbatim),
and replaces only the procedural body with a fixed, non-procedural placebo sentence repeated to approximately the
original body length (word boundary). Length is matched in characters, not tokens (no Gemma tokenizer is available
offline); residual token differences are measured, not assumed away.
"""
from __future__ import annotations

PLACEBO_SENTENCE = "This skill entry intentionally contains no procedural guidance."


def split_skill_md(text: str):
    """-> (frontmatter_block_including_delimiters, body). Raises if the file has no YAML frontmatter."""
    if not text.startswith("---\n"):
        raise ValueError("SKILL.md has no leading YAML frontmatter")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise ValueError("SKILL.md frontmatter is not terminated")
    cut = end + len("\n---\n")
    return text[:cut], text[cut:]


def placebo_body(original_body: str) -> str:
    core = original_body.rstrip("\n")
    trail = original_body[len(core):]
    target = max(len(core), len(PLACEBO_SENTENCE))
    words, out = PLACEBO_SENTENCE.split(), []
    i = 0
    while True:
        w = words[i % len(words)]
        cand = (" ".join(out + [w]))
        if len(cand) > target and out:
            break
        out.append(w)
        i += 1
    text = " ".join(out)
    if not text.endswith("."):
        text = text.rstrip(".,;:") + "."
    return text + trail


def blank_skill_md(text: str) -> str:
    fm, body = split_skill_md(text)
    return fm + placebo_body(body)
