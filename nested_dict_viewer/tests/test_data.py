import json

import pytest

from nested_dict_viewer.data import (
    flatten_dict,
    parse_edited_value,
    parse_records,
    serialize_records,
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


def test_serialize_records_rejects_conflicting_flattened_paths():
    with pytest.raises(ValueError, match="conflicts with another key"):
        serialize_records([{"data": "value", "data.id": 12345}])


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
