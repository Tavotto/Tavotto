"""场景组合：把脚手架片段接进原场景（ADR 0182，SG07 父侧）。

输入是**已经核对过身份**的事实：原场景字节、chartmodel 校验过的模型与绑定、
worker 脚手架的片段。组合规则（SG01 实验三的契约）：

- 绑定的**系列节点**：原元素整个替换为片段里对应的系列组；
- 绑定的**轴区域节点**（``axes:ax1`` 的多个节点）：从场景移除，由片段的
  axis 子树替代（普通 SVG 的手绘刻度/框线随区域退役——确认预览里已列出）；
- 其余一切节点逐字节保留；被外部引用的 defs 先**上提**到根 defs（跨区域
  def 生命周期，实验三事实 2）；
- 片段内 id 全部加后缀隔离；片段引用的根级 defs（matplotlib 3.11 把 clipPath
  放在 ``<svg>`` 末尾）随迁并同样加后缀。
"""

from __future__ import annotations

import copy
import json
import math
import re
import xml.etree.ElementTree as ET
from collections import Counter
from itertools import groupby

SVG_NS = "http://www.w3.org/2000/svg"
NS = {"s": SVG_NS}
_NATIVE_VIEWPORT_PT_ATTR = "data-tavotto-native-viewport-pt"
_NATIVE_TARGETS_ATTR = "data-tavotto-svg-targets"
_URL_REF_RE = re.compile(r"url\(#([^)]+)\)")

# 序列化的前缀注册（缺省时 ElementTree 会写成 ns0:/ns1:，浏览器能吃但难看且
# 与原场景字节形态漂移）。matplotlib 场景还会带 dc/rdf/creativecommons/xlink。
for _prefix, _uri in (
    ("", SVG_NS),
    ("xlink", "http://www.w3.org/1999/xlink"),
    ("dc", "http://purl.org/dc/elements/1.1/"),
    ("rdf", "http://www.w3.org/1999/02/22-rdf-syntax-ns#"),
    ("cc", "http://creativecommons.org/ns#"),
):
    ET.register_namespace(_prefix, _uri)


class ComposeError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


#: 原生合成给每个包装层写 `initial` 的继承属性。固定为 1.0.3 的写法：它逐字进了导出图表
#: SVG 的可见图摘要，多一项少一项，用户已经导出的文件就打不开。`svgir._INHERITED` 再加属性时
#: 不会自动进这里（`tests/test_chart_bundle_first_release.py` 会要求表态）。
_WRAPPER_RESET = (
    "alignment-baseline",
    "clip-rule",
    "color",
    "dominant-baseline",
    "fill",
    "fill-opacity",
    "fill-rule",
    "font-family",
    "font-size",
    "font-style",
    "font-weight",
    "stroke",
    "stroke-dasharray",
    "stroke-dashoffset",
    "stroke-linecap",
    "stroke-linejoin",
    "stroke-miterlimit",
    "stroke-opacity",
    "stroke-width",
    "text-anchor",
)
_COLOR_INTERPOLATION = re.compile(r"color-interpolation(?!-)")


def _wrapper_reset(scene: ET.Element) -> str:
    """原场景自己声明了 `color-interpolation` 时才复位它，免得内层渐变继承到外层的色彩空间。"""
    declared = any(
        _COLOR_INTERPOLATION.search(" ".join((*node.attrib, node.get("style", ""))))
        or (node.tag == f"{{{SVG_NS}}}style" and _COLOR_INTERPOLATION.search(node.text or ""))
        for node in scene.iter()
    )
    extra = ("color-interpolation",) if declared else ()
    return ";".join(f"{key}:initial" for key in sorted(_WRAPPER_RESET + extra))


def _suffix_ids(el: ET.Element, suffix: str) -> None:
    """id 与内部引用统一加后缀（嫁接片段不能与原场景撞 id）。"""
    for e in el.iter():
        if "id" in e.attrib:
            e.attrib["id"] = e.attrib["id"] + suffix
        for k, v in list(e.attrib.items()):
            if "url(#" in v:
                e.attrib[k] = _URL_REF_RE.sub(lambda m: f"url(#{m.group(1)}{suffix})", v)
            elif k.endswith("href") and v.startswith("#"):
                e.attrib[k] = "#" + v[1:] + suffix


def _owned_roots(node: ET.Element, ids: set[str]):
    """Topmost matching nodes, in draw order, without duplicating nested members."""
    if node.get("id") in ids:
        yield node
        return
    for child in node:
        yield from _owned_roots(child, ids)


def _index_subtree_parents(
    parent_map: dict[ET.Element, ET.Element],
    parent: ET.Element,
    child: ET.Element,
) -> None:
    """新挂入子树时补录父指针，保持 parent_map 与 DOM 同步。"""
    parent_map[child] = parent
    for node in child.iter():
        for sub in node:
            parent_map[sub] = node


def _drop_subtree_parents(
    parent_map: dict[ET.Element, ET.Element],
    node: ET.Element,
) -> None:
    """移除子树时清理其父指针，避免悬空项干扰后续查询。"""
    for sub in node.iter():
        parent_map.pop(sub, None)


def _parent_of(
    root: ET.Element,
    node: ET.Element,
    parent_map: dict[ET.Element, ET.Element] | None = None,
) -> ET.Element:
    if parent_map is not None:
        return parent_map[node]
    return next(p for p in root.iter() if any(c is node for c in p))


def _ancestors(
    root: ET.Element,
    node: ET.Element,
    parent_map: dict[ET.Element, ET.Element] | None = None,
):
    """node 的祖先链（ElementTree 无父指针，优先查父指针表）。"""
    parents = parent_map if parent_map is not None else {c: p for p in root.iter() for c in p}
    child = node
    while True:
        parent = parents.get(child)
        if parent is None:
            return
        yield parent
        child = parent


def _retint(el: ET.Element, color: str) -> None:
    """把手柄子树的描边/填充改为模型色（图例与系列同源的第一步）。"""
    for node in (el, *el.iter()):
        if node.attrib.get("stroke") not in (None, "none", ""):
            node.attrib["stroke"] = color
        if node.attrib.get("fill") not in (None, "none", ""):
            node.attrib["fill"] = color
        style = node.attrib.get("style", "")
        if style:
            style = re.sub(r"stroke:\s*[^;]+", f"stroke: {color}", style)
            style = re.sub(r"fill:\s*[^;]+", f"fill: {color}", style)
            node.attrib["style"] = style


def _find_by_id(root: ET.Element, node_id: str) -> ET.Element | None:
    return next((el for el in root.iter() if el.attrib.get("id") == node_id), None)


def _referenced_ids(el: ET.Element) -> set[str]:
    refs: set[str] = set()
    for e in el.iter():
        refs |= _refs_of(e)
    return refs


def _refs_of(e: ET.Element) -> set[str]:
    refs: set[str] = set()
    for k, v in e.attrib.items():
        if k.endswith("href") and v.startswith("#"):
            refs.add(v[1:])
        elif "url(#" in v:
            m = _URL_REF_RE.search(v)
            if m:
                refs.add(m.group(1))
    return refs


def _count_refs(root: ET.Element) -> Counter[str]:
    """统计整棵树内每个引用目标被多少个节点引用（按节点去重计数）。"""
    counts: Counter[str] = Counter()
    for node in root.iter():
        for ref in _refs_of(node):
            counts[ref] += 1
    return counts


def _adjust_refs(ref_counts: Counter[str], subtree: ET.Element, delta: int) -> None:
    """DOM 增删子树时增量维护引用计数，避免多次整树扫描。"""
    for node in subtree.iter():
        for ref in _refs_of(node):
            ref_counts[ref] += delta


def _has_id_defs(target: ET.Element) -> bool:
    return any(child.get("id") for defs in target.iter(f"{{{SVG_NS}}}defs") for child in defs)


