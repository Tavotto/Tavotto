"""画布摘要的画法归纳、体积与不外发（ADR 0235 §四、§十）和排版意图的核对（§五）。

判据的主语：

* 「不外发」量的是**摘要整串 JSON 与发给模型的提示文本**里有没有种入的哨兵（数据值、脚本路径、刻度文字、标题、自由文字、没起名的系列显示名）；
  **不**用「没有数字」当判据——坐标轴范围本来就是数字；
* 「体积」量的是每图字符数与整份字符数，以及超过 12 张后是否降级、降级个数是否如实记在 `elided`；
* 「意图核对」量的是 `layoutintent.check` 的返回：合法原样规整，任一条不过 → `(None, 原因码)`，**不部分采纳**。
"""

from __future__ import annotations

import json

import pytest

from tavotto.engine import layoutarrange as la, layoutdigest as ld, layoutintent as li


def _el(gid, role, label=None, identity=None, **editable):
    el = {"gid": gid, "role": role, "bbox": [0.1, 0.1, 0.8, 0.8], "label": label}
    if identity:
        el["identity"] = identity
    if editable:
        el["editable"] = [{"prop": k, "value": v} for k, v in editable.items()]
    return el


def _manifest(n_series=2, x="Time (min)", y="Signal (a.u.)", legend=True, colorbar=False):
    els = [
        _el(
            "axes_0", "axes", xlim=[0, 60], ylim=[0.123456, 98.7654], xscale="linear", yscale="log"
        ),
        _el("axes_0.xlabel", "axis_label", f"X 轴 “{x}”", text=x),
        _el("axes_0.ylabel", "axis_label", f"Y 轴 “{y}”", text=y),
        _el("axes_0.title", "title", "SECRET-TITLE", text="SECRET-TITLE"),
        _el("axes_0.xticks", "ticks", None),
        _el("axes_0.xticklabel_0", "ticklabel", "SECRET-TICK", text="SECRET-TICK"),
        _el("axes_0.texts_0", "text", "SECRET-FREE", text="SECRET-FREE"),
    ]
    for i in range(n_series):
        els.append(_el(f"axes_0.lines_{i}", "line", f"Sample {i}", identity=f"label:Sample {i}"))
    els.append(_el("axes_0.lines_x", "line", "线 9"))  # 没起名：界面显示名，不是曲线名
    if legend:
        els.append(_el("axes_0.legend", "legend", "图例"))
    if colorbar:
        els.append(_el("axes_0.colorbar", "colorbar", "色条"))
    return {"size_mm": [80, 60], "elements": els}


def _canvas(n=3):
    objs = [
        {
            "id": f"o_panel{i:03d}",
            "type": "panel",
            "x": 10 + (i - 1) % 2 * 90,
            "y": 10 + (i - 1) // 2 * 70,
            "w": 80,
            "h": 60,
            "fileId": f"figs/fig{i}.py",
            "fileKind": "pdf",
            "overrides": [],
        }
        for i in range(1, n + 1)
    ]
    return {"id": "c", "page": {"w": 200, "h": 300}, "objects": objs}


def _measured(canvas, manifests=None, unmeasured=None):
    scope = [o["id"] for o in canvas["objects"]]
    digest = ld.build(canvas, scope=scope)
    panels = {
        f"P{i}": {"panel": o, "draw_manifest": (manifests or {}).get(f"P{i}", _manifest())}
        for i, o in enumerate(canvas["objects"], start=1)
        if f"P{i}" not in (unmeasured or {})
    }
    return ld.with_measured(digest, panels, unmeasured)


# ------------------------------------------------------------------ 画法的归纳


def test_describe_manifest_keeps_only_the_approved_kinds_of_facts():
    d = ld.describe_manifest(_manifest(colorbar=True))
    assert d["kind"] == "line" and d["legend"] is True and d["colorbar"] is True
    assert d["axes"] == [
        {
            "x_title": "Time (min)",
            "y_title": "Signal (a.u.)",
            "xlim": [0.0, 60.0],
            "ylim": [0.1235, 98.77],
            "yscale": "log",
        }
    ]
    assert d["series"] == ["Sample 0", "Sample 1"]  # 没起名的「线 9」不算
    blob = json.dumps(d, ensure_ascii=False)
    for secret in ("SECRET-TITLE", "SECRET-TICK", "SECRET-FREE", "线 9"):
        assert secret not in blob, secret


