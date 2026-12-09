from __future__ import annotations

import tkinter as tk
from .data import (
    matching_keys,
    parse_edited_value,
    parse_key_filter_query,
    record_matches_key_filter,
    update_filter_history,
)
from .theme import FOREGROUND


class ViewerSearchMixin:
    def _refresh_source_tree(self) -> None:
        self.source_tree.delete(*self.source_tree.get_children())
        self._source_records.clear()
        for index, record in self._loaded_records:
            if self._active_key_filter is not None:
                key, operator, expected = self._active_key_filter
                if not record_matches_key_filter(
                    record.fields, key, operator, expected
                ):
                    continue
            parent = self.source_tree.insert(
                "",
                "end",
                text=str(index),
                open=False,
            )
            self._source_records[parent] = (index, record)
            for key, value in record.fields.items():
                self.source_tree.insert(
                    parent,
                    "end",
                    values=(key, repr(value)),
                )
        self._sync_tree_expansion_button(self.source_tree)

    def _on_key_query_changed(self, *_args: str) -> None:
        if self._active_key_filter is not None:
            self._active_key_filter = None
            if hasattr(self, "source_tree"):
                self._refresh_source_tree()
                self._update_status()

        query = self.key_query_var.get().strip().casefold()
        if not query:
            self._active_key_filter = None
            if hasattr(self, "source_tree"):
                self._refresh_source_tree()
                self._update_status()
            self._hide_key_suggestions()
            return

        if parse_key_filter_query(self.key_query_var.get()) is not None:
            self._hide_key_suggestions()
            return
        if (
            self._active_key_filter is not None
            and query != self._active_key_filter[0].casefold()
        ):
            self._active_key_filter = None
            self._refresh_source_tree()
            self._update_status()

        matches = matching_keys(self._all_source_keys, query)
        self.key_suggestions.delete(0, tk.END)
        for key in matches:
            self.key_suggestions.insert(tk.END, key)
        if matches:
            self.key_suggestions_frame.pack(
                fill="x",
                before=self.source_tree.master,
                pady=(0, 8),
            )
        else:
            self._hide_key_suggestions()

    def _move_key_suggestion(self, step: int) -> str:
        count = self.key_suggestions.size()
        if not count:
            return "break"
        selected = self.key_suggestions.curselection()
        current = selected[0] if selected else (-1 if step > 0 else 0)
        next_index = (current + step) % count
        self.key_suggestions.selection_clear(0, tk.END)
        self.key_suggestions.selection_set(next_index)
        self.key_suggestions.activate(next_index)
        self.key_suggestions.see(next_index)
        return "break"

    def _move_key_suggestion_down(self, _event: tk.Event) -> str:
        return self._move_key_suggestion(1)

    def _move_key_suggestion_up(self, _event: tk.Event) -> str:
        return self._move_key_suggestion(-1)

    def _complete_key_suggestion(self, _event: tk.Event | None = None) -> str | None:
        count = self.key_suggestions.size()
        if not count:
            return None

        selected = self.key_suggestions.curselection()
        if selected:
            index = selected[0]
        else:
            query = self.key_query_var.get().strip().casefold()
            index = next(
                (
                    i
                    for i in range(count)
                    if self.key_suggestions.get(i).casefold() == query
                ),
                0,
            )
        key = self.key_suggestions.get(index)
        self._active_key_filter = None
        self._refresh_source_tree()
        self._update_status()
        self.key_query_var.set(f"{key} = ")
        self._hide_key_suggestions()
        self.key_query_entry.icursor(tk.END)
        return "break"

    def _handle_key_query_enter(self, event: tk.Event) -> str:
        query = self.key_query_var.get()
        expression = parse_key_filter_query(query)
        if expression is None:
            self._complete_key_suggestion(event)
            return "break"

        self._apply_filter_query(query, add_to_history=True)
        return "break"

    def _apply_filter_query(self, query: str, *, add_to_history: bool) -> None:
        expression = parse_key_filter_query(query)
        if expression is None:
            return
        key, operator, value_text = expression
        if key not in self._all_source_keys:
            self.status_label.configure(
                text=f"No flattened key named {key!r} exists in the loaded records"
            )
            return

        expected = parse_edited_value(value_text)
        self._active_key_filter = (key, operator, expected)
        if add_to_history:
            self._filter_history = update_filter_history(
                self._filter_history, query
            )
        self._hide_key_suggestions()
        self._refresh_source_tree()
        self._update_status()

    def _show_filter_history(self) -> None:
        menu = tk.Menu(
            self.root,
            tearoff=False,
            bg="#292d37",
            fg=FOREGROUND,
            activebackground="#39445c",
            activeforeground=FOREGROUND,
        )
        if not self._filter_history:
            menu.add_command(label="No recent searches", state="disabled")
        else:
            for query in self._filter_history:
                menu.add_command(
                    label=query,
                    command=lambda selected=query: self._select_filter_history(selected),
                )
        try:
            menu.tk_popup(
                self.filter_history_button.winfo_rootx(),
                self.filter_history_button.winfo_rooty()
                + self.filter_history_button.winfo_height(),
            )
        finally:
            menu.grab_release()

    def _select_filter_history(self, query: str) -> None:
        self.key_query_var.set(query)
        self._apply_filter_query(query, add_to_history=True)

    def _hide_key_suggestions(self, _event: tk.Event | None = None) -> str:
        if hasattr(self, "key_suggestions_frame"):
            self.key_suggestions_frame.pack_forget()
        return "break"
