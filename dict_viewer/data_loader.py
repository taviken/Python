"""Parsing, inspection, filtering, and sorting helpers for dict_viewer."""

from __future__ import annotations

import ast
import json
import os
import pprint
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Callable, Iterable, List, Optional, Tuple


_MISSING = object()


@dataclass
class ParseError:
    line_number: int
    message: str
    snippet: str = ""


@dataclass
class LoadResult:
    records: List[Any]
    source_name: str
    source_path: Optional[str] = None
    is_single_document: bool = False
    format_detected: str = "unknown"
    errors: List[ParseError] = field(default_factory=list)
    total_lines: int = 0


def _parse_single_value(text: str) -> Tuple[Any, str]:
    """Parse one complete value as JSON or a Python literal."""
    try:
        return json.loads(text), "json"
    except Exception:
        pass
    value = ast.literal_eval(text)
    return value, "python"


def _is_mapping_or_sequence(value: Any) -> bool:
    return isinstance(value, (dict, list, tuple, set, frozenset))


def parse_text(
    text: str,
    source_name: str = "<memory>",
    source_path: Optional[str] = None,
) -> LoadResult:
    """Parse text containing Python dict literals, JSON, JSONL, or dict-per-line."""
    stripped = text.strip()
    if not stripped:
        return LoadResult(
            records=[],
            source_name=source_name,
            source_path=source_path,
            format_detected="empty",
            total_lines=0,
        )

    lines = text.splitlines()
    # Try whole-document parse first for single dicts, JSON arrays, or pretty-printed objects.
    try:
        doc, fmt = _parse_single_value(stripped)
        if isinstance(doc, list):
            return LoadResult(
                records=doc,
                source_name=source_name,
                source_path=source_path,
                is_single_document=False,
                format_detected=f"{fmt}-list",
                total_lines=len(lines),
            )
        return LoadResult(
            records=[doc],
            source_name=source_name,
            source_path=source_path,
            is_single_document=True,
            format_detected=f"{fmt}-object",
            total_lines=len(lines),
        )
    except Exception:
        pass

    return _parse_lines(lines, source_name=source_name, source_path=source_path)


