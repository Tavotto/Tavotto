"""宿主绘制机理图，写进去的纸张尺寸必须与作者选中的预览一致。"""

from __future__ import annotations

from pathlib import Path

import pytest

from tavotto.engine import documents, drawhost, layoutannotate as la, vectoredit
from test_mcp_layout_draw import (
    SVG,
    _apply,
    _file,
    _layout,
    _plan,
    pro,  # noqa: F401
    project,  # noqa: F401
)

pytestmark = pytest.mark.usefixtures("pro")

SMALL = [90.0, 60.0]
COLUMN = [84.5, 92.0]
EDITS = [{"old": ">冷端</text>", "new": ">散热端</text>"}]
LAYOUT = "机理图"


def _read(root: Path) -> dict:
    lay = la.open_layout(root, LAYOUT)
    documents.validate_document(lay.doc)
    return lay.doc["canvases"][0]


def _get(response):
    assert not response.get("isError"), response
    result = response["structuredContent"]
    assert result["ok"], result
    return result


def test_a_custom_guide_controls_the_real_preview_write_and_undo(project):  # noqa: F811
    offered = _get(_plan(project, page_mm=COLUMN))
    assert offered["guide"]["page_mm"] == COLUMN
    assert _get(_plan(project))["guide"]["page_mm"] == COLUMN
    response = _plan(project, svg=SVG)
    plan = _get(response)
    preview = plan["preview"]["region_mm"]
    assert preview == pytest.approx([0, 0, *COLUMN])
    assert plan["page_mm"] == COLUMN
    assert "84.5 × 92 mm" in response["content"][0]["text"]
    assert any("84.5 × 92 mm" in line for line in plan["echo"])
    assert any(c["type"] == "image" for c in response["content"])
    changed = _get(_plan(project, edits=EDITS))
    assert not _file(project).exists()
    done = _get(_apply(project, changed))
    assert done["written"]
    canvas = _read(project)
    assert canvas["page"] == {"w": 84.5, "h": 92}
    assert any(o.get("text") == "散热端" for o in canvas["objects"])
    assert max(o["x"] + o["w"] for o in canvas["objects"]) < 85
    la.undo(str(project), LAYOUT, done["undo_token"])
    assert _read(project)["objects"] == []
    assert _read(project)["page"] == canvas["page"]


def test_same_source_on_two_pages_writes_the_selected_earlier_preview(project):  # noqa: F811
    a = _get(_plan(project, svg=SVG, page_mm=SMALL))
    b = _get(_plan(project, svg=SVG, page_mm=[180, 120]))
    assert a["echo_digest"] != b["echo_digest"]
    assert _get(_apply(project, a))["written"]
    canvas = _read(project)
    assert canvas["page"] == {"w": 90, "h": 60}
    (rect,) = [o for o in canvas["objects"] if o.get("shape") == "rect"]
    assert [rect[k] for k in ("x", "y", "w", "h")] == pytest.approx([10, 15, 20, 12], abs=1e-3)
    before = _file(project).read_bytes()
    second = _apply(project, b)
    assert second["isError"]
    assert second["structuredContent"]["code"] == "layout_changed"
    assert _file(project).read_bytes() == before


def test_repairing_a_broken_draft_keeps_the_chosen_size(project):  # noqa: F811
    bad = SVG.replace("</g></svg>", "</svg>")
    broken = _plan(project, svg=bad, page_mm=SMALL)["structuredContent"]
    assert not broken["ok"]
    assert broken["page_mm"] == SMALL
    fixed = _get(
        _plan(project, edits=[{"old": ">冷端</text></svg>", "new": ">冷端</text></g></svg>"}])
    )
    assert fixed["page_mm"] == SMALL
    assert _get(_apply(project, fixed))["written"]
    assert _read(project)["page"] == {"w": 90, "h": 60}


def test_existing_page_wins_over_provided_and_remembered_sizes(project):  # noqa: F811
    _get(_plan(project, page_mm=SMALL))
    _layout(project).rename(_file(project))
    guide = _get(_plan(project, page_mm=COLUMN))
    assert not guide["new_layout"] and guide["guide"]["page_mm"] == [180, 90]
    before = _read(project)
    plan = _get(_plan(project, svg=SVG, page_mm=SMALL))
    assert plan["page_mm"] == [180, 90]
    assert _get(_apply(project, plan))["written"]
    assert _read(project)["page"] == before["page"]
    assert _read(project)["objects"][: len(before["objects"])] == before["objects"]


