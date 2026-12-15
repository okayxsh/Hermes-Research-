"""M5S: is the BLANKED placebo valid under Hermes 0.22.5's NATIVE skill format? (genuine Hermes from the commit zip;
no model, no network, no agent conversation). Compares FULL, BLANKED and EMPTY homes built from the M2 library:
  1. native skill index (agent.prompt_builder.build_skills_system_prompt) FULL vs BLANKED vs EMPTY;
  2. native skill_view handler (tools.skills_tool._skill_view_with_bump) on every skill: success, returned fields,
     content (frontmatter vs body), warnings logged, and the usage telemetry it writes.
Disposable homes go to runtime/m5s-blanked-check/ (git-ignored); only the summary is written under results/.
Usage (Idle priority, 2 CPUs): python -E scripts/m5s/blanked_check.py <results-out-dir>"""
import hashlib, json, logging, os, shutil, socket, sys, time
from datetime import datetime, timezone
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
COMMIT = "bf0203a794a07aac3ff764972ab9087baa4e4f4e"
SRC = str(WS / ".cache" / "hermes-bf0203a7.zip" / f"hermes-agent-{COMMIT}")
DEPS = str(WS / ".deps" / "py314-h0225")
LIB = WS / "library" / "rq1-native-v1" / "skills"
RT = WS / "runtime" / "m5s-blanked-check"

out = Path(sys.argv[1]).resolve()
out.relative_to(WS)
if out.exists():
    sys.exit(f"REFUSING: {out} exists")
NET = []


def _blocked(*a, **k):
    NET.append(repr(a[1:2])[:100])
    raise OSError("M5S blanked check: network blocked")


socket.socket.connect = _blocked
socket.create_connection = _blocked
sys.dont_write_bytecode = True
sys.path[:0] = [str(WS / "src")]
from corpus.blanked import blank_skill_md, split_skill_md, PLACEBO_SENTENCE  # noqa: E402

if RT.exists():
    RT.resolve().relative_to((WS / "runtime").resolve())
    shutil.rmtree(RT)
user = RT / "user"
user.mkdir(parents=True)
CONFIG = ("curator:\n  enabled: false\n  consolidate: false\nskills:\n  creation_nudge_interval: 0\n"
          "agent:\n  environment_probe: false\ntools:\n  tool_search:\n    enabled: \"off\"\n")
slugs = sorted(p.name for p in LIB.iterdir() if p.is_dir())
homes = {}
for cond in ("full", "blanked", "empty"):
    h = RT / cond
    (h / "skills").mkdir(parents=True)
    (h / "config.yaml").write_text(CONFIG, encoding="utf-8")
    if cond != "empty":
        for i, s in enumerate(slugs, 1):
            txt = (LIB / s / "SKILL.md").read_text(encoding="utf-8")
            (h / "skills" / s).mkdir()
            (h / "skills" / s / "SKILL.md").write_text(txt if cond == "full" else blank_skill_md(txt), encoding="utf-8")
            if i % 10 == 0:
                time.sleep(0.3)                                    # laptop: throttle small-file writes
    homes[cond] = h
os.environ.update({"HERMES_HOME": str(homes["full"]), "HOME": str(user), "USERPROFILE": str(user)})
for k in list(os.environ):
    if k.endswith("_API_KEY") or k.endswith("_TOKEN") or k.endswith("_BASE_URL") or k == "OLLAMA_HOST":
        del os.environ[k]
sys.path[:0] = [SRC, DEPS]

warnings = []


class Cap(logging.Handler):
    def emit(self, rec):
        if rec.levelno >= logging.WARNING:
            warnings.append({"cond": CUR[0], "logger": rec.name, "msg": rec.getMessage()[:200]})


CUR = ["setup"]
logging.getLogger().addHandler(Cap())
from hermes_constants import set_hermes_home_override, reset_hermes_home_override  # noqa: E402
from agent.prompt_builder import build_skills_system_prompt  # noqa: E402
import tools.skills_tool as ST  # noqa: E402

