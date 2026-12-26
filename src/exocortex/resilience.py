"""Resilience primitives: thread-safe circuit breakers and safe atomic writes."""

from __future__ import annotations

import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any


class CircuitOpenError(RuntimeError):
    """Raised when an operation is blocked by an open circuit breaker."""


class CircuitBreaker:
    """Simple thread-safe closed/open/half_open circuit breaker."""

    def __init__(
        self,
        name: str,
        *,
        failure_threshold: int = 3,
        recovery_timeout_seconds: float = 30.0,
    ) -> None:
        self.name = name
        self._failure_threshold = max(1, failure_threshold)
        self._recovery_timeout_seconds = max(0.0, recovery_timeout_seconds)
        self._lock = threading.Lock()
        self._state = "closed"
        self._consecutive_failures = 0
        self._opened_at: float | None = None

    def allow_request(self) -> bool:
        """Return whether a request is allowed to proceed."""
        with self._lock:
            if self._state == "closed":
                return True
            if self._state == "open":
                assert self._opened_at is not None  # noqa: S101
                elapsed = time.monotonic() - self._opened_at
                if elapsed >= self._recovery_timeout_seconds:
                    self._state = "half_open"
                    return True
                return False
            # half_open allows a single probe
            return True

    def record_success(self) -> None:
        """Reset breaker state to closed on a successful operation."""
        with self._lock:
            self._state = "closed"
            self._consecutive_failures = 0
            self._opened_at = None

    def record_failure(self) -> None:
        """Record a failure and open the circuit once the threshold is reached."""
        with self._lock:
            self._consecutive_failures += 1
            if (
                self._state == "half_open"
                or self._consecutive_failures >= self._failure_threshold
            ):
                self._state = "open"
                self._opened_at = time.monotonic()

    def reset(self) -> None:
        """Reset the breaker unconditionally."""
        self.record_success()

    def snapshot(self) -> dict[str, Any]:
        """Return a non-sensitive snapshot of the breaker state."""
        with self._lock:
            retry_after = 0.0
            if self._state == "open" and self._opened_at is not None:
                remaining = self._recovery_timeout_seconds - (
                    time.monotonic() - self._opened_at
                )
                retry_after = round(max(0.0, remaining), 2)
            return {
                "name": self.name,
                "state": self._state,
                "consecutive_failures": self._consecutive_failures,
                "retry_after_seconds": retry_after,
            }


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Atomically write text to path using a unique sibling temporary file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding) as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
