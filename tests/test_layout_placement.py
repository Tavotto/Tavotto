"""主图的大小与方位（ADR 0235 2026-12-09 修订，用户选方案 A）：用户说的「主图占几行几列、放在哪一侧」要真生效，
助手说版面要按**求解结果**说。

判据的主语：
* `layoutintent.check` / `sidecar_fields`：发给组件的第一轮 payload 里的 `span`（含 `side`）；
* `quicklayout.plan`：回包 `intent.layout`（由求解结果的 `grid` 算出，与模型的话无关）与 `intent.dropped`；
* 端到端：真拉起开源桩组件 `tests/fixtures/pro_echo`（握手报 / 不报 `caps`），宿主自己问组件的协议版本与能力。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tavotto.engine import (
    layoutarrangeapply as aa,
    layoutintent as li,
    license as engine_license,
    prohost,
    quicklayout,
)

SCOPE = ["P1", "P2", "P3"]
BASE = {"order": ["P1", "P2", "P3"], "emphasis": "P1", "rationale": "P1 是主结果"}


# ------------------------------------------------------------------ 意图核对


def test_check_keeps_span_and_placement_and_leaves_them_out_when_unsaid():
    got, why = li.check({**BASE, "span": [2, 2], "placement": "left"}, SCOPE)
    assert why is None and got["span"] == [2, 2] and got["placement"] == "left"
    plain, _ = li.check(BASE, SCOPE)
    assert set(plain) == {"order", "compare", "emphasis", "rationale"}  # 没说 = 沿用自动规则


@pytest.mark.parametrize(
    "extra, reason",
    [
        ({"span": [2]}, "intent_bad_shape"),
        ({"span": [0, 2]}, "intent_bad_shape"),
        ({"span": [2, True]}, "intent_bad_shape"),
        ({"span": "2x2"}, "intent_bad_shape"),
        ({"placement": "middle"}, "intent_bad_shape"),
        ({"span": [1, 2], "emphasis": None}, "intent_emphasis_invalid"),
        ({"placement": "top", "emphasis": None}, "intent_emphasis_invalid"),
    ],
)
def test_check_rejects_bad_span_or_placement_with_the_existing_reason_codes(extra, reason):
    got, why = li.check({**BASE, **extra}, SCOPE)
    assert got is None and why == reason and why in li.REASONS


def test_check_leaves_the_size_cap_to_the_component():
    """3 × 1 形状没问题，超出 2 × 2 由组件回 `span_too_big`（界面用现有的「主图放不下跨格」一句）。"""
    got, why = li.check({**BASE, "span": [3, 1]}, SCOPE)
    assert why is None and got["span"] == [3, 1]


# ------------------------------------------------------------------ 发给组件的字段


def test_user_span_2x2_left_is_sent_as_span_with_side():
    intent = {
        **BASE,
        "order": ["p1", "p2", "p3"],
        "emphasis": "p1",
        "span": [2, 2],
        "placement": "left",
    }
    got = li.sidecar_fields(intent, 3, placement_ok=True)
    assert got["span"] == {"ref": "p1", "rows": 2, "cols": 2, "side": "left", "explicit": True}


def test_user_span_1x2_top_overrides_the_automatic_size():
    intent = {"emphasis": "p2", "span": [1, 2], "placement": "top"}
    assert li.sidecar_fields(intent, 8, placement_ok=True)["span"] == {
        "ref": "p2", "rows": 1, "cols": 2, "side": "top", "explicit": True,
    }  # fmt: skip


def test_explicit_is_only_marked_when_the_user_gave_the_size():
    """用户 2026-12-09 裁决：只有用户明确给了 span 才放宽到三分之二；自动规则给的跨格不带 explicit（上限仍是一半）。"""
    auto = li.sidecar_fields({"emphasis": "p1", "placement": "left"}, 3, placement_ok=True)
    assert auto["span"] == {"ref": "p1", "rows": 1, "cols": 2, "side": "left"}
    said = li.sidecar_fields({"emphasis": "p1", "span": [2, 2]}, 3, placement_ok=True)
    assert said["span"]["explicit"] is True


def test_side_is_not_sent_to_a_component_without_the_capability():
    intent = {"emphasis": "p1", "span": [2, 2], "placement": "left"}
    assert li.sidecar_fields(intent, 5) == {"span": {"ref": "p1", "rows": 2, "cols": 2}}


def test_unsaid_size_keeps_the_automatic_rule_and_two_figures_get_a_one_cell_side():
    assert li.sidecar_fields({"emphasis": "p1"}, 3) == {"span": {"ref": "p1", "rows": 1, "cols": 2}}
    assert li.sidecar_fields({"emphasis": "p1"}, 7)["span"] == {"ref": "p1", "rows": 2, "cols": 2}
    assert li.sidecar_fields({"emphasis": "p1"}, 2) == {}
    two = li.sidecar_fields({"emphasis": "p1", "placement": "left"}, 2, placement_ok=True)
    assert two == {"span": {"ref": "p1", "rows": 1, "cols": 1, "side": "left"}}


# ------------------------------------------------------------------ 按求解结果说版面


def _grid(rows, cols, cells, spans=None):
    return {"rows": rows, "cols": cols, "cells": cells, "spans": spans or {}}


def test_describe_reads_the_side_from_the_grid():
    left = _grid(2, 4, {"a": [0, 0], "b": [0, 2], "c": [0, 3], "d": [1, 2]}, {"a": [2, 2]})
    assert li.describe(left, "a") == {
        "rows": 2,
        "cols": 4,
        "main": {"key": "a", "span": [2, 2], "side": "left"},
    }
    top = _grid(2, 2, {"a": [0, 0], "b": [1, 0], "c": [1, 1]}, {"a": [1, 2]})
    assert li.describe(top, "a")["main"]["side"] == "top"
    # 2026-12-09 联调的那一版：主图跨上面一整行、另两张在下面——说「上方」，不说「左侧」
    assert li.sides_of(top, "a") == ["top"]


def test_describe_says_no_side_when_the_main_figure_does_not_own_an_edge():
    mid = _grid(3, 3, {"a": [1, 1], "b": [0, 0], "c": [2, 2]})
    assert li.describe(mid, "a")["main"]["side"] is None
    assert li.describe(mid, None) == {"rows": 3, "cols": 3}
    assert li.describe(None, "a") is None


def test_describe_prefers_the_requested_side_when_several_hold():
    one_row = _grid(1, 2, {"a": [0, 0], "b": [0, 1]})
    assert li.sides_of(one_row, "a") == ["left"]
    col = _grid(2, 1, {"a": [0, 0], "b": [1, 0]})
    assert li.describe(col, "a", "top")["main"]["side"] == "top"


# ------------------------------------------------------------------ quicklayout.plan（注入的求解器）

SIZE = [30.0, 22.0]
AX = [0.2, 0.15, 0.75, 0.7]
INK = (0.5 / 30, 5.0 / 22, 1 - 0.5 / 30, 1 - 0.5 / 22)


def _manifest():
    return {
        "size_mm": list(SIZE),
        "elements": [
            {"gid": "figure", "role": "figure", "bbox": [0, 0, 1, 1], "ink_bbox": list(INK)},
            {"gid": "axes_0", "role": "axes", "bbox": list(AX), "editable": [{"prop": "aspect", "value": "auto"}]},
        ],
    }  # fmt: skip


def _panels(n):
    return [
        quicklayout.Panel(
            key=f"k{i + 1}",
            rel_id=f"k{i + 1}.pdf",
            base=[],
            box=[0.0, i * 30.0, *SIZE],
            render=lambda _p: {"manifest": _manifest()},
        )
        for i in range(n)
    ]


@pytest.fixture
def licensed(monkeypatch):
    monkeypatch.setattr(engine_license, "has", lambda _f: True)
    # 假排法的几何不讲轴线对齐：这里的主语是发给组件的字段与 `intent.layout`，排版验收（`check`）由真组件的用例管
    monkeypatch.setattr(quicklayout, "check", lambda *_a, **_k: [])


def _plan(n, intent, **kw):
    return quicklayout.plan(
        _panels(n), [], page={"w": 180, "h": 200, "margin": 2}, target="double", gap_mm=3.0,
        profile={"severity": {}}, label_pt=9.0, fix_spec=False, canvas="keep", intent=intent, **kw,
    )  # fmt: skip


def _fake_solver(seen, *, result_intent=None):
    """开源测试替身：与 pro_echo 的假排法同一个思路（给了 side 主图贴那一边，否则主图跨上面一整行）。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "pro_echo_main",
        Path(__file__).parent / "fixtures" / "pro_echo" / "tavotto_pro" / "fake_layout.py",
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    def solver(payload):
        seen.append(payload)
        out = mod.fake_quick_layout(payload)
        if result_intent is not None:
            out["intent"] = result_intent
        return out

    return solver


