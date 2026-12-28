"""合并过的脚本中，左标题、末端刻度和居中轴标题各自占用的毫米。"""

from __future__ import annotations

import json
from copy import deepcopy

import pytest

from tavotto.engine import (
    layoutdemand,
    layoutframe,
    layouttitles,
    quicklayout as q,
    quicklayoutfig as fig,
)
from test_quicklayout_frame import axis, field
from test_quicklayout_script_labels import _panel, _paper


def titled(width=52.8):
    m = _paper(["(a) Report X", "(b) Report Y"])
    elements = m["elements"]
    for i in range(2):
        gid = f"axes_{i}"
        x, top, _, h = elements[1 + 2 * i]["bbox"]
        elements[1 + 2 * i] = axis(i, [x, top, width / 160, h], "1.0" if i == 0 else "auto")

        def add(name, role, left, w, y, **extra):
            elements.append(
                dict(
                    gid=gid + "." + name,
                    role=role,
                    bbox=[x + left / 160, y, w / 160, 0.025],
                    **extra,
                )
            )

        for j in [2, 0, 1]:
            add("xticklabels_" + str(j), "ticklabel", width * j / 2 - 2, 4, 0.45)
        add("xlabel", "axis_label", width / 2 - 5, 10, 0.49, auto_labelpad_pt=4.0)
        add("ylabel", "axis_label", -6, 2, 0.22, auto_labelpad_pt=4.0)
    return m


def measured(m):
    return layouttitles.measure(fig.analyze(m), m, 1.5, 2.0)


@pytest.mark.parametrize("width", [52.8, 26.4, 13.25])
def test_title_overhang_changes_with_plot_width_but_its_length_does_not(width):
    source = titled(width)
    before = deepcopy(source)
    estimate = measured(source)
    assert estimate is not None and source == before
    assert set(estimate.bounds) == {"axes_0", "axes_1"}
    for parts in estimate.bounds.values():
        assert parts == pytest.approx([17.6, 2.0, 8.6, 10.0])
    # 标题在窄图中超出轴框 4.35 mm。不能把它再加到末端刻度的 2 mm 上。
    assert estimate.preferred == pytest.approx(2 * (6 + 17.6) + 1.5 + 4)
    assert estimate.preferred - estimate.tight_minimum == pytest.approx(2 * 2.5 * 25.4 / 72)


def test_left_budget_uses_the_actual_outer_ink_and_never_credits_custom_padding():
    m = titled()
    first = next(e for e in m["elements"] if e["gid"] == "axes_0.ylabel")
    first["auto_labelpad_pt"] = 4.001
    estimate = measured(m)
    assert estimate.preferred - estimate.tight_minimum == pytest.approx(layoutframe.PAD_SAVING_MM)
    m["elements"].append(
        dict(gid="axes_1.yticklabels_1", role="ticklabel", bbox=[0.52, 0.22, 0.02, 0.025])
    )
    estimate = measured(m)
    assert estimate.preferred == pytest.approx(estimate.tight_minimum)


def test_do_not_assume_an_off_center_axis_label_moves_as_a_centered_one():
    m = titled()
    e = next(e for e in m["elements"] if e["gid"] == "axes_0.xlabel")
    e["bbox"][0] = 0.09 + (52.8 - 4) / 160
    bounds = measured(m).bounds
    assert bounds["axes_0"] == pytest.approx([17.6, 6, 8.6, 0])
    assert bounds["axes_1"] == pytest.approx([17.6, 2, 8.6, 10])


@pytest.mark.parametrize(
    "change",
    [
        "ordinary",
        "images",
        "twin",
        "free",
        "offset",
        "missing",
        "inset",
        "legend",
        "spanning",
        "projection",
        "locked",
        "zero",
    ],
)
def test_require_a_complete_independent_grid_of_native_left_titles(change):
    m = titled()
    a = fig.analyze(m)
    assert layouttitles.measure(a, m, 1.5, 2)
    if change == "ordinary":
        a.mains[0].equal = False
    elif change == "images":
        a.mains[1].equal = True
    elif change == "twin":
        a.mains[0].twins.append("twin")
    elif change == "free":
        a.attached[0].gid = "axes_0.texts_0"
    elif change == "offset":
        a.attached[1].rect[0] += 1.0
    elif change == "missing":
        a.attached.pop()
    elif change == "inset":
        a.insets.append(("child", [5, 5, 8, 8], "axes_1"))
    elif change == "legend":
        a.edge_legends["legend"] = "top"
    elif change == "spanning":
        a.mains[0].row_peers = ("axes_1",)
    elif change == "projection":
        a.mains[0].projected = True
    elif change == "locked":
        a.locked = True
    elif change == "zero":
        a.mains[0].plot[3] = a.mains[0].plot[1]
    assert layouttitles.measure(a, m, 1.5, 2) is None


