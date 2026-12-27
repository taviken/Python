"""Pure-Python tkinter / ttk dual-pane dictionary viewer & timeline editor.

Left pane:  Read-only Reference viewer with its own Import button.
Right pane: Scrollable timeline of draggable, flattened dictionary cards (keyed by 'timestamp').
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
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    from .data_loader import (
        LoadResult,
        delete_by_path,
        discover_paths,
        flatten_dict,
        format_path_segment,
        format_timestamp_label,
        format_value,
        group_records_by_timestamp,
        is_expandable,
        iter_children,
        load_file,
        make_sort_key,
        matches_query,
        parse_editor_value,
        parse_timestamp,
        save_file,
        set_by_path,
        summarize_value,
        timestamp_sort_key,
        type_name,
    )
    from .themes import LIGHT_THEME, Theme, get_theme
except ImportError:
    from data_loader import (  # type: ignore[no-redef]
        LoadResult,
        delete_by_path,
        discover_paths,
        flatten_dict,
        format_path_segment,
        format_timestamp_label,
        format_value,
        group_records_by_timestamp,
        is_expandable,
        iter_children,
        load_file,
        make_sort_key,
        matches_query,
        parse_editor_value,
        parse_timestamp,
        save_file,
        set_by_path,
        summarize_value,
        timestamp_sort_key,
        type_name,
    )
    from themes import LIGHT_THEME, Theme, get_theme  # type: ignore[no-redef]


_PLACEHOLDER_TAG = "__placeholder__"
_MAX_EXPAND_NODES = 1500
_REF_PAGE_SIZES = ("100", "250", "500", "1000", "5000")
_TIMELINE_PAGE_SIZES = ("20", "50", "100", "250", "500")
_ORIGINAL_ORDER = "<original order>"
_ALL_KEYS = "<all keys>"
_VALUE_TYPES = ("auto", "str", "int", "float", "bool", "None", "dict", "list", "tuple", "json")


def _detect_fonts() -> Tuple[Tuple[str, ...], Tuple[str, ...], Tuple[str, ...], Tuple[str, ...]]:
    if sys.platform == "darwin":
        return (
            ("SF Pro Text", 12),
            ("SF Pro Text", 12, "bold"),
            ("Menlo", 11),
            ("Menlo", 11, "bold"),
        )
    if sys.platform.startswith("linux"):
        return (
            ("DejaVu Sans", 9),
            ("DejaVu Sans", 9, "bold"),
            ("DejaVu Sans Mono", 10),
            ("DejaVu Sans Mono", 10, "bold"),
        )
    return (
        ("Segoe UI", 9),
        ("Segoe UI", 9, "bold"),
        ("Consolas", 10),
        ("Consolas", 10, "bold"),
    )


def _value_color(value: Any) -> str:
    if value is None:
        return "#6b7280"
    if isinstance(value, bool):
        return "#7e22ce"
    if isinstance(value, (int, float)):
        return "#1d4ed8"
    if isinstance(value, str):
        return "#15803d"
    return "#334155"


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


class _NodeMeta:
    __slots__ = ("key_label", "path", "value", "loaded", "is_record_root")

    def __init__(
        self,
        key_label: str,
        path: str,
        value: Any,
        loaded: bool = False,
        is_record_root: bool = False,
    ) -> None:
        self.key_label = key_label
        self.path = path
        self.value = value
        self.loaded = loaded
        self.is_record_root = is_record_root


# ----------------------------------------------------------------------
# Left Pane: Strictly Read-Only Reference Viewer
# ----------------------------------------------------------------------
class ReferencePane(ttk.Frame):
    """Read-only reference dictionary viewer with its own Import button and lazy Treeview."""

    def __init__(
        self,
        parent: tk.Widget,
        mono_font: Tuple[str, ...],
        on_copy_all: Optional[Callable[[Any, bool, str], None]] = None,
        on_append_card: Optional[Callable[[Dict[str, Any], str], None]] = None,
        on_focus_cb: Optional[Callable[[Any], None]] = None,
        on_status_cb: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(parent)
        self.pane_title = "Reference"
        self.read_only = True
        self._mono_font = mono_font
        self._on_copy_all = on_copy_all
        self._on_append_card = on_append_card
        self._on_focus_cb = on_focus_cb
        self._on_status_cb = on_status_cb

        self._records: List[Any] = []
        self._filtered_indices: List[int] = []
        self._is_single_document = False
        self._source_name = ""
        self._source_path: Optional[str] = None
        self._format_detected = ""
        self._parse_errors: List[Any] = []
        self._discovered_paths: List[str] = []

        self._nodes: Dict[str, _NodeMeta] = {}
        self._selected_meta: Optional[_NodeMeta] = None

        self._page_size_var = tk.StringVar(value="500")
        self._page_index = 0
        self._page_entry_var = tk.StringVar(value="1")
        self._page_total_var = tk.StringVar(value="/ 1")
        self._search_var = tk.StringVar()
        self._key_filter_var = tk.StringVar(value=_ALL_KEYS)
        self._case_sensitive_var = tk.BooleanVar(value=False)
        self._sort_field_var = tk.StringVar(value=_ORIGINAL_ORDER)
        self._sort_desc = False
        self._detail_mode_var = tk.StringVar(value="python")
        self._match_var = tk.StringVar(value="")
        self._info_var = tk.StringVar(value="No file loaded")
        self._path_var = tk.StringVar(value="")
        self._meta_var = tk.StringVar(value="No selection (read-only)")

        self._load_queue: "queue.Queue[Tuple[str, Any]]" = queue.Queue()
        self._loading = False
        self._load_token = 0
        self._filter_after_id: Optional[str] = None

        self._theme: Theme = LIGHT_THEME
        self._build_ui()
        self.apply_theme(self._theme)
        self._poll_after_id: Optional[str] = self.after(40, self._poll_load_queue)
        self.bind("<Destroy>", self._on_destroy, add="+")

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self and self._poll_after_id is not None:
            try:
                self.after_cancel(self._poll_after_id)
            except tk.TclError:
                pass
            self._poll_after_id = None

    def _build_ui(self) -> None:
        header = ttk.Frame(self, style="RefHeader.TFrame", padding=(8, 6))
        header.pack(fill=tk.X)

        ttk.Label(header, text="Reference", style="RefTitle.TLabel").pack(side=tk.LEFT)
        self._ref_badge_lbl = tk.Label(
            header,
            text="READ-ONLY",
            font=("Segoe UI", 7, "bold") if sys.platform == "win32" else None,
            padx=6,
            pady=1,
        )
        self._ref_badge_lbl.pack(side=tk.LEFT, padx=(6, 0))

        actions = ttk.Frame(header, style="RefHeader.TFrame")
        actions.pack(side=tk.RIGHT)
        ttk.Button(actions, text="Import...", style="Small.TButton", command=self.prompt_import).pack(
            side=tk.LEFT, padx=(0, 3)
        )
        ttk.Button(actions, text="Reload", style="Small.TButton", command=self.reload_current).pack(
            side=tk.LEFT, padx=(0, 3)
        )
        if self._on_copy_all:
            ttk.Button(
                actions, text="Copy All →", style="Small.TButton", command=self.send_all_to_editor
            ).pack(side=tk.LEFT)

        toolbar = ttk.Frame(self, padding=(6, 4))
        toolbar.pack(fill=tk.X)

        search_row = ttk.Frame(toolbar)
        search_row.pack(fill=tk.X)
        ttk.Label(search_row, text="Find:").pack(side=tk.LEFT)
        self._search_entry = ttk.Entry(search_row, textvariable=self._search_var, width=16)
        self._search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 4))
        self._search_entry.bind("<Return>", lambda _e: self._apply_filter_and_sort(reset_page=True))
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
            "<<ComboboxSelected>>", lambda _e: self._apply_filter_and_sort(reset_page=True)
        )
        ttk.Checkbutton(
            search_row,
            text="Aa",
            variable=self._case_sensitive_var,
            command=lambda: self._apply_filter_and_sort(reset_page=True),
        ).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(search_row, text="Clear", style="Small.TButton", command=self._clear_search).pack(
            side=tk.LEFT
        )

        sort_row = ttk.Frame(toolbar, padding=(0, 3, 0, 0))
        sort_row.pack(fill=tk.X)
        ttk.Label(sort_row, text="Sort:").pack(side=tk.LEFT)
        self._sort_combo = ttk.Combobox(
            sort_row,
            textvariable=self._sort_field_var,
            values=(_ORIGINAL_ORDER,),
            state="readonly",
            width=18,
        )
        self._sort_combo.pack(side=tk.LEFT, padx=(4, 4))
        self._sort_combo.bind(
            "<<ComboboxSelected>>", lambda _e: self._apply_filter_and_sort(reset_page=True)
        )
        self._sort_dir_btn = ttk.Button(
            sort_row, text="Asc ↑", width=7, style="Small.TButton", command=self._toggle_sort_dir
        )
        self._sort_dir_btn.pack(side=tk.LEFT)
        ttk.Label(sort_row, textvariable=self._match_var, style="Muted.TLabel").pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(
            sort_row, text="Collapse", style="Small.TButton", command=self._collapse_all
        ).pack(side=tk.RIGHT)
        ttk.Button(
            sort_row, text="Expand", style="Small.TButton", command=self._expand_all_capped
        ).pack(side=tk.RIGHT, padx=(0, 3))

        self._vpaned = ttk.PanedWindow(self, orient=tk.VERTICAL)
        self._vpaned.pack(fill=tk.BOTH, expand=True, padx=6, pady=(0, 2))

        tree_wrap = ttk.Frame(self._vpaned)
        self._vpaned.add(tree_wrap, weight=3)

        self._tree = ttk.Treeview(
            tree_wrap,
            columns=("type", "value"),
            show="tree headings",
            selectmode="browse",
        )
        self._tree.heading("#0", text="Key / Index", anchor=tk.W)
        self._tree.heading("type", text="Type", anchor=tk.W)
        self._tree.heading("value", text="Value / Summary", anchor=tk.W)
        self._tree.column("#0", width=170, minwidth=90, stretch=False)
        self._tree.column("type", width=62, minwidth=48, stretch=False)
        self._tree.column("value", width=240, minwidth=120, stretch=True)

        ys = ttk.Scrollbar(tree_wrap, orient=tk.VERTICAL, command=self._tree.yview)
        xs = ttk.Scrollbar(tree_wrap, orient=tk.HORIZONTAL, command=self._tree.xview)
        self._tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)

        tree_wrap.rowconfigure(0, weight=1)
        tree_wrap.columnconfigure(0, weight=1)
        self._tree.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")

        self._tree.tag_configure("odd", background="#f9fafb")
        self._tree.tag_configure("even", background="#ffffff")
        self._tree.tag_configure("type_dict", foreground="#1f2937")
        self._tree.tag_configure("type_list", foreground="#334155")
        self._tree.tag_configure("type_str", foreground="#15803d")
        self._tree.tag_configure("type_num", foreground="#1d4ed8")
        self._tree.tag_configure("type_bool", foreground="#7e22ce")
        self._tree.tag_configure("type_none", foreground="#6b7280")

        self._tree.bind("<<TreeviewOpen>>", self._on_tree_open)
        self._tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self._tree.bind("<FocusIn>", lambda _e: self._notify_focus())
        self._tree.bind("<Button-1>", lambda _e: self._notify_focus(), add="+")
        self._tree.bind("<Button-3>", self._on_right_click)
        self._tree.bind("<Button-2>", self._on_right_click)
        self._tree.bind("<Control-c>", lambda _e: self.copy_value())
        self._tree.bind("<Control-C>", lambda _e: self.copy_value())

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
            pager, textvariable=self._page_size_var, values=_REF_PAGE_SIZES, state="readonly", width=5
        )
        ps_combo.pack(side=tk.LEFT)
        ps_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_page_size_change())
        ttk.Label(pager, text="/pg", style="Muted.TLabel").pack(side=tk.LEFT, padx=(2, 0))
        self._progress = ttk.Progressbar(pager, mode="determinate", length=80, maximum=100)
        ttk.Label(pager, textvariable=self._info_var, style="Muted.TLabel").pack(
            side=tk.RIGHT, padx=(6, 0)
        )

        # Read-only detail inspector
        bottom = ttk.Frame(self._vpaned, style="Surface.TFrame")
        self._vpaned.add(bottom, weight=2)

        top = ttk.Frame(bottom, style="Surface.TFrame", padding=(8, 6, 8, 4))
        top.pack(fill=tk.X)
        path_row = ttk.Frame(top, style="Surface.TFrame")
        path_row.pack(fill=tk.X)
        ttk.Label(path_row, textvariable=self._path_var, style="Path.TLabel").pack(
            side=tk.LEFT, fill=tk.X, expand=True
        )
        ttk.Button(path_row, text="Copy Path", style="Small.TButton", command=self.copy_path).pack(
            side=tk.RIGHT
        )
        meta_row = ttk.Frame(top, style="Surface.TFrame", padding=(0, 4, 0, 0))
        meta_row.pack(fill=tk.X)
        ttk.Label(meta_row, textvariable=self._meta_var, style="Meta.TLabel").pack(side=tk.LEFT)
        for label, mode in (("Compact", "compact"), ("JSON", "json"), ("Python", "python")):
            ttk.Radiobutton(
                meta_row,
                text=label,
                value=mode,
                variable=self._detail_mode_var,
                command=self._refresh_detail,
            ).pack(side=tk.RIGHT, padx=(6, 0))

        ttk.Separator(bottom, orient=tk.HORIZONTAL).pack(fill=tk.X)
        text_frame = ttk.Frame(bottom, style="Surface.TFrame")
        text_frame.pack(fill=tk.BOTH, expand=True)
        self._detail_text = tk.Text(
            text_frame,
            wrap=tk.WORD,
            font=self._mono_font,
            bg="#f8fafc",
            fg="#1e293b",
            relief=tk.FLAT,
            borderwidth=0,
            padx=8,
            pady=6,
            undo=False,
            state=tk.DISABLED,
        )
        dys = ttk.Scrollbar(text_frame, orient=tk.VERTICAL, command=self._detail_text.yview)
        dxs = ttk.Scrollbar(text_frame, orient=tk.HORIZONTAL, command=self._detail_text.xview)
        self._detail_text.configure(yscrollcommand=dys.set, xscrollcommand=dxs.set)
        text_frame.rowconfigure(0, weight=1)
        text_frame.columnconfigure(0, weight=1)
        self._detail_text.grid(row=0, column=0, sticky="nsew")
        dys.grid(row=0, column=1, sticky="ns")
        dxs.grid(row=1, column=0, sticky="ew")

        self._context_menu = tk.Menu(self, tearoff=False)
        self._context_menu.add_command(label="Copy Value", command=self.copy_value)
        self._context_menu.add_command(label="Copy Key", command=self.copy_key)
        self._context_menu.add_command(label="Copy Path", command=self.copy_path)
        self._context_menu.add_separator()
        self._context_menu.add_command(
            label="Copy as Python", command=lambda: self.copy_formatted("python")
        )
        self._context_menu.add_command(
            label="Copy as JSON", command=lambda: self.copy_formatted("json")
        )
        self._context_menu.add_separator()
        self._context_menu.add_command(label="Expand Subtree", command=self._expand_selected_subtree)
        self._context_menu.add_command(
            label="Collapse Subtree", command=self._collapse_selected_subtree
        )
        if self._on_append_card or self._on_copy_all:
            self._context_menu.add_separator()
            if self._on_append_card:
                self._context_menu.add_command(
                    label="Append Card → Timeline", command=self.append_selected_to_editor
                )
            if self._on_copy_all:
                self._context_menu.add_command(
                    label="Copy All → Timeline", command=self.send_all_to_editor
                )

        self._update_pager_controls()

    def apply_theme(self, theme: Theme) -> None:
        self._theme = theme
        self._ref_badge_lbl.configure(fg=theme["ref_badge_fg"], bg=theme["ref_badge_bg"])
        self._tree.tag_configure("odd", background=theme["surface_alt"])
        self._tree.tag_configure("even", background=theme["surface"])
        self._tree.tag_configure("type_dict", foreground=theme["text"])
        self._tree.tag_configure("type_list", foreground=theme["type_container"])
        self._tree.tag_configure("type_str", foreground=theme["type_str"])
        self._tree.tag_configure("type_num", foreground=theme["type_num"])
        self._tree.tag_configure("type_bool", foreground=theme["type_bool"])
        self._tree.tag_configure("type_none", foreground=theme["type_none"])
        self._detail_text.configure(
            bg=theme["detail_bg"],
            fg=theme["detail_fg"],
            selectbackground=theme["accent_soft"],
            selectforeground=theme["accent_text"],
        )
        self._context_menu.configure(
            bg=theme["menu_bg"],
            fg=theme["menu_fg"],
            activebackground=theme["menu_active_bg"],
            activeforeground=theme["menu_active_fg"],
        )

    def _notify_focus(self) -> None:
        if self._on_focus_cb:
            self._on_focus_cb(self)

    def _set_app_status(self, msg: str) -> None:
        if self._on_status_cb:
            self._on_status_cb(msg)

    def prompt_import(self) -> None:
        initial_dir = os.path.dirname(self._source_path) if self._source_path else os.getcwd()
        path = filedialog.askopenfilename(
            parent=self.winfo_toplevel(),
            title="Import Reference Dictionary",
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
                format_detected="python-list",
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

        if self._is_single_document and self._records:
            paths = discover_paths([self._records[0]]) if isinstance(self._records[0], dict) else []
        else:
            paths = discover_paths(self._records)
        self._discovered_paths = paths
        self._key_filter_combo.configure(values=[_ALL_KEYS] + paths)
        if self._key_filter_var.get() not in ([_ALL_KEYS] + paths):
            self._key_filter_var.set(_ALL_KEYS)
        self._sort_combo.configure(values=[_ORIGINAL_ORDER] + paths)
        if self._sort_field_var.get() not in ([_ORIGINAL_ORDER] + paths):
            self._sort_field_var.set(_ORIGINAL_ORDER)

        self._apply_filter_and_sort(reset_page=True)

    def _schedule_filter(self) -> None:
        if self._filter_after_id is not None:
            self.after_cancel(self._filter_after_id)
        self._filter_after_id = self.after(
            220, lambda: self._apply_filter_and_sort(reset_page=True)
        )

    def _clear_search(self) -> None:
        if self._filter_after_id is not None:
            self.after_cancel(self._filter_after_id)
            self._filter_after_id = None
        self._search_var.set("")
        self._key_filter_var.set(_ALL_KEYS)
        self._apply_filter_and_sort(reset_page=True)

    def _toggle_sort_dir(self) -> None:
        self._sort_desc = not self._sort_desc
        self._sort_dir_btn.configure(text="Desc ↓" if self._sort_desc else "Asc ↑")
        if self._sort_field_var.get() != _ORIGINAL_ORDER:
            self._apply_filter_and_sort(reset_page=True)

    def _apply_filter_and_sort(self, reset_page: bool = False) -> None:
        if self._filter_after_id is not None:
            self.after_cancel(self._filter_after_id)
            self._filter_after_id = None
        query = self._search_var.get().strip()
        key_filter = self._key_filter_var.get()
        if key_filter == _ALL_KEYS:
            key_filter = ""
        case_sensitive = self._case_sensitive_var.get()
        sort_field = self._sort_field_var.get()

        if self._is_single_document:
            self._filtered_indices = [0] if self._records else []
            self._page_index = 0
            self._render_single_document(query, case_sensitive)
            self._update_info(query)
            self._update_pager_controls()
            return

        if not query:
            indices = list(range(len(self._records)))
        else:
            indices = [
                i
                for i, rec in enumerate(self._records)
                if matches_query(rec, query, key_path=key_filter, case_sensitive=case_sensitive)
            ]
        if sort_field and sort_field != _ORIGINAL_ORDER:
            key_fn = make_sort_key(sort_field)
            indices.sort(key=lambda idx: key_fn(self._records[idx]), reverse=self._sort_desc)
        elif self._sort_desc:
            indices.reverse()

        self._filtered_indices = indices
        if reset_page:
            self._page_index = 0
        else:
            self._page_index = max(0, min(self._page_index, self._total_pages() - 1))

        self._render_page()
        self._update_info(query)
        self._update_pager_controls()

    def _page_size(self) -> int:
        try:
            return max(1, int(self._page_size_var.get()))
        except ValueError:
            return 500

    def _total_pages(self) -> int:
        if self._is_single_document or not self._filtered_indices:
            return 1
        return max(1, math.ceil(len(self._filtered_indices) / self._page_size()))

    def _go_to_page(self, page_index: int) -> None:
        if self._is_single_document:
            return
        total = self._total_pages()
        target = max(0, min(page_index, total - 1))
        if target != self._page_index:
            self._page_index = target
            self._render_page()
            self._update_pager_controls()
            self._update_info(self._search_var.get().strip())

    def _jump_to_entered_page(self) -> None:
        try:
            page_num = int(self._page_entry_var.get().strip())
        except ValueError:
            self._page_entry_var.set(str(self._page_index + 1))
            return
        self._go_to_page(page_num - 1)

    def _on_page_size_change(self) -> None:
        self._page_index = 0
        if not self._is_single_document:
            self._render_page()
            self._update_pager_controls()
            self._update_info(self._search_var.get().strip())

    def _update_pager_controls(self) -> None:
        total = self._total_pages()
        cur = self._page_index + 1
        self._page_entry_var.set(str(cur))
        self._page_total_var.set(f"/ {total:,}")
        multi = not self._is_single_document and total > 1
        self._first_btn.configure(state=tk.NORMAL if (multi and cur > 1) else tk.DISABLED)
        self._prev_btn.configure(state=tk.NORMAL if (multi and cur > 1) else tk.DISABLED)
        self._next_btn.configure(state=tk.NORMAL if (multi and cur < total) else tk.DISABLED)
        self._last_btn.configure(state=tk.NORMAL if (multi and cur < total) else tk.DISABLED)
        self._page_entry.configure(state=tk.NORMAL if multi else tk.DISABLED)

    def _update_info(self, query: str) -> None:
        parts = []
        if self._source_name:
            parts.append(self._source_name)
        if self._is_single_document:
            parts.append("1 doc")
        elif query:
            parts.append(f"{len(self._filtered_indices):,}/{len(self._records):,}")
            self._match_var.set(f"{len(self._filtered_indices):,} match(es)")
        else:
            parts.append(f"{len(self._records):,} recs")
            self._match_var.set("")
        if self._parse_errors:
            parts.append(f"⚠ {len(self._parse_errors)}")
        self._info_var.set(" · ".join(parts) if parts else "Empty")

    def _clear_tree(self) -> None:
        self._tree.delete(*self._tree.get_children())
        self._nodes.clear()
        self._selected_meta = None
        self._refresh_detail()

    def _tag_for_value(self, value: Any, row_idx: int) -> Tuple[str, str]:
        stripe = "even" if row_idx % 2 == 0 else "odd"
        if value is None:
            return (stripe, "type_none")
        if isinstance(value, bool):
            return (stripe, "type_bool")
        if isinstance(value, (int, float)):
            return (stripe, "type_num")
        if isinstance(value, str):
            return (stripe, "type_str")
        if isinstance(value, dict):
            return (stripe, "type_dict")
        return (stripe, "type_list")

    def _insert_node(
        self,
        parent_id: str,
        key_label: str,
        path: str,
        value: Any,
        row_idx: int,
        is_record_root: bool = False,
    ) -> str:
        item_id = self._tree.insert(
            parent_id,
            tk.END,
            text=key_label,
            values=(type_name(value), summarize_value(value)),
            tags=self._tag_for_value(value, row_idx),
            open=False,
        )
        expandable = is_expandable(value)
        self._nodes[item_id] = _NodeMeta(
            key_label=key_label,
            path=path,
            value=value,
            loaded=not expandable,
            is_record_root=is_record_root,
        )
        if expandable:
            self._tree.insert(item_id, tk.END, text="Loading...", tags=(_PLACEHOLDER_TAG,))
        return item_id

    def _render_single_document(self, query: str = "", case_sensitive: bool = False) -> None:
        self._clear_tree()
        if not self._records:
            return
        doc = self._records[0]
        matched = 0
        if is_expandable(doc):
            for idx, (label, val) in enumerate(iter_children(doc)):
                if query:
                    needle = query if case_sensitive else query.lower()
                    lbl_cmp = label if case_sensitive else label.lower()
                    if needle not in lbl_cmp and not matches_query(
                        val, query, case_sensitive=case_sensitive
                    ):
                        continue
                self._insert_node("", label, format_path_segment("", label), val, idx, True)
                matched += 1
        else:
            self._insert_node("", "root", "root", doc, 0, True)
            matched = 1
        self._match_var.set(f"{matched:,} item(s)" if query else "")
        children = self._tree.get_children()
        if children:
            self._tree.selection_set(children[0])
            self._tree.focus(children[0])

    def _render_page(self) -> None:
        self._clear_tree()
        if not self._filtered_indices:
            return
        ps = self._page_size()
        start = self._page_index * ps
        end = min(start + ps, len(self._filtered_indices))
        for row_idx, orig_idx in enumerate(self._filtered_indices[start:end]):
            rec = self._records[orig_idx]
            label = f"[{orig_idx}]"
            self._insert_node("", label, label, rec, row_idx, True)
        children = self._tree.get_children()
        if children:
            self._tree.selection_set(children[0])
            self._tree.focus(children[0])

    def _ensure_children_loaded(self, item_id: str) -> None:
        meta = self._nodes.get(item_id)
        if not meta or meta.loaded:
            return
        for child_id in self._tree.get_children(item_id):
            if _PLACEHOLDER_TAG in self._tree.item(child_id, "tags"):
                self._tree.delete(child_id)
        for row_idx, (label, val) in enumerate(iter_children(meta.value)):
            self._insert_node(
                item_id, label, format_path_segment(meta.path, label), val, row_idx
            )
        meta.loaded = True

    def _on_tree_open(self, _event: tk.Event) -> None:
        item_id = self._tree.focus()
        if item_id:
            self._ensure_children_loaded(item_id)

    def _on_tree_select(self, _event: tk.Event) -> None:
        sel = self._tree.selection()
        self._selected_meta = self._nodes.get(sel[0]) if sel else None
        self._refresh_detail()

    def _refresh_detail(self) -> None:
        meta = self._selected_meta
        if not meta:
            self._path_var.set("")
            self._meta_var.set("No selection (read-only)")
            self._detail_text.configure(state=tk.NORMAL)
            self._detail_text.delete("1.0", tk.END)
            self._detail_text.configure(state=tk.DISABLED)
            return
        val = meta.value
        tname = type_name(val)
        if isinstance(val, (dict, list, tuple, set, frozenset, str)):
            self._meta_var.set(f"Type: {tname}  |  Length: {len(val):,}")
        else:
            self._meta_var.set(f"Type: {tname}")
        self._path_var.set(meta.path)
        self._detail_text.configure(state=tk.NORMAL)
        self._detail_text.delete("1.0", tk.END)
        self._detail_text.insert("1.0", format_value(val, mode=self._detail_mode_var.get()))
        self._detail_text.configure(state=tk.DISABLED)

    def _expand_all_capped(self) -> None:
        count = 0
        stack = list(reversed(self._tree.get_children("")))
        while stack and count < _MAX_EXPAND_NODES:
            item_id = stack.pop()
            meta = self._nodes.get(item_id)
            if not meta or not is_expandable(meta.value):
                continue
            self._ensure_children_loaded(item_id)
            self._tree.item(item_id, open=True)
            count += 1
            for child in reversed(self._tree.get_children(item_id)):
                stack.append(child)

    def _collapse_all(self) -> None:
        def _close(parent: str) -> None:
            for item_id in self._tree.get_children(parent):
                if self._tree.item(item_id, "open"):
                    self._tree.item(item_id, open=False)
                _close(item_id)

        _close("")

    def _expand_selected_subtree(self) -> None:
        sel = self._tree.selection()
        if not sel:
            return
        count = 0
        stack = [sel[0]]
        while stack and count < _MAX_EXPAND_NODES:
            item_id = stack.pop()
            meta = self._nodes.get(item_id)
            if not meta or not is_expandable(meta.value):
                continue
            self._ensure_children_loaded(item_id)
            self._tree.item(item_id, open=True)
            count += 1
            for child in reversed(self._tree.get_children(item_id)):
                stack.append(child)

    def _collapse_selected_subtree(self) -> None:
        sel = self._tree.selection()
        if not sel:
            return

        def _close(item_id: str) -> None:
            self._tree.item(item_id, open=False)
            for child in self._tree.get_children(item_id):
                _close(child)

        _close(sel[0])

    def _on_right_click(self, event: tk.Event) -> None:
        self._notify_focus()
        row_id = self._tree.identify_row(event.y)
        if row_id:
            self._tree.selection_set(row_id)
            self._tree.focus(row_id)
            self._context_menu.tk_popup(event.x_root, event.y_root)

    def _copy_to_clipboard(self, text: str) -> None:
        top = self.winfo_toplevel()
        top.clipboard_clear()
        top.clipboard_append(text)
        top.update_idletasks()

    def copy_key(self) -> None:
        if self._selected_meta:
            self._copy_to_clipboard(self._selected_meta.key_label)

    def copy_path(self) -> None:
        if self._selected_meta:
            self._copy_to_clipboard(self._selected_meta.path)

    def copy_value(self) -> None:
        if self._selected_meta:
            val = self._selected_meta.value
            self._copy_to_clipboard(val if isinstance(val, str) else repr(val))

    def copy_formatted(self, mode: str) -> None:
        if self._selected_meta:
            self._copy_to_clipboard(format_value(self._selected_meta.value, mode=mode))

    def focus_search(self) -> None:
        self._search_entry.focus_set()
        self._search_entry.selection_range(0, tk.END)

    def set_wrap(self, enabled: bool) -> None:
        self._detail_text.configure(wrap=tk.WORD if enabled else tk.NONE)

    def send_all_to_editor(self) -> None:
        if not self._on_copy_all or not self._records:
            return
        payload = self._records[0] if self._is_single_document else self._records
        self._on_copy_all(copy.deepcopy(payload), self._is_single_document, self._source_name)

    def append_selected_to_editor(self) -> None:
        if not self._on_append_card or not self._selected_meta:
            return
        val = copy.deepcopy(self._selected_meta.value)
        if not isinstance(val, dict):
            val = {"timestamp": datetime.now().isoformat(), "value": val}
        self._on_append_card(val, self._selected_meta.path)

    def show_parse_warnings(self) -> None:
        if not self._parse_errors:
            messagebox.showinfo(
                "Parse Warnings", "No parse warnings in Reference.", parent=self.winfo_toplevel()
            )
            return
        win = tk.Toplevel(self.winfo_toplevel())
        win.title(f"Reference — Parse Warnings ({len(self._parse_errors)})")
        win.geometry("660x340")
        txt = tk.Text(win, wrap=tk.NONE, font=self._mono_font)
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


# ----------------------------------------------------------------------
# Right Pane imported from timeline_pane.py (grouped, animated cards)
try:
    from .timeline_pane import TimelineEditorPane
except ImportError:
    from timeline_pane import TimelineEditorPane  # type: ignore[no-redef]


# Backward-compatible alias
EditorPane = TimelineEditorPane


class DictViewerApp:
    """Dual-pane tkinter/ttk viewer: Reference (left) + Draggable Timeline Editor (right)."""

    def __init__(
        self,
        root: tk.Tk,
        initial_path: Optional[str] = None,
        initial_data: Any = None,
        editor_path: Optional[str] = None,
        title: str = "Dict Viewer",
        theme: str = "light",
    ) -> None:
        self.root = root
        self.base_title = title
        self.root.title(title)
        self.root.geometry("1400x820")
        self.root.minsize(960, 580)

        self._theme_name = theme if theme in ("light", "dark") else "light"
        self._theme: Theme = get_theme(self._theme_name)
        self._theme_var = tk.StringVar(value=self._theme_name)
        self._theme_btn_var = tk.StringVar()
        self._wrap_var = tk.BooleanVar(value=True)
        self._status_var = tk.StringVar(
            value="Left: Read-only Reference  |  Right: Draggable Timeline of flattened dict cards."
        )

        self._configure_style()
        self._build_ui()
        self._active_pane: Any = self.ref_pane
        self._build_menu()
        self._bind_shortcuts()
        self.set_theme(self._theme_name)

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        if initial_data is not None:
            self.ref_pane.load_data(initial_data, source_name=title)
        elif initial_path:
            self.ref_pane.open_file(initial_path)

        if editor_path:
            self.editor_pane.open_file(editor_path)

    def _configure_style(self) -> None:
        self._style = ttk.Style(self.root)
        if "clam" in self._style.theme_names():
            self._style.theme_use("clam")
        self._ui_font, self._ui_font_bold, self._mono_font, self._mono_bold_font = _detect_fonts()
        self._apply_ttk_theme(self._theme)

    def _apply_ttk_theme(self, th: Theme) -> None:
        style = self._style
        self.root.configure(bg=th["bg"])
        style.configure(".", font=self._ui_font, background=th["bg"], foreground=th["text"])
        style.configure("TFrame", background=th["bg"])
        style.configure("Surface.TFrame", background=th["surface"])
        style.configure("Surface.TLabel", background=th["surface"], foreground=th["text"])
        style.configure("RefHeader.TFrame", background=th["ref_header_bg"])
        style.configure("EditHeader.TFrame", background=th["edit_header_bg"])
        style.configure(
            "RefTitle.TLabel",
            background=th["ref_header_bg"],
            foreground=th["ref_header_fg"],
            font=self._ui_font_bold,
        )
        style.configure(
            "EditTitle.TLabel",
            background=th["edit_header_bg"],
            foreground=th["edit_header_fg"],
            font=self._ui_font_bold,
        )
        style.configure("TLabel", background=th["bg"], foreground=th["text"])
        style.configure("Muted.TLabel", background=th["bg"], foreground=th["text_muted"])
        style.configure(
            "Path.TLabel",
            background=th["surface"],
            foreground=th["path_fg"],
            font=self._mono_font,
        )
        style.configure(
            "Meta.TLabel", background=th["surface"], foreground=th["text_secondary"]
        )
        style.configure("TButton", background=th["button_bg"], foreground=th["text"], padding=(8, 3))
        style.map(
            "TButton",
            background=[("active", th["button_active"]), ("disabled", th["bg"])],
            foreground=[("disabled", th["text_muted"])],
        )
        style.configure(
            "Small.TButton", background=th["button_bg"], foreground=th["text"], padding=(6, 2)
        )
        style.map(
            "Small.TButton",
            background=[("active", th["button_active"]), ("disabled", th["bg"])],
            foreground=[("disabled", th["text_muted"])],
        )
        style.configure(
            "Accent.TButton",
            padding=(10, 2),
            foreground="#ffffff",
            background=th["accent"],
        )
        style.map(
            "Accent.TButton",
            background=[("active", th["accent_hover"]), ("disabled", th["border"])],
            foreground=[("disabled", th["text_muted"])],
        )
        style.configure(
            "TEntry",
            fieldbackground=th["input_bg"],
            foreground=th["input_fg"],
            insertcolor=th["input_insert"],
            bordercolor=th["border"],
            lightcolor=th["border"],
            darkcolor=th["border"],
        )
        style.map(
            "TEntry",
            fieldbackground=[("disabled", th["surface_alt"])],
            foreground=[("disabled", th["text_muted"])],
        )
        style.configure(
            "TCombobox",
            fieldbackground=th["input_bg"],
            background=th["button_bg"],
            foreground=th["input_fg"],
            arrowcolor=th["text_secondary"],
            bordercolor=th["border"],
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", th["input_bg"]), ("disabled", th["surface_alt"])],
            foreground=[("readonly", th["input_fg"]), ("disabled", th["text_muted"])],
            selectbackground=[("readonly", th["accent_soft"])],
            selectforeground=[("readonly", th["accent_text"])],
        )
        style.configure("TCheckbutton", background=th["bg"], foreground=th["text"])
        style.map("TCheckbutton", background=[("active", th["bg"])])
        style.configure("TRadiobutton", background=th["surface"], foreground=th["text"])
        style.map("TRadiobutton", background=[("active", th["surface"])])
        style.configure("TSeparator", background=th["divider"])
        style.configure("Status.TFrame", background=th["status_bg"])
        style.configure("Status.TLabel", background=th["status_bg"], foreground=th["status_fg"])
        style.configure(
            "Treeview",
            background=th["surface"],
            fieldbackground=th["surface"],
            foreground=th["text"],
            rowheight=22,
            borderwidth=0,
            font=self._mono_font,
        )
        style.configure(
            "Treeview.Heading",
            background=th["heading_bg"],
            foreground=th["text"],
            font=self._ui_font_bold,
            borderwidth=1,
            relief="flat",
        )
        style.map(
            "Treeview",
            background=[("selected", th["accent_soft"])],
            foreground=[("selected", th["accent_text"])],
        )
        style.map("Treeview.Heading", background=[("active", th["heading_active"])])
        style.configure("TPanedwindow", background=th["border"])
        style.configure("TProgressbar", troughcolor=th["trough"], background=th["accent"])
        style.configure(
            "TScrollbar",
            background=th["button_bg"],
            troughcolor=th["trough"],
            bordercolor=th["trough"],
            arrowcolor=th["text_secondary"],
        )
        style.map("TScrollbar", background=[("active", th["button_active"])])

        # Combobox popdown listbox colors
        self.root.option_add("*TCombobox*Listbox.background", th["input_bg"])
        self.root.option_add("*TCombobox*Listbox.foreground", th["input_fg"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", th["accent_soft"])
        self.root.option_add("*TCombobox*Listbox.selectForeground", th["accent_text"])

    def _build_ui(self) -> None:
        self._main_paned = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        self._main_paned.pack(fill=tk.BOTH, expand=True, padx=4, pady=(4, 2))

        self.ref_pane = ReferencePane(
            self._main_paned,
            mono_font=self._mono_font,
            on_copy_all=self._copy_ref_to_editor,
            on_append_card=self._append_card_to_editor,
            on_focus_cb=self._set_active_pane,
            on_status_cb=self._set_status,
        )
        self.editor_pane = TimelineEditorPane(
            self._main_paned,
            mono_font=self._mono_font,
            mono_bold_font=self._mono_bold_font,
            ui_font=self._ui_font,
            ui_bold_font=self._ui_font_bold,
            theme=self._theme,
            on_focus_cb=self._set_active_pane,
            on_status_cb=self._set_status,
        )

        self._main_paned.add(self.ref_pane, weight=1)
        self._main_paned.add(self.editor_pane, weight=1)

        status_bar = ttk.Frame(self.root, style="Status.TFrame", padding=(10, 4))
        status_bar.pack(fill=tk.X, side=tk.BOTTOM)
        ttk.Label(status_bar, textvariable=self._status_var, style="Status.TLabel").pack(
            side=tk.LEFT, fill=tk.X, expand=True
        )
        self._theme_toggle_btn = ttk.Button(
            status_bar,
            textvariable=self._theme_btn_var,
            style="Small.TButton",
            command=self.toggle_theme,
        )
        self._theme_toggle_btn.pack(side=tk.RIGHT, padx=(8, 0))

    def _build_menu(self) -> None:
        menubar = tk.Menu(self.root)

        file_menu = tk.Menu(menubar, tearoff=False)
        file_menu.add_command(
            label="Import Reference...",
            accelerator="Ctrl+Shift+O",
            command=self.ref_pane.prompt_import,
        )
        file_menu.add_command(
            label="Import Timeline...",
            accelerator="Ctrl+O",
            command=self.editor_pane.prompt_import,
        )
        file_menu.add_separator()
        file_menu.add_command(label="New Timeline", command=self.editor_pane.new_timeline)
        file_menu.add_command(
            label="Save Timeline", accelerator="Ctrl+S", command=self.editor_pane.save
        )
        file_menu.add_command(
            label="Save Timeline As...",
            accelerator="Ctrl+Shift+S",
            command=self.editor_pane.save_as,
        )
        file_menu.add_separator()
        file_menu.add_command(label="Reload Reference", command=self.ref_pane.reload_current)
        file_menu.add_command(label="Reload Timeline", command=self.editor_pane.reload_current)
        file_menu.add_separator()
        file_menu.add_command(
            label="Reference Parse Warnings...", command=self.ref_pane.show_parse_warnings
        )
        file_menu.add_command(
            label="Timeline Parse Warnings...", command=self.editor_pane.show_parse_warnings
        )
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self._on_close)
        menubar.add_cascade(label="File", menu=file_menu)

        edit_menu = tk.Menu(menubar, tearoff=False)
        edit_menu.add_command(label="Copy Value", command=lambda: self._active_pane.copy_value())
        edit_menu.add_command(label="Copy Key", command=lambda: self._active_pane.copy_key())
        edit_menu.add_command(label="Copy Path", command=lambda: self._active_pane.copy_path())
        edit_menu.add_separator()
        edit_menu.add_command(label="Apply Field Edit", command=self.editor_pane.apply_edit)
        edit_menu.add_command(label="Add Card to Timeline", command=self.editor_pane.add_card)
        edit_menu.add_command(label="Add Field to Card", command=self.editor_pane.add_field)
        edit_menu.add_command(label="Delete Selected Field", command=self.editor_pane.delete_field)
        edit_menu.add_command(label="Sort Timeline by Timestamp", command=self.editor_pane.sort_by_timestamp)
        edit_menu.add_separator()
        edit_menu.add_command(
            label="Find in Active Pane",
            accelerator="Ctrl+F",
            command=lambda: self._active_pane.focus_search(),
        )
        menubar.add_cascade(label="Edit", menu=edit_menu)

        view_menu = tk.Menu(menubar, tearoff=False)
        view_menu.add_command(label="Expand All (Reference)", command=self.ref_pane._expand_all_capped)
        view_menu.add_command(label="Collapse All (Reference)", command=self.ref_pane._collapse_all)
        view_menu.add_separator()
        view_menu.add_radiobutton(
            label="Light Theme",
            variable=self._theme_var,
            value="light",
            command=lambda: self.set_theme("light"),
        )
        view_menu.add_radiobutton(
            label="Dark Theme",
            variable=self._theme_var,
            value="dark",
            command=lambda: self.set_theme("dark"),
        )
        view_menu.add_command(
            label="Toggle Theme", accelerator="Ctrl+T", command=self.toggle_theme
        )
        view_menu.add_separator()
        view_menu.add_checkbutton(
            label="Word Wrap Detail / Editor", variable=self._wrap_var, command=self._apply_wrap
        )
        menubar.add_cascade(label="View", menu=view_menu)

        self._menus = (menubar, file_menu, edit_menu, view_menu)
        self.root.config(menu=menubar)

    def _bind_shortcuts(self) -> None:
        self.root.bind("<Control-o>", lambda _e: self.editor_pane.prompt_import())
        self.root.bind("<Control-O>", lambda _e: self.ref_pane.prompt_import())
        self.root.bind("<Control-s>", lambda _e: self.editor_pane.save())
        self.root.bind("<Control-S>", lambda _e: self.editor_pane.save_as())
        self.root.bind("<Control-f>", lambda _e: self._active_pane.focus_search())
        self.root.bind("<Control-F>", lambda _e: self._active_pane.focus_search())
        self.root.bind("<Control-t>", lambda _e: self.toggle_theme())
        self.root.bind("<Control-T>", lambda _e: self.toggle_theme())

    def set_theme(self, theme_name: str) -> None:
        name = "dark" if theme_name == "dark" else "light"
        self._theme_name = name
        self._theme = get_theme(name)
        self._theme_var.set(name)
        self._theme_btn_var.set("☀ Light" if name == "dark" else "🌙 Dark")
        self._apply_ttk_theme(self._theme)
        self.ref_pane.apply_theme(self._theme)
        self.editor_pane.apply_theme(self._theme)
        for m in self._menus:
            try:
                m.configure(
                    bg=self._theme["menu_bg"],
                    fg=self._theme["menu_fg"],
                    activebackground=self._theme["menu_active_bg"],
                    activeforeground=self._theme["menu_active_fg"],
                )
            except tk.TclError:
                pass
        self._set_status(f"Switched to {name.title()} theme.")

    def toggle_theme(self) -> None:
        self.set_theme("light" if self._theme_name == "dark" else "dark")

    def _set_active_pane(self, pane: Any) -> None:
        self._active_pane = pane

    def _set_status(self, message: str) -> None:
        self._status_var.set(message)

    def _apply_wrap(self) -> None:
        enabled = self._wrap_var.get()
        self.ref_pane.set_wrap(enabled)
        self.editor_pane.set_wrap(enabled)

    def _copy_ref_to_editor(self, data: Any, is_single_document: bool, source_name: str) -> None:
        self.editor_pane.load_copied_data(data, is_single_document, source_name)

    def _append_card_to_editor(self, card_dict: Dict[str, Any], source_label: str) -> None:
        self.editor_pane.append_card(card_dict, source_label)

    def _on_close(self) -> None:
        if self.editor_pane.is_dirty:
            answer = messagebox.askyesnocancel(
                "Unsaved changes",
                "The Timeline Editor has unsaved changes.\nSave before closing?",
                parent=self.root,
            )
            if answer is None:
                return
            if answer is True and not self.editor_pane.save():
                return
        self.root.destroy()


def _enable_dpi_awareness() -> None:
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass


def view_dict(data: Any, title: str = "Dict Viewer", theme: str = "light") -> None:
    """Open the dual-pane viewer with data loaded in the read-only Reference pane."""
    _enable_dpi_awareness()
    root = tk.Tk()
    DictViewerApp(root, initial_data=data, title=title, theme=theme)
    root.mainloop()


def main(argv: Optional[List[str]] = None) -> int:
    _enable_dpi_awareness()
    args = list(sys.argv[1:] if argv is None else argv)
    theme = "light"
    if "--dark" in args:
        theme = "dark"
        args.remove("--dark")
    elif "--light" in args:
        theme = "light"
        args.remove("--light")
    ref_path = args[0] if len(args) >= 1 else None
    edit_path = args[1] if len(args) >= 2 else None
    root = tk.Tk()
    DictViewerApp(root, initial_path=ref_path, editor_path=edit_path, theme=theme)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
