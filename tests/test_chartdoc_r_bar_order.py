"""Grouped bars follow the original painted rows without changing series or legend order."""

import json
from xml.etree import ElementTree as ET

import pytest

from tavotto import chartdoc, chartdoc_r
from tavotto.rchart import layers, legend
from tests.test_chartdoc_r import _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_bars import _paint, _plot
from tests.test_chartdoc_r_multilayer import _round_trip

_A = "axes_0.barseries_0"
_B = "axes_0.barseries_1"


def _unchanged_order(folder, ranks, x2):
    ids = [f"{gid}.bar_{i}" for gid in (_A, _B) for i in range(2)]
    ordered = [key for _, key in sorted(zip(ranks[0] + ranks[1], ids, strict=True))]
    for name in ("a", "b", "c"):
        model = json.loads((folder / f"{name}.json").read_bytes())["chart"]["model"]
        assert [s["row_order"] for s in model["series"]] == [
            dict(group="g1", rows=rows) for rows in ranks
        ]
        assert model["dataset"]["columns"]["x_g2"] == x2
        assert [s["style"]["label"] for s in model["series"]] == ["A", "B"]
        root = ET.parse(folder / f"{name}.svg")
        assert [gid for n in root.iter() if (gid := n.get("id")) in ids] == ordered
    targets = {item["id"]: item for item in chartdoc.objects(folder / "c.json")}
    assert set(targets) == {_A, _B, *ids}
    assert all(
        target["svg_id"] in {n.get("id") for n in root.iter()} for target in targets.values()
    )
    assert targets[_B]["svg_ids"] == ids[2:]
    assert targets[_A]["legend_svg_ids"] and targets[_B]["legend_svg_ids"]
    assert set(targets[_A]["legend_svg_ids"]).isdisjoint(targets[_B]["legend_svg_ids"])
    for gid in ids:
        assert targets[gid]["svg_id"] == gid


@pytest.mark.parametrize(
    "position, flip, blocks",
    [("stack", False, False), ("fill", True, False), ("stack", False, True)],
)
def test_reordered_groups_keep_their_outlined_stack_and_their_own_bar_targets(
    tmp_path, position, flip, blocks
):
    levels = 'c("B","B","A","A")' if blocks else 'c("B","A","A","B")'
    source = _plot(
        tmp_path,
        f'x=c("C","B","C","B"), y=c(3,5,7,4), g=factor({levels},levels=c("A","B"))',
        f'aes(x,y,fill=g)) + geom_col(position="{position}",colour="#122438",linewidth=.65)'
        + (" + coord_flip()" if flip else ""),
    )
    opened, records = _round_trip(
        source,
        [_paint(_B + ".bar_0")],
        """bars <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(identical(which(bars$fill=="#34785B"), 1L),
          all(bars$colour=="#122438"),bars$x[1]==2)""",
    )
    # First B is at C even though category B sorts before it.
    assert records[0]["locators"] == [dict(category="C", group="B")]
    _unchanged_order(tmp_path, ([2, 3], [0, 1]) if blocks else ([1, 2], [0, 3]), [2, 1])
    if not blocks and not flip:
        # Every filled rectangle is still correct if rendered by series.
        # The stroke at a shared boundary must retain its own paint order.
        _, found = chartdoc_r.draft(source)
        for series in opened["chart"]["model"]["series"]:
            del series["row_order"]
        grouped = chartdoc._checked(opened)[0].decode()
        assert [d["code"] for d in chartdoc_r.verify(found, grouped)] == ["paint_order"]
        # Repeating a GID, or swapping IDs within one group, leaves the
        # drawing visually unchanged but would retarget the next edit.
        original = (tmp_path / "a.svg").read_text(encoding="utf-8")
        first, next_bar = _B + ".bar_0", _B + ".bar_1"
        repeated = original.replace(first, next_bar)
        swapped = original.replace(first, "#tmp").replace(next_bar, first).replace("#tmp", next_bar)
        for wrong in (repeated, swapped):
            assert layers.verify(found, wrong, legend.left_edge(found)) == [{"code": "bars"}]


