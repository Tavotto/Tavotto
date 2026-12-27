"""从零画整张机理图的宿主工具（ADR 0223 修订 2026-12-24）：Pro 才能用，两步、改哪处传哪处、没有排版时新建。"""

from __future__ import annotations

import base64
import io
import json
import logging
import sys
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "codex-plugin" / "mcp"))

from tavotto.engine import (  # noqa: E402
    agentobjects,
    changeplan,
    documents,
    drawhost,
    drawingsession,
    layoutannotate as la,
    prousage,
)
from tavotto_mcp import bridge, server  # noqa: E402
from test_mcp_layout_annotate import _layout, client, project  # noqa: E402, F401

SVG = (
    '<svg viewBox="0 0 180 120"><g id="热源">'
    '<rect x="20" y="30" width="40" height="24" fill="#d9e6f2" stroke="#33506b" stroke-width="0.5"/>'
    '<text x="40" y="44" font-size="4" text-anchor="middle">热源</text></g>'
    '<g id="冷端"><circle cx="130" cy="42" r="12" fill="#f3dcc8" stroke="#7a4a2b" stroke-width="0.5"/>'
    '<text x="130" y="64" font-size="4" text-anchor="middle">冷端</text></g></svg>'
)


@pytest.fixture
def pro(monkeypatch, project):  # noqa: F811
    monkeypatch.setenv("TAVOTTO_MCP_ROOTS", str(project))
    drawhost.reset_for_tests()
    drawingsession.reset()
    monkeypatch.setattr(drawhost.engine_license, "has", lambda f: f == "mechanism-diagram")
    yield
    # 进程内开的会话要收掉：留在池里，同一分片里断言「池是空的」的用例会红
    bridge.shutdown_all()


def _plan(proj, **kw):
    return server.call_tool(
        "tavotto_layout_draw_plan", {"project_path": str(proj), "layout": "机理图", **kw}
    )


def _apply(proj, plan, **kw):
    args = {k: plan[k] for k in ("base_revision", "echo_digest")}
    return server.call_tool(
        "tavotto_layout_draw_apply",
        {"project_path": str(proj), "layout": plan["layout"], **args, **kw},
    )


def _file(proj, name="机理图"):
    return Path(proj) / "tavottofile" / f"{name}.json"


def test_listed_but_needs_pro_over_real_stdio(client, project):  # noqa: F811
    """没有授权：工具看得见，调用回 pro_required，不是错误，也不留下任何文件。"""
    names = {t["name"] for t in client.call("tools/list", {})["result"]["tools"]}
    assert "tavotto_layout_draw" in names
    target = {"project_path": str(project), "layout": "机理图"}
    for name, extra in (
        ("tavotto_layout_draw_plan", {}),
        ("tavotto_layout_draw_plan", {"svg": SVG}),
        ("tavotto_layout_draw_apply", {"base_revision": "new", "echo_digest": "x"}),
    ):
        out = client.tool(name, {**target, **extra})
        assert out["code"] == "pro_required" and out["feature"] == "mechanism-diagram"
        assert out["learn_more"]["url"].startswith("https://")
    assert not _file(project).exists()


def test_draw_fix_write_and_undo_without_an_existing_layout(pro, project, monkeypatch):  # noqa: F811
    noted = []
    monkeypatch.setattr(prousage, "note", lambda kind, **kw: noted.append((kind, kw["ok"])))
    first = _plan(project, page_mm=[180, 120])
    guide = first["structuredContent"]["guide"]
    assert guide["page_mm"] == [180, 120] and "180" in guide["writing_rules"]
    assert guide["writing_rules"] in first["content"][0]["text"]  # 只读文字的宿主也拿得到写法

    drawn = _plan(project, svg=SVG)
    plan = drawn["structuredContent"]
    assert plan["ok"] and plan["new_layout"], plan
    assert any(c["type"] == "image" for c in drawn["content"])
    assert not _file(project).exists()  # 出方案不写盘

    fixed = _plan(
        project,
        edits=[{"old": ">冷端</text>", "new": ">散热端</text>"}, {"old": "没有这段", "new": "x"}],
    )["structuredContent"]
    assert fixed["ok"] and fixed["edits_missed"] == [1]
    assert fixed["echo_digest"] != plan["echo_digest"]

    done = _apply(project, fixed)["structuredContent"]
    assert done["written"] and done["undo_token"], done
    assert done["objects_added"] == 4 and "changed" not in done
    doc = la.open_layout(project, "机理图").doc
    documents.validate_document(doc)
    objs = doc["canvases"][0]["objects"]
    assert {o["text"] for o in objs if o["type"] == "text"} == {"热源", "散热端"}
    assert {"shape", "text"} == {o["type"] for o in objs}  # 原生对象，不是一张图
    assert noted == [("mechanism_diagram", True)]

    la.undo(str(project), "机理图", done["undo_token"])
    assert la.open_layout(project, "机理图").doc["canvases"][0]["objects"] == []


