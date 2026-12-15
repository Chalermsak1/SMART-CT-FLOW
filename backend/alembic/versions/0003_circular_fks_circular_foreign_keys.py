"""Circular foreign keys that 0001 declared with use_alter but never created on PostgreSQL

0001 declares four foreign keys with ``use_alter=True`` (schedule plans <-> heads / emergency cases). Alembic's
``create_table`` does not emit those, so a PostgreSQL database built by ``alembic upgrade head`` lacked some of
them; databases made by ``create_all`` (the startup path for a new database) and SQLite always had them.

Each missing key is created here. A reference to a plan or emergency case that no longer exists, possible while the
key was missing, points at nothing: it is cleared first (logged), because the key could not be created otherwise.

Revision ID: 0003_circular_fks
Revises: 0002_dicom
Create Date: 2026-12-15 16:05:00
"""
from __future__ import annotations

import logging

import sqlalchemy as sa

from alembic import op

revision = '0003_circular_fks'
down_revision = '0002_dicom'
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")

# (table, column, referenced table, constraint name as 0001 names it)
FKS = [
    ("schedule_heads", "active_plan_id", "schedule_plans", "fk_schedule_heads_active_plan_id_schedule_plans"),
    ("schedule_plans", "emergency_case_id", "emergency_cases", "fk_schedule_plans_emergency_case_id_emergency_cases"),
    ("emergency_cases", "approved_plan_id", "schedule_plans", "fk_emergency_cases_approved_plan_id_schedule_plans"),
    ("emergency_cases", "proposed_plan_id", "schedule_plans", "fk_emergency_cases_proposed_plan_id_schedule_plans"),
]


def _present(insp: sa.Inspector, table: str, column: str) -> bool:
    return any(fk["constrained_columns"] == [column] for fk in insp.get_foreign_keys(table))


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        return  # SQLite creates these inline with the table
    insp = sa.inspect(bind)
    for table, column, ref, name in FKS:
        if _present(insp, table, column):
            continue
        cleared = bind.execute(sa.text(
            f"update {table} set {column} = null where {column} is not null "
            f"and not exists (select 1 from {ref} r where r.id = {table}.{column})")).rowcount
        if cleared:
            log.warning("%s.%s: cleared %d reference(s) to missing %s rows", table, column, cleared, ref)
        op.create_foreign_key(name, table, ref, [column], ["id"])


def downgrade() -> None:
    pass  # the keys belong to the 0001 schema: 0001's downgrade drops them with the tables
