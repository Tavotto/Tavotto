"""已有字母和等比轴的组图在同排、整行、重复点击时的边界。"""

from __future__ import annotations

from copy import deepcopy

import pytest

from tavotto.engine import layoutassembly, quicklayout as q
from test_quicklayout_assembly import drawn, element, packed
from test_quicklayout_flow import H, W
from test_quicklayout_frame import field
from test_quicklayout_script_labels import _panel


def group():
    m = drawn(titles=True)
    p = _panel("main", m)
    p.box = [2, 2, W, H]
    p.equal_aspect = True
    return p


@pytest.mark.parametrize(
    "height,needs,source,expected",
    [
        (180, {"main": 5, "guide": 1}, [85, 65], [85, 65]),
        (130, {"main": 4, "guide": 2}, [85, 65], [85, 65]),
        (129.99, {"main": 4, "guide": 2}, [85, 65], [85, 65]),
        (128, {"main": 4, "guide": 2}, [85, 65], [W, 128]),
        (180, {"main": 5, "guide": 1}, [85, 100], [W, 180]),
        (180, {"main": 5, "guide": 3}, [85, 65], [W, 180]),
        (180, {"main": 3, "guide": 1}, [85, 65], [W, 180]),
        (180, {"main": 2, "guide": 5}, [85, 65], [W, 180]),
        (180, {}, [85, 65], [W, 180]),
    ],
)
def test_only_a_verified_tall_main_keeps_its_script_aspect(height, needs, source, expected):
    p = group()
    p.size_mm = [W, height]
    fig = element(p.manifest, "figure")
    for original in (None, [85, 0], [85, float("inf")]):
        fig["editable"] = [dict(prop="size_mm", value_original=original)]
        assert q._compound_reference(p, source, needs) == [W, height]
    fig["editable"] = [dict(prop="size_mm", value_original=source)]
    assert q._compound_reference(p, source, needs) == expected


def test_numbered_grid_identity_includes_data_and_title_bindings_but_not_free_edges():
    view = layoutassembly.numbered_view(drawn(titles=True))
    assert view and layoutassembly.numbered_view(packed(titles=True)) == view
    assert layoutassembly.numbered_view(drawn()) is None
    m = drawn(titles=True)
    element(m, "axes_1")["layout_shared_scale"] = True
    assert layoutassembly.numbered_view(m) is None
    m = drawn(titles=True)
    field(element(m, "axes_2"), "aspect")["value"] = "auto"
    assert layoutassembly.numbered_view(m) is None
    m = drawn(titles=True)
    element(m, "axes_0.title_left")["gid"] = "axes_0.texts_0"
    assert layoutassembly.numbered_view(m) is None


def tidy(p, *, full=False, automatic=True):
    return q._tidy_insides(
        [p],
        [],
        {"main": {}},
        tw=W + 4 - 2 * q.FRAME_PAD_MM if full else W + 75,
        gap_mm=3,
        padding=2,
        profile={},
        label_pt=8,
        page_h=None,
        solver=None,
        bind=None,
        clearance={},
        automatic=automatic,
    )


@pytest.mark.parametrize("full,automatic", [(False, False), (True, True), (False, True)])
def test_partial_width_recovers_inset_once_only_in_fully_automatic_layout(
    monkeypatch, full, automatic
):
    p = group()
    original = q._frame_mm(p)
    seen = []
    monkeypatch.setattr(q, "_layout_inside", lambda *_, frame: seen.append(frame))
    monkeypatch.setattr(q, "check", lambda *_, **kw: [])
    assert tidy(p, full=full, automatic=automatic)
    assert original != [q.FRAME_PAD_MM] * 4
    assert seen == [[q.FRAME_PAD_MM] * 4 if automatic and not full else original]


