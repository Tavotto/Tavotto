import json
import math
import os
import re
import subprocess
import sys
import urllib.request
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

import pymupdf
import pytest

from support.foundation_app import COLD_START_TIMEOUT_S, R_WRITEBACK_TIMEOUT_S, sidecar_app
from tavotto.engine import interference, layoutannotate
from tavotto.engine.colorscale import PALETTE_CATALOG_PATH
from test_core_v02_release_candidate import (
    MPL_SCRIPT,
    R_FRAME_PT,
    _archived_previews,
    _canvas_export_request,
    _comparable_svg_pixels,
    _export_files,
    _panel,
    _render,
    _run_ggplot,
    _svg_texts,
    _title,
)
from test_native_ggplot_capture import _rscript_with_capture_packages, _write_native_figure_style

R_PLOT = """
rows <- data.frame(x = rep(c(1, 4, 16), 2), y = c(2, 5, 3, 3, 3.5, 2),
  group = rep(c("A", "B"), each = 3), label = c("First", "second\nline", "third", "fourth", "fifth", "last"),
  angle = c(0, 45, 0, 20, 20, 0), size = c(3, 4, 5, 5, 4, 3))
plot <- ggplot2::ggplot(rows, ggplot2::aes(x, y)) +
  ggplot2::geom_text(ggplot2::aes(label = label, angle = angle, size = size),
    colour = "#55A0A8", show.legend = FALSE) +
  ggplot2::scale_size_identity() + ggplot2::facet_wrap(ggplot2::vars(group))
"""
BOXED_R_PLOT = R_PLOT.replace("geom_text(", "geom_label(").replace(
    'colour = "#55A0A8", show.legend',
    'text.colour = "#55A0A8", border.colour = "#194567", fill = "#F8E3D3", show.legend',
)
GID = "layer.1.panel.2.text.2"
# svglite 2.3.0 起角度带两位小数（37.00），更早写整数
TURNED = re.compile(rb"rotate\(37(\.0+)?\)")
ROUTE = "/api/layouts/Labels"
EDITS = {"text": "Reviewed", "fontsize": 24, "color": "#C83155", "weight": "bold", "rotation": -37}


def _element(result, gid):
    return next(item for item in result["manifest"]["elements"] if item["gid"] == gid)


def _device_text(svg, pigment):
    return [
        ElementTree.tostring(node)
        for node in ElementTree.fromstring(svg).iter("{http://www.w3.org/2000/svg}text")
        if pigment.lower() in node.attrib.get("style", "").lower()
    ]


@pytest.mark.parametrize("program", [R_PLOT, BOXED_R_PLOT], ids=["text", "boxed"])
def test_data_label_style_and_text_cold_mixed_export(tmp_path, program):
    project = tmp_path / "Native text"
    project.mkdir()
    script = project / "labels.R"
    script.write_text(program, encoding="utf-8")
    (project / "mpl_response.py").write_text(MPL_SCRIPT, encoding="utf-8")
    with sidecar_app(project, tmp_path / "hot") as app:
        figure = _run_ggplot(app, script.name, _rscript_with_capture_packages())
        registry = app.call("/api/registry/probe", {"script": "mpl_response.py"}, timeout=120)[1]
        (mpl,) = [item for item in registry["descriptors"] if item["stem"] == "Signal"]
        mpl_asset = mpl["asset_id"]
        mpl_original = _render(app, mpl_asset, [])
        mpl_title = _title(mpl_original, "text")
        mpl_edits = [{"gid": mpl_title["gid"], "prop": "text", "value": "Matplotlib reference"}]
        mpl_w, mpl_h = mpl_original["manifest"]["size_mm"]
        mpl_panel = {
            **_panel("mpl", mpl_asset, 5, mpl_edits, native_width=mpl_w),
            "h": mpl_h,
            "nativeH": mpl_h,
        }
        baseline = _render(app, figure, [])
        picked = _element(baseline, GID)
        assert picked["role"] == "text" and picked["label"] == "fifth"
        props = {field["prop"]: field["value"] for field in picked["editable"]}
        assert props["text"] == "fifth" and props["fontsize"] > 0 and props["rotation"] == 20
        rotated = _render(
            app,
            figure,
            [{"gid": GID, "identity": picked["identity"], "prop": "rotation", "value": -37}],
        )
        assert not rotated["warnings"]
        assert _element(rotated, GID)["bbox"] != picked["bbox"]
        assert any(
            TURNED.search(item) and b"fifth" in item
            for item in _device_text(rotated["svg"], "#55A0A8")
        )
        edits = [
            {"gid": GID, "identity": picked["identity"], "prop": prop, "value": value}
            for prop, value in EDITS.items()
        ]
        changed = _render(app, figure, edits)
        assert changed["warnings"] == []
        live = _element(changed, GID)
        assert live["bbox"][2] > picked["bbox"][2]
        assert live["identity"] == picked["identity"] and live["label"] == "Reviewed"
        assert live["identity"].startswith("r12:")
        before_labels = _device_text(baseline["svg"], "#55A0A8")
        after_labels = _device_text(changed["svg"], "#55A0A8")
        assert len(before_labels) == 7 and after_labels == [
            row for row in before_labels if b">fifth<" not in row
        ]
        (reviewed,) = _device_text(changed["svg"], "#C83155")
        assert b"Reviewed" in reviewed and b"font-weight: bold" in reviewed
        assert TURNED.search(reviewed)
        if program == BOXED_R_PLOT:

            def boxes(svg):
                return [
                    ElementTree.tostring(node)
                    for node in ElementTree.fromstring(svg).iter()
                    if "#194567" in node.attrib.get("style", "").upper()
                    and "#F8E3D3" in node.attrib.get("style", "").upper()
                ]

            previous = boxes(baseline["svg"])
            latest = boxes(changed["svg"])
            assert len(previous) == len(latest) == 6
            assert [
                index
                for index, pair in enumerate(zip(previous, latest, strict=True))
                if pair[0] != pair[1]
            ] == [4]
        assert _render(app, figure, [])["svg"] == baseline["svg"]
        # Redraw on different native positions while retaining the original label identity.
        axis = _element(baseline, "axes_2")
        edits += [
            {"gid": axis["gid"], "identity": axis["identity"], "prop": "xscale", "value": "log"}
        ]
        projected = _render(app, figure, edits)
        assert not projected["warnings"]
        after = _element(projected, GID)
        assert after["identity"] == picked["identity"] and after["label"] == "Reviewed"
        assert _device_text(projected["svg"], "#C83155") != [reviewed]
        w, h = projected["manifest"]["size_mm"]
        panel = {**_panel("r", figure, 10 + mpl_w, edits, native_width=w), "h": h, "nativeH": h}
        doc = {
            "schema": 3,
            "project": {"id": "label-edit", "name": "Labels"},
            "activeCanvasId": "main",
            "canvases": [
                {
                    "id": "main",
                    "name": "Main",
                    "schema": 2,
                    "page": {"w": mpl_w + w + 15, "h": max(h, mpl_h) + 10},
                    "objects": [panel, mpl_panel],
                    "guides": [],
                }
            ],
        }
        assert app.call(ROUTE + "?target=project", doc)[1]["ok"]
        saved = app.call(ROUTE)[1]
        before_close = _archived_previews(app, saved)
        initial_pdf = _export_files(app, _canvas_export_request(saved, "Warm labels"))["pdf"]
    with sidecar_app(project, tmp_path / "cold") as app:
        cold = app.call(ROUTE)[1]
        assert _archived_previews(app, cold) == before_close
        assert cold["canvases"][0]["objects"][0]["overrides"] == edits
        output = _export_files(app, _canvas_export_request(cold, "Cold labels"))
        with pymupdf.open(output["pdf"]) as pdf, pymupdf.open(initial_pdf) as warm:
            assert pdf[0].get_pixmap().samples == warm[0].get_pixmap().samples
            assert "Reviewed" in pdf[0].get_text() and "fifth" not in pdf[0].get_text()
            assert "Matplotlib reference" in pdf[0].get_text()


@pytest.mark.parametrize("program", [R_PLOT, BOXED_R_PLOT], ids=["text", "boxed"])
def test_data_label_source_tracks_the_original_row_if_two_labels_have_the_same_text(
    tmp_path, program
):
    project = tmp_path / "Labels source"
    project.mkdir()
    script = project / "labels.R"
    original = program.replace('"fourth", "fifth"', '"fifth", "fifth"').encode()
    script.write_bytes(original)
    rscript = _rscript_with_capture_packages()

    with sidecar_app(project, tmp_path / "hot") as app:
        figure = _run_ggplot(app, script.name, rscript)
        baseline = _render(app, figure, [])
        label = _element(baseline, GID)
        peer = _element(baseline, "layer.1.panel.2.text.1")
        assert label["label"] == peer["label"] == "fifth"
        axis = _element(baseline, "axes_2")
        edits = [
            {"gid": GID, "identity": label["identity"], "prop": prop, "value": value}
            for prop, value in EDITS.items()
        ] + [{"gid": axis["gid"], "identity": axis["identity"], "prop": "xscale", "value": "log"}]
        hot = _render(app, figure, edits)
        assert _element(hot, peer["gid"])["label"] == "fifth"
        w, h = hot["manifest"]["size_mm"]
        panel = {**_panel("r", figure, 5, edits, native_width=w), "h": h, "nativeH": h}
        doc = {
            "schema": 3,
            "project": {"id": "label-write", "name": "Labels"},
            "activeCanvasId": "main",
            "canvases": [
                {
                    "id": "main",
                    "name": "Main",
                    "schema": 2,
                    "page": {"w": w + 10, "h": h + 10},
                    "objects": [panel],
                    "guides": [],
                }
            ],
        }
        assert app.call(ROUTE + "?target=project", doc)[1]["ok"]
        layout = layoutannotate.open_layout(project, "Labels")
        _, plan = app.call(
            "/api/script-edit/figure-style/preview",
            {
                "layout": layout.name,
                "revision": layout.revision,
                "canvas_id": "main",
                "panel_id": "r",
            },
            timeout=R_WRITEBACK_TIMEOUT_S,
        )
        assert plan["written"] == len(edits) and not plan["skipped"], plan
        assert script.read_bytes() == original
        receipt = app.call(
            "/api/script-edit/figure-style/commit",
            {
                "confirmed": True,
                "token": plan["token"],
            },
            timeout=R_WRITEBACK_TIMEOUT_S,
        )[1]
        assert receipt["ok"]
        assert app.call(ROUTE)[1]["canvases"][0]["objects"][0]["overrides"] == []
        written = script.read_bytes()
        assert b"ggplot_with_data_labels" in written

    fresh = tmp_path / "Clean R source"
    fresh.mkdir()
    (fresh / script.name).write_bytes(written)
    with sidecar_app(fresh, tmp_path / "cold") as app:
        figure = _run_ggplot(app, script.name, rscript)
        cold = _render(app, figure, [])
        assert cold["svg"] == hot["svg"]
        assert _element(cold, GID)["label"] == "Reviewed"
        assert _element(cold, GID)["identity"] == label["identity"]
        peer_svg = [
            node.text
            for node in ElementTree.fromstring(cold["svg"]).iter("{http://www.w3.org/2000/svg}text")
        ]
        assert peer_svg.count("fifth") == 1
        reopened_label = _element(cold, GID)
        changed = _render(
            app,
            figure,
            [
                {
                    "gid": GID,
                    "prop": "text",
                    "value": "Again",
                    "identity": reopened_label["identity"],
                }
            ],
        )
        assert _element(changed, GID)["label"] == "Again"
        (retouched,) = _device_text(changed["svg"], "#C83155")
        assert TURNED.search(retouched)


NEW = "#CB345F"
OLD = "#6C541E"
BAR_GID = "layer.1.panel.2.bars.group.2"


def _bar_rows(svg, color):
    return [
        node.attrib
        for node in ElementTree.fromstring(svg).iter("{http://www.w3.org/2000/svg}rect")
        if f"fill: {color};" in node.get("style", "")
    ]


def _bar_groups(view):
    return {
        node["gid"]: node
        for node in view["manifest"]["elements"]
        if node["role"] == "bar_series" and ".group." in node["gid"]
    }


@pytest.mark.parametrize("sparse_facet", [False, True], ids=["balanced", "one-category-facet"])
def test_edit_and_write_back_one_mapped_bar_category_with_a_shared_colour(tmp_path, sparse_facet):
    rscript = _rscript_with_capture_packages()
    project = tmp_path / "Mapped bar fill"
    project.mkdir()
    script = project / "Bars.R"
    subset = 'd <- subset(d, trial != "Late" | arm == "Target")' if sparse_facet else ""
    removed = 5 if sparse_facet else 0
    script.write_text(
        f"""\
d <- expand.grid(x = 1:5, arm = c("Baseline", "Target"), trial = c("Early", "Late"))
{subset}
d$y <- d$x / 2 + 2 * as.integer(d$arm) + 2 * (d$trial == "Late")
plot <- ggplot2::ggplot(d, ggplot2::aes(x, y, fill = arm)) +
  ggplot2::geom_col(position = "dodge2", colour = "#3A2311", alpha = .7) +
  ggplot2::scale_fill_manual(values = c(Baseline = "{OLD}", Target = "{OLD}")) +
  ggplot2::facet_wrap(ggplot2::vars(trial))
svglite::svglite("standalone.svg", {R_FRAME_PT[0]}/72, {R_FRAME_PT[1]}/72)
print(plot)
grDevices::dev.off()
writeLines(rlang::hash(ggplot2::ggplot_build(plot)$data), "built-data.txt")
""",
        encoding="utf-8",
    )
    route = "/api/layouts/Bars"
    subprocess.run([rscript, "--vanilla", script.name], check=True, cwd=project, timeout=45)
    fingerprint = (project / "built-data.txt").read_bytes()

    def check_and_write(app, asset, before, color):
        all_groups = _bar_groups(before)
        current = all_groups[BAR_GID]
        assert len(all_groups) == (3 if sparse_facet else 4)
        assert current["label"].endswith("Target")
        patches = [
            {"gid": BAR_GID, "identity": current["identity"], "prop": "facecolor", "value": color}
        ]
        hot = _render(app, asset, patches)
        assert not hot["warnings"]
        assert _bar_groups(hot)[BAR_GID]["geometry"] == current["geometry"] or color == "none"
        assert _bar_groups(hot)[BAR_GID]["bbox"] == current["bbox"]
        for peer in all_groups.keys() - {BAR_GID}:
            assert _bar_groups(hot)[peer] == all_groups[peer]
        assert _render(app, asset, [])["svg"] == before["svg"]
        _write_native_figure_style(app, script, route, asset, hot, patches)
        subprocess.run([rscript, "--vanilla", script.name], check=True, cwd=project, timeout=45)
        assert (project / "built-data.txt").read_bytes() == fingerprint
        written = (project / "standalone.svg").read_text(encoding="utf-8")
        for pigment in [NEW, OLD]:
            assert _bar_rows(written, pigment) == _bar_rows(hot["svg"], pigment)
        return hot

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, script.name, rscript)
        warm = _render(app, asset, [])
        changed = check_and_write(app, asset, warm, NEW)
        assert len(_bar_rows(warm["svg"], OLD)) == 22 - removed
        assert len(_bar_rows(changed["svg"], OLD)) == 17 - removed
        assert len(_bar_rows(changed["svg"], NEW)) == 5
        assert all("fill-opacity: 0.70" in r["style"] for r in _bar_rows(changed["svg"], NEW))
    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, script.name, rscript)
        current = _render(app, asset, [])
        assert current["svg"] == changed["svg"]
        values = {f["prop"]: f["value"] for f in _bar_groups(current)[BAR_GID]["editable"]}
        assert values["facecolor"] == NEW
        assert all("fill-opacity: 0.70" in row["style"] for row in _bar_rows(current["svg"], NEW))
        without_fill = check_and_write(app, asset, current, "none")
        assert not _bar_rows(without_fill["svg"], NEW)
        assert len(_bar_rows(without_fill["svg"], OLD)) == 17 - removed


def test_native_bar_member_style_survives_facet_group_edit_and_source_reopen(tmp_path):
    project = tmp_path / "One bar"
    project.mkdir()
    script = project / "Bars.R"
    script.write_text(
        f"""\
d <- expand.grid(x = 1:3, arm = c("Baseline", "Target"), trial = c("Early", "Late"))
d$y <- d$x / 2 + 2 * as.integer(d$arm) + 2 * (d$trial == "Late")
plot <- ggplot2::ggplot(d, ggplot2::aes(x, y, fill = arm)) +
  ggplot2::geom_col(position = "dodge2", colour = "#3A2311", alpha = .7) +
  ggplot2::scale_fill_manual(values = c(Baseline = "{OLD}", Target = "{OLD}")) +
  ggplot2::facet_wrap(ggplot2::vars(trial))
svglite::svglite("standalone.svg", {R_FRAME_PT[0]}/72, {R_FRAME_PT[1]}/72)
print(plot)
grDevices::dev.off()
writeLines(rlang::hash(ggplot2::ggplot_build(plot)$data), "built-data.txt")
""",
        encoding="utf-8",
    )
    rscript = _rscript_with_capture_packages()

    def standalone():
        subprocess.run([rscript, "--vanilla", script.name], check=True, cwd=project, timeout=45)
        return (project / "built-data.txt").read_bytes()

    fingerprint = standalone()
    route = "/api/layouts/Bars"
    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, script.name, rscript)
        original = _render(app, asset, [])
        group = _element(original, BAR_GID)
        members = [
            row
            for row in original["manifest"]["elements"]
            if row["role"] == "bar" and row.get("parent_gid") == BAR_GID
        ]
        assert len(members) == 3 and len({row["identity"] for row in members}) == 3
        bar = members[1]
        style = {"facecolor": NEW, "edgecolor": "#185B84", "linewidth": 2.4, "alpha": 0.4}
        changes = [
            {"gid": bar["gid"], "identity": bar["identity"], "prop": prop, "value": value}
            for prop, value in style.items()
        ]
        changed = _render(app, asset, changes)
        (rect,) = _bar_rows(changed["svg"], NEW)
        assert "fill-opacity: 0.40" in rect["style"] and "#185B84" in rect["style"]
        assert "stroke-width: 2.40" in rect["style"]
        assert len(_bar_rows(changed["svg"], OLD)) == len(_bar_rows(original["svg"], OLD)) - 1
        assert _render(app, asset, [])["svg"] == original["svg"]
        assert _render(app, asset, changes)["svg"] == changed["svg"]
        changes.append(
            {"gid": BAR_GID, "identity": group["identity"], "prop": "facecolor", "value": "#24654A"}
        )
        combined = _render(app, asset, changes)
        assert _bar_rows(combined["svg"], NEW) == [rect]
        assert len(_bar_rows(combined["svg"], "#24654A")) == 2
        _write_native_figure_style(app, script, route, asset, combined, changes)
        assert standalone() == fingerprint

    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, script.name, rscript)
        reopened = _render(app, asset, [])
        assert reopened["svg"] == combined["svg"]
        bar = _element(reopened, bar["gid"])
        hide = {"gid": bar["gid"], "identity": bar["identity"], "prop": "visible", "value": False}
        hidden = _render(app, asset, [hide])
        assert not _bar_rows(hidden["svg"], NEW)
        assert _bar_rows(hidden["svg"], "#24654A") == _bar_rows(reopened["svg"], "#24654A")
        _write_native_figure_style(app, script, route, asset, hidden, [hide])
        assert standalone() == fingerprint

    with sidecar_app(project, tmp_path / "hidden") as app:
        asset = _run_ggplot(app, script.name, rscript)
        reopened = _render(app, asset, [])
        assert reopened["svg"] == hidden["svg"]
        bar = _element(reopened, bar["gid"])
        assert (
            next(field["value"] for field in bar["editable"] if field["prop"] == "visible") is False
        )
        show = {**hide, "identity": bar["identity"], "value": True}
        assert _render(app, asset, [show])["svg"] == combined["svg"]


def test_style_writeback_combines_category_bar_fill_and_one_boxed_label(tmp_path):
    rscript = _rscript_with_capture_packages()
    project = tmp_path / "Combined R styles"
    project.mkdir()
    script = project / "summary.R"
    script.write_text(
        """\
d <- expand.grid(x = 1:4, arm = c("Baseline", "Target"), region = c("A", "B"))
d$height <- d$x + (d$arm == "Target") * 2
lab <- data.frame(x = c(2, 3), y = c(6, 8), region = c("A", "B"), text = c("Keep", "Review"))
plot <- ggplot2::ggplot(d, ggplot2::aes(x, height, fill = arm)) +
  ggplot2::geom_col(position = "dodge2", colour = "#28383A") +
  ggplot2::geom_label(data = lab, ggplot2::aes(x, y, label = text),
                      inherit.aes = FALSE, fill = "#FBEEE2", colour = "#21567A") +
  ggplot2::scale_fill_manual(values = c(Baseline = "#6C541E", Target = "#6C541E")) +
  ggplot2::facet_wrap(ggplot2::vars(region))
""",
        encoding="utf-8",
    )
    route = "/api/layouts/Summary"
    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, script.name, rscript)
        before = _render(app, asset, [])
        baseline = {element["gid"]: element for element in before["manifest"]["elements"]}
        label = next(item for item in baseline.values() if item["label"] == "Review")
        fields = [
            (baseline[BAR_GID], "facecolor", NEW),
            (label, "text", "Updated"),
            (label, "fontsize", 23),
        ]
        patches = [
            {"gid": item["gid"], "identity": item["identity"], "prop": field, "value": value}
            for item, field, value in fields
        ]
        hot = _render(app, asset, patches)
        assert not hot["warnings"] and len(_bar_rows(hot["svg"], NEW)) == 4
        assert ">Updated</text>" in hot["svg"] and ">Keep</text>" in hot["svg"]
        assert _render(app, asset, [])["svg"] == before["svg"]
        _write_native_figure_style(app, script, route, asset, hot, patches)
        assert b"ggplot_with_data_labels" in script.read_bytes()
        assert b"ggplot_edit_bar_fill" in script.read_bytes()
    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, script.name, rscript)
        assert _render(app, asset, [])["svg"] == hot["svg"]


def _end_tips(svg):
    return [
        node.attrib
        for node in ElementTree.fromstring(svg).iter("{http://www.w3.org/2000/svg}polygon")
        if "stroke: none; fill: #" in node.attrib.get("style", "")
    ]


def _tile_paint(svg):
    return [
        node.attrib["style"]
        for node in ElementTree.fromstring(svg).iter("{http://www.w3.org/2000/svg}rect")
        if "stroke-linecap: butt; stroke-linejoin: miter; fill:" in node.attrib.get("style", "")
    ]


