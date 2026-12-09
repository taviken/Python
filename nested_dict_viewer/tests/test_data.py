import json
from datetime import datetime

import pytest

from nested_dict_viewer.data import (
    copied_key_name,
    flatten_dict,
    matching_keys,
    parse_edited_value,
    parse_key_filter_query,
    parse_project,
    parse_records,
    record_matches_key_filter,
    rename_flattened_key,
    resequence_timestamps,
    serialize_records,
    serialize_project,
    update_filter_history,
)


def test_parse_records_flattens_json_and_python_dicts_and_collects_source_lines():
    records = parse_records(
        '{"user": {"name": "Ada", "active": true}}\n'
        "\n"
        "{'user': {'name': 'Grace'}, 'count': 2}\n"
    )

    assert records[0].line_number == 1
    assert records[0].fields == {"user.name": "Ada", "user.active": True}
    assert records[1].line_number == 3
    assert records[1].fields == {"user.name": "Grace", "count": 2}
    assert {key for record in records for key in record.fields} == {
        "user.name",
        "user.active",
        "count",
    }


def test_parse_records_handles_timestamped_data_entries():
    records = parse_records(
        '{"timestamp": "2026-12-08 20:00:14.665549", '
        '"data": {"id": 12345, "payload": "foobar"}}\n'
        '{"timestamp": "2026-12-08 20:00:15.665549", '
        '"data": {"id": 67890, "payload": "fizzbuzz"}}'
    )

    assert records[0].fields == {
        "timestamp": "2026-12-08 20:00:14.665549",
        "data.id": 12345,
        "data.payload": "foobar",
    }
    assert records[1].fields == {
        "timestamp": "2026-12-08 20:00:15.665549",
        "data.id": 67890,
        "data.payload": "fizzbuzz",
    }


def test_flatten_dict_preserves_empty_dicts_and_lists_as_values():
    assert flatten_dict({"empty": {}, "items": [1, 2]}) == {
        "empty": {},
        "items": [1, 2],
    }


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("42", 42),
        ("true", True),
        ("'updated'", "updated"),
        ("updated", "updated"),
    ],
)
def test_parse_edited_value_preserves_literals_and_accepts_plain_text(text, expected):
    assert parse_edited_value(text) == expected


def test_serialize_records_restores_nested_json_in_input_order():
    output = serialize_records(
        [
            {"timestamp": "later", "data.id": 67890, "data.payload": "edited"},
            {"timestamp": "earlier", "data.id": 12345, "data.payload": "foobar"},
        ]
    )

    assert [json.loads(line) for line in output.splitlines()] == [
        {
            "timestamp": "later",
            "data": {"id": 67890, "payload": "edited"},
        },
        {
            "timestamp": "earlier",
            "data": {"id": 12345, "payload": "foobar"},
        },
    ]
    assert output.endswith("\n")


def test_project_round_trip_preserves_records_filters_and_timestamp_state():
    project = {
        "source_records": [
            {"line_number": 1, "fields": {"data.id": 42}},
        ],
        "copied_records": [
            {"line_number": 1, "fields": {"data.id": 42}},
        ],
        "timestamp_delta_seconds": 0.1,
        "timestamp_origin": "2026-12-08T20:00:14.665549",
        "timestamp_anchors": [None],
        "filter_history": ["data.id = 42"],
        "filter_query": "data.id = 42",
        "active_filter": {"key": "data.id", "operator": "==", "value": 42},
    }

    serialized = serialize_project(project)
    assert serialized.startswith(b"NDVP\x01")
    assert b'"source_records"' not in serialized
    assert parse_project(serialized) == project


def test_parse_project_rejects_unknown_format():
    with pytest.raises(ValueError, match="not a Nested Dictionary Viewer project"):
        parse_project(b'{"format": "other", "version": 1}')


def test_serialize_records_rejects_conflicting_flattened_paths():
    with pytest.raises(ValueError, match="conflicts with another key"):
        serialize_records([{"data": "value", "data.id": 12345}])


def test_copied_key_name_appends_copy_suffix_without_overwriting():
    assert copied_key_name("data.id", {"data.id"}) == "data.id_copy"
    assert copied_key_name(
        "data.id",
        {"data.id", "data.id_copy"},
    ) == "data.id_copy_2"


def test_matching_keys_returns_sorted_case_insensitive_substring_matches():
    assert matching_keys({"data.id", "data.payload", "timestamp"}, "DATA") == [
        "data.id",
        "data.payload",
    ]


