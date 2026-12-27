"""Pure-Python tkinter / ttk dual-pane dictionary viewer & editor.

Left pane:  Read-only reference viewer with its own Import button.
Right pane: Editable dictionary pane with inline editing, add/delete, and Save/Save As.
"""

from __future__ import annotations

import copy
import json
import math
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    from .data_loader import (
        LoadResult,
        discover_paths,
        format_path_segment,
        format_value,
        is_expandable,
        iter_children,
        load_file,
        make_sort_key,
        matches_query,
        parse_editor_value,
        save_file,
        summarize_value,
        type_name,
    )
except ImportError:
    from data_loader import (  # type: ignore[no-redef]
        LoadResult,
        discover_paths,
        format_path_segment,
        format_value,
        is_expandable,
        iter_children,
        load_file,
        make_sort_key,
        matches_query,
        parse_editor_value,
        save_file,
        summarize_value,
        type_name,
    )


_PLACEHOLDER_TAG = "__placeholder__"
_MAX_EXPAND_NODES = 1500
_PAGE_SIZES = ("100", "250", "500", "1000", "5000")
_ORIGINAL_ORDER = "<original order>"
_ALL_KEYS = "<all keys>"
_VALUE_TYPES = ("auto", "str", "int", "float", "bool", "None", "dict", "list", "tuple", "json")


def _detect_fonts() -> Tuple[Tuple[str, ...], Tuple[str, ...], Tuple[str, ...], Tuple[str, ...]]:
    if sys.platform == "darwin":
        return (
            ("SF Pro Text", 12),
            ("SF Pro Text", 12, "bold"),
            ("SF Pro Text", 11),
            ("Menlo", 11),
        )
    if sys.platform.startswith("linux"):
        return (
            ("DejaVu Sans", 9),
            ("DejaVu Sans", 9, "bold"),
            ("DejaVu Sans", 8),
            ("DejaVu Sans Mono", 10),
        )
    return (
        ("Segoe UI", 9),
        ("Segoe UI", 9, "bold"),
        ("Segoe UI", 8),
        ("Consolas", 10),
    )


class _NodeMeta:
    __slots__ = (
        "key_label",
        "path",
        "value",
        "loaded",
        "is_record_root",
        "parent_container",
        "entry_key",
        "parent_item_id",
    )

    def __init__(
        self,
        key_label: str,
        path: str,
        value: Any,
        loaded: bool = False,
        is_record_root: bool = False,
        parent_container: Any = None,
        entry_key: Any = None,
        parent_item_id: str = "",
    ) -> None:
        self.key_label = key_label
        self.path = path
        self.value = value
        self.loaded = loaded
        self.is_record_root = is_record_root
        self.parent_container = parent_container
        self.entry_key = entry_key
        self.parent_item_id = parent_item_id


class _AddEntryDialog(tk.Toplevel):
    """Modal dialog for adding a dict key/value, list item, or top-level record."""

    def __init__(
        self,
        parent: tk.Widget,
        title: str,
        need_key: bool,
        mono_font: Tuple[str, ...],
        prompt_text: str = "",
    ) -> None:
        super().__init__(parent)
        self.title(title)
        self.resizable(True, True)
        self.transient(parent.winfo_toplevel())
        self.grab_set()

        self.result: Optional[Tuple[Optional[str], Any]] = None
        self._need_key = need_key

        frame = ttk.Frame(self, padding=12)
        frame.pack(fill=tk.BOTH, expand=True)

        if prompt_text:
            ttk.Label(frame, text=prompt_text, style="Muted.TLabel").pack(anchor=tk.W, pady=(0, 6))

        if need_key:
            key_row = ttk.Frame(frame)
            key_row.pack(fill=tk.X, pady=(0, 6))
            ttk.Label(key_row, text="Key:", width=6).pack(side=tk.LEFT)
            self._key_var = tk.StringVar()
            self._key_entry = ttk.Entry(key_row, textvariable=self._key_var, font=mono_font)
            self._key_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        else:
            self._key_var = None
            self._key_entry = None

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
        self._val_text = tk.Text(frame, height=6, width=48, font=mono_font, wrap=tk.WORD)
        self._val_text.pack(fill=tk.BOTH, expand=True)
        self._val_text.insert("1.0", "{}" if not need_key else "''")

        self._err_var = tk.StringVar()
        ttk.Label(frame, textvariable=self._err_var, foreground="#b91c1c").pack(
            anchor=tk.W, pady=(4, 6)
        )

        btn_row = ttk.Frame(frame)
        btn_row.pack(fill=tk.X)
        ttk.Button(btn_row, text="Cancel", command=self.destroy).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(btn_row, text="Add", command=self._on_ok).pack(side=tk.RIGHT)

        self.bind("<Escape>", lambda _e: self.destroy())
        self._val_text.bind("<Control-Return>", lambda _e: self._on_ok())
        if self._key_entry is not None:
            self._key_entry.focus_set()
        else:
            self._val_text.focus_set()

        self.geometry("460x300")
        self.wait_visibility()
        self.update_idletasks()

    def _on_ok(self) -> None:
        key: Optional[str] = None
        if self._need_key and self._key_var is not None:
            key = self._key_var.get()
            if key == "":
                self._err_var.set("Key cannot be empty.")
                return

        raw = self._val_text.get("1.0", "end-1c")
        try:
            val = parse_editor_value(raw, self._type_var.get())
        except ValueError as exc:
            self._err_var.set(str(exc))
            return

        self.result = (key, val)
        self.destroy()


