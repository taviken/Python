from __future__ import annotations

from datetime import datetime
import tkinter as tk
from tkinter import messagebox, ttk

from .data import (
    TIMESTAMP_KEY,
    parse_edited_value,
    rename_flattened_key,
    resequence_timestamps,
    unflatten_dict,
)
from .theme import BACKGROUND, FOREGROUND, PANEL


class ViewerEditingMixin:
    def _delete_field_pair(self, tree: ttk.Treeview, item: str) -> None:
        if tree is not self.copied_tree:
            return
        parent = tree.parent(item)
        values = tree.item(item, "values")
        if not parent or not values:
            return
        fields = self._get_record_fields(tree, parent)
        key = values[0]
        if fields is None or key not in fields:
            return

        if tree is self.copied_tree and key == TIMESTAMP_KEY:
            if len(self.copied_tree.get_children()) > 1:
                messagebox.showerror(
                    "Cannot delete timestamp",
                    "Copied records use timestamps to maintain their sequence. "
                    "Remove the record instead, or keep a timestamp on every record.",
                    parent=self.root,
                )
                return
            self._timestamp_anchors.pop(parent, None)
            self._timestamp_origin = None

        del fields[key]
        tree.delete(item)
        if tree is self.copied_tree and key == TIMESTAMP_KEY:
            self._timestamp_anchors.clear()
        self._update_status()

    def _get_record_fields(
        self, tree: ttk.Treeview, parent: str
    ) -> dict[str, object] | None:
        if tree is self.source_tree:
            source_record = self._source_records.get(parent)
            return source_record[1].fields if source_record else None
        if tree is self.copied_tree:
            return self._copied_fields.get(parent)
        return None

    def _write_field_pair(
        self, tree: ttk.Treeview, parent: str, key: str, value: object
    ) -> None:
        if tree is not self.copied_tree:
            return
        if not self._valid_flattened_key(key):
            messagebox.showerror("Invalid key", "The key cannot be empty.", parent=self.root)
            return
        fields = self._get_record_fields(tree, parent)
        if fields is None:
            return

        if tree is self.copied_tree and key == TIMESTAMP_KEY:
            items = self.copied_tree.get_children()
            if len(items) > 1 and TIMESTAMP_KEY not in fields:
                messagebox.showerror(
                    "Cannot add timestamp",
                    "Copied records require timestamps consistently. "
                    "Edit the timestamp on an existing timestamped record instead.",
                    parent=self.root,
                )
                return
            if not isinstance(value, str):
                messagebox.showerror(
                    "Invalid timestamp",
                    "Enter the timestamp as an ISO date-time string.",
                    parent=self.root,
                )
                return
            try:
                timestamp_anchor = datetime.fromisoformat(value)
            except ValueError:
                messagebox.showerror(
                    "Invalid timestamp",
                    "Enter the timestamp as an ISO date-time string.",
                    parent=self.root,
                )
                return
        else:
            timestamp_anchor = None

        candidate = dict(fields)
        candidate[key] = value
        try:
            unflatten_dict(candidate)
        except ValueError as error:
            messagebox.showerror("Invalid key", str(error), parent=self.root)
            return

        missing = object()
        previous_value = fields.get(key, missing)
        previous_anchor = self._timestamp_anchors.get(parent)
        fields[key] = value
        existing_item = next(
            (
                child
                for child in tree.get_children(parent)
                if tree.item(child, "values")
                and tree.item(child, "values")[0] == key
            ),
            None,
        )
        if existing_item:
            tree.item(existing_item, values=(key, repr(value)))
            field_row = existing_item
        else:
            field_row = tree.insert(parent, "end", values=(key, repr(value)))

        if tree is self.copied_tree and key == TIMESTAMP_KEY:
            self._timestamp_anchors[parent] = timestamp_anchor
            if not self._resequence_copied_timestamps():
                if previous_value is missing:
                    fields.pop(key, None)
                    tree.delete(field_row)
                else:
                    fields[key] = previous_value
                    tree.item(field_row, values=(key, repr(previous_value)))
                if previous_anchor is None:
                    self._timestamp_anchors.pop(parent, None)
                else:
                    self._timestamp_anchors[parent] = previous_anchor
                return
        self._update_status()

    def _apply_timestamp_delta(self, _event: tk.Event | None = None) -> None:
        self._resequence_copied_timestamps()

    def _resequence_copied_timestamps(self) -> bool:
        items = self.copied_tree.get_children()
        records = [self._copied_fields[item] for item in items]
        try:
            delta_seconds = float(self.delta_var.get())
            origin = resequence_timestamps(
                records,
                delta_seconds,
                self._timestamp_origin,
                [self._timestamp_anchors.get(item) for item in items],
            )
        except (ValueError, OverflowError) as error:
            messagebox.showerror(
                "Could not update timestamps", str(error), parent=self.root
            )
            return False

        self._timestamp_origin = origin
        for parent in items:
            fields = self._copied_fields[parent]
            for child in self.copied_tree.get_children(parent):
                values = list(self.copied_tree.item(child, "values"))
                if values and values[0] == TIMESTAMP_KEY:
                    values[1] = repr(fields[TIMESTAMP_KEY])
                    self.copied_tree.item(child, values=values)
                    break
        return True

    def _begin_value_edit(self, event: tk.Event) -> None:
        tree = event.widget
        if tree is not self.copied_tree:
            return
        item = tree.identify_row(event.y)
        column = tree.identify_column(event.x)
        if column not in {"#1", "#2"} or not item or not tree.parent(item):
            return

        values = list(tree.item(item, "values"))
        value_index = int(column[1:]) - 1
        bounds = tree.bbox(item, column)
        if len(values) < 2 or not bounds:
            return

        editor = tk.Entry(
            tree,
            bg=PANEL,
            fg=FOREGROUND,
            insertbackground=FOREGROUND,
            selectbackground="#39445c",
            relief="solid",
            borderwidth=1,
        )
        self._active_value_editor = editor
        editor.insert(0, values[value_index])
        editor.select_range(0, tk.END)
        editor.place(x=bounds[0], y=bounds[1], width=bounds[2], height=bounds[3])
        editor.bind(
            "<Return>",
            lambda _event: self._finish_value_edit(
                tree, item, editor, column, commit=True
            ),
        )
        editor.bind(
            "<Escape>",
            lambda _event: self._finish_value_edit(
                tree, item, editor, column, commit=False
            ),
        )
        editor.bind(
            "<FocusOut>",
            lambda _event: self._finish_value_edit(
                tree, item, editor, column, commit=True
            ),
        )
        editor.focus_set()
        return "break"

    def _finish_value_edit(
        self,
        tree: ttk.Treeview,
        item: str,
        editor: tk.Entry,
        column: str,
        *,
        commit: bool,
    ) -> str:
        if self._active_value_editor is not editor:
            return "break"
        self._active_value_editor = None

        if commit and tree.exists(item):
            values = list(tree.item(item, "values"))
            if len(values) >= 2:
                if column == "#1":
                    new_key = editor.get()
                    if self._store_edited_key(tree, item, values[0], new_key):
                        values[0] = new_key
                        tree.item(item, values=values)
                else:
                    edited_value = parse_edited_value(editor.get())
                    if self._store_edited_value(tree, item, values[0], edited_value):
                        values[1] = repr(edited_value)
                        tree.item(item, values=values)

        editor.destroy()
        return "break"

    def _store_edited_key(
        self, tree: ttk.Treeview, item: str, old_key: str, new_key: str
    ) -> bool:
        if tree is not self.copied_tree:
            return False
        parent = tree.parent(item)
        fields = self._copied_fields.get(parent)
        if fields is None:
            return False
        if new_key == old_key:
            return True

        try:
            renamed_fields = rename_flattened_key(fields, old_key, new_key)
        except ValueError as error:
            if "already exists" in str(error):
                messagebox.showwarning(
                    "Key already exists",
                    str(error),
                    parent=self.root,
                )
            else:
                messagebox.showerror("Invalid key", str(error), parent=self.root)
            return False

        timestamp_changed = old_key == TIMESTAMP_KEY or new_key == TIMESTAMP_KEY
        if timestamp_changed and len(self.copied_tree.get_children()) > 1:
            messagebox.showwarning(
                "Timestamp key cannot be renamed",
                "Copied records must keep a timestamp on every record.",
                parent=self.root,
            )
            return False

        timestamp_anchor: datetime | None = None
        if new_key == TIMESTAMP_KEY:
            timestamp_value = renamed_fields[new_key]
            if not isinstance(timestamp_value, str):
                messagebox.showerror(
                    "Invalid timestamp",
                    "The timestamp value must be an ISO date-time string.",
                    parent=self.root,
                )
                return False
            try:
                timestamp_anchor = datetime.fromisoformat(timestamp_value)
            except ValueError:
                messagebox.showerror(
                    "Invalid timestamp",
                    "The timestamp value must be an ISO date-time string.",
                    parent=self.root,
                )
                return False

        previous_origin = self._timestamp_origin
        previous_anchor = self._timestamp_anchors.get(parent)
        previous_fields = dict(fields)
        fields.clear()
        fields.update(renamed_fields)
        if old_key == TIMESTAMP_KEY:
            self._timestamp_anchors.pop(parent, None)
            self._timestamp_origin = None
        if new_key == TIMESTAMP_KEY and timestamp_anchor is not None:
            self._timestamp_anchors[parent] = timestamp_anchor

        if timestamp_changed and not self._resequence_copied_timestamps():
            fields.clear()
            fields.update(previous_fields)
            self._timestamp_origin = previous_origin
            if previous_anchor is None:
                self._timestamp_anchors.pop(parent, None)
            else:
                self._timestamp_anchors[parent] = previous_anchor
            return False

        self._update_status()
        return True

    def _store_edited_value(
        self, tree: ttk.Treeview, item: str, key: str, value: object
    ) -> bool:
        if tree is not self.copied_tree:
            return False
        parent = tree.parent(item)
        if tree is self.copied_tree:
            copied_fields = self._copied_fields.get(parent)
            if copied_fields is not None:
                if key == TIMESTAMP_KEY:
                    if not isinstance(value, str):
                        messagebox.showerror(
                            "Invalid timestamp",
                            "Enter the timestamp as an ISO date-time string.",
                            parent=self.root,
                        )
                        return False
                    try:
                        self._timestamp_anchors[parent] = datetime.fromisoformat(value)
                    except ValueError:
                        messagebox.showerror(
                            "Invalid timestamp",
                            "Enter the timestamp as an ISO date-time string.",
                            parent=self.root,
                        )
                        return False
                copied_fields[key] = value
                if key == TIMESTAMP_KEY:
                    self._resequence_copied_timestamps()
        return True
