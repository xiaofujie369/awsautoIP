from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone


LIGHTSAIL_REGIONS = [
    "us-east-1",
    "us-east-2",
    "us-west-1",
    "us-west-2",
    "ca-central-1",
    "eu-west-1",
    "eu-west-2",
    "eu-west-3",
    "eu-central-1",
    "eu-north-1",
    "ap-south-1",
    "ap-southeast-1",
    "ap-southeast-2",
    "ap-northeast-1",
    "ap-northeast-2",
]


@dataclass(frozen=True)
class RotationResult:
    old_ip: str | None
    new_ip: str | None
    mode: str
    detail: dict


class LightsailService:
    def __init__(self, access_key_id: str, secret_access_key: str, region: str) -> None:
        import boto3

        self.region = region
        self.client = boto3.client(
            "lightsail",
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            region_name=region,
        )

    def list_instances(self) -> list[dict]:
        paginator = self.client.get_paginator("get_instances")
        instances: list[dict] = []
        for page in paginator.paginate():
            instances.extend(page.get("instances", []))
        return instances

    def get_instance(self, instance_name: str) -> dict:
        return self.client.get_instance(instanceName=instance_name)["instance"]

    def get_public_ip(self, instance_name: str) -> str | None:
        instance = self.get_instance(instance_name)
        return instance.get("publicIpAddress")

    def rotate_static_ip(self, instance_name: str) -> RotationResult:
        old_ip = self.get_public_ip(instance_name)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        static_ip_name = f"aip-{instance_name}-{stamp}"[:254]
        self.client.allocate_static_ip(staticIpName=static_ip_name)
        self.client.attach_static_ip(staticIpName=static_ip_name, instanceName=instance_name)
        ip_address = self.client.get_static_ip(staticIpName=static_ip_name)["staticIp"].get("ipAddress")
        return RotationResult(old_ip=old_ip, new_ip=ip_address, mode="static_ip", detail={"static_ip_name": static_ip_name})

    def reboot_rotate(self, instance_name: str, wait_seconds: int = 180) -> RotationResult:
        old_ip = self.get_public_ip(instance_name)
        self.client.stop_instance(instanceName=instance_name)
        self._wait_state(instance_name, {"stopped"}, wait_seconds)
        self.client.start_instance(instanceName=instance_name)
        self._wait_state(instance_name, {"running"}, wait_seconds)
        new_ip = self.get_public_ip(instance_name)
        return RotationResult(old_ip=old_ip, new_ip=new_ip, mode="reboot", detail={})

    def rotate(self, instance_name: str, mode: str) -> RotationResult:
        if mode == "reboot":
            return self.reboot_rotate(instance_name)
        return self.rotate_static_ip(instance_name)

    def _wait_state(self, instance_name: str, expected_states: set[str], wait_seconds: int) -> None:
        deadline = time.time() + wait_seconds
        while time.time() < deadline:
            state = self.get_instance(instance_name).get("state", {}).get("name")
            if state in expected_states:
                return
            time.sleep(5)
        raise TimeoutError(f"Lightsail instance {instance_name} did not reach {sorted(expected_states)}")

