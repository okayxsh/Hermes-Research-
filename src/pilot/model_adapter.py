"""RQ2 pilot model adapter: the GENUINE Hermes 0.22.5 loop talks to an Ollama OpenAI-compatible endpoint through Hermes's
OWN provider path; this module only (1) supplies the endpoint configuration and (2) records every model call losslessly.

No custom agent loop and no Hermes source changes. Recording uses Hermes's documented client seams:
  agent.process_bootstrap.OpenAI   main conversation client (resolved at call time; M4A/M4B seam)
  agent.auxiliary_client.OpenAI    auxiliary clients (context compression, titles, ...) -> recorded as origin="auxiliary"
The recorder wraps whatever client the ORIGINAL factory builds: the real `openai` SDK at the university, a mock offline.

Facts this relies on were measured offline from genuine Hermes (results/m5p/probe-http-path/probe.json):
  * `model.streaming: false` -> non-streaming chat.completions calls on an http:// base_url;
  * Hermes sends model/messages/tools/max_tokens/timeout plus `request_overrides` (temperature, seed) and NO num_ctx;
  * `model.ollama_num_ctx` below 64,000 makes AIAgent construction fail (Hermes MINIMUM_CONTEXT_LENGTH).
"""
from __future__ import annotations

import hashlib, json, os, socket, time
from dataclasses import dataclass, field

from pilot.toolcall_gate import classify_reply

KILL_EXIT_CODE = 86            # G7: simulated hard kill (os._exit) after N main model calls
MIN_CONTEXT = 64_000           # Hermes 0.22.5 agent/model_metadata.py MINIMUM_CONTEXT_LENGTH


class PilotTransportError(RuntimeError):
    """Raised when the adapter's transport contract is violated (e.g. a streaming request arrives)."""


@dataclass
class EndpointConfig:
    """Real endpoint (kind="ollama") or offline mock (kind="mock"). Values are PROPOSED until approved (D2, A8)."""
    base_url: str
    model: str
    kind: str = "ollama"
    api_key: str = "ollama"                 # placeholder: Ollama ignores keys; never a real secret
    temperature: float = 0.0
    max_tokens: int = 2048
    num_ctx: int = 65_536                   # must be >= 64,000 under Hermes 0.22.5 (A8a, REQUIRES APPROVAL)
    seed: int | None = None
    extra_request_overrides: dict = field(default_factory=dict)   # e.g. an APPROVED thinking control (A8c)
    api_max_retries: int = 3
    auto_recovery_cycles: int = 0

    def validate(self) -> list:
        errs = []
        if self.kind not in ("ollama", "mock"):
            errs.append(f"unknown endpoint kind {self.kind!r}")
        if not self.base_url.startswith(("http://", "https://")):
            errs.append("base_url must be http(s)://.../v1")
        if self.num_ctx < MIN_CONTEXT:
            errs.append(f"num_ctx {self.num_ctx} < {MIN_CONTEXT}: Hermes 0.22.5 refuses to construct the agent")
        if self.api_max_retries < 1 or self.auto_recovery_cycles < 0:
            errs.append("retry budget must be bounded and >= 1 attempt")
        if self.temperature != 0.0:
            errs.append("temperature != 0 differs from the proposed configuration (D2)")
        return errs

    def request_overrides(self) -> dict:
        ov = {"temperature": self.temperature}
        if self.seed is not None:
            ov["seed"] = self.seed
        ov.update(self.extra_request_overrides)
        return ov

    def agent_kwargs(self, *, cwd: str, max_iterations: int, toolsets: list) -> dict:
        return dict(model=self.model, api_key=self.api_key, base_url=self.base_url, platform="cli",
                    max_iterations=max_iterations, quiet_mode=True, enabled_toolsets=list(toolsets),
                    skip_context_files=True, skip_memory=True, skip_background_review=True, cwd=cwd,
                    max_tokens=self.max_tokens, request_overrides=self.request_overrides())


def hermes_config_yaml(endpoint: EndpointConfig | None, plugins=("rq2-alfworld", "rq2-library-guard")) -> str:
    """config.yaml for the fixed pilot HERMES_HOME: the M4B keys (D11), the model/transport keys (A8) and the plugins
    (M5R: rq2-library-guard vetoes skill_manage)."""
    y = ("curator:\n  enabled: false\n  consolidate: false\n"
         "skills:\n  creation_nudge_interval: 0\n"
         "agent:\n  environment_probe: false\n")
    if endpoint is not None:
        y += f"  api_max_retries: {endpoint.api_max_retries}\n  auto_recovery_cycles: {endpoint.auto_recovery_cycles}\n"
    y += "tools:\n  tool_search:\n    enabled: \"off\"\n"
    if endpoint is not None:
        y += (f"model:\n  streaming: false\n  ollama_num_ctx: {endpoint.num_ctx}\n  context_length: {endpoint.num_ctx}\n")
    if isinstance(plugins, str):
        plugins = (plugins,)
    if plugins:
        y += "plugins:\n  enabled:\n" + "".join(f"  - {p}\n" for p in plugins)
    return y


