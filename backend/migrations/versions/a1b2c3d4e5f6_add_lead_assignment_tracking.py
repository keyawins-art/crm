"""add lead assignment tracking

Revision ID: a1b2c3d4e5f6
Revises: f3dac350436b
Create Date: 2026-12-03 14:16:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a1b2c3d4e5f6'
down_revision: Union[str, Sequence[str], None] = 'f3dac350436b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'leads',
        sa.Column(
            'is_assignment_checked',
            sa.Boolean(),
            nullable=False,
            server_default=sa.text('true'),
        ),
    )
    op.add_column(
        'leads',
        sa.Column('assigned_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        'leads',
        sa.Column('assignment_checked_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        op.f('ix_leads_is_assignment_checked'),
        'leads',
        ['is_assignment_checked'],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_leads_is_assignment_checked'), table_name='leads')
    op.drop_column('leads', 'assignment_checked_at')
    op.drop_column('leads', 'assigned_at')
    op.drop_column('leads', 'is_assignment_checked')
