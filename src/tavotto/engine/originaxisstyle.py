"""Preserve per-edge tick pens in a graph layer's Cartesian property object."""

import math
import re
import struct
from dataclasses import dataclass, field
from decimal import Decimal

from . import opju, originreference, origintext

# These fields share a varint encoding. The display block and counted formatter
# have separate decoders. Preserve the entire suffix at the first unknown type.
_FIELDS = {"minor_length": 28, "major": 173, "minor": 174}
_SCALARS = frozenset((28, 120, 152, 158, 165, 171, 172, 173, 174))
AUTO = 65535
INHERITED_INK = b"\xf7\xff\xff\xff"

# Font flags in the expanded near/far tick-label record. The same byte also
# belongs to other text attributes. Change only the bit owned by the edit.
TICK_FACE_OFFSET = 26
TICK_FACE = {"weight": (8, "bold"), "style": (2, "italic")}


def point_field(offset, scale, encoding):
    """Keep the native point encoding together with its page-unit conversion."""
    if scale == 1:
        return offset, encoding
    return (offset, scale, encoding), "scaled_points"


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


def tick_rotation(label):
    angle = struct.unpack_from("<h", label, 19)[0]
    # The unset numeric-label angle draws horizontally in Viewer, even with
    # crowded labels. Explicit angles use signed tenths of a degree.
    return 0 if angle == -12345 and label[37] & 15 == 0 else angle / 10


def tick_face(row):
    flags = row[TICK_FACE_OFFSET]
    return {prop: name for prop, (bit, name) in TICK_FACE.items() if flags & bit}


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

    def tick_ink(self, level):
        if level not in self.ink_offsets:
            return None
        bit, start, end = self.ink_offsets[level]
        if bit not in self.scalars:
            return INHERITED_INK
        return opju.varint(self.scalars[bit][start:end], 0)[0].to_bytes(4, "little")

    def tick_color(self, level):
        ink = self.tick_ink(level)
        if ink is None:
            return None
        return "spine" if ink == INHERITED_INK else opju.color(ink, 0)

    def value(self, prop):
        bit = _FIELDS[prop]
        if bit // 8 >= len(self.membership) or not self.membership[bit // 8] & (1 << (bit % 8)):
            return AUTO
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
        from dataclasses import replace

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
    bits = [bit for bit in bits if bit < opaque]
    controls = set(bits) - {*_FIELDS.values(), 171, 172}
    if version in (b"\x0a\x04", b"\x0b\x04"):
        if controls not in ({120}, {91, 120, 176}):
            return None
    elif controls not in ({120, 165}, {91, 120, 165, 176}):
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
        elif value > (0xFFFFFFFF if bit in (171, 172) else AUTO):
            return None
        scalars[bit] = bytes(values[first:pos])
    if (pos < len(values)) != (opaque < len(mask) * 8):
        return None
    inks = {
        level: (bit, 0, len(scalars.get(bit, b"")))
        for level, bit in (("major", 171), ("minor", 172))
    }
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
            if version == b"\x0a\x04":
                stroke = _edge_stroke(bits, mask, values, length_at, end)
                if stroke is not None:
                    strokes[dim, side] = stroke
                    continue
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
            for bit in bits:
                if bit < display_stop:
                    continue
                if bit == 91:
                    try:
                        display_end = _tick_display_end(bits, values, pos, version)
                    except (opju.OriginFormatError, UnicodeDecodeError):
                        display_end = None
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
                if bit not in _SCALARS:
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
    bits = opju.property_bits(opju.property_mask(packet) or b"")
    if 165 in bits and not empty_break_table(packet):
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
                return ()
        count, pos = opju.varint(packet, pos)
        for _ in range(count):
            size, pos = opju.varint(packet, pos)
            row = packet[pos : pos + size]
            pos += size
            fields = opju.property_bits(opju.property_mask(row) or b"")
            if len(row) != size or row[:2] != packet[:2] or fields[:2] != (19, 20):
                return ()
            start = 3 + row[2]
            if 23 in fields or 25 in fields:
                _, start = opju.varint(row, start)
            low, start = opju.decode_number(row, start + 1, row[start])
            high, stop = opju.decode_number(row, start + 1, row[start])
            if not math.isfinite(low) or not math.isfinite(high) or low == high:
                return ()
            # Only the automatic layout has no location, independent tick
            # policy or extra style flags. Preserve other entries as omissions.
            automatic = fields == (19, 20, 121, 122, 126, 165, 167, 176, 192) and row[
                stop:
            ] == bytes(7)
            rows.append(dict(low=low, high=high) if automatic and low < high else None)
    except (opju.OriginFormatError, IndexError):
        return ()
    return tuple(rows)


def read(raw, layer, stop, *, linestyles=(), breaks=None):
    obj = opju.layer_axis_object(raw, layer, stop, opju.CARTESIAN_AXIS_OBJECT)
    if obj is not None:
        at, start, end, value, body = obj
        try:
            edges, means, strokes, scales = _properties(body, linestyles)
            if breaks is not None:
                for dim, (_, a, b) in scales.items():
                    if entries := _scale_breaks(body[a:b]):
                        breaks[dim] = entries[0] if len(entries) == 1 else None
        except opju.OriginFormatError:
            return None
        if edges or means or strokes:
            return Cartesian(
                at, start, end, value, body, {**edges, **strokes}, means, strokes, scales
            )
    return None
