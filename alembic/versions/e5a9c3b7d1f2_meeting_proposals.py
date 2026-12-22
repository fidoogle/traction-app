"""meeting proposals (what the AI suggests doing about the lists after a meeting)

Revision ID: e5a9c3b7d1f2
Revises: d4f8b2a6c9e3
Create Date: 2026-12-21 22:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'e5a9c3b7d1f2'
down_revision: Union[str, Sequence[str], None] = 'd4f8b2a6c9e3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('meeting_proposals',
    sa.Column('meeting_id', sa.UUID(), nullable=False),
    sa.Column('position', sa.SmallInteger(), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('title', sa.String(length=255), nullable=True),
    sa.Column('owner_id', sa.UUID(), nullable=True),
    sa.Column('due_date', sa.Date(), nullable=True),
    sa.Column('target_id', sa.UUID(), nullable=True),
    sa.Column('target_title', sa.String(length=255), nullable=True),
    sa.Column('new_status', sa.String(length=20), nullable=True),
    sa.Column('reason', sa.Text(), server_default='', nullable=False),
    sa.Column('step', sa.SmallInteger(), nullable=True),
    sa.Column('status', sa.String(length=12), server_default='pending', nullable=False),
    sa.Column('result_url', sa.String(length=255), nullable=True),
    sa.Column('decided_by_id', sa.UUID(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['decided_by_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['meeting_id'], ['meetings.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_meeting_proposals_meeting_id', 'meeting_proposals', ['meeting_id'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_meeting_proposals_meeting_id', table_name='meeting_proposals')
    op.drop_table('meeting_proposals')
