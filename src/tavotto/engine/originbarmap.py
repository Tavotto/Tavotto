"""Decode the worksheet range and layer-relative size of an Origin stacked bar map."""

import math
import struct

from . import opju, originbarcolors

_MAP_SIZE = bytes.fromhex("9c111111 01000100")


def read(raw, record, end, stop, ids, records):
    binding = opju.plot_column_bindings(raw, end, stop, ids, 0x74, roles={130})
    refs, settings = binding.columns, binding.style
    if len(settings) < 65 or refs[130] not in records:
        raise opju.OriginFormatError("Incomplete bar map settings or first column")
    count = opju.uint16(settings, 61)
    flags = opju.uint16(settings, 63)
    if settings[60] != 6 or flags not in (2, 6) or not 2 <= count <= 64:
        raise opju.OriginFormatError("Unsupported bar map arrangement")
    first = records[refs[130]].labels
    if first is None or first.sheet_uid is None or first.column_index is None:
        raise opju.OriginFormatError("Unknown bar map worksheet")
    # Role 130 binds the first component. The map stores the range length
    # separately. Dataset IDs need not follow the worksheet's column order.
    by_position = {}
    for key, column in records.items():
        label = column.labels
        if label and (label.book, label.sheet, label.sheet_uid) == (
            first.book,
            first.sheet,
            first.sheet_uid,
        ):
            if label.column_index in by_position:
                raise opju.OriginFormatError("Ambiguous bar map worksheet order")
            by_position[label.column_index] = key
    keys = [by_position.get(first.column_index + i) for i in range(count)]
    if keys[0] != refs[130] or None in keys:
        raise opju.OriginFormatError("Incomplete bar map component range")
    frame, body, palette = originbarcolors.point_lists(binding.packet, 0x74)
    slot, entries = originbarcolors.color_list(palette, 40, "Unsupported bar map palette")
    size = body.find(_MAP_SIZE)
    if (
        size < 4
        or body.find(_MAP_SIZE, size + 1) >= 0
        or size + 72 > len(body)
        or struct.unpack_from("<I", body, size - 4)[0] != 72
        or opju.plot_settings_child(body, size, 0x74) is None
        or struct.unpack_from("<3I", body, size + 8) != (56, 6, 0)
        or any(body[size + 20 : size + 28])
        or body[size + 60 : size + 62] != b"\1\0"
        or record[194] != 0
        or record[196:198] != b"\0\x20"
    ):
        raise opju.OriginFormatError("Unsupported bar map size or colour settings")
    width, height = struct.unpack_from("<dd", body, size + 28)
    if not all(math.isfinite(v) and 0 < v <= 100 for v in (width, height)):
        raise opju.OriginFormatError("Invalid frame-relative bar map size")
    inks = [slot + 4 * ((record[195] + i) % entries) for i in range(count)]
    return (
        keys,
        dict(width_fraction=width / 100, height_fraction=height / 100, normalize=bool(flags & 4)),
        [(opju.color(body, offset), frame, offset) for offset in inks],
        dict(edgecolor=opju.color(body, size + 64), linewidth=opju.uint16(body, size + 62) / 500),
    )
