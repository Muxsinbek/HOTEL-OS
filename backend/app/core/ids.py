import secrets
import time
import uuid

_TS_MASK = (1 << 48) - 1


def uuid7() -> uuid.UUID:
    """UUIDv7 (RFC 9562): 48 бит unix-ms + 74 бита случайности.

    Монотонно растёт во времени → вставки в B-tree идут «в хвост» индекса,
    что важно для append-heavy таблиц (requests, request_events, audit_log).
    В Python 3.12 и PostgreSQL 16 встроенного uuid7 нет.
    """
    ts_ms = time.time_ns() // 1_000_000
    value = (
        (ts_ms & _TS_MASK) << 80
        | 0x7 << 76                    # version
        | secrets.randbits(12) << 64   # rand_a
        | 0b10 << 62                   # variant RFC 4122
        | secrets.randbits(62)         # rand_b
    )
    return uuid.UUID(int=value)
