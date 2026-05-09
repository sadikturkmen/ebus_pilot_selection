from __future__ import annotations

import logging
import math
from pathlib import Path

import numpy as np
import pandas as pd

from .elevation import ElevationClient

EARTH_RADIUS_M = 6_371_008.8


def haversine_distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    lat1_rad = math.radians(lat1)
    lat2_rad = math.radians(lat2)
    dlat = lat2_rad - lat1_rad
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def read_gtfs_table(path: Path, required_columns: tuple[str, ...] = ()) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"Input file not found: {path}")
    df = pd.read_csv(path, sep=None, engine="python", dtype=str, encoding="utf-8-sig")
    df.columns = [str(col).strip().lstrip("\ufeff").lower() for col in df.columns]
    df = df.apply(lambda col: col.str.strip() if col.dtype == "object" else col)
    missing = [col for col in required_columns if col not in df.columns]
    if missing:
        raise ValueError(f"{path} is missing required columns: {', '.join(missing)}")
    return df


def load_shapes(path: Path) -> pd.DataFrame:
    shapes = read_gtfs_table(path, ("shape_id", "shape_pt_lat", "shape_pt_lon", "shape_pt_sequence"))
    shapes["shape_pt_lat"] = pd.to_numeric(shapes["shape_pt_lat"], errors="coerce")
    shapes["shape_pt_lon"] = pd.to_numeric(shapes["shape_pt_lon"], errors="coerce")
    shapes["shape_pt_sequence"] = pd.to_numeric(shapes["shape_pt_sequence"], errors="coerce")
    return shapes.dropna(subset=["shape_id", "shape_pt_lat", "shape_pt_lon", "shape_pt_sequence"]).sort_values(
        ["shape_id", "shape_pt_sequence"]
    )


def build_route_shape_index(data_dir: Path) -> pd.DataFrame:
    routes = read_gtfs_table(data_dir / "routes.csv", ("route_id",))
    trips = read_gtfs_table(data_dir / "trips.csv", ("route_id", "shape_id"))
    route_cols = [
        col
        for col in ["route_id", "agency_id", "route_short_name", "route_long_name", "route_type", "route_desc", "route_code"]
        if col in routes.columns
    ]
    link_cols = ["route_id", "shape_id"] + (["direction_id"] if "direction_id" in trips.columns else [])
    return trips[link_cols].dropna().drop_duplicates().merge(routes[route_cols].drop_duplicates("route_id"), on="route_id")


def resample_shape(shape_points: pd.DataFrame, interval_m: float = 100.0) -> pd.DataFrame:
    if interval_m <= 0:
        raise ValueError("interval_m must be greater than zero")
    points = shape_points.sort_values("shape_pt_sequence")
    coords = points[["shape_pt_lat", "shape_pt_lon"]].to_numpy(dtype=float)
    shape_id = str(points["shape_id"].iloc[0]) if len(points) else ""
    if len(coords) == 0:
        return pd.DataFrame(columns=["shape_id", "sample_index", "shape_pt_lat", "shape_pt_lon", "distance_m"])
    if len(coords) == 1:
        return pd.DataFrame(
            [{"shape_id": shape_id, "sample_index": 0, "shape_pt_lat": coords[0][0], "shape_pt_lon": coords[0][1], "distance_m": 0.0}]
        )

    segment_distances = np.array(
        [haversine_distance_m(lat1, lon1, lat2, lon2) for (lat1, lon1), (lat2, lon2) in zip(coords[:-1], coords[1:])],
        dtype=float,
    )
    cumulative = np.concatenate(([0.0], np.cumsum(segment_distances)))
    total_distance = float(cumulative[-1])
    if total_distance <= 0:
        return pd.DataFrame(
            [{"shape_id": shape_id, "sample_index": 0, "shape_pt_lat": coords[0][0], "shape_pt_lon": coords[0][1], "distance_m": 0.0}]
        )

    targets = list(np.arange(0.0, total_distance, interval_m))
    if not targets or not math.isclose(targets[-1], total_distance):
        targets.append(total_distance)
    rows = []
    for sample_index, target in enumerate(targets):
        segment_idx = int(np.searchsorted(cumulative, target, side="right") - 1)
        segment_idx = max(0, min(segment_idx, len(segment_distances) - 1))
        segment_distance = segment_distances[segment_idx]
        fraction = 0.0 if segment_distance <= 0 else (target - cumulative[segment_idx]) / segment_distance
        fraction = max(0.0, min(1.0, float(fraction)))
        lat1, lon1 = coords[segment_idx]
        lat2, lon2 = coords[segment_idx + 1]
        rows.append(
            {
                "shape_id": shape_id,
                "sample_index": sample_index,
                "shape_pt_lat": float(lat1 + (lat2 - lat1) * fraction),
                "shape_pt_lon": float(lon1 + (lon2 - lon1) * fraction),
                "distance_m": float(target),
            }
        )
    return pd.DataFrame(rows)


