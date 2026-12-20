"""Check the optional Inspector proof against a fresh authoritative SVG at each size."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import pytest

from tavotto.engine import pool

SCRIPT = r"""
import matplotlib.pyplot as plt

def main():
    for name in ("Fixed", "SvgTitle", "Cropped", "Rotated", "Multiline", "Math", "Box", "Top", "Layout",
                 "Paired", "Inset", "Secondary", "Custom", "Linewrap", "Side", "TickOffset"):
        fig, ax = plt.subplots(figsize=(5, 3), layout="constrained" if name=="Layout" else None)
        ax.plot([0, 1, 2], [0, 1, 0])
        title = ax.set_title("A line", fontsize=9)
        if name=="Rotated": title.set_rotation(15)
        if name=="Multiline": title.set_text("A\nline")
        if name=="Math": title.set_text(r"$x^2$")
        if name=="Box": title.set_bbox({"facecolor":"yellow"})
        if name=="Top": ax.xaxis.tick_top()
        if name=="Paired": ax.twinx()
        if name=="Inset": ax.inset_axes([0.6, 0.6, 0.2, 0.2])
        if name=="Secondary": ax.secondary_xaxis("top")
        if name=="Custom": fig.canvas.mpl_connect("draw_event", lambda event: None)
        if name=="Linewrap": title.set_wrap(True)
        if name=="Side": ax.set_title("Left", loc="left")
        if name=="TickOffset": ax.set_ylim(1e6, 1e6 + 1)
        opts = {"bbox_inches": "tight", "pad_inches": 0.02} if name=="Cropped" else {}
        fig.savefig(name + (".svg" if name == "SvgTitle" else ".pdf"), **opts)
        plt.close(fig)
"""


@pytest.fixture(scope="module")
def worker(tmp_path_factory):
    try:
        pool.find_worker_python()
    except pool.WorkerError:
        pytest.skip("No Matplotlib worker interpreter")
    folder = tmp_path_factory.mktemp("fixed-title-preview")
    script = folder / "fig_test.py"
    script.write_text(SCRIPT, encoding="utf-8")
    w = pool.one_shot(script.name, str(folder), "main")
    try:
        w.ensure_built()
        yield w
    finally:
        pool.discard(w)


def _positions(response):
    # Physical glyph origins from the SVG, independent of the title's declared bbox.
    svg = ET.fromstring(response["svg"])
    _, _, w, h = map(float, svg.attrib["viewBox"].split())
    group = svg.find(".//*[@id='axes_0.title']")
    assert group is not None and len(group) == 1 and "transform" not in group.attrib
    tx, ty, kx, ky = map(float, re.findall(r"[-\d.]+", group[0].attrib["transform"]))
    positions = [
        (tx + kx * float(use.get("x", 0)), ty + ky * float(use.get("y", 0)))
        for use in group[0]
        if use.tag.endswith("}use")
    ]
    assert positions and kx == -ky
    items = {e["gid"]: e for e in response["manifest"]["elements"]}
    x, y = items["axes_0.title"]["anchor"]
    return (x * w, y * h), kx, positions, items["axes_0"]["bbox"]


@pytest.mark.parametrize("stem", ["Fixed", "SvgTitle", "Cropped"])
def test_each_glyph_follows_the_advertised_scale_without_moving_the_axes(worker, stem):
    gid = "axes_0.title"
    frame = [{"gid": "figure", "prop": "frame", "value": "savefig"}] if stem == "Cropped" else []
    initial = worker.override(stem, frame, inline_svg=True)
    proof = initial["preview"]["fixed_title"]
    assert proof["gid"] == gid and proof["size_pt"] == 9
    assert 14 < proof["max_pt"] < 200
    origin, scale, positions, axes = _positions(initial)
    assert ("pdf_dx_pt" in proof) == (stem != "SvgTitle")
    if stem == "Cropped":
        width = float(ET.fromstring(initial["svg"]).attrib["viewBox"].split()[2])
        assert abs(width - 5 * 72) > 1
    for size in (12.5, 14, 9, 8.1, 12.25, 10.7):
        response = worker.override(
            stem, [*frame, {"gid": gid, "prop": "fontsize", "value": size}], inline_svg=True
        )
        assert response["preview"]["fixed_title"]["size_pt"] == size
        assert "fixed_title" not in response["manifest"]
        anchor, new_scale, actual, new_axes = _positions(response)
        ratio = size / proof["size_pt"]
        assert new_axes == axes
        assert anchor == pytest.approx(origin, abs=1e-9)
        assert new_scale == pytest.approx(scale * ratio, abs=1e-12)
        dx = proof["pdf_dx_pt"][str(round(size * 100))] if stem != "SvgTitle" else 0
        if stem != "SvgTitle" and size == 12.5:
            assert abs(dx) > 2e-6
        for (x, y), point in zip(positions, actual, strict=True):
            ox, oy = origin
            # Matplotlib serializes translations to six decimal places in the SVG.
            assert point == pytest.approx(
                (ox + ratio * (x - ox) + dx, oy + ratio * (y - oy)), abs=2e-6
            )


@pytest.mark.parametrize(
    "stem",
    [
        "Rotated",
        "Multiline",
        "Math",
        "Box",
        "Top",
        "Layout",
        "Paired",
        "Inset",
        "Secondary",
        "Custom",
        "Linewrap",
        "Side",
        "TickOffset",
    ],
)
def test_do_not_predict_unsupported_layout_or_glyphs(worker, stem):
    response = worker.override(stem, [], inline_svg=True)
    assert response["svg"]
    assert "fixed_title" not in response["preview"]


def test_no_proof_without_the_matching_svg(worker):
    response = worker.override("Fixed", [], inline_svg=False)
    assert "svg" not in response
    assert "fixed_title" not in response["preview"]
