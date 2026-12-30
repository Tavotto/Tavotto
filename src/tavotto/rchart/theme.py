"""Page-wide font choice, panel background, border and axis paint order."""

from __future__ import annotations

from . import _need


def font(marks: dict):
    family = next((m["family"] for m in marks["texts"] if m["family"]), None)
    _need(len({m["family"] for m in marks["texts"]}) <= 1, "r_mixed_fonts")
    return family


def frame(axes: dict, facts: dict, put) -> None:
    if facts["background"] not in (None, "none"):
        axes["background"] = {"color": facts["background"], "alpha": 1}

    # Frame: ggplot draws none unless the theme has a border or axis lines. Both
    # lie over the data: the border is drawn inside the panel's clip; an axis
    # line lies outside it, covers the border on its side and is painted later,
    # the y axis and its ticks before the x axis and its ticks.
    frame = []
    edges = {}
    for dim, near, far in (("x", "bottom", "top"), ("y", "left", "right")):
        primary, opposite = (far, near) if axes.get(dim + "_axis_side") == far else (near, far)
        edges[primary] = facts["axis_line"][dim]
        edges[opposite] = facts.get("opposite_axis_line", {}).get(dim)
    for rank, side, axis_line in (
        (1, "top", edges["top"]),
        (3, "right", edges["right"]),
        (4, "bottom", edges["bottom"]),
        (2, "left", edges["left"]),
    ):
        line = axis_line or facts["border"]
        if line and not axis_line and facts["clip"]:
            axes.setdefault("clipped_spines", []).append(side)
        if line:
            if axis_line:
                cap = {"square": "projecting"}.get(axis_line["cap"], axis_line["cap"])
            else:  # four lines make R's corners: round ends round them, long ends mitre them
                cap = "projecting" if line["join"] == "mitre" else "round"
            frame.append((rank if axis_line else 0, dict(side=side, cap=cap)))
        put("axes_0", **{f"spine_{side}": bool(line)})
        if line:
            put(
                "axes_0",
                **{f"spine_{side}_color": line["color"], f"spine_{side}_linewidth": line["width"]},
            )
    if frame:
        axes["axis_paint"] = [entry for _, entry in sorted(frame, key=lambda item: item[0])]
