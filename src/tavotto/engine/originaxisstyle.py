"""Preserve per-edge tick pens in a graph layer's Cartesian property object."""

import math
import re
import struct
from dataclasses import dataclass, field, replace
from decimal import Decimal

from . import opju, originreference, origintext
from .patchspec import SourcePatch, make_patch

# These fields share a varint encoding. The display block and counted formatter
# have separate decoders. Preserve the entire suffix at the first unknown type.
_FIELDS = {"minor_length": 28, "major": 173, "minor": 174}
_SCALARS = frozenset((28, 120, 152, 158, 165, 171, 172, 173, 174))
# The option word of one edge. Its _LINE_SHOWN bit is the dialog's Line > Show:
# clear while the line is hidden and the tick marks stay. An absent word shows
# the line. The word is stored ahead of field 120 although its bit is higher,
# and a record with a tick display block keeps it inside that block.
_LINE = 175
_LINE_SHOWN = 0x400000


def _stored_order(bit):
    return 119.5 if bit == _LINE else bit


AUTO = 65535
INHERITED_INK = b"\xf7\xff\xff\xff"

# Font flags in the expanded near/far tick-label record. The same byte also
# belongs to other text attributes. Change only the bit owned by the edit.
TICK_FACE_OFFSET = 26
TICK_FACE = {"weight": (8, "bold"), "style": (2, "italic")}
TICK_WHITE_OUT = 0x20


def point_field(offset, scale, encoding):
    """Keep the native point encoding together with its page-unit conversion."""
    if scale == 1:
        return offset, encoding
    return (offset, scale, encoding), "scaled_points"


def scaled_curve_pen(field, scale):
    return (
        field is not None
        and field[2] in ("scaled_points", "shared_scaled_points")
        and field[1][1:] == (scale, "points")
    )


def grid_pen(record, scale, *, visibility_mask=0xFF):
    grid = opju.sparse(record, 0, 39)
    visible = bool(grid[38] & visibility_mask)
    try:
        color = opju.color(opju.sparse(record, 0, 366), 362)
        if grid[18] >= len(opju.LINESTYLES):
            raise opju.OriginFormatError("Unsupported native grid line style")
    except opju.OriginFormatError:
        if visible:
            raise
        return None
    return dict(
        visible=visible,
        color=color,
        linestyle=opju.LINESTYLES[grid[18]],
        linewidth=opju.uint16(grid, 21) / 500 * scale,
    )


def grid_dash_pen(unit):
    """Flat-ended dash lengths on the saved page's integer drawing grid."""
    return dict(
        capstyle="butt",
        unit_pt=unit,
        patterns={"--": [5.5, 5], ":": [1.75, 4.5], "-.": [6.5, 2.5, 1.75, 2.5]},
    )


def mean_line_dash_pen(unit):
    """Mean reference lines repeat a shorter dash than curves and grids do."""
    pen = grid_dash_pen(unit)
    pen["patterns"]["--"] = [4.5, 4.5]
    return pen


def scaled_font_preview(fields, defaults, archived, edits):
    """Restore unedited nominal defaults and snap new edits in native units."""

    def sizes(patches):
        return {p["gid"]: p["value"] for p in patches if p["prop"] == "fontsize"}

    native, before, requested = map(sizes, (defaults, archived, edits))
    # Before layer scaling, a panel could display the renderer's fallback
    # family without ever binding the native inherited face. Never replace
    # a family that the user or the archived source has already selected.
    families = {p["gid"] for p in (*archived, *edits) if p["prop"] == "fontfamily"}
    inherited = {
        p["gid"]: p
        for p in defaults
        if p["prop"] == "fontfamily" and p["value"] == origintext.INHERITED_FAMILY
    }
    updates = []
    # Old projects used the Y size for depth labels as well. When the
    # displayed value differs from the native Z size, offer that same size
    # as an independent Z edit before saving the copy.
    for gid in native.keys() - requested.keys():
        if not gid.endswith(".zticks"):
            continue
        field = fields.get((gid, "fontsize"))
        y_size = requested.get(gid.removesuffix(".zticks") + ".yticks")
        if field and field[2] == "spatial_tick" and y_size is not None and y_size != native[gid]:
            updates.append(make_patch(gid, "fontsize", field[1].nearest(y_size)))
    for gid, value in requested.items():
        if gid not in native or not gid.endswith(
            (".xticks", ".yticks", ".zticks", ".xlabel", ".ylabel")
        ):
            continue
        field = fields.get((gid, "fontsize"))
        if field is None:
            continue
        _, control, encoding = field
        if encoding == "paired_tick":
            _, control, encoding = control
        if encoding == "spatial_tick":
            nearest = control.nearest(value)
            if value != nearest:
                updates.append(make_patch(gid, "fontsize", nearest))
            continue
        if encoding == "scaled_points" and control[2] == "integer_points":
            scale, units = control[1], 1
        elif encoding == "text_format" and control is not None:
            scale, units = control, 100
        elif encoding == "integer_points":
            scale, units = 1, 1  # 工程里只存整数磅，小数写进去重读就对不上。
        else:
            continue
        if scale == 1 and encoding != "integer_points":
            continue
        # 补绑默认字体只为缩放过的图层；1 倍图层不补，只改别的项时不该冒出预览。
        if (
            encoding != "integer_points"
            and gid.endswith((".xticks", ".yticks"))
            and gid in inherited
            and gid not in families
        ):
            updates.append(SourcePatch(inherited[gid]))
        if value == native[gid]:
            continue
        if value == before.get(gid) and math.isclose(value * scale, native[gid], rel_tol=1e-12):
            # The untouched nominal default: give back what the file reads as.
            if not math.isclose(value, native[gid], rel_tol=1e-12):
                updates.append(SourcePatch(make_patch(gid, "fontsize", native[gid])))
            continue
        nominal = max(1, math.floor(value / scale * units + 0.5)) / units
        result = origintext.page_points(nominal, scale)
        if not math.isclose(value, result, rel_tol=1e-12):
            updates.append(make_patch(gid, "fontsize", result))
    return updates


def missing_tick_inks(native, *saved):
    """Find new native paint bindings absent from the given archived axes."""
    marks = {
        key: group["color"]
        for key, group in native.get("tick_marks", {}).items()
        if "color" in group
        and all(
            key in axis.get("tick_marks", {}) and "color" not in axis["tick_marks"][key]
            for axis in saved
        )
    }
    labels = {
        dim: side
        for dim, side in native.get("tick_label_spines", {}).items()
        if all(dim not in axis.get("tick_label_spines", {}) for axis in saved)
    }
    return marks, labels


def missing_bottom_anchor(native, *saved):
    """Only upgrade panels that never specified a bottom tick placement."""
    pad = native.get("tick_label_pad", {}).get("x")
    if (
        isinstance(pad, dict)
        and pad.get("anchor") == "auto"
        and all("x" not in axis.get("tick_label_pad", {}) for axis in saved)
    ):
        return pad
    return None


def _axis_layer(axis, layout):
    for layer in layout.get("layers", ()):
        if axis["id"].startswith(layer["prefix"]):
            return layer
    return {}


def _axis_layout(axis, layout):
    return _axis_layer(axis, layout).get("layout", layout)


def missing_tick_groups(axes, layout):
    return [
        index
        for index, axis in enumerate(axes)
        if "tick_marks" not in axis and _axis_layout(axis, layout).get("tick_mark_frames")
    ]


