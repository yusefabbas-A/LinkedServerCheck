"""Unit tests for connection string building and credential safety."""

import pytest

from linked_server_monitor.config import AppSettings, AuthMode, ConnectionConfig
from linked_server_monitor.db.connection import build_connection_string


def test_windows_auth_connection_string():
    cfg = ConnectionConfig(
        server="SQLPROD01\\INST1",
        database="master",
        auth_mode=AuthMode.WINDOWS,
        driver="ODBC Driver 18 for SQL Server",
        encrypt="yes",
        trust_server_certificate=True,
    )
    conn_str = build_connection_string(cfg)
    assert "DRIVER={ODBC Driver 18 for SQL Server}" in conn_str
    assert "SERVER={SQLPROD01\\INST1}" in conn_str
    assert "Trusted_Connection=yes" in conn_str
    assert "Encrypt=yes" in conn_str
    assert "TrustServerCertificate=yes" in conn_str
    assert "PWD=" not in conn_str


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


def test_missing_server_raises():
    cfg = ConnectionConfig(server="   ")
    with pytest.raises(ValueError):
        build_connection_string(cfg)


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
