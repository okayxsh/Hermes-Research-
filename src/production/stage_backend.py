"""M7E stage-aware production backend. Subclasses the committed M7D ProductionBackend WITHOUT modifying it.

M7E review findings closed here (M7D ProductionBackend, production path only):
  F1  env_task() accepted only valid_seen|valid_unseen ids, so every real stream event (train split) would be refused;
  F2  one bridge allowed {valid_seen, train} for every stage, so a valuation worker could start a train task (and a
      stream worker a valid_seen task);
  F3  the scripted SkillAwareMock policy object was handed to main_factory() in production too (ignored there, but the
      boundary was not structural).
StageBackend binds ONE stage to ONE split:
  valuation -> valid_seen (V)      streams -> train (S)      heldout -> valid_unseen (H, only through production.heldout)
and refuses any other task id before an environment is started. In production (nothing injected) main_factory() never
receives or builds a policy: Hermes's own OpenAI client talks to the approved endpoint and the MODEL selects skills.
Injection rules are inherited: anything injected makes the backend structurally synthetic.
Release hardening: a REAL (non-injected) StageBackend runs no episode without a FreezeVerification issued by
production.protocol_freeze.require() for the frozen model digest. pre_episode_errors() checks it first, before any
measurement, model load or request, so every runner that uses this backend is covered, including the unchanged M7D
BackendEvalRunner (a halt before the episode, nothing committed). preflight_errors() is unchanged: the worker preflight is
environment discovery and needs no freeze.
"""
from __future__ import annotations

from pathlib import Path

from production.backends import FIXTURE_TASK, BackendRefused, ProductionBackend

STAGE_SPLIT = {"valuation": "valid_seen", "streams": "train", "heldout": "valid_unseen"}
SYNTH_PREFIX = {"valuation": "synthetic-v:", "streams": "synthetic-s:", "heldout": "synthetic-h:"}


class StageBackend(ProductionBackend):
    def __init__(self, ws, worker: dict, deploy: dict, register: dict, *, stage: str, heldout_authorization=None,
                 freeze=None, **inj):
        if stage not in STAGE_SPLIT:
            raise BackendRefused(f"unknown stage {stage!r} (valuation | streams | heldout)")
        super().__init__(ws, worker, deploy, register, **inj)
        self.stage, self.split = stage, STAGE_SPLIT[stage]
        self.authz = heldout_authorization
        self.freeze = freeze
        self.model_label += f" [stage {stage}: split {self.split}]"

    # ------------------------------------------------------------------ confirmatory gate
    def pre_episode_errors(self) -> list:
        if not self.synthetic:
            from production import protocol_freeze as PF
            ferr = PF.backend_errors(self.freeze, self.digest)
            if ferr:
                return ferr                                          # nothing measured, loaded or requested
        return super().pre_episode_errors()

    # ------------------------------------------------------------------ environment
    def bridge(self, log_root, probe_only=False):
        if self._env:
            return self._env(log_root, probe_only=probe_only)
        if self.split == "valid_unseen":
            from production import heldout as HO
            return HO.heldout_bridge(self.authz, self, log_root, probe_only=probe_only)
        import functools
        from pilot import env_backends as EBK
        EBK.assert_no_unseen_access()
        from rq1.bridge.adapters.alfworld_v042 import RealALFWorldAdapter
        from rq1.bridge.adapters.capabilities import probe_alfworld_capabilities
        a = self.d["alfworld"]
        data_dir = Path(a["data_dir"])
        index = EBK.build_real_index(data_dir)                       # train + valid_seen only (RQ1 default, A9 closed)
        if index.identity != a["expected_data_identity"]:
            raise BackendRefused(f"ALFWorld data identity {index.identity} != approved {a['expected_data_identity']}")
        report = probe_alfworld_capabilities(data_dir, task_index=index)
        if not report.real_adapter_ready:
            raise BackendRefused(f"real ALFWorld adapter not ready: {report.details}")
        self.alfworld_report = report.to_dict()
        if probe_only:
            return None
        factory = functools.partial(RealALFWorldAdapter, data_dir, None, index)
        return EBK.PilotBridge(Path(log_root), factory, f"RealALFWorldAdapter (alfworld {report.version}; data_identity "
                                                        f"{index.identity}; worker {self.w['worker_id']}; stage "
                                                        f"{self.stage})", {self.split})

    def env_task(self, unit) -> tuple:
        tid = unit["task_id"]
        if self._env and tid.startswith(SYNTH_PREFIX[self.stage]):
            return FIXTURE_TASK, "fixture"                           # injected fixture environment (wiring test)
        if not tid.startswith(self.split + ":"):
            raise BackendRefused(f"stage {self.stage} accepts only {self.split} task ids (got {tid[:60]!r})")
        return tid, self.split

    # ------------------------------------------------------------------ model
    def main_factory(self, policy=None):
        if self._client:
            return self._client(policy)                              # injected wiring test (synthetic by construction)
        return None                                                  # production: no scripted policy can enter

    def needs_policy(self) -> bool:
        return bool(self._client)


def make_policy(backend, members):
    """The scripted SkillAwareMock exists ONLY for injected (synthetic) clients; production gets None."""
    if not getattr(backend, "needs_policy", lambda: True)():
        return None
    if not backend.synthetic:
        raise BackendRefused("a scripted policy was requested for a non-synthetic backend")
    from evaluation.mock_policy import SkillAwareMock
    return SkillAwareMock(members)