def restore_tick_groups(restored, native, missing, manifest):
    """Add the original scale bindings, keeping each displayed minor length fixed."""
    owners = set()
    for index in missing:
        axis = native[index]
        if "tick_geometry" not in axis:
            continue
        for key in ("tick_marks", "tick_geometry", "minor_tick_length_ratio", "tick_label_spines"):
            if key in axis:
                restored[index][key] = axis[key]
        for dim in ("x", "y"):
            if dim + "_minor" in axis["tick_marks"]:
                owners.add(f"axes_{index}.{dim}ticks")
    return [
        make_patch(element["gid"], "minor_length", field["value"])
        for element in manifest["elements"]
        if element["gid"] in owners
        for field in element["editable"]
        if field["prop"] == "minor_length" and "value" in field
    ]


def cartesian_scales(axes, layout):
    scales = {}
    for i, axis in enumerate(axes):
        layer = _axis_layer(axis, layout)
        if factor := layer.get("layout", layout).get("cartesian_scale"):
            scales[f"axes_{i}"] = factor
            # Child rulers are numbered after the figure axes on composite pages.
            for j in range(len(axis.get("secondary_ticks", ()))):
                child = f"axes_{j + 1}"
                scales[layer.get("owners", {}).get(child, child)] = factor
    return scales


def restore_page_points(live, modern, scales, archived, edits, defaults):
    """Replace former nominal defaults only after the old source model matched."""
    previous, current = (
        {(p["gid"], p["prop"]): p["value"] for p in patches} for patches in (archived, edits)
    )
    axes = list(live)
    for i, (axis, native) in enumerate(zip(live, modern, strict=True)):
        if f"axes_{i}" not in scales:
            continue
        restored = restore_tick_styles(axis, native)
        # These defaults live in the source model. User edits on top of them
        # are separate overrides and must stay in physical page units.
        for key in ("gridlines", "tick_marks", "tick_geometry"):
            if key in native and key in axis:
                restored[key] = native[key]
        axes[i] = restored
    extra = []
    for patch in defaults:
        gid, prop, value = patch["gid"], patch["prop"], patch["value"]
        owner, _, role = gid.partition(".")
        if owner not in scales or (gid, prop) not in previous:
            continue
        if not (
            (not role and prop.startswith("spine_") and prop.endswith("_linewidth"))
            or (
                role in ("xticks", "yticks")
                and prop in ("length", "minor_length", "width", "minor_width")
            )
            or (role in ("xticks", "yticks", "xlabel", "ylabel") and prop == "fontsize")
        ):
            continue
        old = previous[gid, prop]
        if current.get((gid, prop)) == old and old != value:
            extra.append(patch)
    return axes, extra


def _tick_records(axis, layout):
    cartesian = _axis_layout(axis, layout).get("cartesian")
    return cartesian.edges if cartesian else {}


def shared_pen_preview(axes, layout, facts, before, after, recorded):
    """Tick widths the saved file will draw after an axis line was made thicker or thinner.

    A native tick pen set to automatic is the axis line's pen. Panels imported
    before that link was read keep their tick width when the line changes, while
    Origin changes both. ``before`` and ``after`` are the manifests of the panel
    as imported and as edited; ``recorded`` holds the settings the panel already
    carries, which the save writes on their own.
    """

    def shown(manifest):
        return {
            (element["gid"], field["prop"]): field.get("value")
            for element in manifest["elements"]
            for field in element["editable"]
        }

    old, new = shown(before), shown(after)
    patches = []
    for index, axis in enumerate(axes):
        owner = f"axes_{index}"
        edges = _tick_records(axis, layout)
        source = facts if index == 0 else facts.get("axes", {}).get(axis["id"], {})
        marks = source.get("tick_marks", {})
        for dim, near, far in (("x", "bottom", "top"), ("y", "left", "right")):
            for level, prop in (("major", "width"), ("minor", "minor_width")):
                key = (f"{owner}.{dim}ticks", prop)
                drawn = marks.get(f"{dim}_{level}")
                if not drawn or key in recorded or key not in new:
                    continue
                side = "near" if drawn["near"] or not drawn["far"] else "far"
                edge = edges.get((dim, side))
                if edge is None or edge.value(level) != AUTO:
                    continue
                line = (owner, f"spine_{near if side == 'near' else far}_linewidth")
                width = new.get(line)
                if width is None or width == old.get(line) or new[key] == width:
                    continue
                patches.append({"gid": key[0], "prop": prop, "value": width})
    return patches


def missing_axis_styles(native, *saved):
    return {
        key
        for key in ("tick_geometry", "spine_fill_links")
        if key in native and all(key not in axis and axis.get("tick_marks") for axis in saved)
    }


def needs_tick_preview(native, live, layout):
    if missing_axis_styles(native, live):
        return True
    marks, labels = missing_tick_inks(native, live)
    if labels or not marks:
        return bool(labels)
    edges = _tick_records(native, layout)
    for name, color in marks.items():
        dim, level = name.split("_")
        group = live["tick_marks"][name]
        edge = edges.get((dim, "far" if group["far"] else "near"))
        # Panels that lacked both fields behind a formatter already
        # preserve their displayed defaults through the measured pens.
        # Replacing those defaults in a preview would change old widths.
        if not (
            color == "spine"
            and "width" not in group
            and isinstance(edge, Edge)
            and edge.formatted_pen(level)
        ):
            return True
    return False


def archived_tick_widths(axis, archived, layout):
    """Older axes can have known tick widths on one edge and implicit widths on another."""
    groups = axis.get("tick_marks", {})
    previous = archived.get("tick_marks", {})
    missing = [
        name
        for name, mark in groups.items()
        if "width" in mark and name in previous and "width" not in previous[name]
    ]
    if not missing:
        return axis
    edges = _tick_records(axis, layout)
    if not edges:
        return axis
    groups = dict(groups)
    ratios = dict(axis.get("minor_tick_length_ratio", {}))
    for name in missing:
        dim, level = name.split("_")
        sides = [side for side in ("near", "far") if groups[name][side]] or ["near"]
        for side in sides:
            edge = edges.get((dim, side))
            if not isinstance(edge, Edge):
                continue
            # A previously opaque display or formatter could hide explicit
            # widths. Compact records could also hide the automatic pens.
            if edge.compact or edge.formatted_pen(level):
                groups[name] = {k: v for k, v in groups[name].items() if k != "width"}
                if (
                    edge.compact
                    and level == "minor"
                    and dim not in archived.get("minor_tick_length_ratio", {})
                ):
                    ratios.pop(dim, None)
                break
    restored = {**axis, "tick_marks": groups}
    if ratios:
        restored["minor_tick_length_ratio"] = ratios
    else:
        restored.pop("minor_tick_length_ratio", None)
    return restored


def restore_tick_styles(live, native):
    """Merge previously unbound pen defaults into an editable layout preview."""
    inks, labels = missing_tick_inks(native, live)
    # A shared axis can expose only widths on one dimension. Upgrading
    # the other dimension alone would leave a half-upgraded binding.
    marks = inks.keys() | {
        group
        for group, mark in live.get("tick_marks", {}).items()
        if "width" not in mark and "width" in native.get("tick_marks", {}).get(group, {})
    }
    restored = dict(live)
    for key in missing_axis_styles(native, live):
        restored[key] = native[key]
    if marks:
        restored["tick_marks"] = {
            group: {**native["tick_marks"][group], **mark} if group in marks else mark
            for group, mark in live["tick_marks"].items()
        }
        ratios = {
            dim: ratio
            for dim, ratio in native.get("minor_tick_length_ratio", {}).items()
            if dim + "_minor" in marks
        }
        if ratios:
            restored["minor_tick_length_ratio"] = {
                **ratios,
                **live.get("minor_tick_length_ratio", {}),
            }
        if "zero_lines" in native and "zero_lines" not in live:
            restored["zero_lines"] = native["zero_lines"]
    if labels:
        restored["tick_label_spines"] = {**live.get("tick_label_spines", {}), **labels}
    if pad := missing_bottom_anchor(native, live):
        restored["tick_label_pad"] = {**live.get("tick_label_pad", {}), "x": pad}
    return restored


