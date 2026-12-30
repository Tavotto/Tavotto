"""A grid legend uses live labels and live source artists, including composite keys."""

import re

import pytest

from tavotto.engine import chartmodel, chartprofile, svgchart
from tavotto.rendercore.svgcheck import parse_svg, strip_matplotlib_doctype
from tests.test_chart_model import legend_item, minimal_model
from tests.test_chart_series import BAR_FRAME


def _legend(entries):
    return legend_item(
        rect=[5, 5, 240, 100],
        axes="ax1",
        key_background=dict(color="#EBEBEB", inset=0),
        entries=entries,
        grid_layout=dict(
            widths=[20] * len(entries),
            heights=[15],
            by_row=True,
            gap=[3.25, 1],
            padding=[0] * 4,
            direction="horizontal",
            spacing=8,
            align=[0.5, 0.5],
            position=[0, 1],
            justify=[0, 1],
            box_padding=[0] * 4,
        ),
    )


def _key(model, legend, *patches):
    model["axes"][0].update(rect=[31, 21, 232, 160], xlim=[-0.5, 2.5], ylim=[-0.5, 4.5])
    chartmodel.validate_legend_spec([legend], model)
    view = svgchart.scaffold_fragment(
        model,
        BAR_FRAME,
        render_profile=chartprofile.NATIVE_PROFILE,
        patches=list(patches),
        legend=[legend],
    )
    svg = parse_svg(strip_matplotlib_doctype(view["fragment"]))
    return svg.find(".//*[@id='axes_0.legend']")


@pytest.mark.parametrize("inset", [0, 0.1])
def test_band_and_line_share_the_cell_and_follow_their_own_styles(inset):
    model = minimal_model()
    (line,) = model["series"]
    model["dataset"]["columns"]["upper"] = [1, 3, 4.5]
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    fill = dict(facecolor="#807744", alpha=0.35, edgecolor="none", linewidth=0)
    model["series"].insert(
        0, dict(line, kind="band", id="band", node="band", y2="upper", style=fill)
    )
    legend = _legend([dict(index=0, series="band", label="interval", overlay=["s1"])])
    legend["key_background"]["inset"] = inset
    patch = dict(gid="axes_0.lines_0", prop="color", value="#346293")
    for args, colour in [((), "#1f77b4"), ((patch,), "#346293")]:
        group = _key(model, legend, *args)
        paths = group.findall(".//{*}path")
        assert "#807744" in paths[-2].get("style") and "0.35" in paths[-2].get("style")
        left = float(paths[-2].get("d").split()[1])
        cell = float(paths[-3].get("d").split()[1])
        assert (left > cell) if inset else left == cell
        assert colour in paths[-1].get("style")
        x0, y0, x1, y1 = map(float, re.findall(r"-?\d+(?:\.\d+)?", paths[-1].get("d")))
        assert x1 - x0 == pytest.approx(16)
        assert y1 == y0


def test_a_text_edit_only_moves_keys_after_its_column():
    model = minimal_model()
    model["series"].append(dict(model["series"][0], id="s2", node="line2d_14"))
    legend = _legend([dict(index=i, series=f"s{i + 1}", label="abc") for i in range(2)])

    def positions(*args):
        group = _key(model, legend, *args)
        return [
            float(n.get("d").split()[1])
            for n in group.findall(".//{*}path")
            if "#ebebeb" in n.get("style", "")
        ]

    x1, x2 = positions()
    a, b = positions(dict(gid="axes_0.legend.texts_0", prop="text", value="a much longer name"))
    assert a == x1 and b > x2 + 30


def test_explicit_key_paint_wins_over_source_colour_and_can_be_undone():
    model = minimal_model()
    entry = dict(index=0, series="s1", label="sample", sample_style={"color": "#885533"})
    legend = _legend([entry])
    patch = dict(gid="axes_0.lines_0", prop="color", value="#204D9A")

    def stroke(*edits):
        key = _key(model, legend, *edits)
        return key.findall(".//{*}path")[-1].get("style")

    assert "#885533" in stroke()
    assert stroke(patch) == stroke()
    del entry["sample_style"]
    assert "#204d9a" in stroke(patch)
    assert "#1f77b4" in stroke()
