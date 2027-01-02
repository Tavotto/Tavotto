"""Same-coloured neighbours cannot substitute for a missing statistical key."""

import io

import pytest

from tavotto.engine import chartmodel, chartregions, svgchart
from tavotto.rchart import legend
from tests.test_chart_legend_grid import _legend, _view, minimal_model


def test_a_missing_box_in_one_cell_cannot_borrow_a_neighbours_rectangle():
    keys = {("a", "#9CE080"): (2, 2, 9, 7), ("b", "#9CE080"): (22, 2, 29, 7)}

    def cell(index, x, *, present=True):
        gid = "grid_legend_0.sample_" + str(index)
        box = (
            f'<path d="M {x} 2 L {x + 7} 2 L {x + 7} 7 L {x} 7 Z" style="fill: #9ce080"/>'
            if present
            else ""
        )
        whisker = f'<path d="M {x + 3.5} 0 L {x + 3.5} 2" style="fill:none;stroke:#555555"/>'
        return f'<g id="{gid}">{whisker}<g id="{gid}.body">{box}</g></g>'

    def page(present=True):
        return (
            '<svg xmlns="http://www.w3.org/2000/svg">'
            + cell(0, 2, present=present)
            + cell(1, 22)
            + "</svg>"
        )

    source = page()
    assert legend._swatches(source, keys, 0)["keys"] == keys
    missing = page(False)
    assert legend._swatches(missing, keys, 0)["keys"] == {("b", "#9CE080"): (22, 2, 29, 7)}
    guide = dict(source_keys=[keys], source_paint=[legend.paint(missing)])
    assert legend.verify(guide, [missing]) == [dict(code="legend_key", color=("a", "#9CE080"))]


@pytest.mark.parametrize("kind", ["line", "band"])
def test_ordinary_keys_keep_their_original_handler_and_bytes(kind, monkeypatch):
    model = minimal_model()
    (line,) = model["series"]
    entry = dict(index=0, series="s1", label="observation")
    if kind == "band":
        model["dataset"]["columns"]["upper"] = [1, 3, 4.5]
        model["data_digest"] = chartmodel.digest_of(model["dataset"])
        model["series"].insert(
            0,
            dict(
                line,
                kind="band",
                id="band",
                node="band",
                y2="upper",
                style=dict(facecolor="#958921", alpha=0.4, edgecolor="none", linewidth=0),
            ),
        )
        entry.update(series="band", overlay=["s1"])
    guide = _legend([entry])
    before = _view(model, guide)["fragment"]
    assert b'.body"' not in before
    original = svgchart._line_key
    calls = []

    def plain(backing, overlay, visible, style=None, **kwargs):
        assert kwargs.get("distribution") is None
        calls.append(1)
        return original(backing, overlay, visible, style)

    monkeypatch.setattr(svgchart, "_line_key", plain)
    assert _view(model, guide)["fragment"] == before
    assert calls


def test_each_channel_reverts_to_its_original_sample_when_members_diverge():
    from matplotlib.collections import PolyCollection
    from matplotlib.colors import to_hex
    from matplotlib.figure import Figure

    fallback = dict(
        facecolor="#AA3377", fill_opacity=0.5, edgecolor="#127048", linewidth=1, linestyle="--"
    )
    sources = [
        PolyCollection([], facecolor="#AA337780", edgecolor="#127048", linewidth=1, linestyle="--")
        for _ in range(3)
    ]
    fig = Figure(figsize=(3, 2))
    ax = fig.add_subplot()
    ax.set_axis_off()
    key = chartregions.distribution_key(sources, fallback, None, 1, lambda s: True, (0, 0, 15, 15))
    ax.add_patch(key)

    def paint():
        fig.savefig(io.BytesIO(), format="svg")
        return to_hex(key.get_facecolor()).upper(), key.get_linewidth(), key.get_linestyle()

    assert paint() == ("#AA3377", 1, "--")
    for source in sources:
        source.set_facecolor("#225577")
        source.set_linewidth(2)
        source.set_linestyle(":")
    assert paint() == ("#225577", 2, ":")
    sources[0].set_linewidth(3)
    assert paint() == ("#225577", 1, ":")
    sources[1].set_facecolor("#FFDDEE")
    assert paint() == ("#AA3377", 1, ":")
    sources[-1].set_linestyle("-.")
    assert paint() == ("#AA3377", 1, "--")