def test_binned_guide_layout_writes_r_source_without_changing_the_bins(tmp_path):
    rscript = _rscript_with_capture_packages()
    project = tmp_path / "Binned guide"
    project.mkdir()
    script = project / "measurement.R"
    script.write_text(
        """\
d <- expand.grid(x = 1:4, y = 1:4)
d$mapped <- d$x + d$y
plot <- ggplot2::ggplot(d, ggplot2::aes(x, y, fill = mapped)) + ggplot2::geom_tile() +
  ggplot2::scale_fill_stepsn(colours = c("#002D54", "#E85E36", "#FFDFA1"),
    breaks = c(3, 5, 7), limits = c(2, 8), name = "Binned dose",
    guide = ggplot2::guide_coloursteps(reverse = TRUE))
""",
        encoding="utf-8",
    )
    route = "/api/layouts/Steps"
    with sidecar_app(project, tmp_path / "hot") as app:
        asset = _run_ggplot(app, script.name, rscript)
        original = _render(app, asset, [])
        (guide,) = [item for item in original["manifest"]["elements"] if item["role"] == "colorbar"]
        props = {field["prop"]: field["value"] for field in guide["editable"]}
        assert props["orientation"] == "vertical" and props["extend"] == "neither"
        assert (props["cmap"], props["vmin"], props["vmax"]) == ("custom", 2, 8)
        position = [0.17, 0.21, 0.44, 0.036]
        edits = {"orientation": "horizontal", "extend": "both", "position": position}
        patches = [
            {"gid": guide["gid"], "identity": guide["identity"], "prop": k, "value": v}
            for k, v in edits.items()
        ]
        hot = _render(app, asset, patches)
        assert not hot["warnings"]
        assert len(_tile_paint(original["svg"])) == 16
        assert _tile_paint(hot["svg"]) == _tile_paint(original["svg"])
        before_tips = _end_tips(original["svg"])
        after_tips = _end_tips(hot["svg"])
        assert len(after_tips) == len(before_tips) + 2
        low, high = after_tips[-2:]
        assert "#403651" in low["style"] and "#FECA8E" in high["style"]
        assert float(low["points"].split(",")[0]) > float(high["points"].split(",")[0])
        assert _render(app, asset, [])["svg"] == original["svg"]
        _write_native_figure_style(app, script, route, asset, hot, patches)
        assert b'kind = "GuideColoursteps"' in script.read_bytes()
    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, script.name, rscript)
        recaptured = _render(app, asset, [])
        assert recaptured["svg"] == hot["svg"]
        (current,) = [
            item for item in recaptured["manifest"]["elements"] if item["role"] == "colorbar"
        ]
        fields = {field["prop"]: field["value"] for field in current["editable"]}
        assert fields["orientation"] == "horizontal" and fields["extend"] == "both"
        assert fields["position"] == position
        assert current["bbox"] == pytest.approx([0.17, 0.754, 0.44, 0.036])


def test_binned_palette_maps_same_native_bins_on_plot_guide_and_source(tmp_path):
    project = tmp_path / "Binned palette"
    project.mkdir()
    source = project / "Tile.R"
    rscript = _rscript_with_capture_packages()
    source.write_text(
        f"""\
d <- expand.grid(x = 1:4, y = 1:4)
d$mapped <- d$x + d$y
plot <- ggplot2::ggplot(d, ggplot2::aes(x, y, fill = mapped)) + ggplot2::geom_tile() +
  ggplot2::scale_fill_stepsn(colours = c("#002D54", "#E85E36", "#FFDFA1"), right = TRUE,
    breaks = c(3, 5, 7), limits = c(2, 8), name = "Binned dose",
    guide = ggplot2::guide_coloursteps(reverse = TRUE, even.steps = FALSE))
svglite::svglite("standalone.svg", {R_FRAME_PT[0]}/72, {R_FRAME_PT[1]}/72)
print(plot)
grDevices::dev.off()
built <- ggplot2::ggplot_build(plot)
scale <- built$plot$scales$get_scales("fill")
writeLines(rlang::hash(list(d, built$data[[1]][c("x", "y", "xmin", "xmax", "ymin", "ymax")],
  scale$get_limits(), scale$get_breaks())), "data.txt")
""",
        encoding="utf-8",
    )
    subprocess.run([rscript, "--vanilla", source.name], check=True, cwd=project, timeout=45)
    before_data = (project / "data.txt").read_bytes()
    route = "/api/layouts/Binned_palette"
    packed = json.loads(PALETTE_CATALOG_PATH.read_text())["palettes"]["plasma"]
    size = len(packed) // 6
    breaks = [0, 1 / 6, 1 / 2, 5 / 6, 1]
    indices = [int(size * (lower + upper) / 2) for lower, upper in zip(breaks, breaks[1:])]
    expected = ["#" + packed[6 * i : 6 * (i + 1)].upper() for i in indices]

    def colors(svg):
        return Counter(
            re.search(r"fill: (#[0-9A-Fa-f]{6})", style)[1].upper() for style in _tile_paint(svg)
        )

    def controls(view):
        guide = next(e for e in view["manifest"]["elements"] if e["role"] == "colorbar")
        return guide, {f["prop"]: f for f in guide["editable"]}

    with sidecar_app(project, tmp_path / "hot") as app:
        asset = _run_ggplot(app, source.name, rscript)
        initial = _render(app, asset, [])
        guide, props = controls(initial)
        assert props["cmap"]["cmap_current"]["boundaries"] == pytest.approx(breaks)
        assert (props["vmin"]["value"], props["vmax"]["value"]) == (2, 8)
        assert len(colors(initial["svg"])) == 4
        patch = [
            {"gid": guide["gid"], "identity": guide["identity"], "prop": prop, "value": value}
            for prop, value in {
                "cmap": "plasma",
                "orientation": "horizontal",
                "extend": "both",
            }.items()
        ]
        hot = _render(app, asset, patch)
        assert not hot["warnings"]
        _, changed = controls(hot)
        assert changed["cmap"]["value"] == "plasma"
        assert changed["cmap"]["cmap_current"]["boundaries"] == pytest.approx(breaks)
        assert [pigment.upper() for pigment in changed["cmap"]["cmap_current"]["stops"]] == expected
        assert [
            pigment.upper() for pigment in changed["extend"]["cmap_current"]["stops"]
        ] == expected
        assert colors(hot["svg"]) == Counter(dict(zip(expected, (3, 7, 5, 1), strict=True)))
        minimum, maximum = _end_tips(hot["svg"])[-2:]
        assert expected[0] in minimum["style"].upper() and expected[-1] in maximum["style"].upper()
        assert _render(app, asset, [])["svg"] == initial["svg"]
        _write_native_figure_style(app, source, route, asset, hot, patch)

    subprocess.run([rscript, "--vanilla", source.name], check=True, cwd=project, timeout=45)
    assert (project / "data.txt").read_bytes() == before_data
    fresh = (project / "standalone.svg").read_text()
    assert colors(fresh) == colors(hot["svg"])
    actual_min, actual_max = _end_tips(fresh)[-2:]
    assert actual_min == minimum and actual_max == maximum
    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, source.name, rscript)
        assert _render(app, asset, [])["svg"] == hot["svg"]


@pytest.mark.parametrize("mapping", ["fixed", "category"])
def test_native_r_errorbar_visibility_roundtrips(tmp_path, mapping):
    project = tmp_path / "Intervals"
    project.mkdir()
    source = project / "errorbars.R"
    rscript = _rscript_with_capture_packages()
    pigment = "#534981"
    colour = 'colour = "#534981"' if mapping == "fixed" else "ggplot2::aes(colour = arm)"
    guide = (
        ""
        if mapping == "fixed"
        else ('+ ggplot2::scale_colour_manual(values = c(Control = "#534981", Target = "#534981"))')
    )
    original = f"""\
d <- expand.grid(x = c(1, 2, 3), arm = c("Control", "Target"), trial = c("Early", "Late"))
d$x <- d$x + .16 * (d$arm == "Target")
d$height <- d$x + 2 * (d$arm == "Target")
plot <- ggplot2::ggplot(d, ggplot2::aes(x, height, ymin = height - .3, ymax = height + .7)) +
  ggplot2::geom_errorbar({colour}, linewidth = .55, width = .12, alpha = .8) +
  ggplot2::facet_wrap(ggplot2::vars(trial)) {guide}
svglite::svglite("reference.svg", {R_FRAME_PT[0]}/72, {R_FRAME_PT[1]}/72)
print(plot)
grDevices::dev.off()
writeLines(rlang::hash(ggplot2::ggplot_build(plot)$data), "data.txt")
"""
    source.write_text(original, encoding="utf-8")
    subprocess.run([rscript, "--vanilla", source.name], check=True, cwd=project, timeout=45)
    original_data = (project / "data.txt").read_bytes()
    route = "/api/layouts/Intervals"
    gid = "layer.1.panel.2.errorbar" + (".group.2" if mapping == "category" else "")

    def target(result):
        return next(e for e in result["manifest"]["elements"] if e["gid"] == gid)

    def values(result):
        return {f["prop"]: f["value"] for f in target(result)["editable"]}

    def marks(output, tag):
        return [
            node.attrib
            for node in ElementTree.fromstring(output).iter("{http://www.w3.org/2000/svg}" + tag)
            if pigment in node.get("style", "").upper()
        ]

    def edit(app, fig, before, changes):
        patches = [
            {"gid": gid, "identity": target(before)["identity"], "prop": prop, "value": value}
            for prop, value in changes.items()
        ]
        hot = _render(app, fig, patches)
        assert not hot["warnings"]
        assert _render(app, fig, [])["svg"] == before["svg"]
        _write_native_figure_style(app, source, route, fig, hot, patches)
        subprocess.run([rscript, "--vanilla", source.name], check=True, cwd=project, timeout=45)
        assert (project / "data.txt").read_bytes() == original_data
        reference = (project / "reference.svg").read_text()
        for tag in ("line", "polyline"):
            assert marks(hot["svg"], tag) == marks(reference, tag)
        return hot

    with sidecar_app(project, tmp_path / "warm") as app:
        fig = _run_ggplot(app, source.name, rscript)
        before = _render(app, fig, [])
        assert values(before)["visible"] is True
        assert len(marks(before["svg"], "polyline")) == 36
        hidden = edit(app, fig, before, {"visible": False, "capsize": 0, "alpha": 0.42})
        assert values(hidden)["alpha"] == 0.42
        assert values(hidden)["visible"] is False
        assert target(hidden)["geometry"]["stroke"] is False
        assert len(marks(hidden["svg"], "polyline")) == (18 if mapping == "fixed" else 27)
        assert marks(hidden["svg"], "line") == marks(before["svg"], "line")

    with sidecar_app(project, tmp_path / "cold") as app:
        fig = _run_ggplot(app, source.name, rscript)
        cold = _render(app, fig, [])
        assert cold["svg"] == hidden["svg"]
        assert values(cold)["visible"] is False and values(cold)["capsize"] == 0
        shown = edit(app, fig, cold, {"visible": True})
        assert values(shown)["visible"] is True and values(shown)["capsize"] == 0
        assert target(shown)["geometry"]["stroke"] is True
        selected = [
            row for row in marks(shown["svg"], "polyline") if "stroke-opacity: 0.42" in row["style"]
        ]
        assert len(selected) == (6 if mapping == "fixed" else 3)
        assert marks(shown["svg"], "line") == marks(before["svg"], "line")


@pytest.mark.parametrize("even", [True, False], ids=["equal-width", "unequal-width"])
def test_binned_colourbar_tick_format_uses_the_numeric_bin_edges(tmp_path, even):
    project = tmp_path / "Binned tick format"
    project.mkdir()
    rscript = _rscript_with_capture_packages()
    script = project / "dose.R"
    script.write_text(
        f"""\
d <- expand.grid(x = 1:4, y = 1:4)
d$dose <- d$x + d$y
plot <- ggplot2::ggplot(d, ggplot2::aes(x, y, fill = dose)) + ggplot2::geom_tile() +
  ggplot2::scale_fill_steps(breaks = c(3, 5, 7), limits = c(2, 8), name = "Dose",
    guide = ggplot2::guide_coloursteps(reverse = TRUE, even.steps = {str(even).upper()},
      show.limits = TRUE)) + ggplot2::theme(legend.text = ggplot2::element_text(colour = "#A93411"))
""",
        encoding="utf-8",
    )

    def labels(svg):
        return [
            node.text
            for node in ElementTree.fromstring(svg).iter("{http://www.w3.org/2000/svg}text")
            if "#A93411" in node.get("style", "")
        ]

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, script.name, rscript)
        original = _render(app, asset, [])
        (bar,) = [e for e in original["manifest"]["elements"] if e["role"] == "colorbar"]
        ticks = _element(original, bar["gid"] + ".ticks")
        assert "format" in {field["prop"] for field in ticks["editable"]}
        assert labels(original["svg"]) == ["2", "3", "5", "7", "8"]
        palette = {
            "gid": bar["gid"],
            "identity": bar["identity"],
            "prop": "cmap",
            "value": "plasma",
        }
        number_format = {
            "gid": ticks["gid"],
            "identity": ticks["identity"],
            "prop": "format",
            "value": "%.1f",
        }
        changed = _render(app, asset, [palette, number_format])
        assert changed["warnings"] == []
        assert labels(changed["svg"]) == ["2.0", "3.0", "5.0", "7.0", "8.0"]
        assert _tile_paint(changed["svg"]) == _tile_paint(_render(app, asset, [palette])["svg"])
        assert _render(app, asset, [])["svg"] == original["svg"]
        _render(app, asset, [palette, number_format])
        w, h = changed["manifest"]["size_mm"]
        panel = {
            **_panel("r", asset, 5, [palette, number_format], native_width=w),
            "h": h,
            "nativeH": h,
        }
        route = "/api/layouts/Binned_tick_format"
        doc = {
            "schema": 3,
            "project": {"id": "binned-tick-format", "name": "Binned tick format"},
            "activeCanvasId": "main",
            "canvases": [
                {
                    "id": "main",
                    "name": "Main",
                    "page": {"w": w + 10, "h": h + 10},
                    "objects": [panel],
                    "guides": [],
                }
            ],
        }
        assert app.call(route + "?target=project", doc)[1]["ok"]
    with sidecar_app(project, tmp_path / "cold") as app:
        saved = app.call(route)[1]
        assert _archived_previews(app, saved)["r"] == changed["svg"]
        files = _export_files(app, _canvas_export_request(saved, "Binned ticks"))
        with pymupdf.open(files["pdf"]) as pdf:
            assert "7.0" in pdf[0].get_text()
        assert files["png"].read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


def test_binned_colourbar_range_keeps_original_cut_points_available_after_writeback(tmp_path):
    project = tmp_path / "Binned bounds"
    project.mkdir()
    source = project / "bounds.R"
    rscript = _rscript_with_capture_packages()
    source.write_text(
        f"""\
d <- expand.grid(x = 1:4, y = 1:4)
d$mapped <- d$x + d$y
plot <- ggplot2::ggplot(d, ggplot2::aes(x, y, fill = mapped)) + ggplot2::geom_tile() +
  ggplot2::scale_fill_steps(breaks = c(3, 5, 7), limits = c(2, 8), right = TRUE,
    name = "Dose", guide = ggplot2::guide_coloursteps(even.steps = FALSE, reverse = TRUE))
svglite::svglite("reference.svg", {R_FRAME_PT[0]}/72, {R_FRAME_PT[1]}/72)
print(plot)
grDevices::dev.off()
""",
        encoding="utf-8",
    )

    def props(view):
        (bar,) = [e for e in view["manifest"]["elements"] if e["role"] == "colorbar"]
        return bar, {field["prop"]: field for field in bar["editable"]}

    def change(app, asset, before, changes):
        target, _ = props(before)
        patches = [
            {"gid": target["gid"], "identity": target["identity"], "prop": prop, "value": value}
            for prop, value in changes.items()
        ]
        changed = _render(app, asset, patches)
        assert changed["warnings"] == []
        return changed, patches

    def pigments(svg):
        return Counter(
            re.search(r"fill: (#[0-9A-Fa-f]{6})", style)[1].upper() for style in _tile_paint(svg)
        )

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, source.name, rscript)
        initial = _render(app, asset, [])
        cropped, _ = change(app, asset, initial, {"vmin": 2.5, "vmax": 6.5})
        _, ranges = props(cropped)
        preview = ranges["cmap"]["cmap_current"]
        assert preview["boundaries"] == pytest.approx([0, 1 / 8, 5 / 8, 1])
        assert pigments(cropped["svg"]) == Counter(
            dict(zip((colour.upper() for colour in preview["stops"]), (3, 7, 6), strict=True))
        )
        assert _render(app, asset, [])["svg"] == initial["svg"]
        narrow, patches = change(
            app, asset, initial, {"vmin": 3.2, "vmax": 4.8, "cmap": "plasma", "extend": "both"}
        )
        _, fields = props(narrow)
        assert fields["cmap"]["cmap_current"]["boundaries"] == [0, 1]
        (single,) = fields["cmap"]["cmap_current"]["stops"]
        assert single[7:].upper() in {"", "FF"}
        opaque = single[:7].upper()
        assert pigments(narrow["svg"]) == Counter({opaque: 16})
        minimum, maximum = _end_tips(narrow["svg"])[-2:]
        assert minimum["points"] != maximum["points"]
        assert opaque in minimum["style"].upper() and opaque in maximum["style"].upper()
        _write_native_figure_style(
            app, source, "/api/layouts/Binned_bounds", asset, narrow, patches
        )
    subprocess.run([rscript, "--vanilla", source.name], check=True, cwd=project, timeout=45)
    reference = (project / "reference.svg").read_text(encoding="utf-8")
    assert _tile_paint(reference) == _tile_paint(narrow["svg"])
    assert _end_tips(reference)[-2:] == [minimum, maximum]
    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, source.name, rscript)
        reopened = _render(app, asset, [])
        assert reopened["svg"] == narrow["svg"]
        broad, _ = change(app, asset, reopened, {"vmin": 2.5, "vmax": 7.5})
        _, fields = props(broad)
        assert fields["cmap"]["cmap_current"]["boundaries"] == pytest.approx([0, 0.1, 0.5, 0.9, 1])
        assert sum(pigments(broad["svg"]).values()) == 16


@pytest.mark.parametrize(
    ("mapping", "horizontal", "point_range"),
    [
        ("fixed", False, False),
        ("category", True, False),
        ("fixed", False, True),
        ("category", True, True),
    ],
    ids=["fixed-y", "category-x", "pointrange-fixed-y", "pointrange-category-x"],
)
def test_native_r_linerange_edits_keep_endpoints_and_source(
    tmp_path, mapping, horizontal, point_range
):
    project = tmp_path / "Line ranges"
    project.mkdir()
    source = project / "ranges.R"
    rscript = _rscript_with_capture_packages()
    position = (
        "y = station, xmin = height - .3, xmax = height + .7"
        if horizontal
        else "x = station, ymin = height - .3, ymax = height + .7"
    )
    colour = 'colour = "#534981"' if mapping == "fixed" else "ggplot2::aes(colour = arm)"
    guide = (
        ""
        if mapping == "fixed"
        else '+ ggplot2::scale_colour_manual(values = c(Control = "#534981", Target = "#534981"))'
    )
    geom = "pointrange" if point_range else "linerange"
    if point_range:
        position += ", x = height" if horizontal else ", y = height"
    original = f"""\
d <- expand.grid(station = c(1, 2, 3), arm = c("Control", "Target"), trial = c("Early", "Late"))
d$station <- d$station + .16 * (d$arm == "Target")
d$height <- d$station + 2 * (d$arm == "Target")
plot <- ggplot2::ggplot(d, ggplot2::aes({position})) +
  ggplot2::geom_{geom}({colour}, linewidth = .55, alpha = .8) +
  ggplot2::facet_wrap(ggplot2::vars(trial)) {guide}
svglite::svglite("reference.svg", {R_FRAME_PT[0]}/72, {R_FRAME_PT[1]}/72)
print(plot)
grDevices::dev.off()
writeLines(rlang::hash(ggplot2::ggplot_build(plot)$data), "data.txt")
"""
    source.write_text(original, encoding="utf-8")
    subprocess.run([rscript, "--vanilla", source.name], check=True, cwd=project, timeout=45)
    original_data = (project / "data.txt").read_bytes()
    route = "/api/layouts/Intervals"
    gid = "layer.1.panel.2.errorbar" + (".group.2" if mapping == "category" else "")

    def values(result):
        return {field["prop"]: field["value"] for field in _element(result, gid)["editable"]}

    def marks(svg, pigment):
        return [
            node.attrib
            for node in ElementTree.fromstring(svg).iter("{http://www.w3.org/2000/svg}line")
            if pigment in node.get("style", "").upper()
        ]

    def endpoints(lines):
        return [tuple(line[key] for key in ("x1", "y1", "x2", "y2")) for line in lines]

    def centers(svg):
        return [
            node.attrib
            for node in ElementTree.fromstring(svg).iter("{http://www.w3.org/2000/svg}circle")
            if "#534981" in node.get("style", "").upper()
        ]

    def write(app, fig, baseline, changes):
        patches = [
            {
                "gid": gid,
                "identity": _element(baseline, gid)["identity"],
                "prop": prop,
                "value": value,
            }
            for prop, value in changes.items()
        ]
        hot = _render(app, fig, patches)
        assert not hot["warnings"]
        assert (
            _element(hot, gid)["geometry"]["paths"] == _element(baseline, gid)["geometry"]["paths"]
        )
        assert _render(app, fig, [])["svg"] == baseline["svg"]
        if point_range:
            assert len(centers(baseline["svg"])) >= 12
            assert centers(hot["svg"]) == centers(baseline["svg"])
        _write_native_figure_style(app, source, route, fig, hot, patches)
        subprocess.run([rscript, "--vanilla", source.name], check=True, cwd=project, timeout=45)
        assert (project / "data.txt").read_bytes() == original_data
        raw_source_svg = (project / "reference.svg").read_text(encoding="utf-8")
        for pigment in ("#534981", "#AC365B"):
            assert marks(hot["svg"], pigment) == marks(raw_source_svg, pigment)
        return hot

    with sidecar_app(project, tmp_path / "warm") as app:
        fig = _run_ggplot(app, source.name, rscript)
        baseline = _render(app, fig, [])
        assert set(values(baseline)) >= {"color", "linewidth", "alpha", "visible"}
        assert "capsize" not in values(baseline)
        before = marks(baseline["svg"], "#534981")
        selected_count = 6 if mapping == "fixed" else 3
        assert len(before) == 12 + (2 if mapping == "category" else 0)
        styled = write(app, fig, baseline, {"color": "#AC365B", "linewidth": 1.4, "alpha": 0.45})
        changed = marks(styled["svg"], "#AC365B")
        assert len(changed) == selected_count
        assert len(marks(styled["svg"], "#534981")) == len(before) - selected_count
        assert Counter(endpoints(changed + marks(styled["svg"], "#534981"))) == Counter(
            endpoints(before)
        )

    with sidecar_app(project, tmp_path / "cold") as app:
        fig = _run_ggplot(app, source.name, rscript)
        current = _render(app, fig, [])
        assert current["svg"] == styled["svg"]
        hidden = write(app, fig, current, {"visible": False})
        assert _element(hidden, gid)["geometry"]["stroke"] is False
        assert not marks(hidden["svg"], "#AC365B")
        assert marks(hidden["svg"], "#534981") == marks(current["svg"], "#534981")

    with sidecar_app(project, tmp_path / "restored") as app:
        fig = _run_ggplot(app, source.name, rscript)
        cold = _render(app, fig, [])
        assert cold["svg"] == hidden["svg"]
        assert values(cold)["visible"] is False
        restored = write(app, fig, cold, {"visible": True})
        assert restored["svg"] == styled["svg"]


