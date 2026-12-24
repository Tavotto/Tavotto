"""Resolve graph-embedded worksheet cells through their named Origin analysis reports."""

from __future__ import annotations

import math
import re
import struct
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

from . import chartcells, chartmodel, opju, originstrings
from .opju import OriginFormatError

# Paired native storage records: the main range identifies the report sheet by
# UID, and the XML storage with the same owner contains its calculated values.
_REPORT_HEADER = re.compile(bytes.fromhex("012080012080") + b"[\x05\x09]")
# A storage type can span several main-range layouts. Only the full
# (owner UID, storage type, report kind) identifies the matching XML.
_REPORT_LAYOUTS = {0xBE: ((73, 4),), 0x20BE: ((73, 4), (73, 5), (77, 5))}
_RANGE_TYPE = bytes.fromhex("2711111100000100")
_MAIN_RANGE = struct.Struct("<IHHI19s")
_CELL_LINK = re.compile(
    r"cell://\[([^\[\]!]+)\]([^!]+)!([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*(?:\+Error)?)"
)
_TABLE_TYPE = bytes.fromhex("b23cef903711111103000100")
_TABLE_LAYOUT = bytes.fromhex("010bffffffff0f0104ffffffff0f0000010001")
_BRUSH = bytes.fromhex("0604061000")
_FULL_RANGE_OVERRIDE = bytes.fromhex("068004010240bc0500000000000202") + _BRUSH
_BRUSH_END = bytes.fromhex("007effffff07000000")


@dataclass(frozen=True)
class ReportTable:
    name: str
    anchor: tuple[float, float]
    size: tuple[int, int]
    header: tuple[int, int]
    visible: bool
    columns: dict
    widths: list[int]
    facecolor: str | None
    merged_rows: list[int]


def _report_trees(raw, wanted):
    ranges = defaultdict(list)
    storages = defaultdict(list)
    for number, match in enumerate(_REPORT_HEADER.finditer(raw)):
        if number >= 4096:
            raise OriginFormatError("Too many report storage candidates")
        at = match.start()
        h = opju.sparse(raw, at, 164, minimum=0)
        if len(h) < 55 or h[20:36] != bytes(16):
            continue
        owner = struct.unpack_from("<IIi", h, 8)
        if owner[1] not in _REPORT_LAYOUTS or owner[2] not in (-75, -11):
            continue
        if h[40:55] == b"<OriginStorage>":
            storages[owner].append((at, struct.unpack_from("<I", h, 36)[0]))
            continue
        for offset, version in _REPORT_LAYOUTS[owner[1]]:
            if (
                len(h) >= offset + 44 + _MAIN_RANGE.size
                and h[offset : offset + 8] == _RANGE_TYPE
                and struct.unpack_from("<I", h, offset + 12)[0] == 4
                and _MAIN_RANGE.unpack_from(h, offset + 44)
                == (0x11111133, version, 1, 19, b"COKOGrid_MainRange\0")
            ):
                ranges[owner].append(struct.unpack_from("<I", h, offset + 16)[0])
                break
    owners = defaultdict(list)
    for owner, sheets in ranges.items():
        for sheet in sheets:
            if sheet in wanted:
                owners[sheet].append(owner)
    trees = {}
    budget = 8 << 20
    for sheet, candidates in owners.items():
        if len(candidates) != 1:
            continue
        owner = candidates[0]
        if len(ranges[owner]) != 1 or len(storages[owner]) != 1:
            continue
        at, size = storages[owner][0]
        if not 32 <= size <= min(1 << 20, budget):
            continue
        budget -= size
        try:
            xml = opju.sparse(raw, at, 40 + size)[40:]
            if not xml.endswith(b"</OriginStorage>\0") or b"<!" in xml:
                continue
            root = ET.fromstring(xml[:-1])
        except (ET.ParseError, OriginFormatError):
            continue
        results = root.findall("Calculation")
        if root.tag == "OriginStorage" and len(results) == 1:
            trees[sheet] = results[0]
    return trees


