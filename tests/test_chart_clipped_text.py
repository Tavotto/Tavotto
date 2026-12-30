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
