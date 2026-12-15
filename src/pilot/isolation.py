"""M5R fail-closed isolation of the RQ2 pilot from RQ1's Ollama servers, GPUs and model store.

Endpoint rules (university mode; checked before ANY network activity, for every gate):
  * the RQ2 endpoint must be explicit (no placeholder, no fallback, explicit port, path /v1);
  * Ollama's default port 11434 is always refused (accidental fallback / likely RQ1 server);
  * it must equal the separately recorded approved RQ2 endpoint (after normalisation);
  * it must not collide with any configured prohibited (RQ1) endpoint. Hosts are canonicalised: every loopback or
    unspecified form (localhost, 127.x.y.z, ::1, [::1], 0.0.0.0, ::, ::ffff:127.0.0.1) and every address of this
    machine are LOCAL; other hosts compare by resolved address sets (an unresolvable RQ2 host is refused).
Live inference additionally needs isolation EVIDENCE (GPU reservation, separate model store, separate process) that is
validated against MEASUREMENTS of the running server (Linux /proc + nvidia-smi). Unmeasurable => refused.
The pilot never starts, stops, restarts, reconfigures, pulls into or unloads any Ollama server: the only HTTP requests
it may make are GET /api/version, /api/tags, /api/ps and POST /v1/chat/completions, to the approved endpoint only.
"""
from __future__ import annotations

import ipaddress, json, os, socket, subprocess
from pathlib import Path
from urllib.parse import urlparse

OLLAMA_DEFAULT_PORT = 11434
ALLOWED_REQUESTS = {("GET", "/api/version"), ("GET", "/api/tags"), ("GET", "/api/ps"), ("POST", "/v1/chat/completions")}
LOCAL = "LOCAL"
APPROVAL_AREAS = ("model-identity-and-context", "hermes-source-and-packaging", "thinking-mode", "rq1-safe-isolation")


class IsolationRefused(RuntimeError):
    pass


def is_placeholder(v) -> bool:
    return (not isinstance(v, str) or not v.strip() or "<" in v or ">" in v or "UNAPPROVED" in v.upper()
            or "PLACEHOLDER" in v.upper() or "TODO" in v.upper())


# ------------------------------------------------------------------ endpoint normalisation
def parse_endpoint(url: str) -> dict:
    if is_placeholder(url):
        raise IsolationRefused(f"endpoint {url!r} is a placeholder or empty (no fallback is allowed)")
    u = urlparse(url if "://" in url else "http://" + url)
    if u.scheme not in ("http", "https"):
        raise IsolationRefused(f"endpoint {url!r}: scheme must be http or https")
    if not u.hostname:
        raise IsolationRefused(f"endpoint {url!r}: no host")
    try:
        port = u.port
    except ValueError as e:
        raise IsolationRefused(f"endpoint {url!r}: invalid port") from e
    if port is None:
        raise IsolationRefused(f"endpoint {url!r}: an explicit port is required (no scheme-default fallback)")
    return {"scheme": u.scheme, "host": u.hostname.rstrip(".").lower(), "port": port, "path": u.path.rstrip("/") or "/"}


def _ip(host):
    h = host.strip("[]")
    try:
        ip = ipaddress.ip_address(h.split("%")[0])
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip


def default_resolver(host):
    try:
        return {info[4][0].split("%")[0] for info in socket.getaddrinfo(host, None)}
    except OSError:
        return set()


def local_addresses() -> set:
    out = set()
    try:
        name = socket.gethostname()
        out |= {name.lower()} | default_resolver(name)
        out |= set(socket.gethostbyname_ex(name)[2])
    except OSError:
        pass
    return out


def canonical_host(host: str, resolver=default_resolver, local_addrs=None):
    """LOCAL | frozenset of IPs | ('name', host) when unresolvable."""
    local_addrs = local_addrs if local_addrs is not None else local_addresses()
    ip = _ip(host)
    if ip is not None:
        if ip.is_loopback or ip.is_unspecified or str(ip) in local_addrs:
            return LOCAL
        return frozenset({str(ip)})
    if host in ("localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback") or host in local_addrs:
        return LOCAL
    ips = set()
    for a in resolver(host):
        aip = _ip(a)
        if aip is not None and (aip.is_loopback or aip.is_unspecified or str(aip) in local_addrs):
            return LOCAL
        ips.add(str(aip) if aip is not None else a)
    return frozenset(ips) if ips else ("name", host)


