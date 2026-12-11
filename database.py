"""SQLite persistence, settings storage, and audit-ready CSV/PDF carbon report export."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import pandas as pd
from fpdf import FPDF

from engine import TelemetrySample


def default_db_path() -> Path:
    """Return a writable per-user SQLite database path."""
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        base = Path.home() / ".local" / "share"
    app_dir = base / "CarbonAnalyzerApp"
    app_dir.mkdir(parents=True, exist_ok=True)
    return app_dir / "carbon_history.db"


class CarbonDatabase:
    """Thread-safe SQLite store for telemetry samples, app totals, and user settings."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path else default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS telemetry_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    iso_time TEXT NOT NULL,
                    cpu_percent REAL NOT NULL,
                    ram_percent REAL NOT NULL,
                    cpu_watts REAL NOT NULL,
                    wall_watts REAL NOT NULL,
                    co2_delta_grams REAL NOT NULL,
                    is_spike INTEGER NOT NULL DEFAULT 0,
                    ai_status TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_telemetry_ts ON telemetry_samples(ts)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS app_energy_totals (
                    app_name TEXT PRIMARY KEY,
                    last_watts REAL NOT NULL,
                    total_wh REAL NOT NULL,
                    total_co2_grams REAL NOT NULL,
                    last_seen TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def log_sample(self, sample: TelemetrySample, interval_hours: float, grid_g_kwh: float) -> None:
        """Persist a telemetry tick and accumulate per-app energy totals."""
        iso_time = datetime.fromtimestamp(sample.timestamp).strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO telemetry_samples (
                    ts, iso_time, cpu_percent, ram_percent, cpu_watts, wall_watts,
                    co2_delta_grams, is_spike, ai_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sample.timestamp,
                    iso_time,
                    sample.cpu_percent,
                    sample.ram_percent,
                    sample.cpu_watts,
                    sample.wall_watts,
                    sample.co2_delta_grams,
                    1 if sample.is_spike else 0,
                    sample.ai_status,
                ),
            )
            for app in sample.top_apps:
                app_wh = app.watts * interval_hours
                app_co2 = (app_wh / 1000.0) * grid_g_kwh
                conn.execute(
                    """
                    INSERT INTO app_energy_totals (
                        app_name, last_watts, total_wh, total_co2_grams, last_seen
                    ) VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(app_name) DO UPDATE SET
                        last_watts = excluded.last_watts,
                        total_wh = app_energy_totals.total_wh + excluded.total_wh,
                        total_co2_grams = app_energy_totals.total_co2_grams + excluded.total_co2_grams,
                        last_seen = excluded.last_seen
                    """,
                    (app.app_name, app.watts, app_wh, app_co2, iso_time),
                )
            conn.commit()

    def get_setting(self, key: str, default: str = "") -> str:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
            return str(row["value"]) if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )
            conn.commit()

    def get_summary_stats(self) -> Dict[str, Any]:
        """Return aggregate historical metrics across all recorded sessions."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS sample_count,
                    COALESCE(AVG(wall_watts), 0.0) AS avg_watts,
                    COALESCE(MAX(wall_watts), 0.0) AS peak_watts,
                    COALESCE(SUM(co2_delta_grams), 0.0) AS total_co2_grams,
                    COALESCE(SUM(is_spike), 0) AS spike_count
                FROM telemetry_samples
                """
            ).fetchone()
            top_apps = conn.execute(
                """
                SELECT app_name, last_watts, total_wh, total_co2_grams, last_seen
                FROM app_energy_totals
                ORDER BY total_wh DESC
                LIMIT 10
                """
            ).fetchall()
            return {
                "sample_count": int(row["sample_count"]),
                "avg_watts": round(float(row["avg_watts"]), 2),
                "peak_watts": round(float(row["peak_watts"]), 2),
                "total_co2_grams": round(float(row["total_co2_grams"]), 4),
                "spike_count": int(row["spike_count"]),
                "top_apps": [dict(r) for r in top_apps],
            }

    def get_hourly_aggregates(self, limit: int = 24) -> List[Dict[str, Any]]:
        """Return hourly power and CO2 aggregates."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    substr(iso_time, 1, 13) || ':00' AS hour_bucket,
                    ROUND(AVG(wall_watts), 2) AS avg_watts,
                    ROUND(MAX(wall_watts), 2) AS max_watts,
                    ROUND(SUM(co2_delta_grams), 4) AS co2_grams,
                    SUM(is_spike) AS spikes
                FROM telemetry_samples
                GROUP BY hour_bucket
                ORDER BY hour_bucket DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_recent_samples(self, limit: int = 60) -> List[Dict[str, Any]]:
        """Return the most recent real telemetry samples in chronological order."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT ts, iso_time, cpu_percent, ram_percent, cpu_watts, wall_watts,
                       co2_delta_grams, is_spike, ai_status
                FROM telemetry_samples
                ORDER BY ts DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in reversed(rows)]

    def clear_history(self) -> None:
        """Delete all recorded telemetry samples and app totals."""
        with self._connect() as conn:
            conn.execute("DELETE FROM telemetry_samples")
            conn.execute("DELETE FROM app_energy_totals")
            conn.commit()

    def export_powerbi_bundle(self, output_dir: Path) -> tuple[Path, Path]:
        """Export Power BI-ready telemetry and per-app CSV datasets."""
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        telemetry_path = output_dir / "powerbi_telemetry.csv"
        apps_path = output_dir / "powerbi_apps.csv"

        with self._connect() as conn:
            df_tel = pd.read_sql_query(
                """
                SELECT
                    iso_time AS Timestamp,
                    substr(iso_time, 1, 10) AS Date,
                    substr(iso_time, 12, 2) || ':00' AS HourBucket,
                    cpu_percent AS CPU_Percent,
                    ram_percent AS RAM_Percent,
                    cpu_watts AS CPU_Watts,
                    wall_watts AS Wall_Watts,
                    co2_delta_grams AS CO2_Grams,
                    is_spike AS AI_Spike_Flag,
                    ai_status AS AI_Status
                FROM telemetry_samples
                ORDER BY ts ASC
                """,
                conn,
            )
            df_apps = pd.read_sql_query(
                """
                SELECT
                    app_name AS Application,
                    last_watts AS Current_Watts,
                    total_wh AS Total_Energy_Wh,
                    total_co2_grams AS Total_CO2_Grams,
                    last_seen AS Last_Seen
                FROM app_energy_totals
                ORDER BY total_wh DESC
                """,
                conn,
            )
        df_tel.to_csv(telemetry_path, index=False, encoding="utf-8")
        df_apps.to_csv(apps_path, index=False, encoding="utf-8")
        return telemetry_path, apps_path

    def export_csv(self, output_path: Path) -> Path:
        """Export full telemetry history to an audit-ready CSV file."""
        output_path = Path(output_path)
        with self._connect() as conn:
            df = pd.read_sql_query(
                """
                SELECT iso_time, cpu_percent, ram_percent, cpu_watts, wall_watts,
                       co2_delta_grams, is_spike, ai_status
                FROM telemetry_samples
                ORDER BY ts DESC
                """,
                conn,
            )
        df.to_csv(output_path, index=False, encoding="utf-8")
        return output_path

    def export_pdf(
        self,
        output_path: Path,
        cpu_name: str,
        country_code: str,
        grid_intensity: float,
    ) -> Path:
        """Generate an audit-ready PDF carbon footprint summary report."""
        output_path = Path(output_path)
        summary = self.get_summary_stats()
        hourly = self.get_hourly_aggregates(limit=12)

        pdf = FPDF()
        pdf.set_auto_page_break(auto=True, margin=15)
        pdf.add_page()

        # Header
        pdf.set_font("Helvetica", "B", 16)
        pdf.cell(0, 10, "AI CPU Carbon Footprint Analyzer - Audit Report", ln=True)
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(
            0,
            6,
            f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | Region: {country_code} ({grid_intensity:.0f} gCO2eq/kWh)",
            ln=True,
        )
        pdf.cell(0, 6, f"Processor: {cpu_name}", ln=True)
        pdf.ln(4)

        # Summary KPIs
        pdf.set_font("Helvetica", "B", 12)
        pdf.cell(0, 8, "1. Executive Telemetry Summary", ln=True)
        pdf.set_font("Helvetica", "", 10)
        kpis = [
            ("Recorded Samples", str(summary["sample_count"])),
            ("Average Wall Power", f"{summary['avg_watts']:.2f} W"),
            ("Peak Wall Power", f"{summary['peak_watts']:.2f} W"),
            ("Total Carbon Emissions", f"{summary['total_co2_grams']:.4f} gCO2eq"),
            ("AI Anomaly Spikes Flagged", str(summary["spike_count"])),
        ]
        for label, val in kpis:
            pdf.cell(65, 7, label, border=1)
            pdf.cell(60, 7, val, border=1, ln=True)
        pdf.ln(5)

        # Top Energy-Consuming Applications
        pdf.set_font("Helvetica", "B", 12)
        pdf.cell(0, 8, "2. Top Energy-Consuming Applications (All-Time)", ln=True)
        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(65, 7, "Application", border=1)
        pdf.cell(30, 7, "Last (W)", border=1)
        pdf.cell(35, 7, "Energy (Wh)", border=1)
        pdf.cell(40, 7, "CO2 (g)", border=1, ln=True)
        pdf.set_font("Helvetica", "", 9)
        for app in summary["top_apps"]:
            name = str(app["app_name"])[:30]
            pdf.cell(65, 6, name, border=1)
            pdf.cell(30, 6, f"{app['last_watts']:.2f}", border=1)
            pdf.cell(35, 6, f"{app['total_wh']:.4f}", border=1)
            pdf.cell(40, 6, f"{app['total_co2_grams']:.4f}", border=1, ln=True)
        pdf.ln(5)

        # Hourly Breakdown
        pdf.set_font("Helvetica", "B", 12)
        pdf.cell(0, 8, "3. Recent Hourly Breakdown", ln=True)
        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(50, 7, "Hour", border=1)
        pdf.cell(30, 7, "Avg (W)", border=1)
        pdf.cell(30, 7, "Max (W)", border=1)
        pdf.cell(35, 7, "CO2 (g)", border=1)
        pdf.cell(25, 7, "Spikes", border=1, ln=True)
        pdf.set_font("Helvetica", "", 9)
        for row in hourly:
            pdf.cell(50, 6, str(row["hour_bucket"]), border=1)
            pdf.cell(30, 6, f"{row['avg_watts']:.2f}", border=1)
            pdf.cell(30, 6, f"{row['max_watts']:.2f}", border=1)
            pdf.cell(35, 6, f"{row['co2_grams']:.4f}", border=1)
            pdf.cell(25, 6, str(row["spikes"]), border=1, ln=True)

        pdf.output(str(output_path))
        return output_path
