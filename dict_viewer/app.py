from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import zlib

from .data import (
    flatten_dictionary_items,
    group_dictionaries_by_timestamp,
    move_dictionary_to_group,
    move_timestamp_group,
    parse_dictionaries,
    parse_edited_value,
    sort_dictionaries_by_timestamp,
    serialize_dictionaries,
    timestamp_sort_key,
)
from .project_session import parse_session, serialize_session
from .theme import load_themes


SOURCE_PAGE_SIZE = 50
TIMELINE_GROUPS_PER_PAGE = 20
DICTIONARIES_PER_GROUP_PAGE = 10


class DictionaryViewer:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Dictionary Viewer")
        self.root.geometry("1100x680")
        self.root.minsize(760, 420)

        self.themes = load_themes()
        self.current_theme = next(iter(self.themes))
        self._source: list[dict[object, object]] = []
        self._working: list[dict[object, object]] = []
        self._source_sorted: list[tuple[int, dict[object, object]]] = []
        self._working_groups: list[
            tuple[float, list[tuple[int, dict[object, object]]]]
        ] = []
        self._source_page = 0
        self._working_page = 0
        self._group_child_pages: dict[float, int] = {}
        self._active_editor: tk.Entry | None = None
        self._dragged_group: list[dict[object, object]] | None = None
        self._dragged_record: dict[object, object] | None = None
        self._dragged_card: ttk.Frame | None = None
        self._drag_placeholder: ttk.Frame | None = None
        self._drag_placeholder_parent: ttk.Frame | None = None
        self._drag_ghost: tk.Toplevel | None = None
        self._drag_kind: str | None = None
        self._drag_target_group: ttk.Frame | None = None
        self._drag_origin_y = 0
        self._drag_active = False
        self._rendered_groups: list[
            tuple[ttk.Frame, ttk.Frame, list[dict[object, object]], int]
        ] = []
        self._rendered_group_children: dict[
            ttk.Frame, list[tuple[ttk.Frame, dict[object, object]]]
        ] = {}
        self._rendered_group_child_offsets: dict[ttk.Frame, int] = {}
        self._rendered_group_pagers: dict[ttk.Frame, ttk.Frame] = {}
        self._timeline_markers: list[
            tuple[tk.Canvas, ttk.Frame, ttk.Frame, object]
        ] = []

        self._configure_style()
        self._build_layout()

    def _configure_style(self) -> None:
        colors = self.themes[self.current_theme]
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(
            ".",
            background=colors["background"],
            foreground=colors["foreground"],
            fieldbackground=colors["panel"],
            bordercolor=colors["border"],
            font=("TkDefaultFont", 10),
        )
        style.configure("TFrame", background=colors["background"])
        style.configure("Panel.TFrame", background=colors["panel"])
        style.configure(
            "TLabel",
            background=colors["background"],
            foreground=colors["foreground"],
        )
        style.configure("Muted.TLabel", foreground=colors["muted"])
        style.configure(
            "TButton",
            background=colors["button"],
            foreground=colors["foreground"],
            padding=(10, 6),
        )
        style.map("TButton", background=[("active", colors["button_active"])])
        style.configure(
            "Card.TFrame",
            background=colors["panel"],
            bordercolor=colors["border"],
            relief="solid",
            borderwidth=2,
            padding=12,
        )
        style.configure(
            "NestedCard.TFrame",
            background=colors["panel"],
            bordercolor=colors["border"],
            relief="solid",
            borderwidth=2,
            padding=10,
        )
        style.configure("CardRow.TFrame", background=colors["panel"])
        style.configure(
            "DropPlaceholder.TFrame",
            background=colors["selection"],
            bordercolor=colors["accent"],
            relief="solid",
            borderwidth=2,
        )
        style.configure(
            "DropPlaceholder.TLabel",
            background=colors["selection"],
            foreground=colors["foreground"],
            padding=8,
        )
        style.configure("CardHeader.TFrame", background=colors["heading"])
        style.configure(
            "CardHeader.TLabel",
            background=colors["heading"],
            foreground=colors["foreground"],
            padding=8,
        )
        style.configure(
            "CardKey.TLabel",
            background=colors["panel"],
            foreground=colors["muted"],
        )
        style.configure(
            "CardValue.TLabel",
            background=colors["panel"],
            foreground=colors["foreground"],
        )
        self.root.configure(bg=colors["background"])
        if hasattr(self, "source_canvas"):
            self.source_canvas.configure(bg=colors["panel"])
            self.working_canvas.configure(bg=colors["panel"])
            for marker, group_card, header, timestamp in self._timeline_markers:
                marker.configure(bg=colors["panel"])
                self._draw_timeline_marker(
                    marker, group_card, header, timestamp
                )

    def _build_layout(self) -> None:
        self.theme_var = tk.StringVar(value=self.current_theme)
        menubar = tk.Menu(self.root)
        file_menu = tk.Menu(menubar, tearoff=False)
        file_menu.add_command(label="Open project session…", command=self.open_session)
        file_menu.add_command(label="Save project session…", command=self.save_session)
        file_menu.add_separator()
        file_menu.add_command(label="Open dictionaries…", command=self.open_file)
        file_menu.add_command(
            label="Save edited dictionaries as…", command=self.save_file
        )
        menubar.add_cascade(label="File", menu=file_menu)
        settings_menu = tk.Menu(menubar, tearoff=False)
        self.theme_menu = tk.Menu(settings_menu, tearoff=False)
        settings_menu.add_cascade(label="Theme", menu=self.theme_menu)
        settings_menu.add_separator()
        settings_menu.add_command(label="Reload themes", command=self._reload_themes)
        menubar.add_cascade(label="Settings", menu=settings_menu)
        self.root.configure(menu=menubar)
        self._populate_theme_menu()

        header = ttk.Frame(self.root, padding=(16, 12))
        header.pack(fill="x")
        ttk.Label(
            header, text="Dictionary Viewer", font=("TkDefaultFont", 16, "bold")
        ).pack(side="left")
        ttk.Button(header, text="Open…", command=self.open_file).pack(
            side="right", padx=(8, 0)
        )
        ttk.Button(header, text="Save as…", command=self.save_file).pack(side="right")

        self.path_label = ttk.Label(
            self.root,
            text="Open a text file with one Python dictionary per line",
            foreground=self.themes[self.current_theme]["muted"],
        )
        self.path_label.pack(anchor="w", padx=16, pady=(0, 10))

        panes = ttk.Panedwindow(self.root, orient="horizontal")
        panes.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        left = ttk.Frame(panes, style="Panel.TFrame", padding=10)
        right = ttk.Frame(panes, style="Panel.TFrame", padding=10)
        panes.add(left, weight=1)
        panes.add(right, weight=1)

        source_header = ttk.Frame(left, style="Panel.TFrame")
        source_header.pack(fill="x", pady=(0, 8))
        ttk.Label(
            source_header,
            text="Source · read only · timeline",
            font=("TkDefaultFont", 11, "bold"),
        ).pack(side="left")
        ttk.Button(source_header, text="Clear", command=self.clear_source).pack(
            side="right"
        )
        ttk.Button(
            source_header, text="Import…", command=self.import_source_file
        ).pack(side="right", padx=(0, 8))
        source_navigation = ttk.Frame(left, style="Panel.TFrame")
        source_navigation.pack(fill="x", pady=(0, 8))
        self.source_previous_button = ttk.Button(
            source_navigation,
            text="Previous",
            command=lambda: self._change_source_page(-1),
        )
        self.source_previous_button.pack(side="left")
        self.source_page_label = ttk.Label(source_navigation, style="Muted.TLabel")
        self.source_page_label.pack(side="left", padx=8)
        self.source_next_button = ttk.Button(
            source_navigation,
            text="Next",
            command=lambda: self._change_source_page(1),
        )
        self.source_next_button.pack(side="left")

        working_header = ttk.Frame(right, style="Panel.TFrame")
        working_header.pack(fill="x", pady=(0, 8))
        ttk.Label(
            working_header,
            text="Editable timeline · timestamp groups",
            font=("TkDefaultFont", 11, "bold"),
        ).pack(side="left")
        self.working_previous_button = ttk.Button(
            working_header,
            text="Previous",
            command=lambda: self._change_working_page(-1),
        )
        self.working_previous_button.pack(side="right")
        self.working_page_label = ttk.Label(
            working_header, style="Muted.TLabel", anchor="e"
        )
        self.working_page_label.pack(side="right", padx=8)
        self.working_next_button = ttk.Button(
            working_header,
            text="Next",
            command=lambda: self._change_working_page(1),
        )
        self.working_next_button.pack(side="right")
        self.source_canvas, self.source_cards = self._create_card_list(left)
        self.working_canvas, self.working_cards = self._create_card_list(right)
        self._update_source_page_controls()
        self._update_working_page_controls()

    def _populate_theme_menu(self) -> None:
        self.theme_menu.delete(0, tk.END)
        for theme_name in self.themes:
            self.theme_menu.add_radiobutton(
                label=theme_name,
                variable=self.theme_var,
                value=theme_name,
                command=self._select_theme,
            )

    def _select_theme(self) -> None:
        selected = self.theme_var.get()
        if selected in self.themes:
            self.current_theme = selected
            self._configure_style()
            self.path_label.configure(foreground=self.themes[selected]["muted"])

    def _reload_themes(self) -> None:
        try:
            themes = load_themes()
        except ValueError as error:
            messagebox.showerror("Could not reload themes", str(error), parent=self.root)
            return

        self.themes = themes
        if self.current_theme not in themes:
            self.current_theme = next(iter(themes))
        self.theme_var.set(self.current_theme)
        self._populate_theme_menu()
        self._select_theme()

    def _create_card_list(self, parent: ttk.Frame) -> tuple[tk.Canvas, ttk.Frame]:
        frame = ttk.Frame(parent, style="Panel.TFrame")
        frame.pack(fill="both", expand=True)
        canvas = tk.Canvas(
            frame,
            bg=self.themes[self.current_theme]["panel"],
            highlightthickness=0,
            borderwidth=0,
        )
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        cards = ttk.Frame(canvas, style="Panel.TFrame")
        window = canvas.create_window((0, 0), window=cards, anchor="nw")
        cards.bind(
            "<Configure>",
            lambda _event: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(window, width=event.width),
        )
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        return canvas, cards

    def open_file(self) -> None:
        selected = filedialog.askopenfilename(
            title="Open dictionary file",
            filetypes=(("Text files", "*.txt *.dict *.pydata"), ("All files", "*")),
        )
        if not selected:
            return
        path = Path(selected)
        try:
            dictionaries = parse_dictionaries(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, ValueError) as error:
            messagebox.showerror("Could not open file", str(error), parent=self.root)
            return

        self._source = dictionaries
        self._working = deepcopy(dictionaries)
        self._source_page = 0
        self._working_page = 0
        self._group_child_pages.clear()
        self.path_label.configure(text=str(path))
        self._refresh_cards()

    def import_source_file(self) -> None:
        selected = filedialog.askopenfilename(
            title="Import read-only source",
            filetypes=(("Text files", "*.txt *.dict *.pydata"), ("All files", "*")),
        )
        if not selected:
            return
        path = Path(selected)
        try:
            dictionaries = parse_dictionaries(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, ValueError) as error:
            messagebox.showerror("Could not import source", str(error), parent=self.root)
            return

        self._source = dictionaries
        self._source_page = 0
        self._source_sorted = sort_dictionaries_by_timestamp(dictionaries)
        self.path_label.configure(text=f"Read-only source: {path}")
        self._render_source_page()

    def clear_source(self) -> None:
        self._source.clear()
        self._source_sorted.clear()
        self._source_page = 0
        self._render_source_page()
        self.path_label.configure(text="Read-only source cleared")

    def save_file(self) -> None:
        if not self._working:
            messagebox.showinfo("Nothing to save", "Open a dictionary file first.", parent=self.root)
            return
        selected = filedialog.asksaveasfilename(
            title="Save edited dictionaries",
            defaultextension=".txt",
            filetypes=(("Text files", "*.txt"), ("All files", "*")),
        )
        if not selected:
            return
        try:
            Path(selected).write_text(
                serialize_dictionaries(self._working), encoding="utf-8"
            )
        except (OSError, UnicodeError, ValueError) as error:
            messagebox.showerror("Could not save file", str(error), parent=self.root)
            return
        self.path_label.configure(text=f"Saved: {selected}")

    def save_session(self) -> None:
        selected = filedialog.asksaveasfilename(
            title="Save project session",
            defaultextension=".ndvp",
            filetypes=(("Dictionary Viewer project sessions", "*.ndvp"), ("All files", "*")),
        )
        if not selected:
            return
        try:
            Path(selected).write_bytes(serialize_session(self._source, self._working))
        except (OSError, TypeError, ValueError, zlib.error) as error:
            messagebox.showerror("Could not save project session", str(error), parent=self.root)
            return
        self.path_label.configure(text=f"Session saved: {selected}")

    def open_session(self) -> None:
        selected = filedialog.askopenfilename(
            title="Open project session",
            filetypes=(("Dictionary Viewer project sessions", "*.ndvp"), ("All files", "*")),
        )
        if not selected:
            return
        try:
            source, working = parse_session(Path(selected).read_bytes())
        except (OSError, ValueError) as error:
            messagebox.showerror("Could not open project session", str(error), parent=self.root)
            return

        self._source = source
        self._working = working
        self._source_page = 0
        self._working_page = 0
        self._group_child_pages.clear()
        self.path_label.configure(text=f"Session: {selected}")
        self._refresh_cards()

    def _refresh_cards(self) -> None:
        self._source_sorted = sort_dictionaries_by_timestamp(self._source)
        self._working_groups = group_dictionaries_by_timestamp(self._working)
        self._render_source_page()
        self._render_working_page()

    def _change_source_page(self, delta: int) -> None:
        self._source_page += delta
        self._render_source_page()

    def _change_working_page(self, delta: int) -> None:
        self._working_page += delta
        self._render_working_page()

    def _change_group_child_page(self, group_key: float, delta: int) -> None:
        current_page = self._group_child_pages.get(group_key, 0)
        self._group_child_pages[group_key] = max(0, current_page + delta)
        self._render_working_page()

    def _create_group_child_pager(
        self,
        group_card: ttk.Frame,
        group_key: float,
        page: int,
        page_count: int,
        dictionary_count: int,
    ) -> ttk.Frame:
        pager = ttk.Frame(group_card, style="CardRow.TFrame")
        pager.pack(fill="x", pady=(8, 0))
        previous = ttk.Button(
            pager,
            text="Previous",
            command=lambda: self._change_group_child_page(group_key, -1),
            state="normal" if page else "disabled",
        )
        previous.pack(side="left")
        first = page * DICTIONARIES_PER_GROUP_PAGE + 1
        last = min(first + DICTIONARIES_PER_GROUP_PAGE - 1, dictionary_count)
        ttk.Label(
            pager,
            text=f"Dictionaries {first}-{last} of {dictionary_count} · Page {page + 1}/{page_count}",
            style="Muted.TLabel",
        ).pack(side="left", padx=8)
        next_button = ttk.Button(
            pager,
            text="Next",
            command=lambda: self._change_group_child_page(group_key, 1),
            state="normal" if page + 1 < page_count else "disabled",
        )
        next_button.pack(side="left")
        return pager

    @staticmethod
    def _page_label(page: int, page_size: int, item_count: int, noun: str) -> str:
        page_count = max(1, (item_count + page_size - 1) // page_size)
        if item_count:
            first = page * page_size + 1
            last = min(first + page_size - 1, item_count)
            return f"{noun} {first}-{last} of {item_count} · Page {page + 1}/{page_count}"
        return f"0 {noun.lower()} · Page 1/1"

    def _update_source_page_controls(self) -> None:
        page_count = max(
            1, (len(self._source_sorted) + SOURCE_PAGE_SIZE - 1) // SOURCE_PAGE_SIZE
        )
        self._source_page = min(max(0, self._source_page), page_count - 1)
        self.source_page_label.configure(
            text=self._page_label(
                self._source_page,
                SOURCE_PAGE_SIZE,
                len(self._source_sorted),
                "Dictionaries",
            )
        )
        self.source_previous_button.configure(
            state="normal" if self._source_page else "disabled"
        )
        self.source_next_button.configure(
            state="normal" if self._source_page + 1 < page_count else "disabled"
        )

    def _update_working_page_controls(self) -> None:
        page_count = max(
            1,
            (len(self._working_groups) + TIMELINE_GROUPS_PER_PAGE - 1)
            // TIMELINE_GROUPS_PER_PAGE,
        )
        self._working_page = min(max(0, self._working_page), page_count - 1)
        self.working_page_label.configure(
            text=self._page_label(
                self._working_page,
                TIMELINE_GROUPS_PER_PAGE,
                len(self._working_groups),
                "Groups",
            )
        )
        self.working_previous_button.configure(
            state="normal" if self._working_page else "disabled"
        )
        self.working_next_button.configure(
            state="normal" if self._working_page + 1 < page_count else "disabled"
        )

    def _render_source_page(self) -> None:
        self._update_source_page_controls()
        for child in self.source_cards.winfo_children():
            child.destroy()

        first = self._source_page * SOURCE_PAGE_SIZE
        for index, dictionary in self._source_sorted[first : first + SOURCE_PAGE_SIZE]:
            self._create_dictionary_card(
                self.source_cards, index, dictionary, editable=False, nested=False
            )

    def _render_working_page(self) -> None:
        self._update_working_page_controls()
        for child in self.working_cards.winfo_children():
            child.destroy()
        self._rendered_groups.clear()
        self._rendered_group_children.clear()
        self._rendered_group_child_offsets.clear()
        self._rendered_group_pagers.clear()
        self._timeline_markers.clear()

        valid_group_keys = {key for key, _entries in self._working_groups}
        self._group_child_pages = {
            key: page
            for key, page in self._group_child_pages.items()
            if key in valid_group_keys
        }
        first_group = self._working_page * TIMELINE_GROUPS_PER_PAGE
        visible_groups = self._working_groups[
            first_group : first_group + TIMELINE_GROUPS_PER_PAGE
        ]
        for local_index, (group_key, entries) in enumerate(visible_groups):
            group_index = first_group + local_index
            group = [dictionary for _index, dictionary in entries]
            row = ttk.Frame(self.working_cards, style="Panel.TFrame")
            row.pack(fill="x")
            marker = tk.Canvas(
                row,
                width=145,
                bg=self.themes[self.current_theme]["panel"],
                highlightthickness=0,
                borderwidth=0,
            )
            marker.pack(side="left", fill="y")
            group_card = ttk.Frame(row, style="Card.TFrame")
            group_card.pack(side="left", fill="x", expand=True, padx=(0, 3), pady=8)
            self._rendered_groups.append((row, group_card, group, group_index))
            header = ttk.Frame(group_card, style="CardHeader.TFrame")
            header.pack(fill="x")
            timestamp = group[0]["timestamp"]
            self._timeline_markers.append((marker, group_card, header, timestamp))
            marker.bind(
                "<Configure>",
                lambda _event, canvas=marker, card=group_card, title=header, value=timestamp: self._draw_timeline_marker(
                    canvas, card, title, value
                ),
            )
            row.bind(
                "<Configure>",
                lambda _event, canvas=marker, card=group_card, title=header, value=timestamp: self._draw_timeline_marker(
                    canvas, card, title, value
                ),
            )
            count_label = "dictionary" if len(group) == 1 else "dictionaries"
            ttk.Label(
                header,
                text=f"{len(group)} {count_label}",
                style="CardHeader.TLabel",
            ).pack(side="left", fill="x", expand=True)
            move_handle = ttk.Label(
                header,
                text="Move group",
                style="CardHeader.TLabel",
                cursor="fleur",
            )
            move_handle.pack(side="right")
            move_handle.bind(
                "<ButtonPress-1>",
                lambda event, records=group, frame=row: self._start_group_drag(
                    event, records, frame
                ),
            )
            move_handle.bind("<B1-Motion>", self._update_card_drag)
            move_handle.bind("<ButtonRelease-1>", self._finish_card_drag)

            child_page_count = max(
                1,
                (len(entries) + DICTIONARIES_PER_GROUP_PAGE - 1)
                // DICTIONARIES_PER_GROUP_PAGE,
            )
            child_page = min(
                max(0, self._group_child_pages.get(group_key, 0)),
                child_page_count - 1,
            )
            self._group_child_pages[group_key] = child_page
            child_start = child_page * DICTIONARIES_PER_GROUP_PAGE
            visible_entries = entries[
                child_start : child_start + DICTIONARIES_PER_GROUP_PAGE
            ]
            group_children = []
            for index, dictionary in visible_entries:
                child_card = self._create_dictionary_card(
                    group_card,
                    index,
                    dictionary,
                    editable=True,
                    nested=True,
                    group_card=group_card,
                )
                group_children.append((child_card, dictionary))
            self._rendered_group_children[group_card] = group_children
            self._rendered_group_child_offsets[group_card] = child_start
            if child_page_count > 1:
                self._rendered_group_pagers[group_card] = (
                    self._create_group_child_pager(
                        group_card,
                        group_key,
                        child_page,
                        child_page_count,
                        len(entries),
                    )
                )

    def _create_dictionary_card(
        self,
        container: ttk.Frame,
        index: int,
        dictionary: dict[object, object],
        *,
        editable: bool,
        nested: bool,
        group_card: ttk.Frame | None = None,
    ) -> ttk.Frame:
        card = ttk.Frame(
            container,
            style="NestedCard.TFrame" if nested else "Card.TFrame",
        )
        card.pack(fill="x", padx=6 if nested else 3, pady=6 if nested else 8)
        header = ttk.Frame(card, style="CardHeader.TFrame")
        header.pack(fill="x")
        title = (
            f"Dictionary {index + 1}"
            if nested
            else f"{dictionary['timestamp']} · Dictionary {index + 1}"
        )
        ttk.Label(
            header,
            text=title,
            style="CardHeader.TLabel",
        ).pack(side="left", fill="x", expand=True)
        if editable and nested and group_card is not None:
            move_handle = ttk.Label(
                header,
                text="Move",
                style="CardHeader.TLabel",
                cursor="fleur",
            )
            move_handle.pack(side="right")
            move_handle.bind(
                "<ButtonPress-1>",
                lambda event, item=dictionary, frame=card, parent=group_card: self._start_dictionary_drag(
                    event, item, frame, parent
                ),
            )
            move_handle.bind("<B1-Motion>", self._update_card_drag)
            move_handle.bind("<ButtonRelease-1>", self._finish_card_drag)

        for path, value in flatten_dictionary_items(dictionary):
            row = ttk.Frame(card, style="CardRow.TFrame")
            row.pack(fill="x", pady=(6, 0))
            ttk.Label(
                row,
                text=self._format_key_path(path),
                style="CardKey.TLabel",
                anchor="nw",
                wraplength=150,
            ).grid(row=0, column=0, sticky="new", padx=(2, 10))
            value_label = ttk.Label(
                row,
                text=repr(value),
                style="CardValue.TLabel",
                anchor="nw",
                justify="left",
                wraplength=200,
            )
            value_label.grid(row=0, column=1, sticky="new", padx=(0, 2))
            row.columnconfigure(0, weight=1, minsize=100)
            row.columnconfigure(1, weight=2)
            if editable:
                value_label.bind(
                    "<Double-1>",
                    lambda event, item=dictionary, item_path=path, label=value_label: self._begin_edit(
                        event, item, item_path, label
                    ),
                )
        return card

    def _draw_timeline_marker(
        self,
        marker: tk.Canvas,
        group_card: ttk.Frame,
        header: ttk.Frame,
        timestamp: object,
    ) -> None:
        width = marker.winfo_width()
        height = marker.winfo_height()
        if width <= 1 or height <= 1:
            return
        x = width - 14
        y = group_card.winfo_y() + header.winfo_height() / 2
        colors = self.themes[self.current_theme]
        marker.delete("all")
        marker.create_line(x, 0, x, height, fill=colors["accent"], width=2)
        marker.create_text(
            x - 10,
            y,
            text=str(timestamp),
            anchor="e",
            width=max(40, x - 22),
            fill=colors["foreground"],
            font=("TkDefaultFont", 9),
            justify="right",
        )
        marker.create_oval(
            x - 6,
            y - 6,
            x + 6,
            y + 6,
            fill=colors["accent"],
            outline=colors["background"],
            width=2,
        )

    def _start_group_drag(
        self,
        event: tk.Event,
        group: list[dict[object, object]],
        card: ttk.Frame,
    ) -> None:
        self._start_drag(event, card, kind="group", group=group)

    def _start_dictionary_drag(
        self,
        event: tk.Event,
        dictionary: dict[object, object],
        card: ttk.Frame,
        group_card: ttk.Frame,
    ) -> None:
        self._start_drag(
            event,
            card,
            kind="dictionary",
            dictionary=dictionary,
            group_card=group_card,
        )

    def _start_drag(
        self,
        event: tk.Event,
        card: ttk.Frame,
        *,
        kind: str,
        group: list[dict[object, object]] | None = None,
        dictionary: dict[object, object] | None = None,
        group_card: ttk.Frame | None = None,
    ) -> None:
        self._drag_kind = kind
        self._dragged_group = group
        self._dragged_record = dictionary
        self._dragged_card = card
        self._drag_target_group = group_card
        self._drag_origin_y = event.y_root
        self._drag_active = False

    def _update_card_drag(self, event: tk.Event) -> None:
        if self._dragged_card is None:
            return
        if not self._drag_active and abs(event.y_root - self._drag_origin_y) >= 5:
            self._drag_active = True
            self._create_drop_placeholder(
                self._dragged_card.master, self._dragged_card.winfo_height()
            )
            self._position_drop_placeholder(self._dragged_card.master, self._dragged_card)
            self._dragged_card.pack_forget()
            colors = self.themes[self.current_theme]
            self._drag_ghost = tk.Toplevel(self.root)
            self._drag_ghost.overrideredirect(True)
            self._drag_ghost.configure(bg=colors["accent"])
            if self._drag_kind == "group" and self._dragged_group is not None:
                preview = (
                    f"Timestamp group · {self._dragged_group[0]['timestamp']} "
                    f"· {len(self._dragged_group)} dictionaries"
                )
            elif self._dragged_record is not None:
                preview = f"Dictionary · {self._dragged_record['timestamp']}"
            else:
                preview = "Dictionary"
            tk.Label(
                self._drag_ghost,
                text=preview,
                bg=colors["selection"],
                fg=colors["foreground"],
                padx=12,
                pady=8,
                borderwidth=2,
                relief="solid",
            ).pack(padx=2, pady=2)

        if self._drag_active:
            if self._drag_ghost is not None:
                self._drag_ghost.geometry(f"+{event.x_root + 12}+{event.y_root + 12}")
            if self._drag_kind == "group":
                self._position_group_placeholder(event.y_root)
            else:
                self._position_dictionary_placeholder(event.x_root, event.y_root)

    def _create_drop_placeholder(
        self, parent: ttk.Frame, height: int
    ) -> None:
        self._drag_placeholder = ttk.Frame(
            parent,
            style="DropPlaceholder.TFrame",
            height=height,
        )
        self._drag_placeholder.pack_propagate(False)
        ttk.Label(
            self._drag_placeholder,
            text="Drop here",
            style="DropPlaceholder.TLabel",
            anchor="center",
        ).pack(fill="both", expand=True)
        self._drag_placeholder_parent = parent

    def _position_drop_placeholder(
        self, parent: ttk.Frame, before: ttk.Widget | None
    ) -> None:
        placeholder = self._drag_placeholder
        if placeholder is None:
            return
        placeholder.pack_forget()
        if before is None:
            placeholder.pack(fill="x", padx=3, pady=5)
        else:
            placeholder.pack(fill="x", padx=3, pady=5, before=before)

    def _position_group_placeholder(self, pointer_y: int) -> None:
        if self._drag_placeholder_parent is not self.working_cards:
            if self._drag_placeholder is not None:
                self._drag_placeholder.destroy()
            self._create_drop_placeholder(
                self.working_cards,
                self._dragged_card.winfo_height() if self._dragged_card else 40,
            )
        cards = [
            row
            for row, _group_card, _group, _group_index in self._rendered_groups
            if row is not self._dragged_card
        ]
        target = next(
            (
                card
                for card in cards
                if pointer_y < card.winfo_rooty() + card.winfo_height() / 2
            ),
            None,
        )
        self._position_drop_placeholder(self.working_cards, target)

    def _position_dictionary_placeholder(self, pointer_x: int, pointer_y: int) -> None:
        target_group = next(
            (
                group_card
                for row, group_card, _records, _group_index in self._rendered_groups
                if row.winfo_rootx() <= pointer_x
                <= row.winfo_rootx() + row.winfo_width()
                and row.winfo_rooty() <= pointer_y
                <= row.winfo_rooty() + row.winfo_height()
            ),
            None,
        )
        if target_group is None:
            if self._drag_placeholder is not None:
                self._drag_placeholder.destroy()
            self._drag_placeholder = None
            self._drag_placeholder_parent = None
            self._drag_target_group = None
            return

        children = [
            card
            for card, _dictionary in self._rendered_group_children[target_group]
            if card is not self._dragged_card
        ]
        target = next(
            (
                card
                for card in children
                if pointer_y < card.winfo_rooty() + card.winfo_height() / 2
            ),
            self._rendered_group_pagers.get(target_group),
        )
        if self._drag_placeholder_parent is not target_group:
            if self._drag_placeholder is not None:
                self._drag_placeholder.destroy()
            self._create_drop_placeholder(
                target_group,
                self._dragged_card.winfo_height() if self._dragged_card else 40,
            )
        self._position_drop_placeholder(target_group, target)
        self._drag_target_group = target_group

    def _finish_card_drag(self, event: tk.Event) -> None:
        changed = False
        if self._drag_active and self._drag_placeholder is not None:
            groups = self._working_groups
            if self._drag_kind == "group" and self._dragged_group is not None:
                target_index = (
                    self._working_page * TIMELINE_GROUPS_PER_PAGE
                    + self.working_cards.pack_slaves().index(self._drag_placeholder)
                )
                target_index = min(target_index, len(groups) - 1)
                source_index = next(
                    index
                    for index, (_key, entries) in enumerate(groups)
                    if len(entries) == len(self._dragged_group)
                    and all(
                        dictionary is dragged
                        for (_entry_index, dictionary), dragged in zip(
                            entries, self._dragged_group
                        )
                    )
                )
                if source_index != target_index:
                    self._working = move_timestamp_group(
                        self._working, source_index, target_index
                    )
                    changed = True
            elif (
                self._drag_kind == "dictionary"
                and self._dragged_record is not None
                and self._drag_target_group is not None
            ):
                target_group_index = next(
                    group_index
                    for _row, group_card, _records, group_index in self._rendered_groups
                    if group_card is self._drag_target_group
                )
                target_dictionary_index = (
                    self._drag_target_group.pack_slaves().index(self._drag_placeholder)
                    - 1
                    + self._rendered_group_child_offsets[self._drag_target_group]
                )
                source_group_index, source_dictionary_index = next(
                    (group_index, dictionary_index)
                    for group_index, (_key, entries) in enumerate(groups)
                    for dictionary_index, (_record_index, dictionary) in enumerate(
                        entries
                    )
                    if dictionary is self._dragged_record
                )
                self._working = move_dictionary_to_group(
                    self._working,
                    source_group_index,
                    source_dictionary_index,
                    target_group_index,
                    target_dictionary_index,
                )
                changed = True

        if self._drag_placeholder is not None:
            self._drag_placeholder.destroy()
        if self._drag_ghost is not None:
            self._drag_ghost.destroy()
        if changed or self._drag_active:
            self._refresh_cards()
        self._dragged_group = None
        self._dragged_record = None
        self._dragged_card = None
        self._drag_placeholder = None
        self._drag_placeholder_parent = None
        self._drag_ghost = None
        self._drag_kind = None
        self._drag_target_group = None
        self._drag_active = False

    @staticmethod
    def _format_key_path(path: tuple[object, ...]) -> str:
        if all(
            isinstance(key, str) and key and "." not in key
            for key in path
        ):
            return ".".join(path)
        return " / ".join(repr(key) for key in path)

    def _begin_edit(
        self,
        _event: tk.Event,
        dictionary: dict[object, object],
        path: tuple[object, ...],
        value_label: ttk.Label,
    ) -> None:
        parent_frame = value_label.master
        editor = tk.Entry(
            parent_frame,
            bg=self.themes[self.current_theme]["panel"],
            fg=self.themes[self.current_theme]["foreground"],
            insertbackground=self.themes[self.current_theme]["accent"],
            selectbackground=self.themes[self.current_theme]["selection"],
            relief="solid",
            borderwidth=1,
        )
        self._active_editor = editor
        editor.insert(0, value_label.cget("text"))
        editor.select_range(0, tk.END)
        editor.place(
            x=value_label.winfo_x(),
            y=value_label.winfo_y(),
            width=value_label.winfo_width(),
            height=value_label.winfo_height(),
        )
        editor.bind(
            "<Return>",
            lambda _event: self._finish_edit(
                editor, dictionary, path, commit=True
            ),
        )
        editor.bind(
            "<Escape>",
            lambda _event: self._finish_edit(
                editor, dictionary, path, commit=False
            ),
        )
        editor.bind(
            "<FocusOut>",
            lambda _event: self._finish_edit(
                editor, dictionary, path, commit=True
            ),
        )
        editor.focus_set()

    def _finish_edit(
        self,
        editor: tk.Entry,
        dictionary: dict[object, object],
        path: tuple[object, ...],
        *,
        commit: bool,
    ) -> str:
        if self._active_editor is not editor:
            return "break"
        self._active_editor = None
        edited_value = parse_edited_value(editor.get())
        if commit:
            if path == ("timestamp",):
                try:
                    timestamp_sort_key(edited_value)
                except ValueError as error:
                    messagebox.showerror(
                        "Invalid timestamp", str(error), parent=self.root
                    )
                    editor.destroy()
                    return "break"
            parent = dictionary
            for key in path[:-1]:
                parent = parent[key]
            parent[path[-1]] = edited_value
        editor.destroy()
        if commit:
            self._refresh_cards()
        return "break"


def main() -> None:
    root = tk.Tk()
    DictionaryViewer(root)
    root.mainloop()


if __name__ == "__main__":
    main()