def _hoist_external_defs(
    root,
    target,
    root_defs,
    *,
    ref_counts: Counter[str] | None = None,
    parent_map: dict[ET.Element, ET.Element] | None = None,
):
    """Preserve definitions used outside the subtree being replaced."""
    definitions = [
        child for defs in target.iter(f"{{{SVG_NS}}}defs") for child in defs if child.get("id")
    ]
    if not definitions:
        return
    if ref_counts is None:
        inside = set(target.iter())
        outside = {ref for node in root.iter() if node not in inside for ref in _refs_of(node)}
        hoisted = [copy.deepcopy(child) for child in definitions if child.get("id") in outside]
    else:
        inside_counts = _count_refs(target)
        hoisted = [
            copy.deepcopy(child)
            for child in definitions
            if ref_counts[child.get("id")] > inside_counts[child.get("id")]
        ]
    if not hoisted:
        return
    root_defs.extend(hoisted)
    if ref_counts is not None:
        for child in hoisted:
            _adjust_refs(ref_counts, child, 1)
    if parent_map is not None:
        for child in hoisted:
            _index_subtree_parents(parent_map, root_defs, child)


def compose_scene(
    scene_bytes: bytes,
    binding: dict,
    fragment_bytes: bytes,
    model: dict | None = None,
    origin: tuple[float, float] = (0.0, 0.0),
) -> bytes:
    """按绑定把片段接进场景；返回编辑后的场景字节（原字节不动）。

    合同（R01/R02）：
    - 片段里每个语义对象带 ``tv-*`` 角色标记（脚手架经 matplotlib gid 写成
      SVG id）：``tv-series-<id>[-N]`` / ``tv-axes-<id>`` / ``tv-axesbg-<id>`` /
      ``tv-colorbar-<id>``。组合**按角色**取完整产物，不按 line2d_ 前缀或
      遍历序号猜。
    - 绑定引用经 `svgscene.build_node_index` 解析（与 inventory 同一 id 规则），
      无 XML id 的节点可稳定选中（B5）。
    - 系列数据节点 → 角色成员的包装组；``cbar_node`` → 色条子树整体接管（B4）；
      轴区域节点（axes_nodes）退役后接入片段轴家具（刻度/标注/网格，B1）。
    - 被外部引用的 defs 先上提到根 defs；片段根级 defs 随迁并加后缀隔离。
    """
    from tavotto.rendercore.svgcheck import parse_svg, strip_matplotlib_doctype
    from tavotto.svgcoord import (
        build_parent_map,
        compose as sc_compose,
        invert as sc_invert,
        matrix_attr,
        parse_transform,
    )
    from tavotto.svgscene import build_node_index

    if isinstance(scene_bytes, str):
        scene_bytes = scene_bytes.encode("utf-8")
    if isinstance(fragment_bytes, str):
        fragment_bytes = fragment_bytes.encode("utf-8")
    edited = parse_svg(strip_matplotlib_doctype(scene_bytes))
    frag_root = parse_svg(strip_matplotlib_doctype(fragment_bytes))

    model_series = {f"series:{sr['id']}": sr for sr in (model or {}).get("series", [])}
    frag_axes: dict[str, ET.Element] = {}
    frag_series: dict[str, list[ET.Element]] = {}
    frag_colorbar: dict[str, ET.Element] = {}
    for el in frag_root.iter():
        eid = el.get("id") or ""
        if eid.startswith("tv-axes-"):
            frag_axes.setdefault(eid[len("tv-axes-") :], el)
        elif eid.startswith("tv-series-"):
            sid = eid[len("tv-series-") :].split("-")[0]
            frag_series.setdefault(sid, []).append(el)
        elif eid.startswith("tv-colorbar-"):
            frag_colorbar.setdefault(eid[len("tv-colorbar-") :], el)

    axes_nodes_by_id = {}
    for ax in model["axes"]:
        node = frag_axes.get(ax["id"])
        if node is None:
            raise ComposeError("compose_fragment_invalid", "fragment has no role-marked axes")
        axes_nodes_by_id[ax["id"]] = node

    def _is_role_subtree(el: ET.Element) -> bool:
        """子树内含任何 tv-series/tv-colorbar 成员（无 id 的裁剪组也算）。"""
        return any(
            (e.get("id") or "").startswith(("tv-series-", "tv-colorbar-")) for e in el.iter()
        )

    node_index = build_node_index(edited)
    parent_map = build_parent_map(edited)
    root_defs = edited.find("s:defs", NS)
    if root_defs is None:
        root_defs = ET.SubElement(edited, f"{{{SVG_NS}}}defs")
        parent_map[root_defs] = edited

    hoist_refs: Counter[str] | None = None

    def hoist_external_defs(target: ET.Element) -> None:
        """被「区域外」引用的 defs 上提到根 defs（图例引用系列组 marker 等）。"""
        nonlocal hoist_refs
        if hoist_refs is None:
            if not _has_id_defs(target):
                return
            hoist_refs = _count_refs(edited)
        _hoist_external_defs(
            edited, target, root_defs, ref_counts=hoist_refs, parent_map=parent_map
        )

    def replace_child(par: ET.Element, idx: int, old: ET.Element, new: ET.Element) -> None:
        par[idx] = new
        _drop_subtree_parents(parent_map, old)
        _index_subtree_parents(parent_map, par, new)
        if hoist_refs is not None:
            _adjust_refs(hoist_refs, old, -1)
            _adjust_refs(hoist_refs, new, 1)

    def remove_child(par: ET.Element, old: ET.Element) -> None:
        par.remove(old)
        _drop_subtree_parents(parent_map, old)
        if hoist_refs is not None:
            _adjust_refs(hoist_refs, old, -1)

    def resolve_target(node_id: str) -> tuple[ET.Element, ET.Element, int]:
        target = node_index.get(node_id)
        if target is None:
            raise ComposeError("compose_node_missing", f"bound node {node_id!r} not in scene")
        par = _parent_of(edited, target, parent_map)
        return target, par, list(par).index(target)

    def parent_space_transform(target: ET.Element) -> str | None:
        """片段全局坐标 → 被替换节点**父空间**的变换（N2）。

        片段成员坐标 = 场景用户空间（origin 平移后）。插入点在 target 的父节点，
        该处的祖先变换 A 会再作用一次；wrapper 需带 T = A⁻¹ ∘ Translate(origin)，
        使 A · T · C = origin + C（与未受父变换时一致）。
        """
        chain: list[ET.Element] = []
        node: ET.Element | None = target
        while node is not None and node is not edited:
            chain.append(node)
            node = _parent_of(edited, node, parent_map)
        if chain and chain[-1] is not edited:
            chain.append(edited)
        m = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        # chain = target → … → edited。被替换的 target 自身不在存活父链里：
        # 它的 transform 随节点一起删除，不能参与逆变换（否则会把已不存在的
        # 变换再补偿一次）。只用 target 的父到 edited 之前这一段。
        for el in reversed(chain[1:-1]):
            tr = el.attrib.get("transform")
            if tr:
                m = sc_compose(m, parse_transform(tr))
        # 行向量序：世界 = C · T · A（父变换在文档结构里自动再作用一次）。
        # 要 world = C · O（O = translate(origin)）⇒ T = O · A⁻¹。
        o = (1.0, 0.0, 0.0, 1.0, origin[0], origin[1])
        try:
            t = sc_compose(o, sc_invert(m))
        except ValueError:
            return None
        if t == (1.0, 0.0, 0.0, 1.0, 0.0, 0.0):
            return None
        return matrix_attr(t)

    suffix = "__c1"
    series_bindings = [e for e in binding["entries"] if e["object"].startswith("series:")]
    axes_nodes = {
        e["node"]: e["object"].split(":", 1)[1]
        for e in binding["entries"]
        if e["object"].startswith("axes:")
    }

    series_wrappers = {}
    consumed_axes_nodes: set[str] = set()
    for entry in series_bindings:
        series_def = model_series.get(entry["object"]) or {}
        sid = entry["object"].split(":", 1)[1]
        target, par, idx = resolve_target(entry["node"])
        if entry["node"] != series_def.get("node"):
            # 非数据节点：色条区域接管，或图例手柄同步
            if series_def.get("kind") == "image" and entry["node"] == series_def.get("cbar_node"):
                cbar = frag_colorbar.get(sid)
                if cbar is None:
                    raise ComposeError(
                        "compose_fragment_invalid", "fragment has no colorbar for the image"
                    )
                frag_sub = copy.deepcopy(cbar)
                _suffix_ids(frag_sub, suffix)
                replace_child(par, idx, target, frag_sub)
                consumed_axes_nodes.add(entry["node"])
                continue
            ancestor_ids = {a.get("id", "") for a in _ancestors(edited, target, parent_map)}
            if not any(a.startswith("legend_") for a in ancestor_ids):
                raise ComposeError(
                    "compose_node_role_unknown",
                    f"node {entry['node']!r} is neither the data node, the colorbar region "
                    "nor a legend handle",
                )
            style = series_def.get("style") or {}
            color = style.get("color") or style.get("facecolor")
            if color:
                _retint(target, str(color))
            continue
        members = frag_series.get(sid)
        if not members:
            raise ComposeError(
                "compose_fragment_invalid", f"fragment has no members for series {sid!r}"
            )
        hoist_external_defs(target)
        wrapper = ET.Element(f"{{{SVG_NS}}}g", {"data-tavotto": f"series:{sid}"})
        # 片段坐标相对 viewBox 原点且插在父空间：T = A⁻¹ ∘ Translate(origin)（N1/N2）
        wrapper_t = parent_space_transform(target)
        if wrapper_t:
            wrapper.set("transform", wrapper_t)
        for member in members:
            piece = copy.deepcopy(member)
            _suffix_ids(piece, suffix)
            wrapper.append(piece)
        replace_child(par, idx, target, wrapper)
        series_wrappers[wrapper] = series_def["axes"]

    # 轴区域节点：色条区域由片段新色条整体接管，其余退役；片段轴家具插到第一个系列位
    cbar_sid_by_node = {
        sr["cbar_node"]: sr["id"] for sr in (model or {}).get("series", []) if sr.get("cbar_node")
    }
    retired_axes = {}
    for node_id in axes_nodes:
        if node_id in consumed_axes_nodes:
            continue
        target, par, idx = resolve_target(node_id)
        sid = cbar_sid_by_node.get(node_id)
        if sid is not None:
            cbar = frag_colorbar.get(sid)
            if cbar is None:
                raise ComposeError(
                    "compose_fragment_invalid", "fragment has no colorbar for the image"
                )
            hoist_external_defs(target)
            frag_sub = copy.deepcopy(cbar)
            _suffix_ids(frag_sub, suffix)
            cbar_t = parent_space_transform(target)
            if cbar_t:
                wrapper = ET.Element(f"{{{SVG_NS}}}g", {"transform": cbar_t})
                wrapper.append(frag_sub)
                frag_sub = wrapper
            replace_child(par, idx, target, frag_sub)
            continue
        hoist_external_defs(target)
        remove_child(par, target)
        retired_axes[axes_nodes[node_id]] = None
    first_anchor_by_axes: dict[str, ET.Element] = {}
    if retired_axes:
        # 一次遍历确定每个退役轴最早绘制的系列包装组作为锚点。
        for el in edited.iter():
            ax_id = series_wrappers.get(el)
            if ax_id is not None and ax_id not in first_anchor_by_axes:
                first_anchor_by_axes[ax_id] = el
    for axes_id in retired_axes:
        # 删除旧轴会改变所有后续序号；以最终树里最早绘制的系列对象为锚点，
        # 而不是复用删除前的下标或依赖绑定列表的排列。
        anchor = first_anchor_by_axes.get(axes_id)
        if anchor is None:
            raise ComposeError("compose_fragment_invalid", "axis regions contain the series")
        insert_parent = _parent_of(edited, anchor, parent_map)
        insert_index = list(insert_parent).index(anchor)
        furniture_group = ET.Element(f"{{{SVG_NS}}}g", {"data-tavotto": f"axes:{axes_id}"})
        furniture_t = parent_space_transform(anchor)
        if furniture_t:
            furniture_group.set("transform", furniture_t)
        for furniture in axes_nodes_by_id[axes_id]:
            if (furniture.get("id") or "").startswith("tv-axesbg-") or _is_role_subtree(furniture):
                continue
            piece = copy.deepcopy(furniture)
            _suffix_ids(piece, suffix)
            furniture_group.append(piece)
        insert_parent.insert(insert_index, furniture_group)
        _index_subtree_parents(parent_map, insert_parent, furniture_group)

    # 片段根级 defs 随迁（clipPath 等，含系列/轴家具的引用目标）
    for sc_defs in frag_root.findall("s:defs", NS):
        for child in sc_defs:
            cc = copy.deepcopy(child)
            _suffix_ids(cc, suffix)
            root_defs.append(cc)

    body = ET.tostring(edited, encoding="unicode")
    header = '<?xml version="1.0" encoding="utf-8" standalone="no"?>\n'
    return (header + body).encode("utf-8")


