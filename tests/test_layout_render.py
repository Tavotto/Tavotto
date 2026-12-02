"""渲染截图（`layoutannotate.render` + 插件工具 `tavotto_layout_render`，ADR 0223 §3.2「看」）与绘图会话额度的接线。

排版文件手写（无子图：这里验的是区域怎么选、图怎么出、体积与额度，不是子图合成）；字体要批准字体目录（`TAVOTTO_FONTS_DIR`）。"""

from __future__ import annotations

import base64
import copy
import io
import os
import sys
from pathlib import Path

import pytest

from tavotto.engine import atomicio, drawingsession as ds, layoutannotate as la, vectoredit as ve

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "codex-plugin" / "mcp"))

pytestmark = pytest.mark.skipif(
    not os.environ.get("TAVOTTO_FONTS_DIR"), reason="要批准字体目录（TAVOTTO_FONTS_DIR）"
)

PAGE = {"w": 120, "h": 80}


def A(name, point, off=(0, 0)):
    return {"anchor": {"item": {"name": name, "point": point}}, "offset_mm": list(off)}


def _items(title, at):
    return [
        {"kind": "frame", "name": "frm", "title": title, "at_mm": list(at), "size_mm": [50, 30]},
        {
            "kind": "shape",
            "name": "red",
            "shape": "rect",
            "at": A("frm", "nw", (10, 10)),
            "size_mm": [10, 8],
            "attach": "nw",
            "fill": "#FF0000",
            "color": "#FF0000",
            "frame": "frm",
        },
        {
            "kind": "text",
            "name": "t",
            "text": "标",
            "at": A("red", "e", (3, 0)),
            "attach": "w",
            "frame": "frm",
        },
    ]


def _objects(*frames):
    objs = []
    for title, at in frames:
        res = ve.propose_memory(
            {"id": "c", "name": "x", "page": dict(PAGE), "objects": copy.deepcopy(objs)},
            [{"op": "add", "items": _items(title, at)}],
            context={"locale": "zh"},
        )
        assert res["ok"], res.get("errors") or res.get("failed")
        objs = res["objects"]
    return objs


def _write(tmp_path, objects):
    store = tmp_path / "tavottofile"
    store.mkdir(exist_ok=True)
    doc = {
        "schema": 3,
        "project": {"id": "p_test0001", "name": "t"},
        "canvases": [
            {
                "id": "c_main0001",
                "name": "图版 1",
                "page": dict(PAGE),
                "objects": objects,
                "guides": [],
            }
        ],
        "activeCanvasId": "c_main0001",
        "createdAt": 0,
        "updatedAt": 0,
    }
    atomicio.write_json(store / "组图.json", doc, indent=1)
    return tmp_path


def measure(panel, requests):  # 没有子图，不会被调到
    raise AssertionError("unexpected panel")


@pytest.fixture
def project(tmp_path):
    ds.reset()
    yield _write(tmp_path, _objects(("甲", (5, 8)), ("乙", (60, 40))))
    ds.reset()


def _canvas(project):
    return la.open_layout(project, "组图").doc["canvases"][0]


def _png(out):
    from PIL import Image

    return Image.open(io.BytesIO(out["png"]))


# ------------------------------------------------------------------ 区域怎么选


def test_the_default_region_is_the_newest_frame_with_a_small_margin(project):
    box, note = la.resolve_region(_canvas(project))
    assert note == {"by": "frame", "frame": "示意图框 · 乙"}
    assert box == [59.0, 39.0, 111.0, 71.0]  # 框 (60, 40, 50, 30) 外扩 1 mm


def test_a_named_frame_is_picked_by_outline_name_or_group_name(project):
    canvas = _canvas(project)
    by_outline, _ = la.resolve_region(canvas, "frame", frame="示意图框 · 甲")
    assert by_outline[:2] == [4.0, 7.0]
    group = next(
        n
        for o in canvas["objects"]
        for n in (o.get("groupNames") or {}).values()
        if n.endswith("甲")
    )
    by_group, _ = la.resolve_region(canvas, "frame", frame=group)
    assert by_group == by_outline
    with pytest.raises(la.LayoutError) as e:
        la.resolve_region(canvas, "frame", frame="不存在")
    assert e.value.code == "bad_region"


def test_no_frame_falls_back_to_the_whole_page_and_says_so(tmp_path):
    canvas = {"page": dict(PAGE), "objects": []}
    box, note = la.resolve_region(canvas)
    assert box == [0.0, 0.0, 120.0, 80.0] and note["fell_back"] == "page"
    assert la.resolve_region(canvas, "page")[1] == {"by": "page"}


