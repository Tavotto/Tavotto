"""Worksheet-backed rectangular heatmaps whose virtual matrix owns a three-range selection."""

import math
import re
import struct

from . import opju, originaxisstyle, origincategories, originmatrix, originstrings, origintext
from .opju import OriginFormatError

_VIRTUAL = b"\x01\x1d_virtual_series\x05\x01"
_SERIES_HEADER = b"\x05\x01" + bytes(8)
_LINK_LIST = bytes.fromhex("010b53595354454d0300ce0201d00206")


def _check_link_names(raw, start, stop, expected):
    size, pos = opju.varint(raw, start)
    end = pos + size
    if end >= stop or raw[end] != 10 or raw[pos : pos + len(_LINK_LIST)] != _LINK_LIST:
        raise OriginFormatError("Missing named virtual matrix bindings")
    packet = memoryview(raw)[pos:end]
    count, pos = opju.varint(packet, len(_LINK_LIST))
    if count != len(expected):
        raise OriginFormatError("Unexpected virtual matrix property count")
    names = set()
    for _ in range(count):
        size, pos = opju.varint(packet, pos)
        if not 0 < size <= 256 or pos + size > len(packet):
            raise OriginFormatError("Invalid virtual matrix property name")
        names.add(bytes(packet[pos : pos + size]))
        pos += size
    if packet[pos:] != bytes(4) or names != {f"{k}|{v}".encode() for k, v in expected.items()}:
        raise OriginFormatError("Virtual matrix names differ from their dataset IDs")


def is_virtual_plot(raw, plot, records):
    source = opju.uint16(plot, 4)
    if not 0 < source <= len(records):
        raise OriginFormatError("Unresolved matrix plot source")
    record = list(records.values())[source - 1]
    if not raw.startswith(_SERIES_HEADER, record.start, record.end):
        return False
    _, begin = opju.varint(raw, record.start + len(_SERIES_HEADER))
    return raw.startswith(_VIRTUAL, begin, record.end)


def _ranges(raw, record):
    packet = memoryview(raw)[record.start : record.end]
    size, start = opju.varint(packet, len(_SERIES_HEADER))
    stop = start + size
    at = start + len(_VIRTUAL)
    if (
        packet[: len(_SERIES_HEADER)] != _SERIES_HEADER
        or packet[start:at] != _VIRTUAL
        or packet[stop:] != b"\n\0\0\0"
        or at + 6 >= stop
    ):
        raise OriginFormatError("Unsupported virtual matrix source")
    length, marker = opju.varint(packet, at)
    start = marker + 5
    end = marker + 1 + length
    if start >= end or end + 1 != stop or packet[marker] or packet[end]:
        raise OriginFormatError("Incomplete virtual matrix binding")
    size = struct.unpack_from("<I", packet, marker + 1)[0]
    obj = opju.lz4_block(packet, start, end, size, limit=1024)
    if len(obj) < 20:
        raise OriginFormatError("Incomplete virtual matrix identity")
    tag, version, count = struct.unpack_from("<3I", obj)
    if tag != 0x11111150 or count != 1 or version not in (0x10002, 0x10003, 0x10004):
        raise OriginFormatError("Unknown virtual matrix binding")
    member_version, stride = (0x10002, 47) if version == 0x10002 else (0x10005, 63)
    key = bytes.fromhex("0127c0110900000100") + obj[16:20]
    pos = raw.find(key)
    if pos < 0 or raw.find(key, pos + 1) >= 0:
        raise OriginFormatError("Unresolved virtual matrix range identity")
    group = opju.sparse(raw, pos, 69 + 3 * stride)
    uid, role, sx, sy, sz = struct.unpack_from("<5I", group, 8)
    if (
        group[:8] != bytes.fromhex("2711111100000100")
        or uid != struct.unpack_from("<I", obj, 16)[0]
        or role != 12
        or not sx
        or sx != sy
        or sy != sz
        # Version 6 is Origin 2027's re-save; its members are the version 5 layout.
        or group[52:60]
        not in (
            (bytes.fromhex("3311111105000100"),)
            + ((bytes.fromhex("3311111106000100"),) if member_version == 0x10005 else ())
        )
        or struct.unpack_from("<I", group, 65)[0] != 3
    ):
        raise OriginFormatError("Unsupported virtual matrix worksheet selection")
    if group[56] == 6:
        opju.note_resaved_layout("matrix selection")
    ranges = []
    for i, role in enumerate(b"XYZ"):
        pos = 69 + i * stride
        if struct.unpack_from("<II", group, pos) != (0x11111134, member_version) or group[
            pos + 24 : pos + 30
        ] != struct.pack("<IBB", 2, role, 0):
            raise OriginFormatError("Invalid virtual matrix range member")
        ranges.append(struct.unpack_from("<4i", group, pos + 8))
    return sx, ranges


