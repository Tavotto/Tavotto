"""Growing and clearing a native scatter range through the shared data editor."""

import math
from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from support.origin_http import (
    import_origin_page,
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
    worksheet_tsv,
)
from tavotto.engine import chartbind, opju, originchart, originworksheet, originwrite
from test_chart_native_api import _render, project as _native_project

project = _native_project
IRIS = Path(__file__).parent / "fixtures/origin/iris.opju"
ENGINE = dict(tavotto="t", matplotlib="m", numpy="n")


def _worksheet_packets(raw):
    _, _, records = opju.read_graphs(raw)
    return {k: raw[r.start : r.end] for k, r in records.items() if k not in ("Book2_A", "Book2_B")}


def test_resized_iris_reopens_with_independent_fit_and_worksheet_columns(project):
    client, _ = project

    def upload(raw, name):
        return import_origin_page(client, f"{name}.opju", raw)

    source = IRIS.read_bytes()
    unrelated = _worksheet_packets(source)
    asset, page = upload(source, "original")
    original = page["chart"]
    for count in (51, 101, 49, 0, 1):
        chart = page["chart"]
        columns = deepcopy(chart["model"]["dataset"]["columns"])
        for key, start in (("Book2_A", 5.65), ("Book2_B", 1.85)):
            old = columns[key]
            if count == 0:
                columns[key] = [""] * len(old)
            elif count == 1:
                columns[key] = [start]
            else:
                columns[key] = old[:count] + [start + (i - 50) / 40 for i in range(len(old), count)]
        tsv = worksheet_tsv(columns, pad=True)
        response = post_origin_binding(client, asset, chart, dataset_text=tsv)
        assert response.status_code == 200, response.get_json()
        chart = response.get_json()
        assert chart["model"]["dataset"]["columns"] == columns
        overrides = page["overrides"]
        hot = _render(client, chart, overrides, file=asset)
        dots = ET.fromstring(hot["svg"]).findall(".//*[@id='axes_0.lines_0']//{*}use")
        assert len(dots) == count
        response = post_origin_copy(client, asset, page, chart=chart, patches=overrides, render=hot)
        assert response.status_code == 201, response.get_json()
        saved = response.get_json()
        raw = read_origin_copy(saved)
        assert _worksheet_packets(raw) == unrelated
        asset, page = upload(raw, f"rows{count}")
        reopened = page["chart"]
        assert reopened["model"]["dataset"]["columns"] == columns
        for key in ("axes", "series", "texts"):
            assert reopened["model"][key] == original["model"][key]
        assert reopened["binding"]["legend"] == original["binding"]["legend"]
        cold = _render(client, reopened, page["overrides"], file=asset)
        assert cold["svg"] == hot["svg"]
    assert IRIS.read_bytes() == source


def test_scatter_resize_cannot_consume_nonempty_hidden_worksheet_cells():
    raw = IRIS.read_bytes()
    layout = {}
    _, state, _, _ = originchart.import_page(raw, ENGINE, fields={}, layout=layout)
    before = deepcopy(state["model"]["dataset"])
    col = before["columns"]["Book2_A"]
    col.pop()
    rec, _ = layout["worksheet_views"]["Book2_A"]
    layout["worksheet_views"]["Book2_A"] = rec, range(len(col))
    after = deepcopy(before)
    after["columns"]["Book2_A"].append(6.3)
    with pytest.raises(opju.OriginFormatError, match="unplotted worksheet value"):
        originworksheet.plan(raw, before, after, layout)


def _unpack_xy(raw):
    layout = {}
    _, state, _, _ = originchart.import_page(raw, ENGINE, fields={}, layout=layout)
    return state["model"]["dataset"], layout