def _parse_lines(
    lines: Iterable[str],
    source_name: str,
    source_path: Optional[str] = None,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    total_bytes: int = 0,
    bytes_counter: Optional[Callable[[], int]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> LoadResult:
    records: List[Any] = []
    errors: List[ParseError] = []
    total_lines = 0
    py_hits = 0
    json_hits = 0

    for line_no, raw_line in enumerate(lines, start=1):
        if cancel_check and (line_no % 500 == 0) and cancel_check():
            break

        total_lines = line_no
        s = raw_line.strip()
        if not s:
            continue

        parsed = False
        # Fast path: line starts with '{' and uses single quotes -> try ast.literal_eval first.
        # Double quotes -> try json.loads first.
        prefer_python = "'" in s and '"' not in s
        if prefer_python:
            try:
                records.append(ast.literal_eval(s))
                py_hits += 1
                parsed = True
            except Exception as py_err:
                try:
                    records.append(json.loads(s))
                    json_hits += 1
                    parsed = True
                except Exception:
                    errors.append(
                        ParseError(
                            line_number=line_no,
                            message=str(py_err),
                            snippet=s[:120],
                        )
                    )
        else:
            try:
                records.append(json.loads(s))
                json_hits += 1
                parsed = True
            except Exception:
                try:
                    records.append(ast.literal_eval(s))
                    py_hits += 1
                    parsed = True
                except Exception as py_err:
                    errors.append(
                        ParseError(
                            line_number=line_no,
                            message=str(py_err),
                            snippet=s[:120],
                        )
                    )

        if parsed and progress_cb and line_no % 1000 == 0:
            done = bytes_counter() if bytes_counter else line_no
            progress_cb(done, total_bytes)

    if py_hits and json_hits:
        fmt = "mixed-lines"
    elif py_hits:
        fmt = "python-lines"
    elif json_hits:
        fmt = "jsonl"
    else:
        fmt = "unknown"

    return LoadResult(
        records=records,
        source_name=source_name,
        source_path=source_path,
        is_single_document=False,
        format_detected=fmt,
        errors=errors,
        total_lines=total_lines,
    )


def load_file(
    path: str,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    encoding: str = "utf-8",
) -> LoadResult:
    """Load dictionaries/records from a file efficiently.

    Streams line-by-line for line-delimited files (including large 50k+ line files),
    falling back to whole-document parsing for single/pretty-printed JSON or Python dicts.
    """
    abs_path = os.path.abspath(path)
    source_name = os.path.basename(abs_path)
    file_size = os.path.getsize(abs_path)

    if file_size == 0:
        return LoadResult(
            records=[],
            source_name=source_name,
            source_path=abs_path,
            format_detected="empty",
            total_lines=0,
        )

    # Peek at the first non-empty line to decide whether to stream directly.
    first_nonempty = ""
    with open(abs_path, "r", encoding=encoding, errors="replace") as fh:
        for line in fh:
            s = line.strip()
            if s:
                first_nonempty = s
                break

    # If the first non-empty line itself parses cleanly as a complete dict/list/value,
    # stream the file line by line (handles large.txt without loading full raw text).
    if first_nonempty:
        try:
            _parse_single_value(first_nonempty)
            is_single_line_records = True
        except Exception:
            is_single_line_records = False
    else:
        is_single_line_records = False

    if is_single_line_records:
        with open(abs_path, "r", encoding=encoding, errors="replace") as fh:
            def _bytes_read() -> int:
                try:
                    return fh.tell()
                except Exception:
                    return 0

            result = _parse_lines(
                fh,
                source_name=source_name,
                source_path=abs_path,
                progress_cb=progress_cb,
                total_bytes=file_size,
                bytes_counter=_bytes_read,
                cancel_check=cancel_check,
            )

        # If there was exactly one record and no errors, treat it as a single document
        # so the tree starts directly at its keys instead of wrapping in [0].
        if len(result.records) == 1 and not result.errors:
            if isinstance(result.records[0], list):
                result.records = result.records[0]
                result.is_single_document = False
                result.format_detected = result.format_detected.replace("-lines", "-list")
            else:
                result.is_single_document = True
                result.format_detected = result.format_detected.replace("-lines", "-object")
        return result

    with open(abs_path, "r", encoding=encoding, errors="replace") as fh:
        text = fh.read()
    return parse_text(text, source_name=source_name, source_path=abs_path)


def type_name(value: Any) -> str:
    if value is None:
        return "None"
    return type(value).__name__


def summarize_value(value: Any, max_len: int = 120) -> str:
    """Create a concise single-line preview for Treeview display."""
    if isinstance(value, dict):
        n = len(value)
        if n == 0:
            return "{}"
        keys = list(value.keys())
        preview_parts = []
        for k in keys[:5]:
            v = value[k]
            if isinstance(v, (dict, list, tuple, set, frozenset)):
                v_str = "{...}" if isinstance(v, dict) else f"[{len(v)}]"
            else:
                v_str = repr(v)
                if len(v_str) > 24:
                    v_str = v_str[:21] + "..."
            preview_parts.append(f"{k}: {v_str}")
        suffix = ", ..." if n > 5 else ""
        text = "{" + ", ".join(preview_parts) + suffix + "}"
        return text if len(text) <= max_len else text[: max_len - 3] + "..."

    if isinstance(value, (list, tuple)):
        n = len(value)
        open_b, close_b = ("[", "]") if isinstance(value, list) else ("(", ")")
        if n == 0:
            return f"{open_b}{close_b}"
        preview_parts = []
        for item in value[:5]:
            if isinstance(item, dict):
                preview_parts.append(f"{{...({len(item)})}}")
            elif isinstance(item, (list, tuple)):
                preview_parts.append(f"[{len(item)}]")
            else:
                s = repr(item)
                preview_parts.append(s if len(s) <= 20 else s[:17] + "...")
        suffix = ", ..." if n > 5 else ""
        text = f"{open_b}{', '.join(preview_parts)}{suffix}{close_b}"
        return text if len(text) <= max_len else text[: max_len - 3] + "..."

    if isinstance(value, (set, frozenset)):
        return f"{type_name(value)} ({len(value)} items)"

    if isinstance(value, str):
        compact = value.replace("\r\n", "\\n").replace("\n", "\\n").replace("\t", "\\t")
        if len(compact) > max_len:
            return compact[: max_len - 3] + "..."
        return compact

    text = repr(value)
    return text if len(text) <= max_len else text[: max_len - 3] + "..."


def format_value(value: Any, mode: str = "python", width: int = 88) -> str:
    """Format a value for the detail inspector pane."""
    if mode == "json":
        try:
            return json.dumps(value, indent=2, ensure_ascii=False, default=str)
        except Exception:
            return pprint.pformat(value, indent=2, width=width, sort_dicts=False)
    if mode == "compact":
        return repr(value)
    return pprint.pformat(value, indent=2, width=width, sort_dicts=False)


def iter_children(value: Any) -> Iterable[Tuple[str, Any]]:
    """Yield (label, child_value) pairs for container types."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield str(k), v
    elif isinstance(value, (list, tuple)):
        for idx, v in enumerate(value):
            yield f"[{idx}]", v
    elif isinstance(value, (set, frozenset)):
        for idx, v in enumerate(value):
            yield f"[{idx}]", v


def is_expandable(value: Any) -> bool:
    if isinstance(value, (dict, list, tuple, set, frozenset)):
        return len(value) > 0
    return False


def discover_paths(
    records: List[Any],
    sample_size: int = 200,
    max_depth: int = 5,
    max_paths: int = 100,
) -> List[str]:
    """Collect dot-separated key paths from a sample of records for sorting/filtering."""
    seen = set()
    ordered: List[str] = []

    def _walk(obj: Any, prefix: str, depth: int) -> None:
        if depth > max_depth or len(ordered) >= max_paths:
            return
        if isinstance(obj, dict):
            for k, v in obj.items():
                key_str = str(k)
                path = f"{prefix}.{key_str}" if prefix else key_str
                if path not in seen:
                    seen.add(path)
                    ordered.append(path)
                    if len(ordered) >= max_paths:
                        return
                if isinstance(v, dict):
                    _walk(v, path, depth + 1)

    for rec in records[:sample_size]:
        _walk(rec, "", 0)
        if len(ordered) >= max_paths:
            break
    return ordered


def get_by_path(obj: Any, dot_path: str) -> Any:
    """Resolve a dot-separated path (e.g. 'event.id' or 'items.0.name') against obj."""
    if not dot_path:
        return obj
    cur = obj
    for part in dot_path.split("."):
        if isinstance(cur, dict):
            if part in cur:
                cur = cur[part]
            else:
                # Match non-string dict keys by their string form.
                found = False
                for k, v in cur.items():
                    if str(k) == part:
                        cur = v
                        found = True
                        break
                if not found:
                    return _MISSING
        elif isinstance(cur, (list, tuple)):
            idx_str = part.strip("[]")
            try:
                cur = cur[int(idx_str)]
            except (ValueError, IndexError):
                return _MISSING
        else:
            return _MISSING
    return cur


def make_sort_key(dot_path: str) -> Callable[[Any], Tuple[int, int, Any]]:
    """Build a total-order sort key tolerant of missing or mixed-type values."""
    def _key(record: Any) -> Tuple[int, int, Any]:
        val = get_by_path(record, dot_path)
        if val is _MISSING or val is None:
            return (2, 0, "")
        if isinstance(val, bool):
            return (0, 0, int(val))
        if isinstance(val, (int, float)):
            return (0, 0, val)
        if isinstance(val, str):
            return (0, 1, val.lower())
        return (1, 0, str(val))

    return _key


def _contains_match(value: Any, needle: str, case_sensitive: bool) -> bool:
    if isinstance(value, dict):
        for k, v in value.items():
            ks = str(k)
            if not case_sensitive:
                ks = ks.lower()
            if needle in ks or _contains_match(v, needle, case_sensitive):
                return True
        return False
    if isinstance(value, (list, tuple, set, frozenset)):
        return any(_contains_match(item, needle, case_sensitive) for item in value)
    text = str(value)
    if not case_sensitive:
        text = text.lower()
    return needle in text


def matches_query(
    record: Any,
    query: str,
    key_path: str = "",
    case_sensitive: bool = False,
) -> bool:
    """Return True if record matches the search query (optionally scoped to key_path)."""
    if not query:
        return True
    needle = query if case_sensitive else query.lower()
    if key_path:
        target = get_by_path(record, key_path)
        if target is _MISSING:
            return False
        return _contains_match(target, needle, case_sensitive)
    return _contains_match(record, needle, case_sensitive)


def format_path_segment(parent_path: str, label: str) -> str:
    """Join a dot-path cleanly with either dict key or [index] segment."""
    if label.startswith("[") and label.endswith("]"):
        return f"{parent_path}{label}"
    if not parent_path:
        return label
    return f"{parent_path}.{label}"


def is_container(value: Any) -> bool:
    return _is_mapping_or_sequence(value)


def parse_editor_value(raw_text: str, mode: str = "auto") -> Any:
    """Parse user-entered text into a Python value according to the selected mode.

    Raises ValueError with a concise message if the input cannot be parsed as that type.
    """
    m = mode.lower()
    if m == "str":
        return raw_text
    if m == "none":
        return None

    stripped = raw_text.strip()
    if m == "bool":
        lower = stripped.lower()
        if lower in ("true", "1", "yes"):
            return True
        if lower in ("false", "0", "no"):
            return False
        raise ValueError("Enter True/False (or 1/0, yes/no) for bool.")
    if m == "int":
        try:
            return int(stripped, 0)
        except ValueError as exc:
            raise ValueError(f"Invalid integer: {exc}") from exc
    if m == "float":
        try:
            return float(stripped)
        except ValueError as exc:
            raise ValueError(f"Invalid float: {exc}") from exc
    if m == "json":
        try:
            return json.loads(stripped)
        except Exception as exc:
            raise ValueError(f"Invalid JSON: {exc}") from exc
    if m in ("dict", "list", "tuple"):
        try:
            val = ast.literal_eval(stripped)
        except Exception:
            try:
                val = json.loads(stripped)
            except Exception as exc:
                raise ValueError(f"Invalid {m} literal: {exc}") from exc
        if m == "dict" and not isinstance(val, dict):
            raise ValueError(f"Expected dict, got {type_name(val)}.")
        if m == "list" and not isinstance(val, list):
            raise ValueError(f"Expected list, got {type_name(val)}.")
        if m == "tuple" and not isinstance(val, tuple):
            raise ValueError(f"Expected tuple, got {type_name(val)}.")
        return val

    # Default: auto (Python literal, then JSON literal)
    if not stripped:
        raise ValueError("Value is empty. Enter a literal or choose 'str' / 'None'.")
    try:
        return ast.literal_eval(stripped)
    except Exception as py_err:
        try:
            return json.loads(stripped)
        except Exception:
            raise ValueError(
                f"Could not parse literal ({py_err}). Quote text or choose type 'str'."
            ) from py_err


def infer_save_format(
    path: str,
    format_hint: Optional[str] = None,
    is_single_document: bool = False,
) -> str:
    """Choose an output serialization format based on extension and original format."""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".jsonl", ".ndjson"):
        return "jsonl"
    if ext == ".json":
        return "json-object" if is_single_document else "json-list"
    if format_hint in ("python-lines", "jsonl", "python-object", "python-list", "json-object", "json-list"):
        if is_single_document and format_hint.endswith("-lines"):
            return "python-object" if format_hint.startswith("python") else "json-object"
        return format_hint
    return "python-object" if is_single_document else "python-lines"


def save_file(
    path: str,
    records: List[Any],
    is_single_document: bool = False,
    format_hint: Optional[str] = None,
    encoding: str = "utf-8",
) -> str:
    """Serialize records back to disk, returning the format used."""
    fmt = infer_save_format(path, format_hint=format_hint, is_single_document=is_single_document)
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)

    with open(abs_path, "w", encoding=encoding, newline="\n") as fh:
        if fmt == "python-lines":
            for idx, rec in enumerate(records):
                if idx > 0:
                    fh.write("\n")
                fh.write(repr(rec))
        elif fmt == "jsonl":
            for idx, rec in enumerate(records):
                if idx > 0:
                    fh.write("\n")
                fh.write(json.dumps(rec, ensure_ascii=False, default=str))
        elif fmt == "json-object":
            payload = records[0] if records else {}
            json.dump(payload, fh, indent=2, ensure_ascii=False, default=str)
        elif fmt == "json-list":
            json.dump(records, fh, indent=2, ensure_ascii=False, default=str)
        elif fmt == "python-object":
            payload = records[0] if records else {}
            fh.write(pprint.pformat(payload, indent=2, width=100, sort_dicts=False))
        elif fmt == "python-list":
            fh.write(pprint.pformat(records, indent=2, width=100, sort_dicts=False))
        else:
            for idx, rec in enumerate(records):
                if idx > 0:
                    fh.write("\n")
                fh.write(repr(rec))
            fmt = "python-lines"

    return fmt


def flatten_dict(
    obj: Any,
    prefix: str = "",
    sep: str = ".",
    exclude_keys: Tuple[str, ...] = (),
) -> List[Tuple[str, Any]]:
    """Flatten a nested dict/list structure into ordered (path, value) pairs.

    Dict keys are joined with `sep` (e.g. 'event.payload.foo'). Non-empty lists/tuples
    use bracket indices (e.g. 'items[0].name'). Empty containers are preserved as leaves.
    Top-level keys listed in `exclude_keys` are omitted from the output.
    """
    excluded = set(exclude_keys)
    items: List[Tuple[str, Any]] = []

    def _walk(cur: Any, path: str, is_root: bool) -> None:
        if isinstance(cur, dict):
            if not cur:
                if path:
                    items.append((path, cur))
                return
            for k, v in cur.items():
                key_str = str(k)
                if is_root and key_str in excluded:
                    continue
                next_path = f"{path}{sep}{key_str}" if path else key_str
                _walk(v, next_path, False)
        elif isinstance(cur, list):
            if not cur:
                items.append((path, cur))
                return
            for idx, v in enumerate(cur):
                next_path = f"{path}[{idx}]"
                _walk(v, next_path, False)
        else:
            items.append((path, cur))

    _walk(obj, prefix, True)
    return items


def _split_flat_path(path: str, sep: str = ".") -> List[Any]:
    """Parse a flattened path like 'event.items[0].name' into dict keys / list indices."""
    tokens: List[Any] = []
    buf = ""
    i = 0
    n = len(path)
    while i < n:
        ch = path[i]
        if ch == sep:
            if buf:
                tokens.append(buf)
                buf = ""
            i += 1
        elif ch == "[":
            if buf:
                tokens.append(buf)
                buf = ""
            end = path.find("]", i + 1)
            if end == -1:
                raise ValueError(f"Unclosed '[' in path '{path}'.")
            idx_str = path[i + 1 : end]
            try:
                tokens.append(int(idx_str))
            except ValueError as exc:
                raise ValueError(f"Invalid list index '[{idx_str}]' in path '{path}'.") from exc
            i = end + 1
        else:
            buf += ch
            i += 1
    if buf:
        tokens.append(buf)
    return tokens


def set_by_path(obj: Any, path: str, value: Any, sep: str = ".") -> None:
    """Set a value inside a nested dict/list using a flattened path, creating dicts as needed."""
    tokens = _split_flat_path(path, sep=sep)
    if not tokens:
        raise ValueError("Path cannot be empty.")

    cur = obj
    for i, tok in enumerate(tokens[:-1]):
        next_tok = tokens[i + 1]
        if isinstance(tok, int):
            if not isinstance(cur, list):
                raise TypeError(f"Expected list before index [{tok}] in '{path}'.")
            cur = cur[tok]
        else:
            if not isinstance(cur, dict):
                raise TypeError(f"Expected dict before key '{tok}' in '{path}'.")
            if tok not in cur:
                # Match non-string key if present
                matched = next((k for k in cur if str(k) == tok), _MISSING)
                if matched is not _MISSING:
                    cur = cur[matched]
                    continue
                if isinstance(next_tok, int):
                    raise KeyError(f"Cannot auto-create list at '{tok}' in '{path}'.")
                cur[tok] = {}
            cur = cur[tok]

    last = tokens[-1]
    if isinstance(last, int):
        if not isinstance(cur, list):
            raise TypeError(f"Expected list for index [{last}] in '{path}'.")
        cur[last] = value
    else:
        if not isinstance(cur, dict):
            raise TypeError(f"Expected dict for key '{last}' in '{path}'.")
        matched = last if last in cur else next((k for k in cur if str(k) == last), last)
        cur[matched] = value


def delete_by_path(obj: Any, path: str, sep: str = ".") -> None:
    """Delete a nested key or list element addressed by a flattened path."""
    tokens = _split_flat_path(path, sep=sep)
    if not tokens:
        raise ValueError("Path cannot be empty.")

    cur = obj
    for tok in tokens[:-1]:
        if isinstance(tok, int):
            if not isinstance(cur, list):
                raise TypeError(f"Expected list before index [{tok}] in '{path}'.")
            cur = cur[tok]
        else:
            if not isinstance(cur, dict):
                raise TypeError(f"Expected dict before key '{tok}' in '{path}'.")
            matched = tok if tok in cur else next((k for k in cur if str(k) == tok), _MISSING)
            if matched is _MISSING:
                raise KeyError(f"Path '{path}' not found.")
            cur = cur[matched]

    last = tokens[-1]
    if isinstance(last, int):
        if not isinstance(cur, list):
            raise TypeError(f"Expected list for index [{last}] in '{path}'.")
        del cur[last]
    else:
        if not isinstance(cur, dict):
            raise TypeError(f"Expected dict for key '{last}' in '{path}'.")
        matched = last if last in cur else next((k for k in cur if str(k) == last), _MISSING)
        if matched is _MISSING:
            raise KeyError(f"Path '{path}' not found.")
        del cur[matched]


def parse_timestamp(value: Any) -> Optional[datetime]:
    """Parse common timestamp representations into a datetime, or None if invalid."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value)
        except (OSError, OverflowError, ValueError):
            return None
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        try:
            return datetime.fromisoformat(s)
        except ValueError:
            pass
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d"):
            try:
                return datetime.strptime(s, fmt)
            except ValueError:
                continue
    return None


def timestamp_sort_key(record: Any) -> Tuple[int, float, str]:
    """Sort key ordering records chronologically by their 'timestamp' key."""
    if isinstance(record, dict) and "timestamp" in record:
        raw = record["timestamp"]
        dt = parse_timestamp(raw)
        if dt is not None:
            # Normalize aware datetimes to UTC epoch for safe comparison
            try:
                ts_val = dt.timestamp()
            except (OSError, OverflowError, ValueError):
                ts_val = 0.0
            return (0, ts_val, str(raw))
        return (1, 0.0, str(raw))
    return (2, 0.0, "")


def format_timestamp_label(record: Any) -> str:
    """Return a concise timestamp string for a timeline card header."""
    if isinstance(record, dict) and "timestamp" in record:
        raw = record["timestamp"]
        return str(raw)
    return "(no timestamp)"


def canonical_timestamp_key(record: Any) -> Tuple[str, str, Any]:
    """Return (group_key, display_label, raw_timestamp_value) for grouping records."""
    if isinstance(record, dict) and "timestamp" in record:
        raw = record["timestamp"]
        label = str(raw)
        dt = parse_timestamp(raw)
        if dt is not None:
            return (dt.isoformat(), label, raw)
        return (label, label, raw)
    return ("__no_timestamp__", "(no timestamp)", None)


def group_records_by_timestamp(
    records: List[Any],
    indices: Optional[Iterable[int]] = None,
) -> List[Tuple[str, str, Any, List[int]]]:
    """Group record indices that share the same timestamp, preserving first-seen order.

    Returns a list of (group_key, display_label, sample_raw_timestamp, [orig_idx, ...]).
    """
    idx_iter = range(len(records)) if indices is None else indices
    buckets: dict[str, Tuple[str, Any, List[int]]] = {}
    order: List[str] = []
    for orig_idx in idx_iter:
        rec = records[orig_idx]
        gkey, label, raw_ts = canonical_timestamp_key(rec)
        if gkey not in buckets:
            buckets[gkey] = (label, raw_ts, [])
            order.append(gkey)
        buckets[gkey][2].append(orig_idx)
    return [(k, buckets[k][0], buckets[k][1], buckets[k][2]) for k in order]
