"""Read bounded CPYUA worksheet and graph records. No app or scientific-stack imports.

Record fields are little-endian. The worksheet floating-point stream uses the
two 12-bit FPC predictors described in origin_data_rescue/FORMAT.md. Window,
layer and DataPlot record offsets follow Quantized's origin_project format notes.
"""

from __future__ import annotations

import math
import re
import struct
from array import array
from bisect import bisect_left
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from itertools import chain, pairwise
from typing import NamedTuple

from .chartfields import MAX_JSON_NODES as MAX_JSON_NODES


class OriginFormatError(ValueError):
    """A project cannot be decoded faithfully within the supported record grammar.

    ``code`` names a refusal the interface can describe in the user's language;
    the message stays the English detail. ``codes`` lists every code when one
    page is refused for several settings at once.
    """

    def __init__(self, *args, code: str | None = None, codes: tuple[str, ...] = ()):
        super().__init__(*args)
        self.codes = codes or ((code,) if code else ())
        self.code = self.codes[0] if self.codes else None


def not_written(message: str, *items: tuple[str, str], reason: str = "unsupported"):
    """The error to raise when these ``(gid, prop)`` changes have no native form.

    Saving a copy then leaves out only them and lists each one with ``reason``.
    Raising any other ``ValueError`` is safe too: the copy isolates the change by
    probing, which is slower and reports the reason ``unsupported``.
    """
    error = OriginFormatError(message)
    error.items, error.reason = tuple(items), reason
    return error


class LinePen(NamedTuple):
    style: str
    grouped: list[float]  # Centre-line lengths used by row groups and floating plots.
    page: list[float]  # Untrimmed ink and gap lengths in units of pen width.


# Indexed by DataPlot pen code. The first four double as standard axis and edit choices.
LINE_PENS = (
    LinePen("-", [], []),
    LinePen("--", [4.5, 6], [5, 5.5]),
    LinePen(":", [0.75, 5.6], [1.25, 5]),
    LinePen("-.", [5.5, 3.5, 0.75, 3.5], [6, 3, 1.25, 3]),
    LinePen("-.", [4, 3.5, 0.75, 3.5, 0.75, 3.5], [4.5, 3, 1.25, 3, 1.25, 3]),
    LinePen("--", [1.75, 3], [2.25, 2.5]),
    LinePen(":", [0.05, 2.1], [0.75, 1.5]),
    LinePen("-.", [3.2, 2.5, 0.05, 2.5], [3.75, 2, 0.75, 2]),
)
LINESTYLES = tuple(pen.style for pen in LINE_PENS[:4])
_WINDOW = re.compile(rb"\n\x00?\x80(?:[\x00-\x7f]|[\x80-\xff][\x01-\x7f])(?P<header>.\0\0)", re.S)
# Match the marker first so the scanner can skip directly to 0x80. The
# lookbehind still checks the separator just before the marker, even at start.
_FRAMED = re.compile(rb"\x80(?<=[\0\n]\x80)")
_DATASET_TRAILER = b"\x18" + struct.pack("<Q", 24)


@dataclass(frozen=True)
class WorksheetHeader:
    book: str
    sheet: str | None
    short: str
    start: int
    stop: int
    sheet_uid: int | None = None
    column_index: int | None = None
    header_start: int | None = None
    sheet_number: int | None = None
    sheet_header_end: int | None = None
    sheet_header_start: int | None = None


@dataclass(frozen=True)
class ColumnRecord:
    start: int
    end: int
    rows: int
    used: int
    width: int
    flags: int
    unsigned: bool
    checksum: tuple[int, int] | None
    # The worksheet window owns the displayed name and the header-row packet.
    # Attach it only after resolving the plotted column ID, including its sheet.
    labels: WorksheetHeader | None = None
    storage_header: tuple[int, int] | None = None
    storage_type: int | None = None
    missing_float: float | None = None

    @property
    def mixed_cells(self):
        return self.width == 10 and bool(self.flags & 1)

    @property
    def double_cells(self):
        return self.width == 8 and not self.flags & 0x0B

    def inline_pool(self, raw):
        return (
            self.checksum is None
            and early_layout(raw)
            and raw[self.start : self.start + 1] == b"\x04"
            and self.mixed_cells
        )

    @property
    def float32_matrix(self):
        return (
            self.labels is None
            and self.storage_type == 3
            and self.width == 4
            and not self.flags & 0x0B
        )

    @property
    def text_table(self):
        # Packed numeric columns can also have an unframed payload.
        return self.checksum is None and self.storage_type == 0x21


_LAYER_PREFIX = re.compile(rb"\x03\x00\x00(?=.)", re.S)
_LAYER_FLAGS = (0x1F, 0x5F)
CARTESIAN_AXIS_OBJECT = b"\x17_cart_object\x05\x01"
_CURVE = re.compile(rb"\x01\x01[\x80\x81][\x01-\x0f]")
AXIS_FORMAT = re.compile(rb"\x80(?:[\x00-\x7f]|[\x80-\xff][\x01-\x7f])(?=\x01\x11\x82\x01\x0b)")
# Byte 6 of an axis record is 0x0b on the first X record; Origin 2027 writes it
# back as 0x01. Readers that only need where a framed axis group starts use this.
AXIS_GROUP_FORMAT = re.compile(
    rb"\x80(?:[\x00-\x7f]|[\x80-\xff][\x01-\x7f])(?=\x01\x11\x82\x01[\x0b\x01])"
)
# Each FPC byte describes two predictions, low nibble first.
_FPC_CODES = tuple((delta, n) for delta in (False, True) for n in (0, 1, 2, 3, 5, 6, 7, 8))
_FPC_PAIRS = tuple((lo, hi) for hi in _FPC_CODES for lo in _FPC_CODES)
_MASK = (1 << 64) - 1


PLOT_Y_SCALE = 450
PLOT_Y_OFFSET = 458
COLUMN_ROW_X_OFFSET = 491
COLUMN_ROW_X_FLAG = 0x08
COLUMN_HALF_WIDTH = 282
COLUMN_SPAN_STEPS = 5000
SPATIAL_BAR_SPAN_STEPS = 10000

# POINT_VALUES counts 32-bit items. Dash lists have a different byte-counted tag.
AUTO_COLOR = bytes.fromhex("f7ffffff")
POINT_VALUES = bytes.fromhex("63111111 01000100")
POINT_LISTS = bytes.fromhex("81111111 01000100")

CLASSIC_COLORS = (
    "000000",
    "FF0000",
    "00FF00",
    "0000FF",
    "00FFFF",
    "FF00FF",
    "FFFF00",
    "808000",
    "000080",
    "800080",
    "800000",
    "008000",
    "008080",
    "0000A0",
    "FF8000",
    "8000FF",
    "FF0080",
    "FFFFFF",
    "C0C0C0",
    "808080",
    "FFFF80",
    "80FFFF",
    "FF80FF",
    "404040",
)
# Plot-record symbol shapes, numbered as LabTalk ``set -k``. 8 is Origin's eight-ray
# asterisk and 18 its filled star; both read as "*".
MARKERS = {1: "s", 2: "o", 3: "^", 4: "v", 5: "D", 6: "+", 7: "x", 8: "*"}
MARKERS |= {15: "<", 16: ">", 17: "h", 18: "*", 19: "p"}
SCATTER_MARKERS = {**MARKERS, 9: "_", 10: "|"}


def color(r, offset):
    a, b, c, kind = r[offset : offset + 4]
    if kind == 1:
        return f"#{a:02X}{b:02X}{c:02X}"
    if kind == 0 and b == c == 0 and a < len(CLASSIC_COLORS):
        return "#" + CLASSIC_COLORS[a]
    raise OriginFormatError("Unsupported automatic or mapped Origin colour")


def symbol_thickness(header):
    """Origin stores the outline in half-percent steps of the symbol diameter."""
    code = header[310]
    if code == 255:
        return 0.08
    if not 0 < code <= 200:
        raise OriginFormatError("Unsupported Origin scatter symbol thickness")
    return code / 200


# Origin draws no symbol outline thinner than one unit of its page pen, 1/300 inch
# (measured on vector exports of symbols from 2 to 25 pt).
MIN_SYMBOL_PEN = 72 / 300


def independent_symbol(r):
    return r[24] in (0, 1) and not (r[6] & 48) and not any(r[386:390])


def scatter_color(r):
    # The automatic pen on a free scatter is black. The dormant line
    # colour at 362 is not a substitute for the symbol's own ink.
    if r[302:310] == AUTO_COLOR * 2 and independent_symbol(r):
        return "#000000"
    return color(r, 306)


def color_bytes(value, original):
    """Store a direct RGB pen, preserving a classic indexed slot when possible."""
    if not isinstance(value, str) or not re.fullmatch(r"#[a-fA-F0-9]{6}", value):
        raise OriginFormatError("Unsupported native value for color")
    rgb = value[1:].upper()
    if original[3] == 0 and rgb in CLASSIC_COLORS:
        return bytes((CLASSIC_COLORS.index(rgb), 0, 0, 0))
    return bytes.fromhex(rgb) + b"\x01"


def optional_color(record, offset):
    if record[offset : offset + 4] == b"\xfc\xff\xff\xff":
        return "none"
    return color(record, offset)


