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


def renumber(data, numbers):
    """Follow the actual DataPlot after a move, preserving key order and styling."""
    entries = read(data.decode()).entries
    result = bytearray(data)
    for pos, cell in sorted(entries, reverse=True):
        key = _KEY.match(cell)
        number = int(key[0][3:-1])
        if not 1 <= number <= len(numbers):
            raise OriginFormatError("Invalid legend plot number")
        result[pos : pos + key.end()] = f"\\l({numbers[number - 1]})".encode()
    return result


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


def _relative_size(size, base):
    """Encode the inspector's hundredths of a point using whole native percentages."""
    if any(type(v) not in (int, float) or not 0 < v <= 32767 for v in (size, base)):
        raise OriginFormatError("Invalid native heading size")
    if size == base:
        return ()

    def factors(prefix, scaled):
        last = round(size * 100 / scaled)
        if 1 <= last <= 1000 and round(scaled * last / 100, 2) == size:
            return (*prefix, last)
        return None

    if simple := factors((), base):
        return simple
    # E.g. 10 pt over a 24 pt body cannot be written as a single integer
    # percentage. Nested whole-line size runs let the body change independently.
    choices = sorted(range(1, 1001), key=lambda n: abs(n - 100))
    for first in choices:
        if pair := factors((first,), base * first / 100):
            return pair
    for first in choices:
        scaled = base * first / 100
        for second in choices:
            if triple := factors((first, second), scaled * second / 100):
                return triple
    raise OriginFormatError("Unsupported native heading size")


def set_heading(data: bytes, *, title, size, body) -> bytes:
    lines = data.decode().splitlines(keepends=True)
    if not lines or not isinstance(title, str):
        raise OriginFormatError("Invalid legend heading")
    if not _KEY.match(lines[0]):
        lines.pop(0)
    if not lines or not _KEY.match(lines[0]):
        raise OriginFormatError("Missing legend key after heading")
    if title:
        if not origintext.literal_label(title) or not title.isprintable():
            raise OriginFormatError("Unsupported native legend heading")
        text = title
        for percentage in reversed(_relative_size(size, body)):
            text = rf"\p{percentage}({text})"
        if heading_values(text, body) != (title, size):
            raise OriginFormatError("Ambiguous native legend heading")
        lines.insert(0, text + "\r\n")
    return "".join(lines).encode()


def states_paint(raw):
    """Whether this file's legend pen and brush alone say what box is painted.

    Measured on Origin 2027 (10.4): a new graph's legend carries the cached
    frame flag (128) with no ink, and Origin paints no box.
    """
    return raw.startswith(b"CPYUA 4.3836 ")


def shadowed(brush):
    """10.4 ``legend.background=2``: a solid offset shadow, which is not drawn here."""
    return len(brush) < 60 or brush[59] != 0


# The strip and the gap after it, in em.
_KEY_INDENT = 2.55
# Arial advance widths of ASCII 32-126, in 2048ths of an em.
_ARIAL = (
    569, 569, 727, 1139, 1139, 1821, 1366, 391, 682, 682, 797, 1196, 569, 682, 569, 569,
    1139, 1139, 1139, 1139, 1139, 1139, 1139, 1139, 1139, 1139, 569, 569, 1196, 1196, 1196,
    1139, 2079, 1366, 1366, 1479, 1479, 1366, 1251, 1593, 1479, 569, 1024, 1366, 1139, 1706,
    1479, 1593, 1366, 1593, 1479, 1366, 1251, 1479, 1366, 1933, 1366, 1366, 1251, 569, 569,
    569, 961, 1139, 682, 1139, 1139, 1024, 1139, 1139, 569, 1139, 1139, 455, 455, 1024, 455,
    1706, 1139, 1139, 1139, 1139, 682, 1024, 569, 1139, 1024, 1479, 1024, 1024, 1024, 684,
    532, 684, 1196,
)  # fmt: skip


def _simsun(char):
    return 0.5


def _arial(char):
    return _ARIAL[ord(char) - 32] / 2048 if " " <= char <= "~" else 0.5


def key_position(name, size, width, *, auto):
    """Whether a one-line ``name`` goes under the strip, or ``None`` if unsure.

    The project does not state the font: it is the Windows install's default,
    SimSun on Chinese systems and Arial elsewhere. A box Origin fitted to the
    name in SimSun settles it; otherwise both fonts must agree.
    """
    fitted = key_layout(name, size, 10**6, auto=auto)
    if fitted is not None and len(fitted[1]) == 1:
        one_line = size * (_KEY_INDENT + sum(1.0 if c >= "\u2e80" else 0.5 for c in name))
        if name.isprintable() and abs(width - one_line) <= 0.5 + 0.01 * width:
            return False
    found = set()
    for latin in (_simsun, _arial):
        laid = key_layout(name, size, width, auto=auto, latin=latin)
        if laid is None or len(laid[1]) > 1:
            return None
        found.add(laid[0])
    return found.pop() if len(found) == 1 else None


def key_overflows(name, size, width, room, *, auto):
    """Whether a ``name`` drawn beside the strip in Arial runs past the page.

    ``room`` is the distance in pt from the box's left edge to the page's right
    edge.  With Arial, Origin then writes the name under the strip when the box
    is narrower than the line; only that one-line layout is answered ``True``.
    """
    if size * (_KEY_INDENT + sum(_arial(c) if c.isascii() else 1.0 for c in name)) <= room:
        return False
    laid = key_layout(name, size, width, auto=auto, latin=_arial)
    return laid is not None and laid[0] and len(laid[1]) == 1


def key_layout(name, size, width, *, auto, latin=_simsun):
    """Where Origin writes a 10.4 image key's ``name`` in a box ``width`` pt wide.

    Returns ``(under, lines)``: whether the name starts under the colour strip,
    and the text of each line. ``auto`` is the matrix's own name (``%(1)``),
    laid out as a column: beside the strip with a hanging indent when every
    word fits there, else under it across the box. A typed caption is one
    paragraph: it starts after the strip and continues at the left edge.

    Words break at spaces, CJK text between any two characters. ``latin`` is
    the em width of an ASCII character (0.5 in SimSun); a CJK character is
    1 em. Other characters may be anything up to that; ``None`` when that
    decides it.
    """
    narrow, wide = (_key_layout(name, size, width, auto, latin, other) for other in (0.25, 1.0))
    return narrow if narrow == wide else None


def _key_layout(name, size, width, auto, latin, other):
    words = re.findall(r" +|[\u2e80-\uffff]|[^ \u2e80-\uffff]+", name)

    def measure(text):
        return size * sum(
            latin(c) if c.isascii() else 1.0 if c >= "\u2e80" else other for c in text
        )

    room = width + 1  # the stored box is in whole page units
    column = room - _KEY_INDENT * size
    if auto:
        under = any(measure(word) > column for word in words if word.strip())
        first = rest = room if under else column
    else:
        under = bool(words) and measure(words[0]) > column
        first, rest = room if under else column, room
    lines, line, gap = [], "", ""
    for word in words:
        if not word.strip():
            gap = word
        elif line and measure(line + gap + word) > (rest if lines else first):
            lines.append(line)
            line, gap = word, ""
        else:
            line, gap = line + gap + word, ""
    return under, [*lines, line]
