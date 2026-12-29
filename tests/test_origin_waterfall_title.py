"""瀑布图横轴标题：Origin 按另存的小数位置重画，挪动要连它一起写。"""

import struct
from pathlib import Path

import pytest

from tavotto.engine import originchart, originsoftsave
from test_chart_native_api import _render, project as native_project
from test_origin_color_scale import _copy, _import, _save

project = native_project
FIXTURE = Path(__file__).parent / "fixtures/origin/originlab/waterfallinset.opju"
STORED = bytes.fromhex("551974df8c42893f7562f0f700b9f9c0")
ENGINE = {"tavotto": "test", "matplotlib": "test", "numpy": "test"}


def test_title_fraction_is_offered_to_the_writer():
    raw = FIXTURE.read_bytes()
    fields: dict = {}
    originchart.import_page(raw, ENGINE, page="Graph2", fields=fields)
    payload, (x, per_count, base), encoding = fields[("axes_0.xlabel", "title_fraction")]
    assert encoding == "axis_title_fraction"
    assert x == struct.unpack("<d", STORED[:8])[0]
    assert base == 0
    # 9 个计数在 Origin 2027 里读成 x=49.5615（轴范围 10..70）。
    assert round(40 + (x + 9 * per_count) * 60, 2) == 49.56
    assert raw[payload[0] : payload[1]].count(STORED[:4]) == 1


def test_moving_the_title_rewrites_the_stored_position(project):
    client, _ = project
    body = _import(client, FIXTURE.read_bytes(), "Graph2")
    before = _render(client, body["chart"], body["patches"], file=body["id"])
    title = next(e for e in before["manifest"]["elements"] if e["gid"] == "axes_0.xlabel")
    x, y = title["anchor"]
    move = {"gid": "axes_0.xlabel", "prop": "pos_frac", "value": [x + 0.1, y - 0.05]}
    body["patches"] = [*body["patches"], move]

    # 纵向写不进这类标题：照存横向，纵向保持原值并列出，不停下来要人确认。
    _, response = _save(client, body)
    assert response.status_code == 201, response.json
    missed = {(e["gid"], e["prop"]) for e in response.json["not_saved"]}
    # 只挪了位置：清单里只列位置，不再连带列它的轮廓。
    assert missed == {("axes_0.xlabel", "pos_frac")}

    saved = _copy(response)
    at = saved.find(STORED[8:]) - 8
    assert at > 0, "纵向的小数不改"
    moved = struct.unpack_from("<d", saved, at)[0]
    assert round(40 + moved * 60, 2) == 49.56


def test_a_sideways_move_is_not_saved_as_step_counts_alone(project):
    # 曾经报存回成功、本应用重开也挪了，Origin 里标题却不动：它只认另存的小数。
    client, _ = project
    body = _import(client, FIXTURE.read_bytes(), "Graph2")
    before = _render(client, body["chart"], body["patches"], file=body["id"])
    title = next(e for e in before["manifest"]["elements"] if e["gid"] == "axes_0.xlabel")
    x, y = title["anchor"]
    body["patches"] = [
        *body["patches"],
        dict(gid="axes_0.xlabel", prop="pos_frac", value=[x + 0.1, y]),
    ]
    response = _save(client, body)[1]
    if response.status_code == 409:  # 按工程步长取整后的位置
        body["patches"][-1] = response.json["params"]["patches"][0]
        response = _save(client, body)[1]
    assert response.status_code == 201 and not response.json.get("not_saved"), response.json
    saved = _copy(response)
    moved = struct.unpack_from("<d", saved, saved.find(STORED[8:]) - 8)[0]
    assert moved - struct.unpack("<d", STORED[:8])[0] > 0.1


def test_waterfall_titles_without_a_stored_position_get_one():
    # waterfallcolorfill 两个标题的小数都是 0（自动），只写计数 Origin 里不动。
    fields: dict = {}
    raw = (FIXTURE.parent / "waterfallcolorfill.opju").read_bytes()
    originchart.import_page(raw, ENGINE, fields=fields)
    for gid in ("axes_0.xlabel", "axes_0.ylabel"):
        _, (x, per_count, base), _ = fields[(gid, "title_fraction")]
        assert (x, base) == (0.0, 0)
        assert 0 < per_count < 0.05


