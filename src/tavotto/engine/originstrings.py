"""Read and extend a mixed worksheet column's private string pool without moving existing references."""

import re
import struct
from dataclasses import dataclass

from . import opju
from .opju import OriginFormatError

_POOL_HEADER = bytes.fromhex("771111110200010004000000")
_COLUMN_LABEL_GROUP = b"\x8e\x02\x01"


@dataclass(frozen=True)
class BoxGroupLabels:
    names: list
    title: str | None
    fields: list


def box_group_labels(raw, records):
    """Read the ordered category-label row from the actual plotted columns' owning sheet."""
    columns = [rec.labels for rec in records]
    if not columns or any(
        c is None or c.sheet_header_end is None or c.header_start is None for c in columns
    ):
        raise OriginFormatError("Missing grouped box worksheet")
    if len({(c.book, c.sheet_header_end) for c in columns}) != 1:
        raise OriginFormatError("Ambiguous grouped box worksheet")
    size, name = opju.varint(raw, columns[0].sheet_header_end)
    after = name + size
    if not 0 < size <= 255 or raw[after : after + 2] != b"\n\0":
        raise OriginFormatError("Invalid grouped box worksheet name")
    length, pos = opju.varint(raw, after + 2)
    property_end = pos + length
    first_column = min(c.header_start for c in columns)
    if property_end >= first_column or raw[property_end] != 10:
        raise OriginFormatError("Invalid grouped box worksheet properties")
    packet = memoryview(raw)[pos:property_end]
    prefix = (
        bytes.fromhex("01 0b")
        + b"SYSTEM"
        + bytes.fromhex("03 00 f802 01 70 04 01 1e 00 70 01 d402 06")
    )
    if packet[: len(prefix)] != prefix:
        raise OriginFormatError("Unknown grouped box category row")
    count, i = opju.varint(packet, len(prefix))
    if not 0 < count <= 4096:
        raise OriginFormatError("Invalid grouped box category count")
    for _ in range(count):
        size, i = opju.varint(packet, i)
        if not 0 < size <= 8192 or i + size > len(packet):
            raise OriginFormatError("Invalid grouped box category")
        i += size
    if packet[i : i + 4] != bytes.fromhex("8a 01 04 01") or any(
        c.column_index is None or not 0 <= c.column_index < count for c in columns
    ):
        raise OriginFormatError("Unresolved grouped box category")
    title = None
    for header, _, end in opju.framed_prefixes(raw, property_end + 1, first_column, 77):
        if header[:3] != b"\0\0#" or header[70:76] != b"_LGS2\0" or raw[end : end + 2] != b"\0\x80":
            continue
        size, body = opju.varint(raw, end + 2)
        style = opju.lz4_object(raw, body + size, first_column, limit=1 << 20)
        # One category-label row in the worksheet display settings.
        # Byte 5 is the writer's version: 0x25 before, 0x28 from Origin 2027.
        if style[:5] != bytes.fromhex("f383f7d3 05") or style[5] not in (0x25, 0x28):
            continue
        if style[6:11] != bytes.fromhex("0100000201"):
            continue
        if style[5] == 0x28:
            opju.note_resaved_layout("worksheet style")
        ncols, i = opju.varint(style, 11)
        prefix = bytes.fromhex("0002041ea2020000010901")
        if ncols != count or style[i : i + len(prefix)] != prefix:
            continue
        size, i = opju.varint(style, i + len(prefix))
        if 0 < size <= 8192 and style[i + size : i + size + 1] == b"\0":
            if title is not None:
                raise OriginFormatError("Ambiguous grouped box label row")
            title = bytes(style[i : i + size]).decode("utf-8")
    # The sheet array identifies the grouping row. The plotted category text
    # comes from property 306 of each source column, independently of that array.
    names, fields = [], []
    for record in records:
        groups = [
            v for kind, v in _properties(raw, record, parameter_key=306) if kind == "parameters"
        ]
        if len(groups) != 1 or len(groups[0][0]) != 1:
            raise OriginFormatError("Unresolved plotted category label")
        ((name, begin, end),), span = groups[0]
        names.append(name)
        fields.append((span, (begin, end)))
    return BoxGroupLabels(names, title, fields)


@dataclass
class StringPool:
    strings: dict
    prefix: bytes
    words: bytes
    bounds: tuple
    legacy_length: bool

    @property
    def last_row(self):
        return struct.unpack_from("<i", self.prefix, 12)[0]


