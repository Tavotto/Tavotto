"""A native formula collection is a set of editable guides, never worksheet traces."""

import math
from pathlib import Path

import pytest

from tavotto.engine import originaxisstyle, originchart, originreference
from test_chart_native_api import project as _native_project

project = _native_project
SOURCE = Path(__file__).parent / "fixtures/origin/originlab/Tripartite.opju"
ENGINE = dict(tavotto="t", numpy="n", matplotlib="m")


@pytest.mark.parametrize("bad", [b"0.1591549*Y/0", b"0.1591549*Z/1", b"0.1591549*Y/1+run()"])
def test_unrecognized_equation_never_guessed(bad):
    assert originreference._power_relation("x", bad) is None
    assert originreference._power_relation("y", b"1/(0 * x)") is None
    assert originreference._power_relation("x", b"1*Y/1e999") is None


def test_one_unresolved_formula_keeps_the_reference_diagnostic():
    raw = SOURCE.read_bytes()
    expr = b"0.1591549*Y/1000"
    edited = raw.replace(expr, expr.replace(b"*Y", b"*Z"))
    assert edited != raw
    _, chart, _, missing = originchart.import_page(edited, ENGINE, page="Graph1")
    assert "power_guides" not in chart["model"]["axes"][0]
    assert "reference_lines" in missing


@pytest.mark.parametrize("exponent", [1, -1])
def test_power_guides_clip_inverted_axes_and_follow_scale_edits(exponent):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    from tavotto.engine.svgchart import _reference_line

    fig = Figure()
    canvas = FigureCanvasAgg(fig)
    ax = fig.subplots()
    ax.set(xscale="log", yscale="log", xlim=(100, 0.01), ylim=(10, 0.1))
    pen = dict(color="#404040", linewidth=1, linestyle="-", visible=True)
    line = _reference_line(ax, pen, 1, power=dict(factor=2, exponent=exponent))
    xs, ys = line.get_data()
    assert sorted(ys) == pytest.approx([0.1, 10])
    assert list(xs) == pytest.approx([0.05, 5] if exponent == 1 else [0.2, 20])
    ax.set_yscale("linear")
    canvas.draw()
    xs, ys = line.get_data()
    assert len(xs) > 2
    assert all(math.isclose(y, 2 * x**exponent) for x, y in zip(xs, ys, strict=True))
    ax.set_ylim(500, 300)
    canvas.draw()
    assert not len(line.get_xdata())


def test_counted_minor_label_indices_and_dormant_tick_slots():
    from dataclasses import replace

    from matplotlib.figure import Figure

    from tavotto.engine import opju
    from tavotto.engine.chartlogticks import install

    raw = SOURCE.read_bytes()
    (_, _, [layer], end), *_ = originchart.select_page(raw, "Graph1")
    axes = originaxisstyle.read(raw, layer, end, linestyles=originchart.LINESTYLES)
    edge = axes.edges["x", "near"]
    assert edge.suffix == bytes([0, 0, 2, 1, 4, 0, 0])

    def selection(indices):
        varied = replace(edge, suffix=bytes([0, 0, 2, *indices, 0, 0]))
        return originaxisstyle.log_minor_labels(varied, list(range(2, 10)))

    for invalid in ([0, 4], [2, 2], [4, 1], [2, 9], [2]):
        with pytest.raises(opju.OriginFormatError):
            selection(invalid)
    # Only change the subdivision numbers. The independent Reader export
    # for this edit marks 3 and 7 instead of 2 and 5 in every visible decade.
    selected = selection([2, 6])
    assert selected == [3, 7]
    ax = Figure().subplots()
    ax.set(xscale="log", xlim=(0.01584, 58.04))
    axis = ax.xaxis
    axis.set_major_formatter(lambda value, pos: f"{value:g}")
    policy = dict(
        increment=1,
        max_ticks=20,
        linear_decades=1,
        minor_count=0,
        decade_subs=[],
        label_subs=selected,
    )
    install(axis, policy)

    def numbers():
        a, b = sorted(ax.get_xlim())
        return [
            text
            for tick in axis.get_minor_ticks()
            if a <= tick.get_loc() <= b and (text := tick.label1.get_text())
        ]

    def draw():
        from matplotlib.backends.backend_agg import FigureCanvasAgg

        FigureCanvasAgg(ax.get_figure()).draw()

    draw()
    assert numbers() == []
    axis.set_minor_locator(axis.get_major_locator()._tavotto_minor_locator())
    draw()
    assert numbers() == ["0.03", "0.07", "0.3", "0.7", "3", "7", "30"]
    ax.set_xlim(8, 0.1)
    draw()
    assert numbers() == ["0.3", "0.7", "3", "7"]
