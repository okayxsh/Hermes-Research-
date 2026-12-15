"""In-process environment bridge: RQ1's EpisodeManager + adapter, imported READ-ONLY from the byte-exact RQ2 bundle
(bundles/rq1-bridge/src, hash-verified at import; M7C) - RQ1's own repository is never imported from or written to.

Reused unchanged from RQ1 (byte-exact copies of experiment/rq1-protocol-migration/src):
  rq1.bridge.episode_manager.EpisodeManager  - episode ownership, action budget, terminal detection, raw event log
  rq1.bridge.environment.FakeALFWorldAdapter - deterministic text-world fixture (the backend tested in M4B)
  rq1.bridge.models.EpisodeStartRequest / CorrelationMetadata
Only RQ1's localhost HTTP hop (LocalBridgeClient -> rq1.bridge.app) is skipped: handlers call the same
EpisodeManager methods in-process. Raw RQ1 event logs are written under an RQ2 directory (never into RQ1).
The real ALFWorld adapter (rq1.bridge.adapters.alfworld_v042) is NOT used: ALFWorld/TextWorld are not installed.

The bridge also enforces ONE ACTIVE EPISODE BINDING: tool calls may only address the episode the driver started for
the current Hermes task id. Anything else is refused (prevents cross-episode leakage).
"""
from __future__ import annotations

import sys
from pathlib import Path

# M7C amendment: RQ1 code is no longer taken from the sibling RQ1 repository via sys.path.append (shadowable, partly
# unhashed, line-ending dependent). It is served ONLY from the byte-exact, hash-verified RQ2 bundle (pilot.rq1_bundle).
sys.dont_write_bytecode = True          # importing RQ1 code must never write __pycache__ (bundle or elsewhere)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))          # src/ (for pilot.rq1_bundle)
from pilot import rq1_bundle as _RQ1B                                  # noqa: E402
RQ1_BUNDLE = _RQ1B.install(Path(__file__).resolve().parents[2])
RQ1_SRC = Path(RQ1_BUNDLE["bundle_root"])

from rq1.bridge.episode_manager import BridgeError, EpisodeManager          # noqa: E402
from rq1.bridge.environment import FakeALFWorldAdapter                      # noqa: E402
from rq1.bridge.models import CorrelationMetadata, EpisodeStartRequest      # noqa: E402
from rq1.hermes.plugin_runtime import TOOL_SCHEMAS as RQ1_TOOL_SCHEMAS       # noqa: E402

BACKEND = "rq1.bridge.environment.FakeALFWorldAdapter (deterministic fixture; NOT real ALFWorld)"


class EpisodeBindingError(RuntimeError):
    pass


class InProcessBridge:
    def __init__(self, log_root: Path):
        if not str(log_root.resolve()).count("rq2-workspace"):
            raise ValueError("bridge logs must live inside rq2-workspace")
        self.manager = EpisodeManager(FakeALFWorldAdapter, log_root)
        self.active = None            # {"episode_id", "hermes_task_id"}

    # ---- driver-side (not exposed to the model) ----
    def start(self, *, env_task_id: str, split: str, seed: int, action_limit: int, hermes_task_id: str,
              run_id: str, attempt_id: str) -> dict:
        if self.active is not None:
            raise EpisodeBindingError(f"an episode is already active: {self.active}")
        corr = CorrelationMetadata(run_id=run_id, attempt_id=attempt_id, session_id=hermes_task_id)
        resp = self.manager.start(EpisodeStartRequest(task_id=env_task_id, split=split, seed=seed,
                                                      action_limit=action_limit), corr)
        self.active = {"episode_id": resp.episode_id, "hermes_task_id": hermes_task_id}
        return resp.to_dict()

    def status(self, episode_id: str) -> dict:
        return self.manager.status(episode_id).to_dict()

    def abort(self, episode_id: str, reason: str) -> dict:
        return self.manager.abort(episode_id, reason).to_dict()

    def release(self) -> None:
        self.active = None

    # ---- model-side (tool handlers) ----
    def check_binding(self, episode_id: str, task_id: str | None) -> None:
        if self.active is None:
            raise EpisodeBindingError("no active episode")
        if episode_id != self.active["episode_id"]:
            raise EpisodeBindingError("episode_id does not belong to the active episode")
        if task_id is not None and task_id != self.active["hermes_task_id"]:
            raise EpisodeBindingError("tool call comes from a different Hermes task")

    def step(self, episode_id: str, action: str) -> dict:
        return self.manager.step(episode_id, action).to_dict()
