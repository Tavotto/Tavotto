"""Decode bounded, project-owned Origin worksheet operation records."""

import re
import struct
import xml.etree.ElementTree as ET

from . import opju

# Native XFOperation storage marker immediately followed by the counted XML.
_STORAGE = b"Originlab\\XFOperation.cpp\0\x0c\x80"


def worksheets(raw):
    """Yield validated OriginStorage trees for native worksheet operations."""
    budget = 1 << 20
    for match in re.finditer(re.escape(_STORAGE), raw):
        at = match.end()
        header = opju.sparse(raw, at, 16)
        if header[:12] != b"XFOperation\0":
            continue
        size = struct.unpack_from("<I", header, 12)[0]
        if not 0 < size <= budget:
            raise opju.OriginFormatError("Unresolved worksheet operation extent")
        budget -= size
        packet = opju.sparse(raw, at, size + 16)[16:]
        if (
            not packet.startswith(b"<OriginStorage ")
            or not packet.endswith(b"</OriginStorage>\0")
            or b"<!" in packet
        ):
            raise opju.OriginFormatError("Invalid worksheet operation")
        try:
            root = ET.fromstring(packet[:-1])
        except ET.ParseError as exc:
            raise opju.OriginFormatError("Invalid worksheet operation XML") from exc
        yield root