@pytest.mark.parametrize("fixture", ["LogLog", "XXXYPlanels"])
def test_mixed_numeric_worksheet_resizes_all_three_plot_ranges(fixture):
    raw = (IRIS.parent / "originlab" / (fixture + ".opju")).read_bytes()

    before, layout = _unpack_xy(raw)
    after = deepcopy(before)
    for values in after["columns"].values():
        values.append(values[-1] * 1.02)
    edits = originworksheet.changes(raw, before, after, layout)
    restored, layout = _unpack_xy(originwrite._assemble(raw, edits))
    assert restored == after
    spans = {span: end for ranges in layout["xy_row_ranges"].values() for span, end in ranges}
    assert len(spans) == 3
    assert set(spans.values()) == {len(next(iter(after["columns"].values())))}


@pytest.mark.parametrize("grow", [False, True])
def test_xy_edits_preserve_the_missing_double_in_a_mixed_numeric_run(grow):
    raw = (IRIS.parent / "originlab/LogLog.opju").read_bytes()
    _, layout = _unpack_xy(raw)
    column = "Book1_B"
    rec, _ = layout["worksheet_views"][column]
    # A finite Origin sentinel and an empty reference look identical in the editor.
    span, packet = originworksheet._rewrite_column(raw, rec, {12: opju.MISSING_DOUBLE})
    source = originwrite._assemble(raw, {span: packet})
    before, layout = _unpack_xy(source)
    rec, _ = layout["worksheet_views"][column]
    assert opju._column(source, rec, opju.MAX_JSON_NODES)[12] == opju.MISSING_DOUBLE
    assert before["columns"][column][12] == ""
    after = deepcopy(before)
    after["columns"][column][5] = 7
    after["columns"][column][19] = ""
    if grow:
        for values in after["columns"].values():
            values.append(values[-1] * 1.02)
    edits = originworksheet.changes(source, before, after, layout)
    result = originwrite._assemble(source, edits)
    restored, layout = _unpack_xy(result)
    assert restored == after
    rec, _ = layout["worksheet_views"][column]
    cells = opju._column(result, rec, opju.MAX_JSON_NODES)
    assert cells[12] == opju.MISSING_DOUBLE
    assert math.isnan(cells[19])


def test_sparse_coordinate_padding_preserves_partial_points_and_original_empty_tail():
    series = [dict(id="s", kind="scatter", x="x", y="y", missing_rows="break")]
    model = dict(dataset=dict(columns={"x": [1, 2], "y": [2, 3]}), series=series)
    edited = {"x": [1, 2, 4], "y": [2, 3]}
    chartbind._trim_curve_padding(model, edited)
    assert edited == {"x": [1, 2, 4], "y": [2, 3, ""]}
    model["dataset"]["columns"] = {"x": [1, 2, ""], "y": [2, 3, ""]}
    edited = {"x": [1, 4, ""], "y": [2, 3, ""]}
    chartbind._trim_curve_padding(model, edited)
    assert edited == {"x": [1, 4, ""], "y": [2, 3, ""]}


def test_resized_fmri_curves_share_the_original_integer_time_column():
    raw = (IRIS.parent / "fmri.opju").read_bytes()
    original_records = opju.read_graphs(raw)[2]
    unrelated = {
        k: raw[r.start : r.end]
        for k, r in original_records.items()
        if k in ("Book1_A", "Book1_B", "Book2_C", "Book2_G")
    }
    baseline = {}
    for size in (20, 35, 14, 21):
        layout = {}
        _, page, _, _ = originchart.import_page(raw, ENGINE, fields={}, layout=layout)
        before = page["model"]["dataset"]
        after = deepcopy(before)
        for key, values in after["columns"].items():
            if key not in baseline:
                baseline[key] = values[-1]
            values[size:] = []
            values.extend(
                i if key == "Book2_A" else baseline[key] + i / 1000
                for i in range(len(values), size)
            )
        previous = layout["worksheet_views"]["Book2_A"][0]
        _, end = opju._column_payload(raw, previous, opju.MAX_JSON_NODES)
        suffix = raw[previous.start + end : previous.end]
        edits = originworksheet.changes(raw, before, after, layout)
        raw = originwrite._assemble(raw, edits)
        layout = {}
        _, new, _, omissions = originchart.import_page(raw, ENGINE, fields={}, layout=layout)
        assert not omissions and new["model"]["dataset"] == after
        assert [(s["kind"], s["x"]) for s in new["model"]["series"]].count(("band", "Book2_A")) == 2
        record = layout["worksheet_views"]["Book2_A"][0]
        assert (record.used, record.width, record.flags, record.checksum) == (
            size,
            4,
            previous.flags,
            None,
        )
        # A zero inside the used range is time point 0. Beyond it, the reserve
        # may use the same physical zero and must not appear as a measurement.
        physical, end = opju._column_payload(raw, record, opju.MAX_JSON_NODES)
        assert physical == [*range(size), *([0] * (record.rows - size))]
        assert raw[record.start + end : record.end] == suffix
        records = opju.read_graphs(raw)[2]
        assert {k: raw[records[k].start : records[k].end] for k in unrelated} == unrelated