def _intersection(a, b):
    x, y = max(a[0], b[0]), max(a[1], b[1])
    return [
        x,
        y,
        max(0.0, min(a[0] + a[2], b[0] + b[2]) - x),
        max(0.0, min(a[1] + a[3], b[1] + b[3]) - y),
    ]


def _native_context(
    root,
    parent,
    resolver,
    size,
    *,
    parent_map: dict[ET.Element, ET.Element] | None = None,
    id_map: dict[str, ET.Element] | None = None,
):
    """只消费现有 SVGIR 样式/clip 与 svgcoord CTM，不重测原生文字或路径。"""
    from tavotto.rendercore import ir, svgir
    from tavotto.svgcoord import apply, compose, node_matrix

    chain = [parent, *_ancestors(root, parent, parent_map)]
    # Keep the actual ancestor mask independent of the page boundary. A mask
    # can crop one side while a label still runs off the page on another.
    opacity, clip, limits = 1.0, None, []
    style = svgir._DEFAULT
    for owner in reversed(chain):
        style = resolver._style(owner, style)
        opacity *= min(1.0, max(0.0, svgir._length(style.get("opacity", "1"), percent=1)))
        if style.get("display") == "none":
            limits.append("native_context_hidden")
        for name in ("mask", "filter"):
            if style.get(name, "none") != "none":
                limits.append("native_context_" + name)
        value = style.get("clip-path", "none")
        if value == "none":
            continue
        try:
            path = resolver._clip(value)
        except svgir.SVGIRError:
            limits.append("native_clip_unrepresented")
            continue
        if not isinstance(path, ir.Path):
            limits.append("native_clip_union")
            continue
        matrix = compose(
            node_matrix(root, owner.get("id"), parent_map=parent_map, id_map=id_map),
            resolver.root_map,
        )
        vertices = [
            tuple(round(v, 9) for v in apply(matrix, *seg[1:]))
            for seg in path.segments
            if seg[0] in ("M", "L")
        ]
        x = sorted({round(p[0], 9) for p in vertices})
        y = sorted({round(p[1], 9) for p in vertices})
        if (
            len(vertices) != 4
            or len(x) != 2
            or len(y) != 2
            or any(seg[0] not in ("M", "L", "Z") for seg in path.segments)
            or set(vertices) != {(px, py) for px in x for py in y}
        ):
            limits.append("native_clip_nonrectangular")
            continue
        rect = [x[0] / size[0], y[0] / size[1], (x[1] - x[0]) / size[0], (y[1] - y[0]) / size[1]]
        clip = _intersection(clip, rect) if clip is not None else rect
    if opacity == 0 or style.get("visibility") in ("hidden", "collapse"):
        limits.append("native_context_hidden")
    return opacity, clip, sorted(set(limits))


