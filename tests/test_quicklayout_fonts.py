"""跨脚本匹配坐标字号。读者看到的是页面上的物理字号，不是输入图片的像素。"""

from copy import deepcopy

import pytest

from tavotto.engine import layoutfonts, profiles, quicklayout, specfix


def _el(gid, role, **fields):
    return {
        "gid": gid,
        "role": role,
        "bbox": [0.1, 0.2, 0.3, 0.1],
        "editable": [{"prop": k, "value": v} for k, v in fields.items()],
    }


def _chart(size=8, label=None, n=1):
    entries = []
    for i in range(n):
        axis = f"axes_{i}"
        entries.append(_el(axis, "axes", visible=True))
        for dim in "xy":
            entries.extend(
                [
                    _el(f"{axis}.{dim}ticks", "ticks", fontsize=size, visible=True),
                    _el(f"{axis}.{dim}ticklabels_0", "ticklabel", text="10"),
                    _el(
                        f"{axis}.{dim}label", "axis_label", text="Amplitude", fontsize=label or size
                    ),
                ]
            )
        entries.append(_el(f"{axis}.title", "title", text="(a) Sample", fontsize=18))
    return {"elements": entries, "size_mm": [140, 90]}


def _match(*charts, profile=None, protected=None):
    panels = {
        str(i): (chart, [el for el in chart["elements"] if el["role"] in ("axes", "axes3d")])
        for i, chart in enumerate(charts)
    }
    original = deepcopy(panels)
    generic = {"min_effective_font_size_pt": 6, "absolute_min_font_size_pt": 6}
    result = layoutfonts.match(panels, generic if profile is None else profile, protected or set())
    assert panels == original
    return result


def test_independent_charts_get_one_vote_even_with_a_large_grid():
    # 9 格不应让这一张图压过两份普通图，也不把标题、图例和数据标注都压成同号。
    big = _chart(14, 17.5, 9)
    big["elements"].append(_el("axes_0.texts_1", "text", text="13", fontsize=6))
    changed = _match(_chart(7), big, _chart(8))
    assert set(changed) == {"1"}
    assert len(changed["1"]) == 36
    assert changed["1"]["axes_8.xticks"] == 8
    assert changed["1"]["axes_1.ylabel"] == 10
    assert not any("texts_" in gid or "title" in gid for gid in changed["1"])


def test_match_is_permutation_invariant_and_only_reduces_real_outliers():
    regular, larger = _chart(7), _chart(13.3)
    reverse = _match(larger, regular)
    assert set(reverse) == {"0"}
    assert set(reverse["0"].values()) == {7}
    assert set(_match(larger, regular, profile={})["0"].values()) == {8}
    assert reverse["0"] == _match(regular, larger)["1"]
    assert not _match(_chart(7), _chart(8.5))
    assert not _match(_chart(12))
    assert not _match(_chart(7), _chart(7))
    assert not _match(_chart(7), _chart(13), protected={"1"})


def test_profile_interval_and_manual_choices_win():
    profile = {"min_effective_font_size_pt": 8.1, "absolute_min_font_size_pt": 8.2}
    changes = _match(_chart(7), _chart(14), profile=profile)
    assert set(changes["1"].values()) == {8.5}
    assert not _match(_chart(7), _chart(14), profile=profile | {"max_font_size_pt": 8})
    # 保留单图内原有不同大小的标题和刻度，避免把次轴或插图压成主轴的字号。
    mixed = _chart(13, n=2)
    mixed["elements"].append(_el("axes_1.xticks", "ticks", fontsize=7))
    assert not _match(mixed, _chart(7))


@pytest.mark.parametrize("value", [False, "7", float("nan"), float("inf"), -1, 0, 1])
def test_no_font_vote_from_invalid_or_microscopic_text(value):
    assert not _match(_chart(value), _chart(14))


