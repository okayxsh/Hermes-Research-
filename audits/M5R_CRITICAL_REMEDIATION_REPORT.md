# M5R — Pre-M6 critical remediation report

- **Date:** 2026-11-15.
- **Scope:** CPU-only engineering on the laptop.
  - No model, GPU, M6, protocol freeze, commits, or changes to RQ1 or vendored Hermes.
  - Every process ran at Idle priority on 2 logical CPUs, one at a time.

## Verdict: PASS (CPU-verifiable scope). M6 is technically ready to begin at G0, but **cannot run today**

All nine completion conditions are met and demonstrated by fail-closed tests.

**Not verifiable on this laptop** (named in §6): the code paths that measure real hardware, namely the Linux `/proc` process identity, `nvidia-smi`, the live Ollama `/api/ps` values and the long-context sentinel against a real server. Their *refusal behaviour* is verified: missing or unmeasurable evidence is refused. Their *accuracy on the university machine* is not, and they are first exercised at G0/G2.

**Why it cannot run today:** the approvals register is empty, and the RQ1 endpoints and isolation evidence are unknown until confirmed at the university.

## 1. Critical issues and fixes

| M5Q issue | Fix (code) | Fail-closed evidence |
|---|---|---|
| **Pilot could target RQ1's Ollama** (default 11434, no guard) | `src/pilot/isolation.py`: endpoint normalisation (every loopback/unspecified alias and this machine's own addresses count as LOCAL; remote hosts compare by resolved address). Refuses: placeholder or empty; no explicit port; port 11434; path other than `/v1`; mismatch with `isolation.approved_rq2_endpoint`; any collision with `isolation.prohibited_endpoints`; empty RQ1 list; unresolvable RQ2 host. Network allow-list with RQ1 sockets always denied; model clients refused for any other base URL; HTTP restricted to GET version/tags/ps and POST chat/completions. Template endpoint is now a placeholder. | Unit R01–R07; runner E1–E6 (exit 3, no run state, before network); R11 static scan: no Ollama start/stop/pull/delete/unload code |
| **No evidence of GPU / model-store isolation** | `isolation-evidence` declaration (reserved GPU uuid + reservation reference, RQ2 port, separate model store, RQ1 servers), validated and then **compared with measurements** before G0 and every live gate: process on the port is `ollama` with the declared `OLLAMA_MODELS`, `OLLAMA_NUM_PARALLEL=1`, context ≥ `num_ctx`; its process family uses only the reserved GPU; no RQ1 process on it. Unmeasurable means refused. Approvals register (`manifests/RQ2_APPROVALS.json`, empty) required for all 4 areas. | Unit R08–R10; runner E7 (live gate refused without approvals/evidence, nothing written) |
| **Skill mutation only logged** | **Prevention:** native `pre_tool_call` veto of `skill_manage` (`rq2-library-guard` plugin; tool schema unchanged). **Detection:** frozen per-condition snapshot; full-tree and per-field usage check after every episode (only virtual-time view/use telemetry allowed). **Containment:** rebuild + verify before every episode and immediately after a violation (confined to the disposable runtime). New class `protocol_violation_skill_mutation`, which overrides even an environment success. Attempts (vetoed) recorded separately from effective mutations. Conversation refused if the guard plugin is not loaded. G4 fails on any effective mutation. | Unit R12–R13, R17; Hermes check `mutation-check-4` 11/11 (§3); offline G4: 1 vetoed attempt, 0 mutations |
| **Runs not bound to executed code** | `src/pilot/code_identity.py` + `manifests/M5R_PILOT_PACKAGE.json`: every `src/pilot/*.py` (a planted module also mismatches), the runner, reused M4B/M4A/M3 modules, the Hermes zip and the 11 RQ1 modules. Verified first on every invocation (including G7 children). Run state v2 binds config hash **and** identity; a change needs a new run id or an attributed amendment (`--record-amendment`); pre-M5R and corrupt states refused. Outputs are excluded from the identity. | Unit R14–R15; runner E8–E9; `tamper-between-gates`: G1 refused while the identity differed, nothing written, byte-exact restore, run usable again |
| **Context / offload unverified** | `src/pilot/context_preflight.py` inside G2 (university): served context ≥ 64,000 **and** ≥ configured `num_ctx`; `size_vram ≥ size` (no CPU offload); loaded digest = approved; bounded ~48K-token sentinel (calibrated, with `prompt_tokens` checked against plan); GPU memory measured on the reserved GPU. Recorded: `finish_reason=length`, reasoning presence, malformed calls. G4/G6/G7 refuse unless the G2 preflight passed, and re-check the loaded model immediately before starting. Hermes's 64K floor is not bypassed. No estimates are used. | Unit R18–R21 (simulated 32K-truncating server detected; digest mismatch, offload, missing context all FAIL; G4 refused on a non-PASS preflight with 0 network attempts) |
| **Invalid resume / partial runs** | `src/pilot/outcomes.py`: a corrupt checkpoint, an invalid status, or an episode marked complete whose record is missing or altered **stops the run** instead of skipping or rerunning silently. Interrupted `.tmp` writes are ignored. | Unit R16 |
| **Decision-ID collision** | `manifests/M5R_DECISION_CROSSWALK.json`: canonical **D13-GPU** / **D13-REPL**, historical files untouched; D5/D6 flagged "directed but not recorded"; every item classified; 4 approval areas OPEN | — |