def test_packed_time_axis_cannot_overwrite_a_real_zero_beyond_its_view():
    raw = (IRIS.parent / "fmri.opju").read_bytes()
    layout = {}
    _, page, _, _ = originchart.import_page(raw, ENGINE, fields={}, layout=layout)
    before = page["model"]["dataset"]
    edited = deepcopy(before)
    edited["columns"]["Book2_A"][-1] = 0
    raw = originwrite._assemble(raw, originworksheet.changes(raw, before, edited, layout))
    layout = {}
    _, page, _, _ = originchart.import_page(raw, ENGINE, fields={}, layout=layout)
    before = page["model"]["dataset"]
    before["columns"]["Book2_A"].pop()
    rec, _ = layout["worksheet_views"]["Book2_A"]
    layout["worksheet_views"]["Book2_A"] = rec, range(18)
    after = deepcopy(before)
    after["columns"]["Book2_A"].append(26)
    with pytest.raises(opju.OriginFormatError, match="unplotted worksheet value"):
        originworksheet.plan(raw, before, after, layout)


@pytest.mark.parametrize(
    ("value", "widened"),
    [(2.375, True), ("", True), (2**31, True), (-(2**31), False), (2**31 - 1, False)],
)
def test_time_axis_uses_double_only_when_required_for_the_edit(value, widened):
    raw = (IRIS.parent / "fmri.opju").read_bytes()
    layout = {}
    _, page, _, _ = originchart.import_page(raw, ENGINE, fields={}, layout=layout)
    before = page["model"]["dataset"]
    after = deepcopy(before)
    axis = "Book2_A"
    after["columns"][axis][2] = value
    previous, _ = layout["worksheet_views"][axis]
    _, end = opju._column_payload(raw, previous, opju.MAX_JSON_NODES)
    suffix = raw[previous.start + end : previous.end]
    edits = originworksheet.plan(raw, before, after, layout)
    assert edits.widened_columns == ([axis] if widened else [])
    assert not edits.plot_ends
    restored = originwrite._assemble(raw, edits.packets)
    layout = {}
    _, chart, _, _ = originchart.import_page(restored, ENGINE, fields={}, layout=layout)
    assert chart["model"]["dataset"] == after
    assert chart["model"]["series"] == page["model"]["series"]
    assert chart["binding"]["legend"] == page["binding"]["legend"]
    column, _ = layout["worksheet_views"][axis]
    assert column.used == previous.used and column.rows == previous.rows
    assert column.width == (8 if widened else 4)
    assert (column.checksum is not None) == widened
    physical, end = opju._column_payload(restored, column, opju.MAX_JSON_NODES)
    assert physical[0] == 0
    assert all(opju.is_missing(x) if widened else x == 0 for x in physical[column.used :])
    # The unframed numeric stream ends before its terminator. Conversion of the
    # column also preserves all following records belonging to the next dataset.
    start = column.start + end
    assert restored[start : start + len(suffix)] == suffix
    old, new = opju.read_graphs(raw)[2], opju.read_graphs(restored)[2]
    for k, r in old.items():
        if k != axis:
            assert raw[r.start : r.end] == restored[new[k].start : new[k].end]