@pytest.mark.parametrize("body", [4.5, 5.7, 5.99, 6.0])
def test_same_vote_before_and_after_required_minimum_font_fix(body):
    # 一次排版中规范修正稍晚才执行。不能等到复点才缩小其余图的超大刻度。
    expected = _match(_chart(6), _chart(13.3))
    assert set(expected) == {"1"}
    assert set(expected["1"].values()) == {7}
    assert _match(_chart(body), _chart(13.3)) == expected


def test_only_visible_comparable_axes_vote():
    hidden = _chart(7)
    hidden["elements"][0]["editable"][0]["value"] = False
    assert not _match(hidden, _chart(15))
    locked = _chart(15)
    locked["elements"][0]["position_locked"] = True
    assert not _match(locked, _chart(7))
    projected = _chart(15)
    projected["elements"][0]["role"] = "axes3d"
    assert not _match(projected, _chart(7))
    labels = _chart(15)
    labels["elements"] = [e for e in labels["elements"] if e["role"] != "ticklabel"]
    assert not _match(labels, _chart(7))


def test_group_owned_by_an_inset_does_not_raise_the_main_axis_vote():
    big, inset = _chart(14), _chart(5)
    for e in inset["elements"]:
        e["gid"] = e["gid"].replace("axes_0", "axes_1")
    merged = {"elements": big["elements"] + inset["elements"]}
    changes = layoutfonts.match(
        {"a": (merged, [big["elements"][0]]), "b": (_chart(7), [_chart(7)["elements"][0]])},
        {},
        set(),
    )
    assert len(changes["a"]) == 4
    assert all(gid.startswith("axes_0.") for gid in changes["a"])


def test_no_new_inversion_over_a_legend_and_respect_mixed_setters():
    big = _chart(14)
    big["elements"].append(_el("axes_0.legend", "legend", fontsize=13))
    assert not _match(big, _chart(7))
    big = _chart(14)
    next(e for e in big["elements"] if e["role"] == "ticks")["editable"][0]["mixed"] = True
    assert not _match(big, _chart(7))


def test_font_match_cannot_retouch_user_patches_or_change_an_unrelated_artist():
    first, second = _chart(8), _chart(14)
    panels = [
        quicklayout.Panel(str(i), "fixture.py", [], [0, 0, 35, 45], None, manifest=m)
        for i, m in enumerate((first, second))
    ]
    controlled = panels[1]
    controlled.base = [{"gid": "axes_0.xticks", "prop": "fontsize", "value": 14}]
    assert not quicklayout._match_axis_fonts(panels, {})
    controlled.base = []
    controlled.patches = [{"gid": "axes_0.yticks", "prop": "fontsize", "value": 14}]
    assert not quicklayout._match_axis_fonts(panels, {})
    controlled.patches = [{"gid": "axes_0.lines_0", "prop": "color", "value": "red"}]
    assert quicklayout._match_axis_fonts(panels, {})["1"]["axes_0.xlabel"] == 8


def _in_font(panel, gid):
    el = next(e for e in panel.manifest["elements"] if e["gid"] == gid)
    return next(f["value"] for f in el["editable"] if f["prop"] == "fontsize")


def _drawing(font=14, *, ignore=None, warning=False):
    initial = _chart(font)
    initial["elements"] = [e for e in initial["elements"] if e["role"] != "title"]
    initial["elements"].insert(0, _el("figure", "figure", size_mm=[140, 90]))
    # 每条刻度和轴标题都落在纸上，且互相分开。单独检查事务，不让假渲染引入冲突。
    for i, el in enumerate(initial["elements"]):
        el["bbox"] = [0.2, 0.1 * i, 0.1, 0.025]
    initial["elements"][0]["bbox"] = [0, 0, 1, 1]
    initial["elements"][1]["bbox"] = [0.22, 0.18, 0.65, 0.63]
    calls = []

    def render(patches):
        calls.append(deepcopy(patches))
        manifest = deepcopy(initial)
        current = {el["gid"]: el for el in manifest["elements"]}
        for patch in patches:
            if patch["gid"] == ignore:
                continue
            el = current[patch["gid"]]
            field = next(f for f in el["editable"] if f["prop"] == patch["prop"])
            field["value"] = patch["value"]
        manifest["frame"] = len(calls)
        return {"manifest": manifest, "warnings": ["cannot apply"] if warning else []}

    panel = quicklayout.Panel("p", "example.py", [], [0, 0, 140, 90], render, manifest=initial)
    panel.patches = [{"gid": "figure", "prop": "size_mm", "value": [140, 90]}]
    return panel, calls


