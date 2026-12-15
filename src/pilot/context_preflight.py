"""M5R context / GPU / model-identity preflight (university only; prepared and tested offline, NOT executed).

Run inside G2 after the probes; G4/G6/G7 refuse to start unless G2 recorded a PASS preflight, and they re-check the
loaded model (/api/ps) immediately before starting. Nothing here estimates memory: every value is MEASURED from the
running server (/api/ps), nvidia-smi, or the long-context sentinel's own usage counts.

Long-context sentinel (bounded, 2 requests): a calibration request measures tokens per filler word; the main request
places a code at the very START of a ~target-token prompt (default 48,000: above 32,768, below 65,536 minus output) and
asks for it at the END. Truncation shows as usage.prompt_tokens far below plan (primary) and a lost code (diagnostic).
"""
from __future__ import annotations

import re, time

FILLER = ("river stone lantern copper meadow signal harbor quiet amber violet orbit candle maple delta "
          "granite willow ember falcon pebble summit").split()
SENTINEL_CODE = "QX-7391-LIME"


def build_prompt(n_words: int, code: str = SENTINEL_CODE) -> str:
    body = " ".join(FILLER[i % len(FILLER)] for i in range(n_words))
    return (f"SENTINEL CODE: {code}. Remember it.\n{body}\n"
            "Question: what was the SENTINEL CODE given at the very start? Reply with the code only.")


def run_sentinel(post_json, base_url: str, model: str, *, target_tokens: int = 48_000, seed=None, num_ctx: int = 65_536,
                 timeout: int = 900) -> dict:
    """post_json(url, payload, timeout) -> dict. Two bounded calls; never streams; max_tokens 32."""
    if not (32_768 < target_tokens <= num_ctx - 2048):
        return {"error": f"target_tokens {target_tokens} must exceed 32,768 and leave 2,048 tokens of headroom"}
    url = base_url.rstrip("/") + "/chat/completions"
    base = {"model": model, "temperature": 0.0, "max_tokens": 32, "stream": False, **({"seed": seed} if seed is not None else {})}
    cal_words = 2000
    t0 = time.time()
    cal = post_json(url, {**base, "messages": [{"role": "user", "content": build_prompt(cal_words)}]}, timeout)
    cal_tokens = ((cal or {}).get("usage") or {}).get("prompt_tokens")
    if not isinstance(cal_tokens, int) or cal_tokens <= 0:
        return {"error": "calibration response has no usage.prompt_tokens", "calibration": cal}
    per_word = cal_tokens / cal_words
    n_words = int(target_tokens / per_word)
    planned = int(n_words * per_word)
    res = post_json(url, {**base, "messages": [{"role": "user", "content": build_prompt(n_words)}]}, timeout)
    ch = ((res or {}).get("choices") or [{}])[0]
    text = str((ch.get("message") or {}).get("content") or "")
    return {"calibration_prompt_tokens": cal_tokens, "tokens_per_word": round(per_word, 4), "words": n_words,
            "planned_prompt_tokens": planned, "prompt_tokens": ((res or {}).get("usage") or {}).get("prompt_tokens"),
            "completion_tokens": ((res or {}).get("usage") or {}).get("completion_tokens"),
            "finish_reason": ch.get("finish_reason"), "answer": text[:80],
            "code_recalled": bool(re.search(re.escape(SENTINEL_CODE), text)),
            "reasoning_present": bool((ch.get("message") or {}).get("reasoning_content") or (ch.get("message") or {}).get("reasoning")),
            "wall_seconds": round(time.time() - t0, 2)}


def ps_entry(ps: dict, model: str):
    for m in (ps or {}).get("models", []):
        if m.get("name") == model or m.get("model") == model:
            return m
    return None


def evaluate(*, ps: dict, model: str, approved_digest: str, num_ctx: int, sentinel: dict, measured: dict,
             evidence: dict, probe_calls: list, min_ctx: int = 64_000) -> dict:
    e = ps_entry(ps, model) or {}
    ctx, size, vram = e.get("context_length"), e.get("size"), e.get("size_vram")
    gpu_uuid = (evidence or {}).get("rq2_gpu", {}).get("uuid")
    gpus = {g.get("uuid"): g for g in (measured or {}).get("gpus") or []}
    planned, got = (sentinel or {}).get("planned_prompt_tokens"), (sentinel or {}).get("prompt_tokens")
    checks = {
        "model_loaded_on_rq2_server": bool(e),
        "served_context_at_least_hermes_floor": isinstance(ctx, int) and ctx >= min_ctx,
        "served_context_at_least_configured_num_ctx": isinstance(ctx, int) and ctx >= num_ctx,
        "model_fully_on_gpu_no_cpu_offload": isinstance(size, int) and isinstance(vram, int) and size > 0 and vram >= size,
        "loaded_digest_equals_approved": bool(approved_digest) and e.get("digest") == approved_digest,
        "sentinel_ran_without_error": bool(sentinel) and "error" not in sentinel,
        "sentinel_prompt_above_32k": isinstance(planned, int) and planned > 32_768,
        "sentinel_prompt_not_truncated": isinstance(got, int) and isinstance(planned, int) and got >= 0.9 * planned,
        "gpu_memory_measured_on_reserved_gpu": gpu_uuid in gpus and str(gpus[gpu_uuid].get("memory_used_mib", "")).strip() != "",
    }
    main = [c for c in probe_calls or [] if c.get("origin") == "main" and c.get("response")]
    recorded = {
        "served_context_length": ctx, "model_size_bytes": size, "model_size_vram_bytes": vram,
        "cpu_offload_fraction": (round(1 - vram / size, 4) if isinstance(size, int) and isinstance(vram, int) and size else None),
        "loaded_digest": e.get("digest"), "gpu": gpus.get(gpu_uuid),
        "sentinel": sentinel,
        "probe_finish_reason_length": sum(1 for c in main if c["response"].get("finish_reason") == "length"),
        "probe_replies_with_reasoning": sum(1 for c in main if c["response"].get("reasoning_present")),
        "probe_reasoning_chars_max": max([c["response"].get("reasoning_chars") or 0 for c in main] or [0]),
        "probe_malformed_tool_calls": sum(1 for c in main for v in (c.get("classification") or [])
                                          if v["class"] == "malformed_arguments_json"),
        "note": "sentinel code recall and reasoning presence are diagnostics, not pass criteria",
    }
    return {"verdict": "PASS" if all(checks.values()) else "FAIL", "checks": checks, "recorded": recorded}


def recheck_loaded(ps: dict, model: str, approved_digest: str, num_ctx: int) -> list:
    """Cheap re-check right before every live-episode gate (server restarts / reconfiguration are caught)."""
    e = ps_entry(ps, model)
    if not e:
        return ["model is not loaded on the RQ2 server (load it via G2 first; the pilot never loads models itself)"]
    errs = []
    if not isinstance(e.get("context_length"), int) or e["context_length"] < num_ctx:
        errs.append(f"served context {e.get('context_length')} < configured {num_ctx}")
    if not (isinstance(e.get("size"), int) and isinstance(e.get("size_vram"), int) and e["size_vram"] >= e["size"] > 0):
        errs.append("model not fully resident on GPU (CPU offload or unknown)")
    if e.get("digest") != approved_digest:
        errs.append("loaded model digest differs from the approved digest")
    return errs
