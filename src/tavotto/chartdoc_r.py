"""R (ggplot2) source for chart documents: run the script, fill the draft, write the copy.

The draft holds chart-model sections plus ``overrides``. Sizes and styles come from
the theme and the gtable; where text and legend keys must land comes from R's own
drawing of the same figure. ``calibrate`` turns those landing points into padding
and offsets by rendering the draft, so no measured number is written down here.
Figures this format cannot express are refused, never approximated.
"""

from __future__ import annotations

import copy
import functools
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET

from tavotto import chartrender, svgscene
from tavotto.engine import chartpage, chartprofile, rlocate

_R = Path(__file__).parent / "resources" / "chart_r"
_SVG = "{http://www.w3.org/2000/svg}"


class Refusal(ValueError):
    """The figure or the edit cannot be expressed; the message says why."""


def _need(condition, reason):
    if not condition:
        raise Refusal(reason)


def _run(script: Path, work: Path, home: str = "") -> dict:
    rscript = rlocate.find_rscript()
    _need(rscript, "没有找到 R")
    done = subprocess.run(
        [rscript, str(_R / "r_chart.R"), str(script), str(work)],
        capture_output=True,
        text=True,
        timeout=120,
        env=dict(os.environ, LANG="en_US.UTF-8", TAVOTTO_SCRIPT_DIR=home),
    )
    result = work / "r.json"
    _need(done.returncode == 0 and result.exists(), "R 脚本没有运行成功：" + done.stderr[-600:])
    facts = json.loads(result.read_text(encoding="utf-8"))
    _need("refuse" not in facts, facts.get("refuse"))
    return facts


