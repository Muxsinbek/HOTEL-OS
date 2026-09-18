"""Миграция 0003: новые колонки покрыты существующими RLS-политиками и GRANT."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.conftest import Tenants, as_tenant


async def test_new_columns_are_covered_by_table_level_grants(app_engine: AsyncEngine) -> None:
    async with as_tenant(app_engine, None) as conn:
        privileges = (
            await conn.execute(text("""
                SELECT
                  has_column_privilege('staff_users', 'failed_attempts', 'UPDATE'),
                  has_column_privilege('staff_users', 'locked_until', 'UPDATE'),
                  has_column_privilege('audit_log', 'ip_hash', 'INSERT'),
                  has_column_privilege('audit_log', 'ip_hash', 'UPDATE')
            """))
        ).one()
    assert tuple(privileges) == (True, True, True, False)   # audit_log по-прежнему append-only


async def test_lockout_columns_stay_tenant_isolated(
    app_engine: AsyncEngine, tenants: Tenants
) -> None:
    async with as_tenant(app_engine, tenants.a.hotel_id) as conn:
        foreign = await conn.execute(
            text("UPDATE staff_users SET failed_attempts = 4 WHERE hotel_id = :b"),
            {"b": tenants.b.hotel_id},
        )
        assert foreign.rowcount == 0
        owners = (
            await conn.execute(text("SELECT hotel_id FROM staff_users WHERE locked_until IS NULL"))
        ).scalars().all()
        assert set(owners) == {tenants.a.hotel_id}
