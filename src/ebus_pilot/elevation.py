from __future__ import annotations

import json
import logging
import math
import time
from pathlib import Path
from typing import Callable, Sequence

import requests

Coordinate = tuple[float, float]
ElevationValue = float | None
Provider = Callable[..., list[ElevationValue]]


def opentopodata_provider(
    coords: Sequence[Coordinate],
    dataset: str = "aster30m",
    base_url: str = "https://api.opentopodata.org",
    timeout: float = 30.0,
    interpolation: str = "bilinear",
    session: requests.Session | None = None,
) -> list[ElevationValue]:
    if not coords:
        return []
    http = session or requests.Session()
    response = http.post(
        f"{base_url.rstrip('/')}/v1/{dataset}",
        json={
            "locations": "|".join(f"{lat:.7f},{lon:.7f}" for lat, lon in coords),
            "interpolation": interpolation,
            "nodata_value": "null",
        },
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("status") != "OK":
        raise RuntimeError(payload.get("error") or f"OpenTopoData status={payload.get('status')}")
    return [_clean_elevation(item.get("elevation")) for item in payload.get("results", [])]


def synthetic_elevation_provider(coords: Sequence[Coordinate], **_: object) -> list[ElevationValue]:
    """Deterministic offline provider used by tests and no-internet demos."""
    return [round((lat - 40.0) * 80 + (lon - 28.0) * 25, 2) for lat, lon in coords]


class ElevationClient:
    def __init__(
        self,
        cache_path: Path,
        provider: Provider = opentopodata_provider,
        dataset: str = "aster30m",
        base_url: str = "https://api.opentopodata.org",
        batch_size: int = 100,
        timeout: float = 30.0,
        interpolation: str = "bilinear",
        request_pause_s: float = 1.0,
        coord_precision: int = 5,
        logger: logging.Logger | None = None,
    ) -> None:
        self.cache_path = cache_path
        self.provider = provider
        self.dataset = dataset
        self.base_url = base_url
        self.batch_size = max(1, min(batch_size, 100))
        self.timeout = timeout
        self.interpolation = interpolation
        self.request_pause_s = max(0.0, request_pause_s)
        self.coord_precision = coord_precision
        self.logger = logger or logging.getLogger(__name__)
        self.session = requests.Session()
        self.cache = self._load_cache()

    def get_elevations(self, coords: Sequence[Coordinate]) -> list[ElevationValue]:
        keys = [self._coord_key(lat, lon) for lat, lon in coords]
        missing: list[tuple[str, Coordinate]] = []
        seen: set[str] = set()
        for key, coord in zip(keys, coords):
            if key not in self.cache and key not in seen:
                missing.append((key, coord))
                seen.add(key)

        for chunk in _chunks(missing, self.batch_size):
            chunk_keys = [key for key, _ in chunk]
            chunk_coords = [coord for _, coord in chunk]
            try:
                values = self.provider(
                    chunk_coords,
                    dataset=self.dataset,
                    base_url=self.base_url,
                    timeout=self.timeout,
                    interpolation=self.interpolation,
                    session=self.session,
                )
            except Exception as exc:  # noqa: BLE001
                self.logger.warning("Elevation request failed for %d points: %s", len(chunk), exc)
                continue
            if len(values) != len(chunk):
                self.logger.warning("Elevation provider returned %d values for %d coordinates", len(values), len(chunk))
                continue
            for key, coord, value in zip(chunk_keys, chunk_coords, values):
                cleaned = _clean_elevation(value)
                self.cache[key] = cleaned
                if cleaned is None:
                    self.logger.warning("Missing elevation for lat=%s lon=%s", coord[0], coord[1])
            self._save_cache()
            if self.request_pause_s:
                time.sleep(self.request_pause_s)

        return [self.cache.get(key) for key in keys]

    def _coord_key(self, lat: float, lon: float) -> str:
        return f"{round(float(lat), self.coord_precision):.{self.coord_precision}f},{round(float(lon), self.coord_precision):.{self.coord_precision}f}"

    def _load_cache(self) -> dict[str, ElevationValue]:
        if not self.cache_path.exists():
            return {}
        try:
            with self.cache_path.open("r", encoding="utf-8") as f:
                payload = json.load(f)
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("Could not read elevation cache %s: %s", self.cache_path, exc)
            return {}
        values = payload.get("values", payload) if isinstance(payload, dict) else {}
        return {str(key): _clean_elevation(value) for key, value in values.items()} if isinstance(values, dict) else {}

    def _save_cache(self) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "dataset": self.dataset,
            "coord_precision": self.coord_precision,
            "values": self.cache,
        }
        with self.cache_path.open("w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=True, indent=2, sort_keys=True)


def _clean_elevation(value: object) -> ElevationValue:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(number) or math.isinf(number) else number


def _chunks(items: Sequence[tuple[str, Coordinate]], size: int):
    for start in range(0, len(items), size):
        yield items[start : start + size]
