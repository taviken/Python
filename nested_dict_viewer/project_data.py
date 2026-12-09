import json
import math
import zlib
from datetime import datetime, timedelta

from .record_data import TIMESTAMP_KEY, unflatten_dict


PROJECT_FORMAT = "nested-dict-viewer"
PROJECT_MAGIC = b"NDVP\x01"


def serialize_project(project: dict[str, object]) -> bytes:
    document = {
        "format": PROJECT_FORMAT,
        "version": 1,
        **project,
    }
    payload = json.dumps(document, ensure_ascii=False, allow_nan=False).encode("utf-8")
    return PROJECT_MAGIC + zlib.compress(payload, level=9)

def parse_project(content: bytes) -> dict[str, object]:
    if not content.startswith(PROJECT_MAGIC):
        raise ValueError("file is not a Nested Dictionary Viewer project")
    try:
        payload = zlib.decompress(content[len(PROJECT_MAGIC) :]).decode("utf-8")
    except (zlib.error, UnicodeDecodeError) as error:
        raise ValueError("project file is corrupt or unsupported") from error
    try:
        project = json.loads(payload)
    except json.JSONDecodeError as error:
        raise ValueError("project file is not valid JSON") from error

    if not isinstance(project, dict):
        raise ValueError("project file must contain a JSON object")
    if project.get("format") != PROJECT_FORMAT or project.get("version") != 1:
        raise ValueError("unsupported project file format or version")

    def validate_records(name: str) -> list[dict[str, object]]:
        records = project.get(name)
        if not isinstance(records, list):
            raise ValueError(f"project field {name!r} must be a list")
        validated = []
        for index, record in enumerate(records, start=1):
            if not isinstance(record, dict):
                raise ValueError(f"{name} entry {index} must be an object")
            line_number = record.get("line_number")
            fields = record.get("fields")
            if type(line_number) is not int or line_number < 0:
                raise ValueError(f"{name} entry {index} has an invalid line number")
            if not isinstance(fields, dict) or not all(
                isinstance(key, str) for key in fields
            ):
                raise ValueError(f"{name} entry {index} has invalid fields")
            unflatten_dict(fields)
            validated.append({"line_number": line_number, "fields": fields})
        return validated

    source_records = validate_records("source_records")
    copied_records = validate_records("copied_records")

    delta = project.get("timestamp_delta_seconds")
    if isinstance(delta, bool) or not isinstance(delta, (int, float)):
        raise ValueError("project timestamp interval must be a number")
    delta = float(delta)
    if not math.isfinite(delta) or delta < 0:
        raise ValueError("project timestamp interval must be finite and non-negative")

    origin_value = project.get("timestamp_origin")
    if origin_value is not None and not isinstance(origin_value, str):
        raise ValueError("project timestamp origin must be a date-time string")
    if origin_value is not None:
        try:
            datetime.fromisoformat(origin_value)
        except ValueError as error:
            raise ValueError("project timestamp origin is invalid") from error

    anchors = project.get("timestamp_anchors")
    if not isinstance(anchors, list) or len(anchors) != len(copied_records):
        raise ValueError("project timestamp anchors do not match copied records")
    for anchor in anchors:
        if anchor is not None:
            if not isinstance(anchor, str):
                raise ValueError("project timestamp anchor must be a date-time string")
            try:
                datetime.fromisoformat(anchor)
            except ValueError as error:
                raise ValueError("project timestamp anchor is invalid") from error

    history = project.get("filter_history")
    query = project.get("filter_query")
    active_filter = project.get("active_filter")
    if not isinstance(history, list) or not all(
        isinstance(item, str) for item in history
    ):
        raise ValueError("project filter history must be a list of strings")
    if not isinstance(query, str):
        raise ValueError("project filter query must be a string")
    if active_filter is not None:
        if (
            not isinstance(active_filter, dict)
            or not isinstance(active_filter.get("key"), str)
            or active_filter.get("operator") not in {"==", "!="}
            or "value" not in active_filter
        ):
            raise ValueError("project active filter is invalid")

    return {
        "source_records": source_records,
        "copied_records": copied_records,
        "timestamp_delta_seconds": delta,
        "timestamp_origin": origin_value,
        "timestamp_anchors": anchors,
        "filter_history": history,
        "filter_query": query,
        "active_filter": active_filter,
    }

def resequence_timestamps(
    records: list[dict[str, object]],
    delta_seconds: float,
    origin: datetime | None = None,
    anchors: list[datetime | None] | None = None,
) -> datetime | None:
    if not records:
        return origin

    timestamp_records = [TIMESTAMP_KEY in record for record in records]
    if not any(timestamp_records):
        return origin
    if not all(timestamp_records):
        raise ValueError("every copied record must have a timestamp")
    if not math.isfinite(delta_seconds) or delta_seconds < 0:
        raise ValueError("timestamp delta must be a finite, non-negative number")
    if anchors is None:
        anchors = [None] * len(records)
    if len(anchors) != len(records):
        raise ValueError("timestamp anchors must match the copied records")

    if origin is None:
        first_timestamp = records[0][TIMESTAMP_KEY]
        if not isinstance(first_timestamp, str):
            raise ValueError("the first record timestamp must be a date-time string")
        try:
            origin = datetime.fromisoformat(first_timestamp)
        except ValueError as error:
            raise ValueError("the first record timestamp is not a valid ISO date-time") from error

    timestamps = []
    current_time = origin
    try:
        for index, (record, anchor) in enumerate(zip(records, anchors)):
            if anchor is not None:
                current_time = anchor
                timestamp = record[TIMESTAMP_KEY]
                if not isinstance(timestamp, str):
                    raise ValueError("anchored timestamps must be date-time strings")
            else:
                timestamp = current_time.isoformat(sep=" ")
            timestamps.append(timestamp)
            if index < len(records) - 1:
                current_time += timedelta(seconds=delta_seconds)
    except OverflowError as error:
        raise ValueError("timestamp delta is too large") from error

    for record, timestamp in zip(records, timestamps):
        record[TIMESTAMP_KEY] = timestamp
    return origin
