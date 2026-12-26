"""A mirrored axis draws the opposite edge even when the layer has no frame."""

from pathlib import Path

import pytest

from support.origin_http import import_origin_page, post_origin_copy, read_origin_copy
from tavotto.engine import originchart, originwrite
from test_origin_curves_http import _render, project  # noqa: F401

SAMPLE = Path(__file__).parent / "fixtures/origin/originlab/gStackedLines.opju"
ENGINE = {"tavotto": "test", "matplotlib": "test", "numpy": "test"}


def test_mirrored_axes_close_the_box():
    _, chart, edits, _ = originchart.import_page(SAMPLE.read_bytes(), ENGINE)
    spines = {e["prop"]: e["value"] for e in edits if e["gid"] == "axes_0" and e["prop"] in SIDES}
    assert spines == dict.fromkeys(SIDES, True)
    # The tick labels keep following the axis they belong to.
    assert chart["model"]["axes"][0]["tick_label_spines"] == {"x": "bottom", "y": "left"}


SIDES = ("spine_bottom", "spine_top", "spine_left", "spine_right")


@pytest.mark.parametrize("start", [(True, True), (False, False)])
@pytest.mark.parametrize("wanted", [(True, True), (False, False), (True, False), (False, True)])
def test_each_edge_of_a_mirrored_pair_saves_and_reads_back(project, start, wanted):  # noqa: F811
    """Origin draws the mirrored edge with the line of the axis it copies."""
    client, _ = project

    def save(file, page, values):
        patches = [
            *page["overrides"],
            *(
                dict(gid="axes_0", prop=prop, value=value)
                for prop, value in zip(("spine_left", "spine_right"), values, strict=True)
            ),
        ]
        hot = _render(client, page["chart"], patches, file=file)
        response = post_origin_copy(
            client, file, page, chart=page["chart"], patches=patches, render=hot
        )
        assert response.status_code == 201, response.get_json()
        data = read_origin_copy(response.get_json())
        return import_origin_page(client, "copy.opju", data, statuses=(200, 201))

    def shown(page):
        values = {p["prop"]: p["value"] for p in page["overrides"] if p["gid"] == "axes_0"}
        return values.get("spine_left", True), values.get("spine_right", True)

    file, page = import_origin_page(client, "mirrored.opju", SAMPLE.read_bytes())
    if start != (True, True):
        file, page = save(file, page, start)
    assert shown(page) == start
    assert shown(save(file, page, wanted)[1]) == wanted


# The records of the lower and left edges, which are drawn, and of their dormant partners.
EDGES = {"x": ("spine_bottom", "spine_top", 3), "y": ("spine_left", "spine_right", 9)}
RED, WIDE = bytes.fromhex("ff000001"), (2000).to_bytes(2, "little")
PENS = {"color": (362, RED, "#FF0000", "#336699"), "linewidth": (21, WIDE, 4.0, 2.5)}


def _with_source_pen(dim, prop):
    """The sample with another pen on the drawn edge only; its partner keeps the old one."""
    raw = SAMPLE.read_bytes()
    layout = {}
    originchart.import_page(raw, ENGINE, layout=layout)
    start, payload, end = layout["axis_frames"][EDGES[dim][2]]
    record = bytearray(raw[payload:end])
    offset, data, *_ = PENS[prop]
    originwrite._replace_sparse(record, offset, data, allow_resize=True)
    framed = b"\x80" + originwrite._varbytes(len(record)) + record
    return originwrite._assemble(raw, {(start, end): framed})


def _pens(edits, dim, prop):
    values = {e["prop"]: e["value"] for e in edits if e["gid"] == "axes_0"}
    return [values[f"{side}_{prop}"] for side in EDGES[dim][:2]]


@pytest.mark.parametrize("prop", PENS)
@pytest.mark.parametrize("dim", EDGES)
def test_a_mirrored_edge_takes_the_pen_of_the_axis_it_copies(project, dim, prop):  # noqa: F811
    client, _ = project
    file, page = import_origin_page(client, "pen.opju", _with_source_pen(dim, prop))
    *_, native, other = PENS[prop]
    assert _pens(page["overrides"], dim, prop) == [native, native]
    shown = _render(client, page["chart"], page["overrides"], file=file)["manifest"]
    axes = next(e for e in shown["elements"] if e["gid"] == "axes_0")
    fields = {f["prop"]: f.get("value") for f in axes["editable"]}
    drawn = [fields[f"{side}_{prop}"] for side in EDGES[dim][:2]]
    assert [str(v).lower() for v in drawn] == [str(native).lower()] * 2
    # Changing either edge changes the shared pen, and the project keeps it.
    for side in EDGES[dim][:2]:
        edits = [*page["overrides"], dict(gid="axes_0", prop=f"{side}_{prop}", value=other)]
        cold = _save(client, file, page, edits)[1]
        assert [str(v).lower() for v in _pens(cold["overrides"], dim, prop)] == [
            str(other).lower()
        ] * 2


