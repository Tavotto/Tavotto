"""Match SVG text to labels and write page text edits."""

from __future__ import annotations

import math
import re

from tavotto.engine import chartmodel

from . import _literal, _need
from .svg import _inside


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


def _plan_title(record: dict, name: str) -> None:
    """Whether an edit of the figure's title, subtitle or caption can go into the script."""
    prop, value = record["prop"], record["after"]
    if prop == "text" and isinstance(value, str):
        record["writable"] = True
    elif prop == "fontsize" and type(value) in (int, float) and 0 < value < math.inf:
        record["writable"] = True
    elif prop == "color" and isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
        record["writable"] = True
    else:
        record["reason"] = "r_write_only_title_text_size_colour"
    if record["writable"]:
        record["locators"] = [dict(title=name)]


def _title_call(plot: str, record: dict) -> str:
    title, value = record["locators"][0]["title"], record["after"]
    if record["prop"] == "text":
        if chartmodel.literal_dollars(value):  # show in R what the preview shows
            value = value.replace(r"\$", "$")
        return f"{plot} <- {plot} + ggplot2::labs({title} = {_literal(value)})"
    setting = f"size = {value:.6g}" if record["prop"] == "fontsize" else f'colour = "{value}"'
    return f"{plot} <- {plot} + ggplot2::theme(plot.{title} = ggplot2::element_text({setting}))"