class DictPane(ttk.Frame):
    """Reusable dictionary viewer pane with async loading, filter, sort, paging, and lazy tree."""

    def __init__(
        self,
        parent: tk.Widget,
        pane_title: str,
        mono_font: Tuple[str, ...],
        read_only: bool,
        on_focus_cb: Optional[Callable[["DictPane"], None]] = None,
        on_status_cb: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(parent)
        self.pane_title = pane_title
        self._mono_font = mono_font
        self.read_only = read_only
        self._on_focus_cb = on_focus_cb
        self._on_status_cb = on_status_cb

        # Data state
        self._records: List[Any] = []
        self._filtered_indices: List[int] = []
        self._is_single_document: bool = False
        self._source_name: str = ""
        self._source_path: Optional[str] = None
        self._format_detected: str = ""
        self._parse_errors: List[Any] = []
        self._discovered_paths: List[str] = []

        # Tree item metadata
        self._nodes: Dict[str, _NodeMeta] = {}
        self._selected_meta: Optional[_NodeMeta] = None
        self._selected_item_id: Optional[str] = None

        # View state
        self._page_size_var = tk.StringVar(value="500")
        self._page_index = 0
        self._page_entry_var = tk.StringVar(value="1")
        self._page_total_var = tk.StringVar(value="/ 1")
        self._search_var = tk.StringVar()
        self._key_filter_var = tk.StringVar(value=_ALL_KEYS)
        self._case_sensitive_var = tk.BooleanVar(value=False)
        self._sort_field_var = tk.StringVar(value=_ORIGINAL_ORDER)
        self._sort_desc = False
        self._match_var = tk.StringVar(value="")
        self._info_var = tk.StringVar(value="No file loaded")
        self._path_var = tk.StringVar(value="")
        self._meta_var = tk.StringVar(value="No selection")
        self._wrap_enabled = True

        # Async load state
        self._load_queue: "queue.Queue[Tuple[str, Any]]" = queue.Queue()
        self._loading = False
        self._load_token = 0
        self._last_parse_ms: Optional[float] = None
        self._filter_after_id: Optional[str] = None

        self._build_pane_ui()
        self.after(40, self._poll_load_queue)

    def _build_pane_ui(self) -> None:
        # Pane Header
        header_style = "RefHeader.TFrame" if self.read_only else "EditHeader.TFrame"
        lbl_style = "RefTitle.TLabel" if self.read_only else "EditTitle.TLabel"
        self._header = ttk.Frame(self, style=header_style, padding=(8, 6))
        self._header.pack(fill=tk.X)

        self._title_label = ttk.Label(self._header, text=self.pane_title, style=lbl_style)
        self._title_label.pack(side=tk.LEFT)

        self._header_badge_var = tk.StringVar(value="READ-ONLY" if self.read_only else "EDITABLE")
        badge_fg = "#475569" if self.read_only else "#1d4ed8"
        badge_bg = "#e2e8f0" if self.read_only else "#dbeafe"
        tk.Label(
            self._header,
            textvariable=self._header_badge_var,
            fg=badge_fg,
            bg=badge_bg,
            font=("Segoe UI", 7, "bold") if sys.platform == "win32" else None,
            padx=6,
            pady=1,
        ).pack(side=tk.LEFT, padx=(6, 0))

        self._header_actions = ttk.Frame(self._header, style=header_style)
        self._header_actions.pack(side=tk.RIGHT)
        self._build_header_buttons(self._header_actions)

        # Compact toolbar: Search + Filter + Sort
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

        # Vertical PanedWindow: Tree on top, Inspector/Editor on bottom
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
        self._tree.column("#0", width=180, minwidth=95, stretch=False)
        self._tree.column("type", width=66, minwidth=50, stretch=False)
        self._tree.column("value", width=260, minwidth=120, stretch=True)

        y_scroll = ttk.Scrollbar(tree_wrap, orient=tk.VERTICAL, command=self._tree.yview)
        x_scroll = ttk.Scrollbar(tree_wrap, orient=tk.HORIZONTAL, command=self._tree.xview)
        self._tree.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)

        tree_wrap.rowconfigure(0, weight=1)
        tree_wrap.columnconfigure(0, weight=1)
        self._tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")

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

        # Pagination bar (placed directly below the tree container inside bottom chrome)
        self._pager = ttk.Frame(self, padding=(6, 2))
        self._pager.pack(fill=tk.X)

        self._first_btn = ttk.Button(
            self._pager, text="«", width=2, style="Small.TButton", command=lambda: self._go_to_page(0)
        )
        self._first_btn.pack(side=tk.LEFT, padx=(0, 1))
        self._prev_btn = ttk.Button(
            self._pager,
            text="‹",
            width=2,
            style="Small.TButton",
            command=lambda: self._go_to_page(self._page_index - 1),
        )
        self._prev_btn.pack(side=tk.LEFT, padx=(0, 4))

        ttk.Label(self._pager, text="Page").pack(side=tk.LEFT)
        self._page_entry = ttk.Entry(
            self._pager, textvariable=self._page_entry_var, width=5, justify=tk.RIGHT
        )
        self._page_entry.pack(side=tk.LEFT, padx=3)
        self._page_entry.bind("<Return>", lambda _e: self._jump_to_entered_page())
        ttk.Label(self._pager, textvariable=self._page_total_var).pack(side=tk.LEFT, padx=(0, 4))

        self._next_btn = ttk.Button(
            self._pager,
            text="›",
            width=2,
            style="Small.TButton",
            command=lambda: self._go_to_page(self._page_index + 1),
        )
        self._next_btn.pack(side=tk.LEFT, padx=(0, 1))
        self._last_btn = ttk.Button(
            self._pager,
            text="»",
            width=2,
            style="Small.TButton",
            command=lambda: self._go_to_page(self._total_pages() - 1),
        )
        self._last_btn.pack(side=tk.LEFT, padx=(0, 8))

        page_size_combo = ttk.Combobox(
            self._pager,
            textvariable=self._page_size_var,
            values=_PAGE_SIZES,
            state="readonly",
            width=5,
        )
        page_size_combo.pack(side=tk.LEFT)
        page_size_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_page_size_change())
        ttk.Label(self._pager, text="/pg", style="Muted.TLabel").pack(side=tk.LEFT, padx=(2, 0))

        self._progress = ttk.Progressbar(self._pager, mode="determinate", length=90, maximum=100)
        ttk.Label(self._pager, textvariable=self._info_var, style="Muted.TLabel").pack(
            side=tk.RIGHT, padx=(6, 0)
        )

        # Bottom detail/editor slot added inside self._vpaned
        bottom_panel = ttk.Frame(self._vpaned, style="Surface.TFrame")
        self._vpaned.add(bottom_panel, weight=2)
        self._build_bottom_panel(bottom_panel)

        # Context menu
        self._context_menu = tk.Menu(self, tearoff=False)
        self._build_context_menu(self._context_menu)

        self._update_pager_controls()

    def _build_header_buttons(self, container: ttk.Frame) -> None:
        raise NotImplementedError

    def _build_bottom_panel(self, container: ttk.Frame) -> None:
        raise NotImplementedError

    def _build_context_menu(self, menu: tk.Menu) -> None:
        menu.add_command(label="Copy Value", command=self.copy_value)
        menu.add_command(label="Copy Key", command=self.copy_key)
        menu.add_command(label="Copy Path", command=self.copy_path)
        menu.add_separator()
        menu.add_command(label="Copy as Python", command=lambda: self.copy_formatted("python"))
        menu.add_command(label="Copy as JSON", command=lambda: self.copy_formatted("json"))
        menu.add_separator()
        menu.add_command(label="Expand Subtree", command=self._expand_selected_subtree)
        menu.add_command(label="Collapse Subtree", command=self._collapse_selected_subtree)

    def _notify_focus(self) -> None:
        if self._on_focus_cb:
            self._on_focus_cb(self)

    def _set_app_status(self, msg: str) -> None:
        if self._on_status_cb:
            self._on_status_cb(msg)

    # ------------------------------------------------------------------
    # Data Loading (Async)
    # ------------------------------------------------------------------
    def prompt_import(self) -> None:
        initial_dir = os.path.dirname(self._source_path) if self._source_path else os.getcwd()
        path = filedialog.askopenfilename(
            parent=self.winfo_toplevel(),
            title=f"Import into {self.pane_title}",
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
        self._apply_load_result(result, elapsed_ms=0.0)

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
            self.after(40, self._poll_load_queue)

    def _apply_load_result(self, result: LoadResult, elapsed_ms: float) -> None:
        self._records = result.records
        self._is_single_document = result.is_single_document
        self._source_name = result.source_name
        self._source_path = result.source_path
        self._format_detected = result.format_detected
        self._parse_errors = result.errors
        self._last_parse_ms = elapsed_ms

        self._refresh_discovered_paths()
        self._on_after_load()
        self._apply_filter_and_sort(reset_page=True)

    def _on_after_load(self) -> None:
        pass

    def _refresh_discovered_paths(self) -> None:
        if self._is_single_document and self._records:
            root_obj = self._records[0]
            paths = discover_paths([root_obj]) if isinstance(root_obj, dict) else []
        else:
            paths = discover_paths(self._records)
        self._discovered_paths = paths

        self._key_filter_combo.configure(values=[_ALL_KEYS] + paths)
        if self._key_filter_var.get() not in ([_ALL_KEYS] + paths):
            self._key_filter_var.set(_ALL_KEYS)

        self._sort_combo.configure(values=[_ORIGINAL_ORDER] + paths)
        if self._sort_field_var.get() not in ([_ORIGINAL_ORDER] + paths):
            self._sort_field_var.set(_ORIGINAL_ORDER)

    # ------------------------------------------------------------------
    # Filtering, Sorting & Pagination
    # ------------------------------------------------------------------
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
        total = len(self._records)
        filtered = len(self._filtered_indices)
        parts = []
        if self._source_name:
            parts.append(self._source_name)
        if self._is_single_document:
            doc = self._records[0] if self._records else None
            if isinstance(doc, dict):
                parts.append(f"{len(doc)} keys")
            else:
                parts.append("1 doc")
        else:
            if query:
                parts.append(f"{filtered:,}/{total:,}")
                self._match_var.set(f"{filtered:,} match(es)")
            else:
                parts.append(f"{total:,} recs")
                self._match_var.set("")
        if self._parse_errors:
            parts.append(f"⚠ {len(self._parse_errors)}")
        self._info_var.set(" · ".join(parts) if parts else "Empty")

    # ------------------------------------------------------------------
    # Treeview Rendering (Lazy Expansion)
    # ------------------------------------------------------------------
    def _clear_tree(self) -> None:
        self._tree.delete(*self._tree.get_children())
        self._nodes.clear()
        self._selected_meta = None
        self._selected_item_id = None
        self._on_selection_changed(None)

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
        if isinstance(value, (list, tuple, set, frozenset)):
            return (stripe, "type_list")
        return (stripe, "type_dict")

    def _insert_node(
        self,
        parent_id: str,
        key_label: str,
        path: str,
        value: Any,
        row_idx: int,
        is_record_root: bool = False,
        parent_container: Any = None,
        entry_key: Any = None,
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
            parent_container=parent_container,
            entry_key=entry_key,
            parent_item_id=parent_id,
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
        if isinstance(doc, dict):
            for idx, (k, val) in enumerate(doc.items()):
                label = str(k)
                if query:
                    needle = query if case_sensitive else query.lower()
                    lbl_cmp = label if case_sensitive else label.lower()
                    if needle not in lbl_cmp and not matches_query(
                        val, query, case_sensitive=case_sensitive
                    ):
                        continue
                self._insert_node(
                    "",
                    label,
                    format_path_segment("", label),
                    val,
                    idx,
                    is_record_root=True,
                    parent_container=doc,
                    entry_key=k,
                )
                matched += 1
        elif isinstance(doc, (list, tuple)):
            for idx, val in enumerate(doc):
                label = f"[{idx}]"
                if query and not matches_query(val, query, case_sensitive=case_sensitive):
                    continue
                self._insert_node(
                    "",
                    label,
                    label,
                    val,
                    idx,
                    is_record_root=True,
                    parent_container=doc,
                    entry_key=idx,
                )
                matched += 1
        else:
            self._insert_node(
                "",
                "root",
                "root",
                doc,
                0,
                is_record_root=True,
                parent_container=self._records,
                entry_key=0,
            )
            matched = 1

        self._match_var.set(f"{matched:,} item(s)" if query else "")
        children = self._tree.get_children()
        if children:
            self._tree.selection_set(children[0])
            self._tree.focus(children[0])

    def _render_page(self) -> None:
        self._clear_tree()
        total_filtered = len(self._filtered_indices)
        if total_filtered == 0:
            return

        page_size = self._page_size()
        start = self._page_index * page_size
        end = min(start + page_size, total_filtered)
        page_slice = self._filtered_indices[start:end]

        for row_idx, orig_idx in enumerate(page_slice):
            rec = self._records[orig_idx]
            label = f"[{orig_idx}]"
            self._insert_node(
                "",
                label,
                label,
                rec,
                row_idx,
                is_record_root=True,
                parent_container=self._records,
                entry_key=orig_idx,
            )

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

        val = meta.value
        if isinstance(val, dict):
            for row_idx, (k, child_val) in enumerate(val.items()):
                label = str(k)
                self._insert_node(
                    item_id,
                    label,
                    format_path_segment(meta.path, label),
                    child_val,
                    row_idx,
                    parent_container=val,
                    entry_key=k,
                )
        elif isinstance(val, (list, tuple)):
            for row_idx, child_val in enumerate(val):
                label = f"[{row_idx}]"
                self._insert_node(
                    item_id,
                    label,
                    format_path_segment(meta.path, label),
                    child_val,
                    row_idx,
                    parent_container=val,
                    entry_key=row_idx,
                )
        else:
            for row_idx, (label, child_val) in enumerate(iter_children(val)):
                self._insert_node(
                    item_id,
                    label,
                    format_path_segment(meta.path, label),
                    child_val,
                    row_idx,
                    parent_container=val,
                    entry_key=None,
                )
        meta.loaded = True

    def _reload_node_children(self, item_id: str) -> None:
        """Drop and rebuild a tree node's displayed children from its current Python value."""
        meta = self._nodes.get(item_id)
        if not meta:
            return
        for child_id in list(self._tree.get_children(item_id)):
            self._forget_subtree(child_id)
            self._tree.delete(child_id)
        if is_expandable(meta.value):
            meta.loaded = False
            if self._tree.item(item_id, "open"):
                self._ensure_children_loaded(item_id)
            else:
                self._tree.insert(item_id, tk.END, text="Loading...", tags=(_PLACEHOLDER_TAG,))
        else:
            meta.loaded = True

    def _forget_subtree(self, item_id: str) -> None:
        for child_id in self._tree.get_children(item_id):
            self._forget_subtree(child_id)
        self._nodes.pop(item_id, None)

    def _refresh_row_and_ancestors(self, item_id: str) -> None:
        cur_id = item_id
        while cur_id:
            meta = self._nodes.get(cur_id)
            if not meta:
                break
            row_idx = self._tree.index(cur_id)
            self._tree.item(
                cur_id,
                text=meta.key_label,
                values=(type_name(meta.value), summarize_value(meta.value)),
                tags=self._tag_for_value(meta.value, row_idx),
            )
            cur_id = meta.parent_item_id

    def _on_tree_open(self, _event: tk.Event) -> None:
        item_id = self._tree.focus()
        if item_id:
            self._ensure_children_loaded(item_id)

    def _on_tree_select(self, _event: tk.Event) -> None:
        sel = self._tree.selection()
        if not sel:
            self._selected_item_id = None
            self._selected_meta = None
            self._on_selection_changed(None)
            return
        item_id = sel[0]
        meta = self._nodes.get(item_id)
        if not meta:
            return
        self._selected_item_id = item_id
        self._selected_meta = meta
        self._on_selection_changed(meta)

    def _on_selection_changed(self, meta: Optional[_NodeMeta]) -> None:
        raise NotImplementedError

    def _expand_all_capped(self) -> None:
        count = 0
        stack = list(reversed(self._tree.get_children("")))
        truncated = False
        while stack:
            if count >= _MAX_EXPAND_NODES:
                truncated = True
                break
            item_id = stack.pop()
            meta = self._nodes.get(item_id)
            if not meta or not is_expandable(meta.value):
                continue
            self._ensure_children_loaded(item_id)
            self._tree.item(item_id, open=True)
            count += 1
            for child in reversed(self._tree.get_children(item_id)):
                stack.append(child)
        if truncated:
            self._set_app_status(
                f"{self.pane_title}: expanded first {_MAX_EXPAND_NODES:,} nodes (capped)."
            )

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

    # ------------------------------------------------------------------
    # Clipboard & Context Menu
    # ------------------------------------------------------------------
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
        self._wrap_enabled = enabled

    def show_parse_warnings(self) -> None:
        if not self._parse_errors:
            messagebox.showinfo(
                "Parse Warnings",
                f"No parse warnings in {self.pane_title}.",
                parent=self.winfo_toplevel(),
            )
            return
        win = tk.Toplevel(self.winfo_toplevel())
        win.title(f"{self.pane_title} — Parse Warnings ({len(self._parse_errors)})")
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
        if len(self._parse_errors) > 500:
            txt.insert(tk.END, f"... and {len(self._parse_errors) - 500} more.\n")
        txt.configure(state=tk.DISABLED)


class ReferencePane(DictPane):
    """Left pane: strictly read-only reference dictionary viewer with its own Import button."""

    def __init__(
        self,
        parent: tk.Widget,
        mono_font: Tuple[str, ...],
        on_copy_to_editor: Optional[Callable[[Any, bool, str], None]] = None,
        on_focus_cb: Optional[Callable[[DictPane], None]] = None,
        on_status_cb: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._on_copy_to_editor = on_copy_to_editor
        self._detail_mode_var = tk.StringVar(value="python")
        super().__init__(
            parent,
            pane_title="Reference",
            mono_font=mono_font,
            read_only=True,
            on_focus_cb=on_focus_cb,
            on_status_cb=on_status_cb,
        )

    def _build_header_buttons(self, container: ttk.Frame) -> None:
        ttk.Button(
            container, text="Import...", style="Small.TButton", command=self.prompt_import
        ).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(
            container, text="Reload", style="Small.TButton", command=self.reload_current
        ).pack(side=tk.LEFT, padx=(0, 3))
        if self._on_copy_to_editor:
            ttk.Button(
                container,
                text="Copy All →",
                style="Small.TButton",
                command=self.send_all_to_editor,
            ).pack(side=tk.LEFT)

    def _build_bottom_panel(self, container: ttk.Frame) -> None:
        top = ttk.Frame(container, style="Surface.TFrame", padding=(8, 6, 8, 4))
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

        ttk.Separator(container, orient=tk.HORIZONTAL).pack(fill=tk.X)

        text_frame = ttk.Frame(container, style="Surface.TFrame")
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
        ys = ttk.Scrollbar(text_frame, orient=tk.VERTICAL, command=self._detail_text.yview)
        xs = ttk.Scrollbar(text_frame, orient=tk.HORIZONTAL, command=self._detail_text.xview)
        self._detail_text.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)

        text_frame.rowconfigure(0, weight=1)
        text_frame.columnconfigure(0, weight=1)
        self._detail_text.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")

    def _build_context_menu(self, menu: tk.Menu) -> None:
        super()._build_context_menu(menu)
        if self._on_copy_to_editor:
            menu.add_separator()
            menu.add_command(label="Send Selected Entry → Editor", command=self.send_selected_to_editor)
            menu.add_command(label="Copy All → Editor", command=self.send_all_to_editor)

    def _on_selection_changed(self, meta: Optional[_NodeMeta]) -> None:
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
        formatted = format_value(val, mode=self._detail_mode_var.get())
        self._detail_text.configure(state=tk.NORMAL)
        self._detail_text.delete("1.0", tk.END)
        self._detail_text.insert("1.0", formatted)
        self._detail_text.configure(state=tk.DISABLED)

    def set_wrap(self, enabled: bool) -> None:
        super().set_wrap(enabled)
        self._detail_text.configure(wrap=tk.WORD if enabled else tk.NONE)

    def send_all_to_editor(self) -> None:
        if not self._on_copy_to_editor or not self._records:
            return
        payload = self._records[0] if self._is_single_document else self._records
        self._on_copy_to_editor(copy.deepcopy(payload), self._is_single_document, self._source_name)

    def send_selected_to_editor(self) -> None:
        if not self._on_copy_to_editor or not self._selected_meta:
            return
        val = copy.deepcopy(self._selected_meta.value)
        self._on_copy_to_editor(val, not isinstance(val, list), self._selected_meta.path)


class EditorPane(DictPane):
    """Right pane: editable dictionary viewer with inline value/key editing, add/delete, and save."""

    def __init__(
        self,
        parent: tk.Widget,
        mono_font: Tuple[str, ...],
        on_focus_cb: Optional[Callable[[DictPane], None]] = None,
        on_status_cb: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._dirty = False
        self._key_var = tk.StringVar()
        self._val_type_var = tk.StringVar(value="auto")
        self._feedback_var = tk.StringVar(value="")
        super().__init__(
            parent,
            pane_title="Editor",
            mono_font=mono_font,
            read_only=False,
            on_focus_cb=on_focus_cb,
            on_status_cb=on_status_cb,
        )
        self._tree.bind("<Double-1>", self._on_double_click, add="+")
        # Start with an empty editable dict ready to use
        self.load_data({}, source_name="untitled")

    @property
    def is_dirty(self) -> bool:
        return self._dirty

    def _set_dirty(self, dirty: bool) -> None:
        self._dirty = dirty
        if dirty:
            self._header_badge_var.set("● UNSAVED")
            self._title_label.configure(text="Editor *")
        else:
            self._header_badge_var.set("EDITABLE")
            self._title_label.configure(text="Editor")

    def _on_after_load(self) -> None:
        self._set_dirty(False)
        self._feedback_var.set("")

    def _build_header_buttons(self, container: ttk.Frame) -> None:
        ttk.Button(container, text="New", style="Small.TButton", command=self.new_dict).pack(
            side=tk.LEFT, padx=(0, 3)
        )
        ttk.Button(
            container, text="Import...", style="Small.TButton", command=self.prompt_import
        ).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(container, text="Save", style="Small.TButton", command=self.save).pack(
            side=tk.LEFT, padx=(0, 3)
        )
        ttk.Button(container, text="Save As...", style="Small.TButton", command=self.save_as).pack(
            side=tk.LEFT
        )

    def _build_bottom_panel(self, container: ttk.Frame) -> None:
        top = ttk.Frame(container, style="Surface.TFrame", padding=(8, 6, 8, 4))
        top.pack(fill=tk.X)

        path_row = ttk.Frame(top, style="Surface.TFrame")
        path_row.pack(fill=tk.X)
        ttk.Label(path_row, textvariable=self._path_var, style="Path.TLabel").pack(
            side=tk.LEFT, fill=tk.X, expand=True
        )
        ttk.Label(path_row, textvariable=self._meta_var, style="Meta.TLabel").pack(
            side=tk.RIGHT, padx=(6, 0)
        )

        field_row = ttk.Frame(top, style="Surface.TFrame", padding=(0, 5, 0, 0))
        field_row.pack(fill=tk.X)

        ttk.Label(field_row, text="Key:", style="Surface.TLabel").pack(side=tk.LEFT)
        self._key_entry = ttk.Entry(field_row, textvariable=self._key_var, font=self._mono_font)
        self._key_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 8))
        self._key_entry.bind("<Return>", lambda _e: self.apply_edit())

        ttk.Label(field_row, text="Type:", style="Surface.TLabel").pack(side=tk.LEFT)
        self._type_combo = ttk.Combobox(
            field_row,
            textvariable=self._val_type_var,
            values=_VALUE_TYPES,
            state="readonly",
            width=8,
        )
        self._type_combo.pack(side=tk.LEFT, padx=(4, 0))

        ttk.Separator(container, orient=tk.HORIZONTAL).pack(fill=tk.X)

        text_frame = ttk.Frame(container, style="Surface.TFrame")
        text_frame.pack(fill=tk.BOTH, expand=True)

        self._edit_text = tk.Text(
            text_frame,
            wrap=tk.WORD,
            font=self._mono_font,
            bg="#ffffff",
            fg="#111827",
            relief=tk.FLAT,
            borderwidth=0,
            padx=8,
            pady=6,
            undo=True,
        )
        ys = ttk.Scrollbar(text_frame, orient=tk.VERTICAL, command=self._edit_text.yview)
        xs = ttk.Scrollbar(text_frame, orient=tk.HORIZONTAL, command=self._edit_text.xview)
        self._edit_text.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)

        text_frame.rowconfigure(0, weight=1)
        text_frame.columnconfigure(0, weight=1)
        self._edit_text.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        self._edit_text.bind("<Control-Return>", lambda _e: self._on_ctrl_enter())

        ttk.Separator(container, orient=tk.HORIZONTAL).pack(fill=tk.X)

        actions = ttk.Frame(container, style="Surface.TFrame", padding=(8, 5))
        actions.pack(fill=tk.X)

        self._apply_btn = ttk.Button(
            actions, text="Apply", style="Accent.TButton", command=self.apply_edit
        )
        self._apply_btn.pack(side=tk.LEFT, padx=(0, 4))
        self._revert_btn = ttk.Button(
            actions, text="Revert", style="Small.TButton", command=self.revert_field
        )
        self._revert_btn.pack(side=tk.LEFT, padx=(0, 8))
        self._add_btn = ttk.Button(
            actions, text="+ Add", style="Small.TButton", command=self.add_entry
        )
        self._add_btn.pack(side=tk.LEFT, padx=(0, 4))
        self._del_btn = ttk.Button(
            actions, text="Delete", style="Small.TButton", command=self.delete_selected
        )
        self._del_btn.pack(side=tk.LEFT)

        self._feedback_label = ttk.Label(
            actions, textvariable=self._feedback_var, style="Surface.TLabel"
        )
        self._feedback_label.pack(side=tk.RIGHT, padx=(8, 0))

    def _build_context_menu(self, menu: tk.Menu) -> None:
        super()._build_context_menu(menu)
        menu.add_separator()
        menu.add_command(label="Add Entry...", command=self.add_entry)
        menu.add_command(label="Delete Entry", command=self.delete_selected)

    def _set_feedback(self, message: str, is_error: bool = False) -> None:
        self._feedback_var.set(message)
        self._feedback_label.configure(foreground="#b91c1c" if is_error else "#15803d")

    def _on_double_click(self, _event: tk.Event) -> None:
        if self._selected_meta and not is_expandable(self._selected_meta.value):
            self._edit_text.focus_set()
            self._edit_text.tag_add("sel", "1.0", "end-1c")

    def _on_ctrl_enter(self) -> str:
        self.apply_edit()
        return "break"

    def set_wrap(self, enabled: bool) -> None:
        super().set_wrap(enabled)
        self._edit_text.configure(wrap=tk.WORD if enabled else tk.NONE)

    def _can_edit_selected(self, meta: Optional[_NodeMeta]) -> Tuple[bool, bool, str]:
        """Return (can_edit_value, can_rename_key, reason)."""
        if not meta:
            return False, False, "No selection"
        parent = meta.parent_container
        if isinstance(parent, tuple):
            return False, False, "Tuple item is immutable (edit parent tuple)"
        if isinstance(parent, (set, frozenset)):
            return False, False, "Set item is immutable (edit parent set)"
        if isinstance(parent, dict):
            return True, True, ""
        if isinstance(parent, list):
            return True, False, ""
        return False, False, "Container cannot be edited directly"

    def _on_selection_changed(self, meta: Optional[_NodeMeta]) -> None:
        self._populate_editor(meta)

    def _populate_editor(self, meta: Optional[_NodeMeta]) -> None:
        can_val, can_key, reason = self._can_edit_selected(meta)
        if not meta:
            self._path_var.set("")
            self._meta_var.set("No selection")
            self._key_var.set("")
            self._key_entry.configure(state=tk.DISABLED)
            self._edit_text.configure(state=tk.NORMAL)
            self._edit_text.delete("1.0", tk.END)
            self._edit_text.configure(state=tk.DISABLED)
            self._apply_btn.configure(state=tk.DISABLED)
            self._revert_btn.configure(state=tk.DISABLED)
            self._del_btn.configure(state=tk.DISABLED)
            self._feedback_var.set("")
            return

        val = meta.value
        tname = type_name(val)
        if isinstance(val, (dict, list, tuple, set, frozenset, str)):
            self._meta_var.set(f"{tname} ({len(val):,})")
        else:
            self._meta_var.set(tname)
        self._path_var.set(meta.path)

        # Key field
        self._key_entry.configure(state=tk.NORMAL)
        self._key_var.set(str(meta.entry_key) if can_key else meta.key_label)
        if not can_key:
            self._key_entry.configure(state=tk.DISABLED)

        # Default type hint matches current value type cleanly
        if val is None:
            self._val_type_var.set("None")
        elif isinstance(val, bool):
            self._val_type_var.set("bool")
        elif isinstance(val, int):
            self._val_type_var.set("int")
        elif isinstance(val, float):
            self._val_type_var.set("float")
        elif isinstance(val, str):
            self._val_type_var.set("str")
        elif isinstance(val, dict):
            self._val_type_var.set("dict")
        elif isinstance(val, list):
            self._val_type_var.set("list")
        elif isinstance(val, tuple):
            self._val_type_var.set("tuple")
        else:
            self._val_type_var.set("auto")

        # Value box text
        if isinstance(val, str):
            display_text = val
        else:
            display_text = format_value(val, mode="python", width=64)

        self._edit_text.configure(state=tk.NORMAL)
        self._edit_text.delete("1.0", tk.END)
        self._edit_text.insert("1.0", display_text)
        if not can_val:
            self._edit_text.configure(state=tk.DISABLED)

        self._apply_btn.configure(state=tk.NORMAL if can_val else tk.DISABLED)
        self._revert_btn.configure(state=tk.NORMAL if can_val else tk.DISABLED)
        self._del_btn.configure(state=tk.NORMAL if can_val else tk.DISABLED)
        self._set_feedback(reason, is_error=bool(reason))

    def revert_field(self) -> None:
        self._populate_editor(self._selected_meta)
        if self._selected_meta:
            self._set_feedback("Reverted field")

    def apply_edit(self) -> bool:
        meta = self._selected_meta
        item_id = self._selected_item_id
        if not meta or not item_id:
            return False

        can_val, can_key, reason = self._can_edit_selected(meta)
        if not can_val:
            self._set_feedback(reason or "Cannot edit selection", is_error=True)
            return False

        raw_value = self._edit_text.get("1.0", "end-1c")
        mode = self._val_type_var.get()
        try:
            new_value = parse_editor_value(raw_value, mode=mode)
        except ValueError as exc:
            self._set_feedback(str(exc), is_error=True)
            return False

        parent = meta.parent_container
        old_key = meta.entry_key
        renamed = False

        if can_key and isinstance(parent, dict):
            new_key_str = self._key_var.get()
            if new_key_str == "":
                self._set_feedback("Key cannot be empty.", is_error=True)
                return False
            # Keep original key type if unchanged as string (e.g. int key 1 stays int 1)
            if new_key_str == str(old_key):
                new_key = old_key
            else:
                if new_key_str in parent:
                    self._set_feedback(f"Key '{new_key_str}' already exists.", is_error=True)
                    return False
                new_key = new_key_str
                renamed = True

            if renamed:
                rebuilt = []
                for k, v in parent.items():
                    if k == old_key:
                        rebuilt.append((new_key, new_value))
                    else:
                        rebuilt.append((k, v))
                parent.clear()
                parent.update(rebuilt)
                meta.entry_key = new_key
                meta.key_label = str(new_key)
                parent_meta = self._nodes.get(meta.parent_item_id) if meta.parent_item_id else None
                parent_path = parent_meta.path if parent_meta else ""
                meta.path = format_path_segment(parent_path, meta.key_label)
            else:
                parent[old_key] = new_value
        elif isinstance(parent, list):
            try:
                parent[old_key] = new_value
            except (IndexError, TypeError) as exc:
                self._set_feedback(f"Failed to update list item: {exc}", is_error=True)
                return False

        meta.value = new_value
        self._reload_node_children(item_id)
        self._refresh_row_and_ancestors(item_id)
        self._path_var.set(meta.path)
        tname = type_name(new_value)
        if isinstance(new_value, (dict, list, tuple, set, frozenset, str)):
            self._meta_var.set(f"{tname} ({len(new_value):,})")
        else:
            self._meta_var.set(tname)

        self._set_dirty(True)
        self._refresh_discovered_paths()
        self._set_feedback("Applied ✓")
        self._set_app_status(f"Editor updated {meta.path} ({tname})")
        return True

    def add_entry(self) -> None:
        """Add a key to selected dict, item to selected list, or new top-level entry/record."""
        meta = self._selected_meta
        item_id = self._selected_item_id

        # Determine target container and parent tree node
        if meta and isinstance(meta.value, dict):
            target_container: Any = meta.value
            target_item_id = item_id or ""
            prompt = f"Add key/value to dict at '{meta.path}':"
            need_key = True
        elif meta and isinstance(meta.value, list):
            target_container = meta.value
            target_item_id = item_id or ""
            prompt = f"Append item to list at '{meta.path}':"
            need_key = False
        elif meta and isinstance(meta.parent_container, dict):
            target_container = meta.parent_container
            target_item_id = meta.parent_item_id
            parent_meta = self._nodes.get(target_item_id) if target_item_id else None
            where = parent_meta.path if parent_meta else "root"
            prompt = f"Add sibling key/value to '{where}':"
            need_key = True
        elif self._is_single_document and self._records and isinstance(self._records[0], dict):
            target_container = self._records[0]
            target_item_id = ""
            prompt = "Add top-level key/value to root dict:"
            need_key = True
        else:
            target_container = self._records
            target_item_id = ""
            prompt = "Append new top-level record:"
            need_key = False

        dlg = _AddEntryDialog(
            self,
            title="Add Entry",
            need_key=need_key,
            mono_font=self._mono_font,
            prompt_text=prompt,
        )
        self.wait_window(dlg)
        if dlg.result is None:
            return
        new_key, new_val = dlg.result

        if need_key and isinstance(target_container, dict):
            assert new_key is not None
            if new_key in target_container:
                messagebox.showerror(
                    "Duplicate key",
                    f"Key '{new_key}' already exists.",
                    parent=self.winfo_toplevel(),
                )
                return
            target_container[new_key] = new_val
            self._set_dirty(True)
            self._refresh_discovered_paths()
            if target_item_id:
                self._reload_node_children(target_item_id)
                self._ensure_children_loaded(target_item_id)
                self._tree.item(target_item_id, open=True)
                self._refresh_row_and_ancestors(target_item_id)
            else:
                self._apply_filter_and_sort(reset_page=False)
            self._set_feedback(f"Added '{new_key}'")
            self._set_app_status(f"Added key '{new_key}' in Editor")
        elif isinstance(target_container, list):
            target_container.append(new_val)
            self._set_dirty(True)
            self._refresh_discovered_paths()
            if target_item_id:
                self._reload_node_children(target_item_id)
                self._ensure_children_loaded(target_item_id)
                self._tree.item(target_item_id, open=True)
                self._refresh_row_and_ancestors(target_item_id)
            else:
                self._page_index = max(0, self._total_pages() - 1)
                self._apply_filter_and_sort(reset_page=False)
            self._set_feedback("Appended item")
            self._set_app_status("Appended new item in Editor")

    def delete_selected(self) -> None:
        meta = self._selected_meta
        item_id = self._selected_item_id
        if not meta or not item_id:
            return
        can_val, _can_key, reason = self._can_edit_selected(meta)
        if not can_val:
            self._set_feedback(reason or "Cannot delete selection", is_error=True)
            return

        parent = meta.parent_container
        parent_item_id = meta.parent_item_id
        deleted_path = meta.path

        if isinstance(parent, dict):
            parent.pop(meta.entry_key, None)
        elif isinstance(parent, list):
            try:
                del parent[meta.entry_key]
            except (IndexError, TypeError) as exc:
                self._set_feedback(str(exc), is_error=True)
                return

        self._set_dirty(True)
        self._refresh_discovered_paths()

        if parent_item_id:
            self._reload_node_children(parent_item_id)
            self._refresh_row_and_ancestors(parent_item_id)
            self._tree.selection_set(parent_item_id)
            self._tree.focus(parent_item_id)
        else:
            self._apply_filter_and_sort(reset_page=False)

        self._set_feedback(f"Deleted {deleted_path}")
        self._set_app_status(f"Deleted {deleted_path} from Editor")

    def load_copied_data(self, data: Any, is_single_document: bool, source_name: str) -> None:
        if self._dirty:
            proceed = messagebox.askyesno(
                "Replace unsaved changes?",
                "The Editor has unsaved changes.\nReplace them with the copied data from Reference?",
                parent=self.winfo_toplevel(),
            )
            if not proceed:
                return
        records = [copy.deepcopy(data)] if is_single_document else copy.deepcopy(list(data))
        result = LoadResult(
            records=records,
            source_name=f"copy of {source_name}" if source_name else "copy",
            source_path=None,
            is_single_document=is_single_document,
            format_detected="python-object" if is_single_document else "python-lines",
        )
        self._apply_load_result(result, elapsed_ms=0.0)
        self._set_dirty(True)
        self._set_feedback("Copied from Reference")
        self._set_app_status(f"Copied '{source_name}' into Editor")

    def new_dict(self) -> None:
        if self._dirty:
            proceed = messagebox.askyesno(
                "Discard unsaved changes?",
                "The Editor has unsaved changes.\nCreate a new empty dictionary?",
                parent=self.winfo_toplevel(),
            )
            if not proceed:
                return
        self.load_data({}, source_name="untitled")
        self._set_dirty(False)
        self._set_feedback("New empty dict")

    def save(self) -> bool:
        if not self._source_path:
            return self.save_as()
        try:
            fmt = save_file(
                self._source_path,
                self._records,
                is_single_document=self._is_single_document,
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
        default_ext = ".txt" if not self._is_single_document else ".json"
        path = filedialog.asksaveasfilename(
            parent=self.winfo_toplevel(),
            title="Save Editor Dictionary As",
            initialdir=initial_dir,
            defaultextension=default_ext,
            filetypes=[
                ("Text / Python dict lines", "*.txt *.py *.dict"),
                ("JSON file", "*.json"),
                ("JSON Lines", "*.jsonl *.ndjson"),
                ("All files", "*.*"),
            ],
        )
        if not path:
            return False
        self._source_path = os.path.abspath(path)
        self._source_name = os.path.basename(self._source_path)
        return self.save()


class DictViewerApp:
    """Dual-pane tkinter/ttk dictionary viewer & editor."""

    def __init__(
        self,
        root: tk.Tk,
        initial_path: Optional[str] = None,
        initial_data: Any = None,
        editor_path: Optional[str] = None,
        title: str = "Dict Viewer",
    ) -> None:
        self.root = root
        self.base_title = title
        self.root.title(title)
        self.root.geometry("1360x780")
        self.root.minsize(920, 560)

        self._wrap_var = tk.BooleanVar(value=True)
        self._status_var = tk.StringVar(
            value="Left: Read-only Reference  |  Right: Editable Dictionary  |  Import files independently on each pane."
        )

        self._configure_style()
        self._build_ui()
        self._active_pane: DictPane = self.ref_pane
        self._build_menu()
        self._bind_shortcuts()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        if initial_data is not None:
            self.ref_pane.load_data(initial_data, source_name=title)
        elif initial_path:
            self.ref_pane.open_file(initial_path)

        if editor_path:
            self.editor_pane.open_file(editor_path)

    def _configure_style(self) -> None:
        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")

        self._ui_font, self._ui_font_bold, _small_font, self._mono_font = _detect_fonts()

        bg = "#f3f4f6"
        surface = "#ffffff"
        border = "#cbd5e1"
        text = "#1f2937"

        self.root.configure(bg=bg)
        style.configure(".", font=self._ui_font, background=bg, foreground=text)
        style.configure("TFrame", background=bg)
        style.configure("Surface.TFrame", background=surface)
        style.configure("Surface.TLabel", background=surface, foreground=text)
        style.configure("RefHeader.TFrame", background="#e8edf3")
        style.configure("EditHeader.TFrame", background="#e0ecff")
        style.configure("RefTitle.TLabel", background="#e8edf3", foreground="#1e293b", font=self._ui_font_bold)
        style.configure("EditTitle.TLabel", background="#e0ecff", foreground="#1e3a8a", font=self._ui_font_bold)
        style.configure("TLabel", background=bg, foreground=text)
        style.configure("Muted.TLabel", background=bg, foreground="#64748b")
        style.configure("Path.TLabel", background=surface, foreground="#1d4ed8", font=self._mono_font)
        style.configure("Meta.TLabel", background=surface, foreground="#475569")
        style.configure("Small.TButton", padding=(6, 2))
        style.configure("Accent.TButton", padding=(10, 2), foreground="#ffffff", background="#2563eb")
        style.map(
            "Accent.TButton",
            background=[("active", "#1d4ed8"), ("disabled", "#94a3b8")],
            foreground=[("disabled", "#f1f5f9")],
        )
        style.configure("Status.TFrame", background="#e2e8f0")
        style.configure("Status.TLabel", background="#e2e8f0", foreground="#334155")
        style.configure(
            "Treeview",
            background=surface,
            fieldbackground=surface,
            foreground=text,
            rowheight=22,
            borderwidth=0,
            font=self._mono_font,
        )
        style.configure(
            "Treeview.Heading",
            background="#e9edf3",
            foreground="#1f2937",
            font=self._ui_font_bold,
            borderwidth=1,
            relief="flat",
        )
        style.map(
            "Treeview",
            background=[("selected", "#dbeafe")],
            foreground=[("selected", "#1e3a8a")],
        )
        style.map("Treeview.Heading", background=[("active", "#dde3ec")])
        style.configure("TPanedwindow", background=border)
        style.configure("TProgressbar", troughcolor="#dde2ea", background="#2563eb")

    def _build_ui(self) -> None:
        self._main_paned = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        self._main_paned.pack(fill=tk.BOTH, expand=True, padx=4, pady=(4, 2))

        self.ref_pane = ReferencePane(
            self._main_paned,
            mono_font=self._mono_font,
            on_copy_to_editor=self._copy_ref_to_editor,
            on_focus_cb=self._set_active_pane,
            on_status_cb=self._set_status,
        )
        self.editor_pane = EditorPane(
            self._main_paned,
            mono_font=self._mono_font,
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

    def _build_menu(self) -> None:
        menubar = tk.Menu(self.root)

        file_menu = tk.Menu(menubar, tearoff=False)
        file_menu.add_command(
            label="Import Reference...",
            accelerator="Ctrl+Shift+O",
            command=self.ref_pane.prompt_import,
        )
        file_menu.add_command(
            label="Import to Editor...",
            accelerator="Ctrl+O",
            command=self.editor_pane.prompt_import,
        )
        file_menu.add_separator()
        file_menu.add_command(label="New Editor Dict", command=self.editor_pane.new_dict)
        file_menu.add_command(
            label="Save Editor", accelerator="Ctrl+S", command=self.editor_pane.save
        )
        file_menu.add_command(
            label="Save Editor As...",
            accelerator="Ctrl+Shift+S",
            command=self.editor_pane.save_as,
        )
        file_menu.add_separator()
        file_menu.add_command(label="Reload Reference", command=self.ref_pane.reload_current)
        file_menu.add_command(label="Reload Editor", command=self.editor_pane.reload_current)
        file_menu.add_separator()
        file_menu.add_command(label="Reference Parse Warnings...", command=self.ref_pane.show_parse_warnings)
        file_menu.add_command(label="Editor Parse Warnings...", command=self.editor_pane.show_parse_warnings)
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self._on_close)
        menubar.add_cascade(label="File", menu=file_menu)

        edit_menu = tk.Menu(menubar, tearoff=False)
        edit_menu.add_command(label="Copy Value", command=lambda: self._active_pane.copy_value())
        edit_menu.add_command(label="Copy Key", command=lambda: self._active_pane.copy_key())
        edit_menu.add_command(label="Copy Path", command=lambda: self._active_pane.copy_path())
        edit_menu.add_separator()
        edit_menu.add_command(label="Apply Field Edit", command=self.editor_pane.apply_edit)
        edit_menu.add_command(label="Add Entry to Editor", command=self.editor_pane.add_entry)
        edit_menu.add_command(label="Delete Selected Entry", command=self.editor_pane.delete_selected)
        edit_menu.add_separator()
        edit_menu.add_command(label="Find in Active Pane", accelerator="Ctrl+F", command=lambda: self._active_pane.focus_search())
        menubar.add_cascade(label="Edit", menu=edit_menu)

        view_menu = tk.Menu(menubar, tearoff=False)
        view_menu.add_command(label="Expand All (Reference)", command=self.ref_pane._expand_all_capped)
        view_menu.add_command(label="Collapse All (Reference)", command=self.ref_pane._collapse_all)
        view_menu.add_separator()
        view_menu.add_command(label="Expand All (Editor)", command=self.editor_pane._expand_all_capped)
        view_menu.add_command(label="Collapse All (Editor)", command=self.editor_pane._collapse_all)
        view_menu.add_separator()
        view_menu.add_checkbutton(
            label="Word Wrap Detail / Editor", variable=self._wrap_var, command=self._apply_wrap
        )
        menubar.add_cascade(label="View", menu=view_menu)

        self.root.config(menu=menubar)

    def _bind_shortcuts(self) -> None:
        self.root.bind("<Control-o>", lambda _e: self.editor_pane.prompt_import())
        self.root.bind("<Control-O>", lambda _e: self.ref_pane.prompt_import())
        self.root.bind("<Control-s>", lambda _e: self.editor_pane.save())
        self.root.bind("<Control-S>", lambda _e: self.editor_pane.save_as())
        self.root.bind("<Control-f>", lambda _e: self._active_pane.focus_search())
        self.root.bind("<Control-F>", lambda _e: self._active_pane.focus_search())

    def _set_active_pane(self, pane: DictPane) -> None:
        self._active_pane = pane

    def _set_status(self, message: str) -> None:
        self._status_var.set(message)

    def _apply_wrap(self) -> None:
        enabled = self._wrap_var.get()
        self.ref_pane.set_wrap(enabled)
        self.editor_pane.set_wrap(enabled)

    def _copy_ref_to_editor(self, data: Any, is_single_document: bool, source_name: str) -> None:
        self.editor_pane.load_copied_data(data, is_single_document, source_name)

    def _on_close(self) -> None:
        if self.editor_pane.is_dirty:
            answer = messagebox.askyesnocancel(
                "Unsaved changes",
                "The Editor pane has unsaved changes.\nSave before closing?",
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


def view_dict(data: Any, title: str = "Dict Viewer") -> None:
    """Open the dual-pane viewer with data loaded in the read-only Reference pane."""
    _enable_dpi_awareness()
    root = tk.Tk()
    DictViewerApp(root, initial_data=data, title=title)
    root.mainloop()


def main(argv: Optional[List[str]] = None) -> int:
    _enable_dpi_awareness()
    args = sys.argv[1:] if argv is None else argv
    ref_path = args[0] if len(args) >= 1 else None
    edit_path = args[1] if len(args) >= 2 else None
    root = tk.Tk()
    DictViewerApp(root, initial_path=ref_path, editor_path=edit_path)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