def read_frame_axis(raw, group, axis, styles, remember):
    for label_frame, spine_frame, role in zip(
        (group[2], group[4]), (group[3], group[5]), ("outline", "horizontal"), strict=True
    ):
        _, a, z = label_frame
        tick = opju.sparse(memoryview(raw)[a:z], 0, 39)
        if axis in styles.get("tick_sources", {}):
            if tick[38] & 64 and (
                tick[37] & 15 != 1 or opju.uint16(tick, 35) != styles["tick_sources"][axis]
            ):
                raise OriginFormatError(
                    "Grouped heatmap tick source differs from its virtual matrix"
                )
            _, a, z = spine_frame
            spine = opju.sparse(memoryview(raw)[a:z], 0, 39)
            if spine[38] not in ((0, 64) if styles.get("plain_frame") else (0,)) or spine[
                37
            ] not in (0, 32):
                raise OriginFormatError("Unsupported named heatmap frame")
            continue
        if tick[38] & 64 and (tick[37] & 15 != 1 or opju.uint16(tick, 35)):
            raise OriginFormatError("Unresolved grouped heatmap tick labels")
        _, a, z = spine_frame
        spine = opju.sparse(memoryview(raw)[a:z], 0, 366)
        if spine[37]:
            raise OriginFormatError("Unsupported grouped heatmap tick placement")
        # The grouped matrix draws one enclosing rectangle, then a
        # second stroke across its top and bottom from the X far style.
        if axis == "x":
            scale = styles.get("pen_scale", 1)
            width = originaxisstyle.point_field(21, scale, "points")
            styles[role] = dict(
                linewidth=origintext.page_points(opju.uint16(spine, 21) / 500, scale),
                color=opju.color(spine, 362),
            )
            if role == "outline":
                remember("axes_0.patches_0", "linewidth", (a, z), *width)
                remember("axes_0.patches_0", "edgecolor", (a, z), 362, "color")
            else:
                for side in ("bottom", "top"):
                    remember("axes_0", "spine_" + side + "_linewidth", (a, z), *width)
                    remember("axes_0", "spine_" + side + "_color", (a, z), 362, "color")


def _coordinate_sources(raw, records, key, ncols, nrows):
    # The virtual coordinate series identify the selection, distinct from
    # earlier virtual matrices that can remain in the same project.
    tick_sources = {}
    subs = {}
    for axis, count in (("x", ncols), ("y", nrows)):
        token = (key + ".sub(" + axis + ")").encode()
        prefix = (
            bytes.fromhex("010b53595354454d03001201de0103")
            + opju.encode_varint(len(token))
            + token
            + b"\0\0\0\x1d_virtual_series"
        )
        matches = []
        for index, (name, rec) in enumerate(records.items(), 1):
            if rec.used != count or not raw.startswith(_SERIES_HEADER, rec.start, rec.end):
                continue
            size, pos = opju.varint(raw, rec.start + len(_SERIES_HEADER))
            if pos + size + 4 == rec.end and raw.startswith(prefix, pos, pos + size):
                matches.append((index, name))
        if len(matches) != 1:
            raise OriginFormatError("Ambiguous virtual matrix coordinate series")
        tick_sources[axis], subs[axis] = matches[0]
    return tick_sources, subs["x"]


