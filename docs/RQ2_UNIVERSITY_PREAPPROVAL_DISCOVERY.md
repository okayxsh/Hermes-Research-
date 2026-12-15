# RQ2 university pre-approval discovery (Phase A) and the path to M6

- **Status:** current operational guide (M5S). Phase A is **read-only** and is **not** M6.
- **Order:** Phase A (discover) → human approvals → Phase B (set up the isolated server) → M6 gates G0–G8, following `docs/RQ2_M6_SAFE_EXECUTION.md`.

**Why a separate phase.** The model digest must be *measured* before anyone can approve it, yet G0 refuses to start without an approved digest. Phase A measures the facts without the pilot. It:
- never calls G0;
- never starts or contacts an Ollama server;
- never loads a model;
- never installs or copies anything;
- never touches `manifests/RQ2_APPROVALS.json`.

## 1. Before running anything

- Ask the researcher, in writing, for:
  - RQ1's Ollama endpoint(s) (host:port);
  - RQ1's GPU(s);
  - RQ1's model-store path(s);
  - any scheduler or reservation rules.

  **Do not infer these from what looks idle.**
- Treat port **11434** as RQ1's, or shared, unless the supervisor says otherwise. RQ2 never uses it.
- **Never run a bare `ollama` command** (`ollama list/ps/show/run/pull/--version`). Without `OLLAMA_HOST` these talk to `127.0.0.1:11434`, which is probably RQ1's server.
- Never call `/api/generate`, `/api/chat` or `/v1/chat/completions`. Each of them **loads the model onto a GPU**.

## 2. Run Phase A (as the pilot user, lowest priority)

**Option A: nothing is written on the workstation.** Stream the script over ssh from the laptop and keep the report on the laptop. The host name is whatever the administrator gives you; **not** `rq1-runpod`.

```sh
ssh <rq2-pilot-user>@<university-host> 'nice -n 19 python3 -I -B - --model gemma4:12b \
    --models-dir <RQ1_OR_SOURCE_MODEL_STORE> --alfworld-data <ALFWORLD_DATA_ROOT> \
    --hermes-src <EXISTING_HERMES_SOURCE_IF_ANY> --candidate-dir <PROPOSED_RQ2_ROOT_PARENT>' \
  < scripts/m5s/phase_a_discovery.py > results/phase-a/phase-a-<YYYYMMDD>.json
```

**Option B:** the RQ2 workspace is already on the workstation. Add `--rq2-workspace <path>`; this also checks the P/V game files and the Hermes zip hash. Redirect the report into **your own home**, never an RQ1 path.

**Optional flags:**
- `--ollama-client-version`: runs `ollama --version` with `OLLAMA_HOST=127.0.0.1:9`, so the CLI cannot reach a real server. It is skipped if anything listens on port 9.
- `--hash-model-blob`: re-hashes the model weights layer (a read of several GB).

**What the script does.** It:
- reads `/etc/os-release`, `/proc` (process names, owners, listening sockets, and a whitelisted subset of `OLLAMA_*`/`CUDA_*` environment variables where readable), systemd unit files and Ollama **manifests**;
- `stat()`s the blobs;
- runs `nvidia-smi` queries, `git --version`, `git -C <hermes-src> rev-parse HEAD`, and a package-version snippet per Python interpreter.

**What it never prints:** full command lines, or environment variables outside the whitelist.

**Tested on the laptop with a fake `/proc`, store and `nvidia-smi`** (`tests/m5s/test_m5s_discovery.py`, D01–D06):
- secrets are not printed;
- commands outside the allow-list are refused;
- no file is written;
- no HTTP or model call is made.

## 3. What to record from the report

| Fact | Report field | Needed for |
|---|---|---|
| Hostname, user, OS, WSL or not | `identity` | All |
| GPU UUID, PCI bus ID, model, memory; processes per GPU; whether PIDs are visible | `gpus.devices`, `gpus.compute_apps`, `gpus.pid_visibility` | Isolation approval; `placement_mode` |
| Ollama processes: owner, subcommand, whitelisted environment (`OLLAMA_HOST`, `OLLAMA_MODELS`, `CUDA_VISIBLE_DEVICES`), listening ports | `ollama_processes`, `listening_tcp`, `ollama_systemd_units` | Prohibited endpoints; RQ1 store paths |
| `gemma4:12b` **manifest SHA-256**; weight-layer digest; blobs present; match against RQ1's records (`6114515d…`, `4eb23ef1…`) | `target_model` | Model-identity approval |
| Python interpreters and versions of `openai`, `httpx`, PyYAML, `ruamel.yaml`, `snowballstemmer`, `alfworld`, `textworld` | `pythons` | Packaging approval; missing dependencies |
| Hermes source HEAD (expected `bf0203a7…`) and RQ2 zip hash | `hermes` | Packaging approval |
| ALFWorld root, `json_2.1.1` splits, P and V game files present | `alfworld` | G0 readiness. The data identity (`41e62268…40e4`) is computed at G0 |
| Free disk space at the proposed RQ2 root | `identity.disk_free_gib` | Separate model-store copy (several GB) |

