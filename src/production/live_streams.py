"""M7E production live streams: the M7D LiveStreamRunner (itself the committed M7B StreamRunner) with two fixes.

M7E review findings closed here:
  F4  the M7B stream home is written with the M7B HOME_CONFIG (no model keys): a production stream would have run
      Hermes with default streaming and WITHOUT ollama_num_ctx/context_length, i.e. a different served context than V/H
      (a confound) or Hermes's context-floor refusal. The stream home now gets exactly the evaluation homes' config
      (pilot.model_adapter.hermes_config_yaml for the worker's endpoint + the two plugins), its hash is part of the
      stream BINDING, and every resume re-verifies the file byte-for-byte (a changed config stops the resume);
  F5  the scripted SkillAwareMock was built for every live episode; now it exists only for injected (synthetic) clients.
Inherited unchanged from M7B: init from the committed FULL state, native skill usage + virtual clock per event, genuine
curator passes (apply_automatic_transitions) between events, the stream guard (an unauthorised mutation STOPS the
stream and rolls back to the last checkpoint), the hash-chained checkpoints (crash recovery restores the committed
state and records interrupted attempts as aborted), one stream per runner and per claim (sequential episodes).
Release hardening: a confirmatory stream (experimental stream configuration, or any real production backend) needs a
FreezeVerification issued by production.protocol_freeze.require() for this stream configuration. It is checked BEFORE
the runner is built, so nothing is written. Its attestation is part of the stream binding, so a stream started under
another freeze cannot resume. The backend's own pre-episode gate checks the freeze again before every episode.
"""
from __future__ import annotations

from pathlib import Path

from corpus.state_manifest import sha256_bytes
from production.backends import BackendRefused, WorkerHalt
from production.stage_backend import make_policy
from production.streams import LiveStreamEpisode, LiveStreamRunner
from streams.stream_runner import StreamError

STREAM_PLUGINS = ("rq2-alfworld", "rq2-library-guard")


class LiveStreamEpisodeE(LiveStreamEpisode):
    def run(self, *, event: dict, attempt_id: str, home, clock, fail_after_views=None) -> dict:
        from pilot import driver as DR
        from pilot.model_adapter import CallRecorder
        perr = self.b.pre_episode_errors()
        if perr:
            raise WorkerHalt(f"pre-episode guard failed in a live stream: {perr[:3]}")
        env_task, split = self.b.env_task({"task_id": event["task_id"]})
        spec = DR.PilotEpisodeSpec(episode_id=attempt_id.replace(":", "__"), condition="stream", env_task_id=env_task,
                                   split=split, seed=0, action_limit=self.budgets["action_limit"],
                                   max_iterations=self.budgets["max_iterations"], virtual_time=clock.now(),
                                   run_id=attempt_id.split(":")[0], phase="M7E-stream",
                                   identities={"stream_event": event["event_id"], "demand_family": event["family"]})
        policy = make_policy(self.b, self.corpus.members(event["family"]))
        factory = self.b.main_factory(policy)
        if not self.b.synthetic and factory is not None:
            raise BackendRefused("production live stream produced a model factory: only Hermes's own client may run")
        r = DR.run_pilot_episode(spec, bridge=self.bridge, conditions=self.cond, skill_usage=self.n.su,
                                 clock_cls=self.n.VirtualClock, out_dir=self.out, ckpt=self.ckpt, cwd=self.cwd,
                                 endpoint=self.b.endpoint, recorder=CallRecorder(), model_label=self.b.model_label,
                                 data_class=self.b.data_class, main_factory=factory,
                                 skills_root=Path(home) / "skills", library_guard=None)
        return {"mode": "agent-live", "selection": "model" if policy is None else "scripted-mock (SYNTHETIC)",
                "backend": {"kind": self.b.kind, "synthetic": self.b.synthetic, "model_label": self.b.model_label},
                "hermes_task_id": spec.task_id(1), "demand_family": event["family"], "task_id": event["task_id"],
                "discovered": len(r["skills_listed"] or []), "viewed": [{"skill": v["name"], "success": v["success"],
                                                                    "dedup_stub": v["dedup"]} for v in r["skills_viewed"]],
                "outcome": r["verified_outcome"], "env_backend": r["env_backend"],
                "token_usage": {"source": self.b.token_source, **r["model_call_stats"]["tokens"]},
                "usefulness": "not measured in streams (requires removal contrasts)"}


class LiveStreamRunnerE(LiveStreamRunner):
    def __init__(self, *a, backend, budgets: dict, freeze=None, **k):
        from production import protocol_freeze as PF
        scfg = a[3] if len(a) > 3 else k.get("stream_cfg")
        confirmatory = (getattr(scfg, "designation", None) == "experimental"
                        or (backend.kind == "production" and not backend.synthetic))
        if confirmatory:
            ferr = PF.runner_errors(freeze, stream_config_sha256=getattr(scfg, "config_sha256", None))
            if ferr:
                raise PF.FreezeRefused(f"live stream refused: {ferr[0]}")
        super().__init__(*a, backend=backend, budgets=budgets, **k)
        if backend.kind == "production" and getattr(backend, "stage", None) != "streams":
            raise ValueError("a live stream needs a StageBackend bound to the streams stage (train split only)")
        from pilot.model_adapter import hermes_config_yaml
        self.home_config = hermes_config_yaml(backend.endpoint, STREAM_PLUGINS).encode("utf-8")
        self.binding["home_config_sha256"] = sha256_bytes(self.home_config)
        if confirmatory:
            self.binding["protocol_freeze"] = freeze.attestation

    def _write_home(self):
        super()._write_home()
        (self.home / "config.yaml").write_bytes(self.home_config)

    def _restore(self, ck: dict) -> dict:
        out = super()._restore(ck)
        p = self.home / "config.yaml"
        if not p.exists() or p.read_bytes() != self.home_config:
            raise StreamError("stream home config.yaml differs from the bound configuration (model/context keys)")
        return out

    def _executor(self):
        from streams import stream_guard as G
        return LiveStreamEpisodeE(self.backend, self.n, self.corpus, self.dir / "episodes", str(self.dir / "cwd"),
                                  lambda: G.layout_sha(G.snapshot(self.home / "skills", self.corpus.slugs)["layout"]),
                                  self.budgets)
