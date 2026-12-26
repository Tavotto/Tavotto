"""Connect worksheet rows across successive measurement plots with shared or independent ordinates."""

import struct

from . import opju, originbarcolors, originbox, originboxstorage, origingroupstyle, originrowgroups


def paired_axes(raw, locations, stop):
    owners, leader = opju.plot_ordinates(
        raw, locations, stop, {64: "axis", 80: "right"}, "Unresolved paired observation ordinate"
    )
    if len(owners) != 2 or set(owners) != {"axis", "right"}:
        raise opju.OriginFormatError("Unsupported paired measurement axes")
    return owners, leader


# What 10.4 appends to either older connector pen when it re-saves a project.
_RESAVED_PEN_TAIL = bytes.fromhex("00000000 00000000 01010101 00000000 f4010001 01000000")


def _connector_width(body, version, *, fixed_color=False):
    # The third of the four pens in this style object connects successive measurements.
    paired = version == 0x74
    tag = bytes.fromhex("75111111 0c000100" if paired else "75111111 09000100")
    size = 96 if paired else 84
    at = body.find(tag)
    if at < 0 and (at := body.find(bytes.fromhex("75111111 0e000100"))) >= 0:
        tag, size, version = bytes(body[at : at + 8]), 108, 0x7C
        if body[at + 96 : at + 12 + size] != _RESAVED_PEN_TAIL:
            raise opju.OriginFormatError("Unsupported measurement connector pen")
        opju.note_resaved_layout("connector pen")
    if (
        at < 4
        or body.find(tag, at + 1) >= 0
        or opju.settings_child(body, at, version) is None
        or not at + 12 + size <= at + struct.unpack_from("<I", body, at - 4)[0] <= len(body)
        or struct.unpack_from("<I", body, at + 8)[0] != size
        or not fixed_color
        and body[at + 28 : at + 32] != opju.AUTO_COLOR
        or body[at + 34 : at + 36] != bytes.fromhex("0001")
    ):
        raise opju.OriginFormatError("Unsupported measurement connector pen")
    return at + 32


def add_layer(
    raw,
    curves,
    locations,
    stop,
    ids,
    layout,
    data,
    use,
    use_text_group,
    add,
    remember,
    *,
    owners,
    leader,
    mean_config,
):
    group = None
    version = 0x74 if owners else 0x55
    for i, ((record, x, key, first, last), (_, end)) in enumerate(
        zip(curves, locations, strict=True)
    ):
        role = 16 if i else 18
        limit = locations[i + 1][0] if i + 1 < len(curves) else stop
        if owners:
            if (
                record[6] & 48 != (16 if i else 32)
                or record[306] != 0
                or record[308:310] != bytes((0, 32))
            ):
                raise opju.OriginFormatError("Unsupported paired observation symbols")
        else:
            binding = opju.plot_column_bindings(raw, end, limit, ids, version, roles={role})
            if i and binding.columns[role] != group:
                raise opju.OriginFormatError("Unresolved worksheet profile row grouping")
            group = binding.columns[role]
        if x is not None or record[76] != 206 or first != curves[0][3] or last != curves[0][4]:
            raise opju.OriginFormatError("Unresolved worksheet profile plot or row grouping")
        if not i:
            shape = opju.MARKERS.get(record[23])
            if shape not in {m["shape"] for m in originrowgroups.filled_markers()} or record[24]:
                raise opju.OriginFormatError("Unsupported worksheet profile marker")
            packet = leader if owners else binding.packet
            frame, body, members = originbarcolors.point_lists(packet, version)
            offset, count = originbarcolors.color_list(
                members, 18, "Missing worksheet profile palette"
            )
            width_slot = _connector_width(body, version)
            width = opju.uint16(body, width_slot) / 500
            first_color = record[307] if owners else 0
            colors = [
                opju.color(body, offset + 4 * ((j + first_color) % count)) for j in range(count)
            ]
        name = use(key, first, last)
        if name != key:
            raise opju.OriginFormatError("Unresolved partial measurement column")
        _bind_histogram(raw, end, limit, key, data[name], layout)
    first, last = curves[0][3:]
    group = use_text_group(group, first, last) if group is not None else None
    names = [key for _, _, key, _, _ in curves]
    if any(len(data[name]) != len(data[group or names[0]]) for name in names):
        raise opju.OriginFormatError("Unresolved worksheet row or measurement range")
    positions = "profile_positions"
    if positions in data:
        raise opju.OriginFormatError("Ambiguous measurement positions")
    data[positions] = list(range(1, len(names) + 1))
    spec = dict(
        **({"column": group} if group is not None else {"profile_axes": owners}),
        profile_columns=names,
        colors=colors,
        dashes=[[]],
        symbols=dict(
            fixed_shape=shape, markers=originrowgroups.filled_markers(), legend_marker_only=True
        ),
    )
    style = dict(linewidth=width, markersize=opju.uint16(curves[0][0], 25) / 500)
    add("plot1", "line", positions, names[0], style, row_groups=spec)
    remember("series:plot1", "color", frame, (offset, len(colors), first_color), "member_color")
    remember("series:plot1", "linewidth", frame, width_slot, "shared_packet_points")
    remember("series:plot1", "marker", locations[0], 23, "shared_marker")
    remember("series:plot1", "markersize", locations[0], 25, "shared_points")
    # 箱体本身不画，但均值位开着时 Origin 仍在每一列画一个空心小方块
    if mean_config is not None and mean_config[352] & 4:
        size = opju.uint16(mean_config, 108) / 500
        add(
            "profile_means",
            "line",
            positions,
            names[0],
            dict(
                linestyle="none",
                marker="s",
                markersize=size,
                # 线宽按箱线图均值符号的默认比例；颜色随图层第一个自动色
                markeredgewidth=size * 0.08,
                markeredgecolor=colors[0],
                markerfacecolor="#FFFFFF",
            ),
            sample_means=dict(columns=names),
            # 画在各井数据点下面，重合处被数据盖住，与 Origin 一致
            behind="plot1",
        )
    return group


