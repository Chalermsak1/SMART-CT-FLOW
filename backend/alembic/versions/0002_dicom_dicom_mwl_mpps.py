"""DICOM: scanner AE titles, room progress source, MPPS records

Revision ID: 0002_dicom
Revises: 0001_initial
Create Date: 2026-12-15 10:11:47.049104
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
import app.database.base


revision = '0002_dicom'
down_revision = '0001_initial'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('dicom_mpps',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('sop_instance_uid', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('machine_id', sa.String(length=8), nullable=True),
    sa.Column('exam_id', sa.Integer(), nullable=True),
    sa.Column('station_ae', sa.String(length=16), nullable=False),
    sa.Column('calling_ae', sa.String(length=16), nullable=False),
    sa.Column('accession', sa.String(length=20), nullable=True),
    sa.Column('study_uid', sa.String(length=64), nullable=True),
    sa.Column('unscheduled', sa.Boolean(), nullable=False),
    sa.Column('started_at', app.database.base.UTCDateTime(timezone=True), nullable=False),
    sa.Column('ended_at', app.database.base.UTCDateTime(timezone=True), nullable=True),
    sa.Column('reported_start', sa.String(length=32), nullable=True),
    sa.Column('reported_end', sa.String(length=32), nullable=True),
    sa.CheckConstraint("status in ('IN PROGRESS','COMPLETED','DISCONTINUED')", name=op.f('ck_dicom_mpps_status')),
    sa.ForeignKeyConstraint(['exam_id'], ['examination_orders.id'], name=op.f('fk_dicom_mpps_exam_id_examination_orders'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['machine_id'], ['ct_machines.id'], name=op.f('fk_dicom_mpps_machine_id_ct_machines')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_dicom_mpps')),
    sa.UniqueConstraint('sop_instance_uid', name=op.f('uq_dicom_mpps_sop_instance_uid'))
    )
    with op.batch_alter_table('dicom_mpps', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_dicom_mpps_exam_id'), ['exam_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_dicom_mpps_machine_id'), ['machine_id'], unique=False)

    # Existing rooms get an AE title from their id (CT-1 -> CT1) before the column becomes required and unique.
    with op.batch_alter_table('ct_machines', schema=None) as batch_op:
        batch_op.add_column(sa.Column('ae_title', sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column('progress_source', sa.String(length=10), server_default='simulation', nullable=False))
    op.execute("UPDATE ct_machines SET ae_title = REPLACE(id, '-', '')")
    with op.batch_alter_table('ct_machines', schema=None) as batch_op:
        batch_op.alter_column('ae_title', existing_type=sa.String(length=16), nullable=False)
        batch_op.create_unique_constraint(batch_op.f('uq_ct_machines_ae_title'), ['ae_title'])
        batch_op.create_check_constraint('progress_source', "progress_source in ('simulation','modality')")

    with op.batch_alter_table('scan_sessions', schema=None) as batch_op:
        batch_op.add_column(sa.Column('source', sa.String(length=10), server_default='simulation', nullable=False))
        batch_op.create_check_constraint('source', "source in ('simulation','modality')")


def downgrade() -> None:
    with op.batch_alter_table('scan_sessions', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('ck_scan_sessions_source'), type_='check')
        batch_op.drop_column('source')

    with op.batch_alter_table('ct_machines', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('ck_ct_machines_progress_source'), type_='check')
        batch_op.drop_constraint(batch_op.f('uq_ct_machines_ae_title'), type_='unique')
        batch_op.drop_column('progress_source')
        batch_op.drop_column('ae_title')

    with op.batch_alter_table('dicom_mpps', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_dicom_mpps_machine_id'))
        batch_op.drop_index(batch_op.f('ix_dicom_mpps_exam_id'))

    op.drop_table('dicom_mpps')
