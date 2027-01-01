"""Axis title themes, scales and pens embedded in a native OpenGL scene."""

import math
import re
import struct
from dataclasses import dataclass
from xml.parsers import expat

from . import chartmodel, opju, originaxisstyle, originmarks, origintext

_THEME_LIMIT = 1 << 16
_EDGES = {"XB", "XT", "YL", "YR", "ZF", "ZB"}
FONT_FACES = {"weight": "bold", "style": "italic"}
_PATHS = {
    ("1", "619"): "text",
    ("1", "116"): "visible",
    ("1", "117"): "color",
    ("1", "119", "121"): "fontsize",
    ("1", "119", "1103"): "weight",
    ("1", "119", "1104"): "style",
    ("1", "119", "1105"): "underline",
    ("1", "127"): "rotation",
    ("1", "612", "771"): "normal_offset",
    ("1", "612", "772"): "along_offset",
}


def _check(test):
    if not test:
        raise opju.OriginFormatError("Unresolved Origin 3D axis record")


@dataclass
class Theme:
    start: int
    end: int
    xml: bytes
    values: dict
    spans: dict

    def edited(self, edits, as_characters=False):
        xml = self.xml
        replacements = []
        for prop, value in edits.items():
            if prop == "text" and isinstance(value, str):
                # Preserve CDATA, including when the user types its closing delimiter.
                _check(len(value) <= 8192 and "\0" not in value and "\r" not in value)
                value = origintext.math_runs(value, self.values.get("text", ""))
                if not as_characters:
                    value = origintext.native_scripts(value, self.values.get("text", ""))
                content = b"<![CDATA[" + value.encode().replace(b"]]>", b"]]]]><![CDATA[>") + b"]]>"
            elif prop == "visible" and type(value) is bool:
                content = str(int(value)).encode()
            elif prop == "color" and prop in self.values:
                encoded = opju.color_bytes(value, self.values[prop].to_bytes(4, "little"))
                content = str(int.from_bytes(encoded, "little")).encode()
            elif (
                prop in FONT_FACES and prop in self.values and value in ("normal", FONT_FACES[prop])
            ):
                content = b"1" if value == FONT_FACES[prop] else b"0"
            elif prop in ("normal_offset", "along_offset") and type(value) in (int, float):
                _check(math.isfinite(value))
                content = repr(value).encode()
            elif prop in ("fontsize", "rotation") and type(value) in (int, float):
                _check(
                    math.isfinite(value)
                    and (0 < value <= 32767 if prop == "fontsize" else 0 <= value < 360)
                )
                content = repr(value).encode()
            else:
                raise opju.OriginFormatError("Unsupported Origin 3D axis title edit")
            replacements.append((*self.spans[prop], content))
        for start, end, value in sorted(replacements, reverse=True):
            xml = xml[:start] + value + xml[end:]
        _check(len(xml) <= _THEME_LIMIT)
        # Check the exact replacement, including XML character validity, before repacking.
        _theme(xml)
        packed = opju.lz4_literal_prefix(len(xml)) + xml
        return struct.pack("<II", 4 + len(packed), len(xml)) + packed


def _theme(xml):
    xml = xml.removesuffix(b"\0")
    _check(xml.startswith(b"<OriginStorage ") and b"\0" not in xml)
    parser = expat.ParserCreate("UTF-8")
    stack, spans, values = [], {}, {}

    def open_node(tag, attrs):
        if not stack:
            # Version 3 is what Origin 2027 writes; its nodes are the same.
            _check(tag == "OriginStorage" and attrs.get("OThemeVersion") in ("2", "3"))
            if attrs["OThemeVersion"] == "3":
                opju.note_resaved_layout("title theme")
            stack.append(None)
            return
        _check(tag == "e" and "NodeID" in attrs and len(stack) < 24)
        stack.append(attrs["NodeID"])
        if prop := _PATHS.get(tuple(stack[1:])):
            # These known scalar tags have no child elements or additional attributes.
            head = b'<e NodeID="' + attrs["NodeID"].encode() + b'">'
            pos = parser.CurrentByteIndex
            _check(prop not in spans and xml.startswith(head, pos))
            spans[prop] = [pos + len(head)]
            values[prop] = []
        elif len(stack) > 2:
            _check(tuple(stack[1:-1]) not in _PATHS)

    def close_node(tag):
        if prop := _PATHS.get(tuple(stack[1:])):
            spans[prop].append(parser.CurrentByteIndex)
        stack.pop()

    def chars(value):
        if prop := _PATHS.get(tuple(stack[1:])):
            values[prop].append(value)

    parser.StartElementHandler = open_node
    parser.EndElementHandler = close_node
    parser.CharacterDataHandler = chars
    try:
        parser.Parse(xml, True)
        _check(set(_PATHS.values()) - values.keys() <= {"color", "underline", *FONT_FACES})
        values = {k: "".join(v) for k, v in values.items()}
        _check(values["visible"] in ("0", "1") and len(values["text"]) <= 8192)
        values["visible"] = values["visible"] == "1"
        for key in ("underline", *FONT_FACES):
            if key in values:
                values[key] = {"0": False, "1": True}.get(values[key])
        if "color" in values:
            pen = int(values["color"])
            _check(-(1 << 31) <= pen < 1 << 32)
            values["color"] = pen & 0xFFFFFFFF
        for key in ("fontsize", "rotation", "normal_offset", "along_offset"):
            values[key] = float(values[key])
            _check(math.isfinite(values[key]))
        _check(0 < values["fontsize"] <= 32767)
    except (expat.ExpatError, ValueError) as exc:
        raise opju.OriginFormatError("Invalid Origin 3D axis title theme") from exc
    return values, spans


