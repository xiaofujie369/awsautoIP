from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import settings
from .passwords import hash_password


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _db_path() -> Path:
    if not settings.database_url.startswith("sqlite:///"):
        raise RuntimeError("Only sqlite:/// DATABASE_URL is supported in this lightweight build")
    return Path(settings.database_url.replace("sqlite:///", "", 1)).resolve()


def connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def get_db() -> Iterator[sqlite3.Connection]:
    with connection() as conn:
        yield conn


def init_db() -> None:
    with connection() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                last_login_at TEXT
            );

            CREATE TABLE IF NOT EXISTS aws_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                access_key_id TEXT NOT NULL,
                secret_access_key TEXT NOT NULL,
                default_regions TEXT NOT NULL DEFAULT '[]',
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS cloudflare_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                api_token TEXT NOT NULL,
                account_id TEXT,
                default_zone_id TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS notification_channels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                kind TEXT NOT NULL,
                config TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS probes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                region TEXT NOT NULL,
                token_hash TEXT,
                endpoint_url TEXT,
                built_in INTEGER NOT NULL DEFAULT 0,
                enabled INTEGER NOT NULL DEFAULT 1,
                last_seen_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS monitor_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                target_host TEXT NOT NULL,
                target_port INTEGER NOT NULL DEFAULT 443,
                protocol TEXT NOT NULL DEFAULT 'tcp',
                path TEXT NOT NULL DEFAULT '/',
                aws_account_id INTEGER,
                lightsail_region TEXT,
                instance_name TEXT,
                rotation_mode TEXT NOT NULL DEFAULT 'static_ip',
                cloudflare_account_id INTEGER,
                cf_zone_id TEXT,
                cf_record_id TEXT,
                cf_record_name TEXT,
                interval_seconds INTEGER NOT NULL DEFAULT 60,
                timeout_seconds INTEGER NOT NULL DEFAULT 5,
                packet_count INTEGER NOT NULL DEFAULT 3,
                loss_threshold REAL NOT NULL DEFAULT 60,
                latency_threshold_ms REAL NOT NULL DEFAULT 1000,
                failure_threshold INTEGER NOT NULL DEFAULT 3,
                recovery_threshold INTEGER NOT NULL DEFAULT 2,
                auto_rotate_enabled INTEGER NOT NULL DEFAULT 0,
                dns_sync_enabled INTEGER NOT NULL DEFAULT 0,
                enabled INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'unknown',
                consecutive_failures INTEGER NOT NULL DEFAULT 0,
                consecutive_successes INTEGER NOT NULL DEFAULT 0,
                last_checked_at TEXT,
                last_latency_ms REAL,
                last_loss_percent REAL,
                last_rotation_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (aws_account_id) REFERENCES aws_accounts(id) ON DELETE SET NULL,
                FOREIGN KEY (cloudflare_account_id) REFERENCES cloudflare_accounts(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS samples (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                probe_id INTEGER,
                checked_at TEXT NOT NULL,
                latency_ms REAL,
                packet_loss REAL NOT NULL,
                status TEXT NOT NULL,
                error TEXT,
                FOREIGN KEY (task_id) REFERENCES monitor_tasks(id) ON DELETE CASCADE,
                FOREIGN KEY (probe_id) REFERENCES probes(id) ON DELETE SET NULL
            );

            CREATE INDEX IF NOT EXISTS idx_samples_task_time ON samples(task_id, checked_at);

            CREATE TABLE IF NOT EXISTS operation_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                level TEXT NOT NULL,
                category TEXT NOT NULL,
                message TEXT NOT NULL,
                task_id INTEGER,
                metadata TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (task_id) REFERENCES monitor_tasks(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS rotations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                old_ip TEXT,
                new_ip TEXT,
                mode TEXT NOT NULL,
                status TEXT NOT NULL,
                error TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (task_id) REFERENCES monitor_tasks(id) ON DELETE CASCADE
            );
            """
        )
        _ensure_admin(db)
        _ensure_builtin_probe(db)


def _ensure_admin(db: sqlite3.Connection) -> None:
    row = db.execute("SELECT id FROM users WHERE username = ?", (settings.admin_username,)).fetchone()
    if row is None:
        db.execute(
            "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
            (settings.admin_username, hash_password(settings.admin_password), utcnow()),
        )


def _ensure_builtin_probe(db: sqlite3.Connection) -> None:
    row = db.execute("SELECT id FROM probes WHERE built_in = 1").fetchone()
    if row is None:
        now = utcnow()
        db.execute(
            """
            INSERT INTO probes (name, region, built_in, enabled, last_seen_at, created_at, updated_at)
            VALUES (?, ?, 1, 1, ?, ?, ?)
            """,
            ("panel-local", "local", now, now, now),
        )


def log_event(db: sqlite3.Connection, level: str, category: str, message: str, task_id: int | None = None, metadata: dict[str, Any] | None = None) -> None:
    db.execute(
        """
        INSERT INTO operation_logs (level, category, message, task_id, metadata, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (level, category, message, task_id, json.dumps(metadata or {}, separators=(",", ":")), utcnow()),
    )


def prune_old_samples(db: sqlite3.Connection) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(days=settings.sample_retention_days)
    result = db.execute("DELETE FROM samples WHERE checked_at < ?", (cutoff.isoformat(timespec="seconds"),))
    return result.rowcount or 0