def test_after_undo_the_previous_svg_can_be_edited_on_the_real_page(project):  # noqa: F811
    first = _get(_plan(project, svg=SVG, page_mm=SMALL))
    done = _get(_apply(project, first))
    la.undo(str(project), LAYOUT, done["undo_token"])
    revised = _get(_plan(project, edits=EDITS, page_mm=COLUMN))
    assert revised["page_mm"] == SMALL and not revised["new_layout"]
    assert _get(_apply(project, revised))["written"]
    assert _read(project)["page"] == {"w": 90, "h": 60}
    assert len(_read(project)["objects"]) == 4


@pytest.fixture
def quick(monkeypatch, project):  # noqa: F811
    """只测引擎草稿状态的用例不渲染。上面五个走真实预览和写盘。"""
    monkeypatch.setattr(la, "preview", lambda *_args, **_kwargs: None)

    def propose(*, name=LAYOUT, root=project, **kwargs):
        return drawhost.propose(root, name, vectoredit.unmeasured_panel, **kwargs)

    return propose


def test_guide_alone_is_not_a_patch_target_and_cannot_be_committed(quick, project):  # noqa: F811
    for _ in range(drawhost.MAX_DRAFTS + 1):
        assert quick(page_mm=COLUMN)["guide"]["page_mm"] == COLUMN
    with pytest.raises(drawhost.DrawError) as error:
        quick(edits=EDITS)
    assert error.value.code == "draft_missing"
    with pytest.raises(drawhost.DrawError) as error:
        drawhost.commit(project, LAYOUT, None, base_revision="new", echo_digest="")
    assert error.value.code == "draft_missing"
    assert not _file(project).exists()


def test_page_size_belongs_to_the_project_and_normalised_layout_not_the_process(
    quick,
    project,  # noqa: F811
    tmp_path,
):
    other = tmp_path / "other"
    other.mkdir(exist_ok=True)
    guide = quick(name="Site film", page_mm=COLUMN)
    assert guide["layout"] == "Site_film"
    assert quick(name="Site_film", root=str(project))["guide"]["page_mm"] == COLUMN
    assert quick(name="Site_film", root=other)["guide"]["page_mm"] == [180, 120]
    assert quick(name="Site_film_2")["guide"]["page_mm"] == [180, 120]
    drawhost.reset_for_tests()
    assert quick(name="Site_film")["guide"]["page_mm"] == [180, 120]


def test_new_guide_does_not_evict_the_svg_or_take_one_of_its_history_slots(quick, project):  # noqa: F811
    old = quick(svg=SVG, page_mm=SMALL)
    for _ in range(drawhost.MAX_DRAFTS + 2):
        quick(page_mm=COLUMN)
    assert quick(edits=EDITS)["page_mm"] == COLUMN
    result = drawhost.commit(
        project,
        LAYOUT,
        vectoredit.unmeasured_panel,
        base_revision="new",
        echo_digest=old["echo_digest"],
    )
    assert result["written"]
    assert _read(project)["page"] == {"w": 90, "h": 60}


def test_an_explicit_resize_is_sticky_and_failed_arguments_do_not_change_it(quick):
    quick(svg=SVG, page_mm=SMALL)
    assert quick(edits=EDITS, page_mm=COLUMN)["page_mm"] == COLUMN
    with pytest.raises(drawhost.DrawError, match="page_mm"):
        quick(svg=SVG, page_mm=[9, 91])
    with pytest.raises(drawhost.DrawError) as error:
        quick(edits=[{"old": "not in svg", "new": "anything"}], page_mm=SMALL)
    assert error.value.code == "edits_missed"
    assert quick(svg=SVG)["page_mm"] == COLUMN


def test_page_memory_has_the_same_key_budget_as_the_drafts(quick):
    for i in range(drawhost.MAX_KEYS + 1):
        quick(name=f"Sheet{i}", page_mm=COLUMN)
    assert quick(name="Sheet0")["guide"]["page_mm"] == [180, 120]
    assert quick(name="Sheet1")["guide"]["page_mm"] == COLUMN


def test_only_the_last_few_previews_can_be_applied(quick, project):  # noqa: F811
    first = quick(svg=SVG, page_mm=SMALL)
    for i in range(drawhost.MAX_DRAFTS):
        quick(svg=SVG, page_mm=[90.5 + i, 60])
    with pytest.raises(drawhost.DrawError) as error:
        drawhost.commit(
            project, LAYOUT, None, base_revision="new", echo_digest=first["echo_digest"]
        )
    assert error.value.code == "draft_missing"
    assert not _file(project).exists()


