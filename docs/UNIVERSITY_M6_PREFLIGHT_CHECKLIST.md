# University M6 preflight checklist (M5R edition)

> **SUPERSEDED (M5S, 2026-11-15): M5R record.** The server command below pins the GPU by `<RQ2_GPU_INDEX>`. Use the **full GPU UUID** (`CUDA_VISIBLE_DEVICES=<GPU-UUID>`): since M5S the runner refuses an index. The pilot package is now `manifests/M5S_PILOT_PACKAGE.json`, and G2 adds a mandatory positive GPU-placement check. Current procedure: `docs/RQ2_M6_SAFE_EXECUTION.md`.


This supersedes `docs/UNIVERSITY_GPU_PILOT_CHECKLIST_M5P.md` for execution; that file is kept as the M5P record.

**What the runner now enforces automatically:**
- code identity;
- the endpoint rules;
- approvals;
- isolation evidence checked against the measured server and GPU;
- the context/GPU preflight;
- the skill-library guard.

Every refusal exits with code 3 **before** the action it protects. **Never work around a refusal.** Stop and ask.

## 0. Approvals (researcher/coauthor only; none recorded yet)

`manifests/RQ2_APPROVALS.json` needs one entry per area. The pilot config references each entry by id.

| Area | Measure first | Then approve |
|---|---|---|
| `model-identity-and-context` | full digest from `curl -s http://127.0.0.1:<RQ2_PORT>/api/tags` | tag, digest, `num_ctx` 65,536 (Hermes floor 64,000) |
| `hermes-source-and-packaging` | `verify_transfer.py` ok; runner code identity OK | Hermes 0.22.5 `bf0203a7` from the zip, package `manifests/M5R_PILOT_PACKAGE.json` |
| `thinking-mode` | — | `native-default-record` or `approved-override` (with the exact request field) |
| `rq1-safe-isolation` | GPU uuids, reservation, model-store paths, ports (§2) | dedicated GPU, RQ2-only Ollama, separate model-store copy, RQ1 endpoints listed |

## 1. Layout and transfer

Same as the M5P checklist §B. Then run:

```sh
$PY -E scripts/m5p/verify_transfer.py results/pilot/transfer-verify.json   # must print "ok": true
```

## 2. RQ1-safe isolation (never touch RQ1's Ollama)

- [ ] **Ask the researcher for RQ1's Ollama endpoint(s), GPU(s) and model-store path(s). Do not guess.**
- [ ] Never start, stop, restart, reconfigure, pull into or unload an RQ1 server.
  - The pilot code cannot do any of these. It may only make GET `/api/version`, `/api/tags`, `/api/ps` and POST `/v1/chat/completions` requests, and only to the approved RQ2 endpoint.
- [ ] **Separate model-store copy:** copy the approved model's manifest and blobs into an RQ2-only directory. Never point `OLLAMA_MODELS` at RQ1's store, or inside it.
- [ ] **Start the RQ2 server yourself, as the pilot user,** on the reserved GPU and a **non-default port** (11434 is always refused), inside tmux:

  ```sh
  CUDA_VISIBLE_DEVICES=<RQ2_GPU_INDEX> OLLAMA_HOST=127.0.0.1:<RQ2_PORT> OLLAMA_MODELS=<RQ2_MODEL_STORE> \
  OLLAMA_CONTEXT_LENGTH=65536 OLLAMA_NUM_PARALLEL=1 ollama serve
  ```

  If this Ollama version ignores `OLLAMA_CONTEXT_LENGTH`, G2 fails. Stop: a derived Modelfile changes the model identity and needs approval.
- [ ] Copy `scripts/pilot/configs/isolation-evidence.TEMPLATE.json` to `results/pilot/isolation-evidence.json` and fill it in from real observations:
  - `nvidia-smi -L`;
  - the reservation id;
  - the ports;
  - the store paths.
- [ ] Before G0 and before every live gate, the runner checks this declaration against `/proc` and `nvidia-smi`:
  - the process on the RQ2 port is `ollama` with the declared `OLLAMA_MODELS`, `OLLAMA_NUM_PARALLEL=1` and `OLLAMA_CONTEXT_LENGTH` ≥ 65,536;
  - its process family uses only the reserved GPU;
  - no RQ1 process uses that GPU.
  - If anything is unmeasurable (for example the environment can't be read), the gate is refused.

## 3. Configure

```sh
cp scripts/pilot/configs/university-pilot.TEMPLATE.json scripts/pilot/configs/university-pilot.json
```

- Replace **every** `<...>`. Any placeholder left in makes the runner refuse.
- `endpoint.base_url` and `isolation.approved_rq2_endpoint` must be the same URL, with an explicit port and the path `/v1`.
- `isolation.prohibited_endpoints` must list RQ1's real endpoint(s). It may not be empty.
  - `localhost`, `127.x`, `::1`, `0.0.0.0` and this machine's own addresses all count as the same server.
- Record `sha256sum scripts/pilot/configs/university-pilot.json`. The run is bound to the config hash **and** to the code identity.
- **Never set `RQ1_VALID_UNSEEN_ACCESS`.**

## 4. Gates (one command at a time; read each report first)

Prefix every command with `nice -n 10`:

```text
$PY -E scripts/pilot/run_gate.py scripts/pilot/configs/university-pilot.json <GATE>
```

| Gate | Runs only if | M5R additions |
|---|---|---|
| G0 | code identity OK and the endpoint is safe | approvals present; isolation evidence valid and matching the measured server/GPU; digest equals the approved one |
| G1 | G0 PASS | unchanged (runs the M1, M3, M4A and M4B suites) |
| G2 | G1 PASS, plus live preflight | after the 20 probes, the **context/GPU/model preflight** (all must pass, or G2 FAILS): served context ≥ 64,000 and ≥ the configured `num_ctx`; model 100% on GPU (`size_vram` ≥ `size`); loaded digest = approved; **long-context sentinel** (~48K tokens) not truncated; GPU memory measured on the reserved GPU. Probe `finish_reason=length`, reasoning presence and malformed calls are recorded |
| G3 | G2 PASS | unchanged (scripted model + real ALFWorld) |
| G4 | G3 PASS, plus live preflight, **G2 preflight PASS**, and the loaded model re-checked | any effective skill mutation is `protocol_violation_skill_mutation` and FAILS G4; vetoed attempts are counted |
| G5–G8 | in order | G6/G7 re-check the loaded model like G4 |

**Other commands:**
- `--status` shows the run state. `--record-amendment "<reason>" "<approver>"` is only for an approved code change inside a run; otherwise start a new `run_id`.

**When to stop:**
- **On any REFUSED, FAIL or ERROR, stop** and copy `results/pilot/<run_id>/` off the machine.
- **A `protocol_violation_skill_mutation` means a guard failed. Stop and report it.**
