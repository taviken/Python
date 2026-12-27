from types import SimpleNamespace

from dict_viewer.app import DictionaryViewer


def test_open_file_replaces_editable_data_without_changing_reference_source(
    monkeypatch, tmp_path
):
    source = [{"timestamp": 1, "reference": True}]
    path = tmp_path / "editable.txt"
    path.write_text("{'timestamp': 2, 'editable': True}\n", encoding="utf-8")
    viewer = object.__new__(DictionaryViewer)
    viewer.root = None
    viewer._source = source
    viewer._working = []
    viewer._working_page = 0
    viewer._group_child_pages = {}
    viewer.path_label = SimpleNamespace(configure=lambda **_kwargs: None)

    monkeypatch.setattr(
        "dict_viewer.app.filedialog.askopenfilename", lambda **_kwargs: str(path)
    )
    monkeypatch.setattr(DictionaryViewer, "_refresh_cards", lambda _self: None)

    viewer.open_file()

    assert viewer._source is source
    assert viewer._source == [{"timestamp": 1, "reference": True}]
    assert viewer._working == [{"timestamp": 2, "editable": True}]
