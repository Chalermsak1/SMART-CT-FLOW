"""Development databases created by ``create_all`` before migrations existed are upgraded in place at startup."""

from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, inspect, text

from app.database.migrate import HEAD, upgrade_schema


def _version(eng) -> str:  # noqa: ANN001
    with eng.connect() as c:
        return c.execute(text("select version_num from alembic_version")).scalar_one()


def _legacy_db(path) -> object:  # noqa: ANN001
    """The 0001 schema as create_all made it, with rooms, and no alembic_version table."""
    from alembic import command
    from app.database.migrate import alembic_config
    from app.database.session import _make_engine

    eng = _make_engine(f"sqlite:///{path}")  # the app's engine: foreign keys enforced
    with eng.begin() as conn:
        cfg = alembic_config(conn)
        command.upgrade(cfg, "0001_initial")
        conn.execute(text("drop table alembic_version"))
        conn.execute(text(
            "insert into ct_machines (id,name,lane,status,speed_factor,icu_capable,max_weight_kg,injector,"
            "injector_prime_min,transport_from_ed_min,staff_ready,row_version,created_at,updated_at) values "
            "('CT-1','a','fast_track','available',1,0,200,'single',2,1,1,1,'2026-01-01','2026-01-01'),"
            "('CT-2','b','complex','available',1,1,250,'dual',1,2,1,1,'2026-01-01','2026-01-01')"))
        # rows referencing the rooms: SQLite rebuilds ct_machines during the upgrade
        conn.execute(text("insert into ct_protocols (code,name,body_region,base_scan_min,scan_sigma,contrast_policy,"
                          "default_contrast_rate,mix_weight) values ('brain','Brain','head',3,0.2,'never',0,1)"))
        conn.execute(text("insert into machine_capabilities (machine_id,protocol_code,supported,contrast_supported,"
                          "setup_extra_min,preferred) values ('CT-1','brain',1,1,0,1)"))
    return eng


def test_legacy_database_is_upgraded_in_place(tmp_path):
    eng = _legacy_db(tmp_path / "legacy.db")
    upgrade_schema(eng)
    assert _version(eng) == HEAD
    assert "dicom_mpps" in inspect(eng).get_table_names()
    with eng.connect() as c:
        assert c.execute(text("select id, ae_title, progress_source from ct_machines order by id")).all() == [
            ("CT-1", "CT1", "simulation"), ("CT-2", "CT2", "simulation")]
    upgrade_schema(eng)  # idempotent
    assert _version(eng) == HEAD
    with eng.connect() as c:
        assert c.execute(text("select count(*) from machine_capabilities")).scalar_one() == 1  # references kept
        assert c.execute(text("pragma foreign_keys")).scalar_one() == 1  # enforcement restored


def test_new_and_unversioned_current_databases_are_stamped(tmp_path):
    from app.database.base import Base

    fresh = create_engine(f"sqlite:///{tmp_path / 'fresh.db'}")
    upgrade_schema(fresh)
    assert _version(fresh) == HEAD and "dicom_mpps" in inspect(fresh).get_table_names()
    current = create_engine(f"sqlite:///{tmp_path / 'current.db'}")
    Base.metadata.create_all(current)  # e.g. the test fixtures
    upgrade_schema(current)
    assert _version(current) == HEAD


def test_head_constant_matches_the_migration_scripts():
    from alembic.script import ScriptDirectory

    from app.database.migrate import SCRIPTS

    assert ScriptDirectory(str(SCRIPTS)).get_heads() == [HEAD]


# The PostgreSQL test runs only when SMARTCT_TEST_POSTGRES_URL points at a disposable, empty database (a throwaway
# container): it drops and recreates the public schema.
PG_URL = os.environ.get("SMARTCT_TEST_POSTGRES_URL")
CIRCULAR_FKS = {("schedule_heads", "active_plan_id"), ("schedule_plans", "emergency_case_id"),
                ("emergency_cases", "proposed_plan_id"), ("emergency_cases", "approved_plan_id")}


def _fks(eng) -> set[tuple[str, str]]:
    i = inspect(eng)
    return {(t, f["constrained_columns"][0]) for t in ("schedule_heads", "schedule_plans", "emergency_cases")
            for f in i.get_foreign_keys(t)}


@pytest.mark.skipif(not PG_URL, reason="set SMARTCT_TEST_POSTGRES_URL to a disposable PostgreSQL database")
def test_migrations_on_an_empty_postgres_create_the_circular_foreign_keys():
    # 0001 declares these four with use_alter=True; Alembic's create_table never emitted them on PostgreSQL, so a
    # database built by `alembic upgrade head` lacked them (create_all and SQLite always had them).
    from alembic import command
    from app.database.migrate import alembic_config

    eng = create_engine(PG_URL)
    with eng.begin() as conn:
        conn.execute(text("drop schema public cascade"))
        conn.execute(text("create schema public"))
    with eng.begin() as conn:
        cfg = alembic_config(conn)
        command.upgrade(cfg, "0002_dicom")
        # a dangling pointer, possible while the constraint was missing: it must not block the upgrade
        conn.execute(text("insert into schedule_heads (service_day, active_plan_id, active_version, next_version, "
                          "row_version, updated_at) values ('2026-01-05', 4242, 1, 2, 1, now())"))
    with eng.begin() as conn:
        command.upgrade(alembic_config(conn), "head")
    assert CIRCULAR_FKS <= _fks(eng)
    with eng.connect() as conn:
        assert conn.execute(text("select active_plan_id from schedule_heads")).scalar_one() is None
    with eng.begin() as conn:
        command.check(alembic_config(conn))  # models and migrated schema agree
    eng.dispose()
