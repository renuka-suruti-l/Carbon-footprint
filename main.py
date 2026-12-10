"""CustomTkinter dark-mode desktop GUI for AI CPU Carbon Footprint Analyzer."""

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
    """In PyInstaller --noconsole mode on Windows, sys.stdout/stderr are None.
    Redirect them to a log file so libraries like codecarbon/rich never crash.
    """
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

from database import CarbonDatabase
from engine import REGION_PRESETS, CarbonEngine, TelemetrySample

ctk.set_appearance_mode("light")
ctk.set_default_color_theme("blue")

# Clean White & Blue Palette
BG_DARK = "#f1f5f9"
CARD_BG = "#ffffff"
ROW_ALT_BG = "#f8fafc"
CHART_BG = "#f8fbff"
CARD_BORDER = "#dbe4f0"

ACCENT_CYAN = "#2563eb"
ACCENT_GREEN = "#0284c7"
ACCENT_AMBER = "#0369a1"
ACCENT_VIOLET = "#1d4ed8"
ACCENT_RED = "#dc2626"

TEXT_PRIMARY = "#0f172a"
TEXT_MUTED = "#475569"


class CarbonAnalyzerApp(ctk.CTk):
    """Main desktop application window."""

    POLL_INTERVAL_MS = 2000

    def __init__(self, headless_test: bool = False) -> None:
        super().__init__()
        self.title("AI CPU Carbon Footprint Analyzer")
        self.geometry("1240x820")
        self.minsize(1020, 700)
        self.configure(fg_color=BG_DARK)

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
        self._session_start = time.monotonic()

        self._build_ui()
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
            self, fg_color=CARD_BG, corner_radius=14, border_width=1, border_color=CARD_BORDER
        )
        header.pack(fill="x", padx=18, pady=(16, 10))

        title_col = ctk.CTkFrame(header, fg_color="transparent")
        title_col.pack(side="left", padx=18, pady=14)

        title_row = ctk.CTkFrame(title_col, fg_color="transparent")
        title_row.pack(anchor="w")

        ctk.CTkLabel(
            title_row,
            text="AI CPU Carbon Footprint Analyzer",
            font=ctk.CTkFont(family="Segoe UI", size=21, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).pack(side="left")

        self.live_pill = ctk.CTkLabel(
            title_row,
            text="  ● LIVE  ",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#ffffff",
            fg_color="#2563eb",
            corner_radius=8,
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
        self.hw_subtitle.pack(anchor="w", pady=(4, 0))

        btn_row = ctk.CTkFrame(header, fg_color="transparent")
        btn_row.pack(side="right", padx=18, pady=14)

        ctk.CTkButton(
            btn_row,
            text="Export CSV",
            width=116,
            height=36,
            corner_radius=9,
            fg_color="#eff6ff",
            hover_color="#dbeafe",
            text_color="#1d4ed8",
            border_width=1,
            border_color="#bfdbfe",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._export_csv,
        ).pack(side="left", padx=(0, 10))

        ctk.CTkButton(
            btn_row,
            text="Export PDF Report",
            width=148,
            height=36,
            corner_radius=9,
            fg_color="#2563eb",
            hover_color="#1d4ed8",
            text_color="#ffffff",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._export_pdf,
        ).pack(side="left")

        # Sleek AI Alert & Smart Insights Bar
        self.alert_banner = ctk.CTkFrame(
            self, fg_color="#eff6ff", corner_radius=12, border_width=1, border_color="#93c5fd"
        )
        self.alert_banner.pack(fill="x", padx=18, pady=(0, 10))

        self.alert_badge = ctk.CTkLabel(
            self.alert_banner,
            text=" AI NORMAL ",
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color="#2563eb",
            text_color="#ffffff",
            corner_radius=6,
        )
        self.alert_badge.pack(side="left", padx=(14, 10), pady=9)

        self.alert_title_lbl = ctk.CTkLabel(
            self.alert_banner,
            text="Collecting initial baseline...",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color="#1e3a8a",
        )
        self.alert_title_lbl.pack(side="left", pady=9)

        self.insight_lbl = ctk.CTkLabel(
            self.alert_banner,
            text="IsolationForest + Non-linear TDP (2s polling)",
            font=ctk.CTkFont(size=12),
            text_color="#1d4ed8",
        )
        self.insight_lbl.pack(side="right", padx=16, pady=9)

        # Navigation Tabs
        self.tabs = ctk.CTkTabview(
            self,
            fg_color=BG_DARK,
            segmented_button_fg_color="#e2e8f0",
            segmented_button_selected_color="#2563eb",
            segmented_button_selected_hover_color="#1d4ed8",
            segmented_button_unselected_color="#e2e8f0",
            segmented_button_unselected_hover_color="#cbd5e1",
            text_color="#ffffff",
            text_color_disabled=TEXT_MUTED,
        )
        self.tabs.pack(fill="both", expand=True, padx=18, pady=(0, 14))

        dash_tab = self.tabs.add("  Live Dashboard  ")
        settings_tab = self.tabs.add("  Settings & History  ")

        self._build_dashboard_tab(dash_tab)
        self._build_settings_tab(settings_tab)

    def _build_dashboard_tab(self, parent: ctk.CTkFrame) -> None:
        # KPI Cards Row
        kpi_row = ctk.CTkFrame(parent, fg_color="transparent")
        kpi_row.pack(fill="x", pady=(6, 12))
        kpi_row.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="kpi")

        self.kpi_watts, self.watts_bar = self._make_kpi_card(
            kpi_row, 0, "LIVE WALL POWER", "0.00 W", "CPU: 0.00 W", ACCENT_CYAN, show_bar=True
        )
        self.kpi_cpu, self.cpu_bar = self._make_kpi_card(
            kpi_row, 1, "CPU & RAM LOAD", "0.0 %", "RAM: 0.0 %", ACCENT_GREEN, show_bar=True
        )
        self.kpi_co2, _ = self._make_kpi_card(
            kpi_row,
            2,
            "SESSION CO2",
            "0.0000 g",
            f"Grid ({self.engine.country_iso_code}): {self.engine.grid_intensity_g_kwh:.0f} g/kWh",
            ACCENT_AMBER,
        )
        self.kpi_cost, _ = self._make_kpi_card(
            kpi_row,
            3,
            "ENERGY & COST",
            f"{self.engine.currency}0.0000",
            "0.0000 Wh",
            ACCENT_VIOLET,
        )

        # Main Split: Live Chart (Left) + Top Apps Table (Right)
        body = ctk.CTkFrame(parent, fg_color="transparent")
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(0, weight=3)
        body.grid_columnconfigure(1, weight=2)
        body.grid_rowconfigure(0, weight=1)

        # Left: Matplotlib Live Chart
        chart_card = ctk.CTkFrame(
            body, fg_color=CARD_BG, corner_radius=14, border_width=1, border_color=CARD_BORDER
        )
        chart_card.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        chart_hdr = ctk.CTkFrame(chart_card, fg_color="transparent")
        chart_hdr.pack(fill="x", padx=16, pady=(12, 4))

        ctk.CTkLabel(
            chart_hdr,
            text="Real-Time Power Draw & AI Spike Timeline",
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

        self.fig = Figure(figsize=(6.2, 3.6), dpi=100, facecolor=CARD_BG)
        self.ax = self.fig.add_subplot(111)
        self._style_axes()
        self.fig.subplots_adjust(left=0.11, right=0.97, top=0.92, bottom=0.16)
        self.canvas = FigureCanvasTkAgg(self.fig, master=chart_card)
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=10, pady=(0, 10))

        # Right: Top Energy-Consuming Apps
        apps_card = ctk.CTkFrame(
            body, fg_color=CARD_BG, corner_radius=14, border_width=1, border_color=CARD_BORDER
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

        self.apps_count_lbl = ctk.CTkLabel(
            apps_hdr,
            text="Live per-process share",
            font=ctk.CTkFont(size=11),
            text_color=TEXT_MUTED,
        )
        self.apps_count_lbl.pack(side="right")

        header_row = ctk.CTkFrame(apps_card, fg_color="#eff6ff", corner_radius=8)
        header_row.pack(fill="x", padx=12, pady=(0, 4))
        for text, w in [("Application", 165), ("CPU%", 55), ("Power", 75), ("CO2/hr", 75)]:
            ctk.CTkLabel(
                header_row,
                text=text,
                width=w,
                anchor="w",
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color=TEXT_MUTED,
            ).pack(side="left", padx=6, pady=6)

        self.apps_scroll = ctk.CTkScrollableFrame(apps_card, fg_color="transparent")
        self.apps_scroll.pack(fill="both", expand=True, padx=8, pady=(0, 10))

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
            parent, fg_color=CARD_BG, corner_radius=14, border_width=1, border_color=CARD_BORDER
        )
        card.grid(row=0, column=col, sticky="nsew", padx=5)

        # Colored top accent strip
        strip = ctk.CTkFrame(card, fg_color=accent, height=4, corner_radius=4)
        strip.pack(fill="x", padx=14, pady=(10, 6))

        ctk.CTkLabel(
            card, text=title, font=ctk.CTkFont(size=11, weight="bold"), text_color=TEXT_MUTED
        ).pack(anchor="w", padx=14, pady=(2, 2))

        val_lbl = ctk.CTkLabel(
            card, text=value, font=ctk.CTkFont(size=25, weight="bold"), text_color=accent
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
        container.grid_columnconfigure((0, 1), weight=1)

        # Left: Regional & Hardware Calibration
        cfg_card = ctk.CTkFrame(
            container, fg_color=CARD_BG, corner_radius=14, border_width=1, border_color=CARD_BORDER
        )
        cfg_card.grid(row=0, column=0, sticky="nsew", padx=(0, 8), pady=4)

        ctk.CTkLabel(
            cfg_card,
            text="Regional Grid & Hardware Calibration",
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).pack(anchor="w", padx=18, pady=(16, 12))

        ctk.CTkLabel(cfg_card, text="Grid Region (ISO Code):", text_color=TEXT_MUTED).pack(
            anchor="w", padx=18
        )
        self.region_var = ctk.StringVar(value=self.engine.country_iso_code)
        ctk.CTkOptionMenu(
            cfg_card,
            values=list(REGION_PRESETS.keys()),
            variable=self.region_var,
            fg_color="#2563eb",
            button_color="#1d4ed8",
            button_hover_color="#1e40af",
            text_color="#ffffff",
            command=self._on_region_preview,
        ).pack(anchor="w", padx=18, pady=(4, 4))

        self.region_preview_lbl = ctk.CTkLabel(
            cfg_card,
            text=self._format_region_preview(self.engine.country_iso_code),
            font=ctk.CTkFont(size=11),
            text_color=ACCENT_CYAN,
        )
        self.region_preview_lbl.pack(anchor="w", padx=18, pady=(0, 12))

        ctk.CTkLabel(
            cfg_card, text=f"Electricity Cost ({self.engine.currency}/kWh):", text_color=TEXT_MUTED
        ).pack(anchor="w", padx=18)
        self.cost_entry = ctk.CTkEntry(cfg_card, width=200, fg_color="#f8fafc", border_color=CARD_BORDER, text_color=TEXT_PRIMARY)
        self.cost_entry.insert(0, str(self.engine.kwh_cost))
        self.cost_entry.pack(anchor="w", padx=18, pady=(4, 12))

        ctk.CTkLabel(cfg_card, text="PSU Efficiency (0.50 - 1.00):", text_color=TEXT_MUTED).pack(
            anchor="w", padx=18
        )
        self.psu_entry = ctk.CTkEntry(cfg_card, width=200, fg_color="#f8fafc", border_color=CARD_BORDER, text_color=TEXT_PRIMARY)
        self.psu_entry.insert(0, str(self.engine.psu_efficiency))
        self.psu_entry.pack(anchor="w", padx=18, pady=(4, 12))

        ctk.CTkLabel(cfg_card, text="CPU TDP Override (Watts):", text_color=TEXT_MUTED).pack(
            anchor="w", padx=18
        )
        self.tdp_entry = ctk.CTkEntry(cfg_card, width=200, fg_color="#f8fafc", border_color=CARD_BORDER, text_color=TEXT_PRIMARY)
        self.tdp_entry.insert(0, str(self.engine.tdp_watts))
        self.tdp_entry.pack(anchor="w", padx=18, pady=(4, 18))

        ctk.CTkButton(
            cfg_card,
            text="Apply & Save Settings",
            height=36,
            fg_color="#2563eb",
            hover_color="#1d4ed8",
            text_color="#ffffff",
            font=ctk.CTkFont(weight="bold"),
            command=self._apply_settings,
        ).pack(anchor="w", padx=18, pady=(0, 18))

        # Right: Historical SQLite Summary
        hist_card = ctk.CTkFrame(
            container, fg_color=CARD_BG, corner_radius=14, border_width=1, border_color=CARD_BORDER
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

        ctk.CTkButton(
            hist_card,
            text="Refresh Summary",
            height=36,
            fg_color="#eff6ff",
            hover_color="#dbeafe",
            text_color="#1d4ed8",
            border_width=1,
            border_color="#bfdbfe",
            font=ctk.CTkFont(weight="bold"),
            command=self._load_historical_summary,
        ).pack(anchor="w", padx=18, pady=(0, 18))

    def _format_region_preview(self, code: str) -> str:
        name, grid, curr, cost = REGION_PRESETS.get(code, REGION_PRESETS["IND"])
        return f"{name} • {grid:.0f} gCO2eq/kWh • Default {curr}{cost:.2f}/kWh"

    def _on_region_preview(self, code: str) -> None:
        self.region_preview_lbl.configure(text=self._format_region_preview(code))

    def _style_axes(self) -> None:
        self.ax.set_facecolor(CHART_BG)
        self.ax.tick_params(colors=TEXT_MUTED, labelsize=9)
        self.ax.spines["top"].set_visible(False)
        self.ax.spines["right"].set_visible(False)
        self.ax.spines["left"].set_color(CARD_BORDER)
        self.ax.spines["bottom"].set_color(CARD_BORDER)
        self.ax.set_ylabel("Watts (W)", color=TEXT_MUTED, fontsize=9)
        self.ax.set_xlabel("Samples (2s interval)", color=TEXT_MUTED, fontsize=9)
        self.ax.grid(True, axis="y", linestyle="--", alpha=0.22, color="#475569")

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
        # Update KPI Cards & Progress Bars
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
            self.alert_banner.configure(fg_color="#fef2f2", border_color=ACCENT_RED)
            self.alert_badge.configure(text=" ▲ AI SPIKE ", fg_color=ACCENT_RED, text_color="#ffffff")
            self.alert_title_lbl.configure(text=s.ai_status, text_color="#991b1b")
            self.insight_lbl.configure(
                text=s.insights[0] if s.insights else "Abnormal wattage surge detected!",
                text_color="#b91c1c",
            )
        else:
            self.alert_banner.configure(fg_color="#eff6ff", border_color="#93c5fd")
            self.alert_badge.configure(text=" AI NORMAL ", fg_color="#2563eb", text_color="#ffffff")
            self.alert_title_lbl.configure(
                text=f"Power baseline healthy ({len(self._watts_history)}/60 samples)",
                text_color="#1e3a8a",
            )
            self.insight_lbl.configure(
                text=s.insights[0] if s.insights else "System power draw within normal baseline.",
                text_color="#1d4ed8",
            )

        # Update Live Chart
        self.ax.clear()
        self._style_axes()
        if self._watts_history:
            xs = list(range(len(self._watts_history)))
            ys = list(self._watts_history)
            avg_w = sum(ys) / len(ys)
            peak_w = max(ys)
            self.chart_stats_lbl.configure(text=f"Avg: {avg_w:.1f} W   |   Peak: {peak_w:.1f} W")

            self.ax.plot(xs, ys, color=ACCENT_CYAN, linewidth=2.2, label="Wall Power (W)")
            self.ax.fill_between(xs, ys, color=ACCENT_CYAN, alpha=0.16)
            self.ax.axhline(avg_w, color=TEXT_MUTED, linestyle=":", linewidth=1.1, label=f"Avg ({avg_w:.1f}W)")

            spike_x = [x for x, sp in zip(xs, self._spike_history) if sp]
            spike_y = [y for y, sp in zip(ys, self._spike_history) if sp]
            if spike_x:
                self.ax.scatter(spike_x, spike_y, color=ACCENT_RED, zorder=5, s=50, label="AI Spike")
            self.ax.set_ylim(0, max(peak_w * 1.28, 25.0))
            self.ax.legend(
                loc="upper left",
                facecolor=CARD_BG,
                edgecolor=CARD_BORDER,
                labelcolor=TEXT_PRIMARY,
                fontsize=8,
            )
        self.fig.subplots_adjust(left=0.11, right=0.97, top=0.92, bottom=0.16)
        self.canvas.draw_idle()

        # Update Top Apps Table
        for child in self.apps_scroll.winfo_children():
            child.destroy()

        if not s.top_apps:
            ctk.CTkLabel(
                self.apps_scroll, text="No active processes above threshold.", text_color=TEXT_MUTED
            ).pack(pady=16)
        else:
            for idx, app in enumerate(s.top_apps):
                bg = "#ffffff" if idx % 2 == 0 else "#f1f5f9"
                row = ctk.CTkFrame(self.apps_scroll, fg_color=bg, corner_radius=8)
                row.pack(fill="x", pady=2)
                label = f"{app.app_name} (×{app.subprocess_count})" if app.subprocess_count > 1 else app.app_name
                ctk.CTkLabel(
                    row, text=label[:22], width=165, anchor="w", font=ctk.CTkFont(size=12, weight="bold")
                ).pack(side="left", padx=6, pady=6)
                ctk.CTkLabel(
                    row, text=f"{app.cpu_percent:.1f}%", width=55, anchor="w", font=ctk.CTkFont(size=12), text_color=TEXT_MUTED
                ).pack(side="left", padx=6)
                ctk.CTkLabel(
                    row,
                    text=f"{app.watts:.2f} W",
                    width=75,
                    anchor="w",
                    font=ctk.CTkFont(size=12, weight="bold"),
                    text_color=ACCENT_CYAN,
                ).pack(side="left", padx=6)
                ctk.CTkLabel(
                    row,
                    text=f"{app.co2_grams_per_hour:.1f} g",
                    width=75,
                    anchor="w",
                    font=ctk.CTkFont(size=12),
                    text_color=ACCENT_AMBER,
                ).pack(side="left", padx=6)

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
