"""一键排版（ADR 0199）引擎侧 + 闭源组件宿主（ADR 0198）：用开源示例扩展 `tests/fixtures/pro_echo`，CI 不需要闭源代码。"""

from __future__ import annotations

import contextlib
from pathlib import Path

import pytest

from tavotto.engine import (
    license as engine_license,
    pool,
    preflight,
    profiles,
    prohost,
    quicklayout,
)

ECHO = Path(__file__).parent / "fixtures" / "pro_echo"


# ---------------------------------------------------------------------------
# 宿主
# ---------------------------------------------------------------------------
@pytest.fixture
def dev_mode(monkeypatch, tmp_path):
    monkeypatch.delenv(engine_license.ENV_HARD_OFF, raising=False)  # conftest 全局关着授权
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv(engine_license.ENV_ENDPOINT, "http://127.0.0.1:9")
    monkeypatch.setenv("TAVOTTO_DIAG_DEV_LOOPBACK", "1")
    monkeypatch.setenv(prohost.ENV_PRO_DIR, str(ECHO))
    monkeypatch.setattr(prohost, "_crashes", 0)
    prohost.shutdown()
    yield
    prohost.shutdown()


def test_pro_dir_ignored_without_dev_endpoint(monkeypatch, tmp_path):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv(engine_license.ENV_ENDPOINT, raising=False)
    monkeypatch.setenv(prohost.ENV_PRO_DIR, str(ECHO))
    assert prohost.locate() is None  # 正式安装里设了 TAVOTTO_PRO_DIR 也无效（ADR 0198 §八）


def test_echo_roundtrip(dev_mode):
    assert prohost.locate() == ECHO
    assert prohost.call("echo", {"a": 1}, feature="quick-layout") == {"payload": {"a": 1}}


def test_unsupported_api_is_refused(dev_mode, monkeypatch):
    monkeypatch.setenv("PRO_ECHO_API", "99")
    with pytest.raises(prohost.ProUnavailable) as exc:
        prohost.call("echo", {}, feature="quick-layout")
    assert exc.value.code == "unsupported"


def test_feature_not_offered(dev_mode):
    with pytest.raises(prohost.ProUnavailable) as exc:
        prohost.call("echo", {}, feature="hosted-ai")
    assert exc.value.code == "unsupported"


def test_timeout_and_crash_are_failures(dev_mode):
    with pytest.raises(prohost.ProUnavailable) as exc:
        prohost.call("sleep", {"s": 5}, feature="quick-layout", timeout=0.5)
    assert exc.value.code == "timeout"
    with pytest.raises(prohost.ProUnavailable) as exc:
        prohost.call("crash", {}, feature="quick-layout")
    assert exc.value.code == "crashed"
    with pytest.raises(prohost.ProUnavailable) as exc:
        prohost.call("wrong_id", {}, feature="quick-layout")
    assert exc.value.code == "internal"
    # 同一会话连崩 3 次就停用
    with pytest.raises(prohost.ProUnavailable) as exc:
        prohost.call("echo", {}, feature="quick-layout")
    assert exc.value.code == "crashed"


def test_protocol_error_code_is_closed_set(dev_mode):
    with pytest.raises(prohost.ProUnavailable) as exc:
        prohost.call("nope", {}, feature="quick-layout")
    assert exc.value.code == "unsupported"


# ---------------------------------------------------------------------------
# 操作校验：任何一条不合规整份作废，不做部分应用
# ---------------------------------------------------------------------------
def _panel(key="k", gid_of=None):
    p = quicklayout.Panel(
        key=key, rel_id=f"{key}.pdf", base=[], box=[0, 0, 50, 40], render=lambda _p: {}
    )
    p.gid_of = gid_of or {"e1": "axes_0"}
    return p


PAGE = {"w": 210, "h": 297, "margin": 10}


@pytest.mark.parametrize(
    "op",
    [
        {"op": "panel.delete", "ref": "p1"},
        {"op": "panel.place", "ref": "p9", "x": 0, "y": 0, "w": 10, "h": 10},
        {"op": "panel.place", "ref": "p1", "x": 1990, "y": 0, "w": 50, "h": 10},
        {"op": "panel.place", "ref": "p1", "x": float("nan"), "y": 0, "w": 50, "h": 10},
        {"op": "figure.size", "ref": "p1", "w": 0, "h": 10},
        {
            "op": "axes.position",
            "ref": "p1",
            "element_ref": "e9",
            "x": 0,
            "y": 0,
            "w": 0.5,
            "h": 0.5,
        },
        {"op": "label.place", "ref": "p1", "x": -1, "y": 0},
    ],
)
def test_bad_op_voids_whole_plan(op):
    p = _panel()
    good = {"op": "figure.size", "ref": "p1", "w": 60, "h": 40}
    with pytest.raises(quicklayout.QuickLayoutError) as exc:
        quicklayout._apply_ops([good, op], {"p1": p}, PAGE)
    assert exc.value.code == "invalid_plan"
    assert p.patches == []  # 前面那条合规的也没落


def test_ops_land_as_existing_keys():
    p = _panel()
    quicklayout._apply_ops(
        [
            {"op": "panel.place", "ref": "p1", "x": 10, "y": 12, "w": 60, "h": 40},
            {"op": "figure.size", "ref": "p1", "w": 60, "h": 40},
            # 求解器给 y 向下的外框比例；落成 matplotlib 的 [左, 下, 宽, 高]
            {
                "op": "axes.position",
                "ref": "p1",
                "element_ref": "e1",
                "x": 0.2,
                "y": 0.1,
                "w": 0.7,
                "h": 0.6,
            },
        ],
        {"p1": p},
        PAGE,
    )
    assert p.box == [10.0, 12.0, 60.0, 40.0]
    assert {"gid": "figure", "prop": "size_mm", "value": [60.0, 40.0]} in p.patches
    assert {"gid": "axes_0", "prop": "position", "value": [0.2, 0.3, 0.7, 0.6]} in p.patches


# ---------------------------------------------------------------------------
# 验收指标
# ---------------------------------------------------------------------------
def _manifest(size, axes_bbox, ink=(0.0, 0.0, 1.0, 1.0)):
    return {
        "size_mm": list(size),
        "elements": [
            {"gid": "figure", "role": "figure", "bbox": [0, 0, 1, 1], "ink_bbox": list(ink)},
            {
                "gid": "axes_0",
                "role": "axes",
                "bbox": list(axes_bbox),
                "editable": [{"prop": "aspect", "value": "auto"}],
            },
        ],
    }


def _placed(key, box, axes_bbox, pad=0.5, top=5.0):
    """图框 box；文字外沿在图框内侧 `pad` mm（求解器的 FRAME_PAD），上方另给标签留出 `top` mm。"""
    p = _panel(key)
    p.box = list(box)
    w, h = box[2:]
    ink = (pad / w, top / h, 1 - pad / w, 1 - pad / h)
    p.manifest = _manifest(box[2:], axes_bbox, ink)
    p.size_mm = list(box[2:])
    return p


# 页宽 150、留白 2、图间距 3（按文字外沿）：文字格子宽 71.5，图框 72.5，两列图框 x = 1.5 / 76
A_BOX = [1.5, 1.5, 72.5, 50]
B_BOX = [76.0, 1.5, 72.5, 50]
LABELS = [{"ref": "a", "x": 2, "y": 2}, {"ref": "b", "x": 76.5, "y": 2}]


def test_check_passes_aligned_grid():
    a = _placed("a", A_BOX, [0.2, 0.15, 0.75, 0.7])
    b = _placed("b", B_BOX, [0.2, 0.15, 0.75, 0.7])
    assert quicklayout.check([a, b], 150, 3, 2, LABELS, 9) == []


def test_check_accepts_a_main_figure_spanning_two_rows():
    """主图跨两行（ADR 0235 2026-12-09 修订）：上沿与第一行对齐、下沿与第二行对齐即为对齐；以前按上沿分组，
    主图与第一行的图同组，下沿必然差一整行 → 一律 not_converged，跨行主图从来排不成。"""
    ax = [0.2, 0.15, 0.75, 0.7]
    gap, h = 3.0, 40.0
    main = _placed("m", [1.5, 1.5, 72.5, 2 * h + gap], ax)
    # 小图的轴相对位置按各自图框算到与主图同一条上 / 下线（固定 mm 装饰）
    top_mm, bot_mm = 0.15 * main.box[3], (1 - 0.85) * main.box[3]
    small_ax = [0.2, top_mm / h, 0.75, (h - top_mm - bot_mm) / h]
    a = _placed("a", [76.0, 1.5, 72.5, h], small_ax)
    b = _placed("b", [76.0, 1.5 + h + gap, 72.5, h], small_ax)
    labels = [
        {"ref": "m", "x": 2, "y": 2},
        {"ref": "a", "x": 76.5, "y": 2},
        {"ref": "b", "x": 76.5, "y": 2 + h + gap},
    ]
    metrics = {m_["metric"] for m_ in quicklayout.check([main, a, b], 150, gap, 1.0, labels, 9)}
    assert not {"align_top", "align_bottom"} & metrics


def test_check_catches_misaligned_bottom_and_ink_gap():
    a = _placed("a", A_BOX, [0.2, 0.15, 0.75, 0.7])
    b = _placed("b", [75.0, 1.5, 72.5, 50], [0.2, 0.15, 0.75, 0.68])  # 文字外沿只空 2 mm
    metrics = {m["metric"] for m in quicklayout.check([a, b], 150, 3, 2, LABELS, 9)}
    assert {"align_bottom", "gap"} <= metrics


def test_check_catches_text_touching_frame_and_page_edge():
    # 文字外沿贴着图框（2026-11-20 走查：「Combination」被裁）、离页边不足 2 mm
    a = _placed("a", [0.5, 1.5, 72.5, 50], [0.2, 0.15, 0.75, 0.7], pad=0.0)
    b = _placed("b", B_BOX, [0.2, 0.15, 0.75, 0.7])
    metrics = {m["metric"] for m in quicklayout.check([a, b], 150, 3, 2, LABELS, 9)}
    assert {"edge", "page_edge"} <= metrics


def test_check_catches_scaled_panel_and_label_overlap():
    a = _placed("a", A_BOX, [0.2, 0.15, 0.75, 0.7])
    b = _placed("b", B_BOX, [0.2, 0.15, 0.75, 0.7])
    b.size_mm = [80, 50]  # 图框 ≠ 图幅：缩放了，字号就不再是规范值
    labels = [{"ref": "a", "x": 10, "y": 10}, LABELS[1]]
    metrics = {m["metric"] for m in quicklayout.check([a, b], 150, 3, 2, labels, 9)}
    assert {"scale", "label_overlap"} <= metrics