def _cell_value(tree, parts, *, archived=False):
    # Origin stores the estimate and standard error as separate numeric
    # leaves. A single link presents both in one report cell.
    if parts[-1].endswith("+Error"):
        if parts[0] != "Parameters" or len(parts) != 3 or parts[-1] != "Value+Error":
            raise OriginFormatError("Unsupported compound report link")
        value, error = (_cell_value(tree, (*parts[:-1], field)) for field in ("Value", "Error"))
        if not isinstance(value, float) or (
            error is not None and (not isinstance(error, float) or error < 0)
        ):
            raise OriginFormatError("Unresolved parameter uncertainty")
        estimate = chartcells.report_label(value, archived=archived)
        uncertainty = "--" if error is None else chartcells.report_label(error, archived=archived)
        return f"{estimate} ± {uncertainty}"
    is_label = parts[-1] in ("row_label", "row_label2", "col_label")
    path = parts[:-1] if is_label else parts
    if not path:
        raise OriginFormatError("Missing report cell path")
    parents = [tree] if len(path) == 1 else tree.findall("/".join(path[:-1]))
    if len(parents) != 1:
        raise OriginFormatError("Unresolved report cell parent")
    elements = parents[0].findall(path[-1])
    if is_label:
        # A fit parameter can have both a sample label and a parameter
        # name. A shared row or column heading must agree across all leaves.
        if parts[-1] == "row_label2":
            labels = {el.get("SubHeader0") for el in elements}
        else:
            if not elements:
                elements = parents[0].findall("*/" + path[-1])
            # Use only the stored translation of a dynamic label.
            labels = {
                el.get("EscTransl") if el.get("Label", "").startswith("?$") else el.get("Label")
                for el in elements
            }
        if len(labels) == 1 and None not in labels and "" not in labels:
            return labels.pop()
    elif len(elements) == 1 and not len(elements[0]) and elements[0].text:
        value = elements[0].text
        if elements[0].get("DataID") and re.fullmatch(
            r"-?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", value
        ):
            number = float(value)
            if math.isfinite(number):
                # A fixed fit parameter can have a numeric estimate and a
                # stored missing standard error. A missing XML leaf still fails.
                return None if number == opju.MISSING_DOUBLE else number
            raise OriginFormatError("Non-finite report value")
        return value
    raise OriginFormatError("Unresolved report cell")


def _worksheet_style(raw, header_end, stop):
    if raw[header_end : header_end + 2] != b"\0\x80":
        raise OriginFormatError("Unresolved embedded worksheet header")
    length, p = opju.varint(raw, header_end + 2)
    frame = p + length
    if frame >= stop or raw[frame] != 129:
        raise OriginFormatError("Unresolved embedded worksheet style")
    size, p = opju.varint(raw, frame + 1)
    length, p = opju.varint(raw, p)
    if p + length > stop:
        raise OriginFormatError("Invalid embedded worksheet style extent")
    style = opju.lz4_block(raw, p, p + length, size, limit=1 << 20)
    if style[:12] != _TABLE_TYPE:
        raise OriginFormatError("Unknown embedded worksheet style")
    return style


