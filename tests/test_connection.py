"""Unit tests for connection string building, driver detection, and credential safety."""

import pytest

from linked_server_monitor.config import AppSettings, AuthMode, ConnectionConfig
from linked_server_monitor.db.connection import (
    build_connection_string,
    format_pyodbc_error,
    is_legacy_driver,
    is_modern_driver,
)


# ---------------------------------------------------------------------------
# Driver classification
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("driver,expected_modern", [
    ("ODBC Driver 18 for SQL Server", True),
    ("ODBC Driver 17 for SQL Server", True),
    ("ODBC Driver 13 for SQL Server", True),
    ("SQL Server",                    False),
    ("SQL Server Native Client 10.0", False),
    ("SQL Server Native Client 11.0", False),
    ("",                              False),
])
def test_driver_classification(driver, expected_modern):
    assert is_modern_driver(driver) == expected_modern
    assert is_legacy_driver(driver) == (not expected_modern)


# ---------------------------------------------------------------------------
# Modern driver — connection string contents
# ---------------------------------------------------------------------------

def test_windows_auth_connection_string():
    cfg = ConnectionConfig(
        server="SQLPROD01\\INST1",
        database="master",
        auth_mode=AuthMode.WINDOWS,
        driver="ODBC Driver 18 for SQL Server",
        encrypt="optional",
        trust_server_certificate=True,
    )
    conn_str = build_connection_string(cfg)
    assert "DRIVER={ODBC Driver 18 for SQL Server}" in conn_str
    assert "SERVER={SQLPROD01\\INST1}" in conn_str
    assert "Trusted_Connection=yes" in conn_str
    assert "Encrypt=optional" in conn_str
    assert "TrustServerCertificate=yes" in conn_str
    assert "Network Library" not in conn_str


def test_sql_auth_connection_string_and_redaction():
    cfg = ConnectionConfig(
        server="10.0.0.5,1433",
        auth_mode=AuthMode.SQL_SERVER,
        username="dba_monitor",
        password="S3cr3t}Password;",
    )
    raw = build_connection_string(cfg, redact_password=False)
    redacted = build_connection_string(cfg, redact_password=True)

    assert "UID={dba_monitor}" in raw
    assert "PWD={S3cr3t}}Password;}" in raw
    assert "PWD={***}" in redacted
    assert "S3cr3t" not in redacted


def test_encrypt_no_omits_trust_certificate():
    """When Encrypt=no, TrustServerCertificate must not be emitted."""
    cfg = ConnectionConfig(
        server="SQL01",
        driver="ODBC Driver 18 for SQL Server",
        encrypt="no",
        trust_server_certificate=True,
    )
    conn_str = build_connection_string(cfg)
    assert "Encrypt=no" in conn_str
    assert "TrustServerCertificate" not in conn_str


# ---------------------------------------------------------------------------
# Legacy driver — Encrypt / TrustServerCertificate must be suppressed
# ---------------------------------------------------------------------------

def test_legacy_driver_omits_encrypt_and_trust():
    """Legacy 'SQL Server' driver must not receive Encrypt or TrustServerCertificate."""
    cfg = ConnectionConfig(
        server="LEGACYSQL",
        driver="SQL Server",
        encrypt="yes",
        trust_server_certificate=True,
    )
    conn_str = build_connection_string(cfg)
    assert "Encrypt" not in conn_str
    assert "TrustServerCertificate" not in conn_str


def test_legacy_driver_adds_network_library():
    """Legacy driver should include Network Library=DBMSSOCN to force TCP/IP."""
    cfg = ConnectionConfig(
        server="LEGACYSQL",
        driver="SQL Server",
    )
    conn_str = build_connection_string(cfg)
    assert "Network Library=DBMSSOCN" in conn_str


def test_legacy_native_client_omits_encrypt():
    cfg = ConnectionConfig(
        server="LEGACYSQL",
        driver="SQL Server Native Client 11.0",
        encrypt="yes",
    )
    conn_str = build_connection_string(cfg)
    assert "Encrypt" not in conn_str


# ---------------------------------------------------------------------------
# Input validation
# ---------------------------------------------------------------------------

def test_missing_server_raises():
    cfg = ConnectionConfig(server="   ")
    with pytest.raises(ValueError, match="cannot be empty"):
        build_connection_string(cfg)


def test_missing_username_raises_for_sql_auth():
    cfg = ConnectionConfig(
        server="SQL01",
        auth_mode=AuthMode.SQL_SERVER,
        username="",
    )
    with pytest.raises(ValueError, match="Username is required"):
        build_connection_string(cfg)


# ---------------------------------------------------------------------------
# Settings round-trip — password never persisted
# ---------------------------------------------------------------------------

def test_settings_never_persist_password(tmp_path):
    settings_file = tmp_path / "settings.json"
    settings = AppSettings(
        connection=ConnectionConfig(
            server="SQL01",
            auth_mode=AuthMode.SQL_SERVER,
            username="sa",
            password="PlainTextSecret123!",
        )
    )
    settings.save(settings_file)

    raw_json = settings_file.read_text(encoding="utf-8")
    assert "PlainTextSecret123!" not in raw_json

    loaded = AppSettings.load(settings_file)
    assert loaded.connection.server == "SQL01"
    assert loaded.connection.username == "sa"
    assert loaded.connection.password == ""


# ---------------------------------------------------------------------------
# format_pyodbc_error — actionable error message enrichment
# ---------------------------------------------------------------------------

import pyodbc


def test_format_dbnetlib_ssl_error():
    exc = pyodbc.Error(
        "08001",
        "[Microsoft][ODBC SQL Server Driver][DBNETLIB]SSL Security error (18)"
        " (SQLDriverConnect); [08001] ConnectionOpen (SECDoClientHandshake()).",
    )
    msg = format_pyodbc_error(exc)
    assert "DBNETLIB" in msg
    assert "ODBC Driver 18" in msg   # actionable FIX must mention modern driver


def test_format_invalid_connection_attribute_error():
    exc = pyodbc.Error(
        "08001",
        "[Microsoft][ODBC SQL Server Driver]Invalid connection string attribute (0)",
    )
    msg = format_pyodbc_error(exc)
    assert "Invalid connection attribute" in msg
    assert "ODBC Driver 18" in msg


def test_format_certificate_trust_error():
    exc = pyodbc.Error(
        "08001",
        "SSL Provider: The certificate chain was issued by an authority that is not trusted.",
    )
    msg = format_pyodbc_error(exc)
    assert "certificate" in msg.lower()
    assert "Trust Server Certificate" in msg


def test_format_login_failed_error():
    exc = pyodbc.Error("28000", "Login failed for user 'sa'. (18456)")
    msg = format_pyodbc_error(exc)
    assert "Authentication failed" in msg


def test_format_timeout_error():
    exc = pyodbc.Error("HYT00", "Login timeout expired")
    msg = format_pyodbc_error(exc)
    assert "timeout" in msg.lower()
    assert "Connection Timeout" in msg


def test_format_generic_error_includes_sqlstate():
    exc = pyodbc.Error("42000", "Syntax error near SELECT.")
    msg = format_pyodbc_error(exc)
    assert "[42000]" in msg