def records(obj, *, inherited_edges=()):
    """Walk length-delimited children of this scene, independent of their absolute file offsets."""

    def word(pos):
        _check(0 <= pos <= len(obj) - 4)
        return struct.unpack_from("<I", obj, pos)[0]

    def section(pos, kind, limit):
        end = pos + 4 + word(pos)
        _check(pos + 12 <= end <= limit and (word(pos + 4), word(pos + 8)) == (kind, 65536))
        return end

    settings = 13 + word(9)
    parent = section(settings, 0x11111154, len(obj))
    end = section(parent, 0x11111160, len(obj))
    axes = parent + 16
    tail = section(axes, 0x11111155, end)
    _check(word(parent + 12) == 2 and word(axes + 12) == 6)
    pos, found, titles, uids = axes + 16, set(), {}, set()
    for _ in _EDGES:
        _check(word(pos) == 65541 and word(pos + 4) == 3)
        tag = obj[pos + 8 : pos + 10].decode("ascii", errors="replace")
        start = pos + 11
        _check(tag in _EDGES - found and obj[start - 1] == 0)
        found.add(tag)
        packed, size = word(start), word(start + 4)
        style = start + 4 + packed
        _check(packed > 4 and 0 < size <= _THEME_LIMIT and style + 44 <= tail)
        _check(struct.unpack_from("<5I", obj, style) == (0, 1, 32, 0x11111127, 65536))
        uid = word(style + 20)
        if uid:
            _check(uid not in uids)
            uids.add(uid)
        # A primary axis may render its stored default theme without an object UID.
        if uid or tag in inherited_edges:
            xml = bytes(opju.lz4_block(obj, start + 8, style, size, limit=_THEME_LIMIT))
            values, spans = _theme(xml)
            titles[tag] = Theme(start, style, xml, values, spans)
        pos = style + 44
    _check(pos + 4 == tail and word(pos) == 0)
    return titles, (parent, axes)


def write(obj, edits, as_characters=()):
    titles, lengths = records(obj, inherited_edges=edits)
    _check(edits.keys() <= titles.keys())
    for edge in sorted(edits, key=lambda name: titles[name].start, reverse=True):
        theme = titles[edge]
        encoded = theme.edited(edits[edge], edge in as_characters)
        delta = len(encoded) - (theme.end - theme.start)
        obj[theme.start : theme.end] = encoded
        for at in lengths:
            struct.pack_into("<I", obj, at, struct.unpack_from("<I", obj, at)[0] + delta)


def _floor_dimension(axis, sides, values, flags, default_format):
    """Resolve per-axis label and grid ownership on the two fixed floor edges."""
    membership, data = values(axis) if axis else (b"", b"")
    bits = int.from_bytes(membership, "little")
    if unknown := bits & ~sum(1 << bit for bit in (2, 93, 117)):
        opju.note_unread("axis_format")
    pos = 0
    if bits & 4:
        axis_flags, pos = opju.varint(data, pos)
        if axis_flags & (1 << 18):
            opju.note_unread("axis_format")
            return None  # independently enabled grid pen
    formatter = default_format
    # 标志字与数字格式之间多出的项长度不明，格式沿用整层的。
    if bits & (1 << 93) and not unknown & (((1 << 93) - 1) ^ ((1 << 18) - 1)):
        formatter, pos = opju.varint(data, pos)
    visibility = []
    for edge in sides:
        mask, payload = values(edge) if edge else (b"", b"")
        local = int.from_bytes(mask, "little")
        if local & ~(3 | (1 << 92)):
            opju.note_unread("axis_format")
        enabled = flags
        if local & 3:
            override, _ = opju.varint(payload, 0)
            enabled = (flags & ~((local & 3) << 16)) | (override & ((local & 3) << 16))
        labels = bool(enabled & (1 << 17))
        if labels and local & (1 << 92):
            opju.note_unread("axis_format")
            return None  # explicit labels for this edge have their own table
        line = bool(enabled & (1 << 16))
        if line:
            visibility.append("both" if labels else "line")
        else:
            visibility.append("labels" if labels else "none")
    return visibility, formatter, not bool(bits & 4)


def _section_grid_axis(dimension, axis, native, slot, values):
    """Read only the grid fields of a projected section, after detaching tick styles."""
    if not slot:
        return None
    mask, data = values(axis) if axis else (b"", b"")
    bits = int.from_bytes(mask, "little")
    # A second ordinate has its own locator and title. Its depth ruling
    # independently suppresses the depth lines even when the grid is on.
    allowed = 3 | sum(1 << k for k in (135, 136, 157, 159, 201))
    if dimension == "y":
        allowed |= 1 << 88
    if dimension == "z":
        allowed |= sum(1 << k for k in (2, 38, 42, 43, 94))
    if bits & ~allowed:
        # 不认识的项只提示；认得的开关和墨色照读。
        opju.note_unread("axis_format")
    if bits & 4:
        if opju.varint(data, 0)[0] & (1 << 18):
            opju.note_unread("axis_format")
            return None
        return dict(depth=False)
    if not bits & (1 << 38):
        return {}
    # Property 38 precedes all other retained scalar overrides. Locate it
    # in the original record, including the unstripped flag word and tick pens.
    offset = (
        len(slot.header)
        + len(slot.flags)
        + sum(len(v) for k, v in slot.scalars if k < _AFTER_LABEL)
    )
    color, stop = opju.varint(native, offset)
    if color > 0xFFFFFFFF:
        return None
    try:
        ink = opju.color(color.to_bytes(4, "little"), 0)
    except opju.OriginFormatError:
        # Reported only where the depth ruling is drawn.
        return dict(depth_unreadable=True)
    return dict(
        depth_color=ink,
        local_color=dict(
            frame=slot.frame, table=slot.table, record=native, span=(offset, stop), color=color
        ),
    )


def _waterfall_edges(axis, near, far, values, flags):
    """Resolve line and label inheritance from scene to dimension to edge."""

    def visibility(record, inherited, allowed):
        if not record:
            return inherited
        mask, data = values(record)
        bits = int.from_bytes(mask, "little")
        if bits & ~allowed:
            # 不认识的一项只在提示里说明；线和标签的开关照读，整条棱不因此丢掉。
            opju.note_unread("axis_format")
            if bits & ~allowed & _ARM_MASK:
                return None
        if bits & (3 | _ARM_MASK):
            local, _ = opju.varint(data, 0)
            if local & ((bits & _ARM_MASK) << 18):
                # 单侧另开的刻度臂不能并进整根轴：不套这套刻度尺，但要说一声。
                opju.note_unread("axis_format")
                return None
            enabled = (bits & 3) << 16
            return inherited & ~enabled | local & enabled
        return inherited

    # Directional pens and arms are separated by _directional_ticks. Leave
    # independent locators, number formats and label tables to their own readers.
    axis_flags = visibility(
        axis, flags, 3 | sum(1 << k for k in (38, 42, 43, 135, 136, 157, 159, 201))
    )
    if axis_flags is None:
        return None
    components = []
    for edge, allowed in ((near, 3 | _EDGE_LABEL_MASK), (far, 3 | _ARM_MASK)):
        current = visibility(edge, axis_flags, allowed)
        if current is None:
            return None
        mode = (current >> 16) & 3
        components.append(("none", "line", "labels", "both")[mode])
    if not far:
        components[1] = "none"
    return components