def early_layout(raw):
    """The 4.3268 layout predates both file-size and dataset-length fields."""
    return raw[:13] in (b"CPYUA 4,3268 ", b"CPYUA 4.3268 ")


def short_plot_layout(raw):
    return early_layout(raw) or raw[:13] == b"CPYUA 4.3330 "


TITLE_OFFSET_WORD = (54, 17)


def title_offset_slots(raw):
    # Old projects store signed bytes. Later ones split each signed word
    # between the same XY pair and a separate high-byte pair.
    return TITLE_OFFSET_WORD[:1] if short_plot_layout(raw) else TITLE_OFFSET_WORD


def title_counts(header, slots):
    return tuple(
        int.from_bytes(bytes(header[slot + i] for slot in slots), "little", signed=True)
        for i in range(2)
    )


def preview_directory_header(raw):
    line = raw.find(b"\n", 0, 128)
    if line < 0 or not raw.startswith(b"CPYUA "):
        raise OriginFormatError("Unknown native project preamble")
    length, begin = varint(raw, line + 1)
    header = begin + length + 1
    if raw[header - 1 : header + 8] != b"\nPrvwOPJU" or header + 144 > len(raw):
        raise OriginFormatError("Unknown native preview preamble")
    directory, header_size = struct.unpack_from("<QI", raw, header + 8)
    if early_layout(raw):
        if header_size != 115 or raw[header + 136 : header + 142] != b"\n\0\0\0\0\n":
            raise OriginFormatError("Invalid early project header")
    elif header_size not in (123, 124, 132, 140, 144, 146) or struct.unpack_from(
        "<Q", raw, header + 136
    )[0] != len(raw):
        raise OriginFormatError("Unsupported native directory header for resizing")
    if not header + 144 <= directory <= len(raw) - 16:
        raise OriginFormatError("Invalid native preview directory position")
    count, reserved, size = struct.unpack_from("<QII", raw, directory)
    if reserved or size < count * 16 or size > len(raw) - directory - 16:
        raise OriginFormatError("Unsupported native preview directory entries")
    if header_size == 115:
        # No declared file size. The counted style packet must end at EOF.
        length, start = varint(raw, directory + 16 + size)
        if start + length + 1 != len(raw) or raw[-1] != 10:
            raise OriginFormatError("Invalid early project extent")
    return header, header_size, directory, count, size


MAX_PREVIEW_DIMENSION = 2048
_PNG_START = b"\x89PNG\r\n\x1a\n"
_PNG_END = b"\x00\x00\x00\x00IEND\xaeB`\x82"
_LABEL_TRAILER = bytes.fromhex("defabefadefabefa")


def graph_preview_spans(ordered, layers, stop):
    """Indexed primary images inside this graph window, after its last layer header."""
    first = bisect_left(ordered, (layers[-1] + 1,))
    last = bisect_left(ordered, (stop,))
    return [(a, z) for a, z in ordered[first:last] if z <= stop]


def _check_preview_packet(raw, start, data, end, inner, length):
    """Check a sparse thumbnail's type, inner lengths and PNG without expanding the image."""
    packet = memoryview(raw)[data:end]
    header = sparse(packet, 0, inner + 8)
    if (
        header[:12] != struct.pack("<3I", 0x11111182, 7, 24)
        or struct.unpack_from("<I", header, 40)[0] != inner - 112
        or struct.unpack_from("<I", header, inner - 68)[0] != length + 64
        or struct.unpack_from("<Q", header, inner - 56)[0] != length + 40
        or header[inner:] != _PNG_START
        or raw[start - 1] != 10
    ):
        raise OriginFormatError("Invalid indexed thumbnail packet")
    total = inner + length
    tail = None
    encoded = expanded = 0
    for at, encoded, first, expanded in sparse_tokens(packet):
        if expanded > total:
            raise OriginFormatError("Indexed thumbnail exceeds its declared size")
        if first <= total - len(_PNG_END) < expanded:
            skip = total - len(_PNG_END) - first
            tail = sparse(packet, at, skip + len(_PNG_END))[skip:]
    if encoded != len(packet) or expanded != total or tail != _PNG_END:
        raise OriginFormatError("Incomplete indexed thumbnail")


def _label_directory(raw, minimum):
    """Validate the optional terminal list of counted, NUL-terminated worksheet labels."""
    footer = len(raw) - 24
    start, length = struct.unpack_from("<QQ", raw, footer + 8)
    if not minimum <= start <= footer - 16 or start + length != len(raw):
        raise OriginFormatError("Invalid terminal label directory offset")
    size, kind, version, count = struct.unpack_from("<4I", raw, start)
    if (size, kind, version) != (16, 0x61616161, 1):
        raise OriginFormatError("Unknown terminal label directory")
    pos = start + 16
    for _ in range(count):
        if pos + 24 > footer:
            raise OriginFormatError("Truncated terminal label directory")
        size, kind, labels, length = struct.unpack_from("<IIQQ", raw, pos)
        pos += 24
        end = pos + length
        if (
            size != 24
            or kind not in (3, 4, 5, 10)
            or end > footer
            or (length and raw[end - 1] != 0)
            or raw.count(b"\0", pos, end) != labels
        ):
            raise OriginFormatError("Invalid terminal labels")
        pos = end
    if pos != footer:
        raise OriginFormatError("Unexpected terminal label data")
    return start


MAX_PROJECT_STYLES = 4 * 1024 * 1024


def project_style_frame(raw, *, streaming=False):
    """Locate one counted style packet, optionally followed by the worksheet label index."""
    _, _, directory, _, size = preview_directory_header(raw)
    frame = directory + 16 + size
    length, start = varint(raw, frame)
    end = start + length
    if (not streaming and length > MAX_PROJECT_STYLES) or raw[end : end + 1] != b"\n":
        raise OriginFormatError("Unknown Origin project style frame")
    if end + 1 != len(raw):
        label_header = struct.Struct("<8sIIQ")
        labels = end + 1 + label_header.size
        if (
            raw[-24:-16] != _LABEL_TRAILER
            or _label_directory(raw, labels) != labels
            or raw[end + 1 : labels] != label_header.pack(b"10_3and", 1, 16384, len(raw) - labels)
        ):
            raise OriginFormatError("Unknown Origin project style trailer")
    return frame, start, end


def preview_directory(raw, *, pointers=None):
    """Locate preview bytes and every absolute reference that a resized edit must relocate."""
    header, header_size, directory, count, size = preview_directory_header(raw)
    previews = []
    refs = []
    packets = {}
    entry = directory + 16
    stop = entry + size
    for _ in range(count):
        if entry + 16 > stop:
            raise OriginFormatError("Truncated native preview directory")
        start, length, extra = struct.unpack_from("<QIH", raw, entry)
        extension = uint16(raw, entry + 14)
        end = start + length
        if (
            extra
            or length < 45
            or start < header + 144
            or end > directory
            or raw[start : start + 8] != _PNG_START
            or raw[end - 12 : end] != _PNG_END
        ):
            raise OriginFormatError("Invalid indexed native preview extent")
        previews.append((start, end))
        refs.append((entry, start, end))
        entry += 16
        if extension:
            if extension != 40 or entry + extension > stop:
                raise OriginFormatError("Unsupported native preview directory extension")
            inner, length, address, version, reserved = struct.unpack_from("<5Q", raw, entry)
            if (
                inner not in (112, 208)
                or (version, reserved) != (1, 0)
                or not (length >= 45 and header + 144 <= address < directory)
            ):
                raise OriginFormatError("Invalid secondary thumbnail reference")
            packed, data = varint(raw, address)
            end = data + packed
            if end >= directory or raw[end] != 10:
                raise OriginFormatError("Invalid secondary thumbnail extent")
            if address in packets and packets[address] != (data, end, inner, length):
                raise OriginFormatError("Conflicting secondary thumbnail references")
            packets[address] = data, end, inner, length
            refs.append((entry + 16, address, end + 1))
            entry += extension
    if entry != stop:
        raise OriginFormatError("Unexpected native preview directory data")
    previous = header + 144
    for start, end in sorted({(a, z) for _, a, z in refs}):
        if start < previous:
            raise OriginFormatError("Overlapping indexed native previews")
        previous = end
    for start, (data, end, inner, length) in packets.items():
        _check_preview_packet(raw, start, data, end, inner, length)
    if raw[-24:-16] == _LABEL_TRAILER:
        start = _label_directory(raw, stop)
        refs.append((len(raw) - 16, start, len(raw)))
    elif header_size == 146:
        start, length = struct.unpack_from("<QQ", raw, len(raw) - 16)
        if stop <= start and length >= 24 and start + length == len(raw):
            raise OriginFormatError("Unrecognized terminal label directory signature")
    if pointers is not None:
        pointers.extend(refs)
    return header, directory, previews


def record_frame(b, start):
    """Length-framed records may follow a separator or a zero-length sibling."""
    for width in range(1, 6):
        tag = start - width - 1
        if tag < 2 or b[tag] != 128 or b[tag - 1] not in (0, 10):
            continue
        try:
            length, next_pos = varint(b, tag + 1)
        except OriginFormatError:
            continue
        if next_pos == start and 0 < length <= len(b) - start:
            return tag, start + length
    return None


def record_end(b, start):
    frame = record_frame(b, start)
    return frame[1] if frame else None