def test_one_cached_render_with_the_actual_specfix_transaction():
    panel, calls = _drawing()
    before = deepcopy(panel.manifest)
    target = _match(_chart(8), panel.manifest, profile={})["1"]
    assert len(target) == 4
    quicklayout._spec_with_fonts(panel, {"severity": {}}, target, quicklayout._clashes(before))
    assert panel.specfix_ok
    assert calls == [panel.patches]
    assert all(_in_font(panel, gid) == 8 for gid in target)
    assert panel.manifest["frame"] == 1
    assert not panel.base and len(panel.patches) == 1 + len(target)
    assert not layoutfonts.applied(before, target)


def _thin_guide(font=12, **kw):
    p, calls = _drawing(font=font, **kw)
    label = next(e for e in p.manifest["elements"] if e["gid"] == "axes_0.ylabel")
    label["bbox"] = [-0.04, 0.55, 0.03, 0.1]
    return p, calls


@pytest.mark.parametrize("restored", [True, False])
def test_only_axis_margin_can_wait_for_the_whole_page_but_must_pass_verdict(restored):
    p, calls = _thin_guide()
    profile = {"severity": {}}
    quicklayout._spec_fix(p, profile, wait_for_axis=True)
    assert p.pending_margin and p.specfix_ok is None
    assert calls == [p.patches]
    # 二次排版的真实清单。只有确实回到图框内才算过关。
    if restored:
        label = next(e for e in p.manifest["elements"] if e["gid"] == "axes_0.ylabel")
        label["bbox"][0] = 0.03
    assert quicklayout._check_margin(p, profile) is restored
    assert p.specfix_ok is restored
    assert not p.pending_margin and len(calls) == 1
    assert not quicklayout._check_margin(p, profile)


@pytest.mark.parametrize("role", ["legend", "colorbar", "text", "title", "axes3d", "axes"])
def test_wait_for_axis_does_not_defer_figure_content_or_composed_axes(role):
    p, _ = _thin_guide()
    p.manifest["elements"].append(_el("axes_1", role))
    assert not quicklayout._margin_targets(p.manifest, {"severity": {}})


@pytest.mark.parametrize("problem", ["", "size", "box", "missing", "protected", "clipped"])
def test_margin_verdict_checks_the_final_requested_size_and_all_other_protections(problem):
    p, calls = _thin_guide()
    profile = {"severity": {}}
    quicklayout._spec_fix(p, profile, wait_for_axis=True)
    assert p.pending_margin
    # 第一轮图幅 140 × 90。相邻组图收紧以后，求解器只给本行 86 mm 高。
    # 采用真实回读的图幅，用户可编辑属性和外框各自按本身的精度舍入。
    p.manifest = deepcopy(p.manifest)
    elements = {e["gid"]: e for e in p.manifest["elements"]}
    if problem != "clipped":
        elements["axes_0.ylabel"]["bbox"][0] = 0.03
    p.box[2:] = [140.04, 85.0 if problem == "box" else 86.01]
    p.patches = (
        []
        if problem == "missing"
        else [{"gid": "figure", "prop": "size_mm", "value": [140.041, 86.008]}]
    )
    h = 87.01 if problem == "size" else 86.01
    p.manifest["size_mm"] = [140.04, h]
    elements["figure"]["editable"][0]["value"] = [140, round(h, 1)]
    if problem == "protected":
        elements["axes_0.xlabel"]["editable"][0]["value"] = "changed by worker"
    assert quicklayout._check_margin(p, profile) is (not problem)
    assert p.specfix_ok is (not problem)
    assert not p.pending_margin and len(calls) == 1


