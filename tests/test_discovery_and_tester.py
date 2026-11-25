"""Unit tests for LinkedServerDiscovery and LinkedServerTester."""

from contextlib import contextmanager
from unittest.mock import MagicMock

import pyodbc

from linked_server_monitor.config import CheckStatus, ConnectionConfig, TestMethod
from linked_server_monitor.db.discovery import LinkedServerDiscovery
from linked_server_monitor.db.tester import LinkedServerTester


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