@pytest.mark.parametrize(
    ("operator", "expected", "matches"),
    [
        ("==", 42, True),
        ("==", "42", False),
        ("!=", 7, True),
        ("!=", 42, False),
    ],
)
def test_record_matches_key_filter(operator, expected, matches):
    assert (
        record_matches_key_filter({"data.id": 42}, "data.id", operator, expected)
        is matches
    )


def test_record_matches_key_filter_excludes_records_missing_key():
    assert not record_matches_key_filter({}, "data.id", "!=", 42)


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("data.id = 42", ("data.id", "==", "42")),
        ("payload != foobar", ("payload", "!=", "foobar")),
        ("timestamp = ", ("timestamp", "==", "")),
    ],
)
def test_parse_key_filter_query(query, expected):
    assert parse_key_filter_query(query) == expected


@pytest.mark.parametrize("query", ["", "data.id", "= 42"])
def test_parse_key_filter_query_requires_key_and_operator(query):
    assert parse_key_filter_query(query) is None


def test_update_filter_history_moves_recent_query_to_front_and_caps_length():
    history = [f"key{i} = value" for i in range(10)]

    updated = update_filter_history(history, "key5 = value")
    assert updated[0] == "key5 = value"
    assert len(updated) == 10
    assert updated.count("key5 = value") == 1


def test_rename_flattened_key_updates_key_without_mutating_original():
    fields = {"data.id": 12345, "payload": "foobar"}

    renamed = rename_flattened_key(fields, "data.id", "data.code")

    assert renamed == {"data.code": 12345, "payload": "foobar"}
    assert fields == {"data.id": 12345, "payload": "foobar"}


def test_rename_flattened_key_rejects_duplicate_and_conflicting_paths():
    fields = {"data.id": 12345, "data.code": 7}
    with pytest.raises(ValueError, match="already exists"):
        rename_flattened_key(fields, "data.id", "data.code")
    with pytest.raises(ValueError, match="conflicts with another key"):
        rename_flattened_key({"data.id": 12345, "other": "value"}, "other", "data")


def test_resequence_timestamps_tracks_order_and_uses_fixed_origin():
    origin = datetime.fromisoformat("2026-12-08 20:00:14.665549")
    records = [
        {"timestamp": "2026-12-08 20:00:14.665549", "id": 1},
        {"timestamp": "2026-12-08 20:00:15.665549", "id": 2},
    ]

    start = resequence_timestamps(records, 0.1)
    assert start == origin
    assert [record["timestamp"] for record in records] == [
        "2026-12-08 20:00:14.665549",
        "2026-12-08 20:00:14.765549",
    ]

    records.reverse()
    resequence_timestamps(records, 0.2, start)
    assert [record["timestamp"] for record in records] == [
        "2026-12-08 20:00:14.665549",
        "2026-12-08 20:00:14.865549",
    ]


def test_resequence_timestamps_preserves_manual_anchor_and_updates_following_records():
    records = [
        {"timestamp": "2026-12-08 20:00:14.665549"},
        {"timestamp": "2026-12-08 20:00:14.765549"},
        {"timestamp": "2026-12-08 20:00:14.865549"},
    ]
    origin = datetime.fromisoformat(records[0]["timestamp"])
    edited_timestamp = "2026-12-08 20:01:00.123456"
    records[1]["timestamp"] = edited_timestamp
    anchors = [None, datetime.fromisoformat(edited_timestamp), None]

    resequence_timestamps(records, 0.1, origin, anchors)

    assert [record["timestamp"] for record in records] == [
        "2026-12-08 20:00:14.665549",
        edited_timestamp,
        "2026-12-08 20:01:00.223456",
    ]


def test_resequence_timestamps_leaves_records_without_timestamps_unchanged():
    records = [{"id": 1}, {"id": 2}]

    assert resequence_timestamps(records, 0.1) is None
    assert records == [{"id": 1}, {"id": 2}]


@pytest.mark.parametrize(
    ("records", "delta", "message"),
    [
        ([{"timestamp": "2026-12-08 20:00:14"}], -0.1, "non-negative"),
        ([{"timestamp": "not a timestamp"}], 0.1, "valid ISO date-time"),
        ([{"timestamp": "2026-12-08 20:00:14"}, {"id": 2}], 0.1, "every copied record"),
    ],
)
def test_resequence_timestamps_rejects_invalid_input(records, delta, message):
    with pytest.raises(ValueError, match=message):
        resequence_timestamps(records, delta)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("not a dictionary", "Line 1: expected a JSON or Python-literal dictionary"),
        ("[1, 2]", "Line 1: each non-empty line must contain a dictionary"),
        ("{1: 'value'}", "Line 1: dictionary keys must be strings"),
    ],
)
def test_parse_records_reports_invalid_lines(text, message):
    with pytest.raises(ValueError, match=message):
        parse_records(text)
