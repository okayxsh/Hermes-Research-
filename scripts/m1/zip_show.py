"""Print a line range of one file inside a zip, in memory. Usage: python -E zip_show.py <zip> <relpath> <start> <end>"""
import sys, zipfile
zpath, rel, a, b = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
sys.stdout.reconfigure(encoding="utf-8")
with zipfile.ZipFile(zpath) as z:
    name = next(n for n in z.namelist() if n.split("/", 1)[-1] == rel)
    lines = z.read(name).decode("utf-8", "replace").splitlines()
for i in range(max(1, a), min(len(lines), b) + 1):
    print(f"{i}: {lines[i - 1]}")
