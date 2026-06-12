from __future__ import annotations

import sqlite3
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .auth import clear_session_cookie, create_session_token, current_user, set_session_cookie
from .automation import discover_instances, record_sample, rotate_task, sync_task_dns
from .config import BASE_DIR, settings
from .crypto import secret_box
from .db import get_db, init_db, log_event, utcnow
from .lightsail import LIGHTSAIL_REGIONS
from .notifications import send_channel
from .passwords import verify_password
from .records import bool_to_int, dumps_json, generate_probe_token, loads_json, mask_secret, redact, row_to_dict, rows_to_list
from .scheduler import start_scheduler, stop_scheduler
from .schemas import (
    AgentSamplesIn,
    AwsAccountIn,
    AwsAccountPatch,
    CloudflareAccountIn,
    CloudflareAccountPatch,
    DiscoverRequest,
    LoginRequest,
    NotificationChannelIn,
    NotificationChannelPatch,
    ProbeIn,
    TaskIn,
    TaskPatch,
)


def _dump(model: Any, exclude_unset: bool = False) -> dict[str, Any]:
    if hasattr(model, "model_dump"):
        return model.model_dump(exclude_unset=exclude_unset)
    return model.dict(exclude_unset=exclude_unset)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    start_scheduler(app)
    yield
    await stop_scheduler(app)


def create_app() -> FastAPI:
    app = FastAPI(title=settings.app_name, lifespan=lifespan)
    static_dir = BASE_DIR / "app" / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(static_dir / "index.html")

    return app


app = create_app()


@app.get("/api/config")
async def api_config(user=Depends(current_user)) -> dict[str, Any]:
    return {
        "app_name": settings.app_name,
        "rotation_dry_run": settings.rotation_dry_run,
        "rotation_cooldown_seconds": settings.rotation_cooldown_seconds,
        "lightsail_regions": LIGHTSAIL_REGIONS,
        "user": user,
    }


@app.post("/api/login")
async def login(payload: LoginRequest, response: Response, db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    row = db.execute("SELECT * FROM users WHERE username = ?", (payload.username,)).fetchone()
    if row is None or not verify_password(payload.password, row["password_hash"]):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid username or password")
    token = create_session_token(row["id"], row["username"])
    set_session_cookie(response, token)
    db.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (utcnow(), row["id"]))
    log_event(db, "info", "auth", f"Admin logged in: {row['username']}")
    return {"ok": True, "user": {"id": row["id"], "username": row["username"]}}


