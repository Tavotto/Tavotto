"""U10 against the authenticated desktop sidecar, optionally in a built app."""

import hashlib
import json
import math
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from xml.etree import ElementTree

import pikepdf
import pymupdf
import pytest
from PIL import Image
from werkzeug.datastructures import FileStorage
from werkzeug.test import encode_multipart

from support.foundation_app import COLD_START_TIMEOUT_S, HttpError, sidecar_app

MPL_SCRIPT = """\
import matplotlib.pyplot as plt


def main():
    plt.rcParams["pdf.fonttype"] = 42
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.bar([0.45, 1.55], [0.7, 1.3], width=0.25, color="#617883", edgecolor="#352B58")
    ax.fill_between([0, 1, 2], [.8, 3.6, 1.8], [1.2, 4.35, 2.2], color="#559944", alpha=.4)
    ax.plot([0, 1, 2], [1, 4, 2], color="#317A75", marker="o")
    ax.errorbar([0, 1, 2], [1, 4, 2], yerr=[.4, .7, .5], fmt="none", capsize=3)
    ax.set(xlabel="Time (min)", ylabel="Signal (mV)", title="Original signal")
    fig.tight_layout()
    fig.savefig("Signal.pdf")
"""
R_SCRIPT = r"""
cat("built\n", file = "r-builds.txt", append = TRUE)
trend <- data.frame(displ = c(1.8, 3.3, 5.2), hwy = c(34, 31, 23))
reference <- data.frame(displ = c(2.3, 4.2), hwy = c(7, 9))
plot <- ggplot2::ggplot(ggplot2::mpg, ggplot2::aes(displ, hwy)) +
  ggplot2::geom_point(ggplot2::aes(shape = drv, colour = cty), alpha = .5) +
  ggplot2::geom_line(data = trend, colour = "#1156A3", show.legend = FALSE) +
  ggplot2::geom_col(data = reference, width = .36, fill = "#226688", colour = "#182834") +
  ggplot2::geom_errorbar(data = trend, ggplot2::aes(ymin = hwy - 2, ymax = hwy + 1), width = .25) +
  ggplot2::geom_ribbon(data = trend, ggplot2::aes(ymin = hwy - 1, ymax = hwy + 1),
                       fill = "#559944", alpha = .4) +
  ggplot2::scale_colour_gradient(name = "City mileage", breaks = c(10, 17, 27),
    guide = ggplot2::guide_colourbar(position = "left", display = "rectangles")) +
  ggplot2::labs(x = "Displacement (L)", y = "Highway mileage", title = "Fuel economy",
                 shape = "Drive type") +
  ggplot2::theme_minimal() +
  ggplot2::theme(plot.title = ggplot2::element_text(colour = "#112233"),
                 panel.grid.minor.y = ggplot2::element_blank(),
                 axis.minor.ticks.y.left = ggplot2::element_line(colour = "#9B371F"),
                 axis.minor.ticks.length.y.left = grid::unit(3, "bigpts"))
"""
LAYOUT = "/api/layouts/Mixed%20native"
MPL_EDIT = "Reviewed signal"
R_EDIT = "#6C3799"
AXIS_FACES = {"weight": "bold", "style": "italic", "fontfamily": "monospace"}
AXIS_PAGE_SIZE = 12.4
R_AXIS_PAGE_SIZE = 13.8
R_PANEL_SCALE = 0.8
R_FRAME_PT = (340, 144)
R_NATIVE_WIDTH = R_FRAME_PT[0] * 25.4 / 72
R_PANEL_X = 88
PAGE_MM = (192, 61)
R_LEGEND_POSITION = [0.42, 0.64]
R_CURVE_COLOR = "#923579"
R_CURVE_WIDTH = 2.4
R_CURVE_ZORDER = 12
R_TICK_FORMATS = {
    "axis.x.bottom.ticks": "%.2f",
    "legend.left.1.colourbar.ticks": "%.1f",
}
R_MINOR_TICKS = {"minor_visible": True, "minor_mode": "step", "minor_step": 2}
R_MINOR_TICK_GID = "axis.y.left.ticks"
R_COLOR_SCALE = {
    "vmin": 10,
    "vmax": 30,
    "cmap": "plasma",
    "orientation": "horizontal",
    "extend": "both",
    "outline_visible": True,
    "outline_width": 1.75,
    "outline_color": "#B33F65",
}
R_COLOR_SCALE_GID = "legend.left.1.colourbar"
BAR_PAINT = {"facecolor": "#E25832", "edgecolor": "#663399", "linewidth": 2.2, "alpha": 0.75}
BAR_WIDTH = {"bar_width": 0.65}
ERRORBAR_PAINT = {"color": "#803239", "linewidth": 1.8, "alpha": 0.6}
ERRORBAR_CAPS = {"capsize": 8, "cap_thickness": 2.6}
RANGE_PAINT = {"facecolor": "#695DB2", "alpha": 0.6}
AXIS_GRID = {
    "grid_x": True,
    "grid_y": False,
    "grid_color": "#B58A34",
    "grid_linestyle": "--",
    "grid_linewidth": 0.85,
    "grid_alpha": 0.65,
}
AXIS_FRAME = {
    "spine_right": True,
    "spine_left": False,
    "spine_right_color": "#50278B",
    "spine_right_linewidth": 2.1,
}
AXIS_TICK_SIDES = {"ticks_top": True, "ticks_right": True, "ticks_bottom": True}
R_AXIS_VIEW = {
    "xlim": [1, 8],
    "xscale": "log",
    "invert_x": True,
    **AXIS_GRID,
    **AXIS_FRAME,
    **AXIS_TICK_SIDES,
}
MPL_AXIS_VIEW = {
    "xlim": [-0.25, 2.25],
    "ylim": [-0.3, 5.5],
    **AXIS_GRID,
    **AXIS_FRAME,
    **AXIS_TICK_SIDES,
}


def _series_patches(baseline, role, paint):
    (series,) = [el for el in baseline["manifest"]["elements"] if el["role"] == role]
    fields = {field["prop"]: field for field in series["editable"]}
    assert set(paint) <= fields.keys()
    if "linewidth" in paint:
        assert fields["linewidth"]["unit"] == "pt"
    identity = {"identity": series["identity"]} if "identity" in series else {}
    return series, [
        {"gid": series["gid"], "prop": prop, "value": value, **identity}
        for prop, value in paint.items()
    ]


def _run_ggplot(app, script, rscript, library=None):
    status, started = app.call(
        "/api/native/ggplot2",
        {
            "script": script,
            "object": "plot",
            "frame_pt": list(R_FRAME_PT),
            "rscript": rscript,
            **({"library": str(library)} if library is not None else {}),
        },
    )
    assert status == 202, started
    session = started["session"]
    assert session["owner"] == "desktop"
    route = f"/api/native/sessions/{session['session_id']}"
    deadline = time.monotonic() + COLD_START_TIMEOUT_S
    while session["state"] not in {"barrier", "ended", "detached", "failed"}:
        assert time.monotonic() < deadline, session
        time.sleep(0.2)
        _, state = app.call(route, timeout=5)
        session = state["session"]
    assert session["state"] == "barrier", session
    _, built = app.call(f"{route}/build", {}, timeout=60)
    (descriptor,) = built["descriptors"]
    return descriptor["asset_id"]


def _render(app, asset, patches):
    _, body = app.call(
        "/api/engine/render",
        {"id": asset, "patches": patches, "inline_svg": True},
        timeout=120,
    )
    return body


def _title(body, prop):
    return next(
        element
        for element in body["manifest"]["elements"]
        if element["role"] == "title" and any(item["prop"] == prop for item in element["editable"])
    )


def _panel(id_, asset, x, patches, *, scale=1, native_width=76.2):
    return {
        "id": id_,
        "type": "panel",
        "fileId": asset,
        "fileKind": "runtime",
        "x": x,
        "y": 5,
        "w": native_width * scale,
        "h": 50.8 * scale,
        "nativeW": native_width,
        "nativeH": 50.8,
        "figureFrame": 1,
        "overrides": patches,
    }


