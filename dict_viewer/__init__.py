"""Pure-Python tkinter/ttk dictionary viewer package."""

from .app import DictViewerApp, main, view_dict
from .data_loader import LoadResult, ParseError, load_file, parse_text

__all__ = [
    "DictViewerApp",
    "LoadResult",
    "ParseError",
    "load_file",
    "main",
    "parse_text",
    "view_dict",
]