def test_an_existing_layout_keeps_what_it_has(pro, project):  # noqa: F811
    path = _layout(project)
    name = path.stem
    before = la.open_layout(project, name).doc["canvases"][0]["objects"]
    guide = _plan(project, layout=name)["structuredContent"]
    assert guide["guide"]["occupied_total"] == len(before) and not guide["new_layout"]
    plan = _plan(project, layout=name, svg=SVG)["structuredContent"]
    assert _apply(project, plan)["structuredContent"]["written"]
    after = la.open_layout(project, name).doc["canvases"][0]["objects"]
    assert after[: len(before)] == before and len(after) > len(before)


def test_a_layout_created_meanwhile_is_not_overwritten(pro, project):  # noqa: F811
    plan = _plan(project, svg=SVG)["structuredContent"]
    _layout(project).rename(_file(project))
    before = _file(project).read_bytes()
    out = _apply(project, plan)
    assert out["isError"] and out["structuredContent"]["code"] == "layout_changed"
    assert _file(project).read_bytes() == before


def test_broken_svg_says_where_and_can_be_patched(pro, project):  # noqa: F811
    bad = SVG.replace("</g></svg>", "</svg>")
    out = _plan(project, svg=bad)
    assert not out["structuredContent"]["ok"] and out["structuredContent"]["errors"]
    good = _plan(project, edits=[{"old": ">冷端</text></svg>", "new": ">冷端</text></g></svg>"}])
    assert good["structuredContent"]["ok"], good


@pytest.mark.parametrize(
    ("args", "code"),
    [
        ({"edits": [{"old": "a", "new": "b"}]}, "draft_missing"),
        ({"svg": SVG, "edits": []}, "bad_arguments"),
        ({"page_mm": [5, 5]}, "bad_page"),
        ({"layout": "///"}, "bad_layout_name"),
    ],
)
def test_wrong_calls_are_named(pro, project, args, code):  # noqa: F811
    out = _plan(project, **args)
    assert out["isError"] and out["structuredContent"]["code"] == code, out


def test_the_plain_edit_tool_still_refuses_a_whole_figure(pro, project):  # noqa: F811
    path = _layout(project)
    scene = bridge.layout_scene(str(project), path.stem)
    out = bridge.layout_edit_propose(
        str(project),
        path.stem,
        [{"op": "draw_svg", "svg": SVG}],
        base_revision=scene["base_revision"],
    )
    assert not out["ok"] and out["errors"][0]["code"] == "bad_op"


@pytest.mark.parametrize(
    ("has", "hosted", "offered"), [(True, False, True), (False, False, False), (True, True, False)]
)
def test_desktop_offers_it_only_to_pro_with_their_own_model(monkeypatch, has, hosted, offered):
    """桌面同一条规矩：没有 Pro、或用的是内置 AI，都退回免费的 `add` 画法。"""
    monkeypatch.setattr(drawhost, "licensed", lambda: has)
    monkeypatch.setattr(changeplan, "uses_hosted", lambda _sel: hosted)
    assert changeplan.whole_figure_allowed(object()) is offered


def test_the_preview_has_no_black_edge(pro, project):  # noqa: F811
    """页高换成像素不是整数时，裁切不许越过图边（越过的那一行会补成黑线，看图的模型会当成画坏了）。"""
    out = _plan(project, page_mm=[180, 140], svg=SVG.replace("180 120", "180 140"))
    png = next(c["data"] for c in out["content"] if c["type"] == "image")
    img = Image.open(io.BytesIO(base64.b64decode(png))).convert("L")
    assert min(img.crop((0, img.height - 1, img.width, img.height)).tobytes()) > 200


