from __future__ import annotations

import csv
import html
import io
import json
import re
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import pandas as pd
import requests
import yaml
from pandas.errors import EmptyDataError

IETT_BASE_SOAP_URL = "https://api.ibb.gov.tr/iett/ibb/ibb.asmx"
IETT_MASTER_SOAP_URL = "https://api.ibb.gov.tr/iett/UlasimAnaVeri/HatDurakGuzergah.asmx"


@dataclass(frozen=True)
class LineMetadata:
    line_name: str
    api_line_name: str = ""
    api_line_length_km: float | None = None
    api_trip_duration_min: float | None = None
    api_tariff: str = ""


def load_candidate_lines(config_path: Path) -> list[str]:
    payload = _load_yaml(config_path)
    lines = payload.get("candidate_lines", payload if isinstance(payload, list) else [])
    if not isinstance(lines, list):
        raise ValueError(f"{config_path} must contain a candidate_lines list")
    cleaned = [str(item).strip().upper() for item in lines if str(item).strip()]
    if not cleaned:
        raise ValueError(f"No candidate lines found in {config_path}")
    return list(dict.fromkeys(cleaned))


def load_scoring_config(config_path: Path) -> dict[str, Any]:
    payload = _load_yaml(config_path)
    return {
        "weights": payload.get(
            "weights",
            {"demand": 0.4, "distance": 0.3, "slope": 0.2, "stops": 0.1},
        ),
        "stop_score_cap": int(payload.get("stop_score_cap", 50)),
    }


class IettClient:
    def __init__(
        self,
        session: requests.Session | None = None,
        base_soap_url: str = IETT_BASE_SOAP_URL,
        master_soap_url: str = IETT_MASTER_SOAP_URL,
        timeout_s: float = 60.0,
        request_pause_s: float = 0.05,
    ) -> None:
        self.session = session or requests.Session()
        self.base_soap_url = base_soap_url
        self.master_soap_url = master_soap_url
        self.timeout_s = timeout_s
        self.request_pause_s = max(0.0, request_pause_s)

    def get_line_metadata(self, line_code: str) -> LineMetadata:
        text = self._soap_result(
            self.master_soap_url,
            "GetHat_json",
            {"HatKodu": line_code},
        )
        if self.request_pause_s:
            time.sleep(self.request_pause_s)
        rows = json.loads(text) if text else []
        row = rows[0] if rows else {}
        return LineMetadata(
            line_name=line_code,
            api_line_name=str(row.get("SHATADI", "")),
            api_line_length_km=_to_float(row.get("HAT_UZUNLUGU")),
            api_trip_duration_min=_to_float(row.get("SEFER_SURESI")),
            api_tariff=str(row.get("TARIFE", "")),
        )

    def get_stop_sequence(self, line_code: str) -> list[dict[str, str]]:
        text = self._soap_result(
            self.base_soap_url,
            "DurakDetay_GYY_wYonAdi",
            {"hat_kodu": line_code},
        )
        if self.request_pause_s:
            time.sleep(self.request_pause_s)
        if not text:
            return []
        root = ET.fromstring(text)
        rows: list[dict[str, str]] = []
        for table in root.findall(".//Table"):
            rows.append({child.tag: (child.text or "").strip() for child in table})
        return rows

    def _soap_result(self, url: str, method: str, params: dict[str, str]) -> str:
        params_xml = "".join(f"<{key}>{value}</{key}>" for key, value in params.items())
        body = f"""<?xml version="1.0" encoding="utf-8"?>
<soap:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
  <soap:Body><{method} xmlns="http://tempuri.org/">{params_xml}</{method}></soap:Body>
</soap:Envelope>"""
        response = self.session.post(
            url,
            data=body.encode("utf-8"),
            headers={
                "Content-Type": "text/xml; charset=utf-8",
                "SOAPAction": f'"http://tempuri.org/{method}"',
            },
            timeout=self.timeout_s,
        )
        response.raise_for_status()
        match = re.search(fr"<{method}Result>(.*?)</{method}Result>", response.text, flags=re.S)
        return html.unescape(match.group(1)) if match else ""


