"""MATLAB 来源经统一图表文档打开：逐图元核对、拒绝原因、项目副本与存图替身。

固定样本是 MATLAB R2025a（Windows；``*_horizontal``、``image_*`` 与 ``*_mac`` 在 Mac 上）跑开发脚本
得到的提取结果与导出页图元。位图要逐像素比，所以 ``image_*`` 另存来源导出的 PDF。
"""

import copy
import json
import math
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from tavotto import chartbundle, chartdoc, chartdoc_matlab as cm, chartjob, chartrender
from tavotto.engine import chartcontours, chartmodel, chartprofile
from tavotto.mchart import Refusal, build, edges, fit, key, layers, paint
from test_chart_fallback_fonts import fonts_in

_FIXTURES = Path(__file__).parent / "fixtures" / "matlab_chart"
_NAMES = sorted(p.stem for p in _FIXTURES.glob("*.json"))


def _load(name):
    case = json.loads((_FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    source = _FIXTURES / f"{name}.pdf"
    return case["facts"], case["page"] if "page" in case else paint.read(source)


@pytest.fixture(scope="module")
def engine():
    with chartjob.project() as folder:
        return chartrender.engine_identity(folder)


@pytest.mark.parametrize("name", _NAMES)
def test_opens_and_claims_every_primitive(name, engine):
    facts, page = _load(name)
    opened = cm.from_page(facts, page, engine)
    assert opened["chart"]["model"]
    expected = {
        "own_background": [{"code": "matlab_background_white"}],
        "two_y_axes": [{"code": "matlab_edge_marks_shown"}],
        "two_y_axes_bar_line": [{"code": "matlab_edge_marks_shown"}],
        "two_y_axes_box": [{"code": "matlab_edge_marks_shown"}],
        "chinese": [{"code": "chart_font_unavailable", "params": {"family": "SimSun"}}],
    }.get(name, [])
    if fonts := page.get("substituted"):  # 希腊字母与符号换了字体，另有用例核每款一次
        expected = [dict(code="chart_font_unavailable", params={"family": font}) for font in fonts]
    assert opened["notices"] == expected


def _bars(facts):
    return [m for m in facts["marks"] if m["kind"] == "bars"]


def _raise_a_bar(facts):
    _bars(facts)[0]["top"][1] += 0.05


def _recolour_bars(facts):
    _bars(facts)[0]["face"] = "#1171D0FF"


def _widen_limits(facts):
    facts["panels"][0]["y"]["limits"][1] += 0.2


@pytest.mark.parametrize("damage", [_raise_a_bar, _recolour_bars, _widen_limits])
def test_refuses_a_document_that_differs_from_the_source_page(damage, engine):
    facts, page = _load("bars")
    damage(facts)
    with pytest.raises(Refusal) as refused:
        cm.from_page(facts, page, engine)
    assert refused.value.reason_code == "matlab_picture_mismatch"


def test_refuses_transparent_lines():
    facts, page = _load("lines_dashed")
    pen = next(m["line"] for m in facts["marks"] if m.get("line"))
    ink = [int(pen["color"][i : i + 2], 16) for i in (1, 3, 5)]
    page = copy.deepcopy(page)
    page["fills"].append({"color": [*ink, 128], "box": [200, 200, 300, 260]})
    with pytest.raises(Refusal) as refused:
        build.build(facts, page)
    assert refused.value.params == {"what": "line_transparency"}


@pytest.mark.parametrize(
    ("unsupported", "code"),
    [
        ({"what": "errorbars", "detail": ""}, "matlab_not_supported"),
        ([{"what": "extractor error", "detail": "no such property"}], "matlab_unreadable"),
    ],
)
def test_extractor_findings_become_refusals(unsupported, code):
    facts, page = _load("bars")
    facts["unsupported"] = unsupported
    with pytest.raises(Refusal) as refused:
        build.build(facts, page)
    assert refused.value.reason_code == code


def _text(value, x, y, size=10.0):
    return {
        "text": value,
        "size": size,
        "angle": 0,
        "origin": (x, y),
        "box": (x, y - 8, x + 8, y),
        "color": (0, 0, 0, 255),
        "z": 0,
    }


def test_labels_on_nearly_equal_baselines_stay_apart():
    found = paint._phrases([_text("丙", 100, 200.06), _text("乙", 180, 199.94)])
    assert [item["key"] for item in found] == ["丙", "乙"]


def test_project_copy_is_capped(tmp_path, monkeypatch):
    source = tmp_path / "project"
    source.mkdir()
    (source / "data.csv").write_text("1,2\n", encoding="utf-8")
    monkeypatch.setattr(cm, "_COPY_LIMIT_BYTES", 3)
    with pytest.raises(Refusal) as refused:
        cm._copy_project(source, tmp_path / "copy")
    assert refused.value.reason_code == "matlab_project_too_large"


def test_without_matlab_the_script_is_not_run(tmp_path, monkeypatch):
    monkeypatch.delenv("TAVOTTO_MATLAB", raising=False)
    monkeypatch.setattr(cm.shutil, "which", lambda _: None)
    script = tmp_path / "plot.m"
    script.write_text("plot(1:3)\n", encoding="utf-8")
    with pytest.raises(Refusal) as refused:
        cm.run(script, tmp_path / "work")
    assert refused.value.reason_code == "matlab_not_found"


def test_save_calls_are_shadowed():
    """脚本的存图调用要有同名替身，且只记名字。"""
    shims = Path(cm.__file__).parent / "resources" / "mchart" / "shims"
    names = {p.stem for p in shims.glob("*.m")} - {"matlab_chart_note", "close"}
    assert {"saveas", "print", "exportgraphics", "savefig", "imwrite", "exportapp"} <= names
    for name in names:
        assert f"matlab_chart_note('{name}', varargin{{:}})" in (shims / f"{name}.m").read_text(
            encoding="utf-8"
        )


def _box(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]


def _page(*inks):
    """``(颜色, 点列, 笔宽或 None)``，按给出的次序画。"""
    page = {"strokes": [], "fills": []}
    for z, (color, points, width) in enumerate(inks):
        ink = {"color": (*color, 255), "points": points, "z": z}
        page["fills" if width is None else "strokes"].append(
            ink if width is None else dict(ink, width=width)
        )
    return page


@pytest.mark.parametrize("width", [0.5, 2.0])
def test_paint_order_is_compared_both_ways(width):
    bar = ((200, 0, 0), _box(20, 20, 60, 80), None)
    line = ((0, 0, 200), [(0, 50), (100, 50)], width)
    over, under = _page(bar, line), _page(line, bar)
    assert layers.differences(over, over) == []
    assert layers.differences(over, under)
    assert layers.differences(under, over)


def test_a_reordered_source_page_is_refused(engine):
    facts, page = _load("line_over_bars")
    page = copy.deepcopy(page)
    top = min(i["z"] for i in page["fills"]) + 0.25  # 把曲线压到柱下面
    for stroke in page["strokes"]:
        if stroke["width"] > 1:
            stroke["z"] = top
    with pytest.raises(Refusal) as refused:
        cm.from_page(facts, page, engine)
    codes = {d["code"] for d in refused.value.params["differences"]}
    assert codes == {"layer_mismatch"}


def test_text_hidden_under_a_later_fill_is_noticed():
    label = dict(_text("a", 10, 20), z=1)
    lid = {"color": (255, 255, 255, 255), "points": _box(0, 0, 40, 40)}
    assert layers.covered(label, [dict(lid, z=2)])
    assert not layers.covered(label, [dict(lid, z=0)])


def test_clip_box_cuts_geometry():
    box = (0, 0, 10, 10)
    assert layers.clip_line([(-5, 5), (15, 5)], box) == [[(0, 5), (10, 5)]]
    assert len(layers.clip_line([(5, 5), (5, 20), (8, 20), (8, 5)], box)) == 2
    area = layers.clip_area(_box(-5, -5, 5, 5), box)
    assert {p[0] for p in area} == {0, 5} and {p[1] for p in area} == {0, 5}


def test_translucent_strokes_are_read_as_the_bars_a_source_draws():
    stroke = {"color": (0, 0, 0, 38), "width": 0.5, "dash": [2.0, 1.0], "z": 3}
    pens, areas = paint._translucent_as_areas([dict(stroke, points=[(0, 5), (7, 5)])], [])
    assert pens == []
    assert [a["box"] for a in areas] == [(0, 4.75, 2, 5.25), (3, 4.75, 5, 5.25), (6, 4.75, 7, 5.25)]


@pytest.mark.parametrize("name", ["grid_bars", "grid_dashed"])
def test_a_missing_grid_is_noticed(name, engine):
    facts, page = _load(name)
    facts["panels"][0]["x"]["grid"] = None
    with pytest.raises(Refusal) as refused:
        cm.from_page(facts, page, engine)
    assert refused.value.reason_code == "matlab_picture_mismatch"


def test_a_stroke_cut_in_half_at_the_frame_is_noticed():
    """中心线在框线上的 3 pt 描边：来源画全宽，我们按框裁掉外侧一半。"""
    line = ((0, 0, 200), [(0, 10), (100, 10)], 3.0)
    whole, cut = _page(line), _page(line)
    cut["strokes"][0]["clip"] = (0, 10, 100, 90)
    assert layers.differences(whole, whole) == []
    assert layers.differences(whole, cut)


def test_a_thin_stroke_buried_under_a_wider_one_is_not_a_difference():
    def pen(width, y=10.0):
        return {"color": (0, 0, 0, 255), "width": width, "dash": [], "points": [(0, y), (90, y)]}

    assert paint._uncovered([pen(3.0), pen(0.5)], [pen(3.0)]) == []
    assert paint._uncovered([pen(3.0), pen(0.5, 14.0)], [pen(3.0)])


@pytest.mark.parametrize("alpha", [38, 128])
def test_a_translucent_block_keeps_its_place_in_the_stack(alpha):
    """长网格线穿过一条细线：两边只差先后，取样须落在交叉处。"""
    veil = ((33, 33, 33), _box(0, 49.75, 400, 50.25), None)
    line = ((0, 0, 200), [(201.3, 0), (201.3, 100)], 0.5)
    under, over = _page(veil, line), _page(line, veil)
    for page in (under, over):
        for fill in page["fills"]:
            fill["color"] = (33, 33, 33, alpha)
            fill["box"] = (0, 49.75, 400, 50.25)
    assert layers.differences(under, under) == []
    assert layers.differences(under, over)
    assert layers.differences(over, under)


def test_overlapping_translucent_blocks_of_one_ink_count_once():
    one = _page(((0, 0, 0), _box(0, 0, 10, 10), None))
    one["fills"][0]["color"] = (0, 0, 0, 38)
    two = {"strokes": [], "fills": [one["fills"][0], dict(one["fills"][0], z=1)]}
    assert layers._Page(two).seen(5, 5) == layers._Page(one).seen(5, 5)


@pytest.mark.parametrize("name", ["grid_bars", "grid_dashed"])
def test_a_grid_drawn_over_the_data_is_refused(name, engine):
    facts, page = _load(name)
    page = copy.deepcopy(page)
    top = max(i["z"] for i in [*page["strokes"], *page["fills"]]) + 1
    for fill in page["fills"]:
        if fill["color"][3] < 255:
            fill["z"] = top
    with pytest.raises(Refusal) as refused:
        cm.from_page(facts, page, engine)
    assert {d["code"] for d in refused.value.params["differences"]} == {"layer_mismatch"}


def test_reference_lines_and_gaps_open_as_ordinary_series(engine):
    facts, page = _load("ref_lines")
    model = cm.from_page(facts, page, engine)["chart"]["model"]
    assert sum(sr["kind"] == "line" for sr in model["series"]) == 4  # 数据线与三条参考线
    facts, page = _load("nan_dashes_cut")
    model = cm.from_page(facts, page, engine)["chart"]["model"]
    assert [sr.get("missing_rows") for sr in model["series"]] == ["break"]
    assert model["axes"][0]["line_frame"]["trim_to_limits"] is True


def test_an_unexpected_error_becomes_a_refusal(monkeypatch, tmp_path, caplog):
    def broken(*args):
        raise TypeError("deliberate")

    monkeypatch.setattr(cm, "_from_run", broken)
    with pytest.raises(Refusal) as refused:
        cm.from_run(tmp_path, {})
    assert refused.value.reason_code == "matlab_internal_error"
    assert isinstance(refused.value.__cause__, TypeError)
    assert "Traceback" in caplog.text


@pytest.mark.parametrize(
    ("name", "starts"),
    [
        ("bars_stacked", [None, [2, 4, 3], [5, 5, 5]]),
        ("bars_stacked_horizontal", [None, [2, 4, 3], [5, 5, 5]]),
        ("bars_stacked_signed", [None, [0, 0, 3], [2, 1, 0]]),  # 正负各自往外叠
    ],
)
def test_each_stacked_layer_starts_where_the_ones_below_end(name, starts, engine):
    facts, page = _load(name)
    model = cm.from_page(facts, page, engine)["chart"]["model"]
    columns = model["dataset"]["columns"]
    found = [
        columns[s["baseline_column"]] if "baseline_column" in s else None for s in model["series"]
    ]
    assert found == starts


@pytest.mark.parametrize(
    ("name", "side"),
    [("image_scale_below", "bottom"), ("image_scale_above", "top"), ("image_scale_left", "left")],
)
def test_a_colour_bar_on_any_outer_side_labels_that_side(engine, name, side):
    facts, page = _load(name)
    (image,) = cm.from_page(facts, page, engine)["chart"]["model"]["series"]
    edges = image["image_spec"]["colorbar_style"]["edges"]
    assert set(edges) == ({"left", "right"} if side == "left" else {"top", "bottom"})
    assert [name for name, edge in edges.items() if edge["labels"]] == [side]


def test_a_horizontal_colour_strip_with_a_gap_is_not_taken_for_a_whole_one():
    def band(left, right, z):
        return dict(box=(left, 0, right, 10), color=[z, 0, 0, 255], z=z)

    whole = (0, 0, 30, 10)
    bands = [band(0, 10, 1), band(10, 20, 2), band(20, 30, 3)]
    assert paint._tiled(bands, whole, 0) == bands
    assert paint._tiled(bands, whole, 1) is None
    assert paint._tiled([bands[0], bands[2]], whole, 0) is None


@pytest.mark.parametrize("name", ["contour_dashed", "contour_filled_dashed"])
def test_dashed_contours_keep_the_measured_dashes(engine, name):
    facts, page = _load(name)
    (image,) = cm.from_page(facts, page, engine)["chart"]["model"]["series"]
    line = image["image_spec"]["contours"]["line"]
    dash = facts["marks"][0]["line"]["dash"]
    assert line["linestyle"] == "--"
    assert line["dash_stroke"]["patterns"]["--"] == [v / line["width"] for v in dash]


def test_a_bar_with_its_own_colour_keeps_it(engine):
    facts, page = _load("bars_one_recoloured")
    made = cm.from_page(facts, page, engine)
    own = [o for o in made["overrides"] if ".bar_" in o["gid"]]
    assert [(o["gid"], o["prop"]) for o in own] == [("axes_0.barseries_1.bar_1", "facecolor")]
    assert own[0]["value"].lower() == "#b33333"


def test_layout_titles_remember_which_title_they_are(engine):
    facts, page = _load("layout_titles")
    assert sorted(cm.from_page(facts, page, engine)["sources"]["texts"].values()) == [
        "tiledlayout.Title",
        "tiledlayout.XLabel",
    ]


def test_a_subtitle_is_a_second_title_with_its_own_size(engine):
    facts, page = _load("subtitle_own_sizes")
    opened = cm.from_page(facts, page, engine)
    main, below = opened["chart"]["model"]["texts"]
    assert (main["text"], below["text"]) == ("Main", "R$^{2}$ = 0.9")
    assert main["fontsize"] > below["fontsize"]
    assert opened["sources"]["texts"] == {below["id"]: "Subtitle"}


def test_two_y_axes_open_as_a_right_axis_sharing_x(engine):
    opened = cm.from_page(*_load("two_y_axes"), engine)
    model = opened["chart"]["model"]
    left, right = model["axes"]
    assert right["right_y_of"] == left["id"] and right["xlim"] == left["xlim"]
    assert (left["ylabel"], right["ylabel"]) == ("Left (V)", "Right (A)")
    assert left["ylim"] != right["ylim"] and not right["xlabel"]
    assert [s["axes"] for s in model["series"]] == [left["id"], right["id"]]
    assert opened["sources"]["sides"] == ["left", "right"]


def test_one_legend_lists_the_series_of_both_y_axes(engine):
    chart = cm.from_page(*_load("two_y_axes_legend"), engine)["chart"]
    model, (legend,) = chart["model"], chart["binding"]["legend"]
    assert legend["axes"] == model["axes"][1]["id"]  # 右侧后画，图例盖在两侧数据上
    assert [e["series"] for e in legend["entries"]] == [s["id"] for s in model["series"]]


def _box_parts(model):
    found = {}
    for s in model["series"]:
        if spec := s.get("quartile_box") or s.get("notched_box"):
            found.setdefault(spec["part"], []).append(s)
    return found


def test_a_box_chart_keeps_its_observations_and_not_its_quartiles(engine):
    facts, page = _load("box_groups")
    model = cm.from_page(facts, page, engine)["chart"]["model"]
    parts, columns = _box_parts(model), model["dataset"]["columns"]
    boxes = [m for m in facts["marks"] if m["kind"] == "boxes"]
    # 箱框再画一遍，压住中位线的两端
    assert len(parts["body"]) == 2 * len(parts["median"]) == 2 * sum(len(m["pos"]) for m in boxes)
    values = [v for m in boxes for v in m["values"]]
    assert [columns[s["y"]] for s in parts["median"]] == values
    assert {s["quartile_box"]["quantile_method"] for s in parts["lower"]} == {"hazen"}
    assert len({s["y"] for s in model["series"]}) == len(values)  # 一个箱子的各部件共用一列
    (order,) = [a["series_order"] for a in model["axes"]]
    assert len(order) == len(boxes)


def test_every_box_follows_the_first_one_and_all_lines_share_one_width(engine):
    model = cm.from_page(*_load("box_notch_horizontal"), engine)["chart"]["model"]
    first, *rest = model["series"]
    assert all(
        s["style_sources"]["linewidth"] == first["id"]
        for s in rest
        if (s.get("quartile_box") or s["notched_box"])["part"] != "outliers"
    )
    (head, *others) = _box_parts(model)["body"]
    spec = head["notched_box"]
    assert (spec["notch_iqr"], spec["fill_extent"], spec["orientation"]) == (
        1.57,
        "notch",
        "horizontal",
    )
    assert {s["style_sources"]["edgecolor"] for s in others} == {head["id"]}


def _move_an_observation(mark):
    values = mark["values"][2]
    values[values.index(max(values))] += 1


def _shift_a_quartile(mark):
    values = mark["values"][1]
    for value in sorted(values)[len(values) * 3 // 4 - 4 : len(values) * 3 // 4]:
        values[values.index(value)] -= 0.5


def _widen_boxes(mark):
    mark["width"] *= 1.05


def _recolour_median(mark):
    mark["median"] = "#00FF00FF"


@pytest.mark.parametrize(
    "change", [_move_an_observation, _shift_a_quartile, _widen_boxes, _recolour_median]
)
def test_a_wrong_box_is_refused(change, engine):
    facts, page = _load("box_line_rule")
    change(next(m for m in facts["marks"] if m["kind"] == "boxes"))
    with pytest.raises(Refusal) as refused:
        cm.from_page(facts, page, engine)
    assert refused.value.reason_code == "matlab_picture_mismatch"


def test_a_band_is_cut_where_its_two_edges_cross():
    # 上边 0→2→0，下边 1→1→1：两处交叉，切成三块
    ring = [(0, 1), (10, 1), (20, 1), (20, 0), (10, 2), (0, 0), (0, 1)]
    lobes = paint._lobes(ring)
    assert [(min(p[0] for p in x), max(p[0] for p in x)) for x in lobes] == [
        (0, 5),
        (5, 15),
        (15, 20),
    ]
    assert paint._lobes([(0, 0), (10, 0), (10, 5), (0, 5), (0, 0)]) == []  # 没有交叉
    assert paint._lobes([(0, 0), (10, 0), (5, 3), (10, 5), (0, 5), (0, 0)]) == []  # 不是上下两条边


@pytest.mark.parametrize("row", [1, 3, 5])
def test_a_wrong_crossing_area_is_refused(row, engine):
    facts, page = _load("area_crossing")
    [m for m in facts["marks"] if m["kind"] == "band"][1]["high"][row] += 0.3
    with pytest.raises(Refusal) as refused:
        cm.from_page(facts, page, engine)
    assert refused.value.reason_code == "matlab_picture_mismatch"


def test_only_marks_lying_on_the_border_may_be_missing_from_the_page():
    box = (0.0, 0.0, 100.0, 50.0)
    black = (0, 0, 0, 255)

    def ring(x, y):
        return dict(
            points=[(x - 2, y), (x, y - 2), (x + 2, y), (x, y + 2), (x - 2, y)],
            width=1.0, color=black, dash=[], cap="butt", z=1,
        )  # fmt: skip

    line = dict(ring(0, 0), points=[(0, 0), (40, 0), (60, 30)])
    page = dict(strokes=[], fills=[])
    ours = dict(strokes=[ring(50, 0), ring(50, 20), ring(50, 1), line], fills=[])
    kept, dropped = edges.drop_unprinted(page, ours, [box])
    assert dropped == 2
    assert [s["points"][0] for s in kept["strokes"]] == [(48, 20), (48, 1), (40, 0)]
    kept, dropped = edges.drop_unprinted(dict(page, strokes=[ring(50, 0)]), ours, [box])
    assert dropped == 1 and ring(50, 0) in kept["strokes"]
    assert edges.drop_unprinted(page, ours, []) == (ours, 0)


def test_words_inside_the_axes_are_held_by_their_data_point(engine):
    facts, page = _load("notes_slanted")
    opened = cm.from_page(facts, page, engine)
    notes = {t["text"]: t for t in opened["chart"]["model"]["texts"]}
    assert notes["slope"]["data_anchor"] == dict(axes="panel", x=5, y=30)
    assert {s["type"] for s in opened["sources"]["texts"].values()} == {"Text"}
    props = {(o["prop"], o["value"]) for o in opened["overrides"] if "fig.texts" in o["gid"]}
    assert {("rotation", 45), ("weight", "bold")} <= props
    facts, page = _load("notes_formula")
    texts = cm.from_page(facts, page, engine)["chart"]["model"]["texts"]
    assert sorted(t["text"] for t in texts) == ["$\\alpha$ = 0.05", "R$^{2}$ = 0.98"]


def test_reference_lines_and_their_words_stay_on_a_reversed_axis(engine):
    facts, page = _load("reference_labels_reversed")
    opened = cm.from_page(facts, page, engine)
    kinds = [s["type"] for s in opened["sources"]["series"].values()]
    assert kinds.count("ConstantLine") == 2
    assert sorted(s["type"] for s in opened["sources"]["texts"].values()) == [
        "ConstantLine",
        "ConstantLine",
        "Text",
    ]


@pytest.mark.parametrize("name", ["notes_slanted", "reference_labels_flat"])
def test_a_wrong_word_inside_the_axes_is_refused(name, engine):
    facts, page = _load(name)
    note = next(m for m in facts["marks"] if m["kind"] == "text")
    note["text"] = [note["text"][0] + "x"]
    with pytest.raises(cm.Refusal) as refused:
        cm.from_page(facts, page, engine)
    assert refused.value.reason_code == "matlab_picture_mismatch"


def test_each_area_layer_is_a_band_with_its_top_edge_in_source_order(engine):
    facts, page = _load("area_translucent_layers")
    model = cm.from_page(facts, page, engine)["chart"]["model"]
    kinds = [s["kind"] for s in model["series"]]
    assert kinds == ["band", "line"] * 3 + ["line"]
    columns = model["dataset"]["columns"]
    tops = [columns[s["y"]] for s in model["series"] if s["kind"] == "band"]
    assert [columns[s["y2"]] for s in model["series"] if s["kind"] == "band"][1:] == tops[:2]
    assert model["axes"][0]["series_order"] == [[s["id"]] for s in model["series"]]


@pytest.mark.parametrize(("name", "count"), [("steps_cut", 2), ("steps_log", 1)])
def test_stairs_keep_their_own_points_and_say_how_they_connect(name, count, engine):
    facts, page = _load(name)
    model = cm.from_page(facts, page, engine)["chart"]["model"]
    assert [s.get("connection") for s in model["series"]] == ["step_after"] * count
    first = model["dataset"]["columns"][model["series"][0]["x"]]
    assert len(first) == {"steps_cut": 6, "steps_log": 4}[name]  # 拐角不进数据


@pytest.mark.parametrize(
    ("name", "pairs"),
    [
        ("scripts_half_point", {16.0: 12.5, 14.0: 11.0, 8.0: 6.0}),  # 一像素 0.5 pt
        ("log_both", {9.75: 7.875}),  # 一像素 0.375 pt
    ],
)
def test_script_sizes_follow_the_screen_the_page_was_drawn_on(name, pairs, engine):
    facts, page = _load(name)
    model = cm.from_page(facts, page, engine)["chart"]["model"]
    found = dict(model["math_layout"]["script_sizes"])
    assert {size: found.get(size) for size in pairs} == pairs


@pytest.mark.parametrize("name", ["bars_stacked_line", "bars_line_first"])
def test_a_swatch_keeps_its_height_beside_a_line_key(name, engine):
    facts, page = _load(name)
    opened = cm.from_page(facts, page, engine)
    legend = opened["chart"]["binding"]["legend"][0]
    # 来源里的色块高是示意格的 0.834 倍
    assert legend["sample_box"][2] == pytest.approx(9.9 * 0.834 / 9.5, abs=0.001)


def test_reference_lines_over_bars_stay_above_the_frame(engine):
    facts, page = _load("bars_ref_line")
    model = cm.from_page(facts, page, engine)["chart"]["model"]
    assert model["axes"][0]["line_frame"]["above_axes"] is True
    assert not any("above_frame" in s for s in model["series"])


@pytest.mark.parametrize("hidden", [False, True])
def test_only_the_reference_lines_go_over_the_frame_beside_a_curve(hidden, engine, tmp_path):
    facts, page = _load("bars_ref_mixed")  # 柱、曲线、yline（上沿与零处）与 xline
    opened = cm.from_page(facts, page, engine)
    model = opened["chart"]["model"]
    assert model["axes"][0]["line_frame"]["above_axes"] is False
    assert [s.get("above_frame") for s in model["series"]] == [None, None, True, True, True]
    if hidden:  # 藏掉上框线后层次照旧
        opened["overrides"] = opened["overrides"] + [
            dict(gid="axes_0", prop="spine_top", value=False)
        ]
    _, drawn = _drawn(opened, facts["size"], tmp_path)

    def level(color, width):
        return [
            s["z"]
            for s in drawn["strokes"]
            if tuple(s["color"][:3]) == color and s["width"] == pytest.approx(width, abs=0.01)
        ]

    frame, curve = level((33, 33, 33), 0.5), level(ORANGE, 3)
    colors = ((0, 0, 0), (255, 0, 0), (0, 255, 0))  # 三条参考线，读页后是细矩形
    references = [f["z"] for f in drawn["fills"] if tuple(f["color"][:3]) in colors]
    assert max(curve) < max(frame) and references and min(references) > max(frame)


def test_minor_ticks_follow_a_step(engine):
    facts, page = _load("minor_ticks")
    overrides = cm.from_page(facts, page, engine)["overrides"]
    steps = {o["gid"]: o["value"] for o in overrides if o["prop"] == "minor_step"}
    assert steps == {"axes_0.xticks": pytest.approx(0.1), "axes_0.yticks": pytest.approx(0.05)}
    # 来源的次刻度不是步长的整套倍数时，不照步长画
    next(m for m in facts["marks"] if str(m["id"]).startswith("minor-1-"))["at"].pop(3)
    with pytest.raises(Refusal) as refused:
        cm.from_page(facts, page, engine)
    assert refused.value.params["what"] == "minor_ticks"


@pytest.mark.parametrize("word", ["Effect", "efficiency", "fluorescence", "flow", "ﬁt"])
def test_ligatures_read_from_a_pdf_still_claim_their_words(word):
    # pdfium 把连写读成“f 加补出来的空格”（Effect → Ef ect），或给连写码位
    read = word.replace("ff", "f ").replace("fl", "ﬂ")
    assert key(read) == key(word)
    assert key("of") != key("on")


def test_a_figure_full_of_ligatures_opens(engine):
    facts, page = _load("ligatures")
    cm.from_page(facts, page, engine)


def _pen_page(path, cap, width):
    from matplotlib.figure import Figure

    figure = Figure(figsize=(2, 2))
    figure.add_artist(
        __import__("matplotlib").lines.Line2D(
            [0.2, 0.8], [0.3, 0.7], linewidth=width, color="k", solid_capstyle=cap
        )
    )
    figure.savefig(path, format="pdf")
    return paint.read(path)


@pytest.mark.parametrize("width, noticed", [(4.0, True), (0.5, False)])
def test_line_ends_are_compared_when_they_can_be_seen(tmp_path, width, noticed):
    want = _pen_page(tmp_path / "a.pdf", "butt", width)
    got = _pen_page(tmp_path / "b.pdf", "projecting", width)
    codes = {d["code"] for d in paint.compare(want, got)}
    assert codes == ({"stroke_missing", "stroke_extra"} if noticed else set())
    assert paint.compare(want, _pen_page(tmp_path / "c.pdf", "butt", width)) == []


@pytest.mark.parametrize("name", ["line_over_bars", "nan_dashes_cut"])
def test_solid_and_dashed_ends_are_flush(name, engine, monkeypatch):
    drawn = []
    real = paint.compare
    monkeypatch.setattr(paint, "compare", lambda a, b, *rest: drawn.append(b) or real(a, b, *rest))
    facts, page = _load(name)
    model = cm.from_page(facts, page, engine)["chart"]["model"]
    assert [sr["line_cap"] for sr in model["series"] if sr["kind"] == "line"] == ["butt"]
    assert {s["cap"] for s in drawn[-1]["strokes"] if s["cap"] is not None} == {0}


def _label(dx=0.0, dy=0.0, longer=0.0, turn=0, grow=0.0, name="February", length=40, size=10.0):
    """一个右对齐、斜 30° 的刻度标签页。``dx``/``dy`` 沿基线与垂直基线平移。"""
    angle = 30 + turn
    ux, uy = math.cos(math.radians(30)), -math.sin(math.radians(30))
    at = (100 + dx * ux - dy * uy, 100 + dx * uy + dy * ux)
    item = dict(
        text=name,
        key=key(name),
        size=size + grow,
        angle=angle,
        origin=(at[0] - longer * ux, at[1] - longer * uy),  # 右端不动，字宽变化落在左端
        end=(at[0] + length * ux, at[1] + length * uy),
        box=(at[0], at[1] - 30, at[0] + length + longer, at[1]),
        color=(0, 0, 0, 255),
        z=0,
    )
    return dict(page=(300, 200), strokes=[], fills=[], texts=[item])


@pytest.mark.parametrize(
    ("change", "claimed"),
    [
        (dict(longer=1.2), True),  # 另一端：0.5 + 0.1 × 8 字 = 1.3 pt
        (dict(longer=1.4), False),
        (dict(dx=1.0), False),
        (dict(dy=1.0), False),
        (dict(turn=3), False),
        (dict(grow=1.0), False),
    ],
)
def test_turned_tick_labels_are_held_at_the_anchored_end(change, claimed):
    turned = dict(keys={"February"}, align="right", below=50.0)
    found = paint.compare(_label(), _label(**change), turned)
    assert (found == []) is claimed
    # 不是斜排刻度标签的文字仍按落笔点核
    if "longer" in change:
        assert paint.compare(_label(), _label(**change))


@pytest.mark.parametrize(
    ("length", "change", "claimed"),
    [
        (130.0, dict(longer=2.0), True),  # 2% = 2.6 pt
        (130.0, dict(longer=2.8), False),
        (130.0, dict(grow=0.195), False),  # 字号差 2%
        (300.0, dict(longer=2.9), True),
        (300.0, dict(longer=3.2), False),  # 硬上限 3 pt
    ],
)
def test_the_allowance_of_a_very_long_turned_label_follows_its_length(length, change, claimed):
    turned = dict(keys={"Extremelylongcategoryalpha"}, align="right", below=50.0)
    name = "Extremely long category alpha"
    found = paint.compare(
        _label(name=name, length=length, size=9.75),
        _label(name=name, length=length, size=9.75, **change),
        turned,
    )
    assert (found == []) is claimed


def test_the_baseline_end_is_read_from_turned_text(tmp_path):
    from matplotlib.figure import Figure

    figure = Figure(figsize=(3, 2))
    figure.text(0.3, 0.3, "February", rotation=30, rotation_mode="anchor", size=20)
    figure.savefig(tmp_path / "a.pdf", format="pdf")
    item = paint.read(tmp_path / "a.pdf")["texts"][0]
    dx, dy = (b - a for a, b in zip(item["origin"], item["end"]))
    assert math.degrees(math.atan2(-dy, dx)) == pytest.approx(30, abs=0.5)
    assert 60 < math.hypot(dx, dy) < 100


def _bars_of_error(facts):
    return [m for m in facts["marks"] if m["kind"] == "errorbars"]


def test_errorbars_open_as_their_own_series_beside_the_curves(engine):
    facts, page = _load("errorbars")
    model = cm.from_page(facts, page, engine)["chart"]["model"]
    assert [sr["kind"] for sr in model["series"]] == ["errorbar", "line", "errorbar", "line"]
    first = model["series"][0]
    assert model["dataset"]["columns"][first["yerr"]] == [0.3, 0.4, 0.2, 0.5]


def _arms(model):
    columns = model["dataset"]["columns"]
    return [
        [columns[sr[key]] if key in sr else None for key in ("yerr_minus", "yerr")]
        for sr in model["series"]
        if sr["kind"] == "errorbar"
    ]


def test_each_side_of_an_errorbar_keeps_its_own_length(engine):
    # 整个系列只给一侧：另一侧连帽都不画
    model = cm.from_page(*_load("errorbar_one_side"), engine)["chart"]["model"]
    assert _arms(model) == [
        [[""] * 5, [0.6, 0.2, 0.9, 0.3, 0.8]],
        [[0.3, 0.5, 0.2, 0.6, 0.4], [""] * 5],
    ]
    # 第 3 点缺数据，整根没有；第 4 点只缺上侧长度
    model = cm.from_page(*_load("errorbar_gaps"), engine)["chart"]["model"]
    assert _arms(model) == [[[0.3, 0.5, 0.6, 0.4], [0.6, 0.2, "", 0.8]]]


@pytest.mark.parametrize(
    ("name", "change"),
    [
        ("errorbars", lambda m: m["high"].__setitem__(0, m["high"][0] + 0.1)),
        ("errorbars", lambda m: m.update(cap_end="high")),
        ("errorbar_gaps", lambda m: m["high"].__setitem__(3, m["center"][3])),  # 多出一个帽
        ("errorbar_wide_caps", lambda m: m.update(cap=m["cap"] / 2)),
    ],
)
def test_errorbars_unlike_the_exported_page_are_refused(engine, name, change):
    facts, page = _load(name)
    change(_bars_of_error(facts)[0])
    with pytest.raises(Refusal) as refused:
        cm.from_page(facts, page, engine)
    assert refused.value.reason_code == "matlab_picture_mismatch"


def test_a_thick_frame_over_bars_keeps_the_source_corners(engine):
    facts, page = _load("thick_frame")
    axis = cm.from_page(facts, page, engine)["chart"]["model"]["axes"][0]
    assert [entry["cap"] for entry in axis["axis_paint"]] == ["projecting", "projecting"]


@pytest.mark.parametrize(("off", "refused"), [(1.3, False), (3.0, True), (-3.0, True)])
def test_the_export_page_may_differ_from_the_window_only_slightly(off, refused):
    facts, page = _load("bars")
    facts["window_size"] = [facts["size"][0] + off, facts["size"][1]]
    if not refused:
        build.build(facts, page)
        return
    with pytest.raises(Refusal) as raised:
        build.build(facts, page)
    assert raised.value.params == {"what": "export_page_size"}


def _drawn(document, size, tmp_path):
    with chartjob.project() as folder:
        svg = cm.render(folder, document)
    width, height = size
    return svg.decode("utf-8"), cm.page_of(svg, width, height, tmp_path / "drawn.pdf")


@pytest.mark.parametrize("family", [None, "Times New Roman"])
def test_song_text_keeps_the_bundled_serif_face_on_page_and_preview(family, engine, tmp_path):
    facts, page = _load("chinese")
    opened = cm.from_page(facts, page, engine)
    model = opened["chart"]["model"]
    assert model["fallback_fontfamilies"] == ["SimSun"]
    if family:  # 用户换了英文字体，中文仍用原回退字体
        gids = [e["gid"] for e in opened["overrides"] if e["prop"] == "fontsize"]
        assert gids
        opened["overrides"] += [dict(gid=g, prop="fontfamily", value=family) for g in gids]
    svg, _ = _drawn(opened, facts["size"], tmp_path)
    chains = set(re.findall(r"font(?:-family)?: [^;\"]*'Noto Serif SC', 'DejaVu Sans'", svg))
    assert chains
    fonts = fonts_in(tmp_path / "drawn.pdf")
    assert any(f.startswith("NotoSerifSC") for f in fonts)
    assert not any(f.startswith("NotoSansSC") for f in fonts)


def test_a_chinese_run_in_the_wrong_face_is_not_claimed():
    want, got = _label(name="中文标题"), _label(name="中文标题")
    want["texts"][0]["cjk"], got["texts"][0]["cjk"] = "Noto Serif SC", "Noto Sans SC"
    assert {d["code"] for d in paint.compare(want, got)} == {"text_missing", "text_extra"}


def _stars(drawn):
    """页上红色填充的记号外框（宽, 高）。"""
    return [
        (round(box[2] - box[0], 1), round(box[3] - box[1], 1))
        for f in drawn["fills"]
        if tuple(f["color"][:3]) == (255, 0, 0) and (box := f["box"])
    ]


@pytest.mark.parametrize(
    ("edits", "size"),
    [
        ({}, (10.4, 12.0)),  # 正六角星：宽是高的 0.866
        ({"markersize": 24}, (20.8, 24.0)),
        ({"marker": "s"}, (12.0, 12.0)),
    ],
)
def test_a_hexagram_keeps_its_outline_through_editing(edits, size, engine, tmp_path):
    facts, page = _load("hexagram")
    opened = cm.from_page(facts, page, engine)
    series = opened["chart"]["model"]["series"][0]
    assert series["style"]["marker"] == "*" and series["marker_geometry"][0]["outline"]
    gid = "axes_0.lines_0"
    opened["overrides"] += [dict(gid=gid, prop=p, value=v) for p, v in edits.items()]
    _, drawn = _drawn(opened, facts["size"], tmp_path)
    assert set(_stars(drawn)) == {size}


def _red_marks(drawn):
    """页上红色闭合记号的宽度（从小到大，去重）；连着数据点的长折线不算。"""
    widths = set()
    for stroke in drawn["strokes"]:
        points = np.asarray(stroke["points"], float).reshape(-1, 2)
        width, height = np.ptp(points, axis=0)
        if tuple(stroke["color"][:3]) == (255, 0, 0) and len(points) >= 4 and width < 40:
            widths.add(round(float(width), 1))
    return sorted(widths)


@pytest.mark.parametrize(
    ("case", "markersize", "widths"),
    [
        # 带线记号（字号 14）：图例记号不超过 14 pt，曲线改小时跟着小
        ("legend_marker_limit", None, [10.9, 15.6]),
        ("legend_marker_limit", 6, [6.0]),
        ("legend_marker_limit", 30, [10.9, 30.0]),
        # 散点：图例记号固定大小，数据点改大也不变
        ("legend_marker_fixed", None, [4.0, 6.0, 6.9, 23.1]),
    ],
)
def test_legend_symbols_follow_the_source_rule(case, markersize, widths, engine, tmp_path):
    facts, page = _load(case)
    opened = cm.from_page(facts, page, engine)
    if markersize:
        opened["overrides"].append(dict(gid="axes_0.lines_0", prop="markersize", value=markersize))
    _, drawn = _drawn(opened, facts["size"], tmp_path)
    assert _red_marks(drawn) == widths


def _asterisk_arms(drawn):
    """页上红蓝之外的星号笔画：曲线色的两点短线段，按方向归类。"""
    found = set()
    for stroke in drawn["strokes"]:
        points = np.asarray(stroke["points"], float).reshape(-1, 2)
        dx, dy = np.abs(points[-1] - points[0])
        colored = stroke["color"][2] > stroke["color"][0]
        if len(points) == 2 and colored and 0 < math.hypot(dx, dy) < 30:
            found.add((round(float(dx), 1), round(float(dy), 1)))
    return found


@pytest.mark.parametrize("edits", [{}, {"markersize": 20, "color": "#0000ff"}])
def test_an_asterisk_stays_an_asterisk_through_save_and_export(edits, engine, tmp_path):
    facts, page = _load("asterisk")
    opened = cm.from_page(facts, page, engine)
    assert opened["chart"]["model"]["series"][0]["style"]["marker"] == "*"
    opened["overrides"] += [dict(gid="axes_0.lines_0", prop=p, value=v) for p, v in edits.items()]
    svg, drawn = _drawn(opened, facts["size"], tmp_path)
    size = edits.get("markersize", 8)
    arms = set()
    for d in (size, min(size, 9)):  # 曲线上的记号；图例里的不超过图例字号
        half = round(d * 0.707107, 1)
        arms |= {(float(d), 0.0), (0.0, float(d)), (half, half)}
    assert _asterisk_arms(drawn) == arms
    # 存档重开：包里带的还是轮廓，再画一遍不变
    bundle = chartbundle.extract_chart(
        chartbundle.embed_chart(
            svg.encode("utf-8"),
            opened["scene"],
            opened["chart"],
            render_profile=chartprofile.NATIVE_PROFILE,
            overrides=opened["overrides"],
        )
    )
    reopened = dict(scene=bundle.source_svg, chart=bundle.chart, overrides=bundle.overrides)
    assert _asterisk_arms(_drawn(reopened, facts["size"], tmp_path)[1]) == arms


@pytest.mark.parametrize("case", ["scripts", "scripts_styles", "scripts_turned"])
def test_scripts_and_font_switches_open_on_the_source_page(case, engine):
    # 打开这一步就在逐个核对：标题、轴标题（含竖排）、斜排刻度、图例
    facts, page = _load(case)
    model = cm.from_page(facts, page, engine)["chart"]["model"]
    layout = model["math_layout"]
    assert (layout["script_size"], layout["script_shift"]) == (0.8, 0.5)
    for body, script in layout["script_sizes"]:  # 页上量到的成对字号
        assert script < body * 0.81


def test_an_edited_label_keeps_the_same_script_layout(engine, tmp_path):
    facts, page = _load("scripts")
    opened = cm.from_page(facts, page, engine)
    opened["overrides"].append(dict(gid="axes_0.xlabel", prop="text", value="Q$_{7}$ and W$^{8}$"))
    _, drawn = _drawn(opened, facts["size"], tmp_path)
    by_text = {item["text"].strip(): item for item in drawn["texts"]}
    base, low, high = by_text["Q"], by_text["7"], by_text["8"]
    # 名义 11 pt × 0.8 向下取到 0.375 → 8.625；基线各移正文字号的一半
    assert low["size"] == high["size"] == pytest.approx(8.625, abs=0.01)
    half = base["size"] / 2
    assert low["origin"][1] - base["origin"][1] == pytest.approx(half, abs=0.05)
    assert base["origin"][1] - high["origin"][1] == pytest.approx(half, abs=0.05)


@pytest.mark.parametrize("wrong", [dict(script_size=1), dict(script_shift=0.3)])
def test_a_different_script_layout_is_caught(wrong, engine, monkeypatch):
    facts, page = _load("scripts")
    rule = build._math_layout

    def changed(*given):
        layout = rule(*given)
        if "script_size" in wrong:  # 实测表优先于比例，换比例要连表一起拿掉
            del layout["script_sizes"]
        return {**layout, **wrong}

    monkeypatch.setattr(build, "_math_layout", changed)
    with pytest.raises(Refusal) as refused:
        cm.from_page(facts, page, engine)
    assert refused.value.reason_code == "matlab_picture_mismatch"


@pytest.mark.parametrize(
    ("fontsize", "script"),
    [
        (None, 8.625),  # 命中实测表：11 pt 的上下标是 8.625，不是 8.7
        (10.2, 8.16),  # 未命中：按比例
        (20, 16.0),  # 用户改字号后按比例走
    ],
)
def test_script_size_comes_from_the_measured_pair_or_the_ratio(fontsize, script, engine, tmp_path):
    facts, page = _load("scripts")
    opened = cm.from_page(facts, page, engine)
    if fontsize:
        opened["overrides"].append(dict(gid="axes_0.xlabel", prop="fontsize", value=fontsize))
    opened["overrides"].append(dict(gid="axes_0.xlabel", prop="text", value="Q$_{7}$"))
    _, drawn = _drawn(opened, facts["size"], tmp_path)
    sizes = {item["text"].strip(): item["size"] for item in drawn["texts"]}
    assert sizes["7"] == pytest.approx(script, abs=0.01)


def test_text_without_formulas_is_drawn_byte_for_byte_the_same(engine):
    facts, page = _load("errorbars")
    opened = cm.from_page(facts, page, engine)
    with chartjob.project() as folder:
        plain = cm.render(folder, opened)
        opened["chart"]["model"]["math_layout"] = dict(
            script_size=0.8, script_shift=0.5, legend_shift=dict(up=0.22, down=0.46)
        )
        assert cm.render(folder, opened) == plain


@pytest.mark.parametrize("name", ["greek", "greek_ticks"])
def test_greek_letters_are_redrawn_in_the_bundled_face_and_said_once_per_font(name, engine):
    facts, page = _load(name)
    opened = cm.from_page(facts, page, engine)
    families = [
        n["params"]["family"] for n in opened["notices"] if n["code"] == "chart_font_unavailable"
    ]
    assert families and len(families) == len(set(families))
    assert set(families) == set(page["substituted"])


@pytest.mark.parametrize(
    "wrong",
    [
        lambda title: title.update(
            text=title["text"].replace(r"\alpha", r"\beta").replace(r"\rho", r"\beta")
        ),
        lambda title: title.update(fontsize=title["fontsize"] + 1),
        lambda title: title.update(x=title["x"] + 1),
    ],
    ids=["letter", "size", "place"],
)
@pytest.mark.parametrize("name", ["greek", "greek_adjacent"])
def test_a_wrong_greek_title_is_caught(wrong, name, engine, monkeypatch):
    facts, page = _load(name)
    calibrate = fit.calibrate

    def changed(found, ref, draw):
        fitted = calibrate(found, ref, draw)
        title = fitted["texts"][0]
        wrong(title)
        return fitted

    monkeypatch.setattr(fit, "calibrate", changed)
    with pytest.raises(Refusal) as refused:
        cm.from_page(facts, page, engine)
    assert refused.value.reason_code == "matlab_picture_mismatch"


def _words(text, left, widen):
    box = [left, 10, left + 20, 20]
    return dict(text=text, key=text, size=10, angle=0, origin=[left, 20], box=box, widen=widen)


@pytest.mark.parametrize(
    ("page", "code"),
    [
        (dict(page=[100, 50], texts=[_words("α", 75, 8)]), "text_outside"),
        (dict(page=[100, 50], texts=[_words("α", 20, 30), _words("b", 61, 0)]), "text_overlap"),
    ],
)
def test_a_wider_substitute_that_leaves_the_page_or_hits_text_is_reported(page, code):
    found = dict(
        axes=[dict(named_ticks={}, xlabel="", ylabel="")],
        panels=[dict(x0=0, y0=0, x1=100, y1=40)],
        headings=[],
        legends=[],
        texts=[],
    )
    _, issues = fit.anchored(found, page)
    assert code in {issue["code"] for issue in issues}


def test_an_unknown_symbol_code_is_refused():
    facts, page = _load("greek")
    page["unknown_symbols"] = ["mwb_cmex10:x"]
    with pytest.raises(Refusal) as refused:
        build.build(facts, page)
    assert refused.value.params["what"] == "symbol"


@pytest.mark.parametrize("name", ["degree", "degree_ticks"])
def test_superscript_degree_is_drawn_raised_and_a_wrong_raise_is_caught(name, engine, monkeypatch):
    facts, page = _load(name)
    assert r"$^{\circ}$" in json.dumps(facts, ensure_ascii=False).replace("\\\\", "\\")
    cm.from_page(facts, page, engine)
    rule = build._math_layout
    monkeypatch.setattr(build, "_math_layout", lambda *a: dict(rule(*a), script_shift=0.2))
    with pytest.raises(Refusal) as refused:
        cm.from_page(facts, page, engine)
    assert refused.value.reason_code == "matlab_picture_mismatch"


def test_the_step_after_a_substituted_letter_is_checked(engine):
    """紧挨着下一字：整段起点对得上，后面挪了也要报。"""
    facts, page = _load("greek_adjacent")
    title = next(item for item in page["texts"] if item["key"].startswith("ω"))
    offset, step = title["steps"][0]
    title["steps"][0] = [offset, [step[0] + 1, step[1]]]
    with pytest.raises(Refusal) as refused:
        cm.from_page(facts, page, engine)
    assert refused.value.reason_code == "matlab_picture_mismatch"


def test_each_panel_keeps_its_own_axis_series_and_title(engine):
    facts, page = _load("grid")  # 3×2，折线、柱、散点混排
    model = cm.from_page(facts, page, engine)["chart"]["model"]
    axes = [axis["id"] for axis in model["axes"]]
    assert len(axes) == 6
    assert [s["axes"] for s in model["series"]] == axes
    assert [t["data_anchor"]["axes"] for t in model["texts"]] == axes  # 标题归各自的子图
    drawn = [m for m in facts["marks"] if m["kind"] != "rules"]  # 柱基线并在框线里
    for series, mark in zip(model["series"], drawn, strict=True):
        assert model["dataset"]["columns"][series["x"]] == mark.get("x", mark.get("pos"))


def test_page_headings_and_legends_of_two_panels(engine):
    facts, page = _load("tiled")
    model = cm.from_page(facts, page, engine)["chart"]["model"]
    headings = {t["text"] for t in model["texts"] if "data_anchor" not in t}
    assert headings == {"Tiled title", "Shared x", "Shared y"}

    facts, page = _load("twins")  # 两个子图的标题、轴标题、图例项同名
    cm.from_page(facts, page, engine)
    legends = build.build(facts, page)["legends"]
    assert [legend["axes"] for legend in legends] == ["panel", "panel2"]
    assert [legend["entries"][0]["series"] for legend in legends] == ["s1", "s2"]


def _shift_one_panel(facts, page):
    """第二个子图里数据色的描边整体右移 1 pt。"""
    x, y, w, h = facts["panels"][1]["rect"]
    top = facts["size"][1] - y - h
    moved = 0
    for stroke in page["strokes"]:
        points = stroke["points"]
        inside = all(x <= p[0] <= x + w and top <= p[1] <= top + h for p in points)
        if inside and len(set(stroke["color"][:3])) > 1:
            stroke["points"] = [[p[0] + 1, p[1]] for p in points]
            moved += 1
    assert moved


def _swap_panel_data(facts, page):
    first, second = (m for m in facts["marks"] if m["kind"] == "line")
    first["y"], second["y"] = second["y"], first["y"]


@pytest.mark.parametrize("change", [_shift_one_panel, _swap_panel_data])
def test_a_wrong_panel_is_refused(change, engine):
    facts, page = _load("twins")
    change(facts, page)
    with pytest.raises(Refusal) as refused:
        cm.from_page(facts, page, engine)
    assert refused.value.reason_code == "matlab_picture_mismatch"


@pytest.mark.parametrize(
    ("change", "what"),
    [
        (lambda p: p["x"]["tick_text"].update(rotation=45), "tick_rotation"),
        (lambda p: p.update(hidden=True), "hidden_axes"),
    ],
)
def test_what_several_panels_cannot_do_yet_is_refused(change, what):
    facts, page = _load("twins")
    change(facts["panels"][1])
    with pytest.raises(Refusal) as refused:
        build.build(facts, page)
    assert refused.value.params == {"what": what}


def _faces(svg: str, char: str) -> list:
    """含 ``char`` 的 ``<text>`` 各自字体链排第一的名字。"""
    found = [
        re.search(r"font(?:-family)?: [^;\"]*?'([^']+)'", attrs)[1]
        for attrs, text in re.findall(r"<text ([^>]*)>([^<]*)</text>", svg)
        if char in text
    ]
    assert found
    return found


def test_the_borrowed_proportional_sign_is_named_for_the_preview(engine, tmp_path):
    facts, page = _load("proportional")
    svg, _ = _drawn(cm.from_page(facts, page, engine), facts["size"], tmp_path)
    assert set(_faces(svg, "∝")) == {"Noto Sans SC"}


def test_a_plain_figure_keeps_its_own_face_for_the_proportional_sign():
    import io

    import matplotlib
    from matplotlib.figure import Figure

    from tavotto.engine import mixedtext

    mixedtext.arm()
    try:
        figure = Figure(figsize=(2, 1))
        figure.text(0.1, 0.5, "a ∝ b")
        buffer = io.BytesIO()
        with matplotlib.rc_context({"svg.fonttype": "none", "font.family": ["DejaVu Sans"]}):
            figure.savefig(buffer, format="svg")
    finally:
        mixedtext.disarm()
    assert set(_faces(buffer.getvalue().decode("utf-8"), "∝")) == {"DejaVu Sans"}


def _key_strokes(document, size, tmp_path):
    """图例框里的两点线段：``(颜色, 宽, 高)``，即误差示意的竖棒与帽。"""
    _, drawn = _drawn(document, size, tmp_path)
    x, y, w, h = document["chart"]["binding"]["legend"][0]["rect"]
    found = []
    for stroke in drawn["strokes"]:
        xs, ys = [p[0] for p in stroke["points"]], [p[1] for p in stroke["points"]]
        inside = min(xs) >= x - 1 and max(xs) <= x + w + 1 and min(ys) >= y - 1
        if inside and max(ys) <= y + h + 1 and len(xs) == 2:
            wide, tall = round(max(xs) - min(xs), 1), round(max(ys) - min(ys), 1)
            found.append((tuple(stroke["color"][:3]), wide, tall))
    return sorted(found)


BLUE, ORANGE, GREEN = (17, 113, 190), (221, 84, 0), (0, 255, 0)


def _whisker(color, cap=6.0):
    return [(color, 0.0, 7.6), (color, cap, 0.0), (color, cap, 0.0)]


@pytest.mark.parametrize(
    ("edit", "first"),
    [
        (None, _whisker(BLUE)),
        (dict(prop="color", value="#00FF00"), _whisker(GREEN)),
        (dict(prop="capsize", value=3), _whisker(BLUE, 3.0)),  # 记号大小，即帽全长
        (dict(prop="capsize", value=10), _whisker(BLUE, 6.0)),  # MATLAB 图例里帽最宽 6 pt
        (dict(prop="visible", value=False), []),
    ],
)
def test_the_error_key_follows_its_series(edit, first, engine, tmp_path):
    facts, page = _load("errorbar_legend")  # 同一坐标区两条各带误差棒
    opened = cm.from_page(facts, page, engine)
    if edit:
        opened["overrides"] = opened["overrides"] + [dict(gid="axes_0.errorbar_0", **edit)]
    assert _key_strokes(opened, facts["size"], tmp_path) == sorted(first + _whisker(ORANGE))


def test_the_error_key_keeps_a_cap_size_up_to_six(engine, tmp_path):
    facts, page = _load("errorbar_cap_legend")  # CapSize 0 与 3
    opened = cm.from_page(facts, page, engine)
    bare = [(BLUE, 0.0, 7.6)]  # CapSize 0：只有竖棒
    assert _key_strokes(opened, facts["size"], tmp_path) == sorted(bare + _whisker(ORANGE, 3.0))


def test_a_dashed_errorbar_keeps_solid_whiskers(engine, tmp_path):
    facts, page = _load("errorbar_dashed")  # 连线分别为虚线、点线、点划线
    _, drawn = _drawn(cm.from_page(facts, page, engine), facts["size"], tmp_path)
    dashes = [
        [round(v, 2) for v in stroke["dash"]]
        for stroke in drawn["strokes"]
        if len(stroke["points"]) == 5 and stroke["dash"]  # 方形记号也是 5 点，但是实线
    ]
    assert sorted(dashes) == [[1.88, 1.88], [3.0, 1.12, 0.75, 1.12], [6.0, 6.0]]
    upright = [
        stroke
        for stroke in drawn["strokes"]
        if len(stroke["points"]) == 2 and stroke["points"][0][0] == stroke["points"][1][0]
    ]
    assert len(upright) >= 30 and not any(s["dash"] for s in upright)


def test_a_wide_cap_is_narrower_in_the_key(engine, tmp_path):
    facts, page = _load("errorbar_wide_cap_legend")  # CapSize 10
    opened = cm.from_page(facts, page, engine)
    assert opened["chart"]["model"]["series"][0]["style"]["capsize"] == 5
    assert _key_strokes(opened, facts["size"], tmp_path) == sorted(_whisker(BLUE))


def test_the_error_key_lies_over_its_own_line_series(engine):
    for name in ("errorbar_legend", "errorbar_points_legend"):
        facts, page = _load(name)
        cm.from_page(facts, page, engine)
        found = build.build(facts, page)
        kinds = {s["id"]: s["kind"] for s in found["series"]}
        for entry in found["legends"][0]["entries"]:
            assert kinds[entry["series"]] == "line"
            assert [kinds[s] for s in entry["overlay"]] == ["errorbar"]
            assert entry["overlay_height"] == pytest.approx(0.848, abs=0.002)


def test_each_panel_keeps_its_own_error_column(engine):
    facts, page = _load("errorbar_panels")
    model = cm.from_page(facts, page, engine)["chart"]["model"]
    bars = [s for s in model["series"] if s["kind"] == "errorbar"]
    assert [model["dataset"]["columns"][s["yerr"]][0] for s in bars] == [0.3, 0.5]


@pytest.mark.parametrize(
    "change",
    [
        lambda e: e[0].update(overlay_height=5),
        lambda e: e[0].pop("overlay"),  # 没有误差棒就不许给高度
        lambda e: e[0].update(series=e[0]["overlay"][0], overlay=[e[0]["series"]]),
    ],
)
def test_a_wrong_error_key_is_rejected(change, engine):
    facts, page = _load("errorbar_legend")
    opened = cm.from_page(facts, page, engine)
    change(opened["chart"]["binding"]["legend"][0]["entries"])
    with pytest.raises(chartmodel.ChartModelError):
        chartmodel.validate_legend_spec(
            opened["chart"]["binding"]["legend"], opened["chart"]["model"]
        )


@pytest.mark.parametrize(
    ("name", "scales"),
    [
        ("log_both", ("log", "log")),
        ("log_errorbar", ("log", "log")),
        ("log_narrow", ("linear", "log")),
        ("log_grid", ("log", "log")),
    ],
)
def test_log_axes_keep_the_source_ticks(name, scales, engine):
    facts, page = _load(name)
    axis = cm.from_page(facts, page, engine)["chart"]["model"]["axes"][0]
    assert (axis["xscale"], axis["yscale"]) == scales
    for dim, scale in zip("xy", scales):
        if scale != "log":
            continue
        source = facts["panels"][0][dim]
        fixed = axis["fixed_ticks"][dim]
        assert [t["value"] for t in fixed["major"]] == sorted(t["at"] for t in source["ticks"])
        assert not {t["value"] for t in fixed["major"]} & set(fixed["minor"])
        assert fixed["minor"] == sorted(set(fixed["minor"]))
        assert dim not in axis.get("named_ticks", {})


def _curve(document, size, tmp_path):
    """数据线色的连线与图例样本各有几个点（9 点以上的是圆记号，不算）。"""
    _, drawn = _drawn(document, size, tmp_path)
    return sorted(
        len(stroke["points"])
        for stroke in drawn["strokes"]
        if tuple(stroke["color"][:3]) == BLUE and len(stroke["points"]) < 9
    )


def test_a_log_axis_hides_zero_and_negative_values_and_keeps_them(engine, tmp_path):
    facts, page = _load("log_nonpositive")  # y 里有 0 和 -3
    opened = cm.from_page(facts, page, engine)
    model = opened["chart"]["model"]
    assert model["axes"][0]["log_nonpositive"] == "mask"
    values = model["dataset"]["columns"][model["series"][0]["y"]]
    assert values == facts["marks"][0]["y"]
    broken = _curve(opened, facts["size"], tmp_path)
    assert broken == [2, 2, 3]  # 连线在遮住的点处断成两截，另一条是图例样本
    linear = dict(gid="axes_0", prop="yscale", value="linear")
    opened["overrides"] = opened["overrides"] + [linear, dict(linear, value="log")]
    assert _curve(opened, facts["size"], tmp_path) == broken  # 换回对数照旧遮住


def test_a_log_chart_without_such_values_says_nothing():
    facts, page = _load("log_both")
    assert "log_nonpositive" not in build.build(facts, page)["axes"][0]


def test_an_errorbar_at_a_nonpositive_x_is_hidden_whole(engine):
    facts, page = _load("log_errorbar_zero")  # 第一点 x = 0
    model = cm.from_page(facts, page, engine)["chart"]["model"]
    assert model["axes"][0]["log_nonpositive"] == "mask"


def test_a_common_power_of_ten_belongs_to_its_axis(engine, tmp_path):
    facts, page = _load("exponent")
    opened = cm.from_page(facts, page, engine)
    model = opened["chart"]["model"]
    assert model["axes"][0]["tick_divisors"] == {"y": 1e4}
    (power,) = [t for t in model["texts"] if "follows_ticks" in t]
    assert power["text"] == r"$\times$10$^{4}$"
    assert power["data_anchor"] == dict(axes=model["axes"][0]["id"], x=0.0, y=1.0, space="axes")

    def drawn(*edits):
        changed = dict(opened, overrides=opened["overrides"] + [dict(e) for e in edits])
        return _drawn(changed, facts["size"], tmp_path)[1]["texts"]

    # 改了范围换自动刻度，数字仍按原来的倍数写
    wide = drawn(dict(gid="axes_0", prop="ylim", value=[0, 200000]))
    assert {"5", "10", "15", "20"} <= {t["key"] for t in wide if t["box"][2] < 105}
    # 倍数的字号、颜色跟着刻度；自己改过的不跟
    ticks = dict(gid="axes_0.yticks", prop="fontsize", value=14)
    gid = f"fig.texts_{model['texts'].index(power)}"

    def size(*edits):
        return next(t["size"] for t in drawn(*edits) if "×10" in t["key"])

    assert size(ticks) == pytest.approx(14, abs=0.1)
    assert size(ticks, dict(ticks, gid=gid, value=9)) == pytest.approx(9, abs=0.1)


def test_dates_and_durations_are_plain_numbers_with_their_own_tick_text(engine):
    opened = cm.from_page(*_load("dates"), engine)
    model = opened["chart"]["model"]
    axis = model["axes"][0]
    # 1970-01-01 起的天数：2024-03-01 06:00 到 14:00
    assert axis["xlim"] == pytest.approx([19783.25, 19783 + 14 / 24])
    major = axis["fixed_ticks"]["x"]["major"]
    assert [t["label"] for t in major][:3] == ["06:00", "07:00", "08:00"]
    assert major[2]["value"] == pytest.approx(19783 + 8 / 24, abs=1e-9)
    (caption,) = [t for t in model["texts"] if "follows_ticks" in t]
    assert caption["text"].strip() == "Mar 01, 2024"
    assert opened["sources"]["units"] == [{"x": ["date", "HH:mm"]}]

    opened = cm.from_page(*_load("elapsed"), engine)
    axis = opened["chart"]["model"]["axes"][0]
    assert axis["xlim"] == pytest.approx([-150, 6150])  # 秒；刻度文字仍是来源的分钟数
    assert [t["label"] for t in axis["fixed_ticks"]["x"]["major"]][:3] == ["0", "20", "40"]
    assert opened["sources"]["units"] == [{"x": ["duration", "m"]}]


def test_a_reference_line_spans_the_current_range(engine, tmp_path):
    opened = cm.from_page(*_load("ref_line_outside"), engine)
    model, size = opened["chart"]["model"], _load("ref_line_outside")[0]["size"]
    assert model["axes"][0]["xlim"] == [5, 11.8]
    (far, level) = [s for s in model["series"] if "reference_line" in s]
    assert (far["reference_line"], level["reference_line"]) == ({"x": 12}, {"y": 5.5})
    assert "event" in [t["text"].strip() for t in model["texts"]]

    def lengths(*edits):
        changed = dict(opened, overrides=opened["overrides"] + [dict(e) for e in edits])
        fills = _drawn(changed, size, tmp_path)[1]["fills"]  # 半透明的线在页上是填充
        boxes = [f["box"] for f in fills if f["color"][3] not in (0, 255)]
        return [(x1 - x0, y1 - y0) for x0, y0, x1, y1 in boxes]

    (width, _), *more = lengths()
    assert width > 600 and not more  # 横线贯穿，竖线在框外
    wide = lengths(dict(gid="axes_0", prop="xlim", value=[0, 20]))
    # 改了范围：横线仍贯穿，竖线露出来
    assert any(w == pytest.approx(width, abs=0.1) for w, _ in wide)
    assert any(w < 1 < h for w, h in wide)


def test_points_coloured_by_value_keep_their_values_and_sizes(engine):
    facts, page = _load("scatter_by_value")
    model = cm.from_page(facts, page, engine)["chart"]["model"]
    (points,) = model["series"]
    scale, columns = points["point_scale"], model["dataset"]["columns"]
    assert columns[scale["column"]] == list(range(1, 21))
    # SizeData 是面积（平方磅），这里存直径
    assert columns[scale["size_column"]] == pytest.approx(
        [(20 + 5 * x) ** 0.5 for x in range(1, 21)]
    )
    assert (scale["levels"][0], scale["levels"][-1], len(scale["colors"])) == (5, 15, 256)
    assert scale["colorbar_title"] == "T (K)"


def test_axes_moved_to_the_far_sides_keep_ticks_and_titles_there(engine):
    (axis,) = cm.from_page(*_load("axes_far_sides"), engine)["chart"]["model"]["axes"]
    assert (axis["x_axis_side"], axis["y_axis_side"]) == ("top", "right")
    marks = axis["tick_marks"]
    assert [(marks[k]["near"], marks[k]["far"]) for k in ("x_major", "y_major")] == [
        (False, True)
    ] * 2
    # 带框时对边也有刻度线
    (boxed,) = cm.from_page(*_load("axes_far_boxed"), engine)["chart"]["model"]["axes"]
    assert all(m["near"] and m["far"] for m in boxed["tick_marks"].values())


def test_each_axis_reads_its_own_tick_size_where_the_corner_labels_agree(engine):
    edits = cm.from_page(*_load("tick_sizes_differ"), engine)["overrides"]
    sizes = {e["gid"]: e["value"] for e in edits if e["prop"] == "fontsize"}
    assert sizes["axes_0.xticks"] == pytest.approx(12, abs=0.1)
    assert sizes["axes_0.yticks"] == pytest.approx(11, abs=0.1)


def test_a_minor_grid_alone_adds_lines_but_no_tick_marks(engine):
    (axis,) = cm.from_page(*_load("minor_grid_alone"), engine)["chart"]["model"]["axes"]
    assert {"x_major", "x_minor"} == set(axis["gridlines"])
    minor = axis["tick_marks"]["x_minor"]
    assert (minor["near"], minor["far"]) == (False, False)


def test_a_missing_grid_dot_is_still_noticed(engine):
    """点线网格上万个小块按位置找、每块只取一处样：少一个、挪一个仍要看得出。"""
    facts, page = _load("minor_grid_alone")
    dots = [i for i, f in enumerate(page["fills"]) if f["box"][3] - f["box"][1] < 0.6]
    assert len(dots) > 5000
    gone = dict(page, fills=[f for i, f in enumerate(page["fills"]) if i != dots[4000]])
    assert {d["code"] for d in paint.compare(gone, page)} >= {"fill_extra"}
    assert {d["code"] for d in paint.compare(page, gone)} >= {"fill_missing"}
    assert paint.compare(page, page) == []


def test_a_scale_on_the_left_keeps_its_title_beside_it(engine):
    (series,) = cm.from_page(*_load("colorbar_left_title"), engine)["chart"]["model"]["series"]
    title = series["image_spec"]["colorbar_style"]["title"]
    assert (title["side"], series["image_spec"]["colorbar_title"]) == ("left", "T (K)")


def test_each_side_of_a_double_axis_has_its_own_power(engine):
    model = cm.from_page(*_load("exponent_pair"), engine)["chart"]["model"]
    assert [a["tick_divisors"] for a in model["axes"]] == [{"x": 1e6}, {"y": 1e5}]
    anchors = [t["data_anchor"] for t in model["texts"] if "follows_ticks" in t]
    assert [(a["x"], a["y"]) for a in anchors] == [(1.0, 0.0), (1.0, 1.0)]


def test_an_errorbar_reaching_zero_on_a_log_axis_loses_only_that_side(engine):
    facts, page = _load("errorbar_log_zero")  # 第 2 点往下够到 -5
    model = cm.from_page(facts, page, engine)["chart"]["model"]
    assert model["axes"][0]["log_nonpositive"] == "mask"
    assert _arms(model)[0][0][1] == 40  # 数据照旧，换回线性刻度时还在


@pytest.mark.parametrize(
    ("name", "far"),
    [("log_dashed_grid", [True]), ("log_beside_linear", [True, None]), ("grid_dashed", [None])],
)
def test_dashed_grids_on_log_axes_start_at_the_far_end(name, far, engine):
    facts, page = _load(name)  # 打开即过画面比对：虚线段的起笔端对得上来源
    axes = cm.from_page(facts, page, engine)["chart"]["model"]["axes"]
    assert [a["grid_dash_stroke"].get("from_far_end") for a in axes] == far


@pytest.mark.parametrize(("name", "low", "high"), [("grid", 1.3, 3.7), ("log_both", 3, 40)])
def test_source_ticks_give_way_only_while_the_range_differs(name, low, high, engine, tmp_path):
    facts, page = _load(name)
    facts["panels"][0]["x"]["auto"] = True  # 提取端对 MATLAB 自动取的刻度写的标记
    opened = cm.from_page(facts, page, engine)
    spec = opened["chart"]["model"]["axes"][0]["fixed_ticks"]["x"]
    assert spec["auto_when_rescaled"] is True
    source = opened["chart"]["model"]["axes"][0]["xlim"]

    def texts(limits, edits=()):
        document = dict(opened)
        if limits:
            edits = [dict(gid="axes_0", prop="xlim", value=limits)]
        document["overrides"] = opened["overrides"] + list(edits)
        _, drawn = _drawn(document, facts["size"], tmp_path)
        return [t["text"] for t in drawn["texts"]]

    original = texts(None)
    assert texts(list(source)) == original  # 写了覆盖但范围没变，仍是来源刻度
    assert texts([low, high]) != original
    # 只是反向：还是来源那组数
    assert sorted(texts([source[1], source[0]])) == sorted(original)
    other = "log" if name == "grid" else "linear"
    if name == "log_both":  # 换刻度方式再换回
        edits = [dict(gid="axes_0", prop="xscale", value=v) for v in (other, "log")]
        assert texts(None, edits) == original


def _marks(facts, kind):
    return [m for m in facts["marks"] if m["kind"] == kind]


def _swap_first_bars(facts):
    top = _marks(facts, "bars")[0]["top"]
    top[0], top[1] = top[1], top[0]


def _stand_up(facts):
    _marks(facts, "bars")[0]["orient"] = "v"


@pytest.mark.parametrize("change", [_swap_first_bars, _stand_up])
def test_wrong_horizontal_bars_are_refused(change, engine):
    facts, page = _load("bars_horizontal")
    change(facts)
    with pytest.raises(Refusal):
        cm.from_page(facts, page, engine)


def test_horizontal_marks_keep_their_direction(engine):
    for name, kind in (("bars_horizontal", "bar"), ("errorbars_horizontal", "errorbar")):
        series = cm.from_page(*_load(name), engine)["chart"]["model"]["series"]
        assert {s.get("orientation") for s in series if s["kind"] == kind} == {"horizontal"}


def _grid(facts):
    return _marks(facts, "grid")[0]


def _upside_down(facts):
    _grid(facts)["values"].reverse()


def _mirrored(facts):
    for row in _grid(facts)["values"]:
        row.reverse()


def _rows_moved(facts):
    values = _grid(facts)["values"]
    values.insert(0, values.pop())


def _two_cells_swapped(facts):
    row = _grid(facts)["values"][0]
    row[0], row[1] = row[1], row[0]


def _wider_colour_limits(facts):
    low, high = _grid(facts)["limits"]
    _grid(facts)["limits"] = [low, low + (high - low) * 1.15]


def _reversed_colours(facts):
    table = _grid(facts)["cmap"]
    colours = [colour for _, colour in table]
    _grid(facts)["cmap"] = [[at, c] for (at, _), c in zip(table, reversed(colours), strict=True)]


@pytest.mark.parametrize("name", ["image_cells", "image_line"])
@pytest.mark.parametrize(
    "change",
    [
        _upside_down,
        _mirrored,
        _rows_moved,
        _two_cells_swapped,
        _wider_colour_limits,
        _reversed_colours,
    ],
)
def test_an_image_with_wrong_cells_or_colours_is_refused(change, name, engine):
    facts, page = _load(name)
    change(facts)
    with pytest.raises(Refusal) as refused:
        cm.from_page(facts, page, engine)
    assert "picture" in {d["code"] for d in refused.value.params["differences"]}


def test_an_image_keeps_its_numbers(engine):
    """热图记的是数值与色阶，不是画好的颜色：改了数据能重算。"""
    facts, page = _load("image_cells")
    model = cm.from_page(facts, page, engine)["chart"]["model"]
    (image,) = [s for s in model["series"] if s["kind"] == "image"]
    assert image["image_spec"]["exact_cells"] is True
    (grid,) = model["dataset"]["grids"].values()
    assert np.asarray(chartmodel.grid_values(grid)).tolist() == _grid(facts)["values"]


def _scale(facts):
    return next(g for g in facts["guides"] if g["kind"] == "colorbar")


def _move_a_scale_tick(facts):
    _scale(facts)["ticks"][1]["at"] += 0.3


def _rename_a_scale_tick(facts):
    _scale(facts)["ticks"][1]["label"] = "9"


def _reverse_every_colour(facts):
    for item in (_scale(facts), _grid(facts)):
        colours = [colour for _, colour in item["cmap"]]
        item["cmap"] = [[at, c] for (at, _), c in zip(item["cmap"], reversed(colours), strict=True)]


def _reverse_the_scale_only(facts):
    _scale(facts)["cmap"] = [list(stop) for stop in reversed(_scale(facts)["cmap"])]


@pytest.mark.parametrize(
    "change",
    [
        _move_a_scale_tick,
        _rename_a_scale_tick,
        _reverse_every_colour,
        _reverse_the_scale_only,
    ],
)
def test_a_wrong_colour_scale_is_refused(change, engine):
    facts, page = _load("image_scale")
    change(facts)
    with pytest.raises(Refusal):
        cm.from_page(facts, page, engine)


def test_a_colour_scale_shares_its_levels_with_the_image(engine):
    facts, page = _load("image_scale_named")
    (image,) = cm.from_page(facts, page, engine)["chart"]["model"]["series"]
    ticks = image["image_spec"]["colorbar_named_ticks"]
    assert [t["label"] for t in ticks] == ["low", "zero", "high"]
    assert [t["value"] for t in ticks] == [-3.3, 0, 2.5]  # 不在分色边界上


def test_each_panel_gets_its_own_colour_scale(engine):
    facts, page = _load("image_scale_panels")
    series = cm.from_page(facts, page, engine)["chart"]["model"]["series"]
    assert len({s["cbar_node"] for s in series}) == 2
    want = [m["limits"] for m in _marks(facts, "grid")]
    got = [s["image_spec"]["levels"] for s in series]
    assert [[levels[0], levels[-1]] for levels in got] == want


def test_a_wrong_second_picture_is_not_hidden_by_its_own_panel(engine):
    """第二个子图的白底在第一块位图之后画，不能把第二块位图当成被盖住而放过。"""
    facts, page = _load("image_scale_panels")
    _marks(facts, "grid")[1]["values"].reverse()
    with pytest.raises(Refusal) as refused:
        cm.from_page(facts, page, engine)
    assert "picture" in {d["code"] for d in refused.value.params["differences"]}


def _contours(facts):
    return _marks(facts, "contours")[0]


def _move_a_level(facts):
    levels = _contours(facts)["levels"]
    levels[len(levels) // 2] += 0.25


def _drop_a_level(facts):
    levels = _contours(facts)["levels"]
    del levels[len(levels) // 2]


def _turn_the_samples_over(facts):
    _contours(facts)["values"].reverse()


def _toggle_the_fill(facts):
    _contours(facts)["filled"] = not _contours(facts)["filled"]


def _stretch_the_colours(facts):
    for item in (_contours(facts), *facts["guides"]):
        item["limits"] = [item["limits"][0], item["limits"][1] * 1.2]


@pytest.mark.parametrize("name", ["contour_lines", "contour_filled", "contour_no_lines"])
@pytest.mark.parametrize(
    "change",
    [
        _move_a_level,
        _drop_a_level,
        _turn_the_samples_over,
        _toggle_the_fill,
        _stretch_the_colours,
    ],
)
def test_wrong_contours_are_refused(name, change, engine):
    facts, page = _load(name)
    change(facts)
    with pytest.raises(Refusal):
        cm.from_page(facts, page, engine)


def test_contours_keep_their_heights_apart_from_the_colour_scale(engine):
    facts, page = _load("contour_filled")
    (series,) = cm.from_page(facts, page, engine)["chart"]["model"]["series"]
    spec, mark = series["image_spec"], _contours(facts)
    assert spec["contours"]["levels"] == mark["levels"]
    assert [spec["levels"][0], spec["levels"][-1]] == mark["limits"]
    assert spec["contours"]["line"] == dict(width=0.5, color="#212121")


def _labels(facts):
    return _contours(facts)["labels"]


def _move_a_label(facts):
    _labels(facts)["items"][2]["x"] += 0.1


def _turn_a_label(facts):
    _labels(facts)["items"][2]["angle"] += 4


def _enlarge_the_labels(facts):
    _labels(facts)["size"] += 1


def _rewrite_a_label(facts):
    item = _labels(facts)["items"][2]
    for other in _labels(facts)["items"]:
        if other["level"] == item["level"]:
            other["text"] = "9"


def _close_the_gaps(facts):
    _contours(facts)["labels"] = None


@pytest.mark.parametrize(
    "change", [_move_a_label, _turn_a_label, _enlarge_the_labels, _rewrite_a_label, _close_the_gaps]
)
def test_wrong_contour_labels_are_refused(change, engine):
    facts, page = _load("contour_labels")
    change(facts)
    with pytest.raises(Refusal):
        cm.from_page(facts, page, engine)


def test_contour_labels_name_their_line_and_measure_both_sides_of_the_gap(engine):
    facts, page = _load("contour_labels")
    series = cm.from_page(facts, page, engine)["chart"]["model"]["series"]
    cuts = series[0]["image_spec"]["contours"]
    assert cuts["labels"]["fontsize"] == 10
    for item, (level, x, y, angle, before, after) in zip(
        _labels(facts)["items"], cuts["labels"]["at"], strict=True
    ):
        assert cuts["labels"]["texts"][level] == item["text"] == f"{cuts['levels'][level]:g}"
        assert (x, y, angle) == (item["x"], item["y"], item["angle"])
        assert 5 < before < 9 and 5 < after < 9


def test_contour_lines_leaving_the_plot_keep_their_full_width_at_the_frame(engine):
    facts, page = _load("contour_labels_clipped")
    chart = cm.from_page(facts, page, engine)["chart"]["model"]
    assert chart["axes"][0]["line_frame"]["trim_to_limits"] is True
    facts["marks"][0]["line"]["width"] = 1.0
    with pytest.raises(Refusal):
        cm.from_page(facts, page, engine)


def _make_it_linear(facts):
    for item in facts["marks"]:
        item.pop("color_scale", None)
    for item in facts["guides"]:
        item["scale_type"] = "linear"


def _drop_the_small_ticks(facts):
    del facts["guides"][0]["minor"]


def _move_a_small_tick(facts):
    facts["guides"][0]["minor"][3] *= 1.1


@pytest.mark.parametrize("name", ["heat_log", "heat_log_below"])
@pytest.mark.parametrize("change", [_make_it_linear, _drop_the_small_ticks, _move_a_small_tick])
def test_a_wrong_log_colour_scale_is_refused(name, change, engine):
    facts, page = _load(name)
    change(facts)
    with pytest.raises(Refusal):
        cm.from_page(facts, page, engine)


def test_a_log_colour_scale_has_no_place_for_zero(engine):
    facts, page = _load("heat_log")
    facts["marks"][0]["values"][1][1] = 0
    with pytest.raises(Refusal) as refused:
        cm.from_page(facts, page, engine)
    assert refused.value.params["what"] == "log color scale"


def test_bold_contour_labels_stay_bold(engine):
    facts, page = _load("contour_labels_bold")
    (series,) = cm.from_page(facts, page, engine)["chart"]["model"]["series"]
    assert series["image_spec"]["contours"]["labels"]["bold"] is True
    _labels(facts)["bold"] = False
    with pytest.raises(Refusal):
        cm.from_page(facts, page, engine)


def test_contours_in_a_legend_are_three_nested_rings(engine):
    facts, page = _load("contour_legend")
    (legend,) = cm.from_page(facts, page, engine)["chart"]["binding"]["legend"]
    assert [e.get("sample") for e in legend["entries"]] == ["contour", None]
    # 圈的颜色固定是色表的首、中、尾：换掉色表就对不上导出页。
    assert facts["marks"][0]["kind"] == "contours"
    facts["marks"][0]["cmap"] = facts["marks"][0]["cmap"][::-1]
    with pytest.raises(Refusal):
        cm.from_page(facts, page, engine)


def test_dashed_contours_keep_their_pen_in_the_legend(engine):
    facts, page = _load("contour_legend_dashed")
    (legend,) = cm.from_page(facts, page, engine)["chart"]["binding"]["legend"]
    assert legend["entries"][0]["sample"] == "contour"


def test_panel_letters_outside_the_plot_stay_with_their_panel(engine):
    facts, page = _load("panel_letters")
    chart = cm.from_page(facts, page, engine)["chart"]["model"]
    letters = [t for t in chart["texts"] if t["text"] in ("a", "b")]
    assert [t["data_anchor"]["axes"] for t in letters] == [a["id"] for a in chart["axes"]]
    for letter, axis in zip(letters, chart["axes"], strict=True):
        assert letter["data_anchor"]["x"] < min(axis["xlim"])


def test_a_closed_line_opens_only_under_its_label():
    square = np.array([[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]], float)
    # 断口跨过起笔的那个角：剩下的仍是一整段
    (piece,) = chartcontours._without(square, [(-1, 2)])
    assert piece[0].tolist() == [2, 0] and piece[-1].tolist() == [0, 1]
    # 断口在中间：起笔处两段接起来，也是一整段
    (piece,) = chartcontours._without(square, [(14, 16)])
    assert piece[0].tolist() == [10, 6] and piece[-1].tolist() == [10, 4]
    # 不闭合的线断成两段
    left, right = chartcontours._without(square[:3], [(4, 6)])
    assert left[-1].tolist() == [4, 0] and right[0].tolist() == [6, 0]
    # 文字比整圈还长：这条线不画
    assert chartcontours._without(square, [(-30, 30)]) == []


def test_a_gap_is_measured_from_straight_across_the_text():
    bend = np.array([[0, 0], [10, 0], [10, 10]], float)
    assert chartcontours.project(bend, (6, 3), 0) == (3, 6, 1)
    assert chartcontours.project(bend, (6, 3), 180) == (3, 6, -1)
    assert chartcontours.project(bend, (8, 3), 90) == (2, 13, 1)


def _staged(tmp_path, monkeypatch, *names):
    """不装 MATLAB 也走统一流程：``run`` 换成摆好的导出目录。"""
    out = tmp_path / "out"
    out.mkdir()
    figures = []
    for index, name in enumerate(names, 1):
        case = json.loads((_FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
        (out / f"figure{index}.json").write_text(json.dumps(case["facts"]), encoding="utf-8")
        (out / f"figure{index}.pdf").write_bytes((_FIXTURES / f"{name}.pdf").read_bytes())
        figures.append(
            dict(
                index=index,
                name=f"figure{index}",
                title=name,
                custom_background=False,
                error="",
                number=index,
                looks="x",
            )
        )
    (out / "result.json").write_text(
        json.dumps({"error": [], "figures": figures}), encoding="utf-8"
    )
    monkeypatch.setattr(cm, "run", lambda script, work, *home: out)
    script = tmp_path / "plot.m"
    script.write_text("plot(1:3)\n", encoding="utf-8")
    return script


def test_a_script_opens_through_the_shared_document(tmp_path, monkeypatch):
    script = _staged(tmp_path, monkeypatch, "image_cells", "contour_lines")
    doc = tmp_path / "doc.json"
    asked = chartdoc.open_source(script, doc)
    assert asked["code"] == "matlab_figure_choice"
    assert [f["index"] for f in asked["params"]["figures"]] == [1, 2]
    opened = chartdoc.open_source(script, doc, figure=2)
    assert opened["ok"], opened
    source = json.loads(doc.read_text(encoding="utf-8"))["source"]
    assert (source["kind"], source["figure"]) == ("matlab-script", 2)
    assert chartdoc.validate(doc)["ok"]


def test_objects_without_a_known_place_say_they_cannot_be_written(tmp_path, monkeypatch):
    script = _staged(tmp_path, monkeypatch, "contour_lines")  # 早先的样本，没记对象次序
    doc, after = tmp_path / "doc.json", tmp_path / "after.json"
    assert chartdoc.open_source(script, doc)["ok"]
    change = dict(object="axes_0.xlabel", prop="fontsize", value=15)
    said = chartdoc.edit(doc, [change], after)
    assert said["ok"], said
    assert [(r["writable"], r["reason"]) for r in said["records"]] == [
        (False, "matlab_save_unsupported")
    ]


def test_a_copy_that_comes_out_unlike_the_preview_is_not_kept(tmp_path, monkeypatch):
    """替身 ``run`` 总给出没改过的图：副本写了却没生效，必须拦下，也不留文件。"""
    script = _staged(tmp_path, monkeypatch, "tiles_located")
    doc, after, out = tmp_path / "doc.json", tmp_path / "after.json", tmp_path / "copy.m"
    assert chartdoc.open_source(script, doc)["ok"]
    change = dict(object="axes_1.ylabel", prop="text", value="N")
    said = chartdoc.edit(doc, [change], after)
    assert [(r["writable"], r["reason"]) for r in said["records"]] == [(True, "")]
    wrote = chartdoc.write_copy(after, out)
    assert wrote["code"] == "r_copy_differs" and not out.exists()
    assert wrote["params"]["fields"] == [{"object": "axes_1.ylabel", "prop": "text"}]
    assert script.read_text(encoding="utf-8") == "plot(1:3)\n"


@pytest.mark.skipif(sys.platform != "darwin", reason="MATLAB 脚本只在 macOS 沙盒里跑")
def test_a_script_can_only_write_inside_its_own_folder(tmp_path):
    work, outside = tmp_path / "work", tmp_path / "keep.txt"
    work.mkdir()
    outside.write_text("original", encoding="utf-8")
    guard = cm._write_guard(work)
    for target, allowed in ((work / "side.txt", True), (outside, False)):
        done = subprocess.run([*guard, "/bin/sh", "-c", 'echo changed > "$0"', str(target)])
        assert (done.returncode == 0) is allowed
    assert outside.read_text(encoding="utf-8") == "original"


@pytest.mark.parametrize("kind", ["none", "bwrap"])
def test_no_tested_sandbox_means_the_script_never_runs(kind, tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_MATLAB", "/bin/false")
    monkeypatch.setattr(cm.trial, "_os_sandbox_prefix", lambda work: (kind, []))
    monkeypatch.setattr(cm.chartjob, "run_owned", lambda *a, **k: pytest.fail("ran"))
    script = tmp_path / "plot.m"
    script.write_text("plot(1:3)", encoding="utf-8")
    with pytest.raises(Refusal) as refused:
        cm.run(script, tmp_path)
    assert refused.value.reason_code == "matlab_isolation_unavailable"


def test_what_the_script_said_stays_on_this_computer(tmp_path, monkeypatch):
    script = _staged(tmp_path, monkeypatch, "contour_lines")
    said = {"error": {"identifier": "a:b", "message": "private /Users/me/data.csv"}}
    (tmp_path / "out" / "result.json").write_text(json.dumps(said), encoding="utf-8")
    answer = chartdoc.open_source(script, tmp_path / "doc.json")
    assert answer["local_only"] == {"message": "private /Users/me/data.csv"}
    del answer["local_only"]
    assert answer["code"] == "matlab_script_failed"
    assert "private" not in json.dumps(answer)


def test_pages_are_read_outside_this_process_from_any_thread():
    """PDFium 不能多线程用：后台试写与前台存回同时读页，曾让整个程序崩掉。"""
    code = """
import sys
from concurrent.futures import ThreadPoolExecutor
from tavotto.mchart import paint
with ThreadPoolExecutor(4) as pool:
    pages = list(pool.map(paint.read, [sys.argv[1]] * 12))
assert all(page == pages[0] for page in pages) and pages[0]["strokes"]
assert "pypdfium2" not in sys.modules and "pypdfium2_raw" not in sys.modules
"""
    done = subprocess.run(
        [sys.executable, "-c", code, str(_FIXTURES / "contour_lines.pdf")],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert done.returncode == 0, done.stderr


def test_every_series_knows_the_object_it_came_from(engine):
    """存回按坐标区与子对象的次序认对象；次序取自真实的 MATLAB 提取结果。"""
    facts, page = _load("tiles_located")
    sources = cm.from_page(facts, page, engine)["sources"]
    assert sources["axes"] == [2, 1]  # MATLAB 从新到旧列坐标区
    assert sources["series"] == {
        "s1": {"child": 1, "type": "Line", "axes": 2},
        "s2": {"child": 1, "type": "Bar", "axes": 1},
    }


def test_a_dark_page_is_refused(engine):
    facts, page = _load("tiles_located")
    with pytest.raises(Refusal) as refused:
        cm.from_page(facts, dict(page, backdrop=[0, 0, 0, 255]), engine)
    assert refused.value.params["what"] == "page_background"


@pytest.mark.parametrize(
    ("name", "series", "along"), [("bars_grouped_gap", 0, "y"), ("bars_horizontal_gap", 0, "x")]
)
def test_a_bar_without_a_height_keeps_its_row(engine, name, series, along):
    model = cm.from_page(*_load(name), engine)["chart"]["model"]
    bar = model["series"][series]
    assert bar["missing_rows"] == "break"
    assert model["dataset"]["columns"][bar[along]][1] == ""
    # 没有缺值的那一组不带这个键
    assert all("missing_rows" not in other for other in model["series"][1:])


def test_bars_on_a_log_axis_reach_the_axis_floor_or_their_own_base(engine):
    bars = {}
    for name in ("bars_log", "bars_log_base"):
        model = cm.from_page(*_load(name), engine)["chart"]["model"]
        bar = bars[name] = model["series"][0]
        assert model["axes"][0]["yscale"] == "log"
    # 柱底就是轴底：不另记基线，改范围时跟着轴底走
    assert "baseline_column" not in bars["bars_log"]
    assert model["dataset"]["columns"][bar["baseline_column"]] == [1, 1, 1]


def test_a_gap_in_a_stack_leaves_the_layers_above_in_place(engine):
    model = cm.from_page(*_load("bars_stacked_gap"), engine)["chart"]["model"]
    columns = model["dataset"]["columns"]
    spans = [(columns.get(s.get("baseline_column")), columns[s["y"]]) for s in model["series"]]
    assert spans == [(None, [3, "", 5]), ([3, 0, 5], [5, 4, 6]), ([5, 4, ""], [6, 6, ""])]


def test_a_missing_axis_title_brings_the_style_it_will_be_written_in(engine):
    from tavotto import chartdoc

    opened = cm.from_page(*_load("axis_title_missing"), engine)
    assert opened["chart"]["model"]["axes"][0]["xlabel"] == ""
    edits = [e for e in opened["overrides"] if e["gid"] == "axes_0.xlabel"]
    style = {e["prop"]: e["value"] for e in edits}
    # 名义 12.1 磅，MATLAB 导出时取到 12
    assert style == {"fontsize": 12.0, "color": "#212121", "weight": "normal"}
    # 没有文字的标题不在清单里，不当成样式没生效；别的对象照样要核对
    empty = {"manifest": {"elements": []}}
    assert chartdoc._unapplied(edits, empty, ["axes_0.xlabel"]) == []
    assert len(chartdoc._unapplied(edits, empty, ["axes_1.xlabel"])) == 3


def _series(name, engine):
    model = cm.from_page(*_load(name), engine)["chart"]["model"]
    return model["series"], model["dataset"]["columns"]


def test_equal_histogram_bars_may_be_one_block_in_the_source(engine):
    (bar,), columns = _series("histogram_even_bins", engine)
    assert columns[bar["y"]] == [20, 21, 21, 20, 20, 21, 21, 20, 22, 14]
    assert bar["style"]["fill_opacity"] == 0.6  # 改颜色时透明度留着


def test_joining_bars_does_not_hide_a_wrong_height():
    facts, page = _load("histogram_even_bins")
    (bar,) = _bars(facts)
    bar["top"][2] -= 1  # 与左邻不再等高：来源那一整块就对不上了
    with pytest.raises(Refusal) as refused:
        with chartjob.project() as folder:
            cm.from_page(facts, page, chartrender.engine_identity(folder))
    assert refused.value.reason_code == "matlab_picture_mismatch"


def test_a_filled_band_has_two_edges_over_one_x(engine):
    bands, columns = _series("fill_bands", engine)
    band = bands[0]
    assert (band["kind"], band["style"]["alpha"]) == ("band", 0.251)
    assert columns[band["x"]] == list(range(1, 11))
    assert columns[band["y"]] == [x + 1 for x in range(1, 11)]
    assert columns[band["y2"]] == [x - 1 for x in range(1, 11)]
    span, columns = _series("fill_span", engine)
    assert [columns[span[0][k]] for k in ("x", "y", "y2")] == [[3, 5], [100, 100], [0, 0]]


def test_other_filled_shapes_stay_polygons(engine):
    (shape,), columns = _series("fill_triangle", engine)
    assert shape["region"] == {"shape": "polygon"}
    assert [columns[shape[k]] for k in "xy"] == [[1, 2, 3], [1, 3, 1]]
    # 填色半透明、描边不透明：描边另是一条闭合的线
    fill, edge = _series("fill_translucent_edge", engine)[0]
    assert (fill["kind"], edge["kind"], edge["missing_rows"]) == ("region", "line", "close")


def test_each_stem_is_its_own_stroke(engine):
    series, columns = _series("stem", engine)
    stems = next(s for s in series if s.get("missing_rows") == "break")
    assert columns[stems["y"]] == [0, -1, "", 0, 3, "", 0, 2, "", 0, -5]


def test_jittered_points_are_kept_where_they_were_drawn(engine):
    (points,), columns = _series("scatter_swarm", engine)
    xs, ys = columns[points["x"]], columns[points["y"]]
    assert ys == [*(x % 6 for x in range(1, 16)), *(2 + x % 7 for x in range(1, 16))]
    assert len(set(xs)) > 10 and all(abs(x - 1 - (row >= 15)) < 0.5 for row, x in enumerate(xs))
    assert points["style"]["alpha"] == 0.502  # 半透明填色
    (points,), columns = _series("scatter_swarm_log", engine)  # 对数轴上数值不变
    assert columns[points["y"]] == pytest.approx([10 ** (x % 7 / 2) for x in range(1, 41)])


def test_translucent_markers_need_one_opacity():
    spot = dict(marker="o", size=6, face="#FF000066", edge="#000000FF", edge_width=0.5)
    with pytest.raises(Refusal) as refused:
        build._marker(spot)
    assert refused.value.params == {"what": "marker_transparency"}
    assert build._marker(spot | {"edge": None})["alpha"] == 0.4


def test_a_category_axis_is_left_out_of_the_saved_range(engine):
    from tavotto.mchart import writeback

    sources = cm.from_page(*_load("bars_categories"), engine)["sources"]
    assert sources["units"] == [{"x": ["category", ""]}]
    found = dict(target="ax(1)", name="YLim", value="[0 9]", also=[("XLim", "[0 4]")])
    writeback._in_units("axes_0", "ylim", found, sources)
    assert (found["value"], found["also"]) == ("[0 9]", [])
    found = dict(target="ax(1)", name="XLim", value="[0 4]", also=[])
    writeback._in_units("axes_0", "xlim", found, sources)
    assert found == {"reason": "matlab_save_unsupported"}


def _wrong_cell(grid):
    grid["values"][40][40] += 0.5


def _shifted_cells(grid):  # 整张图挪四分之一格
    grid["x_edges"] = [x + 0.25 for x in grid["x_edges"]]


@pytest.mark.parametrize("damage", [None, _wrong_cell, _shifted_cells])
def test_small_cells_are_compared_one_by_one(engine, damage):
    facts, page = _load("cells_fine")
    if damage is None:
        (cells,) = cm.from_page(facts, page, engine)["chart"]["model"]["series"]
        assert cells["image_spec"]["extent"] == [1, 80, 1, 80]
        return
    facts = copy.deepcopy(facts)
    damage(next(m for m in facts["marks"] if m["kind"] == "grid"))
    with pytest.raises(Refusal) as refused:
        cm.from_page(facts, page, engine)
    assert refused.value.reason_code == "matlab_picture_mismatch"
