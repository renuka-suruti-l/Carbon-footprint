"""White & Blue Power BI-style CustomTkinter GUI for AI CPU Carbon Footprint Analyzer."""

from __future__ import annotations

import multiprocessing
import os
import queue
import sys
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Optional


def _ensure_std_streams() -> None:
    """Redirect None stdout/stderr in PyInstaller --noconsole mode to a local log file."""
    if sys.stdout is None or sys.stderr is None:
        log_dir = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "CarbonAnalyzerApp"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = open(log_dir / "app.log", "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_file
        if sys.stderr is None:
            sys.stderr = log_file


_ensure_std_streams()

import customtkinter as ctk
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from matplotlib.gridspec import GridSpec

from database import CarbonDatabase
from engine import REGION_PRESETS, CarbonEngine, ProcessPower, TelemetrySample

ctk.set_appearance_mode("light")
ctk.set_default_color_theme("blue")

# White & Blue Power BI Palette
BG_CANVAS = "#f1f5f9"
CARD_BG = "#ffffff"
ROW_ALT_BG = "#f8fafc"
CHART_BG = "#ffffff"
CARD_BORDER = "#dbe4f0"

PBI_BLUE = "#118DFF"
PBI_DARK_BLUE = "#12239E"
PBI_TEAL = "#0284c7"
PBI_AMBER = "#D97706"
PBI_RED = "#D64550"

TEXT_PRIMARY = "#0f172a"
TEXT_MUTED = "#475569"


class CarbonAnalyzerApp(ctk.CTk):
    """Main desktop application window."""

    POLL_INTERVAL_MS = 2000

    def __init__(self, headless_test: bool = False) -> None:
        super().__init__()
        self.title("AI CPU Carbon Footprint Analyzer")
        self.geometry("1260x840")
        self.minsize(1060, 720)
        self.configure(fg_color=BG_CANVAS)

        self.db = CarbonDatabase()
        saved_region = self.db.get_setting("region", "IND")
        saved_psu = float(self.db.get_setting("psu_efficiency", "0.85") or 0.85)
        saved_cost_raw = self.db.get_setting("kwh_cost", "")
        saved_cost = float(saved_cost_raw) if saved_cost_raw else None

        self.engine = CarbonEngine(
            country_iso_code=saved_region,
            psu_efficiency=saved_psu,
            kwh_cost=saved_cost,
        )

        self._sample_queue: queue.Queue[TelemetrySample] = queue.Queue()
        self._stop_event = threading.Event()
        self._watts_history: deque[float] = deque(maxlen=60)
        self._spike_history: deque[bool] = deque(maxlen=60)
        self._latest_apps: list[ProcessPower] = []
        self._session_start = time.monotonic()

        self._build_ui()
        self._load_initial_real_history()
        self._load_historical_summary()

        if not headless_test:
            self._worker = threading.Thread(target=self._poll_loop, daemon=True)
            self._worker.start()
            self.after(200, self._drain_queue)
            self.after(1000, self._update_uptime)

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        # Top Header Bar
        header = ctk.CTkFrame(
            self, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=CARD_BORDER
        )
        header.pack(fill="x", padx=16, pady=(14, 8))
        header.grid_columnconfigure(0, weight=1)
        header.grid_columnconfigure(1, weight=0)

        title_col = ctk.CTkFrame(header, fg_color="transparent")
        title_col.grid(row=0, column=0, sticky="w", padx=16, pady=12)

        title_row = ctk.CTkFrame(title_col, fg_color="transparent")
        title_row.pack(anchor="w")

        ctk.CTkLabel(
            title_row,
            text="AI CPU Carbon Footprint Analyzer",
            font=ctk.CTkFont(family="Segoe UI", size=20, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).pack(side="left")

        self.live_pill = ctk.CTkLabel(
            title_row,
            text="  ● LIVE  ",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#ffffff",
            fg_color=PBI_BLUE,
            corner_radius=6,
        )
        self.live_pill.pack(side="left", padx=(12, 8))

        self.uptime_lbl = ctk.CTkLabel(
            title_row,
            text="Session 00:00:00",
            font=ctk.CTkFont(size=11),
            text_color=TEXT_MUTED,
        )
        self.uptime_lbl.pack(side="left")

        self.hw_subtitle = ctk.CTkLabel(
            title_col,
            text=f"{self.engine.cpu_name}   •   TDP {self.engine.tdp_watts:.0f} W   •   {self.engine.telemetry_source}",
            font=ctk.CTkFont(size=12),
            text_color=TEXT_MUTED,
        )
        self.hw_subtitle.pack(anchor="w", pady=(3, 0))

        # Properly aligned action buttons
        btn_row = ctk.CTkFrame(header, fg_color="transparent")
        btn_row.grid(row=0, column=1, sticky="e", padx=16, pady=12)

        ctk.CTkButton(
            btn_row,
            text="Power BI Export",
            width=128,
            height=34,
            corner_radius=8,
            fg_color="#eff6ff",
            hover_color="#dbeafe",
            text_color=PBI_DARK_BLUE,
            border_width=1,
            border_color="#bfdbfe",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._export_powerbi,
        ).grid(row=0, column=0, padx=(0, 8))

        ctk.CTkButton(
            btn_row,
            text="Export CSV",
            width=108,
            height=34,
            corner_radius=8,
            fg_color="#eff6ff",
            hover_color="#dbeafe",
            text_color="#1d4ed8",
            border_width=1,
            border_color="#bfdbfe",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._export_csv,
        ).grid(row=0, column=1, padx=(0, 8))

        ctk.CTkButton(
            btn_row,
            text="Export PDF",
            width=114,
            height=34,
            corner_radius=8,
            fg_color=PBI_BLUE,
            hover_color="#0b6bcb",
            text_color="#ffffff",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._export_pdf,
        ).grid(row=0, column=2)

        # AI Alert & Smart Insights Bar
        self.alert_banner = ctk.CTkFrame(
            self, fg_color="#eff6ff", corner_radius=10, border_width=1, border_color="#93c5fd"
        )
        self.alert_banner.pack(fill="x", padx=16, pady=(0, 8))

        self.alert_badge = ctk.CTkLabel(
            self.alert_banner,
            text=" AI NORMAL ",
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color=PBI_BLUE,
            text_color="#ffffff",
            corner_radius=6,
        )
        self.alert_badge.pack(side="left", padx=(12, 10), pady=8)

        self.alert_title_lbl = ctk.CTkLabel(
            self.alert_banner,
            text="Waiting for first live hardware sample...",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color="#1e3a8a",
        )
        self.alert_title_lbl.pack(side="left", pady=8)

        self.insight_lbl = ctk.CTkLabel(
            self.alert_banner,
            text="100% live telemetry • No synthetic data",
            font=ctk.CTkFont(size=12),
            text_color="#1d4ed8",
        )
        self.insight_lbl.pack(side="right", padx=14, pady=8)

        # Navigation Tabs
        self.tabs = ctk.CTkTabview(
            self,
            fg_color=BG_CANVAS,
            segmented_button_fg_color="#e2e8f0",
            segmented_button_selected_color=PBI_BLUE,
            segmented_button_selected_hover_color="#0b6bcb",
            segmented_button_unselected_color="#e2e8f0",
            segmented_button_unselected_hover_color="#cbd5e1",
            text_color="#ffffff",
            text_color_disabled=TEXT_MUTED,
        )
        self.tabs.pack(fill="both", expand=True, padx=16, pady=(0, 12))

        dash_tab = self.tabs.add("  Power BI Analytics  ")
        settings_tab = self.tabs.add("  Settings & History  ")

        self._build_dashboard_tab(dash_tab)
        self._build_settings_tab(settings_tab)

    def _build_dashboard_tab(self, parent: ctk.CTkFrame) -> None:
        # KPI Cards Row
        kpi_row = ctk.CTkFrame(parent, fg_color="transparent")
        kpi_row.pack(fill="x", pady=(4, 10))
        kpi_row.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="kpi")

        self.kpi_watts, self.watts_bar = self._make_kpi_card(
            kpi_row, 0, "LIVE WALL POWER", "-- W", "CPU: -- W", PBI_BLUE, show_bar=True
        )
        self.kpi_cpu, self.cpu_bar = self._make_kpi_card(
            kpi_row, 1, "CPU & RAM LOAD", "-- %", "RAM: -- %", PBI_TEAL, show_bar=True
        )
        self.kpi_co2, _ = self._make_kpi_card(
            kpi_row,
            2,
            "SESSION CO2",
            "-- g",
            f"Grid ({self.engine.country_iso_code}): {self.engine.grid_intensity_g_kwh:.0f} g/kWh",
            PBI_AMBER,
        )
        self.kpi_cost, _ = self._make_kpi_card(
            kpi_row,
            3,
            "ENERGY & COST",
            f"{self.engine.currency}--",
            "-- Wh",
            PBI_DARK_BLUE,
        )

        # Main Split: Power BI Multi-Visual Canvas (Left) + Aligned Top Apps Table (Right)
        body = ctk.CTkFrame(parent, fg_color="transparent")
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(0, weight=3)
        body.grid_columnconfigure(1, weight=2)
        body.grid_rowconfigure(0, weight=1)

        # Left: Power BI Dual-Chart Analytics Canvas
        chart_card = ctk.CTkFrame(
            body, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=CARD_BORDER
        )
        chart_card.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        chart_hdr = ctk.CTkFrame(chart_card, fg_color="transparent")
        chart_hdr.pack(fill="x", padx=16, pady=(12, 2))

        ctk.CTkLabel(
            chart_hdr,
            text="Power BI Executive Telemetry Visuals",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).pack(side="left")

        self.chart_stats_lbl = ctk.CTkLabel(
            chart_hdr,
            text="Avg: -- W  |  Peak: -- W",
            font=ctk.CTkFont(size=12),
            text_color=TEXT_MUTED,
        )
        self.chart_stats_lbl.pack(side="right")

        self.fig = Figure(figsize=(6.4, 4.4), dpi=100, facecolor=CARD_BG)
        gs = GridSpec(2, 1, figure=self.fig, height_ratios=[1.3, 1.0], hspace=0.45)
        self.ax_line = self.fig.add_subplot(gs[0, 0])
        self.ax_bar = self.fig.add_subplot(gs[1, 0])
        self.fig.subplots_adjust(left=0.11, right=0.96, top=0.91, bottom=0.11)
        self._draw_powerbi_charts()

        self.canvas = FigureCanvasTkAgg(self.fig, master=chart_card)
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=10, pady=(0, 10))

        # Right: Pixel-Aligned Top Energy-Consuming Apps Table
        apps_card = ctk.CTkFrame(
            body, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=CARD_BORDER
        )
        apps_card.grid(row=0, column=1, sticky="nsew", padx=(8, 0))

        apps_hdr = ctk.CTkFrame(apps_card, fg_color="transparent")
        apps_hdr.pack(fill="x", padx=16, pady=(12, 8))

        ctk.CTkLabel(
            apps_hdr,
            text="Top Energy-Consuming Apps",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).pack(side="left")

        ctk.CTkLabel(
            apps_hdr,
            text="Live Process Breakdown",
            font=ctk.CTkFont(size=11),
            text_color=TEXT_MUTED,
        ).pack(side="right")

        # Shared grid header (matching scrollable row column weights)
        header_row = ctk.CTkFrame(apps_card, fg_color="#eff6ff", corner_radius=8)
        header_row.pack(fill="x", padx=12, pady=(0, 4))
        self._configure_table_grid(header_row)

        for col, (text, anchor) in enumerate(
            [("Application", "w"), ("CPU%", "e"), ("Power", "e"), ("CO2/hr", "e")]
        ):
            ctk.CTkLabel(
                header_row,
                text=text,
                anchor=anchor,
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color=PBI_DARK_BLUE,
            ).grid(row=0, column=col, sticky="ew", padx=8, pady=6)

        # Spacer for scrollbar width alignment
        ctk.CTkLabel(header_row, text="", width=14).grid(row=0, column=4)

        self.apps_scroll = ctk.CTkScrollableFrame(apps_card, fg_color="transparent")
        self.apps_scroll.pack(fill="both", expand=True, padx=10, pady=(0, 10))

    @staticmethod
    def _configure_table_grid(frame: ctk.CTkFrame) -> None:
        frame.grid_columnconfigure(0, weight=4, uniform="appcol")
        frame.grid_columnconfigure(1, weight=1, uniform="appcol")
        frame.grid_columnconfigure(2, weight=2, uniform="appcol")
        frame.grid_columnconfigure(3, weight=2, uniform="appcol")

    def _make_kpi_card(
        self,
        parent: ctk.CTkFrame,
        col: int,
        title: str,
        value: str,
        sub: str,
        accent: str,
        show_bar: bool = False,
    ) -> tuple[tuple[ctk.CTkLabel, ctk.CTkLabel], Optional[ctk.CTkProgressBar]]:
        card = ctk.CTkFrame(
            parent, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=CARD_BORDER
        )
        card.grid(row=0, column=col, sticky="nsew", padx=5)

        strip = ctk.CTkFrame(card, fg_color=accent, height=4, corner_radius=4)
        strip.pack(fill="x", padx=14, pady=(10, 6))

        ctk.CTkLabel(
            card, text=title, font=ctk.CTkFont(size=11, weight="bold"), text_color=TEXT_MUTED
        ).pack(anchor="w", padx=14, pady=(2, 2))

        val_lbl = ctk.CTkLabel(
            card, text=value, font=ctk.CTkFont(size=24, weight="bold"), text_color=accent
        )
        val_lbl.pack(anchor="w", padx=14)

        sub_lbl = ctk.CTkLabel(card, text=sub, font=ctk.CTkFont(size=12), text_color=TEXT_MUTED)
        sub_lbl.pack(anchor="w", padx=14, pady=(2, 8 if show_bar else 14))

        bar: Optional[ctk.CTkProgressBar] = None
        if show_bar:
            bar = ctk.CTkProgressBar(
                card, height=6, corner_radius=4, fg_color="#e2e8f0", progress_color=accent
            )
            bar.set(0.0)
            bar.pack(fill="x", padx=14, pady=(0, 12))

        return (val_lbl, sub_lbl), bar

    def _build_settings_tab(self, parent: ctk.CTkFrame) -> None:
        container = ctk.CTkFrame(parent, fg_color="transparent")
        container.pack(fill="both", expand=True, pady=10)
        container.grid_columnconfigure((0, 1), weight=1, uniform="setcol")
        container.grid_rowconfigure(0, weight=1)

        # Left: Aligned 2-column Grid Form
        cfg_card = ctk.CTkFrame(
            container, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=CARD_BORDER
        )
        cfg_card.grid(row=0, column=0, sticky="nsew", padx=(0, 8), pady=4)
        cfg_card.grid_columnconfigure(0, weight=1)
        cfg_card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            cfg_card,
            text="Regional Grid & Hardware Calibration",
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=18, pady=(16, 14))

        ctk.CTkLabel(cfg_card, text="Grid Region (ISO):", text_color=TEXT_MUTED).grid(
            row=1, column=0, sticky="w", padx=18, pady=8
        )
        self.region_var = ctk.StringVar(value=self.engine.country_iso_code)
        ctk.CTkOptionMenu(
            cfg_card,
            width=210,
            values=list(REGION_PRESETS.keys()),
            variable=self.region_var,
            fg_color=PBI_BLUE,
            button_color=PBI_DARK_BLUE,
            button_hover_color="#1e40af",
            text_color="#ffffff",
            command=self._on_region_preview,
        ).grid(row=1, column=1, sticky="w", padx=18, pady=8)

        self.region_preview_lbl = ctk.CTkLabel(
            cfg_card,
            text=self._format_region_preview(self.engine.country_iso_code),
            font=ctk.CTkFont(size=11),
            text_color=PBI_TEAL,
        )
        self.region_preview_lbl.grid(row=2, column=0, columnspan=2, sticky="w", padx=18, pady=(0, 8))

        ctk.CTkLabel(
            cfg_card, text=f"Electricity Cost ({self.engine.currency}/kWh):", text_color=TEXT_MUTED
        ).grid(row=3, column=0, sticky="w", padx=18, pady=8)
        self.cost_entry = ctk.CTkEntry(
            cfg_card, width=210, fg_color="#f8fafc", border_color=CARD_BORDER, text_color=TEXT_PRIMARY
        )
        self.cost_entry.insert(0, str(self.engine.kwh_cost))
        self.cost_entry.grid(row=3, column=1, sticky="w", padx=18, pady=8)

        ctk.CTkLabel(cfg_card, text="PSU Efficiency (0.50 - 1.00):", text_color=TEXT_MUTED).grid(
            row=4, column=0, sticky="w", padx=18, pady=8
        )
        self.psu_entry = ctk.CTkEntry(
            cfg_card, width=210, fg_color="#f8fafc", border_color=CARD_BORDER, text_color=TEXT_PRIMARY
        )
        self.psu_entry.insert(0, str(self.engine.psu_efficiency))
        self.psu_entry.grid(row=4, column=1, sticky="w", padx=18, pady=8)

        ctk.CTkLabel(cfg_card, text="CPU TDP Override (Watts):", text_color=TEXT_MUTED).grid(
            row=5, column=0, sticky="w", padx=18, pady=8
        )
        self.tdp_entry = ctk.CTkEntry(
            cfg_card, width=210, fg_color="#f8fafc", border_color=CARD_BORDER, text_color=TEXT_PRIMARY
        )
        self.tdp_entry.insert(0, str(self.engine.tdp_watts))
        self.tdp_entry.grid(row=5, column=1, sticky="w", padx=18, pady=8)

        ctk.CTkButton(
            cfg_card,
            text="Apply & Save Settings",
            width=180,
            height=36,
            fg_color=PBI_BLUE,
            hover_color="#0b6bcb",
            text_color="#ffffff",
            font=ctk.CTkFont(weight="bold"),
            command=self._apply_settings,
        ).grid(row=6, column=0, columnspan=2, sticky="w", padx=18, pady=(18, 16))

        # Right: Historical SQLite Summary & Management
        hist_card = ctk.CTkFrame(
            container, fg_color=CARD_BG, corner_radius=12, border_width=1, border_color=CARD_BORDER
        )
        hist_card.grid(row=0, column=1, sticky="nsew", padx=(8, 0), pady=4)

        ctk.CTkLabel(
            hist_card,
            text="All-Time SQLite Telemetry Summary",
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).pack(anchor="w", padx=18, pady=(16, 12))

        self.hist_summary_lbl = ctk.CTkLabel(
            hist_card,
            text="Loading historical database...",
            justify="left",
            font=ctk.CTkFont(family="Consolas", size=13),
            text_color=TEXT_PRIMARY,
        )
        self.hist_summary_lbl.pack(anchor="w", padx=18, pady=(4, 14))

        ctk.CTkLabel(
            hist_card,
            text=f"Database Path:\n{self.db.db_path}",
            justify="left",
            font=ctk.CTkFont(size=11),
            text_color=TEXT_MUTED,
        ).pack(anchor="w", padx=18, pady=(4, 16))

        hist_btns = ctk.CTkFrame(hist_card, fg_color="transparent")
        hist_btns.pack(anchor="w", padx=18, pady=(0, 18))

        ctk.CTkButton(
            hist_btns,
            text="Refresh Summary",
            width=140,
            height=36,
            fg_color="#eff6ff",
            hover_color="#dbeafe",
            text_color=PBI_DARK_BLUE,
            border_width=1,
            border_color="#bfdbfe",
            font=ctk.CTkFont(weight="bold"),
            command=self._load_historical_summary,
        ).grid(row=0, column=0, padx=(0, 10))

        ctk.CTkButton(
            hist_btns,
            text="Clear History",
            width=125,
            height=36,
            fg_color="#fef2f2",
            hover_color="#fee2e2",
            text_color=PBI_RED,
            border_width=1,
            border_color="#fecaca",
            font=ctk.CTkFont(weight="bold"),
            command=self._clear_history,
        ).grid(row=0, column=1)

    def _format_region_preview(self, code: str) -> str:
        name, grid, curr, cost = REGION_PRESETS.get(code, REGION_PRESETS["IND"])
        return f"{name} • {grid:.0f} gCO2eq/kWh • Default {curr}{cost:.2f}/kWh"

    def _on_region_preview(self, code: str) -> None:
        self.region_preview_lbl.configure(text=self._format_region_preview(code))

    def _load_initial_real_history(self) -> None:
        """Load actual recorded SQLite samples (never mock data) so the chart shows real history."""
        recent = self.db.get_recent_samples(limit=60)
        for row in recent:
            w = float(row["wall_watts"])
            sp = bool(row["is_spike"])
            self._watts_history.append(w)
            self._spike_history.append(sp)
            self.engine.history.append(w)
        if self._watts_history:
            self._draw_powerbi_charts()

    def _draw_powerbi_charts(self) -> None:
        """Render Power BI-styled Time-Series Area Chart + Top Apps Horizontal Bar Chart."""
        # 1. Top Visual: Power BI Wall Power Time-Series
        ax1 = self.ax_line
        ax1.clear()
        ax1.set_facecolor(CHART_BG)
        ax1.tick_params(colors=TEXT_MUTED, labelsize=8.5)
        ax1.spines["top"].set_visible(False)
        ax1.spines["right"].set_visible(False)
        ax1.spines["left"].set_color(CARD_BORDER)
        ax1.spines["bottom"].set_color(CARD_BORDER)
        ax1.grid(True, axis="y", linestyle="--", alpha=0.35, color="#CBD5E1")
        ax1.set_title("Wall Power Trend (W) & AI Anomalies", loc="left", fontsize=10, fontweight="bold", color=TEXT_PRIMARY, pad=6)
        ax1.set_ylabel("Watts (W)", fontsize=8.5, color=TEXT_MUTED)

        if self._watts_history:
            xs = list(range(len(self._watts_history)))
            ys = list(self._watts_history)
            avg_w = sum(ys) / len(ys)
            peak_w = max(ys)
            self.chart_stats_lbl.configure(text=f"Avg: {avg_w:.1f} W   |   Peak: {peak_w:.1f} W")

            ax1.plot(xs, ys, color=PBI_BLUE, linewidth=2.2, label="Wall Power (W)")
            ax1.fill_between(xs, ys, color=PBI_BLUE, alpha=0.14)
            ax1.axhline(avg_w, color=PBI_DARK_BLUE, linestyle=":", linewidth=1.1, label=f"Avg ({avg_w:.1f}W)")

            spike_x = [x for x, sp in zip(xs, self._spike_history) if sp]
            spike_y = [y for y, sp in zip(ys, self._spike_history) if sp]
            if spike_x:
                ax1.scatter(spike_x, spike_y, color=PBI_RED, zorder=5, s=45, label="AI Spike")
            ax1.set_ylim(0, max(peak_w * 1.28, 25.0))
            ax1.legend(loc="upper right", frameon=True, facecolor="#ffffff", edgecolor=CARD_BORDER, fontsize=8)
        else:
            ax1.text(0.5, 0.5, "Waiting for live hardware telemetry...", ha="center", va="center", color=TEXT_MUTED, fontsize=9, transform=ax1.transAxes)

        # 2. Bottom Visual: Power BI Horizontal Bar Chart of Top 5 Apps
        ax2 = self.ax_bar
        ax2.clear()
        ax2.set_facecolor(CHART_BG)
        ax2.tick_params(colors=TEXT_MUTED, labelsize=8.5)
        ax2.spines["top"].set_visible(False)
        ax2.spines["right"].set_visible(False)
        ax2.spines["left"].set_color(CARD_BORDER)
        ax2.spines["bottom"].set_color(CARD_BORDER)
        ax2.grid(True, axis="x", linestyle="--", alpha=0.35, color="#CBD5E1")
        ax2.set_title("Power Attribution by Top Applications (W)", loc="left", fontsize=10, fontweight="bold", color=TEXT_PRIMARY, pad=6)

        top5 = self._latest_apps[:5]
        if top5:
            names = [a.app_name[:18] for a in reversed(top5)]
            watts = [a.watts for a in reversed(top5)]
            bars = ax2.barh(names, watts, color=PBI_BLUE, height=0.58)
            max_w = max(watts) if watts else 1.0
            ax2.set_xlim(0, max(max_w * 1.25, 2.0))
            for bar, w_val in zip(bars, watts):
                ax2.text(
                    w_val + max_w * 0.02,
                    bar.get_y() + bar.get_height() / 2,
                    f"{w_val:.2f} W",
                    va="center",
                    ha="left",
                    fontsize=8,
                    fontweight="bold",
                    color=TEXT_PRIMARY,
                )
        else:
            ax2.text(0.5, 0.5, "Sampling active processes...", ha="center", va="center", color=TEXT_MUTED, fontsize=9, transform=ax2.transAxes)

    def _update_uptime(self) -> None:
        if self._stop_event.is_set():
            return
        elapsed = int(time.monotonic() - self._session_start)
        hrs, rem = divmod(elapsed, 3600)
        mins, secs = divmod(rem, 60)
        self.uptime_lbl.configure(text=f"Session {hrs:02d}:{mins:02d}:{secs:02d}")
        self.after(1000, self._update_uptime)

    def _poll_loop(self) -> None:
        threading.Thread(target=self.engine.init_codecarbon, daemon=True).start()
        self._stop_event.wait(0.4)
        while not self._stop_event.is_set():
            try:
                sample = self.engine.get_metrics(top_n=8)
                self.db.log_sample(
                    sample,
                    interval_hours=self.POLL_INTERVAL_MS / 3_600_000.0,
                    grid_g_kwh=self.engine.grid_intensity_g_kwh,
                )
                self._sample_queue.put(sample)
            except Exception as exc:
                print(f"[poll_loop error] {exc}", file=sys.stderr)
            self._stop_event.wait(self.POLL_INTERVAL_MS / 1000.0)

    def _drain_queue(self) -> None:
        latest: Optional[TelemetrySample] = None
        while not self._sample_queue.empty():
            try:
                latest = self._sample_queue.get_nowait()
                self._watts_history.append(latest.wall_watts)
                self._spike_history.append(latest.is_spike)
            except queue.Empty:
                break

        if latest is not None:
            self._render_sample(latest)

        if not self._stop_event.is_set():
            self.after(500, self._drain_queue)

    def _render_sample(self, s: TelemetrySample) -> None:
        self._latest_apps = s.top_apps

        # Update KPI Cards
        self.kpi_watts[0].configure(text=f"{s.wall_watts:.2f} W")
        self.kpi_watts[1].configure(text=f"CPU: {s.cpu_watts:.2f} W")
        if self.watts_bar is not None:
            max_expected = max(self.engine.tdp_watts * 1.25 / self.engine.psu_efficiency, 1.0)
            self.watts_bar.set(min(1.0, max(0.0, s.wall_watts / max_expected)))

        self.kpi_cpu[0].configure(text=f"{s.cpu_percent:.1f} %")
        self.kpi_cpu[1].configure(text=f"RAM: {s.ram_percent:.1f} %")
        if self.cpu_bar is not None:
            self.cpu_bar.set(min(1.0, max(0.0, s.cpu_percent / 100.0)))

        self.kpi_co2[0].configure(text=f"{s.total_co2_grams:.4f} g")
        self.kpi_co2[1].configure(
            text=f"Grid ({self.engine.country_iso_code}): {self.engine.grid_intensity_g_kwh:.0f} g/kWh"
        )

        self.kpi_cost[0].configure(text=f"{self.engine.currency}{s.total_cost:.4f}")
        self.kpi_cost[1].configure(text=f"{s.total_energy_wh:.4f} Wh")

        # Update AI Banner
        if s.is_spike:
            self.alert_banner.configure(fg_color="#fef2f2", border_color=PBI_RED)
            self.alert_badge.configure(text=" ▲ AI SPIKE ", fg_color=PBI_RED, text_color="#ffffff")
            self.alert_title_lbl.configure(text=s.ai_status, text_color="#991b1b")
            self.insight_lbl.configure(
                text=s.insights[0] if s.insights else "Abnormal wattage surge detected!",
                text_color="#b91c1c",
            )
        else:
            self.alert_banner.configure(fg_color="#eff6ff", border_color="#93c5fd")
            self.alert_badge.configure(text=" AI NORMAL ", fg_color=PBI_BLUE, text_color="#ffffff")
            self.alert_title_lbl.configure(
                text=f"Power baseline healthy ({len(self._watts_history)}/60 samples)",
                text_color="#1e3a8a",
            )
            self.insight_lbl.configure(
                text=s.insights[0] if s.insights else "System power draw within normal baseline.",
                text_color="#1d4ed8",
            )

        # Redraw Power BI Charts
        self._draw_powerbi_charts()
        self.fig.subplots_adjust(left=0.14, right=0.96, top=0.91, bottom=0.11)
        self.canvas.draw_idle()

        # Update Pixel-Aligned Top Apps Table
        for child in self.apps_scroll.winfo_children():
            child.destroy()

        if not s.top_apps:
            ctk.CTkLabel(
                self.apps_scroll, text="No active processes above threshold.", text_color=TEXT_MUTED
            ).pack(pady=16)
        else:
            for idx, app in enumerate(s.top_apps):
                bg = "#ffffff" if idx % 2 == 0 else ROW_ALT_BG
                row = ctk.CTkFrame(self.apps_scroll, fg_color=bg, corner_radius=6)
                row.pack(fill="x", pady=2)
                self._configure_table_grid(row)

                label = f"{app.app_name} (×{app.subprocess_count})" if app.subprocess_count > 1 else app.app_name
                ctk.CTkLabel(
                    row, text=label[:24], anchor="w", font=ctk.CTkFont(size=12, weight="bold"), text_color=TEXT_PRIMARY
                ).grid(row=0, column=0, sticky="ew", padx=8, pady=6)
                ctk.CTkLabel(
                    row, text=f"{app.cpu_percent:.1f}%", anchor="e", font=ctk.CTkFont(size=12), text_color=TEXT_MUTED
                ).grid(row=0, column=1, sticky="ew", padx=8)
                ctk.CTkLabel(
                    row, text=f"{app.watts:.2f} W", anchor="e", font=ctk.CTkFont(size=12, weight="bold"), text_color=PBI_BLUE
                ).grid(row=0, column=2, sticky="ew", padx=8)
                ctk.CTkLabel(
                    row, text=f"{app.co2_grams_per_hour:.1f} g", anchor="e", font=ctk.CTkFont(size=12), text_color=PBI_AMBER
                ).grid(row=0, column=3, sticky="ew", padx=8)

    def _apply_settings(self) -> None:
        try:
            region = self.region_var.get()
            cost = float(self.cost_entry.get())
            psu = float(self.psu_entry.get())
            tdp = float(self.tdp_entry.get())
            self.engine.update_settings(
                country_iso_code=region,
                kwh_cost=cost,
                psu_efficiency=psu,
                tdp_watts=tdp,
            )
            self.db.set_setting("region", region)
            self.db.set_setting("kwh_cost", str(cost))
            self.db.set_setting("psu_efficiency", str(psu))
            self.hw_subtitle.configure(
                text=f"{self.engine.cpu_name}   •   TDP {self.engine.tdp_watts:.0f} W   •   {self.engine.telemetry_source}"
            )
            messagebox.showinfo("Settings Saved", "Regional grid and hardware calibration updated.")
        except ValueError:
            messagebox.showerror("Invalid Input", "Please enter valid numeric values for cost, PSU efficiency, and TDP.")

    def _load_historical_summary(self) -> None:
        stats = self.db.get_summary_stats()
        summary_text = (
            f"Recorded Samples:   {stats['sample_count']}\n"
            f"Average Wall Power: {stats['avg_watts']:.2f} W\n"
            f"Peak Wall Power:    {stats['peak_watts']:.2f} W\n"
            f"Total CO2 Logged:   {stats['total_co2_grams']:.4f} gCO2eq\n"
            f"AI Spikes Flagged:  {stats['spike_count']}"
        )
        self.hist_summary_lbl.configure(text=summary_text)

    def _clear_history(self) -> None:
        if messagebox.askyesno("Clear History", "Delete all recorded telemetry history from SQLite?"):
            self.db.clear_history()
            self._watts_history.clear()
            self._spike_history.clear()
            self._draw_powerbi_charts()
            self.canvas.draw_idle()
            self._load_historical_summary()

    def _export_powerbi(self) -> None:
        folder = filedialog.askdirectory(title="Select Folder for Power BI Datasets")
        if folder:
            tel_path, apps_path = self.db.export_powerbi_bundle(Path(folder))
            messagebox.showinfo(
                "Power BI Export Complete",
                f"Power BI-ready datasets exported:\n1. {tel_path.name}\n2. {apps_path.name}\n\nOpen in Power BI Desktop via Get Data -> Text/CSV.",
            )

    def _export_csv(self) -> None:
        default_name = f"carbon_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            initialfile=default_name,
            filetypes=[("CSV files", "*.csv")],
        )
        if path:
            self.db.export_csv(Path(path))
            messagebox.showinfo("Export Complete", f"CSV report saved to:\n{path}")

    def _export_pdf(self) -> None:
        default_name = f"carbon_audit_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
        path = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            initialfile=default_name,
            filetypes=[("PDF files", "*.pdf")],
        )
        if path:
            self.db.export_pdf(
                Path(path),
                cpu_name=self.engine.cpu_name,
                country_code=self.engine.country_iso_code,
                grid_intensity=self.engine.grid_intensity_g_kwh,
            )
            messagebox.showinfo("Export Complete", f"PDF audit report saved to:\n{path}")

    def _on_close(self) -> None:
        self._stop_event.set()
        self.engine.stop()
        self.destroy()


def _acquire_single_instance_mutex() -> object:
    """Prevent accidental duplicate GUI windows on Windows."""
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        mutex = kernel32.CreateMutexW(None, False, "Local\\CarbonFootprintAnalyzerSingleton")
        if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            return None
        return mutex
    return True


def main() -> None:
    multiprocessing.freeze_support()
    _mutex = _acquire_single_instance_mutex()
    if _mutex is None:
        return
    app = CarbonAnalyzerApp()
    app.mainloop()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
