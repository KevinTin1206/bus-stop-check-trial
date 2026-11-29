#!/usr/bin/env python3
"""Prepare OSM public-transport objects for street-level imagery validation.

The script never overwrites source data. It creates:
  - processed_all.csv / processed_all.json
  - checklist_primary.csv
  - checklist_expanded.csv
  - pairing_audit.csv
  - run_summary.json

CSV and GeoJSON work with the Python standard library. GeoPackage and Shapefile
inputs additionally require geopandas.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen


OBJECT_FIELDS = [
    "stop_id",
    "osm_object_id",
    "osm_type",
    "object_type",
    "name",
    "latitude",
    "longitude",
    "country",
    "operator",
    "network",
    "route_ref",
    "osm_shelter",
    "osm_bench",
    "osm_lit",
    "osm_stop_sign",
    "paired_platform_stop_id",
    "paired_platform_distance_m",
    "pairing_status",
    "img_shelter",
    "img_bench",
    "img_lighting_infrastructure",
    "img_visible_stop_sign",
    "image_source",
    "image_date_or_year",
    "validation_status",
    "duplicate_or_same_physical_stop",
    "notes",
    "osm_link",
    "mapillary_link",
    "google_maps_link",
    "source_file",
    "source_layer",
    "image_url",
]

MANUAL_FIELDS = [
    "img_shelter",
    "img_bench",
    "img_lighting_infrastructure",
    "img_visible_stop_sign",
    "image_source",
    "image_date_or_year",
    "validation_status",
    "duplicate_or_same_physical_stop",
    "notes",
    "image_url",
]

ALIASES = {
    "osm_object_id": ["osm_object_id", "osm_id", "osmid", "@id", "id"],
    "osm_type": ["osm_type", "type", "@type"],
    "name": ["name", "stop_name", "local_name"],
    "latitude": ["latitude", "lat", "y", "wgs84_lat"],
    "longitude": ["longitude", "lon", "lng", "x", "wgs84_lon"],
    "country": ["country", "country_code", "iso_a2", "addr:country"],
    "operator": ["operator", "transport_association_or_operator"],
    "network": ["network"],
    "route_ref": ["route_ref", "ref", "local_ref"],
    "shelter": ["shelter", "osm_shelter"],
    "bench": ["bench", "osm_bench"],
    "lit": ["lit", "osm_lit"],
    "stop_sign": ["stop_sign", "osm_stop_sign"],
    "public_transport": ["public_transport"],
    "highway": ["highway"],
}


def clean_key(value: Any) -> str:
    return str(value).strip().lower()


def clean_value(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in {"nan", "none", "null"} else text


def first_value(row: dict[str, Any], logical_name: str) -> str:
    normalized = {clean_key(key): value for key, value in row.items()}
    for alias in ALIASES[logical_name]:
        value = clean_value(normalized.get(clean_key(alias)))
        if value:
            return value
    other_tags = clean_value(normalized.get("other_tags"))
    if other_tags:
        tag_pairs = dict(
            re.findall(r'"?([^",=>]+)"?\s*=>\s*"?([^",]+)"?', other_tags)
        )
        tag_pairs = {clean_key(key): clean_value(value) for key, value in tag_pairs.items()}
        for alias in ALIASES[logical_name]:
            value = tag_pairs.get(clean_key(alias), "")
            if value:
                return value
    return ""


def parse_float(value: Any) -> float | None:
    text = clean_value(value).replace(",", ".")
    try:
        number = float(text)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def normalize_osm_type(value: str, osm_id: str) -> str:
    value = value.lower().strip()
    if value in {"n", "node"}:
        return "node"
    if value in {"w", "way"}:
        return "way"
    if value in {"r", "relation"}:
        return "relation"
    match = re.match(r"^(node|way|relation)[/: -]?(\d+)$", osm_id.lower())
    return match.group(1) if match else "node"


def normalize_osm_id(value: str) -> str:
    match = re.search(r"(\d+)$", value.strip())
    return match.group(1) if match else value.strip()


def classify_object(row: dict[str, Any]) -> str:
    public_transport = first_value(row, "public_transport").lower()
    highway = first_value(row, "highway").lower()
    if public_transport == "platform":
        return "platform"
    if public_transport == "stop_position":
        return "stop_position"
    if highway == "bus_stop":
        return "bus_stop_legacy"
    imported_type = clean_value(row.get("object_type")).lower()
    if imported_type in {"platform", "stop_position", "bus_stop_legacy"}:
        return imported_type
    return "other"


def stable_stop_id(
    object_type: str,
    osm_type: str,
    osm_id: str,
    lat: float,
    lon: float,
) -> str:
    kind = {
        "platform": "PLT",
        "stop_position": "POS",
        "bus_stop_legacy": "BUS",
        "other": "OTH",
    }[object_type]
    if osm_id:
        return f"{kind}-{osm_type[0].upper()}-{osm_id}"
    digest = hashlib.sha1(f"{object_type}|{lat:.7f}|{lon:.7f}".encode()).hexdigest()[:10]
    return f"{kind}-G-{digest}"


def osm_link(osm_type: str, osm_id: str, lat: float, lon: float) -> str:
    if osm_id and osm_type in {"node", "way", "relation"}:
        return f"https://www.openstreetmap.org/{osm_type}/{osm_id}"
    return f"https://www.openstreetmap.org/?mlat={lat:.7f}&mlon={lon:.7f}#map=19/{lat:.7f}/{lon:.7f}"


def mapillary_link(lat: float, lon: float) -> str:
    return f"https://www.mapillary.com/app/?lat={lat:.7f}&lng={lon:.7f}&z=18"


def mapillary_photo_link(value: str) -> str:
    """Accept a capture ID or Mapillary link and keep only the capture identity.

    只接受指定来源的影像链接；不把输入的 HTML 或额外参数送入内嵌窗口。
    """
    value = str(value or "").strip()
    message = "Paste a Mapillary image link containing pKey or image_key, or its numeric image ID."
    if not value or len(value) > 2048:
        raise ValueError(message)
    if re.fullmatch(r"[0-9]{1,30}", value):
        image_key = value
    else:
        try:
            parsed = urlsplit(value)
            if (parsed.scheme != "https" or parsed.hostname not in {"mapillary.com", "www.mapillary.com"}
                    or parsed.username is not None or parsed.password is not None
                    or parsed.port not in {None, 443}
                    or parsed.path not in {"/app", "/app/", "/embed", "/embed/"}):
                raise ValueError(message)
            query = parse_qs(parsed.query, keep_blank_values=True)
            candidates = [item for name in ("pKey", "image_key") for item in query.get(name, [])]
            if len(candidates) != 1:
                raise ValueError(message)
            image_key = candidates[0]
        except (ValueError, TypeError) as exc:
            raise ValueError(message) from exc
    if not re.fullmatch(r"[0-9]{1,30}", image_key) or int(image_key) == 0:
        raise ValueError(message)
    return "https://www.mapillary.com/app/?" + urlencode({"pKey": image_key})


def mapillary_embed_link(value: str) -> str:
    """Build the official capture viewer URL from a validated image identity."""
    photo = urlsplit(mapillary_photo_link(value))
    image_key = parse_qs(photo.query)["pKey"][0]
    return "https://www.mapillary.com/embed?" + urlencode({
        "image_key": image_key, "map_style": "Mapillary streets", "style": "photo",
    })


def osm_embed_link(lat: float, lon: float) -> str:
    """Show the waiting-area location using OSM's embeddable map endpoint."""
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError) as exc:
        raise ValueError("The map needs valid latitude and longitude.") from exc
    if not math.isfinite(lat) or not math.isfinite(lon) or not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError("The map needs valid latitude and longitude.")
    bounds = (max(-180, lon - .003), max(-90, lat - .0015),
              min(180, lon + .003), min(90, lat + .0015))
    bbox = ",".join(f"{value:.7f}" for value in bounds)
    return "https://www.openstreetmap.org/export/embed.html?" + urlencode({
        "bbox": bbox, "layer": "mapnik", "marker": f"{lat},{lon}",
    })


