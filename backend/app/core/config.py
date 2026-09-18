from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Вся конфигурация — из окружения (12-factor). Никаких значений в коде."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "HotelOS API"
    app_version: str = "0.1.0"
    environment: str = "local"          # local | staging | production
    debug: bool = True

    # Postgres
    postgres_host: str = "postgres"
    postgres_port: int = 5432
    postgres_db: str = "hotelos"
    postgres_user: str = "hotelos"
    postgres_password: str  # обязателен: пароля по умолчанию в коде быть не должно

    # Redis
    redis_url: str = "redis://redis:6379/0"

    # CORS / фронтенд
    frontend_origin: str = "http://localhost:3000"

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def alembic_url(self) -> str:
        # Alembic ходит синхронным драйвером
        return (
            f"postgresql+psycopg2://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
