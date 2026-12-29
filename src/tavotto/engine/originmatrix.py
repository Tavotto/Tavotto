"""Resolve a rectangular matrix DataPlot, its coordinate system and binned fill table."""

import math
import re
import struct
from dataclasses import dataclass

from . import chartmodel, opju, originmarks, originoperation, originscaleaxis, origintext
from .opju import OriginFormatError
from .patchspec import SourcePatch, make_patch

# The version and record size belong to the tagged level-table header.
_LEVEL_TABLE = re.compile(rb"\x76\x11\x11\x11[\x04\x06]\x00\x01\x00\x60\x00\x00\x00")
EMPTY_FILL = bytes.fromhex("fcffffff")
_FIRST_INTERVAL = 426


def _flag_header(body, tag):
    # Allocated slots are followed by one flag per active interval boundary.
    capacity, count = struct.unpack_from("<II", body, tag + 12)
    return count, tag + 170 + 64 * capacity


@dataclass(frozen=True)
class PaletteTable:
    span: tuple[int, int]
    expanded_size: int
    first: int
    count: int
    name_span: tuple[int, int] | None
    length_fields: tuple[int, ...]
    tick_slots: tuple[int, ...] = ()

    def set_ticks(self, body, indices):
        """Only bit 7 of each active boundary flag controls its scale tick."""
        tag = self.first - _FIRST_INTERVAL
        count, flags = _flag_header(body, tag)
        if (
            self.count != count
            or flags + 5 + count > len(body)
            or struct.unpack_from("<I", body, flags)[0] != count + 1
            or not self.tick_slots
            or not indices
            or not indices <= set(range(count + 1))
        ):
            raise OriginFormatError("Unresolved native colour scale tick selection")
        for i in range(count + 1):
            pos = flags + 4 + i
            body[pos] = (body[pos] & 0x7F) | (0x80 if i in indices else 0)

    def set_levels(self, body, levels):
        """Update the level generator and its materialized breakpoints as one unit."""
        if (
            not isinstance(levels, list)
            or len(levels) != self.count + 1
            or not all(type(v) in (float, int) and math.isfinite(v) for v in levels)
        ):
            raise OriginFormatError("Missing rendered colour scale limits")
        # The first double pair at +20 can be a dormant template or data
        # range. The generator adjacent to the major/minor counts owns the
        # active limits. Viewer draws each swatch using its own stored break.
        tag = self.first - _FIRST_INTERVAL
        low, high = struct.unpack_from("<dd", body, tag + 114)
        step, major, minor = struct.unpack_from("<dII", body, tag + 138)
        offsets = [self.first + 64 * i + 8 for i in range(self.count + 1)]
        values = [struct.unpack_from("<d", body, pos)[0] for pos in offsets]
        if (
            major * (minor + 1) != self.count
            or not math.isclose(low, values[0], rel_tol=math.ulp(1.0))
            or not math.isclose(high, values[-1], rel_tol=math.ulp(1.0))
            or not math.isclose(step * major, high - low, rel_tol=math.ulp(1.0))
        ):
            raise OriginFormatError("Unresolved native colour interval generator")
        if values == levels:
            return
        try:
            expected = chartmodel.scaled_boundaries(values, levels[0], levels[-1])
        except ValueError as exc:
            raise OriginFormatError("Invalid native colour scale limits") from exc
        if levels != expected:
            raise OriginFormatError("Rendered colour breaks disagree with native intervals")
        struct.pack_into("<dd", body, tag + 114, levels[0], levels[-1])
        struct.pack_into("<d", body, tag + 138, (levels[-1] - levels[0]) / major)
        for pos, value in zip(offsets, levels, strict=True):
            struct.pack_into("<d", body, pos, value)


def _palette_name(body, tag, count, flags, end):
    if flags + 4 + count + 1 >= end:
        return None, ()
    size = struct.unpack_from("<I", body, flags)[0]
    if size != count + 1:
        return None, ()
    begin = flags + 4 + size
    nul = body.find(0, begin, end)
    if nul < 0 or nul - begin > 255 or end - nul != 50:
        return None, ()
    # Changing the string length also changes the two enclosing tagged object
    # lengths and both copies of the outer settings length.
    child = opju.settings_child(body, tag, (0x54, 0x5C, 0x6D, 0x72, 0x74, 0x76, 0x7C))
    if child is None:
        return (begin, nul), ()
    _, lengths = child
    return (begin, nul), (*lengths, tag - 4)


def _fill(word, *, endcap=False):
    if endcap and word == EMPTY_FILL:
        return "none"
    return opju.color(word, 0)


def palette(packet, *, cell_fills=False, contour=False):
    """Read the active level table from the DataPlot owning the supplied binding."""
    span, body = packet
    match = _LEVEL_TABLE.search(body)
    if (
        not match
        or match.start() < 4
        or _LEVEL_TABLE.search(body, match.end())
        or match.start() + 20 > len(body)
    ):
        raise OriginFormatError("Unknown matrix colour table")
    tag = match.start()
    count, flags = _flag_header(body, tag)
    end = tag + struct.unpack_from("<I", body, tag - 4)[0]
    first = tag + _FIRST_INTERVAL
    if not 1 <= count <= 1024 or not first + 64 * count + 16 <= flags <= end <= len(body):
        raise OriginFormatError("Invalid matrix colour intervals")
    under = _fill(body[first - 64 : first - 60], endcap=True)
    colors, levels = [], []
    for i in range(count + 1):
        pos = first + i * 64
        # Interval zero is the lower bound. Each subsequent record
        # owns the isoline and label switches of its filled band.
        if contour and i and body[pos - 22] & 3 != 2:
            raise OriginFormatError("Unsupported contour outlines or labels")
        level = struct.unpack_from("<d", body, pos + 8)[0]
        if not math.isfinite(level) or (levels and level <= levels[-1]):
            raise OriginFormatError("Invalid matrix colour boundary")
        levels.append(level)
        if i == count:
            over = _fill(body[pos : pos + 4], endcap=True)
        else:
            colors.append(_fill(body[pos : pos + 4]))
    spec = {"levels": levels, "colors": colors}
    if cell_fills:
        spec["missing_color"] = _fill(body[first - 128 : first - 124], endcap=True)
    if under != "none" or over != "none":
        spec.update(under=under, over=over)
    name_span, lengths = _palette_name(body, tag, count, flags, end)
    if name_span and "under" in spec:
        name = bytes(body[slice(*name_span)])
        if re.fullmatch(rb"[A-Za-z0-9_-]{1,120}\.pal", name, re.I):
            spec["palette"] = name[:-4].decode("ascii")
    return (
        spec,
        PaletteTable(
            span,
            len(body),
            first,
            count,
            name_span,
            lengths,
            tuple(i for i, flag in enumerate(body[flags + 4 : flags + 5 + count]) if flag & 128)
            if flags + 5 + count <= end and struct.unpack_from("<I", body, flags)[0] == count + 1
            else (),
        ),
    )