def same_server(a: dict, b: dict, resolver=default_resolver, local_addrs=None) -> bool:
    if a["port"] != b["port"]:
        return False
    ca = canonical_host(a["host"], resolver, local_addrs)
    cb = canonical_host(b["host"], resolver, local_addrs)
    if ca == LOCAL or cb == LOCAL:
        return ca == cb
    if isinstance(ca, frozenset) and isinstance(cb, frozenset):
        return bool(ca & cb)
    return ca == cb


def endpoint_safety_errors(cfg: dict, resolver=default_resolver, local_addrs=None) -> list:
    """All reasons the configured RQ2 endpoint may NOT be used. Empty list = endpoint acceptable."""
    errs = []
    iso = cfg.get("isolation") or {}
    try:
        ep = parse_endpoint(cfg.get("endpoint", {}).get("base_url", ""))
    except IsolationRefused as e:
        return [str(e)]
    if ep["path"] != "/v1":
        errs.append(f"endpoint path must be /v1 (got {ep['path']})")
    if ep["port"] == OLLAMA_DEFAULT_PORT:
        errs.append("endpoint uses Ollama's default port 11434: refused (accidental fallback / likely an RQ1 server)")
    try:
        approved = parse_endpoint(iso.get("approved_rq2_endpoint", ""))
        if approved["port"] != ep["port"] or not same_server(approved, ep, resolver, local_addrs) \
                or approved["path"] != ep["path"]:
            errs.append("endpoint.base_url differs from isolation.approved_rq2_endpoint")
    except IsolationRefused as e:
        errs.append(f"isolation.approved_rq2_endpoint: {e}")
    prohibited = iso.get("prohibited_endpoints")
    if not isinstance(prohibited, list) or not prohibited:
        errs.append("isolation.prohibited_endpoints must list RQ1's Ollama endpoint(s) explicitly (none given)")
    else:
        for p in prohibited:
            try:
                pe = parse_endpoint(p)
            except IsolationRefused as e:
                errs.append(f"prohibited endpoint entry invalid: {e}")
                continue
            if same_server(pe, ep, resolver, local_addrs):
                errs.append(f"endpoint {cfg['endpoint']['base_url']} is the same server as prohibited RQ1 endpoint {p}")
    if canonical_host(ep["host"], resolver, local_addrs) == ("name", ep["host"]):
        errs.append(f"endpoint host {ep['host']!r} cannot be resolved; collision with RQ1 endpoints is unverifiable")
    return errs


def prohibited_socket_addresses(cfg: dict, resolver=default_resolver) -> set:
    out = set()
    for p in (cfg.get("isolation") or {}).get("prohibited_endpoints") or []:
        try:
            pe = parse_endpoint(p)
        except IsolationRefused:
            continue
        hosts = {pe["host"]} | resolver(pe["host"])
        if canonical_host(pe["host"], resolver) == LOCAL:
            hosts |= {"127.0.0.1", "::1", "0.0.0.0"}
        out |= {(h, pe["port"]) for h in hosts}
    return out


def check_request(method: str, url: str, approved_base: str) -> None:
    """Only the 4 read/inference requests, only to the approved endpoint. Raises IsolationRefused otherwise."""
    u, a = parse_endpoint(url), parse_endpoint(approved_base)
    root_path = a["path"][:-3] if a["path"].endswith("/v1") else a["path"]
    rel = u["path"][len(root_path):] if root_path != "/" and u["path"].startswith(root_path) else u["path"]
    if (method.upper(), rel) not in ALLOWED_REQUESTS:
        raise IsolationRefused(f"request {method} {rel} is not on the pilot's read/inference allow-list")
    if u["host"] != a["host"] or u["port"] != a["port"]:
        raise IsolationRefused(f"request to {u['host']}:{u['port']} is not the approved RQ2 endpoint")


# ------------------------------------------------------------------ approvals
def approvals_errors(cfg: dict, register: dict) -> list:
    errs, recs = [], {a.get("id"): a for a in (register or {}).get("approvals", []) if isinstance(a, dict)}
    for area in APPROVAL_AREAS:
        ref = (cfg.get("approvals") or {}).get(area)
        if is_placeholder(ref):
            errs.append(f"approval '{area}' not referenced in the config")
            continue
        rec = recs.get(ref)
        if rec is None:
            errs.append(f"approval '{area}': id {ref!r} not found in manifests/RQ2_APPROVALS.json")
        elif rec.get("area") != area or any(is_placeholder(rec.get(k)) for k in ("approver", "date", "decision")):
            errs.append(f"approval {ref!r} incomplete (needs area={area}, approver, date, decision)")
    return errs


