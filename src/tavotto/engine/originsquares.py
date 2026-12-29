"""Read square scatter symbols and their independent worksheet label source."""

import math
import struct

from . import opju, originmatrix, origintext
from .chartmodel import device_font_em


def has_worksheet_labels(header):
    return header[23] == 1 and header[130:134] == bytes.fromhex("01080300")


def read(raw, begin, end, header, ids, unit, use_label, use_values, *, device_faces=True):
    result = opju.plot_column_bindings(raw, begin, end, ids, 0x74, probe_role=32)
    if not result or 32 not in result.columns:
        return None
    roles, settings = result.columns, result.style
    if len(settings) < 229:
        raise opju.OriginFormatError("Incomplete worksheet square settings")
    mapped_face = 18 in roles
    mapped_edge = 19 in roles
    if set(roles) - {18, 19, 32} or mapped_face and mapped_edge:
        raise opju.OriginFormatError("Unresolved square colour source")
    width = struct.unpack_from("<d", settings, 221)[0]
    if (
        not math.isfinite(width)
        or width < 0
        or header[24] != int(not mapped_face)
        or (mapped_edge and width)
    ):
        raise opju.OriginFormatError("Unresolved square dimensions")
    dx, dy = struct.unpack_from("<hh", header, 126)
    size = opju.uint16(header, 122)
    family = origintext.native_family(header, 118)
    placement = header[372]
    if (
        not 0 < size <= 512
        or family is None
        or opju.uint16(header, 120)
        or placement not in (16, 18)
    ):
        raise opju.OriginFormatError("Unresolved square label formatting")
    # The printer uses whole device units for its line box and baseline.
    # Windows Arial bold uses its ascent, descent and leading to position the caption.
    # Origin 2027 chooses the label face on a grid of two device units: 3, 4 and
    # 7 pt print at 26, 34 and 58 units, and the line box follows that face.
    # Panels imported before that grid was read rounded to single units.
    em = device_font_em(size, unit, 0.5) if device_faces else math.floor(size / unit + 0.5)
    ascent, descent, _ = origintext.windows_font_metrics(em)
    height = ascent + descent
    cell = max(1, height + 2 * (height - em) - 2)
    baseline = ascent - height // 2
    offset = [
        unit * (round(cell * dx / 100) + (placement == 18)),
        unit * (round(cell * dy / 100) - baseline),
    ]
    automatic = header[134:138] == opju.AUTO_COLOR
    spec = dict(
        width_x=width,
        unit_pt=unit,
        edgecolor=opju.color(header, 306) if width and not mapped_face else "none",
        # This open-square brush draws a four-unit device pen at both measured scales.
        edgewidth=4 * unit if width and not mapped_face else 0,
        fill="scale" if mapped_face else "none",
        label=dict(
            column=use_label(roles[32]),
            anchor="right" if placement == 18 else "center",
            offset_pt=offset,
            fontsize=size,
            fontfamily=family or origintext.INHERITED_FAMILY,
            fontweight="bold",
            color="contrast" if automatic else opju.color(header, 134),
        ),
    )
    table = None
    if mapped_face or mapped_edge:
        scale, table = originmatrix.palette(result.packet, cell_fills=True)
        scale["column"] = use_values(roles[18 if mapped_face else 19])
        spec["scale"] = scale
    if automatic and table is None:
        raise opju.OriginFormatError("Unresolved square label contrast source")
    return spec, table
