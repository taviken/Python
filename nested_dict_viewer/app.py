import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .data import Record, parse_records


BACKGROUND = "#17191f"
PANEL = "#20232b"
FOREGROUND = "#e6e8ed"
MUTED = "#a3a9b5"
ACCENT = "#7aa2f7"


class NestedDictViewer:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Nested Dictionary Viewer")
        self.root.geometry("1050x680")
        self.root.minsize(720, 440)
        self.root.configure(bg=BACKGROUND)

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

        self.path_label = ttk.Label(
            self.root, text="Open a file containing one dictionary per line", style="Muted.TLabel"
        )
        self.path_label.pack(anchor="w", padx=20, pady=(0, 12))

        content = ttk.Panedwindow(self.root, orient="horizontal")
        content.pack(fill="both", expand=True, padx=20, pady=(0, 12))

        keys_panel = ttk.Frame(content, style="Panel.TFrame", padding=12)
        records_panel = ttk.Frame(content, style="Panel.TFrame", padding=12)
        content.add(keys_panel, weight=1)
        content.add(records_panel, weight=4)

        ttk.Label(keys_panel, text="All flattened keys", font=("", 11, "bold")).pack(
            anchor="w", pady=(0, 8)
        )
        key_list_frame = ttk.Frame(keys_panel, style="Panel.TFrame")
        key_list_frame.pack(fill="both", expand=True)
        self.key_list = tk.Listbox(
            key_list_frame,
            bg=PANEL,
            fg=FOREGROUND,
            selectbackground="#39445c",
            selectforeground=FOREGROUND,
            borderwidth=0,
            highlightthickness=0,
            activestyle="none",
            font=("TkFixedFont", 10),
        )
        key_scroll = ttk.Scrollbar(key_list_frame, orient="vertical", command=self.key_list.yview)
        self.key_list.configure(yscrollcommand=key_scroll.set)
        self.key_list.pack(side="left", fill="both", expand=True)
        key_scroll.pack(side="right", fill="y")

        ttk.Label(records_panel, text="Dictionary instances", font=("", 11, "bold")).pack(
            anchor="w", pady=(0, 8)
        )
        tree_frame = ttk.Frame(records_panel, style="Panel.TFrame")
        tree_frame.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(
            tree_frame,
            columns=("key", "value"),
            show="tree headings",
            selectmode="browse",
        )
        self.tree.heading("#0", text="Record")
        self.tree.heading("key", text="Flattened key")
        self.tree.heading("value", text="Value")
        self.tree.column("#0", width=170, minwidth=120, stretch=False)
        self.tree.column("key", width=230, minwidth=130, stretch=False)
        self.tree.column("value", width=360, minwidth=150)
        tree_y_scroll = ttk.Scrollbar(
            tree_frame, orient="vertical", command=self.tree.yview
        )
        tree_x_scroll = ttk.Scrollbar(
            tree_frame, orient="horizontal", command=self.tree.xview
        )
        self.tree.configure(
            yscrollcommand=tree_y_scroll.set,
            xscrollcommand=tree_x_scroll.set,
        )
        self.tree.grid(row=0, column=0, sticky="nsew")
        tree_y_scroll.grid(row=0, column=1, sticky="ns")
        tree_x_scroll.grid(row=1, column=0, sticky="ew")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)

        self.status_label = ttk.Label(self.root, text="No file loaded", style="Muted.TLabel")
        self.status_label.pack(anchor="w", padx=20, pady=(0, 12))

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
        key_count = len({key for record in records for key in record.fields})
        self.status_label.configure(
            text=f"{len(records)} dictionaries · {key_count} unique flattened keys"
        )

    def _show_records(self, records: list[Record]) -> None:
        self.key_list.delete(0, tk.END)
        self.tree.delete(*self.tree.get_children())
        all_keys = sorted({key for record in records for key in record.fields})
        for key in all_keys:
            self.key_list.insert(tk.END, key)

        for index, record in enumerate(records, start=1):
            parent = self.tree.insert(
                "",
                "end",
                text=f"Record {index} · line {record.line_number}",
                open=False,
            )
            for key, value in record.fields.items():
                self.tree.insert(
                    parent,
                    "end",
                    values=(key, repr(value)),
                )


def main() -> None:
    root = tk.Tk()
    NestedDictViewer(root)
    root.mainloop()


if __name__ == "__main__":
    main()
