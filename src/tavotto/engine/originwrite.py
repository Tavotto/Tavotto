"""Prepare native project copies from fields located by the Origin importer."""

from __future__ import annotations

import dataclasses
import math
import re
import struct
from functools import partial

from . import (
    chartbars,
    chartbubbles,
    chartmodel,
    chartstacks,
    opju,
    originaxisstyle,
    originbarcolors,
    originchart,
    originembedded,
    origingroupstyle,
    originlegend,
    originmarks,
    originmatrix,
    originpie,
    originscaleaxis,
    originspatial,
    originspatialtitles,
    origintext,
    origintextbox,
)
from .manifest_fields import AXIS_FRAME_SIDES
from .opju import (
    OriginFormatError,
    encode_varint as _varbytes,
    graph_preview_spans,
    indexed_text_frame,
    not_written,
    preview_directory as _preview_directory,
    record_frame,
    sparse,
    varint,
)
from .originpack import (
    assemble as _assemble,
    literal_runs as _literal_runs,
    pack_exact as _pack_exact,
    replace_header_fields,
    replace_sparse as _replace_sparse,
)
from .patchspec import make_patch, with_patch_value


class SharedRecordConflict(OriginFormatError):
    """Two submitted graph views request different values in the same project record."""


class LayerScopeError(OriginFormatError):
    """A layer-only view cannot verify edits to shared project records."""


def axis_title_placement(raw, field, anchor, target, *, fixed_y=False):
    """Resolve native title-offset steps and their exact canvas position."""
    _, placement, encoding = field
    width = len(opju.title_offset_slots(raw)) if encoding == "axis_title_offset" else 2
    limit = 1 << (8 * width - 1)
    if encoding == "scale_title_position":
        placement = placement.placement
    steps, original, page_size, *fixed_anchor = placement
    if fixed_anchor:
        (anchor,) = fixed_anchor
    if not anchor or len(target) != 2:
        raise OriginFormatError("Missing rendered native title placement")
    if fixed_y:
        target = (target[0], anchor[1])
    counts, projected = [], []
    for base, point, step, current, size in zip(
        anchor, target, steps, original, page_size, strict=True
    ):
        count = current + round((point - base) * size / step)
        if not -limit <= count < limit:
            raise OriginFormatError("Axis title position exceeds the native offset range")
        counts.append(count)
        projected.append(base + (count - current) * step / size)
    return counts, projected


LEGEND_SIZE_STEPS = {"legend_size": 1, "legend_half_size": 0.5}
_POINT_UNITS = {"points": 500, "tenth_points": 10, "integer_points": 1}


def legend_column_preview(fields, requested):
    """There is no empty terminal cell or dormant tab width in a single native column."""
    patches = []
    for (gid, prop), (_, placement, encoding) in fields.items():
        if prop != "ncol" or encoding != "legend_columns":
            continue
        count, columns, gap = placement
        columns = requested.get((gid, "ncol"), columns)
        if type(columns) in (int, float) and columns > count:
            patches.append(make_patch(gid, prop, count))
        elif columns == 1 and requested.get((gid, "columnspacing"), gap) != originlegend.COLUMN_GAP:
            patches.append(make_patch(gid, "columnspacing", originlegend.COLUMN_GAP))
    return patches


def removed_heading_sizes(fields, defaults, requested):
    """With the heading removed there is nowhere to keep its relative size runs."""
    displayed = {(p["gid"], p["prop"]): p["value"] for p in defaults}
    displayed.update(requested)
    initial = origintext.INHERITED_SIZE_PT
    return [
        make_patch(gid, prop, initial)
        for (gid, prop), (_, _, encoding) in fields.items()
        if prop == "title_fontsize"
        and encoding == "legend_heading"
        and not displayed.get((gid, "title"))
        and displayed.get((gid, prop), initial) != initial
    ]


def move_legend_box(record, box, before, after, *, resize):
    """Move the stored corners and the page anchor by as far as the legend moved."""
    old, new = (
        next(e for e in m["elements"] if e["gid"] == "axes_0.legend")["bbox"]
        for m in (before, after)
    )
    shift = [new[i] - old[i] for i in (0, 1)]
    for offset, axis in ((3, 0), (5, 1), (7, 0), (9, 1)):
        at = struct.unpack_from("<h", sparse(record, 0, 35), offset)[0]
        at += round(shift[axis] * box.page[axis])
        if not -32768 <= at <= 32767:
            raise OriginFormatError("The legend exceeds the native page coordinate range")
        _replace_sparse(record, offset, struct.pack("<h", at), allow_resize=resize)
    point = struct.unpack_from("<2d", sparse(record, 0, 35), 19)
    moved = [value + delta for value, delta in zip(point, shift, strict=True)]
    _replace_sparse(record, 19, struct.pack("<2d", *moved), allow_resize=resize)


def rounded_row_box(overrides, replayed, box):
    """The edits with a row box's place and pads as the stored integer box gives them.

    None unless something differs, and nothing by more than one stored unit.
    """
    wanted = {(p["gid"], p["prop"]): p["value"] for p in replayed if p["gid"].endswith(".legend")}
    shown = {(p["gid"], p["prop"]): p["value"] for p in overrides}
    patches = []
    for (gid, prop), now in wanted.items():
        was = shown.get((gid, prop), 0)
        if was == now:
            continue
        if prop in ("loc_frac", "loc_anchor") and was:
            steps = (abs(a - b) * side for a, b, side in zip(was, now, box.page, strict=True))
        elif prop in ("labelspacing", "handletextpad", "borderpad"):
            moved = now - was
            if prop == "handletextpad":
                # The file stores the whole gap, inset included. The reader splits
                # it, and the inset follows the height, so compare what is stored.
                pad = (gid, "borderpad")
                moved += 2 * (wanted.get(pad, 0) - shown.get(pad, 0))
            steps = (abs(moved) * wanted.get((gid, "fontsize"), 0) / box.unit_pt,)
        else:
            continue
        if any(step > 1 for step in steps):
            return None
        patches.append(make_patch(gid, prop, now))
    if not patches:
        return None
    changed = {(p["gid"], p["prop"]) for p in patches}
    return [*(p for p in overrides if (p["gid"], p["prop"]) not in changed), *patches]


def pinned_legend_overrides(overrides, manifest):
    """The edits with each named legend corner replaced by the point it is drawn at.

    None when there is no named corner to replace. An outside anchor keeps its
    own meaning and is left to the ordinary refusal.
    """
    named = {p["gid"] for p in overrides if p["prop"] == "loc" and p["gid"].endswith(".legend")}
    named -= {p["gid"] for p in overrides if p["prop"] == "loc_anchor"}
    points = []
    for element in manifest.get("elements", ()):
        if element["gid"] in named:
            x, y, _, height = element["bbox"]
            # The anchor is the coordinate that draws the legend where it is now.
            point = element.get("anchor") or [x, y + height]
            points.append(make_patch(element["gid"], "loc_frac", list(point)))
    if not points:
        return None
    pinned = {p["gid"] for p in points}
    kept = [p for p in overrides if p["gid"] not in pinned or p["prop"] not in ("loc", "loc_frac")]
    return [*kept, *points]


def explicit_minor_overrides(overrides, manifest):
    """The edits with automatic minor ticks spelled as the interval they are drawn at.

    A project stores a number of subdivisions. None when no edit shows automatic
    minor ticks over a stated major interval.
    """
    touched = {
        p["gid"]
        for p in overrides
        if (p["prop"], p["value"]) in (("minor_mode", "auto"), ("minor_visible", True))
    }
    # An interval only spaces the ticks of a linear scale.
    linear = {
        f"{element['gid']}.{f['prop'][0]}ticks"
        for element in manifest.get("elements", ())
        for f in element["editable"]
        if f["prop"] in ("xscale", "yscale") and f.get("value") == "linear"
    }
    spelled = {}
    for element in manifest.get("elements", ()):
        if element["gid"] not in touched & linear:
            continue
        values = {f["prop"]: f.get("value") for f in element["editable"]}
        major = values.get("major_step")
        if (
            values.get("minor_visible") is not True
            or values.get("minor_mode") != "auto"
            or type(major) not in (int, float)
            or not major > 0
        ):
            continue
        # matplotlib's AutoMinorLocator divides these leading digits in five.
        leading = 10 ** (math.log10(major) % 1)
        parts = 5 if any(math.isclose(leading, x, rel_tol=1e-5) for x in (1, 2.5, 5, 10)) else 4
        spelled[element["gid"]] = major / parts
    if not spelled:
        return None
    kept = [
        p
        for p in overrides
        if p["gid"] not in spelled or p["prop"] not in ("minor_mode", "minor_step")
    ]
    for gid, step in spelled.items():
        kept += [make_patch(gid, "minor_mode", "step"), make_patch(gid, "minor_step", step)]
    return kept


def dormant_minor_overrides(overrides, defaults):
    """The edits without the imported interval of minor ticks that are hidden.

    A project stores only the number of subdivisions, and hiding them stores
    none, so the reopened copy has no interval to report. An interval the user
    set is kept, and the ordinary check refuses to lose it. None when there is
    nothing to leave out.
    """
    original = {(p["gid"], p["prop"]): p["value"] for p in defaults}
    requested = {(p["gid"], p["prop"]): p["value"] for p in overrides}
    hidden = {
        gid
        for (gid, prop), value in {**original, **requested}.items()
        if prop == "minor_visible" and value is False
    }
    kept = [
        p
        for p in overrides
        if p["gid"] not in hidden
        or p["prop"] not in ("minor_mode", "minor_step")
        or original.get((p["gid"], p["prop"])) != p["value"]
    ]
    return None if len(kept) == len(overrides) else kept


def hidden_legend_paints(fields, defaults, requested):
    """Preview losing dormant colours before removing a free legend's two native paints."""
    displayed = {(p["gid"], p["prop"]): p["value"] for p in defaults}
    displayed.update(requested)
    resets = []
    for (gid, key), (_, _, encoding) in fields.items():
        if key != "frameon" or encoding != "legend_frame" or displayed.get((gid, key)) is not False:
            continue
        for prop, initial in origintext.LEGEND_FRAME_DEFAULTS.items():
            value = displayed.get((gid, prop), initial)
            if isinstance(value, str):
                value = value.upper()
            if value != initial:
                resets.append(make_patch(gid, prop, initial))
    return resets


def redrawn_legend_spacing(overrides, replayed, defaults):
    """``overrides`` with the spacing a reopened legend derives at its new font size.

    The file keeps these lengths itself, so a spacing nobody edited reads back as
    another share of the new size. The caller still requires the same picture.
    """

    def values(patches):
        return {(p["gid"], p["prop"]): p["value"] for p in patches}

    wanted, shown, before = values(overrides), values(replayed), values(defaults)
    derived = {}
    for (gid, prop), now in shown.items():
        key = gid, prop
        size = gid, "fontsize"
        if (
            gid.endswith(".legend")
            and prop in ("labelspacing", "borderpad", "handletextpad")
            and wanted.get(size) != before.get(size)
            and wanted.get(key) == before.get(key)
            and wanted.get(key) not in (None, now)
        ):
            derived[key] = now
    if not derived:
        return []
    return [
        with_patch_value(p, derived[key]) if (key := (p["gid"], p["prop"])) in derived else p
        for p in overrides
    ]


def compared_values(gid, values):
    """Values by property, what paints nothing stated as a fresh import does.

    Escaped dollars outside a formula are plain ones. A legend frame with no paint is off. A text box edge with no width or no ink
    has neither colour nor width.
    """
    text = values.get("text")
    if isinstance(text, str) and "\\$" in text and not origintext.is_math(text):
        # 没有公式的行里，转义美元号与字面美元号画得一样。
        values = {**values, "text": text.replace("\\$", "$")}
    if values.get("bbox_visible") is True and (
        values.get("bbox_edgecolor") == "none" or values.get("bbox_linewidth") == 0
    ):
        values = {**values, "bbox_edgecolor": "none", "bbox_linewidth": 0.0}
    if not (
        gid.endswith(".legend")
        and values.get("frameon") is True
        and values.get("facecolor") == "none"
        and (values.get("edgecolor") == "none" or values.get("frame_linewidth") == 0)
    ):
        return values
    off = {"frameon": False}
    for prop, value in origintext.LEGEND_FRAME_DEFAULTS.items():
        off[prop] = value.lower() if isinstance(value, str) else value
    return {prop: off.get(prop, value) for prop, value in values.items()}


def legend_pen_preview(fields, defaults, requested):
    """The nearest storable pen of each scaled legend whose visible frame is edited."""
    displayed = {(p["gid"], p["prop"]): p["value"] for p in defaults}
    displayed.update(requested)
    patches = []
    for (gid, prop), (_, control, encoding) in fields.items():
        if prop != "frame_linewidth" or encoding not in ("legend_frame", "legend_pen_width"):
            continue
        value = displayed.get((gid, prop))
        if (
            legend_scale(control) == 1
            or value is None
            or displayed.get((gid, "frameon")) is False
            or not {(gid, "frameon"), (gid, prop)} & requested.keys()
        ):
            continue
        nearest, _ = legend_sizes(value, "legend_pen_width", control)
        if value != nearest:
            patches.append(make_patch(gid, prop, nearest))
    return patches


def legend_scale(control):
    return control[1] if isinstance(control, tuple) else 1


def legend_size_context(fields):
    scales = {}
    halves = []
    for (gid, prop), (_, control, encoding) in fields.items():
        if prop != "fontsize" or encoding not in LEGEND_SIZE_STEPS:
            continue
        scale = legend_scale(control)
        if scale != 1:
            scales[gid] = scale
            if LEGEND_SIZE_STEPS[encoding] == 0.5:
                halves.append(gid)
    context = {"legend_scales": scales} if scales else {}
    if halves:
        context["half_point_legends"] = halves
    return context


def legend_sizes(value, encoding, control):
    """Return the nearest page size and its representable nominal size."""
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 32767:
        raise OriginFormatError("Invalid native legend size")
    scale = legend_scale(control)
    nominal = value / scale
    if encoding == "legend_pen_width":
        size = int.from_bytes(_encode("points", nominal, None), "little") / 500
        return origintext.page_points(size, scale), size
    if not 0 < nominal <= 32767:
        raise OriginFormatError("Invalid nominal legend font size")
    step = LEGEND_SIZE_STEPS[encoding]
    size = max(1, math.floor(nominal / step + 0.5) * step)
    return origintext.page_points(size, scale), size


# Bold, italic, underline, colour, font and size escapes.
_STYLE_ESCAPE = re.compile(r"\\(?:[biu]|c\d+|color\([^)]*\)|f:[^(]*|p\d+)\(")


def _text_layout(record):
    style_size, style = varint(record, 1)
    style_end = style + style_size
    text_size, begin = varint(record, style_end)
    if begin + text_size != len(record) or record[-1] or record[0] != 128:
        raise OriginFormatError("Invalid text record extent")
    return style, style_end, text_size, begin


def _whole_points(text, packet, size, style_bytes):
    """Split a half point off a new text size, the way the record stores it.

    Returns the size left for the whole-point field and the style bytes to
    write. A size with another fraction stays whole in the text (a percentage)
    and must clear the flag, or the half point would be added on top of it.
    """
    byte, mask = origintext.HALF_POINT_BYTE, origintext.HALF_POINT_MASK
    style = sparse(packet, 0, byte + 1, minimum=0)
    flags = style[byte] if len(style) > byte else 0
    half = type(size) in (int, float) and size % 1 == 0.5 and size > 1
    if half:
        try:
            # A percentage run scales the half point along with the nominal size,
            # so such a label keeps its whole size in the percentage.
            percentages = origintext.parse(text.decode()).percentages
            half = all(percent == 100 for percent in percentages)
        except (OriginFormatError, UnicodeDecodeError):
            half = False  # Unread runs scale the nominal size; keep it in one place.
    if half:
        size = int(size)
    if bool(flags & mask) != half:
        flags = flags | mask if half else flags & ~mask
        style_bytes = {**(style_bytes or {}), byte: bytes([flags])}
    return size, style_bytes


def _fix_tick_increments(raw, changes, fields, edit_record, native_frames):
    """改过范围或步长的轴若按「刻度个数」排刻度，改成按步长。

    预览照存下的步长画；留着个数模式，Origin 会按新范围另算一个步长。
    """
    for dim in ("x", "y"):
        field = fields.get(("axes:axis", dim + "lim"))
        # 只有直角坐标轴带方向开关；极坐标的同一字节由它自己的字段读写。
        if not field or field[0] not in changes or ("axes:axis", "invert_" + dim) not in fields:
            continue
        span, off, _ = field
        # From、To、步长各一个 double；步长之后第 30 字节的低两位是排刻度的方式。
        before = sparse(raw[span[0] : span[1]], 0, off + 31)
        after = sparse(changes[span], 0, off + 31)
        if after[off + 30] & 3 != 1 or before[off : off + 24] == after[off : off + 24]:
            continue
        flags = bytes([after[off + 30] & ~3])
        _replace_sparse(
            edit_record(span), off + 30, flags, allow_resize=span in native_frames, prefix_size=3
        )


def _rewrite_text(
    record,
    replacements,
    formats=None,
    *,
    legend_corner=None,
    font_code=None,
    base_size=None,
    caption_styles=None,
    legend_columns=None,
    legend_heading=None,
    legend_style=None,
    legend_numbers=None,
    as_characters=(),
    literal=(),
):
    style, style_end, text_size, begin = _text_layout(record)
    text = bytearray(record[begin:-1])
    if caption_styles:
        replacements = replacements.copy()
        as_characters, literal = set(as_characters), set(literal)
        for (span, inner), edits in caption_styles.items():
            if inner in as_characters:
                as_characters.add(span)  # The wrapper replaces the wording's own extent.
            if inner in literal:
                literal.add(span)
            left, right = span
            a, z = inner
            if not 0 <= left <= a <= z <= right <= len(text):
                raise OriginFormatError("Invalid legend caption extent")
            caption = text[left:a] + replacements.pop(inner, text[a:z]) + text[z:right]
            replacements[span], _ = origintext.edited(caption, 1, edits)
    stored = bytes(text).decode(errors="replace")
    for (left, right), value in sorted(replacements.items(), reverse=True):
        if (left, right) not in literal:
            value = origintext.math_runs(value.decode(), stored).encode()
        if (left, right) not in as_characters:
            value = origintext.native_scripts(value.decode(), stored).encode()
        if left == 0 and right == len(text) and text:
            # Replacing a mixed caption consumes the whole packet, including
            # its size escapes. Retain the common scale on the new wording.
            caption = text.decode()
            multiline = "\n" in caption or "\r" in caption
            kept = origintext.rewrapped(caption, value.decode()) if multiline else None
            if kept is not None:
                text[left:right] = kept
                continue
            preview = origintext.inline_caption(caption, 0)
            # The preview reports no font family, so prefer the whole-label
            # reading. It also covers runs repeated per line, which may wrap
            # worksheet substitutions that the preview refuses.
            if preview or multiline:
                try:
                    preview = origintext.parse(caption)
                except OriginFormatError:
                    # Legends routinely fail here on their plot symbols. Refuse
                    # only when plain words would drop styling that was not read.
                    plain = not _STYLE_ESCAPE.search(value.decode())
                    if not preview and plain and _STYLE_ESCAPE.search(caption):
                        raise
            if preview and (preview.percentages or preview.style):
                value = origintext.formatted(value.decode(), preview.style, preview.percentages)
        text[left:right] = value
    if legend_columns:
        text = originlegend.reflow(text, **legend_columns)
    if legend_heading:
        text = originlegend.set_heading(text, **legend_heading)
    if legend_numbers is not None:
        text = originlegend.renumber(text, legend_numbers)
    packet = record[style:style_end]
    new_size = base_size
    formats = dict(formats or {})
    alignment = {k: formats.pop(k) for k in ("ha", "va") if k in formats}
    rotation = formats.pop("rotation", None)
    angle = _encode("angle", rotation, None) if rotation is not None else None
    if formats:
        base = struct.unpack_from("<h", sparse(packet, 0, 6), 4)[0]
        if "fontsize" in formats:
            formats["fontsize"], legend_style = _whole_points(
                text, packet, formats["fontsize"], legend_style
            )
        text, size = origintext.edited(text, base, formats)
        if size != base:
            new_size = size
    style_changed = (
        new_size is not None
        or legend_corner is not None
        or font_code is not None
        or angle is not None
        or bool(alignment)
        or bool(legend_style)
    )
    if len(text) == text_size - 1 and not style_changed:
        return record[:begin] + text + bytes(1)
    error = "Unknown native text style layout"
    expanded = opju.sparse_packet(packet, 1024, invalid=error, oversized=error)
    if font_code is not None:
        if len(expanded) < 8:
            raise OriginFormatError("Incomplete native font style")
        expanded[:2], expanded[6:8] = font_code[:2], font_code[2:]
    if alignment:
        origintext.set_title_alignment(expanded, alignment)
    if legend_corner is not None:
        if expanded[102:103] not in (b"\x00", b"\x02", b"\x08", b"\x80"):
            raise OriginFormatError("Unknown native legend attachment")
        expanded[102] = legend_corner
    if angle is not None:
        expanded[2:4] = angle
    for at, value in (legend_style or {}).items():
        if at + len(value) > len(expanded):
            raise OriginFormatError("Truncated legend pen or brush")
        expanded[at : at + len(value)] = value
    if new_size is not None:
        struct.pack_into("<h", expanded, 4, new_size)
    tail = _varbytes(len(text) + 1) + text + bytes(1)
    available = len(record) - len(tail) - 1
    for width in range(1, 6):
        budget = available - width
        if budget <= 0 or len(_varbytes(budget)) != width:
            continue
        packed = _pack_exact(expanded, budget)
        if packed is not None:
            return b"\x80" + _varbytes(budget) + packed + tail
    # The text payload has its own byte count. Its style and neighbour records can
    # stay byte-identical when the owning file directory supports relocation.
    if not style_changed:
        return record[:style_end] + tail
    packed = _literal_runs(expanded)
    return b"\x80" + _varbytes(len(packed)) + packed + tail


