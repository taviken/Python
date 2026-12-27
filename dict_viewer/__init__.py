"""Pure-Python tkinter/ttk dual-pane dictionary viewer & grouped timeline editor package."""

from .app import DictViewerApp, EditorPane, ReferencePane, TimelineEditorPane, main, view_dict
from .data_loader import (
    LoadResult,
    ParseError,
    canonical_timestamp_key,
    delete_by_path,
    flatten_dict,
    group_records_by_timestamp,
    load_file,
    parse_editor_value,
    parse_text,
    parse_timestamp,
    save_file,
    set_by_path,
    timestamp_sort_key,
)
from .themes import DARK_THEME, LIGHT_THEME, get_theme

__all__ = [
    "DARK_THEME",
    "DictViewerApp",
    "EditorPane",
    "LIGHT_THEME",
    "LoadResult",
    "ParseError",
    "ReferencePane",
    "TimelineEditorPane",
    "canonical_timestamp_key",
    "delete_by_path",
    "flatten_dict",
    "get_theme",
    "group_records_by_timestamp",
    "load_file",
    "main",
    "parse_editor_value",
    "parse_text",
    "parse_timestamp",
    "save_file",
    "set_by_path",
    "timestamp_sort_key",
    "view_dict",
]
