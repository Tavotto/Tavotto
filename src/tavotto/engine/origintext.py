"""Whole-label Origin font escapes shared by project import and native writeback."""

from __future__ import annotations

import contextlib
import itertools
import math
import re
import unicodedata
from contextvars import ContextVar
from dataclasses import dataclass, replace
from fractions import Fraction

from .. import richtext
from . import opju, origincolumns
from .chartmodel import windows_font_metrics as windows_font_metrics
from .opju import CLASSIC_COLORS, OriginFormatError
from .patchspec import with_patch_value

_WRAPPER = re.compile(r"\\(?:f:([^()\\]+)|([bi])|[pP]([1-9][0-9]{0,4})|c([1-9][0-9]{0,7}))\(")
# Origin's text-tool defaults are application preferences. Viewer renders the
# inherited-size control at 10 pt. Keep that fallback visible on import.
INHERITED_SIZE_PT = 10
# Family used by the Windows Viewer when the project inherits the application font.
INHERITED_FAMILY = "Arial"

# The text style stores the integer size at 4 and a further half point in
# bit 2 at 9. Neighbouring flags are independent of that size.
HALF_POINT_BYTE = 9
HALF_POINT_MASK = 0x04


def literal_label(value):
    return (
        isinstance(value, str)
        and 0 < len(value) <= 8192
        and not re.search(r"[\x00\r\\]|[$%]\(|%[A-Za-z]", value)
    )


def page_points(nominal, scale):
    """Keep decimal edits stable across JSON, e.g. 22 pt at 83% is 18.26 pt."""
    if scale == 1:
        return nominal
    return float(Fraction(str(nominal)) * Fraction(str(scale)))


# The low and high words of an Origin font DWORD straddle rotation and size.
# These two identities were checked against the generating project and a
# Windows Viewer control switching only the two words on the same title.
# The four ID bytes Origin 2027 stores for a tick or legend font, measured by
# saving one graph per face.
FONT_FAMILIES = {
    bytes.fromhex(code): name
    for code, name in (
        ("e96c2022", "Arial"),
        ("696eb345", "Times New Roman"),
        ("b669022c", "Calibri"),
        ("af610230", "Cambria"),
        ("2377c235", "Courier New"),
        ("b1499250", "Segoe UI"),
        ("c1619544", "Verdana"),
        ("be618638", "Georgia"),
        ("5a61131c", "Tahoma"),
        ("4273c235", "Consolas"),
        ("528b4415", "SimSun"),
        ("7e8745a6", "NSimSun"),
        ("698be82e", "SimHei"),
        ("e38144a3", "Microsoft YaHei"),
        ("768b25c4", "KaiTi"),
        ("7c83e3e6", "FangSong"),
        ("7db7260d", "DengXian"),
    )
}


# The nine native values attach a horizontal/vertical point on the unrotated
# text cell. The page rotates that entire cell for an ordinate title.
_TITLE_HA = {"left": 0, "right": 2, "center": 6}
_TITLE_VA = {"top": 0, "bottom": 8, "center": 32}
_TITLE_ALIGNMENT = {x + y: (ha, va) for ha, x in _TITLE_HA.items() for va, y in _TITLE_VA.items()}


def worksheet_columns(records):
    """Resolve both a physical column number and its short name within the owning sheet."""
    addresses = {}
    for key, source in records.items():
        col = source.labels
        if col is None:
            continue
        sheet = (col.book, col.sheet, col.sheet_uid)
        for selector in (col.short.casefold(), col.column_index):
            if selector is not None:
                address = (*sheet, selector)
                addresses[address] = None if address in addresses else key
    return addresses


def worksheet_column(addresses, owner, selector):
    if owner is None or owner.sheet is None:
        raise OriginFormatError("Missing worksheet for a column label")
    if selector.isdigit():
        if selector.startswith("0") or len(selector) > 5:
            raise OriginFormatError("Unsupported worksheet column number")
        selector = int(selector) - 1
    else:
        selector = selector.casefold()
    key = addresses.get((owner.book, owner.sheet, owner.sheet_uid, selector))
    if key is None:
        raise OriginFormatError("Unresolved worksheet column label")
    return key


_CELL = re.compile(
    r"%\(\s*([1-9][0-9]{0,4})\s*,\s*@WT\s*,\s*([^\s,()]+)\s*,\s*([1-9][0-9]{0,5})\s*,\s*W\s*\)",
    re.I,
)


def numeric_cell(text, raw, curves, records, addresses, columns, layout):
    match = _CELL.fullmatch(text)
    if not match:
        return None
    plot, selector, index = match.groups()
    if int(plot) > len(curves) or curves[int(plot) - 1][2] not in records:
        return None
    owner = records[curves[int(plot) - 1][2]].labels
    key = worksheet_column(addresses, owner, selector)
    rec = records[key]
    row = int(index) - 1
    fmt = origincolumns.worksheet_number_format(raw, rec)
    if key not in columns:
        # Trailing empty cells can be allocated even on a one-value worksheet.
        # Only expose the contiguous numeric extent. Writeback preserves the remaining cells.
        values = opju._column(raw, rec, opju.MAX_JSON_NODES - sum(map(len, columns.values())))
        while values and type(values[-1]) in (int, float) and opju.is_missing(values[-1]):
            values.pop()
        if row >= len(values) or not all(
            type(v) in (float, int) and math.isfinite(v) and not opju.is_missing(v) for v in values
        ):
            return None
        columns[key] = values
        if layout is not None:
            layout.setdefault("worksheet_views", {})[key] = rec, range(len(values))
    if row >= len(columns[key]) or type(columns[key][row]) not in (float, int):
        return None
    return dict(column=key, row=row, number_format=fmt)


def is_button(header):
    """Button Up objects are controls, even if their action is empty."""
    return header[57] == 1


def cell_notes(
    raw,
    curves,
    records,
    columns,
    layout,
    notes,
    locations,
    anchors_by_name,
    families,
    rotations,
    note_colors,
    unit,
    page_size,
    frame_rect,
    fields,
):
    """Build figure text from a live worksheet value and its native page or layer anchor."""
    w, h = page_size
    number = 1
    addresses = worksheet_columns(records)
    for key, (native, box, size, _, color) in notes.items():
        anchor = anchors_by_name.get(key)
        if not anchor or anchor[0] or anchor[2] not in (0, 1) or "@WT" not in native.upper():
            continue
        try:
            label = parse(native)
            if label.style.get("color", color) is None:
                continue
            source = numeric_cell(label.text, raw, curves, records, addresses, columns, layout)
        except OriginFormatError:
            continue
        if source is None:
            continue
        sid = f"note{number}"
        owner = "text:" + sid
        payload, head = locations[key]
        hdr = opju.sparse(raw[slice(*head)], 0, 58)
        reference = (0, 0, w, h) if anchor[2] == 1 else frame_rect
        fx, fy = anchor[1]
        x, top, width, height = reference
        baseline = (box[3] - box[1]) * unit * 0.8
        appearance = dict(label.style)
        if key in families:
            appearance.setdefault("fontfamily", families[key] or INHERITED_FAMILY)
        if rotations.get(key):
            appearance["rotation"] = rotations[key]
        if hdr[40] & 16 or is_button(hdr):
            appearance["visible"] = False
        ink = appearance.pop("color", color)
        item = dict(
            id=sid,
            node=sid,
            text="",
            fontsize=label.fontsize(size or INHERITED_SIZE_PT),
            color=ink,
            cell_value=source,
        )
        if anchor[2] == 1:
            item.update(x=x + fx * width, y=top + fy * height + baseline)
        else:
            item.update(
                x=0.0, y=-baseline, data_anchor=dict(axes="axis", x=fx, y=1 - fy, space="axes")
            )
        if fields is not None:
            for prop in ("fontsize", "weight", "style", "fontfamily", "rotation"):
                fields[owner, prop] = payload, None, "text_format"
            fields[owner, "color"] = (
                (payload, None, "text_format")
                if "color" in label.style
                else (head, note_colors[key], "text_color")
            )
            if not is_button(hdr):
                fields[owner, "visible"] = head, 40, "object_visible"
            fields[owner, "pos_frac"] = (
                (head, (w, h, reference, baseline), "note_anchor")
                if anchor[2] == 1
                else (head, sid, "layer_note_anchor")
            )
        yield key, item, appearance
        number += 1


