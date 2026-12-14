"""编辑方案的失败回包说清楚是哪里错（2026-12-03 第二轮真模型试跑：A-s02 连着 3 次没出方案，模型靠猜）：

* `unknown_ref` 点名缺的是哪个目标；目标其实在本批后面才声明时，直说「请把被引用的条目放在前面」；
* 线宽 strokePt 低于下限给 `out_of_range`（不是 `bad_value`），带条目名与下限 0.1；
* 「文字压对象」的核对回包，在文字里把压住它的对象也点名（不只放在结构化字段里）；
* 提示一句话里中英两版，用书面语；不回显输入的值。"""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "codex-plugin" / "mcp"))

from tavotto.engine import vectoredit as ve  # noqa: E402
from tavotto_mcp import server  # noqa: E402

PAGE = {"w": 120, "h": 80}


def _canvas():
    return {"id": "c_1", "name": "图 1", "page": dict(PAGE), "objects": []}


def _plan(*items):
    return ve.propose_memory(
        _canvas(), [{"op": "add", "items": list(items)}], context={"locale": "zh"}
    )


FRAME = {"kind": "frame", "name": "frm", "at_mm": [3, 8], "size_mm": [114, 68]}


def _at(name, point="n", off=(0, 0)):
    return {"anchor": {"item": {"name": name, "point": point}}, "offset_mm": list(off)}


def _shape(name, at, **kw):
    return {"kind": "shape", "name": name, "shape": "ellipse", "at": at, "size_mm": [8, 8], **kw}


def _arrow(name, src, dst, **kw):
    return {"kind": "arrow", "name": name, "from": src, "to": dst, "head": "end", **kw}


def _in_frame(at=(10, 10)):
    return {"anchor": {"item": {"name": "frm", "point": "nw"}}, "offset_mm": list(at)}


# ------------------------------------------------------------------ unknown_ref


def test_forward_reference_names_the_target_and_says_it_is_declared_later():
    res = _plan(
        FRAME,
        _arrow("flux", _at("later", "n"), _in_frame((30, 30))),
        _shape("later", _in_frame()),
    )
    err = res["errors"][0]
    assert err["code"] == "unknown_ref" and err["field"] == "flux"
    assert err["target"] == "later" and err["forward"] is True
    hint = ve.error_hint(err)
    assert "later" in hint and "放在前面" in hint  # 中文：请把被引用的条目放在前面
    assert "before" in hint  # 英文版也在
    assert "flux" in hint


def test_a_name_that_exists_nowhere_is_named_and_not_called_forward():
    res = _plan(FRAME, _arrow("flux", _at("nowhere", "n"), _in_frame((30, 30))))
    err = res["errors"][0]
    assert err["code"] == "unknown_ref" and err["target"] == "nowhere" and not err.get("forward")
    hint = ve.error_hint(err)
    assert "nowhere" in hint and "放在前面" not in hint


def test_unknown_panel_reference_names_the_panel():
    res = _plan(
        {
            "kind": "text",
            "name": "t",
            "text": "x",
            "at": {"anchor": {"panel": {"id": "P9", "point": "nw"}}},
        }
    )
    err = res["errors"][0]
    assert err["code"] == "unknown_ref" and err["target"] == "P9"


# ------------------------------------------------------------------ strokePt 下限


def test_stroke_below_the_minimum_is_out_of_range_with_item_name_and_minimum():
    res = _plan(FRAME, _shape("pore", _in_frame(), strokePt=0))
    err = res["errors"][0]
    assert err["code"] == "out_of_range" and err["field"] == "strokePt"
    assert err["item"] == "pore" and err["min"] == 0.1
    hint = ve.error_hint(err)
    assert "pore" in hint and "0.1" in hint and "strokePt" in hint
    assert "between 0.1 and 20" in hint and "在 0.1 到 20 之间" in hint  # 中英两版，界限写全
    assert (
        err.get("max") == 20 and "value" not in err
    )  # 不回显模型写的值（写的是 0，不出现在回包里）


def test_a_valid_stroke_is_unaffected():
    assert _plan(FRAME, _shape("pore", _in_frame(), strokePt=0.1))["ok"]


def test_hint_is_empty_for_codes_without_extra_detail():
    assert ve.error_hint({"code": "bad_op", "index": 0}) == ""


# ------------------------------------------------------------------ 核对回包点名压住它的对象


def test_failed_text_check_names_the_overlapping_object_in_the_text():
    out = {
        "changed": [
            {"id": "s_aaa", "name": "示意图框 · frame"},
            {"id": "t_bbb", "name": "标签 · 细胞膜"},
        ],
        "failed": [
            {"check": "text", "status": "fail", "item": "s_aaa", "detail": {"with": ["t_bbb"]}},
            {
                "check": "text",
                "status": "fail",
                "item": "s_ccc",
                "detail": {"with": ["canvas:t_user0001"]},
            },
            {"check": "page", "status": "fail", "item": "s_aaa"},
        ],
    }
    text = server._failed_text(out)
    assert "text·s_aaa" in text and "t_bbb" in text and "标签 · 细胞膜" in text
    assert "t_user0001" in text and "画布上原有" in text
    assert "page·s_aaa" in text
    assert "overlapped by" in text  # 英文版


def test_failed_text_keeps_the_old_shape_when_there_is_no_detail():
    out = {"failed": [{"check": "page", "status": "fail", "item": "s_aaa"}]}
    assert server._failed_text(out) == "page·s_aaa"


def test_edit_error_lines_append_the_engine_hint():
    err = {"code": "unknown_ref", "index": 0, "field": "flux", "target": "later", "forward": True}
    line = server._edit_error_lines([copy.deepcopy(err)])[0]
    assert "unknown_ref" in line and "later" in line and "放在前面" in line


def test_failed_text_says_which_side_runs_off_the_page():
    """#2914 F27：`page` 核对失败要说超出哪一边、多少（`at` 取中心还是左上角这类误会，只看检查名看不出来）。"""
    out = {
        "failed": [
            {
                "check": "page",
                "status": "fail",
                "item": "s_aaa",
                "detail": {
                    "page_mm": [180, 90],
                    "bounds_mm": [-5.0, 10.0, 75.0, 70.0],
                    "overflow_mm": {"left": 5.0},
                },
            }
        ]
    }
    text = server._failed_text(out)
    assert text.startswith("page·s_aaa") and "左 5.0 mm" in text and "180×90" in text


def test_missing_base_revision_is_a_missing_argument_not_a_changed_layout():
    """#2914 F28：没带 `base_revision` 回 `bad_arguments`（说缺参数），不是 `layout_changed`。"""
    for args in ({}, {"base_revision": ""}, {"base_revision": 3}):
        with pytest.raises(server.bridge.BridgeError) as exc:
            server._base_revision(args)
        assert exc.value.code == "bad_arguments" and exc.value.extra["missing"] == "base_revision"
    assert server._base_revision({"base_revision": "abc"}) == "abc"