def _object_title(raw, at, stop):
    size, data = opju.varint(raw, at)
    sep = data + size
    if sep >= stop or raw[sep] != 10:
        raise OriginFormatError("Invalid matrix object settings")
    total, frame = opju.varint(raw, sep + 1)
    if total == 0:
        return ""
    size, text = opju.varint(raw, frame)
    end = text + size
    if (
        size < 1
        or size > 8192
        or frame + total != end
        or end >= stop
        or raw[end - 1 : end + 1] != b"\0\n"
    ):
        raise OriginFormatError("Invalid matrix label")
    return raw[text : end - 1].decode("utf-8")


def _matrix_axis_labels(raw, sheet_end, stop):
    """Axis captions are typed string properties of the selected matrix sheet."""
    size, start = opju.varint(raw, sheet_end)
    at = start + size
    if at + 2 > stop or raw[at : at + 2] != b"\n\0":
        raise OriginFormatError("Unresolved matrix sheet properties")
    length, start = opju.varint(raw, at + 2)
    if start + length >= stop or raw[start + length] != 10:
        raise OriginFormatError("Invalid matrix sheet property frame")
    props = raw[start : start + length]
    labels = {}
    for dim, tag in (("x", 0x9A), ("y", 0x9C)):
        field = bytes((tag, 1, 1, 0xA6, 2, 3))
        if props.count(field) != 1:
            raise OriginFormatError("Unresolved matrix axis title")
        n, pos = opju.varint(props, props.index(field) + len(field))
        if n > 8192 or pos + n + 2 > len(props) or props[pos + n : pos + n + 2] != b"\0\0":
            raise OriginFormatError("Invalid matrix axis title")
        labels[dim] = props[pos : pos + n].decode("utf-8")
    return labels


def _matrix_source(raw, records, source_id, *, axis_labels=None, captions=None):
    matches = []
    windows = opju._windows(raw)
    for i, (_, header, book) in enumerate(windows):
        if book not in records:
            continue
        start = opju.record_end(raw, header)
        stop = windows[i + 1][0] if i + 1 < len(windows) else len(raw)
        sheets = [
            (hdr, at)
            for hdr, at, _ in opju.framed_prefixes(raw, start, stop, 84)
            if hdr[:4] == b"\0\0\xde\0"
        ]
        for number, (layer, at) in enumerate(sheets, 1):
            limit = sheets[number][1] if number < len(sheets) else stop
            objects = []
            coords = []
            for hdr, _, end in opju.framed_prefixes(raw, at, limit, 84):
                if hdr[:4] == b"\x10\x01\0\0" and hdr[37:39] == b"\x01\x60" and not any(hdr[18:30]):
                    objects.append((opju.uint16(hdr, 4), end))
                if (
                    hdr[:3] == b"\0\0\x06"
                    and hdr[72] == 0
                    and hdr[70:72] in (b"X1", b"X2", b"Y1", b"Y2")
                ):
                    coords.append((bytes(hdr[70:72]), end))
            if not any(oid == source_id for oid, _ in objects):
                continue
            # Each sheet has its own native storage name. Multiple matrix objects
            # on one sheet require an additional object-to-dataset link.
            key = book if number == 1 else f"{book}@{number}"
            if len(objects) != 1 or key not in records:
                raise OriginFormatError("Unresolved matrix sheet or object")
            record = records[key]
            title = _object_title(raw, objects[0][1], limit)
            if axis_labels is not None:
                sheet_end = opju.record_end(raw, at)
                axis_labels.update(_matrix_axis_labels(raw, sheet_end, limit))
                length, name = opju.varint(raw, sheet_end)
                sheet = raw[name : name + length].decode("utf-8")
                axis_labels["output"] = f'[{book}]{sheet}!1"{title}"'
            if captions is not None:
                size, text = opju.varint(raw, start)
                caption = raw[text : text + size].removesuffix(b"\0").decode("utf-8")
                size, text = opju.varint(raw, opju.record_end(raw, at))
                sheet_name = raw[text : text + size].decode("utf-8")
                captions.update(
                    {
                        "%(1@W, @PN)": book,
                        "%(1@W, @PL)": caption.partition("\r\n")[0],
                        "%(1@W, @SN)": sheet_name,
                        "%(1, @LA)": title.partition("\r\n")[0],
                        # Every stored title line, for callers that must know
                        # whether units or comments follow the long name.
                        "object_title": title,
                    }
                )
            matches.append((_matrix(raw, record, layer, coords, limit), title, record))
    if len(matches) != 1:
        raise OriginFormatError("Unresolved matrix plot source")
    return matches[0]


def column_grid(raw, plot, records, stop):
    r, _, end = plot
    source = opju.uint16(r, 4)
    if source != opju.uint16(r, 23):
        raise OriginFormatError("Unresolved matrix column plot sources")
    titles = {}
    (values, extent), titles["z"], record = _matrix_source(raw, records, source, axis_labels=titles)
    if struct.unpack_from("<II", r, 7) != (0, record.used) or any(
        v is None for row in values for v in row
    ):
        raise OriginFormatError("Unsupported matrix column range or missing cell")
    scale, _ = palette(opju.plot_settings(raw, end, stop))
    grid = dict(shape=[len(values), len(values[0])], extent=extent, scale=scale)
    depth_fraction = opju.uint16(r, opju.COLUMN_HALF_WIDTH + 2) / opju.SPATIAL_BAR_SPAN_STEPS
    if depth_fraction != 1:
        grid["depth_fraction"] = depth_fraction
    if bins := originoperation.manual_bin_sources(raw, titles.pop("output"), records, grid):
        grid["manual_bins"] = bins
    key = next(k for k, rec in records.items() if rec == record)
    return key, [v for row in values for v in row], grid, titles


def _matrix(raw, dataset, layer, coordinate_spans, stop):
    rows, cols = opju.uint16(layer, 82), opju.uint16(layer, 43)
    if len(coordinate_spans) != 4 or min(rows, cols) < 2 or rows * cols != dataset.used:
        raise OriginFormatError("Unresolved matrix dimensions or coordinates")
    coords = {}
    for key, end in coordinate_spans:
        if key in coords or end >= stop or raw[end] != 0:
            raise OriginFormatError("Ambiguous matrix coordinates")
        token, _, _ = opju.indexed_text_frame(raw, end + 1, stop)
        try:
            coords[key] = float(token)
        except ValueError as exc:
            raise OriginFormatError("Invalid matrix coordinate") from exc
    extent = []
    for dim, n in ((b"X", cols), (b"Y", rows)):
        low, high = coords[dim + b"1"], coords[dim + b"2"]
        half = (high - low) / (2 * (n - 1))
        if not math.isfinite(half) or half == 0:
            raise OriginFormatError("Degenerate matrix coordinate range")
        extent.extend((low - half, high + half))
    values = opju._column(raw, dataset, opju.MAX_JSON_NODES)
    values = [None if v == dataset.missing_float else matrix_value(v) for v in values]
    return [values[i : i + cols] for i in range(0, len(values), cols)], extent


