"""Construct the axes and calibrate tick labels and axis titles against R's drawing."""

from __future__ import annotations

from . import _need, theme
from .svg import _inside
from .text import _find, _line_step, _plain

_TITLE_OFFSETS = {"title_x": "xlabel_tick_clearance", "title_y": "left_ylabel_layout"}


def build(facts: dict, put) -> dict:
    panel = facts["cells"]["panel"]
    rect = [panel["x0"], panel["y0"], panel["x1"] - panel["x0"], panel["y1"] - panel["y0"]]
    scales = facts["axes"]
    _need(scales["x"]["kind"] in ("category", "linear"), "r_x_not_categorical")
    _need(scales["y"]["kind"] == "linear", "r_y_not_linear")
    named = {
        dim: [{"value": v, "label": _plain(t)} for v, t in zip(scale["major"], scale["labels"])]
        for dim, scale in scales.items()
    }
    axes = dict(
        id="panel",
        rect=rect,
        kind="numeric",
        xlim=scales["x"]["limits"],
        ylim=scales["y"]["limits"],
        xscale="linear",
        yscale="linear",
        invert_x=False,
        invert_y=False,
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
        # Only the ticks R shows; the named labels alone would leave the automatic ones.
        put(gid, major_mode="fixed", major_values=scales[dim]["major"])
    for dim in ("x", "y"):
        if scales[dim]["title"]:
            title = facts["text"][f"title_{dim}"]
            put(f"axes_0.{dim}label", fontsize=title["size"], color=title["color"])
    for dim in ("x", "y"):
        minor = sorted(scales[dim]["minor"])
        if f"{dim}_minor" not in axes["gridlines"] or len(minor) <= 1:
            continue
        steps = [b - a for a, b in zip(minor, minor[1:])]
        _need(max(steps) - min(steps) < 1e-9 * max(steps), "r_minor_grid_uneven")
        put(f"axes_0.{dim}ticks", minor_visible=True, minor_mode="step", minor_step=steps[0])
        put(f"axes_0.{dim}ticks", minor_length=0.0)
    return axes


def targets(facts: dict, marks: dict, titled: list, put) -> tuple[dict, list]:
    """Anchor ticks and axis titles, excluding marks already assigned to page texts."""
    cells, scales = facts["cells"], facts["axes"]
    targets, steps = {}, []
    for dim, sign in (("x", 1), ("y", -1)):
        labels = scales[dim]["labels"]
        cell = cells[f"axis_{dim}"]
        if cell and scales[dim]["kind"] == "linear":
            # A label at the panel's edge reaches past it.
            reach = facts["text"][f"tick_{dim}"]["size"]
            cell = cell.copy()
            cell[dim + "0"] -= reach
            cell[dim + "1"] += reach
        lines = [label.split("\n") for label in labels]
        drawn_ticks = sorted(
            # a title can sit as close to the panel as the label of a break at its edge
            (m for m in marks["texts"] if _inside(m, cell) and m not in titled),
            key=lambda m: (sign * m[dim], m["y"]),
        )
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
        low, high = axes["xlim"]
        tick = (
            (axes["named_ticks"]["x"][0]["value"] - low)
            / (high - low)
            * (panel["x1"] - panel["x0"])
        )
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
