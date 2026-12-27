"""Unit and GUI smoke tests for dual-pane dict_viewer."""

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
    parse_editor_value,
    parse_text,
    save_file,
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

    def test_parse_editor_value_modes(self) -> None:
        self.assertEqual(parse_editor_value("hello world", "str"), "hello world")
        self.assertEqual(parse_editor_value("42", "int"), 42)
        self.assertEqual(parse_editor_value("0x10", "int"), 16)
        self.assertAlmostEqual(parse_editor_value("3.5", "float"), 3.5)
        self.assertIs(parse_editor_value("true", "bool"), True)
        self.assertIs(parse_editor_value("False", "bool"), False)
        self.assertIsNone(parse_editor_value("anything", "None"))
        self.assertEqual(parse_editor_value("{'k': 1}", "dict"), {"k": 1})
        self.assertEqual(parse_editor_value("[1, 2]", "list"), [1, 2])
        self.assertEqual(parse_editor_value("(1, 2)", "tuple"), (1, 2))
        self.assertEqual(parse_editor_value('{"ok": true}', "json"), {"ok": True})
        self.assertEqual(parse_editor_value("{'x': 9}", "auto"), {"x": 9})
        with self.assertRaises(ValueError):
            parse_editor_value("not_a_number", "int")
        with self.assertRaises(ValueError):
            parse_editor_value("[1, 2]", "dict")
        with self.assertRaises(ValueError):
            parse_editor_value("unquoted invalid literal", "auto")

    def test_save_file_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            # python-lines
            records = [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]
            p_txt = os.path.join(tmpdir, "out.txt")
            fmt = save_file(p_txt, records, is_single_document=False, format_hint="python-lines")
            self.assertEqual(fmt, "python-lines")
            self.assertEqual(load_file(p_txt).records, records)

            # jsonl
            p_jsonl = os.path.join(tmpdir, "out.jsonl")
            fmt = save_file(p_jsonl, records, is_single_document=False)
            self.assertEqual(fmt, "jsonl")
            self.assertEqual(load_file(p_jsonl).records, records)

            # json-object
            doc = {"a": 1, "nested": {"x": [1, 2]}}
            p_json = os.path.join(tmpdir, "doc.json")
            fmt = save_file(p_json, [doc], is_single_document=True)
            self.assertEqual(fmt, "json-object")
            loaded = load_file(p_json)
            self.assertTrue(loaded.is_single_document)
            self.assertEqual(loaded.records[0], doc)


