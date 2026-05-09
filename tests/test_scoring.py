from __future__ import annotations

import sys
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ebus_pilot.scoring import score_pilot_candidates


class ScoringTests(unittest.TestCase):
    def test_weighted_score_prefers_high_demand_short_flat_lines(self) -> None:
        metrics = pd.DataFrame(
            [
                {
                    "line_name": "MR42",
                    "data_status": "ok",
                    "avg_daily_passenger_202409": 12000,
                    "distance_km_bidirectional_stop_shape": 2.0,
                    "avg_positive_grade_percent_mean_directions": 1.0,
                    "directional_stop_count": 18,
                },
                {
                    "line_name": "LONG",
                    "data_status": "ok",
                    "avg_daily_passenger_202409": 8000,
                    "distance_km_bidirectional_stop_shape": 12.0,
                    "avg_positive_grade_percent_mean_directions": 5.0,
                    "directional_stop_count": 60,
                },
                {
                    "line_name": "NO_DENSITY",
                    "data_status": "no_density_data",
                    "avg_daily_passenger_202409": pd.NA,
                    "distance_km_bidirectional_stop_shape": 1.5,
                    "avg_positive_grade_percent_mean_directions": 1.0,
                    "directional_stop_count": 10,
                },
            ]
        )
        scores = score_pilot_candidates(metrics, {"demand": 0.4, "distance": 0.3, "slope": 0.2, "stops": 0.1})
        self.assertEqual(scores.iloc[0]["line_name"], "MR42")
        self.assertEqual(scores.iloc[0]["pilot_rank"], 1)
        self.assertTrue(pd.isna(scores.loc[scores["line_name"] == "NO_DENSITY", "pilot_score"].iloc[0]))
        self.assertEqual(scores.loc[scores["line_name"] == "LONG", "stop_score"].iloc[0], 100.0)


if __name__ == "__main__":
    unittest.main()