def _keys(n, **extra):
    return {
        "order": [f"k{i + 1}" for i in range(n)],
        "emphasis": "k1",
        "rationale": "主结果",
        **extra,
    }


def test_plan_2x2_left_reaches_the_component_and_the_layout_says_left(licensed):
    seen: list = []
    out = _plan(5, _keys(5, span=[2, 2], placement="left"), solver=_fake_solver(seen), pro_api=2,
                pro_caps=frozenset({li.CAP_PLACEMENT}))  # fmt: skip
    assert seen[0]["span"] == {"ref": "p1", "rows": 2, "cols": 2, "side": "left", "explicit": True}
    it = out["intent"]
    assert it["applied"] and "dropped" not in it
    assert it["layout"] == {
        "rows": 2,
        "cols": 4,
        "main": {"key": "k1", "span": [2, 2], "side": "left"},
    }


def test_plan_1x2_top_and_the_layout_says_top(licensed):
    seen: list = []
    out = _plan(3, _keys(3, span=[1, 2], placement="top"), solver=_fake_solver(seen), pro_api=2,
                pro_caps=frozenset({li.CAP_PLACEMENT}))  # fmt: skip
    assert seen[0]["span"] == {"ref": "p1", "rows": 1, "cols": 2, "side": "top", "explicit": True}
    assert out["intent"]["layout"]["main"] == {"key": "k1", "span": [1, 2], "side": "top"}