def _bind_histogram(raw, end, limit, key, values, layout):
    system, at = originbox._packet(raw, end, limit)
    if system[:8] != b"\x01\x0bSYSTEM":
        raise opju.OriginFormatError("Missing worksheet profile storage")
    _, at = originbox._packet(raw, at, limit)
    block, following = originbox._packet(raw, at, limit)
    result = originboxstorage.Results.read(block, at, following - 1)
    # A stale frequency table can suppress a point and both incident segments.
    result.check_profile_bins(values)
    if layout is not None:
        layout.setdefault("box_histograms", []).append((key, result))


def _paired_captions(raw, end, limit, ids, curve, ordinal, data, use, use_text_group):
    from . import originplotlabel

    record, x_key, y_key, first, last = curve
    binding = opju.plot_column_bindings(raw, end, limit, ids, 0x74, roles={32})
    if x_key is None or record[372] not in (17, 18) or record[130:134] != bytes((1, 0, 0, 0)):
        raise opju.OriginFormatError("Unresolved paired plot captions")
    words = use_text_group(binding.columns[32], first, last)
    x = use(x_key, first, last)
    y = use(y_key, first, last)
    if not len(data[words]) == len(data[x]) == len(data[y]):
        raise opju.OriginFormatError("Unaligned worksheet captions")
    style, family = originplotlabel.row_label_style(record)
    align = "right" if record[372] == 17 else "left"
    captions = []
    for row in range(len(data[y])):
        name = f"caption{ordinal}_{row + 1}"
        item = dict(
            id=name,
            node=name,
            text="",
            **style,
            color=opju.color(record, 134),
            data_anchor=dict(axes="axis", x_column=x, y_column=y, text_column=words, row=row),
        )
        captions.append((item, {"ha": align, "fontfamily": family}))
    return captions


def archived_marker_updates(current, archived):
    """Recognize archived representations of these same native plots."""
    by_id = {sr["id"]: sr for sr in current}
    updates = {}
    for old in archived:
        sr = by_id.get(old["id"])
        if not sr or sr == old:
            continue
        anchor = sr.get("bar_anchor", {})
        if "markers" in anchor and "markers" not in old.get("bar_anchor", {}):
            # 改判为实心符号的旧面板记的是 stem_profiles，两者在同一面板里只有其一
            previous = {k: v for k, v in anchor.items() if k != "markers"}
            stems = old.get("bar_anchor", {}).get("stem_profiles")
            if stems:
                previous["stem_profiles"] = stems
            if {**sr, "bar_anchor": previous} == old:
                updates[sr["id"]] = {"bar_anchor": anchor}
                continue
        if "stem_profiles" in anchor and "stem_profiles" not in old.get("bar_anchor", {}):
            previous = {k: v for k, v in anchor.items() if k != "stem_profiles"}
            if {**sr, "bar_anchor": previous} == old:
                updates[sr["id"]] = {"bar_anchor": anchor}
            continue
        if "marker_geometry" in sr and "marker_geometry" not in old:
            previous = {k: v for k, v in sr.items() if k != "marker_geometry"}
            stripped = {k: v for k, v in sr["style"].items() if k != "markeredgewidth"}
            # 有的读取路径早已写入 markeredgewidth，只缺墨迹尺寸
            if old in (previous, {**previous, "style": stripped}):
                updates[sr["id"]] = {"marker_geometry": sr["marker_geometry"], "style": sr["style"]}
            continue
        symbols = sr.get("row_groups", {}).get("symbols", {})
        if not symbols or symbols.get("markers") != originrowgroups.paired_markers():
            continue
        links = sr.get("style_sources", {})
        owner = by_id.get(links.get("marker"), sr)
        shape = owner.get("row_groups", {}).get("symbols", {}).get("fixed_shape")
        prior_symbols = {"markers": originrowgroups.filled_markers(), "fixed_shape": shape}
        group = sr["row_groups"]
        prior_group = {k: v for k, v in group.items() if k != "zorder"}
        previous = {
            **sr,
            "style_sources": {k: v for k, v in links.items() if k != "marker"},
            "row_groups": {**prior_group, "symbols": prior_symbols},
        }
        if previous == old or {**sr, "row_groups": prior_group} == old:
            updates[sr["id"]] = {"style_sources": links, "row_groups": sr["row_groups"]}
    return updates


