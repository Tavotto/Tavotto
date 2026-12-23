"""Origin's unsorted text categories are indexed in worksheet order."""

from . import opju, originpack
from .opju import OriginFormatError, encode_varint, varint


def _word(body, p):
    size, p = varint(body, p)
    if size > len(body) - p:
        raise OriginFormatError("Incomplete category name")
    try:
        return bytes(body[p : p + size]).decode("utf-8"), p + size
    except UnicodeDecodeError as exc:
        raise OriginFormatError("Invalid UTF-8 category name") from exc


def _read(raw, rec, remaining):
    if (
        rec.checksum is not None
        or rec.flags & 0x0B
        or not rec.width
        or not 0 < rec.used <= rec.rows <= remaining
    ):
        raise OriginFormatError("Unsupported categorical worksheet storage")
    body = memoryview(raw)[rec.start : rec.end]
    count, p = varint(body, 1)
    if body[0] != 5 or count != rec.rows:
        raise OriginFormatError("Invalid categorical worksheet header")
    values = []
    for row in range(count):
        word, p = _word(body, p)
        if row < rec.used and (
            not word or len(word.encode()) > rec.width or any(ord(c) < 32 for c in word)
        ):
            raise OriginFormatError("Unresolved or truncated category cell")
        values.append(word)
    rows_end = p
    size, p = varint(body, p)
    p += size
    if size:
        if body[p : p + 1] != b"\n":
            raise OriginFormatError("Incomplete category properties")
        p += 1
    frame = p
    size, p = varint(body, p)
    end = p + size
    if body[end : end + 1] != b"\n":
        raise OriginFormatError("Incomplete category table")
    table = body[p:end]
    version, p = varint(table, 0)
    kind, p = varint(table, p)
    mode, p = varint(table, p)
    if (version, kind) != (2, 3) or mode not in (0x10000, 0x50000):
        raise OriginFormatError("Unsupported category ordering")
    count_offset = p
    n, p = varint(table, p)
    buckets, p = varint(table, p)
    if n > rec.rows or not buckets:
        raise OriginFormatError("Invalid category table size")
    names, codes = {}, set()
    for _ in range(n):
        name, p = _word(table, p)
        code, p = varint(table, p)
        if not name or name in names or code in codes or code % 2 or not 2 <= code <= 2 * n:
            raise OriginFormatError("Invalid category table entry")
        names[name] = code
        codes.add(code)
    if table[p:] != bytes(2):
        raise OriginFormatError("Unsupported category table suffix")
    order = sorted(names, key=names.get)
    return (values, rows_end, frame, end, bytes(table[:count_offset]), buckets), order


def read(raw, rec, remaining, *, worksheet_order=False):
    record, order = _read(raw, rec, remaining)
    if worksheet_order and order != list(dict.fromkeys(record[0][: rec.used])):
        raise OriginFormatError("Unsupported explicit group category order")
    return record


def edited_order(order, original, updated):
    """Preserve explicit category ranks and let worksheet-ordered categories follow edited cells."""
    if order == list(dict.fromkeys(original)):
        return list(dict.fromkeys(updated))
    members = {}
    for old, new in zip(original, updated, strict=True):
        members.setdefault(old, {})[new] = None
    levels = dict.fromkeys(name for old in order for name in members.get(old, (old,)))
    levels.update(dict.fromkeys(updated))
    return list(levels)


def rewrite(raw, rec, edits):
    record, order = _read(raw, rec, opju.MAX_JSON_NODES)
    values, rows_end, frame, end, prefix, buckets = record
    original = values[: rec.used]
    for row, value in edits.items():
        if not 0 <= row < rec.used:
            raise OriginFormatError("Category edit exceeds the active worksheet rows")
        values[row] = value
    levels = edited_order(order, original, values[: rec.used])
    words = [name.encode() for name in values]
    width = max(map(len, words))
    changes = {}
    if width > rec.width:
        if width > 255 or rec.storage_header is None:
            raise OriginFormatError("Category exceeds native text column capacity")
        start, stop = rec.storage_header
        _, payload = varint(raw, start + 1)
        header = bytearray(raw[payload:stop])
        originpack.replace_sparse(header, 61, bytes([width]), allow_resize=True)
        changes[start, stop] = b"\x80" + encode_varint(len(header)) + header

    def counted(word):
        return encode_varint(len(word)) + word

    table = (
        prefix
        + encode_varint(len(levels))
        + encode_varint(buckets)
        + b"".join(
            counted(word.encode()) + encode_varint(2 * i) for i, word in enumerate(levels, 1)
        )
        + bytes(2)
    )
    _, first = varint(raw, rec.start + 1)
    changes[first, rec.start + rows_end] = b"".join(map(counted, words))
    changes[rec.start + frame, rec.start + end] = counted(table)
    return changes
