"""Configuration models, enums, and non-sensitive settings persistence."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Optional


class AuthMode(str, Enum):
    """Supported SQL Server authentication modes."""

    WINDOWS = "Windows Authentication"
    SQL_SERVER = "SQL Server Authentication"


class CheckStatus(str, Enum):
    """Connectivity check states for a linked server."""

    CONNECTED = "CONNECTED"
    FAILED = "FAILED"
    CHECKING = "CHECKING"
    PENDING = "PENDING"


class TestMethod(str, Enum):
    """Remote connectivity test strategies."""

    FOUR_PART_QUERY = "four_part_query"
    SP_TESTLINKEDSERVER = "sp_testlinkedserver"
    OPENQUERY = "OPENQUERY"


@dataclass
class ConnectionConfig:
    """SQL Server connection parameters.

    Passwords are kept strictly in memory (`repr=False`) and are never
    written to disk in plain text.
    """

    server: str = ""
    database: str = "master"
    auth_mode: AuthMode = AuthMode.WINDOWS
    username: str = ""
    password: str = field(default="", repr=False)
    driver: str = "ODBC Driver 18 for SQL Server"
    connection_timeout: int = 10
    query_timeout: int = 15
    # "optional" works safely with both modern (Driver 13/17/18) and legacy drivers.
    # "yes" or "strict" require ODBC Driver 13+ and a trusted server certificate.
    # "no"  disables TLS entirely (use only in isolated/dev environments).
    encrypt: str = "optional"
    trust_server_certificate: bool = True

    def to_safe_dict(self) -> dict:
        """Serialize connection configuration without any password."""
        return {
            "server": self.server,
            "database": self.database,
            "auth_mode": self.auth_mode.value,
            "username": self.username,
            "driver": self.driver,
            "connection_timeout": self.connection_timeout,
            "query_timeout": self.query_timeout,
            "encrypt": self.encrypt,
            "trust_server_certificate": self.trust_server_certificate,
        }

    @classmethod
    def from_safe_dict(cls, data: dict) -> ConnectionConfig:
        """Deserialize connection configuration (password always starts empty)."""
        raw_auth = data.get("auth_mode", AuthMode.WINDOWS.value)
        try:
            auth_mode = AuthMode(raw_auth)
        except ValueError:
            auth_mode = AuthMode.WINDOWS

        return cls(
            server=str(data.get("server", "")),
            database=str(data.get("database", "master")),
            auth_mode=auth_mode,
            username=str(data.get("username", "")),
            password="",
            driver=str(data.get("driver", "ODBC Driver 18 for SQL Server")),
            connection_timeout=max(1, int(data.get("connection_timeout", 10))),
            query_timeout=max(1, int(data.get("query_timeout", 15))),
            encrypt=str(data.get("encrypt", "optional")),
            trust_server_certificate=bool(data.get("trust_server_certificate", True)),
        )


@dataclass
class LinkedServerInfo:
    """Metadata for a linked server retrieved from sys.servers."""

    server_id: int
    name: str
    product: str = ""
    provider: str = ""
    data_source: str = ""
    is_data_access_enabled: bool = True
    is_rpc_out_enabled: bool = False
    modify_date: Optional[str] = None


@dataclass
class CheckResult:
    """Result of a single linked server connectivity check."""

    server_name: str
    status: CheckStatus
    response_message: str = ""
    response_time_ms: Optional[float] = None
    last_checked: Optional[datetime] = None
    error_details: str = ""
    test_method: str = TestMethod.SP_TESTLINKEDSERVER.value


@dataclass
class AppSettings:
    """Application-level settings persisted locally (no credentials)."""

    connection: ConnectionConfig = field(default_factory=ConnectionConfig)
    auto_check_enabled: bool = False
    interval_seconds: int = 60
    save_history: bool = True
    max_workers: int = 4
    test_method: TestMethod = TestMethod.SP_TESTLINKEDSERVER

    @staticmethod
    def default_data_dir() -> Path:
        """Return the local application data directory."""
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            base = Path(local_app_data) / "LinkedServerMonitor"
        else:
            base = Path.home() / ".linked_server_monitor"
        base.mkdir(parents=True, exist_ok=True)
        return base

    @classmethod
    def settings_path(cls) -> Path:
        return cls.default_data_dir() / "settings.json"

    @classmethod
    def history_db_path(cls) -> Path:
        return cls.default_data_dir() / "history.db"

    @classmethod
    def log_dir(cls) -> Path:
        path = cls.default_data_dir() / "logs"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def save(self, path: Optional[Path] = None) -> None:
        """Persist non-sensitive settings to JSON."""
        target = path or self.settings_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "connection": self.connection.to_safe_dict(),
            "auto_check_enabled": self.auto_check_enabled,
            "interval_seconds": self.interval_seconds,
            "save_history": self.save_history,
            "max_workers": self.max_workers,
            "test_method": self.test_method.value,
        }
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Optional[Path] = None) -> AppSettings:
        """Load non-sensitive settings from JSON, falling back to defaults."""
        target = path or cls.settings_path()
        if not target.exists():
            return cls()
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            raw_method = data.get("test_method", TestMethod.SP_TESTLINKEDSERVER.value)
            try:
                method = TestMethod(raw_method)
            except ValueError:
                method = TestMethod.SP_TESTLINKEDSERVER
            return cls(
                connection=ConnectionConfig.from_safe_dict(data.get("connection", {})),
                auto_check_enabled=bool(data.get("auto_check_enabled", False)),
                interval_seconds=max(5, int(data.get("interval_seconds", 60))),
                save_history=bool(data.get("save_history", True)),
                max_workers=max(1, min(16, int(data.get("max_workers", 4)))),
                test_method=method,
            )
        except Exception:
            return cls()