def test_region_mm_wins_is_clamped_to_the_page_and_bad_values_are_named(project):
    canvas = _canvas(project)
    box, note = la.resolve_region(canvas, "frame", region_mm=[-5, 10, 300, 20])
    assert box == [0.0, 10.0, 120.0, 30.0] and note == {"by": "region_mm"}
    for bad in (
        [1, 2, 3],
        [0, 0, 0, 5],
        [0, 0, "a", 5],
        "x",
        [0, 0, float("nan"), 5],
        [200, 0, 10, 10],
    ):
        with pytest.raises(la.LayoutError) as e:
            la.resolve_region(canvas, "frame", region_mm=bad)
        assert e.value.code == "bad_region", bad
    with pytest.raises(la.LayoutError):
        la.resolve_region(canvas, "somewhere")


# ------------------------------------------------------------------ 图与 facts


def test_render_gives_a_real_png_of_the_region_without_touching_the_document(project):
    path = project / "tavottofile" / "组图.json"
    before = path.read_bytes()
    listing = sorted(p.name for p in project.rglob("*"))
    out = la.render(project, "组图", measure, {}, region="frame", frame="示意图框 · 乙")
    assert out["png"] and out["downscaled"] is False and out["region"]["frame"] == "示意图框 · 乙"
    img = _png(out)
    assert max(img.size) in (
        out["width_px"],
        out["width_px"] - 1,
        out["width_px"] + 1,
    )  # 长边 ≈ max_px
    import numpy as np

    px = np.asarray(img.convert("RGB")).astype(int)
    red = (px[:, :, 0] > 200) & (px[:, :, 1] < 80) & (px[:, :, 2] < 80)
    assert red.sum() > 100  # 写入后的真画布：红块画进来了
    assert path.read_bytes() == before  # 不改文档
    assert sorted(p.name for p in project.rglob("*")) == listing  # 不在项目里落任何文件


def test_max_px_is_clamped_to_200_1600_and_defaults_to_1000(project):
    big = la.render(project, "组图", measure, {}, max_px=99999)
    assert big["width_px"] == 1600
    small = la.render(project, "组图", measure, {}, max_px=5)
    assert small["width_px"] == 200
    assert la.render(project, "组图", measure, {})["width_px"] == 1000
    for bad in (True, "big", float("nan")):
        with pytest.raises(la.LayoutError):
            la.render(project, "组图", measure, {}, max_px=bad)


def test_an_oversized_png_is_redrawn_at_800_and_says_so(project, monkeypatch):
    monkeypatch.setattr(la, "RENDER_MAX_BYTES", 10)
    out = la.render(project, "组图", measure, {}, max_px=1400)
    assert out["downscaled"] is True and out["width_px"] == 800
    assert max(_png(out).size) <= 801
    small = la.render(project, "组图", measure, {}, max_px=800)
    assert small["downscaled"] is False  # 本来就是 800：没有再降的余地，不谎报


def test_a_tall_region_is_sized_by_its_long_edge(project):
    out = la.render(project, "组图", measure, {}, region_mm=[10, 0, 20, 80], max_px=800)
    w, h = _png(out).size
    assert abs(h - 800) <= 2 and w < h  # 长边是高


def test_facts_list_objects_and_overlaps_but_not_the_frame_outline_against_its_contents(project):
    f = la.render_facts(_canvas(project), [59.0, 39.0, 111.0, 71.0])
    names = {r["name"] for r in f["objects"]}
    assert "示意图框 · 乙" in names and any(n.startswith("标签") for n in names)
    assert f["overlaps_total"] == 0 and f["truncated"] is False  # 框线与里面的东西不算交叠
    assert all("box_mm" in r and r["box_mm"][2] > 0 for r in f["objects"])
    page = la.render_facts(_canvas(project), [0, 0, 120, 80])
    assert page["objects_total"] > f["objects_total"]  # 整页比一块多出甲那一组


def test_facts_report_real_overlaps_and_truncate_with_a_flag(project, monkeypatch):
    canvas = _canvas(project)
    extra = copy.deepcopy(
        next(o for o in canvas["objects"] if o.get("name", "").startswith("形状"))
    )
    extra["id"], extra["name"] = "s_dup00001", "叠上去的"
    canvas["objects"].append(extra)
    f = la.render_facts(canvas, [0, 0, 120, 80])
    assert f["overlaps_total"] >= 1 and f["overlaps"][0]["area_mm2"] > 0
    monkeypatch.setattr(la, "RENDER_FACTS_OBJECTS", 2)
    t = la.render_facts(canvas, [0, 0, 120, 80])
    assert len(t["objects"]) == 2 and t["truncated"] is True and t["objects_total"] > 2


