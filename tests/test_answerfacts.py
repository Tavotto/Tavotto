"""结构块第三期（ADR 0245 第七节）：程序算的色觉对照 / 印刷尺寸 / 期刊对照，以及它们在 `answerblocks.clean` 里的规整。"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tavotto.engine import answerblocks as ab, answerfacts as af


def _el(gid: str, role: str, **fields) -> dict:
    return {
        "gid": gid,
        "role": role,
        "label": gid,
        "editable": [{"prop": k, "value": v} for k, v in fields.items()],
    }


RED_GREEN = {
    "elements": [
        _el("l1", "line", color="#d62728", label="对照"),
        _el("l2", "line", color="#2ca02c", label="低剂量"),
        _el("l3", "line", color="#1f77b4", label="高剂量"),
        _el("fig", "figure", size_mm=[131, 90]),
        _el("t1", "ticklabel", fontsize=8),
        _el("t2", "title", fontsize=10),
    ]
}
OKABE_ITO = {
    "elements": [
        _el(f"l{i}", "line", color=c, label=f"s{i}")
        for i, c in enumerate(["#0072B2", "#E69F00", "#009E73"])
    ]
}
NATURE = {
    "name": "Nature",
    "chosen": True,
    "rules": {"single_column_width_mm": 89, "double_column_width_mm": 183, "min_font_size_pt": 7},
}


# --------------------------------------------------------------------------- 系列颜色
def test_series_colors_follow_palette_props_and_skip_decorations_hidden_and_none():
    m = {
        "elements": [
            _el("a", "line", color="#D62728", label="甲"),
            _el("b", "line", color="#d62728", label="重复色"),  # 同色只算一次
            {**_el("c", "line", color="#000000"), "palette_series": False},  # 装饰线
            _el("d", "line", color="#123456", visible=False),
            _el("e", "scatter", facecolor="none"),
            _el("f", "scatter", facecolor="#abc", label="_child0"),  # 下划线开头的 label 不当名字
            _el("g", "text", color="#ff0000"),  # 不是系列
        ]
    }
    got = af.series_colors(m)
    assert got == [{"name": "甲", "color": "#d62728"}, {"name": "f", "color": "#aabbcc"}]


def _bars():
    """真 manifest 的形状：`palette_groups` 是每根柱的颜色序号，柱的 gid 是 `<组>.bar_<k>`，`-1` = 空心柱。"""
    return [
        {
            **_el("ax.bs", "bar_series", facecolor="#111111", label="组"),
            "palette_groups": [0, 0, 1, -1],
        },
        _el("ax.bs.bar_0", "bar", facecolor="#ff0000"),
        _el("ax.bs.bar_1", "bar", facecolor="#ff0000"),
        _el("ax.bs.bar_2", "bar", facecolor="#00ff00"),
        _el("ax.bs.bar_3", "bar", facecolor="none"),
    ]


def test_bar_series_with_per_bar_colors_counts_each_color():
    assert [s["color"] for s in af.series_colors({"elements": _bars()})] == ["#ff0000", "#00ff00"]


# --------------------------------------------------------------------------- 整套换配色 / 换色带要改的格子
def test_palette_slots_follow_bars_bands_and_errorbar_lines_but_leave_references():
    rel = lambda a, b: {"type": "errorbar->series", "from": a, "to": b, "confidence": "certain"}  # noqa: E731
    m = {
        "elements": [
            _el("ax.l0", "line", color="#ff0000", label="甲"),
            _el("ax.l1", "line", color="#ff0000", label="甲（另一子图）"),  # 同色 = 同一格
            _el("ax.ref", "line", color="#808080", label=""),  # 参考线
            _el("ax.k", "line", color="#000000", label="乙"),  # 有名字的黑线是系列
            _el("ax.e0", "errorbar", color="#0000ff"),  # 自己就是一条系列
            _el("ax.e1", "errorbar", color="#00ffff"),  # 归甲，跟着甲走
            _el("ax.f", "fill", facecolor="#ff0000"),
        ],
        "relations": {"relations": [rel("ax.e0", "ax.e0"), rel("ax.e1", "ax.l0")]},
        "palette_unclaimed": 1,
    }
    assert af.palette_slots(m) == [
        ("#ff0000", [("ax.l0", "color"), ("ax.l1", "color"), ("ax.f", "facecolor")]),
        ("#000000", [("ax.k", "color")]),
        ("#0000ff", [("ax.e0", "color")]),
    ]
    assert [c for c, _ in af.palette_slots({"elements": _bars()})] == ["#ff0000", "#00ff00"]


@pytest.mark.parametrize(
    "extra, top",
    [
        ({**_el("ax.v", "fill", facecolor="#123456"), "palette_body": True}, {}),  # 箱线 / 小提琴
        (
            _el("ax.f", "fill", facecolor="#123456"),
            {"palette_unclaimed": 1},
        ),  # 与哪条系列都不同色的面
        (_el("ax.s", "scatter", facecolor="none", label="空心"), {}),  # 颜色不是一个色值
    ],
)
def test_palette_slots_give_up_when_a_series_cannot_be_told(extra, top):
    line = _el("ax.l", "line", color="#ff0000", label="甲")
    assert af.palette_slots({"elements": [line]}) is not None
    assert af.palette_slots({"elements": [line, extra], **top}) is None


def test_a_figure_with_only_unnamed_black_lines_still_has_slots():
    assert af.palette_slots({"elements": [_el("ax.l", "line", color="#000000", label="")]})


def test_colormap_targets_prefer_the_colorbar():
    img, bar = _el("a.im", "image", cmap="jet"), _el("b.cb", "colorbar", cmap="jet")
    assert af.colormap_targets({"elements": [img, bar]}) == [("b.cb", "cmap")]
    assert af.colormap_targets({"elements": [img]}) == [("a.im", "cmap")]
    assert af.colormap_targets({"elements": []}) is None


def test_shows_palette_rejects_leftover_old_colors():
    def fig(line, handle):
        return {
            "elements": [
                _el("a.l", "line", color=line, label="甲"),
                _el("a.t", "legend_text", handle_color=handle),
            ]
        }

    before, ch = fig("#ff0000", "#ff0000"), [{"gid": "a.l", "prop": "color", "value": "#0072B2"}]
    assert af.shows_palette(before, fig("#0072b2", "#0072b2"), ch)
    assert not af.shows_palette(before, fig("#0072b2", "#ff0000"), ch), "图例还是旧颜色"
    assert not af.shows_palette(before, before, ch), "没换上"
    heat = lambda *v: {"elements": [_el(f"a.{i}", "image", cmap=x) for i, x in enumerate(v)]}  # noqa: E731
    cm = [{"gid": "a.0", "prop": "cmap", "value": "RdBu_r"}]
    assert af.shows_palette(heat("jet", "jet"), heat("RdBu_r", "RdBu_r"), cm)
    assert not af.shows_palette(heat("jet", "jet"), heat("RdBu_r", "jet"), cm), "漏了一张热图"


def test_a_palette_sharing_one_color_with_the_figure_still_gets_a_thumbnail():
    """新配色里有一种恰好就是原来的颜色：那一条「没变」是正常的，不能因此整张缩略图不画。"""
    from tavotto.engine import changeplan as cp

    def fig(a, b):
        els = [_el("ax0.line0", "line", color=a), _el("ax0.line1", "line", color=b)]
        for e in els:
            e["editable"][0]["type"] = "color"
        return {"elements": els}

    before, after = fig("#0072b2", "#ff0000"), fig("#0072b2", "#e69f00")
    changes = [
        {"gid": "ax0.line0", "prop": "color", "value": "#0072b2"},
        {"gid": "ax0.line1", "prop": "color", "value": "#e69f00"},
    ]
    draw = lambda _patches: (b"png", after)  # noqa: E731
    took = lambda man: af.shows_palette(before, man, changes)  # noqa: E731
    assert cp.option_render([], changes, before, draw, check=took)[0] == b"png"
    assert cp.option_render([], changes, before, draw) is None, "普通方案仍要求每条都真的变了"


# --------------------------------------------------------------------------- 色觉
def test_vision_flags_red_green_under_deutan_but_not_okabe_ito():
    v = af.vision(RED_GREEN)
    rows = {r["mode"]: r for r in v["rows"]}
    assert [r["mode"] for r in v["rows"]] == list(af.VISION_MODES)
    assert rows["normal"]["pairs"] == []
    assert [0, 1] in rows["deutan"]["pairs"]
    assert rows["normal"]["colors"][0] == "#d62728"  # 正常视觉原样
    ok = {r["mode"]: r["pairs"] for r in af.vision(OKABE_ITO)["rows"]}
    assert ok["deutan"] == [] and ok["protan"] == []
    assert "「对照」与「低剂量」几乎分不开" in af.vision_fact(v)


def test_vision_needs_two_colors():
    assert af.vision({"elements": [_el("a", "line", color="#000000")]}) is None
    assert af.vision({}) is None


# --------------------------------------------------------------------------- 印刷尺寸
def test_fit_scales_width_and_smallest_font_to_each_column():
    f = af.fit(RED_GREEN, NATURE)
    assert (
        f["width_mm"] == 131
        and f["font_pt"] == 8
        and f["limit_pt"] == 7
        and f["journal"] == "Nature"
    )
    single, double = f["columns"]
    assert single == {"id": "single", "mm": 89, "scale": 0.68, "font_pt": 5.4}
    assert double["id"] == "double" and double["font_pt"] == 11.2
    line = af.fit_fact(f)
    assert "缩到 68%" in line and "8 pt → 5.4 pt" in line and "规范最小字号 7 pt" in line


def test_fit_needs_width_and_column():
    assert af.fit(RED_GREEN, None) is None
    assert af.fit(OKABE_ITO, NATURE) is None  # 没有图宽


# --------------------------------------------------------------------------- 期刊对照
def test_journals_in_longest_match_whole_words_and_order():
    assert af.journals_in("Nature 和 Science 有什么不同？") == ["nature", "science"]
    # 「Nature Communications」不另算一本 Nature；别名也认
    assert af.journals_in("Nature Communications 跟 JACS 比") == [
        "nature-communications",
        "journal-of-the-american-chemical-society",
    ]
    assert af.journals_in("naturescience") == []  # 英文名要整词
    assert af.journals_in("") == [] and af.journals_in(None) == []


def test_journal_table_from_catalog_marks_differences_and_unset_values():
    t = af.journal_table(["nature", "nature-communications"])
    assert [j["id"] for j in t["journals"]] == ["nature", "nature-communications"]
    rows = {r["id"]: r for r in t["rows"]}
    assert rows["single_mm"]["values"] == [89.0, 88.0] and rows["single_mm"]["differs"]
    assert rows["min_dpi"]["differs"] is False
    assert af.cell("min_font_pt", None) == "未规定"
    assert af.journal_table(["nature"]) is None  # 一本不成对照
    assert af.journal_table(["nature", "no-such-journal"]) is None


def test_build_respects_switches():
    ctx = af.build(
        RED_GREEN,
        NATURE,
        "Nature 和 Science 差在哪",
        vision_on=False,
        fit_on=True,
        journals_on=False,
    )
    assert ctx.vision is None and ctx.journals is None and ctx.fit is not None
    assert len(ctx.facts) == 1 and ctx.facts[0].startswith("印刷尺寸")


# --------------------------------------------------------------------------- 规整
def _all_on(**kw):
    return dict(
        colormaps=True,
        point=True,
        tune=True,
        sketch=True,
        vision=True,
        fit=True,
        journals=True,
        steps=True,
        looks=True,
        **kw,
    )


def test_computed_kinds_take_data_from_context_not_from_the_model():
    ctx = af.build(RED_GREEN, NATURE, "Nature 和 Science，颜色色盲分得清吗")
    a, md, _ = ab.clean(
        {"lead": "红绿两组分不开。", "main": {"kind": "vision", "rows": "模型编的"}},
        ctx=ctx,
        **_all_on(),
    )
    assert a["main"]["kind"] == "vision" and a["main"]["series"][0]["name"] == "对照"
    assert "**绿色弱**" in md and "对照 与 低剂量" in md
    a, md, _ = ab.clean(
        {"lead": "太小。", "main": {"kind": "fit", "target": "single"}}, ctx=ctx, **_all_on()
    )
    assert a["main"]["target"] == "single" and a["main"]["columns"][0]["font_pt"] == 5.4
    assert "8 pt → 5.4 pt" in md
    a, md, _ = ab.clean(
        {"lead": "差在单栏宽。", "main": {"kind": "journals"}}, ctx=ctx, **_all_on()
    )
    assert a["main"]["kind"] == "journals" and "| 单栏宽 |" in md


def test_fit_target_falls_back_to_the_closest_column():
    ctx = af.build(RED_GREEN, NATURE, None)
    a, _, _ = ab.clean(
        {"lead": "x", "main": {"kind": "fit", "target": "triple"}}, ctx=ctx, **_all_on()
    )
    assert a["main"]["target"] == "double"  # 131 mm 离 183（×1.40）比离 89（×0.68）近


def test_computed_kinds_without_data_or_switch_keep_only_the_lead():
    a, md, _ = ab.clean(
        {"lead": "分得清。", "main": {"kind": "vision"}}, ctx=af.AnswerContext(), **_all_on()
    )
    assert a == {"lead": "分得清。"} and md == "分得清。"
    ctx = af.build(RED_GREEN, NATURE, "配色分得清吗")
    on = _all_on()
    on["vision"] = False
    a, _, _ = ab.clean({"lead": "分得清。", "main": {"kind": "vision"}}, ctx=ctx, **on)
    assert "main" not in a


def test_steps_and_looks():
    a, md, _ = ab.clean(
        {
            "lead": "分三步。",
            "main": {
                "kind": "steps",
                "items": [{"text": "拆成系列", "done": True}, "加右轴", {"text": ""}],
            },
        },
        **_all_on(),
    )
    assert a["main"]["items"] == [{"text": "拆成系列", "done": True}, {"text": "加右轴"}]
    assert "1. 拆成系列（已满足）" in md
    # 不到两步不画成步骤，那一步的字留下
    a, _, _ = ab.clean({"lead": "x", "main": {"kind": "steps", "items": ["只有一步"]}}, **_all_on())
    assert a == {"lead": "x", "main": {"kind": "text", "text": "- 只有一步"}}
    opts = {
        "kind": "options",
        "items": [{"title": "括号", "look": "sig-bracket"}, {"title": "星号", "look": "sig-stars"}],
    }
    a, _, _ = ab.clean({"lead": "x", "main": opts}, **_all_on())
    assert [o["look"] for o in a["main"]["items"]] == ["sig-bracket", "sig-stars"]
    # 一部分没有（或编的）→ 全部去掉
    opts["items"][1]["look"] = "made-up"
    a, _, _ = ab.clean({"lead": "x", "main": opts}, **_all_on())
    assert all("look" not in o for o in a["main"]["items"])
    off = _all_on()
    off["looks"] = False
    opts["items"][1]["look"] = "sig-stars"
    assert all(
        "look" not in o for o in ab.clean({"lead": "x", "main": opts}, **off)[0]["main"]["items"]
    )


def test_prompt_unchanged_when_third_phase_switches_are_off(monkeypatch):
    off = {
        k: False
        for k in (
            "vision",
            "fit",
            "journals",
            "steps",
            "looks",
            "previews",
            "relations",
            "tune_live",
        )
    }
    monkeypatch.setattr(ab.config, "load", lambda: {"ai": {"answer_blocks": off}})
    base = ab.prompt_rules()
    assert "vision" not in base and "`steps`" not in base and "look" not in base
    monkeypatch.setattr(
        ab.config,
        "load",
        lambda: {
            "ai": {
                "answer_blocks": {
                    **{k: True for k in ("vision", "fit", "journals", "steps", "looks")},
                    "tune_live": False,
                    "relations": False,  # 它按批准的写法改前文一处（不另给按钮），另有自己的测试
                }
            }
        },
    )
    on = ab.prompt_rules()
    assert on.startswith(base.rsplit("- 配色目录 id：", 1)[0])
    for word in (
        '"kind": "vision"',
        '"kind": "fit"',
        '"kind": "journals"',
        '"kind": "steps"',
        "sig-bracket",
    ):
        assert word in on


def test_duplicate_looks_are_dropped():
    opts = {
        "kind": "options",
        "items": [
            {"title": "左上角", "look": "legend-inside"},
            {"title": "右下角", "look": "legend-inside"},
            {"title": "图外右侧", "look": "legend-outside"},
        ],
    }
    a, _, _ = ab.clean({"lead": "x", "main": opts}, **_all_on())
    assert all("look" not in o for o in a["main"]["items"])


def test_phase3_defaults_after_eval(monkeypatch):
    """12-22 评测后（Desk c-bc2ebb28b3）：四种默认开，带示意的方案仍默认关。"""
    monkeypatch.setattr(ab.config, "load", lambda: {})
    assert [ab.sub_enabled(k) for k in ("vision", "fit", "journals", "steps", "looks")] == [
        True,
        True,
        True,
        True,
        False,
    ]
    monkeypatch.setattr(
        ab.config, "load", lambda: {"ai": {"answer_blocks": {"vision": False, "looks": True}}}
    )
    assert ab.sub_enabled("vision") is False and ab.sub_enabled("looks") is True


def test_vision_facts_only_when_the_question_is_about_color_print_or_a_check():
    """Desk c-0fbb29fd4f：问字号、线宽、图例位置时不带色觉事实，免得回答里顺带一句。"""
    for q in (
        "红绿两条线色盲分得清吗？",
        "黑白打印还能看清吗",
        "帮我看看这张图有什么问题",
        "这张图能直接投 Nature 吗？",
        "Is this colorblind safe?",
        "红绿两条线分得清吗？",
        "转成黑白还能区分吗？",
        "Is this safe for deuteranopia?",
        "Can readers tell the lines apart in grayscale?",
    ):
        assert af.build(RED_GREEN, None, q).vision is not None, q
    for q in ("线宽多少比较合适？", "图例放在哪里比较好？", "刻度字号调到多大合适？", None):
        ctx = af.build(RED_GREEN, None, q)
        assert ctx.vision is None and not any(f.startswith("色觉") for f in ctx.facts), q


def test_legend_corner_looks_and_concept_triptych_follow_the_looks_switch():
    """c-109fbfd9e3 A / B：图例图内四角各有一张示意；概念题的三联示意跟着 looks 开关（默认关）。"""
    opts = {
        "kind": "options",
        "items": [
            {"title": "左上角", "look": "legend-inside-tl"},
            {"title": "右下角", "look": "legend-inside-br"},
        ],
    }
    a, _, _ = ab.clean({"lead": "x", "main": opts}, **_all_on())
    assert [o["look"] for o in a["main"]["items"]] == ["legend-inside-tl", "legend-inside-br"]
    raw = {
        "lead": "看数据量。",
        "main": {"kind": "text", "text": "点少时画原始点。"},
        "sketch": "err-styles",
    }
    assert ab.clean(raw, **_all_on())[0]["sketch"] == "err-styles"
    off = _all_on()
    off["looks"] = False
    assert "sketch" not in ab.clean(raw, **off)[0]
    on = _all_on()
    on["sketch"] = False  # 第二期示意图开关管不着它
    assert ab.clean(raw, **on)[0]["sketch"] == "err-styles"


def test_option_changes_are_shape_checked_and_only_kept_with_the_previews_switch():
    good = [{"gid": "l1", "prop": "linewidth", "value": 2}]
    items = [
        {"title": "粗", "changes": good},
        {"title": "太多", "changes": good * 7},
        {"title": "缺值", "changes": [{"gid": "l1", "prop": "linewidth"}]},
    ]
    on = _all_on()
    on["previews"] = True
    rows = ab.clean({"lead": "x", "main": {"kind": "options", "items": items}}, **on)[0]["main"][
        "items"
    ]
    assert [r.get("changes") for r in rows] == [good, None, None]
    off = _all_on()
    off["previews"] = False
    rows = ab.clean({"lead": "x", "main": {"kind": "options", "items": items}}, **off)[0]["main"][
        "items"
    ]
    assert all("changes" not in r for r in rows)


def test_previews_rule_only_with_its_switch(monkeypatch):
    """12-22 评测后默认开（Desk c-f0ea981ae2）：只有显式 False 才关。"""
    monkeypatch.setattr(ab.config, "load", lambda: {})
    assert ab.PREVIEWS_RULE in ab.prompt_rules()
    monkeypatch.setattr(ab.config, "load", lambda: {"ai": {"answer_blocks": {"previews": False}}})
    assert ab.PREVIEWS_RULE not in ab.prompt_rules()


def test_option_marks_box_the_changed_element_and_skip_whole_figure_boxes():
    from tavotto.engine import changeplan as cp

    man = {
        "size_mm": [90, 60],
        "elements": [
            {"gid": "lg", "bbox": [0.1, 0.1, 0.2, 0.2], "editable": []},
            {"gid": "ax", "bbox": [0, 0, 1, 1], "editable": []},
        ],
    }
    assert cp.option_marks(man, [{"gid": "lg"}]) == {"aspect": 1.5, "box": [0.1, 0.1, 0.2, 0.2]}
    assert cp.option_marks(man, [{"gid": "ax"}]) == {"aspect": 1.5}
    assert cp.option_marks({}, [{"gid": "lg"}]) == {}


def test_refresh_recomputes_from_the_current_elements_with_the_same_functions():
    """回答跟着图走（ADR 0245）：同一个函数、同一套阈值；期刊对照与图无关，不在能重算的里面。"""
    assert af.LIVE_KINDS == ("vision", "fit", "relations")
    assert af.refresh("vision", RED_GREEN, None) == af.vision(RED_GREEN)
    assert af.refresh("fit", RED_GREEN, NATURE) == af.fit(RED_GREEN, NATURE)
    assert af.refresh("fit", RED_GREEN, None) is None
    assert af.refresh("journals", RED_GREEN, NATURE) is None


# --------------------------------------------------------------------------- 对应关系核对
#: 真 worker 的输出（`scripts/eval/answer_blocks/corpus/figs.py` 的三张图，只裁掉用不到的元素与属性）
WORKER = json.loads(
    (Path(__file__).parent / "fixtures" / "answer_relations_worker.json").read_text(
        encoding="utf-8"
    )
)


def test_relations_from_real_worker_output():
    rows = {k: af.relations(m)["rows"] for k, m in WORKER.items()}
    leg, err = rows["RelLegend"]
    assert (leg["type"], leg["name"], leg["props"]) == ("legend", "Control", ["color"])
    assert leg["a"] == {"shape": "line", "color": "#1f77b4", "marker": "o"}
    assert leg["b"]["color"] == "#d62728"
    # 误差棒自己没有系列名：用图例里的那个名字
    assert (err["type"], err["name"], err["with"]) == ("errorbar", "Low dose", "High dose")
    assert err["a"] == {"shape": "err", "color": "#2ca02c"} and err["b"]["color"] == "#ff7f0e"
    (cond,) = rows["RelPanels"]
    assert (cond["name"], cond["panels"], cond["props"]) == ("WT", [2, 1], ["color"])
    assert (cond["a"]["color"], cond["b"]["color"]) == ("#009e73", "#0072b2")
    (ax,) = rows["RelTwin"]
    assert (ax["side"], ax["name"], ax["with"]) == ("right", "Humidity", "Temperature")
    assert ax["a"]["color"] == "#d62728" and ax["b"]["color"] == "#1f77b4"


def test_relations_ok_only_when_everything_was_compared():
    """图例三项里有一项没比成（unchecked）、一项不一致：不说「图例都一致」；两个子图四项全比过才说。"""
    assert af.relations(WORKER["RelLegend"])["ok"] == []
    assert af.relations(WORKER["RelPanels"])["ok"] == [{"type": "legend", "count": 4}]
    cut = copy.deepcopy(WORKER["RelPanels"])
    cut["relations"]["truncated"] = ["relations"]
    assert af.relations(cut)["ok"] == []


def test_relations_unknown_is_none_and_rows_over_the_limit_are_counted():
    bad = copy.deepcopy(WORKER["RelTwin"])
    bad["relations"]["status"] = "unknown"
    assert af.relations(bad) is None and af.relations({"elements": []}) is None
    many = copy.deepcopy(WORKER["RelTwin"])
    many["relations"]["findings"] *= 8
    got = af.relations(many)
    assert len(got["rows"]) == af.MAX_REL_ROWS and got["more"] == 2


def test_relations_card_needs_the_switch_and_a_mismatch(monkeypatch):
    ctx = af.build(WORKER["RelLegend"], None, "这张图有什么问题", relations_on=True)
    assert ctx.relations and any(f.startswith("对应关系核对") for f in ctx.facts)
    out, md, _ = ab.clean(
        {"lead": "有 2 处。", "main": {"kind": "relations"}}, relations=True, ctx=ctx
    )
    assert out["main"]["kind"] == "relations" and len(out["main"]["rows"]) == 2
    for r in ctx.relations["rows"]:
        assert af.relation_text(r) in md
    off, _, _ = ab.clean({"lead": "x", "main": {"kind": "relations"}}, relations=False, ctx=ctx)
    assert "main" not in off
    # 都对得上：没有卡、没有那句事实（模型看不到就不会用）
    fine = copy.deepcopy(WORKER["RelPanels"])
    fine["relations"]["findings"] = []
    assert af.build(fine, None, "有什么问题", relations_on=True).relations is None
    assert not af.build(WORKER["RelLegend"], None, "有什么问题").facts[1:]
    # 12-22 评测后默认开（Desk c-331bfcea6e）：只有显式 False 才关，关着时提示与没有这种卡时一样
    monkeypatch.setattr(ab.config, "load", lambda: {})
    assert ab.RELATIONS_RULE in ab.prompt_rules()
    assert "`ask` / `relations` 时不写" in ab.prompt_rules()
    monkeypatch.setattr(ab.config, "load", lambda: {"ai": {"answer_blocks": {"relations": False}}})
    assert ab.RELATIONS_RULE not in ab.prompt_rules()
    assert ab.PROMPT_RULES_HEAD in ab.prompt_rules()


def test_misplaced_fields_still_reach_the_user():
    """12-22 评测里模型放错字段的两种原样输出：解释文字与结论都不能丢。"""
    out, md, _ = ab.clean(
        {
            "lead": "由你定。",
            "main": {"kind": "sketch", "sketch": "sd-sem", "text": "SD 是离散程度。"},
        },
        sketch=True,
    )
    assert out["main"] == {"kind": "text", "text": "SD 是离散程度。"} and out["sketch"] == "sd-sem"
    assert "SD 是离散程度。" in md
    flat = {"intent": "question", "lead": "有两处。", "main": {"kind": "relations"}, "note": "另外"}
    assert ab.answer_of(flat) == {k: flat[k] for k in ("lead", "main", "note")}
    assert ab.answer_of({"answer": {"lead": "a"}, "lead": "b"}) == {"lead": "a"}
    assert ab.answer_of({"intent": "question", "reply": "原话", "lead": "b"}) is None


def _scatter(gid, shape):
    f = {"prop": "marker", "value": "original", "marker_current": shape}
    return {"gid": gid, "role": "scatter", "label": "散点 “WT”", "editable": [f]}


def test_relation_samples_draw_the_marker_on_the_figure_not_the_selected_value():
    """散点没换过标记时 `value` 是 `original`；两端要画图上真实的形状（Codex #3236）。"""
    path = {"kind": "path", "vertices": [[0, 0], [0.5, 0.5]], "codes": None}
    f = {
        "check": "condition-style-mismatch",
        "subject": "axes_1.s",
        "other": "axes_0.s",
        "axes": "axes_1",
        "props": ["marker"],
        "detail": {"label": "WT"},
    }
    axes = [{"gid": f"axes_{i}", "role": "axes", "label": f"子图 {i + 1}"} for i in (0, 1)]

    def ends(a, b):
        els = [*axes, _scatter("axes_1.s", a), _scatter("axes_0.s", b)]
        (r,) = af.relations({"elements": els, "relations": {"status": "ok", "findings": [f]}})[
            "rows"
        ]
        return r["a"], r["b"]

    named = {"kind": "named", "name": "^"}
    assert ends(named, {"kind": "named", "name": "s"}) == (
        {"shape": "mark", "marker": "^"},
        {"shape": "mark", "marker": "s"},
    )
    a, b = ends(path, {"kind": "multiple"})
    assert a == {"shape": "mark", "marker": "custom", "path": path}
    assert b == {"shape": "bar"}, "说不出形状就只给色块"


