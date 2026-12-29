"""A series colour edit leaves its fill opacity on the bars and the legend sample."""

from tavotto.engine import chartprofile, svgchart
from tavotto.rendercore.svgcheck import parse_svg, strip_matplotlib_doctype
from tests.test_chart_model import legend_item, minimal_model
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


def test_a_point_over_a_bar_swatch_follows_its_own_colour_and_visibility():
    model = minimal_model()
    model["axes"][0].update(rect=[31, 21, 232, 160], xlim=[-0.5, 2.5], ylim=[-0.5, 4.5])
    (bar,) = model["series"]
    bar.update(kind="bar", style=dict(facecolor="#326296", fill_opacity=0.5))
    point = dict(color="#BD4730", marker="o", markersize=6)
    model["series"].append(dict(bar, id="s2", node="points", kind="scatter", style=point))
    entry = dict(index=0, series="s1", label="pair", sample="series_style", overlay=["s2"])
    legend = legend_item(
        entries=[entry], rect=[180, 30, 70, 40], key_background=dict(color="#EBEBEB", inset=0.1)
    )

    def key(*patches):
        view = svgchart.scaffold_fragment(
            model,
            BAR_FRAME,
            render_profile=chartprofile.NATIVE_PROFILE,
            patches=list(patches),
            legend=[legend],
        )
        svg = parse_svg(strip_matplotlib_doctype(view["fragment"]))
        cell = next(e for e in svg.iter() if e.get("id") == "axes_0.legend")
        paints = []
        for node in cell.iter():
            style = dict(
                s.strip().split(": ", 1) for s in node.get("style", "").split(";") if ": " in s
            )
            if (fill := style.get("fill", "")).startswith("#") and fill != "#ffffff":
                paints.append((fill, style.get("fill-opacity")))
        return paints

    group, dots = "axes_0.barseries_0", "axes_0.lines_0"
    backing, swatch, dot = ("#ebebeb", None), ("#326296", "0.5"), ("#bd4730", None)
    assert key() == [backing, swatch, dot]
    assert key(dict(gid=dots, prop="visible", value=False)) == [backing, swatch]
    assert key(dict(gid=group, prop="visible", value=False)) == [backing, dot]
    recolour = dict(gid=dots, prop="color", value="#B15566")
    one = dict(gid=group + ".bar_0", prop="facecolor", value="#CB7700")
    assert key(one, recolour) == [backing, swatch, ("#b15566", None)]
    assert key(dict(one, gid=group)) == [backing, ("#cb7700", "0.5"), dot]