def _axis_style_patches(render, size):
    titles = [
        element for element in render["manifest"]["elements"] if element["role"] == "axis_label"
    ]
    assert len(titles) == 2
    return [
        {
            "gid": element["gid"],
            "prop": prop,
            "value": value,
            **({"identity": element["identity"]} if "identity" in element else {}),
        }
        for element in titles
        for prop, value in {**AXIS_FACES, "fontsize": size}.items()
    ]


def _comparable_svg_pixels(app, doc, files, r_panel):
    """混排页的 SVG，可在「图开着」与「重开后」两次导出之间逐像素比的形式：`(R 那一格, matplotlib 那一格)`。

    matplotlib 那一格两边的文字版来路不同（活图现画 / 存档旁存，ADR 0144），不拿文字版逐像素比。R 图两边都是
    同一份存档，照页面上那一格比；matplotlib 图单独按轮廓版再导一份比。"""
    request = _canvas_export_request(doc, files["svg"].stem + " outlines")
    r = request["canvas"]["objects"].pop(r_panel)
    request.update(formats=["svg"], svg_outline_text=True)
    assert request["canvas"]["objects"]
    outlines = _export_files(app, request)
    assert not _svg_texts(outlines)
    with pymupdf.open(files["svg"]) as mixed, pymupdf.open(outlines["svg"]) as mpl:
        k = mixed[0].rect.width / request["canvas"]["page_w_mm"]
        x, y = r["x_mm"] * k, r["y_mm"] * k
        cell = pymupdf.Rect(x, y, x + r["w_mm"] * k, y + r["h_mm"] * k)
        return mixed[0].get_pixmap(clip=cell).samples, mpl[0].get_pixmap().samples


def _svg_texts(files):
    ns = "{http://www.w3.org/2000/svg}text"
    return {"".join(node.itertext()).strip() for node in ElementTree.parse(files["svg"]).iter(ns)}


def _canvas_export_request(doc, filename):
    (canvas,) = doc["canvases"]
    return {
        "scope": "canvas",
        "filename": filename,
        "formats": ["pdf", "svg", "png"],
        "ppi": 144,
        "canvas": {
            "page_w_mm": canvas["page"]["w"],
            "page_h_mm": canvas["page"]["h"],
            "objects": [
                {
                    "type": "panel",
                    "id": panel["fileId"],
                    "x_mm": panel["x"],
                    "y_mm": panel["y"],
                    "w_mm": panel["w"],
                    "h_mm": panel["h"],
                    "overrides": panel["overrides"],
                    "figure_snapshot": panel["figureSnapshot"],
                }
                for panel in canvas["objects"]
            ],
        },
    }


def _export_files(app, request, *, svg_unavailable=None):
    _, result = app.call("/api/export", request)
    assert result["status"] == ("partial" if svg_unavailable else "done"), result
    out_dir = Path(result["export_dir"])
    outputs = {out["format"]: out for out in result["outputs"]}
    assert set(outputs) == set(request["formats"])
    if svg_unavailable:
        failed = outputs.pop("svg")
        assert failed["status"] == "failed"
        assert failed["error"]["code"] == "svg_source_unsupported"
        assert failed["error"]["params"]["id"] == svg_unavailable
        assert not (out_dir / f"{request['filename']}.svg").exists()
    files = {}
    semantics = set()
    for fmt, out in outputs.items():
        assert out["status"] == "done", out
        path = out_dir / out["name"]
        data = path.read_bytes()
        manifest = out["manifest"]
        assert manifest["format"] == fmt and manifest["checks"]["integrity"] == "verified"
        assert manifest["bytes"] == len(data)
        assert manifest["sha256"] == hashlib.sha256(data).hexdigest()
        assert manifest["identity"]["run"] == result["job_id"]
        semantics.add(manifest["identity"]["semantic"])
        files[fmt] = path
    assert len(semantics) == 1 and None not in semantics
    return files


def _assert_canvas_size(page):
    assert (page.rect.width, page.rect.height) == pytest.approx(
        [size * 72 / 25.4 for size in PAGE_MM], abs=0.01
    )


def _pdf_pixels(path):
    with pymupdf.open(path) as pdf:
        assert len(pdf) == 1
        (page,) = pdf
        _assert_canvas_size(page)
        split = R_PANEL_X * 72 / 25.4
        lines = [
            line["spans"]
            for block in page.get_text("dict")["blocks"]
            for line in block.get("lines", [])
        ]
        by_text = {"".join(span["text"] for span in line): line for line in lines}
        assert "Original signal" not in by_text
        mpl = by_text[MPL_EDIT]
        ggplot = by_text["Fuel economy"]
        assert max(span["bbox"][2] for span in mpl) < split
        assert min(span["bbox"][0] for span in ggplot) > split
        assert {span["color"] for span in ggplot} == {int(R_EDIT[1:], 16)}
        legend_left = split + R_LEGEND_POSITION[0] * R_FRAME_PT[0] * R_PANEL_SCALE
        assert legend_left < by_text["Drive type"][0]["bbox"][0] < legend_left + 10
        assert page.search_for("2.00") and page.search_for("7.00") and page.search_for("15.0")
        assert not page.search_for("3.00")
        low = tuple(component / 255 for component in bytes.fromhex("0D0887"))
        high = tuple(component / 255 for component in bytes.fromhex("F0F921"))
        drawn = page.get_drawings()
        minor_color = tuple(n / 255 for n in bytes.fromhex("9B371F"))
        minor = [p["rect"] for p in drawn if p["color"] == pytest.approx(minor_color, abs=0.003)]
        assert len(minor) >= 6
        assert all(rect.x0 > split and rect.height < 0.01 for rect in minor)
        assert all(rect.width == pytest.approx(3 * R_PANEL_SCALE, abs=0.02) for rect in minor)
        grid_color = tuple(n / 255 for n in bytes.fromhex(AXIS_GRID["grid_color"][1:]))
        grid = [p for p in drawn if p["color"] == pytest.approx(grid_color, abs=0.003)]
        assert any(p["rect"].x0 < split for p in grid)
        assert any(p["rect"].x0 > split for p in grid)
        assert all(p["rect"].width < 0.01 and p["rect"].height > 10 for p in grid)
        assert all(p["stroke_opacity"] == pytest.approx(0.65, abs=0.01) for p in grid)
        assert all(p["dashes"] != "[] 0" for p in grid)
        edge_color = tuple(n / 255 for n in bytes.fromhex(AXIS_FRAME["spine_right_color"][1:]))
        edges = sorted(
            (p for p in drawn if p["color"] == pytest.approx(edge_color, abs=0.003)),
            key=lambda p: p["rect"].x0,
        )
        assert len(edges) == 2
        assert edges[0]["rect"].x0 < split < edges[1]["rect"].x0
        assert all(p["rect"].width < 0.01 and p["rect"].height > 10 for p in edges)
        assert edges[0]["width"] == pytest.approx(2.1, abs=0.02)
        assert edges[1]["width"] == pytest.approx(2.1 * R_PANEL_SCALE, abs=0.02)
        for endpoint in (low, high):
            matches = [path for path in drawn if path["fill"] == pytest.approx(endpoint, abs=0.003)]
            assert any(path["rect"].height > 8 for path in matches), matches  # Guide strip and tip
            assert any(path["rect"].height < 7 for path in matches), matches  # Data markers
        curve_color = tuple(component / 255 for component in bytes.fromhex(R_CURVE_COLOR[1:]))
        (curve,) = [
            path
            for path in page.get_drawings()
            if path["color"] is not None and path["color"] == pytest.approx(curve_color, abs=0.002)
        ]
        assert curve["width"] == pytest.approx(R_CURVE_WIDTH * R_PANEL_SCALE, abs=0.02)
        assert curve["dashes"] != "[] 0"
        first, second = curve["items"]
        assert first[0] == second[0] == "l" and first[2] == second[1]
        assert first[1].x > first[2].x > second[2].x
        actual_ratio = (first[2].x - first[1].x) / (second[2].x - first[1].x)
        assert actual_ratio == pytest.approx(math.log(3.3 / 1.8) / math.log(5.2 / 1.8), abs=0.003)
        face = tuple(component / 255 for component in bytes.fromhex(BAR_PAINT["facecolor"][1:]))
        bars = [path for path in drawn if path["fill"] == pytest.approx(face, abs=0.003)]
        assert len(bars) == 4
        mpl_bars = sorted(
            (path["rect"] for path in bars if path["rect"].x0 < split),
            key=lambda rect: rect.x0,
        )
        assert len(mpl_bars) == 2
        spacing = (mpl_bars[1].x0 + mpl_bars[1].x1 - mpl_bars[0].x0 - mpl_bars[0].x1) / 2
        expected_width = spacing * BAR_WIDTH["bar_width"] / (1.55 - 0.45)
        assert [bar.width for bar in mpl_bars] == pytest.approx([expected_width] * 2, abs=0.02)
        r_bars = [path["rect"] for path in bars if path["rect"].x0 > split]
        assert len(r_bars) == 2  # Both R bars survived the inversion.
        assert all(bar.width > 0 and bar.height > 0 for bar in r_bars)
        widths = sorted(bar.width for bar in r_bars)
        half = BAR_WIDTH["bar_width"] / 2
        expected_width_ratio = math.log((2.3 + half) / (2.3 - half)) / math.log(
            (4.2 + half) / (4.2 - half)
        )
        assert widths[-1] / widths[0] == pytest.approx(expected_width_ratio, abs=0.006)
        assert all(path["fill_opacity"] == pytest.approx(0.75, abs=0.01) for path in bars)
        error_color = tuple(
            component / 255 for component in bytes.fromhex(ERRORBAR_PAINT["color"][1:])
        )
        errors = [path for path in drawn if path["color"] == pytest.approx(error_color, abs=0.003)]
        assert any(path["rect"].x0 < split for path in errors)
        assert any(path["rect"].x0 > split for path in errors)
        assert any(path["width"] == pytest.approx(1.8 * R_PANEL_SCALE, abs=0.02) for path in errors)
        assert all(path["stroke_opacity"] == pytest.approx(0.6, abs=0.01) for path in errors)
        r_caps = [
            path["rect"]
            for path in errors
            if path["rect"].x0 > split
            and path["width"]
            == pytest.approx(ERRORBAR_CAPS["cap_thickness"] * R_PANEL_SCALE, abs=0.02)
        ]
        assert len(r_caps) == 6
        assert all(rect.height < 0.01 for rect in r_caps)
        assert [rect.width for rect in r_caps] == pytest.approx(
            [ERRORBAR_CAPS["capsize"] * R_PANEL_SCALE] * 6, abs=0.02
        )
        assert any(
            path["rect"].x0 < split
            and path["width"] == pytest.approx(ERRORBAR_CAPS["cap_thickness"], abs=0.02)
            for path in errors
        )
        ribbon_color = tuple(n / 255 for n in bytes.fromhex(RANGE_PAINT["facecolor"][1:]))
        ribbons = [path for path in drawn if path["fill"] == pytest.approx(ribbon_color, abs=0.003)]
        assert all(path["seqno"] < curve["seqno"] for path in ribbons if path["rect"].x0 > split)
        assert len(ribbons) == 2
        assert sum(path["rect"].x0 > split for path in ribbons) == 1
        assert all(path["fill_opacity"] == pytest.approx(0.6, abs=0.01) for path in ribbons)
        bold_italic = pymupdf.TEXT_FONT_BOLD | pymupdf.TEXT_FONT_ITALIC
        for title, size in {
            "Time (min)": AXIS_PAGE_SIZE,
            "Signal (mV)": AXIS_PAGE_SIZE,
            "Displacement (L)": R_AXIS_PAGE_SIZE,
            "Highway mileage": AXIS_PAGE_SIZE,
        }.items():
            spans = [span for span in by_text[title] if span["text"].strip()]
            assert all(span["flags"] & bold_italic == bold_italic for span in spans), by_text[title]
            assert all(
                any(
                    name in span["font"].lower()
                    for name in ("mono", "courier", "consolas", "menlo")
                )
                for span in spans
            ), by_text[title]
            assert [span["size"] for span in spans] == pytest.approx([size] * len(spans), abs=0.025)
        return page.get_pixmap().samples


