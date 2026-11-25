"""CSV and Excel (.xlsx) export utilities for linked server check results."""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional, Sequence

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from ..config import CheckResult, CheckStatus

HEADERS = [
    "Linked Server Name",
    "Status",
    "Response Message",
    "Response Time (ms)",
    "Last Checked",
    "Error Details",
]

_STATUS_FILLS = {
    CheckStatus.CONNECTED: PatternFill(start_color="D1FAE5", end_color="D1FAE5", fill_type="solid"),
    CheckStatus.FAILED: PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid"),
    CheckStatus.CHECKING: PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid"),
}


def _format_timestamp(dt: Optional[datetime]) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else ""


def _result_row(result: CheckResult) -> list:
    return [
        result.server_name,
        result.status.value,
        result.response_message,
        result.response_time_ms if result.response_time_ms is not None else "",
        _format_timestamp(result.last_checked),
        result.error_details,
    ]


def export_to_csv(results: Sequence[CheckResult], file_path: Path) -> Path:
    """Export connectivity check results to a UTF-8 CSV file."""
    file_path.parent.mkdir(parents=True, exist_ok=True)
    with file_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADERS)
        for res in results:
            writer.writerow(_result_row(res))
    return file_path


def export_to_excel(
    results: Sequence[CheckResult],
    file_path: Path,
    summary: Optional[Dict[str, object]] = None,
) -> Path:
    """Export connectivity check results and optional summary to an Excel workbook."""
    file_path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()

    ws = wb.active
    ws.title = "Connectivity Results"

    header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)

    ws.append(HEADERS)
    for col_idx in range(1, len(HEADERS) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="left", vertical="center")

    for row_idx, res in enumerate(results, start=2):
        ws.append(_result_row(res))
        status_cell = ws.cell(row=row_idx, column=2)
        fill = _STATUS_FILLS.get(res.status)
        if fill:
            status_cell.fill = fill
            status_cell.font = Font(bold=True)

    ws.freeze_panes = "A2"
    for col in ws.columns:
        max_len = max((len(str(cell.value or "")) for cell in col), default=12)
        ws.column_dimensions[col[0].column_letter].width = min(max(max_len + 4, 14), 60)

    if summary:
        summary_ws = wb.create_sheet(title="Summary")
        summary_ws.append(["Metric", "Value"])
        for col_idx in (1, 2):
            c = summary_ws.cell(row=1, column=col_idx)
            c.fill = header_fill
            c.font = header_font
        for key, val in summary.items():
            summary_ws.append([str(key), str(val)])
        summary_ws.column_dimensions["A"].width = 28
        summary_ws.column_dimensions["B"].width = 40

    wb.save(file_path)
    return file_path
