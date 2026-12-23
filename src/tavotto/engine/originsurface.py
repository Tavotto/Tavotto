"""Bind a matrix-backed colour-mapped surface to the shared grid and camera."""

import math
import struct

from . import chartmodel, opju, originmatrix, originspatial
from .patchspec import make_patch


def read_page(
    raw,
    plot,
    layer_end,
    stop,
    layer,
    frame_rect,
    records,
    fields,
    layout,
    *,
    read_colorbar,
    bind_colorbar,
    prefixes,
):
    header, at, end = plot
    owner_id = opju.uint16(header, 4)
    if any(opju.uint16(header, x) for x in (23, 35, 77)):
        raise opju.OriginFormatError("Unsupported surface with additional datasets")
    if header[19] or header[28] & 0x60 != 0x40:
        raise opju.OriginFormatError("Unsupported overlay or grid on matrix surface")
    (rows, extent), _, record = originmatrix._matrix_source(raw, records, owner_id)
    if struct.unpack_from("<II", header, 7) != (0, record.used):
        raise opju.OriginFormatError("Unsupported partial matrix surface")
    axis = dict(id="axis", rect=frame_rect)
    patches = []
    for dim, off in (("x", 15), ("y", 58)):
        lo, hi, step = struct.unpack_from("<3d", layer, off)
        if (
            layer[off + 41]
            or not all(map(math.isfinite, (lo, hi, step)))
            or not lo < hi
            or step <= 0
        ):
            raise opju.OriginFormatError("Unsupported matrix surface axis")
        axis.update(
            {
                dim + "lim": [lo, hi],
                dim + "scale": "linear",
                "invert_" + dim: opju.axis_reversed(layer, off),
            }
        )
        patches.append(make_patch(f"axes_0.{dim}ticks", "major_mode", "step"))
        patches.append(make_patch(f"axes_0.{dim}ticks", "major_step", step))
    spans = [hi - lo for lo, hi in (axis["xlim"], axis["ylim"])]
    tick_styles = {}
    tick_marks = {}
    axis["depth_projection"] = originspatial.camera(
        raw,
        layer_end,
        at,
        prefixes=prefixes,
        fields=fields,
        native_view=True,
        xyz=True,
        surface_ranges=spans,
        tick_styles=tick_styles,
        tick_marks=tick_marks,
    )
    if tick_marks:
        axis["tick_marks"] = tick_marks
    for dim, style in tick_styles.items():
        for prop, value in style.items():
            patches.append(make_patch(f"axes_0.{dim}ticks", prop, value))
    scale, table = originmatrix.palette(opju.plot_settings(raw, end, stop))
    coordinates = {}
    colorbar = read_colorbar(scale, table, coordinates)
    scale["extent"] = extent
    series = dict(
        id="plot1",
        node="plot1",
        axes="axis",
        kind="image",
        x="-",
        y="-",
        grid="grid1",
        image_spec=scale,
        height_surface=dict(walls=[opju.optional_color(header, offset) for offset in (350, 354)]),
    )
    entries = [
        dict(object="axes:axis", node="axis_frame"),
        dict(object="series:plot1", node="plot1"),
    ]
    if colorbar:
        bind_colorbar(scale, coordinates, "plot1", fields, layout, patches)
        series["cbar_node"] = "scale"
        entries.append(dict(object="axes:axis", node="scale"))
        patches.append(
            make_patch("axes_1.colorbar", "tick_fontsize", coordinates["scale_fontsize"])
        )
        if not colorbar[1]:
            patches.append(make_patch("axes_1.colorbar", "visible", False))
        if fields is not None:
            fields["colorbar:plot1", "cmap"] = table.span, table, "palette"
    if layout is not None:
        layout["grid_sources"] = {"grid1": [(record, 0, range(record.used))]}
    if fields is not None:
        fields["series:plot1", "cmap"] = table.span, table, "palette"
    grid = (
        dict(encoding="float32le", values=[chartmodel.float_grid_row(row) for row in rows])
        if record.float32_matrix
        else dict(values=rows)
    )
    return axis, series, dict(columns={}, grids={"grid1": grid}), entries, patches