def _format_pixels(files):
    svg_tree = ElementTree.parse(files["svg"]).getroot()
    ns = "{http://www.w3.org/2000/svg}"
    assert svg_tree.tag == f"{ns}svg"
    assert svg_tree.find(f".//{ns}path") is not None
    assert svg_tree.find(f".//{ns}image") is None
    (title,) = [node for node in svg_tree.iter(f"{ns}text") if node.text == "Fuel economy"]
    assert R_EDIT.lower() in title.attrib["style"].lower()
    assert {"2.00", "7.00", "15.0"} <= {node.text for node in svg_tree.iter(f"{ns}text")}
    assert not any(node.text == "3.00" for node in svg_tree.iter(f"{ns}text"))
    tips = {}
    for endpoint in ("#0d0887", "#f0f921"):
        candidates = []
        for node in svg_tree.iter(f"{ns}polygon"):
            if f"fill: {endpoint}" not in node.attrib.get("style", "").lower():
                continue
            points = [tuple(map(float, pair.split(","))) for pair in node.attrib["points"].split()]
            if len(points) == 3 and len({x for x, _ in points}) == 2:
                candidates.append(points)
        (tips[endpoint],) = candidates
    assert max(x for x, _ in tips["#0d0887"]) < min(x for x, _ in tips["#f0f921"])
    (curve,) = [
        node
        for node in svg_tree.iter(f"{ns}polyline")
        if f"stroke: {R_CURVE_COLOR.lower()}" in node.attrib.get("style", "").lower()
    ]
    assert "stroke-width: 2.40" in curve.attrib["style"]
    assert "stroke-dasharray" in curve.attrib["style"]
    bar_styles = [
        node.attrib["style"].lower()
        for node in svg_tree.iter(f"{ns}rect")
        if f"fill: {BAR_PAINT['facecolor'].lower()}" in node.attrib.get("style", "").lower()
    ]
    assert len(bar_styles) == 2  # R rectangles. Matplotlib emits paths.
    assert all("stroke: #663399" in style and "stroke-width: 2.20" in style for style in bar_styles)
    (ribbon,) = [
        node
        for node in svg_tree.iter(f"{ns}polygon")
        if f"fill: {RANGE_PAINT['facecolor'].lower()}" in node.attrib.get("style", "").lower()
    ]
    assert "fill-opacity: 0.60" in ribbon.attrib["style"]
    paint_order = list(svg_tree.iter())
    assert paint_order.index(ribbon) < paint_order.index(curve)
    for label, page_size in (
        ("Displacement (L)", R_AXIS_PAGE_SIZE),
        ("Highway mileage", AXIS_PAGE_SIZE),
    ):
        (axis_title,) = [node for node in svg_tree.iter(f"{ns}text") if node.text == label]
        assert "font-weight: bold" in axis_title.attrib["style"]
        assert "font-style: italic" in axis_title.attrib["style"]
        css = dict(
            item.strip().split(":", 1)
            for item in axis_title.attrib["style"].split(";")
            if ":" in item
        )
        assert float(css["font-size"].strip().removesuffix("px")) == pytest.approx(
            page_size / R_PANEL_SCALE
        )
    with pymupdf.open(files["svg"]) as svg:
        assert len(svg) == 1
        _assert_canvas_size(svg[0])
    return _pdf_pixels(files["pdf"]), _png_pixels(files["png"])


def _png_pixels(path):
    with Image.open(path) as png:
        assert png.size == tuple(round(size * 144 / 25.4) for size in PAGE_MM)
        assert png.info["dpi"] == pytest.approx((144, 144), abs=0.01)
        rgba = png.convert("RGBA")
    right = rgba.crop((round(R_PANEL_X * 144 / 25.4), 0, rgba.width, rgba.height))
    title_color = (*bytes.fromhex(R_EDIT[1:]), 255)
    assert any(rgb == title_color for _, rgb in right.getcolors(right.width * right.height))
    return rgba.tobytes()


def _rendered_svg_pixels(result):
    svg = result["svg"]
    with pymupdf.open(stream=svg.encode("utf-8"), filetype="svg") as image:
        return image[0].get_pixmap().samples