@pytest.mark.parametrize("locked", [False, True], ids=["automatic", "fixed"])
def test_native_subplot_position_tracks_pixels_through_cold_export(tmp_path, locked):
    project = tmp_path / "Native plotting area"
    project.mkdir()
    script = project / "position.R"
    coord = " + ggplot2::coord_cartesian(ratio = 1)" if locked else ""
    script.write_text(
        f"""\
d <- data.frame(x = c(1, 2, 5), y = c(1, 2, 5))
plot <- ggplot2::ggplot(d, ggplot2::aes(x,y)) +
  ggplot2::geom_line(colour="#104D7E", linewidth=.8) + ggplot2::geom_point(size=3) +
  ggplot2::labs(x="Native X", y="Native Y", title="R subplot") +
  ggplot2::theme(plot.background=ggplot2::element_rect(fill="#F7EEE9",colour=NA)){coord}
""",
        encoding="utf-8",
    )
    (project / "mpl_response.py").write_text(MPL_SCRIPT, encoding="utf-8")
    route = "/api/layouts/Native%20plot"
    requested = [0.18, 0.24, 0.50, 0.46]
    rscript = _rscript_with_capture_packages()

    def paper(svg):
        (rect,) = [
            node
            for node in ElementTree.fromstring(svg).iter("{http://www.w3.org/2000/svg}rect")
            if "#F7EEE9" in node.get("style", "").upper()
        ]
        return [float(rect.get(k, 0)) for k in ("x", "y", "width", "height")]

    with sidecar_app(project, tmp_path / "warm") as app:
        fig = _run_ggplot(app, script.name, rscript)
        before = _render(app, fig, [])
        axes = _element(before, "axes_0")
        assert axes["resizable"] is True
        original_paper = paper(before["svg"])
        if locked:
            assert original_paper[2] < R_FRAME_PT[0]
        else:
            assert original_paper == pytest.approx([0, 0, *R_FRAME_PT], abs=1e-8)
        edit = {
            "gid": "axes_0",
            "identity": axes["identity"],
            "prop": "position",
            "value": requested,
        }
        modified = _render(app, fig, [edit])
        assert not modified["warnings"]
        moved = _element(modified, "axes_0")
        assert moved["identity"] == axes["identity"]
        x, y, width, height = requested
        expected = [x, 1 - y - height, width, height]
        if locked:
            compare = height * R_FRAME_PT[1] / R_FRAME_PT[0]
            expected = [x + (width - compare) / 2, 1 - y - height, compare, height]
        assert moved["bbox"] == pytest.approx(expected)
        current = next(field for field in moved["editable"] if field["prop"] == "position")
        assert current["value"] == requested and current["value_original"] != requested
        assert paper(modified["svg"]) == pytest.approx(original_paper, abs=1e-8)
        drawn = _element(modified, "layer.1.line")["geometry"]
        assert drawn["clip"] == pytest.approx(expected)
        dots = _element(modified, "layer.2.scatter")["geometry"]
        circles = list(
            ElementTree.fromstring(modified["svg"]).iter("{http://www.w3.org/2000/svg}circle")
        )
        assert dots["clip"] == pytest.approx(expected)
        assert dots["paint_order"] > drawn["paint_order"]
        assert len(dots["paths"]) == len(circles) == 3
        for path, circle in zip(dots["paths"], circles, strict=True):
            assert path["closed"]
            x, y = zip(*path["points"], strict=True)
            # Independent SVG paint positions are in physical points.
            assert (min(x) + max(x)) / 2 == pytest.approx(
                float(circle.get("cx")) / R_FRAME_PT[0], abs=0.0002
            )
            assert (min(y) + max(y)) / 2 == pytest.approx(
                float(circle.get("cy")) / R_FRAME_PT[1], abs=0.0002
            )
        assert drawn != _element(before, "layer.1.line")["geometry"]
        assert _render(app, fig, [])["svg"] == before["svg"]
        assert _render(app, fig, [edit])["svg"] == modified["svg"]

        assets = app.call(
            "/api/registry/probe", {"script": "mpl_response.py"}, timeout=COLD_START_TIMEOUT_S
        )[1]
        (mpl,) = [entry["asset_id"] for entry in assets["descriptors"] if entry["stem"] == "Signal"]
        neighbor = _render(app, mpl, [])
        mpl_w, mpl_h = neighbor["manifest"]["size_mm"]
        mpl_edit = [
            {"gid": _title(neighbor, "text")["gid"], "prop": "text", "value": "Matplotlib neighbor"}
        ]
        w, h = modified["manifest"]["size_mm"]
        panels = [
            {**_panel("r", fig, 5, [edit], native_width=w), "h": h, "nativeH": h},
            {
                **_panel("m", mpl, 10 + w, mpl_edit, native_width=mpl_w),
                "h": mpl_h,
                "nativeH": mpl_h,
            },
        ]
        doc = {
            "schema": 3,
            "project": {"id": "native-subplot", "name": "Native plot"},
            "activeCanvasId": "main",
            "canvases": [
                {
                    "id": "main",
                    "name": "Main",
                    "schema": 2,
                    "page": {"w": w + mpl_w + 15, "h": max(h, mpl_h) + 10},
                    "objects": panels,
                    "guides": [],
                }
            ],
        }
        if not locked:
            title = _element(modified, "axis.x.bottom.title")
            edits = [
                edit,
                {
                    "gid": title["gid"],
                    "identity": title["identity"],
                    "prop": "color",
                    "value": "#8C215A",
                },
            ]
            styled = _render(app, fig, edits)
            assert "#8C215A" in styled["svg"].upper()
            panels[0]["overrides"] = edits
        assert app.call(route + "?target=project", doc)[1]["ok"]
        if not locked:
            revision = layoutannotate.open_layout(project, "Native_plot")
            original = script.read_bytes()
            _, preview = app.call(
                "/api/script-edit/figure-style/preview",
                {
                    "layout": revision.name,
                    "revision": revision.revision,
                    "canvas_id": "main",
                    "panel_id": "r",
                },
                timeout=R_WRITEBACK_TIMEOUT_S,
            )
            assert preview["written"] == 1
            assert preview["skipped"] == [
                {"gid": "axes_0", "prop": "position", "reason": "unsupported"}
            ]
            assert script.read_bytes() == original
            _, receipt = app.call(
                "/api/script-edit/figure-style/commit",
                {"token": preview["token"], "confirmed": True},
                timeout=R_WRITEBACK_TIMEOUT_S,
            )
            assert receipt["ok"] and script.read_bytes() != original
        saved = app.call(route)[1]
        archived = _archived_previews(app, saved)
        first = _export_files(app, _canvas_export_request(saved, "Warm plotting area"))

    with sidecar_app(project, tmp_path / "cold") as app:
        reopened = app.call(route)[1]
        assert _archived_previews(app, reopened) == archived
        assert reopened["canvases"][0]["objects"][0]["overrides"] == [edit]
        cold = _export_files(app, _canvas_export_request(reopened, "Cold plotting area"))
        with pymupdf.open(first["pdf"]) as original, pymupdf.open(cold["pdf"]) as repeated:
            assert repeated[0].get_pixmap().samples == original[0].get_pixmap().samples
            assert (
                "R subplot" in repeated[0].get_text()
                and "Matplotlib neighbor" in repeated[0].get_text()
            )


def test_native_subplot_layout_keeps_the_dragged_legend_in_place(tmp_path):
    project = tmp_path / "Native subplot and legend"
    project.mkdir()
    script = project / "layout.R"
    script.write_text(
        """
d <- data.frame(x=c(1,2,5,1,2,5), y=c(1,2,5,1.4,3.2,4.8),
                series=rep(c("North","South"),each=3))
plot <- ggplot2::ggplot(d, ggplot2::aes(x,y,colour=series)) +
  ggplot2::geom_line() + ggplot2::geom_point()
""",
        encoding="utf-8",
    )
    rscript = _rscript_with_capture_packages()
    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, script.name, rscript)
        initial = _render(app, asset, [])
        old = _element(initial, "legend.right")
        anchor = [0.70, 0.69]
        move_legend = {
            "gid": old["gid"],
            "identity": old["identity"],
            "prop": "loc_frac",
            "value": anchor,
        }
        pinned = _render(app, asset, [move_legend])
        legend = _element(pinned, old["gid"])
        assert legend["anchor"] == pytest.approx(anchor)
        assert legend["bbox"] != old["bbox"]
        axis = _element(initial, "axes_0")
        position = {
            "gid": axis["gid"],
            "identity": axis["identity"],
            "prop": "position",
            "value": [0.16, 0.25, 0.56, 0.46],
        }
        scale = {"gid": axis["gid"], "identity": axis["identity"], "prop": "xscale", "value": "log"}
        edited = _render(app, asset, [move_legend, position, scale])
        assert not edited["warnings"]
        assert _element(edited, old["gid"])["bbox"] == pytest.approx(legend["bbox"])
        assert _element(edited, axis["gid"])["bbox"] == pytest.approx([0.16, 0.29, 0.56, 0.46])
        assert _render(app, asset, [move_legend])["svg"] == pinned["svg"]


@pytest.mark.parametrize("kind", ["gradient", "steps"])
def test_native_colourbar_position_preserves_plot_and_sibling(tmp_path, kind):
    project = tmp_path / "Separate native guides"
    project.mkdir()
    script = project / "colourbars.R"
    guide_kind = "bar" if kind == "gradient" else "steps"
    script.write_text(
        f"""\
d <- expand.grid(x = 1:4, y = 1:4)
d$dose <- d$x * d$y
d$signal <- d$x ^ 2 - d$y
plot <- ggplot2::ggplot(d, ggplot2::aes(x, y)) +
  ggplot2::geom_tile(ggplot2::aes(fill = dose)) +
  ggplot2::geom_point(ggplot2::aes(colour = signal)) +
  ggplot2::scale_fill_{kind}(name = "Dose", guide = ggplot2::guide_colour{guide_kind}(order = 2, reverse = TRUE)) +
  ggplot2::scale_colour_gradient(name = "Signal", guide = ggplot2::guide_colourbar(order = 1))
""",
        encoding="utf-8",
    )
    (project / "mpl_response.py").write_text(MPL_SCRIPT, encoding="utf-8")
    ns = "{http://www.w3.org/2000/svg}"

    def guide(svg, gid):
        return next(
            node for node in ElementTree.fromstring(svg).iter(ns + "g") if node.get("id") == gid
        )

    rscript = _rscript_with_capture_packages()
    route = "/api/layouts/Colourbar_position"
    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, script.name, rscript)
        original = _render(app, asset, [])
        bars = {
            el["label"]: el for el in original["manifest"]["elements"] if el["role"] == "colorbar"
        }
        selected, sibling = bars["Dose"], bars["Signal"]
        gid = selected["gid"]
        assert (
            selected["resizable"] is True and _element(original, gid + ".ticks")["drag_host"] == gid
        )
        layout = [
            {"gid": gid, "identity": selected["identity"], "prop": prop, "value": value}
            for prop, value in {"orientation": "horizontal", "extend": "both"}.items()
        ]
        before = _render(app, asset, layout)
        rect = [0.19, 0.40, 0.45, 0.045]
        position = {"gid": gid, "identity": selected["identity"], "prop": "position", "value": rect}
        patches = [*layout, position]
        after = _render(app, asset, patches)
        assert not after["warnings"]
        assert _element(after, gid)["bbox"] == pytest.approx([0.19, 0.555, 0.45, 0.045])
        field = next(f for f in _element(after, gid)["editable"] if f["prop"] == "position")
        source = next(f for f in selected["editable"] if f["prop"] == "position")
        assert field["value"] == rect and field["value_original"] == source["value"]
        for unchanged in ("axes_0", "layer.2.scatter", sibling["gid"]):
            assert _element(after, unchanged)["bbox"] == _element(before, unchanged)["bbox"]
        assert ElementTree.tostring(guide(after["svg"], sibling["gid"])) == ElementTree.tostring(
            guide(before["svg"], sibling["gid"])
        )
        assert _tile_paint(before["svg"]) == _tile_paint(after["svg"])
        selected_paint = guide(after["svg"], gid)
        assert "Dose" in [text.text for text in selected_paint.iter(ns + "text")]
        tips = [
            point.split(",")
            for node in selected_paint.iter(ns + "polygon")
            for point in node.get("points", "").split()
            if "stroke: none" in node.get("style", "")
        ]
        xmin, xmax = 0.19 * R_FRAME_PT[0], 0.64 * R_FRAME_PT[0]
        assert len(tips) == 6
        assert min(float(point[0]) for point in tips) == pytest.approx(xmin, abs=0.012)
        assert max(float(point[0]) for point in tips) == pytest.approx(xmax, abs=0.012)
        assert _render(app, asset, layout)["svg"] == before["svg"]
        assert _render(app, asset, patches)["svg"] == after["svg"]
        if kind == "steps":
            return

        assets = app.call("/api/registry/probe", {"script": "mpl_response.py"}, timeout=120)[1]
        (mpl,) = [entry["asset_id"] for entry in assets["descriptors"] if entry["stem"] == "Signal"]
        neighbor = _render(app, mpl, [])
        mpl_w, mpl_h = neighbor["manifest"]["size_mm"]
        mpl_edit = [
            {
                "gid": _title(neighbor, "text")["gid"],
                "prop": "text",
                "value": "Matplotlib reference",
            }
        ]
        w, h = after["manifest"]["size_mm"]
        doc = {
            "schema": 3,
            "project": {"id": "colourbar-position", "name": "Colourbar position"},
            "activeCanvasId": "main",
            "canvases": [
                {
                    "id": "main",
                    "name": "Main",
                    "schema": 2,
                    "page": {"w": w + mpl_w + 15, "h": max(h, mpl_h) + 10},
                    "objects": [
                        {**_panel("r", asset, 5, patches, native_width=w), "h": h, "nativeH": h},
                        {
                            **_panel("m", mpl, 10 + w, mpl_edit, native_width=mpl_w),
                            "h": mpl_h,
                            "nativeH": mpl_h,
                        },
                    ],
                    "guides": [],
                }
            ],
        }
        assert app.call(route + "?target=project", doc)[1]["ok"]
        saved = app.call(route)[1]
        first = _export_files(app, _canvas_export_request(saved, "Warm separate guides"))
        warm_svg = _comparable_svg_pixels(app, saved, first, r_panel=0)
        assert {"Dose", "Signal", "Matplotlib reference"} <= _svg_texts(first)
        archived = _archived_previews(app, saved)

    with sidecar_app(project, tmp_path / "cold") as app:
        saved = app.call(route)[1]
        assert saved["canvases"][0]["objects"][0]["overrides"] == patches
        assert _archived_previews(app, saved) == archived
        cold = _export_files(app, _canvas_export_request(saved, "Cold separate guides"))
        with pymupdf.open(first["pdf"]) as warm, pymupdf.open(cold["pdf"]) as reopened:
            assert "Dose" in reopened[0].get_text() and "Signal" in reopened[0].get_text()
            assert warm[0].get_pixmap().samples == reopened[0].get_pixmap().samples
        assert _comparable_svg_pixels(app, saved, cold, r_panel=0) == warm_svg
        cold_texts = _svg_texts(cold)
        assert {"Dose", "Signal"} <= cold_texts and "Matplotlib reference" not in cold_texts
        assert cold["png"].read_bytes() == first["png"].read_bytes()


@pytest.mark.parametrize("horizontal", [False, True], ids=["vertical", "horizontal"])
def test_native_linerange_axis_projects_both_interval_endpoints(tmp_path, horizontal):
    project = tmp_path / "Native interval scale"
    project.mkdir()
    script = project / "intervals.R"
    mapping = (
        "y = level, xmin = low, xmax = high" if horizontal else "x = level, ymin = low, ymax = high"
    )
    script.write_text(
        f"""\
d <- data.frame(level = c(2, 3, 4), low = c(2, 5, 20), high = c(40, 70, 95))
plot <- ggplot2::ggplot(d, ggplot2::aes({mapping})) +
  ggplot2::geom_linerange(colour = "#22558C", linewidth = .8)
""",
        encoding="utf-8",
    )
    rscript = _rscript_with_capture_packages()
    axis = "x" if horizontal else "y"
    axis_index = 0 if horizontal else 1
    color = "#8F2A68"

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, script.name, rscript)
        baseline = _render(app, asset, [])
        axes = _element(baseline, "axes_0")
        interval = _element(baseline, "layer.1.errorbar")
        scale = next(field for field in axes["editable"] if field["prop"] == axis + "scale")
        assert "log" in scale["options"]
        requested = [0.18, 0.21, 0.67, 0.60]
        changes = [
            {"gid": axes["gid"], "identity": axes["identity"], "prop": prop, "value": value}
            for prop, value in {
                axis + "scale": "log",
                axis + "lim": [1, 100],
                "invert_" + axis: True,
                "position": requested,
            }.items()
        ]
        changes.append(
            {
                "gid": interval["gid"],
                "identity": interval["identity"],
                "prop": "color",
                "value": color,
            }
        )
        projected = _render(app, asset, changes)
        assert not projected["warnings"]
        measured = _element(projected, interval["gid"])
        assert measured["identity"] == interval["identity"]
        left, bottom, width, height = requested
        native = [(2, 40), (5, 70), (20, 95)]
        fractions = [
            tuple(
                left + width * (1 - math.log10(value) / 2)
                if horizontal
                else 1 - bottom - height * (1 - math.log10(value) / 2)
                for value in pair
            )
            for pair in native
        ]
        shape = measured["geometry"]["paths"]
        assert len(shape) == len(native)
        drawn = [
            node
            for node in ElementTree.fromstring(projected["svg"]).iter(
                "{http://www.w3.org/2000/svg}line"
            )
            if color in node.get("style", "").upper()
        ]
        assert len(drawn) == len(native)
        for path, segment, expected in zip(shape, drawn, fractions, strict=True):
            assert [point[axis_index] for point in path["points"]] == pytest.approx(expected)
            positions = [float(segment.get(axis + str(end))) for end in (1, 2)]
            assert positions == pytest.approx(
                [value * R_FRAME_PT[axis_index] for value in expected], abs=0.012
            )
        assert _render(app, asset, [])["svg"] == baseline["svg"]
        assert _render(app, asset, changes)["svg"] == projected["svg"]

        if horizontal:
            return
        script_changes = [change for change in changes if change["prop"] != "position"]
        authored = _render(app, asset, script_changes)
        _write_native_figure_style(
            app, script, "/api/layouts/Intervals", asset, authored, script_changes
        )

    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, script.name, rscript)
        assert _render(app, asset, [])["svg"] == authored["svg"]


@pytest.mark.parametrize("locked", [False, True], ids=["free-aspect", "fixed-aspect"])
def test_native_facet_placement_retains_its_axes_strip_and_siblings(tmp_path, locked):
    project = tmp_path / "Reposition faceted plot"
    project.mkdir()
    script = project / "facets.R"
    aspect = "+ ggplot2::theme(aspect.ratio = .60)" if locked else ""
    script.write_text(
        f"""\
d <- data.frame(x = rep(c(1, 3, 5), 3), y = rep(c(2, 5, 1), 3),
                group = rep(LETTERS[1:3], each = 3))
plot <- ggplot2::ggplot(d, ggplot2::aes(x, y)) + ggplot2::geom_line() +
  ggplot2::geom_point(size = 2.5) + ggplot2::facet_wrap(~group, ncol = 2, axes = "all") +
  ggplot2::theme_bw() {aspect}
""",
        encoding="utf-8",
    )
    (project / "mpl_response.py").write_text(MPL_SCRIPT, encoding="utf-8")
    rscript = _rscript_with_capture_packages()
    route = "/api/layouts/Facet_placement"
    requested = [0.13, 0.58, 0.25, 0.23]
    target_gid = "axes_1"
    ns = "{http://www.w3.org/2000/svg}"

    def strips(svg):
        return {
            node.text: [float(node.get("x")), float(node.get("y"))]
            for node in ElementTree.fromstring(svg).iter(ns + "text")
            if node.text in ("A", "B", "C")
        }

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, script.name, rscript)
        first = _render(app, asset, [])
        panel = _element(first, target_gid)
        assert panel["resizable"] is True
        edit = {
            "gid": target_gid,
            "identity": panel["identity"],
            "prop": "position",
            "value": requested,
        }
        placed = _render(app, asset, [edit])
        assert placed["warnings"] == []
        new = _element(placed, target_gid)
        x, y, width, height = requested
        if locked:
            frame_w, frame_h = R_FRAME_PT
            fit = min(width * frame_w, height * frame_h / 0.60)
            fitted_w, fitted_h = fit / frame_w, fit * 0.60 / frame_h
            x += (width - fitted_w) / 2
            y += (height - fitted_h) / 2
            width, height = fitted_w, fitted_h
        assert new["bbox"] == pytest.approx([x, 1 - y - height, width, height])
        settings = {field["prop"]: field for field in new["editable"]}
        assert settings["position"]["value"] == requested
        assert settings["position"]["value_original"] != requested
        for peer in (
            "axes_2",
            "axes_3",
            "layer.1.panel.2.line",
            "layer.1.panel.3.line",
            "axis.x.bottom.ticks.axes_2",
            "axis.y.left.ticks.axes_3",
        ):
            assert _element(placed, peer)["bbox"] == _element(first, peer)["bbox"]
        lines = _element(placed, "layer.1.panel.1.line")["geometry"]
        assert lines["clip"] == pytest.approx(new["bbox"])
        assert lines["paths"] != _element(first, "layer.1.panel.1.line")["geometry"]["paths"]
        before_strip, after_strip = strips(first["svg"]), strips(placed["svg"])
        assert set(before_strip) == set(after_strip) == {"A", "B", "C"}
        assert after_strip["A"][0] == pytest.approx((x + width / 2) * R_FRAME_PT[0], abs=0.012)
        assert after_strip["B"] == before_strip["B"] and after_strip["C"] == before_strip["C"]
        assert after_strip["A"][1] < (1 - y - height) * R_FRAME_PT[1]
        tick_gid = "axis.x.bottom.ticks.axes_1"
        ticks = _element(placed, tick_gid)["bbox"]
        assert ticks != _element(first, tick_gid)["bbox"]
        assert ticks[1] > 1 - y
        assert _render(app, asset, [])["svg"] == first["svg"]
        assert _render(app, asset, [edit])["svg"] == placed["svg"]

        w, h = placed["manifest"]["size_mm"]
        registry = app.call("/api/registry/probe", {"script": "mpl_response.py"}, timeout=120)[1]
        (mpl,) = [
            entry["asset_id"] for entry in registry["descriptors"] if entry["stem"] == "Signal"
        ]
        reference = _render(app, mpl, [])
        mpl_w, mpl_h = reference["manifest"]["size_mm"]
        edit_title = [
            {
                "gid": _title(reference, "text")["gid"],
                "prop": "text",
                "value": "Matplotlib reference",
            }
        ]
        doc = {
            "schema": 3,
            "project": {"id": "facet-placement", "name": "Facet placement"},
            "activeCanvasId": "main",
            "canvases": [
                {
                    "id": "main",
                    "name": "Main",
                    "schema": 2,
                    "page": {"w": w + mpl_w + 15, "h": max(h, mpl_h) + 10},
                    "objects": [
                        {**_panel("r", asset, 5, [edit], native_width=w), "h": h, "nativeH": h},
                        {
                            **_panel("m", mpl, 10 + w, edit_title, native_width=mpl_w),
                            "h": mpl_h,
                            "nativeH": mpl_h,
                        },
                    ],
                    "guides": [],
                }
            ],
        }
        assert app.call(route + "?target=project", doc)[1]["ok"]
        saved = app.call(route)[1]
        assert _archived_previews(app, saved)["r"] == placed["svg"]
        warm_files = _export_files(app, _canvas_export_request(saved, "Warm facets"))

    with sidecar_app(project, tmp_path / "cold") as app:
        saved = app.call(route)[1]
        assert saved["canvases"][0]["objects"][0]["overrides"] == [edit]
        assert _archived_previews(app, saved)["r"] == placed["svg"]
        cold_files = _export_files(app, _canvas_export_request(saved, "Cold facets"))
        with pymupdf.open(warm_files["pdf"]) as direct, pymupdf.open(cold_files["pdf"]) as reopened:
            assert "Matplotlib reference" in reopened[0].get_text()
            assert direct[0].get_pixmap().samples == reopened[0].get_pixmap().samples
        assert cold_files["png"].read_bytes() == warm_files["png"].read_bytes()


