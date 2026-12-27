"""Pure-Python tkinter / ttk viewer for dictionaries and dict-per-line files."""

from __future__ import annotations

import json
import math
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any, Dict, List, Optional, Tuple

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
        summarize_value,
        type_name,
    )


_PLACEHOLDER_TAG = "__placeholder__"
_MAX_RECENT = 8
_MAX_EXPAND_NODES = 1500
_PAGE_SIZES = ("100", "250", "500", "1000", "5000")
_ORIGINAL_ORDER = "<original order>"
_ALL_KEYS = "<all keys>"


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


class DictViewerApp:
    """Interactive tkinter/ttk viewer for nested dicts and large dict-per-line files."""

    def __init__(
        self,
        root: tk.Tk,
        initial_path: Optional[str] = None,
        initial_data: Any = None,
        title: str = "Dict Viewer",
    ) -> None:
        self.root = root
        self.base_title = title
        self.root.title(title)
        self.root.geometry("1120x700")
        self.root.minsize(760, 460)

        # Data state
        self._records: List[Any] = []
        self._filtered_indices: List[int] = []
        self._is_single_document: bool = False
        self._source_name: str = ""
        self._source_path: Optional[str] = None
        self._format_detected: str = ""
        self._parse_errors: List[Any] = []
        self._discovered_paths: List[str] = []
        self._recent_files: List[str] = []

        # Tree item metadata map: item_id -> _NodeMeta
        self._nodes: Dict[str, _NodeMeta] = {}
        self._selected_meta: Optional[_NodeMeta] = None

        # Pagination / filter / sort state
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
        self._wrap_var = tk.BooleanVar(value=True)

        # Status / async load state
        self._status_var = tk.StringVar(value="Ready — open a file to inspect dictionaries.")
        self._meta_var = tk.StringVar(value="No selection")
        self._path_var = tk.StringVar(value="")
        self._match_var = tk.StringVar(value="")
        self._load_queue: "queue.Queue[Tuple[str, Any]]" = queue.Queue()
        self._loading = False
        self._cancel_load = False
        self._filter_after_id: Optional[str] = None
        self._last_parse_ms: Optional[float] = None
        self._load_token = 0

        self._configure_style()
        self._build_menu()
        self._build_ui()
        self._bind_shortcuts()

        # Start queue polling loop
        self.root.after(40, self._poll_load_queue)

        if initial_data is not None:
            self.load_data(initial_data, source_name=title)
        elif initial_path:
            self.open_file(initial_path)

    # ------------------------------------------------------------------
    # Styling & Layout
    # ------------------------------------------------------------------
    def _configure_style(self) -> None:
        style = ttk.Style(self.root)
        available = style.theme_names()
        if "clam" in available:
            style.theme_use("clam")

        self._ui_font = ("Segoe UI", 9)
        self._ui_font_bold = ("Segoe UI", 9, "bold")
        self._mono_font = ("Consolas", 10)
        if sys.platform == "darwin":
            self._ui_font = ("SF Pro Text", 12)
            self._ui_font_bold = ("SF Pro Text", 12, "bold")
            self._mono_font = ("Menlo", 11)
        elif sys.platform.startswith("linux"):
            self._ui_font = ("DejaVu Sans", 9)
            self._ui_font_bold = ("DejaVu Sans", 9, "bold")
            self._mono_font = ("DejaVu Sans Mono", 10)

        bg = "#f5f6f8"
        surface = "#ffffff"
        border = "#d4d8df"
        accent = "#2563eb"
        text = "#1f2937"

        self.root.configure(bg=bg)
        style.configure(".", font=self._ui_font, background=bg, foreground=text)
        style.configure("TFrame", background=bg)
        style.configure("Surface.TFrame", background=surface)
        style.configure("TLabel", background=bg, foreground=text)
        style.configure("Muted.TLabel", background=bg, foreground="#5b6472")
        style.configure("Path.TLabel", background=surface, foreground="#1d4ed8", font=self._mono_font)
        style.configure("Meta.TLabel", background=surface, foreground="#4b5563")
        style.configure("TButton", padding=(8, 3))
        style.configure("Toolbar.TButton", padding=(7, 2))
        style.configure("Status.TFrame", background="#eaedf2")
        style.configure("Status.TLabel", background="#eaedf2", foreground="#374151")
        style.configure(
            "Treeview",
            background=surface,
            fieldbackground=surface,
            foreground=text,
            rowheight=23,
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
        style.configure("TProgressbar", troughcolor="#dde2ea", background=accent)

    def _build_menu(self) -> None:
        menubar = tk.Menu(self.root)

        file_menu = tk.Menu(menubar, tearoff=False)
        file_menu.add_command(label="Open...", accelerator="Ctrl+O", command=self._prompt_open)
        file_menu.add_command(label="Reload", accelerator="Ctrl+R", command=self.reload_current)
        self._recent_menu = tk.Menu(file_menu, tearoff=False)
        file_menu.add_cascade(label="Recent Files", menu=self._recent_menu)
        file_menu.add_separator()
        file_menu.add_command(label="Export Filtered as JSON...", command=self._export_filtered_json)
        file_menu.add_command(label="Show Parse Warnings...", command=self._show_parse_warnings)
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self.root.destroy)
        menubar.add_cascade(label="File", menu=file_menu)

        edit_menu = tk.Menu(menubar, tearoff=False)
        edit_menu.add_command(label="Copy Value", accelerator="Ctrl+C", command=self._copy_value)
        edit_menu.add_command(label="Copy Key", command=self._copy_key)
        edit_menu.add_command(label="Copy Path", command=self._copy_path)
        edit_menu.add_separator()
        edit_menu.add_command(label="Copy Formatted (Python)", command=lambda: self._copy_formatted("python"))
        edit_menu.add_command(label="Copy Formatted (JSON)", command=lambda: self._copy_formatted("json"))
        edit_menu.add_separator()
        edit_menu.add_command(label="Find...", accelerator="Ctrl+F", command=self._focus_search)
        menubar.add_cascade(label="Edit", menu=edit_menu)

        view_menu = tk.Menu(menubar, tearoff=False)
        view_menu.add_command(label="Expand All (capped)", command=self._expand_all_capped)
        view_menu.add_command(label="Collapse All", command=self._collapse_all)
        view_menu.add_separator()
        view_menu.add_checkbutton(label="Word Wrap Detail", variable=self._wrap_var, command=self._apply_wrap)
        menubar.add_cascade(label="View", menu=view_menu)

        self.root.config(menu=menubar)
        self._refresh_recent_menu()

    def _build_ui(self) -> None:
        # Top toolbar
        toolbar = ttk.Frame(self.root, padding=(8, 6))
        toolbar.pack(fill=tk.X, side=tk.TOP)

        ttk.Button(toolbar, text="Open", style="Toolbar.TButton", command=self._prompt_open).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        ttk.Button(toolbar, text="Reload", style="Toolbar.TButton", command=self.reload_current).pack(
            side=tk.LEFT, padx=(0, 10)
        )

        ttk.Label(toolbar, text="Search:").pack(side=tk.LEFT)
        self._search_entry = ttk.Entry(toolbar, textvariable=self._search_var, width=22)
        self._search_entry.pack(side=tk.LEFT, padx=(4, 4))
        self._search_entry.bind("<Return>", lambda _e: self._apply_filter_and_sort(reset_page=True))
        self._search_entry.bind("<Escape>", lambda _e: self._clear_search())
        self._search_var.trace_add("write", lambda *_: self._schedule_filter())

        ttk.Label(toolbar, text="in").pack(side=tk.LEFT, padx=(2, 2))
        self._key_filter_combo = ttk.Combobox(
            toolbar,
            textvariable=self._key_filter_var,
            values=(_ALL_KEYS,),
            state="readonly",
            width=18,
        )
        self._key_filter_combo.pack(side=tk.LEFT, padx=(2, 4))
        self._key_filter_combo.bind(
            "<<ComboboxSelected>>", lambda _e: self._apply_filter_and_sort(reset_page=True)
        )

        ttk.Checkbutton(
            toolbar,
            text="Case",
            variable=self._case_sensitive_var,
            command=lambda: self._apply_filter_and_sort(reset_page=True),
        ).pack(side=tk.LEFT, padx=(2, 4))

        ttk.Button(toolbar, text="Clear", style="Toolbar.TButton", command=self._clear_search).pack(
            side=tk.LEFT, padx=(0, 10)
        )

        ttk.Label(toolbar, textvariable=self._match_var, style="Muted.TLabel").pack(side=tk.LEFT)

        # Sort controls on the right side of the toolbar
        self._sort_dir_btn = ttk.Button(
            toolbar, text="Asc ↑", width=7, style="Toolbar.TButton", command=self._toggle_sort_dir
        )
        self._sort_dir_btn.pack(side=tk.RIGHT, padx=(4, 0))

        self._sort_combo = ttk.Combobox(
            toolbar,
            textvariable=self._sort_field_var,
            values=(_ORIGINAL_ORDER,),
            state="readonly",
            width=19,
        )
        self._sort_combo.pack(side=tk.RIGHT, padx=(4, 0))
        self._sort_combo.bind(
            "<<ComboboxSelected>>", lambda _e: self._apply_filter_and_sort(reset_page=True)
        )
        ttk.Label(toolbar, text="Sort:").pack(side=tk.RIGHT)

        # Main split pane
        self._paned = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        self._paned.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 4))

        # Left pane: Treeview + pagination bar
        left_frame = ttk.Frame(self._paned)
        self._paned.add(left_frame, weight=3)

        tree_container = ttk.Frame(left_frame)
        tree_container.pack(fill=tk.BOTH, expand=True)

        self._tree = ttk.Treeview(
            tree_container,
            columns=("type", "value"),
            show="tree headings",
            selectmode="browse",
        )
        self._tree.heading("#0", text="Key / Index", anchor=tk.W)
        self._tree.heading("type", text="Type", anchor=tk.W)
        self._tree.heading("value", text="Value / Summary", anchor=tk.W)

        self._tree.column("#0", width=210, minwidth=110, stretch=False)
        self._tree.column("type", width=72, minwidth=56, stretch=False)
        self._tree.column("value", width=360, minwidth=160, stretch=True)

        y_scroll = ttk.Scrollbar(tree_container, orient=tk.VERTICAL, command=self._tree.yview)
        x_scroll = ttk.Scrollbar(tree_container, orient=tk.HORIZONTAL, command=self._tree.xview)
        self._tree.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)

        tree_container.rowconfigure(0, weight=1)
        tree_container.columnconfigure(0, weight=1)
        self._tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")

        # Type tags for gentle syntax coloring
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
        self._tree.bind("<Button-3>", self._on_right_click)
        self._tree.bind("<Button-2>", self._on_right_click)

        # Pagination bar under the tree (shown when multiple records exist)
        self._pager_frame = ttk.Frame(left_frame, padding=(2, 5, 2, 2))
        self._pager_frame.pack(fill=tk.X, side=tk.BOTTOM)

        self._first_btn = ttk.Button(
            self._pager_frame, text="«", width=3, command=lambda: self._go_to_page(0)
        )
        self._first_btn.pack(side=tk.LEFT, padx=(0, 2))
        self._prev_btn = ttk.Button(
            self._pager_frame, text="‹", width=3, command=lambda: self._go_to_page(self._page_index - 1)
        )
        self._prev_btn.pack(side=tk.LEFT, padx=(0, 6))

        ttk.Label(self._pager_frame, text="Page").pack(side=tk.LEFT)
        self._page_entry = ttk.Entry(self._pager_frame, textvariable=self._page_entry_var, width=6, justify=tk.RIGHT)
        self._page_entry.pack(side=tk.LEFT, padx=4)
        self._page_entry.bind("<Return>", lambda _e: self._jump_to_entered_page())
        ttk.Label(self._pager_frame, textvariable=self._page_total_var).pack(side=tk.LEFT, padx=(0, 6))

        self._next_btn = ttk.Button(
            self._pager_frame, text="›", width=3, command=lambda: self._go_to_page(self._page_index + 1)
        )
        self._next_btn.pack(side=tk.LEFT, padx=(0, 2))
        self._last_btn = ttk.Button(
            self._pager_frame,
            text="»",
            width=3,
            command=lambda: self._go_to_page(self._total_pages() - 1),
        )
        self._last_btn.pack(side=tk.LEFT, padx=(0, 12))

        ttk.Label(self._pager_frame, text="Rows/page:").pack(side=tk.LEFT)
        page_size_combo = ttk.Combobox(
            self._pager_frame,
            textvariable=self._page_size_var,
            values=_PAGE_SIZES,
            state="readonly",
            width=6,
        )
        page_size_combo.pack(side=tk.LEFT, padx=(4, 8))
        page_size_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_page_size_change())

        ttk.Button(
            self._pager_frame, text="Collapse All", style="Toolbar.TButton", command=self._collapse_all
        ).pack(side=tk.RIGHT)
        ttk.Button(
            self._pager_frame, text="Expand All", style="Toolbar.TButton", command=self._expand_all_capped
        ).pack(side=tk.RIGHT, padx=(0, 4))

        # Right pane: Detail Inspector
        right_frame = ttk.Frame(self._paned, style="Surface.TFrame")
        self._paned.add(right_frame, weight=2)

        header_frame = ttk.Frame(right_frame, style="Surface.TFrame", padding=(10, 8, 10, 6))
        header_frame.pack(fill=tk.X)

        path_row = ttk.Frame(header_frame, style="Surface.TFrame")
        path_row.pack(fill=tk.X)
        ttk.Label(path_row, textvariable=self._path_var, style="Path.TLabel").pack(
            side=tk.LEFT, fill=tk.X, expand=True
        )
        ttk.Button(path_row, text="Copy Path", style="Toolbar.TButton", command=self._copy_path).pack(
            side=tk.RIGHT
        )

        controls_row = ttk.Frame(header_frame, style="Surface.TFrame", padding=(0, 6, 0, 0))
        controls_row.pack(fill=tk.X)
        ttk.Label(controls_row, textvariable=self._meta_var, style="Meta.TLabel").pack(side=tk.LEFT)

        for label, mode in (("Compact", "compact"), ("JSON", "json"), ("Python", "python")):
            rb = ttk.Radiobutton(
                controls_row,
                text=label,
                value=mode,
                variable=self._detail_mode_var,
                command=self._refresh_detail,
            )
            rb.pack(side=tk.RIGHT, padx=(6, 0))

        ttk.Separator(right_frame, orient=tk.HORIZONTAL).pack(fill=tk.X)

        text_frame = ttk.Frame(right_frame, style="Surface.TFrame")
        text_frame.pack(fill=tk.BOTH, expand=True)

        self._detail_text = tk.Text(
            text_frame,
            wrap=tk.WORD,
            font=self._mono_font,
            bg="#ffffff",
            fg="#111827",
            relief=tk.FLAT,
            borderwidth=0,
            padx=10,
            pady=8,
            undo=False,
            state=tk.DISABLED,
        )
        dy_scroll = ttk.Scrollbar(text_frame, orient=tk.VERTICAL, command=self._detail_text.yview)
        dx_scroll = ttk.Scrollbar(text_frame, orient=tk.HORIZONTAL, command=self._detail_text.xview)
        self._detail_text.configure(yscrollcommand=dy_scroll.set, xscrollcommand=dx_scroll.set)

        text_frame.rowconfigure(0, weight=1)
        text_frame.columnconfigure(0, weight=1)
        self._detail_text.grid(row=0, column=0, sticky="nsew")
        dy_scroll.grid(row=0, column=1, sticky="ns")
        dx_scroll.grid(row=1, column=0, sticky="ew")

        # Context menu for tree items
        self._context_menu = tk.Menu(self.root, tearoff=False)
        self._context_menu.add_command(label="Copy Value", command=self._copy_value)
        self._context_menu.add_command(label="Copy Key", command=self._copy_key)
        self._context_menu.add_command(label="Copy Path", command=self._copy_path)
        self._context_menu.add_separator()
        self._context_menu.add_command(label="Copy as Python", command=lambda: self._copy_formatted("python"))
        self._context_menu.add_command(label="Copy as JSON", command=lambda: self._copy_formatted("json"))
        self._context_menu.add_separator()
        self._context_menu.add_command(label="Expand Subtree", command=self._expand_selected_subtree)
        self._context_menu.add_command(label="Collapse Subtree", command=self._collapse_selected_subtree)

        # Status bar
        status_bar = ttk.Frame(self.root, style="Status.TFrame", padding=(10, 4))
        status_bar.pack(fill=tk.X, side=tk.BOTTOM)

        ttk.Label(status_bar, textvariable=self._status_var, style="Status.TLabel").pack(
            side=tk.LEFT, fill=tk.X, expand=True
        )
        self._progress = ttk.Progressbar(status_bar, mode="determinate", length=160, maximum=100)
        self._progress.pack(side=tk.RIGHT, padx=(8, 0))
        self._progress.pack_forget()

        self._update_pager_controls()

    def _bind_shortcuts(self) -> None:
        self.root.bind("<Control-o>", lambda _e: self._prompt_open())
        self.root.bind("<Control-O>", lambda _e: self._prompt_open())
        self.root.bind("<Control-r>", lambda _e: self.reload_current())
        self.root.bind("<F5>", lambda _e: self.reload_current())
        self.root.bind("<Control-f>", lambda _e: self._focus_search())
        self.root.bind("<Control-F>", lambda _e: self._focus_search())
        self._tree.bind("<Control-c>", lambda _e: self._copy_value())
        self._tree.bind("<Control-C>", lambda _e: self._copy_value())

    # ------------------------------------------------------------------
    # Data Loading (Async for files)
    # ------------------------------------------------------------------
    def _prompt_open(self) -> None:
        initial_dir = os.path.dirname(self._source_path) if self._source_path else os.getcwd()
        path = filedialog.askopenfilename(
            parent=self.root,
            title="Open dictionary file",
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
            messagebox.showerror("File not found", f"Could not find file:\n{path}", parent=self.root)
            return

        abs_path = os.path.abspath(path)
        self._cancel_load = True
        self._load_token += 1
        token = self._load_token
        self._cancel_load = False
        self._loading = True

        self._status_var.set(f"Loading {os.path.basename(abs_path)}...")
        self._progress.configure(value=0, mode="determinate")
        self._progress.pack(side=tk.RIGHT, padx=(8, 0))

        def worker() -> None:
            t0 = time.perf_counter()

            def on_progress(done: int, total: int) -> None:
                if total > 0:
                    pct = min(99.0, (done / total) * 100.0)
                    self._load_queue.put(("progress", (token, pct)))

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
        """Load an in-memory dictionary or list of dictionaries into the viewer."""
        if isinstance(data, list):
            result = LoadResult(
                records=data,
                source_name=source_name,
                is_single_document=False,
                format_detected="python-list",
            )
        else:
            result = LoadResult(
                records=[data],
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
                        self._status_var.set(f"Failed to load {os.path.basename(path)}")
                        messagebox.showerror(
                            "Load error",
                            f"Failed to load {path}:\n\n{exc}",
                            parent=self.root,
                        )
        except queue.Empty:
            pass
        self.root.after(40, self._poll_load_queue)

    def _apply_load_result(self, result: LoadResult, elapsed_ms: float) -> None:
        self._records = result.records
        self._is_single_document = result.is_single_document
        self._source_name = result.source_name
        self._source_path = result.source_path
        self._format_detected = result.format_detected
        self._parse_errors = result.errors
        self._last_parse_ms = elapsed_ms

        if result.source_path:
            self._add_recent_file(result.source_path)

        # Populate discovered dot-paths for filter & sort dropdowns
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

        self.root.title(f"{self.base_title} — {result.source_name}")
        self._apply_filter_and_sort(reset_page=True)

    # ------------------------------------------------------------------
    # Filtering, Sorting & Pagination
    # ------------------------------------------------------------------
    def _schedule_filter(self) -> None:
        if self._filter_after_id is not None:
            self.root.after_cancel(self._filter_after_id)
        self._filter_after_id = self.root.after(
            220, lambda: self._apply_filter_and_sort(reset_page=True)
        )

    def _clear_search(self) -> None:
        if self._filter_after_id is not None:
            self.root.after_cancel(self._filter_after_id)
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
            self.root.after_cancel(self._filter_after_id)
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
            self._update_status(query)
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
        self._update_status(query)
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
            self._update_status(self._search_var.get().strip())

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
            self._update_status(self._search_var.get().strip())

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

    # ------------------------------------------------------------------
    # Treeview Rendering (Lazy Expansion)
    # ------------------------------------------------------------------
    def _clear_tree(self) -> None:
        self._tree.delete(*self._tree.get_children())
        self._nodes.clear()
        self._selected_meta = None
        self._clear_detail()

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
    ) -> str:
        tname = type_name(value)
        summary = summarize_value(value)
        tags = self._tag_for_value(value, row_idx)
        item_id = self._tree.insert(
            parent_id,
            tk.END,
            text=key_label,
            values=(tname, summary),
            tags=tags,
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
                    if needle not in lbl_cmp and not matches_query(val, query, case_sensitive=case_sensitive):
                        continue
                self._insert_node("", label, format_path_segment("", label), val, idx, is_record_root=True)
                matched += 1
        else:
            self._insert_node("", "root", "root", doc, 0, is_record_root=True)
            matched = 1

        self._match_var.set(f"{matched:,} top-level item(s)" if query else "")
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
            self._insert_node("", label, label, rec, row_idx, is_record_root=True)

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
            child_path = format_path_segment(meta.path, label)
            self._insert_node(item_id, label, child_path, val, row_idx)
        meta.loaded = True

    def _on_tree_open(self, _event: tk.Event) -> None:
        item_id = self._tree.focus()
        if item_id:
            self._ensure_children_loaded(item_id)

    def _on_tree_select(self, _event: tk.Event) -> None:
        selection = self._tree.selection()
        if not selection:
            self._selected_meta = None
            self._clear_detail()
            return
        meta = self._nodes.get(selection[0])
        if not meta:
            return
        self._selected_meta = meta
        self._refresh_detail()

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
            self._status_var.set(
                f"Expanded first {_MAX_EXPAND_NODES:,} nodes (capped to keep UI responsive)."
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
    # Detail Inspector
    # ------------------------------------------------------------------
    def _clear_detail(self) -> None:
        self._path_var.set("")
        self._meta_var.set("No selection")
        self._detail_text.configure(state=tk.NORMAL)
        self._detail_text.delete("1.0", tk.END)
        self._detail_text.configure(state=tk.DISABLED)

    def _refresh_detail(self) -> None:
        meta = self._selected_meta
        if not meta:
            self._clear_detail()
            return
        val = meta.value
        tname = type_name(val)
        if isinstance(val, (dict, list, tuple, set, frozenset, str)):
            meta_text = f"Type: {tname}   |   Length: {len(val):,}"
        else:
            meta_text = f"Type: {tname}"
        self._path_var.set(meta.path)
        self._meta_var.set(meta_text)

        formatted = format_value(val, mode=self._detail_mode_var.get())
        self._detail_text.configure(state=tk.NORMAL)
        self._detail_text.delete("1.0", tk.END)
        self._detail_text.insert("1.0", formatted)
        self._detail_text.configure(state=tk.DISABLED)

    def _apply_wrap(self) -> None:
        self._detail_text.configure(wrap=tk.WORD if self._wrap_var.get() else tk.NONE)

    # ------------------------------------------------------------------
    # Status, Clipboard, Context Menu & Export
    # ------------------------------------------------------------------
    def _update_status(self, query: str) -> None:
        total = len(self._records)
        filtered = len(self._filtered_indices)
        parts = []
        if self._source_name:
            parts.append(self._source_name)
        if self._format_detected:
            parts.append(f"[{self._format_detected}]")
        if self._is_single_document:
            parts.append("1 document")
        else:
            if query:
                parts.append(f"{filtered:,} / {total:,} records match")
                self._match_var.set(f"{filtered:,} match(es)")
            else:
                parts.append(f"{total:,} record(s)")
                self._match_var.set("")
            if total > 0 and filtered > 0:
                ps = self._page_size()
                start = self._page_index * ps + 1
                end = min(start + ps - 1, filtered)
                parts.append(f"showing {start:,}-{end:,}")
        if self._last_parse_ms is not None and self._source_path:
            parts.append(f"loaded in {self._last_parse_ms / 1000:.2f}s")
        if self._parse_errors:
            parts.append(f"{len(self._parse_errors):,} parse warning(s)")
        self._status_var.set("  |  ".join(parts) if parts else "Ready")

    def _on_right_click(self, event: tk.Event) -> None:
        row_id = self._tree.identify_row(event.y)
        if row_id:
            self._tree.selection_set(row_id)
            self._tree.focus(row_id)
            self._context_menu.tk_popup(event.x_root, event.y_root)

    def _copy_to_clipboard(self, text: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update_idletasks()

    def _copy_key(self) -> None:
        if self._selected_meta:
            self._copy_to_clipboard(self._selected_meta.key_label)

    def _copy_path(self) -> None:
        if self._selected_meta:
            self._copy_to_clipboard(self._selected_meta.path)

    def _copy_value(self) -> None:
        if self._selected_meta:
            val = self._selected_meta.value
            self._copy_to_clipboard(val if isinstance(val, str) else repr(val))

    def _copy_formatted(self, mode: str) -> None:
        if self._selected_meta:
            self._copy_to_clipboard(format_value(self._selected_meta.value, mode=mode))

    def _focus_search(self) -> None:
        self._search_entry.focus_set()
        self._search_entry.selection_range(0, tk.END)

    def _export_filtered_json(self) -> None:
        if not self._records:
            messagebox.showinfo("Nothing to export", "Load data before exporting.", parent=self.root)
            return
        save_path = filedialog.asksaveasfilename(
            parent=self.root,
            title="Export filtered records as JSON",
            defaultextension=".json",
            filetypes=[("JSON files", "*.json"), ("JSON Lines", "*.jsonl"), ("All files", "*.*")],
        )
        if not save_path:
            return
        try:
            if self._is_single_document:
                payload = self._records[0]
                with open(save_path, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh, indent=2, ensure_ascii=False, default=str)
            elif save_path.lower().endswith(".jsonl"):
                with open(save_path, "w", encoding="utf-8") as fh:
                    for idx in self._filtered_indices:
                        fh.write(json.dumps(self._records[idx], ensure_ascii=False, default=str) + "\n")
            else:
                items = [self._records[idx] for idx in self._filtered_indices]
                with open(save_path, "w", encoding="utf-8") as fh:
                    json.dump(items, fh, indent=2, ensure_ascii=False, default=str)
            self._status_var.set(f"Exported to {os.path.basename(save_path)}")
        except Exception as exc:
            messagebox.showerror("Export failed", str(exc), parent=self.root)

    def _show_parse_warnings(self) -> None:
        if not self._parse_errors:
            messagebox.showinfo("Parse Warnings", "No parse warnings for the current file.", parent=self.root)
            return
        win = tk.Toplevel(self.root)
        win.title(f"Parse Warnings ({len(self._parse_errors)})")
        win.geometry("680x360")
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

    def _add_recent_file(self, path: str) -> None:
        if path in self._recent_files:
            self._recent_files.remove(path)
        self._recent_files.insert(0, path)
        del self._recent_files[_MAX_RECENT:]
        self._refresh_recent_menu()

    def _refresh_recent_menu(self) -> None:
        self._recent_menu.delete(0, tk.END)
        if not self._recent_files:
            self._recent_menu.add_command(label="(empty)", state=tk.DISABLED)
            return
        for path in self._recent_files:
            self._recent_menu.add_command(
                label=path,
                command=lambda p=path: self.open_file(p),
            )


def _enable_dpi_awareness() -> None:
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass


def view_dict(data: Any, title: str = "Dict Viewer") -> None:
    """Convenience helper to display an in-memory dictionary or list of dicts."""
    _enable_dpi_awareness()
    root = tk.Tk()
    DictViewerApp(root, initial_data=data, title=title)
    root.mainloop()


def main(argv: Optional[List[str]] = None) -> int:
    _enable_dpi_awareness()
    args = sys.argv[1:] if argv is None else argv
    initial_path = args[0] if args else None
    root = tk.Tk()
    DictViewerApp(root, initial_path=initial_path)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
