"""Database connection module for SQL Server using pyodbc and ODBC Driver 18."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Iterator, List, Tuple

import pyodbc

from ..config import AuthMode, ConnectionConfig

logger = logging.getLogger(__name__)


def _escape_odbc_value(value: str) -> str:
    """Wrap an ODBC connection string value in braces, escaping closing braces."""
    return "{" + value.replace("}", "}}") + "}"


def get_available_sql_drivers() -> List[str]:
    """Return installed SQL Server ODBC drivers, prioritizing Driver 18."""
    try:
        drivers = [d for d in pyodbc.drivers() if "SQL Server" in d]
    except Exception as exc:
        logger.warning("Failed to enumerate ODBC drivers: %s", exc)
        return []
    drivers.sort(key=lambda d: ("18" not in d, "17" not in d, d))
    return drivers


def build_connection_string(config: ConnectionConfig, redact_password: bool = False) -> str:
    """Build a pyodbc connection string for SQL Server ODBC Driver 18+.

    When `redact_password` is True, any password is replaced with `***`
    for safe logging or diagnostics.
    """
    if not config.server.strip():
        raise ValueError("SQL Server instance name cannot be empty.")

    parts = [
        f"DRIVER={_escape_odbc_value(config.driver)}",
        f"SERVER={_escape_odbc_value(config.server.strip())}",
        f"DATABASE={_escape_odbc_value(config.database.strip() or 'master')}",
        f"Encrypt={config.encrypt}",
    ]

    if config.encrypt.lower() != "no":
        trust_val = "yes" if config.trust_server_certificate else "no"
        parts.append(f"TrustServerCertificate={trust_val}")

    if config.auth_mode == AuthMode.WINDOWS:
        parts.append("Trusted_Connection=yes")
    else:
        if not config.username.strip():
            raise ValueError("Username is required for SQL Server Authentication.")
        pwd = "***" if redact_password else config.password
        parts.append(f"UID={_escape_odbc_value(config.username.strip())}")
        parts.append(f"PWD={_escape_odbc_value(pwd)}")

    return ";".join(parts) + ";"


class DatabaseConnectionManager:
    """Manages short-lived pyodbc connections with configurable timeouts."""

    def __init__(self, config: ConnectionConfig) -> None:
        self._config = config

    @property
    def config(self) -> ConnectionConfig:
        return self._config

    def connect(self) -> pyodbc.Connection:
        """Open a new pyodbc connection with configured connection and query timeouts."""
        conn_str = build_connection_string(self._config, redact_password=False)
        safe_str = build_connection_string(self._config, redact_password=True)
        logger.debug("Connecting to SQL Server (%s)", safe_str)

        conn = pyodbc.connect(
            conn_str,
            timeout=max(1, int(self._config.connection_timeout)),
            autocommit=True,
        )
        conn.timeout = max(1, int(self._config.query_timeout))
        return conn

    @contextmanager
    def connection_scope(self) -> Iterator[pyodbc.Connection]:
        """Context manager that guarantees connection closure."""
        conn = self.connect()
        try:
            yield conn
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def test_connection(self) -> Tuple[bool, str]:
        """Verify connectivity to the central SQL Server instance."""
        try:
            with self.connection_scope() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT @@SERVERNAME AS server_name, @@VERSION AS version_info;")
                row = cursor.fetchone()
                server_name = row[0] if row and row[0] else self._config.server
                version_line = str(row[1]).splitlines()[0] if row and row[1] else "SQL Server"
                logger.info("Connected to central SQL Server: %s", server_name)
                return True, f"Connected to {server_name} ({version_line})"
        except pyodbc.Error as exc:
            msg = format_pyodbc_error(exc)
            logger.error("Central SQL Server connection failed: %s", msg)
            return False, msg
        except Exception as exc:
            logger.error("Unexpected error connecting to SQL Server: %s", exc)
            return False, str(exc)


def format_pyodbc_error(exc: pyodbc.Error) -> str:
    """Extract a clean, readable error message from a pyodbc.Error."""
    if not exc.args:
        return str(exc)
    if len(exc.args) >= 2:
        sqlstate = exc.args[0]
        detail = str(exc.args[1]).strip()
        return f"[{sqlstate}] {detail}"
    return str(exc.args[0]).strip()
