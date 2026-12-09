"""add account assignment tracking and call account link

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-12-09 15:15:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'c3d4e5f6a7b8'
down_revision: Union[str, Sequence[str], None] = 'b2c3d4e5f6a7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'accounts',
        sa.Column(
            'is_assignment_checked',
            sa.Boolean(),
            nullable=False,
            server_default=sa.text('true'),
        ),
    )
    op.add_column(
        'accounts',
        sa.Column('assigned_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        'accounts',
        sa.Column('assignment_checked_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        'accounts',
        sa.Column(
            'is_callback_reminder',
            sa.Boolean(),
            nullable=False,
            server_default=sa.text('false'),
        ),
    )
    op.add_column(
        'accounts',
        sa.Column('reminder_note', sa.Text(), nullable=True),
    )

    op.add_column(
        'calls',
        sa.Column(
            'account_id',
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey('accounts.id', ondelete='SET NULL'),
            nullable=True,
        ),
    )
    op.create_index('ix_calls_account_id', 'calls', ['account_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_calls_account_id', table_name='calls')
    op.drop_column('calls', 'account_id')
    op.drop_column('accounts', 'reminder_note')
    op.drop_column('accounts', 'is_callback_reminder')
    op.drop_column('accounts', 'assignment_checked_at')
    op.drop_column('accounts', 'assigned_at')
    op.drop_column('accounts', 'is_assignment_checked')
