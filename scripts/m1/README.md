# scripts/m1 — native curator verification helpers

**Launch every script at Idle priority, pinned to 2 CPUs, one at a time.** This laptop blue-screens under bulk small-file I/O (see `audits/M1_NATIVE_CURATOR_AUDIT.md` §1). The PowerShell pattern is:

```powershell
$p = Start-Process -FilePath <python3.14> -ArgumentList "-E <script> <args>" -NoNewWindow -PassThru
$p.PriorityClass = 'Idle'; $p.ProcessorAffinity = 0x3; $p.WaitForExit(300000)
```

| Script | Purpose |
|---|---|
| `run_native_tests.py` | Runs `tests/m1/test_native_curator.py` against one Hermes revision in a fresh isolated run folder |
| `probe_imports.py` | Discovers which third-party packages the curator modules need (stubs are used for discovery only) |
| `verify_tree.py` | Verifies an on-disk tree against a git commit, file by file, as git blobs (read-only) |
| `verify_zip.py` | Verifies a commit zip against a git commit **in memory** (no extraction) |
| `env_snapshot.py` | Records which installed packages the tested modules actually load |
| `isolation_check.py` | Hashes M0 inputs and archives and runs a metadata-only check of the research folder. Its git sub-check is unreliable; use the exact M0 git commands instead (see audit §8). |
| `build_test_summary.py` | Builds `results/m1/test-summary.json` from the final runs |
| `zip_grep.py` | Searches `.py` files inside a zip in memory |
| `extract_throttled.py` | **Do not use.** A throttled extraction still crashed the machine. |
| `00_inspect_sources.sh`, `01_setup_env.sh`, `check_stray.sh` | **Superseded WSL scripts. Do not run.** `01_setup_env.sh` (full checkout plus full dependency install over `/mnt/c`) is what triggered the first crashes. |
