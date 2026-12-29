"""Origin paints an eighth of the text size around a legend box whose record asks for it."""

import re
from pathlib import Path
from xml.etree import ElementTree

import pytest
from matplotlib import font_manager

from tavotto import app, svgscene
from tavotto.engine import chartmanifest, chartprofile, originchart, originreplay, svgchart

FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"
ENGINE = dict(tavotto="test", matplotlib="test", numpy="test")


def _legend(name, page, **options):
    result = originchart.import_page((FIXTURES / name).read_bytes(), ENGINE, page=page, **options)
    model = next(part for part in result if isinstance(part, dict) and "model" in part)
    return model["binding"]["legend"][0], result[2]


@pytest.mark.parametrize(
    ("name", "page", "margin"),
    [
        ("ErrorRectangle.opju", "Graph2", 0.125),
        ("StackedBarMap.opju", "Graph1", 0.125),
        # This key stores no space around its box.
        ("ellipse.opju", "Graph1", None),
    ],
)
def test_a_saved_row_box_takes_the_margin_its_record_states(name, page, margin):
    assert _legend(name, page)[0].get("frame_outset") == margin


def test_the_margin_keeps_the_saved_top_left_corner():
    legend, edits = _legend("ErrorRectangle.opju", "Graph2")
    before, plain = _legend("ErrorRectangle.opju", "Graph2", native_key_margins=False)
    assert "frame_outset" not in before
    size = next(
        e["value"] for e in edits if e["gid"].endswith("legend") and e["prop"] == "fontsize"
    )
    frame = dict(w_pt=771.84, h_pt=590.76)

    def fitted(row, patches):
        element = {"axes_0.legend": {"bbox": [0, 0, 0.05, 0.03]}}
        box = originchart.LegendBox(
            record=(0, 0),
            left=0,
            right=0,
            top=0,
            bottom=0,
            unit_pt=0.12,
            page_width=6432,
            page_height=4923,
            top_fraction=0,
            anchor_corner=None,
            font_scaled=False,
        )
        out = originchart.fit_legend(row, patches, lambda: element, frame, box, "axes_0.legend")
        return next(e["value"] for e in out if e["prop"] == "loc_frac")

    shifted = fitted(legend, edits)
    saved = fitted(before, plain)
    assert [shifted[0] - saved[0], shifted[1] - saved[1]] == pytest.approx(
        [size / 8 / frame["w_pt"], size / 8 / frame["h_pt"]]
    )


@pytest.mark.parametrize("margins", [True, False])
def test_a_saved_panel_is_reread_with_the_margin_it_was_saved_with(margins):
    raw = (FIXTURES / "ErrorRectangle.opju").read_bytes()
    result = originchart.import_page(raw, ENGINE, page="Graph2", native_key_margins=margins)
    chart = next(part for part in result if isinstance(part, dict) and "model" in part)
    options = originreplay.archive_options(chart, chart["model"])
    assert options["native_key_margins"] is margins


@pytest.mark.parametrize("margins", [True, False])
def test_a_saved_marker_only_group_key_is_reread_with_the_margin_it_was_saved_with(margins):
    raw = (FIXTURES / "Schoeller.opju").read_bytes()
    result = originchart.import_page(raw, ENGINE, page="Graph3", native_key_margins=margins)
    chart = next(part for part in result if isinstance(part, dict) and "model" in part)
    [legend] = chart["binding"]["legend"]
    assert legend.get("frame_outset") == (0.125 if margins else None)
    options = originreplay.archive_options(chart, chart["model"])
    assert options["native_key_margins"] is margins


def test_an_attached_key_keeps_its_margin_inside_the_attached_corner():
    # Origin's painted frame, not the text box, meets the corner the key hangs from.
    source, chart, edits, _ = originchart.import_page(
        (FIXTURES / "Tripartite.opju").read_bytes(), ENGINE, page="Graph1"
    )
    legend = chart["binding"]["legend"]
    assert legend[0]["anchor"] == "upper right"
    drawn = svgchart.scaffold_fragment(
        chart["model"],
        app._chart_source_frame(source, svgscene.scene_inventory(source)),
        patches=edits,
        render_profile=chartprofile.NATIVE_PROFILE,
        legend=legend,
    )
    group = ElementTree.fromstring(drawn["fragment"]).find(".//*[@id='axes_0.legend']")
    frame = group.find(".//{*}path").get("d")
    xs, ys = zip(*((float(x), float(y)) for x, y in re.findall(r"([-\d.]+) ([-\d.]+)", frame)))
    left, top, width, _ = legend[0]["rect"]
    assert (max(xs), min(ys)) == pytest.approx((left + width, top), abs=0.1)


