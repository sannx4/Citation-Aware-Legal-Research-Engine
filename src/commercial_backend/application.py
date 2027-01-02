"""Application use case; dependencies supplied via ports."""
from .domain import GateSummary, RUN_ID
from .ports import GateRepository

class GateService:
    def __init__(self, repository: GateRepository):
        self._repo = repository

    def get_review_state(self, run_id: str) -> GateSummary:
        if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
            raise ValueError("invalid_run_id")
        result = self._repo.get_summary(run_id)
        if result.run_id != run_id:
            raise ValueError("repository_identity_mismatch")
        return result