MISSING_DOUBLE = -1.23456789e-300


def is_missing(v):
    return math.isnan(v) or abs(v - MISSING_DOUBLE) < 1e-310


def uint16(buf, offset):
    return struct.unpack_from("<H", buf, offset)[0]


LAYER_BOUNDS_LOW = 113
LAYER_BOUNDS_HIGH = 345


def layer_bounds(layer):
    """Device coordinates store their low words together and their high words together."""
    low = struct.unpack_from("<4H", layer, LAYER_BOUNDS_LOW)
    if len(layer) <= LAYER_BOUNDS_HIGH:
        return low
    if len(layer) < LAYER_BOUNDS_HIGH + 8:
        raise OriginFormatError("Incomplete native layer coordinates")
    high = struct.unpack_from("<4h", layer, LAYER_BOUNDS_HIGH)
    return tuple(a + (b << 16) for a, b in zip(low, high, strict=True))


def axis_reversed(layer, limits_offset):
    low, high = struct.unpack_from("<dd", layer, limits_offset)
    return (low > high) ^ bool(layer[limits_offset + 30] & 8)


def sparse_tokens(raw):
    """Yield complete sparse tokens with both their byte and expanded offsets."""
    pos = expanded = 0
    while pos < len(raw) and raw[pos]:
        tag = raw[pos]
        count = tag if tag < 128 else tag % 64 + 3
        end = pos + 1 + (tag if tag < 128 else int(tag >= 192))
        if end > len(raw):
            raise OriginFormatError("Truncated native token")
        yield pos, end, expanded, expanded + count
        pos, expanded = end, expanded + count


def sparse_packet(packet, limit, *, invalid=None, oversized=None):
    """Decode one nonempty packet, consuming its entire encoded extent.

    Optional layouts return None on a mismatch. Required frames can name a
    hard size error to stop immediately. Never expand a run past the budget.
    """
    out = bytearray()
    end = last = 0
    for pos, end, first, last in sparse_tokens(packet):
        if last > limit:
            if oversized:
                raise OriginFormatError(oversized)
            # Still check subsequent tokens for truncation on optional layouts.
            continue
        tag = packet[pos]
        if tag < 128:
            out.extend(packet[pos + 1 : end])
        elif tag < 192:
            out.extend(bytes(last - first))
        else:
            out.extend(bytes([packet[pos + 1]]) * (last - first))
    if not end or end != len(packet) or last > limit:
        if invalid:
            raise OriginFormatError(invalid)
        return None
    return out


def property_mask(record):
    """Read the bounded field mask following a two-byte property schema tag."""
    if len(record) < 3:
        return None
    end = 3 + record[2]
    mask = sparse_packet(record[3:end], 64)
    return mask if end <= len(record) else None


def note_axis_group(raw, match):
    """Record a group only Origin 2027's rewritten first record can start."""
    if raw[match.end() + 4] != 0x0B:
        note_resaved_layout("axis group start")


def without_resaved_property(bits, values):
    """Drop property 212, which Origin 2027 adds with one fixed value on re-save.

    Nothing on the page depends on it.
    """
    if 212 not in bits:
        return bits, values
    note_resaved_layout("added axis property")
    return tuple(b for b in bits if b != 212), values.replace(b"\x80\x80\x08", b"", 1)


def property_bits(mask):
    """Native property indices in the order their values follow a decoded mask."""
    return tuple(
        i * 8 + bit for i, value in enumerate(mask) for bit in range(8) if value & (1 << bit)
    )


def sparse(buf, start, size, *, minimum=None, stop=None):
    """Read a fixed record prefix, rejecting truncated literal and repeat runs."""
    if stop is None or stop > len(buf):
        stop = len(buf)
    out = bytearray()
    while len(out) < size and start < stop:
        tag = buf[start]
        start += 1
        if tag == 0:
            break
        if tag < 128:
            if start + tag > stop:
                break
            out.extend(buf[start : start + tag])
            start += tag
        elif tag < 192:
            out += b"\0" * (tag - 128 + 3)
        elif start < stop:
            out += bytes([buf[start]]) * (tag - 192 + 3)
            start += 1
        else:
            break
    if len(out) < (size if minimum is None else minimum):
        raise OriginFormatError("Incomplete Origin object record")
    del out[size:]
    return out


def plot_settings(raw, at, stop):
    limit = 262144
    if at >= stop:
        raise OriginFormatError("Missing DataPlot settings")
    # Skip the independently framed property list without detaching worksheet links.
    length, pos = varint(raw, at)
    frame = pos + length
    if length:
        if frame >= stop or raw[frame] != 10:
            raise OriginFormatError("Invalid DataPlot property list")
        frame += 1
    if frame >= stop:
        raise OriginFormatError("Missing DataPlot settings")
    size, begin = varint(raw, frame)
    # A sparse packet storing all literals needs one tag for every 127 bytes.
    if size > limit + (limit + 126) // 127 or begin + size > stop:
        raise OriginFormatError("Invalid DataPlot settings length")
    packet = memoryview(raw)[begin : begin + size]
    body = sparse_packet(
        packet,
        limit,
        oversized="Oversized DataPlot settings",
        invalid="Incomplete DataPlot settings",
    )
    return (frame, begin + size), body


def plot_ordinates(raw, locations, stop, roles, error):
    """Read each ordinate within its own DataPlot. The leader can also own labels or a palette."""
    owners = []
    leader = None
    boundaries = pairwise(chain(locations, [(stop, stop)]))
    for (_, end), (limit, _) in boundaries:
        packet = plot_settings(raw, end, limit)
        _, body = packet
        if len(body) < 380 or body[:4] != b"X\0\0\0" or body[379] not in roles:
            raise OriginFormatError(error)
        if leader is None:
            leader = packet
        owners.append(roles[body[379]])
    return owners, leader


def plot_style_version(body, at):
    """Recognize all eight bytes of a DataPlot style header, including the format word."""
    if not 0 <= at <= len(body) - 8:
        return None
    tag, version, fmt = struct.unpack_from("<IHH", body, at)
    return version if tag == 0x11111151 and fmt == 1 else None


# Origin 2027 writes every component symbol record at version 14, with 12 more
# bytes from offset 108. The fields before them keep their places. A report box's
# record stays the longer of the two.
_REPORT_SYMBOLS = 229
_RESAVED_SYMBOL_BLOCK = bytes.fromhex("00000000 f4010001 01000000")
_SYMBOL_INSERT = 108


def resaved_symbols(*, report):
    """The signature Origin 2027 writes for a component symbol record."""
    return struct.pack("<I", 245 if report else 154) + bytes.fromhex("75111111 0e000100")


def component_symbols(body, signature):
    """Find the one component symbol record with ``signature`` (size, tag, version).

    Returns ``(start, record, shift)``: ``record`` reads at the old offsets, and
    ``shift`` is added to a write offset at or after byte 108. ``None`` when the
    record is missing or repeated.
    """
    size = 4 + struct.unpack_from("<I", signature)[0]
    if body.count(signature) == 1:
        start = body.index(signature) + 4
        return start, bytes(body[start : start + size]), 0
    resaved = resaved_symbols(report=size - 4 == _REPORT_SYMBOLS)
    if body.count(resaved) != 1:
        return None
    start = body.index(resaved) + 4
    at, extra = start + _SYMBOL_INSERT, len(_RESAVED_SYMBOL_BLOCK)
    if body[at : at + extra] != _RESAVED_SYMBOL_BLOCK:
        return None
    note_resaved_layout("component symbols")
    record = bytes(body[start:at]) + bytes(body[at + extra : start + size + extra])
    return start, record, extra


# Origin 2027 (10.4) writes this DataPlot style version; releases up to 10.3
# write at most 0x77. Unlike the build number in the file header, it does not
# change with every update of the program.
DATAPLOT_STYLE_104 = 0x7C
_RESAVE_ROLE = 32


def saved_with_104_styles(raw, locations, stop):
    """Whether every DataPlot of a layer carries the verified 10.4 style version."""
    ends = [start for start, _ in locations[1:]] + [stop]
    try:
        for (_, end), limit in zip(locations, ends, strict=False):
            _, body = plot_settings(raw, end, limit)
            if settings_child(body, len(body), DATAPLOT_STYLE_104) is None:
                return False
    except OriginFormatError:
        return False
    return bool(locations)


def settings_child(body, before, versions):
    """Locate the style child and all its enclosing length fields, after any dataset bindings."""
    if isinstance(versions, int):
        versions = (versions,)
    if not 4 <= before <= len(body):
        return None
    root = struct.unpack_from("<I", body)[0]
    parent = root + 28
    if parent + 16 > before or body[parent : parent + 8] != bytes.fromhex("46111111 06000100"):
        return None
    size, bindings = struct.unpack_from("<II", body, parent + 8)
    child = parent + 28 + size
    lengths = ((8, root), (16, root), (parent - 4, parent), (child - 4, child))
    if (
        size != 4 + 8 * bindings
        or child + 12 >= before
        or body[child - 16 : child - 4] != struct.pack("<III", 2, 4, 0)
        or plot_style_version(body, child) not in versions
        or any(
            struct.unpack_from("<I", body, pos)[0] != len(body) - 1 - start
            for pos, start in lengths
        )
    ):
        return None
    return child, tuple(pos for pos, _ in lengths)