def _worksheet_text(raw, records, source, formula, shape, remaining):
    # Resolve only literal relative worksheet and cell references. Never execute
    # an embedded formula or infer its source from similar labels in another sheet.
    match = re.fullmatch(
        rb"%\(\[\]\$\(page\.active\+([1-9][0-9]{0,3})\),ix\+([0-9]{1,4}),\s*iy,\.2\)", formula
    )
    if not match or not source.sheet_number:
        raise OriginFormatError("Unresolved heatmap cell label formula")
    nrows, ncols = shape
    sheet_delta, first_col = map(int, match.groups())
    columns = {}
    for rec in records.values():
        h = rec.labels
        if h and h.book == source.book and h.sheet_number == source.sheet_number + sheet_delta:
            if h.column_index in columns:
                raise OriginFormatError("Ambiguous heatmap cell label column")
            columns[h.column_index] = rec
    result, sources = [], []
    for col in range(first_col, first_col + ncols):
        rec = columns.get(col)
        if rec is None or not rec.mixed_cells or nrows > rec.rows:
            raise OriginFormatError("Unresolved heatmap text worksheet range")

        view = opju.sparse(raw[rec.labels.header_start : rec.labels.start], 0, 15)
        if struct.unpack_from("<II", view, 7) != (0, rec.used):
            raise OriginFormatError("Heatmap label row bounds differ from its worksheet")

        text_pool = None

        def pool():
            nonlocal text_pool
            text_pool = originstrings.read(raw, rec, limit=opju.MAX_JSON_NODES)
            return text_pool.strings

        values = opju._column(raw, rec, remaining, strings=pool)[:nrows]
        remaining -= rec.rows
        labels = []
        for row, v in enumerate(values):
            if isinstance(v, str):
                if row > text_pool.last_row:
                    raise OriginFormatError("Heatmap label exceeds its native text row bounds")
                labels.append(v)
            elif math.isnan(v):
                labels.append("")
            else:
                raise OriginFormatError("Unsupported numeric heatmap label format")
        result.append(labels + [""] * (nrows - len(labels)))
        sources.append(rec)
    return [list(row) for row in zip(*result, strict=True)], sources


