"""The plotted XYZ sheet and the original observation own different native records."""

from pathlib import Path

import pytest

from tavotto.engine import opju, origincategories, originworksheet, originwrite, originxyz

FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


@pytest.mark.parametrize(("name", "book"), [("MatrixBubble", "Book2"), ("RadialBub", "Book1")])
def test_xy_conversion_writes_the_correct_matrix_cells(name, book):
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    records = opju.read_graphs(raw)[2]
    target = records[f"{book}_C@2"]
    changes = {0: 119, 9: 78, 10: 83, 79: 77}
    mapped = list(originxyz.source_edits(raw, {target: changes}))
    assert [(r.labels.short, row, v) for r, row, v in mapped] == [
        ("B", 0, 119),
        ("B", 9, 78),
        ("C", 0, 83),
        ("I", 9, 77),
    ]
    # A worksheet column with the same short name in the input sheet is not a derived Z.
    assert list(originxyz.source_edits(raw, {records[f"{book}_C"]: {0: 71}})) == []


@pytest.mark.parametrize("kind", ["source_value", "plotted_x", "plotted_y"])
def test_conflicting_input_is_preserved_on_xyz_weight_edit(kind):
    raw = (FIXTURES / "MatrixBubble.opju").read_bytes()
    records = opju.read_graphs(raw)[2]
    if kind == "source_value":
        altered = dict([originworksheet._rewrite_column(raw, records["Book2_B"], {0: 91})])
    else:
        short = "A" if kind == "plotted_x" else "B"
        altered = origincategories.rewrite(raw, records[f"Book2_{short}@2"], {0: "other"})
    source = originwrite._assemble(raw, altered)
    target = opju.read_graphs(source)[2]["Book2_C@2"]
    with pytest.raises(opju.OriginFormatError, match="differs|differ"):
        list(originxyz.source_edits(source, {target: {0: 88}}))
    if kind == "source_value":
        # Rebinding to the current input repairs the derived sheet without rewriting the input.
        assert list(originxyz.source_edits(source, {target: {0: 91}})) == []
    # A prior edit to another cell does not make this one ambiguous.
    [(record, row, new)] = originxyz.source_edits(source, {target: {1: 88}})
    assert (record.labels.short, row, new) == ("B", 1, 88)


@pytest.mark.parametrize(
    ("weights", "captions"),
    [
        ([0, 1, 165], ["1.0", "55.7", "110.3", "165.0"]),
        ([75] * 80, ["67.5", "72.5", "77.5", "82.5"]),
        ([120] * 80, ["108.0", "116.0", "124.0", "132.0"]),
        ([0] * 42 + [120] + [0] * 37, ["108.0", "116.0", "124.0", "132.0"]),
        ([0] * 80, []),
    ],
)
def test_automatic_bubble_guide_matches_viewer_after_weight_edits(weights, captions):
    from tavotto.engine import chartbubbles

    assert [f"{v:.1f}" for v in chartbubbles.automatic_key_values(weights, 4)] == captions


def test_indexed_colours_identify_only_a_complete_matching_inspector_preset():
    from matplotlib import colormaps
    from matplotlib.colors import to_hex

    from tavotto.engine import colorscale, svgchart

    levels = [i + 0.5 for i in range(15)]
    for name in colorscale.CMAPS:
        colors = [to_hex(colormaps[name]((i + 0.5) / 14)) for i in range(14)]
        palette, _ = svgchart._binned_palette(
            dict(category_color=True, levels=levels, colors=colors)
        )
        assert palette.name == name
    # The worksheet currently uses only the first eight classes. A mismatch in
    # an unused slot still makes this a custom list; preserve it on later data edits.
    colors[-1] = "#123456"
    palette, norm = svgchart._binned_palette(
        dict(category_color=True, levels=levels, colors=colors)
    )
    assert palette.name == "custom" and to_hex(palette(norm(14))) == "#123456"