@dataclass(frozen=True, slots=True)
class BoundPlot:
    """One verified worksheet binding and the DataPlot settings that established it."""

    columns: dict[int, str]
    packet: tuple[tuple[int, int], bytearray]
    child: int

    @property
    def style(self):
        """Only readers using child-relative offsets need the sliced payload."""
        return self.packet[1][self.child :]


# Re-save layouts whose saved-back copies were opened and checked in Origin 2027.
# A page is offered back into its project only if every layout it used is here,
# so a newly read one stays without a way back until it has been checked too.
CHECKED_RESAVED_LAYOUTS = frozenset(
    {
        "added axis property",
        "arrow record",
        "axis group start",
        "box settings",
        "box statistics",
        "bubble appearance",
        "bubble legend range",
        "circular bar labels",
        "colour scale axis",
        "colour scale decimals",
        "colour scale edge",
        "column rim",
        "component symbols",
        "connected box pens",
        "connector pen",
        "gradient table",
        "group block trailer",
        "group fill settings",
        "group increment block",
        "label settings",
        "long group table",
        "matrix selection",
        "mean reference line",
        "network settings",
        "notch mean symbol",
        "pie ring settings",
        "pie settings",
        "plain heatmap cells",
        "plot settings",
        "polar axis version",
        "polygon drawing",
        "pyramid label block",
        "radial label block",
        "scatter centroid",
        "sector flags",
        "short axis record",
        "tick display block",
        "title theme",
        "worksheet style",
    }
)

_resaved: ContextVar[list[str] | None] = ContextVar("origin_resaved_layouts", default=None)


@contextmanager
def track_resaved_layouts():
    """Collect the re-save layouts met while reading a page."""
    seen: list[str] = []
    token = _resaved.set(seen)
    try:
        yield seen
    finally:
        _resaved.reset(token)


def note_resaved_layout(name):
    if (seen := _resaved.get()) is not None:
        seen.append(name)


_unread: ContextVar[list[str] | None] = ContextVar("origin_unread_appearance", default=None)


@contextmanager
def track_unread():
    """Collect the omission codes for appearance that could not be read on a page."""
    seen: list[str] = []
    token = _unread.set(seen)
    try:
        yield seen
    finally:
        _unread.reset(token)


def note_unread(code):
    """The page still opens; its notice names the part that looks different."""
    if (seen := _unread.get()) is not None:
        seen.append(code)


def plot_settings_child(body, stop, version):
    """``settings_child`` that also accepts 0x7C, the version 10.4 re-saves."""
    wanted = (version,) if isinstance(version, int) else tuple(version)
    child = settings_child(body, stop, wanted)
    if child is None and (child := settings_child(body, stop, 0x7C)) is not None:
        note_resaved_layout("plot settings")
    return child


def plot_column_bindings(raw, at, stop, ids, version, *, roles=None, probe_role=None):
    """Verify the named worksheet references against this DataPlot's numbered roles.

    Most readers require a binding. Only probes (e.g. bars with optional
    width columns) may accept its absence. An unrecognized property list
    mentioning the probed role is ambiguous and must still be rejected.
    """
    length, begin = varint(raw, at)
    if begin + length > stop:
        raise OriginFormatError("Invalid column property list")
    properties = memoryview(raw)[begin : begin + length]
    # SYSTEM group 334 holds property 336, a type-6 list of counted UTF-8
    # role|worksheet references. The DataPlot settings independently store IDs.
    system = b"\x01\x0bSYSTEM\x03\x00"
    group = encode_varint(334) + b"\x01" + encode_varint(336) + b"\x06"
    hist = encode_varint(270) + b"\x01" + encode_varint(312) + b"\x03"
    pos = len(system)
    suffix = bytes(4)
    if properties[:pos] == system and properties[pos : pos + len(hist)] == hist:
        # Histogram-backed DataPlots own a second SYSTEM property. Its GUID
        # must select the same storage object that closes this property list.
        size, pos = varint(properties, pos + len(hist))
        if size != 38 or pos + size + 2 > length:
            raise OriginFormatError("Invalid DataPlot statistics reference")
        identifier = bytes(properties[pos : pos + size])
        if not re.fullmatch(
            rb"\{[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\}", identifier
        ) or properties[pos + size : pos + size + 2] != bytes(2):
            raise OriginFormatError("Invalid DataPlot statistics reference")
        pos += size + 2
        suffix = (
            bytes(3)
            + b"S_HISTOGRAM"
            + identifier[1:-1].replace(b"-", b"")
            + b"\x04\x01\x11\x00<OriginStorage/>\x00\x00"
        )
    if properties[: len(system)] != system or properties[pos : pos + len(group)] != group:
        if probe_role is not None and f"{probe_role}|".encode() not in bytes(properties):
            return None
        raise OriginFormatError("Unknown worksheet column property list")
    count, pos = varint(properties, pos + len(group))
    if count > 128:
        raise OriginFormatError("Too many native column bindings")
    references = set()
    for _ in range(count):
        size, pos = varint(properties, pos)
        if size == 0 or size > 8192 or pos + size > length:
            raise OriginFormatError("Invalid column appearance reference")
        references.add(bytes(properties[pos : pos + size]))
        pos += size
    if len(references) != count or properties[pos:] != suffix:
        raise OriginFormatError("Invalid column appearance property extent")
    packet = plot_settings(raw, at, stop)
    _, body = packet
    child = plot_settings_child(body, len(body), version)
    if child is None:
        raise OriginFormatError(
            "Unknown worksheet-bound DataPlot settings", code="origin_plot_settings"
        )
    parent = struct.unpack_from("<I", body)[0] + 28
    bound = struct.unpack_from("<I", body, parent + 12)[0]
    pairs = list(struct.iter_unpack("<II", body[parent + 16 : parent + 16 + 8 * bound]))
    # A 10.4 re-save adds a binding the worksheet does not reference. Pointing it
    # at another column changes nothing Origin draws (matrix bubble and stacked
    # column on a map), so it is not an appearance column.
    if plot_style_version(body, child[0]) == DATAPLOT_STYLE_104 and not any(
        item.startswith(b"%d|" % _RESAVE_ROLE) for item in references
    ):
        pairs = [pair for pair in pairs if pair[0] != _RESAVE_ROLE]
    if count != len(pairs):
        raise OriginFormatError("Column appearance reference count differs")
    bindings = {}
    for role, cid in pairs:
        name = ids.get(cid)
        if name is None or role in bindings:
            raise OriginFormatError("Ambiguous column appearance binding")
        reference = f"{role}|{name}".encode()
        if reference not in references:
            raise OriginFormatError(
                "Column appearance binding differs from its worksheet reference"
            )
        bindings[role] = name
    if roles is not None and bindings.keys() != roles:
        raise OriginFormatError("Unexpected DataPlot worksheet roles")
    return BoundPlot(bindings, packet, child[0])


def bound_bar_width(raw, at, stop, ids, ycol):
    settings = plot_column_bindings(raw, at, stop, ids, 0x74, probe_role=39)
    if settings is None:
        return None, None
    bindings = settings.columns
    if set(bindings) != {16, 39, 40} or bindings[16] != ycol or bindings[40] != ycol:
        raise OriginFormatError("Unsupported column appearance bindings")
    return bindings[39], settings.packet


def indexed_text_frame(buf, at, stop, *, fixed_buffer=False):
    """Return UTF-8 bytes, padding and the end of the native tick string frame."""
    if at >= stop:
        raise OriginFormatError("Invalid indexed tick string record")
    if buf[at] == 0:
        if at + 6 > stop or buf[at + 5] != 10:
            raise OriginFormatError("Invalid literal indexed tick string frame")
        size = struct.unpack_from("<I", buf, at + 1)[0]
        end = at + 6 + size
        if size > 8192 or end >= stop or buf[end] != 10:
            raise OriginFormatError("Invalid literal indexed tick string extent")
        expanded = bytes(buf[at + 6 : end])
        end += 1
    elif buf[at] == 128:
        size, pos = varint(buf, at + 1)
        end = pos + size
        if size > 8192 or end > stop:
            raise OriginFormatError("Invalid indexed tick string record")
        packet = memoryview(buf)[pos:end]
        expanded = bytes(
            sparse_packet(
                packet,
                8192,
                oversized="Indexed tick strings exceed the label budget",
                invalid="Invalid indexed tick string encoding",
            )
        )
    else:
        raise OriginFormatError("Unsupported indexed tick string frame")
    text, terminator, padding = expanded.partition(b"\0")
    # Fixed numeric fields end at their first NUL. Earlier expressions may
    # leave bytes after it. Editable string arrays still require empty padding.
    if not terminator or (not fixed_buffer and any(padding)):
        raise OriginFormatError("Unrecognized indexed tick string suffix")
    return text, terminator + padding, end


def axis_format_frames(raw, start, end, blocks=None):
    """Return the two six-record axis groups only when their native frames are contiguous."""
    if blocks is None:
        blocks = []
        for match in AXIS_FORMAT.finditer(raw, start, end):
            size, payload = varint(raw, match.start() + 1)
            stop = payload + size
            if stop > end:
                raise OriginFormatError("Incomplete axis formatting record")
            blocks.append((match.start(), payload, stop))
    if len(blocks) != 12 or any(
        blocks[j][2] != blocks[j + 1][0] for j in (0, 1, 2, 3, 4, 6, 7, 8, 9, 10)
    ):
        return []
    return blocks