def read_virtual(
    raw,
    start,
    stop,
    plot_header,
    ids,
    records,
    *,
    read_colorbar,
    grid_sources=None,
    coordinates=None,
):
    plot, _, end = plot_header
    contour = plot[76] == 226
    source = opju.uint16(plot, 4)
    if (
        plot[76] not in (105, 226)
        or not 0 < source <= len(records)
        or opju.uint16(plot, 35)
        or plot[38] != 0x60
    ):
        raise OriginFormatError("Unsupported virtual matrix source")
    key = list(records)[source - 1]
    record = records[key]
    sheet, (xr, yr, zr) = _ranges(raw, record)
    # Grouped heatmaps use column headers for X and worksheet rows
    # for Y. In a transposed contour grid those roles are reversed.
    if contour:
        xr, yr = yr, xr
    first, left, last, right = zr
    nrows, ncols = last - first + 1, right - left + 1
    if (
        min(first, left) < 0
        or min(nrows, ncols) < 1
        or nrows * ncols > opju.MAX_JSON_NODES
        or struct.unpack_from("<II", plot, 7) != (0, nrows * ncols)
        or xr not in ((-4, left, -4, right), (-5, left, -5, right))
        or yr != (first, yr[1], last, yr[1])
    ):
        raise OriginFormatError("Unsupported virtual matrix dimensions or coordinate sources")
    columns = {}
    owners = set()
    for col_name, rec in records.items():
        h = rec.labels
        if h is not None and h.sheet_uid == sheet:
            owners.add((h.book, h.sheet))
            if h.column_index in columns or not h.sheet:
                raise OriginFormatError("Ambiguous virtual matrix worksheet")
            columns[h.column_index] = col_name
    if (
        len(owners) != 1
        or yr[1] not in columns
        or any(i not in columns for i in range(left, right + 1))
    ):
        raise OriginFormatError("Unresolved virtual matrix worksheet columns")
    packet = opju.plot_settings(raw, end, stop)
    _, body = packet
    scale, table = originmatrix.palette(packet, cell_fills=True, contour=contour)
    remaining = opju.MAX_JSON_NODES

    def values(key, *, text=False, categorical=False, cells=False):
        nonlocal remaining
        rec = records[key]
        if last >= rec.used:
            raise OriginFormatError("Virtual matrix range exceeds worksheet column")
        if categorical:
            data = origincategories.read(raw, rec, remaining)[0][first : last + 1]
        else:
            strings = (
                (lambda: originstrings.read(raw, rec, limit=opju.MAX_JSON_NODES).strings)
                if text
                else None
            )
            data = opju._column(raw, rec, remaining, strings=strings)[first : last + 1]
        remaining -= rec.rows
        if cells:
            return [originmatrix.matrix_value(v) for v in data]
        if text or categorical:
            if not all(isinstance(v, str) and v for v in data):
                raise OriginFormatError("Invalid grouped heatmap text coordinates")
        elif any(not math.isfinite(v) or opju.is_missing(v) for v in data):
            raise OriginFormatError("Unsupported missing virtual matrix coordinates")
        return data

    zkeys = [columns[i] for i in range(left, right + 1)]
    labels = [opju.worksheet_labels(raw, records[k].labels) for k in zkeys]
    if contour:
        if (
            plot[17:21] != bytes.fromhex("8100c000")
            or xr[0] != -4
            or left <= yr[1] <= right
            or record.used != nrows * ncols
            or min(nrows, ncols) < 2
        ):
            raise OriginFormatError("Unsupported virtual contour coordinates")
        xs = values(columns[yr[1]])
        try:
            ys = [float(label[1]) for label in labels]
        except ValueError as exc:
            raise OriginFormatError("Invalid virtual contour row label") from exc
        grid = [values(k) for k in zkeys]
        if grid_sources is not None:
            # Each plotted row comes from a separate physical worksheet column.
            grid_sources.extend(
                (records[k], first, range(i * nrows, (i + 1) * nrows)) for i, k in enumerate(zkeys)
            )
        scale.update(contour_axes=[xs, ys], extent=[xs[0], xs[-1], ys[0], ys[-1]])
        bar = read_colorbar(scale, table, coordinates)
        return (grid, scale, table, bar), None
    if not table.length_fields:
        raise OriginFormatError("Unresolved grouped heatmap settings")
    parent, child = (v + 4 for v in table.length_fields[2:4])
    count = struct.unpack_from("<I", body, parent + 12)[0]
    links = dict(struct.iter_unpack("<II", body[parent + 16 : parent + 16 + count * 8]))
    plain = opju.plot_style_version(body, child) in (0x54, 0x7C) and count == 0
    numeric_labels = None
    if plain and opju.plot_style_version(body, child) == 0x7C:
        opju.note_resaved_layout("plain heatmap cells")
    if plain:
        size = struct.unpack_from("<I", body, child + 8)[0]
        fmt = child + 12 + size
        if (
            not 1 <= size <= 256
            or fmt + 56 > len(body)
            or body[fmt - 1] != 0
            or body[fmt + 46 : fmt + 54] != bytes.fromhex("0803000000000000")
            or raw[end] != 0
            or first != 0
            or xr[0] != -4
        ):
            raise OriginFormatError("Unsupported heatmap label or cell display mode")
        formula = bytes(body[child + 12 : fmt - 1])
        mode = opju.uint16(body, fmt + 54)
        if mode == 0x44 and nrows == ncols:
            precision = re.fullmatch(rb"\.([0-9]|1[0-5])\*", formula)
            if precision is None:
                raise OriginFormatError("Unsupported heatmap numeric label format")
            numeric_labels = int(precision[1])
        elif mode != 1:
            raise OriginFormatError("Unsupported heatmap label or cell display mode")
        gap = 0.0
        group_key = None
    else:
        if (
            len(links) != count
            or links.get(33) != source
            or links.get(53) != source
            or ids.get(links.get(175)) not in columns.values()
            or any(v for k, v in links.items() if k not in (33, 53, 175))
            or body[child + 92 : child + 94] != b"\x08\x03"
            or body[child + 98 : child + 103] != bytes.fromhex("2004010311")
        ):
            raise OriginFormatError("Unsupported grouped heatmap bindings or gap mode")
        group_key = ids[links[175]]
        _check_link_names(raw, end, stop, {33: key, 53: key, 175: group_key})
        gap = opju.uint16(body, child + 94) / 100
    # A reused virtual matrix can retain its old allocation. For a triangle
    # the plot extent, the two virtual axis series and every worksheet column
    # independently establish the displayed range.
    if numeric_labels is None and nrows * ncols != record.used:
        raise OriginFormatError("Unsupported virtual matrix dimensions or coordinate sources")
    named = plain or xr[0] == -5
    layer_scale = None
    if plain:
        layer = opju.sparse(raw, start, 147)
        layer_scale = struct.unpack_from("<d", layer, 139)[0]
        if not math.isfinite(layer_scale) or not 0 < layer_scale <= 100:
            raise OriginFormatError("Invalid matrix layer scale")
    colorbar = read_colorbar(scale, table, coordinates if named else None, layer_scale=layer_scale)
    col_groups = [label[3] for label in labels]
    if any(
        not label[1] or (not plain and not label[3]) or (not named and label[1] != str(i))
        for i, label in enumerate(labels, 1)
    ):
        raise OriginFormatError("Unsupported virtual matrix column labels")
    ykey = columns[yr[1]]
    yvalues = values(ykey, text=named)
    if not named and any(value != i for i, value in enumerate(yvalues, 1)):
        raise OriginFormatError("Unsupported virtual matrix row coordinates")
    row_groups = values(group_key, categorical=named) if group_key else yvalues
    grid = [list(row) for row in zip(*(values(k, cells=True) for k in zkeys), strict=True)]
    if grid_sources is not None:
        # Each Z column supplies a vertical slice of the row-major display grid.
        grid_sources.extend(
            (records[key], first, range(col, nrows * ncols, ncols)) for col, key in enumerate(zkeys)
        )
    if gap >= 1:
        raise OriginFormatError("Group gaps exceed native layer width")
    # Rows and columns were both verified against their 1-based coordinates.
    # The layer's independent axis direction determines which row is at the top.
    extent = [0.5, ncols + 0.5, 0.5, nrows + 0.5]
    groups = dict(x=col_groups, y=row_groups, gap_fraction=gap)
    if named:
        if coordinates is None:
            raise OriginFormatError("Missing virtual matrix coordinate bindings")
        tick_sources, xkey = _coordinate_sources(raw, records, key, ncols, nrows)
        groups.update(x=xkey, y=ykey, label_columns={"x": xkey, "y": ykey})
        headers = [records[k].labels for k in zkeys]
        rows = range(first, last + 1)
        coordinates.update(
            tick_sources=tick_sources,
            columns={xkey: [v[1] for v in labels], ykey: yvalues},
            headers={xkey: (headers, 0)},
            views={ykey: (records[ykey], rows)},
        )
        if plain:
            coordinates.update(plain_frame=True, layer_scale=layer_scale)
            if numeric_labels is not None:
                # The cell values use the plot's own label pen, scaled with the layer.
                label_size = opju.uint16(plot, 122)
                if not 0 < label_size <= 512:
                    raise OriginFormatError("Unresolved heatmap numeric label size")
                groups.update(
                    triangle="lower",
                    value_label_decimals=numeric_labels,
                    value_label_size=origintext.page_points(label_size, layer_scale or 1),
                )
            else:
                cell_text, sources = _worksheet_text(
                    raw, records, headers[0], formula, (nrows, ncols), remaining
                )
                coordinates.update(cell_text=cell_text, text_sources=sources)
        else:
            xgroup = xkey + ".comments"
            groups.update(x=xgroup, y=group_key)
            coordinates["columns"].update({xgroup: col_groups, group_key: row_groups})
            coordinates["headers"][xgroup] = (headers, 2)
            coordinates["views"][group_key] = (records[group_key], rows)
    return (grid, dict(extent=extent, cell_groups=groups, **scale), table, colorbar), ykey