class PilotEndpointRefused(RuntimeError):
    """A model client was requested for a base_url other than the approved endpoint (raised BEFORE any request)."""


def _same_base(a, b) -> bool:
    from pilot.isolation import IsolationRefused, parse_endpoint, same_server
    try:
        pa, pb = parse_endpoint(str(a)), parse_endpoint(str(b))
    except IsolationRefused:
        return False
    return pa["path"] == pb["path"] and same_server(pa, pb, resolver=lambda h: set(), local_addrs=set())


# ------------------------------------------------------------------ helpers
def _get(obj, key, default=None):
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str, ensure_ascii=False).encode("utf-8")).hexdigest()


def offered_schemas(tools_param) -> dict:
    """OpenAI `tools=[{"type":"function","function":{...}}]` -> {name: function-spec} for classify_reply."""
    out = {}
    for t in tools_param or []:
        fn = _get(t, "function") or {}
        name = _get(fn, "name")
        if name:
            out[name] = {"parameters": _get(fn, "parameters") or {}}
    return out


def classify_error(exc: BaseException) -> dict:
    """Model-call error taxonomy without importing the SDK: timeout | connection | server_error | client_error | other."""
    name = type(exc).__name__
    status = _get(exc, "status_code")
    if "Timeout" in name or isinstance(exc, TimeoutError):
        kind = "timeout"
    elif isinstance(status, int) and status >= 500:
        kind = "server_error"
    elif isinstance(status, int) and 400 <= status < 500:
        kind = "client_error"
    elif "Connection" in name or "Connect" in name or isinstance(exc, OSError):
        kind = "connection"
    else:
        kind = "other"
    return {"type": name, "kind": kind, "status_code": status if isinstance(status, int) else None,
            "message": str(exc)[:500]}


def _response_record(resp) -> dict:
    choices = _get(resp, "choices") or []
    ch = choices[0] if choices else None
    msg = _get(ch, "message") if ch is not None else None
    calls = []
    for tc in (_get(msg, "tool_calls") or []) if msg is not None else []:
        fn = _get(tc, "function") or {}
        calls.append({"id": _get(tc, "id"), "type": _get(tc, "type"), "name": _get(fn, "name"),
                      "arguments_raw": _get(fn, "arguments")})
    reasoning = (_get(msg, "reasoning_content") or _get(msg, "reasoning")) if msg is not None else None
    usage = _get(resp, "usage")
    return {"model": _get(resp, "model"), "choices": len(choices),
            "finish_reason": _get(ch, "finish_reason") if ch is not None else None,
            "content": _get(msg, "content") if msg is not None else None,
            "tool_calls": calls, "reasoning_present": bool(reasoning),
            "reasoning_chars": len(reasoning) if isinstance(reasoning, str) else 0,
            "usage": None if usage is None else {k: _get(usage, k) for k in
                                                  ("prompt_tokens", "completion_tokens", "total_tokens")}}


def _request_record(kw: dict, full_messages: bool) -> dict:
    msgs = kw.get("messages") or []
    last = msgs[-1] if msgs else {}
    rec = {"model": kw.get("model"), "stream": bool(kw.get("stream")),
           **{k: kw.get(k) for k in ("temperature", "top_p", "seed", "max_tokens", "max_completion_tokens", "timeout",
                                     "stop", "reasoning_effort", "tool_choice")},
           "extra_body": kw.get("extra_body"),
           "other_keys": sorted(k for k in kw if k not in {"model", "messages", "tools", "stream", "temperature", "top_p",
                                                           "seed", "max_tokens", "max_completion_tokens", "timeout",
                                                           "stop", "reasoning_effort", "tool_choice", "extra_body"}),
           "tools_offered": sorted(offered_schemas(kw.get("tools"))), "messages_count": len(msgs),
           "messages_sha256": _sha(msgs),
           "last_message": {"role": _get(last, "role"), "tool_call_id": _get(last, "tool_call_id"),
                            "content_prefix": str(_get(last, "content") or "")[:400]}}
    if full_messages:
        rec["messages"] = msgs
    return rec


