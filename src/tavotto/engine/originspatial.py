"""Decode the orthographic camera and worksheet bindings of an XYY graph layer."""

import math
import struct

from . import chartbars, chartmodel, opju, originbarcolors, origingroupstyle, originspatialtitles

CAMERA_LIMIT = 2 << 20
_DEPTH_RANGE = 25
_DEPTH_STEP = _DEPTH_RANGE + 16
_DEPTH_MINOR = _DEPTH_RANGE + 40


# Shown, Origin's default grey, half a point.
_PLANE_BORDER = bytes.fromhex("00001700000000 00fa00")


def _roll_origin(elev, azim):
    # The native camera switches its upright direction from world Z to world Y
    # near either pole. The directional cosine used by this switch is a float32.
    z = math.sin(math.radians(elev))
    if abs(struct.unpack("<f", struct.pack("<f", z))[0]) <= 0.99:
        return 0.0
    a = math.radians(azim)
    return math.degrees(math.atan2(math.cos(a), -z * math.sin(a)))


def _view(azimuth, inclination, roll):
    elev = math.remainder(inclination, 360)
    if abs(elev) > 90:
        elev = math.copysign(180, elev) - elev
        azimuth += 180
    azim = math.remainder(azimuth, 360)
    # Native roll turns clockwise from the selected upright direction.
    rotation = _roll_origin(elev, azim) - roll
    # Subtracting the native upright correction can take an exact inspector
    # endpoint one ulp outside its range and wrap it to the opposite endpoint.
    if abs(abs(rotation) - 180) <= math.ulp(180):
        rotation = math.copysign(180, rotation)
    return dict(elev=elev, azim=azim, roll=math.remainder(rotation, 360))


def write_depth_interval(obj, dim, step, count):
    """Each locator pair encodes one increment and an integer number of subdivisions."""
    if type(step) not in (int, float) or not math.isfinite(step) or step <= 0:
        raise opju.OriginFormatError("Invalid depth increment")
    if dim == "z":
        struct.pack_into("<d", obj, _DEPTH_STEP, step)
        obj[_DEPTH_MINOR] = count
    elif dim == "z2":
        originspatialtitles.write_secondary_depth(obj, step, count)
    else:
        raise opju.OriginFormatError("Unresolved depth scale")


def write_view(obj, edits):
    angles = struct.unpack_from("<3d", obj, 97)
    before = _view(*angles)
    view = {**before, **edits}
    if not all(
        type(value) in (int, float) and math.isfinite(value) and abs(value) <= limit
        for value, limit in ((view["elev"], 90), (view["azim"], 180), (view["roll"], 180))
    ):
        raise opju.OriginFormatError("Invalid orthographic camera angles")
    # Keep the user's roll when another control changes the native upright
    # direction. Preserve the other native doubles if they need no conversion.
    rewrite = set(edits)
    if abs(math.remainder(angles[1], 360)) > 90:
        rewrite.update(("elev", "azim"))
    origin = _roll_origin(view["elev"], view["azim"])
    if origin != _roll_origin(before["elev"], before["azim"]):
        rewrite.add("roll")
    native = dict(azim=view["azim"], elev=view["elev"], roll=origin - view["roll"])
    # Origin stores a full positive turn. Its renderer narrows the angle to
    # float32, so equivalent negative turns can produce different edge pixels.
    # Keep the signed endpoints distinct in Tavotto's closed inspector range.
    if abs(view["roll"]) < 180:
        native["roll"] %= 360
    for prop, at in (("azim", 97), ("elev", 105), ("roll", 113)):
        if prop in rewrite:
            struct.pack_into("<d", obj, at, native[prop])


