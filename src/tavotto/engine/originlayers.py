"""Combine independently scaled Origin graph layers in one page coordinate system."""

import ast
import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from functools import cache

from tavotto.engine import chartmodel, opju, originaxisstyle, originrangeview, origintext
from tavotto.svgscene import scene_inventory

from .patchspec import make_patch


@dataclass(frozen=True)
class LayerView:
    page: str
    number: int


def _caption_plots(raw, bounds, ids):
    @cache
    def resolve(number):
        if not 1 <= number <= len(bounds):
            raise opju.OriginFormatError("Unresolved caption layer")
        return [
            opju.plot_columns(r, ids) for r, _, _ in opju.plot_headers(raw, *bounds[number - 1])
        ]

    return resolve


def _layer_link(raw, start, end):
    record = memoryview(raw)[start : opju.record_end(raw, start)]
    layer = opju.sparse(record, 0, 173)
    link = layer[103], opju.uint16(layer, 171)
    # Mode 2 also occurs on independent panels. It needs both an absent
    # host and verified absence of X/Y endpoint expressions.
    if link == (2, 0) and _axis_link_values(raw, start, end) == {}:
        return 0, 0
    return link


def isolated_layer(raw, selected, number):
    (page, header, anchors, stop), ids, records, properties = selected
    if type(number) is not int or len(anchors) < 2 or not 1 <= number <= len(anchors):
        raise opju.OriginFormatError("Invalid graph layer selection")
    bounds = list(zip(anchors, [*anchors[1:], stop], strict=True))
    start, end = bounds[number - 1]
    frame = opju.record_frame(raw, start)
    next_frame = opju.record_frame(raw, end) if number < len(anchors) else None
    if not frame or (number < len(anchors) and not next_frame):
        raise opju.OriginFormatError("Unresolved graph layer boundary")
    if _layer_link(raw, start, end) != (0, 0):
        raise opju.OriginFormatError("The selected layer needs its linked axes")
    writable_start = frame[0]
    for other in anchors:
        if other == start:
            continue
        sibling = opju.sparse(memoryview(raw)[other : opju.record_end(raw, other)], 0, 173)
        if opju.uint16(sibling, 171) == number:
            # The sibling can inherit this header's geometry and scales. Its host
            # can still save its own plot, note and legend records independently.
            writable_start = frame[1]
            break
    child = ((page, header, [start], end), ids, records, properties)
    span = writable_start, next_frame[0] if next_frame else stop
    return child, _caption_plots(raw, bounds, ids), span


def apply_display(flags, exchanged, axes, notes, legends, tables, patches):
    """Apply the enclosing Cartesian layer's switches to the shared artist properties."""
    if not flags & 2:
        for axis in axes:
            axis["data_visible"] = False
    if flags & 0x1C == 0x1C:
        return
    axis = axes[0]
    if len(axes) != 1 or any(
        key in axis for key in ("secondary_ticks", "depth_projection", "tick_label_table")
    ):
        raise opju.OriginFormatError("Unsupported auxiliary axes in a masked Origin layer")

    hidden = {}

    def hide(gid, prop="visible"):
        hidden[gid, prop] = make_patch(gid, prop, False)

    # A layer's scale switches leave the space for axis titles and the
    # underlying individual pen/label settings intact.
    hidden_scales = [
        dim
        for dim, mask in (("x", 16 if exchanged else 8), ("y", 8 if exchanged else 16))
        if not flags & mask
    ]
    if hidden_scales:
        axis["hidden_scales"] = hidden_scales

    if not flags & 4:
        hide("axes_0.xlabel")
        hide("axes_0.ylabel")
        if legends:
            hide("axes_0.legend")
        # Series-end labels belong to the axes. The remaining annotations
        # are figure text artists even when their positions follow data.
        counts = {"fig": 0, "axes_0": 0}
        for note in notes:
            parent = "axes_0" if "series_end" in note else "fig"
            hide(f"{parent}.texts_{counts[parent]}")
            counts[parent] += 1
        for i in range(len(tables)):
            hide(f"axes_0.tables_{i}")

    patches[:] = [p for p in patches if (p["gid"], p["prop"]) not in hidden]
    patches.extend(hidden.values())
    return tuple(hidden)


def _merge(target, additions):
    for key, value in additions.items():
        if key in target and target[key] != value:
            raise opju.OriginFormatError(
                "Different Origin layers disagree on a shared worksheet column"
            )
        target[key] = value


def _remap_gid(gid, owners):
    if gid in owners:
        return owners[gid]
    axis, sep, part = gid.partition(".")
    if axis not in owners:
        raise opju.OriginFormatError("Unresolved layer object ownership")
    return owners[axis] + sep + part


