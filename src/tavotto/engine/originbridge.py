"""Resolve cumulative column data, subtotal rows and worksheet panel references."""

import re
import struct

from . import opju, originaxisstyle, originbarcolors, originreference, origintext


def subtotal_rows(raw, layer_end, stop):
    """Layer SYSTEM group 420, property 422 is a list of one-based indices (0 = last)."""
    if raw[layer_end : layer_end + 3] != b"\0\n\0":
        raise opju.OriginFormatError("Missing bridge layer properties")
    size, p = opju.varint(raw, layer_end + 3)
    end = p + size
    prefix = b"\x01\x0bSYSTEM\x03\0" + bytes.fromhex("4a 01 8403 02")
    if end > stop or not raw.startswith(prefix, p, end):
        raise opju.OriginFormatError("Unresolved bridge layer properties")
    p += len(prefix)
    prop = bytes(2) + bytes.fromhex("a403 01 a603 03")
    if not raw.startswith(prop, p + 8, end):
        raise opju.OriginFormatError("Unresolved bridge subtotal property")
    size, p = opju.varint(raw, p + 8 + len(prop))
    value = raw[p : p + size]
    if p + size + 3 > end or raw[p + size : p + size + 3] != bytes(3):
        raise opju.OriginFormatError("Invalid bridge subtotal extent")
    if not re.fullmatch(rb"(?:[0-9]{1,9}(?: +[0-9]{1,9})*)?", value):
        raise opju.OriginFormatError("Unsupported bridge subtotal selection")
    return sorted({int(word) for word in value.split()})


def panel_column(raw, cartesian, dim, records):
    """Resolve the facet reference after the axis's counted reference-line collection."""
    if cartesian is None:
        raise opju.OriginFormatError("Missing bridge panel configuration")
    packet = cartesian.scale_record(dim)
    _, p = originreference.panel_records(packet)
    if packet[p:] == bytes(4):
        return None
    if packet[p : p + 4] != b"\0\0\0\1":
        raise opju.OriginFormatError("Unsupported bridge panel dimensions")
    size, p = opju.varint(packet, p + 4)
    try:
        name = bytes(packet[p : p + size]).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise opju.OriginFormatError("Invalid bridge panel column name") from exc
    p += size
    rec = records.get(name)
    if rec is None or rec.labels is None or packet[p : p + 4] != struct.pack("<I", 1):
        raise opju.OriginFormatError("Unresolved bridge panel worksheet")
    short = opju.worksheet_labels(raw, rec.labels)[0].encode()
    if packet[p + 4 :] != opju.encode_varint(len(short)) + short + b"\0":
        raise opju.OriginFormatError("Bridge panel column references disagree")
    return name


def fill(raw, plot_end, stop, ids, ycol):
    version = 0x74
    binding = opju.plot_column_bindings(raw, plot_end, stop, ids, version)
    if binding.columns != {16: ycol}:
        raise opju.OriginFormatError("Unresolved bridge colour source")
    frame, body, members = originbarcolors.point_lists(binding.packet, version)
    slot, _ = originbarcolors.color_list(members, 40, "Unresolved bridge colour list", minimum=3)
    return [opju.color(body, slot + 4 * i) for i in range(3)], frame, slot


def panel_header(raw, start, stop, cartesian, label_frame, *, prefixes):
    edge = cartesian.edges.get(("x", "far"))
    if not isinstance(edge, originaxisstyle.Edge):
        raise opju.OriginFormatError("Unresolved panel strip style")
    _, _, fill_ink = edge.panel_fill()
    _, first, end = label_frame
    row = opju.sparse(raw[first:end], 0, 366)
    family = origintext.native_family(row, 17)
    size = opju.uint16(row, 21)
    if (
        family is None
        or not 0 < size <= 256
        or row[37] & 15 != 15
        or not row[38] & 64
        or opju.uint16(row, 19)
    ):
        raise opju.OriginFormatError("Unresolved panel strip lettering")
    ink = "#000000" if row[362:366] == opju.AUTO_COLOR else opju.color(row, 362)
    style = dict(
        fontsize=size,
        fontfamily=family or origintext.INHERITED_FAMILY,
        color=ink,
        fill=opju.color(fill_ink, 0),
        **originaxisstyle.tick_face(row),
    )
    templates = []
    for h, _, end in prefixes(raw, start, stop, 85):
        if h[:3] == b"\0\0\6" and bytes(h[70:]).split(b"\0", 1)[0] == b"XTL":
            word, padding, _ = opju.indexed_text_frame(raw, end + 1, stop)
            if len(word) + len(padding) != struct.unpack_from("<I", h, 35)[0]:
                raise opju.OriginFormatError("Invalid panel header extent")
            try:
                templates.append(word.decode("utf-8"))
            except UnicodeDecodeError as exc:
                raise opju.OriginFormatError("Invalid panel header text") from exc
    if len(templates) != 1:
        raise opju.OriginFormatError("Unresolved panel header template")
    if templates[0] != "<panel1>":
        if any(c in templates[0] for c in "<>%$\\"):
            raise opju.OriginFormatError("Unsupported panel header expression")
        style["label"] = templates[0]
    return style