def camera(
    raw,
    start,
    stop,
    *,
    fields,
    prefixes,
    native_view,
    native_spatial_ticks=True,
    native_floor_axes=True,
    native_floor_frames=True,
    titles=None,
    ordinate=None,
    grid=None,
    plot_index=False,
    xyz=False,
    worksheet_xyz=False,
    matrix_columns=False,
    surface_ranges=None,
    tick_styles=None,
    edge_labels=None,
    tick_marks=None,
    secondary_z=None,
    undrawn=None,
):
    matches = [
        end
        for h, _, end in prefixes(raw, start, stop, 85)
        if h[:3] == b"\0\0\x23" and bytes(h[70:]).split(b"\0", 1)[0] == b"__O3DGL"
    ]
    if len(matches) != 1 or raw[matches[0] : matches[0] + 2] != b"\0\x80":
        raise opju.OriginFormatError("Unresolved Origin 3D camera object")
    length, pos = opju.varint(raw, matches[0] + 2)
    start_object = pos + length
    b = opju.lz4_object(raw, start_object, stop, limit=CAMERA_LIMIT)
    _, prefix = opju.varint(raw, start_object + 1)
    compressed, prefix = opju.varint(raw, prefix)
    span = (start_object, prefix + compressed)
    version = b[17] if len(b) > 17 else None
    plane_offset = 567 if version == 11 else 596
    lengths_offset = 439 if version == 11 else 444
    allowed_modes = (0, 1, 2, 3) if surface_ranges else (0, 1) if xyz else (4, 5, 6, 7)
    if (
        len(b) < plane_offset + 4
        or b[:9] != bytes.fromhex("521111110100210000")
        or version not in (11, 12)
        or b[13:17] != bytes.fromhex("53111111")
        or b[18:25] != bytes.fromhex("000100c8000000")
        or b[83] not in allowed_modes
        or b[84] not in (0, 1)
    ):
        raise opju.OriginFormatError("Unsupported Origin 3D projection or plane settings")
    size = struct.unpack_from("<I", b, 9)[0]
    end = 13 + size
    table_size = struct.unpack_from("<I", b, plane_offset)[0]
    table_start = plane_offset + 4
    if end != table_start + table_size or end > len(b):
        raise opju.OriginFormatError("Unresolved Origin 3D plane table")
    # An empty section has only its length. The next child belongs to the scene.
    count = 0
    if table_size:
        if table_size < 16 or b[table_start : table_start + 8] != bytes.fromhex("a811111100000100"):
            raise opju.OriginFormatError("Unsupported Origin 3D plane table")
        count = struct.unpack_from("<I", b, table_start + 8)[0]
        if not 0 < count <= 1000 or 16 + count * 43 != table_size:
            raise opju.OriginFormatError("Unresolved Origin 3D plane table")
    if xyz and (
        count
        or b[84]
        or b[end + 4 : end + 12] != bytes.fromhex("5411111100000100")
        or b[end + 12 : end + 20] != bytes.fromhex("0100000050000000")
        or end + 24 > len(b)
        or struct.unpack_from("<I", b, end + 20)[0]
        not in ((0x1000, 0x1001) if secondary_z is not None or surface_ranges else (0x1000,))
    ):
        raise opju.OriginFormatError("Unsupported XYZ reference planes, shear or lighting")
    planes = []
    for offset in range(table_start + 13, table_start + 13 + count * 43, 43):
        position = struct.unpack_from("<d", b, offset + 12)[0]
        mode = b[offset : offset + 12]
        if mode == bytes.fromhex("180000000000030065000000"):
            planes.append({"value": position, "color": opju.color(b, offset + 20)})
        elif mode == bytes.fromhex("180000000000010000000000") and b[
            offset + 20 : offset + 43
        ] == bytes.fromhex("fcffffff00000000010000000001000000000000000000"):
            # Origin's unfilled XY grid is stationed at a percentage of the Z
            # span. Keep this binding when the worksheet depth range changes.
            planes.append(dict(fraction=position / 100, color="none"))
        else:
            raise opju.OriginFormatError("Unsupported Origin 3D plane")
    low, high, step = struct.unpack_from("<3d", b, _DEPTH_RANGE)
    azimuth, inclination, roll = struct.unpack_from("<3d", b, 97)
    lz = struct.unpack_from("<d", b, 145)[0]
    lx, ly = struct.unpack_from("<2d", b, lengths_offset)
    u, v, width, height = struct.unpack_from("<4d", b, 169)
    # Turning off shearing retains both stored slider values in the project.
    sx, sy = struct.unpack_from("<2d", b, 201) if b[84] else (0.0, 0.0)
    if (
        not all(map(math.isfinite, (azimuth, inclination, roll, sx, sy, lx, ly, lz)))
        or min(lx, ly, lz) <= 0
    ):
        raise opju.OriginFormatError("Invalid Origin 3D camera")
    if surface_ranges:
        # Equal lengths per coordinate unit. Each stored basis length belongs
        # to the longest horizontal axis; the shorter axis takes its fraction.
        xspan, yspan = surface_ranges
        lx *= xspan / max(xspan, yspan)
        ly *= yspan / max(xspan, yspan)
    view = {}
    if xyz and struct.unpack_from("<I", b, end + 20)[0] == 0x1001:
        # Native directional light is stored in eye coordinates, before the
        # camera's model-view rotation. Its contribution changes on orbit.
        if (
            end + 104 > len(b)
            or b[end + 24 : end + 28] != bytes.fromhex("00000001")
            or b[end + 32 : end + 40] != bytes(8)
        ):
            raise opju.OriginFormatError("Unresolved XYZ directional light material")
        ink = opju.color(b, end + 28)
        az, el = map(math.radians, struct.unpack_from("<2f", b, end + 52))
        intensity = struct.unpack_from("<f", b, end + 40)[0]
        if not all(map(math.isfinite, (az, el, intensity))) or not 0 <= intensity <= 1:
            raise opju.OriginFormatError("Invalid XYZ light")
        view["light"] = dict(
            direction=[math.cos(az) * math.cos(el), math.sin(az) * math.cos(el), math.sin(el)],
            rgb=[int(ink[i : i + 2], 16) / 255 * intensity for i in (1, 3, 5)],
        )
    if b[83] & 2:
        # Native X, Y and Z clipping ranges are fractions of the respective
        # axis span. They can extend on either side of the displayed axis.
        volume = [
            list(struct.unpack_from("<2d", b, at))
            for at in (lengths_offset + 16, lengths_offset + 32, 153)
        ]
        if not all(math.isfinite(lo) and math.isfinite(hi) and lo < hi for lo, hi in volume):
            raise opju.OriginFormatError("Invalid Origin 3D data clipping volume")
        view["clip_volume"] = volume
        view["clip_margin"] = 1e-5  # Native plane equations expand each face in scene units.
    if b[83] & 1:
        angle = struct.unpack_from("<d", b, 89)[0]
        if not math.isfinite(angle):
            raise opju.OriginFormatError("Invalid Origin perspective angle")
        # Viewer uses a finite eye distance even at zero degrees. Its limits and
        # rounded camera radius are measurable in the native projection matrix.
        distance = 50.0
        if angle > 0:
            tangent = math.tan(math.radians(min(angle, 30)))
            if tangent > 0.866 / 50.5:
                distance = max(1.0, 0.866 / tangent - 0.5)
        view["perspective"] = dict(distance=distance, clip=[0.1, 100.0])
        if "clip_volume" in view:
            # Origin specifies sphere diameters on a plane half a scene unit
            # towards the eye. Convert the nominal point size to the centre plane.
            view["marker_scale"] = 1 - 0.5 / distance
    depth = -lz if opju.axis_reversed(b, _DEPTH_RANGE) else lz
    if native_view:
        basis = [[lx, 0, 0], [0, ly, 0], [depth * sx / 100, depth * sy / 100, depth]]
        view["view"] = _view(azimuth, inclination, roll)
        if fields is not None:
            for prop in view["view"]:
                fields["axes:axis", prop] = span, 0, "camera_angle"
    else:
        # Earlier chart models stored the already projected basis in the document.
        # Native eye coordinates use extrinsic Z-X-Z rotations about the box centre.
        a, t, g = map(math.radians, (90 - azimuth, 90 - inclination, 180 - roll))
        ca, ct, cg = map(math.cos, (a, t, g))
        sa, st, sg = map(math.sin, (a, t, g))
        i = (cg * ca - sg * ct * sa, sg * ca + cg * ct * sa, st * sa)
        j = (-cg * sa - sg * ct * ca, -sg * sa + cg * ct * ca, st * ca)
        k = (sg * st, -cg * st, ct)
        basis = [
            [x * lx for x in i],
            [y * ly for y in j],
            [depth * (z + sx * x / 100 + sy * y / 100) for x, y, z in zip(i, j, k, strict=True)],
        ]
    directional = {}
    if surface_ranges is not None:
        # A record that cannot be read must refuse the page: the axes would vanish.
        _, frames = originspatialtitles.records(b, inherited_edges=("XB", "XT", "YL", "ZF", "ZB"))
        settings = {}
        _, tick_size, corners, ticks, _ = originspatialtitles.axis_settings(
            b, frames, surface=settings, worksheet_xyz=True, tick_styles=directional
        )
        if (
            ticks
            and settings.get("format") == "degrees_minutes"
            and settings.get("hidden_z")
            and not settings.get("independent_edges")
            and corners == dict.fromkeys("xyz", 0x4000D8)
        ):
            ticks["labels"] = "degrees_minutes"
            view.update(base_xy_axes=True, spatial_ticks=ticks)
    if titles is not None or ordinate is not None or grid is not None:
        scale, grid_record, floor, plane_axes, minor_ticks = {}, {}, {}, {}, {}
        waterfall = {}
        fixed = plot_index and native_spatial_ticks and native_floor_axes and not b[123] & 1
        themes, frames = originspatialtitles.records(
            b,
            inherited_edges=("XB", "XT", "YL", "ZF", "ZB")
            if fixed
            else ("XB", "YL", "ZF", "ZB")
            if secondary_z is not None
            else ("XB", "YL", "ZF")
            if plot_index or xyz
            else (),
        )
        flags, tick_size, corners, spatial_ticks, plane_titles = originspatialtitles.axis_settings(
            b,
            frames,
            ordinate=scale,
            grid=grid_record if grid is not None else None,
            secondary_z=secondary_z,
            worksheet_xyz=worksheet_xyz,
            plane_axes=plane_axes
            if (plot_index or matrix_columns) and b[123] & 1 and native_spatial_ticks
            else None,
            floor=floor if fixed else None,
            waterfall=waterfall
            if (native_spatial_ticks or grid is not None) and not (plot_index or xyz)
            else None,
            minor_ticks=minor_ticks if native_spatial_ticks else None,
            tick_styles=directional,
            edge_labels=edge_labels,
        )
        if scale and ordinate is not None:
            ordinate.update(scale, tick_size=tick_size)
            if spatial_ticks:
                ordinate["tick_length"] = spatial_ticks["length"]
        if grid_record and not (plot_index or xyz):
            # Each plane owns an enable bit and a separate suppress-grid bit.
            # Sections from the plane table keep their own depth and draw order.
            faces = [
                name
                for name, offset in (
                    ("floor", lengths_offset - 22),
                    ("side", lengths_offset - 46),
                    ("opposite", lengths_offset + 90),
                )
                if b[offset] & 9 == 1
            ]
            depth = bool(faces) and grid_record.get("depth", True)
            if planes:
                faces.append("sections")
            if not faces or b[123] & 9 == 1:
                grid_record.clear()
            else:
                # Viewer grids use a world-space pattern. The perspective pen
                # is specified half a unit in front of the centre plane, just
                # like the marker diameter. Keep the calibration out of the renderer.
                ratio = 1 - 0.5 / distance if "perspective" in view else 1.0
                patterns = {"--": (4.8, 5.27), ":": (1.1, 4.9), "-.": (5.7, 2.9, 1.22, 2.9)}
                placement = dict(
                    faces=faces,
                    depth=depth,
                    dash_stroke=dict(
                        capstyle="butt",
                        patterns={
                            k: [v * ratio for v in pattern] for k, pattern in patterns.items()
                        },
                    ),
                )
                if depth and grid_record.get("depth_unreadable"):
                    opju.note_unread("axis_format")
                if depth and "depth_color" in grid_record:
                    placement["depth_color"] = grid_record["depth_color"]
                grid_record["pen"]["projection"] = placement
        if grid is not None and grid_record:
            if "z_visibility" in grid_record:
                grid["z_major"] = grid_record["pen"]
            else:
                grid.update(grid_record["pen"])
            if fields is not None:
                for prop in ("color", "linewidth", "linestyle"):
                    fields["axes:axis", "grid_" + prop] = span, prop, "spatial_grid"
                fields["axes:axis", "grid_visible"] = span, "visible", "spatial_grid"
        axis_edges = xyy_edges = None
        if themes and b[123] & 1 and corners == {"x": 0x4000D8, "y": 0x10080, "z": 0x4000D8}:
            if xyz:
                axis_edges = [["front", "back"], ["back", "front"], ["back", "front"]]
            elif plot_index:
                # XYY uses Y as the ordinate and Z as worksheet depth. Its
                # three scale edges follow the same silhouette as their titles.
                xyy_edges = [["back", "front"], ["back", "front"], ["front", "back"]]
                if (
                    spatial_ticks
                    and plane_axes.keys() == set("xyz")
                    and all(
                        s["line"] and s["labels"] and s["format"] == 0 for s in plane_axes.values()
                    )
                ):
                    axis_edges = xyy_edges
                    if minor_ticks and all(s["inherited_ticks"] for s in plane_axes.values()):
                        spatial_ticks["labels"] = "auto_numeric"
            if axis_edges:
                view["axis_edges"] = axis_edges
        if (
            plot_index
            and themes
            and spatial_ticks
            and plane_axes.keys() == set("xyz")
            and all(corners[d] == 0x4000D8 for d in "xyz")
            and [plane_axes[d]["labels"] for d in "xyz"] == [True, True, False]
            and plane_axes["x"]["format"] == 8
            and plane_axes["y"]["format"] == 0
        ):
            # Each native backplane has its own enabled bit, brush and opacity.
            # Its camera-facing side is selected again whenever the user orbits.
            plane_frames = (("xy", 121), ("yz", lengths_offset - 48), ("xz", lengths_offset - 24))
            faces = {}
            for name, at in plane_frames:
                if b[at + 2] & 1:
                    color = opju.optional_color(b, at + 16)
                    faces[name] = color if color == "none" else color + f"{b[at]:02X}"
            if faces.keys() == {"xy", "xz"}:
                axis_edges = [["back", "front"], ["front", "back"], ["front", "back"]]
                view.update(axis_edges=axis_edges, back_planes=faces, depth_labels=False)
                spatial_ticks["labels"] = "worksheet"
                if grid is not None:
                    grid["directional"] = {d + "_major": plane_axes[d]["grid"] for d in "xyz"}
        if (
            worksheet_xyz
            and themes
            and b[123] & 1
            and corners["x"] == corners["y"] == 0x4000D8
            and corners["z"] in (0x4000D8, 0x10080)
        ):
            depth_edge = ["front", "back"] if corners["z"] == 0x10080 else ["back", "front"]
            axis_edges = [["front", "back"], ["front", "back"], depth_edge]
            view.update(axis_edges=axis_edges, floor_plane="xy")
            if (
                matrix_columns
                and plane_axes.keys() == set("xyz")
                and not any(plane_axes[d]["grid"]["visible"] for d in "xy")
            ):
                # On this layout the backplanes own the Z grid independently. A plane
                # can be disabled or project its grid on the opposite side of the page.
                view["z_grid_faces"] = [
                    plane
                    for plane, at in (("yz", lengths_offset - 48), ("xz", lengths_offset - 24))
                    if b[at + 2] & 9 == 1
                ]
                if grid is not None and view["z_grid_faces"]:
                    grid["z_major"] = plane_axes["z"]["grid"]
        if secondary_z is not None:
            if (
                not secondary_z
                or not themes
                or not b[123] & 1
                or corners != {"x": 0x4000D8, "y": 0x4000D8, "z": 0x10080}
            ):
                raise opju.OriginFormatError("Unresolved double-Z axis placement")
            axis_edges = [["front", "back"], ["front", "back"], ["back", "front"]]
            view.update(axis_edges=axis_edges, floor_plane="xy")
        if themes and floor and spatial_ticks:
            view["floor_axes"] = floor
            if native_floor_frames:
                # The plane's own enable bit, not its brush, draws its border.
                floor["frame"] = bool(b[lengths_offset - 22] & 1)
        if (axis_edges or "floor_axes" in view) and native_spatial_ticks and spatial_ticks:
            # XY subdivisions follow their worksheet locators. The depth
            # count in the camera prefix belongs to the primary scale.
            if (
                minor_ticks
                and (minor_ticks["inward"] or minor_ticks["outward"])
                and ("floor_axes" in view or xyz or spatial_ticks["labels"] == "auto_numeric")
            ):
                spatial_ticks["minor"] = {**minor_ticks, "depth_count": b[_DEPTH_MINOR]}
            view["spatial_ticks"] = spatial_ticks
        if ordinate:
            ordinate["span"] = span
        for edge, theme in themes.items() if titles is not None else ():
            dim = edge[0].lower()
            if "floor_axes" in view:
                if edge not in ("XB", "XT", "ZF", "ZB"):
                    continue
            elif edge not in ("XB", "YL", "ZF") and not (
                edge == "YR" and ordinate or edge == "ZB" and secondary_z
            ):
                continue
            far = bool(b[123] & 1 and corners[dim] & 8 and not corners[dim] & 65536)
            sides = {"x": [0, 0], "y": [int(far), int(far)], "z": [1, 0]}[dim]
            # In the automatic XYY frame the primary edges follow the near
            # depth face and the rear ordinate face as the user orbits.
            if edges := axis_edges or xyy_edges:
                sides = edges["xyz".index(dim)]
            if "floor_axes" in view:
                sides = [int(edge == "ZB"), 0] if dim == "z" else [0, int(edge == "XT")]
            if edge == "ZB" and secondary_z:
                sides = ["front", "back"]
            if ordinate and dim == "y":
                sides = [int(edge == "YR"), 0]
            titles[edge] = (
                theme.values,
                span,
                sides,
                tick_size,
                flags,
                bool(
                    (axis_edges or "floor_axes" in view) and native_spatial_ticks and plane_titles
                ),
            )
        # The waterfall's screen-facing rulers orbit independently of the
        # explicitly anchored title objects. Keep their original title frames.
        if (
            themes
            and native_spatial_ticks
            and not scale
            and spatial_ticks
            and not spatial_ticks["marks_in_plane"]
            and not spatial_ticks["labels_in_plane"]
            and minor_ticks
            and waterfall.keys() == set("xyz")
            and all(
                pair and pair[0] in ("line", "both") and pair[1] in ("none", "line")
                for pair in waterfall.values()
            )
            and any(pair[0] == "both" for pair in waterfall.values())
            and corners["x"] == corners["z"]
            and corners["x"] & ~0x400000 in (0x90, 0xD8)
            and corners["y"] in (0x10080, corners["x"])
        ):
            y_far = bool(b[123] & 1 and corners["y"] & 8 and not corners["y"] & 65536)
            # A depth-pinned ordinate stays on the first worksheet plane
            # even when the camera moves below the XZ plane.
            y_edge = ["front", "back"] if y_far else ["back", "front"]
            if corners["y"] == 0x10080:
                y_edge[1] = 0
            view["axis_edges"] = [
                ["back", "front"],
                y_edge,
                ["front", "back"],
            ]
            # Arms enabled only on one dimension still use the ordinary tick
            # controls. Each dimension supplies its own length and direction.
            live = [directional[d][0] for d in "xyz" if waterfall[d][0] == "both"]
            for level, prop in ((spatial_ticks, "length"), (minor_ticks, "minor_length")):
                if not (level["inward"] or level["outward"]) and any(
                    slot.arms(prop) for slot in live
                ):
                    level["outward"] = True
            spatial_ticks.update(
                labels="auto_numeric",
                edges=[waterfall[d] for d in "xyz"],
                minor={**minor_ticks, "depth_count": b[_DEPTH_MINOR]},
            )
            view["spatial_ticks"] = spatial_ticks
    source = "index"
    if not xyz:
        source, _ = opju.depth_settings(
            raw, start, stop, user_parameter=True, plot_index=plot_index
        )
    if any("value" in plane for plane in planes):
        # The plane border pen is shared by the user's sections and the walls.
        # Only the shown, default pen and an unfilled side wall are verified;
        # otherwise the borders are left out and the page says so.
        wall = lengths_offset - 48
        walled = b[wall + 2] & 1
        if b[lengths_offset + 74 : lengths_offset + 84] != _PLANE_BORDER or (
            walled and opju.optional_color(b, wall + 16) != "none"
        ):
            if undrawn is not None:
                undrawn.append("wall_border")
        elif walled:
            view["side_wall"] = True
    projection = dict(
        limits=[low, high],
        step=step,
        **(
            {
                "secondary_z": dict(
                    limits=secondary_z["limits"], step=secondary_z["step"], sides=["front", "back"]
                )
            }
            if secondary_z
            else {}
        ),
        **({"source": source} if source != "index" else {}),
        camera=dict(
            basis=basis,
            **view,
            anchor=[u, v],
            extent=[math.sqrt(3) * width, math.sqrt(3) * height],
            planes=planes,
            floor=opju.optional_color(
                b, 137 if view.get("floor_plane") == "xy" else lengths_offset - 8
            ),
        ),
    )
    if (
        secondary_z
        and "minor" in view.get("spatial_ticks", {})
        and secondary_z["minor"] != b[_DEPTH_MINOR]
    ):
        projection["secondary_z"]["minor_count"] = secondary_z["minor"]
    if tick_styles is not None:
        for dim in chartmodel.spatial_tick_dimensions(view):
            slot, props = directional.get(dim, (None, {}))
            allowed = chartmodel.spatial_tick_properties(projection, dim)
            if tick_marks is not None and slot:
                ticks = view["spatial_ticks"]
                for level, prop in (("major", "length"), ("minor", "minor_length")):
                    if prop not in allowed:
                        continue
                    parent = ticks.get("minor", ticks) if level == "minor" else ticks
                    direction = slot.direction(prop)
                    if (direction in ("in", "inout"), direction in ("out", "inout")) != (
                        parent["inward"],
                        parent["outward"],
                    ):
                        tick_marks[dim + "_" + level] = dict(
                            near=bool(direction), far=False, direction=direction or "out"
                        )
            props = {k: v for k, v in props.items() if k in allowed}
            # 标签那一侧自己记的样式盖过整根轴的；写轴记录改不动它，所以不绑定。
            own = {
                k: v for k, v in (edge_labels or {}).get((dim, "near"), {}).items() if k in allowed
            }
            props = {k: v for k, v in props.items() if k not in own}
            # An inherited mark is editable but has no override until detached.
            tick_styles[dim] = {
                "fontsize": tick_size,
                **{p: v for p, v in props.items() if v is not None},
                **own,
            }
            if fields is not None:
                for prop in props:
                    fields[f"axes_0.{dim}ticks", prop] = span, slot, "spatial_tick"
        for dim, secondary in (("z", False), ("z2", True)):
            if defaults := chartmodel.depth_tick_defaults(projection, secondary=secondary):
                tick_styles.setdefault(dim, {}).update(defaults)
                if fields is not None:
                    for prop in defaults:
                        fields[f"axes_0.{dim}ticks", prop] = span, dim, "depth_interval"
    return projection


