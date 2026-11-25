"""Monitoring scheduler for automatic recurring linked server checks."""

from __future__ import annotations

import logging
from PySide6.QtCore import QObject, QTimer, Signal

logger = logging.getLogger(__name__)


class MonitoringScheduler(QObject):
    """Drives periodic connectivity checks on a configurable interval."""

    check_triggered = Signal()
    countdown_updated = Signal(int)
    state_changed = Signal(bool)

    def __init__(self, interval_seconds: int = 60, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._interval_seconds = max(5, interval_seconds)
        self._remaining_seconds = self._interval_seconds
        self._running = False

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(1000)
        self._tick_timer.timeout.connect(self._on_tick)

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def interval_seconds(self) -> int:
        return self._interval_seconds

    def set_interval(self, seconds: int) -> None:
        """Update the check interval in seconds."""
        self._interval_seconds = max(5, int(seconds))
        self._remaining_seconds = self._interval_seconds
        self.countdown_updated.emit(self._remaining_seconds)

    def start(self, run_immediately: bool = False) -> None:
        """Start automatic recurring checks."""
        if self._running:
            return
        self._running = True
        self._remaining_seconds = self._interval_seconds
        self._tick_timer.start()
        self.state_changed.emit(True)
        self.countdown_updated.emit(self._remaining_seconds)
        logger.info("Monitoring scheduler started (interval=%ds).", self._interval_seconds)
        if run_immediately:
            self.check_triggered.emit()

    def stop(self) -> None:
        """Stop automatic recurring checks."""
        if not self._running:
            return
        self._running = False
        self._tick_timer.stop()
        self.state_changed.emit(False)
        logger.info("Monitoring scheduler stopped.")

    def reset_countdown(self) -> None:
        """Reset countdown after a manual or scheduled run completes."""
        self._remaining_seconds = self._interval_seconds
        if self._running:
            self.countdown_updated.emit(self._remaining_seconds)

    def _on_tick(self) -> None:
        if not self._running:
            return
        self._remaining_seconds -= 1
        if self._remaining_seconds <= 0:
            self._remaining_seconds = self._interval_seconds
            self.countdown_updated.emit(self._remaining_seconds)
            self.check_triggered.emit()
        else:
            self.countdown_updated.emit(self._remaining_seconds)
