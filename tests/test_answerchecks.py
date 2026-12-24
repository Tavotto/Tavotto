"""检查清单跟着图走（ADR 0245）：带数字的行由程序认领，图改过之后重新量、重新判。"""

from __future__ import annotations

import time

import pytest

from tavotto.engine import answerchecks as ac

STD = {
    "rules": {"single_column_width_mm": 89, "double_column_width_mm": 183, "min_font_size_pt": 7}
}


def _el(gid, role, **fields):
    return {
        "gid": gid,
        "role": role,
        "editable": [{"prop": k, "value": v} for k, v in fields.items()],
    }


def fig(legend=6, tick=10, axis=10, lw=1.5, size=(120, 80), cmap="jet"):
    return {
        "elements": [
            _el("figure", "figure", size_mm=list(size)),
            _el("a.legend", "legend", fontsize=99, visible=True),
            _el("a.legend.texts_0", "legend_text", fontsize=legend),
            _el("a.xticks", "ticks", fontsize=tick),
            _el("a.xlabel", "axis_label", fontsize=axis),
            _el("a.l", "line", linewidth=lw, linestyle="-"),
            _el("a.im", "image", cmap=cmap),
        ]
    }


def bound(label, value, status="warn", hint="", man=None, std=STD):
    row = {"label": label, "value": value, "status": status, **({"hint": hint} if hint else {})}
    ac.bind({"main": {"kind": "checks", "items": [row]}}, man or fig(), std)
    return row


def after(row, man, std=STD):
    return ac.refresh([row], man, std)[0]


@pytest.mark.parametrize(
    "label, value, hint, fixed, want, half",
    [
        ("图例字号", "6 pt（刻度 10 pt）", "提到 8–9 pt 更易读", {"legend": 8}, "8 pt", {"legend": 7}),
        ("图例字号偏小", "6 pt", "比刻度 10 pt 小，和刻度字号统一", {"legend": 10}, "10 pt", {"legend": 9}),
        ("字号不统一", "刻度 10 pt，图例 6 pt", "全图文字统一成同一字号", {"legend": 10}, "10 pt", {"legend": 9}),
        ("曲线线宽", "1.5 pt", "加到 2 pt 更扎实", {"lw": 2}, "2 pt", {"lw": 1.8}),
        ("图宽", "120 mm", "Nature 单栏 89、双栏 183 mm", {"size": (89, 60)}, "89 mm", {"size": (100, 60)}),
        ("图幅", "120 × 80 mm", "应为单栏 89 mm", {"size": (89, 60)}, "89 × 60 mm", {"size": (100, 60)}),
        ("色带配色", "jet 彩虹色", "换成发散色带", {"cmap": "RdBu_r"}, "RdBu_r", {"cmap": "viridis"}),
    ],
)  # fmt: skip
def test_a_row_ticks_only_when_its_own_goal_is_met(label, value, hint, fixed, want, half):
    row = bound(label, value, hint=hint)
    assert after(row, fig()) == {}, "图没变：这一行照旧"
    assert after(row, fig(**fixed)) == {"value": want, "ok": True}
    assert after(row, fig(**half))["ok"] is False


def test_the_standard_judges_only_when_it_agrees_with_the_model():
    row = bound("图例字号", "6 pt", "fail", "低于期刊要求")
    assert row["live"]["goal"] == {"standard": True}
    assert after(row, fig(legend=7)) == {"value": "7 pt", "ok": True}
    # 规范说合格、模型说要改：程序没有判据，只更新数值，不替它打勾
    row = bound("刻度字号", "10 pt", "warn", "看着偏大")
    assert "goal" not in row["live"]
    assert after(row, fig(tick=9)) == {"value": "9 pt"}
    # 原来合格、改坏了：判定翻过来
    row = bound("刻度字号", "10 pt", "ok")
    assert after(row, fig(tick=5)) == {"value": "5 pt", "ok": False}


@pytest.mark.parametrize(
    "label, value",
    [
        ("图例字号", "8 pt"),  # 与量到的对不上
        ("图例位置", "右上角"),
        ("色条标题字号", "6 pt"),  # 量的不是这一处
        ("坐标轴线宽", "1.5 pt"),
        ("图例字号", "6 号"),
        ("色带标题", "log2 fold change"),
    ],
)
def test_rows_the_program_cannot_vouch_for_are_left_alone(label, value):
    row = bound(label, value)
    assert "live" not in row and after(row, fig()) is None