def _column_material():
    return dict(face_inset=1e-4, face_shading=[[163 / 255, 163 / 255], [1, 1], [0.4, 193 / 255]])


def _column_volume(y, record, **footprint):
    shape = record[434]
    if shape >= len(chartmodel.VOLUME_SHAPES):
        raise opju.OriginFormatError("Unknown spatial column shape")
    if shape and "shape_source" not in footprint:
        footprint["shape"] = chartmodel.VOLUME_SHAPES[shape]
    return dict(
        y_column=y,
        **_column_material(),
        **footprint,
    )


def _width_binding(x, y, axis, count):
    camera = axis["depth_projection"]["camera"]
    lengths = tuple(math.hypot(*v) for v in camera["basis"])
    return (x, y, tuple(axis["xlim"]), tuple(axis["ylim"]), lengths, count)


def add_intervals(curves, locations, ids, records, data, axis, use, add, remember, *, pens=True):
    """Two grouped XYZ plots share the footprint and brush of each vertical interval."""
    if len(curves) != 2 or [r[6] & 48 for r, *_ in curves] != [32, 16]:
        raise opju.OriginFormatError("Unresolved spatial interval pair")
    (head, y, low, first, last), (tail, other_y, high, start, stop) = curves
    x = ids.get(opju.uint16(head, 77))
    if (
        x not in records
        or opju.uint16(tail, 77) != opju.uint16(head, 77)
        or head[76] != 207
        or tail[76] != 207
        or (y, first, last) != (other_y, start, stop)
        or first
        or last not in (0, min(records[k].used for k in (x, y, low, high)))
        or head[286]
        or head[425]
    ):
        raise opju.OriginFormatError("Unresolved spatial interval coordinates or brush")
    x, y, low, high = (use(key, first, last) for key in (x, y, low, high))
    if not chartbars.regular_xy_positions(data[x], data[y]):
        raise opju.OriginFormatError("Unresolved native spacing for scattered XYZ intervals")
    fraction = opju.uint16(head, opju.COLUMN_HALF_WIDTH) / opju.SPATIAL_BAR_SPAN_STEPS
    if not 0 < fraction <= 1:
        raise opju.OriginFormatError("Unsupported spatial interval width")
    # Both faces of an interval take the pen in the first plot's header.
    style = dict(
        facecolor=opju.color(head, 194),
        edgecolor=opju.optional_color(head, 210),
        linewidth=opju.uint16(head, 208) / 500,
    )
    if not pens:
        style = dict(facecolor=style["facecolor"], edgecolor="none")
    add(
        "plot2",
        "bar",
        x,
        high,
        style,
        baseline_column=low,
        bar_volume=_column_volume(y, head, width_fraction=fraction),
    )
    remember("series:plot2", "facecolor", locations[0], 194, "color")
    remember("series:plot2", "bar_shape", locations[0], 434, "bar_shape")
    remember(
        "series:plot2",
        "bar_width",
        locations[0],
        _width_binding(x, y, axis, 1),
        "volume_width",
    )