def test_wait_for_axis_only_handles_its_own_labels(monkeypatch):
    too_small, _ = _thin_guide(font=7)
    assert not quicklayout._margin_targets(too_small.manifest, {"severity": {}})
    p, _ = _thin_guide()
    m = p.manifest
    assert quicklayout._margin_targets(m, {"severity": {}}) == [
        ("element-outside-figure", "axes_0.ylabel")
    ]
    m["elements"][1]["position_locked"] = True
    assert not quicklayout._margin_targets(m, {"severity": {}})
    m["elements"][1]["position_locked"] = False
    monkeypatch.setattr(
        quicklayout.specfix, "select", lambda *_: [("element-outside-figure", "axes_2.ylabel")]
    )
    assert not quicklayout._margin_targets(m, {})


def test_nonlayout_targets_still_use_the_original_clean_frame(monkeypatch):
    p, calls = _thin_guide()
    monkeypatch.setattr(
        quicklayout.specfix,
        "select",
        lambda *_: [("element-outside-figure", "axes_0.ylabel"), ("line-width", "axes_0.lines_0")],
    )

    def run(render, base, *_):
        assert render(base)["manifest"]["frame"] == 1
        return {"ok": True, "patches": base}

    monkeypatch.setattr(quicklayout.specfix, "transaction", run)
    quicklayout._spec_fix(p, {"severity": {}}, wait_for_axis=True)
    assert not p.pending_margin and p.specfix_ok and len(calls) == 1


@pytest.mark.parametrize("reason", ["manual", "equal", "disabled", "empty"])
def test_wait_for_axis_respects_explicit_positions_and_layout_mode(reason, monkeypatch):
    p, calls = _thin_guide()
    if reason == "empty":
        p.patches = []
    if reason == "manual":
        p.patches.append({"gid": "axes_0.xticks", "prop": "fontsize", "value": 10})
    if reason == "equal":
        p.equal_aspect = True
    monkeypatch.setattr(quicklayout, "_margin_targets", lambda *_: pytest.fail("unexpected"))
    monkeypatch.setattr(
        quicklayout.specfix, "transaction", lambda _, base, *_args: {"ok": True, "patches": base}
    )
    quicklayout._spec_fix(p, {"severity": {}}, wait_for_axis=reason != "disabled")
    assert not p.pending_margin and p.specfix_ok and len(calls) == 1


def test_warning_on_first_frame_cannot_be_reused_as_a_margin_candidate():
    p, calls = _thin_guide(warning=True)
    with pytest.raises(quicklayout.QuickLayoutError, match="render_failed"):
        quicklayout._spec_fix(p, {"severity": {}}, wait_for_axis=True)
    assert not p.pending_margin and len(calls) == 1


def test_partial_or_missing_readback_restores_the_whole_figure_and_ordinary_spec():
    omitted = "axes_0.ylabel"
    panel, calls = _drawing(ignore=omitted)
    base = deepcopy(panel.patches)
    target = _match(_chart(8), panel.manifest)["1"]
    quicklayout._spec_with_fonts(
        panel, {"severity": {}}, target, quicklayout._clashes(panel.manifest)
    )
    assert panel.specfix_ok
    assert len(calls) == 2
    assert calls[0] != calls[1] == panel.patches == base
    assert all(_in_font(panel, gid) == 14 for gid in target)
    assert panel.manifest["frame"] == 2
    assert not layoutfonts.applied({"elements": []}, target)


def test_a_new_clash_with_smaller_text_discards_the_trial(monkeypatch):
    # 真图里，图例锚点、外侧文字等也可能随字体移动。
    panel, calls = _drawing()
    target = _match(_chart(8), panel.manifest)["1"]
    original = deepcopy(panel.patches)
    monkeypatch.setattr(quicklayout, "_clashes", lambda _: {("title", "label"): 1})
    quicklayout._spec_with_fonts(panel, {"severity": {}}, target, {})
    assert calls[-1] == panel.patches == original
    assert _in_font(panel, "axes_0.yticks") == 14
    assert panel.manifest["frame"] == 2