def test_plan_size_only_negotiates_and_sends_explicit(licensed):
    """只给大小、不给方位（「P1 占两行两列」）：也问组件能力，认就带 explicit（上限三分之二），不发 side。"""
    seen: list = []
    out = _plan(3, _keys(3, span=[2, 2]), solver=_fake_solver(seen), pro_api=2,
                pro_caps=frozenset({li.CAP_PLACEMENT}))  # fmt: skip
    assert seen[0]["span"] == {"ref": "p1", "rows": 2, "cols": 2, "explicit": True}
    assert out["intent"]["applied"] and "dropped" not in out["intent"]
    assert (out["intent"]["layout"]["rows"], out["intent"]["layout"]["cols"]) == (2, 3)


def test_plan_size_only_on_an_old_component_sends_no_explicit_and_drops_nothing(licensed):
    seen: list = []
    out = _plan(3, _keys(3, span=[2, 2]), solver=_fake_solver(seen), pro_api=2,
                pro_caps=frozenset())  # fmt: skip
    assert seen[0]["span"] == {"ref": "p1", "rows": 2, "cols": 2}
    assert out["intent"]["applied"] and "dropped" not in out["intent"]


def test_plan_without_the_capability_drops_placement_and_says_what_was_really_done(licensed):
    """旧组件（1.0.1-t1，pro_api 2 不报 caps）：side 不发；结果里主图没贴左边 = dropped 记 placement，版面照实说。"""
    seen: list = []
    out = _plan(5, _keys(5, span=[2, 2], placement="left"), solver=_fake_solver(seen), pro_api=2,
                pro_caps=frozenset())  # fmt: skip
    assert "side" not in seen[0]["span"]
    it = out["intent"]
    assert it["dropped"] == ["placement"]
    assert it["layout"]["main"]["side"] != "left"


