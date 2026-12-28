"""Read and reassemble graph windows stored as worksheet report objects in CPYUA projects."""

import struct
from dataclasses import dataclass

from . import opju, originpack
from .opju import OriginFormatError

_PROPERTY = b"\x01\x09_SEPD\x05\x01"
_LIMIT = 16 << 20


@dataclass(frozen=True)
class SheetGraph:
    book: str
    sheet: str
    prefix: bytes
    graph: bytes
    span: tuple[int, int]

    @property
    def name(self):
        return f"[{self.book}]{self.sheet}"

    def project(self, raw):
        """Expose the native page records alongside the original worksheets and style directory."""
        directory = opju.preview_directory_header(raw)[2]
        return originpack.assemble(
            raw, {(directory - 1, directory): raw[directory - 1 : directory] + b"\n" + self.graph}
        )

    def graph_name(self):
        windows = opju._windows(b"\0\n" + self.graph)
        if len(windows) != 1 or windows[0][0] != 1:
            raise OriginFormatError("Ambiguous worksheet graph window")
        return windows[0][2]

    def repack(self, projected):
        """Move the edited page back into its sheet, preserving sibling sheets and project edits."""
        directory = opju.preview_directory_header(projected)[2]
        windows = opju._windows(projected)
        start, _, name = windows[-1]
        if (
            name != self.graph_name()
            or not start < directory
            or projected[start : start + 2] != b"\n\x80"
        ):
            raise OriginFormatError("Missing edited worksheet graph window")
        targets = [
            g for g in sheet_graphs(projected) if (g.book, g.sheet) == (self.book, self.sheet)
        ]
        if (
            len(targets) != 1
            or targets[0].span[1] >= start
            or targets[0].graph != self.graph
            or targets[0].prefix != self.prefix
        ):
            raise OriginFormatError("Worksheet graph owner changed during editing")
        changes = {(start, directory): b""}
        graph = projected[start + 1 : directory]
        if graph != self.graph:
            prefix = bytearray(self.prefix)
            struct.pack_into("<I", prefix, 40, len(graph))
            unpacked = prefix + graph
            if len(unpacked) > _LIMIT:
                raise OriginFormatError("Edited worksheet graph exceeds the embedded page limit")
            value = b"".join((_PROPERTY, opju.encode_lz4_property(unpacked), b"\0"))
            changes[targets[0].span] = opju.encode_varint(len(value)) + value
        return originpack.assemble(projected, changes)


def _unreadable(result, book, sheet, span):
    """Keep a sheet graph that cannot be decoded in the page list; opening it refuses."""
    try:
        result.append(SheetGraph(book, sheet.decode("utf-8"), b"", b"", span))
    except UnicodeDecodeError:
        raise OriginFormatError("Unreadable worksheet graph") from None


def sheet_graphs(raw, *, windows=None):
    """Resolve a sheet's named property. Ordinary sparklines have a different object descriptor."""
    if _PROPERTY not in raw:
        return []
    if windows is None:
        windows = opju._windows(raw)
    result = []
    budget = _LIMIT
    single = struct.pack("<I", 1)
    for i, (_, start, book) in enumerate(windows):
        stop = windows[i + 1][0] if i + 1 < len(windows) else len(raw)
        if raw.find(_PROPERTY, start, stop) < 0:
            continue
        for _, _, end, _ in opju.worksheet_headers(raw, start, stop, columns=False):
            if end >= stop:
                continue
            try:
                length, name = opju.varint(raw, end)
            except OriginFormatError:
                continue
            after = name + length
            if not 0 < length <= 255 or after + 3 >= stop or raw[after : after + 2] != b"\n\0":
                continue
            frame = after + 2
            try:
                length, body = opju.varint(raw, frame)
            except OriginFormatError:
                continue
            limit = body + length
            if limit >= stop or not raw.startswith(_PROPERTY, body, limit):
                continue
            try:
                size, packed = opju.varint(raw, body + len(_PROPERTY))
            except OriginFormatError:
                _unreadable(result, book, raw[name:after], (frame, limit))
                continue
            if (
                size < 5
                or packed + size + 2 != limit
                or raw[packed]
                or raw[limit - 1 : limit + 1] != b"\0\n"
            ):
                continue
            declared = struct.unpack_from("<I", raw, packed + 1)[0]
            if not 56 < declared <= budget:
                continue
            budget -= declared
            try:
                data = opju.lz4_block(
                    raw, packed + 5, limit - 1, declared, limit=declared, prefix=single
                )
            except OriginFormatError:
                _unreadable(result, book, raw[name:after], (frame, limit))
                continue
            # A single page at sheet level. Cell sparklines carry row/column coordinates
            # and can share the same property with several other cell objects.
            if data is None or struct.unpack_from("<3I", data, 12) != (0, 3, 17):
                continue
            if (
                struct.unpack_from("<4I", data, 28) != (3, 4, 1 << 22, len(data) - 56)
                or struct.unpack_from("<I", data, 44)[0] != 8
                or data[56] != 128
            ):
                continue
            try:
                sheet = raw[name:after].decode("utf-8")
            except UnicodeDecodeError:
                continue
            result.append(
                SheetGraph(book, sheet, bytes(data[:56]), bytes(data[56:]), (frame, limit))
            )
    return result