# ------------------------------------------------------------------ isolation evidence (declared) vs measurement
def _norm_dir(p):
    return os.path.normcase(os.path.normpath(os.path.abspath(str(p))))


def _nested(a, b):
    a, b = _norm_dir(a), _norm_dir(b)
    return a == b or a.startswith(b + os.sep) or b.startswith(a + os.sep)


def evidence_errors(ev: dict, endpoint_port: int) -> list:
    """Validate the operator-recorded isolation evidence (schema rq2-isolation-evidence-v1)."""
    if not isinstance(ev, dict) or ev.get("schema") != "rq2-isolation-evidence-v1":
        return ["isolation evidence missing or wrong schema (rq2-isolation-evidence-v1)"]
    errs = []
    g, rq1g = ev.get("rq2_gpu") or {}, ev.get("rq1_gpus")
    for k in ("uuid", "reservation_reference"):
        if is_placeholder(g.get(k)):
            errs.append(f"rq2_gpu.{k} missing")
    if not isinstance(rq1g, list):
        errs.append("rq1_gpus must be a list (empty only if RQ1 uses no GPU on this machine)")
    elif any(isinstance(x, dict) and x.get("uuid") == g.get("uuid") for x in rq1g):
        errs.append("RQ2 GPU is also listed as an RQ1 GPU")
    s, rq1s = ev.get("rq2_ollama") or {}, ev.get("rq1_ollama")
    if s.get("port") != endpoint_port:
        errs.append(f"rq2_ollama.port {s.get('port')} != endpoint port {endpoint_port}")
    if is_placeholder(s.get("models_dir")):
        errs.append("rq2_ollama.models_dir missing")
    if s.get("num_parallel") != 1:
        errs.append("rq2_ollama.num_parallel must be 1")
    if not isinstance(rq1s, list):
        errs.append("rq1_ollama must be a list of RQ1 servers (port, models_dir)")
    else:
        for r in rq1s:
            if not isinstance(r, dict) or is_placeholder(r.get("models_dir")) or not isinstance(r.get("port"), int):
                errs.append("rq1_ollama entries need port and models_dir")
                continue
            if r["port"] == s.get("port"):
                errs.append("RQ2 Ollama port equals an RQ1 Ollama port")
            if not is_placeholder(s.get("models_dir")) and _nested(r["models_dir"], s["models_dir"]):
                errs.append("RQ2 model store overlaps an RQ1 model store (must be a separate copy)")
    if is_placeholder(ev.get("recorded_by")) or is_placeholder(ev.get("recorded_utc")):
        errs.append("evidence must name recorded_by and recorded_utc")
    return errs


def measurement_errors(ev: dict, measured: dict, min_ctx: int) -> list:
    """Compare declared evidence with the MEASURED server process and GPU state. Unmeasurable => error."""
    if not measured or not measured.get("supported"):
        return [f"server/GPU identity could not be measured ({(measured or {}).get('reason', 'unsupported')}); "
                "live inference refused"]
    errs, p = [], measured.get("rq2_process") or {}
    if not p.get("pid"):
        return ["no process found listening on the RQ2 port"]
    if "ollama" not in str(p.get("cmdline", "")).lower():
        errs.append("process on the RQ2 port is not an Ollama server")
    env = p.get("environ")
    if not isinstance(env, dict):
        errs.append("RQ2 server environment unreadable (start it as the pilot user)")
        env = {}
    if env.get("OLLAMA_MODELS") and _norm_dir(env["OLLAMA_MODELS"]) != _norm_dir((ev.get("rq2_ollama") or {}).get("models_dir", "")):
        errs.append("running RQ2 server uses a different OLLAMA_MODELS than declared")
    if not env.get("OLLAMA_MODELS"):
        errs.append("OLLAMA_MODELS not set for the RQ2 server (model store not provably separate)")
    if str(env.get("OLLAMA_NUM_PARALLEL", "")) != "1":
        errs.append("OLLAMA_NUM_PARALLEL is not 1 for the RQ2 server")
    try:
        if int(env.get("OLLAMA_CONTEXT_LENGTH", "0")) < min_ctx:
            errs.append(f"OLLAMA_CONTEXT_LENGTH is unset or < {min_ctx}")
    except ValueError:
        errs.append("OLLAMA_CONTEXT_LENGTH is not an integer")
    if p.get("pid") in set(measured.get("rq1_pids") or []):
        errs.append("the RQ2 endpoint is served by an RQ1 server process")
    uuid = (ev.get("rq2_gpu") or {}).get("uuid")
    apps = measured.get("gpu_apps") or []
    family = set(measured.get("rq2_process_family") or [p.get("pid")])
    mine = [a for a in apps if a.get("pid") in family]
    if any(a.get("gpu_uuid") != uuid for a in mine):
        errs.append("an RQ2 Ollama process is using a GPU other than the reserved one")
    rq1_family = set(measured.get("rq1_process_family") or [])
    if any(a.get("gpu_uuid") == uuid and a.get("pid") in rq1_family for a in apps):
        errs.append("an RQ1 Ollama process is using the RQ2 GPU")
    if uuid not in {gg.get("uuid") for gg in measured.get("gpus") or []}:
        errs.append("the reserved RQ2 GPU uuid is not present on this machine")
    return errs