def add_gradient_xyz(raw, curves, locations, ids, records, data, axis, use, add, remember, *, stop):
    """A single worksheet triplet shares one physical height-to-colour scale."""
    if len(curves) != 1:
        raise opju.OriginFormatError("Unresolved independent XYZ columns")
    ((r, y, z, first, last),) = curves
    (span,) = locations
    x = ids.get(opju.uint16(r, 77))
    if (
        x not in records
        or first
        or last not in (0, min(records[k].used for k in (x, y, z)))
        or r[6] & 48
        or r[200] != 1
        or r[286]
        or r[425]
        or axis["xscale"] != "linear"
        or axis["yscale"] != "linear"
    ):
        raise opju.OriginFormatError("Unsupported XYZ gradient column coordinates or brush")
    colors, palette, first_stop = originbarcolors.gradient(raw, span[1], stop, r)
    x, y, z = (use(key, first, last) for key in (x, y, z))
    fraction = opju.uint16(r, opju.COLUMN_HALF_WIDTH) / opju.SPATIAL_BAR_SPAN_STEPS
    if not 0 < fraction <= 1 or not chartbars.regular_xy_positions(
        chartmodel.point_positions(data[x]), chartmodel.point_positions(data[y])
    ):
        raise opju.OriginFormatError("Unresolved XYZ column footprint")
    style = dict(facecolor=colors[0], edgecolor=opju.color(r, 210), linewidth=0.5)
    add(
        "plot1",
        "bar",
        x,
        z,
        style,
        bar_volume=_column_volume(y, r, width_fraction=fraction, height_colors=colors),
    )
    remember("series:plot1", "bar_shape", span, 434, "bar_shape")
    remember("series:plot1", "facecolor", palette, first_stop, "gradient_start")
    remember("series:plot1", "edgecolor", span, 210, "color")
    remember("series:plot1", "bar_width", span, _width_binding(x, y, axis, 1), "volume_width")


