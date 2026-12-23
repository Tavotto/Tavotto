"""按期刊调整样式的引擎服务（ADR 0248 第 6 期，`engine/journaladjust`）。

* **同源**：`tests/golden/journal_adjust_vectors.json`——桌面那一侧由 `web/src/store/journalAdjust.golden.test.ts` 对拍；
* **磁盘**：预览不写；样式内容要变时建一套新样式、不动已有样式，不用变时只写画布；撤销连样式一起撤；写一半不留半份。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tavotto.engine import (
    config,
    journaladjust as ja,
    layoutannotate as la,
    layoutdir,
    profilestore,
)

GOLDEN = Path(__file__).parent / "golden"
VECTORS = json.loads((GOLDEN / "journal_adjust_vectors.json").read_text(encoding="utf-8"))
CASES = {c["name"]: c for c in VECTORS["cases"]}


@pytest.mark.parametrize("name", list(CASES))
def test_compute_and_write_match_the_shared_vectors(name):
    case = CASES[name]
    canvas, expected = copy.deepcopy(case["canvas"]), case["expected"]
    style = canvas.get("style")
    records = {r["id"]: r["data"] for r in case["records"]}
    library = records.get(style["id"]) if style and not style.get("detached") else None
    out = ja.compute(canvas, case["manifests"], library)
    assert out["edits"] == expected["edits"]
    if not expected["edits"]:
        return
    assert [[k["panel_id"], k["gid"], k["prop"]] for k in out["plan"]["kept"]] == expected["kept"]
    assert (out["data"] is not None) == expected["new_style"]
    new_id = "NEW" if expected["new_style"] else None
    ja.write_adjust(canvas, case["manifests"], out["plan"], new_id, out["data"])
    if expected["style"] is None:
        assert "style" not in canvas
    else:
        written = dict(canvas["style"])
        assert written.pop("id") == (new_id or style["id"])
        assert written == expected["style"]
    data = out["data"] or (records.get(style["id"]) if style else None)
    assert data == expected["data"]
    assert canvas["objects"] == expected["objects"]
    assert canvas["page"] == expected["page"]
    # 重渲染回来再判一次：都符合
    assert (
        ja.compute(canvas, _rendered(canvas, case["manifests"]), out["data"] or library)["edits"]
        == []
    )


def _rendered(canvas: dict, manifests: dict) -> dict:
    """重渲染之后的 manifest：override 写过的属性读回写下的值。"""
    out = copy.deepcopy(manifests)
    for panel in canvas["objects"]:
        for patch in panel.get("overrides") or []:
            for el in out.get(panel["id"], {}).get("elements", []):
                for field in el["editable"]:
                    if el["gid"] == patch["gid"] and field["prop"] == patch["prop"]:
                        field["value"] = patch["value"]
    return out


def test_page_pt_props_are_the_shared_table():
    assert sorted(ja.PAGE_PT_PROPS) == VECTORS["page_pt_props"]


# ------------------------------------------------------------------ 磁盘上的两步与撤销

MIXED = "只改不合要求的：标注 5 / 5 / 14、同一角色字号有合有不合、线宽 0.3 / 1.2 混合、合要求的不动"
BOUND = "跟随着样式：写成新样式的内容；手改的不动、样式写的跟着变、图例没有字号落到图例项"


def _doc(canvases: list[dict]) -> dict:
    return {"schema": 3, "project": {"id": "p_test0001", "name": "t"}, "canvases": canvases}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """一份跟随着用户样式的排版（向量里那张画布），带一页空画布。"""
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    case = CASES[BOUND]
    record = profilestore.create_profile("style", case["records"][0]["data"], "投稿用")
    canvas = copy.deepcopy(case["canvas"])
    canvas.update(id="c_main0001", name="图版 1", guides=[])
    canvas["style"] = {**canvas["style"], "id": record["id"], "snapshot": record["data"]}
    other = {"id": "c_two00001", "name": "图版 2", "page": {"w": 180, "h": 80}}
    other.update(objects=[], guides=[])
    store = tmp_path / "p" / "tavottofile"
    store.mkdir(parents=True)
    layoutdir.write(store, "fig", json.dumps(_doc([canvas, other]), ensure_ascii=False).encode())

    class World:
        root = tmp_path / "p"
        source = record

        def bytes(self):
            return la._current_file(la.layout_target(self.root, "fig")).read_bytes()

        def canvas(self):
            return la.open_layout(self.root, "fig").doc["canvases"][0]

        def styles(self):
            return {r["id"]: r for r in profilestore.list_profiles("style") if not r["built_in"]}

        def manifest_of(self, panel):
            return case["manifests"][panel["id"]], None

        def preview(self, **kw):
            return ja.preview(self.root, "fig", self.manifest_of, **kw)

        def apply(self, plan, **kw):
            return ja.apply(
                self.root,
                "fig",
                self.manifest_of,
                base_revision=plan["base_revision"],
                echo_digest=plan["echo_digest"],
                **kw,
            )

    return World()


def test_preview_lists_the_changes_and_writes_nothing(world):
    before, styles = world.bytes(), world.styles()
    plan = world.preview()
    assert world.bytes() == before and world.styles() == styles
    assert plan["style_name"] == "Fixture J" and plan["replaces_style_binding"]
    changes = {(c["gid"], c["prop"]): (c["from"], c["to"]) for c in plan["figures"][0]["changes"]}
    assert changes[("axes_0.xticks", "fontsize")] == (6, 7)
    assert plan["figures"][0]["ref"] == "P1"
    kept = [c for c in plan["cannot_change"] if c["reason"] == "hand_edited"]
    assert [(c["gid"], c["prop"]) for c in kept] == [
        ("axes_0.title", "fontsize"),
        ("axes_0.xlabel", "fontsize"),
    ]


def test_apply_creates_a_new_style_and_leaves_the_bound_one_alone(world):
    plan = world.preview()
    out = world.apply(plan)
    styles = world.styles()
    new = styles[out["style"]["id"]]
    assert out["style"]["id"] != world.source["id"]
    assert styles[world.source["id"]] == world.source
    binding = world.canvas()["style"]
    assert binding["id"] == new["id"] and binding["snapshot"] == new["data"]


def test_undo_restores_the_layout_and_deletes_the_new_style(world):
    before = world.bytes()
    out = world.apply(world.preview())
    undone = la.undo(world.root, "fig", out["undo_token"])
    assert world.bytes() == before
    assert undone["style"]["removed"] is True
    assert list(world.styles()) == [world.source["id"]]


def test_undo_keeps_a_style_the_user_changed_since(world):
    before = world.bytes()
    out = world.apply(world.preview())
    record = world.styles()[out["style"]["id"]]
    profilestore.update_profile(
        "style", record["id"], {"display_name": "我改过"}, record["revision"]
    )
    undone = la.undo(world.root, "fig", out["undo_token"])
    assert world.bytes() == before
    assert undone["style"] == {
        "id": record["id"],
        "name": "我改过",
        "removed": False,
        "kept_because": "modified",
    }
    assert record["id"] in world.styles()


@pytest.mark.parametrize("where", ["other_layout", "recent_project"])
def test_undo_keeps_a_style_used_elsewhere(world, tmp_path, where):
    before = world.bytes()
    out = world.apply(world.preview())
    root = world.root if where == "other_layout" else tmp_path / "q"
    (root / "tavottofile").mkdir(parents=True, exist_ok=True)
    canvas = {"id": "c_other001", "name": "x", "page": {"w": 90, "h": 60}, "objects": []}
    canvas.update(guides=[], style={"id": out["style"]["id"], "snapshot": {}})
    layoutdir.write(root / "tavottofile", "other", json.dumps(_doc([canvas])).encode())
    if where == "recent_project":
        config.touch_recent(str(root))
    undone = la.undo(world.root, "fig", out["undo_token"])
    assert world.bytes() == before
    assert undone["style"]["kept_because"] == "in_use"
    assert out["style"]["id"] in world.styles()


def test_a_failed_write_leaves_neither_a_style_nor_a_binding(world, monkeypatch):
    plan = world.preview()
    before, styles = world.bytes(), world.styles()

    def broken(path, data):
        raise OSError("disk full")

    monkeypatch.setattr(la, "_write_current", broken)
    with pytest.raises(OSError):
        world.apply(plan)
    assert world.styles() == styles
    assert world.bytes() == before


def test_apply_refuses_a_stale_preview(world):
    plan = world.preview()
    styles = world.styles()
    with pytest.raises(ja.AdjustError) as wrong:
        ja.apply(
            world.root,
            "fig",
            world.manifest_of,
            base_revision=plan["base_revision"],
            echo_digest="0" * 16,
        )
    assert wrong.value.code == "echo_mismatch"
    doc = json.loads(world.bytes())
    doc["canvases"][1]["name"] = "改过"
    layoutdir.write(world.root / "tavottofile", "fig", json.dumps(doc, ensure_ascii=False).encode())
    with pytest.raises(la.LayoutError) as stale:
        world.apply(plan)
    assert stale.value.code == "layout_changed"
    assert world.styles() == styles


def test_a_canvas_without_a_journal_says_so(world):
    with pytest.raises(ja.AdjustError) as exc:
        world.preview(canvas_id="c_two00001")
    assert exc.value.code == "journal_not_set"


def test_figures_that_cannot_be_measured_are_listed_with_a_reason(world):
    out = ja.preview(world.root, "fig", lambda panel: (None, "open_failed"))
    assert {"panel_id": "a", "reason": "open_failed"}.items() <= out["cannot_change"][0].items()


def test_only_values_are_written_when_the_style_needs_no_change(world):
    """样式内容不用动：只写不合要求的那几处，不建样式；撤销一次全部还原。"""
    case = CASES[MIXED]
    canvas = copy.deepcopy(case["canvas"])
    canvas.update(id="c_main0001", name="图版 1", guides=[])
    store = world.root / "tavottofile"
    layoutdir.write(store, "fig", json.dumps(_doc([canvas]), ensure_ascii=False).encode())
    before, styles = world.bytes(), world.styles()

    def manifest_of(panel):
        return case["manifests"][panel["id"]], None

    plan = ja.preview(world.root, "fig", manifest_of)
    assert "style_name" not in plan and plan["style_values"] == []
    out = ja.apply(
        world.root,
        "fig",
        manifest_of,
        base_revision=plan["base_revision"],
        echo_digest=plan["echo_digest"],
    )
    assert "style" not in out and world.styles() == styles
    written = world.canvas()
    assert "style" not in written
    assert [o["sizePt"] for o in written["objects"] if o["type"] == "text"] == [7, 7, 14]
    assert written["objects"] == case["expected"]["objects"]
    undone = la.undo(world.root, "fig", out["undo_token"])
    assert world.bytes() == before and "style" not in undone


def test_nothing_to_change_still_identifies_the_unmeasured_figures(world):
    """没跟随样式、图又都量不到：走「没有可改」的早退，条目照样要带 `ref` / `file`（插件回复按它们报是哪张）。"""
    doc = json.loads(world.bytes())
    canvas = doc["canvases"][0]
    canvas.pop("style")
    canvas["objects"] = [o for o in canvas["objects"] if o["type"] == "panel"]
    layoutdir.write(world.root / "tavottofile", "fig", json.dumps(doc, ensure_ascii=False).encode())
    out = ja.preview(world.root, "fig", lambda panel: (None, "open_failed"))
    assert out["nothing_to_change"] is True
    assert out["cannot_change"]
    assert all({"panel_id", "ref", "file", "reason"} <= c.keys() for c in out["cannot_change"])