def add_labeled_pairs(
    raw, curves, locations, stop, ids, data, use, use_text_group, add, remember, layout
):
    """Read the two measurement plots and the independent scatters that name their rows."""
    if [r[76] for r, *_ in curves] != [206, 206, 201, 201]:
        raise opju.OriginFormatError("Unresolved paired measurement and label plots")
    positions = "profile_positions"
    if any(k in data for k in (positions, "profile_x1", "profile_x2")):
        raise opju.OriginFormatError("Ambiguous measurement positions")
    # The leading plot owns symbol dimensions; the active group list owns the
    # outline/fill pigment for each measurement. The per-plot cache can be stale.
    palette = origingroupstyle._sequential_slots(raw, curves[:2], ((4,),), group_flags=5)
    head = curves[0][0]
    keys = []
    markers = originrowgroups.paired_markers()
    shape = opju.MARKERS.get(head[23])
    if shape not in {m["shape"] for m in markers}:
        raise opju.OriginFormatError("Unresolved paired measurement symbol")
    data[positions] = [1, 2]
    for index, (record, x, key, first, last) in enumerate(curves[:2]):
        _, end = locations[index]
        limit = locations[index + 1][0]
        frame, body = opju.plot_settings(raw, end, limit)
        if (
            x is not None
            or record[6] & 48 != (16 if index else 32)
            or record[24]
            or len(body) < 380
            or body[379]
            or record[306:310] == opju.AUTO_COLOR
        ):
            raise opju.OriginFormatError("Unresolved paired measurement symbols")
        if (first, last) != curves[0][3:] or use(key, first, last) != key or len(data[key]) > 1024:
            raise opju.OriginFormatError("Unaligned measurement rows")
        keys.append(key)
        _bind_histogram(raw, end, limit, key, data[key], layout)
        if not index:
            slot = _connector_width(body, 0x74, fixed_color=True)
            ink = opju.color(body, slot - 4)
            width = opju.uint16(body, slot) / 500
            remember("series:pair_lines", "color", frame, slot - 4, "shared_packet_color")
            remember("series:pair_lines", "linewidth", frame, slot, "shared_packet_points")
    if len(data[keys[0]]) != len(data[keys[1]]):
        raise opju.OriginFormatError("Unaligned measurement rows")
    add(
        "pair_lines",
        "line",
        positions,
        keys[0],
        dict(linewidth=width, markersize=opju.uint16(head, 25) / 500),
        row_groups=dict(profile_columns=keys, colors=[ink], dashes=[[]], marker_gap=0.8),
    )
    remember("series:pair_lines", "markersize", locations[0], 25, "shared_points")
    for index, key in enumerate(keys):
        pos = f"profile_x{index + 1}"
        name = f"pair_symbols{index + 1}"
        data[pos] = [index + 1]
        color, slot = palette[index + 1, "markeredgecolor"]
        style_sources = {"markersize": "pair_lines"}
        symbols = {"markers": markers}
        if index == 0:
            symbols["fixed_shape"] = shape
        else:
            style_sources["marker"] = "pair_symbols1"
        add(
            name,
            "line",
            pos,
            key,
            dict(linewidth=0),
            style_sources=style_sources,
            row_groups=dict(
                profile_columns=[key],
                # Native paint order places the endpoint fills below the connector,
                # then draws the separate name-bearing scatters in front of both.
                zorder=1.9,
                colors=[color],
                dashes=[[]],
                symbols=symbols,
            ),
        )
        remember("series:" + name, "color", locations[index], (306, slot), "group_color")
        remember("series:" + name, "markersize", locations[0], 25, "shared_points")
        # 这组符号里的 "*" 画的是八线星号，写回同一个形状
        remember("series:" + name, "marker", locations[0], 23, "shared_ray_marker")
    captions = []
    for index in (2, 3):
        end = locations[index][1]
        limit = locations[index + 1][0] if index + 1 < len(locations) else stop
        captions.extend(
            _paired_captions(
                raw, end, limit, ids, curves[index], index + 1, data, use, use_text_group
            )
        )
    return captions