def _apply_native_context(
    elements,
    placement,
    ancestor_clip,
    ranks,
    roles,
    *,
    hidden_axes=False,
    paint_members=None,
    ordered_markers=False,
):
    """原生分数已是最终物理分数，只补实际保留的祖先绘制上下文。"""
    viewport = [0.0, 0.0, 1.0, 1.0]
    clip, opacity = placement["clip"], placement["opacity"]
    clipped = clip != viewport
    for element in elements:
        gid = element["gid"]
        native_clip = element.get("clip_bbox")
        if hidden_axes or (native_clip is not None and min(native_clip[2:]) <= 0):
            # A hidden axes or an empty native clip paints no hit geometry.
            # Keep the individual artist's visibility and worksheet binding.
            element["geometry"] = {
                "kind": "multi_path",
                "paths": [],
                "fill": False,
                "stroke": False,
            }
        geom = element.get("geometry")
        if geom is None and clipped:
            # 原生 bbox 就是文字/图例的既有命中权威，不能另猜 DOM 文字几何；
            # 保留原 bbox 用于布局，仅给它同等的矩形命中形状以表达祖先裁剪。
            x, y, w, h = element["bbox"]
            geom = {
                "kind": "path",
                "fill": True,
                "stroke": False,
                "paths": [
                    {"points": [[x, y], [x + w, y], [x + w, y + h], [x, y + h]], "closed": True}
                ],
            }
            element["geometry"] = geom
        if geom is not None:
            geom["clip"] = _intersection(geom.get("clip", viewport), clip)
            if "fill_alpha" in geom:
                geom["fill_alpha"] *= opacity
        if hidden_axes or "text_block" not in element:
            element["clip_bbox"] = _intersection(element.get("clip_bbox", viewport), clip)
        elif clipped:
            # Preflight needs the actual mask, even where it extends off-page.
            element["clip_bbox"] = (
                _intersection(native_clip, ancestor_clip)
                if native_clip is not None
                else list(ancestor_clip)
            )
        ids = [gid, *roles.get(gid, [])]
        ordered = [ranks[value] for value in ids if value in ranks]
        if ordered and paint_members is not None:
            mine = set().union(*(paint_members.get(value, set()) for value in ids))
            # Like pathgeom.paint_order_of: a pseudo artist spanning another
            # object's paint slot cannot truthfully have one occlusion rank.
            if mine and len(mine) != max(mine) - min(mine) + 1:
                ordered = []
                # Marker subpaths are stamped in series order. A <use> can
                # paint both arms of a cross, or each arm can be a separate
                # path. Never assign a whole-artist rank across another dot.
                if ordered_markers and geom and geom.get("marker_xy"):
                    count = len(geom["marker_xy"])
                    width, remainder = divmod(len(geom["paths"]), len(mine))
                    if width and not remainder and len(mine) % count == 0:
                        geom["path_paint_order"] = [r for r in sorted(mine) for _ in range(width)]
        if ordered:
            target = geom if geom is not None else element
            target["paint_order"] = max(ordered)
        else:
            element.pop("paint_order", None)
            if geom is not None:
                geom.pop("paint_order", None)


def _native_dom_facts(scene, fragment, original, scaffold, *, outline_class=None):
    """Actual final DOM targets and paint facts; never a second geometry ruler.

    Native axes may now own pieces in several source paint slots. The original
    native tree tells which pieces belong to that axes, and the final tree tells
    which of those pieces remain ancestors of others. Their antichain is the
    exact set a temporary axes transform may touch without moving decorations
    or applying the transform twice.
    """
    final_ids = {node.get("id"): node for node in scene.iter() if node.get("id")}
    parents = {child: parent for parent in scene.iter() for child in parent}
    order = {node: i for i, node in enumerate(scene.iter())}
    axes_ids = {
        info["primary_gid"] for role, info in scaffold["roles"].items() if role.startswith("axes:")
    }

    def antichain(values):
        selected = {final_ids[value] for value in values if value in final_ids}
        result = []
        for node in sorted(selected, key=order.get):
            ancestor = parents.get(node)
            while ancestor is not None and ancestor not in selected:
                ancestor = parents.get(ancestor)
            if ancestor is None:
                result.append(node.get("id"))
        return result

    targets = {}
    members = scaffold.get("svg_members", {})
    for element in scaffold["manifest"]["elements"]:
        gid = element["gid"]
        candidates = members.get(gid, [])
        if element["role"] == "colorbar" and element.get("geom_gid") in final_ids:
            # Existing native geometry host: its setters act on cb.ax, even
            # when hidden and Matplotlib omitted all individual solids.
            candidates = [element["geom_gid"]]
        if gid in axes_ids and gid in original:
            candidates = [node.get("id") for node in original[gid].iter() if node.get("id")]
        elif gid in final_ids:
            candidates = [gid, *candidates]
        # 画布即时预览按这张表改节点：连线另画进 .links 的曲线，两组一起改。
        actual = antichain([*candidates, f"{gid}.links"])
        targets[gid] = {"transform": actual, "style": list(actual)}

    ranks, painted, counter = {}, {}, [0]

    # Matplotlib applies FreeType's scale to glyph definitions. Marker and
    # collection definitions bake their transforms into the path instead.
    glyph_refs = (
        {
            f"#{path.attrib['id']}"
            for path in fragment.findall(".//s:defs/s:path", NS)
            if "id" in path.attrib and "transform" in path.attrib
        }
        if outline_class is not None
        else set()
    )

    def glyph_run_child(node):
        href = node.get("href") or node.get("{http://www.w3.org/1999/xlink}href")
        return node.tag == f"{{{SVG_NS}}}use" and href in glyph_refs

    def rank(node):
        if node.tag in {f"{{{SVG_NS}}}defs", f"{{{SVG_NS}}}metadata", f"{{{SVG_NS}}}style"}:
            return set()
        mine = set()
        if node.tag.split("}")[-1] in {
            "path",
            "rect",
            "circle",
            "ellipse",
            "line",
            "polygon",
            "polyline",
            "text",
            "use",
            "image",
        }:
            mine.add(counter[0])
            counter[0] += 1
        outline_group = (
            outline_class is not None
            and node.tag == f"{{{SVG_NS}}}g"
            and "transform" in node.attrib
            and outline_class in node.get("class", "").split()
        )
        seen_glyph = False
        for child in node:
            if outline_group and glyph_run_child(child):
                # All the glyphs in a single draw_text run occupy one paint
                # position, just like the text node in the vector representation.
                if seen_glyph:
                    continue
                seen_glyph = True
            mine.update(rank(child))
        if node.get("id") in original and mine:
            ranks[node.get("id")] = max(mine)
            painted[node.get("id")] = mine
        return mine

    rank(scene)
    return targets, ranks, painted


def _contiguous_span(parent, members) -> slice | None:
    """Only merge adjacent siblings. Preserve any intervening artwork in its own slot."""
    positions = [i for i, child in enumerate(parent) if child in members]
    if (
        not positions
        or len(positions) != len(members)
        or positions[-1] - positions[0] + 1 != len(members)
    ):
        return None
    return slice(positions[0], positions[-1] + 1)


def _group_native_members(fragment, by_id, roles):
    """仅为同父、连续的真实系列成员建立其原生容器组，不吞进别的 artist。"""
    parents = {child: parent for parent in fragment.iter() for child in parent}
    for role, info in roles.items():
        gid = info["primary_gid"]
        if not role.startswith("series:") or gid in by_id:
            continue
        members = {by_id[value] for value in info["svg_ids"] if value in by_id}
        owners = {parents.get(member) for member in members}
        if len(owners) != 1 or None in owners:
            continue
        parent = next(iter(owners))
        span = _contiguous_span(parent, members)
        if span is None:
            continue
        group = ET.Element(f"{{{SVG_NS}}}g", {"id": gid})
        group.extend(parent[span])
        parent[span] = [group]
        by_id[gid] = group


