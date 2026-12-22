"""Read and reflow native legend keys without rebinding their plots or label expressions."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from . import origintext
from .manifest_fields import LEGEND_MAX_COLUMNS, LEGEND_SPACING_LIMITS, legend_rows
from .opju import OriginFormatError

NOTE = re.compile(r"Text\d*")
ITEM = re.compile(r"\\l\(((?:[12]\.)?\d+)\)(?P<gap>\s*)(?P<caption>.*)")
_KEY = re.compile(r"\\l\([1-9][0-9]*\)")
_PARTIAL_SPACE = re.compile(r"\\p([1-9][0-9]?)\( \)$")
SPACE_EM = 0.278
COLUMN_GAP = 2.0


def find_key(texts, count, *, paired=False):
    """A free text box can hold a complete set of native plot samples."""
    if "Legend" in texts:
        return "Legend"
    if paired and count == 1:
        expected = {"1.1", "2.1"}
    elif count >= 2:
        expected = {str(i) for i in range(1, count + 1)}
    else:
        return None
    found = None
    for key, (text, *_) in texts.items():
        if not (NOTE.fullmatch(key) or (paired and key.lower() == "legend")) or not text.startswith(
            r"\l("
        ):
            continue
        lines = text.splitlines()
        if len(lines) != len(expected) or text.count(r"\l(") != len(expected):
            continue
        numbers = {m[1] for row in lines if (m := ITEM.fullmatch(row))}
        if numbers == expected:
            if found is not None:
                return None
            found = key
    return found


@dataclass(frozen=True)
class Table:
    # The shared editor lays out consecutive keys down columns. Byte offsets
    # still refer to the unmodified, row-major UTF-8 text in the project.
    entries: tuple[tuple[int, str], ...]
    columns: int
    spacing: float
    heading: str


def _cell(text, start, minimum, end):
    """The first space after a key separates it from its own (possibly empty) caption."""
    fraction = 0
    if match := _PARTIAL_SPACE.search(text, minimum, end):
        fraction = int(match[1])
        end = match.start()
    while end > minimum and text[end - 1] == " ":
        fraction += 100
        end -= 1
    return text[start:end], round(fraction * SPACE_EM / 100, 2)


def read(text: str) -> Table:
    rows = []
    gaps = set()
    offset = 0
    heading = ""
    for line in text.splitlines(keepends=True):
        row = line.rstrip("\r\n")
        if not offset and not _KEY.match(row):
            if not row:
                raise OriginFormatError("Empty native legend heading")
            heading = row
            offset = len(line.encode())
            continue
        matches = list(_KEY.finditer(row))
        if not matches or matches[0].start() or len(matches) > LEGEND_MAX_COLUMNS:
            raise OriginFormatError("Unresolved native legend column")
        cells = []
        at = offset
        for index, match in enumerate(matches):
            start = match.start()
            end = matches[index + 1].start() if index + 1 < len(matches) else len(row)
            if row[match.end() : match.end() + 1] != " ":
                raise OriginFormatError("Missing native legend sample gap")
            if end < len(row):
                value, gap = _cell(row, start, match.end() + 1, end)
                gaps.add(gap)
            else:
                value = row[start:end]
            if value.endswith("\t"):
                raise OriginFormatError("Unsupported native legend tab stop")
            cells.append((at, value))
            at += len(row[start:end].encode())
        offset += len(line.encode())
        rows.append(cells)
    if (
        not rows
        or len(gaps) > 1
        or any(len(r) != len(rows[0]) for r in rows[:-1])
        or len(rows[-1]) > len(rows[0])
    ):
        raise OriginFormatError("Irregular native legend columns")
    columns = len(rows[0])
    gap = next(iter(gaps), COLUMN_GAP)
    if gap > LEGEND_SPACING_LIMITS["columnspacing"]:
        raise OriginFormatError("Unsupported native legend column spacing")
    entries = tuple(row[i] for i in range(columns) for row in rows if i < len(row))
    return Table(entries, columns, gap, heading)


def reflow(data: bytes, *, columns, spacing) -> bytes:
    """After in-place caption edits, re-pack the complete authored keys by columns."""
    table = read(data.decode())
    if (
        type(columns) not in (int, float)
        or not 1 <= columns <= min(len(table.entries), LEGEND_MAX_COLUMNS)
        or int(columns) != columns
    ):
        raise OriginFormatError("Unsupported native legend column count")
    if (
        type(spacing) not in (int, float)
        or not 0 <= spacing <= LEGEND_SPACING_LIMITS["columnspacing"]
        or (columns == 1 and spacing != COLUMN_GAP)
    ):
        raise OriginFormatError("Unsupported native legend column spacing")
    columns = int(columns)
    spaces, fraction = divmod(round(spacing * 100 / SPACE_EM), 100)
    separator = " " * spaces + (rf"\p{fraction}( )" if fraction else "")
    lines = legend_rows([v for _, v in table.entries], columns)
    result = "\r\n".join(separator.join(row) for row in lines)
    if table.heading:
        result = table.heading + "\r\n" + result
    check = read(result)
    if [v for _, v in check.entries] != [v for _, v in table.entries] or not math.isclose(
        check.spacing, spacing
    ):
        raise OriginFormatError("Ambiguous native legend column gap")
    return result.encode()


def heading_values(raw, body):
    """The one heading line has the legend's base font with optional relative sizes."""
    label = origintext.parse(raw)
    if label.style or not origintext.literal_label(label.text) or not label.text.isprintable():
        raise OriginFormatError("Unsupported native legend heading")
    return label.text, round(label.fontsize(body), 2)
