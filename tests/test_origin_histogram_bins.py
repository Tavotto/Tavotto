"""Origin keeps its histogram result cache when the bin settings change.

A rebinned graph therefore carries the old intervals next to the settings in use.
Drawing the cache would show another graph, so such a page is refused.

Checked in Origin 2027: an observation outside the saved begin and end is not
drawn, neither in a new bin nor in the first or last one. An observation equal
to begin counts in the first bin; one equal to end is not drawn either. A copy
whose edit moves data there is therefore not written.
"""

import struct
from pathlib import Path

import pytest

from support.originbins import manual_bins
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
    # The corner histogram bins automatically and is refused as saved.
    _open(manual_bins(name) if name == "CornerHist" else raw, page)
    saved, changed = bytes.fromhex(saved), bytes.fromhex(changed)
    assert saved in raw
    with pytest.raises(opju.OriginFormatError, match="bins differ from the graph settings"):
        _open(raw.replace(saved, changed), page)


# DistributionArea bins 16 to 62, BoxHist 1500 to 5500.
@pytest.mark.parametrize("name,outside", [("BoxHist", 5500.0), ("DistributionArea", 62.0)])
def test_an_edit_outside_the_saved_bin_range_is_not_written(name, outside):
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    model, layout = _open(raw, "Graph2")
    before = model["dataset"]
    source, result = layout["box_histograms"][0]
    values = before["columns"][source]
    begin = struct.unpack_from("<d", result.histogram)[0]
    result.update_bins(values, [begin, *values[1:]], inspect_only=True)
    for value in (outside, begin - 1):
        after = {"columns": {**before["columns"], source: [value, *values[1:]]}}
        with pytest.raises(opju.OriginFormatError, match="outside its stored intervals"):
            originworksheet.changes(raw, before, after, layout)


@pytest.mark.parametrize(
    "name,page",
    [("CornerHist", "Graph1"), ("CornerHist-stored-counts", "Graph1"), ("raincloud", "Graph2")],
)
def test_automatic_bins_are_refused_where_the_graph_shows_them(name, page):
    # Origin 2027 bins these again on opening: finer than the bins they store.
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    with pytest.raises(opju.OriginFormatError, match="Automatic histogram bins") as refusal:
        _open(raw, page)
    assert refusal.value.codes == ("origin_automatic_bins",)
    _open(manual_bins(name), page)


def test_automatic_bins_do_not_refuse_a_fitted_curve():
    # The same setting with no bar or binned point draws what Origin draws.
    model, layout = _open((FIXTURES / "DistributionArea.opju").read_bytes(), "Graph2")
    assert layout["box_histograms"] and model["series"]


@pytest.mark.parametrize("name", ["CornerHist", "CornerHist-stored-counts", "raincloud"])
def test_the_browser_tests_open_the_same_hand_set_copies(name):
    # web/e2e cannot build these; a copy that drifts would test another file.
    saved = Path(__file__).parent / "fixtures/origin_manual_bins" / f"{name}.opju"
    assert saved.read_bytes() == manual_bins(name)