def test_missing_rows_do_not_shift_the_selected_bar_or_leave_gaps_in_the_paint_ranks(tmp_path):
    source = _plot(
        tmp_path,
        'x=c(3,1,2,3,2),y=c(4,NA,3,6,5),g=c("B","B","A","A","B")',
        'aes(x,y,fill=g)) + geom_col(position="identity",na.rm=TRUE,colour="#122438")',
    )
    _, records = _round_trip(
        source,
        [_paint(_B + ".bar_1")],
        """bars <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(is.na(bars$y[2]), identical(which(bars$fill=="#34785B"), 5L))""",
    )
    assert records[0]["locators"] == [dict(category=None, group="B", row=5)]
    _unchanged_order(tmp_path, ([1, 2], [0, 3]), [3, 2])


def test_missing_value_in_the_same_category_does_not_claim_the_visible_bar(tmp_path):
    source = _plot(
        tmp_path,
        'x=c("A","B","B"),y=c(1,NA,4)',
        'aes(x,y)) + geom_col(position="identity",fill="black",na.rm=TRUE)',
    )
    opened, records = _round_trip(
        source,
        [_paint(_A + ".bar_1")],
        """b <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(is.na(b$y[2]), b$fill[2]=="black", identical(which(b$fill=="#34785B"), 3L))""",
    )
    assert "x_g1" not in opened["chart"]["model"]["column_metadata"]
    assert records[0]["locators"] == [dict(category="B", group=None, row=3)]


@pytest.mark.parametrize(
    "layer",
    [
        'aes(x,y,fill=g)) + geom_col(position="identity",na.rm=TRUE)',
        'aes(y,x,fill=g)) + geom_col(position="identity",na.rm=TRUE,orientation="y")',
    ],
)
def test_grouped_bar_ignores_a_missing_row_with_the_same_category_and_fill(tmp_path, layer):
    source = _plot(
        tmp_path,
        'x=c("C","B","C","B","B"),y=c(3,NA,7,5,4),g=c("B","B","A","A","B")',
        layer,
    )
    opened, records = _round_trip(
        source,
        [_paint(_B + ".bar_1")],
        """b <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(nrow(b)==5L, b$fill[2]==b$fill[1], identical(which(b$fill=="#34785B"), 5L))""",
    )
    assert {"x_g1", "x_g2"}.isdisjoint(opened["chart"]["model"]["column_metadata"])
    assert records[0]["locators"] == [dict(category="B", group="B", row=5)]


def test_missing_category_peer_in_another_group_keeps_the_category_locator(tmp_path):
    source = _plot(
        tmp_path,
        'x=c("A","B","B","C"),y=c(3,NA,5,7),g=c("A","A","B","B")',
        'aes(x,y,fill=g)) + geom_col(position="identity",na.rm=TRUE)',
    )
    _, records = _round_trip(
        source,
        [_paint(_B + ".bar_0")],
        """b <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(is.na(b$y[2]), identical(which(b$fill=="#34785B"), 3L))""",
    )
    assert records[0]["locators"] == [dict(category="B", group="B")]


def test_two_visible_duplicate_bars_are_still_ambiguous_after_removing_a_missing_row(tmp_path):
    source = _plot(
        tmp_path,
        'x=c("A","B","B","B"),y=c(3,NA,5,7),g=c("A","B","B","B")',
        'aes(x,y,fill=g)) + geom_col(position="identity",na.rm=TRUE)',
    )
    original = source.read_bytes()
    result = chartdoc.open_source(source, tmp_path / "document.json")
    assert not result["ok"] and result["code"] == "r_duplicate_bar" and not result["params"]
    assert source.read_bytes() == original and not (tmp_path / "document.json").exists()
