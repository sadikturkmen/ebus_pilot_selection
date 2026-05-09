from __future__ import annotations

from pathlib import Path

import pandas as pd


def build_line_metrics(
    route_summary: pd.DataFrame,
    shapes: pd.DataFrame,
    routes: pd.DataFrame,
    metadata: pd.DataFrame | None = None,
    density: pd.DataFrame | None = None,
    errors: pd.DataFrame | None = None,
    candidate_lines: list[str] | None = None,
) -> pd.DataFrame:
    grouped = _group_route_summary(route_summary)
    stop_counts = _stop_counts(shapes, routes)
    base = pd.DataFrame({"line_name": candidate_lines}) if candidate_lines else grouped[["line_name"]].drop_duplicates()
    output = base.merge(grouped, on="line_name", how="left").merge(stop_counts, on="line_name", how="left")
    if metadata is not None and not metadata.empty:
        output = output.merge(_prepare_metadata(metadata), on="line_name", how="left")
    if density is not None and not density.empty:
        output = output.merge(_prepare_density(density), on="line_name", how="left")
    error_map = dict(zip(errors.get("line_name", []), errors.get("error", []))) if errors is not None and not errors.empty else {}
    output["data_status"] = output.apply(_status_for_row, axis=1)
    output["note"] = output["line_name"].map(error_map).fillna("")
    output.loc[(output["data_status"] == "no_density_data") & (output["note"] == ""), "note"] = (
        "route/elevation available, passenger density not found"
    )
    output.loc[(output["data_status"] == "ok") & (output["note"] == ""), "note"] = (
        "route/elevation and passenger density available"
    )
    return output


def score_pilot_candidates(
    line_metrics: pd.DataFrame,
    weights: dict[str, float],
    stop_score_cap: int = 50,
) -> pd.DataFrame:
    output = line_metrics.copy()
    candidates = output[output["data_status"] == "ok"].copy()
    if candidates.empty:
        for col in ["demand_score", "distance_score", "slope_score", "stop_score", "pilot_score", "pilot_rank"]:
            output[col] = pd.NA
        return output

    candidates["demand_score"] = _minmax_high(candidates["avg_daily_passenger_202409"])
    candidates["distance_score"] = _minmax_low(candidates["distance_km_bidirectional_stop_shape"])
    candidates["slope_score"] = _minmax_low(candidates["avg_positive_grade_percent_mean_directions"])
    candidates["stop_score"] = (pd.to_numeric(candidates["directional_stop_count"], errors="coerce").clip(upper=stop_score_cap) / stop_score_cap).fillna(0)
    candidates["pilot_score"] = (
        candidates["demand_score"] * weights["demand"]
        + candidates["distance_score"] * weights["distance"]
        + candidates["slope_score"] * weights["slope"]
        + candidates["stop_score"] * weights["stops"]
    ) * 100
    candidates["pilot_rank"] = candidates["pilot_score"].rank(method="min", ascending=False).astype(int)

    score_cols = ["line_name", "demand_score", "distance_score", "slope_score", "stop_score", "pilot_score", "pilot_rank"]
    output = output.merge(candidates[score_cols], on="line_name", how="left")
    for col in ["demand_score", "distance_score", "slope_score", "stop_score"]:
        output[col] = (output[col] * 100).round(1)
    output["pilot_score"] = output["pilot_score"].round(1)
    return output.sort_values(["pilot_rank", "line_name"], na_position="last")


def save_scores(scores: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    scores.to_csv(path, index=False, encoding="utf-8-sig")


def _group_route_summary(route_summary: pd.DataFrame) -> pd.DataFrame:
    if route_summary.empty:
        return pd.DataFrame(
            columns=[
                "line_name",
                "line_description",
                "analyzed_route_ids",
                "distance_km_bidirectional_stop_shape",
                "total_climb_m_bidirectional",
                "total_descent_m_bidirectional",
                "max_positive_grade_percent_any_direction",
                "avg_positive_grade_percent_mean_directions",
                "length_over_6_percent_km_bidirectional",
                "length_over_10_percent_km_bidirectional",
            ]
        )
    summary = route_summary.copy()
    summary["line_name"] = summary["route_short_name"]
    numeric_cols = [
        "total_distance_km",
        "total_climb_m",
        "total_descent_m",
        "max_positive_grade_percent",
        "avg_positive_grade_percent",
        "length_over_6_percent_km",
        "length_over_10_percent_km",
    ]
    for col in numeric_cols:
        summary[col] = pd.to_numeric(summary[col], errors="coerce")
    return summary.groupby(["line_name", "route_long_name"], as_index=False).agg(
        analyzed_route_ids=("route_id", lambda values: ",".join(values.astype(str))),
        distance_km_bidirectional_stop_shape=("total_distance_km", "sum"),
        total_climb_m_bidirectional=("total_climb_m", "sum"),
        total_descent_m_bidirectional=("total_descent_m", "sum"),
        max_positive_grade_percent_any_direction=("max_positive_grade_percent", "max"),
        avg_positive_grade_percent_mean_directions=("avg_positive_grade_percent", "mean"),
        length_over_6_percent_km_bidirectional=("length_over_6_percent_km", "sum"),
        length_over_10_percent_km_bidirectional=("length_over_10_percent_km", "sum"),
    ).rename(columns={"route_long_name": "line_description"})


def _stop_counts(shapes: pd.DataFrame, routes: pd.DataFrame) -> pd.DataFrame:
    if shapes.empty or routes.empty:
        return pd.DataFrame(columns=["line_name", "directional_stop_count", "unique_stop_count_approx"])
    route_line = routes[["route_id", "route_short_name"]].rename(columns={"route_short_name": "line_name"})
    shape_line = shapes.merge(route_line, on="route_id", how="left")
    directional = shape_line.groupby("line_name").size().reset_index(name="directional_stop_count")
    unique_rows = []
    for line, group in shape_line.groupby("line_name"):
        pairs = set(zip(pd.to_numeric(group["shape_pt_lat"]).round(6), pd.to_numeric(group["shape_pt_lon"]).round(6)))
        unique_rows.append({"line_name": line, "unique_stop_count_approx": len(pairs)})
    return directional.merge(pd.DataFrame(unique_rows), on="line_name", how="left")


def _prepare_metadata(metadata: pd.DataFrame) -> pd.DataFrame:
    return metadata.rename(
        columns={
            "api_line_name": "api_line_description",
            "api_line_length_km": "api_line_length_km_one_direction",
        }
    )


def _prepare_density(density: pd.DataFrame) -> pd.DataFrame:
    return density.rename(
        columns={
            "rank": "density_rank_202409",
            "total_passage": "monthly_passage_202409",
            "total_passenger": "monthly_passenger_202409",
            "avg_daily_passage": "avg_daily_passage_202409",
            "avg_daily_passenger": "avg_daily_passenger_202409",
            "observed_station_count": "observed_station_count_density_file",
        }
    )


def _status_for_row(row: pd.Series) -> str:
    if pd.isna(row.get("distance_km_bidirectional_stop_shape")):
        return "no_route_data"
    if pd.isna(row.get("avg_daily_passenger_202409")):
        return "no_density_data"
    return "ok"


def _minmax_high(series: pd.Series) -> pd.Series:
    values = pd.to_numeric(series, errors="coerce")
    mn, mx = values.min(), values.max()
    if pd.isna(mn) or pd.isna(mx) or mx == mn:
        return pd.Series(1.0, index=values.index)
    return (values - mn) / (mx - mn)


def _minmax_low(series: pd.Series) -> pd.Series:
    return 1 - _minmax_high(series)
