# RQ2 scientific decisions and approvals: checklist (M7E)

For: the researcher and Hani (co-author). Prepared by engineering; **nothing here is approved**.

Each decision is recorded by the researcher as an entry in `manifests/RQ2_APPROVALS.json`, with these fields:

| Field | Content |
|---|---|
| `id` | |
| `area` | |
| `approver` | |
| `date` | |
| `decision` | Names the exact hash or identity printed by `rq2ctl` |

The tools refuse placeholders (`<…>`), missing dates and approvals filed under the wrong area. IDs in brackets refer to `manifests/M5S_ACTION_AND_DECISION_MATRIX.json`.

## 1. Decisions that can be made now (no AIPC needed)

| Decision | Recommended default | Tradeoff | Recorded as |
|---|---|---|---|
| Research-question scope [D-RQ, D3, D4] | Narrowed claim: family coverage plus archival-state impact on H. "Low-frequency" means low native activity, with demand reported separately. Coverage-loss error = a family wiped out AND its within-family value has a lower 95% bound > 0 | A narrower contribution, in exchange for honest per-unit imprecision | protocol text (freeze) |
| Hermes identity [D1] | 0.22.5 `bf0203a7` from the verified zip, with the amended pilot package | 0.21.2 uses different archival thresholds | `hermes-source-and-packaging` |
| Python environment (new in M7E; corrected at the release checkpoint) | One Python 3.14 venv with 64 exact packages: the 17 Hermes pins plus `deploy/requirements-rq2-py314.txt`. Three overrides of RQ1's lock: **spaCy 3.8.18** (3.8.14 has no cp314 wheel), and **confection 1.3.4 / weasel 1.0.1** (required by spaCy 3.8.18). These were accepted on 2026-11-29 as **candidates for controlled compatibility testing**, which is not approval to install and not certification. Seven shared packages take Hermes's versions. `fast-downward-textworld` and `jericho` are built from source. Full detail, including the install, validation and failure-recovery procedure and the contingency if Python 3.14 cannot host ALFWorld: [RQ2_DEPENDENCY_APPROVAL_SHEET.md](RQ2_DEPENDENCY_APPROVAL_SHEET.md) | ALFWorld has run on 3.11 only (in RQ1). Every contingency (sheet §9) is a new researcher decision with its own packaging approval | `hermes-source-and-packaging` (name the requirements-file hash) |
| BLANKED placebo [D-BLANK] | The fixed sentence "This skill entry intentionally contains no procedural guidance.", repeated to the body's length | Its wording may shift behaviour; disclosed as a placebo control | `library-state-config` |
| Protected skills (library-state `protected`) | None (`[]`). Every skill is subject to native archival | Protecting skills would change the policy under test | `library-state-config` |
| Imported-skill rules [D5/D6] | Record as approved (already implemented) | — | protocol text |
| Skill-loading prompt [D15] | The native Hermes system prompt only | If G5 shows ~0 loads, NATIVE ≈ EMPTY (a degenerate study): decide at G5 | protocol text |
| Library immutability [A13] | Keep the `skill_manage` veto and the integrity guards; disclose them | Removes the native patch channel | protocol text |
| Archival coverage definitions | A family or group is "lost" only when every member is unavailable. Exact (hypergeometric) quantities are reported separately from simulated ones. No value-at-risk sums; no individual-skill importance | Conservative, and misses partial losses | `analysis-config` |
| Missing data [D12-missing] | K = 2 extra attempts for infrastructure failures only; the first valid outcome counts; worst/best bounds; 2 pp differential-missingness flag; `replicate_completeness: all` | A higher K adds runtime; never retry a scientific failure | `evaluation-config`, `analysis-config` |
| Statistical hierarchy [D12] | Option A: gate on FULL−EMPTY (H), then Holm over {Q2a NATIVE−FULL, Q2b NATIVE−RANDOM_K, Q1}. CR1 over templates with t(G−1); studentised sign-flip p | Option B adds FULL−BLANKED in fixed sequence, at a cost in power | `hypothesis-hierarchy` |
| Equivalence [EQ-opt] | None (superiority plus CIs) | Would need a margin and a justification; likely unattainable | (none) |
| Gating of add-ons by V results [D-SCOPE] | (a) budget only | (b) saves GPU time but is outcome-dependent | protocol text |

## 2. Decisions that need university discovery (stage A)

| Decision | Default | Recorded as |
|---|---|---|
| GPU allocation [D13-GPU] | 1–4 GPUs, each reserved for RQ2 by its full UUID. One RQ2 Ollama server per GPU, on a non-11434 port, with its own model store. Name every worker id, UUID and endpoint | `gpu-allocation` and `rq1-safe-isolation` |
| RQ1 resources to avoid | Explicit lists of RQ1 GPU UUIDs, endpoints and model stores (in `workers.json` → `rq1`) | `rq1-safe-isolation` |
| Model identity [D2] | `gemma4:12b`, with the full 64-hex manifest digest read from the RQ2 store | `model-identity-and-context` |
| Written GPU reservations | Only written reservations count as capacity (`reservations.json`) | (input to `budget`) |

## 3. Decisions that need M6 pilot evidence

