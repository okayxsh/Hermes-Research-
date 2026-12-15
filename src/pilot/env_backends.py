"""Pilot environment backends behind the M4B in-process bridge (RQ1 code imported READ-ONLY; nothing in RQ1 changes).

  fake: rq1.bridge.environment.FakeALFWorldAdapter    deterministic fixture (offline validation, G2 probes)
  real: rq1.bridge.adapters.alfworld_v042.RealALFWorldAdapter   ALFWorld 0.4.2 text environment (university only)

Real-backend rules (fail-fast):
  * success comes ONLY from the environment (`infos["won"]` mapped by RQ1's adapter); `success=None` is never success;
  * the immutable task index is built ONCE per process and injected into every adapter (RQ1's long-lived-runtime path);
  * its data identity must equal the identity verified at G0 (RQ1 acquisition freeze: 41e62268...);
  * valid_unseen is refused: the pilot never sets or accepts RQ1_VALID_UNSEEN_ACCESS (A9) and only allows valid_seen.
ALFWorld and TextWorld are NOT installed on the laptop; `real_bridge` is exercised only on the university machine.
"""
from __future__ import annotations

import functools, os
from pathlib import Path

from m4b import env_bridge as EB                         # adds RQ1 src (read-only) to sys.path; no bytecode writes
from rq1.bridge.episode_manager import EpisodeManager    # noqa: E402
from rq1.bridge.environment import FakeALFWorldAdapter   # noqa: E402

UNSEEN_ENV = "RQ1_VALID_UNSEEN_ACCESS"
RQ1_ACQUISITION_DATA_IDENTITY = "41e622681998cab7aa417b710bf2d711d63f7b5d6201702bc62bc3cda5e740e4"
RQ1_IDENTITY_SOURCE = "inputs/rq1-complete-experiment-final/repo/artifacts/freezes/acquisition-environment-freeze.json"
# ALFWorld task_type (RQ1 index) -> family names used by the RQ2 corpus/pools (M2 manifest, M5A pools)
FAMILY_MAP = {"look_at_obj_in_light": "look_at_object", "pick_and_place_simple": "pick_and_place",
              "pick_clean_then_place_in_recep": "clean_and_place", "pick_cool_then_place_in_recep": "cool_and_place",
              "pick_heat_then_place_in_recep": "heat_and_place", "pick_two_obj_and_place": "pick_two_and_place"}
FAKE_BACKEND = EB.BACKEND


class UnseenAccessRefused(RuntimeError):
    pass


class SplitRefused(RuntimeError):
    pass


def assert_no_unseen_access() -> None:
    if os.environ.get(UNSEEN_ENV):
        raise UnseenAccessRefused(f"{UNSEEN_ENV} is set; the RQ2 pilot must never open valid_unseen (A9)")


def family_of_task_id(task_id: str) -> str | None:
    rel = task_id.split(":", 1)[-1]
    return next((fam for tt, fam in FAMILY_MAP.items() if rel.startswith(tt + "-")), None)


class PilotBridge(EB.InProcessBridge):
    """M4B bridge (episode binding, step/status/abort) with an injected adapter factory and an explicit split policy."""

    def __init__(self, log_root: Path, adapter_factory, backend: str, allowed_splits: set):
        if "rq2-workspace" not in str(Path(log_root).resolve()):
            raise ValueError("bridge logs must live inside rq2-workspace")
        self.manager = EpisodeManager(adapter_factory, Path(log_root))
        self.active = None
        self.backend = backend
        self.allowed_splits = frozenset(allowed_splits)

    def start(self, *, split: str, **kw) -> dict:
        if split not in self.allowed_splits:
            raise SplitRefused(f"split {split!r} not allowed for backend ({sorted(self.allowed_splits)})")
        return super().start(split=split, **kw)


def fake_bridge(log_root: Path) -> PilotBridge:
    return PilotBridge(log_root, FakeALFWorldAdapter, FAKE_BACKEND, {"fixture"})


def build_real_index(data_dir: Path):
    """Default RQ1 index (train + valid_seen; valid_unseen is excluded because access is not authorised)."""
    assert_no_unseen_access()
    from rq1.bridge.adapters.task_index import build_task_index
    return build_task_index(Path(data_dir))


def real_bridge(log_root: Path, data_dir: Path, *, expected_identity: str, index=None):
    """Returns (bridge, capability_report_dict, index). Raises on any capability or identity mismatch."""
    assert_no_unseen_access()
    from rq1.bridge.adapters.alfworld_v042 import RealALFWorldAdapter
    from rq1.bridge.adapters.capabilities import probe_alfworld_capabilities
    data_dir = Path(data_dir)
    index = index or build_real_index(data_dir)
    if index.identity != expected_identity:
        raise RuntimeError(f"ALFWorld data identity {index.identity} != expected {expected_identity}")
    report = probe_alfworld_capabilities(data_dir, task_index=index)
    if not report.real_adapter_ready:
        raise RuntimeError(f"real ALFWorld adapter not ready: {report.details}")
    factory = functools.partial(RealALFWorldAdapter, data_dir, None, index)
    backend = (f"rq1.bridge.adapters.alfworld_v042.RealALFWorldAdapter (alfworld {report.version}; "
               f"data_identity {index.identity})")
    return PilotBridge(log_root, factory, backend, {"valid_seen"}), report.to_dict(), index


def resolve_tasks(index, task_ids: list, split: str = "valid_seen") -> dict:
    """{task_id: family | error}. Uses RQ1's TaskIndex.resolve (fails closed on unknown/ambiguous/wrong split)."""
    out = {}
    for t in task_ids:
        try:
            e = index.resolve(t, split)
            out[t] = {"ok": True, "family": FAMILY_MAP.get(e.task_family, e.task_family), "game_file": str(e.game_file)}
        except Exception as ex:  # noqa: BLE001
            out[t] = {"ok": False, "error": f"{type(ex).__name__}: {ex}"[:300]}
    return out