@pytest.mark.parametrize(
    ("name", "page", "drop", "ink"),
    [
        # A line or symbol row sits on the font's whole line.
        ("ErrorRectangle.opju", "Graph2", True, None),
        ("Tripartite.opju", "Graph1", True, None),
        # Names stand on the same line beside the smaller keys of mixed columns.
        ("ColumnLine.opju", "Graph1", True, None),
        ("StackedBarMap.opju", "Graph1", True, None),
        # A sample beside a name is as high as the font's line, not the row.
        ("StackedColMultiP.opju", "Graph1", False, originchart._SAMPLE_INK),
    ],
)
def test_row_keys_sit_and_fill_as_origin_draws_them(name, page, drop, ink):
    legend = _legend(name, page)[0]
    assert legend.get("row_offset") == (list(originchart._ROW_BOX_OFFSET) if drop else None)
    assert legend.get("sample_ink") == ink


def test_a_shorter_sample_keeps_its_centre():
    source, chart, edits, _ = originchart.import_page(
        (FIXTURES / "StackedColMultiP.opju").read_bytes(), ENGINE, page="Graph1"
    )

    def sample(legend):
        drawn = svgchart.scaffold_fragment(
            chart["model"],
            app._chart_source_frame(source, svgscene.scene_inventory(source)),
            patches=edits,
            render_profile=chartprofile.NATIVE_PROFILE,
            legend=legend,
        )
        group = ElementTree.fromstring(drawn["fragment"]).find(".//*[@id='axes_0.legend']")
        path = group.findall(".//{*}path")[1].get("d")
        ys = [float(y) for _, y in re.findall(r"([-\d.]+) ([-\d.]+)", path)]
        return max(ys) - min(ys), (max(ys) + min(ys)) / 2

    [legend] = chart["binding"]["legend"]
    drawn = sample([legend])
    full = sample([{k: v for k, v in legend.items() if k != "sample_ink"}])
    assert drawn == pytest.approx((full[0] * originchart._SAMPLE_INK, full[1]), abs=0.01)


@pytest.mark.parametrize(
    ("name", "page", "boxed"),
    [
        ("Tripartite.opju", "Graph1", True),
        ("StackedBarMap.opju", "Graph1", True),
        # A region key keeps its symbol size.
        ("ErrorRectangle.opju", "Graph2", False),
    ],
)
def test_row_box_samples_are_drawn_at_the_native_size(name, page, boxed):
    box = _legend(name, page)[0].get("sample_box")
    assert box == (list(originchart._ROW_BOX_SAMPLE_BOX) if boxed else None)


def test_a_sample_follows_the_line_of_the_face_its_name_is_set_in():
    source, chart, edits, _ = originchart.import_page(
        (FIXTURES / "StackedColMultiP.opju").read_bytes(), ENGINE, page="Graph1"
    )

    def height(family):
        patches = [e for e in edits if e["prop"] != "fontfamily"] + [
            dict(gid=f"axes_0.legend.texts_{i}", prop="fontfamily", value=family) for i in range(3)
        ]
        drawn = svgchart.scaffold_fragment(
            chart["model"],
            app._chart_source_frame(source, svgscene.scene_inventory(source)),
            patches=patches,
            render_profile=chartprofile.NATIVE_PROFILE,
            legend=chart["binding"]["legend"],
        )
        group = ElementTree.fromstring(drawn["fragment"]).find(".//*[@id='axes_0.legend']")
        path = group.findall(".//{*}path")[1].get("d")
        ys = [float(y) for _, y in re.findall(r"([-\d.]+) ([-\d.]+)", path)]
        return max(ys) - min(ys)

    # DejaVu Sans ships with the plot library: its line is 1.164 em.
    face = Path(font_manager.findfont("DejaVu Sans", fallback_to_default=False))
    line = sum(chartmanifest.line_metrics((str(face), 0)))
    assert line == pytest.approx(1.164, abs=0.001)
    em = 22
    assert height("DejaVu Sans") == pytest.approx(1.09 * line / 1.33 * em, abs=0.2)


@pytest.mark.parametrize(
    ("name", "page"), [("LogLog.opju", "Graph2"), ("glStackedLineSymb.opju", "Graph1")]
)
def test_a_row_box_that_paints_nothing_takes_no_margin(name, page):
    # The record asks for a margin, but neither pen nor brush draws a box.
    legend, edits = _legend(name, page)
    assert "frame_outset" not in legend
    assert {e["value"] for e in edits if e["prop"] == "frameon"} == {False}
    saved, _ = _legend(name, page, native_bare_keys=False)
    assert saved["frame_outset"] == 0.125