def add_grouped_xyz(
    raw,
    curves,
    locations,
    ids,
    records,
    data,
    axis,
    use,
    add,
    remember,
    *,
    stack_by,
    owners,
):
    """Read series sharing a native footprint, their Z scales and stack membership."""
    if len(curves) < 2 or not origingroupstyle.sequential_group(curves):
        raise opju.OriginFormatError("Unresolved grouped XYZ columns")
    if not stack_by and "secondary_z" not in axis["depth_projection"]:
        raise opju.OriginFormatError("Missing secondary Z scale")
    fills, _ = origingroupstyle._group_slots_with_mode(raw, curves, ((1,),), group_flags=5)
    first = curves[0][0]
    fraction = opju.uint16(first, opju.COLUMN_HALF_WIDTH) / opju.SPATIAL_BAR_SPAN_STEPS
    if not 0 < fraction <= 1 or first[286]:
        raise opju.OriginFormatError("Unresolved grouped XYZ footprint")
    ordinates = []
    for idx, ((r, y, z, start, last), span) in enumerate(zip(curves, locations, strict=True)):
        x = ids.get(opju.uint16(r, 77))
        if (
            r[76] != 242
            or x not in records
            or y != curves[0][1]
            or opju.uint16(r, 77) != opju.uint16(first, 77)
            or start
            or last not in (0, min(records[k].used for k in (x, y, z)))
            or r[200]
        ):
            raise opju.OriginFormatError("Unsupported grouped XYZ coordinates or brush")
        x, y, z = (use(k, start, last) for k in (x, y, z))
        if not chartbars.regular_xy_positions(
            chartmodel.point_positions(data[x]), chartmodel.point_positions(data[y])
        ):
            raise opju.OriginFormatError("Unresolved native grouped XYZ spacing")
        fill, slot = fills[idx + 1, "facecolor"]
        sid = f"plot{idx + 1}"
        footprint = (
            {"width_source": "plot1", "shape_source": "plot1"}
            if idx
            else {"width_fraction": fraction}
        )
        spec = _column_volume(y, first, **footprint)
        if stack_by:
            spec["stack_by"] = stack_by
        elif owners[idx] == "secondary":
            spec["depth_axis"] = "secondary"
        style = dict(facecolor=fill)
        links = {}
        if idx:
            links["style_sources"] = {"edgecolor": "plot1", "linewidth": "plot1"}
        else:
            # The native wireframe uses the group leader's ink and a half-point
            # stroke. Changing either plot-header line thickness does not size it.
            style.update(edgecolor=opju.color(first, 210), linewidth=0.5)
        add(sid, "bar", x, z, style, bar_volume=spec, **links)
        remember("series:" + sid, "bar_shape", locations[0], 434, "shared_bar_shape")
        remember("series:" + sid, "edgecolor", locations[0], 210, "shared_color")
        remember("series:" + sid, "facecolor", span, (194, slot), "group_color")
        ordinates.append(z)
    # Header edits can regroup the columns at the same time as a width edit.
    count = tuple(ordinates) if stack_by == "comment" else 1 if stack_by else len(curves)
    for index in range(1, len(curves) + 1):
        remember(
            f"series:plot{index}",
            "bar_width",
            locations[0],
            _width_binding(x, y, axis, count),
            "shared_volume_width",
        )


