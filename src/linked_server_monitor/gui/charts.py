"""Matplotlib dashboard charts embedded in PySide6."""

from __future__ import annotations

from typing import Sequence

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PySide6.QtWidgets import QVBoxLayout, QWidget

from ..config import CheckResult, CheckStatus


class DashboardChartsWidget(QWidget):
    """Displays connectivity breakdown donut chart and response-time bar chart."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._figure = Figure(figsize=(10, 3.0), dpi=100, facecolor="#FFFFFF")
        self._canvas = FigureCanvasQTAgg(self._figure)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._canvas)

        self.update_charts([])

    def update_charts(self, results: Sequence[CheckResult]) -> None:
        """Redraw both dashboard charts from current check results."""
        self._figure.clear()
        ax_donut = self._figure.add_subplot(1, 3, 1)
        ax_bar = self._figure.add_subplot(1, 3, (2, 3))

        self._draw_donut(ax_donut, results)
        self._draw_latency_bars(ax_bar, results)

        self._figure.tight_layout(pad=1.6)
        self._canvas.draw_idle()

    def _draw_donut(self, ax, results: Sequence[CheckResult]) -> None:
        connected = sum(1 for r in results if r.status == CheckStatus.CONNECTED)
        failed = sum(1 for r in results if r.status == CheckStatus.FAILED)
        checking = sum(1 for r in results if r.status == CheckStatus.CHECKING)
        pending = sum(1 for r in results if r.status == CheckStatus.PENDING)

        counts = []
        colors = []
        labels = []

        for label, count, color in (
            ("Connected", connected, "#22C55E"),
            ("Failed", failed, "#EF4444"),
            ("Checking", checking, "#F59E0B"),
            ("Pending", pending, "#CBD5E1"),
        ):
            if count > 0:
                counts.append(count)
                colors.append(color)
                labels.append(f"{label} ({count})")

        if not counts:
            ax.pie([1], colors=["#E2E8F0"], wedgeprops={"width": 0.38, "edgecolor": "white"})
            ax.text(0, 0, "No Data", ha="center", va="center", fontsize=10, color="#64748B", fontweight="bold")
        else:
            ax.pie(
                counts,
                colors=colors,
                startangle=90,
                wedgeprops={"width": 0.38, "edgecolor": "white", "linewidth": 2},
            )
            evaluated = connected + failed
            pct = (connected / evaluated * 100.0) if evaluated > 0 else 0.0
            center_text = f"{pct:.0f}%" if evaluated > 0 else "..."
            ax.text(0, 0.06, center_text, ha="center", va="center", fontsize=15, fontweight="bold", color="#0F172A")
            ax.text(0, -0.22, "Success", ha="center", va="center", fontsize=8.5, color="#64748B")
            ax.legend(
                labels,
                loc="lower center",
                bbox_to_anchor=(0.5, -0.18),
                ncol=2,
                frameon=False,
                fontsize=8,
            )

        ax.set_title("Connectivity Status", fontsize=10.5, fontweight="bold", color="#0F172A", pad=8)

    def _draw_latency_bars(self, ax, results: Sequence[CheckResult]) -> None:
        measured = [r for r in results if r.response_time_ms is not None]
        if not measured:
            ax.text(
                0.5,
                0.5,
                "Run connectivity checks to view response times (ms)",
                ha="center",
                va="center",
                fontsize=9.5,
                color="#64748B",
                transform=ax.transAxes,
            )
            ax.set_xticks([])
            ax.set_yticks([])
            for spine in ax.spines.values():
                spine.set_visible(False)
            ax.set_title("Response Time (ms)", fontsize=10.5, fontweight="bold", color="#0F172A", pad=8)
            return

        # Show top 12 slowest/most recent servers to keep chart legible
        measured_sorted = sorted(measured, key=lambda r: r.response_time_ms or 0.0)[-12:]
        names = [r.server_name for r in measured_sorted]
        times = [r.response_time_ms or 0.0 for r in measured_sorted]
        bar_colors = [
            "#22C55E" if r.status == CheckStatus.CONNECTED else "#EF4444"
            for r in measured_sorted
        ]

        bars = ax.barh(names, times, color=bar_colors, height=0.58)
        ax.set_xlabel("Response Time (ms)", fontsize=8.5, color="#475569")
        ax.tick_params(axis="both", labelsize=8.5, colors="#334155")
        ax.grid(axis="x", linestyle="--", alpha=0.35, color="#94A3B8")
        ax.set_axisbelow(True)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

        max_val = max(times) if times else 1.0
        ax.set_xlim(0, max_val * 1.18 if max_val > 0 else 10)
        for bar, val in zip(bars, times):
            ax.text(
                val + (max_val * 0.02),
                bar.get_y() + bar.get_height() / 2,
                f"{val:.1f} ms",
                va="center",
                fontsize=8,
                color="#334155",
            )

        ax.set_title("Response Time by Linked Server (ms)", fontsize=10.5, fontweight="bold", color="#0F172A", pad=8)
