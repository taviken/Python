from __future__ import annotations

import ast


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
        dictionaries.append(value)
    return dictionaries


def serialize_dictionaries(dictionaries: list[dict[object, object]]) -> str:
    return "".join(f"{dictionary!r}\n" for dictionary in dictionaries)


def parse_edited_value(text: str) -> object:
    try:
        return ast.literal_eval(text)
    except (SyntaxError, ValueError):
        return text
