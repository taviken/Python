from __future__ import annotations

import tkinter as tk
from .theme import ACCENT


class ViewerReorderingMixin:
    def _start_reorder(self, event: tk.Event) -> None:
        item = self.copied_tree.identify_row(event.y)
        if item and not self.copied_tree.parent(item):
            self._drag_item = item
            self._update_drop_indicator(event)
        else:
            self._drag_item = None
            self._hide_drop_indicator()

    def _update_drop_indicator(self, event: tk.Event) -> None:
        if not self._drag_item:
            return

        target = self.copied_tree.identify_row(event.y)
        if target:
            target = self.copied_tree.parent(target) or target
            bounds = self._record_bounds(target)
            if not bounds:
                self._hide_drop_indicator()
                return
            top, bottom = bounds
            indicator_y = top if event.y < (top + bottom) / 2 else bottom
        else:
            records = self.copied_tree.get_children()
            bounds = self._record_bounds(records[-1]) if records else None
            indicator_y = bounds[1] if bounds else self.copied_tree.winfo_height() - 2

        tree = self.copied_tree
        self._drop_indicator.place(
            x=tree.winfo_x(),
            y=tree.winfo_y() + indicator_y - 1,
            width=tree.winfo_width(),
            height=2,
        )
        self._drop_indicator.lift()

    def _record_bounds(self, item: str) -> tuple[int, int] | None:
        root_bounds = self.copied_tree.bbox(item)
        if not root_bounds:
            return None

        last_visible = item
        while self.copied_tree.item(last_visible, "open"):
            children = self.copied_tree.get_children(last_visible)
            if not children:
                break
            last_visible = children[-1]

        last_bounds = self.copied_tree.bbox(last_visible) or root_bounds
        return root_bounds[1], last_bounds[1] + last_bounds[3]

    def _hide_drop_indicator(self) -> None:
        self._drop_indicator.place_forget()

    def _finish_reorder(self, event: tk.Event) -> None:
        item = self._drag_item
        self._drag_item = None
        self._hide_drop_indicator()
        if not item or not self.copied_tree.exists(item):
            return

        target = self.copied_tree.identify_row(event.y)
        if target:
            target = self.copied_tree.parent(target) or target
        siblings = [
            sibling
            for sibling in self.copied_tree.get_children()
            if sibling != item
        ]
        if not self._resequence_copied_timestamps():
            return
        if not target:
            self.copied_tree.move(item, "", len(siblings))
            self._resequence_copied_timestamps()
            return
        if target == item or target not in siblings:
            return

        bounds = self._record_bounds(target)
        if not bounds:
            return
        place_after = event.y >= (bounds[0] + bounds[1]) / 2
        position = siblings.index(target) + int(place_after)
        self.copied_tree.move(item, "", position)
        self._renumber_copied_records()
        self._resequence_copied_timestamps()
