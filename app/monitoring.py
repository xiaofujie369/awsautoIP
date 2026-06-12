from __future__ import annotations

import asyncio
import socket
import time
from typing import Any

import httpx


async def check_task(task: dict[str, Any]) -> dict[str, Any]:
    packet_count = max(1, int(task.get("packet_count") or 1))
    timeout = max(1, int(task.get("timeout_seconds") or 5))
    latencies: list[float] = []
    errors: list[str] = []

    for _ in range(packet_count):
        start = time.perf_counter()
        try:
            await _single_check(task, timeout)
            latencies.append((time.perf_counter() - start) * 1000)
        except Exception as exc:
            errors.append(str(exc))
        if packet_count > 1:
            await asyncio.sleep(0.2)

    lost = packet_count - len(latencies)
    packet_loss = round((lost / packet_count) * 100, 2)
    latency_ms = round(sum(latencies) / len(latencies), 2) if latencies else None
    status = "healthy" if not errors else "critical" if lost == packet_count else "warning"
    return {
        "latency_ms": latency_ms,
        "packet_loss": packet_loss,
        "status": status,
        "error": "; ".join(errors[-3:]) if errors else None,
    }


async def _single_check(task: dict[str, Any], timeout: int) -> None:
    protocol = task.get("protocol", "tcp")
    host = task["target_host"]
    port = int(task.get("target_port") or 443)
    if protocol in {"http", "https"}:
        await _http_check(protocol, host, port, task.get("path") or "/", timeout)
    else:
        await _tcp_check(host, port, timeout)


async def _tcp_check(host: str, port: int, timeout: int) -> None:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port, family=socket.AF_UNSPEC), timeout=timeout)
        writer.close()
        await writer.wait_closed()
    except Exception as exc:
        raise RuntimeError(f"tcp {host}:{port} failed: {exc}") from exc


async def _http_check(protocol: str, host: str, port: int, path: str, timeout: int) -> None:
    path = path if path.startswith("/") else "/" + path
    default_port = 443 if protocol == "https" else 80
    host_part = host if port == default_port else f"{host}:{port}"
    url = f"{protocol}://{host_part}{path}"
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            response = await client.get(url)
        if response.status_code >= 500:
            raise RuntimeError(f"http {response.status_code}")
    except Exception as exc:
        raise RuntimeError(f"{url} failed: {exc}") from exc