def _assert_structured_pdf_export(app, doc):
    request = _canvas_export_request(doc, "Plain native figures")
    request["formats"] = ["pdf"]
    mpl, r = request["canvas"]["objects"]
    mpl["bookmark_title"] = "Matplotlib signal"
    r["bookmark_title"] = "ggplot2 fuel economy"
    caption = "Notes on native figures"
    request["canvas"]["objects"].append(
        {
            "type": "text",
            "text": caption,
            "x_mm": 5,
            "y_mm": 56,
            "w_mm": 155,
            "h_mm": 4,
            "size_pt": 8,
        }
    )
    # 画布 PDF 的四项附加缺省全开（ADR 0226 修订）；这份「普通」基线要显式关掉，才是没有书签 / 图层 / 附件的对照
    plain = _export_files(
        app,
        {
            **request,
            "pdf_panel_bookmarks": False,
            "pdf_panel_layers": False,
            "pdf_annotation_layer": False,
            "pdf_text_attachment": False,
        },
    )["pdf"]
    group_id = "mixed-figures"
    for panel, name in ((mpl, "matplotlib-panel"), (r, "ggplot2-panel")):
        panel["name"] = name
        panel["group_path"] = [group_id]
        panel["group_names"] = [group_id]
        panel["clip"] = [
            {
                "type": "path",
                "group": group_id,
                "x_mm": 0,
                "y_mm": 0,
                "w_mm": PAGE_MM[0],
                "h_mm": PAGE_MM[1],
                "subpaths": [
                    {
                        "closed": True,
                        "nodes": [{"p": point} for point in ([0, 0], [1, 0], [1, 1], [0, 1])],
                    }
                ],
            }
        ]
    exported = _export_files(
        app,
        {
            **request,
            "filename": "Native figures with bookmarks and notes",
            "formats": ["pdf", "svg"],
            "pdf_panel_bookmarks": True,
            "pdf_panel_layers": True,
            "pdf_annotation_layer": True,
            "pdf_text_attachment": True,
        },
    )
    svg = ElementTree.parse(exported["svg"])
    namespace = {"svg": "http://www.w3.org/2000/svg"}
    group = svg.find(f".//svg:g[@id='{group_id}']", namespace)
    assert group is not None
    assert [item.get("id") for item in group] == ["matplotlib-panel", "ggplot2-panel"]
    clip = group.attrib["clip-path"]
    assert clip.startswith("url(#") and clip.endswith(")")
    assert len(svg.findall(f".//svg:clipPath[@id='{clip[5:-1]}']", namespace)) == 1
    assert [item for item in group.iter() if item.get("clip-path") == clip] == [group]
    structured = exported["pdf"]
    titles = ["1. Matplotlib signal", "2. ggplot2 fuel economy"]
    with pikepdf.Pdf.open(structured) as pdf:
        outline = pdf.Root.Outlines
        first = outline.First
        second = first.Next
        assert outline.Count == 2 and second.objgen == outline.Last.objgen
        rectangles_mm = [
            (5, 5.2, 81.2, 56),
            (R_PANEL_X, 56 - 50.8 * R_PANEL_SCALE, R_PANEL_X + R_NATIVE_WIDTH * R_PANEL_SCALE, 56),
        ]
        for node, title, rect in zip((first, second), titles, rectangles_mm, strict=True):
            page, fit, *coords = node.Dest
            assert str(node.Title) == title
            assert page.objgen == pdf.pages[0].obj.objgen
            assert fit == pikepdf.Name.FitR
            assert [float(value) for value in coords] == pytest.approx(
                [mm * 72 / 25.4 for mm in rect], abs=0.001
            )

    with pymupdf.open(plain) as baseline, pymupdf.open(structured) as actual:
        assert baseline.get_toc() == [] and baseline.embfile_names() == []
        assert actual.get_toc() == [[1, title, 1] for title in titles]
        attachment = "tavotto-canvas-text.json"
        assert actual.embfile_names() == [attachment]
        payload = json.loads(actual.embfile_get(attachment))
        assert payload["source"] == "tavotto.canvas.text"
        assert payload["page"] == payload["schema_version"] == 1
        assert payload["annotations"] == [{"text": caption}]
        assert caption in actual[0].get_text()
        assert actual[0].get_pixmap(dpi=144).samples == baseline[0].get_pixmap(dpi=144).samples
        layers = actual.layer_ui_configs()
        assert [layer["text"] for layer in layers] == [*titles, "Canvas annotations"]
        assert all(layer["on"] for layer in layers)
        left = pymupdf.Rect(0, 0, (R_PANEL_X - 1) * 72 / 25.4, actual[0].rect.height)
        right = pymupdf.Rect(left.x1, 0, actual[0].rect.width, actual[0].rect.height)
        before = actual[0].get_pixmap(clip=right).samples
        actual.set_layer_ui_config(layers[1]["number"], action=pymupdf.PDF_OC_OFF)
        assert actual[0].get_pixmap(clip=right).samples != before
        assert actual[0].get_pixmap(clip=left).samples == baseline[0].get_pixmap(clip=left).samples
        actual.set_layer_ui_config(layers[1]["number"], action=pymupdf.PDF_OC_ON)
        assert actual[0].get_pixmap(clip=right).samples == before


def _assert_partial_svg_export(app, doc, project):
    supplement = "supplement.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=96, height=24)
        page.insert_text((6, 16), "Supplement", fontsize=9)
        pdf.save(project / supplement)
    request = _canvas_export_request(doc, "With supplement")
    request["canvas"]["objects"].append(
        {"type": "panel", "id": supplement, "x_mm": 135, "y_mm": 53, "w_mm": 24, "h_mm": 6}
    )
    files = _export_files(app, request, svg_unavailable=supplement)
    with pymupdf.open(files["pdf"]) as pdf:
        assert "Supplement" in pdf[0].get_text()
    _png_pixels(files["png"])