@pytest.mark.parametrize("faceted", [False, True])
def test_native_smooth_stroke_and_band_edit_independently(tmp_path, faceted):
    project = tmp_path / "Smoothed confidence ranges"
    project.mkdir()
    script = project / "smooth.R"
    figure = """\
d <- data.frame(x = rep(seq_len(6L), 2L), y = c(1,4,2,8,11,10,2,4,6,8,12,10),
                group = rep(c("A", "B"), each = 6L))
fit <- function(formula, data, ...) {
  cat("fit\n", file = "fits.txt", append = TRUE)
  stats::lm(formula, data = data)
}
plot <- ggplot2::ggplot(d, ggplot2::aes(x,y)) +
  ggplot2::geom_smooth(method = fit, formula = y ~ x, colour = "#314C86",
                       fill = "#78B8C9", alpha = .65, linewidth = .8) +
  ggplot2::geom_point(colour = "#D2A217")"""
    if faceted:
        figure += " + ggplot2::facet_wrap(ggplot2::vars(group))"
    script.write_text(figure + "\n", encoding="utf-8")
    rscript = _rscript_with_capture_packages()
    layer = "layer.1.panel.2" if faceted else "layer.1"
    band_target = layer + ".ribbon"
    line_target = layer + ".line"
    fit_log = project / "fits.txt"

    def paint(result, tag, pigment):
        return [
            node.attrib
            for node in ElementTree.fromstring(result["svg"]).iter(
                "{http://www.w3.org/2000/svg}" + tag
            )
            if pigment in node.get("style", "").upper()
        ]

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, script.name, rscript)
        initial = _render(app, asset, [])
        band = _element(initial, band_target)
        line = _element(initial, line_target)
        assert set(field["prop"] for field in band["editable"]) == {"facecolor", "alpha"}
        assert set(field["prop"] for field in line["editable"]) == {
            "color",
            "linewidth",
            "linestyle",
            "zorder",
        }
        assert line["geometry"]["paint_order"] > band["geometry"]["paint_order"]
        fits = fit_log.read_text(encoding="utf-8")
        assert fits == "fit\n" * (2 if faceted else 1)
        band_edits = [
            {"gid": band_target, "identity": band["identity"], "prop": prop, "value": value}
            for prop, value in {"facecolor": "#AF5D70", "alpha": 0.38}.items()
        ]
        stroke_edits = [
            {"gid": line_target, "identity": line["identity"], "prop": prop, "value": value}
            for prop, value in {"color": "#2A7842", "linewidth": 2.1, "linestyle": "--"}.items()
        ]
        original_bands = paint(initial, "polygon", "#78B8C9")
        original_curves = paint(initial, "polyline", "#314C86")
        with_band = _render(app, asset, band_edits)
        with_stroke = _render(app, asset, stroke_edits)
        assert paint(with_band, "polyline", "#314C86") == original_curves
        assert paint(with_stroke, "polygon", "#78B8C9") == original_bands
        edits = band_edits + stroke_edits
        hot = _render(app, asset, edits)
        assert hot["warnings"] == []
        assert _element(hot, band_target)["geometry"]["paths"] == band["geometry"]["paths"]
        assert _element(hot, line_target)["geometry"]["paths"] == line["geometry"]["paths"]
        for tag, old, new, originals in (
            ("polygon", "#78B8C9", "#AF5D70", original_bands),
            ("polyline", "#314C86", "#2A7842", original_curves),
        ):
            unchanged, changed = paint(hot, tag, old), paint(hot, tag, new)
            assert len(originals) == (2 if faceted else 1)
            assert len(unchanged) == int(faceted) and len(changed) == 1
            assert all(node in originals for node in unchanged)
            assert {node["points"] for node in originals} == {
                node["points"] for node in unchanged + changed
            }
        assert "stroke-dasharray" in paint(hot, "polyline", "#2A7842")[0]["style"]
        assert _render(app, asset, [])["svg"] == initial["svg"]
        assert _render(app, asset, edits)["svg"] == hot["svg"]
        assert fit_log.read_text(encoding="utf-8") == fits
        _write_native_figure_style(app, script, "/api/layouts/Smooth", asset, hot, edits)

    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, script.name, rscript)
        rebuilt = _render(app, asset, [])
        assert rebuilt["svg"] == hot["svg"]


@pytest.mark.parametrize("faceted", [False, True])
def test_native_pointrange_center_and_interval_style_writeback(tmp_path, faceted):
    project = tmp_path / "Editable interval centers"
    project.mkdir()
    source = project / "centers.R"
    mapping = (
        "x = reading, y = station, xmin = reading - .2, xmax = reading + .8"
        if faceted
        else "x = station, y = reading, ymin = reading - .2, ymax = reading + .8"
    )
    facet = " + ggplot2::facet_wrap(ggplot2::vars(trial))" if faceted else ""
    source.write_text(
        f"""\
d <- expand.grid(station = c(1, 2, 4), trial = c("A", "B"))
d$reading <- d$station + ifelse(d$trial == "A", .15, .6)
plot <- ggplot2::ggplot(d, ggplot2::aes({mapping})) +
  ggplot2::geom_pointrange(colour = "#534981", linewidth = .55, size = .9, alpha = .8){facet}
""",
        encoding="utf-8",
    )
    rscript = _rscript_with_capture_packages()
    prefix = "layer.1.panel.2" if faceted else "layer.1"
    interval_gid = prefix + ".errorbar"
    center_gid = prefix + ".scatter"

    def marks(result, kind, colour):
        return [
            node.attrib
            for node in ElementTree.fromstring(result["svg"]).iter(
                "{http://www.w3.org/2000/svg}" + kind
            )
            if colour in node.get("style", "").upper()
        ]

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, source.name, rscript)
        original = _render(app, asset, [])
        interval = _element(original, interval_gid)
        center = _element(original, center_gid)
        assert set(field["prop"] for field in center["editable"]) == {
            "marker",
            "size",
            "alpha",
            "facecolor",
        }
        assert center["geometry"]["paint_order"] > interval["geometry"]["paint_order"]
        interval_patches = [
            {"gid": interval_gid, "identity": interval["identity"], "prop": prop, "value": value}
            for prop, value in {"color": "#9F6925", "linewidth": 1.4, "alpha": 0.42}.items()
        ]
        center_patches = [
            {"gid": center_gid, "identity": center["identity"], "prop": prop, "value": value}
            for prop, value in {
                "facecolor": "#2C8057",
                "marker": "D",
                "size": 70,
                "alpha": 0.64,
            }.items()
        ]
        original_intervals = marks(original, "line", "#534981")
        original_centers = marks(original, "circle", "#534981")
        assert len(original_intervals) == len(original_centers) == 6
        center_only = _render(app, asset, center_patches)
        interval_only = _render(app, asset, interval_patches)
        assert marks(center_only, "line", "#534981") == original_intervals
        assert marks(interval_only, "circle", "#534981") == original_centers
        hot = _render(app, asset, center_patches + interval_patches)
        assert not hot["warnings"]
        count = 3 if faceted else 6
        edited_centers = marks(hot, "polygon", "#2C8057")
        edited_intervals = marks(hot, "line", "#9F6925")
        rest_centers = marks(hot, "circle", "#534981")
        rest_intervals = marks(hot, "line", "#534981")
        assert len(edited_centers) == len(edited_intervals) == count
        assert len(rest_centers) == len(rest_intervals) == 6 - count
        assert all(node in original_centers for node in rest_centers)
        assert all(node in original_intervals for node in rest_intervals)
        for node, prior in zip(edited_centers, original_centers[-count:], strict=True):
            vertices = [tuple(map(float, v.split(","))) for v in node["points"].split()]
            x, y = zip(*vertices, strict=True)
            assert (min(x) + max(x)) / 2 == pytest.approx(float(prior["cx"]), abs=0.02)
            assert (min(y) + max(y)) / 2 == pytest.approx(float(prior["cy"]), abs=0.02)
        for node, prior in zip(edited_intervals, original_intervals[-count:], strict=True):
            assert {key: node[key] for key in ("x1", "y1", "x2", "y2")} == {
                key: prior[key] for key in ("x1", "y1", "x2", "y2")
            }
        assert _render(app, asset, [])["svg"] == original["svg"]
        assert _render(app, asset, center_patches + interval_patches)["svg"] == hot["svg"]
        _write_native_figure_style(
            app, source, "/api/layouts/Centers", asset, hot, center_patches + interval_patches
        )

    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, source.name, rscript)
        assert _render(app, asset, [])["svg"] == hot["svg"]


def test_native_grid_facet_placement_preserves_shared_row_and_column_strips(tmp_path):
    project = tmp_path / "Independent grid cell"
    project.mkdir()
    script = project / "grid.R"
    script.write_text(
        """\
d <- expand.grid(x = c(1, 3, 6), row = c("North row", "South row"),
                 column = c("West column", "East column"))
d$y <- d$x * (1 + (d$row == "South row")) + (d$column == "West column") + .5
plot <- ggplot2::ggplot(d, ggplot2::aes(x, y)) + ggplot2::geom_line() +
  ggplot2::geom_point() +
  ggplot2::facet_grid(ggplot2::vars(row), ggplot2::vars(column), axes = "all", switch = "both") +
  ggplot2::theme_bw() + ggplot2::theme(strip.placement = "outside")
""",
        encoding="utf-8",
    )
    (project / "mpl_response.py").write_text(MPL_SCRIPT, encoding="utf-8")
    rscript = _rscript_with_capture_packages()
    route = "/api/layouts/Facet_grid"
    target = "axes_1"
    ns = "{http://www.w3.org/2000/svg}"
    labels = {"North row", "South row", "East column", "West column"}

    def strips(svg):
        return {
            node.text: node.attrib
            for node in ElementTree.fromstring(svg).iter(ns + "text")
            if node.text in labels
        }

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, script.name, rscript)
        first = _render(app, asset, [])
        previous = _element(first, target)
        assert previous["resizable"] is True
        original_extent = previous["bbox"]
        request = [
            original_extent[0] + 0.04,
            1 - original_extent[1] - original_extent[3] + 0.03,
            original_extent[2] * 0.8,
            original_extent[3] * 0.75,
        ]
        edit = {
            "gid": target,
            "prop": "position",
            "value": request,
            "identity": previous["identity"],
        }
        next_render = _render(app, asset, [edit])
        assert next_render["warnings"] == []
        box = _element(next_render, target)["bbox"]
        x, y, width, height = request
        assert box == pytest.approx([x, 1 - y - height, width, height])
        assert strips(first["svg"]).keys() == labels
        assert strips(next_render["svg"]) == strips(first["svg"])
        for side in ("x.bottom", "y.left"):
            ticks = "axis." + side + ".ticks."
            assert (
                _element(next_render, ticks + target)["bbox"]
                != _element(first, ticks + target)["bbox"]
            )
            peer = ticks + "axes_4"
            assert _element(next_render, peer)["bbox"] == _element(first, peer)["bbox"]
        line = "layer.1.panel.1.line"
        assert _element(next_render, line)["geometry"]["clip"] == pytest.approx(box)
        assert (
            _element(next_render, line)["geometry"]["paths"]
            != _element(first, line)["geometry"]["paths"]
        )
        for index in (2, 3, 4):
            peer = "layer.1.panel." + str(index) + ".line"
            assert _element(next_render, peer)["geometry"] == _element(first, peer)["geometry"]
            axes = "axes_" + str(index)
            assert _element(next_render, axes)["bbox"] == _element(first, axes)["bbox"]
        assert _render(app, asset, [])["svg"] == first["svg"]
        assert _render(app, asset, [edit])["svg"] == next_render["svg"]
        w, h = next_render["manifest"]["size_mm"]
        registry = app.call("/api/registry/probe", {"script": "mpl_response.py"}, timeout=120)[1]
        (mpl,) = [
            entry["asset_id"] for entry in registry["descriptors"] if entry["stem"] == "Signal"
        ]
        reference = _render(app, mpl, [])
        mpl_w, mpl_h = reference["manifest"]["size_mm"]
        mpl_edits = [
            {"gid": _title(reference, "text")["gid"], "prop": "text", "value": "Mixed grid"}
        ]
        layout = {
            "schema": 3,
            "project": {"id": "moved-grid", "name": "Grid"},
            "activeCanvasId": "main",
            "canvases": [
                {
                    "id": "main",
                    "name": "Grid",
                    "schema": 2,
                    "page": {"w": w + mpl_w + 15, "h": max(h, mpl_h) + 10},
                    "objects": [
                        {**_panel("r", asset, 5, [edit], native_width=w), "h": h, "nativeH": h},
                        {
                            **_panel("m", mpl, 10 + w, mpl_edits, native_width=mpl_w),
                            "h": mpl_h,
                            "nativeH": mpl_h,
                        },
                    ],
                    "guides": [],
                }
            ],
        }
        assert app.call(route + "?target=project", layout)[1]["ok"]
        warm = _export_files(app, _canvas_export_request(app.call(route)[1], "Warm grid"))

    with sidecar_app(project, tmp_path / "cold") as app:
        saved = app.call(route)[1]
        assert _archived_previews(app, saved)["r"] == next_render["svg"]
        assert saved["canvases"][0]["objects"][0]["overrides"] == [edit]
        cold = _export_files(app, _canvas_export_request(saved, "Cold grid"))
        with pymupdf.open(warm["pdf"]) as before, pymupdf.open(cold["pdf"]) as after:
            assert "Mixed grid" in after[0].get_text() and "East column" in after[0].get_text()
            assert before[0].get_pixmap().samples == after[0].get_pixmap().samples
        assert warm["png"].read_bytes() == cold["png"].read_bytes()


@pytest.mark.parametrize(
    ("transform", "direction", "reverse"),
    [
        ("identity", "vertical", "FALSE"),
        ("log10", "horizontal", "TRUE"),
    ],
)
def test_native_colourbar_fixed_ticks_match_the_guide_without_remapping(
    tmp_path, transform, direction, reverse
):
    project = tmp_path / "Continuous guide"
    project.mkdir()
    source = project / "figure.R"
    source.write_text(
        f"""\
d <- data.frame(x = 1:5, y = c(1, 4, 2, 3, 5), dose = c(1, 2, 4, 8, 16))
make_plot <- function(breaks = ggplot2::waiver(), labels = ggplot2::waiver()) {{
  ggplot2::ggplot(d, ggplot2::aes(x, y, colour = dose)) +
    ggplot2::geom_point(size = 3) +
    ggplot2::scale_colour_gradient(name = "Dose", transform = "{transform}",
      low = "#244C62", high = "#B74650", breaks = breaks, labels = labels,
      guide = ggplot2::guide_colourbar(direction = "{direction}", reverse = {reverse}))
}}
plot <- make_plot()
""",
        encoding="utf-8",
    )
    reference = tmp_path / "reference.R"
    reference.write_text(
        f"""\
sys.source("figure.R", envir = .GlobalEnv)
svglite::svglite("reference.svg", {R_FRAME_PT[0]}/72, {R_FRAME_PT[1]}/72)
print(make_plot(c(2.54, 6.54, 12.54), function(x) sprintf("%.1f", x)))
grDevices::dev.off()
""",
        encoding="utf-8",
    )
    rscript = _rscript_with_capture_packages()
    subprocess.run([rscript, "--vanilla", str(reference)], cwd=project, check=True, timeout=45)
    expected = ElementTree.parse(project / "reference.svg").getroot()
    ns = "{http://www.w3.org/2000/svg}"
    labels = {"2.5", "6.5", "12.5"}

    def positions(root):
        return {
            text.text: tuple(float(text.get(axis)) for axis in ("x", "y"))
            for text in root.iter(ns + "text")
            if text.text in labels
        }

    def point_paints(svg):
        return [point.get("style") for point in ElementTree.fromstring(svg).iter(ns + "circle")]

    with sidecar_app(project, tmp_path / "hot") as app:
        asset = _run_ggplot(app, source.name, rscript)
        original = _render(app, asset, [])
        (target,) = [
            element
            for element in original["manifest"]["elements"]
            if element["gid"].endswith(".colourbar.ticks")
        ]
        fields = {field["prop"]: field for field in target["editable"]}
        assert target["role"] == "ticks"
        assert fields["major_mode"]["options"] == ["auto", "fixed"]
        assert fields["major_mode"]["value"] == "auto"
        edits = [
            {"gid": target["gid"], "identity": target["identity"], "prop": prop, "value": value}
            for prop, value in {
                "major_mode": "fixed",
                "major_values": [2.54, 6.54, 12.54],
                "format": "%.1f",
            }.items()
        ]
        rendered = _render(app, asset, edits)
        assert not rendered["warnings"]
        measured = positions(ElementTree.fromstring(rendered["svg"]))
        stock = positions(expected)
        assert set(measured) == set(stock) == labels
        for label in sorted(labels):
            assert measured[label] == pytest.approx(stock[label], abs=0.02)
        assert len(point_paints(original["svg"])) == 5
        assert point_paints(rendered["svg"]) == point_paints(original["svg"])
        outside = [
            {**edit, "value": [25, 28]} if edit["prop"] == "major_values" else edit
            for edit in edits
        ]
        empty = _render(app, asset, outside)
        assert not empty["warnings"]
        assert _element(empty, target["gid"].removesuffix(".ticks"))["role"] == "colorbar"
        assert point_paints(empty["svg"]) == point_paints(original["svg"])
        bar = _element(original, target["gid"].removesuffix(".ticks"))
        bounds = [{"gid": bar["gid"], "identity": bar["identity"], "prop": "vmax", "value": 10}]
        narrowed = _render(app, asset, bounds)
        together = _render(app, asset, [*bounds, *edits])
        assert set(positions(ElementTree.fromstring(together["svg"]))) == {"2.5", "6.5"}
        assert point_paints(together["svg"]) == point_paints(narrowed["svg"])
        assert _render(app, asset, [])["svg"] == original["svg"]
        assert _render(app, asset, edits)["svg"] == rendered["svg"]
        _write_native_figure_style(app, source, "/api/layouts/GuideTicks", asset, rendered, edits)

    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, source.name, rscript)
        reopened = _render(app, asset, [])
        assert reopened["svg"] == rendered["svg"]
        tick = _element(reopened, target["gid"])
        fields = {field["prop"]: field["value"] for field in tick["editable"]}
        assert fields["major_values"] == [2.54, 6.54, 12.54]
        assert fields["major_mode"] == "fixed" and fields["format"] == "%.1f"
        reset = [
            {"gid": tick["gid"], "identity": tick["identity"], "prop": prop, "value": "auto"}
            for prop in ("major_mode", "format")
        ]
        assert _render(app, asset, reset)["svg"] == original["svg"]


@pytest.mark.parametrize("temporal", ["date", "datetime"])
def test_native_calendar_axis_range_and_reversal_keep_native_labels(tmp_path, temporal):
    project = tmp_path / "Calendar axis"
    project.mkdir()
    source = project / "calendar.R"
    start = 20511  # The following interval crosses the spring DST transition.
    convert = (
        'function(days) structure(days, class = "Date")'
        if temporal == "date"
        else 'function(days) as.POSIXct(days * 86400, origin = "1970-01-01", tz = "America/New_York")'
    )
    source.write_text(
        f"""\
calendar <- {convert}
data <- data.frame(when = calendar({start} + c(0, 4, 8, 12, 16)), signal = c(1,2,8,16,32))
plot <- ggplot2::ggplot(data, ggplot2::aes(when, signal)) +
  ggplot2::geom_line(colour = "#40698E") + ggplot2::labs(x = "Calendar time", y = "Signal")
""",
        encoding="utf-8",
    )
    rscript = _rscript_with_capture_packages()
    bounds = [start - 1.25, start + 18.5]
    expected = project / "independent.svg"
    reference_script = tmp_path / "calendar-reference.R"
    reference_script.write_text(
        f"""\
sys.source("calendar.R", envir = .GlobalEnv)
reference <- plot + ggplot2::scale_y_log10() +
  ggplot2::coord_cartesian(xlim = calendar(c({bounds[0]}, {bounds[1]})),
                          expand = c(left = FALSE, right = FALSE), reverse = "x")
svglite::svglite("independent.svg", {R_FRAME_PT[0]}/72, {R_FRAME_PT[1]}/72)
print(reference)
grDevices::dev.off()
""",
        encoding="utf-8",
    )
    subprocess.run(
        [rscript, "--vanilla", str(reference_script)], cwd=project, timeout=45, check=True
    )
    ref = expected.read_text(encoding="utf-8")
    ns = "{http://www.w3.org/2000/svg}"

    def track(svg):
        (line,) = [
            node
            for node in ElementTree.fromstring(svg).iter(ns + "polyline")
            if "#40698E" in node.get("style", "").upper()
        ]
        return [tuple(map(float, position.split(","))) for position in line.get("points").split()]

    def captions(svg):
        return [node.text for node in ElementTree.fromstring(svg).iter(ns + "text")]

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, source.name, rscript)
        original = _render(app, asset, [])
        axes = _element(original, "axes_0")
        fields = {field["prop"]: field for field in axes["editable"]}
        assert fields["xscale"]["options"] == ["linear"]
        assert "log" in fields["yscale"]["options"]
        assert fields["xlim"]["value"] == pytest.approx([start - 0.8, start + 16.8])
        edits = [
            {"gid": "axes_0", "identity": axes["identity"], "prop": prop, "value": value}
            for prop, value in {"xlim": bounds, "invert_x": True, "yscale": "log"}.items()
        ]
        hot = _render(app, asset, edits)
        assert not hot["warnings"]
        current = {field["prop"]: field["value"] for field in _element(hot, "axes_0")["editable"]}
        assert (
            current["xlim"] == bounds and current["invert_x"] is True and current["yscale"] == "log"
        )
        actual = track(hot["svg"])
        assert actual[0][0] > actual[-1][0] and len(actual) == 5
        for observed, reference in zip(actual, track(ref), strict=True):
            assert observed == pytest.approx(reference, abs=0.012)
        assert captions(hot["svg"]) == captions(ref)
        assert _render(app, asset, [])["svg"] == original["svg"]
        assert _render(app, asset, edits)["svg"] == hot["svg"]
        _write_native_figure_style(app, source, "/api/layouts/Calendar", asset, hot, edits)

    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, source.name, rscript)
        rebuilt = _render(app, asset, [])
        assert rebuilt["svg"] == hot["svg"]


