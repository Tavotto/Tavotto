"""原生元素的零件写法（评测标准答案的主线，ADR 0223 §一修订）：只用形状 / 箭头 / 文字三种免费条目，**不用内置图元**。

约定（这就是「易编辑」的样子）：
- **位置只用锚点**：根零件锚在示意图框左上角 `O(x, y)`（框内相对毫米），其余零件锚在已有零件的方位点上，没有绝对坐标。
- **语义命名**：每个零件有稳定的名字（`mem`、`rec_head`……），同一零件的几块同前缀；全部进同一个示意图框，并按 `block` 分到命名分组里。
- **最小充分对象**：矩形 / 椭圆 / 三角 / 菱形 / 一段线；文字永远是活字、一个标签一个文字框。
- **配色按角色**：颜色取自 `hx_palette` 的角色（调色板 C），不在零件里另写。
"""

from __future__ import annotations

from hx_common import A
from hx_palette import ARROW, TEXT, role_style


def O(x: float, y: float) -> dict:  # noqa: E743
    """示意图框内的相对位置（框左上角起算，毫米）。根零件用它，其余零件锚在别的零件上。"""
    return A("frm", "nw", (x, y))


def shp(name, shape, at, size, role, *, attach="center", block=None, stroke=None, fill=None):
    st = role_style(role)
    it = {
        "kind": "shape",
        "name": name,
        "shape": shape,
        "at": at,
        "size_mm": list(size),
        "attach": attach,
        "frame": "frm",
        "color": st["color"],
        "fill": fill if fill is not None else st["fill"],
        "strokePt": stroke if stroke is not None else st["strokePt"],
    }
    if block:
        it["block"] = block
    return it


def ln(name, a, b, *, head="none", role=None, block=None, stroke=None):
    """一段线 / 箭头：两端都是锚点（端点从创建起就锚在对象上，对象移动时跟着走）。"""
    it = {
        "kind": "arrow",
        "name": name,
        "from": a,
        "to": b,
        "head": head,
        "frame": "frm",
        "color": role_style(role)["color"] if role else ARROW,
        "strokePt": stroke if stroke is not None else (1.0 if head != "none" else 0.95),
    }
    if block:
        it["block"] = block
    return it


def arrow(name, a, b, **kw):
    return ln(name, a, b, head="end", **kw)


def lab(name, s, at, attach="w", size=7):
    return {
        "kind": "text",
        "name": name,
        "text": s,
        "at": at,
        "attach": attach,
        "frame": "frm",
        "sizePt": size,
        "color": TEXT,
    }


# ------------------------------------------------------------------ 零件（返回条目列表；主条目叫 `name`，其余 `name_xxx`）


def membrane(name, at, length, *, attach="nw", block="细胞膜"):
    """双层膜：一条浅米色带 + 疏水核心。主条目 `name` 是整条带（锚点 n/s/w/e/center 可用）。"""
    return [
        shp(name, "rect", at, (length, 5.2), "membrane", attach=attach, block=block),
        shp(
            f"{name}_core",
            "rect",
            A(name, "center"),
            (length - 1.6, 2.2),
            "membrane",
            block=block,
            stroke=0.25,
            fill="#FFF6E8",
        ),
    ]


def receptor(name, mem, fx, length, *, block="细胞膜", dimer=False):
    """跨膜受体：一根杆穿过膜 + 胞外头 + 胞内脚。杆的中心落在膜的 `fx`（0–1）处。"""
    out = [
        shp(
            f"{name}",
            "rect",
            A(mem, "nw", (fx * length, 2.6)),
            (2.0, 16.0),
            "membrane_protein",
            block=block,
        ),
        shp(
            f"{name}_head",
            "ellipse",
            A(name, "n", (0, 1.2)),
            (6.0, 6.0),
            "membrane_protein",
            attach="s",
            block=block,
        ),
        shp(
            f"{name}_foot",
            "ellipse",
            A(name, "s", (0, -1.6)),
            (5.0, 5.4),
            "membrane_protein",
            attach="n",
            block=block,
        ),
    ]
    if dimer:
        out.append(
            shp(
                f"{name}_head2",
                "ellipse",
                A(f"{name}_head", "e", (-1.2, 1.0)),
                (5.0, 5.0),
                "membrane_protein",
                attach="w",
                block=block,
            )
        )
    return out


