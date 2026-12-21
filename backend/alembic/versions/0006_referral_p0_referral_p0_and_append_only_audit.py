"""Referral P0 accountability, dual happened/recorded timestamps, and append-only audit log triggers

Adds receiving-physician accountability, cancellation metadata, manual ETA override, and separate
happened-at vs recorded-at timestamps to inter-hospital transfers and operational events, plus
database-level triggers enforcing append-only immutability on ``audit_logs``.

Idempotent: databases created by ``create_all`` and stamped at an earlier revision upgrade cleanly.

Revision ID: 0006_referral_p0
Revises: 0005_room_release
Create Date: 2026-12-17 15:20:00
"""
from __future__ import annotations

import sqlalchemy as sa

import app.database.base
from alembic import op
from app.models.ops import install_audit_log_triggers

revision = '0006_referral_p0'
down_revision = '0005_room_release'
branch_labels = None
depends_on = None

UTC_DT = app.database.base.UTCDateTime(timezone=True)


def _cols(table: str) -> set[str]:
    return {c['name'] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()

    tr_cols = _cols('transfer_cases')
    new_tr_cols = [
        ('requested_recorded_at', sa.Column('requested_recorded_at', UTC_DT, nullable=True)),
        ('accepted_recorded_at', sa.Column('accepted_recorded_at', UTC_DT, nullable=True)),
        ('accepting_physician', sa.Column('accepting_physician', sa.String(length=120), nullable=True)),
        ('acceptance_channel', sa.Column('acceptance_channel', sa.String(length=24), nullable=True)),
        ('patient_ready_recorded_at', sa.Column('patient_ready_recorded_at', UTC_DT, nullable=True)),
        ('departed_recorded_at', sa.Column('departed_recorded_at', UTC_DT, nullable=True)),
        ('arrived_recorded_at', sa.Column('arrived_recorded_at', UTC_DT, nullable=True)),
        ('ct_ready_recorded_at', sa.Column('ct_ready_recorded_at', UTC_DT, nullable=True)),
        ('cancelled_recorded_at', sa.Column('cancelled_recorded_at', UTC_DT, nullable=True)),
        ('cancelled_by', sa.Column('cancelled_by', sa.Integer(), nullable=True)),
        ('cancel_reason', sa.Column('cancel_reason', sa.String(length=200), nullable=True)),
        ('manual_eta_at', sa.Column('manual_eta_at', UTC_DT, nullable=True)),
        ('manual_eta_note', sa.Column('manual_eta_note', sa.String(length=200), nullable=True)),
    ]
    missing_tr = [(name, col) for name, col in new_tr_cols if name not in tr_cols]
    if missing_tr:
        with op.batch_alter_table('transfer_cases', schema=None) as batch_op:
            for _, col in missing_tr:
                batch_op.add_column(col)
            if any(name == 'cancelled_by' for name, _ in missing_tr):
                batch_op.create_foreign_key(
                    batch_op.f('fk_transfer_cases_cancelled_by_users'), 'users', ['cancelled_by'], ['id']
                )

    if 'recorded_at' not in _cols('ambulance_events'):
        with op.batch_alter_table('ambulance_events', schema=None) as batch_op:
            batch_op.add_column(sa.Column('recorded_at', UTC_DT, nullable=True))

    if 'recorded_at' not in _cols('operational_events'):
        with op.batch_alter_table('operational_events', schema=None) as batch_op:
            batch_op.add_column(sa.Column('recorded_at', UTC_DT, nullable=True))

    install_audit_log_triggers(bind)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == 'sqlite':
        bind.exec_driver_sql('DROP TRIGGER IF EXISTS trg_audit_logs_no_update')
        bind.exec_driver_sql('DROP TRIGGER IF EXISTS trg_audit_logs_no_delete')
    elif bind.dialect.name == 'postgresql':
        bind.exec_driver_sql('DROP TRIGGER IF EXISTS trg_audit_logs_append_only ON audit_logs')
        bind.exec_driver_sql('DROP FUNCTION IF EXISTS forbid_audit_logs_mutation()')

    with op.batch_alter_table('operational_events', schema=None) as batch_op:
        batch_op.drop_column('recorded_at')

    with op.batch_alter_table('ambulance_events', schema=None) as batch_op:
        batch_op.drop_column('recorded_at')

    with op.batch_alter_table('transfer_cases', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_transfer_cases_cancelled_by_users'), type_='foreignkey')
        for col in (
            'manual_eta_note',
            'manual_eta_at',
            'cancel_reason',
            'cancelled_by',
            'cancelled_recorded_at',
            'ct_ready_recorded_at',
            'arrived_recorded_at',
            'departed_recorded_at',
            'patient_ready_recorded_at',
            'acceptance_channel',
            'accepting_physician',
            'accepted_recorded_at',
            'requested_recorded_at',
        ):
            batch_op.drop_column(col)
