"""Facility comparison and local progress files for a single-user Demo."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

FEATURES = (
    ("shelter", "Shelter", "osm_shelter", "img_shelter"),
    ("bench", "Bench", "osm_bench", "img_bench"),
    ("lighting", "Lighting", "osm_lit", "img_lighting_infrastructure"),
    ("sign", "Stop sign", "osm_stop_sign", "img_visible_stop_sign"),
)
OBSERVATIONS = {
    "": "Not checked", "yes": "Yes", "no": "No", "unclear": "Unclear",
    "no imagery": "No imagery", "outdated imagery": "Outdated imagery",
}
RESULTS = ("Match", "Mismatch", "OSM not recorded", "Cannot judge", "Not checked")
RESULT_HEADERS = ("OSM object", "Stop name", "Facility", "OSM record", "Observed", "Result", "Notes")


def compare(osm_value: Any, observed: Any) -> str:
    osm = str(osm_value or "").strip().lower()
    observation = str(observed or "").strip().lower()
    if not observation:
        return "Not checked"
    if observation not in {"yes", "no"}:
        return "Cannot judge"
    if not osm:
        return "OSM not recorded"
    if osm not in {"yes", "no"}:
        return "Cannot judge"
    return "Match" if osm == observation else "Mismatch"


def osm_label(value: Any) -> str:
    text = str(value or "").strip()
    return {"yes": "Yes", "no": "No", "": "Not recorded"}.get(text.lower(), text)


def result_rows(rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    results = []
    for row in rows:
        object_id = f"{row['osm_type']}/{row['osm_object_id']}" if row.get("osm_object_id") else row["stop_id"]
        for _, title, osm_field, img_field in FEATURES:
            observed = str(row.get(img_field, "") or "").strip().lower()
            results.append(dict(zip(RESULT_HEADERS, (
                object_id, row.get("name", ""), title, osm_label(row.get(osm_field)),
                OBSERVATIONS.get(observed, "Unclear"), compare(row.get(osm_field), observed),
                row.get("notes", ""),
            ))))
    return results


def is_reviewed(row: dict[str, Any]) -> bool:
    return all(str(row.get(img_field, "") or "").strip().lower() in OBSERVATIONS
               and bool(str(row.get(img_field, "") or "").strip())
               for _, _, _, img_field in FEATURES)


def progress(rows: list[dict[str, Any]]) -> dict[str, Any]:
    counts = Counter(record["Result"] for record in result_rows(rows))
    reviewed = sum(is_reviewed(row) for row in rows)
    return {"total": len(rows), "reviewed": reviewed, "pending": len(rows) - reviewed,
            "results": {result: counts[result] for result in RESULTS}}


def next_pending_stop(rows: list[dict[str, Any]], current_id: str) -> str | None:
    """Find another pending stop, continuing in list order and wrapping once.

    只选择下一站，不修改任何记录；页面必须先保存成功，再使用此结果跳转。
    """
    position = next((i for i, row in enumerate(rows) if row["stop_id"] == current_id), -1)
    ordered = rows[position + 1:] + rows[:position + 1]
    return next((row["stop_id"] for row in ordered
                 if row["stop_id"] != current_id and not is_reviewed(row)), None)


def update_observations(
    row: dict[str, Any], observations: dict[str, str], *, image_source: str = "",
    image_date: str = "", image_url: str = "", notes: str = "",
) -> dict[str, Any]:
    result = dict(row)
    for key, _, _, img_field in FEATURES:
        value = observations.get(key, "")
        if value not in OBSERVATIONS:
            raise ValueError(f"Unsupported observation for {key}: {value}")
        result[img_field] = value
    result.update(image_source=image_source.strip(), image_date_or_year=image_date.strip(),
                  image_url=image_url.strip(), notes=notes.strip())
    comparisons = [compare(result.get(osm), result.get(img)) for _, _, osm, img in FEATURES]
    if all(value == "Not checked" for value in comparisons):
        result["validation_status"] = "not checked"
    elif "Mismatch" in comparisons:
        result["validation_status"] = "mismatch"
    elif all(value == "Match" for value in comparisons):
        result["validation_status"] = "match"
    elif not is_reviewed(result):
        result["validation_status"] = "partial"
    else:
        result["validation_status"] = "unclear"
    return result


def dataset_id(rows: list[dict[str, Any]]) -> str:
    # Manual edits do not change identity; different OSM snapshots stay separate.
    fields = ("stop_id", "osm_type", "osm_object_id", "name", "latitude", "longitude",
              *(osm for _, _, osm, _ in FEATURES))
    snapshot = [{field: row.get(field, "") for field in fields}
                for row in sorted(rows, key=lambda item: item["stop_id"])]
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]


def read_dataset(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("version") != 1 or not isinstance(payload.get("rows"), list):
        raise ValueError("This is not a supported Demo progress file.")
    rows = payload["rows"]
    if not rows or any(not isinstance(row, dict) or not row.get("stop_id") for row in rows):
        raise ValueError("The saved stop list is missing or invalid.")
    if len({row["stop_id"] for row in rows}) != len(rows):
        raise ValueError("The saved list contains duplicate stop IDs.")
    if payload.get("dataset_id") != dataset_id(rows):
        raise ValueError("The saved file identity does not match its stop data.")
    return payload


def save_dataset(rows: list[dict[str, Any]], label: str, folder: Path) -> Path:
    if not rows:
        raise ValueError("There are no stops to save.")
    folder.mkdir(parents=True, exist_ok=True)
    identifier = dataset_id(rows)
    payload = {"version": 1, "dataset_id": identifier, "label": label,
               "saved_at": datetime.now(timezone.utc).isoformat(), "rows": rows}
    destination = folder / f"{identifier}.json"
    # Atomic replacement avoids losing the previous save if writing is interrupted.
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder,
                                         prefix=".save-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(destination)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
    return destination


def restore_or_create(rows: list[dict[str, Any]], label: str, folder: Path) -> dict[str, Any]:
    saved = folder / f"{dataset_id(rows)}.json"
    if saved.exists():
        return read_dataset(saved)
    path = save_dataset(rows, label, folder)
    return read_dataset(path)


def saved_datasets(folder: Path) -> list[Path]:
    return sorted(folder.glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
