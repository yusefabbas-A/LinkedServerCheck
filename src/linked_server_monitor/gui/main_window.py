"""Main PySide6 dashboard window for SQL Server Linked Server Connectivity Monitor."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStatusBar,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .. import __app_name__, __version__
from ..config import AppSettings, CheckResult, CheckStatus, LinkedServerInfo
from ..services.exporter import export_to_csv, export_to_excel
from ..services.history import HistoryRepository
from ..services.scheduler import MonitoringScheduler
from .charts import DashboardChartsWidget
from .connection_dialog import ConnectionDialog
from .table_model import LinkedServerFilterProxy, LinkedServerTableModel
from .workers import CheckRunner, DiscoveryWorker

logger = logging.getLogger(__name__)


class _KpiCard(QFrame):
    """Styled metric card for the top dashboard summary row."""

    def __init__(self, title: str, initial_value: str = "—", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("KpiCard")
        self.setFrameShape(QFrame.Shape.StyledPanel)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(4)

        self._title_label = QLabel(title)
        self._title_label.setStyleSheet("color: #64748B; font-size: 11px; font-weight: 600;")

        self._value_label = QLabel(initial_value)
        self._value_label.setStyleSheet("color: #0F172A; font-size: 20px; font-weight: 700;")

        layout.addWidget(self._title_label)
        layout.addWidget(self._value_label)

    def set_value(self, text: str, color: str = "#0F172A", font_size: int = 20) -> None:
        self._value_label.setText(text)
        self._value_label.setStyleSheet(
            f"color: {color}; font-size: {font_size}px; font-weight: 700;"
        )


class MainWindow(QMainWindow):
    """Primary desktop application window."""

    def __init__(self, settings: Optional[AppSettings] = None) -> None:
        super().__init__()
        self._settings = settings or AppSettings.load()
        self._history = HistoryRepository()
        self._discovered_servers: List[LinkedServerInfo] = []
        self._last_check_time: Optional[datetime] = None

        self._discovery_pool = QThreadPool(self)
        self._check_runner = CheckRunner(max_workers=self._settings.max_workers, parent=self)
        self._scheduler = MonitoringScheduler(
            interval_seconds=self._settings.interval_seconds,
            parent=self,
        )

        self.setWindowTitle(f"{__app_name__} v{__version__}")
        self.resize(1280, 820)
        self._apply_stylesheet()
        self._build_ui()
        self._connect_signals()
        self._refresh_kpis()
        self._refresh_history_tab()

    def _apply_stylesheet(self) -> None:
        self.setStyleSheet(
            """
            QMainWindow { background-color: #F8FAFC; }
            #KpiCard {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 8px;
            }
            QPushButton {
                background-color: #FFFFFF;
                border: 1px solid #CBD5E1;
                border-radius: 6px;
                padding: 6px 12px;
                color: #1E293B;
                font-weight: 600;
            }
            QPushButton:hover { background-color: #F1F5F9; }
            QPushButton:disabled { color: #94A3B8; background-color: #F8FAFC; }
            QPushButton#PrimaryBtn {
                background-color: #2563EB;
                border-color: #2563EB;
                color: #FFFFFF;
            }
            QPushButton#PrimaryBtn:hover { background-color: #1D4ED8; }
            QPushButton#PrimaryBtn:disabled { background-color: #93C5FD; border-color: #93C5FD; }
            QTableView, QTableWidget {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 6px;
                gridline-color: #F1F5F9;
                selection-background-color: #EFF6FF;
                selection-color: #0F172A;
            }
            QHeaderView::section {
                background-color: #F1F5F9;
                color: #334155;
                font-weight: 700;
                padding: 6px 8px;
                border: none;
                border-bottom: 1px solid #CBD5E1;
            }
            """
        )

    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(12)

        # --- Top Header & Action Bar ---
        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)

        title_col = QVBoxLayout()
        title_lbl = QLabel("SQL Server Linked Server Connectivity Monitor")
        title_lbl.setStyleSheet("font-size: 18px; font-weight: 700; color: #0F172A;")
        self._server_badge = QLabel(self._format_server_badge())
        self._server_badge.setStyleSheet("font-size: 12px; color: #475569;")
        title_col.addWidget(title_lbl)
        title_col.addWidget(self._server_badge)
        top_bar.addLayout(title_col)
        top_bar.addStretch()

        self._connect_btn = QPushButton("Connection Settings")
        self._discover_btn = QPushButton("Discover Servers")
        self._run_all_btn = QPushButton("Run All Checks")
        self._run_all_btn.setObjectName("PrimaryBtn")
        self._run_selected_btn = QPushButton("Run Selected")

        self._auto_check = QCheckBox("Auto-Check")
        self._auto_check.setChecked(self._settings.auto_check_enabled)
        self._interval_spin = QSpinBox()
        self._interval_spin.setRange(5, 86400)
        self._interval_spin.setValue(self._settings.interval_seconds)
        self._interval_spin.setSuffix(" s")
        self._countdown_lbl = QLabel("Idle")
        self._countdown_lbl.setStyleSheet("color: #64748B; font-size: 12px; min-width: 78px;")

        self._export_csv_btn = QPushButton("Export CSV")
        self._export_xlsx_btn = QPushButton("Export Excel")

        for w in (
            self._connect_btn,
            self._discover_btn,
            self._run_all_btn,
            self._run_selected_btn,
            self._auto_check,
            self._interval_spin,
            self._countdown_lbl,
            self._export_csv_btn,
            self._export_xlsx_btn,
        ):
            top_bar.addWidget(w)

        root.addLayout(top_bar)

        # --- KPI Summary Row ---
        kpi_grid = QGridLayout()
        kpi_grid.setSpacing(10)

        self._kpi_total = _KpiCard("TOTAL LINKED SERVERS", "0")
        self._kpi_connected = _KpiCard("CONNECTED", "0")
        self._kpi_failed = _KpiCard("FAILED", "0")
        self._kpi_success_pct = _KpiCard("SUCCESS RATE", "0.0%")
        self._kpi_last_check = _KpiCard("LAST CHECK", "Never")
        self._kpi_health = _KpiCard("OVERALL HEALTH", "IDLE")

        for idx, card in enumerate(
            (
                self._kpi_total,
                self._kpi_connected,
                self._kpi_failed,
                self._kpi_success_pct,
                self._kpi_last_check,
                self._kpi_health,
            )
        ):
            kpi_grid.addWidget(card, 0, idx)

        root.addLayout(kpi_grid)

        # --- Tabs: Dashboard & History ---
        self._tabs = QTabWidget()
        root.addWidget(self._tabs, 1)

        # Tab 1: Dashboard
        dash_tab = QWidget()
        dash_layout = QVBoxLayout(dash_tab)
        dash_layout.setContentsMargins(8, 8, 8, 8)
        dash_layout.setSpacing(10)

        self._charts = DashboardChartsWidget()
        self._charts.setMinimumHeight(230)
        self._charts.setMaximumHeight(270)
        dash_layout.addWidget(self._charts)

        # Filter bar
        filter_row = QHBoxLayout()
        self._search_edit = QLineEdit()
        self._search_edit.setPlaceholderText("Search linked servers, messages, or errors...")
        self._status_filter = QComboBox()
        self._status_filter.addItems(["ALL", "CONNECTED", "FAILED", "CHECKING", "PENDING"])
        filter_row.addWidget(QLabel("Filter:"))
        filter_row.addWidget(self._search_edit, 1)
        filter_row.addWidget(QLabel("Status:"))
        filter_row.addWidget(self._status_filter)
        dash_layout.addLayout(filter_row)

        # Table
        self._table_model = LinkedServerTableModel(self)
        self._proxy_model = LinkedServerFilterProxy(self)
        self._proxy_model.setSourceModel(self._table_model)

        self._table_view = QTableView()
        self._table_view.setModel(self._proxy_model)
        self._table_view.setSortingEnabled(True)
        self._table_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table_view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._table_view.setAlternatingRowColors(True)
        self._table_view.verticalHeader().setVisible(False)
        header = self._table_view.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        dash_layout.addWidget(self._table_view, 1)

        self._tabs.addTab(dash_tab, "Live Dashboard")

        # Tab 2: History
        history_tab = QWidget()
        hist_layout = QVBoxLayout(history_tab)
        hist_layout.setContentsMargins(8, 8, 8, 8)
        hist_layout.setSpacing(8)

        hist_actions = QHBoxLayout()
        hist_actions.addWidget(QLabel("Local SQLite Monitoring History (Recent 200 Checks)"))
        hist_actions.addStretch()
        self._refresh_hist_btn = QPushButton("Refresh")
        self._clear_hist_btn = QPushButton("Clear History")
        hist_actions.addWidget(self._refresh_hist_btn)
        hist_actions.addWidget(self._clear_hist_btn)
        hist_layout.addLayout(hist_actions)

        self._history_table = QTableWidget(0, 7)
        self._history_table.setHorizontalHeaderLabels(
            [
                "Checked At",
                "Central Server",
                "Linked Server",
                "Status",
                "Response (ms)",
                "Message",
                "Error Details",
            ]
        )
        self._history_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._history_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._history_table.verticalHeader().setVisible(False)
        self._history_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        hist_layout.addWidget(self._history_table, 1)

        self._tabs.addTab(history_tab, "Check History")

        # Status bar
        self._status_bar = QStatusBar(self)
        self.setStatusBar(self._status_bar)
        self._status_bar.showMessage("Configure a SQL Server connection to discover linked servers.")

        self._update_button_states()

    def _connect_signals(self) -> None:
        self._connect_btn.clicked.connect(self._on_open_settings)
        self._discover_btn.clicked.connect(self._on_discover_servers)
        self._run_all_btn.clicked.connect(self._on_run_all_checks)
        self._run_selected_btn.clicked.connect(self._on_run_selected_checks)

        self._auto_check.toggled.connect(self._on_auto_check_toggled)
        self._interval_spin.valueChanged.connect(self._on_interval_changed)

        self._export_csv_btn.clicked.connect(self._on_export_csv)
        self._export_xlsx_btn.clicked.connect(self._on_export_excel)

        self._search_edit.textChanged.connect(self._proxy_model.set_search_text)
        self._status_filter.currentTextChanged.connect(self._proxy_model.set_status_filter)
        self._table_view.doubleClicked.connect(self._on_row_double_clicked)

        self._check_runner.server_started.connect(self._on_server_check_started)
        self._check_runner.server_finished.connect(self._on_server_check_finished)
        self._check_runner.batch_finished.connect(self._on_batch_finished)

        self._scheduler.check_triggered.connect(self._on_run_all_checks)
        self._scheduler.countdown_updated.connect(self._on_countdown_updated)
        self._scheduler.state_changed.connect(self._on_scheduler_state_changed)

        self._refresh_hist_btn.clicked.connect(self._refresh_history_tab)
        self._clear_hist_btn.clicked.connect(self._on_clear_history)

    def _format_server_badge(self) -> str:
        srv = self._settings.connection.server.strip()
        if not srv:
            return "Central SQL Server: Not configured"
        return f"Central SQL Server: {srv} ({self._settings.connection.auth_mode.value})"

    def _update_button_states(self) -> None:
        has_server = bool(self._settings.connection.server.strip())
        has_linked = len(self._discovered_servers) > 0
        running = self._check_runner.is_running

        self._discover_btn.setEnabled(has_server and not running)
        self._run_all_btn.setEnabled(has_server and has_linked and not running)
        self._run_selected_btn.setEnabled(has_server and has_linked and not running)
        self._export_csv_btn.setEnabled(has_linked)
        self._export_xlsx_btn.setEnabled(has_linked)

    def _on_open_settings(self) -> None:
        dlg = ConnectionDialog(self._settings, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._settings = dlg.updated_settings()
            self._settings.save()
            self._check_runner.set_max_workers(self._settings.max_workers)
            self._server_badge.setText(self._format_server_badge())
            self._update_button_states()
            self._status_bar.showMessage("Settings updated. Click 'Discover Servers' to load linked servers.")

    def _on_discover_servers(self) -> None:
        if not self._settings.connection.server.strip():
            self._on_open_settings()
            return

        self._discover_btn.setEnabled(False)
        self._status_bar.showMessage("Querying sys.servers for linked servers...")

        worker = DiscoveryWorker(self._settings.connection)
        worker.signals.finished.connect(self._on_discovery_succeeded)
        worker.signals.error.connect(self._on_discovery_failed)
        self._discovery_pool.start(worker)

    def _on_discovery_succeeded(self, servers: List[LinkedServerInfo]) -> None:
        self._discovered_servers = servers
        self._table_model.set_servers(servers)
        self._refresh_kpis()
        self._charts.update_charts(self._table_model.all_results())
        self._update_button_states()
        self._status_bar.showMessage(f"Discovered {len(servers)} linked server(s).")
        if self._auto_check.isChecked() and not self._scheduler.is_running and servers:
            self._scheduler.start(run_immediately=True)

    def _on_discovery_failed(self, error_msg: str) -> None:
        self._update_button_states()
        self._status_bar.showMessage("Discovery failed.")
        QMessageBox.critical(
            self,
            "Linked Server Discovery Failed",
            f"Could not retrieve linked servers from '{self._settings.connection.server}':\n\n{error_msg}",
        )

    def _on_run_all_checks(self) -> None:
        """Run the T-SQL cursor engine for all discovered linked servers (batch path)."""
        if not self._discovered_servers or self._check_runner.is_running:
            return
        all_names = [s.name for s in self._discovered_servers]
        started = self._check_runner.start_batch_check(
            config=self._settings.connection,
            all_server_names=all_names,
        )
        if started:
            self._update_button_states()
            self._status_bar.showMessage(
                f"Batch connectivity check running — {len(all_names)} linked server(s)..."
            )

    def _on_run_selected_checks(self) -> None:
        """Run parallel single-server checks for the user's current table selection."""
        if self._check_runner.is_running:
            return
        selected_rows = self._table_view.selectionModel().selectedRows()
        if not selected_rows:
            QMessageBox.information(self, "No Selection", "Select one or more linked servers first.")
            return
        names: List[str] = []
        for proxy_idx in selected_rows:
            src_idx = self._proxy_model.mapToSource(proxy_idx)
            res = self._table_model.result_at(src_idx.row())
            if res:
                names.append(res.server_name)
        if names:
            started = self._check_runner.start_selected_checks(
                config=self._settings.connection,
                server_names=names,
                test_method=self._settings.test_method,
            )
            if started:
                self._update_button_states()
                self._status_bar.showMessage(
                    f"Running connectivity checks on {len(names)} selected server(s)..."
                )

    def _on_server_check_started(self, server_name: str) -> None:
        self._table_model.mark_checking(server_name)
        self._refresh_kpis()

    def _on_server_check_finished(self, result: CheckResult) -> None:
        self._table_model.update_result(result)
        self._last_check_time = result.last_checked or datetime.now()
        self._refresh_kpis()
        self._charts.update_charts(self._table_model.all_results())

    def _on_batch_finished(self, _results: List[CheckResult]) -> None:
        self._update_button_states()
        all_results = self._table_model.all_results()
        self._last_check_time = datetime.now()
        self._refresh_kpis()
        self._charts.update_charts(all_results)

        if self._settings.save_history and all_results:
            try:
                self._history.save_run(self._settings.connection.server, all_results)
                self._refresh_history_tab()
            except Exception as exc:
                logger.error("Failed to save check history: %s", exc)

        self._scheduler.reset_countdown()
        connected = sum(1 for r in all_results if r.status == CheckStatus.CONNECTED)
        self._status_bar.showMessage(
            f"Check complete: {connected}/{len(all_results)} linked servers connected."
        )

    def _refresh_kpis(self) -> None:
        results = self._table_model.all_results()
        total = len(results)
        connected = sum(1 for r in results if r.status == CheckStatus.CONNECTED)
        failed = sum(1 for r in results if r.status == CheckStatus.FAILED)
        checking = sum(1 for r in results if r.status == CheckStatus.CHECKING)

        evaluated = connected + failed
        pct = (connected / evaluated * 100.0) if evaluated > 0 else 0.0

        self._kpi_total.set_value(str(total))
        self._kpi_connected.set_value(str(connected), color="#15803D" if connected else "#0F172A")
        self._kpi_failed.set_value(str(failed), color="#B91C1C" if failed else "#0F172A")
        self._kpi_success_pct.set_value(f"{pct:.1f}%")

        if self._last_check_time:
            self._kpi_last_check.set_value(self._last_check_time.strftime("%H:%M:%S"), font_size=18)
        else:
            self._kpi_last_check.set_value("Never", color="#64748B", font_size=18)

        if checking > 0:
            self._kpi_health.set_value("CHECKING", color="#B45309", font_size=17)
        elif evaluated == 0:
            self._kpi_health.set_value("IDLE", color="#64748B", font_size=17)
        elif failed == 0:
            self._kpi_health.set_value("HEALTHY", color="#15803D", font_size=17)
        elif connected > 0:
            self._kpi_health.set_value("DEGRADED", color="#B45309", font_size=17)
        else:
            self._kpi_health.set_value("CRITICAL", color="#B91C1C", font_size=17)

    def _on_auto_check_toggled(self, enabled: bool) -> None:
        self._settings.auto_check_enabled = enabled
        self._settings.save()
        if enabled:
            self._scheduler.set_interval(self._interval_spin.value())
            self._scheduler.start(run_immediately=bool(self._discovered_servers))
        else:
            self._scheduler.stop()

    def _on_interval_changed(self, seconds: int) -> None:
        self._settings.interval_seconds = seconds
        self._settings.save()
        self._scheduler.set_interval(seconds)

    def _on_countdown_updated(self, remaining: int) -> None:
        if self._scheduler.is_running:
            self._countdown_lbl.setText(f"Next: {remaining}s")

    def _on_scheduler_state_changed(self, running: bool) -> None:
        if not running:
            self._countdown_lbl.setText("Idle")

    def _build_export_summary(self) -> Dict[str, object]:
        results = self._table_model.all_results()
        total = len(results)
        connected = sum(1 for r in results if r.status == CheckStatus.CONNECTED)
        failed = sum(1 for r in results if r.status == CheckStatus.FAILED)
        pct = round((connected / total) * 100.0, 2) if total > 0 else 0.0
        return {
            "Central SQL Server": self._settings.connection.server,
            "Total Linked Servers": total,
            "Connected": connected,
            "Failed": failed,
            "Success Percentage": f"{pct}%",
            "Last Checked": self._last_check_time.strftime("%Y-%m-%d %H:%M:%S")
            if self._last_check_time
            else "N/A",
            "Overall Health": self._kpi_health._value_label.text(),
        }

    def _on_export_csv(self) -> None:
        default_name = f"linked_servers_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        path_str, _ = QFileDialog.getSaveFileName(
            self, "Export Results to CSV", default_name, "CSV Files (*.csv)"
        )
        if not path_str:
            return
        try:
            export_to_csv(self._table_model.all_results(), Path(path_str))
            self._status_bar.showMessage(f"Exported CSV to {path_str}")
        except Exception as exc:
            QMessageBox.critical(self, "Export Failed", str(exc))

    def _on_export_excel(self) -> None:
        default_name = f"linked_servers_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        path_str, _ = QFileDialog.getSaveFileName(
            self, "Export Results to Excel", default_name, "Excel Workbooks (*.xlsx)"
        )
        if not path_str:
            return
        try:
            export_to_excel(
                self._table_model.all_results(),
                Path(path_str),
                summary=self._build_export_summary(),
            )
            self._status_bar.showMessage(f"Exported Excel workbook to {path_str}")
        except Exception as exc:
            QMessageBox.critical(self, "Export Failed", str(exc))

    def _on_row_double_clicked(self, proxy_index) -> None:
        src_idx = self._proxy_model.mapToSource(proxy_index)
        res = self._table_model.result_at(src_idx.row())
        if not res:
            return

        dlg = QDialog(self)
        dlg.setWindowTitle(f"Linked Server Details — {res.server_name}")
        dlg.resize(560, 320)
        layout = QVBoxLayout(dlg)

        summary = QLabel(
            f"<b>Server:</b> {res.server_name}<br>"
            f"<b>Status:</b> {res.status.value}<br>"
            f"<b>Response Time:</b> {res.response_time_ms if res.response_time_ms is not None else '—'} ms<br>"
            f"<b>Method:</b> {res.test_method}<br>"
            f"<b>Message:</b> {res.response_message}"
        )
        summary.setWordWrap(True)
        layout.addWidget(summary)

        details_box = QTextEdit()
        details_box.setReadOnly(True)
        details_box.setPlainText(res.error_details or "No error details.")
        layout.addWidget(details_box, 1)

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(dlg.accept)
        layout.addWidget(close_btn, alignment=Qt.AlignmentFlag.AlignRight)
        dlg.exec()

    def _refresh_history_tab(self) -> None:
        records = self._history.get_recent_results(limit=200)
        self._history_table.setRowCount(len(records))
        for row_idx, rec in enumerate(records):
            values = [
                str(rec.get("checked_at", "")),
                str(rec.get("central_server", "")),
                str(rec.get("server_name", "")),
                str(rec.get("status", "")),
                f"{rec['response_time_ms']:.2f}" if rec.get("response_time_ms") is not None else "—",
                str(rec.get("response_message", "")),
                str(rec.get("error_details", "")),
            ]
            for col_idx, val in enumerate(values):
                self._history_table.setItem(row_idx, col_idx, QTableWidgetItem(val))

    def _on_clear_history(self) -> None:
        reply = QMessageBox.question(
            self,
            "Clear History",
            "Delete all locally stored connectivity check history?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._history.clear_history()
            self._refresh_history_tab()
            self._status_bar.showMessage("Local monitoring history cleared.")

    def closeEvent(self, event: QCloseEvent) -> None:
        self._scheduler.stop()
        self._check_runner.cancel()
        self._settings.save()
        super().closeEvent(event)
