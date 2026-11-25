"""Connection and monitoring settings dialog."""

from __future__ import annotations

from PySide6.QtCore import QThreadPool
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from ..config import AppSettings, AuthMode, ConnectionConfig, TestMethod
from ..db.connection import get_available_sql_drivers
from .workers import TestConnectionWorker


class ConnectionDialog(QDialog):
    """Modal dialog for configuring central SQL Server connection and timeouts."""

    def __init__(self, settings: AppSettings, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("SQL Server Connection & Monitoring Settings")
        self.setMinimumWidth(500)
        self._settings = settings
        self._pool = QThreadPool(self)

        self._build_ui()
        self._populate_from_settings(settings)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(12)

        # --- Central SQL Server Group ---
        conn_group = QGroupBox("Central SQL Server Instance")
        form = QFormLayout(conn_group)
        form.setSpacing(8)

        self._server_edit = QLineEdit()
        self._server_edit.setPlaceholderText("e.g. localhost, SQLPROD01\\INST1, or 10.0.0.10,1433")
        form.addRow("Server Instance *:", self._server_edit)

        self._database_edit = QLineEdit("master")
        form.addRow("Database:", self._database_edit)

        self._driver_combo = QComboBox()
        drivers = get_available_sql_drivers()
        if "ODBC Driver 18 for SQL Server" not in drivers:
            drivers.insert(0, "ODBC Driver 18 for SQL Server")
        self._driver_combo.addItems(drivers)
        self._driver_combo.setEditable(True)
        form.addRow("ODBC Driver:", self._driver_combo)

        self._auth_combo = QComboBox()
        self._auth_combo.addItems([AuthMode.WINDOWS.value, AuthMode.SQL_SERVER.value])
        self._auth_combo.currentTextChanged.connect(self._on_auth_changed)
        form.addRow("Authentication:", self._auth_combo)

        self._username_edit = QLineEdit()
        self._username_edit.setPlaceholderText("SQL Login username")
        form.addRow("Username:", self._username_edit)

        self._password_edit = QLineEdit()
        self._password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._password_edit.setPlaceholderText("Kept in memory only (never saved to disk)")
        form.addRow("Password:", self._password_edit)

        # TLS / Encrypt options for ODBC Driver 18
        tls_row = QHBoxLayout()
        self._encrypt_combo = QComboBox()
        self._encrypt_combo.addItems(["yes", "no", "strict"])
        self._trust_cert_check = QCheckBox("Trust Server Certificate")
        tls_row.addWidget(QLabel("Encrypt:"))
        tls_row.addWidget(self._encrypt_combo)
        tls_row.addSpacing(12)
        tls_row.addWidget(self._trust_cert_check)
        tls_row.addStretch()
        form.addRow("TLS / Encryption:", tls_row)

        root.addWidget(conn_group)

        # --- Timeouts & Testing Options ---
        opts_group = QGroupBox("Timeouts & Linked Server Check Options")
        opts_form = QFormLayout(opts_group)
        opts_form.setSpacing(8)

        self._conn_timeout_spin = QSpinBox()
        self._conn_timeout_spin.setRange(1, 120)
        self._conn_timeout_spin.setSuffix(" sec")
        opts_form.addRow("Connection Timeout:", self._conn_timeout_spin)

        self._query_timeout_spin = QSpinBox()
        self._query_timeout_spin.setRange(1, 300)
        self._query_timeout_spin.setSuffix(" sec")
        opts_form.addRow("Query Timeout:", self._query_timeout_spin)

        self._test_method_combo = QComboBox()
        self._test_method_combo.addItem(
            "4-Part Query (QUOTENAME + sys.databases)",
            TestMethod.FOUR_PART_QUERY.value,
        )
        self._test_method_combo.addItem(
            "sp_testlinkedserver",
            TestMethod.SP_TESTLINKEDSERVER.value,
        )
        self._test_method_combo.addItem(
            "OPENQUERY (SELECT 1)",
            TestMethod.OPENQUERY.value,
        )
        opts_form.addRow("Remote Test Query:", self._test_method_combo)

        self._workers_spin = QSpinBox()
        self._workers_spin.setRange(1, 16)
        opts_form.addRow("Parallel Workers:", self._workers_spin)

        self._save_history_check = QCheckBox("Save check history locally in SQLite")
        opts_form.addRow("", self._save_history_check)

        root.addWidget(opts_group)

        # --- Test Connection Row ---
        test_row = QHBoxLayout()
        self._test_btn = QPushButton("Test Connection")
        self._test_btn.clicked.connect(self._on_test_connection)
        self._test_status_label = QLabel("")
        self._test_status_label.setWordWrap(True)
        test_row.addWidget(self._test_btn)
        test_row.addWidget(self._test_status_label, 1)
        root.addLayout(test_row)

        # --- Dialog Buttons ---
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _populate_from_settings(self, settings: AppSettings) -> None:
        conn = settings.connection
        self._server_edit.setText(conn.server)
        self._database_edit.setText(conn.database or "master")
        idx = self._driver_combo.findText(conn.driver)
        if idx >= 0:
            self._driver_combo.setCurrentIndex(idx)
        else:
            self._driver_combo.setCurrentText(conn.driver)

        self._auth_combo.setCurrentText(conn.auth_mode.value)
        self._username_edit.setText(conn.username)
        self._password_edit.setText(conn.password)

        enc_idx = self._encrypt_combo.findText(conn.encrypt)
        if enc_idx >= 0:
            self._encrypt_combo.setCurrentIndex(enc_idx)
        self._trust_cert_check.setChecked(conn.trust_server_certificate)

        self._conn_timeout_spin.setValue(conn.connection_timeout)
        self._query_timeout_spin.setValue(conn.query_timeout)

        method_idx = self._test_method_combo.findData(settings.test_method.value)
        if method_idx >= 0:
            self._test_method_combo.setCurrentIndex(method_idx)
        self._workers_spin.setValue(settings.max_workers)
        self._save_history_check.setChecked(settings.save_history)

        self._on_auth_changed(self._auth_combo.currentText())

    def _on_auth_changed(self, text: str) -> None:
        is_sql = text == AuthMode.SQL_SERVER.value
        self._username_edit.setEnabled(is_sql)
        self._password_edit.setEnabled(is_sql)

    def _build_connection_config(self) -> ConnectionConfig:
        auth_mode = AuthMode(self._auth_combo.currentText())
        return ConnectionConfig(
            server=self._server_edit.text().strip(),
            database=self._database_edit.text().strip() or "master",
            auth_mode=auth_mode,
            username=self._username_edit.text().strip(),
            password=self._password_edit.text(),
            driver=self._driver_combo.currentText().strip() or "ODBC Driver 18 for SQL Server",
            connection_timeout=self._conn_timeout_spin.value(),
            query_timeout=self._query_timeout_spin.value(),
            encrypt=self._encrypt_combo.currentText(),
            trust_server_certificate=self._trust_cert_check.isChecked(),
        )

    def _validate(self, cfg: ConnectionConfig) -> str | None:
        if not cfg.server:
            return "Please enter a SQL Server instance name."
        if cfg.auth_mode == AuthMode.SQL_SERVER and not cfg.username:
            return "Username is required for SQL Server Authentication."
        return None

    def _on_test_connection(self) -> None:
        cfg = self._build_connection_config()
        err = self._validate(cfg)
        if err:
            QMessageBox.warning(self, "Validation Error", err)
            return

        self._test_btn.setEnabled(False)
        self._test_status_label.setStyleSheet("color: #B45309;")
        self._test_status_label.setText("Testing connection...")

        worker = TestConnectionWorker(cfg)
        worker.signals.finished.connect(self._on_test_finished)
        self._pool.start(worker)

    def _on_test_finished(self, payload: tuple) -> None:
        ok, message = payload
        self._test_btn.setEnabled(True)
        if ok:
            self._test_status_label.setStyleSheet("color: #15803D; font-weight: bold;")
            self._test_status_label.setText(message)
        else:
            self._test_status_label.setStyleSheet("color: #B91C1C;")
            self._test_status_label.setText(f"Failed: {message}")

    def _on_accept(self) -> None:
        cfg = self._build_connection_config()
        err = self._validate(cfg)
        if err:
            QMessageBox.warning(self, "Validation Error", err)
            return
        self.accept()

    def updated_settings(self) -> AppSettings:
        """Return a new AppSettings instance reflecting dialog inputs."""
        return AppSettings(
            connection=self._build_connection_config(),
            auto_check_enabled=self._settings.auto_check_enabled,
            interval_seconds=self._settings.interval_seconds,
            save_history=self._save_history_check.isChecked(),
            max_workers=self._workers_spin.value(),
            test_method=TestMethod(self._test_method_combo.currentData()),
        )
