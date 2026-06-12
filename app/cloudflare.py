from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx


CLOUDFLARE_API = "https://api.cloudflare.com/client/v4"


@dataclass(frozen=True)
class DnsSyncResult:
    record_id: str
    record_name: str
    ip_address: str
    response: dict[str, Any]


class CloudflareClient:
    def __init__(self, api_token: str, timeout: int = 10) -> None:
        self.api_token = api_token
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_token}", "Content-Type": "application/json"}

    async def find_a_record(self, zone_id: str, record_name: str) -> dict[str, Any] | None:
        params = {"type": "A", "name": record_name}
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(f"{CLOUDFLARE_API}/zones/{zone_id}/dns_records", headers=self._headers(), params=params)
            response.raise_for_status()
            payload = response.json()
        result = payload.get("result") or []
        return result[0] if result else None

    async def update_a_record(self, zone_id: str, record_id: str, record_name: str, ip_address: str) -> DnsSyncResult:
        payload = {"type": "A", "name": record_name, "content": ip_address}
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.patch(f"{CLOUDFLARE_API}/zones/{zone_id}/dns_records/{record_id}", headers=self._headers(), json=payload)
            response.raise_for_status()
            data = response.json()
        if not data.get("success"):
            raise RuntimeError(f"Cloudflare update failed: {data}")
        result = data.get("result") or {}
        return DnsSyncResult(
            record_id=result.get("id", record_id),
            record_name=result.get("name", record_name),
            ip_address=result.get("content", ip_address),
            response=data,
        )

    async def sync_a_record(self, zone_id: str, record_id: str | None, record_name: str | None, ip_address: str) -> DnsSyncResult:
        if not record_id:
            if not record_name:
                raise ValueError("cf_record_id or cf_record_name is required")
            found = await self.find_a_record(zone_id, record_name)
            if not found:
                raise ValueError(f"Cloudflare A record not found: {record_name}")
            record_id = found["id"]
            record_name = found["name"]
        if not record_name:
            record_name = record_id
        return await self.update_a_record(zone_id, record_id, record_name, ip_address)

