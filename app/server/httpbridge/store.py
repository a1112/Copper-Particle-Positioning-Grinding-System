from __future__ import annotations

import math
import threading
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, Iterable, Mapping

from app.config import HTTP_STATUS_TIMEOUT


class HttpDataStore:
    """Thread-safe store keeping the latest snapshots pushed via HTTP bridge."""

    def __init__(
        self,
        *,
        log_capacity: int = 1500,
        status_timeout: float = HTTP_STATUS_TIMEOUT,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not math.isfinite(status_timeout) or status_timeout <= 0:
            raise ValueError("HTTP status timeout must be finite and positive")
        self._status: Dict[str, Any] = {}
        self._status_received_at: float | None = None
        self._status_timeout = status_timeout
        self._clock = clock
        self._cutting: Dict[str, Any] = {}
        self._program: list[str] = []
        self._program_state: Dict[str, Any] = {}
        self._logs: Deque[Dict[str, Any]] = deque(maxlen=max(log_capacity, 1))
        self._lock = threading.RLock()

    def update_status(self, payload: Mapping[str, Any]) -> None:
        snapshot = dict(payload)
        for key in ("state", "runState", "run_state"):
            state = snapshot.get(key)
            if isinstance(state, str) and state.strip():
                snapshot["state"] = state.strip()
                break
        else:
            raise ValueError("Status payload requires a non-empty state")

        with self._lock:
            self._status = snapshot
            self._status_received_at = self._clock()

    def update_cutting(self, payload: Mapping[str, Any]) -> None:
        with self._lock:
            self._cutting = dict(payload or {})

    def append_log(self, entry: Mapping[str, Any]) -> None:
        with self._lock:
            self._logs.append(dict(entry or {}))

    def extend_logs(self, entries: Iterable[Mapping[str, Any]]) -> None:
        with self._lock:
            for entry in entries:
                self._logs.append(dict(entry or {}))

    def set_program(self, lines: Iterable[str]) -> None:
        with self._lock:
            self._program = [str(line) for line in lines]

    def set_program_state(self, state: Mapping[str, Any]) -> None:
        with self._lock:
            self._program_state = dict(state or {})

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            received_at = self._status_received_at
            age = self._clock() - received_at if received_at is not None else None
            if age is not None and age < self._status_timeout:
                return {**self._status, "telemetry_status": "fresh", "telemetry_age_seconds": round(age, 3)}

            state = "OFFLINE" if age is not None else "UNKNOWN"
            return {
                "state": state,
                "source": "http_bridge",
                "telemetry_status": "stale" if age is not None else "unavailable",
                "telemetry_age_seconds": round(age, 3) if age is not None else None,
                "position": {},
                "spindle_rpm": None,
                "spindle_torque": None,
                "statusLights": {"device": state, "server": True},
            }

    def get_cutting(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._cutting)

    def get_program(self) -> list[str]:
        with self._lock:
            return list(self._program)

    def get_program_state(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._program_state)

    def get_logs(self) -> Iterable[Dict[str, Any]]:
        with self._lock:
            return list(self._logs)

    def clear(self) -> None:
        with self._lock:
            self._status.clear()
            self._status_received_at = None
            self._cutting.clear()
            self._logs.clear()
            self._program.clear()
            self._program_state.clear()


class HttpStatusProvider:
    """Status provider that proxies data from :class:`HttpDataStore`."""

    def __init__(self, store: HttpDataStore) -> None:
        self._store = store

    def get_status(self) -> Dict[str, Any]:
        return self._store.get_status()
