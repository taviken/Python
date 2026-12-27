"""Unit and GUI smoke tests for dict_viewer."""

from __future__ import annotations

import os
import tempfile
import tkinter as tk
import unittest

from dict_viewer.app import DictViewerApp
from dict_viewer.data_loader import (
    discover_paths,
    format_value,
    get_by_path,
    load_file,
    make_sort_key,
    matches_query,
    parse_text,
    summarize_value,
)

HERE = os.path.dirname(os.path.abspath(__file__))


class TestDataLoader(unittest.TestCase):
    def test_sample_files_load_cleanly(self) -> None:
        expected = {
            "data1.txt": 3,
            "data2.txt": 3,
            "data3.txt": 5,
            "large.txt": 50000,
        }
        for name, count in expected.items():
            path = os.path.join(HERE, name)
            res = load_file(path)
            self.assertEqual(len(res.records), count, msg=name)
            self.assertEqual(res.errors, [], msg=name)
            self.assertFalse(res.is_single_document, msg=name)
            self.assertEqual(res.format_detected, "python-lines", msg=name)

    def test_sort_data2_by_nested_event_id(self) -> None:
        res = load_file(os.path.join(HERE, "data2.txt"))
        ids_before = [get_by_path(r, "event.id") for r in res.records]
        self.assertEqual(ids_before, [2, 1, 3])
        sorted_records = sorted(res.records, key=make_sort_key("event.id"))
        ids_after = [get_by_path(r, "event.id") for r in sorted_records]
        self.assertEqual(ids_after, [1, 2, 3])

    def test_parse_single_dict_and_multiline(self) -> None:
        text = "{\n  'a': 1,\n  'b': {'nested': [10, 20, 30]},\n}"
        res = parse_text(text)
        self.assertTrue(res.is_single_document)
        self.assertEqual(res.format_detected, "python-object")
        self.assertEqual(res.records[0]["b"]["nested"], [10, 20, 30])

    def test_parse_json_and_jsonl(self) -> None:
        json_res = parse_text('{"name": "alice", "active": true, "meta": null}')
        self.assertTrue(json_res.is_single_document)
        self.assertEqual(json_res.format_detected, "json-object")
        self.assertTrue(json_res.records[0]["active"])
        self.assertIsNone(json_res.records[0]["meta"])

        jsonl_res = parse_text('{"id": 1}\n{"id": 2}\n{"id": 3}\n')
        self.assertFalse(jsonl_res.is_single_document)
        self.assertEqual(jsonl_res.format_detected, "jsonl")
        self.assertEqual(len(jsonl_res.records), 3)

    def test_parse_with_invalid_line_records_warning(self) -> None:
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as fh:
            fh.write("{'id': 1}\nnot valid\n{'id': 2}\n")
            tmp_path = fh.name
        try:
            res = load_file(tmp_path)
            self.assertEqual(len(res.records), 2)
            self.assertEqual(len(res.errors), 1)
            self.assertEqual(res.errors[0].line_number, 2)
        finally:
            os.unlink(tmp_path)

    def test_discover_paths_and_search(self) -> None:
        res = load_file(os.path.join(HERE, "data3.txt"))
        paths = discover_paths(res.records)
        self.assertIn("timestamp", paths)
        self.assertIn("event.id", paths)
        self.assertIn("event.payload.foo", paths)
        self.assertIn("event.payload.bar", paths)

        hits = [r for r in res.records if matches_query(r, "3", key_path="event.id")]
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["event"]["id"], 3)

        self.assertTrue(matches_query(res.records[0], "BAZ", case_sensitive=False))
        self.assertFalse(matches_query(res.records[0], "BAZ", case_sensitive=True))

    def test_format_and_summarize(self) -> None:
        sample = {"a": 1, "b": {"c": "hello"}}
        s = summarize_value(sample)
        self.assertIn("a: 1", s)
        self.assertIn("b: {...}", s)
        self.assertIn('"c": "hello"', format_value(sample, mode="json"))
        self.assertIn("'c': 'hello'", format_value(sample, mode="python"))


class TestDictViewerGUI(unittest.TestCase):
    def setUp(self) -> None:
        self.root = tk.Tk()
        self.root.withdraw()

    def tearDown(self) -> None:
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def test_load_single_dict_and_lazy_expand(self) -> None:
        data = {"user": {"name": "Ada", "scores": [10, 20]}, "flag": True}
        app = DictViewerApp(self.root, initial_data=data, title="Test")
        self.root.update_idletasks()

        roots = app._tree.get_children("")
        self.assertEqual(len(roots), 2)
        user_id = roots[0]
        # Before expanding, only placeholder child exists.
        self.assertEqual(len(app._tree.get_children(user_id)), 1)
        self.assertEqual(app._tree.item(app._tree.get_children(user_id)[0], "text"), "Loading...")

        # Expand lazily.
        app._ensure_children_loaded(user_id)
        children = app._tree.get_children(user_id)
        self.assertEqual([app._tree.item(c, "text") for c in children], ["name", "scores"])

    def test_load_large_file_paginated_filter_and_sort(self) -> None:
        res = load_file(os.path.join(HERE, "large.txt"))
        app = DictViewerApp(self.root)
        app._apply_load_result(res, elapsed_ms=100.0)
        self.root.update_idletasks()

        # Default page size 500 -> only 500 top-level rows inserted into Treeview.
        self.assertEqual(len(app._tree.get_children("")), 500)
        self.assertEqual(app._total_pages(), 100)

        # Jump to page 2 (index 1).
        app._go_to_page(1)
        first_row_text = app._tree.item(app._tree.get_children("")[0], "text")
        self.assertEqual(first_row_text, "[500]")

        # Filter by exact event.id
        app._key_filter_var.set("event.id")
        app._search_var.set("49999")
        app._apply_filter_and_sort(reset_page=True)
        self.assertEqual(len(app._filtered_indices), 1)
        self.assertEqual(app._filtered_indices[0], 49999)

        # Clear and sort descending by event.id
        app._clear_search()
        app._sort_field_var.set("event.id")
        app._toggle_sort_dir()
        first_sorted = app._tree.item(app._tree.get_children("")[0], "text")
        self.assertEqual(first_sorted, "[49999]")

    def test_async_file_open(self) -> None:
        app = DictViewerApp(self.root)
        app.open_file(os.path.join(HERE, "data2.txt"))
        # Pump Tk event loop until worker finishes (max ~3s).
        for _ in range(100):
            self.root.update()
            if not app._loading and len(app._records) == 3:
                break
            self.root.after(20)
        self.assertFalse(app._loading)
        self.assertEqual(len(app._records), 3)
        self.assertEqual(len(app._tree.get_children("")), 3)


if __name__ == "__main__":
    unittest.main()