def _restack(slots, moved, native_sequence):
    """Move each restacked role just far enough to match the native order.

    Everything else keeps its source slot. False when some pair involving a
    restacked role cannot be honoured, so the caller refuses the edit.
    """
    rank = {role: index for index, role in enumerate(native_sequence)}

    if any(role not in slots for role in moved):
        return False
    # Unmoved roles constrain; restacked ones join as they are placed, lowest
    # native rank first, so a role still waiting to move cannot block another.
    placed = {role for role in slots if role in rank and role not in moved}
    for role in sorted(set(moved), key=rank.__getitem__):
        parent, node = slots[role]
        siblings = [child for child in parent if child is not node]
        low, high = -1, len(siblings)
        for other, (other_parent, other_node) in slots.items():
            if other == role or other not in rank:
                continue
            if other_parent is not parent:
                return False
            if other not in placed:
                continue
            index = siblings.index(other_node)
            if rank[other] < rank[role]:
                low = max(low, index)
            else:
                high = min(high, index)
        if low >= high:
            return False
        placed.add(role)
        if low < list(parent).index(node) <= high:
            continue
        # Just under the first role that belongs above, else over the last below.
        parent.remove(node)
        parent.insert(high if high < len(parent) else low + 1, node)
    return True


def _native_series_sequence(fragment, roles, extra_roles=()):
    """Separately placed roles in native draw order, retaining interleave.

    Main axes furniture is a hierarchical owner rather than a separate data
    slot. Auxiliary axes, such as a bound colorbar, do have their own slot.
    """
    owners = {
        value: role
        for role, info in roles.items()
        if role.startswith("series:") or role in extra_roles
        for value in [info["primary_gid"], *info["svg_ids"]]
    }
    sequence = []

    def visit(node, owner=None):
        if node.tag in {f"{{{SVG_NS}}}defs", f"{{{SVG_NS}}}metadata", f"{{{SVG_NS}}}style"}:
            return
        owner = owners.get(node.get("id"), owner)
        if owner and node.tag.split("}")[-1] in {
            "path",
            "rect",
            "circle",
            "ellipse",
            "line",
            "polygon",
            "polyline",
            "text",
            "use",
            "image",
        }:
            if not sequence or sequence[-1] != owner:
                sequence.append(owner)
        for child in node:
            visit(child, owner)

    visit(fragment)
    return sequence


def _hidden_native_containers(fragment, by_id, roles, manifest, role_axes, model, key_order):
    """明确隐藏的 artist 不输出 SVG 是合法事实，不是丢失一个可画系列。"""
    elements = {el["gid"]: el for el in manifest["elements"]}

    def hidden(gid):
        return any(
            field["prop"] == "visible" and field.get("value") is False
            for field in elements.get(gid, {}).get("editable", [])
        )

    hidden_axes = {
        role for role in roles if role.startswith("axes:") and hidden(roles[role]["primary_gid"])
    }

    def ensure_hidden(parent, gid):
        # Matplotlib omits invisible artists. Keep a target for showing them again.
        if gid not in by_id:
            by_id[gid] = ET.SubElement(parent, f"{{{SVG_NS}}}g", {"id": gid, "display": "none"})

    missing = []
    for role, info in roles.items():
        gid = info["primary_gid"]
        # 图例只在它自己被隐藏时补占位（1.0.3 的写法）；随坐标系一起消失的不补。
        if (
            role in hidden_axes
            or (role.startswith(("legend:", "text:")) and hidden(gid))
            or (role.startswith("text:") and role_axes.get(role) in hidden_axes)
        ):
            if gid not in by_id:
                missing.append(role)
    # JSON objects have no portable order. Preserve the renderer's axis, caption and
    # legend order, including endpoint labels drawn after the rest of the texts.
    keyed = sorted(missing)
    if len(missing) > 1:
        texts = sorted(model.get("texts", ()), key=lambda t: "series_end" in t)
        declared = [
            *(f"axes:{ax['id']}" for ax in model["axes"]),
            *(f"axes:colorbar_{sr['id']}" for sr in model["series"]),
            *(f"text:{t['id']}" for t in texts),
            *(role for role in role_axes if role.startswith("legend:")),
        ]
        rank = {role: i for i, role in enumerate(declared)}
        missing.sort(key=lambda r: (rank.get(r, len(rank)), r))
    for role in keyed if key_order else missing:
        ensure_hidden(fragment, roles[role]["primary_gid"])

    def every_bar_hidden(gid):
        # 逐根藏到一根不剩：系列本身记作「部分」，但画面上同样什么都没有
        bars = [other for other in elements if other.startswith(f"{gid}.bar_")]
        return bool(bars) and all(map(hidden, bars))

    for role, parent_role in role_axes.items():
        if role not in roles or not role.startswith(("series:", "table:")):
            continue
        gid = roles[role]["primary_gid"]
        if parent_role in hidden_axes or hidden(gid) or every_bar_hidden(gid):
            axes = by_id.get(roles[parent_role]["primary_gid"])
            if axes is not None:
                ensure_hidden(axes, gid)
    return hidden_axes, missing != keyed


def _order_empty_series_slots(targets, parents, role_axes, sequence, ordered):
    """Use native paint order within consecutive, unstyled slots on the same axes."""
    counts = Counter(sequence)
    rank = {role: i for i, role in enumerate(sequence) if counts[role] == 1}
    slots = {
        node: entry["object"]
        for entry, node in targets
        if (entry["object"] in rank or (entry["object"] in ordered and not counts[entry["object"]]))
        and node.tag == f"{{{SVG_NS}}}g"
        and node.keys() == ["id"]
        and not len(node)
        and not (node.text or "").strip()
    }
    for parent in {parents[node] for node, role in slots.items() if role in ordered}:
        children = []
        for axis, nodes in groupby(parent, key=lambda node: role_axes.get(slots.get(node))):
            run = list(nodes)
            if axis and any(slots[node] in ordered for node in run):
                # A hidden series can own an empty source slot between two
                # visible ones. Keep that slot fixed while depth-sorting the ink.
                visible = [i for i, node in enumerate(run) if slots[node] in rank]
                painted = sorted((run[i] for i in visible), key=lambda node: rank[slots[node]])
                for i, node in zip(visible, painted, strict=True):
                    run[i] = node
            children.extend(run)
        parent[:] = children


def _follow_ternary_guides(source_index, model: dict, roles: dict, manifest: dict, vb) -> None:
    """Move an Origin ternary layer's unbound guide lines with the layer.

    ``ternary_guides`` keeps the source page coordinates of the frame the chart
    scaffold does not draw. An unmoved layer is left byte for byte as imported.
    Grid and frame lines end on the triangle, so they follow its rectangle;
    tick arms and labels keep their offset from it.
    """
    positions = {
        element["gid"]: field["value"]
        for element in manifest["elements"]
        for field in element.get("editable", ())
        if field["prop"] == "position"
    }
    for axis in model["axes"]:
        layer = axis["id"].removesuffix("axis")
        guides = source_index.get(layer + "ternary_guides")
        if guides is None or axis.get("kind") != "ternary":
            continue
        position = positions.get(roles[f"axes:{axis['id']}"]["primary_gid"])
        if position is None:
            continue
        x, y, w, h = axis["rect"]
        left, bottom, width, height = position
        nx, ny = vb[0] + left * vb[2], vb[1] + (1 - bottom - height) * vb[3]
        nw, nh = width * vb[2], height * vb[3]
        if all(math.isclose(a, b, abs_tol=1e-6) for a, b in zip((x, y, w, h), (nx, ny, nw, nh))):
            continue
        corners = [(x, y + h), (x + w / 2, y), (x + w, y + h)]

        def nearest(p):
            found = []
            for a, b in zip(corners, corners[1:] + corners[:1]):
                dx, dy = b[0] - a[0], b[1] - a[1]
                t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)
                t = min(1.0, max(0.0, t))
                q = a[0] + dx * t, a[1] + dy * t
                found.append((math.dist(p, q), q))
            return min(found)

        def shift(anchor):
            return (
                nx + (anchor[0] - x) * nw / w - anchor[0],
                ny + (anchor[1] - y) * nh / h - anchor[1],
            )

        def place(node, keys, delta):
            for key, step in zip(keys, delta):
                node.set(key, str(float(node.get(key)) + step))

        for node in guides:
            if node.tag == f"{{{SVG_NS}}}line":
                ends = [
                    (float(node.get("x1")), float(node.get("y1"))),
                    (float(node.get("x2")), float(node.get("y2"))),
                ]
                on = [nearest(p)[0] < 1e-6 for p in ends]
                if all(on):
                    place(node, ("x1", "y1"), shift(ends[0]))
                    place(node, ("x2", "y2"), shift(ends[1]))
                    continue
                middle = tuple((a + b) / 2 for a, b in zip(*ends))
                anchor = ends[on.index(True)] if any(on) else nearest(middle)[1]
                delta = shift(anchor)
                place(node, ("x1", "y1"), delta)
                place(node, ("x2", "y2"), delta)
            elif node.tag == f"{{{SVG_NS}}}text":
                anchor = nearest((float(node.get("x")), float(node.get("y"))))[1]
                place(node, ("x", "y"), shift(anchor))


