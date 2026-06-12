from __future__ import annotations

import json
import secrets
from typing import Any, Iterable

from .passwords import hash_password


SENSITIVE_KEYS = {"secret", "token", "password", "access_key", "api_token", "bot_token"}


def row_to_dict(row: Any) -> dict[str, Any]:
    data = dict(row)
    for key, value in list(data.items()):
        if key in {"enabled", "built_in", "auto_rotate_enabled", "dns_sync_enabled"} and value is not None:
            data[key] = bool(value)
    return data


def rows_to_list(rows: Iterable[Any]) -> list[dict[str, Any]]:
    return [row_to_dict(row) for row in rows]


def loads_json(value: str | None, fallback: Any = None) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return fallback


def dumps_json(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"))


def mask_secret(value: str | None) -> str | None:
    if not value:
        return value
    if len(value) <= 8:
        return "****"
    return value[:4] + "..." + value[-4:]


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            lower = key.lower()
            if any(part in lower for part in SENSITIVE_KEYS):
                cleaned[key] = "****"
            else:
                cleaned[key] = redact(item)
        return cleaned
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def bool_to_int(value: bool) -> int:
    return 1 if value else 0


def generate_probe_token() -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    return token, hash_password(token)