def add_plane_bars(
    raw, curves, locations, records, use, add, remember, *, indexed_rows, axis, rims, key_edges
):
    """Read the grouped XYY bar brushes, physical outline and per-plot projection."""
    head = curves[0][0]
    if not origingroupstyle.sequential_group(curves):
        raise opju.OriginFormatError("Unsupported spatial column group")
    width = opju.uint16(head, opju.COLUMN_HALF_WIDTH) / opju.SPATIAL_BAR_SPAN_STEPS
    if width > 1:
        raise opju.OriginFormatError("Unsupported spatial column thickness")
    fills, group_mode = origingroupstyle._group_slots_with_mode(
        raw, curves, ((1,),), group_flags=(3, 5)
    )
    # An ordinary XYY group numbers its depths from one. Enabling a
    # projection changes the group's index origin to zero on every member.
    first_depth = int(all(not record[425] & 24 for record, *_ in curves))
    independent_depth = bool(head[312] & 16)
    depth_width = opju.uint16(head, opju.COLUMN_HALF_WIDTH + 2) / opju.SPATIAL_BAR_SPAN_STEPS
    solid = not independent_depth or depth_width > 0 or head[434] != 0
    if solid and not first_depth:
        raise opju.OriginFormatError("Unresolved solid columns projected onto a second axis plane")

    positions = {(xc, first, last) for _, xc, _, first, last in curves}
    if len(positions) != 1:
        raise opju.OriginFormatError("Unsupported independent spatial column positions")
    for index, ((record, xc, yc, first, last), span) in enumerate(
        zip(curves, locations, strict=True)
    ):
        # The DataPlot header caches row endpoints. A changed cache alone
        # leaves every bar visible in Origin, so a partial range needs its
        # native selection before it can be represented as a worksheet slice.
        if first or last not in (0, min(records[xc].used, records[yc].used)):
            raise opju.OriginFormatError("Unresolved spatial column row selection")
        if record[76] != 203 or record[425] not in (0, 24, 64) or record[286]:
            raise opju.OriginFormatError("Unsupported spatial column projection or brush")
        plane = (
            {"axes": "xz", "position": 0}
            if record[425] == 24
            else {"axes": "xy", "position": first_depth + index}
        )
        sid = f"plot{index + 1}"
        owner = "series:" + sid
        fill, slot = fills[index + 1, "facecolor"]
        style = dict(facecolor=fill)
        links = {}
        if index == 0:
            plane["width_fraction"] = width
            style.update(edgecolor=opju.color(head, 210), linewidth=opju.uint16(head, 208) / 500)
        else:
            plane["width_source"] = "plot1"
            links["style_sources"] = {"edgecolor": "plot1", "linewidth": "plot1"}
        x = use(xc, first, last)
        if solid:
            plane.update(_column_material())
            if independent_depth:
                plane["depth_width"] = depth_width
            if index:
                plane["shape_source"] = "plot1"
            else:
                if head[434] >= len(chartmodel.VOLUME_SHAPES):
                    raise opju.OriginFormatError("Unknown spatial column shape")
                plane["shape"] = chartmodel.VOLUME_SHAPES[head[434]]
            # Origin 2027 re-saves mode 3 as mode 5 and draws the columns the
            # same. Cylinders (shape 1) are the ones known to rim in mode 5.
            if group_mode != 3 and head[434] != 1 and head[210:214] == b"\x13\0\0\0":
                opju.note_resaved_layout("column rim")
            # 只为存回旧面板时照它当初的读法比对；新导入一律按工程的笔描边。
            # Origin 2027 另存件是模式 5（圆柱以外），旧读法同样不描边。
            if not rims and (group_mode == 3 or head[434] != 1) and head[210:214] == b"\x13\0\0\0":
                if key_edges:
                    plane["key_edge"] = opju.color(head, 210)
                if index == 0:
                    style["edgecolor"] = "none"
            remember(owner, "bar_shape", locations[0], 434, "shared_bar_shape")
        add(
            sid,
            "bar",
            x,
            use(yc, first, last),
            style,
            bar_plane=plane,
            **links,
        )
        remember(owner, "facecolor", span, (194, slot), "group_color")
        width_source = None if indexed_rows else x
        if solid and not independent_depth:
            projection = axis["depth_projection"]
            basis = projection["camera"]["basis"]
            # XYY group members occupy successive numbered Z planes.
            width_source = (
                width_source,
                tuple(axis["xlim"]),
                tuple(projection["limits"]),
                (math.hypot(*basis[0]), math.hypot(*basis[2])),
            )
        remember(
            owner,
            "bar_width",
            locations[0],
            width_source,
            "shared_plane_footprint_width"
            if solid and not independent_depth
            else "shared_spatial_column_width",
        )
        remember(owner, "edgecolor", locations[0], 210, "shared_color")
        remember(owner, "linewidth", locations[0], 208, "shared_points")
        if solid and (head[425] & 64 or head[17] in (97, 103)):
            if head[17] not in (97, 103):
                raise opju.OriginFormatError("Unsupported column-tip interpolation")
            connector = f"tips{index + 1}"
            line_style = {"linewidth": opju.uint16(head, 21) / 500, "visible": bool(head[425] & 64)}
            add(
                connector,
                "line",
                x,
                use(yc, first, last),
                {} if index else line_style,
                **({"style_sources": {"linewidth": "tips1", "visible": "tips1"}} if index else {}),
                bar_anchor={"series": sid, "color": "face"},
                **({"connection": "akima"} if head[17] == 103 else {}),
            )
            remember("series:" + connector, "color", span, (194, slot), "group_color")
            remember("series:" + connector, "linewidth", locations[0], 21, "shared_points")
            remember(
                "series:" + connector, "visible", locations[0], 425, "shared_column_tops_visible"
            )