def _numbers(text):
    return [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", text)]


def _style(node, name):
    found = re.search(rf"(?<![\w-]){name}: *(#[0-9a-fA-F]{{6}}|none|[\d.]+)", node.get("style", ""))
    return found and found[1].upper()


def _box(node):
    """(x0, y0, x1, y1) of a rectangle written as <rect> or as a four-point path."""
    if node.tag == _SVG + "rect":
        x0, y0 = float(node.get("x", "0")), float(node.get("y", "0"))
        w, h = node.get("width", "0"), node.get("height", "0")
        if w.endswith("%") or h.endswith("%"):
            return None
        return x0, y0, x0 + float(w.rstrip("pt")), y0 + float(h.rstrip("pt"))
    values = _numbers(node.get("d", ""))
    if len(values) != 8:
        return None
    return min(values[0::2]), min(values[1::2]), max(values[0::2]), max(values[1::2])


def _default_stroke(root):
    """svglite strokes whatever does not say otherwise in black, from its style sheet."""
    return "#000000" if any(n.get("class") == "svglite" for n in root) else None


def _defined(root) -> set:
    """Nodes that only define shapes or clip areas and are not drawn themselves."""
    hidden = (_SVG + "defs", _SVG + "clipPath")
    return {n for d in root.iter() if d.tag in hidden for n in d.iter()}


def segments(svg: str, legend_left: float) -> list:
    """Every straight axis-parallel stroke: (colour, direction, position, from, to, width).

    Covers grid lines, panel border, axis lines and tick marks of both drawings.
    """
    root = ET.fromstring(svg.encode("utf-8"))
    shapes = {n.get("id"): n for n in root.iter(_SVG + "path") if n.get("id")}
    defined = _defined(root)
    default = _default_stroke(root)
    found = []

    def add(node, points, shift=(0.0, 0.0)):
        x0, y0, x1, y1 = (v + shift[i % 2] for i, v in enumerate(points))
        color = _style(node, "stroke") or default
        if color in (None, "NONE") or min(x0, x1) >= legend_left:
            return
        width = float(_style(node, "stroke-width") or 0.75)
        if abs(y0 - y1) < 1e-3:
            found.append((color, "y", y0, min(x0, x1), max(x0, x1), width))
        elif abs(x0 - x1) < 1e-3:
            found.append((color, "x", x0, min(y0, y1), max(y0, y1), width))

    for node in root.iter():
        if node in defined:
            continue
        if node.tag == _SVG + "use":
            shape = shapes.get((node.get("{http://www.w3.org/1999/xlink}href") or "")[1:])
            ends = _numbers(shape.get("d", "")) if shape is not None else []
            if len(ends) == 4:
                add(node, ends, (float(node.get("x", "0")), float(node.get("y", "0"))))
        elif node.tag == _SVG + "line":
            add(node, [float(node.get(k)) for k in ("x1", "y1", "x2", "y2")])
        elif node.tag in (_SVG + "polyline", _SVG + "path"):
            ends = _numbers(node.get("points") or node.get("d") or "")
            if len(ends) == 4:
                add(node, ends)
        elif node.tag == _SVG + "rect" and _style(node, "fill") in (None, "NONE"):
            box = _box(node)
            if box and box[0] > 0:  # the page's own outline is not part of the axes
                x0, y0, x1, y1 = box
                for side in (
                    (x0, y0, x1, y0),
                    (x0, y1, x1, y1),
                    (x0, y0, x0, y1),
                    (x1, y0, x1, y1),
                ):
                    add(node, side)
    return found


def background(svg: str, panel) -> str:
    """The colour filling the plotting area (white when nothing fills it)."""
    color = "#FFFFFF"
    for node in ET.fromstring(svg.encode("utf-8")).iter():
        if node.tag not in (_SVG + "rect", _SVG + "path"):
            continue
        fill, box = _style(node, "fill"), _box(node)
        if fill and fill != "NONE" and box and max(abs(a - b) for a, b in zip(box, panel)) < 0.5:
            color = fill
    return color


def landmarks(svg: str, legend_left: float, fills) -> dict:
    """Where the texts and legend keys of one drawing sit (top-left origin, pt)."""
    root = ET.fromstring(svg.encode("utf-8"))
    texts, keys, bars = [], {}, []
    for node in root.iter():
        if node.tag == _SVG + "text":
            at = re.search(r"translate\(([-\d.]+)[ ,]+([-\d.]+)\)", node.get("transform", ""))
            x, y = (node.get("x"), node.get("y")) if node.get("x") else at.groups()
            style = node.get("style", "")
            family = re.search(r"""font-family: *["']?([^"';,]+)""", style) or re.search(
                r"""font:[^;]*?[\d.]+px +["']?([^"';,]+)""", style
            )
            size = re.search(r"font(?:-size)?:[^;]*?([\d.]+)px", style)
            fill = re.search(r"fill: *(#[0-9a-fA-F]{6})", style)
            texts.append(
                dict(
                    text="".join(node.itertext()).strip(),
                    x=float(x),
                    y=float(y),
                    family=family[1] if family else None,
                    size=float(size[1]) if size else None,
                    color=fill[1].upper() if fill else "#000000",
                )
            )
        elif node.tag in (_SVG + "rect", _SVG + "path"):
            fill = re.search(r"fill: *(#[0-9a-fA-F]{6})", node.get("style", ""))
            if not fill or fill[1].upper() not in fills:
                continue
            if node.tag == _SVG + "rect":
                x0, y0 = float(node.get("x")), float(node.get("y"))
                x1, y1 = x0 + float(node.get("width")), y0 + float(node.get("height"))
            else:
                values = _numbers(node.get("d", ""))
                x0, x1 = min(values[0::2]), max(values[0::2])
                y0, y1 = min(values[1::2]), max(values[1::2])
            if x0 >= legend_left:
                keys[fill[1].upper()] = (x0, y0, x1, y1)
            else:
                edge = _style(node, "stroke") or _default_stroke(root)
                bars.append((fill[1].upper(), x0, y0, x1, y1, edge if edge != "NONE" else None))
    return dict(texts=texts, keys=keys, bars=sorted(bars))


def _corners(panel: dict) -> tuple:
    return panel["x0"], panel["y0"], panel["x1"], panel["y1"]


def _inside(mark, box):
    return box and box["x0"] <= mark["x"] <= box["x1"] and box["y0"] <= mark["y"] <= box["y1"]


def _find(marks, box, text):
    found = [m for m in marks["texts"] if m["text"] == text and (box is None or _inside(m, box))]
    _need(len(found) == 1, f"R 画的图里认不准文字“{text}”")
    return found[0]


def _legend_rows(marks: dict, box: dict, facts: dict):
    """(title mark or None, rows, key height) as R drew them, rows top to bottom.

    Levels are told apart by key colour and texts by where they sit, so labels may
    repeat, read like the title or be listed in any order.
    """
    cell_w = facts["legend_key"]["width"]
    rows = []
    for level, color in enumerate(facts["fills"], 1):
        _need(color in marks["keys"], "图例认不出来")
        # R grows a key to the height of a taller label; the colour box sits the
        # same distance inside it on every side, so read the height off the drawing.
        x0, y0, x1, y1 = marks["keys"][color]
        cell_h = y1 - y0 + cell_w - (x1 - x0)
        x0, y0, x1, y1 = marks["keys"][color]
        left, top = (x0 + x1 - cell_w) / 2, (y0 + y1 - cell_h) / 2
        rows.append(dict(level=level, color=color, key=(x0, y0, x1, y1), x=left, y=top))
    rows.sort(key=lambda r: r["y"])
    _need(max(r["x"] for r in rows) - min(r["x"] for r in rows) < 0.5, "暂不支持多列图例")
    texts = [m for m in marks["texts"] if _inside(m, box)]
    title = [m for m in texts if m["y"] < rows[0]["y"]]
    _need(len(title) <= 1, "暂不支持多行图例标题")
    taken = len(title)
    for row in rows:
        own = [
            m
            for m in texts
            if row["y"] <= m["y"] <= row["y"] + cell_h and m["x"] > row["x"] + cell_w
        ]
        _need(len(own) <= 1, "暂不支持多行图例文字")
        row["text"] = own[0] if own else None
        taken += len(own)
    _need(taken == len(texts), "暂不支持多行图例文字")
    return (title[0] if title else None), rows, cell_h


def _paint(svg: str, left: float) -> list:
    """Visible boxes in the legend area: (fill, outline, x0, y0, x1, y1).

    Covers key backgrounds, keys and a legend's own box.
    """
    root = ET.fromstring(svg.encode("utf-8"))
    default, hidden = _default_stroke(root), _defined(root)
    found = []
    for node in root.iter():
        if node in hidden or node.tag not in (_SVG + "rect", _SVG + "path"):
            continue
        box = _box(node)
        if not box or box[0] < left:
            continue
        fill, stroke = _style(node, "fill"), _style(node, "stroke") or default
        fill = "" if fill in (None, "NONE", "#FFFFFF") else fill
        stroke = "" if stroke in (None, "NONE") else stroke
        if fill or stroke:
            found.append((fill, stroke, *box))
    return sorted(found)


def draft(script: Path) -> tuple[dict, dict]:
    """(facts read from R, draft built from them)."""
    script = Path(script).resolve()
    with tempfile.TemporaryDirectory() as tmp:
        facts = _run(script, Path(tmp))
        source = (Path(tmp) / "source.svg").read_text(encoding="utf-8")
    return facts, build(facts, source)


def build(facts: dict, source: str) -> dict:
    cells, panel = facts["cells"], facts["cells"]["panel"]
    legend = cells.get("legend")
    levels = facts["levels"]
    # The cell edge and a legend's own box share a coordinate up to rounding.
    legend_left = legend["x0"] - 0.5 if legend else float("inf")
    marks = landmarks(source, legend_left, set(facts["fills"]))
    colors = set(facts["fills"]) | {b["fill"] for b in facts["bars"] if b.get("fill")}
    drawn = landmarks(source, legend_left, colors)["bars"]
    family = next((m["family"] for m in marks["texts"] if m["family"]), None)
    _need(len({m["family"] for m in marks["texts"]}) <= 1, "暂不支持一张图里混用字体")
    rect = [panel["x0"], panel["y0"], panel["x1"] - panel["x0"], panel["y1"] - panel["y0"]]
    positions, categories = facts["positions"], facts["category_labels"]

    named = {"x": [{"value": v, "label": t} for v, t in zip(positions, categories)]}
    named["y"] = [{"value": v, "label": t} for v, t in zip(facts["y_major"], facts["y_labels"])]
    axes = dict(
        id="panel",
        rect=rect,
        kind="numeric",
        xlim=facts["xlim"],
        ylim=facts["ylim"],
        xscale="linear",
        yscale="linear",
        invert_x=False,
        invert_y=False,
        xlabel=facts["xlabel"],
        ylabel=facts["ylabel"],
        named_ticks=named,
        data_on_top=True,
        gridlines={k: v for k, v in facts["grid"].items() if v},
        tick_marks={
            f"{d}_major": dict(
                direction="out", near=True, far=False, width=t["width"], color=t["color"]
            )
            for d, t in facts["ticks"].items()
            if t
        },
    )
    if facts["background"] not in (None, "none"):
        axes["background"] = {"color": facts["background"], "alpha": 1}

    overrides = []

    def put(gid, **values):
        # The manifest reports lengths to two places; ask for what can be read back.
        # Steps are in data units and must keep their digits.
        overrides.extend(
            dict(
                gid=gid,
                prop=k,
                value=round(v, 2) if isinstance(v, float) and k != "minor_step" else v,
            )
            for k, v in values.items()
        )

    # Frame: ggplot draws none unless the theme has a border or axis lines.
    for side, line in (
        ("top", facts["border"]),
        ("right", facts["border"]),
        ("bottom", facts["border"] or facts["axis_line"]["x"]),
        ("left", facts["border"] or facts["axis_line"]["y"]),
    ):
        put("axes_0", **{f"spine_{side}": bool(line)})
        if line:
            put(
                "axes_0",
                **{f"spine_{side}_color": line["color"], f"spine_{side}_linewidth": line["width"]},
            )
    for dim in ("x", "y"):
        label, tick = facts["text"][f"tick_{dim}"], facts["ticks"][dim]
        gid = f"axes_0.{dim}ticks"
        put(gid, fontsize=label["size"], color=label["color"])
        if tick:
            put(gid, direction="out", length=tick["length"], width=tick["width"])
            put(gid, mark_color=tick["color"])
        else:
            put(gid, length=0.0)
        # Only the ticks R shows; the named labels alone would leave the automatic ones.
        put(gid, major_mode="fixed", major_values=positions if dim == "x" else facts["y_major"])
    for dim in ("x", "y"):
        if facts[f"{dim}label"]:
            title = facts["text"][f"title_{dim}"]
            put(f"axes_0.{dim}label", fontsize=title["size"], color=title["color"])
    minor = sorted(facts["y_minor"])
    if "y_minor" in axes["gridlines"] and len(minor) > 1:
        steps = [b - a for a, b in zip(minor, minor[1:])]
        _need(max(steps) - min(steps) < 1e-9 * max(steps), "暂不支持不等距的次网格")
        put("axes_0.yticks", minor_visible=True, minor_mode="step", minor_step=steps[0])
        put("axes_0.yticks", minor_length=0.0)

    names = [""] * len(levels)
    if levels:
        _need(legend and facts["legend_key"], "图例认不出来")
        for row in _legend_rows(marks, legend, facts)[1]:
            names[row["level"] - 1] = row["text"]["text"] if row["text"] else ""
    columns, metadata, series = {}, {}, []
    for index, color in enumerate(facts["fills"], 1):
        bars = sorted((b for b in facts["bars"] if b["level"] == index), key=lambda b: b["x"])
        _need(bars, "图例里有一组没有柱子")
        _need(len({round(b["width"], 9) for b in bars}) == 1, "暂不支持同组里柱宽不一")
        key = f"g{index}"
        for at, bar in enumerate(bars):
            gid = f"axes_0.barseries_{index - 1}.bar_{at}"
            if bar.get("fill"):
                put(gid, facecolor=bar["fill"])
            if bar.get("edge"):
                put(gid, edgecolor=bar["edge"], linewidth=bar["edge_width"])
        columns[f"x_{key}"] = [b["x"] for b in bars]
        columns[f"value_{key}"] = [b["value"] for b in bars]
        metadata[f"value_{key}"] = {"label": facts["ylabel"] or "value", "result": True}
        series.append(
            dict(
                id=key,
                kind="bar",
                axes="panel",
                node=key,
                x=f"x_{key}",
                y=f"value_{key}",
                style=dict(
                    facecolor=color,
                    edgecolor="none",
                    linewidth=0,
                    bar_width=bars[0]["width"],
                    label=names[index - 1] if levels else "",
                ),
            )
        )

    targets = {}
    for dim, labels, along, sign in (("x", categories, "x", 1), ("y", facts["y_labels"], "y", -1)):
        drawn_ticks = sorted(
            (m for m in marks["texts"] if _inside(m, cells[f"axis_{dim}"])),
            key=lambda m: sign * m[along],
        )
        _need([m["text"] for m in drawn_ticks] == list(labels), "暂不支持多行或重排的刻度字")
        targets[f"tick_{dim}"] = drawn_ticks
    for dim, box in (("x", "xlab"), ("y", "ylab")):
        if facts[f"{dim}label"]:
            targets[f"title_{dim}"] = _find(marks, cells[box], facts[f"{dim}label"])

    legends = []
    if levels:
        _need(legend and len(marks["keys"]) == len(levels), "图例认不出来")
        title, rows, cell_h = _legend_rows(marks, legend, facts)
        size = facts["text"]["legend"]["size"]
        cell_w = facts["legend_key"]["width"]
        first = rows[0]
        pitch = rows[1]["y"] - first["y"] if len(rows) > 1 else cell_h
        labelled = next((r for r in rows if r["text"]), None)
        pad = labelled["text"]["x"] - first["x"] - cell_w if labelled else 0.0
        x0, y0, x1, y1 = first["key"]
        backing = [
            f
            for f in _paint(source, legend_left)
            if f[0] and abs(f[4] - f[2] - cell_w) < 0.1 and abs(f[5] - f[3] - cell_h) < 0.1
        ]
        spacing = (pitch - cell_h) / size
        legends.append(
            dict(
                id="main",
                axes="panel",
                node="legend",
                rect=[first["x"], first["y"], legend["x1"] - first["x"], pitch * len(rows)],
                anchor="upper left",
                # matplotlib: box = size * handle_height - 0.35 * size * (handle_height - 0.7)
                handle_height=(cell_h / size - 0.245) / 0.65,
                title_align="left",
                title_gap=spacing,
                key_background=dict(
                    color=backing[0][0] if backing else "none",
                    rise=0.0,
                    inset=max(0.0, (cell_w - (x1 - x0)) / 2 / size),
                ),
                entries=[
                    dict(index=i, series=f"g{r['level']}", label=names[r["level"] - 1])
                    for i, r in enumerate(rows)
                ],
            )
        )
        put(
            "axes_0.legend",
            frameon=False,
            fontsize=size,
            borderpad=0.0,
            handlelength=cell_w / size,
            handletextpad=pad / size,
            labelspacing=spacing,
        )
        if title:
            put(
                "axes_0.legend",
                title=title["text"],
                title_fontsize=facts["text"]["legend_title"]["size"],
            )
            targets["legend_title"] = title
        targets["key"] = first["key"]
        targets["key_color"] = first["color"]
        targets["key_label"] = first["text"]
        if len(rows) > 1:
            targets["last_key"] = dict(box=rows[-1]["key"], color=rows[-1]["color"])

    # A legend rebuild re-samples the series, so lay the legend out before any
    # single bar is painted: R's legend does not follow one painted bar.
    overrides.sort(key=lambda o: o["gid"] != "axes_0.legend")
    return dict(
        page=facts["page"],
        default_fontfamily=family,
        axes=[axes],
        series=series,
        dataset={"columns": columns},
        column_metadata=metadata,
        legends=legends,
        overrides=overrides,
        targets=targets,
        source_texts=marks["texts"],
        source_keys=marks["keys"],
        panel=panel,
        legend_size=facts["text"]["legend"]["size"] if levels else None,
        source_bars=drawn,
        source_paint=_paint(source, legend_left),
        source_segments=segments(source, legend_left),
        source_background=background(source, _corners(panel)),
    )


TOLERANCE_PT = 0.5


def calibrate(found: dict, render, passes: int = 3) -> dict:
    """Fit padding and offsets by drawing: ``render(draft) -> svg``.

    This is an automatic fit, not a formula. The result is checked by ``verify``.
    """
    result = copy.deepcopy(found)
    targets, axes = result["targets"], result["axes"][0]
    pad = axes.setdefault("tick_label_pad", {"x": 3.0, "y": 3.0})
    titles = {"title_x": "xlabel_tick_clearance", "title_y": "left_ylabel_layout"}
    for name, key in titles.items():
        if name in targets:
            axes[key] = {"outward": 1, "inward": 0, "offset_pt": [0.0, 0.0]}
    for _ in range(passes):
        marks = landmarks(
            render(result),
            result["legends"][0]["rect"][0] - 1 if result["legends"] else float("inf"),
            {s["style"]["facecolor"] for s in result["series"]},
        )

        def ours(target):
            same = [m for m in marks["texts"] if m["text"] == target["text"]]
            _need(same, f"渲染结果里缺文字“{target['text']}”")
            return min(same, key=lambda m: abs(m["x"] - target["x"]) + abs(m["y"] - target["y"]))

        first_x, first_y = targets["tick_x"][0], targets["tick_y"][0]
        pad["x"] += first_x["y"] - ours(first_x)["y"]
        pad["y"] += ours(first_y)["x"] - first_y["x"]
        for name, key in titles.items():
            if name in targets:
                got, want = ours(targets[name]), targets[name]
                offset = axes[key]["offset_pt"]
                index, axis = (1, "y") if name == "title_x" else (0, "x")
                offset[index] += want[axis] - got[axis]
        if "key" in targets:
            first = marks["keys"].get(targets["key_color"])
            _need(first, "渲染结果里缺图例色块")
            entry, moved = result["legends"][0], 0.0
            if "legend_title" in targets:
                want, got = targets["legend_title"], ours(targets["legend_title"])
                moved = (targets["key"][1] - want["y"]) - (first[1] - got["y"])
                entry["title_gap"] += moved / found["legend_size"]
            # ggplot centres a label beside its key; match that by raising the key.
            raised, label = 0.0, targets.get("key_label")
            if label:
                got = ours(label)
                raised = (label["y"] - targets["key"][1]) - (got["y"] - first[1])
                entry["key_background"]["rise"] += raised / found["legend_size"]
            entry["rect"][1] += targets["key"][1] - first[1] - moved + raised
        if "last_key" in targets:
            # A label taller than its key makes matplotlib's row taller than the key,
            # so fit the row spacing to the distance R drew between first and last key.
            last, rows = targets["last_key"], len(result["legends"][0]["entries"])
            drawn = marks["keys"].get(last["color"])
            _need(drawn, "渲染结果里缺图例色块")
            drift = (last["box"][1] - targets["key"][1]) - (drawn[1] - first[1])
            spacing = next(
                o
                for o in result["overrides"]
                if o["gid"] == "axes_0.legend" and o["prop"] == "labelspacing"
            )
            fitted = spacing["value"] + drift / (rows - 1) / found["legend_size"]
            spacing["value"] = round(fitted, 3)  # the manifest reads back 3 places
    return result


def _place(bar):
    return bar[1], bar[2]


def verify(found: dict, svg: str) -> list[str]:
    """Differences from R's drawing: texts, legend keys, bars, straight strokes, background."""
    keys = found["source_keys"]
    left = found["legends"][0]["rect"][0] - 1 if found["legends"] else float("inf")
    marks = landmarks(svg, left, set(keys))
    ours = landmarks(svg, float("inf"), set())["texts"]
    wrong = []
    for want in found["source_texts"]:
        same = [t for t in ours if t["text"] == want["text"]]
        if not same:
            wrong.append(f"缺文字“{want['text']}”")
            continue
        got = min(same, key=lambda t: abs(t["x"] - want["x"]) + abs(t["y"] - want["y"]))
        off = max(abs(got["x"] - want["x"]), abs(got["y"] - want["y"]))
        if off > TOLERANCE_PT:
            wrong.append(f"“{want['text']}”位置差 {off:.2f} pt")
        for key, name in (("family", "字体"), ("color", "颜色")):
            if want[key] and str(got[key]).lower() != str(want[key]).lower():
                wrong.append(f"“{want['text']}”{name}是 {got[key]}，R 是 {want[key]}")
        if abs(got["size"] - want["size"]) > 0.05:
            wrong.append(f"“{want['text']}”字号是 {got['size']}，R 是 {want['size']}")
    if len(ours) != len(found["source_texts"]):
        wrong.append(f"文字条数 {len(ours)}，R 是 {len(found['source_texts'])}")
    theirs, mine = found["source_paint"], _paint(svg, left)
    if len(theirs) != len(mine) or any(
        a[:2] != b[:2] or max(abs(x - y) for x, y in zip(a[2:], b[2:])) > TOLERANCE_PT
        for a, b in zip(theirs, mine)
    ):
        wrong.append("图例的底色、描边或色块对不上")
    for color, box in keys.items():
        got = marks["keys"].get(color)
        if not got or max(abs(a - b) for a, b in zip(got, box)) > TOLERANCE_PT:
            wrong.append(f"图例色块 {color} 对不上")
    bars = found["source_bars"]
    got = landmarks(svg, left, {b[0] for b in bars})["bars"]
    if len(got) != len(bars) or any(
        (a[0], a[5]) != (b[0], b[5])
        or max(abs(x - y) for x, y in zip(a[1:5], b[1:5])) > TOLERANCE_PT
        for a, b in zip(sorted(bars, key=_place), sorted(got, key=_place))
    ):
        wrong.append("柱子的位置、大小、填充色或描边色对不上")

    def alike(a, b):
        return (
            a[:2] == b[:2]
            and max(abs(x - y) for x, y in zip(a[2:5], b[2:5])) <= TOLERANCE_PT
            and abs(a[5] - b[5]) <= 0.1
        )

    theirs, mine = found["source_segments"], segments(svg, left)
    for one, other, name in ((theirs, mine, "少画"), (mine, theirs, "多画")):
        missed = [a for a in one if not any(alike(a, b) for b in other)]
        if missed:
            colors = "、".join(sorted({m[0] for m in missed}))
            wrong.append(f"网格线、边框、轴线或刻度线{name} {len(missed)} 条（{colors}）")
    paper = background(svg, _corners(found["panel"]))
    if paper != found["source_background"]:
        wrong.append(f"绘图区底色是 {paper}，R 是 {found['source_background']}")
    return wrong


def _parts(found: dict, engine: dict) -> dict:
    width, height = found["page"]["width_pt"], found["page"]["height_pt"]
    names = ["panel", *(s["id"] for s in found["series"])]
    names += ["legend"] if found["legends"] else []
    nodes = "".join(f'<g id="{n}"><rect width="1" height="1" fill="none"/></g>' for n in names)
    root = ET.fromstring(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}pt" height="{height}pt" '
        f'viewBox="0 0 {width} {height}">{nodes}</svg>'
    )
    entries = [{"object": f"series:{s['id']}", "node": s["id"]} for s in found["series"]]
    entries.append({"object": "axes:panel", "node": "panel"})
    family = found["default_fontfamily"]
    scene, chart, overrides, _ = chartpage.bound_page(
        root,
        engine,
        found["axes"],
        found["series"],
        found["dataset"],
        entries,
        found["overrides"],
        [],
        legends=found["legends"],
        metric_compatible_fonts=True,
        column_metadata=found["column_metadata"],
        **({"default_fontfamily": family} if family else {}),
    )
    return {"scene": scene, "chart": chart, "overrides": overrides}


