"""Read the worksheet, sector geometry and live brushes of a grouped 2-D Origin pie."""

import math
import re
import struct
from copy import deepcopy
from dataclasses import dataclass

from . import (
    chartsectors,
    opju,
    originbarcolors,
    origincategories,
    originmatrix,
    originstrings,
    origintext,
)

FILL_OFFSET = 194
INDEXED_FILL = bytes.fromhex("65000800")
INHERITED_FILL = bytes.fromhex("67000800")
GRADIENT_VERSION = 0x6D
MAPPED_VERSION = 0x74
SINGLE_PIE_VERSIONS = (MAPPED_VERSION, 0x61)
RING_LAYOUT_FIELDS = {
    "hole_fraction": (165, "<B", 100),
    "ring_gap": (278, "<i", -50_000),
}


@dataclass(frozen=True)
class Brushes:
    frame: tuple[int, int]
    first: int
    count: int
    uniform: str | None
    start_index: int = 0
    row_column: str | None = None

    def offsets(self, columns, sector_count):
        rows = range(sector_count)
        if self.row_column:
            by_category = {}
            for row, category in enumerate((columns or {}).get(self.row_column, ())):
                by_category.setdefault(category, row)
            if len(by_category) != sector_count:
                raise opju.OriginFormatError("Unresolved pie sector worksheet rows")
            rows = by_category.values()
        return [self.first + 4 * ((self.start_index + row) % self.count) for row in rows]


# Plain, unboxed native caption appearance. The other text-frame fields
# include cached extents and alignment calculated for the current row.
_CAPTION_FRAME = (
    (10, b"\x08"),
    (23, b"\x01"),
    (25, bytes.fromhex("80 fc ff ff ff")),
    (42, bytes.fromhex("fc ff ff ff")),
)
PLAIN_CAPTION_FRAME = (*_CAPTION_FRAME, (58, b"\x06"))
CENTERED_CAPTION_FRAME = (*_CAPTION_FRAME, (58, b"\x07"))
CAPTION_ATTACHMENT = b"\x29\x04"
CATEGORY_SHARE = "%(c$)\r\n$(p,.1*)%"


def _row_style(
    raw, spans, caption, size, ink, *, template, scale, fields, gid, radial=False, centered=False
):
    word, header = spans
    size = origintext.page_points(size, scale)
    hdr = opju.sparse(memoryview(raw)[slice(*header)], 0, 115, minimum=105)
    length, start = opju.varint(raw, word[0] + 1)
    font = opju.sparse(memoryview(raw)[start : start + length], 0, 59, minimum=8)
    frame = CENTERED_CAPTION_FRAME if centered else PLAIN_CAPTION_FRAME
    if (
        hdr[40] & ~16 != (226 if radial else 34)
        or hdr[113:115] != CAPTION_ATTACHMENT
        or hdr[41] != 1
        or any(font[offset : offset + len(value)] != value for offset, value in frame)
        or any(hdr[11:19])
        or any(font[:2] if radial else font[:4])
        or any(font[6:8])
        or not 0 <= size <= 1000
        or (ink is None and hdr[107:111] != opju.AUTO_COLOR)
    ):
        return None
    # A row replaces the whole inherited run. Font changes alone must leave
    # the worksheet expression intact, even when it references multiple columns.
    try:
        run = origintext.parse(caption)
    except opju.OriginFormatError:
        return None
    if run.percentages or run.style.keys() - {"weight", "style", "fontfamily"}:
        return None
    style = {}
    if run.text != template.text:
        text = run.text.replace("\r\n", "\n")
        if not origintext.literal_label(text):
            return None
        style["text"] = text
    if run.style.get("weight") != template.style.get("weight"):
        style["bold"] = run.style.get("weight") == "bold"
    if "style" in run.style:
        style["italic"] = True
    if "fontfamily" in run.style:
        style["fontfamily"] = run.style["fontfamily"]
    if fields is not None:
        fields[gid, "text"] = word, run.span, "sector_text"
        # Regrouping can remove a label without changing its cached text run.
        # Write explicit row edits only, independent of the visible label set.
        for prop in ("weight", "style", "fontfamily"):
            fields[gid, prop] = word, None, "sector_format"
        fields[gid, "fontsize"] = word, scale, "sector_fontsize"
        fields[gid, "color"] = header, 107, "sector_color"
        fields[gid, "visible"] = header, 40, "sector_visible"
    if size:
        style["fontsize"] = size
    if hdr[40] & 16:
        style["visible"] = False
    if ink:
        style["color"] = ink
    return style


