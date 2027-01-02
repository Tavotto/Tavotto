"""Construct the axes and calibrate tick labels and axis titles against R's drawing."""

from __future__ import annotations

import math

from . import TOLERANCE_PT, _need, theme
from .svg import Primitive, _inside
from .text import _find, _line_step, _plain, face

_TITLE_OFFSETS = {"title_x": "xlabel_tick_clearance", "title_y": "left_ylabel_layout"}
_SCALES = ("category", "linear", "date", "log", "reverse")


def _fraction(value, limits, log, invert):
    low, high = limits
    if log:
        low, high, value = map(math.log10, (low, high, value))
    t = (value - low) / (high - low)
    return 1 - t if invert else t


def position(axes: dict, panel: dict, dim: str, value: float) -> float:
    """Apply scales and direction just once, including on flipped panels."""
    scale = axes[dim]
    start, end = (panel["x0"], panel["x1"]) if dim == "x" else (panel["y1"], panel["y0"])
    t = _fraction(value, scale["limits"], scale["kind"] == "log", scale.get("invert"))
    return start + t * (end - start)


def _major(scale):
    return scale.get("category_breaks", scale["major"])


def _direction(tick):
    return "in" if tick["length"] < 0 else "out"


def _edges(facts):
    number = 0
    for dim in ("x", "y"):
        scale = facts["axes"][dim]
        yield dim, 0, scale, facts.get("ticks", {}).get(dim)
        if other := scale.get("opposite"):
            number += 1
            tick = None if other.get("no_guide") else facts["opposite_ticks"][dim]
            yield dim, number, other, tick


def _labels(scale):
    return [
        {"value": v, "label": _plain(t)}
        for v, t in zip(_major(scale), scale["labels"] or [""] * len(_major(scale)), strict=True)
    ]


def _side(dim, scale):
    if dim == "x":
        return "top" if scale.get("far") else "bottom"
    return "right" if scale.get("far") else "left"


def scaffold(facts):
    """Layout strokes to account for separately from the data, once apiece."""
    panel = facts["cells"]["panel"]
    x0, x1, y0, y1 = (panel[k] for k in ("x0", "x1", "y0", "y1"))
    for dim, scale in facts["axes"].items():
        vertical = dim == "x"
        for kind in ("minor", "major"):
            grid = facts["grid"][f"{dim}_{kind}"]
            for value in _major(scale) if kind == "major" else scale[kind]:
                point = position(facts["axes"], panel, dim, value)
                if grid and (kind == "major" or value not in _major(scale)):
                    ends = (point, y1, point, y0) if vertical else (x0, point, x1, point)
                    yield Primitive("line", ends, (grid["color"],))
    for dim, number, scale, tick in _edges(facts):
        far = scale.get("far")
        x, y = x1 if far else x0, y0 if far else y1
        if edge := facts["opposite_axis_line" if number else "axis_line"][dim]:
            ends = (x0, y, x1, y) if dim == "x" else (x, y1, x, y0)
            yield Primitive("line", ends, (edge["color"],))
        if tick:
            for value in _major(scale):
                at = position(facts["axes"], panel, dim, value)
                length = -tick["length"] if far else tick["length"]
                ends = (at, y + length, at, y) if dim == "x" else (x - length, at, x, at)
                yield Primitive("line", ends, (tick["color"],))