# Origin 的图层短名很短；更长的长度字节说明这里不是名字。
MAX_LAYER_NAME = 255


def layer_axis_object(raw, layer, stop, marker, *, named=False):
    """Read a bounded, named axis property tree from its own layer envelope.

    ``named`` also reads a layer carrying a name of its own ("TopX"), stored
    between the header and the envelope.
    """
    end = record_end(raw, layer)
    if end is None:
        return None
    try:
        size, label = varint(raw, end)
        at = label + size + 2
        if size and not named or size > MAX_LAYER_NAME or raw[at - 2 : at] != b"\n\0":
            return None
        length, start = varint(raw, at)
        end = start + length
        if end >= stop or raw[end - 1 : end + 1] != b"\0\n":
            return None
        name = raw.find(marker, start, end)
        if name < 0 or raw.find(marker, name + 1, end) >= 0:
            return None
        value = name + len(marker)
        packed, p = varint(raw, value)
        if p + 1 + packed != end - 1 or packed < 5 or raw[p]:
            return None
        size = struct.unpack_from("<I", raw, p + 1)[0]
        body = lz4_block(raw, p + 5, end - 1, size, limit=1 << 18)
        return at, start, end, value, body
    except OriginFormatError:
        pass
    return None


def replace_axis_object(raw, length_at, start, end, value, body):
    """Replace a named axis property tree, retaining its containing layer's other properties."""
    packet = b"".join((memoryview(raw)[start:value], encode_lz4_property(body), b"\0"))
    return (length_at, end), encode_varint(len(packet)) + packet


def lz4_literal_prefix(size):
    """Single-sequence LZ4 prefix; the block contains exactly this many literals."""
    if size < 15:
        return bytes([size << 4])
    repeat, rest = divmod(size - 15, 255)
    return b"\xf0" + bytes([255]) * repeat + bytes([rest])


def encode_lz4_object(body):
    """A typed object has two variable-length sizes, expanded then compressed."""
    n = len(body)
    prefix = lz4_literal_prefix(n)
    return b"".join((b"\x81", encode_varint(n), encode_varint(len(prefix) + n), prefix, body))


def encode_lz4_property(body):
    """A property instead counts a fixed four-byte expanded size with its literals."""
    n = len(body)
    prefix = lz4_literal_prefix(n)
    return b"".join((encode_varint(4 + len(prefix) + n), b"\0", struct.pack("<I", n), prefix, body))


def lz4_object(raw, start, stop, *, limit):
    """Read a native length-delimited LZ4 block with a bounded output size."""
    return _lz4_record(raw, start, stop, limit=limit)[1]


def _lz4_record(raw, start, stop, *, limit):
    if start >= stop or raw[start] != 129:
        raise OriginFormatError("Unknown compressed object")
    size, pos = varint(raw, start + 1)
    packed, pos = varint(raw, pos)
    end = pos + packed
    if end > stop:
        raise OriginFormatError("Incomplete compressed object")
    return end, lz4_block(raw, pos, end, size, limit=limit)


def lz4_block(raw, pos, end, size, *, limit, prefix=b""):
    """Return None for a different object type. Fully validate every accepted block."""
    if not 0 <= pos < end <= len(raw) or not 0 < size <= limit or end - pos > size * 2 + 16:
        raise OriginFormatError("Invalid compressed object size")
    result = bytearray()
    view = memoryview(raw)

    def length():
        nonlocal pos
        n = 15
        while pos < end:
            extra = raw[pos]
            pos += 1
            n += extra
            if extra != 255:
                return n
        raise OriginFormatError("Incomplete compressed object length")

    while pos < end:
        token = raw[pos]
        pos += 1
        literals = length() if token >= 240 else token >> 4
        if pos + literals > end or len(result) + literals > size:
            raise OriginFormatError("Invalid compressed object literals")
        if literals:
            # Independent blocks start with literals. A short run can rule out
            # an object, but a match can supply the rest of the prefix.
            if prefix and not result:
                head = prefix[:literals]
                if view[pos : pos + len(head)] != head:
                    return None
            result.extend(view[pos : pos + literals])
        pos += literals
        if pos == end:
            break
        if pos + 2 > end:
            raise OriginFormatError("Incomplete compressed object offset")
        offset = uint16(raw, pos)
        pos += 2
        match = token & 15
        match = 4 + (length() if match == 15 else match)
        if offset == 0 or offset > len(result) or len(result) + match > size:
            raise OriginFormatError("Invalid compressed object match")
        # A match may overlap itself. After one period, copying two periods
        # gives the same sequence. Keep each temporary slice at most 64 KiB.
        while match > offset:
            result.extend(result[-offset:])
            match -= offset
            if offset <= 32768:
                offset *= 2
        start = len(result) - offset
        result.extend(result[start : start + match])
    if len(result) != size:
        raise OriginFormatError("Incomplete compressed object")
    return result if result.startswith(prefix) else None


def encode_varint(value):
    out = bytearray()
    while value >= 128:
        out.append(128 | value & 127)
        value >>= 7
    out.append(value)
    return bytes(out)


def varint(b, p):
    value = 0
    for shift in range(0, 35, 7):
        if p >= len(b):
            break
        tag = b[p]
        p += 1
        value |= (tag & 127) << shift
        if tag < 128:
            return value, p
    raise OriginFormatError("Invalid Origin integer")


def worksheet_label_packet(b, header):
    """The framed UTF-8 worksheet label and its expanded bytes, including any suffix."""
    if header is None:
        raise OriginFormatError("Unresolved worksheet column labels")
    # Both packets are local to this column. An empty formula or label packet
    # has no newline. A nonempty packet is followed by exactly one separator.
    region = memoryview(b)[header.start : header.stop]
    size, pos = varint(region, 0)
    end = pos + size
    if size and (end >= len(region) or region[end] != 10):
        raise OriginFormatError("Invalid worksheet column formula extent")
    frame = end + int(bool(size))
    size, pos = varint(region, frame)
    if not size:
        return (header.start + frame, header.start + pos), b""
    end = pos + size
    if size > 8192 or end >= len(region) or region[end] != 10:
        raise OriginFormatError("Invalid worksheet column label extent")
    packet = region[pos:end]
    decoded = sparse_packet(
        packet,
        8192,
        oversized="Worksheet column labels exceed the text budget",
        invalid="Invalid worksheet column label encoding",
    )
    return (header.start + frame, header.start + end + 1), bytes(decoded)


def z_axis_record(raw, headers, stop):
    """The third component has its own compressed scale, outside the X/Y layer header."""
    axes = [
        (end, uint16(header, 37))
        for header, _, end in headers
        if header[:3] == b"\0\0\x23" and bytes(header[70:]).split(b"\0", 1)[0] == b"_Z_AXIS_VAR"
    ]
    if len(axes) != 1:
        raise OriginFormatError("Missing or ambiguous Z axis scale")
    ((end, expected),) = axes
    if raw[end : end + 2] != b"\0\x80":
        raise OriginFormatError("Missing Z axis scale")
    size, body = varint(raw, end + 2)
    frame = body + size
    end, scale = _lz4_record(raw, frame, stop, limit=1024)
    if len(scale) != expected or len(scale) < 42:
        raise OriginFormatError("Invalid Z axis scale")
    return (frame, end), scale


def depth_settings(raw, start, stop, *, user_parameter=False, plot_index=False):
    """Resolve the layer SYSTEM record that selects an XYY worksheet label row."""
    if raw[start : start + 3] != b"\0\n\0":
        raise OriginFormatError("Missing depth source settings")
    length, pos = varint(raw, start + 3)
    end = pos + length
    if end > stop or raw[pos : pos + 1] != b"\x01":
        raise OriginFormatError("Invalid depth source frame")
    pos += 1
    # These auxiliary properties can precede SYSTEM in either order.
    # Skip only a complete named, counted record within this layer frame.
    auxiliaries = {b"\x1b_spider_object\x05\x01", b"\x1dAxesDlgSettings\x04\x01"}
    while entry := next((k for k in auxiliaries if raw.startswith(k, pos, end)), None):
        auxiliaries.remove(entry)
        size, body = varint(raw, pos + len(entry))
        pos = body + size
        if pos >= end or raw[pos] != 0:
            raise OriginFormatError("Invalid layer object settings")
        pos += 1
    prefix = b"\x0bSYSTEM\x03\0" + bytes.fromhex("9e02019c0201")
    if not raw.startswith(prefix, pos) or pos + len(prefix) >= end:
        raise OriginFormatError("Unresolved worksheet depth source")
    row, pos = varint(raw, pos + len(prefix))
    source = {2: "label", 4: "unit", 6: "comment"}.get(row)
    if row == 0 and plot_index:
        source = "index"
    if row == 20 and user_parameter:
        source = "parameter"
    if source is None or pos > end:
        raise OriginFormatError("Unsupported worksheet row for depth")
    return source, memoryview(raw)[pos:end]


def worksheet_annotations(raw, start, stop):
    """Yield named sheet annotations before the first column header."""
    for annotation, _, end in framed_prefixes(raw, start, stop, 105):
        if annotation[:4] == b"\0\0\x06\0":
            yield bytes(annotation[70:102]).split(b"\0", 1)[0], end


