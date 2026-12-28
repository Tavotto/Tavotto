"""排版只借用默认轴标题间距。能否接受以工作进程重画后的实测值为准。"""

from __future__ import annotations

from copy import deepcopy

import pytest

from tavotto.engine import layoutframe as frame, quicklayout as q
from test_quicklayout_frame import LABEL, PAD, field, panel, position, sheet


def label(axis="y", *, i=0, value=4.0, box=None):
    return {
        "gid": f"axes_{i}.{axis}label",
        "role": "axis_label",
        "auto_labelpad_pt": value,
        "bbox": box if box is not None else [-0.01, 0.18, 0.03, 0.38],
    }


def padding(m, patches=(), *, horizontal=True, vertical=False):
    return frame.label_padding(m, list(patches), horizontal=horizontal, vertical=vertical)


@pytest.mark.parametrize("value", [None, 0, True, "4", 3.99999, 4.00001, 5, 1.5])
def test_keep_all_custom_padding_and_unknown_positions_in_the_group(value):
    m = sheet(pair=True)
    m["elements"].extend([label(), label(i=1, value=value), label("x")])
    assert padding(m) is None
    assert padding(m, vertical=True).labels == ("axes_0.xlabel",)


@pytest.mark.parametrize("prop", ["pos_frac", "labelpad"])
def test_no_change_to_a_manual_override_even_when_the_value_is_default(prop):
    m = sheet(pair=True)
    m["elements"].extend([label(), label(i=1)])
    manual = [{"gid": "axes_0.ylabel", "prop": prop, "value": 4.0}]
    assert not padding(m, manual)
    assert padding(m, [{"gid": "axes_0.ylabel", "prop": "color", "value": "red"}])


@pytest.mark.parametrize("condition", ["colorbar", "locked", "incomplete", "3d", "unknown_limits"])
def test_do_not_budget_incomplete_or_dependent_axes(condition):
    m = sheet(bar="vertical" if condition == "colorbar" else None)
    ax = m["elements"][1]
    if condition == "locked":
        ax["position_locked"] = True
    elif condition == "incomplete":
        ax.pop("resizable")
    elif condition == "3d":
        ax["role"] = "axes3d"
    elif condition == "unknown_limits":
        field(ax, "xlim")["value"] = [1, 1]
    m["elements"].append(label())
    assert not padding(m, vertical=True)


def test_tighten_only_the_needed_direction_and_match_the_rendered_view():
    m = sheet(pair=True)
    m["elements"].extend([label(i=i, axis=axis) for i in (0, 1) for axis in "xy"])
    trial = padding(m)
    old = [{"gid": "figure", "prop": "size_mm", "value": [100, 60]}]
    new = trial.apply(old)
    assert new == [
        *old,
        {"gid": "axes_0.ylabel", "prop": "labelpad", "value": 1.5},
        {"gid": "axes_1.ylabel", "prop": "labelpad", "value": 1.5},
    ]
    assert len(old) == 1
    assert not trial.matches(m)
    m["elements"][-1]["auto_labelpad_pt"] = 1.5
    assert not trial.matches(m)
    m["elements"][-3]["auto_labelpad_pt"] = 1.5
    assert trial.matches(m)
    # 移动之后即使范围、方向自身合法，也不能跟原数据视图不同。
    field(m["elements"][1], "xlim")["value"] = [0, 8]
    field(m["elements"][1], "invert_x")["value"] = False
    assert not trial.matches(m)


def tight():
    p = panel(ink=[-0.01, 0.0, 1.0, 1.0])
    p.manifest["elements"].append(label())
    p.manifest["elements"].append(label("x", box=[0.2, 0.95, 0.4, 0.05]))
    return p


def motion(p):
    return frame.compact_motion(
        p.manifest, p.patches, q._frame_margins(p), LABEL, PAD, q.BOX_STABLE_MM
    )


def test_only_the_binding_title_at_the_measured_edge_can_pay_for_a_move():
    p = tight()
    assert not frame.propose(p.manifest, q._frame_margins(p), LABEL, PAD)
    move, trial = motion(p)
    assert move and trial.labels == ("axes_0.ylabel",)
    assert move.boxes["axes_0"][2] - move.boxes["axes_0"][0] >= 0.90 * 72
    # 真正伸出图框的是别的文字。不能仅凭存在一个纵轴标题就预支它的空间。
    p.manifest["elements"][-2]["bbox"][0] = 0.0
    assert motion(p) == (None, None)


def mock_worker(p, fail=None):
    original = deepcopy(p.manifest)
    frames = []

    def draw(patches):
        m = deepcopy(original)
        hit = False
        for patch in patches:
            if patch["prop"] == "position":
                position(m, patch["gid"], patch["value"])
            if patch["prop"] == "labelpad":
                hit = True
                if fail != "ignored":
                    e = next(e for e in m["elements"] if e.get("gid") == patch["gid"])
                    e["auto_labelpad_pt"] = patch["value"]
        response = {"manifest": m}
        if hit:
            m["elements"][0]["ink_bbox"] = [0.06, 0.01, 0.99, 0.98]
            if fail == "ink":
                m["elements"][0]["ink_bbox"][0] = 0.0
            elif fail == "scale":
                field(m["elements"][1], "yscale")["value"] = "linear"
            elif fail == "warn":
                response["warnings"] = ["position not set"]
            elif fail == "position":
                m["elements"][1]["bbox"][0] += 0.03
        frames.append(response)
        return response

    p.render = draw
    return frames


