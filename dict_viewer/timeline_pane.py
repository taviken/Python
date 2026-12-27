"""High-performance, grouped, animated pure-Canvas timeline editor pane.

Uses viewport-culled tk.Canvas primitives (zero per-card Frame/Label widgets) so
even pages of 500-1000+ cards edit, select, scroll, drag, and animate instantly.
"""

from __future__ import annotations

import copy
import math
import os
import queue
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

try:
    from .data_loader import (
        LoadResult,
        canonical_timestamp_key,
        delete_by_path,
        discover_paths,
        flatten_dict,
        format_value,
        group_records_by_timestamp,
        load_file,
        matches_query,
        parse_editor_value,
        parse_timestamp,
        save_file,
        set_by_path,
        summarize_value,
    )
    from .themes import LIGHT_THEME, Theme, value_color
except ImportError:
    from data_loader import (  # type: ignore[no-redef]
        LoadResult,
        canonical_timestamp_key,
        delete_by_path,
        discover_paths,
        flatten_dict,
        format_value,
        group_records_by_timestamp,
        load_file,
        matches_query,
        parse_editor_value,
        parse_timestamp,
        save_file,
        set_by_path,
        summarize_value,
    )
    from themes import LIGHT_THEME, Theme, value_color  # type: ignore[no-redef]

_TIMELINE_PAGE_SIZES = ("20", "50", "100", "250", "500", "1000")
_ALL_KEYS = "<all keys>"
_VALUE_TYPES = ("auto", "str", "int", "float", "bool", "None", "dict", "list", "tuple", "json")
_NO_TS_KEY = "__no_timestamp__"


def _ease_out_cubic(t: float) -> float:
    inv = 1.0 - max(0.0, min(1.0, t))
    return 1.0 - inv * inv * inv


def _hex_to_rgb(color: str) -> Tuple[int, int, int]:
    c = color.lstrip("#")
    if len(c) != 6:
        return (203, 213, 225)
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _lerp_color(start_hex: str, end_hex: str, t: float) -> str:
    t = max(0.0, min(1.0, t))
    r1, g1, b1 = _hex_to_rgb(start_hex)
    r2, g2, b2 = _hex_to_rgb(end_hex)
    return (
        f"#{int(round(r1 + (r2 - r1) * t)):02x}"
        f"{int(round(g1 + (g2 - g1) * t)):02x}"
        f"{int(round(b1 + (b2 - b1) * t)):02x}"
    )


def _infer_type_mode(value: Any) -> str:
    if value is None:
        return "None"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, dict):
        return "dict"
    if isinstance(value, list):
        return "list"
    if isinstance(value, tuple):
        return "tuple"
    return "auto"


class _AddFieldDialog(tk.Toplevel):
    """Modal dialog for adding a flattened field or a new timeline card."""

    def __init__(
        self,
        parent: tk.Widget,
        title: str,
        mono_font: Tuple[str, ...],
        theme: Theme,
        prompt_text: str = "",
        initial_path: str = "",
        initial_value: str = "''",
        show_path: bool = True,
    ) -> None:
        super().__init__(parent)
        self.title(title)
        self.resizable(True, True)
        self.transient(parent.winfo_toplevel())
        self.grab_set()
        self.configure(bg=theme["bg"])
        self.result: Optional[Tuple[str, Any]] = None
        self._show_path = show_path

        frame = ttk.Frame(self, padding=12)
        frame.pack(fill=tk.BOTH, expand=True)

        if prompt_text:
            ttk.Label(frame, text=prompt_text, style="Muted.TLabel").pack(anchor=tk.W, pady=(0, 6))

        self._path_var = tk.StringVar(value=initial_path)
        self._path_entry: Optional[ttk.Entry] = None
        if show_path:
            key_row = ttk.Frame(frame)
            key_row.pack(fill=tk.X, pady=(0, 6))
            ttk.Label(key_row, text="Path:", width=6).pack(side=tk.LEFT)
            self._path_entry = ttk.Entry(key_row, textvariable=self._path_var, font=mono_font)
            self._path_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)

        type_row = ttk.Frame(frame)
        type_row.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(type_row, text="Type:", width=6).pack(side=tk.LEFT)
        self._type_var = tk.StringVar(value="auto")
        ttk.Combobox(
            type_row,
            textvariable=self._type_var,
            values=_VALUE_TYPES,
            state="readonly",
            width=12,
        ).pack(side=tk.LEFT)

        ttk.Label(frame, text="Value:").pack(anchor=tk.W, pady=(4, 2))
        self._val_text = tk.Text(
            frame,
            height=5,
            width=46,
            font=mono_font,
            wrap=tk.WORD,
            bg=theme["input_bg"],
            fg=theme["input_fg"],
            insertbackground=theme["input_insert"],
            relief=tk.FLAT,
            highlightthickness=1,
            highlightbackground=theme["border"],
        )
        self._val_text.pack(fill=tk.BOTH, expand=True)
        self._val_text.insert("1.0", initial_value)

        self._err_var = tk.StringVar()
        ttk.Label(frame, textvariable=self._err_var, foreground=theme["error"]).pack(
            anchor=tk.W, pady=(4, 6)
        )

        btns = ttk.Frame(frame)
        btns.pack(fill=tk.X)
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(btns, text="Add", style="Accent.TButton", command=self._on_ok).pack(side=tk.RIGHT)

        self.bind("<Escape>", lambda _e: self.destroy())
        self._val_text.bind("<Control-Return>", lambda _e: self._on_ok())
        if self._path_entry is not None:
            self._path_entry.focus_set()
        else:
            self._val_text.focus_set()
        self.geometry("460x290" if show_path else "480x260")
        self.wait_visibility()
        self.update_idletasks()

    def _on_ok(self) -> None:
        path = self._path_var.get().strip()
        if self._show_path and not path:
            self._err_var.set("Path cannot be empty.")
            return
        raw = self._val_text.get("1.0", "end-1c")
        try:
            val = parse_editor_value(raw, self._type_var.get())
        except ValueError as exc:
            self._err_var.set(str(exc))
            return
        self.result = (path, val)
        self.destroy()


class _CardView:
    """Pure-data card descriptor (zero Tk widgets — drawn on-demand inside the viewport)."""

    __slots__ = (
        "orig_idx",
        "group_key",
        "pos_in_group",
        "flat_pairs",
        "kv_rows",
        "y_top",
        "y_bottom",
        "height",
    )

    def __init__(
        self,
        orig_idx: int,
        group_key: str,
        pos_in_group: int,
        flat_pairs: List[Tuple[str, Any, str]],
    ) -> None:
        self.orig_idx = orig_idx
        self.group_key = group_key
        self.pos_in_group = pos_in_group
        self.flat_pairs = flat_pairs  # list of (path, value, summarized_text)
        self.kv_rows: Dict[str, Tuple[float, float]] = {}  # path -> (rel_y_top, rel_y_bottom)
        self.y_top = 0.0
        self.y_bottom = 0.0
        self.height = 44.0


class _GroupView:
    """Pure-data timestamp group descriptor drawn on-demand inside the viewport."""

    __slots__ = (
        "group_pos",
        "group_key",
        "display_label",
        "raw_ts",
        "has_valid_ts",
        "member_count",
        "count_text",
        "chevron_text",
        "collapsed",
        "cards",
        "header_y",
        "header_h",
        "section_bottom",
    )

    def __init__(
        self,
        group_pos: int,
        group_key: str,
        display_label: str,
        raw_ts: Any,
        has_valid_ts: bool,
        member_count: int,
        collapsed: bool,
    ) -> None:
        self.group_pos = group_pos
        self.group_key = group_key
        self.display_label = display_label
        self.raw_ts = raw_ts
        self.has_valid_ts = has_valid_ts
        self.member_count = member_count
        self.count_text = f"{member_count} card" if member_count == 1 else f"{member_count} cards"
        self.chevron_text = "▸" if collapsed else "▾"
        self.collapsed = collapsed
        self.cards: List[_CardView] = []
        self.header_y = 0.0
        self.header_h = 28.0
        self.section_bottom = 28.0


