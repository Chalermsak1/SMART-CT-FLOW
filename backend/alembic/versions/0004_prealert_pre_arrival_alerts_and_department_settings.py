"""Pre-arrival emergency alerts, readiness notes and department settings

Emergency cases record where the alert came from (ED door, ambulance, referring hospital), when it was received and
the announced arrival time; preparation tasks keep a short note (who reported it, why it was waived); a single-row
table holds the settings a department adjusts to its own practice (hours, emergency targets).

Revision ID: 0004_prealert
Revises: 0003_circular_fks
Create Date: 2026-12-16 10:00:00
"""
from __future__ import annotations

import sqlalchemy as sa

import app.database.base
from alembic import op

revision = '0004_prealert'
down_revision = '0003_circular_fks'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('emergency_cases', schema=None) as batch_op:
        batch_op.add_column(sa.Column('source', sa.String(length=12), server_default='ed', nullable=False))
        batch_op.add_column(sa.Column('prealert_at', app.database.base.UTCDateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('expected_door_at', app.database.base.UTCDateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('stand_down_reason', sa.String(length=200), nullable=True))
        batch_op.create_check_constraint('source', "source in ('ed', 'ems', 'referral')")
    with op.batch_alter_table('preparation_tasks', schema=None) as batch_op:
        batch_op.add_column(sa.Column('note', sa.String(length=200), nullable=True))
    op.create_table(
        'department_settings',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('opening_min', sa.Float(), nullable=False),
        sa.Column('closing_min', sa.Float(), nullable=False),
        sa.Column('door_to_ct_target_min', sa.Float(), nullable=False),
        sa.Column('ct_within_target_min', sa.Float(), nullable=False),
        sa.Column('row_version', sa.Integer(), nullable=False),
        sa.Column('updated_by', sa.Integer(), nullable=True),
        sa.Column('updated_at', app.database.base.UTCDateTime(timezone=True), nullable=False),
        sa.CheckConstraint('closing_min > opening_min', name=op.f('ck_department_settings_hours')),
        sa.CheckConstraint('door_to_ct_target_min > 0 and ct_within_target_min > 0',
                           name=op.f('ck_department_settings_targets')),
        sa.ForeignKeyConstraint(['updated_by'], ['users.id'], name=op.f('fk_department_settings_updated_by_users')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_department_settings')),
    )


def downgrade() -> None:
    op.drop_table('department_settings')
    with op.batch_alter_table('preparation_tasks', schema=None) as batch_op:
        batch_op.drop_column('note')
    with op.batch_alter_table('emergency_cases', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('ck_emergency_cases_source'), type_='check')
        batch_op.drop_column('stand_down_reason')
        batch_op.drop_column('expected_door_at')
        batch_op.drop_column('prealert_at')
        batch_op.drop_column('source')
