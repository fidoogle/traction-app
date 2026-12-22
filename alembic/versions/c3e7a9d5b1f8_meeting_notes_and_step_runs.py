"""meeting decisions and the step runs (when each step's clock ran)

Revision ID: c3e7a9d5b1f8
Revises: b5d2f8a3c7e1
Create Date: 2026-12-21 20:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'c3e7a9d5b1f8'
down_revision: Union[str, Sequence[str], None] = 'b5d2f8a3c7e1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('meetings', sa.Column('decisions', sa.Text(), nullable=True))
    op.create_table('meeting_step_runs',
    sa.Column('meeting_id', sa.UUID(), nullable=False),
    sa.Column('step', sa.SmallInteger(), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['meeting_id'], ['meetings.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_meeting_step_runs_meeting_id', 'meeting_step_runs', ['meeting_id'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_meeting_step_runs_meeting_id', table_name='meeting_step_runs')
    op.drop_table('meeting_step_runs')
    op.drop_column('meetings', 'decisions')