def test_kind_is_mixed_when_several_families_and_series_are_capped():
    m = _manifest(n_series=12)
    m["elements"].append(_el("axes_0.bars_0", "bar", "B", identity="label:B"))
    d = ld.describe_manifest(m)
    assert d["kind"] == "mixed" and len(d["series"]) == ld.MAX_SERIES and d["series_more"] == 5
    assert all(len(s) <= ld.MAX_SERIES_CHARS for s in d["series"])
    long = {"elements": [_el("axes_0.lines_0", "line", "x" * 80, identity="label:" + "x" * 80)]}
    assert len(ld.describe_manifest(long)["series"][0]) == ld.MAX_SERIES_CHARS


def test_with_measured_marks_unmeasured_honestly_and_compares_with_the_previous_figure():
    canvas = _canvas(3)
    manifests = {"P2": _manifest(x="Dose (mg)"), "P3": _manifest()}
    out = _measured(canvas, manifests, unmeasured={"P1": "no_script"})
    f1, f2, f3 = out["figures"]
    assert f1["measured"] is False and f1["unmeasured"] == "no_script" and "axes" not in f1
    assert f2["measured"] is True and "same_as_prev" not in f2  # 上一张没量到：不比
    assert f3["same_as_prev"] == {
        "x_title": False,
        "y_title": True,
        "xlim": True,
        "ylim": True,
        "series": True,
    }


def test_out_of_scope_figures_are_geometry_only_and_raster_frozen_are_not_measured():
    canvas = _canvas(3)
    canvas["objects"][0]["fileKind"] = "raster"
    canvas["objects"][1]["figureSnapshot"] = {"k": 1}
    digest = ld.build(canvas, scope=[o["id"] for o in canvas["objects"][:2]])
    panels = {
        f"P{i}": {"panel": o, "draw_manifest": _manifest()}
        for i, o in enumerate(canvas["objects"], 1)
    }
    out = ld.with_measured(digest, panels)
    f1, f2, f3 = out["figures"]
    assert f1["measured"] is False and f2["measured"] is False  # 位图 / 冻结拼合的图不是现画的
    assert "measured" not in f3 and "axes" not in f3 and f3["in_scope"] is False


# ------------------------------------------------------------------ 体积


@pytest.mark.parametrize("n", [2, 3, 4, 6, 8])
def test_digest_size_stays_within_the_per_figure_budget(n):
    canvas = _canvas(n)
    out = _measured(canvas, {f"P{i}": _manifest(n_series=8) for i in range(1, n + 1)})
    for fig in out["figures"]:
        assert (
            len(json.dumps(fig, ensure_ascii=False, separators=(",", ":"))) <= ld.MAX_FIGURE_CHARS
        ), fig["ref"]
    assert "elided" not in out


def test_more_than_twelve_figures_degrade_to_frames_and_axis_titles_and_say_so():
    canvas = _canvas(16)
    out = _measured(canvas, {f"P{i}": _manifest(n_series=8) for i in range(1, 17)})
    full = [f for f in out["figures"] if "legend" in f]
    slim = out["figures"][ld.MAX_FULL_FIGURES :]
    assert len(full) == ld.MAX_FULL_FIGURES and out["elided"] == 4
    for f in slim:
        assert "series" not in f and "kind" not in f and "legend" not in f
        assert f["axes"][0] == {"x_title": "Time (min)", "y_title": "Signal (a.u.)"}  # 轴标题还在
    assert len(json.dumps(out, ensure_ascii=False, separators=(",", ":"))) <= ld.MAX_DIGEST_CHARS


# ------------------------------------------------------------------ 不外发（摘要 + 提示整串）


def test_nothing_secret_reaches_the_prompt_even_with_a_hostile_canvas():
    canvas = _canvas(3)
    canvas["objects"][0].update(
        name="SECRET-NAME", script="/Users/x/SECRET-SCRIPT.py", groupNames={"g": "SECRET-GROUP"}
    )
    canvas["objects"].append(
        {"id": "t1", "type": "text", "x": 0, "y": 0, "w": 5, "h": 5, "text": "SECRET-CANVAS-TEXT"}
    )
    clean = la.check_canvas(canvas)
    scope = [o["id"] for o in clean["objects"]]
    digest = ld.build(clean, scope=scope)
    panels = {
        f"P{i}": {"panel": o, "draw_manifest": _manifest()}
        for i, o in enumerate(clean["objects"], 1)
    }
    digest = ld.with_measured(digest, panels)
    system, user = la.build_prompt("排成一个故事", digest, max_chars=48_000)
    sent = system + user + json.dumps(digest, ensure_ascii=False)
    for secret in (
        "SECRET-NAME",
        "SECRET-SCRIPT",
        "SECRET-GROUP",
        "SECRET-CANVAS-TEXT",
        "SECRET-TITLE",
        "SECRET-TICK",
        "SECRET-FREE",
    ):
        assert secret not in sent, secret
    # 隐私句列出的都在：文件名、轴标题、系列名
    for expected in ("figs/fig1.py", "Time (min)", "Sample 0"):
        assert expected in sent, expected


