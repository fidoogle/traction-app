"""stored avatar colours for people; text colour for teams; new palettes

Revision ID: d3a8e5c1b9f7
Revises: c9e4b7a2d6f1
Create Date: 2026-12-18 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.core.team_colors import PEOPLE_PALETTE, TEAMS_PALETTE, assign_color

revision: str = 'd3a8e5c1b9f7'
down_revision: Union[str, Sequence[str], None] = 'c9e4b7a2d6f1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('teams', sa.Column('color_text', sa.String(length=7), nullable=True))
    op.add_column('users', sa.Column('color', sa.String(length=7), nullable=True))
    op.add_column('users', sa.Column('color_text', sa.String(length=7), nullable=True))
    conn = op.get_bind()

    # Re-run assignment in creation-ish order (org, name) so the result is deterministic.
    team_rows = conn.execute(sa.text("SELECT id, org_id FROM teams ORDER BY org_id, name, id")).fetchall()
    used: dict = {}
    for team_id, org_id in team_rows:
        bgs = used.setdefault(org_id, [])
        sw = assign_color(TEAMS_PALETTE, bgs, len(bgs))
        bgs.append(sw.bg)
        conn.execute(
            sa.text("UPDATE teams SET color = :c, color_text = :t WHERE id = :i"),
            {"c": sw.bg, "t": sw.text, "i": team_id},
        )

    user_rows = conn.execute(
        sa.text("SELECT id, org_id, team_id FROM users ORDER BY org_id, name, id")
    ).fetchall()
    count: dict = {}
    by_team: dict = {}
    for user_id, org_id, team_id in user_rows:
        bgs = by_team.setdefault(team_id, [])
        sw = assign_color(PEOPLE_PALETTE, bgs, count.get(org_id, 0))
        count[org_id] = count.get(org_id, 0) + 1
        bgs.append(sw.bg)
        conn.execute(
            sa.text("UPDATE users SET color = :c, color_text = :t WHERE id = :i"),
            {"c": sw.bg, "t": sw.text, "i": user_id},
        )


def downgrade() -> None:
    op.drop_column('users', 'color_text')
    op.drop_column('users', 'color')
    op.drop_column('teams', 'color_text')
