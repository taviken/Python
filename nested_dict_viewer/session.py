from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox

from .data import (
    Record,
    parse_project,
    parse_records,
    serialize_project,
    serialize_records,
)


class ViewerSessionMixin:
    def save_copied_records(self) -> None:
        items = self.copied_tree.get_children()
        if not items:
            messagebox.showinfo(
                "No records to save",
                "Copy at least one dictionary into the right pane first.",
                parent=self.root,
            )
            return

        selected = filedialog.asksaveasfilename(
            title="Save copied records",
            defaultextension=".jsonl",
            filetypes=(
                ("JSON Lines files", "*.jsonl"),
                ("Text files", "*.txt"),
                ("All files", "*"),
            ),
        )
        if not selected:
            return

        try:
            output = serialize_records(
                [self._copied_fields[item] for item in items]
            )
            Path(selected).write_text(output, encoding="utf-8")
        except (OSError, UnicodeError, TypeError, ValueError) as error:
            messagebox.showerror("Could not save records", str(error), parent=self.root)
            return

        messagebox.showinfo(
            "Records saved",
            f"Saved {len(items)} edited, ordered records to:\n{selected}",
            parent=self.root,
        )

    def open_file(self) -> None:
        selected = filedialog.askopenfilename(
            title="Open dictionary file",
            filetypes=(
                ("Text and JSON Lines files", "*.txt *.jsonl *.ndjson"),
                ("All files", "*"),
            ),
        )
        if not selected:
            return

        path = Path(selected)
        try:
            records = parse_records(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, ValueError) as error:
            messagebox.showerror("Could not load file", str(error), parent=self.root)
            return

        self._show_records(records)
        self.path_label.configure(text=str(path))
        self._update_status()

    def save_project(self) -> None:
        selected = filedialog.asksaveasfilename(
            title="Save project",
            defaultextension=".ndvp",
            filetypes=(
                ("Nested Dictionary Viewer projects", "*.ndvp"),
                ("JSON files", "*.json"),
                ("All files", "*"),
            ),
        )
        if not selected:
            return

        copied_items = self.copied_tree.get_children()
        active_filter = None
        if self._active_key_filter is not None:
            key, operator, value = self._active_key_filter
            active_filter = {"key": key, "operator": operator, "value": value}
        try:
            project = {
                "source_records": [
                    {"line_number": record.line_number, "fields": record.fields}
                    for _index, record in self._loaded_records
                ],
                "copied_records": [
                    {
                        "line_number": self._copied_line_numbers.get(item, 0),
                        "fields": self._copied_fields[item],
                    }
                    for item in copied_items
                ],
                "timestamp_delta_seconds": float(self.delta_var.get()),
                "timestamp_origin": (
                    self._timestamp_origin.isoformat()
                    if self._timestamp_origin is not None
                    else None
                ),
                "timestamp_anchors": [
                    (
                        self._timestamp_anchors[item].isoformat()
                        if item in self._timestamp_anchors
                        else None
                    )
                    for item in copied_items
                ],
                "filter_history": self._filter_history,
                "filter_query": self.key_query_var.get(),
                "active_filter": active_filter,
            }
            Path(selected).write_bytes(
                serialize_project(project),
            )
        except (OSError, UnicodeError, TypeError, ValueError) as error:
            messagebox.showerror("Could not save project", str(error), parent=self.root)
            return

        messagebox.showinfo(
            "Project saved",
            f"Saved project to:\n{selected}",
            parent=self.root,
        )

    def open_project(self) -> None:
        selected = filedialog.askopenfilename(
            title="Open project",
            filetypes=(
                ("Nested Dictionary Viewer projects", "*.ndvp"),
                ("JSON files", "*.json"),
                ("All files", "*"),
            ),
        )
        if not selected:
            return

        try:
            project = parse_project(Path(selected).read_bytes())
        except (OSError, UnicodeError, ValueError) as error:
            messagebox.showerror("Could not open project", str(error), parent=self.root)
            return

        self._restore_project(project)
        self.path_label.configure(text=f"Project: {selected}")
        self._update_status()

    def _restore_project(self, project: dict[str, object]) -> None:
        source_records = [
            Record(entry["line_number"], entry["fields"])
            for entry in project["source_records"]
        ]
        copied_records = project["copied_records"]
        self._show_records(source_records)

        for index, entry in enumerate(copied_records, start=1):
            record = Record(entry["line_number"], deepcopy(entry["fields"]))
            parent = self._insert_record(self.copied_tree, index, record)
            self._copied_fields[parent] = record.fields
            self._copied_line_numbers[parent] = record.line_number

        self.delta_var.set(str(project["timestamp_delta_seconds"]))
        origin_value = project["timestamp_origin"]
        self._timestamp_origin = (
            datetime.fromisoformat(origin_value) if origin_value is not None else None
        )
        for item, anchor in zip(
            self.copied_tree.get_children(),
            project["timestamp_anchors"],
        ):
            if anchor is not None:
                self._timestamp_anchors[item] = datetime.fromisoformat(anchor)

        self._filter_history = list(project["filter_history"])
        self.key_query_var.set(project["filter_query"])
        active_filter = project["active_filter"]
        if (
            active_filter is not None
            and active_filter["key"] in self._all_source_keys
        ):
            self._active_key_filter = (
                active_filter["key"],
                active_filter["operator"],
                active_filter["value"],
            )
        self._refresh_source_tree()

    def _renumber_copied_records(self) -> None:
        for index, item in enumerate(self.copied_tree.get_children(), start=1):
            self.copied_tree.item(item, text=str(index))

    def _show_records(self, records: list[Record]) -> None:
        self.copied_tree.delete(*self.copied_tree.get_children())
        self._source_records.clear()
        self._copied_fields.clear()
        self._copied_line_numbers.clear()
        self._timestamp_anchors.clear()
        self._timestamp_origin = None
        self._loaded_records = list(enumerate(records, start=1))
        self._all_source_keys = {key for record in records for key in record.fields}
        self._active_key_filter = None
        self.key_query_var.set("")
        self._refresh_source_tree()
