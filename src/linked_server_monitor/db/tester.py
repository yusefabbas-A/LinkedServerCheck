"""Connectivity testing module for SQL Server linked servers."""

from __future__ import annotations

import logging
import time
from datetime import datetime

import pyodbc

from ..config import CheckResult, CheckStatus, TestMethod
from .connection import DatabaseConnectionManager, format_pyodbc_error

logger = logging.getLogger(__name__)


def _summarize_error(error_details: str) -> str:
    """Produce a concise one-line status message from an ODBC error string."""
    lower = error_details.lower()
    if "timeout" in lower or "hyt00" in lower or "hyt01" in lower:
        return "Query or connection timeout expired"
    if "login failed" in lower:
        return "Authentication failed on remote server"
    if "does not exist" in lower or "could not find server" in lower:
        return "Linked server not found or not configured"
    if "network" in lower or "named pipes" in lower or "tcp provider" in lower:
        return "Network / transport error reaching remote server"
    if "data access" in lower:
        return "Server is not configured for DATA ACCESS"
    return "Remote connectivity check failed"


class LinkedServerTester:
    """Executes remote connectivity checks against individual linked servers."""

    def __init__(self, connection_manager: DatabaseConnectionManager) -> None:
        self._conn_manager = connection_manager

    def test_server(
        self,
        server_name: str,
        test_method: TestMethod = TestMethod.SP_TESTLINKEDSERVER,
    ) -> CheckResult:
        """Test connectivity to a single linked server and measure response time."""
        checked_at = datetime.now()
        start = time.perf_counter()

        try:
            with self._conn_manager.connection_scope() as conn:
                cursor = conn.cursor()
                if test_method == TestMethod.OPENQUERY:
                    escaped_name = server_name.replace("]", "]]")
                    sql = f"SELECT 1 AS ping FROM OPENQUERY([{escaped_name}], 'SELECT 1');"
                    cursor.execute(sql)
                    row = cursor.fetchone()
                    if not row:
                        raise RuntimeError("OPENQUERY returned no rows.")
                    response_msg = "Remote query succeeded (OPENQUERY)"
                else:
                    cursor.execute("EXEC sys.sp_testlinkedserver @servername = ?;", (server_name,))
                    response_msg = "Connection verified (sp_testlinkedserver)"

            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
            logger.info(
                "Linked server '%s' CONNECTED in %.2f ms (%s)",
                server_name,
                elapsed_ms,
                test_method.value,
            )
            return CheckResult(
                server_name=server_name,
                status=CheckStatus.CONNECTED,
                response_message=response_msg,
                response_time_ms=elapsed_ms,
                last_checked=checked_at,
                error_details="",
                test_method=test_method.value,
            )

        except pyodbc.Error as exc:
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
            details = format_pyodbc_error(exc)
            summary = _summarize_error(details)
            logger.warning(
                "Linked server '%s' FAILED in %.2f ms: %s",
                server_name,
                elapsed_ms,
                details,
            )
            return CheckResult(
                server_name=server_name,
                status=CheckStatus.FAILED,
                response_message=summary,
                response_time_ms=elapsed_ms,
                last_checked=checked_at,
                error_details=details,
                test_method=test_method.value,
            )

        except Exception as exc:
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
            details = str(exc)
            logger.exception("Unexpected error testing linked server '%s'", server_name)
            return CheckResult(
                server_name=server_name,
                status=CheckStatus.FAILED,
                response_message="Unexpected error during check",
                response_time_ms=elapsed_ms,
                last_checked=checked_at,
                error_details=details,
                test_method=test_method.value,
            )