def previous_captions(layout, scaffold, mode):
    """Return the affected caption addresses for one generation of archived documents."""

    def pairs(local):
        changes = dict(local.get("page_template_captions", {}))
        if mode == "local_layers":
            changes.update(local.get("cross_layer_captions", {}))
        if mode != "flat_templates":
            changes.update(local.get("named_column_captions", {}))
        return changes

    changes = {}
    for layer in layout.get("layers", ()):
        for owner, pair in pairs(layer["layout"]).items():
            if owner.startswith("text:"):
                role = "text:" + layer["prefix"] + owner.removeprefix("text:")
                gid = scaffold["roles"][role]["primary_gid"]
            else:
                gid = _remap_gid(owner, layer["owners"])
            changes[gid] = pair
    for owner, pair in pairs(layout).items():
        gid = scaffold["roles"][owner]["primary_gid"] if owner.startswith("text:") else owner
        changes[gid] = pair
    return changes


def _stored_x_link(raw, layers, endpoints, axes, series, records):
    """Both stored scales must describe the same horizontal projection."""
    parent, child = (layer["axis"] for layer in layers)
    if (
        endpoints != {b"X1", b"X2"}
        or any(axis["xscale"] != "linear" for axis in (parent, child))
        or any(parent[k] != child[k] for k in ("xlim", "invert_x"))
        or parent["rect"][::2] != child["rect"][::2]
    ):
        return False
    if "y_stack" in parent and "y_stack" in child:
        return True
    # A right-hand ordinate must use the same worksheet X as the left
    # ordinate. Matching values (or hiding one set of ticks) are insufficient.
    columns = {s.get("x") for s in series}
    return (
        len(axes) == 2
        and child.get("y_axis_side") == "right"
        and "y_axis_side" not in parent
        and parent["rect"] == child["rect"]
        and all(s["kind"] in ("line", "scatter") for s in series)
        and {s["axes"] for s in series} == {a["id"] for a in axes}
        and len(columns) == 1
        and columns <= records.keys()
        and all(
            originaxisstyle.continuous_x(raw, layer["start"], layer["layout"], parent["xlim"])
            for layer in layers
        )
    )


def _axis_link_endpoints(values):
    if values is None or any(value != b"*" for value in values.values()):
        return None
    return set(values)


def _axis_link_values(raw, start, stop):
    # Only inspect the layer's annotations, before its first DataPlot.
    first_plot = next(opju.plot_spans(raw, start, stop), None)
    limit = first_plot[0] if first_plot else opju.empty_plot_list(raw, start, stop)
    if limit is None:
        return None
    endpoints = {}
    for record, _, end in opju.framed_prefixes(raw, start, limit, 105):
        if record[2] != 6:
            continue
        name = bytes(record[70:103]).split(b"\0", 1)[0]
        if name not in (b"X1", b"X2", b"Y1", b"Y2"):
            continue
        if name in endpoints or raw[end : end + 2] != b"\0\x80":
            return None
        size, pos = opju.varint(raw, end + 2)
        finish = pos + size
        if not 0 < size <= 40 or finish + 5 > limit or raw[finish : finish + 5] != bytes(4) + b"\n":
            return None
        packet = raw[pos:finish]
        word = opju.sparse_packet(packet, 20)
        if word is None or len(word) != 20:
            return None
        value = bytes(word).rstrip(b"\0")
        if not value or b"\0" in value:
            return None
        endpoints[name] = value
    return endpoints


def _translated_range(formulas, axes, series):
    if len(axes) != 2:
        return None
    sample_axis, density_axis = axes
    # In exchanged distribution layers the stored X endpoints describe
    # the vertical category seats. Each scale also owns its saved limits.
    samples = {
        s["y"]
        for s in series
        if s["axes"] == sample_axis["id"]
        and s.get("quartile_box", {}).get("binning", {}).get("placement") == "sample"
    }
    densities = {
        s["y"]
        for s in series
        if s["axes"] == density_axis["id"] and "sample_bandwidth_sd" in s.get("region", {})
    }
    if not samples or samples != densities:
        return None
    if not formulas or formulas.get(b"Y1") != b"*" or formulas.get(b"Y2") != b"*":
        return None
    offsets = []
    for name in (b"X1", b"X2"):
        match = re.fullmatch(
            name + rb"([+-](?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))", formulas.get(name, b"")
        )
        if not match:
            return None
        offsets.append(float(match[1]))
    if offsets[0] != offsets[1] or not math.isfinite(offsets[0]):
        return None
    return dict(
        parent=sample_axis["id"], child=density_axis["id"], dimension="y", offset=offsets[0]
    )


def _link_offset(formulas, letter):
    """读懂一根 Origin 坐标轴的联动式。

    开关看第一端的对象在不在：取消联动后第二端的旧对象会留在文件里。返回
    （系数，偏移量，是否取倒数，反向是否跟随），没有联动返回 None，读不出的式子返回空元组。
    """
    names = [letter + n for n in (b"1", b"2")]
    ends = [formulas.get(name) for name in names]
    if ends[0] is None:
        return None
    if ends[0] in (b"*", names[0]):
        # 直链连反向一起走；写成恒等公式的只带范围和刻度类型。
        return 1.0, 0.0, False, ends[0] == b"*"
    first, second = (_conversion(v or b"", n) for n, v in zip(names, ends, strict=True))
    return (*first, False) if first and first == second else ()