def test_plan_over_the_cap_falls_back_with_the_components_reason(licensed):
    out = _plan(3, _keys(3, span=[2, 2], placement="left"), pro_api=2,
                pro_caps=frozenset({li.CAP_PLACEMENT}),
                solver=_fake_solver([], result_intent={"applied": False, "reason": "span_too_big"}))  # fmt: skip
    it = out["intent"]
    assert it["applied"] is False and it["reason"] == "span_too_big"
    assert li.reason_class(it["reason"]) == "span"
    assert "dropped" not in it  # 整份没排成时不另记方位
    assert "main" not in it["layout"]  # 没按主图排：只说行列，不点主图


def test_plan_unsaid_size_and_side_is_unchanged(licensed):
    """用户没说大小 / 方位：发给组件的字段与修订前一致（3 张 → 主图 1 × 2、不带 side），也不问组件的能力。"""
    seen: list = []
    out = _plan(3, _keys(3), solver=_fake_solver(seen), pro_api=2)
    assert seen[0]["span"] == {"ref": "p1", "rows": 1, "cols": 2}
    assert seen[0]["order"] == ["p1", "p2", "p3"]
    assert "dropped" not in out["intent"]


# ------------------------------------------------------------------ 插件的复述：实际版面那一行


def test_echo_first_line_is_the_actual_layout():
    by_id = {"k1": "P1", "k2": "P2"}
    facts = {"rows": 2, "cols": 4, "main": {"key": "k1", "span": [2, 2], "side": "left"}}
    assert aa.layout_line(facts, by_id) == "实际版面：2 行 4 列；主图 P1 占 2 行 2 列，位于左侧。"
    assert aa.layout_line({"rows": 1, "cols": 2}, by_id) == "实际版面：1 行 2 列。"
    assert aa.layout_line(None, by_id) is None
    res = {"intent": {"applied": True, "tier": 2, "layout": facts}}
    assert aa.echo_lines({"objects": []}, {"objects": []}, res, {"P1": "k1", "P2": "k2"})[
        0
    ].startswith("实际版面")


# ------------------------------------------------------------------ 端到端：真拉起桩组件，宿主自己问版本与能力


@pytest.fixture
def echo_sidecar(monkeypatch, tmp_path, licensed):
    monkeypatch.delenv(engine_license.ENV_HARD_OFF, raising=False)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv(engine_license.ENV_ENDPOINT, "http://127.0.0.1:9")
    monkeypatch.setenv("TAVOTTO_DIAG_DEV_LOOPBACK", "1")
    monkeypatch.setenv(prohost.ENV_PRO_DIR, str(Path(__file__).parent / "fixtures" / "pro_echo"))
    monkeypatch.setenv("PRO_ECHO_API", "2")
    monkeypatch.setattr(prohost, "_crashes", 0)
    prohost.shutdown()
    yield monkeypatch
    prohost.shutdown()


def test_e2e_component_with_the_capability_places_the_main_figure_left(echo_sidecar):
    echo_sidecar.setenv("PRO_ECHO_CAPS", "layout_placement")
    assert li.CAP_PLACEMENT in prohost.caps("quick-layout")
    out = _plan(5, _keys(5, span=[2, 2], placement="left"))
    assert out["intent"]["layout"]["main"] == {"key": "k1", "span": [2, 2], "side": "left"}
    assert "dropped" not in out["intent"]