# ------------------------------------------------------------------ measurement collectors (Linux, read-only)
def _listening_inodes(port: int) -> set:
    inodes = set()
    for f in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            lines = Path(f).read_text().splitlines()[1:]
        except OSError:
            continue
        for ln in lines:
            parts = ln.split()
            if len(parts) > 9 and parts[3] == "0A" and int(parts[1].rsplit(":", 1)[1], 16) == port:
                inodes.add(parts[9])
    return inodes


def _pid_for_inodes(inodes: set):
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            for fd in (d / "fd").iterdir():
                link = os.readlink(fd)
                if link.startswith("socket:[") and link[8:-1] in inodes:
                    return int(d.name)
        except OSError:
            continue
    return None


def _proc(pid: int) -> dict:
    out = {"pid": pid}
    try:
        out["cmdline"] = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
    except OSError:
        out["cmdline"] = None
    try:
        env = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
        out["environ"] = {k.decode(): v.decode("utf-8", "replace") for k, _, v in (e.partition(b"=") for e in env if e)
                          if k.decode().startswith(("OLLAMA_", "CUDA_VISIBLE_DEVICES"))}
    except OSError:
        out["environ"] = None
    return out


def _family(pid: int) -> list:
    """pid plus all descendants (Ollama runs model runners as child processes)."""
    kids = {}
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            try:
                ppid = int(Path(d / "stat").read_text().rsplit(")", 1)[1].split()[1])
                kids.setdefault(ppid, []).append(int(d.name))
            except (OSError, ValueError, IndexError):
                continue
    fam, todo = [], [pid]
    while todo:
        x = todo.pop()
        fam.append(x)
        todo += kids.get(x, [])
    return fam


def collect_measurements(rq2_port: int, rq1_ports: list, run=subprocess.run) -> dict:
    """Read-only measurement of the RQ2 server process and GPU usage. Never signals or reconfigures anything."""
    if not Path("/proc/net/tcp").exists():
        return {"supported": False, "reason": "no /proc (not Linux)"}
    pid = _pid_for_inodes(_listening_inodes(rq2_port))
    rq1_pids = [x for x in (_pid_for_inodes(_listening_inodes(p)) for p in rq1_ports) if x]
    m = {"supported": True, "rq2_process": _proc(pid) if pid else {}, "rq1_pids": rq1_pids,
         "rq2_process_family": _family(pid) if pid else [],
         "rq1_process_family": [x for p in rq1_pids for x in _family(p)]}
    try:
        g = run(["nvidia-smi", "--query-gpu=index,uuid,memory.used,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=30)
        a = run(["nvidia-smi", "--query-compute-apps=pid,gpu_uuid,used_memory", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        return {"supported": False, "reason": f"nvidia-smi unavailable: {e}"}
    m["gpus"] = [dict(zip(("index", "uuid", "memory_used_mib", "memory_total_mib"), [x.strip() for x in ln.split(",")]))
                 for ln in g.stdout.splitlines() if ln.strip()]
    m["gpu_apps"] = []
    for ln in a.stdout.splitlines():
        f = [x.strip() for x in ln.split(",")]
        if len(f) == 3 and f[0].isdigit():
            m["gpu_apps"].append({"pid": int(f[0]), "gpu_uuid": f[1], "used_memory_mib": f[2]})
    return m


def load_json(path: Path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
