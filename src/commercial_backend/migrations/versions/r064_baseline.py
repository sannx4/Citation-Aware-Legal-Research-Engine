"""Immutable initial 18-table Day 063 revision, with guarded adoption."""
from pathlib import Path
import json
from alembic import op
from src.commercial_backend.migration_ops import adopt_or_create
revision="064_baseline"
down_revision=None
branch_labels=None
depends_on=None

def upgrade():
    statements=json.loads((Path(__file__).parents[1]/"baseline_063.json").read_text(encoding="utf-8"))
    adopt_or_create(op.get_bind(),statements,"baseline")

def downgrade():
    raise RuntimeError("Forward recovery only; baseline downgrade would destroy legal data.")
