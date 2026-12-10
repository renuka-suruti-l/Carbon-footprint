"""Hardware telemetry, per-app power attribution, and AI spike detection engine."""

from __future__ import annotations

import platform
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np
import psutil

try:
    from sklearn.ensemble import IsolationForest
except Exception:
    IsolationForest = None  # type: ignore[assignment]


class _FallbackAnomalyDetector:
    """Pure-NumPy robust MAD/Z-score spike detector when scipy/sklearn is unavailable."""

    def __init__(self, contamination: float = 0.1, random_state: int = 42) -> None:
        self.contamination = contamination
        self.random_state = random_state

    def fit_predict(self, window: np.ndarray) -> np.ndarray:
        vals = window.reshape(-1)
        if len(vals) < 4:
            return np.ones(len(vals), dtype=int)
        med = float(np.median(vals))
        mad = float(np.median(np.abs(vals - med)))
        scale = max(1.4826 * mad, float(np.std(vals)), 1.0)
        z = (vals - med) / scale
        return np.where(z > 2.2, -1, 1)

try:
    from codecarbon import OfflineEmissionsTracker
except Exception:  # pragma: no cover - optional runtime fallback
    OfflineEmissionsTracker = None  # type: ignore[assignment]


# Curated CPU TDP table (Watts) inspired by reference/WattSeal's estimation.rs
CPU_TDP_TABLE: List[Tuple[str, float]] = [
    # Intel Desktop
    ("i9-14900", 125.0),
    ("i9-13900", 125.0),
    ("i9-12900", 125.0),
    ("i7-14700", 65.0),
    ("i7-13700", 65.0),
    ("i7-12700", 65.0),
    ("i5-14600", 65.0),
    ("i5-13600", 65.0),
    ("i5-12600", 65.0),
    ("i5-14400", 65.0),
    ("i5-13400", 65.0),
    ("i5-12400", 65.0),
    ("i3-14100", 60.0),
    ("i3-13100", 60.0),
    ("i3-12100", 60.0),
    # Intel Mobile
    ("hx", 55.0),
    ("1370p", 28.0),
    ("1360p", 28.0),
    ("1355u", 15.0),
    ("1345u", 15.0),
    ("1335u", 15.0),
    ("1265u", 15.0),
    ("1255u", 15.0),
    ("1235u", 15.0),
    # AMD Desktop
    ("9950x", 170.0),
    ("9900x", 120.0),
    ("9800x3d", 120.0),
    ("9700x", 65.0),
    ("9600x", 65.0),
    ("7950x", 170.0),
    ("7900x", 170.0),
    ("7800x3d", 120.0),
    ("7800x", 105.0),
    ("7700x", 105.0),
    ("7600x", 105.0),
    ("5950x", 105.0),
    ("5900x", 105.0),
    ("5800x3d", 105.0),
    ("5800x", 105.0),
    ("5600x", 65.0),
    # AMD Mobile
    ("7840hs", 35.0),
    ("7840u", 28.0),
    ("6800u", 28.0),
    ("7535hs", 35.0),
    # Apple Silicon
    ("apple m4 max", 100.0),
    ("apple m4 pro", 40.0),
    ("apple m4", 20.0),
    ("apple m3 max", 92.0),
    ("apple m3 pro", 36.0),
    ("apple m3", 15.0),
    ("apple m2 max", 75.0),
    ("apple m2 pro", 30.0),
    ("apple m2", 15.0),
    ("apple m1 max", 60.0),
    ("apple m1 pro", 30.0),
    ("apple m1", 10.0),
]

# Regional grid carbon intensity (gCO2eq / kWh) & default electricity tariff
REGION_PRESETS: Dict[str, Tuple[str, float, str, float]] = {
    "IND": ("India", 708.0, "₹", 7.50),
    "USA": ("United States", 369.0, "$", 0.16),
    "GBR": ("United Kingdom", 207.0, "£", 0.28),
    "DEU": ("Germany", 380.0, "€", 0.39),
    "FRA": ("France", 56.0, "€", 0.25),
    "CHN": ("China", 582.0, "¥", 0.55),
    "BRA": ("Brazil", 98.0, "R$", 0.80),
    "ROU": ("Romania", 265.0, "lei", 1.30),
    "WORLD": ("Global Average", 475.0, "$", 0.15),
}


