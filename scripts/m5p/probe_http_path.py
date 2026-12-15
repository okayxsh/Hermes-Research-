"""M5P exploratory probe (offline): genuine Hermes 0.22.5 AIAgent on its HTTP (OpenAI-compatible / Ollama) provider path
with a MOCKED client at Hermes's documented seam (agent.process_bootstrap.OpenAI). No real model, no network (guarded).

Questions answered from Hermes's own behaviour (not assumed):
  Q1 does model.streaming=false give non-streaming chat.completions calls on an http:// base_url?
  Q2 what exact request kwargs does Hermes send (temperature / max_tokens / seed / extra_body / num_ctx)?
  Q3 is the 64K minimum-context floor enforced for ollama_num_ctx 32768 (agent init must fail)?
  Q4 which network calls does Hermes attempt at init/turn time (all blocked here and recorded)?
Usage (Idle priority, 2 CPUs): python -E probe_http_path.py <out-dir>
"""
import json, os, shutil, socket, sys, time, traceback
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
COMMIT = "bf0203a794a07aac3ff764972ab9087baa4e4f4e"
SRC = str(WS / ".cache" / "hermes-bf0203a7.zip" / f"hermes-agent-{COMMIT}")
DEPS = str(WS / ".deps" / "py314-h0225")
RUNTIME = WS / "runtime" / "m5p-probe"
HOME, USER, CWD = RUNTIME / "home", RUNTIME / "user", RUNTIME / "cwd"

out_dir = Path(sys.argv[1]).resolve()
out_dir.relative_to(WS)
if out_dir.exists():
    sys.exit(f"REFUSING: {out_dir} exists")
out_dir.mkdir(parents=True)
if RUNTIME.exists():
    RUNTIME.resolve().relative_to((WS / "runtime").resolve())
    shutil.rmtree(RUNTIME)
for d in (HOME / "skills", USER, CWD):
    d.mkdir(parents=True)


def write_config(num_ctx):
    (HOME / "config.yaml").write_text(
        "curator:\n  enabled: false\n  consolidate: false\n"
        "skills:\n  creation_nudge_interval: 0\n"
        "agent:\n  environment_probe: false\n  api_max_retries: 1\n  auto_recovery_cycles: 0\n"
        "tools:\n  tool_search:\n    enabled: \"off\"\n"
        f"model:\n  streaming: false\n  ollama_num_ctx: {num_ctx}\n  context_length: {num_ctx}\n", encoding="utf-8")


os.environ.update({"HERMES_HOME": str(HOME), "HOME": str(USER), "USERPROFILE": str(USER)})
for k in list(os.environ):
    if k.endswith("_API_KEY") or k.endswith("_TOKEN") or k.endswith("_BASE_URL"):
        del os.environ[k]
NET = []


def _blocked(address):
    NET.append(repr(address)[:120])
    raise OSError("RQ2 M5P network guard: outbound connections are blocked")


socket.socket.connect = lambda self, address, *a, **k: _blocked(address)
socket.create_connection = lambda address, *a, **k: _blocked(address)
sys.dont_write_bytecode = True
sys.path[:0] = [SRC, DEPS, str(WS / "src")]

import agent.process_bootstrap as pb          # noqa: E402
import agent.models_dev as md                 # noqa: E402
import agent.auxiliary_client as aux          # noqa: E402
import tools.skills_tool                      # noqa: E402,F401
import tools.skill_manager_tool               # noqa: E402,F401
from agentproof.fake_model import response    # noqa: E402

CTOR, CALLS, AUX = [], [], []


class ProbeClient:
    def __init__(self, replies):
        self._replies, self.chat = list(replies), self
        self.completions = self

    def create(self, **kw):
        CALLS.append({k: (v if k not in ("messages", "tools") else
                          (len(v) if k == "messages" else sorted(t["function"]["name"] for t in v)))
                      for k, v in kw.items()})
        return self._replies.pop(0)

    def close(self):
        pass


def main_factory(**kw):
    CTOR.append({k: ("<redacted>" if k == "api_key" else repr(v)[:80]) for k, v in kw.items()})
    return ProbeClient([response(content="hello from the mock endpoint")])


def aux_factory(*a, **kw):
    AUX.append({k: ("<redacted>" if k == "api_key" else repr(v)[:80]) for k, v in kw.items()})
    raise RuntimeError("RQ2 M5P probe: auxiliary model client construction is not expected")


pb.OpenAI, md.fetch_models_dev, aux.OpenAI = main_factory, (lambda *a, **k: {}), aux_factory
from run_agent import AIAgent                 # noqa: E402

report = {"hermes_commit": COMMIT, "python": sys.version.split()[0], "cases": {}}
KW = dict(model="gemma4:12b", api_key="ollama", base_url="http://127.0.0.1:11434/v1", platform="cli", max_iterations=3,
          quiet_mode=True, enabled_toolsets=["skills"], skip_context_files=True, skip_memory=True,
          skip_background_review=True, cwd=str(CWD), max_tokens=2048,
          request_overrides={"temperature": 0.0, "seed": 7})
for name, num_ctx, converse in (("ctx65536", 65536, True), ("ctx32768", 32768, False)):
    write_config(num_ctx)
    CTOR.clear(); CALLS.clear(); AUX.clear(); NET.clear()
    case = {"num_ctx": num_ctx}
    t0 = time.time()
    try:
        a = AIAgent(**KW)
        case["init"] = "ok"
        case["agent"] = {k: repr(getattr(a, k, "<absent>"))[:120] for k in
                         ("api_mode", "provider", "base_url", "_disable_streaming", "_ollama_num_ctx",
                          "_api_max_retries", "_auto_recovery_cycles", "max_tokens", "request_overrides")}
        case["agent"]["compressor_context_length"] = repr(getattr(getattr(a, "context_compressor", None),
                                                                  "context_length", "<absent>"))
        if converse:
            r = a.run_conversation("Say hello.", task_id="m5p-probe-1")
            case["final_response"] = (r or {}).get("final_response")
    except Exception as e:  # noqa: BLE001
        case["init" if "init" not in case else "run"] = f"{type(e).__name__}: {str(e)[:400]}"
        case["traceback_tail"] = traceback.format_exc().splitlines()[-6:]
    case.update(client_constructor_kwargs=list(CTOR), chat_completion_calls=list(CALLS),
                auxiliary_client_constructions=list(AUX), network_attempts_blocked=list(NET),
                seconds=round(time.time() - t0, 2))
    report["cases"][name] = case

(out_dir / "probe.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
print(json.dumps(report, indent=1, default=str)[:6000])
