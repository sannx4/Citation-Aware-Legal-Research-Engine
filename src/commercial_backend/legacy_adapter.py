"""Read-only adapter of the new Day 060 report, which invokes legacy CLIs."""
import json
from pathlib import Path
from .domain import GateSummary, RUN_ID

class LocalGateRepository:
    def __init__(self, root: Path):
        self.base = (root.resolve()/"data/processed/commercial/phase2_gate").resolve()
        if not self.base.is_relative_to(root.resolve()):
            raise ValueError("gate_path_outside_root")

    def get_summary(self, run_id: str) -> GateSummary:
        if not isinstance(run_id,str) or not RUN_ID.fullmatch(run_id):
            raise ValueError("invalid_run_id")
        p=(self.base/run_id/"report.json").resolve()
        if p.parent != self.base/run_id:
            raise ValueError("gate_report_path_escape")
        r=json.loads(p.read_text(encoding="utf-8"))
        if type(r.get("blockers")) is not list or not all(isinstance(b,str) and b for b in r["blockers"]):
            raise ValueError("invalid_gate_blockers")
        if r.get("verified_legal_links") != 0 or r.get("publication_allowed") is not False:
            raise ValueError("untrusted_gate_state")
        return GateSummary(run_id=run_id,status=r["status"],review_count=r["review_manifest_rows"],blockers=tuple(r["blockers"]))