@pytest.mark.parametrize(
    "name,page", [("waterfallinset", "Graph2"), ("waterfallcolorfill", "Graph1")]
)
@pytest.mark.parametrize("dy", [0, -0.07])
def test_a_moved_title_reopens_where_it_was_saved(project, name, page, dy):
    # 自动位置带抬高量；存回的横向位置不能因此在重开后走样。
    client, _ = project
    body = _import(client, (FIXTURE.parent / f"{name}.opju").read_bytes(), page)

    def view(panel):
        return _render(client, panel["chart"], panel["patches"], file=panel["id"])

    def title(rendered):
        return next(e for e in rendered["manifest"]["elements"] if e["gid"] == "axes_0.xlabel")

    x, y = title(view(body))["anchor"]
    move = {"gid": "axes_0.xlabel", "prop": "pos_frac", "value": [x + 0.1, y + dy]}
    body["patches"] = [*body["patches"], move]
    response = _save(client, body)[1]
    if response.status_code == 409:  # 横向要按工程的步长取整，先看预览
        assert not dy
        [offered] = response.json["params"]["patches"]
        assert offered["value"][1] == y
        body["patches"][-1] = offered
        response = _save(client, body)[1]
    missed = {(e["gid"], e["prop"]) for e in response.json.get("not_saved", [])}
    if dy:
        assert missed == {("axes_0.xlabel", "pos_frac")}
    else:
        assert not missed
    drawn = title(view(body))["anchor"]
    assert drawn[0] == pytest.approx(x + 0.1, abs=0.01)
    assert drawn[1] == pytest.approx(y + dy, abs=1e-6)
    copied = _copy(response)
    again = _import(client, copied, page)
    reopened = title(view(again))["anchor"]
    # 重开后横向是想要的值，纵向是原值。
    assert reopened == pytest.approx([drawn[0], y], abs=0.01)
    if not dy:
        assert view(again)["svg"] == view(body)["svg"]
    # 不改任何东西再存一次，得到同一份字节，位置不会逐次漂移。
    assert _copy(_save(client, again)[1]) == copied


def test_a_listed_position_takes_the_outline_with_it_only_when_nothing_else_changed():
    moved = ("style", "axes_0.xlabel", "pos_frac")
    outline = {**originsoftsave.appearance(), "gid": "axes_0.xlabel", "prop": "geometry"}

    def listed(changed):
        entries = originsoftsave.report("Graph1", [moved], [outline], changed=changed)
        return [entry["prop"] for entry in entries]

    assert listed({moved[1:]}) == ["pos_frac"]
    # A new size redraws the outline too, and that is something else not saved.
    assert sorted(listed({moved[1:], ("axes_0.xlabel", "fontsize")})) == ["geometry", "pos_frac"]


def test_a_waterfall_title_is_drawn_where_its_stored_share_puts_it():
    result = originchart.import_page(FIXTURE.read_bytes(), ENGINE, page="Graph2")
    chart = next(part for part in result if isinstance(part, dict) and "model" in part)
    axis = next(a for a in chart["model"]["axes"] if "xlabel_tick_clearance" in a)
    share = struct.unpack("<d", STORED[:8])[0]
    # 图层宽的 1.2%，即标题中心在 Origin 2027 里偏右的 6.24 pt。
    clearance = axis["xlabel_tick_clearance"]
    assert clearance["offset_share"] == share and clearance["offset_pt"][0] == 0
    assert share * axis["rect"][2] == pytest.approx(6.24, abs=0.01)


@pytest.mark.parametrize("share", [float("nan"), float("inf"), 1e6])
def test_a_stored_share_no_title_could_stand_at_leaves_the_counts(project, share):
    raw = FIXTURE.read_bytes()
    assert raw.count(STORED[:8]) == 1
    damaged = raw.replace(STORED[:8], struct.pack("<d", share))
    client, _ = project
    body = _import(client, damaged, "Graph2")
    axis = next(a for a in body["chart"]["model"]["axes"] if "xlabel_tick_clearance" in a)
    assert "offset_share" not in axis["xlabel_tick_clearance"]
    _render(client, body["chart"], body["patches"], file=body["id"])
    fields: dict = {}
    originchart.import_page(damaged, ENGINE, page="Graph2", fields=fields)
    assert ("axes_0.xlabel", "title_fraction") not in fields