def detect_cpu_name() -> str:
    """Return a human-readable CPU brand string on Windows/Linux/macOS."""
    if platform.system() == "Windows":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            ) as key:
                name, _ = winreg.QueryValueEx(key, "ProcessorNameString")
                if name and str(name).strip():
                    return " ".join(str(name).split())
        except OSError:
            pass
    proc = platform.processor()
    return proc.strip() if proc else "Unknown CPU"


def lookup_tdp(cpu_name: str, default_tdp: float = 65.0) -> float:
    """Look up CPU TDP in Watts from the processor brand string."""
    lowered = cpu_name.lower()
    for pattern, tdp in CPU_TDP_TABLE:
        if pattern in lowered:
            return tdp
    return default_tdp


def estimate_nonlinear_power(tdp_watts: float, cpu_percent: float) -> float:
    """Estimate CPU power (W) using WattSeal's non-linear u^1.6 utilization curve.

    P = P_idle + (P_peak - P_idle) * u^1.6, where P_idle = 0.2 * TDP and P_peak = 1.25 * TDP.
    """
    u = max(0.0, min(1.0, cpu_percent / 100.0))
    p_idle = tdp_watts * 0.20
    p_peak = tdp_watts * 1.25
    return p_idle + (p_peak - p_idle) * (u ** 1.6)


@dataclass
class ProcessPower:
    """Aggregated power and resource usage for a single application."""

    app_name: str
    cpu_percent: float
    memory_percent: float
    watts: float
    co2_grams_per_hour: float
    subprocess_count: int = 1


@dataclass
class TelemetrySample:
    """Single timestamped telemetry snapshot returned by CarbonEngine."""

    timestamp: float
    cpu_percent: float
    ram_percent: float
    cpu_watts: float
    wall_watts: float
    co2_delta_grams: float
    total_co2_grams: float
    total_energy_wh: float
    total_cost: float
    ai_status: str
    is_spike: bool
    insights: List[str] = field(default_factory=list)
    top_apps: List[ProcessPower] = field(default_factory=list)
    telemetry_source: str = "TDP Estimation"


