"""Match SVG text to page titles and labels, fit spacing and write page text edits."""

from __future__ import annotations

import math
import re

from tavotto.engine import chartmodel

from . import TOLERANCE_PT, _diff, _literal, _need
from .svg import _inside

TITLE = re.compile(r"fig\.texts_(\d+)")


def face_style(face):
    """Map grid's whole-font faces to existing artist properties."""
    style = {}
    if face in (2, 4):
        style["weight"] = "bold"
    if face in (3, 4):
        style["style"] = "italic"
    return style


def face(facts, owner):
    slot = (facts.get("faces") or {}).get(owner, {})
    return face_style(slot.get("face"))


def _plain(text):
    """Text that shows as written: R reads no math between dollar signs, matplotlib does."""
    return text and text.replace("$", r"\$")


def _placed(got: dict, want: dict) -> dict:
    """``got`` told from the same end as ``want``.

    A line of a several-line text is drawn from its start; R names its middle or end
    and says how wide the line is.
    """
    if got["align"] != "left" or want["align"] == "left" or not want["width"]:
        return got
    along = want["width"] * {"center": 0.5, "right": 1.0}[want["align"]]
    turned = math.radians(got["angle"])
    x, y = got["x"] + along * math.cos(turned), got["y"] - along * math.sin(turned)
    return dict(got, x=x, y=y)


def _find(marks, box, text):
    """The mark of a text's first line; R draws every line as a text of its own."""
    first = text.split("\n")[0].strip()
    found = [m for m in marks["texts"] if m["text"] == first and (box is None or _inside(m, box))]
    _need(len(found) == 1, "r_text_unrecognised", text=text)
    return found[0]


def _line_step(drawn: list) -> float:
    """The baseline distance between the lines of one text, in multiples of its size."""
    first, second = drawn[0], drawn[1]
    turned = math.radians(first["angle"])
    across = (second["x"] - first["x"]) * math.sin(turned)
    down = (second["y"] - first["y"]) * math.cos(turned)
    return (across + down) / first["size"]


def _joined(drawn: list):
    """One text out of its lines, top to bottom: the first line's mark with all the words."""
    if not drawn:
        return None
    words = "\n".join(m["text"] for m in drawn)
    step = _line_step(drawn) if len(drawn) > 1 else None
    return dict(drawn[0], text=words, first=drawn[0]["text"], step=step)


def build(facts: dict, marks: dict, put):
    """Page texts, the marks they occupy, and their individual baseline spacings."""
    cells, own_steps = facts["cells"], []
    texts, titled = [], []
    for title in facts["titles"]:
        cell = cells[title["name"]]
        _need(cell, "r_layout_unrecognised")
        # an anchor on the edge of its cell is written with two decimals
        room = dict(
            x0=cell["x0"] - 0.5, y0=cell["y0"] - 0.5, x1=cell["x1"] + 0.5, y1=cell["y1"] + 0.5
        )
        drawn_lines = sorted((m for m in marks["texts"] if _inside(m, room)), key=lambda m: m["y"])
        # R draws nothing for a blank line but still gives it its height
        lines = [t.strip() for t in title["text"].split("\n")]
        inked = [i for i, line in enumerate(lines) if line]
        _need(
            [m["text"] for m in drawn_lines] == [lines[i] for i in inked],
            "r_text_unrecognised",
            text=title["text"],
        )
        titled += drawn_lines
        size = title["size"]
        # R's device spaces lines 1.2 font sizes apart, times the theme's line height
        step = title["lineheight"] * 1.2
        # doubling a text of n lines also adds its n - 1 line steps
        em = (title["doubled"] - cell["y1"] + cell["y0"]) / size - (len(lines) - 1) * step
        if len(drawn_lines) > 1 and inked[-1] - inked[0] == len(inked) - 1:
            own_steps.append(_line_step(drawn_lines))
        first = drawn_lines[0]["y"] - inked[0] * step * size  # the baseline of the first line
        # A page text is placed by the baseline of its last line and reads no math.
        texts.append(
            dict(
                id=title["name"],
                node=title["name"],
                x=drawn_lines[0]["x"],
                y=round(first + (len(lines) - 1) * step * size, 4),
                text=_plain(title["text"]),
                fontsize=size,
                color=title["color"],
                line_step=round(step, 4),
                band=dict(
                    edge="bottom" if title["name"] == "caption" else "top",
                    em=round(em, 5),
                    baseline_em=round((first - cell["y0"] - title["margin_top"]) / size, 5),
                ),
            )
        )
        properties = face(facts, title["name"])
        if title["hjust"]:
            properties["ha"] = {0.5: "center", 1: "right"}[title["hjust"]]
        if properties:
            put(f"fig.texts_{len(texts) - 1}", **properties)
    return texts, titled, own_steps


