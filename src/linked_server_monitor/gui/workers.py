"""Background workers using QThreadPool so the GUI never freezes."""

from __future__ import annotations

import logging
import threading
from typing import List, Sequence

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from ..config import CheckResult, ConnectionConfig, LinkedServerInfo, TestMethod
from ..db.connection import DatabaseConnectionManager
from ..db.discovery import LinkedServerDiscovery
from ..db.tester import LinkedServerTester

logger = logging.getLogger(__name__)


class WorkerSignals(QObject):
    """Generic Qt signals for QRunnable tasks."""

    finished = Signal(object)
    error = Signal(str)


class TestConnectionWorker(QRunnable):
    """Tests connectivity to the central SQL Server instance in the background."""

    def __init__(self, config: ConnectionConfig) -> None:
        super().__init__()
        self._config = config
        self.signals = WorkerSignals()

    def run(self) -> None:
        try:
            manager = DatabaseConnectionManager(self._config)
            ok, message = manager.test_connection()
            self.signals.finished.emit((ok, message))
        except Exception as exc:
            self.signals.finished.emit((False, str(exc)))


class DiscoveryWorker(QRunnable):
    """Discovers linked servers from sys.servers in the background."""

    def __init__(self, config: ConnectionConfig) -> None:
        super().__init__()
        self._config = config
        self.signals = WorkerSignals()

    def run(self) -> None:
        try:
            manager = DatabaseConnectionManager(self._config)
            discovery = LinkedServerDiscovery(manager)
            servers: List[LinkedServerInfo] = discovery.discover()
            self.signals.finished.emit(servers)
        except Exception as exc:
            logger.error("Linked server discovery failed: %s", exc)
            self.signals.error.emit(str(exc))


# ---------------------------------------------------------------------------
# Batch check worker — runs the full T-SQL cursor engine in a single
# connection and streams per-server results back to the GUI via signals.
# ---------------------------------------------------------------------------

class _BatchCheckSignals(QObject):
    """Signals for BatchCheckWorker."""

    server_started = Signal(str)        # emitted just before each server is checked
    server_finished = Signal(object)    # emitted with a CheckResult after each server
    batch_finished = Signal(list)       # emitted with all CheckResult objects when done
    error = Signal(str)                 # emitted if the batch itself cannot start


class BatchCheckWorker(QRunnable):
    """Runs the T-SQL cursor batch engine on a single background thread.

    The T-SQL engine (`test_all_servers`) handles its own TRY/CATCH per linked
    server, so one failed server never aborts the remaining checks.  As each
    CheckResult arrives it is forwarded to the GUI thread immediately via Qt
    signals so the table row colours update in real time.
    """

    def __init__(
        self,
        config: ConnectionConfig,
        all_server_names: Sequence[str],
        cancel_event: threading.Event,
        signals: _BatchCheckSignals,
    ) -> None:
        super().__init__()
        self._config = config
        self._all_server_names = list(all_server_names)
        self._cancel_event = cancel_event
        self._signals = signals

    def run(self) -> None:
        if self._cancel_event.is_set():
            return

        # Emit "CHECKING" state for every server before the batch starts so
        # the table turns yellow immediately.
        for name in self._all_server_names:
            if self._cancel_event.is_set():
                return
            self._signals.server_started.emit(name)

        try:
            manager = DatabaseConnectionManager(self._config)
            tester = LinkedServerTester(manager)
            results: List[CheckResult] = tester.test_all_servers()
        except Exception as exc:
            logger.exception("Batch connectivity check failed: %s", exc)
            self._signals.error.emit(str(exc))
            return

        if self._cancel_event.is_set():
            return

        for result in results:
            self._signals.server_finished.emit(result)

        self._signals.batch_finished.emit(results)


# ---------------------------------------------------------------------------
# Single-server parallel check worker (used for "Run Selected" checks only)
# ---------------------------------------------------------------------------

class _SingleServerCheckTask(QRunnable):
    """Tests a single linked server on a worker thread."""

    def __init__(
        self,
        config: ConnectionConfig,
        server_name: str,
        test_method: TestMethod,
        cancel_event: threading.Event,
        signals: _SingleCheckSignals,
    ) -> None:
        super().__init__()
        self._config = config
        self._server_name = server_name
        self._test_method = test_method
        self._cancel_event = cancel_event
        self._signals = signals

    def run(self) -> None:
        if self._cancel_event.is_set():
            return
        self._signals.started.emit(self._server_name)
        manager = DatabaseConnectionManager(self._config)
        tester = LinkedServerTester(manager)
        result = tester.test_server(self._server_name, test_method=self._test_method)
        self._signals.completed.emit(result)