def read_labels(raw, record, notes, locations, fields, series, columns, template, layer_scale):
    """The PIE_n object customizes the sector starting on worksheet row n."""
    mode = record[146] & ~32, record[147]
    centered = mode == (128, 11)
    if centered:
        if template not in (b"%(c$)", rb"\b(%(c$))") or not 0 < layer_scale <= 100:
            return None, set()
        template = template.decode("ascii")
    elif mode == (129, 3):
        template, layer_scale = CATEGORY_SHARE, 1
    else:
        return None, set()
    inherited = origintext.parse(template)
    bold = inherited.style.get("weight") == "bold"
    fontsize = origintext.page_points(opju.uint16(record, 122), layer_scale)
    offset = int.from_bytes(record[148:150], "little", signed=True) / 100
    if not 0 < fontsize <= 1000 or (not centered and not 0 <= 1 + offset <= 10):
        return None, set()
    overrides, resolved = {}, set()
    rows = len(columns[series["x"]])
    for name, (caption, _, size, _, ink) in notes.items():
        number = re.fullmatch(r"PIE_([1-9][0-9]{0,6})", name)
        if not number or not 1 <= int(number[1]) <= rows:
            continue
        row = int(number[1]) - 1
        style = _row_style(
            raw,
            locations[name],
            caption,
            size,
            ink,
            template=inherited,
            scale=layer_scale,
            fields=fields,
            gid=f"axes_0.sector_label_{row}",
            centered=centered,
        )
        if style is None:
            overrides[str(row)] = None
            continue
        resolved.add(name)
        if style:
            overrides[str(row)] = style
    if fields is not None and locations:
        # Insert into the layer's annotation list before an existing object.
        # Origin can generate every label without caching any PIE_n objects.
        anchor = min(header for _, header in locations.values())
        fields["series:pie", "label_anchor"] = (
            anchor,
            ([series["x"]], "PIE_", template, layer_scale),
            "centered_sector_label_anchor" if centered else "sector_label_anchor",
        )
    return dict(
        fontsize=fontsize,
        fontfamily=[origintext.INHERITED_FAMILY, "Liberation Sans"],
        # Windows Arial ascent and descent in em. Origin adds 10% leading
        # between baselines; the outer cell ends at the first/last font edge.
        line_box=[1854 / 2048, 434 / 2048, 1.1 * 2288 / 2048],
        **(
            dict(content="category", radial_offset=offset, bold=bold)
            if centered
            else dict(decimals=1, distance=1 + offset)
        ),
        **({"rows": overrides} if overrides else {}),
    ), resolved


def _single_ring_geometry(body, directory, record):
    found = opju.plot_settings_child(body, directory, SINGLE_PIE_VERSIONS)
    if found is None:
        raise opju.OriginFormatError("Unknown pie settings version")
    child, _ = found
    if opju.plot_style_version(body, child) == 0x7C:
        opju.note_resaved_layout("pie settings")
    size = struct.unpack_from("<I", body, child + 8)[0]
    # The counted label template precedes fixed geometry controls. Use its
    # extent even when its contents resemble a native option tag.
    options = child + 12 + size + 32
    if (
        not size
        or options + 32 > directory
        or body[child + 11 + size] != 0
        or body[options : options + 8] != bytes.fromhex("0e2c131c fe74aa81")
    ):
        raise opju.OriginFormatError("Unresolved pie geometry settings")
    percent = struct.unpack_from("<d", body, options + 24)[0]
    if not 0 < percent <= 100:
        raise opju.OriginFormatError("Unsupported pie wedge total")
    geometry = {"sweep_angle": percent * 360 / 100} if percent != 100 else {}
    if body[options + 13] & 128:
        if record[165] >= 100:
            raise opju.OriginFormatError("Invalid pie hole size")
        geometry["hole_fraction"] = record[165] / 100
    return geometry, options, bytes(body[child + 12 : child + 11 + size])


@dataclass(frozen=True)
class SingleRing:
    header: tuple[int, int]
    settings: tuple[int, int]
    options: int
    flags: int
    hole: int
    percent: float

    def changes(self, source, displayed):
        """Keep the displayed circle, including the full disks drawn by earlier readers."""
        header, settings = [], []
        radius = displayed["radius"]
        if radius != source["radius"]:
            count = round(100 * radius)
            if count / 100 != radius:
                raise opju.OriginFormatError(
                    "Native sector radius requires whole percentage points"
                )
            header.append(
                (160, struct.pack("<H", round(100 * source["radius"])), struct.pack("<H", count))
            )
        hole = displayed.get("hole_fraction", 0)
        if hole != source.get("hole_fraction", 0):
            size = round(100 * hole)
            if size / 100 != hole:
                raise opju.OriginFormatError("Native pie hole requires whole percentage points")
            flags = self.flags | 128 if size else self.flags & ~128
            if flags != self.flags:
                settings.append(
                    (self.settings, self.options + 13, bytes([self.flags]), bytes([flags]))
                )
            if size and self.hole != size:
                header.append((165, bytes([self.hole]), bytes([size])))
        sweep = displayed.get("sweep_angle", 360)
        if sweep != source.get("sweep_angle", 360):
            percent = sweep * 100 / 360
            settings.append(
                (
                    self.settings,
                    self.options + 24,
                    struct.pack("<d", self.percent),
                    struct.pack("<d", percent),
                )
            )
        return header, settings


