import pytest

from dict_viewer.data import (
    flatten_dictionary_items,
    parse_dictionaries,
    parse_edited_value,
    serialize_dictionaries,
)
from dict_viewer.project_session import parse_session, serialize_session
from dict_viewer.theme import load_themes


def test_parse_dictionaries_reads_python_literals_one_per_line():
    dictionaries = parse_dictionaries(
        "{'user': {'name': 'Ada'}, 'active': True}\n"
        "\n"
        "{'count': 3}\n"
    )

    assert dictionaries == [
        {"user": {"name": "Ada"}, "active": True},
        {"count": 3},
    ]


def test_flatten_dictionary_items_returns_leaf_paths_and_keeps_empty_dicts():
    assert flatten_dictionary_items(
        {"user": {"name": "Ada", "settings": {}}, "count": 3}
    ) == [
        (("user", "name"), "Ada"),
        (("user", "settings"), {}),
        (("count",), 3),
    ]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("not a dictionary", "Line 1"),
        ("[1, 2]", "Line 1"),
        ("{'valid': 1}\ninvalid", "Line 2"),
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
    source = [{"nested": {"values": (1, 2)}, "enabled": True}]
    working = [{"nested": {"values": [3, 4]}, "enabled": False}]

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
