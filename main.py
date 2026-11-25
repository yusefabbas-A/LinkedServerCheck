"""Application entry point for SQL Server Linked Server Connectivity Monitor."""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure src/ is on sys.path when running directly via `python main.py`
_SRC_DIR = Path(__file__).resolve().parent / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from PySide6.QtWidgets import QApplication

from linked_server_monitor.gui import MainWindow
from linked_server_monitor.logging_setup import setup_logging


def main() -> int:
    setup_logging()
    app = QApplication(sys.argv)
    app.setApplicationName("SQL Server Linked Server Connectivity Monitor")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
