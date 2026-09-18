"""Логи в stdout (12-factor): JSON вне local, человекочитаемо локально.

PII не пишем: email — только mask_email(), IP — только keyed_hash, идентификатор
сессии — только префикс sha256 (сырой sid в логи не попадает никогда).
"""

import logging

import structlog


def configure_logging(*, json_logs: bool, level: int = logging.INFO) -> None:
    renderer = (
        structlog.processors.JSONRenderer()
        if json_logs
        else structlog.dev.ConsoleRenderer(colors=False)
    )
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.format_exc_info,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.PrintLoggerFactory(),
        # False: structlog.testing.capture_logs() должен перехватывать уже созданные логгеры.
        cache_logger_on_first_use=False,
    )


def mask_email(email: str) -> str:
    """reception@demo.hotelos.uz → r***@demo.hotelos.uz"""
    local, sep, domain = email.partition("@")
    if not sep:
        return "***"
    return f"{local[:1]}***@{domain}"
