"""Валидация requests.payload по service_types.form_schema (JSON Schema 2020-12)."""

import json
from datetime import datetime
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from app.core.errors import AppError

MAX_PAYLOAD_BYTES = 4096

_formats = FormatChecker(formats=())


@_formats.checks("date-time", raises=ValueError)
def _is_datetime(value: object) -> bool:
    # RFC 3339: смещение обязательно. «Такси в 06:30» без зоны неоднозначно.
    if not isinstance(value, str):
        return True
    if datetime.fromisoformat(value).tzinfo is None:
        raise ValueError("date-time must include a timezone offset")
    return True


class InvalidPayload(AppError):
    status_code = 422
    code = "invalid_payload"
    message = "Request data does not match the service form"


def validate_payload(form_schema: dict[str, Any], payload: dict[str, Any]) -> None:
    size = len(json.dumps(payload, ensure_ascii=False).encode())
    if size > MAX_PAYLOAD_BYTES:
        raise InvalidPayload(details={"errors": [{"path": "", "message": "payload is too large"}]})
    validator = Draft202012Validator(form_schema, format_checker=_formats)
    errors = sorted(validator.iter_errors(payload), key=lambda e: list(e.absolute_path))
    if errors:
        raise InvalidPayload(
            details={
                "errors": [
                    {
                        "path": "/" + "/".join(str(part) for part in error.absolute_path),
                        "message": error.message,
                    }
                    for error in errors
                ]
            }
        )
