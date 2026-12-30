"""Formula guide lines follow the grid colour until they are given their own."""

import re
from functools import partial
from pathlib import Path

from support.origin_http import import_origin_page, post_origin_copy, read_origin_copy
from tavotto.engine import originchart, originreplay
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