def _rewrite_indexed_text(record, replacements):
    source, suffix, end = indexed_text_frame(record, 0, len(record))
    if end != len(record):
        raise OriginFormatError("Invalid indexed string frame")
    text = bytearray(source)
    for (left, right), value in sorted(replacements.items(), reverse=True):
        text[left:right] = value
    data = text + suffix
    return _indexed_packet(record, data), len(data)


def _indexed_packet(record, data):
    if len(data) > 8192:
        raise OriginFormatError("Indexed tick strings exceed the label budget")
    if record[0] == 0:
        return b"\0" + struct.pack("<I", len(data)) + b"\n" + data + b"\n"
    count, _ = varint(record, 1)
    # Small label changes usually fit the existing compressed frame. Otherwise
    # write complete literal runs, then relocate the project directory once.
    packed = _pack_exact(data, count) if len(data) <= 128 else None
    if packed is None:
        packed = _literal_runs(data)
    return b"\x80" + _varbytes(len(packed)) + packed


def refresh_page_preview(
    project, page, omissions: list[str] | None, render_png, *, render_local=None
):
    """Refresh the selected graph's indexed, literal RGB preview in an edited copy."""
    if not isinstance(project, originchart.ProjectPages):
        project = originchart.ProjectPages(project)
    raw = project.raw
    pointers = []
    try:
        _, _, previews = _preview_directory(raw, pointers=pointers)
    except OriginFormatError:
        # Equal-length semantic edits also work on older, unrecognized directories.
        return raw, "retained"
    selected = project.select(page)
    if isinstance(selected, originembedded.SheetGraph):
        # The indexed preview belongs to the workbook; the report sheet paints
        # its own stored graph each time Origin opens it.
        return raw, "absent"
    (_, _, layers, stop), *_ = selected
    owned = graph_preview_spans(sorted(previews), layers, stop)
    if not owned:
        return raw, "absent"
    if len(owned) != 1 or omissions is None or "other_layers" in omissions:
        # Neither a whole-page redraw nor a local patch can account for unseen content.
        return raw, "retained"
    start, end = owned[0]
    refs = [p for p in pointers if p[1:] == (start, end)]
    length = end - start
    meta = bytearray(raw[start - 64 : start])
    count = _varbytes(64 + length)
    frame = start - 64 - len(count)
    width, height = struct.unpack_from(">II", raw, start + 16)
    if (
        len(refs) != 1
        or frame <= layers[-1]
        or raw[frame - 1 : start - 64] != b"\n" + count
        or raw[start + 12 : start + 16] != b"IHDR"
        or raw[start + 24 : start + 29] != b"\x08\x02\0\0\0"
        or struct.unpack_from("<2Q", meta) != (24, length + 40)
        or meta[24:32] != bytes.fromhex("d73e549028000000")
        or struct.unpack_from("<4I", meta, 36) != (height, width, 3, width * 3)
        or not (0 < min(width, height) and max(width, height) <= opju.MAX_PREVIEW_DIMENSION)
    ):
        return raw, "retained"
    if omissions:
        if render_local is None:
            return raw, "retained"
        native = raw[start:end]
        png = render_local(native, width, omissions)
        if png is None:
            return raw, "retained"
        if png == native:
            return raw, "unchanged"
    else:
        png = render_png(width)
    if (
        len(png) < 45
        or png[:16] != raw[start : start + 16]
        or png[-12:] != raw[end - 12 : end]
        or png[24:29] != raw[start + 24 : start + 29]
    ):
        raise OriginFormatError("Invalid rendered graph thumbnail")
    new_w, new_h = struct.unpack_from(">II", png, 16)
    if new_w != width or not 0 < new_h <= opju.MAX_PREVIEW_DIMENSION:
        raise OriginFormatError("Unexpected rendered graph thumbnail dimensions")
    struct.pack_into("<Q", meta, 8, len(png) + 40)
    struct.pack_into("<I", meta, 36, new_h)
    result = _assemble(
        raw,
        {(frame, start): _varbytes(len(png) + 64) + meta, (start, end): png},
        primary_preview=refs[0],
    )
    # Verify the final index resolves the replacement. Secondary (dark template)
    # thumbnails have independent paint settings and keep their own packets.
    new_start, new_end = _preview_directory(result)[2][previews.index((start, end))]
    if result[new_start:new_end] != png:
        raise OriginFormatError("Saved graph thumbnail differs after replay")
    return result, "updated_with_secondary" if opju.uint16(raw, refs[0][0] + 14) else "updated"


def _encode(encoding, value, original):
    if encoding == "numeric_scale":
        if value not in ("linear", "log"):
            raise OriginFormatError("Unsupported numeric axis scale")
        return bytes([int(value == "log")])
    if encoding == "tick_white_out" and type(value) is bool:
        bit = originaxisstyle.TICK_WHITE_OUT
        return bytes([original[0] | bit if value else original[0] & ~bit])
    if encoding == "bar_shape" and value in chartmodel.VOLUME_SHAPES:
        return bytes([chartmodel.VOLUME_SHAPES.index(value)])
    if encoding in ("tick_weight", "tick_style"):
        bit, enabled = originaxisstyle.TICK_FACE[encoding.removeprefix("tick_")]
        if value not in ("normal", enabled):
            raise OriginFormatError("Unsupported native tick font face")
        return bytes([original[0] | bit if value == enabled else original[0] & ~bit])
    if encoding == "font_family":
        for code, name in origintext.FONT_FAMILIES.items():
            if value == name:
                return code
        raise OriginFormatError("Unknown native tick or legend font identifier")
    if encoding in ("opacity", "bar_opacity") and type(value) in (float, int) and 0 <= value <= 1:
        steps = origingroupstyle.OPACITY_STEPS
        return bytes([steps - chartmodel.opacity_level(value, steps)])
    if encoding in ("limits", "descending_limits") and isinstance(value, list) and len(value) == 2:
        if (
            all(type(v) in (int, float) and math.isfinite(v) for v in value)
            and value[0] != value[1]
        ):
            endpoints = sorted(value, reverse=True) if encoding == "descending_limits" else value
            return struct.pack("<dd", *endpoints)
    if encoding in ("grid_visible", "axis_edge_visible") and type(value) is bool:
        return bytes([(original[0] or 64) if value else 0])
    if encoding == "subdivisions_visible" and type(value) is bool:
        return bytes([(original[0] or 1) if value else 0])
    if encoding in ("rim_directions", "edge_tick_direction"):
        return bytes([originmarks.with_direction(original[0], value)])
    if encoding == "frame_visible" and type(value) is bool:
        return bytes([original[0] | 8 if value else original[0] & ~8])
    if (
        encoding in ("grid_visible_bit", "mirror_axis", "column_tops_visible", "plot_visible")
        and type(value) is bool
    ):
        return bytes([original[0] | 64 if value else original[0] & ~64])
    if encoding == "hatchcolor":
        return opju.AUTO_COLOR if value == "edge" else _encode("color", value, original)
    if encoding == "hatch":
        for code, pattern in origingroupstyle.COLUMN_HATCHES.items():
            if value == pattern:
                return bytes([code])
        raise OriginFormatError("Unsupported native column hatch pattern")
    if encoding == "object_visible" and type(value) is bool:
        return bytes([original[0] & ~16 if value else original[0] | 16])
    if encoding == "floating_connections_visible" and type(value) is bool:
        return bytes([original[0] | 2 if value else original[0] & ~2])
    if (
        encoding == "label_size"
        and type(value) in (int, float)
        and 0 < value <= 512
        and int(value) == value
    ):
        return struct.pack("<H", int(value))
    if encoding == "label_backing" and type(value) is bool:
        return bytes([original[0] | 32 if value else original[0] & ~32])
    if encoding == "label_weight" and value in ("normal", "bold"):
        return bytes([original[0] | 8 if value == "bold" else original[0] & ~8])
    if encoding == "label_visible" and type(value) is bool:
        return bytes([original[0] | 16 if value else original[0] & ~16])
    if encoding == "tick_labels" and type(value) is bool:
        return bytes([original[0] | 64 if value else original[0] & ~64])
    if encoding == "log_minor_visible" and type(value) is bool:
        return bytes([(original[0] or chartmodel.DEFAULT_LOG_MINOR_COUNT) if value else 0])
    if encoding == "step" and type(value) in (int, float) and math.isfinite(value) and value > 0:
        return struct.pack("<d", value)
    if encoding == "angle" and type(value) in (float, int) and -360 <= value <= 360:
        return struct.pack("<h", round(10 * value))
    if (
        encoding in _POINT_UNITS
        and type(value) in (float, int)
        and 0 <= value <= 65535 / _POINT_UNITS[encoding]
    ):
        return struct.pack("<H", round(_POINT_UNITS[encoding] * value))
    if encoding == "optional_color":
        if value == "none":
            return bytes.fromhex("fcffffff")
        encoding = "color"
    if encoding == "color":
        return opju.color_bytes(value, original)
    if encoding == "linestyle" and value in opju.LINESTYLES:
        # Re-selecting the original style must restore its exact native dash pattern.
        if (
            original
            and original[0] < len(opju.LINE_PENS)
            and opju.LINE_PENS[original[0]].style == value
        ):
            return original[:1]
        return bytes([opju.LINESTYLES.index(value)])
    # 按旧几何重放的可编辑图里 "*" 画的是八线星号，新选时写回同一个形状
    star = b"\x12"
    if encoding.startswith("ray_"):
        encoding, star = encoding.removeprefix("ray_"), b"\x08"
    if encoding in ("marker", "box_marker", "scatter_marker"):
        from .originquartiles import OUTLIER_MARKERS

        markers = {
            "box_marker": OUTLIER_MARKERS,
            "marker": opju.MARKERS,
            "scatter_marker": opju.SCATTER_MARKERS,
        }[encoding]
        if value == "*" and original:
            # An unchanged asterisk keeps its shape; a newly picked star is filled.
            return original[:1] if markers.get(original[0]) == "*" else star
        for code, symbol in markers.items():
            if value == symbol:
                return bytes([code])
    raise OriginFormatError(f"Unsupported native value for {encoding}")


def _group_style_edit(raw, slots):
    """Update the referenced increment list while retaining the other groups and defaults."""
    if not slots:
        return None
    frame, start, frame_end = opju.project_style_frame(raw, streaming=True)
    if any(slot.frame != (frame, start, frame_end) for slot in slots):
        raise OriginFormatError("Conflicting project style frames")
    promotions = {slot.activate for slot in slots if slot.activate}
    if promotions:
        _, decoded = origingroupstyle._settings(raw)
        body = bytearray(decoded)
        # All offsets refer to the original frame. Materialize each newly
        # enabled palette and selected-ID list before moving any following block.
        palettes = {}
        selections = {}
        replacements = {}
        for field in promotions:
            length = struct.unpack_from("<I", decoded, field.palette - 4)[0]
            palette = bytearray(decoded[field.palette : field.palette + length])
            palette[: len(field.initial)] = field.initial
            palettes[field] = palette
            struct.pack_into("<I", body, field.increments + 4 * field.index, 1)
            selections.setdefault(
                (field.selected, field.style_size, field.section_size), []
            ).append(field.index)
        for slot, value in slots.items():
            if slot.activate:
                position = slot.offset - slot.activate.palette
                palettes[slot.activate][position : position + 4] = value
            else:
                body[slot.offset : slot.offset + 4] = value

        def replace_list(length_at, style_size, section_size, payload):
            length = struct.unpack_from("<I", decoded, length_at)[0]
            start = length_at + 4
            replacements[start, start + length] = payload
            for offset in (section_size, style_size, length_at):
                size = struct.unpack_from("<I", body, offset)[0]
                struct.pack_into("<I", body, offset, size + len(payload) - length)

        for field, palette in palettes.items():
            replace_list(field.palette - 4, field.style_size, field.section_size, palette)
        for (selected, style_size, section_size), indices in selections.items():
            length = struct.unpack_from("<I", decoded, selected)[0]
            first = selected + 4
            active = [
                index for (index,) in struct.iter_unpack("<I", decoded[first : first + length])
            ]
            for index in sorted(indices):
                position = next(
                    (i for i, existing in enumerate(active) if existing > index), len(active)
                )
                active.insert(position, index)
            replace_list(
                selected, style_size, section_size, b"".join(struct.pack("<I", i) for i in active)
            )
        for (first, end), payload in sorted(replacements.items(), reverse=True):
            body[first:end] = payload
        packet = _literal_runs(body)
    else:
        packet = bytearray(memoryview(raw)[start:frame_end])
        for slot, value in slots.items():
            _replace_sparse(packet, slot.offset, value, allow_resize=True)
    return frame, frame_end, _varbytes(len(packet)) + packet


def _minor_interval(edits, gid, major_intervals):
    """Closest representable spacing, measured in axis units, not in counts."""
    # Count marks between the majors actually drawn. Keep the authored
    # increment in its own record even when a wide view uses fewer ticks.
    major = (major_intervals or {}).get(gid, edits.get((gid, "major_step")))
    minor = edits.get((gid, "minor_step"))
    if not all(type(x) in (int, float) and math.isfinite(x) and x > 0 for x in (major, minor)):
        raise OriginFormatError("Native minor ticks require a positive explicit interval")
    count = chartmodel.subdivision_count(major, minor)
    nearest = chartmodel.subdivision_step(major, count)
    if not nearest:
        raise OriginFormatError("Native subdivision interval is too small")
    return count, None if math.isclose(nearest, minor, rel_tol=1e-12) else nearest


def _explicit_minor_step(edits, gid, encoding):
    # Independent scales retain a subdivision count until the user sets a step.
    default = "step" if encoding == "opposite_subdivisions" else None
    return edits.get((gid, "minor_mode"), default) == "step" and (gid, "minor_step") in edits


def subdivision_preview(fields, baseline, requested, major_intervals=None):
    """Offer the common tick editor an explicit choice before any native record changes."""
    original = {(e["gid"], e["prop"]): e["value"] for e in baseline}
    edits = {**original, **requested}
    patches = []
    for (gid, prop), (_, _, encoding) in fields.items():
        if (
            prop != "minor_step"
            or encoding not in ("depth_interval", "subdivisions", "opposite_subdivisions")
            or not edits.get((gid, "minor_visible"))
            or not _explicit_minor_step(edits, gid, encoding)
            or edits.get((gid, "major_mode")) != "step"
            or not any(
                original.get((gid, key)) != edits.get((gid, key))
                for key in ("major_step", "minor_step", "minor_mode", "minor_visible")
            )
        ):
            continue
        _, nearest = _minor_interval(edits, gid, major_intervals)
        if nearest is not None:
            patches.append(make_patch(gid, "minor_step", nearest))
    return patches


def _subdivisions(edits, gid, major_intervals=None):
    """Origin stores a count between majors. The canvas stores their independent steps."""
    if not edits.get((gid, "minor_visible")):
        return bytes(1)
    count, preview = _minor_interval(edits, gid, major_intervals)
    if preview is not None:
        raise OriginFormatError("The minor interval must evenly divide the native major interval")
    return bytes([count])


def _rewrite_end_label(raw, expression, value):
    if not isinstance(value, str) or any(c in value for c in "\r\n\0%$\\"):
        raise OriginFormatError("Unsupported native DataPlot label expression")
    new = value.encode("utf-8")
    if len(new) >= 8192:
        raise OriginFormatError("DataPlot label exceeds the native text budget")
    start, end = expression.span
    size, begin = varint(raw, start)
    if begin + size != end:
        raise OriginFormatError("Invalid native DataPlot label extent")
    body = sparse(raw[begin:end], 0, expression.expanded_size)
    old_size = len(expression.text.encode("utf-8"))
    delta = len(new) - old_size
    body[expression.start : expression.start + old_size] = new
    for pos in expression.length_fields:
        struct.pack_into("<I", body, pos, struct.unpack_from("<I", body, pos)[0] + delta)
    encoded = _literal_runs(body)
    return _varbytes(len(encoded)) + encoded


def _rewrite_palette(raw, table, facts, props=frozenset({"cmap"})):
    """Assemble linked range and palette changes in the original settings frame."""
    if not isinstance(facts, dict):
        raise OriginFormatError("Missing rendered matrix colour scale")
    start, end = table.span
    size, begin = varint(raw, start)
    packet = raw[begin:end]
    if len(packet) != size:
        raise OriginFormatError("Matrix settings extent changed")
    # The importer has already checked that the extension is a complete,
    # bounded sparse frame and resolved these offsets on this original object.
    body = sparse(packet, 0, table.expanded_size)
    if props.intersection(("vmin", "vmax")):
        table.set_levels(body, facts.get("levels"))
    if "scale_ticks" in props:
        levels, ticks = facts["levels"], facts["ticks"]
        selected = set(ticks)
        indices = {i for i, v in enumerate(levels) if v in selected}
        if [levels[i] for i in sorted(indices)] != ticks:
            raise OriginFormatError("Native scale ticks must be increasing interval boundaries")
        table.set_ticks(body, indices)
    if "cmap" in props:
        _set_palette_fills(body, table, facts)
    encoded = _literal_runs(body)
    return _varbytes(len(encoded)) + encoded


def _set_palette_fills(body, table, facts):
    name, colors = facts.get("name"), facts.get("colors")
    if (
        not isinstance(name, str)
        or not re.fullmatch(r"[a-zA-Z0-9_-]{1,120}", name)
        or not table.name_span
        or not isinstance(colors, list)
        or len(colors) != table.count
    ):
        raise OriginFormatError("Unresolved native matrix palette")
    fills = [facts.get("under"), *colors, facts.get("over")]
    if "missing_color" in facts:
        fills.insert(0, facts["missing_color"])
    for i, color in enumerate(fills, table.count + 1 - len(fills)):
        if color == "none" and i in (-2, -1, table.count):
            encoded = originmatrix.EMPTY_FILL
        else:
            if not isinstance(color, str) or not re.fullmatch(r"#[a-fA-F0-9]{6}", color):
                raise OriginFormatError("Unsupported native matrix fill alpha")
            encoded = bytes.fromhex(color[1:]) + b"\x01"
        off = table.first + i * 64
        body[off : off + 4] = encoded
    lo, hi = table.name_span
    filename = (name + ".pal").encode("ascii")
    delta = len(filename) - (hi - lo)
    if delta:
        if not table.length_fields:
            raise OriginFormatError("Unsupported matrix palette container")
        for pos in table.length_fields:
            length = struct.unpack_from("<I", body, pos)[0]
            struct.pack_into("<I", body, pos, length + delta)
    body[lo:hi] = filename


_GRID_FIELDS = {
    "grid_x": (38, "grid_visible"),
    "grid_y": (38, "grid_visible"),
    "grid_color": (362, "color"),
    "grid_linewidth": (21, "points"),
    "grid_linestyle": (18, "linestyle"),
}


def _strip_font(strip, edits):
    labels = set(strip[1:])
    return next(
        (
            patch
            for patch in reversed(edits)
            if patch["prop"] == "fontsize" and patch["gid"] in labels
        ),
        None,
    )


def panel_font_preview(facts, edits):
    """A grouped scale has a single whole-point font even at non-unit canvas magnification."""
    out = []
    axes = facts["axes"].values() if "axes" in facts else (facts,)
    for axis in axes:
        strip = axis.get("panel_strip_gids")
        if not strip:
            continue
        if patch := _strip_font(strip, edits):
            value = patch["value"]
            nearest = max(1, min(256, round(value)))
            if nearest != value:
                out.append(make_patch(patch["gid"], "fontsize", nearest))
    return out


def _legend_margin(box, values, gid):
    """The painted margin of a row box in em, in the frame state of ``values``."""
    if not box.framed_em:
        return box.margin_em
    return box.framed_em if values.get((gid, "frameon")) else 0.0


#: A box lower than this per line was saved with SimSun metrics; Arial's is higher.
_SIMSUN_PER_LINE_EM = 1.06


