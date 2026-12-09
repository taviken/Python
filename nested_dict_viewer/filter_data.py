import re

from .record_data import unflatten_dict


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