# ------------------------------------------------------------------ 插件工具与额度


@pytest.fixture
def tool(project, monkeypatch):
    monkeypatch.setenv("TAVOTTO_MCP_ROOTS", str(project))
    from tavotto_mcp import server

    def call(name, **args):
        return server.call_tool(name, {"project_path": str(project), "layout": "组图", **args})

    return call


def test_the_render_tool_returns_an_image_block_facts_and_the_remaining_budget(tool):
    out = tool("tavotto_layout_render")
    assert "isError" not in out
    kinds = [c["type"] for c in out["content"]]
    assert kinds[:2] == ["text", "image"]  # 后面如有别的块是宿主层（用量提示等）加的，不是本工具的
    base64.b64decode(out["content"][1]["data"])  # 真 PNG
    sc = out["structuredContent"]
    assert (
        sc["facts"]["objects_total"] > 0 and "preview" not in sc
    )  # 图不进结构化内容（体积 / 不落盘）
    assert (
        sc["drawing"]["renders_left"] == ds.RENDERS_MAX - 1
        and sc["drawing"]["rounds_left"] == ds.ROUNDS_MAX
    )
    assert "还剩" in out["content"][0]["text"] and "facts" in out["content"][0]["text"]


def test_renders_are_capped_per_drawing_and_the_refusal_is_structured(tool):
    for _ in range(ds.RENDERS_MAX):
        assert "isError" not in tool("tavotto_layout_render")
    out = tool("tavotto_layout_render")
    assert out.get("isError") is True
    sc = out["structuredContent"]
    assert sc["code"] == "drawing_budget_exhausted" and sc["kind"] == "renders"
    assert sc["drawing"]["renders_left"] == 0 and "别再截图" in sc["next_step"]
    # 额度是按幅记的：另一块画布不受影响
    other = ds.key_of(str(Path(sc.get("project", "")) or ""), "组图", "c_other")
    assert ds.status(other)["renders_left"] == ds.RENDERS_MAX


def test_a_bad_region_is_named_and_does_not_cost_a_render(tool):
    out = tool("tavotto_layout_render", region_mm=[0, 0, -1, 5])
    assert out.get("isError") is True and out["structuredContent"]["code"] == "bad_region"
    ok = tool("tavotto_layout_render")
    assert (
        ok["structuredContent"]["drawing"]["renders_left"] == ds.RENDERS_MAX - 1
    )  # 失败的那次没扣


def _plan(tool, name, ops):
    scene = tool("tavotto_layout_scene")["structuredContent"]
    return tool(name, ops=ops, base_revision=scene["base_revision"])


def test_plans_count_even_when_they_fail_and_the_seventh_is_refused_before_anything_runs(tool):
    bad = [{"op": "nope"}]
    for n in range(ds.ROUNDS_MAX):
        out = _plan(tool, "tavotto_layout_edit_plan", bad)
        assert (
            out["structuredContent"]["drawing"]["rounds_left"] == ds.ROUNDS_MAX - n - 1
        )  # 失败的方案也占一轮
    out = _plan(tool, "tavotto_layout_edit_plan", bad)
    sc = out["structuredContent"]
    assert (
        out.get("isError") is True
        and sc["code"] == "drawing_budget_exhausted"
        and sc["kind"] == "rounds"
    )
    # 还没写入过：next_step 写清「只剩一次、只能画框 / 文字 / 箭头」；这次的垃圾补丁不是合格的退路，被点名拒绝且不扣这一次名额
    assert "一次" in sc["next_step"] and "示意图框、文字、箭头" in sc["next_step"]
    assert sc["fallback_rejected"] == ["补丁 nope"] and "补丁 nope" in out["content"][0]["text"]
    assert sc["drawing"]["fallback_left"] is True


def _fallback_ops(title, at):
    """只含示意图框 + 文字 + 箭头的退路补丁。"""
    items = _items(title, at)
    return [{"op": "add", "items": [items[0], {**items[2], "at": A("frm", "nw", (3, 3))}]}]


def _exhaust(tool):
    bad = [{"op": "nope"}]
    for _ in range(ds.ROUNDS_MAX):
        _plan(tool, "tavotto_layout_edit_plan", bad)