class _SingleCheckSignals(QObject):
    started = Signal(str)
    completed = Signal(object)


# ---------------------------------------------------------------------------
# CheckRunner — unified coordinator exposed to MainWindow
# ---------------------------------------------------------------------------

class CheckRunner(QObject):
    """Coordinates background connectivity checks.

    - **Full-batch mode** (`start_batch_check`): uses `BatchCheckWorker` to
      run the T-SQL cursor engine in one connection — one failed linked server
      never aborts the rest.
    - **Selected-server mode** (`start_selected_checks`): fans out to
      `_SingleServerCheckTask` workers running in parallel, using `test_server`
      with the configured `TestMethod`.

    Both modes emit the same three signals so `MainWindow` has a uniform
    interface regardless of the check path taken.
    """

    server_started = Signal(str)
    server_finished = Signal(object)
    batch_finished = Signal(list)

    def __init__(self, max_workers: int = 4, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max(1, max_workers))
        self._cancel_event = threading.Event()
        self._lock = threading.Lock()
        self._pending_count = 0
        self._results: List[CheckResult] = []
        self._running = False
        self._batch_signals: _BatchCheckSignals | None = None
        self._single_signals: _SingleCheckSignals | None = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def is_running(self) -> bool:
        return self._running

    def set_max_workers(self, max_workers: int) -> None:
        self._pool.setMaxThreadCount(max(1, max_workers))

    def start_batch_check(
        self,
        config: ConnectionConfig,
        all_server_names: Sequence[str],
    ) -> bool:
        """Run the T-SQL cursor engine for all linked servers (preferred path).

        One connection, one batch, independent TRY/CATCH per server.
        Returns False if a check is already running or the list is empty.
        """
        if self._running or not all_server_names:
            return False

        self._cancel_event.clear()
        self._results = []
        self._running = True

        self._batch_signals = _BatchCheckSignals(self)
        self._batch_signals.server_started.connect(self.server_started)
        self._batch_signals.server_finished.connect(self._on_server_finished)
        self._batch_signals.batch_finished.connect(self._on_batch_done)
        self._batch_signals.error.connect(self._on_batch_error)

        worker = BatchCheckWorker(
            config=config,
            all_server_names=all_server_names,
            cancel_event=self._cancel_event,
            signals=self._batch_signals,
        )
        self._pool.start(worker)
        return True

    def start_selected_checks(
        self,
        config: ConnectionConfig,
        server_names: Sequence[str],
        test_method: TestMethod = TestMethod.FOUR_PART_QUERY,
    ) -> bool:
        """Run individual checks in parallel for a subset of linked servers.

        Returns False if a check is already running or the list is empty.
        """
        if self._running or not server_names:
            return False

        self._cancel_event.clear()
        self._results = []
        self._pending_count = len(server_names)
        self._running = True

        self._single_signals = _SingleCheckSignals(self)
        self._single_signals.started.connect(self.server_started)
        self._single_signals.completed.connect(self._on_task_completed)

        for name in server_names:
            task = _SingleServerCheckTask(
                config=config,
                server_name=name,
                test_method=test_method,
                cancel_event=self._cancel_event,
                signals=self._single_signals,
            )
            self._pool.start(task)
        return True

    def cancel(self) -> None:
        """Signal any queued or in-flight tasks to abort."""
        self._cancel_event.set()
        self._pool.clear()

    # ------------------------------------------------------------------
    # Internal slots
    # ------------------------------------------------------------------

    def _on_server_finished(self, result: CheckResult) -> None:
        with self._lock:
            self._results.append(result)
        self.server_finished.emit(result)

    def _on_batch_done(self, results: List[CheckResult]) -> None:
        self._running = False
        self.batch_finished.emit(results)

    def _on_batch_error(self, error_msg: str) -> None:
        self._running = False
        logger.error("Batch check worker error: %s", error_msg)
        self.batch_finished.emit([])

    def _on_task_completed(self, result: CheckResult) -> None:
        """Handler for individual (selected) server tasks."""
        self.server_finished.emit(result)
        done = False
        with self._lock:
            self._results.append(result)
            self._pending_count -= 1
            if self._pending_count <= 0:
                self._running = False
                done = True
                collected = list(self._results)
        if done:
            self.batch_finished.emit(collected)