@pytest.mark.parametrize(
    ("mapped_band", "single"),
    [(False, False), (True, False), (False, True)],
    ids=["curves", "curves-and-bands", "single-and-guide"],
)
def test_native_mapped_smooth_strokes_follow_categories_with_same_ink(
    tmp_path, mapped_band, single
):
    project = tmp_path / "Mapped smooth curves"
    project.mkdir()
    source = project / "smooth.R"
    figure = """\
d <- expand.grid(x = 1:9L, group = c("Control", "Treatment"), facet = c("East", "West"))
d$y <- d$x + ifelse(d$x %% 3 == 0, 1, -2) + (d$facet == "West")
fit <- function(formula, data, ...) {
  cat("fit\n", file = "fits.txt", append = TRUE)
  stats::lm(formula, data = data)
}
plot <- ggplot2::ggplot(d, ggplot2::aes(x, y, colour = group)) +
  ggplot2::geom_smooth(method = fit, formula = y ~ x, fill = "#AEC5E5") +
  ggplot2::facet_wrap(~facet) +
  ggplot2::scale_colour_manual(values = c(Control = "#49658B", Treatment = "#49658B"))
"""
    if single:
        figure = figure.replace("  ggplot2::facet_wrap(~facet) +\n", "")
    if mapped_band:
        figure = (
            figure.replace("colour = group", "colour = group, fill = group")
            .replace(', fill = "#AEC5E5"', "")
            .rstrip()
            + ' +\n  ggplot2::scale_fill_manual(values = c(Control = "#AEC5E5", Treatment = "#AEC5E5"))\n'
        )
    source.write_text(figure, encoding="utf-8")
    rscript = _rscript_with_capture_packages()
    ns = "{http://www.w3.org/2000/svg}"

    def drawn(svg, tag, inks):
        return [
            node.attrib
            for node in ElementTree.fromstring(svg).iter(ns + tag)
            if any(ink in node.get("style", "").upper() for ink in inks)
        ]

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, source.name, rscript)
        original = _render(app, asset, [])
        layer = "layer.1" if single else "layer.1.panel.2"
        control = _element(original, layer + ".line.group.1")
        treatment = _element(original, layer + ".line.group.2")
        assert control["label"].endswith("Control") and treatment["label"].endswith("Treatment")
        assert control["identity"] != treatment["identity"]
        assert control["geometry"]["paths"] == treatment["geometry"]["paths"]
        assert control["geometry"]["paint_order"] < treatment["geometry"]["paint_order"]
        fit_calls = (project / "fits.txt").read_text(encoding="utf-8")
        assert fit_calls == "fit\n" * (2 if single else 4)
        colors = ("#49658B", "#9E4B75", "#227756")
        edits = [
            {
                "gid": control["gid"],
                "prop": "color",
                "value": colors[1],
                "identity": control["identity"],
            },
            {
                "gid": treatment["gid"],
                "prop": "color",
                "value": colors[2],
                "identity": treatment["identity"],
            },
            {
                "gid": treatment["gid"],
                "prop": "linewidth",
                "value": 2.5,
                "identity": treatment["identity"],
            },
        ]
        if mapped_band:
            band = _element(original, "layer.1.panel.2.ribbon.group.2")
            assert band["label"].endswith("Treatment")
            assert {field["prop"] for field in band["editable"]} == {"alpha"}
            assert band["geometry"]["paint_order"] < treatment["geometry"]["paint_order"]
            edits.append(
                {"gid": band["gid"], "prop": "alpha", "value": 0.71, "identity": band["identity"]}
            )
        changed = _render(app, asset, edits)
        assert not changed["warnings"]
        before = drawn(original["svg"], "polyline", colors)
        after = drawn(changed["svg"], "polyline", colors)
        fits_before = [node for node in before if len(node["points"].split()) > 2]
        fits_after = [node for node in after if len(node["points"].split()) > 2]
        keys_before = drawn(original["svg"], "line", colors)
        keys_after = drawn(changed["svg"], "line", colors)
        assert len(fits_after) == len(fits_before) == (2 if single else 4)
        assert len(keys_before) == len(keys_after) == 2
        if single:
            for old, changed_key, ink in zip(keys_before, keys_after, colors[1:], strict=True):
                assert ink in changed_key["style"]
                assert {k: v for k, v in old.items() if k != "style"} == {
                    k: v for k, v in changed_key.items() if k != "style"
                }
        else:
            assert keys_before == keys_after
            assert fits_before[:2] == fits_after[:2]
        assert [node["points"] for node in fits_after] == [node["points"] for node in fits_before]
        assert colors[1] in fits_after[-2]["style"] and colors[2] in fits_after[-1]["style"]
        bands_before = drawn(original["svg"], "polygon", ("#AEC5E5",))
        bands_after = drawn(changed["svg"], "polygon", ("#AEC5E5",))
        assert len(bands_before) == len(bands_after) == (2 if single else 4)
        assert [node["points"] for node in bands_before] == [node["points"] for node in bands_after]
        assert bands_after[:-1] == bands_before[:-1]
        if mapped_band:
            assert "fill-opacity: 0.71" in bands_after[3]["style"]
            assert drawn(original["svg"], "rect", ("#AEC5E5",)) == drawn(
                changed["svg"], "rect", ("#AEC5E5",)
            )
        else:
            assert bands_after[-1] == bands_before[-1]
        assert _render(app, asset, [])["svg"] == original["svg"]
        assert (project / "fits.txt").read_text(encoding="utf-8") == fit_calls
        _write_native_figure_style(app, source, "/api/layouts/Mapped_smooth", asset, changed, edits)

    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, source.name, rscript)
        assert _render(app, asset, [])["svg"] == changed["svg"]


def test_native_shared_smooth_connects_facets_to_its_legend_key(tmp_path):
    project = tmp_path / "Shared smooth"
    project.mkdir()
    source = project / "Curves.R"
    source.write_text(
        """\
d <- expand.grid(x = 1:9L, category = c("Control", "Treatment"), panel = c("East", "West"))
d$y <- d$x + ifelse(d$x %% 3 == 0, 1, -2) + (d$panel == "West")
fit <- function(formula, data, ...) {
  cat("fit\n", file = "fits.txt", append = TRUE)
  stats::lm(formula, data = data)
}
plot <- ggplot2::ggplot(d, ggplot2::aes(x, y, colour = category)) +
  ggplot2::geom_point() +
  ggplot2::geom_smooth(method = fit, formula = y ~ x, fill = "#AEC5E5") +
  ggplot2::facet_wrap(~panel) +
  ggplot2::scale_colour_manual(values = c(Control = "#49658B", Treatment = "#49658B"))
""",
        encoding="utf-8",
    )
    rscript = _rscript_with_capture_packages()
    ns = "{http://www.w3.org/2000/svg}"
    old_ink, shared_ink, local_ink = "#49658B", "#227756", "#9E4B75"

    def rows(svg, tag, inks):
        return [
            node.attrib
            for node in ElementTree.fromstring(svg).iter(ns + tag)
            if any(ink in node.get("style", "").upper() for ink in inks)
        ]

    def edits_for(target, **style):
        return [
            {"gid": target["gid"], "identity": target["identity"], "prop": prop, "value": value}
            for prop, value in style.items()
        ]

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, source.name, rscript)
        original = _render(app, asset, [])
        shared = _element(original, "layer.2.line.group.2")
        east = _element(original, "layer.2.panel.1.line.group.2")
        west = _element(original, "layer.2.panel.2.line.group.2")
        assert shared["label"].endswith("Treatment")
        assert shared["alias_covers"]["color"] == {"color": [east["gid"], west["gid"]]}
        east_path, west_path = shared["geometry"]["paths"]
        assert max(x for x, _ in east_path["points"]) < min(x for x, _ in west_path["points"])
        fits_file = project / "fits.txt"
        assert fits_file.read_text(encoding="utf-8") == "fit\n" * 4
        edit_shared = edits_for(shared, color=shared_ink, linewidth=2.4)
        edit_local = edits_for(west, color=local_ink)
        broad = _render(app, asset, edit_shared)
        combined = _render(app, asset, [*edit_local, *edit_shared])
        assert not combined["warnings"]
        assert fits_file.read_text(encoding="utf-8") == "fit\n" * 4

        inks = (old_ink, shared_ink, local_ink)
        paths = [rows(item["svg"], "polyline", inks) for item in (original, broad, combined)]
        assert all(len(items) == 4 for items in paths)
        assert [item["points"] for item in paths[0]] == [item["points"] for item in paths[2]]
        assert paths[0][::2] == paths[2][::2]
        assert all(
            shared_ink in item["style"] and "stroke-width: 2.40" in item["style"]
            for item in paths[1][1::2]
        )
        assert paths[2][1] == paths[1][1]
        assert local_ink in paths[2][3]["style"] and "stroke-width: 2.40" in paths[2][3]["style"]
        keys = [rows(item["svg"], "line", inks) for item in (original, broad, combined)]
        assert len(keys[0]) == len(keys[1]) == len(keys[2]) == 2
        assert keys[0][0] == keys[1][0] and shared_ink in keys[1][1]["style"]
        assert "stroke-width: 2.40" in keys[1][1]["style"] and keys[2] == keys[1]
        assert rows(combined["svg"], "circle", inks) == rows(original["svg"], "circle", inks)
        assert rows(combined["svg"], "polygon", ("#AEC5E5",)) == rows(
            original["svg"], "polygon", ("#AEC5E5",)
        )
        assert _render(app, asset, edit_shared)["svg"] == broad["svg"]
        assert _render(app, asset, [*edit_local, *edit_shared])["svg"] == combined["svg"]
        _write_native_figure_style(
            app, source, "/api/layouts/Curves", asset, combined, [*edit_local, *edit_shared]
        )

    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, source.name, rscript)
        reopened = _render(app, asset, [])
        assert reopened["svg"] == combined["svg"]
        for target, ink in [(shared, shared_ink), (east, shared_ink), (west, local_ink)]:
            fields = {
                row["prop"]: row["value"] for row in _element(reopened, target["gid"])["editable"]
            }
            assert fields["color"] == ink and fields["linewidth"] == pytest.approx(2.4)


def test_native_legend_columns_preserve_label_identity_and_source_reopen(tmp_path):
    project = tmp_path / "Legend columns"
    project.mkdir()
    source = project / "Legend.R"
    source.write_text(
        """\
if (file.exists("other-grid-objects")) invisible(replicate(3, grid::textGrob("Unrelated")))
d <- data.frame(x = 1:6, y = c(2, 4, 3, 7, 8, 9),
                group = c("Abyss", "Bay", "Cliff", "Dune", "Estuary", "Forest"))
plot <- ggplot2::ggplot(d, ggplot2::aes(x, y, colour = group)) +
  ggplot2::geom_point() + ggplot2::labs(colour = "Landforms") +
  ggplot2::theme(legend.position = "right")
""",
        encoding="utf-8",
    )
    rscript = _rscript_with_capture_packages()
    names = {"Abyss", "Bay", "Cliff", "Dune", "Estuary", "Forest"}
    ns = "{http://www.w3.org/2000/svg}"

    def label_column_positions(svg):
        labels = {
            label.text: float(label.get("x"))
            for label in ElementTree.fromstring(svg).iter(ns + "text")
            if label.text in names
        }
        assert labels.keys() == names
        return list(labels.values())

    with sidecar_app(project, tmp_path / "first_capture") as app:
        asset = _run_ggplot(app, source.name, rscript)
        first_legend = _element(_render(app, asset, []), "legend.right")
    (project / "other-grid-objects").touch()

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, source.name, rscript)
        original = _render(app, asset, [])
        legend = _element(original, "legend.right")
        assert legend["identity"] == first_legend["identity"]
        assert legend["legacy_legend_identity"] != first_legend["legacy_legend_identity"]
        move = {"gid": legend["gid"], "prop": "loc_frac", "value": [0.6, 0.8]}
        moved = _render(app, asset, [{**move, "identity": legend["identity"]}])
        legacy = _render(app, asset, [{**move, "identity": legend["legacy_legend_identity"]}])
        assert moved["svg"] != original["svg"] and moved["svg"] == legacy["svg"]
        field = next(field for field in legend["editable"] if field["prop"] == "ncol")
        assert field["value"] == 1
        assert len(set(label_column_positions(original["svg"]))) == 1
        entry = next(row for row in original["manifest"]["elements"] if row["label"] == "Bay")
        edits = [
            {"gid": legend["gid"], "identity": legend["identity"], "prop": "ncol", "value": 2},
            {
                "gid": entry["gid"],
                "identity": entry["identity"],
                "prop": "color",
                "value": "#195076",
            },
        ]
        changed = _render(app, asset, edits)
        assert not changed["warnings"]
        assert len(set(label_column_positions(changed["svg"]))) == 2
        assert _element(changed, entry["gid"])["identity"] == entry["identity"]
        assert any(
            label.text == "Bay" and "#195076" in label.get("style", "")
            for label in ElementTree.fromstring(changed["svg"]).iter(ns + "text")
        )
        assert _render(app, asset, [])["svg"] == original["svg"]
        assert _render(app, asset, edits)["svg"] == changed["svg"]
        _write_native_figure_style(app, source, "/api/layouts/Legend", asset, changed, edits)

    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, source.name, rscript)
        reopened = _render(app, asset, [])
        assert reopened["svg"] == changed["svg"]
        legend = _element(reopened, legend["gid"])
        assert next(field["value"] for field in legend["editable"] if field["prop"] == "ncol") == 2
        assert _element(reopened, entry["gid"])["label"] == "Bay"


def test_native_legend_spacing_uses_label_em_and_survives_two_source_writes(tmp_path):
    project = tmp_path / "Legend spacing"
    project.mkdir()
    source = project / "Legend.R"
    source.write_text(
        """\
d <- data.frame(x = 1:6, y = c(2, 4, 3, 7, 8, 9), category = LETTERS[1:6])
plot <- ggplot2::ggplot(d, ggplot2::aes(x, y, colour = category)) +
  ggplot2::geom_point() + ggplot2::labs(colour = "Landforms") +
  ggplot2::guides(colour = ggplot2::guide_legend(ncol = 2)) +
  ggplot2::theme(
    legend.text = ggplot2::element_text(size = 10, margin = ggplot2::margin(l = 5, unit = "bigpts")),
    legend.key.width = grid::unit(14, "bigpts"),
    legend.key.spacing.x = grid::unit(3, "bigpts"),
    legend.key.spacing.y = grid::unit(2, "bigpts"),
    legend.margin = ggplot2::margin(4, 4, 4, 4, unit = "bigpts"),
    legend.key = ggplot2::element_rect(fill = "#DDE6EA", colour = NA),
    legend.background = ggplot2::element_rect(fill = "#F2E7DD", colour = NA)
  )
""",
        encoding="utf-8",
    )
    rscript = _rscript_with_capture_packages()
    ns = "{http://www.w3.org/2000/svg}"
    original_values = {
        "handlelength": 1.4,
        "handletextpad": 0.5,
        "labelspacing": 0.2,
        "columnspacing": 0.3,
        "borderpad": 0.4,
    }
    values = {
        "handlelength": 2.1,
        "handletextpad": 0.8,
        "labelspacing": 0.7,
        "columnspacing": 1.2,
        "borderpad": 0.9,
    }

    def dimensions(svg):
        tree = ElementTree.fromstring(svg)
        labels = {
            node.text: (float(node.get("x")), float(node.get("y")))
            for node in tree.iter(ns + "text")
            if node.text in set("ABCDEF")
        }
        assert labels.keys() == set("ABCDEF")
        rectangles = list(tree.iter(ns + "rect"))

        def rect_coordinates(color):
            return [
                tuple(float(node.get(key)) for key in ("x", "y", "width"))
                for node in rectangles
                if color in node.get("style", "")
            ]

        keys = sorted(rect_coordinates("#DDE6EA"))
        assert len(keys) == 6
        (frame,) = rect_coordinates("#F2E7DD")
        return {
            "handlelength": keys[0][2],
            "handletextpad": labels["A"][0] - keys[0][0] - keys[0][2],
            "labelspacing": labels["B"][1] - labels["A"][1],
            "columnspacing": keys[3][0] - keys[0][0],
            "borderpad": keys[0][0] - frame[0],
        }

    def legend(snapshot):
        return _element(snapshot, "legend.right")

    def props(snapshot):
        return {
            field["prop"]: field["value"]
            for field in legend(snapshot)["editable"]
            if field["prop"] != "entry_order"
        }

    def patch(snapshot, prop, value):
        target = legend(snapshot)
        return {"gid": target["gid"], "identity": target["identity"], "prop": prop, "value": value}

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, source.name, rscript)
        original = _render(app, asset, [])
        assert props(original) == {"ncol": 2, **original_values}
        before = dimensions(original["svg"])
        changes = [patch(original, prop, value) for prop, value in values.items()]
        for edit in changes:
            prop = edit["prop"]
            single = _render(app, asset, [edit])
            measured = dimensions(single["svg"])
            assert measured[prop] - before[prop] == pytest.approx(
                10 * (edit["value"] - original_values[prop]), abs=0.04
            )
        changed = _render(app, asset, changes)
        assert not changed["warnings"] and props(changed) == {"ncol": 2, **values}
        assert _render(app, asset, [])["svg"] == original["svg"]
        assert _render(app, asset, changes)["svg"] == changed["svg"]
        _write_native_figure_style(app, source, "/api/layouts/Spacing", asset, changed, changes)

    with sidecar_app(project, tmp_path / "reopen") as app:
        asset = _run_ggplot(app, source.name, rscript)
        reopened = _render(app, asset, [])
        assert reopened["svg"] == changed["svg"]
        assert props(reopened) == {"ncol": 2, **values}
        changes = [patch(reopened, "columnspacing", 1.7)]
        final = _render(app, asset, changes)
        assert props(final) == {"ncol": 2, **values, "columnspacing": 1.7}
        _write_native_figure_style(app, source, "/api/layouts/Spacing", asset, final, changes)

    with sidecar_app(project, tmp_path / "second_reopen") as app:
        asset = _run_ggplot(app, source.name, rscript)
        assert _render(app, asset, [])["svg"] == final["svg"]

        single_source = project / "Single.R"
        single_source.write_text(
            """\
plot <- ggplot2::ggplot(mtcars, ggplot2::aes(wt, mpg, colour = "Cars")) +
  ggplot2::geom_point() + ggplot2::labs(colour = "Group")
""",
            encoding="utf-8",
        )
        single = _run_ggplot(app, single_source.name, rscript)
        before = _render(app, single, [])
        assert props(before).keys() == original_values.keys()
        resized = _render(app, single, [patch(before, "handletextpad", 2)])
        assert props(resized)["handletextpad"] == 2
        assert resized["svg"] != before["svg"]


@pytest.mark.parametrize("faceted", [False, True], ids=["single", "independent-facet"])
def test_native_authored_axis_settings_survive_projection_and_source_writeback(tmp_path, faceted):
    project = tmp_path / "Native authored axes"
    project.mkdir()
    source = project / "Visits.R"
    layout = (
        """+
  ggplot2::geom_point(data = subset(rows, place == "South"), colour = "#B87226") +
  ggplot2::facet_wrap(ggplot2::vars(place), scales = "free_x")"""
        if faceted
        else ""
    )
    source.write_text(
        f"""\
rows <- expand.grid(x = c(1, 2, 4, 8, 16), place = c("North", "South"))
rows$y <- rep(c(2, 3, 1, 4, 2), 2)
plot <- ggplot2::ggplot(rows, ggplot2::aes(x, y)) +
  ggplot2::geom_point(data = subset(rows, place == "North"), colour = "#367AA3") +
  ggplot2::theme_bw() +
  ggplot2::scale_x_continuous(limits = c(2, 14), breaks = unique(rows$x),
    labels = c("First", "Second", "Fourth", "Eighth", "Sixteenth")) {layout}
""",
        encoding="utf-8",
    )
    labels = ["First", "Second", "Fourth", "Eighth", "Sixteenth"]
    changes = {"xlim": [1, 16], "xscale": "log", "invert_x": True}
    target = "axes_1" if faceted else "axes_0"
    ns = "{http://www.w3.org/2000/svg}"

    def fields(rendering, gid):
        return {
            field["prop"]: field["value"]
            for field in _element(rendering, gid)["editable"]
            if field["prop"] in changes
        }

    def marks(rendering, color):
        return [
            float(node.get("cx"))
            for node in ElementTree.fromstring(rendering["svg"]).iter(ns + "circle")
            if color in node.get("style", "").upper()
        ]

    def ticks(rendering, gid):
        x, _, width, _ = _element(rendering, gid)["bbox"]
        return {
            node.text: float(node.get("x"))
            for node in ElementTree.fromstring(rendering["svg"]).iter(ns + "text")
            if node.text in labels
            and x * R_FRAME_PT[0] - 0.02
            <= float(node.get("x"))
            <= (x + width) * R_FRAME_PT[0] + 0.02
        }

    rscript = _rscript_with_capture_packages()
    with sidecar_app(project, tmp_path / "hot") as app:
        asset = _run_ggplot(app, source.name, rscript)
        baseline = _render(app, asset, [])
        old = fields(baseline, target)
        assert old["xscale"] == "linear" and old["invert_x"] is False
        assert list(ticks(baseline, target)) == labels[1:4]
        axes = _element(baseline, target)
        patches = [
            {"gid": target, "identity": axes["identity"], "prop": prop, "value": value}
            for prop, value in changes.items()
        ]
        styled = _render(app, asset, patches)
        assert not styled["warnings"]
        assert fields(styled, target) == changes
        shown = ticks(styled, target)
        assert list(shown) == labels
        assert shown["First"] > shown["Sixteenth"]
        spacing = (shown["First"] - shown["Sixteenth"]) / 4
        assert [shown[a] - shown[b] for a, b in zip(labels, labels[1:])] == pytest.approx(
            [spacing] * 4, abs=0.02
        )
        assert len(marks(styled, "#367AA3")) == len(marks(baseline, "#367AA3")) == 3
        if faceted:
            assert fields(styled, "axes_2") == fields(baseline, "axes_2")
            assert ticks(styled, "axes_2") == ticks(baseline, "axes_2")
            assert marks(styled, "#B87226") == marks(baseline, "#B87226")
        assert _render(app, asset, [])["svg"] == baseline["svg"]
        assert _render(app, asset, patches)["svg"] == styled["svg"]
        _write_native_figure_style(
            app, source, "/api/layouts/Authored_axis", asset, styled, patches
        )
    with sidecar_app(project, tmp_path / "reopen") as app:
        asset = _run_ggplot(app, source.name, rscript)
        replay = _render(app, asset, [])
        assert replay["svg"] == styled["svg"]
        assert fields(replay, target) == changes


