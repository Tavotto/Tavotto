"""Map one Origin graph page into the same closed model and bindings as computed SVG."""

from __future__ import annotations

import math
import re
import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from functools import cached_property, partial, wraps
from itertools import chain

from . import (
    chartfields,
    chartlooks,
    chartmodel,
    chartsectors,
    chartstacks,
    opju,
    originarrows,
    originaxisstyle,
    originbarmap,
    originbox,
    originboxhist,
    originbridge,
    originbubbles,
    origincalendar,
    origincategories,
    originchord,
    origincolumns,
    origindistribution,
    origindistributionbox,
    originembedded,
    origingroupmatrix,
    origingroupstyle,
    originibox,
    originimage,
    originlayers,
    originlegend,
    originmarks,
    originmatrix,
    originmeanbox,
    originnetwork,
    originnotch,
    originpie,
    originplotlabel,
    originpolar,
    originpolygon,
    originprofiles,
    originpyramid,
    originquartiles,
    originreference,
    originregions,
    originreplay,
    originreports,
    originrowgroups,
    originscaleaxis,
    originspatial,
    originspatialtitles,
    originsquares,
    originstrings,
    originternary,
    origintext,
    origintextbox,
    originviolin,
    originwaterfall,
)
from .opju import OriginFormatError
from .origingroupstyle import (
    FILL_ABOVE_CURVE,
    FILL_BELOW_CURVE,
    FILL_FLAGS,
    FILL_TRANSPARENCY,
    LINE_TRANSPARENCY,
    OPACITY_STEPS,
    SYMBOL_TRANSPARENCY,
    band_transparency,
)
from .patchspec import make_patch, with_patch_value


class PageSelectionRequired(OriginFormatError):
    def __init__(self, pages: list[str], previews: dict[str, tuple[int, int]]):
        self.pages = pages
        self.previews = previews
        super().__init__("Select a graph page")


class LayerSelectionRequired(OriginFormatError):
    def __init__(self, page, numbers, total, detail, codes=()):
        super().__init__(detail, codes=codes)
        self.page, self.numbers, self.total = page, numbers, total


LINESTYLES = opju.LINESTYLES
ERROR_DIRECTIONS = {1: "plus", 2: "minus", 3: "both"}
_COLUMN_REF = re.compile(
    r"%\((?:([1-9][0-9]{0,4})\.)?([1-9][0-9]{0,4}|\?)([XY]?)\s*(?:,\s*@"
    r"(?:(LA|LS|LM|LC|LL|LU|LG|LN|LP(?:[1-9][0-9]{0,4})?|U|C|R|W|WS)|WT\s*,\s*([A-Z0-9][A-Z0-9_]{0,17})\s*,\s*([LUC])))?\s*\)",
    re.ASCII | re.I,
)
# Origin measures default horizontal-title clearance in 70/in tick arms.
_TICK_LABEL_ARMS = {"outward": 1.75, "inward": 1.125}
_XTITLE_ARMS = {"outward": 2.2 * originmarks.LENGTH_SCALE, "inward": 1.6 * originmarks.LENGTH_SCALE}
# 瀑布图的 X 标题比平面图更贴近刻度数字，按标题字号收回；两页样例校准。
_WATERFALL_TITLE_LIFT_EM = 0.49


#: The plot library's own sample length, stated where the saved box sizes the rows.
ROW_BOX_SAMPLE = 2.0
#: Four thousandths of the font size at 86 in the paint record hold the space
#: Origin paints around the saved box; 124 is one eighth of the text size.
_KEY_MARGINS = bytes.fromhex("7c007c007c007c00")
#: Origin saves a legend box one text line high per row and as wide as its text:
#: up to 1.21 times the font size and the text width in every verified project.
#: Saving an old project again can reset the layer scale to 1 yet leave the box
#: at the former scale, which enlarges both sides. Wide row spacing enlarges one.
OUTGROWN_BOX = 1.4


def _band_fill(record, first, second, inverted):
    """Origin chooses its brush by the second boundary's vertical position on the page."""
    if len(first) != len(second):
        raise OriginFormatError("Unaligned fill boundaries")
    above = any(b > a for a, b in zip(first, second) if a != "" and b != "")
    below = any(b < a for a, b in zip(first, second) if a != "" and b != "")
    if inverted:
        above, below = below, above
    offsets = tuple(
        offset
        for active, offset in ((above, FILL_ABOVE_CURVE), (below, FILL_BELOW_CURVE))
        if active
    ) or (FILL_BELOW_CURVE,)
    color = opju.color(record, offsets[0])
    if len(offsets) == 2 and opju.color(record, offsets[1]) != color:
        raise OriginFormatError("Crossing fill boundaries use two different native colours")
    return offsets, color


@dataclass(frozen=True)
class LegendBox:
    record: tuple[int, int]
    left: int
    right: int
    top: int
    bottom: int
    unit_pt: float
    page_width: int
    page_height: int
    top_fraction: float
    anchor_corner: str | None
    font_scaled: bool
    font_relative_keys: bool = False
    bottom_left_drag: bool = False
    previous_rect: tuple[float, ...] | None = None
    layer_rect: tuple[float, ...] | None = None
    #: The layer scale the saved box was measured at though Origin does not apply it.
    stale_scale: float | None = None
    #: The margin painted outside a row box, in em. ``fit_legend`` draws that far
    #: inside the saved top left corner, so the writer takes it off again.
    margin_em: float = 0.0
    #: The margin of a row box that applies only while the frame is painted.
    framed_em: float = 0.0
    #: A row box: its rows fill the saved rectangle, so the writer resizes it
    #: with the font. Reading it back is unaffected.
    rows_fill: bool = False
    #: The row pitch is read back from the box height, so the writer keeps what
    #: the saved box had beyond the drawn one. Text heights differ between
    #: plotting library versions.
    pitch_from_height: bool = False

    @property
    def page(self):
        return self.page_width, self.page_height

    def height_units(self, element):
        # The rectangle stores all authored rows, even while some collapse
        # with their plots. Keep the same reference box for size and drag.
        height = element.get("legend_full_size", element["bbox"][2:])[1] * self.page_height
        return round(height)


def _title_style(raw, record):
    size, start = opju.varint(raw, record[0] + 1)
    return opju.sparse(memoryview(raw)[start : start + size], 0, 103, minimum=6)


def _half_point(raw, record):
    try:
        style = _title_style(raw, record)
    except OriginFormatError:
        return False
    byte = origintext.HALF_POINT_BYTE
    return len(style) > byte and bool(style[byte] & origintext.HALF_POINT_MASK)


def _key_margins(raw, record):
    return _title_style(raw, record)[86:94] == _KEY_MARGINS


# Rectangular samples follow the legend font's line. The row heights were measured
# on Viewer exports, which fit a 1.33 em line (Segoe UI, inferred from the ratio);
# the sample itself is drawn for Arial (1.149 em).
_SAMPLE_INK = 1.149 / 1.33
# A font's whole line (Arial .905 up, .212 down) less the "lp" extent that the
# plot library makes a one-line row (.716, .207).
_ROW_LINE_PAD_EM = round(0.905 + 0.212 - 0.716 - 0.207, 3)
# Origin centres a row on the font's whole line (Arial .905 up, .212 down). The plot
# library centres it on the extent of "lp" (.716, .207): this far higher, in em.
# Names also start a little further from their keys than the fitted gap puts them.
# Values: names to the right, rows downwards, both in em.
_ROW_BOX_OFFSET = (0.08, ((0.905 - 0.212) - (0.716 - 0.207)) / 2)
# A row box pads its keys less across than down: Origin's samples are a tenth longer
# than the editable length, centred a little right, and rectangles as high as beside
# any other name. Values: shift in em, length factor, rectangle height in em.
_ROW_BOX_SAMPLE_BOX = (0.045, 1.1, 1.09 * _SAMPLE_INK)
_SECTOR_KEY_HEIGHT = 1.09
# 同层还有别的图型、且图例记录第 94 字节起的整数非零时，柱的色块按这个尺寸画：
# 长 2 × 0.88 = 1.76 em、高 0.78 em。两页 Origin 2027 导出带这个值的柱形图例
# （ColumnLine、2Ys_StackedCol）都是 1.76 em；该整数的单位没有解出。
_REDUCED_KEY_FIELD = slice(94, 98)
_SECTOR_BORDER_PAD = 0.025


def _radial_spacing(height, fontsize, rows):
    # The native box runs from the first swatch to the last, including padding.
    return (height / fontsize - 2 * _SECTOR_BORDER_PAD - rows * _SECTOR_KEY_HEIGHT) / (rows - 1)


def radial_height_units(font, spacing, rows, unit_pt):
    """The saved box of a radial legend: the swatches and gaps alone, in whole units."""
    height = 2 * _SECTOR_BORDER_PAD + rows * _SECTOR_KEY_HEIGHT + (rows - 1) * spacing
    return round(height * font / unit_pt)


def radial_legend_preview(boxes, fields, manifest, defaults, displayed):
    """The row spacing the box written for this size and spacing reads back as."""
    updates = []
    for gid, box in boxes.values():
        field = fields.get((gid, "labelspacing"))
        if not field or field[2] != "radial_legend_height":
            continue
        original = {p["prop"]: p["value"] for p in defaults if p["gid"] == gid}
        current = {p["prop"]: p["value"] for p in displayed if p["gid"] == gid}
        if all(current.get(key) == original.get(key) for key in ("fontsize", "labelspacing")):
            continue
        element = next(e for e in manifest["elements"] if e["gid"] == gid)
        font = next(f["value"] for f in element["editable"] if f["prop"] == "fontsize")
        units = radial_height_units(font, current["labelspacing"], field[1], box.unit_pt)
        spacing = _radial_spacing(units * box.unit_pt, font, field[1])
        if not 0 <= spacing <= 10:
            raise OriginFormatError("Invalid radial legend row spacing")
        if not math.isclose(spacing, current.get("labelspacing", -1), abs_tol=1e-12, rel_tol=0):
            updates.append(make_patch(gid, "labelspacing", spacing))
    return updates


_AXIS_TITLES = frozenset({"XB", "XT", "YL", "YR"})
# Origin 2027 picks the kernel width of a point density plot from the shape of the
# data and does not store it. Our estimate painted the points in other colours, so
# the page only offers its saved preview. Tests of its geometry turn this on.
POINT_DENSITY_COLOURS = False


class _SectorNotes:
    """Keep a sector caption and its editable record spans in the same layer."""

    def __init__(self, read_texts, *, pie):
        self.locations, self.anchors, self.families, self.rotations = {}, {}, {}, {}
        self.colors = {} if pie else None
        self.texts = read_texts(
            self.locations,
            {},
            text_anchors=self.anchors,
            font_families=self.families,
            rotations=self.rotations,
            sector_labels=pie,
            color_fields=self.colors,
        )

    def unresolved(self, resolved):
        return self.texts.keys() - _AXIS_TITLES - resolved


def _sector_legend(raw, notes, series, columns, *, unit, page, frame_rect, scale, fields, layout):
    if "Legend" not in notes.texts:
        return None
    text, box, size, border, _ = notes.texts["Legend"]
    location = notes.locations["Legend"]
    anchor = notes.anchors.get("Legend")
    font = notes.families.get("Legend")
    hidden = opju.sparse(raw, location[1][0], 41)[40] & 16
    if notes.rotations.get("Legend"):
        if not hidden:
            raise OriginFormatError("Unsupported rotated Origin legend", code="origin_key_rotation")
        return None  # Offering it for re-display would draw it upright.
    if not anchor or anchor[0] not in (0, 2, 8) or border != 128 or font is None or size <= 0:
        return None
    word, header = location
    brush = _title_style(raw, word)
    if len(brush) < 46:
        return None
    categories = (
        list(dict.fromkeys(columns[series["radial_bars"]["group_column"]]))
        if "radial_bars" in series
        else [path[0] for path, _ in next(chartsectors.partition_rows(series, columns))]
    )
    items = originpie.legend_entries(text, series["id"], categories, word, fields)
    if not items:
        return None
    corner, (fx, fy), _ = anchor
    w, h = page
    x, y, width, height = frame_rect
    left, top = x + width * fx, y + height * fy
    box_w, box_h = (box[2] - box[0]) * unit, (box[3] - box[1]) * unit
    placement = {0: "upper left", 2: "upper right", 8: "lower left"}[corner]
    rect = [left - (box_w if corner == 2 else 0), top - (box_h if corner == 8 else 0), box_w, box_h]
    legend = dict(
        id="main",
        node="legend",
        rect=rect,
        entries=items,
        anchor=placement,
        handle_height=(_SECTOR_KEY_HEIGHT - 0.35 * 0.7) / 0.65,
        label_metrics="typographic",
        sample_ink=_SAMPLE_INK,
    )
    style = dict(
        fontsize=size * scale,
        handlelength=2.21,
        handletextpad=0.278,
        borderpad=_SECTOR_BORDER_PAD,
        labelspacing=0.13,
        frameon=True,
        frame_rounded=False,
        frame_linewidth=opju.uint16(brush, 40) / 500,
        framealpha=1.0,
        facecolor=opju.optional_color(brush, 26),
        edgecolor=opju.optional_color(brush, 42),
    )
    gid = "axes_0.legend"
    if "radial_bars" in series and len(items) > 1:
        spacing = _radial_spacing(box_h, style["fontsize"], len(items))
        if not 0 <= spacing <= 10:
            return None
        style["labelspacing"] = spacing
        if fields is not None:
            fields[gid, "labelspacing"] = header, len(items), "radial_legend_height"
    if corner == 8:
        style["loc_frac"] = [left / w, top / h]
    patches = [make_patch(gid, k, v) for k, v in style.items()]
    if hidden:
        patches.append(make_patch(gid, "visible", False))
    for item in items:
        text_gid = f"{gid}.texts_{item['index']}"
        patches.append(make_patch(text_gid, "fontfamily", font or origintext.INHERITED_FAMILY))
        if fields is not None:
            fields[text_gid, "fontfamily"] = word, 0, "legend_family"
    if fields is not None:
        fields[gid, "visible"] = header, 40, "object_visible"
        fields[gid, "loc_frac"] = header, (w / width, h / height, corner, word), "legend_anchor"
        fields[gid, "fontsize"] = word, scale, "scaled_text_size"
        fields[gid, "frame_linewidth"] = word, 40, "legend_pen_width"
        for prop, at in (("facecolor", 26), ("edgecolor", 42)):
            fields[gid, prop] = word, at, "legend_paint"
    if layout is not None:
        layout["legend"] = LegendBox(
            header,
            box[0],
            box[2],
            box[1],
            box[3],
            unit,
            round(w / unit),
            round(h / unit),
            rect[1] / h,
            placement,
            False,
            True,
            True,
            None,
            tuple(frame_rect),
        )
    return legend, patches


def _automatic_title(raw, style, span):
    header = opju.sparse(memoryview(raw)[slice(*span)], 0, 41)
    return style[102:103] == b"\x80" and header[40] & ~16 == 34 and not any(header[11:19])


def _title_offsets(
    raw, style, span, box, unit, *, right=False, exchanged=False, bottom=False, ordinal=False
):
    header = opju.sparse(memoryview(raw)[slice(*span)], 0, 114, minimum=41)
    if (
        len(header) < 114
        or header[40] & ~16 not in (2, 34)
        or (
            not exchanged
            # 0x01 与 0x40 两位不决定标题挂在哪条轴上；0x20 才区分左右。
            and header[113] & ~0x41 != (40 if right else 8)
            and not (ordinal and header[113] == 41)
        )
        # 15、16 两个字节是计数旁的百分步（见 _title_offset_pt），下方标题不因它们放弃。
        or (bottom and any(header[11:15]))
        or style[102:103] != b"\x80"
    ):
        return None
    return _title_offset_units(raw, header, box, unit)


def _title_offset_pt(raw, span, steps, counts, full_steps):
    """The stored offset in points: the counts, plus a full step kept beside them.

    Bytes 15 and 16 hold hundredths of a step per axis. A whole offset can be
    stored as the count next to it and 99 or 100 hundredths, which is what Origin
    2027 does when it saves a project again. Other values do not move the page:
    Arial exports of RngLabelsHisto and 2Ys_StackedCol (-98, 97) sit at the
    counts. Panels imported before these bytes were read hold the counts alone.
    """
    header = opju.sparse(memoryview(raw)[slice(*span)], 0, 17)
    parts = [int.from_bytes(header[i : i + 1], "little", signed=True) for i in (15, 16)]
    return [
        step * (count + (part / 100 if full_steps and abs(part) in (99, 100) else 0))
        for step, count, part in zip(steps, counts, parts, strict=True)
    ]


def _title_share(value):
    """Whether a stored horizontal share can place a title on its layer."""
    return math.isfinite(value) and abs(value) <= 1


def _title_offset_units(raw, header, box, unit):
    # The cached rectangle supplies the units, not the position of the title.
    steps = ((box[2] - box[0]) * unit / 20, (box[3] - box[1]) * unit / 20)
    if min(steps) <= 0:
        return None
    return steps, opju.title_counts(header, opju.title_offset_slots(raw))


def _opposite_title_on_primary_edge(name, box, layer_box):
    # Native X/Y directions can put the object named YR to the left of the
    # layer, or XT below it. The project's page rectangles resolve the side.
    if layer_box is None:
        return False
    left, top, right, bottom = layer_box
    if name == "YR":
        return box[2] <= left and box[1] < bottom and top < box[3]
    return name == "XT" and box[1] >= bottom and box[0] < right and left < box[2]


def _texts(
    b,
    start,
    end,
    locations,
    tick_strings,
    *,
    tick_columns=None,
    divisors=None,
    text_anchors=None,
    color_fields=None,
    font_families=None,
    rotations=None,
    diagnostics=None,
    legacy_text=False,
    layer_box=None,
    x_spans=None,
    retain_right_title=False,
    sector_labels=False,
    prefixes=opju.framed_prefixes,
    half_points=True,
):
    result = {}
    for hdr, header_start, length in prefixes(b, start, end, 105):
        if length >= end or b[length] != 0:
            continue
        raw_name = bytes(hdr[70:]).split(b"\0", 1)[0]
        if x_spans is not None and hdr[:3] == b"\0\0\x31" and raw_name:
            x_spans.append(originregions.layer_span(b, header_start, length, end))
            continue
        if hdr[:3] == b"\0\0\x06":
            factor = divisors is not None and raw_name in (b"OB", b"OL", b"OT", b"OR")
            column = tick_columns is not None and raw_name in (b"_XBUserTicks", b"_YLUserTicks")
            if not (factor or column or raw_name in (b"XBL", b"YLL")):
                continue
            text, padding, finish = opju.indexed_text_frame(b, length + 1, end, fixed_buffer=factor)
            if len(text) + len(padding) != struct.unpack_from("<I", hdr, 35)[0]:
                raise OriginFormatError("Indexed tick string capacity differs from its header")
            if factor:
                if raw_name in divisors:
                    raise OriginFormatError("Ambiguous tick divisor")
                divisors[raw_name] = (text, (length + 1, finish), padding)
            else:
                axis = "x" if raw_name in (b"XBL", b"_XBUserTicks") else "y"
                target = tick_columns if column else tick_strings
                if axis in target:
                    raise OriginFormatError("Ambiguous indexed tick strings")
                value = text.decode("utf-8")
                target[axis] = (
                    value if column else (value, (length + 1, finish), (header_start, length))
                )
            continue
        if b[length + 1 : length + 2] != b"\x80" or not raw_name or hdr[:3] != bytes(3):
            continue
        name = raw_name.decode("utf-8", errors="replace")
        if (
            name in ("XT", "YR")
            and hdr[40] & 16
            and not (retain_right_title and name == "YR")
            and not _opposite_title_on_primary_edge(
                name, struct.unpack_from("<4h", hdr, 3), layer_box
            )
        ):
            continue
        count, body = opju.varint(b, length + 2)
        style_end = body + count
        if style_end >= end:
            raise OriginFormatError("Incomplete graph object")
        packet = memoryview(b)[body:style_end]
        known = name in ("XB", "YL", "XT", "YR", "Legend") or originlegend.NOTE.fullmatch(name)
        if sector_labels and re.fullmatch(r"PIE_(?:[1-9][0-9]*_)?[1-9][0-9]*", name):
            known = True
        # The marker belongs to the expanded style. An equivalent literal
        # run after a text or rotation edit can place it far from the packet end.
        if not known:
            # The default margins mark a text object; a boxed one may have others.
            head = opju.sparse(packet, 0, 103, minimum=0)
            boxed = origintextbox.read(head, 0)[0].get("bbox_visible")
            if head[86:93] != b"|\0|\0|\0|" and not boxed:
                continue
        size, pos = opju.varint(b, style_end)
        if not size or size >= end - pos or b[pos + size - 1 : pos + size + 1] != b"\0\n":
            if known:
                raise OriginFormatError("Malformed graph text length")
            continue
        text = b[pos : pos + size - 1].decode("utf-8")
        if "\0" in text:
            raise OriginFormatError("Unsupported graph text encoding")
        if name in result:
            raise OriginFormatError("Ambiguous graph text object")
        locations[name] = ((length + 1, pos + size), (header_start, length))
        attachment = hdr[40] & ~16
        legend = attachment == 32 and (
            name == "Legend"
            or (
                text.startswith(r"\l(")
                and (sample := originlegend.ITEM.match(text))
                and "." in sample[1]
            )
        )
        note = name not in ("XB", "YL", "XT", "YR", "Legend") and (attachment & ~32) in (0, 1, 2)
        layer_title = name == "_TITLE" and attachment == 96
        if text_anchors is not None and (legend or note or layer_title):
            style = opju.sparse(packet, 0, 103, minimum=5)
            corner = style[102:103]
            if (
                (note and corner == b"\x00")
                or (legend and corner in (b"\x00", b"\x02", b"\x08", b"\x80"))
                or (layer_title and corner == b"\x0e")
            ):
                point = struct.unpack_from("<dd", hdr, 19)
                if not all(map(math.isfinite, point)):
                    raise OriginFormatError("Invalid Origin text object anchor")
                text_anchors[name] = (style[102], point, attachment & 3)
        # New text headers retain a legacy palette approximation at 51. Viewer
        # draws the independent four-byte colour at 107, including explicit black.
        header = opju.sparse(memoryview(b)[header_start:length], 0, 111, minimum=105)
        color_at = 107 if len(header) >= 111 else 51
        if color_fields is not None:
            color_fields[name] = color_at
        color = None
        if name != "Legend":
            try:
                color = opju.color(header, 51 if legacy_text else color_at)
            except OriginFormatError:
                # A whole-label colour escape can still own the displayed colour.
                # Automatic ink follows the label; any other unread colour may not.
                if (
                    header[color_at : color_at + 4] != opju.AUTO_COLOR
                    and not hdr[40] & 16
                    and "color" not in origintext.parse(text).style
                ):
                    opju.note_unread("text_appearance")
        font = opju.sparse(packet, 0, 8, minimum=6)
        if rotations is not None:
            rotations[name] = struct.unpack_from("<h", font, 2)[0] / 10 % 360
        if font_families is not None:
            family = origintext.native_family(font)
            if family is not None:
                font_families[name] = family
            elif diagnostics is not None and not hdr[40] & 16:
                diagnostics.append("text_appearance")
        size = struct.unpack_from("<h", font, 4)[0]
        # The record stores whole points; a flag in the style blob adds the half.
        # The legend reads the same flag together with its own layout rules.
        if half_points and name != "Legend" and size > 0 and _half_point(b, locations[name][0]):
            size += 0.5
        result[name] = (
            text,
            struct.unpack_from("<4h", hdr, 3),
            size,
            hdr[41],
            color,
        )
    return result


def _column_caption(option, values):
    short, long_name, units, comment = values
    name = long_name or short
    first_line = comment.splitlines()[0] if comment else ""
    if option in ("LS", "C"):
        return short
    if option in ("LG", "U", "LN"):
        base = (first_line or name) if option == "LN" else name
        return f"{base} ({units})" if units else base
    return {"LA": name, "LL": long_name, "LM": first_line or name, "LC": comment, "LU": units}[
        option
    ]


def _parameter_caption(option, parameters, key):
    if parameters is None or key is None:
        raise OriginFormatError("Unresolved worksheet parameter rows")
    rows = parameters(key)
    index = int(option[2:] or "1") - 1
    return rows[index] if index < len(rows) else ""


def _custom_caption(template, values, *, parameters=None, key=None):
    if template is None or any(code in template for code in ("\\", "%(", "$(")):
        raise OriginFormatError("Unsupported custom Origin legend formula")
    parts = []
    pos = expanded = 0
    for match in re.finditer(r"@[a-zA-Z0-9_]*", template):
        option = match[0][1:].upper()
        if re.fullmatch(r"LP(?:[1-9][0-9]{0,4})?", option):
            value = _parameter_caption(option, parameters, key)
        elif option in {"LS", "C", "LA", "LL", "LC", "LM", "LN", "LU", "LG", "U"}:
            value = _column_caption(option, values)
        else:
            raise OriginFormatError("Unknown custom Origin label row")
        expanded += match.start() - pos + len(value)
        if expanded + len(template) - match.end() > 8192:
            raise OriginFormatError("Expanded custom Origin legend exceeds the text budget")
        parts.extend((template[pos : match.start()], value))
        pos = match.end()
    return "".join(parts) + template[pos:]


def _dataset_caption(option, header, values, curve):
    if option == "W":
        return header.book
    if not header.sheet:
        raise OriginFormatError("Unresolved worksheet for a caption")
    if option == "WS":
        return header.sheet
    short, long_name, _, _ = values
    if '"' in long_name or any(char in header.sheet for char in "[]!"):
        raise OriginFormatError("Unsupported quoted Origin range")
    column = f'"{long_name}"' if long_name else short
    first, last = curve[3:]
    rows = f"[{first + 1}:{last}]" if last else ""
    if first and not last:
        raise OriginFormatError("Unresolved open-ended Origin range")
    return f"[{header.book}]{header.sheet}!Col({column}){rows}"


def _automatic_title_option(header):
    from_comment = bool(header[135] & 64 and header[136] & 1 and not header[56] & 8)
    if header[135] & 128:
        return "LN" if from_comment else "LG"
    return "LM" if from_comment else "LA"


def _automatic_legend_option(page_header):
    prefer_comment = bool(page_header[135] & 64)
    alternate = bool(page_header[136] & 1)
    extended = bool(page_header[56] & 8)
    if extended:
        if prefer_comment and not alternate:
            option = "R"
        elif alternate and not prefer_comment:
            option = "custom"
        else:
            raise OriginFormatError("Unresolved parameter legend")
    elif alternate:
        option = "LA" if prefer_comment else "LS"
    else:
        option = "LM" if prefer_comment else "LG"
    return option


def _legend_comment_columns(header, curves, series, data, slices, labels, metadata):
    """Locate physical Y headers for the page's comment-first legend mode."""
    try:
        if _automatic_legend_option(header) != "LM":
            return {}
    except OriginFormatError:
        return {}
    owners = {}
    by_plot = {s["id"]: s for s in series if s["kind"] in ("line", "scatter")}
    for index, (_, _, column, _, _) in enumerate(curves, 1):
        sr = by_plot.get(f"plot{index}")
        if not sr or column not in data or slices.get(sr["y"], {}).get("column", sr["y"]) != column:
            continue
        try:
            _, (short, _, _, comment) = labels(column)
        except (OriginFormatError, UnicodeDecodeError):
            continue
        owners[index] = (column, short)
        if comment:
            metadata.setdefault(column, {})["comment"] = comment
    for alias, view in slices.items():
        if alias in data and (comment := metadata.get(view["column"], {}).get("comment")):
            metadata.setdefault(alias, {})["comment"] = comment
    return owners


def _caption_value(option, key, header, values, curve, custom_format, parameters):
    if option == "custom":
        return _custom_caption(custom_format, values, parameters=parameters, key=key)
    option = option.upper()
    if option.startswith("LP"):
        return _parameter_caption(option, parameters, key)
    if option in ("R", "W", "WS"):
        return _dataset_caption(option, header, values, curve)
    return _column_caption(option, values)


def _worksheet_label(column, short, option):
    """Preserve the format separately from the physical worksheet owner."""
    return dict(
        column=column,
        fallback=short,
        include_unit=option in ("LG", "LN"),
        prefer_comment=option in ("LM", "LN"),
    )


# DataPlot header byte 38: bit 0x40 shows the plot, the rest names its place in
# its group.
HIDDEN_PLOT_BYTES = frozenset({0x11, 0x20, 0x21, 0x30, 0x31})
SHOWN_PLOT_BYTES = frozenset(value | 0x40 for value in HIDDEN_PLOT_BYTES)


def _ordinary_caption_plots(curves):
    return bool(curves) and all(curve[0][76] in (200, 201, 202, 203, 207, 231) for curve in curves)


_WHOLE_RUN = re.compile(r"\\(?:[biu+-]|c\d+|p\d+|color\([^()]*\)|f:[^()]*)\((.*)\)\Z", re.S)


def _unwrapped(text):
    """A text's formula without the runs that wrap the whole of it, drawn or not."""
    try:
        return origintext.parse(text).text
    except OriginFormatError:
        while match := _WHOLE_RUN.match(text):
            text = match[1]
        return text


def _caption(
    text,
    curves,
    labels,
    page_header,
    custom_format,
    diagnostics,
    *,
    matrix_y=None,
    worksheet_cell=None,
    parameters=None,
    automatic_y_plot=None,
    automatic_x_column=None,
    column_ids=None,
    caption_layer=1,
    caption_plots=None,
    worksheet_link=None,
    first_plot_title=False,
    projected_title=False,
    concealed=(),
    named=None,
):
    """Resolve native references against their own plot, independently of the legend swatch."""
    if "%(" not in text:
        return text
    parts = []
    pos = expanded = 0
    assumed_index = False
    try:
        while (start := text.find("%(", pos)) >= 0:
            match = _COLUMN_REF.match(text, start)
            if not match or (start and text[start - 1] == "%"):
                raise OriginFormatError("Unsupported Origin column reference")
            layer, index, axis, option, column, row = match.groups()
            plots = curves
            if layer and int(layer) != caption_layer:
                if caption_plots is None or index == "?":
                    raise OriginFormatError("Unresolved caption layer")
                plots = caption_plots(int(layer))
            axis = axis.upper()
            if index == "?" and not axis:
                raise OriginFormatError("Missing dimension for an automatic title")
            plot = 1 if index == "?" else int(index)
            named_ordinate = index == "?" and axis == "Y" and automatic_y_plot is not None
            tick_abscissa = index == "?" and axis == "X" and automatic_x_column is not None
            if named_ordinate:
                plot = automatic_y_plot
            # Origin names the first shown plot. A title that follows no worksheet
            # link stays on the hidden one, as the copy is read back; say so.
            fixed = worksheet_link is None or match.span() != (0, len(text))
            if index == "?" and fixed and plot in concealed:
                diagnostics.append("caption_defaults")
            if index == "?" and fixed and named is not None and len(plots) > 1:
                named.add(plot)
            dimension = 1 if axis == "X" else 2
            key = None
            if matrix_y is not None and index == "?" and option is None:
                # The supported virtual matrix takes X from the Long Name row
                # and Y from a physical worksheet column selected by its range.
                header = None
                values = ("Long Name", "", "", "") if axis == "X" else labels(matrix_y)[1]
            elif tick_abscissa:
                key = automatic_x_column
                header, values = labels(key)
            else:
                if plot > len(plots):
                    raise OriginFormatError("Unresolved Origin caption plot")
                curve = plots[plot - 1]
                key = curve[dimension]
                if axis and column_ids is not None and curve[0][76] == 243:
                    key = column_ids.get(opju.uint16(curve[0], 77)) if axis == "X" else curve[1]
                if key is None:
                    raise OriginFormatError("Unresolved Origin caption dataset")
                header, values = labels(key)
            if column is not None:
                if index == "?" or axis or worksheet_cell is None:
                    raise OriginFormatError("Unresolved worksheet label row")
                values = worksheet_cell(header, column)
                option = {"L": "LL", "U": "LU", "C": "LC"}[row.upper()]
            if option is None:
                if len(page_header) < 137:
                    raise OriginFormatError("Missing Origin caption settings")
                option = (
                    _automatic_title_option(page_header)
                    if index == "?" or (projected_title and axis)
                    else _automatic_legend_option(page_header)
                )
            selected = plots[plot - 1] if key is not None else None
            value = _caption_value(option, key, header, values, selected, custom_format, parameters)
            # For ordinary XY plots and columns, automatic titles use the
            # first plotted column, even when the other plots have different headers.
            linkable = (
                worksheet_link is not None
                and match.span() == (0, len(text))
                and not layer
                and column is None
                and key is not None
                and (
                    option.upper() in {"LA", "LG"}
                    or (index != "?" and option.upper() == "LM")
                    or (projected_title and option.upper() in {"LN", "LM"})
                )
                and (
                    index != "?"
                    or named_ordinate
                    or tick_abscissa
                    or first_plot_title
                    or _ordinary_caption_plots(plots)
                )
            )
            if linkable:
                worksheet_link.update(_worksheet_label(key, values[0], option.upper()))
            # Without an explicit owner, only a difference in the requested
            # label row (including its units or range) can change this title.
            if (
                index == "?"
                and key is not None
                and not (linkable or named_ordinate or tick_abscissa or assumed_index)
            ):
                for candidate in plots[1:]:
                    other = candidate[dimension]
                    if other == key and (option.upper() != "R" or candidate[3:] == selected[3:]):
                        continue
                    try:
                        if other is not None and value == _caption_value(
                            option, other, *labels(other), candidate, custom_format, parameters
                        ):
                            continue
                    except (OriginFormatError, UnicodeDecodeError):
                        pass  # An uncertain alternative does not invalidate the first plot's text.
                    assumed_index = True
                    break
            if "\\" in value:
                raise OriginFormatError("Unresolved formatted Origin column label")
            expanded += start - pos + len(value)
            if expanded + len(text) - match.end() > 8192:
                raise OriginFormatError("Expanded Origin caption exceeds the text budget")
            parts.extend((text[pos:start], value))
            pos = match.end()
    except (OriginFormatError, UnicodeDecodeError):
        diagnostics.append("unresolved_caption")
        return text
    if assumed_index:
        diagnostics.append("caption_defaults")
    return "".join(parts) + text[pos:]


def _automatic_y_stack(layer):
    return len(layer) >= 325 and layer[309:317] == struct.pack("<d", opju.MISSING_DOUBLE)


def _stack_lines(layer, curves, series, data, labels, *, axis=None, layout=None, locations=()):
    """Identify the grouping from worksheet labels and the saved plot displacements."""
    offsets = [opju.plot_y_offset(record) for record, *_ in curves]

    def use_saved_offsets():
        for item, dy in zip(series, offsets, strict=True):
            if dy:
                item["y_offset"] = dy
        return True

    mode = layer[251:252]
    automatic = _automatic_y_stack(layer)
    per_plot = mode == b"\x42" and automatic
    if mode != b"\x22" and not per_plot:
        if not any(offsets):
            return False
        if (
            mode not in (b"\x02", b"\x42")
            or len(layer) < 325
            or layer[98] != 1
            or layer[104] & 64
            or any(layer[309:317])
            or len(series) != len(curves)
            or any(s["kind"] != "line" for s in series)
            or any(
                r[76] != 200 or r[28] or struct.unpack_from("<d", r, opju.PLOT_Y_SCALE)[0] != 1
                for r, *_ in curves
            )
            or not all(map(math.isfinite, offsets))
        ):
            raise OriginFormatError("Unresolved Origin plot displacement")
        # Fixed displacements are in axis units. Never add them to the source
        # column: the native record still owns the translation after a data edit.
        return use_saved_offsets()
    if len(layer) < 325 or len(series) != len(curves) or any(s["kind"] != "line" for s in series):
        raise OriginFormatError("Unsupported stacked layer")
    if not per_plot and len(curves) > 1 and not any(offsets):
        raise OriginFormatError("Unresolved grouped stack with no saved displacements")
    gap = struct.unpack_from("<d", layer, 317)[0]
    if not math.isfinite(gap) or gap < 0:
        raise OriginFormatError("Invalid automatic stack gap")
    groupings = [range(len(curves))]
    if not per_plot:
        headers = [labels(curve[2])[1] for curve in curves]
        groupings.extend(zip(*headers, strict=True))
    if not all(map(math.isfinite, offsets)) or offsets[0] != 0:
        raise OriginFormatError("Invalid saved spectrum displacements")
    cached_groups = chartstacks.group_starts(offsets)
    for groups in groupings:
        starts = chartstacks.group_starts(groups)
        spec = {"group_starts": starts, "gap_fraction": gap}
        # Viewer redraws automatic displacements from the worksheet even when
        # its cached heights are stale. In subgroup mode the cache confirms
        # which worksheet label row partitions the curves.
        if axis is not None and automatic:
            if not per_plot and starts != cached_groups:
                continue
            axis["y_stack"] = spec
            if layout is not None:
                layout["y_stack"] = (spec, series, locations, axis["xlim"], data)
            return True
        levels = chartstacks.levels([(min(data[s["y"]]), max(data[s["y"]])) for s in series], spec)
        if all(
            math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-10)
            for a, b in zip(offsets, levels, strict=True)
        ):
            return use_saved_offsets()
    raise OriginFormatError("Saved stacked positions differ from the worksheet groups and gap")


def _end_column(raw, source):
    column, (short, long, _, _) = source
    frame, payload = opju.worksheet_label_packet(raw, column)
    return long or short, (frame, payload[len(long.encode()) :], "column_long_name")


def _band_end_labels(raw, leader, curves, locations, bands, lines, labels, axis, remember):
    """A dependent XYY group has a single label pen but separate column names and switches."""
    head = curves[0][0]
    expression = originplotlabel.parse_end_expression(leader)
    size = opju.uint16(head, 122)
    if (
        expression.text != "%(n)"
        or expression.x_at_right
        or head[6] & 48 != 32
        or any(c[0][6] & 48 != 16 for c in curves[1:])
        or not 0 < size <= 512
        or any(head[118:122])
        or any(head[124:126])
        or head[130] != 1
        or head[131] & ~40
        or head[132:134] != b"\x03\0"
    ):
        raise OriginFormatError("Unresolved floor band labels")
    dx, dy = struct.unpack_from("<hh", head, 126)
    # Automatic ink: each name takes the colour of its own curve.
    auto = head[134:138] == opju.AUTO_COLOR
    if auto and len(lines) != len(curves):
        raise OriginFormatError("Unresolved floor band labels")
    group = dict(
        items=[],
        fontsize=size,
        offset_em=[dx / 100, dy / 100],
        color="auto" if auto else opju.color(head, 134),
        bold=bool(head[131] & 8),
        white_out=bool(head[131] & 32),
    )
    names = [_end_column(raw, labels(curve[2])) for curve in curves]
    for i, (band, curve, span, (text, target)) in enumerate(
        zip(bands, curves, locations, names, strict=True), len(axis.get("spatial_titles", ()))
    ):
        item = dict(series_end=band["id"], text=text, visible=bool(curve[0][372] & 16))
        if auto:
            item["ink_series"] = lines[i - len(axis.get("spatial_titles", ()))]["id"]
        group["items"].append(item)
        gid = f"axes_0.texts_{i}"
        remember(gid, "text", *target)
        remember(gid, "visible", span, 372, "label_visible")
        remember(gid, "color", locations[0], 134, "shared_color")
        remember(gid, "fontsize", locations[0], 122, "shared_label_size")
        remember(gid, "weight", locations[0], 131, "shared_label_weight")
        remember(gid, "bbox_visible", locations[0], 131, "shared_label_backing")
    axis["band_end_labels"] = group


def _end_labels(
    raw,
    stop,
    curves,
    locations,
    series,
    labels,
    header,
    custom_format,
    *,
    follow_ink=False,
    shared_expression=False,
    stack_leader=None,
    single_page=False,
):
    """Resolve the group style and the worksheet caption for each displayed member."""
    group = curves[0][0]
    if len(curves) > 1 and (group[6] & 48 != 32 or any(c[0][6] & 48 != 16 for c in curves[1:])):
        raise OriginFormatError("Unresolved native label style group")
    size = opju.uint16(group, 122)
    dx, dy = struct.unpack_from("<hh", group, 126)
    if (
        not 0 < size <= 512
        or any(group[118:122])
        or any(group[124:126])
        or group[130] != 1
        or group[131] not in (0, 8)
        or group[132:134] not in (b"\0\0", b"\x03\0")
    ):
        raise OriginFormatError("Unsupported DataPlot label alignment or rotation")
    color = None if group[134:138] == opju.AUTO_COLOR else opju.color(group, 134)
    found = []
    controller = (
        originplotlabel.parse_end_expression(stack_leader)
        if shared_expression and stack_leader is not None
        else None
    )
    for i, (curve, span, sr) in enumerate(zip(curves, locations, series, strict=True), 1):
        record = curve[0]
        expression = controller or originplotlabel.end_expression(raw, span[1], stop)
        if shared_expression:
            controller = expression
        text = expression.text
        target = None
        if text == "%(n)" and shared_expression:
            text, target = _end_column(raw, labels(curve[2]))
        elif text == "%(?)":
            errors = []
            text = _caption("%(1)", [curve], labels, header, custom_format, errors)
            if errors:
                raise OriginFormatError("Unknown DataPlot worksheet caption")
            # In a dependent group the single expression resolves separately
            # against each Y column. Replacing it would rename every member.
            uses_comment = header[135] & 64 and not (header[136] & 1 or header[56] & 8)
            if shared_expression and single_page and uses_comment:
                column, (_, _, _, comment) = labels(curve[2])
                if comment and comment.splitlines()[0] == text:
                    frame, payload = opju.worksheet_label_packet(raw, column)
                    first, units, rest = payload.split(b"\r\n", 2)
                    prefix = b"\r\n".join((first, units, b""))
                    target = (frame, (prefix, rest[len(text.encode()) :]), "column_caption")
        elif any(token in text for token in ("%", "\\", "$", "\n", "\r")):
            raise OriginFormatError("Unknown DataPlot label expression")
        height_em = expression.line_height_em
        item = dict(
            id=f"end{i}",
            node=f"end{i}",
            text=text,
            series_end=sr["id"],
            x=dx * size * height_em / 100,
            y=dy * size * height_em / 100 - 0.345 * size,
            fontsize=size,
            color=color
            or sr["style"].get("markerfacecolor")
            or ("auto" if follow_ink else sr["style"]["color"]),
        )
        if expression.x_at_right:
            item["end_at_right"] = True
        if target is None and (not shared_expression or expression.text != "%(?)"):
            target = (expression.span, (expression, text), "end_label")
        found.append((item, target, span, bool(record[372] & 16)))
    return found


def _axis_format(
    b,
    start,
    end,
    remember,
    gridlines,
    grid_frames,
    cell_axes,
    axis_frames,
    diagnostics,
    *,
    exchange=False,
    right_y=False,
    mirrored=None,
    far_label_axes=(),
    panel_x=False,
    polar=False,
    stored_frames=None,
    layer_scale=1,
    text_scale=1,
    label_shifts=None,
):
    blocks = opju.axis_format_frames(b, start, end, stored_frames)
    if not blocks:
        return {}
    if exchange:
        blocks = blocks[6:] + blocks[:6]
    axis_frames.extend(blocks)
    result = {}
    for axis, i in (("x", 0), ("y", 6)):
        group = blocks[i : i + 6]
        for (frame, payload, stop), level in zip(group[:2], ("minor", "major"), strict=True):
            record = memoryview(b)[payload:stop]
            pen = originaxisstyle.grid_pen(record, layer_scale)
            if not pen:
                continue
            key = axis + "_" + level
            gridlines[key] = pen
            grid_frames[key] = (frame, payload, stop)
        label_record = group[2][1:]
        length_record = group[3][1:]
        label, near, far_label, far = (
            opju.sparse(memoryview(b)[p:z], 0, 366, minimum=80) for _, p, z in group[2:]
        )
        gid = "axes_0." + axis + "ticks"
        far_record = group[4][1:]
        if panel_x and axis == "x":
            # The opposite label cell belongs to the group strip. Its own
            # typography and visibility are read separately by panel_header.
            far_label[38] &= ~64
        both = (
            mirrored is not None
            and cell_axes is None
            and label[38] & far_label[38] & 64
            and label[17:25] == far_label[17:25]
            and originaxisstyle.tick_face(label) == originaxisstyle.tick_face(far_label)
            and label[35:39] == far_label[35:39]
            and (label[37] & 15) == 0
            and len(label) >= 366
            and label[362:366] == far_label[362:366]
        )
        if both:
            mirrored.add(axis)
        label_sides = (bool(label[38] & 64), bool(far_label[38] & 64))
        if far_label[38] & 128 and not any(label_sides):
            # Origin 只给这一层开右侧（顶部）刻度文字时存成 0x80；还画不出来，先说明。
            diagnostics.append("axis_format")
        if any(row[38] & 64 and row[37] & 15 == 3 for row in (label, far_label)):
            # Positions and worksheet data are native day numbers. A date
            # label also needs the project's calendar epoch and tick schedule.
            diagnostics.append("calendar_ticks_" + axis)
        length_style = near
        # 本侧不画文字、对侧画时（如纵轴反向的矩阵图，底部那排由 layer.x2 控制），
        # 这排标签的字号、颜色、字形、旋转都记在对侧那条记录里。
        far_drawn = label_sides == (False, True)
        if (
            (
                (cell_axes and axis in cell_axes.get("tick_sources", {}))
                or polar
                and axis == "x"
                or right_y
                and axis == "y"
            )
            and far_drawn
            or axis in far_label_axes
            and not label_sides[0]
        ):
            # A reversed matrix can draw the far label record on its bottom
            # edge. Font, rotation and mark length belong to that edge.
            label, label_record = far_label, far_record
            length_style, length_record = far, group[5][1:]
        elif far_drawn:
            label, label_record = far_label, far_record

        def label_field(prop, offset, encoding):
            if polar and prop in ("rotation", "length", "visible"):
                return
            if both:
                remember(gid, prop, label_record, (far_record, offset, encoding), "paired_tick")
            else:
                remember(gid, prop, label_record, offset, encoding)

        # 第 55、56 字节是刻度文字的水平、垂直偏移（有符号，右、上为正），
        # 每格为字号的 5%（Origin 里的百分数除以 5）。
        shift = struct.unpack_from("<2b", label, 55)
        if label_shifts is not None and any(shift):
            label_shifts[axis] = [step / 20 for step in shift]
        label_field("rotation", 19, "angle")
        scale = cell_axes.get("layer_scale", 1) if cell_axes else layer_scale
        label_field("fontsize", *originaxisstyle.point_field(21, text_scale, "integer_points"))
        if both or not far_label[38] & 64 or label_record == far_record:
            for prop in originaxisstyle.TICK_FACE:
                label_field(prop, originaxisstyle.TICK_FACE_OFFSET, "tick_" + prop)
        remember(
            gid, "length", length_record, *originaxisstyle.point_field(74, scale, "tenth_points")
        )
        if cell_axes is None:
            if not far_label[38] & 64 or label_record == far_record:
                remember(gid, "visible", label_record, 38, "tick_labels")
        else:
            origingroupmatrix.read_frame_axis(b, group, axis, cell_axes, remember)
        ink = None
        family = origintext.native_family(label, 17)
        # 样式只绑到实际画出这排标签的那条记录；两侧都画又对不上时不绑，列入未写入。
        drawn = both or not far_label[38] & 64 or label_record == far_record
        if family is not None and drawn:
            label_field("fontfamily", 17, "tick_family")
        if len(label) >= 366 and drawn:
            try:
                # The renderer uses the full native pen here. The earlier
                # duplicate colour and legacy palette index can both be stale.
                ink = opju.color(label, 362)
                label_field("color", 362, "text_color")
            except OriginFormatError:
                if label[362:366] != opju.AUTO_COLOR and any(label_sides):
                    opju.note_unread("text_appearance")
        result[axis] = (
            opju.uint16(label, 21),
            bool(near[38]),
            bool(far[38]),
            opju.uint16(near, 21) / 500,
            opju.uint16(length_style, 74) / 10,
            originaxisstyle.tick_rotation(label),
            label_sides,
            (ink, family, originaxisstyle.tick_face(label)),
            label[37] & 15,
        )
    return result


def _frame_tick_widths(marks, near, far):
    """Tick pens (pt) of a layer without axis objects, per level whose sides agree."""
    widths = {}
    for level, group in marks.items():
        pens = {
            opju.uint16(frame, 21) / 500
            for side, frame in (("near", near), ("far", far))
            if group[side]
        }
        if len(pens) == 1 and 0 not in pens:
            widths[level] = pens.pop()
    return widths


def _edges_disagree(cartesian, dimension, marks, near, far):
    """Whether both edges draw a tick level with different pens or minor lengths."""
    if cartesian is None or not cartesian.edges:
        return False
    for level, group in marks.items():
        if not (group["near"] and group["far"]):
            continue
        one, other = (
            cartesian.group_styles(
                dimension,
                {level: dict(group, near=side == "near", far=side == "far")},
                near,
                far,
            )
            for side in ("near", "far")
        )
        if one != other:
            return True
    return False


def _split_tick_edges(
    dim,
    edge_gid,
    frames,
    near,
    far,
    labels,
    cartesian,
    patch,
    remember,
    diagnostics,
    *,
    linked_lengths,
    scale,
):
    """Keep each edge’s label records attached to the same numeric scale."""
    for gid, frame, (label, fmt) in zip(
        (f"axes_0.{dim}ticks", edge_gid), (frames[2], frames[4]), labels, strict=True
    ):
        span = frame[1:]
        for prop in originaxisstyle.TICK_FACE:
            remember(gid, prop, span, originaxisstyle.TICK_FACE_OFFSET, "tick_" + prop)
        # The primary face is emitted with the other primary tick defaults below.
        if gid == edge_gid:
            for prop, value in originaxisstyle.tick_face(label).items():
                patch(gid, prop, value)
        remember(gid, "visible", span, 38, "tick_labels")
        if not label[38] & 64:
            patch(gid, "visible", False)
        remember(gid, "format", span, (False, [], fmt), "tick_number_format")
        remember(gid, "rotation", span, 19, "angle")
        remember(gid, "fontsize", span, *originaxisstyle.point_field(21, scale, "integer_points"))
        family = origintext.native_family(label, 17)
        if family is None:
            diagnostics.append("text_appearance")
        else:
            remember(gid, "fontfamily", span, 17, "tick_family")
            if family:
                patch(gid, "fontfamily", family)
        if label[362:366] == opju.AUTO_COLOR:
            remember(gid, "color", span, 362, "text_color")
        else:
            try:
                color = opju.color(label, 362)
            except OriginFormatError:
                diagnostics.append("text_appearance")
            else:
                remember(gid, "color", span, 362, "text_color")
                patch(gid, "color", color)
    if cartesian is not None:
        for side, gid in (("near", f"axes_0.{dim}ticks"), ("far", edge_gid)):
            for level, prop in (("major", "width"), ("minor", "minor_width")):
                if cartesian.writable_pen(dim, side, level):
                    remember(
                        gid,
                        prop,
                        (cartesian.start, cartesian.end),
                        (dim, side, level, opju.uint16(near if side == "near" else far, 21) / 500),
                        "edge_tick_width",
                    )
    label, fmt = labels[1]
    if fmt.startswith("%"):
        patch(edge_gid, "format", fmt)
    patch(edge_gid, "fontsize", origintext.page_points(opju.uint16(label, 21), scale))
    if rotation := originaxisstyle.tick_rotation(label):
        patch(edge_gid, "rotation", rotation)
    marks, major_length = originmarks.read(bytes(76), far)
    independent = cartesian.edges.get((dim, "far")) if cartesian is not None else None
    separate_scale = getattr(independent, "independent_scale", None) is not None
    widths, minor_length, conflicts = ({}, None, set())
    if cartesian is not None and cartesian.edges:
        widths, minor_length, conflicts = cartesian.group_styles(
            dim, marks, near, far, fallback_side="far" if separate_scale else "near"
        )
    if conflicts:
        diagnostics.append("axis_format")
    minor_ratio = (
        originmarks.AUTO_MINOR_RATIO
        if linked_lengths and minor_length is None and "minor_length" not in conflicts
        else None
    )
    if separate_scale and cartesian.writable_pen(dim, "far", "minor_length"):
        major_arms = chartmodel.tick_mark_arms(marks["major"]["direction"])
        minor_arms = chartmodel.tick_mark_arms(marks["minor"]["direction"])
        remember(
            edge_gid,
            "minor_length",
            (cartesian.start, cartesian.end),
            (dim, "far", major_arms, minor_arms),
            "edge_minor_length",
        )
    elif minor_ratio is not None:
        # An older panel may carry this effective minor length as an explicit patch.
        factor = (
            minor_ratio
            * chartmodel.tick_mark_arms(marks["minor"]["direction"])
            / chartmodel.tick_mark_arms(marks["major"]["direction"])
        )
        remember(edge_gid, "minor_length", frames[5][1:], factor, "relative_minor_length")
    for level, arm_length in (
        ("major", major_length),
        ("minor", major_length / 2 if minor_length is None else minor_length),
    ):
        prefix = "" if level == "major" else "minor_"
        if level == "major" or minor_ratio is None:
            patch(
                edge_gid,
                prefix + "length",
                origintext.page_points(arm_length, scale)
                * chartmodel.tick_mark_arms(marks[level]["direction"]),
            )
        patch(
            edge_gid,
            prefix + "width",
            origintext.page_points(widths.get(level, opju.uint16(far, 21) / 500), scale),
        )
    major, minor = marks["major"], marks["minor"]
    if (
        separate_scale
        and major["far"]
        and minor["far"]
        and major["direction"] == minor["direction"]
    ):
        span = frames[5][1:]
        remember(edge_gid, "direction", span, 37, "edge_tick_direction")
        remember(edge_gid, "length", span, 74, "edge_major_length")
    elif major["direction"] != "inout":
        remember(
            edge_gid,
            "length",
            frames[5][1:],
            *originaxisstyle.point_field(74, scale, "tenth_points"),
        )
    return {
        level: mark["direction"] if mark["far"] else None for level, mark in marks.items()
    }, minor_ratio


def _project_pages(raw):
    windows = opju.project_windows(raw)
    sheets = originembedded.sheet_graphs(raw, windows=windows)
    page_properties = {}
    graphs, ids, records = opju.window_graphs(
        raw, windows, page_properties=page_properties, allow_empty=bool(sheets)
    )
    pages = {g[0]: (g, ids, records, page_properties) for g in graphs}
    pages.update((sheet.name, sheet) for sheet in sheets)
    if len(pages) != len(graphs) + len(sheets):
        raise OriginFormatError("Ambiguous graph page name")
    return pages


def _page_previews(raw, pages) -> dict[str, tuple[int, int]]:
    """Return byte ranges in the uploaded project, without decoding images or running a worker."""
    try:
        ordered = sorted(opju.preview_directory(raw)[2])
    except OriginFormatError:
        return {}
    spans = {}
    for name, selected in pages.items():
        if isinstance(selected, originembedded.SheetGraph):
            continue  # An embedded graph's surrounding thumbnail belongs to its worksheet.
        (_, _, layers, stop), *_ = selected
        owned = opju.graph_preview_spans(ordered, layers, stop)
        if len(owned) != 1:
            continue
        start, end = owned[0]
        if raw[start + 8 : start + 16] != b"\x00\x00\x00\x0dIHDR":
            continue
        width, height = struct.unpack_from(">II", raw, start + 16)
        if 0 < min(width, height) and max(width, height) <= opju.MAX_PREVIEW_DIMENSION:
            spans[name] = (start, end)
    return spans


@dataclass(frozen=True, repr=False)
class ProjectPages:
    """A page directory belongs to one immutable byte string, never a path or a session."""

    raw: bytes

    @cached_property
    def pages(self):
        return _project_pages(self.raw)

    def for_bytes(self, raw):
        # A resized thumbnail can move later records. Reuse only the same immutable object.
        return self if raw is self.raw else ProjectPages(raw)

    def select(self, page):
        pages = self.pages
        if page is None:
            if len(pages) != 1:
                raise PageSelectionRequired(list(pages), _page_previews(self.raw, pages))
            return next(iter(pages.values()))
        if page not in pages:
            raise OriginFormatError("Unknown or ambiguous graph page")
        return pages[page]


def select_page(raw, page):
    return ProjectPages(raw).select(page)


def selected_page_preview(raw, selected):
    """Return the graph page name and its own indexed PNG extent, when present."""
    if isinstance(selected, originembedded.SheetGraph):
        return None
    name = selected[0][0]
    span = _page_previews(raw, {name: selected}).get(name)
    return (name, span) if span else None


def changed_sibling_pages(original, candidate, selected_page, engine):
    """Find other graph pages displaying changed data, including shared cell ranges."""
    if selected_page is None:  # An implicit selection requires a single graph.
        return
    before = original.pages
    if len(before) == 1:
        return
    after = candidate.pages
    if before.keys() != after.keys():
        raise OriginFormatError("Graph pages changed after editing worksheet data")
    for name in before:
        if name == selected_page:
            continue
        try:
            old = import_selected_page(original.raw, before[name], engine)
        except (ValueError, OverflowError):
            yield name, None  # The unknown page has no reliable list of omissions.
            continue
        new = import_selected_page(candidate.raw, after[name], engine)
        if new != old:
            yield name, sorted(set(old[3]).union(new[3]))


def import_page(raw: bytes, engine: dict, *, page=None, **options):
    view = page if isinstance(page, originlayers.LayerView) else None
    return import_view(
        raw, select_page(raw, view.page if view else page), engine, view=view, **options
    )


def layer_count(selected):
    """How many graph layers the selected page has; a worksheet graph has one."""
    if isinstance(selected, originembedded.SheetGraph):
        return 1
    (_, _, anchors, _), *_ = selected
    return len(anchors)


def import_view(
    raw, selected, engine, *, view=None, suggest_layers=False, check_state=None, **options
):
    def read_layer(number, settings):
        if isinstance(selected, originembedded.SheetGraph):
            raise OriginFormatError("Worksheet graph has no independent layer view")
        child, captions, span = originlayers.isolated_layer(raw, selected, number)
        result = import_selected_page(
            raw, child, engine, caption_layer=number, caption_plots=captions, **settings
        )
        if settings.get("layout") is not None:
            settings["layout"]["isolated_layer_span"] = span
        return result

    if view:
        return read_layer(view.number, options)
    if not suggest_layers or isinstance(selected, originembedded.SheetGraph):
        return import_selected_page(raw, selected, engine, **options)
    (name, _, anchors, _), *_ = selected
    if len(anchors) < 2:
        return import_selected_page(raw, selected, engine, **options)

    def checked(result):
        # A page can decode successfully and still exceed the editable SVG
        # budget. Offer only layers whose own state fits that same contract.
        if check_state is not None:
            check_state(result[1], result[2])
        return result

    try:
        return checked(import_selected_page(raw, selected, engine, **options))
    except (ValueError, OverflowError) as exc:
        readable = []
        for number in range(1, len(anchors) + 1):
            try:
                checked(read_layer(number, {}))
            except (ValueError, OverflowError):
                continue
            readable.append(number)
        if not readable:
            raise
        codes = getattr(exc, "codes", ())
        raise LayerSelectionRequired(name, readable, len(anchors), str(exc), codes) from exc


def import_selected_page(raw: bytes, selected, engine: dict, **options):
    """Open one page and report the appearance it could not read."""
    with opju.track_unread() as unread:
        source, chart, edits, omissions = _selected_page(raw, selected, engine, **options)
    if added := [code for code in dict.fromkeys(unread) if code not in omissions]:
        omissions = [*omissions, *added]
    return source, chart, edits, omissions


def _selected_page(
    raw: bytes,
    selected,
    engine: dict,
    *,
    fields=None,
    layout=None,
    caption_layer=1,
    caption_plots=None,
    **options,
):
    """Resolve a worksheet graph or composite page before interpreting a layer."""
    if isinstance(selected, originembedded.SheetGraph):
        sheet = selected
        original_end = opju.preview_directory_header(raw)[2]
        raw = sheet.project(raw)
        props = {}
        graphs, ids, records = opju.read_graphs(raw, page_properties=props)
        graph = graphs[-1]
        if graph[0] != sheet.graph_name() or not graph[2] or graph[2][0] <= original_end:
            raise OriginFormatError("Missing graph records in worksheet object")
        selected = (graph, ids, records, props)
        if layout is not None and fields is not None:
            layout["worksheet_graph"] = sheet
            layout["record_source"] = raw
    reader = originreplay.ReadOptions(**options)
    header = selected[0][1]
    if len(selected[0][2]) != 1:
        result = originlayers.read_page(
            raw,
            selected,
            engine,
            fields=fields,
            layout=layout,
            read_layer=partial(_read_composite_layer, page_reader=reader),
        )
    else:
        result = _read_layer(
            raw,
            selected,
            engine,
            reader=reader,
            fields=fields,
            layout=layout,
            caption_layer=caption_layer,
            caption_plots=caption_plots,
        )
    # 刻度文字离轴线的距离随刻度臂长走，全部直角坐标轴一个规则。
    result[1]["model"]["tick_label_arms"] = dict(_TICK_LABEL_ARMS)
    # 页面自己存着刻度负号写长减号还是连字符。
    if len(header) > 176:
        result[1]["model"]["long_minus"] = bool(header[176] & 32)
    # 页面文字里新写的公式按公式画；没有这一项的是早先导入的面板。
    if reader.native_page_formulas and result[1]["model"].get("texts"):
        result[1]["model"]["page_formulas"] = True
    # 标题与图例的上下标按公式画；没有这一项的是早先导入的面板。
    if reader.native_title_formulas:
        result[1]["model"]["title_formulas"] = True
    return result


def _ring_colorbar(
    series, ring_palettes, layer_scale, frame_rect, fields, layout, read_colorbar, bind_colorbar
):
    scale = series["pie"].get("scale")
    if not scale:
        return []
    coordinates = {}
    guide = read_colorbar(
        scale, ring_palettes[0], coordinates, layer_scale=layer_scale, layer_rect=frame_rect
    )
    if not guide:
        return []
    patches = []
    span, visible = guide
    series["cbar_node"] = "color_scale"
    patches.append(make_patch("axes_1.colorbar", "tick_fontsize", coordinates["scale_fontsize"]))
    if not visible:
        patches.append(make_patch("axes_1.colorbar", "visible", False))
    if fields is not None:
        if all(table.name_span for table in ring_palettes):
            fields["colorbar:pie", "cmap"] = (
                ring_palettes[0].span,
                ring_palettes,
                "ring_palettes",
            )
        fields["colorbar:pie", "visible"] = span, 40, "object_visible"
    bind_colorbar(scale, coordinates, "pie", fields, layout, patches)
    return patches


def _linear_frame(rect, xlim=(-1, 1), ylim=(-1, 1)):
    return dict(
        id="axis",
        rect=rect,
        xlim=list(xlim),
        ylim=list(ylim),
        xscale="linear",
        yscale="linear",
        invert_x=False,
        invert_y=False,
    )


def _single_series_page(
    root, engine, axis, series, dataset, diagnostics, *, patches=(), legend=None, labels=()
):
    """Emit each SVG node together with its binding, in the native drawing order."""
    entries, texts, legends = [], [], []

    def bind(owner, node):
        ET.SubElement(root, "g", id=node)
        entries.append(dict(object=owner, node=node))

    bind("axes:" + axis["id"], "axis_frame")
    bind("series:" + series["id"], series["node"])
    edits = []
    if legend:
        key, defaults = legend
        ET.SubElement(root, "g", id=key["node"])
        legends.append(key)
        edits.extend(defaults)
    if "cbar_node" in series:
        bind("axes:" + axis["id"], series["cbar_node"])
    edits.extend(patches)
    for item, appearance in labels:
        gid = f"fig.texts_{len(texts)}"
        bind("text:" + item["id"], item["node"])
        texts.append(item)
        edits.extend(make_patch(gid, k, v) for k, v in appearance.items())
    return originlayers.bound_page(
        root,
        engine,
        [axis],
        [series],
        dataset,
        entries,
        edits,
        diagnostics,
        texts=texts,
        legends=legends,
    )


def _listing_refusals(read):
    """Report every unsupported setting of a layer at once.

    A setting the reader recognises but cannot draw is collected while the read
    goes on, so the person does not have to fix them one refused import at a
    time. Anything that stops the read itself still raises where it is found.
    """

    @wraps(read)
    def listed(*args, **kwargs):
        refusals: list[OriginFormatError] = []
        result = read(*args, refusals=refusals, **kwargs)
        if refusals:
            found = {e.code: str(e) for e in refusals}
            raise OriginFormatError("; ".join(found.values()), codes=tuple(found))
        return result

    return listed


def _star_code(reader, native):
    """Which shape "*" stands for in a series whose symbol is stored as ``native``."""
    # 看本序列自己的原始码：只有 8 号是八线星号，其余（含界面新选的星）都是实心星
    if reader.archived_star_rays:
        return None
    return 8 if native == 8 else 18


def _read_composite_layer(raw, selected, engine, *, page_reader, caption_layer, **options):
    """One layer of a composite page; an old panel's note places keep their page ids."""
    reader = page_reader.for_composite()
    reader = replace(reader, **(page_reader.layer_standalone or {}).get(caption_layer, {}))
    prefix = originlayers.layer_prefix(caption_layer)
    if (split := page_reader.saved_split_ticks) is not None:
        own = frozenset(s.removeprefix(prefix) for s in split if s.startswith(prefix))
        reader = replace(reader, saved_split_ticks=own)
    if saved := page_reader.saved_note_positions:
        reader = replace(
            reader,
            saved_note_positions={
                sid.removeprefix(prefix): at for sid, at in saved.items() if sid.startswith(prefix)
            },
        )
    return _read_layer(raw, selected, engine, reader=reader, caption_layer=caption_layer, **options)


@_listing_refusals
def _read_layer(
    raw: bytes,
    selected,
    engine: dict,
    *,
    reader: originreplay.ReadOptions,
    refusals: list[OriginFormatError],
    fields,
    layout,
    linked_pair=False,
    caption_layer=1,
    caption_plots=None,
):
    (name, header, anchors, stop), ids, records, page_properties = selected
    start = anchors[0]
    concealed = set()
    whole_hidden = False
    captioned: set[int] = set()  # plots a title that cannot follow them names
    layer_end = opju.record_end(raw, start)
    layer = opju.sparse(memoryview(raw)[start:layer_end], 0, 385, minimum=190)
    # A 2D scatter DataPlot is also used on a ternary layer, where its two
    # column IDs refer to B and C. Cartesian X/Y placement changes the science.
    coordinate_system = layer[170]
    native_scale = struct.unpack_from("<d", layer, 139)[0]
    ternary = coordinate_system == 2
    radar = coordinate_system == 97
    polar = coordinate_system in (1, 33) or radar
    spatial = coordinate_system == 8
    if coordinate_system and not (ternary or polar or spatial):
        raise OriginFormatError("Unsupported Origin layer coordinate system")
    display = layer[2]
    if not display & 1 or display & ~0x5F:
        raise OriginFormatError("Unknown native graph layer display flags")
    if coordinate_system and display & 0x1F != 0x1F:
        raise OriginFormatError("Unsupported projected layer display settings")
    page_size = w, h = struct.unpack_from("<HH", header, 35)
    dpi_x, dpi_y = struct.unpack_from("<HH", header, 87)
    if not w or not h or not dpi_x or dpi_x != dpi_y:
        raise OriginFormatError("Unresolved physical page size")
    unit = 72 / dpi_x
    w *= unit
    h *= unit

    def rect(bounds):
        left, top, right, bottom = bounds
        return [left * unit, top * unit, (right - left) * unit, (bottom - top) * unit]

    layer_box = opju.layer_bounds(layer)
    frame_rect = rect(layer_box)
    prefixes = opju.layer_prefixes(raw, start, stop)
    headers = partial(prefixes, raw, start, stop)
    read_texts = partial(
        _texts,
        raw,
        start,
        stop,
        prefixes=prefixes,
        half_points=reader.native_half_point_text,
    )
    read_drawings = partial(
        originpolygon.read,
        raw,
        start,
        layer=caption_layer,
        reserved=records,
        prefixes=prefixes,
    )
    read_colorbar = partial(originmatrix.read_colorbar, raw, start, stop, rect, prefixes=prefixes)
    bind_colorbar = partial(
        originmatrix.bind_colorbar,
        page_size=page_size,
        layer_box=layer_box,
        long_minus=bool(header[176] & 32) if len(header) > 176 else None,
    )
    exchange_axes = bool(layer[104] & 64)
    root = ET.Element(
        "svg",
        {
            "xmlns": "http://www.w3.org/2000/svg",
            "width": f"{w}pt",
            "height": f"{h}pt",
            "viewBox": f"0 0 {w} {h}",
        },
    )

    single_series = partial(_single_series_page, root, engine)
    layer_record = start, layer_end
    viewport_field = layer_record, page_size, "viewport"

    def node(id):
        ET.SubElement(root, "g", id=id)

    plots = opju.plot_headers(raw, start, stop)
    plot = next(plots, None)
    plot_type = plot[0][76] if plot is not None else None
    empty_cartesian = (
        plot is None
        and not coordinate_system
        and opju.empty_cartesian_plots(raw, start, stop, linked=linked_pair and caption_layer == 2)
    )
    # A second layer that only draws another scale of the first one ("Top X").
    ruler = empty_cartesian and linked_pair and caption_layer == 2
    if plot is None and not coordinate_system and (image := originimage.read(raw, start, stop)):
        if (
            exchange_axes
            or header[66]
            or layer[56]
            or layer[99]
            or any(opju.axis_reversed(layer, offset) for offset in (15, 58))
            or layer_box != (0, 0, *page_size)
        ):
            raise OriginFormatError("Unsupported transformed image window")
        plane, grid, (low, high) = image
        xmin, xmax = struct.unpack_from("<dd", layer, 15)
        ymin, ymax = struct.unpack_from("<dd", layer, 58)
        ax = _linear_frame(frame_rect, (xmin, xmax), (ymin, ymax))
        series = dict(
            id="image1",
            node="pixels",
            axes="axis",
            kind="image",
            x="-",
            y="-",
            grid="grid1",
            raster_extent=[xmin, xmax, ymin, ymax],
            style=dict(cmap="gray", vmin=low, vmax=high),
        )
        if layout is not None:
            layout["image_planes"] = {"grid1": plane}
        if fields is not None:
            for prop, offset in (("vmin", 20), ("vmax", 28)):
                fields["series:image1", prop] = plane.span, (plane, offset), "image_display"
        notes = read_texts({}, {})
        diagnostics = ["raster_display"]
        drawings, incomplete = read_drawings(stop)
        if incomplete or any(drawing[-1] for drawing in drawings):
            diagnostics.append("drawing_overlay")
        if set(notes) - _AXIS_TITLES:
            diagnostics.append("unresolved_caption")
        return single_series(ax, series, dict(columns={}, grids={"grid1": grid}), diagnostics)
    if plot_type == 115:
        if coordinate_system or exchange_axes or next(plots, None) is not None or header[66]:
            raise OriginFormatError("Unsupported composite or projected chord page")
        series, dataset = originchord.read(raw, plot, stop, ids, records, unit, layout)
        if fields is not None:
            fields["axes_0", "position"] = viewport_field
        # Chord tick/label typography and separately anchored page notes are not fully mapped.
        diagnostics = ["axis_format"]
        if set(read_texts({}, {})) - _AXIS_TITLES:
            diagnostics.append("unresolved_caption")
        if reader.native_hidden_heads and plot[0][38] in HIDDEN_PLOT_BYTES:
            series["style"] = {"visible": False}
        return single_series(_linear_frame(frame_rect), series, dataset, diagnostics)
    network = plot_type == 113
    if network and (coordinate_system or exchange_axes or next(plots, None) is not None):
        raise OriginFormatError("Unsupported mixed or projected network layer")

    read_sector_legend = partial(
        _sector_legend,
        raw,
        unit=unit,
        page=(w, h),
        frame_rect=frame_rect,
        scale=native_scale,
        fields=fields,
        layout=layout,
    )
    if coordinate_system == 33 and plot_type == 114:
        ax, series, dataset = originpolar.radial_vectors(
            raw, start, stop, layer, [plot, *plots], ids, records, fields, layout
        )
        ax["rect"] = frame_rect
        if fields is not None:
            fields["axes:axis", "ylim"] = layer_record, 58, "limits"
            fields["axes_0", "position"] = viewport_field
        patches = (
            originpolar.radial_ticks(
                raw,
                start,
                stop,
                layer,
                ax,
                fields,
                layout,
                native_rim=reader.native_angular_rim,
                grid_unit=unit if reader.native_radial_grid else None,
            )
            if reader.native_angular_ticks
            else []
        )
        return single_series(ax, series, dataset, ["axis_format"], patches=patches)

    if coordinate_system == 1 and plot_type == 203:
        if exchange_axes or header[66] or display & 0x1F != 0x1F:
            raise OriginFormatError("Unsupported circular bar page settings")
        ax, series, dataset, row_labels, complete = originpolar.circular_bars(
            raw, start, stop, layer, [plot, *plots], ids, records, fields, layout
        )
        ax["rect"] = frame_rect
        if fields is not None:
            fields["axes:axis", "ylim"] = layer_record, 58, "limits"
            fields["axes_0", "position"] = viewport_field
        notes = _SectorNotes(read_texts, pie=False)
        legend = read_sector_legend(notes, series, dataset["columns"])
        omissions = [] if complete else ["axis_format"]
        if any(
            not origintext.is_button(opju.sparse(raw[slice(*notes.locations[key][1])], 0, 58))
            for key in notes.unresolved({"Legend"})
        ) or ("Legend" in notes.texts and not legend):
            omissions.append("unresolved_caption")
        return single_series(ax, series, dataset, omissions, labels=row_labels, legend=legend)

    polar_matrix = coordinate_system == 33 and plot_type == 226
    radial_bubbles = coordinate_system == 33 and not polar_matrix
    # 分类极坐标层的刻度文字与线宽按层缩放系数画（Origin 的 layer.factor）。
    polar_scale = 1
    if radial_bubbles and reader.native_polar_scale and native_scale != 1:
        if not math.isfinite(native_scale) or not 0 < native_scale <= 100:
            raise OriginFormatError("Invalid categorical polar layer scale")
        polar_scale = native_scale
    if plot_type in (122, 225):
        if display & 0x1F != 0x1F:
            raise OriginFormatError("Unsupported sector layer display settings")
        hierarchy = plot_type == 122
        if (
            (not hierarchy and next(plots, None) is not None)
            or coordinate_system
            or exchange_axes
            or header[66]
        ):
            raise OriginFormatError("Unsupported composite or projected pie page")
        if hierarchy:
            ring_plots = [plot, *plots]
            series, dataset, ring_palettes, rings = originpie.read_hierarchy(
                raw, ring_plots, stop, ids, records, fields, layout
            )
        else:
            series, dataset, template = originpie.read(
                raw, plot, stop, ids, records, fields, layout
            )
        notes = _SectorNotes(read_texts, pie=True)
        columns = dataset["columns"]
        annotations, patches, legend = [], [], None
        if hierarchy:
            originpie.read_order(
                raw, series, columns, records, notes.texts, notes.locations, layer_box, layout
            )
            if not math.isfinite(native_scale) or native_scale <= 0:
                raise OriginFormatError("Invalid sunburst font scale")
            policies, resolved = originpie.ring_labels(
                raw,
                rings,
                notes.texts,
                notes.locations,
                fields,
                native_scale,
                len(columns[series["x"]]),
                [series["x"], *series["pie"]["subcategories"]],
                series["pie"],
                layout,
            )
            series["pie"]["ring_labels"] = policies
            legend = read_sector_legend(notes, series, columns)
            if legend:
                resolved.add("Legend")
            incomplete = None in policies
            patches = _ring_colorbar(
                series,
                ring_palettes,
                native_scale,
                frame_rect,
                fields,
                layout,
                read_colorbar,
                bind_colorbar,
            )
        else:
            pie_notes = {k: v for k, v in notes.texts.items() if k.startswith("PIE_")}
            labels, resolved = originpie.read_labels(
                raw,
                plot[0],
                pie_notes,
                notes.locations,
                fields,
                series,
                columns,
                template,
                native_scale,
            )
            incomplete = labels is None
            if labels:
                series["pie"]["labels"] = labels
            if reader.native_cell_notes:
                for key, item, appearance in origintext.cell_notes(
                    raw,
                    [opju.plot_columns(plot[0], ids)],
                    records,
                    columns,
                    layout,
                    notes.texts,
                    notes.locations,
                    notes.anchors,
                    notes.families,
                    notes.rotations,
                    notes.colors,
                    unit,
                    (w, h),
                    frame_rect,
                    fields,
                ):
                    annotations.append((item, appearance))
                    resolved.add(key)
        omissions = ["unresolved_caption"] if incomplete or notes.unresolved(resolved) else []
        if fields is not None:
            fields["axes_0", "position"] = viewport_field
        # The one DataPlot switched off leaves Origin's page without the pie.
        if reader.native_hidden_heads and not hierarchy and plot[0][38] in HIDDEN_PLOT_BYTES:
            series["style"]["visible"] = False
            if legend:
                patches.append(make_patch("axes_0.legend", "visible", False))
        return single_series(
            _linear_frame(frame_rect),
            series,
            dataset,
            omissions,
            patches=patches,
            legend=legend,
            labels=annotations,
        )

    if spatial and plot_type == 103:
        if exchange_axes or header[66] or next(plots, None) is not None:
            raise OriginFormatError("Unsupported composite or transformed surface page")
        from . import originsurface

        ax, surface, dataset, entries, patches = originsurface.read_page(
            raw,
            plot,
            layer_end,
            stop,
            layer,
            frame_rect,
            records,
            fields,
            layout,
            read_colorbar=read_colorbar,
            bind_colorbar=bind_colorbar,
            prefixes=prefixes,
        )
        for entry in entries:
            node(entry["node"])
        diagnostics = ["axis_format", "surface_appearance"]
        if read_texts({}, {}):
            diagnostics.append("unresolved_caption")
        drawings, incomplete = read_drawings(stop)
        if incomplete or any(drawing[-1] for drawing in drawings):
            diagnostics.append("drawing_overlay")
        return originlayers.bound_page(
            root, engine, [ax], [surface], dataset, entries, patches, diagnostics
        )

    triangular_contour = plot_type == 243
    distribution = plot_type == 219
    spatial_titles = {}
    spatial_tick_styles = {}
    spatial_edge_labels = {}
    spatial_tick_marks = {}
    plane_plots = []
    spatial_ordinate = {}
    spatial_grid = {}
    spatial_bars = spatial and plot_type == 203
    spatial_intervals = spatial and plot_type == 207
    xyz_columns = spatial and plot_type == 242
    matrix_xyz = xyz_columns and not opju.uint16(plot[0], 77) and not opju.uint16(plot[0], 35)
    matrix_titles = {}
    grouped_xyz = xyz_columns and bool(plot[0][6] & 32)
    spatial_categories = set()
    if xyz_columns:
        for col in (ids.get(opju.uint16(plot[0], 77)), ids.get(opju.uint16(plot[0], 35))):
            if col in records and records[col].text_table:
                spatial_categories.add(col)
    volume_stack = None
    if grouped_xyz and not matrix_xyz:
        # Both a stacked group and a two-scale one can have the layer's stack bit.
        # As for two Y axes, only the per-plot bindings distinguish these cases.
        spans = opju.plot_spans(raw, start, stop)
        z_owners = origingroupstyle.column_scale_owners(raw, spans, stop, secondary="secondary")
        if not z_owners:
            if not layer[104] & 32:
                raise OriginFormatError("Unresolved XYZ plot scale ownership")
            volume_stack = "comment" if layer[254] & 64 else "all"
    secondary_z = {} if grouped_xyz and not volume_stack else None
    undrawn = []
    if spatial:
        if plot is None or (plot_type not in (203, 204, 207) and not xyz_columns) or exchange_axes:
            raise OriginFormatError("Unsupported Origin 3D plot family")
        camera = originspatial.camera(
            raw,
            layer_end,
            plot[1],
            fields=fields,
            prefixes=prefixes,
            native_view=reader.native_spatial_view,
            native_spatial_ticks=reader.native_spatial_ticks,
            native_floor_axes=reader.native_floor_axes,
            native_floor_frames=reader.native_floor_frames,
            undrawn=undrawn,
            titles=spatial_titles if reader.native_spatial_titles else None,
            tick_styles=spatial_tick_styles,
            edge_labels=spatial_edge_labels,
            tick_marks=spatial_tick_marks,
            ordinate=spatial_ordinate,
            plot_index=spatial_bars,
            xyz=spatial_intervals or xyz_columns,
            matrix_columns=matrix_xyz,
            worksheet_xyz=xyz_columns and (not grouped_xyz or bool(volume_stack)),
            secondary_z=secondary_z,
            grid=spatial_grid
            if (
                spatial_bars
                or spatial_intervals
                or plot_type == 204
                or (xyz_columns and (not grouped_xyz or volume_stack))
            )
            and reader.native_spatial_grid
            else None,
        )
    waterfall = (
        originwaterfall.read(raw, layer_end, plot[1], prefixes=prefixes)
        if plot is not None
        else None
    )
    if waterfall and (plot_type != 200 or exchange_axes or coordinate_system):
        raise OriginFormatError("Unsupported plot on a projected depth axis")
    projection_scale = native_scale if waterfall else 1
    if not math.isfinite(projection_scale) or not 0 < projection_scale <= 100:
        raise OriginFormatError("Invalid waterfall layer scale")
    depth_frames = originwaterfall.axis_frames(raw, plot[1], stop) if waterfall else None
    box_spans = []
    horizontal_settings = vertical_box = box_kind = None
    grouped_bars = exchange_axes and plot_type == 203
    horizontal_bars = exchange_axes and plot_type in (203, 215)
    grouped_intervals = exchange_axes and plot_type == 207
    arrow_rows = exchange_axes and plot is not None and originarrows.drops_to_next(plot[0])
    if exchange_axes and not (horizontal_bars or grouped_intervals or arrow_rows):
        if ternary or plot_type != 206:
            raise OriginFormatError("Unsupported exchanged axes")
        horizontal_settings, box_kind = originbox.check_layer(
            raw, headers, stop, horizontal=True, spans=box_spans
        )
    elif not exchange_axes and plot_type == 206:
        vertical_box, box_kind = originbox.check_layer(raw, headers, stop, spans=box_spans)
    # Bit 4 of this toggle byte shows the mean. Beside other bits it draws marks
    # that are not read yet; an I-shape box ignores the bit and notched boxes draw theirs.
    settings = horizontal_settings if exchange_axes else vertical_box
    means_missing = (
        settings is not None
        and box_kind not in ("i_shape", "notched")
        and not (box_kind == "profiles" and reader.native_profile_means)
        and settings[352] & 4
        and settings[352] != 4
    )
    marginal_histogram = box_kind == "marginal_histogram"
    horizontal_quartiles = box_kind == "horizontal_quartiles"
    distribution_box = box_kind in ("box", "density")
    raincloud = box_kind == "raincloud"
    horizontal_distributions = raincloud or distribution_box
    violin = box_kind == "violin"
    row_profiles = box_kind == "profiles"
    paired_profiles = row_profiles and vertical_box[352] == 0
    i_shape = box_kind == "i_shape"
    notched = box_kind == "notched"
    quartiles = box_kind == "quartiles"
    grouped_box = notched or quartiles
    mean_connected = box_kind == "connected_mean"
    cell_plot = plot_type == 105
    grouped = cell_plot and origingroupmatrix.is_virtual_plot(raw, plot[0], records)
    matrix_cells = cell_plot and not grouped
    virtual_contour = (
        plot_type == 226
        and not coordinate_system
        and not exchange_axes
        and origingroupmatrix.is_virtual_plot(raw, plot[0], records)
    )
    if (
        polar
        and not (radar or radial_bubbles or polar_matrix)
        and (plot_type != 200 or plot[0][362:366] != bytes.fromhex("ffff4000"))
    ):
        raise OriginFormatError("Unsupported Origin layer coordinate system or polar plot binding")
    if grouped:
        if header[66] == 2 and len(header) >= 155:
            ET.SubElement(
                root,
                "rect",
                dict(
                    id="page_background", width=str(w), height=str(h), fill=opju.color(header, 151)
                ),
            )
        elif header[66] != 0:
            raise OriginFormatError("Unsupported grouped heatmap page background")
    component_grid = [] if ternary and reader.native_ternary_grid else None
    cyclic = False
    if ternary:
        triangle, x_vertex, base_cell_top, (z_record, z_scale), heads = originternary.phase_guides(
            raw,
            start,
            stop,
            layer,
            frame_rect,
            root,
            unit,
            headers=headers,
            component_grid=component_grid,
            base_ticks=reader.native_base_ticks,
        )
        cyclic = bool(heads)
    if component_grid is None:
        node("axis_frame")
    ax = {"id": "axis", "rect": frame_rect}
    if not coordinate_system and 377 < len(layer) < 385:
        raise OriginFormatError("Incomplete Cartesian layer rotation")
    if not coordinate_system and len(layer) >= 385:
        rotation = struct.unpack_from("<d", layer, 377)[0]
        if not math.isfinite(rotation):
            raise OriginFormatError("Invalid Cartesian layer rotation")
        if rotation:
            ax["rotation"] = math.remainder(rotation, 360)
    if spatial:
        ax["depth_projection"] = camera
        if spatial_tick_marks:
            ax["tick_marks"] = spatial_tick_marks
        if secondary_z and "grid" in secondary_z:
            ax["gridlines"] = {"z_major": secondary_z["grid"]}
        if spatial_grid:
            if "directional" in spatial_grid:
                ax["gridlines"] = spatial_grid["directional"]
            elif "z_major" in spatial_grid:
                ax["gridlines"] = spatial_grid
            else:
                ax["spatial_major_grid"] = spatial_grid
    known_references = {}
    if radar:
        spoke_key = ids.get(opju.uint16(plot[0], 35)) if plot else None
        ax.update(
            originpolar.radar_projection(
                raw, start, stop, layer, spoke_key, layout, references=known_references
            )
        )
    elif polar_matrix:
        ax.update(originpolar.matrix_projection(raw, start, stop, layer))
    elif radial_bubbles:
        if plot_type != 201:
            raise OriginFormatError("Unresolved categorical polar plot")
        ax.update(originpolar.category_projection(raw, start, stop, layer))
        if polar_scale != 1:
            ax["polar"]["layer_scale"] = polar_scale
    elif polar:
        ax.update(
            originpolar.projection(
                raw,
                start,
                stop,
                layer,
                outer_ticks=reader.native_outer_ticks,
                label_box=reader.native_label_box,
            )
        )
    if ternary:
        if cyclic:
            ax["component_layout"] = "cyclic"
        ax.update(
            kind="ternary",
            rect=triangle,
            xlim=[0, 1],
            ylim=[0, 1],
            invert_x=False,
            invert_y=False,
            xscale="linear",
            yscale="linear",
        )
    entries = [{"object": "axes:axis", "node": "axis_frame"}]
    series = []
    patches = []
    diagnostics = ["axis_format"] if ternary or spatial else []
    # Local decorations that are left out open the page with a notice.
    if means_missing or undrawn:
        diagnostics.append("drawing_overlay")

    # Exchanged axes can attach each primary edge to the perpendicular data minimum.
    anchored = {}
    if grouped_intervals or grouped_bars or arrow_rows or horizontal_distributions:
        anchored["x"] = ("x_axis_at_y_min", "bottom", "top", opju.axis_reversed(layer, 15))
    if grouped_bars or arrow_rows or horizontal_distributions:
        anchored["y"] = ("y_axis_at_x_min", "left", "right", opju.axis_reversed(layer, 58))

    # Exchanged axes own their two data-bound pens even if the archived
    # model predates the separate, optional layer frame.
    bound_sides = {}
    for key, near, far, _ in anchored.values():
        ax[key] = {"lower": {}, "upper": {}}
        bound_sides[near] = ax[key]["lower"]
        bound_sides[far] = ax[key]["upper"]

    def physical_property(prop):
        for dim, (_, _, _, reversed_axis) in anchored.items():
            if reversed_axis:
                prop = originmarks.opposite_edge(prop, dim)
        return prop

    def patch(gid, prop, value):
        if gid == "axes_0" and prop.startswith("spine_"):
            _, side, *attr = prop.split("_")
            if side in bound_sides:
                bound_sides[side][attr[0] if attr else "visible"] = value
                return
        patches.append(make_patch(gid, physical_property(prop), value))

    curve_locations = []
    text_locations = {}
    matrix = None
    matrix_y = None
    matrix_coordinates = {}
    matrix_heatmap = False
    grid_sources = [] if fields is not None and layout is not None else None
    matrix_captions = {}
    matrix_image = plot_type == 220 or virtual_contour
    matrix_overlays = []
    drawings = []
    if matrix_cells:
        second = next(plots, None)
        matrix = originmatrix.read_matrix_cells(
            raw,
            plot,
            second[1] if second else stop,
            records,
            grid_sources,
            matrix_coordinates,
            read_colorbar=read_colorbar,
            refusals=refusals,
        )
        curves, columns = [], {}
        if second:
            matrix_overlays, columns = origincolumns.read_curves(
                raw, chain([second], plots), ids, records, locations=curve_locations
            )
    elif grouped or virtual_contour:
        if next(plots, None) is not None:
            raise OriginFormatError("Unsupported mixed virtual matrix layer")
        matrix, matrix_y = origingroupmatrix.read_virtual(
            raw,
            start,
            stop,
            plot,
            ids,
            records,
            grid_sources=grid_sources,
            coordinates=matrix_coordinates,
            read_colorbar=read_colorbar,
        )
        curves, columns = [], {}
    elif matrix_image or polar_matrix or header[69:77] == b"HeatMap\0":
        matrix_heatmap = not (matrix_image or polar_matrix)
        matrix = originmatrix.read_heatmap(
            raw,
            start,
            stop,
            records,
            rect,
            plots=chain([plot], plots) if plot is not None else iter(()),
            prefixes=prefixes,
            grid_sources=grid_sources,
            captions=matrix_captions if matrix_image else None,
            coordinates=matrix_coordinates,
            refusals=refusals,
        )
        if matrix_image or polar_matrix:
            values, scale, table, _ = matrix
            colorbar = read_colorbar(scale, table, matrix_coordinates)
            matrix = values, scale, table, colorbar
        elif matrix[3] is not None:
            values, scale, table, _ = matrix
            guide = read_colorbar(
                scale if reader.native_colorbar_style else dict(scale),
                table,
                matrix_coordinates if reader.native_colorbar_style else {},
                layer_rect=frame_rect,
                mapped_title=scale["colorbar_title"],
                matrix_guide=True,
            )
            if guide and not reader.native_colorbar_style and layout is not None:
                layout["legacy_matrix_guide"] = True
        curves, columns = [], {}
    if matrix_image or empty_cartesian:
        drawings, incomplete_drawings = read_drawings(plot[1] if matrix_image else stop)
        available = []
        for drawing in drawings:
            enabled = (
                reader.native_drawing_outlines
                if drawing[0].multipart
                else reader.native_drawing_polygons
            )
            if enabled:
                available.append(drawing)
            else:
                if layout is not None:
                    layout["archived_drawing_polygons"] = True
                incomplete_drawings |= drawing[-1]
        drawings = available
        if incomplete_drawings:
            if "drawing_overlay" not in diagnostics:
                diagnostics.append("drawing_overlay")
    default_titles = matrix_cells or empty_cartesian
    if matrix_image and matrix is not None:
        if matrix[1].pop("automatic_titles", False):
            default_titles = True
            # No 10.4 sample shows how a heading on an image's scale is placed.
            if originscaleaxis.title_shown(matrix_coordinates.get("scale_settings", b"")):
                refusals.append(
                    OriginFormatError(
                        "Unsupported Origin 10.4 colour scale title", code="origin_scale_title"
                    )
                )
    tick_strings = {}
    tick_columns = {}
    divisors = {}
    anchors_by_name = {}
    color_fields = {}
    font_families = {}
    rotations = {}
    x_spans = []
    linked_xy = (
        linked_pair
        and caption_layer == 2
        and (plot_type in (200, 201, 202) or ruler)
        and not coordinate_system
    )
    texts = read_texts(
        text_locations,
        tick_strings,
        tick_columns=tick_columns,
        divisors=divisors,
        text_anchors=anchors_by_name,
        color_fields=color_fields,
        font_families=font_families,
        rotations=rotations,
        diagnostics=diagnostics,
        legacy_text=reader.legacy_text,
        layer_box=layer_box,
        x_spans=x_spans,
        retain_right_title=horizontal_bars or plot_type == 213 or linked_xy,
    )
    top_title_key = "YR" if horizontal_bars else "XT"
    top_title = (
        reader.native_far_axes
        and not ternary
        and top_title_key in texts
        and rotations[top_title_key] == 0
        and texts[top_title_key][1][3] <= layer_box[1]
    )
    auto_top = (
        reader.native_top_title_spacing
        and not horizontal_bars
        and top_title
        and _automatic_title(
            raw, _title_style(raw, text_locations["XT"][0]), text_locations["XT"][1]
        )
    )
    label_cache = {}
    parameter_cache = {}
    page_template = None
    if header[56] & 8 and any("%(" in value[0] for value in texts.values()):
        try:
            page_template = opju.page_legend_template(raw, page_properties[name])
        except (OriginFormatError, UnicodeDecodeError):
            pass  # Only a caption that actually needs this format reports an omission.

    # An explicitly empty template uses the comment, long name, then short name.
    custom_format = (page_template.text or "@LM") if page_template else None
    old_legend_reference = "Legend" in texts and "%(" in texts["Legend"][0]
    prior_format = (
        page_template.text
        if page_template and page_template.flat and old_legend_reference
        else None
    )
    replay_format = prior_format if reader.legacy_caption_mode else custom_format

    def labels(key):
        if key not in label_cache:
            header = records[key].labels
            label_cache[key] = (header, opju.worksheet_labels(raw, header))
        return label_cache[key]

    def parameters(key):
        if key not in parameter_cache:
            parameter_cache[key] = originstrings.parameters(raw, records[key])
        return parameter_cache[key]

    def remember(owner, prop, record, offset, encoding):
        if fields is not None:
            fields[(owner, physical_property(prop))] = (record, offset, encoding)

    # The inner plotting rectangle and the outer layer (including labels)
    # have independent brushes. A disabled inner brush can retain a cached RGB.
    if len(layer) >= 265 and layer[167] != 1 and layer[261:265] != b"\xfc\xff\xff\xff":
        if len(layer) <= 361:
            raise OriginFormatError("Unresolved layer background opacity")
        ax["background"] = {"color": opju.color(layer, 261), "alpha": layer[361] / 255}
    if len(layer) > 361 and layer[167] in (1, 2):
        remember("axes:axis", "facecolor", (start, layer_end), 261, "layer_brush")
    if x_spans:
        ax["x_spans"] = [span for span, _, _ in x_spans]
        for index, (_, span_header, style) in enumerate(x_spans):
            for prop, holder, offset, encoding in (
                ("facecolor", style, 66, "color"),
                ("edgecolor", span_header, 107, "color"),
                ("visible", span_header, 40, "object_visible"),
                ("linewidth", style, 5, "points"),
            ):
                remember("axes:axis", f"x_span_{index}_{prop}", holder, offset, encoding)
            for prop in ("pos_frac", "size_frac"):
                remember(
                    "axes:axis",
                    f"x_span_{index}_{prop}",
                    style,
                    (span_header, round(w / unit), round(h / unit), layer_box),
                    "span_bounds",
                )

    def remember_guide(slot, guide, *, series_id=None):
        cartesian.sample_guides[slot] = guide
        owner = "axes:axis" if series_id is None else "series:" + series_id
        for prop in guide.pen:
            if prop == "own":
                continue
            name = slot + "_" + prop if series_id is None else prop
            remember(owner, name, (cartesian.length_at, cartesian.end), slot, "sample_guide_pen")

    def title_fraction(gid, payload, style, box, counts):
        """Origin redraws these titles from two stored fractions, not the counts.

        A waterfall layer's titles (and any title that already stores one) stay
        put unless the horizontal fraction moves too; both zero means automatic.
        The vertical fraction has an unknown unit, so only x can be saved.
        """
        stored = struct.unpack_from("<2d", style, 62) if len(style) >= 78 else None
        # A share no title could stand at is neither drawn nor written back.
        if stored is None or not (waterfall or any(stored)) or not _title_share(stored[0]):
            return
        per_count = (box[2] - box[0]) / 20 / (layer_box[2] - layer_box[0])
        remember(
            gid,
            "title_fraction",
            payload,
            (stored[0], per_count, counts[0]),
            "axis_title_fraction",
        )

    def text_fields(owner, name, style, gid=None):
        payload, header_span = text_locations[name]
        head = opju.sparse(memoryview(raw)[slice(*header_span)], 0, 114, minimum=105)
        box, approximate = origintextbox.read(
            _title_style(raw, payload),
            head[origintextbox.TRANSPARENCY] if len(head) > origintextbox.TRANSPARENCY else 0,
        )
        for prop, value in box.items():
            patch(gid or owner, prop, value)
        if approximate:
            diagnostics.append("text_appearance")
        for prop in origintextbox.DEFAULTS:
            remember(owner, prop, payload, header_span, "text_box")
        # An ink written inside the text wins over the header, so it is edited there.
        if "color" in style or re.search(rb"\\c[1-9][0-9]*\(", raw[slice(*payload)]):
            remember(owner, "color", payload, None, "text_format")
        else:
            remember(owner, "color", header_span, color_fields[name], "text_color")
        for prop in ("fontsize", "weight", "style", "fontfamily", "rotation"):
            remember(owner, prop, payload, None, "text_format")

    text_runs = {}

    def preview_caption(native, gid):
        # Preserve the original UTF-8 span and use an ordinary editable text override.
        note = gid.startswith("fig.texts_")
        preview = note and origintext.scripted_caption(native)
        # A note the reader above refuses (``Na\+(+)``) is a formula too, unless its
        # runs are styled apart.
        if reader.native_title_formulas and not preview:
            if not (note and origintext.has_styles(native)):
                preview = origintext.formula_caption(native, len(curves))
        preview = preview or origintext.inline_caption(native, len(curves))
        source = native
        if not note and reader.native_title_formulas and preview:
            # A script no formula took shows as a character or a bare mark.
            if origintext.unstated_scripts(native, preview.text):
                diagnostics.append("text_appearance")
        if not preview:
            diagnostics.append("text_appearance")
            if not (note and reader.native_note_lines and origintext.has_commands(native)):
                return None
            # A note opens with the words of the commands it cannot read, never
            # with the commands. The native string stays as saved.
            source, preview = origintext.readable_preview(native, len(curves))
        runs = None
        if reader.native_note_lines:
            runs = origintext.inline_runs(source, len(curves), scripted=note)
        if runs and "\n".join("".join(r["text"] for r in line) for line in runs[0]) != preview.text:
            runs = None
        mixed = origintext.has_styles(source) and (
            runs is None or origintext.needs_runs(runs[0], preview.style)
        )
        if mixed and note and runs:
            # Emphasis that every run shares belongs to the whole note, so an edit
            # of the note's weight or style shows.
            shared = {k: v for k, v in preview.style.items() if k in ("weight", "style")}
            lines = [
                [{k: v for k, v in run.items() if shared.get(k) != v} for run in line]
                for line in runs[0]
            ]
            text_runs[gid] = dict(lines=lines, follow=all(len(line) <= 1 for line in lines))
        elif mixed or runs is None:
            # Titles are not drawn run by run; the notice says the styles are incomplete.
            diagnostics.append("text_appearance")
        patch(gid, "text", preview.text)
        return preview

    def read_label(native, gid, nominal=None):
        try:
            return origintext.parse(native)
        except OriginFormatError:
            if preview := preview_caption(native, gid):
                # Keep the literal caption in the binding. A shared size
                # applies to every visible run, including Greek symbols.
                if nominal is None:
                    return origintext.Label(
                        native, preview.span, preview.style, preview.percentages
                    )
                if preview.percentages:
                    try:
                        patch(gid, "fontsize", preview.fontsize(nominal))
                    except OriginFormatError:
                        pass  # The label already reports partial formatting.
                return origintext.Label(native, preview.span, preview.style, ())
            return origintext.Label(native, (0, len(native.encode())), {}, ())

    layer_title_anchor = anchors_by_name.get("_TITLE")
    centered_layer_title = layer_title_anchor and layer_title_anchor[0] == 14

    def display_family(family, *, bottom_axis=False):
        # These page modes use the inherited page font for labels and ticks.
        return (
            origintext.INHERITED_FAMILY
            if (
                quartiles
                or horizontal_quartiles
                or horizontal_distributions
                or row_profiles
                or grouped_intervals
                or y_category_key
                or scale_owners
                or centered_layer_title
                or triangular_contour
                or distribution
                or polar_matrix
                or waterfall
                or bottom_axis
            )
            and family == ""
            else family
        )

    def point_size(value):
        if value > 0:
            return value
        diagnostics.append("text_appearance")
        return origintext.INHERITED_SIZE_PT

    worksheet_columns = None

    def worksheet_cell(owner, selector):
        # @WT counts physical worksheet columns, including columns outside the plot.
        nonlocal worksheet_columns
        if worksheet_columns is None:
            worksheet_columns = origintext.worksheet_columns(records)
        key = origintext.worksheet_column(worksheet_columns, owner, selector)
        return labels(key)[1]

    cartesian_captions = reader.native_cartesian_captions and not (
        spatial
        or ternary
        or polar
        or waterfall
        or reader.legacy_captions
        or reader.legacy_caption_mode
    )
    axis_label_links = {}
    automatic_titles = set()
    group_tick_links = {}

    def caption(
        gid, native, record, span, *, automatic_y_plot=None, legend_link=None, multiline=False
    ):
        # A run that cannot be drawn (underline) must not leave the formula on screen.
        bare = _unwrapped(native)
        if bare != native and re.fullmatch(r"%\([^()]*\)", bare):
            native = bare
            diagnostics.append("axis_format")
        # 用户在自动代号前后加字时，存回保留代号；重读照原样认这个代号。
        token = {"axes_0.xlabel": "%(?X)", "axes_0.ylabel": "%(?Y)"}.get(gid)
        sole = token if token and token in native and native.count("%(") == 1 else None
        implicit_x = (
            "%(?X)" in (native, sole)
            and gid in ("axes_0.xlabel", "axes_0.ylabel")
            and bool(curves)
            and curves[0][1] is None
        )
        if default_titles and sole:
            word = "X Axis Title" if gid == "axes_0.xlabel" else "Y Axis Title"
            displayed = native.replace(sole, word)
        elif (
            sample_group and sample_group.title and (gid, native) == ("axes_0.xlabel", "%(?Y,@LH0)")
        ):
            displayed = sample_group.title
        elif implicit_x and curves[0][0][76] in (206, 219):
            # Sample/box and distribution plots use ordinal rows. Even when
            # a later overlay has an X column, Viewer preserves this literal.
            displayed = native.replace("%(?X)", "% (?X)")
            if not sample_titles and any(c[1] is not None for c in curves[1:]):
                diagnostics.append("caption_defaults")
        else:
            caption_curves = (
                curves[:1]
                if row_profiles and not paired_profiles and native == "%(?Y)"
                else [opju.plot_columns(plot[0], ids)]
                if network
                else ([(plot[0], None, None, 0, 0), *matrix_overlays] if matrix_cells else curves)
            )
            options = dict(
                matrix_y=matrix_y,
                worksheet_cell=worksheet_cell,
                parameters=parameters,
                automatic_y_plot=automatic_y_plot,
                column_ids=ids,
                automatic_x_column=interval_tick_key if gid == "axes_0.ylabel" else None,
                concealed=concealed if caption_curves is curves else (),
                named=captioned if caption_curves is curves else None,
            )
            axis_link = (
                {}
                if (cartesian_captions or (worksheet_titles and waterfall))
                and gid in ("axes_0.xlabel", "axes_0.ylabel", "axes_1.ylabel")
                else None
            )
            displayed = _caption(
                native,
                caption_curves,
                labels,
                header,
                custom_format,
                diagnostics,
                caption_layer=caption_layer,
                caption_plots=caption_plots,
                worksheet_link=axis_link if axis_link is not None else legend_link,
                first_plot_title=axis_link is not None
                and worksheet_titles
                and (sample_titles or stack_titles),
                **options,
            )
            if axis_link:
                axis_label_links[gid] = axis_link
                reference = _COLUMN_REF.fullmatch(native)
                if (
                    reference
                    and reference[2] == "?"
                    and reference[3].lower() == gid.split(".")[1][0]
                    and not (reference[3].upper() == "Y" and automatic_y_plot is not None)
                    and not options["automatic_x_column"]
                ):
                    automatic_titles.add(gid)
            if layout is not None and displayed != native and prior_format != custom_format:
                previous = _caption(
                    native,
                    caption_curves,
                    labels,
                    header,
                    prior_format,
                    [],
                    caption_layer=caption_layer,
                    caption_plots=caption_plots,
                    **options,
                )
                if previous != displayed:
                    layout.setdefault("page_template_captions", {})[gid] = (previous, displayed)
            if (
                layout is not None
                and displayed != native
                and any(m[5] and not m[5].isdigit() for m in _COLUMN_REF.finditer(native))
            ):
                # An older reader left the entire caption literal if any @WT used a name.
                layout.setdefault("named_column_captions", {})[gid] = (native, displayed)
            elif caption_plots is not None and any(m[1] for m in _COLUMN_REF.finditer(native)):
                # Prior workspaces interpreted 1.n in the local layer and left
                # other layer references verbatim. Retain today's native binding.
                previous = _caption(
                    native, caption_curves, labels, header, prior_format, [], **options
                )
                if previous != displayed and layout is not None:
                    layout.setdefault("cross_layer_captions", {})[gid] = (previous, displayed)
        if layout is not None and implicit_x and displayed != native:
            previous = (native,)
            if (
                (quartiles or row_profiles or distribution)
                and gid == "axes_0.xlabel"
                and all(c[1] is None for c in curves)
            ):
                previous = (native, "")
            layout.setdefault("unbound_titles", {})[gid.split(".")[1]] = (previous, displayed)
        if multiline:
            native = native.replace("\r\n", "\n")
            displayed = displayed.replace("\r\n", "\n")
        displayed = origintext.display_caption(displayed, diagnostics)
        if displayed != native:
            remember(gid, "text", record, (span, displayed), "linked_text")
        else:
            remember(gid, "text", record, span, "text")
        if reader.legacy_caption_mode and layout is not None:
            if reader.legacy_caption_mode != "flat_templates" and gid in layout.get(
                "named_column_captions", {}
            ):
                return native
            if reader.legacy_caption_mode == "local_layers" and gid in layout.get(
                "cross_layer_captions", {}
            ):
                return layout["cross_layer_captions"][gid][0]
            if gid in layout.get("page_template_captions", {}):
                return layout["page_template_captions"][gid][0]
        return native if reader.legacy_captions else displayed

    viewport = page_size
    if ternary:
        # The displayed triangle shares the layer's bottom edge, but occupies
        # only part of its height. Keep the same ratio as the scale attachment.
        viewport = (*viewport, frame_rect[3] / triangle[3])
    elif waterfall:
        viewport = (*viewport, 1, waterfall.x_fraction, waterfall.y_fraction)
    remember("axes_0", "position", layer_record, viewport, "viewport")
    gridlines, grid_frames = {}, {}
    if component_grid:
        if cyclic:
            ax["direction_arrows"] = originternary.direction_arrows(
                raw, headers, stop, component_grid, heads, remember
            )
        scales = [("x", 0, layer, 15, layer_record), ("y", 6, layer, 58, layer_record)]
        if reader.native_base_ticks:
            scales.append(("z", 12, z_scale, 0, z_record))
        for dim, group, scale, offset, span in scales:
            for frame, level in zip(
                component_grid[group : group + 2], ("minor", "major"), strict=True
            ):
                pen = originaxisstyle.grid_pen(
                    memoryview(raw)[frame[1] : frame[2]], 1, visibility_mask=64
                )
                if pen is not None:
                    key = dim + "_" + level
                    gridlines[key] = pen
                    grid_frames[key] = frame
            minor = offset + 40
            ax.setdefault("linear_ticks", {})[dim] = dict(
                max_intervals=128, minor_count=scale[minor]
            )
            gid = "axes_0." + dim + "ticks"
            patch(gid, "major_mode", "step")
            patch(gid, "major_step", struct.unpack_from("<d", scale, offset + 16)[0])
            patch(gid, "minor_visible", bool(scale[minor]))
            remember(
                gid, "major_step", span, offset + 16, "component_step" if dim == "z" else "step"
            )
            remember(
                gid,
                "minor_visible",
                span,
                minor,
                "component_minor" if dim == "z" else "subdivisions_visible",
            )
            if dim == "x" and not cyclic:
                continue
            side = 2 if cyclic and dim != "y" else 4
            _, label_start, label_end = component_grid[group + side]
            _, pen_start, pen_end = component_grid[group + side + 1]
            label = opju.sparse(memoryview(raw)[label_start:label_end], 0, 366)
            edge = opju.sparse(memoryview(raw)[pen_start:pen_end], 0, 366)
            near = dim != "y" or x_vertex == "left"
            if not near:
                ax["y_axis_side"] = "right"
            arm = opju.uint16(edge, 74) / 10
            size = opju.uint16(label, 21)
            for level, shift in (("major", 4), ("minor", 6)):
                direction = (edge[37] >> shift) & 3
                draw = ("out", "in", "out", "inout")[direction]
                ax.setdefault("tick_marks", {})[dim + "_" + level] = dict(
                    near=bool(direction and near),
                    far=bool(direction and not near),
                    direction=draw,
                    width=opju.uint16(edge, 21) / 500,
                    color=opju.color(edge, 362),
                    length=arm * chartmodel.tick_mark_arms(draw) * (1 if level == "major" else 0.5),
                )
            patch(gid, "fontsize", size)
            if cyclic and (
                opju.uint16(label, 35)
                or not size
                or label[19:21] != bytes(2)
                or (label[37], label[38] & 63 if label[37] == 128 else None)
                not in originaxisstyle.tick_formats(False)
            ):
                raise OriginFormatError("Unsupported ternary tick format")
            if reader.native_base_ticks:
                span = label_start, label_end
                # These two edge records use the page font on the verified template.
                # A Cartesian tick font ID alone does not change the native drawing.
                if label[17:19] != bytes(2) or label[23:25] not in (bytes(2), b"\xff\xff"):
                    diagnostics.append("text_appearance")
                for prop in originaxisstyle.TICK_FACE:
                    remember(gid, prop, span, originaxisstyle.TICK_FACE_OFFSET, "tick_" + prop)
                for prop, value in originaxisstyle.tick_face(label).items():
                    patch(gid, prop, value)
            patch(gid, "fontfamily", "Times New Roman" if cyclic else origintext.INHERITED_FAMILY)
            if label[362:366] != opju.AUTO_COLOR:
                patch(gid, "color", opju.color(label, 362))
            elif not cyclic:
                patch(gid, "color", opju.color(edge, 362))
            remember(gid, "color", (label_start, label_end), 362, "color")
            fmt = originaxisstyle.tick_formats(False)[
                label[37], label[38] & 63 if label[37] == 128 else None
            ]
            if fmt != "decimal":
                patch(gid, "format", fmt)
            remember(
                gid, "format", (label_start, label_end), (False, [], fmt), "tick_number_format"
            )
            remember(gid, "fontsize", (label_start, label_end), 21, "integer_points")
    cell_axes = {} if grouped else None
    if grouped and matrix_coordinates:
        cell_axes["tick_sources"] = matrix_coordinates["tick_sources"]
        cell_axes["plain_frame"] = matrix_coordinates.get("plain_frame", False)
        cell_axes["layer_scale"] = matrix_coordinates.get("layer_scale", 1)
    # Origin scales a grouped matrix's pens by the layer factor; cell pens and
    # the enclosing frame come from the same layer.
    pen_scale = 1
    if grouped and reader.native_cell_strokes and not matrix_coordinates.get("plain_frame"):
        pen_scale = native_scale
        if not math.isfinite(pen_scale) or not 0 < pen_scale <= 100:
            raise OriginFormatError("Invalid matrix layer scale")
        cell_axes["pen_scale"] = pen_scale
    axis_frames = []
    axis_breaks = {}
    bridge_axis = None
    panel_column = None
    if not spatial and plot_type == 203 and layer[186] == 16:
        bridge_axis = originaxisstyle.read(
            raw,
            start,
            stop,
            linestyles=LINESTYLES,
            breaks=axis_breaks,
            named=reader.native_layer_names,
        )
        if originbridge.panel_column(raw, bridge_axis, "y", records) is not None:
            raise OriginFormatError("Unsupported vertical bridge panels")
        panel_column = originbridge.panel_column(raw, bridge_axis, "x", records)
    mirrored = set()
    secondary = {}
    # Split axes whose far edge carries marks only; the near labels stay the primary row.
    split_marks = set()
    right_y = (
        reader.native_far_axes
        and layer[103] == 6
        and opju.uint16(layer, 171) == 1
        and (linked_xy or plot_type == 213 and bool(plot[0][425] & 0x60))
    )
    # Flat XY lines, symbols, columns and boxes share nominal axis pens and type.
    # Page coordinates are already physical. Other projections can carry a
    # cached scale (e.g. a triangulation) unrelated to the displayed axes.
    column_text_scale = 1
    curve_scale = 1
    axis_scale = projection_scale
    if plot_type in (200, 201, 202, 203, 206) and not (
        coordinate_system or grouped or exchange_axes or waterfall
    ):
        if not math.isfinite(native_scale) or not 0 < native_scale <= 100:
            raise OriginFormatError("Invalid Cartesian layer scale")
        if plot_type == 203:
            column_text_scale = native_scale
        if plot_type in (200, 201, 202):
            curve_scale = native_scale
        if reader.native_cartesian_scale:
            axis_scale = native_scale
        if layout is not None and native_scale != 1:
            layout["cartesian_scale"] = native_scale
    axis_text_scale = matrix_coordinates.get(
        "layer_scale", column_text_scale if column_text_scale != 1 else axis_scale
    )
    tick_text_scale = polar_scale if polar_scale != 1 else axis_text_scale
    radar_rulers = radar and reader.native_angular_rim
    label_shifts: dict = {}
    formats = (
        {}
        if ternary or spatial
        else _axis_format(
            raw,
            start,
            stop,
            remember,
            gridlines,
            grid_frames,
            cell_axes,
            axis_frames,
            diagnostics,
            label_shifts=label_shifts,
            exchange=exchange_axes,
            far_label_axes=("x",)
            if grouped_bars or horizontal_distributions or radar_rulers
            else (),
            panel_x=reader.native_panel_layout and panel_column is not None,
            right_y=right_y,
            mirrored=mirrored if reader.native_far_axes and not polar else None,
            polar=polar,
            layer_scale=polar_scale if polar_scale != 1 else axis_scale,
            text_scale=tick_text_scale,
            stored_frames=depth_frames[0] + depth_frames[1] if depth_frames else None,
        )
    )
    if label_shifts and not polar:
        ax["tick_label_shift"] = label_shifts
    if right_y and "y" in formats:
        _, near, far, _, _, _, sides, *_ = formats["y"]
        # The visible tick row owns the side. If the user hid both label
        # rows, retain the side which still owns the drawn axis line.
        right_y = sides == (False, True) or (not any(sides) and far and not near)
    else:
        right_y = False
    if right_y:
        ax["y_axis_side"] = "right"
    if (
        exchange_axes
        and not (horizontal_bars or grouped_intervals or arrow_rows)
        and (
            tick_strings
            or tick_columns
            or formats.get("y", (None,))[-1] != 6
            or formats.get("x", (None,))[-1] != 0
        )
    ):
        raise OriginFormatError("Unsupported horizontal box tick sources")
    row_tick_source = None
    row_plots = set()
    category_key = row_label_key = y_category_key = None
    interval_tick_key = None
    if grouped_intervals:
        if formats.get("y", (None,))[-1] != 1:
            raise OriginFormatError("Unsupported grouped interval header")
        _, begin, end = axis_frames[8]
        interval_tick_key = ids.get(opju.uint16(opju.sparse(raw[begin:end], 0, 38), 35))
    if matrix is None:
        label_type = formats.get("x", (None,))[-1]
        if label_type in (1, 10):
            _, begin, end = axis_frames[2]
            label = opju.sparse(memoryview(raw)[begin:end], 0, 38)
            row_tick_source = opju.uint16(label, 35)
            row_label_key = ids.get(row_tick_source)
        if arrow_rows:
            if (
                label_type != 0
                or formats.get("y", (None,))[-1] != 1
                or tick_columns
                or tick_strings
            ):
                raise OriginFormatError("Unresolved next-plot worksheet row axis")
            _, begin, end = axis_frames[8]
            row_tick_source = opju.uint16(opju.sparse(raw, begin, 37), 35)
            row_label_key = ids.get(row_tick_source)
            if row_label_key not in records:
                raise OriginFormatError("Unresolved next-plot row labels")
        if label_type == 10:
            category_key = row_label_key
            if (
                category_key is None
                or (layer[56] and not radial_bubbles)
                or tick_columns.get("x") in records
            ):
                raise OriginFormatError("Unresolved categorical X axis")
            # The category axis may retain a deleted custom-tick source from its template.
            tick_columns.pop("x", None)
        if formats.get("y", (None,))[-1] == 10:
            _, begin, end = axis_frames[8]
            y_category_key = ids.get(
                opju.uint16(opju.sparse(memoryview(raw)[begin:end], 0, 38), 35)
            )
            if (
                not y_category_key
                or not horizontal_bars
                and (
                    not category_key
                    or (layer[98] and not radial_bubbles)
                    or tick_columns.get("y") in records
                )
            ):
                raise OriginFormatError("Unresolved categorical Y axis")
            tick_columns.pop("y", None)
        if horizontal_bars and (not y_category_key or formats.get("x", (None,))[-1] != 0):
            raise OriginFormatError("Unresolved horizontal bar category or scale")
        if spatial_bars and row_label_key is None:
            # An XYY group can use an ordinary text worksheet column as row labels.
            # Resolve its own string pool lazily; mixed numeric columns remain numeric.
            key = ids.get(opju.uint16(plot[0], 35))
            if key in records and records[key].text_table:
                spatial_categories.add(key)
            elif key in records and records[key].width == 10:
                row_label_key = key
        if radar:
            row_label_key = spoke_key
            category_key = None
        if radial_bubbles:
            if (
                not category_key
                or not y_category_key
                or (category_key, y_category_key) != opju.plot_columns(plot[0], ids)[1:3]
            ):
                raise OriginFormatError("Unresolved categorical polar worksheet")
            row_label_key = category_key
        if matrix_xyz:
            if next(plots, None) is not None:
                raise OriginFormatError("Unresolved matrix column plot sources")
            key, heights, cell_grid, matrix_titles = originmatrix.column_grid(
                raw, plot, records, stop
            )
            columns = {key: heights}
            curves = [(plot[0], None, key, 0, len(heights))]
            curve_locations.append(plot[1:])
        elif empty_cartesian or network:
            curves, columns = [], {}
        else:
            curves, columns = origincolumns.read_curves(
                raw,
                chain([plot], plots) if plot is not None else (),
                ids,
                records,
                locations=curve_locations,
                category_key=category_key,
                row_label_key=row_label_key,
                y_category_key=y_category_key,
                implicit_floating_rows=grouped_intervals,
                grouped_bars=grouped_bars,
                spatial_categories=spatial_categories,
            )
        # A plot the file hides is read as a shown one, and hidden afterwards.
        concealable = HIDDEN_PLOT_BYTES
        if not reader.native_hidden_heads:
            # The older reading knew the switch of an ordinary plot only.
            concealable = frozenset({0x20, 0x21})
        for index, (r, *rest) in enumerate(curves):
            if r[38] in concealable:
                concealed.add(index + 1)
                curves[index] = (bytes(r[:38]) + bytes([r[38] | 0x40]) + bytes(r[39:]), *rest)
        # A floating pair is drawn from its second plot: without it Origin draws
        # nothing, and without the first only an automatic title can change.
        floating = len(curves) == 2 and all(r[76] == 207 for r, *_ in curves)
        whole_hidden = False
        if floating and reader.native_hidden_heads:
            whole_hidden = 2 in concealed
            if concealed == {1} and spatial:
                diagnostics.append("caption_defaults")
            concealed.clear()
        if radar and (
            spoke_key not in columns
            or len(columns[spoke_key]) != struct.unpack_from("<d", layer, 23)[0] - 1
        ):
            raise OriginFormatError("Unresolved radar angular range for worksheet rows")
        if (
            label_type == 1
            and not (spatial or polar or exchange_axes or layer[56])
            and all(r[76] in (200, 201, 202, 203) and not r[6] & 48 for r, *_ in curves)
        ):
            row_plots = {
                i
                for i, (r, x, *_) in enumerate(curves, 1)
                if origingroupstyle.uses_row_positions(r, x, row_label_key)
            }
            if not reader.native_row_positions and row_plots:
                if layout is not None:
                    layout["archived_row_positions"] = True
                row_plots.clear()
        if row_label_key is not None and any(
            isinstance(v, str) for v in columns.get(row_label_key, [])
        ):
            if not all(isinstance(v, str) and v for v in columns[row_label_key]):
                raise OriginFormatError("Unresolved mixed numeric and text plot labels")
            if (
                label_type == 1
                and not radar
                and not row_plots
                and not all(
                    r[76] in (203, 213) and x == row_label_key and y != x and r[6] & 48
                    for r, x, y, *_ in curves
                )
            ):
                raise OriginFormatError("Unresolved row-indexed column placement")
        else:
            row_label_key = None
    if grouped:
        if not formats:
            raise OriginFormatError("Unresolved grouped heatmap axes")
        if "outline" in cell_axes:
            ax["frame_stroke"] = cell_axes["outline"]
    if gridlines and (reader.hidden_grids or any(g["visible"] for g in gridlines.values())):
        ax["gridlines"] = gridlines
        # Origin measures grid dashes on the page grid, not in pen widths.
        planar = not waterfall and (radial_bubbles or not (polar or spatial))
        # 图层开关“网格线画在数据之上”（Grid on Top of Data）：置位 0x04。
        on_top = planar and not radial_bubbles and not coordinate_system and layer[104] & 4
        if on_top and reader.native_grid_on_top:
            ax["grid_on_top"] = True
        # A waterfall floor takes the page pen only where a dashed grid is actually drawn.
        floor_dashes = (
            waterfall
            and reader.native_waterfall_planes
            and any(g["visible"] and g["linestyle"] != "-" for g in gridlines.values())
        )
        if floor_dashes or planar and any(g["linestyle"] != "-" for g in gridlines.values()):
            ax["grid_dash_stroke"] = originaxisstyle.grid_dash_pen(unit)
    if layout is not None:
        layout["grid_frames"] = grid_frames
        layout["grid_scale"] = axis_scale
        layout["axis_frames"] = component_grid or axis_frames
    labeled_pairs = paired_profiles and len(curves) > 2
    row_labels = []
    scale_owners, profile_leader = [], None
    if paired_profiles and not labeled_pairs:
        scale_owners, profile_leader = originprofiles.paired_axes(raw, curve_locations, stop)
    # Ordinal samples use the first physical Y column even when its title
    # runs horizontally or a later scatter overlay has a separate X source.
    worksheet_titles = reader.native_worksheet_titles and not (
        reader.legacy_captions or reader.legacy_caption_mode
    )
    sample_titles = bool(curves) and curves[0][0][76] == 206 and curves[0][1] is None
    stack_titles = bool(curves) and all(curve[0][76] == 213 for curve in curves)
    if any(r[76] == 213 for r, *_ in curves):
        if not stack_titles:
            raise OriginFormatError("Unsupported mixed stacked column layout")
        scale_owners = origingroupstyle.column_scale_owners(raw, curve_locations, stop)
        if scale_owners and (
            not category_key
            or not reader.native_far_axes
            or exchange_axes
            or polar
            or len(layer) <= 254
            or layer[251] != 0x42
            or not layer[104] & 32
            or not layer[254] & 64
        ):
            raise OriginFormatError("Unsupported double Y stacked column layout")
    cartesian = None
    has_native_means = False
    independent_edges = {}
    bound_spines = set()
    curve_side = (
        ax.get("y_axis_side", "left")
        if linked_pair and len(curves) == 1 and plot_type in (200, 202) and not coordinate_system
        else None
    )
    mark_lengths = {}

    def bind_tick_inks(model_axis, dim, gid, label_slot=None, *, default_side="near"):
        borders = {"x": {"near": "bottom", "far": "top"}, "y": {"near": "left", "far": "right"}}
        sides = borders[dim]
        if label_slot is not None:
            side, frame = label_slot
            border = sides[side]
            _, a, z = frame
            label = opju.sparse(memoryview(raw)[a:z], 0, 366, minimum=80)
            if label[362:366] == originaxisstyle.INHERITED_INK:
                if border in bound_spines:
                    model_axis.setdefault("tick_label_spines", {})[dim] = border
                    remember(gid, "color", (a, z), (362, border), "tick_label_ink")
                else:
                    diagnostics.append("axis_format")
        for level, prop in (("major", "mark_color"), ("minor", "minor_mark_color")):
            mark = model_axis.get("tick_marks", {}).get(dim + "_" + level)
            if mark is None or (mark["near"] and mark["far"]):
                continue
            side = next((side for side in sides if mark[side]), default_side)
            pen = cartesian.edges.get((dim, side)) if cartesian else None
            if not isinstance(pen, originaxisstyle.Edge):
                continue
            try:
                color = pen.tick_color(level)
            except OriginFormatError:
                diagnostics.append("axis_format")
                continue
            if color is None:
                continue
            if color == "spine" and sides[side] not in bound_spines:
                diagnostics.append("axis_format")
                continue
            mark["color"] = color
            remember(
                gid,
                prop,
                (cartesian.start, cartesian.end),
                (dim, side, level, color),
                "edge_tick_ink",
            )

    if polar:
        if len(formats) != 2:
            raise OriginFormatError("Unresolved polar tick formats")
        remember("axes:axis", "ylim", layer_record, 58, "limits")
        radar_rulers = radar_rulers and originpolar.radar_rulers(
            raw, layer, axis_frames, ax, unit, _TICK_LABEL_ARMS, remember, patch
        )
        if radar_rulers:
            step = ax["polar"]["radial_step"]
            patch("axes_0.yticks", "major_mode", "step" if step else "auto")
            if step:
                patch("axes_0.yticks", "major_step", step)
            remember(
                "axes_0.yticks", "major_mode", layer_record, (88, 74, step), "radial_tick_mode"
            )
            remember("axes_0.yticks", "major_step", layer_record, 74, "step")
        elif radar and not ax["polar"]["radial_step"]:
            raise OriginFormatError("Unresolved automatic radar scale")
        if radial_bubbles and reader.native_polar_scale:
            near, far = (originmarks.read_frame(raw, axis_frames[i]) for i in (3, 5))
            _, begin, end = axis_frames[5]
            if rim := originpolar.category_rim(near, far, raw[begin:end], polar_scale):
                ax["polar"]["category_rim"] = rim
        for dim, fmt in formats.items():
            gid = "axes_0." + dim + "ticks"
            font, _, _, _, _, rotation, sides, (ink, family, face), label_type = fmt
            if polar_matrix:
                expected = (7, -1234.7, (False, True)) if dim == "x" else (0, 0, (False, False))
                if dim == "x":
                    _, begin, end = axis_frames[4]
                    label = opju.sparse(raw[begin:end], 0, 38)
                    key = ids.get(opju.uint16(label, 35))
                    if key not in records:
                        raise OriginFormatError("Unresolved matrix sector label column")
                    row_label_key = key
                    near, far = (originmarks.read_frame(raw, axis_frames[i]) for i in (3, 5))
                    placement = originmarks.read(near, far)
                    if not placement or near[38] or not far[38]:
                        raise OriginFormatError("Unresolved polar matrix rim")
                    marks, length = placement
                    _, pen_start, pen_end = axis_frames[5]
                    ax["polar"]["rim_color"] = opju.color(
                        opju.sparse(raw[pen_start:pen_end], 0, 366), 362
                    )
                    ax["tick_marks"] = {
                        "x_major": dict(
                            **marks["major"], length=length, width=opju.uint16(far, 21) / 500
                        )
                    }
                    remember(gid, "length", (pen_start, pen_end), 74, "tenth_points")
            elif radial_bubbles:
                expected = (
                    (10, -1234.7, (False, True)) if dim == "x" else (10, -1234.5, (False, False))
                )
            else:
                expected = (
                    int(radar and dim == "x"),
                    0,
                    (False, True) if dim == "x" else (True, False),
                )
            if radar_rulers and not any(sides):
                expected = (*expected[:2], sides)
            if (label_type, rotation, sides) != expected:
                raise OriginFormatError("Unsupported polar label format")
            patch(gid, "fontsize", origintext.page_points(point_size(font), polar_scale))
            for prop, value in face.items():
                patch(gid, prop, value)
            if family := display_family(family, bottom_axis=radar_rulers):
                patch(gid, "fontfamily", family)
            if ink and ink != "#000000":
                patch(gid, "color", ink)
        if not radar_rulers:
            diagnostics.append("axis_format")
    if axis_frames and not (grouped or polar):
        # The layer frame fills only edges without a drawn axis. Origin uses
        # the bottom axis pen for every such edge, including top and right.
        if reader.native_frame:
            ax["frame_stroke"] = {
                "follow_spine": "left" if grouped_intervals else "bottom",
                "visible": bool(layer[138] & 8),
            }
            remember("axes:axis", "frame_visible", layer_record, 138, "frame_visible")
        if layout is not None and not reader.native_frame:
            layout["legacy_frame"] = (layer_record, bool(layer[138] & 8))
        # A matrix frame still owns its mirrored strokes when the entire
        # spectrum annotation has been removed from the page.
        mirror_pens = (
            triangular_contour or horizontal_distributions or matrix_image or matrix_heatmap
        )

        def copies_opposite(off):
            """Whether an edge without an axis of its own is drawn as the other edge's mirror."""
            # A mirrored axis draws the opposite edge even without a layer frame. A replayed
            # chart that never showed one keeps the pages that already drew theirs.
            return mirror_pens or bool(reader.native_opposite_lines and layer[off + 30] & 64)

        x_scale, y_scale = (58, 15) if exchange_axes else (15, 58)
        # Origin's Reverse switch mirrors the whole layer, so the other axis
        # crosses to the opposite edge. These pages draw it where it was saved:
        # open them only when both edges would look alike.
        if not (mirror_pens or exchange_axes or anchored or matrix_coordinates or cell_axes):
            for offset, frames in ((58, (2, 3, 4, 5)), (15, (8, 9, 10, 11))):
                if not layer[offset + 30] & 8:
                    continue
                near_label, near, far_label, far = (
                    originmarks.read_frame(raw, axis_frames[i]) for i in frames
                )
                # A matrix bubble chart labelled only on the far side is already
                # drawn where the mirrored layer puts those labels.
                if header[69:77] == b"MatrixBu" and not near_label[38] & 64:
                    continue
                if (near[38] != far[38]) or (near_label[38] ^ far_label[38]) & 64:
                    raise OriginFormatError("Unresolved axis placement on a reversed layer")
        for side, index, off in (
            ("bottom", 3, x_scale),
            ("top", 5, x_scale),
            ("left", 9, y_scale),
            ("right", 11, y_scale),
        ):
            _, begin, end = axis_frames[index]
            record = memoryview(raw)[begin:end]
            pen = opju.sparse(record, 0, 76)
            prop = "spine_" + side
            remember("axes_0", prop, (begin, end), 38, "axis_edge_visible")
            if not pen[38] and copies_opposite(off):
                opposite = {3: 5, 5: 3, 9: 11, 11: 9}[index]
                mirror = originmarks.read_frame(raw, axis_frames[opposite])
                if mirror[38]:
                    # The opposite pen supplies this line even if the unused
                    # local pen has a different width or colour in the file.
                    _, begin, end = axis_frames[opposite]
                    record = memoryview(raw)[begin:end]
                    pen = mirror
            width = opju.uint16(pen, 21) / 500
            width = (
                width * projection_scale if waterfall else origintext.page_points(width, axis_scale)
            )
            remember(
                "axes_0",
                prop + "_linewidth",
                (begin, end),
                *originaxisstyle.point_field(21, axis_scale, "points"),
            )
            styles = {"linewidth": width}
            ink = opju.sparse(record, 0, 366)[362:366]
            if reader.native_frame and side == curve_side and ink == originaxisstyle.INHERITED_INK:
                ax.setdefault("curve_inks", {})[side] = "plot1"
                bound_spines.add(side)
                remember("axes_0", prop + "_color", (begin, end), 362, "series_axis_ink")
            elif (
                reader.native_frame
                and stack_titles
                and scale_owners
                and ink == originaxisstyle.INHERITED_INK
            ):
                # Each ordinate follows its first column. The two horizontal
                # edges share the primary ordinate's source, even when hidden.
                owner = "right" if side == "right" else ax["id"]
                source = scale_owners.index(owner) + 1
                ax.setdefault("spine_fill_links", {})[side] = dict(series=f"plot{source}", shade=30)
                bound_spines.add(side)
                remember("axes_0", prop + "_color", (begin, end), 362, "series_axis_ink")
            else:
                try:
                    styles["color"] = opju.color(ink, 0)
                    bound_spines.add(side)
                    remember("axes_0", prop + "_color", (begin, end), 362, "color")
                except OriginFormatError:
                    if pen[38] and reader.saved_split_ticks is None:
                        raise OriginFormatError("Unsupported Origin axis color") from None
                    diagnostics.append("axis_format")
            for name, value in styles.items():
                if reader.native_frame or side in bound_sides:
                    patch("axes_0", prop + "_" + name, value)
                elif layout is not None:
                    layout.setdefault("source_spine_styles", {})[prop + "_" + name] = value
        cartesian = bridge_axis or originaxisstyle.read(
            raw,
            start,
            stop,
            linestyles=LINESTYLES,
            breaks=axis_breaks,
            named=reader.native_layer_names,
        )
        has_native_means = bool(cartesian and cartesian.mean_lines)
        if has_native_means and not reader.native_mean_lines:
            # Reproduce the archived inspector while retaining the actual
            # worksheet dependencies when deciding which cells can be cleared.
            cartesian.mean_lines = {}
            if not cartesian.edges:
                cartesian = None
        if exchange_axes and cartesian is not None:
            if cartesian.mean_lines or any(
                edge.independent_scale for edge in cartesian.edges.values()
            ):
                raise OriginFormatError("Unsupported exchanged reference or independent scale")
            cartesian = cartesian.exchange_axes()
        zero_offsets = (("y", 45), ("x", 88)) if exchange_axes else (("x", 45), ("y", 88))
        zero_lines = [dim for dim, offset in zero_offsets if layer[offset] & 0x80]
        independent_edges = cartesian.stroke_fields if cartesian is not None else {}
        if (
            reader.native_axis_lines
            and (not exchange_axes or cartesian is not None)
            and (zero_lines or independent_edges)
        ):
            ax["zero_lines"] = zero_lines
        if layout is not None:
            layout["cartesian"] = cartesian
        for dimension, index in (("x", 0), ("y", 6)):
            frames = (axis_frames[index + 3], axis_frames[index + 5])
            near, far = (originmarks.read_frame(raw, frame) for frame in frames)
            if reader.native_panel_layout and dimension == "x" and panel_column:
                far = bytes(76)
            placement = originmarks.read(near, far)
            if (
                reader.native_far_axes
                and not exchange_axes
                and not layer[56 if dimension == "x" else 99]
            ):
                # Keep an existing far tick row when its labels are hidden. A bare
                # spine (neither marks nor text) does not own a second tick group.
                keep_hidden = auto_top and dimension == "x" and bool(far[38] and far[37] >> 4)
                independent_y = bool(scale_owners) and dimension == "y"
                # One tick group also shares its stroke widths and minor length.
                if reader.saved_split_ticks is None:
                    apart = placement is None or _edges_disagree(
                        cartesian, dimension, placement[0], near, far
                    )
                else:
                    apart = dimension in reader.saved_split_ticks
                pair = [
                    originaxisstyle.numeric_edge(
                        raw,
                        axis_frames[index + n],
                        include_hidden=keep_hidden or independent_y or apart,
                    )
                    for n in (2, 4)
                ]
                if all(pair) and (
                    independent_y or apart or placement is None or dimension not in mirrored
                ):
                    edge_gid = f"axes_{len(secondary) + 1}.{dimension}ticks"
                    groups, minor_ratio = _split_tick_edges(
                        dimension,
                        edge_gid,
                        axis_frames[index : index + 6],
                        near,
                        far,
                        pair,
                        cartesian,
                        patch,
                        remember,
                        diagnostics,
                        linked_lengths=reader.native_edge_lengths,
                        scale=axis_scale,
                    )
                    if minor_ratio is not None:
                        ax.setdefault("secondary_minor_tick_length_ratio", {})[dimension] = (
                            minor_ratio
                        )
                    secondary[dimension] = pair[0][1]
                    ax.setdefault("secondary_ticks", {})[dimension] = groups
                    placement = originmarks.read(near, bytes(76))
                    mirrored.discard(dimension)
                    if not far[38] & 64:
                        split_marks.add(dimension)
            if (
                placement is None
                and dimension == "x"
                and panel_column
                and not reader.native_panel_layout
            ):
                # A panel opened before bridge guides were read replays as it was saved.
                diagnostics.append("axis_format")
                continue
            if placement is None and reader.saved_split_ticks is not None:
                diagnostics.append("axis_format")
                continue
            if placement is None:
                # Both edges of one tick group share a direction and an arm length.
                # Keeping library defaults would silently drop the saved marks.
                raise OriginFormatError("Unsupported Origin tick marks")
            if layout is not None and dimension not in secondary:
                layout.setdefault("tick_mark_frames", {})[dimension] = frames
            marks, arm_length = placement
            if limits := axis_breaks.get(dimension):
                # Break marks on a bare spine retain that edge's own tick arm.
                linked = originmarks.length_sides(marks)
                for side, record in (("near", near), ("far", far)):
                    if side not in linked:
                        limits[side + "_arm_pt"] = origintext.page_points(
                            opju.uint16(record, 74) / 10, axis_scale
                        )
            if cartesian is not None:
                for side in ("near", "far"):
                    edge = cartesian.edges.get((dimension, side))
                    if ticks := getattr(edge, "named_ticks", ()):
                        if (
                            side == "near"
                            and not layer[56 if (dimension == "x") != exchange_axes else 99]
                        ):
                            ax.setdefault("named_ticks", {})[dimension] = [
                                {"value": tick.value, "label": tick.label} for tick in ticks
                            ]
                        elif (
                            reader.saved_split_ticks is None
                            and side == "far"
                            and far[38]
                            and (far[38] & 64 or far[37] >> 4)
                        ):
                            raise OriginFormatError("Unsupported far-side named ticks")
                        else:
                            diagnostics.append("axis_format")
            widths, fixed_minor, conflicts = (
                ({}, None, set())
                if cartesian is None or not cartesian.edges
                else cartesian.group_styles(dimension, marks, near, far)
            )
            if conflicts:
                if (
                    reader.saved_split_ticks is None
                    and dimension not in secondary
                    and _edges_disagree(cartesian, dimension, marks, near, far)
                ):
                    raise OriginFormatError("Unsupported Origin tick styles")
                diagnostics.append("axis_format")
                if layout is not None:
                    layout.setdefault("unshared_tick_styles", set()).update(
                        (dimension, prop) for prop in conflicts
                    )
            if cartesian is None or not cartesian.edges:
                # 没有轴对象的图层（多见于右轴），刻度线与轴线同用边框记录里的笔宽。
                widths.update(_frame_tick_widths(marks, near, far))
            if reader.native_tick_marks:
                mark_lengths[dimension] = arm_length
                if reader.native_tick_styles:
                    for level, width in widths.items():
                        marks[level]["width"] = origintext.page_points(width, axis_scale)
                if not reader.native_tick_styles or (
                    fixed_minor is None and "minor_length" not in conflicts
                ):
                    ax.setdefault("minor_tick_length_ratio", {})[dimension] = (
                        originmarks.AUTO_MINOR_RATIO
                    )
                elif fixed_minor is not None:
                    minor_marks = marks["minor"]
                    minor_marks["length"] = origintext.page_points(
                        fixed_minor, axis_scale
                    ) * chartmodel.tick_mark_arms(minor_marks["direction"])
                ax.setdefault("tick_marks", {}).update(
                    {dimension + "_" + level: group for level, group in marks.items()}
                )
    cartesian_axes = (("x", 15, 55, "bottom", "top", "XB"), ("y", 58, 98, "left", "right", "YL"))
    if exchange_axes:
        cartesian_axes = (
            ("x", 58, 98, "bottom", "top", "YL"),
            ("y", 15, 55, "left", "right", "XB"),
        )
    sample_group = (
        originstrings.box_group_labels(raw, [records[c[2]] for c in curves])
        if quartiles and _unwrapped(texts.get("XB", ("",))[0]) == "%(?Y,@LH0)"
        else None
    )
    category_edge = (
        cartesian.edges.get(("x", "near"))
        if cartesian and sample_group and grouped_box and formats.get("x", (None,))[-1] == 6
        else None
    )
    table = getattr(category_edge, "label_row", None)
    if cartesian and any(
        getattr(edge, "label_row", None) and edge is not category_edge
        for edge in cartesian.edges.values()
    ):
        diagnostics.append("axis_format")
    category_axis = f"axes_{1 + len(secondary)}"
    primary_titles = set()
    for axis, off, minor, near, far, label in () if ternary or polar else cartesian_axes:
        lo, hi, step = struct.unpack_from("<3d", layer, off)
        reversed_rows = grouped and axis == "y" and reader.legacy_group_rows
        remember("axes:axis", "invert_" + axis, layer_record, (off, reversed_rows), "axis_reverse")
        code = layer[minor + 1]
        if code not in (0, 1) or not all(map(math.isfinite, (lo, hi, step))) or lo == hi:
            raise OriginFormatError("Unsupported axis scale")
        descending_log = bool(code) and lo > hi
        remember(
            "axes:axis",
            axis + "lim",
            layer_record,
            off,
            "descending_limits" if descending_log else "limits",
        )
        ax.update(
            {
                axis + "lim": sorted((lo, hi)),
                axis + "scale": "log" if code else "linear",
                "invert_" + axis: opju.axis_reversed(layer, off) ^ reversed_rows,
            }
        )
        number_format = None
        if axis in formats and not grouped:
            frames = axis_frames[:6] if axis == "x" else axis_frames[6:]
            number_format = (
                (secondary[axis], [frames[2][1:]])
                if axis in secondary
                else originaxisstyle.tick_format_fields(raw, frames, bool(code))
            )
        measured_log = (
            code and not grouped and (reader.log_tick_axes is None or axis in reader.log_tick_axes)
        )
        # Retain the alternative tick policy for a numeric line/symbol axis.
        # Old panels without this declaration keep their original replay.
        switchable = bool(
            reader.native_numeric_scales
            and (
                reader.log_tick_axes is None
                or (
                    isinstance(reader.log_tick_axes, dict)
                    and reader.log_tick_axes.get(axis, {}).get("switchable")
                )
            )
            and cartesian
            and not (grouped or spatial or exchange_axes or tick_columns)
            and (
                ruler
                or not secondary
                and curves
                and all(curve[0][76] in (200, 201, 202) for curve in curves)
            )
            and axis in formats
            and formats[axis][-1] == 0
            and number_format
            and number_format[0] != "power"
            and (lo < hi or ruler)
            and step > 0
        )
        if measured_log or switchable:
            # Origin records increments along its stored endpoint order. A
            # nonzero increment with the opposite sign uses a single unit.
            along_range = -step if descending_log else step
            policy = {
                "increment": along_range if along_range >= 0 else 1,
                "linear_decades": 1,
                "max_ticks": 20,
                "minor_count": layer[minor],
                "decade_subs": chartmodel.decade_subdivisions(layer[minor]),
                **({"min_intervals": 0.9} if ruler else {}),
            }
            if cartesian:
                try:
                    interval = cartesian.linear_region(axis)
                except OriginFormatError:
                    if measured_log:
                        diagnostics.append("axis_format")
                else:
                    if interval:
                        if (
                            reader.log_tick_axes is None
                            or "linear_region" in reader.log_tick_axes.get(axis, {})
                        ):
                            policy["linear_region"] = interval
                        elif layout is not None:
                            layout["archived_scale_layout"] = True
            if descending_log:
                policy["label_from"] = "upper"
            if cartesian and (
                not isinstance(reader.log_tick_axes, dict)
                or "label_subs" in reader.log_tick_axes[axis]
            ):
                subs = policy["decade_subs"] or chartmodel.decade_subdivisions(
                    chartmodel.DEFAULT_LOG_MINOR_COUNT
                )
                try:
                    selected = originaxisstyle.log_minor_labels(
                        cartesian.edges.get((axis, "near")), subs
                    )
                except OriginFormatError:
                    if measured_log:
                        diagnostics.append("axis_format")
                    switchable = False
                else:
                    if selected:
                        policy["label_subs"] = selected
            if switchable:
                policy["switchable"] = True
                if (
                    axis_breaks.get(axis)
                    and not code
                    and all(curve[0][76] == 201 for curve in curves)
                ):
                    if reader.native_axis_breaks:
                        policy["linear_break"] = axis_breaks.pop(axis)
                    elif layout is not None:
                        layout["archived_scale_layout"] = True
                remember("axes:axis", axis + "scale", layer_record, minor + 1, "numeric_scale")
            if measured_log or switchable:
                ax.setdefault("log_ticks", {})[axis] = policy
        gid = "axes_0." + axis + "label"
        if axis == "y" and right_y:
            label = "YR"
        opposite = "XT" if label == "XB" else "YR"
        if opposite in texts and _opposite_title_on_primary_edge(
            "XT" if axis == "x" else "YR", texts[opposite][1], layer_box
        ):
            nominal = texts.get(label)
            nominal_hidden = (
                nominal is None or opju.sparse(raw, text_locations[label][1][0], 41)[40] & 16
            )
            alternate_visible = not opju.sparse(raw, text_locations[opposite][1][0], 41)[40] & 16
            # Retain the selected title when both have been hidden, but only
            # when the nominal object's own rectangle confirms the exchanged edges.
            exchanged = nominal is not None and (
                nominal[1][3] <= layer_box[1] if axis == "x" else nominal[1][0] >= layer_box[2]
            )
            if nominal_hidden and (alternate_visible or exchanged):
                label = opposite
        primary_titles.add(label)
        if label in texts:
            payload, span = text_locations[label]
            hidden = bool(opju.sparse(raw, span[0], 41)[40] & 16)
        if label in texts and not (hidden and gid in reader.omit_hidden_titles):
            native, box, size, _, color = texts[label]
            title = read_label(native, gid)
            abscissa = None
            remember(gid, "visible", span, 40, "object_visible")
            if hidden:
                patch(gid, "visible", False)
            lower_xlabel = label == "XB" or (
                label == "XT" and _opposite_title_on_primary_edge("XT", box, layer_box)
            )
            if grouped or (reader.native_title_spacing and lower_xlabel and axis_frames):
                style = _title_style(raw, payload)
                abscissa = (
                    _title_offsets(raw, style, span, box, unit, bottom=True)
                    if label == "XB" and not (grouped or exchange_axes or waterfall)
                    else None
                )
                if grouped and style[102:103] == b"\x80":
                    left, top, width, height = rect(box)
                    patch(gid, "pos_frac", [(left + width / 2) / w, (top + height / 2) / h])
                    patch(gid, "ha", "center")
                    patch(gid, "va", "center")
                elif grouped:
                    diagnostics.append("axis_format")
                elif abscissa:
                    steps, counts = abscissa
                    ax["xlabel_tick_clearance"] = dict(
                        _XTITLE_ARMS,
                        offset_pt=_title_offset_pt(
                            raw, span, steps, counts, reader.native_title_full_steps
                        ),
                    )
                    remember(gid, "pos_frac", span, (steps, counts, (w, h)), "axis_title_offset")
                elif _automatic_title(raw, style, span) or (
                    scale_owners
                    and (offset := _title_offsets(raw, style, span, box, unit))
                    and not any(offset[1])
                ):
                    ax.setdefault("xlabel_tick_clearance", dict(_XTITLE_ARMS))
            # 左边那条纵轴的标题有时是名为 YR 的对象，按页面矩形认。
            swapped = (
                label == "YR"
                and not right_y
                and _opposite_title_on_primary_edge("YR", box, layer_box)
            )
            if (
                reader.native_ylabel_layout
                and (label == "YL" or swapped or (right_y and label == "YR"))
                and not (grouped or exchange_axes)
            ):
                style = _title_style(raw, payload)
                position = _title_offsets(
                    raw,
                    style,
                    span,
                    box,
                    unit,
                    right=bool(right_y) or swapped,
                    ordinal=worksheet_titles and sample_titles and not right_y,
                )
                if position:
                    steps, counts = position
                    ax["right_ylabel_layout" if right_y else "left_ylabel_layout"] = dict(
                        offset_pt=_title_offset_pt(
                            raw, span, steps, counts, reader.native_title_full_steps
                        ),
                        **_XTITLE_ARMS,
                    )
                    remember(gid, "pos_frac", span, (steps, counts, (w, h)), "axis_title_offset")
                    title_fraction(gid, payload, style, box, counts)
            # After exchanging X and Y, the physical bottom title is named YL
            # and the physical left title XB. Both have independent text anchors.
            exchanged_title = exchange_axes and (axis, label) in (("x", "YL"), ("y", "XB"))
            if axis_frames and (exchanged_title or waterfall and (axis, label) == ("x", "XB")):
                style = _title_style(raw, payload)
                aligned = origintext.title_alignment(style)
                position = _title_offsets(raw, style, span, box, unit, exchanged=exchanged_title)
                if (
                    reader.native_title_alignment
                    and aligned
                    and position
                    and rotations[label] == (0 if axis == "x" else 90)
                    and not grouped
                ):
                    steps, counts = position
                    policy = dict(
                        alignment=aligned,
                        offset_pt=_title_offset_pt(
                            raw, span, steps, counts, reader.native_title_full_steps
                        ),
                        **_XTITLE_ARMS,
                    )
                    if font_families.get(label) == "":
                        policy["fontfamily"] = origintext.INHERITED_FAMILY
                    if waterfall and axis == "x":
                        policy["lift_em"] = _WATERFALL_TITLE_LIFT_EM
                        # A waterfall title is redrawn from its stored share of the
                        # layer width, not from the counts (see title_fraction).
                        if (
                            reader.native_title_share
                            and len(style) >= 78
                            and any(stored := struct.unpack_from("<2d", style, 62))
                            and _title_share(stored[0])
                        ):
                            policy["offset_pt"][0] = 0.0
                            policy["offset_share"] = stored[0]
                    ax["xlabel_tick_clearance" if axis == "x" else "left_ylabel_layout"] = policy
                    remember(gid, "pos_frac", span, (steps, counts, (w, h)), "axis_title_offset")
                    title_fraction(gid, payload, style, box, counts)
                    for attr in ("ha", "va"):
                        remember(gid, attr, payload, None, "text_format")
                elif not hidden and (reader.native_title_alignment or marginal_histogram):
                    diagnostics.append("axis_format")
            family = font_families.get(label)
            y_layout = "right_ylabel_layout" if right_y else "left_ylabel_layout"
            # An unpainted edge retains its own native tick direction and arm length.
            # The visible opposite edge can have an entirely different pen.
            policy = ax.get("xlabel_tick_clearance" if axis == "x" else y_layout)
            if (
                axis_frames
                and policy
                and (axis == "y" or "alignment" in policy)
                and (
                    (grouped_bars and axis == "x")
                    or (worksheet_titles and (sample_titles or stack_titles))
                )
            ):
                edge_index = 3 if axis == "x" else (11 if right_y else 9)
                edge_record = originmarks.read_frame(raw, axis_frames[edge_index])
                if not edge_record[38]:
                    direction = originmarks.directions(edge_record)["major"]
                    policy["arm_gap_pt"] = (
                        opju.uint16(edge_record, 74)
                        / 10
                        * policy["outward" if direction in ("out", "inout") else "inward"]
                    )
            if axis == "y" and y_layout in ax and family == "":
                ax[y_layout]["fontfamily"] = origintext.INHERITED_FAMILY
            family = display_family(family, bottom_axis=abscissa is not None)
            if family and "fontfamily" not in title.style:
                patch(gid, "fontfamily", family)
            if grouped or rotations[label] != (0 if axis == "x" else 90):
                patch(gid, "rotation", rotations[label])
            text_fields(gid, label, title.style)
            if curve_side and axis == "y" and "color" not in title.style:
                # The title inherits the line itself, even when the spine has
                # an explicit colour and the ticks follow that spine.
                a, b = text_locations[label][1]
                pos = color_fields[label]
                if opju.sparse(raw, a, pos + 4, stop=b)[pos:] == originaxisstyle.INHERITED_INK:
                    ax.setdefault("curve_inks", {})["ylabel"] = "plot1"
                    remember(gid, "color", (a, b), pos, "series_axis_ink")
            if axis_text_scale != 1:
                remember(gid, "fontsize", payload, axis_text_scale, "text_format")
            ax[axis + "label"] = caption(
                gid,
                title.text,
                text_locations[label][0],
                title.span,
                automatic_y_plot=scale_owners.index("axis") + 1
                if scale_owners and axis == "y"
                else None,
                multiline=abscissa is not None,
            )
            patch(
                gid,
                "fontsize",
                origintext.page_points(title.fontsize(point_size(size)), axis_text_scale),
            )
            if color is None and "color" not in title.style:
                diagnostics.append("axis_format")
            elif (
                color
                and color != "#000000"
                and "color" not in title.style
                and not reader.legacy_text
            ):
                patch(gid, "color", color)
            for prop, value in title.style.items():
                patch(gid, prop, value)
        gid = "axes_0." + axis + "ticks"
        if measured_log:
            remember(gid, "minor_visible", layer_record, minor, "log_minor_visible")
        indexed = axis in formats and formats[axis][-1] == 13
        group_labels = (
            horizontal_settings is not None and not marginal_histogram and axis == "y"
        ) or (
            (i_shape or grouped_box or mean_connected or row_profiles or violin)
            and axis == "x"
            and formats.get("x", (None,))[-1] == 6
        )
        if group_labels:
            if code or step != 1:
                raise OriginFormatError("Unsupported box category ticks")
            patch(gid, "major_mode", "fixed")
            measured = curves[:2] if labeled_pairs else curves
            patch(gid, "major_values", list(range(1, len(measured) + 1)))
            for j, (_, _, key, _, _) in enumerate(measured):
                source, (short, long, _, _) = labels(key)
                tick = f"axes_0.{axis}ticklabels_{j}"
                if sample_group:
                    group_tick = f"{category_axis}.xticklabels_{j}" if table else tick
                    span, offsets = sample_group.fields[j]
                    remember(group_tick, "text", span, offsets, "box_category")
                    if not table:
                        patch(tick, "text", sample_group.names[j])
                    continue
                if worksheet_titles and sample_titles:
                    group_tick_links.setdefault(axis, []).append(_worksheet_label(key, short, "LA"))
                elif labeled_pairs:
                    ax.setdefault("row_tick_labels", {}).setdefault(axis, []).append(long or short)
                else:
                    patch(tick, "text", long or short)
                if fields is not None:
                    frame, value = opju.worksheet_label_packet(raw, source)
                    remember(tick, "text", frame, value[len(long.encode()) :], "column_long_name")
        if indexed:
            if axis not in tick_strings or code or not step > 0 or lo > hi:
                raise OriginFormatError("Unresolved indexed tick positions")
            text, span, header_span = tick_strings[axis]
            # Tick-indexed strings follow visible major ticks in order. Their positions
            # stay numeric, so offset bar centres still use the worksheet coordinates.
            words = list(re.finditer(rb"[^\s]+", text.encode()))
            bounds = (lo / step, hi / step)
            if not all(map(math.isfinite, bounds)):
                raise OriginFormatError("Invalid indexed tick interval")
            first_tick, last_tick = math.ceil(bounds[0]), math.floor(bounds[1])
            if not words or last_tick - first_tick + 1 != len(words):
                raise OriginFormatError("Indexed labels differ from visible major tick count")
            if any(any(c in word[0] for c in (b'"', b"{", b"}", b"\\")) for word in words):
                raise OriginFormatError("Unsupported grouped or formatted indexed tick text")
            patch(gid, "major_mode", "fixed")
            patch(gid, "major_values", [(first_tick + j) * step for j in range(len(words))])
            for j, word in enumerate(words):
                tick = f"axes_0.{axis}ticklabels_{j}"
                patch(tick, "text", word[0].decode())
                remember(tick, "text", span, (word.span(), header_span), "indexed_text")
        calendar = None
        date_diagnostic = "calendar_ticks_" + axis
        if date_diagnostic in diagnostics:
            if (
                reader.native_calendar
                and not grouped
                and not code
                and (not exchange_axes or grouped_intervals)
                and formats[axis][6] == (True, False)
                and formats[axis][-1] == 3
            ):
                calendar = origincalendar.policy(
                    raw,
                    cartesian,
                    axis,
                    step,
                    layer[minor],
                    (lo, hi),
                    axis_frames[2 if axis == "x" else 8][1:],
                )
            diagnostics.remove(date_diagnostic)
            if calendar is None:
                diagnostics.append("calendar_ticks")
            else:
                ax.setdefault("calendar_ticks", {})[axis] = calendar
                if calendar["interval"] == "days":
                    patch(gid, "major_mode", "step")
                    patch(gid, "major_step", step)
                    remember(gid, "major_step", layer_record, off + 16, "step")
        if grouped:
            # The grouped matrix lays out categories at their cell centres. Its
            # major grid follows those centres and has no intervening minor ticks.
            if code:
                raise OriginFormatError("Unsupported grouped heatmap coordinate scale")
            if cell_axes.get("plain_frame") and layer[minor]:
                patch(gid, "minor_visible", True)
                patch(gid, "minor_mode", "step")
                patch(gid, "minor_step", chartmodel.subdivision_step(abs(step), layer[minor]))
            else:
                patch(gid, "minor_visible", False)
        elif grouped_intervals and axis == "y":
            # The group boundaries and gaps between tasks own the major and minor grids.
            if not layer[minor]:
                patch(gid, "minor_visible", False)
        elif step > 0 and not code and calendar is None:
            major = (
                not indexed
                and not group_labels
                and axis not in tick_columns
                and not ((horizontal_bars or grouped_intervals) and axis == "y")
            )
            if major:
                remember(gid, "major_step", layer_record, off + 16, "step")
            for prop in ("minor_step", "minor_mode", "minor_visible"):
                remember(gid, prop, layer_record, minor, "subdivisions")
            retain_minor = "minor" in ax.get("depth_projection", {}).get("camera", {}).get(
                "spatial_ticks", {}
            )
            for prop, value in chartmodel.linear_interval_fields(
                step, layer[minor], major=major, retain_minor=retain_minor
            ).items():
                patch(gid, prop, value)
        if axis in formats:
            (
                font,
                show_near,
                show_far,
                thick,
                length,
                rotation,
                label_sides,
                (ink, family, face),
                _,
            ) = formats[axis]
            if divisors:
                factors = originaxisstyle.label_factors(
                    raw, axis, label_sides, axis in secondary, divisors, layout
                )
                if factors:
                    ax.setdefault("tick_divisors", {}).update(factors)
            # Bottom numeric labels follow the physical tick arm on exchanged
            # axes. A grouped interval date axis has its own font and tick grid.
            if ax.get("rotation") or (
                reader.native_title_alignment
                and exchange_axes
                and (axis == "x" or horizontal_distributions)
                and not grouped_intervals
            ):
                ax.setdefault("tick_label_pad", {})[axis] = dict(_TICK_LABEL_ARMS)
            for prop, value in face.items():
                patch(gid, prop, value)
            if number_format:
                fmt, (owner, *others) = number_format
                remember(gid, "format", owner, (bool(code), others, fmt), "tick_number_format")
                if (
                    (code or switchable)
                    and fmt != "power"
                    and (reader.decimal_axes is None or axis in reader.decimal_axes)
                ):
                    # Decimal display in the standalone reader uses plain numbers from
                    # 0.001 through 1,000,000 and compact scientific notation outside.
                    ax.setdefault("decimal_exponents", {})[axis] = [-3, 6]
                    if measured_log or switchable:
                        ax.setdefault("decimal_digits", {})[axis] = 6
                if fmt.startswith("%"):
                    patch(gid, "format", fmt)
            y_layout = "right_ylabel_layout" if right_y else "left_ylabel_layout"
            if axis == "y" and y_layout in ax and family == "":
                ax[y_layout]["tick_fontfamily"] = origintext.INHERITED_FAMILY
            elif (
                axis == "x" and "alignment" in ax.get("xlabel_tick_clearance", {}) and family == ""
            ):
                ax["xlabel_tick_clearance"]["tick_fontfamily"] = origintext.INHERITED_FAMILY
            clearance = ax.get("xlabel_tick_clearance", {})
            if family == "" and column_text_scale != 1:
                family = origintext.INHERITED_FAMILY
            family = display_family(
                family,
                bottom_axis=axis == "x"
                and "offset_pt" in clearance
                and "alignment" not in clearance,
            )
            if family:
                patch(gid, "fontfamily", family)
            elif family is None and any(label_sides):
                diagnostics.append("text_appearance")
            if ink and ink != "#000000":
                patch(gid, "color", ink)
            if rotation:
                patch(gid, "rotation", rotation)
            scale = matrix_coordinates.get("layer_scale", axis_scale)
            if table and axis == "x":
                category_gid = category_axis + ".xticks"
                patch(category_gid, "fontsize", table.category_size)
                patch(category_gid, "fontfamily", origintext.INHERITED_FAMILY)
                remember(
                    category_gid,
                    "fontsize",
                    (cartesian.start, cartesian.end),
                    None,
                    "category_fontsize",
                )
                remember(
                    gid,
                    "fontsize",
                    axis_frames[2][1:],
                    (21, scale, font),
                    "table_row_fontsize",
                )
            font_scale = table.font_scale if table and axis == "x" else 1
            patch(gid, "fontsize", origintext.page_points(font, tick_text_scale) * font_scale)
            major_marks = ax.get("tick_marks", {}).get(axis + "_major", {})
            patch(
                gid,
                "length",
                origintext.page_points(mark_lengths.get(axis, length), scale)
                * chartmodel.tick_mark_arms(major_marks.get("direction")),
            )
            if grouped:
                if matrix_coordinates:
                    # The two native label records follow the perpendicular scale.
                    # A single top/right edge still needs a distinct label-side control.
                    perpendicular = 58 if axis == "x" else 15
                    opposite = 0 if opju.axis_reversed(layer, perpendicular) else 1
                    if label_sides[opposite]:
                        diagnostics.append("axis_format")
                patch(gid, "visible", bool(matrix_coordinates) and any(label_sides))
                if cell_axes.get("plain_frame"):
                    frames = axis_frames[:6] if axis == "x" else axis_frames[6:]
                    owners = [frames[3], frames[5]]
                    if opju.axis_reversed(layer, perpendicular):
                        owners.reverse()
                    edges = [originmarks.read_frame(raw, f) for f in owners]
                    marks = originmarks.read(*edges)
                    if marks is None:
                        raise OriginFormatError("Unsupported independent heatmap tick lengths")
                    for level, values in marks[0].items():
                        ax.setdefault("tick_marks", {})[axis + "_" + level] = dict(
                            values, width=thick * scale
                        )
                    for i, side in enumerate((near, far)):
                        # The side switch raises major and minor marks together,
                        # and tick_marks already places each level. State it only
                        # where both levels agree.
                        end = ("near", "far")[i]
                        if marks[0]["major"][end] == marks[0]["minor"][end]:
                            patch("axes_0", "ticks_" + side, marks[0]["major"][end])
                        # Origin can mirror a drawn axis onto its opposite
                        # edge without drawing the opposite ticks.
                        stroke = "spine_" + side
                        visible = bool(edges[i][38])
                        mirrored_edge = not visible and bool(edges[1 - i][38])
                        if mirrored_edge:
                            visible = bool(layer[off + 30] & 64)
                            remember("axes_0", stroke, layer_record, off + 30, "mirror_axis")
                        else:
                            remember("axes_0", stroke, owners[i][1:], 38, "axis_edge_visible")
                        patch("axes_0", stroke, visible)
                        patch(
                            "axes_0",
                            "spine_" + side + "_linewidth",
                            opju.uint16(edges[i], 21) / 500 * scale,
                        )
                    continue
                for side in (near, far):
                    patch("axes_0", "ticks_" + side, False)
                    patch("axes_0", "spine_" + side, axis == "x" and "horizontal" in cell_axes)
                    if axis == "x" and "horizontal" in cell_axes:
                        for prop, value in cell_axes["horizontal"].items():
                            patch("axes_0", "spine_" + side + "_" + prop, value)
            else:
                far_only = (
                    (grouped_bars or horizontal_distributions)
                    and axis == "x"
                    and not label_sides[0]
                )
                if horizontal_distributions and axis == "x" and cartesian:
                    label_edge = cartesian.edges.get((axis, "far" if far_only else "near"))
                    if label_edge and (bounds := label_edge.hidden_bound_labels()):
                        ax.setdefault("hidden_bound_labels", {})[axis] = list(bounds)
                if far_only:
                    bound_sides[near]["labels"] = False
                    bound_sides[far]["labels"] = True
                if not any(label_sides):
                    patch(gid, "visible", False)
                elif (
                    label_sides[1]
                    and not far_only
                    and axis not in secondary
                    and not (right_y and axis == "y")
                ):
                    mirror = axis in mirrored
                    if mirror:
                        ax.setdefault("mirrored_tick_labels", []).append(axis)
                    else:
                        diagnostics.append("axis_format")
                mirrored_sides = set()
                for side, edge, enabled in ((near, "near", show_near), (far, "far", show_far)):
                    control = (axis, edge)
                    stroke = independent_edges.get(control) if reader.native_axis_lines else None
                    if stroke is not None and enabled:
                        remember(
                            "axes_0",
                            "spine_" + side,
                            (cartesian.start, cartesian.end),
                            control,
                            "edge_stroke",
                        )
                        enabled = stroke.visible
                    elif (
                        copies_opposite(off)
                        and not enabled
                        and (show_near if edge == "far" else show_far)
                    ):
                        # This edge shares the opposite axis line; its tick marks remain independent.
                        enabled = bool(layer[off + 30] & 64)
                        source = "near" if edge == "far" else "far"
                        native_pen = cartesian.edges.get((axis, source)) if cartesian else None
                        if matrix_heatmap and layout is not None:
                            layout["matrix_frame"] = True
                        ax.setdefault("mirrored_axis_pens", {})[axis] = {
                            "source": source,
                            "tick_widths": [
                                level
                                for level in ("major", "minor")
                                if native_pen is None
                                or native_pen.value(level) == originaxisstyle.AUTO
                            ],
                        }
                        remember("axes_0", "spine_" + side, layer_record, off + 30, "mirror_axis")
                        mirrored_sides.add(side)
                    line_edge = cartesian.edges.get(control) if cartesian else None
                    if not isinstance(line_edge, originaxisstyle.Edge):
                        line_edge = None
                    if line_edge and line_edge.line_editable and not stroke and layout is not None:
                        layout.setdefault("axis_line_edges", {})["spine_" + side] = control
                    if side in mirrored_sides:
                        # Origin draws a mirrored edge with the line of the axis it copies.
                        line_edge = native_pen
                    if not isinstance(line_edge, originaxisstyle.Edge):
                        line_edge = None
                    if enabled and line_edge:
                        if line_edge.line_unknown:
                            # Whatever the archive's reader, the notice is the same.
                            diagnostics.append("axis_format")
                        elif reader.hidden_axis_lines and line_edge.line_hidden:
                            enabled = False
                            ax.setdefault("hidden_axis_lines", []).append(side)
                    patch("axes_0", "spine_" + side, enabled)
                if not reader.native_frame and axis not in anchored:
                    patch("axes_0", "spine_" + near + "_linewidth", thick)
                if (
                    axis in split_marks
                    and axis == "x"
                    and not ax.get("rotation")
                    and (reader.saved_split_ticks is None or reader.saved_tick_pad)
                ):
                    ax.setdefault("tick_label_pad", {})["x"] = dict(_TICK_LABEL_ARMS, anchor="auto")
                if (
                    not waterfall
                    and ax.get("kind", "numeric") in ("numeric", "categorical")
                    and "depth_projection" not in ax
                    and axis not in secondary
                ):
                    # The mark pens follow the physical edge even where a
                    # separate frame controls the position of the tick text.
                    if (
                        exchange_axes
                        or (
                            mirror_pens
                            and not matrix_heatmap
                            and axis in ax.get("mirrored_axis_pens", {})
                        )
                        or axis in anchored
                    ):
                        bind_tick_inks(ax, axis, gid)
                        continue
                    label_slot = None
                    # With both rows hidden the near label record still owns
                    # Show and its pen. Keep its spine link across a cold import.
                    if not label_sides[1]:
                        label_slot = "near", frames[2]
                    elif label_sides == (False, True) and (
                        far_only or right_y and axis == "y" or "top" in bound_spines and axis == "x"
                    ):
                        label_slot = "far", frames[4]
                    bind_tick_inks(ax, axis, gid, label_slot)
                    # Keep the physical bottom anchor even if the user hides
                    # the labels and shows them again. A table owns its own rows.
                    if axis == "x" and not label_sides[1] and not table and not ax.get("rotation"):
                        ax.setdefault("tick_label_pad", {})["x"] = dict(
                            _TICK_LABEL_ARMS, anchor="auto"
                        )
        else:
            diagnostics.append("axis_format")
    if axis_breaks:
        diagnostics.append("axis_break")
    data = {}
    slices = {}
    column_metadata = {}
    differences = {}
    depth_parameters = (
        {c[2] for c in curves} if spatial and camera.get("source") == "parameter" else set()
    )
    text_groups = spatial_categories | ({y_category_key} if y_category_key else set())

    remaining = opju.MAX_JSON_NODES

    def use(key, first, last, *, skip_missing=False, nullable=False, row_end=None):
        nonlocal remaining
        ab = columns[key]
        end = min(last, len(ab)) if last else len(ab)
        alias = key if first == 0 and end == len(ab) else f"{key}[{first}:{end}]"
        if not 0 <= first < end:
            raise OriginFormatError("Empty plotted row range")
        if nullable and layout is not None:
            layout.setdefault("nullable_columns", set()).add(records[key])
        if alias in data:
            return alias
        remaining -= end - first
        if remaining < 0:
            raise OriginFormatError("Plotted row ranges exceed the chart model's cell budget")
        if records[key].labels is not None:
            try:
                _, (_, long_name, units, comment) = labels(key)
            except (OriginFormatError, UnicodeDecodeError):
                # An optional worksheet caption can have an unknown encoding
                # while the numeric column and its physical ID remain readable.
                diagnostics.append("unresolved_caption")
            else:
                info = {k: v for k, v in (("label", long_name), ("unit", units)) if v}
                if comment and (spatial or waterfall and waterfall.source == "comment"):
                    info["comment"] = comment
                if info:
                    column_metadata[alias] = info
        if key in depth_parameters:
            column_metadata.setdefault(alias, {})["parameter"] = originstrings.depth_parameter(
                raw, records[key]
            ).value
        cells = ab[first : end if row_end is None else row_end]
        rows = None
        if key in text_groups:
            pass  # Every category string is a stored cell, including significant spaces.
        elif key == row_label_key:
            if first or end != len(ab):
                raise OriginFormatError("Unresolved native categorical row selection")
        else:
            if nullable:
                cells = ["" if opju.is_missing(v) else v for v in cells]
            elif skip_missing:
                rows = [i for i, v in enumerate(cells, first) if not opju.is_missing(v)]
                cells = [ab[i] for i in rows]
            else:
                while cells and opju.is_missing(cells[-1]):
                    cells.pop()
                if any(map(opju.is_missing, cells)):
                    raise OriginFormatError("Gaps in a plotted region require segmented series")
            if any(not math.isfinite(v) for v in cells if not nullable or v != ""):
                raise OriginFormatError("Gaps in a plotted region require segmented series")
        if not cells:
            raise OriginFormatError("Gaps in a plotted region require segmented series")
        data[alias] = cells
        if alias != key and not skip_missing:
            slices[alias] = {"column": key, "start": first}
        if layout is not None and fields is not None:
            if rows is None:
                rows = range(first, first + len(cells))
            layout.setdefault("worksheet_views", {})[alias] = (records[key], rows)
        return alias

    if spatial_bars and row_label_key:
        ax["row_tick_labels"] = {"x": use(row_label_key, 0, 0)}
    if radial_bubbles:
        ax["polar"].update(
            angular_category=use(category_key, 0, 0), radial_category=use(y_category_key, 0, 0)
        )
    elif category_key is not None:
        ax.update(kind="categorical", category_column=use(category_key, 0, 0))
    if y_category_key and not radial_bubbles:
        ax["y_category_column"] = use(y_category_key, 0, 0)

    column_budget = opju.MAX_JSON_NODES - sum(records[key].rows for key in columns)

    def worksheet_cells(key):
        nonlocal column_budget
        if key not in columns:
            rec = records[key]
            columns[key] = opju._column(
                raw,
                rec,
                column_budget,
                strings=lambda: originstrings.read(raw, rec, limit=opju.MAX_JSON_NODES).strings,
            )
            column_budget -= rec.rows
        return columns[key]

    if polar_matrix:
        tick_values = worksheet_cells(row_label_key)
        if len(tick_values) != len(matrix[0][0]) or not all(
            isinstance(v, str) for v in tick_values
        ):
            raise OriginFormatError("Sector labels differ from the native matrix columns")
        ax["polar"]["sector_column"] = use(row_label_key, 0, 0)
        if matrix[1]["extent"][:2] != list(struct.unpack_from("<2d", layer, 15)):
            raise OriginFormatError("Matrix angular extent differs from its polar axis")

    def bind_row_ticks():
        if not row_tick_source:
            ax["row_tick_labels"] = {"x": None}
            return
        key = ids.get(row_tick_source)
        if key not in records:
            raise OriginFormatError("Unresolved worksheet tick source")
        values = worksheet_cells(key)
        if all(isinstance(v, str) for v in values):
            text_groups.add(key)
            source = use(key, 0, 0)
        elif all(type(v) in (int, float) and not opju.is_missing(v) for v in values):
            source = dict(
                column=use(key, 0, 0), **origincolumns.worksheet_number_format(raw, records[key])
            )
        else:
            raise OriginFormatError("Unresolved mixed worksheet tick labels")
        ax["row_tick_labels"] = {"x": source}

    def use_text_group(key, first, last):
        nonlocal column_budget
        if key not in records or key in columns and key not in text_groups:
            raise OriginFormatError("Unresolved text group column")
        if key not in columns:
            rec = records[key]
            columns[key] = origincategories.read(raw, rec, column_budget, worksheet_order=True)[0][
                : rec.used
            ]
            column_budget -= rec.rows
            text_groups.add(key)
        if first or last and last < len(columns[key]):
            raise OriginFormatError("Unresolved partial worksheet group order")
        return use(key, first, last)

    def use_bound_column(key, first=0, last=0, *, nullable=False):
        nonlocal column_budget
        if key not in records:
            raise OriginFormatError("Unresolved worksheet column binding")
        if key not in columns:
            columns[key] = opju._column(raw, records[key], column_budget)
            column_budget -= records[key].rows
        return use(key, first, last, nullable=nullable)

    def caption_column(link):
        key = link["column"]
        if key not in records or records[key].labels is None:
            return None
        if key not in data:
            key = next((name for name in data if slices.get(name, {}).get("column") == key), None)
        return {**link, "column": key} if key is not None else None

    def include_caption_comment(link):
        if link["prefer_comment"]:
            alias = link["column"]
            owner = slices.get(alias, {}).get("column", alias)
            comment = labels(owner)[1][3]
            if comment:
                for column in data:
                    if slices.get(column, {}).get("column", column) == owner:
                        column_metadata.setdefault(column, {})["comment"] = comment

    for axis, key in tick_columns.items():
        if (
            ax[axis + "scale"] != "linear"
            or layer[55 if axis == "x" else 98]
            or axis in tick_strings
        ):
            raise OriginFormatError("Unsupported worksheet tick configuration")
        ax.setdefault("tick_columns", {})[axis] = {
            "column": use_bound_column(key),
            "include_min": True,
        }

    def add(sid, kind, x, y, style, *, axes="axis", behind=None, **extra):
        if behind is None:
            node(sid)
        else:
            # Derived regions reference an earlier series but paint below it.
            slot = next(i for i, item in enumerate(root) if item.get("id") == behind)
            root.insert(slot, ET.Element("g", id=sid))
        series.append(dict(id=sid, kind=kind, axes=axes, node=sid, x=x, y=y, style=style, **extra))
        entries.append(dict(object="series:" + sid, node=sid))

    def bind_color_scale(sid, table, colorbar, coordinates):
        scale_series = next(sr for sr in series if sr["id"] == sid)
        remember("series:" + sid, "cmap", table.span, table, "palette")
        if colorbar is not None:
            span, visible = colorbar
            for owner in ("colorbar:" + sid, "axes:colorbar_" + sid):
                remember(owner, "visible", span, 40, "object_visible")
            if not visible:
                patch("axes_1.colorbar", "visible", False)
            scale = chartmodel.series_color_scale(scale_series)
            bind_colorbar(scale, coordinates, sid, fields, layout, patches)
            if not reader.native_colorbar_style and "legacy_scale_width" in coordinates:
                style = scale.pop("colorbar_style")
                precision = coordinates.get("restored_precision", {})
                for key in precision:
                    del scale[key]
                restored = dict(precision)
                if "restored_caps" in coordinates:
                    restored["colorbar_extend"] = coordinates["restored_caps"]
                    scale["colorbar_extend"] = "neither"
                if layout is not None:
                    layout.setdefault("source_scale_layouts", {})[sid] = {
                        "colorbar_style": style,
                        "colorbar_rect": list(scale["colorbar_rect"]),
                        **restored,
                    }
                scale["colorbar_rect"][2] = coordinates["legacy_scale_width"]
            if "scale_fontsize" in coordinates:
                patch("axes_1.colorbar", "tick_fontsize", coordinates["scale_fontsize"])
            remember("colorbar:" + sid, "cmap", table.span, table, "palette")
            node("color_scale")
            scale_series["cbar_node"] = "color_scale"
            entries.append(dict(object="axes:axis", node="color_scale"))
            diagnostics.append("colorbar_style")

    if network:

        def bind_network_column(key, first, last):
            if key not in records:
                raise OriginFormatError("Missing network worksheet column")
            values = worksheet_cells(key)
            if any(isinstance(v, str) for v in values):
                text_groups.add(key)
            return use(key, first, last)

        names, x, y, fontsize, radius = originnetwork.add_network(
            raw,
            plot,
            stop,
            frame_rect,
            unit,
            native_scale,
            ids,
            bind_network_column,
            add,
            read_colorbar,
            bind_color_scale,
            remember,
            notes=diagnostics,
        )
        row_labels.extend(
            originnetwork.captions(names, x, y, fontsize, len(data[names]), radius, plot[0])
        )

    if matrix is not None:
        values, spec, table, colorbar = matrix
        if grouped and reader.legacy_group_rows:
            spec["extent"][2:] = reversed(spec["extent"][2:])
        style = {}
        cell_edges = spec.pop("cell_edges", True)
        if matrix_cells and cell_edges or grouped and not matrix_coordinates.get("plain_frame"):
            native, at, end = plot
            style.update(
                edgecolor=opju.color(native, 210),
                linewidth=origintext.page_points(opju.uint16(native, 208) / 500, pen_scale),
            )
            remember("series:plot1", "edgecolor", (at, end), 210, "color")
            remember(
                "series:plot1",
                "linewidth",
                (at, end),
                *originaxisstyle.point_field(208, pen_scale, "points"),
            )
            if grouped and reader.native_cell_strokes:
                spec["cell_groups"]["edge_segments"] = True
        add("plot1", "image", "-", "-", style, grid="grid1", image_spec=spec)
    for index, ((r, xcol, ycol, first, last), span) in enumerate(
        zip(matrix_overlays, curve_locations if matrix_cells else (), strict=True), 2
    ):
        if (
            r[76] != 200
            or r[17:19] != b"\x01\0"
            or r[28] != 2
            or r[30] != 0x12
            or r[FILL_FLAGS]
            or r[LINE_TRANSPARENCY]
            or r[FILL_TRANSPARENCY]
        ):
            raise OriginFormatError("Unsupported matrix overlay fill or pen")
        sid = f"plot{index}"
        style = dict(
            facecolor=opju.color(r, FILL_ABOVE_CURVE),
            edgecolor=opju.color(r, 362),
            linewidth=opju.uint16(r, 21) / 500,
        )
        add(
            sid,
            "region",
            use(xcol, first, last),
            use(ycol, first, last),
            style,
            region={"shape": "polygon_exterior"},
        )
        for prop, off, encoding in (
            ("facecolor", FILL_ABOVE_CURVE, "color"),
            ("edgecolor", 362, "color"),
            ("linewidth", 21, "points"),
        ):
            remember("series:" + sid, prop, span, off, encoding)
    drawing_count = {"outline": 0, "drawing": 0}
    for drawing, xs, ys, style, visible in drawings:
        family = "outline" if drawing.multipart else "drawing"
        index = drawing_count[family]
        drawing_count[family] += 1
        sid = f"{family}{index + 1}"
        x, y = drawing.columns
        data[x], data[y] = xs, ys
        if drawing.multipart:
            add(sid, "line", x, y, style, missing_rows="close")
        else:
            add(sid, "region", x, y, style, region={"shape": "polygon"})
        if not visible:
            kind = "lines" if drawing.multipart else "fill"
            patch(f"axes_0.{kind}_{index}", "visible", False)
        remember("series:" + sid, "visible", drawing.header, 40, "object_visible")
        for prop in style:
            remember("series:" + sid, prop, drawing.frame, drawing, "drawing_style")
        if layout is not None:
            layout.setdefault("drawing_columns", set()).update(drawing.columns)
    if matrix is not None:
        # The guide is drawn after every DataPlot in the primary layer.
        bind_color_scale("plot1", table, colorbar, matrix_coordinates)
    mean_samples = []
    mean_style = None
    # The saved template name is user-defined. The DataPlots, their column
    # bindings and the active layer settings describe which boxes to draw.
    if not exchange_axes and not labeled_pairs and any(r[76] == 206 for r, *_ in curves):
        if any(r[76] != 206 for r, *_ in curves):
            raise OriginFormatError("Unsupported mixed box plot layer")
        if any(xcol is not None for _, xcol, *_ in curves):
            raise OriginFormatError("Unsupported box plot layout")
        if reader.native_mean_markers and not (
            i_shape or grouped_box or mean_connected or row_profiles or violin
        ):
            mean_style = originbox.mean_style(vertical_box)
        # Reserve all observed columns before adding any derived geometry.
        for _, _, ycol, first, last in curves:
            use(ycol, first, last, skip_missing=True)
    if row_plots:
        bind_row_ticks()
    stacks, column_paints = [], {}
    column_group = [curve for curve in curves if curve[0][76] in (203, 213)]
    top_series = {}
    connector_pen = None
    bars = {}
    claimed_points = set()
    banded = any(origingroupstyle.error_band(curve[0]) for curve in curves)
    xy_parents = {}
    star_codes = {}
    column_style_owners = {}
    if (
        not spatial
        and layer[251:252] == b"\x42"
        and curves
        and curves[0][0][6] & 48 == 32
        and column_group == curves[: len(column_group)]
        and all(r[76] == 231 for r, *_ in curves[len(column_group) :])
        and formats.get("x", (None,))[-1] in (0, 1, 10)
    ):
        stacks, column_paints = origingroupstyle.indexed_columns(
            raw,
            column_group,
            labels,
            ids.get(row_tick_source),
            layer,
            scale_owners=scale_owners,
        )
        if formats["x"][-1] == 1:
            bind_row_ticks()
        elif formats["x"][-1] == 0:
            # An ordinary numeric axis formats its own tick values. A plot
            # can still occupy worksheet row slots on that scale.
            for stack in stacks:
                stack.setdefault("x_mode", "row")
    if any(r[76] == 213 for r, *_ in curves) and not stacks:
        raise OriginFormatError("Unsupported stacked column placement")
    if category_key and not stacks and any(curve[0][6] & 48 for curve in column_group):
        raise OriginFormatError("Unresolved grouped categorical columns")
    stack_count = len({item["group"] for item in stacks})
    centres = set()
    width_fractions = {}
    for i, (record, xcol, _, first, last) in enumerate(curves, 1):
        if spatial or stacks or grouped_bars or record[76] != 203:
            continue
        positions = data[use(xcol, first, last)]
        if i in row_plots:
            positions = range(first + 1, first + len(positions) + 1)
        independent = record[6] & 48 == 0 and ax["xscale"] == "linear"
        # Repeated X values in one independent plot are painted in worksheet order.
        # Coincident series may instead share a grouping or overpaint another pen.
        if (not independent and len(set(positions)) != len(positions)) or not centres.isdisjoint(
            positions
        ):
            raise OriginFormatError("Overlapping columns require native group placement")
        if independent:
            if first or (
                last
                and any(
                    category_key == xcol or not opju.is_missing(v) for v in columns[xcol][last:]
                )
            ):
                # Editing only these cached endpoints leaves the full series visible
                # in Origin Viewer. A partial selection needs the active native range.
                raise OriginFormatError("Unresolved native column plot row selection")
            width_fractions[i] = (
                opju.uint16(record, opju.COLUMN_HALF_WIDTH) / opju.COLUMN_SPAN_STEPS
            )
        centres.update(positions)
    # Legacy panels and unverified placement modes used the smallest gap on the layer.
    ordered = sorted(centres) if row_label_key is None else []
    nominal_width = min((b - a for a, b in zip(ordered, ordered[1:])), default=None)
    # A group can keep its common legend while the plots own their pens.
    independent_scatter = not spatial and origingroupstyle.independent_scatter_group(curves)
    local_pens = origingroupstyle.independent_pens(curves, curve_locations)
    style_104 = opju.saved_with_104_styles(raw, curve_locations, stop)
    group_styles = (
        {}
        if spatial or (independent_scatter and not reader.archived_scatter_defaults)
        else origingroupstyle.linked_symbols(
            raw,
            curves,
            scatter_groups=reader.native_group_pens,
            layout=layout,
            detailed=not reader.archived_scatter_defaults,
        )
    )
    auto_y = _automatic_y_stack(layer)
    automatic_stack = reader.native_y_stack and auto_y and layer[251] == 0x42
    stem_styles = origingroupstyle.reference_stems(raw, curves) if automatic_stack else {}
    spectrum_colors, spectrum_mode = {}, None
    if reader.native_group_pens and reader.native_y_stack and auto_y and layer[251] in (0x22, 0x42):
        spectrum_colors, spectrum_mode = origingroupstyle.spectrum_colors(
            raw, curves, layer[251] == 0x22
        )
        group_styles.update(spectrum_colors)
    common_pens = bool(group_styles) and reader.native_group_pens
    # Cartesian axis overrides are optional. Even graphs with no custom
    # ticks can share live pens, including archived panels without style_sources.
    pen_heads = (
        {}
        if auto_y or spatial or waterfall or polar or ternary or grouped
        else origingroupstyle.flat_pens(
            raw, curves, group_styles, symbols=reader.native_group_pens, layout=layout
        )
    )
    palette_owners = {}
    band_groups, group_paints, stack_leader, independent_bands = (
        ({}, {}, None, set())
        if waterfall or spatial or radar
        else origingroupstyle.linked_bands(
            raw, curves, curve_locations, stop, stacked=automatic_stack
        )
    )
    stacked_bands = stack_leader is not None
    if stacked_bands:
        common_pens = True
        ax["line_frame"] = _data_frame(layer)
    group_styles.update(group_paints)

    box_evidence = []
    group_columns = {}
    indexed_symbols = set()
    percentile_notes = {}
    if marginal_histogram:
        row_labels = originboxhist.add_layer(
            raw,
            curves,
            curve_locations,
            stop,
            data,
            use,
            add,
            remember,
            layout if fields is not None else None,
            check_bins=originbox.bin_check(raw, headers, stop),
            styled_labels=reader.native_box_labels,
            notes=diagnostics,
        )
        if cartesian is None:
            raise OriginFormatError("Unresolved marginal reference-line layer")
        sample = series[-1]["x"]
        sample_guides = originreference.sample_percentiles(cartesian, "x", "Y", LINESTYLES)
        for index, (rank, guide) in sample_guides.items():
            name = f"RLY{index}"
            sid = f"reference_{index}"
            # Origin paints these guides behind the box and the bars.
            behind = dict(behind="plot1") if reader.native_box_labels else {}
            add(sid, "line", sample, sample, guide.style, percentile_guide=rank, **behind)
            percentile_notes[name] = dict(
                axes=ax["id"], sample=sample, percentile=rank, y=0, axis_fraction=True
            )
            remember_guide(name, guide, series_id=sid)
    elif distribution_box:
        if ax["xscale"] != "linear" or ax["yscale"] != "linear":
            raise OriginFormatError("Unsupported horizontal distribution scales")
        origindistributionbox.add_layer(
            raw,
            curves,
            curve_locations,
            stop,
            horizontal_settings,
            data,
            use,
            add,
            remember,
            layout if fields is not None else None,
            density=box_kind == "density",
            notes=diagnostics,
            fill=reader.native_density_fill,
        )
        ax.setdefault("tick_columns", {})["y"] = dict(
            ordinal_count=len(curves), include_min=False, unlabelled_step=1.0
        )
    elif raincloud:
        if ax["xscale"] != "linear" or ax["yscale"] != "linear":
            raise OriginFormatError("Unsupported raincloud scales")
        originviolin.add_layer(
            raw,
            curves,
            curve_locations,
            stop,
            horizontal_settings,
            box_spans[0],
            data,
            use,
            add,
            remember,
            layout if fields is not None else None,
            rain=True,
        )
        ax.setdefault("tick_columns", {})["y"] = dict(
            ordinal_count=len(curves), include_min=False, unlabelled_step=1.0
        )
    elif horizontal_settings is not None:
        if not curves or ax["xscale"] != "linear" or ax["yscale"] != "linear":
            raise OriginFormatError("Unsupported horizontal box axes")
        if horizontal_quartiles:
            remaining -= len(curves)  # One ordinal seat per worksheet sample.
            draw_boxes = partial(originquartiles.add_horizontal, cfg_span=box_spans[0])
        else:
            draw_boxes = originbox.add_horizontal
            for _, _, ycol, first, last in curves:
                alias = use(ycol, first, last, skip_missing=True)
                remaining -= len(data[alias]) + 4  # Per-observation strokes and their range.
        if remaining < 0:
            raise OriginFormatError("Horizontal boxes exceed the chart model's cell budget")
        ax.setdefault("tick_columns", {})["y"] = draw_boxes(
            raw,
            curves,
            curve_locations,
            stop,
            horizontal_settings,
            data,
            use,
            add,
            remember,
            layout if fields is not None else None,
        )
    if labeled_pairs:
        row_labels = originprofiles.add_labeled_pairs(
            raw,
            curves,
            curve_locations,
            stop,
            ids,
            data,
            use,
            use_text_group,
            add,
            remember,
            layout,
        )
    elif row_profiles:
        profile_group = originprofiles.add_layer(
            raw,
            curves,
            curve_locations,
            stop,
            ids,
            layout if fields is not None else None,
            data,
            use,
            use_text_group,
            add,
            remember,
            owners=scale_owners,
            leader=profile_leader,
            mean_config=vertical_box if reader.native_profile_means else None,
        )
        if profile_group is not None:
            group_columns[1] = profile_group
    if violin:
        if ax["xscale"] != "linear" or ax["yscale"] != "linear":
            raise OriginFormatError("Unsupported split violin scales")
        originviolin.add_layer(
            raw,
            curves,
            curve_locations,
            stop,
            vertical_box,
            box_spans[0],
            data,
            use,
            add,
            remember,
            layout if fields is not None else None,
        )
    if quartiles:
        originquartiles.add_layer(
            raw,
            curves,
            curve_locations,
            stop,
            vertical_box,
            box_spans[0],
            data,
            use,
            add,
            remember,
            layout if fields is not None else None,
            report_outliers=reader.native_report_outliers,
        )
        if table:
            ax["tick_label_table"] = dict(
                # Bottom clearance in the grouped template scales with the near
                # row's font, independently of the outer row's percentage.
                padding_em=0.375,
                labels=sample_group.names,
                columns=[
                    sr["y"] for sr in series if sr.get("quartile_box", {}).get("part") == "body"
                ],
                **table.spec,
            )
    if mean_connected:
        if ax["xscale"] != "linear" or ax["yscale"] != "linear":
            raise OriginFormatError("Unsupported connected box scale")
        originmeanbox.add_layer(
            raw,
            curves,
            curve_locations,
            stop,
            vertical_box,
            box_spans[0],
            data,
            use,
            add,
            remember,
            layout if fields is not None else None,
            LINESTYLES,
        )
    if notched:
        if ax["xscale"] != "linear" or ax["yscale"] != "linear":
            raise OriginFormatError("Unsupported notched box scale")
        originnotch.add_layer(
            raw,
            curves,
            curve_locations,
            stop,
            data,
            use,
            add,
            remember,
            layout if fields is not None else None,
            cfg=vertical_box,
            cfg_span=box_spans[0],
            diagnostics=diagnostics,
            mean_under_median=reader.native_mean_slots,
        )
    if i_shape:
        if ax["xscale"] != "linear" or ax["yscale"] != "linear":
            raise OriginFormatError("Unsupported I-shaped box scale")
        for _, _, ycol, first, last in curves:
            remaining -= len(data[use(ycol, first, last, skip_missing=True)]) + 16
        if remaining < 0:
            raise OriginFormatError("Box plots exceed the chart model cell budget")
        stored_only = originibox.add_layer(
            raw,
            curves,
            curve_locations,
            stop,
            vertical_box,
            data,
            use,
            add,
            remember,
            layout if fields is not None else None,
            live_summary=reader.native_box_summaries,
        )
        if stored_only:
            diagnostics.append("stored_box_statistics")
    floating = not spatial and any(row[0][76] == 207 for row in curves)
    floating_labels = []
    if floating:
        from . import originfloating

        if (
            (exchange_axes and not grouped_intervals)
            or ax.get("kind", "numeric") != "numeric"
            or ax["xscale"] != "linear"
            or ax["yscale"] != "linear"
        ):
            raise OriginFormatError("Unsupported floating column axes")
        floating_plot = originfloating.bound_columns(
            raw, curves, curve_locations, stop, ids, grouped_rows=grouped_intervals
        )
        bindings = floating_plot.columns

        def use_text(key, first, last):
            worksheet_cells(key)
            text_groups.add(key)
            alias = use(key, first, last)
            if not all(isinstance(v, str) for v in data[alias]):
                raise OriginFormatError("Unresolved worksheet text column")
            return alias

        r, xcol, lower, first, last = curves[0]
        baseline, y = (use(k, first, last) for k in (lower, curves[1][2]))
        x = (
            use_text_group(bindings[62], first, last)
            if grouped_intervals
            else use(xcol, first, last)
        )
        label_key = use_text(bindings[32], first, last)
        if (
            len({len(data[k]) for k in (x, baseline, y, label_key)}) != 1
            or len(data[x]) > opju.MAX_JSON_NODES // 16
        ):
            raise OriginFormatError("Unaligned or oversized floating column worksheet range")
        if grouped_intervals:
            if interval_tick_key != bindings[62]:
                raise OriginFormatError("Unsupported grouped interval label source")
            ax["y_category_column"] = x
            ax["tick_label_pad"] = {"x": 1.0}
            if (
                ax.get("calendar_ticks", {}).get("x", {}).get("interval") == "days"
                and "x_axis_at_y_min" in ax
                and "x_major" in ax.get("tick_marks", {})
            ):
                ax["date_tick_unit_pt"] = unit
            ax["bar_frame"] = _data_frame(layer)
            originfloating.add_grouped_intervals(
                floating_plot.packet,
                r,
                curve_locations,
                x,
                baseline,
                y,
                label_key,
                len(data[x]),
                add,
                remember,
                row_labels,
            )
        elif formats.get("x", (None,))[-1] == 1:
            bind_row_ticks()

        if not grouped_intervals:
            originfloating.add_series(
                r, curve_locations[0], x, baseline, y, LINESTYLES, add, remember
            )
            remember(
                "series:connectors", "visible", layer_record, 187, "floating_connections_visible"
            )
            if not layer[187] & 2:
                patch("axes_0.lines_0", "visible", False)
            label_family = origintext.native_family(r, 118)
            if label_family is None:
                raise OriginFormatError("Unresolved floating column label typeface")
            floating_labels = originfloating.captions(r, x, y, label_key, len(data[x]))
    plot_order = None
    if (
        reader.native_plot_order
        and cartesian
        and not (
            (group_styles and not pen_heads)
            or band_groups
            or automatic_stack
            or automatic_titles
            or exchange_axes
            or waterfall
            or spatial
            or secondary
            or caption_plots
            or group_columns
            or indexed_symbols
            or axis_label_links
        )
    ):
        from . import originplotorder

        plot_order = originplotorder.read(
            raw, curves, curve_locations, stop, texts, text_locations, pen_heads=pen_heads
        )
        if plot_order:
            if pen_heads:
                ids_in_order = plot_order.numbers
                pen_heads = {
                    ids_in_order[i - 1]: ids_in_order[head] - 1 for i, head in pen_heads.items()
                }
                group_styles = {
                    (ids_in_order[i - 1], prop): value for (i, prop), value in group_styles.items()
                }
            curves = plot_order.canonical(curves)
            curve_locations = plot_order.canonical(curve_locations)
            ax["series_order"] = plot_order.series_order()
            if layout is not None:
                layout["plot_order"] = plot_order
    individual_plots = enumerate(curves, 1)
    if distribution and len(curves) == 1 and not curves[0][0][6] & 48:
        from . import origingrouphist

        _, _, target, first, last = curves[0]
        if operands := origingrouphist.difference_operands(raw, records, target):
            result = use(target, first, last)
            left, right = (use_bound_column(key, first, last) for key in operands)
            if (
                result in (left, right)
                or result in slices
                or not len(data[result]) == len(data[left]) == len(data[right])
                or any(
                    y != a - b
                    for y, a, b in zip(data[result], data[left], data[right], strict=True)
                )
            ):
                raise OriginFormatError("Stored difference differs from its worksheet formula")
            differences[result] = [left, right]
        origingrouphist.add(
            raw,
            curves[0],
            curve_locations[0],
            stop,
            cartesian,
            records,
            use,
            use_text_group,
            data,
            add,
            remember,
            layout,
            check_bins=originbox.bin_check(raw, headers, stop),
        )
        individual_plots = ()
    elif distribution:
        origindistribution.add_layer(
            raw,
            curves,
            curve_locations,
            stop,
            data,
            use,
            add,
            remember,
            layout if fields is not None else None,
            OPACITY_STEPS,
            LINESTYLES,
            check_bins=originbox.bin_check(raw, headers, stop, bars=False),
        )
        individual_plots = ()
    elif grouped_bars:
        ax["bar_frame"] = _data_frame(layer)
        originpyramid.add_series(
            raw,
            curves,
            curve_locations,
            stop,
            ids,
            y_category_key,
            records,
            use,
            use_text_group,
            add,
            remember,
            row_labels,
            unit,
        )
        individual_plots = ()
    elif radar:
        originpolar.add_radar(raw, curves, curve_locations, ax, use, add, remember)
        individual_plots = ()
    elif spatial:
        spatial_leader = None
        if matrix_xyz:
            r, begin, end = plot
            extent, shape = cell_grid["extent"], cell_grid["shape"]
            if (
                r[6] & 48
                or r[194:198] != bytes.fromhex("64004000")
                or r[200]
                or r[286]
                or r[425]
                or r[434] >= len(chartmodel.VOLUME_SHAPES)
            ):
                raise OriginFormatError("Unsupported matrix column brush or grouping")
            fraction = opju.uint16(r, opju.COLUMN_HALF_WIDTH) / opju.SPATIAL_BAR_SPAN_STEPS
            key = use_bound_column(curves[0][2])
            for axis in cell_grid.get("manual_bins", {}).values():
                axis["column"] = use_bound_column(axis["column"])
            add(
                "plot1",
                "bar",
                key,
                key,
                dict(
                    facecolor=cell_grid["scale"]["colors"][0],
                    edgecolor=opju.color(r, 210),
                    linewidth=0.5,
                ),
                bar_volume=originspatial._column_volume(
                    key, r, width_fraction=fraction, cell_grid=cell_grid
                ),
            )
            remember("series:plot1", "edgecolor", (begin, end), 210, "color")
            remember("series:plot1", "bar_shape", (begin, end), 434, "bar_shape")
            remember(
                "series:plot1",
                "bar_width",
                (begin, end),
                abs(extent[1] - extent[0]) / shape[1],
                "matrix_bar_width",
            )
        elif xyz_columns:

            def xyz_column(k, first, last):
                if k not in spatial_categories:
                    return use_bound_column(k, first, last)
                return use_text_group(k, first, last)

            add_xyz = (
                partial(originspatial.add_grouped_xyz, owners=z_owners, stack_by=volume_stack)
                if grouped_xyz
                else partial(originspatial.add_gradient_xyz, stop=stop)
            )
            add_xyz(raw, curves, curve_locations, ids, records, data, ax, xyz_column, add, remember)
            base = series[0]
            if base["x"] in spatial_categories:
                ax.update(kind="categorical", category_column=base["x"])
            if base["bar_volume"]["y_column"] in spatial_categories:
                ax["y_category_column"] = base["bar_volume"]["y_column"]
        elif spatial_intervals:
            if spatial_ordinate or ax["xscale"] != "linear" or ax["yscale"] != "linear":
                raise OriginFormatError("Unsupported spatial interval axes")
            originspatial.add_intervals(
                curves,
                curve_locations,
                ids,
                records,
                data,
                ax,
                use_bound_column,
                add,
                remember,
                pens=reader.native_interval_pens,
            )
        elif spatial_bars:
            if (
                spatial_ordinate
                or "source" in camera
                or ax["xscale"] != "linear"
                or ax["yscale"] != "linear"
            ):
                raise OriginFormatError("Unsupported Origin spatial column coordinates")
            if curves[0][1] in spatial_categories:
                ax.update(kind="categorical", category_column=use(curves[0][1], 0, 0))
            originspatial.add_plane_bars(
                raw,
                curves,
                curve_locations,
                records,
                use_bound_column,
                add,
                remember,
                indexed_rows=row_label_key is not None,
                axis=ax,
                rims=reader.native_column_rims,
                key_edges=reader.column_key_edges,
            )
        else:
            owners, spatial_leader = opju.plot_ordinates(
                raw,
                curve_locations,
                stop,
                {0: "axis", 16: "right"},
                "Unsupported spatial ordinate binding",
            )
            if bool(spatial_ordinate) != ("right" in owners) or "axis" not in owners:
                raise OriginFormatError("Unresolved spatial ordinate bindings")

            originspatial.add_series(
                raw,
                curves,
                curve_locations,
                stop,
                use_bound_column,
                add,
                remember,
                camera["camera"],
                ordinates=owners if spatial_ordinate else None,
                shaded=reader.native_shaded_symbols,
            )
        if spatial_ordinate:
            if spatial_ordinate.get("depth_labels") is False:
                camera["camera"]["depth_labels"] = False
                if reader.native_front_ticks and (arm := spatial_ordinate.get("tick_length")):
                    camera["camera"]["front_ticks"] = {
                        "length": arm,
                        "clearance": arm * _TICK_LABEL_ARMS["outward"],
                    }
            # 左右纵轴各记在纵向记录的一侧，单独改过的那根用自己的。
            for tick_gid, edge in (
                ("axes_0.xticks", ("x", "near")),
                ("axes_0.yticks", ("y", "near")),
                ("axes_1.yticks", ("y", "far")),
            ):
                own = spatial_edge_labels.get(edge, {})
                for prop, value in {"fontsize": spatial_ordinate["tick_size"], **own}.items():
                    if prop != "divisor":
                        patch(tick_gid, prop, value)
            span = spatial_ordinate["span"]
            remember("axes:right", "ylim", span, None, "spatial_ordinate")
            remember("axes_1.yticks", "major_step", span, None, "spatial_ordinate")
            patch("axes_1.yticks", "major_mode", "step")
            patch("axes_1.yticks", "major_step", spatial_ordinate["step"])
        # A connector belongs to its bar series. It has no independent
        # worksheet column, depth label or legend key.
        plane_plots = [sr for sr in series if "bar_plane" in sr]
        floor_axes = camera["camera"].get("floor_axes")
        if floor_axes and floor_axes.pop("column_labels"):
            floor_axes["headers"] = [
                {"column": sr["y"], "fallback": labels(curve[2])[1][0]}
                for sr, curve in zip(plane_plots, curves, strict=True)
            ]
        for (dim, side), style in spatial_edge_labels.items():
            if side != "near" or "divisor" not in style:
                continue
            if dim == "z":
                camera["camera"]["depth_divisor"] = style["divisor"]
            else:
                ax.setdefault("tick_divisors", {})[dim] = style["divisor"]
        for dim, style in spatial_tick_styles.items():
            for prop, value in style.items():
                patch(f"axes_0.{dim}ticks", prop, value)
            if "fontsize" in style:
                patch(f"axes_0.{dim}ticks", "fontfamily", origintext.INHERITED_FAMILY)
        if spatial_titles:

            def plain_labels(key):
                record, values = labels(key)
                return record, tuple(origintext.scientific_text(v) for v in values)

            for edge in ("XB", "YL", "ZF", "YR", "ZB", "XT"):
                if edge not in spatial_titles:
                    continue
                style, span, sides, tick_size, flags, plane_title = spatial_titles[edge]
                dim, native = edge[0].lower(), style["text"]
                title_binding = {}
                projected_link = {}
                if matrix_xyz and native == f"%(?{dim.upper()})":
                    text = matrix_titles[dim]
                elif grouped_xyz and dim == "z" and native.replace(" ", "") == "%(?Z,@LC)":
                    plot_owner = next(
                        sr
                        for sr in series
                        if (sr["bar_volume"].get("depth_axis") == "secondary") == (edge == "ZB")
                    )
                    title_binding = dict(column=plot_owner["y"], header="comment")
                    text = column_metadata.get(plot_owner["y"], {}).get("comment", "")
                elif (spatial_intervals or xyz_columns) and native == f"%(?{dim.upper()})":
                    key = {
                        "x": ids[opju.uint16(curves[0][0], 77)],
                        "y": curves[0][1],
                        "z": curves[0][2],
                    }[dim]
                    _, values = plain_labels(key)
                    mode = _automatic_title_option(header)
                    text = _column_caption(mode, values)
                    if worksheet_titles:
                        projected_link = _worksheet_label(key, values[0], mode)
                elif native == "%(?Z)":
                    text = "Z"
                else:
                    # XYY plots store depth titles such as %(2Y). Their units
                    # follow the page title settings, independent of the legend.
                    linked = (
                        worksheet_titles
                        and not (matrix_xyz or grouped_xyz or spatial_intervals or xyz_columns)
                        and all(c[0][76] in (203, 204) for c in curves)
                    )
                    text = _caption(
                        origintext.scientific_text(native, lowered=True),
                        curves,
                        plain_labels,
                        header,
                        replay_format,
                        diagnostics,
                        parameters=parameters,
                        worksheet_link=projected_link if linked else None,
                        projected_title=linked,
                        first_plot_title=linked,
                        named=captioned,
                        automatic_y_plot=owners.index("right" if edge == "YR" else "axis") + 1
                        if spatial_ordinate and dim == "y"
                        else None,
                    )
                if (
                    (floor_axes or "back_planes" in camera["camera"])
                    and not text
                    and not title_binding
                ):
                    continue
                item = dict(
                    axis=dim,
                    sides=sides,
                    text=text,
                    fontsize=style["fontsize"],
                    rotation=style["rotation"] % 360,
                    visible=style["visible"],
                    offset_em=[style["normal_offset"] / 100, style["along_offset"] / 100],
                    tick_gap=20 if flags & (1 << 27) else 5,
                    # 轴标题按它自己那一侧刻度标签的字号让位。
                    tick_fontsize=spatial_edge_labels.get(
                        (dim, "far" if edge == "YR" else "near"), {}
                    ).get("fontsize", tick_size),
                    **title_binding,
                )
                if (
                    "spatial_ticks" in camera["camera"]
                    and "edges" not in camera["camera"]["spatial_ticks"]
                ):
                    item["orientation"] = "axis_plane" if plane_title else "screen"
                if (
                    not spatial_tick_styles
                    and (spatial_intervals or xyz_columns)
                    and dim in ("x", "y")
                ):
                    patch(f"axes_0.{dim}ticks", "fontsize", tick_size)
                if dim == "y" and not flags & (1 << 17):
                    del item["tick_fontsize"]
                    item["tick_gap"] += tick_size / 2
                if (
                    projected_link
                    and (resolved := caption_column(projected_link))
                    and chartmodel.caption_part(resolved, column_metadata) == text
                ):
                    item["worksheet_label"] = resolved
                elif (
                    not (spatial_intervals or xyz_columns)
                    and dim == "y"
                    and native == "%(?Y)"
                    and _automatic_title_option(header) in ("LN", "LM")
                ):
                    key = next(sr["y"] for sr in series if sr["kind"] in ("line", "bar"))
                    _, (short, name, unit_text, _) = plain_labels(curves[0][2])
                    if not unit_text:
                        item.update(column=key, header="comment", text=name or short)
                if spatial_ordinate and dim == "y" and native.replace(" ", "") == "%(?Y,@LC)":
                    owner = owners.index("right" if edge == "YR" else "axis")
                    line = next(sr for sr in series if sr["id"] == f"plot{owner + 1}")
                    item.update(column=line["y"], header="comment", text="")
                index = len(ax.setdefault("spatial_titles", []))
                ax["spatial_titles"].append(item)
                gid = f"axes_0.texts_{index}"
                if (
                    "spatial_ticks" in camera["camera"]
                    and "edges" not in camera["camera"]["spatial_ticks"]
                ):
                    patch(gid, "fontfamily", origintext.INHERITED_FAMILY)
                for prop, enabled in originspatialtitles.FONT_FACES.items():
                    if prop in style:
                        remember(gid, prop, span, edge, "spatial_title")
                        if style[prop] is None:
                            diagnostics.append("text_appearance")
                        elif style[prop]:
                            patch(gid, prop, enabled)
                if "underline" in style and style["underline"] is not False:
                    diagnostics.append("text_appearance")
                if "color" in style:
                    remember(gid, "color", span, edge, "spatial_title")
                    try:
                        ink = opju.color(style["color"].to_bytes(4, "little"), 0)
                    except OriginFormatError:
                        diagnostics.append("text_appearance")
                    else:
                        if ink != "#000000":
                            patch(gid, "color", ink)
                for prop in ("text", "fontsize", "visible", "rotation", "pos_frac"):
                    remember(gid, prop, span, edge, "spatial_title")
        if (
            reader.native_band_end_labels
            and spatial_leader is not None
            and curves[0][0][76] == 204
            and not spatial_ordinate
        ):
            bands = [s for s in series if s.get("to_axis_floor")]
            if len(bands) == len(curves):
                try:
                    lines = [s for s in series if s["kind"] == "line" and s["axes"] == ax["id"]]
                    _band_end_labels(
                        raw,
                        spatial_leader,
                        curves,
                        curve_locations,
                        bands,
                        lines,
                        labels,
                        ax,
                        remember,
                    )
                except (OriginFormatError, UnicodeDecodeError):
                    if any(c[0][372] & 16 for c in curves):
                        raise
        individual_plots = ()
        if "palette" in camera["camera"]:
            diagnostics.append("symbol_appearance")
    elif waterfall:

        def waterfall_scale(at):
            limit = curve_locations[1][0] if len(curve_locations) > 1 else stop
            scale, table = originmatrix.palette(opju.plot_settings(raw, at, limit))
            coordinates = {}
            bar = read_colorbar(scale, table, coordinates, layer_scale=projection_scale)
            return scale, table, bar, coordinates

        if not reader.native_waterfall_planes:
            waterfall = replace(waterfall, floor_fill=None)
        originwaterfall.add_series(
            raw,
            curves,
            curve_locations,
            ax,
            waterfall,
            use,
            add,
            remember,
            LINESTYLES,
            depth_frames[2],
            waterfall_scale,
            bind_color_scale,
            unit,
            projection_scale,
        )
        if not reader.native_depth_plane:
            ax["depth_projection"].pop("labels_in_plane", None)
        if not reader.native_depth_label_shift:
            for edge in ax["depth_projection"].get("edges", {}).values():
                edge.pop("label_shift_em", None)
        diagnostics.append("axis_format")
        individual_plots = ()
    elif arrow_rows:
        ax["row_tick_labels"] = {"y": row_label_key}
        ax["line_frame"] = _data_frame(layer)
        # Row labels clear the live tick arm, including on the opposite edge.
        ax.setdefault("tick_label_pad", {})["y"] = dict(_TICK_LABEL_ARMS)
        originarrows.add_series(
            raw,
            curves,
            curve_locations,
            row_label_key,
            use,
            add,
            remember,
            stroked_heads=reader.native_stroked_heads,
        )
        individual_plots = ()
    elif labeled_pairs:
        individual_plots = enumerate(curves[2:], 3)
    elif (
        floating
        or horizontal_settings is not None
        or i_shape
        or violin
        or grouped_box
        or mean_connected
        or row_profiles
    ):
        individual_plots = ()
    xy_ranges, max_range = {}, {}
    gap_policy = "connect" if header[56] & 64 else "break"
    if (
        reader.native_curve_gaps
        and not row_plots
        and not (
            ternary
            or polar
            or spatial
            or waterfall
            or auto_y
            or layer[251:252] == b"\x22"
            or labeled_pairs
            or stacked_bands
            or stem_styles
            or category_key
            or y_category_key
            or exchange_axes
            or has_native_means
        )
    ):
        xy_ranges, max_range = origincolumns.curve_row_ranges(curves, columns, band_groups)
    if layout is not None and (xy_ranges or radar):
        # A whole-column XY range may end at an explicit worksheet row or follow
        # it automatically (zero). A filtered or sliced use cannot own its tail.
        owners = {}
        partial_columns = set()
        for i, ((_, xkey, ykey, first, last), span) in enumerate(
            zip(curves, curve_locations, strict=True), 1
        ):
            for key in (xkey, ykey):
                if (
                    (radar or i in xy_ranges)
                    and first == 0
                    and (last == 0 or last >= records[key].used)
                ):
                    owners.setdefault(key, []).append((span, last))
                else:
                    partial_columns.add(key)
        layout["radar_row_ranges" if radar else "xy_row_ranges"] = {
            key: spans for key, spans in owners.items() if key not in partial_columns
        }
    map_members = {}
    visibility_plots = set()
    hidden_plots = {f"plot{i}" for i in concealed}

    def has_display_flag(r):
        return r[38] in (0x20, 0x21, 0x60, 0x61)

    def bind_plot_display(sid, r, record, style):
        if has_display_flag(r):
            visibility_plots.add(sid)
            remember("series:" + sid, "visible", record, 38, "plot_visible")
            if sid in hidden_plots:
                style["visible"] = False

    individual_plots = list(individual_plots)
    for i, (r, xcol, ycol, first, last) in individual_plots:
        if r[76] == 206:
            y = use(ycol, first, last, skip_missing=True)
            remaining -= len(data[y]) + 20  # display coordinates and box geometry
            if remaining < 0:
                raise OriginFormatError("Box plots exceed the chart model's cell budget")
            limit = curve_locations[i][0] if i < len(curves) else stop
            results, summary = originbox.add_box(
                raw,
                curve_locations[i - 1],
                limit,
                r,
                i,
                y,
                data,
                add,
                remember,
                reader.native_box_summaries,
            )
            if mean_style:
                mean_samples.append(originbox.mean_sample(y, i, results, data[y]))
            if summary:
                box_evidence.append(results.averaged_percentiles(data[y]))
            if layout is not None and fields is not None:
                layout.setdefault("box_histograms", []).append((y, results))
                if summary:
                    layout.setdefault("box_summaries", {})[results.frame] = (y, summary)
            diagnostics.append("box_layout")
            continue
        typ = r[76]
        if i in xy_ranges:
            end = xy_ranges[i]
            x, y = (
                use(
                    key,
                    first,
                    last if end == max_range[key, first, last] else end,
                    nullable=True,
                    row_end=end,
                )
                for key in (xcol, ycol)
            )
        else:
            x = use(xcol, first, last)
            y = use(ycol, first, last, nullable=bool(stacks) and typ in (203, 213))
        if len(data[x]) != len(data[y]):
            if typ not in (126, 200, 201, 202) or r[28] == 2:
                raise OriginFormatError("Unaligned plotted columns")
            # A line or symbol needs both coordinates on the same worksheet row.
            # Keep the longer column for other plots and bind this plot to its
            # observed prefix.
            common_end = first + min(len(data[x]), len(data[y]))
            if len(data[x]) > len(data[y]):
                x = use(xcol, first, common_end)
            else:
                y = use(ycol, first, common_end)
        sid = f"plot{i}"
        record = curve_locations[i - 1]
        owner = "series:" + sid
        if has_display_flag(r) and not r[38] & 0x40:
            hidden_plots.add(sid)
        if typ == 124:
            if (
                len(curves) != 1
                or spatial
                or polar
                or ternary
                or exchange_axes
                or ax.get("kind", "numeric") != "numeric"
            ):
                raise OriginFormatError("Unsupported bar map axes")
            keys, spec, brushes, pen = originbarmap.read(raw, r, record[1], stop, ids, records)
            members = [use_bound_column(key, first, last) for key in keys]
            stack = dict(anchor_y=y, members=members, **spec)
            for number, (column, (ink, span, offset), key) in enumerate(
                zip(members, brushes, keys, strict=True), 1
            ):
                member_id = f"{sid}_segment{number}"
                add(
                    member_id,
                    "bar",
                    x,
                    column,
                    dict(facecolor=ink, **pen),
                    anchored_stack=stack,
                )
                remember("series:" + member_id, "facecolor", span, offset, "point_color")
                map_members[i, number] = member_id, key, column
            diagnostics.append("bar_map_appearance")
            continue
        if stem_styles:
            # The grouped dropline pen belongs to the first plot. Automatic ink
            # uses each member's symbol palette slot; explicit ink is shared.
            head = curves[0][0]
            head_span = curve_locations[0]
            marker, shape_slot = stem_styles[i, "marker"]
            symbol_color, ink_slot = stem_styles[i, "markeredgecolor"]
            style = dict(marker=marker, markeredgewidth=0)
            links = {}
            remember(owner, "marker", record, (23, shape_slot), "group_marker")
            if head[166:170] == opju.AUTO_COLOR:
                style["color"] = symbol_color
                remember(owner, "color", record, (306, ink_slot), "group_color")
            else:
                style.update(markeredgecolor=symbol_color, markerfacecolor=symbol_color)
                remember(owner, "color", head_span, 166, "shared_color")
                if i == 1:
                    style["color"] = opju.color(head, 166)
                else:
                    links["color"] = "plot1"
            for prop, at in (("linewidth", 164), ("markersize", 25)):
                remember(owner, prop, head_span, at, "shared_points")
                if i == 1:
                    style[prop] = opju.uint16(head, at) / 500
                else:
                    links[prop] = "plot1"
            add(
                sid,
                "line",
                x,
                y,
                style,
                event_span=dict(axis="y", baseline=0),
                marker_geometry=originrowgroups.paired_markers(),
                **({"style_sources": links} if links else {}),
            )
            continue
        if typ == 201 and r[28] == 1:
            raise OriginFormatError("Unresolved native drop-line baseline")
        if typ == 243:
            if len(curves) != 1 or polar or ternary or exchange_axes:
                raise OriginFormatError("Unsupported triangulated contour coordinates")
            packet = opju.plot_settings(raw, record[1], stop)
            scale, table = originmatrix.palette(packet, contour=True)
            coordinates = {}
            title = _column_caption("LM", labels(ycol)[1])
            bar = read_colorbar(
                scale,
                table,
                coordinates,
                mapped_title=title,
                layer_rect=frame_rect,
            )
            scale["column"] = y
            horizontal = use_bound_column(ids.get(opju.uint16(r, 77)), first, last)
            add(sid, "contour", horizontal, x, {}, contour_scale=scale)
            bind_color_scale(sid, table, bar, coordinates)
            continue
        if typ == 112:
            if ax["xscale"] != "linear" or ax["yscale"] != "linear" or ternary:
                raise OriginFormatError("Unsupported coordinate system for native regions")
            end = curve_locations[i][0] if i < len(curves) else stop
            originregions.add_region(
                raw,
                record,
                end,
                ids,
                r,
                sid,
                x,
                y,
                first,
                last,
                use_bound_column,
                add,
                remember,
                LINESTYLES,
            )
            continue
        if horizontal_bars:
            if (
                len(curves) != 1
                or typ != 215
                or xcol != y_category_key
                or r[6] & 48
                or r[156]
                or r[206]
                or r[207]
            ):
                raise OriginFormatError("Unsupported horizontal bar grouping or brush")
            style = dict(
                edgecolor=opju.color(r, 210),
                linewidth=opju.uint16(r, 208) / 500,
                bar_width=opju.uint16(r, opju.COLUMN_HALF_WIDTH) / opju.COLUMN_SPAN_STEPS,
            )
            if r[194:198] == bytes.fromhex("64004000") and r[FILL_FLAGS] == 12:
                binding = opju.plot_column_bindings(raw, record[1], stop, ids, 0x74, roles={40})
                source = use_bound_column(binding.columns[40], first, last)
                scale, _ = originmatrix.palette(binding.packet)
                options = {"fill_scale": {"column": source, **scale}}
                if r[372] & 16:
                    if (
                        r[372] != 18
                        or r[130:134] != bytes.fromhex("01000300")
                        or opju.uint16(r, 124)
                    ):
                        raise OriginFormatError("Unsupported horizontal bar value label placement")
                    label_style, family = originplotlabel.row_label_style(r)
                    number_format = origincolumns.worksheet_number_format(raw, records[ycol])
                    label_ink = "auto" if r[134:138] == opju.AUTO_COLOR else opju.color(r, 134)
                    for row in range(len(data[y])):
                        name = f"{sid}_value{row + 1}"
                        item = dict(
                            id=name,
                            node=name,
                            text="",
                            color=label_ink,
                            **label_style,
                            bar_value=dict(series=sid, row=row, number_format=number_format),
                        )
                        row_labels.append((item, {"fontfamily": family}))
                style.update(
                    alpha=(OPACITY_STEPS - r[FILL_TRANSPARENCY]) / OPACITY_STEPS,
                    alpha_steps=OPACITY_STEPS,
                )
                remember(owner, "alpha", record, FILL_TRANSPARENCY, "bar_opacity")
            else:
                from . import originbarcolors

                if r[FILL_TRANSPARENCY]:
                    raise OriginFormatError("Unsupported translucent gradient brush")
                # r[200] is the direction of a flat bar's ramp; 3D bars use the same
                # brush and are read elsewhere. Only 2 matches a checked page: the
                # ramp runs along the value axis from its first colour. Origin 2027
                # draws 0 and 3 reversed and gives 0 and 1 an upright legend sample.
                colors, palette, first_stop = originbarcolors.gradient(raw, record[1], stop, r)
                if r[200] == 2 or not reader.native_flat_ramps:
                    options = {"bar_gradient": colors}
                    remember(owner, "facecolor", palette, first_stop, "gradient_start")
                else:
                    # Keep the page: a flat first colour and a notice, never a
                    # ramp that may run the other way.
                    options = {}
                    style["facecolor"] = colors[0]
                    if "drawing_overlay" not in diagnostics:
                        diagnostics.append("drawing_overlay")
            if not r[372] & 16:
                bind_plot_display(sid, r, record, style)
            add(sid, "bar", y, x, style, orientation="horizontal", **options)
            remember(owner, "bar_thickness", record, opju.COLUMN_HALF_WIDTH, "category_width")
            remember(owner, "linewidth", record, 208, "points")
            remember(owner, "edgecolor", record, 210, "color")
            continue
        if typ in (203, 213):
            symbol_palette = (i, "markeredgecolor") in column_paints
            column_top = symbol_palette or (i, "linecolor") in column_paints
            if r[425] & 0x60 and not column_top:
                raise OriginFormatError(
                    "Column-top symbols or connecting lines require their native sources"
                )
            limit = curve_locations[i][0] if i < len(curves) else stop
            if layer[186] & 16:
                if (
                    bridge_axis is None
                    or typ != 203
                    or len(curves) != 1
                    or stacks
                    or xcol != category_key
                    or r[17] != 96
                    or r[194:198] != bytes.fromhex("64010008")
                    or layer[186] != 16
                    or r[206]
                    or r[207]
                    or r[156]
                    or r[FILL_TRANSPARENCY]
                    or column_top
                    or exchange_axes
                ):
                    raise OriginFormatError("Unsupported bridge column style or grouping")
                key = panel_column
                group = (x if key == xcol else use_text_group(key, first, last)) if key else None
                rows = originbridge.subtotal_rows(raw, layer_end, record[0])
                palette, frame, slot = originbridge.fill(raw, record[1], limit, ids, ycol)
                spec = dict(subtotal_rows=rows, colors=palette)
                if group:
                    spec["group_column"] = group
                    spec["panel_header"] = originbridge.panel_header(
                        raw, layer_end, record[0], cartesian, axis_frames[4], prefixes=prefixes
                    )
                    strip_span = axis_frames[4][1:]
                    remember("panel_strip", "fontsize", strip_span, 21, "integer_points")
                    remember("panel_strip", "fontfamily", strip_span, 17, "tick_family")
                    remember("panel_strip", "color", strip_span, 362, "text_color")
                    for prop in originaxisstyle.TICK_FACE:
                        remember(
                            "panel_strip",
                            prop,
                            strip_span,
                            originaxisstyle.TICK_FACE_OFFSET,
                            "tick_" + prop,
                        )
                    remember(
                        "panel_strip",
                        "facecolor",
                        (cartesian.length_at, cartesian.end),
                        ("x", "far"),
                        "panel_fill",
                    )
                follows = r[210:214] == bytes.fromhex("fcffffff")
                style = dict(
                    bar_width=opju.uint16(r, opju.COLUMN_HALF_WIDTH) / opju.COLUMN_SPAN_STEPS,
                    edgecolor="face" if follows else opju.color(r, 210),
                    linewidth=opju.uint16(r, 208) / 500,
                )
                add(sid, "bar", x, y, style, bridge=spec)
                remember(
                    owner, "facecolor", frame, (y, group, tuple(rows), slot), "bridge_bar_fill"
                )
                remember(owner, "bar_width", record, opju.COLUMN_HALF_WIDTH, "category_width")
                remember(owner, "linewidth", record, 208, "points")
                remember(owner, "edgecolor", record, 210, "color")
                continue
            width_key, width_settings = opju.bound_bar_width(raw, record[1], limit, ids, ycol)
            # A connecting line supplies its pen to the whole set of
            # bars, symbols and error strokes. Otherwise the body controls
            # the opacity and a plain column owns its own Y interval.
            native_alpha, shared_outline = originreplay.column_controls(
                reader.saved_column_pens, sid, caption_layer
            )
            head = curves[0][0] if stacks else r
            common_line = column_top and bool(head[425] & 64)
            pen = None
            if (
                native_alpha
                and head[76] == 203
                and head[FILL_FLAGS] == 12
                and width_key is None
                and (i, "hatch") not in column_paints
                and ((i, "color") not in column_paints or common_line)
            ):
                span = curve_locations[0] if stacks else record
                pen = (
                    "plot1" if stacks else sid,
                    head,
                    span,
                    LINE_TRANSPARENCY if common_line else FILL_TRANSPARENCY,
                )
            # 单个柱图自己存的图案。只认普通的不透明柱，别的组合没有样本。
            own_hatch = (
                r[206] in origingroupstyle.COLUMN_HATCHES
                and r[206] != 0
                and r[76] == 203
                and not (stacks or column_top or width_key is not None)
                and not (r[FILL_TRANSPARENCY] or r[LINE_TRANSPARENCY])
            )
            if (
                (r[206] and not own_hatch and (i, "hatch") not in column_paints)
                or r[207]
                or (r[LINE_TRANSPARENCY] and not (common_line and pen))
                or (r[FILL_TRANSPARENCY] and not stacks and width_key is None and not pen)
            ):
                raise OriginFormatError("Unsupported patterned or transparent column style")
            parent_key = (xcol, ycol, first, last)
            if parent_key in bars:
                raise OriginFormatError("Ambiguous native column error parent")
            bars[parent_key] = (sid if stacks else None, pen)
            if stacks:
                if width_key is not None:
                    raise OriginFormatError("Unsupported worksheet-bound column style")
                style, links = origingroupstyle.column_body(
                    i,
                    sid,
                    head,
                    record,
                    curve_locations[0],
                    column_paints,
                    column_style_owners,
                    remember,
                    shared_outline=shared_outline,
                    controls_visibility=reader.native_column_bodies and column_top,
                    edge_scale=column_text_scale if reader.native_column_edge_scale else 1,
                )
                x_source = x if stacks[0].get("x_mode") == "data" else None
                remember(
                    owner,
                    "bar_width",
                    curve_locations[0],
                    (opju.COLUMN_HALF_WIDTH, stack_count, x_source),
                    "cluster_width",
                )
                if not column_top and not scale_owners:
                    bind_plot_display(sid, r, record, style)
                    if not layer[104] & 32:
                        ax["collapse_hidden_columns"] = True
                add(
                    sid,
                    "bar",
                    x,
                    y,
                    style,
                    indexed_stack=stacks[i - 1],
                    axes=scale_owners[i - 1] if scale_owners else "axis",
                    **({"style_sources": links} if links else {}),
                )
                from .originbarcolors import bind_group_points

                claimed_points |= bind_group_points(
                    raw,
                    headers,
                    stop,
                    range(first, first + len(data[y])),
                    patch,
                    remember,
                    i - 1,
                    series,
                )
                origingroupstyle.bind_column_opacity(series[-1], pen, remember)
                if i == 1:
                    connector_pen = pen if common_line else None
                if r[425] & 0x60:
                    line_id = f"top{i}"
                    top_style = origingroupstyle.column_top(
                        i,
                        r,
                        head,
                        record,
                        curve_locations[0],
                        column_paints,
                        "series:" + line_id,
                        remember,
                        LINESTYLES,
                    )
                    top_series[sid] = (line_id, x, y, top_style)
                if i == len(column_group):
                    first_top = len(series)
                    origingroupstyle.add_column_tops(
                        top_series, add, marker_profiles=symbol_palette
                    )
                    for member in series[first_top:]:
                        origingroupstyle.bind_column_opacity(member, connector_pen, remember)
                continue
            follows_fill = category_key is not None and r[210:214] == b"\xfc\xff\xff\xff"
            style = dict(
                edgecolor="face" if follows_fill else opju.color(r, 210),
                linewidth=opju.uint16(r, 208) / 500,
            )
            bar_bindings = {}
            if width_key is not None:
                if i not in width_fractions or r[FILL_FLAGS] != 12:
                    raise OriginFormatError("Unsupported worksheet-bound column style")
                bar_bindings["width_column"] = use_bound_column(width_key, first, last)
                style.update(
                    alpha=(OPACITY_STEPS - r[FILL_TRANSPARENCY]) / OPACITY_STEPS,
                    alpha_steps=OPACITY_STEPS,
                )
                remember(owner, "alpha", record, FILL_TRANSPARENCY, "bar_opacity")
            if width_key is not None and r[194:198] == bytes.fromhex("64004000"):
                scale, _ = originmatrix.palette(width_settings)
                bar_bindings["fill_scale"] = {"column": y, **scale}
            elif r[194:198] == bytes.fromhex("64040008"):
                from .originbarcolors import signed_fill

                inks, packet, slot = signed_fill(raw, record[1], limit)
                bar_bindings["signed_fill"] = inks
                remember(owner, "facecolor", packet, (y, slot), "signed_bar_fill")
            else:
                style["facecolor"] = opju.color(r, 194)
            if width_key is None:
                if i in row_plots:
                    bar_bindings["row_x_start"] = first + 1
                if category_key is not None or i in row_plots:
                    remember(owner, "bar_width", record, opju.COLUMN_HALF_WIDTH, "category_width")
                    style["bar_width"] = width_fractions[i]
                elif i in width_fractions and reader.native_column_widths:
                    remember(owner, "bar_width", record, x, "relative_column_width")
                    style["bar_width_fraction"] = width_fractions[i]
                else:
                    if i in width_fractions:
                        remember(owner, "bar_width", record, x, "relative_column_width")
                    if nominal_width is not None:
                        style["bar_width"] = nominal_width
                    diagnostics.append("bar_width")
            for prop, off in (("facecolor", 194), ("edgecolor", 210), ("linewidth", 208)):
                if prop != "facecolor" or "signed_fill" not in bar_bindings:
                    remember(owner, prop, record, off, "points" if prop == "linewidth" else "color")
            if own_hatch and (i, "hatch") not in column_paints:
                origingroupstyle.plain_hatch(owner, r, record, style, remember)
            bind_plot_display(sid, r, record, style)
            add(sid, "bar", x, y, style, **bar_bindings)
            if "facecolor" in style and width_key is None:
                from . import originbarcolors

                rows = range(first, first + len(data[y]))
                if len(curves) == 1:
                    claimed_points |= (
                        originbarcolors.bind_points(raw, headers, stop, rows, patch, remember)
                        or set()
                    )
                else:
                    claimed_points |= (
                        originbarcolors.bind_group_points(
                            raw, headers, stop, rows, patch, remember, i - 1, series
                        )
                        or set()
                    )
            origingroupstyle.bind_column_opacity(series[-1], pen, remember)
            continue
        if typ == 231:
            # Y error DataPlots store their parent's Y in the usual X slot,
            # and the original X column ID next to the plot type.
            source_x = ids.get(opju.uint16(r, 77))
            parent_key = (source_x, xcol, first, last)
            parent, pen = bars.get(parent_key, (None, None))
            symbols = xy_parents.get(parent_key, ())
            if symbols and (len(symbols) != 1 or parent_key in bars):
                raise OriginFormatError("Ambiguous native error bar parent")
            symbol = symbols[0][0]["id"] if symbols else None
            attached = (parent is not None or symbol is not None) and r[37] == 48
            cap = opju.uint16(r, 25)
            band = origingroupstyle.error_band(r)
            if (
                r[17] not in (0, 1)
                or (band and (not symbol or r[18] or r[28] not in (0, 2)))
                or (symbol and not band and symbols[0][0]["kind"] != "scatter")
                or (parent_key not in bars and not (symbol and attached))
                or r[23] not in ERROR_DIRECTIONS
                or r[27] != 1
                or (not attached and (r[37] != 16 or cap or parent is not None))
                or any(v < 0 for v in data[y])
            ):
                raise OriginFormatError("Unsupported native error bar geometry or parent")
            style = dict(linewidth=opju.uint16(r, 21) / 500, linestyle="none")
            if not band:
                style["capsize"] = cap / 1000
            bindings = {}
            attachment = {"symbol": symbol} if symbol else {"series": parent}
            if symbol and symbols[0][0]["kind"] == "scatter":
                scatter, scatter_record, scatter_header = symbols[0]
                if scatter_header[24] or any(scatter_header[314:316]):
                    raise OriginFormatError("Unsupported native error symbol brush")
                scatter["marker_geometry"] = originrowgroups.column_markers()
                scatter["style"].update(markeredgewidth=0, alpha_steps=OPACITY_STEPS)
                # Individual arms follow the symbol pen. A connected band
                # has an independent brush; its edges ignore symbol opacity.
                alpha_owner = scatter.get("style_sources", {}).get("alpha", symbol)
                if alpha_owner == symbol:
                    scatter["style"]["alpha"] = (
                        OPACITY_STEPS - scatter_header[SYMBOL_TRANSPARENCY]
                    ) / OPACITY_STEPS
                remember(
                    "series:" + symbol,
                    "alpha",
                    scatter_record,
                    SYMBOL_TRANSPARENCY,
                    "shared_opacity",
                )
                if not band:
                    remember(owner, "alpha", scatter_record, SYMBOL_TRANSPARENCY, "shared_opacity")
                    bindings["style_sources"] = {"alpha": alpha_owner}
                    style["alpha_steps"] = OPACITY_STEPS
            if band:
                if r[28] == 2:
                    attachment["band_fill"] = (
                        65
                        if r[FILL_ABOVE_CURVE : FILL_ABOVE_CURVE + 4] == opju.AUTO_COLOR
                        else opju.color(r, FILL_ABOVE_CURVE)
                    )
                    style.update(
                        alpha=(OPACITY_STEPS - r[FILL_TRANSPARENCY]) / OPACITY_STEPS,
                        alpha_steps=OPACITY_STEPS,
                    )
                    remember(owner, "alpha", record, FILL_TRANSPARENCY, "bar_opacity")
                else:
                    attachment["band_fill"] = "none"
            if parent in top_series and "marker" in top_series[parent][3]:
                attachment["marker_edge"] = top_series[parent][0]
            if attached and r[362:366] == opju.AUTO_COLOR:
                attachment["color"] = "edge"
            else:
                style["color"] = opju.color(r, 362)
            if attached and not band:
                remember(owner, "capsize", record, 25, "points")
                style["cap_thickness"] = "linewidth"
                remember(owner, "cap_thickness", record, 21, "shared_points")
            if r[23] != 3:
                style["error_direction"] = ERROR_DIRECTIONS[r[23]]
            remember(owner, "color", record, 362, "color")
            remember(
                owner,
                "linewidth",
                record,
                21,
                "shared_points" if attached and not band else "points",
            )
            bind_plot_display(sid, r, record, style)
            add(
                sid,
                "errorbar",
                use(source_x, first, last),
                x,
                style,
                yerr=y,
                behind=symbol if band else None,
                **bindings,
                **({"error_anchor" if symbol else "bar_anchor": attachment} if attached else {}),
            )
            origingroupstyle.bind_column_opacity(series[-1], pen, remember)
            continue
        if typ == 201 and originsquares.has_worksheet_labels(r):

            def use_square_label(key):
                values = worksheet_cells(key)
                if any(isinstance(value, str) for value in values):
                    columns[key] = [
                        "" if not isinstance(v, str) and opju.is_missing(v) else v for v in values
                    ]
                    text_groups.add(key)
                    if layout is not None and records[key].mixed_cells:
                        layout.setdefault("mixed_label_records", set()).add(records[key])
                    return use(key, first, last)
                return use(key, first, last, nullable=True)

            square = originsquares.read(
                raw,
                record[1],
                curve_locations[i][0] if i < len(curves) else stop,
                r,
                ids,
                unit,
                use_square_label,
                lambda key: use_bound_column(key, first, last, nullable=True),
                device_faces=reader.native_device_faces,
            )
            if square:
                spec, table = square
                add(sid, "scatter", x, y, {}, square_cells=spec)
                if spec["edgecolor"] != "none":
                    remember(owner, "edgecolor", record, 306, "color")
                if table:
                    coords = {}
                    bar = (
                        read_colorbar(spec["scale"], table, coords)
                        if spec["fill"] == "scale"
                        else None
                    )
                    bind_color_scale(sid, table, bar, coords)
                continue
        if radial_bubbles:
            if len(curves) != 1:
                raise OriginFormatError("Unresolved mixed polar bubble layer")
            scale, opacity, color_frame, color_slots = originbubbles.radial(
                raw, headers, stop, record[1], ids, r, rect, use_bound_column, first, last, ycol
            )
            # 气泡大小图例的三段引线和新读法的外圈一起启用，旧图照原样画。
            if "category_rim" in ax["polar"] and "range_count" in scale.get("size_key", {}):
                scale["size_key"]["stepped_leader"] = True
            add(sid, "scatter", x, y, {"alpha": opacity}, point_scale=scale)
            group_columns[i] = y
            diagnostics.append("text_appearance")
            if layout is not None:
                layout.setdefault("bubble_weights", set()).add(scale["size_column"])
            remember(owner, "alpha", record, 313, "opacity")
            remember(owner, "cmap", color_frame, color_slots, "category_palette")
            remember(owner, "edgecolor", record, 306, "color")
            remember(
                owner,
                "size",
                record,
                (scale["size_column"], scale["float32_diameter_unit"], scale["edgewidth"]),
                "bubble_area",
            )
            continue
        if ternary and typ == 201 and r[306:310] == bytes.fromhex("64020008"):
            if len(curves) != 1 or not cyclic:
                raise OriginFormatError("Unsupported density plot projection")
            if not POINT_DENSITY_COLOURS:
                raise OriginFormatError("Unsupported point density colouring")
            a = use_bound_column(ids.get(opju.uint16(r, 77)), first, last)
            scale, table, colorbar, coordinates = originbubbles.density(
                raw, stop, record[1], ids, r, frame_rect, triangle, read_colorbar=read_colorbar
            )
            add(sid, "scatter", a, x, {}, ternary={"z": y, "x_vertex": x_vertex}, point_scale=scale)
            remember(owner, "size", record, (25, scale["diameter_step"]), "symbol_area")
            bind_color_scale(sid, table, colorbar, coordinates)
            diagnostics.append("density_estimate")
            continue
        if typ == 201 and y_category_key and r[25:27] == bytes.fromhex("6500"):
            if len(curves) != 1:
                raise OriginFormatError("Unresolved mixed bubble layers")
            scale, table, colorbar, coordinates, symbol_width = originbubbles.read(
                raw,
                headers,
                stop,
                record[1],
                ids,
                r,
                rect,
                use_bound_column,
                first,
                last,
                read_colorbar=read_colorbar,
                layer_scale=axis_scale,
            )
            add(
                sid,
                "scatter",
                x,
                y,
                {},
                point_scale=scale,
            )
            if layout is not None:
                layout.setdefault("bubble_weights", set()).add(scale["size_column"])
            if reader.native_point_units:
                scale["float32_diameter_unit"] = symbol_width
                remember(
                    "series:" + sid,
                    "size",
                    record,
                    (scale["size_column"], symbol_width),
                    "bubble_area",
                )
            # Origin fades the colour scale with the symbols; the preview of an
            # edit does not, so only a page without one writes the opacity.
            transparency = r[SYMBOL_TRANSPARENCY]
            if reader.native_bubble_opacity and (colorbar is None or transparency):
                series[-1]["style"].update(
                    alpha=(OPACITY_STEPS - transparency) / OPACITY_STEPS, alpha_steps=OPACITY_STEPS
                )
                if colorbar is None:
                    remember(owner, "alpha", record, SYMBOL_TRANSPARENCY, "opacity")
            if scale.get("size_key", {}).get("visible"):
                # The v6 size guide reveals its sample range and page anchor. Its
                # typography and row spacing use the observed default layout.
                diagnostics.append("text_appearance")
            bind_color_scale(sid, table, colorbar, coordinates)
            continue
        if typ == 201 and r[306] >= 100 and r[307:310] == bytes(3):
            limit = curve_locations[i][0] if i < len(curves) else stop
            spec, frame, slot = originrowgroups.indexed_scatter(raw, record[1], limit, ids, r)
            spec["column"] = use_text_group(spec["column"], first, last)
            group_columns[i] = spec["column"]
            indexed_symbols.add(i)
            remember(owner, "marker", record, 23, "shared_marker")
            remember(owner, "markersize", record, 25, "shared_points")
            remember(owner, "color", frame, (slot, len(spec["colors"]), 0), "member_color")
            style = {"markersize": opju.uint16(r, 25) / 500}
            if r[LINE_TRANSPARENCY]:
                style["alpha"] = 1 - r[LINE_TRANSPARENCY] / 255
            add(sid, "scatter", x, y, style, row_groups=spec)
            continue
        if typ == 201 and r[302:306] == bytes.fromhex("65004000"):
            limit = curve_locations[i][0] if i < len(curves) else stop
            spec, frame, slot, ellipse, pen = originrowgroups.scatter(raw, record[1], limit, ids, r)
            pen_owner = owner if ellipse is None else owner + "_ellipses"
            remember(pen_owner, "linewidth", frame, pen, "shared_packet_points")
            if ellipse is None:
                remember(owner, "marker", record, 23, "shared_marker")
                diagnostics.append("centroid_symbol")
            spec["column"] = use_bound_column(spec["column"], first, last)
            group_columns[i] = spec["column"]
            remember(owner, "color", frame, (slot, len(spec["colors"]), 0), "member_color")
            remember(owner, "markersize", record, 25, "shared_points")
            add(sid, "scatter", x, y, {"markersize": opju.uint16(r, 25) / 500}, row_groups=spec)
            if ellipse is not None:
                add(
                    sid + "_ellipses",
                    "region",
                    x,
                    y,
                    dict(linewidth=ellipse["linewidth"], fill_opacity=0.5),
                    behind=sid,
                    region=dict(
                        shape="prediction_ellipses", source=sid, level=ellipse["level"], tint=65
                    ),
                )
            continue
        if typ in (200, 202) and r[18] == 0x65:
            limit = curve_locations[i][0] if i < len(curves) else stop
            spec, frame, color_slot = originrowgroups.read(
                raw, record[1], limit, ids, r, symbols=typ == 202
            )
            spec["column"] = use_text_group(spec["column"], first, last)
            if len(data[spec["column"]]) != len(data[x]):
                raise OriginFormatError("Grouped line data and category rows differ")
            group_columns[i] = spec["column"]
            remember(owner, "color", frame, (color_slot, len(spec["colors"]), 0), "member_color")
            remember(owner, "linewidth", record, 21, "shared_points")
            style = {"linewidth": opju.uint16(r, 21) / 500, "alpha": 1 - r[LINE_TRANSPARENCY] / 255}
            if "symbols" in spec:
                style["markersize"] = opju.uint16(r, 25) / 500
                remember(owner, "markersize", record, 25, "shared_points")
            add(sid, "line", x, y, style, row_groups=spec)
            continue
        if typ == 208:
            if (
                len(curves) != 1
                or polar
                or ternary
                or exchange_axes
                or ax.get("kind", "numeric") != "numeric"
                or ax["xscale"] != "linear"
                or ax["yscale"] != "linear"
                or r[83:86] != bytes.fromhex("ff0081")
                or r[93] != 255
                or r[105] != 0x3E
            ):
                raise OriginFormatError("Unsupported vector coordinates or arrow style")
            refs = opju.plot_column_bindings(
                raw, record[1], stop, ids, 0x74, roles={9, 11, 12, 17, 18}
            )
            if refs.columns[17] != refs.columns[11] or refs.columns[18] != refs.columns[12]:
                raise OriginFormatError("Unresolved vector worksheet bindings")
            columns = refs.columns
            scale, table = originmatrix.palette(refs.packet)
            coordinates = {}
            source_header = records[columns[9]].labels
            if source_header is None:
                raise OriginFormatError("Unresolved vector colour column label")
            title = _column_caption("LG", opju.worksheet_labels(raw, source_header))
            colorbar = read_colorbar(scale, table, coordinates, mapped_title=title)
            scale["column"] = use_bound_column(columns[9], first, last)
            scale["vectors"] = dict(
                direction=use_bound_column(columns[17], first, last),
                magnitude=use_bound_column(columns[18], first, last),
                factor=struct.unpack_from("<f", r, 86)[0],
                # The stored side length is 1/420 inch per count. Viewer keeps
                # its physical size across changes of page DPI and layer bounds.
                head_length_pt=opju.uint16(r, 102) * 72 / 420,
                head_angle=r[104],
                page_unit_pt=unit,
            )
            add(sid, "line", x, y, {"linewidth": opju.uint16(r, 106) / 500}, stroke_scale=scale)
            remember(owner, "linewidth", record, 106, "points")
            bind_color_scale(sid, table, colorbar, coordinates)
            continue
        radial_ink = polar and r[362:366] == bytes.fromhex("ffff4000")
        if typ == 200 and (r[363:366] == bytes.fromhex("004000") or radial_ink):
            if (
                len(curves) != 1
                or r[17] != 1
                or r[18]
                or r[28]
                or ternary
                or exchange_axes
                or ax.get("kind", "numeric") not in ("numeric", "polar")
            ):
                raise OriginFormatError("Unsupported mapped stroke configuration")
            if radial_ink:
                color_column = y
                packet = opju.plot_settings(raw, record[1], stop)
            else:
                binding = opju.plot_column_bindings(raw, record[1], stop, ids, 0x74, roles={10})
                color_column = use_bound_column(binding.columns[10], first, last)
                packet = binding.packet
            scale, table = originmatrix.palette(packet)
            coordinates = {}
            colorbar = read_colorbar(scale, table, coordinates)
            scale["column"] = color_column
            add(
                sid,
                "line",
                x,
                y,
                {"linewidth": opju.uint16(r, 21) / 500, "alpha": 1 - r[LINE_TRANSPARENCY] / 255},
                stroke_scale=scale,
            )
            remember(owner, "linewidth", record, 21, "points")
            bind_color_scale(sid, table, colorbar, coordinates)
            continue
        mesh = typ == 126
        has_line = typ in (126, 200, 202)
        has_symbols = typ in (126, 201, 202)
        if mesh and (
            ternary
            or ax.get("kind", "numeric") != "numeric"
            or ax["xscale"] != "linear"
            or ax["yscale"] != "linear"
            or r[17] != 2
            or r[28]
            or r[6] & 48
            or r[24] not in (0, 1)
        ):
            raise OriginFormatError("Unsupported Delaunay plot coordinates or appearance")
        line_symbols = (
            mesh or typ == 202 and (reader.native_symbols or r[306:310] == opju.AUTO_COLOR)
        )
        # An automatic face in an open marker is white. In a line + symbol
        # plot the stroke, outline and interior have three separate inks.
        shared_detail = (
            not reader.archived_scatter_defaults
            and typ == 202
            and bool(group_styles)
            and curves[0][0][24] in (2, 5)
        )
        symbol_header = curves[0][0] if shared_detail else r
        open_symbol = (
            not reader.archived_scatter_defaults
            and typ in (201, 202)
            and symbol_header[24] in (1, 2, 5)
            and (shared_detail or not r[6] & 48 or record in local_pens)
        )
        split_inks = (
            reader.native_symbols
            and has_symbols
            and (r[24] == 1 or open_symbol)
            and (
                r[302:306] != opju.AUTO_COLOR
                or typ in (126, 202)
                and (open_symbol or not (r[6] & 48))
            )
        )
        color_offset = (
            362
            if typ == 200
            or line_symbols
            or split_inks
            or typ != 201
            and (i, "color") in group_styles
            else 306
        )
        head, target = band_groups.get(i, (i - 1, i))
        outlined_group = (i, "markerfacecolor") in group_styles
        if outlined_group or common_pens:
            # Origin takes non-incremented stroke and size properties from the group head.
            head = 0
        head = pen_heads.get(i, head)
        shared_pen = common_pens or i in pen_heads
        native_style = curves[head][0]
        style_record = curve_locations[head]
        pen_prefix = "shared_" if shared_pen else ""
        line_scale = curve_scale if typ in (200, 202) and not band_groups else 1
        offset, encoding = originaxisstyle.point_field(21, line_scale, "points")
        remember(owner, "linewidth", style_record, offset, pen_prefix + encoding)
        if has_symbols:
            symbol_scale = 1 if mesh else curve_scale
            offset, encoding = originaxisstyle.point_field(25, symbol_scale, "points")
            remember(
                owner,
                "markersize",
                style_record if outlined_group or shared_pen else record,
                offset,
                pen_prefix + encoding,
            )
        if has_line:
            remember(owner, "linestyle", style_record, 18, pen_prefix + "linestyle")
        if not (has_line or has_symbols):
            raise OriginFormatError(f"Unsupported Origin plot type {typ}")
        width = origintext.page_points(opju.uint16(native_style, 21) / 500, line_scale)
        # The DataPlot display bit belongs to each curve, even when its pen
        # is controlled by a group head. A fill belongs to its first boundary.
        plot_visibility = typ in (200, 201, 202) and has_display_flag(r) and not stacked_bands
        has_band = r[28] == 2 and target != i - 1
        if i in independent_bands and sid in hidden_plots and curves[target][1] != xcol:
            # The hidden baseline can retain a dormant fill to an unrelated
            # X vector. It still supplies data to the preceding interval.
            has_band = False
        if plot_visibility:
            visibility_plots.add(sid)
            remember(
                owner, "visible", record, 38, "shared_plot_visible" if has_band else "plot_visible"
            )
        if has_band:
            if r[30] not in (64, 80) or target >= len(curves):
                raise OriginFormatError("Unsupported area fill")
            neighbor, nx, ny, nfirst, nlast = curves[target]
            if native_style[17] != 1 or neighbor[17] != 1:
                raise OriginFormatError("Unresolved interpolation of native fill boundaries")
            # Independent curves can request different worksheet tails.
            # Both endpoints must resolve to exactly the same plotted rows.
            aligned = last == nlast
            if i in independent_bands:
                aligned = xy_ranges.get(i, last) == xy_ranges.get(target + 1, nlast)
            if neighbor[76] != 200 or nx != xcol or first != nfirst or not aligned:
                raise OriginFormatError("Fill boundaries require a common sampled X column")
            # Both representations occur in OriginPro output for set_fill_area(type=9).
            lower = use(ny, nfirst, nlast, nullable=i in xy_ranges, row_end=xy_ranges.get(i))
            band = f"series:band{i}"
            if i in independent_bands:
                band_options = {}
                color = opju.color(r, FILL_ABOVE_CURVE)
                remember(band, "facecolor", record, FILL_ABOVE_CURVE, "color")
            elif i in band_groups:
                band_options = origingroupstyle.band_gradient(native_style)
                color, slot = group_styles[i, "facecolor"]
                remember(band, "facecolor", record, (FILL_ABOVE_CURVE, slot), "group_color")
            else:
                band_options = {}
                first_edge, second_edge = data[y], data[lower]
                if i in xy_ranges:
                    _, first_edge, second_edge = chartmodel.interval_coordinates(
                        dict(x=x, y=y, y2=lower, missing_rows=gap_policy), data, ax
                    )
                fill, color = _band_fill(r, first_edge, second_edge, ax["invert_y"])
                remember(band, "facecolor", record, fill, "band_color")
            remember(
                band,
                "alpha",
                style_record,
                FILL_TRANSPARENCY,
                "shared_band_alpha" if stacked_bands else "band_alpha",
            )
            style = {
                "facecolor": color,
                "alpha": 1 - native_style[LINE_TRANSPARENCY] / OPACITY_STEPS,
                "edgecolor": "none",
                "linewidth": 0,
            }
            if reader.native_band_opacity:
                style.update(
                    alpha=(OPACITY_STEPS - band_transparency(native_style)) / OPACITY_STEPS,
                    alpha_steps=OPACITY_STEPS,
                )
            if stacked_bands:
                band_options["boundary_series"] = [sid, f"plot{target + 1}"]
                if i > 1:
                    del style["alpha"]
                    band_options["style_sources"] = {"alpha": "band1"}
            if i in xy_ranges and not band_options:
                band_options["missing_rows"] = gap_policy
            if plot_visibility:
                style["visible"] = sid not in hidden_plots
                remember(band, "visible", record, 38, "shared_plot_visible")
            add(f"band{i}", "band", x, y, style, y2=lower, **band_options)
        style = {"linewidth": width}
        plot_fields = [("color", color_offset)]
        line_options = {}
        measured_symbol = symbol_header if open_symbol else None
        filled_shapes_only = False
        star_native = r[23]
        if sid in hidden_plots and not has_band:
            style["visible"] = False
        if has_line:
            if mesh:
                line_options["connection"] = "delaunay"
            elif (
                native_style[17] in (8, 10)
                and not ternary
                and ax.get("kind", "numeric") == "numeric"
                and (native_style[17] == 8 or ax["xscale"] == ax["yscale"] == "linear")
            ):
                line_options["connection"] = (
                    "bspline" if native_style[17] == 8 else "modified_bezier"
                )
            elif native_style[17] != 1:
                raise OriginFormatError("Unsupported line interpolation or stroke pattern")
            pen = native_style[18]
            if pen >= len(opju.LINE_PENS):
                raise OriginFormatError("Unsupported line interpolation or stroke pattern")
            stroke = opju.LINE_PENS[pen]
            style["linestyle"] = stroke.style
            if pen >= len(opju.LINESTYLES):
                line_options["dash_stroke"] = dict(
                    capstyle="round", unit_pt=unit, patterns={stroke.style: stroke.page}
                )
            style["alpha"] = 1 - native_style[LINE_TRANSPARENCY] / 255
        # For ordinary XY curves the line pen covers both the stroke and
        # its markers. A standalone scatter instead owns a symbol pen.
        plot_opacity = (
            reader.native_plot_opacity
            and not ternary
            and not spatial
            and not band_groups
            and (
                typ in (200, 202)
                or typ == 201
                and not common_pens
                and not labeled_pairs
                and not any(r[314:316])
            )
        )
        if plot_opacity:
            at = SYMBOL_TRANSPARENCY if typ == 201 else LINE_TRANSPARENCY
            style.update(
                alpha=(OPACITY_STEPS - native_style[at]) / OPACITY_STEPS, alpha_steps=OPACITY_STEPS
            )
            ink = "boundary_opacity" if has_band else "opacity"
            remember(owner, "alpha", style_record, at, pen_prefix + ink)
        if has_symbols:
            if labeled_pairs and typ == 201 and r[24] == 0:
                # The independent name-bearing scatter uses solid glyphs without a separate border.
                line_options["marker_geometry"] = originrowgroups.paired_markers(
                    _star_code(reader, r[23])
                )
                style["markeredgewidth"] = 0
            symbol = native_style if outlined_group or shared_pen else r
            style["markersize"] = origintext.page_points(
                opju.uint16(symbol, 25) / 500, symbol_scale
            )
            if reader.native_symbols and r[32] & 32 and (stride := opju.uint16(r, 33)) > 1:
                if r[311]:
                    raise OriginFormatError("Unsupported offset for skipped plot symbols")
                style["marker_stride"] = stride
            if (
                typ == 201
                and (r[24] == 1 or open_symbol)
                and (
                    i in pen_heads
                    or r[302:306] == opju.AUTO_COLOR
                    and (open_symbol or reader.native_symbols and opju.independent_symbol(r))
                )
            ):
                style["markerfacecolor"] = "#FFFFFF"
            elif outlined_group:
                face = group_styles[i, "markerfacecolor"][1]
                for prop, offset in (("markerfacecolor", 302), ("markeredgecolor", 306)):
                    ink, slot = group_styles[i, prop]
                    if ink is not None:
                        style[prop] = ink
                    if face.activate and not r[24]:
                        # The leader's switch replaces the per-plot ink cache.
                        remember(owner, prop, style_record, (face, slot), "group_color")
                    else:
                        remember(owner, prop, record, (offset, slot), "group_color")
            elif split_inks:
                for prop, offset in (("markerfacecolor", 302), ("markeredgecolor", 306)):
                    if (i, prop) in group_styles:
                        ink, slot = group_styles[i, prop]
                        style[prop] = ink
                        remember(owner, prop, record, (offset, slot), "group_color")
                        continue
                    if symbol_header[offset : offset + 4] != opju.AUTO_COLOR:
                        style[prop] = opju.color(symbol_header, offset)
                    elif open_symbol and prop == "markerfacecolor":
                        style[prop] = "#FFFFFF"
                    remember(
                        owner,
                        prop,
                        style_record if shared_detail else record,
                        offset,
                        "shared_color" if shared_detail else "color",
                    )
            elif line_symbols and r[24] == 0 and (r[306:310] != opju.AUTO_COLOR or not (r[6] & 48)):
                # A solid symbol uses its own ink for both fill and outline.
                # Its connecting stroke has a separate pen even when both are black.
                for prop, offset in (("markerfacecolor", 302), ("markeredgecolor", 306)):
                    if r[306:310] != opju.AUTO_COLOR:
                        style[prop] = opju.color(r, 306)
                    remember(owner, prop, record, offset, "solid_symbol_color")
                if typ == 202 and not reader.archived_scatter_defaults and not r[6] & 48:
                    measured_symbol = r
            # 实心符号的墨迹大小按形状放大（方 1.02、圆 1.16、三角 1.36 × 标称值），
            # 与墨色取自分组还是单独设置无关
            if (
                measured_symbol is None
                and typ == 202
                and not r[24]
                and line_symbols
                and not reader.archived_scatter_defaults
            ):
                measured_symbol = r
                filled_shapes_only = True
            plot_fields.append(("marker", 23))
        head_links = {}
        for prop, offset in plot_fields:
            if (i, prop) in group_styles:
                style[prop], slot = group_styles[i, prop]
                if prop == "marker":
                    # 分组列表里 9 号是实心星、14 号是星号
                    star_native = 8 if style[prop] == "asterisk" else 18
                if prop == "marker" and style[prop] == "asterisk":
                    style[prop] = "*"
                    line_options["marker_geometry"] = originrowgroups.stroke_markers(("*",))
                if slot is not None:
                    kind = "group_" + prop
                    if prop == "marker" and measured_symbol and reader.archived_star_rays:
                        kind = "ray_" + kind
                    remember(owner, prop, record, (offset, slot), kind)
                elif i == 1:
                    remember(owner, prop, record, offset, prop)
                else:
                    head_links[prop] = "plot1"
            else:
                # A group member inherits every pen field without its own palette slot.
                linked = i in pen_heads or shared_detail
                source = native_style if linked else r
                encoding = "shared_" + prop if linked else prop
                if prop == "marker":
                    markers = opju.MARKERS
                    if typ == 201 and not (linked or r[24] or labeled_pairs or spatial or ternary):
                        markers = opju.SCATTER_MARKERS
                        encoding = "scatter_marker"
                    if reader.archived_star_rays and not linked:
                        encoding = "ray_" + encoding
                    if source[offset] not in markers:
                        raise OriginFormatError("Unsupported Origin marker")
                    style[prop] = markers[source[offset]]
                    star_native = source[offset]
                    if style[prop] in ("_", "|"):
                        # In a scatter the short bar is filled with the symbol ink.
                        line_options["marker_geometry"] = originrowgroups.stroke_markers(
                            ("_", "|"), opju.symbol_thickness(r)
                        )
                elif typ == 201 and offset == 306:
                    style[prop] = opju.scatter_color(source)
                else:
                    style[prop] = opju.color(source, offset)
                remember(owner, prop, style_record if linked else record, offset, encoding)
        if ternary:
            # In a ternary DataPlot the regular 2D pair identifies B and C.
            # Resolve A from its own dataset ID; the columns need not be adjacent.
            a = use_bound_column(ids.get(opju.uint16(r, 77)), first, last)
            add(sid, "scatter", a, x, style, ternary={"z": y, "x_vertex": x_vertex})
        else:
            links = {}
            if shared_pen and i != head + 1 and (reader.native_group_pens or stacked_bands):
                links = {
                    prop: f"plot{head + 1}"
                    for prop in ("linewidth", "linestyle", "markersize", "alpha")
                    if prop in style and (prop != "alpha" or plot_opacity)
                }
                if shared_detail:
                    for prop in ("markeredgecolor", "markerfacecolor", "color"):
                        if prop in style and (i, prop) not in group_styles:
                            links[prop] = f"plot{head + 1}"
                if typ == 201 and i in pen_heads and (i, "marker") not in group_styles:
                    links["marker"] = f"plot{head + 1}"
            links.update(head_links)
            if spectrum_colors or (reader.native_group_pens and i in pen_heads):
                if (i, "color") in group_styles:
                    _, slot = group_styles[i, "color"]
                    source = palette_owners.setdefault(slot, sid)
                else:
                    source = f"plot{head + 1}"
                if source != sid:
                    links["color"] = source
            if links:
                line_options["style_sources"] = links
                for prop in links:
                    del style[prop]
            if plot_visibility and has_band:
                line_options.setdefault("style_sources", {})["visible"] = f"band{i}"
            if i in row_plots:
                line_options["row_x_start"] = first + 1
            if i in xy_ranges and line_options.keys() <= {
                "style_sources",
                "dash_stroke",
                "connection",
            }:
                line_options["missing_rows"] = gap_policy
            # Stroke geometry has no bearing on which worksheet rows are gaps.
            # An open symbol's edge is a share of its size, not a fixed pen.
            if (
                measured_symbol is None
                and has_symbols
                and typ in (201, 202)
                and r[24] == 1
                and not spatial
                and not reader.archived_scatter_defaults
            ):
                measured_symbol = r
            # 分组墨色的符号只有量过墨迹的形状才换尺寸；其它形状按原样画，改过形状
            # 再读回才与画面一致
            if filled_shapes_only and style.get("marker") not in {
                m["shape"] for m in originrowgroups.solid_markers()
            }:
                measured_symbol = None
            grouped_solid = (
                r[6] & 48
                and not r[24]
                and (typ == 201 or typ == 202 and line_symbols)
                and not reader.archived_scatter_defaults
            )
            if grouped_solid and typ == 201 and "marker_geometry" in line_options:
                # 星号散点换成别的形状后，冷读取按该形状给墨迹尺寸，这里要给全同一组
                profile = originrowgroups.solid_markers()
                line_options["marker_geometry"] += [m for m in profile if m["shape"] != "*"]
                style["markeredgewidth"] = 0
            elif grouped_solid and typ == 202:
                profile = originrowgroups.grouped_marker_profile(
                    r, pen_floor=reader.native_pen_floor
                )
                if asterisk := line_options.get("marker_geometry"):
                    profile = asterisk + [m for m in profile if m["shape"] != "*"]
                line_options["marker_geometry"] = profile
            elif measured_symbol is not None and "marker_geometry" not in line_options:
                line_options["marker_geometry"] = originrowgroups.marker_profile(
                    measured_symbol,
                    _star_code(reader, star_native),
                    pen_floor=reader.native_pen_floor,
                )
            if (
                style.get("marker") == "*"
                and "marker_geometry" not in line_options
                and star_native == 8
                and not reader.archived_bare_star
            ):
                # 没有实测尺寸时 "*" 会按实心星画；8 号要给出星号几何
                line_options["marker_geometry"] = originrowgroups.stroke_markers(("*",))
            star_codes[sid] = star_native
            add(sid, "scatter" if typ == 201 else "line", x, y, style, **line_options)
            if (
                (typ == 201 or (banded and typ == 200 and r[17] == 1))
                and not spatial
                and line_options.keys() <= {"missing_rows", "style_sources", "dash_stroke"}
                and "marker_stride" not in style
            ):
                xy_parents.setdefault((xcol, ycol, first, last), []).append(
                    (series[-1], style_record, r)
                )
    # A free solid scatter can be promoted to an outlined symbol. An error
    # bar parent and a row-linked glyph have a fixed, single-ink geometry.
    for parents in xy_parents.values():
        for scatter, record, plot_header in parents:
            if scatter["kind"] != "scatter" or plot_header[24] or "marker_geometry" in scatter:
                continue
            if plot_header[6] & 48:
                # 成组的实心散点只有一种墨色：按形状取墨迹尺寸，不另加描边
                geometry = originrowgroups.solid_markers()
                own = scatter["style"].get("marker")
                # 没量过墨迹的形状（如三角朝左、五边形）按原样画
                if not reader.archived_scatter_defaults and (
                    own is None or own in {mark["shape"] for mark in geometry}
                ):
                    scatter["marker_geometry"] = geometry
                    scatter["style"]["markeredgewidth"] = 0
                continue
            if not reader.archived_scatter_defaults:
                scatter["marker_geometry"] = originrowgroups.marker_profile(
                    plot_header,
                    _star_code(reader, star_codes[scatter["id"]]),
                    pen_floor=reader.native_pen_floor,
                )
            owner = "series:" + scatter["id"]
            for key, at in (("color", 306), ("markerfacecolor", 302), ("markeredgecolor", 306)):
                remember(owner, key, record, at, "scatter_ink")
    if reader.archived_scatter_defaults and xy_parents:
        # Only to authenticate a previous import: its final parent displaced
        # the page's caption defaults after the axis titles were resolved.
        header = next(reversed(xy_parents.values()))[-1][2]
    # A line or scatter that is a plot of its own shows and hides by that
    # plot's display bit. Bars and filled areas restack, so their paths decide.
    # Every other DataPlot shows and hides by its own display bit too: the
    # series it draws are those named after its place in the layer.
    drawn = {}
    for item in series:
        if named := re.fullmatch(r"(?:plot|band|error|tips|top)(\d+)(?:_\w+)?", item["id"]):
            drawn.setdefault(int(named[1]), []).append(item)
    # What each series shows before the file's hidden plots are applied: columns
    # drawn only as symbols start out hidden.
    by_id = {item["id"]: item for item in series}
    authored = {
        item["id"]: by_id.get(item.get("style_sources", {}).get("visible"), item)
        .get("style", {})
        .get("visible", True)
        for item in series
    }
    # Origin redraws these when one plot goes: the shared range bar loses that
    # row, and columns drawn as symbols close up. The preview does neither.
    unfollowed = any(
        item["id"] == "ranges"
        or item["id"].startswith("top")
        and not authored.get("plot" + item["id"][3:], True)
        for item in series
    )
    if unfollowed and concealed:
        diagnostics.append("symbol_appearance")
    for i, (r, *_) in enumerate(curves, 1):
        items = drawn.get(i, ())
        # Each column's top line has its own switch in the file.
        for item in items if concealed else ():
            if item["id"] == f"tips{i}" and "visible" in item.get("style_sources", {}):
                del item["style_sources"]["visible"]
                item["style"]["visible"] = i not in concealed
        primary = next((item for item in items if item["id"] == f"plot{i}"), None)
        if i in concealed:
            # Sectors and ribbons share one series with their neighbours.
            # So does a series built from several plots: hiding one of them
            # has no drawing of its own. An arrow is its first plot alone.
            composite = any(
                j not in drawn and curve[0][76] == r[76] for j, curve in enumerate(curves, 1)
            ) and not any("event_span" in item for item in items)
            if not items or composite or any(item["kind"] in ("pie", "chord") for item in items):
                # No way to draw it without this plot: keep the page and say so.
                if "symbol_appearance" not in diagnostics:
                    diagnostics.append("symbol_appearance")
                concealed.discard(i)
                items = ()
            for item in items:
                if "visible" not in item.get("style_sources", {}):
                    item["style"]["visible"] = False
        # Columns of one group share their rectangle switch. The display bit is
        # each plot's own, so a page with a hidden plot lets them go separately.
        linked = (
            concealed
            and primary
            and primary["kind"] == "bar"
            and "visible" in primary.get("style_sources", {})
        )
        if linked:
            del primary["style_sources"]["visible"]
            primary["style"]["visible"] = i not in concealed and authored[primary["id"]]
        # Arrows are their first plot alone: nothing takes over its title.
        arrows = i == 1 and any("event_span" in item for item in items)
        if arrows and i in concealed:
            diagnostics.append("caption_defaults")
        if (
            primary
            and r[38] | 0x40 in SHOWN_PLOT_BYTES
            # Columns drawn only as symbols have their own switch.
            and (concealed or authored[primary["id"]])
            and (primary["id"] not in visibility_plots or concealed and primary["kind"] == "bar")
        ):
            # Keys and titles follow a plot's switch. A bubble page, the rows of
            # one grouped plot and columns with their own top marks keep their
            # keys until the file hides a plot.
            if concealed or not (
                primary.keys() & {"point_scale", "row_groups"}
                or any(item["id"] == f"top{i}" for item in items)
            ):
                visibility_plots.add(primary["id"])
            # Origin would move the title to the next plot and the preview
            # keeps it, so hiding this one is listed as not written.
            if concealed or not (unfollowed or len(curves) > 1 and (arrows or i in captioned)):
                remember(
                    "series:" + primary["id"], "visible", curve_locations[i - 1], 38, "plot_visible"
                )
    for item in series if whole_hidden else ():
        item.setdefault("style", {})["visible"] = False
    # Columns standing side by side close the place of a hidden one.
    if any(s["kind"] == "bar" and s["id"] in {f"plot{i}" for i in concealed} for s in series):
        if not scale_owners and not layer[104] & 32:
            ax["collapse_hidden_columns"] = True
    from .originbarcolors import long_point_spans

    if long_point_spans(raw, headers, stop) - claimed_points:
        # 有逐点样式没有绑到任何一根柱上：放行就是静默丢色。
        raise OriginFormatError("Unsupported Origin column point annotation")
    if (
        not (exchange_axes or spatial or secondary)
        and ax.get("kind", "numeric") == "numeric"
        and series
        and all(s["kind"] in ("line", "scatter") for s in series)
    ):
        lines, incomplete_drawing = originarrows.segments(
            raw, headers, stop, ax, len(series), remember, unit=unit, scale=axis_scale
        )
        count = originreplay.layer_control(reader.saved_segments, ax["id"], caption_layer)
        shown = lines[:count]
        if shown:
            ax["direction_arrows"] = shown
        if len(shown) != len(lines) and layout is not None:
            layout["archived_segments"] = True
        try:
            # Mapped scales already belong to their series.
            strip = (
                None
                if any("cbar_node" in s for s in series)
                else originmatrix.page_palette(raw, headers, stop, page_size)
            )
        except OriginFormatError:
            incomplete_drawing = True
        else:
            if strip and layout is not None:
                layout["page_palette"] = True
            if strip and reader.native_palette:
                bounds, colors = strip
                left, top, width, height = rect(bounds)
                group = ET.SubElement(root, "g", id="page_palette")
                for i, color in enumerate(colors):
                    ET.SubElement(
                        group,
                        "rect",
                        x=str(left),
                        y=str(top + height * i / len(colors)),
                        width=str(width),
                        height=str(height / len(colors)),
                        fill=color,
                        **{"shape-rendering": "crispEdges"},
                    )
        if incomplete_drawing:
            diagnostics.append("drawing_overlay")
    if (
        cartesian
        and cartesian.mean_lines
        and all(s["kind"] in ("line", "scatter") and "ternary" not in s for s in series)
        and series
        and ax.get("kind", "numeric") == "numeric"
    ):
        ax["mean_lines"] = {}
        for dim, line in cartesian.mean_lines.items():
            if line.upgraded:
                opju.note_resaved_layout("mean reference line")
            ax["mean_lines"][dim] = dict(columns=[s[dim] for s in series], **line.style)
            for prop in line.pen:
                if prop == "own":
                    continue
                remember(
                    "axes:axis",
                    "mean_" + dim + "_" + prop,
                    (cartesian.length_at, cartesian.end),
                    dim,
                    "mean_pen",
                )
    guide_captions = {}
    if (
        reader.native_panel_layout
        and cartesian
        and len(series) == 1
        and "panel_header" in series[0].get("bridge", {})
    ):
        if bounds := originreference.panel_bounds(cartesian, LINESTYLES):
            ax["bound_guides"] = {name: line.style for name, line in bounds.items()}
            for name, line in bounds.items():
                known_references[name[0]] = line.record_count
                remember_guide("bound_" + name, line)
    if (
        (reader.native_identity_line or reader.native_power_guides)
        and cartesian
        and not exchange_axes
        and not spatial
        and not polar
        and not ternary
        and ax.get("kind", "numeric") == "numeric"
    ):
        guide, known_references = (
            originreference.identity_collections(cartesian, LINESTYLES)
            if reader.native_identity_line
            else (None, {})
        )
        if guide:
            ax["identity_line"] = guide.style
            remember_guide("identity", guide)
        elif reader.native_power_guides and ax["xscale"] == ax["yscale"] == "log":
            guides, known_references = originreference.power_collections(cartesian, LINESTYLES)
            if guides:
                ax["power_guides"] = []
                for i, (key, (relation, line)) in enumerate(guides.items()):
                    item = {**relation, "pen": line.style}
                    grid = ax.get("gridlines", {}).get(f"{key[2].lower()}_major", {})
                    if reader.native_guide_grid_color and line.follows_grid and "color" in grid:
                        # 同一个字典也给写回用：改线宽时要把画面上的颜色一起写进记录。
                        line.style["color"] = grid["color"]
                    ax["power_guides"].append(item)
                    guide_captions[key] = item
                    remember_guide(f"power_{i}", line)
    references = [*ax.get("mean_lines", {}).values(), ax.get("identity_line", {})]
    if any(line.get("linestyle", "-") != "-" for line in references):
        pen = originaxisstyle.mean_line_dash_pen if ax.get("mean_lines") else None
        ax["reference_dash_stroke"] = (pen or originaxisstyle.grid_dash_pen)(unit)
    if not reader.native_dash_strokes:
        ax.pop("grid_dash_stroke", None)
        ax.pop("reference_dash_stroke", None)
    end_labels = []
    stack_traces = [s for s in series if s["kind"] == "line"] if stacked_bands else series
    if curves and _stack_lines(
        layer,
        curves,
        stack_traces,
        data,
        labels,
        axis=ax if reader.native_y_stack else None,
        layout=layout,
        locations=curve_locations,
    ):
        try:
            end_labels = _end_labels(
                raw,
                stop,
                curves,
                curve_locations,
                stack_traces,
                labels,
                header,
                replay_format,
                follow_ink=bool(spectrum_colors or stem_styles or stacked_bands),
                stack_leader=stack_leader,
                shared_expression=layer[251] == 0x42
                and (bool(stem_styles) or spectrum_mode == 5 or stacked_bands),
                single_page=len(page_properties) == 1,
            )
        except (OriginFormatError, UnicodeDecodeError):
            # Enabled curve labels are page content: never open without them.
            if any(curve[0][372] & 16 for curve in curves):
                raise

    # Ranked plots paint axes tables before the legend and figure notes.
    # Their empty source slots must follow the same order as the renderer.
    table_slot = len(root) if plot_order else None
    legends = []
    sample_count = (
        len(curves)
        if len(series) == len(curves) and all(sr["kind"] in ("line", "scatter") for sr in series)
        else 0
    )
    legend_name = originlegend.find_key(texts, sample_count, paired=linked_pair)
    if (
        legend_name
        and legend_name != "Legend"
        and texts[legend_name][0].replace("\r\n", "\n") in reader.saved_sample_notes
    ):
        if layout is not None:
            layout["archived_annotations"] = True
        legend_name = None
    if (
        legend_name
        and rotations.get(legend_name)
        and opju.sparse(raw, text_locations[legend_name][1][0], 41)[40] & 16
    ):
        # Offering a hidden rotated key for re-display would draw it upright.
        texts = {key: value for key, value in texts.items() if key != legend_name}
        legend_name = None
    # The automatic key of a 10.4 image plot: a strip of its colour map and the
    # matrix object's name (or a typed caption), on one line.
    image_key = None
    image_key_under = False
    # ``default_titles`` is set by the matrix reader for a 10.4 image only.
    if (
        legend_name is not None
        and matrix_image
        and default_titles
        and [s["kind"] for s in series] == ["image"]
        and (caption_match := re.fullmatch(r"\\l\(1\) ([^\\\r\n]+)", texts[legend_name][0]))
        and (caption_match[1] == "%(1)" or "%(" not in caption_match[1])
    ):
        image_key = caption_match
    if legend_name is not None and all(sr["kind"] == "image" for sr in series):
        hidden = opju.sparse(raw, text_locations[legend_name][1][0], 41)[40] & 16
        unreadable = None
        if image_key:
            _, box, size, _, _ = texts[legend_name]
            title = matrix_captions.get("object_title", "").rstrip("\r\n\0")
            auto = image_key[1] == "%(1)"
            # An unnamed matrix is written as its own range.
            shown = (
                title or f"[{matrix_captions['%(1@W, @PN)']}]{matrix_captions['%(1@W, @SN)']}!1"
                if auto
                else image_key[1]
            )
            if auto and ("\r" in title or "\n" in title):
                unreadable = OriginFormatError(
                    "Unsupported Origin image legend caption", code="origin_key_caption"
                )
            elif rotations.get(legend_name):
                # The strip and its name are drawn upright only.
                unreadable = OriginFormatError(
                    "Unsupported Origin image legend rotation", code="origin_key_rotation"
                )
            elif size <= 0 or (box[3] - box[1]) * unit > size * 2.5:
                unreadable = OriginFormatError(
                    "Unsupported Origin image legend layout", code="origin_key_layout"
                )
            else:
                # The saved box decides the layout; more than one line of name
                # cannot be drawn here.
                under = originlegend.key_position(shown, size, (box[2] - box[0]) * unit, auto=auto)
                if under is None:
                    unreadable = OriginFormatError(
                        "Unsupported Origin image legend layout", code="origin_key_wrapped_name"
                    )
                else:
                    # A name SimSun fits beside the strip can be cut off by the
                    # page edge in the Arial it is drawn in here.
                    image_key_under = under or (
                        reader.native_key_overflow
                        and originlegend.key_overflows(
                            shown,
                            size,
                            (box[2] - box[0]) * unit,
                            w - box[0] * unit,
                            auto=auto,
                        )
                    )
        if hidden and (unreadable or not image_key):
            # A hidden key this reader cannot bind draws nothing: leave it be.
            legend_name = image_key = None
        elif unreadable:
            raise unreadable
    if legend_name and rotations.get(legend_name):
        # Origin turns the whole key, samples included; it is not drawn here.
        raise OriginFormatError("Unsupported rotated Origin legend", code="origin_key_rotation")
    if legend_name is not None:
        text, box, size, border, _ = texts[legend_name]
        legend_payload, legend_header = text_locations[legend_name]
        size = point_size(size)
        items = []
        single_space = True
        component_keys = False
        pos = 0
        lines = text.splitlines(keepends=True)
        # Origin can put several adjacent legend samples on the same native text line.
        inline = False
        if (distribution or spatial_bars) and len(lines) == 1:
            lines = re.split(r"(?<=.)(?=\\l\(\d+\))", text)
            inline = len(lines) > 1
        table = None
        heading = len(lines) > 1 and not lines[0].startswith("\\l(") and lines[1].startswith("\\l(")
        if not inline and (heading or any(line.count("\\l(") > 1 for line in lines)):
            table = originlegend.read(text)
            lines = [row for _, row in table.entries]
        inline_columns = bool(inline and spatial_bars)
        plane_rows = (
            not reader.legacy_captions
            and spatial_bars
            and not inline
            and len(plane_plots) == len(curves)
        )
        connected_keys = plane_rows and any("bar_anchor" in sr for sr in series)
        legend_headers = (
            camera["camera"].get("floor_axes", {}).get("headers", []) if spatial_bars else []
        )
        if (
            ternary
            and reader.native_header_captions
            and reader.native_worksheet_legends
            and not reader.legacy_captions
        ):
            legend_headers = [
                dict(column=sr["ternary"]["z"], fallback=labels(curve[2])[1][0])
                for sr, curve in zip(series, curves, strict=True)
            ]
        # Connected columns acquired their caption links together with the
        # floor axes. Replaying a pre-floor panel must restore both together.
        if (
            plane_rows
            and reader.native_worksheet_legends
            and not legend_headers
            and (reader.native_floor_axes or not connected_keys)
        ):
            # The swatch belongs to the plot. The automatic caption follows its
            # ordinate column, including a plotted subrange of that column.
            legend_headers = [
                dict(column=sr["y"], fallback=labels(curve[2])[1][0])
                for sr, curve in zip(plane_plots, curves, strict=True)
            ]
        elif (inline_columns or volume_stack) and not legend_headers:
            legend_headers = [
                dict(column=key, fallback=labels(key)[1][0]) for _, _, key, _, _ in curves
            ]
        linked_legend = (
            (cartesian_captions and _ordinary_caption_plots(curves))
            or (
                worksheet_titles
                and (sample_titles or (spatial and all(c[0][76] == 204 for c in curves)))
            )
        ) and not (stacks and origingroupstyle.column_groups_from_comments(layer, scale_owners))
        comment_columns = (
            _legend_comment_columns(header, curves, series, data, slices, labels, column_metadata)
            if reader.native_worksheet_legends
            and not reader.legacy_captions
            and coordinate_system == 0
            else {}
        )
        for line_index, line in enumerate(lines):
            if table:
                pos = table.entries[line_index][0]
            row = line.rstrip("\r\n")
            if inline_columns and line_index + 1 < len(lines):
                row = row.rstrip(" ")  # The inter-sample gap is outside the editable caption.
            grouped_entry = originrowgroups.legend_entry(
                row,
                group_columns,
                profile=row_profiles,
                indexed_symbols=indexed_symbols,
                category_fill=radial_bubbles,
            )
            box_entry = originquartiles.legend_entry(row, len(curves)) if quartiles else None
            map_entry = re.fullmatch(r"\\l\((\d+),P(\d+)\)(\s*)(.*)", row) if map_members else None
            if map_entry:
                plot, member = int(map_entry[1]), int(map_entry[2])
                if (plot, member) not in map_members:
                    raise OriginFormatError("Unresolved bar map legend component")
                member_id, key, column = map_members[plot, member]
                native = map_entry[4]
                span = (pos + len(row[: map_entry.start(4)].encode()), pos + len(row.encode()))
                gid = f"axes_0.legend.texts_{len(items)}"
                item = dict(index=len(items), series=member_id, label=native)
                if native.upper() == f"%({plot}P{member},@LN)":
                    _, (short, long_name, _, _) = labels(key)
                    item.update(
                        label=short,
                        worksheet_label=dict(
                            column=column, include_unit=False, prefer_comment=False
                        ),
                    )
                    remember(
                        gid,
                        "text",
                        legend_payload,
                        (span, long_name or short),
                        "linked_text",
                    )
                elif "%(" in native or "\\" in native:
                    raise OriginFormatError("Unsupported bar map legend expression")
                else:
                    remember(gid, "text", legend_payload, span, "text")
            elif image_key:
                native = label = image_key[1]
                if native == "%(1)":
                    label = title or (
                        f"[{matrix_captions['%(1@W, @PN)']}]{matrix_captions['%(1@W, @SN)']}!1"
                    )
                begin = pos + len(row[: image_key.start(1)].encode())
                span = (begin, begin + len(native.encode()))
                gid = f"axes_0.legend.texts_{len(items)}"
                item = dict(index=0, label=label, series=series[0]["id"], sample="colormap")
                remember(gid, "text", legend_payload, (span, label), "linked_text")
            elif box_entry:
                component_keys = True
                sid, native, displayed = box_entry
                span = (pos + len(row.encode()) - len(native.encode()), pos + len(row.encode()))
                gid = f"axes_0.legend.texts_{len(items)}"
                item = dict(index=len(items), series=sid, label=displayed)
                remember(gid, "text", legend_payload, (span, displayed), "linked_text")
            elif grouped_entry:
                plot, member, linked, native, prefix = grouped_entry
                begin = pos + len(prefix.encode())
                span = (begin, begin + len(native.encode()))
                gid = f"axes_0.legend.texts_{len(items)}"
                item = dict(index=len(items), series=f"plot{plot}", member=member, label=native)
                if linked:
                    item.update(label="@@@", group_label=True)
                    levels = list(dict.fromkeys(data[group_columns[plot]]))
                    displayed = levels[member] if member < len(levels) else item["label"]
                    remember(gid, "text", legend_payload, (span, displayed), "linked_text")
                else:
                    remember(gid, "text", legend_payload, span, "text")
            else:
                match = originlegend.ITEM.fullmatch(row)
                plot_count = 1 + len(matrix_overlays) if matrix_cells else len(curves)
                owner, _, number = match[1].rpartition(".") if match else ("", "", "0")
                if owner:
                    if not linked_pair or sample_count != 1 or layout is None:
                        raise OriginFormatError("Unresolved layer legend sample")
                    layout.setdefault("sample_layers", {})[len(items)] = int(owner)
                number = int(number)
                if not number or (not empty_cartesian and number > plot_count):
                    # Rebuilding the legend restores a curve's entry, not an
                    # image's extra lines, so the two are worded apart.
                    if matrix_image:
                        raise OriginFormatError(
                            "Unresolved Origin legend entry", code="origin_image_legend_entry"
                        )
                    raise OriginFormatError(
                        "Unresolved Origin legend entry", code="origin_legend_entry"
                    )
                if plot_order:
                    number = plot_order.numbers[number - 1]
                single_space = single_space and match["gap"] == " "
                begin = pos + len(row[: match.start("caption")].encode())
                gid = f"axes_0.legend.texts_{len(items)}"
                record = legend_payload
                native = match["caption"]
                span = (begin, begin + len(native.encode()))
                if run := origintext.legend_caption_run(native):
                    inner = tuple(begin + offset for offset in run.span)
                    for prop in ("color", "weight", "style"):
                        remember(gid, prop, record, (span, inner), "legend_entry_style")
                        if prop in run.style:
                            patch(gid, prop, run.style[prop])
                    native, span = run.text, inner
                if empty_cartesian:
                    # The unattached swatch reserves its normal width. Viewer prints
                    # an unbound numeric placeholder literally, with a space after %.
                    if re.fullmatch(r"%\([1-9][0-9]*\)", native):
                        label = "% " + native[1:]
                        remember(gid, "text", record, (span, label), "linked_text")
                    else:
                        label = caption(gid, native, record, span)
                    item = dict(index=len(items), label=label, sample="none")
                else:
                    link = {} if linked_legend else None
                    label = caption(gid, native, record, span, legend_link=link)
                    item = dict(index=len(items), label=label, series=f"plot{number}")
                    if link and (resolved := caption_column(link)) and label != native:
                        fallback = resolved.pop("fallback")
                        include_caption_comment(resolved)
                        if (
                            chartmodel.worksheet_caption(resolved, fallback, column_metadata)
                            == label
                        ):
                            item.update(label=fallback, worksheet_label=resolved)
                            if layout is not None:
                                layout["cartesian_captions"] = True
                token = re.fullmatch(r"%\(([1-9][0-9]{0,4})(?:,\s*@LM)?\)", native, re.I)
                if token and int(token[1]) in comment_columns and label != native:
                    key, short = comment_columns[int(token[1])]
                    item.update(
                        label=short,
                        worksheet_label=dict(column=key, include_unit=False, prefer_comment=True),
                    )
                if legend_headers and (not ternary or label != native):
                    linked = re.fullmatch(r"%\((\d+)\)", native)
                    if linked and 1 <= int(linked[1]) <= len(legend_headers):
                        mode = _automatic_legend_option(header)
                        composed = volume_stack and mode == "custom" and replay_format == "@LC-@LL"
                        if mode in ("LG", "LA", "LM") or composed:
                            owner = legend_headers[int(linked[1]) - 1]
                            item.update(
                                label=owner["fallback"],
                                worksheet_label=dict(
                                    column=owner["column"],
                                    include_unit=mode == "LG",
                                    prefer_comment=mode == "LM",
                                    **({"comment_separator": "-"} if composed else {}),
                                ),
                            )
            if "worksheet_label" not in item and "\\" in item["label"]:
                preview_caption(item["label"], gid)
            if ternary and "worksheet_label" in item:
                include_caption_comment(item["worksheet_label"])
            if layout is not None and "worksheet_label" in item:
                layout.setdefault("worksheet_captions", {})[gid] = item
            pos += len(line.encode())
            source = item.get("series")
            if source in top_series and (int(source[4:]), "markeredgecolor") in column_paints:
                item["when_hidden"] = top_series[source][0]
            items.append(item)
        node("legend")
        legrect = rect(box)
        remember("axes_0.legend", "visible", legend_header, 40, "object_visible")
        if opju.sparse(raw, legend_header[0], 41)[40] & 16:
            patch("axes_0.legend", "visible", False)
        # Projected scatter, grouped scatter and line/symbol keys share the native text box.
        native_anchor = anchors_by_name.get(legend_name)
        plot_types = {curve[0][76] for curve in curves}
        # Line/symbol text uses the same layer units as its axes. Its cached
        # rectangle can predate a label edit, so prefer the attachment point.
        line_symbol = plot_types == {202} and coordinate_system == 0
        scaled_symbols = line_symbol and native_scale != 1
        # A Cartesian text box scales with its layer, including when
        # separate error records accompany the lines and symbols.
        scaled_xy = (
            not reader.archived_scatter_defaults
            and curve_scale != 1
            and axis_scale != 1
            and plot_types <= {200, 201, 202, 231}
        )
        indexed_series = {f"plot{i}" for i in indexed_symbols}
        indexed_key = bool(indexed_series) and all(
            item["series"] in indexed_series and "member" in item for item in items
        )
        layer_samples = bool(layout and layout.get("sample_layers"))
        text_sample = bool(
            not reader.legacy_captions
            and (
                empty_cartesian
                or layer_samples
                or indexed_key
                or scaled_xy
                or (line_symbol and (not scaled_symbols or axis_scale != 1))
                or ((common_pens or independent_scatter or ternary) and plot_types == {201})
            )
            and (border in (0, 128) or layer_samples and border == 129)
            and native_anchor
            and native_anchor[0] in (0, 2, 8, 128)
            and not rotations.get(legend_name)
            and single_space
            and (indexed_key or not any("member" in item for item in items))
        )
        if scaled_symbols and not text_sample:
            diagnostics.append("text_appearance")
        # A one-space column sample has the same line box on flat and
        # projected layers. Flat layers attach at the painted frame itself.
        column_keys = bool(
            not reader.legacy_captions
            # A 10.4 graph with one ungrouped column draws the same key.
            and (stacks or style_104 and len(curves) == 1)
            and not scale_owners
            and plot_types == {203}
            and native_anchor
            and native_anchor[0] in (0, 8)
        )
        boxed_keys = bool(
            (plane_rows or column_keys)
            and single_space
            and border == 128
            and native_anchor
            and native_anchor[0] in (0, 2, 8, 128)
            and not rotations.get(legend_name)
        )
        if legend_name in font_families:
            family = display_family(font_families[legend_name])
            # A 10.4 legend names the application font like the axis text does,
            # or it would fall back to the drawing library's own face. Older
            # projects keep their replayed result.
            if (
                style_104 or grouped_xyz or inline_columns or text_sample or boxed_keys
            ) and family == "":
                family = origintext.INHERITED_FAMILY
            for item in items:
                gid = f"axes_0.legend.texts_{item['index']}"
                if family:
                    patch(gid, "fontfamily", family)
                remember(gid, "fontfamily", legend_payload, 0, "legend_family")
        anchor = None if reader.legacy_captions else native_anchor
        if anchor and anchor[0] == 128:
            # These automatic text attachments resolve to the upper left.
            # Moving its fractional anchor in Viewer moves the entire legend;
            # moving only its cached rectangle leaves the printed page unchanged.
            anchor = (0, *anchor[1:]) if inline_columns or text_sample or boxed_keys else None
        # Rectangular samples can be freely positioned by attaching the native
        # lower-left corner to the same page point as the shared legend editor.
        bottom_left_drag = bool(
            text_sample
            or boxed_keys
            or image_key
            or (grouped_xyz or spatial_intervals)
            and single_space
            and border == 128
        )
        if anchor and anchor[0] == 8 and not bottom_left_drag:
            anchor = None
        # A 10.4 column legend has a shorter key on wider rows, unless it keeps
        # the frame insets an older release stored: saving such a project again
        # changes the style version and nothing on the page. Panels imported
        # before the insets were read hold the shorter key for those too.
        short_key = bool(
            style_104
            and column_keys
            and not (
                reader.native_tall_column_key
                and any(opju.sparse(memoryview(raw)[slice(*legend_header)], 0, 50)[42:50])
            )
        )
        upright_keys = bool(stacks and not scale_owners and anchor and anchor[0] == 2)
        column_symbol_key = any("when_hidden" in item for item in items)
        # 边框只决定画不画框：无框图例里柱的色块仍是 Origin 的标准矩形样本。
        plain_columns = bool(
            reader.native_plain_keys
            and border == 0
            and 203 in plot_types
            and items
            and all(
                "member" not in item
                and any(s["kind"] == "bar" and s["id"] == item.get("series") for s in series)
                for item in items
            )
        )
        bar_sample = (
            (
                horizontal_bars
                or upright_keys
                or column_symbol_key
                or spatial_intervals
                or volume_stack
                or (boxed_keys and not connected_keys)
                or plain_columns
            )
            and anchor is not None
            and single_space
            and (border == 128 or plain_columns)
        )
        paired_sample = bool(
            (scale_owners or grouped_xyz or radar_rulers or (boxed_keys and connected_keys))
            and anchor is not None
            and single_space
            and border == 128
        )
        arrow_sample = arrow_rows and anchor is not None and single_space and border == 128
        placement = (
            {"anchor": "upper left"}
            if row_profiles
            # 无框柱图例只换样本尺寸：位置仍按 loc_frac 写，否则挪动后存不进副本。
            or bar_sample
            and not plain_columns
            or paired_sample
            or arrow_sample
            or text_sample
            or image_key
            else {}
        )
        if anchor is not None:
            corner, (fx, fy), _ = anchor
            x, y, width, height = frame_rect
            left, top = x + width * fx, y + height * fy
            if corner == 2:
                placement["anchor"] = "upper right"
                legrect[:2] = [left - legrect[2], top]
            elif corner == 8:
                placement["anchor"] = "lower left"
                legrect[:2] = [left, top - legrect[3]]
                patch("axes_0.legend", "loc_frac", [left / w, top / h])
            else:
                # Unmoved layouts already stored the same coordinates as integers.
                # Keep their exact chart identity when both representations agree.
                for index, value in enumerate((left, top)):
                    if not math.isclose(legrect[index], value, rel_tol=0, abs_tol=1e-10):
                        legrect[index] = value
            remember(
                "axes_0.legend",
                "loc_frac",
                legend_header,
                (w / width, h / height, corner, legend_payload),
                "legend_anchor",
            )
        # Plain line/symbol legend tokens with one separating space share a font-relative
        # line box. The cached object rectangle can predate a font or label change.
        simple_series = {s["id"] for s in series if s["kind"] in ("scatter", "line")}
        font_scaled = bool(
            anchors_by_name.get(legend_name) is not None
            and anchors_by_name[legend_name][0] in (0, 2)
            and border == 0
            and not text_sample
            and all(item.get("series") in simple_series and "member" not in item for item in items)
            and single_space
            and not rotations.get(legend_name)
        )
        if layout is not None:
            layout["legend"] = LegendBox(
                legend_header,
                box[0],
                box[2],
                box[1],
                box[3],
                unit,
                round(w / unit),
                round(h / unit),
                legrect[1] / h,
                placement.get("anchor"),
                font_scaled,
                component_keys
                or bar_sample
                or paired_sample
                or arrow_sample
                or inline_columns
                or text_sample
                # A box narrower than its line wraps the name under the
                # strip, so an edit stores the measured width and height.
                or bool(image_key),
                bottom_left_drag,
                tuple(rect(box))
                if (text_sample or boxed_keys or image_key) and native_anchor[0] in (8, 128)
                else None,
                tuple(frame_rect) if bottom_left_drag else None,
            )
        if image_key:
            # A strip 0.9 em high, or 1.01 em over its name as Origin 2027
            # draws it in Arial. Its own line box also keeps the generic
            # text-box fit away: that fit would close the gap before the name.
            tall = image_key_under and reader.native_tall_image_key
            high = originreplay.TALL_IMAGE_KEY_EM if tall else 0.9
            placement["handle_height"] = (high - 0.35 * 0.7) / 0.65
            # Viewer centres the strip in the text line; the shared legend
            # stands it on the baseline, a quarter of the font size higher.
            # Beside the strip the renderer also lets the strip down to
            # Viewer's baseline, which takes less inset to stay in place.
            inset = [0.0, 0.25 if image_key_under else 0.08, 0.0, 0.0]
            placement["row_padding"] = dict(clear=inset, painted=inset)
            if image_key_under:
                placement["column_layout"] = "stacked"
        # Keys of a hidden plot's parts go with it, as the plot's own key does.
        concealed_parts = {s["id"] for i in concealed for s in drawn.get(i, ())}
        if any(item.get("series") in visibility_plots | concealed_parts for item in items):
            placement["follow_visibility"] = True
        if font_scaled:
            placement["column_layout"] = "tabs"
        if font_scaled or text_sample:
            placement["label_metrics"] = "typographic"
        if bottom_left_drag and anchor is not None and not (text_sample or boxed_keys):
            # Viewer places the scene swatches below the text object's fill.
            placement["frame_over_keys"] = True
        if text_sample or font_scaled:
            # Toggling bit 6 in Viewer moves the painted frame inside the attachment.
            # A transparent pen and brush leave the text at the unpadded corner.
            header_bytes = opju.sparse(raw[slice(*legend_header)], 0, 114, minimum=41)
            inset = len(header_bytes) > 113 and header_bytes[113] & 0x40
            # Measure the top line's headroom as part of the same box that
            # paints the frame. It also follows the legend when it is dragged.
            clear = [0, 1 / 6, 0, 0]
            placement["frame_outset"] = 0.0 if inset else 0.125
            placement["row_padding"] = dict(
                clear=clear, painted=[v + 0.125 for v in clear] if inset else clear
            )
        elif arrow_sample:
            # The square-key padding belongs to the left and top only; the
            # frame ends one eighth of an em past the label and the last row.
            placement["row_padding"] = dict(
                clear=[0.215, 0.215, 0, 0], painted=[0.215, 0.215, 0, 0]
            )
        elif inline_columns:
            # Solid XYY keys occupy the centre half of a two-line-height sample.
            placement["handle_height"] = (0.75 - 0.35 * 0.7) / 0.65
            placement["row_padding"] = dict(
                clear=[0.57, 0.17, 0.57, 0], painted=[0.57, 0.17, 0.57, 0]
            )
        elif bar_sample or inline:
            # Matplotlib removes a font-relative descent from handleheight. Native
            # rectangular samples are one Windows text line high, less the outline.
            short = short_key
            line = originreplay.SHORT_COLUMN_KEY_EM if short else 1.09
            placement["handle_height"] = (line - 0.35 * 0.7) / 0.65
            if not short:
                placement["sample_ink"] = _SAMPLE_INK
            if boxed_keys:
                # Flat column keys pad their own box up to the saved margin.
                placement["frame_outset"] = 0.125 if plane_rows else 0.0
        elif paired_sample:
            placement["handle_height"] = (0.87 - 0.35 * 0.7) / 0.65
            placement["sample_ink"] = _SAMPLE_INK
            # The frame on connected columns expands outside the anchor.
            # Adding ink does not shift the keys or their captions.
            painted = [0.25, 0.125, 0, 0]
            if connected_keys:
                placement["frame_outset"] = 0.125
            placement["row_padding"] = dict(
                clear=painted if connected_keys else [0.125, 0, 0.125, 0], painted=painted
            )
        if empty_cartesian:
            # Viewer preserves the empty key's anchor and label, but its font-sized
            # frame can differ from the box in the author's saved page preview.
            diagnostics.append("text_appearance")
            placement["axes"] = ax["id"]
        bubble_keys = bool(
            radial_bubbles
            and anchor is None
            and not placement
            and len(items) > 1
            and all("member" in item for item in items)
            and 0 <= originrowgroups.bubble_key_spacing(legrect[3], size, len(items)) <= 10
        )
        if bubble_keys:
            padding = chartlooks.BUBBLE_KEY_PADDING
            placement = dict(
                anchor="upper left",
                handle_height=(originrowgroups.BUBBLE_KEY_HEIGHT - 0.35 * 0.7) / 0.65,
                row_padding=dict(clear=padding, painted=padding),
            )
        # Line samples of a grouped legend have their own box metrics.
        line_keys = bool(
            placement
            and all("member" in item for item in items)
            and {s["kind"] for s in series if s["id"] in {i.get("series") for i in items}}
            == {"line"}
            and not (row_profiles or bar_sample or paired_sample or arrow_sample or text_sample)
            and not (image_key or inline or component_keys or font_scaled)
        )
        if line_keys:
            headroom = [0, originrowgroups.LINE_KEY_HEADROOM, 0, 0]
            placement["row_padding"] = dict(clear=headroom, painted=headroom)
        legends.append(dict(id="main", node="legend", rect=legrect, entries=items, **placement))
        if inline:
            patch("axes_0.legend", "ncol", len(items))
        # In the native text record Viewer paints the independent pen and
        # brush even when the cached frame flag is clear. Either ink can be none.
        frame_on = text_sample or border >= 128
        # A free-positioned matplotlib legend places its lower left at loc_frac.
        spacing = dict(borderpad=0.0, labelspacing=0.0, handletextpad=0.0)
        if table and not font_scaled:
            raise OriginFormatError("Unsupported native legend column layout")
        if font_scaled:
            payload = legend_payload
            if table and table.columns > 1:
                spacing.update(ncol=table.columns, columnspacing=table.spacing)
            if table and table.heading:
                title, heading_size = originlegend.heading_values(table.heading, size)
                spacing.update(title=title, title_fontsize=heading_size)
            for attr in ("title", "title_fontsize"):
                remember("axes_0.legend", attr, payload, None, "legend_heading")
            if len(items) > 1:
                geometry = (
                    len(items),
                    table.columns if table else 1,
                    table.spacing if table else originlegend.COLUMN_GAP,
                )
                for attr in ("ncol", "columnspacing"):
                    remember("axes_0.legend", attr, payload, geometry, "legend_columns")
            brush = _title_style(raw, payload)
            if len(brush) < 46:
                raise OriginFormatError("Missing legend paint settings")
            face, edge = opju.optional_color(brush, 26), opju.optional_color(brush, 42)
            pen = opju.uint16(brush, 40) / 500
            frame_on = face != "none" or (edge != "none" and pen > 0)
            # There is no separate frame toggle on these legends. An
            # unpainted frame gets an opaque, square pen when first shown.
            spacing.update(frame_rounded=False, framealpha=1)
            if frame_on:
                spacing.update(frame_linewidth=pen, facecolor=face, edgecolor=edge)
            else:
                spacing.update(origintext.LEGEND_FRAME_DEFAULTS)
            for prop in ("frameon", "facecolor", "edgecolor", "frame_linewidth"):
                remember("axes_0.legend", prop, payload, None, "legend_frame")
        if image_key:
            brush = _title_style(raw, legend_payload)
            if len(brush) < 46 or (
                opju.optional_color(brush, 26) != "none"
                or opju.optional_color(brush, 42) != "none"
                and opju.uint16(brush, 40)
            ):
                refusals.append(
                    OriginFormatError(
                        "Unsupported Origin image legend frame", code="origin_key_frame"
                    )
                )
            patch("axes_0.legend", "frameon", False)
            # 色条长度随默认字体走。名字在下时对照过 Origin 2027 的 Arial 导出，
            # 取与柱形样本同样的 2.21 字号；名字在旁时换行位置仍按 2 字号推算。
            spacing.update(
                handlelength=2.21 if tall else 2,
                handletextpad=0.55,
                borderpad=0,
            )
            remember("axes_0.legend", "fontsize", legend_payload, 4, "legend_size")
        elif bar_sample:
            spacing.update(
                handlelength=2.21,
                handletextpad=0.296,
                borderpad=0.145,
                frame_rounded=False,
                frame_linewidth=0.5,
                edgecolor="#000000",
                framealpha=1.0,
            )
            if upright_keys or volume_stack or boxed_keys or plain_columns:
                spacing["labelspacing"] = 0.145
            if volume_stack:
                spacing["borderpad"] = 0
            if short_key:
                spacing["labelspacing"] = 0.205
            # 无框时没有框线要让开，色块贴着保存框的左边。
            if boxed_keys and plane_rows or plain_columns:
                spacing.update(borderpad=0, handletextpad=0.278)
            remember("axes_0.legend", "fontsize", legend_payload, 4, "legend_size")
        elif inline:
            if inline_columns:
                spacing.update(handlelength=1.09, handletextpad=0.85, columnspacing=0.9)
            else:
                spacing.update(handlelength=2.21, handletextpad=0.28, columnspacing=0)
            remember("axes_0.legend", "fontsize", legend_payload, 4, "legend_size")
        elif paired_sample:
            # The paired-column legend keeps its upper corner as the font changes.
            # Its keys, row separation and padding scale with the effective font.
            spacing.update(
                handlelength=1.76,
                handletextpad=0.52,
                borderpad=0 if connected_keys else 0.125,
                labelspacing=0.243,
            )
        elif component_keys or arrow_sample:
            spacing.update(originrowgroups.legend_style(border, marker_only=arrow_sample))
            if arrow_sample:
                spacing["borderpad"] = 0.125
            remember("axes_0.legend", "fontsize", legend_payload, 4, "legend_size")
        elif font_scaled or text_sample:
            # Ordinary samples span two native text line heights. Arial's Windows
            # ascent + descent is 2288/2048 em; the separating space follows
            # the sample. The scatter markers keep their plotted point size.
            spacing.update(
                handlelength=2 * 2288 / 2048,
                handletextpad=originlegend.SPACE_EM,
                labelspacing=0.285,
            )
            remember("axes_0.legend", "fontsize", legend_payload, 4, "legend_size")
        elif placement and all("member" in item for item in items):
            # The ordinal legend tokens lay out their live swatches and labels
            # in units of the text size. The cached bounding rectangle can
            # predate changes to both the font and the worksheet categories.
            remember("axes_0.legend", "fontsize", legend_payload, 4, "legend_size")
            spacing.update(originrowgroups.legend_style(border, marker_only=row_profiles))
            if line_keys:
                spacing.update(originrowgroups.LINE_KEY_STYLE)
            if row_profiles and reader.native_key_margins and _key_margins(raw, legend_payload):
                legends[-1]["frame_outset"] = 0.125
        native_frame_paints = (
            scale_owners
            or paired_sample
            or upright_keys
            or column_symbol_key
            or bool(map_members)
            or inline
            or spatial_intervals
            or boxed_keys
        ) and border == 128
        # 10.4 keeps the cached frame flag on a legend with no box at all.
        if originlegend.states_paint(raw) and border in (128, 129):
            native_frame_paints = True
            if originlegend.shadowed(_title_style(raw, legend_payload)):
                raise OriginFormatError("Unsupported Origin legend shadow")
        if text_sample or native_frame_paints or layer_samples:
            payload = legend_payload
            brush = _title_style(raw, payload)
            if len(brush) < 46:
                raise OriginFormatError("Missing independent legend pen and brush")
            spacing.update(
                frame_rounded=False, frame_linewidth=opju.uint16(brush, 40) / 500, framealpha=1
            )
            for prop, at in (("facecolor", 26), ("edgecolor", 42)):
                spacing[prop] = opju.optional_color(brush, at)
                remember("axes_0.legend", prop, payload, at, "legend_paint")
            half_points = text_sample or connected_keys
            if half_points and _half_point(raw, payload):
                size += 0.5
            layer_scale = axis_scale if text_sample and (line_symbol or scaled_xy) else 1
            if boxed_keys and column_keys:
                layer_scale = column_text_scale
            if layer_scale != 1:
                # The native record stores nominal points. All distances in
                # the shared legend are in page points after layer scaling.
                size = origintext.page_points(size, layer_scale)
                spacing["frame_linewidth"] = origintext.page_points(
                    spacing["frame_linewidth"], layer_scale
                )
            remember(
                "axes_0.legend",
                "frame_linewidth",
                payload,
                (40, layer_scale) if layer_scale != 1 else 40,
                "legend_pen_width",
            )
            remember(
                "axes_0.legend",
                "fontsize",
                payload,
                (4, layer_scale) if layer_scale != 1 else 4,
                "legend_half_size" if half_points else "legend_size",
            )
        # Without a column table there is no frame switch: the record's pen and
        # brush are all that paints. Read them once for both questions below.
        paint = None
        if not font_scaled and not image_key:
            brush = _title_style(raw, legend_payload)
            if len(brush) >= 46:
                paint = dict(
                    frame_linewidth=opju.uint16(brush, 40) / 500,
                    facecolor=opju.optional_color(brush, 26),
                    edgecolor=opju.optional_color(brush, 42),
                )
                # Hiding also resets the dormant paints, so they need a field.
                # A scaled legend shows its pen in page points: keep that scale.
                pen = (fields or {}).get(("axes_0.legend", "frame_linewidth"), (None, 40))[1]
                for prop in ("frameon", *origintext.LEGEND_FRAME_DEFAULTS):
                    control = pen if isinstance(pen, tuple) else None
                    remember("axes_0.legend", prop, legend_payload, control, "legend_frame")
            # Branches that only know the frame's shape take its paints from here.
            if frame_on and paint and "frame_linewidth" in spacing and "facecolor" not in spacing:
                spacing.update(paint)
        # A frame no branch above described still has its pen and brush in the
        # record. Left unset, the plotting library drew its own grey rounded box.
        if frame_on and not {"frame_rounded", "frame_linewidth"} & spacing.keys():
            if paint is None:
                raise OriginFormatError("Missing independent legend pen and brush")
            spacing.update(paint, frame_rounded=False, framealpha=1)
            # These are read from the record, so an edit can be written back to it.
            for prop, at in (("facecolor", 26), ("edgecolor", 42)):
                remember("axes_0.legend", prop, legend_payload, at, "legend_paint")
            remember("axes_0.legend", "frame_linewidth", legend_payload, 40, "legend_pen_width")
            # The saved box width holds the space between a sample and its
            # label, measured in the project font. The plot default is wider
            # and leaves none of it.
            if font_families.get(legend_name) == "":
                for item in items:
                    patch(
                        f"axes_0.legend.texts_{item['index']}",
                        "fontfamily",
                        origintext.INHERITED_FAMILY,
                    )
        # A legend no branch above laid out has only its saved rectangle to go by,
        # so fit_legend spreads its rows over it. Stating the default sample length
        # says so. On a layer with a native scale Origin draws smaller than the
        # cached rectangle, which therefore says nothing about the rows.
        if (
            native_scale == 1
            and "handlelength" not in spacing
            and spacing.get("handletextpad") == spacing.get("borderpad") == 0
        ):
            spacing["handlelength"] = ROW_BOX_SAMPLE
            if fields is not None and ("axes_0.legend", "fontsize") not in fields:
                remember("axes_0.legend", "fontsize", legend_payload, 4, "legend_size")
            kinds = {s["id"]: s["kind"] for s in series}
            keys = {kinds.get(item.get("series")) for item in items}
            # Where a row's name stands follows from the font alone. Columns
            # sharing a layer with another plot type draw a smaller key, by a
            # rule not read from the record: leave their samples as they were.
            mixed = "bar" in keys and len(plot_types) > 1
            # One painted row in a box far above its text is read like the box of
            # an unapplied layer scale below: Origin re-saves such a layer as scale
            # 1 and keeps the box. A box that fits its row keeps the row rules.
            if (
                frame_on
                and reader.native_unscaled_box
                and len(items) == 1
                and legrect[3] > OUTGROWN_BOX * size
            ):
                edges = [0, _ROW_LINE_PAD_EM, 0, 0]
                legends[-1]["row_padding"] = dict(clear=edges, painted=list(edges))
            else:
                if not mixed or reader.native_mixed_rows:
                    legends[-1]["row_offset"] = list(_ROW_BOX_OFFSET)
                if not mixed and (keys <= {"line", "scatter"} or keys == {"bar"}):
                    legends[-1]["sample_box"] = list(_ROW_BOX_SAMPLE_BOX)
                elif (
                    mixed
                    and reader.native_reduced_keys
                    and keys == {"bar"}
                    and any(_title_style(raw, legend_payload)[_REDUCED_KEY_FIELD])
                ):
                    legends[-1]["sample_box"] = list(originreplay.REDUCED_KEY_SAMPLE_BOX)
            if frame_on and reader.native_key_margins and _key_margins(raw, legend_payload):
                legends[-1]["frame_outset"] = 0.125
            if layout is not None:
                margin = legends[-1].get("frame_outset", 0)
                # The box sizes the rows, so a new font size needs a new box.
                layout["legend"] = replace(layout["legend"], margin_em=margin, rows_fill=True)
        # Such a layer's saved box keeps the scaled size even though Origin draws
        # the legend unscaled, so a visible frame must not be stretched to it: the
        # saved text's one space is all that separates sample and label.
        if (
            frame_on
            and native_scale != 1
            and axis_scale == column_text_scale == 1
            and "handlelength" not in spacing
            and spacing.get("handletextpad") == spacing.get("borderpad") == 0
        ):
            spacing["handletextpad"] = originlegend.SPACE_EM
            if layout is not None:
                layout["legend"] = replace(layout["legend"], stale_scale=native_scale)
            # The box is the saved rectangle over the scale it never took: one
            # row is the font's whole line high, above what a Matplotlib row takes.
            # In ems, so a new font size keeps the box its saved copy reads as.
            if reader.native_unscaled_box and len(legends[-1]["entries"]) == 1:
                edges = [0, _ROW_LINE_PAD_EM, 0, 0]
                legends[-1]["row_padding"] = dict(clear=edges, painted=list(edges))
            # Drawn unscaled, the text is the record's own size.
            if fields is not None and ("axes_0.legend", "fontsize") not in fields:
                remember("axes_0.legend", "fontsize", legend_payload, 4, "legend_size")
        if bubble_keys:
            spacing.update(originrowgroups.BUBBLE_KEY_STYLE)
            spacing["labelspacing"] = originrowgroups.bubble_key_spacing(
                legrect[3], size, len(items)
            )
            if layout is not None:
                # The row pitch is read from the box height, as in a row box, and
                # the rows hang from the saved top left corner.
                layout["legend"] = replace(
                    layout["legend"],
                    rows_fill=True,
                    anchor_corner="upper left",
                    pitch_from_height=True,
                )
            remember("axes_0.legend", "loc_anchor", legend_header, None, "legend_box_anchor")
        # A box with neither brush nor a visible pen is no box.
        if not image_key:
            if (
                paint is not None
                and paint["facecolor"] == "none"
                and (paint["edgecolor"] == "none" or not paint["frame_linewidth"])
            ):
                frame_on = False
                spacing.update(origintext.LEGEND_FRAME_DEFAULTS)
            patch("axes_0.legend", "frameon", frame_on)
            # A row box draws its rows inside the painted margin. With no box
            # there is no margin: the rows stay where the saved rectangle puts them.
            row_margin = (
                spacing.get("handlelength") == ROW_BOX_SAMPLE
                and not {"handle_height", "row_padding"} & legends[-1].keys()
                and not all("member" in item for item in legends[-1]["entries"])
                and legends[-1].get("frame_outset")
            )
            # The margin follows the frame: the drawing applies it while a box
            # is painted, so switching the box moves the rows as Origin does.
            if row_margin and reader.native_framed_outset:
                legends[-1]["framed_outset"] = row_margin
                if layout is not None and "legend" in layout:
                    layout["legend"] = replace(layout["legend"], framed_em=row_margin)
            if (
                not frame_on
                and reader.native_bare_keys
                and spacing.get("handlelength") == ROW_BOX_SAMPLE
                and legends[-1].get("frame_outset")
            ):
                del legends[-1]["frame_outset"]
                if layout is not None and "legend" in layout:
                    layout["legend"] = replace(layout["legend"], margin_em=0.0)
        patch("axes_0.legend", "fontsize", size)
        for prop, value in spacing.items():
            patch("axes_0.legend", prop, value)
        if "anchor" not in placement:
            patch("axes_0.legend", "loc_frac", [legrect[0] / w, (legrect[1] + legrect[3]) / h])
    annotations = []
    for key, (text, box, size, _, color) in texts.items():
        far_title = top_title and key == top_title_key and key not in primary_titles
        if key != legend_name and (far_title or ternary or key not in ("XB", "YL", "XT", "YR")):
            guide_caption = key in guide_captions and "$(" not in text and "%(" not in text
            if match := re.fullmatch(r"RL([XYZ])([0-9]+)", key):
                dim, index = match.groups()
                dim = dim.lower()
                # Keep cached labels selectable, including dormant labels from older panels.
                # A resolved collection covers its line records, but visible native formula
                # labels can still require Origin-specific formatting.
                hidden = opju.sparse(raw, text_locations[key][1][0], 41)[40] & 16
                if not (marginal_histogram and (key in percentile_notes or hidden)):
                    known = known_references.get(dim, 0)
                    if dim in ax.get("mean_lines", {}):
                        known = cartesian.mean_lines[dim].record_count
                    if not 1 <= int(index) <= known:
                        diagnostics.append("reference_lines")
                    elif not hidden and not guide_caption:
                        diagnostics.append("caption_defaults")
            left, top, width, height = rect(box)
            sid = "axis_title_x_top" if far_title else "note" + str(len(annotations) + 1)
            gid = f"fig.texts_{len(annotations)}"
            size = header_size = point_size(size)
            native = text
            span = (0, len(text.encode()))
            style, source = {}, text
            if not reader.legacy_text:
                label = read_label(text, gid, size)
                text, span, size = label.text, label.span, label.fontsize(size)
                if reader.native_note_lines:
                    text = text.replace("\r\n", "\n").replace("\r", "\n")
                style = label.style.copy()
                # The empty native slot inherits the Viewer font. A label escape takes precedence.
                family = font_families.get(key)
                if family is not None:
                    style.setdefault("fontfamily", family or origintext.INHERITED_FAMILY)
                for prop, value in style.items():
                    if prop == "color" and span[0]:
                        color = value
                    else:
                        patch(gid, prop, value)
            if color is None:
                begin, end = text_locations[key][1]
                color = opju.color(opju.sparse(raw[begin:end], 0, 55), 51)
                diagnostics.append("text_appearance")
            if guide_caption:
                guide_captions[key]["caption"] = sid
                # Read the attachment in data units, never the rectangle saved
                # at the last zoom. Empty off-screen slots have no usable anchor.
                hdr = opju.sparse(raw, text_locations[key][1][0], 41)
                if hdr[40] & ~16 == 0x22:
                    fx, fy = struct.unpack_from("<dd", hdr, 19)
                    if 0 < fx < math.inf and 0 < fy < math.inf:
                        guide_captions[key]["caption_x"] = fx
            elif rotations[key]:
                patch(gid, "rotation", rotations[key])
            text_fields("text:" + sid, key, style, gid)
            owner = "text:" + sid
            caption_parts = None
            vertex_title = ternary and key in ("XB", "XT", "YL", "YR", "ZF", "ZB")
            depth_title = waterfall and key in ("ZB", "ZF")
            if depth_title:
                # Its box has no saved position, so it can take more lines as it is.
                remember(owner, "floor_title", text_locations[key][0], True, "floor_title")
            if depth_title and projection_scale != 1:
                remember(owner, "fontsize", text_locations[key][0], projection_scale, "text_format")
                size *= projection_scale
            if depth_title and text == "%(?Z)":
                text = {"label": "Long Name", "unit": "Units", "comment": "Comments"}[
                    ax["depth_projection"]["source"]
                ]
                remember(owner, "text", text_locations[key][0], (span, text), "linked_text")
            elif far_title:
                if auto_top and "x" in secondary:
                    ax["top_xlabel_layout"] = dict(
                        text=sid, fontfamily=origintext.INHERITED_FAMILY, **_XTITLE_ARMS
                    )
                text = caption(owner, text, text_locations[key][0], span)
                left += width / 2
                patch(gid, "ha", "center")
            elif matrix_captions and "%(" in text:
                tokens = re.findall(r"%\([^()]*\)", text)
                if not tokens or any(token not in matrix_captions for token in tokens):
                    diagnostics.append("unresolved_caption")
                text = re.sub(r"%\([^()]*\)", lambda m: matrix_captions.get(m[0], m[0]), text)
                remember(owner, "text", text_locations[key][0], (span, text), "linked_text")
            elif vertex_title and "%(" in text:
                parts = originternary.vertex_caption_parts(
                    text,
                    curves,
                    ids,
                    labels,
                    use_bound_column,
                    _automatic_title_option(header) if reader.native_header_captions else "LA",
                    cyclic=cyclic,
                )
                for part in parts:
                    if isinstance(part, dict):
                        include_caption_comment(part)
                text = chartmodel.page_caption(parts, column_metadata)
                if reader.native_header_captions:
                    caption_parts = parts
                    if layout is not None:
                        layout.setdefault("page_caption_parts", {})[owner] = parts
                remember(owner, "text", text_locations[key][0], (span, text), "linked_text")
            elif (key == "_TITLE" or (key == "_PTITLE" and sample_group)) and "%(" in text:
                text = caption(owner, text, text_locations[key][0], span, automatic_y_plot=1)
            else:
                remember(owner, "text", text_locations[key][0], span, "text")
            header_span = text_locations[key][1]
            note_header = opju.sparse(memoryview(raw)[slice(*header_span)], 0, 58)
            # A Button Up object has a caption and position but no printed
            # label, even with an empty script. The trigger is independent of
            # the ordinary hide bit. Preserve it when editing the figure.
            suppressed = origintext.is_button(note_header)
            if not suppressed:
                remember("text:" + sid, "visible", header_span, 40, "object_visible")
            if suppressed or note_header[40] & 16:
                patch(gid, "visible", False)
            # A single line sits 80% down its box. Lines below one another follow
            # Origin's advance, and the last one carries the text's baseline.
            drop = height * 0.8
            runs = text_runs.pop(gid, None)
            face, step = style.get("fontfamily"), None
            by_line = reader.native_note_lines and not reader.legacy_text and caption_parts is None
            if by_line:
                # Origin's advance for lines typed into the note later.
                step = origintext.plain_box(1, height, face)[2]
            if by_line and "\n" in text:
                runs = runs or dict(
                    lines=[[{"text": row}] if row else [] for row in text.split("\n")]
                )
                runs.setdefault("follow", True)
                try:
                    scripts = origintext.line_scripts(source)
                    runs["pitch"] = origintext.line_pitch(runs["lines"], 1, face, scripts)
                except OriginFormatError:
                    diagnostics.append("text_appearance")
                    scripts = ()  # Ordinary line spacing.
                    runs["pitch"] = origintext.line_pitch(runs["lines"], 1, face)
                # Lines with scripts follow the size they are shown at, including
                # a whole-note percentage that could not be read as one label.
                drawn = next(
                    (
                        p["value"]
                        for p in reversed(patches)
                        if p["gid"] == gid and p["prop"] == "fontsize"
                    ),
                    size,
                )
                drop = origintext.last_baseline(
                    runs["lines"], height, face, scripts=scripts, size=drawn
                )
            y = top + drop
            placement = {}
            if vertex_title:
                record = opju.sparse(memoryview(raw)[slice(*header_span)], 0, 114)
                baseline = height * 0.3
                position = originternary.title_position(
                    record, key, x_vertex, triangle, baseline, cyclic=cyclic
                )
                if position:
                    left, y, align = position
                    patch(gid, "ha", align)
                    offsets = _title_offset_units(raw, record, box, unit)
                    if offsets and record[40] & ~16 == 34:
                        steps, counts = offsets
                        left += steps[0] * counts[0]
                        y += steps[1] * counts[1]
                        # Keep the cached scaffold geometry for archived bindings. The
                        # live text and the native writer share the displayed font anchor.
                        units = (steps, counts, (w, h))
                        if reader.native_vertex_titles and not rotations[key]:
                            placement = originternary.vertex_font_cell(
                                align,
                                triangle,
                                triangle[1] + triangle[3]
                                if reader.native_base_ticks and component_grid
                                else base_cell_top,
                                steps,
                                counts,
                                cyclic=cyclic,
                            )
                            if not reader.native_vertex_anchors:
                                placement.pop("font_cell_anchor")
                            if (
                                reader.native_base_ticks
                                and component_grid
                                and placement["font_cell_edge"] == "top"
                            ):
                                placement["base_tick_clearance"] = dict(axes=ax["id"], unit_pt=unit)
                        else:
                            units += ((left / w, y / h),)
                        remember(gid, "pos_frac", header_span, units, "axis_title_offset")
            anchor = None if vertex_title else anchors_by_name.get(key)
            if key in percentile_notes:
                if text == "$(v)":
                    text = ""
                elif fmt := re.fullmatch(r"\$\(v,\.(\d{1,2})\*\)", text):
                    percentile_notes[key]["decimal_places"] = int(fmt[1])
                    text = ""
                elif "$(" in text:
                    raise OriginFormatError("Unresolved percentile label format")
                placement = dict(
                    x=0.0, y=frame_rect[1] + frame_rect[3] - y, data_anchor=percentile_notes[key]
                )
                patch(gid, "ha", "center")
                # The offset below the plot is read from the cached box.
                remember("text:" + sid, "layer_follow", header_span, sid, "layer_follow")
            elif anchor and anchor[0] == 14:
                # Origin's layer title is centred on a bottom anchor measured from
                # the top of the layer. Its cached bounding box may contain a formula.
                fx, fy = anchor[1]
                left = frame_rect[0] + fx * frame_rect[2]
                y = frame_rect[1] + fy * frame_rect[3] - (height - drop)
                placement = dict(
                    x=0.0,
                    y=(height - drop),
                    data_anchor=dict(axes=ax["id"], x=fx, y=1 - fy, space="axes"),
                )
                patch(gid, "ha", "center")
                remember("text:" + sid, "pos_frac", header_span, sid, "layer_note_anchor")
            elif anchor and anchor[2] == 2:
                fx, fy = anchor[1]
                placement = dict(x=0.0, y=-drop, data_anchor=dict(axes=ax["id"], x=fx, y=fy))
                if (reader.saved_note_positions or {}).get(sid) == (left, y):
                    if layout is not None:
                        layout.setdefault("cached_data_notes", {})[sid] = (gid, placement)
                        layout.setdefault("cached_note_positions", {})[gid] = [left / w, y / h]
                    placement = {}
                for prop in ("pos_frac", "pos_data"):
                    remember("text:" + sid, prop, header_span, sid, "data_note_anchor")
            elif anchor:
                _, (fx, fy), attachment = anchor
                reference = (0, 0, w, h) if attachment == 1 else frame_rect
                x0, y0, rw, rh = reference
                px, py = x0 + fx * rw, y0 + fy * rh
                geometry = None
                if step is not None:
                    # A panel read by an older version keeps where it was drawn.
                    saved = (reader.saved_note_positions or {}).get(sid)
                    payload = text_locations[key][0]
                    geometry = dict(
                        payload=payload,
                        em=max(
                            size,
                            header_size
                            * max(map(int, re.findall(r"\\p([0-9]+)\(", native)), default=100)
                            / 100,
                        ),
                        height=height,
                        rows=text.count("\n") + 1,
                        drop=drop,
                        source=native,
                        rotation=rotations[key],
                    )
                    if saved not in ((left, y), (px, py + drop)):
                        mx, my, drop = origintextbox.note_offsets(
                            _title_style(raw, payload),
                            em=geometry["em"],
                            height=height,
                            rows=geometry["rows"],
                            drop=drop,
                            text=native,
                            rotated=bool(rotations[key]),
                        )
                        px, py, y = px + mx, py + my, top + drop
                # The native anchor is the note's base geometry. An older Tavotto
                # layout may have rendered the cached rectangle from this same file.
                if abs(px - left) > 1e-10 or abs(py - top) > 1e-10:
                    if (reader.saved_note_positions or {}).get(sid) == (left, y):
                        if layout is not None:
                            layout.setdefault("cached_note_positions", {})[gid] = [left / w, y / h]
                    else:
                        left, y = px, py + drop
                line_box = None
                if step is not None:
                    # One line of the saved box, so that the writer can give an
                    # edited note the box its new number of lines takes.
                    rows = text.count("\n") + 1
                    line_box = (left / w, y / h, height / rows, unit, face)
                remember(
                    "text:" + sid,
                    "pos_frac",
                    header_span,
                    (w, h, reference, drop, line_box, geometry and {**geometry, "at": (left, y)}),
                    "note_anchor",
                )
            ET.SubElement(
                root,
                "text",
                {"id": sid, "x": str(left), "y": str(y), "font-size": str(size), "fill": color},
            ).text = text
            if depth_title and ax["depth_projection"].get("labels_in_plane"):
                # Origin centres the turned title on its saved box. Keep that centre
                # as a page fraction from the anchor, which the reader can move.
                centre = [width / 2 / w, (height / 2 - drop) / h]
                ax["depth_projection"].setdefault("plane_titles", {})[sid] = centre
            item = dict(id=sid, node=sid, x=left, y=y, text=text, fontsize=size, color=color)
            if caption_parts is not None:
                item.update(
                    text=chartmodel.page_caption(caption_parts, {}), caption_parts=caption_parts
                )
            if runs:
                item["runs"] = {**runs, "color": color}
            if step is not None:
                item["line_step"] = step
                if reader.native_line_box and not rotations[key]:
                    item["box_fit"] = "line"  # Origin boxes the text's line.
                    box_style = _title_style(raw, text_locations[key][0])
                    if not origintextbox.has_scripts(native) and (
                        margins := origintextbox.unequal_margins(box_style)
                    ):
                        item["box_margins"] = margins
            annotations.append({**item, **placement})
            if layout is not None:
                layout.setdefault("named_texts", {})[key] = sid
            entries.append(dict(object="text:" + sid, node=sid))
    for item, appearance in row_labels:
        gid = f"fig.texts_{len(annotations)}"
        node(item["id"])
        entries.append(dict(object="text:" + item["id"], node=item["node"]))
        annotations.append(item)
        for prop, value in appearance.items():
            patch(gid, prop, value)
    for item in floating_labels:
        gid = f"fig.texts_{len(annotations)}"
        node(item["id"])
        entries.append(dict(object="text:" + item["id"], node=item["node"]))
        annotations.append(item)
        patch(gid, "ha", "center")
        patch(gid, "fontfamily", label_family or origintext.INHERITED_FAMILY)
        if whole_hidden or not curves[0][0][372] & 16:
            patch(gid, "visible", False)
    for i, (item, target, span, visible) in enumerate(end_labels):
        node(item["node"])
        owner = "text:" + item["id"]
        annotations.append(item)
        entries.append(dict(object=owner, node=item["node"]))
        if target is not None:
            remember(owner, "text", *target)
        remember(owner, "visible", span, 372, "label_visible")
        # An automatic caption changes on a palette edit without an edit to
        # the native label pen. Only an explicit caption override detaches it.
        remember(
            owner,
            "color",
            curve_locations[0],
            134,
            "color" if item["color"] == "auto" else "text_color",
        )
        if not visible:
            patch(f"axes_0.texts_{i}", "visible", False)
        if curves[0][0][131] & 8:
            patch(f"axes_0.texts_{i}", "weight", "bold")
    # Percentile averaging is a graph-wide option. Older projects may contain a
    # stale result for one column; use the intact sibling samples on that layer.
    if box_evidence and (False in box_evidence or True not in box_evidence):
        for item in series:
            item.pop("box_summary", None)
        if layout is not None:
            layout.pop("box_summaries", None)

    if layout is not None and layout.get("box_summaries"):
        samples = {alias for alias, _ in layout["box_summaries"].values()}
        for (_, _, key, first, last), span in zip(curves, curve_locations, strict=True):
            if key in samples and first == 0 and last in (0, records[key].used):
                layout.setdefault("sample_ranges", {}).setdefault(key, []).append((span, last))

    if (
        reader.native_report_outliers
        and originbox.outliers_missing(series, data)
        and "drawing_overlay" not in diagnostics
    ):
        diagnostics.append("drawing_overlay")

    if mean_samples:
        ax["mean_markers"] = dict(samples=mean_samples, **mean_style)
        for prop, off in (
            ("visible", 352),
            ("markersize", 108),
            ("linewidth", 332),
            ("markeredgecolor", 272),
            ("markerfacecolor", 276),
        ):
            remember("axes:axis", "sample_" + prop, box_spans[0], off, "box_symbol")

    native_tables, incomplete_tables = originreports.read_tables(
        raw, start, stop, records, prefixes=prefixes, archived_labels=reader.archived_report_labels
    )
    if native_tables and reader.archived_report_labels and layout is not None:
        layout["archived_annotations"] = True
    if reader.saved_table_columns is not None:
        known = [t for t in native_tables if tuple(t.columns) in reader.saved_table_columns]
        if len(known) != len(native_tables):
            if layout is not None:
                layout["archived_annotations"] = True
            native_tables, incomplete_tables = known, True
    page_tables = []
    for index, table in enumerate(native_tables):
        tid = f"table{index + 1}"
        for key, column in table.columns.items():
            if key in data and data[key] != column:
                raise OriginFormatError("Embedded worksheet column conflicts with plotted data")
            data[key] = column
        if table_slot is None or reader.archived_report_labels:
            node(tid)
        else:
            root.insert(table_slot + index, ET.Element("g", id=tid))
        page_tables.append(
            dict(
                id=tid,
                node=tid,
                rect=[
                    frame_rect[0] + table.anchor[0] * frame_rect[2],
                    frame_rect[1] + table.anchor[1] * frame_rect[3],
                    table.size[0] * unit,
                    table.size[1] * unit,
                ],
                columns=list(table.columns),
                widths=table.widths,
                facecolor=table.facecolor or "#FFFFFF",
            )
        )
        if not reader.archived_report_labels:
            page_tables[-1]["number_format"] = chartfields.PAGE_TABLE_FORMAT
        if table.merged_rows:
            page_tables[-1]["merged_rows"] = table.merged_rows
        entries.append(dict(object="table:" + tid, node=tid))
        remember(
            "table:" + tid,
            "pos_frac",
            table.header,
            (w, h, frame_rect, table.size[1] * unit),
            "table_anchor",
        )
        remember("table:" + tid, "visible", table.header, 40, "object_visible")
        if not table.visible:
            patch(f"axes_0.tables_{index}", "visible", False)
    if native_tables:
        diagnostics.append("table_appearance")
    if incomplete_tables:
        diagnostics.append("unresolved_table")

    axes = [ax]
    if spatial_ordinate:
        right = {k: ax[k] for k in ("rect", "xlim", "xscale", "invert_x", "kind") if k in ax}
        right.update(
            id="right",
            right_y_of=ax["id"],
            ylim=spatial_ordinate["limits"],
            yscale="linear",
            invert_y=False,
            linear_ticks={"y": {"max_intervals": 20, "minor_count": spatial_ordinate["minor"]}},
        )
        axes.append(right)
        node("right_axis")
        entries.append(dict(object="axes:right", node="right_axis"))
    if scale_owners:
        edge = cartesian.edges.get(("y", "far")) if cartesian else None
        scale = edge.independent_scale
        if scale is None or set(ax.get("secondary_ticks", {})) != {"y"}:
            raise OriginFormatError("Missing independent right Y axis")
        marks = ax.pop("secondary_ticks")["y"]
        right = {
            k: ax[k]
            for k in ("rect", "xlim", "xscale", "invert_x", "kind", "category_column")
            if k in ax
        }
        right.update(
            id="right",
            right_y_of=ax["id"],
            ylim=[scale.minimum, scale.maximum],
            yscale="linear",
            invert_y=False,
        )
        # The right edge now owns a separate axis and formatter.
        units = ax.get("tick_divisors", {})
        if "right" in units:
            right["tick_divisors"] = {"y": units.pop("right")}
            if not units:
                del ax["tick_divisors"]
        right["linear_ticks"] = {"y": {"max_intervals": 20, "minor_count": scale.minor_count}}
        right["tick_marks"] = {
            "y_" + level: {
                "near": False,
                "far": direction is not None,
                "direction": direction or "out",
            }
            for level, direction in marks.items()
        }
        for ordinate, model_axis, side, row_index in (
            (0, ax, "near", 8),
            (1, right, "far", 10),
        ):
            bind_tick_inks(
                model_axis,
                "y",
                f"axes_{ordinate}.yticks",
                (side, axis_frames[row_index]),
                default_side=side,
            )
        if ratios := ax.pop("secondary_minor_tick_length_ratio", None):
            right["minor_tick_length_ratio"] = ratios
        axes.append(right)
        node("right_axis")
        entries.append(dict(object="axes:right", node="right_axis"))
        tick_id = "axes_1.yticks"
        patch(tick_id, "major_mode", "step")
        patch(tick_id, "major_step", scale.increment)
        patch(tick_id, "minor_visible", bool(scale.minor_count))
        remember(
            "axes:right", "ylim", (cartesian.start, cartesian.end), ("y", "far"), "opposite_limits"
        )
        remember(
            tick_id, "major_step", (cartesian.start, cartesian.end), ("y", "far"), "opposite_step"
        )
        for prop in ("minor_visible", "minor_mode", "minor_step"):
            remember(
                tick_id,
                prop,
                (cartesian.start, cartesian.end),
                ("y", "far"),
                "opposite_subdivisions",
            )
        far_label = originaxisstyle.numeric_edge(raw, axis_frames[10], include_hidden=True)
        if origintext.native_family(far_label[0], 17) == "":
            patch(tick_id, "fontfamily", origintext.INHERITED_FAMILY)
        if "YR" in texts:
            native, _, size, _, ink = texts["YR"]
            gid = "axes_1.ylabel"
            title = read_label(native, gid)
            payload, span = text_locations["YR"]
            right["ylabel"] = caption(
                gid,
                title.text,
                payload,
                title.span,
                automatic_y_plot=scale_owners.index("right") + 1,
            )
            position = _title_offsets(
                raw, _title_style(raw, payload), span, texts["YR"][1], unit, right=True
            )
            if position:
                steps, counts = position
                right["right_ylabel_layout"] = dict(
                    offset_pt=_title_offset_pt(
                        raw, span, steps, counts, reader.native_title_full_steps
                    ),
                    **_XTITLE_ARMS,
                )
                remember(gid, "pos_frac", span, (steps, counts, (w, h)), "axis_title_offset")
            if rotations["YR"] == 270:
                patch(gid, "va", "bottom")
            text_fields(gid, "YR", title.style)
            patch(gid, "fontsize", title.fontsize(point_size(size)))
            patch(gid, "rotation", rotations["YR"])
            if ink is not None:
                patch(gid, "color", ink)
            if family := display_family(font_families.get("YR")):
                patch(gid, "fontfamily", family)
            for prop, val in title.style.items():
                patch(gid, prop, val)
            remember(gid, "visible", span, 40, "object_visible")
            if opju.sparse(raw, span[0], 41)[40] & 16:
                patch(gid, "visible", False)

    for axis in axes:
        if (
            axis.get("tick_marks")
            and axis.get("kind", "numeric") in ("numeric", "categorical")
            and "depth_projection" not in axis
        ):
            axis["tick_geometry"] = {"length_scale": originmarks.LENGTH_SCALE}
            # Keep the native grid even when an edit fixes the last automatic
            # minor length. Plain matrix frames have no relative mark sizes.
            if not grouped:
                axis["tick_geometry"]["minor_arm_step"] = origintext.page_points(
                    originmarks.ARM_STEP, axis_scale
                )
        if "named_ticks" in axis:
            for dim in tuple(axis["named_ticks"]):
                if not chartmodel.supports_numeric_labels(axis, dim):
                    del axis["named_ticks"][dim]
                    diagnostics.append("axis_format")
            if not axis["named_ticks"]:
                del axis["named_ticks"]
    dataset = {"columns": data}
    if matrix is not None:
        if virtual_contour or (matrix_image and matrix_coordinates.get("float32_grid")):
            # Virtual contours are backed by worksheet doubles, including
            # samples outside the current axis view.
            encoding = "float64le" if virtual_contour else "float32le"
            grid = {
                "encoding": encoding,
                "values": [chartmodel.float_grid_row(row, encoding) for row in values],
            }
        else:
            grid = {"values": values}
        dataset["grids"] = {"grid1": grid}
        if "cell_text" in matrix_coordinates:
            dataset["grids"]["grid1"]["labels"] = matrix_coordinates["cell_text"]
            if layout is not None:
                layout["grid_label_sources"] = {"grid1": matrix_coordinates["text_sources"]}
        if "columns" in matrix_coordinates:
            data.update(matrix_coordinates["columns"])
            if layout is not None:
                layout.setdefault("worksheet_views", {}).update(matrix_coordinates["views"])
                layout["worksheet_headers"] = matrix_coordinates["headers"]
        if grid_sources is not None:
            layout["grid_sources"] = {"grid1": grid_sources}
    if layout is not None and slices:
        layout["column_views"] = slices
    views = {name: view for name, view in slices.items() if view["column"] in data}
    for dim, links in group_tick_links.items():
        # Resolve after plot construction so bounded aliases point to the
        # same worksheet cells used by the plotted samples.
        resolved = [caption_column(link) for link in links]
        if all(resolved) and len(links) <= 1024:
            ax.setdefault("row_tick_labels", {})[dim] = resolved
        else:
            for j, link in enumerate(links):
                _, (short, long, _, _) = labels(link["column"])
                patch(f"axes_0.{dim}ticklabels_{j}", "text", long or short)
            diagnostics.append("caption_defaults")
    for gid, link in axis_label_links.items():
        axis_gid, label = gid.split(".")
        axis = axes[int(axis_gid.removeprefix("axes_"))]
        if not (link := caption_column(link)):
            continue
        if chartmodel.worksheet_caption(link, link["fallback"], column_metadata) != axis.get(label):
            continue
        dim = label[0]
        axis.setdefault("axis_label_links", {})[dim] = link
        if gid in automatic_titles:
            # %(?X) and %(?Y) use the first displayed DataPlot. Keep the
            # original linked column as the fallback when no plots remain.
            candidates = [
                s
                for s in series
                if s["axes"] == axis["id"]
                and s["id"] in visibility_plots
                and s["kind"] in ("line", "scatter", "bar")
            ]
            if (
                candidates
                and candidates[0][dim] == link["column"]
                and len({s[dim] for s in candidates}) > 1
            ):
                sources = []
                for s in candidates:
                    key = slices.get(s[dim], {}).get("column", s[dim])
                    sources.append(dict(series=s["id"], fallback=labels(key)[1][0]))
                axis.setdefault("axis_label_sources", {})[dim] = sources
        if layout is not None:
            layout["cartesian_captions"] = True
            layout.setdefault("page_caption_parts", {})[gid] = [link]
    if layout is not None:
        layout["exchanged_axes"] = exchange_axes
    if display & 0x1F != 0x1F:
        masked = originlayers.apply_display(
            display, exchange_axes, axes, annotations, legends, page_tables, patches
        )
        if layout is not None and masked:
            layout["masked_objects"] = (layer_record, masked)
    # 图层开关“数据画在坐标轴之上”：置位 0x08 表示框线在数据之上
    if not coordinate_system and not layer[104] & 8 and reader.native_data_on_top:
        for axis in axes:
            axis["data_on_top"] = True
            # “数据裁剪到图框”开着（置位 0x20）：贴边符号照 Origin 在框线处裁掉。
            # 只置 0x01 的图层仍整枚画出。
            if layer[138] & 0x20 and not radial_bubbles and reader.native_clip_data:
                axis["clip_data"] = True
    # Origin drops a hidden plot's own labels. Hiding it in the preview leaves
    # them, so hiding such a series is listed as not written.
    if fields is not None and not concealed:
        labelled = {
            item.get("bar_value", {}).get("series", item.get("series_end")) for item in annotations
        } | {
            item["series_end"]
            for axis in axes
            for item in axis.get("band_end_labels", {}).get("items", ())
        }
        for sid in labelled - {None}:
            fields.pop(("series:" + sid, "visible"), None)
    return originlayers.bound_page(
        root,
        engine,
        axes,
        series,
        dataset,
        entries,
        patches,
        diagnostics,
        texts=annotations,
        tables=page_tables,
        column_views=views,
        column_metadata=column_metadata,
        column_differences=differences,
        legends=legends,
    )


def legend_boxes(layout):
    """Map each shared legend ID to its inspector owner and native box."""
    return (
        {
            layer["prefix"] + "main": (
                layer["owners"]["axes_0"] + ".legend",
                layer["layout"]["legend"],
            )
            for layer in layout["layers"]
            if "legend" in layer["layout"]
        }
        if "layers" in layout
        else {"main": ("axes_0.legend", layout["legend"])}
    )


def spatial_layout_upgrade(
    chart, native, defaults, native_defaults, overrides, fields, native_fields
):
    """Restore native scale edges, their titles and linked legend names in an archived panel."""
    original = {(p["gid"], p["prop"]): p["value"] for p in defaults}
    live = {(p["gid"], p["prop"]): p["value"] for p in overrides}
    for key, value in live.items():
        if original.get(key) != value and re.fullmatch(r"axes_\d+\.texts_\d+", key[0]):
            # An old ordinate caption and the newly discovered far X title may
            # share an ordinal. Never transfer edits between native objects.
            if key not in fields or fields[key] != native_fields.get(key):
                return None
    additions, axes = {}, []
    by_id = {ax["id"]: ax for ax in native["model"]["axes"]}
    for ax in chart["model"]["axes"]:
        current = ax.get("depth_projection", {}).get("camera", {})
        source = by_id[ax["id"]]
        camera = source.get("depth_projection", {}).get("camera", {})
        added = next(
            (key for key in ("floor_axes", "axis_edges") if key in camera and key not in current),
            None,
        )
        ticks = camera.get("spatial_ticks", {})
        restore_marks = "minor" in ticks and "minor" not in current.get("spatial_ticks", {})
        if ticks and (added or restore_marks):
            info = {
                k: source[k]
                for k in ("spatial_titles", "band_end_labels", "spatial_major_grid")
                if k in source
            }
            projected = {"spatial_ticks": ticks}
            if added:
                projected[added] = camera[added]
            additions[ax["id"]] = {**info, "camera": projected}
            projection = {**ax["depth_projection"], "camera": {**current, **projected}}
            secondary = source["depth_projection"].get("secondary_z", {})
            if "minor_count" in secondary and "secondary_z" in projection:
                count = secondary["minor_count"]
                additions[ax["id"]]["secondary_minor_count"] = count
                projection["secondary_z"] = {**projection["secondary_z"], "minor_count": count}
            ax = {**ax, **info, "depth_projection": projection}
        axes.append(ax)
    if not additions:
        return None
    names, legends = {}, []
    native_legends = {leg["id"]: leg for leg in native["binding"].get("legend", ())}
    for legend in chart["binding"].get("legend", ()):
        entries = []
        for old, new in zip(
            legend["entries"], native_legends[legend["id"]]["entries"], strict=True
        ):
            if new.get("worksheet_label") and not old.get("worksheet_label"):
                link = dict(
                    index=old["index"], label=new["label"], worksheet_label=new["worksheet_label"]
                )
                names.setdefault(legend["id"], []).append(link)
                old = {**old, **link}
            entries.append(old)
        legends.append({**legend, "entries": entries})
    patches = []
    # Restore only newly discovered native scale defaults. A previous title
    # or tick edit remains authoritative even when its property is also native.
    tick_defaults = {}
    for index, ax in enumerate(native["model"]["axes"]):
        if ax["id"] in additions:
            camera = additions[ax["id"]]["camera"]
            for dim in chartmodel.spatial_tick_dimensions(camera):
                tick_defaults[f"axes_{index}.{dim}ticks"] = chartmodel.spatial_tick_properties(
                    ax["depth_projection"], dim
                )
    for patch in native_defaults:
        key = patch["gid"], patch["prop"]
        if (
            (
                key[1] in tick_defaults.get(key[0], ())
                or (
                    key[1] in ("fontfamily", "fontsize", "axline_color", "axline_width")
                    and re.fullmatch(r"axes_\d+\.(?:[xyz]ticks|texts_\d+)", key[0])
                )
            )
            and original.get(key) != patch["value"]
            and (key not in live or live[key] == original.get(key))
        ):
            patches.append(patch)
    binding = chart["binding"]
    if legends:
        binding = {**binding, "legend": legends}
    return {**chart, "model": {**chart["model"], "axes": axes}, "binding": binding}, dict(
        axes=additions, labels=names, patches=patches
    )


def legend_layout_upgrade(archived, displayed, defaults, *, metric_owners=(), sample_owners=()):
    """Recover inherited legend settings while preserving explicit style and placement edits."""
    old = {(e["gid"], e["prop"]): e["value"] for e in archived}
    hot = {(e["gid"], e["prop"]): e["value"] for e in displayed}
    gids = {
        e["gid"]
        for e in defaults
        if e["gid"].endswith(".legend")
        and e["prop"] == "handlelength"
        and (e["gid"], "handlelength") not in old
        and (e["gid"], "labelspacing") in old
    }
    # Decoding a previously literal caption changes the measured spacing.
    # Refresh only inherited dimensions, even after the text preview was accepted.
    gids.update(
        e["gid"].partition(".texts_")[0]
        for e in defaults
        if ".legend.texts_" in e["gid"] and e["prop"] == "text" and (e["gid"], "text") not in old
    )
    # A caption that older readers left to the drawing library's own face now
    # names the application font; the new widths also change the spacing.
    named = {
        e["gid"].partition(".texts_")[0]
        for e in defaults
        if ".legend.texts_" in e["gid"]
        and e["prop"] == "fontfamily"
        and e["value"] == origintext.INHERITED_FAMILY
        and (e["gid"], "fontfamily") not in old
    }
    # Likewise a visible frame that older readers left to the library's own box.
    framed = {
        e["gid"]
        for e in defaults
        if e["gid"].endswith(".legend")
        and e["prop"] == "frame_rounded"
        and (e["gid"], "frame_rounded") not in old
    }
    gids |= named | framed
    dimensions = {"handlelength", "handletextpad", "labelspacing", "borderpad", "loc_frac"}
    paint = {"frame_rounded", "frame_linewidth", "framealpha", "facecolor", "edgecolor"}
    sample_style = {
        "fontsize",
        "frameon",
        "handlelength",
        "handletextpad",
        "labelspacing",
        "borderpad",
        "frame_rounded",
        "frame_linewidth",
        "framealpha",
        "facecolor",
        "edgecolor",
    }
    updates = []
    for edit in defaults:
        gid, prop = key = (edit["gid"], edit["prop"])
        if hot.get(key) != old.get(key) or hot.get(key) == edit["value"]:
            continue
        if (
            (gid in gids and prop in dimensions)
            or (gid in framed and prop in paint)
            or (gid in metric_owners and prop == "loc_frac" and key in old)
            or (gid in sample_owners and prop in sample_style)
            or (gid.partition(".texts_")[0] in named | set(sample_owners) and prop == "fontfamily")
        ):
            updates.append(edit)
    return updates


def _data_frame(layer):
    return {"clip_to_frame": bool(layer[138] & 1), "above_axes": not bool(layer[104] & 8)}


def fit_legend(legend, edits, measure_legends, frame, legend_box, gid):
    """Fit the shared legend, keeping a painted margin inside the saved top left corner."""
    fitted = _fit_legend_box(legend, edits, measure_legends, frame, legend_box, gid)
    own = {e["prop"]: e["value"] for e in edits if e["gid"] == gid}
    margin = legend.get("frame_outset", 0) * own.get("fontsize", 0)
    if not margin or not _row_box(own):
        return fitted
    return [
        with_patch_value(
            e, [e["value"][0] + margin / frame["w_pt"], e["value"][1] + margin / frame["h_pt"]]
        )
        if e["gid"] == gid and e["prop"] == "loc_frac"
        else e
        for e in fitted
    ]


def _row_box(own):
    return own.get("handlelength") == ROW_BOX_SAMPLE and own.get("borderpad") == 0


def _fit_legend_box(legend, edits, measure_legends, frame, legend_box, gid):
    """Place the shared legend using its native anchor, spacing and rendered text metrics."""
    own = {e["prop"]: e["value"] for e in edits if e["gid"] == gid}
    row_box = _row_box(own)
    if legend.get("anchor") and (
        "handle_height" in legend
        # A row box keeps its saved rectangle; its margin only moves the paint.
        or ("frame_outset" in legend and not row_box)
        or all("member" in entry for entry in legend["entries"])
    ):
        return edits
    element = measure_legends()[gid]
    measured = element["bbox"]
    w, h = frame["w_pt"], frame["h_pt"]
    left, top, width, height = legend["rect"]
    font = own["fontsize"]
    outgrown = (
        row_box
        and height > OUTGROWN_BOX * font * len(legend["entries"])
        and width > OUTGROWN_BOX * measured[2] * w
    )
    # A box taller than its unapplied scale accounts for was spread out by its author.
    stale = legend_box.stale_scale is not None and height <= (
        OUTGROWN_BOX * legend_box.stale_scale * font * len(legend["entries"])
    )
    if stale or outgrown:
        # Only the saved top left corner still stands; the rows measure themselves.
        kept = {"loc_frac": [left / w, top / h + measured[3]]}
        if outgrown:
            kept["handletextpad"] = originlegend.SPACE_EM
        return [
            with_patch_value(e, kept[e["prop"]]) if e["gid"] == gid and e["prop"] in kept else e
            for e in edits
        ]
    if legend_box.font_scaled or legend_box.font_relative_keys:
        # The free anchor is the lower edge. Add integral page units before
        # dividing, so resizing cannot move it by one floating-point unit on
        # reopen. A dragged sub-unit attachment still owns its exact position.
        height_units = legend_box.height_units(element)
        if math.isclose(top, legend_box.top * legend_box.unit_pt, abs_tol=1e-10, rel_tol=0):
            bottom = (legend_box.top + height_units) / legend_box.page_height
        else:
            bottom = top / h + height_units / legend_box.page_height
        return [
            with_patch_value(e, [left / w, bottom])
            if e["gid"] == gid and e["prop"] == "loc_frac"
            else e
            for e in edits
        ]
    gaps = len(legend["entries"]) - 1
    height_units = round(height / legend_box.unit_pt)
    natural_units = round(measured[3] * legend_box.page_height)
    dy = max(0, height_units - natural_units) * legend_box.unit_pt if gaps else 0.0
    # Legend rectangles are stored in integer page device units. Measure the natural
    # width on that same grid, so a longer label changes the box, not the symbol gap.
    gap_units = max(
        0, round(width / legend_box.unit_pt) - round(measured[2] * legend_box.page_width)
    )
    # Nothing about this box's inner layout was read: its saved rectangle is all
    # there is, so divide its height equally among the rows. The sample inset
    # never takes the space the label keeps from its sample.
    pad = 0.0
    if row_box:
        spare = max(0, height_units - natural_units) * legend_box.unit_pt
        inset = gap_units * legend_box.unit_pt - originlegend.SPACE_EM * font
        pad = max(0.0, min(spare / (2 * len(legend["entries"])), inset / 2))
        dy = spare - 2 * pad if gaps else 0.0
    spacing = {
        "labelspacing": dy / (font * gaps) if gaps else 0.0,
        "handletextpad": (gap_units * legend_box.unit_pt - 2 * pad) / font,
        "loc_frac": [
            left / w,
            top / h
            + (max(height_units, natural_units) if gaps or pad else natural_units)
            / legend_box.page_height,
        ],
    }
    if pad:
        spacing["borderpad"] = pad / font
    return [
        with_patch_value(e, spacing[e["prop"]]) if e["gid"] == gid and e["prop"] in spacing else e
        for e in edits
    ]
