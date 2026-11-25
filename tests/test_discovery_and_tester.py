"""Unit tests for LinkedServerDiscovery and LinkedServerTester."""

from contextlib import contextmanager
from datetime import datetime
from unittest.mock import MagicMock

import pyodbc

from linked_server_monitor.config import CheckStatus, TestMethod
from linked_server_monitor.db.discovery import LinkedServerDiscovery
from linked_server_monitor.db.tester import BATCH_CONNECTIVITY_SQL, LinkedServerTester


def _mock_manager_with_cursor(cursor):
    conn = MagicMock()
    conn.cursor.return_value = cursor
    manager = MagicMock()

    @contextmanager
    def scope():
        yield conn

    manager.connection_scope = scope
    return manager


def test_discover_linked_servers():
    cursor = MagicMock()
    cursor.fetchall.return_value = [
        (2, "LINK_ERP", "SQL Server", "MSOLEDBSQL", "ERP-DB01", 1, 1, "2026-01-15 10:00:00"),
        (3, "LINK_DW", "SQL Server", "MSOLEDBSQL", "DW-DB01", 1, 0, None),
    ]
    manager = _mock_manager_with_cursor(cursor)

    servers = LinkedServerDiscovery(manager).discover()
    assert len(servers) == 2
    assert servers[0].name == "LINK_ERP"
    assert servers[0].is_rpc_out_enabled is True
    assert servers[1].name == "LINK_DW"
    assert servers[1].modify_date is None


def test_batch_sql_uses_quotename_and_dynamic_discovery():
    assert "FROM sys.servers" in BATCH_CONNECTIVITY_SQL
    assert "WHERE is_linked = 1" in BATCH_CONNECTIVITY_SQL
    assert "QUOTENAME(@ServerName)" in BATCH_CONNECTIVITY_SQL
    assert "#LinkedServerStatus" in BATCH_CONNECTIVITY_SQL
    assert "EXEC sp_executesql @SQL" in BATCH_CONNECTIVITY_SQL


def test_tester_batch_handles_multiple_result_sets():
    cursor = MagicMock()
    checked_ts = datetime(2026, 11, 25, 16, 0, 0)

    # Simulate 2 intermediate result sets from `SELECT TOP 1 1` before final #LinkedServerStatus
    descriptions = [
        [("",)],
        [("",)],
        [
            ("LinkedServerName",),
            ("Status",),
            ("ResponseMessage",),
            ("ResponseTimeMs",),
            ("CheckedAt",),
        ],
    ]
    fetch_results = [
        [(1,)],
        [(1,)],
        [
            ("LINK_ERP", "CONNECTED", "Remote query successful", 12.34, checked_ts),
            ("LINK_DR", "FAILED", "Login failed for user 'sa'.", 45.67, checked_ts),
            ("LINK_DW", "CONNECTED", "Remote query successful", 8.9, checked_ts),
        ],
    ]

    state = {"idx": 0}

    def nextset():
        if state["idx"] < len(descriptions) - 1:
            state["idx"] += 1
            cursor.description = descriptions[state["idx"]]
            return True
        return False

    cursor.description = descriptions[0]
    cursor.fetchall.side_effect = lambda: fetch_results[state["idx"]]
    cursor.nextset.side_effect = nextset

    manager = _mock_manager_with_cursor(cursor)
    results = LinkedServerTester(manager).test_all_servers()

    assert len(results) == 3
    assert results[0].server_name == "LINK_ERP"
    assert results[0].status == CheckStatus.CONNECTED
    assert results[0].response_time_ms == 12.34
    assert results[0].last_checked == checked_ts

    assert results[1].server_name == "LINK_DR"
    assert results[1].status == CheckStatus.FAILED
    assert "Authentication failed" in results[1].response_message
    assert results[1].error_details == "Login failed for user 'sa'."

    assert results[2].server_name == "LINK_DW"
    assert results[2].status == CheckStatus.CONNECTED


def test_tester_four_part_query_single_server():
    cursor = MagicMock()
    cursor.description = None
    cursor.nextset.return_value = False
    manager = _mock_manager_with_cursor(cursor)

    result = LinkedServerTester(manager).test_server(
        "LINK_ERP", test_method=TestMethod.FOUR_PART_QUERY
    )
    assert result.status == CheckStatus.CONNECTED
    assert result.response_message == "Remote query successful"
    executed_sql, params = cursor.execute.call_args[0]
    assert "QUOTENAME(?)" in executed_sql
    assert params == ("LINK_ERP",)


def test_tester_sp_testlinkedserver_success():
    cursor = MagicMock()
    manager = _mock_manager_with_cursor(cursor)

    result = LinkedServerTester(manager).test_server(
        "LINK_ERP", test_method=TestMethod.SP_TESTLINKEDSERVER
    )
    assert result.status == CheckStatus.CONNECTED
    assert result.response_time_ms is not None
    assert result.error_details == ""
    cursor.execute.assert_called_once_with(
        "EXEC sys.sp_testlinkedserver @servername = ?;", ("LINK_ERP",)
    )


def test_tester_openquery_success():
    cursor = MagicMock()
    cursor.fetchone.return_value = (1,)
    manager = _mock_manager_with_cursor(cursor)

    result = LinkedServerTester(manager).test_server(
        "LINK]SPECIAL", test_method=TestMethod.OPENQUERY
    )
    assert result.status == CheckStatus.CONNECTED
    executed_sql = cursor.execute.call_args[0][0]
    assert "OPENQUERY([LINK]]SPECIAL], 'SELECT 1')" in executed_sql


def test_tester_handles_pyodbc_timeout_error():
    cursor = MagicMock()
    cursor.execute.side_effect = pyodbc.Error("HYT00", "[Microsoft][ODBC Driver 18] Query timeout expired")
    manager = _mock_manager_with_cursor(cursor)

    result = LinkedServerTester(manager).test_server("LINK_SLOW")
    assert result.status == CheckStatus.FAILED
    assert "timeout" in result.response_message.lower()
    assert "HYT00" in result.error_details
