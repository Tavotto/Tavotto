"""存档 PDF 的内容流改写：摘掉「没有剪裁、与给定矩形同一几何」的独立矩形填充（#2863，native 适配层）。

pikepdf 只在这里（函数内延后 import）。**判断哪些矩形是页面底 / 图区底不在这里**——那是纯标准库的
`engine/archivebg.py` 读配对 SVG 得出的事实；这里只按给定的 PDF 坐标矩形（原点在左下）摘那一次填充，
并如实回报摘了几个。读不懂 / 不是恰好一页 / 一个也没对上，就回 `(None, 0)`，调用方沿用原文件。
"""

from __future__ import annotations

import io

_PAINT = {"f", "F", "f*", "B", "B*", "b", "b*"}
_TOL = 0.06  # pt：SVG / PDF 各自四舍五入的余量


def _axis_aligned_rect(pts):
    if len(pts) == 5 and pts[0] == pts[-1]:
        pts = pts[:4]
    if len(pts) != 4:
        return None
    xs = sorted({round(p[0], 3) for p in pts})
    ys = sorted({round(p[1], 3) for p in pts})
    if len(xs) != 2 or len(ys) != 2:
        return None
    return (xs[0], ys[0], xs[1], ys[1])


def strip_rects(pdf_bytes: bytes, rects) -> tuple[bytes | None, int]:
    """摘掉与 `rects` 各自对上的、画在没有剪裁的图形状态下的矩形填充。回 `(新 PDF 字节 | None, 摘掉几个)`。"""
    import pikepdf

    wanted = list(rects)
    if not wanted:
        return None, 0
    try:
        pdf = pikepdf.open(io.BytesIO(pdf_bytes))
    except Exception:  # noqa: BLE001 - 读不懂就不动
        return None, 0
    with pdf:
        if len(pdf.pages) != 1:
            return None, 0
        page = pdf.pages[0]
        try:
            ops = list(pikepdf.parse_content_stream(page))
        except Exception:  # noqa: BLE001
            return None, 0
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
                    pts.append((float(ops[j][0][0]), float(ops[j][0][1])))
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
            return None, 0
        kept = [ins for n, ins in enumerate(ops) if n not in drop]
        page.Contents = pdf.make_stream(pikepdf.unparse_content_stream(kept))
        out = io.BytesIO()
        pdf.save(out)
    return out.getvalue(), len(wanted) - len(todo)