def line_step(steps: list, own_steps: list) -> float | None:
    # A page text carries its own line spacing; it speaks for the chart only when
    # nothing else has two lines and the page texts agree.
    if not steps and own_steps and max(own_steps) - min(own_steps) < 0.02:
        steps = own_steps
    # one line spacing for the whole chart: every theme text has the same unless a script says so
    _need(not steps or max(steps) - min(steps) < 0.02, "r_line_spacing_mixed")
    return round(steps[0], 3) if steps else None


def locate(marks: dict, target: dict) -> dict:
    """Pick the nearest matching line in a calibration pass."""
    drawn = target.get("first", target["text"])
    same = [m for m in marks["texts"] if m["text"] == drawn]
    _need(same, "r_render_missing_text", text=target["text"])
    same = [_placed(m, target) for m in same]
    return min(same, key=lambda m: abs(m["x"] - target["x"]) + abs(m["y"] - target["y"]))


def verify(wanted: list, ours: list) -> list[dict]:
    wrong = []
    for want in wanted:
        same = [_placed(t, want) for t in ours if t["text"] == want["text"]]
        if not same:
            wrong.append(_diff("text_missing", text=want["text"]))
            continue
        got = min(same, key=lambda t: abs(t["x"] - want["x"]) + abs(t["y"] - want["y"]))
        off = max(abs(got["x"] - want["x"]), abs(got["y"] - want["y"]))
        if off > TOLERANCE_PT:
            wrong.append(_diff("text_position", text=want["text"], off_pt=round(off, 2)))
        if abs((got["angle"] - want["angle"] + 180) % 360 - 180) > 0.1:
            wrong.append(
                _diff("text_angle", text=want["text"], got=got["angle"], want=want["angle"])
            )
        for key in ("family", "color"):
            if want[key] and str(got[key]).lower() != str(want[key]).lower():
                wrong.append(_diff(f"text_{key}", text=want["text"], got=got[key], want=want[key]))
        if abs(got["size"] - want["size"]) > 0.05:
            wrong.append(_diff("text_size", text=want["text"], got=got["size"], want=want["size"]))
    if len(ours) != len(wanted):
        wrong.append(_diff("text_count", got=len(ours), want=len(wanted)))
    return wrong


def writable(prop, value) -> bool:
    if prop == "text":
        return isinstance(value, str)
    if prop == "fontsize":
        return type(value) in (int, float) and 0 < value < math.inf
    return (
        prop == "color" and isinstance(value, str) and bool(re.fullmatch(r"#[0-9A-Fa-f]{6}", value))
    )


def shown(value: str) -> str:
    return value.replace(r"\$", "$") if chartmodel.literal_dollars(value) else value


def plan(record: dict, name: str) -> None:
    """Whether an edit of the figure's title, subtitle or caption can go into the script."""
    if writable(record["prop"], record["after"]):
        record["writable"] = True
        record["locators"] = [dict(title=name)]
    else:
        record["reason"] = "r_write_only_title_text_size_colour"


def call(plot: str, record: dict) -> str:
    title, value = record["locators"][0]["title"], record["after"]
    if record["prop"] == "text":
        return f"{plot} <- {plot} + ggplot2::labs({title} = {_literal(shown(value))})"
    setting = f"size = {value:.6g}" if record["prop"] == "fontsize" else f'colour = "{value}"'
    return f"{plot} <- {plot} + ggplot2::theme(plot.{title} = ggplot2::element_text({setting}))"
