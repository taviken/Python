from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .theme import ACCENT, BACKGROUND, FOREGROUND, MUTED, PANEL


class ViewerLayoutMixin:
    def _configure_style(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(
            ".",
            background=BACKGROUND,
            foreground=FOREGROUND,
            fieldbackground=PANEL,
            bordercolor="#343944",
            font=("TkDefaultFont", 10),
        )
        style.configure("TFrame", background=BACKGROUND)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("TLabel", background=BACKGROUND, foreground=FOREGROUND)
        style.configure("Muted.TLabel", foreground=MUTED)
        style.configure(
            "TButton",
            background="#303541",
            foreground=FOREGROUND,
            padding=(12, 7),
        )
        style.map("TButton", background=[("active", "#3b4252")])
        style.configure(
            "Treeview",
            background=PANEL,
            fieldbackground=PANEL,
            foreground=FOREGROUND,
            rowheight=27,
            borderwidth=0,
        )
        style.map(
            "Treeview",
            background=[("selected", "#39445c")],
            foreground=[("selected", FOREGROUND)],
        )
        style.configure(
            "Treeview.Heading",
            background="#292d37",
            foreground=FOREGROUND,
            padding=(8, 7),
        )
        style.map("Treeview.Heading", background=[("active", "#343a47")])

    def _build_layout(self) -> None:
        header = ttk.Frame(self.root, padding=(20, 16, 20, 12))
        header.pack(fill="x")

        title = ttk.Label(
            header,
            text="Nested Dictionary Viewer",
            font=("TkDefaultFont", 17, "bold"),
        )
        title.pack(side="left")
        ttk.Button(header, text="Open file…", command=self.open_file).pack(side="right")
        ttk.Button(
            header, text="Open project…", command=self.open_project
        ).pack(side="right", padx=(0, 8))
        ttk.Button(
            header, text="Save project…", command=self.save_project
        ).pack(side="right", padx=(0, 8))

        self.path_label = ttk.Label(
            self.root, text="Open a file containing one dictionary per line", style="Muted.TLabel"
        )
        self.path_label.pack(anchor="w", padx=20, pady=(0, 12))

        content = ttk.Panedwindow(self.root, orient="horizontal")
        content.pack(fill="both", expand=True, padx=20, pady=(0, 12))

        source_panel = ttk.Frame(content, style="Panel.TFrame", padding=12)
        copied_panel = ttk.Frame(content, style="Panel.TFrame", padding=12)
        content.add(source_panel, weight=1)
        content.add(copied_panel, weight=1)

        source_header = ttk.Frame(source_panel, style="Panel.TFrame")
        source_header.pack(fill="x", pady=(0, 8))
        ttk.Label(
            source_header, text="Dictionary instances", font=("", 11, "bold")
        ).pack(side="left")
        ttk.Button(
            source_header,
            text="Copy selected →",
            command=self._copy_selected_records,
        ).pack(side="right")
        source_controls = ttk.Frame(source_panel, style="Panel.TFrame")
        source_controls.pack(fill="x", pady=(0, 8))
        self.source_expand_button = ttk.Button(
            source_controls,
            text="Expand all",
            command=lambda: self._toggle_tree_expansion(
                self.source_tree, self.source_expand_button
            ),
        )
        self.source_expand_button.pack(side="left")

        key_search = ttk.Frame(source_panel, style="Panel.TFrame")
        key_search.pack(fill="x", pady=(0, 8))
        ttk.Label(
            key_search, text="Find key (use = or !=, then value):"
        ).pack(side="left")
        self.filter_history_button = ttk.Button(
            key_search,
            text="Recent",
            command=self._show_filter_history,
        )
        self.filter_history_button.pack(side="right")
        self.key_query_var = tk.StringVar()
        self.key_query_entry = tk.Entry(
            key_search,
            textvariable=self.key_query_var,
            bg=PANEL,
            fg=FOREGROUND,
            insertbackground=ACCENT,
            insertwidth=2,
            selectbackground="#39445c",
            selectforeground=FOREGROUND,
            relief="solid",
            borderwidth=1,
            highlightthickness=1,
            highlightbackground="#343944",
            highlightcolor=ACCENT,
        )
        self.key_query_entry.pack(side="left", fill="x", expand=True, padx=(8, 0))
        self.key_query_var.trace_add("write", self._on_key_query_changed)
        self.key_query_entry.bind("<Down>", self._move_key_suggestion_down)
        self.key_query_entry.bind("<Up>", self._move_key_suggestion_up)
        self.key_query_entry.bind("<Tab>", self._complete_key_suggestion)
        self.key_query_entry.bind("<Return>", self._handle_key_query_enter)
        self.key_query_entry.bind("<Escape>", self._hide_key_suggestions)

        self.key_suggestions_frame = ttk.Frame(source_panel, style="Panel.TFrame")
        self.key_suggestions = tk.Listbox(
            self.key_suggestions_frame,
            height=5,
            bg=PANEL,
            fg=FOREGROUND,
            selectbackground="#39445c",
            selectforeground=FOREGROUND,
            borderwidth=0,
            highlightthickness=1,
            highlightbackground="#343944",
            activestyle="none",
            font=("TkFixedFont", 10),
            exportselection=False,
        )
        self.key_suggestions.pack(fill="x")
        self.key_suggestions.bind("<ButtonRelease-1>", self._complete_key_suggestion)
        self.key_suggestions.bind("<Return>", self._complete_key_suggestion)
        self.key_suggestions.bind("<Tab>", self._complete_key_suggestion)

        self.source_tree = self._create_record_tree(source_panel, selectmode="extended")
        self.source_tree.bind("<Button-3>", self._show_record_context_menu)

        copied_header = ttk.Frame(copied_panel, style="Panel.TFrame")
        copied_header.pack(fill="x", pady=(0, 8))
        ttk.Label(
            copied_header, text="Copied records · drag to reorder", font=("", 11, "bold")
        ).pack(side="left")
        ttk.Button(
            copied_header,
            text="Save as…",
            command=self.save_copied_records,
        ).pack(side="right")
        ttk.Button(
            copied_header,
            text="Clear",
            command=self._clear_copied_records,
        ).pack(side="right")
        ttk.Button(
            copied_header,
            text="Remove selected",
            command=self._remove_selected_records,
        ).pack(side="right", padx=(0, 8))

        delta_controls = ttk.Frame(copied_panel, style="Panel.TFrame")
        delta_controls.pack(fill="x", pady=(0, 8))
        self.copied_expand_button = ttk.Button(
            delta_controls,
            text="Expand all",
            command=lambda: self._toggle_tree_expansion(
                self.copied_tree, self.copied_expand_button
            ),
        )
        self.copied_expand_button.pack(side="left")
        self.delta_var = tk.StringVar(value="0.1")
        delta_spinbox = ttk.Spinbox(
            delta_controls,
            from_=0.0,
            to=86400.0,
            increment=0.1,
            width=9,
            textvariable=self.delta_var,
            command=self._apply_timestamp_delta,
        )
        delta_spinbox.pack(side="right")
        ttk.Label(delta_controls, text="Timestamp interval (seconds)").pack(
            side="right", padx=(0, 8)
        )
        delta_spinbox.bind("<Return>", self._apply_timestamp_delta)
        delta_spinbox.bind("<FocusOut>", self._apply_timestamp_delta)
        self.copied_tree = self._create_record_tree(copied_panel, selectmode="extended")
        self.copied_tree.bind("<ButtonPress-1>", self._start_reorder)
        self.copied_tree.bind("<B1-Motion>", self._update_drop_indicator)
        self.copied_tree.bind("<ButtonRelease-1>", self._finish_reorder)
        self.copied_tree.bind("<Double-1>", self._begin_value_edit)
        self.copied_tree.bind("<Button-3>", self._show_record_context_menu)
        self._drop_indicator = tk.Frame(
            self.copied_tree.master,
            bg=ACCENT,
            height=2,
            borderwidth=0,
            highlightthickness=0,
        )

        self.status_label = ttk.Label(self.root, text="No file loaded", style="Muted.TLabel")
        self.status_label.pack(anchor="w", padx=20, pady=(0, 12))

    def _create_record_tree(
        self, parent: ttk.Frame, *, selectmode: str
    ) -> ttk.Treeview:
        tree_frame = ttk.Frame(parent, style="Panel.TFrame")
        tree_frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(
            tree_frame,
            columns=("key", "value"),
            show="tree headings",
            selectmode=selectmode,
        )
        tree.heading("#0", text="Record")
        tree.heading("key", text="Flattened key")
        tree.heading("value", text="Value")
        tree.column("#0", width=145, minwidth=100, stretch=False)
        tree.column("key", width=165, minwidth=100, stretch=False)
        tree.column("value", width=220, minwidth=120)
        tree_y_scroll = ttk.Scrollbar(
            tree_frame, orient="vertical", command=tree.yview
        )
        tree_x_scroll = ttk.Scrollbar(
            tree_frame, orient="horizontal", command=tree.xview
        )
        tree.configure(
            yscrollcommand=tree_y_scroll.set,
            xscrollcommand=tree_x_scroll.set,
        )
        tree.tag_configure("selected-key-record", background="#292d37")
        tree.bind(
            "<<TreeviewSelect>>",
            lambda _event: self._highlight_selected_key_records(tree),
        )
        tree.bind(
            "<<TreeviewOpen>>",
            lambda _event: self._sync_tree_expansion_button(tree),
        )
        tree.bind(
            "<<TreeviewClose>>",
            lambda _event: self._sync_tree_expansion_button(tree),
        )
        tree.grid(row=0, column=0, sticky="nsew")
        tree_y_scroll.grid(row=0, column=1, sticky="ns")
        tree_x_scroll.grid(row=1, column=0, sticky="ew")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)
        return tree

    @staticmethod
    def _set_tree_expanded(tree: ttk.Treeview, expanded: bool) -> None:
        for record in tree.get_children():
            tree.item(record, open=expanded)

    def _toggle_tree_expansion(
        self, tree: ttk.Treeview, button: ttk.Button
    ) -> None:
        records = tree.get_children()
        expanded = bool(records) and all(
            tree.item(record, "open") for record in records
        )
        next_expanded = not expanded
        self._set_tree_expanded(tree, next_expanded)
        button.configure(text="Collapse all" if next_expanded else "Expand all")

    def _sync_tree_expansion_button(self, tree: ttk.Treeview) -> None:
        button = (
            self.source_expand_button
            if tree is self.source_tree
            else self.copied_expand_button
        )
        records = tree.get_children()
        expanded = bool(records) and all(
            tree.item(record, "open") for record in records
        )
        button.configure(text="Collapse all" if expanded else "Expand all")

    @staticmethod
    def _highlight_selected_key_records(tree: ttk.Treeview) -> None:
        selected_key_records = {
            tree.parent(item)
            for item in tree.selection()
            if tree.parent(item)
        }
        for record in tree.get_children():
            tags = tuple(
                tag
                for tag in tree.item(record, "tags")
                if tag != "selected-key-record"
            )
            if record in selected_key_records:
                tags += ("selected-key-record",)
            tree.item(record, tags=tags)
