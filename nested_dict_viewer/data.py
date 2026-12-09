import ast
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta


TIMESTAMP_KEY = "timestamp"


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