def arrange(monkeypatch, report, *, levels=(5, 1), change=None):
    monkeypatch.setattr(q, "licensed", lambda: True)
    needs = layoutdemand.Demand(5, {f"axes_{i}": v for i, v in enumerate(levels)})
    monkeypatch.setattr(layoutdemand, "measure", lambda *args: needs)
    p = _panel("local_script", titled())
    requests, spoiled = [], []
    original_draw = p.render

    def draw(patches):
        resp = original_draw(patches)
        m = resp["manifest"]
        if change in ("data", "during_spec") and any(p["prop"] == "position" for p in patches):
            field(m["elements"][1], "xlim")["value"] = [7, 0]
        if change == "late" and len(requests) == 2 and not spoiled:
            # 只有复核那一帧换了轴限；退回上一份重画时恢复正常
            spoiled.append(True)
            field(m["elements"][1], "xlim")["value"] = [7, 0]
        if change != "ignore":
            for patch in patches:
                if patch["prop"] == "labelpad":
                    item = next(e for e in m["elements"] if e["gid"] == patch["gid"])
                    item["auto_labelpad_pt"] = patch["value"]
        return resp

    p.render = draw

    if change == "during_spec":
        # 第一次只按拟用位置修规范。此时数据范围若已改变，不能把新范围
        # 作为随后的核对基准，即使后续标题间距的重画完全成功。
        monkeypatch.setattr(q, "_spec_fix", lambda panel, profile: q._render(panel, panel.patches))

    def solver(request):
        if change == "during_spec":
            assert not requests, "修规范时已改动轴限，不得继续按这张图的读数试排"
        requests.append(request)
        ops = [dict(op="figure.size", ref="f", w=160, h=100)]
        for item in request["axes"]:
            x, y, w, h = item["bbox"]
            if change == "late" and len(requests) == 2:
                h -= 0.01
            ops.append(
                dict(op="axes.position", ref="f", element_ref=item["ref"], x=x, y=y, w=w, h=h)
            )
        return {"ops": ops, **report}

    result = q.plan_figure(
        p,
        page={"w": 160, "h": 100},
        target="page",
        profile={},
        label_pt=8,
        solver=solver,
        fix_spec=change == "during_spec",
    )
    return requests, result


def test_measurements_add_only_lengths_to_the_request(monkeypatch):
    requests, result = arrange(monkeypatch, {"title_bounds": True})
    assert requests and result["labels"] == []
    for request in requests:
        for item in request["axes"]:
            assert item["left_title_mm"] == pytest.approx([17.6, 2, 8.6, 10])
        for forbidden in ("local_script", "axes_", "Report", "labelpad", "xlim", "xticklabels"):
            assert forbidden not in json.dumps(request)
    assert not {p["prop"] for p in result["panels"][0]["patches"]} & {
        "text",
        "pos_frac",
        "labelpad",
    }


@pytest.mark.parametrize("levels", [(5, 5), (5,), (), (3, 1), (5, 3)])
def test_no_title_hint_without_complete_differences_in_reading_needs(monkeypatch, levels):
    requests, _ = arrange(monkeypatch, {}, levels=levels)
    assert requests and all("left_title_mm" not in e for r in requests for e in r["axes"])


def require_padding(monkeypatch):
    real = layouttitles.measure

    def close(*args, **kwargs):
        info = real(*args, **kwargs)
        assert info
        return layouttitles.Titles(info.bounds, 160.9, 159.9)

    monkeypatch.setattr(layouttitles, "measure", close)


@pytest.mark.parametrize("signal", [None, False, True, 1, "yes"])
def test_older_or_unrecognized_components_cannot_trigger_a_padding_change(monkeypatch, signal):
    require_padding(monkeypatch)
    _, result = arrange(monkeypatch, {} if signal is None else {"title_bounds": signal})
    changes = [p for p in result["panels"][0]["patches"] if p["prop"] == "labelpad"]
    assert [p["gid"] for p in changes] == (
        ["axes_0.ylabel", "axes_1.ylabel"] if signal is True else []
    )


@pytest.mark.parametrize("change", ["data", "ignore", "during_spec"])
def test_remeasured_views_and_requested_gaps_must_survive(monkeypatch, change):
    if change != "data":
        require_padding(monkeypatch)
    with pytest.raises(q.QuickLayoutError, match="axis_view"):
        arrange(monkeypatch, {"title_bounds": True}, change=change)


def test_a_failed_recheck_keeps_the_candidate_whose_view_was_intact(monkeypatch):
    monkeypatch.setattr(q.quicklayoutfig, "ink_shifted", lambda *a, **k: True)
    requests, result = arrange(
        monkeypatch, {"title_bounds": True, "col_class": True}, change="late"
    )
    assert len(requests) == 2
    boxes = [e["bbox"] for e in requests[0]["axes"]]
    kept = [p["value"] for p in result["panels"][0]["patches"] if p["prop"] == "position"]
    assert [v[3] for v in kept] == pytest.approx([b[3] for b in boxes], abs=1e-4)