def _install(app, package, destination):
    with package.open("rb") as source:
        boundary, payload = encode_multipart(
            {
                "package": FileStorage(source, filename=package.name),
                "options": json.dumps({"destination": str(destination)}),
            }
        )
    request = urllib.request.Request(
        f"{app.base}/api/package/install",
        data=payload,
        headers={**app.auth, "Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310
            assert response.status == 201
            return json.load(response)["doc"]
    except urllib.error.HTTPError as exc:
        pytest.fail(f"Package installation returned HTTP {exc.code}: {exc.read().decode()}")


def _archived_previews(app, doc):
    (canvas,) = doc["canvases"]
    previews = {}
    for panel in canvas["objects"]:
        route = "/api/figure-preview"
        request = {
            "id": panel["fileId"],
            "patches": panel["overrides"],
            "figure_snapshot": panel["figureSnapshot"],
        }
        _, preview = app.call(route, request)
        assert preview["svg"]
        previews[panel["id"]] = preview["svg"]
        with pytest.raises(HttpError) as mismatch:
            app.call(route, {**request, "patches": []})
        assert mismatch.value.status == 422
    return previews


def test_mixed_native_project_survives_portable_install(tmp_path):
    executable = os.environ.get("TAVOTTO_TEST_EXE")
    rscript = os.environ.get("TAVOTTO_TEST_RSCRIPT")
    if not executable and not rscript:
        pytest.skip("set TAVOTTO_TEST_RSCRIPT to qualify a real R runtime")
    assert rscript and Path(rscript).is_file(), "A real Rscript is required"
    app_binary = Path(executable).resolve(strict=True) if executable else None
    project = tmp_path / "原始 项目"
    project.mkdir()
    (project / "mpl_response.py").write_text(MPL_SCRIPT, encoding="utf-8")
    library = tmp_path / "Project R library"
    library.mkdir()
    subprocess.run(
        [
            rscript,
            "--vanilla",
            "-e",
            'stopifnot(file.copy(find.package("ggplot2"), commandArgs(TRUE)[[1]], recursive = TRUE))',
            str(library),
        ],
        check=True,
        timeout=45,
    )
    (project / "fuel.R").write_text(
        'stopifnot(identical(normalizePath(find.package("ggplot2"), winslash = "/"), '
        'normalizePath(file.path(.libPaths()[[1L]], "ggplot2"), winslash = "/")), '
        'basename(.libPaths()[[1L]]) == "Project R library")\n' + R_SCRIPT,
        encoding="utf-8",
    )
    (project / "tavotto_registry.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scripts": {
                    "mpl_response.py": {"entry": "main", "cost": "light", "stems": ["Signal"]}
                },
            }
        ),
        encoding="utf-8",
    )
    with sidecar_app(project, tmp_path / "warm", executable=app_binary) as app:
        if app_binary is not None:
            _, environment = app.call("/api/engine/environment?probe=matplotlib", timeout=120)
            assert environment["source"] == "bundled", environment
        status, run = app.call("/api/registry/probe", {"script": "mpl_response.py"}, timeout=120)
        assert status == 200 and run["registered"], run
        (mpl,) = [item for item in run["descriptors"] if item["stem"] == "Signal"]
        mpl_asset = mpl["asset_id"]
        with pytest.raises(HttpError) as missing_library:
            _run_ggplot(app, "fuel.R", rscript, library / "absent")
        assert missing_library.value.status == 400
        r_asset = _run_ggplot(app, "fuel.R", rscript, library)
        mpl_baseline = _render(app, mpl_asset, [])
        r_baseline = _render(app, r_asset, [])
        mpl_title = _title(mpl_baseline, "text")
        r_title = _title(r_baseline, "color")
        mpl_patch = {"gid": mpl_title["gid"], "prop": "text", "value": MPL_EDIT}
        r_patch = {
            "gid": r_title["gid"],
            "prop": "color",
            "value": R_EDIT,
            "identity": r_title["identity"],
        }
        for asset, patch in ((mpl_asset, mpl_patch), (r_asset, r_patch)):
            after = _title(_render(app, asset, [patch]), patch["prop"])
            assert (
                next(item["value"] for item in after["editable"] if item["prop"] == patch["prop"])
                == patch["value"]
            )
        mpl_patches = [mpl_patch, *_axis_style_patches(mpl_baseline, AXIS_PAGE_SIZE)]
        _, mpl_view_patches = _series_patches(mpl_baseline, "axes", MPL_AXIS_VIEW)
        mpl_patches.extend(mpl_view_patches)
        r_bulk = [r_patch, *_axis_style_patches(r_baseline, AXIS_PAGE_SIZE / R_PANEL_SCALE)]
        r_single = [
            {**patch, "value": R_AXIS_PAGE_SIZE / R_PANEL_SCALE}
            if patch["gid"] == "axis.x.bottom.title" and patch["prop"] == "fontsize"
            else patch
            for patch in r_bulk
        ]
        bulk_svg = _render(app, r_asset, r_bulk)["svg"]
        sized_svg = _render(app, r_asset, r_single)["svg"]
        assert sized_svg != bulk_svg
        assert _render(app, r_asset, r_bulk)["svg"] == bulk_svg
        r_elements = {el["gid"]: el for el in r_baseline["manifest"]["elements"]}
        legend = r_elements["legend.right"]
        moved_patches = [
            *r_single,
            {
                "gid": legend["gid"],
                "prop": "loc_frac",
                "value": R_LEGEND_POSITION,
                "identity": legend["identity"],
            },
        ]
        moved = _render(app, r_asset, moved_patches)
        assert moved["svg"] != sized_svg
        assert _render(app, r_asset, r_single)["svg"] == sized_svg
        assert _render(app, r_asset, moved_patches)["svg"] == moved["svg"]
        curve = r_elements["layer.2.line"]
        scale = r_elements[R_COLOR_SCALE_GID]
        assert scale["role"] == "colorbar"
        assert curve["role"] == "line" and curve["geometry"]["kind"] == "polyline"
        r_patches = [
            *moved_patches,
            *[
                {
                    "gid": gid,
                    "prop": "format",
                    "value": value,
                    "identity": r_elements[gid]["identity"],
                }
                for gid, value in R_TICK_FORMATS.items()
            ],
            *[
                {
                    "gid": "axis.x.bottom.ticks",
                    "prop": prop,
                    "value": value,
                    "identity": r_elements["axis.x.bottom.ticks"]["identity"],
                }
                for prop, value in {"major_mode": "fixed", "major_values": [2, 4, 7]}.items()
            ],
            *[
                {"gid": curve["gid"], "prop": prop, "value": value, "identity": curve["identity"]}
                for prop, value in {
                    "linewidth": R_CURVE_WIDTH,
                    "linestyle": "--",
                    "color": R_CURVE_COLOR,
                }.items()
            ],
            *[
                {"gid": scale["gid"], "prop": prop, "value": value, "identity": scale["identity"]}
                for prop, value in R_COLOR_SCALE.items()
            ],
        ]
        r_axes, r_view_patches = _series_patches(r_baseline, "axes", R_AXIS_VIEW)
        assert r_axes["identity"].startswith("r10:")
        before_view = _render(app, r_asset, r_patches)["svg"]
        mpl_y = next(
            el for el in mpl_baseline["manifest"]["elements"] if el["gid"] == "axes_0.yticks"
        )
        assert mpl_y["tick_host"] == {"axes_gid": "axes_0", "axis": "y"}
        precision = _render(app, r_asset, [*r_patches, *r_view_patches])
        assert precision["svg"] != before_view
        ticks = next(
            el for el in precision["manifest"]["elements"] if el["gid"] == "axis.x.bottom.ticks"
        )
        assert ticks["identity"] == r_elements["axis.x.bottom.ticks"]["identity"]
        tick_fields = {field["prop"]: field["value"] for field in ticks["editable"]}
        assert tick_fields["major_mode"] == "fixed"
        assert tick_fields["major_values"] == [2, 4, 7]
        (edited_axes,) = [el for el in precision["manifest"]["elements"] if el["role"] == "axes"]
        assert edited_axes["identity"] == r_axes["identity"]
        view_fields = {f["prop"]: f["value"] for f in edited_axes["editable"]}
        assert {prop: view_fields[prop] for prop in R_AXIS_VIEW} == R_AXIS_VIEW
        captured_sides = {
            f["prop"]: f["value_original"]
            for f in edited_axes["editable"]
            if f["prop"] in AXIS_TICK_SIDES
        }
        assert captured_sides == {"ticks_top": False, "ticks_right": False, "ticks_bottom": False}
        invert_x = next(f for f in edited_axes["editable"] if f["prop"] == "invert_x")
        assert invert_x["value"] is True and invert_x["value_original"] is False
        with pytest.raises(HttpError):
            _render(app, r_asset, [{**r_view_patches[0], "identity": "r10:stale"}])
        assert _render(app, r_asset, r_patches)["svg"] == before_view
        assert precision["svg"] != moved["svg"]
        assert _render(app, r_asset, moved_patches)["svg"] == moved["svg"]
        r_patches.extend(r_view_patches)
        assert _render(app, r_asset, r_patches)["svg"] == precision["svg"]
        assert "#9B371F" not in precision["svg"]
        minor_target = r_elements[R_MINOR_TICK_GID]
        assert minor_target["tick_host"] == mpl_y["tick_host"]
        minor_patches = [
            {
                "gid": minor_target["gid"],
                "prop": prop,
                "value": value,
                "identity": minor_target["identity"],
            }
            for prop, value in R_MINOR_TICKS.items()
        ]
        with_minor = _render(app, r_asset, [*r_patches, *minor_patches])
        edited_minor = next(
            el for el in with_minor["manifest"]["elements"] if el["gid"] == R_MINOR_TICK_GID
        )
        assert edited_minor["identity"] == minor_target["identity"]
        assert {
            field["prop"]: field["value"]
            for field in edited_minor["editable"]
            if field["prop"] in R_MINOR_TICKS
        } == R_MINOR_TICKS
        assert "#9B371F" in with_minor["svg"]
        assert _render(app, r_asset, r_patches)["svg"] == precision["svg"]
        r_patches.extend(minor_patches)
        assert _render(app, r_asset, r_patches)["svg"] == with_minor["svg"]
        edited_scale = next(
            el for el in precision["manifest"]["elements"] if el["gid"] == R_COLOR_SCALE_GID
        )
        assert edited_scale["identity"] == scale["identity"]
        assert scale["bbox"][2] * R_FRAME_PT[0] < scale["bbox"][3] * R_FRAME_PT[1]
        assert edited_scale["bbox"][2] * R_FRAME_PT[0] > edited_scale["bbox"][3] * R_FRAME_PT[1]
        fields = {field["prop"]: field["value"] for field in edited_scale["editable"]}
        left, top, width, height = edited_scale["bbox"]
        assert edited_scale["resizable"] is True
        assert fields.pop("position") == pytest.approx([left, 1 - top - height, width, height])
        assert fields == R_COLOR_SCALE | {
            "label": "City mileage",
            "tick_color": "#000000",
            "tick_fontsize": 8.8,
            "visible": True,
        }
        _, mpl_bar_patches = _series_patches(mpl_baseline, "bar_series", BAR_PAINT)
        r_bars, r_bar_patches = _series_patches(with_minor, "bar_series", BAR_PAINT)
        mpl_errors, mpl_error_patches = _series_patches(mpl_baseline, "errorbar", ERRORBAR_PAINT)
        edited_mpl = _render(app, mpl_asset, [*mpl_patches, *mpl_bar_patches, *mpl_error_patches])
        edited_mpl_errors = next(
            el for el in edited_mpl["manifest"]["elements"] if el["gid"] == mpl_errors["gid"]
        )
        mpl_fields = {field["prop"]: field["value"] for field in edited_mpl_errors["editable"]}
        for prop, value in ERRORBAR_PAINT.items():
            assert mpl_fields[prop] == value
        (original_cap,) = [
            field["value"] for field in mpl_errors["editable"] if field["prop"] == "cap_thickness"
        ]
        assert mpl_fields["cap_thickness"] == original_cap
        r_errors, r_error_patches = _series_patches(with_minor, "errorbar", ERRORBAR_PAINT)
        _, mpl_range_patches = _series_patches(mpl_baseline, "fill", RANGE_PAINT)
        r_range, r_range_patches = _series_patches(with_minor, "fill", RANGE_PAINT)
        changed = _render(
            app, r_asset, [*r_patches, *r_bar_patches, *r_error_patches, *r_range_patches]
        )
        edited_bars = next(
            el for el in changed["manifest"]["elements"] if el["gid"] == r_bars["gid"]
        )
        assert edited_bars["identity"] == r_bars["identity"]
        assert edited_bars["geometry"]["paths"] == r_bars["geometry"]["paths"]
        bar_fields = {field["prop"]: field["value"] for field in edited_bars["editable"]}
        assert bar_fields == {
            **BAR_PAINT,
            "bar_width": 0.36,
            "zorder": 3,
            "hatch": "",
            "hatchcolor": BAR_PAINT["edgecolor"],
            "hatch_linewidth": 1.0,
        }
        edited_errors = next(
            el for el in changed["manifest"]["elements"] if el["gid"] == r_errors["gid"]
        )
        assert edited_errors["geometry"]["paths"] == r_errors["geometry"]["paths"]
        error_fields = {field["prop"]: field["value"] for field in edited_errors["editable"]}
        assert {prop: error_fields[prop] for prop in ERRORBAR_PAINT} == ERRORBAR_PAINT
        with pytest.raises(HttpError):
            _render(app, r_asset, [{**r_bar_patches[0], "identity": "r7:stale"}])
        edited_range = next(
            el for el in changed["manifest"]["elements"] if el["gid"] == r_range["gid"]
        )
        assert edited_range["geometry"]["paths"] == r_range["geometry"]["paths"]
        assert {field["prop"]: field["value"] for field in edited_range["editable"]} == {
            **RANGE_PAINT,
            "zorder": 5,
        }
        with pytest.raises(HttpError):
            _render(app, r_asset, [{**r_range_patches[0], "identity": "r9:stale"}])
        assert _render(app, r_asset, r_patches)["svg"] == with_minor["svg"]
        r_patches.extend([*r_bar_patches, *r_error_patches, *r_range_patches])
        mpl_patches.extend([*mpl_bar_patches, *mpl_error_patches, *mpl_range_patches])
        assert _render(app, r_asset, r_patches)["svg"] == changed["svg"]
        for baseline, patches in ((mpl_baseline, mpl_patches), (with_minor, r_patches)):
            _, cap_patches = _series_patches(baseline, "errorbar", ERRORBAR_CAPS)
            patches.extend(cap_patches)
        for asset, baseline, patches in (
            (mpl_asset, mpl_baseline, mpl_patches),
            (r_asset, with_minor, r_patches),
        ):
            series, width_patches = _series_patches(baseline, "bar_series", BAR_WIDTH)
            before_width = _rendered_svg_pixels(_render(app, asset, patches))
            wider = _render(app, asset, [*patches, *width_patches])
            wider_series = next(
                item for item in wider["manifest"]["elements"] if item["gid"] == series["gid"]
            )
            field = next(f for f in wider_series["editable"] if f["prop"] == "bar_width")
            assert field["value"] == BAR_WIDTH["bar_width"]
            assert _rendered_svg_pixels(wider) != before_width
            assert _rendered_svg_pixels(_render(app, asset, patches)) == before_width
            patches.extend(width_patches)
        behind = _render(app, r_asset, r_patches)
        layer_order = {
            "gid": curve["gid"],
            "identity": curve["identity"],
            "prop": "zorder",
            "value": R_CURVE_ZORDER,
        }
        in_front = _render(app, r_asset, [*r_patches, layer_order])
        ordered = {el["gid"]: el for el in in_front["manifest"]["elements"]}
        ordered_curve = ordered[curve["gid"]]
        field = next(field for field in ordered_curve["editable"] if field["prop"] == "zorder")
        assert field["value"] == R_CURVE_ZORDER and field["value_original"] == 2
        assert (
            ordered_curve["geometry"]["paint_order"]
            > ordered[r_range["gid"]]["geometry"]["paint_order"]
        )
        assert _rendered_svg_pixels(in_front) != _rendered_svg_pixels(behind)
        assert _render(app, r_asset, r_patches)["svg"] == behind["svg"]
        r_patches.append(layer_order)
        document = {
            "schema": 3,
            "project": {"id": "mixed", "name": "Mixed native"},
            "activeCanvasId": "first",
            "canvases": [
                {
                    "id": "first",
                    "name": "Mixed native",
                    "schema": 2,
                    "page": {"w": PAGE_MM[0], "h": PAGE_MM[1]},
                    "guides": [],
                    "objects": [
                        _panel("mpl", mpl_asset, 5, mpl_patches),
                        _panel(
                            "r",
                            r_asset,
                            R_PANEL_X,
                            r_patches,
                            scale=R_PANEL_SCALE,
                            native_width=R_NATIVE_WIDTH,
                        ),
                    ],
                }
            ],
        }
        _, saved = app.call(LAYOUT + "?target=project", document)
        assert set(saved["figure_snapshots"]) == {"mpl", "r"}
        _, confirmed = app.call(LAYOUT)
        expected_previews = _archived_previews(app, confirmed)
        warm = _export_files(app, _canvas_export_request(confirmed, "Before transfer"))
        expected = _format_pixels(warm)
        expected_svg = _comparable_svg_pixels(app, confirmed, warm, r_panel=1)
        assert MPL_EDIT in _svg_texts(warm)  # 图还开着：matplotlib 那一格的文字可编辑
        canvas_ids = [canvas["id"] for canvas in confirmed["canvases"]]
        _, packed = app.call("/api/package", {"doc": confirmed, "canvas_ids": canvas_ids})
        assert packed["document_format"] == "v4", packed
        package = project / "tavottofile" / "export" / packed["name"]
        assert (project / "r-builds.txt").read_text(encoding="utf-8").splitlines() == ["built"]
        assert app.call(LAYOUT)[1] == confirmed
    assert app.proc.returncode == 0

    empty = tmp_path / "空白 项目"
    empty.mkdir()
    receiver = tmp_path / "接收 项目"
    with sidecar_app(empty, tmp_path / "receiving", executable=app_binary) as app:
        installed = _install(app, package, receiver)
        for script in ("mpl_response.py", "fuel.R"):
            (receiver / script).unlink(missing_ok=True)
        _, opened = app.call("/api/projects/open", {"path": str(receiver)})
        assert opened["open"], opened
        _, saved = app.call(LAYOUT + "?target=project", installed)
        assert saved["ok"], saved
    assert app.proc.returncode == 0

    with sidecar_app(receiver, tmp_path / "reopened", executable=app_binary) as app:
        _, reopened = app.call(LAYOUT)
        assert reopened["canvases"] == confirmed["canvases"]
        assert _archived_previews(app, reopened) == expected_previews
        exported = _export_files(app, _canvas_export_request(reopened, "After transfer"))
        assert _format_pixels(exported) == expected
        assert _comparable_svg_pixels(app, reopened, exported, r_panel=1) == expected_svg
        # 换了机器、没有打开过图：matplotlib 那一格如实是轮廓，R 的存档本来就是文字
        cold_texts = _svg_texts(exported)
        assert MPL_EDIT not in cold_texts and "Fuel economy" in cold_texts
        _assert_structured_pdf_export(app, reopened)
        _assert_partial_svg_export(app, reopened, receiver)
        query = urllib.parse.urlencode({"project_root": str(receiver.resolve())})
        _, sessions = app.call(f"/api/native/sessions?{query}")
        assert sessions["sessions"] == []
        assert not (receiver / "r-builds.txt").exists()
    assert app.proc.returncode == 0


