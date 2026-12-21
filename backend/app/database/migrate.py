"""Bring a development / test database to the latest schema at startup.

Production runs ``alembic upgrade head`` before the app starts (Dockerfile). Locally, SQLite databases created by
``create_all`` before migrations existed have no ``alembic_version`` table: they are stamped at the initial revision
and upgraded, so an existing ``smartct.db`` keeps working after a schema change.
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect
from sqlalchemy.engine import Connection, Engine

HEAD = "0008_approval_escalation"
# The newest table each revision adds: an unversioned database built by create_all is stamped at the newest one present.
NEWEST_TABLE = [("readiness_facts", "0007_readiness"), ("department_settings", "0004_prealert"), ("dicom_mpps", "0003_circular_fks")]
INITIAL = "0001_initial"
SCRIPTS = Path(__file__).resolve().parents[2] / "alembic"


def alembic_config(connection: Connection) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(SCRIPTS))
    cfg.attributes["connection"] = connection
    return cfg


def upgrade_schema(eng: Engine) -> None:
    from app.database.base import Base
    import app.models  # noqa: F401  (registers all tables)

    with eng.connect() as conn:
        sqlite = conn.dialect.name == "sqlite"
        if sqlite:
            # SQLite alters a table by rebuilding it (copy, drop, rename). With foreign keys enforced the drop would
            # fail, or silently cascade-delete referencing rows; the check below verifies integrity instead.
            conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
            conn.commit()
        try:
            with conn.begin():
                _upgrade(conn, Base)
                if sqlite and conn.exec_driver_sql("PRAGMA foreign_key_check").first() is not None:
                    raise RuntimeError("schema upgrade left foreign-key violations; rolled back")
        finally:
            if sqlite:
                conn.exec_driver_sql("PRAGMA foreign_keys=ON")
                conn.commit()


def _upgrade(conn: Connection, base) -> None:  # noqa: ANN001
    tables = set(inspect(conn).get_table_names())
    cfg = alembic_config(conn)
    if not tables - {"alembic_version"}:
        base.metadata.create_all(conn)
        command.stamp(cfg, "head")
        return
    if "alembic_version" not in tables:
        # Unversioned: created by create_all, at the revision of the newest table it has (0001 if none).
        command.stamp(cfg, next((rev for table, rev in NEWEST_TABLE if table in tables), INITIAL))
    command.upgrade(cfg, "head")