class TimelineEditorPane(ttk.Frame):
    """Viewport-culled pure-Canvas timeline grouping cards by shared timestamp."""

    _RAIL_X = 20
    _GROUP_X = 38
    _BRACKET_X = 46
    _CARD_X = 56
    _CARD_HDR_H = 22
    _ROW_H = 20
    _BODY_PAD_Y = 4
    _GROUP_HDR_H = 28
    _CARD_GAP = 6
    _GROUP_HEADER_GAP = 5
    _GROUP_GAP = 12
    _TOP_PAD = 12
    _BOTTOM_PAD = 24
    _DOT_R = 5
    _OVERSCAN = 260
    _KEY_COL_W = 176

    def __init__(
        self,
        parent: tk.Widget,
        mono_font: Tuple[str, ...],
        mono_bold_font: Tuple[str, ...],
        ui_font: Tuple[str, ...],
        ui_bold_font: Tuple[str, ...],
        theme: Optional[Theme] = None,
        on_focus_cb: Optional[Callable[[Any], None]] = None,
        on_status_cb: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(parent)
        self.pane_title = "Timeline Editor"
        self.read_only = False
        self._mono_font = mono_font
        self._mono_bold_font = mono_bold_font
        self._ui_font = ui_font
        self._ui_bold_font = ui_bold_font
        self._theme: Theme = theme or LIGHT_THEME
        self._on_focus_cb = on_focus_cb
        self._on_status_cb = on_status_cb

        # Data state
        self._records: List[Any] = []
        self._filtered_indices: List[int] = []
        self._is_single_document = False
        self._source_name = ""
        self._source_path: Optional[str] = None
        self._format_detected = "python-lines"
        self._parse_errors: List[Any] = []
        self._dirty = False

        # View state (pure geometry descriptors — zero per-card Tk widgets!)
        self._groups: List[_GroupView] = []
        self._cards: List[_CardView] = []
        self._card_by_idx: Dict[int, _CardView] = {}
        self._group_by_key: Dict[str, _GroupView] = {}
        self._collapsed_groups: Set[str] = set()

        # Selection state
        self._selected_orig_idx: Optional[int] = None
        self._selected_path: Optional[str] = None

        # Animation state
        self._anim_duration_ms = 190
        self._anim_after_id: Optional[str] = None
        self._pulse_after_id: Optional[str] = None
        self._prev_group_y: Dict[str, float] = {}
        self._prev_card_y: Dict[int, float] = {}
        self._anim_group_y: Optional[Dict[str, float]] = None
        self._anim_card_y: Optional[Dict[int, float]] = None
        self._pulse_card_idx: Optional[int] = None
        self._pulse_group_key: Optional[str] = None
        self._pulse_card_color: Optional[str] = None
        self._pulse_group_color: Optional[str] = None

        # Drag state
        self._drag_mode: Optional[str] = None  # None | "card" | "group"
        self._drag_card_orig_idx: Optional[int] = None
        self._drag_group_pos: Optional[int] = None
        self._drag_start_y = 0.0
        self._drag_active = False
        self._drag_target_group_key: Optional[str] = None
        self._drag_target_insert_pos: Optional[int] = None
        self._drag_line_y: Optional[float] = None
        self._drag_line_x1 = 0.0
        self._drag_line_x2 = 0.0

        # Redraw throttling
        self._redraw_pending = False

        # UI variables
        self._page_size_var = tk.StringVar(value="50")
        self._page_index = 0
        self._page_entry_var = tk.StringVar(value="1")
        self._page_total_var = tk.StringVar(value="/ 1")
        self._search_var = tk.StringVar()
        self._key_filter_var = tk.StringVar(value=_ALL_KEYS)
        self._case_sensitive_var = tk.BooleanVar(value=False)
        self._sync_ts_on_drag_var = tk.BooleanVar(value=False)
        self._ts_sort_desc = False
        self._match_var = tk.StringVar(value="")
        self._info_var = tk.StringVar(value="Empty timeline")

        # Bottom field editor variables
        self._card_badge_var = tk.StringVar(value="No card selected")
        self._edit_ts_var = tk.StringVar()
        self._edit_path_var = tk.StringVar()
        self._edit_type_var = tk.StringVar(value="auto")
        self._feedback_var = tk.StringVar(value="")

        # Async load state
        self._load_queue: "queue.Queue[Tuple[str, Any]]" = queue.Queue()
        self._loading = False
        self._load_token = 0
        self._filter_after_id: Optional[str] = None

        self._build_ui()
        self.apply_theme(self._theme)
        self._poll_after_id: Optional[str] = self.after(40, self._poll_load_queue)
        self.bind("<Destroy>", self._on_destroy, add="+")

        self._set_dirty(False)
        self._update_field_editor()
        self._rebuild_layout(animate=False)

    @property
    def is_dirty(self) -> bool:
        return self._dirty

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            self._cancel_animations()
            if self._poll_after_id is not None:
                try:
                    self.after_cancel(self._poll_after_id)
                except tk.TclError:
                    pass
                self._poll_after_id = None

    def _cancel_animations(self) -> None:
        if self._anim_after_id is not None:
            try:
                self.after_cancel(self._anim_after_id)
            except tk.TclError:
                pass
            self._anim_after_id = None
        if self._pulse_after_id is not None:
            try:
                self.after_cancel(self._pulse_after_id)
            except tk.TclError:
                pass
            self._pulse_after_id = None
        self._anim_group_y = None
        self._anim_card_y = None
        self._pulse_card_color = None
        self._pulse_group_color = None

    def _set_dirty(self, dirty: bool) -> None:
        self._dirty = dirty
        if dirty:
            self._badge_var.set("● UNSAVED")
            self._title_lbl.configure(text="Timeline Editor *")
        else:
            self._badge_var.set("TIMELINE")
            self._title_lbl.configure(text="Timeline Editor")

    def _build_ui(self) -> None:
        header = ttk.Frame(self, style="EditHeader.TFrame", padding=(8, 6))
        header.pack(fill=tk.X)

        self._title_lbl = ttk.Label(header, text="Timeline Editor", style="EditTitle.TLabel")
        self._title_lbl.pack(side=tk.LEFT)
        self._badge_var = tk.StringVar(value="TIMELINE")
        self._badge_lbl = tk.Label(
            header,
            textvariable=self._badge_var,
            font=("Segoe UI", 7, "bold") if sys.platform == "win32" else None,
            padx=6,
            pady=1,
        )
        self._badge_lbl.pack(side=tk.LEFT, padx=(6, 0))

        actions = ttk.Frame(header, style="EditHeader.TFrame")
        actions.pack(side=tk.RIGHT)
        ttk.Button(actions, text="+ Card", style="Small.TButton", command=self.add_card).pack(
            side=tk.LEFT, padx=(0, 3)
        )
        ttk.Button(actions, text="New", style="Small.TButton", command=self.new_timeline).pack(
            side=tk.LEFT, padx=(0, 3)
        )
        ttk.Button(actions, text="Import...", style="Small.TButton", command=self.prompt_import).pack(
            side=tk.LEFT, padx=(0, 3)
        )
        ttk.Button(actions, text="Save", style="Small.TButton", command=self.save).pack(
            side=tk.LEFT, padx=(0, 3)
        )
        ttk.Button(actions, text="Save As...", style="Small.TButton", command=self.save_as).pack(
            side=tk.LEFT
        )

        # Toolbar
        toolbar = ttk.Frame(self, padding=(6, 4))
        toolbar.pack(fill=tk.X)

        search_row = ttk.Frame(toolbar)
        search_row.pack(fill=tk.X)
        ttk.Label(search_row, text="Find:").pack(side=tk.LEFT)
        self._search_entry = ttk.Entry(search_row, textvariable=self._search_var, width=16)
        self._search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 4))
        self._search_entry.bind("<Return>", lambda _e: self._apply_filter(reset_page=True))
        self._search_entry.bind("<Escape>", lambda _e: self._clear_search())
        self._search_var.trace_add("write", lambda *_: self._schedule_filter())

        ttk.Label(search_row, text="in").pack(side=tk.LEFT)
        self._key_filter_combo = ttk.Combobox(
            search_row,
            textvariable=self._key_filter_var,
            values=(_ALL_KEYS,),
            state="readonly",
            width=14,
        )
        self._key_filter_combo.pack(side=tk.LEFT, padx=(3, 4))
        self._key_filter_combo.bind(
            "<<ComboboxSelected>>", lambda _e: self._apply_filter(reset_page=True)
        )
        ttk.Checkbutton(
            search_row,
            text="Aa",
            variable=self._case_sensitive_var,
            command=lambda: self._apply_filter(reset_page=True),
        ).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(search_row, text="Clear", style="Small.TButton", command=self._clear_search).pack(
            side=tk.LEFT
        )

        opts_row = ttk.Frame(toolbar, padding=(0, 3, 0, 0))
        opts_row.pack(fill=tk.X)
        self._sort_ts_btn = ttk.Button(
            opts_row, text="Sort Timestamp ↑", style="Small.TButton", command=self.sort_by_timestamp
        )
        self._sort_ts_btn.pack(side=tk.LEFT, padx=(0, 6))
        ttk.Checkbutton(
            opts_row, text="Sync timestamps on drag", variable=self._sync_ts_on_drag_var
        ).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(
            opts_row, text="Collapse", style="Small.TButton", command=self.collapse_all_groups
        ).pack(side=tk.RIGHT)
        ttk.Button(
            opts_row, text="Expand", style="Small.TButton", command=self.expand_all_groups
        ).pack(side=tk.RIGHT, padx=(0, 3))
        ttk.Label(opts_row, textvariable=self._match_var, style="Muted.TLabel").pack(
            side=tk.RIGHT, padx=(0, 8)
        )

        # Vertical split: Canvas timeline on top, flattened field editor on bottom
        self._vpaned = ttk.PanedWindow(self, orient=tk.VERTICAL)
        self._vpaned.pack(fill=tk.BOTH, expand=True, padx=6, pady=(0, 2))

        canvas_wrap = ttk.Frame(self._vpaned)
        self._vpaned.add(canvas_wrap, weight=4)

        self._canvas = tk.Canvas(
            canvas_wrap,
            highlightthickness=1,
            borderwidth=0,
        )
        self._canvas_vs = ttk.Scrollbar(canvas_wrap, orient=tk.VERTICAL, command=self._on_yview)
        self._canvas.configure(yscrollcommand=self._on_yscroll_set)

        canvas_wrap.rowconfigure(0, weight=1)
        canvas_wrap.columnconfigure(0, weight=1)
        self._canvas.grid(row=0, column=0, sticky="nsew")
        self._canvas_vs.grid(row=0, column=1, sticky="ns")

        self._canvas.bind("<Configure>", self._on_canvas_configure)
        self._canvas.bind("<ButtonPress-1>", self._on_canvas_press)
        self._canvas.bind("<B1-Motion>", self._on_canvas_motion)
        self._canvas.bind("<ButtonRelease-1>", self._on_canvas_release)
        self._canvas.bind("<Double-Button-1>", self._on_canvas_double_click)
        self._canvas.bind("<Motion>", self._on_canvas_hover)
        self._canvas.bind("<MouseWheel>", self._on_mousewheel)
        self._canvas.bind("<Button-4>", self._on_mousewheel_linux)
        self._canvas.bind("<Button-5>", self._on_mousewheel_linux)

        # Pagination bar
        pager = ttk.Frame(self, padding=(6, 2))
        pager.pack(fill=tk.X)
        self._first_btn = ttk.Button(
            pager, text="«", width=2, style="Small.TButton", command=lambda: self._go_to_page(0)
        )
        self._first_btn.pack(side=tk.LEFT, padx=(0, 1))
        self._prev_btn = ttk.Button(
            pager,
            text="‹",
            width=2,
            style="Small.TButton",
            command=lambda: self._go_to_page(self._page_index - 1),
        )
        self._prev_btn.pack(side=tk.LEFT, padx=(0, 4))
        ttk.Label(pager, text="Page").pack(side=tk.LEFT)
        self._page_entry = ttk.Entry(
            pager, textvariable=self._page_entry_var, width=5, justify=tk.RIGHT
        )
        self._page_entry.pack(side=tk.LEFT, padx=3)
        self._page_entry.bind("<Return>", lambda _e: self._jump_to_entered_page())
        ttk.Label(pager, textvariable=self._page_total_var).pack(side=tk.LEFT, padx=(0, 4))
        self._next_btn = ttk.Button(
            pager,
            text="›",
            width=2,
            style="Small.TButton",
            command=lambda: self._go_to_page(self._page_index + 1),
        )
        self._next_btn.pack(side=tk.LEFT, padx=(0, 1))
        self._last_btn = ttk.Button(
            pager,
            text="»",
            width=2,
            style="Small.TButton",
            command=lambda: self._go_to_page(self._total_pages() - 1),
        )
        self._last_btn.pack(side=tk.LEFT, padx=(0, 8))
        ps_combo = ttk.Combobox(
            pager,
            textvariable=self._page_size_var,
            values=_TIMELINE_PAGE_SIZES,
            state="readonly",
            width=5,
        )
        ps_combo.pack(side=tk.LEFT)
        ps_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_page_size_change())
        ttk.Label(pager, text="cards/pg", style="Muted.TLabel").pack(side=tk.LEFT, padx=(2, 0))
        self._progress = ttk.Progressbar(pager, mode="determinate", length=80, maximum=100)
        ttk.Label(pager, textvariable=self._info_var, style="Muted.TLabel").pack(
            side=tk.RIGHT, padx=(6, 0)
        )

        # Bottom flattened field editor
        bottom = ttk.Frame(self._vpaned, style="Surface.TFrame")
        self._vpaned.add(bottom, weight=1)

        top = ttk.Frame(bottom, style="Surface.TFrame", padding=(8, 6, 8, 4))
        top.pack(fill=tk.X)

        ts_row = ttk.Frame(top, style="Surface.TFrame")
        ts_row.pack(fill=tk.X)
        ttk.Label(ts_row, textvariable=self._card_badge_var, style="Path.TLabel").pack(
            side=tk.LEFT, padx=(0, 8)
        )
        ttk.Label(ts_row, text="Group TS:", style="Surface.TLabel").pack(side=tk.LEFT)
        self._edit_ts_entry = ttk.Entry(
            ts_row, textvariable=self._edit_ts_var, font=self._mono_font, width=26
        )
        self._edit_ts_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 4))
        self._edit_ts_entry.bind("<Return>", lambda _e: self.apply_timestamp_edit())
        self._ts_apply_btn = ttk.Button(
            ts_row, text="Move TS", style="Small.TButton", command=self.apply_timestamp_edit
        )
        self._ts_apply_btn.pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(ts_row, text="Copy Path", style="Small.TButton", command=self.copy_path).pack(
            side=tk.RIGHT
        )

        field_row = ttk.Frame(top, style="Surface.TFrame", padding=(0, 5, 0, 0))
        field_row.pack(fill=tk.X)
        ttk.Label(field_row, text="Key / Path:", style="Surface.TLabel").pack(side=tk.LEFT)
        self._edit_path_entry = ttk.Entry(
            field_row, textvariable=self._edit_path_var, font=self._mono_font
        )
        self._edit_path_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 8))
        self._edit_path_entry.bind("<Return>", lambda _e: self.apply_edit())

        ttk.Label(field_row, text="Type:", style="Surface.TLabel").pack(side=tk.LEFT)
        ttk.Combobox(
            field_row,
            textvariable=self._edit_type_var,
            values=_VALUE_TYPES,
            state="readonly",
            width=8,
        ).pack(side=tk.LEFT, padx=(4, 0))

        ttk.Separator(bottom, orient=tk.HORIZONTAL).pack(fill=tk.X)
        text_frame = ttk.Frame(bottom, style="Surface.TFrame")
        text_frame.pack(fill=tk.BOTH, expand=True)
        self._edit_text = tk.Text(
            text_frame,
            wrap=tk.WORD,
            height=4,
            font=self._mono_font,
            relief=tk.FLAT,
            borderwidth=0,
            padx=8,
            pady=6,
            undo=True,
        )
        eys = ttk.Scrollbar(text_frame, orient=tk.VERTICAL, command=self._edit_text.yview)
        exs = ttk.Scrollbar(text_frame, orient=tk.HORIZONTAL, command=self._edit_text.xview)
        self._edit_text.configure(yscrollcommand=eys.set, xscrollcommand=exs.set)
        text_frame.rowconfigure(0, weight=1)
        text_frame.columnconfigure(0, weight=1)
        self._edit_text.grid(row=0, column=0, sticky="nsew")
        eys.grid(row=0, column=1, sticky="ns")
        exs.grid(row=1, column=0, sticky="ew")
        self._edit_text.bind("<Control-Return>", lambda _e: self._on_ctrl_enter())

        ttk.Separator(bottom, orient=tk.HORIZONTAL).pack(fill=tk.X)
        btn_row = ttk.Frame(bottom, style="Surface.TFrame", padding=(8, 5))
        btn_row.pack(fill=tk.X)
        self._apply_btn = ttk.Button(
            btn_row, text="Apply", style="Accent.TButton", command=self.apply_edit
        )
        self._apply_btn.pack(side=tk.LEFT, padx=(0, 4))
        self._revert_btn = ttk.Button(
            btn_row, text="Revert", style="Small.TButton", command=self.revert_field
        )
        self._revert_btn.pack(side=tk.LEFT, padx=(0, 8))
        self._add_field_btn = ttk.Button(
            btn_row, text="+ Field", style="Small.TButton", command=self.add_field
        )
        self._add_field_btn.pack(side=tk.LEFT, padx=(0, 4))
        self._del_field_btn = ttk.Button(
            btn_row, text="Delete Field", style="Small.TButton", command=self.delete_field
        )
        self._del_field_btn.pack(side=tk.LEFT)
        self._feedback_lbl = ttk.Label(btn_row, textvariable=self._feedback_var, style="Surface.TLabel")
        self._feedback_lbl.pack(side=tk.RIGHT, padx=(8, 0))

        self._update_pager_controls()

    def apply_theme(self, theme: Theme) -> None:
        self._theme = theme
        self._badge_lbl.configure(fg=theme["edit_badge_fg"], bg=theme["edit_badge_bg"])
        self._canvas.configure(
            bg=theme["canvas_bg"],
            highlightbackground=theme["border"],
            highlightcolor=theme["border"],
        )
        self._edit_text.configure(
            bg=theme["input_bg"],
            fg=theme["input_fg"],
            insertbackground=theme["input_insert"],
            selectbackground=theme["accent_soft"],
            selectforeground=theme["accent_text"],
        )
        self._schedule_redraw()

    def _notify_focus(self) -> None:
        if self._on_focus_cb:
            self._on_focus_cb(self)

    def _set_app_status(self, msg: str) -> None:
        if self._on_status_cb:
            self._on_status_cb(msg)

    def _set_feedback(self, msg: str, is_error: bool = False) -> None:
        self._feedback_var.set(msg)
        self._feedback_lbl.configure(foreground=self._theme["error"] if is_error else self._theme["success"])

    def _on_ctrl_enter(self) -> str:
        self.apply_edit()
        return "break"

    def _on_yview(self, *args: Any) -> None:
        self._canvas.yview(*args)
        self._schedule_redraw()

    def _on_yscroll_set(self, first: str, last: str) -> None:
        self._canvas_vs.set(first, last)
        self._schedule_redraw()

    def _on_mousewheel(self, event: tk.Event) -> None:
        if not self._groups:
            return
        delta = -1 if event.delta > 0 else 1
        if abs(event.delta) >= 120:
            delta = int(-event.delta / 120)
        self._canvas.yview_scroll(delta * 3, "units")
        self._schedule_redraw()

    def _on_mousewheel_linux(self, event: tk.Event) -> None:
        if not self._groups:
            return
        self._canvas.yview_scroll(-3 if event.num == 4 else 3, "units")
        self._schedule_redraw()

    def _schedule_redraw(self) -> None:
        if self._redraw_pending:
            return
        self._redraw_pending = True
        self.after_idle(self._flush_redraw)

    def _flush_redraw(self) -> None:
        self._redraw_pending = False
        if self.winfo_exists():
            self._draw_viewport()

    # ------------------------------------------------------------------
    # Data Loading & Saving
    # ------------------------------------------------------------------
    def prompt_import(self) -> None:
        initial_dir = os.path.dirname(self._source_path) if self._source_path else os.getcwd()
        path = filedialog.askopenfilename(
            parent=self.winfo_toplevel(),
            title="Import Timeline Dictionaries",
            initialdir=initial_dir,
            filetypes=[
                ("Data files", "*.txt *.json *.jsonl *.ndjson *.py *.dict *.log"),
                ("All files", "*.*"),
            ],
        )
        if path:
            self.open_file(path)

    def open_file(self, path: str) -> None:
        if not os.path.isfile(path):
            messagebox.showerror(
                "File not found", f"Could not find file:\n{path}", parent=self.winfo_toplevel()
            )
            return
        abs_path = os.path.abspath(path)
        self._load_token += 1
        token = self._load_token
        self._loading = True
        self._info_var.set("Loading...")
        self._progress.configure(value=0)
        self._progress.pack(side=tk.RIGHT, padx=(6, 0))

        def worker() -> None:
            t0 = time.perf_counter()

            def on_progress(done: int, total: int) -> None:
                if total > 0:
                    self._load_queue.put(("progress", (token, min(99.0, (done / total) * 100.0))))

            try:
                result = load_file(
                    abs_path,
                    progress_cb=on_progress,
                    cancel_check=lambda: self._load_token != token,
                )
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                self._load_queue.put(("done", (token, result, elapsed_ms)))
            except Exception as exc:
                self._load_queue.put(("error", (token, abs_path, exc)))

        threading.Thread(target=worker, daemon=True).start()

    def reload_current(self) -> None:
        if self._source_path:
            self.open_file(self._source_path)

    def load_data(self, data: Any, source_name: str = "<memory>") -> None:
        if isinstance(data, list):
            result = LoadResult(
                records=copy.deepcopy(data),
                source_name=source_name,
                is_single_document=False,
                format_detected="python-lines",
            )
        else:
            result = LoadResult(
                records=[copy.deepcopy(data)],
                source_name=source_name,
                is_single_document=True,
                format_detected="python-object",
            )
        self._apply_load_result(result, 0.0)

    def _poll_load_queue(self) -> None:
        try:
            while True:
                kind, payload = self._load_queue.get_nowait()
                if kind == "progress":
                    token, pct = payload
                    if token == self._load_token:
                        self._progress.configure(value=pct)
                elif kind == "done":
                    token, result, elapsed_ms = payload
                    if token == self._load_token:
                        self._loading = False
                        self._progress.pack_forget()
                        self._apply_load_result(result, elapsed_ms)
                elif kind == "error":
                    token, path, exc = payload
                    if token == self._load_token:
                        self._loading = False
                        self._progress.pack_forget()
                        self._info_var.set("Load failed")
                        messagebox.showerror(
                            "Load error",
                            f"Failed to load {path}:\n\n{exc}",
                            parent=self.winfo_toplevel(),
                        )
        except queue.Empty:
            pass
        if self.winfo_exists():
            self._poll_after_id = self.after(40, self._poll_load_queue)

    def _apply_load_result(self, result: LoadResult, _elapsed_ms: float) -> None:
        self._records = result.records
        self._is_single_document = result.is_single_document
        self._source_name = result.source_name
        self._source_path = result.source_path
        self._format_detected = result.format_detected
        self._parse_errors = result.errors
        self._collapsed_groups.clear()
        self._prev_group_y.clear()
        self._prev_card_y.clear()
        self._selected_orig_idx = 0 if self._records else None
        self._selected_path = None
        self._set_dirty(False)
        self._feedback_var.set("")
        self._refresh_discovered_paths()
        self._apply_filter(reset_page=True, animate=False)

    def _refresh_discovered_paths(self) -> None:
        paths = [p for p in discover_paths(self._records) if p != "timestamp"]
        self._key_filter_combo.configure(values=[_ALL_KEYS, "timestamp"] + paths)
        if self._key_filter_var.get() not in ([_ALL_KEYS, "timestamp"] + paths):
            self._key_filter_var.set(_ALL_KEYS)

    def load_copied_data(self, data: Any, is_single_document: bool, source_name: str) -> None:
        if self._dirty:
            if not messagebox.askyesno(
                "Replace unsaved changes?",
                "The Timeline Editor has unsaved changes.\nReplace them with the copied data from Reference?",
                parent=self.winfo_toplevel(),
            ):
                return
        records = [copy.deepcopy(data)] if is_single_document else copy.deepcopy(list(data))
        result = LoadResult(
            records=records,
            source_name=f"copy of {source_name}" if source_name else "copy",
            source_path=None,
            is_single_document=is_single_document,
            format_detected="python-object" if is_single_document else "python-lines",
        )
        self._apply_load_result(result, 0.0)
        self._set_dirty(True)
        self._set_feedback("Copied from Reference")
        self._set_app_status(f"Copied '{source_name}' to Timeline Editor")

    def append_card(self, card_dict: Dict[str, Any], source_label: str = "") -> None:
        new_card = copy.deepcopy(card_dict)
        if "timestamp" not in new_card:
            new_card = {"timestamp": datetime.now().isoformat(), **new_card}
        self._records.append(new_card)
        self._is_single_document = False if len(self._records) > 1 else self._is_single_document
        self._selected_orig_idx = len(self._records) - 1
        self._selected_path = None
        self._pulse_card_idx = self._selected_orig_idx
        self._set_dirty(True)
        self._refresh_discovered_paths()
        self._apply_filter(reset_page=False, animate=True)
        self._go_to_page(self._total_pages() - 1)
        self._set_feedback("Card appended")
        if source_label:
            self._set_app_status(f"Appended card from {source_label} to Timeline")

    def new_timeline(self) -> None:
        if self._dirty:
            if not messagebox.askyesno(
                "Discard unsaved changes?",
                "The Timeline Editor has unsaved changes.\nStart a new empty timeline?",
                parent=self.winfo_toplevel(),
            ):
                return
        self._records = []
        self._filtered_indices = []
        self._is_single_document = False
        self._source_name = "untitled"
        self._source_path = None
        self._format_detected = "python-lines"
        self._parse_errors = []
        self._collapsed_groups.clear()
        self._prev_group_y.clear()
        self._prev_card_y.clear()
        self._selected_orig_idx = None
        self._selected_path = None
        self._set_dirty(False)
        self._refresh_discovered_paths()
        self._apply_filter(reset_page=True, animate=False)
        self._set_feedback("New timeline")

    def save(self) -> bool:
        if not self._source_path:
            return self.save_as()
        try:
            is_single = self._is_single_document and len(self._records) == 1
            fmt = save_file(
                self._source_path,
                self._records,
                is_single_document=is_single,
                format_hint=self._format_detected,
            )
            self._format_detected = fmt
            self._set_dirty(False)
            self._update_info(self._search_var.get().strip())
            self._set_feedback("Saved ✓")
            self._set_app_status(f"Saved {os.path.basename(self._source_path)} [{fmt}]")
            return True
        except Exception as exc:
            messagebox.showerror(
                "Save error",
                f"Failed to save {self._source_path}:\n\n{exc}",
                parent=self.winfo_toplevel(),
            )
            return False

    def save_as(self) -> bool:
        initial_dir = os.path.dirname(self._source_path) if self._source_path else os.getcwd()
        path = filedialog.asksaveasfilename(
            parent=self.winfo_toplevel(),
            title="Save Timeline As",
            initialdir=initial_dir,
            defaultextension=".txt",
            filetypes=[
                ("Text / Python dict lines", "*.txt *.py *.dict"),
                ("JSON Lines", "*.jsonl *.ndjson"),
                ("JSON file", "*.json"),
                ("All files", "*.*"),
            ],
        )
        if not path:
            return False
        self._source_path = os.path.abspath(path)
        self._source_name = os.path.basename(self._source_path)
        return self.save()

    # ------------------------------------------------------------------
    # Filtering, Sorting & Pagination
    # ------------------------------------------------------------------
    def _schedule_filter(self) -> None:
        if self._filter_after_id is not None:
            self.after_cancel(self._filter_after_id)
        self._filter_after_id = self.after(
            220, lambda: self._apply_filter(reset_page=True, animate=False)
        )

    def _clear_search(self) -> None:
        if self._filter_after_id is not None:
            self.after_cancel(self._filter_after_id)
            self._filter_after_id = None
        self._search_var.set("")
        self._key_filter_var.set(_ALL_KEYS)
        self._apply_filter(reset_page=True, animate=False)

    def _apply_filter(self, reset_page: bool = False, animate: bool = True) -> None:
        if self._filter_after_id is not None:
            self.after_cancel(self._filter_after_id)
            self._filter_after_id = None

        query = self._search_var.get().strip()
        key_filter = self._key_filter_var.get()
        if key_filter == _ALL_KEYS:
            key_filter = ""
        case_sensitive = self._case_sensitive_var.get()

        if not query:
            self._filtered_indices = list(range(len(self._records)))
        else:
            self._filtered_indices = [
                i
                for i, rec in enumerate(self._records)
                if matches_query(rec, query, key_path=key_filter, case_sensitive=case_sensitive)
            ]

        if reset_page:
            self._page_index = 0
        else:
            self._page_index = max(0, min(self._page_index, self._total_pages() - 1))

        if self._selected_orig_idx is not None and self._selected_orig_idx not in self._filtered_indices:
            self._selected_orig_idx = self._filtered_indices[0] if self._filtered_indices else None
            self._selected_path = None

        self._rebuild_layout(animate=animate)
        self._update_field_editor()
        self._update_info(query)
        self._update_pager_controls()

    def sort_by_timestamp(self) -> None:
        if not self._records:
            return

        def _key(rec: Any) -> Tuple[int, float, str]:
            if isinstance(rec, dict) and "timestamp" in rec:
                raw = rec["timestamp"]
                dt = parse_timestamp(raw)
                if dt is not None:
                    try:
                        ts_val = dt.timestamp()
                    except (OSError, OverflowError, ValueError):
                        ts_val = 0.0
                    return (0, ts_val, str(raw))
                return (1, 0.0, str(raw))
            return (2, 0.0, "")

        self._records.sort(key=_key, reverse=self._ts_sort_desc)
        arrow = "↓" if self._ts_sort_desc else "↑"
        self._sort_ts_btn.configure(text=f"Sort Timestamp {arrow}")
        self._ts_sort_desc = not self._ts_sort_desc
        self._set_dirty(True)
        self._apply_filter(reset_page=False, animate=True)
        self._set_feedback(f"Sorted by timestamp {arrow}")
        self._set_app_status(f"Timeline sorted by 'timestamp' ({arrow})")

    def _page_size(self) -> int:
        try:
            return max(1, int(self._page_size_var.get()))
        except ValueError:
            return 50

    def _total_pages(self) -> int:
        if not self._filtered_indices:
            return 1
        return max(1, math.ceil(len(self._filtered_indices) / self._page_size()))

    def _go_to_page(self, page_index: int) -> None:
        total = self._total_pages()
        target = max(0, min(page_index, total - 1))
        if target != self._page_index:
            self._page_index = target
            self._prev_group_y.clear()
            self._prev_card_y.clear()
            self._rebuild_layout(animate=False)
            self._update_pager_controls()
            self._update_info(self._search_var.get().strip())
            self._canvas.yview_moveto(0.0)
            self._draw_viewport()

    def _jump_to_entered_page(self) -> None:
        try:
            page_num = int(self._page_entry_var.get().strip())
        except ValueError:
            self._page_entry_var.set(str(self._page_index + 1))
            return
        self._go_to_page(page_num - 1)

    def _on_page_size_change(self) -> None:
        self._page_index = 0
        self._prev_group_y.clear()
        self._prev_card_y.clear()
        self._rebuild_layout(animate=False)
        self._update_pager_controls()
        self._update_info(self._search_var.get().strip())

    def _update_pager_controls(self) -> None:
        total = self._total_pages()
        cur = self._page_index + 1
        self._page_entry_var.set(str(cur))
        self._page_total_var.set(f"/ {total:,}")
        multi = total > 1
        self._first_btn.configure(state=tk.NORMAL if (multi and cur > 1) else tk.DISABLED)
        self._prev_btn.configure(state=tk.NORMAL if (multi and cur > 1) else tk.DISABLED)
        self._next_btn.configure(state=tk.NORMAL if (multi and cur < total) else tk.DISABLED)
        self._last_btn.configure(state=tk.NORMAL if (multi and cur < total) else tk.DISABLED)
        self._page_entry.configure(state=tk.NORMAL if multi else tk.DISABLED)

    def _update_info(self, query: str) -> None:
        parts = []
        if self._source_name:
            parts.append(self._source_name)
        gcount = len(self._groups)
        if query:
            parts.append(f"{len(self._filtered_indices):,}/{len(self._records):,}")
            self._match_var.set(f"{len(self._filtered_indices):,} match(es)")
        else:
            parts.append(f"{gcount:,} grp · {len(self._records):,} card(s)")
            self._match_var.set("")
        if self._parse_errors:
            parts.append(f"⚠ {len(self._parse_errors)}")
        self._info_var.set(" · ".join(parts) if parts else "Empty")

    # ------------------------------------------------------------------
    # Group Expand / Collapse
    # ------------------------------------------------------------------
    def toggle_group_collapsed(self, group_key: str, animate: bool = True) -> None:
        if group_key in self._collapsed_groups:
            self._collapsed_groups.remove(group_key)
        else:
            self._collapsed_groups.add(group_key)
        self._pulse_group_key = group_key
        self._rebuild_layout(animate=animate)

    def collapse_all_groups(self) -> None:
        for gv in self._groups:
            self._collapsed_groups.add(gv.group_key)
        self._rebuild_layout(animate=True)

    def expand_all_groups(self) -> None:
        self._collapsed_groups.clear()
        self._rebuild_layout(animate=True)

    # ------------------------------------------------------------------
    # Fast Pure-Data Layout & Viewport-Culled Canvas Rendering
    # ------------------------------------------------------------------
    def _build_card_pairs(self, record: Any) -> List[Tuple[str, Any, str]]:
        raw_pairs = (
            flatten_dict(record, exclude_keys=("timestamp",))
            if isinstance(record, (dict, list))
            else [("value", record)]
        )
        return [(p, v, summarize_value(v, max_len=92)) for p, v in raw_pairs]

    def _compute_card_height(self, cv: _CardView) -> float:
        cv.kv_rows.clear()
        n = len(cv.flat_pairs)
        if n == 0:
            return self._CARD_HDR_H + self._BODY_PAD_Y * 2 + self._ROW_H
        y = self._CARD_HDR_H + self._BODY_PAD_Y
        for path, _val, _summary in cv.flat_pairs:
            cv.kv_rows[path] = (y, y + self._ROW_H)
            y += self._ROW_H
        return y + self._BODY_PAD_Y

    def _snapshot_positions(self) -> None:
        cur_gy = self._anim_group_y
        cur_cy = self._anim_card_y
        self._prev_group_y = {
            gv.group_key: (cur_gy[gv.group_key] if cur_gy and gv.group_key in cur_gy else gv.header_y)
            for gv in self._groups
        }
        self._prev_card_y = {
            cv.orig_idx: (cur_cy[cv.orig_idx] if cur_cy and cv.orig_idx in cur_cy else cv.y_top)
            for cv in self._cards
        }

    def _rebuild_layout(self, animate: bool = True) -> None:
        if animate and self._groups:
            self._snapshot_positions()
        else:
            self._prev_group_y.clear()
            self._prev_card_y.clear()

        self._cancel_animations()
        self._groups.clear()
        self._cards.clear()
        self._card_by_idx.clear()
        self._group_by_key.clear()

        if not self._filtered_indices:
            self._canvas.configure(scrollregion=(0, 0, 520, 180))
            self._draw_viewport()
            return

        ps = self._page_size()
        start = self._page_index * ps
        end = min(start + ps, len(self._filtered_indices))
        page_indices = self._filtered_indices[start:end]

        grouped = group_records_by_timestamp(self._records, page_indices)
        target_gy: Dict[str, float] = {}
        target_cy: Dict[int, float] = {}

        y = self._TOP_PAD
        for gpos, (gkey, label, raw_ts, member_indices) in enumerate(grouped):
            collapsed = gkey in self._collapsed_groups
            has_valid = gkey != _NO_TS_KEY and parse_timestamp(raw_ts) is not None
            gv = _GroupView(
                group_pos=gpos,
                group_key=gkey,
                display_label=label,
                raw_ts=raw_ts,
                has_valid_ts=has_valid,
                member_count=len(member_indices),
                collapsed=collapsed,
            )
            gv.header_h = self._GROUP_HDR_H
            gv.header_y = y
            target_gy[gkey] = y

            cur_y = y + gv.header_h + self._GROUP_HEADER_GAP
            if not collapsed:
                for pos_in_grp, orig_idx in enumerate(member_indices):
                    cv = _CardView(
                        orig_idx=orig_idx,
                        group_key=gkey,
                        pos_in_group=pos_in_grp,
                        flat_pairs=self._build_card_pairs(self._records[orig_idx]),
                    )
                    cv.height = self._compute_card_height(cv)
                    cv.y_top = cur_y
                    cv.y_bottom = cur_y + cv.height
                    gv.cards.append(cv)
                    self._cards.append(cv)
                    self._card_by_idx[orig_idx] = cv
                    target_cy[orig_idx] = cur_y
                    cur_y += cv.height + self._CARD_GAP
                gv.section_bottom = cur_y - self._CARD_GAP if gv.cards else y + gv.header_h
            else:
                gv.section_bottom = y + gv.header_h

            self._groups.append(gv)
            self._group_by_key[gkey] = gv
            y = gv.section_bottom + self._GROUP_GAP

        self._update_scrollregion()

        can_animate = animate and bool(self._prev_group_y) and self.winfo_ismapped()
        if can_animate:
            self._start_layout_animation(target_gy, target_cy)
        else:
            self._draw_viewport()

        if self._pulse_card_idx is not None or self._pulse_group_key is not None:
            pc, pg = self._pulse_card_idx, self._pulse_group_key
            self._pulse_card_idx = None
            self._pulse_group_key = None
            if self.winfo_ismapped():
                self._start_pulse_animation(pc, pg)

    def _reflow_in_place(self, edited_orig_idx: int) -> None:
        """Ultra-fast O(1)-ish single-card update without rebuilding any other card data."""
        cv = self._card_by_idx.get(edited_orig_idx)
        if cv is None:
            self._rebuild_layout(animate=False)
            return
        old_h = cv.height
        cv.flat_pairs = self._build_card_pairs(self._records[edited_orig_idx])
        cv.height = self._compute_card_height(cv)

        if cv.height != old_h:
            # Recompute y positions linearly (pure float math — microseconds even for 1000 cards!)
            y = self._TOP_PAD
            for gv in self._groups:
                gv.header_y = y
                cur_y = y + gv.header_h + self._GROUP_HEADER_GAP
                if not gv.collapsed:
                    for c in gv.cards:
                        c.y_top = cur_y
                        c.y_bottom = cur_y + c.height
                        cur_y += c.height + self._CARD_GAP
                    gv.section_bottom = cur_y - self._CARD_GAP if gv.cards else y + gv.header_h
                else:
                    gv.section_bottom = y + gv.header_h
                y = gv.section_bottom + self._GROUP_GAP
            self._update_scrollregion()

        self._draw_viewport()
        if self.winfo_ismapped():
            self._start_pulse_animation(edited_orig_idx, None)

    def _update_scrollregion(self) -> None:
        if not self._groups:
            self._canvas.configure(scrollregion=(0, 0, 520, 180))
            return
        total_h = max(140, int(self._groups[-1].section_bottom + self._BOTTOM_PAD))
        total_w = max(320, self._canvas.winfo_width())
        self._canvas.configure(scrollregion=(0, 0, total_w, total_h))

    def _group_width(self) -> int:
        cw = self._canvas.winfo_width()
        if cw <= 1:
            cw = 520
        return max(260, cw - self._GROUP_X - 16)

    def _card_width(self) -> int:
        return max(240, self._group_width() - (self._CARD_X - self._GROUP_X))

    def _draw_viewport(self) -> None:
        c = self._canvas
        th = self._theme
        c.delete("all")

        if not self._groups:
            cw = max(300, c.winfo_width() if c.winfo_width() > 1 else 520)
            c.create_text(
                cw / 2,
                84,
                text="Timeline is empty.\nUse Import..., + Card, or Copy All → from Reference.",
                fill=th["text_muted"],
                font=self._ui_font,
                justify=tk.CENTER,
            )
            return

        view_h = c.winfo_height() if c.winfo_height() > 1 else 600
        view_top = c.canvasy(0) - self._OVERSCAN
        view_bottom = c.canvasy(view_h) + self._OVERSCAN

        group_w = self._group_width()
        card_w = self._card_width()
        gx1 = self._GROUP_X
        gx2 = gx1 + group_w
        cx1 = self._CARD_X
        cx2 = cx1 + card_w
        anim_gy = self._anim_group_y
        anim_cy = self._anim_card_y

        def _gy(gv: _GroupView) -> float:
            return anim_gy[gv.group_key] if anim_gy and gv.group_key in anim_gy else gv.header_y

        def _cy(cv: _CardView) -> float:
            return anim_cy[cv.orig_idx] if anim_cy and cv.orig_idx in anim_cy else cv.y_top

        # Vertical spine covering the whole timeline
        first_dot_y = _gy(self._groups[0]) + self._groups[0].header_h / 2.0
        last_dot_y = _gy(self._groups[-1]) + self._groups[-1].header_h / 2.0
        c.create_line(self._RAIL_X, first_dot_y, self._RAIL_X, last_dot_y, fill=th["rail"], width=2)

        for gv in self._groups:
            gy = _gy(gv)
            gh = gv.header_h
            # Quick viewport cull check using both target & animated bounds
            approx_bottom = gy + gh + (0 if gv.collapsed else (gv.section_bottom - gv.header_y))
            if approx_bottom < view_top and gv.section_bottom < view_top:
                continue
            if gy > view_bottom and gv.header_y > view_bottom:
                continue

            is_multi = gv.member_count > 1
            hdr_bg = th["group_multi_bg"] if is_multi else th["group_single_bg"]
            hdr_border = th["group_multi_border"] if is_multi else th["group_single_border"]
            border_w = 1
            if self._drag_mode == "group" and self._drag_group_pos == gv.group_pos and self._drag_active:
                hdr_border = th["accent"]
                border_w = 2
            elif self._drag_mode == "card" and self._drag_target_group_key == gv.group_key and self._drag_active:
                hdr_border = th["drag_highlight"]
                border_w = 2
            elif self._pulse_group_color and self._pulse_group_key == gv.group_key:
                hdr_border = self._pulse_group_color
                border_w = 2

            # Group rail dot
            dot_y = gy + gh / 2.0
            dot_fill = th["dot_multi"] if is_multi else (th["dot_single"] if gv.has_valid_ts else th["dot_none"])
            c.create_oval(
                self._RAIL_X - self._DOT_R,
                dot_y - self._DOT_R,
                self._RAIL_X + self._DOT_R,
                dot_y + self._DOT_R,
                fill=dot_fill,
                outline=th["dot_outline"],
                width=2,
            )

            # Group header bar
            c.create_rectangle(gx1, gy, gx2, gy + gh, fill=hdr_bg, outline=hdr_border, width=border_w)
            mid_y = gy + gh / 2.0
            c.create_text(
                gx1 + 12, mid_y, text=gv.chevron_text, fill=th["text_secondary"], font=self._ui_bold_font
            )
            c.create_text(
                gx1 + 30, mid_y, text="⋮⋮", fill=th["text_muted"], font=self._ui_bold_font
            )
            ts_fg = th["text_strong"] if gv.has_valid_ts else th["text_muted"]
            c.create_text(
                gx1 + 46,
                mid_y,
                text=gv.display_label,
                fill=ts_fg,
                font=self._mono_bold_font,
                anchor=tk.W,
            )

            # Count pill & '+' button on right
            add_x = gx2 - 14
            c.create_text(add_x, mid_y, text="+", fill=th["accent"], font=self._ui_bold_font)
            pill_x2 = gx2 - 28
            pill_w = max(56, len(gv.count_text) * 7 + 12)
            pill_x1 = pill_x2 - pill_w
            c.create_rectangle(
                pill_x1,
                mid_y - 9,
                pill_x2,
                mid_y + 9,
                fill=th["pill_multi_bg"] if is_multi else th["pill_single_bg"],
                outline=hdr_border,
                width=1,
            )
            c.create_text(
                (pill_x1 + pill_x2) / 2,
                mid_y,
                text=gv.count_text,
                fill=th["pill_multi_fg"] if is_multi else th["pill_single_fg"],
                font=self._ui_font,
            )

            if gv.collapsed or not gv.cards:
                continue

            # Vertical group connector bracket
            last_cy = _cy(gv.cards[-1]) + gv.cards[-1].height - 10
            c.create_line(
                self._BRACKET_X,
                gy + gh,
                self._BRACKET_X,
                max(gy + gh, last_cy),
                fill=th["bracket_multi"] if is_multi else th["bracket_single"],
                width=2,
            )

            for cv in gv.cards:
                cy = _cy(cv)
                cb = cy + cv.height
                if cb < view_top or cy > view_bottom:
                    continue

                is_sel = cv.orig_idx == self._selected_orig_idx
                is_dragging = (
                    self._drag_mode == "card"
                    and self._drag_active
                    and self._drag_card_orig_idx == cv.orig_idx
                )
                border_c = th["card_border_sel"] if is_sel else th["card_border"]
                bw = 2 if is_sel else 1
                if is_dragging:
                    border_c = th["drag_highlight"]
                    bw = 3
                elif self._pulse_card_color and self._pulse_card_idx == cv.orig_idx:
                    border_c = self._pulse_card_color
                    bw = 2

                # Card body background & border
                c.create_rectangle(cx1, cy, cx2, cb, fill=th["card_bg"], outline=border_c, width=bw)

                # Card compact header (no timestamp repeated!)
                ch_bg = th["card_hdr_sel_bg"] if is_sel else th["card_hdr_bg"]
                c.create_rectangle(
                    cx1 + 1, cy + 1, cx2 - 1, cy + self._CARD_HDR_H, fill=ch_bg, outline=""
                )
                c.create_line(
                    cx1, cy + self._CARD_HDR_H, cx2, cy + self._CARD_HDR_H, fill=th["divider"], width=1
                )
                hmid = cy + self._CARD_HDR_H / 2.0
                c.create_text(
                    cx1 + 11, hmid, text="⋮⋮", fill=th["text_muted"], font=self._ui_bold_font
                )

                idx_txt = f"#{cv.orig_idx}"
                idx_w = max(28, len(idx_txt) * 8 + 10)
                idx_x1 = cx1 + 22
                c.create_rectangle(
                    idx_x1,
                    cy + 3,
                    idx_x1 + idx_w,
                    cy + self._CARD_HDR_H - 3,
                    fill=th["idx_sel_bg"] if is_sel else th["idx_bg"],
                    outline="",
                )
                c.create_text(
                    idx_x1 + idx_w / 2, hmid, text=idx_txt, fill=th["idx_fg"], font=self._mono_font
                )
                fc = len(cv.flat_pairs)
                c.create_text(
                    idx_x1 + idx_w + 8,
                    hmid,
                    text=f"{fc} field" if fc == 1 else f"{fc} fields",
                    fill=th["text_muted"],
                    font=self._ui_font,
                    anchor=tk.W,
                )
                c.create_text(cx2 - 12, hmid, text="✕", fill=th["text_muted"], font=self._ui_bold_font)

                # Flattened key-value rows (excluding 'timestamp')
                if not cv.flat_pairs:
                    c.create_text(
                        cx1 + 12,
                        cy + self._CARD_HDR_H + self._BODY_PAD_Y + self._ROW_H / 2.0,
                        text="(no other fields)",
                        fill=th["text_muted"],
                        font=self._mono_font,
                        anchor=tk.W,
                    )
                else:
                    max_val_chars = max(14, int((card_w - self._KEY_COL_W - 24) / 7.5))
                    ry = cy + self._CARD_HDR_H + self._BODY_PAD_Y
                    for r_idx, (path, val, summary) in enumerate(cv.flat_pairs):
                        row_sel = is_sel and path == self._selected_path
                        row_bg = (
                            th["row_sel"]
                            if row_sel
                            else (th["row_even"] if r_idx % 2 == 0 else th["row_odd"])
                        )
                        c.create_rectangle(
                            cx1 + 2, ry, cx2 - 2, ry + self._ROW_H, fill=row_bg, outline=""
                        )
                        rmid = ry + self._ROW_H / 2.0
                        key_disp = path if len(path) <= 22 else path[:19] + "..."
                        c.create_text(
                            cx1 + 10,
                            rmid,
                            text=key_disp,
                            fill=th["key_fg"],
                            font=self._mono_font,
                            anchor=tk.W,
                        )
                        val_disp = summary if len(summary) <= max_val_chars else summary[: max_val_chars - 3] + "..."
                        c.create_text(
                            cx1 + self._KEY_COL_W,
                            rmid,
                            text=val_disp,
                            fill=value_color(val, th),
                            font=self._mono_font,
                            anchor=tk.W,
                        )
                        ry += self._ROW_H

        # Active drop indicator line
        if self._drag_active and self._drag_line_y is not None:
            ly = self._drag_line_y
            x1 = self._drag_line_x1
            x2 = self._drag_line_x2
            c.create_line(x1, ly, x2, ly, fill=th["drop_line"], width=3)
            c.create_oval(x1 - 3, ly - 4, x1 + 5, ly + 4, fill=th["drop_line"], outline=th["dot_outline"])

    def _start_layout_animation(
        self, target_gy: Dict[str, float], target_cy: Dict[int, float]
    ) -> None:
        start_gy = {
            gv.group_key: self._prev_group_y.get(gv.group_key, target_gy[gv.group_key] + 16)
            for gv in self._groups
        }
        start_cy = {
            cv.orig_idx: self._prev_card_y.get(
                cv.orig_idx, start_gy.get(cv.group_key, target_cy[cv.orig_idx] - 14)
            )
            for cv in self._cards
        }
        start_time = time.perf_counter()
        duration = max(0.04, self._anim_duration_ms / 1000.0)

        def step() -> None:
            self._anim_after_id = None
            if not self.winfo_exists() or not self._groups:
                self._anim_group_y = None
                self._anim_card_y = None
                return
            t = (time.perf_counter() - start_time) / duration
            if t >= 1.0:
                self._anim_group_y = None
                self._anim_card_y = None
                self._draw_viewport()
                return
            e = _ease_out_cubic(t)
            self._anim_group_y = {k: start_gy[k] + (target_gy[k] - start_gy[k]) * e for k in target_gy}
            self._anim_card_y = {k: start_cy[k] + (target_cy[k] - start_cy[k]) * e for k in target_cy}
            self._draw_viewport()
            self._anim_after_id = self.after(16, step)

        step()

    def _start_pulse_animation(
        self, card_orig_idx: Optional[int], group_key: Optional[str]
    ) -> None:
        if card_orig_idx is None and group_key is None:
            return
        if self._pulse_after_id is not None:
            try:
                self.after_cancel(self._pulse_after_id)
            except tk.TclError:
                pass
        self._pulse_card_idx = card_orig_idx
        self._pulse_group_key = group_key
        th = self._theme
        c_end = th["card_border_sel"] if card_orig_idx == self._selected_orig_idx else th["card_border"]
        gv = self._group_by_key.get(group_key) if group_key else None
        g_end = th["group_multi_border"] if (gv and gv.member_count > 1) else th["group_single_border"]

        start_time = time.perf_counter()
        duration = 0.26

        def step() -> None:
            self._pulse_after_id = None
            if not self.winfo_exists():
                return
            t = (time.perf_counter() - start_time) / duration
            if t >= 1.0:
                self._pulse_card_color = None
                self._pulse_group_color = None
                self._pulse_card_idx = None
                self._pulse_group_key = None
                self._draw_viewport()
                return
            e = _ease_out_cubic(t)
            self._pulse_card_color = _lerp_color(th["pulse"], c_end, e) if card_orig_idx is not None else None
            self._pulse_group_color = _lerp_color(th["pulse"], g_end, e) if group_key is not None else None
            self._draw_viewport()
            self._pulse_after_id = self.after(16, step)

        step()

    def _on_canvas_configure(self, _event: tk.Event) -> None:
        self._update_scrollregion()
        self._schedule_redraw()

    # ------------------------------------------------------------------
    # Pure-Python Hit Testing & Pointer Interaction
    # ------------------------------------------------------------------
    def _hit_test(self, x: float, y: float) -> Tuple[str, Any]:
        """Return (kind, payload) for canvas coordinates (x, y)."""
        gx1 = self._GROUP_X
        gx2 = gx1 + self._group_width()
        cx1 = self._CARD_X
        cx2 = cx1 + self._card_width()

        for gv in self._groups:
            if y < gv.header_y:
                break
            if y > gv.section_bottom + self._GROUP_GAP:
                continue

            if gx1 <= x <= gx2 and gv.header_y <= y <= gv.header_y + gv.header_h:
                if x <= gx1 + 24:
                    return ("group_toggle", gv.group_key)
                if x >= gx2 - 26:
                    return ("group_add", gv.group_key)
                return ("group_header", gv.group_pos)

            if not gv.collapsed:
                for cv in gv.cards:
                    if cv.y_top <= y <= cv.y_bottom and cx1 <= x <= cx2:
                        rel_y = y - cv.y_top
                        if rel_y <= self._CARD_HDR_H:
                            if x >= cx2 - 26:
                                return ("card_delete", cv.orig_idx)
                            return ("card_header", cv.orig_idx)
                        for path, (ry1, ry2) in cv.kv_rows.items():
                            if ry1 <= rel_y <= ry2:
                                return ("card_row", (cv.orig_idx, path))
                        return ("card_body", cv.orig_idx)
        return ("empty", None)

    def _on_canvas_hover(self, event: tk.Event) -> None:
        if self._drag_active:
            return
        x = self._canvas.canvasx(event.x)
        y = self._canvas.canvasy(event.y)
        kind, _ = self._hit_test(x, y)
        if kind in ("group_toggle", "group_add", "card_delete", "card_row"):
            self._canvas.configure(cursor="hand2")
        elif kind in ("group_header", "card_header"):
            self._canvas.configure(cursor="fleur")
        else:
            self._canvas.configure(cursor="")

    def _on_canvas_press(self, event: tk.Event) -> None:
        self._notify_focus()
        x = self._canvas.canvasx(event.x)
        y = self._canvas.canvasy(event.y)
        kind, payload = self._hit_test(x, y)

        if kind == "group_toggle":
            self.toggle_group_collapsed(payload)
        elif kind == "group_add":
            self.add_card_to_group(payload)
        elif kind == "card_delete":
            self.delete_card(payload)
        elif kind == "card_row":
            orig_idx, path = payload
            self._select_card_and_field(orig_idx, path)
        elif kind == "card_body":
            self._select_card_and_field(payload, None)
        elif kind == "card_header":
            orig_idx = payload
            self._select_card_and_field(
                orig_idx, self._selected_path if orig_idx == self._selected_orig_idx else None
            )
            self._drag_mode = "card"
            self._drag_card_orig_idx = orig_idx
            self._drag_start_y = event.y_root
            self._drag_active = False
            self._drag_target_group_key = None
            self._drag_target_insert_pos = None
        elif kind == "group_header":
            self._drag_mode = "group"
            self._drag_group_pos = payload
            self._drag_start_y = event.y_root
            self._drag_active = False
            self._drag_target_insert_pos = payload

    def _on_canvas_double_click(self, event: tk.Event) -> None:
        x = self._canvas.canvasx(event.x)
        y = self._canvas.canvasy(event.y)
        kind, payload = self._hit_test(x, y)
        if kind == "card_row":
            orig_idx, path = payload
            self._select_card_and_field(orig_idx, path, focus_editor=True)
        elif kind == "group_header":
            gv = self._groups[payload]
            self.toggle_group_collapsed(gv.group_key)

    def _on_canvas_motion(self, event: tk.Event) -> None:
        if self._drag_mode is None or not self._groups:
            return
        if not self._drag_active and abs(event.y_root - self._drag_start_y) < 5:
            return
        self._drag_active = True

        rel_y = event.y_root - self._canvas.winfo_rooty()
        ch = self._canvas.winfo_height()
        if rel_y < 24:
            self._canvas.yview_scroll(-1, "units")
        elif rel_y > ch - 24:
            self._canvas.yview_scroll(1, "units")

        pointer_y = self._canvas.canvasy(rel_y)

        if self._drag_mode == "group":
            insert_pos = len(self._groups)
            for i, gv in enumerate(self._groups):
                if pointer_y < (gv.header_y + gv.section_bottom) / 2.0:
                    insert_pos = i
                    break
            self._drag_target_insert_pos = insert_pos
            if insert_pos <= 0:
                ly = self._groups[0].header_y - self._GROUP_GAP / 2.0
            elif insert_pos >= len(self._groups):
                ly = self._groups[-1].section_bottom + self._GROUP_GAP / 2.0
            else:
                ly = (self._groups[insert_pos - 1].section_bottom + self._groups[insert_pos].header_y) / 2.0
            self._drag_line_y = ly
            self._drag_line_x1 = self._RAIL_X - 6
            self._drag_line_x2 = self._GROUP_X + self._group_width()
            self._set_app_status(f"Dragging timestamp group → slot {insert_pos + 1}")
            self._draw_viewport()
            return

        # Card drag
        target_gv = self._groups[-1]
        for gv in self._groups:
            if pointer_y <= gv.section_bottom + self._GROUP_GAP / 2.0:
                target_gv = gv
                break

        if target_gv.collapsed or not target_gv.cards:
            insert_pos = len(target_gv.cards)
            ly = target_gv.header_y + target_gv.header_h + 3
        else:
            insert_pos = len(target_gv.cards)
            for i, cv in enumerate(target_gv.cards):
                if pointer_y < (cv.y_top + cv.y_bottom) / 2.0:
                    insert_pos = i
                    break
            if insert_pos <= 0:
                ly = target_gv.cards[0].y_top - self._CARD_GAP / 2.0
            elif insert_pos >= len(target_gv.cards):
                ly = target_gv.cards[-1].y_bottom + self._CARD_GAP / 2.0
            else:
                ly = (target_gv.cards[insert_pos - 1].y_bottom + target_gv.cards[insert_pos].y_top) / 2.0

        self._drag_target_group_key = target_gv.group_key
        self._drag_target_insert_pos = insert_pos
        self._drag_line_y = ly
        self._drag_line_x1 = self._BRACKET_X - 4
        self._drag_line_x2 = self._CARD_X + self._card_width()
        self._set_app_status(
            f"Move card #{self._drag_card_orig_idx} → {target_gv.display_label} (slot {insert_pos + 1})"
        )
        self._draw_viewport()

    def _on_canvas_release(self, _event: tk.Event) -> None:
        if self._drag_mode is None:
            return
        mode = self._drag_mode
        was_active = self._drag_active
        card_idx = self._drag_card_orig_idx
        grp_pos = self._drag_group_pos
        tgt_gkey = self._drag_target_group_key
        tgt_pos = self._drag_target_insert_pos

        self._drag_mode = None
        self._drag_active = False
        self._drag_card_orig_idx = None
        self._drag_group_pos = None
        self._drag_target_group_key = None
        self._drag_target_insert_pos = None
        self._drag_line_y = None

        if not was_active:
            return
        if mode == "group" and grp_pos is not None and tgt_pos is not None:
            if not self.reorder_group(grp_pos, tgt_pos):
                self._draw_viewport()
        elif mode == "card" and card_idx is not None and tgt_gkey is not None:
            if not self.move_card_to_group(card_idx, tgt_gkey, tgt_pos):
                self._draw_viewport()

    # ------------------------------------------------------------------
    # Group & Card Reorder Operations
    # ------------------------------------------------------------------
    def move_card_to_group(
        self,
        orig_idx: int,
        target_group_key: str,
        insert_pos_in_group: Optional[int] = None,
        animate: bool = True,
    ) -> bool:
        if not (0 <= orig_idx < len(self._records)):
            return False

        card = self._records[orig_idx]
        old_gkey, _old_label, _old_raw = canonical_timestamp_key(card)

        ps = self._page_size()
        page_start = self._page_index * ps
        page_end = min(page_start + ps, len(self._filtered_indices))
        page_indices = self._filtered_indices[page_start:page_end]

        grouped = group_records_by_timestamp(self._records, page_indices)
        target_info = next((g for g in grouped if g[0] == target_group_key), None)
        if target_info is None:
            return False
        _, target_label, target_raw_ts, target_members = target_info

        same_group = old_gkey == target_group_key
        if same_group and insert_pos_in_group is not None:
            old_pos = target_members.index(orig_idx) if orig_idx in target_members else -1
            if old_pos == -1:
                return False
            new_pos = insert_pos_in_group - 1 if insert_pos_in_group > old_pos else insert_pos_in_group
            new_pos = max(0, min(new_pos, len(target_members) - 1))
            if new_pos == old_pos:
                return False

        if not same_group and isinstance(card, dict):
            if target_group_key == _NO_TS_KEY:
                card.pop("timestamp", None)
            else:
                card["timestamp"] = copy.deepcopy(target_raw_ts)

        new_groups_order: List[List[int]] = []
        for gkey, _lbl, _raw, members in grouped:
            filtered_members = [m for m in members if m != orig_idx]
            if gkey == target_group_key:
                pos = len(filtered_members) if insert_pos_in_group is None else insert_pos_in_group
                if same_group and insert_pos_in_group is not None:
                    old_pos = members.index(orig_idx)
                    if insert_pos_in_group > old_pos:
                        pos = insert_pos_in_group - 1
                pos = max(0, min(pos, len(filtered_members)))
                filtered_members.insert(pos, orig_idx)
            if filtered_members:
                new_groups_order.append(filtered_members)

        ordered_orig_indices = [idx for grp in new_groups_order for idx in grp]
        snapshot = {idx: self._records[idx] for idx in page_indices}
        new_selected = orig_idx
        for slot_idx, new_orig_idx in zip(page_indices, ordered_orig_indices):
            self._records[slot_idx] = snapshot[new_orig_idx]
            if new_orig_idx == orig_idx:
                new_selected = slot_idx

        self._selected_orig_idx = new_selected
        self._pulse_card_idx = new_selected
        self._pulse_group_key = target_group_key
        if not same_group:
            self._collapsed_groups.discard(target_group_key)
        self._set_dirty(True)
        self._rebuild_layout(animate=animate)
        self._update_field_editor()
        self._update_info(self._search_var.get().strip())
        msg = (
            f"Moved card #{new_selected} within group"
            if same_group
            else f"Moved card #{new_selected} → {target_label}"
        )
        self._set_feedback(msg)
        self._set_app_status(msg)
        return True

    def reorder_group(
        self,
        from_group_pos: int,
        insert_group_pos: int,
        sync_timestamps: Optional[bool] = None,
        animate: bool = True,
    ) -> bool:
        ps = self._page_size()
        page_start = self._page_index * ps
        page_end = min(page_start + ps, len(self._filtered_indices))
        page_indices = self._filtered_indices[page_start:page_end]

        grouped = group_records_by_timestamp(self._records, page_indices)
        if not (0 <= from_group_pos < len(grouped)):
            return False

        target_pos = insert_group_pos - 1 if insert_group_pos > from_group_pos else insert_group_pos
        target_pos = max(0, min(target_pos, len(grouped) - 1))
        if target_pos == from_group_pos:
            return False

        use_sync = self._sync_ts_on_drag_var.get() if sync_timestamps is None else sync_timestamps
        saved_group_ts = [copy.deepcopy(g[2]) for g in grouped]
        moved_group = grouped.pop(from_group_pos)
        grouped.insert(target_pos, moved_group)

        snapshot = {idx: self._records[idx] for idx in page_indices}
        reordered_records: List[Any] = []
        for g_i, (_gkey, _lbl, _raw, members) in enumerate(grouped):
            for idx in members:
                rec = snapshot[idx]
                if use_sync and isinstance(rec, dict):
                    if saved_group_ts[g_i] is not None:
                        rec["timestamp"] = copy.deepcopy(saved_group_ts[g_i])
                    else:
                        rec.pop("timestamp", None)
                reordered_records.append(rec)

        for slot_idx, rec in zip(page_indices, reordered_records):
            self._records[slot_idx] = rec

        self._pulse_group_key = (
            moved_group[0] if not use_sync else canonical_timestamp_key(reordered_records[0])[0]
        )
        self._set_dirty(True)
        self._rebuild_layout(animate=animate)
        self._update_field_editor()
        note = " (timestamps synced)" if use_sync else ""
        msg = f"Moved group to position {target_pos + 1}{note}"
        self._set_feedback(msg)
        self._set_app_status(msg)
        return True

    def reorder_displayed_card(
        self,
        from_page_pos: int,
        insert_page_pos: int,
        sync_timestamps: Optional[bool] = None,
    ) -> bool:
        ps = self._page_size()
        page_start = self._page_index * ps
        page_count = min(ps, len(self._filtered_indices) - page_start)
        if not (0 <= from_page_pos < page_count):
            return False
        target_page_pos = insert_page_pos - 1 if insert_page_pos > from_page_pos else insert_page_pos
        target_page_pos = max(0, min(target_page_pos, page_count - 1))
        if target_page_pos == from_page_pos:
            return False

        use_sync = self._sync_ts_on_drag_var.get() if sync_timestamps is None else sync_timestamps
        src_fpos = page_start + from_page_pos
        dst_fpos = page_start + target_page_pos
        lo, hi = min(src_fpos, dst_fpos), max(src_fpos, dst_fpos)
        affected_indices = [self._filtered_indices[k] for k in range(lo, hi + 1)]
        slot_records = [self._records[idx] for idx in affected_indices]
        saved_ts = [
            copy.deepcopy(r.get("timestamp")) if isinstance(r, dict) and "timestamp" in r else None
            for r in slot_records
        ]
        moved = slot_records.pop(src_fpos - lo)
        slot_records.insert(dst_fpos - lo, moved)
        for i, rec_idx in enumerate(affected_indices):
            if use_sync and isinstance(slot_records[i], dict) and saved_ts[i] is not None:
                slot_records[i]["timestamp"] = saved_ts[i]
            self._records[rec_idx] = slot_records[i]

        self._selected_orig_idx = affected_indices[dst_fpos - lo]
        self._pulse_card_idx = self._selected_orig_idx
        self._set_dirty(True)
        self._rebuild_layout(animate=True)
        self._update_field_editor()
        return True

    # ------------------------------------------------------------------
    # Card & Flattened Field Editing (O(1) Fast Path!)
    # ------------------------------------------------------------------
    def _select_card_and_field(
        self, orig_idx: int, path: Optional[str], focus_editor: bool = False
    ) -> None:
        self._notify_focus()
        self._selected_orig_idx = orig_idx
        self._selected_path = path
        self._draw_viewport()
        self._update_field_editor()
        if focus_editor:
            self._edit_text.focus_set()
            self._edit_text.tag_add("sel", "1.0", "end-1c")

    def _current_record(self) -> Optional[Any]:
        if self._selected_orig_idx is None:
            return None
        if 0 <= self._selected_orig_idx < len(self._records):
            return self._records[self._selected_orig_idx]
        return None

    def _lookup_flat_value(self, record: Any, path: str) -> Tuple[bool, Any]:
        pairs = flatten_dict(record) if isinstance(record, (dict, list)) else [("value", record)]
        for k, v in pairs:
            if k == path:
                return True, v
        return False, None

    def _update_field_editor(self) -> None:
        rec = self._current_record()
        if rec is None:
            self._card_badge_var.set("No card selected")
            self._edit_ts_var.set("")
            self._edit_ts_entry.configure(state=tk.DISABLED)
            self._ts_apply_btn.configure(state=tk.DISABLED)
            self._edit_path_var.set("")
            self._edit_path_entry.configure(state=tk.DISABLED)
            self._edit_text.configure(state=tk.NORMAL)
            self._edit_text.delete("1.0", tk.END)
            self._edit_text.configure(state=tk.DISABLED)
            self._apply_btn.configure(state=tk.DISABLED)
            self._revert_btn.configure(state=tk.DISABLED)
            self._add_field_btn.configure(state=tk.DISABLED)
            self._del_field_btn.configure(state=tk.DISABLED)
            return

        self._edit_ts_entry.configure(state=tk.NORMAL if isinstance(rec, dict) else tk.DISABLED)
        self._ts_apply_btn.configure(state=tk.NORMAL if isinstance(rec, dict) else tk.DISABLED)
        self._edit_path_entry.configure(state=tk.NORMAL)
        self._edit_text.configure(state=tk.NORMAL)
        self._apply_btn.configure(state=tk.NORMAL)
        self._revert_btn.configure(state=tk.NORMAL)
        self._add_field_btn.configure(state=tk.NORMAL if isinstance(rec, dict) else tk.DISABLED)

        self._card_badge_var.set(f"Card #{self._selected_orig_idx}")
        self._edit_ts_var.set(
            str(rec.get("timestamp", "")) if isinstance(rec, dict) and "timestamp" in rec else ""
        )

        if not self._selected_path:
            pairs = (
                flatten_dict(rec, exclude_keys=("timestamp",))
                if isinstance(rec, (dict, list))
                else [("value", rec)]
            )
            self._selected_path = pairs[0][0] if pairs else ""

        found, val = self._lookup_flat_value(rec, self._selected_path) if self._selected_path else (False, None)
        self._edit_path_var.set(self._selected_path or "")
        self._del_field_btn.configure(state=tk.NORMAL if found else tk.DISABLED)

        self._edit_text.delete("1.0", tk.END)
        if found:
            self._edit_type_var.set(_infer_type_mode(val))
            self._edit_text.insert(
                "1.0", val if isinstance(val, str) else format_value(val, mode="python", width=64)
            )
        else:
            self._edit_type_var.set("auto")

    def apply_timestamp_edit(self) -> bool:
        rec = self._current_record()
        if not isinstance(rec, dict) or self._selected_orig_idx is None:
            return False
        new_ts = self._edit_ts_var.get().strip()
        if not new_ts:
            rec.pop("timestamp", None)
        else:
            rec["timestamp"] = new_ts
        gkey, _lbl, _raw = canonical_timestamp_key(rec)
        self._collapsed_groups.discard(gkey)
        self._pulse_card_idx = self._selected_orig_idx
        self._pulse_group_key = gkey
        self._set_dirty(True)
        self._rebuild_layout(animate=True)
        self._update_field_editor()
        self._update_info(self._search_var.get().strip())
        self._set_feedback("Updated group timestamp ✓")
        return True

    def revert_field(self) -> None:
        self._update_field_editor()
        if self._current_record() is not None:
            self._set_feedback("Reverted")

    def apply_edit(self) -> bool:
        rec = self._current_record()
        if rec is None or self._selected_orig_idx is None:
            return False
        if not isinstance(rec, (dict, list)):
            self._set_feedback("Card is not a dict/list", is_error=True)
            return False

        new_path = self._edit_path_var.get().strip()
        if not new_path:
            self._set_feedback("Key / Path cannot be empty.", is_error=True)
            return False

        raw_val = self._edit_text.get("1.0", "end-1c")
        try:
            new_val = parse_editor_value(raw_val, self._edit_type_var.get())
        except ValueError as exc:
            self._set_feedback(str(exc), is_error=True)
            return False

        old_path = self._selected_path
        renamed = bool(old_path and old_path != new_path)
        try:
            if renamed:
                found, _ = self._lookup_flat_value(rec, old_path)  # type: ignore[arg-type]
                if found:
                    delete_by_path(rec, old_path)  # type: ignore[arg-type]
            set_by_path(rec, new_path, new_val)
        except Exception as exc:
            self._set_feedback(str(exc), is_error=True)
            return False

        self._selected_path = None if new_path == "timestamp" else new_path
        self._set_dirty(True)
        if renamed or new_path == "timestamp":
            self._refresh_discovered_paths()
        if new_path == "timestamp":
            self._pulse_card_idx = self._selected_orig_idx
            self._rebuild_layout(animate=True)
        else:
            # Fast path: only refresh the edited card in place!
            self._reflow_in_place(self._selected_orig_idx)
        self._update_field_editor()
        self._set_feedback("Applied ✓")
        self._set_app_status(f"Updated Card #{self._selected_orig_idx} · {new_path}")
        return True

    def add_field(self) -> None:
        rec = self._current_record()
        if not isinstance(rec, dict) or self._selected_orig_idx is None:
            return
        dlg = _AddFieldDialog(
            self,
            title="Add Flattened Field",
            mono_font=self._mono_font,
            theme=self._theme,
            prompt_text=f"Add field to Card #{self._selected_orig_idx} (dot-paths create nested dicts):",
        )
        self.wait_window(dlg)
        if dlg.result is None:
            return
        path, val = dlg.result
        try:
            set_by_path(rec, path, val)
        except Exception as exc:
            messagebox.showerror("Add field error", str(exc), parent=self.winfo_toplevel())
            return
        self._selected_path = None if path == "timestamp" else path
        self._set_dirty(True)
        self._refresh_discovered_paths()
        if path == "timestamp":
            self._rebuild_layout(animate=True)
        else:
            self._reflow_in_place(self._selected_orig_idx)
        self._update_field_editor()
        self._set_feedback(f"Added '{path}'")

    def delete_field(self) -> None:
        rec = self._current_record()
        if rec is None or not self._selected_path or self._selected_orig_idx is None:
            return
        try:
            delete_by_path(rec, self._selected_path)
        except Exception as exc:
            self._set_feedback(str(exc), is_error=True)
            return
        deleted = self._selected_path
        self._selected_path = None
        self._set_dirty(True)
        self._reflow_in_place(self._selected_orig_idx)
        self._update_field_editor()
        self._set_feedback(f"Deleted '{deleted}'")

    def add_card_to_group(self, group_key: str) -> None:
        gv = self._group_by_key.get(group_key)
        if gv is None:
            return
        base: Dict[str, Any] = {"event": {"id": len(self._records)}}
        if group_key != _NO_TS_KEY:
            base = {"timestamp": copy.deepcopy(gv.raw_ts), **base}
        self._records.append(base)
        self._collapsed_groups.discard(group_key)
        self._selected_orig_idx = len(self._records) - 1
        self._selected_path = None
        self._pulse_card_idx = self._selected_orig_idx
        self._pulse_group_key = group_key
        self._set_dirty(True)
        self._apply_filter(reset_page=False, animate=True)
        self._set_feedback(f"Added card to {gv.display_label}")

    def add_card(self) -> None:
        dlg = _AddFieldDialog(
            self,
            title="Add Timeline Card",
            mono_font=self._mono_font,
            theme=self._theme,
            prompt_text="Enter a dictionary literal (matching 'timestamp' joins that group):",
            initial_value=repr(
                {"timestamp": datetime.now().isoformat(), "event": {"id": len(self._records)}}
            ),
            show_path=False,
        )
        self.wait_window(dlg)
        if dlg.result is None:
            return
        _path, val = dlg.result
        if isinstance(val, dict):
            card = val
            if "timestamp" not in card:
                card["timestamp"] = datetime.now().isoformat()
        else:
            card = {"timestamp": datetime.now().isoformat(), "value": val}
        self._records.append(card)
        gkey, _lbl, _raw = canonical_timestamp_key(card)
        self._collapsed_groups.discard(gkey)
        self._selected_orig_idx = len(self._records) - 1
        self._selected_path = None
        self._pulse_card_idx = self._selected_orig_idx
        self._pulse_group_key = gkey
        self._set_dirty(True)
        self._refresh_discovered_paths()
        self._apply_filter(reset_page=False, animate=True)
        self._go_to_page(self._total_pages() - 1)
        self._set_feedback(f"Added Card #{self._selected_orig_idx}")

    def delete_card(self, orig_idx: int) -> None:
        if not (0 <= orig_idx < len(self._records)):
            return
        del self._records[orig_idx]
        if self._selected_orig_idx == orig_idx:
            self._selected_orig_idx = min(orig_idx, len(self._records) - 1) if self._records else None
            self._selected_path = None
        elif self._selected_orig_idx is not None and self._selected_orig_idx > orig_idx:
            self._selected_orig_idx -= 1
        self._set_dirty(True)
        self._apply_filter(reset_page=False, animate=True)
        self._set_feedback(f"Deleted card #{orig_idx}")

    # ------------------------------------------------------------------
    # Clipboard / Utility
    # ------------------------------------------------------------------
    def _copy_to_clipboard(self, text: str) -> None:
        top = self.winfo_toplevel()
        top.clipboard_clear()
        top.clipboard_append(text)
        top.update_idletasks()

    def copy_key(self) -> None:
        if self._selected_path:
            self._copy_to_clipboard(self._selected_path)

    def copy_path(self) -> None:
        if self._selected_orig_idx is not None and self._selected_path:
            self._copy_to_clipboard(f"[{self._selected_orig_idx}].{self._selected_path}")

    def copy_value(self) -> None:
        rec = self._current_record()
        if rec is None:
            return
        if self._selected_path:
            found, val = self._lookup_flat_value(rec, self._selected_path)
            if found:
                self._copy_to_clipboard(val if isinstance(val, str) else repr(val))
                return
        self._copy_to_clipboard(repr(rec))

    def focus_search(self) -> None:
        self._search_entry.focus_set()
        self._search_entry.selection_range(0, tk.END)

    def set_wrap(self, enabled: bool) -> None:
        self._edit_text.configure(wrap=tk.WORD if enabled else tk.NONE)

    def show_parse_warnings(self) -> None:
        if not self._parse_errors:
            messagebox.showinfo(
                "Parse Warnings", "No parse warnings in Timeline Editor.", parent=self.winfo_toplevel()
            )
            return
        th = self._theme
        win = tk.Toplevel(self.winfo_toplevel())
        win.title(f"Timeline Editor — Parse Warnings ({len(self._parse_errors)})")
        win.geometry("660x340")
        txt = tk.Text(win, wrap=tk.NONE, font=self._mono_font, bg=th["input_bg"], fg=th["input_fg"])
        ys = ttk.Scrollbar(win, orient=tk.VERTICAL, command=txt.yview)
        xs = ttk.Scrollbar(win, orient=tk.HORIZONTAL, command=txt.xview)
        txt.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        win.rowconfigure(0, weight=1)
        win.columnconfigure(0, weight=1)
        txt.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        for err in self._parse_errors[:500]:
            txt.insert(tk.END, f"Line {err.line_number}: {err.message}\n  {err.snippet}\n\n")
        txt.configure(state=tk.DISABLED)