def _conversion(text, name):
    """一端的换算式 → （系数，偏移量，是否取倒数）；只认一次式和 ``c/x``，其余返回 None。

    式子按“一次式 / 一次式”化简，不求值任意表达式；变量只能是这一端自己的父层端点。
    """

    def walk(node):
        # 每个式子是 (a, b, c, d)，表示 (a·x + b) / (c·x + d)。
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return 0.0, float(node.value), 0.0, 1.0
        if isinstance(node, ast.Name) and node.id.upper().encode() == name:
            return 1.0, 0.0, 0.0, 1.0
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            a, b, c, d = walk(node.operand)
            return (-a, -b, c, d) if isinstance(node.op, ast.USub) else (a, b, c, d)
        if not isinstance(node, ast.BinOp):
            raise ValueError
        (a, b, c, d), (e, f, g, h) = walk(node.left), walk(node.right)
        if isinstance(node.op, ast.Div):
            e, f, g, h = g, h, e, f
        elif isinstance(node.op, (ast.Add, ast.Sub)):
            if c or g:
                raise ValueError
            sign = 1 if isinstance(node.op, ast.Add) else -1
            return a * h + sign * e * d, b * h + sign * f * d, 0.0, d * h
        elif not isinstance(node.op, ast.Mult):
            raise ValueError
        if a * e or c * g:
            raise ValueError
        return a * f + b * e, b * f, c * h + d * g, d * h

    try:
        a, b, c, d = walk(ast.parse(text.decode("ascii").strip(), mode="eval").body)
        if c:
            found = (b / c, 0.0, True) if not a and not d else None
        else:
            found = (a / d, b / d, False)
    except (ArithmeticError, RecursionError, SyntaxError, UnicodeDecodeError, ValueError):
        return None
    return found if found and found[0] and all(map(math.isfinite, found[:2])) else None


def _synced_layers(raw, page, first_layer, count):
    """页级“坐标轴跨层同步”设置管到的图层下标；读不准返回 None。

    它与图层链接无关，存在页头里的 ``__page_link_layers__`` 记录中。
    """
    window = raw.rfind(page.encode(), 0, first_layer)
    at = raw.find(b"__page_link_layers__", max(window, 0), first_layer)
    if window < 0 or at < 0:
        return range(0)
    record = re.search(
        rb'<OriginStorage SynSettingVal="([0-9]+)" ExcludeLayer="([^"]*)"', raw[at : at + 512]
    )
    if not record:
        return None
    # Origin 2027 实测：两个位同时在才同步；名为 Exclude 的其实是参与图层的首:末。
    if int(record[1]) & 0x1100000 != 0x1100000 or not record[2]:
        return range(0)
    span = re.fullmatch(rb"([0-9]+):([0-9]+)", record[2])
    if not span:
        return None
    first, last = int(span[1]), int(span[2]) or count
    return range(first - 1, min(last, count)) if 0 < first < last else range(0)


def _axis_links(raw, page, bounds, layers):
    """跟着别的层走的坐标轴，以及判不准、不许改范围的轴。

    页级同步和直链两边互相带动，带偏移的自定义式只由父层带子层。
    """
    links, locked = [], []
    names = [item["prefix"] + item["axis"]["id"] for item in layers]

    def hold(indices):
        locked.extend(dict(axes=names[i], dimension=d) for i in indices for d in ("x", "y"))

    synced = _synced_layers(raw, page, bounds[0][0], len(layers))
    if synced is None:
        hold(range(len(layers)))
        return links, locked
    if len({layers[i]["layout"].get("exchanged_axes", False) for i in synced}) > 1:
        hold(synced)
        return links, locked
    for index in synced[1:]:
        links.extend(
            dict(
                parent=names[synced[0]],
                child=names[index],
                dimension=dim,
                offset=0.0,
                reciprocal=True,
                reverse=True,
            )
            for dim in ("x", "y")
        )
    for index, (start, end) in enumerate(bounds[1:], start=1):
        record = memoryview(raw)[start : opju.record_end(raw, start)]
        host = opju.uint16(opju.sparse(record, 0, 173), 171)
        if not 1 <= host <= len(layers) or host == index + 1:
            continue
        formulas = _axis_link_values(raw, start, end)
        if formulas is None or index in synced:
            continue
        child = layers[index]
        for letter, origin in ((b"X", "x"), (b"Y", "y")):
            link = _link_offset(formulas, letter)
            if link is None:
                continue
            # 公式里的 X / Y 是 Origin 的轴，交换过的图层在页面上正好换了方向。
            exchanged = child["layout"].get("exchanged_axes", False)
            dim = {"x": "y", "y": "x"}[origin] if exchanged else origin
            # 只认一层父子；链到同步组成员的层读不准怎样传递。
            if not link or host - 1 in synced[1:]:
                hold((host - 1, index))
                continue
            factor, offset, inverse, reverse = link
            if offset and any(
                layers[i]["axis"].get(dim + "scale") != "linear" for i in (host - 1, index)
            ):
                hold((host - 1, index))
                continue
            same = (factor, offset, inverse) == (1, 0, False)
            links.append(
                dict(
                    parent=names[host - 1],
                    child=names[index],
                    dimension=dim,
                    offset=offset,
                    reciprocal=same,
                    reverse=reverse,
                    **({"factor": factor} if factor != 1 else {}),
                    **({"inverse": True} if inverse else {}),
                )
            )
    return links, locked


