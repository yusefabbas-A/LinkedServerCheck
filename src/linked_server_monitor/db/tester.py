"""Connectivity testing engine for SQL Server linked servers."""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import List, Optional, Tuple

import pyodbc

from ..config import CheckResult, CheckStatus, TestMethod
from .connection import DatabaseConnectionManager, format_pyodbc_error

logger = logging.getLogger(__name__)

BATCH_CONNECTIVITY_SQL = """
SET NOCOUNT ON;

IF OBJECT_ID('tempdb..#LinkedServerStatus') IS NOT NULL
    DROP TABLE #LinkedServerStatus;

CREATE TABLE #LinkedServerStatus
(
    LinkedServerName SYSNAME,
    Status VARCHAR(20),
    ResponseMessage NVARCHAR(4000),
    ResponseTimeMs FLOAT,
    CheckedAt DATETIME2(3)
);

DECLARE @ServerName SYSNAME;
DECLARE @SQL NVARCHAR(MAX);
DECLARE @StartTime DATETIME2(7);
DECLARE @DurationMs FLOAT;

DECLARE LinkedServerCursor CURSOR LOCAL FAST_FORWARD FOR
SELECT name
FROM sys.servers
WHERE is_linked = 1
ORDER BY name ASC;

OPEN LinkedServerCursor;

FETCH NEXT FROM LinkedServerCursor INTO @ServerName;

WHILE @@FETCH_STATUS = 0
BEGIN
    SET @StartTime = SYSDATETIME();

    BEGIN TRY
        SET @SQL = N'SELECT TOP 1 1 FROM '
                 + QUOTENAME(@ServerName)
                 + N'.[master].[sys].[databases];';

        EXEC sp_executesql @SQL;

        SET @DurationMs = CAST(DATEDIFF_BIG(MICROSECOND, @StartTime, SYSDATETIME()) AS FLOAT) / 1000.0;

        INSERT INTO #LinkedServerStatus
            (LinkedServerName, Status, ResponseMessage, ResponseTimeMs, CheckedAt)
        VALUES
            (@ServerName, 'CONNECTED', N'Remote query successful', ROUND(@DurationMs, 2), SYSDATETIME());
    END TRY
    BEGIN CATCH
        SET @DurationMs = CAST(DATEDIFF_BIG(MICROSECOND, @StartTime, SYSDATETIME()) AS FLOAT) / 1000.0;

        INSERT INTO #LinkedServerStatus
            (LinkedServerName, Status, ResponseMessage, ResponseTimeMs, CheckedAt)
        VALUES
            (@ServerName, 'FAILED', ERROR_MESSAGE(), ROUND(@DurationMs, 2), SYSDATETIME());
    END CATCH;

    FETCH NEXT FROM LinkedServerCursor INTO @ServerName;
END;

CLOSE LinkedServerCursor;
DEALLOCATE LinkedServerCursor;

SELECT
    LinkedServerName,
    Status,
    ResponseMessage,
    ResponseTimeMs,
    CheckedAt
FROM #LinkedServerStatus;

DROP TABLE #LinkedServerStatus;
"""

SINGLE_SERVER_FOUR_PART_SQL = """
DECLARE @SQL NVARCHAR(MAX);
SET @SQL = N'SELECT TOP 1 1 FROM '
         + QUOTENAME(?)
         + N'.[master].[sys].[databases];';
EXEC sp_executesql @SQL;
"""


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


def _fetch_final_result_set(cursor: pyodbc.Cursor) -> Tuple[List[str], List[tuple]]:
    """Advance through all result sets and return columns/rows of the final status set.

    When executing the T-SQL cursor batch, each successful `SELECT TOP 1 1`
    produces an intermediate result set before the final `#LinkedServerStatus`
    query. This helper drains all intermediate sets safely.
    """
    final_columns: List[str] = []
    final_rows: List[tuple] = []

    while True:
        if cursor.description is not None:
            cols = [str(col[0]) for col in cursor.description]
            rows = cursor.fetchall()
            final_columns = cols
            final_rows = rows
        if not cursor.nextset():
            break

    return final_columns, final_rows


def _parse_checked_at(raw_value: object, fallback: datetime) -> datetime:
    if isinstance(raw_value, datetime):
        return raw_value
    if isinstance(raw_value, str) and raw_value.strip():
        try:
            return datetime.fromisoformat(raw_value.strip())
        except ValueError:
            pass
    return fallback


class LinkedServerTester:
    """Executes remote connectivity checks against SQL Server linked servers."""

    def __init__(self, connection_manager: DatabaseConnectionManager) -> None:
        self._conn_manager = connection_manager

    def test_all_servers(self) -> List[CheckResult]:
        """Run the dynamic T-SQL cursor engine to test all linked servers in one batch.

        Discovers linked servers from `sys.servers WHERE is_linked = 1`, tests each
        independently inside a `TRY/CATCH` block using `QUOTENAME(@ServerName)`,
        handles multiple result sets, and returns structured `CheckResult` objects.
        """
        batch_timestamp = datetime.now()
        results: List[CheckResult] = []

        with self._conn_manager.connection_scope() as conn:
            cursor = conn.cursor()
            cursor.execute(BATCH_CONNECTIVITY_SQL)
            _columns, rows = _fetch_final_result_set(cursor)

            for row in rows:
                server_name = str(row[0])
                raw_status = str(row[1]).strip().upper()
                raw_message = str(row[2] or "")
                duration_ms: Optional[float] = (
                    round(float(row[3]), 2) if row[3] is not None else None
                )
                checked_at = _parse_checked_at(
                    row[4] if len(row) > 4 else None,
                    batch_timestamp,
                )

                if raw_status == CheckStatus.CONNECTED.value:
                    status = CheckStatus.CONNECTED
                    response_msg = raw_message or "Remote query successful"
                    error_details = ""
                else:
                    status = CheckStatus.FAILED
                    error_details = raw_message
                    response_msg = _summarize_error(raw_message)

                results.append(
                    CheckResult(
                        server_name=server_name,
                        status=status,
                        response_message=response_msg,
                        response_time_ms=duration_ms,
                        last_checked=checked_at,
                        error_details=error_details,
                        test_method=TestMethod.FOUR_PART_QUERY.value,
                    )
                )

        logger.info("Batch connectivity check completed for %d linked server(s).", len(results))
        return results

    def test_server(
        self,
        server_name: str,
        test_method: TestMethod = TestMethod.FOUR_PART_QUERY,
    ) -> CheckResult:
        """Test connectivity to a single linked server independently and measure latency."""
        checked_at = datetime.now()
        start = time.perf_counter()

        try:
            with self._conn_manager.connection_scope() as conn:
                cursor = conn.cursor()
                if test_method == TestMethod.FOUR_PART_QUERY:
                    cursor.execute(SINGLE_SERVER_FOUR_PART_SQL, (server_name,))
                    _fetch_final_result_set(cursor)
                    response_msg = "Remote query successful"
                elif test_method == TestMethod.OPENQUERY:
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