@pytest.mark.parametrize(
    "change",
    ["none", "shared", "limits", "aspect", "scale", "title", "number", "data", "outside"],
)
def test_partial_width_keeps_edits_only_after_rechecking_the_user_figure_and_page(
    monkeypatch, change
):
    p = group()
    old = deepcopy(p.manifest)
    seen = []
    real_render = p.render

    def render(patches):
        seen.append(list(patches))
        return real_render(patches)

    def arrange(panel, *_, frame):
        assert frame == [q.FRAME_PAD_MM] * 4
        panel.patches = [dict(gid="axes_0", prop="position", value=[0.1, 0.1, 0.2, 0.2])]
        q._render(panel, panel.patches)
        m = panel.manifest
        if change == "shared":
            element(m, "axes_1")["layout_shared_scale"] = True
        if change == "limits":
            field(element(m, "axes_0"), "ylim")["value"][0] += 0.1
        if change == "aspect":
            field(element(m, "axes_0"), "aspect")["value"] = "equal"
        if change == "scale":
            field(element(m, "axes_1"), "yscale")["value"] = "linear"
        if change == "title":
            field(element(m, "axes_0.title_left"), "text")["value"] = "(a) Changed"
        if change == "number":
            for i in range(6):
                t = element(m, f"axes_{i}.title_left")
                field(t, "text")["value"] = f"({chr(98 + i)}) Signal"
        if change == "data":
            element(m, "axes_2.data")["data_fingerprint"]["parts"]["x"]["sha256"] = "changed"

    p.render = render
    monkeypatch.setattr(q, "_layout_inside", arrange)
    monkeypatch.setattr(
        q,
        "check",
        lambda *_, **kw: [{"metric": "outside", "mm": 5}] if change == "outside" else [],
    )
    assert tidy(p) is (change == "none")
    if change == "none":
        assert len(seen) == 1 and p.patches == seen[0]
    else:
        assert len(seen) == 2 and p.patches == seen[-1] == []
        assert p.manifest == old


def transpose(refs, grid):
    # 短图接在右沿时满幅上稿横跨两栏，短图只能与下稿最右列的上沿、下沿齐边。
    for t in refs.values():
        x, y, w, h = t.box
        t.box = [y, x, h, w]
    grid["rows"], grid["cols"] = grid["cols"], grid["rows"]
    grid["row_ratios"], grid["col_ratios"] = grid["col_ratios"], grid["row_ratios"]
    for table in ("cells", "spans"):
        for xy in grid[table].values():
            xy.reverse()


def stepped(portion=0.2):
    # 100 × 100 mm 纸内框。右列上下贴齐，右下空角不算一格新稿件。
    from types import SimpleNamespace

    start = 101.5 - 100 * portion
    refs = {
        "a": SimpleNamespace(box=[0, 0, 49.5, 101], gid_of={"a": "a", "b": "b"}),
        "b": SimpleNamespace(box=[51.5, 0, 49.5, start - 2], gid_of={"d": "d", "e": "e"}),
        "c": SimpleNamespace(box=[51.5, start, 23, 101 - start], gid_of={"z": "z"}),
    }
    grid = dict(
        rows=2,
        cols=3,
        cells={"a": [0, 0], "b": [0, 1], "c": [1, 1]},
        spans={"a": [2, 1], "b": [1, 2]},
        row_ratios=[1 - portion, portion],
        col_ratios=[0.5, 0.25, 0.25],
    )
    return refs, grid


@pytest.mark.parametrize(
    "issue",
    ["none", "no_capability", "excess", "missing", "shift", "swap", "overlap", "large", "wrong"],
)
@pytest.mark.parametrize("side", [False, True])
def test_one_small_edge_slot_requires_explicit_support_and_measured_tracks(issue, side):
    refs, grid = stepped(0.201 if issue == "excess" else 0.2)
    if issue == "missing":
        grid["spans"].pop("b")
    if issue == "shift":
        refs["c"].box[0] += 0.1
    if issue == "swap":
        refs["c"].box[0] += 25
        grid["cells"]["c"] = [1, 2]
    if issue == "overlap":
        refs["b"].box[3] += 4
    if issue == "large":
        refs["b"].gid_of = {str(i): i for i in range(11)}
    if issue == "wrong":
        refs["a"].gid_of = {"one": "only"}
    if side:
        transpose(refs, grid)
    assert not layoutassembly.grid_ok(grid, refs, [], 3, 0.5, 8)
    assert layoutassembly.grid_ok(grid, refs, [], 3, 0.5, 8, corner=issue != "no_capability") is (
        issue == "none"
    )


