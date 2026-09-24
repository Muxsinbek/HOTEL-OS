from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, model_validator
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

    # ── Безопасность ────────────────────────────────────────────
    # HMAC-ключ: псевдонимизация IP/UA/email (keyed_hash) и CSRF-токены.
    # Обязателен; вне local — не короче 32 символов и не dev-заглушка.
    secret_key: SecretStr

    # Сессии персонала (Redis)
    session_idle_ttl_seconds: int = 12 * 3600
    session_absolute_ttl_seconds: int = 30 * 24 * 3600
    session_touch_interval_seconds: int = 60

    # argon2id (RFC 9106 low-memory: t=3, m=64 MiB, p=4)
    argon2_time_cost: int = 3
    argon2_memory_cost_kib: int = 64 * 1024
    argon2_parallelism: int = 4
    # Одновременных хеширований на процесс: каждое берёт 64 MiB RAM и ядро CPU.
    argon2_max_concurrency: int = 4

    # Защита входа (app/modules/auth/throttle.py)
    login_delay_cap_seconds: int = 8               # задержка по (аккаунт, IP): 0/1/2/4/8 с
    login_delay_reset_seconds: int = 15 * 60       # сброс задержки без новых неудач
    login_attack_window_seconds: int = 3600        # распределённая атака: за окно...
    login_attack_min_failures: int = 20            # ...не меньше N неудач...
    login_attack_min_ips: int = 3                  # ...с не меньше M разных IP → блок
    login_admin_max_failed_attempts: int = 5       # hotel_admin: N неудач подряд → блок
    login_lock_seconds: int = 15 * 60

    # ── Печать QR-табличек ──────────────────────────────────────
    # TTF с кириллицей и узбекской латиницей (fonts-dejavu-core в образе).
    pdf_font_regular: str = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    pdf_font_bold: str = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    # Окно повторной загрузки PDF: токены задания печати живут в Redis столько.
    qr_print_job_ttl_seconds: int = 24 * 3600
    # Окно можно выключить целиком: печать останется, перепечатка — нет.
    print_reprint_enabled: bool = True
    # 32 байта (base64url или hex) для AES-GCM над токенами печати. Пусто — ключ
    # выводится из SECRET_KEY: в Redis его всё равно нет, но ротировать отдельно нельзя.
    print_token_key: SecretStr = SecretStr("")

    # ── Telegram ────────────────────────────────────────────────
    # Пусто — бот выключен: заявки живут в дашборде, отправка не ставится в очередь.
    telegram_bot_token: SecretStr = SecretStr("")
    # Секрет в пути вебхука и в заголовке X-Telegram-Bot-Api-Secret-Token.
    telegram_webhook_secret: SecretStr = SecretStr("")
    telegram_api_url: str = "https://api.telegram.org"
    # Локальная разработка без публичного URL: воркер сам забирает апдейты (getUpdates).
    # В проде — только вебхук: polling и вебхук одновременно Telegram не разрешает.
    telegram_use_polling: bool = False
    telegram_link_code_ttl_seconds: int = 15 * 60
    telegram_send_timeout_seconds: float = 10.0
    telegram_max_attempts: int = 6          # 1 + 5 повторов с backoff
    telegram_retry_base_seconds: float = 2.0

    # ── Эскалация ───────────────────────────────────────────────
    escalation_reminder_minutes: int = 10   # new без ответа → повтор в группу
    escalation_admin_minutes: int = 30      # new без ответа → личное сообщение админу
    escalation_poll_seconds: float = 30.0

    # ── Перевод комментариев гостя ──────────────────────────────
    translator_provider: str = "none"       # none | libretranslate
    translator_url: str = ""
    translator_api_key: SecretStr = SecretStr("")
    translator_timeout_seconds: float = 2.0

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_bot_token.get_secret_value())

    @property
    def cookie_secure(self) -> bool:
        return self.environment != "local"

    @model_validator(mode="after")
    def _check_secret_key(self) -> "Settings":
        key = self.secret_key.get_secret_value()
        if self.environment != "local" and (len(key) < 32 or key.startswith("local-dev")):
            raise ValueError("SECRET_KEY: вне local нужен случайный ключ длиной >= 32 символов")
        return self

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
