from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

Driver = Literal["asyncpg", "psycopg2"]


class Settings(BaseSettings):
    """Вся конфигурация — из окружения (12-factor). Никаких секретов в коде."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "HotelOS API"
    app_version: str = "0.1.0"
    environment: str = "local"          # local | staging | production
    debug: bool = True

    # ── PostgreSQL ──────────────────────────────────────────────
    postgres_host: str = "postgres"
    postgres_port: int = 5432
    postgres_db: str = "hotelos"

    # Рантайм приложения. Роль БЕЗ SUPERUSER/BYPASSRLS — подчиняется RLS.
    db_app_user: str = "hotelos_app"
    db_app_password: SecretStr  # обязателен: пароля по умолчанию в коде быть не должно
    db_pool_size: int = 10
    db_max_overflow: int = 10

    # Миграции и seed. Владелец таблиц. Нужен только alembic/seed, не API.
    db_migrator_user: str = "hotelos_migrator"
    db_migrator_password: SecretStr | None = None

    # Суперпользователь кластера — только bootstrap ролей и тестовые БД.
    # В проде этих переменных у API-контейнера быть не должно.
    postgres_user: str | None = None
    postgres_password: SecretStr | None = None

    # ── Redis ───────────────────────────────────────────────────
    redis_url: str = "redis://redis:6379/0"

    # ── Фронтенд ────────────────────────────────────────────────
    frontend_origin: str = "http://localhost:3000"
    guest_app_url: str = "http://localhost:3000"   # база для QR-ссылок: {guest_app_url}/g/{token}

    # ── Seed (только local/dev) ─────────────────────────────────
    seed_staff_password: SecretStr | None = None

    def _url(
        self, user: str, password: SecretStr | None, driver: Driver, database: str | None
    ) -> URL:
        return URL.create(
            drivername=f"postgresql+{driver}",
            username=user,
            password=password.get_secret_value() if password else None,
            host=self.postgres_host,
            port=self.postgres_port,
            database=database or self.postgres_db,
        )

    @property
    def database_url(self) -> URL:
        """Рантайм API (asyncpg, роль hotelos_app)."""
        return self._url(self.db_app_user, self.db_app_password, "asyncpg", None)

    def migrator_url(self, driver: Driver = "psycopg2", database: str | None = None) -> URL:
        if self.db_migrator_password is None:
            raise RuntimeError("DB_MIGRATOR_PASSWORD не задан — он нужен для миграций и seed")
        return self._url(self.db_migrator_user, self.db_migrator_password, driver, database)

    def admin_url(self, database: str = "postgres") -> URL:
        if not self.postgres_user or self.postgres_password is None:
            raise RuntimeError(
                "POSTGRES_USER/POSTGRES_PASSWORD не заданы — они нужны только для "
                "bootstrap ролей и тестовой БД"
            )
        return self._url(self.postgres_user, self.postgres_password, "psycopg2", database)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