def _place_notes(raw, requested, canonical, fields, scaffold, styles, edit_record, native_frames):
    """Anchor, and where its size changes the rectangle, of every edited note.

    The preview keeps a note's last baseline where it is, so the box and its
    margins move around it.  A note nothing here changes keeps its bytes.
    """
    for (owner, prop), field in fields.items():
        if prop != "pos_frac" or field[2] != "note_anchor" or len(field[1]) < 6 or not field[1][5]:
            continue
        gid = scaffold.get("roles", {}).get(owner, {}).get("primary_gid", owner)
        span, (page_w, page_h, (left, top, width, height), _, line_box, note), _ = field
        unit, face = line_box[3:]

        def now(name, fallback=None):
            return requested.get((gid, name), canonical.get((gid, name), fallback))

        size = canonical.get((gid, "fontsize"))
        scale = now("fontsize", size) / size if size else 1
        text = now("text") if now("text") != canonical.get((gid, "text")) else note["source"]
        rows = text.count("\n") + 1 if text != note["source"] else note["rows"]
        rect = round(note["height"] / unit)
        units, drop = rect, note["drop"]
        if rows != note["rows"]:
            one_line = note["height"] / note["rows"] * scale
            if note["height"] / note["rows"] < _SIMSUN_PER_LINE_EM * note["em"]:
                # Origin redraws the lines in Arial: give them the box whose
                # reading is Arial's baselines, not the SimSun line height.
                one_line = origintextbox.arial_line_height(rows, face) * note["em"] * scale
            units = max(1, round(origintext.plain_box(rows, one_line, face)[1] / unit))
            drop = origintext.plain_box(rows, units * unit / rows, face)[0]
        elif rows == 1 and scale != 1:
            units = max(1, round(note["height"] * scale / unit))
        payload = note["payload"]
        before = originchart._title_style(raw, payload)
        after = bytearray(before)
        for at, value in styles.get(payload, {}).items():
            after[at : at + len(value)] = value
        old = origintextbox.note_offsets(
            before,
            em=note["em"],
            height=note["height"],
            rows=note["rows"],
            drop=note["drop"],
            text=note["source"],
            rotated=bool(note["rotation"]),
        )
        mx, my, drop = origintextbox.note_offsets(
            bytes(after),
            em=note["em"] * scale,
            height=note["height"] if units == rect else units * unit,
            rows=rows,
            drop=drop,
            text=text,
            rotated=bool(now("rotation", note["rotation"])),
        )
        point = requested.get((gid, "pos_frac"))
        moved = point is not None and point != canonical.get((gid, "pos_frac"))
        resized = units != rect or rows != note["rows"]
        if not moved and not resized and all(map(math.isclose, old, (mx, my, drop))):
            continue
        x, y = point if moved else (note["at"][0] / page_w, note["at"][1] / page_h)
        anchor = (x * page_w - mx - left) / width, (y * page_h - drop - my - top) / height
        if not all(map(math.isfinite, anchor)):
            raise OriginFormatError("Invalid Origin object anchor")
        record, resize = edit_record(span), span in native_frames
        if resized:
            box_top = round((y * page_h - drop) / unit)
            _replace_sparse(record, 5, struct.pack("<h", box_top), allow_resize=resize)
            _replace_sparse(record, 9, struct.pack("<h", box_top + units), allow_resize=resize)
        _replace_sparse(record, 19, struct.pack("<2d", *anchor), allow_resize=resize)


def _field(gid, prop, fields, scaffold):
    if gid == scaffold.get("facts", {}).get("identity_line_gid"):
        return fields.get(("axes:axis", "identity_" + prop))
    for index, guide_gid in enumerate(scaffold.get("facts", {}).get("power_guide_gids", ())):
        if gid == guide_gid:
            return fields.get(("axes:axis", f"power_{index}_{prop}"))
    for index, span_gid in enumerate(scaffold.get("facts", {}).get("x_span_gids", ())):
        if gid == span_gid:
            return fields.get(("axes:axis", f"x_span_{index}_{prop}"))
    if gid in scaffold.get("facts", {}).get("mean_marker_gids", ()):
        return fields.get(("axes:axis", "sample_" + prop))
    for name, line_gid in scaffold.get("facts", {}).get("bound_guide_gids", {}).items():
        if gid == line_gid:
            return fields.get(("axes:axis", "bound_" + name + "_" + prop))
    for dim, line_gid in scaffold.get("facts", {}).get("mean_line_gids", {}).items():
        if line_gid == gid:
            return fields.get(("axes:axis", "mean_" + dim + "_" + prop))
    if prop == "visible" and gid == scaffold.get("facts", {}).get("linked_frame_gid"):
        return fields.get(("axes:axis", "frame_visible"))
    if (gid, prop) in fields:
        return fields[gid, prop]
    owner = scaffold.get("gid_roles", {}).get(gid)
    if owner:
        field = fields.get((owner, prop))
        if field is None and prop in ("vmin", "vmax"):
            # The interval table belongs to the same semantic scale as its
            # palette. Indexed category lists have no numeric limits.
            palette = fields.get((owner, "cmap"))
            if palette and palette[2] in ("palette", "ring_palettes"):
                field = palette
        if scaffold["roles"][owner]["primary_gid"] == gid or (
            field and field[2] in ("signed_bar_fill", "bridge_bar_fill", "category_bar_fill")
        ):
            return field
    return None


def _opaque_text_pen(gid, fields, scaffold):
    if not re.fullmatch(r"(?:axes_\d+\.[xy]label|fig\.texts_\d+)", gid):
        return False
    color = _field(gid, "color", fields, scaffold)
    size = _field(gid, "fontsize", fields, scaffold)
    return (
        color is not None
        and color[2] == "text_color"
        and size is not None
        and size[2] == "text_format"
        and _field(gid, "alpha", fields, scaffold) is None
    )


def opaque_text_preview(fields, scaffold, requested, manifest):
    """Offer an explicit white-matte conversion for native solid glyph colours.

    Origin's frame transparency controls the box behind this text. The real
    alpha stays in the project until the user chooses the suggested colours.
    """
    gids = {
        gid
        for (gid, prop), value in requested.items()
        if prop == "alpha"
        and type(value) in (float, int)
        and 0 <= value < 1
        and _opaque_text_pen(gid, fields, scaffold)
    }
    if not gids:
        return []
    patches = []
    for el in manifest["elements"]:
        gid = el["gid"]
        if gid not in gids:
            continue
        props = {f["prop"]: f.get("value") for f in el["editable"]}
        ink, alpha = props.get("color"), props.get("alpha")
        if (
            not isinstance(ink, str)
            or not re.fullmatch(r"#[A-Fa-f0-9]{6}", ink)
            or type(alpha) not in (float, int)
            or not 0 <= alpha < 1
        ):
            return []
        channels = bytes.fromhex(ink[1:])
        solid = bytes(math.floor(255 - (255 - c) * alpha + 0.5) for c in channels)
        patches.extend(
            (
                make_patch(gid, "color", "#" + solid.hex()),
                make_patch(gid, "alpha", 1),
            )
        )
        gids.remove(gid)
    return [] if gids else patches


def _sector_label_record(name, style, template, scale, radial, bounds=None, *, centered=False):
    """Create a worksheet-linked, unframed-text caption in a 2-D native sector layer."""
    if style.keys() - {"text", "fontsize", "color", "visible", "weight", "style", "fontfamily"}:
        raise OriginFormatError("Unsupported native sector label property")
    header = bytearray(159)
    if bounds is not None:
        header[3:11] = bounds
    header[40:42] = (
        _encode("object_visible", style.get("visible", True), bytes([226 if radial else 34]))
        + b"\x01"
    )
    header[68] = 16
    name = name.encode()
    header[70 : 70 + len(name)] = name
    # Origin assigns the object ID. The row name and association flags attach
    # the caption to its sector when the worksheet is regrouped.
    header[113:115] = originpie.CAPTION_ATTACHMENT
    ink = opju.AUTO_COLOR
    header[107:111] = _encode("color", style["color"], ink) if "color" in style else ink
    fmt = bytearray(111)
    if "fontsize" in style:
        struct.pack_into("<H", fmt, 4, _scaled_sector_size(style["fontsize"], scale))
    # Native plain-text style with the default unboxed pen and background.
    frame = originpie.CENTERED_CAPTION_FRAME if centered else originpie.PLAIN_CAPTION_FRAME
    for offset, value in frame:
        fmt[offset : offset + len(value)] = value
    fmt[86:94] = b"|\0|\0|\0|\0"
    text = template.encode()
    if "text" in style:
        left, right = origintext.parse(template).span
        text = text[:left] + _sector_text(style["text"]) + text[right:]
    face = {key: style[key] for key in ("weight", "style", "fontfamily") if key in style}
    text, _ = origintext.edited(text, 1, face)
    origintext.parse(text.decode())
    header, fmt = _literal_runs(header), _literal_runs(fmt)
    return (
        b"\x80"
        + _varbytes(len(header))
        + header
        + b"\0\x80"
        + _varbytes(len(fmt))
        + fmt
        + _varbytes(len(text) + 1)
        + text
        + b"\0\n\0\0\0"
    )


_SECTOR_LABEL = re.compile(r"axes_0\.(?:sector|ring_([1-9][0-9]?))_label_([0-9]{1,7})")


def _new_sector_labels(raw, edits, fields, columns, new_ring_labels):
    """Materialize per-row label objects only when an edit needs a native owner."""
    pending, existing = {}, []
    for depth, row in new_ring_labels or ():
        pending.setdefault(depth, {})[row] = {}
    for edit in edits:
        gid = edit["gid"]
        match = _SECTOR_LABEL.fullmatch(gid)
        if match and match[1] and edit["prop"] == "visible":
            policy = fields.get((f"ring:{match[1]}", "label_anchor"))
            if policy and policy[2] == "automatic_ring_label_anchor":
                raise OriginFormatError(
                    "Native radial label visibility follows the minimum percentage of total weight"
                )
        if not match or (gid, "text") in fields:
            existing.append(edit)
        else:
            depth, row = int(match[1] or 0), int(match[2])
            pending.setdefault(depth, {}).setdefault(row, {})[edit["prop"]] = edit["value"]
    if not pending:
        return edits, None
    result = bytearray()
    for depth, styles in pending.items():
        owner = f"ring:{depth}" if depth else "series:pie"
        anchor = fields.get((owner, "label_anchor"))
        if not anchor:
            raise OriginFormatError("Unresolved native sector label attachment")
        header, definition, encoding = anchor
        keys, prefix, template, scale = definition
        first_rows = {}
        for i, path in enumerate(zip(*(columns[key] for key in keys), strict=True)):
            first_rows.setdefault(path, i)
        if styles.keys() - set(first_rows.values()):
            raise OriginFormatError("The edited sector label has no plotted worksheet row")
        for row, style in styles.items():
            result.extend(
                _sector_label_record(
                    f"{prefix}{row + 1}",
                    style,
                    template,
                    scale,
                    bool(depth),
                    (new_ring_labels or {}).get((depth, row)),
                    centered=encoding == "centered_sector_label_anchor",
                )
            )
    frame = record_frame(raw, header[0])
    if not frame or frame[1] != header[1]:
        raise OriginFormatError("Unframed native sector label")
    return existing, (frame, header[0], result)


def _refuse_formula(value):
    """Cells and tick strings hold characters only, so ``$…$`` would be printed as typed."""
    if origintext.is_math(str(value)):
        raise OriginFormatError("Formulas cannot be stored in this Origin label")


def _keep_codes(value, native, displayed):
    """Words added around an untouched automatic wording keep the codes producing it."""
    if not isinstance(value, str) or "%(" not in native or "\\" in native or not displayed:
        return value
    if value.startswith(displayed) and not value[len(displayed) :][:1].isalnum():
        return native + value[len(displayed) :]
    if value.endswith(displayed) and not value[: -len(displayed)][-1:].isalnum():
        return value[: -len(displayed)] + native
    return value


def _sector_text(value):
    if not origintext.literal_label(value):
        raise OriginFormatError("Unsupported literal sector caption")
    return value.replace("\n", "\r\n").encode()


def _sector_sizes(value, scale):
    if type(value) not in (int, float) or not 0 < value <= 1000:
        raise OriginFormatError("Invalid sector label size")
    nominal = value / scale
    if not math.isfinite(nominal) or nominal > 1000:
        raise OriginFormatError("Invalid nominal sector label size")
    size = _sector_fontsize(max(1, math.floor(nominal + 0.5)))
    displayed = origintext.page_points(size, scale)
    if displayed > 1000:
        raise OriginFormatError("Invalid scaled sector label size")
    return displayed, size


def scaled_text_size_preview(value, scale):
    """The nearest size the file stores for a text it scales, or None if ``value`` is one."""
    displayed, _ = _sector_sizes(value, scale)
    return displayed if not math.isclose(displayed, value, abs_tol=1e-9, rel_tol=0) else None


def sector_size_preview(fields, gid, value):
    """Existing labels and labels created for new rows share the layer scale."""
    match = _SECTOR_LABEL.fullmatch(gid)
    if not match:
        return None
    field = fields.get((gid, "fontsize"))
    if field is not None:
        if field[2] != "sector_fontsize":
            return None
        scale = field[1]
    else:
        owner = f"ring:{match[1]}" if match[1] else "series:pie"
        anchor = fields.get((owner, "label_anchor"))
        if not anchor:
            return None
        scale = anchor[1][-1]
    displayed, _ = _sector_sizes(value, scale)
    return displayed if not math.isclose(displayed, value, abs_tol=1e-9, rel_tol=0) else None


def _scaled_sector_size(value, scale):
    displayed, size = _sector_sizes(value, scale)
    if not math.isclose(displayed, value, abs_tol=1e-9, rel_tol=0):
        raise OriginFormatError("Unrepresentable native sector label font size")
    return size


def _sector_fontsize(value):
    if type(value) not in (int, float) or not 0 < value <= 1000 or int(value) != value:
        raise OriginFormatError("Native sector label font size requires whole points")
    return int(value)


def viewport_bounds(page_size, value):
    """Resolve the shared viewport onto the native page's device grid.

    ``page_size`` may add the layer's height ratio, then the fractions of its own
    width and height by which a waterfall displays the plot right of and above the
    stored frame.
    """
    page_width, page_height, *extra = page_size
    left, bottom, width, height = value
    if extra:
        ratio, *shift = extra
        if shift:
            left, bottom = left - shift[0] * width, bottom - shift[1] * height
        height *= ratio
    edges = (
        left * page_width,
        (1 - bottom - height) * page_height,
        (left + width) * page_width,
        (1 - bottom) * page_height,
    )
    if not all(map(math.isfinite, edges)):
        raise OriginFormatError("Viewport exceeds native device coordinates")
    bounds = tuple(map(round, edges))
    if (
        min(bounds) < -(1 << 31)
        or max(bounds) >= (1 << 31)
        or bounds[0] >= bounds[2]
        or bounds[1] >= bounds[3]
    ):
        raise OriginFormatError("Viewport exceeds native device coordinates")
    return bounds


def _stored_points(field, value):
    """``value`` as a fine point field reads it back, through the writer's own encoding.

    Whole-point sizes are left alone: half a point is a visible change to confirm.
    """
    _, offset, encoding = field
    encoding = encoding.removeprefix("shared_")
    scale = 1
    if encoding == "scaled_points":
        _, scale, encoding = offset
    if encoding not in ("points", "tenth_points"):
        return value
    stored = int.from_bytes(_encode(encoding, value / scale, None), "little")
    return stored / _POINT_UNITS[encoding] * scale


def snapped_to_native(fields, gid_roles, replayed, overrides):
    """``overrides`` moved onto the project's integer grids, or None if nothing moves.

    A plot area takes the reopened position only while every edge stays within one
    page unit of the request; the reader derives some frames from the layer box.
    """
    out, moved = [], False
    for patch in overrides:
        gid = patch["gid"]
        field = fields.get((gid, patch["prop"])) or fields.get((gid_roles.get(gid), patch["prop"]))
        value = patch["value"]
        # A layer with its own height ratio (ternary) keeps the confirmation.
        # A waterfall adds its display shift to the page (five items); it rounds
        # on the same grid as an ordinary layer.
        if field and field[2] == "viewport" and len(field[1]) in (2, 5) and gid in replayed:
            page_width, page_height = field[1][:2]

            def edges(box):
                left, bottom, width, tall = box
                return (
                    left * page_width,
                    bottom * page_height,
                    (left + width) * page_width,
                    (bottom + tall) * page_height,
                )

            if all(abs(a - b) <= 1 for a, b in zip(edges(value), edges(replayed[gid]))):
                value = replayed[gid]
        elif field and type(value) in (int, float):
            value = _stored_points(field, value)
        if value != patch["value"]:
            moved = True
            patch = {"gid": gid, "prop": patch["prop"], "value": value}
        out.append(patch)
    return out if moved else None


def _write_viewport(packet, page_size, value, *, resize):
    """Store both words of each edge in native page units."""
    bounds = viewport_bounds(page_size, value)
    header = sparse(packet, 0, opju.LAYER_BOUNDS_HIGH + 8, minimum=121)
    previous = opju.layer_bounds(header)
    if bounds == previous:
        return None
    words = [(opju.LAYER_BOUNDS_LOW, struct.pack("<4H", *(v & 0xFFFF for v in bounds)))]
    if len(header) >= opju.LAYER_BOUNDS_HIGH + 8:
        words.append((opju.LAYER_BOUNDS_HIGH, struct.pack("<4h", *(v >> 16 for v in bounds))))
    elif min(bounds) < 0 or max(bounds) > 65535:
        raise OriginFormatError("Viewport exceeds the legacy layer coordinates")
    for address, data in words:
        _replace_sparse(packet, address, data, allow_resize=resize, prefix_size=3)
    return previous, bounds


def _editable_record(raw, changes, span):
    """Copy a sparse body only on the first write, then compose all its field edits."""
    record = changes.get(span)
    if not isinstance(record, bytearray):
        if record is None:
            record = memoryview(raw)[slice(*span)]
        record = changes[span] = bytearray(record)
    return record


def _framed_packet(raw, changes, span, message):
    frame = memoryview(changes[span]) if span in changes else memoryview(raw)[slice(*span)]
    size, start = varint(frame, 0)
    if len(frame) - start != size:
        raise OriginFormatError(message)
    return bytearray(frame[start:])


def _write_scale_position(raw, changes, span, placement, value, viewport, styles, pens):
    """Keep the cached rectangle, live attachment and font-relative thickness together."""
    header = _editable_record(raw, changes, span)
    cache = struct.unpack_from("<4h", sparse(header, 0, 11), 3)
    if value is None:
        left, top, right, bottom = cache
        annotation = left, top, right - left, bottom - top
        percent = None
    else:
        size = placement.fontsize
        if updated := styles.get(placement.settings, {}).get(80):
            size = origintext.page_points(updated[1], placement.factor)
        pen = pens.get(placement.settings, (None, {}))[1]
        annotation, percent = placement.annotation(
            viewport_bounds(placement.page_size, value), cache, size, pen
        )
    bounds, corner, lengths = placement.attachment_values(annotation, viewport)
    if percent is not None:
        styles.setdefault(placement.settings, {})[32] = "strip_percent", percent
    _replace_sparse(header, 3, struct.pack("<4h", *bounds), allow_resize=True, prefix_size=3)
    _replace_sparse(header, 19, struct.pack("<dd", *corner), allow_resize=True, prefix_size=3)
    start, end = placement.attachment
    frame = record_frame(raw, start)
    if frame is None or frame[1] != end:
        raise OriginFormatError("Unresolved colour scale attachment frame")
    packet = bytearray(raw[start:end])
    # The identified attachment stores both short and full-size words.
    _replace_sparse(packet, 1, struct.pack("<HH", *lengths), allow_resize=True, prefix_size=0)
    _replace_sparse(packet, 22, struct.pack("<II", *lengths), allow_resize=True, prefix_size=0)
    changes[frame] = b"\x80" + _varbytes(len(packet)) + packet


def _retain_page_anchor(record, old, new, *, resize):
    # Free text and legends keep their page positions when the editor moves the
    # axes. Origin stores their anchors as fractions of the layer rectangle.
    fractions = struct.unpack_from("<2d", sparse(record, 0, 35), 19)
    position = [
        (start + fraction * (end - start) - dest) / (limit - dest)
        for fraction, start, end, dest, limit in zip(
            fractions, old[:2], old[2:], new[:2], new[2:], strict=True
        )
    ]
    _replace_sparse(record, 19, struct.pack("<2d", *position), allow_resize=resize)


def _follow_layer(record, old, new, *, resize):
    """Move a cached box with its layer: along x with its centre, along y with the foot."""
    left, top, right, bottom = struct.unpack_from("<4h", sparse(record, 0, 11), 3)
    across = ((left + right) / 2 - old[0]) / (old[2] - old[0])
    dx = round(new[0] + across * (new[2] - new[0]) - (left + right) / 2)
    dy = new[3] - old[3]
    box = left + dx, top + dy, right + dx, bottom + dy
    if not all(-32768 <= edge <= 32767 for edge in box):
        raise OriginFormatError("Object rectangle exceeds its device coordinates")
    _replace_sparse(record, 3, struct.pack("<4h", *box), allow_resize=resize, prefix_size=3)


def _write_span_bounds(raw, changes, style_span, geometry, bounds):
    header_span, page_w, page_h, (x0, y0, x1, y1) = geometry
    if bounds is None or x1 <= x0:
        raise OriginFormatError("Missing native range geometry")
    x, y, width, height = bounds
    left, right = (x * page_w - x0) / (x1 - x0), ((x + width) * page_w - x0) / (x1 - x0)
    # Page-space transforms can round an interval touching an edge by a few ulps.
    if math.isclose(left, 0, abs_tol=1e-12):
        left = 0.0
    if math.isclose(right, 1, rel_tol=0, abs_tol=1e-12):
        right = 1.0
    if not (
        0 <= left < right <= 1
        and math.isclose(y * page_h, y0, abs_tol=1e-6)
        and math.isclose((y + height) * page_h, y1, abs_tol=1e-6)
    ):
        raise OriginFormatError("This Origin range spans the full height of its layer")
    style = _editable_record(raw, changes, style_span)
    header = _editable_record(raw, changes, header_span)
    # Preserve the native direction (the first corner can be the right edge).
    signed = struct.unpack_from("<d", sparse(style, 0, 34), 26)[0]
    start, end = (right, left) if signed < 0 else (left, right)
    for offset, value in ((10, start), (26, end - start)):
        _replace_sparse(style, offset, struct.pack("<d", value), allow_resize=True, prefix_size=0)
    px, far = round(x * page_w), round((x + width) * page_w)
    if not (-32768 <= px <= far <= 32767 and -32768 <= y0 <= y1 <= 32767):
        raise OriginFormatError("Native range rectangle exceeds its device coordinates")
    _replace_sparse(
        header, 3, struct.pack("<4h", px, y0, far, y1), allow_resize=True, prefix_size=3
    )
    _replace_sparse(header, 19, struct.pack("<d", left), allow_resize=True, prefix_size=3)


