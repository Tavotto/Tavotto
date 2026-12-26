"""Compare the shared chord renderer with independent Windows Origin Viewer paths."""

import gzip
import json
import math
import re
import statistics
from collections import Counter
from copy import deepcopy
from functools import partial
from xml.etree import ElementTree as ET

import pytest

from support.origin_http import (
    import_origin_page,
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
    worksheet_tsv,
)
from test_chart_native_api import NS, NUMBER, _render, project as native_project
from test_origin_network import FIXTURES, UNIT, _style

project = native_project


def _compare_page(svg, reference):
    root = ET.fromstring(svg)
    assert list(map(float, root.get("viewBox").split())) == pytest.approx(
        [0, 0, 6432 * UNIT, 4923 * UNIT]
    )
    paths = [
        g.find(NS + "path")
        for g in root.iter(NS + "g")
        if g.get("id", "").startswith("axes_0.patches_") and g.get("display") != "none"
    ]
    ribbons = reference["ribbons"]
    assert len(paths) == len(ribbons) + len(reference["sectors"])
    distances = []
    for path, (ink, alpha, *samples) in zip(paths[: len(ribbons)], ribbons, strict=True):
        # Viewer samples each quadratic at 1000 positions before tracing the end arc.
        parts = path.get("d").split("Q")
        assert len(parts) == 3
        for previous, curve, native in zip(parts[:-1], parts[1:], samples, strict=True):
            x, y = map(float, NUMBER.findall(previous)[-2:])
            cx, cy, ex, ey = map(float, NUMBER.findall(curve)[:4])
            for index, (nx, ny) in zip((0, 249, 499, 749, 999), native, strict=True):
                t = index / 999
                u = 1 - t
                distances.append(
                    math.hypot(
                        u * u * x + 2 * t * u * cx + t * t * ex - nx * UNIT,
                        u * u * y + 2 * t * u * cy + t * t * ey - ny * UNIT,
                    )
                )
        style = _style(path)
        # ARGB in the metafile has passed through premultiplication and division.
        assert (
            max(
                abs(a - b)
                for a, b in zip(bytes.fromhex(ink), bytes.fromhex(style["fill"][1:]), strict=True)
            )
            <= 1
        )
        assert float(style["fill-opacity"]) == pytest.approx(alpha / 255)
        assert float(style["stroke-width"]) == pytest.approx(4 * UNIT)
    for ink, alpha, inner_start, inner_end, outer_end, outer_start in reference["sectors"]:
        (path,) = [p for p in paths[len(ribbons) :] if _style(p)["fill"] == "#" + ink]
        outline, inner = path.get("d").split(" L ")
        for part, point, first in (
            (outline, outer_end, True),
            (outline, outer_start, False),
            (inner, inner_start, True),
            (inner, inner_end, False),
        ):
            values = NUMBER.findall(part)
            x, y = map(float, values[:2] if first else values[-2:])
            distances.append(math.hypot(x - point[0] * UNIT, y - point[1] * UNIT))
        assert float(_style(path)["opacity"]) == pytest.approx(alpha / 255)
    assert max(distances) < 0.18
    text = list(root.iter(NS + "text"))
    assert Counter(t.text for t in text) == Counter(w for w, *_ in reference["labels"])
    # Compare angles and baseline distances from the centre. The native origin
    # is the first glyph; SVG uses a centred text anchor on the same tangent.
    # Origin Viewer 10.4 draws the labels nearer the ring than Origin 2027 does:
    # about 1.6 pt for the tick numbers and 5.9 pt for the node names. Their
    # distance from the centre therefore comes from 2027's own PDF export of this
    # project, where a tick number and a name each stand at one distance above the
    # centre and one below. Ribbons, sectors and label angles stay with the Viewer.
    exported = json.loads((FIXTURES / "corr-chord-2027-labels.json").read_text("utf-8"))
    cx, cy = (v * UNIT for v in exported["centre"])

    def radial(word, degrees, x, y):
        angle = math.radians(degrees)
        offset = (x - cx) * math.sin(angle) - (y - cy) * math.cos(angle)
        return word.replace(".", "").isdigit(), offset > 0, abs(offset)

    distance = {}
    for word, degrees, x, y in exported["labels"]:
        numeric, upper, value = radial(word, degrees, x * UNIT, y * UNIT)
        distance.setdefault((numeric, upper), []).append(value)
    baseline_errors = []
    for word, degrees, _x, _y in reference["labels"]:

        def deviation(t):
            rotation = float(re.search(r"rotate\(([-.\d]+)", t.get("transform"))[1])
            return abs((rotation - degrees + 180) % 360 - 180)

        match = min((t for t in text if t.text == word), key=deviation)
        assert deviation(match) < 0.07
        numeric, upper, value = radial(word, degrees, float(match.get("x")), float(match.get("y")))
        baseline_errors.append(abs(value - statistics.median(distance[numeric, upper])))
    assert max(baseline_errors) < 0.7
    return max(distances), max(baseline_errors)


