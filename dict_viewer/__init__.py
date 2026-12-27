"""Pure-Python tkinter/ttk dual-pane dictionary viewer & editor package."""

from .app import DictViewerApp, EditorPane, ReferencePane, main, view_dict
from .data_loader import (
    LoadResult,
    ParseError,
    load_file,
    parse_editor_value,
    parse_text,
    save_file,
)

__all__ = [
    "DictViewerApp",
    "EditorPane",
    "LoadResult",
    "ParseError",
    "ReferencePane",
    "load_file",
    "main",
    "parse_editor_value",
    "parse_text",
    "save_file",
    "view_dict",
]