def matrix_value(value):
    if opju.is_missing(value):
        return None
    if not math.isfinite(value):
        raise OriginFormatError("Invalid matrix cell")
    return value


def read_heatmap(
    raw,
    start,
    stop,
    records,
    rect,
    *,
    plots,
    grid_sources=None,
    captions=None,
    coordinates=None,
    prefixes=opju.framed_prefixes,
    refusals,
):
    plot, _, end = next(plots, (None, None, None))
    if (
        plot is None
        or next(plots, None) is not None
        or plot[76] not in (220, 226)
        or opju.uint16(plot, 35)
        or (plot[76] == 226 and not plot[19] & 0x82)
        or (plot[76] == 220 and (any(plot[17:20]) or opju.uint16(plot, 23)))
        or plot[38] != 0x60
    ):
        raise OriginFormatError("Unsupported matrix plot configuration")
    source_id = opju.uint16(plot, 4)
    (values, extent), title, record = _matrix_source(raw, records, source_id, captions=captions)
    if plot[76] == 220:
        if not 0 < source_id <= len(records) or list(records.values())[source_id - 1] != record:
            raise OriginFormatError("Ambiguous matrix image source")
        if record.float32_matrix:
            if record.missing_float is None and any(None in row for row in values):
                raise OriginFormatError(
                    "Unresolved IEEE NaN appearance in a matrix without a missing-value marker"
                )
            if coordinates is not None:
                coordinates["float32_grid"] = True
    if grid_sources is not None:
        grid_sources.append((record, 0, range(record.used)))
    if struct.unpack_from("<II", plot, 7) != (0, len(values) * len(values[0])):
        raise OriginFormatError("Unsupported matrix subrange")
    packet = opju.plot_settings(raw, end, stop)
    _, body = packet
    scale, table = palette(packet, cell_fills=True)
    if plot[76] == 220:
        tag = table.first - 426
        kind = bytes.fromhex("04000100")
        if opju.settings_child(body, tag, 0x7C) is not None:
            # 10.4 numbers the colour table 6; the mask stays where it was.
            _check_10_4_cells(body, tag)
            kind = bytes.fromhex("06000100")
            if plot[_TRANSPARENCY]:
                refusals.append(
                    OriginFormatError(
                        "Unsupported Origin 10.4 image transparency",
                        code="origin_image_transparency",
                    )
                )
            # Its untouched axis titles read like a heatmap's, not as literals.
            scale["automatic_titles"] = True
        if body[tag + 4 : tag + 8] != kind:
            raise OriginFormatError("Unresolved matrix image mask")
        mask = struct.unpack_from("<d", body, tag + 52)[0]
        if not math.isfinite(mask):
            raise OriginFormatError("Invalid matrix image mask")
        scale["masked_value"] = mask
    scales = [
        (rect(struct.unpack_from("<4h", h, 3)), (at, end), not bool(h[40] & 16))
        for h, at, end in prefixes(raw, start, stop, 85)
        if re.fullmatch(rb"SPECTRUM[1-9][0-9]*", bytes(h[70:]).split(b"\0", 1)[0])
    ]
    if not scales:
        return values, dict(extent=extent, **scale), table, None
    if len(scales) != 1 or min(scales[0][0][2:]) <= 0:
        raise OriginFormatError("Unresolved matrix colour scale position")
    (left, top, width, height), span, visible = scales[0]
    # The native annotation rectangle includes labels. Size the strip using square
    # swatches including the two rectangular endcaps until its style is decoded.
    bar = [left, top, min(width, height / (len(scale["colors"]) + 2)), height]
    return (
        values,
        dict(extent=extent, colorbar_rect=bar, colorbar_title=title, **scale),
        table,
        (span, visible),
    )


_CELLS_TAIL_10_4 = bytes.fromhex("000000010000000001000000000000000000000000010000000000")


_TRANSPARENCY = 286  # plot record byte, in 255ths


def _check_10_4_cells(body, tag):
    """Accept the blocks Origin 2027 (10.4) added to matrix plots only as a default draws them.

    Against style 0x74, relative to the colour level table:
    -374, 16 bytes: two doubles, zero in a new graph and 0.025 in one converted from
      an older project. Their meaning is unknown; both draw the same picture.
    -46, 12 bytes: unknown; identical in new and converted graphs.
    end, 27 bytes: the fixed closing block. Significance marks append after it.
    """
    if (
        body[tag - 374 : tag - 358] not in (bytes(16), struct.pack("<2d", 0.025, 0.025))
        or body[tag - 46 : tag - 34] != bytes.fromhex("00000000f401000101000000")
        or body[-27:] != _CELLS_TAIL_10_4
    ):
        raise OriginFormatError(
            "Unsupported Origin 10.4 matrix settings", code="origin_matrix_settings"
        )


def read_matrix_cells(
    raw, plot, limit, records, grid_sources, coordinates, *, read_colorbar, refusals
):
    header, _, end = plot
    if opju.uint16(header, 35) or header[17] != 0x81 or header[38] != 0x60:
        raise OriginFormatError("Unresolved matrix cell plot")
    source = opju.uint16(header, 4)
    (values, extent), _, record = _matrix_source(raw, records, source)
    if not 0 < source <= len(records) or list(records.values())[source - 1] != record:
        raise OriginFormatError("Matrix storage and plotted object refer to different sheets")
    if struct.unpack_from("<II", header, 7) != (0, record.used):
        raise OriginFormatError("Unsupported matrix cell subrange")
    packet = opju.plot_settings(raw, end, limit)
    _, body = packet
    scale, table = palette(packet, cell_fills=True)
    if not table.length_fields:
        raise OriginFormatError("Unresolved matrix cell spacing")
    child = table.length_fields[3] + 4
    size = struct.unpack_from("<I", body, child + 8)[0]
    fmt = child + 12 + size
    version = opju.plot_style_version(body, child)
    if version == 0x7C:
        _check_10_4_cells(body, table.first - _FIRST_INTERVAL)
        # Both switches live in the plot record. A new 10.4 heatmap has neither.
        if header[372] & 16:
            refusals.append(
                OriginFormatError(
                    "Unsupported Origin 10.4 heatmap labels", code="origin_heatmap_labels"
                )
            )
        if header[_TRANSPARENCY]:
            refusals.append(
                OriginFormatError(
                    "Unsupported Origin 10.4 heatmap transparency",
                    code="origin_heatmap_transparency",
                )
            )
    if (
        version not in (0x74, 0x7C)
        or size != 1
        or body[fmt - 1] != 0
        or body[fmt + 46 : fmt + 48] != b"\x08\x03"
        # A graph created in 10.4 writes 01 00 where older ones wrote 61 20.
        or body[fmt + 52 : fmt + 57]
        not in [bytes.fromhex("0000612011")] + [bytes.fromhex("0000010011")] * (version == 0x7C)
    ):
        raise OriginFormatError("Unsupported matrix cell spacing or label mode")
    gaps = struct.unpack_from("<HH", body, fmt + 48)
    if max(gaps) >= 100:
        raise OriginFormatError("Invalid matrix cell spacing")
    scale.update(extent=extent, cell_gaps=[v / 100 for v in gaps])
    bar = read_colorbar(scale, table, coordinates)
    settings = coordinates.pop("scale_settings", b"")
    # 10.4 can show a heading above a scale whose layout mode carries none. Its
    # placement is not decoded, so do not open the page without it.
    if version == 0x7C and settings and not scale["colorbar_title"]:
        if originscaleaxis.title_shown(settings):
            refusals.append(
                OriginFormatError(
                    "Unsupported Origin 10.4 colour scale title", code="origin_scale_title"
                )
            )
    if version == 0x7C and not header[491] & 64:
        scale["cell_edges"] = False  # taken out again by the caller
    if grid_sources is not None:
        grid_sources.append((record, 0, range(record.used)))
    return values, scale, table, bar


