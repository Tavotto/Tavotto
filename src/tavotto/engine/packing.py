"""把一个小单元（通常是球）堆成立体的一块，或密排成一个截面（ADR 0223 修订 2026-12-23）。

只算每个单元的中心与先后（先画的在后面、被后画的挡住），不管单元是什么：原子、颗粒、细胞、砂石、气泡都一样。
坐标是毫米、y 向下，以整块的参考点为原点。纯标准库、结果只由参数决定（同样的参数每次一样）。"""

from __future__ import annotations

import random

#: 等距视角：一格在横、纵方向的投影，一层的高度（都乘单元间距）
ISO_X, ISO_Y, ISO_Z = 0.866, 0.45, 0.8
#: 横长的板往后退一排：右移、上移多少个单元
SLAB_X, SLAB_Y = 0.5, 0.42
#: 密排截面的行距（乘单元间距）
ROW = 0.866
MAX_SIDE, MAX_LAYERS, MAX_COLS, MAX_ROWS = 24, 12, 60, 24


def stack(
    cols: int, rows: int, layers: int, step: float, keep: float = 1.0, seed: str = ""
) -> list[tuple[float, float]]:
    """cols × rows × layers 的一块，从左上方斜着看。原点 = 最下面一层的中心。

    里面看不见的单元不给（只留顶上两层与朝前两侧的两排），`keep` < 1 = 只留这么多比例（稀疏地散在表面）。"""
    rnd = random.Random(seed)
    out = []
    if cols > 1.5 * rows:  # 横长的板：正面平放、纵深往右后方退；45° 斜看会成一根斜条
        for k in range(layers):
            for j in range(rows):
                for i in range(cols):
                    if not (k == layers - 1 or j == rows - 1 or i == cols - 1):
                        continue
                    if keep < 1.0 and rnd.random() >= keep:
                        continue
                    u, v = i - (cols - 1) / 2, j - (rows - 1) / 2
                    out.append(((u - v * SLAB_X) * step, (v * SLAB_Y - k * ISO_Z) * step))
        return out
    for k in range(layers):
        shown = k >= layers - 2
        for s in range(cols + rows - 1):
            for i in range(max(0, s - rows + 1), min(cols, s + 1)):
                j = s - i
                if not (shown or i >= cols - 2 or j >= rows - 2):
                    continue
                if keep < 1.0 and rnd.random() >= keep:
                    continue
                u, v = i - (cols - 1) / 2, j - (rows - 1) / 2
                out.append(((u - v) * step * ISO_X, (u + v) * step * ISO_Y - k * step * ISO_Z))
    return out


def rest_on(below_layers: int, below_step: float, step: float) -> float:
    """上面那块的最下层，比下面那块的最下层高出多少。"""
    return (below_layers - 1) * below_step * ISO_Z + (below_step + step) / 2 * ISO_Z


def pack(heights: list[float], cols: int, step: float) -> list[tuple[float, float]]:
    """密排截面：`heights` 是从左到右各处堆几行（均匀取样、中间线性过渡）。原点 = 最下一行的左端。"""

    def tall(c: int) -> float:
        if len(heights) == 1 or cols == 1:
            return heights[0]
        t = c / (cols - 1) * (len(heights) - 1)
        i = min(int(t), len(heights) - 2)
        return heights[i] + (heights[i + 1] - heights[i]) * (t - i)

    out = []
    for r in range(MAX_ROWS):
        for c in range(cols):
            if r < round(tall(c)):
                out.append((c * step + (step / 2 if r % 2 else 0.0), -r * step * ROW))
    return out


def spots(rep: dict, step: float, seed: str) -> list[tuple[float, float]]:
    """`repeat` 的 `stack` / `pack` 写法 → 各单元的中心。"""
    if "stack" in rep:
        return stack(*rep["stack"], step, rep.get("keep", 1.0), seed)
    return pack(rep["heights"], rep["pack"], step)


def clean(rep: object) -> dict | None:
    """写法对不对：`{"stack": [cols, rows, layers], "keep"?}` 或 `{"pack": cols, "heights": [...]}`；数值夹进范围，认不出回 None。"""

    def num(v: object) -> bool:
        return isinstance(v, int | float) and not isinstance(v, bool) and v == v

    if not isinstance(rep, dict):
        return None
    if (
        isinstance(rep.get("stack"), list)
        and len(rep["stack"]) == 3
        and all(map(num, rep["stack"]))
    ):
        top = (MAX_SIDE, MAX_SIDE, MAX_LAYERS)
        out: dict = {"stack": [min(max(int(v), 1), m) for v, m in zip(rep["stack"], top)]}
        if num(rep.get("keep")):
            out["keep"] = min(max(float(rep["keep"]), 0.0), 1.0)
        return out
    hs = rep.get("heights")
    if num(rep.get("pack")) and isinstance(hs, list) and hs and all(map(num, hs)):
        return {
            "pack": min(max(int(rep["pack"]), 1), MAX_COLS),
            "heights": [min(max(float(h), 0.0), MAX_ROWS) for h in hs[:MAX_COLS]],
        }
    return None


def extent(pts: list[tuple[float, float]], size: float) -> list[float] | None:
    """这些单元占的外框 `[x, y, w, h]`。"""
    if not pts:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return [
        min(xs) - size / 2,
        min(ys) - size / 2,
        max(xs) - min(xs) + size,
        max(ys) - min(ys) + size,
    ]
