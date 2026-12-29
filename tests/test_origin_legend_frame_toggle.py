"""开、关图例框时，预览里图例挪到的位置与重读存回件一致，且只写开关本身。

行式图例框内侧有一圈边距，它跟着框走：开框时图例行往里缩，关框时回到原位。
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from support.origin_http import post_origin_copy, read_origin_copy
from tavotto import app as m
from tavotto.engine import originchart, originsoftsave
from test_chart_native_api import _render, project as _native_project
from test_origin_chart import ENGINE
from test_origin_plot_visibility import _open

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures" / "origin" / "originlab"

#: 开关框时图例要跟着挪的页；DistBoxData 的图例在第二个坐标系上。
PAGES = [
    ("ColumnLine", "Graph1"),
    ("DistBoxData", "Graph1"),
    ("ErrorRectangle", "Graph2"),
    ("LogLog", "Graph2"),
    ("PStackedBarMap", "Graph1"),
    ("StackedBarMap", "Graph1"),
    ("Tripartite", "Graph1"),
    ("Tripartite", "Graph2"),
    ("Tripartite", "Graph4"),
    ("WaferMap", "Graph1"),
    ("glStackedLineSymb", "Graph1"),
]


def _legends(view):
    return {
        e["gid"]: (e, {f["prop"]: f.get("value") for f in e["editable"]})
        for e in view["manifest"]["elements"]
        if e["gid"].endswith(".legend")
    }


def _draw(client, panel, *edits):
    patches = [*panel["patches"], *edits]
    return patches, _render(client, panel["chart"], patches, file=panel["id"])


def _post(client, panel, patches, view):
    return post_origin_copy(
        client, panel["id"], panel, chart=panel["chart"], patches=patches, render=view
    )


def _saved_as_shown(client, panel, page, patches, view):
    """存回不许漏项；存回件重读后，图例与预览在同一位置。

    关框时框色无处可存：先按界面的做法应用“恢复默认样式”，再存一次。
    """
    reply = _post(client, panel, patches, view)
    if reply.status_code == 409:
        assert reply.get_json()["code"] == "origin_copy_legend_frame", reply.get_json()
        reset = reply.get_json()["params"]["patches"]
        keys = {(p["gid"], p["prop"]) for p in reset}
        patches = [p for p in patches if (p["gid"], p["prop"]) not in keys] + reset
        patches, view = _draw(client, {**panel, "patches": []}, *patches)
        reply = _post(client, panel, patches, view)
    assert reply.status_code == 201, reply.get_json()
    assert not reply.get_json().get("not_saved"), reply.get_json()["not_saved"]
    copy = _open(client, read_origin_copy(reply.get_json()), "copy", page)
    reread = _draw(client, copy)[1]
    shown, read = _legends(view), _legends(reread)
    for gid, (element, values) in shown.items():
        if "bbox" in element:
            assert read[gid][0]["bbox"] == pytest.approx(element["bbox"], abs=0.0015), gid
        assert read[gid][1].get("frameon") == values.get("frameon"), gid
    return reread


@pytest.mark.parametrize("name, page", PAGES)
def test_switching_the_legend_box_saves_what_is_shown(project, name, page):
    client = m.app.test_client()
    panel = _open(client, (FIXTURES / f"{name}.opju").read_bytes(), name, page)
    base = _draw(client, panel)[1]
    for gid, (_, values) in _legends(base).items():
        if values.get("frameon") is None:
            continue
        edit = dict(gid=gid, prop="frameon", value=not values["frameon"])
        patches, view = _draw(client, panel, edit)
        _saved_as_shown(client, panel, page, patches, view)


@pytest.mark.parametrize("ops", [("move",), ("font",), ("move", "font")])
@pytest.mark.parametrize(
    "name, page", [("ErrorRectangle", "Graph2"), ("Tripartite", "Graph1"), ("LogLog", "Graph2")]
)
def test_switching_the_box_of_an_edited_legend(project, name, page, ops):
    client = m.app.test_client()
    panel = _open(client, (FIXTURES / f"{name}.opju").read_bytes(), name, page)
    base = _draw(client, panel)[1]
    element, values = _legends(base)["axes_0.legend"]
    x, y, _, h = element["bbox"]
    changes = dict(
        move=dict(gid="axes_0.legend", prop="loc_frac", value=[x - 0.05, y + h + 0.04]),
        font=dict(gid="axes_0.legend", prop="fontsize", value=values["fontsize"] + 4),
    )
    edits = [changes[op] for op in ops]
    frame = dict(gid="axes_0.legend", prop="frameon", value=not values["frameon"])
    patches, view = _draw(client, panel, *edits, frame)
    _saved_as_shown(client, panel, page, patches, view)
    # 撤销开关后回到只做了前面修改时的画面。
    assert _draw(client, panel, *edits)[1]["svg"] != view["svg"]
    assert _draw(client, panel)[1]["svg"] == base["svg"]


@pytest.mark.parametrize("page", ["Graph1", "Graph2", "Graph4"])
def test_switching_off_a_native_frame_asks_before_dropping_its_colour(project, page):
    """黑框是工程原值，关框后无处可存：先提示恢复默认样式，再存就不漏开关。"""
    client = m.app.test_client()
    panel = _open(client, (FIXTURES / "Tripartite.opju").read_bytes(), "Tripartite", page)
    before = _legends(_draw(client, panel)[1])["axes_0.legend"][1]
    assert before["frameon"] is True and before["edgecolor"].upper() == "#000000"
    patches, view = _draw(client, panel, dict(gid="axes_0.legend", prop="frameon", value=False))
    reply = _post(client, panel, patches, view)
    assert reply.status_code == 409, reply.get_json()
    assert {p["prop"] for p in reply.get_json()["params"]["patches"]} == {"facecolor", "edgecolor"}
    _saved_as_shown(client, panel, page, patches, view)


def test_an_older_composite_page_rereads_without_the_new_margin():
    """多层页的每一层也要按旧读法重读，否则旧排版存回时绑定对不上。"""
    raw = (FIXTURES / "DistBoxData.opju").read_bytes()

    def read(**options):
        return originchart.import_page(raw, ENGINE, page="Graph1", **options)[1]

    assert any("framed_outset" in leg for leg in read()["binding"]["legend"])
    older = read(native_framed_outset=False)["binding"]["legend"]
    assert not any("framed_outset" in leg for leg in older)


def test_reset_paints_are_not_written_without_their_switch():
    """开关写不进时，为它恢复的默认框色也不许写进工程。"""
    values = dict(frameon=False, facecolor="#FFFFFF", edgecolor="#333333")
    body = {"patches": [dict(gid="axes_0.legend", prop=k, value=v) for k, v in values.items()]}
    embedded = SimpleNamespace(
        overrides=[dict(gid="axes_0.legend", prop="frameon", value=True)], model={}
    )
    dropped = originsoftsave.without(body, embedded, [("style", "axes_0.legend", "frameon")])
    assert dropped["patches"] == embedded.overrides


def test_a_hidden_frame_paint_the_user_chose_still_asks(project):
    client = m.app.test_client()
    panel = _open(client, (FIXTURES / "Tripartite.opju").read_bytes(), "Tripartite", "Graph1")
    patches, view = _draw(
        client,
        panel,
        dict(gid="axes_0.legend", prop="edgecolor", value="#116633"),
        dict(gid="axes_0.legend", prop="frameon", value=False),
    )
    reply = post_origin_copy(
        client, panel["id"], panel, chart=panel["chart"], patches=patches, render=view
    )
    assert reply.status_code == 409, reply.get_json()
    assert reply.get_json()["code"] == "origin_copy_legend_frame"


@pytest.mark.parametrize("page", ["Graph1", "Graph2", "Graph4"])
def test_moving_a_legend_attached_at_the_right_saves_it_where_shown(project, page):
    client = m.app.test_client()
    panel = _open(client, (FIXTURES / "Tripartite.opju").read_bytes(), "Tripartite", page)
    element, values = _legends(_draw(client, panel)[1])["axes_0.legend"]
    assert values["loc"].endswith("right")
    x, y, _, h = element["bbox"]
    patches, view = _draw(
        client, panel, dict(gid="axes_0.legend", prop="loc_frac", value=[x - 0.05, y + h + 0.04])
    )
    _saved_as_shown(client, panel, page, patches, view)


def test_switching_the_box_of_a_hidden_legend_changes_nothing(project):
    client = m.app.test_client()
    panel = _open(client, (FIXTURES / "WaferMap.opju").read_bytes(), "WaferMap", "Graph1")
    base = _draw(client, panel)[1]
    values = _legends(base)["axes_0.legend"][1]
    assert values["visible"] is False
    frame = dict(gid="axes_0.legend", prop="frameon", value=not values["frameon"])
    patches, view = _draw(client, panel, frame)
    assert view["svg"] == base["svg"]
    _saved_as_shown(client, panel, "Graph1", patches, view)


@pytest.mark.parametrize("moved_before", [False, True])
@pytest.mark.parametrize(
    "name, page", [("ErrorRectangle", "Graph2"), ("Tripartite", "Graph1"), ("LogLog", "Graph2")]
)
def test_dragging_after_switching_the_box_stops_where_dropped(project, name, page, moved_before):
    """拖动写的是 `anchor + 位移`：松手后图例正好挪了这段位移，边距不许再加一次。"""
    client = m.app.test_client()
    panel = _open(client, (FIXTURES / f"{name}.opju").read_bytes(), name, page)
    element, values = _legends(_draw(client, panel)[1])["axes_0.legend"]
    edits = [dict(gid="axes_0.legend", prop="frameon", value=not values["frameon"])]
    if moved_before:
        x, y = element["anchor"]
        edits.append(dict(gid="axes_0.legend", prop="loc_frac", value=[x - 0.03, y + 0.02]))
    patches, view = _draw(client, panel, *edits)
    before = _legends(view)["axes_0.legend"][0]
    x, y = before["anchor"]
    drop = dict(gid="axes_0.legend", prop="loc_frac", value=[x - 0.05, y + 0.04])
    patches = [p for p in edits if p["prop"] != "loc_frac"] + [drop]
    patches, view = _draw(client, panel, *patches)
    after = _legends(view)["axes_0.legend"][0]
    left, top, width, height = before["bbox"]
    assert after["bbox"] == pytest.approx([left - 0.05, top + 0.04, width, height], abs=0.0015)
    _saved_as_shown(client, panel, page, patches, view)