def _plane_axis(record, values, flags, color, width, style, formatter):
    """Read scalar overrides used by a categorical XYY frame with independent grid pens."""
    mask, data = values(record) if record else (b"", b"")
    bits = int.from_bytes(mask, "little")
    # The first word packs all enabled Boolean properties. The remaining fields
    # in this axis version are varints in property order.
    scalars = (30, 38, 39, 40, 93, 117, 135, 136, 159, 201)
    unknown = bits & ~((1 << 18) - 1 | sum(1 << k for k in scalars))
    if unknown:
        opju.note_unread("axis_format")
        # 只读排在第一个不认识的项之前的值，之后的位置对不上。
        scalars = tuple(k for k in scalars if 1 << k < unknown & -unknown)
    pos = 0
    if bits & ((1 << 18) - 1):
        local, pos = opju.varint(data, pos)
        visibility = (bits & 7) << 16
        flags = flags & ~visibility | local & visibility
    fields = {}
    for k in scalars:
        if bits & (1 << k):
            fields[k], pos = opju.varint(data, pos)
    color, width, style = fields.get(38, color), fields.get(39, width), fields.get(40, style)
    if (
        not unknown
        and pos != len(data)
        or not 0 <= color <= 0xFFFFFFFF
        or not 0 < width <= 65535
        or style >= len(opju.LINESTYLES)
    ):
        opju.note_unread("axis_format")
        return None
    return dict(
        line=bool(flags & (1 << 16)),
        labels=bool(flags & (1 << 17)),
        inherited_ticks=not bits & ~((1 << 117) | (1 << 159)),
        format=fields.get(93, formatter),
        grid=dict(
            visible=bool(flags & (1 << 18)),
            color=opju.color(color.to_bytes(4, "little"), 0),
            linewidth=width / 500,
            linestyle=opju.LINESTYLES[style],
        ),
    )


# Each override lives in the same sparse record as axis placement, grid and
# numeric formatting. Assemble the record once even when several fields resize.
_TICK_FIELDS = {
    "minor_length": 28,
    "length": 29,
    "axline_color": 30,
    "axline_width": 31,
    "color": 34,
    "fontsize": 35,
    "rotation": 36,
    "mark_color": 171,
    "minor_mark_color": 172,
    "width": 173,
    "minor_width": 174,
}
PEN_WIDTHS = {"axline_width", "width", "minor_width"}
LINKED_PENS = {"color", "mark_color", "minor_mark_color", "width", "minor_width"}


def _parent_marks(mask, payload, pos):
    """Read the two mark pens after the packed display options and three offsets."""
    display = bytes.fromhex("00000000000000000000feff0300feff0300656500000002010014ff")
    if (
        mask[20:22] not in (b"\x6f\xff", b"\x6f\x07")
        or payload[pos : pos + len(display)] != display
    ):
        return {}
    pos += len(display)
    for _ in range(3):
        _check(pos < len(payload))
        _, pos = opju.decode_number(payload, pos + 1, payload[pos])
    for _ in range(5):
        _, pos = opju.varint(payload, pos)
    if payload[pos : pos + 1] != b"\xff":
        return {}
    pos += 1
    for _ in range(6):
        _, pos = opju.varint(payload, pos)
    if mask[21] == 7:
        # No root pen records. Both tick levels inherit their axis line
        # until a direction supplies an independent colour or width.
        ink = int.from_bytes(originaxisstyle.INHERITED_INK, "little")
        return {171: ink, 172: ink, 173: originaxisstyle.AUTO, 174: originaxisstyle.AUTO}
    pens = {}
    for k in range(171, 175):
        pens[k], pos = opju.varint(payload, pos)
    return pens


# Direction selectors are properties 6..9. The packed Boolean word skips
# two positions before these pairs (minor 24..25, major 26..27).
_ARM_FIELDS = {"length": 8, "minor_length": 6}
_ARM_MASK = sum(3 << bit for bit in _ARM_FIELDS.values())
# Local label weight shares the arm flag word. The rotation that follows
# the point size is a separate signed (zigzag) count of tenths of a degree.
_BOLD_MASK = 1 << 10
_TICK_FLAGS = _ARM_MASK | _BOLD_MASK
_AFTER_LABEL = _TICK_FIELDS["rotation"] + 1
# 轴的某一侧自己记的标签属性：加粗 10、白底 11、偏移 13、颜色 34、字号 35、转角 36、
# 字体 37、除以系数 82、小数位 85/86、数字格式 94/95、公式 113。它们都不改线和标签的开关。
_EDGE_LABEL_MASK = sum(1 << k for k in (10, 11, 13, 34, 35, 36, 37, 82, 85, 86, 94, 95, 113))
_FONT, _DIVIDE_BY, _PLACES_SWITCH, _PLACES, _NUMBER_FORMAT, _FORMULA = 37, 82, 85, 86, 94, 113