def add_series(
    raw,
    curves,
    locations,
    stop,
    use_bound_column,
    add,
    remember,
    camera,
    *,
    ordinates=None,
    shaded,
):
    if not origingroupstyle.sequential_group(curves):
        raise opju.OriginFormatError("Unsupported 3D group binding")
    if all(opju.varint(raw, end)[0] == 0 for _, end in locations):
        _add_waterfall(raw, curves, locations, use_bound_column, add, remember, ordinates)
        return
    if ordinates:
        raise opju.OriginFormatError("Unsupported independent 3D ordinate plot")
    palette = []
    origingroupstyle._group_slots_with_mode(
        raw,
        curves,
        ((0,),),
        spectrum_indices=[0] * len(curves),
        spectrum_subgroups=True,
        depth_palette=palette,
    )
    camera["palette"] = palette
    camera["group_source"] = "comment"
    used = set()
    head = curves[0][0]
    for i, ((record, xc, yc, first, last), (_, end)) in enumerate(
        zip(curves, locations, strict=True)
    ):
        if (
            record[76] != 204
            or record[17] != 1
            or record[18]
            or record[23:25] != b"\x02\x00"
            or record[213] != 1
        ):
            raise opju.OriginFormatError("Unsupported Origin 3D line or symbol settings")
        if yc in used:
            raise opju.OriginFormatError("Unresolved Origin 3D worksheet subgroup")
        used.add(yc)
        limit = locations[i + 1][0] if i + 1 < len(curves) else stop
        error = error_column(raw, end, limit)
        x, y, e = (use_bound_column(key, first, last) for key in (xc, yc, error))
        sid = f"plot{i + 1}"
        add(
            f"error{i + 1}",
            "errorbar",
            x,
            y,
            dict(linewidth=1.5, capsize=0, linestyle="none"),
            yerr=e,
        )
        style = dict(marker="o", markeredgewidth=0)
        if shaded:
            # Origin lights every 3D symbol; shape 2, the one read here, is a sphere.
            style["marker_shading"] = "sphere"
        links = {}
        if i == 0:
            style.update(
                linewidth=opju.uint16(head, 208) / 500, markersize=opju.uint16(head, 25) / 500
            )
        else:
            links = dict(style_sources={"linewidth": "plot1", "markersize": "plot1"})
        add(sid, "line", x, y, style, **links)
        for prop, offset in (("markersize", 25), ("linewidth", 208)):
            remember("series:" + sid, prop, locations[0], offset, "shared_points")


