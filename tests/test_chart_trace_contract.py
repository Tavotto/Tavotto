"""Native edits to irregular ticks, stroke profiles and superimposed keys."""

import xml.etree.ElementTree as ET

from tavotto.engine import chartprofile, svgchart
from tests.test_chart_native import native, setup_chart


def _patch(gid, prop, value):
    return dict(gid=gid, prop=prop, value=value)


def test_fixed_locations_keep_labels_on_zoom_and_yield_to_entered_intervals():
    _, model, _, frame = setup_chart()
    axis = model["axes"][0]
    axis["fixed_ticks"] = {
        "x": {
            "major": [
                dict(value=0, label="First"),
                dict(value=0.3, label="Peak"),
                dict(value=1, label="Last"),
            ],
            "minor": [0.15, 0.65],
        }
    }
    original = native(model, frame)["fragment"]
    assert all(word in original for word in (b"First", b"Peak", b"Last"))
    zoom = native(model, frame, [_patch("axes_0", "xlim", [0.15, 0.75])])["fragment"]
    assert b"Peak" in zoom and b"First" not in zoom and b"Last" not in zoom
    edits = [
        _patch("axes_0.xticks", "major_mode", "step"),
        _patch("axes_0.xticks", "major_step", 0.25),
    ]
    spaced = native(model, frame, edits)["fragment"]
    assert b"Peak" not in spaced and b"First" not in spaced
    assert b">0.25<" in spaced and b">0.75<" in spaced
    assert native(model, frame)["fragment"] == original


def test_solid_and_dashed_caps_follow_their_own_pen():
    _, model, _, frame = setup_chart()
    model["series"][0].update(
        line_cap="round",
        line_join="bevel",
        dash_stroke=dict(patterns={"--": [3, 4]}, capstyle="projecting"),
    )
    gid = "axes_0.lines_0"

    def style(patches):
        root = ET.fromstring(native(model, frame, patches)["fragment"])
        return root.find(f".//*[@id='{gid}']/{{*}}path").get("style")

    solid = style([])
    assert "stroke-linecap: round" in solid and "stroke-linejoin: bevel" in solid
    dashed = style([_patch(gid, "linestyle", "--")])
    assert "stroke-linecap: square" in dashed and "stroke-dasharray: 9,12" in dashed


def test_overlay_repaints_each_series_and_stays_while_either_one_is_visible():
    _, model, _, frame = setup_chart()
    model["series"][1].update(
        kind="scatter",
        style=dict(marker="^", markersize=6, color="#0000FF"),
        marker_geometry=[dict(shape="^", width=1, height=1, offset_y=0, stroke_join="round")],
    )
    item = dict(
        id="pair",
        node="guide",
        rect=[58, 10, 32, 12],
        follow_visibility=True,
        entries=[dict(index=0, series="s1", overlay=["s2"], label="Pair")],
    )

    def key(*patches):
        result = svgchart.scaffold_fragment(
            model,
            frame,
            render_profile=chartprofile.NATIVE_PROFILE,
            legend=[item],
            patches=list(patches),
        )
        root = ET.fromstring(result["fragment"])
        legend = root.find(".//*[@id='axes_0.legend']")
        return ET.tostring(legend, encoding="unicode") if legend is not None else ""

    line, marker = "axes_0.lines_0", "axes_0.lines_1"
    base = key()
    assert base.index("#ff0000") < base.index("#0000ff")
    edited = key(_patch(line, "linewidth", 5), _patch(marker, "color", "#556677"))
    assert "stroke-width: 5" in edited and "#556677" in edited and "#0000ff" not in edited
    points_only = key(_patch(line, "visible", False))
    assert "#ff0000" not in points_only and "#0000ff" in points_only
    line_only = key(_patch(marker, "visible", False))
    assert "#ff0000" in line_only and "#0000ff" not in line_only
    assert "Pair" not in key(_patch(line, "visible", False), _patch(marker, "visible", False))


def test_changing_opacity_composites_only_distinct_runs_independently():
    from tavotto.engine import chartmodel

    _, model, _, frame = setup_chart()
    series = model["series"][0]
    series.update(x="visits", missing_rows="break")
    model["dataset"]["columns"].update(
        visits=[0.1, 0.9, 0.1, "", 0.1, 0.9],
        y1=[0.2, 0.8, 0.2, "", 0.2, 0.8],
    )
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    gid = "axes_0.lines_0"

    def paths(*patches):
        root = ET.fromstring(native(model, frame, list(patches))["fragment"])
        return root.findall(f".//*[@id='{gid}']/{{*}}path")

    translucent = _patch(gid, "alpha", 0.5)
    assert len(paths(translucent)) == 1
    series["separate_strokes"] = True
    assert len(paths()) == 1
    assert [p.get("d").count("L") for p in paths(translucent)] == [2, 1]
    dashed = paths(translucent, _patch(gid, "linestyle", "--"))
    assert len(dashed) == 2 and all("stroke-dasharray" in p.get("style") for p in dashed)