def compose_native_scene(
    source_svg: bytes,
    binding: dict,
    scaffold: dict,
    model: dict,
    *,
    outline_text: bool = False,
    key_order: bool = False,
) -> dict:
    """物理 pt scaffold → 场景与配对 manifest；旧 compose_scene 不经过此分支。

    原 scene index 在隔离之前持有 Element 引用，原 source/绑定身份始终不变。
    原生 DOM gids 留给现有预览消费者；只有原场景派生副本的 ids/CSS 改名。
    跨父与插绘通过实际多目标映射保留原位置；非矩形 clip 等当前 manifest
    无法表达的上下文仍给 composition.composed=False，不伪造命中资格。
    """
    from tavotto.engine import chartmodel
    from tavotto.rendercore import svgir
    from tavotto.rendercore.svgcheck import parse_svg, strip_matplotlib_doctype
    from tavotto.svgcoord import compose, invert, matrix_attr, node_matrix, viewbox_to_pt
    from tavotto.svgisolation import isolate_svg
    from tavotto.svgscene import build_node_index, parse_scene

    chartmodel.validate_model(model)
    chartmodel.validate_binding(binding, model)
    # 单次经 svgcheck 校验并解析 source_svg，复用同一 DOM 树与元信息。
    scene, inventory = parse_scene(source_svg)
    source_index = build_node_index(scene)
    chartmodel.verify_scene(binding, inventory["scene_digest"], set(source_index))
    coords = scaffold.get("coordinates", {})
    size = [inventory["w_pt"], inventory["h_pt"]]
    vb = inventory["view_box"] or [0.0, 0.0, size[0] * 96 / 72, size[1] * 96 / 72]
    mapping = viewbox_to_pt(vb, *size, scene.get("preserveAspectRatio"))
    if (
        coords.get("kind") != "scene-viewport-figure-fraction"
        or coords.get("composed") is not False
        or len(coords.get("scene_size_pt", [])) != 2
        or len(coords.get("fragment_to_scene_user", [])) != 6
        or any(not math.isclose(a, b, abs_tol=1e-7) for a, b in zip(coords["scene_size_pt"], size))
        or any(
            not math.isclose(a, b, abs_tol=1e-7)
            for a, b in zip(coords["fragment_to_scene_user"], invert(mapping))
        )
    ):
        raise ComposeError("compose_fragment_invalid", "native physical coordinate contract")
    fragment = parse_svg(strip_matplotlib_doctype(scaffold["fragment"]))
    # Matplotlib includes indentation and repeated spaces in the measured
    # text box. SVG otherwise collapses those advances on the canvas.
    for node in fragment.iter(f"{{{SVG_NS}}}text"):
        word = node.text or ""
        if word[:1].isspace() or word[-1:].isspace() or "  " in word:
            node.set(svgir.XML_SPACE, "preserve")
    roles = scaffold.get("roles", {})
    axes_roles = [f"axes:{cfg['id']}" for cfg in model["axes"]]
    role_axes = {f"series:{sr['id']}": f"axes:{sr['axes']}" for sr in model["series"]}
    ordered_markers = {f"series:{sr['id']}" for sr in model["series"] if "row_order" in sr}
    role_axes.update({f"table:{item['id']}": axes_roles[0] for item in model.get("tables", [])})
    if not set(axes_roles).issubset(roles) or not all(r.get("primary_gid") for r in roles.values()):
        raise ComposeError("compose_fragment_invalid", "native ownership roles")
    # N4 legend 合同（R1 防线）：绑定声明了 legend role 而脚手架没产出它时，
    # 必须硬失败。若放行，placement 的 native_gids 为空、role_nodes 为空——
    # 旧图例区域被移除而 payload 为空，图例凭空消失（比保留旧装饰更糟）。
    for item in binding.get("legend", []) or []:
        legend_role = f"legend:{item['id']}"
        if legend_role not in roles or not roles[legend_role].get("primary_gid"):
            raise ComposeError("compose_fragment_invalid", "native legend ownership role")
        owner_gid = roles[legend_role]["primary_gid"].partition(".")[0]
        for role in axes_roles:
            if roles[role]["primary_gid"] == owner_gid:
                role_axes[legend_role] = role
                break
    # Native ids survive isolation unchanged. Index newly inserted groups as we go.
    fragment_by_id = {node.get("id"): node for node in fragment.iter() if node.get("id")}
    # 分组连线把连线另画进一组（svgchart），那一组跟着所属的线一起搬，层序才不乱。
    for info in roles.values():
        owned = [info.get("primary_gid"), *info.get("svg_ids", [])]
        extra = [f"{gid}.links" for gid in owned if f"{gid}.links" in fragment_by_id]
        if extra:
            info["svg_ids"] = [*info.get("svg_ids", []), *extra]
    hidden_axes, alternate = _hidden_native_containers(
        fragment, fragment_by_id, roles, scaffold["manifest"], role_axes, model, key_order
    )
    # A real contiguous container remains a useful fast path. Its absence is
    # not a limitation: pseudo artists are represented by the final target map.
    _group_native_members(fragment, fragment_by_id, roles)
    parents = {child: parent for parent in scene.iter() for child in parent}
    colorbar_roles = {
        series["cbar_node"]: f"axes:colorbar_{series['id']}"
        for series in model["series"]
        if series.get("cbar_node")
    }
    # Binding axes may consist of several old furniture regions, including a
    # model's explicit cbar_node. Resolve that existing model fact before any
    # DOM mutation, rather than mistaking the colorbar slot for main furniture.
    targets = [
        (
            {**entry, "object": colorbar_roles.get(entry["node"], entry["object"])},
            source_index[entry["node"]],
        )
        for entry in binding["entries"]
    ]
    # N4 legend 合同：旧图例区域节点 → legend role，并入 targets——天然获得
    # 上面的重叠检查（图例区域与系列/轴区域重叠 = compose_fragment_invalid）。
    legend_targets = [
        ({"object": f"legend:{item['id']}", "node": item["node"]}, source_index[item["node"]])
        for item in binding.get("legend", []) or []
    ]
    targets.extend(legend_targets)
    projected_axes = {ax["id"] for ax in model["axes"] if "depth_projection" in ax}
    # Both ordinate scales project onto the same camera. Their silhouettes
    # must interleave across the two sets of source slots when the view rotates.
    projected_hosts = {
        ax["id"]: ax.get("right_y_of", ax["id"])
        for ax in model["axes"]
        if ax.get("right_y_of", ax["id"]) in projected_axes
    }
    ordered = {
        f"series:{sr['id']}"
        for sr in model["series"]
        if sr["axes"] in projected_hosts or "zorder" in sr.get("row_groups", {})
    }
    # Only unstyled, empty source slots on this axis can follow a declared
    # plane of independently ordered data plots. Real SVG content stays put.
    ordered.update(
        "series:" + sid
        for ax in model["axes"]
        for group in ax.get("series_order", ())
        for sid in group
    )
    if ordered:
        paint_axes = {
            **role_axes,
            **{
                f"series:{sr['id']}": f"axes:{projected_hosts[sr['axes']]}"
                for sr in model["series"]
                if sr["axes"] in projected_hosts
            },
        }
        _order_empty_series_slots(
            targets, parents, paint_axes, _native_series_sequence(fragment, roles), ordered
        )
    scene_order = {node: i for i, node in enumerate(scene.iter())}
    targets.sort(key=lambda item: scene_order[item[1]])
    bound = {node for _, node in targets}
    if any(child is not node and child in bound for node in bound for child in node.iter()):
        raise ComposeError("compose_fragment_invalid", "overlapping bound regions")
    if any(node not in parents for _, node in targets):
        raise ComposeError("compose_fragment_invalid", "root is not a replaceable region")
    # Anonymous parents also need a stable temporary CTM handle. No original
    # binding key is recomputed after this point.
    source_ids: set[str] = set()
    scene_id_map: dict[str, ET.Element] = {}
    for e in scene.iter():
        eid = e.get("id")
        if eid:
            source_ids.add(eid)
        if eid is not None and eid not in scene_id_map:
            scene_id_map[eid] = e
    for index, node in enumerate(scene.iter()):
        if node.get("id") is None:
            value = f"tvctx_{index}"
            while value in source_ids or value in fragment_by_id:
                value += "_"
            node.set("id", value)
            source_ids.add(value)
            scene_id_map[value] = node
    resolver = svgir._Translator(scene, *size, None, None)
    # 只读 manifest 内那一份（#1919）：产物顶层不再复制 render_frame。
    render_frame = (scaffold.get("manifest") or {}).get("render_frame")
    source_nodes = None
    if render_frame is not None:
        from tavotto import chartframecompose
        from tavotto.engine import chartframe

        render_frame = chartframe.validate_frame(render_frame)
        source_nodes = chartframecompose.freeze_source_presentation(scene, resolver)
    contexts = {}
    placements = []
    limitations = []
    for entry, target in targets:
        parent = parents[target]
        if parent not in contexts:
            alpha, clip, limits = _native_context(
                scene, parent, resolver, size, parent_map=parents, id_map=scene_id_map
            )
            if render_frame is not None and clip is not None:
                clip = chartframe.source_fraction_rect(render_frame, clip)
            transform = compose(
                invert(mapping),
                invert(
                    node_matrix(scene, parent.get("id"), parent_map=parents, id_map=scene_id_map)
                ),
            )
            contexts[parent] = alpha, clip, limits, transform
        alpha, clip, limits, transform = contexts[parent]
        placements.append(
            {
                "role": entry["object"],
                "source_node": entry["node"],
                "parent_source_id": parent.get("id"),
                "fragment_to_parent": list(transform),
                "opacity": alpha,
                "clip": clip,
                "limitations": limits,
                "native_gids": roles.get(entry["object"], {}).get("gids", []),
                "svg_members": {
                    gid: scaffold.get("svg_members", {}).get(gid, [])
                    for gid in roles.get(entry["object"], {}).get("gids", [])
                },
            }
        )
        limitations.extend(limits)
    all_parents = {parents[node] for _, node in targets}
    common_parent = next(iter(all_parents)) if len(all_parents) == 1 else None
    span = _contiguous_span(common_parent, bound) if common_parent is not None else None
    new_axes = [r for r in axes_roles if not any(entry["object"] == r for entry, _ in targets)]
    bound_series = {
        entry["object"] for entry, _ in targets if entry["object"].startswith("series:")
    }
    if bound_series != {f"series:{s['id']}" for s in model["series"]}:
        limitations.append("native_series_region_unbound")
    auxiliary_roles = []
    bound_nodes = {entry["node"] for entry, _ in targets}
    for series in model["series"]:
        auxiliary_role = f"axes:colorbar_{series['id']}"
        if auxiliary_role in roles:
            if series.get("cbar_node") not in bound_nodes:
                limitations.append("native_colorbar_region_unbound")
            else:
                auxiliary_roles.append(auxiliary_role)

    digest = inventory["scene_digest"][:12]
    class_names = {
        c
        for root in (scene, fragment)
        for node in root.iter()
        for c in node.get("class", "").split()
    }
    serial = 0
    while True:
        prefix = f"tvsrc_{digest}_{serial}_"
        source_class, native_class = prefix + "source", prefix + "native"
        if not any((prefix + value) in fragment_by_id for value in source_ids) and not (
            {source_class, native_class} & class_names
        ):
            break
        serial += 1
    # Only generated wrappers may declare native preview coordinates. Strip
    # imported lookalikes from this derived DOM without altering source bytes.
    for node in scene.iter():
        node.attrib.pop(_NATIVE_VIEWPORT_PT_ATTR, None)
        node.attrib.pop(_NATIVE_TARGETS_ATTR, None)
        if render_frame is not None:
            node.attrib.pop(chartframe.MARKER, None)
    source_id_map = isolate_svg(scene, prefix=prefix, owned_class=source_class)
    isolate_svg(fragment, prefix="", owned_class=native_class)
    root_defs = scene.find("s:defs", NS)
    if root_defs is None:
        root_defs = ET.SubElement(scene, f"{{{SVG_NS}}}defs")
    for defs in fragment.findall("s:defs", NS):
        for child in defs:
            root_defs.append(copy.deepcopy(child))
    hoist_refs: Counter[str] | None = None
    for _, target in targets:
        if hoist_refs is None and _has_id_defs(target):
            hoist_refs = _count_refs(scene)
        if hoist_refs is not None:
            _hoist_external_defs(scene, target, root_defs, ref_counts=hoist_refs)
    if any(roles[role]["primary_gid"] not in fragment_by_id for role in axes_roles):
        raise ComposeError("compose_fragment_invalid", "native axes missing")
    reset = _wrapper_reset(scene)

    def payload(nodes, transform):
        wrapper = ET.Element(
            f"{{{SVG_NS}}}g",
            {
                "transform": matrix_attr(transform),
                "style": reset,
                _NATIVE_VIEWPORT_PT_ATTR: " ".join(str(value) for value in size),
            },
        )
        for node in nodes:
            wrapper.append(copy.deepcopy(node))
        return wrapper

    legend_role_set = {f"legend:{item['id']}" for item in binding.get("legend", []) or []}
    page_object_roles = {
        f"{kind}:{item['id']}" for kind in ("text", "table") for item in model.get(kind + "s", [])
    }
    if not page_object_roles.issubset(roles):
        raise ComposeError("compose_fragment_invalid", "missing native page object")
    native_sequence = _native_series_sequence(
        fragment, roles, (*auxiliary_roles, *legend_role_set, *page_object_roles)
    )
    native_roles = set(native_sequence)
    native_interleaved = len(native_sequence) != len(native_roles)
    source_sequence = [entry["object"] for entry, _ in targets if entry["object"] in native_roles]
    # Reversing whole groups leaves just one run per series. Only use this
    # order when ink actually changed places, not on every row_order chart.
    reordered = [
        role for role in ordered_markers & native_roles if roles[role].get("markers_reordered")
    ]
    # A linked fill and its two curves occupy distinct source slots. Keep
    # the frame in its own slot so a move cannot repaint a spine over the
    # band. Independent lines retain the ordinary shared axes hierarchy.
    # The parts of one box plot are consecutive and need no slots of their own.
    boxes = {s["id"] for s in model["series"] if {"quartile_box", "notched_box"} & s.keys()}
    separate_planes = any(
        len(group) > 1 and not boxes.issuperset(group)
        for ax in model["axes"]
        for group in ax.get("series_order", ())
    )
    shared = (
        span is not None
        and not separate_planes
        and (native_interleaved or bool(reordered) or source_sequence == native_sequence)
    )
    if native_interleaved and not shared:
        limitations.append("native_member_slots_underdetermined")
    # Roles the user restacked. A separately placed role can move among the
    # source slots; axes furniture travels with its axes and cannot.
    moved = [] if shared or native_interleaved else reordered
    furniture_moved = False
    for gid in () if shared else scaffold.get("paint_order_overrides") or ():
        role = next((r for r, info in roles.items() if gid in info["gids"]), None)
        if role in native_roles:
            moved.append(role)
        elif not (role or "").startswith(("series:", "legend:", "text:", "table:")):
            furniture_moved = True
        # A separately placed role that paints nothing has no order to honour.
    if (moved or furniture_moved) and (
        native_interleaved or (furniture_moved and source_sequence != native_sequence)
    ):
        limitations.append("native_zorder_source_slots_conflict")
        moved = []
    if shared:
        transform = placements[0]["fragment_to_parent"]
        # Traverse in native paint order and take each owned subtree once.
        root_ids = {
            roles[r]["primary_gid"]
            for r in (*axes_roles, *auxiliary_roles, *legend_role_set, *page_object_roles)
        }
        roots = _owned_roots(fragment, root_ids)
        common_parent[span] = [payload(roots, transform)]
    else:
        inserted_roles = set()
        slots = {}

        def role_nodes(role):
            values = set(roles.get(role, {}).get("svg_ids", []))
            if role in roles:
                values.add(roles[role]["primary_gid"])
            # Read the actual SVG draw sequence, not the SeriesGroup's member
            # registration order (errorbar data lines have a later zorder).
            return _owned_roots(fragment, values)

        def axis_furniture(role):
            root = fragment_by_id.get(roles[role]["primary_gid"])
            if root is None:
                return None
            root = copy.deepcopy(root)
            # Remove other owned roles from this axes copy without losing the
            # axis's own labels/spines. Data retain their original source slots.
            other = {
                value
                for r, info in roles.items()
                if r != role
                for value in [info["primary_gid"], *info["svg_ids"]]
            }
            for parent in list(root.iter()):
                kept = [child for child in parent if child.get("id") not in other]
                if len(kept) != len(parent):
                    parent[:] = kept
            return root

        # 收集每个被替换目标的新节点后按父节点单次重写子列表，避免 O(k^2) 的 index/remove/insert。
        replacements: dict[ET.Element, ET.Element | None] = {}
        affected_parents: list[ET.Element] = []
        seen_parents: set[ET.Element] = set()
        for (entry, target), placement in zip(targets, placements):
            role = entry["object"]
            nodes = []
            if role.startswith("series:"):
                parent_role = role_axes[role]
                if parent_role in new_axes and parent_role not in inserted_roles:
                    nodes.append(axis_furniture(parent_role))
                    inserted_roles.add(parent_role)
                nodes.extend(role_nodes(role))
            elif role.startswith(("legend:", "text:", "table:")) and role not in inserted_roles:
                # 图例是单 artist 子树：按实际绘制节点整树搬移（轴家具剔除不适用
                # ——图例不在 axes DOM 组的「其它 role」语义里）
                nodes.extend(role_nodes(role))
                inserted_roles.add(role)
            elif role in roles and role not in inserted_roles:
                # Colorbar solids and outline belong to the proxy role, but
                # remain in the actual colorbar axes subtree at its source slot.
                axes = (
                    fragment_by_id.get(roles[role]["primary_gid"])
                    if role in auxiliary_roles
                    else axis_furniture(role)
                )
                if axes is not None:
                    nodes.append(axes)
                inserted_roles.add(role)
            wrapper = payload(nodes, placement["fragment_to_parent"]) if nodes else None
            replacements[target] = wrapper
            parent = parents[target]
            if wrapper is not None:
                slots[role] = parent, wrapper
            if parent not in seen_parents:
                seen_parents.add(parent)
                affected_parents.append(parent)
        for parent in affected_parents:
            new_children = []
            for child in parent:
                if child in replacements:
                    rep = replacements[child]
                    if rep is not None:
                        new_children.append(rep)
                else:
                    new_children.append(child)
            parent[:] = new_children
        # 层序改了但画出来的顺序没变（例如只有一层数据）：没有要挪的，不许因此拒绝渲染。
        if (
            moved
            and source_sequence != native_sequence
            and not _restack(slots, moved, native_sequence)
        ):
            limitations.append("native_zorder_source_slots_conflict")

    # The final DOM is the sole authority for actual preview target membership
    # and cross-placement paint facts. No browser geometry is remeasured.
    svg_targets, ranks, painted = _native_dom_facts(
        scene,
        fragment,
        fragment_by_id,
        scaffold,
        outline_class=native_class if outline_text else None,
    )
    for main_role in new_axes:
        anchor = next(
            (
                p
                for p in placements
                if role_axes.get(p["role"]) == main_role and p["role"].startswith("series:")
            ),
            None,
        )
        if anchor is None:
            raise ComposeError("compose_fragment_invalid", "unbound axes has no bound series")
        placements.append(
            {
                **anchor,
                "role": main_role,
                "source_node": None,
                "anchor_source_node": anchor["source_node"],
                "native_gids": roles[main_role]["gids"],
                "svg_members": {
                    gid: scaffold.get("svg_members", {}).get(gid, [])
                    for gid in roles[main_role]["gids"]
                },
            }
        )
    # Apply placements to one independent copy, preserving native element order.
    manifest = copy.deepcopy(scaffold["manifest"])
    by_gid = {element["gid"]: element for element in manifest["elements"]}
    placement_by_role = {}
    for placement in placements:
        # Placements and hit geometry are limited to the visible viewport.
        mask = placement["clip"]
        viewport = [0.0, 0.0, 1.0, 1.0]
        placement["clip"] = _intersection(viewport, mask) if mask is not None else viewport
        placement_by_role.setdefault(placement["role"], (placement, mask))
    for role, info in roles.items():
        axis_role = role
        if role.startswith("colorbar:"):
            axis_role = f"axes:colorbar_{role.split(':', 1)[1]}"
        if axis_role not in placement_by_role:
            continue
        placement, mask = placement_by_role[axis_role]
        _apply_native_context(
            (by_gid[gid] for gid in info["gids"] if gid in by_gid),
            placement,
            mask,
            ranks,
            scaffold.get("svg_members", {}),
            hidden_axes=(role in hidden_axes or role_axes.get(role) in hidden_axes)
            or (
                axis_role.startswith("axes:")
                and fragment_by_id[roles[axis_role]["primary_gid"]].get("display") == "none"
            ),
            paint_members=painted,
            ordered_markers=role in ordered_markers,
        )
    manifest["svg_targets"] = svg_targets
    _follow_ternary_guides(source_index, model, roles, manifest, vb)
    # An inert mirror serves mounted-SVG-only temporary preview consumers. The
    # manifest remains the only mapping authority and all geometry stays native.
    scene.set(_NATIVE_TARGETS_ATTR, json.dumps(svg_targets, sort_keys=True, separators=(",", ":")))
    warnings, unrestored = list(scaffold.get("warnings", [])), scaffold.get("unrestored", 0)
    if warnings or unrestored:
        limitations.append("native_patch_unrestored")
    limitations = sorted(set(limitations))
    if render_frame is not None:
        scene = chartframecompose.envelope(
            scene,
            source_nodes,
            render_frame,
            source_size=size,
            source_mapping=mapping,
            source_view_box=vb,
        )
    result = ET.tostring(scene, encoding="utf-8", xml_declaration=True)
    parse_svg(result)
    return {
        "svg": result,
        "alternate_hidden_order": alternate,
        "manifest": manifest,
        "warnings": warnings,
        "unrestored": unrestored,
        "composition": {
            "composed": not limitations,
            "kind": "scene-viewport-figure-fraction",
            "source_sha256": inventory["scene_digest"],
            "source_id_map": source_id_map,
            "placements": placements,
            "limitations": limitations,
            "paint_order_scope": "owned-native-elements",
            "native_dom_shared": shared,
            "placement_mode": "shared-native" if shared and native_interleaved else "source-slots",
            "native_series_draw_order": [
                role for role in native_sequence if role.startswith("series:")
            ],
            "native_role_draw_order": native_sequence,
            "svg_elements": sum(1 for _ in scene.iter()),
        },
    }
