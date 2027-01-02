"""Additive intake provenance ledger; no legacy table edits."""
from pathlib import Path
import json
from alembic import op
from src.commercial_backend.migration_ops import adopt_or_create
revision="066_intake"
down_revision="064_baseline"
branch_labels=None
depends_on=None

def upgrade():
    statements=json.loads((Path(__file__).parents[1]/"ingest_066.sql.json").read_text(encoding="utf-8"))
    adopt_or_create(op.get_bind(),statements,"intake")

def downgrade():
    raise RuntimeError("Forward recovery only; intake provenance must not be dropped.")