@pytest.mark.parametrize("prop", PENS)
@pytest.mark.parametrize("dim", EDGES)
def test_the_far_edge_kept_alone_keeps_the_mirrored_pen(project, dim, prop):  # noqa: F811
    client, _ = project
    near, far, _ = EDGES[dim]
    file, page = import_origin_page(client, "pen.opju", _with_source_pen(dim, prop))
    edits = [*page["overrides"], dict(gid="axes_0", prop=near, value=False)]
    cold = _save(client, file, page, edits)[1]
    values = {p["prop"]: p["value"] for p in cold["overrides"] if p["gid"] == "axes_0"}
    assert (values.get(near, True), values.get(far, True)) == (False, True)
    assert _pens(cold["overrides"], dim, prop)[1] == PENS[prop][2]


def _with_far_axis_only(dim, prop):
    """The sample with its drawn axis moved to the far edge, so the near edge is the mirror."""
    raw = SAMPLE.read_bytes()
    layout = {}
    originchart.import_page(raw, ENGINE, layout=layout)
    index = EDGES[dim][2]
    offset, data, *_ = PENS[prop]
    changes = {}
    # An axis has its own edge when byte 38 of its frame is on.
    for frame, fields in ((index, ((38, b"\x00"),)), (index + 2, ((38, b"\x40"), (offset, data)))):
        start, payload, end = layout["axis_frames"][frame]
        record = bytearray(raw[payload:end])
        for at, value in fields:
            originwrite._replace_sparse(record, at, value, allow_resize=True)
        changes[start, end] = b"\x80" + originwrite._varbytes(len(record)) + record
    return originwrite._assemble(raw, changes)


@pytest.mark.parametrize("prop", PENS)
@pytest.mark.parametrize("dim", EDGES)
def test_a_mirrored_near_edge_takes_and_saves_the_far_pen(project, dim, prop):  # noqa: F811
    client, _ = project
    file, page = import_origin_page(client, "near.opju", _with_far_axis_only(dim, prop))
    *_, native, other = PENS[prop]
    assert _pens(page["overrides"], dim, prop) == [native, native]
    for side in EDGES[dim][:2]:
        edits = [*page["overrides"], dict(gid="axes_0", prop=f"{side}_{prop}", value=other)]
        cold = _save(client, file, page, edits)[1]
        assert [str(v).lower() for v in _pens(cold["overrides"], dim, prop)] == [
            str(other).lower()
        ] * 2
    # The mirrored edge kept alone gets an axis of its own with the pen it was drawn with.
    near, far, _ = EDGES[dim]
    edits = [*page["overrides"], dict(gid="axes_0", prop=far, value=False)]
    cold = _save(client, file, page, edits)[1]
    values = {p["prop"]: p["value"] for p in cold["overrides"] if p["gid"] == "axes_0"}
    assert (values.get(near, True), values.get(far, True)) == (True, False)
    assert _pens(cold["overrides"], dim, prop)[0] == native


def _save(client, file, page, patches):
    hot = _render(client, page["chart"], patches, file=file)
    response = post_origin_copy(
        client, file, page, chart=page["chart"], patches=patches, render=hot
    )
    assert response.status_code == 201, response.get_json()
    data = read_origin_copy(response.get_json())
    return import_origin_page(client, "copy.opju", data, statuses=(200, 201))


def test_the_far_edge_keeps_a_pen_changed_in_the_same_edit(project):  # noqa: F811
    client, _ = project
    file, page = import_origin_page(client, "pen.opju", SAMPLE.read_bytes())
    changes = {"spine_left": False, "spine_left_color": "#336699", "spine_left_linewidth": 2.5}
    edits = [*page["overrides"], *(dict(gid="axes_0", prop=p, value=v) for p, v in changes.items())]
    cold = _save(client, file, page, edits)[1]
    values = {p["prop"]: p["value"] for p in cold["overrides"] if p["gid"] == "axes_0"}
    assert (values["spine_right_color"], values["spine_right_linewidth"]) == ("#336699", 2.5)
    assert (values.get("spine_left", True), values.get("spine_right", True)) == (False, True)
