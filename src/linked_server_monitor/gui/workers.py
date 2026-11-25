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


class _SingleServerCheckTask(QRunnable):
    """Tests a single linked server on a worker thread."""

    def __init__(
        self,
        config: ConnectionConfig,
        server_name: str,
        test_method: TestMethod,
        cancel_event: threading.Event,
        signals: _CheckTaskSignals,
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


class _CheckTaskSignals(QObject):
    started = Signal(str)
    completed = Signal(object)


class CheckRunner(QObject):
    """Coordinates parallel background connectivity checks for a list of servers."""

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
        self._task_signals: _CheckTaskSignals | None = None

    @property
    def is_running(self) -> bool:
        return self._running

    def set_max_workers(self, max_workers: int) -> None:
        self._pool.setMaxThreadCount(max(1, max_workers))

    def start_checks(
        self,
        config: ConnectionConfig,
        server_names: Sequence[str],
        test_method: TestMethod = TestMethod.SP_TESTLINKEDSERVER,
    ) -> bool:
        """Queue background connectivity checks for all given linked servers."""
        if self._running or not server_names:
            return False

        self._cancel_event.clear()
        self._results = []
        self._pending_count = len(server_names)
        self._running = True

        self._task_signals = _CheckTaskSignals(self)
        self._task_signals.started.connect(self.server_started)
        self._task_signals.completed.connect(self._on_task_completed)

        for name in server_names:
            task = _SingleServerCheckTask(
                config=config,
                server_name=name,
                test_method=test_method,
                cancel_event=self._cancel_event,
                signals=self._task_signals,
            )
            self._pool.start(task)
        return True

    def cancel(self) -> None:
        """Signal any queued tasks not yet started to abort."""
        self._cancel_event.set()
        self._pool.clear()

    def _on_task_completed(self, result: CheckResult) -> None:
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