def test_after_the_rounds_run_out_exactly_one_fallback_plan_is_let_through_then_refused(tool):
    _exhaust(tool)
    ops = _fallback_ops("丙", (5, 45))
    scene = tool("tavotto_layout_scene")["structuredContent"]
    out = tool("tavotto_layout_edit_plan", ops=ops, base_revision=scene["base_revision"])
    sc = out["structuredContent"]
    assert "isError" not in out and sc["fallback"] is True and sc["ok"]  # 放行，且标 fallback
    assert (
        sc["drawing"]["rounds_left"] == 0 and sc["drawing"]["fallback_left"] is False
    )  # 不扣轮数；名额用掉
    assert next(iter(ds._ledgers.values())).rounds == ds.ROUNDS_MAX  # noqa: SLF001 — 账上没多记一轮
    # 退路方案照常能写（next_step 让 Agent 做的就是这件事）
    done = tool(
        "tavotto_layout_edit_apply",
        ops=ops,
        base_revision=scene["base_revision"],
        echo_digest=sc["echo_digest"],
    )
    assert done["structuredContent"]["written"] is True
    # 用过之后再拒（写过了 / 名额没了）
    again = tool("tavotto_layout_edit_plan", ops=ops, base_revision=scene["base_revision"])
    assert (
        again.get("isError") is True
        and again["structuredContent"]["code"] == "drawing_budget_exhausted"
    )
    assert "fallback" not in again["structuredContent"]


def test_the_fallback_slot_is_used_even_if_that_plan_fails_and_a_second_one_is_refused(tool):
    _exhaust(tool)
    items = _items("丙", (5, 45))
    items[0]["at_mm"] = [500, 500]  # 框在页外：核对不过，但名额照用
    ops = [{"op": "add", "items": [items[0]]}]
    scene = tool("tavotto_layout_scene")["structuredContent"]
    first = tool("tavotto_layout_edit_plan", ops=ops, base_revision=scene["base_revision"])
    assert first["structuredContent"]["fallback"] is True and not first["structuredContent"]["ok"]
    second = tool("tavotto_layout_edit_plan", ops=ops, base_revision=scene["base_revision"])
    assert second.get("isError") is True and second["structuredContent"]["kind"] == "rounds"


def test_a_fallback_with_other_kinds_is_refused_by_name_and_keeps_the_slot(tool):
    _exhaust(tool)
    scene = tool("tavotto_layout_scene")["structuredContent"]
    mixed = [{"op": "add", "items": _items("丙", (5, 45))}]  # 含 shape（图元）
    out = tool("tavotto_layout_edit_plan", ops=mixed, base_revision=scene["base_revision"])
    sc = out["structuredContent"]
    assert out.get("isError") is True and sc["code"] == "drawing_budget_exhausted"
    assert sc["fallback_rejected"] == ["shape"] and "shape" in out["content"][0]["text"]
    ok = tool(
        "tavotto_layout_edit_plan",
        ops=_fallback_ops("丙", (5, 45)),
        base_revision=scene["base_revision"],
    )
    assert "isError" not in ok and ok["structuredContent"]["fallback"] is True  # 名额没被上一次扣掉


def test_a_plan_that_already_wrote_gets_no_fallback_slot(tool):
    scene = tool("tavotto_layout_scene")["structuredContent"]
    ops = [{"op": "add", "items": _items("丙", (5, 45))}]
    plan = tool("tavotto_layout_edit_plan", ops=ops, base_revision=scene["base_revision"])
    tool(
        "tavotto_layout_edit_apply",
        ops=ops,
        base_revision=scene["base_revision"],
        echo_digest=plan["structuredContent"]["echo_digest"],
    )
    for _ in range(ds.ROUNDS_MAX - 1):
        _plan(tool, "tavotto_layout_edit_plan", [{"op": "nope"}])
    scene = tool("tavotto_layout_scene")["structuredContent"]
    out = tool(
        "tavotto_layout_edit_plan",
        ops=_fallback_ops("丁", (60, 5)),
        base_revision=scene["base_revision"],
    )
    sc = out["structuredContent"]
    assert out.get("isError") is True and "fallback" not in sc and "交付版" in sc["next_step"]


def _nope(tool, **kw):
    """一次必失败的方案（占一轮）：带当前修订号，这样走到引擎里才失败、回包带额度。"""
    scene = tool("tavotto_layout_scene")["structuredContent"]
    return tool(
        "tavotto_layout_edit_plan", ops=[{"op": "nope"}], base_revision=scene["base_revision"], **kw
    )


def test_the_ledger_key_is_the_effective_canvas_so_omitted_and_explicit_ids_share_one_budget(tool):
    for _ in range(3):
        _nope(tool)  # 不传 id
    explicit = _nope(tool, canvas_id="c_main0001")
    assert (
        explicit["structuredContent"]["drawing"]["rounds_left"] == ds.ROUNDS_MAX - 4
    )  # 同一块画布：同一份额度
    assert _nope(tool)["structuredContent"]["drawing"]["rounds_left"] == ds.ROUNDS_MAX - 5