| Decision | Evidence | Default |
|---|---|---|
| Context window [A8a/b] | G2 served context, offload and VRAM | `num_ctx` 65,536 via `OLLAMA_CONTEXT_LENGTH`; 32,768 is invalid (Hermes floor) |
| Thinking mode [A8c] | G2 probes (reasoning or length truncation) | `native-default-record`; override only if G2 shows a problem (`thinking-mode`) |
| Workload intensity λ [D7a–d] | G4/G6 throughput → `rq2ctl scenarios` / `budget` | 90 virtual days, a curator pass every 7 days, λ by the budget rule (largest of 0.5/1/2 that fits), never tuned to archival |
| Seeds s [D13-REPL] | G6 seed agreement | s = 1 unless G6 shows nondeterminism |
| Skill-loading viability [D15] | G5 skill-load rates | Proceed only if NATIVE can differ from EMPTY |

## 4. Uses of valuation (V) evidence: fixed before the freeze, applied without new decisions

Revised at the release checkpoint: V runs **after** the freeze, so nothing in this section may be decided from V results. Each item is a rule written before the freeze and applied mechanically.

| Item | Prespecified rule (default) |
|---|---|
| Archived-set value add-on (V on NATIVE/RANDOM states) | Only if the frozen budget condition holds after the confirmatory stages, never because of the V results [D-SCOPE (a)]. Option (b) is outcome-dependent and would itself have to be a written rule before the freeze |
| Family-value inputs to Q1 | Family values from V (template CIs plus bootstrap) feed the Q1 conditional-randomisation test unchanged |

## 5. Decisions required before the protocol freeze (end of stage E, before ANY confirmatory run)

The freeze now precedes base states, valuation, streams and held-out. It previously preceded only held-out.

| Item | How |
|---|---|
| Replicates and random draws [D13-REPL] | R = 3 (policy-level inference has only 2 df), D = 1 (D = 2 if the budget allows). Changing R is a design decision, never a deadline shortcut, and it cannot change after the freeze |
| All configuration hashes | `rq2ctl config --bind` prints them. Record `experiment-config`, `evaluation-config` (V and H), `stream-config`, `library-state-config` and `analysis-config`, each naming the full 64-character hash. A shortened hash, or one embedded in a longer string, does not count. The experiment configuration must keep `"protocol_freeze": "required"` |
| Adaptive rules (§6) | Write the decided rules to `protocol/RQ2_PRESPECIFIED_RULES.md`. Every file under `protocol/` is inside the freeze hash. The code refuses to freeze without this file, or while it still contains `TODO`, `TBD` or `PLACEHOLDER` |
| H task file | `rq2ctl tasks heldout` writes it and prints its counts and hash (from the recorded M5A held-out identifiers; nothing is opened). Built **before** the freeze, because the freeze covers it |
| Held-out index identity in `deploy.json` | Proposed: RQ1's recorded `1fed84c7…`. It is frozen here and checked against the real data when H opens; a mismatch makes H refuse (§6) |
| **Protocol freeze** | `rq2ctl freeze-manifest` prints `freeze_sha256`, covering protocol files, configurations, task files, packages, the pilot, the model and the data identities, R and D. Record `protocol-freeze`. The decision must name **the `experiment_id` and the full `freeze_sha256`**, with the UTC time. Re-run `freeze-manifest`: it must print the same hash and `"verdict": "FROZEN"`. Any later change voids it, and every confirmatory command then refuses. **Amend** by adding a new approval for the new hash; never edit the old one. A later date supersedes automatically; a same-day amendment must name the superseded approval's id. Stages that ran under the old freeze show `unfrozen` |

## 6. Adaptive decisions that must be prespecified (written before the freeze)

All defaults are **PROPOSED**; nothing here is approved. Each rule is the only way the run may adapt after the freeze.

| Situation | Proposed rule | Tradeoff |
|---|---|---|
| Fewer workers than stream replicates | Streams run in waves in replicate order; scheduling never changes tasks, seeds or virtual clocks | Longer calendar time |
| Worker or GPU lost | Evidence-based release; remaining workers continue; no worker added mid-run (the binding fixes the roster) | Lost capacity is not replaced |
| Infrastructure failure | K = 2 extra attempts, first valid outcome counts; scientific failures never retried; 2 pp differential-missingness flag | — |
| Worker exits without a traceback (risk R1) | Infrastructure failure, recovered; stop and investigate after 2 on one worker or 3 in total | May pause the run |
| Stream `STOPPED` (unauthorised skill mutation) | Never restarted; a deviation; the researchers decide and it is reported | — |
| Add-on [D-SCOPE] | Budget condition only; exploratory; never conditional on outcomes | Option (b) would save GPU time but is outcome-dependent |
| Deadline shortfall | No mandatory condition cut, no R reduction after the freeze; report as incomplete, or a dated amendment reported as a deviation | An incomplete study may be the honest outcome |
| Held-out identity mismatch | H refuses; amendment plus a new freeze, reported as a deviation | — |
| Any other change to a frozen input | Voids the freeze; amendment plus a new freeze, disclosed | — |

## 7. Held-out access (after RANDOM-k, immediately before H)

| Item | How |
|---|---|
| **A9 held-out authorisation** | `rq2ctl heldout-check` prints the H plan hash and the H task-file hash (it stays `REFUSED` until A9). Record `a9-valid-unseen-access`. Its decision must name the full H plan hash, H task-file hash and held-out index identity, each as an exact 64-character value. A9 authorises data access; it is not a protocol decision, and the confirmatory freeze never requires it |
| Check | `rq2ctl heldout-check` must print `AUTHORISABLE` before any H worker starts. It also re-verifies that the freeze still matches |

The M6 pilot never needs the freeze or A9. The freeze includes the finished pilot.