def test_regular_fixes_survive_a_failed_trial(monkeypatch):
    panel, calls = _drawing()
    target = _match(_chart(8), panel.manifest)["1"]
    before = deepcopy(panel.patches)
    regular = {"gid": "axes_0.xlabel", "prop": "fontsize", "value": 11}

    def partial(p, profile):
        p.specfix_ok = len(p.patches) == 1
        if p.specfix_ok:
            p.patches = p.patches + [regular]
        p.manifest = p.render(p.patches)["manifest"]

    monkeypatch.setattr(quicklayout, "_spec_fix", partial)
    quicklayout._spec_with_fonts(panel, {}, target, {})
    assert len(calls) == 2 and panel.specfix_ok
    assert panel.patches == before + [regular]
    assert _in_font(panel, "axes_0.xticks") == 14
    assert _in_font(panel, "axes_0.xlabel") == 11


def test_warning_is_never_a_successful_font_edit():
    panel, calls = _drawing(warning=True)
    target = _match(_chart(8), panel.manifest)["1"]
    with pytest.raises(quicklayout.QuickLayoutError, match="render_failed"):
        quicklayout._spec_with_fonts(panel, {"severity": {}}, target, {})
    assert calls and not panel.specfix_ok and not panel.base


def test_hidden_blank_and_invisible_text_do_not_vote():
    for patch in [dict(visible=False), dict(alpha=0), dict(text="  ")]:
        chart = _chart(7)
        for el in chart["elements"]:
            if el["role"] == "ticklabel":
                el["editable"] = _el("test", "ticklabel", **({"text": "1"} | patch))["editable"]
        assert not _match(chart, _chart(13))
    blank = _chart(12)
    for el in blank["elements"]:
        if el["role"] == "axis_label" and "xlabel" in el["gid"]:
            el["editable"] = _el("test", "axis_label", fontsize=11, text="")["editable"]
    assert "axes_0.xlabel" not in _match(blank, _chart(8))["0"]


@pytest.mark.parametrize(("multiplier", "changed"), [(6, False), (8, True), (24, True)])
def test_a_smaller_axis_multiplier_is_never_enlarged(multiplier, changed):
    """「×10⁴」随刻度字号一起改：它比目标小就整张不动，免得「只缩小」反而把它放大。"""
    chart = _chart(14)
    ticks = next(e for e in chart["elements"] if e["gid"] == "axes_0.yticks")
    ticks["editable"][0]["multiplier_pt"] = multiplier
    assert ("1" in _match(_chart(8), chart)) is changed


def test_clip_to_the_profile_without_inverting_the_hierarchy():
    ordinary = _chart(8)
    large_label = _chart(14, label=21)
    capped = {"max_font_size_pt": 9}
    proposed = _match(ordinary, large_label, profile=capped)
    assert proposed["1"]["axes_0.xlabel"] == 9
    assert proposed["1"]["axes_0.xticks"] == 8
    assert not _match(ordinary, large_label, profile={"max_font_size_pt": 8})
    unlabelled = _chart(14)
    unlabelled["elements"] = [e for e in unlabelled["elements"] if e["role"] != "axis_label"]
    unlabelled["elements"].append(_el("axes_0.legend", "legend", fontsize=12))
    assert not _match(ordinary, unlabelled)