def restore_matrix_frame(axis, native, previous, edits, defaults):
    """Upgrade an independent matrix frame without applying the dormant opposite pen.

    The previous reader set both widths even with the top/right strokes hidden.
    When linking them, prefer the user's last changed pen over either old default.
    """
    pens = native.get("mirrored_axis_pens")
    if not pens:
        return []
    axis["mirrored_axis_pens"] = pens

    def styles(patches):
        return {p["prop"]: p["value"] for p in patches if p["gid"] == "axes_0"}

    old, live, current = map(styles, (previous, edits, defaults))
    extra = []
    for dim, pen in pens.items():
        near, far = ("bottom", "top") if dim == "x" else ("left", "right")
        mirror = far if pen["source"] == "near" else near
        prop = "spine_" + mirror
        if live.get(prop) == old.get(prop) != current[prop]:
            extra.append(SourcePatch(make_patch("axes_0", prop, current[prop])))
        for attr in ("linewidth", "color"):
            partners = [f"spine_{side}_{attr}" for side in (near, far)]
            if all(k in current for k in partners):
                value, patch = current[partners[0]], SourcePatch
                for k, v in live.items():
                    if k in partners and v != old.get(k):
                        # The user's pen wins, so both strokes are now an edit.
                        value, patch = v, dict
                extra.extend(
                    patch(make_patch("axes_0", k, value)) for k in partners if live.get(k) != value
                )
    return extra


@dataclass(frozen=True)
class ScalePlacement:
    page_size: tuple[int, int]
    layer_box: tuple[int, int, int, int]
    page_anchor: bool
    follows_layer: bool
    attachment: tuple[int, int]
    settings: tuple[int, int]
    horizontal: bool
    cell: dict
    title_only: bool
    edges: dict
    fontsize: float
    factor: float

    def annotation(self, bounds, cache, size, pen):
        """Invert the labelled strip layout into Origin annotation units."""
        left, top, right, bottom = bounds
        width, height = right - left, bottom - top
        cell = self.cell
        unit = cell["unit_pt"]
        current, _, _, inset = chartmodel.colorbar_cell_dimensions(cell, size)
        thickness = height if self.horizontal else width
        percent = None
        if round(current / unit) != thickness:
            full = chartmodel.colorbar_cell_dimensions({**cell, "strip_percent": 100}, size)[0]
            if full <= 0:
                raise OriginFormatError("Invalid colour scale font cell")
            percent = max(1, round(100 * thickness * unit / full))
            if percent > 65535:
                raise OriginFormatError("Colour scale thickness exceeds the native range")
            if "top_pt" in cell:
                inset = chartmodel.colorbar_cell_dimensions(
                    {**cell, "strip_percent": percent}, size
                )[3]
        x0, y0, x1, y1 = cache
        if self.horizontal:
            if self.title_only:
                # There are no tick labels. The attachment starts at the
                # top of the strip and the title follows its lower edge.
                return (left, top, width, height), percent
            height = y1 - y0
            if "top_pt" in cell:
                top -= round(inset / unit)
                height = max(height, thickness)
            elif "bottom" in self.edges:
                # A tick can project past the bottom from either edge.
                overflow = 0
                for side, down, inside in (("bottom", "out", 0), ("top", "in", thickness)):
                    edge = self.edges[side]
                    direction = pen.get("direction", edge["direction"])
                    if (
                        edge["visible"]
                        and edge["direction"] != "none"
                        and direction in (down, "inout")
                    ):
                        arm = pen.get("length", edge["length"]) / chartmodel.tick_mark_arms(
                            direction
                        )
                        overflow = max(overflow, round(arm / unit) - inside)
                top = bottom + overflow - height
        else:
            if "left_tick_scale" in cell:
                edge = self.edges["left"]
                left -= round(
                    chartmodel.colorbar_left_inset(
                        cell,
                        edge,
                        pen.get("direction", edge["direction"]),
                        pen.get("length", edge["length"]),
                    )
                    / unit
                )
            width = max(x1 - x0, thickness + 1)
        return (left, top, width, height), percent

    def attachment_values(self, annotation, viewport):
        left, top, width, height = annotation
        x, y, r, b = viewport or self.layer_box
        sx, sy = r - x, b - y
        size_x, size_y = sx, sy
        if self.page_anchor:
            # Page anchors use the whole page for the corner and the default
            # plotting area for the size (10000 height units = 3692 on 4923).
            x = y = 0
            sx, sy = self.page_size
            size_x, size_y = round(sx * 0.7), round(sy * 0.75)
        if min(sx, sy, size_x, size_y) <= 0:
            raise OriginFormatError("Invalid colour scale attachment")
        fw, fh = round(width * 10000 / size_x), round(height * 10000 / size_y)
        if min(fw, fh) <= 0 or max(fw, fh) > 65535:
            raise OriginFormatError("Colour scale attachment exceeds the native range")
        bounds = left, top, left + round(fw * size_x / 10000), top + round(fh * size_y / 10000)
        if min(bounds) < -32768 or max(bounds) > 32767:
            raise OriginFormatError("Colour scale rectangle exceeds the native range")
        return bounds, ((left - x) / sx, (top - y) / sy), (fw, fh)


