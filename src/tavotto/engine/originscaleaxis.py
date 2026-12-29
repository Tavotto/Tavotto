"""Read and write the independent tick pens on an Origin colour scale."""

import math
import re
import struct
from bisect import bisect_left
from dataclasses import dataclass, replace

from . import chartmodel, opju, originaxisstyle, originmarks, origintext
from .patchspec import make_patch

# The scale has a counted font record before its independent edge packets.
# Its split family words surround the rotation and nominal point size. The
# face flags share a byte, and the label ink is independent of the tick pen.
_LABEL_HEADER = bytes.fromhex("2c000000 5e67aa90 01000100 1c000000")
LABEL_FONT = 76
LABEL_FLAGS = LABEL_FONT + 13
LABEL_INK = LABEL_FONT + 16


# The first two SPECTRUM flag bytes mix layout, outline and extension
# visibility. The master switch wins even when both individual ends are on.
INHERIT_FORMAT = 0x10
OUTLINE = 0x20
_HIDE_BOTH = 0x40
_HIDE_MIN = 0x40
_HIDE_MAX = 0x80
_ENDS = _HIDE_MIN | _HIDE_MAX
_EXTEND = {0: "both", _HIDE_MIN: "max", _HIDE_MAX: "min", _ENDS: "neither"}


def scale_flags(body):
    if len(body) < 28:
        raise opju.OriginFormatError("Truncated colour scale flags")
    mode = body[24] & ~(OUTLINE | _HIDE_BOTH)
    layout = bytes([body[25] & ~_ENDS]) + body[26:28]
    extend = "neither" if body[24] & _HIDE_BOTH else _EXTEND[body[25] & _ENDS]
    return mode, layout, extend


def set_extensions(body, extend):
    """Keep dormant per-end settings when switching off the entire pair."""
    if scale_flags(body)[2] == extend:
        return
    if extend == "neither":
        body[24] |= _HIDE_BOTH
        return
    for mask, value in _EXTEND.items():
        if extend == value:
            body[24] &= ~_HIDE_BOTH
            body[25] = (body[25] & ~_ENDS) | mask
            return
    raise opju.OriginFormatError("Invalid colour scale extensions")


def label_style(body):
    """Read the parts of the scale's label record with a known native encoding."""
    if body[60:LABEL_FONT] != _LABEL_HEADER or len(body) < LABEL_FONT + 28:
        return {}
    face = {
        prop: name if body[LABEL_FLAGS] & bit else "normal"
        for prop, (bit, name) in originaxisstyle.TICK_FACE.items()
    }
    if (family := origintext.native_family(body, LABEL_FONT)) is not None:
        face["fontfamily"] = family
    try:
        face["color"] = opju.color(body, LABEL_INK)
    except opju.OriginFormatError:
        # A mapped colour may not be replaced by the renderer's fallback ink.
        if body[LABEL_INK : LABEL_INK + 4] != opju.AUTO_COLOR:
            opju.note_unread("text_appearance")
    return face


def missing_label_edits(fields, defaults, archived, edits, *, include_size=False):
    """Preview newly recognised label attributes missing from a saved panel."""

    def source(p):
        field = fields.get((p["gid"], p["prop"]))
        if field and field[2] == "scale_label":
            return field[0], field[1]
        if include_size and field and field[2] == "scale_fontsize":
            return field[0], "fontsize"
        return None

    selected = {source(p) for p in (*archived, *edits)}
    return [p for p in defaults if (key := source(p)) and key not in selected]


# The native serializer groups the pen and font fields before the two offsets.
# Membership numbers identify fields but do not determine their wire order.
_TITLE_SCALARS = (54, 47, 52, 53, 45, 46)


def _plain_title(text):
    if any(ord(c) < 32 for c in text) or any(token in text for token in ("\\", "%(", "$(")):
        raise opju.OriginFormatError("Unresolved colour scale title expression")
    return text


