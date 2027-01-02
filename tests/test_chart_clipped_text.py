"""Clipping a data label is independent of the application supplying the chart."""

import pytest

from tavotto import chartdoc
from tavotto.engine import chartmodel, chartprofile, svgchart
from tavotto.rendercore.svgcheck import parse_svg, strip_matplotlib_doctype
from tests.test_chart_series import BAR_FRAME, scaffold_model


def _model():
    model = scaffold_model()
    model["texts"] = [
        dict(
            id="number",
            node="number",
            data_anchor=dict(axes="ax1", x=1, y=34),
            x=0,
            y=0,
            text="25",
            fontsize=14,
            color="#9C4221",
        )
    ]
    return model


def _draw(model, *patches):
    chartmodel.validate_model(model)
    return svgchart.scaffold_fragment(
        model, BAR_FRAME, render_profile=chartprofile.NATIVE_PROFILE, patches=list(patches)
    )


def test_clipping_uses_live_axes_without_changing_unclipped_labels():
    model = _model()
    label = model["texts"][0]
    ordinary = _draw(model)["fragment"]
    label["clip_to_axes"] = False
    assert _draw(model)["fragment"] == ordinary
    label["clip_to_axes"] = True
    for box in ([45, 20, 230, 170], [35, 36, 210, 120]):
        model["axes"][0]["rect"] = box
        drawing = _draw(
            model,
            dict(gid="fig.texts_0", prop="pos_data", value=[2.5, 35]),
            dict(gid="fig.texts_0", prop="fontsize", value=21),
        )
        root = parse_svg(strip_matplotlib_doctype(drawing["fragment"]))
        group = root.find(".//*[@id='fig.texts_0']")
        node = group.find(".//{*}text")
        assert node.text == "25" and float(node.get("y")) == pytest.approx(box[1])
        (ref,) = [e.get("clip-path") for e in group.iter() if e.get("clip-path")]
        rect = root.find(f".//*[@id='{ref[5:-1]}']/{{*}}rect")
        assert [float(rect.get(k)) for k in ("x", "y", "width", "height")] == pytest.approx(box)


def test_label_position_has_to_be_measured_on_the_actual_text():
    edit = dict(gid="fig.texts_0", prop="pos_data", value=[2.5, 31.5])
    view = _draw(_model(), edit)
    assert not chartdoc._unapplied([edit], view)
    positions = view["facts"]["text_data_positions"]
    positions["unrelated"] = positions.pop("number")
    assert chartdoc._unapplied([edit], view) == ["fig.texts_0.pos_data"]
    positions["number"] = [2.5001, 31.5]
    assert chartdoc._unapplied([edit], view) == ["fig.texts_0.pos_data"]


@pytest.mark.parametrize("clip", [False, True])
def test_rotating_a_moved_label_keeps_its_baseline_anchor(clip):
    model = _model()
    model["texts"][0].update(x=13, y=-7, rotation_mode="anchor")
    if clip:
        model["texts"][0]["clip_to_axes"] = True
    move = dict(gid="fig.texts_0", prop="pos_data", value=[2.5, 31.5])
    centre = dict(gid="fig.texts_0", prop="ha", value="center")
    for angle in (0, 90, -20, -180, 180):
        turn = dict(gid="fig.texts_0", prop="rotation", value=angle)
        view = _draw(model, move, centre, turn)
        root = parse_svg(strip_matplotlib_doctype(view["fragment"]))
        node = root.find(".//*[@id='fig.texts_0']//{*}text")
        assert "text-anchor: middle" in node.get("style")
        if not angle:
            x, y = node.get("x"), node.get("y")
        assert (node.get("x"), node.get("y")) == (x, y)
        assert node.get("transform") == f"rotate(-{angle % 360} {x} {y})"
        measured = chartdoc._fields(view["manifest"])["fig.texts_0"]["rotation"]
        assert measured == (180 if angle == -180 else angle)
        assert not chartdoc._unapplied([move, centre, turn], view)
        assert chartdoc._unapplied([dict(turn, value=angle + 1)], view) == ["fig.texts_0.rotation"]


def test_labels_without_rotation_mode_keep_original_readback():
    turn = dict(gid="fig.texts_0", prop="rotation", value=-20)
    view = _draw(_model(), turn)
    assert chartdoc._fields(view["manifest"])["fig.texts_0"]["rotation"] == 340
    assert chartdoc._unapplied([turn], view) == ["fig.texts_0.rotation"]
    turn["value"] = -180
    assert chartdoc._unapplied([turn], _draw(_model(), turn)) == ["fig.texts_0.rotation"]
