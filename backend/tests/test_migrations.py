"""Миграции: модели совпадают со схемой, downgrade/upgrade проходят начисто."""

import psycopg2
import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import CheckConstraint, create_engine, text
from sqlalchemy.pool import NullPool

from app.cli.db_bootstrap import bootstrap
from app.core.config import settings
from app.db.models import Base
from tests.conftest import TEST_DB, alembic_config

SCRATCH_DB = "hotelos_migrations_test"


def test_single_head() -> None:
    assert len(ScriptDirectory.from_config(alembic_config()).get_heads()) == 1


def test_models_match_migrated_schema() -> None:
    engine = create_engine(settings.migrator_url("psycopg2", TEST_DB), poolclass=NullPool)
    try:
        with engine.connect() as conn:
            ctx = MigrationContext.configure(
                conn, opts={"compare_type": True, "compare_server_default": True}
            )
            diff = compare_metadata(ctx, Base.metadata)
    finally:
        engine.dispose()
    assert diff == [], f"модели и миграции разошлись: {diff}"


def test_check_constraint_names_match_models() -> None:
    """compare_metadata не сравнивает CHECK-ограничения — сверяем имена отдельно.

    Ловит двойной префикс naming convention (ck_t_ck_t_x), из-за которого
    DROP CONSTRAINT по имени в будущих миграциях падает.
    """
    expected = {
        (table.name, constraint.name)
        for table in Base.metadata.tables.values()
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }
    engine = create_engine(settings.migrator_url("psycopg2", TEST_DB), poolclass=NullPool)
    try:
        with engine.connect() as conn:
            actual = set(
                conn.execute(text("""
                    SELECT conrelid::regclass::text, conname FROM pg_constraint
                    WHERE contype = 'c' AND connamespace = 'public'::regnamespace
                """)).tuples()
            )
    finally:
        engine.dispose()
    assert actual == expected


@pytest.fixture
def scratch_db():
    bootstrap(SCRATCH_DB, recreate=True)
    yield SCRATCH_DB
    url = settings.admin_url()
    conn = psycopg2.connect(
        host=url.host, port=url.port, user=url.username, password=url.password, dbname="postgres"
    )
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS {SCRATCH_DB} WITH (FORCE)")
    conn.close()


def test_full_downgrade_and_upgrade(scratch_db: str) -> None:
    cfg = alembic_config(scratch_db)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")

    engine = create_engine(settings.migrator_url("psycopg2", scratch_db), poolclass=NullPool)
    try:
        with engine.connect() as conn:
            leftovers = conn.execute(text("""
                SELECT relname FROM pg_class
                WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r', 'S')
                  AND relname <> 'alembic_version'
                UNION ALL
                SELECT typname FROM pg_type
                WHERE typnamespace = 'public'::regnamespace AND typtype = 'e'
                UNION ALL
                SELECT proname FROM pg_proc WHERE pronamespace = 'public'::regnamespace
            """)).scalars().all()
    finally:
        engine.dispose()
    assert leftovers == []

    command.upgrade(cfg, "head")
