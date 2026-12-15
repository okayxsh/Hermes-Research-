"""Field-level diff of one transcript between two runs (read-only). Usage: python -E diff_transcript.py <run1> <run2> <file>"""
import difflib, json, sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
a, b, f = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3]


def flat(obj, prefix=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from flat(v, f"{prefix}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from flat(v, f"{prefix}[{i}]")
    else:
        yield prefix, obj


def load(run):
    t = (run / f).read_text(encoding="utf-8")
    for form in (str(run), str(run).replace("\\", "/"), json.dumps(str(run))[1:-1]):
        t = t.replace(form, "<RUN>")
    return dict(flat(json.loads(t)))


x, y = load(a), load(b)
for k in sorted(set(x) | set(y)):
    if x.get(k) != y.get(k) and k != ".seconds":
        sx, sy = str(x.get(k)), str(y.get(k))
        if len(sx) > 200 or len(sy) > 200:
            sm = difflib.SequenceMatcher(None, sx, sy)
            ops = [op for op in sm.get_opcodes() if op[0] != "equal"][:4]
            print(f"{k}: long field; differing spans:")
            for tag, i1, i2, j1, j2 in ops:
                print(f"   {tag}: run1[{i1}:{i2}]={sx[max(0,i1-40):i2+40]!r}\n          run2[{j1}:{j2}]={sy[max(0,j1-40):j2+40]!r}")
        else:
            print(f"{k}: run1={sx!r} run2={sy!r}")
