"""Page coordinates and worksheet ownership of an Origin scatter tile plot."""

import gzip
import json
from copy import deepcopy
from hashlib import sha256
from xml.etree import ElementTree as ET

import pytest

from support.origin_http import (
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
    worksheet_tsv,
)
from tavotto.engine import originchart
from tavotto.rendercore.svgfonts import REAL_FIRST_FAMILY, css_family
from test_chart_native_api import NS, NUMBER, _element, _render, _values, project as native_project
from test_origin_network import FIXTURES, UNIT, _style

project = native_project


def _compare_page(rendered, expected):
    root = ET.fromstring(rendered["svg"])
    assert list(map(float, root.get("viewBox").split())) == pytest.approx(
        [0, 0, 4016 * UNIT, 2216 * UNIT]
    )
    for i, reference in enumerate(("brushes", "edges")):
        layer = root.find(f".//*[@id='axes_0.scatter_{i}']")
        for tile, (rect, ink) in zip(layer.iter(NS + "use"), expected[reference], strict=True):
            shape = tile.get("{http://www.w3.org/1999/xlink}href")[1:]
            path = layer.find(f".//*[@id='{shape}']")
            corners = list(map(float, NUMBER.findall(path.get("d"))))
            x, y = map(float, (tile.get("x"), tile.get("y")))
            bounds = [
                x + min(corners[::2]),
                y + min(corners[1::2]),
                x + max(corners[::2]),
                y + max(corners[1::2]),
            ]
            style = _style(tile)
            if i == 0:
                left, top, width, height = rect
                rect = [left, top, left + width, top + height]
                assert style["fill"] == "#" + ink
            else:
                color, width = ink
                assert style["stroke"] == "#" + color
                assert float(style["stroke-width"]) == pytest.approx(width * UNIT)
            assert bounds == pytest.approx([v * UNIT for v in rect], abs=0.25)

    swatches = root.find(".//*[@id='axes_1.colorbar.solids']")
    for path, (color, lo, hi) in zip(swatches.iter(NS + "path"), expected["swatches"], strict=True):
        assert _style(path)["fill"] == "#" + color
        coords = list(map(float, NUMBER.findall(path.get("d"))))
        assert [
            min(coords[::2]),
            min(coords[1::2]),
            max(coords[::2]),
            max(coords[1::2]),
        ] == pytest.approx([v * UNIT for v in (*lo, *hi)], abs=UNIT)
    # The Viewer names the requested face. Only the scale ticks use the worker's
    # metric fallback. Check both the saved family and the complete SVG declaration.
    ticks = _element(rendered, "axes_1.xticks")
    tick_labels = set(root.find(".//*[@id='axes_1.xaxis']").iter(NS + "text"))
    assert tick_labels
    for node, (value, x, y, advance, ink, height, face) in zip(
        root.iter(NS + "text"), expected["text"], strict=True
    ):
        style = _style(node)
        assert node.text == value
        assert style.get("fill", "#000000").lower() == "#" + ink
        family = css_family(face)
        if node in tick_labels:
            assert _values(ticks)["fontfamily"] == face
            if ticks["face"] != face:
                assert REAL_FIRST_FAMILY[ticks["face"]] == face
                family += ", " + css_family(ticks["face"])
        assert style["font-family"] == family
        assert float(style["font-size"].removesuffix("px")) == pytest.approx(
            -height * UNIT, abs=UNIT
        )
        anchor = x + (advance / 2 if style["text-anchor"] == "middle" else 0)
        at = [anchor * UNIT, y * UNIT]
        if -height == 25:
            # The Viewer sets a 3 pt label at 25 device units, Origin 2027 at 26:
            # its line box grows from 32 to 36, moving the atomic numbers.
            at = [at[0] - 18 * UNIT, at[1] - 7 * UNIT]
        assert [float(node.get(k)) for k in ("x", "y")] == pytest.approx(at, abs=0.25)


