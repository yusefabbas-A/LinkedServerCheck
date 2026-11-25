"""Qt table model and filter proxy for linked server connectivity results."""

from __future__ import annotations

from typing import Dict, List, Optional

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QBrush, QColor, QFont

from ..config import CheckResult, CheckStatus, LinkedServerInfo

COLUMNS = [
    "Linked Server Name",
    "Status",
    "Response Message",
    "Response Time (ms)",
    "Last Checked",
    "Error Details",
]

_STATUS_COLORS = {
    CheckStatus.CONNECTED: (QColor("#DCFCE7"), QColor("#166534")),
    CheckStatus.FAILED: (QColor("#FEE2E2"), QColor("#991B1B")),
    CheckStatus.CHECKING: (QColor("#FEF3C7"), QColor("#92400E")),
    CheckStatus.PENDING: (QColor("#F1F5F9"), QColor("#475569")),
}


class LinkedServerTableModel(QAbstractTableModel):
    """Table model displaying linked server connectivity statuses."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._results: List[CheckResult] = []
        self._row_by_name: Dict[str, int] = {}

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self._results)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(COLUMNS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return COLUMNS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._results)):
            return None

        res = self._results[index.row()]
        col = index.column()

        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return res.server_name
            if col == 1:
                return res.status.value
            if col == 2:
                return res.response_message
            if col == 3:
                return f"{res.response_time_ms:.2f}" if res.response_time_ms is not None else "—"
            if col == 4:
                return res.last_checked.strftime("%Y-%m-%d %H:%M:%S") if res.last_checked else "—"
            if col == 5:
                return res.error_details

        elif role == Qt.ItemDataRole.UserRole:
            if col == 3:
                return res.response_time_ms if res.response_time_ms is not None else -1.0
            return self.data(index, Qt.ItemDataRole.DisplayRole)

        elif role == Qt.ItemDataRole.BackgroundRole and col == 1:
            bg, _ = _STATUS_COLORS.get(res.status, (QColor("#FFFFFF"), QColor("#1E293B")))
            return QBrush(bg)

        elif role == Qt.ItemDataRole.ForegroundRole and col == 1:
            _, fg = _STATUS_COLORS.get(res.status, (QColor("#FFFFFF"), QColor("#1E293B")))
            return QBrush(fg)

        elif role == Qt.ItemDataRole.FontRole and col in (0, 1):
            font = QFont()
            font.setBold(True)
            return font

        elif role == Qt.ItemDataRole.TextAlignmentRole:
            if col in (1, 3, 4):
                return int(Qt.AlignmentFlag.AlignCenter)
            return int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)

        elif role == Qt.ItemDataRole.ToolTipRole:
            if col == 5 and res.error_details:
                return res.error_details
            if col == 2 and res.response_message:
                return res.response_message

        return None

    def set_servers(self, servers: List[LinkedServerInfo]) -> None:
        """Populate table with discovered servers in PENDING state."""
        self.beginResetModel()
        self._results = [
            CheckResult(
                server_name=s.name,
                status=CheckStatus.PENDING,
                response_message="Ready to check",
            )
            for s in servers
        ]
        self._row_by_name = {r.server_name: idx for idx, r in enumerate(self._results)}
        self.endResetModel()

    def mark_checking(self, server_name: str) -> None:
        """Set a single server's status to CHECKING (yellow)."""
        row = self._row_by_name.get(server_name)
        if row is None:
            return
        current = self._results[row]
        self._results[row] = CheckResult(
            server_name=current.server_name,
            status=CheckStatus.CHECKING,
            response_message="Executing remote query...",
            response_time_ms=None,
            last_checked=current.last_checked,
            error_details="",
            test_method=current.test_method,
        )
        top_left = self.index(row, 0)
        bottom_right = self.index(row, len(COLUMNS) - 1)
        self.dataChanged.emit(top_left, bottom_right)

    def update_result(self, result: CheckResult) -> None:
        """Update a single server's check result."""
        row = self._row_by_name.get(result.server_name)
        if row is None:
            return
        self._results[row] = result
        top_left = self.index(row, 0)
        bottom_right = self.index(row, len(COLUMNS) - 1)
        self.dataChanged.emit(top_left, bottom_right)

    def all_results(self) -> List[CheckResult]:
        return list(self._results)

    def result_at(self, row: int) -> Optional[CheckResult]:
        if 0 <= row < len(self._results):
            return self._results[row]
        return None


class LinkedServerFilterProxy(QSortFilterProxyModel):
    """Filters linked servers by search text and status."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._search_text = ""
        self._status_filter = "ALL"
        self.setSortRole(Qt.ItemDataRole.UserRole)

    def set_search_text(self, text: str) -> None:
        self._search_text = text.strip().lower()
        self.invalidateFilter()

    def set_status_filter(self, status: str) -> None:
        self._status_filter = status
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        model = self.sourceModel()
        if not isinstance(model, LinkedServerTableModel):
            return True
        res = model.result_at(source_row)
        if res is None:
            return True

        if self._status_filter != "ALL" and res.status.value != self._status_filter:
            return False

        if self._search_text:
            haystack = f"{res.server_name} {res.response_message} {res.error_details}".lower()
            return self._search_text in haystack
        return True