@pytest.mark.parametrize(
    "issue", ["none", "main", "guide", "side", "start", "wrong_row", "not_small", "too_big"]
)
@pytest.mark.parametrize("side", [False, True])
def test_fit_uses_only_the_nearest_edge_but_compares_all_areas(monkeypatch, issue, side):
    from types import SimpleNamespace

    def chart(gid, x, y, w, h):
        return SimpleNamespace(gid=gid, plot=[x, y, x + w, y + h])

    refs, grid = stepped()
    # 左组即便不接触短图，主次与同档大小的约束仍然生效。
    left = [chart("ax", 0.5, 0.5, 49.5, 47), chart("ax2", 0.5, 51.5, 49.5, 49)]
    above = [
        chart("bx", 0.5, 0.5, 22, 40),
        chart("bx1", 0.5, 42, 22, 37),
        chart("bx2", 24, 42, 25, 37),
    ]
    guide = [chart("cx", 0.5, 0.5, 22, 18.5)]
    if issue == "wrong_row":
        above[1] = chart("bx1", 0.5, 42, 23, 37)
    if issue == "side":
        guide[0] = chart("cx", 0.5, 0.5, 21, 18.5)
    if issue == "start":
        refs["c"].box[0] += 0.5
    if issue == "too_big":
        above[1] = chart("bx1", 0.5, 42, 22, 20)
    if issue == "main":
        left[0] = chart("ax", 0.5, 0.5, 10, 40)
    levels = [
        {"ax": 4, "ax2": 1 if issue == "guide" else 5},
        {"bx": 5, "bx1": 5, "bx2": 4},
        {"cx": 3 if issue == "not_small" else 1},
    ]
    if side:
        transpose(refs, grid)
        for m in left + above + guide:
            x, y, r, b = m.plot
            m.plot = [y, x, b, r]
    sources = {}
    for (name, p), axes, needs in zip(refs.items(), (left, above, guide), levels, strict=True):
        p.manifest = SimpleNamespace(mains=axes, size=p.box[2:])
        sources[name] = SimpleNamespace(needs=needs)
    req = [dict(ref=k, assembly=dict(numbered=False, axes=[{"margin_mm": [2] * 4}])) for k in refs]
    monkeypatch.setattr(layoutassembly.layoutframe, "independent_axes", lambda m: m)
    monkeypatch.setattr(layoutassembly, "checked", lambda *_, **kw: True)
    assert layoutassembly.filled(req, refs, sources, grid, 1.5, 0.5, 4) is (issue == "none")


def stacked(portion=1 / 6):
    from types import SimpleNamespace

    start = 101.5 - 100 * portion
    refs = {
        "a": SimpleNamespace(box=[0, 0, 101, 42.5], gid_of={"a": "a", "b": "b"}),
        "b": SimpleNamespace(box=[0, 44.5, 101, start - 46.5], gid_of={"d": "d", "e": "e"}),
        "c": SimpleNamespace(box=[0, start, 49.5, 101 - start], gid_of={"z": "z"}),
    }
    grid = dict(
        rows=3,
        cols=2,
        cells={"a": [0, 0], "b": [1, 0], "c": [2, 0]},
        spans={"a": [1, 2], "b": [1, 2]},
        row_ratios=[0.43, 0.57 - portion, portion],
        col_ratios=[0.5, 0.5],
        per_row=[1, 1, 1],
    )
    return refs, grid


@pytest.mark.parametrize(
    "issue", ["none", "no_capability", "excess", "width", "floating", "left", "wrong", "order"]
)
def test_only_the_last_short_row_is_allowed_on_narrow_pages(issue):
    refs, grid = stacked(0.167 if issue == "excess" else 1 / 6)
    if issue == "width":
        refs["a"].box[2] -= 1
    if issue == "floating":
        refs["c"].box[1] += 1
    if issue == "left":
        refs["c"].box[0] = 51.5
        grid["cells"]["c"][1] = 1
    if issue == "wrong":
        refs["a"].gid_of = {"a": "a"}
    if issue == "order":
        grid["per_row"] = [2, 1, 0]
    assert layoutassembly.grid_ok(grid, refs, [], 3, 0.5, 8, corner=issue != "no_capability") is (
        issue == "none"
    )
