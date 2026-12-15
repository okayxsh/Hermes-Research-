# RQ2 workspace: inactivity-based skill archival in persistent LLM agents

This branch (`rq2/main`) holds the **RQ2 workspace** of the Hermes research project: the code, manifests, task lists, skill library and runbooks for the study
"When Should an Agent Forget? Evaluating Inactivity-Based Skill Archival in Persistent LLM Agents".

**No results exist yet.** The experiment has not been run. Everything under `tests/` and the synthetic or engineering checks in the code is validation of the tooling only, not scientific evidence. No held-out (`valid_unseen`) outcomes have been produced or are included here.

## Relation to RQ1
RQ1 (Hermes/ALFWorld recovery study) lives on `main` and the `*rq1*` branches of this repository. RQ2 reuses the RQ1 ALFWorld bridge (`bundles/rq1-bridge/`, a pinned copy) and the native skill library (`library/rq1-native-v1/`) but is otherwise independent. This branch is an orphan: it shares no history with RQ1 and changes nothing there.

## What is deliberately not here
The protocol drafts, statistical analysis plan, prespecified rules, preregistration package and the manuscript are withheld until the protocol is frozen and registered. Run logs and result artifacts, and the RQ1 input copies, are also not published.

## Start here
`RUNBOOK_UNIVERSITY_WSL.md` (clone-and-run on a GPU host) and `README.md` (workspace overview). Some documents reference files that exist only in the private workspace.