def bind_colorbar(
    scale, coordinates, sid, fields, layout, patches, *, page_size, layer_box, long_minus=None
):
    """Share native scale bindings across data plots, surfaces and rings."""
    # 页面的长减号开关独立于色标自己的数字格式。
    if long_minus is False and "colorbar_significant_digits" in scale:
        scale["colorbar_style"]["minus_sign"] = "-"
    elif long_minus and "colorbar_decimal_places" in scale:
        scale["colorbar_style"]["minus_sign"] = "−"
    if layout is not None:
        previous = list(previous_colorbar_layouts(scale, coordinates))
        if previous:
            layout.setdefault("previous_scale_layouts", {})[sid] = previous
    span = coordinates.get("scale_style_span")
    if not span:
        return
    horizontal = "horizontal_endcap_pt" in scale or "top" in scale["colorbar_style"].get(
        "edges", {}
    )
    group = "axes_1.xticks" if horizontal else "axes_1.yticks"
    if (edges := coordinates.get("scale_edges")) and not edges["left"].labels:
        # The labelled side is part of the scaffold. A hidden row is a normal
        # tick-group override, so Show restores the right/top side and its
        # original formatter instead of selecting Matplotlib's left/bottom.
        if not edges["right"].labels:
            scale["colorbar_style"]["edges"]["top" if horizontal else "right"]["labels"] = True
            patches.append(make_patch(group, "visible", False))
        if fields is not None:
            fields[group, "visible"] = span, edges, "scale_tick_labels"
    for prop, value in coordinates.get("scale_labels", {}).items():
        # Broadcast the colour as an imported default so a more specific
        # tick-group edit has the same precedence as on a Matplotlib figure.
        gid, key = ("axes_1.colorbar", "tick_color") if prop == "color" else (group, prop)
        if value not in ("", "normal", "#000000"):
            patches.append(make_patch(gid, key, value))
        if fields is not None:
            field = span, prop, "scale_label"
            fields[gid, key] = fields[group, prop] = field
    if fields is None:
        return
    if geometry := coordinates.get("scale_geometry"):
        header, attachment, page_anchor = geometry
        style = scale["colorbar_style"]
        placement = ScalePlacement(
            page_size=page_size,
            layer_box=layer_box,
            page_anchor=page_anchor,
            follows_layer="layer_anchor" in style,
            attachment=attachment,
            settings=span,
            horizontal=horizontal,
            cell=coordinates["scale_cell"],
            title_only="label_cell" not in style,
            edges=style.get("edges", {}),
            fontsize=coordinates["scale_fontsize"],
            factor=coordinates["scale_factor"],
        )
        fields["axes_1", "position"] = header, placement, "scale_position"
    if interval := coordinates.get("scale_interval"):
        fields["colorbar:" + sid, "tick_interval"] = span, interval, "scale_interval"
    if number_edges := coordinates.get("scale_number_edges"):
        fields[group, "format"] = span, number_edges, "scale_tick_format"
    if table := coordinates.get("scale_tick_table"):
        for prop in ("major_values", "major_mode", "major_step"):
            fields[group, prop] = span, (sid, table), "scale_ticks"
    if title := coordinates.get("scale_title"):
        for prop in ("fontsize", "color", "text"):
            fields["axes_1.title", prop] = span, title, "scale_title"
        position = originscaleaxis.ScaleTitlePosition(
            title, page_size, scale["colorbar_style"]["title"]
        )
        fields["axes_1.title", "pos_frac"] = span, position, "scale_title_position"
    for prop, offset in (
        ("outline_visible", 24),
        ("extend", 25),
        ("outline_color", 40),
        ("outline_width", 44),
    ):
        fields["colorbar:" + sid, prop] = span, offset, "scale_style"
    if edges := coordinates.get("scale_edges"):
        for prop in ("length", "width", "mark_color"):
            fields[group, prop] = span, edges, "scale_tick_pen"
        if any(
            e["visible"] and e["direction"] != "none"
            for e in scale["colorbar_style"]["edges"].values()
        ):
            fields[group, "direction"] = span, edges, "scale_tick_pen"
    if "label_cell" in scale["colorbar_style"]:
        field = span, coordinates["scale_factor"], "scale_fontsize"
        fields["axes_1.colorbar", "tick_fontsize"] = fields[group, "fontsize"] = field


def previous_colorbar_layouts(scale, coordinates):
    style = scale.get("colorbar_style", {})
    if (
        "center_end_labels" in style.get("label_cell", {})
        or coordinates.get("restored_tick_pens")
        or "cell" in style.get("title", {})
    ):
        # Letter placement is independent of the strip's historical grid.
        yield from _prior_layouts(scale, coordinates)
        # Older panels stored end labels centred on the drawn text and
        # omitted the title offsets or the independent tick pens.
        style = dict(style)
        if "center_end_labels" in style.get("label_cell", {}):
            style["label_cell"] = {
                k: v for k, v in style["label_cell"].items() if k != "center_end_labels"
            }
            style.pop("title", None)
        elif "title" in style:
            title = {k: v for k, v in style["title"].items() if k != "cell"}
            if title.get("side") == "bottom":
                title["gap"] = 2 * style["label_pad"] + style["outline_width"] / 2
            style["title"] = title
        if coordinates.get("restored_tick_pens"):
            style.pop("edges", None)
        prior = dict(colorbar_style=style, colorbar_rect=scale["colorbar_rect"])
        yield prior
        scale = {**scale, **prior}
    # Earlier readers did not recover decimal precision on every guide,
    # and used ASCII hyphens on all fixed-precision scales. Match the style
    # and rectangle as a unit before offering the existing layout preview.
    missing = dict.fromkeys(coordinates.get("previous_unformatted_scale", ()))
    if missing or ("minus_sign" in style and "colorbar_decimal_places" in scale):
        prior = dict(
            colorbar_style={k: v for k, v in style.items() if k != "minus_sign"},
            colorbar_rect=scale["colorbar_rect"],
        )
        yield {**prior, **missing}
        for old in _prior_layouts({**scale, **prior}, coordinates):
            yield {**old, **missing}
    # Try combinations including missing precision first. A layout-only
    # match would otherwise hide the missing count on archived relief maps.
    yield from _prior_layouts(scale, coordinates)


def _prior_layouts(scale, coordinates):
    if old := coordinates.get("previous_edge_layout"):
        # Earlier panels predate both edge pens and the corresponding font
        # metrics. Try the complete old style before older attachment variants.
        yield old
        scale = {**scale, **old}
    yield from _prior_scale_styles(scale, coordinates)
    if old := coordinates.get("previous_font_layout"):
        # The archived panel may also predate relative attachments or
        # independent tick pens. Match its complete layout before upgrading.
        rect, pad, cap = old
        style = scale["colorbar_style"]
        cell = {k: v for k, v in style["label_cell"].items() if k != "em_scale"}
        previous = dict(
            colorbar_rect=rect,
            colorbar_style={**style, "label_cell": cell, "label_pad": pad},
        )
        if scale.get("horizontal_endcap_pt"):
            previous["horizontal_endcap_pt"] = cap
        yield previous
        yield from _prior_scale_styles({**scale, **previous}, coordinates)


