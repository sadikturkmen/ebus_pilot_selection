from __future__ import annotations

import argparse
import logging
from pathlib import Path

import pandas as pd

from .data_sources import (
    IettClient,
    build_density_from_hourly_transportation,
    load_candidate_lines,
    load_density_summary,
    load_density_summary_from_url,
    load_scoring_config,
    read_table,
    write_dataframe,
)
from .elevation import ElevationClient, synthetic_elevation_provider
from .gtfs_builder import fetch_and_build_gtfs
from .scoring import build_line_metrics, save_scores, score_pilot_candidates
from .slope import analyze_routes
from .visualization import create_report_assets, plot_elevation_profiles


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Istanbul e-bus pilot route selector")
    subparsers = parser.add_subparsers(dest="command", required=True)

    fetch = subparsers.add_parser("fetch", help="Fetch IETT line-stop data and build small GTFS-like tables")
    fetch.add_argument("--config", default="config/candidate_lines.yaml")
    fetch.add_argument("--out", default="data/interim")
    fetch.add_argument("--density-path", default="bus_line_density_202409.csv")
    fetch.add_argument("--density-url", help="Optional prepared density CSV URL from CKAN or another source")
    fetch.add_argument("--hourly-path", help="Optional raw hourly transportation CSV to build density from")
    fetch.add_argument("--request-pause-s", type=float, default=0.05)

    analyze = subparsers.add_parser("analyze", help="Analyze route slope and produce line metrics")
    analyze.add_argument("--data", default="data/interim")
    analyze.add_argument("--out", default="outputs")
    analyze.add_argument("--config", default="config/candidate_lines.yaml")
    analyze.add_argument("--weights", default="config/scoring_weights.yaml")
    analyze.add_argument("--cache-path", default="cache/elevation_cache.json")
    analyze.add_argument("--sample-interval-m", type=float, default=100.0)
    analyze.add_argument("--mock-elevation", action="store_true", help="Use deterministic offline elevations")

    report = subparsers.add_parser("report", help="Score candidates and create dashboard assets")
    report.add_argument("--scores", default="outputs/pilot_selection_scores.csv", help="Existing score CSV, or line_metrics.csv from analyze")
    report.add_argument("--weights", default="config/scoring_weights.yaml")
    report.add_argument("--out", default="outputs/dashboard")
    report.add_argument("--score-output", default="outputs/pilot_selection_scores.csv")

    demo = subparsers.add_parser("demo", help="Run fetch, analyze, and report with default configuration")
    demo.add_argument("--mock-elevation", action="store_true", help="Use deterministic offline elevations")
    demo.add_argument("--fixture", action="store_true", help="Use bundled mini fixture data instead of live fetch")

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if args.command == "fetch":
        return run_fetch(args)
    if args.command == "analyze":
        return run_analyze(args)
    if args.command == "report":
        return run_report(args)
    if args.command == "demo":
        return run_demo(args)
    return 1


def run_demo(args: argparse.Namespace) -> int:
    data_dir = Path("tests/fixtures/mini_gtfs") if args.fixture else Path("data/interim")
    if not args.fixture:
        try:
            run_fetch(
                argparse.Namespace(
                    config="config/candidate_lines.yaml",
                    out=str(data_dir),
                    density_path="bus_line_density_202409.csv",
                    hourly_path=None,
                    density_url=None,
                    request_pause_s=0.05,
                )
            )
        except Exception as exc:  # noqa: BLE001 - demo should fall back to the bundled sample.
            logging.warning("Live fetch failed, using mini fixture data: %s", exc)
            data_dir = Path("tests/fixtures/mini_gtfs")
        else:
            shapes_path = data_dir / "shapes.csv"
            density_path = data_dir / "density.csv"
            if not shapes_path.exists() or read_table(shapes_path).empty:
                logging.warning("Live fetch returned no shape rows, using mini fixture data")
                data_dir = Path("tests/fixtures/mini_gtfs")
            elif not density_path.exists() or read_table(density_path).empty:
                logging.warning("Live fetch returned no density rows, using mini fixture data")
                data_dir = Path("tests/fixtures/mini_gtfs")

    run_analyze(
        argparse.Namespace(
            data=str(data_dir),
            out="outputs",
            config="config/candidate_lines.yaml",
            weights="config/scoring_weights.yaml",
            cache_path="cache/elevation_cache.json",
            sample_interval_m=100.0,
            mock_elevation=args.mock_elevation or data_dir.name == "mini_gtfs",
        )
    )
    return run_report(
        argparse.Namespace(
            scores="outputs/pilot_selection_scores.csv",
            weights="config/scoring_weights.yaml",
            out="outputs/dashboard",
            score_output="outputs/pilot_selection_scores.csv",
        )
    )