# ------------------------------------------------------------------ recorder and proxies
class CallRecorder:
    """Records every chat.completions.create call made through wrapped clients (one process, one episode at a time)."""

    def __init__(self, *, kill_after_main_calls: int | None = None, full_messages_first_call: bool = True):
        self.calls: list = []
        self.constructions: list = []
        self.kill_after = kill_after_main_calls
        self.full_first = full_messages_first_call
        self.session_mark = 0

    def begin_session(self) -> int:
        self.session_mark = len(self.calls)
        return self.session_mark

    def wrap_factory(self, original_factory, origin: str, expected_base: str | None = None):
        def factory(*a, **kw):
            self.constructions.append({"origin": origin, "kwargs": sorted(kw),
                                       "base_url": str(kw.get("base_url", ""))[:200]})
            if expected_base is not None and not _same_base(kw.get("base_url"), expected_base):
                self.constructions[-1]["refused"] = True
                raise PilotEndpointRefused(f"{origin} client requested for {kw.get('base_url')!r}; only the approved "
                                           f"endpoint {expected_base!r} may be used")
            return RecordingClient(original_factory(*a, **kw), self, origin)
        return factory

    def record_call(self, origin: str, inner_create, kw: dict):
        main_calls = sum(1 for c in self.calls if c["origin"] == "main")
        rec = {"seq": len(self.calls), "origin": origin,
               "request": _request_record(kw, self.full_first and len(self.calls) == self.session_mark),
               "response": None, "error": None, "classification": None, "wall_start": time.time()}
        self.calls.append(rec)
        if kw.get("stream"):
            rec["error"] = {"type": "PilotTransportError", "kind": "contract", "status_code": None,
                            "message": "streaming request received; pilot requires model.streaming=false"}
            rec["wall_seconds"] = 0.0
            raise PilotTransportError(rec["error"]["message"])
        t0 = time.time()
        try:
            resp = inner_create(**kw)
        except BaseException as e:   # noqa: BLE001 - record, then let Hermes see the original exception
            rec["error"], rec["wall_seconds"] = classify_error(e), round(time.time() - t0, 3)
            raise
        rec["wall_seconds"] = round(time.time() - t0, 3)
        rec["response"] = _response_record(resp)
        choices = _get(resp, "choices") or []
        msg = _get(choices[0], "message") if choices else None
        rec["classification"] = classify_reply(msg or {}, offered_schemas(kw.get("tools")))
        if origin == "main" and self.kill_after is not None and main_calls + 1 >= self.kill_after:
            os._exit(KILL_EXIT_CODE)       # G7: hard kill mid-episode (no cleanup, like SIGKILL)
        return resp

    def session_calls(self) -> list:
        return self.calls[self.session_mark:]


class _Completions:
    def __init__(self, inner, recorder, origin):
        self._inner, self._recorder, self._origin = inner, recorder, origin

    def create(self, **kw):
        return self._recorder.record_call(self._origin, self._inner.create, kw)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _Chat:
    def __init__(self, inner, recorder, origin):
        self._inner = inner
        self.completions = _Completions(inner.completions, recorder, origin)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class RecordingClient:
    """Transparent proxy: only chat.completions.create is intercepted; everything else is delegated."""

    def __init__(self, inner, recorder: CallRecorder, origin: str):
        self._inner = inner
        self.chat = _Chat(inner.chat, recorder, origin)

    def __getattr__(self, name):
        return getattr(self._inner, name)


# ------------------------------------------------------------------ summaries and checks
def call_stats(calls: list) -> dict:
    main = [c for c in calls if c["origin"] == "main"]
    verdicts = [v for c in main if c["classification"] for v in c["classification"]]
    tool_v = [v for v in verdicts if v["class"] not in ("text_only", "empty")]
    classes = {}
    for v in verdicts:
        classes[v["class"]] = classes.get(v["class"], 0) + 1
    tokens = {"prompt": 0, "completion": 0}
    for c in main:
        u = (c.get("response") or {}).get("usage") or {}
        tokens["prompt"] += u.get("prompt_tokens") or 0
        tokens["completion"] += u.get("completion_tokens") or 0
    return {"main_calls": len(main), "auxiliary_calls": sum(1 for c in calls if c["origin"] == "auxiliary"),
            "model_errors": [c["error"] for c in main if c["error"]],
            "tool_calls_total": len(tool_v), "tool_calls_valid": sum(1 for v in tool_v if v["class"] == "valid_tool_call"),
            "reply_classes": classes, "finish_reasons": sorted({str((c.get("response") or {}).get("finish_reason"))
                                                                for c in main if c.get("response")}),
            "reasoning_replies": sum(1 for c in main if (c.get("response") or {}).get("reasoning_present")),
            "tokens": tokens}