def title_alignment(style):
    pair = _TITLE_ALIGNMENT.get(style[8]) if len(style) > 8 else None
    return dict(zip(("ha", "va"), pair, strict=True)) if pair else None


def set_title_alignment(style, edits):
    current = title_alignment(style)
    if current is None:
        raise OriginFormatError("Unknown native axis title alignment")
    current.update(edits)
    if current["ha"] not in _TITLE_HA or current["va"] not in _TITLE_VA:
        raise OriginFormatError("Unsupported native axis title alignment")
    style[8] = _TITLE_HA[current["ha"]] | _TITLE_VA[current["va"]]


# Origin's Greek run uses the Adobe Symbol keyboard layout.
_GREEK = dict(
    zip(
        "abgdezhqiklmnxoprstufcywABGDEZHQIKLMNXOPRSTUFCYW",
        "αβγδεζηθικλμνξοπρστυφχψωΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩ",
        strict=True,
    )
)
_RAISED = dict(zip("0123456789+-o", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻ᵒ", strict=True))
_MIXED_SUBSCRIPT = {v: k for k, v in richtext.SUBSCRIPT_BASE.items()} | dict(
    zip("ijruv", "ᵢⱼᵣᵤᵥ", strict=True)
)
_LOWERED = {c: g for c, g in _MIXED_SUBSCRIPT.items() if c in "0123456789+-x"}
_INLINE = re.compile(r"\\(?:([gu+=-])\(|\((40|41|a176)\)|l\(([1-9]\d{0,4})\))")


def _script(op, value, *, stacked=False):
    """Use Unicode if possible. A missing glyph must not change a species or index."""
    table = _LOWERED if op == "-" else _RAISED
    # Plain words already have an archived preview (e.g. T_s). Changing that
    # default can turn a colour-only edit into a replacement of the native text.
    if op == "-" and (stacked or not value.isalnum()):
        table = _MIXED_SUBSCRIPT
    if all(c in table or c in ". " for c in value) or re.fullmatch(
        r"\[[0-9]+(?:(?:\],\[|,)[0-9]+)*\]", value
    ):
        return "".join(table.get(c, c) for c in value)
    if value.isalnum():
        return ("_" if op == "-" else "^") + (value if len(value) == 1 else f"({value})")
    raise ValueError


def inline_caption(text, plots, script=None):
    """Build a plain preview for a mixed label. Never rewrite the source runs."""
    if len(text) > 8192 or re.search(r"[$%]\(|%[A-Za-z]|[\x00-\x09\x0b\x0c\x0e-\x1f]", text):
        return None

    native, text = text, unmarked_math(text)
    # A literal parenthesis inside a run must close before the enclosing font.
    # Unknown commands, fonts and live legend references keep the entire label.
    scales, inks = set(), set()
    # Whole-label emphasis must apply to every glyph, regardless of nesting.
    emphasis = {"b", "i"}
    glyphs = []
    # An escaped parenthesis can stand alone in panel labels such as "c)".
    # It can also pair with a literal one across styled runs.
    parentheses = []

    def visible(char, *, escaped=False):
        if char == "(":
            parentheses.append(escaped)
        elif char == ")":
            # Origin prints a closing parenthesis that ends no run.
            if parentheses:
                parentheses.pop()
        return char

    def read(pos, depth, symbol, percentages, ink=None, stacked=False, faces=""):
        if depth > 32:
            raise ValueError
        out = []
        while pos < len(text):
            char = text[pos]
            # Outside a run, literal parentheses can pair with \(40) or \(41).
            if depth and char == ")":
                return "".join(out), pos + 1
            if depth and char in "\r\n":
                raise ValueError  # Origin ends a run with its line.
            if depth and char == "(":
                emphasis.intersection_update(faces)
                inner, pos = read(pos + 1, depth + 1, symbol, percentages, ink, faces=faces)
                out.extend(("(", inner, ")"))
            elif char != "\\":
                if symbol and char.isascii() and char.isalpha():
                    char = _GREEK[char]
                if not char.isspace() and not (stacked and char == ","):
                    if script:
                        glyphs.append((pos, faces))
                    scales.add(percentages)
                    emphasis.intersection_update(faces)
                    inks.add(ink)
                out.append(char if depth else visible(char))
                pos += 1
            elif match := _WRAPPER.match(text, pos):
                face = match[1]
                if face:
                    face = face.removeprefix("Default: ").removeprefix("默认: ")
                    if face not in (
                        "Arial",
                        "Times New Roman",
                        "Courier New",
                        "宋体",
                        "SimSun",
                        "Symbol",
                        "g",
                    ):
                        raise ValueError
                size = percentages + (int(match[3]),) if match[3] else percentages
                inner, pos = read(
                    match.end(),
                    depth + 1,
                    symbol if not face else face == "Symbol",
                    size,
                    int(match[4]) if match[4] else ink,
                    faces=faces + (match[2] or ""),
                )
                if face == "g" and not all(c in _GREEK.values() for c in inner):
                    raise ValueError
                out.append(inner)
            elif match := _INLINE.match(text, pos):
                pos = match.end()
                if match[2]:
                    emphasis.intersection_update(faces)
                    inks.add(ink)
                    if match[2] == "a176":
                        if not symbol:
                            raise ValueError
                        out.append("°")
                    else:
                        out.append(visible(chr(int(match[2])), escaped=True))
                elif match[3]:
                    if int(match[3]) <= plots:
                        raise ValueError
                    # An absent sample reserves a blank, as on the printed page.
                    out.append("\u2003\u2003")
                else:
                    op = match[1]
                    start = len(glyphs)
                    inner, pos = read(
                        pos, depth + 1, symbol or op == "g", percentages, ink, op == "=", faces
                    )
                    if op == "=":
                        lower, upper = inner.split(",")
                        if script:
                            inner = script(op, (lower, upper), glyphs[start:])
                        else:
                            inner = _script("-", lower, stacked=True) + _script("+", upper)
                    elif op not in "gu":  # An underline is not drawn.
                        inner = script(op, inner, glyphs[start:]) if script else _script(op, inner)
                    out.append(inner)
            else:
                raise ValueError
        if depth:
            raise ValueError
        return "".join(out), pos

    try:
        result, _ = read(0, 0, False, ())
        if not all(parentheses):
            return None
    except (ValueError, KeyError):
        return None
    if result.strip() and result != native:
        style = {}
        if "b" in emphasis:
            style["weight"] = "bold"
        if "i" in emphasis:
            style["style"] = "italic"
        if len(inks) == 1 and (selector := inks.pop()):
            try:
                style["color"] = _run_color(selector)
            except OriginFormatError:
                pass  # Still show the text with a partial-formatting notice.
        return Label(
            result.replace("\r\n", "\n"),
            (0, len(native.encode())),
            style,
            scales.pop() if len(scales) == 1 else (),
        )
    return None


# Legend samples (\l) and code points (\(40)) are not text formatting.
_SHELL = re.compile(r"\\(?:f:[^()\\]+|(?!l\()[^()\\\s]+)\(")


# Line advance on an Origin 2027 page, in ems: the descent of the line above and
# the ascent plus leading of the line below, measured on its 300 dpi exports.
# The third figure is the height one line takes in the saved text box.
# The default page font and the named faces differ; each was read off its own exports.
_LINE_EMS = {"Courier New": (0.300, 0.986, 1.222), "Arial": (0.212, 1.021, 1.053)}
_PAGE_LINE_EMS = (0.141, 0.966, 1.053)
_FIRST_BASELINE_EM = 0.85
_FACE_FIRST_BASELINE_EM = 0.93  # The named faces above.


def _line_rows(lines, family):
    for line in lines:
        scale = max((run.get("scale", 1) for run in line), default=1)
        face = next((run["family"] for run in line if "family" in run), family)
        yield scale, _LINE_EMS.get(face, _PAGE_LINE_EMS)


# Measured on Origin 2027 exports of multiline notes, in ems of the line: a
# superscript opens its line above the baseline, a subscript below it.
_SUPERSCRIPT_EM, _SUBSCRIPT_EM = 0.142, 0.248


def line_scripts(source):
    """Which native lines hold a superscript and which a subscript."""
    rows = _LINE_BREAK.split(source)[::2]
    if any("\\=(" in row for row in rows):
        raise OriginFormatError("Unresolved line positions around stacked scripts")
    return [("\\+(" in row, "\\-(" in row) for row in rows]


def line_pitch(lines, size, family=None, scripts=()):
    """Baseline distances of the lines, in the unit of ``size``."""
    rows = [(size * scale, ems) for scale, ems in _line_rows(lines, family)]
    marks = list(scripts) or [(False, False)] * len(rows)
    # The script offsets were not measured with the monospaced face.
    if len(marks) != len(rows) or (family == "Courier New" and any(map(any, marks))):
        raise OriginFormatError("Unresolved line positions around a text script")
    return [
        upper * (upper_ems[0] + _SUBSCRIPT_EM * marks[i][1])
        + lower * (lower_ems[1] + _SUPERSCRIPT_EM * marks[i + 1][0])
        for i, ((upper, upper_ems), (lower, lower_ems)) in enumerate(
            zip(rows, rows[1:], strict=False)
        )
    ]


def last_baseline(lines, height, family=None, *, scripts=(), size=0):
    """The last baseline below the top of the saved box, which holds every line.

    Plain lines follow the box alone, so a new font size keeps the text's anchor.
    Scripts change the box by no simple rule, so their lines follow the font size.
    """
    rows = list(_line_rows(lines, family))
    em, raised = height / sum(scale * ems[2] for scale, ems in rows), 0
    if any(map(any, scripts)):
        em = size
        raised = _SUPERSCRIPT_EM * scripts[0][0]
    first = _FACE_FIRST_BASELINE_EM if family in _LINE_EMS else _FIRST_BASELINE_EM
    return em * rows[0][0] * (first + raised) + sum(line_pitch(lines, em, family, scripts))


def line_height_em(face):
    """The saved height of one of several plain lines in ``face``, per em."""
    return _LINE_EMS.get(face, _PAGE_LINE_EMS)[2]


def line_count(source):
    return len(_LINE_BREAK.split(source)[::2])


def plain_box(count, height, family=None):
    """Baseline drop, box height and advance per em for a box of ``count`` plain lines.

    ``height`` is the saved box of one line.
    """
    lines = [[]] * count
    step = line_pitch([[], []], 1, family)[0]
    drop = height * 0.8 if count == 1 else last_baseline(lines, height * count, family)
    return drop, height * count, step


def has_commands(text):
    return _SHELL.search(text) is not None


def _unwrap(text, match):
    """Drop one command and its closing parenthesis, keeping what it encloses."""
    depth, pos = 0, match.end()
    while pos < len(text):
        if text.startswith(("\\(40)", "\\(41)"), pos):
            pos += 5
            continue
        if text[pos] == ")" and not depth:
            return text[: match.start()] + text[match.end() : pos] + text[pos + 1 :]
        depth += (text[pos] == "(") - (text[pos] == ")")
        pos += 1
    return text[: match.start()] + text[match.end() :]


def readable(text, plots):
    """``text`` without the commands the preview cannot read; their words stay."""
    pos = 0
    while match := _SHELL.search(text, pos):
        sample = match[0] + ("1,2)" if match[0] == "\\=(" else "x)")
        if inline_caption(sample, plots) is None:
            text = _unwrap(text, match)
        else:
            pos = match.end()
    if inline_caption(text, plots) is None:
        while match := _SHELL.search(text):
            text = _unwrap(text, match)
    return text


def readable_preview(text, plots):
    """The readable words of a note with unknown commands, and their preview."""
    source = readable(text, plots)
    preview = inline_caption(source, plots)
    return source, Label(
        preview.text if preview else source.replace("\r\n", "\n"),
        (0, len(text.encode())),
        preview.style if preview else {},
        preview.percentages if preview else (),
    )


def has_styles(text):
    return _WRAPPER.search(text) is not None or "\\u(" in text


def needs_runs(lines, common):
    """Whether any run differs from the style the whole text object can carry."""
    keys = ("weight", "style", "color", "family", "underline")
    return any(
        "scale" in run or any(run.get(key) != common.get(key) for key in keys)
        for line in lines
        for run in line
    )


def inline_runs(text, plots, *, scripted=False):
    """Split each line of a mixed label into the runs that Origin styles separately.

    Return ``(lines, common_percent)`` whose joined text equals the preview of
    ``inline_caption``. Return None for anything this walk does not fully cover.
    """
    rows = _LINE_BREAK.split(text)[::2]
    percents, lines = set(), []

    def close(line, pos):
        depth = 0
        while pos < len(line):
            if line[pos] == "\\" and line.startswith(("\\(40)", "\\(41)"), pos):
                pos += 5
                continue
            depth += (line[pos] == "(") - (line[pos] == ")")
            if depth < 0:
                return pos
            pos += 1
        raise ValueError

    def walk(line, attrs, percent, symbol, out, depth):
        if depth > 32:
            raise ValueError

        def emit(value, raw=False):
            if not raw and symbol:
                value = "".join(_GREEK.get(c, c) for c in value)
            if not value:
                return
            run = dict(attrs, percent=percent)
            if out and {k: v for k, v in out[-1].items() if k != "text"} == run:
                out[-1]["text"] += value
            else:
                out.append({"text": value, **run})

        pos = 0
        while pos < len(line):
            if line[pos] != "\\":
                emit(line[pos])
                pos += 1
            elif match := _WRAPPER.match(line, pos):
                end = close(line, match.end())
                inner, size, greek = dict(attrs), percent, symbol
                if face := match[1]:
                    face = face.removeprefix("Default: ").removeprefix("默认: ")
                    greek = face == "Symbol"
                    if face not in ("g", "Symbol"):
                        inner["family"] = face
                    elif face == "g":
                        greek = symbol
                elif match[2] == "b":
                    inner["weight"] = "bold"
                elif match[2] == "i":
                    inner["style"] = "italic"
                elif match[3]:
                    size = percent * int(match[3]) / 100
                else:
                    inner["color"] = _run_color(int(match[4]))
                walk(line[match.end() : end], inner, size, greek, out, depth + 1)
                pos = end + 1
            elif line.startswith("\\u(", pos):
                end = close(line, pos + 3)
                walk(
                    line[pos + 3 : end],
                    dict(attrs, underline=True),
                    percent,
                    symbol,
                    out,
                    depth + 1,
                )
                pos = end + 1
            elif (match := _INLINE.match(line, pos)) and match[2] in ("40", "41"):
                emit(chr(int(match[2])), raw=True)
                pos = match.end()
            elif match and match[1] in ("g", "+", "-", "="):
                end = close(line, match.end())
                piece = line[pos : end + 1]
                inner = line[match.end() : end]
                styled = _WRAPPER.search(inner) or "\\u(" in inner
                preview = None
                if not styled:
                    preview = scripted and scripted_caption(piece)
                    preview = preview or inline_caption(piece, plots)
                if not preview:
                    raise ValueError
                emit(preview.text, raw=True)
                pos = end + 1
            else:
                raise ValueError

    try:
        for row in rows:
            out = []
            walk(row, {}, 100, False, out, 0)
            percents.update(run["percent"] for run in out)
            lines.append(out)
    except (ValueError, KeyError, OriginFormatError):
        return None
    common = percents.pop() if len(percents) == 1 else 100
    for line in lines:
        for run in line:
            percent = run.pop("percent")
            if percent != common:
                run["scale"] = percent / common
    return lines, common


# The editor uses these MathText faces for both letter and numeric scripts.
_SCRIPT_FACES = {"mathbf": "b", "mathit": "i", "mathbfit": "bi"}
_NOTE_SCRIPT = re.compile(r"\$([_^])\{(?:\\([a-z]+)\{([-+a-zA-Z0-9.]+)\}|([0-9.+-]+))\}\$")


def scripted_caption(text, spans=None):
    """Build only the script runs that can be displayed as bounded math text."""
    if "$" in text or "\\=(" in text or not re.search(r"\\[+-]\(", text):
        return None

    def run(op, value, glyphs):
        match = re.fullmatch(r"([a-zA-Z0-9]+|[+-]?[0-9]+(?:\.[0-9]+)?)( *)", value)
        if not match:
            raise ValueError
        mark = "_" if op == "-" else "^"
        body, space = match.groups()
        # One contiguous operand, possibly inside nested font runs. Keep its
        # exact source range so equal text elsewhere cannot steal an edit.
        left, faces = glyphs[0]
        if len(glyphs) != len(body) or text[left : left + len(body)] != body:
            raise ValueError
        if spans is not None:
            spans.append((left, left + len(body)))
        face = next((name for name, keys in _SCRIPT_FACES.items() if set(keys) == set(faces)), None)
        if face or re.search("[a-zA-Z]", body):
            body = "\\" + (face or "mathrm") + "{" + body + "}"
        return "$" + mark + "{" + body + "}$" + space

    # Use one representation throughout a note. Mixing Unicode indices and math
    # runs can lose glyphs (e.g. the 4 in PO4). Keep other labels literal.
    label = inline_caption(text, 0, run)
    if (
        label
        and "$" in label.text
        and len(label.text) <= 8192
        and all(c.isascii() or c in _GREEK.values() for c in label.text)
    ):
        return label
    return None


# Titles and legend labels draw every raised or lowered run as a formula, so the
# export holds the same glyphs the preview does (no face holds ⁻ ⁺ or most letters).
_OPERAND_CHARS = re.compile(r"([A-Za-zΑ-ω0-9+\-−.,*'()/]+(?: [A-Za-zΑ-ω0-9+\-−.,*'()/]+)*)( *)")
_WORD_FACE = re.compile(r"\\([bi])\(([A-Za-z0-9]+)\)")


def _operand(value):
    """One script operand as formula text; ``mathtext.default`` keeps letters upright.

    Bare letters take the label's face, as the export does; ``\\mathrm`` would not.
    """
    match = _OPERAND_CHARS.fullmatch(value)
    if not match:
        raise ValueError
    body, space = match.groups()
    body = body.replace(" ", "\\ ")
    return body, space


def _symbol_spans(text):
    """Where a font run decides which letters are drawn, as (start, stop) pairs."""
    spans, opened = [], []
    openers = {m.end() - 1 for m in re.finditer(r"\\(?:g|f:[^()\\]*)\(", text)}
    for at, char in enumerate(text):
        if char == "(":
            opened.append(at)
        elif char == ")" and opened:
            start = opened.pop()
            if start in openers:
                spans.append((start, at))
    return spans


def formula_caption(text, plots=0):
    """A title or legend label whose scripts are formulas, or None to read it as before.

    Literal dollars stay with the earlier reading, which draws them as written, and
    so does a line holding characters the formula faces lack.
    """
    if "$" in text or not re.search(r"\\[+\-=]\(", text):
        return None

    def run(op, value, glyphs):
        if op == "=":
            lower, upper = value
            (low, _), (high, space) = _operand(lower), _operand(upper)
            return "$_{" + low + "}^{" + high + "}$" + space
        body, space = _operand(value)
        return "$" + ("_" if op == "-" else "^") + "{" + body + "}$" + space

    label = inline_caption(text, plots, run)
    # An italic or bold word beside upright ones is its own formula; a face the
    # whole label shares is already the label's style.
    words = {}
    letters = _symbol_spans(text)
    for match in reversed(list(_WORD_FACE.finditer(text))):
        if any(start <= match.start() < stop for start, stop in letters):
            continue  # ``\g(\i(n))`` is ν: the run around the word names its letters.
        key = {"b": "weight", "i": "style"}[match[1]]
        if label and key not in label.style:
            mark = chr(0xE000 + len(words))
            words[mark] = f"$\\math{ {'b': 'bf', 'i': 'it'}[match[1]] }{{{match[2]}}}$"
            text = text[: match.start()] + mark + text[match.end() :]
    if words:
        label = inline_caption(text, plots, run)
        if label:
            label = replace(label, text=label.text.translate(str.maketrans(words)))
    if label and len(label.text) <= 8192 and all(ord(c) < 0x2E80 for c in label.text):
        return label
    return None


def unstated_scripts(native, shown):
    """Whether ``shown`` writes a native script as a mark or a character faces lack."""
    if not re.search(r"\\[+\-=]\(", native):
        return False
    return any((mark in shown and mark not in native) for mark in "_^") or any(
        char in _UNSCRIPT and char not in _HELD_SCRIPTS for char in shown
    )


def script_operand_edits(source, text):
    """Return UTF-8 spans only if replacing the operands explains the entire change."""
    spans = []
    matches = list(_NOTE_SCRIPT.finditer(text))
    if not scripted_caption(source, spans) or len(spans) != len(matches):
        return None
    edits = {}
    candidate = source
    for (a, b), match in zip(reversed(spans), reversed(matches), strict=True):
        body = match[3] or match[4]
        if source[a:b] != body:
            left = len(source[:a].encode())
            edits[left, left + b - a] = body.encode()
            candidate = candidate[:a] + body + candidate[b:]
    preview = scripted_caption(candidate)
    return edits if preview and preview.text == text else None


def native_script_edit(text):
    """Only encode edits which reproduce exactly through the same note reader."""
    if not isinstance(text, str) or len(text) > 8192 or "$" not in text:
        return None

    def run(match):
        marker = r"\-(" if match[1] == "_" else r"\+("
        body = match[3] or match[4]
        for face in _SCRIPT_FACES.get(match[2], ""):
            body = "\\" + face + "(" + body + ")"
        return marker + body + ")"

    native = _NOTE_SCRIPT.sub(run, text)
    preview = scripted_caption(native)
    return native if preview and preview.text == text else None


# What a reader turns back into these characters. Letters lowered to Unicode are
# left alone: a lowered letter run reads back as ``_a``.
_UNSCRIPT = {glyph: ("+", char) for char, glyph in _RAISED.items()} | {
    glyph: ("-", char) for char, glyph in _LOWERED.items()
}


_SYMBOL_RUN = re.compile(r"\\g\(([^()\\]*)\)")
_GREEK_LETTERS = frozenset(_GREEK.values())


# Compatibility superscripts that ordinary text faces do hold.
_HELD_SCRIPTS = "ªº²³¹ⁿ™℠"


# Objects (gids) whose wording a save writes as characters, not as runs, after the
# run form could not be read back. Named by object: two labels may share wording.
AS_CHARACTERS: ContextVar[frozenset] = ContextVar("origin_text_as_characters", default=frozenset())


# A title often reads its wording from a worksheet label, so the writer offers
# every Symbol letter the project stores, not only those of the replaced text.
PROJECT_SYMBOLS: ContextVar[frozenset] = ContextVar("origin_project_symbols", default=frozenset())


@contextlib.contextmanager
def writing_as_characters(gids):
    """Writers inside keep these objects' wording as characters (``AS_CHARACTERS``)."""
    token = AS_CHARACTERS.set(frozenset(gids))
    try:
        yield
    finally:
        AS_CHARACTERS.reset(token)


# Page texts an older panel shows as the characters they are: saved the same way.
# By object, not by wording: a title may spell the same text and mean the formula.
LITERAL_FORMULAS: ContextVar[frozenset] = ContextVar("origin_literal_formulas", default=frozenset())


@contextlib.contextmanager
def writing_formulas_literally(gids):
    """Writers inside state these objects' wording as characters, formulas included."""
    token = LITERAL_FORMULAS.set(frozenset(gids))
    try:
        yield
    finally:
        LITERAL_FORMULAS.reset(token)


def drawn_as_formula(value, original, formulas):
    """Whether the preview parses a page text's ``$…$``; a save writes what it shows.

    ``formulas`` is the model's ``page_formulas``. Without it only the script
    runs a native caption already had are parsed.
    """
    label = scripted_caption(original)
    if label and (value == label.text or native_script_edit(value)):
        return True
    return formulas and writable_formula(value, original)


def symbol_letters(text):
    """The letters ``text`` states through Symbol runs."""
    return frozenset(c for run in _SYMBOL_RUN.findall(text) for c in run if c in _GREEK)


def has_runs(text):
    """Whether saving ``text`` could turn some characters into Origin runs."""
    return any(char in _UNSCRIPT or char in _GREEK_LETTERS for char in text)


def rare_scripts(text, source=""):
    """Raised and lowered characters ordinary faces may lack, when written as characters."""
    return {
        char
        for char in text
        if unicodedata.decomposition(char).split(" ")[0] in ("<super>", "<sub>")
        and char not in _HELD_SCRIPTS
        and char not in source
    }


def unwritable_scripts(text, source=""):
    """Those of ``rare_scripts`` that no run can state either."""
    return rare_scripts(text, source) - _UNSCRIPT.keys()


# 编辑器的“上标 / 下标”按钮写的是 mathtext（``x$^{2}$``）。存回时写成 Origin 的
# 上下标 run，外面套一层 ``\p100``：它不改字号，只让重读认出这是按钮写的，
# 仍读成 mathtext（能接着取消），文件里原有的 ``\+(…)`` 照旧读成上标字符。
_DOLLAR = re.compile(r"(?<!\\)\$")
_MATH = re.compile(r"(?<!\\)\$((?:\\.|[^$\\])*)\$")
# 编辑框的写法：``\mathrm`` 直立，``\mathit`` / ``\mathbf`` / ``\mathbfit`` 带样式；裸写的字母
# 只有手打源码才会出现，多套一层身份记号好读回原写法。正文里只认这几种转义。
_LITERAL = r"(?:[^{}\\^_$\s]|\\[ {}$%_])+"
_STYLED = re.compile(rf"\\(mathit|mathbfit|mathbf|mathrm)\{{({_LITERAL})\}}")
_MATH_SCRIPT = re.compile(
    rf"([_^])(?:\{{((?:\\[a-z]+\{{{_LITERAL}\}})|[^{{}}\\^_$\s]+)\}}|([^{{}}\\^_$\s]))"
)
_SCRIPT_BODY = rf"(?:\\[a-z]+\{{{_LITERAL}\}}|[^{{}}\\^_$\s]+)"
_MATH_STACKED = re.compile(rf"_\{{({_SCRIPT_BODY})\}}\^\{{({_SCRIPT_BODY})\}}")
_STYLE_RUNS = {"mathit": r"\i({})", "mathbf": r"\b({})", "mathbfit": r"\b(\i({}))", "mathrm": "{}"}
_OPERAND = r"((?:[^()\\]|\([^()\\]*\)|\\\(4[01]\))+?)"
_WRAPPED = (
    rf"(?:\\b\(\\i\({_OPERAND}\)\)|\\i\({_OPERAND}\)|\\b\({_OPERAND}\)"
    rf"|\\p100\({_OPERAND}\)|{_OPERAND})"
)
_MARKED_SCRIPT = re.compile(rf"\\p100\(\\([+-])\({_WRAPPED}\)\)")
_MARKED_STYLE = re.compile(
    rf"\\p100\((?:\\b\(\\i\({_OPERAND}\)\)|\\i\({_OPERAND}\)|\\b\({_OPERAND}\))\)"
)
# 公式命令 → Symbol 字体里的字母，写和读回共用。命令名以 mathtext 认得的为准；
# 字形对照真 Origin：f 是直穿的 ϕ，j 是卷曲的 φ，e 是圆弧的 ε。``\epsilon`` 不收。
_GREEK_COMMANDS = dict(
    pair.split(":")
    for pair in (
        "alpha:a beta:b gamma:g delta:d varepsilon:e zeta:z eta:h theta:q iota:i kappa:k "
        "lambda:l mu:m nu:n xi:x pi:p rho:r sigma:s tau:t upsilon:u phi:f varphi:j chi:c "
        "psi:y omega:w Gamma:G Delta:D Theta:Q Lambda:L Xi:X Pi:P Sigma:S Upsilon:U "
        "Phi:F Psi:Y Omega:W"
    ).split()
)
_MARKED_GREEK = re.compile(r"\\p100\(\\g\(([A-Za-z])\)\)")
_MARKED_STACKED = re.compile(rf"\\p100\(\\=\({_WRAPPED},{_WRAPPED}\)\)")
_MARKED_RUNS = (_MARKED_STACKED, _MARKED_SCRIPT, _MARKED_GREEK, _MARKED_STYLE)


def is_math(text):
    """Matplotlib's rule: an even, nonzero number of unescaped dollar signs."""
    count = len(_DOLLAR.findall(text))
    return count > 0 and count % 2 == 0


def math_runs(text, source=""):
    """Spell the editor's formulas as Origin runs; refuse what no run can state.

    Dollar signs the replaced text already stored are its own characters.
    """
    # An escaped dollar is the editor's spelling of a plain one.
    plain = "\\$" in source
    if not is_math(text):
        return text if plain else text.replace("\\$", "$")

    def run(match):
        if match[0] in source:
            return match[0]
        body = match[1]
        if stacked := _MATH_STACKED.fullmatch(body):
            lower, upper = (_formula_operand(part) for part in stacked.groups())
            return f"\\p100(\\=({lower},{upper}))"
        if script := _MATH_SCRIPT.fullmatch(body):
            operand = _formula_operand(script[2] or script[3])
            return f"\\p100(\\{'+' if script[1] == '^' else '-'}({operand}))"
        if (styled := _STYLED.fullmatch(body)) and styled[1] != "mathrm":
            return f"\\p100({_STYLE_RUNS[styled[1]].format(_spelled(styled[2]))})"
        if body.startswith("\\") and (letter := _GREEK_COMMANDS.get(body[1:])):
            symbol = f"\\g({letter})"
            return f"\\p100({symbol})"
        raise OriginFormatError("Unsupported formula in Origin text")

    written = _MATH.sub(run, text)
    return written if plain else written.replace("\\$", "$")


def _formula_operand(content):
    """One script's operand as the text of an Origin run."""
    if styled := _STYLED.fullmatch(content):
        return _STYLE_RUNS[styled[1]].format(_spelled(styled[2]))
    if content.startswith("\\"):
        raise OriginFormatError("Unsupported formula in Origin text")
    operand = _spelled(content)
    # Bare letters are hand typed; the second mark reads them back that way.
    return f"\\p100({operand})" if any(char.isalpha() for char in content) else operand


def _spelled(literal):
    """A formula's literal body as the text of one run."""
    return _escaped(re.sub(r"\\([ {}$%_])", r"\1", literal))


def writable_formula(text, source=""):
    """Whether saving ``text`` over ``source`` turns a formula into Origin runs."""
    try:
        return math_runs(text, source) != text
    except opju.OriginFormatError:
        return False


def printed_formula(text, source=""):
    """A new ``$^{…}$`` that other dollar signs keep from being read as a formula."""
    return not is_math(text) and any(
        found[0] not in source for found in re.finditer(r"\$[_^]\{[^{}$]*\}\$", text)
    )


def unmarked_math(text):
    """Read the runs ``math_runs`` wrote back as the formulas they came from."""
    if "\\p100(" not in text:
        return text
    # The file's own dollars must not pair with the formulas read back.
    if "$" in text and any(run.search(text) for run in _MARKED_RUNS):
        text = text.replace("$", "\\$")

    def body(operand):
        operand = operand.replace("\\(40)", "(").replace("\\(41)", ")")
        return re.sub(r"([ {}$%_])", r"\\\1", operand)

    def operand(groups):
        styles = ("mathbfit", "mathit", "mathbf", None, "mathrm")
        style, value = next(
            (style, value) for style, value in zip(styles, groups, strict=True) if value is not None
        )
        content = body(value)
        if style == "mathrm" and not any(char.isalpha() for char in value):
            style = None
        return f"\\{style}{{{content}}}" if style else content

    def script(match):
        return f"${'^' if match[1] == '+' else '_'}{{{operand(match.groups()[1:])}}}$"

    def stacked(match):
        return f"$_{{{operand(match.groups()[:5])}}}^{{{operand(match.groups()[5:])}}}$"

    def styled(match):
        style, operand = next(
            (style, value)
            for style, value in zip(("mathbfit", "mathit", "mathbf"), match.groups())
            if value is not None
        )
        return f"$\\{style}{{{body(operand)}}}$"

    def greek(match):
        for name, letter in _GREEK_COMMANDS.items():
            if letter == match[1]:
                return f"$\\{name}$"
        # mathtext 没有这个字母的命令（如大写 Alpha）：还原成字符，绝不写出解不了的公式。
        return _GREEK.get(match[1], match[0])

    return _MARKED_STYLE.sub(
        styled,
        _MARKED_GREEK.sub(greek, _MARKED_SCRIPT.sub(script, _MARKED_STACKED.sub(stacked, text))),
    )


_CAPTION_GID = re.compile(r"(?:^|\.)(?:[xy]label|legend\.texts_\d+)$")


def spelled_scripts(overrides, stored):
    """Overrides with typed script characters of titles and legend labels as formulas.

    ``formula_caption`` reads the saved runs as formulas, so a save states them that
    way too. None when nothing changes. ``stored`` is each object's wording before
    the edit: characters the file holds stay characters.
    """
    spelled = [
        with_patch_value(p, scripts_as_formulas(p["value"], stored.get(p["gid"])))
        if p["prop"] == "text"
        and isinstance(p["value"], str)
        and _CAPTION_GID.search(p["gid"])
        and p["gid"] not in AS_CHARACTERS.get()
        else p
        for p in overrides
    ]
    return spelled if spelled != list(overrides) else None


def scripts_as_formulas(text, source=None):
    """``text`` with the raised and lowered characters ``source`` lacks as formulas."""
    chars = "".join(char for char in _UNSCRIPT if char not in (source or ""))
    if not any(char in text for char in chars):
        return text
    if not is_math(text):
        text = _DOLLAR.sub(r"\$", text)  # A dollar beside a formula is a character.

    def formula(match):
        run = [_UNSCRIPT[char] for char in match[0]]
        return "".join(
            f"${'^' if mark == '+' else '_'}{{{''.join(char for _, char in group)}}}$"
            for mark, group in itertools.groupby(run, key=lambda pair: pair[0])
        )

    return re.sub(f"[{re.escape(chars)}]+", formula, text)


def native_scripts(text, source=""):
    """Write raised and lowered characters as the Origin runs they were read from.

    Few Origin fonts hold "ᵒ", so the bare character is drawn from another face,
    on the baseline. One the replaced text already stored as a character stays one,
    and so does a character no run can state; the save says those may look different.
    """
    # A Greek letter read from a Symbol run goes back into one.
    symbols = PROJECT_SYMBOLS.get() | symbol_letters(source)
    scripts = {_GREEK[char]: ("g", char) for char in symbols}
    scripts |= _UNSCRIPT
    scripts = {glyph: run for glyph, run in scripts.items() if glyph not in source}
    result, run, operand = [], None, ""
    for char in [*text, ""]:
        mark, plain = scripts.get(char, (None, char))
        if mark != run:
            if run:
                result.append(f"\\{run}({operand})")
            run, operand = mark, ""
        if mark:
            operand += plain
        else:
            result.append(plain)
    return "".join(result)


def scientific_text(text, *, lowered=False):
    """Turn representable Origin symbol and raised-character runs into Unicode text.

    ``lowered`` also reads the lowered runs ``native_scripts`` writes.
    """
    text = unmarked_math(text)

    def substitute(match):
        if match[1] == "f:g":
            return match[2] if all(c in _GREEK.values() for c in match[2]) else match[0]
        table = _GREEK if match[1] == "g" else _LOWERED if match[1] == "-" else _RAISED
        return (
            "".join(table[c] for c in match[2]) if all(c in table for c in match[2]) else match[0]
        )

    ops = r"g|f:g|\+|-" if lowered else r"g|f:g|\+"
    return re.sub(rf"\\({ops})\(([^()]+)\)", substitute, text)


def display_caption(text, diagnostics):
    """Show Origin's missing glyph without putting invalid XML in the chart."""
    text = unmarked_math(text)
    safe = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "▫", text)
    if safe == text:
        return text
    diagnostics.append("text_appearance")
    # Viewer can nest raised and lowered runs around an unprintable glyph.
    # Only flatten the glyph's own wrappers. Keep unsupported markup visible.
    for _ in range(2):
        safe = re.sub(r"\\[+-]\((▫+)\)", r"\1", safe)
    return scientific_text(safe)


def native_family(record, pos=0):
    if len(record) < pos + 8:
        return None
    code = bytes(record[pos : pos + 2] + record[pos + 6 : pos + 8])
    # A zero ID inherits the application font. Its slot can still hold an
    # explicit face. An unrecognized nonzero ID has different semantics.
    return FONT_FAMILIES.get(code) if any(code) else ""


def _run_color(selector):
    value = selector - 1
    if 0 <= value < len(CLASSIC_COLORS):
        return "#" + CLASSIC_COLORS[value]
    if 0x1000000 <= value <= 0x1FFFFFF:
        return "#" + (value - 0x1000000).to_bytes(3, "little").hex().upper()
    raise OriginFormatError("Unresolved native text colour selector")


@dataclass(frozen=True)
class Label:
    text: str
    span: tuple[int, int]
    style: dict[str, str]
    percentages: tuple[int, ...]

    def fontsize(self, base):
        size = base
        for percent in self.percentages:
            size = size * percent / 100
        if not 0 < size <= 32767:
            raise OriginFormatError("Unsupported native text size")
        return size


_LINE_BREAK = re.compile(r"(\r\n|\r|\n)")


def parse(text):
    """Unwrap whole-label runs. The byte span still addresses the original UTF-8 object.

    A run ends with its line on Origin 2027: one opened around several lines styles
    the first and prints its closing parenthesis. A label styled as a whole
    therefore repeats its runs on every line, and its span is the whole object.
    """
    parts = _LINE_BREAK.split(text)
    if len(parts) == 1 or "\\" not in text:
        return _unmarked(_parse_line(text))
    lines = [_parse_line(line) if line else None for line in parts[::2]]
    shared = {(tuple(sorted(run.style.items())), run.percentages) for run in lines if run}
    if len(shared) != 1:
        raise OriginFormatError("Mixed native text formatting")
    style, percentages = shared.pop()
    parts[::2] = [line.text if line else "" for line in lines]
    return _unmarked(Label("".join(parts), (0, len(text.encode())), dict(style), percentages))


def _unmarked(label):
    return replace(label, text=unmarked_math(label.text))


def _parse_line(text):
    left, right = 0, len(text)
    style, percentages = {}, []
    while left < right and text[left] == "\\":
        if any(p.match(text, left) for p in _MARKED_RUNS):
            break
        match = _WRAPPER.match(text, left, right)
        if not match or text[right - 1] != ")":
            raise OriginFormatError("Unsupported inline text formatting")
        left, right = match.end(), right - 1
        if match[1]:
            style["fontfamily"] = match[1]
        elif match[2] == "b":
            style["weight"] = "bold"
        elif match[2] == "i":
            style["style"] = "italic"
        elif match[3]:
            percentages.append(int(match[3]))
        else:
            style["color"] = _run_color(int(match[4]))
    # Runs written from formulas stay inside the wording; readers unmark them.
    plain = text
    for pattern in _MARKED_RUNS:
        plain = pattern.sub("", plain)
    if left:
        depth = 0
        for char in plain[left : len(plain) - (len(text) - right)]:
            depth += (char == "(") - (char == ")")
            if depth < 0 or char == "\\":
                raise OriginFormatError("Mixed native text formatting")
        if depth:
            raise OriginFormatError("Unbalanced native text formatting")
    elif re.search(r"\\[^()\\\s]*\(", plain):
        raise OriginFormatError("Mixed native text formatting")
    return Label(
        text[left:right],
        (len(text[:left].encode()), len(text[:right].encode())),
        style,
        tuple(percentages),
    )


def _point_size(size):
    """Use an integer point size and, when needed, a native whole-label percentage."""
    if type(size) not in (int, float) or not math.isfinite(size) or not 0 < size <= 32767:
        raise OriginFormatError("Unsupported native font size")
    if size == int(size):
        return int(size), ()
    # Keep the nominal font close to the visible size. E.g. 10.5 pt is 105% of 10 pt.
    hundredths = Fraction(str(size)) * 100
    if hundredths.denominator != 1:
        raise OriginFormatError("This font size needs finer than a native percentage")
    n = int(hundredths)
    candidates = []
    for i in range(1, math.isqrt(n) + 1):
        if n % i == 0:
            for base, percent in ((i, n // i), (n // i, i)):
                if base <= 32767 and percent <= 99999:
                    candidates.append((base, percent))
    if not candidates:
        raise OriginFormatError("Unrepresentable native font size")
    base, percent = min(candidates, key=lambda pair: abs(pair[0] - size))
    return base, (percent,)


# The plain Origin text legend stores no fill or edge RGB when unpainted.
# Use the same initial paints for a new frame and the reversible preview.
LEGEND_FRAME_DEFAULTS = {"frame_linewidth": 1, "facecolor": "#FFFFFF", "edgecolor": "#333333"}


def legend_caption_run(caption):
    """Locate a whole styled caption, including a worksheet reference inside it."""
    try:
        label = parse(caption)
    except OriginFormatError:
        return None
    if label.percentages or label.style.keys() - {"color", "weight", "style"}:
        return None
    return label


def _color_prefix(color):
    if not isinstance(color, str) or not re.fullmatch(r"#[a-fA-F0-9]{6}", color):
        raise OriginFormatError("Unsupported native text colour")
    rgb = color[1:].upper()
    selector = (
        CLASSIC_COLORS.index(rgb) + 1
        if rgb in CLASSIC_COLORS
        else (0x1000001 + int.from_bytes(bytes.fromhex(rgb), "little"))
    )
    return f"\\c{selector}("


def sized_run(text, percentages):
    """Keep each percentage separate so nested runs retain their exact scale."""
    for percent in reversed(percentages):
        text = f"\\p{percent}({text})"
    return text


def edited(text, base, changes):
    """Return the text packet and nominal size; retain formulas inside any font escapes."""
    source = text.decode()
    try:
        label = parse(source)
    except OriginFormatError:
        # Only a shared explicit ink can be changed without flattening
        # independent runs. Keep the scripts and font escapes byte for byte.
        preview = inline_caption(source, 0)
        inks = dict(changes)
        if preview and "fontsize" in inks:
            # Each run's percentage scales the nominal size, so only that changes.
            size = inks.pop("fontsize") / preview.fontsize(1)
            if size != int(size) or not 0 < size <= 32767:
                raise
            base = int(size)
            if not inks:
                return text, base
        if preview and inks.keys() == {"color"} and "color" in preview.style:
            prefix = _color_prefix(inks["color"])
            return _WRAPPER.sub(lambda m: prefix if m[4] else m[0], source).encode(), base
        if inks and all(
            prop == "color" or _WHOLE_RUNS.get(prop, ("",))[0] == value
            for prop, value in inks.items()
        ):
            return _restyled(source, inks), base
        raise
    percentages = label.percentages
    if (
        "fontsize" in changes
        and label.fontsize(base if base > 0 else INHERITED_SIZE_PT) != changes["fontsize"]
    ):
        base, percentages = _point_size(changes["fontsize"])
    style = label.style.copy()
    for prop in ("fontfamily", "style", "weight"):
        if prop in changes:
            if prop != "fontfamily" and changes[prop] == "normal":
                style.pop(prop, None)
            else:
                style[prop] = changes[prop]
    if "color" in changes:
        style["color"] = changes["color"]
    if style == label.style and percentages == label.percentages:
        return text, base
    if style.get("weight", "bold") != "bold" or style.get("style", "italic") != "italic":
        raise OriginFormatError("Unsupported native font weight or style")
    # The wording reads formulas as ``$…$``; spell them as runs again.
    return formatted(math_runs(label.text, source), style, percentages), base


# The one value each property can add over every run, and the command it replaces.
_WHOLE_RUNS = {
    "weight": ("bold", re.compile(r"\\b\(")),
    "style": ("italic", re.compile(r"\\i\(")),
    "color": (None, re.compile(r"\\c[1-9][0-9]{0,7}\(")),
}


def _restyled(source, changes):
    """Give every line of a mixed label one new ink, weight or slant; keep the rest."""
    for prop in changes:
        while match := _WHOLE_RUNS[prop][1].search(source):
            source = _unwrap(source, match)
    parts = _LINE_BREAK.split(source)
    for i in range(0, len(parts), 2):
        line = _escaped(parts[i])
        if not line:
            continue
        if "weight" in changes:
            line = "\\b(" + line + ")"
        if "style" in changes:
            line = "\\i(" + line + ")"
        if "color" in changes:
            line = _color_prefix(changes["color"]) + line + ")"
        parts[i] = line
    return "".join(parts).encode()


def _escaped(line):
    """Spell unpaired parentheses as symbols so a run cannot close at one."""
    opened, unpaired, pos = [], [], 0
    while pos < len(line):
        if line.startswith(("\\(40)", "\\(41)"), pos):
            pos += 5
            continue
        if line[pos] == "(":
            opened.append(pos)
        elif line[pos] == ")":
            if opened:
                opened.pop()
            else:
                unpaired.append(pos)
        pos += 1
    for pos in sorted(opened + unpaired, reverse=True):
        line = line[:pos] + ("\\(40)" if line[pos] == "(" else "\\(41)") + line[pos + 1 :]
    return line


def rewrapped(caption, text):
    """Replace a caption whose lines carry different runs, keeping each line's own.

    Returns None when the caption is not a set of per-line runs, or all of its
    lines share one format: the ordinary replacement handles those.
    """
    old = _LINE_BREAK.split(caption)[::2]
    try:
        lines = [_parse_line(line) for line in old]
    except OriginFormatError:
        return None
    runs = {(tuple(sorted(run.style.items())), run.percentages) for run in lines if run.text}
    if len(runs) < 2:
        return None
    parts = _LINE_BREAK.split(text)
    if len(parts[::2]) != len(old):
        # Which format belongs to which new line is unknown; the preview draws
        # the new lines in the style of the whole label.
        return None
    # A line that was empty has no run of its own. Words typed there take the style
    # of the whole note, read the way the canvas reads it: a face that every line
    # names for itself is not part of it.
    note = scripted_caption(caption) or inline_caption(caption, 0)
    note = note or readable_preview(caption, 0)[1]
    blank = note.style, note.percentages
    parts[::2] = [
        native
        if new == line.text
        else _formatted_line(new, *((line.style, line.percentages) if line.text else blank))
        for new, native, line in zip(parts[::2], old, lines, strict=True)
    ]
    return "".join(parts).encode()


def formatted(text, style, percentages):
    """Wrap each line in its own runs; Origin does not carry one across a line break."""
    parts = _LINE_BREAK.split(text)
    if style or percentages:
        parts[::2] = [_formatted_line(line, style, percentages) for line in parts[::2]]
    return "".join(parts).encode()


def _formatted_line(line, style, percentages):
    # A line without a run has no wrapper to close early: its parentheses stay literal.
    if not line or not (style or percentages):
        return line
    depth = 0
    for char in line:
        depth += (char == "(") - (char == ")")
        if depth < 0:
            break
    if depth:
        # The run would close at the wrong parenthesis.
        raise OriginFormatError("Unbalanced native text formatting")
    result = sized_run(line, percentages)
    if "weight" in style:
        result = "\\b(" + result + ")"
    if "style" in style:
        result = "\\i(" + result + ")"
    if "color" in style:
        result = _color_prefix(style["color"]) + result + ")"
    if "fontfamily" in style:
        font = style["fontfamily"]
        if not isinstance(font, str) or not font or any(c in "()\\\0\r\n" for c in font):
            raise OriginFormatError("Invalid native font family")
        result = "\\f:" + font + "(" + result + ")"
    return result
