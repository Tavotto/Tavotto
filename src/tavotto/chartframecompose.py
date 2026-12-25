"""Derived computed frame composition. No source execution or geometry guessing."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from tavotto.engine import chartframe
from tavotto.rendercore import svgir
from tavotto.svgcoord import apply, compose, invert, node_matrix

NS = "{http://www.w3.org/2000/svg}"


def freeze_source_presentation(root, resolver):
    """Pin winners on the derived original tree; preserve use-instance inheritance."""
    source_nodes = set(root.iter())
    parents = {c: p for p in root.iter() for c in p}
    rows = {}

    def walk(node, parent):
        style = resolver._style(node, parent)
        rows[node] = (resolver.cascade_declarations(node), style)
        for child in node:
            walk(child, style)

    walk(root, svgir._DEFAULT)

    def definition(node):
        while node is not None:
            if node.tag in {NS + "defs", NS + "symbol"}:
                return True
            node = parents.get(node)
        return False

    for node, (own, computed) in rows.items():
        if node.tag == NS + "style":
            node.text = ""
            continue
        declarations = {}
        for key, value in own.items():
            if key.startswith("{") or (node is root and key == "overflow"):
                continue
            if value == "inherit" and key not in svgir._INHERITED and not definition(node):
                value = computed.get(key, "initial")
            declarations[key] = value
        node.set(
            "style", ";".join(f"{key}:{value} !important" for key, value in declarations.items())
        )
    return source_nodes


def envelope(scene, source_nodes, raw_frame, *, source_size, source_mapping, source_view_box):
    """Original source viewport is retained; only generated furniture uses F."""
    frame = chartframe.validate_frame(raw_frame)
    if any(abs(a - b) > 1e-7 for a, b in zip(frame["source_viewport_pt"], source_size)):
        raise ValueError("computed frame source viewport mismatch")
    left, top, width, height = frame["rect_pt"]
    marker_value = " ".join(map(str, frame["rect_pt"]))
    # 单次遍历收集 id 索引、父指针表与原生视口标记，避免递归保护阶段反复整树扫描。
    ids: set[str] = set()
    id_map: dict[str, ET.Element] = {}
    parent_map: dict[ET.Element, ET.Element] = {}
    native_nodes: list[ET.Element] = []
    for node in scene.iter():
        eid = node.attrib.get("id")
        if eid:
            ids.add(eid)
        if eid is not None and eid not in id_map:
            id_map[eid] = node
        if "data-tavotto-native-viewport-pt" in node.attrib:
            node.set(chartframe.MARKER, marker_value)
            native_nodes.append(node)
        for child in node:
            parent_map[child] = node
    # 自底向上标记含原生节点的全部祖先，O(N) 替代每层递归里的整子树扫描。
    has_native: set[ET.Element] = set()
    for node in native_nodes:
        cur: ET.Element | None = node
        while cur is not None and cur not in has_native:
            has_native.add(cur)
            cur = parent_map.get(cur)
    serial = 0

    def new_id():
        nonlocal serial
        while True:
            value = f"tavotto_frame_clip_{serial}"
            serial += 1
            if value not in ids:
                ids.add(value)
                return value

    defs = ET.SubElement(scene, NS + "defs")
    sw, sh = source_size
    corners = ((0, 0), (sw, 0), (sw, sh), (0, sh))
    skip_tags = {NS + "defs", NS + "style", NS + "metadata", NS + "title", NS + "desc"}

    def protect(parent):
        clip_d: str | None = None
        for i in range(len(parent)):
            child = parent[i]
            if child.tag in skip_tags:
                continue
            if child not in source_nodes:
                continue
            if child in has_native:
                protect(child)
                continue
            if clip_d is None:
                # 同一父节点下所有被保护子节点共用同一个局部→pt 逆变换与视口裁剪路径。
                local_to_pt = compose(
                    node_matrix(scene, parent.get("id"), parent_map=parent_map, id_map=id_map),
                    source_mapping,
                )
                inverse = invert(local_to_pt)
                points = [apply(inverse, x, y) for x, y in corners]
                clip_d = "M " + " L ".join(f"{x} {y}" for x, y in points) + " Z"
            clip_id = new_id()
            cp = ET.SubElement(defs, NS + "clipPath", {"id": clip_id})
            ET.SubElement(cp, NS + "path", {"d": clip_d})
            wrapper = ET.Element(NS + "g", {"clip-path": f"url(#{clip_id})"})
            wrapper.append(child)
            parent[i] = wrapper

    protect(scene)
    # Retain the original root viewport/percent basis and inherited context.
    scene.set("x", "0")
    scene.set("y", "0")
    scene.set("width", str(source_size[0]))
    scene.set("height", str(source_size[1]))
    if "viewBox" not in scene.attrib:
        # A standalone SVG without viewBox uses CSS px (96/in), not physical
        # pt. Keep the original resolver's implicit viewport when nesting it.
        scene.set("viewBox", " ".join(map(str, source_view_box)))
    scene.set("overflow", "visible")
    outer = ET.Element(
        NS + "svg",
        {
            "width": f"{width}pt",
            "height": f"{height}pt",
            "viewBox": f"{left} {top} {width} {height}",
            "preserveAspectRatio": "none",
        },
    )
    mirror = scene.attrib.pop("data-tavotto-svg-targets", None)
    if mirror is not None:
        outer.set("data-tavotto-svg-targets", mirror)
    outer.append(scene)
    return outer