def test_native_shared_legend_box_layout_edits_only_the_selected_guide(tmp_path):
    project = tmp_path / "Shared legend box"
    project.mkdir()
    source = project / "Guides.R"
    source.write_text(
        """\
d <- data.frame(x = 1:8, y = c(1,3,4,2,8,2,7,5),
                origin = rep(c("Coast","Plateau"), each = 4),
                site = rep(c("Field","Tower"), times = 4))
plot <- ggplot2::ggplot(d, ggplot2::aes(x, y, colour = origin, shape = site)) +
  ggplot2::geom_point() + ggplot2::labs(colour = "Origin", shape = "Site") +
  ggplot2::guides(colour = ggplot2::guide_legend(order = 1), shape = ggplot2::guide_legend(order = 2))
""",
        encoding="utf-8",
    )
    rscript = _rscript_with_capture_packages()

    def fields(guide):
        return {field["prop"]: field["value"] for field in guide["editable"]}

    def assert_inside(outer, inner):
        for start, size in zip((0, 1), (2, 3), strict=True):
            assert inner[start] >= outer[start] - 1e-7
            assert inner[start] + inner[size] <= outer[start] + outer[size] + 1e-7

    def label_offset(snapshot, labels):
        ns = "{http://www.w3.org/2000/svg}"
        nodes = {
            node.text: (float(node.get("x")), float(node.get("y")))
            for node in ElementTree.fromstring(snapshot["svg"]).iter(ns + "text")
            if node.text in labels
        }
        first, second = (nodes[label] for label in labels)
        return second[0] - first[0], second[1] - first[1]

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, source.name, rscript)
        original = _render(app, asset, [])
        box = _element(original, "legend.right")
        origin = _element(original, "legend.right.1")
        site = _element(original, "legend.right.2")
        assert box["draggable"] and box["editable"] == []
        assert origin["label"] == "Origin" and site["label"] == "Site"
        for child in (origin, site):
            assert child["parent_gid"] == box["gid"] and not child["draggable"]
            assert child["drag_host"] == box["gid"]
            assert_inside(box["bbox"], child["bbox"])
            assert fields(child)["ncol"] == 1
        assert origin["bbox"][1] + origin["bbox"][3] < site["bbox"][1]
        assert label_offset(original, ("Coast", "Plateau"))[0] == 0
        old_site_labels = label_offset(original, ("Field", "Tower"))
        edits = [
            {"gid": origin["gid"], "identity": origin["identity"], "prop": "ncol", "value": 2},
            {
                "gid": origin["gid"],
                "identity": origin["identity"],
                "prop": "columnspacing",
                "value": 1.75,
            },
        ]
        changed = _render(app, asset, edits)
        assert not changed["warnings"]
        new_origin = _element(changed, origin["gid"])
        assert new_origin["identity"] == origin["identity"]
        assert fields(new_origin) == {**fields(origin), "ncol": 2, "columnspacing": 1.75}
        assert fields(_element(changed, site["gid"])) == fields(site)
        assert new_origin["bbox"][2] > origin["bbox"][2]
        assert _element(changed, origin["gid"] + ".title")["parent_gid"] == origin["gid"]
        assert _element(changed, site["gid"] + ".title")["parent_gid"] == site["gid"]
        assert not [
            issue
            for issue in interference.detect(changed["manifest"])
            if issue["id"] == "text-overlap"
            and all(gid == box["gid"] or gid.startswith(box["gid"] + ".") for gid in issue["gids"])
        ]
        assert label_offset(changed, ("Coast", "Plateau"))[0] > 0
        assert label_offset(changed, ("Field", "Tower")) == pytest.approx(old_site_labels, abs=0.02)

        move = {
            "gid": box["gid"],
            "identity": box["identity"],
            "prop": "loc_frac",
            "value": [0.61, 0.73],
        }
        moved = _render(app, asset, [*edits, move])
        box_after_move = _element(moved, box["gid"])
        assert box_after_move["anchor"] == pytest.approx(move["value"])
        for child in (origin, site):
            assert_inside(box_after_move["bbox"], _element(moved, child["gid"])["bbox"])
        assert _render(app, asset, [])["svg"] == original["svg"]
        assert _render(app, asset, edits)["svg"] == changed["svg"]
        _write_native_figure_style(app, source, "/api/layouts/Guides", asset, moved, [*edits, move])

    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, source.name, rscript)
        reopened = _render(app, asset, [])
        assert reopened["svg"] == moved["svg"]
        assert fields(_element(reopened, origin["gid"])) == fields(new_origin)
        assert fields(_element(reopened, site["gid"])) == fields(site)


def test_native_legend_entry_order_moves_keys_and_retains_existing_entry_identity(tmp_path):
    project = tmp_path / "Legend entry order"
    project.mkdir()
    source = project / "Entries.R"
    source.write_text(
        """\
d <- data.frame(x = rep(1:3, 3), y = c(1, 3, 2, 4, 3, 6, 8, 6, 7),
                group = rep(c("Coast", "Plateau", "Valley"), each = 3),
                site = rep(c("Field", "Tower", "Park"), times = 3))
plot <- ggplot2::ggplot(d, ggplot2::aes(x, y, colour = group)) +
  ggplot2::geom_line(linewidth = 1.1) + ggplot2::geom_point(ggplot2::aes(shape = site), size = 3) +
  ggplot2::scale_colour_manual(name = "Origin", values = c(Coast = "#97140C", Plateau = "#209240", Valley = "#1941A8"),
                              guide = ggplot2::guide_legend(order = 1)) +
  ggplot2::scale_shape_manual(name = "Site", values = c(Field = 15, Tower = 16, Park = 18),
                             guide = ggplot2::guide_legend(order = 2))
""",
        encoding="utf-8",
    )
    rscript = _rscript_with_capture_packages()
    pigments = {"Coast": "#97140C", "Plateau": "#209240", "Valley": "#1941A8"}

    def drawn_order(snapshot):
        ns = "{http://www.w3.org/2000/svg}"
        parsed = ElementTree.fromstring(snapshot["svg"])
        entries = [node for node in parsed.iter(ns + "text") if node.text in pigments]
        for node in entries:
            x, y = map(float, (node.get("x"), node.get("y")))
            keys = [
                key
                for key in parsed.iter(ns + "line")
                if 0 < x - float(key.get("x2")) < 12 and 0 < y - float(key.get("y2")) < 5
            ]
            (key,) = keys
            assert pigments[node.text] in key.get("style")
        return [node.text for node in sorted(entries, key=lambda node: float(node.get("y")))]

    def named(snapshot, gid):
        return next(f for f in _element(snapshot, gid)["editable"] if f["prop"] == "entry_order")

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, source.name, rscript)
        original = _render(app, asset, [])
        guide = _element(original, "legend.right.1")
        gid = guide["gid"]
        old = named(original, gid)
        assert old["value"] == [0, 1, 2] and old["options"] == list(pigments)
        assert drawn_order(original) == list(pigments)
        leaf = next(item for item in original["manifest"]["elements"] if item["label"] == "Coast")
        assert leaf["parent_gid"] == gid and leaf["legend_entry"]["index"] == 0
        order = {
            "gid": gid,
            "identity": guide["identity"],
            "prop": "entry_order",
            "value": [2, 0, 1],
        }
        color = {
            "gid": leaf["gid"],
            "identity": leaf["identity"],
            "prop": "color",
            "value": "#195076",
        }
        edits = [order, color]
        changed = _render(app, asset, edits)
        assert not changed["warnings"]
        assert drawn_order(changed) == ["Valley", "Coast", "Plateau"]
        assert _element(changed, leaf["gid"])["identity"] == leaf["identity"]
        assert any(b">Coast<" in item for item in _device_text(changed["svg"], "#195076"))
        before_lines = [
            (el["gid"], el["identity"], el["bbox"])
            for el in original["manifest"]["elements"]
            if el["gid"].startswith("layer.1.line.group.")
        ]
        assert len(before_lines) == 3
        assert all(
            _element(changed, gid)["identity"] == identity
            and _element(changed, gid)["bbox"] == bbox
            for gid, identity, bbox in before_lines
        )
        assert named(changed, gid)["value"] == order["value"]
        assert named(changed, gid)["value_original"] == [0, 1, 2]
        assert named(changed, "legend.right.2") == named(original, "legend.right.2")
        assert _render(app, asset, [])["svg"] == original["svg"]
        assert _render(app, asset, edits)["svg"] == changed["svg"]
        _write_native_figure_style(app, source, "/api/layouts/Entries", asset, changed, edits)

    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, source.name, rscript)
        reopened = _render(app, asset, [])
        assert reopened["svg"] == changed["svg"]
        assert named(reopened, gid)["options"] == ["Valley", "Coast", "Plateau"]
        assert _element(reopened, leaf["gid"])["identity"] == leaf["identity"]
        assert all(
            _element(reopened, gid)["identity"] == identity
            and _element(reopened, gid)["bbox"] == bbox
            for gid, identity, bbox in before_lines
        )
        second = {**order, "value": [2, 1, 0]}
        updated_color = {**color, "value": "#486c2a"}
        other = next(e for e in reopened["manifest"]["elements"] if e["label"] == "Plateau")
        other_color = {
            **color,
            "gid": other["gid"],
            "identity": other["identity"],
            "value": "#893923",
        }
        changes = [second, updated_color, other_color]
        repeated = _render(app, asset, changes)
        assert drawn_order(repeated) == ["Plateau", "Coast", "Valley"]
        _write_native_figure_style(app, source, "/api/layouts/Entries", asset, repeated, changes)

    with sidecar_app(project, tmp_path / "second-reopen") as app:
        asset = _run_ggplot(app, source.name, rscript)
        reopened = _render(app, asset, [])
        assert reopened["svg"] == repeated["svg"]
        for caption, ink in (("Coast", "#486C2A"), ("Plateau", "#893923")):
            assert any(
                f">{caption}<".encode() in item for item in _device_text(reopened["svg"], ink)
            )


@pytest.mark.parametrize("authored", [True, False], ids=["authored", "switch-from-linear"])
def test_native_asinh_scale_keeps_authored_ticks_range_and_source(tmp_path, authored):
    project = tmp_path / "Authored asinh view"
    project.mkdir()
    source = project / "Signed.R"
    source.write_text(
        """\
d <- data.frame(x = sinh(-2:2), y = c(2, 5, 3, 4, 8))
plot <- ggplot2::ggplot(d, ggplot2::aes(x, y)) +
  ggplot2::geom_point(colour = "#164982") + ggplot2::theme_bw() +
  ggplot2::scale_x_continuous(
    transform = AXIS_TRANSFORM,
    breaks = d$x,
    labels = c("Far negative", "Negative", "Zero", "Positive", "Far positive")
  )
""".replace("AXIS_TRANSFORM", '"asinh"' if authored else '"identity"'),
        encoding="utf-8",
    )
    rscript = _rscript_with_capture_packages()
    labels = ("Far negative", "Negative", "Zero", "Positive", "Far positive")

    def deltas(snapshot):
        ns = "{http://www.w3.org/2000/svg}"
        svg = ElementTree.fromstring(snapshot["svg"])
        positions = {
            node.text: float(node.get("x")) for node in svg.iter(ns + "text") if node.text in labels
        }
        assert positions.keys() == set(labels)
        points = [
            float(node.get("cx"))
            for node in svg.iter(ns + "circle")
            if "#164982" in node.get("style", "")
        ]
        assert points == pytest.approx([positions[label] for label in labels], abs=0.02)
        return [positions[right] - positions[left] for left, right in zip(labels, labels[1:])]

    def axis_fields(snapshot):
        return {field["prop"]: field for field in _element(snapshot, "axes_0")["editable"]}

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, source.name, rscript)
        original = _render(app, asset, [])
        axis = _element(original, "axes_0")
        fields = axis_fields(original)
        assert fields["xscale"]["value"] == ("asinh" if authored else "linear")
        assert "linear" in fields["xscale"]["options"]
        assert "asinh" in fields["xscale"]["options"]
        spacing = deltas(original)
        assert min(spacing) > 0
        if authored:
            assert max(spacing) - min(spacing) < 0.025
        else:
            assert max(spacing) - min(spacing) > 15
        limits = [-6, 6]
        changes = {"xlim": limits, "invert_x": True}
        edits = [
            {"gid": axis["gid"], "identity": axis["identity"], "prop": prop, "value": value}
            for prop, value in changes.items()
        ]
        common_edits = list(edits)
        if not authored:
            edits.append(
                {
                    "gid": axis["gid"],
                    "identity": axis["identity"],
                    "prop": "xscale",
                    "value": "asinh",
                }
            )
        edited = _render(app, asset, edits)
        assert not edited["warnings"]
        assert axis_fields(edited)["xlim"]["value"] == limits
        reversed_spacing = deltas(edited)
        assert max(reversed_spacing) < 0 and max(reversed_spacing) - min(reversed_spacing) < 0.025
        linear = _render(
            app,
            asset,
            [
                *common_edits,
                {
                    "gid": axis["gid"],
                    "identity": axis["identity"],
                    "prop": "xscale",
                    "value": "linear",
                },
            ],
        )
        assert axis_fields(linear)["xscale"]["value"] == "linear"
        assert max(deltas(linear)) - min(deltas(linear)) > 15
        assert _render(app, asset, [])["svg"] == original["svg"]
        assert _render(app, asset, edits)["svg"] == edited["svg"]
        _write_native_figure_style(app, source, "/api/layouts/SignedAsinh", asset, edited, edits)

    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, source.name, rscript)
        reopened = _render(app, asset, [])
        assert reopened["svg"] == edited["svg"]
        assert axis_fields(reopened)["xscale"]["value"] == "asinh"
        assert axis_fields(reopened)["invert_x"]["value"] is True


@pytest.mark.parametrize("faceted", [False, True], ids=["single", "facet"])
def test_reference_lines_share_stroke_controls_and_source(tmp_path, faceted):
    project = tmp_path / "Reference lines"
    project.mkdir()
    source = project / "Threshold.R"
    script = """\
data <- data.frame(x = c(1, 2, 4, 2, 3, 5), y = c(1, 4, 3, 2, 5, 1),
                   trial = rep(c("Baseline", "Repeat"), each = 3))
plot <- ggplot2::ggplot(data, ggplot2::aes(x, y)) +
  ggplot2::geom_point() +
  ggplot2::geom_hline(yintercept = 3, colour = "#9A4244", linewidth = .5) +
  ggplot2::geom_vline(xintercept = 2, colour = "#387168", linewidth = .5)
"""
    if faceted:
        script += "plot <- plot + ggplot2::facet_wrap(ggplot2::vars(trial))\n"
    source.write_text(script, encoding="utf-8")
    rscript = _rscript_with_capture_packages()
    horizontal = "layer.2.panel.1.line" if faceted else "layer.2.line"
    vertical = "layer.3.panel.1.line" if faceted else "layer.3.line"
    untouched = ["layer.2.panel.2.line", "layer.3.panel.2.line"] if faceted else []
    paint = {
        horizontal: {"linewidth": 2.1, "linestyle": "--", "color": "#572D83", "alpha": 0.6},
        vertical: {"linewidth": 1.6, "linestyle": ":", "color": "#1F6142"},
    }

    def fields(snapshot, gid):
        element = _element(snapshot, gid)
        assert element["role"] == "line"
        return {field["prop"]: field["value"] for field in element["editable"]}

    def segment(snapshot, gid):
        (path,) = _element(snapshot, gid)["geometry"]["paths"]
        return path["points"]

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, source.name, rscript)
        original = _render(app, asset, [])
        (xa, ya), (xb, yb) = segment(original, horizontal)
        assert xa < xb and ya == yb
        (xa, ya), (xb, yb) = segment(original, vertical)
        assert xa == xb and ya != yb
        patches = [
            {
                "gid": gid,
                "identity": _element(original, gid)["identity"],
                "prop": prop,
                "value": value,
            }
            for gid, properties in paint.items()
            for prop, value in properties.items()
        ]
        edited = _render(app, asset, patches)
        assert not edited["warnings"]
        for gid, properties in paint.items():
            assert properties.items() <= fields(edited, gid).items()
            assert segment(edited, gid) == segment(original, gid)
        for gid in untouched:
            assert fields(edited, gid) == fields(original, gid)
            assert segment(edited, gid) == segment(original, gid)
        assert _render(app, asset, [])["svg"] == original["svg"]
        assert _render(app, asset, patches)["svg"] == edited["svg"]
        _write_native_figure_style(app, source, "/api/layouts/Threshold", asset, edited, patches)

    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, source.name, rscript)
        reopened = _render(app, asset, [])
        assert reopened["svg"] == edited["svg"]
        for gid in paint:
            assert segment(reopened, gid) == segment(original, gid)


@pytest.mark.parametrize("mapped", [False, True], ids=["fixed", "mapped-facets"])
def test_bordered_point_markers_keep_both_paints_and_source(tmp_path, mapped):
    project = tmp_path / "Bordered markers"
    project.mkdir()
    source = project / "Markers.R"
    mapping = "ggplot2::aes(fill = series)," if mapped else 'fill = "#D8A160",'
    facets = (
        '+ ggplot2::scale_fill_manual(values = c(River = "#D8A160", Coast = "#D8A160")) '
        "+ ggplot2::facet_wrap(ggplot2::vars(trial))"
        if mapped
        else ""
    )
    source.write_text(
        f"""\
d <- expand.grid(x = c(1, 3), series = c("River", "Coast"), trial = c("Before", "After"))
d$y <- ifelse(d$series == "River", 1, 2) + d$x / 10
plot <- ggplot2::ggplot(d, ggplot2::aes(x, y)) +
  ggplot2::geom_point({mapping} shape = 22, size = 3, stroke = .7, colour = "#234D68") {facets}
""",
        encoding="utf-8",
    )
    rscript = _rscript_with_capture_packages()

    def fields(element):
        return {field["prop"]: field for field in element["editable"]}

    def polygons(result, pigment):
        return [
            node
            for node in ElementTree.fromstring(result["svg"]).iter(
                "{http://www.w3.org/2000/svg}polygon"
            )
            if pigment in node.get("style", "").upper()
        ]

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, source.name, rscript)
        original = _render(app, asset, [])
        if mapped:
            (selected,) = [
                item
                for item in original["manifest"]["elements"]
                if item["role"] == "scatter"
                and "River" in item["label"]
                and ".panel.1." in item["gid"]
                and not item["gid"].endswith(".facet")
            ]
        else:
            selected = _element(original, "layer.1.scatter")
        options = fields(selected)
        assert options["marker"]["marker_current"] == {"kind": "named", "name": "s"}
        assert options["marker"]["options"] == ["original", "o", "s", "D", "^", "v"]
        assert options["edgecolor"]["value"].upper() == "#234D68"
        assert options["linewidth"]["value"] > 0
        if mapped:
            assert "facecolor" not in options
        else:
            assert options["facecolor"]["value"].upper() == "#D8A160"
        patch = {
            "gid": selected["gid"],
            "identity": selected["identity"],
            "prop": "marker",
            "value": "v",
        }
        edited = _render(app, asset, [patch])
        assert not edited["warnings"]
        assert fields(_element(edited, selected["gid"]))["marker"]["marker_current"] == {
            "kind": "named",
            "name": "v",
        }
        assert not polygons(original, "#234D68")
        # Four River points and its guide key change. The equal-coloured Coast rows keep squares.
        triangles = polygons(edited, "#234D68")
        assert len(triangles) == (5 if mapped else 8)
        assert all("#D8A160" in node.get("style", "").upper() for node in triangles)
        patches = [patch]
        if mapped:
            (local,) = [
                item
                for item in original["manifest"]["elements"]
                if item["role"] == "scatter"
                and item["label"].endswith("River")
                and ".panel.2." in item["gid"]
                and item["gid"].endswith(".facet")
            ]
            patches.append(
                {**patch, "gid": local["gid"], "identity": local["identity"], "value": "D"}
            )
            edited = _render(app, asset, patches)
            shapes = polygons(edited, "#234D68")
            assert sorted(len(node.get("points").split()) for node in shapes) == [3, 3, 3, 4, 4]
            assert all("#D8A160" in node.get("style", "").upper() for node in shapes)
            assert _render(app, asset, patches[::-1])["svg"] == edited["svg"]
        assert _render(app, asset, [])["svg"] == original["svg"]
        assert _render(app, asset, patches)["svg"] == edited["svg"]
        _write_native_figure_style(app, source, "/api/layouts/Markers", asset, edited, patches)

    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, source.name, rscript)
        assert _render(app, asset, [])["svg"] == edited["svg"]


@pytest.mark.parametrize("horizontal", [False, True], ids=["vertical", "horizontal"])
def test_native_boxplot_components_use_shared_paint_and_keep_statistics(tmp_path, horizontal):
    project = tmp_path / "Boxes"
    project.mkdir()
    source = project / "Boxes.R"
    mapping = "value, group" if horizontal else "group, value"
    notch = "TRUE" if horizontal else "FALSE"
    source.write_text(
        """
d <- expand.grid(observation = 1:21, group = c("A", "B"), visit = c("Early", "Late"))
d$value <- sin(d$observation) + as.integer(d$group) + 2 * as.integer(d$visit)
d$value[d$observation == 21] <- d$value[d$observation == 21] + 4
"""
        + f"""
plot <- ggplot2::ggplot(d, ggplot2::aes({mapping}, fill = group)) +
  ggplot2::geom_boxplot(width = .65, staplewidth = .5, outlier.shape = 21,
    notch = {notch}, notchwidth = .35,
    outlier.fill = "#99653F", whisker.colour = "#58462C", staple.colour = "#A64632",
    median.colour = "#173A72") +
  ggplot2::facet_wrap(ggplot2::vars(visit)) +
  ggplot2::scale_fill_manual(values = c(A = "#6078A3", B = "#6078A3"))
writeLines(rlang::hash(ggplot2::ggplot_build(plot)$data), "statistics.txt")
""",
        encoding="utf-8",
    )
    rscript = _rscript_with_capture_packages()
    subprocess.run([rscript, "--vanilla", source.name], check=True, cwd=project, timeout=45)
    statistics = project / "statistics.txt"
    before = statistics.read_bytes()
    base = "layer.1.panel.2.box.2."
    changes = {
        "body": {"facecolor": "#B058A2", "edgecolor": "#774632", "linewidth": 1.8},
        "median": {"color": "#498228", "linewidth": 2.0},
        "whiskers": {"color": "#9A4E61"},
        "staples": {"color": "#665A18"},
        "outliers": {"facecolor": "#4B8794"},
    }

    def by_gid(scene):
        return {e["gid"]: e for e in scene["manifest"]["elements"]}

    def shapes(scene, colour):
        doc = ElementTree.fromstring(scene["svg"])
        return [node for node in doc.iter() if colour in node.get("style", "")]

    with sidecar_app(project, tmp_path / "hot") as app:
        asset = _run_ggplot(app, source.name, rscript)
        original = _render(app, asset, [])
        initial = by_gid(original)
        assert {base + part for part in changes} <= initial.keys()
        patches = [
            {
                "gid": base + part,
                "identity": initial[base + part]["identity"],
                "prop": prop,
                "value": value,
            }
            for part, edits in changes.items()
            for prop, value in edits.items()
        ]
        edited = _render(app, asset, patches)
        assert not edited["warnings"]
        final = by_gid(edited)
        expected_roles = {
            "body": "patch",
            "median": "line",
            "whiskers": "line",
            "staples": "line",
            "outliers": "scatter",
        }
        for part, edits in changes.items():
            gid = base + part
            assert final[gid]["role"] == expected_roles[part]
            assert (
                edits.items()
                <= {field["prop"]: field["value"] for field in final[gid]["editable"]}.items()
            )
            assert final[gid]["geometry"]["paths"] == initial[gid]["geometry"]["paths"]
        assert len(shapes(edited, "#B058A2")) == 1
        assert len(shapes(edited, "#498228")) == 1
        assert len(shapes(edited, "#9A4E61")) == 2
        assert len(shapes(edited, "#665A18")) == 2
        assert len(shapes(edited, "#4B8794")) == 1
        assert len(shapes(edited, "#6078A3")) == len(shapes(original, "#6078A3")) - 1
        for gid, element in initial.items():
            if ".box." in gid and not gid.startswith(base):
                assert final[gid] == element
        assert _render(app, asset, [])["svg"] == original["svg"]
        assert _render(app, asset, patches)["svg"] == edited["svg"]
        _write_native_figure_style(app, source, "/api/layouts/Boxes", asset, edited, patches)
    subprocess.run([rscript, "--vanilla", source.name], check=True, cwd=project, timeout=45)
    assert statistics.read_bytes() == before
    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, source.name, rscript)
        assert _render(app, asset, [])["svg"] == edited["svg"]


