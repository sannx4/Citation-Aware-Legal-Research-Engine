"""Framework-free read contract. Legal judgment and access gates remain separate."""
from dataclasses import dataclass
import re

RUN_ID = re.compile(r"[0-9a-f]{32}")

@dataclass(frozen=True, slots=True)
class GateSummary:
    run_id: str
    status: str
    review_count: int
    blockers: tuple[str, ...]
    verified_legal_links: int = 0
    publication_allowed: bool = False

    def __post_init__(self):
        if not RUN_ID.fullmatch(self.run_id):
            raise ValueError("invalid_run_id")
        if self.status != "BLOCKED_PHASE2_RELEASE" or self.publication_allowed is not False or self.verified_legal_links != 0:
            raise ValueError("unexpected_gate_state")
        if type(self.review_count) is not int or self.review_count < 0 or not self.blockers:
            raise ValueError("invalid_gate_summary")