def contract_check(calls: list, endpoint: EndpointConfig, expected_tools: list | None = None) -> dict:
    """Did Hermes send exactly the configured request? (violations are infrastructure/configuration problems)"""
    v = []
    for c in calls:
        if c["origin"] != "main":
            continue
        r, n = c["request"], c["seq"]
        if r["stream"]:
            v.append(f"call {n}: stream=True")
        if r["model"] != endpoint.model:
            v.append(f"call {n}: model {r['model']!r} != {endpoint.model!r}")
        if r["temperature"] != endpoint.temperature:
            v.append(f"call {n}: temperature {r['temperature']!r} != {endpoint.temperature!r}")
        if endpoint.max_tokens not in (r["max_tokens"], r["max_completion_tokens"]):
            v.append(f"call {n}: max_tokens {r['max_tokens']!r}/{r['max_completion_tokens']!r} != {endpoint.max_tokens}")
        if endpoint.seed is not None and r["seed"] != endpoint.seed:
            v.append(f"call {n}: seed {r['seed']!r} != {endpoint.seed!r}")
        if expected_tools is not None and r["tools_offered"] != sorted(expected_tools):
            v.append(f"call {n}: tools {r['tools_offered']} != {sorted(expected_tools)}")
    return {"checked_main_calls": sum(1 for c in calls if c["origin"] == "main"), "violations": v,
            "num_ctx_sent_in_request": any("num_ctx" in json.dumps(c["request"].get("extra_body") or {})
                                           for c in calls)}


def split_realtime(calls: list) -> tuple:
    """(hashable call records, real-clock sidecar). Real wall times never enter hashed artifacts."""
    hashed, rt = [], []
    for c in calls:
        hashed.append({k: v for k, v in c.items() if k not in ("wall_start", "wall_seconds")})
        rt.append({"seq": c["seq"], "wall_start": c.get("wall_start"), "wall_seconds": c.get("wall_seconds")})
    return hashed, rt


# ------------------------------------------------------------------ network policy
class NetworkPolicy:
    """Process-wide outbound allow-list. Offline: nothing allowed. University: only the model endpoint host:port."""

    def __init__(self, allowed: list | None = None, prohibited: set | None = None):
        self.allowed_names = list(allowed or [])            # [(host, port)]
        self.allowed = set()
        self.prohibited = set(prohibited or [])             # {(ip, port)} of RQ1 servers: always refused
        self.attempts: list = []
        self._orig = None

    def install(self):
        for host, port in self.allowed_names:
            for info in socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP):
                self.allowed.add((info[4][0], int(port)))
        self._orig = socket.socket.connect
        policy, orig = self, self._orig

        def connect(sock, address, *a, **k):
            ok = policy.decide(address)
            policy.attempts.append({"address": repr(address)[:120], "allowed": ok})
            if not ok:
                raise OSError("RQ2 pilot network policy: destination not on the allow-list (or prohibited)")
            return orig(sock, address, *a, **k)
        socket.socket.connect = connect
        return self

    def decide(self, address) -> bool:      # pure helper (tests); prohibited wins over allowed
        if not (isinstance(address, tuple) and len(address) >= 2):
            return False
        key = (str(address[0]).split("%")[0], int(address[1]))
        return key not in self.prohibited and key in self.allowed


# ------------------------------------------------------------------ endpoint identity (university only; fetch injectable)
def _root(base_url: str) -> str:
    u = base_url.rstrip("/")
    return u[:-3] if u.endswith("/v1") else u


def endpoint_identity(base_url: str, model: str, fetch_json) -> dict:
    """Ollama version, model presence and digest (/api/version, /api/tags). fetch_json(url) -> dict."""
    root = _root(base_url)
    out = {"ollama_version": None, "model_present": False, "digest": None, "details": None, "errors": []}
    try:
        out["ollama_version"] = (fetch_json(root + "/api/version") or {}).get("version")
    except Exception as e:  # noqa: BLE001
        out["errors"].append(f"/api/version: {type(e).__name__}: {str(e)[:200]}")
    try:
        for m in (fetch_json(root + "/api/tags") or {}).get("models", []):
            if m.get("name") == model or m.get("model") == model:
                out.update(model_present=True, digest=m.get("digest"), details=m.get("details"))
    except Exception as e:  # noqa: BLE001
        out["errors"].append(f"/api/tags: {type(e).__name__}: {str(e)[:200]}")
    return out


def served_context(base_url: str, model: str, fetch_json) -> dict:
    """Context window the server ACTUALLY loaded (/api/ps). Hermes does not send num_ctx on this path (probe)."""
    try:
        for m in (fetch_json(_root(base_url) + "/api/ps") or {}).get("models", []):
            if m.get("name") == model or m.get("model") == model:
                ctx = m.get("context_length")
                return {"loaded": True, "context_length": ctx if isinstance(ctx, int) else None,
                        "field_present": "context_length" in m, "keys": sorted(m)}
        return {"loaded": False, "context_length": None, "field_present": False, "keys": []}
    except Exception as e:  # noqa: BLE001
        return {"loaded": None, "context_length": None, "field_present": False, "error": f"{type(e).__name__}: {e}"[:300]}