# 扇区边框的线型字节，取值与曲线线型表的前四项相同；0 是实线。
BORDER_STYLE = 207


def _pen(edgecolor, width, code):
    # 实线不写 linestyle，原来能打开的页读出来与从前一样。
    style = dict(edgecolor=edgecolor, linewidth=width / 500)
    if code:
        style["linestyle"] = opju.LINESTYLES[code]
    return style


def _bind_pen(fields, spans):
    """The sector border belongs to the plot: every level's record takes the same pen."""
    if fields is not None:
        for prop, at, kind in (
            ("edgecolor", 210, "color"),
            ("linewidth", 208, "points"),
            ("linestyle", BORDER_STYLE, "linestyle"),
        ):
            fields["series:pie", prop] = spans[0], (at, spans), "shared_ring_" + kind


def read(raw, plot, stop, ids, records, fields, layout):
    record, start, end = plot
    _, category, weight, first, last = opju.plot_columns(record, ids)
    if category not in records or weight not in records or category == weight:
        raise opju.OriginFormatError("Unresolved pie worksheet columns")
    categories, weights = records[category], records[weight]
    if (
        record[150] != 90
        or opju.uint16(record, 162)
        or any(record[166:170])
        or record[164] != 4
        or record[BORDER_STYLE] >= len(opju.LINESTYLES)
    ):
        raise opju.OriginFormatError("Unsupported pie projection, displacement or pen")
    if categories.text_table:
        names = origincategories.read(raw, categories, opju.MAX_JSON_NODES, worksheet_order=True)[0]
    else:
        names = opju._column(
            raw,
            categories,
            opju.MAX_JSON_NODES,
            strings=lambda: originstrings.read(raw, categories, limit=opju.MAX_JSON_NODES).strings,
        )
        if not all(isinstance(name, str) and name for name in names):
            raise opju.OriginFormatError("Unresolved pie worksheet category names")
    values = opju._column(raw, weights, opju.MAX_JSON_NODES - categories.rows)
    last = last or min(categories.used, len(values))
    if not 0 <= first < last <= min(categories.used, len(values)):
        raise opju.OriginFormatError("Invalid pie worksheet row bounds")
    if first or last != categories.used:
        raise opju.OriginFormatError("Unresolved partial category ordering of a pie")
    frame, body, members = originbarcolors.point_lists(
        opju.plot_settings(raw, end, stop), SINGLE_PIE_VERSIONS
    )
    directory = body.index(opju.POINT_LISTS)
    geometry, options, template = _single_ring_geometry(body, directory, record)
    slot, count = originbarcolors.color_list(members, 40, "Unresolved sector brushes")
    fill = record[FILL_OFFSET : FILL_OFFSET + 4]
    incremented = fill[0] == 0 and fill[2:] == b"\0\x20"
    first_ink = fill[1] if incremented else 0
    uniform = None if incremented or fill == INDEXED_FILL else opju.color(record, FILL_OFFSET)
    colors = [uniform] if uniform else [opju.color(body, slot + 4 * i) for i in range(count)]
    if incremented:
        first_ink %= len(colors)
        colors = colors[first_ink:] + colors[:first_ink]
        geometry["color_by_row"] = True
    radius = opju.uint16(record, 160) / 100
    # Native rotation counts clockwise from the positive horizontal direction.
    series = dict(
        id="pie",
        node="pie",
        axes="axis",
        kind="pie",
        x=category,
        y=weight,
        pie=dict(
            colors=colors,
            radius=radius,
            start_angle=(-opju.uint16(record, 154)) % 360,
            clockwise=not bool(record[146] & 32),
            **geometry,
        ),
        style=_pen(opju.color(record, 210), opju.uint16(record, 208), record[BORDER_STYLE]),
    )
    if fields is not None:
        fields["series:pie", "facecolor"] = (
            (start, end),
            Brushes(frame, slot, count, uniform, first_ink, category if incremented else None),
            "sector_brush",
        )
    _bind_pen(fields, ((start, end),))
    if layout is not None:
        layout["single_rings"] = {
            "pie": SingleRing(
                opju.record_frame(raw, start),
                frame,
                options,
                body[options + 13],
                record[165],
                struct.unpack_from("<d", body, options + 24)[0],
            )
        }
        layout["worksheet_views"] = {
            k: (records[k], range(first, last)) for k in (category, weight)
        }
    return series, {"columns": {category: names[first:last], weight: values[first:last]}}, template