res = {}
for cond, h in homes.items():
    CUR[0] = cond
    tok = set_hermes_home_override(str(h))
    try:
        prompt = build_skills_system_prompt(skills_dir_override=h / "skills")
        views = {}
        for s in (slugs if cond != "empty" else slugs[:3]):
            try:
                views[s] = json.loads(ST._skill_view_with_bump({"name": s}))
            except Exception as e:  # noqa: BLE001
                views[s] = {"exception": f"{type(e).__name__}: {e}"}
        usage_p = h / "skills" / ".usage.json"
        usage = json.loads(usage_p.read_text(encoding="utf-8")) if usage_p.exists() else {}
    finally:
        reset_hermes_home_override(tok)
    res[cond] = {"prompt": prompt, "views": views, "usage": usage}

full, blk, emp = res["full"], res["blanked"], res["empty"]
fv, bv = full["views"], blk["views"]
field_diffs = sorted({k for s in slugs for k in set(fv[s]) | set(bv[s]) if k != "content" and fv[s].get(k) != bv[s].get(k)})
content_ok, fm_identical, body_chars = [], [], []
for s in slugs:
    fc, bc = str(fv[s].get("content", "")), str(bv[s].get("content", ""))
    try:
        ffm, fb = split_skill_md(fc)
        bfm, bb = split_skill_md(bc)
        fm_identical.append(ffm == bfm)
        content_ok.append(PLACEBO_SENTENCE.split()[0] in bb and fb != bb)
        body_chars.append((len(fb.strip()), len(bb.strip()), len(fb.split()), len(bb.split())))
    except ValueError:
        fm_identical.append(False)
        content_ok.append(False)
tele = {k: all((full["usage"].get(s) or {}).get(k) == (blk["usage"].get(s) or {}).get(k) for s in slugs)
        for k in ("view_count", "use_count")}
summary = {
    "schema": "rq2-m5s-blanked-check-v1", "hermes_commit": COMMIT, "python": sys.version.split()[0],
    "data_class": "engineering check of the native skill format (no model, no task outcome)",
    "skills": len(slugs), "placebo_sentence": PLACEBO_SENTENCE,
    "index_full_vs_blanked_byte_identical": full["prompt"] == blk["prompt"],
    "index_sha256": {c: hashlib.sha256(r["prompt"].encode()).hexdigest() for c, r in res.items()},
    "index_chars": {c: len(r["prompt"]) for c, r in res.items()},
    "empty_index_is_empty_string": emp["prompt"] == "",
    "full_index_contains_must_load_instruction": "you MUST load it with skill_view" in full["prompt"],
    "full_index_contains_patch_instruction": "skill_manage(action='patch')" in full["prompt"],
    "skill_view_success": {c: sum(1 for v in r["views"].values() if v.get("success") is True) for c, r in res.items()},
    "skill_view_errors_empty_home": {s: (v.get("error") or v.get("exception")) for s, v in emp["views"].items()},
    "returned_fields_differing_besides_content": field_diffs,
    "frontmatter_identical_in_viewed_content": all(fm_identical),
    "body_replaced_by_placebo": all(content_ok),
    "body_chars_words": {"full_total_chars": sum(x[0] for x in body_chars), "blanked_total_chars": sum(x[1] for x in body_chars),
                         "max_abs_char_diff": max(abs(x[0] - x[1]) for x in body_chars),
                         "full_total_words": sum(x[2] for x in body_chars), "blanked_total_words": sum(x[3] for x in body_chars)},
    "telemetry_equal_after_one_view_each": tele,
    "warnings_logged": {c: sum(1 for w in warnings if w["cond"] == c) for c in res},
    "warning_samples": warnings[:6], "network_attempts": NET,
    "finished_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
out.mkdir(parents=True)
(out / "summary.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
print(json.dumps({k: summary[k] for k in ("index_full_vs_blanked_byte_identical", "empty_index_is_empty_string",
                                          "skill_view_success", "returned_fields_differing_besides_content",
                                          "frontmatter_identical_in_viewed_content", "body_replaced_by_placebo",
                                          "telemetry_equal_after_one_view_each", "body_chars_words", "index_chars",
                                          "warnings_logged", "network_attempts")}, indent=1))
