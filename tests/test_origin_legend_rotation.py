"""Origin turns a whole legend when its text object is rotated; such pages are refused."""

import struct
from pathlib import Path

import pytest

from tavotto.engine import opju, originchart, originpack, originwrite

FIXTURES = Path(__file__).parent / "fixtures/origin"
ENGINE = {"tavotto": "test", "matplotlib": "test", "numpy": "test"}


def _import(raw, page=None):
    fields: dict = {}
    originchart.import_page(raw, ENGINE, page=page, fields=fields, layout={})
    return fields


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
    start, end = next(
        spans[0]
        for (gid, prop), spans in fields.items()
        if gid.startswith("axes_0.legend.texts_0") and prop == "text"
    )
    assert raw[start] == 128
    size, body = opju.varint(raw, start + 1)
    packed = raw[body : body + size]
    *_, (_, _, _, length) = opju.sparse_tokens(packed)
    style = opju.sparse(packed, 0, length)
    style[2:4] = struct.pack("<h", 900)
    style = originpack.literal_runs(style)
    turned = originwrite._assemble(
        raw,
        {(start, end): b"\x80" + opju.encode_varint(len(style)) + style + raw[body + size : end]},
    )
    with pytest.raises(opju.OriginFormatError, match="rotated Origin legend"):
        _import(turned)