def google_maps_link(lat: float, lon: float) -> str:
    return f"https://www.google.com/maps/search/?api=1&query={lat:.7f},{lon:.7f}"


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius_m = 6_371_008.8
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )
    return radius_m * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def read_csv(path: Path) -> list[dict[str, Any]]:
    return read_csv_text(path.read_text(encoding="utf-8-sig"))


def read_csv_text(text: str) -> list[dict[str, Any]]:
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    return [dict(row) for row in csv.DictReader(io.StringIO(text), dialect=dialect)]


def geojson_coordinates(geometry: dict[str, Any] | None) -> tuple[float | None, float | None]:
    if not geometry:
        return None, None
    geometry_type = clean_value(geometry.get("type")).lower()
    coordinates = geometry.get("coordinates")
    if geometry_type == "point" and isinstance(coordinates, list) and len(coordinates) >= 2:
        return parse_float(coordinates[1]), parse_float(coordinates[0])
    return None, None


def read_geojson(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return read_json_payload(payload)


def read_json_payload(payload: Any) -> list[dict[str, Any]]:
    """Accept GeoJSON points, Overpass objects, or our processed JSON rows."""
    if isinstance(payload, list) and all(isinstance(row, dict) for row in payload):
        return payload
    if not isinstance(payload, dict):
        raise ValueError("Expected a GeoJSON collection, Overpass JSON, or a list of objects.")
    if "elements" in payload:
        if payload.get("remark"):
            raise ValueError("OSM returned an incomplete query. Try again later or import a file.")
        if not isinstance(payload["elements"], list):
            raise ValueError("OSM elements must be a list.")
        rows = []
        for element in payload["elements"]:
            row = dict(element.get("tags") or {})
            row["osm_id"] = element.get("id", "")
            row["osm_type"] = element.get("type", "")
            center = element.get("center") or {}
            row["lat"] = element.get("lat", center.get("lat"))
            row["lon"] = element.get("lon", center.get("lon"))
            rows.append(row)
        return rows
    if "features" not in payload or not isinstance(payload["features"], list):
        raise ValueError("JSON contains no GeoJSON features or OSM elements.")
    features = payload["features"]
    rows = []
    for feature in features:
        properties = dict(feature.get("properties") or {})
        if "id" in feature and not first_value(properties, "osm_object_id"):
            properties["@id"] = feature["id"]
        lat, lon = geojson_coordinates(feature.get("geometry"))
        if lat is not None and parse_float(first_value(properties, "latitude")) is None:
            properties["latitude"] = lat
        if lon is not None and parse_float(first_value(properties, "longitude")) is None:
            properties["longitude"] = lon
        rows.append(properties)
    return rows


DEMO_BBOX = (47.800, 13.040, 47.820, 13.065)
OVERPASS_URL = "https://overpass-api.de/api/interpreter"


def fetch_demo_osm() -> list[dict[str, Any]]:
    """Fetch a single predefined small Salzburg area; callers cache successful results."""
    bbox = ",".join(str(value) for value in DEMO_BBOX)
    query = (
        f"[out:json][timeout:25][bbox:{bbox}];"
        '(nwr["highway"="bus_stop"];'
        'nwr["public_transport"="platform"]["bus"="yes"];);'
        "out center;"
    )
    request = Request(
        OVERPASS_URL,
        data=urlencode({"data": query}).encode("utf-8"),
        headers={"User-Agent": "DesignStudioBusStopDemo/0.1", "Content-Type": "application/x-www-form-urlencoded"},
    )
    with urlopen(request, timeout=35) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return read_json_payload(payload)


def read_geospatial(path: Path, layer: str | None) -> list[dict[str, Any]]:
    try:
        import geopandas as gpd  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            f"{path.suffix} input requires geopandas. "
            "Either install requirements-full.txt or export the QGIS layer as CSV/GeoJSON."
        ) from exc
    frame = gpd.read_file(path, layer=layer)
    if frame.crs is None:
        raise RuntimeError(f"{path.name} has no CRS; set its CRS in QGIS before export.")
    frame = frame.to_crs(epsg=4326)
    if not all(frame.geometry.geom_type == "Point"):
        frame = frame.copy()
        frame["geometry"] = frame.geometry.centroid
    frame["longitude"] = frame.geometry.x
    frame["latitude"] = frame.geometry.y
    return frame.drop(columns=["geometry"]).to_dict(orient="records")


