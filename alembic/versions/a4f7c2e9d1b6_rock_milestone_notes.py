"""rock_milestones.notes: free-text notes on each milestone

Revision ID: a4f7c2e9d1b6
Revises: c7d1e9a4b2f8
Create Date: 2026-12-16 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'a4f7c2e9d1b6'
down_revision: Union[str, Sequence[str], None] = 'c7d1e9a4b2f8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('rock_milestones', sa.Column('notes', sa.Text(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('rock_milestones', 'notes')
