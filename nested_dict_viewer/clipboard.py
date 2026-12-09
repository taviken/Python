from __future__ import annotations

from copy import deepcopy
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from .data import (
    TIMESTAMP_KEY,
    Record,
    copied_key_name,
    parse_edited_value,
    serialize_records,
)
from .theme import FOREGROUND


class ViewerClipboardMixin:
    def _copy_selected_records(self) -> None:
        selected = sorted(
            (
                self._source_records[item]
                for item in self.source_tree.selection()
                if item in self._source_records
            ),
            key=lambda entry: entry[0],
        )
        if not selected:
            return
        if not self._resequence_copied_timestamps():
            return

        added_items = []
        for index, record in selected:
            parent = self._insert_record(self.copied_tree, index, record)
            self._copied_fields[parent] = deepcopy(record.fields)
            self._copied_line_numbers[parent] = record.line_number
            added_items.append(parent)
        if not self._resequence_copied_timestamps():
            for item in added_items:
                self.copied_tree.delete(item)
                self._copied_fields.pop(item, None)
                self._copied_line_numbers.pop(item, None)
            self._sync_tree_expansion_button(self.copied_tree)
        self._renumber_copied_records()
        self._update_status()

    def _show_record_context_menu(self, event: tk.Event) -> str:
        tree = event.widget
        item = tree.identify_row(event.y)
        field_item = item if item and tree.parent(item) else None
        record_item = (tree.parent(item) if field_item else item) if item else None
        if record_item:
            tree.selection_set(record_item)
            tree.focus(record_item)

        menu = tk.Menu(
            self.root,
            tearoff=False,
            bg="#292d37",
            fg=FOREGROUND,
            activebackground="#39445c",
            activeforeground=FOREGROUND,
        )
        if record_item and tree is self.copied_tree:
            menu.add_command(
                label="Add key/value pair…",
                command=lambda: self._prompt_add_field_pair(tree, record_item),
            )
        if field_item:
            menu.add_command(
                label="Copy key/value pair",
                command=lambda: self._copy_field_pair(tree, field_item),
            )
            if tree is self.copied_tree:
                menu.add_command(
                    label="Delete key/value pair",
                    command=lambda: self._delete_field_pair(tree, field_item),
                )
        if record_item:
            menu.add_command(
                label="Copy record",
                command=lambda: self._copy_record_to_clipboard(tree, record_item),
            )

        if record_item or self._record_clipboard or self._field_clipboard:
            menu.add_separator()
        if tree is self.copied_tree:
            paste_label = "Paste record here" if record_item else "Paste record at end"
            paste_target = record_item
        else:
            paste_label = "Paste into copied records"
            paste_target = None
        menu.add_command(
            label=paste_label,
            command=lambda: self._paste_record(paste_target),
            state="normal" if self._record_clipboard else "disabled",
        )
        if record_item and tree is self.copied_tree:
            menu.add_command(
                label="Paste key/value pair",
                command=lambda: self._paste_field_pair(tree, record_item),
                state="normal" if self._field_clipboard else "disabled",
            )
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"

    def _copy_record_to_clipboard(self, tree: ttk.Treeview, item: str | None) -> None:
        if not item:
            return

        if tree is self.source_tree:
            source_record = self._source_records.get(item)
            if source_record is None:
                return
            _index, record = source_record
            fields = record.fields
            line_number = record.line_number
        else:
            fields = self._copied_fields.get(item)
            if fields is None:
                return
            line_number = self._copied_line_numbers.get(item, 0)

        self._record_clipboard = (line_number, deepcopy(fields))

    def _copy_field_pair(self, tree: ttk.Treeview, item: str) -> None:
        parent = tree.parent(item)
        values = tree.item(item, "values")
        if not parent or len(values) < 2:
            return

        fields = self._get_record_fields(tree, parent)
        key = values[0]
        if fields is not None and key in fields:
            self._field_clipboard = (key, deepcopy(fields[key]))

    def _prompt_add_field_pair(self, tree: ttk.Treeview, parent: str) -> None:
        if tree is not self.copied_tree:
            return
        key = simpledialog.askstring(
            "Add key/value pair",
            "Key (use dots for nested paths):",
            parent=self.root,
        )
        if key is None:
            return
        if not self._valid_flattened_key(key):
            messagebox.showerror(
                "Invalid key",
                "Enter a non-empty key without empty dotted path segments.",
                parent=self.root,
            )
            return

        value_text = simpledialog.askstring(
            "Add key/value pair",
            f"Value for {key}:",
            parent=self.root,
        )
        if value_text is None:
            return
        self._write_field_pair(tree, parent, key, parse_edited_value(value_text))

    @staticmethod
    def _valid_flattened_key(key: str) -> bool:
        return bool(key) and all(part.strip() for part in key.split("."))

    def _paste_field_pair(self, tree: ttk.Treeview, parent: str) -> None:
        if tree is not self.copied_tree or not self._field_clipboard:
            return
        key, value = self._field_clipboard
        fields = self._get_record_fields(tree, parent)
        if fields is None:
            return
        if key in fields:
            key = copied_key_name(key, set(fields))
        self._write_field_pair(tree, parent, key, deepcopy(value))

    def _paste_record(self, before_item: str | None = None) -> None:
        if not self._record_clipboard:
            return
        if not self._resequence_copied_timestamps():
            return

        line_number, fields = self._record_clipboard
        existing_items = self.copied_tree.get_children()
        existing_has_timestamp = bool(existing_items) and (
            TIMESTAMP_KEY in self._copied_fields[existing_items[0]]
        )
        if existing_items and existing_has_timestamp != (TIMESTAMP_KEY in fields):
            messagebox.showerror(
                "Could not paste record",
                "The pasted record must have the same timestamp field as the other copied records.",
                parent=self.root,
            )
            return

        position = (
            existing_items.index(before_item)
            if before_item in existing_items
            else len(existing_items)
        )
        pasted_record = Record(line_number=line_number, fields=deepcopy(fields))
        parent = self._insert_record(self.copied_tree, position + 1, pasted_record)
        self.copied_tree.move(parent, "", position)
        self._copied_fields[parent] = pasted_record.fields
        self._copied_line_numbers[parent] = line_number
        if not self._resequence_copied_timestamps():
            self.copied_tree.delete(parent)
            self._copied_fields.pop(parent, None)
            self._copied_line_numbers.pop(parent, None)
            self._sync_tree_expansion_button(self.copied_tree)
            return
        self._renumber_copied_records()
        self._update_status()

    def _insert_record(
        self,
        tree: ttk.Treeview,
        index: int,
        record: Record,
    ) -> str:
        parent = tree.insert(
            "",
            "end",
            text=str(index),
            open=False,
        )
        for key, value in record.fields.items():
            tree.insert(parent, "end", values=(key, repr(value)))
        if tree is self.copied_tree:
            self._sync_tree_expansion_button(tree)
        return parent

    def _remove_selected_records(self) -> None:
        selected_records = {
            self.copied_tree.parent(item) or item
            for item in self.copied_tree.selection()
        }
        if not selected_records or not self._resequence_copied_timestamps():
            return
        for parent in selected_records:
            self.copied_tree.delete(parent)
            self._copied_fields.pop(parent, None)
            self._copied_line_numbers.pop(parent, None)
            self._timestamp_anchors.pop(parent, None)
        self._renumber_copied_records()
        if not self.copied_tree.get_children():
            self._timestamp_origin = None
        self._resequence_copied_timestamps()
        self._sync_tree_expansion_button(self.copied_tree)
        self._update_status()

    def _clear_copied_records(self) -> None:
        self.copied_tree.delete(*self.copied_tree.get_children())
        self._copied_fields.clear()
        self._copied_line_numbers.clear()
        self._timestamp_anchors.clear()
        self._timestamp_origin = None
        self._sync_tree_expansion_button(self.copied_tree)
        self._update_status()
