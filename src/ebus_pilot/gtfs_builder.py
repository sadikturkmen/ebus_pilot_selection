from __future__ import annotations

from collections import OrderedDict
from dataclasses import asdict, dataclass
from pathlib import Path

import pandas as pd

from .data_sources import IettClient, LineMetadata, write_dataframe

ROUTES_COLUMNS = ["route_id", "agency_id", "route_short_name", "route_long_name", "route_type", "route_desc", "route_code"]
TRIPS_COLUMNS = ["trip_id", "route_id", "service_id", "trip_headsign", "direction_id", "shape_id"]
STOPS_COLUMNS = ["stop_id", "stop_name", "stop_lat", "stop_lon", "location_type"]
SHAPES_COLUMNS = ["shape_id", "route_id", "shape_pt_lat", "shape_pt_lon", "shape_pt_sequence"]
METADATA_COLUMNS = ["line_name", "api_line_name", "api_line_length_km", "api_trip_duration_min", "api_tariff"]
ERROR_COLUMNS = ["line_name", "error"]


@dataclass(frozen=True)
class BuildResult:
    routes: pd.DataFrame
    trips: pd.DataFrame
    stops: pd.DataFrame
    shapes: pd.DataFrame
    metadata: pd.DataFrame
    errors: pd.DataFrame


def fetch_and_build_gtfs(
    candidate_lines: list[str],
    output_dir: Path,
    client: IettClient | None = None,
) -> BuildResult:
    client = client or IettClient()
    metadata_by_line: dict[str, LineMetadata] = {}
    stop_sequences: dict[str, list[dict[str, str]]] = {}
    errors: list[dict[str, str]] = []

    for line_code in candidate_lines:
        try:
            metadata_by_line[line_code] = client.get_line_metadata(line_code)
            stop_sequences[line_code] = client.get_stop_sequence(line_code)
        except Exception as exc:  # noqa: BLE001 - batch fetch should continue.
            errors.append({"line_name": line_code, "error": str(exc)})

    result = build_gtfs_tables(candidate_lines, metadata_by_line, stop_sequences, errors)
    write_gtfs_tables(result, output_dir)
    return result


def build_gtfs_tables(
    candidate_lines: list[str],
    metadata_by_line: dict[str, LineMetadata],
    stop_sequences: dict[str, list[dict[str, str]]],
    fetch_errors: list[dict[str, str]] | None = None,
) -> BuildResult:
    routes_rows: list[dict[str, object]] = []
    trips_rows: list[dict[str, object]] = []
    shapes_rows: list[dict[str, object]] = []
    stops = OrderedDict()
    metadata_rows: list[dict[str, object]] = []
    errors = list(fetch_errors or [])

    for line_code in candidate_lines:
        metadata = metadata_by_line.get(line_code, LineMetadata(line_name=line_code))
        if metadata.line_name:
            metadata_rows.append(asdict(metadata))

        stop_rows = stop_sequences.get(line_code, [])
        if not stop_rows:
            if not any(err.get("line_name") == line_code for err in errors):
                errors.append({"line_name": line_code, "error": "no stop sequence returned"})
            continue

        by_direction: dict[str, list[dict[str, str]]] = {}
        for row in stop_rows:
            direction = row.get("YON") or "0"
            by_direction.setdefault(direction, []).append(row)

        for direction, rows in sorted(by_direction.items()):
            clean_rows = [_clean_stop_row(row) for row in rows]
            clean_rows = [row for row in clean_rows if row is not None]
            clean_rows.sort(key=lambda row: row["_seq"])
            if len(clean_rows) < 2:
                errors.append({"line_name": f"{line_code}_{direction}", "error": "fewer than two valid coordinates"})
                continue

            route_id = f"{line_code}_{direction}"
            shape_id = route_id
            direction_id = "0" if direction == "D" else "1" if direction == "G" else direction
            route_name = metadata.api_line_name or line_code
            routes_rows.append(
                {
                    "route_id": route_id,
                    "agency_id": "IETT",
                    "route_short_name": line_code,
                    "route_long_name": route_name,
                    "route_type": "3",
                    "route_desc": f"stop-derived shape; IETT direction={direction}",
                    "route_code": route_id,
                }
            )
            trips_rows.append(
                {
                    "trip_id": f"{route_id}_sample",
                    "route_id": route_id,
                    "service_id": "sample",
                    "trip_headsign": clean_rows[-1].get("YON_ADI") or clean_rows[-1].get("DURAKADI") or "",
                    "direction_id": direction_id,
                    "shape_id": shape_id,
                }
            )

            for seq, row in enumerate(clean_rows, start=1):
                stop_id = row.get("DURAKKODU") or f"{shape_id}_{seq}"
                stops.setdefault(
                    stop_id,
                    {
                        "stop_id": stop_id,
                        "stop_name": row.get("DURAKADI") or "",
                        "stop_lat": row["_lat"],
                        "stop_lon": row["_lon"],
                        "location_type": "0",
                    },
                )
                shapes_rows.append(
                    {
                        "shape_id": shape_id,
                        "route_id": route_id,
                        "shape_pt_lat": row["_lat"],
                        "shape_pt_lon": row["_lon"],
                        "shape_pt_sequence": seq,
                    }
                )

    return BuildResult(
        routes=pd.DataFrame(routes_rows, columns=ROUTES_COLUMNS),
        trips=pd.DataFrame(trips_rows, columns=TRIPS_COLUMNS),
        stops=pd.DataFrame(list(stops.values()), columns=STOPS_COLUMNS),
        shapes=pd.DataFrame(shapes_rows, columns=SHAPES_COLUMNS),
        metadata=pd.DataFrame(metadata_rows, columns=METADATA_COLUMNS),
        errors=pd.DataFrame(errors, columns=ERROR_COLUMNS),
    )


def write_gtfs_tables(result: BuildResult, output_dir: Path) -> None:
    write_dataframe(result.routes, output_dir / "routes.csv")
    write_dataframe(result.trips, output_dir / "trips.csv")
    write_dataframe(result.stops, output_dir / "stops.csv")
    write_dataframe(result.shapes, output_dir / "shapes.csv")
    write_dataframe(result.metadata, output_dir / "line_api_metadata.csv")
    write_dataframe(result.errors, output_dir / "generation_errors.csv")


def _clean_stop_row(row: dict[str, str]) -> dict[str, object] | None:
    try:
        lon = float(row.get("XKOORDINATI", ""))
        lat = float(row.get("YKOORDINATI", ""))
        seq = int(float(row.get("SIRANO", "0")))
    except ValueError:
        return None
    if not (40 <= lat <= 42 and 27 <= lon <= 31):
        return None
    cleaned: dict[str, object] = dict(row)
    cleaned["_lat"] = lat
    cleaned["_lon"] = lon
    cleaned["_seq"] = seq
    return cleaned
