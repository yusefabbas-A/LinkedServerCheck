"""Unit tests for CheckRunner, BatchCheckWorker, and _SingleServerCheckTask."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from datetime import datetime
from typing import List
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtCore import QCoreApplication

from linked_server_monitor.config import (
    CheckResult,
    CheckStatus,
    ConnectionConfig,
    TestMethod,
)
from linked_server_monitor.gui.workers import (
    BatchCheckWorker,
    CheckRunner,
    _BatchCheckSignals,
)


# ---------------------------------------------------------------------------
# Minimal QCoreApplication fixture so Qt objects can be constructed in tests
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def qt_app():
    app = QCoreApplication.instance() or QCoreApplication([])
    yield app


# ---------------------------------------------------------------------------
# BatchCheckWorker unit tests
# ---------------------------------------------------------------------------

def _make_result(name: str, status: CheckStatus, ms: float = 10.0) -> CheckResult:
    return CheckResult(
        server_name=name,
        status=status,
        response_message="ok" if status == CheckStatus.CONNECTED else "fail",
        response_time_ms=ms,
        last_checked=datetime(2026, 11, 25, 16, 0, 0),
        error_details="" if status == CheckStatus.CONNECTED else "err",
        test_method=TestMethod.FOUR_PART_QUERY.value,
    )


def test_batch_worker_emits_started_before_results(qt_app):
    """BatchCheckWorker emits server_started for every server before batch_finished."""
    names = ["A", "B", "C"]
    cancel_event = threading.Event()

    started_names: List[str] = []
    finished_results: List[CheckResult] = []
    batch_calls: List[List[CheckResult]] = []

    signals = _BatchCheckSignals()
    signals.server_started.connect(started_names.append)
    signals.server_finished.connect(finished_results.append)
    signals.batch_finished.connect(batch_calls.append)

    expected_results = [
        _make_result("A", CheckStatus.CONNECTED),
        _make_result("B", CheckStatus.FAILED),
        _make_result("C", CheckStatus.CONNECTED),
    ]

    with patch(
        "linked_server_monitor.gui.workers.DatabaseConnectionManager"
    ), patch(
        "linked_server_monitor.gui.workers.LinkedServerTester"
    ) as MockTester:
        MockTester.return_value.test_all_servers.return_value = expected_results

        worker = BatchCheckWorker(
            config=ConnectionConfig(server="SQL01"),
            all_server_names=names,
            cancel_event=cancel_event,
            signals=signals,
        )
        worker.run()   # run synchronously in test

    assert started_names == names, "Must emit server_started for every server"
    assert len(finished_results) == 3
    assert [r.server_name for r in finished_results] == ["A", "B", "C"]
    assert len(batch_calls) == 1
    assert len(batch_calls[0]) == 3


def test_batch_worker_respects_cancel(qt_app):
    """BatchCheckWorker exits immediately if cancel_event is set before run()."""
    cancel_event = threading.Event()
    cancel_event.set()

    started_names: List[str] = []
    signals = _BatchCheckSignals()
    signals.server_started.connect(started_names.append)

    worker = BatchCheckWorker(
        config=ConnectionConfig(server="SQL01"),
        all_server_names=["A", "B"],
        cancel_event=cancel_event,
        signals=signals,
    )
    worker.run()

    assert started_names == [], "Cancelled worker must not emit server_started"


def test_batch_worker_emits_error_on_exception(qt_app):
    """BatchCheckWorker forwards exception message via error signal."""
    cancel_event = threading.Event()
    errors: List[str] = []
    batch_calls: List[List[CheckResult]] = []

    signals = _BatchCheckSignals()
    signals.error.connect(errors.append)
    signals.batch_finished.connect(batch_calls.append)

    with patch(
        "linked_server_monitor.gui.workers.DatabaseConnectionManager"
    ), patch(
        "linked_server_monitor.gui.workers.LinkedServerTester"
    ) as MockTester:
        MockTester.return_value.test_all_servers.side_effect = RuntimeError("DB offline")

        worker = BatchCheckWorker(
            config=ConnectionConfig(server="SQL01"),
            all_server_names=["A"],
            cancel_event=cancel_event,
            signals=signals,
        )
        worker.run()

    assert errors == ["DB offline"]
    assert batch_calls == [], "batch_finished must not emit when an error occurred"


def test_batch_worker_failed_server_does_not_abort_others(qt_app):
    """A FAILED result for one server must not suppress other results in the batch."""
    cancel_event = threading.Event()
    finished_results: List[CheckResult] = []
    signals = _BatchCheckSignals()
    signals.server_finished.connect(finished_results.append)
    signals.batch_finished.connect(lambda r: None)

    # Simulate: A=CONNECTED, B=FAILED, C=CONNECTED — all three returned
    all_results = [
        _make_result("A", CheckStatus.CONNECTED),
        _make_result("B", CheckStatus.FAILED, ms=5002.3),
        _make_result("C", CheckStatus.CONNECTED),
    ]

    with patch("linked_server_monitor.gui.workers.DatabaseConnectionManager"), \
         patch("linked_server_monitor.gui.workers.LinkedServerTester") as MockTester:
        MockTester.return_value.test_all_servers.return_value = all_results

        worker = BatchCheckWorker(
            config=ConnectionConfig(server="SQL01"),
            all_server_names=["A", "B", "C"],
            cancel_event=cancel_event,
            signals=signals,
        )
        worker.run()

    statuses = [r.status for r in finished_results]
    assert CheckStatus.CONNECTED in statuses
    assert CheckStatus.FAILED in statuses
    assert len(finished_results) == 3


# ---------------------------------------------------------------------------
# CheckRunner integration-level tests (synchronous via worker.run())
# ---------------------------------------------------------------------------

def test_check_runner_start_batch_sets_running_flag(qt_app):
    runner = CheckRunner(max_workers=2, parent=None)
    # Cannot easily intercept QThreadPool.start() without Qt event loop,
    # so verify that the guard prevents double-starts.
    runner._running = True  # simulate already running
    result = runner.start_batch_check(
        config=ConnectionConfig(server="SQL01"),
        all_server_names=["A", "B"],
    )
    assert result is False


def test_check_runner_start_batch_rejects_empty_list(qt_app):
    runner = CheckRunner(max_workers=2, parent=None)
    result = runner.start_batch_check(
        config=ConnectionConfig(server="SQL01"),
        all_server_names=[],
    )
    assert result is False


def test_check_runner_start_selected_rejects_empty_list(qt_app):
    runner = CheckRunner(max_workers=2, parent=None)
    result = runner.start_selected_checks(
        config=ConnectionConfig(server="SQL01"),
        server_names=[],
        test_method=TestMethod.FOUR_PART_QUERY,
    )
    assert result is False
