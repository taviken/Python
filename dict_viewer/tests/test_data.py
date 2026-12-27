import pytest

from dict_viewer.data import parse_dictionaries, parse_edited_value, serialize_dictionaries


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