# ---------------------------------------------------------------------------
# 收敛（2026-12-11 用户实例：四张柱状图第 3 轮只差 0.1 mm，整份作废）
# ---------------------------------------------------------------------------
def _grid_solver(payload):
    """两张图并排、图框与标签都摆到位；轴位置不用动（假图的装饰自己随轮次收）。"""
    cols = payload["arrange"]["columns"] or 2
    ops = []
    for i, p in enumerate(payload["panels"]):
        x, y = ((1.5 + 74.5 * i), 1.5) if cols == 2 else (1.5, 1.5 + 52 * i)
        w = 72.5 if cols == 2 else 147.0
        ops += [
            {"op": "panel.place", "ref": p["ref"], "x": x, "y": y, "w": w, "h": 50},
            {"op": "figure.size", "ref": p["ref"], "w": w, "h": 50},
            {"op": "label.place", "ref": p["ref"], "x": x + 0.5, "y": y + 0.5},
        ]
    cells = {p["ref"]: [0, i] if cols == 2 else [i, 0] for i, p in enumerate(payload["panels"])}
    rows = 1 if cols == 2 else 2
    grid = {
        "rows": rows,
        "cols": cols,
        "cells": cells,
        "col_ratios": [1 / cols] * cols,
        "row_ratios": [1 / rows] * rows,
    }
    return {"ops": ops, "grid": grid}


def _shrinking(key, over):
    """假图：`over(第几次渲染, 图宽)` = 文字比该在的位置多伸出去多少 mm（逼近式收敛的样子）。"""
    calls = {"n": 0, "patches": []}

    def render(patches):
        calls["n"] += 1
        calls["patches"] = list(patches)
        size = next((x["value"] for x in patches if x["prop"] == "size_mm"), [60, 40])
        w, h = size
        ink = (0.5 / w, 5.0 / h, 1 - (0.5 - over(calls["n"], w)) / w, 1 - 0.5 / h)
        return {"manifest": _manifest(size, [0.2, 0.15, 0.7, 0.7], ink), "warnings": []}

    p = quicklayout.Panel(key=key, rel_id=f"{key}.pdf", base=[], box=[0, 0, 60, 40], render=render)
    return p, calls


def _plan(panels, **kw):
    args = {
        "page": PAGE | {"margin": 0},
        "target": "double",
        "gap_mm": 3,
        "profile": {},
        "label_pt": 9,
    }
    return quicklayout.plan(panels, [], fix_spec=False, **({"solver": _grid_solver} | args | kw))


@pytest.fixture
def licensed(monkeypatch):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    monkeypatch.setattr(quicklayout, "target_width", lambda *_a: 150.0)


@pytest.mark.parametrize("fixed_columns", [True, False])
def test_plan_can_defer_a_guide_margin_only_in_automatic_layout(
    licensed, monkeypatch, fixed_columns
):
    held = []
    original = quicklayout._spec_fix

    def watch(p, profile, *, wait_for_axis=False):
        original(p, profile, wait_for_axis=wait_for_axis)
        if wait_for_axis:
            assert p.pending_margin
            held.append(p.key)

    monkeypatch.setattr(quicklayout, "_spec_fix", watch)

    def chart(key, series):
        p, _ = _shrinking(key, lambda *_: 0)
        draw = p.render

        def render(patches):
            response = draw(patches)
            elements = response["manifest"]["elements"]
            for i in range(series):
                elements.append(
                    {
                        "gid": f"axes_0.lines_{i}",
                        "role": "line",
                        "bbox": [0.25, 0.2 + i * 0.04, 0.52, 0.05],
                    }
                )
            aligned = any(x["prop"] == "position" for x in patches)
            # 首轮改完图幅会出界，下一轮挪轴后回到框内。
            left = (
                -0.06 if key == "simple" and patches and not aligned and not fixed_columns else 0.03
            )
            elements.append(
                {
                    "gid": "axes_0.ylabel",
                    "role": "axis_label",
                    "bbox": [left, 0.42, 0.03, 0.12],
                    "editable": [{"prop": "fontsize", "value": 12}, {"prop": "text", "value": "A"}],
                }
            )
            return response

        p.render = render
        return p

    def solve(payload):
        out = _grid_solver(payload)
        if payload["round"] > 1:
            for chart in payload["panels"]:
                out["ops"].append(
                    {
                        "op": "axes.position",
                        "ref": chart["ref"],
                        "element_ref": chart["elements"][0]["ref"],
                        "x": 0.2,
                        "y": 0.15,
                        "w": 0.7,
                        "h": 0.7,
                    }
                )
        return out

    panels = [chart("simple", 1), chart("complex", 9)]
    out = quicklayout.plan(
        panels,
        [],
        page=PAGE | {"margin": 0},
        target="double",
        gap_mm=3,
        profile={"severity": {}},
        label_pt=9,
        solver=solve,
        pro_api=2,
        fix_spec=True,
        columns=2 if fixed_columns else None,
    )
    assert out["ok"] and not out["notes"]
    assert held == ([] if fixed_columns else ["simple"])
    assert all(not p.pending_margin for p in panels)
    if not fixed_columns:
        assert panels[0].specfix_ok is True and "other" in out["spec_changes"]


def test_plan_keeps_going_while_it_is_still_getting_closer(licensed):
    a, calls = _shrinking("a", lambda n, _w: 4.0 * 0.4**n)
    b, _ = _shrinking("b", lambda _n, _w: 0.0)
    assert _plan([a, b])["ok"] is True
    assert calls["n"] > 4  # 老的 3 轮上限到不了这里


def test_plan_accepts_an_invisible_leftover_but_not_clipped_text(licensed):
    a, _ = _shrinking("a", lambda _n, _w: 0.25)  # 间距少 0.25 mm：肉眼看不出，也没出框
    b, _ = _shrinking("b", lambda _n, _w: 0.0)
    assert _plan([a, b], columns=2)["ok"] is True
    a, _ = _shrinking("a", lambda _n, _w: 0.8)  # 出框 0.3 mm：会被裁
    with pytest.raises(quicklayout.QuickLayoutError) as exc:
        _plan([a, b], columns=2)
    assert exc.value.code == "not_converged" and "a" in exc.value.refs


def test_new_overlaps_inside_narrow_figures_also_cost_a_column(licensed, monkeypatch):
    """外层对齐都合格、但子图被压矮后轴标题顶到了序号：自动列数时减一列再排，用户指定了列数就照实说排不成。"""
    monkeypatch.setattr(quicklayout, "_inner_widths", lambda _m: {"axes_0": 1.0, "axes_1": 1.0})
    squashed = lambda m: {("text-overlap", "x"): 1.0} if 65 < m["size_mm"][0] < 100 else {}  # noqa: E731
    monkeypatch.setattr(quicklayout, "_clashes", squashed)
    two = lambda: [_shrinking(k, lambda _n, _w: 0.0)[0] for k in "ab"]  # noqa: E731
    out = _plan(two())
    assert out["grid"]["cols"] == 1
    assert {"code": "columns_reduced", "ref": "", "count": 1} in out["notes"]
    with pytest.raises(quicklayout.QuickLayoutError) as exc:
        _plan(two(), columns=2)
    assert exc.value.code == "not_converged" and exc.value.refs == ("a", "b")


def test_plan_skips_letters_taken_by_figures_left_alone(licensed):
    """走完整的 `plan()`：占用的字母真的传到了编号那一步（曾被同名局部变量盖掉）。"""
    two = [_shrinking(k, lambda _n, _w: 0.0)[0] for k in "ab"]
    assert [x["index"] for x in _plan(two, taken={0, 2})["labels"]] == [1, 3]
    two = [_shrinking(k, lambda _n, _w: 0.0)[0] for k in "ab"]
    assert not any("index" in x for x in _plan(two)["labels"])


def _titled(key, title):
    """单轴假图，绘图区上方有一个居中标题。"""
    p, _ = _shrinking(key, lambda _n, _w: 0.0)
    draw = p.render

    def render(patches):
        response = draw(patches)
        text = next((x["value"] for x in patches if x["prop"] == "text"), title)
        response["manifest"]["elements"].append(
            {
                "gid": "axes_0.title",
                "role": "title",
                "drag_prop": "pos_frac",
                "bbox": [0.45, 0.07, 0.2, 0.06],
                "anchor": [0.55, 0.1],
                "editable": [{"prop": "text", "value": text}],
            }
        )
        return response

    p.render = render
    return p


@pytest.mark.parametrize(
    ("titles", "marks", "accepted"),
    [
        (["(a) One", "(b) Two"], [], True),
        (["(b) Two", "(a) One"], [], True),
        (["(a) One", "(a) Two"], [], False),
        (["(a) One", "(b) Two"], [{"text": "(a)", "x": 1.0, "y": 1.0}], False),
    ],
)
def test_single_figure_title_letters_are_decided_for_the_whole_batch(
    licensed, titles, marks, accepted
):
    """整批认定后：不再加画布序号、告诉组件别留序号带、按阅读顺序写回标题。"""
    seen: list = []

    def spy(payload):
        seen.append([bool(p.get("own_labels")) for p in payload["panels"]])
        return _grid_solver(payload)

    panels = [_titled(k, t) for k, t in zip("ab", titles, strict=True)]
    out = _plan(panels, solver=spy, page_labels=marks)
    assert seen[0] == [accepted, accepted]
    assert len(out["labels"]) == (0 if accepted else 2)
    written = [[x["value"] for x in p["patches"] if x["prop"] == "text"] for p in out["panels"]]
    if accepted and titles[0].startswith("(b)"):
        assert written == [["(a) Two"], ["(b) One"]]
    else:
        assert written == [[], []]


@pytest.mark.parametrize("how", ["clash", "outside"])
def test_wider_letters_from_page_numbering_are_checked_before_success(licensed, monkeypatch, how):
    """(a) 换成更宽的 (m) 之后才撞上别的文字、或伸出图外：编号在最终验收之前做，照样减一列；指定了列数的说明排不成。"""
    monkeypatch.setattr(quicklayout, "_inner_widths", lambda _m: {"axes_0": 1.0, "axes_1": 1.0})

    def number(panels, _labels, _grid, _used=None, _titles=None):
        for p in panels:
            p.manifest["renumbered"] = True
        return {p.key: 12 + i for i, p in enumerate(panels)}

    bad = lambda m: bool(m.get("renumbered")) and 65 < m["size_mm"][0] < 100  # noqa: E731
    monkeypatch.setattr(quicklayout, "_number_page", number)
    monkeypatch.setattr(
        quicklayout, "_clashes", lambda m: {("text-overlap", "x"): 1.0} if how == "clash" and bad(m) else {}
    )  # fmt: skip
    monkeypatch.setattr(
        quicklayout,
        "_letters_inside",
        lambda m, _title=None: not (how == "outside" and bad(m)),
        raising=False,
    )
    two = lambda: [_shrinking(k, lambda _n, _w: 0.0)[0] for k in "ab"]  # noqa: E731
    out = _plan(two())
    assert out["grid"]["cols"] == 1
    assert [x["index"] for x in out["labels"]] == [12, 13]
    with pytest.raises(quicklayout.QuickLayoutError) as exc:
        _plan(two(), columns=2)
    assert exc.value.code == "not_converged"


