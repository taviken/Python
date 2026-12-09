import ast
import json
import math
import re
import zlib
from dataclasses import dataclass
from datetime import datetime, timedelta


TIMESTAMP_KEY = "timestamp"
PROJECT_FORMAT = "nested-dict-viewer"
PROJECT_MAGIC = b"NDVP\x01"


@dataclass(frozen=True)
class Record:
    line_number: int
    fields: dict[str, object]


def flatten_dict(data: dict[str, object]) -> dict[str, object]:
    flattened: dict[str, object] = {}

    def visit(values: dict[str, object], prefix: str = "") -> None:
        for key, value in values.items():
            if not isinstance(key, str):
                raise ValueError("dictionary keys must be strings")

            path = f"{prefix}.{key}" if prefix else key
            if isinstance(value, dict) and value:
                visit(value, path)
            else:
                if path in flattened:
                    raise ValueError(f"multiple values flatten to the key {path!r}")
                flattened[path] = value

    visit(data)
    return flattened


def _parse_dict(line: str) -> dict[str, object]:
    try:
        value = json.loads(line)
    except json.JSONDecodeError:
        try:
            value = ast.literal_eval(line)
        except (SyntaxError, ValueError) as error:
            raise ValueError("expected a JSON or Python-literal dictionary") from error

    if not isinstance(value, dict):
        raise ValueError("each non-empty line must contain a dictionary")
    return value


def parse_records(text: str) -> list[Record]:
    records: list[Record] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            records.append(Record(line_number, flatten_dict(_parse_dict(line))))
        except ValueError as error:
            raise ValueError(f"Line {line_number}: {error}") from error
    return records


def parse_edited_value(text: str) -> object:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        try:
            return ast.literal_eval(text)
        except (SyntaxError, ValueError):
            return text


def copied_key_name(key: str, existing_keys: set[str]) -> str:
    candidate = f"{key}_copy"
    suffix = 2
    while candidate in existing_keys:
        candidate = f"{key}_copy_{suffix}"
        suffix += 1
    return candidate


def matching_keys(keys: set[str], query: str) -> list[str]:
    normalized_query = query.strip().casefold()
    if not normalized_query:
        return []
    return sorted(key for key in keys if normalized_query in key.casefold())


def parse_key_filter_query(query: str) -> tuple[str, str, str] | None:
    match = re.fullmatch(r"\s*(.*?)\s*(!=|=)\s*(.*?)\s*", query)
    if not match:
        return None
    key, operator, value = match.groups()
    if not key:
        return None
    return key, "==" if operator == "=" else "!=", value


def update_filter_history(history: list[str], query: str, limit: int = 10) -> list[str]:
    normalized_query = query.strip()
    if not normalized_query or limit <= 0:
        return history[:max(limit, 0)]
    return [
        normalized_query,
        *(item for item in history if item != normalized_query),
    ][:limit]


def record_matches_key_filter(
    fields: dict[str, object],
    key: str,
    operator: str,
    expected: object,
) -> bool:
    if key not in fields:
        return False
    if operator == "==":
        return fields[key] == expected
    if operator == "!=":
        return fields[key] != expected
    raise ValueError(f"unsupported filter operator: {operator}")


def rename_flattened_key(
    fields: dict[str, object], old_key: str, new_key: str
) -> dict[str, object]:
    if not new_key or any(not part.strip() for part in new_key.split(".")):
        raise ValueError("key must be non-empty and have no empty path segments")
    if old_key not in fields:
        raise ValueError(f"key {old_key!r} does not exist")
    if new_key != old_key and new_key in fields:
        raise ValueError(f"key {new_key!r} already exists")

    renamed = {
        new_key if key == old_key else key: value
        for key, value in fields.items()
    }
    unflatten_dict(renamed)
    return renamed


def unflatten_dict(fields: dict[str, object]) -> dict[str, object]:
    nested: dict[str, object] = {}
    for path, value in fields.items():
        parts = path.split(".")
        current = nested
        for part in parts[:-1]:
            child = current.get(part)
            if child is None and part not in current:
                child = {}
                current[part] = child
            if not isinstance(child, dict):
                raise ValueError(f"flattened key {path!r} conflicts with another key")
            current = child

        leaf = parts[-1]
        if leaf in current:
            raise ValueError(f"flattened key {path!r} conflicts with another key")
        current[leaf] = value
    return nested


def serialize_records(records: list[dict[str, object]]) -> str:
    lines = [
        json.dumps(unflatten_dict(record), ensure_ascii=False, allow_nan=False)
        for record in records
    ]
    return "\n".join(lines) + ("\n" if lines else "")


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
