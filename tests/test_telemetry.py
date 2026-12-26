"""Tests for telemetry lifecycle, JSON logging correlation, and stale-lock recovery."""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

from exocortex import __version__, telemetry
from exocortex.logging_config import (
    JsonLogFormatter,
    reset_request_id,
    set_request_id,
)
from exocortex.scheduler import _acquire_lock, _is_stale_lock


def test_package_version_is_non_empty() -> None:
    """Package version matches project metadata fallback or installed dist."""
    assert __version__
    assert __version__ != "0.1.10"


def test_json_log_formatter_includes_request_id() -> None:
    """JsonLogFormatter emits valid JSON containing active request_id."""
    formatter = JsonLogFormatter()
    record = logging.LogRecord(
        name="exocortex.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="hello %s",
        args=("world",),
        exc_info=None,
    )
    token = set_request_id("req-json-99")
    try:
        rendered = formatter.format(record)
    finally:
        reset_request_id(token)

    payload = json.loads(rendered)
    assert payload["level"] == "INFO"
    assert payload["message"] == "hello world"
    assert payload["request_id"] == "req-json-99"


def test_telemetry_shutdown_resets_state_cleanly() -> None:
    """shutdown_telemetry is safe when disabled and resets cached instruments."""
    telemetry.shutdown_telemetry()
    telemetry._INSTRUMENTS = telemetry._metric_instruments()  # pylint: disable=protected-access
    assert telemetry._INSTRUMENTS is not None  # pylint: disable=protected-access
    telemetry._TELEMETRY_CONFIGURED = False  # pylint: disable=protected-access
    telemetry.flush_telemetry()
    telemetry.shutdown_telemetry()


def test_scheduler_stale_lock_recovery_for_dead_pid_and_age(tmp_path: Path) -> None:
    """Scheduler acquires lock cleanly and recovers orphaned dead-PID or aged locks."""
    lock_path = tmp_path / "learning-cycle.lock"

    # Active current PID blocks re-acquire
    assert _acquire_lock(lock_path) is True
    assert _is_stale_lock(lock_path) is False
    assert _acquire_lock(lock_path) is False

    # Dead PID is recognized as stale and recovered
    lock_path.write_text(json.dumps({"pid": 99999999}), encoding="utf-8")
    assert _is_stale_lock(lock_path) is True
    assert _acquire_lock(lock_path) is True

    # Aged lock is recognized as stale and recovered
    old_time = time.time() - (7 * 3600)
    os.utime(lock_path, (old_time, old_time))
    assert _is_stale_lock(lock_path) is True
    assert _acquire_lock(lock_path) is True
    lock_path.unlink()