def test_plan_falls_back_to_fewer_columns_and_says_so(licensed):
    wide_only = lambda _n, w: 0.0 if w > 100 else 6.0  # noqa: E731 — 两列怎么都放不下
    a, calls = _shrinking("a", wide_only)
    b, _ = _shrinking("b", lambda _n, _w: 0.0)
    out = _plan([a, b])
    assert out["grid"]["cols"] == 1
    assert {"code": "columns_reduced", "ref": "", "count": 1} in out["notes"]
    # 热态停在回给前端的那份列表上
    assert calls["patches"] == next(p for p in out["panels"] if p["key"] == "a")["patches"]
    # 用户自己指定了列数就不替他改
    with pytest.raises(quicklayout.QuickLayoutError):
        _plan([_shrinking("a", wide_only)[0], b], columns=2)


def _height_following_solver(payload):
    """两张图并排；图高 = 14 + 0.3 × 上一轮量到的图高（装饰随绘图区高度变，一轮只逼近一步，不动点 20 mm）。"""
    ops = []
    for i, p in enumerate(payload["panels"]):
        x, w = 1.5 + 74.5 * i, 72.5
        h = 14.0 + 0.3 * p["size_mm"][1]
        ops += [
            {"op": "panel.place", "ref": p["ref"], "x": x, "y": 1.5, "w": w, "h": h},
            {"op": "figure.size", "ref": p["ref"], "w": w, "h": h},
            {"op": "label.place", "ref": p["ref"], "x": x + 0.5, "y": 2.0},
        ]
    cells = {p["ref"]: [0, i] for i, p in enumerate(payload["panels"])}
    grid = {"rows": 1, "cols": 2, "cells": cells, "col_ratios": [0.5, 0.5], "row_ratios": [1.0]}
    return {"ops": ops, "grid": grid}


def _rerun_input(key, out):
    """把上一次的结果当输入：图幅与摆放都是上次排出来的。"""
    got = next(p for p in out["panels"] if p["key"] == key)
    size = next(x["value"] for x in got["patches"] if x["prop"] == "size_mm")
    p, _ = _shrinking(key, lambda _n, _w: 0.0)
    p.base = list(got["patches"])
    p.box = list(got["box"])
    p.size_mm = list(size)
    return p


def test_plan_is_idempotent_when_decorations_follow_the_plot_height(licensed):
    """「合格」不等于「排稳了」：图一缩，按数据坐标放的柱顶数字又伸出去一点，求解器只逼近一步。
    只看合格就停，再点一次图还会再缩（真机每次 1.5–3 mm）；要连续两轮盒子与图幅都不再动才停。"""
    kw = {"columns": 2}
    first = _plan(
        [_shrinking(k, lambda _n, _w: 0.0)[0] for k in "ab"], solver=_height_following_solver, **kw
    )
    second = _plan([_rerun_input(k, first) for k in "ab"], solver=_height_following_solver, **kw)
    for a, b in zip(first["panels"], second["panels"], strict=True):
        assert all(
            abs(x - y) <= quicklayout.BOX_STABLE_MM for x, y in zip(a["box"], b["box"], strict=True)
        )
    assert abs(first["page"]["h"] - second["page"]["h"]) <= quicklayout.BOX_STABLE_MM + 1e-6
    # 图幅（figure.size_mm）也不再变
    for a, b in zip(first["panels"], second["panels"], strict=True):
        size = lambda o: next(x["value"] for x in o["patches"] if x["prop"] == "size_mm")  # noqa: E731
        assert all(
            abs(x - y) <= quicklayout.BOX_STABLE_MM for x, y in zip(size(a), size(b), strict=True)
        )
    assert first["panels"][0]["box"][3] == pytest.approx(20.0, abs=quicklayout.BOX_STABLE_MM * 2)