def run_fetch(args: argparse.Namespace) -> int:
    lines = load_candidate_lines(Path(args.config))
    output_dir = Path(args.out)
    client = IettClient(request_pause_s=args.request_pause_s)
    result = fetch_and_build_gtfs(lines, output_dir, client=client)
    density = _resolve_density(
        lines,
        Path(args.density_path) if args.density_path else None,
        Path(args.hourly_path) if args.hourly_path else None,
        getattr(args, "density_url", None),
    )
    if density is not None and not density.empty:
        write_dataframe(density, output_dir / "density.csv")
    logging.info("Fetched %d route rows, %d stop rows, %d shape rows", len(result.routes), len(result.stops), len(result.shapes))
    return 0


def run_analyze(args: argparse.Namespace) -> int:
    data_dir = Path(args.data)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    _attach_file_logger(out_dir / "route_slope_analysis.log")
    if args.mock_elevation:
        elevation_client = ElevationClient(
            cache_path=Path(args.cache_path),
            provider=synthetic_elevation_provider,
            request_pause_s=0,
        )
    else:
        elevation_client = ElevationClient(cache_path=Path(args.cache_path))
    route_summary, segments = analyze_routes(data_dir, elevation_client, args.sample_interval_m)
    write_dataframe(route_summary, out_dir / "route_slope_summary.csv")
    write_dataframe(segments, out_dir / "route_slope_segments.csv")
    plot_elevation_profiles(segments, out_dir / "profiles")

    lines = load_candidate_lines(Path(args.config))
    shapes = read_table(data_dir / "shapes.csv")
    routes = read_table(data_dir / "routes.csv")
    metadata = read_table(data_dir / "line_api_metadata.csv") if (data_dir / "line_api_metadata.csv").exists() else pd.DataFrame()
    density = read_table(data_dir / "density.csv") if (data_dir / "density.csv").exists() else pd.DataFrame()
    errors = read_table(data_dir / "generation_errors.csv") if (data_dir / "generation_errors.csv").exists() else pd.DataFrame()
    line_metrics = build_line_metrics(route_summary, shapes, routes, metadata, density, errors, lines)
    write_dataframe(line_metrics, out_dir / "line_metrics.csv")
    config = load_scoring_config(Path(args.weights))
    scores = score_pilot_candidates(line_metrics, config["weights"], config["stop_score_cap"])
    save_scores(scores, out_dir / "pilot_selection_scores.csv")
    return 0


def run_report(args: argparse.Namespace) -> int:
    table = read_table(Path(args.scores))
    if "pilot_score" in table.columns:
        scores = _coerce_report_numbers(table)
    else:
        config = load_scoring_config(Path(args.weights))
        scores = score_pilot_candidates(table, config["weights"], config["stop_score_cap"])
    score_output = Path(args.score_output)
    save_scores(scores, score_output)
    create_report_assets(scores, Path(args.out))
    logging.info("Wrote scores to %s and dashboard assets to %s", score_output, args.out)
    return 0


def _resolve_density(lines: list[str], density_path: Path | None, hourly_path: Path | None, density_url: str | None = None) -> pd.DataFrame | None:
    if density_path and density_path.exists():
        density = load_density_summary(density_path)
        return density[density["line_name"].str.upper().isin(lines)].copy()
    if density_url:
        density = load_density_summary_from_url(density_url)
        return density[density["line_name"].str.upper().isin(lines)].copy()
    if hourly_path and hourly_path.exists():
        return build_density_from_hourly_transportation(hourly_path, lines)
    logging.warning("No density source found; passenger-density columns will be empty")
    return None


def _coerce_report_numbers(scores: pd.DataFrame) -> pd.DataFrame:
    output = scores.copy()
    numeric_cols = [
        "distance_km_bidirectional_stop_shape",
        "total_climb_m_bidirectional",
        "total_descent_m_bidirectional",
        "max_positive_grade_percent_any_direction",
        "avg_positive_grade_percent_mean_directions",
        "length_over_6_percent_km_bidirectional",
        "length_over_10_percent_km_bidirectional",
        "directional_stop_count",
        "unique_stop_count_approx",
        "avg_daily_passage_202409",
        "avg_daily_passenger_202409",
        "demand_score",
        "distance_score",
        "slope_score",
        "stop_score",
        "pilot_score",
        "pilot_rank",
    ]
    for col in numeric_cols:
        if col in output.columns:
            output[col] = pd.to_numeric(output[col], errors="coerce")
    return output


def _attach_file_logger(log_path: Path) -> None:
    root = logging.getLogger()
    resolved = str(log_path.resolve())
    for handler in root.handlers:
        if isinstance(handler, logging.FileHandler) and getattr(handler, "baseFilename", None) == resolved:
            return
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(log_path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root.addHandler(handler)