def _ring_template(record, packet, index, threshold, layout):
    frame, body = packet
    inherited = record[194:198] == INHERITED_FILL
    child = opju.plot_settings_child(
        body, len(body), GRADIENT_VERSION if inherited else MAPPED_VERSION
    )
    if not child or record[146] & ~34 != 136 or record[147] not in ((1,) if inherited else (3, 11)):
        return None
    if opju.plot_style_version(body, child[0]) == 0x7C:
        opju.note_resaved_layout("pie ring settings")
    at = child[0] + 8
    length = struct.unpack_from("<I", body, at)[0]
    if not 1 <= length <= 8192 or at + 4 + length > len(body) or body[at + 3 + length] != 0:
        raise opju.OriginFormatError("Invalid ring label format")
    if index == 0 and inherited:
        # The root plot owns the percentage for every ring. Child blocks
        # contain independent-looking values that the native plot ignores.
        start = at + 4 + length
        offset = start + 200
        if offset + 4 > len(body):
            raise opju.OriginFormatError("Missing radial label threshold")
        percent = struct.unpack_from("<f", body, offset)[0]
        if not 0 <= percent <= 100:
            raise opju.OriginFormatError("Invalid radial label threshold")
        threshold["min_label_percent"] = percent
        if layout is not None:
            layout["ring_threshold"] = frame, offset
    return body[at + 4 : at + 3 + length].decode() if record[147] & 8 else "%(c$)"


def _root_colors(packet):
    frame, body, members = originbarcolors.point_lists(packet, GRADIENT_VERSION)
    directory = body.index(opju.POINT_LISTS)
    slot, count = originbarcolors.color_list(
        members, 40, "Unresolved hierarchical sector colour list"
    )
    if directory < 13 or struct.unpack_from("<I", body, directory - 13)[0] != 5:
        raise opju.OriginFormatError("Unresolved hierarchical sector colour list")
    return [opju.color(body, slot + i * 4) for i in range(count)], (frame, slot)