@pytest.mark.parametrize("horizontal", [False, True], ids=["vertical", "horizontal"])
def test_native_violin_body_preserves_density_and_quantiles(tmp_path, horizontal):
    project = tmp_path / "Violins"
    project.mkdir()
    source = project / "Densities.R"
    mapping = "value, group" if horizontal else "group, value"
    source.write_text(
        """
d <- expand.grid(observation = 1:21, group = c("A", "B"), visit = c("Early", "Late"))
d$value <- sin(d$observation) + as.integer(d$group) + 2 * as.integer(d$visit)
"""
        + f"""
plot <- ggplot2::ggplot(d, ggplot2::aes({mapping}, fill = group)) +
  ggplot2::geom_violin(quantiles = c(.25, .5, .75), quantile.linetype = 1,
    quantile.colour = "#173A72", colour = "#58462C") +
  ggplot2::facet_wrap(ggplot2::vars(visit)) +
  ggplot2::scale_fill_manual(values = c(A = "#6078A3", B = "#6078A3"))
writeLines(rlang::hash(ggplot2::ggplot_build(plot)$data), "densities.txt")
""",
        encoding="utf-8",
    )
    rscript = _rscript_with_capture_packages()
    gid = "layer.1.panel.2.violin.2.body"
    values = {"facecolor": "#B058A2", "edgecolor": "#774632", "linewidth": 1.8, "alpha": 0.6}

    def paints(scene, hex_colour):
        return [
            ElementTree.tostring(node)
            for node in ElementTree.fromstring(scene["svg"]).iter()
            if hex_colour in node.get("style", "")
        ]

    with sidecar_app(project, tmp_path / "hot") as app:
        asset = _run_ggplot(app, source.name, rscript)
        stats = (project / "densities.txt").read_bytes()
        original = _render(app, asset, [])
        elements = {e["gid"]: e for e in original["manifest"]["elements"]}
        assert gid in elements
        body = elements[gid]
        assert body["role"] == "patch"
        edits = [
            {"gid": gid, "identity": body["identity"], "prop": prop, "value": value}
            for prop, value in values.items()
        ]
        edited = _render(app, asset, edits)
        assert not edited["warnings"]
        changed = {e["gid"]: e for e in edited["manifest"]["elements"]}
        assert (
            values.items()
            <= {prop["prop"]: prop["value"] for prop in changed[gid]["editable"]}.items()
        )
        assert changed[gid]["geometry"]["paths"] == body["geometry"]["paths"]
        for other, item in elements.items():
            if other != gid and ".violin." in other:
                assert changed[other] == item
        assert len(paints(edited, "#B058A2")) == len(paints(edited, "#774632")) == 1
        assert len(paints(edited, "#6078A3")) == len(paints(original, "#6078A3")) - 1
        assert len(paints(original, "#173A72")) == 12
        assert paints(edited, "#173A72") == paints(original, "#173A72")
        assert _render(app, asset, [])["svg"] == original["svg"]
        assert _render(app, asset, edits)["svg"] == edited["svg"]
        _write_native_figure_style(app, source, "/api/layouts/Violins", asset, edited, edits)
    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, source.name, rscript)
        assert _render(app, asset, [])["svg"] == edited["svg"]
        assert (project / "densities.txt").read_bytes() == stats


@pytest.mark.parametrize(
    ("horizontal", "faceted"),
    [(False, False), (True, False), (True, True)],
    ids=["vertical", "horizontal", "facet-free-x"],
)
def test_statistical_layers_share_axis_scale_and_keep_native_geometry(
    tmp_path, horizontal, faceted
):
    project = tmp_path / "Statistical views"
    project.mkdir()
    source = project / "Densities.R"
    mapping = "value, group" if horizontal else "group, value"
    axis = "x" if horizontal else "y"
    axis_gid = "axes_2" if faceted else "axes_0"
    panel = ".panel.2" if faceted else ""
    box = f"layer.2{panel}.box.2"
    violin = f"layer.1{panel}.violin.2.body"
    visits = 'c("Early", "Late")' if faceted else '"Early"'
    facet = '+ ggplot2::facet_wrap(ggplot2::vars(visit), scales = "free_x")' if faceted else ""
    selected_panel = 2 if faceted else 1
    source.write_text(
        f"""
d <- expand.grid(observation = 1:21, group = c("A", "B"), visit = {visits})
d$value <- (sin(d$observation) + as.integer(d$group)) / 2 + 2.5 + as.integer(d$visit)/2
d$value[d$observation == 21] <- d$value[d$observation == 21] + 4
original <- ggplot2::ggplot(d, ggplot2::aes({mapping})) +
  ggplot2::geom_violin(fill = "#98AFC1") +
  ggplot2::geom_boxplot(notch = TRUE, width = .3, outlier.shape = 21) {facet}
plot <- original
stats <- ggplot2::ggplot_build(original)$data[[2L]]
stats <- stats[stats$PANEL == {selected_panel}, , drop = FALSE]
jsonlite::write_json(list(median = stats[["{"xmiddle" if horizontal else "middle"}"]][[2L]],
                         outlier = stats$outliers[[2L]][[1L]],
                         fingerprint = rlang::hash(ggplot2::ggplot_build(original)$data)),
                     "stats.json", auto_unbox = TRUE, digits = NA)
""",
        encoding="utf-8",
    )
    rscript = _rscript_with_capture_packages()
    view = {
        f"{axis}lim": [2, 10],
        f"{axis}scale": "log",
        f"invert_{axis}": True,
    }
    expected = {
        axis_gid: view,
        violin: {"facecolor": "#B058A2"},
        box + ".median": {"color": "#4B8794"},
    }

    def by_gid(scene):
        return {e["gid"]: e for e in scene["manifest"]["elements"]}

    with sidecar_app(project, tmp_path / "hot") as app:
        asset = _run_ggplot(app, source.name, rscript)
        stats = json.loads((project / "stats.json").read_text(encoding="utf-8"))
        original = _render(app, asset, [])
        fields = by_gid(original)
        assert set(view) <= {f["prop"] for f in fields[axis_gid]["editable"]}
        patches = [
            {"gid": gid, "identity": fields[gid]["identity"], "prop": prop, "value": value}
            for gid, props in expected.items()
            for prop, value in props.items()
        ]
        edited = _render(app, asset, patches)
        assert not edited["warnings"]
        result = by_gid(edited)
        axes = result[axis_gid]
        active = {f["prop"]: f["value"] for f in axes["editable"]}
        assert {key: active[key] for key in view} == view
        if faceted:
            before = {f["prop"]: f["value"] for f in fields["axes_1"]["editable"]}
            after = {f["prop"]: f["value"] for f in result["axes_1"]["editable"]}
            assert {key: before[key] for key in view} == {key: after[key] for key in view}
        assert "#B058A2" in edited["svg"] and "#4B8794" in edited["svg"]
        left, top, width, height = axes["bbox"]
        coordinate = 0 if horizontal else 1

        def screen(value):
            inside = math.log10(value / 2) / math.log10(10 / 2)
            return left + width * (1 - inside) if horizontal else top + height * inside

        median = result[box + ".median"]["geometry"]["paths"][0]["points"]
        assert [p[coordinate] for p in median] == pytest.approx(
            [screen(stats["median"])] * 2, abs=0.0001
        )
        scatter = result[box + ".outliers"]["bbox"]
        assert scatter[coordinate] + scatter[coordinate + 2] / 2 == pytest.approx(
            screen(stats["outlier"]), abs=0.001
        )
        assert _render(app, asset, [])["svg"] == original["svg"]
        assert _render(app, asset, patches)["svg"] == edited["svg"]
        _write_native_figure_style(
            app, source, "/api/layouts/Statistical_views", asset, edited, patches
        )
    with sidecar_app(project, tmp_path / "cold") as app:
        fresh = _render(app, _run_ggplot(app, source.name, rscript), [])
        assert fresh["svg"] == edited["svg"]
        assert json.loads((project / "stats.json").read_text(encoding="utf-8")) == stats


def test_boxplot_log_domain_uses_drawn_notches(tmp_path):
    project = tmp_path / "Notch domain"
    project.mkdir()
    rscript = _rscript_with_capture_packages()
    with sidecar_app(project, tmp_path / "hot") as app:
        for script, notch in (("Plain.R", "FALSE"), ("Notched.R", "TRUE")):
            (project / script).write_text(
                f"""
d <- data.frame(group = rep(c("Left", "Right"), each = 5L),
                value = rep(c(.01, .02, .31, 1.1, 1.4), 2L))
plot <- ggplot2::ggplot(d, ggplot2::aes(group, value)) +
  ggplot2::geom_boxplot(notch = {notch})
stopifnot(all(ggplot2::ggplot_build(plot)$data[[1L]]$notchlower < 0))
""",
                encoding="utf-8",
            )
            asset = _run_ggplot(app, script, rscript)
            elements = _render(app, asset, [])["manifest"]["elements"]
            axes = next(element for element in elements if element["gid"] == "axes_0")
            modes = next(field for field in axes["editable"] if field["prop"] == "yscale")
            assert ("log" in modes["options"]) == (notch == "FALSE")


@pytest.mark.parametrize("faceted", [False, True], ids=["single", "facet"])
def test_curve_markers_reuse_line_controls_and_source(tmp_path, faceted):
    from matplotlib.markers import MarkerStyle

    project = tmp_path / "Curve markers"
    project.mkdir()
    source = project / "Curves.R"
    data = """\
series <- data.frame(x = c(1, 2, 4, 8, 1, 2, 4, 8), y = c(1, 4, 3, 2, 2, 5, 2, 3),
                     trial = rep(c("Baseline", "Repeat"), each = 4))
plot <- ggplot2::ggplot(series, ggplot2::aes(x, y, group = trial)) +
  ggplot2::geom_line(colour = "#234D68", linewidth = .6) +
  ggplot2::geom_point(colour = "#387168", size = 2)
"""
    if faceted:
        data += "plot <- plot + ggplot2::facet_wrap(ggplot2::vars(trial))\n"
    source.write_text(data, encoding="utf-8")
    rscript = _rscript_with_capture_packages()
    gid = "layer.1.panel.1.line" if faceted else "layer.1.line"
    untouched = "layer.1.panel.2.line" if faceted else None
    values = {
        "marker": "D",
        "markersize": 9,
        "markerfacecolor": "#D8A160",
        "markeredgecolor": "#572D83",
        "linewidth": 1.8,
    }

    def fields(scene, target):
        return {field["prop"]: field["value"] for field in _element(scene, target)["editable"]}

    def symbols(scene):
        root = ElementTree.fromstring(scene["svg"])
        return [
            node
            for node in root.iter("{http://www.w3.org/2000/svg}polygon")
            if {"#D8A160", "#572D83"} <= set(re.findall(r"#[0-9A-Fa-f]{6}", node.get("style", "")))
        ]

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, source.name, rscript)
        original = _render(app, asset, [])
        target = _element(original, gid)
        assert fields(original, gid)["marker"] == "None"
        paths = target["geometry"]["paths"]
        assert not symbols(original)
        patches = [
            {"gid": gid, "identity": target["identity"], "prop": prop, "value": value}
            for prop, value in values.items()
        ]
        edited = _render(app, asset, patches)
        assert not edited["warnings"]
        assert values.items() <= fields(edited, gid).items()
        assert _element(edited, gid)["geometry"]["paths"] == paths
        marks = symbols(edited)
        assert len(marks) == (4 if faceted else 8)
        assert all(len(mark.get("points", "").split()) == 4 for mark in marks)
        width_pt = edited["manifest"]["size_mm"][0] * 72 / 25.4
        height_pt = edited["manifest"]["size_mm"][1] * 72 / 25.4
        mpl = MarkerStyle(values["marker"])
        mpl_vertices = mpl.get_path().transformed(mpl.get_transform()).get_extents()
        marker_size = [
            mpl_vertices.width * values["markersize"],
            mpl_vertices.height * values["markersize"],
        ]
        centres = []
        for mark in marks:
            vertices = [
                tuple(map(float, vertex.split(","))) for vertex in mark.get("points").split()
            ]
            assert [max(axis) - min(axis) for axis in zip(*vertices, strict=True)] == pytest.approx(
                marker_size, abs=0.02
            )
            centres.append([sum(point[i] for point in vertices) / 4 for i in (0, 1)])
        observed = sorted(centres)
        expected = sorted(
            [x * width_pt, y * height_pt] for path in paths for x, y in path["points"]
        )
        for actual, intended in zip(observed, expected, strict=True):
            assert actual == pytest.approx(intended, abs=0.025)
        assert "#387168" in edited["svg"]
        if untouched:
            assert _element(edited, untouched) == _element(original, untouched)
        assert _render(app, asset, [])["svg"] == original["svg"]
        assert _render(app, asset, patches)["svg"] == edited["svg"]
        _write_native_figure_style(app, source, "/api/layouts/CurveMarkers", asset, edited, patches)
    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, source.name, rscript)
        reopened = _render(app, asset, [])
        assert reopened["svg"] == edited["svg"]
        assert values.items() <= fields(reopened, gid).items()
        assert _element(reopened, gid)["geometry"]["paths"] == paths


def test_mapped_curve_markers_follow_category_facet_and_guide(tmp_path):
    project = tmp_path / "Mapped markers"
    project.mkdir()
    source = project / "Curves.R"
    source.write_text(
        """\
d <- expand.grid(x = 1:4, cohort = c("A", "B"), visit = c("Early", "Late"))
d$y <- d$x ^ 1.1 + 1.7 * as.integer(d$cohort) + as.integer(d$visit)
plot <- ggplot2::ggplot(d, ggplot2::aes(x, y, colour = cohort)) +
  ggplot2::geom_line() + ggplot2::facet_wrap(ggplot2::vars(visit)) +
  ggplot2::scale_colour_manual(values = c(A = "#283D65", B = "#283D65"))
""",
        encoding="utf-8",
    )
    rscript = _rscript_with_capture_packages()
    shared = "layer.1.line.group.2"
    local = "layer.1.panel.2.line.group.2"
    other = "layer.1.line.group.1"
    early = "layer.1.panel.1.line.group.2"
    shared_values = {
        "marker": "D",
        "markersize": 7,
        "markerfacecolor": "#D8A160",
        "markeredgecolor": "#572D83",
    }
    local_values = {"markerfacecolor": "#4B8A6C", "markersize": 11}

    def markers(view, fill):
        root = ElementTree.fromstring(view["svg"])
        return [
            node
            for node in root.iter("{http://www.w3.org/2000/svg}polygon")
            if f"fill: {fill};" in node.get("style", "") and "#572D83" in node.get("style", "")
        ]

    def values(view, gid):
        return {field["prop"]: field["value"] for field in _element(view, gid)["editable"]}

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, source.name, rscript)
        original = _render(app, asset, [])
        assert values(original, shared)["marker"] == "None"
        patches = [
            {
                "gid": gid,
                "identity": _element(original, gid)["identity"],
                "prop": prop,
                "value": value,
            }
            for gid, ed in ((shared, shared_values), (local, local_values))
            for prop, value in ed.items()
        ]
        edited = _render(app, asset, patches)
        assert shared_values.items() <= values(edited, shared).items()
        assert (shared_values | local_values).items() <= values(edited, local).items()
        assert len(markers(edited, "#4B8A6C")) == 4
        assert len(markers(edited, "#D8A160")) == 5  # 4 vertices in Early and the guide key.
        assert _element(edited, other) == _element(original, other)
        for gid in (local, early):
            assert (
                _element(edited, gid)["geometry"]["paths"]
                == _element(original, gid)["geometry"]["paths"]
            )
        assert _render(app, asset, [])["svg"] == original["svg"]
        assert _render(app, asset, patches)["svg"] == edited["svg"]
        _write_native_figure_style(
            app, source, "/api/layouts/MappedMarkers", asset, edited, patches
        )
    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, source.name, rscript)
        reopened = _render(app, asset, [])
        assert reopened["svg"] == edited["svg"]
        assert (shared_values | local_values).items() <= values(reopened, local).items()


@pytest.mark.parametrize("faceted", [False, True], ids=["single", "facet"])
def test_native_segments_share_stroke_controls_and_source(tmp_path, faceted):
    project = tmp_path / "Segment strokes"
    project.mkdir()
    source = project / "Stroke.R"
    script = """\
dots <- data.frame(x = c(1, 2, 4, 2, 3, 5), y = c(1, 4, 3, 2, 5, 1),
                   trial = rep(c("Baseline", "Repeat"), each = 3))
plot <- ggplot2::ggplot(dots, ggplot2::aes(x, y)) +
  ggplot2::geom_point() +
  ggplot2::geom_segment(ggplot2::aes(xend = x + 0.3, yend = y + 0.5),
                        colour = "#9A4244", linewidth = 0.5) +
  ggplot2::geom_segment(ggplot2::aes(xend = x - 0.4, yend = y + 0.3),
                        arrow = grid::arrow(length = grid::unit(2, "mm")),
                        colour = "#387168", linewidth = 0.5)
"""
    if faceted:
        script += "plot <- plot + ggplot2::facet_wrap(ggplot2::vars(trial))\n"
    source.write_text(script, encoding="utf-8")
    rscript = _rscript_with_capture_packages()
    target = "layer.2.panel.1.line" if faceted else "layer.2.line"
    sibling = "layer.2.panel.2.line" if faceted else None
    values = {"linewidth": 2.1, "linestyle": "--", "color": "#572D83", "alpha": 0.6}

    def fields(snapshot, gid):
        element = _element(snapshot, gid)
        assert element["role"] == "line"
        return {field["prop"]: field["value"] for field in element["editable"]}

    def segment_paths(snapshot, gid):
        return _element(snapshot, gid)["geometry"]["paths"]

    with sidecar_app(project, tmp_path / "warm") as app:
        asset = _run_ggplot(app, source.name, rscript)
        original = _render(app, asset, [])
        paths = segment_paths(original, target)
        assert len(paths) == (3 if faceted else 6)
        assert all(a != c and b != d for path in paths for (a, b), (c, d) in [path["points"]])
        assert all(
            not item["gid"].startswith("layer.3") for item in original["manifest"]["elements"]
        )
        patches = [
            {
                "gid": target,
                "identity": _element(original, target)["identity"],
                "prop": prop,
                "value": value,
            }
            for prop, value in values.items()
        ]
        edited = _render(app, asset, patches)
        assert not edited["warnings"]
        assert values.items() <= fields(edited, target).items()
        assert segment_paths(edited, target) == paths
        assert "#572D83" in edited["svg"]
        assert "#387168" in edited["svg"]
        if sibling:
            assert fields(edited, sibling) == fields(original, sibling)
            assert segment_paths(edited, sibling) == segment_paths(original, sibling)
        assert _render(app, asset, [])["svg"] == original["svg"]
        assert _render(app, asset, patches)["svg"] == edited["svg"]
        _write_native_figure_style(app, source, "/api/layouts/Segments", asset, edited, patches)

    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, source.name, rscript)
        reopened = _render(app, asset, [])
        assert reopened["svg"] == edited["svg"]
        assert segment_paths(reopened, target) == paths


