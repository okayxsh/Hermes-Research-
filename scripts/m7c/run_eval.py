"""Run ONE evaluation worker for ONE plan in THIS process (unit of future per-GPU workers; no GPU scheduling here).
SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE.
Usage (Idle priority): python -E -B scripts/m7c/run_eval.py --plan <ws json> --config <ws json> --worker <id>
         --run-root <runtime/...> --builder-root <runtime/... M7A engine root> --state-config <ws json>
         [--records <ws json: NATIVE label -> m7b-stream record>] [--max-units N] [--recover]
Genuine Hermes 0.22.5 from the commit zip; outbound network blocked; HOME/HERMES_HOME inside the run root."""
import argparse, json, os, socket, sys
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
COMMIT = "bf0203a794a07aac3ff764972ab9087baa4e4f4e"
ap = argparse.ArgumentParser()
for a in ("--plan", "--config", "--worker", "--run-root", "--builder-root", "--state-config"):
    ap.add_argument(a, required=True)
ap.add_argument("--records")
ap.add_argument("--max-units", type=int)
ap.add_argument("--recover", action="store_true")
args = ap.parse_args()
NET = []


def _blocked(*a, **k):
    NET.append(repr(a[1:2])[:100])
    raise OSError("blocked by run_eval.py")


socket.socket.connect = _blocked
socket.create_connection = _blocked
user = (WS / args.run_root / f"process-user-{args.worker}").resolve()
user.relative_to((WS / "runtime").resolve())
user.mkdir(parents=True, exist_ok=True)
os.environ.update({"HOME": str(user), "USERPROFILE": str(user), "HERMES_HOME": str(user), "RQ2_WS": str(WS)})
for k in list(os.environ):
    if k.endswith("_API_KEY") or k.endswith("_TOKEN") or k.endswith("_BASE_URL") or k == "OLLAMA_HOST":
        del os.environ[k]
sys.dont_write_bytecode = True
sys.path[:0] = [str(WS / ".cache" / "hermes-bf0203a7.zip" / f"hermes-agent-{COMMIT}"), str(WS / ".deps" / "py314-h0225"),
                str(WS / "src")]
from corpus import library_state as LS                     # noqa: E402
from corpus.condition_builder import NativeHermes, StateBuilder  # noqa: E402
from evaluation.plan import EvalConfig                     # noqa: E402
from evaluation.runner import EvalRunner                   # noqa: E402

corpus = LS.Corpus.load(WS)
scfg = LS.StateConfig.from_dict(json.loads((WS / args.state_config).read_text(encoding="utf-8")), corpus)
builder = StateBuilder(WS, WS / args.builder_root, corpus, scfg, NativeHermes())
plan = json.loads((WS / args.plan).read_text(encoding="utf-8"))
cfg = EvalConfig(json.loads((WS / args.config).read_text(encoding="utf-8")))
records = json.loads((WS / args.records).read_text(encoding="utf-8")) if args.records else {}
out = EvalRunner(WS, WS / args.run_root, plan, cfg, builder, builder.n, args.worker, records=records).run(
    recover=args.recover, max_units=args.max_units)
print(json.dumps({**out, "worker": args.worker, "pid": os.getpid(), "network_attempts": len(NET)}))