def test_errorbars_are_not_called_consistent_when_one_group_was_never_compared():
    link = {"type": "errorbar->series", "confidence": "certain", "check": "consistent"}
    ents = [{"gid": f"axes_0.errorbar_{i}", "kind": "errorbar"} for i in (0, 1)]
    rel = {"status": "ok", "relations": [link], "entities": ents[:1]}
    assert af.relations({"elements": [], "relations": rel})["ok"] == [
        {"type": "errorbar", "count": 1}
    ]
    assert af.relations({"elements": [], "relations": {**rel, "entities": ents}})["ok"] == []


def test_min_font_measures_drawn_text_not_legend_container():
    m = {
        "elements": [
            _el("lg", "legend", fontsize=5, title_fontsize=5),  # 容器上的设置器不量
            _el("lg.texts_0", "legend_text", fontsize=10),
            _el("lg2", "legend", visible=False),
            _el("lg2.texts_0", "legend_text", fontsize=4),  # 整体藏起来的图例里的条目不量
            _el("t", "text", fontsize=9),
        ]
    }
    assert af.min_font_pt(m) == 9.0


def test_journal_table_does_not_invent_base_profile_fallbacks():
    t = af.journal_table(["acta-materialia", "nature"])
    rows = {r["id"]: r for r in t["rows"]}
    assert "min_dpi" in rows and rows["min_dpi"]["values"] == [None, 300.0]
    assert rows["min_dpi"]["differs"]