@dataclass(frozen=True)
class ScaleTitle:
    """A colour scale title in the scale axis tree. The text may refer to its mapped column."""

    mask: int
    flags: int
    scalars: tuple[tuple[int, int], ...]
    text: str | None
    version: bytes
    end: int

    @property
    def ink(self):
        return dict(self.scalars).get(54, 0)

    @property
    def size(self):
        return dict(self.scalars).get(52)

    @property
    def offset_cells(self):
        """Signed fractions of the title font cell, with positive Y down the page."""
        fields = dict(self.scalars)
        return [((v >> 1) ^ -(v & 1)) / 10000 for v in (fields.get(45, 0), fields.get(46, 0))]

    def appearance(self, unit, *, below=False, end_labelled=False):
        # The native gap runs from the swatch edge to the title cell. It
        # stays fixed when changing the tick font, pad, or outline width.
        style = dict(
            fontsize=22 if self.size is None else self.size / 20,
            fontfamily="Times New Roman" if below else "Arial",
            color=opju.color(self.ink.to_bytes(4, "little"), 0),
            gap=unit * (79 if below else 10 if end_labelled else 85),
            cell=dict(unit_pt=unit, em_scale=originmarks.LENGTH_SCALE, offset=self.offset_cells),
        )
        if below:
            style["side"] = "bottom"
        return style

    def displayed(self, column_title, *, reference="%(?R,@LM)"):
        if self.text not in (None, reference):
            return _plain_title(origintext.scientific_text(self.text))
        if column_title is None:
            raise opju.OriginFormatError("Unresolved worksheet colour scale title")
        return column_title

    def write(self, body, edits):
        mask, values, text = self.mask, dict(self.scalars), self.text
        if "fontsize" in edits:
            value = edits["fontsize"]
            if (
                type(value) not in (int, float)
                or not math.isfinite(value)
                or not 1 <= value * 20 <= 65535
                or value * 20 != round(value * 20)
            ):
                raise opju.OriginFormatError(
                    "Colour scale title size requires twentieths of a point"
                )
            values[52] = round(value * 20)
            mask |= 1 << 52
        if "offset_counts" in edits:
            counts = edits["offset_counts"]
            if counts is None or len(counts) != 2:
                raise opju.OriginFormatError("Missing colour scale title placement")
            for bit, count in zip((45, 46), counts, strict=True):
                if type(count) is not int or not -32768 <= count <= 32767:
                    raise opju.OriginFormatError("Invalid colour scale title offset")
                values[bit] = (count << 1) ^ (count >> 15)
                mask |= 1 << bit
        if "color" in edits:
            values[54] = int.from_bytes(
                opju.color_bytes(edits["color"], self.ink.to_bytes(4, "little")), "little"
            )
            mask |= 1 << 54
        if "text" in edits:
            text = _plain_title(edits["text"])
            mask |= 1 << 55
        membership = mask.to_bytes((mask.bit_length() + 7) // 8, "little")
        literal = bytes([len(membership)]) + membership
        record = bytearray(self.version + bytes([len(literal)]) + literal)
        record.extend(opju.encode_varint(self.flags))
        for bit in _TITLE_SCALARS:
            if bit in values:
                record.extend(opju.encode_varint(values[bit]))
        if text is not None:
            label = text.encode("utf-8")
            record.extend(opju.encode_varint(len(label)) + label)
        record.append(1)
        packet = opju.encode_varint(len(record)) + record
        delta = len(packet) - (self.end - 144)
        for pos in (112, 140):
            struct.pack_into("<I", body, pos, struct.unpack_from("<I", body, pos)[0] + delta)
        body[144 : self.end] = packet
        if len(body) > 8192:
            raise opju.OriginFormatError("Colour scale settings exceed the supported object size")


@dataclass(frozen=True)
class ScaleTitlePosition:
    title: ScaleTitle
    page_size: tuple[int, int]
    style: dict

    @property
    def placement(self):
        # The viewer rounds the displacement to one page unit before drawing.
        return (1, 1), (0, 0), self.page_size

    def counts(self, displacement, fontsize):
        height = sum(chartmodel.colorbar_font_metrics(self.style["cell"], fontsize))
        if not height:
            raise opju.OriginFormatError("Invalid colour scale title font size")
        result = []
        for delta in displacement:
            count = round(delta * 10000 / height)
            if not -32768 <= count <= 32767 or round(count / 10000 * height) != delta:
                raise opju.OriginFormatError("Colour scale title exceeds the native offset range")
            result.append(count)
        return result


def title_shown(body):
    """Whether the title object of a colour scale is switched on (property flag 1 << 19)."""
    if len(body) < 145 or body[116:124] != bytes.fromhex("69111111 06000100"):
        return False
    length, begin = opju.varint(body, 144)
    root = body[begin : begin + length]
    if len(root) < 4 or root[:2] not in (b"\x0d\x04", b"\x0b\x04", b"\x0a\x04"):
        return False
    pos = 3 + root[2]
    if opju.property_mask(root) is None or pos >= len(root):
        return False
    return bool(opju.varint(root, pos)[0] & 1 << 19)


def read_title(body, *, below=False, implicit=False):
    """Only consume the known title fields. Unknown roots retain their existing import path."""
    if len(body) < 145 or body[116:124] != bytes.fromhex("69111111 06000100"):
        return None
    extent = struct.unpack_from("<I", body, 140)[0]
    length, begin = opju.varint(body, 144)
    end = begin + length
    if (
        116 + struct.unpack_from("<I", body, 112)[0] != len(body)
        or not end <= 144 + extent <= len(body)
        or length < 4
    ):
        raise opju.OriginFormatError("Invalid colour scale title extent")
    root = body[begin:end]
    if root[:2] not in (b"\x0d\x04", b"\x0b\x04", b"\x0a\x04"):
        return None
    pos = 3 + root[2]
    decoded = opju.property_mask(root)
    if pos >= len(root) or decoded is None:
        return None
    mask = int.from_bytes(decoded, "little")
    required = (1 << 3) | (1 << 81)
    allowed = required | sum(1 << bit for bit in (*_TITLE_SCALARS, 48, 49, 50, 55))
    if mask & required != required:
        return None
    if mask & ~allowed:
        # 多出的项长度不明，标题沿用原有来源，页面提示里说明。
        opju.note_unread("colorbar_style")
        return None
    has_text = bool(mask & (1 << 55))
    if not has_text and not implicit:
        return None
    flags, pos = opju.varint(root, pos)
    if flags != 1 << 19:
        return None
    values = {}
    for bit in _TITLE_SCALARS:
        if mask & (1 << bit):
            values[bit], pos = opju.varint(root, pos)
    # Without a counted string the matrix heading comes from the source.
    # Preserve that link when changing only its font size or ink.
    n, pos = opju.varint(root, pos) if has_text else (0, pos)
    if (
        values.get(54, 0) > 0xFFFFFFFF
        or not 0 < values.get(52, 1) <= 65535
        or root[pos + n :] != b"\x01"
    ):
        raise opju.OriginFormatError("Invalid colour scale title fields")
    # Other selected fonts, title orientations and out-of-range offsets can alter
    # the visible page. Their native settings must survive unrelated edits.
    if (
        (values.get(47, 0) and not below)
        or values.get(53, 0) not in (0, 0x6071)
        or any(values.get(bit, 0) > 65535 for bit in (45, 46))
    ):
        opju.note_unread("colorbar_style")
        return None
    return ScaleTitle(
        mask,
        flags,
        tuple(values.items()),
        bytes(root[pos : pos + n]).decode("utf-8") if has_text else None,
        bytes(root[:2]),
        end,
    )


_LABELS = 1 << 17  # Independent of the tick pen's enable bit.
_DIRECTIONS = ("none", *originmarks.DIRECTIONS[1:])


@dataclass(frozen=True)
class ScaleNumber:
    """Location of the counted numeric format within the label edge's suffix."""

    start: int | None  # Count-only records keep a dormant format string.
    stop: int
    token: bytes
    count_at: int | None = None

    @property
    def precision(self):
        if self.token.startswith(b"*"):
            return dict(colorbar_significant_digits=int(self.token[1:]))
        result = dict(colorbar_decimal_places=int(self.token[1:].rstrip(b"*")))
        if self.token.endswith(b"*"):
            result["colorbar_trim_zeros"] = True
        return result

    def fixed(self, edge, fmt):
        # The shared inspector exposes these same four decimal formats on
        # ordinary axes. General and scientific display have different rules.
        places = originaxisstyle.fixed_tick_places(fmt)
        prefix = bytearray(edge.suffix[: self.start])
        if self.count_at is not None:
            prefix[self.count_at] = places
        if self.start is None:
            return replace(edge, suffix=bytes(prefix))
        mask = bytearray(edge.mask)
        mask[11] |= 0xC0  # materialise the selector and string on an inherited edge
        selector = edge.suffix[self.start] if self.stop > self.start + 1 else 5
        token = bytes([selector, 2]) + f".{places}".encode("ascii")
        return replace(
            edge, mask=bytes(mask), suffix=bytes(prefix) + token + edge.suffix[self.stop :]
        )


# The decimal places selector of the older tick block.
_OLDER_DECIMALS = bytes.fromhex("0000000000007ce0")


@dataclass(frozen=True)
class ScaleEdge:
    start: int
    end: int
    mask: bytes
    flags: int
    pen: dict
    suffix: bytes
    version: bytes
    scale: float
    length_scale: float = 1.0
    flags_at: int | None = None

    @property
    def labels(self):
        return bool(self.flags & _LABELS)

    @property
    def direction(self):
        return _DIRECTIONS[(self.flags >> 26) & 3]

    def directed(self, direction):
        if direction is None:
            return self
        if direction not in _DIRECTIONS[1:]:
            raise opju.OriginFormatError("Invalid colour scale tick direction")
        # A hidden edge may have an unrelated, saved tick configuration.
        if not self.flags & (1 << 16) or self.direction in ("none", direction):
            return self
        flags = (self.flags & ~(3 << 26)) | (_DIRECTIONS.index(direction) << 26)
        return replace(self, flags=flags)

    @property
    def arms(self):
        return chartmodel.tick_mark_arms(self.direction)

    def length_in_points(self, count):
        return count / 10 * self.scale * self.arms * self.length_scale

    def length_count(self, points):
        return points / self.length_scale / self.scale / self.arms * 10

    def appearance(self):
        # Flags 26 and 27 give the major ticks' direction, independently of
        # the rectangle around the swatches and of the label visibility bit.
        return {
            "direction": self.direction,
            "length": self.length_in_points(self.pen.get(29, 80)),
            "width": origintext.page_points(self.pen.get(31, 500) / 500, self.scale),
            "color": opju.color(struct.pack("<I", self.pen.get(30, 0)), 0),
            "labels": self.labels,
            "visible": bool(self.flags & (1 << 16)),
        }

    def older_decimals(self):
        """An older release's tick block, which Origin 2027 keeps when it upgrades it."""
        return self.mask[4:12] == _OLDER_DECIMALS

    def number_format(self):
        # Properties 94/95 follow the pen and the optional axis controls. A
        # matching token elsewhere (in particular on the hidden edge) is not
        # authoritative. Only consume counted bytes, leaving later fields alone.
        mask = self.mask[4:12]
        data = self.suffix
        if mask == bytes(8) and not any(self.mask[12:]) and not data:
            return ScaleNumber(0, 0, b"*4")
        if mask == bytes.fromhex("00000000000060e0"):
            if len(data) == 6 and data[0] <= 9 and data[1:] == b"\0\0\x02*4":
                return ScaleNumber(None, 1, f".{data[0]}".encode("ascii"), 0)
            return None
        if (
            mask == _OLDER_DECIMALS
            and self.version in (b"\x0b\x04", b"\x0d\x04")
            and re.fullmatch(rb"\x00{3}[\x00-\x09]\x00{2}\x02\*4\x00", data)
        ):
            if self.version == b"\x0d\x04":
                opju.note_resaved_layout("colour scale decimals")
            return ScaleNumber(None, 4, f".{data[3]}".encode("ascii"), 3)
        if mask == bytes.fromhex("100000000000bc68") and data.startswith(bytes(7)):
            # Selector present but no string. Adding property 95 shifts the
            # axis decoration fields that immediately follow property 94.
            return ScaleNumber(6, 7, b"*4")
        if mask == bytes.fromhex("00000000000000c0"):
            start = 0
        elif mask in (
            bytes.fromhex("1000000000009ce8"),
            bytes.fromhex("100000000000bce8"),
        ) and data.startswith(bytes(6)):
            start = 6
        elif mask == bytes.fromhex("100000000000fce8") and re.match(
            rb"\x00{4}[\x00-\x0f]\x00{2}", data
        ):
            start = 7
        else:
            return None
        if len(data) < start + 2:
            return None
        selector, size = data[start : start + 2]
        stop = start + 2 + size
        token = data[start + 2 : stop]
        if stop > len(data) or (not start and stop != len(data)):
            return None
        if selector == 0:
            if start != 7 or token != f".{data[4]}".encode("ascii"):
                return None
        elif selector != 5 or not re.fullmatch(
            rb"(?:\.(?:[0-9]|1[0-5])\*?|\*(?:[1-9]|1[0-5]))", token
        ):
            return None
        return ScaleNumber(start, stop, token, 4 if start == 7 else None)

    def write_pen(self, body, edits):
        # Write the entire pen once. Every varint can change subsequent offsets.
        target = self.directed(edits.get("direction"))
        if target is self and edits.keys() == {"direction"}:
            return
        pen = dict(self.pen)
        if "length" in edits or target.arms != self.arms:
            value = edits.get("length", self.appearance()["length"])
            native = nearest_tick_length([target], value)
            if not math.isclose(value, native, rel_tol=1e-12):
                raise opju.OriginFormatError("Colour scale tick length falls between native steps")
            pen[29] = round(target.length_count(native))
        if "mark_color" in edits:
            original = pen.get(30, 0).to_bytes(4, "little")
            pen[30] = int.from_bytes(opju.color_bytes(edits["mark_color"], original), "little")
        if "width" in edits:
            value = edits["width"]
            native, pen[31] = tick_widths(value, self.scale)
            if not math.isclose(value, native, rel_tol=1e-12):
                raise opju.OriginFormatError("Colour scale tick width falls between native steps")
        mask = bytearray(self.mask)
        for bit in pen:
            mask[bit // 8] |= 1 << (bit % 8)
        literal = bytes([len(mask)]) + mask
        payload = (
            self.version
            + bytes([len(literal)])
            + literal
            + opju.encode_varint(target.flags)
            + b"".join(opju.encode_varint(v) for _, v in sorted(pen.items()))
            + self.suffix
        )
        _replace_axis_record(body, self.start, self.end, payload)


def write_edges(body, edges, edits):
    """Resize each edge once, from the end, before the interval and title."""
    pen = {k: v for k, v in edits.items() if k not in ("format", "visible")}
    right = edges["right"]
    if "visible" in edits:
        if type(edits["visible"]) is not bool or edges["left"].labels:
            raise opju.OriginFormatError("Invalid colour scale label visibility")
        flags = right.flags | _LABELS if edits["visible"] else right.flags & ~_LABELS
        if edits.keys() == {"visible"} and right.flags_at is not None:
            # A single switch can preserve the original sparse mask and all
            # dormant fields byte for byte, including unknown suffixes.
            original, end = opju.varint(body, right.flags_at)
            if original != right.flags:
                raise opju.OriginFormatError("Colour scale label record changed")
            encoded = opju.encode_varint(flags)
            if len(encoded) == end - right.flags_at:
                body[right.flags_at : end] = encoded
                return
        right = replace(right, flags=flags)
    if pen:
        edges["left"].write_pen(body, pen)
    if "format" in edits:
        number = right.number_format()
        if number is None:
            raise opju.OriginFormatError("Unresolved colour scale number format")
        right = number.fixed(right, edits["format"])
        body[24] &= ~INHERIT_FORMAT
    right.write_pen(body, edits)


def _replace_axis_record(body, start, end, payload):
    packet = opju.encode_varint(len(payload)) + payload
    delta = len(packet) - (end - start)
    for offset in (112, 136 if body[120] == 4 else 140):
        struct.pack_into("<I", body, offset, struct.unpack_from("<I", body, offset)[0] + delta)
    body[start:end] = packet


@dataclass(frozen=True)
class ScaleInterval:
    """The v4 Y group has its own major step, independent of the palette bins."""

    start: int
    end: int
    step_start: int
    step_end: int
    count: int

    def write(self, body, levels, ticks):
        count = len(ticks)
        if not 2 <= count <= 1024 or ticks != chartmodel.evenly_spaced_ticks(levels, count):
            raise opju.OriginFormatError(
                "Colour scale ticks must divide the displayed limits evenly"
            )
        step = (levels[-1] - levels[0]) / (count - 1)
        if not 0 < step < math.inf:
            raise opju.OriginFormatError("Invalid colour scale tick interval")
        _, pos = opju.varint(body, self.start)
        count_pos = self.step_end + 2
        original, end = opju.varint(body, count_pos)
        if original != self.count:
            raise opju.OriginFormatError("Colour scale interval record changed")
        payload = (
            body[pos : self.step_start]
            + opju.encode_number(step)
            + body[self.step_end : count_pos]
            + opju.encode_varint(count)
            + body[end : self.end]
        )
        _replace_axis_record(body, self.start, self.end, payload)


def _nearest_boundary(levels, value):
    pos = bisect_left(levels, value)
    if pos == 0 or pos == len(levels):
        return levels[0] if pos == 0 else levels[-1]
    lo, hi = levels[pos - 1 : pos + 1]
    return lo if value - lo <= hi - value else hi


def tick_selection_preview(fields, requested, palettes):
    """Offer explicit native positions before changing any live tick or locator mode."""
    patches = []
    seen = set()
    for key in requested:
        field = fields.get(key)
        gid = key[0]
        if not field or field[2] != "scale_ticks" or gid in seen:
            continue
        seen.add(gid)
        sid, _ = field[1]
        facts = palettes.get(sid)
        if not facts or not facts.get("levels") or not facts.get("ticks"):
            raise opju.OriginFormatError("Missing rendered colour scale ticks")
        ticks, levels = facts["ticks"], facts["levels"]
        mode = requested.get((gid, "major_mode"), "fixed")
        # An endpoint displayed as 10 can be stored as the next double
        # above 10. Allow roundoff into the preview only. Writing still
        # requires exact boundary values, including the two endpoints.
        low, high = levels[0], levels[-1]
        epsilon = max(math.ulp(v) for v in (low, high, high - low))
        # MultipleLocator also produces an extra tick outside each limit.
        values = [v for v in ticks if low - epsilon <= v <= high + epsilon]
        if (
            not values
            or len(values) > 1025
            or (mode != "step" and values != ticks)
            or any(a >= b for a, b in zip(values, values[1:]))
        ):
            raise opju.OriginFormatError("No representable native colour scale ticks")
        if ("colorbar:" + sid, "tick_interval") in fields:
            if not 2 <= len(values) <= 1024:
                raise opju.OriginFormatError("Native colour scale requires two to 1024 ticks")
            selected = chartmodel.evenly_spaced_ticks(levels, len(values))
        else:
            selected = [_nearest_boundary(levels, v) for v in values]
        if any(a >= b for a, b in zip(selected, selected[1:])):
            raise opju.OriginFormatError("Select distinct increasing colour scale boundaries")
        if mode != "fixed" or selected != ticks or requested.get((gid, "major_step")):
            patches.extend(
                [
                    make_patch(gid, "major_mode", "fixed"),
                    make_patch(gid, "major_step", 0),
                    make_patch(gid, "major_values", selected),
                ]
            )
    return patches


def resolved_font_edits(fields, defaults, edits, sizes):
    """One font record can be set through the colourbar or its long tick axis.

    Keep the setter that produced the actual label size, before both native
    step preview and encoding. The inspector's rounded value loses precision.
    """
    if not sizes:
        return edits
    groups = {}
    for p in edits:
        key = p["gid"], p["prop"]
        field = fields.get(key)
        if field and field[2] == "scale_fontsize":
            axes = p["gid"].rsplit(".", 1)[0]
            groups.setdefault((axes, field[0]), {})[key] = p["value"]
    shadowed = set()
    for (axes, _span), values in groups.items():
        if axes in sizes and sizes[axes] in values.values():
            shadowed.update(key for key, value in values.items() if value != sizes[axes])
    if not shadowed:
        return edits
    # The planner needs the imported defaults even when a more specific
    # control superseded them. Do not change the panel's override history.
    return [p for p in defaults if (p["gid"], p["prop"]) in shadowed] + [
        p for p in edits if (p["gid"], p["prop"]) not in shadowed
    ]


def tick_widths(value, factor):
    if type(value) not in (int, float) or not 0 < value <= 65535 / 500 * factor:
        raise opju.OriginFormatError("Invalid colour scale tick width")
    count = max(1, math.floor(value / factor * 500 + 0.5))
    return origintext.page_points(count / 500, factor), count


def font_sizes(value, factor):
    """The colour scale stores a whole nominal point size before layer magnification."""
    if type(value) not in (int, float) or not 0 < value <= 32767 or value / factor > 65535:
        raise opju.OriginFormatError("Invalid colour scale font size")
    nominal = max(1, math.floor(value / factor + 0.5))
    return origintext.page_points(nominal, factor), nominal


def tick_length_preview(edges, direction, length):
    """Preserve total length across a direction change, including implicit lengths."""
    pairs = [(edge, edge.directed(direction)) for edge in edges]
    targets = [target for _, target in pairs]
    if length is None:
        for edge, target in pairs:
            if edge.arms != target.arms:
                value = edge.appearance()["length"]
                if not math.isclose(value, nearest_tick_length([target], value), rel_tol=1e-12):
                    return nearest_tick_length(targets, value)
        return None
    nearest = nearest_tick_length(targets, length)
    return None if math.isclose(length, nearest, rel_tol=1e-12) else nearest


def nearest_tick_length(edges, value):
    """The common grid for both edges, in displayed points including both arms of in/out ticks."""
    # Both pens belong to the same layer. An in/out pen doubles its displayed length.
    edges = tuple(edges)
    fine, coarse = min(edges, key=lambda e: e.arms), max(edges, key=lambda e: e.arms)
    if type(value) not in (int, float) or not 0 <= value <= fine.length_in_points(65535):
        raise opju.OriginFormatError("Invalid colour scale tick length")
    limit = 65535 * fine.arms // coarse.arms
    count = math.floor(coarse.length_count(value) + 0.5)
    return coarse.length_in_points(min(count, limit))


_COUNT = bytes.fromhex("0a0409040000a00792010285")
_RESAVED_COUNT = b"\x0d" + _COUNT[1:]


def read(body, *, layer_scale=1, length_scale=1, older=False, numeric_scale=None, coordinates=None):
    """Walk the scale's root, X/Y groups and near/far edge records before reading its pen."""
    v4 = numeric_scale is not None and body[116:124] == bytes.fromhex("69111111 04000100")
    base = 140 if v4 else 144
    if (
        len(body) < base
        or (not v4 and body[116:124] != bytes.fromhex("69111111 06000100"))
        or 116 + struct.unpack_from("<I", body, 112)[0] != len(body)
    ):
        return None
    size = struct.unpack_from("<I", body, base - 4)[0]
    if size > len(body) - base:
        raise opju.OriginFormatError("Invalid colour scale axis extent")
    data = memoryview(body)[base : base + size]
    pos = 0
    edges = {}
    for slot, trailer in enumerate((b"\0\2", b"\0\2", b"\0", b"\0\0", b"\0\2", b"\0", b"\0\0\0")):
        length, start = opju.varint(data, pos)
        end = start + length
        if data[end : end + len(trailer)] != trailer:
            return None
        # Origin 2027 keeps a counted tick group when it upgrades the older block.
        if slot == 4 and numeric_scale is not None and data[start : start + 12] == _RESAVED_COUNT:
            opju.note_resaved_layout("colour scale axis")
            v4 = True
        if v4 and slot == 4:
            record = data[start:end]
            # The Y group stores a step, start/end offsets, and the number of major ticks.
            if record[:12] not in (_COUNT, _RESAVED_COUNT):
                return None
            flags, p = opju.varint(record, 12)
            if flags != 1 << 22 or p >= len(record):
                return None
            step_start = base + start + p
            step, p = opju.decode_number(record, p + 1, record[p])
            step_end = base + start + p
            if p + 3 > len(record) or record[p : p + 2] != b"\0\0":
                return None
            count, p = opju.varint(record, p + 2)
            # Copy Page follows the count even when the cached step is stale.
            if not 2 <= count <= 1024 or not 0 < step < math.inf:
                return None
            numeric_scale.pop("colorbar_ticks", None)
            numeric_scale["colorbar_tick_count"] = count
            if coordinates is not None:
                coordinates["scale_interval"] = ScaleInterval(
                    base + pos, base + end, step_start, step_end, count
                )
        if slot in (5, 6):
            edge = _read_edge(
                base + pos, base + end, data[start:end], layer_scale, older, length_scale
            )
            if edge is None:
                return None
            if v4 and slot == 5:
                number = edge.number_format()
                if number is None or number.count_at != 0:
                    return None
                numeric_scale.update(number.precision)
            edges["right" if slot == 5 else "left"] = edge
        pos = end + len(trailer)
    if pos != len(data):
        return None
    return edges


def _read_edge(begin, end, record, layer_scale=1, older=False, length_scale=1):
    if len(record) < 4 or (
        record[:2] not in (b"\x0b\x04", b"\x0d\x04") and not (older and record[:2] == b"\x0a\x04")
    ):
        return None
    pos = 3 + record[2]
    if pos >= len(record):
        return None
    decoded = opju.property_mask(record)
    if decoded is None or len(decoded) < 4:
        return None
    mask = bytes(decoded)
    # These leading Boolean properties are packed in one integer. A different
    # property before the pen, or a separate major pen, needs its own decoder.
    bits = int.from_bytes(mask, "little")
    if not bits & 1 or bits & ((1 << 28) - (1 << 12)) or bits & (1 << 173):
        return None
    flags_at = end - len(record) + pos
    flags, pos = opju.varint(record, pos)
    pen = {}
    for bit in range(28, 32):
        if bits & (1 << bit):
            pen[bit], pos = opju.varint(record, pos)
    if pen.get(30, 0) > 0xFFFFFFFF:
        raise opju.OriginFormatError("Invalid colour scale pen")
    return ScaleEdge(
        begin,
        end,
        mask,
        flags,
        pen,
        bytes(record[pos:]),
        bytes(record[:2]),
        layer_scale,
        length_scale,
        flags_at,
    )
