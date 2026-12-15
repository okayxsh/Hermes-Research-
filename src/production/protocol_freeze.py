"""Mandatory protocol-freeze enforcement for CONFIRMATORY execution (M7E release hardening).

Confirmatory = any execution of an experiment designated `experimental`: base states, valuation, activity streams,
NATIVE and RANDOM-k state generation, held-out evaluation and the statistical-analysis export. Every one of those entry
points (experiment.controller_e.ExperimentE) and every runner or backend that can reach a real model
(production.eval_runner_e, production.live_streams, production.stage_backend) refuses, fail closed, unless the freeze
below verifies at that moment. No freeze is needed for:
  * synthetic-validation experiments and synthetic tests;
  * the M6 pilot (src/pilot and scripts/pilot never import this module);
  * environment discovery, `deps`, `verify`, `workers` and the per-worker preflight.
A9 is NOT part of the freeze. It stays specific to held-out access (production.heldout).

What is verified, from disk, at every entry point:
  R  register   the approvals register is well formed. Every entry has id, area, approver, a real YYYY-MM-DD date and a
                decision, none of them a placeholder, and ids are unique
  S  rules      protocol/RQ2_PRESPECIFIED_RULES.md (the prespecified adaptive rules) exists, is non-empty and has no
                TODO/TBD/PLACEHOLDER marker. It is a protocol file, so its bytes are inside the freeze hash
  C  config     recorded approvals name the CURRENT experiment, valuation, held-out, stream, library-state and analysis
                configuration hashes, each as an exact 64-hex token (a substring of a longer hex string does not count)
  P  pilot      the deployment record names a finished, valid M6 university pilot (production.heldout.pilot_errors)
  F  freeze     production.heldout.freeze_manifest() is RECOMPUTED. It covers:
                  - protocol files, including the rules;
                  - the experiment, stage and worker configurations;
                  - packages M7A..M7E;
                  - the pilot identity, run and config;
                  - the task files and the stream pool;
                  - the model digest and context, the Hermes commit and the data identities;
                  - R and D.
                A STANDING protocol-freeze approval for this experiment must name the result: its decision names the
                experiment_id and the freeze hash as exact tokens. An approval that is superseded (another approval names
                its id) does not count. Neither does one that is outdated, i.e. another approval for the same experiment,
                dated the same day or later and not superseded, names a different freeze hash. Stale and contradictory
                registers therefore refuse
Verification issues an in-process FreezeVerification (the same pattern as the held-out authorisation). Runners and
backends require it. Its attestation (experiment, freeze hash, approval id, canonical approval hash) is stamped into:
  * every confirmatory stage directory (FREEZE.json);
  * the eval and stream bindings;
  * every committed evaluation record.
Outputs produced outside this path, under another freeze, or under an approval that was later edited or removed are
therefore never counted (stage status `unfrozen`).

NOT claimed: approvals are NOT cryptographically authenticated. Whoever can write manifests/RQ2_APPROVALS.json can add an
entry. The guarantees are:
  * binding: an approval covers only the exact hashes it names;
  * invalidation: any change to a frozen input, or to a stamped approval, voids it;
  * refusal: malformed, contradictory or stale registers fail closed.
The in-process token stops accidental bypass by ordinary callers; it is not a defence against code that has been
deliberately altered inside the same process.
"""
from __future__ import annotations

import datetime as _dt
import json, re
from dataclasses import dataclass
from pathlib import Path

from corpus.state_manifest import canonical_bytes, sha256_bytes
from experiment.controller import ExperimentError
from production import heldout as HO

FREEZE_AREA = HO.FREEZE_AREA
RULES_FILE = "protocol/RQ2_PRESPECIFIED_RULES.md"
REGISTER = "manifests/RQ2_APPROVALS.json"
STAMP = "FREEZE.json"
FIELDS = ("id", "area", "approver", "date", "decision")
_HEX64 = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{64}(?![0-9a-fA-F])")
_RULES_MARKER = re.compile(r"\b(TODO|TBD|PLACEHOLDER)\b", re.I)
_ISSUED: dict = {}