def read_hierarchy(raw, plots, stop, ids, records, fields, layout):
    """Read ordered category DataPlots, their common measure and their active brush."""
    if not 2 <= len(plots) <= 16:
        raise opju.OriginFormatError("Unresolved number of sector levels")
    budget = opju.MAX_JSON_NODES
    categories, columns, views, tables = [], {}, {}, []
    rings, threshold = [], {}
    brush = weights = geometry = None
    inherited = plots[0][0][194:198] == INHERITED_FILL
    if inherited and len(plots) != 3:
        raise opju.OriginFormatError("Unresolved number of inherited colour levels")
    for index, (record, _, end) in enumerate(plots):
        _, key, weight, first, last = opju.plot_columns(record, ids)
        if record[6] & 1:
            opju.note_resaved_layout("sector flags")
        if (
            record[76] != 122
            or record[6] & ~1 != (32 if not index else 16)  # 10.4 adds bit 0
            or key not in records
            or weight not in records
            or key == weight
            or key in categories
            or first
            or record[150] != 90
            or record[151] != (255 if inherited else 0)
            or any(record[161:164])
            or record[164] != (250 if inherited else 133)
            or record[165] >= 100
            or any(record[166:170])
            or record[194:198] != (INHERITED_FILL if inherited else bytes.fromhex("ffff6000"))
            or record[BORDER_STYLE] >= len(opju.LINESTYLES)
            or not 0 < record[160] <= 100
        ):
            raise opju.OriginFormatError(
                "Unsupported hierarchical sector geometry or colour binding"
            )
        if not last:
            last = records[weight].used
        if last != records[key].used or last != records[weight].used:
            raise opju.OriginFormatError("Unresolved hierarchical worksheet range")
        settings = (
            record[160],
            tuple(
                struct.unpack_from(fmt, record, offset)[0] / factor
                for offset, fmt, factor in RING_LAYOUT_FIELDS.values()
            ),
            opju.uint16(record, 154),
            bool(record[146] & 32),
            opju.color(record, 210),
            opju.uint16(record, 208),
            record[BORDER_STYLE],
        )
        # Keep only the template and write locations, not all expanded DataPlots.
        limit = plots[index + 1][1] if index + 1 < len(plots) else stop
        packet = opju.plot_settings(raw, end, limit)
        template = _ring_template(record, packet, index, threshold, layout)
        rings.append((record, template))
        if inherited and index == 0:
            colors, native_table = _root_colors(packet)
            current = dict(colors=colors, sibling_lightness=[-12, 12], continue_final_ramp=True)
            tables.append(native_table)
        elif inherited:
            # The child plots retain dormant colour lists. Only the first
            # DataPlot controls the root keys and every descendant's brush.
            current = brush
        else:
            scale, native_table = originmatrix.palette(packet)
            current = dict(scale=scale)
            tables.append(native_table)
        if index == 0:
            weights, geometry, brush = weight, settings, current
            columns[weight] = opju._column(raw, records[weight], budget)[:last]
            budget -= len(columns[weight])
            views[weight] = records[weight], range(last)
        elif weight != weights or geometry != settings or brush != current:
            raise opju.OriginFormatError("Inconsistent hierarchical DataPlot bindings")
        rec = records[key]
        if rec.text_table:
            columns[key] = origincategories.read(raw, rec, budget, worksheet_order=True)[0][:last]
        elif inherited and rec.mixed_cells and rec.checksum is not None:
            pool = originstrings.read(raw, rec, limit=budget)
            columns[key] = opju._column(raw, rec, budget, strings=pool.strings)[:last]
            if not all(isinstance(v, str) and v for v in columns[key]):
                raise opju.OriginFormatError("Unresolved mixed sector category")
        else:
            raise opju.OriginFormatError("Unresolved hierarchical category ordering")
        budget -= last
        categories.append(key)
        views[key] = records[key], range(last)
    _bind_pen(fields, tuple((start, end) for _, start, end in plots))
    if layout is not None:
        layout["worksheet_views"] = views
        layout["ring_frames"] = {"pie": [opju.record_frame(raw, start) for _, start, _ in plots]}
        if inherited:
            layout["root_palette"] = {"pie": tables[0]}
    radius, dimensions, rotation, reverse, pen, width, code = geometry
    radial = dict(zip(RING_LAYOUT_FIELDS, dimensions, strict=True))
    if radial["ring_gap"] < -1:
        raise opju.OriginFormatError("Unresolved overlapping sector rings")
    return (
        dict(
            id="pie",
            node="pie",
            axes="axis",
            kind="pie",
            x=categories[0],
            y=weights,
            pie=dict(
                radius=radius / 100,
                **{key: value for key, value in radial.items() if value},
                start_angle=(-rotation) % 360,
                clockwise=not reverse,
                subcategories=categories[1:],
                **brush,
                **threshold,
            ),
            style=_pen(pen, width, code),
        ),
        {"columns": columns},
        tuple(tables),
        rings,
    )


def _global_category_rows(groups):
    """Recover a column rank only when the observed sibling comparisons determine it."""
    previous = {}
    successors = {}
    indegree = {}
    owners = {}
    for path, rows in groups:
        parent, category = path[:-1], path[-1]
        row = rows[0][0]
        owners[category] = min(row, owners.get(category, row))
        successors.setdefault(category, set())
        indegree.setdefault(category, 0)
        if parent in previous and category not in successors[previous[parent]]:
            successors[previous[parent]].add(category)
            indegree[category] += 1
        previous[parent] = category
    ready = [key for key in indegree if not indegree[key]]
    order = []
    while len(ready) == 1:
        category = ready.pop()
        order.append(owners[category])
        for child in successors[category]:
            indegree[child] -= 1
            if not indegree[child]:
                ready.append(child)
    return order if len(order) == len(owners) else None