def _frame_links(raw, bounds, layers, series, texts):
    """按父层百分比定位的图层（单位字节为 6）：父层挪动、缩放时它跟着走。

    子层里有按页面位置摆的文字或固定色条时整页不带动：它们跟不过去，图形
    单独走会和 Origin 对不上。
    """
    names = [item["prefix"] + item["axis"]["id"] for item in layers]
    links = []
    for index, (start, _) in enumerate(bounds[1:], start=1):
        record = memoryview(raw)[start : opju.record_end(raw, start)]
        layer = opju.sparse(record, 0, 173)
        host = opju.uint16(layer, 171)
        # 父层自己也跟着别的层时传递次序读不准，不带动。
        if layer[103] == 6 and host == 1:
            links.append(dict(parent=names[0], child=names[index]))
    anchored = {"data_anchor", "bar_value", "series_end"}
    for link in links:
        prefix = layer_prefix(names.index(link["child"]) + 1)
        if any(t["id"].startswith(prefix) and not anchored & set(t) for t in texts) or any(
            "cbar_node" in s and s["axes"] == link["child"] for s in series
        ):
            return []
    return links


def layer_prefix(number):
    return f"layer{number}_"


def read_page(
    raw,
    selected,
    engine,
    *,
    fields,
    layout,
    read_layer,
):
    (page, header, anchors, stop), ids, records, properties = selected
    axes, series, entries, legends, edits, diagnostics, layers = [], [], [], [], [], set(), []
    texts, tables = [], []
    figure_text_count = 0
    columns, views, worksheet_views, column_metadata = {}, {}, {}, {}
    differences = {}
    root = None
    color_axes = []
    secondary_axes = []
    default_patches = []
    links = []
    bounds = list(zip(anchors, [*anchors[1:], stop], strict=True))

    caption_plots = _caption_plots(raw, bounds, ids)

    modes = [_layer_link(raw, start, end) for start, end in bounds]
    for index, (start, end) in enumerate(bounds):
        link = modes[index]
        # A zero link mode with an assigned host can keep independent data
        # limits. Moving the child scale in a split violin moves only its half.
        independent = (
            index > 0
            and link == (0, 1)
            and _axis_link_values(raw, start, end)
            == dict.fromkeys((b"X1", b"X2", b"Y1", b"Y2"), b"*")
        )
        if link != (0, 0) and not independent:
            if not (index > 0 and link == (6, 1)):
                raise opju.OriginFormatError(
                    "Linked graph layers require native axis-link semantics"
                )
            links.append(link)
        # Parse only this layer's records. Worksheet IDs and page units belong to the project.
        child = ((page, header, [start], end), ids, records, properties)
        local_fields, local_layout = {}, {}
        source, state, patches, omissions = read_layer(
            raw,
            child,
            engine,
            fields=local_fields,
            layout=local_layout,
            caption_layer=index + 1,
            caption_plots=caption_plots,
            linked_pair=modes == [(0, 0), (6, 1)],
        )
        model, binding = state["model"], state["binding"]
        if independent and not any(
            s.get("region", {}).get("shape") == "half_violin" for s in model["series"]
        ):
            raise opju.OriginFormatError("Unresolved independent layer binding")
        if model["dataset"].get("grids"):
            raise opju.OriginFormatError("Multi-layer page contains matrix objects")
        prefix = layer_prefix(index + 1)
        # Table rectangles use page coordinates, but visibility and table
        # numbering belong to the axes of the original layer.
        for table in model.get("tables", ()):
            tables.append(
                {
                    **table,
                    "id": prefix + table["id"],
                    "node": prefix + table["node"],
                    "axes": prefix + table.get("axes", model["axes"][0]["id"]),
                }
            )
        # The canvas creates all data axes (including paired ordinates) before
        # colorbars. Child tick axes are registered after every figure axis.
        count = len(model["axes"])
        owners = {f"axes_{n}": f"axes_{len(axes) + n}" for n in range(count)}
        scales = sum("cbar_node" in sr for sr in model["series"])
        color_axes.extend((owners, f"axes_{count + n}") for n in range(scales))
        child_count = len(model["axes"][0].get("secondary_ticks", ())) + int(
            "tick_label_table" in model["axes"][0]
        )
        for n in range(count + scales, count + scales + child_count):
            secondary_axes.append((owners, f"axes_{n}"))
        local_figure_texts = 0
        for note in model.get("texts", ()):
            item = {**note, "id": prefix + note["id"], "node": prefix + note["node"]}
            if "series_end" in note:
                item["series_end"] = prefix + note["series_end"]
            else:
                # The renderer adds these to fig.texts in page order. End labels
                # are axes annotations and already follow their owning axes GID.
                owners[f"fig.texts_{local_figure_texts}"] = f"fig.texts_{figure_text_count}"
                local_figure_texts += 1
                figure_text_count += 1
            if value := note.get("bar_value"):
                item["bar_value"] = {**value, "series": prefix + value["series"]}
            for field in ("data_anchor", "base_tick_clearance", "font_cell_anchor"):
                if anchor := note.get(field):
                    item[field] = {**anchor, "axes": prefix + anchor["axes"]}
            texts.append(item)
        fragment = ET.fromstring(source)
        # Emit the same source bytes before and after SVG rendering registers
        # its namespaces with ElementTree. Source identity is the digest of these bytes.
        for element in fragment.iter():
            element.tag = element.tag.removeprefix("{http://www.w3.org/2000/svg}")
        if root is None:
            root = ET.Element("svg", {"xmlns": "http://www.w3.org/2000/svg", **fragment.attrib})
        for node in fragment:
            node.set("id", prefix + node.attrib["id"])
            root.append(node)
        for cfg in model["axes"]:
            axis = {**cfg, "id": prefix + cfg["id"]}
            if host := cfg.get("right_y_of"):
                axis["right_y_of"] = prefix + host
            if group := cfg.get("band_end_labels"):
                axis["band_end_labels"] = {
                    **group,
                    "items": [
                        {
                            **t,
                            **{k: prefix + t[k] for k in ("series_end", "ink_series") if k in t},
                        }
                        for t in group["items"]
                    ],
                }
            if inks := cfg.get("curve_inks"):
                axis["curve_inks"] = {target: prefix + source for target, source in inks.items()}
            if sources := cfg.get("axis_label_sources"):
                axis["axis_label_sources"] = {
                    dim: [{**row, "series": prefix + row["series"]} for row in rows]
                    for dim, rows in sources.items()
                }
            if title := cfg.get("top_xlabel_layout"):
                axis["top_xlabel_layout"] = {**title, "text": prefix + title["text"]}
            if order := cfg.get("series_order"):
                axis["series_order"] = [[prefix + key for key in group] for group in order]
            if fills := cfg.get("spine_fill_links"):
                axis["spine_fill_links"] = {
                    side: {**link, "series": prefix + link["series"]}
                    for side, link in fills.items()
                }
            if guides := cfg.get("power_guides"):
                axis["power_guides"] = [
                    {**g, "caption": prefix + g["caption"]} if "caption" in g else g for g in guides
                ]
            if guide := cfg.get("mean_markers"):
                axis["mean_markers"] = {
                    **guide,
                    "samples": [
                        {**s, "edge_series": prefix + s["edge_series"]} for s in guide["samples"]
                    ],
                }
            axes.append(axis)
        for sr in model["series"]:
            item = {
                **sr,
                "id": prefix + sr["id"],
                "axes": prefix + sr["axes"],
                "node": prefix + sr["node"],
            }
            if owners_by_column := sr.get("row_groups", {}).get("profile_axes"):
                item["row_groups"] = {
                    **sr["row_groups"],
                    "profile_axes": [prefix + k for k in owners_by_column],
                }
            if "cbar_node" in sr:
                item["cbar_node"] = prefix + sr["cbar_node"]
            if region := sr.get("region"):
                item["region"] = {
                    key: prefix + value if key in ("center_series", "source") else value
                    for key, value in region.items()
                }
            for field in ("bar_plane", "bar_volume"):
                if footprint := sr.get(field):
                    item[field] = {
                        key: prefix + value if key in ("width_source", "shape_source") else value
                        for key, value in footprint.items()
                    }
            if network := sr.get("stroke_scale", {}).get("links"):
                item["stroke_scale"] = {
                    **sr["stroke_scale"],
                    "links": {**network, "markers": prefix + network["markers"]},
                }
            if "error_anchor" in sr:
                anchor = sr["error_anchor"]
                item["error_anchor"] = {**anchor, "symbol": prefix + anchor["symbol"]}
            if "bar_anchor" in sr:
                item["bar_anchor"] = {
                    key: prefix + target if key in ("series", "marker_edge") else target
                    for key, target in sr["bar_anchor"].items()
                }
            if "interval_scale_source" in sr:
                item["interval_scale_source"] = prefix + sr["interval_scale_source"]
            if "boundary_series" in sr:
                item["boundary_series"] = [prefix + target for target in sr["boundary_series"]]
            if "style_sources" in sr:
                item["style_sources"] = {
                    key: prefix + target for key, target in sr["style_sources"].items()
                }
            series.append(item)
        for entry in binding["entries"]:
            kind, name = entry["object"].split(":")
            entries.append({"object": kind + ":" + prefix + name, "node": prefix + entry["node"]})
        for legend in binding.get("legend", []):
            # The native box belongs to this layer even when an individual
            # sample follows a pen from another layer.
            owners_by_sample = local_layout.get("sample_layers", {})
            if owners_by_sample:
                legend = {**legend, "axes": model["axes"][0]["id"]}
            items = []
            for item in legend["entries"]:
                owner = layer_prefix(owners_by_sample.get(item["index"], index + 1))
                items.append(
                    {
                        key: owner + value if key in ("series", "when_hidden") else value
                        for key, value in item.items()
                    }
                )
            legends.append(
                {
                    **legend,
                    "id": prefix + legend["id"],
                    **({"axes": prefix + legend["axes"]} if "axes" in legend else {}),
                    "node": prefix + legend["node"],
                    "entries": items,
                }
            )
        default_patches.append((owners, patches))
        _merge(columns, model["dataset"]["columns"])
        _merge(differences, model.get("column_differences", {}))
        for column, info in model.get("column_metadata", {}).items():
            _merge(column_metadata.setdefault(column, {}), info)
        _merge(views, local_layout.get("column_views", {}))
        # A layer containing only axes has no worksheet consumers.
        _merge(worksheet_views, local_layout.setdefault("worksheet_views", {}))
        if sum(map(len, columns.values())) > opju.MAX_JSON_NODES:
            raise opju.OriginFormatError("Plotted page exceeds the chart model's cell budget")
        diagnostics.update(omissions)
        layers.append(
            {
                "start": start,
                "prefix": prefix,
                "owners": owners,
                "fields": local_fields,
                "layout": local_layout,
                "axis": model["axes"][0],
            }
        )
    # The manifest numbers all figure axes, including colour scales, before child tick axes.
    for index, (owners, local_axis) in enumerate([*color_axes, *secondary_axes], start=len(axes)):
        owners[local_axis] = f"axes_{index}"
    for owners, patches in default_patches:
        edits.extend({**patch, "gid": _remap_gid(patch["gid"], owners)} for patch in patches)
    if root is None:
        raise opju.OriginFormatError("Empty graph page")
    if layout is not None:
        layout.update(layers=layers, worksheet_views=worksheet_views)
        for name in ("violin_samples", "bubble_weights", "column_copy_outputs"):
            layout[name] = {key for layer in layers for key in layer["layout"].get(name, ())}
        layout["nullable_columns"] = {
            record for item in layers for record in item["layout"].get("nullable_columns", ())
        }
        for name in (
            "source_scale_layouts",
            "previous_scale_layouts",
            "ring_frames",
            "single_rings",
            "vector_heads",
        ):
            layout[name] = {
                item["prefix"] + key: value
                for item in layers
                for key, value in item["layout"].get(name, {}).items()
            }
        layout["box_summaries"] = {
            name: spec
            for item in layers
            for name, spec in item["layout"].get("box_summaries", {}).items()
        }
        for key in worksheet_views:
            consumers = [
                item["layout"] for item in layers if key in item["layout"]["worksheet_views"]
            ]
            for kind in ("xy_row_ranges", "radar_row_ranges", "spoke_axes"):
                if all(key in child.get(kind, {}) for child in consumers):
                    layout.setdefault(kind, {})[key] = [
                        entry for child in consumers for entry in child[kind][key]
                    ]
        for item in layers:
            for key, ranges in item["layout"].get("sample_ranges", {}).items():
                layout.setdefault("sample_ranges", {}).setdefault(key, []).extend(ranges)
        layout["group_histograms"] = [
            owner for item in layers for owner in item["layout"].get("group_histograms", ())
        ]
        layout["box_histograms"] = [
            entry for item in layers for entry in item["layout"].get("box_histograms", [])
        ]
    if fields is not None:
        for item in layers:
            for (owner, prop), field in item["fields"].items():
                if ":" in owner:
                    kind, name = owner.split(":")
                    if kind == "axes" and name.startswith("colorbar_"):
                        name = "colorbar_" + item["prefix"] + name.removeprefix("colorbar_")
                    else:
                        name = item["prefix"] + name
                    owner = kind + ":" + name
                else:
                    owner = _remap_gid(owner, item["owners"])
                fields[owner, prop] = field
    paired_panels = (
        len(layers) == len(axes) == 3
        and len(links) == 2
        and all(
            any(s.get("orientation") == "horizontal" and s["axes"] == a["id"] for s in series)
            for a in axes[:2]
        )
        and any(
            s.get("row_groups", {}).get("profile_columns") and s["axes"] == axes[2]["id"]
            for s in series
        )
        and _axis_link_values(raw, layers[1]["start"], layers[2]["start"])
        == {b"X2": b"*", b"Y2": b"Y2"}
        and _axis_link_values(raw, layers[2]["start"], stop) == {}
    )
    if links and len(layers) != 2 and not paired_panels:
        raise opju.OriginFormatError("Linked graph layers require native axis-link semantics")
    view = originrangeview.read(raw, layers, series, texts) if links and not paired_panels else None
    translated = None
    shared_x = False
    if links and view is None and not paired_panels:
        formulas = _axis_link_values(raw, layers[1]["start"], stop)
        endpoints = _axis_link_endpoints(formulas)
        translated = _translated_range(formulas, axes, series)
        shared_x = _stored_x_link(raw, layers, endpoints, axes, series, records)
        # The child column-top layer has its own worksheet and native X scale.
        # Viewer draws each layer from its stored limits; Origin 2027 still
        # links X both ways when one is edited (checked by script).
        parent_bars = [s for s in series if s["axes"] == axes[0]["id"]]
        child_series = [s for s in series if s["axes"] == axes[-1]["id"]]
        child_bars = {s["id"] for s in child_series if "indexed_stack" in s}
        tops = [
            s["bar_anchor"]["series"]
            for s in child_series
            if "bar_anchor" in s and s["kind"] == "line"
        ]
        stacked_overlays = (
            endpoints == {b"X1", b"X2"}
            and len(axes) == 2
            and parent_bars
            and all("indexed_stack" in s for s in parent_bars)
            and child_bars
            and set(tops) == child_bars
            and len(child_series) == len(tops) + len(child_bars)
        )
        grouped_rows = (
            len(axes) == 2
            and len(series) == 2
            and all(s.get("grouped_intervals", {}).get("group_column") for s in series)
            and series[0]["y"] == series[1]["y"]
            and series[0]["grouped_intervals"]["group_column"]
            == series[1]["grouped_intervals"]["group_column"]
            and formulas == {b"X1": b"*", b"Y1": b"Y1", b"Y2": b"Y2"}
        )
        dial_overlay = (
            endpoints == set()
            and len(axes) == 2
            and "angle_scale" in axes[1].get("polar", {})
            and parent_bars
            and all(s["kind"] == "pie" for s in parent_bars)
        )
        if dial_overlay and "radial_grid" in axes[1]["polar"]:
            # Copy Page draws both axes before the sectors; the pointer stays above them.
            owner = "axes:" + axes[1]["id"]
            slot = next(entry["node"] for entry in entries if entry["object"] == owner)
            frame = next(node for node in root if node.get("id") == slot)
            sector_slots = {s["node"] for s in parent_bars}
            root.remove(frame)
            root.insert(
                next(i for i, node in enumerate(root) if node.get("id") in sector_slots), frame
            )
        if (
            child_series
            and not shared_x
            and translated is None
            and not grouped_rows
            and not (
                endpoints == set()
                and child_series
                and all(
                    s.get("sample_histogram", {}).get("normalization") == "count"
                    for s in child_series
                )
            )
            and not (endpoints == set() and "depth_projection" in axes[0] and len(axes) == 2)
            and not dial_overlay
            and not stacked_overlays
            and not (all("indexed_stack" in item for item in series) and endpoints == set())
        ):
            raise opju.OriginFormatError("Linked graph layers require native axis-link semantics")
    links_of_axes, locked = ([], [])
    if not view:
        links_of_axes, locked = _axis_links(raw, page, bounds, layers)
    if locked:
        diagnostics.add("axis_format")
    if view:
        diagnostics.add("native_range_controls")
    return bound_page(
        root,
        engine,
        axes,
        series,
        {"columns": columns},
        entries,
        edits,
        diagnostics,
        legends=legends,
        texts=texts,
        tables=tables,
        column_views={k: v for k, v in views.items() if v["column"] in columns},
        column_differences=differences,
        column_metadata=column_metadata,
        range_views=[view] if view else None,
        translated_range=translated,
        shared_x_ranges=[[ax["id"] for ax in axes]] if shared_x else None,
        axis_links=links_of_axes,
        locked_ranges=locked,
        frame_links=_frame_links(raw, bounds, layers, series, texts) if not view else [],
    )