class CarbonEngine:
    """Hardware telemetry, per-app attribution, and AI spike detection engine."""

    def __init__(
        self,
        country_iso_code: str = "IND",
        tdp_watts: Optional[float] = None,
        psu_efficiency: float = 0.85,
        kwh_cost: Optional[float] = None,
        enable_codecarbon: bool = True,
    ) -> None:
        self.cpu_name = detect_cpu_name()
        self.tdp_watts = tdp_watts if tdp_watts is not None else lookup_tdp(self.cpu_name)
        self.psu_efficiency = max(0.5, min(1.0, psu_efficiency))
        self.country_iso_code = country_iso_code if country_iso_code in REGION_PRESETS else "IND"

        _, grid_g_kwh, currency, default_cost = REGION_PRESETS[self.country_iso_code]
        self.grid_intensity_g_kwh = grid_g_kwh
        self.currency = currency
        self.kwh_cost = kwh_cost if kwh_cost is not None else default_cost

        self.logical_cores = psutil.cpu_count(logical=True) or 1
        self.history: deque[float] = deque(maxlen=60)
        if IsolationForest is not None:
            self.ai_model = IsolationForest(contamination=0.1, random_state=42)
        else:
            self.ai_model = _FallbackAnomalyDetector(contamination=0.1, random_state=42)

        self.total_co2_grams = 0.0
        self.total_energy_wh = 0.0
        self.total_cost = 0.0
        self._last_tick = time.monotonic()
        self._last_cc_kg = 0.0
        self._high_drain_streaks: Dict[str, int] = {}

        self.tracker = None
        self.telemetry_source = "Non-linear TDP Model"
        self._enable_codecarbon = enable_codecarbon

        # Prime psutil CPU counters so the first get_metrics() call has valid deltas
        psutil.cpu_percent(interval=None)
        for proc in psutil.process_iter(["pid"]):
            try:
                proc.cpu_percent(interval=None)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

    def init_codecarbon(self) -> None:
        """Initialize CodeCarbon tracker lazily (safe to call from background thread)."""
        if not self._enable_codecarbon or self.tracker is not None or OfflineEmissionsTracker is None:
            return
        try:
            tracker = OfflineEmissionsTracker(
                country_iso_code=self.country_iso_code,
                save_to_file=False,
                log_level="error",
            )
            tracker.start()
            self.tracker = tracker
            self.telemetry_source = "CodeCarbon + Non-linear TDP"
        except Exception:
            self.tracker = None

    def update_settings(
        self,
        country_iso_code: Optional[str] = None,
        kwh_cost: Optional[float] = None,
        psu_efficiency: Optional[float] = None,
        tdp_watts: Optional[float] = None,
    ) -> None:
        """Update regional tariff, PSU efficiency, or CPU TDP at runtime."""
        if country_iso_code and country_iso_code in REGION_PRESETS:
            self.country_iso_code = country_iso_code
            _, grid_g_kwh, currency, default_cost = REGION_PRESETS[country_iso_code]
            self.grid_intensity_g_kwh = grid_g_kwh
            self.currency = currency
            if kwh_cost is None:
                self.kwh_cost = default_cost
        if kwh_cost is not None and kwh_cost >= 0.0:
            self.kwh_cost = kwh_cost
        if psu_efficiency is not None:
            self.psu_efficiency = max(0.5, min(1.0, psu_efficiency))
        if tdp_watts is not None and tdp_watts > 0.0:
            self.tdp_watts = tdp_watts

    def _detect_anomalies_and_insights(
        self, wall_watts: float, top_apps: List[ProcessPower]
    ) -> Tuple[str, bool, List[str]]:
        """Run IsolationForest on the rolling 60s window and generate rule-based insights."""
        ai_status = "Normal"
        is_spike = False
        insights: List[str] = []

        if len(self.history) >= 15:
            window = np.array(self.history, dtype=float).reshape(-1, 1)
            preds = self.ai_model.fit_predict(window)
            mean_w = float(np.mean(window))
            if preds[-1] == -1 and wall_watts > max(self.tdp_watts * 0.55, mean_w * 1.25):
                is_spike = True
                ai_status = f"High Carbon Spike Detected ({wall_watts:.1f} W vs {mean_w:.1f} W avg)"
                insights.append(
                    f"AI Alert: Sudden power surge ({wall_watts:.1f} W) detected by Isolation Forest."
                )

        # Track sustained high-drain applications (rule-based smart insights)
        active_names = set()
        for app in top_apps:
            if app.watts >= max(8.0, self.tdp_watts * 0.12):
                active_names.add(app.app_name)
                self._high_drain_streaks[app.app_name] = (
                    self._high_drain_streaks.get(app.app_name, 0) + 1
                )
                streak = self._high_drain_streaks[app.app_name]
                if streak >= 15:  # ~30s at 2s polling (or 15 ticks)
                    insights.append(
                        f"Sustained drain: '{app.app_name}' drawing {app.watts:.1f} W ({app.cpu_percent:.1f}% CPU)."
                    )
            else:
                self._high_drain_streaks.pop(app.app_name, None)

        for name in list(self._high_drain_streaks):
            if name not in active_names:
                self._high_drain_streaks.pop(name, None)

        if not insights and top_apps:
            top = top_apps[0]
            insights.append(
                f"Top consumer: {top.app_name} ({top.watts:.1f} W, {top.co2_grams_per_hour:.1f} gCO2/h)."
            )

        return ai_status, is_spike, insights

    def get_metrics(self, top_n: int = 8) -> TelemetrySample:
        """Sample CPU, memory, per-process power attribution, CO2, and AI anomaly state."""
        now_mono = time.monotonic()
        dt_seconds = max(0.1, now_mono - self._last_tick)
        self._last_tick = now_mono

        cpu_total = float(psutil.cpu_percent(interval=None))
        ram_percent = float(psutil.virtual_memory().percent)

        cpu_watts = round(estimate_nonlinear_power(self.tdp_watts, cpu_total), 2)
        wall_watts = round(cpu_watts / self.psu_efficiency, 2)
        self.history.append(wall_watts)

        dt_hours = dt_seconds / 3600.0
        delta_wh = (wall_watts * dt_hours)
        delta_kwh = delta_wh / 1000.0

        # Use CodeCarbon delta when non-zero, otherwise physics-based grid intensity calculation
        cc_delta_grams = 0.0
        if self.tracker is not None:
            try:
                cum_kg = float(self.tracker.flush() or 0.0)
                if cum_kg > self._last_cc_kg:
                    cc_delta_grams = (cum_kg - self._last_cc_kg) * 1000.0
                    self._last_cc_kg = cum_kg
            except Exception:
                pass

        physics_delta_grams = delta_kwh * self.grid_intensity_g_kwh
        co2_delta_grams = cc_delta_grams if cc_delta_grams > 0.0 else physics_delta_grams

        self.total_energy_wh += delta_wh
        self.total_co2_grams += co2_delta_grams
        self.total_cost += delta_kwh * self.kwh_cost

        # Per-process attribution grouped by executable name (normalized across logical cores)
        grouped: Dict[str, ProcessPower] = {}
        raw_sum_pct = 0.0
        raw_entries: List[Tuple[str, float, float]] = []

        for proc in psutil.process_iter(["name", "cpu_percent", "memory_percent"]):
            try:
                info = proc.info
                name = (info.get("name") or "Other").strip()
                if name in ("System Idle Process", "Idle", ""):
                    continue
                raw_pct = float(info.get("cpu_percent") or 0.0)
                norm_pct = raw_pct / self.logical_cores
                mem_pct = float(info.get("memory_percent") or 0.0)
                if norm_pct <= 0.05:
                    continue
                raw_sum_pct += norm_pct
                raw_entries.append((name, norm_pct, mem_pct))
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue

        denom = max(cpu_total, raw_sum_pct, 1.0)
        for name, norm_pct, mem_pct in raw_entries:
            app_watts = (norm_pct / denom) * wall_watts
            app_co2_hr = (app_watts / 1000.0) * self.grid_intensity_g_kwh
            key = name.lower()
            if key in grouped:
                entry = grouped[key]
                entry.cpu_percent += norm_pct
                entry.memory_percent += mem_pct
                entry.watts += app_watts
                entry.co2_grams_per_hour += app_co2_hr
                entry.subprocess_count += 1
            else:
                grouped[key] = ProcessPower(
                    app_name=name,
                    cpu_percent=norm_pct,
                    memory_percent=mem_pct,
                    watts=app_watts,
                    co2_grams_per_hour=app_co2_hr,
                    subprocess_count=1,
                )

        top_apps = sorted(grouped.values(), key=lambda x: x.watts, reverse=True)[:top_n]
        for app in top_apps:
            app.cpu_percent = round(app.cpu_percent, 1)
            app.memory_percent = round(app.memory_percent, 1)
            app.watts = round(app.watts, 2)
            app.co2_grams_per_hour = round(app.co2_grams_per_hour, 2)

        ai_status, is_spike, insights = self._detect_anomalies_and_insights(wall_watts, top_apps)

        return TelemetrySample(
            timestamp=time.time(),
            cpu_percent=round(cpu_total, 1),
            ram_percent=round(ram_percent, 1),
            cpu_watts=cpu_watts,
            wall_watts=wall_watts,
            co2_delta_grams=round(co2_delta_grams, 6),
            total_co2_grams=round(self.total_co2_grams, 4),
            total_energy_wh=round(self.total_energy_wh, 4),
            total_cost=round(self.total_cost, 4),
            ai_status=ai_status,
            is_spike=is_spike,
            insights=insights,
            top_apps=top_apps,
            telemetry_source=self.telemetry_source,
        )

    def stop(self) -> None:
        """Cleanly stop the underlying CodeCarbon tracker if running."""
        if self.tracker is not None:
            try:
                self.tracker.stop()
            except Exception:
                pass