def build(facts: dict, put) -> dict:
    panel = facts["cells"]["panel"]
    rect = [panel["x0"], panel["y0"], panel["x1"] - panel["x0"], panel["y1"] - panel["y0"]]
    scales = facts["axes"]
    _need(scales["x"]["kind"] in _SCALES, "r_x_not_categorical")
    _need(scales["y"]["kind"] in _SCALES, "r_y_not_linear")
    named = {dim: _labels(scale) for dim, scale in scales.items()}
    axes = dict(
        id="panel",
        rect=rect,
        kind="numeric",
        xlim=scales["x"]["limits"],
        ylim=scales["y"]["limits"],
        xscale="log" if scales["x"]["kind"] == "log" else "linear",
        yscale="log" if scales["y"]["kind"] == "log" else "linear",
        invert_x=scales["x"].get("invert", False),
        invert_y=scales["y"].get("invert", False),
        xlabel=_plain(scales["x"]["title"]),
        ylabel=_plain(scales["y"]["title"]),
        named_ticks=named,
        data_on_top=True,
        labels_over_data=True,
        grid_x_over_y=True,
        gridlines={k: v for k, v in facts["grid"].items() if v},
        tick_marks={
            f"{d}_major": dict(
                direction=_direction(t),
                near=not scales[d].get("far"),
                far=bool(scales[d].get("far")),
                width=t["width"],
                color=t["color"],
                cap={"square": "projecting"}.get(t["cap"], t["cap"]),
            )
            for d, t in facts["ticks"].items()
            if t
        },
    )
    for dim, scale in scales.items():
        if scale.get("far"):
            axes[dim + "_axis_side"] = _side(dim, scale)
    theme.frame(axes, facts, put)
    for dim, number, scale, tick in _edges(facts):
        prefix = "opposite_" if number else ""
        label = facts["text"][f"{prefix}tick_{dim}"]
        gid = f"axes_{number}.{dim}ticks"
        side = _side(dim, scale)[0]
        # An explicitly blank label at every break leaves no text artist for
        # the manifest. Keep the marks, grid and title anchor independent.
        if (
            scale.get("hidden")
            or not _major(scale)
            or not any(word.strip() for word in scale["labels"] or ())
        ):
            put(gid, visible=False)
        else:
            put(gid, fontsize=label["size"], color=label["color"], **face(facts, f"axis-{side}"))
        if tick and _major(scale):
            put(gid, direction=_direction(tick), length=abs(tick["length"]), width=tick["width"])
            put(gid, mark_color=tick["color"])
        else:
            put(gid, length=0.0)
        if number:
            _need(_major(scale), "r_secondary_axis")
            direction = _direction(tick) if tick else None
            axes.setdefault("secondary_ticks", {})[dim] = dict(major=direction, minor=None)
            axes.setdefault("opposite_ticks", {})[dim] = dict(major=_labels(scale), minor=[])
            if scale["title"]:
                title = facts["text"][f"opposite_title_{dim}"]
                put(
                    f"axes_{number}.{dim}label",
                    text=_plain(scale["title"]),
                    fontsize=title["size"],
                    color=title["color"],
                    rotation=(270 if scale.get("far") else 90) if dim == "y" else 0,
                    **face(facts, f"{dim}lab-{side}"),
                )
            continue
        if tick and not tick["length"]:
            axes["tick_marks"][dim + "_major"]["length"] = 0
        minor = sorted(scale["minor"]) if f"{dim}_minor" in axes["gridlines"] else []
        if not named[dim]:
            _need(not minor, "r_hidden_ticks")
            del named[dim]
            axes["gridlines"].pop(f"{dim}_major", None)
            axes["gridlines"].pop(f"{dim}_minor", None)
            continue
        steps = [b - a for a, b in zip(minor, minor[1:])]
        uniform = (not minor) or (
            steps
            and min(steps) > 0
            and max(steps) - min(steps) < 1e-9 * max(steps)
            and math.isclose(minor[0] / steps[0], round(minor[0] / steps[0]), abs_tol=1e-9)
            # A step locator would also draw the next multiple on either
            # boundary. R may have stopped one tick short, even on a uniform grid.
            and minor[0] - steps[0] < scale["limits"][0] - 1e-9 * steps[0]
            and minor[-1] + steps[0] > scale["limits"][1] + 1e-9 * steps[0]
        )
        if scale.get("opposite") or scale["kind"] in ("date", "log") or not uniform:
            axes.setdefault("fixed_ticks", {})[dim] = dict(
                major=named.pop(dim), minor=sorted(set(minor) - set(scale["major"]))
            )
            put(gid, minor_length=0.0)
        else:
            # Only the ticks R shows; the named labels alone would leave the automatic ones.
            put(gid, major_mode="fixed", major_values=_major(scale))
    for dim in ("x", "y"):
        if scales[dim]["title"]:
            title = facts["text"][f"title_{dim}"]
            side = _side(dim, scales[dim])[0]
            put(
                f"axes_0.{dim}label",
                fontsize=title["size"],
                color=title["color"],
                **face(facts, f"{dim}lab-{side}"),
            )
            if dim == "y" and scales[dim].get("far"):
                put("axes_0.ylabel", rotation=270)
    for dim in ("x", "y"):
        minor = sorted(scales[dim]["minor"])
        if dim not in named or f"{dim}_minor" not in axes["gridlines"] or len(minor) <= 1:
            continue
        steps = [b - a for a, b in zip(minor, minor[1:])]
        _need(max(steps) - min(steps) < 1e-9 * max(steps), "r_minor_grid_uneven")
        put(f"axes_0.{dim}ticks", minor_visible=True, minor_mode="step", minor_step=steps[0])
        put(f"axes_0.{dim}ticks", minor_length=0.0)
    return axes