def read_order(raw, series, columns, records, notes, locations, layer_box, layout):
    """Recover sibling order from row-owned radial labels and verify it against sector mass."""
    spec = series["pie"]
    keys = [series["x"], *spec["subcategories"]]
    mixed = {i: key for i, key in enumerate(keys, 1) if not records[key].text_table}
    if not mixed:
        return
    weights = columns[series["y"]]
    if not weights or any(
        type(w) not in (float, int) or not math.isfinite(w) or w <= 0 for w in weights
    ):
        raise opju.OriginFormatError("Unresolved radial category anchors for empty sectors")
    cx, cy = (layer_box[0] + layer_box[2]) / 2, (layer_box[1] + layer_box[3]) / 2
    direction = -1 if spec["clockwise"] else 1
    anchors = {}
    order = {}
    # A native text-category table supplies one order for every parent.
    global_keys = [key for key in keys[1:] if records[key].text_table]
    spec["global_categories"] = global_keys
    owners = {
        (depth, rows[0][0])
        for depth, groups in enumerate(chartsectors.partition_rows(series, columns), 1)
        if depth in mixed
        for _, rows in groups
    }
    for depth, key in enumerate(keys, 1):
        prefix = "PIE_" if depth == 1 else f"PIE_{depth}_"
        ranked = []
        for name, (_, bounds, _, attach, _) in notes.items():
            suffix = name.removeprefix(prefix)
            if not name.startswith(prefix) or not re.fullmatch(r"[1-9][0-9]{0,6}", suffix):
                continue
            row = int(suffix) - 1
            if depth in mixed and (row >= len(weights) or attach != 1):
                raise opju.OriginFormatError("Invalid row-owned radial label")
            x, y = (bounds[0] + bounds[2]) / 2 - cx, cy - (bounds[1] + bounds[3]) / 2
            angle = math.degrees(math.atan2(y, x))
            # Origin keeps the other rows' caption records when groups merge.
            # Only the current representatives give an angular measurement.
            if (depth, row) in owners:
                ranked.append(((direction * (angle - spec["start_angle"])) % 360, row))
                if len(ranked) > 1024:
                    raise opju.OriginFormatError("Too many row-owned sectors")
            frame = opju.record_frame(raw, locations[name][1][0])
            anchors[depth, row] = (frame, bounds, math.hypot(x, y), angle)
        if depth in mixed:
            order[key] = [row for _, row in sorted(ranked)]
    spec["sector_order"] = order
    for path, rows, a, b, _, _ in chartsectors.sectors(series, columns):
        if len(path) not in mixed:
            continue
        owner = len(path), rows[0][0]
        if owner not in anchors:
            raise opju.OriginFormatError("Missing row-owned radial label")
        _, _, radius, angle = anchors[owner]
        error = abs((angle - (a + b) / 2 + 180) % 360 - 180)
        if radius < 1 or error >= abs(b - a) / 2 or math.radians(error) * radius > 3:
            raise opju.OriginFormatError("Radial label order differs from the worksheet weights")
    measured = order.copy()
    for depth, groups in enumerate(chartsectors.partition_rows(series, columns), 1):
        if depth in mixed and (rank := _global_category_rows(groups)):
            key = mixed[depth]
            order[key] = rank
            global_keys.append(key)
    if not global_keys:
        spec.pop("global_categories")
    if layout is not None:
        layout["radial_anchors"] = (layer_box, anchors)
        layout["radial_source_order"] = measured


def legend_entries(text, source, categories, word, fields):
    """Bind the native m1, m2, ... samples to the live root sectors."""
    items = []
    bindings = {}
    offset = 0
    for line in text.splitlines(keepends=True):
        row = line.rstrip("\r\n")
        match = re.fullmatch(r"\\l\(1,m([1-9][0-9]{0,3}),2\) (.+)", row)
        if not match or int(match[1]) > 1024:
            return None
        ordinal = int(match[1]) - 1
        caption = match[2]
        linked = caption == f"%(1,m{ordinal + 1},2)"
        if not linked and not origintext.literal_label(caption):
            return None
        index = len(items)
        entry = dict(index=index, series=source, member=ordinal, label=caption)
        span = offset + len(row[: match.start(2)].encode()), offset + len(row.encode())
        key = f"axes_0.legend.texts_{index}", "text"
        if linked:
            entry.update(label="@@@", group_label=True)
            label = categories[ordinal] if ordinal < len(categories) else "@@@"
            bindings[key] = word, (span, label), "linked_text"
        else:
            bindings[key] = word, span, "text"
        items.append(entry)
        offset += len(line.encode())
    if fields is not None:
        fields.update(bindings)
    return items