def read_table(path: Path) -> pd.DataFrame:
    try:
        df = pd.read_csv(path, sep=None, engine="python", dtype=str, encoding="utf-8-sig")
    except EmptyDataError:
        return pd.DataFrame()
    df.columns = [str(col).strip().lstrip("\ufeff") for col in df.columns]
    return df.apply(lambda col: col.str.strip() if col.dtype == "object" else col)


def read_csv_url(url: str, session: requests.Session | None = None, timeout_s: float = 120.0) -> pd.DataFrame:
    http = session or requests.Session()
    response = http.get(url, timeout=timeout_s)
    response.raise_for_status()
    df = pd.read_csv(io.StringIO(response.text), sep=None, engine="python", dtype=str)
    df.columns = [str(col).strip().lstrip("\ufeff") for col in df.columns]
    return df.apply(lambda col: col.str.strip() if col.dtype == "object" else col)


def download_csv(url: str, output_path: Path, session: requests.Session | None = None, timeout_s: float = 120.0) -> Path:
    http = session or requests.Session()
    response = http.get(url, timeout=timeout_s)
    response.raise_for_status()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(response.content)
    return output_path


def load_density_summary(path: Path) -> pd.DataFrame:
    df = read_table(path)
    return clean_density_summary(df, path)


def load_density_summary_from_url(url: str) -> pd.DataFrame:
    df = read_csv_url(url)
    return clean_density_summary(df, url)


def clean_density_summary(df: pd.DataFrame, source: Path | str) -> pd.DataFrame:
    df.columns = [col.lower() for col in df.columns]
    if "line_name" not in df.columns:
        raise ValueError(f"{source} must contain line_name")
    numeric_cols = [
        "rank",
        "total_passage",
        "total_passenger",
        "avg_daily_passage",
        "avg_daily_passenger",
        "observed_station_count",
    ]
    for col in numeric_cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df.drop_duplicates("line_name")


def build_density_from_hourly_transportation(
    path: Path,
    candidate_lines: Iterable[str] | None = None,
    transport_type_id: str = "1",
) -> pd.DataFrame:
    allowed = {line.upper() for line in candidate_lines} if candidate_lines else None
    totals: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "total_passage": 0,
            "total_passenger": 0,
            "dates": set(),
            "stations": set(),
        }
    )
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if str(row.get("transport_type_id", "")).strip() != transport_type_id:
                continue
            line_name = str(row.get("line_name", "")).strip()
            if not line_name:
                continue
            if allowed and line_name.upper() not in allowed:
                continue
            bucket = totals[line_name]
            bucket["total_passage"] += int(row.get("number_of_passage") or 0)
            bucket["total_passenger"] += int(row.get("number_of_passenger") or 0)
            bucket["dates"].add(row.get("transition_date"))
            station = str(row.get("station_poi_desc_cd", "")).strip()
            if station:
                bucket["stations"].add(station)

    rows = []
    for line_name, values in totals.items():
        day_count = max(len(values["dates"]), 1)
        rows.append(
            {
                "line_name": line_name,
                "total_passage": values["total_passage"],
                "total_passenger": values["total_passenger"],
                "avg_daily_passage": values["total_passage"] / day_count,
                "avg_daily_passenger": values["total_passenger"] / day_count,
                "observed_station_count": len(values["stations"]),
            }
        )
    density = pd.DataFrame(rows)
    if density.empty:
        return density
    density = density.sort_values("total_passage", ascending=False).reset_index(drop=True)
    density.insert(0, "rank", density.index + 1)
    return density


def write_dataframe(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False, encoding="utf-8-sig")


def _load_yaml(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _to_float(value: object) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
