"""add ai usage (token counts per call), backfilled from chat and briefings

Revision ID: b5d2f8a3c7e1
Revises: a7c4e9b2d1f6
Create Date: 2026-12-21 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'b5d2f8a3c7e1'
down_revision: Union[str, Sequence[str], None] = 'a7c4e9b2d1f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('ai_usage',
    sa.Column('org_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=True),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('model', sa.String(length=100), server_default='', nullable=False),
    sa.Column('input_tokens', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('output_tokens', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('cache_read_tokens', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('cache_write_tokens', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['org_id'], ['organizations.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_ai_usage_org_id_created_at', 'ai_usage', ['org_id', 'created_at'], unique=False)
    # Carry over what the stored chats and briefings already show, so this month's total
    # doesn't restart from zero on the day this ships.
    op.execute("""
        INSERT INTO ai_usage (id, org_id, user_id, kind, model, input_tokens, output_tokens,
                              cache_read_tokens, cache_write_tokens, created_at)
        SELECT gen_random_uuid(), t.org_id, t.user_id, 'chat', COALESCE(m.model, ''),
               m.input_tokens, m.output_tokens, m.cache_read_tokens, m.cache_write_tokens, m.created_at
        FROM chat_messages m JOIN chat_threads t ON t.id = m.thread_id
        WHERE m.input_tokens + m.output_tokens + m.cache_read_tokens + m.cache_write_tokens > 0
    """)
    op.execute("""
        INSERT INTO ai_usage (id, org_id, user_id, kind, model, input_tokens, output_tokens, created_at)
        SELECT gen_random_uuid(), org_id, user_id, 'briefing', model, input_tokens, output_tokens, created_at
        FROM dashboard_briefings
    """)


def downgrade() -> None:
    op.drop_index('ix_ai_usage_org_id_created_at', table_name='ai_usage')
    op.drop_table('ai_usage')
