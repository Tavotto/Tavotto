"""Formula guide lines follow the grid colour until they are given their own."""

import re
from functools import partial
from pathlib import Path

import pytest

from support.origin_http import import_origin_page, post_origin_copy, read_origin_copy
from tavotto.engine import opju, originchart, originreplay
from test_chart_native_api import _render, project  # noqa: F401

RAW = Path(__file__).parent / "fixtures/origin/originlab/Tripartite.opju"
ENGINE = {"tavotto": "t", "matplotlib": "t", "numpy": "t"}


def _pens(chart):
    axis = chart["model"]["axes"][0]
    return {g["pen"]["color"] for g in axis["power_guides"]}


def test_following_guides_take_the_grid_colour_and_a_chosen_colour_survives(project):  # noqa: F811
    client, _ = project
    load = partial(import_origin_page, client, "Tripartite.opju&page=Graph1")
    asset, page = load(RAW.read_bytes())
    # 记录里存的是 #C0C0C0；Origin 实际按网格的 #D2D2D2 画。
    assert _pens(page["chart"]) == {"#D2D2D2"}

    hot = _render(client, page["chart"], page["overrides"], file=asset)
    gid = re.search(r'id="(axes_0\.lines_2)"', hot["svg"])[1]
    edits = [*page["overrides"], {"gid": gid, "prop": "color", "value": "#FF0000"}]
    hot = _render(client, page["chart"], edits, file=asset)
    saved = post_origin_copy(client, asset, page, chart=page["chart"], patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    output = read_origin_copy(saved.get_json())
    _, reopened = load(output)
    assert _pens(reopened["chart"]) == {"#D2D2D2", "#FF0000"}
    # 改过色的那条不再跟随网格，Origin 才会用它自己的颜色。
    assert _follow_flags(output).count(False) == 1
    assert all(_follow_flags(RAW.read_bytes()))


def _follow_flags(raw):
    from tavotto.engine import originreference

    seen = []
    read = originreference.power_collections

    def spy(cartesian, styles):
        guides, known = read(cartesian, styles)
        seen.extend(line.follows_grid for _, line in guides.values())
        return guides, known

    originreference.power_collections = spy
    try:
        originchart.import_page(raw, ENGINE, page="Graph1")
    finally:
        originreference.power_collections = read
    return seen


def test_a_panel_saved_earlier_keeps_the_record_colour():
    chart = originchart.import_page(RAW.read_bytes(), ENGINE, page="Graph1")[1]
    # 早先导入的面板里存的是记录颜色。
    for guide in chart["model"]["axes"][0]["power_guides"]:
        guide["pen"]["color"] = "#C0C0C0"
    options = originreplay.archive_options(chart, chart["model"])
    assert options["native_guide_grid_color"] is False


def test_a_panel_saved_earlier_still_saves_everything(project, monkeypatch):  # noqa: F811
    client, _ = project
    read = originchart.import_selected_page

    def former(*args, **kwargs):
        return read(*args, **{**kwargs, "native_guide_grid_color": False})

    def left_out(name):
        asset, page = import_origin_page(client, name, RAW.read_bytes())
        edit = {"gid": "axes_0", "prop": "spine_left_linewidth", "value": 2.0}
        edits = [*page["overrides"], edit]
        hot = _render(client, page["chart"], edits, file=asset)
        saved = post_origin_copy(
            client, asset, page, chart=page["chart"], patches=edits, render=hot
        )
        assert saved.status_code == 201, saved.get_json()
        return _pens(page["chart"]), len(saved.get_json().get("not_saved") or ())

    today = left_out("today.opju&page=Graph1")
    # 早先导入的面板：素材里嵌着记录颜色。
    monkeypatch.setattr(originchart, "import_selected_page", former)
    asset, page = import_origin_page(client, "earlier.opju&page=Graph1", RAW.read_bytes())
    monkeypatch.undo()
    assert _pens(page["chart"]) == {"#C0C0C0"} and today[0] == {"#D2D2D2"}
    edit = {"gid": "axes_0", "prop": "spine_left_linewidth", "value": 2.0}
    edits = [*page["overrides"], edit]
    hot = _render(client, page["chart"], edits, file=asset)
    saved = post_origin_copy(client, asset, page, chart=page["chart"], patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    assert len(saved.get_json().get("not_saved") or ()) == today[1]


# 均值线等其它参考线存的是同一个“用自己的颜色”位；默认灰线改色时一样要置位。
def test_a_recoloured_default_mean_line_stops_following(project):  # noqa: F811
    client, _ = project
    raw = (RAW.parent / "BoxHist.opju").read_bytes()
    load = partial(import_origin_page, client, statuses=(200, 201))
    asset, page = load("BoxHist.opju&page=Graph2", raw)
    hot = _render(client, page["chart"], page["overrides"], file=asset)
    ids = re.findall(r'id="(axes_0\.lines_\d+)"', hot["svg"])
    gray = [
        gid
        for gid in ids
        if "stroke: #c0c0c0" in hot["svg"].split(f'id="{gid}"')[1].split("</g>")[0]
    ]
    assert gray, ids
    edits = [*page["overrides"], {"gid": gray[0], "prop": "color", "value": "#00AA00"}]
    hot = _render(client, page["chart"], edits, file=asset)
    saved = post_origin_copy(client, asset, page, chart=page["chart"], patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    assert saved.get_json().get("not_saved") in (None, [])
    output = read_origin_copy(saved.get_json())
    assert _own_count(output, "Graph2") == _own_count(raw, "Graph2") + 1


def _own_count(raw, page):
    from tavotto.engine import originaxisstyle, originreference

    lines, bodies = [], []
    line_init = originreference.ReferenceLine.__init__
    body_init = originaxisstyle.Cartesian.__init__

    def line_spy(self, *args, **kwargs):
        line_init(self, *args, **kwargs)
        lines.append(self)

    def body_spy(self, *args, **kwargs):
        body_init(self, *args, **kwargs)
        bodies.append(self)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(originreference.ReferenceLine, "__init__", line_spy)
        patch.setattr(originaxisstyle.Cartesian, "__init__", body_spy)
        originchart.import_page(raw, ENGINE, page=page)
    own = 0
    for line in lines:
        start = line.record[1]
        left, right = line.pen["own"]
        own += opju.varint(bodies[-1].body[start + left : start + right], 0)[0] & 1
    return own


# 只改线宽或线型也要脱离“跟随”，并把画面上的网格色写进记录，不能露出记录里的旧灰。
@pytest.mark.parametrize(("prop", "value"), [("linewidth", 2.0), ("linestyle", "--")])
def test_a_width_or_style_edit_stops_following_and_keeps_the_shown_colour(
    project,  # noqa: F811
    prop,
    value,
):
    client, _ = project
    load = partial(import_origin_page, client, statuses=(200, 201))
    asset, page = load("Tripartite.opju&page=Graph1", RAW.read_bytes())
    edits = [*page["overrides"], {"gid": "axes_0.lines_2", "prop": prop, "value": value}]
    hot = _render(client, page["chart"], edits, file=asset)
    saved = post_origin_copy(client, asset, page, chart=page["chart"], patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    output = read_origin_copy(saved.get_json())
    assert _follow_flags(output).count(False) == 1
    assert _record_colours(output) == {"#C0C0C0", "#D2D2D2"}
    _, reopened = load(f"{prop}.opju&page=Graph1", output)
    assert _pens(reopened["chart"]) == {"#D2D2D2"}


def _record_colours(raw):
    """What each record stores, before the follow rule replaces it."""
    from tavotto.engine import originreference

    seen = []
    init = originreference.ReferenceLine.__init__

    def spy(self, *args, **kwargs):
        init(self, *args, **kwargs)
        seen.append(self.style["color"])

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(originreference.ReferenceLine, "__init__", spy)
        originchart.import_page(raw, ENGINE, page="Graph1")
    return set(seen)


# 早先导入的面板（参考线是记录里的灰）改别的东西再存，不能因为读法变了被拒或变色。
def test_a_panel_imported_earlier_still_saves_with_its_guide_colour(project, monkeypatch):  # noqa: F811
    client, _ = project
    read = originchart.import_selected_page

    def former(*args, **kwargs):
        return read(*args, **{**kwargs, "native_guide_grid_color": False})

    with monkeypatch.context() as patch:
        patch.setattr(originchart, "import_selected_page", former)
        asset, page = import_origin_page(
            client, "Tripartite.opju&page=Graph1", RAW.read_bytes(), statuses=(200, 201)
        )
    assert _pens(page["chart"]) == {"#C0C0C0"}
    edits = [*page["overrides"], {"gid": "axes_0.lines_0", "prop": "color", "value": "#00AA00"}]
    hot = _render(client, page["chart"], edits, file=asset)
    saved = post_origin_copy(client, asset, page, chart=page["chart"], patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    assert saved.get_json().get("not_saved") in (None, [])
    assert all(_follow_flags(read_origin_copy(saved.get_json())))
