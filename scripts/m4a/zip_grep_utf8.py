"""Search .py members of a zip in memory (no extraction). Usage: python -E zip_grep.py <zip> <regex> [path-prefix-filter...]"""
import re, sys, zipfile
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
zpath, pat = sys.argv[1], re.compile(sys.argv[2])
prefixes = sys.argv[3:]
with zipfile.ZipFile(zpath) as z:
    for name in z.namelist():
        if not name.endswith(".py"):
            continue
        rel = name.split("/", 1)[1] if "/" in name else name
        if prefixes and not any(rel.startswith(p) for p in prefixes):
            continue
        lines = z.read(name).decode("utf-8", "replace").splitlines()
        for i, line in enumerate(lines):
            if pat.search(line):
                ctx = " | ".join(l.strip() for l in lines[max(0, i - 2):i + 3])
                print(f"{rel}:{i + 1}: {ctx[:240]}")
