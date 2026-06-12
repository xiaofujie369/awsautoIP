from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str
    password: str


class AwsAccountIn(BaseModel):
    name: str
    access_key_id: str
    secret_access_key: str
    default_regions: list[str] = Field(default_factory=list)
    enabled: bool = True


class AwsAccountPatch(BaseModel):
    name: Optional[str] = None
    access_key_id: Optional[str] = None
    secret_access_key: Optional[str] = None
    default_regions: Optional[list[str]] = None
    enabled: Optional[bool] = None


class DiscoverRequest(BaseModel):
    regions: list[str] = Field(default_factory=list)


class CloudflareAccountIn(BaseModel):
    name: str
    api_token: str
    account_id: Optional[str] = None
    default_zone_id: Optional[str] = None


class CloudflareAccountPatch(BaseModel):
    name: Optional[str] = None
    api_token: Optional[str] = None
    account_id: Optional[str] = None
    default_zone_id: Optional[str] = None


class NotificationChannelIn(BaseModel):
    name: str
    kind: Literal["telegram", "webhook"]
    config: dict[str, Any]
    enabled: bool = True


class NotificationChannelPatch(BaseModel):
    name: Optional[str] = None
    kind: Optional[Literal["telegram", "webhook"]] = None
    config: Optional[dict[str, Any]] = None
    enabled: Optional[bool] = None


class ProbeIn(BaseModel):
    name: str
    region: str
    endpoint_url: Optional[str] = None
    enabled: bool = True


class TaskIn(BaseModel):
    name: str
    target_host: str
    target_port: int = 443
    protocol: Literal["tcp", "http", "https"] = "tcp"
    path: str = "/"
    aws_account_id: Optional[int] = None
    lightsail_region: Optional[str] = None
    instance_name: Optional[str] = None
    rotation_mode: Literal["static_ip", "reboot"] = "static_ip"
    cloudflare_account_id: Optional[int] = None
    cf_zone_id: Optional[str] = None
    cf_record_id: Optional[str] = None
    cf_record_name: Optional[str] = None
    interval_seconds: int = 60
    timeout_seconds: int = 5
    packet_count: int = 3
    loss_threshold: float = 60
    latency_threshold_ms: float = 1000
    failure_threshold: int = 3
    recovery_threshold: int = 2
    auto_rotate_enabled: bool = False
    dns_sync_enabled: bool = False
    enabled: bool = True


class TaskPatch(BaseModel):
    name: Optional[str] = None
    target_host: Optional[str] = None
    target_port: Optional[int] = None
    protocol: Optional[Literal["tcp", "http", "https"]] = None
    path: Optional[str] = None
    aws_account_id: Optional[int] = None
    lightsail_region: Optional[str] = None
    instance_name: Optional[str] = None
    rotation_mode: Optional[Literal["static_ip", "reboot"]] = None
    cloudflare_account_id: Optional[int] = None
    cf_zone_id: Optional[str] = None
    cf_record_id: Optional[str] = None
    cf_record_name: Optional[str] = None
    interval_seconds: Optional[int] = None
    timeout_seconds: Optional[int] = None
    packet_count: Optional[int] = None
    loss_threshold: Optional[float] = None
    latency_threshold_ms: Optional[float] = None
    failure_threshold: Optional[int] = None
    recovery_threshold: Optional[int] = None
    auto_rotate_enabled: Optional[bool] = None
    dns_sync_enabled: Optional[bool] = None
    enabled: Optional[bool] = None


class AgentSample(BaseModel):
    task_id: int
    checked_at: Optional[str] = None
    latency_ms: Optional[float] = None
    packet_loss: float
    status: Literal["healthy", "warning", "critical", "unknown"]
    error: Optional[str] = None


class AgentSamplesIn(BaseModel):
    samples: list[AgentSample]

