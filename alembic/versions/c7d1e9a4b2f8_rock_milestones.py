"""rock_milestones: checkpoints inside a Rock (at most 10 per Rock, enforced by the app)

Revision ID: c7d1e9a4b2f8
Revises: b1e4a7c9d2f5
Create Date: 2026-12-09 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'c7d1e9a4b2f8'
down_revision: Union[str, Sequence[str], None] = 'b1e4a7c9d2f5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'rock_milestones',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('rock_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('title', sa.String(length=255), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('completed_by_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.ForeignKeyConstraint(['rock_id'], ['rocks.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['completed_by_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_rock_milestones_rock_id'), 'rock_milestones', ['rock_id'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_rock_milestones_rock_id'), table_name='rock_milestones')
    op.drop_table('rock_milestones')