def channel(name, mem, fx, length, *, block="细胞膜", is_open=True):
    gap = 2.4 if is_open else 0.4
    return [
        shp(
            f"{name}_l",
            "rect",
            A(mem, "nw", (fx * length - gap / 2 - 1.6, 2.6)),
            (3.2, 8.0),
            "membrane_protein",
            block=block,
        ),
        shp(
            f"{name}_r",
            "rect",
            A(mem, "nw", (fx * length + gap / 2 + 1.6, 2.6)),
            (3.2, 8.0),
            "membrane_protein",
            block=block,
        ),
    ]


def pump(name, mem, fx, length, *, block="细胞膜"):
    return [
        shp(
            f"{name}_l",
            "ellipse",
            A(mem, "nw", (fx * length - 2.2, 2.6)),
            (4.0, 9.0),
            "membrane_protein",
            block=block,
        ),
        shp(
            f"{name}_r",
            "ellipse",
            A(mem, "nw", (fx * length + 2.2, 2.6)),
            (4.0, 9.0),
            "membrane_protein",
            block=block,
        ),
    ]


def dot(name, at, d, role="soluble", *, attach="center", block=None):
    return shp(name, "ellipse", at, (d, d), role, attach=attach, block=block)


def blob(name, at, w, h, role="soluble", *, attach="center", block=None):
    return shp(name, "ellipse", at, (w, h), role, attach=attach, block=block)


def nucleus(name, at, d, *, attach="center", block="细胞核", pores=True):
    block = block if pores else None  # 没有核孔时核只有一个成员：框下的块不留单成员组
    out = [
        shp(
            name,
            "ellipse",
            at,
            (d, d * 0.92),
            "organelle",
            attach=attach,
            block=block,
            fill="#FFFFFF",
        )
    ]
    for i, (dx, dy) in enumerate(
        [(0, -0.46 * d), (0.5 * d, 0), (0, 0.46 * d), (-0.5 * d, 0)] if pores else []
    ):
        out.append(
            shp(
                f"{name}_pore{i + 1}",
                "ellipse",
                A(name, "center", (dx, dy)),
                (1.4, 1.4),
                "organelle",
                block=block,
                fill="#1B654C",
            )
        )
    return out


def mito(name, at, w, *, attach="center", block="线粒体"):
    h = w / 2
    out = [
        shp(name, "ellipse", at, (w, h), "organelle", attach=attach, block=block),
        shp(
            f"{name}_in",
            "ellipse",
            A(name, "center"),
            (w - 3.0, h - 3.0),
            "organelle",
            block=block,
            fill="#FFFFFF",
        ),
    ]
    for i, dx in enumerate((-0.22 * w, 0.0, 0.22 * w)):
        out.append(
            shp(
                f"{name}_crista{i + 1}",
                "rect",
                A(name, "center", (dx, 0)),
                (1.0, h - 4.4),
                "organelle",
                block=block,
            )
        )
    return out


def stack(name, at, w, n, role="organelle", *, h=1.8, gap=1.0, block=None, attach="nw"):
    """n 层扁平膜囊（高尔基 / 内质网）：一层一个矩形，每层锚在上一层下面。"""
    out = [shp(f"{name}1", "rect", at, (w, h), role, attach=attach, block=block)]
    for i in range(2, n + 1):
        out.append(
            shp(
                f"{name}{i}",
                "rect",
                A(f"{name}{i - 1}", "sw", (0, gap)),
                (w, h),
                role,
                attach="nw",
                block=block,
            )
        )
    return out


def beads(name, at, n, d, role="organelle", *, step=None, block=None):
    """一串珠子（微丝 / 微管 / mRNA）：第一颗锚在 `at`，其余依次锚在前一颗右边。"""
    step = step or d * 0.9
    out = [dot(f"{name}1", at, d, role, attach="w", block=block)]
    for i in range(2, n + 1):
        out.append(
            dot(f"{name}{i}", A(f"{name}{i - 1}", "center", (step, 0)), d, role, block=block)
        )
    return out
