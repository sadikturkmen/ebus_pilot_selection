from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ebus_pilot.slope import compute_slope_segments, haversine_distance_m, resample_shape, summarize_shape


class SlopeTests(unittest.TestCase):
    def test_haversine_one_degree_at_equator(self) -> None:
        distance = haversine_distance_m(0, 0, 0, 1)
        self.assertTrue(math.isclose(distance, 111_195, rel_tol=0.002))

    def test_resample_shape_every_100_meters(self) -> None:
        points = pd.DataFrame(
            {
                "shape_id": ["A", "A"],
                "shape_pt_sequence": [1, 2],
                "shape_pt_lat": [0.0, 0.0],
                "shape_pt_lon": [0.0, 0.0027],
            }
        )
        sampled = resample_shape(points, interval_m=100)
        self.assertGreaterEqual(len(sampled), 4)
        self.assertAlmostEqual(sampled["distance_m"].iloc[0], 0.0)
        self.assertAlmostEqual(sampled["distance_m"].iloc[1], 100.0)
        self.assertAlmostEqual(sampled["distance_m"].iloc[-1], sampled["distance_m"].max())

    def test_slope_metrics_from_known_elevations(self) -> None:
        sampled = pd.DataFrame(
            {
                "shape_id": ["A", "A", "A", "A"],
                "sample_index": [0, 1, 2, 3],
                "shape_pt_lat": [41.0, 41.0, 41.0, 41.0],
                "shape_pt_lon": [29.0, 29.001, 29.002, 29.003],
                "distance_m": [0.0, 100.0, 200.0, 300.0],
                "elevation_m": [0.0, 8.0, 3.0, 15.0],
            }
        )
        segments = compute_slope_segments(sampled, "A")
        metrics = summarize_shape("A", sampled, segments)
        self.assertEqual(metrics["total_climb_m"], 20.0)
        self.assertEqual(metrics["total_descent_m"], 5.0)
        self.assertEqual(metrics["max_positive_grade_percent"], 12.0)
        self.assertEqual(metrics["avg_positive_grade_percent"], 10.0)
        self.assertEqual(metrics["length_over_6_percent_km"], 0.2)
        self.assertEqual(metrics["length_over_10_percent_km"], 0.1)


if __name__ == "__main__":
    unittest.main()