def bound_page(
    root, engine, axes, series, dataset, entries, edits, diagnostics, *, legends=(), **sections
):
    """Bind both individual layers and composite pages to the SVG we actually emit."""
    source = ET.tostring(root, encoding="utf-8")
    digest = scene_inventory(source)["scene_digest"]
    model = chartmodel.create_model(
        metric_compatible_fonts=True,
        default_fontfamily=origintext.INHERITED_FAMILY,
        axes=axes,
        series=series,
        dataset=dataset,
        scene_digest=digest,
        engine=engine,
        **{name: value for name, value in sections.items() if value},
    )
    binding = dict(model_rev=model["rev"], scene_digest=digest, entries=entries)
    if legends:
        binding["legend"] = legends
    chartmodel.validate_binding(binding, model)
    return source, {"model": model, "binding": binding}, edits, sorted(set(diagnostics))


def plan_edits(
    raw,
    layers,
    scaffold,
    baseline,
    edits,
    *,
    hot_manifest,
    original_manifest,
    hot_axes,
    image_palettes=None,
    grouped_series_gids=None,
    text_data_positions=None,
    title_offsets=None,
    worksheet_changes,
    columns,
    plan,
    bare,
):
    """Resolve every layer against the original offsets before assembling the file once."""
    changes = dict(worksheet_changes or {})
    slots = {}
    remaining = {patch["gid"] for patch in edits}
    as_characters = origintext.AS_CHARACTERS.get()
    literal = origintext.LITERAL_FORMULAS.get()
    # Every layer is asked before refusing, so one attempt names them all.
    unwritten, refusals = [], []
    for layer in layers:
        prefix, layout = layer["prefix"], layer["layout"]
        owners = {global_gid: local_gid for local_gid, global_gid in layer["owners"].items()}
        axis_id = prefix + "axis"

        def belongs(key):
            return key in owners or key.partition(".")[0] in owners

        def local(key):
            return _remap_gid(key, owners)

        def local_items(items):
            return [{**item, "gid": local(item["gid"])} for item in items if belongs(item["gid"])]

        def manifest(source):
            return {"elements": local_items(source["elements"])} if source is not None else None

        def local_role(role):
            kind, name = role.split(":")
            if kind == "axes" and name.startswith("colorbar_" + prefix):
                return "axes:colorbar_" + name.removeprefix("colorbar_" + prefix)
            return kind + ":" + name.removeprefix(prefix)

        roles = {
            local_role(role): {"primary_gid": local(info["primary_gid"])}
            for role, info in scaffold["roles"].items()
            if belongs(info["primary_gid"])
        }
        gid_roles = {
            local(key): local_role(role)
            for key, role in scaffold["gid_roles"].items()
            if belongs(key)
        }
        facts = dict(scaffold["facts"]["axes"][axis_id])
        if "identity_line_gid" in facts:
            facts["identity_line_gid"] = local(facts["identity_line_gid"])
        if "power_guide_gids" in facts:
            facts["power_guide_gids"] = [local(gid) for gid in facts["power_guide_gids"]]
        if "panel_strip_gids" in hot_axes[axis_id]:
            facts["panel_strip_gids"] = [
                local(gid) for gid in hot_axes[axis_id]["panel_strip_gids"]
            ]
        for key in ("mean_line_gids", "bound_guide_gids"):
            if key in facts:
                facts[key] = {dim: local(gid) for dim, gid in facts[key].items()}
        if "x_span_gids" in facts:
            facts["x_span_gids"] = [local(gid) for gid in facts["x_span_gids"]]
        if "mean_marker_gids" in facts:
            facts["mean_marker_gids"] = [local(gid) for gid in facts["mean_marker_gids"]]
        if "linked_frame_gid" in facts:
            facts["linked_frame_gid"] = local(facts["linked_frame_gid"])
        current = local_items(edits)
        remaining.difference_update(p["gid"] for p in edits if belongs(p["gid"]))
        cfg = layer["axis"]
        written = set()
        try:
            with (
                origintext.writing_as_characters(local(g) for g in as_characters if belongs(g)),
                origintext.writing_formulas_literally(local(g) for g in literal if belongs(g)),
            ):
                part, group_slots = plan(
                    raw,
                    layer["fields"],
                    {
                        "roles": roles,
                        "gid_roles": gid_roles,
                        "facts": facts,
                        "manifest": manifest(scaffold["manifest"]),
                    },
                    local_items(baseline),
                    current,
                    columns=columns,
                    bare=written,
                    image_palettes={
                        name.removeprefix(prefix): spec
                        for name, spec in (image_palettes or {}).items()
                        if name.startswith(prefix)
                    },
                    title_offsets=title_offsets,
                    text_data_positions={
                        name.removeprefix(prefix): point
                        for name, point in (text_data_positions or {}).items()
                        if name.startswith(prefix)
                    },
                    grouped_series_gids={
                        local_role(role): [local(key) for key in keys]
                        for role, keys in (grouped_series_gids or {}).items()
                        if keys and all(belongs(key) for key in keys)
                    },
                    legend_box=layout.get("legend"),
                    masked_objects=layout.get("masked_objects"),
                    shared_worksheet_changed=bool(worksheet_changes),
                    y_stack=layout.get("y_stack"),
                    grid_frames=layout.get("grid_frames"),
                    grid_scale=layout.get("grid_scale", 1),
                    axis_frames=layout.get("axis_frames", ()),
                    divisor_records=layout.get("divisor_records"),
                    tick_mark_frames=layout.get("tick_mark_frames"),
                    cartesian=layout.get("cartesian"),
                    unshared_tick_styles=layout.get("unshared_tick_styles", ()),
                    auto_minor_ticks=cfg.get("minor_tick_length_ratio", {}),
                    hot_tick_marks=hot_axes[axis_id]["tick_marks"],
                    x_at_y_min=cfg.get("x_axis_at_y_min", False),
                    y_at_x_min=cfg.get("y_axis_at_x_min", False),
                    decimal_axes=cfg.get("decimal_exponents", {}),
                    original_manifest=manifest(original_manifest),
                    hot_manifest=manifest(hot_manifest),
                    source_spine_styles=layout.get("source_spine_styles"),
                    axis_line_edges=layout.get("axis_line_edges"),
                )
        except opju.OriginFormatError as exc:
            if not getattr(exc, "items", ()):
                raise
            refusals.append(exc)
            unwritten += [(_remap_gid(gid, layer["owners"]), prop) for gid, prop in exc.items]
            continue
        bare.update(_remap_gid(gid, layer["owners"]) for gid in written)
        for mapping, additions in ((changes, part), (slots, group_slots)):
            if any(key in mapping and mapping[key] != value for key, value in additions.items()):
                raise opju.OriginFormatError("Conflicting edits to the same native record")
            mapping.update(additions)
    if unwritten:
        gid, prop = unwritten[0]
        raise opju.not_written(
            f"Native save is not available for {gid}.{prop}",
            *unwritten,
            reason=refusals[0].reason,
        )
    if remaining:
        raise opju.OriginFormatError("Native save is not available for " + min(remaining))
    return changes, slots
