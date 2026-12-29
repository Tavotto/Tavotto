"""A series colour edit leaves its fill opacity on the bars and the legend sample."""

from tavotto.engine import chartprofile, svgchart
from tavotto.rendercore.svgcheck import parse_svg, strip_matplotlib_doctype
from tests.test_chart_model import legend_item
from tests.test_chart_series import BAR_FRAME, scaffold_model


def test_only_the_recoloured_bar_sample_needs_the_opacity_refinement():
    model = scaffold_model()
    (bar,) = model["series"]
    del bar["yerr"]
    bar["style"]["fill_opacity"] = 0.5
    entry = dict(index=0, series=bar["id"], label="four bars", sample="series_style")
    legend = legend_item(entries=[entry], key_background=dict(color="#EBEBEB", inset=0.1))
    patch = dict(gid="axes_0.barseries_0", prop="facecolor", value="#34785B")

    def render(patches, former=()):
        return svgchart.scaffold_fragment(
            model,
            BAR_FRAME,
            render_profile=chartprofile.NATIVE_PROFILE,
            patches=patches,
            legend=[legend],
            former_looks=former,
        )

    def opacities(view):
        svg = parse_svg(strip_matplotlib_doctype(view["fragment"]))
        styles = [p.get("style", "") for p in svg.findall(".//{*}path")]
        return ["fill-opacity: 0.5" in s for s in styles if "fill: #34785b" in s]

    edited = render([patch])
    assert opacities(edited) == [True] * 5
    former = ["bar_key_opacity"]
    assert former in edited["archive_looks"]
    assert opacities(render([patch], former)) == [True] * 4 + [False]
    assert render([])["fragment"] == render([], former)["fragment"]
