from __future__ import annotations

import ast
from datetime import datetime, timezone
import math


def flatten_dictionary_items(
    dictionary: dict[object, object],
) -> list[tuple[tuple[object, ...], object]]:
    items: list[tuple[tuple[object, ...], object]] = []

    def visit(values: dict[object, object], prefix: tuple[object, ...] = ()) -> None:
        for key, value in values.items():
            path = (*prefix, key)
            if isinstance(value, dict) and value:
                visit(value, path)
            else:
                items.append((path, value))

    visit(dictionary)
    return items


def timestamp_sort_key(value: object) -> float:
    if isinstance(value, str):
        try:
            iso_value = (
                f"{value[:-1]}+00:00"
                if value.endswith(("Z", "z"))
                else value
            )
            parsed = datetime.fromisoformat(iso_value)
        except ValueError as error:
            raise ValueError(
                "timestamp must be an ISO-8601 date/time string or Unix timestamp"
            ) from error
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        try:
            result = parsed.astimezone(timezone.utc).timestamp()
        except (OverflowError, OSError) as error:
            raise ValueError("timestamp is outside the supported date/time range") from error
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            result = float(value)
        except OverflowError as error:
            raise ValueError("timestamp must be a finite date/time") from error
    else:
        raise ValueError(
            "timestamp must be an ISO-8601 date/time string or Unix timestamp"
        )

    if not math.isfinite(result):
        raise ValueError("timestamp must be a finite date/time")
    return result


def sort_dictionaries_by_timestamp(
    dictionaries: list[dict[object, object]],
) -> list[tuple[int, dict[object, object]]]:
    return sorted(
        enumerate(dictionaries),
        key=lambda entry: timestamp_sort_key(entry[1]["timestamp"]),
    )


def group_dictionaries_by_timestamp(
    dictionaries: list[dict[object, object]],
) -> list[tuple[float, list[tuple[int, dict[object, object]]]]]:
    groups: list[tuple[float, list[tuple[int, dict[object, object]]]]] = []
    for index, dictionary in sort_dictionaries_by_timestamp(dictionaries):
        key = timestamp_sort_key(dictionary["timestamp"])
        if groups and groups[-1][0] == key:
            groups[-1][1].append((index, dictionary))
        else:
            groups.append((key, [(index, dictionary)]))
    return groups


def move_timestamp_group(
    dictionaries: list[dict[object, object]],
    source_index: int,
    target_index: int,
) -> list[dict[object, object]]:
    groups = group_dictionaries_by_timestamp(dictionaries)
    if not 0 <= source_index < len(groups) or not 0 <= target_index < len(groups):
        raise IndexError("timeline group position is outside the timeline")

    timestamps = [records[0][1]["timestamp"] for _key, records in groups]
    moved = groups.pop(source_index)
    groups.insert(target_index, moved)

    ordered: list[dict[object, object]] = []
    for records, timestamp in zip((records for _key, records in groups), timestamps):
        for _index, dictionary in records:
            dictionary["timestamp"] = timestamp
            ordered.append(dictionary)
    return ordered


def move_dictionary_to_group(
    dictionaries: list[dict[object, object]],
    source_group_index: int,
    source_dictionary_index: int,
    target_group_index: int,
    target_dictionary_index: int,
) -> list[dict[object, object]]:
    groups = [
        [dictionary for _index, dictionary in records]
        for _key, records in group_dictionaries_by_timestamp(dictionaries)
    ]
    if not 0 <= source_group_index < len(groups):
        raise IndexError("source group position is outside the timeline")
    if not 0 <= target_group_index < len(groups):
        raise IndexError("target group position is outside the timeline")

    source_group = groups[source_group_index]
    target_group = groups[target_group_index]
    if not 0 <= source_dictionary_index < len(source_group):
        raise IndexError("dictionary position is outside its source group")

    dictionary = source_group.pop(source_dictionary_index)
    if source_group_index == target_group_index:
        if not 0 <= target_dictionary_index <= len(source_group):
            raise IndexError("dictionary position is outside its target group")
        source_group.insert(target_dictionary_index, dictionary)
    else:
        if not 0 <= target_dictionary_index <= len(target_group):
            raise IndexError("dictionary position is outside its target group")
        target_timestamp = target_group[0]["timestamp"]
        if not source_group:
            groups.pop(source_group_index)
        dictionary["timestamp"] = target_timestamp
        target_group.insert(target_dictionary_index, dictionary)

    return [dictionary for group in groups for dictionary in group]


def parse_dictionaries(text: str) -> list[dict[object, object]]:
    dictionaries: list[dict[object, object]] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            value = ast.literal_eval(line)
        except (SyntaxError, ValueError) as error:
            raise ValueError(f"Line {line_number}: expected a Python dictionary") from error
        if not isinstance(value, dict):
            raise ValueError(f"Line {line_number}: expected a Python dictionary")
        if "timestamp" not in value:
            raise ValueError(f"Line {line_number}: dictionary is missing 'timestamp'")
        try:
            timestamp_sort_key(value["timestamp"])
        except ValueError as error:
            raise ValueError(f"Line {line_number}: {error}") from error
        dictionaries.append(value)
    return dictionaries


def serialize_dictionaries(dictionaries: list[dict[object, object]]) -> str:
    return "".join(f"{dictionary!r}\n" for dictionary in dictionaries)


def parse_edited_value(text: str) -> object:
    try:
        return ast.literal_eval(text)
    except (SyntaxError, ValueError):
        return text
