from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import zlib

from .data import (
    flatten_dictionary_items,
    parse_dictionaries,
    parse_edited_value,
    sort_dictionaries_by_timestamp,
    serialize_dictionaries,
    timestamp_sort_key,
)
from .project_session import parse_session, serialize_session
from .theme import load_themes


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
        self._source_items: dict[str, tuple[int, tuple[object, ...]]] = {}
        self._working_items: dict[str, tuple[int, tuple[object, ...]]] = {}
        self._active_editor: tk.Entry | None = None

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
        style.configure(
            "TButton",
            background=colors["button"],
            foreground=colors["foreground"],
            padding=(10, 6),
        )
        style.map("TButton", background=[("active", colors["button_active"])])
        style.configure(
            "Treeview",
            background=colors["panel"],
            fieldbackground=colors["panel"],
            foreground=colors["foreground"],
            rowheight=25,
            borderwidth=0,
        )
        style.map(
            "Treeview",
            background=[("selected", colors["selection"])],
            foreground=[("selected", colors["foreground"])],
        )
        style.configure(
            "Treeview.Heading",
            background=colors["heading"],
            foreground=colors["foreground"],
            padding=(7, 6),
        )
        self.root.configure(bg=colors["background"])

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
        ttk.Label(
            right,
            text="Editable copy · timeline",
            font=("TkDefaultFont", 11, "bold"),
        ).pack(anchor="w", pady=(0, 8))
        self.source_tree = self._create_tree(left)
        self.working_tree = self._create_tree(right)
        self.working_tree.bind("<Double-1>", self._begin_edit)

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

    @staticmethod
    def _create_tree(parent: ttk.Frame) -> ttk.Treeview:
        frame = ttk.Frame(parent, style="Panel.TFrame")
        frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(frame, columns=("key", "value"), show="tree headings")
        tree.heading("#0", text="Dictionary")
        tree.heading("key", text="Key")
        tree.heading("value", text="Value")
        tree.column("#0", width=135, minwidth=90, stretch=False)
        tree.column("key", width=220, minwidth=110, stretch=False)
        tree.column("value", width=250, minwidth=100)
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        tree.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        return tree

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
        self.path_label.configure(text=str(path))
        self._refresh_trees()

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
        self.path_label.configure(text=f"Read-only source: {path}")
        self._populate_tree(self.source_tree, self._source, self._source_items)

    def clear_source(self) -> None:
        self._source.clear()
        self._populate_tree(self.source_tree, self._source, self._source_items)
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
        self.path_label.configure(text=f"Session: {selected}")
        self._refresh_trees()

    def _refresh_trees(self) -> None:
        self._populate_tree(self.source_tree, self._source, self._source_items)
        self._populate_tree(self.working_tree, self._working, self._working_items)

    def _populate_tree(
        self,
        tree: ttk.Treeview,
        dictionaries: list[dict[object, object]],
        item_paths: dict[str, tuple[int, tuple[object, ...]]],
    ) -> None:
        tree.delete(*tree.get_children())
        item_paths.clear()
        ordered_dictionaries = sort_dictionaries_by_timestamp(dictionaries)
        for index, dictionary in ordered_dictionaries:
            record = tree.insert(
                "",
                "end",
                text=f"{dictionary['timestamp']} · Dictionary {index + 1}",
                values=("", "{...}"),
                open=True,
            )
            for path, value in flatten_dictionary_items(dictionary):
                item = tree.insert(
                    record,
                    "end",
                    text="",
                    values=(self._format_key_path(path), repr(value)),
                )
                item_paths[item] = (index, path)

    @staticmethod
    def _format_key_path(path: tuple[object, ...]) -> str:
        if all(
            isinstance(key, str) and key and "." not in key
            for key in path
        ):
            return ".".join(path)
        return " / ".join(repr(key) for key in path)

    def _begin_edit(self, event: tk.Event) -> None:
        tree = self.working_tree
        item = tree.identify_row(event.y)
        column = tree.identify_column(event.x)
        bounds = tree.bbox(item, column) if item else ()
        if column != "#2" or not item or item not in self._working_items or not bounds:
            return

        editor = tk.Entry(
            tree,
            bg=self.themes[self.current_theme]["panel"],
            fg=self.themes[self.current_theme]["foreground"],
            insertbackground=self.themes[self.current_theme]["accent"],
            selectbackground=self.themes[self.current_theme]["selection"],
            relief="solid",
            borderwidth=1,
        )
        self._active_editor = editor
        editor.insert(0, tree.set(item, "value"))
        editor.select_range(0, tk.END)
        editor.place(x=bounds[0], y=bounds[1], width=bounds[2], height=bounds[3])
        editor.bind(
            "<Return>",
            lambda _event: self._finish_edit(item, editor, commit=True),
        )
        editor.bind(
            "<Escape>",
            lambda _event: self._finish_edit(item, editor, commit=False),
        )
        editor.bind(
            "<FocusOut>",
            lambda _event: self._finish_edit(item, editor, commit=True),
        )
        editor.focus_set()

    def _finish_edit(
        self, item: str, editor: tk.Entry, *, commit: bool
    ) -> str:
        if self._active_editor is not editor:
            return "break"
        self._active_editor = None
        if commit and item in self._working_items:
            record_index, path = self._working_items[item]
            edited_value = parse_edited_value(editor.get())
            if path == ("timestamp",):
                try:
                    timestamp_sort_key(edited_value)
                except ValueError as error:
                    messagebox.showerror(
                        "Invalid timestamp", str(error), parent=self.root
                    )
                    editor.destroy()
                    return "break"
            parent = self._working[record_index]
            for key in path[:-1]:
                parent = parent[key]
            parent[path[-1]] = edited_value
            self._refresh_trees()
        editor.destroy()
        return "break"


def main() -> None:
    root = tk.Tk()
    DictionaryViewer(root)
    root.mainloop()


if __name__ == "__main__":
    main()