def test_data_meaning_rows_ride_with_the_digest_and_carry_no_values():
    """数据含义（维护者 2026-12-07 批准补句）：与单图助手同一份事实；只有变量名 / 单位 / 点数，没有数值；摘要体积仍在上限内。"""
    canvas = _canvas(2)
    scope = [o["id"] for o in canvas["objects"]]
    digest = ld.build(canvas, scope=scope)
    panels = {
        f"P{i}": {"panel": o, "draw_manifest": _manifest()}
        for i, o in enumerate(canvas["objects"], 1)
    }
    meaning = {
        "version": 1,
        "series": [
            {
                "gid": "axes_0.lines_0",
                "x": {"name": "time", "unit": "min"},
                "y": {"name": "conversion"},
            }
        ],
    }
    out = ld.with_measured(digest, panels, None, {"P1": meaning})
    rows = out["figures"][0]["meaning"]
    assert rows and "time" in rows[0] and "min" in rows[0] and "conversion" in rows[0]
    assert "meaning" not in out["figures"][1]  # 没有就不写
    for fig in out["figures"]:
        assert (
            len(json.dumps(fig, ensure_ascii=False, separators=(",", ":"))) <= ld.MAX_FIGURE_CHARS
        )


# ------------------------------------------------------------------ 意图核对

SCOPE = ["P1", "P2", "P3", "P4"]


def _ok(**kw):
    base = {
        "order": ["P3", "P1", "P2", "P4"],
        "compare": [["P1", "P2"]],
        "emphasis": "P3",
        "rationale": "先讲主结果",
    }
    return {**base, **kw}


def test_intent_check_accepts_a_valid_intent_and_normalises_it():
    got, why = li.check(_ok(), SCOPE)
    assert why is None and got == _ok()
    only_reason, why = li.check({"rationale": "按位置排即可"}, SCOPE)
    assert why is None and only_reason == {
        "order": [],
        "compare": [],
        "emphasis": None,
        "rationale": "按位置排即可",
    }
    assert li.check(None, SCOPE) == (None, None)


@pytest.mark.parametrize(
    "bad, reason",
    [
        (_ok(order=["P1", "P2", "P3"]), "intent_order_incomplete"),  # 缺一张
        (_ok(order=["P1", "P1", "P2", "P3"]), "intent_order_incomplete"),  # 重复
        (_ok(order=["P1", "P2", "P3", "P9"]), "intent_unknown_ref"),
        (_ok(compare=[["P1", "P2"], ["P2", "P3"]]), "intent_compare_invalid"),  # 组相交
        (_ok(compare=[["P1"]]), "intent_compare_invalid"),  # 一组至少两张
        (_ok(compare=[["P1", "P1"]]), "intent_compare_invalid"),
        (_ok(compare=[["P1", "P7"]]), "intent_unknown_ref"),
        (_ok(emphasis="P9"), "intent_emphasis_invalid"),
        (_ok(rationale=""), "intent_no_rationale"),
        (_ok(rationale="   "), "intent_no_rationale"),
        ({k: v for k, v in _ok().items() if k != "rationale"}, "intent_no_rationale"),
        (_ok(rationale=7), "intent_bad_shape"),
        (_ok(order="P1"), "intent_bad_shape"),
        (_ok(extra=1), "intent_bad_shape"),
        ("P1 P2", "intent_bad_shape"),
    ],
)
def test_intent_check_discards_the_whole_intent_on_any_violation(bad, reason):
    assert li.check(bad, SCOPE) == (None, reason)
    assert reason in li.REASONS


def test_validate_drops_a_bad_intent_whole_and_keeps_the_rest():
    refs = {f"P{i}": f"o{i}" for i in range(1, 4)}
    bad = {
        "intent": "arrange",
        "reply": "先讲 P3",
        "layout_intent": {"order": ["P1"], "rationale": "x"},
    }
    out = la.validate(bad, refs)
    assert out["layout_intent"] is None and out["intent_dropped"] == "intent_order_incomplete"
    assert out["reply"] == "先讲 P3"
    good = {
        "intent": "arrange",
        "reply": "按结果优先",
        "layout_intent": {"order": ["P3", "P1", "P2"], "emphasis": "P3", "rationale": "结果图先讲"},
    }
    out = la.validate(good, refs)
    assert out["layout_intent"]["order"] == ["P3", "P1", "P2"] and "intent_dropped" not in out
    # 选择题与合规意图同时出现：以意图为准、丢掉选择题（ADR 0235 2026-12-09 修订（二），用户拍板「直接排」）
    asking = {**good, "choices": [{"question": "先讲什么？", "options": ["结果", "方法"]}]}
    kept = la.validate(asking, refs)
    assert kept["layout_intent"]["order"] == ["P3", "P1", "P2"] and not kept.get("choices")


