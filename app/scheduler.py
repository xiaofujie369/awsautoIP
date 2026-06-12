from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI

from .automation import record_sample
from .config import settings
from .db import connection, log_event, prune_old_samples, utcnow
from .monitoring import check_task


def start_scheduler(app: FastAPI) -> None:
    app.state.scheduler_task = asyncio.create_task(_scheduler_loop())


async def stop_scheduler(app: FastAPI) -> None:
    task = getattr(app.state, "scheduler_task", None)
    if task:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


async def _scheduler_loop() -> None:
    prune_tick = 0
    while True:
        try:
            await run_due_checks()
            prune_tick += 1
            if prune_tick >= 360:
                prune_tick = 0
                with connection() as db:
                    deleted = prune_old_samples(db)
                    if deleted:
                        log_event(db, "info", "maintenance", f"Pruned {deleted} old samples")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            with connection() as db:
                log_event(db, "error", "scheduler", f"Scheduler loop failed: {exc}")
        await asyncio.sleep(settings.monitor_tick_seconds)


async def run_due_checks() -> None:
    due_tasks = _load_due_tasks()
    if not due_tasks:
        return
    for task in due_tasks:
        with connection() as db:
            probe = db.execute("SELECT id FROM probes WHERE built_in = 1 ORDER BY id LIMIT 1").fetchone()
            probe_id = probe["id"] if probe else None
            if probe_id:
                db.execute("UPDATE probes SET last_seen_at = ?, updated_at = ? WHERE id = ?", (utcnow(), utcnow(), probe_id))
        try:
            sample = await check_task(task)
            with connection() as db:
                await record_sample(db, task["id"], probe_id, sample["latency_ms"], sample["packet_loss"], sample["status"], sample["error"], source="panel")
        except Exception as exc:
            with connection() as db:
                log_event(db, "error", "monitor", f"Check failed for {task['name']}: {exc}", task_id=task["id"])


def _load_due_tasks() -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc)
    due: list[dict[str, Any]] = []
    with connection() as db:
        rows = db.execute("SELECT * FROM monitor_tasks WHERE enabled = 1 ORDER BY id").fetchall()
    for row in rows:
        task = dict(row)
        last_checked = _parse_time(task.get("last_checked_at"))
        if last_checked is None:
            due.append(task)
            continue
        elapsed = (now - last_checked).total_seconds()
        if elapsed >= int(task.get("interval_seconds") or 60):
            due.append(task)
    return due


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None

