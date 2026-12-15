"""Compare two M4A runs for determinism (read-only). Usage: python -E compare_runs.py <run-1> <run-2> <out.json>

Normalisation (documented): absolute run-directory paths are replaced by <RUN>, and the wall-clock 'seconds' field is
dropped. Everything else (model requests, tool results, counters, virtual timestamps) must be byte-identical.
"""
import hashlib, json, sys
from pathlib import Path

a, b, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(sys.argv[3])


def norm(text: str, run: Path) -> str:
    once = json.dumps(str(run))[1:-1]                    # path as it appears inside a JSON string
    twice = json.dumps(once)[1:-1]                       # ... inside a JSON string inside a JSON string (tool results)
    for form in (twice, once, str(run), str(run).replace("\\", "/")):
        text = text.replace(form, "<RUN>")
    return text


def load(run: Path, name: str):
    p = run / name
    t = norm(p.read_text(encoding="utf-8"), run)
    if name.startswith("transcript-"):
        d = json.loads(t)
        d.pop("seconds", None)
        # Hermes stamps its OWN conversation-history messages with real time.time(); these are not sent to the model
        # (model_requests are compared in full) and are not skill telemetry. Dropped and documented.
        for m in d.get("messages", []):
            if isinstance(m, dict):
                m.pop("timestamp", None)
        return json.dumps(d, sort_keys=True)
    return t


files = sorted(p.name for p in a.iterdir() if p.name.startswith(("transcript-", "usage-")))
res = {"compared": [], "identical": True}
for f in files:
    x, y = load(a, f), load(b, f)
    same = x == y
    res["compared"].append({"file": f, "identical": same, "sha256_run1_norm": hashlib.sha256(x.encode()).hexdigest()})
    res["identical"] &= same
res["files"] = len(files)
out.write_text(json.dumps(res, indent=1), encoding="utf-8")
print(json.dumps({"files": len(files), "identical": res["identical"],
                  "differing": [c["file"] for c in res["compared"] if not c["identical"]]}))
