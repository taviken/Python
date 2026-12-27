from __future__ import annotations

import json
import zlib

from .data import parse_dictionaries, serialize_dictionaries


_MAGIC = b"NDVP\x01"


def serialize_session(
    source: list[dict[object, object]],
    working: list[dict[object, object]],
) -> bytes:
    payload = json.dumps(
        {
            "version": 1,
            "source": serialize_dictionaries(source),
            "working": serialize_dictionaries(working),
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return _MAGIC + zlib.compress(payload)


def parse_session(
    data: bytes,
) -> tuple[list[dict[object, object]], list[dict[object, object]]]:
    if not data.startswith(_MAGIC):
        raise ValueError("This is not a Dictionary Viewer project session.")

    try:
        payload = json.loads(zlib.decompress(data[len(_MAGIC) :]).decode("utf-8"))
    except (zlib.error, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("The project session is damaged or has an invalid format.") from error

    if (
        not isinstance(payload, dict)
        or type(payload.get("version")) is not int
        or payload["version"] != 1
        or not isinstance(payload.get("source"), str)
        or not isinstance(payload.get("working"), str)
    ):
        raise ValueError("The project session has an unsupported version or invalid data.")

    return (
        parse_dictionaries(payload["source"]),
        parse_dictionaries(payload["working"]),
    )
