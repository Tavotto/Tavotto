"""Origin lines split by a categorical worksheet column, in first-appearance order."""

from . import opju

# Physical ink bounds in nominal point diameters. The vertex centroid stays
# on the data row for triangles, including when the marker size changes.
_FILLED = {
    "s": (1.02, 1.02, 0),
    "o": (1.16, 1.16, 0),
    "^": (1.36, 1.17, 0.195),
    "v": (1.36, 1.17, -0.195),
    "D": (1.45, 1.45, 0),
}


def filled_markers():
    return [
        dict(shape=shape, width=w, height=h, offset_y=dy) for shape, (w, h, dy) in _FILLED.items()
    ]


def column_markers():
    markers = filled_markers() + [
        dict(shape="<", width=1.17, height=1.36, offset_x=-0.195, offset_y=0),
        dict(shape=">", width=1.17, height=1.36, offset_x=0.195, offset_y=0),
        dict(shape="h", width=1.11, height=1.28, offset_y=0),
        dict(shape="*", width=1.28, height=1.21, offset_y=0),
        dict(shape="p", width=1.28, height=1.21, offset_y=0),
        dict(shape="+", width=1.02, height=1.02, offset_y=0, stroke_width=0.08),
        dict(shape="x", width=1.16, height=1.16, offset_y=0, stroke_width=0.08),
    ]
    # The two error arms meet the interior of the selected symbol. The gap
    # scales with the symbol diameter, independently of the error pen width.
    stems = {
        "s": (-0.48, 0.48),
        "o": (-0.54, 0.54),
        "^": (-0.36, 0.72),
        "v": (-0.72, 0.36),
        "D": (-0.68, 0.68),
        "<": (-0.42, 0.42),
        ">": (-0.42, 0.42),
        "h": (-0.6, 0.6),
        "*": (-0.23, 0.62),
        "p": (-0.5, 0.62),
        "+": (-0.48, 0.48),
        "x": (0, 0),
    }
    return [{**symbol, "stem_bounds": list(stems[symbol["shape"]])} for symbol in markers]


def stroke_markers(shapes, pen=0.08):
    # Diagonal rays extend to the corners of the glyph; pen width scales with size.
    dimensions = {
        "+": (1.03, 1.03),
        "x": (1.215, 1.215),
        "asterisk": (1.215, 1.215),
        "_": (1.03, pen),
        "|": (pen, 1.03),
    }
    markers = []
    for shape in shapes:
        width, height = dimensions["asterisk" if shape == "*" else shape]
        markers.append(dict(shape=shape, width=width, height=height, offset_y=0, stroke_width=pen))
    return markers


def marker_profile(header):
    """Keep the stroke independent of a solid symbol's switch to a separate fill."""
    code = header[24]
    pen = opju.symbol_thickness(header)
    interior = {0: "open", 1: "open", 2: "dot", 5: "cross"}[code]
    # The stroke is centred on the boundary, inside the measured ink extent.
    return [
        dict(
            shape=shape,
            width=w - pen,
            height=h - pen,
            offset_y=dy,
            interior=interior,
            stroke_width=pen,
        )
        for shape, (w, h, dy) in _FILLED.items()
    ] + stroke_markers(("+", "x", "*"), pen)


def legend_style(border):
    # Centre-line widths, adjacent text gaps and baseline pitch were measured
    # on native 12, 16 and 24 pt pages of the same categorical legend.
    style = dict(handlelength=2.32, handletextpad=0.32, borderpad=0.135, labelspacing=0.27)
    if border == 128:
        style.update(frame_rounded=False, frame_linewidth=0.5, edgecolor="#000000", framealpha=1.0)
    return style