def worksheet_labels(b, header):
    """Decode the column's short name, long name, units and comments."""
    _, value = worksheet_label_packet(b, header)
    if not value:
        return header.short, "", "", ""
    # Some worksheet columns append one empty, newline-delimited label packet.
    if value.endswith(b"\0\n\0"):
        value = value[:-2]
    if not value.endswith(b"\0") or b"\0" in value[:-1]:
        raise OriginFormatError("Unrecognized worksheet column label suffix")
    rows = value[:-1].decode("utf-8").split("\r\n", 2)
    long_name, units, comment = (rows + ["", "", ""])[:3]
    return header.short, long_name, units, comment


def _fpc(b, pos, count):
    # Small runs touch too few slots to amortize two 4096-entry tables.
    if count < 256:
        fcm, dfcm = defaultdict(int), defaultdict(int)
    else:
        fcm, dfcm = [0] * 4096, [0] * 4096
    fh = dh = last = 0
    values = array("Q")
    end = len(b)
    while count > 0:
        if pos >= end:
            raise OriginFormatError("Incomplete floating-point stream")
        pair = _FPC_PAIRS[b[pos]]
        pos += 1
        for differential, size in pair:
            if pos + size > end:
                raise OriginFormatError("Incomplete floating-point residual")
            if not count:
                # Odd runs still carry a second residual in the last pair.
                pos += size
                break
            residual = int.from_bytes(b[pos : pos + size], "little") if size else 0
            pos += size
            prediction = ((last + dfcm[dh]) & _MASK) if differential else fcm[fh]
            bits = prediction ^ residual
            values.append(bits)
            count -= 1
            # Wrap at prediction time. The hash only reads bits 40..51 of the difference.
            delta = bits - last
            fcm[fh] = bits
            dfcm[dh] = delta
            last = bits
            fh = ((fh << 6) ^ (bits >> 48)) & 4095
            dh = ((dh << 2) ^ (delta >> 40)) & 4095
    # The two native views share byte order. Convert all the original binary64
    # bit patterns at once, including signed zero and missing-value payloads.
    return memoryview(values).cast("B").cast("d").tolist(), pos


def _segment(b, p, limit):
    size, p = varint(b, p)
    n = (size + 1) // 2
    if not 0 < n <= limit or p >= len(b):
        raise OriginFormatError("Invalid worksheet segment length")
    tag = b[p]
    p += 1
    if tag == 12 and size & 1:
        return _fpc(b, p, n)
    if size & 1 and n != 1:
        raise OriginFormatError("Invalid worksheet literal run")
    value, p = decode_number(b, p, tag)
    return [value] * n, p


def encode_number(value):
    bits = struct.pack("<d", value)
    tail = bits.lstrip(b"\0")
    return bytes([8 + 9 * len(tail)]) + tail if tail else b"\x64"


def decode_number(b, p, tag):
    if tag == 101:
        return math.nan, p
    if tag == 100:
        return 0.0, p
    if 17 <= tag <= 80 and (tag - 8) % 9 == 0:
        k = (tag - 8) // 9
        if p + k <= len(b):
            return struct.unpack("<d", bytes(8 - k) + bytes(b[p : p + k]))[0], p + k
    raise OriginFormatError("Unsupported worksheet value")


def _segments(b, p, count, visit=None, first=0):
    values = []
    while len(values) < count:
        begin = p
        segment, p = _segment(b, p, count - len(values))
        if visit is not None:
            visit("doubles", begin, p, first + len(values), segment)
        values.extend(segment)
    return values, p


def _mixed(b, p, count, strings=None, visit=None, visit_run=None, *, raw_references=False):
    def text(ref):
        nonlocal strings
        if raw_references:
            return ref
        if ref == 0:
            return math.nan
        if callable(strings):
            strings = strings()
        if strings is None or ref not in strings:
            raise OriginFormatError("Unresolved worksheet text reference")
        return strings[ref]

    values = []
    while len(values) < count:
        begin_run, first = p, len(values)
        tag = b[p : p + 2]
        p += 2
        if tag == b"\0\0" and p < len(b):
            begin = p
            v, p = decode_number(b, p + 1, b[p])
            if visit is not None:
                visit("number", begin, p, len(values), [v])
            values.append(v)
        elif tag == b"\x01\x00":
            begin = p
            ref, p = varint(b, p)
            if visit is not None:
                visit("reference", begin, p, len(values), [ref])
            values.append(text(ref))
        elif tag == b"\xff\xff":
            n, p = varint(b, p)
            if not 0 < n <= count - len(values) or p >= len(b):
                raise OriginFormatError("Invalid mixed worksheet run")
            if b[p] == 0:
                row, p = _segments(b, p + 1, n, visit, len(values))
            elif b[p] == 1:
                p += 1
                row = []
                while len(row) < n:
                    begin = p
                    tag, p = varint(b, p)
                    length = (tag + 1) // 2
                    if not 0 < length <= n - len(row):
                        raise OriginFormatError("Invalid mixed worksheet text run")
                    refs = []
                    for _ in range(length if tag & 1 else 1):
                        ref, p = varint(b, p)
                        refs.append(ref)
                    if not tag & 1:
                        refs *= length
                    row.extend(text(ref) for ref in refs)
                    if visit is not None:
                        visit("references", begin, p, len(values) + len(row) - length, refs)
            else:
                raise OriginFormatError("Unknown worksheet run type")
            values.extend(row)
        else:
            raise OriginFormatError("Unsupported mixed worksheet cell")
        if visit_run is not None:
            visit_run("mixed", begin_run, p, first, values[first:])
    if b[p : p + 2] != b"\xce\xfa":
        raise OriginFormatError("Missing worksheet terminator")
    return values, p + 2


def _packed_values(body, p, rec, visit=None):
    integer = bool(rec.flags & 8)
    if rec.flags & 3 or rec.width not in (1, 2, 4) or (not integer and rec.width != 4):
        raise OriginFormatError("Unsupported worksheet storage class")
    values = []
    while len(values) < rec.rows:
        begin, first = p, len(values)
        raw, p = varint(body, p)
        n = (raw + 1) // 2
        if not 0 < n <= rec.rows - len(values):
            raise OriginFormatError("Invalid packed worksheet run")
        for _ in range(n if raw & 1 else 1):
            if integer and rec.width == 4:
                code, p = varint(body, p)
                if code > 0xFFFFFFFF:
                    raise OriginFormatError("Invalid 32-bit worksheet value")
                value = code if rec.unsigned else (code >> 1) ^ -(code & 1)
            else:
                data = body[p : p + rec.width]
                if len(data) != rec.width:
                    raise OriginFormatError("Incomplete packed worksheet value")
                value = (
                    int.from_bytes(data, "little", signed=not rec.unsigned)
                    if integer
                    else struct.unpack("<f", data)[0]
                )
                p += rec.width
            if raw & 1:
                values.append(value)
            else:
                values.extend([value] * n)
        if visit is not None:
            visit("packed", begin, p, first, values[first:])
    return values, p


def worksheet_checksum(body):
    # Both sums are linear modulo 2**32. Read full little-endian words
    # in place and zero-extend only the last partial word.
    a = b = 0
    end = len(body) - len(body) % 4
    for (word,) in struct.iter_unpack("<I", memoryview(body)[:end]):
        a += word
        b += a
    if end < len(body):
        a += int.from_bytes(body[end:], "little")
        b += a
    return a & 0xFFFFFFFF, b & 0xFFFFFFFF


def _early_column_end(body, p):
    # An optional counted property packet precedes three empty siblings.
    # Five further zeros close the dataset list before the first window.
    size, p = varint(body, p)
    if size:
        if body[p + size - 1 : p + size + 1] != b"\0\n" or (size > 1 and body[p] != 1):
            return False
        p += size + 1
    return body[p:] in (bytes(3), bytes(8))


def _column_payload(
    project, rec, remaining, *, strings=None, visit=None, visit_mixed_run=None, raw_references=False
):
    """Return the allocated cells and the end of their runs, before any unframed suffix."""
    if rec.rows > remaining or not 0 < rec.used <= rec.rows:
        raise OriginFormatError("Invalid worksheet extent or cell budget exceeded")
    body = memoryview(project)[rec.start : rec.end]
    if rec.checksum is not None and worksheet_checksum(body) != rec.checksum:
        raise OriginFormatError("Worksheet checksum differs from the project")
    count, p = varint(body, 1)
    if count != rec.rows or body[0] not in (4, 5):
        raise OriginFormatError("Invalid worksheet header")
    if rec.double_cells:
        values, p = _segments(body, p, count, visit)
    elif rec.mixed_cells:
        values, p = _mixed(
            body, p, count, strings, visit, visit_mixed_run, raw_references=raw_references
        )
    elif rec.checksum is None:
        values, p = _packed_values(body, p, rec, visit)
    else:
        raise OriginFormatError("Unsupported worksheet storage class")
    if rec.checksum is not None:
        complete = p == len(body)
    else:
        complete = (body[0] == 5 or rec.inline_pool(project)) and (
            _early_column_end(body, p) if early_layout(project) else body[p : p + 4] == bytes(4)
        )
    if not complete:
        raise OriginFormatError("Worksheet did not consume its declared extent")
    return values, p


