from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ebus_pilot.cli import main


class IntegrationTests(unittest.TestCase):
    def test_fixture_analyze_report_pipeline_ranks_mr42_first(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        data_dir = repo / "tests" / "fixtures" / "mini_gtfs"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out_dir = tmp_path / "outputs"
            dashboard_dir = out_dir / "dashboard"
            cache_path = tmp_path / "cache.json"

            analyze_code = main(
                [
                    "analyze",
                    "--data",
                    str(data_dir),
                    "--out",
                    str(out_dir),
                    "--cache-path",
                    str(cache_path),
                    "--mock-elevation",
                ]
            )
            self.assertEqual(analyze_code, 0)
            self.assertTrue((out_dir / "route_slope_summary.csv").exists())
            self.assertTrue((out_dir / "line_metrics.csv").exists())

            report_code = main(
                [
                    "report",
                    "--scores",
                    str(out_dir / "pilot_selection_scores.csv"),
                    "--weights",
                    str(repo / "config" / "scoring_weights.yaml"),
                    "--out",
                    str(dashboard_dir),
                    "--score-output",
                    str(out_dir / "pilot_selection_scores.csv"),
                ]
            )
            self.assertEqual(report_code, 0)
            scores = pd.read_csv(out_dir / "pilot_selection_scores.csv")
            self.assertEqual(scores.iloc[0]["line_name"], "MR42")
            self.assertTrue((dashboard_dir / "pilot_selection_dashboard.png").exists())
            self.assertTrue((dashboard_dir / "ebus_pilot_strategy_slide.html").exists())


if __name__ == "__main__":
    unittest.main()
