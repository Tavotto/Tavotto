"""Origin's unsorted text categories are indexed in worksheet order."""

from .opju import OriginFormatError, varint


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
