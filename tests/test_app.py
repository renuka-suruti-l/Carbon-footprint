"""Automated unit and integration tests for CarbonEngine, CarbonDatabase, and UI."""

import tempfile
import unittest
from pathlib import Path

from database import CarbonDatabase
from engine import (
    CarbonEngine,
    estimate_nonlinear_power,
    lookup_tdp,
)


class TestCarbonAnalyzer(unittest.TestCase):
    def test_tdp_lookup_and_curve(self) -> None:
        self.assertEqual(lookup_tdp("13th Gen Intel(R) Core(TM) i7-13700K"), 65.0)
        self.assertEqual(lookup_tdp("AMD Ryzen 9 7950X 16-Core Processor"), 170.0)
        self.assertEqual(lookup_tdp("Unknown Exotic CPU"), 65.0)

        idle_w = estimate_nonlinear_power(100.0, 0.0)
        peak_w = estimate_nonlinear_power(100.0, 100.0)
        mid_w = estimate_nonlinear_power(100.0, 50.0)
        self.assertAlmostEqual(idle_w, 20.0, places=2)
        self.assertAlmostEqual(peak_w, 125.0, places=2)
        self.assertTrue(idle_w < mid_w < peak_w)

    def test_engine_metrics_and_ai_spike_detection(self) -> None:
        engine = CarbonEngine(country_iso_code="IND", tdp_watts=65.0, enable_codecarbon=False)
        sample = engine.get_metrics(top_n=5)
        self.assertGreaterEqual(sample.wall_watts, 0.0)
        self.assertGreaterEqual(sample.cpu_percent, 0.0)
        self.assertEqual(sample.ai_status, "Normal")

        # Seed a steady baseline and inject a sudden high spike
        engine.history.clear()
        for _ in range(20):
            engine.history.append(16.0)
        engine.history.append(78.0)
        status, is_spike, insights = engine._detect_anomalies_and_insights(78.0, sample.top_apps)
        self.assertTrue(is_spike)
        self.assertIn("High Carbon Spike Detected", status)
        self.assertTrue(len(insights) >= 1)
        engine.stop()

    def test_database_logging_and_csv_pdf_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            db = CarbonDatabase(db_path=tmp / "test.db")
            engine = CarbonEngine(country_iso_code="IND", tdp_watts=65.0, enable_codecarbon=False)
            sample = engine.get_metrics(top_n=5)
            db.log_sample(sample, interval_hours=2.0 / 3600.0, grid_g_kwh=708.0)

            stats = db.get_summary_stats()
            self.assertEqual(stats["sample_count"], 1)
            self.assertGreater(stats["avg_watts"], 0.0)

            csv_path = db.export_csv(tmp / "report.csv")
            pdf_path = db.export_pdf(
                tmp / "report.pdf",
                cpu_name=engine.cpu_name,
                country_code="IND",
                grid_intensity=708.0,
            )
            self.assertTrue(csv_path.exists() and csv_path.stat().st_size > 20)
            self.assertTrue(pdf_path.exists() and pdf_path.stat().st_size > 500)

            pbi_tel, pbi_apps = db.export_powerbi_bundle(tmp / "powerbi")
            self.assertTrue(pbi_tel.exists() and pbi_apps.exists())
            self.assertEqual(len(db.get_recent_samples(10)), 1)
            db.clear_history()
            self.assertEqual(len(db.get_recent_samples(10)), 0)
            engine.stop()


if __name__ == "__main__":
    unittest.main()