def read_input(path: Path, layer: str | None) -> list[dict[str, Any]]:
    suffix = path.suffix.lower()
    if suffix in {".csv", ".tsv"}:
        return read_csv(path)
    if suffix in {".geojson", ".json"}:
        return read_geojson(path)
    if suffix in {".gpkg", ".shp"}:
        return read_geospatial(path, layer)
    raise RuntimeError(f"Unsupported input format: {path.name}")


def normalize_row(
    source_row: dict[str, Any],
    source_file: str,
    source_layer: str,
) -> dict[str, Any]:
    lat = parse_float(first_value(source_row, "latitude"))
    lon = parse_float(first_value(source_row, "longitude"))
    if lat is None or lon is None:
        raise ValueError("Missing WGS84 coordinates. For line/polygon GeoJSON, export latitude and longitude fields first.")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("coordinates outside WGS84 bounds")

    raw_osm_id = first_value(source_row, "osm_object_id")
    osm_type = normalize_osm_type(first_value(source_row, "osm_type"), raw_osm_id)
    osm_id = normalize_osm_id(raw_osm_id)
    object_type = classify_object(source_row)

    result = {field: "" for field in OBJECT_FIELDS}
    result.update(
        {
            "stop_id": stable_stop_id(object_type, osm_type, osm_id, lat, lon),
            "osm_object_id": osm_id,
            "osm_type": osm_type,
            "object_type": object_type,
            "name": first_value(source_row, "name"),
            "latitude": f"{lat:.7f}",
            "longitude": f"{lon:.7f}",
            "country": first_value(source_row, "country").upper(),
            "operator": first_value(source_row, "operator"),
            "network": first_value(source_row, "network"),
            "route_ref": first_value(source_row, "route_ref"),
            "osm_shelter": first_value(source_row, "shelter").lower(),
            "osm_bench": first_value(source_row, "bench").lower(),
            "osm_lit": first_value(source_row, "lit").lower(),
            "osm_stop_sign": first_value(source_row, "stop_sign").lower(),
            "validation_status": "not checked",
            "osm_link": osm_link(osm_type, osm_id, lat, lon),
            "mapillary_link": mapillary_link(lat, lon),
            "google_maps_link": google_maps_link(lat, lon),
            "source_file": source_file,
            "source_layer": source_layer,
        }
    )
    for field in MANUAL_FIELDS:
        if field in source_row:
            result[field] = clean_value(source_row[field])
    if not result["validation_status"]:
        result["validation_status"] = "not checked"
    return result


