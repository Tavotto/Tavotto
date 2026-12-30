"""Construct the axes and calibrate tick labels and axis titles against R's drawing."""

from __future__ import annotations

import math

from . import TOLERANCE_PT, _need, theme
from .svg import Primitive, _inside
from .text import _find, _line_step, _plain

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


def scaffold(facts):
    """Layout strokes to account for separately from the data, once apiece."""
    panel = facts["cells"]["panel"]
    x0, x1, y0, y1 = (panel[k] for k in ("x0", "x1", "y0", "y1"))
    for dim, scale in facts["axes"].items():
        vertical = dim == "x"
        if edge := facts["axis_line"][dim]:
            ends = (x0, y1, x1, y1) if vertical else (x0, y1, x0, y0)
            yield Primitive("line", ends, (edge["color"],))
        for kind in ("minor", "major"):
            grid = facts["grid"][f"{dim}_{kind}"]
            for value in _major(scale) if kind == "major" else scale[kind]:
                point = position(facts["axes"], panel, dim, value)
                if grid and (kind == "major" or value not in _major(scale)):
                    ends = (point, y1, point, y0) if vertical else (x0, point, x1, point)
                    yield Primitive("line", ends, (grid["color"],))
                if kind == "major" and (tick := facts["ticks"][dim]):
                    size = tick["length"]
                    ends = (
                        (point, y1 + size, point, y1) if vertical else (x0 - size, point, x0, point)
                    )
                    yield Primitive("line", ends, (tick["color"],))


def build(facts: dict, put) -> dict:
    panel = facts["cells"]["panel"]
    rect = [panel["x0"], panel["y0"], panel["x1"] - panel["x0"], panel["y1"] - panel["y0"]]
    scales = facts["axes"]
    _need(scales["x"]["kind"] in _SCALES, "r_x_not_categorical")
    _need(scales["y"]["kind"] in _SCALES, "r_y_not_linear")
    named = {
        dim: [{"value": v, "label": _plain(t)} for v, t in zip(_major(scale), scale["labels"])]
        for dim, scale in scales.items()
    }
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
                direction="out",
                near=True,
                far=False,
                width=t["width"],
                color=t["color"],
                cap={"square": "projecting"}.get(t["cap"], t["cap"]),
            )
            for d, t in facts["ticks"].items()
            if t
        },
    )
    theme.frame(axes, facts, put)
    for dim in ("x", "y"):
        label, tick = facts["text"][f"tick_{dim}"], facts["ticks"][dim]
        gid = f"axes_0.{dim}ticks"
        put(gid, fontsize=label["size"], color=label["color"])
        if tick:
            put(gid, direction="out", length=tick["length"], width=tick["width"])
            put(gid, mark_color=tick["color"])
        else:
            put(gid, length=0.0)
        scale = scales[dim]
        minor = sorted(scale["minor"]) if f"{dim}_minor" in axes["gridlines"] else []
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
        if scale["kind"] in ("date", "log") or not uniform:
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
            put(f"axes_0.{dim}label", fontsize=title["size"], color=title["color"])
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
    cells = {d: facts["cells"][f"axis_{d}"] for d in ("x", "y")}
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


def targets(facts: dict, marks: dict, titled: list, put) -> tuple[dict, list]:
    """Anchor ticks and axis titles, excluding marks already assigned to page texts."""
    cells, scales = facts["cells"], facts["axes"]
    targets, steps = {}, []
    ticks = _tick_marks(facts, marks["texts"], titled)
    for dim, sign in (("x", 1), ("y", -1)):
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
    _need(len(slanted) == 1, "r_tick_text_rearranged")
    if angle := next(iter(slanted))[0]:
        put("axes_0.xticks", rotation=angle)
    for dim, box in (("x", "xlab"), ("y", "ylab")):
        if text := scales[dim]["title"]:
            first = _find(marks, cells[box], text)
            targets[f"title_{dim}"] = first
            if "\n" in text:
                second = text.split("\n")[1].strip()
                steps.append(_line_step([first, _find(marks, cells[box], second)]))
    return targets, steps


def prepare(result: dict) -> None:
    targets, axes = result["targets"], result["axes"][0]
    axes.setdefault("tick_label_pad", {"x": 3.0, "y": 3.0})
    # R puts all category labels on one baseline, whatever characters each one has.
    panel, first = result["panel"], targets["tick_x"][0]
    below = first["y"] - panel["y1"]
    axes["tick_label_baseline"] = {"x": round(below, 3)}
    if first["angle"]:  # slanted names hang from R's anchor, beside their tick
        major = axes["named_ticks"].get("x") or axes["fixed_ticks"]["x"]["major"]
        value = major[-1 if axes["invert_x"] else 0]["value"]
        t = _fraction(value, axes["xlim"], axes["xscale"] == "log", axes["invert_x"])
        tick = t * (panel["x1"] - panel["x0"])
        axes["tick_label_baseline"].update(
            dx=round(first["x"] - panel["x0"] - tick, 3), align=first["align"]
        )
    for name, key in _TITLE_OFFSETS.items():
        if name in targets:
            axes[key] = {"outward": 1, "inward": 0, "offset_pt": [0.0, 0.0]}
    if first["angle"] and "title_x" in targets:  # an aligned title keeps its offset here
        axes["xlabel_tick_clearance"]["alignment"] = {"ha": "center", "va": "top"}
    # R centres a y tick label on its tick by its own font measure; fit the offset.
    axes.setdefault("tick_label_shift", {"y": [0.0, 0.0]})


def calibrate(result: dict, ours) -> None:
    targets, axes = result["targets"], result["axes"][0]
    pad, shift = axes["tick_label_pad"], axes["tick_label_shift"]["y"]
    first_y = targets["tick_y"][0]
    pad["y"] += ours(first_y)["x"] - first_y["x"]
    shift[1] += (ours(first_y)["y"] - first_y["y"]) / first_y["size"]
    for name, key in _TITLE_OFFSETS.items():
        if name in targets:
            got, want = ours(targets[name]), targets[name]
            offset = axes[key]["offset_pt"]
            index, axis = (1, "y") if name == "title_x" else (0, "x")
            offset[index] += want[axis] - got[axis]