def _tick_marks(facts, texts, titled):
    # A tick at the edge can put its baseline outside its own gtable cell.
    # The two extensions meet at the corner. Never assign one label twice.
    cells = {
        d: facts["cells"][f"axis_{d}"] for d in ("x", "y") if not facts["axes"][d].get("hidden")
    }
    extended = cells.copy()
    for d, cell in cells.items():
        if cell and facts["axes"][d]["kind"] != "category":
            reach = facts["text"][f"tick_{d}"]["size"]
            extended[d] = cell.copy()
            extended[d][d + "0"] -= reach
            extended[d][d + "1"] += reach
    ticks, corner = {"x": [], "y": []}, []
    for mark in texts:
        if mark in titled:
            continue
        owners = [d for d in cells if _inside(mark, cells[d])]
        if not owners:
            owners = [d for d in extended if _inside(mark, extended[d])]
        if owners:
            (ticks[owners[0]] if len(owners) == 1 else corner).append(mark)
    if not corner:
        return ticks
    # Decide all ambiguous anchors from the uncontested labels so SVG order
    # cannot turn an ambiguous assignment into a unique one.
    needed = [
        d
        for d in ticks
        if len(ticks[d]) < sum(label.count("\n") + 1 for label in facts["axes"][d]["labels"])
    ]
    assigned = []
    for mark in corner:
        owners = needed
        if len(owners) == 2:
            # Both axes still need text. Match an established row or column.
            owners = [
                d
                for d, other in (("x", "y"), ("y", "x"))
                if any(abs(t[other] - mark[other]) <= TOLERANCE_PT for t in ticks[d])
            ]
        _need(len(owners) == 1, "r_tick_text_rearranged")
        assigned.append(owners[0])
    for owner, mark in zip(assigned, corner):
        ticks[owner].append(mark)
    return ticks


def _anchor(dim, scale, tick, mark, facts, index, row):
    """Invert the first baseline's offset from its live tick, in page points."""
    caption = scale["caption"]
    at = position(facts["axes"], facts["cells"]["panel"], dim, caption["values"][index])
    arm = max(tick["length"], 0) if tick else 0
    panel = facts["cells"]["panel"]
    if dim == "x":
        x, y = at, panel["y0"] - arm if scale.get("far") else panel["y1"] + arm
    else:
        x, y = panel["x1"] + arm if scale.get("far") else panel["x0"] - arm, at
    align = caption["align"]
    h, v = align
    step, cap = caption["line_step"], caption["cap_em"]
    lines = caption["labels"][index].count("\n")
    down = (v * cap + (row - (1 - v) * lines) * step) * mark["size"]
    # The device may put its SVG anchor at an end even for a fractional
    # justification. The remaining shift is measured from that actual end.
    edge = {"left": 0, "center": 0.5, "right": 1}[mark["align"]]
    _need(edge == h or mark["width"] is not None, "r_tick_text_rearranged")
    right = (edge - h) * (mark["width"] or 0)
    angle = math.radians(mark["angle"])
    dx = mark["x"] - x - right * math.cos(angle) - down * math.sin(angle)
    dy = mark["y"] - y + right * math.sin(angle) - down * math.cos(angle)
    return dict(offset_pt=[round(dx, 3), round(dy, 3)], align=align, cap_em=cap, line_step=step)