def _prior_scale_styles(scale, coordinates):
    style = scale.get("colorbar_style", {})
    yield from _static_colorbar_layouts(scale, coordinates)
    if "label_cell" in style:
        old_caps = {"colorbar_extend": "neither"} if "restored_caps" in coordinates else {}
        if old_caps or "left_tick_scale" in style["label_cell"]:
            cell = {k: v for k, v in style["label_cell"].items() if k != "left_tick_scale"}
            previous = dict(
                colorbar_rect=scale["colorbar_rect"],
                colorbar_style={**style, "label_cell": cell},
                **old_caps,
            )
            yield from _prior_placements(previous, coordinates)
        previous = dict(
            colorbar_rect=coordinates.get("previous_cell_rect", scale["colorbar_rect"]),
            colorbar_style={k: v for k, v in style.items() if k != "label_cell"},
            **old_caps,
        )
        # A null value here represents an absent key in the archived model.
        previous.update(dict.fromkeys(coordinates.get("restored_precision", ())))
        yield from _prior_placements(previous, coordinates)


def _prior_placements(previous, coordinates):
    # Placement, end swatches and precision were recovered independently.
    # Match a whole archived layout, including earlier cells on a fixed strip.
    yield previous
    for placement in _static_colorbar_layouts(previous, coordinates):
        yield {**previous, **placement}


def _static_colorbar_layouts(scale, coordinates):
    """Layouts recorded by earlier panels before layer anchors and title metrics."""
    style = scale.get("colorbar_style")
    if style is None:
        # A matrix image may store just its scale rectangle and palette. Its
        # layout has no anchor or title style from a preceding reader to replay.
        return
    rect = scale["colorbar_rect"]
    cached = coordinates.get("cached_scale_rect", rect)
    static = {k: v for k, v in style.items() if k != "layer_anchor"}
    if cached != rect or "scale_title" in coordinates or "layer_anchor" in style:
        yield dict(
            colorbar_rect=cached, colorbar_style={k: v for k, v in static.items() if k != "title"}
        )
    if "layer_anchor" in style:
        yield dict(
            colorbar_rect=coordinates.get("previous_static_scale_rect", rect), colorbar_style=static
        )
        if "title" in style:
            yield dict(
                colorbar_rect=rect, colorbar_style={k: v for k, v in style.items() if k != "title"}
            )


def _strip_layout(box, dimensions, *, horizontal_ticks, flat_horizontal, horizontal):
    """Locate the coloured interval within the same annotation on either font grid."""
    x, y, width, height = box
    strip, gap, cap, inset = dimensions
    if horizontal_ticks:
        return [x, y + height - strip, width, strip], gap / 2, 0
    if flat_horizontal or horizontal:
        return [x, y + inset if horizontal else y, width, strip], gap / 2, cap if horizontal else 0
    return [x, y, strip, height], gap, 0


def _spectra(headers):
    return [
        (h, a, z) for h, a, z in headers if bytes(h[70:]).split(b"\0", 1)[0].startswith(b"SPECTRUM")
    ]


def _scale_object(raw, z, stop):
    if raw[z : z + 2] != b"\0\x80":
        raise OriginFormatError("Invalid colour scale settings")
    length, base = opju.varint(raw, z + 2)
    object_start = base + length
    end, settings = opju._lz4_record(raw, object_start, stop, limit=8192)
    return base, object_start, end, settings


def page_palette(raw, headers, stop, page_size):
    """A standalone Spectrum annotation has its own colour list and page anchor.

    It is independent of the plotted line/symbol slots, even when their colours match.
    The header rectangle supplies the size. Moving the anchor, not the cached left
    edge, moves the right-aligned strip in Origin.
    """
    bars = _spectra(headers(85))
    if not bars:
        return None
    if len(bars) != 1:
        raise OriginFormatError("Ambiguous page colour scales")
    h, _, z = bars[0]
    _, _, _, data = _scale_object(raw, z, stop)
    if (
        h[:3] != b"\0\0\x23"
        or h[35] != 0x48
        or h[40:42] != b"\x01\x01"
        or opju.uint16(h, 37) != len(data)
        or len(data) < 172
        or data[:12] != bytes.fromhex("6f627a340000010030000000")
        or data[24:28] != bytes.fromhex("02200030")
        or struct.unpack_from("<I", data, 112)[0] != len(data) - 116
        or data[116:128] != bytes.fromhex("69111111060001000c000000")
    ):
        raise OriginFormatError("Unsupported page colour scale")
    at = 144 + struct.unpack_from("<I", data, 140)[0]
    n = len(data) - at - 24
    if n <= 0 or n % 4 or struct.unpack_from("<6I", data, at) != (0, 2, 8, 0, 0, n):
        raise OriginFormatError("Invalid page colour table")
    left, top, right, bottom = struct.unpack_from("<4h", h, 3)
    width, height = right - left, bottom - top
    x, y = (f * size for f, size in zip(struct.unpack_from("<2d", h, 19), page_size))
    if not (0 < width < height and width <= x <= page_size[0] and 0 <= y <= page_size[1] - height):
        raise OriginFormatError("Unresolved page colour scale placement")
    return (x - width, y, x, y + height), [
        opju.color(data, i) for i in range(at + 24, len(data), 4)
    ]