def test_compact_frame_is_opt_in_and_costs_only_one_extra_render(monkeypatch):
    p = tight()
    frames = mock_worker(p)
    monkeypatch.setattr(q, "_clashes", lambda _: {})
    assert q._fit_frame(p, {}, 8)
    assert not frames
    assert q._fit_frame(p, {}, 8, compact=True)
    assert len(frames) == 1 and frames[-1]["manifest"] is p.manifest
    assert {p["prop"] for p in p.patches} == {"size_mm", "position", "labelpad"}
    assert q._fit_frame(p, {}, 8, compact=True)
    assert len(frames) == 1


@pytest.mark.parametrize("fail", ["ink", "ignored", "warn", "scale", "position", "collision"])
def test_failed_compaction_restores_the_worker_and_the_original_patch_list(fail, monkeypatch):
    p = tight()
    frames = mock_worker(p, fail)
    before = deepcopy(p.manifest)

    def clashes(m):
        if fail == "collision" and m["elements"][-2].get("auto_labelpad_pt") == 1.5:
            return {("axes_0.ylabel", "axes_0.xticklabels_0"): 10.0}
        return {}

    monkeypatch.setattr(q, "_clashes", clashes)
    assert q._fit_frame(p, {}, 8, compact=True) is (fail != "warn")
    assert p.patches == p.base
    assert len(frames) == 2 and p.manifest == before and p.manifest is frames[-1]["manifest"]
    assert (p.frame_miss is None) is (fail == "warn")
    q._fit_frame(p, {}, 8, compact=True)
    assert len(frames) == (4 if fail == "warn" else 2)


def test_frame_rollback_failure_is_never_swallowed(monkeypatch):
    p = tight()
    mock_worker(p, "ignored")
    draw = p.render

    def unable_to_restore(patches):
        if patches == p.base:
            raise q.QuickLayoutError("render_failed", "restore")
        return draw(patches)

    p.render = unable_to_restore
    monkeypatch.setattr(q, "_clashes", lambda _: {})
    with pytest.raises(q.QuickLayoutError, match="restore"):
        q._fit_frame(p, {}, 8, compact=True)


def adjacent():
    locked, line = tight(), tight()
    line.key = "line"
    line.box[0] += 102.0
    line.equal_aspect = False
    field(line.manifest["elements"][1], "aspect")["value"] = "auto"
    mark = {"ref": locked.key, "x": locked.box[0] + PAD, "y": locked.box[1] + PAD}
    return locked, line, mark


def recover(locked, line, mark):
    panels = [locked, line]
    q._match_row_labels(panels, {p.key: p for p in panels}, [mark], 8, {p.key: {} for p in panels})


def test_measure_a_tight_row_once_before_allocating_the_next_column_widths(monkeypatch):
    locked, line, mark = adjacent()
    frames = mock_worker(line)
    monkeypatch.setattr(q, "_clashes", lambda _: {})
    recover(locked, line, mark)
    assert locked.patches == locked.base
    assert line.patches == [
        *line.base,
        {"gid": "axes_0.ylabel", "prop": "labelpad", "value": 1.5},
    ]
    assert q._frame_margins(line)[0] == pytest.approx(6.0)
    recover(locked, line, mark)
    assert len(frames) == 1


@pytest.mark.parametrize(
    "condition",
    [
        "other_row",
        "unequal_height",
        "manual_mark",
        "room",
        "no_chance",
        "not_locked",
        "custom_label",
        "no_overflow",
        "both_locked",
        "two_maps",
    ],
)
def test_leave_an_unrelated_or_unhelpful_neighbor_alone(condition, monkeypatch):
    locked, line, mark = adjacent()
    if condition == "other_row":
        line.box[1] += 64
    elif condition == "unequal_height":
        line.box[3] = line.size_mm[1] = line.manifest["size_mm"][1] = 58
    elif condition == "manual_mark":
        mark["x"] += 3
    elif condition == "room":
        locked.manifest["elements"][0]["ink_bbox"] = [-0.001, 0.1, 0.92, 0.93]
    elif condition == "no_chance":
        locked.manifest["elements"][0]["ink_bbox"][0] = -0.2
    elif condition == "not_locked":
        locked.equal_aspect = False
    elif condition == "custom_label":
        line.manifest["elements"][-2]["auto_labelpad_pt"] = 3.5
    elif condition == "no_overflow":
        line.manifest["elements"][0]["ink_bbox"][0] = 0.02
    elif condition == "both_locked":
        line.equal_aspect = True
    elif condition == "two_maps":
        locked.manifest = sheet(pair=True, ink=[-0.01, 0.0, 1.0, 1.0])
    monkeypatch.setattr(q, "_clashes", lambda _: {})
    recover(locked, line, mark)
    assert line.patches == line.base


@pytest.mark.parametrize("fail", ["scale", "ignored", "warn", "too_little"])
def test_reject_missing_or_insufficient_space_after_rendering_the_neighbor(fail, monkeypatch):
    locked, line, mark = adjacent()
    frames = mock_worker(line, fail)
    render = line.render

    def adjust(patches):
        response = render(patches)
        if fail == "too_little" and patches != line.base:
            response["manifest"]["elements"][0]["ink_bbox"][0] = -0.007
        return response

    line.render = adjust
    monkeypatch.setattr(q, "_clashes", lambda _: {})
    recover(locked, line, mark)
    assert len(frames) == 2
    assert line.manifest is frames[-1]["manifest"]
    assert line.patches == line.base
    assert q._frame_margins(line)[0] == pytest.approx(-1.0)