def _anchored_targets(facts, marks, targets, put, axis):
    # The panel labels have already been claimed. The gtable's z order then
    # puts each axis in a single block before the titles. Tick order is the
    # source's break order, even for repeated words and inverted dimensions.
    edges = sorted(_edges(facts), key=lambda item: item[2].get("caption", {}).get("order", 0))
    at = 0
    for dim, number, scale, tick in edges:
        name = ("opposite_" if number else "") + "tick_" + dim
        targets[name] = []
        side = _side(dim, scale)
        if scale.get("hidden"):
            if scale["title"]:
                axis.setdefault("tick_anchors", {})[side] = scale["empty_anchor"]
            continue
        caption = scale["caption"]
        _need(len(caption["labels"]) == len(caption["values"]) > 0, "r_tick_text_rearranged")
        anchor = None
        for index, word in enumerate(caption["labels"]):
            # An empty caption keeps its tick, and a blank line keeps its
            # height. Neither contributes a visible text landmark.
            ink = [(row, line.strip()) for row, line in enumerate(word.split("\n")) if line.strip()]
            if not ink:
                continue
            drawn = marks["texts"][at : at + len(ink)]
            _need(
                [m["text"] for m in drawn] == [line for _, line in ink],
                "r_tick_text_rearranged",
            )
            if anchor is None:
                anchor = _anchor(dim, scale, tick, drawn[0], facts, index, ink[0][0])
                if angle := drawn[0]["angle"]:
                    put(f"axes_{number}.{dim}ticks", rotation=angle)
            targets[name].append(drawn[0])
            at += len(ink)
        if anchor is None:
            # No caption contributes to title clearance on this edge.
            anchor = {k: caption[k] for k in ("align", "cap_em", "line_step")}
            anchor["offset_pt"] = [0, 0]
        axis.setdefault("tick_anchors", {})[side] = anchor


def _custom_caption(dim, scale):
    caption = scale.get("caption")
    if not caption:
        return False
    ordinary = [0.5, 1] if dim == "x" else [1, 0.5]
    return (
        caption["angle"]
        or caption["align"] != ordinary
        or any(not word.strip() or "\n" in word for word in caption["labels"])
    )


def _title_lines(marks, box, title):
    """Identify a title by its sequence of visible lines in its gtable cell."""
    if "\n" not in title:
        return _find(marks, box, title), None
    rows = [(i, s.strip()) for i, s in enumerate(title.split("\n")) if s.strip()]
    expected = [line for _, line in rows]
    drawn = [
        m for m in marks["texts"] if m["text"] in expected and (box is None or _inside(m, box))
    ]
    _need(
        rows and [m["text"] for m in drawn] == expected,
        "r_text_unrecognised",
        text=title,
    )
    # Empty rows have no ink but consume the same line height.
    step = _line_step(drawn) / (rows[1][0] - rows[0][0]) if len(drawn) > 1 else None
    return drawn[0], step


def targets(facts: dict, marks: dict, titled: list, put, axis=None) -> tuple[dict, list]:
    """Anchor ticks and axis titles, excluding marks already assigned to page texts."""
    cells = facts["cells"]
    targets, steps = {}, []
    anchored = axis is not None and any(
        number or scale.get("far") or (tick and tick["length"] <= 0) or _custom_caption(dim, scale)
        for dim, number, scale, tick in _edges(facts)
    )
    if anchored:
        _anchored_targets(facts, marks, targets, put, axis)
    else:
        targets.update(_ordinary_targets(facts, marks, titled, put, steps))
    for dim, number, scale, _ in _edges(facts):
        prefix = "opposite_" if number else ""
        box = f"{prefix}{dim}lab"
        if text := scale["title"]:
            first, step = _title_lines(marks, cells[box], text)
            targets[f"{prefix}title_{dim}"] = first
            if anchored:
                axis["tick_anchors"][_side(dim, scale)]["title_gap_pt"] = 0
            if step is not None:
                if steps and abs(step - steps[0]) >= 0.02:
                    put(f"axes_{number}.{dim}label", linespacing=1.2 * step / steps[0])
                else:
                    steps.append(step)
    return targets, steps