def _column(
    project, rec, remaining, *, strings=None, visit=None, visit_mixed_run=None, include_unused=False
):
    values, _ = _column_payload(
        project, rec, remaining, strings=strings, visit=visit, visit_mixed_run=visit_mixed_run
    )
    return values if include_unused else values[: rec.used]


def _framed_headers(project, start, stop, prefix_size, *, minimum=None, initials=None):
    for match in _FRAMED.finditer(project, start, stop):
        try:
            length, origin = varint(project, match.end())
            end = origin + length
            if not length or end > stop:
                continue
            if initials is not None and (
                length < 2 or not 0 < project[origin] < 128 or project[origin + 1] not in initials
            ):
                continue
            prefix = sparse(project, origin, prefix_size, stop=end, minimum=minimum)
        except OriginFormatError:
            continue
        yield match.start(), prefix, origin, end


def worksheet_headers(project, start, stop, *, columns):
    """A column owns its labels up to the next column or sheet, even an unbound one."""
    pending = None
    # Neither prefix starts with three equal bytes. A repeat would span
    # at least three, so the first token must be a literal.
    initials = (0, 16) if columns else (0,)
    for frame, rec, origin, end in _framed_headers(project, start, stop, 39, initials=initials):
        if rec[:4] == b"\0\0^\0" or columns and rec[:4] in (b"\x10\0\0\0", b"\x10\1\0\0"):
            if pending is not None:
                yield (*pending, frame)
            pending = rec, origin, end
    if pending is not None:
        yield (*pending, stop)


def framed_prefixes(project, start, stop, prefix_size):
    """Read fixed prefixes only from length-framed records within this page."""
    for _, prefix, origin, end in _framed_headers(project, start, stop, prefix_size):
        yield prefix, origin, end


# Polygon and text records are the shortest and longest shared annotation headers.
# Bound temporary storage even for damaged projects. This is never a parsing limit.
_LAYER_HEADER_LIMIT = 2048
_SHORTEST_HEADER, _LONGEST_HEADER = 42, 105
# In-memory only. Store offsets and the actual prefix length so padding can
# never turn a short packet into a valid longer header.
_CACHED_HEADER = struct.Struct(f"NNNB{_LONGEST_HEADER}s")


def layer_prefixes(raw, first, last):
    """Reuse the same layer's annotation headers across readers, never across edits."""
    from functools import cache

    if not isinstance(raw, bytes):
        return framed_prefixes

    @cache
    def index():
        records = bytearray()
        limit = _LAYER_HEADER_LIMIT * _CACHED_HEADER.size
        headers = _framed_headers(raw, first, last, _LONGEST_HEADER, minimum=_SHORTEST_HEADER)
        for marker, prefix, origin, end in headers:
            if len(records) == limit:
                return None
            records += _CACHED_HEADER.pack(marker, origin, end, len(prefix), prefix)
        return records

    def prefixes(project, start, stop, prefix_size):
        if (
            project is raw
            and first <= start <= stop <= last
            and _SHORTEST_HEADER <= prefix_size <= _LONGEST_HEADER
        ):
            records = index()
            if records is not None:
                for marker, origin, end, size, prefix in _CACHED_HEADER.iter_unpack(records):
                    if marker >= stop:
                        break
                    # Bounds refer to the marker and complete packet, not its decoded prefix.
                    if marker >= start and end <= stop and size >= prefix_size:
                        yield bytearray(prefix[:prefix_size]), origin, end
                return
        yield from framed_prefixes(project, start, stop, prefix_size)

    return prefixes


def _layer_axis_settings(b, at, end, stop):
    """A counted axis-settings tree directly following its owner's sparse header."""
    if b[end : end + 3] != b"\0\n\0":
        return False
    try:
        size, body = varint(b, end + 3)
    except OriginFormatError:
        return False
    finish = body + size
    if finish >= stop or b[finish - 1 : finish + 1] != b"\0\n":
        return False
    if b.startswith(b"\x01\x1dAxesDlgSettings\x04\x01", body, finish):
        return True
    # Some layers have a SYSTEM tree followed by the compressed Cartesian
    # axis object. Validate the object's own extent before trusting the name.
    return (
        b.startswith(b"\x01\x0bSYSTEM\x03\x00", body, finish)
        and layer_axis_object(b, at, stop, CARTESIAN_AXIS_OBJECT) is not None
    )


def _layer_headers(b, start, stop):
    for m in _LAYER_PREFIX.finditer(b, start, stop):
        at = m.start()
        end = record_end(b, at)
        if (
            end is not None
            and end <= stop
            and (b[at + 3] in _LAYER_FLAGS or _layer_axis_settings(b, at, end, stop))
        ):
            yield at


def _windows(b):
    found = []
    for m in _WINDOW.finditer(b):
        at = m.start("header")
        end = record_end(b, at)
        if end is None:
            continue
        try:
            header = sparse(memoryview(b)[at:end], 0, 91)
            raw, _, pad = bytes(header[2:27]).partition(b"\0")
            name = raw.decode("utf-8")
        except (OriginFormatError, UnicodeDecodeError):
            continue
        if (
            header[:2] != bytes(2)
            or not name
            or any(pad)
            or not all(c.isalnum() or c in "_-" for c in name)
        ):
            continue
        # Origin stores the page's physical device resolution in this header.
        # Several other short-name records use the same initial two zero bytes.
        if not all(struct.unpack_from("<HH", header, 87)):
            continue
        # A compressed layer header can also spell a valid short name ("_", "C").
        # Its following counted axis-settings object identifies the layer even
        # when the bytes at the window DPI offsets happen to be nonzero.
        if _LAYER_PREFIX.match(b, at) and _layer_axis_settings(b, at, end, len(b)):
            continue
        if _LAYER_PREFIX.match(b, at) and b[at + 3] in _LAYER_FLAGS:
            try:
                size, body = varint(b, end)
            except OriginFormatError:
                continue
            # Windows have a counted caption. A nonempty caption ends with NUL
            # and its record delimiter. Embedded worksheet layers can instead
            # have a binary payload beginning with a nonzero count.
            if size and b[body + size - 1 : body + size + 1] != b"\0\n":
                continue
        found.append((m.start(), at, name))
    if not found:
        raise OriginFormatError("No supported Origin window records")
    return found


def _worksheet_records(b, first):
    records = {}
    previous = None
    # 文件头里的长度、偏移字节偶尔恰好像一个记录帧，指向某条真记录的尾部。
    headless, parsed = set(), set()
    start_at = preview_directory_header(b)[0] + 142 if early_layout(b) else 0
    for candidate in _FRAMED.finditer(b, start_at, first):
        try:
            size, at = varint(b, candidate.end())
        except OriginFormatError:
            continue
        trailer = at + size
        if not 0 < size < 300 or trailer >= first:
            continue
        if start_at:
            # In this layout, lengths belong to the sparse headers alone.
            # Require a whole header between the list separators and row stream.
            if not b.startswith((b"\0\x04", b"\0\x05"), trailer) or (
                candidate.start() != start_at
                and b[candidate.start() - 3 : candidate.start()] != bytes(3)
            ):
                continue
            # These separators can occur inside a packed array.
            try:
                header = sparse_packet(b[at:trailer], 147)
            except OriginFormatError:
                continue
            if header is None or len(header) != 147 or header[:2] != bytes(2):
                continue
            start = trailer + 1
            extent = first
            checksum = None
        else:
            if trailer + 26 >= first or not b.startswith(_DATASET_TRAILER, trailer):
                continue
            try:
                header = sparse(b[at:trailer], 0, 147)
            except OriginFormatError as exc:
                headless.add(trailer)
                error = exc
                continue
            parsed.add(trailer)
            length, a, c = struct.unpack_from("<QII", b, trailer + 9)
            start = trailer + 26
            no_length = length == 0x2222222222222222
            if b[trailer + 25] not in (0, 10) or (
                not no_length and not 2 <= length <= first - start
            ):
                raise OriginFormatError("Incomplete worksheet payload")
            extent = first if no_length else start + length
            checksum = None if no_length else (a, c)
        name = bytes(header[88:]).split(b"\0", 1)[0].decode("utf-8")
        if not name or name in records:
            raise OriginFormatError("Missing or ambiguous worksheet column name")
        rows, used = (struct.unpack_from("<I", header, i)[0] for i in (25, 33))
        if previous is not None:
            records[previous] = replace(records[previous], end=candidate.start())
        records[name] = ColumnRecord(
            start,
            extent,
            rows,
            used,
            header[61],
            header[23],
            bool(header[63] & 8),
            checksum,
            storage_header=(candidate.start(), trailer),
            storage_type=header[22],
            missing_float=struct.unpack_from("<f", header, 132)[0]
            if header[22] == 3 and header[61] == 4 and not header[23] & 0x0B and header[131] == 1
            else None,
        )
        previous = name if checksum is None else None
    if headless - parsed:
        raise error
    return records


def project_windows(b: bytes):
    if not b.startswith(b"CPYUA "):
        raise OriginFormatError("Expected an Origin OPJU project")
    return _windows(b)


def read_graphs(b: bytes, *, page_properties=None, allow_empty=False):
    return window_graphs(
        b, project_windows(b), page_properties=page_properties, allow_empty=allow_empty
    )


