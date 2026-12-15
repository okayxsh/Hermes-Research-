"""M7E test fixtures. SYNTHETIC — ENGINEERING VALIDATION ONLY — NOT SCIENTIFIC EVIDENCE.

HeldoutWorld builds a TEMPORARY workspace (under the test runtime dir) holding everything the held-out authorisation
reads: a protocol/ file, a fabricated university-mode pilot run (G0..G8 reports + state), a pilot config, an H task file
of FABRICATED valid_unseen-shaped ids (no real held-out id is used), a deploy dict and an in-memory approvals register.
A fake experiment object exposes exactly what production.heldout reads. Every approval says TEST FIXTURE and is never
written to manifests/RQ2_APPROVALS.json.
"""
import copy, hashlib, json
from pathlib import Path
from types import SimpleNamespace

GATES = ["G0", "G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8"]
DIGEST = "d" * 64
IDENT = "e" * 64
FAKE_IDS = [f"valid_unseen:pick_and_place_simple-Apple-None-Fridge-{10 + i}/trial_T2026_fixture{i}" for i in range(3)] + \
           [f"valid_unseen:pick_heat_then_place_in_recep-Egg-None-CounterTop-{20 + i}/trial_T2026_fixture{i}" for i in range(3)]


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def task(tid):
    t = tid.split(":", 1)[1]
    typ = t.split("-")[0]
    fam = {"pick_and_place_simple": "pick_and_place", "pick_heat_then_place_in_recep": "heat_and_place"}[typ]
    tmpl, scene = t.split("/")[0].rsplit("-", 1)
    return {"task_id": tid, "family": fam, "template": tmpl, "floorplan": f"FloorPlan{scene}"}


class HeldoutWorld:
    def __init__(self, root: Path):
        self.ws = Path(root)
        (self.ws / "protocol").mkdir(parents=True, exist_ok=True)
        (self.ws / "protocol" / "PROTOCOL.md").write_text("fixture protocol v1\n", encoding="utf-8", newline="\n")
        pc = {"schema": "rq2-pilot-config-v1", "mode": "university-pilot", "endpoint": {"approved_digest": DIGEST}}
        self.pilot_cfg_rel = "cfg/pilot.json"
        self._w(self.pilot_cfg_rel, json.dumps(pc).encode())
        self.run_rel = "results/pilot/run-fixture"
        gates = {}
        for g in GATES:
            rep = json.dumps({"gate": g, "verdict": "PASS"}).encode()
            rel = f"{self.run_rel}/{g}/gate-report.json"
            self._w(rel, rep)
            gates[g] = {"verdict": "PASS", "report": rel, "report_sha256": sha(rep), "attempt": 1}
        self.state = {"schema": "rq2-pilot-state-v2", "mode": "university-pilot", "config_sha256": sha(json.dumps(pc).encode()),
                      "gates": gates, "stopped": None}
        self._w(f"{self.run_rel}/pilot-state.json", json.dumps(self.state).encode())
        self.tasks = [task(t) for t in FAKE_IDS]
        self.h_rel = "cfg/heldout-H.json"
        self._w(self.h_rel, json.dumps({"tasks": self.tasks}).encode())
        self.ids_sha = sha("\n".join(sorted(FAKE_IDS)).encode())
        self.plan = {"kind": "heldout", "designation": "experimental", "plan_sha256": "f" * 64, "tasks": self.tasks}
        self.deploy = {"model": {"name": "fixture-model", "approved_digest": DIGEST, "num_ctx": 65536},
                       "alfworld": {"data_dir": str(self.ws / "alfworld"), "expected_data_identity": "c" * 64,
                                    "expected_heldout_index_identity": IDENT},
                       "pilot": {"run_dir": self.run_rel, "config": self.pilot_cfg_rel}}
        self.stages = {s: "complete" for s in ("base_states", "valuation", "streams", "native_states", "random_k")}
        self.register = {"approvals": []}
        self.ex = self._ex()

    def _w(self, rel, data: bytes):
        p = self.ws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def _ex(self):
        world = self
        cfg = SimpleNamespace(designation="experimental", id="exp-fixture", sha256="9" * 64, R=3, D=1,
                              tasks={"valuation": {"kind": "file", "file": "cfg/v.json"}, "heldout": {"kind": "file", "file": self.h_rel}})
        ex = SimpleNamespace(ws=self.ws, cfg=cfg, stream_cfg=SimpleNamespace(pool={"kind": "synthetic"}))
        ex.stage_status = lambda s: {"status": world.stages[s]}
        ex.binding = lambda: {"configs": {"valuation": "1" * 64}, "packages": {"manifests/M7D_PACKAGE.json": "2" * 64},
                              "pilot_identity_sha256": "3" * 64}
        ex.register = self.register
        return ex

    def approve_all(self):
        from production import heldout as HO
        fm = HO.freeze_manifest(self.ex, self.deploy)
        h_sha = sha((self.ws / self.h_rel).read_bytes())
        self.register["approvals"][:] = [
            {"id": "TEST-FREEZE", "area": "protocol-freeze", "approver": "fixture approver", "date": "2026-11-29",
             "decision": f"TEST FIXTURE protocol freeze of experiment {self.ex.cfg.id}: {fm['freeze_sha256']}"},
            {"id": "TEST-A9", "area": "a9-valid-unseen-access", "approver": "fixture approver", "date": "2026-11-29",
             "decision": f"TEST FIXTURE plan {self.plan['plan_sha256']} tasks {h_sha} index {IDENT}"}]
        return fm

    def errors(self, deploy=None, plan=None, lineage=(), digest=DIGEST):
        from production import heldout as HO
        return HO.authorization_errors(self.ex, plan or self.plan, deploy=deploy or self.deploy, digest=digest,
                                       lineage_errors=list(lineage), expected_ids_sha256=self.ids_sha)[0]

    def copy_deploy(self):
        return copy.deepcopy(self.deploy)