class TestDualPaneGUI(unittest.TestCase):
    def setUp(self) -> None:
        self.root = tk.Tk()
        self.root.withdraw()

    def tearDown(self) -> None:
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def test_reference_is_read_only_and_lazy_expands(self) -> None:
        data = {"user": {"name": "Ada", "scores": [10, 20]}, "flag": True}
        app = DictViewerApp(self.root, initial_data=data, title="Test")
        self.root.update_idletasks()

        self.assertTrue(app.ref_pane.read_only)
        self.assertFalse(app.editor_pane.read_only)

        roots = app.ref_pane._tree.get_children("")
        self.assertEqual(len(roots), 2)
        user_id = roots[0]
        self.assertEqual(len(app.ref_pane._tree.get_children(user_id)), 1)
        self.assertEqual(
            app.ref_pane._tree.item(app.ref_pane._tree.get_children(user_id)[0], "text"),
            "Loading...",
        )
        app.ref_pane._ensure_children_loaded(user_id)
        children = app.ref_pane._tree.get_children(user_id)
        self.assertEqual([app.ref_pane._tree.item(c, "text") for c in children], ["name", "scores"])

    def test_copy_from_reference_does_not_mutate_reference(self) -> None:
        data = {"event": {"id": 1, "label": "orig"}}
        app = DictViewerApp(self.root, initial_data=data)
        self.root.update_idletasks()

        app.ref_pane.send_all_to_editor()
        self.root.update_idletasks()
        self.assertTrue(app.editor_pane.is_dirty)

        # Expand editor's event dict and edit label
        ed_root = app.editor_pane._tree.get_children("")[0]
        app.editor_pane._ensure_children_loaded(ed_root)
        app.editor_pane._tree.item(ed_root, open=True)
        label_id = app.editor_pane._tree.get_children(ed_root)[1]
        app.editor_pane._tree.selection_set(label_id)
        app.editor_pane._on_tree_select(None)  # type: ignore[arg-type]

        app.editor_pane._edit_text.delete("1.0", tk.END)
        app.editor_pane._edit_text.insert("1.0", "modified")
        self.assertTrue(app.editor_pane.apply_edit())

        # Editor updated, Reference untouched
        self.assertEqual(app.editor_pane._records[0]["event"]["label"], "modified")
        self.assertEqual(app.ref_pane._records[0]["event"]["label"], "orig")

    def test_editor_rename_delete_and_save(self) -> None:
        app = DictViewerApp(self.root)
        with tempfile.TemporaryDirectory() as tmpdir:
            file_path = os.path.join(tmpdir, "sample.txt")
            with open(file_path, "w", encoding="utf-8") as fh:
                fh.write("{'id': 1, 'name': 'alpha', 'extra': 'drop_me'}\n")
                fh.write("{'id': 2, 'name': 'beta', 'extra': 'keep_me'}\n")

            res = load_file(file_path)
            app.editor_pane._apply_load_result(res, elapsed_ms=1.0)
            self.root.update_idletasks()
            self.assertFalse(app.editor_pane.is_dirty)

            # Expand [0], rename 'name' -> 'title' and change value
            rec0 = app.editor_pane._tree.get_children("")[0]
            app.editor_pane._ensure_children_loaded(rec0)
            app.editor_pane._tree.item(rec0, open=True)
            children = app.editor_pane._tree.get_children(rec0)
            name_id, extra_id = children[1], children[2]

            app.editor_pane._tree.selection_set(name_id)
            app.editor_pane._on_tree_select(None)  # type: ignore[arg-type]
            app.editor_pane._key_var.set("title")
            app.editor_pane._edit_text.delete("1.0", tk.END)
            app.editor_pane._edit_text.insert("1.0", "alpha-updated")
            self.assertTrue(app.editor_pane.apply_edit())
            self.assertTrue(app.editor_pane.is_dirty)
            self.assertEqual(app.editor_pane._records[0]["title"], "alpha-updated")
            self.assertNotIn("name", app.editor_pane._records[0])

            # Delete 'extra' from [0]
            app.editor_pane._tree.selection_set(extra_id)
            app.editor_pane._on_tree_select(None)  # type: ignore[arg-type]
            app.editor_pane.delete_selected()
            self.assertNotIn("extra", app.editor_pane._records[0])

            # Save back and reload to verify persistence
            self.assertTrue(app.editor_pane.save())
            self.assertFalse(app.editor_pane.is_dirty)
            reloaded = load_file(file_path)
            self.assertEqual(reloaded.records[0], {"id": 1, "title": "alpha-updated"})
            self.assertEqual(reloaded.records[1], {"id": 2, "name": "beta", "extra": "keep_me"})

    def test_editor_blocks_immutable_tuple_child(self) -> None:
        app = DictViewerApp(self.root)
        app.editor_pane.load_data({"coords": (10, 20)})
        self.root.update_idletasks()
        coords_id = app.editor_pane._tree.get_children("")[0]
        app.editor_pane._ensure_children_loaded(coords_id)
        item0_id = app.editor_pane._tree.get_children(coords_id)[0]
        app.editor_pane._tree.selection_set(item0_id)
        app.editor_pane._on_tree_select(None)  # type: ignore[arg-type]
        self.assertFalse(app.editor_pane.apply_edit())

    def test_large_file_paginated_in_reference_pane(self) -> None:
        res = load_file(os.path.join(HERE, "large.txt"))
        app = DictViewerApp(self.root)
        app.ref_pane._apply_load_result(res, elapsed_ms=100.0)
        self.root.update_idletasks()

        self.assertEqual(len(app.ref_pane._tree.get_children("")), 500)
        self.assertEqual(app.ref_pane._total_pages(), 100)
        app.ref_pane._go_to_page(1)
        self.assertEqual(app.ref_pane._tree.item(app.ref_pane._tree.get_children("")[0], "text"), "[500]")

        app.ref_pane._key_filter_var.set("event.id")
        app.ref_pane._search_var.set("49999")
        app.ref_pane._apply_filter_and_sort(reset_page=True)
        self.assertEqual(app.ref_pane._filtered_indices, [49999])

        app.ref_pane._clear_search()
        app.ref_pane._sort_field_var.set("event.id")
        app.ref_pane._toggle_sort_dir()
        self.assertEqual(app.ref_pane._tree.item(app.ref_pane._tree.get_children("")[0], "text"), "[49999]")

    def test_async_import_both_panes_independently(self) -> None:
        app = DictViewerApp(self.root)
        app.ref_pane.open_file(os.path.join(HERE, "data1.txt"))
        app.editor_pane.open_file(os.path.join(HERE, "data2.txt"))
        for _ in range(100):
            self.root.update()
            if (
                not app.ref_pane._loading
                and not app.editor_pane._loading
                and len(app.ref_pane._records) == 3
                and len(app.editor_pane._records) == 3
            ):
                break
            self.root.after(20)
        self.assertEqual(app.ref_pane._source_name, "data1.txt")
        self.assertEqual(app.editor_pane._source_name, "data2.txt")
        self.assertEqual(get_by_path(app.ref_pane._records[0], "event.id"), 1)
        self.assertEqual(get_by_path(app.editor_pane._records[0], "event.id"), 2)


if __name__ == "__main__":
    unittest.main()