def read_colorbar(
    raw,
    start,
    stop,
    rect,
    scale,
    table,
    coordinates,
    *,
    layer_scale=None,
    mapped_title=None,
    layer_rect=None,
    matrix_guide=False,
    prefixes=opju.framed_prefixes,
):
    bars = _spectra(prefixes(raw, start, stop, 85))
    if not bars:
        return None
    if coordinates is None or len(bars) != 1 or rect is None:
        raise OriginFormatError("Unresolved colour scale")
    h, a, z = bars[0]
    base, object_start, object_end, settings = _scale_object(raw, z, stop)
    if matrix_guide and len(settings) < 28:
        return None
    mode, layout, extend = originscaleaxis.scale_flags(settings)
    # The inheritance bit changes how tick labels are formatted, independently
    # of the attachment, title and strip geometry.
    inherit = bool(mode & originscaleaxis.INHERIT_FORMAT)
    vertical = mode in (3, 0x13)
    with_title = mode in (7, 0x17)
    if matrix_guide and not (vertical and layout == bytes.fromhex("200010")):
        return None
    coordinates["scale_style_span"] = (object_start, object_end)
    coordinates["scale_settings"] = bytes(settings)
    horizontal = mode == 0 and layout == bytes.fromhex("280110")
    flat_horizontal = mode in (0, 0x10) and layout == bytes.fromhex("280010")
    horizontal_ticks = mode == 2 and layout == bytes.fromhex("200010")
    titled_strip = mode == 0x12 and layout == bytes.fromhex("200010")
    numeric_vertical = mode == 1 and layout == bytes.fromhex("220010")
    if (
        len(settings) < 84
        or settings[:8] != bytes.fromhex("6f627a3400000100")
        or not (
            numeric_vertical
            or horizontal_ticks
            or titled_strip
            or horizontal
            or flat_horizontal
            or mode == 3
            or matrix_guide
            or ((vertical or with_title) and layout == bytes.fromhex("200010"))
        )
        or not opju.uint16(settings, 32)
    ):
        raise OriginFormatError("Unsupported colour scale layout")
    x, y, width, height = rect(struct.unpack_from("<4h", h, 3))
    # Origin stores the bar thickness and label gap as percentages of the font
    # cell. Resolve inherited labels against Arial, the reference Viewer face.
    # Round each Windows metric separately before applying the percentage.
    unit = rect((0, 0, 1, 1))[2]
    if horizontal_ticks and (layer_rect is None or layer_scale is None):
        layer = opju.sparse(raw, start, 147)
        layer_rect = rect(opju.layer_bounds(layer))
        layer_scale = struct.unpack_from("<d", layer, 139)[0]
        if not math.isfinite(layer_scale) or not 0 < layer_scale <= 100:
            raise OriginFormatError("Invalid colour scale layer size")
    fontsize = origintext.page_points(opju.uint16(settings, 80), layer_scale or 1)
    coordinates["scale_factor"] = layer_scale or 1
    cell = dict(
        unit_pt=unit, strip_percent=opju.uint16(settings, 32), pad_percent=opju.uint16(settings, 34)
    )
    previous_dimensions = chartmodel.colorbar_cell_dimensions(cell, fontsize)
    old_strip = previous_dimensions[0]
    # Viewer rounds the scaled nominal height on the tick grid first.
    # The glyph metrics still use the regular page grid.
    if not titled_strip:
        cell["em_scale"] = originmarks.LENGTH_SCALE
    dimensions = chartmodel.colorbar_cell_dimensions(cell, fontsize)
    strip, gap, _, _ = dimensions
    coordinates["scale_cell"] = cell
    layer_anchor = None
    attachment = None
    if h[2] == 35 and h[35] == 0x48:
        attachment = opju.sparse(raw[base:object_start], 0, 30, minimum=0)
        if len(attachment) != 30 or attachment[0] != 5:
            attachment = None
        elif h[40] & 3 in (0, 1) and struct.unpack_from("<HH", attachment, 1) == struct.unpack_from(
            "<II", attachment, 22
        ):
            coordinates["scale_geometry"] = (a, z), (base, object_start), bool(h[40] & 1)
    if (
        (vertical or with_title or horizontal_ticks or titled_strip)
        and layer_rect is not None
        and attachment is not None
        and h[40] & 3 == 0
    ):
        # This object is attached to the layer. Its physical rectangle in
        # the annotation header is just the cache from its previous layout.
        if not (horizontal_ticks or titled_strip):
            coordinates["cached_scale_rect"] = [x, y, old_strip, height]
        if vertical and not matrix_guide:
            coordinates["previous_static_scale_rect"] = coordinates["cached_scale_rect"]
        fx, fy = struct.unpack_from("<dd", h, 19)
        fw, fh = struct.unpack_from("<II", attachment, 22)
        left, top, layer_w, layer_h = layer_rect
        x = unit * round((left + fx * layer_w) / unit)
        y = unit * round((top + fy * layer_h) / unit)
        width = unit * round(fw / 10000 * layer_w / unit)
        height = unit * round(fh / 10000 * layer_h / unit)
        layer_anchor = dict(x=fx, y=fy, height=fh / 10000, unit_pt=unit)
        if horizontal_ticks or titled_strip:
            layer_anchor["width"] = fw / 10000
    # The earlier reader used a nominal 4/3-em cell. Only old saved panels
    # replay that width before previewing the font-resolved scale.
    legacy_em = round(fontsize * 4 / (3 * unit))
    coordinates["legacy_scale_width"] = unit * round(legacy_em * opju.uint16(settings, 32) / 100)
    coordinates["scale_fontsize"] = fontsize
    if (
        min(strip, width, height) <= 0
        or (not horizontal_ticks and strip >= width)
        or not table.tick_slots
    ):
        raise OriginFormatError("Invalid colour scale bounds or tick selection")
    scale.update(
        colorbar_rect=[x, y, strip, height],
        colorbar_title="",
        colorbar_ticks=[scale["levels"][i] for i in table.tick_slots],
        colorbar_extend=extend,
    )
    scale["colorbar_style"] = {
        "label_fontfamily": "Arial",
        "label_pad": gap,
        "outline_color": opju.color(settings, 40),
        # A zero GDI pen is a one-device-pixel hairline in the native Viewer.
        "outline_width": struct.unpack_from("<I", settings, 44)[0] / 500 or unit,
        "outline_visible": bool(settings[24] & originscaleaxis.OUTLINE),
    }
    if layer_anchor is not None:
        scale["colorbar_style"]["layer_anchor"] = layer_anchor
    if titled_strip:
        title = originscaleaxis.read_title(settings, below=True)
        edges = originscaleaxis.read(settings)
        if (
            not edges
            or title is None
            or not title.size
            or layer_anchor is None
            or any(e.labels or e.appearance()["visible"] for e in edges.values())
        ):
            raise OriginFormatError("Unresolved horizontal strip title or labels")
        scale.update(colorbar_rect=[x, y, width, strip], colorbar_title=title.displayed(""))
        scale["colorbar_style"].update(
            edges={"top": edges["right"].appearance(), "bottom": edges["left"].appearance()},
            title=title.appearance(unit, below=True),
        )
        coordinates["scale_title"] = title
        coordinates.pop("legacy_scale_width")
        return (a, z), not bool(h[40] & 16)
    # End-labelled strips ignore the flags. When several plots share a
    # palette only the table attached to the displayed scale owns its ticks.
    if not (horizontal or flat_horizontal):
        coordinates["scale_tick_table"] = table
    coordinates["scale_labels"] = originscaleaxis.label_style(settings)

    def number_format(edges):
        if not edges:
            return None
        right = edges["right"]
        # Hiding the numbers leaves their precision in the same record.
        if not (horizontal or flat_horizontal) and edges["left"].labels:
            return None
        number = right.number_format()
        if number is None or (number.count_at == 0) != numeric_vertical:
            return None
        if number.count_at == 3:
            coordinates["previous_unformatted_scale"] = number.precision
        coordinates["scale_number_edges"] = edges
        return number.precision

    layout_args = dict(
        horizontal_ticks=horizontal_ticks, flat_horizontal=flat_horizontal, horizontal=horizontal
    )
    box = x, y, width, height
    coordinates["previous_font_layout"] = _strip_layout(box, previous_dimensions, **layout_args)
    bounds, pad, cap = _strip_layout(box, dimensions, **layout_args)
    scale["colorbar_rect"] = bounds
    scale["colorbar_style"]["label_pad"] = pad
    scale["colorbar_style"]["label_cell"] = cell
    if horizontal_ticks:
        # This axis stores 700 tick pen units per inch. Pen widths retain their own scale.
        edges = originscaleaxis.read(
            settings, layer_scale=layer_scale or 1, length_scale=originmarks.LENGTH_SCALE
        )
        if not edges or edges["left"].labels:
            raise OriginFormatError("Unresolved horizontal colour scale labels")
        # The stored rectangle encloses both labels and swatches. The upper
        # scale edge faces the labels and the lower edge follows the rectangle.
        precision = number_format(edges)
        if not precision or "colorbar_decimal_places" not in precision:
            raise OriginFormatError("Unresolved horizontal colour scale number format")
        scale.update(precision)
        scale["colorbar_style"]["edges"] = {
            "top": edges["right"].appearance(),
            "bottom": edges["left"].appearance(),
        }
        coordinates["scale_edges"] = edges
        coordinates.pop("legacy_scale_width")
        return (a, z), not bool(h[40] & 16)
    if extend != "neither" and (numeric_vertical or (vertical and not matrix_guide)):
        # Early saved panels represented these scales without end swatches.
        coordinates["restored_caps"] = extend
    if numeric_vertical:
        edges = originscaleaxis.read(
            settings, older=True, numeric_scale=scale, coordinates=coordinates
        )
        if not number_format(edges) or "colorbar_decimal_places" not in scale:
            raise OriginFormatError("Unresolved numeric colour scale")
        scale["colorbar_style"]["edges"] = {side: e.appearance() for side, e in edges.items()}
        coordinates["scale_edges"] = edges
        return (a, z), not bool(h[40] & 16)
    if flat_horizontal or horizontal:
        cell["center_end_labels"] = True
    if flat_horizontal:
        edges = originscaleaxis.read(settings)
        if not edges:
            raise OriginFormatError("Missing end-labelled colour scale formatting")
        precision = number_format(edges)
        if not precision:
            raise OriginFormatError("Unresolved horizontal colour scale number format")
        if inherit:
            # An inherited end-labelled guide ignores both dormant tokens,
            # just like a vertical guide.
            precision = dict(colorbar_significant_digits=4)
        coordinates["previous_cell_rect"] = [x, y, width, height]
        scale.update(
            colorbar_ticks=[scale["levels"][0], scale["levels"][-1]],
            **precision,
            horizontal_endcap_pt=0,
        )
        coordinates.pop("legacy_scale_width")
        return (a, z), not bool(h[40] & 16)
    if horizontal:
        # The horizontal end-labelled guide stores its title as a counted
        # worksheet expression in the root of the native scale-axis tree.
        if (
            mapped_title is None
            or len(settings) < 145
            or settings[116:124] != bytes.fromhex("69111111 06000100")
            or struct.unpack_from("<I", settings, 112)[0] != len(settings) - 116
        ):
            raise OriginFormatError("Unresolved horizontal colour scale title")
        title = originscaleaxis.read_title(settings)
        if title is not None and title.size:
            # The worksheet reference stays live until the text itself is edited.
            mapped_title = title.displayed(mapped_title, reference="%(1R)")
            coordinates["scale_title"] = title
            scale["colorbar_style"]["title"] = title.appearance(unit, end_labelled=True)
        else:
            size, begin = opju.varint(settings, 144)
            if begin + size > len(settings) or not settings[begin : begin + size].endswith(
                b"\x05%(1R)\x01"
            ):
                raise OriginFormatError("Unsupported horizontal colour scale title")
        precision = number_format(originscaleaxis.read(settings))
        if precision:
            coordinates["previous_unformatted_scale"] = precision
            scale.update(precision)
        cell["top_pt"] = y
        coordinates["previous_cell_rect"] = [
            x,
            y + max(0, (height - old_strip) / 2),
            width,
            old_strip,
        ]
        if not 0 < cap < width / 2:
            raise OriginFormatError("Invalid horizontal colour scale extensions")
        scale.update(
            colorbar_ticks=[scale["levels"][0], scale["levels"][-1]],
            horizontal_endcap_pt=cap,
            colorbar_title=mapped_title,
        )
        # The old vertical strip width never applied to a horizontal guide.
        coordinates.pop("legacy_scale_width")
        return (a, z), not bool(h[40] & 16)
    if edges := originscaleaxis.read(
        settings, layer_scale=layer_scale or 1, older=layer_scale is not None
    ):
        if all(e.version == b"\x0b\x04" for e in edges.values()) or any(
            e.older_decimals() for e in edges.values()
        ):
            if any(e.version != b"\x0b\x04" for e in edges.values()):
                opju.note_resaved_layout("colour scale edge")
            # This scale measures the strip and gap using ascent + descent.
            # The later axis format adds internal leading to the cell.
            style = scale["colorbar_style"]
            coordinates["previous_edge_layout"] = dict(
                colorbar_rect=scale["colorbar_rect"],
                colorbar_style={**style, "label_cell": dict(cell)},
            )
            cell["include_leading"] = False
            metrics = chartmodel.colorbar_cell_dimensions(cell, fontsize)
            bounds, pad, _ = _strip_layout(box, metrics, **layout_args)
            scale["colorbar_rect"] = bounds
            style["label_pad"] = pad
        scale["colorbar_style"]["edges"] = {side: e.appearance() for side, e in edges.items()}
        if scale["colorbar_style"]["edges"]["left"]["visible"]:
            # The annotation includes the outside arm. Its positioning uses
            # 700 pen steps per inch even on a nominal 10-step-per-point axis.
            cell["left_tick_scale"] = originmarks.LENGTH_SCALE
        coordinates["scale_edges"] = edges
        precision = number_format(edges)
        if precision and not inherit:
            if edges["right"].version == b"\x0d\x04" and precision.get("colorbar_trim_zeros"):
                coordinates["restored_precision"] = precision
            scale.update(precision)
    elif layer_scale is None:
        # Some older guides lack a layer scale for resolving the pen in
        # points. The numeric format is independent of those units.
        precision = number_format(originscaleaxis.read(settings, older=True))
        if precision and not inherit:
            scale.update(precision)
    if with_title or matrix_guide:
        if (
            len(settings) < 145
            or settings[116:124] != bytes.fromhex("69111111 06000100")
            or struct.unpack_from("<I", settings, 112)[0] != len(settings) - 116
        ):
            raise OriginFormatError("Unresolved worksheet colour scale title")
        title = originscaleaxis.read_title(settings, implicit=matrix_guide)
        if title is None:
            size, begin = opju.varint(settings, 144)
            if (
                mapped_title is None
                or begin + size > len(settings)
                or not settings[begin : begin + size].endswith(b"\x09%(?R,@LM)\x01")
            ):
                raise OriginFormatError("Unsupported colour scale title expression")
        else:
            mapped_title = title.displayed(mapped_title)
            coordinates["scale_title"] = title
            scale["colorbar_style"]["title"] = title.appearance(unit)
        scale["colorbar_title"] = mapped_title
    if inherit and (vertical or with_title):
        scale["colorbar_significant_digits"] = 4
    return (a, z), not bool(h[40] & 16)