@pytest.mark.parametrize("pid", profiles.all_profile_ids())
@pytest.mark.parametrize("body", [6, 7, 9, 10])
def test_every_journal_keeps_the_floor_and_the_match_only_shrinks(pid, body):
    """每本内置规范（含没选期刊时的默认规范）：结果不低于规范下限和 7 pt，只减不增。"""
    profile = profiles.load(pid)
    lower, upper = specfix.axis_font_bounds(profile)
    charts = [_chart(body), _chart(body), _chart(18, label=20)]
    changed = _match(*charts, profile=profile)
    before = {el["gid"]: el for el in charts[2]["elements"]}
    for key, targets in changed.items():
        assert key == "2"
        for gid, size in targets.items():
            assert size >= max(lower, layoutfonts.BODY_PT)
            assert upper is None or size <= upper
            assert size < next(
                f["value"] for f in before[gid]["editable"] if f["prop"] == "fontsize"
            )


def _plannable(font):
    """能走完整 `plan()` 的假图：图框与轴跟着 `size_mm` 走，字号读回来等于覆盖值。"""
    fonts = _chart(font)["elements"]
    fonts = [e for e in fonts if e["role"] in ("ticks", "ticklabel", "axis_label")]

    def render(patches):
        w, h = next((x["value"] for x in patches if x["prop"] == "size_mm"), [60, 40])
        ink = [0.5 / w, 5.0 / h, 1 - 1.0 / w, 1 - 5.5 / h]
        texts = deepcopy(fonts)
        for i, el in enumerate(texts):
            el["bbox"] = [0.02 + 0.12 * i, 0.9, 0.08, 0.02]
            for x in patches:
                if x["gid"] == el["gid"]:
                    next(f for f in el["editable"] if f["prop"] == x["prop"])["value"] = x["value"]
        elements = [
            {"gid": "figure", "role": "figure", "bbox": [0, 0, 1, 1], "ink_bbox": ink},
            _el("axes_0", "axes", visible=True) | {"bbox": [0.2, 0.15, 0.7, 0.7]},
            *texts,
        ]
        return {"manifest": {"elements": elements, "size_mm": [w, h]}, "warnings": []}

    return quicklayout.Panel(key="", rel_id="x.py", base=[], box=[0, 0, 60, 40], render=render)


def _side_by_side(payload):
    ops = []
    for i, p in enumerate(payload["panels"]):
        x = 1.5 + 74.5 * i
        ops += [
            {"op": "panel.place", "ref": p["ref"], "x": x, "y": 1.5, "w": 72.5, "h": 50},
            {"op": "figure.size", "ref": p["ref"], "w": 72.5, "h": 50},
            {"op": "label.place", "ref": p["ref"], "x": x + 0.5, "y": 2},
        ]
    cells = {p["ref"]: [0, i] for i, p in enumerate(payload["panels"])}
    grid = {"rows": 1, "cols": 2, "cells": cells, "col_ratios": [0.5, 0.5]}
    return {"ops": ops, "grid": grid | {"row_ratios": [1.0]}}


@pytest.mark.parametrize("manual", [False, True])
def test_whole_plan_never_rewrites_a_hand_set_font_size(monkeypatch, manual):
    """走完整的 `plan()`（含规范修正）：手改过 17 pt 的那张原样交回，没手改的对照会缩小。"""
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    monkeypatch.setattr(quicklayout, "target_width", lambda *_a: 150.0)
    panels = [_plannable(8), _plannable(17)]
    mine = {"gid": "axes_0.xticks", "prop": "fontsize", "value": 17}
    for i, p in enumerate(panels):
        p.key, p.patches = str(i), []
    panels[1].base = [mine] if manual else []
    out = quicklayout.plan(
        panels,
        [],
        page={"w": 210, "h": 297, "margin": 0},
        target="double",
        gap_mm=3,
        profile={"severity": {}},
        label_pt=9,
        fix_spec=True,
        match_axis_text=True,
        solver=_side_by_side,
    )
    fonts = {
        p["key"]: {x["gid"]: x["value"] for x in p["patches"] if x["prop"] == "fontsize"}
        for p in out["panels"]
    }
    assert not fonts["0"]
    if manual:
        assert fonts["1"] == {mine["gid"]: 17}
    else:
        assert set(fonts["1"].values()) == {8} and len(fonts["1"]) == 4