def anchor_changes(series, old, new, layout, *, viewport=None):
    """Move native row-label bounds with the sectors selected by the edited worksheet."""
    box, anchors = layout["radial_anchors"]
    target = viewport or box
    if old == new and target == box:
        return {}, {}
    keys = [series["x"], *series["pie"]["subcategories"]]
    unchanged = {}
    for key in keys:
        if len(old[key]) != len(new[key]):
            raise opju.OriginFormatError(
                "Changing the number of radial worksheet rows is unresolved"
            )
        pairs = set(zip(old[key], new[key]))
        unchanged[key] = len(set(old[key])) == len(pairs) == len(set(new[key]))
    mixed = layout["radial_source_order"]
    for depth, groups in enumerate(chartsectors.partition_rows(series, new), 1):
        key = keys[depth - 1]
        if key not in mixed or len({path[:-1] for path, _ in groups}) == len(groups):
            continue
        # Explicit tables have a known rank. A mixed-text column derives its
        # rank from the complete worksheet, including rows in other parents.
        if not unchanged[key] or (
            key not in series["pie"].get("global_categories", ())
            and not all(unchanged[parent] for parent in keys[: depth - 1])
        ):
            raise opju.OriginFormatError(
                "Cannot preserve native radial order after merging or splitting categories"
            )
    weight = series["y"]
    if all(unchanged.values()) and old[weight] == new[weight] and box == target:
        return {}, {}
    if any(not value for value in new[weight]):
        raise opju.OriginFormatError("Missing radial category anchor for zero weight")
    cx, cy = (target[0] + target[2]) / 2, (target[1] + target[3]) / 2
    scale = min(target[2] - target[0], target[3] - target[1]) / min(
        box[2] - box[0], box[3] - box[1]
    )
    updates, additions = {}, {}
    old_owners = {
        (depth, rows[0][0])
        for depth, groups in enumerate(chartsectors.partition_rows(series, old), 1)
        for _, rows in groups
    }
    templates = {}
    for owner, anchor in anchors.items():
        if owner in old_owners and anchor[2] >= 1:
            templates.setdefault(owner[0], anchor)
    for path, rows, a, b, _, _ in chartsectors.sectors(series, new):
        owner = len(path), rows[0][0]
        new_label = owner not in anchors and owner not in old_owners
        if not new_label and keys[len(path) - 1] not in mixed:
            continue
        anchor = templates.get(len(path)) if new_label else anchors.get(owner)
        if anchor is None:
            raise opju.OriginFormatError("Missing native caption anchor for regrouped sector")
        frame, bounds, radius, _ = anchor
        radius *= scale
        left, top, right, bottom = bounds
        angle = math.radians((a + b) / 2)
        dx = round(cx + radius * math.cos(angle) - (left + right) / 2)
        dy = round(cy - radius * math.sin(angle) - (top + bottom) / 2)
        try:
            moved = struct.pack("<4h", left + dx, top + dy, right + dx, bottom + dy)
        except struct.error as exc:
            raise opju.OriginFormatError("Radial anchor outside the native page range") from exc
        if new_label:
            additions[owner] = moved
        else:
            updates[frame] = [(3, struct.pack("<4h", *bounds), moved)]
    return updates, additions


def layout_changes(native, archived, live, layout):
    """Recover the source identity and the exact edits to each owning DataPlot."""
    baseline = []
    changes = {}
    inks = {}
    ring_edits = []
    frames = layout.get("ring_frames", {})
    singles = layout.get("single_rings", {})
    if not frames and not singles:
        return live, changes, inks, ring_edits
    for source, old, new in zip(native, archived, live, strict=True):
        if new["id"] == old["id"] == source["id"] and new["id"] in singles and "pie" in new:
            spec = source["pie"]
            original = dict(new["pie"])
            for key in ("radius", "sweep_angle", "hole_fraction"):
                if key in spec:
                    original[key] = spec[key]
                else:
                    original.pop(key, None)
            ring = singles[new["id"]]
            header, settings = ring.changes(spec, new["pie"])
            if header:
                changes[ring.header] = header
            if settings:
                ring_edits.extend(settings)
            baseline.append({**new, "pie": original})
            continue
        if (
            new["id"] != old["id"]
            or new["id"] not in frames
            or "pie" not in new
            or "pie" not in old
        ):
            baseline.append(new)
            continue
        original = dict(new["pie"])
        edits = []
        previous = old["pie"]
        # Archived panels stored one representative per plotted sector, in page
        # order. Accept that exact measured order when comparing source identity.
        source_pie = source.get("pie", {})
        if (
            source_pie.get("global_categories")
            and "global_categories" not in previous
            and "global_categories" not in original
            and original.get("sector_order")
            == previous.get("sector_order")
            == layout.get("radial_source_order")
        ):
            original["global_categories"] = source_pie["global_categories"]
            original["sector_order"] = source_pie["sector_order"]
            if "continue_final_ramp" not in previous and "continue_final_ramp" not in original:
                original["continue_final_ramp"] = source_pie["continue_final_ramp"]
        if (
            "min_label_percent" in source_pie
            and "min_label_percent" not in previous
            and "min_label_percent" not in original
        ):
            # Older panels imported cached visibility on individual text records.
            # Only recognize the exact policies reconstructed from this archive.
            cached = deepcopy(source_pie["ring_labels"])
            for depth, row in layout.get("cached_hidden_labels", ()):
                cached[depth].setdefault("rows", {}).setdefault(row, {})["visible"] = False
            if cached == previous.get("ring_labels") == original.get("ring_labels"):
                original["ring_labels"] = source_pie["ring_labels"]
                original["min_label_percent"] = source_pie["min_label_percent"]
        if "min_label_percent" in previous and "min_label_percent" in original:
            before, after = previous["min_label_percent"], original["min_label_percent"]
            if after != before and "ring_threshold" in layout:
                frame, offset = layout["ring_threshold"]
                encoded = struct.pack("<f", after)
                # A decimal chosen in the UI must round-trip through the native float.
                if struct.unpack("<f", encoded)[0] != after:
                    raise opju.OriginFormatError(
                        "Native label threshold cannot represent this precision"
                    )
                ring_edits.append((frame, offset, struct.pack("<f", before), encoded))
                original["min_label_percent"] = before
        if palette := layout.get("root_palette", {}).get(new["id"]):
            frame, offset = palette
            colors = original.get("colors", [])
            before = previous.get("colors", [])
            if len(colors) != len(before):
                raise opju.OriginFormatError(
                    "Changing the length of a native sector palette is unresolved"
                )
            for i, (old_ink, new_ink) in enumerate(zip(before, colors, strict=True)):
                if old_ink.lower() != new_ink.lower():
                    inks.setdefault(frame, {})[offset + 4 * i] = new_ink
            original["colors"] = before
        # Earlier panels drew nonzero spacing as touching rings on solid-center
        # pages. Keep that displayed spacing when saving one of those panels.
        if (
            source["id"] == old["id"]
            and (source_pie := source.get("pie", {})).get("ring_gap")
            and "ring_gap" not in previous
            and "hole_fraction" not in source_pie
        ):
            previous = {**previous, "ring_gap": source_pie["ring_gap"]}
        for key, (offset, fmt, factor) in RING_LAYOUT_FIELDS.items():
            before, after = previous.get(key, 0), original.pop(key, 0)
            if key in previous:
                original[key] = before
            if after != before:
                try:
                    count = round(after * factor)
                    if count / factor != after:
                        raise opju.OriginFormatError(
                            f"Native {key} cannot represent this precision"
                        )
                    edits.append(
                        (offset, struct.pack(fmt, round(before * factor)), struct.pack(fmt, count))
                    )
                except (OverflowError, struct.error) as exc:
                    raise opju.OriginFormatError(f"Native {key} is out of range") from exc
        baseline.append({**new, "pie": original})
        if edits:
            changes.update((frame, edits) for frame in frames[new["id"]])
    return baseline, changes, inks, ring_edits