def _render(folder: Path, parts: dict) -> str:
    scene = parts["scene"]
    inventory = svgscene.scene_inventory(scene)
    svg, _ = chartrender.compose_declared(
        scene,
        parts["chart"]["model"],
        parts["chart"]["binding"],
        chartrender.source_frame(scene, inventory),
        chartprofile.NATIVE_PROFILE,
        parts["overrides"],
        scaffold=functools.partial(chartrender.scaffold, folder),
    )
    return svg.decode("utf-8")


def _notices(texts: list) -> list[str]:
    """What the user should know about a picture that did open."""
    from matplotlib import font_manager

    missing = []
    for family in sorted({t["family"] for t in texts if t["family"]}):
        try:
            font_manager.findfont(
                font_manager.FontProperties(family=[family]), fallback_to_default=False
            )
        except ValueError:
            missing.append(family)
    # Positions still follow R's anchors, which do not depend on the glyph widths.
    return [
        f"本机画图找不到字体“{family}”，文字改用其他字体显示，字形和宽度可能与原图略有差别"
        for family in missing
    ]


def open_source(path: Path, engine: dict) -> dict:
    """The parts of a chart document for one script; refuses what does not match R."""
    _, found = draft(Path(path))
    with tempfile.TemporaryDirectory() as tmp:
        render = functools.partial(lambda folder, d: _render(folder, _parts(d, engine)), Path(tmp))
        fitted = calibrate(found, render)
        wrong = verify(fitted, render(fitted))
    _need(not wrong, "画出来和 R 原图对不上：" + "；".join(wrong))
    return {**_parts(fitted, engine), "notices": _notices(found["source_texts"])}


