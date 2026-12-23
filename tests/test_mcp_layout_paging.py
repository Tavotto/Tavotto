"""`tavotto_layout_scene` 的矢量对象分页：逐页拼起来 = 全部（不重不漏）、一次列全时回包不变、翻页中途排版改过能发现、
非法 / 越界参数点名拒绝、旧引擎不静默回错页。进程内走 `server.call_tool`，排版里只放矢量对象（没有子图，不起 worker）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "codex-plugin" / "mcp"))

from tavotto.engine import vectoredit as ve  # noqa: E402
from tavotto_mcp import bridge, server  # noqa: E402
from test_mcp_layout_annotate import _legacy_layout_file_form  # noqa: E402,F401 — 夹具

PAGE = ve.VECTOR_OBJECTS_SHOWN
COUNT = PAGE * 2 + 19


def _text_obj(i: int) -> dict:
    return {
        "id": f"t_{i:05d}",
        "type": "text",
        "x": 1 + i % 100,
        "y": 1 + i % 60,
        "w": 10,
        "h": 4,
        "text": f"label {i}",
        "sizePt": 8,
        "bold": False,
        "align": "left",
        "color": "#000000",
    }


def _write(folder: Path, n: int) -> Path:
    doc = {
        "schema": 3,
        "project": {"id": "p_test0001", "name": "t"},
        "canvases": [
            {
                "id": "c_main0001",
                "name": "图版 1",
                "page": {"w": 180, "h": 90},
                "objects": [_text_obj(i) for i in range(n)],
                "guides": [],
            }
        ],
        "activeCanvasId": "c_main0001",
        "createdAt": 0,
        "updatedAt": 0,
    }
    (folder / "tavottofile").mkdir(exist_ok=True)
    path = folder / "tavottofile" / "组图.json"
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def figures(tmp_path, monkeypatch, _legacy_layout_file_form):  # noqa: F811
    bridge.reset_root_authority()
    monkeypatch.setenv(bridge.ROOTS_ENV, str(tmp_path))
    folder = tmp_path / "figures"
    folder.mkdir()
    yield folder
    bridge.reset_root_authority()


def _scene(folder: Path, **args) -> dict:
    return server.call_tool(
        "tavotto_layout_scene", {"project_path": str(folder), "layout": "组图", **args}
    )


def _body(res: dict) -> dict:
    assert not res.get("isError"), res["structuredContent"]
    return res["structuredContent"]


PAGING_KEYS = {"vector_objects_offset", "vector_objects_next_offset", "vector_objects_note"}


def test_pages_add_up_to_every_object_once_in_canvas_order(figures):
    _write(figures, COUNT)
    first = _scene(figures)
    body = _body(first)
    assert body["vector_objects_total"] == COUNT
    assert body["vector_objects_next_offset"] == PAGE
    note = body["vector_objects_note"]
    assert f"还有 {COUNT - PAGE} 个没给" in note and f"offset={PAGE}" in note
    assert body["base_revision"] in note and note in first["content"][0]["text"]

    seen = [o["id"] for o in body["vector_objects"]]
    pages = 1
    while "vector_objects_next_offset" in body:
        offset = body["vector_objects_next_offset"]
        body = _body(_scene(figures, offset=offset, base_revision=body["base_revision"]))
        assert body["vector_objects_offset"] == offset
        assert body["vector_objects_total"] == COUNT
        seen += [o["id"] for o in body["vector_objects"]]
        pages += 1
    assert pages == 3 and "已到末尾" in body["vector_objects_note"]
    assert seen == [f"t_{i:05d}" for i in range(COUNT)]


def test_offset_pages_the_selected_objects(figures):
    _write(figures, COUNT)
    select = {"text": "label 1"}
    first = _body(_scene(figures, select=select))
    want = [f"t_{i:05d}" for i in range(COUNT) if f"label {i}".startswith("label 1")]
    assert first["vector_objects_total"] == len(want)
    tail = _body(
        _scene(figures, select=select, offset=len(want) - 3, base_revision=first["base_revision"])
    )
    assert [o["id"] for o in tail["vector_objects"]] == want[-3:]


@pytest.mark.parametrize("n", [2, PAGE])
def test_a_complete_answer_gains_no_new_keys_or_words(figures, n):
    _write(figures, n)
    res = _scene(figures)
    assert not PAGING_KEYS & set(_body(res))
    assert res["content"][0]["text"] == f"排版「组图」：0 张子图。\n能改的矢量对象 {n} 个。"
    # 显式从 0 读是同一份回包
    assert _scene(figures, offset=0) == res


def test_a_change_between_pages_is_reported_not_misaligned(figures):
    path = _write(figures, COUNT)
    first = _body(_scene(figures))
    doc = json.loads(path.read_text(encoding="utf-8"))
    del doc["canvases"][0]["objects"][0]  # 删掉第一页里的一个：按位置接着翻就会漏一个
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    res = _scene(figures, offset=PAGE, base_revision=first["base_revision"])
    body = res["structuredContent"]
    assert res["isError"] and body["code"] == "layout_changed"
    assert body["revision"] != first["base_revision"]
    assert body["next"]["tool"] == "tavotto_layout_scene"
    assert body["next"]["args"] == {"project_path": str(figures), "layout": "组图"}


def test_a_change_while_the_page_is_being_read_is_reported_too(figures, monkeypatch):
    path = _write(figures, COUNT)
    first = _body(_scene(figures))
    real = ve.read_scene

    def edit_then_read(*args, **kwargs):
        path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        return real(*args, **kwargs)

    monkeypatch.setattr(ve, "read_scene", edit_then_read)
    res = _scene(figures, offset=PAGE, base_revision=first["base_revision"])
    assert res["isError"] and res["structuredContent"]["code"] == "layout_changed"


def test_a_change_after_the_document_is_loaded_is_reported_too(figures, monkeypatch):
    """排版已经读进内存、场景还没拼完时被改：回包里的修订号是旧的，要与读完那一刻的磁盘比。"""
    path = _write(figures, COUNT)
    first = _body(_scene(figures))
    real = ve.scene_objects

    def read_then_edit(*args, **kwargs):
        out = real(*args, **kwargs)
        path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        return out

    monkeypatch.setattr(ve, "scene_objects", read_then_edit)
    res = _scene(figures, offset=PAGE, base_revision=first["base_revision"])
    assert res["isError"] and res["structuredContent"]["code"] == "layout_changed"


@pytest.mark.parametrize(
    "args,field",
    [
        ({"offset": -1}, "offset"),
        ({"offset": "150"}, "offset"),
        ({"offset": True}, "offset"),
        ({"offset": 1.5}, "offset"),
        ({"base_revision": ""}, "base_revision"),
        ({"base_revision": 3}, "base_revision"),
    ],
)
def test_malformed_paging_arguments_are_named(figures, args, field):
    _write(figures, 3)
    res = _scene(figures, **args)
    body = res["structuredContent"]
    assert res["isError"] and body["code"] == "bad_arguments" and body["field"] == field


def test_later_pages_need_the_revision_and_must_be_in_range(figures):
    _write(figures, COUNT)
    missing = _scene(figures, offset=PAGE)["structuredContent"]
    assert missing["code"] == "bad_arguments" and missing["missing"] == "base_revision"
    revision = _body(_scene(figures))["base_revision"]
    for offset in (COUNT, COUNT + 1000):
        body = _scene(figures, offset=offset, base_revision=revision)["structuredContent"]
        assert body["code"] == "bad_arguments" and body["field"] == "offset"
        assert body["total"] == COUNT and str(COUNT) in body["error"]


def test_an_engine_without_paging_never_answers_with_the_wrong_page(figures, monkeypatch):
    """新插件配旧引擎：不传 offset 照旧（提示用 select），传了就明说不支持——绝不回第一页冒充下一页。"""
    _write(figures, COUNT)
    monkeypatch.delattr(ve, "SCENE_PAGING")

    def old_read_scene(project, name, measure, *, canvas_id=None, select=None):
        return real(project, name, measure, canvas_id=canvas_id, select=select)

    real = ve.read_scene
    monkeypatch.setattr(ve, "read_scene", old_read_scene)
    res = _scene(figures)
    assert not PAGING_KEYS & set(_body(res))
    assert f"只列了前 {PAGE} 个，用 select 缩小" in res["content"][0]["text"]
    revision = res["structuredContent"]["base_revision"]
    assert _scene(figures, offset=0) == res
    body = _scene(figures, offset=PAGE, base_revision=revision)["structuredContent"]
    assert body["code"] == "engine_capability_missing"
