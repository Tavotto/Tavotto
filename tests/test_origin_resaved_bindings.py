"""Origin 2027 adds a column binding of its own when it re-saves a project."""

import struct
from pathlib import Path

import pytest

from tavotto.engine import opju, originchart

SAMPLE = Path(__file__).parent / "fixtures/origin/originlab/PStackedBarMap.opju"
ENGINE = {"tavotto": "test", "matplotlib": "test", "numpy": "test"}


def _call(monkeypatch):
    seen = []
    real = opju.plot_column_bindings

    def spy(*args, **kwargs):
        seen.append((args, kwargs))
        return real(*args, **kwargs)

    monkeypatch.setattr(opju, "plot_column_bindings", spy)
    originchart.import_page(SAMPLE.read_bytes(), ENGINE, page="Graph1")
    monkeypatch.setattr(opju, "plot_column_bindings", real)
    return seen[0]


def _with_binding(monkeypatch, args, role, version):
    """The same DataPlot, in the given style version, with one more bound column."""
    raw, at, stop, ids, wanted = args
    real = opju.plot_settings

    def settings(*call):
        span, body = real(*call)
        root = struct.unpack_from("<I", body)[0]
        parent = root + 28
        size, count = struct.unpack_from("<II", body, parent + 8)
        child = parent + 28 + size
        out = bytearray(body)
        struct.pack_into("<H", out, child + 4, version)
        out[parent + 16 + 8 * count : parent + 16 + 8 * count] = struct.pack("<II", role, min(ids))
        struct.pack_into("<II", out, parent + 8, size + 8, count + 1)
        for position, start in (
            (8, root),
            (16, root),
            (parent - 4, parent),
            (child + 4, child + 8),
        ):
            struct.pack_into("<I", out, position, len(out) - 1 - start)
        return span, out

    monkeypatch.setattr(opju, "plot_settings", settings)


def test_the_binding_a_resave_adds_is_not_an_appearance_column(monkeypatch):
    args, kwargs = _call(monkeypatch)
    before = opju.plot_column_bindings(*args, **kwargs).columns
    _with_binding(monkeypatch, args, 32, opju.DATAPLOT_STYLE_104)
    with opju.track_resaved_layouts() as seen:
        after = opju.plot_column_bindings(*args, **kwargs).columns
    assert after == before
    assert seen


@pytest.mark.parametrize(("role", "version"), [(33, opju.DATAPLOT_STYLE_104), (32, None)])
def test_any_other_unreferenced_binding_is_refused(monkeypatch, role, version):
    args, kwargs = _call(monkeypatch)
    _with_binding(monkeypatch, args, role, version or args[4])
    with pytest.raises(opju.OriginFormatError):
        opju.plot_column_bindings(*args, **kwargs)