class FreezeRefused(ExperimentError):
    """Confirmatory execution refused: the protocol freeze does not verify."""


# ------------------------------------------------------------------ register (data only; never executed)
def hex_tokens(text) -> set:
    return {m.group(0).lower() for m in _HEX64.finditer(str(text or ""))}


def names_hash(text, sha) -> bool:
    return bool(sha) and str(sha).lower() in hex_tokens(text)


def names_token(text, token) -> bool:
    return bool(token) and re.search(rf"(?<![A-Za-z0-9_-]){re.escape(str(token))}(?![A-Za-z0-9_-])", str(text or "")) is not None


def _valid_date(s) -> bool:
    if not (isinstance(s, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", s)):
        return False
    try:
        _dt.date.fromisoformat(s)
        return True
    except ValueError:
        return False


def _field_ok(v) -> bool:
    return isinstance(v, str) and bool(v.strip()) and "<" not in v and "TODO" not in v.upper()


def well_formed(a) -> bool:
    return isinstance(a, dict) and all(_field_ok(a.get(k)) for k in FIELDS) and _valid_date(a["date"])


def approval_sha256(a: dict) -> str:
    return sha256_bytes(canonical_bytes(a))


def register_errors(reg) -> list:
    if not isinstance(reg, dict):
        return ["the approvals register is not a JSON object"]
    apps = reg.get("approvals")
    if not isinstance(apps, list):
        return ["the approvals register has no 'approvals' list"]
    errs, ids = [], {}
    for i, a in enumerate(apps):
        if not isinstance(a, dict):
            errs.append(f"approval #{i + 1} is not an object")
            continue
        label = f"approval {a.get('id') if _field_ok(a.get('id')) else '#' + str(i + 1)} (area {a.get('area')!r})"
        bad = [k for k in FIELDS if not _field_ok(a.get(k))]
        if bad:
            errs.append(f"{label}: {', '.join(bad)} missing, not text, or a placeholder")
        elif not _valid_date(a["date"]):
            errs.append(f"{label}: date {a['date']!r} is not a real YYYY-MM-DD date")
        if isinstance(a.get("id"), str):
            ids[a["id"]] = ids.get(a["id"], 0) + 1
    errs += [f"approval id {k} appears {n} times (contradictory register)" for k, n in sorted(ids.items()) if n > 1]
    return errs


def read_register(ws) -> tuple:
    """(register, errors) read STRICTLY from manifests/RQ2_APPROVALS.json. A missing or malformed file is reported here.
    The M7C load_register() silently returns an empty register in that case, which also refuses, but without a reason."""
    p = Path(ws) / REGISTER
    try:
        reg = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"approvals": []}, [f"{REGISTER} is missing"]
    except (OSError, ValueError) as e:
        return {"approvals": []}, [f"{REGISTER} is unreadable or not valid JSON ({type(e).__name__})"]
    errs = register_errors(reg)
    safe = reg if isinstance(reg, dict) and isinstance(reg.get("approvals"), list) else {"approvals": []}
    return safe, errs


def approved(register, area, sha) -> list:
    """Well-formed approvals of `area` whose decision names `sha` as an exact 64-hex token."""
    return [a for a in (register or {}).get("approvals", []) if well_formed(a) and a["area"] == area
            and names_hash(a["decision"], sha)]


def freeze_approval(register, experiment_id, freeze_sha256) -> tuple:
    """(errors, approval): the standing protocol-freeze approval of ONE experiment for ONE freeze hash."""
    fz = [a for a in (register or {}).get("approvals", []) if well_formed(a) and a["area"] == FREEZE_AREA
          and names_token(a["decision"], experiment_id)]
    named = [a for a in fz if names_hash(a["decision"], freeze_sha256)]
    if not named:
        loose = approved(register, FREEZE_AREA, freeze_sha256)
        why = (" (an approval names the hash but not the experiment id, so it is not bound to this experiment)" if loose
               else " (not frozen, or a frozen input changed after the freeze)")
        return [f"no recorded protocol-freeze approval names experiment {experiment_id} and the current freeze hash "
                f"{str(freeze_sha256)[:12]}…{why}"], None
    superseded = {a["id"] for a in fz for b in fz if b is not a and names_token(b["decision"], a["id"])}
    live = [a for a in named if a["id"] not in superseded]
    if not live:
        return [f"the protocol-freeze approval(s) naming the current freeze hash ({', '.join(a['id'] for a in named)}) "
                "were superseded by a later approval"], None
    first = min(live, key=lambda a: (a["date"], a["id"]))
    rivals = [b for b in fz if b["id"] not in superseded and not names_hash(b["decision"], freeze_sha256)
              and b["date"] >= first["date"]]
    if rivals:
        return [f"stale or contradictory protocol freeze: approval(s) {', '.join(b['id'] for b in rivals)} for experiment "
                f"{experiment_id}, dated on or after {first['date']}, name a different freeze hash and are not superseded"], None
    return [], first


# ------------------------------------------------------------------ verification
def rules_errors(ws) -> list:
    p = Path(ws) / RULES_FILE
    if not p.is_file():
        return [f"{RULES_FILE} (the prespecified adaptive rules) does not exist: the protocol cannot be frozen without it"]
    t = p.read_text(encoding="utf-8", errors="replace")
    if not t.strip():
        return [f"{RULES_FILE} is empty"]
    if _RULES_MARKER.search(t):
        return [f"{RULES_FILE} still contains a TODO/TBD/PLACEHOLDER marker"]
    return []


def config_errors(ex) -> list:
    need = [("experiment-config", "experiment", ex.cfg.sha256),
            ("evaluation-config", "valuation", ex.vcfg.config_sha256),
            ("evaluation-config", "held-out", ex.hcfg.config_sha256),
            ("stream-config", "stream", ex.stream_cfg.config_sha256),
            ("library-state-config", "library-state", ex.scfg.raw_sha256),
            ("analysis-config", "analysis", ex.analysis_config_sha256())]
    return [f"no recorded {area} approval names the current {what} configuration hash {str(sha or '(none)')[:12]}… "
            "as an exact token" for area, what, sha in need if not (sha and approved(ex.register, area, sha))]


def freeze_errors(ex, deploy, *, digest=None) -> tuple:
    """(errors, context). Pure checks over files and the register; issues nothing and opens nothing."""
    if ex.cfg.designation != "experimental":
        return [], {"required": False}
    if not isinstance(deploy, dict):
        return ["confirmatory execution needs the deployment record (--deploy): the protocol freeze is recomputed from it"], \
            {"required": True}
    errs = [f"register: {e}" for e in register_errors(ex.register)]
    errs += rules_errors(ex.ws)
    try:
        errs += config_errors(ex)
        frozen_digest = (deploy.get("model") or {}).get("approved_digest")
        errs += [f"M6 pilot: {e}" for e in HO.pilot_errors(ex.ws, deploy.get("pilot") or {}, frozen_digest)]
        fm = HO.freeze_manifest(ex, deploy)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        return errs + [f"the freeze manifest could not be computed: {type(e).__name__}: {str(e)[:160]}"], {"required": True}
    ferr, appr = freeze_approval(ex.register, ex.cfg.id, fm["freeze_sha256"])
    errs += ferr
    if digest is not None and digest != frozen_digest:
        errs.append("the worker's approved digest differs from the frozen model digest")
    ctx = {"required": True, "freeze_sha256": fm["freeze_sha256"], "approval_id": appr["id"] if appr else None,
           "model_digest": frozen_digest}
    if not errs:
        ctx["approval"] = appr
    return errs, ctx


@dataclass(frozen=True)
class FreezeVerification:
    experiment_id: str
    freeze_sha256: str
    approval_id: str
    approval_sha256: str
    approval_date: str
    model_digest: str
    eval_config_sha256: tuple
    stream_config_sha256: str
    ws: str

    @property
    def attestation(self) -> dict:
        return {"schema": "rq2-freeze-attestation-v1", "experiment_id": self.experiment_id,
                "freeze_sha256": self.freeze_sha256, "approval_id": self.approval_id,
                "approval_sha256": self.approval_sha256, "approval_date": self.approval_date}


def require(ex, deploy, *, digest=None):
    """FreezeVerification for a confirmatory experiment (raises FreezeRefused); None for synthetic-validation."""
    errs, ctx = freeze_errors(ex, deploy, digest=digest)
    if errs:
        raise FreezeRefused(f"confirmatory execution refused: the protocol freeze does not verify ({len(errs)}): {errs[:5]}")
    if not ctx["required"]:
        return None
    a = ctx["approval"]
    v = FreezeVerification(ex.cfg.id, ctx["freeze_sha256"], a["id"], approval_sha256(a), a["date"], ctx["model_digest"],
                           (ex.vcfg.config_sha256, ex.hcfg.config_sha256), ex.stream_cfg.config_sha256, str(ex.ws))
    _ISSUED[id(v)] = v
    return v


def issued(v) -> bool:
    return isinstance(v, FreezeVerification) and _ISSUED.get(id(v)) is v


def runner_errors(v, *, eval_config_sha256=None, stream_config_sha256=None) -> list:
    if not issued(v):
        return ["no protocol-freeze verification issued by production.protocol_freeze.require() in this process: "
                "confirmatory execution refused"]
    if eval_config_sha256 is not None and eval_config_sha256 not in v.eval_config_sha256:
        return ["the protocol freeze was verified for a different evaluation configuration"]
    if stream_config_sha256 is not None and stream_config_sha256 != v.stream_config_sha256:
        return ["the protocol freeze was verified for a different stream configuration"]
    return []


def backend_errors(v, digest) -> list:
    errs = runner_errors(v)
    if not errs and v.model_digest != digest:
        errs.append("this worker's approved model digest differs from the frozen model digest")
    return errs


# ------------------------------------------------------------------ stamps (deploy-free checks for status)
def stamp_errors(stamp, register, experiment_id) -> list:
    if stamp is None:
        return ["no protocol-freeze stamp: produced outside the freeze-enforced M7E controller, or before the freeze"]
    if not isinstance(stamp, dict) or stamp.get("experiment_id") != experiment_id or not stamp.get("freeze_sha256"):
        return ["the protocol-freeze stamp is malformed or belongs to another experiment"]
    a = next((x for x in (register or {}).get("approvals", []) if isinstance(x, dict) and x.get("id") == stamp.get("approval_id")), None)
    if a is None:
        return [f"the stamped protocol-freeze approval {stamp.get('approval_id')} is no longer in the register"]
    if approval_sha256(a) != stamp.get("approval_sha256"):
        return [f"the stamped protocol-freeze approval {stamp.get('approval_id')} was edited after this stage ran under it"]
    ferr, cur = freeze_approval(register, experiment_id, stamp["freeze_sha256"])
    if ferr or cur["id"] != stamp["approval_id"]:
        return [f"the freeze this stage ran under is no longer the standing freeze: {(ferr or ['superseded'])[0]}"]
    return []


def record_errors(records, attestation) -> list:
    bad = [r.get("unit_id") for r in records if (r.get("provenance") or {}).get("protocol_freeze") != attestation]
    return ([f"{len(bad)} committed result(s) were not produced under the current protocol freeze (e.g. {bad[0]})"]
            if bad else [])