def tick_rotation(label):
    angle = struct.unpack_from("<h", label, 19)[0]
    # The unset numeric-label angle draws horizontally in Viewer, even with
    # crowded labels. Explicit angles use signed tenths of a degree.
    return 0 if angle == -12345 and label[37] & 15 == 0 else angle / 10


def tick_face(row):
    flags = row[TICK_FACE_OFFSET]
    return {prop: name for prop, (bit, name) in TICK_FACE.items() if flags & bit}


# 图层菜单加出来的图层（“Top X”“Right Y”）把坐标轴对话框整页存下来：没有特殊刻度、
# 轴线显示，中间这段对所有样本逐字节相同，其后依次是主、次刻度的墨色和笔宽。
_DIALOG_FIELDS = (120, 126, 137, 141, 142, 144, 154, 158, 162, 163, 165, 171, 172, 173, 174)
_DIALOG_LEAD = bytes.fromhex("00 80808002 00 01 14 8f0e fcffffff0f 00 00 00")


def _dialog_ticks(edge):
    """Tick pens and inks of a full dialog record, or nothing for any other layout."""
    if edge.version != b"\x0d\x04" or edge.first_opaque != 91 or edge.independent_scale:
        return {}
    fields = tuple(bit for bit in opju.property_bits(edge.membership) if bit >= 91)
    if fields[: 1 + len(_DIALOG_FIELDS)] != (91, *_DIALOG_FIELDS):
        return {}
    if not edge.suffix.startswith(_DIALOG_LEAD):
        return {}
    values, at = [], len(_DIALOG_LEAD)
    for _ in range(4):
        value, at = opju.varint(edge.suffix, at)
        values.append(value)
    inks, pens = values[:2], values[2:]
    if max(inks) > 0xFFFFFFFF or max(pens) > AUTO:
        return {}
    return {
        level: (pen, ink.to_bytes(4, "little"))
        for level, pen, ink in zip(("major", "minor"), pens, inks, strict=True)
    }


def log_minor_labels(edge, subs):
    """Resolve the counted, one-based subdivision numbers on a numeric edge."""
    if not isinstance(edge, Edge) or edge.version != b"\x0d\x04" or edge.first_opaque != 91:
        return None
    bits = opju.property_bits(edge.membership)
    if tuple(bit for bit in bits if bit >= 91) != (91, 120, 163, 165, 176):
        return None
    # The first two zeros are the special tick count and display options.
    # The two trailing zeros belong to the next two edge properties.
    packet = edge.suffix
    if len(packet) < 6 or packet[:2] != b"\0\0" or packet[-2:] != b"\0\0":
        raise opju.OriginFormatError("Unknown log tick label settings")
    count, p = opju.varint(packet, 2)
    if not 1 <= count <= len(subs):
        raise opju.OriginFormatError("Invalid log tick label count")
    selected = []
    for _ in range(count):
        i, p = opju.varint(packet, p)
        if not 1 <= i <= len(subs) or (selected and subs[i - 1] <= selected[-1]):
            raise opju.OriginFormatError("Invalid log tick label index")
        selected.append(subs[i - 1])
    if p != len(packet) - 2:
        raise opju.OriginFormatError("Incomplete log tick label list")
    return selected


def tick_divisor(raw, text):
    """Read only literal products/ratios. Keep decimal commas portable on export."""
    if len(text) > 128:
        raise opju.OriginFormatError("Oversized tick divisor")
    if text.strip() == b"0":  # Zero disables the native division.
        return 1.0, text
    comma = raw[:8] == b"CPYUA 4," and b"." not in text
    parts = re.split(rb"([*/])", text)
    result = 1.0
    for i in range(0, len(parts), 2):
        term = parts[i].strip()
        if comma:
            term = term.replace(b",", b".")
        if not re.fullmatch(rb"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?", term):
            raise opju.OriginFormatError("Unsupported tick divisor expression")
        value = float(term)
        if not value or not math.isfinite(value):
            raise opju.OriginFormatError("Invalid tick divisor")
        result = result / value if i and parts[i - 1] == b"/" else result * value
        if not math.isfinite(result) or not result:
            raise opju.OriginFormatError("Invalid tick divisor")
        if b"," in parts[i]:
            # An integer mantissa has no locale-dependent decimal separator.
            sign, digits, exponent = Decimal(term.decode("ascii")).as_tuple()
            mantissa = "".join(map(str, digits))
            parts[i] = f"{'-' if sign else ''}{mantissa}e{exponent}".encode("ascii")
    return result, b"".join(parts)


def label_factors(raw, dim, visible, split, divisors, layout):
    """Match the divisor to the same physical edge as the numeric format."""
    # Independent labels share tick positions. A hidden primary edge still
    # owns its formatter when the user turns it back on.
    sides = (b"OB", b"OT") if dim == "x" else (b"OL", b"OR")
    shown = (True, True) if split else visible
    if not any(shown):
        shown = (True, False)
    values = {}
    for far, name in enumerate(sides):
        if not shown[far]:
            continue
        key = ("top" if dim == "x" else "right") if split and far else dim
        factor = 1
        if name in divisors:
            text, span, padding = divisors[name]
            factor, portable = tick_divisor(raw, text)
            if layout is not None and portable != text:
                # Keep any bytes after the terminator at their original offsets.
                payload = bytearray(text + padding)
                if len(portable) >= len(payload) or any(payload[len(text) : len(portable) + 1]):
                    raise opju.OriginFormatError(
                        "Portable tick divisor exceeds its native capacity"
                    )
                payload[: max(len(text), len(portable))] = portable.ljust(len(text), b"\0")
                layout.setdefault("divisor_records", {})[span] = bytes(payload)
        if values.setdefault(key, factor) != factor:
            raise opju.OriginFormatError("Different tick divisors on mirrored edges")
    return {key: value for key, value in values.items() if value != 1}


def tick_formats(logarithmic):
    """Numeric display modes representable by the shared major tick formatter."""
    modes = {(0, None): "decimal"}
    if logarithmic:
        # Scientific display on a decade axis labels each major tick as 10^n.
        modes[0x10, None] = "power"
    modes.update({(0x80, n): f"%.{n}f" for n in range(4)})
    return modes


def fixed_tick_places(fmt):
    """Decimal count shared by native label edges and projected numeric axes."""
    places = next((n for (_, n), name in tick_formats(False).items() if name == fmt), None)
    if places is None:
        raise opju.OriginFormatError("Unsupported fixed decimal tick format")
    return places


def numeric_edge(raw, frame, *, include_hidden=False):
    """Read an independent decimal tick label record with no worksheet label source."""
    span = frame[1:]
    row = opju.sparse(memoryview(raw)[slice(*span)], 0, 366, minimum=80)
    if len(row) < 366 or (not include_hidden and not row[38] & 64) or opju.uint16(row, 35):
        return None
    fmt = tick_formats(False).get((row[37], row[38] & 63 if row[37] == 0x80 else None))
    if fmt is None:
        return None
    return row, fmt


