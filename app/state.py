from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Thresholds:
    loss_threshold: float
    latency_threshold_ms: float
    failure_threshold: int
    recovery_threshold: int


@dataclass(frozen=True)
class StateInput:
    ok: bool
    latency_ms: float | None
    packet_loss: float
    consecutive_failures: int
    consecutive_successes: int
    current_status: str


@dataclass(frozen=True)
class StateResult:
    status: str
    consecutive_failures: int
    consecutive_successes: int
    threshold_reached: bool
    recovered: bool


def sample_is_healthy(ok: bool, latency_ms: float | None, packet_loss: float, thresholds: Thresholds) -> bool:
    if not ok:
        return False
    if packet_loss >= thresholds.loss_threshold:
        return False
    if latency_ms is not None and latency_ms >= thresholds.latency_threshold_ms:
        return False
    return True


def apply_thresholds(sample: StateInput, thresholds: Thresholds) -> StateResult:
    healthy = sample_is_healthy(sample.ok, sample.latency_ms, sample.packet_loss, thresholds)
    if healthy:
        successes = sample.consecutive_successes + 1
        failures = 0
        recovered = sample.current_status in {"warning", "critical", "rotating"} and successes >= thresholds.recovery_threshold
        status = "healthy" if recovered or sample.current_status in {"unknown", "healthy"} else sample.current_status
        return StateResult(status=status, consecutive_failures=failures, consecutive_successes=successes, threshold_reached=False, recovered=recovered)

    failures = sample.consecutive_failures + 1
    successes = 0
    threshold_reached = failures >= thresholds.failure_threshold
    status = "critical" if threshold_reached else "warning"
    return StateResult(status=status, consecutive_failures=failures, consecutive_successes=successes, threshold_reached=threshold_reached, recovered=False)