@pytest.mark.parametrize("mapped", [False, True], ids=["fixed", "same-fill-categories"])
def test_density_fill_reuses_range_controls_and_preserves_estimate(tmp_path, mapped):
    project = tmp_path / "Density"
    project.mkdir()
    script = project / "Density.R"
    geom = 'ggplot2::geom_density(n = 64, colour = "#77488B", fill = "#184C77")'
    if mapped:
        geom = """\
ggplot2::geom_density(ggplot2::aes(fill = batch), n = 64, colour = NA, alpha = .7) +
  ggplot2::scale_fill_manual(values = c(A = "#184C77", B = "#184C77"))
"""
    script.write_text(
        """
d <- expand.grid(index = 1:21, batch = c("A", "B"), window = c("Early", "Late"))
d$x <- cos(d$index * 0.48) + as.integer(d$batch) * 0.4 + as.integer(d$window)
plot <- ggplot2::ggplot(d, ggplot2::aes(x)) +
  ggplot2::facet_wrap(ggplot2::vars(window)) +
"""
        + geom
        + '\nwriteLines(rlang::hash(ggplot2::ggplot_build(plot)$data), "estimated.txt")\n',
        encoding="utf-8",
    )
    rscript = _rscript_with_capture_packages()
    subprocess.run([rscript, "--vanilla", script.name], check=True, cwd=project, timeout=45)
    estimated = project / "estimated.txt"
    original_estimate = estimated.read_bytes()
    gid = "layer.1.panel.2.ribbon" + (".group.2" if mapped else "")
    prop, value = ("alpha", 0.36) if mapped else ("facecolor", "#D65148")

    def paint(view, tag, color):
        return [
            node.attrib
            for node in ElementTree.fromstring(view["svg"]).iter()
            if node.tag.endswith("}" + tag) and color in node.get("style", "")
        ]

    def field(element):
        return next(field["value"] for field in element["editable"] if field["prop"] == prop)

    with sidecar_app(project, tmp_path / "hot") as app:
        asset = _run_ggplot(app, script.name, rscript)
        original = _render(app, asset, [])
        target = _element(original, gid)
        assert target["role"] == "fill" and field(target) != value
        paths = target["geometry"]["paths"]
        assert all(path["closed"] and len(path["points"]) >= 64 for path in paths)
        patch = [{"gid": gid, "identity": target["identity"], "prop": prop, "value": value}]
        edited = _render(app, asset, patch)
        assert field(_element(edited, gid)) == value
        assert _element(edited, gid)["geometry"]["paths"] == paths
        neighbors = [
            e["gid"]
            for e in original["manifest"]["elements"]
            if e["role"] == "fill" and e["gid"] != gid
        ]
        assert neighbors
        assert all(_element(edited, peer) == _element(original, peer) for peer in neighbors)
        if mapped:
            fills = paint(edited, "polygon", "#184C77")
            assert sum("fill-opacity: 0.36" in fill["style"] for fill in fills) == 1
        else:
            assert len(paint(edited, "polygon", "#D65148")) == 1
            outlines = paint(original, "polyline", "#77488B")
            assert outlines and outlines == paint(edited, "polyline", "#77488B")

        axes = _element(edited, "axes_2")
        reverse = {
            "gid": axes["gid"],
            "identity": axes["identity"],
            "prop": "invert_x",
            "value": True,
        }
        reflected = _render(app, asset, [*patch, reverse])
        assert not reflected["warnings"]
        reflected_paths = _element(reflected, gid)["geometry"]["paths"]
        for old, new in zip(paths, reflected_paths, strict=True):
            old_x, old_y = zip(*old["points"], strict=True)
            new_x, new_y = zip(*new["points"], strict=True)
            assert new_y == pytest.approx(old_y, abs=0.0004)
            # Reversal mirrors the same density vertices, including both ends of the filled baseline.
            relative = [x - old_x[0] for x in old_x]
            assert [new_x[0] - x for x in new_x] == pytest.approx(relative, abs=0.0004)
        assert _render(app, asset, [])["svg"] == original["svg"]
        _write_native_figure_style(app, script, "/api/layouts/Density", asset, edited, patch)
    subprocess.run([rscript, "--vanilla", script.name], check=True, cwd=project, timeout=45)
    assert estimated.read_bytes() == original_estimate
    with sidecar_app(project, tmp_path / "cold") as app:
        asset = _run_ggplot(app, script.name, rscript)
        assert _render(app, asset, [])["svg"] == edited["svg"]


def _assert_iris_marks(elements, gids, observations, xlim, *, edited):
    axes = elements["axes_0"]
    assert next(f["value"] for f in axes["editable"] if f["prop"] == "xlim") == xlim
    left, top, width, height = axes["bbox"]
    ymin, ymax = 0.6, 8.1
    for i, (gid, rows) in enumerate(zip(gids, observations, strict=True)):
        paths = elements[gid]["geometry"]["paths"]
        assert len(rows) == len(paths) == 50
        for path, (x, y) in zip(paths, rows, strict=True):
            xs, ys = zip(*path["points"], strict=True)
            square = len(set(xs)) == len(set(ys)) == 2
            assert path["closed"] and square == (edited and i == 1)
            cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
            assert (cx - left) / width == pytest.approx(
                (x - xlim[0]) / (xlim[1] - xlim[0]), abs=1e-4
            )
            assert (cy - top) / height == pytest.approx((ymax - y) / (ymax - ymin), abs=1e-4)


def test_origin_and_ggplot_iris_share_axis_and_marker_edits(tmp_path):
    """Exercise the same point, axis, fit, band and legend edits on two real sources."""
    rscript = _rscript_with_capture_packages()
    library = subprocess.check_output(
        [rscript, "--vanilla", "-e", 'cat(enc2utf8(dirname(find.package("ggplot2"))))'],
        encoding="utf-8",
        timeout=45,
    )
    project = tmp_path / "iris"
    project.mkdir()
    (project / "Iris.R").write_text(
        """library(ggplot2)
plot <- ggplot(iris, aes(Sepal.Length, Petal.Length)) + geom_point(aes(colour = Species)) +
  geom_smooth(method = "lm", formula = y ~ x, n = 100, colour = "#3F3F3F",
              fill = "#808000", alpha = .15) +
  scale_colour_manual(values = c("#3B6EA8", "#C44E52", "#4C9A6A")) +
  coord_cartesian(xlim = c(4.2, 8.05), ylim = c(.6, 8.1), expand = FALSE)
""",
        encoding="utf-8",
    )
    source = Path(__file__).parent / "fixtures" / "origin" / "iris.opju"
    with sidecar_app(project, tmp_path / "session") as app:
        r_asset = _run_ggplot(app, "Iris.R", rscript, library=library)
        request = urllib.request.Request(
            app.base + "/api/assets/import?name=Iris.opju",
            data=source.read_bytes(),
            headers={**app.auth, "Content-Type": "application/octet-stream"},
        )
        with urllib.request.urlopen(request, timeout=120) as response:
            imported = json.load(response)
        panel = imported["imported_chart"]
        model = panel["chart"]["model"]
        columns = model["dataset"]["columns"]
        groups = [s for s in model["series"] if s["kind"] == "scatter"]
        assert len(groups) == 3
        observations = [
            [
                (x, y)
                for x, y in zip(columns[s["x"]], columns[s["y"]], strict=True)
                if x is not None and y is not None
            ]
            for s in groups
        ]

        def render(source_args, patches):
            _, result = app.call(
                "/api/engine/render",
                {**source_args, "patches": patches, "inline_svg": True},
                timeout=120,
            )
            assert not result.get("warnings") and not result.get("unrestored")
            return {e["gid"]: e for e in result["manifest"]["elements"]}, result["svg"]

        for source_args, gids, fit, band, caption, ticks, defaults in (
            (
                {"id": r_asset},
                [f"layer.1.scatter.group.{i}" for i in (1, 2, 3)],
                "layer.2.line",
                "layer.2.ribbon",
                "legend.right.1.entry.3.2",
                "axis.x.bottom.ticks",
                [],
            ),
            (
                {"id": imported["id"], "chart": panel["chart"]},
                [f"axes_0.lines_{i}" for i in (0, 1, 2)],
                "axes_0.lines_5",
                "axes_0.fill_0",
                "axes_0.legend.texts_1",
                "axes_0.xticks",
                panel["overrides"],
            ),
        ):
            original, before = render(source_args, defaults)
            changes = []
            for gid, prop, value in [
                ("axes_0", "xlim", [4, 9]),
                (ticks, "weight", "bold"),
                (ticks, "style", "italic"),
                (gids[1], "marker", "s"),
                (fit, "linewidth", 4.0),
                (fit, "color", "#A82354"),
                (band, "alpha", 0.6),
                (band, "facecolor", "#129987"),
                (caption, "color", "#4C177B"),
            ]:
                edit = {"gid": gid, "prop": prop, "value": value}
                if "identity" in original[gid]:
                    edit["identity"] = original[gid]["identity"]
                changes.append(edit)
            _assert_iris_marks(original, gids, observations, [4.2, 8.05], edited=False)
            changed, after = render(source_args, [*defaults, *changes])
            _assert_iris_marks(changed, gids, observations, [4, 9], edited=True)
            for edit in changes:
                fields = {f["prop"]: f.get("value") for f in changed[edit["gid"]]["editable"]}
                value = fields[edit["prop"]]
                if edit["prop"] in {"color", "facecolor"}:
                    value = value.upper()
                assert value == edit["value"]
            paths = []
            captions = []
            rightmost_tick = []
            for node in ElementTree.fromstring(after).iter():
                tag = node.tag.rsplit("}", 1)[-1]
                declarations = [
                    d.split(":", 1) for d in node.get("style", "").split(";") if ":" in d
                ]
                paint = {k.strip(): v.strip().lower() for k, v in declarations}
                if tag in {"path", "polygon", "polyline"}:
                    paths.append(paint)
                elif tag == "text" and "".join(node.itertext()).strip().casefold() == "versicolor":
                    captions.append(paint.get("fill"))
                elif tag == "text" and "".join(node.itertext()).strip() in ("9", "9.0"):
                    # This label appears only after extending the horizontal range.
                    rightmost_tick.append((paint.get("font-weight"), paint.get("font-style")))
            assert rightmost_tick in ([("bold", "italic")], [("700", "italic")])
            assert "#4c177b" not in before.lower() and captions == ["#4c177b"]
            # Both SVG view boxes are in physical points. Verify the actual painted pen and fill.
            assert any(
                p.get("stroke") == "#a82354" and float(p["stroke-width"]) == 4 for p in paths
            )
            assert any(
                p.get("fill") == "#129987" and float(p["fill-opacity"]) == 0.6 for p in paths
            )


# ---- canvas style font names reach native R figures (ADR 0224 revision, #2902) ----

TNR = "Times New Roman"
FONT_R_PLOT = """
rows <- data.frame(x = 1:5, y = c(1, 2, 4, 3, 5), g = rep(c("a", "b"), c(3, 2)))
plot <- ggplot2::ggplot(rows, ggplot2::aes(x, y)) + ggplot2::geom_line() +
  ggplot2::labs(title = "Growth", x = "time (h)", y = "OD600") + ggplot2::theme_classic(base_size = 7)
"""
FONT_MPL_SCRIPT = MPL_SCRIPT.replace(
    'plt.rcParams["pdf.fonttype"] = 42',
    'plt.rcParams["pdf.fonttype"] = 42\n    plt.rcParams["font.family"] = "Times New Roman"',
)
FONT_ROLES = {"title", "axis_label", "ticks"}


def _library():
    return os.environ.get("TAVOTTO_TEST_R_LIBRARY") or None


def _font_overrides(manifest, family):
    return [
        {"gid": el["gid"], "identity": el.get("identity"), "prop": "fontfamily", "value": family}
        for el in manifest["elements"]
        if el["role"] in FONT_ROLES and any(f["prop"] == "fontfamily" for f in el["editable"])
    ]


def _pdf_font_names(path):
    with pymupdf.open(path) as pdf:
        return {re.sub(r"^[A-Z]{6}\+", "", font[3]) for page in pdf for font in page.get_fonts()}


@pytest.mark.skipif(
    sys.platform not in {"darwin", "win32"}, reason="needs a system Times New Roman"
)
def test_canvas_font_name_gives_one_font_in_the_mixed_pdf(tmp_path):
    project = tmp_path / "Fonts"
    project.mkdir()
    (project / "growth.R").write_text(FONT_R_PLOT, encoding="utf-8")
    (project / "mpl_response.py").write_text(FONT_MPL_SCRIPT, encoding="utf-8")
    with sidecar_app(project, tmp_path / "hot") as app:
        figure = _run_ggplot(app, "growth.R", _rscript_with_capture_packages(), _library())
        registry = app.call("/api/registry/probe", {"script": "mpl_response.py"}, timeout=120)[1]
        (mpl,) = [item for item in registry["descriptors"] if item["stem"] == "Signal"]
        baseline = _render(app, figure, [])
        family_field = next(
            f
            for el in baseline["manifest"]["elements"]
            if el["role"] == "title"
            for f in el["editable"]
            if f["prop"] == "fontfamily"
        )
        assert family_field["installed_family"] is True
        edits = _font_overrides(baseline["manifest"], TNR)
        assert len(edits) == 5  # title, two axis titles, two tick groups
        styled = _render(app, figure, edits)
        assert styled["warnings"] == []
        field = next(
            f
            for el in styled["manifest"]["elements"]
            if el["role"] == "title"
            for f in el["editable"]
            if f["prop"] == "fontfamily"
        )
        assert field["value"] == TNR and field["resolved_family"] == TNR
        assert field["drawn_family"] == TNR
        assert (
            family_field["drawn_family"] != TNR
        )  # the generic default resolves to the system's own family
        assert "Times New Roman" in styled["svg"]
        w, h = styled["manifest"]["size_mm"]
        mpl_original = _render(app, mpl["asset_id"], [])
        mw, mh = mpl_original["manifest"]["size_mm"]
        r_panel = {**_panel("r", figure, 10 + mw, edits, native_width=w), "h": h, "nativeH": h}
        mpl_panel = {
            **_panel("mpl", mpl["asset_id"], 5, [], native_width=mw),
            "h": mh,
            "nativeH": mh,
        }
        doc = {
            "schema": 3,
            "project": {"id": "font-names", "name": "Fonts"},
            "activeCanvasId": "main",
            "canvases": [
                {
                    "id": "main",
                    "name": "Main",
                    "schema": 2,
                    "page": {"w": mw + w + 15, "h": max(h, mh) + 10},
                    "objects": [r_panel, mpl_panel],
                    "guides": [],
                }
            ],
        }
        assert app.call("/api/layouts/Fonts?target=project", doc)[1]["ok"]
        saved = app.call("/api/layouts/Fonts")[1]
        pdf = _export_files(app, _canvas_export_request(saved, "Fonts"))["pdf"]
        names = _pdf_font_names(pdf)
        assert names == {"TimesNewRomanPSMT"}, names
        # same document with no font override: the R figure still draws Helvetica / Times,
        # so the single-font result above is produced by the mapping, not by the page.
        r_panel["overrides"] = []
        assert app.call("/api/layouts/Fonts?target=project", doc)[1]["ok"]
        plain = _export_files(
            app, _canvas_export_request(app.call("/api/layouts/Fonts")[1], "Plain")
        )["pdf"]
        assert len(_pdf_font_names(plain)) > 1


def test_unavailable_font_name_keeps_the_element_and_does_not_fail_the_render(tmp_path):
    project = tmp_path / "Missing font"
    project.mkdir()
    (project / "growth.R").write_text(FONT_R_PLOT, encoding="utf-8")
    with sidecar_app(project, tmp_path / "hot") as app:
        figure = _run_ggplot(app, "growth.R", _rscript_with_capture_packages(), _library())
        baseline = _render(app, figure, [])
        edits = _font_overrides(baseline["manifest"], "Tavotto Missing Face 9000")
        changed = _render(app, figure, edits)
        assert changed["svg"] == baseline["svg"]
        assert changed["warnings"] == ["native_font_unavailable: Tavotto Missing Face 9000"]
        assert all(
            f["value"] != "Tavotto Missing Face 9000"
            for el in changed["manifest"]["elements"]
            for f in el["editable"]
            if f["prop"] == "fontfamily"
        )
        # Export is a second entry for the same edit: the PDF is drawn without the face too,
        # so the export result has to say so (not only the render response). The original-scope
        # export re-executes through the worker (a saved canvas replays its stored snapshot).
        _, exported = app.call(
            "/api/export",
            {
                "scope": "original",
                "filename": "Missing",
                "formats": ["pdf"],
                "original": {"figure_id": figure, "source_kind": "vector", "overrides": edits},
            },
        )
        assert exported["status"] == "done", exported
        assert any(
            "native_font_unavailable: Tavotto Missing Face 9000" in note
            for note in exported["warnings"]
        ), exported["warnings"]


# ---- legend title and entries follow the canvas style font (ADR 0224 revision, #2902) ----

FONT_LEGEND_R_PLOT = """
rows <- data.frame(x = 1:6, y = c(1, 2, 4, 3, 5, 6), g = rep(c("Control", "Treated"), 3))
plot <- ggplot2::ggplot(rows, ggplot2::aes(x, y, colour = g)) + ggplot2::geom_point() +
  ggplot2::labs(title = "Growth", x = "time (h)", y = "OD600", colour = "Group") +
  ggplot2::theme_classic(base_size = 7)
"""


def _legend_overrides(manifest, **props):
    return [
        {"gid": el["gid"], "identity": el.get("identity"), "prop": prop, "value": value}
        for el in manifest["elements"]
        if el["role"] == "legend_text" and el["gid"].startswith("legend.")
        for prop, value in props.items()
    ]


def _inside(inner, outer, slack=1e-6):
    x, y, w, h = inner
    ox, oy, ow, oh = outer
    return (
        x >= ox - slack
        and y >= oy - slack
        and x + w <= ox + ow + slack
        and y + h <= oy + oh + slack
    )


def _apart(a, b):
    return (
        a[0] + a[2] <= b[0] + 1e-6
        or b[0] + b[2] <= a[0] + 1e-6
        or a[1] + a[3] <= b[1] + 1e-6
        or b[1] + b[3] <= a[1] + 1e-6
    )


def _by_prop(element):
    return {f["prop"]: f for f in element["editable"]}


def _legend_layout(result):
    elements = {el["gid"]: el for el in result["manifest"]["elements"]}
    return elements, elements["legend.right"], elements["axes_0"]


def test_legend_font_size_lays_the_legend_out_again(tmp_path):
    project = tmp_path / "Legend"
    project.mkdir()
    (project / "growth.R").write_text(FONT_LEGEND_R_PLOT, encoding="utf-8")
    with sidecar_app(project, tmp_path / "hot") as app:
        figure = _run_ggplot(app, "growth.R", _rscript_with_capture_packages(), _library())
        base = _render(app, figure, [])
        before, box, axes = _legend_layout(base)
        title_fields = _by_prop(before["legend.right.1.title"])
        assert {"fontsize", "fontfamily"} <= set(title_fields)
        assert title_fields["fontfamily"]["installed_family"] is True
        edits = _legend_overrides(base["manifest"], fontsize=12)
        assert len(edits) == 3  # the title and two entries
        styled = _render(app, figure, edits)
        assert styled["warnings"] == []
        after, new_box, new_axes = _legend_layout(styled)
        for gid in ("legend.right.1.title", "legend.right.1.entry.1.2", "legend.right.1.entry.3.2"):
            assert _by_prop(after[gid])["fontsize"]["value"] == 12
            assert _by_prop(after[gid])["fontsize"]["value_original"] == pytest.approx(
                _by_prop(before[gid])["fontsize"]["value"]
            )
            assert _inside(after[gid]["bbox"], new_box["bbox"])
        # bigger text makes a bigger legend; the panel gives way instead of being covered
        assert new_box["bbox"][2] > box["bbox"][2] and new_box["bbox"][3] > box["bbox"][3]
        assert new_axes["bbox"][2] < axes["bbox"][2]
        assert _apart(new_box["bbox"], new_axes["bbox"])
        assert _inside(new_box["bbox"], [0, 0, 1, 1])
        # columns, order and the em-based spacing stay what the figure had
        old, new = _by_prop(box), _by_prop(new_box)
        assert set(old) == set(new)
        for name, field in old.items():
            if isinstance(field["value"], float):
                assert new[name]["value"] == pytest.approx(field["value"], rel=1e-6), name
            else:
                assert new[name]["value"] == field["value"], name
        assert _render(app, figure, [])["svg"] == base["svg"]


def test_legend_entry_weight_and_style_stay_on_the_addressed_entry(tmp_path):
    project = tmp_path / "Legend"
    project.mkdir()
    (project / "growth.R").write_text(FONT_LEGEND_R_PLOT, encoding="utf-8")
    with sidecar_app(project, tmp_path / "hot") as app:
        figure = _run_ggplot(app, "growth.R", _rscript_with_capture_packages(), _library())
        manifest = _render(app, figure, [])["manifest"]
        entry_one, entry_two = "legend.right.1.entry.1.2", "legend.right.1.entry.3.2"
        edits = [
            {"gid": el["gid"], "identity": el.get("identity"), "prop": prop, "value": value}
            for el in manifest["elements"]
            for gid, prop, value in (
                (entry_one, "weight", "bold"),
                (entry_two, "style", "italic"),
            )
            if el["gid"] == gid
        ]
        assert len(edits) == 2
        styled = _render(app, figure, edits)
        fields = _legend_layout(styled)[0]
        assert _by_prop(fields[entry_one])["weight"]["value"] == "bold"
        assert _by_prop(fields[entry_one])["style"]["value"] == "normal"
        assert _by_prop(fields[entry_two])["style"]["value"] == "italic"
        assert _by_prop(fields[entry_two])["weight"]["value"] == "normal"
        assert _by_prop(fields["legend.right.1.title"])["weight"]["value"] == "normal"


def _mixed_legend_pdf(app, figure, mpl_asset, edits, name):
    result = _render(app, figure, edits)
    w, h = result["manifest"]["size_mm"]
    mpl_original = _render(app, mpl_asset, [])
    mw, mh = mpl_original["manifest"]["size_mm"]
    r_panel = {**_panel("r", figure, 10 + mw, edits, native_width=w), "h": h, "nativeH": h}
    mpl_panel = {**_panel("mpl", mpl_asset, 5, [], native_width=mw), "h": mh, "nativeH": mh}
    doc = {
        "schema": 3,
        "project": {"id": "legend-fonts", "name": "Legend"},
        "activeCanvasId": "main",
        "canvases": [
            {
                "id": "main",
                "name": "Main",
                "schema": 2,
                "page": {"w": mw + w + 15, "h": max(h, mh) + 10},
                "objects": [r_panel, mpl_panel],
                "guides": [],
            }
        ],
    }
    assert app.call("/api/layouts/Legend?target=project", doc)[1]["ok"]
    saved = app.call("/api/layouts/Legend")[1]
    return _pdf_font_names(_export_files(app, _canvas_export_request(saved, name))["pdf"])


@pytest.mark.skipif(
    sys.platform not in {"darwin", "win32"}, reason="needs a system Times New Roman"
)
def test_legend_font_name_keeps_the_mixed_pdf_to_one_font_set(tmp_path):
    project = tmp_path / "Legend"
    project.mkdir()
    (project / "growth.R").write_text(FONT_LEGEND_R_PLOT, encoding="utf-8")
    (project / "mpl_response.py").write_text(FONT_MPL_SCRIPT, encoding="utf-8")
    with sidecar_app(project, tmp_path / "hot") as app:
        figure = _run_ggplot(app, "growth.R", _rscript_with_capture_packages(), _library())
        registry = app.call("/api/registry/probe", {"script": "mpl_response.py"}, timeout=120)[1]
        (mpl,) = [item for item in registry["descriptors"] if item["stem"] == "Signal"]
        manifest = _render(app, figure, [])["manifest"]
        legend = _legend_overrides(manifest, fontfamily=TNR)
        assert len(legend) == 3
        edits = _font_overrides(manifest, TNR) + legend
        # without the legend entries the R figure still draws a second font set
        partial = _mixed_legend_pdf(
            app, figure, mpl["asset_id"], _font_overrides(manifest, TNR), "Partial"
        )
        assert len(partial) > 1, partial
        assert _mixed_legend_pdf(app, figure, mpl["asset_id"], edits, "Regular") == {
            "TimesNewRomanPSMT"
        }
        bold = [
            *edits,
            *[
                {
                    "gid": el["gid"],
                    "identity": el.get("identity"),
                    "prop": "weight",
                    "value": "bold",
                }
                for el in manifest["elements"]
                if el["gid"] == "legend.right.1.title"
            ],
        ]
        styled = _render(app, figure, bold)
        title = _by_prop(_legend_layout(styled)[0]["legend.right.1.title"])
        assert title["weight"]["value"] == "bold" and title["fontfamily"]["drawn_family"] == TNR
        names = _mixed_legend_pdf(app, figure, mpl["asset_id"], bold, "Bold")
        assert names == {"TimesNewRomanPSMT", "TimesNewRomanPS-BoldMT"}, names