@app.post("/api/logout")
async def logout(response: Response, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    clear_session_cookie(response)
    log_event(db, "info", "auth", f"Admin logged out: {user['username']}")
    return {"ok": True}


@app.get("/api/session")
async def session(user=Depends(current_user)) -> dict[str, Any]:
    return {"user": user}


@app.get("/api/dashboard")
async def dashboard(user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    totals = db.execute(
        """
        SELECT
            COUNT(*) AS total,
            SUM(CASE WHEN enabled = 1 THEN 1 ELSE 0 END) AS enabled,
            SUM(CASE WHEN status = 'healthy' THEN 1 ELSE 0 END) AS healthy,
            SUM(CASE WHEN status = 'warning' THEN 1 ELSE 0 END) AS warning,
            SUM(CASE WHEN status = 'critical' THEN 1 ELSE 0 END) AS critical,
            AVG(last_latency_ms) AS avg_latency
        FROM monitor_tasks
        """
    ).fetchone()
    tasks = _list_tasks(db)
    samples = rows_to_list(db.execute("SELECT * FROM samples ORDER BY checked_at DESC LIMIT 400").fetchall())
    logs = rows_to_list(db.execute("SELECT * FROM operation_logs ORDER BY id DESC LIMIT 60").fetchall())
    rotations = rows_to_list(db.execute("SELECT * FROM rotations ORDER BY id DESC LIMIT 20").fetchall())
    probes = rows_to_list(db.execute("SELECT id, name, region, built_in, enabled, last_seen_at FROM probes ORDER BY id").fetchall())
    return {
        "summary": row_to_dict(totals),
        "tasks": tasks,
        "samples": samples,
        "logs": [_safe_log(log) for log in logs],
        "rotations": rotations,
        "probes": probes,
    }


@app.get("/api/aws/accounts")
async def list_aws_accounts(user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.execute("SELECT id, name, access_key_id, default_regions, enabled, created_at, updated_at FROM aws_accounts ORDER BY id DESC").fetchall()
    result = []
    for row in rows:
        item = row_to_dict(row)
        item["default_regions"] = loads_json(item["default_regions"], [])
        item["access_key_id_masked"] = mask_secret(item["access_key_id"])
        result.append(item)
    return result


@app.post("/api/aws/accounts")
async def create_aws_account(payload: AwsAccountIn, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    data = _dump(payload)
    now = utcnow()
    cur = db.execute(
        """
        INSERT INTO aws_accounts (name, access_key_id, secret_access_key, default_regions, enabled, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            data["name"],
            data["access_key_id"],
            secret_box.encrypt(data["secret_access_key"]),
            dumps_json(data["default_regions"]),
            bool_to_int(data["enabled"]),
            now,
            now,
        ),
    )
    log_event(db, "info", "aws", f"Added AWS account {data['name']}")
    return {"id": cur.lastrowid}


@app.patch("/api/aws/accounts/{account_id}")
async def update_aws_account(account_id: int, payload: AwsAccountPatch, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    data = _dump(payload, exclude_unset=True)
    mapping = {
        "name": "name",
        "access_key_id": "access_key_id",
        "secret_access_key": "secret_access_key",
        "default_regions": "default_regions",
        "enabled": "enabled",
    }
    updates, values = [], []
    for key, column in mapping.items():
        if key in data:
            value = data[key]
            if key == "secret_access_key":
                value = secret_box.encrypt(value)
            elif key == "default_regions":
                value = dumps_json(value)
            elif key == "enabled":
                value = bool_to_int(value)
            updates.append(f"{column} = ?")
            values.append(value)
    if not updates:
        return {"ok": True}
    updates.append("updated_at = ?")
    values.extend([utcnow(), account_id])
    db.execute(f"UPDATE aws_accounts SET {', '.join(updates)} WHERE id = ?", values)
    log_event(db, "info", "aws", f"Updated AWS account {account_id}")
    return {"ok": True}


@app.delete("/api/aws/accounts/{account_id}")
async def delete_aws_account(account_id: int, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    db.execute("DELETE FROM aws_accounts WHERE id = ?", (account_id,))
    log_event(db, "warning", "aws", f"Deleted AWS account {account_id}")
    return {"ok": True}


@app.post("/api/aws/accounts/{account_id}/discover")
async def discover_aws(account_id: int, payload: DiscoverRequest, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    instances = await discover_instances(db, account_id, payload.regions)
    return {"instances": instances}


@app.get("/api/cloudflare/accounts")
async def list_cloudflare_accounts(user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.execute("SELECT id, name, account_id, default_zone_id, created_at, updated_at FROM cloudflare_accounts ORDER BY id DESC").fetchall()
    return rows_to_list(rows)


@app.post("/api/cloudflare/accounts")
async def create_cloudflare_account(payload: CloudflareAccountIn, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    data = _dump(payload)
    now = utcnow()
    cur = db.execute(
        """
        INSERT INTO cloudflare_accounts (name, api_token, account_id, default_zone_id, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (data["name"], secret_box.encrypt(data["api_token"]), data.get("account_id"), data.get("default_zone_id"), now, now),
    )
    log_event(db, "info", "cloudflare", f"Added Cloudflare account {data['name']}")
    return {"id": cur.lastrowid}


@app.patch("/api/cloudflare/accounts/{account_id}")
async def update_cloudflare_account(account_id: int, payload: CloudflareAccountPatch, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    data = _dump(payload, exclude_unset=True)
    updates, values = [], []
    for key in ["name", "api_token", "account_id", "default_zone_id"]:
        if key in data:
            value = secret_box.encrypt(data[key]) if key == "api_token" else data[key]
            updates.append(f"{key} = ?")
            values.append(value)
    if updates:
        updates.append("updated_at = ?")
        values.extend([utcnow(), account_id])
        db.execute(f"UPDATE cloudflare_accounts SET {', '.join(updates)} WHERE id = ?", values)
        log_event(db, "info", "cloudflare", f"Updated Cloudflare account {account_id}")
    return {"ok": True}


@app.delete("/api/cloudflare/accounts/{account_id}")
async def delete_cloudflare_account(account_id: int, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    db.execute("DELETE FROM cloudflare_accounts WHERE id = ?", (account_id,))
    log_event(db, "warning", "cloudflare", f"Deleted Cloudflare account {account_id}")
    return {"ok": True}


@app.get("/api/notifications")
async def list_notifications(user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.execute("SELECT id, name, kind, config, enabled, created_at, updated_at FROM notification_channels ORDER BY id DESC").fetchall()
    result = []
    for row in rows:
        item = row_to_dict(row)
        item["config"] = redact(loads_json(secret_box.decrypt(item["config"]), {}))
        result.append(item)
    return result


@app.post("/api/notifications")
async def create_notification(payload: NotificationChannelIn, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    data = _dump(payload)
    now = utcnow()
    cur = db.execute(
        """
        INSERT INTO notification_channels (name, kind, config, enabled, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (data["name"], data["kind"], secret_box.encrypt(dumps_json(data["config"])), bool_to_int(data["enabled"]), now, now),
    )
    log_event(db, "info", "notification", f"Added notification channel {data['name']}")
    return {"id": cur.lastrowid}


@app.patch("/api/notifications/{channel_id}")
async def update_notification(channel_id: int, payload: NotificationChannelPatch, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    data = _dump(payload, exclude_unset=True)
    updates, values = [], []
    for key in ["name", "kind", "config", "enabled"]:
        if key in data:
            value = data[key]
            if key == "config":
                value = secret_box.encrypt(dumps_json(value))
            elif key == "enabled":
                value = bool_to_int(value)
            updates.append(f"{key} = ?")
            values.append(value)
    if updates:
        updates.append("updated_at = ?")
        values.extend([utcnow(), channel_id])
        db.execute(f"UPDATE notification_channels SET {', '.join(updates)} WHERE id = ?", values)
        log_event(db, "info", "notification", f"Updated notification channel {channel_id}")
    return {"ok": True}


@app.post("/api/notifications/{channel_id}/test")
async def test_notification(channel_id: int, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    row = db.execute("SELECT * FROM notification_channels WHERE id = ?", (channel_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Notification channel not found")
    await send_channel(dict(row), "Lightsail Auto IP test", "Notification channel is working.", {"channel_id": channel_id})
    log_event(db, "info", "notification", f"Test notification sent through {row['name']}")
    return {"ok": True}


@app.delete("/api/notifications/{channel_id}")
async def delete_notification(channel_id: int, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    db.execute("DELETE FROM notification_channels WHERE id = ?", (channel_id,))
    log_event(db, "warning", "notification", f"Deleted notification channel {channel_id}")
    return {"ok": True}


@app.get("/api/probes")
async def list_probes(user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.execute("SELECT id, name, region, endpoint_url, built_in, enabled, last_seen_at, created_at, updated_at FROM probes ORDER BY id DESC").fetchall()
    return rows_to_list(rows)


@app.post("/api/probes")
async def create_probe(payload: ProbeIn, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    data = _dump(payload)
    token, token_hash = generate_probe_token()
    now = utcnow()
    cur = db.execute(
        """
        INSERT INTO probes (name, region, endpoint_url, token_hash, built_in, enabled, created_at, updated_at)
        VALUES (?, ?, ?, ?, 0, ?, ?, ?)
        """,
        (data["name"], data["region"], data.get("endpoint_url"), token_hash, bool_to_int(data["enabled"]), now, now),
    )
    log_event(db, "info", "probe", f"Created probe {data['name']}")
    return {"id": cur.lastrowid, "token": token}


@app.delete("/api/probes/{probe_id}")
async def delete_probe(probe_id: int, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    row = db.execute("SELECT built_in FROM probes WHERE id = ?", (probe_id,)).fetchone()
    if row and row["built_in"]:
        raise HTTPException(status_code=400, detail="Built-in probe cannot be deleted")
    db.execute("DELETE FROM probes WHERE id = ?", (probe_id,))
    log_event(db, "warning", "probe", f"Deleted probe {probe_id}")
    return {"ok": True}


@app.get("/api/tasks")
async def list_tasks(user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    return _list_tasks(db)


@app.post("/api/tasks")
async def create_task(payload: TaskIn, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    data = _dump(payload)
    now = utcnow()
    cur = db.execute(
        """
        INSERT INTO monitor_tasks (
            name, target_host, target_port, protocol, path, aws_account_id, lightsail_region, instance_name,
            rotation_mode, cloudflare_account_id, cf_zone_id, cf_record_id, cf_record_name,
            interval_seconds, timeout_seconds, packet_count, loss_threshold, latency_threshold_ms,
            failure_threshold, recovery_threshold, auto_rotate_enabled, dns_sync_enabled, enabled,
            created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            data["name"],
            data["target_host"],
            data["target_port"],
            data["protocol"],
            data["path"],
            data.get("aws_account_id"),
            data.get("lightsail_region"),
            data.get("instance_name"),
            data["rotation_mode"],
            data.get("cloudflare_account_id"),
            data.get("cf_zone_id"),
            data.get("cf_record_id"),
            data.get("cf_record_name"),
            data["interval_seconds"],
            data["timeout_seconds"],
            data["packet_count"],
            data["loss_threshold"],
            data["latency_threshold_ms"],
            data["failure_threshold"],
            data["recovery_threshold"],
            bool_to_int(data["auto_rotate_enabled"]),
            bool_to_int(data["dns_sync_enabled"]),
            bool_to_int(data["enabled"]),
            now,
            now,
        ),
    )
    log_event(db, "info", "task", f"Created monitor task {data['name']}", task_id=cur.lastrowid)
    return {"id": cur.lastrowid}


@app.patch("/api/tasks/{task_id}")
async def update_task(task_id: int, payload: TaskPatch, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    data = _dump(payload, exclude_unset=True)
    allowed = [
        "name",
        "target_host",
        "target_port",
        "protocol",
        "path",
        "aws_account_id",
        "lightsail_region",
        "instance_name",
        "rotation_mode",
        "cloudflare_account_id",
        "cf_zone_id",
        "cf_record_id",
        "cf_record_name",
        "interval_seconds",
        "timeout_seconds",
        "packet_count",
        "loss_threshold",
        "latency_threshold_ms",
        "failure_threshold",
        "recovery_threshold",
        "auto_rotate_enabled",
        "dns_sync_enabled",
        "enabled",
    ]
    updates, values = [], []
    for key in allowed:
        if key in data:
            value = data[key]
            if key in {"auto_rotate_enabled", "dns_sync_enabled", "enabled"}:
                value = bool_to_int(value)
            updates.append(f"{key} = ?")
            values.append(value)
    if updates:
        updates.append("updated_at = ?")
        values.extend([utcnow(), task_id])
        db.execute(f"UPDATE monitor_tasks SET {', '.join(updates)} WHERE id = ?", values)
        log_event(db, "info", "task", f"Updated monitor task {task_id}", task_id=task_id)
    return {"ok": True}


@app.delete("/api/tasks/{task_id}")
async def delete_task(task_id: int, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    db.execute("DELETE FROM monitor_tasks WHERE id = ?", (task_id,))
    log_event(db, "warning", "task", f"Deleted monitor task {task_id}")
    return {"ok": True}


@app.post("/api/tasks/{task_id}/pause")
async def pause_task(task_id: int, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    db.execute("UPDATE monitor_tasks SET enabled = 0, updated_at = ? WHERE id = ?", (utcnow(), task_id))
    log_event(db, "warning", "manual", f"Paused task {task_id}", task_id=task_id)
    return {"ok": True}


@app.post("/api/tasks/{task_id}/resume")
async def resume_task(task_id: int, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    db.execute("UPDATE monitor_tasks SET enabled = 1, updated_at = ? WHERE id = ?", (utcnow(), task_id))
    log_event(db, "info", "manual", f"Resumed task {task_id}", task_id=task_id)
    return {"ok": True}


@app.post("/api/tasks/{task_id}/rotate")
async def rotate_now(task_id: int, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    return await rotate_task(db, task_id, actor=user["username"], reason="manual")


@app.post("/api/tasks/{task_id}/sync-dns")
async def sync_dns_now(task_id: int, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    return await sync_task_dns(db, task_id)


@app.get("/api/tasks/{task_id}/samples")
async def task_samples(task_id: int, hours: int = 24, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=int(hours))).isoformat(timespec="seconds")
    rows = db.execute(
        """
        SELECT * FROM samples
        WHERE task_id = ? AND checked_at >= ?
        ORDER BY checked_at ASC
        """,
        (task_id, cutoff),
    ).fetchall()
    return rows_to_list(rows)


@app.get("/api/logs")
async def list_logs(limit: int = 200, user=Depends(current_user), db: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.execute("SELECT * FROM operation_logs ORDER BY id DESC LIMIT ?", (min(max(limit, 1), 1000),)).fetchall()
    return [_safe_log(row_to_dict(row)) for row in rows]


@app.get("/api/agent/v1/tasks")
async def agent_tasks(request: Request, db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    probe = _authenticate_probe(request, db)
    if not settings.allow_agent_task_pull:
        return {"probe": _public_probe(probe), "tasks": []}
    rows = db.execute(
        """
        SELECT id, name, target_host, target_port, protocol, path, interval_seconds, timeout_seconds, packet_count
        FROM monitor_tasks
        WHERE enabled = 1
        ORDER BY id
        """
    ).fetchall()
    return {"probe": _public_probe(probe), "tasks": rows_to_list(rows)}


@app.post("/api/agent/v1/samples")
async def agent_samples(payload: AgentSamplesIn, request: Request, db: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    probe = _authenticate_probe(request, db)
    accepted = 0
    for sample in payload.samples:
        data = _dump(sample)
        await record_sample(
            db,
            data["task_id"],
            probe["id"],
            data.get("latency_ms"),
            data["packet_loss"],
            data["status"],
            data.get("error"),
            checked_at=data.get("checked_at"),
            source=f"probe:{probe['name']}",
        )
        accepted += 1
    return {"accepted": accepted}


def _authenticate_probe(request: Request, db: sqlite3.Connection) -> dict[str, Any]:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Probe token required")
    token = auth.split(" ", 1)[1].strip()
    rows = db.execute("SELECT * FROM probes WHERE enabled = 1 AND token_hash IS NOT NULL").fetchall()
    for row in rows:
        if verify_password(token, row["token_hash"]):
            db.execute("UPDATE probes SET last_seen_at = ?, updated_at = ? WHERE id = ?", (utcnow(), utcnow(), row["id"]))
            return dict(row)
    raise HTTPException(status_code=401, detail="Invalid probe token")


def _public_probe(probe: dict[str, Any]) -> dict[str, Any]:
    return {"id": probe["id"], "name": probe["name"], "region": probe["region"]}


def _list_tasks(db: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = db.execute(
        """
        SELECT
            t.*,
            a.name AS aws_account_name,
            c.name AS cloudflare_account_name
        FROM monitor_tasks t
        LEFT JOIN aws_accounts a ON a.id = t.aws_account_id
        LEFT JOIN cloudflare_accounts c ON c.id = t.cloudflare_account_id
        ORDER BY t.id DESC
        """
    ).fetchall()
    return rows_to_list(rows)


def _safe_log(log: dict[str, Any]) -> dict[str, Any]:
    if "metadata" in log:
        log["metadata"] = redact(loads_json(log.get("metadata"), {}))
    return log
