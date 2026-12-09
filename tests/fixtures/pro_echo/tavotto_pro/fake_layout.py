"""pro_echo 的假网格排法（开源测试替身，**不含**真求解逻辑）：只为测宿主的方位协商与「实际版面」一句。"""

CELL_W, CELL_H = 34.0, 26.0


def fake_quick_layout(payload):
    refs = [p["ref"] for p in payload["panels"]]
    seq = list(payload.get("order") or refs)
    span = payload.get("span") or {}
    main, side = span.get("ref"), span.get("side")
    if main and not side and span.get("explicit"):
        # 用户明确给了大小（上限三分之二）：像真组件 3 张图 2 × 2 那样排成主图在左、其余在右一列（2 × 3）
        side = "left"
    sr, sc = int(span.get("rows", 1)), int(span.get("cols", 1))
    cells, spans = {}, {}
    if main and side:
        others = [r for r in seq if r != main]
        if side in ("left", "right"):
            width = -(-len(others) // sr)
            rows, cols = sr, sc + width
            cells[main] = [0, 0] if side == "left" else [0, width]
            origin = (0, sc) if side == "left" else (0, 0)
        else:
            width = sc
            rows, cols = sr + -(-len(others) // sc), sc
            cells[main] = [0, 0] if side == "top" else [rows - sr, 0]
            origin = (sr, 0) if side == "top" else (0, 0)
        for i, r in enumerate(others):
            cells[r] = [origin[0] + i // width, origin[1] + i % width]
        if sr * sc > 1:
            spans[main] = [sr, sc]
    elif main:
        # 不认 side 的旧组件那样：主图跨上面一整行，其余在下面一行（2026-12-09 联调看到的那一版）
        others = [r for r in seq if r != main]
        rows, cols = 2, max(1, len(others))
        cells[main] = [0, 0]
        if cols > 1:
            spans[main] = [1, cols]
        for i, r in enumerate(others):
            cells[r] = [1, i]
    else:
        rows, cols = 1, len(seq)
        for i, r in enumerate(seq):
            cells[r] = [0, i]
    ops = []
    for r in seq:
        row, col = cells[r]
        h, w = spans.get(r, [1, 1])
        x, y = 1.0 + col * CELL_W, 1.0 + row * CELL_H
        ops.append(
            {
                "op": "panel.place",
                "ref": r,
                "x": x,
                "y": y,
                "w": w * CELL_W - 2,
                "h": h * CELL_H - 2,
            }
        )
        ops.append({"op": "label.place", "ref": r, "x": x + 0.5, "y": y + 0.5})
    out = {
        "ops": ops,
        "grid": {
            "rows": rows,
            "cols": cols,
            "cells": cells,
            "col_ratios": [1.0] * cols,
            "row_ratios": [1.0] * rows,
            "spans": spans,
        },
    }
    if any(payload.get(k) is not None for k in ("order", "groups", "span")):
        out["intent"] = {"applied": True, "reason": None}
    return out