## 2. Findings made during M5R (genuine Hermes 0.22.5)

1. **A plugin with an unparsable `plugin.yaml` is silently skipped** (log warning only). My first guard manifest had an unquoted `: ` and never loaded. The session check **refused before any model call** (`mutation-check-1`). Fixed by quoting.
2. **A crashing `pre_tool_call` callback does not execute the tool.** Hermes returns "callback … raised" to the model. M5Q's fail-open concern is therefore narrower than stated. Fail-open remains possible through an unloaded plugin (finding 1) or an outer-dispatcher exception. Both are covered by the registration check and the post-episode integrity check.
3. **`skill_manage` uses an `operations` array** (create, patch, write_file, remove_file, delete). All of these are blocked. A full-content patch with the guard disabled was detected and restored (M4).

## 3. Tests

| Suite | Result |
|---|---|
| Unit `tests/m5r` (`unit-tests-2`) | **20/20 PASS**. `unit-tests-1`: 19 pass + 1 error from a test that exercised a code path that cannot fail; corrected |
| `mutation-check-4` (6 Hermes episodes plus a no-guard case) | **11/11 PASS**. Superseded runs: -1 refused (YAML finding), -2 harness bug, -3 FAIL from a wrong fail-open expectation (corrected; M2b added) |
| `runner-refusal-1` (real runner, 9 cases) | **9/9 refused** with exit 3, before any run state or network |
| `tamper-between-gates` | **4/4** |
| Offline gate run `offline-validation-m5r-1` | G0–G4, G6–G8 PASS; G5 PARTIAL (mock never views skills, by design); stops after G8 |
| M4B parity under M5R code | **10/10 equal** (tools offered unchanged, telemetry byte-identical) |
| M5P unit tests | not re-run (M5P code archived; M5R tests supersede) |
| **Skipped (not possible offline)** | real `/proc` and `nvidia-smi` collection, real `/api/ps`, the sentinel against a real server, the real `openai` SDK, real ALFWorld |

Machine-readable summary: `results/m5r/m5r-test-summary.json`.

## 4. Remaining approvals (none recorded)

All four go in `manifests/RQ2_APPROVALS.json`:
1. model identity and context;
2. Hermes source and packaging;
3. thinking mode;
4. RQ1-safe isolation (GPU, endpoint, model store).

The rest are classified in the crosswalk: measured during M6, needed before the freeze, or optional.

## 5. Package identity

- **Code identity:** `manifests/M5R_PILOT_PACKAGE.json`, `cc34aef6dae29adf25307d5938f996d6ef4e496b484f80ff8ee8a8e4e56b65ad` (34 entries).
- **M5P code M5R replaced** (7 files): exact copies in `archive/m5p-pilot-package/`, hash-verified against `manifests/M5P_PILOT_PACKAGE.json`.
  - `mock_endpoint.py` was reconstructed by reversing the single M5R edit, and the result matches the M5P hash exactly.
  - M5P results therefore remain traceable to the code that produced them.

## 6. Requires university hardware (UNVERIFIED here)

- `collect_measurements` (`/proc/net/tcp`, `/proc/<pid>/environ`, process family, `nvidia-smi`): Linux-only. Readable only if the RQ2 server runs as the pilot user.
- Live `/api/ps` fields (`context_length`, `size`, `size_vram`, `digest`): their presence depends on the Ollama version. Missing fields fail closed.
- `OLLAMA_CONTEXT_LENGTH` support, VRAM fit at 65,536, throughput: measured at G2/G6.
- Sentinel behaviour against the real server, and the real `openai` SDK and ALFWorld paths.

## 7. Preservation

- **RQ1 git record:** byte-identical to M0 (`audits/m5r-evidence-git-after.txt`).
- **Isolation check:** M0 inputs 61/61, archives 4/4, 4,915 outside files unchanged, no `~/.hermes` (`audits/m5r-evidence-isolation.json`). Its git sub-check is the known M1 bug, superseded by the record above.
- **Files outside `rq2-workspace` newer than M5R's first file:** 0.
- **Locked M1–M4B files:** 36/36 unchanged (`audits/m5r-evidence-locks.json`).
- **M5P evidence:** 0 files changed; 29 M5P package files unchanged; 7 replaced with archived originals.
- **Bytecode:** 0 cpython-314 `.pyc` in RQ1; 0 new bytecode in the workspace sources.
- **Disposable data:** all cleanup and rebuilds were confined to `runtime/pilot`. Crafted refusal states are under `results/pilot/m5r-refusal-*`.

**M5R ends here. M6 was not started.**
