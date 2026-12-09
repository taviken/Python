import ast
import json
from dataclasses import dataclass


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
