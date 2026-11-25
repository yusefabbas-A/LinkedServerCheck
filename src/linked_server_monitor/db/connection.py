"""Database connection module for SQL Server using pyodbc and ODBC Driver 18."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Iterator, List, Optional, Tuple

import pyodbc

from ..config import AuthMode, ConnectionConfig

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Driver classification helpers
# ---------------------------------------------------------------------------

_MODERN_DRIVER_MARKERS = ("ODBC Driver 18", "ODBC Driver 17", "ODBC Driver 13")


def is_modern_driver(driver_name: str) -> bool:
    """Return True if the driver is ODBC Driver 13/17/18 for SQL Server.

    The legacy "SQL Server" and "SQL Native Client" drivers use the old DBNETLIB
    network transport, which does not support TLS 1.2 and cannot accept the
    ``Encrypt`` or ``TrustServerCertificate`` keywords.
    """
    return any(marker in driver_name for marker in _MODERN_DRIVER_MARKERS)


def is_legacy_driver(driver_name: str) -> bool:
    """Return True if the driver is the old DBNETLIB-based driver."""
    return not is_modern_driver(driver_name)


def get_available_sql_drivers() -> List[str]:
    """Return installed SQL Server ODBC drivers, modern drivers listed first."""
    try:
        all_drivers = [d for d in pyodbc.drivers() if "SQL Server" in d]
    except Exception as exc:
        logger.warning("Failed to enumerate ODBC drivers: %s", exc)
        return []

    modern = sorted([d for d in all_drivers if is_modern_driver(d)], reverse=True)
    legacy = sorted([d for d in all_drivers if is_legacy_driver(d)])
    return modern + legacy


def get_recommended_driver() -> Optional[str]:
    """Return the best available SQL Server ODBC driver, or None if none found."""
    drivers = get_available_sql_drivers()
    return drivers[0] if drivers else None


# ---------------------------------------------------------------------------
# Connection string builder
# ---------------------------------------------------------------------------

def _escape_odbc_value(value: str) -> str:
    """Wrap an ODBC connection string value in braces, escaping closing braces."""
    return "{" + value.replace("}", "}}") + "}"


def build_connection_string(config: ConnectionConfig, redact_password: bool = False) -> str:
    """Build a pyodbc connection string compatible with both modern and legacy drivers.

    **Modern drivers** (ODBC Driver 13/17/18):
      ``Encrypt`` and ``TrustServerCertificate`` are included.

    **Legacy driver** ("SQL Server" / "SQL Native Client"):
      ``Encrypt`` and ``TrustServerCertificate`` are omitted — the DBNETLIB
      transport does not understand these keywords and raises
      ``[08001] Invalid connection string attribute``.
      ``Network Library=DBMSSOCN`` is added instead to force TCP/IP.

    When ``redact_password`` is True the password is replaced with ``***``.
    """
    if not config.server.strip():
        raise ValueError("SQL Server instance name cannot be empty.")

    driver = config.driver or "ODBC Driver 18 for SQL Server"
    legacy = is_legacy_driver(driver)

    parts = [
        f"DRIVER={_escape_odbc_value(driver)}",
        f"SERVER={_escape_odbc_value(config.server.strip())}",
        f"DATABASE={_escape_odbc_value(config.database.strip() or 'master')}",
    ]

    if legacy:
        # DBNETLIB drivers do not support Encrypt/TrustServerCertificate.
        # Force TCP/IP so the host:port syntax is honoured.
        parts.append("Network Library=DBMSSOCN")
        logger.debug(
            "Legacy ODBC driver detected ('%s'). Omitting Encrypt/TrustServerCertificate.", driver
        )
    else:
        # ODBC Driver 13/17/18 — include TLS settings.
        parts.append(f"Encrypt={config.encrypt}")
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


# ---------------------------------------------------------------------------
# Connection manager
# ---------------------------------------------------------------------------

class DatabaseConnectionManager:
    """Manages short-lived pyodbc connections with configurable timeouts."""

    def __init__(self, config: ConnectionConfig) -> None:
        self._config = config

    @property
    def config(self) -> ConnectionConfig:
        return self._config

    def connect(self) -> pyodbc.Connection:
        """Open a new pyodbc connection with configured timeouts."""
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


# ---------------------------------------------------------------------------
# Error formatting with actionable guidance
# ---------------------------------------------------------------------------

def format_pyodbc_error(exc: pyodbc.Error) -> str:
    """Extract a readable error message from a pyodbc.Error.

    Augments known error patterns (DBNETLIB SSL, certificate trust,
    login failures, network errors) with a plain-English hint so the user
    knows what to change without reading ODBC documentation.
    """
    if not exc.args:
        return str(exc)

    if len(exc.args) >= 2:
        sqlstate = str(exc.args[0])
        raw_detail = str(exc.args[1]).strip()
    else:
        sqlstate = ""
        raw_detail = str(exc.args[0]).strip()

    detail_lower = raw_detail.lower()

    # --- DBNETLIB SSL error (legacy driver + Encrypt=yes conflict) ----------
    if "dbnetlib" in detail_lower and ("ssl" in detail_lower or "secdoclienthandshake" in detail_lower):
        return (
            f"[{sqlstate}] SSL handshake failed (DBNETLIB driver).\n\n"
            "CAUSE: The selected ODBC driver is the legacy 'SQL Server' driver, which uses "
            "DBNETLIB and cannot negotiate TLS.\n\n"
            "FIX: Open Connection Settings and:\n"
            "  • Switch the ODBC Driver to 'ODBC Driver 18 for SQL Server' (recommended), or\n"
            "  • If you must keep the legacy driver, set Encrypt to 'no'.\n\n"
            f"Original error: {raw_detail}"
        )

    # --- Invalid connection string attribute (Encrypt/TrustServerCertificate on legacy driver) --
    if "invalid connection string attribute" in detail_lower:
        return (
            f"[{sqlstate}] Invalid connection attribute for the selected ODBC driver.\n\n"
            "CAUSE: The 'Encrypt' or 'TrustServerCertificate' keywords are not supported "
            "by the legacy 'SQL Server' ODBC driver.\n\n"
            "FIX: Switch to 'ODBC Driver 18 for SQL Server' in Connection Settings.\n\n"
            f"Original error: {raw_detail}"
        )

    # --- Certificate trust failure (modern driver, cert not trusted) --------
    if "certificate" in detail_lower and ("trust" in detail_lower or "verify" in detail_lower):
        return (
            f"[{sqlstate}] Server certificate not trusted.\n\n"
            "FIX: In Connection Settings enable 'Trust Server Certificate', or install a "
            "valid certificate on the SQL Server instance.\n\n"
            f"Original error: {raw_detail}"
        )

    # --- Login / authentication failure ------------------------------------
    if "login failed" in detail_lower or "18456" in raw_detail:
        return (
            f"[{sqlstate}] Authentication failed.\n\n"
            "FIX: Verify the username, password, and authentication mode in Connection "
            "Settings.\n\n"
            f"Original error: {raw_detail}"
        )

    # --- Named-pipe / TCP network error ------------------------------------
    if any(k in detail_lower for k in ("named pipes", "tcp provider", "network-related", "dbnetlib")):
        return (
            f"[{sqlstate}] Network / transport error.\n\n"
            "FIX: Confirm that the SQL Server instance name is correct, the SQL Server "
            "Browser service is running, and TCP/IP is enabled in SQL Server Configuration "
            "Manager.\n\n"
            f"Original error: {raw_detail}"
        )

    # --- Timeout -----------------------------------------------------------
    if "timeout" in detail_lower or sqlstate in ("HYT00", "HYT01"):
        return (
            f"[{sqlstate}] Connection or login timeout expired.\n\n"
            "FIX: Increase 'Connection Timeout' in Connection Settings, or verify the "
            "server is reachable on the network.\n\n"
            f"Original error: {raw_detail}"
        )

    # --- Generic fallback --------------------------------------------------
    if sqlstate:
        return f"[{sqlstate}] {raw_detail}"
    return raw_detail
