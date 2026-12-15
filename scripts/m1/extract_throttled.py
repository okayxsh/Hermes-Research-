"""Throttled zip extraction (sequential writes, sleep every N files) to keep disk/driver load low.

Usage: python -I extract_throttled.py <zip> <dest-dir> [--strip-top]
Refuses to overwrite an existing destination. Rejects absolute paths and '..' components.
"""
import sys, time, zipfile
from pathlib import Path, PurePosixPath

zpath, dest = Path(sys.argv[1]), Path(sys.argv[2])
strip_top = "--strip-top" in sys.argv
if dest.exists():
    sys.exit(f"REFUSING: {dest} exists")
dest.mkdir(parents=True)
n = 0
with zipfile.ZipFile(zpath) as z:
    for info in z.infolist():
        parts = PurePosixPath(info.filename).parts
        if strip_top:
            parts = parts[1:]
        if not parts or info.is_dir():
            continue
        if any(p in ("..", "") for p in parts) or PurePosixPath(info.filename).is_absolute():
            sys.exit(f"unsafe member: {info.filename}")
        target = dest.joinpath(*parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        with z.open(info) as src, open(target, "xb") as dst:
            while chunk := src.read(1 << 20):
                dst.write(chunk)
        n += 1
        if n % 25 == 0:
            time.sleep(0.05)
print(f"extracted {n} files")