MCP_R_SCRIPT = """\
cat("capture\\n", file = "executions.txt", append = TRUE)
d <- data.frame(x = c(1,2,4), y = c(1,4,3))
plot <- ggplot2::ggplot(d, ggplot2::aes(x,y)) +
    ggplot2::geom_point() + ggplot2::labs(title = "From R")
"""


def test_mcp_edits_the_existing_r_capture(tmp_path):
    from tavotto.engine import session_client
    from test_mcp_roundtrip import Client
    from test_native_ggplot_capture import _rscript_with_capture_packages

    rscript = _rscript_with_capture_packages()
    executable = os.environ.get("TAVOTTO_TEST_EXE")
    bundle = Path(executable) if executable else None
    project = tmp_path / "Native R"
    project.mkdir()
    script = project / "Source.R"
    script.write_text(MCP_R_SCRIPT, encoding="utf-8")
    work = tmp_path / "desktop"

    with sidecar_app(project, work, executable=bundle) as app:
        asset = _run_ggplot(app, script.name, rscript)
        desktop = _render(app, asset, [])
        target = _title(desktop, "color")
        edit = [{"gid": target["gid"], "prop": "color", "value": "#D32354"}]
        expected = _render(app, asset, edit)
        _, sessions = app.call("/api/native/sessions")
        (session,) = sessions["sessions"]
        route = f"/api/native/sessions/{session['session_id']}"
        stem = desktop["manifest"]["stem"]
        port = urllib.parse.urlsplit(app.base).port
        client = Client(str(project), str(work / "data"), executable=bundle)
        try:
            client.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
            args = {"script_path": str(script)}
            before = client.call("tools/call", {"name": "tavotto_open_figure", "arguments": args})
            denied = before["result"]["structuredContent"]
            assert denied["code"] == "native_edit_connection_required"
            assert denied["next"]["action"] == "ask_user"
            assert "允许 MCP 编辑" in denied["next"]["question"]
            from tavotto.engine import nativeedit

            assert (
                session_client.loopback_request(
                    port,
                    route + "/allow-mcp",
                    payload=b"{}",
                    timeout=5,
                )[0]
                == 401
            )
            _, allow = app.call(route + "/allow-mcp", {})
            assert allow == {"ok": True, "stem": stem, "expires_in": nativeedit.OFFER_SECONDS}

            (offer,) = (work / "data" / "session" / "native-edit").glob("*.json")
            token = json.loads(offer.read_text(encoding="utf-8"))["token"]
            headers = {nativeedit.TOKEN_HEADER: token, "Content-Type": "application/json"}
            assert (
                session_client.loopback_request(port, route, headers=headers, timeout=5)[0] == 401
            )
            bad_figure = json.dumps({"figure": [str(tmp_path), script.name, stem]}).encode()
            assert (
                session_client.loopback_request(
                    port,
                    nativeedit.PATH,
                    payload=bad_figure,
                    headers=headers,
                    timeout=5,
                )[0]
                == 403
            )

            opened = client.tool("tavotto_open_figure", {**args, "include_png": True})
            assert "preview_png_base64" in opened
            assert opened["capture_source"] == "ggplot2"
            outsider = tmp_path / "Another project"
            outsider.mkdir()
            other_client = Client(str(outsider), str(work / "data"), executable=bundle)
            try:
                other_client.call(
                    "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}}
                )
                denied = other_client.call(
                    "tools/call", {"name": "tavotto_open_figure", "arguments": args}
                )
                assert denied["result"]["structuredContent"]["code"] == "path_out_of_scope"
            finally:
                other_client.close()
            sid = opened["session_id"]
            out = client.tool("tavotto_apply_overrides", {"session_id": sid, "patches": edit})
            assert _title(out, "color") == _title(expected, "color")
            assert out["svg"] == expected["svg"]
            assert token not in json.dumps(out)
            restarted = Client(str(project), str(work / "data"), executable=bundle)
            try:
                restarted.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
                restored = restarted.tool("tavotto_session_state", {"session_id": sid})
                assert restored["restored"] and restored["svg"] == expected["svg"]
            finally:
                restarted.close()
            exported = client.tool(
                "tavotto_export",
                {
                    "session_id": sid,
                    "formats": ["pdf", "svg", "png", "tiff"],
                    "dpi": 120,
                    "explicit_confirm": True,
                },
            )
            assert exported["status"] == "done", exported["files"]
            exports = {f["format"]: Path(f["path"]) for f in exported["files"]}
            assert set(exports) == {"pdf", "svg", "png", "tiff"}
            assert exports["svg"].read_text(encoding="utf-8") == expected["svg"]
            with pymupdf.open(exports["pdf"]) as pdf:
                (page,) = pdf
                lines = [
                    line["spans"]
                    for block in page.get_text("dict")["blocks"]
                    for line in block.get("lines", [])
                ]
                (title,) = [
                    spans for spans in lines if "".join(span["text"] for span in spans) == "From R"
                ]
                assert {span["color"] for span in title} == {0xD32354}
            with Image.open(exports["png"]) as png, Image.open(exports["tiff"]) as tiff:
                # PNG stores density in whole pixels per metre.
                assert png.info["dpi"] == pytest.approx((120, 120), abs=0.013)
                assert tiff.size == png.size
                assert png.convert("RGB").tobytes() == tiff.convert("RGB").tobytes()
            undone = client.tool("tavotto_apply_overrides", {"session_id": sid, "patches": []})
            assert _title(undone, "color") == target
            client.tool("tavotto_close_session", {"session_id": sid})
            opened = client.tool(
                "tavotto_open_figure", {"project_path": str(project), "stem": stem}
            )
            assert opened["svg"] == desktop["svg"]
            stale_id = opened["session_id"]
            _, still_open = app.call(route)
            assert still_open["session"]["state"] == "barrier"
            assert _title(_render(app, asset, edit), "color") == _title(expected, "color")
            assert script.read_text(encoding="utf-8") == MCP_R_SCRIPT
            assert (project / "executions.txt").read_text(encoding="utf-8").splitlines() == [
                "capture"
            ]
            _, released = app.call(route + "/continue", {})
            assert released["ok"]
            after = client.call("tools/call", {"name": "tavotto_open_figure", "arguments": args})
            assert after["result"]["structuredContent"]["code"] == nativeedit.RECONNECT
            _run_ggplot(app, script.name, rscript)
            _, sessions = app.call("/api/native/sessions")
            (replacement,) = [item for item in sessions["sessions"] if item["state"] == "barrier"]
            app.call(f"/api/native/sessions/{replacement['session_id']}/allow-mcp", {})
            restarted = Client(str(project), str(work / "data"), executable=bundle)
            try:
                restarted.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
                stale = restarted.call(
                    "tools/call",
                    {"name": "tavotto_session_state", "arguments": {"session_id": stale_id}},
                )["result"]["structuredContent"]
                assert stale["code"] == "session_restore_failed"
                assert stale["reason"] == "native_capture_changed"
                assert restarted.tool("tavotto_open_figure", args)["svg"] == desktop["svg"]
            finally:
                restarted.close()

        finally:
            client.close()


