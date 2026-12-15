# RQ2 M6 safe execution guide (M5S, current)

- **Supersedes for execution:**
  - `docs/UNIVERSITY_M6_PREFLIGHT_CHECKLIST.md` (M5R);
  - `docs/UNIVERSITY_GPU_PILOT_CHECKLIST_M5P.md`;
  - `docs/UNIVERSITY_GPU_PILOT_CHECKLIST.md` (M5A);
  - §2–§3 of `protocol/RQ2_GPU_PILOT_SPEC.md`.

  Those files are kept unchanged as records, each with a supersession notice at the top.
- **Prerequisite:** Phase A and Phase B in `docs/RQ2_UNIVERSITY_PREAPPROVAL_DISCOVERY.md`, plus all four approvals recorded by a human.
- **M6 is a bounded engineering pilot on pool P only.** It produces no scientific estimate.

## 0. Laptop-side runs (CPU only)

Run one process at a time, at Idle priority, on 2 logical CPUs. From PowerShell:

```powershell
$p = Start-Process -FilePath <python3.14> -ArgumentList @('-E','-B',<script>,<args...>) -WorkingDirectory <rq2-workspace> `
     -NoNewWindow -PassThru -RedirectStandardOutput <out> -RedirectStandardError <err>
$p.PriorityClass = 'Idle'; $p.ProcessorAffinity = 3; $p.WaitForExit()
```

## 1. Fixed parameters (PROPOSED values; approvals decide)

| Item | Value |
|---|---|
| Hermes | 0.22.5 `bf0203a794a07aac3ff764972ab9087baa4e4f4e`, from `.cache/hermes-bf0203a7.zip` |
| Pilot code identity | `manifests/M5S_PILOT_PACKAGE.json`, `929b7aff…` (35 files). Every gate refuses on mismatch |
| Model | `gemma4:12b`, with the full 64-hex digest approved after Phase A |
| Context | Served context ≥ 64,000 (Hermes floor). Proposed and configured `num_ctx` **65,536**, served via `OLLAMA_CONTEXT_LENGTH=65536`. **32,768 is invalid** (Hermes refuses it; M5P A8a) |
| Server | A **dedicated RQ2 Ollama** process started by the pilot user; non-default port; `OLLAMA_NUM_PARALLEL=1`; `OLLAMA_MODELS` = the separate RQ2 store; `CUDA_VISIBLE_DEVICES` = **the approved GPU UUID** |

## 2. Command hygiene (every live command names the RQ2 endpoint)

- Define the endpoint once and use only it:

  ```sh
  RQ2=http://127.0.0.1:<RQ2_PORT>
  ```

  `<RQ2_PORT>` is never 11434. The runner refuses 11434, placeholders, and any RQ1 endpoint.
- **Allowed manual requests:**
  - `curl -s $RQ2/api/version`
  - `curl -s $RQ2/api/tags`
  - `curl -s $RQ2/api/ps`
- **Never:**
  - a bare `ollama …` command, which defaults to 11434;
  - `ollama pull`, `rm`, `stop` or `run`;
  - any request to an RQ1 endpoint;
  - `/api/generate` or `/api/chat` by hand.
- If you must use the CLI for diagnosis, prefix it with `OLLAMA_HOST=127.0.0.1:<RQ2_PORT>`. Never load a model by hand: the runner performs every load, so placement can be verified around it.
- `RQ1_VALID_UNSEEN_ACCESS` must stay unset.

## 3. Positive GPU placement (M5S; `src/pilot/gpu_placement.py`)

**What is verified, and when:**

| When | Verified | Not verifiable |
|---|---|---|
| G0 and every live gate (before any load) | The approved UUID is a full `GPU-…` UUID (no index, no MIG); it is not an RQ1 GPU; it appears verbatim in the `rq1-safe-isolation` approval; the RQ2 server's `CUDA_VISIBLE_DEVICES` **equals exactly that UUID** | **Residency.** No model is loaded at G0 |
| **G2** (first controlled load) | A snapshot (`nvidia-smi` per-GPU memory and processes, `/proc`, `/api/ps`) is taken **before** the first probe and **after** the probes and sentinel. Residency on the approved UUID is verified (modes below). The result is a mandatory check inside the G2 context/GPU preflight, alongside served context ≥ 64,000 and ≥ `num_ctx`, `size_vram ≥ size` (no CPU offload), loaded digest = approved, and the long-context sentinel | — |
| Before G4, G6, G7 | Model still loaded: same server process as at G2, still resident, still bound. **Model unloaded since G2:** the runner's 1-token warm-up is treated as a new controlled load, with residency re-verified from before/after snapshots. Evidence is written to the gate report (`pre_gate_placement_evidence`) | — |

**Modes** (`placement_mode` in the isolation evidence; it must be covered by the isolation approval):
- **`process` (default; preferred).** `nvidia-smi --query-compute-apps` must show a process from the RQ2 server's process family:
  - on the approved UUID;
  - holding ≥ 0.9 × the model's `size_vram`;
  - with no RQ2 process on any other GPU;
  - and with no foreign process on the approved GPU.

  An empty process list, or PIDs from another namespace, means **FAIL**. Process lists that are empty or in another namespace were exactly how M5R's check passed vacuously.
- **`binding-and-delta`.** Use only if Phase A showed PIDs are not visible, and only if the approval decision names this mode. All of these must hold:
  - the UUID binding;
  - the model is not loaded before the load;
  - the approved GPU is at most 1,024 MiB busy before it;
  - its memory rises by at least 0.9 × `size_vram`;
  - every other GPU, **including RQ1's**, changes by no more than 512 MiB during the load;
  - no foreign visible process is on the approved GPU.

  **A memory change alone is never accepted.** Because RQ1's GPUs must stay quiet during the load window, run G2 when RQ1 is not starting or stopping jobs. A FAIL here is the safe outcome.
- **Unload timer.** Ollama unloads idle models after its keep-alive period. A reload before G4/G6/G7 is fully re-verified, so either default behaviour is safe. Optionally start the server with `OLLAMA_KEEP_ALIVE=24h` to avoid reloads; this is a server setting and does not change the model's identity. The runner never unloads or reloads a model except through that verified warm-up.
- **Residual limit (disclose).** In `binding-and-delta` mode, attribution relies on the UUID binding plus a quiet machine. Exclusive access to the GPU comes from the reservation itself, not from measurement.

## 4. Gate sequence (one command at a time; read each report first)

```text
nice -n 10 $PY -E scripts/pilot/run_gate.py scripts/pilot/configs/university-pilot.json <G0|G1|...|G8>
```

| Gate | Requires | Live? |
|---|---|---|
| G0 | Code identity; endpoint safety; approvals (4 areas); isolation evidence vs measurement; **GPU binding**; digest = approved; ALFWorld 0.4.2; data identity; P and V loadable | No inference |
| G1 | G0 PASS. M1/M3/M4A/M4B suites | No |
| G2 | G1 PASS + live preflight. 20 probes + **context/offload/digest/sentinel + positive placement** | **First load** |
| G3 | G2 PASS. Scripted model + real ALFWorld | No |
| G4 | G3 PASS + G2 preflight PASS (including placement) + pre-gate re-check | Yes |
| G5 | Descriptive (skill use) | — |
| G6 | Re-check; runtime and seed agreement | Yes |
| G7 | Re-check; kill/resume | Yes |
| G8 | RQ1 fingerprints unchanged | No |

## 5. Stop rules

Stop and copy `results/pilot/<run_id>/` off the machine on:
- any REFUSED, FAIL or ERROR;
- any `protocol_violation_skill_mutation`;
- any placement FAIL;
- any change on an RQ1 GPU or process;
- a digest mismatch.

**Never work around a refusal.** A changed configuration or code needs a new `run_id`, or an approved and attributed amendment.

## 6. After the pilot

Bring back the pilot reports. These are inputs for the decisions in `manifests/M5S_ACTION_AND_DECISION_MATRIX.json`:
- throughput (G6), the infrastructure rate (G4), and skill-load behaviour (G5);
- served context and VRAM;
- placement evidence;
- auxiliary or compression calls.

No V, S or H work starts before the protocol is frozen.
