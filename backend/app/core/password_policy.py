"""Политика паролей персонала (NIST SP 800-63B): длина + проверка по словарю, без
обязательных спецсимволов — они порождают «Password1!», а не стойкие пароли.
"""

from functools import lru_cache
from pathlib import Path

MIN_LENGTH = 10
# Верхняя граница против DoS: argon2 от мегабайтного «пароля» — лишняя работа.
MAX_LENGTH = 128

DENYLIST_PATH = Path(__file__).with_name("password_denylist.txt")


@lru_cache(maxsize=1)
def _denylist() -> frozenset[str]:
    with DENYLIST_PATH.open(encoding="utf-8") as f:
        return frozenset(
            line.strip().lower() for line in f if line.strip() and not line.startswith("#")
        )


def password_problems(
    password: str, *, email: str, current_password: str | None = None
) -> list[str]:
    """Коды нарушений политики; пустой список — пароль допустим."""
    problems: list[str] = []
    if len(password) < MIN_LENGTH:
        problems.append("too_short")
    if len(password) > MAX_LENGTH:
        problems.append("too_long")

    lowered = password.lower()
    if lowered in _denylist():
        problems.append("too_common")

    email = email.strip().lower()
    if lowered in {email, email.split("@", 1)[0]}:
        problems.append("matches_email")

    if current_password is not None and password == current_password:
        problems.append("same_as_current")
    return problems