@pytest.mark.parametrize(
    "case", ["Source", "Width", "Large", "Pigment", "Reverse", "Both", "Label"]
)
def test_chord_page_and_native_copy(project, case):
    c, _ = project
    raw = (FIXTURES / "CorrChord.opju").read_bytes()

    load = partial(import_origin_page, c, "Chords.opju", statuses=(200, 201))

    fid, panel = load(raw)
    chart = panel["chart"]
    model = chart["model"]
    (series,) = model["series"]
    assert series["kind"] == "chord"
    cols = deepcopy(model["dataset"]["columns"])
    assert len(cols) == 4 and all(len(col) == 121 for col in cols.values())
    if case == "Label":
        for key in (series["x"], series["y"]):
            cols[key] = ["Node 01" if name == "LHPP" else name for name in cols[key]]
    elif case == "Pigment":
        cols[series["chord"]["color_column"]][1] = 0.99
    elif case != "Source":
        widths = cols[series["chord"]["weight"]]
        if case == "Both":
            widths[1] = widths[11] = 0
        else:
            widths[11 if case == "Reverse" else 1] = 100 if case == "Large" else 2
    if case != "Source":
        res = post_origin_binding(c, fid, chart, dataset_text=worksheet_tsv(cols, pad=True))
        assert res.status_code == 200, res.json
        chart = res.json
    hot = _render(c, chart, panel["overrides"], file=fid)
    # Removing the link must not transfer its inspector identifier to a neighbour.
    root = ET.fromstring(hot["svg"])
    pair = root.find(".//*[@id='axes_0.patches_0']")
    assert (pair.get("display") == "none") == (case == "Both")
    if case == "Pigment":
        assert _style(pair.find(NS + "path"))["fill"] == "#ff0000"
    expected = json.loads(gzip.decompress((FIXTURES / "corr-chord-viewer.json.gz").read_bytes()))
    _compare_page(hot["svg"], expected[case])
    if case == "Source":
        return
    res = post_origin_copy(c, fid, panel, chart=chart, patches=panel["overrides"], render=hot)
    assert res.status_code == 201, res.json
    saved = read_origin_copy(res.json)
    fid, reopened = load(saved)
    assert reopened["chart"]["model"]["dataset"]["columns"] == cols
    assert _render(c, reopened["chart"], reopened["overrides"], file=fid)["svg"] == hot["svg"]


def test_chord_tick_numbers_take_the_size_origin_draws_them_at(project):
    client, _ = project
    raw = bytearray((FIXTURES / "CorrChord.opju").read_bytes())
    assert raw[102611] == 12
    raw[102611] = 24
    _, page = import_origin_page(client, "ticks.opju", bytes(raw))
    spec = next(s for s in page["chart"]["model"]["series"] if s["kind"] == "chord")["chord"]
    assert (spec["tick_fontsize"], spec["label_fontsize"]) == (24, 16)
