"""存档 PDF 的「透明背景」：活 Figure 不在时，去掉存档图的页面底和图区底，不重跑脚本（#2863，用户 12-14 选 A）。

只去**能确认**是页面底 / 图区底的矩形：确认的依据是同一份存档里配对的 SVG——matplotlib 写 SVG 时，
`figure_1` 的第一个子组 `patch_*` 是页面底，每个 `axes_*` 的第一个子组 `patch_*` 是图区底，各带一个矩形路径。
PDF 里只摘掉**同一几何**、画在没有剪裁的图形状态下的那一次矩形填充（坐标轴里的内容都在轴的剪裁框里）；图里别的白色元素
（白色柱、图例框、文字底……）既不在 SVG 的这两类位置、也不在最外层同位置，一概保留。
任何一步对不上就如实少摘（返回摘掉几个、应摘几个），由调用方决定要不要给提示。
"""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET

import pikepdf

_SVG = "{http://www.w3.org/2000/svg}"
_PAINT = {"f", "F", "f*", "B", "B*", "b", "b*"}
_TOL = 0.06  # pt：SVG / PDF 各自四舍五入的余量


def _rect_of_path(d: str) -> tuple[float, float, float, float] | None:
    """`M x y L x y L x y L x y z` 的轴对齐矩形 → (x0, y0, x1, y1)；别的形状 → None。"""
    toks = re.findall(r"[MLZz]|-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", d or "")
    pts: list[tuple[float, float]] = []
    i = 0
    cmds = []
    while i < len(toks):
        t = toks[i]
        if t in "MLZz" and not re.match(r"-?\d", t):
            cmds.append(t.upper())
            if t.upper() in "ML":
                if i + 2 >= len(toks):
                    return None
                pts.append((float(toks[i + 1]), float(toks[i + 2])))
                i += 3
            else:
                i += 1
        else:
            return None
    return _axis_aligned_rect(pts, cmds)


def _axis_aligned_rect(pts, cmds=None):
    if cmds is not None and cmds[:1] != ["M"]:
        return None
    if len(pts) == 5 and pts[0] == pts[-1]:
        pts = pts[:4]
    if len(pts) != 4:
        return None
    xs = sorted({round(p[0], 3) for p in pts})
    ys = sorted({round(p[1], 3) for p in pts})
    if len(xs) != 2 or len(ys) != 2:
        return None
    return (xs[0], ys[0], xs[1], ys[1])


def confirmed_background_rects(svg: bytes | str) -> list[tuple[float, float, float, float]]:
    """SVG 里确认的页面底 / 图区底矩形（PDF 坐标：原点在左下，y 向上），页面底在前。读不懂就是空表。"""
    try:
        root = ET.fromstring(svg if isinstance(svg, bytes) else svg.encode("utf-8"))
    except ET.ParseError:
        return []
    vb = (root.get("viewBox") or "").split()
    try:
        height = float(vb[3])
    except (IndexError, ValueError):
        return []
    out: list[tuple[float, float, float, float]] = []
    for fig in root.iter(f"{_SVG}g"):
        if fig.get("id") != "figure_1":
            continue
        groups = [
            fig,
            *(g for g in fig if g.tag == f"{_SVG}g" and (g.get("id") or "").startswith("axes_")),
        ]
        for owner in groups:
            first = next((c for c in owner if c.tag == f"{_SVG}g"), None)
            if first is None or not (first.get("id") or "").startswith("patch_"):
                continue
            path = next((c for c in first if c.tag == f"{_SVG}path"), None)
            rect = _rect_of_path(path.get("d")) if path is not None else None
            if rect is None:
                continue
            x0, y0, x1, y1 = rect
            out.append((x0, height - y1, x1, height - y0))
        break
    return out


def _num(x) -> float:
    return float(x)


def strip_backgrounds(pdf_bytes: bytes, svg: bytes | str) -> tuple[bytes | None, int, int]:
    """从存档 PDF 摘掉确认的页面底 / 图区底。返回 `(新 PDF 字节 | None, 摘掉几个, 应摘几个)`。

    什么都没摘成（或读不懂）→ `(None, 0, 应摘几个)`，调用方沿用原存档。
    """
    wanted = confirmed_background_rects(svg)
    if not wanted:
        return None, 0, 0
    try:
        pdf = pikepdf.open(io.BytesIO(pdf_bytes))
    except Exception:  # noqa: BLE001 - 读不懂就不动
        return None, 0, len(wanted)
    with pdf:
        if len(pdf.pages) != 1:
            return None, 0, len(wanted)
        page = pdf.pages[0]
        try:
            ops = list(pikepdf.parse_content_stream(page))
        except Exception:  # noqa: BLE001
            return None, 0, len(wanted)
        todo = list(wanted)
        drop: set[int] = set()
        clipped = (
            False  # 当前图形状态里有没有生效的剪裁（`W` / `W*`）；坐标轴内的内容都在轴的剪裁框里
        )
        stack: list[bool] = []
        i = 0
        while i < len(ops):
            _, op = ops[i]
            name = str(op)
            if name == "q":
                stack.append(clipped)
            elif name == "Q":
                clipped = stack.pop() if stack else False
            elif name in ("W", "W*"):
                clipped = True
            elif not clipped and name == "m":
                # m l l l h <paint>（或 m l l l l h）：一个独立的、没有剪裁的矩形填充
                j = i
                pts = []
                while j < len(ops) and str(ops[j][1]) in ("m", "l"):
                    pts.append((_num(ops[j][0][0]), _num(ops[j][0][1])))
                    j += 1
                if j + 1 < len(ops) and str(ops[j][1]) == "h" and str(ops[j + 1][1]) in _PAINT:
                    rect = _axis_aligned_rect(pts)
                    if rect is not None:
                        for k, want in enumerate(todo):
                            if all(abs(a - b) <= _TOL for a, b in zip(rect, want, strict=True)):
                                drop.update(range(i, j + 2))
                                del todo[k]
                                break
                    i = j + 2
                    continue
            i += 1
        if not drop:
            return None, 0, len(wanted)
        kept = [ins for n, ins in enumerate(ops) if n not in drop]
        page.Contents = pdf.make_stream(pikepdf.unparse_content_stream(kept))
        out = io.BytesIO()
        pdf.save(out)
    return out.getvalue(), len(wanted) - len(todo), len(wanted)