def test_e2e_old_component_without_caps_gets_no_side_and_the_card_is_told(echo_sidecar):
    echo_sidecar.delenv("PRO_ECHO_CAPS", raising=False)
    assert prohost.caps("quick-layout") == frozenset()
    out = _plan(5, _keys(5, span=[2, 2], placement="left"))
    assert out["intent"]["dropped"] == ["placement"]
    assert out["intent"]["layout"]["main"]["side"] == "top"  # 桩不认 side：主图跨上面一整行


def test_e2e_size_only_asks_the_component_and_gets_2x3(echo_sidecar):
    """只给大小不给方位：宿主也去问组件能力（经真 sidecar 握手），带 explicit，3 张图 2 × 2 = 2 × 3。"""
    echo_sidecar.setenv("PRO_ECHO_CAPS", "layout_placement")
    out = _plan(3, _keys(3, span=[2, 2]))
    it = out["intent"]
    assert (it["layout"]["rows"], it["layout"]["cols"]) == (2, 3) and "dropped" not in it
    assert it["layout"]["main"]["span"] == [2, 2]


def test_e2e_size_only_on_an_old_component_drops_nothing(echo_sidecar):
    echo_sidecar.delenv("PRO_ECHO_CAPS", raising=False)
    out = _plan(3, _keys(3, span=[2, 2]))
    it = out["intent"]
    assert it["applied"] and "dropped" not in it
    assert (it["layout"]["rows"], it["layout"]["cols"]) != (2, 3)  # 没 explicit：桩按旧样子排


# ------------------------------------------------------------------ 两个入口：应用内助手的提示 / 校验，插件工具的 schema


def test_in_app_assistant_keeps_span_and_placement_and_is_told_not_to_describe_positions():
    from tavotto.engine import layoutarrange

    refs = {"P1": "k1", "P2": "k2", "P3": "k3"}
    got = layoutarrange.validate(
        {
            "intent": "arrange",
            "reply": "P1 是主结果，先讲。",
            "layout_intent": {**BASE, "span": [2, 2], "placement": "left"},
        },
        refs,
    )
    assert got["layout_intent"]["span"] == [2, 2] and got["layout_intent"]["placement"] == "left"
    prompt = layoutarrange.system_prompt("zh-CN")
    assert '"span": [2, 2], "placement": "left"' in prompt
    assert "reply 里不写主图或其他图的位置" in prompt


def test_plugin_tool_schema_accepts_span_and_placement():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "codex-plugin" / "mcp"))
    from tavotto_mcp import server

    props = server._arrange_intent_schema()["properties"]
    assert props["placement"]["enum"] == list(li.PLACEMENTS)
    assert props["span"]["minItems"] == props["span"]["maxItems"] == 2


def test_plugin_path_carries_span_and_placement_down_to_the_solver(tmp_path, monkeypatch, licensed):
    """插件：短号意图 → `intent_by_id` → `propose` → `quicklayout.plan`，大小与方位一路带到求解，能力集也透传。"""
    import test_layout_arrange_apply as tla

    refs = {"P1": "o_p1", "P2": "o_p2"}
    got = aa.intent_by_id(
        {
            "order": ["P1", "P2"],
            "emphasis": "P1",
            "span": [1, 2],
            "placement": "top",
            "rationale": "x",
        },
        refs,
    )
    assert got["span"] == [1, 2] and got["placement"] == "top" and got["emphasis"] == "o_p1"
    project = tla._layout(tmp_path)
    seen: list = []
    monkeypatch.setattr(quicklayout, "plan", tla._fake_plan_factory(seen))
    aa.propose(project, "组图", got, render_for=tla._render_for, base_revision=tla._revision(project),
               pro_caps=frozenset({li.CAP_PLACEMENT}))  # fmt: skip
    assert seen[0]["intent"]["span"] == [1, 2] and seen[0]["intent"]["placement"] == "top"
    assert seen[0]["pro_caps"] == frozenset({li.CAP_PLACEMENT})