**How to read the results:**
- A GPU marked `appears_idle` is **not** a reservation. A reservation is a written agreement or scheduler job, with a reference.
- If `gpus.pid_visibility` says some PIDs are not visible, `placement_mode: process` may be impossible. See `docs/RQ2_M6_SAFE_EXECUTION.md` §3.
- **Digest:** the manifest SHA-256 is expected to equal the `digest` that an Ollama server reports for the model in `/api/tags`. Phase B confirms this before G0.
  - Ollama's 12-hex `ollama list` IDs are prefixes of that digest.
  - Compare RQ1's recorded values with **both** the manifest SHA and the weight-layer digest.
  - The source of RQ1's `6114515d…` value is "user-reported 2026-10-30" and is **unverified**.

## 4. Approvals (humans only: the researcher or a coauthor, e.g. Hani)

Add entries to `manifests/RQ2_APPROVALS.json` using its `entry_format`. **Tools never write these entries.**

| Area | What the decision must contain | Machine-checked? |
|---|---|---|
| `model-identity-and-context` | Tag `gemma4:12b`; the full 64-hex digest from Phase A; served context ≥ 64,000 (65,536 proposed) | The digest in the pilot config must equal the server's `/api/tags` and `/api/ps` digest (G0, G2, G4/G6/G7). The approval text itself is not parsed |
| `hermes-source-and-packaging` | Hermes 0.22.5 `bf0203a7`, run from `.cache/hermes-bf0203a7.zip`, pilot package `manifests/M5S_PILOT_PACKAGE.json` (identity `929b7aff…`) | Code identity is checked on every invocation |
| `thinking-mode` | `native-default-record` or `approved-override` plus the exact request field | The config's policy value |
| `rq1-safe-isolation` | **The full GPU UUID verbatim**; the reservation reference; the RQ2 port (not 11434); the RQ2 model-store path (a separate copy); RQ1 endpoints; and `binding-and-delta` if that placement mode is approved | **Yes:** G0 and every live gate refuse unless the decision text contains the UUID (and the mode, if binding-and-delta) |

## 5. Phase B: set up the isolated server (only after the approvals above)

1. **Separate model store.** Copy the approved manifest and the blobs it lists into the RQ2-only directory. Re-hash each blob: `sha256sum` must equal the file name. Never point `OLLAMA_MODELS` at RQ1's store, or inside it.
2. **Start the RQ2 server** yourself, in tmux, as the pilot user. Use the approved UUID, not an index:

   ```sh
   CUDA_VISIBLE_DEVICES=<APPROVED-GPU-UUID> CUDA_DEVICE_ORDER=PCI_BUS_ID \
   OLLAMA_HOST=127.0.0.1:<RQ2_PORT> OLLAMA_MODELS=<RQ2_MODEL_STORE> \
   OLLAMA_CONTEXT_LENGTH=65536 OLLAMA_NUM_PARALLEL=1 ollama serve
   ```

   - This is the only `ollama` invocation in the procedure, and its host is explicit.
   - Starting the server loads no model.
3. **Confirm with explicit-URL GETs only** (none of them load a model):

   ```sh
   RQ2=http://127.0.0.1:<RQ2_PORT>
   curl -s $RQ2/api/version
   curl -s $RQ2/api/tags    # the digest of gemma4:12b must equal the Phase A manifest SHA and the approved digest
   curl -s $RQ2/api/ps      # must list no loaded model
   ```

   If the digest differs: **stop**. Do not edit the approval.
4. **Fill in the evidence and config:**
   - `results/pilot/isolation-evidence.json` from `scripts/pilot/configs/isolation-evidence.TEMPLATE.json`: UUID, reservation, ports, stores, `placement_mode`.
   - The pilot config from `university-pilot.TEMPLATE.json`: approvals IDs, `approved_digest`, endpoint, prohibited endpoints.

## 6. Then M6

Follow `docs/RQ2_M6_SAFE_EXECUTION.md`. GPU residency is verified **only at G2**, around the first controlled load. G0 verifies the **binding** (`CUDA_VISIBLE_DEVICES` equals the approved UUID), not residency.
