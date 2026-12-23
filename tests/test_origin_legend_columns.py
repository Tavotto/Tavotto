"""Native tab stops, series ordering and UTF-8 caption spans in free legends."""

from xml.etree import ElementTree as ET

import pytest

from tavotto.engine import opju, originchart, originlegend
from test_chart_native_api import _element, _values, project as _native_project
from test_origin_chart import ENGINE
from test_origin_legend_text import LEGEND, _change
from test_origin_plot_visibility import IRIS, _open, _save, _toggle, _view

project = _native_project


def _native_text(raw):
    fields = {}
    originchart.import_page(raw, ENGINE, fields=fields)
    (record, end), _, _ = fields[LEGEND, "fontsize"]
    size, style = opju.varint(raw, record + 1)
    count, at = opju.varint(raw, style + size)
    assert at + count == end
    return raw[at : end - 1].decode()


def _positions(view):
    legend = ET.fromstring(view["svg"]).find(f".//*[@id='{LEGEND}']")
    return {
        "".join(t.itertext()): (float(t.get("x")), float(t.get("y")))
        for t in legend.iter("{http://www.w3.org/2000/svg}text")
    }


def test_two_columns_keep_their_plot_numbers_and_real_row_after_visibility_changes(project):
    client, _ = project
    panel = _open(client, IRIS.read_bytes(), "iris")
    original = panel["chart"]["binding"]["legend"][0]["entries"]
    panel, before, raw = _change(client, panel, (None, "ncol", 2))
    lines = _native_text(raw).splitlines()
    assert len(lines) == 2
    assert lines[0].startswith(r"\l(1) Setosa") and lines[0].endswith(r"\l(3) Virginica")
    assert lines[1].startswith(r"\l(2) Versicolor") and lines[1].endswith(r"\l(6) Linear fit")
    assert panel["chart"]["binding"]["legend"][0]["entries"] == original
    coords = _positions(before)
    assert coords["Virginica"][0] == coords["Linear fit"][0]
    assert coords["Virginica"][1] == pytest.approx(coords["Setosa"][1], abs=0.001)
    assert coords["Versicolor"][1] > coords["Setosa"][1]
    panel, after, _ = _change(client, _toggle(panel, ["lines_0"], False))
    actual = _positions(after)
    assert set(actual) == set(coords) - {"Setosa"}
    assert actual["Virginica"] == pytest.approx(coords["Setosa"], abs=0.001)
    for cap in ("Versicolor", "Linear fit"):
        assert actual[cap] == pytest.approx(coords[cap], abs=0.001)
    shown = _toggle(panel, ["lines_0"], True)
    restored = _view(client, shown)
    assert restored["svg"] == before["svg"]
    assert _save(client, shown, restored) == raw


def test_two_column_reflow_preserves_utf8_byte_ranges_and_entry_styles(project):
    client, _ = project
    panel = _open(client, IRIS.read_bytes(), "iris")
    panel, _, _ = _change(
        client, panel, (0, "text", "Café"), (2, "text", "山鸢尾"), (None, "ncol", 2)
    )
    panel, edited, saved = _change(
        client, panel, (1, "text", "Second"), (2, "weight", "bold"), (None, "columnspacing", 0.8)
    )
    assert _values(_element(edited, LEGEND))["columnspacing"] == 0.8
    rows = _native_text(saved).splitlines()
    assert rows[0].endswith(r"\l(3) \b(山鸢尾)") and rows[1].startswith(r"\l(2) Second")
    _, single, final = _change(client, panel, (None, "ncol", 1), (None, "columnspacing", 2))
    assert _native_text(final).splitlines() == [
        r"\l(1) Café",
        r"\l(2) Second",
        r"\l(3) \b(山鸢尾)",
        r"\l(6) Linear fit",
    ]
    assert _values(_element(single, f"{LEGEND}.texts_2"))["weight"] == "bold"


def test_last_entry_in_a_short_row_does_not_set_a_tab_stop(project):
    client, _ = project
    path = IRIS.with_name("penguins_density.opju")
    panel = _open(client, path.read_bytes(), "density")
    panel, before, _ = _change(client, panel, (None, "ncol", 2))
    panel, longer, _ = _change(client, panel, (1, "text", "Chinstrap penguin"))
    assert _positions(longer)["Gentoo"][0] == _positions(before)["Gentoo"][0]
    _, first, _ = _change(client, panel, (0, "text", "Adelie penguin"))
    assert _positions(first)["Gentoo"][0] > _positions(longer)["Gentoo"][0]


def test_preview_column_count_and_dormant_spacing_before_making_a_native_copy(project):
    client, project_dir = project
    panel = _open(client, IRIS.read_bytes(), "iris")

    def review(source, count, prop, value):
        proposed = {
            **source,
            "patches": [*source["patches"], dict(gid=LEGEND, prop="ncol", value=count)],
        }
        view = _view(client, proposed)
        before = {p: p.read_bytes() for p in project_dir.rglob("*.opju")}
        response = client.post(
            "/api/assets/origin-copy", json={**proposed, "chart_revision": view["chart_revision"]}
        )
        assert response.status_code == 409
        assert response.json["code"] == "origin_copy_legend_layout"
        assert response.json["params"]["patches"] == [dict(gid=LEGEND, prop=prop, value=value)]
        assert {p: p.read_bytes() for p in project_dir.rglob("*.opju")} == before

    review(panel, 5, "ncol", 4)
    panel, _, _ = _change(client, panel, (None, "ncol", 2), (None, "columnspacing", 1))
    review(panel, 1, "columnspacing", 2)


