from __future__ import annotations

from datetime import datetime
import tkinter as tk

from .clipboard import ViewerClipboardMixin
from .data import Record
from .editing import ViewerEditingMixin
from .reordering import ViewerReorderingMixin
from .search import ViewerSearchMixin
from .session import ViewerSessionMixin
from .theme import BACKGROUND
from .ui import ViewerLayoutMixin


class NestedDictViewer(
    ViewerLayoutMixin,
    ViewerSessionMixin,
    ViewerSearchMixin,
    ViewerClipboardMixin,
    ViewerEditingMixin,
    ViewerReorderingMixin,
):
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Nested Dictionary Viewer")
        self.root.geometry("1280x720")
        self.root.minsize(880, 500)
        self.root.configure(bg=BACKGROUND)

        self._source_records: dict[str, tuple[int, Record]] = {}
        self._loaded_records: list[tuple[int, Record]] = []
        self._all_source_keys: set[str] = set()
        self._active_key_filter: tuple[str, str, object] | None = None
        self._filter_history: list[str] = []
        self._copied_fields: dict[str, dict[str, object]] = {}
        self._copied_line_numbers: dict[str, int] = {}
        self._timestamp_anchors: dict[str, datetime] = {}
        self._record_clipboard: tuple[int, dict[str, object]] | None = None
        self._field_clipboard: tuple[str, object] | None = None
        self._timestamp_origin: datetime | None = None
        self._drag_item: str | None = None
        self._active_value_editor: tk.Entry | None = None

        self._configure_style()
        self._build_layout()

    def _update_status(self) -> None:
        record_count = len(self._source_records)
        copied_count = len(self.copied_tree.get_children())
        filter_hint = ""
        if self._active_key_filter is not None:
            key, operator, value = self._active_key_filter
            display_operator = "=" if operator == "==" else operator
            filter_hint = f" · Filter: {key} {display_operator} {value!r}"
        timestamp_hint = (
            " · Timestamps start at the first copied record"
            if self._timestamp_origin is not None
            else ""
        )
        self.status_label.configure(
            text=(
                f"{record_count} dictionaries · {copied_count} copied"
                " · Double-click a key or value to edit"
                f"{filter_hint}"
                f"{timestamp_hint}"
                " · Select and copy records, then drag to reorder"
            )
        )


def main() -> None:
    root = tk.Tk()
    NestedDictViewer(root)
    root.mainloop()


if __name__ == "__main__":
    main()
