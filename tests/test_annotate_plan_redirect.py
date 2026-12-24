"""`tavotto_layout_annotate_plan` 收到整幅示意图的条目（frame / glyph / graph）：继续拒，但回包明确指向 `tavotto_layout_edit_plan` 的 add。

起因：DeepSeek-v4.1-flash 真模型试跑（2026-12-03，12 题）里 10 题第一手都调了 annotate_plan 并带 `kind: "frame"`，吃一个 `bad_item（frame：kind）`
才转去 edit_plan——两个工具的描述没把分工说清。这里钉：① 拒绝带稳定码 `scene_needs_edit_plan` + 可照抄的 `next`（中英文、书面语）；
② 拒绝是用法错误、**不占**绘图会话的方案轮数；③ 只含箭头 / 文字的老用法一个字不变；④ 两个工具的描述各有一句分工（总长上限不抬，见
`test_mcp_zero_onboarding.test_descriptions_stay_short`）。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "codex-plugin" / "mcp"))

from tavotto.engine import atomicio, drawingsession as ds  # noqa: E402
from tavotto_mcp import nextstep, server  # noqa: E402
from test_layoutannotate import _doc  # noqa: E402

FRAME = {"kind": "frame", "name": "frm", "title": "示意图", "at_mm": [3, 8], "size_mm": [50, 30]}
GLYPH = {"kind": "glyph", "name": "g1", "glyph": "gpcr", "at_mm": [10, 10]}
GRAPH = {"kind": "graph", "name": "gr1"}
ARROW = {
    "kind": "arrow",
    "name": "a1",
    "from": {"anchor": {"panel": {"id": "P1", "point": "nw"}}, "offset_mm": [20, 10]},
    "to": {"anchor": {"panel": {"id": "P1", "point": "nw"}}, "offset_mm": [40, 10]},
}


@pytest.fixture
def tool(tmp_path, monkeypatch):
    ds.reset()
    (tmp_path / "tavottofile").mkdir()
    atomicio.write_json(tmp_path / "tavottofile" / "组图.json", _doc(), indent=1)
    monkeypatch.setenv("TAVOTTO_MCP_ROOTS", str(tmp_path))
    yield lambda name, **a: server.call_tool(
        name, {"project_path": str(tmp_path), "layout": "组图", **a}
    )
    ds.reset()


def _rev(tool):
    return tool("tavotto_layout_scene")["structuredContent"]["base_revision"]


@pytest.mark.parametrize("item", [FRAME, GLYPH, GRAPH], ids=["frame", "glyph", "graph"])
def test_a_scene_item_is_still_refused_but_the_reply_points_at_edit_plan_add(tool, item):
    out = tool("tavotto_layout_annotate_plan", items=[item], base_revision=_rev(tool))
    sc = out["structuredContent"]
    assert out.get("isError") is True and sc["code"] == "scene_needs_edit_plan"
    assert sc["kinds"] == [item["kind"]]
    step = sc["next"]
    assert (step["tool"], step["args"]["mode"]) == (
        "tavotto_layout_edit",
        "plan",
    )  # 下一步：整幅示意图走 edit_plan 的 add
    assert step["args"]["ops"][0]["op"] == "add" and step["args"]["layout"] == "组图"
    text = out["content"][0]["text"]
    assert "tavotto_layout_edit mode=plan" in text and "add" in text
    assert "Use tavotto_layout_edit mode=plan" in text  # 中英文各一句（书面语）


def test_the_whole_batch_is_refused_when_a_scene_item_is_mixed_with_valid_annotations(tool):
    out = tool("tavotto_layout_annotate_plan", items=[ARROW, FRAME], base_revision=_rev(tool))
    sc = out["structuredContent"]
    assert (
        out.get("isError") is True
        and sc["code"] == "scene_needs_edit_plan"
        and sc["kinds"] == ["frame"]
    )


def test_the_refusal_is_a_usage_error_and_does_not_use_up_a_plan_round(tool):
    rev = _rev(tool)
    tool("tavotto_layout_annotate_plan", items=[FRAME], base_revision=rev)
    ok = tool("tavotto_layout_annotate_plan", items=[ARROW], base_revision=rev)
    assert "isError" not in ok and ok["structuredContent"]["ok"]
    assert (
        ok["structuredContent"]["drawing"]["rounds_left"] == ds.ROUNDS_MAX - 1
    )  # 只有这一次真出的方案占了一轮


def test_arrow_and_text_only_batches_are_unchanged(tool):
    out = tool("tavotto_layout_annotate_plan", items=[ARROW], base_revision=_rev(tool))
    assert "isError" not in out and out["structuredContent"]["ok"]


def test_the_code_is_registered_with_a_next_step_builder():
    assert "scene_needs_edit_plan" in nextstep.BUILDERS
    step = nextstep.next_for(
        "scene_needs_edit_plan",
        "tavotto_layout_annotate_plan",
        {"project_path": "/p", "layout": "组图", "canvas_id": "c1"},
        {"code": "scene_needs_edit_plan", "kinds": ["frame"]},
    )
    assert (step["tool"], step["args"]["mode"]) == ("tavotto_layout_edit", "plan")
    assert step["args"]["project_path"] == "/p" and step["args"]["canvas_id"] == "c1"
    assert step["why"] and "add" in step["why"]


def _descriptions():
    return {t["name"]: t["description"] for t in server._inner_tools()}  # noqa: SLF001


def test_each_plan_tool_says_who_does_what():
    d = _descriptions()
    ann, edit = d["tavotto_layout_annotate_plan"], d["tavotto_layout_edit_plan"]
    assert "tavotto_layout_edit 的 add" in ann and "整幅示意图" in ann  # 整幅示意图别走这里
    assert (
        "add" in edit and "frame" in edit and "tavotto_layout_annotate" in edit
    )  # 新增整幅示意图走这里；标注走 annotate_plan