def _column_parameters(packet, p, *, parameter_key):
    """Read the column's length-prefixed parameter arrays inside its SYSTEM group."""
    p += len(_COLUMN_LABEL_GROUP)
    params = None
    while p < len(packet) and packet[p]:
        key, p = opju.varint(packet, p)
        if key not in (272, 306) or packet[p : p + 1] != b"\x06":
            raise OriginFormatError("Unsupported worksheet parameter property")
        count, p = opju.varint(packet, p + 1)
        if count > min(len(packet) - p, opju.MAX_JSON_NODES):
            raise OriginFormatError("Truncated worksheet parameter array")
        values = []
        for _ in range(count):
            begin = p
            length, p = opju.varint(packet, p)
            if length > len(packet) - p:
                raise OriginFormatError("Truncated worksheet parameter value")
            if key == parameter_key:
                if length > 8192:
                    raise OriginFormatError("Worksheet parameter exceeds the text budget")
                values.append((bytes(packet[p : p + length]).decode(), begin, p + length))
            p += length
        # The two arrays can contain identical strings in different orders.
        # Legend @LPn uses the worksheet's ordered parameter rows (property 272).
        if key == parameter_key:
            if params is not None:
                raise OriginFormatError("Ambiguous worksheet parameter array")
            params = values
    if packet[p : p + 3] != bytes(3):
        raise OriginFormatError("Invalid worksheet parameter group extent")
    return params or [], p + 3


def _system_end(packet, p):
    # SYSTEM stores unlabelled scalar switches and length-delimited byte arrays.
    # Read complete members so arbitrary bytes inside an array cannot become a property.
    while p < len(packet) and packet[p]:
        key, p = opju.varint(packet, p)
        if key & 1 or p >= len(packet):
            raise OriginFormatError("Invalid worksheet system property")
        kind = packet[p]
        p += 1
        if kind == 6:
            length, p = opju.varint(packet, p)
            p += length
        elif kind != 1:
            raise OriginFormatError("Unsupported worksheet system property")
    if packet[p : p + 3] != bytes(3):
        raise OriginFormatError("Invalid worksheet system property extent")
    return p + 3


def _property_extent(packet, field, *, string_pool):
    # Older Tavotto copies emitted a uint16 in place of the varint and zero
    # separator. Recognise only the old writer's exact all-literal string pool.
    if string_pool and field + 6 <= len(packet):
        packed, size = struct.unpack_from("<HI", packet, field)
        start, end = field + 6, field + 2 + packed
        if 128 <= packed and end < len(packet) and 28 <= size <= 1 << 20:
            prefix = opju.lz4_literal_prefix(size)
            signature = prefix + _POOL_HEADER
            if (
                end - start == size + len(prefix)
                and packet[start : start + len(signature)] == signature
            ):
                return start, end, True
    length, marker = opju.varint(packet, field)
    start, end = marker + 5, marker + 1 + length
    if (
        start < end < len(packet)
        and packet[marker] == 0
        and packet[field:marker] == opju.encode_varint(length)
    ):
        return start, end, False
    raise OriginFormatError("Invalid worksheet property extent")


def _properties(raw, rec, *, parameter_key=None):
    offset = rec.end
    if rec.checksum is None:
        if not rec.inline_pool(raw):
            raise OriginFormatError("Unresolved native worksheet properties")
        # A 4.3268 mixed column has no byte count. Walk exactly its declared
        # rows, including text references, to locate the following pool.
        _, consumed = opju._column_payload(raw, rec, opju.MAX_JSON_NODES, raw_references=True)
        offset = rec.start + consumed
    size, p = opju.varint(raw, offset)
    if not size:
        return
    packet_start = p
    end = p + size
    if end >= len(raw) or raw[p] != 1 or raw[end] != 10 or raw[end - 1] != 0:
        raise OriginFormatError("Invalid worksheet property list")
    packet = memoryview(raw)[p:end]
    p = 1
    while p < len(packet) - 1:
        tag, p = opju.varint(packet, p)
        name_size = (tag + 1) // 2
        name = packet[p : p + name_size]
        p += name_size
        if tag & 1 and name == b"SYSTEM" and packet[p : p + 2] == b"\x03\0":
            p += 2
            if packet[p : p + len(_COLUMN_LABEL_GROUP)] == _COLUMN_LABEL_GROUP:
                rows, p = _column_parameters(packet, p, parameter_key=parameter_key)
                if parameter_key is not None:
                    yield "parameters", (rows, (offset, end))
            else:
                p = _system_end(packet, p)
            continue
        if not tag & 1 or packet[p : p + 2] != b"\x05\x01":
            raise OriginFormatError("Unsupported worksheet property")
        field = p + 2
        is_pool = name == b"_MSER_STRINGS_PSET"
        start, p, legacy = _property_extent(packet, field, string_pool=is_pool)
        if is_pool:
            bounds = (packet_start, end, packet_start + field, packet_start + p, offset)
            yield "pool", (packet, start, p, bounds, legacy)
    if p != len(packet) - 1:
        raise OriginFormatError("Invalid worksheet property list extent")


