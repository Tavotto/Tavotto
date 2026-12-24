"""Origin keeps its histogram result cache when the bin settings change.

A rebinned graph therefore carries the old intervals next to the settings in use.
Drawing the cache would show another graph, so such a page is refused.

Checked in Origin 2027: an observation outside the saved begin and end is not
drawn, neither in a new bin nor in the first or last one. A copy whose edit
moves data there is therefore not written.
"""

from pathlib import Path

import pytest

from tavotto.engine import opju, originchart, originworksheet

FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"
ENGINE = dict(tavotto="t", numpy="n", matplotlib="m")


def _open(raw, page):
    pages = originchart.ProjectPages(raw)
    layout = {}
    _, chart, _, _ = originchart.import_view(
        raw, pages.select(page), ENGINE, fields={}, layout=layout
    )
    return chart["model"], layout


# Each replacement rewrites literal bytes of one saved setting and nothing else.
@pytest.mark.parametrize(
    "name,page,saved,changed",
    [
        ("BoxHist", "Graph2", "00 22 59 40 08 00", "00 22 69 40 08 00"),  # size 100 to 200
        ("BoxHist", "Graph2", "00 22 7c b5 10 00", "00 22 70 b7 10 00"),  # end 5500 to 6000
        ("BoxHist", "Graph2", "00 23 70 97 18 00", "00 23 40 9f 18 00"),  # begin 1500 to 2000
        ("CornerHist", "Graph1", "00 2a f0 3f 08 00", "00 2a e0 3f 08 00"),  # size 1 to 0.5
        ("DistributionArea", "Graph2", "00 12 40 07 00", "00 12 10 07 00"),  # size 2 to 4
    ],
)
def test_a_histogram_whose_cache_has_other_bins_is_refused(name, page, saved, changed):
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    _open(raw, page)
    saved, changed = bytes.fromhex(saved), bytes.fromhex(changed)
    assert saved in raw
    with pytest.raises(opju.OriginFormatError, match="bins differ from the graph settings"):
        _open(raw.replace(saved, changed), page)


@pytest.mark.parametrize("name", ["BoxHist", "DistributionArea"])
def test_an_edit_outside_the_saved_bin_range_is_not_written(name):
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    model, layout = _open(raw, "Graph2")
    before = model["dataset"]
    source, _ = layout["box_histograms"][0]
    values = before["columns"][source]
    after = {"columns": {**before["columns"], source: [1e4, *values[1:]]}}
    with pytest.raises(opju.OriginFormatError, match="outside its stored intervals"):
        originworksheet.changes(raw, before, after, layout)