def _edge_labels(mask, data):
    """Read the label style one edge keeps for itself; say so when part of it is not drawn.

    "divisor" is not a tick property: the camera carries it beside the other scales.
    """
    bits = int.from_bytes(mask, "little")
    if not bits & _EDGE_LABEL_MASK:
        return {}
    # A local scale carries numeric payloads ahead of the label scalars.
    if (bits >> 18) & 0x3FF:
        opju.note_unread("axis_format")
        return {}
    style, pos, local = {}, 0, 0
    if bits & ((1 << 18) - 1):
        local, pos = opju.varint(data, 0)
        if bits & _BOLD_MASK:
            style["weight"] = "bold" if local & (_BOLD_MASK << 18) else "normal"
        if bits & (3 << 11):
            opju.note_unread("axis_format")  # 白底、偏移
    for k in range(28, bits.bit_length()):
        if not bits & (1 << k) or k == _PLACES_SWITCH:
            continue
        if k in (_DIVIDE_BY, _FORMULA):
            text = data[pos + 1 : pos + 1 + data[pos]] if pos < len(data) else b""
            pos += 1 + len(text)
            divisor = _divisor(text) if k == _DIVIDE_BY else None
            if divisor is None:
                opju.note_unread("axis_format")
            elif divisor != 1:  # 除以 1 等于没设
                style["divisor"] = divisor
            continue
        if not (28 <= k < _AFTER_LABEL or k in (_FONT, _PLACES, _NUMBER_FORMAT)):
            # 长度不知道的项之后读不下去；认得的部分照用。
            opju.note_unread("axis_format")
            break
        value, pos = opju.varint(data, pos)
        if k == _TICK_FIELDS["fontsize"]:
            _check(0 < value <= 32767 * 20)
            style["fontsize"] = value / 20
        elif k == _TICK_FIELDS["rotation"]:
            angle = (value >> 1) ^ -(value & 1)
            if -3600 <= angle <= 3600:
                style["rotation"] = angle / 10
        elif k == _TICK_FIELDS["color"]:
            try:
                style["color"] = opju.color(value.to_bytes(4, "little"), 0)
            except (OverflowError, opju.OriginFormatError):
                opju.note_unread("axis_format")
        elif k == _PLACES and (fmt := originaxisstyle.tick_formats(False).get((0x80, value))):
            style["format"] = fmt
        else:
            opju.note_unread("axis_format")
    return style


def _divisor(text):
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) and value else None


def _tick_mask(mask):
    """Count zero runs in a small axis mask using the native sparse token layout."""
    _check(len(mask) <= 64)
    result = bytearray()
    start = 0
    for run in re.finditer(rb"\x00{3,}", mask):
        if start < run.start():
            result.append(run.start() - start)
            result.extend(mask[start : run.start()])
        result.append(128 + len(run[0]) - 3)
        start = run.end()
    if start < len(mask):
        result.append(len(mask) - start)
        result.extend(mask[start:])
    return bytes([len(result)]) + result


