"""Columns that carry their own brush: a whole-plot line pattern or single recoloured bars."""

import re
import xml.etree.ElementTree as ET
from functools import partial
from pathlib import Path

import pytest

from support.origin_http import post_origin_copy, read_origin_copy
from tavotto.engine import opju, originbarcolors, originchart
from test_chart_native_api import _render, project as _native_project

project = _native_project
# Some pages of this project must be refused, so it sits with the refused samples.
RAW = (Path(__file__).parent / "fixtures/origin/refused/columns.opju").read_bytes()
ENGINE = dict(tavotto="1", matplotlib="3.11.1", numpy="2.5.2")
POINTS = {
    "Point": {("axes_0.barseries_0.bar_2", "facecolor"): "#FF0000"},
    "PointTwo": {
        ("axes_0.barseries_0.bar_2", "facecolor"): "#FF0000",
        ("axes_0.barseries_0.bar_5", "facecolor"): "#008000",
    },
    "PointEdge": {("axes_0.barseries_0.bar_2", "edgecolor"): "#FF0000"},
    "GroupPoint": {("axes_0.barseries_1.bar_1", "facecolor"): "#000000"},
}


def _upload(client, page, data=RAW):
    reply = client.post(f"/api/assets/import?name={page}.opju&page={page}", data=data)
    assert reply.status_code == 201, reply.get_json()
    asset = reply.get_json()
    return asset["id"], asset["imported_chart"]


def _save(client, file, panel, edits):
    chart = panel["chart"]
    hot = _render(client, chart, edits, file=file)
    saved = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    return read_origin_copy(saved.get_json())


def _bar_inks(panel):
    return {
        (e["gid"], e["prop"]): e["value"]
        for e in panel["overrides"]
        if ".bar_" in e["gid"] and e["prop"] != "visible"
    }


def _point_record(data, page):
    """The page's one per-point record: the span it occupies and its expanded bytes."""
    (_, _, [layer], stop), *_ = originchart.select_page(data, page)
    headers = partial(opju.layer_prefixes(data, layer, stop), data, layer, stop)
    (span,) = originbarcolors.long_point_spans(data, headers, stop)
    return span, bytes(opju.sparse_packet(data[slice(*span)], 431))


@pytest.mark.parametrize("page", sorted(POINTS))
def test_single_bar_inks_open_and_survive_an_untouched_save(project, page):
    client, _ = project
    file, panel = _upload(client, page)
    assert _bar_inks(panel) == POINTS[page]
    assert _save(client, file, panel, panel["overrides"]) == RAW


@pytest.mark.parametrize("page", ["Point", "PointEdge", "GroupPoint"])
def test_recolouring_one_bar_touches_only_its_record(project, page):
    client, _ = project
    file, panel = _upload(client, page)
    ((gid, prop),) = POINTS[page]
    edits = [e for e in panel["overrides"] if (e["gid"], e["prop"]) != (gid, prop)]
    edits.append(dict(gid=gid, prop=prop, value="#1F77B4"))
    copied = _save(client, file, panel, edits)
    changed = next(i for i, (a, b) in enumerate(zip(RAW, copied)) if a != b)
    (old, before), (new, after) = _point_record(RAW, page), _point_record(copied, page)
    assert new[0] == old[0]
    offset = originbarcolors.FILL if prop == "facecolor" else originbarcolors.OUTLINE
    assert len(after) == len(before) == 431
    assert before[:offset] == after[:offset] and before[offset + 4 :] == after[offset + 4 :]
    # 记录前后的内容原样：长度没变时只差记录本身；变长时另有容器的长度字段跟着改。
    grown = new[1] - old[1]
    assert len(copied) == len(RAW) + grown
    assert copied[new[1] : -32] == RAW[old[1] : -32]
    if grown:
        different = [i for i, (a, b) in enumerate(zip(RAW[: old[0]], copied)) if a != b]
        assert len(different) <= 8
    else:
        assert old[0] <= changed and copied[: old[0]] == RAW[: old[0]]
    assert _bar_inks(_upload(client, page, copied)[1])[gid, prop].upper() == "#1F77B4"


@pytest.mark.parametrize(
    ("page", "pattern", "ink"), [("Pattern", "///", "edge"), ("PatternColor", "/", "#FF0000")]
)
def test_a_plain_column_keeps_its_own_line_pattern(project, page, pattern, ink):
    client, _ = project
    file, panel = _upload(client, page)
    (bars,) = panel["chart"]["model"]["series"]
    assert (bars["style"]["hatch"], bars["style"]["hatchcolor"]) == (pattern, ink)
    assert _save(client, file, panel, panel["overrides"]) == RAW
    gid = "axes_0.barseries_0"
    edits = [
        *panel["overrides"],
        dict(gid=gid, prop="hatch", value="xxx"),
        dict(gid=gid, prop="hatchcolor", value="#1F77B4"),
    ]
    again = _upload(client, page, _save(client, file, panel, edits))[1]
    (bars,) = again["chart"]["model"]["series"]
    assert bars["style"]["hatch"] == "xxx"
    assert bars["style"]["hatchcolor"].upper() == "#1F77B4"


def test_a_single_bar_pattern_is_still_refused():
    with pytest.raises(opju.OriginFormatError, match="point brush"):
        originchart.import_page(RAW, ENGINE, page="PointPattern")


def test_an_unclaimed_bar_ink_refuses_the_page(monkeypatch):
    # 成组柱上的逐点色如果没绑到任何一根柱，整页拒开，不静默丢色。
    monkeypatch.setattr(originbarcolors, "bind_group_points", lambda *_: set())
    with pytest.raises(opju.OriginFormatError, match="point annotation"):
        originchart.import_page(RAW, ENGINE, page="GroupPoint")


def test_diagonal_hatch_strokes_run_past_their_tile(project):
    # 线头停在单元角上时，浏览器在拼接处把斜线画出缺口。
    client, _ = project
    file, panel = _upload(client, "PatternColor")
    svg = _render(client, panel["chart"], panel["overrides"], file=file)["svg"]
    tile = ET.fromstring(svg).find(".//{*}pattern[@id='tv-hatch-plot1-0']")
    size = float(tile.get("width"))
    strokes = tile.findall("{*}path")
    assert strokes
    for stroke in strokes:
        x0, _, x1, _ = (float(v) for v in re.findall(r"-?[0-9.]+", stroke.get("d")))
        assert x0 < 0 and x1 > size


@pytest.mark.parametrize("page", ["Pattern", "PatternColor"])
def test_the_colour_key_repeats_the_columns_pattern_pitch(project, page):
    client, _ = project
    file, panel = _upload(client, page)
    page_svg = ET.fromstring(_render(client, panel["chart"], panel["overrides"], file=file)["svg"])
    key = page_svg.find(".//{*}pattern[@id='tv-hatch-key-0']")
    bar = page_svg.find(".//{*}pattern[@id='tv-hatch-plot1-0']")
    assert key is not None and key.get("width") == bar.get("width")
    assert any(
        "url(#tv-hatch-key-0)" in node.get("style", "")
        for node in page_svg.find(".//*[@id='axes_0.legend']").iter()
    )
