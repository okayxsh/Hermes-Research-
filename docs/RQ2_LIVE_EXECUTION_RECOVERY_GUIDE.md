# RQ2 live execution: failure and recovery guide (M7E)

For: the operator on the AIPC. Principle: **stop, preserve, report, then recover with evidence.**

Never:
- delete a claim, lock, checkpoint, attempt or result by hand;
- release work because a heartbeat or a timeout expired;
- re-run a scientific failure to get a better outcome.

Command syntax: [RQ2_AIPC_COMMAND_REFERENCE.md](RQ2_AIPC_COMMAND_REFERENCE.md).

## What the system guarantees (verified on synthetic runs; not yet on the AIPC)

| Mechanism | Guarantee |
|---|---|
| Exactly-once commits | A unit (one V/H episode) is committed once. Its claim file is created exclusively, its result is hash-checked against its commit marker, and any re-run of a committed unit is skipped |
| Sequential streams | One stream replicate = one claim = one process. Episodes and curator passes run strictly in order, with each step committed into a hash-chained checkpoint |
| Halt before harm | A worker whose model is not resident, whose GPU placement cannot be verified, or whose GPU disappeared stops **before** the next episode (exit 4). Nothing is committed for that unit; the claim is kept |
| Complete means verified | `status` re-verifies every stage from disk. A partial experiment never shows `complete` |

## Situations

| Situation | What you see | Do this |
|---|---|---|
| Planned pause | You pressed Ctrl-C between episodes | Rerun the same `worker` command with `--recover`. The interrupted attempt is recorded as aborted and the unit runs again (an infrastructure attempt) |
| Worker halted (exit 4) | `"halted": "pre-episode guard failed ..."` | 1. Check `nvidia-smi` and `curl -s $RQ2/api/ps` (the RQ2 port only).<br>2. If the GPU is gone or busy, stop and tell the researcher.<br>3. If the model was unloaded, restart the RQ2 server so the next load is verified.<br>4. Rerun the command with `--recover` |
| Crashed worker, same host | Process gone, claim remains | `release ... --evidence '{"kind":"process-gone"}' --by <name>` on that host. This is checked against the recorded pid and start time and is refused if the process still lives. Then any approved worker continues |
| Worker exited mid-episode with no traceback (known unresolved risk R1, [RQ2_RELEASE_RISKS.md](RQ2_RELEASE_RISKS.md)) | No JSON result, nothing new in `runtime/logs/<worker>-<stage>.err`, claim remains | 1. Copy the `.err` log, the exit code, `dmesg -T \| tail -50` (OOM killer) and `nvidia-smi` output into the run notes.<br>2. Rerun the same command with `--recover`; the attempt is recorded as aborted (an infrastructure attempt).<br>3. If it is the 2nd time on one worker or the 3rd in total, stop all workers and report before continuing (prespecified rule) |
| Lost node or other host | Cannot inspect the process | Ask the researcher for an attestation. `release ... --evidence '{"kind":"operator-attestation","operator":"<name>","utc":"<UTC>","statement":"<host> pid <pid> is stopped because ..."}' --by <name>` |
| Stream interrupted | Stream `in-progress`, no worker running | Same worker id: rerun `worker streams ... --recover`. Lost worker: release `--item stream:r<k>` with evidence, then another worker continues. The stream resumes from its last committed checkpoint |
| Stream STOPPED | `STOPPED` marker (`protocol_violation_skill_mutation`) | **Do not restart it.** Copy the stream directory off the machine. The researcher decides (it counts as a protocol deviation) |
| Binding changed | `experiment binding changed ([...])` | Code or configuration differs from the bound run. Restore the bound files. A real change needs a new `experiment_id` and new approvals |
| Checkpoint or result corrupted | `checkpoint chain invalid` / status `invalid` | Stop. Copy the experiment directory off the machine. Do not repair it by hand |
| Held-out refused | `heldout-check` / `worker heldout` says `REFUSED` | Read the error list: missing pilot evidence, freeze, A9, task file, identity or lineage. Only the researcher can resolve these |
| Freeze voided | `the protocol freeze does not verify` … `no recorded protocol-freeze approval names experiment <id> and the current freeze hash` after the freeze was recorded (every `build`/`worker`/`export` refuses, exit 3) | A frozen input changed. Do not edit anything back by hand. Report the old and new `freeze-manifest` output; only the researchers can record an amendment and a new freeze (a reported deviation) |
| Freeze not yet valid | `freeze-manifest` verdict `NOT FROZEN`; a confirmatory command refuses with `does not verify` before the freeze | Expected until stage E step 9. Report the listed errors (missing rules file, configuration approval, pilot evidence or freeze approval). Never start a confirmatory stage another way |
| Register refused | `approvals register unusable`, `stale or contradictory protocol freeze`, or `appears N times` | The register is malformed or holds conflicting freeze approvals. Do not touch it; only the researchers correct it by adding (never editing) entries, e.g. a same-day re-freeze naming `supersedes <id>` |
| Stage `unfrozen` | `status` shows `unfrozen` with a detail such as `no protocol-freeze stamp`, `was edited after this stage ran under it` or `no longer the standing freeze` | Those outputs never count. Do not delete or re-stamp anything. Copy the experiment directory off the machine and report; the researchers decide (a new freeze and re-run, or a reported deviation) |
| RQ1 activity changes | An RQ1 GPU or process changed during RQ2 work | Stop every RQ2 worker. Report to the researcher before doing anything else |
| Missing dependency | `deps` verdict `NOT READY` | Do not install substitutes. Report the exact package and version |

## After any incident

Record what happened, the exact command, its JSON output and the time (UTC) in the run notes.

Before continuing, run:
- `rq2.sh status`;
- `rq2.sh verify --deployed`. Once approvals exist it reports `manifests/RQ2_APPROVALS.json` under `deployed_files.mutable_records` as `changed since deployment`. That is expected; any entry in `failed` is not.
