from __future__ import annotations

import sqlite3
from typing import Any

import httpx

from .config import settings
from .crypto import secret_box
from .db import log_event
from .records import loads_json, redact


async def send_all(db: sqlite3.Connection, title: str, text: str, metadata: dict[str, Any] | None = None, task_id: int | None = None) -> None:
    rows = db.execute("SELECT * FROM notification_channels WHERE enabled = 1 ORDER BY id").fetchall()
    for row in rows:
        try:
            await send_channel(dict(row), title, text, metadata or {})
            log_event(db, "info", "notification", f"Sent notification through {row['name']}", task_id=task_id)
        except Exception as exc:
            log_event(
                db,
                "error",
                "notification",
                f"Notification failed on {row['name']}: {exc}",
                task_id=task_id,
                metadata=redact(metadata or {}),
            )


async def send_channel(channel: dict[str, Any], title: str, text: str, metadata: dict[str, Any] | None = None) -> None:
    config = loads_json(secret_box.decrypt(channel["config"]), {})
    if channel["kind"] == "telegram":
        await _send_telegram(config, title, text)
    elif channel["kind"] == "webhook":
        await _send_webhook(config, title, text, metadata or {})
    else:
        raise ValueError(f"Unsupported notification channel: {channel['kind']}")


async def _send_telegram(config: dict[str, Any], title: str, text: str) -> None:
    token = config.get("bot_token")
    chat_id = config.get("chat_id")
    if not token or not chat_id:
        raise ValueError("Telegram bot_token and chat_id are required")
    payload = {"chat_id": chat_id, "text": f"{title}\n{text}", "disable_web_page_preview": True}
    async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
        response = await client.post(f"https://api.telegram.org/bot{token}/sendMessage", json=payload)
        response.raise_for_status()


async def _send_webhook(config: dict[str, Any], title: str, text: str, metadata: dict[str, Any]) -> None:
    url = config.get("url")
    if not url:
        raise ValueError("Webhook url is required")
    headers = config.get("headers") or {}
    payload = {"title": title, "text": text, "metadata": metadata}
    async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
        response = await client.post(url, headers=headers, json=payload, timeout=settings.request_timeout_seconds)
        response.raise_for_status()
