from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timezone
from typing import Any

from .cloudflare import CloudflareClient
from .config import settings
from .crypto import secret_box
from .db import log_event, utcnow
from .lightsail import LIGHTSAIL_REGIONS, LightsailService, RotationResult
from .notifications import send_all
from .records import loads_json, redact
from .state import StateInput, Thresholds, apply_thresholds


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _task_thresholds(task: dict[str, Any]) -> Thresholds:
    return Thresholds(
        loss_threshold=float(task["loss_threshold"]),
        latency_threshold_ms=float(task["latency_threshold_ms"]),
        failure_threshold=max(1, int(task["failure_threshold"])),
        recovery_threshold=max(1, int(task["recovery_threshold"])),
    )


async def record_sample(
    db: sqlite3.Connection,
    task_id: int,
    probe_id: int | None,
    latency_ms: float | None,
    packet_loss: float,
    status: str,
    error: str | None,
    checked_at: str | None = None,
    source: str = "panel",
) -> dict[str, Any]:
    task_row = db.execute("SELECT * FROM monitor_tasks WHERE id = ?", (task_id,)).fetchone()
    if task_row is None:
        raise ValueError(f"Task not found: {task_id}")
    task = dict(task_row)
    checked_at = checked_at or utcnow()

    db.execute(
        """
        INSERT INTO samples (task_id, probe_id, checked_at, latency_ms, packet_loss, status, error)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (task_id, probe_id, checked_at, latency_ms, packet_loss, status, error),
    )

    thresholds = _task_thresholds(task)
    result = apply_thresholds(
        StateInput(
            ok=status != "critical",
            latency_ms=latency_ms,
            packet_loss=packet_loss,
            consecutive_failures=int(task["consecutive_failures"]),
            consecutive_successes=int(task["consecutive_successes"]),
            current_status=task["status"],
        ),
        thresholds,
    )

    db.execute(
        """
        UPDATE monitor_tasks
        SET status = ?, consecutive_failures = ?, consecutive_successes = ?,
            last_checked_at = ?, last_latency_ms = ?, last_loss_percent = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            result.status,
            result.consecutive_failures,
            result.consecutive_successes,
            checked_at,
            latency_ms,
            packet_loss,
            utcnow(),
            task_id,
        ),
    )

    if result.recovered:
        log_event(db, "info", "monitor", f"Task recovered: {task['name']}", task_id=task_id, metadata={"source": source})
        await send_all(db, "Monitor recovered", f"{task['name']} is healthy again.", {"task": task["name"], "source": source}, task_id)

    if result.threshold_reached:
        log_event(
            db,
            "warning",
            "monitor",
            f"Failure threshold reached for {task['name']}",
            task_id=task_id,
            metadata={"latency_ms": latency_ms, "packet_loss": packet_loss, "source": source, "error": error},
        )
        if int(task["auto_rotate_enabled"]):
            await rotate_task(db, task_id, actor="system", reason="failure_threshold")

    return {"task_id": task_id, "status": result.status, "threshold_reached": result.threshold_reached}


async def discover_instances(db: sqlite3.Connection, account_id: int, regions: list[str] | None = None) -> list[dict[str, Any]]:
    account = db.execute("SELECT * FROM aws_accounts WHERE id = ?", (account_id,)).fetchone()
    if account is None:
        raise ValueError("AWS account not found")
    account_data = dict(account)
    selected_regions = regions or loads_json(account_data["default_regions"], []) or LIGHTSAIL_REGIONS
    secret = secret_box.decrypt(account_data["secret_access_key"])
    results: list[dict[str, Any]] = []

    for region in selected_regions:
        try:
            service = LightsailService(account_data["access_key_id"], secret or "", region)
            instances = await asyncio.to_thread(service.list_instances)
            for instance in instances:
                results.append(
                    {
                        "region": region,
                        "name": instance.get("name"),
                        "state": (instance.get("state") or {}).get("name"),
                        "public_ip": instance.get("publicIpAddress"),
                        "blueprint": (instance.get("blueprintName") or instance.get("blueprintId")),
                        "bundle": instance.get("bundleId"),
                    }
                )
            log_event(db, "info", "aws", f"Discovered {len(instances)} Lightsail instances in {region}")
        except Exception as exc:
            log_event(db, "error", "aws", f"Discovery failed in {region}: {exc}", metadata={"region": region})
    return results