def cartesian_pen_preview(scales, axes, facts, requested, fields, scaffold):
    """Snap the displayed pen sizes in a single preview, using the writer's units."""
    updates = []
    for (gid, prop), value in requested.items():
        owner, _, role = gid.partition(".")
        if owner not in scales or type(value) not in (int, float):
            continue
        scale = scales[owner]
        arms = 1
        kind = "points"
        if role in ("xticks", "yticks"):
            if prop in ("length", "minor_length"):
                index = int(owner.removeprefix("axes_"))
                if index >= len(axes):
                    direction = requested.get((gid, "direction"))
                else:
                    source = facts if index == 0 else facts["axes"][axes[index]["id"]]
                    level = "major" if prop == "length" else "minor"
                    direction = source["tick_marks"][role[0] + "_" + level]["direction"]
                arms = chartmodel.tick_mark_arms(direction)
                kind = "tenth_points"
            elif prop not in ("width", "minor_width"):
                continue
        elif prop in ("linewidth", "markersize") and re.fullmatch(r"lines_\d+", role):
            field = _field(gid, prop, fields, scaffold)
            if not originaxisstyle.scaled_curve_pen(field, scale):
                continue
        elif role or not (
            prop == "grid_linewidth"
            or re.fullmatch("spine_(left|right|top|bottom)_linewidth", prop)
        ):
            continue
        count = int.from_bytes(_encode(kind, value / arms / scale, None), "little")
        if role in ("xticks", "yticks") and count == originaxisstyle.AUTO and prop != "length":
            raise OriginFormatError("Tick size collides with the automatic pen setting")
        nearest = origintext.page_points(count / _POINT_UNITS[kind], scale) * arms
        if value != nearest:
            updates.append(make_patch(gid, prop, nearest))
    return updates


def _edit_fields(requested, canonical, fields, scaffold, grid_frames, grid_scale):
    unavailable = []
    for (gid, prop), value in requested.items():
        if (gid, prop) in canonical and canonical[gid, prop] == value:
            continue
        if gid == "axes_0" and grid_frames and prop in _GRID_FIELDS:
            offset, encoding = _GRID_FIELDS[prop]
            if encoding == "grid_visible" and (gid, prop) in fields:
                yield gid, prop, value, fields[gid, prop]
                continue
            if encoding == "points":
                offset, encoding = originaxisstyle.point_field(offset, grid_scale, encoding)
            # The common axes style controls change both axes and both tick levels.
            keys = (
                [prop[-1] + "_major"]
                if encoding == "grid_visible"
                else ("x_major", "x_minor", "y_major", "y_minor")
            )
            for key in keys:
                if key not in grid_frames:
                    raise OriginFormatError("Incomplete native grid styles")
                _, start, end = grid_frames[key]
                yield gid, prop, value, ((start, end), offset, encoding)
            continue
        field = _field(gid, prop, fields, scaffold)
        if prop == "major_step" and requested.get((gid, "major_mode")) == "auto":
            mode_field = fields.get((gid, "major_mode"))
            if mode_field and mode_field[2] == "radial_tick_mode":
                continue  # Automatic positions do not use a manual interval.
        if field is None:
            unavailable.append((gid, prop))
            continue
        if field[2] == "paired_tick":
            span, (far, offset, encoding), _ = field
            for target in (span, far):
                yield gid, prop, value, (target, offset, encoding)
        elif field[2] == "tick_number_format":
            span, (logarithmic, others, _), encoding = field
            for target in (span, *others):
                yield gid, prop, value, (target, logarithmic, encoding)
        else:
            yield gid, prop, value, field
    if unavailable:
        gid, prop = unavailable[0]
        raise not_written(f"Native save is not available for {gid}.{prop}", *unavailable)


@dataclasses.dataclass
class ProjectEdits:
    """Native record spans and style slots, all measured on the same immutable project."""

    records: dict = dataclasses.field(default_factory=dict)
    slots: dict = dataclasses.field(default_factory=dict)

    def include(self, other):
        for target, changes in ((self.records, other.records), (self.slots, other.slots)):
            for key, value in changes.items():
                if key in target and target[key] != value:
                    raise SharedRecordConflict(
                        "Pages request different values for the same native record"
                    )
                target[key] = value

    def apply(self, raw):
        return _assemble(raw, self.records, style_edit=_group_style_edit(raw, self.slots))

    def from_sheet(self, original, projected, sheet):
        # The importer exposes the embedded graph just before the directory. Map its
        # changed packet back to the real worksheet, leaving project-wide fields separate.
        directory = opju.preview_directory_header(original)[2]
        shift = len(projected) - len(original)
        records = {span: data for span, data in self.records.items() if span[1] <= directory}
        if any(start < directory < end or end > directory + shift for start, end in self.records):
            raise OriginFormatError("Unresolved embedded graph edit extent")
        if len(records) != len(self.records):
            repacked = sheet.repack(self.apply(projected))
            owners = [g for g in originembedded.sheet_graphs(repacked) if g.name == sheet.name]
            if len(owners) != 1 or sheet.span in records:
                raise OriginFormatError("Ambiguous edited worksheet graph packet")
            records[sheet.span] = repacked[slice(*owners[0].span)]
        slots = {
            dataclasses.replace(slot, frame=tuple(i - shift for i in slot.frame)): value
            for slot, value in self.slots.items()
        }
        return ProjectEdits(records, slots)


def prepare(raw, *args, **options):
    return plan_records(raw, *args, **options).apply(raw)


def plan_records(
    raw,
    fields,
    scaffold,
    baseline,
    edits,
    *,
    layers=None,
    hot_axes=None,
    column_metadata=None,
    worksheet_plan=None,
    isolated_layer_span=None,
    plot_header_changes=None,
    plot_order=None,
    ring_setting_edits=(),
    root_inks=None,
    bare=None,
    **options,
):
    insertions = []
    # ``bare`` collects the objects whose wording goes where no run belongs:
    # worksheet labels and cells, tick-indexed strings and named ticks.
    bare = set() if bare is None else bare
    plan = partial(
        _record_changes, label_insertions=insertions, column_metadata=column_metadata, bare=bare
    )
    if plot_order is not None:
        edits, moved = plot_order.prepare(edits, scaffold, options.get("hot_manifest"))
    if worksheet_plan is not None:
        options["worksheet_changes"] = worksheet_plan.packets
    if isolated_layer_span and options.get("worksheet_changes"):
        # Sheet records belong to the project regardless of where they were
        # serialized relative to the final layer or the preview directory.
        raise LayerScopeError("Saving worksheet changes requires the whole graph page")
    if layers:
        from .originlayers import plan_edits

        changes, slots = plan_edits(
            raw,
            layers,
            scaffold,
            baseline,
            edits,
            plan=plan,
            hot_axes=hot_axes,
            title_offsets=options.get("title_offsets"),
            image_palettes=options.get("image_palettes"),
            grouped_series_gids=options.get("grouped_series_gids"),
            text_data_positions=options.get("text_data_positions"),
            hot_manifest=options.get("hot_manifest"),
            original_manifest=options.get("original_manifest"),
            worksheet_changes=options.get("worksheet_changes"),
            columns=options.get("columns"),
            bare=bare,
        )
    else:
        changes, slots = plan(
            raw, fields, scaffold, baseline, edits, root_inks=root_inks, **options
        )
    for frame, offset, previous, wanted in ring_setting_edits:
        # Ring geometry, label thresholds and palettes can share a single settings record.
        message = "Native sector settings differ from the displayed source"
        packet = _framed_packet(raw, changes, frame, message)
        if sparse(packet, 0, offset + len(previous))[offset:] != previous:
            raise OriginFormatError(message)
        _replace_sparse(packet, offset, wanted, allow_resize=True)
        changes[frame] = _varbytes(len(packet)) + packet
    if worksheet_plan is not None:
        worksheet_plan.apply_plot_ranges(raw, changes)
    for frame, edits in (plot_header_changes or {}).items():
        replace_header_fields(raw, changes, frame, edits)
    if plot_order is not None and moved:
        plot_order.reorder(raw, changes, moved, _rewrite_text)
    # Attach new records after every edit to the original anchor frame has
    # been composed. Its length prefix is part of any whole-frame replacement.
    for frame, header_start, labels in insertions:
        span = frame if frame in changes else (frame[0], header_start)
        changes[span] = labels + (changes[span] if span in changes else raw[slice(*span)])
    changes = {
        (a, b): data
        for (a, b), data in changes.items()
        if len(data) != b - a or not raw.startswith(data, a, b)
    }
    if isolated_layer_span:
        start, stop = isolated_layer_span
        if slots or any(left < start or right > stop for left, right in changes):
            raise LayerScopeError(
                "Saving this edit requires changing shared project data outside the open layer"
            )
    return ProjectEdits(changes, slots)


def _stack_offsets(stack, columns, requested):
    if not stack or columns is None:
        return ()
    spec, traces, spans, xlim, original = stack
    window = requested.get(("axes_0", "xlim"), xlim)
    # The stored heights can be stale or rounded. A style edit or a change
    # in a different layer does not own those bytes.
    if window == xlim and all(
        original[t[dim]] == columns[t[dim]] for t in traces for dim in ("x", "y")
    ):
        return ()
    levels = chartstacks.worksheet_levels(columns, traces, spec, window)
    # Coincident levels would erase the group boundaries needed on reopen.
    if chartstacks.group_starts(levels) != spec["group_starts"]:
        return ()
    return zip(spans, levels, strict=True)


class AxisReverseError(OriginFormatError):
    """Origin cannot invert this axis without also moving the other one."""

    def __init__(self, axis):
        super().__init__("Inverting this axis in Origin would move the other axis")
        self.axis = axis


def _labels_stay_put(elements, dim):
    """Labels tied to rows or cells do not follow an exchanged From and To."""
    gids = [item["gid"] for item in elements]
    if any(g.startswith("axes_0.fill_") for g in gids) and any(
        g.endswith(".colorbar") for g in gids
    ):
        return True
    for item in elements:
        if item["gid"].startswith(f"axes_0.{dim}ticklabels_"):
            for field in item.get("editable", ()):
                if field["prop"] == "text":
                    try:
                        float(field["value"].replace("\u2212", "-"))
                    except ValueError:
                        return True
    return False


def _axis_draws_anything(elements, dim):
    for item in elements:
        gid = item["gid"]
        values = {field["prop"]: field["value"] for field in item.get("editable", ())}
        if gid.startswith(f"axes_0.{dim}ticklabels_"):
            return True
        if gid in (f"axes_0.{dim}label", f"axes_0.{dim}ticks") and values.get("visible"):
            return True
        if gid == "axes_0":
            sides = ("bottom", "top") if dim == "x" else ("left", "right")
            spines = item.get("spines", {})
            if any(spines.get(s, {}).get(k) for s in sides for k in ("visible", "ticks")):
                return True
    return False


def _preview_mirrors(before, after):
    """Whether the preview, like Origin's Reverse, carried a tick row across the plot.

    Exchanged-axis layouts store a shown axis in the other native one, so both
    displayed axes are looked at.
    """

    def sides(elements):
        found = []
        for axis, start in (("x", 1), ("y", 0)):
            prefix = f"axes_0.{axis}ticklabels_"
            centers = [
                item["bbox"][start] + item["bbox"][start + 2] / 2
                for item in elements
                if item["gid"].startswith(prefix) and "bbox" in item
            ]
            found.append(sum(centers) / len(centers) > 0.5 if centers else None)
        return found

    return any(
        None not in pair and pair[0] != pair[1]
        for pair in zip(sides(before), sides(after), strict=True)
    )


def _new_point_record(raw, template, plot, row, gid, colours, name):
    """Copy a point record for another bar, then set only its inks."""
    start, end, following = template
    if following is None:
        raw, (start, end, following) = originbarcolors.PLAIN_SOURCE, originbarcolors.PLAIN_TEMPLATE
    size, at = varint(raw, end + 2)
    packet = bytearray(raw[at : at + size])
    _replace_sparse(packet, 0, struct.pack("<II", plot, row), allow_resize=True)
    plain = opju.AUTO_COLOR
    _replace_sparse(packet, originbarcolors.FILL, plain, allow_resize=True)
    _replace_sparse(packet, originbarcolors.OUTLINE, plain, allow_resize=True)
    offset, inks = originbarcolors.point_colors(
        packet, gid, {(gid, prop): value for prop, value in colours.items()}
    )
    _replace_sparse(packet, offset, inks, allow_resize=True)
    header = raw[start:end]
    fields = bytearray(opju.sparse_packet(memoryview(header), 1024))
    named = originbarcolors.NAME_AT
    if fields[named : named + len(name)] != name:
        fields[named : named + len(name) + 1] = name + b"\0"
        # 对象头的长度前缀只有一个字节，整头重新紧凑编码，取放得下的最短长度。
        header = next(
            (packed for size in range(end - start, 128) if (packed := _pack_exact(fields, size))),
            None,
        )
        if header is None:
            raise OriginFormatError("Native point header outgrew its frame")
    return b"".join(
        (
            b"\x80" + bytes([len(header)]),
            header,
            b"\0\x80",
            _varbytes(len(packet)),
            packet,
            raw[at + size : following - 3],
            # 定长记号的前一半；后面接上原有的长度前缀和模板自己的对象头。
            b"\0",
        )
    )


