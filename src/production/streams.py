"""Live-model longitudinal streams (M7D): the committed M7B StreamRunner with a backend-driven episode executor.

M7B's StreamRunner (schedule, curator passes, stream guard, checkpoints, terminal record) is reused unchanged; only the
per-event episode differs: a genuine Hermes AIAgent episode through the pilot driver against the worker's backend
(approved endpoint + real ALFWorld train split in production; injected transport + fixture in tests). The stream config
keeps episode.mode "agent-scripted" + selection_policy "none" (the M7B schema); the record of every episode says
mode "agent-live" and names the backend, so a live stream is never mistaken for a scripted one. Episodes of one
stream stay strictly sequential (one StreamRunner, one claim). A failed pre-episode guard halts the stream before the
episode (StreamRunner's checkpoint/attempt log make it resumable after recovery).
"""
from __future__ import annotations

from pathlib import Path

from evaluation.mock_policy import SkillAwareMock
from production.backends import WorkerHalt
from streams.episodes import _NoResetConditions
from streams.stream_runner import StreamRunner


class LiveStreamEpisode:
    mode = "agent-scripted"                          # StreamRunner sets HERMES_HOME for this mode (plugins load from it)

    def __init__(self, backend, native, corpus, out_dir: Path, cwd: str, fingerprint, budgets: dict):
        from pilot.outcomes import PilotCheckpoint
        self.b, self.n, self.corpus = backend, native, corpus
        self.out = Path(out_dir)
        self.out.mkdir(parents=True, exist_ok=True)
        self.bridge = backend.bridge(self.out / "env-logs")
        self.ckpt = PilotCheckpoint(self.out / "pilot-checkpoint.json")
        self.cwd, self.cond, self.budgets = cwd, _NoResetConditions(fingerprint), budgets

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
                                   run_id=attempt_id.split(":")[0], phase="M7D-stream",
                                   identities={"stream_event": event["event_id"], "demand_family": event["family"]})
        policy = SkillAwareMock(self.corpus.members(event["family"]))
        r = DR.run_pilot_episode(spec, bridge=self.bridge, conditions=self.cond, skill_usage=self.n.su,
                                 clock_cls=self.n.VirtualClock, out_dir=self.out, ckpt=self.ckpt, cwd=self.cwd,
                                 endpoint=self.b.endpoint, recorder=CallRecorder(), model_label=self.b.model_label,
                                 data_class=self.b.data_class, main_factory=self.b.main_factory(policy),
                                 skills_root=Path(home) / "skills", library_guard=None)
        return {"mode": "agent-live", "backend": {"kind": self.b.kind, "synthetic": self.b.synthetic,
                                                  "model_label": self.b.model_label},
                "hermes_task_id": spec.task_id(1), "demand_family": event["family"], "task_id": event["task_id"],
                "discovered": len(r["skills_listed"] or []), "viewed": [{"skill": v["name"], "success": v["success"],
                                                                    "dedup_stub": v["dedup"]} for v in r["skills_viewed"]],
                "outcome": r["verified_outcome"], "env_backend": r["env_backend"],
                "token_usage": {"source": self.b.token_source, **r["model_call_stats"]["tokens"]},
                "usefulness": "not measured in streams (requires removal contrasts)"}


class LiveStreamRunner(StreamRunner):
    def __init__(self, *a, backend, budgets: dict, **k):
        super().__init__(*a, **k)
        if self.cfg.episode["mode"] != "agent-scripted" or self.cfg.episode["selection_policy"] != "none":
            raise ValueError("live streams need episode.mode agent-scripted with selection_policy none (the model selects)")
        if self.cfg.designation == "experimental" and (backend.kind != "production" or backend.synthetic):
            raise ValueError("experimental streams need a non-injected production backend")
        self.backend, self.budgets = backend, budgets
        self.binding["backend"] = {"kind": backend.kind, "synthetic": backend.synthetic, "model": backend.endpoint.model,
                                   "approved_digest": getattr(backend, "digest", None)}

    def run(self, **k):
        errs = self.backend.preflight_errors()            # full worker preflight before the first stream event
        if errs:
            from production.backends import BackendRefused
            raise BackendRefused(f"live stream refused by the worker preflight: {errs[:4]}")
        return super().run(**k)

    def _executor(self):
        from streams import stream_guard as G
        return LiveStreamEpisode(self.backend, self.n, self.corpus, self.dir / "episodes", str(self.dir / "cwd"),
                                 lambda: G.layout_sha(G.snapshot(self.home / "skills", self.corpus.slugs)["layout"]),
                                 self.budgets)
