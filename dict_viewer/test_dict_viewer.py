"""Unit and GUI smoke tests for dual-pane dict_viewer with grouped animated timeline."""

from __future__ import annotations

import os
import tempfile
import tkinter as tk
import unittest

from dict_viewer.app import DictViewerApp
from dict_viewer.data_loader import (
    delete_by_path,
    discover_paths,
    flatten_dict,
    format_value,
    get_by_path,
    group_records_by_timestamp,
    load_file,
    make_sort_key,
    matches_query,
    parse_editor_value,
    parse_text,
    parse_timestamp,
    save_file,
    set_by_path,
    summarize_value,
    timestamp_sort_key,
)
from dict_viewer.timeline_pane import _ease_out_cubic, _lerp_color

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

    def test_flatten_exclude_timestamp_and_nested_mutations(self) -> None:
        doc = {
            "timestamp": "2026-12-27T09:33:34.958636",
            "event": {"id": 1, "payload": {"foo": 42, "bar": "baz"}},
            "tags": ["a", {"nested": True}],
        }
        flat_no_ts = flatten_dict(doc, exclude_keys=("timestamp",))
        self.assertNotIn("timestamp", [k for k, _ in flat_no_ts])
        self.assertEqual(
            flat_no_ts,
            [
                ("event.id", 1),
                ("event.payload.foo", 42),
                ("event.payload.bar", "baz"),
                ("tags[0]", "a"),
                ("tags[1].nested", True),
            ],
        )

        set_by_path(doc, "event.payload.foo", 99)
        set_by_path(doc, "tags[1].nested", False)
        set_by_path(doc, "meta.note", "created")
        self.assertEqual(doc["event"]["payload"]["foo"], 99)
        self.assertIs(doc["tags"][1]["nested"], False)
        self.assertEqual(doc["meta"]["note"], "created")

        delete_by_path(doc, "event.payload.bar")
        self.assertNotIn("bar", doc["event"]["payload"])
        delete_by_path(doc, "tags[0]")
        self.assertEqual(len(doc["tags"]), 1)

    def test_group_records_by_timestamp(self) -> None:
        recs = [
            {"timestamp": "2026-12-27T09:33:34", "id": 1},
            {"timestamp": "2026-12-27T09:33:35", "id": 2},
            {"timestamp": "2026-12-27T09:33:34", "id": 3},
            {"timestamp": "2026-12-27T09:33:34.000000", "id": 4},
            {"id": 5},
        ]
        groups = group_records_by_timestamp(recs)
        self.assertEqual(len(groups), 3)
        self.assertEqual(groups[0][3], [0, 2, 3])
        self.assertEqual(groups[1][3], [1])
        self.assertEqual(groups[2][3], [4])
        self.assertEqual(groups[2][1], "(no timestamp)")

    def test_timestamp_parsing_and_sorting(self) -> None:
        self.assertIsNotNone(parse_timestamp("2026-12-27T09:33:34.958636"))
        self.assertIsNotNone(parse_timestamp("2026-12-27T09:33:34Z"))
        self.assertIsNotNone(parse_timestamp(1700000000))
        self.assertIsNone(parse_timestamp("not-a-timestamp"))
        self.assertIsNone(parse_timestamp(True))

        recs = [
            {"timestamp": "2026-12-27T09:33:36", "id": 3},
            {"id": 99},
            {"timestamp": "2026-12-27T09:33:34", "id": 1},
            {"timestamp": "bad", "id": 98},
            {"timestamp": "2026-12-27T09:33:35", "id": 2},
        ]
        ordered = sorted(recs, key=timestamp_sort_key)
        self.assertEqual([r["id"] for r in ordered], [1, 2, 3, 98, 99])

    def test_animation_math_helpers(self) -> None:
        self.assertAlmostEqual(_ease_out_cubic(0.0), 0.0)
        self.assertAlmostEqual(_ease_out_cubic(1.0), 1.0)
        self.assertGreater(_ease_out_cubic(0.5), 0.5)
        self.assertEqual(_lerp_color("#000000", "#ffffff", 0.0), "#000000")
        self.assertEqual(_lerp_color("#000000", "#ffffff", 1.0), "#ffffff")

    def test_sort_data2_by_nested_event_id(self) -> None:
        res = load_file(os.path.join(HERE, "data2.txt"))
        self.assertEqual([get_by_path(r, "event.id") for r in res.records], [2, 1, 3])
        sorted_records = sorted(res.records, key=make_sort_key("event.id"))
        self.assertEqual([get_by_path(r, "event.id") for r in sorted_records], [1, 2, 3])

    def test_parse_json_and_jsonl(self) -> None:
        json_res = parse_text('{"name": "alice", "active": true, "meta": null}')
        self.assertTrue(json_res.is_single_document)
        self.assertEqual(json_res.format_detected, "json-object")
        jsonl_res = parse_text('{"id": 1}\n{"id": 2}\n{"id": 3}\n')
        self.assertFalse(jsonl_res.is_single_document)
        self.assertEqual(len(jsonl_res.records), 3)

    def test_parse_editor_value_modes(self) -> None:
        self.assertEqual(parse_editor_value("hello world", "str"), "hello world")
        self.assertEqual(parse_editor_value("42", "int"), 42)
        self.assertIs(parse_editor_value("true", "bool"), True)
        self.assertIsNone(parse_editor_value("", "None"))
        self.assertEqual(parse_editor_value("{'k': 1}", "dict"), {"k": 1})
        with self.assertRaises(ValueError):
            parse_editor_value("not_a_number", "int")

    def test_discover_paths_and_search(self) -> None:
        res = load_file(os.path.join(HERE, "data3.txt"))
        paths = discover_paths(res.records)
        self.assertIn("event.id", paths)
        hits = [r for r in res.records if matches_query(r, "3", key_path="event.id")]
        self.assertEqual(len(hits), 1)
        self.assertIn("a: 1", summarize_value({"a": 1}))
        self.assertIn('"a": 1', format_value({"a": 1}, mode="json"))

    def test_save_file_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            records = [{"timestamp": "2026-12-27T09:33:34", "id": 1}]
            p_txt = os.path.join(tmpdir, "out.txt")
            save_file(p_txt, records, is_single_document=False, format_hint="python-lines")
            self.assertEqual(load_file(p_txt).records, records)


