"""Unit tests for SQLite history repository and CSV/Excel exporters."""

import csv
from datetime import datetime

from openpyxl import load_workbook

from linked_server_monitor.config import CheckResult, CheckStatus
from linked_server_monitor.services.exporter import HEADERS, export_to_csv, export_to_excel
from linked_server_monitor.services.history import HistoryRepository


def _sample_results():
    now = datetime(2026, 11, 25, 14, 0, 0)
    return [
        CheckResult(
            server_name="LINK_PROD",
            status=CheckStatus.CONNECTED,
            response_message="Connection verified (sp_testlinkedserver)",
            response_time_ms=14.25,
            last_checked=now,
            error_details="",
        ),
        CheckResult(
            server_name="LINK_DR",
            status=CheckStatus.FAILED,
            response_message="Query or connection timeout expired",
            response_time_ms=15002.1,
            last_checked=now,
            error_details="[HYT00] Login timeout expired",
        ),
    ]


def test_history_save_query_and_clear(tmp_path):
    repo = HistoryRepository(db_path=tmp_path / "test_history.db")
    results = _sample_results()

    run_id = repo.save_run("SQLPROD01", results)
    assert run_id >= 1

    runs = repo.get_recent_runs()
    assert len(runs) == 1
    assert runs[0]["total_servers"] == 2
    assert runs[0]["connected_count"] == 1
    assert runs[0]["failed_count"] == 1
    assert runs[0]["success_rate"] == 50.0

    recent = repo.get_recent_results()
    assert len(recent) == 2

    repo.clear_history()
    assert repo.get_recent_runs() == []
    assert repo.get_recent_results() == []


def test_export_csv_and_excel(tmp_path):
    results = _sample_results()
    csv_path = export_to_csv(results, tmp_path / "out.csv")
    assert csv_path.exists()

    with csv_path.open("r", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    assert rows[0] == HEADERS
    assert rows[1][0] == "LINK_PROD"
    assert rows[1][1] == "CONNECTED"
    assert rows[2][1] == "FAILED"

    xlsx_path = export_to_excel(
        results,
        tmp_path / "out.xlsx",
        summary={"Total": 2, "Connected": 1, "Failed": 1},
    )
    assert xlsx_path.exists()
    wb = load_workbook(xlsx_path)
    assert "Connectivity Results" in wb.sheetnames
    assert "Summary" in wb.sheetnames
    ws = wb["Connectivity Results"]
    assert [cell.value for cell in ws[1]] == HEADERS
    assert ws.cell(row=2, column=1).value == "LINK_PROD"