def prepare_objects(
    source_rows: list[dict[str, Any]], source_file: str, *, primary_only: bool = False
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Shared file/app entrypoint. The Demo shows passenger waiting areas only."""
    rows, rejected = [], []
    for index, source_row in enumerate(source_rows, start=1):
        try:
            row = normalize_row(source_row, source_file, "")
            allowed = {"platform", "bus_stop_legacy"} if primary_only else {"platform", "bus_stop_legacy", "stop_position"}
            if row["object_type"] not in allowed:
                reason = "Not a passenger waiting area" if primary_only else "Not a supported stop object"
                rejected.append({"entry": str(index), "reason": reason})
                continue
            rows.append(row)
        except ValueError as exc:
            rejected.append({"entry": str(index), "reason": str(exc)})
    validate_unique_ids(rows)
    rows.sort(key=lambda row: (row["name"].casefold(), row["stop_id"]))
    return rows, rejected


def pair_stop_positions(rows: list[dict[str, Any]], threshold_m: float) -> None:
    platforms = [
        row for row in rows if row["object_type"] in {"platform", "bus_stop_legacy"}
    ]
    for row in rows:
        if row["object_type"] != "stop_position":
            continue
        if not platforms:
            row["pairing_status"] = "no_platform_candidates"
            continue
        lat, lon = float(row["latitude"]), float(row["longitude"])
        candidate, distance = min(
            (
                (
                    platform,
                    haversine_m(
                        lat,
                        lon,
                        float(platform["latitude"]),
                        float(platform["longitude"]),
                    ),
                )
                for platform in platforms
            ),
            key=lambda item: item[1],
        )
        row["paired_platform_distance_m"] = f"{distance:.1f}"
        row["paired_platform_stop_id"] = candidate["stop_id"]
        row["paired_platform_name"] = candidate["name"]
        left_name, right_name = row["name"].strip(), candidate["name"].strip()
        row["pair_name_match"] = (
            "unknown" if not left_name or not right_name
            else "yes" if left_name.casefold() == right_name.casefold() else "no"
        )
        if distance <= threshold_m:
            row["pairing_status"] = "matched_within_threshold"
        else:
            row["pairing_status"] = "nearest_outside_threshold"


def validate_unique_ids(rows: list[dict[str, Any]]) -> None:
    duplicates = [item for item, count in Counter(row["stop_id"] for row in rows).items() if count > 1]
    if duplicates:
        joined = ", ".join(duplicates[:5])
        raise RuntimeError(f"Duplicate stable stop_id values detected: {joined}")


def representative_sample(
    rows: list[dict[str, Any]],
    limit: int,
) -> list[dict[str, Any]]:
    """Choose a deterministic small sample that exercises every object type and pairing."""
    if limit < 1:
        raise RuntimeError("--sample-limit must be at least 1.")
    if limit >= len(rows):
        return list(rows)

    by_id = {row["stop_id"]: row for row in rows}
    selected: list[dict[str, Any]] = []
    selected_ids: set[str] = set()

    def add(row: dict[str, Any] | None) -> None:
        if row is None or len(selected) >= limit or row["stop_id"] in selected_ids:
            return
        selected.append(row)
        selected_ids.add(row["stop_id"])

    # Include the rare legacy object first when present.
    add(next((row for row in rows if row["object_type"] == "bus_stop_legacy"), None))

    # Include matched stop-position/platform pairs so the small test exercises pairing.
    for position in (
        row
        for row in rows
        if row["object_type"] == "stop_position"
        and row["pairing_status"] == "matched_within_threshold"
    ):
        if len(selected) >= limit:
            break
        platform = by_id.get(position["paired_platform_stop_id"])
        if platform is None or len(selected) + 2 > limit:
            continue
        add(position)
        add(platform)

    # Fill any remaining slots in source-normalized order.
    for row in rows:
        add(row)
        if len(selected) >= limit:
            break
    return selected


def write_csv(path: Path, rows: Iterable[dict[str, Any]], fields: list[str] = OBJECT_FIELDS) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        action="append",
        required=True,
        help="Input CSV, TSV, GeoJSON, GPKG, or SHP. Repeat for multiple exports.",
    )
    parser.add_argument(
        "--layer",
        action="append",
        default=[],
        help="Optional layer name corresponding to each --input.",
    )
    parser.add_argument("--output-dir", default="output", help="Output directory.")
    parser.add_argument(
        "--pairing-threshold-m",
        type=float,
        default=50.0,
        help="Maximum platform/stop_position pairing distance in metres.",
    )
    parser.add_argument(
        "--allow-other",
        action="store_true",
        help="Keep unclassified objects as object_type=other.",
    )
    parser.add_argument(
        "--sample-limit",
        type=int,
        default=None,
        help="Optional total row limit after combining all input files.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    output_dir = Path(args.output_dir).resolve()
    output_names = {
        "processed_all.csv", "processed_all.json", "checklist_primary.csv",
        "checklist_expanded.csv", "pairing_audit.csv", "run_summary.json", "rejected_rows.csv",
    }
    output_paths = {(output_dir / name).resolve() for name in output_names}
    if any(Path(name).expanduser().resolve() in output_paths for name in args.input):
        raise RuntimeError("An output would overwrite an input file. Choose a different output directory.")
    if not math.isfinite(args.pairing_threshold_m) or args.pairing_threshold_m <= 0:
        raise RuntimeError("Pairing threshold must be a positive finite number.")
    output_dir.mkdir(parents=True, exist_ok=True)

    layers = list(args.layer)
    if layers and len(layers) != len(args.input):
        raise RuntimeError("Provide either no --layer values or one --layer for each --input.")
    if not layers:
        layers = [""] * len(args.input)

    rows: list[dict[str, Any]] = []
    rejected: list[dict[str, str]] = []
    input_row_count = 0
    for input_name, layer in zip(args.input, layers):
        path = Path(input_name).expanduser().resolve()
        if not path.exists():
            raise FileNotFoundError(path)
        source_rows = read_input(path, layer or None)
        input_row_count += len(source_rows)
        for row_number, source_row in enumerate(source_rows, start=2):
            try:
                normalized = normalize_row(source_row, path.name, layer)
                if normalized["object_type"] == "other" and not args.allow_other:
                    rejected.append(
                        {
                            "source_file": path.name,
                            "source_layer": layer,
                            "source_row": str(row_number),
                            "reason": "not platform, stop_position, or highway=bus_stop",
                        }
                    )
                    continue
                rows.append(normalized)
            except ValueError as exc:
                rejected.append(
                    {
                        "source_file": path.name,
                        "source_layer": layer,
                        "source_row": str(row_number),
                        "reason": str(exc),
                    }
                )

    validate_unique_ids(rows)
    pair_stop_positions(rows, args.pairing_threshold_m)
    accepted_before_sampling = len(rows)
    if args.sample_limit is not None:
        rows = representative_sample(rows, args.sample_limit)
    rows.sort(key=lambda row: (row["object_type"], row["country"], row["name"], row["stop_id"]))

    primary = [
        row for row in rows if row["object_type"] in {"platform", "bus_stop_legacy"}
    ]
    expanded = list(rows)
    pairing = [row for row in rows if row["object_type"] == "stop_position"]

    write_csv(output_dir / "processed_all.csv", rows)
    write_csv(output_dir / "checklist_primary.csv", primary)
    write_csv(output_dir / "checklist_expanded.csv", expanded)
    pairing_fields = [
        "stop_id",
        "name",
        "latitude",
        "longitude",
        "paired_platform_stop_id",
        "paired_platform_name",
        "paired_platform_distance_m",
        "pair_name_match",
        "pairing_status",
        "osm_link",
        "source_file",
        "source_layer",
    ]
    write_csv(output_dir / "pairing_audit.csv", pairing, pairing_fields)
    write_csv(
        output_dir / "rejected_rows.csv", rejected,
        ["source_file", "source_layer", "source_row", "reason"],
    )

    (output_dir / "processed_all.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    summary = {
        "input_files": list(args.input),
        "input_row_count": input_row_count,
        "pairing_threshold_m": args.pairing_threshold_m,
        "total_accepted": len(rows),
        "accepted_before_sampling": accepted_before_sampling,
        "sample_limit": args.sample_limit,
        "omitted_by_sampling": accepted_before_sampling - len(rows),
        "primary_mode_count": len(primary),
        "expanded_mode_count": len(expanded),
        "object_type_counts": dict(Counter(row["object_type"] for row in rows)),
        "stop_positions_matched": sum(
            row["pairing_status"] == "matched_within_threshold" for row in pairing
        ),
        "stop_positions_outside_threshold": sum(
            row["pairing_status"] == "nearest_outside_threshold" for row in pairing
        ),
        "stop_positions_candidate_name_match": sum(
            row.get("pair_name_match") == "yes" for row in pairing
        ),
        "missing_name_count": sum(not row["name"] for row in rows),
        "missing_country_count": sum(not row["country"] for row in rows),
        "rejected_count": len(rejected),
        "manual_fields": MANUAL_FIELDS,
    }
    (output_dir / "run_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
