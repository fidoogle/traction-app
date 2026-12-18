"""team badge colour

Revision ID: b7d3e9f1a2c4
Revises: a4f7c2e9d1b6
Create Date: 2026-12-17 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# Snapshot of the palette at the time; a later migration replaces these colours.
PALETTE = [
    "#1a4fb5", "#c62828", "#2e7d32", "#8e24aa", "#d84315", "#00838f",
    "#b26a00", "#ad1457", "#4527a0", "#558b2f", "#0277bd", "#6d4c41",
    "#00796b", "#e64a19", "#546e7a", "#7a8b00",
]

revision: str = 'b7d3e9f1a2c4'
down_revision: Union[str, Sequence[str], None] = 'a4f7c2e9d1b6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('teams', sa.Column('color', sa.String(length=7), nullable=True))
    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, org_id FROM teams ORDER BY org_id, name, id")).fetchall()
    seen: dict = {}
    for team_id, org_id in rows:
        i = seen.get(org_id, 0)
        seen[org_id] = i + 1
        conn.execute(
            sa.text("UPDATE teams SET color = :c WHERE id = :i"),
            {"c": PALETTE[i % len(PALETTE)], "i": team_id},
        )


def downgrade() -> None:
    op.drop_column('teams', 'color')