_PRINT = re.compile(r"^\s*print\(\s*([A-Za-z.][A-Za-z0-9._]*)\s*\)\s*(#.*)?$")
_BAR = re.compile(r"axes_0\.barseries_(\d+)(?:\.bar_(\d+))?")


def _facts(script: Path) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        return _run(script, Path(tmp))


def plan(document: dict, view: dict) -> list[dict]:
    """One write-back record for every edit the user made."""
    source = document["source"]
    facts = _facts(Path(source["path"]))
    records = []
    # Data is not an override: without this record a changed value would silently not be written.
    columns = document["chart"]["model"]["dataset"]["columns"]
    for level in range(1, len(facts["fills"]) + 1):
        bars = sorted((b for b in facts["bars"] if b["level"] == level), key=lambda b: b["x"])
        was, now = [b["value"] for b in bars], columns[f"value_g{level}"]
        if was != now:
            records.append(
                dict(
                    source={"path": source["path"], "sha256": source["sha256"]},
                    object=f"series:g{level}",
                    prop="data",
                    before=was,
                    after=now,
                    locators=[],
                    affected=[f"axes_0.barseries_{level - 1}"],
                    writable=False,
                    reason="R 脚本里的数据本次不能改写",
                )
            )
    for edit in document["overrides"]:
        record = dict(
            source={"path": source["path"], "sha256": source["sha256"]},
            object=edit["gid"],
            prop=edit["prop"],
            before=view["before"].get(edit["gid"], {}).get(edit["prop"]),
            after=edit["value"],
            locators=[],
            affected=[edit["gid"]],
            writable=False,
            reason="",
        )
        records.append(record)
        at, value = _BAR.fullmatch(edit["gid"]), edit["value"]
        if not at or edit["prop"] not in ("facecolor", "edgecolor"):
            record["reason"] = "本次只支持把柱的填充色和描边色写回 R 脚本"
            continue
        if not (isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", value)):
            record["reason"] = "颜色写法认不出来"
            continue
        level = int(at[1]) + 1
        bars = sorted((b for b in facts["bars"] if b["level"] == level), key=lambda b: b["x"])
        if at[2] is not None:  # one bar; without it, the whole group
            bars = bars[int(at[2]) : int(at[2]) + 1]
        if not bars:
            record["reason"] = "脚本里找不到这根柱"
            continue
        if edit["prop"] == "edgecolor" and not all(bar.get("edge_width") for bar in bars):
            record["reason"] = "柱子现在没有描边，只改描边颜色在画面上看不到，写进脚本却会画出描边"
            continue
        record["locators"] = [
            dict(
                category=facts["categories"][bar["category"] - 1],
                group=facts["levels"][level - 1] if facts["levels"] else None,
            )
            for bar in bars
        ]
        if at[2] is None:
            record["affected"] += [f"{edit['gid']}.bar_{i}" for i in range(len(bars))]
        record["writable"] = True
    return records


def _literal(value) -> str:
    return "NULL" if value is None else json.dumps(value, ensure_ascii=False)


def write(document: dict, records: list[dict], out_path: Path) -> None:
    """Copy the script and add one call per record just before its closing ``print``."""
    script = Path(document["source"]["path"])
    lines = script.read_text(encoding="utf-8").split("\n")
    code = [i for i, t in enumerate(lines) if t.strip() and not t.lstrip().startswith("#")]
    printed = _PRINT.match(lines[code[-1]]) if code else None
    _need(printed, "脚本的最后一句需要是 print(图对象)")
    _need(records, "没有要写回的修改")
    name = printed[1]
    calls = []
    for record in records:
        column = "fill" if record["prop"] == "facecolor" else "colour"
        group = record["locators"][0]["group"]
        # A whole group's fill also recolours its legend key, so it changes the scale.
        if ".bar_" not in record["object"] and column == "fill" and group is not None:
            calls.append(
                f"{name} <- tavotto_group({name}, group = {_literal(group)}, "
                f'fill = "{record["after"]}")'
            )
            continue
        calls += [
            f"{name} <- tavotto_bar({name}, category = {_literal(where['category'])}, "
            f'group = {_literal(where["group"])}, {column} = "{record["after"]}")'
            for where in record["locators"]
        ]
    helper = (_R / "r_chart_helpers.R").read_text(encoding="utf-8").rstrip("\n").split("\n")
    text = "\n".join([*lines[: code[-1]], *helper, *calls, *lines[code[-1] :]])
    with tempfile.TemporaryDirectory() as tmp:
        copied = Path(tmp) / script.name
        copied.write_text(text, encoding="utf-8")
        # It must still run next to the original's files and stay expressible.
        _run(copied, Path(tmp), home=str(script.parent))
    Path(out_path).write_text(text, encoding="utf-8")