def test_both_ends_of_a_target_range_count():
    for man, start in ((fig(), "6 pt"), (fig(legend=12), "12 pt")):
        row = bound("图例字号", start, hint="调到 8–9 pt", man=man)
        assert row["live"]["goal"] == {"min": 8, "max": 9}
        assert ac.clean_spec(row["live"]) is not None
        assert after(row, fig(legend=8.5)) == {"value": "8.5 pt", "ok": True}
        for size in (7, 20):
            assert after(row, fig(legend=size))["ok"] is False


@pytest.mark.parametrize(
    "rules, label, value, good, bad",
    [
        ({"min_font_size_pt": 7, "max_font_size_pt": 12}, "刻度字号", "10 pt", {"tick": 12}, {"tick": 20}),
        ({"min_font_size_pt": 7}, "刻度字号", "10 pt", {"tick": 72}, {"tick": 100}),
        ({"min_font_size_pt": 6, "absolute_min_font_size_pt": 8}, "刻度字号", "10 pt", {"tick": 8}, {"tick": 7}),
        ({"max_font_size_pt": 12, "legend_min_font_size_pt": 6, "legend_max_font_size_pt": 9}, "图例字号", "8 pt", {"legend": 9}, {"legend": 10}),
        ({"min_line_width_pt": 0.5, "line_widths_pt": ["0.5", "1.5"]}, "曲线线宽", "1.5 pt", {"lw": 0.5}, {"lw": 2.3}),
    ],
)  # fmt: skip
def test_the_standard_applies_every_bound_the_preflight_does(rules, label, value, good, bad):
    std = {"rules": rules}
    man = fig(legend=8)
    row = bound(label, value, "ok", man=man, std=std)
    assert row["live"]["goal"] == {"standard": True}
    assert after(row, fig(**{"legend": 8, **good}), std)["ok"] is True
    assert after(row, fig(**{"legend": 8, **bad}), std)["ok"] is False


def test_vague_hints_are_not_goals():
    for hint in (
        "提到与刻度字号相近",
        "与轴标签统一或略小一档",
        "按目标期刊核对",
        "提到 7 pt，标题加到 9 pt",
    ):
        assert "goal" not in bound("图例字号", "6 pt", hint=hint, std=None)["live"], hint


def test_a_thing_that_left_the_figure_is_unknown_not_ok():
    row = bound("图例字号", "6 pt", hint="提到 8 pt")
    gone = fig()
    gone["elements"] = [e for e in gone["elements"] if e["role"] != "legend_text"]
    assert after(row, gone) is None


@pytest.mark.parametrize(
    "live",
    [
        None, 1, {}, {"measure": "x"}, {"measure": "font", "roles": []}, {"measure": "font", "roles": ["x"]},
        {"measure": "font", "goal": {}}, {"measure": "font", "goal": {"min": "8"}}, {"measure": "font", "goal": {"any": [1]}},
        {"measure": "cmap", "goal": {"min": 1}}, {"measure": "font", "goal": {"same": "ticks"}}, {"measure": "font", "x": 1},
    ],
)  # fmt: skip
def test_specs_from_the_page_are_shape_checked(live):
    assert ac.clean_spec(live) is None
    assert ac.refresh([{"live": live, "value": "6 pt"}, 3], fig(), STD) == [None, None]


@pytest.mark.parametrize(
    "text",
    ["0" * 20000, "0" + "\t" * 20000, "0 " * 10000, "0." * 10000],
    ids=["digits", "tabs", "spaced", "dotted"],
)
def test_long_digit_runs_do_not_stall_the_number_patterns(text):
    """模型的文字不限长：不封顶时一串两万个 0 要匹配几十秒。"""
    start = time.process_time()
    assert not any(p.search(text) for p in (ac._PT, ac._MM, ac._SIZE))
    # wallclock-ok: 实测 CPU 时间最慢 3.6 ms ；上限 = 2 s（约 550 倍）；反证 = 不封顶时两万个 0 要几十秒
    assert time.process_time() - start < 2
