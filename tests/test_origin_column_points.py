"""Columns that carry their own brush: a whole-plot line pattern or single recoloured bars."""

import re
import xml.etree.ElementTree as ET
from functools import partial
from pathlib import Path

import pytest

from support.origin_http import import_origin_page, post_origin_copy, read_origin_copy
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


# 原来没有单独设色的柱改色：照同页已有的逐点记录新增一条，原记录不动。
@pytest.mark.parametrize(("page", "bar"), [("Point", 6), ("GroupPoint", 4)])
def test_recolouring_a_bar_without_its_own_record_adds_one(project, page, bar):
    client, _ = project
    file, panel = _upload(client, page)
    gid = f"axes_0.barseries_0.bar_{bar}"
    before = _bar_inks(panel)
    assert (gid, "facecolor") not in before
    edits = [*panel["overrides"], {"gid": gid, "prop": "facecolor", "value": "#00AA00"}]
    data = _save(client, file, panel, edits)
    reply = client.post(f"/api/assets/import?name=new-{page}.opju&page={page}", data=data)
    assert reply.status_code in (200, 201), reply.get_json()
    after = _bar_inks(reply.get_json()["imported_chart"])
    assert after == {**before, (gid, "facecolor"): "#00AA00"}


def test_several_new_records_and_an_outline_are_written_together(project):
    client, _ = project
    file, panel = _upload(client, "Point")
    before = _bar_inks(panel)
    wanted = {
        ("axes_0.barseries_0.bar_4", "facecolor"): "#0000FF",
        ("axes_0.barseries_0.bar_6", "facecolor"): "#00AA00",
        ("axes_0.barseries_0.bar_8", "edgecolor"): "#FF00FF",
        ("axes_0.barseries_0.bar_2", "facecolor"): "#000000",
    }
    edits = [
        *panel["overrides"],
        *({"gid": gid, "prop": prop, "value": v} for (gid, prop), v in wanted.items()),
    ]
    data = _save(client, file, panel, edits)
    reply = client.post("/api/assets/import?name=several.opju&page=Point", data=data)
    assert reply.status_code == 201, reply.get_json()
    assert _bar_inks(reply.get_json()["imported_chart"]) == {**before, **wanted}


def test_the_first_point_record_of_a_page_is_written_from_the_template(project):
    client, _ = project
    file, panel = _upload(client, "Plain")
    assert not _bar_inks(panel)
    wanted = {
        ("axes_0.barseries_0.bar_6", "facecolor"): "#00AA00",
        ("axes_0.barseries_0.bar_1", "edgecolor"): "#FF00FF",
    }
    edits = [
        *panel["overrides"],
        *({"gid": gid, "prop": prop, "value": v} for (gid, prop), v in wanted.items()),
    ]
    data = _save(client, file, panel, edits)
    reply = client.post("/api/assets/import?name=first.opju&page=Plain", data=data)
    assert reply.status_code == 201, reply.get_json()
    assert _bar_inks(reply.get_json()["imported_chart"]) == wanted


# Origin 给同一页的逐点记录按 Style、Style1… 取名，新增的记录不和已有的重名。
def test_new_records_take_unused_names(project):
    client, _ = project
    file, panel = _upload(client, "Point")
    edits = [
        *panel["overrides"],
        *(
            {"gid": f"axes_0.barseries_0.bar_{n}", "prop": "facecolor", "value": "#0000FF"}
            for n in (4, 6)
        ),
    ]
    data = _save(client, file, panel, edits)
    (_, _, [layer], stop), *_ = originchart.select_page(data, "Point")
    headers = partial(opju.layer_prefixes(data, layer, stop), data, layer, stop)
    names = originbarcolors.point_names(headers)
    assert len(names) == len(set(names)) and {b"Style1", b"Style2"} <= set(names)


