"""Origin turns a whole legend when its text object is rotated; such pages are refused."""

import struct
from pathlib import Path

import pytest

from support.origin_http import import_origin_page, post_origin_copy, read_origin_copy
from tavotto.engine import opju, originchart, originpack, originwrite
from test_chart_native_api import _render, project as native_project

project = native_project

FIXTURES = Path(__file__).parent / "fixtures/origin"
ENGINE = {"tavotto": "test", "matplotlib": "test", "numpy": "test"}


def _import(raw, page=None):
    fields: dict = {}
    originchart.import_page(raw, ENGINE, page=page, fields=fields, layout={})
    return fields


def _turned(raw, word):
    """Give the legend text record a 90 degree rotation."""
    start, end = word
    assert raw[start] == 128
    size, body = opju.varint(raw, start + 1)
    packed = raw[body : body + size]
    *_, (_, _, _, length) = opju.sparse_tokens(packed)
    style = opju.sparse(packed, 0, length)
    style[2:4] = struct.pack("<h", 900)
    style = originpack.literal_runs(style)
    return originwrite._assemble(
        raw,
        {word: b"\x80" + opju.encode_varint(len(style)) + style + raw[body + size : end]},
    )


def test_a_new_graph_legend_opens_upright_and_is_refused_rotated():
    raw = (FIXTURES / "refused/legend-rotate.opju").read_bytes()
    _import(raw, "R0")
    for page in ("R30", "R90"):
        with pytest.raises(opju.OriginFormatError, match="rotated Origin legend"):
            _import(raw, page)


@pytest.mark.parametrize("name", ["fmri", "iris", "penguins_density", "tips"])
def test_a_legend_rotated_in_an_older_project_is_refused(name):
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    fields = _import(raw)
    word = next(
        spans[0]
        for (gid, prop), spans in fields.items()
        if gid.startswith("axes_0.legend.texts_0") and prop == "text"
    )
    turned = _turned(raw, word)
    with pytest.raises(opju.OriginFormatError, match="rotated Origin legend"):
        _import(turned)


@pytest.mark.parametrize("name", ["fmri", "iris", "penguins_density", "tips"])
def test_a_hidden_rotated_legend_opens_without_offering_it_again(project, name):
    client, _ = project
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    aid, page = import_origin_page(client, f"{name}.opju", raw)
    hide = dict(gid="axes_0.legend", prop="visible", value=False)
    patches = [*page["overrides"], hide]
    hot = _render(client, page["chart"], patches, file=aid)
    res = post_origin_copy(client, aid, page, chart=page["chart"], patches=patches, render=hot)
    assert res.status_code == 201, res.get_json()
    copied = read_origin_copy(res.get_json())
    fields = _import(copied)
    assert ("axes_0.legend", "visible") in fields

    turned = _turned(copied, fields["axes_0.legend.texts_0", "text"][0])
    assert not [key for key in _import(turned) if key[0].startswith("axes_0.legend")]
    tid, cold = import_origin_page(client, f"{name}.opju", turned, statuses=(200, 201))
    # Its native text must not surface as a figure note either.
    before = import_origin_page(client, f"{name}.opju", copied, statuses=(200, 201))[1]
    notes = [len(p["chart"]["model"].get("annotations", [])) for p in (before, cold)]
    assert notes[0] == notes[1]
    svg = _render(client, cold["chart"], cold["overrides"], file=tid)["svg"]
    assert 'id="axes_0.legend"' not in svg


def test_a_hidden_sector_legend_stays_hidden_and_can_be_shown_again(project):
    client, _ = project
    raw = (FIXTURES / "originlab/gcirbar.opju").read_bytes()
    aid, page = import_origin_page(client, "Circular.opju", raw)
    hide = dict(gid="axes_0.legend", prop="visible", value=False)
    patches = [*page["overrides"], hide]
    hot = _render(client, page["chart"], patches, file=aid)
    res = post_origin_copy(client, aid, page, chart=page["chart"], patches=patches, render=hot)
    assert res.status_code == 201, res.get_json()
    copied = read_origin_copy(res.get_json())

    cid, cold = import_origin_page(client, "Circular.opju", copied, statuses=(200, 201))
    assert hide in cold["overrides"]
    shown = [p for p in cold["overrides"] if p != hide]
    svg = _render(client, cold["chart"], [*shown, {**hide, "value": True}], file=cid)["svg"]
    assert 'id="axes_0.legend"' in svg

    fields = _import(copied)
    turned = _turned(copied, fields["axes_0.legend.texts_0", "fontfamily"][0])
    # Hidden and rotated: the page opens, but the legend cannot be brought back upright.
    assert ("axes_0.legend", "visible") not in _import(turned)


def test_a_visible_rotated_sector_legend_is_refused():
    raw = (FIXTURES / "originlab/gcirbar.opju").read_bytes()
    word = _import(raw)["axes_0.legend.texts_0", "fontfamily"][0]
    with pytest.raises(opju.OriginFormatError, match="rotated Origin legend"):
        _import(_turned(raw, word))
