"""Escalate emergency routings that wait too long for approval, and record how long each decision took

The department sets how long an emergency routing may wait before the alert repeats; each case records when its
current wait began and how many times it has been escalated; each decision on an emergency routing records how
long the routing had waited.

Idempotent: a database built by ``create_all`` with these columns, and stamped at 0007 because it has no newer
table, upgrades without error.

Revision ID: 0008_approval_escalation
Revises: 0007_readiness
Create Date: 2026-12-21 10:00:00
"""
from __future__ import annotations

import sqlalchemy as sa

import app.database.base
from alembic import op

revision = '0008_approval_escalation'
down_revision = '0007_readiness'
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    return {c['name'] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if 'approval_escalate_min' not in _columns('department_settings'):
        with op.batch_alter_table('department_settings', schema=None) as batch_op:
            batch_op.add_column(sa.Column('approval_escalate_min', sa.Integer(), nullable=False, server_default='3'))
    if 'awaiting_since' not in _columns('emergency_cases'):
        with op.batch_alter_table('emergency_cases', schema=None) as batch_op:
            batch_op.add_column(sa.Column('awaiting_since', app.database.base.UTCDateTime(timezone=True), nullable=True))
            batch_op.add_column(sa.Column('approval_escalations', sa.Integer(), nullable=False, server_default='0'))
    if 'waited_min' not in _columns('schedule_approvals'):
        with op.batch_alter_table('schedule_approvals', schema=None) as batch_op:
            batch_op.add_column(sa.Column('waited_min', sa.Float(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('schedule_approvals', schema=None) as batch_op:
        batch_op.drop_column('waited_min')
    with op.batch_alter_table('emergency_cases', schema=None) as batch_op:
        batch_op.drop_column('approval_escalations')
        batch_op.drop_column('awaiting_since')
    with op.batch_alter_table('department_settings', schema=None) as batch_op:
        batch_op.drop_column('approval_escalate_min')