def test_reflow_preserves_the_whole_key_and_rejects_irregular_tables():
    values = [rf"\l({i + 1}) {s}" for i, s in enumerate(["A", "B", "C", "Δ (μm)", "E"])]
    base = "\r\n".join(values).encode()
    for n in range(2, 6):
        for gap in (0, 0.1, 1, 1.5, 2, 5.99, 6):
            data = originlegend.reflow(base, columns=n, spacing=gap)
            table = originlegend.read(data.decode())
            assert [v for _, v in table.entries] == values
            assert (table.columns, table.spacing) == (n, gap)
            for pos, cell in table.entries:
                assert data[pos:].startswith(cell.encode())
            assert originlegend.reflow(data, columns=1, spacing=2) == base
    for invalid in (
        r"\l(1) A \l(2) B" + "\r\n" + r"\l(3) C  \l(4) D",
        r"\l(1) A" + "\r\n" + r"\l(2) B \l(3) C",
    ):
        with pytest.raises(opju.OriginFormatError):
            originlegend.read(invalid)


def test_native_heading_resizes_independently_and_clear_has_an_undoable_preview(project):
    client, project_dir = project
    original = _open(client, IRIS.read_bytes(), "iris")
    before = _view(client, original)
    panel, added, raw = _change(client, original, (None, "title", "Groups"))
    heading, keys = _native_text(raw).split("\r\n", 1)
    assert originlegend.heading_values(heading, 24) == ("Groups", 10)
    assert keys == _native_text(IRIS.read_bytes())
    xy = _positions(added)
    assert xy["Groups"][0] < xy["Setosa"][0] and xy["Groups"][1] < xy["Setosa"][1]
    assert xy["Setosa"] == pytest.approx(_positions(before)["Setosa"], abs=0.001)
    panel, _, _ = _change(client, panel, (None, "title_fontsize", 16))
    panel, smaller, raw = _change(client, panel, (None, "fontsize", 17))
    assert _values(_element(smaller, LEGEND))["title_fontsize"] == 16
    assert originlegend.heading_values(_native_text(raw).splitlines()[0], 17) == ("Groups", 16)

    deletion = [
        dict(gid=LEGEND, prop="title", value=""),
        dict(gid=LEGEND, prop="fontsize", value=24),
    ]
    deleted = {**panel, "patches": [*panel["patches"], *deletion]}
    view = _view(client, deleted)
    exports = {p: p.read_bytes() for p in project_dir.rglob("*.opju")}
    response = client.post(
        "/api/assets/origin-copy", json={**deleted, "chart_revision": view["chart_revision"]}
    )
    assert response.status_code == 409 and response.json["code"] == "origin_copy_legend_title"
    assert exports == {p: p.read_bytes() for p in project_dir.rglob("*.opju")}
    reset = response.json["params"]["patches"]
    assert reset == [dict(gid=LEGEND, prop="title_fontsize", value=10)]
    accepted = {**deleted, "patches": [*deleted["patches"], *reset]}
    preview = _view(client, accepted)
    assert preview["svg"] == before["svg"]
    assert _native_text(_save(client, accepted, preview)) == keys


def test_heading_uses_the_same_box_as_the_moved_columns_after_multiple_reopens(project):
    client, _ = project
    panel = _open(client, IRIS.read_bytes(), "iris")
    panel, _, _ = _change(
        client,
        panel,
        (None, "title", "Iris groups"),
        (None, "title_fontsize", 22),
        (None, "ncol", 2),
        (None, "fontsize", 16),
        (None, "frameon", True),
        (1, "text", "Viola"),
        (2, "weight", "bold"),
        (None, "loc_frac", [0.45, 0.8]),
    )
    panel, _, _ = _change(
        client, panel, (None, "title", "Species (n=150)"), (None, "title_fontsize", 14)
    )
    _, one, raw = _change(client, panel, (None, "ncol", 1), (None, "frameon", False))
    lines = _native_text(raw).splitlines()
    assert originlegend.heading_values(lines[0], 16) == ("Species (n=150)", 14)
    assert lines[2:4] == [r"\l(2) Viola", r"\l(3) \b(Virginica)"]
    x, top, _, height = _element(one, LEGEND)["bbox"]
    assert (x, top + height) == pytest.approx((0.45, 0.8), abs=1e-10)


def test_native_heading_preserves_literal_unicode_and_refuses_expressions():
    keys = r"\l(1) A".encode()
    for body, title_size in ((24, 10), (16, 16), (17, 16), (22, 10.5), (200, 3), (8, 60)):
        result = originlegend.set_heading(keys, title="均值 (μm)", size=title_size, body=body)
        title = originlegend.read(result.decode()).heading
        assert originlegend.heading_values(title, body) == ("均值 (μm)", title_size)
        assert originlegend.set_heading(result, title="", size=title_size, body=body) == keys
    for title in ("% (A)\nB", r"\l(1)", r"\b(Weighted)", "%(1)", "$(x)", "%A"):
        with pytest.raises(opju.OriginFormatError):
            originlegend.set_heading(keys, title=title, size=10, body=24)
