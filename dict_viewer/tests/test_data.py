import pytest

from dict_viewer.data import (
    flatten_dictionary_items,
    group_dictionaries_by_timestamp,
    move_dictionary_to_group,
    move_timestamp_group,
    parse_dictionaries,
    parse_edited_value,
    sort_dictionaries_by_timestamp,
    serialize_dictionaries,
    timestamp_sort_key,
)
from dict_viewer.project_session import parse_session, serialize_session
from dict_viewer.theme import load_themes


def test_parse_dictionaries_reads_python_literals_one_per_line():
    dictionaries = parse_dictionaries(
        "{'timestamp': '2026-12-01T10:00:00', "
        "'user': {'name': 'Ada'}, 'active': True}\n"
        "\n"
        "{'timestamp': 1796122800, 'count': 3}\n"
    )

    assert dictionaries == [
        {"timestamp": "2026-12-01T10:00:00", "user": {"name": "Ada"}, "active": True},
        {"timestamp": 1796122800, "count": 3},
    ]


def test_flatten_dictionary_items_returns_leaf_paths_and_keeps_empty_dicts():
    assert flatten_dictionary_items(
        {"user": {"name": "Ada", "settings": {}}, "count": 3}
    ) == [
        (("user", "name"), "Ada"),
        (("user", "settings"), {}),
        (("count",), 3),
    ]


def test_timestamp_sort_key_orders_iso_and_unix_timestamps():
    assert timestamp_sort_key("2026-12-01T00:00:00Z") < timestamp_sort_key(
        1796122800
    )


def test_sort_dictionaries_by_timestamp_returns_chronological_order():
    dictionaries = [
        {"timestamp": "2026-12-02T00:00:00Z"},
        {"timestamp": 1},
        {"timestamp": "2026-12-01T00:00:00Z"},
    ]

    ordered = sort_dictionaries_by_timestamp(dictionaries)

    assert [index for index, _dictionary in ordered] == [1, 2, 0]


def test_group_dictionaries_collects_records_with_equal_timestamps():
    dictionaries = [
        {"timestamp": 1, "id": "first"},
        {"timestamp": "1970-01-01T00:00:01Z", "id": "also first"},
        {"timestamp": 2, "id": "second"},
    ]

    groups = group_dictionaries_by_timestamp(dictionaries)

    assert [
        [dictionary["id"] for _index, dictionary in records]
        for _timestamp, records in groups
    ] == [
        ["first", "also first"],
        ["second"],
    ]


def test_move_timestamp_group_keeps_dictionaries_together_and_updates_group_times():
    dictionaries = [
        {"timestamp": 1, "id": "first"},
        {"timestamp": 1, "id": "also first"},
        {"timestamp": 2, "id": "second"},
        {"timestamp": 3, "id": "third"},
    ]

    moved = move_timestamp_group(dictionaries, 0, 2)

    assert [dictionary["id"] for dictionary in moved] == [
        "second",
        "third",
        "first",
        "also first",
    ]
    assert [dictionary["timestamp"] for dictionary in moved] == [1, 2, 3, 3]


def test_move_dictionary_to_group_updates_its_timestamp_and_keeps_group_members():
    dictionaries = [
        {"timestamp": 1, "id": "first"},
        {"timestamp": 1, "id": "stay"},
        {"timestamp": 2, "id": "destination"},
    ]

    moved = move_dictionary_to_group(dictionaries, 0, 0, 1, 1)

    assert [dictionary["id"] for dictionary in moved] == [
        "stay",
        "destination",
        "first",
    ]
    assert [dictionary["timestamp"] for dictionary in moved] == [1, 2, 2]


def test_move_dictionary_removes_empty_source_group():
    dictionaries = [
        {"timestamp": 1, "id": "source"},
        {"timestamp": 2, "id": "target"},
    ]

    moved = move_dictionary_to_group(dictionaries, 0, 0, 1, 1)

    assert [dictionary["id"] for dictionary in moved] == ["target", "source"]
    assert [dictionary["timestamp"] for dictionary in moved] == [2, 2]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("not a dictionary", "Line 1"),
        ("[1, 2]", "Line 1"),
        ("{'timestamp': 1, 'valid': 1}\ninvalid", "Line 2"),
        ("{'valid': 1}", "missing 'timestamp'"),
        ("{'timestamp': 'not a time'}", "ISO-8601 date/time string or Unix timestamp"),
    ],
)
def test_parse_dictionaries_reports_invalid_lines(text, message):
    with pytest.raises(ValueError, match=message):
        parse_dictionaries(text)


def test_serialize_dictionaries_writes_one_python_literal_per_line():
    assert serialize_dictionaries([{"key": "value"}, {"number": 2}]) == (
        "{'key': 'value'}\n{'number': 2}\n"
    )


def test_parse_edited_value_accepts_literals_and_plain_text():
    assert parse_edited_value("42") == 42
    assert parse_edited_value("updated") == "updated"


def test_load_themes_reads_named_color_dictionaries(tmp_path):
    theme_path = tmp_path / "themes.json"
    theme_path.write_text(
        '{"Custom": {'
        '"background": "#000000", "panel": "#000000", "foreground": "#000000", '
        '"muted": "#000000", "accent": "#000000", "button": "#000000", '
        '"button_active": "#000000", "selection": "#000000", "heading": "#000000", '
        '"border": "#000000"}}',
        encoding="utf-8",
    )

    assert load_themes(theme_path)["Custom"]["background"] == "#000000"


def test_load_themes_rejects_missing_colors(tmp_path):
    theme_path = tmp_path / "themes.json"
    theme_path.write_text('{"Broken": {"background": "#000000"}}', encoding="utf-8")

    with pytest.raises(ValueError, match="missing colors"):
        load_themes(theme_path)


def test_project_session_round_trip_preserves_source_and_edited_working_copy():
    source = [{"timestamp": "2026-12-01T00:00:00Z", "nested": {"values": (1, 2)}, "enabled": True}]
    working = [{"timestamp": "2026-12-02T00:00:00Z", "nested": {"values": [3, 4]}, "enabled": False}]

    encoded = serialize_session(source, working)

    assert encoded.startswith(b"NDVP\x01")
    assert b"nested" not in encoded
    assert parse_session(encoded) == (source, working)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"not a session", "not a Dictionary Viewer project session"),
        (b"NDVP\x01invalid", "damaged or has an invalid format"),
    ],
)
def test_parse_session_rejects_invalid_files(data, message):
    with pytest.raises(ValueError, match=message):
        parse_session(data)
