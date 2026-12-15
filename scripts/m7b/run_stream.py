"""Run ONE RQ2 activity stream in THIS process (the unit of future per-GPU worker execution; no GPU scheduling here).
SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE (unless an approved experimental config is supplied).

Usage (Idle priority, one process per stream):
  python -E -B scripts/m7b/run_stream.py --config <ws-relative json> --replicate <r> --run-root <runtime/...>
         --root-store <runtime/.../store> --root-state-id <ls-...> --state-config <ws-relative json> [--recover-lock]
Genuine Hermes 0.22.5 is imported from the verified commit zip; outbound network is blocked; HERMES_HOME/HOME point into
the run root (the real ~/.hermes is never used). Prints one JSON summary line."""
import argparse, json, os, socket, sys
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
COMMIT = "bf0203a794a07aac3ff764972ab9087baa4e4f4e"
ap = argparse.ArgumentParser()
for a in ("--config", "--run-root", "--root-store", "--root-state-id", "--state-config"):
    ap.add_argument(a, required=True)
ap.add_argument("--replicate", type=int, required=True)
ap.add_argument("--recover-lock", action="store_true")
args = ap.parse_args()
run_root = (WS / args.run_root).resolve()
run_root.relative_to((WS / "runtime").resolve())
NET = []


def _blocked(*a, **k):
    NET.append(repr(a[1:2])[:100])
    raise OSError("blocked by run_stream.py")


socket.socket.connect = _blocked
socket.create_connection = _blocked
(run_root / "process-home").mkdir(parents=True, exist_ok=True)
os.environ.update({"HERMES_HOME": str(run_root / "process-home"), "HOME": str(run_root / "process-home"),
                   "USERPROFILE": str(run_root / "process-home"), "RQ2_WS": str(WS)})
for k in list(os.environ):
    if k.endswith("_API_KEY") or k.endswith("_TOKEN") or k.endswith("_BASE_URL") or k == "OLLAMA_HOST":
        del os.environ[k]
sys.dont_write_bytecode = True
sys.path[:0] = [str(WS / ".cache" / "hermes-bf0203a7.zip" / f"hermes-agent-{COMMIT}"), str(WS / ".deps" / "py314-h0225"),
                str(WS / "src")]
from corpus import library_state as LS                    # noqa: E402
from corpus.condition_builder import NativeHermes, StateStore  # noqa: E402
from streams.schedule import StreamConfig                 # noqa: E402
from streams.stream_runner import StreamRunner            # noqa: E402

corpus = LS.Corpus.load(WS)
cfg = StreamConfig(json.loads((WS / args.config).read_text(encoding="utf-8")))
LS.StateConfig.from_dict(json.loads((WS / args.state_config).read_text(encoding="utf-8")), corpus)
root_m, root_u = StateStore(WS, WS / args.root_store, corpus).load(args.root_state_id)
runner = StreamRunner(WS, run_root, corpus, cfg, args.replicate, NativeHermes(), root_m, root_u)
out = runner.run(recover_lock=args.recover_lock)
term = out.get("terminal") or {}
print(json.dumps({"stream_id": out["stream_id"], "status": out["status"], "committed_event_index": out["committed_event_index"],
                  "terminal_record_sha256": term.get("record_sha256"), "archived": len((term.get("record") or {}).get("archived", [])),
                  "attempts": out.get("attempts"), "network_attempts": len(NET), "pid": os.getpid()}))
