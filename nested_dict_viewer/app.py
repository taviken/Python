from copy import deepcopy
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from .data import (
    TIMESTAMP_KEY,
    Record,
    copied_key_name,
    matching_keys,
    parse_edited_value,
    parse_key_filter_query,
    parse_project,
    parse_records,
    record_matches_key_filter,
    rename_flattened_key,
    resequence_timestamps,
    serialize_project,
    serialize_records,
    unflatten_dict,
    update_filter_history,
)


BACKGROUND = "#17191f"
PANEL = "#20232b"
FOREGROUND = "#e6e8ed"
MUTED = "#a3a9b5"
ACCENT = "#7aa2f7"


class NestedDictViewer:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Nested Dictionary Viewer")
        self.root.geometry("1280x720")
        self.root.minsize(880, 500)
        self.root.configure(bg=BACKGROUND)

        self._source_records: dict[str, tuple[int, Record]] = {}
        self._loaded_records: list[tuple[int, Record]] = []
        self._all_source_keys: set[str] = set()
        self._active_key_filter: tuple[str, str, object] | None = None
        self._filter_history: list[str] = []
        self._copied_fields: dict[str, dict[str, object]] = {}
        self._copied_line_numbers: dict[str, int] = {}
        self._timestamp_anchors: dict[str, datetime] = {}
        self._record_clipboard: tuple[int, dict[str, object]] | None = None
        self._field_clipboard: tuple[str, object] | None = None
        self._timestamp_origin: datetime | None = None
        self._drag_item: str | None = None
        self._active_value_editor: tk.Entry | None = None

        self._configure_style()
        self._build_layout()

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
        ttk.Button(
            source_controls,
            text="Expand all",
            command=lambda: self._set_tree_expanded(self.source_tree, True),
        ).pack(side="left")
        ttk.Button(
            source_controls,
            text="Collapse all",
            command=lambda: self._set_tree_expanded(self.source_tree, False),
        ).pack(side="left", padx=(8, 0))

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
        ttk.Button(
            delta_controls,
            text="Expand all",
            command=lambda: self._set_tree_expanded(self.copied_tree, True),
        ).pack(side="left")
        ttk.Button(
            delta_controls,
            text="Collapse all",
            command=lambda: self._set_tree_expanded(self.copied_tree, False),
        ).pack(side="left", padx=(8, 0))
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
            Path(selected).write_text(
                serialize_project(project),
                encoding="utf-8",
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
            project = parse_project(Path(selected).read_text(encoding="utf-8"))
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
        self._update_status()

    def _clear_copied_records(self) -> None:
        self.copied_tree.delete(*self.copied_tree.get_children())
        self._copied_fields.clear()
        self._copied_line_numbers.clear()
        self._timestamp_anchors.clear()
        self._timestamp_origin = None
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

    def _update_status(self) -> None:
        record_count = len(self._source_records)
        copied_count = len(self.copied_tree.get_children())
        filter_hint = ""
        if self._active_key_filter is not None:
            key, operator, value = self._active_key_filter
            display_operator = "=" if operator == "==" else operator
            filter_hint = f" · Filter: {key} {display_operator} {value!r}"
        timestamp_hint = (
            " · Timestamps start at the first copied record"
            if self._timestamp_origin is not None
            else ""
        )
        self.status_label.configure(
            text=(
                f"{record_count} dictionaries · {copied_count} copied"
                " · Double-click a key or value to edit"
                f"{filter_hint}"
                f"{timestamp_hint}"
                " · Select and copy records, then drag to reorder"
            )
        )


def main() -> None:
    root = tk.Tk()
    NestedDictViewer(root)
    root.mainloop()


if __name__ == "__main__":
    main()