def test_preserve_the_full_precision_of_a_page_in_a_confirmation(quick):
    a = quick(svg=SVG, page_mm=SMALL)
    b = quick(svg=SVG, page_mm=[90, 60])
    c = quick(svg=SVG, page_mm=[90.0000001, 60])
    assert a["echo_digest"] == b["echo_digest"] != c["echo_digest"]
    assert c["echo_digest"] == vectoredit.edit_digest(c["echo"], [{"op": "draw_svg", "svg": SVG}])


def test_an_unauthorised_call_cannot_update_the_remembered_size(quick, monkeypatch):
    quick(page_mm=SMALL)
    with monkeypatch.context() as temp:
        temp.setattr(drawhost.engine_license, "has", lambda _: False)
        assert quick(page_mm=COLUMN)["code"] == "pro_required"
    assert quick()["guide"]["page_mm"] == SMALL


def test_a_page_bound_plan_cannot_be_replayed_on_another_existing_canvas(project):  # noqa: F811
    _layout(project).rename(_file(project))
    before = _file(project).read_bytes()
    existing = la.open_layout(project, LAYOUT)
    plan = vectoredit.propose_drawing(
        {"objects": [], "page": {"w": 90, "h": 60}},
        [{"op": "draw_svg", "svg": SVG}],
        vectoredit.unmeasured_panel,
    )
    with pytest.raises(la.LayoutError) as error:
        vectoredit.commit(
            project,
            LAYOUT,
            [{"op": "draw_svg", "svg": SVG}],
            vectoredit.unmeasured_panel,
            base_revision=existing.revision,
            echo_digest_seen=plan["echo_digest"],
            whole=True,
        )
    assert error.value.code == "echo_mismatch"
    assert _file(project).read_bytes() == before


def test_a_refused_revision_reports_the_current_one(quick, project):  # noqa: F811
    """调用方带的修订号既不是预览时的、也不是现在的：回当前值，不能把它原样还回去。"""
    _layout(project).rename(_file(project))
    plan = quick(svg=SVG)
    target = _file(project)
    target.write_bytes(target.read_bytes() + b"\n")
    between = quick()["base_revision"]
    target.write_bytes(target.read_bytes() + b"\n")
    current = quick()["base_revision"]
    assert len({plan["base_revision"], between, current}) == 3

    with pytest.raises(la.LayoutError) as error:
        drawhost.commit(
            project,
            LAYOUT,
            vectoredit.unmeasured_panel,
            base_revision=between,
            echo_digest=plan["echo_digest"],
        )
    assert (error.value.code, error.value.detail["revision"]) == ("layout_changed", current)


@pytest.mark.parametrize("take_current", [False, True])
def test_plan_cannot_mix_an_old_preview_with_a_newer_revision(
    quick,
    project,  # noqa: F811
    take_current,
):
    """同页同大小、草稿本身不变。有人在外部保存了排版，取一次写法不能代替重新预览。"""
    _layout(project).rename(_file(project))
    plan = quick(svg=SVG)
    assert plan["ok"]
    target = _file(project)
    target.write_bytes(target.read_bytes() + b"\n")
    current = quick()["base_revision"]
    assert current != plan["base_revision"]
    before = target.read_bytes()

    with pytest.raises(la.LayoutError) as error:
        drawhost.commit(
            project,
            LAYOUT,
            vectoredit.unmeasured_panel,
            base_revision=current if take_current else plan["base_revision"],
            echo_digest=plan["echo_digest"],
        )
    assert error.value.code == "layout_changed"
    assert target.read_bytes() == before
    # 正常的重新提案可沿用相同 SVG，摘要也可能相同。
    again = quick(svg=SVG)
    result = drawhost.commit(
        project,
        LAYOUT,
        vectoredit.unmeasured_panel,
        base_revision=current,
        echo_digest=again["echo_digest"],
    )
    assert result["written"]


def test_creating_a_layout_does_not_also_approve_adding_the_same_artwork_again(
    quick,
    project,  # noqa: F811
):
    plan = quick(svg=SVG)
    _get(_apply(project, plan))
    before = _file(project).read_bytes()
    current = quick()
    repeated = _apply(project, plan, base_revision=current["base_revision"])
    assert repeated.get("isError")
    assert repeated["structuredContent"]["code"] in ("draft_missing", "layout_changed")
    assert _file(project).read_bytes() == before
    assert quick(edits=EDITS)["ok"]
