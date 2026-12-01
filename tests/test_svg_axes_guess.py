"""自动识别坐标轴（svgaxes.guess_axes）+ svgcheck 注释旁录。

验收靠往返：用猜出的 rect / 证据推出两轴范围，经脚手架同一口径把原始数据映射回
SVG 用户坐标，必须落在原图那条线的顶点上——y 方向、边距、单位一次全对上。
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

import pytest

from tavotto import svgaxes
from tavotto.engine import chartbind, chartmodel, svgchart
from tavotto.rendercore.svgcheck import SVGBudget, SVGError, parse_svg, strip_matplotlib_doctype
from tavotto.svgscene import scene_inventory

CORPUS = Path(__file__).resolve().parent / "support" / "svg_corpus"


def _read(name: str) -> bytes:
    return (CORPUS / name).read_bytes()


def _line_vertices(svg: str, node_id: str) -> list[tuple[float, float]]:
    m = re.search(rf'<g id="{node_id}">\s*<path d="([^"]+)"', svg)
    assert m, node_id
    nums = [float(v) for v in re.findall(r"-?\d+\.?\d*", m.group(1))]
    return list(zip(nums[0::2], nums[1::2]))


@pytest.mark.parametrize("name", ["line_two_series.svg", "text_outlined.svg"])
def test_guess_round_trips_to_the_original_line(name):
    data = _read(name)
    guess = svgaxes.guess_axes(data)
    assert guess is not None and {"rect", "x", "y"} <= set(guess)
    xlo, xhi, xscale, xinv = chartbind.axis_limits_from_evidence(guess["x"])
    ylo, yhi, yscale, yinv = chartbind.axis_limits_from_evidence(guess["y"])
    assert (xscale, yscale, xinv, yinv) == ("linear", "linear", False, False)

    rows = list(csv.DictReader((CORPUS / "line_two_series.data.csv").read_text().splitlines()))
    xs = [float(r["x"]) for r in rows]
    ys = [float(r["growth"]) for r in rows]
    rect = guess["rect"]
    model = {
        "schema": chartmodel.MODEL_SCHEMA,
        "rev": 1,
        "axes": [
            {
                "id": "ax1",
                "rect": rect,
                "xlim": [xlo, xhi],
                "ylim": [ylo, yhi],
                "xscale": "linear",
                "yscale": "linear",
                "invert_x": False,
                "invert_y": False,
            }
        ],
        "series": [
            {"id": "s1", "kind": "line", "axes": "ax1", "node": "line2d_13", "x": "x", "y": "y"}
        ],
        "dataset": {"columns": {"x": xs, "y": ys}},
        "scene_digest": "a" * 64,
        "data_digest": chartmodel.digest_of({"columns": {"x": xs, "y": ys}}),
        "engine": {"matplotlib": "3.11.2", "numpy": "2.1.0", "tavotto": "0.19.2"},
    }
    inv = scene_inventory(data)
    frame = {
        "view_box": inv["view_box"],
        "w_pt": inv["w_pt"],
        "h_pt": inv["h_pt"],
        "preserve": None,
    }
    points = svgchart.scaffold_fragment(model, frame)["facts"]["series_points"]["s1"]
    # 脚手架的分数坐标：y 以绘图区底边为 0（向上为正）
    mapped = [(rect[0] + p["x"] * rect[2], rect[1] + (1 - p["y"]) * rect[3]) for p in points]
    original = _line_vertices(data.decode("utf-8"), "line2d_13")
    assert len(mapped) == len(original)
    for (mx, my), (ox, oy) in zip(mapped, original):
        assert mx == pytest.approx(ox, abs=0.05)
        assert my == pytest.approx(oy, abs=0.05)


def test_categorical_x_is_left_for_the_user_but_y_is_still_read():
    guess = svgaxes.guess_axes(_read("bar_error.svg"))
    assert guess is not None
    assert "x" not in guess
    assert guess["y"]["scale"] == "linear"


@pytest.mark.parametrize("name", ["heatmap_colorbar.svg", "plain_shapes.svg", "use_and_groups.svg"])
def test_no_guess_when_the_scene_is_not_a_single_matplotlib_axes(name):
    assert svgaxes.guess_axes(_read(name)) is None


def test_transformed_axes_are_not_guessed():
    svg = _read("line_two_series.svg").replace(
        b'<g id="axes_1">', b'<g id="axes_1" transform="translate(5 0)">', 1
    )
    assert svgaxes.guess_axes(svg) is None


def test_offset_text_on_an_axis_drops_that_axis():
    svg = _read("line_two_series.svg").decode("utf-8")
    # 在 x 轴组里加一个 matplotlib 风格的偏移文字（1e6）
    svg = svg.replace(
        '<g id="matplotlib.axis_1">',
        '<g id="matplotlib.axis_1"><g id="text_99"><text x="1" y="1">1e6</text></g>',
        1,
    )
    guess = svgaxes.guess_axes(svg.encode("utf-8"))
    assert guess is not None and "x" not in guess and "y" in guess


def test_decimal_comma_labels_leave_the_axis_unguessed():
    # 小数逗号（locale 格式化）：0,0 / 0,2 … 不许被读成 0 / 2 …（量级错十倍还能过共线检查）
    svg = _read("line_two_series.svg").decode("utf-8")
    n = 0

    def comma(m):
        nonlocal n
        n += 1
        return f"{m.group(1)}{m.group(2)},5{m.group(3)}"

    svg = re.sub(r"(<!-- )(-?\d+)( -->)", comma, svg)
    svg = re.sub(r"(<text[^>]*>)(-?\d+)(</text>)", comma, svg)
    assert n
    assert svgaxes.guess_axes(svg.encode("utf-8")) is None


def test_unsafe_svg_is_never_guessed():
    svg = _read("line_two_series.svg").replace(
        b'<g id="axes_1">', b'<g id="axes_1" onload="x()">', 1
    )
    assert svgaxes.guess_axes(svg) is None


@pytest.mark.parametrize(
    ("label", "value"),
    [
        ("0", 0.0),
        ("−2.5", -2.5),
        ("1,000", None),
        ("0,2", None),
        ("$\\mathdefault{10^{2}}$", 100.0),
        ("10^{-3}", 0.001),
        ("Jan", None),
        ("", None),
        ("nan", None),
    ],
)
def test_parse_label(label, value):
    assert svgaxes.parse_label(label) == value


def test_log_ticks_are_recognised():
    points = [(0.1, 1.0), (0.5, 10.0), (0.9, 100.0)]
    assert svgaxes._fit(points) == "log"
    assert svgaxes._fit([(0.1, 0.0), (0.5, 5.0), (0.9, 10.0)]) == "linear"
    assert svgaxes._fit([(0.1, 0.0), (0.5, 7.0), (0.9, 10.0)]) is None


# ---------------------------------------------------------------------------
# svgcheck 注释旁录
# ---------------------------------------------------------------------------


def test_comments_are_side_recorded_without_changing_the_tree():
    data = strip_matplotlib_doctype(_read("text_outlined.svg"))
    comments: list = []
    with_comments = parse_svg(data, comments=comments)
    plain = parse_svg(data)
    assert [el.tag for el in with_comments.iter()] == [el.tag for el in plain.iter()]
    labels = [(p.get("id"), t.strip()) for p, t in comments if p is not None]
    assert ("text_1", "0") in labels
    # 盘点（节点 id 由兄弟序号生成）不受旁录影响
    assert scene_inventory(_read("text_outlined.svg"))["nodes"]


def test_comment_text_counts_against_the_text_budget():
    svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><!--'
        + b"x" * 50
        + b"--></svg>"
    )
    parse_svg(svg, budget=SVGBudget(max_text_chars=10))  # 不收注释：不计
    with pytest.raises(SVGError):
        parse_svg(svg, budget=SVGBudget(max_text_chars=10), comments=[])


# ---------------------------------------------------------------------------
# 真实 matplotlib 输出（两种 svg.fonttype 各一遍）
# ---------------------------------------------------------------------------


def _mpl_svg(tmp_path, draw, fonttype: str) -> bytes:
    matplotlib = pytest.importorskip("matplotlib")
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    with matplotlib.rc_context({"svg.fonttype": fonttype, "svg.hashsalt": "tavotto"}):
        fig, ax = plt.subplots(figsize=(4, 3))
        draw(ax)
        out = tmp_path / f"chart-{fonttype}.svg"
        fig.savefig(out)
        plt.close(fig)
    return out.read_bytes()


def _summary(guess):
    if guess is None:
        return None
    return {k: (v["p1_value"], v["p2_value"], v["scale"]) for k, v in guess.items() if k != "rect"}


@pytest.mark.parametrize("fonttype", ["none", "path"])
@pytest.mark.parametrize(
    ("case", "draw", "expected"),
    [
        # 乘数 / 偏移文字：那一轴的刻度数字不是真值，整轴不给
        ("multiplier", lambda ax: ax.plot([0, 1, 2], [0, 1e6, 2e6]), {"x": (0.0, 2.0, "linear")}),
        (
            "offset",
            lambda ax: ax.plot([0, 1, 2], [1000.1, 1000.2, 1000.3]),
            {"x": (0.0, 2.0, "linear")},
        ),
        # 网格线与刻度线同在 xtick 组里
        (
            "grid",
            lambda ax: (ax.plot([0, 1, 2], [0, 1, 4]), ax.grid(True)),
            {"x": (0.0, 2.0, "linear"), "y": (0.0, 4.0, "linear")},
        ),
        # 背景被隐藏：第一个 patch 是柱子，刻度线不贴它的边，不猜
        (
            "hidden-background",
            lambda ax: (ax.bar([1, 2, 3], [3, 5, 2]), ax.patch.set_visible(False)),
            None,
        ),
        (
            "negative",
            lambda ax: ax.plot([-5, 0, 5], [-1, 0, 1]),
            {"x": (-4.0, 4.0, "linear"), "y": (-1.0, 1.0, "linear")},
        ),
    ],
)
def test_real_matplotlib_outputs(tmp_path, fonttype, case, draw, expected):
    assert _summary(svgaxes.guess_axes(_mpl_svg(tmp_path, draw, fonttype))) == expected, case


def test_real_log_axis(tmp_path):
    def draw(ax):
        ax.plot([1, 10, 100, 1000], [1, 2, 3, 4])
        ax.set_xscale("log")

    # 轮廓化：注释里是 $\mathdefault{10^{2}}$，认得出
    assert _summary(svgaxes.guess_axes(_mpl_svg(tmp_path, draw, "path")))["x"] == (
        1.0,
        1000.0,
        "log",
    )
    # 文字：上标拆成几段 <text>，拼起来会读成 102——宁可不认
    assert "x" not in _summary(svgaxes.guess_axes(_mpl_svg(tmp_path, draw, "none")))