def test_the_story_prompt_cites_only_guidance_that_exists_and_asks_for_intent_not_coordinates():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    text = (root / "src/tavotto/profiles/sciviz_guidance.json").read_text(encoding="utf-8")
    for gid in la.STORY_GUIDANCE_IDS:
        assert f'"id": "{gid}"' in text, gid
    system = la.system_prompt("zh-CN")
    for gid in la.STORY_GUIDANCE_IDS:
        assert gid in system, gid
    assert "只给意图" in system and "rationale" in system and "选择题" in system
    assert "English" in la.system_prompt("en-US")


def test_a_second_figure_hidden_or_unmeasured_never_breaks_the_digest():
    canvas = _canvas(2)
    out = ld.with_measured(ld.build(canvas, scope=[o["id"] for o in canvas["objects"]]), {}, None)
    assert [f["measured"] for f in out["figures"]] == [False, False]


def test_series_names_come_out_of_the_display_label_only_for_named_elements():
    """真 manifest 的显示名是「曲线 “Sample B”」；只有脚本起了名字的元素（有 `identity`）才算系列，没起名的「曲线 3」不算。"""
    m = {
        "elements": [
            _el("axes_0.lines_0", "line", "曲线 “Sample B”", identity="ab12"),
            _el("axes_0.lines_1", "line", "曲线 2"),
        ]
    }
    assert ld.describe_manifest(m)["series"] == ["Sample B"]


# ------------------------------------------------------------------ 各图已有的序号标签（维护者 2026-12-08 批准并入隐私句）


def _lab(i, text, x, y, w=6, h=4):
    return {"id": f"lab{i}", "type": "text", "x": x, "y": y, "w": w, "h": h, "text": text}


def test_existing_panel_labels_ride_with_the_digest_and_nothing_else_from_the_canvas_text():
    canvas = _canvas(3)
    px = [(o["x"], o["y"]) for o in canvas["objects"]]
    canvas["objects"] += [
        _lab(1, " (a) ", px[0][0] - 3, px[0][1] - 3),  # 外框外侧一点点：仍算这张图的
        _lab(2, "(B)", px[1][0] + 1, px[1][1] + 1),
        _lab(
            3, "(c) SECRET-LABEL-TAIL", px[2][0] + 1, px[2][1] + 1
        ),  # 不是纯标签：普通画布文字，不进
        _lab(4, "SECRET-FREE-CANVAS-TEXT", px[2][0] + 2, px[2][1] + 2),
        {**_lab(5, "(d)", px[2][0] + 1, px[2][1] + 1), "hidden": True},
    ]
    clean = la.check_canvas(canvas)
    assert sorted(o["text"] for o in clean["objects"] if o["type"] == "text") == ["(B)", "(a)"]
    assert set(clean["objects"][-1]) <= {"id", "type", "x", "y", "w", "h", "text"}
    digest = ld.build(clean, scope=[o["id"] for o in clean["objects"] if o["type"] == "panel"])
    assert [f.get("label") for f in digest["figures"]] == ["(a)", "(B)", None]
    blob = json.dumps(digest, ensure_ascii=False)
    assert "SECRET" not in blob


def test_a_label_belongs_to_one_figure_only_and_is_cut_to_eight_characters():
    assert ld.MAX_LABEL_CHARS == 8
    canvas = _canvas(2)
    px, py = canvas["objects"][0]["x"], canvas["objects"][0]["y"]
    # 一个标签压在两张图的交界处：只归离左上角最近的那一张
    canvas["objects"].append(_lab(1, "(a)", px + 1, py + 1))
    clean = la.check_canvas(canvas)
    digest = ld.build(clean, scope=[o["id"] for o in clean["objects"] if o["type"] == "panel"])
    assert sum(1 for f in digest["figures"] if "label" in f) == 1
    assert ld.clean_text("(a)" * 10, ld.MAX_LABEL_CHARS) == "(a)(a)(a"[:8]


def test_the_plugin_path_reads_labels_through_the_same_check(tmp_path):
    canvas = _canvas(2)
    canvas["objects"].append(_lab(1, "(a)", canvas["objects"][0]["x"], canvas["objects"][0]["y"]))
    canvas["objects"].append(_lab(2, "SECRET-PLUGIN-TEXT", 0, 0))
    clean = la.check_canvas(canvas)
    assert "SECRET-PLUGIN-TEXT" not in json.dumps(clean, ensure_ascii=False)
    assert any(o.get("text") == "(a)" for o in clean["objects"])