@pytest.mark.parametrize("case", ["edited", "labels", "palette", "outline", "narrow", "short"])
def test_periodic_table_shared_edit_save_and_reopen(project, case):
    client, _ = project
    with gzip.open(FIXTURES / "periodic-table-viewer.json.gz", "rt") as stream:
        reference = json.load(stream)

    def load(raw):
        response = client.post("/api/assets/import?name=PeriodicTable.opju", data=raw)
        assert response.status_code in (200, 201), response.json
        page = response.json["imported_chart"]
        assert page["origin_source"]["sha256"] == sha256(raw).hexdigest()
        return response.json["id"], page

    def bind(fid, chart, columns):
        bound = post_origin_binding(
            client, fid, chart, dataset_text=worksheet_tsv(columns, pad=True)
        )
        assert bound.status_code == 200, bound.json
        return bound.json

    def save_and_open(fid, page, chart, patches, hot):
        saved = post_origin_copy(client, fid, page, chart=chart, patches=patches, render=hot)
        assert saved.status_code == 201, saved.json
        return load(read_origin_copy(saved.json))

    fid, page = load((FIXTURES / "PeriodicTable.opju").read_bytes())
    chart = page["chart"]
    columns = deepcopy(chart["model"]["dataset"]["columns"])
    layers = chart["model"]["series"]
    assert [s["square_cells"]["label"]["column"] for s in layers] == [
        "Book1_E",
        "Book1_C",
        "Book1_D",
    ]
    assert all((s["x"], s["y"]) == ("Book1_A", "Book1_B") for s in layers)
    patches = list(page["overrides"])
    if case == "edited":
        _compare_page(_render(client, chart, patches, file=fid), reference["source"])
        columns["Book1_A"][0] = 3
        columns["Book1_E"][0] = 2000
    elif case == "labels":
        columns["Book1_C"][118] = "57 to 71"
        columns["Book1_D"][0] = "Hs"
    elif case == "palette":
        patches.append(dict(gid="axes_1.colorbar", prop="cmap", value="viridis"))
    elif case == "outline":
        patches.append(dict(gid="axes_0.scatter_1", prop="edgecolor", value="#227744"))
    else:
        width = 1774 if case == "narrow" else 3549
        height = 986 if case == "short" else 1971
        position = [234 / 4016, 1 - (122 + height) / 2216, width / 4016, height / 2216]
        patches.append(dict(gid="axes_0", prop="position", value=position))
    if case in ("edited", "labels"):
        chart = bind(fid, chart, columns)
    hot = _render(client, chart, patches, file=fid)
    _compare_page(hot, reference[case])
    cid, cold = save_and_open(fid, page, chart, patches, hot)
    assert cold["chart"]["model"]["dataset"]["columns"] == columns
    _compare_page(_render(client, cold["chart"], cold["overrides"], file=cid), reference[case])
    if case == "labels":
        # The second save reuses old strings after the native pool has grown.
        restored = deepcopy(columns)
        restored["Book1_C"][118], restored["Book1_D"][0] = "57-71", "H"
        chart = bind(cid, cold["chart"], restored)
        patches = cold["overrides"]
        hot = _render(client, chart, patches, file=cid)
        final_id, final = save_and_open(cid, cold, chart, patches, hot)
        assert final["chart"]["model"]["dataset"]["columns"] == restored
        _compare_page(
            _render(client, final["chart"], final["overrides"], file=final_id),
            reference["source"],
        )


def test_label_offsets_follow_the_face_origin_prints():
    """3 pt prints at 26 device units, so its line box is 36, not the 32 of 25 units."""
    raw = (FIXTURES / "PeriodicTable.opju").read_bytes()
    result = originchart.import_page(
        raw, dict(tavotto="t", matplotlib="t", numpy="t"), page="Graph1"
    )
    chart = next(part for part in result if isinstance(part, dict) and "model" in part)
    number = chart["model"]["series"][1]["square_cells"]["label"]
    assert (number["anchor"], number["fontsize"]) == ("right", 3)
    assert number["offset_pt"] == pytest.approx([-19.32, 6.48])
