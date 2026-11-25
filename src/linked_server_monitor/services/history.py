"""SQLite local monitoring history repository."""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from ..config import AppSettings, CheckResult, CheckStatus

logger = logging.getLogger(__name__)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS check_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    central_server TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    total_servers INTEGER NOT NULL,
    connected_count INTEGER NOT NULL,
    failed_count INTEGER NOT NULL,
    success_rate REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS check_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    server_name TEXT NOT NULL,
    status TEXT NOT NULL,
    response_message TEXT NOT NULL,
    response_time_ms REAL,
    checked_at TEXT NOT NULL,
    error_details TEXT NOT NULL,
    test_method TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES check_runs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_check_results_run_id ON check_results(run_id);
CREATE INDEX IF NOT EXISTS idx_check_results_server ON check_results(server_name);
"""


class HistoryRepository:
    """Persists and queries linked server connectivity check history in SQLite."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self._db_path = db_path or AppSettings.history_db_path()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)

    def save_run(self, central_server: str, results: Sequence[CheckResult]) -> int:
        """Save a completed check run and all its server results."""
        total = len(results)
        connected = sum(1 for r in results if r.status == CheckStatus.CONNECTED)
        failed = sum(1 for r in results if r.status == CheckStatus.FAILED)
        success_rate = round((connected / total) * 100.0, 2) if total > 0 else 0.0
        now_iso = datetime.now().isoformat(timespec="seconds")

        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO check_runs (
                    central_server, checked_at, total_servers,
                    connected_count, failed_count, success_rate
                ) VALUES (?, ?, ?, ?, ?, ?);
                """,
                (central_server, now_iso, total, connected, failed, success_rate),
            )
            run_id = int(cursor.lastrowid)

            rows = [
                (
                    run_id,
                    r.server_name,
                    r.status.value,
                    r.response_message,
                    r.response_time_ms,
                    (r.last_checked or datetime.now()).isoformat(timespec="seconds"),
                    r.error_details,
                    r.test_method,
                )
                for r in results
            ]
            cursor.executemany(
                """
                INSERT INTO check_results (
                    run_id, server_name, status, response_message,
                    response_time_ms, checked_at, error_details, test_method
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                rows,
            )
        logger.debug("Saved history run %d (%d results).", run_id, total)
        return run_id

    def get_recent_runs(self, limit: int = 30) -> List[Dict]:
        """Return recent check run summaries ordered oldest-to-newest for charting."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, central_server, checked_at, total_servers,
                       connected_count, failed_count, success_rate
                FROM check_runs
                ORDER BY id DESC
                LIMIT ?;
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def get_recent_results(self, limit: int = 200) -> List[Dict]:
        """Return the most recent individual linked server check records."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT r.id, r.run_id, cr.central_server, r.server_name, r.status,
                       r.response_message, r.response_time_ms, r.checked_at,
                       r.error_details, r.test_method
                FROM check_results r
                JOIN check_runs cr ON cr.id = r.run_id
                ORDER BY r.id DESC
                LIMIT ?;
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def clear_history(self) -> None:
        """Delete all saved monitoring history."""
        with self._connect() as conn:
            conn.execute("DELETE FROM check_results;")
            conn.execute("DELETE FROM check_runs;")
        logger.info("Cleared all local monitoring history.")
