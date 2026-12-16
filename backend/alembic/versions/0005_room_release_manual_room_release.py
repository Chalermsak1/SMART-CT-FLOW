"""Manual room release for scanner-driven rooms

A procedure step the scanner reported IN PROGRESS but never ended can be released by staff ("Room free"): the step
keeps the status the scanner reported and records when and by whom the room was released.

Idempotent: a database built by ``create_all`` with these columns, and stamped at 0004 because it has no newer
table, upgrades without error.

Revision ID: 0005_room_release
Revises: 0004_prealert
Create Date: 2026-12-16 14:00:00
"""
from __future__ import annotations

import sqlalchemy as sa

import app.database.base
from alembic import op

revision = '0005_room_release'
down_revision = '0004_prealert'
branch_labels = None
depends_on = None


def _columns() -> set[str]:
    return {c['name'] for c in sa.inspect(op.get_bind()).get_columns('dicom_mpps')}


def upgrade() -> None:
    if 'released_at' in _columns():
        return
    with op.batch_alter_table('dicom_mpps', schema=None) as batch_op:
        batch_op.add_column(sa.Column('released_at', app.database.base.UTCDateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('released_by', sa.Integer(), nullable=True))
        batch_op.create_foreign_key(batch_op.f('fk_dicom_mpps_released_by_users'), 'users', ['released_by'], ['id'])


def downgrade() -> None:
    with op.batch_alter_table('dicom_mpps', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_dicom_mpps_released_by_users'), type_='foreignkey')
        batch_op.drop_column('released_by')
        batch_op.drop_column('released_at')
