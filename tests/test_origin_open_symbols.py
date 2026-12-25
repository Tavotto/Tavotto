"""An open symbol's edge follows its size, as Origin draws it."""

from __future__ import annotations

from pathlib import Path

from tavotto.engine import originchart

FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


def test_small_open_symbols_keep_their_hole():
    # Origin's default edge is 8% of the symbol, not a one point pen that fills it.
    _, chart, _, _ = originchart.import_page(
        (FIXTURES / "MeanRef.opju").read_bytes(),
        {"tavotto": "t", "matplotlib": "t", "numpy": "t"},
        page="Graph2",
    )
    for series in chart["model"]["series"]:
        circle = next(g for g in series["marker_geometry"] if g["shape"] == "o")
        assert (circle["interior"], circle["stroke_width"]) == ("open", 0.08)


def test_open_symbols_have_a_size_for_every_offered_shape():
    # 换形状后冷读取要按新形状找墨迹尺寸；缺一种就存不回工程副本
    _, chart, _, _ = originchart.import_page(
        (FIXTURES / "MeanRef.opju").read_bytes(),
        {"tavotto": "t", "matplotlib": "t", "numpy": "t"},
        page="Graph2",
    )
    for series in chart["model"]["series"]:
        shapes = {g["shape"] for g in series["marker_geometry"]}
        assert {"s", "o", "^", "v", "D", "<", ">", "h", "p", "+", "x", "*"} <= shapes