def _add_waterfall(raw, curves, locations, use, add, remember, ordinates):
    """XYY curtains bind a floor fill and a stroke to the same worksheet observations."""
    slots, _ = origingroupstyle._group_slots_with_mode(
        raw, curves, ((), (0,), (1,)), group_flags=5, waterfall=True
    )
    head = curves[0][0]
    # In dependent mode the group head controls every curtain. Other plots
    # can still cache an enabled fill after the head has switched it off.
    filled = head[28] == 2
    if head[28] not in (0, 2) or (filled and head[197] not in (0, 1)):
        raise opju.OriginFormatError("Unsupported spatial waterfall brush")
    for i, ((record, xc, yc, first, last), span) in enumerate(
        zip(curves, locations, strict=True), 1
    ):
        if (
            record[76] != 204
            or record[17:20] != b"\x01\x00\x80"
            or record[23:25] != b"\x02\x00"
            or opju.uint16(record, 25)
        ):
            raise opju.OriginFormatError("Unsupported spatial waterfall pen or brush")
        x, y = (use(key, first, last, nullable=bool(ordinates)) for key in (xc, yc))
        binding = {"axes": ordinates[i - 1], "skip_missing": True} if ordinates else {}
        fill = {"edgecolor": "none", "linewidth": 0}
        stroke = {}
        if head[286]:
            # The native 3D brush controls both surfaces and their outlines.
            # Its transparency is independent of the 2D separate-fill switch.
            fill["alpha"] = stroke["alpha"] = (255 - head[286]) / 255
        fill_links, stroke_links = {}, {}
        if i == 1:
            stroke["linewidth"] = opju.uint16(head, 208) / 500
        else:
            stroke_links["linewidth"] = "plot1"
        if slot := slots.get((i, "color")):
            stroke["color"] = slot[0]
            remember(f"series:plot{i}", "color", span, (210, slot[1]), "group_color")
        else:
            if i == 1:
                stroke["color"] = opju.color(head, 210)
            else:
                stroke_links["color"] = "plot1"
            remember(f"series:plot{i}", "color", locations[0], 210, "shared_color")
        if filled:
            if slot := slots.get((i, "facecolor")):
                fill["facecolor"] = slot[0]
                remember(f"series:band{i}", "facecolor", span, (194, slot[1]), "group_color")
            else:
                if i == 1:
                    fill["facecolor"] = opju.color(head, 194)
                else:
                    fill_links["facecolor"] = "band1"
                remember(f"series:band{i}", "facecolor", locations[0], 194, "shared_color")
            add(
                f"band{i}",
                "band",
                x,
                y,
                fill,
                to_axis_floor=True,
                **binding,
                **({"style_sources": fill_links} if fill_links else {}),
            )
        add(
            f"plot{i}",
            "line",
            x,
            y,
            stroke,
            **binding,
            **({"style_sources": stroke_links} if stroke_links else {}),
        )
        remember(f"series:plot{i}", "linewidth", locations[0], 208, "shared_points")


def error_column(raw, start, stop):
    # A DataPlot owns a length-framed SYSTEM entry. Its dataset reference is
    # explicit and can point to a worksheet other than the curve's Y sheet.
    length, pos = opju.varint(raw, start)
    end = pos + length
    prefix = b"\x01\x0bSYSTEM\x03\0\xce\x02\x01\xd0\x02\x06\x01"
    if end >= stop or raw[end] != 10 or not raw.startswith(prefix, pos):
        raise opju.OriginFormatError("Unresolved Origin 3D error binding")
    size, at = opju.varint(raw, pos + len(prefix))
    if (
        size < 3
        or at + size + 4 != end
        or raw[at : at + 2] != b"6|"
        or raw[end - 4 : end] != bytes(4)
    ):
        raise opju.OriginFormatError("Unsupported Origin 3D error binding")
    try:
        return raw[at + 2 : at + size].decode("ascii")
    except UnicodeDecodeError as exc:
        raise opju.OriginFormatError("Invalid Origin 3D error column identifier") from exc