class TestGroupedAnimatedTimelineGUI(unittest.TestCase):
    def setUp(self) -> None:
        self.root = tk.Tk()
        self.root.withdraw()

    def tearDown(self) -> None:
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def test_groups_shared_timestamps_and_hides_timestamp_key(self) -> None:
        data = [
            {"timestamp": "2026-12-27T09:33:34", "event": {"id": 1, "msg": "first"}},
            {"timestamp": "2026-12-27T09:33:34", "event": {"id": 2, "msg": "second"}},
            {"timestamp": "2026-12-27T09:33:35", "event": {"id": 3, "msg": "third"}},
        ]
        app = DictViewerApp(self.root)
        app.editor_pane.load_data(data, source_name="grouped")
        self.root.update_idletasks()

        self.assertEqual(len(app.editor_pane._groups), 2)
        self.assertEqual(len(app.editor_pane._groups[0].cards), 2)
        self.assertEqual(len(app.editor_pane._groups[1].cards), 1)
        self.assertEqual(app.editor_pane._groups[0].count_text, "2 cards")
        self.assertEqual(app.editor_pane._groups[1].count_text, "1 card")

        # Ensure 'timestamp' is NOT shown as a displayed key in ANY card
        for cv in app.editor_pane._cards:
            self.assertNotIn("timestamp", cv.kv_rows)
            self.assertIn("event.id", cv.kv_rows)
            self.assertIn("event.msg", cv.kv_rows)

    def test_collapse_and_expand_group(self) -> None:
        data = [
            {"timestamp": "2026-12-27T09:33:34", "event": {"id": 1}},
            {"timestamp": "2026-12-27T09:33:34", "event": {"id": 2}},
            {"timestamp": "2026-12-27T09:33:35", "event": {"id": 3}},
        ]
        app = DictViewerApp(self.root)
        app.editor_pane.load_data(data)
        self.root.update_idletasks()

        g0_key = app.editor_pane._groups[0].group_key
        app.editor_pane.toggle_group_collapsed(g0_key, animate=False)
        self.assertEqual(len(app.editor_pane._groups[0].cards), 0)
        self.assertEqual(app.editor_pane._groups[0].chevron_text, "▸")
        self.assertEqual(len(app.editor_pane._cards), 1)

        app.editor_pane.toggle_group_collapsed(g0_key, animate=False)
        self.assertEqual(len(app.editor_pane._groups[0].cards), 2)
        self.assertEqual(app.editor_pane._groups[0].chevron_text, "▾")

    def test_move_card_across_and_within_groups(self) -> None:
        data = [
            {"timestamp": "2026-12-27T09:33:34", "event": {"id": 1}},
            {"timestamp": "2026-12-27T09:33:34", "event": {"id": 2}},
            {"timestamp": "2026-12-27T09:33:35", "event": {"id": 3}},
        ]
        app = DictViewerApp(self.root)
        app.editor_pane.load_data(data)
        self.root.update_idletasks()

        g0_key = app.editor_pane._groups[0].group_key
        g1_key = app.editor_pane._groups[1].group_key

        # Reorder within group 0: move card index 1 (id=2) before id=1
        self.assertTrue(app.editor_pane.move_card_to_group(1, g0_key, 0, animate=False))
        self.assertEqual([r["event"]["id"] for r in app.editor_pane._records[:2]], [2, 1])

        # Move card index 2 (id=3, t=35) into group 0 (t=34) -> updates its timestamp & merges into 1 group!
        self.assertTrue(app.editor_pane.move_card_to_group(2, g0_key, 1, animate=False))
        self.assertEqual(len(app.editor_pane._groups), 1)
        self.assertEqual(len(app.editor_pane._groups[0].cards), 3)
        self.assertEqual(
            [r["timestamp"] for r in app.editor_pane._records],
            ["2026-12-27T09:33:34", "2026-12-27T09:33:34", "2026-12-27T09:33:34"],
        )
        self.assertEqual([r["event"]["id"] for r in app.editor_pane._records], [2, 3, 1])
        self.assertNotEqual(g0_key, g1_key)

    def test_reorder_entire_group_with_and_without_ts_sync(self) -> None:
        data = [
            {"timestamp": "2026-12-27T09:33:34", "event": {"id": 1}},
            {"timestamp": "2026-12-27T09:33:34", "event": {"id": 2}},
            {"timestamp": "2026-12-27T09:33:35", "event": {"id": 3}},
        ]
        app = DictViewerApp(self.root)
        app.editor_pane.load_data(data)
        self.root.update_idletasks()

        # Move group 1 (id=3) above group 0 (id=1,2), preserving original timestamps
        self.assertTrue(app.editor_pane.reorder_group(1, 0, sync_timestamps=False, animate=False))
        self.assertEqual([r["event"]["id"] for r in app.editor_pane._records], [3, 1, 2])
        self.assertEqual(app.editor_pane._records[0]["timestamp"], "2026-12-27T09:33:35")
        self.assertEqual(app.editor_pane._records[1]["timestamp"], "2026-12-27T09:33:34")

        # Reload & move group 1 above group 0 WITH timestamp sync
        app.editor_pane.load_data(data)
        self.assertTrue(app.editor_pane.reorder_group(1, 0, sync_timestamps=True, animate=False))
        self.assertEqual([r["event"]["id"] for r in app.editor_pane._records], [3, 1, 2])
        self.assertEqual(app.editor_pane._records[0]["timestamp"], "2026-12-27T09:33:34")
        self.assertEqual(app.editor_pane._records[1]["timestamp"], "2026-12-27T09:33:35")
        self.assertEqual(app.editor_pane._records[2]["timestamp"], "2026-12-27T09:33:35")

    def test_add_card_to_group_and_edit_group_timestamp(self) -> None:
        data = [
            {"timestamp": "2026-12-27T09:33:34", "event": {"id": 1}},
            {"timestamp": "2026-12-27T09:33:35", "event": {"id": 2}},
        ]
        app = DictViewerApp(self.root)
        app.editor_pane.load_data(data)
        self.root.update_idletasks()

        g0_key = app.editor_pane._groups[0].group_key
        app.editor_pane.add_card_to_group(g0_key)
        self.assertEqual(len(app.editor_pane._records), 3)
        self.assertEqual(len(app.editor_pane._groups), 2)
        self.assertEqual(len(app.editor_pane._groups[0].cards), 2)
        self.assertEqual(app.editor_pane._records[2]["timestamp"], "2026-12-27T09:33:34")

        # Change card #1's timestamp to match group 0 -> merges all 3 into 1 group!
        app.editor_pane._select_card_and_field(1, None)
        app.editor_pane._edit_ts_var.set("2026-12-27T09:33:34")
        self.assertTrue(app.editor_pane.apply_timestamp_edit())
        self.assertEqual(len(app.editor_pane._groups), 1)
        self.assertEqual(len(app.editor_pane._groups[0].cards), 3)

    def test_edit_flattened_field_save_and_reference_isolation(self) -> None:
        res = load_file(os.path.join(HERE, "data1.txt"))
        app = DictViewerApp(self.root)
        app.ref_pane._apply_load_result(res, 1.0)
        app.ref_pane.send_all_to_editor()
        self.root.update_idletasks()

        app.editor_pane._select_card_and_field(0, "event.payload.foo")
        app.editor_pane._edit_text.delete("1.0", tk.END)
        app.editor_pane._edit_text.insert("1.0", "555")
        self.assertTrue(app.editor_pane.apply_edit())

        self.assertEqual(app.editor_pane._records[0]["event"]["payload"]["foo"], 555)
        self.assertEqual(app.ref_pane._records[0]["event"]["payload"]["foo"], 42)

        with tempfile.TemporaryDirectory() as tmpdir:
            p = os.path.join(tmpdir, "saved.txt")
            app.editor_pane._source_path = p
            self.assertTrue(app.editor_pane.save())
            self.assertEqual(load_file(p).records[0]["event"]["payload"]["foo"], 555)

    def test_large_file_pagination(self) -> None:
        res = load_file(os.path.join(HERE, "large.txt"))
        app = DictViewerApp(self.root)
        app.editor_pane._apply_load_result(res, 20.0)
        self.root.update_idletasks()
        self.assertEqual(len(app.editor_pane._groups), 50)
        self.assertEqual(len(app.editor_pane._cards), 50)
        self.assertEqual(app.editor_pane._total_pages(), 1000)

    def test_layout_and_pulse_animations_complete_cleanly(self) -> None:
        self.root.deiconify()
        app = DictViewerApp(self.root)
        app.editor_pane._anim_duration_ms = 60
        app.editor_pane.load_data(
            [
                {"timestamp": "2026-12-27T09:33:34", "event": {"id": 1}},
                {"timestamp": "2026-12-27T09:33:34", "event": {"id": 2}},
                {"timestamp": "2026-12-27T09:33:35", "event": {"id": 3}},
            ]
        )
        self.root.update()
        app.editor_pane.reorder_group(1, 0, animate=True)
        for _ in range(30):
            self.root.update()
            if app.editor_pane._anim_after_id is None and app.editor_pane._pulse_after_id is None:
                break
            self.root.after(15)
        self.assertIsNone(app.editor_pane._anim_after_id)
        self.assertIsNone(app.editor_pane._pulse_after_id)
        self.assertEqual([r["event"]["id"] for r in app.editor_pane._records], [3, 1, 2])

    def test_dark_and_light_theme_switching(self) -> None:
        app = DictViewerApp(self.root, theme="light")
        app.editor_pane.load_data([{"timestamp": "2026-12-27T09:33:34", "event": {"id": 1}}])
        self.root.update_idletasks()
        self.assertEqual(app._theme_name, "light")
        self.assertEqual(app.editor_pane._canvas.cget("bg"), "#eef2f6")

        app.toggle_theme()
        self.root.update_idletasks()
        self.assertEqual(app._theme_name, "dark")
        self.assertEqual(app.editor_pane._canvas.cget("bg"), "#12151a")
        self.assertEqual(app.editor_pane._edit_text.cget("bg"), "#14171c")
        self.assertEqual(app.ref_pane._detail_text.cget("bg"), "#1a1e25")

        app.set_theme("light")
        self.root.update_idletasks()
        self.assertEqual(app._theme_name, "light")
        self.assertEqual(app.editor_pane._canvas.cget("bg"), "#eef2f6")

    def test_hit_testing_and_fast_in_place_edit(self) -> None:
        res = load_file(os.path.join(HERE, "large.txt"))
        app = DictViewerApp(self.root)
        app.editor_pane._page_size_var.set("500")
        app.editor_pane._apply_load_result(res, 1.0)
        self.root.update_idletasks()

        app.editor_pane._select_card_and_field(0, "event.payload.foo")
        app.editor_pane._edit_text.delete("1.0", tk.END)
        app.editor_pane._edit_text.insert("1.0", "12345")
        self.assertTrue(app.editor_pane.apply_edit())
        self.assertEqual(app.editor_pane._records[0]["event"]["payload"]["foo"], 12345)

        gv0 = app.editor_pane._groups[0]
        kind, payload = app.editor_pane._hit_test(app.editor_pane._GROUP_X + 10, gv0.header_y + 10)
        self.assertEqual((kind, payload), ("group_toggle", gv0.group_key))
        kind, payload = app.editor_pane._hit_test(
            app.editor_pane._GROUP_X + app.editor_pane._group_width() - 10, gv0.header_y + 10
        )
        self.assertEqual((kind, payload), ("group_add", gv0.group_key))


if __name__ == "__main__":
    unittest.main()
