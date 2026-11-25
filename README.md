# SQL Server Linked Server Connectivity Monitor

A Windows desktop application built with **Python 3.12+**, **PySide6**, **pyodbc** (ODBC Driver 18 for SQL Server), **Matplotlib**, and **SQLite** to monitor the connectivity and latency of SQL Server linked servers from a central SQL Server instance.

## Features

- **Central SQL Server Connection**: Supports both **Windows Authentication** and **SQL Server Authentication** via **ODBC Driver 18 for SQL Server**, with configurable `Encrypt`, `TrustServerCertificate`, connection timeout, and query timeout.
- **Linked Server Discovery**: Queries `sys.servers WHERE is_linked = 1` to retrieve all configured linked servers.
- **Asynchronous Connectivity Testing**: Executes remote checks in parallel background worker threads (`QThreadPool`) so the GUI never freezes. Supports `EXEC sys.sp_testlinkedserver` (recommended) and `OPENQUERY(..., 'SELECT 1')`.
- **Live Dashboard**:
  - KPI cards: Total Linked Servers, Connected, Failed, Success Rate (%), Last Check timestamp, and Overall Health (`HEALTHY`, `DEGRADED`, `CRITICAL`, `CHECKING`, `IDLE`).
  - Matplotlib charts: Connectivity status donut chart and per-server response time (ms) bar chart.
  - Color-coded results table (`CONNECTED` green, `FAILED` red, `CHECKING` yellow) with search/status filtering and double-click detail view.
- **Manual & Scheduled Checks**: Run checks on all servers or selected servers manually, or enable automatic recurring checks with a configurable interval and live countdown.
- **Local Monitoring History**: Optionally stores check runs and results locally in SQLite (`%LOCALAPPDATA%\LinkedServerMonitor\history.db`).
- **Export**: Export connectivity results to **CSV** (`.csv`) or styled **Excel** (`.xlsx`) with a Summary sheet.
- **Security**: No hardcoded credentials; passwords are kept strictly in memory during the session and are never written to disk in plain text.

## Architecture

```text
LinkedServerCheck/
├── main.py                                      # Application entry point
├── requirements.txt                             # Python dependencies
├── README.md
├── src/
│   └── linked_server_monitor/
│       ├── config.py                            # Models, enums, safe settings persistence
│       ├── logging_setup.py                     # Rotating file + console logging
│       ├── db/
│       │   ├── connection.py                    # ODBC Driver 18 connection & timeout manager
│       │   ├── discovery.py                     # sys.servers (is_linked = 1) discovery
│       │   └── tester.py                        # Remote query execution & timing
│       ├── services/
│       │   ├── scheduler.py                     # QTimer-based recurring check scheduler
│       │   ├── history.py                       # SQLite local history repository
│       │   └── exporter.py                      # CSV and Excel (.xlsx) export
│       └── gui/
│           ├── workers.py                       # QRunnable background workers & CheckRunner
│           ├── table_model.py                   # Qt table model & filter proxy
│           ├── charts.py                        # Matplotlib dashboard charts
│           ├── connection_dialog.py             # Connection & timeout settings dialog
│           └── main_window.py                   # Main PySide6 dashboard window
└── tests/                                       # Pytest unit tests
```

## Prerequisites

- **Python 3.12+** (tested on Python 3.14)
- **Microsoft ODBC Driver 18 for SQL Server** installed on Windows

## Installation & Running

```powershell
pip install -r requirements.txt
python main.py
```

## Running Tests

```powershell
python -m pytest -v
```