def test_mcp_and_desktop_share_a_saved_r_panel(tmp_path):
    from tavotto.engine import nativeedit, patchspec, pool, session_client
    from test_mcp_roundtrip import Client
    from test_native_ggplot_capture import _rscript_with_capture_packages

    rscript = _rscript_with_capture_packages()
    executable = os.environ.get("TAVOTTO_TEST_EXE")
    bundle = Path(executable) if executable else None
    project = tmp_path / "Mixed project"
    project.mkdir()
    script = project / "Source.R"
    script.write_text(MCP_R_SCRIPT, encoding="utf-8")
    (project / "mpl.py").write_text(MPL_SCRIPT, encoding="utf-8")
    (project / "tavotto_registry.json").write_text(
        '{"version":1,"scripts":{"mpl.py":{"entry":"main","cost":"light","stems":["Signal"]}}}',
        encoding="utf-8",
    )
    name, path = "Shared", "/api/layouts/Shared"
    work = tmp_path / "desktop"

    def pixels(files):
        with pymupdf.open(files["pdf"]) as pdf:
            (page,) = pdf
            assert "Original signal" in page.get_text() and "From R" in page.get_text()
            lines = [
                line["spans"]
                for block in page.get_text("dict")["blocks"]
                for line in block.get("lines", [])
            ]
            (title,) = [
                spans for spans in lines if "".join(span["text"] for span in spans) == "From R"
            ]
            assert {span["color"] for span in title} == {0xD32354}
            with Image.open(files["png"]) as png:
                return page.get_pixmap().samples, png.tobytes()

    with sidecar_app(project, work, executable=bundle) as app:
        r_asset = _run_ggplot(app, script.name, rscript)
        _, probe = app.call("/api/registry/probe", {"script": "mpl.py"})
        (mpl,) = [
            descriptor for descriptor in probe["descriptors"] if descriptor["stem"] == "Signal"
        ]
        original = _render(app, r_asset, [])
        title = _title(original, "color")
        patch = {"gid": title["gid"], "identity": title["identity"], "prop": "color"}
        before = [{**patch, "value": "#449152"}]
        after = [{**patch, "value": "#D32354"}]
        old_preview = _render(app, r_asset, before)
        new_preview = _render(app, r_asset, after)
        doc = {
            "schema": 3,
            "project": {"id": "shared", "name": name},
            "activeCanvasId": "first",
            "canvases": [
                {
                    "id": "first",
                    "name": name,
                    "schema": 2,
                    "page": {"w": PAGE_MM[0], "h": PAGE_MM[1]},
                    "guides": [],
                    "objects": [
                        _panel("mpl", mpl["asset_id"], 5, []),
                        _panel("r", r_asset, R_PANEL_X, before),
                    ],
                }
            ],
        }
        _, initially_saved = app.call(path + "?target=project", doc)
        _, old_doc = app.call(path)
        old_panel = old_doc["canvases"][0]["objects"][1]
        assert old_panel["figureSnapshot"]["patchHash"] == patchspec.patch_hash(before)
        _, sessions = app.call("/api/native/sessions")
        (session,) = sessions["sessions"]
        route = f"/api/native/sessions/{session['session_id']}"
        app.call(route + "/allow-mcp", {})

        client = Client(str(project), str(work / "data"), executable=bundle)
        try:
            client.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
            args = {"script_path": str(script), "layout": name, "panel": "r"}
            opened = client.tool("tavotto_open_figure", args)
            assert opened["binding"]["state"] == "bound"
            assert opened["svg"] == old_preview["svg"]
            sid = opened["session_id"]
            applied = client.tool("tavotto_apply_overrides", {"session_id": sid, "patches": after})
            assert applied["svg"] == new_preview["svg"]
            written = applied["layout_written"]
            assert written["layout"] == name and written["panel"] == "r"
            _, updated = app.call(path)
            (mpl_panel, new_panel) = updated["canvases"][0]["objects"]
            assert mpl_panel == old_doc["canvases"][0]["objects"][0]
            assert new_panel["overrides"] == after
            saved = new_panel["figureSnapshot"]
            assert saved["receiptId"] == old_panel["figureSnapshot"]["receiptId"]
            assert saved["patchHash"] == patchspec.patch_hash(after)
            assert saved["snapshotId"] != old_panel["figureSnapshot"]["snapshotId"]
            _, differences = app.call(
                path + "/agent-additions?base_revision=" + initially_saved["revision"]
            )
            assert differences["available"]
            (changed_canvas,) = differences["canvases"]
            assert changed_canvas["changed"] == [{"before": old_panel, "after": new_panel}]

            (file,) = (work / "data" / "session" / "native-edit").glob("*.json")
            offer = json.loads(file.read_text(encoding="utf-8"))

            def commit_rpc(**fields):
                payload = {
                    "figure": [
                        pool._norm_dir(str(project)),
                        script.name,
                        original["manifest"]["stem"],
                    ],
                    "capture_execution": offer["capture_execution"],
                    "action": "commit_layout",
                    "patches": before,
                    "layout": name,
                    "canvas": "first",
                    "panel": "r",
                    **fields,
                }
                status, raw = session_client.loopback_request(
                    urllib.parse.urlsplit(app.base).port,
                    nativeedit.PATH,
                    timeout=5,
                    payload=json.dumps(payload).encode(),
                    headers={
                        nativeedit.TOKEN_HEADER: offer["token"],
                        "Content-Type": "application/json",
                    },
                )
                return status, json.loads(raw)

            status, stale = commit_rpc(revision=initially_saved["revision"])
            assert status == 409 and stale["code"] == "layout_changed"
            status, wrong = commit_rpc(revision=written["revision"], panel="mpl")
            assert status == 409 and wrong["code"] == "svg_source_unavailable"
            status, missing = commit_rpc(revision=written["revision"], layout="Missing")
            assert status == 409 and missing["code"] == "layout_not_found"
            assert app.call(path)[1] == updated

            warm = _export_files(app, _canvas_export_request(updated, "Warm"))
            hot = pixels(warm), _comparable_svg_pixels(app, updated, warm, r_panel=1)
            assert {"Original signal", "From R"} <= _svg_texts(warm)
            client.tool(
                "tavotto_layout_annotate_undo",
                {"project_path": str(project), "layout": name, "undo_token": written["undo_token"]},
            )
            assert app.call(path)[1] == old_doc
            synced = client.tool("tavotto_session_state", {"session_id": sid})
            assert synced["svg"] == old_preview["svg"]
            client.tool("tavotto_apply_overrides", {"session_id": sid, "patches": after})
            assert app.call(path)[1] == updated
            assert (project / "executions.txt").read_text(encoding="utf-8").splitlines() == [
                "capture"
            ]
            locked_doc = json.loads(json.dumps(updated))
            locked_doc["canvases"][0]["objects"][1]["lockedGids"] = [title["gid"]]
            _, locked_saved = app.call("/api/layouts/Locked?target=project", locked_doc)
            status, denied = commit_rpc(layout="Locked", revision=locked_saved["revision"])
            assert status == 409 and denied["code"] == "locked"
            _, still_locked = app.call("/api/layouts/Locked")
            assert still_locked["canvases"][0]["objects"][1]["overrides"] == after
        finally:
            client.close()

    script.rename(tmp_path / "Moved.R")
    (project / "mpl.py").rename(tmp_path / "moved.py")
    with sidecar_app(project, tmp_path / "cold", executable=bundle) as app:
        _, reopened = app.call(path)
        assert reopened == updated
        exported = _export_files(app, _canvas_export_request(reopened, "Cold"))
        assert (pixels(exported), _comparable_svg_pixels(app, reopened, exported, r_panel=1)) == hot
        cold_texts = _svg_texts(exported)
        assert "From R" in cold_texts and "Original signal" not in cold_texts
