"""Bootstrap ролей PostgreSQL и прав на базу. Идемпотентно, под суперпользователем.

    python -m app.cli.db_bootstrap                    # роли + права на POSTGRES_DB
    python -m app.cli.db_bootstrap --database X --recreate   # тестовые БД

Почему это НЕ Alembic-миграция:
- роли — объекты кластера, а не базы. Миграции — per-database: downgrade с DROP ROLE
  сломает соседние БД того же кластера (dev и test живут рядом);
- пароли ролей — секреты, им не место в файлах миграций;
- мигратору, который выполняется на каждом деплое, не нужны CREATEROLE/суперправа.

Миграции (0002) выдают права и проверяют, что роли есть и безопасны.
В проде (managed PostgreSQL) то же самое делает DBA/Terraform один раз; этот скрипт
описывает целевое состояние и годится как one-off job с админскими кредами.

Роли:
  hotelos_migrator  LOGIN. Владелец БД и таблиц, DDL. Подчиняется RLS (FORCE):
                    видит данные только с app.hotel_id.
  hotelos_app       LOGIN. Рантайм API: только DML по явным GRANT. NOSUPERUSER,
                    NOBYPASSRLS, не владеет таблицами → RLS действует всегда.
  hotelos_resolver  NOLOGIN. Владелец SECURITY DEFINER функций-резолверов; только он
                    видит строки поиска тенанта (policy resolver_lookup).
                    Мигратор — член с SET (может назначить владельца функций),
                    но без INHERIT (политики resolver на мигратора не действуют).
"""

import argparse
import sys

import psycopg2
from psycopg2 import sql
from psycopg2.extensions import connection as PgConnection

from app.core.config import Settings, settings

APP_ROLE = "hotelos_app"
MIGRATOR_ROLE = "hotelos_migrator"
RESOLVER_ROLE = "hotelos_resolver"

_SAFE_ATTRS = "NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION"


def _connect(cfg: Settings, database: str) -> PgConnection:
    url = cfg.admin_url(database)
    conn = psycopg2.connect(
        host=url.host,
        port=url.port,
        user=url.username,
        password=url.password,
        dbname=url.database,
    )
    conn.autocommit = True   # CREATE DATABASE не работает внутри транзакции
    return conn


def _role_exists(cur, name: str) -> bool:
    cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,))
    return cur.fetchone() is not None


def _ensure_role(cur, name: str, password: str | None) -> str:
    verb = "ALTER" if _role_exists(cur, name) else "CREATE"
    login = (
        sql.SQL("LOGIN PASSWORD {}").format(sql.Literal(password))
        if password is not None
        else sql.SQL("NOLOGIN")
    )
    # Атрибуты выставляются при каждом запуске: если кто-то руками выдал роли
    # BYPASSRLS, bootstrap это откатит. Смена пароля в env → ротация при запуске.
    cur.execute(
        sql.SQL("{verb} ROLE {name} WITH {login} " + _SAFE_ATTRS).format(
            verb=sql.SQL(verb), name=sql.Identifier(name), login=login
        )
    )
    return "created" if verb == "CREATE" else "updated"


def _ensure_resolver_membership(cur) -> None:
    cur.execute(
        sql.SQL("GRANT {} TO {} WITH INHERIT FALSE, SET TRUE").format(
            sql.Identifier(RESOLVER_ROLE), sql.Identifier(MIGRATOR_ROLE)
        )
    )
    cur.execute(
        """
        SELECT m.inherit_option, m.set_option
        FROM pg_auth_members m
        JOIN pg_roles r ON r.oid = m.roleid
        JOIN pg_roles u ON u.oid = m.member
        WHERE r.rolname = %s AND u.rolname = %s
        """,
        (RESOLVER_ROLE, MIGRATOR_ROLE),
    )
    rows = cur.fetchall()
    if not rows or any(inherit or not set_ for inherit, set_ in rows):
        raise RuntimeError(
            f"{MIGRATOR_ROLE} должен быть членом {RESOLVER_ROLE} с INHERIT FALSE, SET TRUE; "
            f"сейчас: {rows}"
        )


def _ensure_database(cur, database: str, recreate: bool) -> str:
    ident = sql.Identifier(database)
    if recreate:
        cur.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(ident))
    cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (database,))
    if cur.fetchone() is None:
        cur.execute(
            sql.SQL("CREATE DATABASE {} OWNER {}").format(ident, sql.Identifier(MIGRATOR_ROLE))
        )
        result = "created"
    else:
        cur.execute(
            sql.SQL("ALTER DATABASE {} OWNER TO {}").format(ident, sql.Identifier(MIGRATOR_ROLE))
        )
        result = "exists"
    cur.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(ident))
    cur.execute(
        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}, {}").format(
            ident, sql.Identifier(APP_ROLE), sql.Identifier(MIGRATOR_ROLE)
        )
    )
    return result


def _configure_schema(cfg: Settings, database: str) -> None:
    conn = _connect(cfg, database)
    try:
        with conn.cursor() as cur:
            # PG15+ уже не даёт PUBLIC создавать объекты в public — фиксируем явно.
            cur.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
            cur.execute(
                sql.SQL("GRANT USAGE ON SCHEMA public TO {}, {}").format(
                    sql.Identifier(APP_ROLE), sql.Identifier(RESOLVER_ROLE)
                )
            )
    finally:
        conn.close()


def bootstrap(database: str, *, recreate: bool = False, cfg: Settings = settings) -> list[str]:
    if cfg.db_app_user != APP_ROLE or cfg.db_migrator_user != MIGRATOR_ROLE:
        raise RuntimeError(
            f"Миграции выдают права ролям {APP_ROLE}/{MIGRATOR_ROLE}; "
            "DB_APP_USER/DB_MIGRATOR_USER должны совпадать с ними"
        )
    if cfg.db_migrator_password is None:
        raise RuntimeError("DB_MIGRATOR_PASSWORD не задан")

    log: list[str] = []
    conn = _connect(cfg, "postgres")
    try:
        with conn.cursor() as cur:
            log.append(
                f"role {MIGRATOR_ROLE}: "
                + _ensure_role(cur, MIGRATOR_ROLE, cfg.db_migrator_password.get_secret_value())
            )
            log.append(
                f"role {APP_ROLE}: "
                + _ensure_role(cur, APP_ROLE, cfg.db_app_password.get_secret_value())
            )
            log.append(f"role {RESOLVER_ROLE}: " + _ensure_role(cur, RESOLVER_ROLE, None))
            _ensure_resolver_membership(cur)
            log.append(f"database {database}: " + _ensure_database(cur, database, recreate))
    finally:
        conn.close()

    _configure_schema(cfg, database)
    log.append(f"schema public in {database}: grants ok")
    return log


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database", default=settings.postgres_db)
    parser.add_argument(
        "--recreate", action="store_true", help="DROP + CREATE базы (только не production)"
    )
    args = parser.parse_args(argv)

    if args.recreate and settings.environment == "production":
        print("--recreate запрещён в production", file=sys.stderr)
        return 2

    for line in bootstrap(args.database, recreate=args.recreate):
        print(f"  ✓ {line}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