def test_names_beside_mixed_column_keys_stand_on_the_same_line_of_the_font():
    legend, _ = _legend("ColumnLine.opju", "Graph1")
    assert legend["row_offset"] == list(originchart._ROW_BOX_OFFSET)
    # 记录里带缩小值的柱形色块按 Origin 2027 导出的尺寸画。
    assert legend["sample_box"] == list(originreplay.REDUCED_KEY_SAMPLE_BOX)
    saved, _ = _legend("ColumnLine.opju", "Graph1", native_mixed_rows=False, native_bare_keys=False)
    assert "row_offset" not in saved and saved["frame_outset"] == 0.125


@pytest.mark.parametrize("current", [True, False])
@pytest.mark.parametrize(
    ("name", "page"), [("LogLog.opju", "Graph2"), ("ColumnLine.opju", "Graph1")]
)
def test_a_saved_bare_key_is_reread_the_way_it_was_saved(name, page, current):
    former = dict(native_bare_keys=False, native_mixed_rows=False, native_framed_outset=False)
    options = {} if current else former
    result = originchart.import_page((FIXTURES / name).read_bytes(), ENGINE, page=page, **options)
    chart = next(part for part in result if isinstance(part, dict) and "model" in part)
    reread = originchart.import_page(
        (FIXTURES / name).read_bytes(),
        ENGINE,
        page=page,
        **originreplay.archive_options(chart, chart["model"]),
    )
    again = next(part for part in reread if isinstance(part, dict) and "model" in part)
    assert again["binding"]["legend"] == chart["binding"]["legend"]
    assert reread[2] == result[2]


def test_a_box_drawn_unscaled_is_its_saved_rectangle_over_the_scale():
    legend, edits = _legend("Delaunay.opju", "Graph2")
    font = next(
        e["value"] for e in edits if e["gid"] == "axes_0.legend" and e["prop"] == "fontsize"
    )
    top = legend["row_padding"]["painted"][1]
    assert top == originchart._ROW_LINE_PAD_EM
    # Layer scale 1.4: what the record saved is one whole line of its 13 pt.
    assert legend["rect"][3] / 1.4 / font == pytest.approx(top + 0.716 + 0.207, abs=0.02)
    saved, _ = _legend("Delaunay.opju", "Graph2", native_unscaled_box=False)
    assert "row_padding" not in saved


def test_reduced_column_keys_are_drawn_as_wide_and_high_as_origin_exports_them():
    source, chart, edits, _ = originchart.import_page(
        (FIXTURES / "ColumnLine.opju").read_bytes(), ENGINE, page="Graph1"
    )
    drawn = svgchart.scaffold_fragment(
        chart["model"],
        app._chart_source_frame(source, svgscene.scene_inventory(source)),
        patches=edits,
        render_profile=chartprofile.NATIVE_PROFILE,
        legend=chart["binding"]["legend"],
    )
    group = ElementTree.fromstring(drawn["fragment"]).find(".//*[@id='axes_0.legend']")
    path = group.findall(".//{*}path")[1].get("d")
    points = [(float(x), float(y)) for x, y in re.findall(r"([-\d.]+) ([-\d.]+)", path)]
    xs, ys = zip(*points, strict=True)
    em = 22
    assert max(xs) - min(xs) == pytest.approx(1.76 * em, abs=0.2)
    assert max(ys) - min(ys) == pytest.approx(0.78 * em, abs=0.2)


def test_a_panel_saved_with_the_larger_column_key_is_still_reread_as_mixed_rows():
    result = originchart.import_page((FIXTURES / "ColumnLine.opju").read_bytes(), ENGINE)
    chart = next(part for part in result if isinstance(part, dict) and "model" in part)
    saved = {**chart, "binding": {**chart["binding"]}}
    saved["binding"]["legend"] = [
        {k: v for k, v in leg.items() if k != "sample_box"} for leg in chart["binding"]["legend"]
    ]
    for stored in (chart, saved):
        assert originreplay.archive_options(stored, stored["model"])["native_mixed_rows"]


def test_a_panel_saved_before_the_reduced_column_key_is_reread_without_it():
    """旧面板的图例没有缩小色块尺寸；重读多出它，没改过的面板就存不回去。"""
    raw = (FIXTURES / "ColumnLine.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(raw, ENGINE, page="Graph1")
    legends = [
        {k: v for k, v in leg.items() if k != "sample_box"} for leg in chart["binding"]["legend"]
    ]
    saved = {**chart, "binding": {**chart["binding"], "legend": legends}}
    _, reread, _, _ = originchart.import_page(
        raw, ENGINE, page="Graph1", **originreplay.archive_options(saved, saved["model"])
    )
    assert reread["binding"]["legend"] == legends