@dataclass(frozen=True)
class DepthParameter:
    value: str
    frame: tuple
    span: tuple
    formula: bool

    def replace(self, raw, value):
        # Origin stores the cell's formula mode separately from its text. Keep
        # that mode: a bare 2.75 in a formula cell is evaluated as .75 by Viewer.
        text = (("=" if self.formula else "") + value).encode()
        if not 0 < len(text) <= 8192:
            raise OriginFormatError("Depth parameter exceeds the worksheet text budget")
        _, pos = opju.varint(raw, self.frame[0])
        begin, end = self.span
        packet = (
            raw[pos : pos + begin]
            + opju.encode_varint(len(text))
            + text
            + raw[pos + end : self.frame[1]]
        )
        return opju.encode_varint(len(packet)) + packet


def depth_parameter(raw, record):
    """The first user parameter belongs to the physical worksheet column, including sliced plots."""
    groups = [v for kind, v in _properties(raw, record, parameter_key=306) if kind == "parameters"]
    if len(groups) != 1 or not groups[0][0]:
        raise OriginFormatError("Missing worksheet depth parameter")
    rows, frame = groups[0]
    value, begin, end = rows[0]
    formula = value.startswith("=")
    if formula:
        # Origin's j is the one-based worksheet column number. Read the supported
        # formula without running LabTalk or substituting the curve's plot order.
        column = record.labels
        if value == "=j-1" and column is not None and column.column_index is not None:
            value = str(column.column_index)
        elif re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value[1:]):
            value = value[1:]
        else:
            raise OriginFormatError("Unsupported worksheet depth formula")
    return DepthParameter(value, frame, (begin, end), formula)


def parameters(raw, rec):
    rows = None
    for kind, value in _properties(raw, rec, parameter_key=272):
        if kind == "parameters":
            if rows is not None:
                raise OriginFormatError("Ambiguous worksheet parameter groups")
            rows = [name for name, _, _ in value[0]]
    return rows or []


def resolver(raw, rec):
    """Read a pool only when a mixed cell has a nonempty text reference."""
    return lambda: read(raw, rec, limit=opju.MAX_JSON_NODES).strings


def read(raw, rec, *, limit):
    """Offsets in a text cell are one-based byte offsets into this column's own pool."""
    strings = None
    for kind, value in _properties(raw, rec):
        if kind != "pool":
            continue
        packet, start, p, bounds, legacy_length = value
        expanded = struct.unpack_from("<I", packet, start - 4)[0]
        obj = opju.lz4_block(packet, start, p, expanded, limit=1 << 20)
        if strings is not None or len(obj) < 28 or obj[:12] != _POOL_HEADER:
            raise OriginFormatError("Unsupported worksheet string pool")
        n, count = struct.unpack_from("<II", obj, 16)
        if len(obj) != n + 28 or obj[-4:] != bytes(4) or count > limit:
            raise OriginFormatError("Invalid worksheet string pool extent")
        strings = {}
        # The fourth word is the inclusive row extent of the text references.
        prefix, words = bytes(obj[:16]), bytes(obj[24:-4])
        offset = 24
        for _ in range(count):
            nul = obj.find(0, offset, 24 + n)
            if nul < 0:
                raise OriginFormatError("Unterminated worksheet string")
            try:
                strings[offset - 23] = obj[offset:nul].decode("utf-8")
            except UnicodeDecodeError as exc:
                raise OriginFormatError("Invalid UTF-8 in worksheet string pool") from exc
            offset = nul + 1
        if offset != 24 + n:
            raise OriginFormatError("Invalid worksheet string count")
    if strings is None:
        raise OriginFormatError("Missing worksheet string pool")
    return StringPool(strings, prefix, words, bounds, legacy_length)


def intern(raw, rec, edits, *, pool, extend_rows=False):
    refs = {text: offset for offset, text in pool.strings.items()}
    words = bytearray(pool.words)
    count = len(pool.strings)
    for word in edits.values():
        if word in refs:
            continue
        encoded = word.encode("utf-8")
        if len(words) + len(encoded) + 29 > 1 << 20 or count >= opju.MAX_JSON_NODES:
            raise OriginFormatError("Edited worksheet string pool exceeds its bounds")
        refs[word] = 1 + len(words)
        words.extend(encoded + b"\0")
        count += 1
    changes = {}
    prefix = pool.prefix
    if extend_rows and edits and max(edits) > pool.last_row:
        prefix = prefix[:12] + struct.pack("<i", max(edits))
    if count != len(pool.strings) or pool.legacy_length or prefix != pool.prefix:
        data = prefix + struct.pack("<II", len(words), count) + words + bytes(4)
        start, end, field, following, offset = pool.bounds
        source = memoryview(raw)
        packet = b"".join(
            (source[start:field], opju.encode_lz4_property(data), source[following:end])
        )
        changes[offset, end] = opju.encode_varint(len(packet)) + packet
    return pool.strings, {row: refs[word] for row, word in edits.items()}, changes