def tick_format_fields(raw, frames, logarithmic):
    """Resolve the formatting records used by the visible sides of one axis."""
    sides = [
        (frame[1:], opju.sparse(memoryview(raw)[frame[1] : frame[2]], 0, 39))
        for frame in (frames[2], frames[4])
    ]
    owners = [side for side in sides if side[1][38] & 64] or sides[:1]
    modes = tick_formats(logarithmic)
    formats = {modes.get((row[37], row[38] & 63 if row[37] == 0x80 else None)) for _, row in owners}
    if len(formats) == 1 and None not in formats:
        return formats.pop(), [span for span, _ in owners]
    return None


@dataclass
class OppositeScale:
    minimum: float
    maximum: float
    increment: float
    minor_count: int


@dataclass
class TickLabelRow:
    spec: dict
    font_scale: float
    category_size: float
    format_frame: int
    format_body: int
    format_end: int
    child_frame: int
    child_body: int
    font_start: int
    font_end: int

    def write_category_size(self, display, value):
        units = round(value * 20)
        if not 1 <= units <= 65535 or not math.isclose(value * 20, units):
            raise opju.OriginFormatError("Category font size requires native twentieths of a point")
        size, _ = opju.varint(display, self.child_frame)
        end = self.child_body + size
        child = (
            display[self.child_body : self.font_start]
            + opju.encode_varint(units)
            + display[self.font_end : end]
        )
        return display[: self.child_frame] + opju.encode_varint(len(child)) + child + display[end:]


@dataclass(frozen=True)
class NamedTick:
    value: float
    label: str
    frame: int
    end: int