def ring_labels(raw, rings, notes, locations, fields, layer_scale, rows, columns, pie, layout):
    """Read each ring's dynamic format and any independent worksheet-row captions."""
    policies, resolved = [], set()
    for depth, (record, template) in enumerate(rings, 1):
        if template is None:
            policies.append(None)
            continue
        bold = template == r"\b(%(c$))"
        decimals = re.fullmatch(r"%\(c\$\) \| \$\(y,\.([0-9])\*\)", template)
        size = opju.uint16(record, 122) * layer_scale
        if (not bold and template != "%(c$)" and not decimals) or not 0 < size <= 1000:
            policies.append(None)
            continue
        policy = dict(
            content="category_value" if decimals else "category",
            decimals=int(decimals[1]) if decimals else 0,
            bold=bold,
            fontsize=size,
            fontfamily=origintext.INHERITED_FAMILY,
        )
        radial_offset = int.from_bytes(record[148:150], "little", signed=True) / 100
        if radial_offset:
            policy["radial_offset"] = radial_offset
        policies.append(policy)
        prefix = "PIE_" if depth == 1 else f"PIE_{depth}_"
        if fields is not None and locations:
            anchor = min(header for _, header in locations.values())
            fields[f"ring:{depth}", "label_anchor"] = (
                anchor,
                (columns[:depth], prefix, template, layer_scale),
                "automatic_ring_label_anchor"
                if "min_label_percent" in pie
                else "ring_label_anchor",
            )
        inherited_run = origintext.parse(template)
        for name, (caption, _, native_size, _, ink) in notes.items():
            suffix = name.removeprefix(prefix)
            if (
                not name.startswith(prefix)
                or not re.fullmatch(r"[1-9][0-9]{0,6}", suffix)
                or int(suffix) > rows
            ):
                continue
            row = int(suffix) - 1
            style = _row_style(
                raw,
                locations[name],
                caption,
                native_size,
                ink,
                template=inherited_run,
                scale=layer_scale,
                fields=fields,
                gid=f"axes_0.ring_{depth}_label_{row}",
                radial=True,
            )
            if fields is not None:
                # Origin 2027 keeps drawing a ring label whose object is hidden,
                # so hiding one is not written and the save lists it.
                fields.pop((f"axes_0.ring_{depth}_label_{row}", "visible"), None)
            if style and "min_label_percent" in pie and style.pop("visible", None) is False:
                if layout is not None:
                    layout.setdefault("cached_hidden_labels", []).append((depth - 1, str(row)))
            if style is None or style:
                policy.setdefault("rows", {})[str(row)] = style
            if style is None:
                continue
            resolved.add(name)
    return policies, resolved