def compute_slope_segments(
    sampled_points: pd.DataFrame,
    shape_id: str,
    logger: logging.Logger | None = None,
) -> pd.DataFrame:
    logger = logger or logging.getLogger(__name__)
    if len(sampled_points) < 2:
        return empty_segments()
    start = sampled_points.iloc[:-1].reset_index(drop=True)
    end = sampled_points.iloc[1:].reset_index(drop=True)
    distance_m = end["distance_m"].to_numpy(dtype=float) - start["distance_m"].to_numpy(dtype=float)
    start_elevation = pd.to_numeric(start.get("elevation_m"), errors="coerce")
    end_elevation = pd.to_numeric(end.get("elevation_m"), errors="coerce")
    valid = (distance_m > 0) & start_elevation.notna().to_numpy() & end_elevation.notna().to_numpy()
    if int((~valid).sum()):
        logger.warning("Shape %s skipped %d invalid segments", shape_id, int((~valid).sum()))
    rows = []
    for idx in np.where(valid)[0]:
        elev_diff = float(end_elevation.iloc[idx] - start_elevation.iloc[idx])
        distance = float(distance_m[idx])
        rows.append(
            {
                "shape_id": shape_id,
                "segment_index": int(idx),
                "start_sample_index": int(start["sample_index"].iloc[idx]),
                "end_sample_index": int(end["sample_index"].iloc[idx]),
                "start_lat": float(start["shape_pt_lat"].iloc[idx]),
                "start_lon": float(start["shape_pt_lon"].iloc[idx]),
                "end_lat": float(end["shape_pt_lat"].iloc[idx]),
                "end_lon": float(end["shape_pt_lon"].iloc[idx]),
                "start_distance_m": float(start["distance_m"].iloc[idx]),
                "end_distance_m": float(end["distance_m"].iloc[idx]),
                "distance_m": distance,
                "start_elevation_m": float(start_elevation.iloc[idx]),
                "end_elevation_m": float(end_elevation.iloc[idx]),
                "elevation_difference_m": elev_diff,
                "grade_percent": float(elev_diff / distance * 100),
            }
        )
    return pd.DataFrame(rows) if rows else empty_segments()


