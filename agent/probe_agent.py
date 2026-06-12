from __future__ import annotations

import asyncio
import os
import socket
import time
from datetime import datetime, timezone
from typing import Any

import httpx


PANEL_URL = os.getenv("PANEL_URL", "http://127.0.0.1:8080").rstrip("/")
PROBE_TOKEN = os.getenv("PROBE_TOKEN", "")
PROBE_NAME = os.getenv("PROBE_NAME", "china-probe")
DEFAULT_INTERVAL = int(os.getenv("PROBE_INTERVAL_SECONDS", "60"))


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


async def main() -> None:
    if not PROBE_TOKEN:
        raise SystemExit("PROBE_TOKEN is required")
    headers = {"Authorization": f"Bearer {PROBE_TOKEN}"}
    async with httpx.AsyncClient(timeout=20, headers=headers) as client:
        while True:
            try:
                task_payload = await pull_tasks(client)
                tasks = task_payload.get("tasks", [])
                samples = []
                for task in tasks:
                    samples.append(await check_task(task))
                if samples:
                    await client.post(f"{PANEL_URL}/api/agent/v1/samples", json={"samples": samples})
                await asyncio.sleep(_next_interval(tasks))
            except Exception as exc:
                print(f"[{utcnow()}] {PROBE_NAME} error: {exc}", flush=True)
                await asyncio.sleep(DEFAULT_INTERVAL)


async def pull_tasks(client: httpx.AsyncClient) -> dict[str, Any]:
    response = await client.get(f"{PANEL_URL}/api/agent/v1/tasks")
    response.raise_for_status()
    return response.json()


async def check_task(task: dict[str, Any]) -> dict[str, Any]:
    packet_count = max(1, int(task.get("packet_count") or 1))
    timeout = max(1, int(task.get("timeout_seconds") or 5))
    latencies: list[float] = []
    errors: list[str] = []
    for _ in range(packet_count):
        start = time.perf_counter()
        try:
            await single_check(task, timeout)
            latencies.append((time.perf_counter() - start) * 1000)
        except Exception as exc:
            errors.append(str(exc))
        if packet_count > 1:
            await asyncio.sleep(0.2)
    lost = packet_count - len(latencies)
    packet_loss = round((lost / packet_count) * 100, 2)
    return {
        "task_id": task["id"],
        "checked_at": utcnow(),
        "latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else None,
        "packet_loss": packet_loss,
        "status": "healthy" if not errors else "critical" if lost == packet_count else "warning",
        "error": "; ".join(errors[-3:]) if errors else None,
    }


async def single_check(task: dict[str, Any], timeout: int) -> None:
    protocol = task.get("protocol", "tcp")
    host = task["target_host"]
    port = int(task.get("target_port") or 443)
    if protocol in {"http", "https"}:
        path = task.get("path") or "/"
        path = path if path.startswith("/") else "/" + path
        default_port = 443 if protocol == "https" else 80
        host_part = host if port == default_port else f"{host}:{port}"
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            response = await client.get(f"{protocol}://{host_part}{path}")
            if response.status_code >= 500:
                raise RuntimeError(f"http {response.status_code}")
        return
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port, family=socket.AF_UNSPEC), timeout=timeout)
        writer.close()
        await writer.wait_closed()
    except Exception as exc:
        raise RuntimeError(f"tcp {host}:{port} failed: {exc}") from exc


def _next_interval(tasks: list[dict[str, Any]]) -> int:
    if not tasks:
        return DEFAULT_INTERVAL
    return max(10, min(int(task.get("interval_seconds") or DEFAULT_INTERVAL) for task in tasks))


if __name__ == "__main__":
    asyncio.run(main())

