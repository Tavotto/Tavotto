"""图例合同的三个可选项：标题对齐、标题间距、色块底（通用，与来源无关）。"""

import io

import pytest

from tavotto.engine import chartmodel, svgchart

_MODEL = {"series": [{"id": "g1", "kind": "bar"}], "axes": [{"id": "panel"}]}


def _legend(**more):
    return [
        dict(
            id="main",
            node="legend",
            rect=[0, 0, 10, 10],
            entries=[dict(index=0, series="g1", label="a")],
            **more,
        )
    ]


@pytest.mark.parametrize(
    "bad",
    [
        {"title_align": "top"},
        {"title_gap": 99},
        {"key_background": {"color": "grey", "inset": 0.1}},
        {"key_background": {"color": "#FFFFFF", "inset": 2}},
        {"key_background": {"color": "#FFFFFF", "inset": 0.1, "rise": 9}},
        {"key_background": {"color": "#FFFFFF", "inset": 0.1, "other": 1}},
    ],
)
def test_rejects_values_outside_the_contract(bad):
    with pytest.raises(chartmodel.ChartModelError):
        chartmodel.validate_legend_spec(_legend(**bad), _MODEL)


def test_accepts_the_new_keys():
    chartmodel.validate_legend_spec(
        _legend(
            title_align="left",
            title_gap=0.5,
            key_background={"color": "none", "inset": 0.1, "rise": -0.1},
        ),
        _MODEL,
    )


@pytest.mark.parametrize("dpi", [72, 288])
def test_key_inset_is_the_same_size_at_every_resolution(dpi):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    figure = Figure(figsize=(2, 1), dpi=dpi)
    FigureCanvasAgg(figure)
    axes = figure.add_axes([0, 0, 1, 1])
    axes.axis("off")
    bars = axes.bar([0], [0], color="#FF0000", linewidth=0)
    handler, key_class = svgchart._keyed_legend("#0000FF", 0.2, 0.0)
    axes.legend(
        [bars], [""], handler_map={type(bars): handler, key_class: handler},
        fontsize=20, handlelength=2, handleheight=2, frameon=False,
    )  # fmt: skip
    out = io.BytesIO()
    figure.savefig(out, format="rgba")
    width = int(2 * dpi)
    pixels = memoryview(out.getvalue())
    red, blue = [], []
    for at in range(0, len(pixels), 4):
        column = (at // 4) % width
        r, g, b = pixels[at], pixels[at + 1], pixels[at + 2]
        if r > 200 and g < 60 and b < 60:
            red.append(column)
        elif b > 200 and r < 60 and g < 60:
            blue.append(column)
    scale = 72 / dpi
    # 键宽 2 个字号 = 40 pt，内缩 0.2 个字号 = 每边 4 pt。
    assert (max(blue) - min(blue) + 1) * scale == pytest.approx(40, abs=2)
    assert (max(red) - min(red) + 1) * scale == pytest.approx(32, abs=2)