def _record_changes(
    raw,
    fields,
    scaffold,
    baseline,
    edits,
    *,
    label_insertions,
    bare,
    new_ring_labels=None,
    root_inks=None,
    legend_box=None,
    grid_frames=None,
    grid_scale=1,
    axis_frames=(),
    divisor_records=None,
    tick_mark_frames=None,
    panel_strip_gids=None,
    cartesian=None,
    unshared_tick_styles=(),
    auto_minor_ticks=(),
    hot_tick_marks=None,
    major_intervals=None,
    x_at_y_min=False,
    y_at_x_min=False,
    legacy_frame=None,
    masked_objects=None,
    source_spine_styles=None,
    axis_line_edges=None,
    hot_manifest=None,
    original_manifest=None,
    grouped_series_gids=None,
    image_palettes=None,
    text_data_positions=None,
    decimal_axes=(),
    worksheet_changes=None,
    shared_worksheet_changed=False,
    columns=None,
    column_metadata=None,
    y_stack=None,
    title_offsets=None,
):
    """Resolve concrete destinations from the same worker ownership map that drew the chart."""

    def by_key(items):
        if scaffold.get("facts", {}).get("linked_ruler_pens"):
            items = chartmodel.linked_ruler_edits(items, "axes_0", expand=False)
        if fields.get(("axes_0.xticks", "direction"), (None, None, None))[2] == "rim_directions":
            ratio = fields["axes_0.xticks", "minor_length"][1][1]
            items = chartmodel.linked_arc_edits(items, "axes_0", ratio, expand=False)
        return {(item["gid"], item["prop"]): item["value"] for item in items}

    fields = dict(fields)
    # Worksheet edits can create new groups. Bind the source style to the
    # labels actually drawn now, including those absent from the original page.
    strip = (
        panel_strip_gids
        if panel_strip_gids is not None
        else scaffold.get("facts", {}).get("panel_strip_gids")
    )
    if strip:
        for (owner, prop), control in list(fields.items()):
            if owner == "panel_strip":
                for gid in strip[:1] if prop == "facecolor" else strip[1:]:
                    fields[gid, prop] = control
    edits, new_labels = _new_sector_labels(raw, edits, fields, columns, new_ring_labels)
    if cartesian is not None and hot_tick_marks:
        for dim in ("x", "y"):
            edge = cartesian.edges.get((dim, "near"))
            for index, slot in hot_tick_marks[dim + "_major"].get("named_indices", {}).items():
                if 0 <= slot < len(getattr(edge, "named_ticks", ())):
                    fields[f"axes_0.{dim}ticklabels_{index}", "text"] = (
                        (cartesian.start, cartesian.end),
                        (dim, slot),
                        "named_tick_label",
                    )
    uniform_brushes = {}
    for role, gids in (grouped_series_gids or {}).items():
        color = fields.get((role, "color"))
        brush = fields.get((role, "facecolor"))
        offsets = (
            brush[1].offsets(columns, len(gids)) if brush and brush[2] == "sector_brush" else []
        )
        for ordinal, gid in enumerate(gids):
            if offsets:
                header, inks, _ = brush
                fields[gid, "facecolor"] = inks.frame, offsets[ordinal], "point_color"
                if inks.uniform is not None:
                    uniform_brushes[inks.frame] = header, inks
            if color and color[2] == "member_color":
                span, (slot, cycle, start), _ = color
                fields[gid, "color"] = span, slot + 4 * ((ordinal + start) % cycle), "point_color"
            for prop in ("color", "edgecolor", "linewidth", "linestyle", "markersize", "marker"):
                field = fields.get((role, prop))
                # 边框色与线型只对扇区按整组转发。
                if prop in ("edgecolor", "linestyle") and not (
                    field and field[2].startswith("shared_ring_")
                ):
                    continue
                if field and (field[2].startswith("shared_") or field[2] == "group_color"):
                    fields[gid, prop] = field
    canonical, requested = by_key(baseline), by_key(edits)
    if strip:
        # Native text size is stored once. Apply just the winning alias even
        # when edits alternate between labels and revisit the first one.
        if patch := _strip_font(strip, edits):
            for gid in set(strip[1:]) - {patch["gid"]}:
                requested.pop((gid, "fontsize"), None)
    explicit_axis_inks = {
        key
        for key, (_, _, encoding) in fields.items()
        if encoding == "series_axis_ink"
        and (key in requested or (key[0], "spine_color") in requested)
    }
    explicit_tick_inks = {
        key
        for key in requested
        if fields.get(key, (None, None, None))[2] in ("edge_tick_ink", "tick_label_ink")
    }

    def edge_arms(gid, default):
        if (gid, "direction") in requested and fields.get((gid, "direction"), (None, None, None))[
            2
        ] == "edge_tick_direction":
            return chartmodel.tick_mark_arms(requested[gid, "direction"])
        return default

    # Several series can address the same native spacing controller. Preserve
    # the editor's original order even when one series was edited twice.
    cluster_widths = {}
    shared_values = {}
    palette_values = {}
    component_edits = {}
    object_styles = {}
    depth_intervals = {}
    camera_edits = {}
    ordinate_edits = {}
    camera_titles = {}
    camera_grids = {}
    camera_ticks = {}
    scale_intervals = {}
    scale_pens = {}
    scale_labels = {}
    scale_titles = {}
    point_inks, category_slots = dict(root_inks or {}), {}
    for edit in edits:
        control = _field(edit["gid"], edit["prop"], fields, scaffold)
        if control and control[2] == "box_symbol":
            span, offset, _ = control
            object_styles.setdefault(span, {})[offset] = (edit["prop"], edit["value"])
        if control and control[2] == "point_color":
            span, offset, _ = control
            point_inks.setdefault(span, {})[offset] = edit["value"]
        if control and control[2] == "bridge_bar_fill":
            span, (key, group, totals, first), _ = control
            if (key, group, totals) not in category_slots:
                groups = columns[group] if group else [None] * len(columns[key])
                _, slots = chartbars.bridge_rows(columns[key], groups, totals)
                category_slots[key, group, totals] = slots
            gid = edit["gid"]
            primary = scaffold["roles"][scaffold["gid_roles"][gid]]["primary_gid"]
            for slot in chartbars.palette_targets(
                gid, primary, category_slots[key, group, totals], 3
            ):
                point_inks.setdefault(span, {})[first + 4 * slot] = edit["value"]
        if control and control[2] == "category_bar_fill":
            span, (key, first, count), _ = control
            if (key, count) not in category_slots:
                category_slots[key, count] = chartbars.category_slots(columns[key], count)
            gid = edit["gid"]
            primary = scaffold["roles"][scaffold["gid_roles"][gid]]["primary_gid"]
            for slot in chartbars.palette_targets(gid, primary, category_slots[key, count], count):
                point_inks.setdefault(span, {})[first + 4 * slot] = edit["value"]
        if control and control[2] == "signed_bar_fill":
            from .chartbars import sign_targets

            span, (key, slot), _ = control
            gid = edit["gid"]
            primary = scaffold["roles"][scaffold["gid_roles"][gid]]["primary_gid"]
            for sign in sign_targets(gid, primary, columns[key]):
                point_inks.setdefault(span, {})[slot if sign == "positive" else slot + 4] = edit[
                    "value"
                ]
        if control and control[2] in (
            "group_color",
            "group_marker",
            "ray_group_marker",
            "group_hatch",
        ):
            _, slot = control[1]
            palette_values[slot] = edit["value"]
        if control and control[2].startswith("shared_"):
            shared_values[control] = edit["value"]
        if edit["prop"] == "bar_width" and control and control[2] == "cluster_width":
            cluster_widths[control] = edit["value"]
    source_far, hot_far = set(), set()

    def native_marks(dim, level):
        group = hot_tick_marks[dim + "_" + level]
        if dim in hot_far:
            return dict(group, near=group["far"], far=group["near"])
        return group

    if original_manifest is not None and hot_manifest is not None:
        # Some native fields have multiple editable aliases or live partly in
        # the shared model. Use the rendered value, including resets and old layouts.
        initial_limits = {
            (el["gid"], f["prop"]): f["value"]
            for el in original_manifest["elements"]
            for f in el["editable"]
            if f["prop"] in ("xlim", "ylim") and "value" in f
        }

        def displayed_values(manifest, edits):
            values = {}
            for el in manifest["elements"]:
                for f in el["editable"]:
                    key = (el["gid"], f["prop"])
                    field = _field(*key, fields, scaffold)
                    if (
                        key[1] == "alpha"
                        and requested.get(key) == 1
                        and _opaque_text_pen(key[0], fields, scaffold)
                        and f.get("value") == 1
                    ):
                        # An explicit reset is a no-op only when the original
                        # and the rendered text are both already opaque.
                        values[key] = 1
                        continue
                    if (
                        field
                        and field[2] == "spatial_tick"
                        and key[1] in originspatialtitles.LINKED_PENS
                    ):
                        # The colour shown in the inspector cannot tell us whether
                        # this mark follows its axis. Only a missing override on
                        # a visible, previously detached pen restores the link.
                        if key in canonical and key not in edits:
                            values[key] = None
                        continue
                    if (
                        field
                        and (
                            (key[0] == "axes_0" and key[1].startswith("spine_"))
                            or (
                                # A log scale can replace a nonpositive endpoint.
                                # Persist that settled range without re-rounding
                                # ordinary, already valid native endpoints.
                                field[2] == "limits"
                                and edits.get((key[0], key[1][0] + "scale")) == "log"
                                and key in initial_limits
                                and min(edits.get(key, initial_limits[key])) <= 0
                            )
                            or field[2]
                            in (
                                "edge_tick_width",
                                "edge_tick_ink",
                                "tick_label_ink",
                                "edge_minor_length",
                                "edge_major_length",
                                "edge_tick_direction",
                                "angular_axis_position",
                                "drop_inks",
                                "frame_visible",
                                "text_color",
                                "text_format",
                                "object_visible",
                                "axis_reverse",
                                "numeric_scale",
                                "tick_labels",
                                "tick_white_out",
                                "label_visible",
                                "end_label",
                                "column_caption",
                                "tick_family",
                                "tick_weight",
                                "tick_style",
                                "scale_label",
                                "legend_family",
                                "legend_heading",
                            )
                            or (
                                field[2] == "spatial_tick"
                                and key[1]
                                in (
                                    "length",
                                    "minor_length",
                                    "axline_color",
                                    "axline_width",
                                    "weight",
                                    "rotation",
                                    "format",
                                )
                            )
                            or (field[2] == "paired_tick" and key[1] in originaxisstyle.TICK_FACE)
                            or (
                                field[2] == "spatial_title"
                                and key[1] in ("color", "style", "weight")
                            )
                        )
                        and "value" in f
                    ):
                        value = f["value"]
                        if field[2] == "limits":
                            value = sorted(value)  # Direction has its own native field.
                        if field[2] == "object_visible" and el["role"] == "legend":
                            # An empty legend temporarily disappears with its last
                            # plot. Only a legend edit controls the object's own bit.
                            value = edits.get(key, True)
                        # The inspector reports hundredths of a point. Preserve
                        # finer native units (scaled type and 1/500 pt axis pens)
                        # only when the edit agrees with the measured result.
                        precise = (
                            key[1] == "fontsize"
                            and field[2] == "text_format"
                            and field[1] is not None
                        ) or (
                            field[2] == "spatial_tick" and key[1] in originspatialtitles.PEN_WIDTHS
                        )
                        if (
                            precise
                            and type(edits.get(key)) in (int, float)
                            and round(edits[key], 2) == value
                        ):
                            value = edits[key]
                        values[key] = value
            return values

        before = displayed_values(original_manifest, canonical)
        after = displayed_values(hot_manifest, requested)
        angular = ("axes_0", "angular_axis_position")
        if angular in before and angular not in after:
            # An archived radial-bar panel did not draw this axis. Preserve its
            # native pen until the shared axis-layout preview restores the object.
            for prop in (
                "angular_axis_position",
                "spine_bottom",
                "spine_bottom_color",
                "spine_bottom_linewidth",
            ):
                before.pop(("axes_0", prop), None)
        for dim, other, anchored in (("x", "y", x_at_y_min), ("y", "x", y_at_x_min)):
            inverted = ("axes_0", "invert_" + other)
            if not anchored:
                continue
            if before[inverted]:
                source_far.add(dim)
            if after[inverted]:
                hot_far.add(dim)
            if before[inverted] != after[inverted]:
                # Field addresses belong to the source page. Moving the axis to the
                # opposite physical edge does not transfer its pen to a different record.
                after = {
                    (gid, originmarks.opposite_edge(prop, dim) if gid == "axes_0" else prop): value
                    for (gid, prop), value in after.items()
                }
        # A clipped end label keeps its native visibility switch, just as a
        # hidden tick row retains its font and pen. Only explicit edits apply
        # to these properties when exposed on one side of the view change.
        for gid, prop in before.keys() ^ after.keys():
            visibility = fields.get((gid, "visible"))
            field = fields.get((gid, prop))
            if (field and field[2] in ("scale_label", "label_visible")) or (
                visibility
                and visibility[2] == "tick_labels"
                and (
                    prop in ("fontfamily", "color", "weight", "style")
                    or (field and field[2] in ("edge_tick_ink", "edge_tick_direction"))
                )
            ):
                before.pop((gid, prop), None)
                after.pop((gid, prop), None)
        canonical.update(before)
        requested.update(after)
        # The shared frame control resolves a global pen and any individual
        # side overrides before capture. Origin stores the four resulting pens.
        for attr in ("color", "linewidth"):
            group = "axes_0", "spine_" + attr
            if (
                group in requested
                and group not in fields
                and all(("axes_0", f"spine_{side}_{attr}") in after for side in AXIS_FRAME_SIDES)
            ):
                requested.pop(group)
                canonical.pop(group, None)
        # An older panel can lack subdivision arms or an entire row of
        # projected labels. Keep unmeasurable pens native. Visible rows
        # already have the actual values from the inspector above.
        for key in canonical.keys() - requested.keys():
            field = fields.get(key)
            if field and field[2] == "spatial_tick" and key[1] != "fontsize":
                requested[key] = canonical[key]
        # A split edge may inherit its native spine pen. Compare the actual
        # destination with the displayed value, including for an archived panel.
        for key, (span, control, encoding) in fields.items():
            if encoding == "series_axis_ink":
                # An explicit colour detaches the axis object, even when the
                # chosen colour matches its current series pen or fill.
                if key in after:
                    canonical[key] = None if key in explicit_axis_inks else after[key]
                fields[key] = span, control, "color"
            # Rebind even if the inspector hid this row before the edit.
            # The new owning edge is also the one used by width and length.
            if encoding == "edge_tick_ink" and hot_tick_marks:
                dim, side, level, _ = control
                if key[0] == "axes_0." + dim + "ticks" and dim in (tick_mark_frames or {}):
                    group = native_marks(dim, level)
                    target = "far" if group["far"] else "near"
                    if target != side and not (group["near"] and group["far"]):
                        edge = cartesian.edges.get((dim, target))
                        if isinstance(edge, originaxisstyle.Edge) and (
                            color := edge.tick_color(level)
                        ):
                            control = dim, target, level, color
                            fields[key] = span, control, encoding
            if encoding in ("edge_tick_ink", "tick_label_ink") and key in after:
                if encoding == "edge_tick_ink":
                    dim, side, _, ink = control
                    near, far = ("bottom", "top") if dim == "x" else ("left", "right")
                    if dim in source_far:
                        near, far = far, near
                    border = near if side == "near" else far
                else:
                    _, border = control
                    ink = "spine"
                if ink == "spine":
                    # The native value already follows the edited spine. An
                    # explicit tick override detaches this level even if the
                    # user picked the currently inherited colour.
                    spine = after.get(("axes_0", f"spine_{border}_color"), before.get(key))
                    canonical[key] = None if key in explicit_tick_inks else spine
                    if canonical[key] is not None:
                        canonical[key] = canonical[key].lower()
                else:
                    canonical[key] = ink.lower()
                requested[key] = after[key].lower()
            if encoding == "edge_tick_width" and key in after:
                dim, side, level, spine = control
                near, far = ("bottom", "top") if dim == "x" else ("left", "right")
                border = near if side == "near" else far
                spine_key = ("axes_0", f"spine_{border}_linewidth")
                if spine_key in requested and requested[spine_key] != canonical.get(spine_key):
                    spine = requested[spine_key] / grid_scale
                canonical[key] = origintext.page_points(
                    cartesian.width(dim, side, level, spine), grid_scale
                )
            if encoding == "edge_major_length" and key in requested:
                record = sparse(raw, span[0], control + 2)
                canonical[key] = origintext.page_points(
                    opju.uint16(record, control) / 10, grid_scale
                ) * edge_arms(key[0], 1)
            if encoding == "edge_minor_length" and key in requested:
                dim, side, major_arms, minor_arms = control
                major_arms = edge_arms(key[0], major_arms)
                minor_arms = edge_arms(key[0], minor_arms)
                native = cartesian.edges[dim, side].value("minor_length")
                if native == originaxisstyle.AUTO:
                    major = requested[(key[0], "length")]
                    canonical[key] = (
                        chartmodel.minor_tick_arm(
                            major / major_arms,
                            originmarks.AUTO_MINOR_RATIO,
                            origintext.page_points(originmarks.ARM_STEP, grid_scale),
                        )
                        * minor_arms
                    )
                else:
                    canonical[key] = origintext.page_points(native / 10, grid_scale) * minor_arms
        # The inspector omits numeric formatting when tick labels are hidden.
        # Their formatter still belongs to the document and must survive a later Show.
        for key, (_, payload, encoding) in fields.items():
            if encoding == "relative_minor_length" and key in requested:
                major = requested.get((key[0], "length"))
                if major is not None:
                    canonical[key] = major * payload
            if encoding != "tick_number_format":
                continue
            logarithmic, _, source_format = payload
            canonical[key] = source_format
            value = requested.get(key, "auto")
            if value == "auto":
                dim = key[0].rsplit(".", 1)[1][0]
                value = "power" if logarithmic and dim not in decimal_axes else "decimal"
            requested[key] = value
        # Older panels have no linked frame and may use matplotlib's dormant
        # side pens. Encode their actual inspector values in the new native copy.
        for prop, value in (source_spine_styles or {}).items():
            canonical["axes_0", prop] = value.lower() if isinstance(value, str) else value
    # Older panels predate explicit depth locator patches. Their regular
    # intervals are still present in the verified source projection.
    for key in canonical.keys() - requested.keys():
        field = fields.get(key)
        if field and field[2] == "bar_point":
            # Removing a row override restores the series ink or unhides the row.
            requested[key] = True if key[1] == "visible" else None
        elif field and field[2] == "depth_interval":
            requested[key] = canonical[key]
        elif field and field[2] == "scale_tick_labels":
            # Removing an imported Hide restores the scaffold's labelled side.
            requested[key] = True
    # A projected panel saved before independent depth typography used
    # the ordinate's effective font for each missing Z attribute.
    for gid, prop in canonical.keys() - requested.keys():
        if prop not in ("fontsize", "fontfamily") or not gid.endswith(".zticks"):
            continue
        field = fields.get((gid, "fontsize"))
        source = gid.removesuffix(".zticks") + ".yticks", prop
        if field and field[2] == "spatial_tick" and source in requested:
            requested[gid, prop] = requested[source]
    if canonical.keys() - requested.keys():
        raise OriginFormatError("Restoring an imported layout default needs a native mapping")
    # A major interval edit also owns the integer count between two majors in Origin.
    # Recompute that field even if the independent minor step on the canvas was retained.
    tick_counts = {
        gid
        for (gid, prop), value in requested.items()
        if prop in ("major_step", "minor_step", "minor_mode", "minor_visible")
        and (field := fields.get((gid, "minor_step"))) is not None
        and field[2] == "subdivisions"
        and canonical.get((gid, prop)) != value
    }
    # A failed plan must leave the input worksheet packets reusable for a retry.
    # Only bytearrays created by this plan may be edited in place.
    changes = {span: bytes(data) for span, data in (worksheet_changes or {}).items()}
    for (start, end), data in (divisor_records or {}).items():
        changes[start, end] = _indexed_packet(raw[start:end], data)
    edit_record = partial(_editable_record, raw, changes)
    if masked_objects and any(requested.get(key) is True for key in masked_objects[1]):
        # Showing one annotation opens the layer-wide object switch. Compare
        # against each object's own bit so hidden siblings stay hidden.
        layer_span, objects = masked_objects
        layer = edit_record(layer_span)
        _replace_sparse(layer, 2, bytes([sparse(layer, 0, 3)[2] | 4]))
        for key in objects:
            field = _field(*key, fields, scaffold)
            if not field or field[2] != "object_visible":
                raise OriginFormatError("Unresolved object behind a layer display switch")
            span, offset, _ = field
            canonical[key] = not sparse(raw, span[0], offset + 1)[offset] & 16
            requested.setdefault(key, False)
    for (frame, end), inks in point_inks.items():
        if uniform := uniform_brushes.get((frame, end)):
            header, brushes = uniform
            if all(value.lower() == brushes.uniform.lower() for value in inks.values()):
                continue
            # The inactive list can contain an unrelated template palette. When a
            # single sector gains its own brush, initialize its peers from the live pen.
            inks = {brushes.first + 4 * i: brushes.uniform for i in range(brushes.count)} | inks
            record = edit_record(header)
            _replace_sparse(
                record, originpie.FILL_OFFSET, originpie.INDEXED_FILL, allow_resize=True
            )
        _, start = varint(raw, frame)
        packet = bytearray(raw[start:end])
        for offset, value in inks.items():
            original = sparse(packet, 0, offset + 4)[offset:]
            _replace_sparse(packet, offset, _encode("color", value, original), allow_resize=True)
        changes[frame, end] = _varbytes(len(packet)) + packet
    if legacy_frame and legacy_frame[1]:
        span = legacy_frame[0]
        layer = edit_record(span)
        flags = sparse(layer, 0, 139)[138]
        _replace_sparse(
            layer, 138, _encode("frame_visible", False, bytes([flags])), allow_resize=True
        )
    band_edits = {}
    group_slots = {}
    measured_mark_fields = set()
    style_updates = {}
    marks_only = []
    mirror_bits, own_axes = {}, []
    if hot_tick_marks:
        for dim, frames in (tick_mark_frames or {}).items():
            near_side, far_side = ("bottom", "top") if dim == "x" else ("left", "right")
            records = [originmarks.read_frame(raw, frame) for frame in frames]
            actual = {level: native_marks(dim, level) for level in ("major", "minor")}
            if dim in source_far:
                near_side, far_side = far_side, near_side
            length_sides = originmarks.length_sides(actual)
            major_length = actual["major"]["length"] / chartmodel.tick_mark_arms(
                actual["major"]["direction"]
            )
            minor_length = actual["minor"]["length"] / chartmodel.tick_mark_arms(
                actual["minor"]["direction"]
            )
            length_field = fields.get(("axes_0." + dim + "ticks", "length"))
            scale = 1
            if length_field and length_field[2] == "scaled_points":
                # The manifest measures physical points. Both native tick-arm records
                # use nominal points before the layer's scale is applied.
                scale = length_field[1][1]
                major_length /= scale
                minor_length /= scale
            for side, frame, record in zip(("near", "far"), frames, records, strict=True):
                if strip and dim == "x" and side == "far":
                    # This frame belongs to the group strip. Do not zero its
                    # dormant flags while writing the independent category row.
                    continue
                edge = near_side if side == "near" else far_side
                edge_key = ("axes_0", "spine_" + edge)
                show_axis = bool(record[38])
                # A mirrored spine is painted by the opposite edge. Its visible
                # line does not activate the dormant local tick directions.
                if edge_key not in fields or fields[edge_key][2] not in (
                    "edge_stroke",
                    "mirror_axis",
                ):
                    show_axis = requested.get(edge_key, show_axis)
                mirror = fields.get(edge_key, (None, None, None))[2] == "mirror_axis"
                if mirror and axis_line_edges is not None and cartesian is not None:
                    # A mirrored edge shares the line of the opposite axis. One line
                    # without the other needs the mirror off, and this edge an axis
                    # of its own when it is the one that stays.
                    partner = (
                        "axes_0",
                        "spine_" + (near_side if edge == far_side else far_side),
                    )
                    source = axis_line_edges.get(partner[1])
                    own, other = (
                        bool(requested.get(k, canonical.get(k))) for k in (edge_key, partner)
                    )
                    changed = any(
                        k in requested and requested[k] != canonical.get(k)
                        for k in (edge_key, partner)
                    )
                    if source is not None and changed:
                        mirror_bits[fields[edge_key][:2]] = own and other
                        if own and not other:
                            show_axis = True
                            own_axes.append((frame, frames[1 if side == "near" else 0]))
                            style_updates.setdefault((dim, side), {})["line"] = True
                if not mirror and edge_key[1] in (axis_line_edges or {}) and edge_key in fields:
                    # Origin keeps the line style apart from the switch for the
                    # whole axis, so marks without a line need the axis on and
                    # its line style empty.
                    key = axis_line_edges[edge_key[1]]
                    line = bool(requested.get(edge_key, canonical.get(edge_key)))
                    marked = any(actual[level][side] for level in actual)
                    show_axis = line or marked
                    if show_axis and line == cartesian.edges[key].line_hidden:
                        style_updates.setdefault(key, {})["line"] = line
                    if marked and not line:
                        marks_only.append(fields[edge_key][:2])
                flags = originmarks.native_flags(record, actual, side, axis_visible=show_axis)
                if cartesian is not None and (dim, side) in cartesian.edges:
                    native_spine = opju.uint16(record, 21) / 500
                    spine_key = ("axes_0", "spine_" + edge + "_linewidth")
                    # A scaled inspector pen can be rounded (1.245 → 1.25).
                    # Use the native width when _edit_fields will leave the
                    # spine alone, or a plot edit can detach AUTO tick widths.
                    spine = native_spine
                    if spine_key in requested and requested[spine_key] != canonical.get(spine_key):
                        spine = requested[spine_key] / scale
                    for level, prop in (("major", "width"), ("minor", "minor_width")):
                        # The common inspector retains a dormant near-edge width when no marks are drawn.
                        active = actual[level]
                        if not (active[side] or (side == "near" and not active["far"])):
                            continue
                        key = ("axes_0." + dim + "ticks", prop)
                        if (dim, prop) in unshared_tick_styles and key not in requested:
                            continue
                        effective = cartesian.width(dim, side, level, spine)
                        if effective is None:
                            continue
                        width = active["width"] / scale
                        if not math.isclose(width, effective, rel_tol=1e-12):
                            encoded = _encode("points", width, None)
                            style_updates.setdefault((dim, side), {})[level] = int.from_bytes(
                                encoded, "little"
                            )
                        measured_mark_fields.add(key)
                    minor = actual["minor"]
                    if minor[side] or (side == "near" and not minor["far"]):
                        value = cartesian.edges[dim, side].value("minor_length")
                        key = ("axes_0." + dim + "ticks", "minor_length")
                        shared = (
                            dim,
                            "minor_length",
                        ) not in unshared_tick_styles or key in requested
                        if value is not None and shared:
                            native_length = (
                                chartmodel.minor_tick_arm(
                                    major_length, originmarks.AUTO_MINOR_RATIO, originmarks.ARM_STEP
                                )
                                if value == originaxisstyle.AUTO
                                else value / 10
                            )
                            wants_fixed = dim not in auto_minor_ticks or key in requested
                            if not math.isclose(native_length, minor_length, rel_tol=1e-12) or (
                                wants_fixed and value == originaxisstyle.AUTO
                            ):
                                encoded = _encode("tenth_points", minor_length, None)
                                style_updates.setdefault((dim, side), {})["minor_length"] = (
                                    int.from_bytes(encoded, "little")
                                )
                            measured_mark_fields.add(key)

                if flags != record[37]:
                    _, start, end = frame
                    updated = edit_record((start, end))
                    _replace_sparse(updated, 37, bytes([flags]), allow_resize=True)
                if side in length_sides:
                    encoded = _encode("tenth_points", major_length, None)
                    if encoded != record[74:76]:
                        _, start, end = frame
                        updated = edit_record((start, end))
                        _replace_sparse(updated, 74, encoded, allow_resize=True)
            measured_mark_fields.update(
                (
                    ("axes_0." + dim + "ticks", "direction"),
                    ("axes_0." + dim + "ticks", "length"),
                    ("axes_0", "ticks_" + near_side),
                    ("axes_0", "ticks_" + far_side),
                )
            )
    mean_edits = {}
    stroke_edits = {}
    # A DataPlot header has its own framed length. If a custom RGB colour
    # no longer fits an original compressed zero run, relocate the whole frame.
    native_frames = {}
    for (owner, prop), (span, control, encoding) in fields.items():
        if encoding == "scaled_points":
            encoding = control[2]
        if (
            owner.startswith("series:")
            or (owner == "axes:axis" and (prop == "facecolor" or prop.startswith("x_span_")))
            or encoding
            in (
                "text_color",
                "bar_point",
                "tick_label_ink",
                "arrow_width",
                "arrow_color",
                "object_visible",
                "sector_color",
                "sector_visible",
                "legend_anchor",
                "table_anchor",
                "note_anchor",
                "data_note_anchor",
                "layer_note_anchor",
                "layer_follow",
                "label_visible",
                "axis_reverse",
                "numeric_scale",
                "axis_title_offset",
                "subdivisions",
                "viewport",
                "scale_position",
                "tick_labels",
            )
        ) and span not in native_frames:
            frame = record_frame(raw, span[0])
            if frame and frame[1] == span[1]:
                native_frames[span] = frame
    for _, control, encoding in fields.values():
        for span in control[1] if encoding.startswith("shared_ring_") else ():
            frame = record_frame(raw, span[0])
            if frame and frame[1] == span[1]:
                native_frames[span] = frame
    for frame, start, end in (*axis_frames, *(grid_frames or {}).values()):
        native_frames[start, end] = (frame, end)
    for gid in sorted(tick_counts):
        if requested.get((gid, "minor_visible")) and requested.get((gid, "minor_mode")) != "step":
            raise OriginFormatError("Native subdivisions require an explicit minor tick interval")
        (start, end), offset, _ = fields[gid, "minor_step"]
        # Showing subdivisions can split a compressed run of zeroes in
        # the layer. Resize only a frame whose boundaries have been verified.
        packet = edit_record((start, end))
        _replace_sparse(
            packet,
            offset,
            _subdivisions(requested, gid, major_intervals),
            allow_resize=(start, end) in native_frames,
        )
    for span, level in _stack_offsets(y_stack, columns, requested):
        old = opju.plot_y_offset(sparse(raw, span[0], opju.PLOT_Y_OFFSET + 8, stop=span[1]))
        if old == level:
            continue
        frame = record_frame(raw, span[0])
        if not frame or frame[1] != span[1]:
            raise OriginFormatError("Unresolved spectrum plot record")
        native_frames[span] = frame
        packet = edit_record(span)
        _replace_sparse(packet, opju.PLOT_Y_OFFSET, struct.pack("<d", level), allow_resize=True)
    drawings = {owner: {} for _, owner, encoding in fields.values() if encoding == "drawing_style"}
    palette_changes = {}
    network_widths = {}
    indexed_headers = {}
    text_changes = {}
    plain_spans, plain_titles = {}, {}  # Extents whose object is written as characters.
    plain_gids = origintext.AS_CHARACTERS.get()
    literal_spans, literal_gids = {}, origintext.LITERAL_FORMULAS.get()  # Formulas as typed.
    moved_notes = {}
    text_formats = {}
    caption_styles = {}
    viewport = None
    scale_positions = {}
    directions = {}
    legend_corners = {}
    legend_fonts = {}
    text_sizes = {}
    legend_styles = {}
    legend_columns = {}
    headings = {}
    frame_paints = set()
    other_edits = {
        key: value for key, value in requested.items() if key not in measured_mark_fields
    }
    point_colors = {}
    new_points = {}
    taken_names = set()
    for gid, prop, value, field in _edit_fields(
        other_edits, canonical, fields, scaffold, grid_frames, grid_scale
    ):
        (start, end), offset, encoding = field
        if encoding == "legend_box_anchor":
            continue  # The saved box moves with the drawn one, after any resize.
        if encoding == "radial_legend_height":
            # Row spacing is encoded by the measured box below, along with font edits.
            continue
        if encoding == "image_display":
            plane, slot = offset
            plane.update(raw, changes, display=(slot, value))
            continue
        if encoding == "drawing_style":
            drawings[offset][prop] = value
            continue
        if encoding == "angular_axis_position":
            envelope, slot = offset
            body = bytearray(envelope[-1])
            mode = 2 if body[slot] == 2 else 1
            struct.pack_into("<Bd", body, slot, mode, float(value))
            span, packet = opju.replace_axis_object(raw, *envelope[:-1], body)
            changes[span] = packet
            continue
        if encoding in ("counted_tick_mode", "radial_tick_mode"):
            mode_at, step_at, original_step = offset
            if encoding == "radial_tick_mode" and value == "auto":
                packet = edit_record((start, end))
                _replace_sparse(
                    packet, step_at, struct.pack("<d", 0), allow_resize=True, prefix_size=3
                )
                continue
            if value != "step":
                raise OriginFormatError("Select an increment to replace the native tick count")
            packet = edit_record((start, end))
            flags = sparse(packet, 0, mode_at + 1)[mode_at]
            _replace_sparse(packet, mode_at, bytes([flags & ~3]), allow_resize=True, prefix_size=3)
            interval = requested.get((gid, "major_step"), original_step)
            _replace_sparse(
                packet, step_at, _encode("step", interval, None), allow_resize=True, prefix_size=3
            )
            continue
        if encoding == "scale_position":
            scale_positions[start, end] = offset, value
            continue
        if encoding == "viewport":
            packet = edit_record((start, end))
            viewport = _write_viewport(packet, offset, value, resize=(start, end) in native_frames)
            continue
        if encoding == "spatial_grid":
            camera_grids.setdefault((start, end), {})[offset] = value
            continue
        if encoding == "depth_interval":
            if requested.get((gid, "major_mode")) != "step" or (
                requested.get((gid, "minor_visible"))
                and requested.get((gid, "minor_mode")) != "step"
            ):
                raise OriginFormatError("Native depth ticks require explicit intervals")
            # Even a major-only edit can change the integer subdivision count.
            depth_intervals.setdefault((start, end), {})[offset] = gid
            continue
        if encoding == "spatial_tick":
            camera_ticks.setdefault((start, end), {}).setdefault(offset, {})[prop] = value
            continue
        if encoding == "spatial_title":
            edits = camera_titles.setdefault((start, end), {}).setdefault(offset, {})
            if prop == "pos_frac":
                position = (title_offsets or {}).get(((start, end), offset))
                if position is None:
                    raise OriginFormatError("The projected native axis cannot place a title here")
                edits.update(normal_offset=100 * position[0], along_offset=100 * position[1])
            else:
                edits[prop] = value
                if prop == "text" and gid in plain_gids:
                    plain_titles.setdefault((start, end), set()).add(offset)
            continue
        if encoding in ("component_step", "component_minor"):
            component_edits.setdefault((start, end), {})[offset] = (encoding, value)
            continue
        if encoding == "spatial_ordinate":
            ordinate_edits.setdefault((start, end), {})[prop] = value
            continue
        if encoding == "camera_angle":
            camera_edits.setdefault((start, end), {})[prop] = value
            continue
        if encoding == "drop_inks":
            # On automatic pens a line-colour edit also changes the originating symbol.
            # Detach the pen only when the displayed shaft and marker have different inks.
            record = edit_record((start, end))
            header = sparse(raw, start, 310)
            auto = header[166:170] == opju.AUTO_COLOR
            original_dot = opju.color(header, 306)
            stroke = requested.get(
                (gid, "color"), original_dot if auto else opju.color(header, 166)
            )
            fill = requested.get((gid, "markerfacecolor"), stroke if auto else original_dot)
            for pos, ink in ((306, fill), (166, stroke)):
                if pos == 166 and auto and stroke == fill:
                    continue
                encoded = _encode("color", ink, header[pos : pos + 4])
                if encoded != header[pos : pos + 4]:
                    _replace_sparse(record, pos, encoded, allow_resize=True)
            continue
        if encoding == "table_row_fontsize":
            offset, scale, base = offset
            edge = cartesian.edges["x", "near"]
            row = edge.label_row
            original = edge.scalars[91][row.format_body : row.format_end]
            text, value = origintext.edited(original, base, {"fontsize": value / scale})
            style_updates.setdefault(("x", "near"), {})["row_format"] = text
            encoding = "integer_points"
        if encoding == "span_bounds":
            element = next(
                (el for el in (hot_manifest or {}).get("elements", ()) if el["gid"] == gid), {}
            )
            _write_span_bounds(raw, changes, (start, end), offset, element.get("shape_bounds"))
            continue
        if encoding == "scale_title_position":
            _, edits = scale_titles.setdefault((start, end), (offset.title, {}))
            edits["offset_counts"] = (title_offsets or {}).get((start, end))
            continue
        if encoding == "scale_title":
            _, edits = scale_titles.setdefault((start, end), (offset, {}))
            edits[prop] = value
            continue
        if encoding in ("scale_tick_pen", "scale_tick_format", "scale_tick_labels"):
            if encoding == "scale_tick_format" and value == "auto":
                continue  # Restore the source formatter, including inherited precision.
            _, pen = scale_pens.setdefault((start, end), (offset, {}))
            pen[prop] = value
            continue
        if encoding == "scale_label":
            # Both colour controls address one native field. The settled
            # manifest above accounts for broadcast and per-axis precedence.
            labels = scale_labels.setdefault((start, end), {})
            if labels.setdefault(offset, value) != value:
                raise OriginFormatError("Conflicting colour scale label styles")
            continue
        if encoding == "scale_fontsize":
            displayed, nominal = originscaleaxis.font_sizes(value, offset)
            if not math.isclose(displayed, value, rel_tol=1e-12):
                raise OriginFormatError("Colour scale font requires whole nominal points")
            object_styles.setdefault((start, end), {})[80] = ("tick_fontsize", nominal)
            continue
        if encoding == "scale_style":
            object_styles.setdefault((start, end), {})[offset] = (prop, value)
            continue
        if encoding == "box_symbol":
            continue
        if prop in ("fontsize", "title", "title_fontsize"):
            heading = fields.get((gid, "title"))
            if heading and heading[2] == "legend_heading":
                title = requested.get((gid, "title"), "")
                if title or canonical.get((gid, "title")):
                    headings[heading[0]] = dict(
                        title=title,
                        size=requested.get((gid, "title_fontsize")),
                        body=requested.get((gid, "fontsize")),
                    )
                    text_changes.setdefault((heading[0], "text"), {})
                elif prop == "title_fontsize":
                    raise OriginFormatError("A native heading size requires a legend title")
                if encoding == "legend_heading":
                    continue
        if encoding in LEGEND_SIZE_STEPS:
            displayed, size = legend_sizes(value, encoding, offset)
            if displayed != value:
                raise OriginFormatError("Unrepresentable native legend font size")
            text_sizes[start, end] = int(size)
            if encoding == "legend_half_size":
                byte, mask = origintext.HALF_POINT_BYTE, origintext.HALF_POINT_MASK
                old_flags = originchart._title_style(raw, (start, end))[byte]
                flags = old_flags | mask if size != int(size) else old_flags & ~mask
                legend_styles.setdefault((start, end), {})[byte] = bytes([flags])
            text_changes.setdefault(((start, end), "text"), {})
            continue
        if encoding in ("signed_bar_fill", "bridge_bar_fill", "category_bar_fill", "point_color"):
            continue
        if encoding == "named_tick_label":
            _refuse_formula(value)
            bare.add(gid)
            dim, slot = offset
            style_updates.setdefault((dim, "near"), {}).setdefault("named_labels", {})[slot] = value
            continue
        if encoding == "panel_fill":
            _, _, old = cartesian.edges[offset].panel_fill()
            ink = opju.color_bytes(value, old)
            style_updates.setdefault(offset, {})["panel_fill"] = int.from_bytes(ink, "little")
            continue
        if encoding == "category_fontsize":
            style_updates.setdefault(("x", "near"), {})["category_fontsize"] = value
            continue
        if encoding in ("edge_tick_width", "edge_major_length", "edge_minor_length"):
            value /= grid_scale
        if encoding == "edge_tick_width":
            dim, side, level, _ = offset
            encoded = _encode("points", value, None)
            style_updates.setdefault((dim, side), {})[level] = int.from_bytes(encoded, "little")
            continue
        if encoding == "edge_tick_ink":
            dim, side, level, _ = offset
            original_ink = cartesian.edges[dim, side].tick_ink(level)
            inks = style_updates.setdefault((dim, side), {}).setdefault("tick_inks", {})
            inks[level] = opju.color_bytes(value, original_ink)
            continue
        if encoding == "edge_major_length":
            value /= edge_arms(gid, 1)
            encoding = "tenth_points"
        if encoding == "edge_minor_length":
            dim, side, _, minor_arms = offset
            encoded = _encode("tenth_points", value / edge_arms(gid, minor_arms), None)
            style_updates.setdefault((dim, side), {})["minor_length"] = int.from_bytes(
                encoded, "little"
            )
            continue
        if encoding == "edge_stroke":
            if type(value) is not bool:
                raise OriginFormatError("Invalid native axis line visibility")
            stroke_edits[offset] = value
            continue
        if encoding == "legend_columns":
            _, columns, gap = offset
            legend_columns[start, end] = dict(
                columns=requested.get((gid, "ncol"), columns),
                spacing=requested.get((gid, "columnspacing"), gap),
            )
            text_changes.setdefault(((start, end), "text"), {})
            continue
        if encoding == "text_box":
            if (start, end) in frame_paints:
                continue
            frame_paints.add((start, end))
            header = sparse(raw, offset[0], origintextbox.TRANSPARENCY + 1, stop=offset[1])
            name = bytes(header[70:]).split(b"\0", 1)[0].decode("utf-8", errors="replace")
            box, transparency = origintextbox.bytes_for(
                {k: requested[gid, k] for k in origintextbox.DEFAULTS if (gid, k) in requested},
                {k: canonical[gid, k] for k in origintextbox.DEFAULTS if (gid, k) in canonical},
                originchart._title_style(raw, (start, end)),
                name not in ("XB", "YL", "XT", "YR") and not originlegend.NOTE.fullmatch(name),
            )
            if box:
                legend_styles.setdefault((start, end), {}).update(box)
                text_changes.setdefault(((start, end), "text"), {})
            at = origintextbox.TRANSPARENCY
            if transparency is not None and header[at : at + 1] != transparency:
                _replace_sparse(edit_record(offset), at, transparency, allow_resize=True)
            continue
        if encoding == "legend_frame":
            # A solid free legend's active paints determine its visibility.
            # Use all the final edits when switching it on in this transaction.
            if gid in frame_paints:
                continue
            frame_paints.add(gid)
            settings = {
                key: requested.get((gid, key), canonical.get((gid, key)))
                for key in ("frameon", *origintext.LEGEND_FRAME_DEFAULTS)
            }
            on = settings["frameon"]
            if type(on) is not bool:
                raise OriginFormatError("Invalid native legend frame visibility")
            style = legend_styles.setdefault((start, end), {})
            source = originchart._title_style(raw, (start, end))
            for name, at in (("facecolor", 26), ("edgecolor", 42)):
                style[at] = _encode(
                    "optional_color", settings[name] if on else "none", source[at : at + 4]
                )
            width = settings["frame_linewidth"] if on else 0
            if on and legend_scale(offset) != 1:
                shown, nominal = legend_sizes(width, "legend_pen_width", offset)
                if shown != width:
                    raise OriginFormatError("Unrepresentable native legend width")
                width = nominal
            style[40] = _encode("points", width, None)
            text_changes.setdefault(((start, end), "text"), {})
            continue
        if encoding in ("legend_paint", "legend_pen_width"):
            if requested.get(("axes_0.legend", "frameon")) is False:
                continue  # A hidden frame keeps neither pen nor brush.
            if encoding == "legend_paint":
                original_ink = originchart._title_style(raw, (start, end))[offset : offset + 4]
                encoded = _encode("optional_color", value, original_ink)
            else:
                if isinstance(offset, tuple):
                    displayed, width = legend_sizes(value, encoding, offset)
                    if displayed != value:
                        raise OriginFormatError("Unrepresentable native legend width")
                    offset, value = offset[0], width
                encoded = _encode("points", value, None)
            legend_styles.setdefault((start, end), {})[offset] = encoded
            text_changes.setdefault(((start, end), "text"), {})
            continue
        if encoding == "opposite_subdivisions":
            scale = style_updates.setdefault(offset, {})
            if requested.get((gid, "minor_visible")) is False:
                count = 0
            elif _explicit_minor_step(requested, gid, encoding):
                count = _subdivisions(requested, gid, major_intervals)[0]
            else:
                count = cartesian.edges[offset].independent_scale.minor_count or 1
            scale["minor_count"] = count
            continue
        if encoding in ("opposite_limits", "opposite_step"):
            scale = style_updates.setdefault(offset, {})
            if encoding == "opposite_limits":
                if (
                    not isinstance(value, list)
                    or len(value) != 2
                    or not all(type(x) in (int, float) and math.isfinite(x) for x in value)
                    or value[0] >= value[1]
                ):
                    raise OriginFormatError("Invalid independent right Y axis range")
                scale.update(min=value[0], max=value[1])
            else:
                if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                    raise OriginFormatError("Invalid independent right Y axis increment")
                scale["increment"] = value
            continue
        if encoding in ("mean_pen", "sample_guide_pen"):
            line = (cartesian.mean_lines if encoding == "mean_pen" else cartesian.sample_guides)[
                offset
            ]
            if prop == "visible":
                if type(value) is not bool or prop not in line.pen:
                    raise OriginFormatError("Invalid reference-line visibility")
                mean_edits.setdefault(offset, {})[prop] = 1 << 18 if value else 0
                continue
            a, _ = line.pen[prop]
            start = line.record[1]
            original = b""
            if prop == "color":
                code, _ = varint(cartesian.body, start + a)
                original = struct.pack("<I", code)
            encoded = _encode(
                {"color": "color", "linewidth": "points", "linestyle": "linestyle"}[prop],
                value,
                original,
            )
            mean_edits.setdefault(offset, {})[prop] = int.from_bytes(encoded, "little")
            if "own" in line.pen:
                left, right = line.pen["own"]
                marker, _ = varint(cartesian.body[start + left : start + right], 0)
                if not marker & 1:
                    # 跟随网格时 Origin 三样都不认；改成自定后颜色、线宽、线型都读记录。
                    # 线宽、线型本来就按记录画，颜色要写成画面上看到的那个。
                    mean_edits[offset]["own"] = marker | 1
                    left, right = line.pen["color"]
                    code, _ = varint(cartesian.body, start + left)
                    shown = _encode("color", line.style["color"], struct.pack("<I", code))
                    mean_edits[offset].setdefault("color", int.from_bytes(shown, "little"))
            continue
        if encoding.startswith("shared_"):
            value = shared_values[field]
            encoding = encoding.removeprefix("shared_")
        if encoding in ("ring_color", "ring_points", "ring_linestyle"):
            at, spans = offset
            kind = encoding.removeprefix("ring_")
            for span in spans:
                record = edit_record(span)
                size = {"color": 4, "linestyle": 1}.get(kind)
                old = sparse(record, 0, at + size)[at:] if size else None
                _replace_sparse(
                    record, at, _encode(kind, value, old), allow_resize=span in native_frames
                )
            continue
        if encoding == "scaled_points":
            offset, scale, encoding = offset
            if type(value) not in (int, float):
                raise OriginFormatError("Invalid native point size")
            value /= scale
        if encoding in ("packet_points", "packet_color", "packet_linestyle", "packet_box_marker"):
            # Several properties share this length-prefixed settings packet.
            current = changes.get((start, end), memoryview(raw)[start:end])
            _, body = varint(current, 0)
            packet = bytearray(current[body:])
            kind = encoding.removeprefix("packet_")
            original = sparse(packet, 0, offset + 4)[offset:] if kind == "color" else None
            _replace_sparse(packet, offset, _encode(kind, value, original), allow_resize=True)
            changes[start, end] = _varbytes(len(packet)) + packet
            continue
        if encoding == "layer_brush":
            packet = edit_record((start, end))
            header = sparse(packet, 0, 362)
            resize = (start, end) in native_frames
            ink = _encode("optional_color", value, header[offset : offset + 4])
            enabled = value != "none"
            # A new brush is opaque, an existing brush keeps its opacity.
            if enabled and (header[167] == 1 or opju.optional_color(header, offset) == "none"):
                _replace_sparse(packet, 361, b"\xff", allow_resize=resize, prefix_size=3)
            _replace_sparse(
                packet, 167, bytes([2 if enabled else 1]), allow_resize=resize, prefix_size=3
            )
            _replace_sparse(packet, offset, ink, allow_resize=resize, prefix_size=3)
            continue
        if encoding == "scatter_ink":
            # A free scatter's default colour supplies both marker inks
            # until one is overridden. Resolve them together so that order
            # cannot make a later colour edit overwrite the explicit edge.
            inks = ("markerfacecolor", "markeredgecolor")
            if any((gid, key) in requested for key in inks):
                record = edit_record((start, end))
                header = sparse(record, 0, 390)
                if header[24] == 0:
                    resize = (start, end) in native_frames
                    default = requested.get((gid, "color"), opju.scatter_color(header))
                    for key, at in zip((*inks, "color"), (302, 306, 362), strict=True):
                        rgb = requested.get((gid, key), default)
                        ink = opju.color_bytes(rgb, header[306:310])
                        _replace_sparse(record, at, ink, allow_resize=resize)
                    _replace_sparse(record, 24, b"\x01", allow_resize=resize)
                continue
            encoding = "color"
        if encoding == "bar_point_new":
            if value is not None:
                following, plot, row, names = offset
                taken_names.update(names)
                new_points.setdefault((start, end, following), {}).setdefault(
                    (plot, row), (gid, {})
                )[1][prop] = value
            continue
        if encoding == "bar_point":
            if prop != "visible":
                point_colors[start, end] = gid, offset
                continue
            encoding = "object_visible"
        if encoding == "solid_symbol_color":
            # Preserve the unedited ink when a solid symbol acquires a separate outline.
            record = edit_record((start, end))
            header = sparse(record, 0, 366)
            resize = (start, end) in native_frames
            if header[24] == 0:
                face = header[306:310]
                if face == opju.AUTO_COLOR and offset == 306:
                    # A solid symbol follows the line. In outline mode the
                    # same automatic brush means white, so freeze the live ink.
                    face = header[362:366]
                    if (gid, "color") in requested:
                        face = opju.color_bytes(requested[gid, "color"], face)
                _replace_sparse(record, 302, face, allow_resize=resize)
                _replace_sparse(record, 24, b"\x01", allow_resize=resize)
            encoding = "color"
        if encoding == "tick_number_format":
            modes = originaxisstyle.tick_formats(offset)
            settings = next((key for key, fmt in modes.items() if fmt == value), None)
            if settings is None:
                raise OriginFormatError("Native ticks cannot reproduce this numeric format")
            mode, digits = settings
            record = edit_record((start, end))
            flags = sparse(record, 0, 39)[38]
            # Preserve visibility and the other side's independent format.
            # An automatic format ignores the dormant decimal-place count.
            data = bytes([mode]) if digits is None else bytes([mode, (flags & 0xC0) | digits])
            _replace_sparse(record, 37, data, allow_resize=(start, end) in native_frames)
            continue
        if encoding in ("tick_family", "legend_family"):
            code = _encode("font_family", value, None)
            if encoding == "legend_family":
                legend_fonts[start, end] = code
                text_changes.setdefault(((start, end), "text"), {})
            else:
                record = edit_record((start, end))
                _replace_sparse(
                    record, offset, code[:2], allow_resize=(start, end) in native_frames
                )
                _replace_sparse(
                    record, offset + 6, code[2:], allow_resize=(start, end) in native_frames
                )
            continue
        if encoding == "end_label":
            expression, displayed = offset
            if displayed != value:
                changes[start, end] = _rewrite_end_label(raw, expression, value)
            continue
        if encoding in (
            "cluster_width",
            "relative_column_width",
            "spatial_column_width",
            "plane_footprint_width",
            "volume_width",
            "matrix_bar_width",
            "category_width",
            "interval_thickness",
        ):
            if encoding == "cluster_width":
                value = cluster_widths[field]
                point, count, x_column = offset
                if x_column is not None and (columns is None or x_column not in columns):
                    raise OriginFormatError("Missing X coordinates for stacked column width")
                interval = (
                    chartbars.mean_x_interval(columns[x_column]) if x_column is not None else 1
                )
                if type(value) not in (float, int) or not 0 < value <= interval / count:
                    raise OriginFormatError("Stacked column width exceeds the native X interval")
                fraction = value / interval * count
            elif encoding == "plane_footprint_width":
                x, xlim, zlim, lengths = offset
                if x is not None and (not columns or x not in columns):
                    raise OriginFormatError("Missing bound spatial column coordinates")
                steps = (
                    chartbars.indexed_plane_spacings(chartmodel.point_positions(columns[x]), 1)
                    if x
                    else (1, 1)
                )
                interval = chartbars.footprint_pitch(
                    steps, requested.get(("axes_0", "xlim"), xlim), zlim, lengths
                )
                if type(value) not in (int, float) or not 0 <= value <= interval:
                    raise OriginFormatError("Spatial column width exceeds its footprint")
                point, fraction = opju.COLUMN_HALF_WIDTH, value / interval if value else 0
            elif encoding == "matrix_bar_width":
                if type(value) not in (int, float) or not 0 < value <= offset:
                    raise OriginFormatError("Matrix column width exceeds the cell pitch")
                point, fraction = opju.COLUMN_HALF_WIDTH, value / offset
            elif encoding == "volume_width":
                x, y, xlim, ylim, lengths, count = offset
                if isinstance(count, tuple):
                    count = len(
                        {(column_metadata or {}).get(z, {}).get("comment", "") for z in count}
                    )
                if not columns or x not in columns or y not in columns:
                    raise OriginFormatError("Missing bound spatial bar coordinates")
                steps = chartbars.xy_spacings(
                    chartmodel.point_positions(columns[x]), chartmodel.point_positions(columns[y])
                )
                interval = (
                    chartbars.footprint_pitch(
                        steps,
                        requested.get(("axes_0", "xlim"), xlim),
                        requested.get(("axes_0", "ylim"), ylim),
                        lengths,
                    )
                    / count
                )
                if type(value) not in (int, float) or not 0 < value <= interval:
                    raise OriginFormatError("Spatial interval width exceeds its footprint")
                point, fraction = opju.COLUMN_HALF_WIDTH, value / interval
            elif encoding == "interval_thickness":
                if type(value) not in (float, int) or value < 0:
                    raise OriginFormatError("Invalid interval thickness")
                point, fraction = opju.COLUMN_HALF_WIDTH, value / offset
            elif encoding == "category_width":
                if type(value) not in (float, int) or value < 0:
                    raise OriginFormatError("Invalid categorical column width")
                point, fraction = offset, value
            elif encoding == "spatial_column_width" and offset is None:
                if type(value) not in (float, int) or value < 0:
                    raise OriginFormatError("Invalid row-indexed column width")
                point, fraction = opju.COLUMN_HALF_WIDTH, value
            else:
                if columns is None or offset not in columns:
                    raise OriginFormatError("Missing bound X coordinates for native column width")
                interval = (
                    chartbars.minimum_row_step(columns[offset])
                    if encoding == "spatial_column_width"
                    else chartbars.mean_x_interval(columns[offset])
                )
                if type(value) not in (float, int) or value < 0 or (value and not interval):
                    raise OriginFormatError("A positive native column width requires an X interval")
                point = opju.COLUMN_HALF_WIDTH
                fraction = value / interval if value else 0
            if encoding == "spatial_column_width" and fraction > 1:
                raise OriginFormatError("Spatial column width exceeds the native X interval")
            ticks = fraction * (
                opju.SPATIAL_BAR_SPAN_STEPS
                if encoding
                in (
                    "spatial_column_width",
                    "plane_footprint_width",
                    "volume_width",
                    "matrix_bar_width",
                )
                else opju.COLUMN_SPAN_STEPS
            )
            if (
                not math.isfinite(ticks)
                or not 0 <= round(ticks) <= 65535
                or not math.isclose(ticks, round(ticks), abs_tol=1e-9, rel_tol=0)
            ):
                raise OriginFormatError("Column width exceeds native spacing precision")
            packet = edit_record((start, end))
            _replace_sparse(
                packet,
                point,
                struct.pack("<H", round(ticks)),
                allow_resize=(start, end) in native_frames,
            )
            continue
        if encoding == "axis_reverse":
            directions[field] = value
            continue
        if encoding in ("sector_fontsize", "scaled_text_size"):
            text_sizes[start, end] = _scaled_sector_size(value, offset)
            text_changes.setdefault(((start, end), "text"), {})
            continue
        if encoding == "sector_text":
            text_changes.setdefault(((start, end), "text"), {})[offset] = _sector_text(value)
            if gid in plain_gids:
                plain_spans.setdefault((start, end), set()).add(offset)
            continue
        if encoding in ("text_format", "sector_format"):
            if prop == "fontsize" and offset is not None:
                # Text runs store the nominal size before the layer's scale.
                if type(value) not in (int, float) or not math.isfinite(value):
                    raise OriginFormatError("Invalid native text size")
                nominal = value / offset
                hundredths = round(nominal, 2)
                value = (
                    hundredths
                    if math.isclose(nominal, hundredths, abs_tol=1e-10, rel_tol=0)
                    else nominal
                )
            text_formats.setdefault((start, end), {})[prop] = value
            text_changes.setdefault(((start, end), "text"), {})
            continue
        if encoding == "legend_entry_style":
            # Edits share one wrapper around the original text or worksheet
            # expression. Form it once after applying any inner text edit.
            caption_styles.setdefault((start, end), {}).setdefault(offset, {})[prop] = value
            text_changes.setdefault(((start, end), "text"), {})
            continue
        if encoding in ("text_color", "sector_color", "arrow_color"):
            encoding = "color"
        if encoding == "tick_label_ink":
            offset, _ = offset
            encoding = "color"
        if encoding == "sector_visible":
            encoding = "object_visible"
        rays = encoding == "ray_group_marker"
        if rays:
            encoding = "group_marker"
        if encoding in ("group_color", "group_marker", "group_hatch"):
            offset, slot = offset
            value = palette_values.get(slot, value)
            encoding = encoding.removeprefix("group_")
            original = slot.original(raw)
            if encoding == "marker":
                # The increment list owns the symbol. Never overwrite the
                # separately numbered marker cache of an individual plot.
                group_slots[slot] = origingroupstyle.group_symbol(value, original)
                if rays and value == "*" and group_slots[slot] != original:
                    # 旧图把新选的星画成八线星号，分组列表写不出同一形状
                    raise OriginFormatError("Unsupported Origin group marker")
                continue
            group_slots[slot] = _encode(encoding, value, original).ljust(4, b"\0")
            if isinstance(offset, origingroupstyle.StyleSlot):
                # Splitting one solid symbol activates the fill list for the
                # entire group, including when only the edge was edited.
                group_slots.setdefault(offset, offset.original(raw))
                record = edit_record((start, end))
                _replace_sparse(record, 24, b"\x01", allow_resize=(start, end) in native_frames)
                continue
        if encoding == "box_category":
            if not isinstance(value, str) or not value or any(c in value for c in "\0\r\n"):
                raise OriginFormatError("A worksheet category must be a single nonempty line")
            _refuse_formula(value)
            bare.add(gid)
            text = value.encode()
            if len(text) > 8192 or (start, end) in changes:
                raise OriginFormatError("Cannot represent the worksheet category edit")
            _, body = varint(raw, start)
            first, last = offset
            packet = raw[body : body + first] + _varbytes(len(text)) + text + raw[body + last : end]
            changes[start, end] = _varbytes(len(packet)) + packet
            continue
        if encoding in ("column_long_name", "column_caption"):
            if not isinstance(value, str) or not value or any(c in value for c in "\0\r\n"):
                raise OriginFormatError("A worksheet label must be a single nonempty line")
            _refuse_formula(value)
            bare.add(gid)
            prefix, suffix = offset if encoding == "column_caption" else (b"", offset or b"\0")
            payload = prefix + value.encode() + suffix
            packet = _literal_runs(payload)
            if len(packet) > 8192:
                raise OriginFormatError("Worksheet column labels exceed the text budget")
            changes[start, end] = _varbytes(len(packet)) + packet + b"\n"
            continue
        if encoding == "linked_text":
            offset, displayed = offset
            if value == displayed:
                continue
            _, _, _, begin = _text_layout(memoryview(raw)[start:end])
            native = raw[start + begin + offset[0] : start + begin + offset[1]]
            # 只有坐标轴标题的读法认得“代号 + 后加的字”；图例项照写文字。
            if gid.endswith((".xlabel", ".ylabel")):
                value = _keep_codes(value, native.decode(errors="replace"), displayed)
            encoding = "text"
        if encoding == "subdivisions":
            continue
        if encoding == "network_linewidth":
            if type(value) not in (int, float) or not 0 < value <= 100:
                raise OriginFormatError("Unsupported native network width")
            network_widths[start, end] = offset, value
            continue
        if encoding == "arrow_width":
            encoding = "points"
        if encoding == "symbol_area":
            offset, step = offset
            if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
                raise OriginFormatError("Invalid density marker area")
            value, encoding = chartbubbles.diameter_steps(value, step) / 500, "points"
        if encoding == "bubble_area":
            column, symbol_width, *edge = offset
            if type(value) not in (float, int) or columns is None:
                raise OriginFormatError("Missing worksheet for symbol sizing")
            factor = (
                chartbubbles.diameter_factor(columns[column], value, symbol_width, *edge)
                / symbol_width
            )
            if (start, end) not in native_frames:
                raise OriginFormatError("Bubble diameter cannot be stored in this plot")
            packet = edit_record((start, end))
            _replace_sparse(packet, 86, struct.pack("<f", factor), allow_resize=True)
            continue
        if encoding == "gradient_start":
            size, begin = varint(raw, start)
            packet = raw[begin:end]
            if len(packet) != size:
                raise OriginFormatError("Incomplete native bar gradient")
            data = bytearray(packet)
            _replace_sparse(
                data,
                offset,
                _encode("color", value, sparse(packet, 0, offset + 4)[offset:]),
                allow_resize=True,
                prefix_size=0,
            )
            changes[start, end] = _varbytes(len(data)) + data
            continue
        if encoding == "category_palette":
            role = scaffold["gid_roles"][gid]
            facts = (image_palettes or {}).get(role.removeprefix("series:"), {})
            at, count = offset
            colors = facts.get("colors")
            if not isinstance(colors, list) or len(colors) != count:
                raise OriginFormatError("Missing rendered categorical colour slots")
            # This counted point-style list stores four bytes per indexed category.
            # Other lists in the same DataPlot can own unrelated template colours.
            packet = _framed_packet(
                raw, changes, (start, end), "Incomplete categorical palette frame"
            )
            original = sparse(packet, 0, at + 4 * count)[at:]
            ink = b"".join(
                opju.color_bytes(color, original[i * 4 : i * 4 + 4])
                for i, color in enumerate(colors)
            )
            _replace_sparse(packet, at, ink, allow_resize=True, prefix_size=0)
            changes[start, end] = _varbytes(len(packet)) + packet
            continue
        if encoding in ("palette", "ring_palettes", "scale_ticks"):
            if encoding == "scale_ticks":
                series_id, table = offset
                tables = (table,)
                prop = "scale_ticks"
            else:
                series_id = scaffold["gid_roles"][gid].split(":", 1)[1]
                tables = offset if encoding == "ring_palettes" else (offset,)
            facts = (image_palettes or {}).get(series_id)
            if not facts:
                raise OriginFormatError("Missing rendered colour scale")
            interval = fields.get(("colorbar:" + series_id, "tick_interval"))
            if interval and prop in ("vmin", "vmax", "scale_ticks"):
                span, slot, _ = interval
                scale_intervals[span] = slot, facts
                if prop == "scale_ticks":
                    continue
            for table in tables:
                previous, props = palette_changes.setdefault(table, (facts, set()))
                if previous != facts:
                    raise OriginFormatError("Inconsistent edits to a shared colour scale")
                props.add(prop)
        elif encoding == "band_color":
            band_edits[(start, end), offset] = value
        elif encoding in ("band_alpha", "boundary_opacity"):
            packet = edit_record((start, end))
            header = sparse(packet, 0, origingroupstyle.FILL_TRANSPARENCY + 1)
            line = header[origingroupstyle.LINE_TRANSPARENCY]
            fill = origingroupstyle.band_transparency(header)
            alpha = _encode("opacity", value, None)
            boundary = encoding == "boundary_opacity"
            if alpha[0] != (line if boundary else fill):
                # A linked fill initially inherits its boundary pen. Split
                # the two before changing either, preserving the other ink
                # even if both are edited in the same transaction.
                resize = (start, end) in native_frames
                flags = header[origingroupstyle.FILL_FLAGS]
                separate = origingroupstyle.SEPARATE_FILL_TRANSPARENCY
                if not flags & separate:
                    _replace_sparse(
                        packet,
                        origingroupstyle.FILL_FLAGS,
                        bytes([flags | separate]),
                        allow_resize=resize,
                    )
                    if boundary:
                        _replace_sparse(
                            packet,
                            origingroupstyle.FILL_TRANSPARENCY,
                            bytes([fill]),
                            allow_resize=resize,
                        )
                _replace_sparse(packet, offset, alpha, allow_resize=resize)
        elif encoding in ("text", "indexed_text"):
            if not isinstance(value, str) or any(c in value for c in "\r\0"):
                raise OriginFormatError("Unsupported native text")
            if (
                encoding == "text"
                and gid.startswith("fig.texts_")
                and ("$_{" in value or "$^{" in value)
            ):
                _, _, size, begin = _text_layout(memoryview(raw)[start:end])
                if offset == (0, size - 1) and origintext.native_script_edit(
                    canonical.get((gid, prop))
                ):
                    # Preserve untouched line breaks, fonts and emphasis on a script-only edit.
                    source = raw[start + begin : end - 1].decode()
                    if parts := origintext.script_operand_edits(source, value):
                        text_changes.setdefault(((start, end), encoding), {}).update(parts)
                        if gid in plain_gids:
                            plain_spans.setdefault((start, end), set()).update(parts)
                        continue
                    value = origintext.native_script_edit(value)
                    if not value:
                        raise OriginFormatError("Unsupported edited note scripts")
            position = _field(gid, "pos_frac", fields, scaffold)
            note_box = position[1][4] if position and position[2] == "note_anchor" else None
            if note_box:
                value = value.replace("\n", "\r\n")
            elif "\n" in value:
                if not (encoding == "text" and _field(gid, "floor_title", fields, scaffold)) and (
                    encoding != "text"
                    or not gid.endswith(".xlabel")
                    or not position
                    or position[2] != "axis_title_offset"
                ):
                    raise OriginFormatError("Unsupported multiline native text")
                value = value.replace("\n", "\r\n")
            if encoding == "indexed_text" and (
                not value or any(c.isspace() or c in '"{}\\' for c in value)
            ):
                raise OriginFormatError("A native tick-indexed label must be one word")
            if encoding == "indexed_text":
                _refuse_formula(value)
                bare.add(gid)
                offset, header_span = offset
                indexed_headers[start, end] = header_span
            text_changes.setdefault(((start, end), encoding), {})[offset] = value.encode()
            if gid in plain_gids:
                plain_spans.setdefault((start, end), set()).add(offset)
            if gid in literal_gids:
                literal_spans.setdefault((start, end), set()).add(offset)
        else:
            record = edit_record((start, end))
            if encoding == "axis_title_offset":
                counts = (title_offsets or {}).get((start, end))
                if counts is None:
                    raise OriginFormatError("Missing native title offsets")
                slots = opju.title_offset_slots(raw)
                packed = [n.to_bytes(len(slots), "little", signed=True) for n in counts]
                for index, slot in enumerate(slots):
                    _replace_sparse(
                        record,
                        slot,
                        bytes(pair[index] for pair in packed),
                        allow_resize=(start, end) in native_frames,
                    )
                if fraction := fields.get((gid, "title_fraction")):
                    payload, (x, per_count, base), _ = fraction
                    text_changes.setdefault((payload, "text"), {})
                    legend_styles.setdefault(payload, {})[62] = struct.pack(
                        "<d", x + (counts[0] - base) * per_count
                    )
                continue
            if encoding in ("data_note_anchor", "layer_note_anchor"):
                point = (text_data_positions or {}).get(offset)
                if (
                    not isinstance(point, list)
                    or len(point) != 2
                    or not all(map(math.isfinite, point))
                ):
                    raise OriginFormatError("Missing rendered coordinates for the note")
                if encoding == "layer_note_anchor":
                    point = (point[0], 1 - point[1])
                _replace_sparse(
                    record,
                    19,
                    struct.pack("<2d", *point),
                    allow_resize=(start, end) in native_frames,
                )
                continue
            if encoding == "legend_anchor":
                # A legend's measured width can change in this same edit, e.g.
                # when renaming entries. Move the owning corner of the actual box.
                sx, sy, corner, style_span = offset
                if original_manifest is None or hot_manifest is None:
                    raise OriginFormatError("Missing rendered native legend placement")
                original = next(
                    el["bbox"] for el in original_manifest["elements"] if el["gid"] == gid
                )
                current = next(el for el in hot_manifest["elements"] if el["gid"] == gid)
                ox, _, ow, _ = original
                nx = current["bbox"][0]
                if corner == 2:
                    # The shared drag switches from a named corner to a free
                    # position. Encode that change so subsequent text edits grow right.
                    ox += ow
                fx, fy = struct.unpack_from("<2d", sparse(record, 0, 35), 19)
                if legend_box is None:
                    raise OriginFormatError("Missing native legend rectangle")
                # Store the box, not the painted inset: reading the copy adds it again.
                page = legend_box.page_width, legend_box.page_height
                was, now = (
                    [
                        _legend_margin(legend_box, values, gid)
                        * values.get((gid, "fontsize"), 0)
                        / (side * legend_box.unit_pt)
                        for side in page
                    ]
                    for values in (canonical, requested)
                )
                # The position asked for is in the frame state it was read in; the
                # drawing then moves the rows, at the new size, if the box is switched.
                size = requested.get((gid, "fontsize"), 0)
                read = _legend_margin(legend_box, canonical, gid) * size
                value = [v - read / (side * legend_box.unit_pt) for v, side in zip(value, page)]
                # A legend attached to a right edge stands that margin left of its
                # saved box; a free one stands it right of the box.
                attached = next(
                    (
                        f.get("value")
                        for el in original_manifest["elements"]
                        if el["gid"] == gid
                        for f in el.get("editable", ())
                        if f["prop"] == "loc"
                    ),
                    None,
                )
                inset = -was[0] if str(attached).endswith("right") else was[0]
                target_corner = 8 if legend_box.bottom_left_drag else 0
                if corner == 2 and target_corner != 8:
                    # Origin keeps a dragged key hung from its upper right, and the
                    # key's look is read from that. The saved edge is the drawn one
                    # plus the margin, which a switched frame or a new size changes.
                    target_corner = 2
                    ox, nx = ox + was[0], nx + current["bbox"][2] + now[0]
                else:
                    ox, nx = ox - inset, nx - now[0]
                if corner != target_corner:
                    legend_corners[style_span] = target_corner
                    text_changes.setdefault((style_span, "text"), {})
                # Corner 8 binds the lower left directly, even after renaming
                # entries or changing font size. The older upper-corner formats
                # store the measured top of the same rendered box.
                if target_corner == 8 and legend_box.layer_rect:
                    # A free legend and the native lower-left attachment name the
                    # same point. Invert the layer transform directly: subtracting
                    # two rendered bounding boxes loses an extra rounding step.
                    left, top, width, height = legend_box.layer_rect
                    anchor = (
                        (value[0] * (legend_box.page_width * legend_box.unit_pt) - left) / width,
                        (value[1] * (legend_box.page_height * legend_box.unit_pt) - top) / height,
                    )
                else:
                    before = legend_box.top_fraction
                    if corner == 8:
                        before += (legend_box.bottom - legend_box.top) / legend_box.page_height
                    after = value[1]
                    if target_corner == 0:
                        after -= legend_box.height_units(current) / legend_box.page_height
                    elif target_corner == 2:
                        # The rows hang from this point: a rounded height moves them all.
                        after -= current.get("legend_full_size", current["bbox"][2:])[1]
                    anchor = (fx + (nx - ox) * sx, fy + (after - before) * sy)
                if not all(map(math.isfinite, anchor)):
                    raise OriginFormatError("Invalid native legend anchor")
                _replace_sparse(
                    record,
                    19,
                    struct.pack("<2d", *anchor),
                    allow_resize=(start, end) in native_frames,
                )
                continue
            if encoding in ("table_anchor", "note_anchor"):
                # The shared anchor is the table bottom or the text baseline in page
                # fractions. Origin stores the top left relative to its layer or page.
                page_w, page_h, (left, top, width, height), baseline_offset = offset[:4]
                x, y = value
                moved_notes[start, end] = x, y
                if len(offset) > 5 and offset[5]:
                    continue  # Placed with its box below.
                anchor = (
                    (x * page_w - left) / width,
                    (y * page_h - baseline_offset - top) / height,
                )
                if not all(map(math.isfinite, anchor)):
                    raise OriginFormatError("Invalid Origin object anchor")
                _replace_sparse(
                    record,
                    19,
                    struct.pack("<2d", *anchor),
                    allow_resize=(start, end) in native_frames,
                )
                continue
            old = (
                sparse(record, 0, offset + 4)[offset:]
                if encoding
                in (
                    "color",
                    "optional_color",
                    "hatchcolor",
                    "linestyle",
                    "marker",
                    "scatter_marker",
                    "ray_marker",
                    "ray_scatter_marker",
                    "grid_visible",
                    "grid_visible_bit",
                    "axis_edge_visible",
                    "rim_directions",
                    "edge_tick_direction",
                    "subdivisions_visible",
                    "frame_visible",
                    "mirror_axis",
                    "column_tops_visible",
                    "plot_visible",
                    "object_visible",
                    "tick_labels",
                    "tick_weight",
                    "tick_style",
                    "tick_white_out",
                    "log_minor_visible",
                    "label_visible",
                    "label_weight",
                    "label_backing",
                    "floating_connections_visible",
                )
                else None
            )
            _replace_sparse(
                record,
                offset,
                _encode(encoding, value, old),
                allow_resize=(start, end) in native_frames,
                # A graph layer is identified by its first three literal bytes.
                # Its next zero run can extend directly into the first X limit.
                prefix_size=3 if encoding in ("limits", "descending_limits") else 7,
            )
    for span, (gid, group) in point_colors.items():
        record = changes.get(span, memoryview(raw)[span[0] : span[1]])
        offset, inks = originbarcolors.point_colors(record, gid, requested)
        plain = opju.AUTO_COLOR
        # 两支墨色都回到自动、又没有隐藏，这条记录就什么也不改了；Origin 清除单点设色时
        # 连同它后面的样式对象整条删掉，照做。
        if (
            group
            and inks[:4] == plain == inks[-4:]
            and requested.get((gid, "visible"), True) is not False
        ):
            start, _, following = group
            changes[start - 2, following - 2] = b""
            continue
        record = edit_record(span)
        _replace_sparse(record, offset, inks, allow_resize=span in native_frames)
    for template, points in new_points.items():
        # 插在模板对象头的长度前缀之前：那一个字节不属于任何会被改写的记录。
        mark = template[0] - 3
        block = [raw[mark : mark + 1]]
        for (plot, row), (gid, colours) in sorted(points.items()):
            name = originbarcolors.point_identity(taken_names)
            taken_names.add(name)
            block.append(_new_point_record(raw, template, plot, row, gid, colours, name))
        changes[mark, mark + 1] = b"".join(block)
    # The inspector edits the range and the direction independently. Preserve its
    # displayed direction even if a range edit changes the ordering of stored endpoints.
    for axis in ("x", "y"):
        prop = "invert_" + axis
        field = fields.get(("axes:axis", prop))
        if field and field[0] in changes and ("axes_0", prop) in requested:
            directions[field] = requested["axes_0", prop]
    for (span, (off, reversed_rows), _), target in directions.items():
        if type(target) is not bool:
            raise OriginFormatError("Invalid native axis direction")
        record = edit_record(span)
        layer = sparse(record, 0, off + 31)
        if (opju.axis_reversed(layer, off) ^ reversed_rows) == target:
            continue
        dim = "x" if off == 15 else "y"
        elements = (hot_manifest or scaffold["manifest"])["elements"]
        if _preview_mirrors(scaffold["manifest"]["elements"], elements):
            at, part = off + 30, bytes([layer[off + 30] ^ 8])
        elif not _labels_stay_put(elements, dim):
            # Exchange the stored From and To. Origin's Reverse flag (byte 30, bit 8)
            # also mirrors which edge draws the other axis, which the preview does not.
            at, part = off, bytes(layer[off + 8 : off + 16]) + bytes(layer[off : off + 8])
        elif _axis_draws_anything(elements, "y" if dim == "x" else "x"):
            raise AxisReverseError(dim)
        else:
            at, part = off + 30, bytes([layer[off + 30] ^ 8])
        _replace_sparse(record, at, part, allow_resize=span in native_frames)
    _fix_tick_increments(raw, changes, fields, edit_record, native_frames)
    flipped = False
    ylim = fields.get(("axes:axis", "ylim"))
    if ylim and ylim[0] in changes:
        span, offset, _ = ylim

        def inverted(record):
            return opju.axis_reversed(sparse(record, 0, offset + 31), offset)

        flipped = inverted(changes[span]) != inverted(raw[span[0] : span[1]])
        if flipped:
            # Reversing Y exchanges the native brushes covering the same data.
            for span, offsets, encoding in fields.values():
                if encoding == "band_color" and (span, offsets) not in band_edits:
                    record = sparse(raw[span[0] : span[1]], 0, offsets[0] + 4)
                    band_edits[span, offsets] = opju.color(record, offsets[0])
    for (span, offsets), value in band_edits.items():
        if span not in changes:
            changes[span] = bytearray(raw[span[0] : span[1]])
        record = changes[span]
        for offset in offsets:
            if flipped:
                offset = (
                    origingroupstyle.FILL_ABOVE_CURVE
                    if offset == origingroupstyle.FILL_BELOW_CURVE
                    else origingroupstyle.FILL_BELOW_CURVE
                )
            old = sparse(record, 0, offset + 4)[offset:]
            _replace_sparse(
                record, offset, _encode("color", value, old), allow_resize=span in native_frames
            )

    def legend_labels(manifest):
        return {
            el["gid"]: field.get("value")
            for el in manifest["elements"]
            if el["gid"].startswith("axes_0.legend.texts_")
            for field in el["editable"]
            if field["prop"] == "text"
        }

    # Each layer owns its legend box even when the worksheet change is
    # assembled once for the entire project. Keep its original sample gap.
    if legend_box and (
        (
            (worksheet_changes or shared_worksheet_changed)
            and original_manifest
            and hot_manifest
            and legend_labels(original_manifest) != legend_labels(hot_manifest)
        )
        or any(
            (
                (
                    gid.startswith("axes_0.legend.texts_")
                    and prop in ("text", "fontfamily", "weight", "style")
                )
                or (
                    (
                        legend_box.font_scaled
                        or legend_box.font_relative_keys
                        or legend_box.rows_fill
                        # Only the top left corner is read: move it with the height.
                        or legend_box.stale_scale is not None
                    )
                    and gid == "axes_0.legend"
                    and prop
                    in (
                        "fontsize",
                        "labelspacing",
                        "frameon",
                        "ncol",
                        "columnspacing",
                        "title",
                        "title_fontsize",
                    )
                )
            )
            and canonical.get((gid, prop)) != value
            for (gid, prop), value in requested.items()
        )
    ):

        def legend_size(manifest):
            element = next(e for e in manifest["elements"] if e["gid"] == "axes_0.legend")
            width = element.get("legend_full_size", element["bbox"][2:])[0]
            return round(width * legend_box.page_width), legend_box.height_units(element)

        def write_edge(offset, value):
            if not -32768 <= value <= 32767:
                raise OriginFormatError("The legend exceeds the native page coordinate range")
            record = edit_record(span)
            _replace_sparse(
                record, offset, struct.pack("<h", value), allow_resize=span in native_frames
            )

        span = legend_box.record
        initial_width, initial_height = legend_size(scaffold["manifest"])
        target_width, target_height = legend_size(hot_manifest)
        delta = target_width - initial_width
        if delta:
            right_anchored = legend_box.anchor_corner == "upper right"
            width = legend_box.right - legend_box.left + delta
            # A worksheet formula can draw wider than its saved rectangle. fit_legend
            # uses zero symbol gap in that case. Keep that gap when the text shrinks.
            if (
                legend_box.font_scaled
                or legend_box.font_relative_keys
                or legend_box.rows_fill
                or canonical.get(("axes_0.legend", "handletextpad")) == 0
            ):
                width = target_width
            edge = legend_box.right - width if right_anchored else legend_box.left + width
            write_edge(3 if right_anchored else 7, edge)
        radial = fields.get(("axes_0.legend", "labelspacing"))
        if radial and radial[2] == "radial_legend_height":
            # The reader takes the spacing from the box itself, so the box is
            # computed from the spacing and not from the drawn height.
            size, spacing = (
                requested.get(key, canonical.get(key))
                for key in (("axes_0.legend", "fontsize"), ("axes_0.legend", "labelspacing"))
            )
            if (size, spacing) != (
                canonical.get(("axes_0.legend", "fontsize")),
                canonical.get(("axes_0.legend", "labelspacing")),
            ):
                initial_height = legend_box.bottom - legend_box.top
                target_height = originchart.radial_height_units(
                    size, spacing, radial[1], legend_box.unit_pt
                )
        dy = target_height - initial_height
        if dy:
            height = legend_box.bottom - legend_box.top
            # A box kept at an unapplied scale only places the corner: it moves by
            # the drawn change, whatever height it holds.
            if (
                canonical.get(("axes_0.legend", "labelspacing")) == 0
                and legend_box.stale_scale is None
            ):
                height = initial_height
            height += dy
            if legend_box.pitch_from_height:
                size = ("axes_0.legend", "fontsize")
                saved = legend_box.bottom - legend_box.top
                target_height += round(
                    (saved - initial_height)
                    * requested.get(size, canonical[size])
                    / canonical[size]
                )
            if legend_box.font_scaled or legend_box.font_relative_keys or legend_box.rows_fill:
                # A linked worksheet label can outgrow its cached rectangle. Keep
                # the live anchor displacement and store the new measured height.
                if legend_box.anchor_corner == "lower left":
                    edge = legend_box.bottom - target_height
                else:
                    edge = legend_box.top if legend_box.anchor_corner else legend_box.top - dy
                write_edge(9, edge + target_height)
                offset = 5
            elif legend_box.anchor_corner:
                edge, offset = legend_box.top + height, 9
            else:
                edge, offset = legend_box.bottom - height, 5
            write_edge(offset, edge)
            anchor = fields.get(("axes_0.legend", "loc_frac"))
            if (
                anchor
                and not legend_box.anchor_corner
                and canonical.get(("axes_0.legend", "loc_frac"))
                == requested.get(("axes_0.legend", "loc_frac"))
            ):
                # Origin stores the upper corner. The shared free legend keeps
                # its lower-left point as a change in typeface resizes the text.
                sx, sy, _, _ = anchor[1]
                record = changes[span]
                fx, fy = struct.unpack_from("<2d", sparse(record, 0, 35), 19)
                # A row box draws its margin, which follows the font size, inside the
                # stored corner: move that corner so the paint stays where it was.
                # The drawing holds that corner as it was read, so it is the frame
                # state of the source that decides, not the requested one.
                grown = _legend_margin(legend_box, canonical, "axes_0.legend") * (
                    requested.get(("axes_0.legend", "fontsize"), 0)
                    - canonical.get(("axes_0.legend", "fontsize"), 0)
                )
                fx -= grown * sx / (legend_box.page_width * legend_box.unit_pt)
                fy -= grown * sy / (legend_box.page_height * legend_box.unit_pt)
                if legend_box.stale_scale is None:
                    fy += (edge - legend_box.top) * sy / legend_box.page_height
                else:
                    # The reader adds the drawn height to this corner, unrounded.
                    before, after = (
                        element.get("legend_full_size", element["bbox"][2:])[1]
                        for manifest in (scaffold["manifest"], hot_manifest)
                        for element in manifest["elements"]
                        if element["gid"] == "axes_0.legend"
                    )
                    fy -= (after - before) * sy
                _replace_sparse(
                    record, 19, struct.pack("<2d", fx, fy), allow_resize=span in native_frames
                )
    anchor = ("axes_0.legend", "loc_anchor")
    if anchor in fields and canonical.get(anchor) != requested.get(anchor):
        move_legend_box(
            edit_record(fields[anchor][0]),
            legend_box,
            scaffold["manifest"],
            hot_manifest,
            resize=fields[anchor][0] in native_frames,
        )
    _place_notes(
        raw, requested, canonical, fields, scaffold, legend_styles, edit_record, native_frames
    )
    if viewport:
        # A named legend with a parent-relative anchor already moves with its
        # axes. Only a free (page-positioned) legend needs its fractions rebased.
        attached = set()
        for element in (hot_manifest or {}).get("elements", ()):
            if element["role"] == "legend":
                located = {
                    field["prop"] for field in element["editable"] if field.get("value") is not None
                }
                if "loc_anchor" in located and "loc_frac" not in located:
                    attached.add(element["gid"])
        for (gid, _), (span, control, encoding) in fields.items():
            if encoding == "scale_position":
                # A fixed scale stays on the page when its plot moves. Rebase
                # both fractions and lengths unless it has an explicit edit.
                if not control.page_anchor and not control.follows_layer:
                    scale_positions.setdefault(span, (control, None))
                continue
            if encoding == "layer_follow":
                _follow_layer(edit_record(span), *viewport, resize=span in native_frames)
                continue
            if encoding not in ("legend_anchor", "note_anchor"):
                continue
            if encoding == "legend_anchor" and gid in attached:
                continue
            original = memoryview(raw)[slice(*span)]
            if encoding == "note_anchor" and sparse(original, 0, 41)[40] & 3 == 1:
                continue  # This note already stores page-relative fractions.
            record = edit_record(span)
            _retain_page_anchor(record, *viewport, resize=span in native_frames)
    for ((start, end), encoding), replacements in text_changes.items():
        if encoding == "text":
            changes[start, end] = _rewrite_text(
                raw[start:end],
                replacements,
                text_formats.get((start, end)),
                legend_corner=legend_corners.get((start, end)),
                font_code=legend_fonts.get((start, end)),
                base_size=text_sizes.get((start, end)),
                caption_styles=caption_styles.get((start, end)),
                legend_style=legend_styles.get((start, end)),
                legend_columns=legend_columns.get((start, end)),
                legend_heading=headings.get((start, end)),
                as_characters=plain_spans.get((start, end), ()),
                literal=literal_spans.get((start, end), ()),
            )
        else:
            packet, capacity = _rewrite_indexed_text(raw[start:end], replacements)
            changes[start, end] = packet
            a, z = indexed_headers[start, end]
            header = bytearray(raw[a:z])
            _replace_sparse(header, 35, struct.pack("<I", capacity))
            changes[a, z] = header
    for span, (placement, value) in scale_positions.items():
        if span not in native_frames:
            raise OriginFormatError("Unresolved colour scale header frame")
        _write_scale_position(
            raw,
            changes,
            span,
            placement,
            value,
            viewport[1] if viewport else None,
            object_styles,
            scale_pens,
        )
    for (begin, end), offset in marks_only:
        # After the field loop, which switches a whole axis off with its line.
        record = edit_record((begin, end))
        if not sparse(record, 0, offset + 1)[offset]:
            _replace_sparse(record, offset, bytes([64]), allow_resize=True)
    for (begin, end), offset in mirror_bits:
        record = edit_record((begin, end))
        old = sparse(record, 0, offset + 1)[offset]
        value = old | 64 if mirror_bits[(begin, end), offset] else old & ~64
        _replace_sparse(record, offset, bytes([value]), allow_resize=True, prefix_size=7)
    for (_, begin, end), (_, source_begin, source_end) in own_axes:
        # The edge keeps the pen it was drawn with, which belongs to the axis it copied.
        pen = sparse(edit_record((source_begin, source_end)), 0, 366)
        record = edit_record((begin, end))
        _replace_sparse(record, 38, bytes([64]), allow_resize=True)
        _replace_sparse(record, 21, pen[21:23], allow_resize=True)
        _replace_sparse(record, 362, pen[362:366], allow_resize=True)
    for span, frame in native_frames.items():
        if span in changes and len(changes[span]) != span[1] - span[0]:
            packet = changes.pop(span)
            changes[frame] = b"\x80" + _varbytes(len(packet)) + packet
    for table, (palette, props) in palette_changes.items():
        changes[table.span] = _rewrite_palette(raw, table, palette, props)
    for start, end in (
        object_styles.keys()
        | scale_intervals.keys()
        | scale_pens.keys()
        | scale_labels.keys()
        | scale_titles.keys()
        | depth_intervals.keys()
        | camera_edits.keys()
        | camera_titles.keys()
        | camera_grids.keys()
        | camera_ticks.keys()
        | component_edits.keys()
        | ordinate_edits.keys()
    ):
        edits_by_offset = object_styles.get((start, end), {})
        view = camera_edits.get((start, end))
        titles = camera_titles.get((start, end))
        ordinate = ordinate_edits.get((start, end))
        grid = camera_grids.get((start, end))
        ticks = camera_ticks.get((start, end), {})
        depth_gids = depth_intervals.get((start, end), {})
        limit = (
            originspatial.CAMERA_LIMIT
            if view or titles or ordinate or grid or ticks or depth_gids
            else 8192
        )
        obj = bytearray(opju.lz4_object(raw, start, end, limit=limit))
        for offset, (encoding, value) in component_edits.get((start, end), {}).items():
            mode = "step" if encoding == "component_step" else "subdivisions_visible"
            data = _encode(mode, value, obj[offset : offset + 1])
            obj[offset : offset + len(data)] = data
        if view:
            originspatial.write_view(obj, view)
        # Only the fixed camera prefix precedes these source-relative frames.
        # Grid, scale and title writers re-read their offsets from the resized object.
        for slot in sorted(ticks, key=lambda s: s.frame, reverse=True):
            slot.write(obj, ticks[slot])
        if grid:
            originspatialtitles.write_grid(obj, grid)
        if ordinate:
            originspatialtitles.write_ordinate(obj, ordinate)
        for dim, depth_gid in depth_gids.items():
            originspatial.write_depth_interval(
                obj,
                dim,
                requested[depth_gid, "major_step"],
                _subdivisions(requested, depth_gid, major_intervals)[0],
            )
        if titles:
            originspatialtitles.write(obj, titles, plain_titles.get((start, end), ()))
        for offset, (prop, value) in edits_by_offset.items():
            if prop == "visible" and type(value) is bool:
                encoded = bytes([obj[offset] | 4 if value else obj[offset] & ~4])
            elif prop == "markerfacecolor" and value == "none":
                encoded = bytes.fromhex("fcffffff")
            elif prop == "tick_fontsize":
                encoded = _encode("integer_points", value, None)
            elif prop == "strip_percent":
                encoded = struct.pack("<H", value)
            elif prop == "extend":
                originscaleaxis.set_extensions(obj, value)
                continue
            elif prop == "outline_visible" and type(value) is bool:
                bit = originscaleaxis.OUTLINE
                encoded = bytes([obj[offset] | bit if value else obj[offset] & ~bit])
            elif prop in ("linewidth", "outline_width"):
                if prop == "outline_width" and value == 0:
                    raise OriginFormatError(
                        "Origin draws a hairline at zero width. Hide the outline to remove it."
                    )
                encoded = _encode("points", value, None) + bytes(2)
            elif prop == "markersize":
                encoded = _encode("points", value, None)
            else:
                encoded = _encode("color", value, obj[offset : offset + 4])
            obj[offset : offset + len(encoded)] = encoded
        for prop, value in scale_labels.get((start, end), {}).items():
            if prop == "fontfamily":
                pos = originscaleaxis.LABEL_FONT
                code = _encode("font_family", value, None)
                obj[pos : pos + 2], obj[pos + 6 : pos + 8] = code[:2], code[2:]
            elif prop == "color":
                pos = originscaleaxis.LABEL_INK
                obj[pos : pos + 4] = opju.color_bytes(value, obj[pos : pos + 4])
            else:
                pos = originscaleaxis.LABEL_FLAGS
                obj[pos : pos + 1] = _encode("tick_" + prop, value, obj[pos : pos + 1])
        if (start, end) in scale_pens:
            edges, pen = scale_pens[start, end]
            originscaleaxis.write_edges(obj, edges, pen)
        if (start, end) in scale_intervals:
            # The step precedes both pens and may change its encoded length.
            interval, palette = scale_intervals[start, end]
            interval.write(obj, palette["levels"], palette["ticks"])
        if (start, end) in scale_titles:
            # Rewrite the root last: its length changes the offsets of both edges.
            title, edits = scale_titles[start, end]
            title.write(obj, edits)
        changes[start, end] = opju.encode_lz4_object(obj)
    for drawing, style in drawings.items():
        drawing.write(raw, changes, columns, style, _encode, replace_header_fields)
    # Width is in the fixed prefix of the same settings frame as the swatches.
    for span, (offset, width) in network_widths.items():
        packet = _framed_packet(raw, changes, span, "Incomplete network settings frame")
        _replace_sparse(packet, offset, struct.pack("<f", width), allow_resize=True, prefix_size=0)
        changes[span] = _varbytes(len(packet)) + packet
    if style_updates or mean_edits or stroke_edits:
        span, packet = cartesian.write(
            raw, style_updates, _varbytes, mean_edits=mean_edits, stroke_edits=stroke_edits
        )
        changes[span] = packet
    if new_labels:
        label_insertions.append(new_labels)
    return changes, group_slots
