"""add dashboard briefings

Revision ID: a7c4e9b2d1f6
Revises: 9d076d752faa
Create Date: 2026-12-21 15:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'a7c4e9b2d1f6'
down_revision: Union[str, Sequence[str], None] = '9d076d752faa'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('dashboard_briefings',
    sa.Column('org_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('scope_key', sa.String(length=64), nullable=False),
    sa.Column('for_date', sa.Date(), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('links', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('model', sa.String(length=100), nullable=False),
    sa.Column('input_tokens', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('output_tokens', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['org_id'], ['organizations.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'scope_key', 'for_date', name='uq_briefing_user_scope_day')
    )
    op.create_index(op.f('ix_dashboard_briefings_org_id'), 'dashboard_briefings', ['org_id'], unique=False)
    op.create_index(op.f('ix_dashboard_briefings_user_id'), 'dashboard_briefings', ['user_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_dashboard_briefings_user_id'), table_name='dashboard_briefings')
    op.drop_index(op.f('ix_dashboard_briefings_org_id'), table_name='dashboard_briefings')
    op.drop_table('dashboard_briefings')