async def rotate_task(db: sqlite3.Connection, task_id: int, actor: str = "manual", reason: str = "manual") -> dict[str, Any]:
    task_row = db.execute("SELECT * FROM monitor_tasks WHERE id = ?", (task_id,)).fetchone()
    if task_row is None:
        raise ValueError("Task not found")
    task = dict(task_row)
    if not task.get("aws_account_id") or not task.get("lightsail_region") or not task.get("instance_name"):
        raise ValueError("Task must be bound to an AWS account, region, and Lightsail instance")

    last_rotation_at = _parse_time(task.get("last_rotation_at"))
    if actor == "system" and last_rotation_at:
        age = (datetime.now(timezone.utc) - last_rotation_at).total_seconds()
        if age < settings.rotation_cooldown_seconds:
            log_event(db, "warning", "rotation", f"Rotation cooldown active for {task['name']}", task_id=task_id, metadata={"age_seconds": age})
            return {"status": "cooldown", "task_id": task_id}

    db.execute("UPDATE monitor_tasks SET status = ?, updated_at = ? WHERE id = ?", ("rotating", utcnow(), task_id))
    log_event(db, "warning", "rotation", f"Rotation requested for {task['name']}", task_id=task_id, metadata={"actor": actor, "reason": reason})

    if settings.rotation_dry_run:
        db.execute(
            """
            INSERT INTO rotations (task_id, old_ip, new_ip, mode, status, error, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (task_id, task.get("target_host"), None, task["rotation_mode"], "dry_run", None, utcnow()),
        )
        db.execute(
            "UPDATE monitor_tasks SET status = ?, last_rotation_at = ?, updated_at = ? WHERE id = ?",
            ("warning", utcnow(), utcnow(), task_id),
        )
        await send_all(db, "Dry-run rotation", f"{task['name']} reached the rotation path, but ROTATION_DRY_RUN is enabled.", {"task": task["name"], "reason": reason}, task_id)
        return {"status": "dry_run", "task_id": task_id}

    try:
        account = db.execute("SELECT * FROM aws_accounts WHERE id = ?", (task["aws_account_id"],)).fetchone()
        if account is None:
            raise ValueError("AWS account not found")
        account_data = dict(account)
        service = LightsailService(account_data["access_key_id"], secret_box.decrypt(account_data["secret_access_key"]) or "", task["lightsail_region"])
        result: RotationResult = await asyncio.to_thread(service.rotate, task["instance_name"], task["rotation_mode"])
        new_ip = result.new_ip
        if not new_ip:
            raise RuntimeError("AWS rotation did not return a new public IP")

        dns_result = None
        if int(task["dns_sync_enabled"]):
            dns_result = await sync_task_dns(db, task_id, new_ip)

        db.execute(
            """
            INSERT INTO rotations (task_id, old_ip, new_ip, mode, status, error, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (task_id, result.old_ip, new_ip, result.mode, "success", None, utcnow()),
        )
        db.execute(
            """
            UPDATE monitor_tasks
            SET target_host = CASE WHEN cf_record_name IS NULL OR cf_record_name = '' THEN ? ELSE target_host END,
                status = ?, consecutive_failures = 0, consecutive_successes = 0,
                last_rotation_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_ip, "unknown", utcnow(), utcnow(), task_id),
        )
        log_event(db, "info", "rotation", f"Rotation completed for {task['name']}", task_id=task_id, metadata={"old_ip": result.old_ip, "new_ip": new_ip, "dns": dns_result})
        await send_all(db, "Lightsail IP rotated", f"{task['name']} changed from {result.old_ip or 'unknown'} to {new_ip}.", {"task": task["name"], "new_ip": new_ip}, task_id)
        return {"status": "success", "task_id": task_id, "old_ip": result.old_ip, "new_ip": new_ip, "dns": dns_result}
    except Exception as exc:
        db.execute(
            """
            INSERT INTO rotations (task_id, old_ip, new_ip, mode, status, error, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (task_id, task.get("target_host"), None, task["rotation_mode"], "failed", str(exc), utcnow()),
        )
        db.execute("UPDATE monitor_tasks SET status = ?, updated_at = ? WHERE id = ?", ("critical", utcnow(), task_id))
        log_event(db, "error", "rotation", f"Rotation failed for {task['name']}: {exc}", task_id=task_id, metadata=redact({"reason": reason}))
        await send_all(db, "Lightsail rotation failed", f"{task['name']}: {exc}", {"task": task["name"], "reason": reason}, task_id)
        raise


async def sync_task_dns(db: sqlite3.Connection, task_id: int, ip_address: str | None = None) -> dict[str, Any]:
    task_row = db.execute("SELECT * FROM monitor_tasks WHERE id = ?", (task_id,)).fetchone()
    if task_row is None:
        raise ValueError("Task not found")
    task = dict(task_row)
    if not task.get("cloudflare_account_id"):
        raise ValueError("Task does not have a Cloudflare account")
    zone_id = task.get("cf_zone_id")
    if not zone_id:
        cf_row = db.execute("SELECT default_zone_id FROM cloudflare_accounts WHERE id = ?", (task["cloudflare_account_id"],)).fetchone()
        zone_id = cf_row["default_zone_id"] if cf_row else None
    if not zone_id:
        raise ValueError("Cloudflare zone id is required")
    if not ip_address:
        ip_address = task.get("target_host")
    if not ip_address:
        raise ValueError("No IP address available for DNS sync")

    cf_account = db.execute("SELECT * FROM cloudflare_accounts WHERE id = ?", (task["cloudflare_account_id"],)).fetchone()
    if cf_account is None:
        raise ValueError("Cloudflare account not found")
    client = CloudflareClient(secret_box.decrypt(cf_account["api_token"]) or "", settings.request_timeout_seconds)
    result = await client.sync_a_record(zone_id, task.get("cf_record_id"), task.get("cf_record_name"), ip_address)
    db.execute(
        "UPDATE monitor_tasks SET cf_record_id = ?, cf_record_name = ?, updated_at = ? WHERE id = ?",
        (result.record_id, result.record_name, utcnow(), task_id),
    )
    log_event(db, "info", "cloudflare", f"DNS synchronized for {result.record_name}", task_id=task_id, metadata={"ip": ip_address})
    return {"record_id": result.record_id, "record_name": result.record_name, "ip_address": result.ip_address}