def _report_layout(style, links, widths):
    """Read display widths and the rows sharing a single value across result columns."""
    if _TABLE_LAYOUT not in style:
        if not all(widths):
            raise OriginFormatError("Missing embedded worksheet column width")
        return widths, []
    if style.count(_TABLE_LAYOUT) != 1:
        raise OriginFormatError("Ambiguous embedded worksheet layout")
    pos = style.index(_TABLE_LAYOUT) + len(_TABLE_LAYOUT)

    def read():
        nonlocal pos
        number, pos = opju.varint(style, pos)
        return number

    # One-based rectangles, two corners per merge. Blank cells alone never
    # imply a merge. In particular, never hide another parameter or error.
    rows = len(next(iter(links.values())))
    corners = read()
    if corners % 2 or corners > 2 * rows:
        raise OriginFormatError("Invalid embedded worksheet spans")
    merged = []
    columns = list(links.values())
    for _ in range(corners // 2):
        row = read()
        if (
            not 1 <= row <= rows
            or (merged and row - 1 <= merged[-1])
            or len(widths) < 3
            or [read() for _ in range(5)] != [2, row, len(widths), 0, 1]
            or any(col[row - 1] != "" for col in columns[2:])
        ):
            raise OriginFormatError("Unsupported embedded worksheet span")
        merged.append(row - 1)
    # Index zero stores the worksheet header size, not a data cell.
    # Display columns follow in reverse order.
    n = read()
    if not 1 <= n <= rows + 1 or read():
        raise OriginFormatError("Invalid embedded worksheet row sizes")
    read()
    # Rows with the default height can be omitted.
    previous = 0
    for _ in range(1, n):
        row = read()
        if not previous < row <= rows or not read():
            raise OriginFormatError("Invalid embedded worksheet row size")
        previous = row
    if read() != len(widths) + 1 or read():
        raise OriginFormatError("Inconsistent embedded worksheet column count")
    read()
    for index in range(len(widths), 0, -1):
        if read() != index or not (width := read()):
            raise OriginFormatError("Invalid embedded worksheet column size")
        widths[index - 1] = width
    return widths, merged


def _background(style):
    # These two flat worksheet layouts use either a single solid brush or a
    # base brush followed by a whole-range override. More complex styles
    # keep the contents and use the shared table's neutral background.
    colors = []
    final_override = False
    for marker in re.finditer(_BRUSH, style):
        rgb, after = opju.varint(style, marker.end())
        if rgb > 0xFFFFFF or not style.startswith(_BRUSH_END, after):
            return None
        colors.append("#" + rgb.to_bytes(3, "little").hex().upper())
        final_override = style.endswith(
            _FULL_RANGE_OVERRIDE, max(0, marker.end() - len(_FULL_RANGE_OVERRIDE)), marker.end()
        )
        if len(colors) > 2:
            return None
    if len(colors) == 1 or (len(colors) == 2 and final_override):
        return colors[-1]
    return None


def _linked_columns(raw, columns, sheet_ids):
    data = {}
    widths = []
    rows = max(rec.used for _, rec in columns)
    for key, rec in columns:
        if rec.checksum is None or not rec.mixed_cells:
            raise OriginFormatError("Unsupported embedded worksheet storage")
        pool = originstrings.read(raw, rec, limit=chartmodel.MAX_TABLE_CELLS).strings
        refs = opju._column(raw, rec, chartmodel.MAX_TABLE_CELLS, strings=pool)
        links = []
        for ref in refs:
            if isinstance(ref, float) and math.isnan(ref):
                ref = ""
            if isinstance(ref, str) and re.fullmatch(r"[\w .()-]{0,128}", ref):
                links.append(ref)
                continue
            link = _CELL_LINK.fullmatch(ref) if isinstance(ref, str) and len(ref) <= 1024 else None
            if link is None:
                raise OriginFormatError("Unsupported linked table cell")
            book, sheet, path = link.groups()
            uid = sheet_ids.get((book, sheet))
            if uid is None:
                raise OriginFormatError("Missing linked report worksheet")
            links.append((uid, tuple(path.split("."))))
        # Extra parameter columns can end before the shared fit statistics.
        data[key] = links + [""] * (rows - rec.used)
        header = rec.labels
        width = opju.uint16(
            opju.sparse(memoryview(raw)[header.header_start : header.start], 0, 76), 74
        )
        widths.append(width)
    return data, widths


def read_tables(raw, start, stop, records, *, prefixes=opju.framed_prefixes, archived_labels=False):
    books = defaultdict(list)
    sheet_ids = {}
    for key, rec in records.items():
        label = rec.labels
        if label:
            books[label.book].append((key, rec))
            sheet = (label.book, label.sheet)
            if sheet_ids.setdefault(sheet, label.sheet_uid) != label.sheet_uid:
                sheet_ids[sheet] = None
    pending = []
    wanted = set()
    incomplete = False
    budget = chartmodel.MAX_TABLE_CELLS
    for h, at, end in prefixes(raw, start, stop, 105):
        if h[:3] != b"\0\0\x23":
            continue
        try:
            name = bytes(h[70:102]).split(b"\0", 1)[0].decode("utf-8")
            if name not in books:
                continue
            cols = books[name]
            indices = [r.labels.column_index for _, r in cols]
            count = sum(r.rows for _, r in cols)
            if (
                None in indices
                or len(set(indices)) != len(cols)
                or len({(r.labels.sheet_uid, r.rows) for _, r in cols}) != 1
                or not 0 < count <= budget
            ):
                raise OriginFormatError("Unresolved embedded worksheet")
            budget -= count
            style = _worksheet_style(raw, end, stop)
            links, widths = _linked_columns(
                raw, sorted(cols, key=lambda c: c[1].labels.column_index), sheet_ids
            )
            widths, merged = _report_layout(style, links, widths)
            sheets = {ref[0] for col in links.values() for ref in col if isinstance(ref, tuple)}
            if not sheets:
                raise OriginFormatError("Missing report cell links")
            wanted.update(sheets)
            anchor = struct.unpack_from("<2d", h, 19)
            left, top, right, bottom = struct.unpack_from("<4h", h, 3)
            if not all(map(math.isfinite, anchor)) or right <= left or bottom <= top:
                raise OriginFormatError("Invalid embedded worksheet rectangle")
            pending.append(
                (
                    name,
                    anchor,
                    (right - left, bottom - top),
                    (at, end),
                    not h[40] & 16,
                    links,
                    widths,
                    _background(style),
                    merged,
                )
            )
        except (OriginFormatError, UnicodeDecodeError):
            incomplete = True
    if not pending:
        return [], incomplete
    try:
        reports = _report_trees(raw, wanted)
    except OriginFormatError:
        return [], True

    @lru_cache(maxsize=chartmodel.MAX_TABLE_CELLS)
    def value_at(uid, path):
        value = _cell_value(reports[uid], path, archived=archived_labels)
        return "--" if value is None else value

    text_budget = 1 << 20
    tables = []
    for name, anchor, size, header, visible, links, widths, color, merged in pending:
        try:
            columns = {
                key: [value_at(*ref) if isinstance(ref, tuple) else ref for ref in col]
                for key, col in links.items()
            }
        except (KeyError, OriginFormatError):
            incomplete = True
            continue
        chars = sum(len(v) for col in columns.values() for v in col if isinstance(v, str))
        if chars > text_budget:
            incomplete = True
            continue
        text_budget -= chars
        tables.append(
            ReportTable(name, anchor, size, header, visible, columns, widths, color, merged)
        )
    return tables, incomplete