def summarize_shape(shape_id: str, sampled_points: pd.DataFrame, segments: pd.DataFrame) -> dict[str, float | int | str]:
    total_distance_m = float(sampled_points["distance_m"].max()) if len(sampled_points) else 0.0
    expected_segments = max(len(sampled_points) - 1, 0)
    analyzed_distance_m = float(segments["distance_m"].sum()) if len(segments) else 0.0
    if len(segments):
        positive = segments[segments["elevation_difference_m"] > 0]
        total_climb_m = float(positive["elevation_difference_m"].sum())
        total_descent_m = float(-segments.loc[segments["elevation_difference_m"] < 0, "elevation_difference_m"].sum())
        max_positive_grade = float(positive["grade_percent"].max()) if len(positive) else 0.0
        avg_positive_grade = (
            float(np.average(positive["grade_percent"], weights=positive["distance_m"]))
            if len(positive) and positive["distance_m"].sum() > 0
            else 0.0
        )
        length_over_6_m = float(segments.loc[segments["grade_percent"] > 6, "distance_m"].sum())
        length_over_10_m = float(segments.loc[segments["grade_percent"] > 10, "distance_m"].sum())
    else:
        total_climb_m = total_descent_m = max_positive_grade = avg_positive_grade = 0.0
        length_over_6_m = length_over_10_m = 0.0
    return {
        "shape_id": shape_id,
        "sample_count": int(len(sampled_points)),
        "expected_segment_count": int(expected_segments),
        "valid_segment_count": int(len(segments)),
        "skipped_segment_count": int(expected_segments - len(segments)),
        "total_distance_km": round(total_distance_m / 1000, 4),
        "analyzed_distance_km": round(analyzed_distance_m / 1000, 4),
        "total_climb_m": round(total_climb_m, 2),
        "total_descent_m": round(total_descent_m, 2),
        "max_positive_grade_percent": round(max_positive_grade, 2),
        "avg_positive_grade_percent": round(avg_positive_grade, 2),
        "length_over_6_percent_km": round(length_over_6_m / 1000, 4),
        "length_over_10_percent_km": round(length_over_10_m / 1000, 4),
    }


def analyze_routes(
    data_dir: Path,
    elevation_client: ElevationClient,
    sample_interval_m: float = 100.0,
    logger: logging.Logger | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    logger = logger or logging.getLogger(__name__)
    shapes = load_shapes(data_dir / "shapes.csv")
    route_shapes = build_route_shape_index(data_dir)
    shapes_by_id = dict(tuple(shapes.groupby("shape_id", sort=False)))
    summary_rows: list[dict[str, object]] = []
    segment_frames: list[pd.DataFrame] = []
    cache: dict[str, tuple[pd.DataFrame, pd.DataFrame, dict[str, object]]] = {}

    for _, route_row in route_shapes.iterrows():
        shape_id = str(route_row["shape_id"])
        if shape_id not in cache:
            sampled = resample_shape(shapes_by_id[shape_id], sample_interval_m)
            coords = list(zip(sampled["shape_pt_lat"].astype(float), sampled["shape_pt_lon"].astype(float)))
            sampled["elevation_m"] = elevation_client.get_elevations(coords)
            segments = compute_slope_segments(sampled, shape_id, logger)
            metrics = summarize_shape(shape_id, sampled, segments)
            cache[shape_id] = (sampled, segments, metrics)
        _, segments, metrics = cache[shape_id]
        metadata = route_metadata(route_row)
        row = dict(metadata)
        row.update(metrics)
        summary_rows.append(row)
        if not segments.empty:
            segment_copy = segments.copy()
            for key, value in reversed(list(metadata.items())):
                segment_copy.insert(0, key, value)
            segment_frames.append(segment_copy)

    summary = pd.DataFrame(summary_rows)
    segments = pd.concat(segment_frames, ignore_index=True) if segment_frames else empty_segments()
    return summary, segments


def route_metadata(route_row: pd.Series) -> dict[str, object]:
    keys = ["route_id", "agency_id", "route_short_name", "route_long_name", "route_type", "route_desc", "route_code", "direction_id"]
    return {key: route_row.get(key, "") for key in keys if key in route_row.index}


def empty_segments() -> pd.DataFrame:
    return pd.DataFrame(
        columns=[
            "shape_id",
            "segment_index",
            "start_sample_index",
            "end_sample_index",
            "start_lat",
            "start_lon",
            "end_lat",
            "end_lon",
            "start_distance_m",
            "end_distance_m",
            "distance_m",
            "start_elevation_m",
            "end_elevation_m",
            "elevation_difference_m",
            "grade_percent",
        ]
    )