def _ordinary_targets(facts, marks, titled, put, steps):
    targets, scales = {}, facts["axes"]
    ticks = _tick_marks(facts, marks["texts"], titled)
    for dim, sign in (("x", 1), ("y", -1)):
        if scales[dim].get("hidden"):
            targets[f"tick_{dim}"] = []
            continue
        labels = scales[dim]["labels"]
        if scales[dim].get("invert"):
            labels = labels[::-1]
        lines = [label.split("\n") for label in labels]
        drawn_ticks = sorted(ticks[dim], key=lambda m: (sign * m[dim], m["y"]))
        _need(
            [m["text"] for m in drawn_ticks] == [t.strip() for text in lines for t in text],
            "r_tick_text_rearranged",
        )
        firsts, at = [], 0
        for text in lines:
            own, at = drawn_ticks[at : at + len(text)], at + len(text)
            firsts.append(own[0])
            if len(own) > 1:
                steps.append(_line_step(own))
        targets[f"tick_{dim}"] = firsts
    slanted = {(round(m["angle"], 3), m["align"]) for m in targets["tick_x"]}
    _need(len(slanted) <= 1, "r_tick_text_rearranged")
    if slanted and (angle := next(iter(slanted))[0]):
        put("axes_0.xticks", rotation=angle)
    return targets


def prepare(result: dict) -> None:
    targets, axes = result["targets"], result["axes"][0]
    axes.setdefault("tick_label_pad", {"x": 3.0, "y": 3.0})
    # R puts all category labels on one baseline, whatever characters each one has.
    panel, first = result["panel"], next(iter(targets["tick_x"]), None)
    if first and "tick_anchors" not in axes:
        below = first["y"] - panel["y1"]
        axes["tick_label_baseline"] = {"x": round(below, 3)}
    if first and first["angle"] and "tick_anchors" not in axes:
        major = axes["named_ticks"].get("x") or axes["fixed_ticks"]["x"]["major"]
        value = major[-1 if axes["invert_x"] else 0]["value"]
        t = _fraction(value, axes["xlim"], axes["xscale"] == "log", axes["invert_x"])
        tick = t * (panel["x1"] - panel["x0"])
        axes["tick_label_baseline"].update(
            dx=round(first["x"] - panel["x0"] - tick, 3), align=first["align"]
        )
    for name, key in _TITLE_OFFSETS.items():
        if name in targets and "tick_anchors" not in axes:
            axes[key] = {"outward": 1, "inward": 0, "offset_pt": [0.0, 0.0]}
    if first and first["angle"] and "xlabel_tick_clearance" in axes:
        axes["xlabel_tick_clearance"]["alignment"] = {"ha": "center", "va": "top"}
    # R centres a y tick label on its tick by its own font measure; fit the offset.
    if targets["tick_y"] and "tick_anchors" not in axes:
        axes.setdefault("tick_label_shift", {"y": [0.0, 0.0]})


def calibrate(result: dict, ours) -> None:
    targets, axes = result["targets"], result["axes"][0]
    if targets["tick_y"] and "tick_anchors" not in axes:
        pad, shift = axes["tick_label_pad"], axes["tick_label_shift"]["y"]
        first_y = targets["tick_y"][0]
        pad["y"] += ours(first_y)["x"] - first_y["x"]
        shift[1] += (ours(first_y)["y"] - first_y["y"]) / first_y["size"]
    for name, key in _TITLE_OFFSETS.items():
        if name in targets and key in axes:
            got, want = ours(targets[name]), targets[name]
            offset = axes[key]["offset_pt"]
            index, axis = (1, "y") if name == "title_x" else (0, "x")
            offset[index] += want[axis] - got[axis]
    for side, anchor in axes.get("tick_anchors", {}).items():
        if "title_gap_pt" in anchor:
            dim, direction = ("x", "y") if side in ("top", "bottom") else ("y", "x")
            primary = axes.get(dim + "_axis_side", "bottom" if dim == "x" else "left")
            prefix = "" if side == primary else "opposite_"
            want = targets[f"{prefix}title_{dim}"]
            sign = 1 if side in ("right", "bottom") else -1
            anchor["title_gap_pt"] += sign * (want[direction] - ours(want)[direction])
