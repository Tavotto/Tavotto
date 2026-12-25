"""Reversing an axis in a saved Origin copy exchanges its two ends, nothing else."""

from __future__ import annotations

from pathlib import Path

from support.origin_http import post_origin_copy, read_origin_copy
from test_chart_native_api import _render, project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


def _open(client, name, data):
    reply = client.post(f"/api/assets/import?name={name}", data=data)
    assert reply.status_code == 201, reply.get_json()
    return reply.get_json()


def _save(client, opened, page, value, prop):
    edits = page["overrides"] + [dict(gid="axes_0", prop=prop, value=value)]
    hot = _render(client, page["chart"], edits, file=opened["id"])
    return post_origin_copy(
        client, opened["id"], page, chart=page["chart"], patches=edits, render=hot
    )


def test_a_reversed_axis_can_be_turned_back_after_reopening(project):
    client, _ = project
    opened = _open(client, "a.opju", (FIXTURES / "gStackedCol.opju").read_bytes())
    for number, target in enumerate((True, False)):
        page = opened["imported_chart"]
        reply = _save(client, opened, page, target, "invert_x")
        assert reply.status_code == 201, reply.get_json()
        opened = _open(client, f"saved{number}.opju", read_origin_copy(reply.get_json()))
        axes = opened["imported_chart"]["chart"]["model"]["axes"][0]
        assert bool(axes.get("invert_x")) is target
        assert not axes.get("invert_y")


def test_reversing_a_labelled_grid_is_refused_with_its_reason(project):
    client, _ = project
    opened = _open(client, "grid.opju", (FIXTURES / "HeatmapGroup.opju").read_bytes())
    page = opened["imported_chart"]
    value = not page["chart"]["model"]["axes"][0].get("invert_y")
    reply = _save(client, opened, page, value, "invert_y")
    assert reply.status_code == 409, reply.get_json()
    assert reply.json["code"] == "origin_copy_axis_reverse"
    assert reply.json["params"]["axis"] == "y"
