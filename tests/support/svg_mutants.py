"""一张图的 SVG 逐个元素做小改动，看哪些改动在位图上看得出来：核对图画的检查不许漏掉它们。"""

from __future__ import annotations

import io
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET

SVG = "{http://www.w3.org/2000/svg}"
_DRAWN = tuple(SVG + tag for tag in ("rect", "path", "line", "polyline", "use", "text"))
_HIDDEN = (SVG + "defs", SVG + "clipPath")


def rasterizer() -> str:
    return shutil.which("rsvg-convert") or ""


def pixels(svg: str, width: int = 1080) -> tuple:
    """(edges smoothed, edges not smoothed)."""
    return _raster(svg, width), _raster(
        svg.replace("<svg ", '<svg shape-rendering="crispEdges" ', 1), width
    )


def _raster(svg: str, width: int):
    from PIL import Image

    done = subprocess.run(
        [rasterizer(), "-w", str(width), "-b", "white"],
        input=svg.encode("utf-8"),
        capture_output=True,
        check=True,
    )
    return Image.open(io.BytesIO(done.stdout)).convert("RGB")


def differs(one, other) -> bool:
    """看得出的差别在两种画法下都在。

    相邻色块换个先后，只有平滑画法在接缝处差半个像素；线端在裁剪框外改一下，
    只有不平滑的画法会把整条线取整到另一行像素。两种都不是看得出的差别。
    """
    return all(_differs(a, b) for a, b in zip(one, other))


def _differs(one, other, level: int = 8, count: int = 3) -> bool:
    """Whether at least ``count`` pixels differ by more than ``level`` in some channel."""
    from PIL import ImageChops

    r, g, b = ImageChops.difference(one, other).split()
    worst = ImageChops.lighter(ImageChops.lighter(r, g), b)
    return sum(worst.histogram()[level + 1 :]) >= count


def _styled(node, name, value):
    style = node.get("style", "")
    style = re.sub(rf"(?<![\w-]){name}: *[^;]*;?", "", style)
    node.set("style", f"{style.rstrip('; ')}; {name}: {value}".lstrip("; "))


def _value(node, name):
    found = re.search(rf"(?<![\w-]){name}: *([^;]+)", node.get("style", ""))
    return found[1].strip() if found else node.get(name)


def _move(node, dx=1.0):
    """One point to the right."""

    def plus(match):
        return f"{float(match[0]) + dx:.6f}"

    if node.get("transform", "").startswith("translate"):
        node.set(
            "transform",
            re.sub(r"(?<=translate\()-?[\d.]+", plus, node.get("transform"), count=1),
        )
        if node.get("x") is None:
            return
    if node.tag == SVG + "line":
        for key in ("x1", "x2"):
            node.set(key, f"{float(node.get(key)) + dx:.6f}")
    elif node.get("x") is not None:
        node.set("x", f"{float(node.get('x')) + dx:.6f}")
    elif node.get("d") or node.get("points"):
        key = "d" if node.get("d") else "points"
        at = [0]

        def every_other(match):
            at[0] += 1
            return plus(match) if at[0] % 2 else match[0]

        node.set(key, re.sub(r"-?\d+(?:\.\d+)?", every_other, node.get(key)))


def _changes(node):
    """(name, change) for one element."""
    text = node.tag == SVG + "text"
    paints = [p for p in ("fill", "stroke") if (_value(node, p) or "none") != "none"]
    if text or (not paints and node.tag == SVG + "use"):
        paints = paints or ["fill"]
    for paint in paints:
        other = "#2060C0" if (_value(node, paint) or "").lower() != "#2060c0" else "#C06020"
        yield f"{paint} colour", lambda n, p=paint, c=other: _styled(n, p, c)
        yield f"{paint} opacity", lambda n, p=paint: _styled(n, f"{p}-opacity", "0.4")
    yield "opacity", lambda n: _styled(n, "opacity", "0.5")
    if text:
        size = re.search(r"([\d.]+)px", node.get("style", ""))
        if size:

            def bigger(n, was=float(size[1])):
                n.set("style", n.get("style").replace(size[0], f"{was + 1:g}px", 1))

            yield "size", bigger
        yield "weight", lambda n: _styled(n, "font-weight", "700")
    else:
        if "stroke" in paints:
            width = float(re.sub("[a-z]+$", "", _value(node, "stroke-width") or "1"))
            yield "wider", lambda n, w=width: _styled(n, "stroke-width", f"{w + 1:g}")
            yield "thinner", lambda n, w=width: _styled(n, "stroke-width", f"{w / 2:g}")
            yield "dashed", lambda n: _styled(n, "stroke-dasharray", "2,2")
            yield "cap", lambda n: _styled(n, "stroke-linecap", "square")
        else:

            def outlined(n):
                _styled(n, "stroke", "#000000")
                _styled(n, "stroke-width", "1")

            yield "outlined", outlined
    yield "moved", _move


def mutants(svg: str):
    """(element number, change, SVG with that one change)."""
    ET.register_namespace("", SVG[1:-1])
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")

    def parse():
        root = ET.fromstring(svg.encode("utf-8"))
        parents = {child: node for node in root.iter() for child in node}
        hidden = {n for d in root.iter() if d.tag in _HIDDEN for n in d.iter()}
        drawn = [n for n in root.iter() if n.tag in _DRAWN and n not in hidden]
        return root, parents, drawn

    def clips(node, parents):
        found = []
        while node is not None:
            if node.get("clip-path"):
                found.append(node.get("clip-path"))
            node = parents.get(node)
        return found

    def out(root):
        return ET.tostring(root, encoding="unicode")

    for index, node in enumerate(parse()[2]):
        for name, change in _changes(node):
            root, _, drawn = parse()
            change(drawn[index])
            yield index, name, out(root)
        for name in ("deleted", "to the front", "to the back"):
            root, parents, drawn = parse()
            node = drawn[index]
            used = clips(node, parents)
            parents[node].remove(node)
            if name != "deleted":
                holder = node
                for clip in used:  # keep what cut it where it was
                    wrap = ET.Element(SVG + "g", {"clip-path": clip})
                    wrap.append(holder)
                    holder = wrap
                if name == "to the front":
                    root.append(holder)
                else:  # behind the drawing, in front of the page
                    first = 1 if len(root) > 1 else 0
                    root.insert(first, holder)
            yield index, name, out(root)


def missed(svg: str, noticed) -> tuple[int, int, list]:
    """(changes tried, changes one can see, seen changes ``noticed`` says nothing about)."""
    before = pixels(ET.tostring(ET.fromstring(svg.encode("utf-8")), encoding="unicode"))
    total, seen, unnoticed = 0, 0, []
    for index, name, mutant in mutants(svg):
        total += 1
        if differs(before, pixels(mutant)):
            seen += 1
            if not noticed(mutant):
                unnoticed.append((index, name))
    return total, seen, unnoticed