def _stack_solver(h):
    """列数缺省排成一列（四张宽图 → 4 行 1 列），给了列数就按列数排；图高固定 h。"""

    def solve(payload):
        cols = payload["arrange"]["columns"] or 1
        w = (147.0 - 2 * (cols - 1)) / cols
        ops, cells = [], {}
        for i, p in enumerate(payload["panels"]):
            r, c = divmod(i, cols)
            x, y = 1.5 + (w + 2) * c, 1.5 + (h + 2) * r
            ops += [
                {"op": "panel.place", "ref": p["ref"], "x": x, "y": y, "w": w, "h": h},
                {"op": "figure.size", "ref": p["ref"], "w": w, "h": h},
                {"op": "label.place", "ref": p["ref"], "x": x + 0.5, "y": y + 0.5},
            ]
            cells[p["ref"]] = [r, c]
        rows = -(-len(payload["panels"]) // cols)
        grid = {
            "rows": rows,
            "cols": cols,
            "cells": cells,
            "col_ratios": [1 / cols] * cols,
            "row_ratios": [1 / rows] * rows,
        }
        return {"ops": ops, "grid": grid}

    return solve


def _four():
    return [_shrinking(k, lambda _n, _w: 0.0)[0] for k in "abcd"]


def test_plan_adds_a_column_when_one_column_makes_the_page_too_tall(licensed):
    attempts = []

    def solve(payload):
        how = payload["arrange"]
        attempts.append((how["columns"], how.get("min_columns")))
        return _stack_solver(70)(payload)

    out = _plan(_four(), solver=solve)
    assert set(attempts) == {(None, None), (2, 2)}
    assert out["grid"]["cols"] == 2
    assert out["page"]["h"] <= quicklayout.MAX_PAGE_H_MM
    # 用户自己指定了列数就不替他改
    tall = _plan(_four(), solver=_stack_solver(70), columns=1)
    assert tall["grid"]["cols"] == 1 and tall["page"]["h"] > quicklayout.MAX_PAGE_H_MM
    # 没超限就不动（两张图一列）
    short = _plan(_four()[:2], solver=_stack_solver(70))
    assert short["grid"]["cols"] == 1


def test_rejected_column_counts_do_not_redraw_the_same_starting_point(licensed):
    """加列尚未落下任何操作就放不下时，下一次试排可以复用上一次的起点。"""
    a, calls = _shrinking("a", lambda _n, _w: 0.0)
    tried = {}

    def solve(payload):
        cols = payload["arrange"]["columns"]
        if cols is None:
            return _stack_solver(250)(payload)
        tried[cols] = calls["n"]
        return {"ops": [], "error": "page_too_small"}

    out = _plan([a, *_four()[1:]], solver=solve)
    assert out["grid"]["cols"] == 1 and set(tried) == {2, 3, 4}
    assert len(set(tried.values())) == 1


def test_plan_uses_the_journal_height_cap_when_it_is_lower(licensed):
    """三张图一列约 218 mm：默认的 240 不超；期刊上限 210 就加一列。期刊上限更高不放宽 240；预检容差内不加列。"""

    def run(h=70, **caps):
        return _plan(_four()[:3], solver=_stack_solver(h), profile=caps)

    base = run()
    tall = base["page"]["h"]
    assert base["grid"]["cols"] == 1 and 210.5 < tall < quicklayout.MAX_PAGE_H_MM
    out = run(max_height_mm=210.0)
    assert out["grid"]["cols"] == 2 and out["page"]["h"] <= 210.5
    assert run(max_height_mm=tall - 0.2)["grid"]["cols"] == 1
    assert run(h=100, max_height_mm=400.0)["grid"]["cols"] == 2


def test_plan_keeps_the_tall_result_when_no_column_count_fits(licensed):
    """每张图本身就高过上限：加多少列都不行，保留原来那份（宁可高，也不排坏），热态停在它上面。"""
    panels = _four()
    out = _plan(panels, solver=_stack_solver(250))
    assert out["grid"]["cols"] == 1
    assert out["page"]["h"] > quicklayout.MAX_PAGE_H_MM
    assert [p.box for p in panels] == [x["box"] for x in out["panels"]]


def test_plan_stops_early_when_stalled_and_returns_the_best_round(licensed):
    a, calls = _shrinking("a", lambda n, _w: 3.0 if n != 3 else 0.25)  # 第 3 次渲染最好，之后变差
    b, _ = _shrinking("b", lambda _n, _w: 0.0)
    assert _plan([a, b], columns=2)["ok"] is True
    assert calls["n"] <= 3 + quicklayout.STALL_ROUNDS + 1


def test_plan_prefers_an_acceptable_round_over_a_lower_scoring_bad_one(licensed, monkeypatch):
    """对齐差 0.04 mm 不合格但分数低，间距差 0.2 mm 合格但分数高：要留下合格的那一轮，哪怕它先来或后来。"""
    off_axis = [{"metric": "align_left", "refs": ["f1", "f2"], "delta_mm": 0.04}]
    small_gap = [{"metric": "gap", "refs": ["f1", "f2"], "delta_mm": -0.2}]
    assert quicklayout._badness(off_axis) < quicklayout._badness(small_gap)
    for order in ([off_axis, small_gap, off_axis], [small_gap, off_axis, off_axis]):
        rounds = iter(order)
        monkeypatch.setattr(quicklayout, "check", lambda *_a, _r=rounds, **_k: next(_r, off_axis))
        a, _ = _shrinking("a", lambda _n, _w: 0.0)
        b, _ = _shrinking("b", lambda _n, _w: 0.0)
        assert _plan([a, b], columns=2)["ok"] is True


def test_plan_refuses_without_license(monkeypatch):
    monkeypatch.setattr(engine_license, "has", lambda _f: False)
    with pytest.raises(quicklayout.QuickLayoutError) as exc:
        quicklayout.plan(
            [_panel("a"), _panel("b")],
            [],
            page=PAGE,
            target="double",
            gap_mm=3,
            profile={},
            label_pt=9,
        )
    assert exc.value.code == "not_licensed"


def test_request_timeout_covers_blocked_stdin_write(dev_mode, monkeypatch):
    """子进程不读 stdin、请求体远超管道容量：写入也受截止时间约束，超时后回收进程、释放锁。"""
    import time

    monkeypatch.setenv("PRO_ECHO_NO_READ", "1")
    t0 = time.monotonic()
    with pytest.raises(prohost.ProUnavailable) as exc:
        prohost.call("echo", {"blob": "x" * (4 * 1024 * 1024)}, feature="quick-layout", timeout=1.0)
    assert exc.value.code == "timeout"
    assert time.monotonic() - t0 < 15
    assert prohost._current is None
    assert prohost._crashes == 1
    assert prohost._LOCK.acquire(timeout=1)  # 锁已释放
    prohost._LOCK.release()
    t1 = time.monotonic()
    prohost.shutdown()
    assert time.monotonic() - t1 < 5


def test_close_kills_and_reaps_a_sidecar_that_ignores_eof(dev_mode, monkeypatch):
    """组件关了 stdin 也不退：close() 结束它之后要再 wait 一次，确认退出、不留僵尸进程。"""
    monkeypatch.setenv("PRO_ECHO_IGNORE_EOF", "1")
    prohost.call("echo", {"x": 1}, feature="quick-layout")
    proc = prohost._current.proc
    prohost.shutdown()
    assert proc.returncode is not None  # 已回收


def test_failed_handshake_reaps_the_spawned_sidecar(dev_mode, monkeypatch):
    """握手回失败信封、组件自己不退：构造半途失败时也要结束并回收刚拉起的进程，不留孤儿。"""
    import subprocess as sp

    monkeypatch.setenv("PRO_ECHO_HELLO_FAIL", "1")
    monkeypatch.setenv("PRO_ECHO_IGNORE_EOF", "1")
    spawned: list = []
    real = sp.Popen

    def spy(*a, **kw):
        p = real(*a, **kw)
        spawned.append(p)
        return p

    monkeypatch.setattr(prohost.subprocess, "Popen", spy)
    with pytest.raises(prohost.ProUnavailable):
        prohost.call("echo", {"x": 1}, feature="quick-layout")
    assert prohost._current is None
    assert len(spawned) == 1 and spawned[0].returncode is not None  # 已结束并回收


def test_parallel_render_binds_requesting_project():
    """并行渲染线程里看到的项目 = 发起请求的项目（不是默认项目）。"""
    from tavotto import app as tavotto_app

    marker = object()
    seen: list = []

    def fn(p):
        seen.append(getattr(tavotto_app._BOUND_CTX, "ctx", None))

    panels = [_panel("a"), _panel("b"), _panel("c")]
    quicklayout._each(panels, fn, lambda: tavotto_app.bound_project(marker))
    assert seen == [marker] * 3
    assert getattr(tavotto_app._BOUND_CTX, "ctx", None) is None  # 请求线程不被污染


# ---------------------------------------------------------------------------
# 目标宽度：规范没写栏宽也要排得了（#2717 起没选期刊时用「通用可读性」，它不规定栏宽）
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("pid", profiles.all_profile_ids())
@pytest.mark.parametrize("target", ["single", "double"])
def test_every_builtin_spec_gives_a_target_width(pid, target):
    assert quicklayout.target_width(profiles.load(pid), target, PAGE) > 0


def test_spec_without_widths_falls_back_to_the_default_spec():
    """与界面的页面预设同一个退路（`pageColumns.ts`）：内置默认规范的单栏 / 双栏。"""
    default = profiles.load()["widths_mm"]
    for spec in (profiles.load(profiles.check_profile_id()), {}, {"widths_mm": None}):
        assert quicklayout.target_width(spec, "single", PAGE) == default["single"]
        assert quicklayout.target_width(spec, "double", PAGE) == default["double"]


def test_journal_columns_win_over_the_default_spec():
    cols = [
        {"id": c, "label": {"zh": c, "en": c}, "width_mm": w}
        for c, w in (("col1", 57.0), ("col2", 121.0), ("col3", 184.0))
    ]
    spec = {"widths_mm": {"single": None, "double": None}, "page_columns": cols}
    assert quicklayout.target_width(spec, "single", PAGE) == 57.0
    assert quicklayout.target_width(spec, "double", PAGE) == 184.0
    # 只规定了一档：另一档就用它，不拿别家的栏宽充数
    one = {"widths_mm": {"single": 88.0, "double": None}}
    assert quicklayout.target_width(one, "double", PAGE) == 88.0


# ---------------------------------------------------------------------------
# 路由：失败要点得出是哪张图；渲染被同图的新请求顶掉不算失败（2026-12-11 用户实例）
# ---------------------------------------------------------------------------
def _route(monkeypatch, *, start=None, attempt=None, extra=None, seen=None, options=None):
    from types import SimpleNamespace

    from tavotto import app as m

    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    monkeypatch.setattr(m, "_specfix_profile", lambda _id: "safe")
    monkeypatch.setattr(m, "_require_route_unchanged", lambda _id: None)
    monkeypatch.setattr(m, "_retire_hot_worker", lambda _w: True)
    worker = lambda rel: SimpleNamespace(rel=rel, svg_path=lambda stem: f"{rel}/{stem}.svg")  # noqa: E731
    monkeypatch.setattr(m, "_engine_worker", start or (lambda rel, **_k: (worker(rel), "s")))
    monkeypatch.setattr(m, "_engine_attempt", lambda rel, wk, st, _do, **_k: (wk, st, attempt(rel)))

    def plan(panels, _fixed, **k):
        if options is not None:
            options.update(k)
        if seen is not None:
            seen.append(k.get("taken"))
        for p in panels:  # 重叠要按字形复核：每次渲染都带上同一次的画布 SVG
            assert p.render(p.base)["svg_path"] == f"{p.rel_id}/s.svg"
        return {"ok": True, "panels": [], "labels": [], "notes": [], "spec_changes": []}

    monkeypatch.setattr(quicklayout, "plan", plan)
    body = {
        "panels": [
            {"key": k, "id": f"{k}.pdf", "patches": [], "box": [0, 0, 10, 10]} for k in ("a", "b")
        ],
        "page": PAGE,
        "profile": {"severity": {}},
        **(extra or {}),
    }
    return m.app.test_client().post("/api/pro/quick-layout/plan", json=body)


@pytest.mark.parametrize("flag", [None, 0, 1, False, "true", "false", {}, True])
def test_route_requires_an_explicit_boolean_for_axis_matching(monkeypatch, flag):
    extra = {} if flag is None else {"match_axis_text": flag}
    options = {}
    res = _route(monkeypatch, attempt=lambda _: {}, extra=extra, options=options)
    assert res.get_json()["ok"]
    assert options["match_axis_text"] is (flag is True)


def test_route_retries_a_superseded_render(monkeypatch):
    left = {"a.pdf": 2, "b.pdf": 0}

    def attempt(rel):
        if left[rel]:
            left[rel] -= 1
            raise pool.WorkerError("replaced", code="queue_superseded")
        return {}

    assert _route(monkeypatch, attempt=attempt).get_json()["ok"] is True
    assert left["a.pdf"] == 0


def test_route_collects_the_letters_figures_left_alone_already_use(monkeypatch):
    """锁定 / 没选中的图：画布上的 (c)、脚本自带的 (a)(b) 都算已占用；读不了的那张当它没有，不拦排版。"""
    monkeypatch.setattr(
        quicklayout, "own_letters", lambda m: [0, 1] if (m or {}).get("own") else []
    )

    def attempt(rel):
        if rel == "broken.pdf":
            raise pool.WorkerError("boom", code="script_error")
        return {"manifest": {"own": rel == "own.pdf"}}

    seen: list = []
    extra = {
        "fixed": [
            {"key": "x", "box": [0, 50, 10, 10], "id": "own.pdf", "patches": []},
            {"key": "y", "box": [0, 70, 10, 10], "id": "broken.pdf", "patches": []},
            {"key": "z", "box": [0, 90, 10, 10]},
        ],
        "page_labels": [
            {"text": "(c)", "x": 1, "y": 91},  # 固定图里的：占用
            {"text": "(d)", "x": 1, "y": 1},  # 参与排版的图的旧序号：会换掉，不算
            {"text": "(e)", "x": 300, "y": 300},  # 谁也不挨着
        ],
    }
    options: dict = {}
    res = _route(monkeypatch, attempt=attempt, extra=extra, seen=seen, options=options)
    assert res.get_json()["ok"] is True
    assert seen == [{0, 1, 2}]
    # 单轴图标题里的序号认不认，要看画布上已有的序号
    assert [m["text"] for m in options["page_labels"]] == ["(c)", "(d)", "(e)"]


def test_route_names_the_figure_that_cannot_render(monkeypatch):
    def boom(rel, **_k):
        if rel == "b.pdf":
            raise pool.WorkerError("No module named scipy", code="dependency_missing")
        return {}

    r = _route(monkeypatch, attempt=boom)
    assert (r.status_code, r.get_json()["code"], r.get_json()["refs"]) == (
        200,
        "render_failed",
        ["b"],
    )
    # 冷启动就起不来（缺包）也一样点名，不是 500
    r = _route(monkeypatch, start=lambda rel, **_k: (boom(rel), "s"), attempt=lambda _r: {})
    assert (r.status_code, r.get_json()["code"], r.get_json()["refs"]) == (
        200,
        "render_failed",
        ["b"],
    )


def test_plan_asks_the_solver_to_fill_rows_only_when_columns_are_not_user_chosen(licensed):
    """每行撑满栏宽（ADR 0199 2026-12-14 修订）只在没指定列数时请求；用户指定列数照旧（求解器收不到这个标记）。"""
    seen: list = []

    def spy(payload):
        seen.append(dict(payload["arrange"]))
        return _grid_solver(payload)

    a, _ = _shrinking("a", lambda _n, _w: 0.0)
    b, _ = _shrinking("b", lambda _n, _w: 0.0)
    _plan([a, b], solver=spy)
    assert seen and all(x.get("fill_rows") is True and x["columns"] is None for x in seen)
    assert all(x["height_limit_mm"] == quicklayout._page_height_limit({}, 150) for x in seen)
    seen.clear()
    _plan([a, b], columns=2, solver=spy)
    assert seen and all("fill_rows" not in x and "height_limit_mm" not in x for x in seen)


def _roomy_solver(asked):
    """三张图：上面一行两张、下面一张（或一列）；认 `rows_mm`（真组件同），记下每次收到的行高。"""

    def solve(payload):
        want = payload["arrange"]["ratios"].get("rows_mm")
        asked.append((payload["arrange"]["columns"], want))
        cols = payload["arrange"]["columns"] or 2
        cells = {p["ref"]: list(divmod(i, cols)) for i, p in enumerate(payload["panels"])}
        rows = 1 + max(r for r, _c in cells.values())
        hs = want or [50.0] * rows
        w = (147.0 - 2 * (cols - 1)) / cols
        ops = []
        for ref, (r, c) in cells.items():
            x, y = 1.5 + (w + 2) * c, 1.5 + sum(hs[:r]) + 2 * r
            ops += [
                {"op": "panel.place", "ref": ref, "x": x, "y": y, "w": w, "h": hs[r]},
                {"op": "figure.size", "ref": ref, "w": w, "h": hs[r]},
                {"op": "label.place", "ref": ref, "x": x + 0.5, "y": y + 0.5},
            ]
        grid = {
            "rows": rows,
            "cols": cols,
            "cells": cells,
            "col_ratios": [1 / cols] * cols,
            "row_ratios": [1 / rows] * rows,
        }
        return {"ops": ops, "grid": grid}

    return solve


def _legend_needs(monkeypatch, height):
    """图 a 的图例要图高到 `height` mm 才不压数据（别的图没有图例）。"""

    def issues(manifest):
        w, h = manifest["size_mm"]
        crowded = manifest.get("tag") == "a" and h < height
        return [{"legend": "axes_0.legend", "kind": "data"}] if crowded else []

    monkeypatch.setattr(quicklayout, "legend_issues", issues)


def _three():
    panels = [_shrinking(k, lambda _n, _w: 0.0)[0] for k in "abc"]
    raw = panels[0].render

    def tagged(patches):
        out = raw(patches)
        out["manifest"]["tag"] = "a"
        return out

    panels[0].render = tagged
    return panels


def test_a_legend_that_almost_fits_gets_a_taller_row_not_a_refusal(licensed, monkeypatch):
    """带图例的组图 + 单图：图例差一两毫米就压到曲线、哪儿都放不下，1.0.3 能排的整页被拒绝。只加高它那一行，列数不变。"""
    _legend_needs(monkeypatch, 55.0)
    asked = []
    out = _plan(_three(), solver=_roomy_solver(asked))
    heights = {p["key"]: p["box"][3] for p in out["panels"]}
    assert out["grid"]["cols"] == 2 and not [n for n in out["notes"] if "columns" in n["code"]]
    assert heights["a"] == heights["b"] == 60.0  # 先试 1.08 倍（54，还压着），再 1.2 倍
    assert heights["c"] == 50.0  # 别的行不动
    assert [rows for _c, rows in asked if rows][0] == [54.0, 50.0]


@pytest.mark.parametrize("kw", [{"columns": 2}, {}], ids=["user-columns", "auto"])
def test_a_legend_that_never_fits_is_still_refused_by_name(licensed, monkeypatch, kw):
    _legend_needs(monkeypatch, 900.0)
    with pytest.raises(quicklayout.QuickLayoutError) as exc:
        _plan(_three(), solver=_roomy_solver([]), **kw)
    assert exc.value.why == "legend_overlap" and exc.value.refs == ("a",)


@pytest.mark.parametrize("why", ["ratios", "crushed"])
def test_rows_are_not_grown_over_the_users_choice_or_for_crushed_subplots(
    licensed, monkeypatch, why
):
    _legend_needs(monkeypatch, 55.0)
    kw = {"ratios": {"rows_mm": [50.0, 50.0]}} if why == "ratios" else {}
    if why == "crushed":  # 子图已经挤成一条：加高救不了，照旧减列
        monkeypatch.setattr(
            quicklayout,
            "_inner_widths",
            lambda m: dict.fromkeys(("axes_0", "axes_1"), 2.0 if m["size_mm"][0] == 72.5 else 60.0),
        )
    asked = []
    with contextlib.suppress(quicklayout.QuickLayoutError):
        _plan(_three(), solver=_roomy_solver(asked), columns=2, **kw)
    assert asked and all(rows in (None, [50.0, 50.0]) for _c, rows in asked)


def test_a_taller_row_never_pushes_the_page_over_the_height_limit(licensed, monkeypatch):
    """不加高时没超上限的页，加高后超了 = 不要那个结果（照旧如实拒绝）；热态退回不加高的那一份。"""
    _legend_needs(monkeypatch, 55.0)
    monkeypatch.setattr(quicklayout, "_page_height_limit", lambda *_a: 108.0)
    panels = _three()
    with pytest.raises(quicklayout.QuickLayoutError) as exc:
        _plan(panels, solver=_roomy_solver([]), columns=2)
    assert exc.value.why == "legend_overlap"
    size = next(x["value"] for x in panels[0].patches if x["prop"] == "size_mm")
    assert size[1] == 50.0


def test_a_page_already_over_the_limit_may_still_get_a_taller_row(licensed, monkeypatch):
    """一列叠很多张本来就超上限（1.0.3 也照排）：不拿上限当理由把它拒绝。"""
    _legend_needs(monkeypatch, 55.0)
    monkeypatch.setattr(quicklayout, "_page_height_limit", lambda *_a: 90.0)
    out = _plan(_three(), solver=_roomy_solver([]), columns=2)
    assert {p["key"]: p["box"][3] for p in out["panels"]}["a"] == 60.0


def test_adding_a_column_never_crushes_the_subplots_inside_a_composed_figure(licensed, monkeypatch):
    """多子图的图被塞进窄列，里面的子图会缩成一条：这种加列方案不要，保留原来那份（宁可高）。"""
    widths = {"n": 0}

    def inner(manifest):
        # 两个子图；图被排窄（多列）时各自缩到原来的四分之一
        w = 15.0 if manifest.get("size_mm", [0])[0] < 100 and widths["n"] else 60.0
        widths["n"] += 1
        return {"axes_0": w, "axes_1": w}

    monkeypatch.setattr(quicklayout, "_inner_widths", inner)
    out = _plan(_four(), solver=_stack_solver(70))
    assert out["grid"]["cols"] == 1 and out["page"]["h"] > quicklayout.MAX_PAGE_H_MM


@pytest.mark.parametrize(
    ("shrink", "h", "cols"),
    [
        (0.6, 70, 2),  # 两列既不超期刊图高、也没把子图挤窄：加列
        (0.4, 70, 2),  # 不到原来一半，但还有 24 mm 宽、看得清：照样加列
        (0.3, 70, 1),  # 只剩 18 mm：挤成一条，保留原来那份
        (0.6, 215, 1),  # 加到几列都超期刊图高：保留原来那份
    ],
    ids=["both-hold", "still-readable", "would-crush", "still-too-tall"],
)
def test_the_journal_height_cap_and_the_subplot_width_floor_hold_together(
    licensed, monkeypatch, shrink, h, cols
):
    """期刊最大图高与「不把子图挤窄」一起管加列（ADR 0199、0218）；做不到就保留高的那份，由「图高超过上限」照实提示。"""
    profile = {"max_height_mm": 210.0, "severity": {}}

    def inner(manifest):
        w = manifest["size_mm"][0]
        # 60 = 原图幅，145 以上 = 一列；其余是排成多列后的窄图
        return dict.fromkeys(("axes_0", "axes_1"), 60.0 if w == 60 or w > 100 else 60.0 * shrink)

    monkeypatch.setattr(quicklayout, "_inner_widths", inner)
    out = _plan(_four()[:3], solver=_stack_solver(h), profile=profile)
    page = out["page"]
    assert out["grid"]["cols"] == cols
    assert (page["h"] <= 210.5) is (cols == 2)
    found = preflight.run({"page": {"w_mm": page["w"], "h_mm": page["h"]}}, profile)
    assert any(x["id"] == "page-height" for x in found) is (cols == 1)
    assert out.get("height_advice_mm") == (210 if cols == 1 else None)


def test_small_plot_advice_only_measures_main_data_axes():
    def figure(width, height, *items):
        return quicklayout.Panel(
            "p",
            "f.py",
            [],
            [2, 4, width, height],
            None,
            manifest={"elements": [{"role": "axes", **x} for x in items]},
        )

    normal = figure(
        80,
        70,
        {"bbox": [0.1, 0.1, 0.5, 0.6]},
        {"bbox": [0.3, 0.2, 0.02, 0.05]},  # inset
        {"bbox": [0.85, 0.1, 0.03, 0.6], "is_colorbar": True},
    )
    other = figure(80, 60, {"bbox": [0.1, 0.2, 0.1, 0.4]})
    assert quicklayout._small_plot_advice([normal, other]) == {}
    other.box[2], other.key = 54.9, "q"
    assert quicklayout._small_plot_advice([normal, other]) == {
        "small_plot_mm": 5.5,
        "small_plot_ref": "q",
    }
    flat = figure(100, 30, {"bbox": [0.1, 0.1, 0.6, 0.2], "role": "axes3d"})
    assert quicklayout._small_plot_advice([flat]) == {"small_plot_mm": 6, "small_plot_ref": "p"}


def test_tall_page_advice_respects_journal_tolerance_and_the_canvas_choice(licensed):
    def run(**kw):
        return _plan(_four(), columns=1, solver=_stack_solver(75), **kw)

    assert run()["height_advice_mm"] == 240
    assert "height_advice_mm" not in run(canvas="keep", page={"w": 150, "h": 360})
    profile = {"max_height_mm": 210}
    assert not quicklayout._height_advice({"w": 174, "h": 210.4}, profile, "fit")
    assert quicklayout._height_advice({"w": 174, "h": 210.6}, profile, "fit") == {
        "height_advice_mm": 210
    }


def test_auto_layout_keeps_original_plot_shape_across_rounds(licensed):
    seen = []

    def spy(payload):
        seen.append(payload["panels"][0])
        return _grid_solver(payload)

    a, _ = _shrinking("a", lambda _n, _w: 0.0)
    b, _ = _shrinking("b", lambda _n, _w: 0.0)
    _plan([a, b], solver=spy)
    assert len(seen) >= 2 and seen[0]["size_mm"] != seen[-1]["size_mm"]
    assert all(r["source_plot_mm"] == [42.0, 28.0] for r in seen)
    seen.clear()
    _plan([a, b], solver=spy, columns=2)
    assert all("source_plot_mm" not in r for r in seen)


def _mark_clash_at_size(monkeypatch, predicate):
    # 第一张图的一对文字在指定几何下才相挤，原图没有。用合成检测结果隔离排版事务。
    issue = ("text-overlap", ("axes_0.ylabel", "axes_0.title"))
    monkeypatch.setattr(
        quicklayout, "_clashes", lambda m: {issue: 0.75} if m and predicate(*m["size_mm"]) else {}
    )


def test_tidy_restores_a_clean_pass_when_later_round_squeezes_the_title(licensed, monkeypatch):
    _mark_clash_at_size(monkeypatch, lambda w, h: h > 50)
    monkeypatch.setattr(quicklayout, "_inner_widths", lambda m: {"a": 25, "b": 25})
    monkeypatch.setattr(quicklayout, "_tidy_insides", lambda *args, **kw: True)
    attempts = 0

    def solver(payload):
        nonlocal attempts
        attempts += payload["round"] == 1
        out = _grid_solver(payload)
        if attempts > 1:
            for op in out["ops"]:
                if "h" in op:
                    op["h"] = 52
        return out

    ps = [_shrinking(k, lambda *_: 0)[0] for k in "ab"]
    out = _plan(ps, solver=solver, figure_solver=lambda _: {})
    assert attempts == 2
    assert all(p["box"][3] == 50 for p in out["panels"])
    assert all(p.manifest["size_mm"][1] == 50 for p in ps)


@pytest.mark.parametrize("outer", ["same", "different", "incomplete"])
def test_tidy_skips_only_an_identical_verified_restore(licensed, monkeypatch, outer):
    monkeypatch.setattr(quicklayout, "_tidy_insides", lambda *args, **kw: True)
    rounds = []

    def solver(payload):
        rounds.append(payload["round"])
        if outer == "incomplete" and len(rounds) == 4:
            return {"error": "page_too_small"}
        plan = _grid_solver(payload)
        if outer == "different" and len(rounds) > 2:
            for op in plan["ops"]:
                if "h" in op:
                    op["h"] += 0.001  # 落在稳定容差内，覆盖并不相同，仍要回退
        return plan

    a, calls = _shrinking("a", lambda *_: 0)
    b, _ = _shrinking("b", lambda *_: 0)
    out = _plan([a, b], columns=2, solver=solver, figure_solver=lambda _: {})
    assert rounds == [1, 2, 1, 2]
    assert a.manifest["size_mm"] == [72.5, 50]
    assert calls["patches"] == out["panels"][0]["patches"]
    assert calls["n"] == (3 if outer == "same" else 4)  # 初稿、两次首轮、必要时回退


def test_two_single_figures_with_new_clashes_retry_one_column(licensed, monkeypatch):
    _mark_clash_at_size(monkeypatch, lambda w, h: 60 < w < 100)
    ps = [_shrinking(k, lambda *_: 0)[0] for k in "ab"]
    out = _plan(ps)
    assert out["grid"]["cols"] == 1
    assert {"code": "columns_reduced", "ref": "", "count": 1} in out["notes"]
    assert all(p.manifest["size_mm"][0] == 147 for p in ps)


def test_unavoidable_new_clash_with_user_columns_is_arranged_and_named(licensed, monkeypatch):
    """列数是用户指定的：照着排，点名说哪张还挤着，不整次失败。"""
    _mark_clash_at_size(monkeypatch, lambda w, h: w > 60)
    ps = [_shrinking(k, lambda *_: 0)[0] for k in "ab"]
    out = _plan(ps, columns=2)
    assert out["grid"]["cols"] == 2
    assert [n["ref"] for n in out["notes"] if n["code"] == "crowded"] == ["a", "b"]


def test_unavoidable_new_clash_on_fixed_canvas_offers_to_grow_it(licensed, monkeypatch):
    _mark_clash_at_size(monkeypatch, lambda w, h: w > 60)
    ps = [_shrinking(k, lambda *_: 0)[0] for k in "ab"]
    with pytest.raises(quicklayout.QuickLayoutError) as raised:
        _plan(ps, canvas="keep")
    assert raised.value.code == "page_too_small"


@pytest.mark.parametrize("options", [{}, {"columns": 2}, {"canvas": "keep"}])
def test_older_component_keeps_the_previous_acceptance(licensed, monkeypatch, options):
    """旧组件不认新提示：单图里的重叠不据此减列、不加新字段、不整次失败。"""
    _mark_clash_at_size(monkeypatch, lambda w, h: True if w > 60 else False)
    ps = [_shrinking(k, lambda *_: 0)[0] for k in "ab"]
    seen = []

    def solver(payload):
        seen.append(payload)
        return _stack_solver(50)(payload)

    out = _plan(ps, solver=solver, pro_caps=frozenset({"layout_placement"}), **options)
    assert not [n for n in out["notes"] if n["code"] in ("crowded", "columns_reduced")]
    for payload in seen:
        assert "height_limit_mm" not in payload["arrange"]
        assert not any({"source_plot_mm", "tick_min_mm"} & set(x) for x in payload["panels"])


@pytest.mark.parametrize(("height", "kept"), [(50, False), (130, True)])
def test_crowding_alone_never_blows_up_the_page(licensed, monkeypatch, height, kept):
    """只为单图文字拥挤减列：页高超过建议值、或高出太多，就保留原列数那一版。"""
    _mark_clash_at_size(monkeypatch, lambda w, h: w < 100 and h != 40)  # 原样（60 × 40）没有重叠
    ps = [_shrinking(k, lambda *_: 0)[0] for k in "abcd"]

    def solver(payload):
        cols = payload["arrange"]["columns"] or 3
        return _stack_solver(height if cols < 3 else 50)(
            {**payload, "arrange": {**payload["arrange"], "columns": cols}}
        )

    out = _plan(ps, solver=solver)
    assert out["grid"]["cols"] == (3 if kept else 1)
    assert bool([n for n in out["notes"] if n["code"] == "crowded"]) is kept


def test_identical_inner_plan_and_feedback_stop_before_ten_rounds(licensed, monkeypatch):
    seen = []

    def render(patches):
        man = _manifest([100, 60], [0.16, 0.2, 0.3, 0.5])
        man["elements"].append(
            {**man["elements"][1], "gid": "axes_1", "bbox": [0.6, 0.2, 0.3, 0.5]}
        )
        return {"manifest": man}

    def solver(payload):
        seen.append(payload["round"])
        ops = [{"op": "figure.size", "ref": "f", "w": 100, "h": 60}]
        for ax in payload["axes"]:
            x, y, w, h = ax["bbox"]
            ops.append(
                {
                    "op": "axes.position",
                    "ref": "f",
                    "element_ref": ax["ref"],
                    "x": x,
                    "y": y,
                    "w": w,
                    "h": h,
                }
            )
        return {"ops": ops}

    p = quicklayout.Panel(key="k", rel_id="f.py", base=[], box=[0, 0, 100, 60], render=render)
    monkeypatch.setattr(
        quicklayout.quicklayoutfig, "check", lambda *args, **kw: [{"metric": "edge"}]
    )
    with pytest.raises(quicklayout.QuickLayoutError, match="edge"):
        quicklayout.plan_figure(
            p,
            page={"w": 100, "h": 60},
            target="page",
            profile={},
            label_pt=8,
            solver=solver,
            fix_spec=False,
        )
    assert 2 <= len(seen) <= 4


def _already_arranged():
    m = _manifest([90, 178], [0.12, 0.1, 0.3, 0.8])
    fig, first = m["elements"]
    second = {**first, "gid": "axes_1", "bbox": [0.62, 0.1, 0.3, 0.8]}
    m["elements"].append(second)
    fig["editable"] = [{"prop": "size_mm", "value": [90, 178], "value_original": [180, 120]}]
    for e, x in ((first, 0.1), (second, 0.5)):
        e["editable"] = [
            {"prop": "position", "value_original": [x, 0.2, 0.35, 0.6]},
            {"prop": "aspect", "value": "auto"},
        ]
    base = [{"gid": "figure", "prop": "size_mm", "value": [90, 178]}]
    base.extend({"gid": e["gid"], "prop": "position", "value": e["bbox"]} for e in (first, second))
    return quicklayout.Panel(
        key="k",
        rel_id="plot.py",
        base=base,
        box=[0, 0, 90, 178],
        render=lambda _: {"manifest": m},
        manifest=m,
        size_mm=m["size_mm"],
    )


@pytest.mark.parametrize("canvas", ["keep", "fit"])
def test_repeated_click_uses_the_script_plot_for_the_height_limit(licensed, canvas):
    p = _already_arranged()
    seen = []

    def solver(payload):
        seen.extend(ax["source_plot_mm"] for ax in payload["axes"])
        return {"error": "page_too_small"}

    with pytest.raises(quicklayout.QuickLayoutError, match="page_too_small"):
        quicklayout.plan_figure(
            p,
            page={"w": 90, "h": 178},
            target="page",
            canvas=canvas,
            profile={},
            label_pt=8,
            solver=solver,
            fix_spec=False,
        )
    assert seen == [[63, 72], [63, 72]]
    assert quicklayout._source_plot(p, 90) == [135, 72]


def test_missing_original_position_falls_back_to_the_measured_frame():
    p = _already_arranged()
    p.manifest["elements"][1]["editable"][0]["value_original"] = [1, 2, 0, 3]
    assert quicklayout._source_plot(p, 90) == [72, 142.4]
    p.equal_aspect = True
    assert quicklayout._source_plot(p, 90) == [180, 120]


def test_narrow_page_checks_inner_widths_against_the_same_source_on_every_click():
    p = _already_arranged()
    assert quicklayout._inner_widths(p.manifest) == pytest.approx({"axes_0": 27, "axes_1": 27})
    assert quicklayout._initial_widths(p, 90) == pytest.approx({"axes_0": 63, "axes_1": 63})
    p.manifest["elements"][2]["bbox"][2] = 0.19
    assert quicklayout._initial_widths(p, 90) == pytest.approx({"axes_0": 63, "axes_1": 63})
    p.manifest["elements"][1]["editable"][0].pop("value_original")
    assert quicklayout._initial_widths(p, 90) == pytest.approx({"axes_0": 27, "axes_1": 17.1})


def test_a_previously_compacted_group_does_not_grant_permission_to_halve_it_again(licensed):
    def panel(key):
        p = _already_arranged()
        p.key = key

        def render(patches):
            w, h = next(x["value"] for x in patches if x["prop"] == "size_mm")
            # 脚本里两轴各宽 63 mm，上次被排成 27 mm。19.5 mm 比原稿的一半更窄，
            # 也达不到 20 mm 的可读宽度，却大于上次排版的一半。
            width = 27 if w == 90 or w > 100 else 19.5
            first = [0.12, 0.15, width / w, 0.7]
            m = _already_arranged().manifest
            m["size_mm"] = [w, h]
            m["elements"][0]["ink_bbox"] = [0.5 / w, 5 / h, 1 - 0.5 / w, 1 - 0.5 / h]
            m["elements"][0]["editable"][0]["value"] = [w, h]
            m["elements"][1]["bbox"] = first
            m["elements"][2]["bbox"] = [0.60, *first[1:]]
            return {"manifest": m, "warnings": []}

        p.render = render
        return p

    out = _plan([panel(k) for k in "abcd"], solver=_stack_solver(70))
    assert out["grid"]["cols"] == 1
    assert out["height_advice_mm"] == quicklayout.MAX_PAGE_H_MM


def test_equal_panel_keeps_the_first_render_when_outer_layout_only_resizes_it(licensed):
    # 初次点击等比组图时，外层只改图幅。没有 position 覆盖，清单里也就没有 value_original。
    # 第一次与复点都应按原图 60 × 40 上的曲线尺寸算，避免抢走上一排热图的高度。
    a, _ = _shrinking("a", lambda *_: 0.0)
    b, _ = _shrinking("b", lambda *_: 0.0)
    original = a.render
    requests = []

    def mixed(patches):
        result = original(patches)
        elements = result["manifest"]["elements"]
        first = elements[1]
        first["bbox"] = [0.2, 0.15, 0.7, 0.3]
        first["editable"][0]["value"] = "equal"
        elements.append(
            {
                "gid": "axes_1",
                "role": "axes",
                "bbox": [0.2, 0.6, 0.7, 0.25],
                "editable": [{"prop": "aspect", "value": "auto"}],
            }
        )
        return result

    def capture(payload):
        requests.append(payload)
        return {"error": "page_too_small"}

    a.render = mixed
    assert _plan([a, b], columns=2, figure_solver=capture)["ok"]
    (inner,) = requests
    assert inner["figure"]["size_mm"] == [72.5, 50]
    assert inner["axes"][1]["bbox"] == [0.2, 0.6, 0.7, 0.25]
    assert inner["axes"][1]["source_plot_mm"] == [42, 10]


@pytest.mark.parametrize("original", [True, False])
def test_inner_layout_keeps_the_current_frame_but_scales_from_script(licensed, original):
    # 上排是等比例图，下排是普通曲线图。外层定框之后再排内部，
    # 下排不能拿上一次排完的高度当作原图高度，复点会再长一截。
    p = _already_arranged()
    p.patches = list(p.base)
    first, second = p.manifest["elements"][1:]
    first["editable"][1]["value"] = "equal"
    first["bbox"], second["bbox"] = [0.1, 0.15, 0.8, 0.3], [0.1, 0.6, 0.8, 0.2]
    if not original:
        second["editable"][0].pop("value_original")
    frame = [9, 26.7, 9, 35.6]
    seen = []

    def solver(payload):
        seen.append(payload)
        return {"error": "page_too_small"}

    with pytest.raises(quicklayout.QuickLayoutError, match="page_too_small"):
        quicklayout._layout_inside(p, {}, {}, 8, solver, frame=frame)
    (req,) = seen
    assert req["arrange"] == {"canvas": "keep", "page_h": 178}
    assert req["target"]["frame_mm"] == frame
    assert [ax["bbox"] for ax in req["axes"]] == [first["bbox"], second["bbox"]]
    assert req["axes"][1]["source_plot_mm"] == ([63, 72] if original else [72, 35.6])
    assert p.patches == p.base


@pytest.mark.parametrize("warn_on_rollback", [False, True])
def test_spec_groups_reuse_only_the_latest_warning_free_render(monkeypatch, warn_on_rollback):
    calls = []
    candidate = [{"gid": "axes_0", "prop": "linewidth", "value": 1.0}]
    chosen = [{"gid": "axes_0", "prop": "linewidth", "value": 1.5}]

    def render(patches):
        calls.append(list(patches))
        m = _manifest([90, 60], [0.1, 0.2, 0.8, 0.7])
        m["observed"] = len(calls)
        warnings = ["restore"] if warn_on_rollback and len(calls) == 3 else []
        return {"manifest": m, "warnings": warnings}

    def run(render, base, scale, profile, only):
        result = render(base)
        assert not result.get("warnings")
        if only is None:
            render(candidate)
            render(base)  # 必须实际撤回，不能拿第一次量到的原样代替
            return {"ok": False}
        assert result["manifest"]["observed"] == (4 if warn_on_rollback else 3)
        render(chosen)
        return {"ok": True, "patches": chosen}

    monkeypatch.setattr(quicklayout.specfix, "transaction", run)
    monkeypatch.setattr(quicklayout.specfix, "all_issues", lambda *args: [])
    monkeypatch.setattr(quicklayout.specfix, "select", lambda *args: [("line_width", "axes_0")])
    p = _already_arranged()
    p.base = []
    p.render = render
    quicklayout._spec_fix(p, {})
    assert calls == [[], candidate, []] + ([[]] if warn_on_rollback else []) + [chosen]
    assert p.manifest["observed"] == len(calls)
    assert p.patches == chosen and p.specfix_ok


def test_identical_spec_candidate_reuses_last_frame_but_a_mutated_list_redraws(monkeypatch):
    p = _already_arranged()
    p.patches = [{"gid": "figure", "prop": "size_mm", "value": [90.0, 60.0]}]
    widths = []

    def draw(patches):
        w = patches[0]["value"][0]
        widths.append(w)
        return {"manifest": _manifest([w, 60], [0.1, 0.2, 0.8, 0.7])}

    def run(render, base, *_):
        render(base)
        candidate = [{"gid": "figure", "prop": "size_mm", "value": [90.0, 60.0]}]
        render(candidate)
        candidate[0]["value"][0] = 92.0
        render(candidate)
        render(base)
        render(base)
        return {"ok": True, "patches": base}

    monkeypatch.setattr(quicklayout.specfix, "transaction", run)
    p.render = draw
    quicklayout._spec_fix(p, {})
    assert widths == [90, 92, 90]
    assert p.size_mm == [90, 60]


def test_spec_render_does_not_cache_a_warning_or_cross_panel_boundary(monkeypatch):
    def run(render, base, scale, profile, only):
        render(base)
        return {"ok": True, "patches": base}

    monkeypatch.setattr(quicklayout.specfix, "transaction", run)
    for i in (1, 2):
        p = _already_arranged()
        calls = []

        def render(patches, i=i):
            m = _manifest([90, 60], [0.1, 0.2, 0.8, 0.7])
            m["tag"] = i
            calls.append(i)
            return {"manifest": m, "warnings": ["ignored"] if len(calls) == 1 else []}

        p.render = render
        quicklayout._spec_fix(p, {})
        assert calls == [i, i]
        assert p.manifest["tag"] == i


def _inner_pass(panel, misses):
    return quicklayout._tidy_insides(
        [panel],
        [],
        {"k": {}},
        tw=100,
        gap_mm=3,
        padding=2,
        profile={},
        label_pt=8,
        page_h=None,
        solver=None,
        bind=None,
        clearance={},
        misses=misses,
    )


@pytest.mark.parametrize(
    ("code", "again"),
    [
        ("not_converged", False),
        ("page_too_small", False),
        ("unavailable", True),
        ("invalid_plan", True),
        ("render_failed", True),
    ],
)
def test_only_repeatable_local_failures_can_skip_an_identical_inner_pass(monkeypatch, code, again):
    panel = _already_arranged()
    before = panel.manifest
    events = []
    misses = {}

    def fail(*a, **kw):
        events.append("try")
        raise quicklayout.QuickLayoutError(code)

    def restore(patches):
        events.append(("restore", list(patches)))
        return {"manifest": before}

    panel.render = restore
    monkeypatch.setattr(quicklayout, "plan_figure", fail)
    assert not _inner_pass(panel, misses)
    assert events == ["try", ("restore", [])]
    # 另一组图增高，本图在整页的位置变了，内部的条件完全没变。
    panel.box[:2] = [5, 10]
    assert not _inner_pass(panel, misses)
    assert events == ["try", ("restore", [])] * (2 if again else 1)
    assert panel.manifest == before and panel.patches == []
    assert not _inner_pass(panel, {})  # 再点一次是另一笔事务
    assert events[-2:] == ["try", ("restore", [])]
    assert events.count("try") == (3 if again else 2)


@pytest.mark.parametrize("what", ["size", "patch", "tick", "figure", "non_json"])
def test_an_inner_retry_observes_each_local_change(monkeypatch, what):
    panel = _already_arranged()
    panel.patches = list(panel.base)
    attempts = []

    def fail(*a, **kw):
        attempts.append(1)
        raise quicklayout.QuickLayoutError("not_converged")

    misses = {}
    monkeypatch.setattr(quicklayout, "plan_figure", fail)
    assert not _inner_pass(panel, misses)
    if what == "size":
        panel.box[3] += 0.0001
    elif what == "patch":
        panel.patches[0]["value"][1] += 0.001
    elif what == "tick":
        panel.manifest["elements"][1]["editable"].append({"prop": "xlabel", "value": "Signal"})
    elif what == "figure":
        panel.size_mm = [90.00001, 178]
    else:
        panel.manifest["opaque"] = object()
    assert not _inner_pass(panel, misses)
    assert len(attempts) == 2


def test_outer_rejection_must_be_rechecked_after_other_figures_move(monkeypatch):
    panel = _already_arranged()
    checks = []

    def check(*a, **kw):
        checks.append(1)
        return [{"metric": "gap", "delta_mm": 4}] if len(checks) == 1 else []

    monkeypatch.setattr(quicklayout, "check", check)
    monkeypatch.setattr(
        quicklayout, "plan_figure", lambda p, **kw: setattr(p, "patches", list(panel.base))
    )
    misses = {}
    assert not _inner_pass(panel, misses)
    assert not misses and not panel.patches
    assert _inner_pass(panel, misses)
    assert len(checks) == 2 and panel.patches == panel.base


def test_inner_measurement_can_request_more_room_without_changing_the_valid_frame(monkeypatch):
    """图内验收已过，但刻度变宽让左边缘失去对齐。保留有效版本，下一次外层求解要知道缺口。"""
    panel = _already_arranged()
    original = panel.manifest
    original_box = list(panel.box)

    def wider_ticks(candidate, **kw):
        changed = [dict(e) for e in candidate.manifest["elements"]]
        changed[1]["bbox"] = [0.17, 0.1, 0.25, 0.8]
        candidate.manifest = {**original, "elements": changed}
        candidate.patches = [{"prop": "position", "gid": "axes_0", "value": [0.17, 0.1, 0.25, 0.8]}]

    monkeypatch.setattr(quicklayout, "plan_figure", wider_ticks)
    monkeypatch.setattr(
        quicklayout, "check", lambda *a, **kw: [{"metric": "align_left", "delta_mm": 4.5}]
    )
    clearance = {}

    def tidy():
        return quicklayout._tidy_insides(
            [panel],
            [],
            {"k": {}},
            tw=100,
            gap_mm=3,
            padding=2,
            profile={},
            label_pt=8,
            page_h=None,
            solver=None,
            bind=None,
            clearance=clearance,
        )

    assert tidy()
    assert panel.manifest is original and panel.box == original_box and not panel.patches
    request = quicklayout._panel_input("p1", panel, clearance["k"])
    assert request["edge_clearance_mm"] == pytest.approx([15.3, 0, 0, 0])
    assert not tidy()  # 同一个缺口只重试一次
    assert "edge_clearance_mm" not in quicklayout._panel_input("p1", panel)


@pytest.mark.parametrize(("opposed", "existing"), [(False, False), (True, False), (True, True)])
def test_plain_grid_reports_minimum_width_after_measured_tick_overlap(
    licensed, monkeypatch, opposed, existing
):
    p = _already_arranged()
    if opposed:
        # 下排重点在左，上排重点在右。上排的参照图需要更宽才能读清刻度。
        levels = dict(axes_0=1, axes_1=5, axes_2=5, axes_3=1)
        elements = p.manifest["elements"]
        for i, e in enumerate(elements[1:]):
            e["bbox"][3] = 0.3
            elements.append({**e, "gid": f"axes_{i + 2}", "bbox": [0.12 + i * 0.5, 0.6, 0.3, 0.3]})
        monkeypatch.setattr(
            quicklayout.layoutdemand,
            "measure",
            lambda *_: quicklayout.layoutdemand.Demand(axes=levels),
        )
    labels = ("axes_0.xticklabels_1", "axes_0.xticklabels_2")
    for i, gid in enumerate(labels):
        p.manifest["elements"].append(
            {"gid": gid, "role": "xticklabel", "bbox": [0.16 + i * 0.04, 0.91, 0.05, 0.02]}
        )
    seen = []
    overlap = {(quicklayout.interference.CHECK_TEXT_OVERLAP, labels): 1.0}
    monkeypatch.setattr(quicklayout, "_clashes", lambda _: overlap if existing or seen else {})

    def solver(payload):
        seen.append(payload)
        if existing or len(seen) > 1:
            return {"ops": [], "error": "page_too_small"}
        ops = [{"op": "figure.size", "ref": "f", "w": 90, "h": 178}]
        for ax in payload["axes"]:
            x, y, w, h = ax["bbox"]
            ops.append(dict(op="axes.position", ref="f", element_ref=ax["ref"], x=x, y=y, w=w, h=h))
        return {"ops": ops, "col_class": True}

    with pytest.raises(quicklayout.QuickLayoutError, match="page_too_small"):
        quicklayout.plan_figure(
            p,
            page={"w": 90, "h": 178},
            target="page",
            canvas="keep",
            profile={},
            label_pt=8,
            solver=solver,
            fix_spec=False,
        )
    assert len(seen) == (1 if existing else 2)
    if not existing:
        assert "min_width_mm" not in seen[0]["axes"][0]
        if opposed:
            assert [ax["col_class"] for ax in seen[0]["axes"]] == [1, 1, 0, 0]
    assert seen[-1]["axes"][0]["min_width_mm"] > 27
    assert all("min_width_mm" not in ax for ax in seen[-1]["axes"][1:])
    assert len({ax["col_class"] for ax in seen[-1]["axes"]}) == 1


@pytest.mark.parametrize("delta,expected", [(0.0, 2), (0.002, 3)])
def test_only_an_identical_accepted_panel_can_skip_the_next_render(licensed, delta, expected):
    a, calls = _shrinking("a", lambda _n, _w: 0.0)
    b, _ = _shrinking("b", lambda _n, _w: 0.0)
    asked = []

    def solve(payload):
        asked.append(payload["round"])
        return _stack_solver(50 + (delta if payload["round"] > 1 else 0))(payload)

    result = _plan([a, b], columns=2, solver=solve)
    assert asked == [1, 2]  # 仍然求解、检查第二轮的全部盒子
    assert calls["n"] == expected
    assert calls["patches"] == result["panels"][0]["patches"]


@pytest.mark.parametrize(("manual", "box_only"), [(False, False), (True, False), (False, True)])
def test_outer_tick_feedback_is_measured_and_excludes_manual_grids(
    licensed, monkeypatch, manual, box_only
):
    a, _ = _shrinking("a", lambda _n, _w: 0.0)
    b, _ = _shrinking("b", lambda _n, _w: 0.0)
    labels = ("axes_0.yticklabels_1", "axes_0.yticklabels_2")
    draw = a.render

    def render(patches):
        out = draw(patches)
        m = out["manifest"]
        if m["size_mm"][1] == 50:
            m["tight"] = True
            for i, gid in enumerate(labels):
                m["elements"].append(
                    {"gid": gid, "role": "ticklabel", "bbox": [0.1, 0.21 + i * 0.04, 0.05, 0.05]}
                )
        return out

    a.render = render
    conflict = {(quicklayout.interference.CHECK_TEXT_OVERLAP, labels): 1.0}
    monkeypatch.setattr(quicklayout, "_clashes", lambda m: conflict if m.get("tight") else {})
    if box_only:  # 布局框相交、字形没碰到：验收放过，反馈也不许因此加高
        monkeypatch.setattr(quicklayout.textink, "clear_pairs", lambda *_: {labels})
    seen = []

    def solve(payload):
        pa, pb = payload["panels"]
        assert "tick_min_mm" not in pb
        seen.append(pa.get("tick_min_mm"))
        return _stack_solver(60 if seen[-1] else 50)(payload)

    if box_only:
        out = _plan([a, b], solver=solve)
        assert all(x is None for x in seen) and out["panels"][0]["box"][3] == 50
    elif manual:
        out = _plan([a, b], columns=1, solver=solve)
        assert [n["ref"] for n in out["notes"] if n["code"] == "crowded"] == ["a"]
        assert all(x is None for x in seen)
    else:
        out = _plan([a, b], solver=solve)
        assert seen[0] is None and seen[1] == pytest.approx([0.0, 49.0])
        assert out["panels"][0]["box"][3] == 60


@pytest.mark.parametrize("mode", ["fit", "manual", "keep", "no_clip", "declined"])
def test_auto_reserves_space_only_for_alternating_clipped_tick_widths(licensed, mode):
    # 第二档高度触发另一套刻度。右侧文字比前一档多占 1.7 mm，超出图框。
    wider = 0.28 if mode == "no_clip" else 1.7
    a, calls = _shrinking("a", lambda n, w: wider if n == 3 else 0.0)
    b, _ = _shrinking("b", lambda n, w: 0.0)
    reported = []

    def solver(payload):
        left, right = payload["panels"]
        assert "edge_clearance_mm" not in right
        reported.append(left.get("edge_clearance_mm"))
        if mode == "declined" and reported[-1]:
            return {"error": "page_too_small"}
        return _stack_solver(54 if payload["round"] == 2 else 50)(payload)

    out = _plan(
        [a, b],
        page={"w": 150, "h": 297, "margin": 0},
        columns=1 if mode == "manual" else None,
        canvas="keep" if mode == "keep" else "fit",
        solver=solver,
    )
    assert out["ok"] and calls["patches"] == out["panels"][0]["patches"]
    assert reported[:3] == [None] * 3
    if mode in ("manual", "keep", "no_clip"):
        assert not any(reported)
    else:
        assert reported[3] == pytest.approx([0, 0, 16.4, 0], abs=0.001)
        if mode == "declined":
            assert reported[4:] == [None]


@pytest.mark.parametrize(
    "mode", ["normal", "changed_width", "changed_axis", "equal", "slope", "nested"]
)
def test_alternating_edge_measurement_never_crosses_plot_or_column_changes(mode):
    tracker = quicklayout._EdgeHistory()

    def query(over, index):
        p = _placed("p", list(A_BOX), [0.2, 0.1, 0.65, 0.7])
        if mode == "changed_width" and index == 1:
            p.size_mm[0] += 3
        if mode == "equal":
            p.equal_aspect = True
        data = quicklayout._panel_input("p", p)
        data["ink_bbox"][0] = (0.5 - over) / p.size_mm[0]
        if mode == "changed_axis" and index == 1:
            data["elements"][0]["ref"] = "e2"
        if mode == "nested":
            data["elements"].append(dict(data["elements"][0], ref="e2"))
        return data

    for i, over in enumerate([0, 1.0, 0.5 if mode == "slope" else 0]):
        original = query(over, i)
        adjusted = tracker.observe(original)
        assert "edge_clearance_mm" not in original
        if mode == "normal" and i == 2:
            assert adjusted["edge_clearance_mm"] == pytest.approx([15.5, 0, 0, 0], abs=0.001)
        else:
            assert original == adjusted
    if mode == "normal":
        # 文字还在变宽时不能用较窄的旧值覆盖新测量。
        assert tracker.observe(query(2.0, 3))["edge_clearance_mm"][0] >= 16.499
        other = query(0, 4)
        other["size_mm"][0] += 1
        assert tracker.observe(other) == other


@pytest.mark.parametrize(
    ("caps", "legacy"), [({"layout_placement"}, True), ({"layout_solo"}, False)]
)
def test_manifests_are_read_the_old_way_under_an_older_component(licensed, caps, legacy):
    ps = [_shrinking(k, lambda *_: 0)[0] for k in "ab"]
    _plan(ps, solver=_stack_solver(50), pro_caps=frozenset(caps))
    assert [bool(p.manifest.get(quicklayout.quicklayoutfig.LEGACY)) for p in ps] == [legacy] * 2


@pytest.mark.parametrize("canvas", ["fit", "keep"])
def test_older_component_ignores_subplot_crowding_on_single_figures(licensed, monkeypatch, canvas):
    """与上面同一份重叠：旧组件下不点名、不减列、固定画布也照常交出结果。"""
    _mark_clash_at_size(monkeypatch, lambda w, h: w > 60)
    ps = [_shrinking(k, lambda *_: 0)[0] for k in "ab"]
    out = _plan(ps, canvas=canvas, pro_caps=frozenset())
    assert not [n for n in out["notes"] if n["code"] == "crowded"]


@pytest.mark.parametrize(("caps", "redrawn"), [(set(), True), ({"layout_solo"}, False)])
def test_older_component_measures_a_fresh_draw_after_the_spec_fix(
    licensed, monkeypatch, caps, redrawn
):
    """旧组件照原做法：规范修正之后一定再画一次才量（少这一步，配旧组件的页高会与从前差一点）。"""
    ps = [_shrinking(k, lambda *_: 0) for k in "ab"]
    after: dict[str, int] = {}
    monkeypatch.setattr(
        quicklayout, "_spec_fix", lambda p, _profile: after.setdefault(p.key, calls[p.key]["n"])
    )
    calls = {p.key: c for p, c in ps}
    drawn: list[bool] = []

    def solver(payload):
        if payload["round"] == 2 and not drawn:
            drawn.extend(calls[k]["n"] > n for k, n in after.items())
        return _stack_solver(50)(payload)

    quicklayout.plan(
        [p for p, _ in ps],
        [],
        page=PAGE | {"margin": 0},
        target="double",
        gap_mm=3,
        profile={},
        label_pt=9,
        solver=solver,
        pro_caps=frozenset(caps),
    )
    assert drawn == [redrawn] * 2


def test_box_only_overlaps_never_cost_a_column(licensed, monkeypatch):
    """多子图（左上角外侧序号）+ 单图：只是布局框擦到、字形没碰到的重叠，不许让任何一处判据减列。"""
    _mark_clash_at_size(monkeypatch, lambda w, h: 60 < w < 100)
    monkeypatch.setattr(quicklayout.textink, "clear_pairs", lambda _m, _svg, pairs, _g: set(pairs))
    compound, _ = _shrinking("a", lambda *_: 0)
    one_axes = compound.render

    def two_axes(patches):
        out = one_axes(patches)
        elements = out["manifest"]["elements"]
        first = next(e for e in elements if e["role"] == "axes")
        x, y, w, h = first["bbox"]
        first["bbox"] = [x, y, w * 0.45, h]
        elements.append({**first, "gid": "axes_1", "bbox": [x + w * 0.55, y, w * 0.45, h]})
        return out

    compound.render = two_axes
    single, _ = _shrinking("b", lambda *_: 0)
    out = _plan([compound, single])
    assert out["grid"]["cols"] == 2
    assert not [n for n in out["notes"] if n["code"] in ("columns_reduced", "crowded")]