def test_switching_the_active_canvas_gives_the_new_canvas_a_full_budget(tool, project):
    from tavotto.engine import atomicio, documents, layoutannotate as la

    for _ in range(ds.ROUNDS_MAX):
        _nope(tool)
    assert _nope(tool)["structuredContent"]["code"] == "drawing_budget_exhausted"
    lay = la.open_layout(project, "组图")
    raw = documents.loads_document(la._current_file(lay.path).read_bytes())  # noqa: SLF001
    raw["canvases"].append(
        {"id": "c_second01", "name": "图版 2", "page": dict(PAGE), "objects": [], "guides": []}
    )
    raw["activeCanvasId"] = "c_second01"  # 用户在桌面切了活动画布
    la._write_current(lay.path, atomicio.dumps_json(raw, indent=1))  # noqa: SLF001
    new = _nope(tool)  # 不传 id = 现在的活动画布
    assert (
        new["structuredContent"]["drawing"]["rounds_left"] == ds.ROUNDS_MAX - 1
    )  # 新画布满额，没被误拦
    old = _nope(tool, canvas_id="c_main0001")  # 原画布仍然用完
    assert old["structuredContent"]["code"] == "drawing_budget_exhausted"


def test_writes_are_counted_only_when_really_written_and_the_third_is_refused(tool, project):
    def add_frame(title, at):
        scene = tool("tavotto_layout_scene")["structuredContent"]
        ops = [{"op": "add", "items": _items(title, at)}]
        plan = tool("tavotto_layout_edit_plan", ops=ops, base_revision=scene["base_revision"])
        assert "isError" not in plan, plan
        sc = plan["structuredContent"]
        return tool(
            "tavotto_layout_edit_apply",
            ops=ops,
            base_revision=scene["base_revision"],
            echo_digest=sc["echo_digest"],
        )

    first = add_frame("丙", (5, 45))
    assert (
        first["structuredContent"]["written"]
        and first["structuredContent"]["drawing"]["writes_left"] == 1
    )
    # 写不进去的（摘要对不上）不扣写入次数
    scene = tool("tavotto_layout_scene")["structuredContent"]
    wrong = tool(
        "tavotto_layout_edit_apply",
        ops=[{"op": "add", "items": _items("丁", (60, 5))}],
        base_revision=scene["base_revision"],
        echo_digest="0" * 16,
    )
    assert wrong.get("isError") is True  # 摘要对不上：整个写入被拒（没写）
    assert ds.status(next(iter(ds._ledgers)))["writes_left"] == 1  # noqa: SLF001 — 没写进去：不扣写入次数
    second = add_frame("丁", (60, 5))
    assert second["structuredContent"]["drawing"]["writes_left"] == 0
    scene = tool("tavotto_layout_scene")["structuredContent"]
    third = tool(
        "tavotto_layout_edit_apply",
        ops=[{"op": "add", "items": _items("戊", (5, 5))}],
        base_revision=scene["base_revision"],
        echo_digest="x",
    )
    sc = third["structuredContent"]
    assert third.get("isError") is True and sc["kind"] == "writes"
    assert (
        "交付版" in sc["next_step"]
        and "把 X 改成 Y" in sc["next_step"]
        and "属性栏" in sc["next_step"]
    )


def test_the_tool_description_states_the_privacy_relevant_facts_and_the_limits(tool):
    from tavotto_mcp import server

    t = next(x for x in server._tools() if x["name"] == "tavotto_layout_render")  # noqa: SLF001
    d = t["description"]
    assert (
        "只读" in d and "不落盘" in d and "发给用户连接的 AI" in d and "1.5 MB" in d and "1600" in d
    )
    props = t["inputSchema"]["properties"]
    assert {"region", "frame", "region_mm", "max_px"} <= set(props) and props["max_px"][
        "maximum"
    ] == 1600


def test_a_commit_that_returns_without_writing_does_not_cost_a_write(tool, project, monkeypatch):
    """引擎回了结果但没有 `undo_token`（没写进去，比如核对没过）：不扣写入次数。"""
    monkeypatch.setattr(ve, "commit", lambda *a, **k: {"written": False, "plan": {"errors": []}})
    scene = tool("tavotto_layout_scene")["structuredContent"]
    out = tool(
        "tavotto_layout_edit_apply",
        ops=[{"op": "add", "items": _items("己", (5, 45))}],
        base_revision=scene["base_revision"],
        echo_digest="x",
    )
    assert "isError" not in out
    assert out["structuredContent"]["drawing"]["writes_left"] == ds.WRITES_MAX
