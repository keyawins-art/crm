"""add performance indexes for leads, accounts, calls, tasks, and timeline

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-12-12 09:20:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'd4e5f6a7b8c9'
down_revision: Union[str, Sequence[str], None] = 'c3d4e5f6a7b8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create indexes to speed up Leads, Customers, Track Records, and Reports queries."""
    op.create_index('ix_leads_deleted_created_at', 'leads', ['is_deleted', 'created_at'], unique=False, if_not_exists=True)
    op.create_index('ix_leads_assigned_checked', 'leads', ['assigned_to_id', 'is_assignment_checked', 'is_deleted'], unique=False, if_not_exists=True)
    op.create_index('ix_leads_phone', 'leads', ['phone'], unique=False, if_not_exists=True)
    op.create_index('ix_leads_mobile', 'leads', ['mobile'], unique=False, if_not_exists=True)
    op.create_index('ix_leads_next_followup_date', 'leads', ['next_followup_date'], unique=False, if_not_exists=True)

    op.create_index('ix_accounts_deleted_created_at', 'accounts', ['is_deleted', 'created_at'], unique=False, if_not_exists=True)
    op.create_index('ix_accounts_owner_checked', 'accounts', ['owner_id', 'is_assignment_checked', 'is_deleted'], unique=False, if_not_exists=True)
    op.create_index('ix_accounts_phone', 'accounts', ['phone'], unique=False, if_not_exists=True)
    op.create_index('ix_accounts_email', 'accounts', ['email'], unique=False, if_not_exists=True)

    op.create_index('ix_calls_created_by_created_at', 'calls', ['created_by_id', 'created_at'], unique=False, if_not_exists=True)
    op.create_index('ix_tasks_account_status_due', 'tasks', ['account_id', 'status', 'due_date'], unique=False, if_not_exists=True)
    op.create_index('ix_tasks_lead_status_due', 'tasks', ['lead_id', 'status', 'due_date'], unique=False, if_not_exists=True)
    op.create_index('ix_timeline_entity_created', 'timeline_activities', ['entity_type', 'entity_id', 'created_at'], unique=False, if_not_exists=True)


def downgrade() -> None:
    """Drop performance indexes."""
    op.drop_index('ix_timeline_entity_created', table_name='timeline_activities', if_exists=True)
    op.drop_index('ix_tasks_lead_status_due', table_name='tasks', if_exists=True)
    op.drop_index('ix_tasks_account_status_due', table_name='tasks', if_exists=True)
    op.drop_index('ix_calls_created_by_created_at', table_name='calls', if_exists=True)

    op.drop_index('ix_accounts_email', table_name='accounts', if_exists=True)
    op.drop_index('ix_accounts_phone', table_name='accounts', if_exists=True)
    op.drop_index('ix_accounts_owner_checked', table_name='accounts', if_exists=True)
    op.drop_index('ix_accounts_deleted_created_at', table_name='accounts', if_exists=True)

    op.drop_index('ix_leads_next_followup_date', table_name='leads', if_exists=True)
    op.drop_index('ix_leads_mobile', table_name='leads', if_exists=True)
    op.drop_index('ix_leads_phone', table_name='leads', if_exists=True)
    op.drop_index('ix_leads_assigned_checked', table_name='leads', if_exists=True)
    op.drop_index('ix_leads_deleted_created_at', table_name='leads', if_exists=True)