@dataclass
class Edge:
    start: int
    end: int
    membership: bytes
    scalars: dict
    first_opaque: int
    suffix: bytes
    independent_scale: OppositeScale | None = None
    label_row: TickLabelRow | None = None
    named_ticks: tuple[NamedTick, ...] = ()
    ink_offsets: dict[str, tuple[int, int, int]] = field(default_factory=dict)
    version: bytes = b"\x0d\x04"
    compact: bool = False
    # Pens and inks read from a full dialog record. They are not editable there.
    stored_ticks: dict[str, tuple[int, bytes]] = field(default_factory=dict)

    def tick_ink(self, level):
        if level in self.stored_ticks:
            return self.stored_ticks[level][1]
        if level not in self.ink_offsets:
            return None
        bit, start, end = self.ink_offsets[level]
        if bit not in self.scalars:
            return INHERITED_INK
        return opju.varint(self.scalars[bit][start:end], 0)[0].to_bytes(4, "little")

    def _line_word(self):
        """Return (field, start, end, word) for the stored option word."""
        if 91 not in self.scalars:
            packet = self.scalars.get(_LINE)
            if packet is None:
                return None
            return _LINE, 0, len(packet), opju.varint(packet, 0)[0]
        packet = self.scalars[91]
        count, pos = opju.varint(packet, 0)
        for _ in range(count):
            length, text = opju.varint(packet, pos + 9)
            pos = text + length
        word, end = opju.varint(packet, pos)
        return 91, pos, end, word

    @property
    def line_editable(self):
        """Whether the option word's place in this record is established."""
        if self.independent_scale is not None:
            return False
        if 91 in self.scalars:
            return (
                not self.compact
                and self.first_opaque > _LINE
                and _LINE in opju.property_bits(self.membership)
            )
        return _LINE in self.scalars or self.first_opaque > _LINE

    @property
    def line_unknown(self):
        """An option word is saved, at a place this layout does not establish.

        An axis with its own scale is left out: no sample establishes where the
        word sits there, and it is nearly always a plain shown line.
        """
        return (
            self.independent_scale is None
            and not self.stored_ticks  # That layout states a shown line.
            and not self.line_editable
            and _LINE in opju.property_bits(self.membership)
        )

    @property
    def line_hidden(self):
        word = self._line_word() if self.line_editable else None
        return word is not None and not word[3] & _LINE_SHOWN

    def formatted_pen(self, level):
        return (91 in self.scalars or 114 in self.scalars) and _FIELDS[level] in self.scalars

    def tick_color(self, level):
        ink = self.tick_ink(level)
        if ink is None:
            return None
        return "spine" if ink == INHERITED_INK else opju.color(ink, 0)

    def value(self, prop):
        bit = _FIELDS[prop]
        if bit // 8 >= len(self.membership) or not self.membership[bit // 8] & (1 << (bit % 8)):
            return AUTO
        if prop in self.stored_ticks:
            return self.stored_ticks[prop][0]
        if bit >= self.first_opaque:
            return None
        return opju.varint(self.scalars[bit], 0)[0]

    def hidden_bound_labels(self):
        # The tick display starts with a counted list. 0x10 and 0x11 suppress
        # the label at the scale start/end; literal named ticks use 0x23.
        display = self.data_from(91)
        if not display or display[0] not in (1, 2):
            return ()
        count = display[0]
        selectors = display[1 : 1 + count]
        if selectors not in (b"\x10", b"\x11", b"\x10\x11") or display[
            1 + count : 5 + count
        ] != bytes.fromhex("00 c0 01 00"):
            return ()
        return tuple("lower" if item == 16 else "upper" for item in selectors)

    def data_from(self, bit):
        """Original encoded properties starting at a decoded boundary or the opaque tail."""
        if bit == self.first_opaque:
            return self.suffix
        if bit not in self.scalars:
            return None
        return b"".join(raw for key, raw in self.scalars.items() if key >= bit) + self.suffix

    def panel_fill(self):
        """Bound the strip fill within the opaque suffix, leaving unrelated pens intact."""
        if self.first_opaque != 141:
            raise opju.OriginFormatError("Unresolved panel strip style")
        fields = [bit for bit in opju.property_bits(self.membership) if 141 <= bit <= 158]
        if fields != [141, 142, 154, 158]:
            raise opju.OriginFormatError("Unsupported panel strip fields")
        start = 0
        for expected in (0, 1, 779):
            value, start = opju.varint(self.suffix, start)
            if value != expected:
                raise opju.OriginFormatError("Unsupported panel strip rules")
        fill, stop = opju.varint(self.suffix, start)
        if fill > 0xFFFFFFFF:
            raise opju.OriginFormatError("Unsupported panel strip fill")
        return start, stop, struct.pack("<I", fill)

    def replace(self, updates, varbytes):
        scalars = self.scalars.copy()
        mask = bytearray(self.membership)
        # A compact axis can end at the last used field. Grow its bitmap
        # only when the edit actually adds a pen beyond the original end.
        if updates.keys() & {"tick_inks", "major", "minor"}:
            mask = mask.ljust(_FIELDS["minor"] // 8 + 1, b"\0")
        if inks := updates.get("tick_inks"):
            # Replace the later ink first if both belong to the same packed field.
            for level, value in sorted(
                inks.items(), key=lambda item: self.ink_offsets[item[0]], reverse=True
            ):
                bit, start, end = self.ink_offsets[level]
                packet = scalars.get(bit, b"")
                mask[bit // 8] |= 1 << (bit % 8)
                scalars[bit] = (
                    packet[:start] + varbytes(int.from_bytes(value, "little")) + packet[end:]
                )
        # Both rows share one packet. Replace the later child first so that
        # resizing either counted member preserves the other's original offset.
        row = self.label_row
        if not row and ("category_fontsize" in updates or "row_format" in updates):
            raise opju.OriginFormatError("Unresolved native tick label table")
        if row and "category_fontsize" in updates:
            scalars[91] = row.write_category_size(scalars[91], updates["category_fontsize"])
        if row and "row_format" in updates:
            text = updates["row_format"]
            packet = scalars[91]
            scalars[91] = (
                packet[: row.format_frame] + varbytes(len(text)) + text + packet[row.format_end :]
            )
        if labels := updates.get("named_labels"):
            display = bytearray(scalars[91])
            for index, text in sorted(labels.items(), reverse=True):
                slot = self.named_ticks[index]
                if not isinstance(text, str) or any(
                    token in text for token in ("\\", "%(", "$(", "\0")
                ):
                    raise opju.OriginFormatError("Unsupported named tick label")
                encoded = text.encode("utf-8")
                display[slot.frame : slot.end] = varbytes(len(encoded)) + encoded
            scalars[91] = bytes(display)
        suffix = self.suffix
        if "panel_fill" in updates:
            begin, end, _ = self.panel_fill()
            suffix = suffix[:begin] + varbytes(updates["panel_fill"]) + suffix[end:]
        for prop, value in updates.items():
            if prop in (
                "row_format",
                "category_fontsize",
                "named_labels",
                "tick_inks",
                "panel_fill",
                "line",
            ):
                continue
            if prop == "minor_count" and self.independent_scale is not None:
                scalars[24] = varbytes(value)
                continue
            if prop in ("min", "max", "increment") and self.independent_scale is not None:
                bit = {"min": 19, "max": 20, "increment": 21}[prop]
                scalars[bit] = opju.encode_number(value)
                continue
            bit = _FIELDS[prop]
            if bit >= self.first_opaque:
                raise opju.OriginFormatError(
                    "Unknown native axis property before the edited tick style"
                )
            mask[bit // 8] |= 1 << (bit % 8)
            scalars[bit] = varbytes(value)
        if "line" in updates and updates["line"] == self.line_hidden:
            if not self.line_editable:
                raise opju.OriginFormatError("Unresolved native axis line visibility")
            # After the other block edits, which use offsets saved ahead of it.
            if stored := replace(self, scalars=scalars)._line_word():
                key, start, end, word = stored
                word = word | _LINE_SHOWN if updates["line"] else word & ~_LINE_SHOWN
                scalars[key] = scalars[key][:start] + varbytes(word) + scalars[key][end:]
            else:
                mask = mask.ljust(_LINE // 8 + 1, b"\0")
                mask[_LINE // 8] |= 1 << (_LINE % 8)
                scalars[_LINE] = varbytes(0)
        membership = bytes([len(mask)]) + mask
        packet = self.version + bytes([len(membership)]) + membership
        ordered = sorted(scalars.items(), key=lambda item: _stored_order(item[0]))
        packet += b"".join(raw for _, raw in ordered) + suffix
        return varbytes(len(packet)) + packet


@dataclass
class EdgeStroke:
    start: int
    end: int
    mask: bytes
    scale: bytes
    tick_style: dict
    tail: bytes
    visible: bool

    def value(self, prop):
        return self.tick_style.get(prop, AUTO)

    def replace(self, visible, updates, varbytes):
        # An empty line style suppresses the edge stroke independently of
        # the edge's tick marks. Its native presence bit and payload agree.
        mask = bytearray(self.mask)
        if visible:
            mask[21] &= 0x7F
        else:
            mask[21] |= 0x80
        style = {**self.tick_style, **updates}
        length = b""
        if "minor_length" in style:
            bit = _FIELDS["minor_length"]
            mask[bit // 8] |= 1 << (bit % 8)
            length = varbytes(style["minor_length"])
        pens = bytearray()
        for level in ("major", "minor"):
            bit = _FIELDS[level]
            if level in style:
                mask[bit // 8] |= 1 << (bit % 8)
                pens.extend(varbytes(style[level]))
        membership = bytes([len(mask)]) + mask
        payload = b"\x0a\x04" + bytes([len(membership)]) + membership
        payload += length + (b"\x00" if visible else b"\x00\x00") + self.scale + pens + self.tail
        return self.start, self.end, varbytes(len(payload)) + payload


def _edge_stroke(bits, mask, values, start, end):
    # This version's tested edge record has a default prefix, an optional
    # empty stroke, a scale value, optional pen widths and five trailing scalars.
    if set(bits) - {28, 173, 174, 175} != {120, 152, 243, 244, 246, 247, 261}:
        return None
    pos = 0
    style = {}
    if _FIELDS["minor_length"] in bits:
        style["minor_length"], pos = opju.varint(values, pos)
        if style["minor_length"] > 65535:
            return None
    prefix = pos + (2 if 175 in bits else 1)
    if bytes(values[pos:prefix]) != bytes(prefix - pos):
        return None
    _, pos = opju.varint(values, prefix)
    scale = bytes(values[prefix:pos])
    for level in ("major", "minor"):
        if _FIELDS[level] in bits:
            style[level], pos = opju.varint(values, pos)
            if style[level] > 65535:
                return None
    tail = bytes(values[pos:])
    for _ in range(5):
        if pos >= len(values):
            return None
        _, pos = opju.varint(values, pos)
    if pos != len(values):
        return None
    return EdgeStroke(start, end, mask, scale, style, tail, 175 not in bits)


@dataclass
class Cartesian:
    length_at: int
    start: int
    end: int
    value: int
    body: bytes
    edges: dict
    mean_lines: dict = field(default_factory=dict)
    stroke_fields: dict = field(default_factory=dict)
    scale_spans: dict = field(default_factory=dict)
    sample_guides: dict = field(default_factory=dict)

    def scale_record(self, dimension):
        span = self.scale_spans.get(dimension)
        return self.body[span[1] : span[2]] if span else b""

    def linear_region(self, dimension):
        """Native log axes may reserve a linear interval adjacent to zero."""
        packet = self.scale_record(dimension)
        mask = opju.property_mask(packet)
        bits = opju.property_bits(mask) if mask else ()
        if 268 not in bits and 269 not in bits:
            return None
        if packet[:2] != b"\x0d\x04" or bits not in ((268, 269), (212, 268, 269)):
            raise opju.OriginFormatError("Unresolved logarithmic axis properties")
        pos = 3 + packet[2]
        if bits[0] == 212:
            _, pos = opju.varint(packet, pos)
        values = []
        for _ in range(2):
            if pos >= len(packet):
                raise opju.OriginFormatError("Incomplete logarithmic axis")
            value, pos = opju.decode_number(packet, pos + 1, packet[pos])
            values.append(value)
        if pos != len(packet) or not all(math.isfinite(v) and v >= 0 for v in values):
            raise opju.OriginFormatError("Invalid linear region")
        return values if all(values) else None

    def exchange_axes(self):
        """Address native X/Y records by their displayed dimension on an exchanged layer."""

        def other(dim):
            return "y" if dim == "x" else "x"

        return replace(
            self,
            edges={(other(dim), side): edge for (dim, side), edge in self.edges.items()},
            mean_lines={other(dim): line for dim, line in self.mean_lines.items()},
            stroke_fields={
                (other(dim), side): field for (dim, side), field in self.stroke_fields.items()
            },
            scale_spans={other(dim): record for dim, record in self.scale_spans.items()},
        )

    def width(self, dim, side, level, spine):
        edge = self.edges.get((dim, side))
        if edge is None:
            return None
        value = edge.value(level)
        if value is None:
            return None
        return spine if value == AUTO else value / 500

    def writable_pen(self, dim, side, level):
        edge = self.edges.get((dim, side))
        return isinstance(edge, EdgeStroke) or (
            isinstance(edge, Edge) and _FIELDS[level] < edge.first_opaque
        )

    def group_styles(self, dim, groups, near, far, *, fallback_side="near"):
        widths = {}
        conflicts = set()
        scales = {}
        for level, group in groups.items():
            sides = [side for side in ("near", "far") if group[side]] or [fallback_side]
            strokes = {
                self.width(dim, side, level, opju.uint16(near if side == "near" else far, 21) / 500)
                for side in sides
            }
            if len(strokes) == 1 and None not in strokes:
                widths[level] = strokes.pop()
            else:
                conflicts.add("width" if level == "major" else "minor_width")
            if level == "minor":
                for side in sides:
                    edge = self.edges.get((dim, side))
                    scales[side] = edge.value("minor_length") if edge else None
        lengths = set(scales.values())
        fixed = None
        if len(lengths) == 1 and None not in lengths:
            units = lengths.pop()
            if units != AUTO:
                fixed = units / 10
        else:
            conflicts.add("minor_length")
        return widths, fixed, conflicts

    def write(self, raw, updates, varbytes, *, mean_edits=None, stroke_edits=None):
        body = bytearray(self.body)
        groups = {}
        for key, edits in (mean_edits or {}).items():
            line = self.sample_guides[key] if key in self.sample_guides else self.mean_lines[key]
            groups.setdefault(line.group, []).append(line.edited_record(self.body, edits))
        replacements = []
        for (outer, start, end), rows in groups.items():
            group = bytearray(self.body[start:end])
            for left, right, replacement in sorted(rows, reverse=True):
                group[left - start : right - start] = replacement
            replacements.append((outer, end, varbytes(len(group)) + group))
        stroke_edits = stroke_edits or {}
        for key in updates.keys() | stroke_edits.keys():
            edge = self.edges[key]
            if key in self.stroke_fields:
                visible = stroke_edits.get(key, edge.visible)
                replacements.append(edge.replace(visible, updates.get(key, {}), varbytes))
            else:
                replacements.append((edge.start, edge.end, edge.replace(updates[key], varbytes)))
        for start, stop, packet in sorted(replacements, reverse=True):
            body[start:stop] = packet
        return opju.replace_axis_object(raw, self.length_at, self.start, self.end, self.value, body)


def _sample_row(text):
    """Translate a literal or a single nonmissing-count expression. Leave other formulas opaque."""
    token = '%(?, @F"count(this,3)")'
    label = origintext.parse(bytes(text).decode("utf-8"))
    if label.style or len(label.percentages) > 1:
        return None
    before, match, after = label.text.partition(token)
    if any(c in before + after for c in ("%", "\\", "$(", "\n", "\r", "\0")):
        return None
    scale = label.fontsize(1)
    if not 0 < scale <= 10:
        return None
    return (dict(prefix=before, suffix=after) if match else dict(text=before)), scale


def _category_row(packet):
    """The worksheet grouping row nested inside the bottom tick table."""
    if len(packet) < 3 or packet[:2] != b"\x0d\x04":
        return None
    end = 3 + packet[2]
    mask = bytes.fromhex("000c00003c00000000001860000c86000020004404000000000002000000004000000204")
    if end >= len(packet):
        return None
    if opju.property_mask(packet) != mask or packet[end : end + 6] != bytes.fromhex(
        "00 f7ffffff0f"
    ):
        return None
    at = end + 6
    size, after = opju.varint(packet, at)
    if not 0 < size <= 65535 or packet[after:] != bytes.fromhex(
        "00000000 060a 00000000 0149 fcffffff0f 00000001"
    ):
        return None
    return at, after, size / 20


def _tick_display_end(bits, data, pos, version=b"\x0d\x04"):
    """Locate the pen fields after a saved tick-label display block.

    A format string follows the option word. A grouped table also owns a
    counted child with independent category-label typography.
    """
    required = (91, 120, 137, 141, 142, 144, 154, 158, 162, 163, 165)
    legacy = version == b"\x0a\x04"
    if legacy:
        required = required[:-1]
        if 126 in bits:
            return None
    table = 126 in bits
    if tuple(bit for bit in bits if 91 <= bit <= 165 and bit not in (114, 126, 152)) != required:
        return None
    begin = pos
    count, pos = opju.varint(data, pos)
    if count > (len(data) - pos) // 10:
        return None
    named = []
    locations = set()
    for _ in range(count):
        # A literal special tick carries its own coordinate and counted UTF-8 caption.
        if pos + 9 > len(data) or data[pos] != 0x23:
            return None
        value = struct.unpack_from("<d", data, pos + 1)[0]
        frame = pos + 9
        length, text = opju.varint(data, frame)
        pos = text + length
        if not math.isfinite(value) or value in locations or pos > len(data):
            return None
        label = bytes(data[text:pos]).decode("utf-8")
        if any(token in label for token in ("\\", "%(", "$(", "\0")):
            return None
        named.append(NamedTick(value, label, frame - begin, pos - begin))
        locations.add(value)
    mode, pos = opju.varint(data, pos)
    row = None
    if 114 in bits:
        format_frame = pos
        length, pos = opju.varint(data, pos)
        if length > len(data) - pos:
            return None
        if table:
            if mode != 4198400 or not 0 < length <= 8192:
                return None
            spec = _sample_row(data[pos : pos + length])
            if spec is None:
                return None
            row = (*spec, format_frame - begin, pos - begin, pos + length - begin)
        pos += length
    # The optional numeric display setting precedes the same two font
    # selectors. Keep it verbatim when rewriting the pen that follows.
    if data[pos : pos + 1] == b"\x02":
        if pos + 9 > len(data) or not math.isfinite(struct.unpack_from("<d", data, pos + 1)[0]):
            return None
        pos += 9
    elif data[pos : pos + 1] == b"\0":
        pos += 1
    else:
        return None
    if data[pos : pos + 2] != b"\x01\x14":
        return None
    pos += 2
    if 152 in bits:
        _, pos = opju.varint(data, pos)
    for _ in range(2):
        _, pos = opju.varint(data, pos)
    if table:
        if row is None or data[pos : pos + 2] != b"\0\1":
            return None
        size, child = opju.varint(data, pos + 2)
        end = child + size
        category = _category_row(data[child:end])
        if end >= len(data) or data[end] or not category:
            return None
        a, z, size = category
        return (
            end + 1,
            tuple(named),
            TickLabelRow(
                *row[:2],
                size,
                *row[2:],
                pos + 2 - begin,
                child - begin,
                child + a - begin,
                child + z - begin,
            ),
        )
    size = 1 if legacy else 2
    if data[pos : pos + size] != bytes(size):
        return None
    return pos + size, tuple(named), None


# The independent v13 scale stores its nominal axis settings and label
# options as packed groups. Keep those bytes together when editing a pen.
_OPPOSITE_PACKED_FIELDS = frozenset(
    (
        25,
        26,
        27,
        38,
        39,
        40,
        41,
        42,
        43,
        89,
        90,
        91,
        111,
        112,
        120,
        123,
        127,
        132,
        135,
        136,
        137,
        141,
        142,
        144,
        154,
        158,
        162,
        163,
        165,
        167,
        169,
        170,
        171,
        172,
    )
)


def _opposite_pens(bits, data, start):
    """Resolve the length and two pens after a validated independent scale."""
    fields = set(bit for bit in bits if bit < 175)
    packed = fields.difference(_FIELDS.values())
    variant = packed - _OPPOSITE_PACKED_FIELDS
    if not _OPPOSITE_PACKED_FIELDS <= packed or variant not in (
        {152},
        {129, 130, 131, 143},
    ):
        return None

    flags, pos = opju.varint(data, start)
    if flags not in (7, 8):
        return None
    properties = {25: bytes(data[start:pos])}
    if 28 in fields:
        value, end = opju.varint(data, pos)
        if value > AUTO:
            return None
        properties[28], pos = bytes(data[pos:end]), end

    begin = pos
    for _ in range(7):
        _, pos = opju.varint(data, pos)
    if pos >= len(data):
        return None
    _, pos = opju.decode_number(data, pos + 1, data[pos])
    # Two layouts for the display group share the same number mask.
    display = bytes.fromhex("00 80 81 80 02 00 00 00 00")
    display += (
        bytes.fromhex("01 01 01 14") if 152 in variant else bytes.fromhex("65 65 00 01 01 01 00 14")
    )
    if data[pos : pos + len(display)] != display:
        return None
    pos += len(display)
    for _ in range(3 if 152 in variant else 2):
        _, pos = opju.varint(data, pos)
    if data[pos : pos + 3] != bytes(3):
        return None
    pos += 3
    inks = {}
    for level in ("major", "minor"):
        ink, end = opju.varint(data, pos)
        if ink > 0xFFFFFFFF:
            return None
        inks[level] = 38, pos - begin, end - begin
        pos = end
    properties[38] = bytes(data[begin:pos])

    for bit in (173, 174):
        if bit in fields:
            width, end = opju.varint(data, pos)
            if width > AUTO:
                return None
            properties[bit], pos = bytes(data[pos:end]), end
    if 175 not in bits or data[pos : pos + 1] != b"\0":
        return None
    return properties, pos, inks


def _compact_edge(version, mask, bits, values, start, end):
    """Decode a short axis record only when all display fields are accounted for.

    Empty controls surround the optional pens. v13 has one extra
    display group. Retain any later properties as an opaque suffix.
    """
    opaque = next((bit for bit in bits if bit > 176), max(176, len(mask) * 8))
    bits = sorted((bit for bit in bits if bit < opaque), key=_stored_order)
    controls = set(bits) - {*_FIELDS.values(), 171, 172, _LINE}
    if version in (b"\x0a\x04", b"\x0b\x04"):
        if controls not in ({120}, {91, 120, 176}):
            return None
    # Origin 2027 re-saves an older short edge as version 13 without the extra group.
    elif controls not in ({120}, {120, 165}, {91, 120, 176}, {91, 120, 165, 176}):
        return None
    # Without the extra group, version 13 is a re-saved older edge only when
    # nothing follows these controls; a longer record is read in full below.
    if version == b"\x0d\x04" and controls == {120} and opaque < len(mask) * 8:
        return None
    scalars = {}
    pos = 0
    for bit in bits:
        first = pos
        try:
            value, pos = opju.varint(values, first)
        except opju.OriginFormatError:
            return None
        if bit in controls:
            if value:
                return None
        elif value > (0xFFFFFFFF if bit in (171, 172, _LINE) else AUTO):
            return None
        scalars[bit] = bytes(values[first:pos])
    if (pos < len(values)) != (opaque < len(mask) * 8):
        return None
    inks = {
        level: (bit, 0, len(scalars.get(bit, b"")))
        for level, bit in (("major", 171), ("minor", 172))
    }
    if version == b"\x0d\x04" and controls in ({120}, {91, 120, 176}):
        opju.note_resaved_layout("short axis record")
    return Edge(
        start,
        end,
        mask,
        scalars,
        opaque,
        bytes(values[pos:]),
        ink_offsets=inks,
        version=version,
        compact=True,
    )


def _properties(body, linestyles):
    # The root contains its own optional properties followed by its X and Y groups.
    length, p = opju.varint(body, 0)
    p += length
    if body[p : p + 2] != b"\0\x02":
        return {}, {}, {}, {}
    p += 2
    edges, means, strokes, scales = {}, {}, {}, {}
    for dim in ("x", "y"):
        group_at = p
        length, start = opju.varint(body, p)
        p = start + length
        if body[p : p + 2] != b"\0\x02":
            return {}, {}, {}, {}
        scales[dim] = (group_at, start, p)
        if linestyles:
            try:
                line = originreference.read(body, (group_at, start, p), dim, linestyles)
            except opju.OriginFormatError:
                line = None
                opju.note_unread("reference_lines_unread")
            if line:
                means[dim] = line
        p += 2
        for side in ("near", "far"):
            length_at = p
            length, start = opju.varint(body, p)
            end = start + length
            if end >= len(body) or body[end] or length < 3:
                return {}, {}, {}, {}
            p = end + 1
            version = body[start : start + 2]
            if version not in (b"\x0d\x04", b"\x0a\x04", b"\x0b\x04"):
                continue
            mask_end = start + 3 + body[start + 2]
            if mask_end > end:
                return {}, {}, {}, {}
            mask = opju.property_mask(memoryview(body)[start:end])
            if mask is None or len(mask) < 16:
                continue
            bits = list(opju.property_bits(mask))
            values = memoryview(body)[mask_end:end]
            compact = _compact_edge(version, mask, bits, values, length_at, end)
            if compact is not None:
                edges[dim, side] = compact
                continue
            if len(mask) < 22 or version == b"\x0b\x04":
                continue
            if version in (b"\x0a\x04", b"\x0d\x04"):
                # A re-save keeps the compact stroke layout under version 13.
                stroke = _edge_stroke(bits, mask, values, length_at, end)
                if stroke is not None:
                    strokes[dim, side] = stroke
                    continue
            if version == b"\x0a\x04":
                if [bit for bit in bits if bit < 120] not in ([28, 91], [91]):
                    continue
            pos = 0
            scalars = {}
            opaque = len(mask) * 8
            scale = None
            if side == "far" and bits[:7] == [2, 5, 19, 20, 21, 23, 24] and values[:1] == b"\0":
                # The native far-axis record can own a separate linear scale.
                # Its endpoints and increment use the variable-length double codec.
                scalars[2] = b"\0"
                pos = 1
                numbers = []
                for bit in (19, 20, 21):
                    if pos >= len(values):
                        raise opju.OriginFormatError("Truncated opposite axis scale")
                    first = pos
                    number, pos = opju.decode_number(values, pos + 1, values[pos])
                    scalars[bit] = bytes(values[first:pos])
                    numbers.append(number)
                if (
                    not all(map(math.isfinite, numbers))
                    or numbers[0] >= numbers[1]
                    or numbers[2] <= 0
                ):
                    raise opju.OriginFormatError("Invalid independent linear scale")
                mode, next_pos = opju.varint(values, pos)
                scalars[23] = bytes(values[pos:next_pos])
                count, pos = opju.varint(values, next_pos)
                scalars[24] = bytes(values[next_pos:pos])
                if mode == 0 and count <= 255:
                    scale = OppositeScale(*numbers, count)
                bits = bits[7:]
            inks = {}
            if scale is not None:
                try:
                    pens = _opposite_pens(bits, values, pos)
                except opju.OriginFormatError:
                    pens = None
                if pens is not None:
                    parsed, pos, inks = pens
                    scalars.update(parsed)
                    bits = [bit for bit in bits if bit >= 175]
            display_stop = 0
            label_row = None
            named = ()
            if scale is None and 91 not in bits:
                bits = sorted(bits, key=_stored_order)
            for bit in bits:
                if bit < display_stop:
                    continue
                if bit == 91:
                    unread = None
                    try:
                        display_end = _tick_display_end(bits, values, pos, version)
                    except (opju.OriginFormatError, UnicodeDecodeError) as error:
                        display_end, unread = None, error
                    if display_end is None and version == b"\x0d\x04":
                        # A re-saved record keeps its older display block.
                        try:
                            display_end = _tick_display_end(bits, values, pos, b"\x0a\x04")
                            if display_end is not None:
                                opju.note_resaved_layout("tick display block")
                        except (opju.OriginFormatError, UnicodeDecodeError) as error:
                            display_end, unread = None, error
                    if display_end is None and unread is not None:
                        # Without it the axis would be drawn with other ticks.
                        raise opju.OriginFormatError("Unresolved tick label display") from unread
                    if display_end is not None:
                        display_end, named, label_row = display_end
                        scalars[bit] = bytes(values[pos:display_end])
                        pos, display_stop = display_end, 166
                        continue
                if bit == 114:
                    size, text_at = opju.varint(values, pos)
                    end_text = text_at + size
                    if end_text <= len(values):
                        scalars[bit] = bytes(values[pos:end_text])
                        pos = end_text
                        continue
                if bit == _LINE and scale is None:
                    if 91 in scalars:
                        continue
                elif bit not in _SCALARS:
                    opaque = bit
                    break
                first = pos
                _, pos = opju.varint(values, pos)
                scalars[bit] = bytes(values[first:pos])
            if version == b"\x0a\x04" and 91 not in scalars:
                continue
            if scale is None:
                # The two ordinary pen fields may be omitted when the marks
                # inherit the spine. They can be added ahead of an opaque tail.
                inks = {
                    level: (bit, 0, len(scalars.get(bit, b"")))
                    for level, bit in (("major", 171), ("minor", 172))
                    if bit < opaque
                    and (bit not in scalars or opju.varint(scalars[bit], 0)[0] <= 0xFFFFFFFF)
                }
            if pos == len(values) or opaque < len(mask) * 8:
                edges[dim, side] = Edge(
                    length_at,
                    end,
                    mask,
                    scalars,
                    opaque,
                    bytes(values[pos:]),
                    scale,
                    label_row,
                    named,
                    inks,
                    version,
                )
        if body[p : p + 1] != b"\0":
            return {}, {}, {}, {}
        p += 1
    return (edges, means, strokes, scales) if body[p:] == b"\0" else ({}, {}, {}, {})


def empty_break_table(packet):
    bits = opju.property_bits(opju.property_mask(packet) or b"")
    return bits == (165,) and packet[3 + packet[2] :] == b"\0"


def continuous_x(raw, start, layout, limits):
    """Viewer can reactivate the first stored break when the X range expands."""
    cartesian = layout.get("cartesian")
    packet = cartesian.scale_record("x") if cartesian else b""
    try:
        if not empty_break_table(packet) and _scale_breaks(packet):
            return False
    except opju.OriginFormatError:
        return False
    frames = layout.get("axis_frames")
    if not frames:
        return False
    for row, a, b in opju.framed_prefixes(raw, start, frames[0][0], 45):
        if row[:2] != bytes(2) or row[2] not in (2, 0x12) or any(row[3:11]):
            continue
        if opju.sparse_packet(raw[a:b], 45) == row:
            low, high = struct.unpack_from("<dd", row, 11)
            return row[2] == 0x12 and low < high and (low <= limits[0] or high >= limits[1])
    return True


def _scale_breaks(packet):
    """Read counted scale entries, not the possibly stale layer-level list."""
    bits = opju.property_bits(opju.property_mask(packet) or b"")
    if 165 not in bits:
        return ()
    pos = 3 + packet[2]
    rows = []
    try:
        # The flags for 123 and 159 share one packed word ahead of both
        # counted formula strings (121/122), not a scalar per property.
        if 123 in bits or 159 in bits:
            _, pos = opju.varint(packet, pos)
        for bit in bits:
            if bit == 165:
                break
            if bit in (123, 159):
                continue
            if bit in (121, 122):
                size, pos = opju.varint(packet, pos)
                pos += size
            elif bit in (88, 135, 136, 143, 160, 161):
                _, pos = opju.varint(packet, pos)
            else:
                raise opju.OriginFormatError("Unresolved axis break")
        count, pos = opju.varint(packet, pos)
        for _ in range(count):
            size, pos = opju.varint(packet, pos)
            row = packet[pos : pos + size]
            pos += size
            fields = opju.property_bits(opju.property_mask(row) or b"")
            if len(row) != size or row[:2] != packet[:2] or fields[:2] != (19, 20):
                raise opju.OriginFormatError("Unresolved axis break")
            start = 3 + row[2]
            if 23 in fields or 25 in fields:
                _, start = opju.varint(row, start)
            low, start = opju.decode_number(row, start + 1, row[start])
            high, stop = opju.decode_number(row, start + 1, row[start])
            if not math.isfinite(low) or not math.isfinite(high) or low == high:
                raise opju.OriginFormatError("Unresolved axis break")
            # Only the automatic layout has no location, independent tick
            # policy or extra style flags. Preserve other entries as omissions.
            automatic = fields == (19, 20, 121, 122, 126, 165, 167, 176, 192) and row[
                stop:
            ] == bytes(7)
            rows.append(dict(low=low, high=high) if automatic and low < high else None)
    except IndexError as error:
        raise opju.OriginFormatError("Unresolved axis break") from error
    return tuple(rows)


def _positioned_axis(body):
    """Whether a compact axis record places its line at a value inside the plot.

    Bit 120 of such a record is zero for an axis along the frame. A graph whose
    X axis Origin draws at Y = 0 stores a mode and a number there instead.
    """
    length, p = opju.varint(body, 0)
    p += length
    if body[p : p + 2] != b"\0\x02":
        return False
    p += 2
    for _dim in ("x", "y"):
        length, start = opju.varint(body, p)
        p = start + length
        if body[p : p + 2] != b"\0\x02":
            return False
        p += 2
        for _side in ("near", "far"):
            length, start = opju.varint(body, p)
            end = start + length
            if end >= len(body) or body[end] or length < 3:
                return False
            p = end + 1
            payload = body[start:end]
            if payload[:2] != b"\x0d\x04" or 3 + payload[2] > length:
                continue
            mask = opju.property_mask(memoryview(body)[start:end])
            if mask is None or list(opju.property_bits(mask)) != [28, 120, 165]:
                continue
            values = payload[3 + payload[2] :]
            _, at = opju.varint(values, 0)
            if opju.varint(values, at)[0]:
                return True
        p += 1
    return False


def read(raw, layer, stop, *, linestyles=(), breaks=None, named=True):
    obj = opju.layer_axis_object(raw, layer, stop, opju.CARTESIAN_AXIS_OBJECT, named=named)
    if obj is not None:
        at, start, end, value, body = obj
        try:
            positioned = _positioned_axis(body)
        except (opju.OriginFormatError, IndexError):
            # The ticks still follow the layer scale; only the axis line may sit elsewhere.
            positioned = False
            opju.note_unread("axis_format")
        if positioned:
            # Dropping the record would draw the axis along the frame.
            raise opju.OriginFormatError("Unsupported Origin axis position")
        # A record that cannot be read would leave the axes drawn with defaults.
        edges, means, strokes, scales = _properties(body, linestyles)
        if named:
            for edge in edges.values():
                if isinstance(edge, Edge):
                    edge.stored_ticks = _dialog_ticks(edge)
        if breaks is not None:
            for dim, (_, a, b) in scales.items():
                if entries := _scale_breaks(body[a:b]):
                    breaks[dim] = entries[0] if len(entries) == 1 else None
        if edges or means or strokes:
            return Cartesian(
                at, start, end, value, body, {**edges, **strokes}, means, strokes, scales
            )
    return None