@dataclass(frozen=True)
class TickStyle:
    table: int
    frame: tuple[int, int]
    header: bytes
    mask: bytes
    flags: bytes
    scalars: tuple[tuple[int, bytes], ...]
    suffix: bytes
    effective_flags: int
    major_length: int
    minor_length: int
    number_format: str | None

    @staticmethod
    def nearest(value):
        _check(type(value) in (float, int) and 0 < value <= 32767)
        return max(1, math.floor(value * 20 + 0.5)) / 20

    @staticmethod
    def nearest_width(value):
        _check(type(value) in (float, int) and 0 < value <= (originaxisstyle.AUTO - 1) / 500)
        return max(1, math.floor(value * 500 + 0.5)) / 500

    def direction(self, prop):
        code = (self.effective_flags >> (_ARM_FIELDS[prop] + 18)) & 3
        return originmarks.DIRECTIONS[code]

    def arms(self, prop, direction=None):
        current = self.direction(prop)
        return chartmodel.tick_mark_arms(direction or current) if current else 0

    def total_length(self, prop):
        units = self.minor_length if prop == "minor_length" else self.major_length
        return units * self.arms(prop) / 10

    def implicit_lengths(self, direction):
        # A direction-only edit preserves the displayed total, even when
        # switching between one arm and two. Hidden levels stay hidden.
        return {
            prop: self.total_length(prop)
            for prop in _ARM_FIELDS
            if self.arms(prop) != self.arms(prop, direction)
        }

    def nearest_length(self, prop, value, direction=None):
        arms = self.arms(prop, direction)
        _check(arms and type(value) in (int, float) and 0 <= value <= 6553.5 * arms)
        return math.floor(value * 10 / arms + 0.5) * arms / 10

    def record(self, fields, *, direction=None, weight=None, strip_styles=False):
        bits = original = int.from_bytes(self.mask, "little")
        flags = self.flags
        if strip_styles or direction is not None or weight is not None:
            local = opju.varint(flags, 0)[0] if flags else 0
            if strip_styles:
                bits &= ~_TICK_FLAGS
                local &= ~(_TICK_FLAGS << 18)
            if weight is not None:
                _check(weight in ("normal", "bold"))
                bits |= _BOLD_MASK
                local &= ~(_BOLD_MASK << 18)
                if weight == "bold":
                    local |= _BOLD_MASK << 18
            if direction is not None:
                _check(direction in originmarks.DIRECTIONS[1:])
                for prop, bit in _ARM_FIELDS.items():
                    if self.arms(prop) and self.direction(prop) != direction:
                        bits |= 3 << bit
                        shift = bit + 18
                        local = (local & ~(3 << shift)) | (
                            originmarks.DIRECTIONS.index(direction) << shift
                        )
            flags = opju.encode_varint(local) if bits & ((1 << 18) - 1) else b""
        data = dict(self.scalars)
        for k, encoded in fields.items():
            if encoded is None:
                bits &= ~(1 << k)
                data.pop(k, None)
            else:
                bits |= 1 << k
                data[k] = encoded
        payload = flags + b"".join(data[k] for k in sorted(data)) + self.suffix
        if not bits:
            _check(not payload)
            return b""
        header = self.header
        if bits != original:
            n = max(5, len(self.mask), (bits.bit_length() + 7) // 8)
            header = header[:2] + _tick_mask(bits.to_bytes(n, "little"))
        return header + payload

    def write(self, obj, edits):
        fields = {}
        edits = dict(edits)
        direction = edits.pop("direction", None)
        weight = edits.pop("weight", None)
        if direction is not None:
            edits = self.implicit_lengths(direction) | edits
        if "format" in edits:
            _check(self.number_format is not None)
            fmt = edits.pop("format")
            if fmt == "auto":
                fields.update({94: None, 95: None})
            else:
                places = originaxisstyle.fixed_tick_places(fmt)
                fields[94] = b"\x05"
                fields[95] = b"\x02." + str(places).encode("ascii")
        for prop, value in edits.items():
            k = _TICK_FIELDS[prop]
            if value is None and prop in LINKED_PENS:
                units = (
                    originaxisstyle.AUTO
                    if prop in PEN_WIDTHS
                    else int.from_bytes(originaxisstyle.INHERITED_INK, "little")
                )
            elif prop == "rotation":
                _check(type(value) in (float, int) and -360 <= value <= 360)
                angle = round(value * 10)
                _check(angle / 10 == value)
                units = (angle << 1) ^ (angle >> 31)
            elif prop == "fontsize":
                _check(self.nearest(value) == value)
                units = round(value * 20)
            elif prop in PEN_WIDTHS:
                _check(self.nearest_width(value) == value)
                units = round(value * 500)
            elif prop.endswith("color"):
                old = dict(self.scalars).get(k)
                ink = opju.varint(old, 0)[0] if old else 0
                units = int.from_bytes(opju.color_bytes(value, ink.to_bytes(4, "little")), "little")
            else:
                _check(self.nearest_length(prop, value, direction) == value)
                units = round(value * 10 / self.arms(prop, direction))
            fields[k] = opju.encode_varint(units)
        _replace_record(
            obj,
            dict(table=self.table, frame=self.frame),
            self.record(fields, direction=direction, weight=weight),
        )


def _directional_ticks(record, values, root, mask_length, flags, table, frame, parent_ticks):
    """Split only the known scalars. Preserve every unrelated field byte for byte."""
    mask, data = values(record) if record else (bytes(mask_length), b"")
    bits = int.from_bytes(mask, "little")
    # Properties 0..17 share a flag word. A local scale (18..27) has its
    # own variable-length numeric payload and cannot be skipped as scalars.
    if (bits >> 18) & 0x3FF:
        return record, None, {}, False
    start = 0
    if bits & ((1 << 18) - 1):
        local, start = opju.varint(data, start)
        enabled = (bits & _TICK_FLAGS) << 18
        flags = (flags & ~enabled) | (local & enabled)
    cursor = start
    numbers, scalars = {}, []

    def read_scalars(keys):
        nonlocal cursor
        for k in keys:
            if bits & (1 << k):
                numbers[k], end = opju.varint(data, cursor)
                scalars.append((k, bytes(data[cursor:end])))
                cursor = end

    read_scalars(range(28, _AFTER_LABEL))
    # Grid scalars precede the selector and its counted token. Decoration
    # and placement follow them, but their order need not match the mask.
    # Preserve both sides as opaque spans, only crossing known sizes.
    middle = {k for k in range(_AFTER_LABEL, 171) if bits & (1 << k)}
    if 88 in middle and bits & (1 << 2):
        middle.remove(88)  # packed in the leading flag word
    surrounding = middle - {94, 95}
    has_marks = surrounding <= {38, 39, 40, 93, 117, 135, 136, 159} or surrounding in (
        {38, 42, 43},
        {42, 43, 157},
        {135, 136, 157},
    )

    def opaque(first, stop):
        nonlocal cursor
        begin = cursor
        for k in middle:
            if first <= k < stop:
                _, cursor = opju.varint(data, cursor)
        if cursor > begin:
            scalars.append((first, bytes(data[begin:cursor])))

    number_format = None
    if has_marks:
        opaque(_AFTER_LABEL, 93)
        # Worksheet categories can share a numeric depth axis. Its explicit
        # numeric selector (93 = 0) must survive setting and clearing decimals.
        read_scalars((93,))
        numeric = numbers.get(93, 0) == 0
        if numeric and not middle & {94, 95}:
            number_format = "auto"
        elif (
            numeric and middle & {94, 95} == {94, 95} and data[cursor : cursor + 3] == b"\x05\x02."
        ):
            _check(cursor + 4 <= len(data))
            places = data[cursor + 3] - ord("0")
            number_format = originaxisstyle.tick_formats(False).get((0x80, places))
            _check(number_format is not None)
            scalars.extend(
                ((94, bytes(data[cursor : cursor + 1])), (95, bytes(data[cursor + 1 : cursor + 4])))
            )
            cursor += 4
        else:
            # Other selectors can encode two scalar fields, e.g. a time
            # display. Do not repurpose them as decimal format strings.
            opaque(94, 96)
        opaque(96, 171)
        read_scalars(range(171, 175))
        if not bits >> 175:
            _check(cursor == len(data))
    slot = TickStyle(
        table,
        frame,
        bytes(record[: 3 + record[2]] if record else root[:2]),
        bytes(mask),
        bytes(data[:start]),
        tuple(scalars),
        bytes(data[cursor:]),
        flags,
        numbers.get(29, parent_ticks[29]),
        numbers.get(28, parent_ticks[28]),
        number_format,
    )
    styles = [k for k in _TICK_FIELDS.values() if has_marks or k < 171]
    if number_format is not None:
        styles.extend((94, 95))
    return slot.record(dict.fromkeys(styles), strip_styles=True), slot, numbers, has_marks


def _tick_properties(slot, local, parent, edges):
    """Resolve each shared property independently, without flattening edge-specific pens."""
    props = {}
    if slot.number_format is not None and not edges & (7 << 93):
        props["format"] = None if slot.number_format == "auto" else slot.number_format
    if not edges & _BOLD_MASK:
        props["weight"] = "bold" if slot.effective_flags & (_BOLD_MASK << 18) else None
    for prop, k in _TICK_FIELDS.items():
        if edges & (1 << k) or k not in parent:
            continue
        value = local.get(k, parent[k])
        if prop == "rotation":
            angle = (value >> 1) ^ -(value & 1)
            if -3600 <= angle <= 3600:
                props[prop] = angle / 10 if angle else None
        elif prop == "fontsize":
            _check(0 < value <= 32767 * 20)
            props[prop] = value / 20
        elif prop in PEN_WIDTHS:
            if prop in LINKED_PENS and value == originaxisstyle.AUTO:
                if "axline_width" in props:
                    props[prop] = None
            elif 0 < value < originaxisstyle.AUTO:
                props[prop] = value / 500
        elif prop.endswith("color"):
            _check(value <= 0xFFFFFFFF)
            ink = value.to_bytes(4, "little")
            if prop in LINKED_PENS and ink == originaxisstyle.INHERITED_INK:
                if "axline_color" in props:
                    props[prop] = None
                continue
            try:
                props[prop] = opju.color(ink, 0)
            except opju.OriginFormatError:
                if ink != opju.AUTO_COLOR:
                    opju.note_unread("axis_format")
                continue  # Automatic inks have no single RGB control.
        elif slot.arms(prop) and value <= 65535:
            props[prop] = slot.total_length(prop)
    if "length" in props and not edges & _ARM_MASK:
        props["direction"] = None  # the two source levels can point in different directions
    return props


def axis_settings(
    obj,
    frames,
    *,
    ordinate=None,
    grid=None,
    secondary_z=None,
    floor=None,
    worksheet_xyz=False,
    plane_axes=None,
    waterfall=None,
    surface=None,
    minor_ticks=None,
    tick_styles=None,
    edge_labels=None,
):
    """Read the shared axis style and its three separately framed directional overrides."""
    parent, _ = frames
    after = parent + 4 + struct.unpack_from("<I", obj, parent)[0]
    _check(after + 16 <= len(obj))
    total, tag, version, count = struct.unpack_from("<4I", obj, after)
    _check(
        (tag, version) == (0x1111115E, 65543)
        and 16 + count == total
        and after + 4 + total <= len(obj)
    )
    body = obj[after + 16 : after + 16 + count]

    def entry(pos):
        length, begin = opju.varint(body, pos)
        end = begin + length
        _check(end < len(body) and body[end] == 0)
        return body[begin:end], end + 1

    def values(record):
        _check(
            (
                record[:2] in (b"\x0a\x04", b"\x0d\x04")
                or surface is not None
                and record[:2] == b"\x0b\x04"
            )
            and len(record) >= 3
        )
        end = 3 + record[2]
        _check(end <= len(record))
        mask = opju.property_mask(record)
        _check(mask is not None)
        return mask, record[end:]

    root, p = entry(0)
    mask, payload = values(root)
    # The XYY and XYZ versions use the same scalar payload through property 159.
    # The XYZ root additionally enables Boolean properties 26 and 27 in the mask.
    _check(
        mask[:20]
        in (
            bytes.fromhex("ffff67f0fffffffffffffff9ff6ffeff7ffeffff"),
            bytes.fromhex("ffff67fcfffffffffffffff9ff6ffeff7ffeffff"),
        )
    )
    cursor = 0

    def scalar():
        nonlocal cursor
        value, cursor = opju.varint(payload, cursor)
        return value

    def number():
        nonlocal cursor
        _check(cursor < len(payload))
        _, cursor = opju.decode_number(payload, cursor + 1, payload[cursor])

    # Store offsets relative to the root record. Native scalar sizes can change on edit.
    payload_offset = len(root) - len(payload)
    spans = {}

    def field(name):
        start = cursor
        value = scalar()
        spans[name] = (payload_offset + start, payload_offset + cursor)
        return value

    flags = field("visible")
    for _ in range(3):
        scalar()
    number()
    number()
    scalar()
    for _ in range(4):
        number()
    parent_ticks = {k: scalar() for k in range(28, _AFTER_LABEL)}
    minor_length = parent_ticks[28] / 10
    tick_length = parent_ticks[29] / 10
    tick_size = parent_ticks[35] / 20
    scalar()
    grid_color = field("color")
    grid_width = field("linewidth")
    grid_style = field("linestyle")
    for _ in range(10):
        scalar()
    inherited = True
    local_visibility = None
    root_frame = (after + 16, after + 16 + p - 1)
    n = scalar()
    _check(cursor + n <= len(payload))
    cursor += n
    # Default unbound formatter, independent tick rows and label-table settings.
    # Non-empty table/formatter extensions have their own counted payloads.
    fixed = bytes.fromhex(
        "0000000000000000000100000000fcffffff0f0000000000000000000000000064000000000002"
    )
    actual = payload[cursor : cursor + len(fixed)]
    if (
        surface is not None
        and payload[cursor : cursor + 32] == fixed[:29] + bytes.fromhex("050002")
        and payload[cursor + 32 : cursor + 34] == b"DM"
    ):
        _check(payload[cursor + 34 : cursor + 34 + len(fixed) - 32] == fixed[32:])
        surface["format"] = "degrees_minutes"
        cursor += 2
        actual = fixed
    _check(
        actual == fixed
        or (worksheet_xyz or secondary_z is not None)
        and actual == fixed[:28] + b"\x08" + fixed[29:]
    )
    cursor += len(fixed)
    corners = scalar()
    parent_marks = _parent_marks(mask, payload, cursor)
    _check(0 < tick_size <= 32767 and body[p : p + 1] == b"\3")
    p += 1
    dimensions = {}
    floor_dims = {}
    section_axes = {}
    for dimension in "xyz":
        axis_at = p
        native_axis, p = entry(p)
        axis_frame = after + 16 + axis_at, after + 16 + p - 1
        axis, slot, local_ticks, has_marks = _directional_ticks(
            native_axis, values, root, len(mask), flags, after, axis_frame, parent_ticks
        )
        _check(body[p : p + 1] == b"\2")
        near, p = entry(p + 1)
        far_at = p
        far, p = entry(p)
        if edge_labels is not None:
            for side, record in (("near", near), ("far", far)):
                if record and (style := _edge_labels(*values(record))):
                    edge_labels[dimension, side] = style
        if waterfall is not None and grid is not None:
            section_axes[dimension] = _section_grid_axis(dimension, axis, native_axis, slot, values)
        if waterfall is not None and slot and actual[28] == 0:
            waterfall[dimension] = _waterfall_edges(axis, near, far, values, flags)
        if tick_styles is not None and slot:
            edge_bits = 0
            # Opposite bare rulings cannot override the primary tick direction.
            for edge in (near, far):
                if edge:
                    edge_bits |= int.from_bytes(values(edge)[0], "little")
            if waterfall is not None and waterfall.get(dimension) in (
                ["both", "line"],
                ["both", "none"],
            ):
                edge_bits &= ~_ARM_MASK
            tick_styles[dimension] = (
                slot,
                _tick_properties(
                    slot,
                    local_ticks,
                    parent_ticks | parent_marks if has_marks else parent_ticks,
                    edge_bits,
                ),
            )
        if plane_axes is not None and not near and not far:
            if info := _plane_axis(
                axis, values, flags, grid_color, grid_width, grid_style, actual[28]
            ):
                plane_axes[dimension] = info
        if floor is not None and dimension in "xz":
            floor_dims[dimension] = _floor_dimension(axis, (near, far), values, flags, actual[28])
        if surface is not None:
            # The horizontal axes inherit the root's tick style. A local
            # Boolean flag disables the vertical edge and both sets of labels.
            if near or far or (dimension != "z" and axis):
                surface["independent_edges"] = True
            if dimension == "z" and native_axis:
                # Identify the untouched vertical-edge preset before factoring
                # out horizontal tick overrides. Its signature includes bit 7.
                membership, data = values(native_axis)
                flags_here, _ = opju.varint(data, 0)
                surface["hidden_z"] = bool(membership[0] == 128 and flags_here == 1 << 25)
        if grid is not None:
            # An axis or edge with independent settings may replace the root's pen.
            # Numeric formatting (117) and automatic edge placement (159) do not.
            for role, local in enumerate((axis, near, far)):
                if not local:
                    continue
                membership, data = values(local)
                bits = int.from_bytes(membership, "little")
                if (
                    worksheet_xyz
                    and dimension == "z"
                    and role == 0
                    and bits in ((1 << 2) | (1 << 93), (1 << 2) | (1 << 93) | (1 << 159))
                    and not flags & (1 << 18)
                ):
                    local_flags, n = opju.varint(data, 0)
                    # This axis overrides visibility. The root owns the colour, width and dash.
                    tail = n + 1
                    if bits & (1 << 159):
                        _, tail = opju.varint(data, tail)
                    _check(
                        not local_flags & ~(1 << 18)
                        and data[n : n + 1] == b"\0"
                        and tail == len(data)
                    )
                    # The flag word always starts the original payload, even
                    # if directional styles were separated for decoding.
                    prefix = 3 + native_axis[2]
                    packed_flags, stop = opju.varint(native_axis, prefix)
                    local_visibility = dict(
                        flags=packed_flags,
                        record=native_axis,
                        span=(prefix, stop),
                        frame=axis_frame,
                        table=after,
                    )
                else:
                    inherited &= not (bits & ~((1 << 117) | (1 << 159)))
        other_scale = {"y": ordinate, "z": secondary_z}.get(dimension)
        if far and other_scale is not None:
            membership, data = values(far)
            bits = int.from_bytes(membership, "little")
            if bits & (1 << 19):
                # The first scalar combines the Boolean axis flags. The next
                # three fields own the independent linear scale, in axis units.
                _check(bits & ((1 << 25) - 1) == sum(1 << b for b in (2, 19, 20, 21, 23, 24)))
                mode, cursor = opju.varint(data, 0)
                _check(mode == 0x30000)
                begin = cursor
                numbers = []
                for _ in range(3):
                    _check(cursor < len(data))
                    number_start = cursor
                    value, cursor = opju.decode_number(data, cursor + 1, data[cursor])
                    numbers.append(value)
                tick_mode, pos = opju.varint(data, cursor)
                minor, minor_end = opju.varint(data, pos)
                low, high, step = numbers
                _check(all(map(math.isfinite, numbers)) and low < high and step > 0)
                _check(tick_mode == 0 and minor <= 255)
                prefix = len(far) - len(data)
                other_scale.update(
                    limits=[low, high],
                    step=step,
                    minor=minor,
                    table=after,
                    frame=(after + 16 + far_at, after + 16 + p - 1),
                    record=far,
                    numbers=(prefix + begin, prefix + cursor),
                    step_span=(prefix + number_start, prefix + cursor),
                    minor_span=(prefix + pos, prefix + minor_end),
                )
        _check(body[p : p + 1] == b"\0")
        p += 1
        selection = corners
        if axis:
            membership, data = values(axis)
            if dimension == "z" and ordinate and membership[0] & 7 == 7:
                zflags, _ = opju.varint(data, 0)
                ordinate["depth_labels"] = bool(zflags & (3 << 16))
            if len(membership) > 19 and membership[19] & 128:
                # A local position replaces the inherited field when its enable bit is set.
                bits = int.from_bytes(membership, "little")
                if bits in (1 << 159, (1 << 159) | (1 << 117)):
                    local, end = opju.varint(data, 0)
                    if bits & (1 << 117):
                        _, end = opju.varint(data, end)
                    _check(end == len(data))
                elif (
                    worksheet_xyz and dimension == "z" and bits == (1 << 2) | (1 << 93) | (1 << 159)
                ):
                    _, at = opju.varint(data, 0)
                    _check(data[at : at + 1] == b"\0")
                    local, end = opju.varint(data, at + 1)
                    _check(end == len(data))
                elif (
                    dimension == "z"
                    and secondary_z is not None
                    and bits == sum(1 << b for b in (2, 88, 93, 159))
                ):
                    local_flags, start = opju.varint(data, 0)
                    _, start = opju.varint(data, start)
                    local, end = opju.varint(data, start)
                    _check(end == len(data))
                    # The local axis owns grid visibility. Its colour, thickness and
                    # dash fields are inherited from the root pen.
                    _check(
                        grid_color <= 0xFFFFFFFF
                        and grid_style < len(opju.LINESTYLES)
                        and 0 < grid_width <= 65535
                    )
                    secondary_z["grid"] = dict(
                        visible=bool(local_flags & (1 << 18)),
                        color=opju.color(grid_color.to_bytes(4, "little"), 0),
                        linewidth=grid_width / 500,
                        linestyle=opju.LINESTYLES[grid_style],
                    )
                else:
                    _check(bits == sum(1 << b for b in (88, 135, 136, 159, 201)))
                    _, start = opju.varint(data, 0)
                    local, end = opju.varint(data, start)
                    for _ in range(3):
                        _, end = opju.varint(data, end)
                    _check(end == len(data))
                if local & 65536:
                    selection = local
        dimensions[dimension] = selection
    _check(body[p:] == b"\0")
    # A scene stores one of six presets independently of the per-edge flags.
    tail = obj[after + 4 + total :]
    mode = (
        struct.unpack_from("<I", tail, 8)[0]
        if len(tail) == 12 and struct.unpack_from("<II", tail) == (1, 4)
        else None
    )
    if (
        floor is not None
        and mode in range(6)
        and dimensions == dict.fromkeys("xyz", 0x400090)
        and all(floor_dims.values())
        and floor_dims["x"][1] in (0, 1)
        and floor_dims["z"][1] in (0, 6)
    ):
        floor.update(
            x=floor_dims["x"][0],
            z=floor_dims["z"][0],
            x_labels="worksheet" if floor_dims["x"][1] else "numeric",
            column_labels=bool(floor_dims["z"][1]),
            grid=[dim for dim in "xz" if floor_dims[dim][2]],
        )
        inherited = True
    if section_axes:
        inherited = all(axis is not None for axis in section_axes.values())
    if (
        grid is not None
        and inherited
        and grid_color <= 0xFFFFFFFF
        and 0 < grid_width <= 65535
        and grid_style < len(opju.LINESTYLES)
    ):
        try:
            color = opju.color(grid_color.to_bytes(4, "little"), 0)
        except opju.OriginFormatError:
            drawn = local_visibility["flags"] if local_visibility else flags
            if grid_color.to_bytes(4, "little") != opju.AUTO_COLOR and drawn & (1 << 18):
                opju.note_unread("axis_format")
        else:
            if section_axes:
                grid.update(section_axes["z"])
            if local_visibility:
                grid["z_visibility"] = local_visibility
            grid.update(
                pen=dict(
                    visible=bool(
                        (local_visibility["flags"] if local_visibility else flags) & (1 << 18)
                    ),
                    color=color,
                    linewidth=grid_width / 500,
                    linestyle=opju.LINESTYLES[grid_style],
                ),
                flags=flags,
                color=grid_color,
                record=root,
                spans=spans,
                frame=root_frame,
                table=after,
            )
    if mode not in range(6):
        return flags, tick_size, dimensions, None, False
    if minor_ticks is not None and minor_length <= 6553.5:
        minor_ticks.update(
            length=minor_length, inward=bool(flags & (1 << 24)), outward=bool(flags & (1 << 25))
        )
    spatial_ticks = dict(
        marks_in_plane=mode in (0, 1, 2),
        labels_in_plane=mode in (0, 2, 5),
        length=tick_length,
        inward=bool(flags & (1 << 26)),
        outward=bool(flags & (1 << 27)),
        labels="worksheet" if actual[28] == 8 else "numeric",
    )
    return flags, tick_size, dimensions, spatial_ticks, mode in (2, 4)


def write_ordinate(obj, edits):
    spec = {}
    axis_settings(obj, records(obj)[1], ordinate=spec)
    _check(spec)
    low, high = edits.get("ylim", spec["limits"])
    step = edits.get("major_step", spec["step"])
    _check(all(type(v) in (int, float) and math.isfinite(v) for v in (low, high, step)))
    _check(low < high and step > 0)
    a, b = spec["numbers"]
    record = (
        spec["record"][:a]
        + b"".join(map(opju.encode_number, (low, high, step)))
        + spec["record"][b:]
    )
    _replace_record(obj, spec, record)


def write_secondary_depth(obj, step, count):
    """Re-read the far scale after shared tick and grid frames have resized."""
    spec = {}
    axis_settings(obj, records(obj)[1], secondary_z=spec)
    _check(spec)
    record = spec["record"]
    if count != spec["minor"]:
        a, b = spec["minor_span"]
        record = record[:a] + opju.encode_varint(count) + record[b:]
    if step != spec["step"]:
        a, b = spec["step_span"]
        record = record[:a] + opju.encode_number(step) + record[b:]
    _replace_record(obj, spec, record)


def write_grid(obj, edits):
    spec = {}
    axis_settings(
        obj, records(obj)[1], grid=spec, floor={} if not obj[123] & 1 else None, worksheet_xyz=True
    )
    if not spec and obj[83] in (4, 5, 6, 7):
        axis_settings(obj, records(obj)[1], grid=spec, waterfall={})
    _check(spec)
    if (local := spec.get("local_color")) and "color" in edits:
        a, b = local["span"]
        record = local["record"]
        ink = opju.color_bytes(edits["color"], local["color"].to_bytes(4, "little"))
        _replace_record(
            obj, local, record[:a] + opju.encode_varint(int.from_bytes(ink, "little")) + record[b:]
        )
    if (local := spec.get("z_visibility")) and "visible" in edits:
        # The local frame follows the root on disk. Rewrite it first so a
        # variable-length colour edit in the root cannot move its address.
        edits = dict(edits)
        visible = edits.pop("visible")
        _check(type(visible) is bool)
        a, b = local["span"]
        record = local["record"]
        _replace_record(
            obj,
            local,
            record[:a]
            + opju.encode_varint((local["flags"] & ~(1 << 18)) | (int(visible) << 18))
            + record[b:],
        )
    record = spec["record"]
    for key in sorted(edits, key=lambda k: spec["spans"][k][0], reverse=True):
        a, b = spec["spans"][key]
        value = edits[key]
        if key == "visible":
            _check(type(value) is bool)
            number = (spec["flags"] & ~(1 << 18)) | (int(value) << 18)
        elif key == "color":
            number = int.from_bytes(
                opju.color_bytes(value, spec["color"].to_bytes(4, "little")), "little"
            )
        elif key == "linestyle":
            _check(value in opju.LINESTYLES)
            number = opju.LINESTYLES.index(value)
        else:
            _check(key == "linewidth" and type(value) in (float, int) and 0 < value <= 65535 / 500)
            number = round(value * 500)
            _check(number / 500 == value)
        record = record[:a] + opju.encode_varint(number) + record[b:]
    _replace_record(obj, spec, record)


def _replace_record(obj, spec, record):
    frame = opju.encode_varint(len(record)) + record
    a, b = spec["frame"]
    delta = len(frame) - (b - a)
    obj[a:b] = frame
    for at in (spec["table"], spec["table"] + 12):
        struct.pack_into("<I", obj, at, struct.unpack_from("<I", obj, at)[0] + delta)
