from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .data import parse_dictionaries, parse_edited_value, serialize_dictionaries


BACKGROUND = "#17191f"
PANEL = "#20232b"
FOREGROUND = "#e6e8ed"
ACCENT = "#7aa2f7"


class DictionaryViewer:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Dictionary Viewer")
        self.root.geometry("1100x680")
        self.root.minsize(760, 420)
        self.root.configure(bg=BACKGROUND)

        self._source: list[dict[object, object]] = []
        self._working: list[dict[object, object]] = []
        self._source_items: dict[str, tuple[int, tuple[object, ...]]] = {}
        self._working_items: dict[str, tuple[int, tuple[object, ...]]] = {}
        self._active_editor: tk.Entry | None = None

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
        style.configure(
            "TButton", background="#303541", foreground=FOREGROUND, padding=(10, 6)
        )
        style.map("TButton", background=[("active", "#3b4252")])
        style.configure(
            "Treeview",
            background=PANEL,
            fieldbackground=PANEL,
            foreground=FOREGROUND,
            rowheight=25,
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
            padding=(7, 6),
        )

    def _build_layout(self) -> None:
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
            foreground="#a3a9b5",
        )
        self.path_label.pack(anchor="w", padx=16, pady=(0, 10))

        panes = ttk.Panedwindow(self.root, orient="horizontal")
        panes.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        left = ttk.Frame(panes, style="Panel.TFrame", padding=10)
        right = ttk.Frame(panes, style="Panel.TFrame", padding=10)
        panes.add(left, weight=1)
        panes.add(right, weight=1)

        ttk.Label(left, text="Source · read only", font=("TkDefaultFont", 11, "bold")).pack(
            anchor="w", pady=(0, 8)
        )
        ttk.Label(right, text="Editable copy", font=("TkDefaultFont", 11, "bold")).pack(
            anchor="w", pady=(0, 8)
        )
        self.source_tree = self._create_tree(left)
        self.working_tree = self._create_tree(right)
        self.working_tree.bind("<Double-1>", self._begin_edit)

    @staticmethod
    def _create_tree(parent: ttk.Frame) -> ttk.Treeview:
        frame = ttk.Frame(parent, style="Panel.TFrame")
        frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(frame, columns=("value",), show="tree headings")
        tree.heading("#0", text="Key")
        tree.heading("value", text="Value")
        tree.column("#0", width=180, minwidth=90)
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
        for index, dictionary in enumerate(dictionaries):
            record = tree.insert(
                "", "end", text=f"Dictionary {index + 1}", values=("{...}",), open=True
            )
            for key, value in dictionary.items():
                self._insert_value(tree, record, index, (key,), key, value, item_paths)

    def _insert_value(
        self,
        tree: ttk.Treeview,
        parent: str,
        record_index: int,
        path: tuple[object, ...],
        key: object,
        value: object,
        item_paths: dict[str, tuple[int, tuple[object, ...]]],
    ) -> None:
        display_value = "{...}" if isinstance(value, dict) else repr(value)
        item = tree.insert(parent, "end", text=repr(key), values=(display_value,))
        item_paths[item] = (record_index, path)
        if isinstance(value, dict):
            for child_key, child_value in value.items():
                self._insert_value(
                    tree,
                    item,
                    record_index,
                    (*path, child_key),
                    child_key,
                    child_value,
                    item_paths,
                )
            tree.item(item, open=True)

    def _begin_edit(self, event: tk.Event) -> None:
        tree = self.working_tree
        item = tree.identify_row(event.y)
        column = tree.identify_column(event.x)
        bounds = tree.bbox(item, column) if item else ()
        if column != "#1" or not item or item not in self._working_items or not bounds:
            return

        editor = tk.Entry(
            tree,
            bg=PANEL,
            fg=FOREGROUND,
            insertbackground=ACCENT,
            selectbackground="#39445c",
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
            parent = self._working[record_index]
            for key in path[:-1]:
                parent = parent[key]
            parent[path[-1]] = parse_edited_value(editor.get())
            self._refresh_trees()
        editor.destroy()
        return "break"


def main() -> None:
    root = tk.Tk()
    DictionaryViewer(root)
    root.mainloop()


if __name__ == "__main__":
    main()
