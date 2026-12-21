"""'Not known' answers, server-side sign-out, department readiness rules and the readiness card's facts

- patients: weight and the yes/no answers (contrast allergy, IV in place, recent eGFR) become nullable, so a question
  nobody has answered is stored as NULL ("not known") instead of a guessed "No" or a default 70 kg. Stored values are
  kept as they are.
- users.token_version: raised on sign-out so every token issued before stops working (server-side sign-out).
- department_settings.idle_signout_min: shared computers sign themselves out after this idle time (default 15).
- department_settings.readiness_rules / iv_request_text: what each pathway waits for before contrast, set by the
  department (NULL = the prototype's defaults, not yet confirmed), and the IV it asks referring hospitals for.
- readiness_facts: the readiness card — one current row per patient and item, with its source and check.

Idempotent: databases created by ``create_all`` and stamped at an earlier revision upgrade cleanly.

Revision ID: 0007_readiness
Revises: 0006_referral_p0
Create Date: 2026-12-20 14:00:00
"""
from __future__ import annotations

import sqlalchemy as sa

import app.database.base

from alembic import op

revision = '0007_readiness'
down_revision = '0006_referral_p0'
branch_labels = None
depends_on = None

NOT_KNOWN = (('weight_kg', sa.Float()), ('egfr_recent', sa.Boolean()), ('contrast_allergy', sa.Boolean()),
             ('iv_in_situ', sa.Boolean()))


def _cols(table: str) -> dict[str, dict]:
    return {c['name']: c for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    pcols = _cols('patients')
    if any(not pcols[name]['nullable'] for name, _ in NOT_KNOWN):
        with op.batch_alter_table('patients', schema=None) as batch_op:
            for name, typ in NOT_KNOWN:
                batch_op.alter_column(name, existing_type=typ, nullable=True)

    if 'token_version' not in _cols('users'):
        with op.batch_alter_table('users', schema=None) as batch_op:
            batch_op.add_column(sa.Column('token_version', sa.Integer(), nullable=False, server_default='0'))
    dcols = _cols('department_settings')
    with op.batch_alter_table('department_settings', schema=None) as batch_op:
        if 'idle_signout_min' not in dcols:
            batch_op.add_column(sa.Column('idle_signout_min', sa.Integer(), nullable=False, server_default='15'))
        if 'readiness_rules' not in dcols:
            batch_op.add_column(sa.Column('readiness_rules', sa.JSON(), nullable=True))
        if 'iv_request_text' not in dcols:
            batch_op.add_column(sa.Column('iv_request_text', sa.String(length=120), nullable=True))

    if 'readiness_facts' not in sa.inspect(op.get_bind()).get_table_names():
        keys = "'prev_contrast_reaction', 'kidney_risk', 'egfr', 'iv_line', 'weight', 'outside_imaging'"
        op.create_table(
            'readiness_facts',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('patient_id', sa.Integer(), nullable=False),
            sa.Column('key', sa.String(length=24), nullable=False),
            sa.Column('value', sa.JSON(), nullable=True),
            sa.Column('status', sa.String(length=10), nullable=False),
            sa.Column('reported_value', sa.JSON(), nullable=True),
            sa.Column('channel', sa.String(length=12), nullable=False),
            sa.Column('source_note', sa.String(length=120), nullable=True),
            sa.Column('happened_at', app.database.base.UTCDateTime(timezone=True), nullable=False),
            sa.Column('recorded_at', app.database.base.UTCDateTime(timezone=True), nullable=False),
            sa.Column('first_recorded_at', app.database.base.UTCDateTime(timezone=True), nullable=False),
            sa.Column('recorded_by', sa.Integer(), nullable=False),
            sa.Column('checked_by', sa.Integer(), nullable=True),
            sa.Column('checked_at', app.database.base.UTCDateTime(timezone=True), nullable=True),
            sa.Column('ack_by', sa.Integer(), nullable=True),
            sa.Column('ack_at', app.database.base.UTCDateTime(timezone=True), nullable=True),
            sa.Column('decision', sa.JSON(), nullable=True),
            sa.Column('decided_by', sa.Integer(), nullable=True),
            sa.Column('decided_at', app.database.base.UTCDateTime(timezone=True), nullable=True),
            sa.Column('row_version', sa.Integer(), nullable=False),
            sa.Column('created_at', app.database.base.UTCDateTime(timezone=True), nullable=False),
            sa.Column('updated_at', app.database.base.UTCDateTime(timezone=True), nullable=False),
            sa.CheckConstraint("status in ('reported', 'checked', 'differs')", name=op.f('ck_readiness_facts_status')),
            sa.CheckConstraint(f"key in ({keys})", name=op.f('ck_readiness_facts_fact_key')),
            sa.ForeignKeyConstraint(['patient_id'], ['patients.id'], name=op.f('fk_readiness_facts_patient_id_patients')),
            sa.ForeignKeyConstraint(['recorded_by'], ['users.id'], name=op.f('fk_readiness_facts_recorded_by_users')),
            sa.ForeignKeyConstraint(['checked_by'], ['users.id'], name=op.f('fk_readiness_facts_checked_by_users')),
            sa.ForeignKeyConstraint(['ack_by'], ['users.id'], name=op.f('fk_readiness_facts_ack_by_users')),
            sa.ForeignKeyConstraint(['decided_by'], ['users.id'], name=op.f('fk_readiness_facts_decided_by_users')),
            sa.PrimaryKeyConstraint('id', name=op.f('pk_readiness_facts')),
            sa.UniqueConstraint('patient_id', 'key', name=op.f('uq_readiness_facts_patient_id')),
        )
        op.create_index(op.f('ix_readiness_facts_patient_id'), 'readiness_facts', ['patient_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_readiness_facts_patient_id'), table_name='readiness_facts')
    op.drop_table('readiness_facts')
    with op.batch_alter_table('department_settings', schema=None) as batch_op:
        batch_op.drop_column('iv_request_text')
        batch_op.drop_column('readiness_rules')
        batch_op.drop_column('idle_signout_min')
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_column('token_version')
    bind = op.get_bind()
    bind.execute(sa.text("update patients set weight_kg = 70 where weight_kg is null"))
    for name in ('egfr_recent', 'contrast_allergy', 'iv_in_situ'):
        bind.execute(sa.text(f"update patients set {name} = false where {name} is null"))
    with op.batch_alter_table('patients', schema=None) as batch_op:
        for name, typ in NOT_KNOWN:
            batch_op.alter_column(name, existing_type=typ, nullable=False)