def test_the_unnamed_group_placeholder_never_reaches_the_host(pro, project, caplog):  # noqa: F811
    """无名组在组链里的占位是控制字符（XML 里非法）：回包、写盘的排版、稿子、日志里都不许出现。"""
    caplog.set_level(logging.DEBUG)
    loose = (
        '<svg viewBox="0 0 180 120"><g><circle cx="20" cy="20" r="4"/>'
        '<circle cx="34" cy="20" r="4"/></g></svg>'
    )
    # 坐标越界走错误说明那条路，也要干净
    bad = loose.replace('cx="34"', 'cx="1e9"')
    replies = [_plan(project, page_mm=[180, 120], svg=bad)]
    replies.append(_plan(project, page_mm=[180, 120], svg=loose))
    replies.append(_apply(project, replies[-1]["structuredContent"]))
    written = _file(project).read_text(encoding="utf-8")
    assert not replies[0]["structuredContent"]["ok"]
    objs = la.open_layout(project, "机理图").doc["canvases"][0]["objects"]
    assert len(objs) == 2 and objs[0]["groupId"] == objs[1]["groupId"]
    assert all("groupNames" not in o for o in objs)
    draft = changeplan.svgrevise.write(objs, {"w": 180, "h": 120})
    said = json.dumps(replies, ensure_ascii=False) + written + draft + caplog.text
    mark = agentobjects.UNNAMED_GROUP
    for form in (mark, json.dumps(mark)[1:-1], repr(mark)[1:-1]):
        assert form not in said


def test_mechanism_relation_preview_distinguishes_association_from_causation(pro, project):  # noqa: F811
    """宿主拿到的结构化与纯文字提示、修正后的结果，以及重新打开的原生对象。"""
    guide = _plan(project)["structuredContent"]["guide"]
    assert "无向" in guide["writing_rules"] and "图例" in guide["writing_rules"]
    triangle = "<path d='M106 53.3L110 55L106 56.7Z' fill='#333'/>"
    text = (
        "<svg viewBox='0 0 180 120'><desc>1 | Sample — Signal | 仅有关联</desc>"
        "<g id='Sample'><circle cx='40' cy='55' r='6'/></g>"
        "<g id='Signal'><circle cx='118' cy='55' r='6'/></g>"
        "<g id='Association' data-link='1'>"
        "<path d='M48 55H106' stroke-width='1' stroke='#333' fill='none'/>"
        f"{triangle}</g></svg>"
    )
    result = _plan(project, svg=text)
    before = result["structuredContent"]
    assert before["ok"] and not _file(project).exists()
    (link,) = before["links"]
    assert link["symbol"] == "—" and link["problem"]
    assert any("Sample — Signal" in item and "仅有关联" in item for item in before["findings"])
    assert "仅有关联" in result["content"][0]["text"]
    after = _plan(project, edits=[{"old": triangle, "new": ""}])["structuredContent"]
    assert after["links"] == [{**link, "problem": None}]
    assert not after["findings"]
    assert _apply(project, after)["structuredContent"]["written"]
    doc = la.open_layout(project, "机理图").doc
    documents.validate_document(doc)
    objects = doc["canvases"][0]["objects"]
    assert len(objects) == 3
    assert all("data-link" not in item and "symbol" not in item for item in objects)
    assert objects[-1]["headEnd"] == "none"


def test_plot_new_arrows_on_the_backdrop_the_preview_will_actually_use(pro, project):  # noqa: F811
    backdrop = (
        "<svg viewBox='0 0 180 120'><rect x='10' y='10' width='160' height='92' "
        "fill='#344e57'/></svg>"
    )
    plan = _plan(project, svg=backdrop)["structuredContent"]
    assert plan["ok"] and _apply(project, plan)["structuredContent"]["written"]
    before = la.open_layout(project, "机理图").doc
    body = (
        "<svg viewBox='0 0 180 120'><g id='Counterion'>"
        "<path d='M20 40H91' fill='none' stroke='#365e5b' stroke-width='.5'/>"
        "<path d='M91 39.15L93 40L91 40.85Z' fill='#365e5b'/></g></svg>"
    )
    first = _plan(project, svg=body)["structuredContent"]
    assert first["ok"] and first["objects_added"] == 1
    assert any("Counterion" in s and "对比" in s for s in first["findings"])
    fixed = _plan(project, svg=body.replace("#365e5b", "#dbebe4"))["structuredContent"]
    assert fixed["ok"] and not fixed["findings"]
    assert before == la.open_layout(project, "机理图").doc
