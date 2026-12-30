"""A title can hold a half point size, stored as whole points plus a flag."""

from pathlib import Path

import pytest

from support.origin_http import read_origin_copy
from tavotto.engine import originchart, origintext, originwrite
from test_chart_native_api import project as _native_project
from test_origin_soft_save import _page, _patch, _reopen, _save, _shown, _values

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"
ENGINE = dict(tavotto="test", matplotlib="test", numpy="test")


@pytest.mark.parametrize(
    "name, page, sizes",
    [
        # Origin reports these as layer font sizes 22.5, 61.5 and 15.5.
        ("OffsetStackArea", "Graph2", {"axes_0.xlabel": 22.5, "axes_0.ylabel": 61.5}),
        ("waterfallinset", "Graph2", {"axes_0.ylabel": 15.5}),
    ],
)
def test_half_point_title_sizes_are_read(project, name, page, sizes):
    client, _ = project
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    _, hot = _shown(client, _page(client, raw, f"{name}.opju", page=page))
    values = _values(hot["manifest"])
    assert {gid: values[gid, "fontsize"] for gid in sizes} == sizes


def _copy_sizes(client, page, gid, size):
    body, _ = _shown(client, page, [_patch(gid, "fontsize", size)])
    result = _save(client, body)
    assert "not_saved" not in result
    copy = read_origin_copy(result)
    _, cold = _reopen(client, copy, page="Graph2")
    return copy, _values(cold["manifest"])


def _half_flag(raw, name):
    """The half point flag of a title's record, read the way the importer does."""
    found = {}
    read = originchart._texts

    def spy(b, start, end, locations, *args, **kwargs):
        texts = read(b, start, end, locations, *args, **kwargs)
        if name in texts:
            found.setdefault(name, originchart._half_point(b, locations[name][0]))  # first layer
        return texts

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(originchart, "_texts", spy)
        originchart.import_page(raw, ENGINE, page="Graph2")
    return found[name]


@pytest.mark.parametrize(
    "size, flag",
    [
        (22, False),  # whole points clear the flag
        (22.5, False),  # unchanged: nothing to write
        (30.5, True),  # a new half point is written the way Origin stores it
        (22.3, False),  # any other fraction is a percentage of whole points
    ],
)
def test_a_new_title_size_is_written_back(project, size, flag):
    client, _ = project
    raw = (FIXTURES / "OffsetStackArea.opju").read_bytes()
    page = _page(client, raw, "stack.opju", page="Graph2")
    copy, values = _copy_sizes(client, page, "axes_0.xlabel", size)
    assert values["axes_0.xlabel", "fontsize"] == pytest.approx(size)
    # The other title keeps its stored half point.
    assert values["axes_0.ylabel", "fontsize"] == 61.5
    assert _half_flag(copy, "XB") is (True if size == 22.5 else flag)


def test_a_whole_title_can_take_a_half_point(project):
    client, _ = project
    raw = (FIXTURES / "waterfallinset.opju").read_bytes()
    page = _page(client, raw, "inset.opju", page="Graph2")
    assert _half_flag(raw, "XB") is False
    copy, values = _copy_sizes(client, page, "axes_0.xlabel", 18.5)
    assert values["axes_0.xlabel", "fontsize"] == 18.5
    assert _half_flag(copy, "XB") is True


def test_a_panel_read_in_whole_points_still_saves_cleanly(project, monkeypatch):
    """旧面板按整数磅打开过：存回时照旧读法比对，没改的半磅原样留在工程里。"""
    client, _ = project
    raw = (FIXTURES / "OffsetStackArea.opju").read_bytes()
    current = originchart._texts

    def former(*args, **kwargs):
        return current(*args, **{**kwargs, "half_points": False})

    with monkeypatch.context() as patched:
        patched.setattr(originchart, "_texts", former)
        page = _page(client, raw, "old.opju", page="Graph2")
        _, hot = _shown(client, page)
    assert _values(hot["manifest"])["axes_0.xlabel", "fontsize"] == 22
    body, _ = _shown(client, page, [_patch("axes_0.ylabel", "color", "#c0392b")])
    result = _save(client, body)
    assert "not_saved" not in result, result
    assert _half_flag(read_origin_copy(result), "XB") is True


def _title_record(text, base):
    expanded = bytearray(1024)
    expanded[4:6] = base.to_bytes(2, "little")
    packed = originwrite._literal_runs(expanded)
    head = b"\x80" + originwrite._varbytes(len(packed)) + packed
    return head + originwrite._varbytes(len(text) + 1) + text + bytes(1)


def _size_of(record):
    """Stored base size plus the half point flag, scaled by the text's percentage runs."""
    style, style_end, _, begin = originwrite._text_layout(record)
    fields = originwrite.sparse(record[style:style_end], 0, origintext.HALF_POINT_BYTE + 1)
    base = int.from_bytes(fields[4:6], "little")
    if fields[origintext.HALF_POINT_BYTE] & origintext.HALF_POINT_MASK:
        base += 0.5
    return origintext.parse(record[begin:-1].decode()).fontsize(base), record[begin:-1]


@pytest.mark.parametrize(
    "text, base, size",
    [
        (b"\\p200(Test)", 10, 20.5),
        (b"\\p50(Test)", 20, 10.5),
        (b"\\p100(Test)", 20, 20.5),
    ],
)
def test_a_percentage_title_takes_a_half_point_size(text, base, size):
    start = _title_record(text, base)
    original = _size_of(start)[0]
    changed = originwrite._rewrite_text(start, {}, {"fontsize": size})
    assert _size_of(changed)[0] == size
    back = originwrite._rewrite_text(changed, {}, {"fontsize": original})
    assert _size_of(back)[0] == original