def window_graphs(b, windows, *, page_properties, allow_empty):
    records = _worksheet_records(b, windows[0][0])
    # An Origin plot refers to numeric column IDs. The same short name can occur
    # on several sheets and carries no sheet number in the window's column header.
    by_name = {}
    for dataset_name in records:
        base, _, _sheet = dataset_name.partition("@")
        by_name.setdefault(base.casefold(), []).append(dataset_name)
    column_names = sorted(by_name)
    groups = {}
    labels = {}
    graphs = []
    for i, (_, at, name) in enumerate(windows):
        stop = windows[i + 1][0] if i + 1 < len(windows) else len(b)
        has_columns = False
        sheet = None
        sheet_number = 0
        sheet_header_start = sheet_header_end = None
        sheet_uid = None
        column_index = -1
        # Only a book whose full prefix occurs in the dataset table can own a column.
        # Splitting on the first underscore would miss names like Run_2_A.
        prefix = name.casefold() + "_"
        pos = bisect_left(column_names, prefix)
        headers = ()
        if pos < len(column_names) and column_names[pos].startswith(prefix):
            headers = worksheet_headers(b, at, stop, columns=True)
        for rec, rec_start, end, boundary in headers:
            if rec[0] == 0:
                sheet_header_start, sheet_header_end = rec_start, end
                sheet_number += 1
                sheet = None
                column_index = -1
                full = sparse(b, rec_start, 261, minimum=39, stop=end)
                sheet_uid = struct.unpack_from("<I", full, 257)[0] if len(full) == 261 else None
                try:
                    size, begin = varint(b, end)
                    finish = begin + size
                    if 0 < size <= 255 and finish < stop and b[finish] == 10:
                        sheet = b[begin:finish].decode("utf-8")
                except (UnicodeDecodeError, OriginFormatError):
                    pass
                continue
            column_index += 1
            short = bytes(rec[18:30]).split(b"\0", 1)[0]
            try:
                short_name = short.decode("utf-8")
                key = prefix + short_name.casefold()
            except UnicodeDecodeError:
                continue
            if key not in by_name:
                continue
            cid = uint16(rec, 4)
            if not cid or cid in labels:
                raise OriginFormatError("Ambiguous worksheet column id")
            groups.setdefault(key, []).append(cid)
            labels[cid] = WorksheetHeader(
                name,
                sheet,
                short_name,
                end,
                boundary,
                sheet_uid,
                column_index,
                rec_start,
                sheet_number,
                sheet_header_end,
                sheet_header_start,
            )
            has_columns = True
        if has_columns:
            continue
        header_end = record_end(b, at)
        anchors = list(_layer_headers(b, header_end, stop))
        if anchors:
            header = sparse(b, at, 177, minimum=91, stop=header_end)
            graphs.append((name, header, anchors, stop))
            if page_properties is not None:
                page_properties[name] = (header_end, anchors[0])

    ids = {}
    ordered_datasets = list(records)
    for key, cids in groups.items():
        values = by_name[key]
        if len(values) != len(cids):
            continue
        if len(cids) == 1:
            ids[cids[0]] = values[0]
        elif all(
            0 < cid <= len(ordered_datasets) and ordered_datasets[cid - 1] == dataset
            for cid, dataset in zip(sorted(cids), values, strict=True)
        ):
            # Require agreement between record order and the book/column name before
            # choosing among repeated short names. Unresolved IDs remain explicit.
            ids.update(zip(sorted(cids), values, strict=True))
    for cid, name in ids.items():
        label = labels[cid]
        suffix = name.partition("@")[2] or "1"
        if suffix != str(label.sheet_number):
            label = replace(label, sheet=None)
        records[name] = replace(records[name], labels=label)
    if not graphs and not allow_empty:
        raise OriginFormatError("No supported Origin graph layers")
    return graphs, ids, records


@dataclass(frozen=True)
class PageLegendTemplate:
    text: str
    flat: bool  # Older panels read only a leading SYSTEM with flat scalar groups.


def _system_legend_template(data, pos, *, flat):
    depth = 0
    found = None
    complete = False
    while True:
        group, pos = varint(data, pos)
        if not group:
            if depth == 0:
                if found is not None:
                    return found
                break
            depth -= 1
            if depth == 0 and found is not None:
                complete = True
            continue
        if data[pos : pos + 1] != b"\x01":
            raise OriginFormatError("Invalid page property group")
        flat = flat and depth == 0
        pos += 1
        template = None
        while True:
            key, pos = varint(data, pos)
            if not key:
                break
            kind, pos = varint(data, pos)
            if kind == 1:
                _, pos = varint(data, pos)
            elif kind == 3:
                size, pos = varint(data, pos)
                if size > len(data) - pos:
                    raise OriginFormatError("Invalid page property string")
                if depth == 0 and group == 116 and key == 280:
                    if template is not None or size > 8192:
                        raise OriginFormatError("Invalid custom legend format")
                    template = bytes(data[pos : pos + size]).decode()
                pos += size
            elif kind == 2 and pos + 8 <= len(data):
                pos += 8  # native double
                flat = False
            elif kind == 4 and data[pos : pos + 1] == b"\0":
                pos += 1  # empty array
                flat = False
            elif complete and group != 116 and kind not in (1, 2, 3, 4):
                # A later independent group can use a different property type. The
                # root legend group, including its child list, has already ended.
                return found
            else:
                raise OriginFormatError("Unknown page property type")
        if template is not None:
            if found is not None:
                raise OriginFormatError("Ambiguous page legend template")
            found = PageLegendTemplate(template, flat and data[pos : pos + 1] == b"\0")
        # Scalar properties are followed by a zero-terminated list of child groups.
        depth += 1
    raise OriginFormatError("Unresolved native custom legend format")


def page_legend_template(b, extent):
    """Read the selected page's own SYSTEM legend group, skipping framed sibling properties."""
    start, stop = extent
    region = memoryview(b)[start:stop]
    pos = 0
    for _ in range(2):  # window label, then page properties
        size, begin = varint(region, pos)
        end = begin + size
        if size and (end >= len(region) or region[end] != 10):
            raise OriginFormatError("Invalid page property packet")
        pos = end + int(bool(size))
    data = region[begin:end]
    if data[:1] != b"\x01":
        raise OriginFormatError("Unresolved custom legend property tree")
    pos = 1
    while pos < len(data) and data[pos]:
        at = pos
        tag, pos = varint(data, pos)
        end = pos + (tag + 1) // 2
        if not tag & 1 or end + 2 > len(data):
            raise OriginFormatError("Invalid named page property")
        name, kind = data[pos:end], data[end : end + 2]
        pos = end + 2
        if name == b"SYSTEM" and kind == b"\x03\0":
            return _system_legend_template(data, pos, flat=at == 1)
        if kind not in (b"\x04\x01", b"\x05\x01"):
            raise OriginFormatError("Unknown named page property")
        size, pos = varint(data, pos)
        pos += size
        if data[pos : pos + 1] != b"\0":
            raise OriginFormatError("Invalid named page property extent")
        pos += 1
    raise OriginFormatError("Unresolved custom legend property tree")


def legend_custom_format(b, extent):
    return page_legend_template(b, extent).text


def _is_point_record(packet):
    """A column's per-point style can sit in the plot list; it is not a DataPlot."""
    try:
        record = sparse_packet(packet, 431)
    except OriginFormatError:
        return False
    return record is not None and len(record) == 431


def plot_spans(b, start, end):
    for m in _CURVE.finditer(b, start, end):
        # A DataPlot header is a length-framed sparse record, not a token inside a style.
        at = m.start()
        stop = record_end(b, at)
        if stop is None or stop > end or _is_point_record(memoryview(b)[at:stop]):
            continue
        yield at, stop


def plot_headers(b, start, end):
    for at, stop in plot_spans(b, start, end):
        packet = memoryview(b)[at:stop]
        if short_plot_layout(b):
            header = sparse_packet(packet, 515)
            if header is None or len(header) != 515:
                raise OriginFormatError("Invalid Origin plot header")
        else:
            header = sparse(packet, 0, 519)
        yield header, at, stop


def empty_plot_list(raw, start, stop):
    """Where the first axis of a layer without any plot starts, or None."""
    axis = AXIS_FORMAT.search(raw, start, stop)
    # The last annotation closes with one or two zero bytes before its list ends.
    lists = tuple(b"\n" + bytes(n) + b"\n" + (bytes(5) + b"\n") * 2 for n in (6, 7))
    return axis.start() if axis and raw.endswith(lists, start, axis.start()) else None


def empty_cartesian_plots(raw, start, stop, *, linked=False):
    """A layer without plots. A linked ruler layer stores no axis object of its own."""
    return empty_plot_list(raw, start, stop) is not None and (
        linked or layer_axis_object(raw, start, stop, CARTESIAN_AXIS_OBJECT) is not None
    )


def plot_y_offset(record):
    return struct.unpack_from("<d", record, PLOT_Y_OFFSET)[0]


def plot_columns(record, ids):
    """Worksheet identities and row bounds of one numbered DataPlot, without loading cells."""
    return (
        record,
        ids.get(uint16(record, 35)),
        ids.get(uint16(record, 4)),
        *struct.unpack_from("<II", record, 7),
    )
