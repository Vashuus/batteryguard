"""Short-lived process telemetry history for the detail view."""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from typing import Optional

from .processes import ProcessSample

ProcessIdentity = tuple[int, float]


@dataclass(frozen=True)
class ProcessHistoryPoint:
    timestamp: float
    cpu_percent: float
    estimated_watts: Optional[float]
    system_temperature_c: Optional[float]


class ProcessHistory:
    def __init__(self, retention_seconds: float = 300.0) -> None:
        self.retention_seconds = retention_seconds
        self._points: dict[ProcessIdentity, deque[ProcessHistoryPoint]] = {}

    def add(
        self,
        process: ProcessSample,
        system_temperature_c: Optional[float],
        timestamp: Optional[float] = None,
    ) -> None:
        point_time = time.monotonic() if timestamp is None else timestamp
        points = self._points.setdefault(process.identity, deque())
        points.append(
            ProcessHistoryPoint(
                timestamp=point_time,
                cpu_percent=process.cpu_percent,
                estimated_watts=process.estimated_watts,
                system_temperature_c=system_temperature_c,
            )
        )

    def get(
        self,
        identity: ProcessIdentity,
        now: Optional[float] = None,
    ) -> list[ProcessHistoryPoint]:
        point_time = time.monotonic() if now is None else now
        self.prune(point_time)
        return list(self._points.get(identity, ()))

    def prune(self, now: Optional[float] = None) -> None:
        cutoff = (time.monotonic() if now is None else now) - self.retention_seconds
        for identity, points in list(self._points.items()):
            while points and points[0].timestamp < cutoff:
                points.popleft()
            if not points:
                del self._points[identity]