# 模板只对取出它的那版工程格式写；别的版本要写进"没写进去"的清单，不能悄悄丢。
def test_an_older_project_lists_the_single_bar_colour_as_unsaved(project):
    client, _ = project
    data = (Path(__file__).parent / "fixtures/origin/originlab/ColumnLine.opju").read_bytes()
    assert not data.startswith(originbarcolors._PLAIN_VERSION)
    file, panel = import_origin_page(client, "older.opju", data)
    gid = "axes_0.barseries_0.bar_0"
    edits = [*panel["overrides"], {"gid": gid, "prop": "facecolor", "value": "#00AA00"}]
    hot = _render(client, panel["chart"], edits, file=file)
    saved = post_origin_copy(client, file, panel, chart=panel["chart"], patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    listed = {(item["gid"], item["prop"]) for item in saved.get_json()["not_saved"]}
    assert (gid, "facecolor") in listed


def test_the_embedded_template_carries_no_names_from_its_source():
    words = re.findall(rb"[ -~]{4,}", originbarcolors.PLAIN_SOURCE)
    assert words == [b"Style", b"WaZz", b"SYSTEM"]
    assert not re.search(rb"(?:[ -~]\0){3,}", originbarcolors.PLAIN_SOURCE)


def _reopen(client, page, data):
    # 同一份字节再次导入答 200。
    reply = client.post(f"/api/assets/import?name={page}-saved.opju&page={page}", data=data)
    assert reply.status_code in (200, 201), reply.get_json()
    asset = reply.get_json()
    return asset["id"], asset["imported_chart"]


def _point_rows(data, page):
    """The rows the page's point records name, and those records' own names."""
    (_, _, [layer], stop), *_ = originchart.select_page(data, page)
    headers = partial(opju.layer_prefixes(data, layer, stop), data, layer, stop)
    rows = [
        int.from_bytes(point[4:8], "little")
        for *_, point in originbarcolors.point_records(data, headers, stop)
    ]
    return sorted(rows), originbarcolors.point_names(headers)


# Origin 清掉单点设色时整条记录一起删；还原也照做，不留下读不回的空记录。
@pytest.mark.parametrize(("page", "kept"), [("Point", [2]), ("Plain", [])])
def test_restoring_recoloured_bars_removes_their_records(project, page, kept):
    client, _ = project
    file, panel = _upload(client, page)
    gids = [f"axes_0.barseries_0.bar_{n}" for n in (4, 6, 7)]
    edits = [
        *panel["overrides"],
        *({"gid": gid, "prop": "facecolor", "value": "#0000FF"} for gid in gids),
    ]
    data = _save(client, file, panel, edits)
    again, reopened = _reopen(client, page, data)
    # 依次还原：中间一根、第一条新增的（紧挨着模板）、其余全部。
    for restore in ([gids[1]], [gids[0]], [gids[2]]):
        rows, _names = _point_rows(data, page)
        edits = [e for e in reopened["overrides"] if e["gid"] not in restore]
        data = _save(client, again, reopened, edits)
        after, names = _point_rows(data, page)
        assert len(after) == len(rows) - 1 and len(names) == len(set(names))
        again, reopened = _reopen(client, page, data)
    assert _point_rows(data, page)[0] == kept
    # 删干净以后还能再改色。
    edits = [*reopened["overrides"], {"gid": gids[1], "prop": "facecolor", "value": "#00AA00"}]
    data = _save(client, again, reopened, edits)
    assert _point_rows(data, page)[0] == sorted([*kept, 6])


# 一次里还原一根、又给另一根新增记录：两处改动挨在一起也要都写对。
def test_restoring_one_bar_while_recolouring_another(project):
    client, _ = project
    file, panel = _upload(client, "Point")
    before = _bar_inks(panel)
    first = next(iter(before))
    other = "axes_0.barseries_0.bar_6"
    edits = [
        *(e for e in panel["overrides"] if (e["gid"], e["prop"]) != first),
        {"gid": other, "prop": "facecolor", "value": "#00AA00"},
    ]
    data = _save(client, file, panel, edits)
    _, reopened = _reopen(client, "Point", data)
    assert _bar_inks(reopened) == {(other, "facecolor"): "#00AA00"}
