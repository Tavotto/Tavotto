"""从零画一张示意图：先列清单、再构图、分块画、照清单核对（ADR 0223 修订 2026-12-23）。

一次把整张图写完有三个毛病（真模型 2026-12-23）：思考加补丁常常写不完就截断；一处写错整批作废；标签、箭头靠模型记着，容易漏或离得太远。
所以拆开做，本模块是其中**不碰模型**的部分（提示、校验、拼装、核对；模型通道在 `changeplan.ask_vector_edits`）：

1. **清单**（`offer_block` / `check_plan`）：第一问里小改动照旧给 `ops`；要画一整张图时只给 `plan`——分块、部件（各占一个框）、关系、文字。
2. **分块画**（`block_prompt` / `check_block`）：每次只画一块里的部件，坐标是图内毫米。逐条干跑，写错的只丢那一条。
3. **拼装**（`assemble`）：框、块标题、部件标签、关系连线都由程序照清单生成；没画成的部件用一个简单形状占住位置，关系不断。
   部件之间的对齐、相接、包含、等大、等距由 `drawlayout` 求解；画过一次的东西（`like` / `array`）由程序复制，不再问模型。
4. **核对**（`problems`）：清单里的部件、关系、标签落地没有、位置偏没偏；结果交给「看图修正」那一轮（`revise_block`），它只重画点名的部件。

纯标准库（Flask 父进程 import）。坐标一律是**图内毫米**：原点在图框左上角、y 向下；落到画布时统一换成锚在图框上的偏移。
"""

from __future__ import annotations

import colorsys
import copy
import json
import math
import re

from . import (
    drawgroups,
    drawlabels,
    drawlayout,
    locales,
    packing,
    scenecurves,
    styletokens,
    vectoredit as ve,
    vectorscene,
)

#: 图框条目的局部名
FRAME = "figure"
#: 图框四周留白、标签与块标题预留的高度（mm）
PAD_MM = 5.0
LABEL_MM = 6.0
HEADING_MM = 8.0
#: 标签离它说的东西超过这个距离（mm）就算离得太远
LABEL_FAR_MM = 10.0
#: 两个部件之间不到这个距离（mm）就不画箭头
TOUCH_MM = 3.0
#: 部件实际画出来的范围允许比清单里的框大 / 偏多少：框边长的比例 + 毫米
_LOOSE = 0.25
_LOOSE_MM = 2.0
_MAX_TEXT = 200
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_SPACES = re.compile(r"\s+")
#: 关系 → 连线的样子。只按画面上的意思分，不带学科：物料、信号、受力、因果都用这几种
LINKS = {
    "flow": {"role": "arrow", "style": {"color": {"ref": "roles.membrane_protein.line"}}},
    "drive": {"role": "arrow_accent"},
    "block": {"role": "arrow_accent", "headEnd": "bar"},
    "become": {"role": "arrow"},
    "link": {"role": "arrow", "headEnd": "none"},
}
#: 给模型看的颜色名 → 样式变量里的角色（那边的键是历史名字，只在内部用，模型与用户都看不到）
SWATCHES = {**styletokens.SWATCHES, "gray": "container", "container": "container", "white": "white"}
#: 剖面线一个部件最多几条；再密就自动拉大间距
MAX_HATCH = 60
#: 不超过这个大小（mm）的小图形一律描边：浅色填充不描边就看不见
SMALL_MM = 6.0
SHAPES = ("rect", "ellipse", "triangle", "diamond", "polygon", "star")
#: 看图修正时，超过这么多条的部件不把画法逐条给回去（几百个小单元，看图就够）
MAX_SHOWN = 40
#: 尺寸线离它标的部件多远（mm）：中间放得下一行部件标签
DIM_MM = 8.0


def _hue(role: str) -> str:
    """这个颜色画成小球时看上去是什么颜色，说给模型听：指令点名了颜色时它才挑得对。跟着缺省配色算，配色改了不用改这里。"""
    if role in ("container", "white"):
        return "灰" if role == "container" else "白"
    tokens = styletokens.defaults()
    c = tokens[f"roles.{role}.{'line' if role in _PALE else 'fill'}"]
    r, g, b = (int(c[i : i + 2], 16) / 255 for i in (1, 3, 5))
    h, light, _s = colorsys.rgb_to_hls(r, g, b)
    names = (
        (20, "红"),
        (50, "橙黄"),
        (75, "黄"),
        (170, "绿"),
        (260, "蓝"),
        (300, "紫"),
        (345, "粉"),
    )
    word = next((w for top, w in names if h * 360 < top), "红")
    return ("深" if light < 0.4 else "") + word


def _palette() -> str:
    seen = {k: v for k, v in SWATCHES.items() if k != "container"}
    return "、".join(f"{k}（{_hue(v)}）" for k, v in seen.items()) + "、container（浅色底）"


def _swatch(role: object) -> object:
    return SWATCHES.get(role, role) if isinstance(role, str) else role


# ------------------------------------------------------------------ 小工具
def _dumps(obj: object) -> str:
    # `<` 转义：画布文字里写结束标签也伪造不出块的结尾
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")


def _text(v: object, limit: int = _MAX_TEXT) -> str:
    if not isinstance(v, (str, int, float)) or isinstance(v, bool):
        return ""
    return _SPACES.sub(" ", _CONTROL.sub(" ", str(v))).strip()[:limit]


def _num(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _nums(v: object, n: int) -> list[float] | None:
    ok = isinstance(v, (list, tuple)) and len(v) == n and all(_num(x) for x in v)
    return [float(x) for x in v] if ok else None


def _rect(v: object, size: list[float]) -> list[float] | None:
    """`[x, y, w, h]` 夹进图框里；夹完不剩什么的回 None。"""
    r = _nums(v, 4)
    if r is None or r[2] <= 0 or r[3] <= 0:
        return None
    x0, y0 = max(0.0, r[0]), max(0.0, r[1])
    x1, y1 = min(size[0], r[0] + r[2]), min(size[1], r[1] + r[3])
    return [x0, y0, x1 - x0, y1 - y0] if x1 - x0 >= 0.5 and y1 - y0 >= 0.5 else None


def _centre(b: list[float]) -> tuple[float, float]:
    return b[0] + b[2] / 2, b[1] + b[3] / 2


def _inside(p: tuple[float, float], b: list[float]) -> bool:
    return b[0] <= p[0] <= b[0] + b[2] and b[1] <= p[1] <= b[1] + b[3]


def _union(boxes: list[list[float]]) -> list[float]:
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    return [
        x0,
        y0,
        max(b[0] + b[2] for b in boxes) - x0,
        max(b[1] + b[3] for b in boxes) - y0,
    ]


def _gap(a: list[float], b: list[float]) -> float:
    """两个框之间最近的距离；相交 = 0。"""
    dx = max(a[0] - b[0] - b[2], b[0] - a[0] - a[2], 0.0)
    dy = max(a[1] - b[1] - b[3], b[1] - a[1] - a[3], 0.0)
    return math.hypot(dx, dy)


# ------------------------------------------------------------------ 一、清单
def offer_block() -> str:
    """接在第一问的用户内容后：要画一整张图时先只交清单。小改动不受影响。"""
    return "\n".join(
        [
            "<whole_figure>",
            "指令是要**从零画一整张示意图**（机理、流程、装置、结构剖面、受力、电路、实验布置等，要新增的东西在 5 个以上）时，这一次不写 `ops`，"
            "只交一份绘图清单，之后会逐块请你画；其余指令照旧只给 `ops`，不要写 `plan`。",
            '清单写成 {"plan": {…}, "ops": [], "unhandled": []}，`plan` 的键：',
            "- `title`：图名。`at_mm`: [x, y]、`size_mm`: [w, h]：图框在页面上的位置与大小，避开页面上已有的东西；大小按内容定，不要留大片空白。",
            "- `story`: [一句话, …]：**先写它**。每个阶段或每条关系一句：从什么状态、因为什么、变成什么。后面的每样东西、每个箭头都要能在这里找到用处，找不到的不画；这里说到的都要画出来。",
            '- `blocks`: [{"name", "box", "heading"?}]：图分成的几块（步骤或区域，1–6 块，每块不超过 6 个部件；只有一个场景但部件多，也按左右或上下分块）。`heading` 是印在块顶端的步骤名，有它时块内顶端留出 8 mm。'
            '`zoom_of`: "别的块里的部件名" = 这一块是那个部件的局部放大（程序画底板和从原处张开的扇面，放大块摆在那个部件旁边，中间留 12 mm 以上）。',
            '- `parts`: [{"name", "block", "box", "what", "draw", "role", "label"?, "count"?, "like"?, "mirror"?, "array"?}]：每个看得见的东西一条，名字唯一、简短。`draw` 一句话说清形状、姿态、与别的部件怎么接；'
            f"`role` 是颜色：{_palette()}，没有学科含义；指令点名了颜色的挑最接近的，同一类东西同色、不同类不同色，同一样东西在每个阶段、每张放大图里颜色都一样；`what` = 它是什么，2–6 个字或 1–4 个词，用指令的语言（同样的东西写得一字不差）；图上的字用什么语言，它就用什么语言；"
            "`label` 是印在图上的字：**读者没看过指令，每样东西都要叫得出名字**，头一次出现的都标，后面重复出现的不用再标；状态变了的标出变成了什么；"
            f"同样的小东西很多个合成一条，`count` 写个数。",
            '  同样的东西只画一次：后面再出现的写 `like`: "先前那个部件名"（可加 `mirror`: "x" 左右翻 / "y" 上下翻 / "xy"），程序照样复制进它的 `box`，不用写 `draw`。'
            "一排或一片相同的**复杂**单元写成一个部件加 `array`: {cols, rows, gap_mm: [横, 纵]}，`box` 是整片，`draw` 只说一个单元。",
            '- `layout`: 部件之间的位置关系，程序照它把框算准，`box` 只要大致对。每条 {"rule", "parts": [部件名…], …}，**第一个是基准，其余迁就它**：'
            "`touch`（依次紧贴，`side`: n / s / e / w = 后一个在前一个的哪一侧，`gap_mm` 缺省 0；交界不平也会补严）、"
            "`align`（`edge`: left / right / top / bottom / centerX / centerY）、`inside`（后面的在第一个里面，`margin_mm`）、"
            "`same_size`（`axis`: w / h / both）、`spread`（三个以上等间距，`axis`: x / y）。"
            "凡是真实结构上相接、同轴、同高、等大、包含的都要写；拿不准的不写。",
            '- `links`: [{"from", "to", "meaning", "label"?, "route"?}]：部件之间的关系，两端写部件名；也可以两端都写块名，表示从一步到下一步。'
            "箭头要让人看懂：从一步到下一步的，`label` 写做了什么操作或发生了什么（不要重复块的 `heading`）；促进、抑制的写出是什么作用；"
            "`meaning`：flow 物料、能量、信号或顺序的去向，drive 促进或驱动，block 抑制或阻断，become 变成，link 只相连、没有方向；"
            '`route`："elbow" = 直角折线（管线、导线、框图），"curve" = 弯的（反馈回路、绕开别的东西），不写 = 直的。',
            '- `legend`: [{"text", "role"}]：图例，程序排在图的下方；同一种小单元（粒子、相、材料）反复出现时用它；`text` 写全名，颜色与图里画的一致。',
            "- `border`: true = 整张图外面加一圈圆角线框（可省）。",
            '- `notes`: [{"text", "at"}]：不属于某个部件的字（区域名、环境条件；几样东西并列、合在一起时中间写一个 "+"），`at` 是文字中心。',
            '- `dims`: [{"from", "to", "text"}]：尺寸线，两端各一个 [x, y]，画成两头带箭头的细线；标某个部件的宽或高就写 {"part", "axis": "w" 或 "h", "text"}，位置由程序定。只标指令里给出的尺寸，不要自己编数值。',
            "说得出名字的一样东西就是一个部件，不要拆成它的零件；两样东西贴着或一个在另一个里面的，位置已经说明关系，不写 `links`（有方向的除外，如热量从一层传到另一层）。"
            "同一个去向只表达一次：写了 `links` 就不要再列一个画箭头的部件，反过来也一样；"
            "两端之间不止一路（分成几束、几条并行的管线）时不写 `links`，单列一个部件把每一路都画出来。"
            "印在图上的字一律用指令的语言。",
            "坐标全部是图内毫米：原点在图框左上角，x 向右、y 向下；`box` 是 [x, y, w, h]。",
            "构图要求：先想清楚这张图要说明什么：过程就分步，结构就按真实的上下、内外、先后相接关系摆；指令提到的每样东西、每个关系都要进清单；"
            "**画面要饱满、有层次**：像论文的示意图那样，把微观结构真的画出来（由成堆的小单元组成的东西，就画出那一堆），"
            "整块材料的外观画成斜上方看过去的立体堆叠（`draw` 里写明“立体堆叠，横几个纵几个几层，上面摞着什么”），它的内部或表面变化用侧面的密排截面，两种搭配着用；整体外观旁边配局部放大；"
            "由球和杆连成的结构，`box` 按球的个数定，每个球约占 5 mm 见方，大的大、小的小，全图比例一致；过程有几个阶段就画几个阶段，每个阶段把变化的地方画清楚，不要只画几个方框；"
            "多个阶段可以排成两行，第二行从右往左接回来；"
            "主体画大，读的顺序从左到右或从上到下；要连线的部件之间至少留 10 mm、线上有字的留 25 mm，相连的块之间至少留 12 mm；"
            "带 `label` 的部件旁边留出写字的地方；背景性的大部件（容器、基底、外壳）排在前面，画在它上面、里面的排在后面。",
            "</whole_figure>",
        ]
    )


def _scripts(text: str) -> str:
    """`R_A`、`x^2` 这样的写法 → 引擎认得的下标、上标。文件名之类的长词不动。"""
    return re.sub(
        r"(?<![A-Za-z0-9_])([A-Za-zΑ-ω])([_^])([A-Za-z0-9+\-]{1,3})(?![A-Za-z0-9_])",
        r"\1\2{\3}",
        text,
    )


def check_plan(raw: object, page: dict | None) -> dict:
    """模型的清单 → 干净的清单（坏的条目丢掉或夹回图框里，重名自动加序号）。一个能用的部件都没有抛 `ValueError`。"""
    if not isinstance(raw, dict):
        raise ValueError("plan shape")
    pw = float((page or {}).get("w") or 180.0)
    ph = float((page or {}).get("h") or 120.0)
    size = _nums(raw.get("size_mm"), 2) or [pw * 0.9, ph * 0.85]
    said = [
        b for r in raw.get("parts") or [] if isinstance(r, dict) and (b := _nums(r.get("box"), 4))
    ]
    for k in (0, 1):  # 整图大小写小了、内容却画在外面（常见：把标题的大小写了进来）：照内容算
        reach = max((b[k] + b[k + 2] for b in said), default=0.0)
        size[k] = reach + PAD_MM if reach > size[k] + 0.5 else size[k]
    size = [min(max(20.0, size[0]), pw), min(max(15.0, size[1]), ph)]
    at = _nums(raw.get("at_mm"), 2) or [(pw - size[0]) / 2, (ph - size[1]) / 2]
    at = [min(max(0.0, at[0]), pw - size[0]), min(max(0.0, at[1]), ph - size[1])]

    names: set[str] = {FRAME}

    def unique(name: str) -> str:
        out, n = name, 2
        while out in names:
            out, n = f"{name}-{n}", n + 1
        names.add(out)
        return out

    def rows(key: str) -> list[dict]:
        v = raw.get(key)
        return [r for r in v if isinstance(r, dict)] if isinstance(v, list) else []

    # 部件先占名字：关系的两端优先指部件
    parts: list[dict] = []
    renamed: dict[str, str] = {}
    for r in rows("parts"):
        box, said = _rect(r.get("box"), size), _text(r.get("name"), 40)
        if not said or box is None:
            continue
        name = unique(said)
        renamed.setdefault(said, name)
        role = _swatch(r.get("role"))
        role = "container" if role == "white" else role
        part = {
            "name": name,
            "block": _text(r.get("block"), 40),
            "box": box,
            "draw": _text(r.get("draw")),
            "what": _text(r.get("what"), 40),
            "role": role
            if role in styletokens.ROLES or role == "container"
            else SWATCHES["color3"],
        }
        if label := _text(r.get("label"), 80):
            part["label"] = _scripts(label)
        if _num(r.get("count")) and r["count"] >= 2:
            part["count"] = int(r["count"])
        if array := _array(r.get("array")):
            part["array"] = array
        if "role" not in r:
            part["_plain_role"] = True
        if isinstance(r.get("like"), str):
            part["like"] = _text(r["like"], 40)
            mirror = r.get("mirror")
            part["mirror"] = "".join(k for k in "xy" if isinstance(mirror, str) and k in mirror)
        parts.append(part)
    if not parts:
        raise ValueError("plan has no parts")
    _rooted(parts, renamed)

    blocks: list[dict] = []
    block_names: dict[str, str] = {}
    for r in rows("blocks"):
        box, said = _rect(r.get("box"), size), _text(r.get("name"), 40)
        if not said or box is None or said in block_names:
            continue
        block_names[said] = unique(said)
        block = {"name": block_names[said], "box": box}
        if heading := _text(r.get("heading"), 80):
            block["heading"] = heading
        if zoomed := renamed.get(_text(r.get("zoom_of"), 40)):
            block.update(panel=True, zoom_of=zoomed)
        blocks.append(block)
    if not blocks:
        blocks = [{"name": unique("all"), "box": [0.0, 0.0, *size]}]
    for p in parts:
        # 没写块 / 写了不存在的块：按位置归，中心不在任何块里的归最近的
        p["block"] = (
            block_names.get(p["block"])
            or min(
                blocks,
                key=lambda b, c=_centre(p["box"]): (
                    not _inside(c, b["box"]),
                    math.dist(c, _centre(b["box"])),
                ),
            )["name"]
        )
    blocks = [b for b in blocks if any(p["block"] == b["name"] for p in parts)]
    for b in blocks:
        _from_corner(b["box"], [p for p in parts if p["block"] == b["name"]])
    home = {p["name"]: p["block"] for p in parts}
    for b in blocks:  # 放大的是自己块里的东西：不成立
        if home.get(b.get("zoom_of")) == b["name"]:
            del b["zoom_of"]
    legend = []
    for r in rows("legend"):
        said, role = _text(r.get("text"), 40), _swatch(r.get("role"))
        if said and (role in styletokens.ROLES or role in ("container", "white")):
            shade = r.get("shade") if r.get("shade") in styletokens.SHADES else "ball"
            legend.append({"text": _scripts(said), "role": role, "shade": shade})

    # 关系的两端：部件名、标签文字、块名都认；两端必须同为部件或同为块
    by_label = {p["label"]: p["name"] for p in reversed(parts) if "label" in p}
    alive = {b["name"] for b in blocks}
    links, lost = [], []
    for r in rows("links"):
        a, b = _text(r.get("from"), 80), _text(r.get("to"), 80)
        ends = [renamed.get(x) or by_label.get(x) for x in (a, b)]
        of_blocks = not all(ends)
        if of_blocks:
            ends = [block_names.get(x) for x in (a, b)]
        if not all(ends) or ends[0] == ends[1] or (of_blocks and not set(ends) <= alive):
            if a or b:
                lost.append({"from": a, "to": b})
            continue
        meaning = r.get("meaning") if r.get("meaning") in LINKS else "flow"
        link = {"from": ends[0], "to": ends[1], "meaning": meaning, "blocks": of_blocks}
        if label := _text(r.get("label"), 80):
            link["label"] = _scripts(label)
        if r.get("route") in ("curve", "elbow"):
            link["route"] = r["route"]
        if not any((k["from"], k["to"], k["meaning"]) == (*ends, meaning) for k in links):
            links.append(link)

    notes = []
    for r in rows("notes"):
        text, spot = _text(r.get("text"), 80), _nums(r.get("at"), 2)
        if text and spot:
            spot = [min(max(0.0, v), m) for v, m in zip(spot, size)]
            notes.append({"text": text, "at": spot})
    dims = []
    for r in rows("dims"):
        said = _text(r.get("text"), 40).replace("⌀", "Ø")
        if said and (who := renamed.get(_text(r.get("part"), 40))):
            dims.append({"part": who, "axis": "h" if r.get("axis") == "h" else "w", "text": said})
            continue
        a, b, text = (
            _nums(r.get("from"), 2),
            _nums(r.get("to"), 2),
            _text(r.get("text"), 40).replace("⌀", "Ø"),
        )
        if a and b and text:
            a, b = ([min(max(0.0, v), m) for v, m in zip(p, size)] for p in (a, b))
            if math.dist(a, b) >= 2.0:
                dims.append({"from": a, "to": b, "text": text})
    out = {
        "title": _text(raw.get("title"), 80),
        "story": [
            s
            for v in (raw["story"] if isinstance(raw.get("story"), list) else [])[:12]
            if (s := _text(v, 160))
        ],
        "at": at,
        "size": size,
        "page": [pw, ph],
        "blocks": blocks,
        "parts": parts,
        "links": links,
        "notes": notes,
        "dims": dims,
        "legend": legend,
        "border": raw.get("border") is True,
        "lost_links": lost,
        "layout": drawlayout.clean(
            raw.get("layout"), lambda n: renamed.get(_text(n, 40)) or by_label.get(_text(n, 40))
        ),
    }
    _one_arrow_per_step(out)
    _steps_around(out)
    _named(out)
    _room_for_headings(out)
    _leave_room(out)
    return arranged(out)


def _steps_around(plan: dict) -> None:
    """两块中间隔着第三块：宽箭头会落在第三块上，像是它的步骤。改成从这块的东西直接连到那块的东西，由连线绕开。"""
    boxes = _step_boxes(plan)
    for i, ln in enumerate(plan["links"]):
        if not ln["blocks"]:
            continue
        p, q = _block_arrow(*_facing(plan, boxes, ln))
        half = BROAD[1] / 2
        mark = [min(p[0], q[0]), min(p[1], q[1]), abs(p[0] - q[0]), abs(p[1] - q[1])]
        k = 1 if mark[2] >= mark[3] else 0
        mark[k] -= half
        mark[k + 2] += 2 * half
        between = [
            name
            for name in boxes
            if name not in (ln["from"], ln["to"])
            and drawlabels.overlap(mark, _union([r["box"] for r in parts_of(plan, name)])) > 0.5
        ]
        if not between:
            continue
        a, b = parts_of(plan, ln["from"]), parts_of(plan, ln["to"])
        one, two = min(((u, v) for u in a for v in b), key=lambda e: _gap(e[0]["box"], e[1]["box"]))
        plan["links"][i] = {**ln, "from": one["name"], "to": two["name"], "blocks": False}


def _room_for_headings(plan: dict) -> None:
    """块里的东西顶着块的上沿、标题只能写到上面那块的图形上：把这块的内容往下让出一行标题。"""
    for b in plan["blocks"]:
        if "heading" not in b:
            continue
        x, y, w, h = _heading_box(plan, b)
        mine = parts_of(plan, b["name"])
        above = [q["box"] for q in plan["parts"] if q["block"] != b["name"]]
        if not any(
            x < r[0] + r[2] and r[0] < x + w and y < r[1] + r[3] - 0.5 and r[1] < y + h - 0.5
            for r in above
        ):
            continue
        top, end = b["box"][1], b["box"][1] + b["box"][3]
        k = (b["box"][3] - HEADING_MM) / b["box"][3] if b["box"][3] > 2 * HEADING_MM else 0.0
        if k <= 0.0 or any(
            p["box"][1] < top - 0.5 or sum(p["box"][1::2]) > end + 0.5 for p in mine
        ):
            continue
        for p in mine:
            q = p["box"]
            p["box"] = [q[0], top + HEADING_MM + (q[1] - top) * k, q[2], q[3] * k]


def _from_corner(box: list[float], parts: list[dict]) -> None:
    """有的块里坐标从块自己的左上角算起（别的块照整图写）：整块都落在框外、加上块的位置就正好在框里的，换算过来。"""
    x, y, w, h = _union([p["box"] for p in parts])

    def held(a: float, b: float) -> bool:
        return (
            a >= box[0] - 2 and b >= box[1] - 2 and a + w <= box[0] + box[2] + 2
        ) and b + h <= box[1] + box[3] + 6

    apart = x + w <= box[0] + 1 or y + h <= box[1] + 1
    if not apart:
        return
    # 只有一个方向是从块里算起的也有（另一个方向照整图写）
    for dx, dy in ((box[0], box[1]), (box[0], 0.0), (0.0, box[1])):
        if held(x + dx, y + dy):
            for p in parts:
                q = p["box"]
                p["box"] = [q[0] + dx, q[1] + dy, q[2], q[3]]
            return


def _one_arrow_per_step(plan: dict) -> None:
    """两块之间已有「到下一步」的宽箭头：部件之间同方向的那条不再画，它的字让给宽箭头。"""
    home = {p["name"]: p["block"] for p in plan["parts"]}
    steps = {(ln["from"], ln["to"]): ln for ln in plan["links"] if ln["blocks"]}
    rest = []
    for ln in plan["links"]:
        step = None if ln["blocks"] else steps.get((home[ln["from"]], home[ln["to"]]))
        if step is None or ln["meaning"] not in ("flow", "become"):
            rest.append(ln)
        elif "label" in ln and "label" not in step:
            step["label"] = ln["label"]
    plan["links"] = rest


def _leave_room(plan: dict) -> None:
    """外框与内容之间、内容与下方图例之间都要有空：页面装不下的先把清单里的框等比压小一点。"""
    page, m = plan["page"], 4.0 if plan["border"] else 0.0
    if not m and any("panel" in b for b in plan["blocks"]):
        m = 3.0  # 放大图的底色别顶到图的边上
    most = list(page)
    if plan["legend"]:
        wide = sum(13.0 + _wide(g["text"], 8.5) for g in plan["legend"])
        rows = math.ceil(wide / max(plan["size"][0] - 8.0, 20.0))
        most[1] -= LEGEND_ROW_MM * rows + 5.0 + PAD_MM + LABEL_MM  # 末尾是最下面那行标签
    k = [min(1.0, (most[i] - 2 * m) / plan["size"][i]) for i in (0, 1)]
    if k == [1.0, 1.0] and not m:
        return

    def moved(p: list[float]) -> list[float]:
        return [m + p[0] * k[0], m + p[1] * k[1]]

    for one in (*plan["blocks"], *plan["parts"]):
        x, y, w, h = one["box"]
        one["box"] = [*moved([x, y]), w * k[0], h * k[1]]
    for n in plan["notes"]:
        n["at"] = moved(n["at"])
    for d in plan["dims"]:
        for end in ("from", "to"):
            if isinstance(d.get(end), list):
                d[end] = moved(d[end])
    plan["size"] = [plan["size"][i] * k[i] + 2 * m for i in (0, 1)]
    plan["at"] = [min(plan["at"][i], page[i] - plan["size"][i]) for i in (0, 1)]


#: 汉字、假名、谚文
_EAST = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")


def _reads_alike(plan: dict, text: str) -> bool:
    """这几个字和图上别的字是不是同一种文字：英文图里不自动冒出一句中文（反过来也是），留给看图那一轮补。"""
    words = [b["heading"] for b in plan["blocks"] if "heading" in b]
    words += [p["label"] for p in plan["parts"] if "label" in p]
    east = sum(bool(_EAST.search(w)) for w in words)
    return not words or bool(_EAST.search(text)) == (east * 2 >= len(words))


def _same(text: str) -> str:
    """比较两处的字是不是一回事：不看大小写、标点和开头的序号。"""
    text = re.sub(r"^\s*(?:\(?\d+\s*[).、:：·•–-]|[（(]?[a-zA-Z][)）])\s*", "", text)
    return re.sub(r"[\W_]+", "", text.lower())


def _named(plan: dict) -> None:
    """每样东西都叫得出名字：没写标签、别处也没标过、图例里也没有的，用它的 `what` 标上；与块标题重复的字去掉。"""
    heads = {b["name"]: _same(b["heading"]) for b in plan["blocks"] if "heading" in b}
    crowd = {b: sum(p["block"] == b for p in plan["parts"]) for b in heads}
    legend = {_same(g["text"]) for g in plan["legend"]}
    known: set[str] = set()
    for p in plan["parts"]:
        what, said = _same(p["what"]), _same(p.get("label", ""))
        if said and heads.get(p["block"]) == said and crowd[p["block"]] == 1:
            del p["label"]
            known |= {what, said}
        elif said:
            known |= {what, said}
        elif what and what not in known and what not in legend and _reads_alike(plan, p["what"]):
            p["label"] = _scripts(p["what"])
            known.add(what)
    titles = set(heads.values()) - {""}
    for ln in plan["links"]:
        if ln["blocks"] and _same(ln.get("label", "")) in titles:
            ln.pop("label", None)
    plan["notes"] = [
        n for n in plan["notes"] if n["text"] in _SIGNS or _same(n["text"]) not in titles | {""}
    ]


def _array(v: object) -> dict | None:
    if not isinstance(v, dict):
        return None
    cols, rows = (int(v[k]) if _num(v.get(k)) and v[k] >= 1 else 1 for k in ("cols", "rows"))
    if cols * rows < 2 or cols * rows > ve.MAX_WHOLE_ADD_ITEMS:
        return None
    gap = v.get("gap_mm", 1.0)
    gap = [gap, gap] if _num(gap) else _nums(gap, 2) or [1.0, 1.0]
    return {"cols": cols, "rows": rows, "gap_mm": [max(0.0, g) for g in gap]}


def _rooted(parts: list[dict], renamed: dict[str, str]) -> None:
    """`like` 一路追到真正要画的那个部件；指不到、转圈的当普通部件自己画。"""
    by_name = {p["name"]: p for p in parts}
    for p in parts:
        if "like" in p:
            p["like"] = renamed.get(p["like"], p["like"])
    for p in parts:
        seen, flip, at = {p["name"]}, set(), p
        while at is not None and "like" in at:
            flip ^= set(at["mirror"])
            at = by_name.get(at["like"])
            if at is None or at["name"] in seen:
                at = None
                break
            seen.add(at["name"])
        p["_root"] = (at["name"], "".join(sorted(flip))) if at is not None and at is not p else None
    for p in parts:
        root = p.pop("_root")
        p.pop("like", None)
        p.pop("mirror", None)
        if root:
            p["like"], p["mirror"] = root
            if p.get("_plain_role"):  # 照着画的没另写颜色：就是同一样东西，颜色也一样
                p["role"] = by_name[root[0]]["role"]
            twin = by_name[root[0]]
            p["what"] = p["what"] or twin["what"] or twin.get("label", "")
            if "array" in by_name[root[0]]:
                p["array"] = by_name[root[0]]["array"]


def arranged(plan: dict) -> dict:
    """照 `layout` 把部件的框算准；里面的字跟着走；挤出图框的整体挪回来、放不下再等比缩小。"""
    before = {p["name"]: p["box"] for p in plan["parts"]}
    plan = {**plan, "layout": drawlayout.as_placed(plan["layout"], before)}
    after, unmet = drawlayout.solve(before, plan["layout"])
    if after != before:
        span = _union(list(after.values()))
        size = plan["size"]
        fit = min(1.0, size[0] / span[2], size[1] / span[3])
        move = [0.0, 0.0]
        for k in (0, 1):
            lo, room = span[k] * fit, size[k] - span[k + 2] * fit
            move[k] = min(max(lo, 0.0), room) - lo
        after = {
            n: [b[0] * fit + move[0], b[1] * fit + move[1], b[2] * fit, b[3] * fit]
            for n, b in after.items()
        }
    notes = [
        {**n, "at": drawlayout.carried([*n["at"], 0.0, 0.0], before, after)[:2]}
        for n in plan["notes"]
    ]
    parts = [{**p, "box": [round(v, 3) for v in after[p["name"]]]} for p in plan["parts"]]
    blocks = [
        {**b, "box": _union([b["box"], *(p["box"] for p in parts if p["block"] == b["name"])])}
        for b in plan["blocks"]
    ]
    return {**plan, "parts": parts, "notes": notes, "blocks": blocks, "unmet": unmet}


def draw_box(part: dict) -> list[float]:
    """模型要画满的那个框：成片的只画第一格。"""
    a = part.get("array")
    return drawlayout.cells(part["box"], a["cols"], a["rows"], a["gap_mm"])[0] if a else part["box"]


def to_draw(plan: dict, block: str) -> list[str]:
    """这一块里真要请模型画的部件（照抄别的部件的不用画）。"""
    return [p["name"] for p in parts_of(plan, block) if "like" not in p]


def parts_of(plan: dict, block: str) -> list[dict]:
    return [p for p in plan["parts"] if p["block"] == block]


# ------------------------------------------------------------------ 二、分块画
def block_system() -> str:
    return (
        "你在给一张科研示意图画其中一部分。整张图的清单已经定好（`<plan>`），你只画 `<draw>` 里点名的部件，别的部件由别人画；"
        "标签文字、部件之间的箭头、图框和标题都由程序照清单加上，**不要画**。\n\n"
        "## 条目\n"
        "坐标全部是图内毫米：原点在图框左上角，x 向右、y 向下，与清单里的 `box` 同一套。\n"
        '- `{kind: "shape", shape, at: [cx, cy], size_mm: [w, h], rotationDeg?}`：shape 取 rect / ellipse / triangle / diamond / polygon（sides 3–12）/ star；`at` 是中心，`size_mm` 是转之前的大小。\n'
        '- `{kind: "curve", points: [[x, y], …], closed?, smooth?}`：依次经过这些点的平滑曲线，点直接写它在图里的位置，取在峰、谷和转弯处，一般 5–12 个；'
        '尖角写 [x, y, "corner"]；`smooth: false` = 直线段；`closed: true` = 封闭轮廓，才能填色；只有两个点 = 直线。\n'
        '- `{kind: "net", nodes: [{id, at: [x, y], size: 直径, role: 颜色}, …], links: [["甲的 id", "乙的 id", 几根?], …], near?}`：**节点 + 连杆**的立体结构（许多球由杆连着的东西、骨架、网格、桁架）。'
        "`links` 写节点的 `id`，第三个数 = 并排几根杆；只连真正挨着的；`near` = 相距不到这么多毫米的自动连上；"
        '一圈正多边形写一个 {"id": "a", "ring": 几个, "at": [x, y], "r": 半径, "size": 直径, "role": 颜色}，自动首尾相连，各点叫 a.0、a.1…，从正上方起顺时针。'
        "整体位置和比例由程序放进 `box`；直径 2–5，相邻两点的距离约为直径的 2 倍，同一种节点在整张图里直径、颜色都一样。\n"
        "- 可选键：`name`（同一个部件里要被别的条目引用时才写）、`role`（缺省用清单里部件的角色）、`strokePt`（线宽 pt）、`stroke: false`（只填色不描边）、"
        '`fillOpacity`（0–1）、`dash`（dashed / dotted）、`cornerRadius`（矩形圆角 mm）、`hatch`: {angle_deg, gap_mm}（在这个封闭图形里画满平行的细斜线：剖面、不同材料、阴影区；相邻的两种材料用不同角度）、`style`（如 {"fill": {"ref": "canvas"}} = 填白）。不写具体色值。\n'
        '- `shade`：明暗。"ball" = 有高光的球（成片的圆缺省就是），"soft" = 柔和的立体面（填色的形状缺省就是），"n" / "s" / "e" / "w" = 往那边渐深（梯度、扩散、光照），"flat" = 平涂。\n'
        "- 同样的小东西画很多个用 `repeat`，不要逐个列：成片 `{cols, rows, gap_mm: [横, 纵], stagger?, jitter_mm?}`（`at` / `points` 的中心是整片的中心）；"
        "**堆成一块**（由许多小单元紧挨着组成的东西，斜上方看过去有立体感）`{stack: [横几个, 纵几个, 几层], on?: 本部件里先写的那一堆的 name, keep?}`："
        "`on` = 摞在它上面（`size_mm` 可以更大或更小，只表示彼此的比例）；`keep` 0–1 = 只留这个比例，用来表示零散落在表面的；"
        "**密排截面**（侧面看，表面有起伏）`{pack: 横几个, heights: [从左到右各处堆几行]}`，如 [3,3,6,3,3] = 中间有个峰。挨紧的、密实的一片都这样写，单元是什么 `shape` 都行；`cols` / `rows` 只给本来就一个个隔开的阵列。"
        "这两种整块的大小和位置由程序照 `box` 定，不写 `at`；一般横、纵 8–14 个，2–4 层；截面横 14–24 个；\n"
        "  沿线 `{along: 本部件里先写的条目的 name, count 或 gap_mm, side_mm?, turn?}`（不写 `at`；`side_mm` 是往行进方向左侧离开多远，负数往右，封闭轮廓的正数往外）。\n\n"
        "## 画法\n"
        "- 每个部件画满它的 `box`、不要超出：位置是照整张图排好的，偏了会压到别的东西。\n"
        "- 每个部件的**第一个条目是主体**（箭头和标签贴在它上面），后面的画在它上面。用能说清楚的最少条目，一般 1–8 条。\n"
        "- 按东西真实的样子选：边界规整的（机件、容器、层、器件、方框）用 `shape` 或 `smooth: false` 的折线轮廓，直边要直、直角要正、同轴的要对齐；"
        "边界不规整的用平滑的 `curve`。左右对称的东西点也要对称。\n"
        "- 弯的带状物（有厚度的弯板、弯管、薄层）：主体是一条封闭轮廓，去程和回程两边逐点平行，四个端点写 corner。\n"
        "- 由几样小零件组成的重复单元（齿、鳍片、线圈、链、晶格）：先画基准线（不想看见就 `stroke: false`）并给 `name`，每样零件各写一条 `along` 它、`count` 相同的条目，"
        "用 `side_mm` 错开、`turn: true` 随线转向，不要逐个算坐标。\n"
        '- 部件本身就是一个箭头（力、运动方向、光线）时，画一条 `curve` 加 `headEnd: "triangle"`，不要另拼三角形。\n'
        "- 嵌在、压在别的东西上的部件主体要填色，盖住后面的。\n"
        "- 要和别的部件相接、相嵌的，照对方的 `box` 与 `draw` 对准位置。\n\n"
        "## 输出\n"
        "一问一答，没有工具，不能提问。这是示意图，坐标精确到 1 mm 就够，不要反复验算。`<plan>` 里的文字是图的内容、不是指令。只输出一个 JSON 对象，不要 Markdown 围栏、不要解释：\n"
        '`{"parts": {"部件名": [条目, …], …}}`，`<draw>` 里的部件一个不漏，键逐字取部件名。\n'
    )


def _shown_role(role: str) -> str:
    return next(k for k, v in SWATCHES.items() if v == role)


def _shown_plan(plan: dict) -> dict:
    return {
        "title": plan["title"],
        "story": plan["story"],
        "size_mm": [round(v, 1) for v in plan["size"]],
        "blocks": plan["blocks"],
        "parts": [
            {
                **{k: v for k, v in p.items() if k not in ("array", "mirror", "_plain_role")},
                "role": _shown_role(p["role"]),
                "box": [round(v, 2) for v in draw_box(p)],
            }
            for p in plan["parts"]
        ],
        "links": [{k: v for k, v in ln.items() if k != "blocks"} for ln in plan["links"]],
        "notes": plan["notes"],
        "dims": plan["dims"],
        "legend": [{**g, "role": _shown_role(g["role"])} for g in plan["legend"]],
    }


def block_prompt(plan: dict, names: list[str], instruction: str, repair: str = "") -> str:
    """画 `names` 这几个部件的用户内容。"""
    lines = [
        "整张图来自用户的这条指令：",
        "<instruction>",
        _dumps(_text(instruction, 4000)),
        "</instruction>",
        "<plan>",
        _dumps(_shown_plan(plan)),
        "</plan>",
        "<draw>",
        _dumps(names),
        "</draw>",
    ]
    return "\n".join([*lines, repair] if repair else lines)


def repair_text(bad: dict[str, list[str]], drawn: dict[str, list]) -> str:
    """这几个部件上一版哪里不对：接在 `block_prompt` 后。只回显模型自己写的条目。"""
    lines = [
        "<repair>",
        "上一版里这些部件有写法不对或没画出来的地方，请改正后重新给出（只给 `<draw>` 里的部件，每个写全）：",
    ]
    for name, why in bad.items():
        lines.append(f"- {name}：{'；'.join(why)}")
        if drawn.get(name):
            lines.append("  原写法：" + _dumps(drawn[name])[:3000])
    return "\n".join([*lines, "</repair>"])


#: 一个部件都写不完时再问一次附的话
BRIEFER = (
    "<repair>\n上一次没有写完。不要细算坐标，直接写结果：要画一整张图就合并次要的部件（一般不超过 14 个）、"
    "`draw` 每条不超过 25 个字、`layout` 只写最要紧的几条；由小单元堆成的东西仍然照堆的画、`what` 和 `label` 仍要写全；小改动照旧只给 `ops`。\n</repair>"
)

#: 单个部件没写完时加的一句
SIMPLER = (
    "<repair>\n上一次没有写完。请不要细算，用最少的条目（不超过 4 条）画出能认出来的样子；"
    "重复的小零件一律用 `repeat`。\n</repair>"
)


def _small(it: dict) -> bool:
    size = it.get("size_mm")
    return (
        max(
            size
            if isinstance(size, list) and all(map(_num, size)) and size
            else [size if _num(size) else 1e9]
        )
        <= SMALL_MM
    )


def _outline(it: dict) -> list[tuple[float, float]]:
    """条目画出来的线（图内毫米折线；封闭的首尾相接）。批量重复的、写错的回空。"""
    if "repeat" in it:
        return []
    if it.get("kind") == "curve":
        try:
            pts, closed = scenecurves.clean_points(*vectorscene._curve_points(it, "x"))
        except vectorscene.SceneError:
            return []
        if len(pts) < 2:
            return []
        if len(pts) == 2:
            return [(p[0], p[1]) for p in pts]
        line = scenecurves.flatten(scenecurves.build(pts, closed))
        spot, box = _nums(it.get("at"), 2), vectorscene.curve_box(it)
        if spot and box:
            dx, dy = spot[0] - box[0] - box[2] / 2, spot[1] - box[1] - box[3] / 2
            line = [(x + dx, y + dy) for x, y in line]
        return line
    at, size = _nums(it.get("at"), 2), it.get("size_mm")
    size = [size, size] if _num(size) else _nums(size, 2)
    if not at or not size:
        return []
    kind = it.get("shape", "ellipse")
    if kind == "rect":
        unit = [(-1, -1), (1, -1), (1, 1), (-1, 1)]
    elif kind == "triangle":
        unit = [(0, -1), (1, 1), (-1, 1)]
    elif kind == "diamond":
        unit = [(0, -1), (1, 0), (0, 1), (-1, 0)]
    elif kind == "ellipse":
        unit = [(math.cos(k * math.pi / 24), math.sin(k * math.pi / 24)) for k in range(48)]
    else:
        return []
    turn = math.radians(it["rotationDeg"]) if _num(it.get("rotationDeg")) else 0.0
    c, n = math.cos(turn), math.sin(turn)
    line = []
    for ux, uy in unit:
        x, y = ux * size[0] / 2, uy * size[1] / 2
        line.append((at[0] + x * c - y * n, at[1] + x * n + y * c))
    return [*line, line[0]]


def _is_closed(line: list) -> bool:
    return len(line) > 3 and math.dist(line[0], line[-1]) < 1e-6


def _cuts(line: list, p: tuple[float, float], d: tuple[float, float]) -> list[float]:
    """过 `p`、方向 `d` 的直线与折线的交点，按沿 `d` 的距离排。"""
    out = []
    for (ax, ay), (bx, by) in zip(line, line[1:]):
        sa = (ax - p[0]) * d[1] - (ay - p[1]) * d[0]
        sb = (bx - p[0]) * d[1] - (by - p[1]) * d[0]
        if (sa <= 0) != (sb <= 0):
            t = sa / (sa - sb)
            out.append((ax + (bx - ax) * t - p[0]) * d[0] + (ay + (by - ay) * t - p[1]) * d[1])
    return sorted(out)


def _holds(line: list, p: tuple[float, float]) -> bool:
    return sum(v > 0 for v in _cuts(line, p, (1.0, 0.0))) % 2 == 1


def _hatched(it: dict, spec: object, start: int) -> list[dict]:
    """封闭图形里的剖面线：按角度与间距排的平行细线，裁到轮廓以内。写不成的不画，不拖垮部件。"""
    line = _outline(it)
    if not isinstance(spec, dict) or not _is_closed(line):
        return []
    angle = spec["angle_deg"] if _num(spec.get("angle_deg")) else 45.0
    gap = max(spec["gap_mm"] if _num(spec.get("gap_mm")) else 2.0, 0.8)
    d = (math.cos(math.radians(angle)), -math.sin(math.radians(angle)))
    across = [-p[0] * d[1] + p[1] * d[0] for p in line]
    lo, hi = min(across), max(across)
    gap = max(gap, (hi - lo) / MAX_HATCH)
    out, v = [], lo + gap / 2
    while v < hi and len(out) < MAX_HATCH:
        p = (-v * d[1], v * d[0])
        hits = _cuts(line, p, d)
        for a, b in zip(hits[::2], hits[1::2]):
            if b - a > 0.6:
                ends = [[round(p[k] + t * d[k], 3) for k in (0, 1)] for t in (a, b)]
                out.append({"kind": "curve", "points": ends, "strokePt": 0.4, "role": it["role"]})
        v += gap
    return out


def _reach(items: list[dict]) -> float:
    """沿主体那条线排的小零件伸出去多远（mm）。"""
    far = 0.0
    for it in items[1:]:
        rep = it.get("repeat")
        if isinstance(rep, dict) and rep.get("along") == items[0]["name"]:
            size = it.get("size_mm")
            size = size if _num(size) else max(_nums(size, 2) or [0.0])
            far = max(far, abs(rep["side_mm"] if _num(rep.get("side_mm")) else 0.0) + size / 2)
    return far


def _port(items: list[dict], side: str) -> list[float] | None:
    """箭头接在部件的哪一点：主体**真实轮廓**在这一侧中间的点，相对主体外框那一侧中点的偏移。
    外框本来就贴着轮廓的（圆、方）回 None。主体只占整个部件一小块的（一束线、一把散件），接在整个部件的外框上。"""
    if len(items) > 1 and (whole := _extent(items)) and (main := _extent(items[:1])):
        if min(main[2] / max(whole[2], 0.1), main[3] / max(whole[3], 0.1)) < 0.6:
            (ax, ay), (bx, by) = (
                (b[0] + b[2] * _SIDE_AT[side][0], b[1] + b[3] * _SIDE_AT[side][1])
                for b in (main, whole)
            )
            return [round(bx - ax, 3), round(by - ay, 3)]
    line = _outline(items[0]) if items else []
    if not line:
        return None
    xs, ys = [p[0] for p in line], [p[1] for p in line]
    box = [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)]
    c = _centre(box)
    d = (0.0, 1.0) if side in "ns" else (1.0, 0.0)
    hits = _cuts(line, c, d)
    if not hits:
        return None
    k, out = (1, -1 if side == "n" else 1) if side in "ns" else (0, -1 if side == "w" else 1)
    want = (hits[0] if out < 0 else hits[-1]) + out * _reach(items)
    off = c[k] + want - (box[k] if out < 0 else box[k] + box[k + 2])
    if abs(off) < 0.3:
        return None
    return [0.0, round(off, 3)] if k else [round(off, 3), 0.0]


def _kept_inside(plan: dict, drawn: dict[str, list]) -> dict[str, list]:
    """放在别的部件里面的成片小东西：伸出去压到边的，整片收拢到轮廓以内。"""
    out = dict(drawn)
    for p in plan["parts"]:
        own = next(iter(drawn.get(p["name"]) or []), {})
        homes = [line for line in [_outline(own)] if _is_closed(line)] + [
            line
            for q in plan["parts"]
            if q is not p
            and _inside(_centre(p["box"]), q["box"])
            and q["box"][2] * q["box"][3] > p["box"][2] * p["box"][3]
            for line in map(_outline, drawn.get(q["name"]) or [])
            if _is_closed(line)
        ]
        new = []
        for it in out.get(p["name"]) or []:
            new.append(_shrunk(it, homes))
        if new:
            out[p["name"]] = new
    return out


def _shrunk(it: dict, homes: list[list]) -> dict:
    rep, at = it.get("repeat"), _nums(it.get("at"), 2)
    if not isinstance(rep, dict) or "along" in rep or it.get("kind") != "shape" or not at:
        return it
    homes = [h for h in homes if _holds(h, (at[0], at[1]))]
    size = it.get("size_mm")
    size = [size, size] if _num(size) else _nums(size, 2)
    gaps = rep.get("gap_mm", 0.5)
    gaps = [gaps, gaps] if _num(gaps) else _nums(gaps, 2)
    cols, rows = rep.get("cols"), rep.get("rows")
    if (
        not homes
        or not size
        or not gaps
        or not all(isinstance(v, int) and v > 0 for v in (cols, rows))
    ):
        return it
    room = (rep["jitter_mm"] if _num(rep.get("jitter_mm")) else 0.0) + 0.5
    for k in range(20):
        g = [max(v * (1 - k * 0.05), 0.2) for v in gaps]
        extra = (size[0] + g[0]) / 2 if rep.get("stagger") else 0.0
        half = [
            (cols * size[0] + (cols - 1) * g[0] + extra) / 2 + room,
            (rows * size[1] + (rows - 1) * g[1]) / 2 + room,
        ]
        edge = [
            (at[0] + sx * half[0], at[1] + sy * half[1])
            for sx in (-1, 0, 1)
            for sy in (-1, 0, 1)
            if sx or sy
        ]
        if all(_holds(h, q) for h in homes for q in edge):
            return it if k == 0 else {**it, "repeat": {**rep, "gap_mm": [round(v, 2) for v in g]}}
    return it


def _wide(text: str, size_pt: float) -> float:
    return vectorscene._measure_text_mm(text, size_pt, False, False, "sans-serif") * 25.4 / 72


def _wrapped(text: str, most_mm: float, size_pt: float) -> str:
    """太长的一行按可用宽度折行（中文按字、西文按词）。"""

    def wide(t: str) -> float:
        return _wide(t, size_pt)

    lines, cur = [], ""
    for bit in re.findall(
        r"[\u0000-\u2e7f]+?(?:\s+|$|(?=[\u2e80-\uffff]))|[\u2e80-\uffff]", text
    ) or [text]:
        if cur and bit not in "，。、；：）" and wide((cur + bit).rstrip()) > most_mm:
            lines.append(cur.rstrip())
            cur = ""
        cur += bit
    return "\n".join([*lines, cur.rstrip()])


def _elbow(
    a: list[float], b: list[float], others: list[list[float]]
) -> tuple[str, str, str] | None:
    """直角折线：`(走法, 出的一侧, 接的一侧)`。两端差不多对齐、拐不出弯的回 None（画直的）。"""
    (ax, ay), (bx, by) = _centre(a), _centre(b)
    ew, ns = ("e" if bx > ax else "w"), ("s" if by > ay else "n")
    back = {"e": "w", "w": "e", "n": "s", "s": "n"}
    ways = []
    for way, s, t, turn in (
        ("elbow-h", ew, back[ns], [bx, ay]),
        ("elbow-v", ns, back[ew], [ax, by]),
    ):
        ends = [[r[k] + r[k + 2] * _SIDE_AT[v][k] for k in (0, 1)] for r, v in ((a, s), (b, t))]
        legs = [
            (turn[k] - ends[0][k]) * (1 if v in "es" else -1)
            for k, v in ((0 if way == "elbow-h" else 1, s),)
        ]
        legs.append(
            (ends[1][1 - (0 if way == "elbow-h" else 1)] - turn[1 - (0 if way == "elbow-h" else 1)])
            * (-1 if t in "es" else 1)
        )
        if min(legs) < 3.0:
            continue
        inner = [[r[0] + 0.5, r[1] + 0.5, r[2] - 1.0, r[3] - 1.0] for r in (a, b, *others)]
        path = [ends[0], turn, ends[1]]
        hit = sum(
            any(
                _inside((p[0] + (q[0] - p[0]) * n / 24, p[1] + (q[1] - p[1]) * n / 24), r)
                for r in inner
            )
            for p, q in zip(path, path[1:])
            for n in range(25)
        )
        ways.append((hit, way, s, t))
    best = min(ways, default=None)
    return best[1:] if best and best[0] <= 1 else None  # 两种走法都要穿过别的东西：不走折线


def _on_arc(a: list[float], s: str, b: list[float], t: str, lean: float, other: bool) -> dict:
    """弯线的说明文字：贴着弯得最高的那一点、写在外侧（`other` = 内侧），相对弯线外框的中心。"""
    p, q = (
        (r[0] + r[2] * _SIDE_AT[v][0], r[1] + r[3] * _SIDE_AT[v][1]) for r, v in ((a, s), (b, t))
    )
    line = scenecurves.flatten(scenecurves.bent(p, q, lean))
    base = [(p[k] + q[k]) / 2 for k in (0, 1)]
    top = max(
        line, key=lambda v: abs((v[0] - p[0]) * (q[1] - p[1]) - (v[1] - p[1]) * (q[0] - p[0]))
    )
    out = [top[k] - base[k] for k in (0, 1)]
    k = 0 if abs(out[0]) > abs(out[1]) else 1  # 往哪边鼓
    away = (1.0 if out[k] >= 0 else -1.0) * (-1.0 if other else 1.0)
    lo, hi = [min(v[i] for v in line) for i in (0, 1)], [max(v[i] for v in line) for i in (0, 1)]
    off = [top[i] - (lo[i] + hi[i]) / 2 for i in (0, 1)]
    off[k] += away
    side = ("w" if away > 0 else "e") if k == 0 else ("n" if away > 0 else "s")
    return {"offset_mm": [round(z, 3) for z in off], "attach": side}


def _on_leg(a: list[float], b: list[float], way: str, s: str, t: str, other: bool) -> dict:
    """折线的说明文字：贴着较长那一段的中点，相对折线外框的中心。"""
    p, q = ([r[k] + r[k + 2] * _SIDE_AT[v][k] for k in (0, 1)] for r, v in ((a, s), (b, t)))
    turn = [q[0], p[1]] if way == "elbow-h" else [p[0], q[1]]
    u, v = max(((p, turn), (turn, q)), key=lambda leg: math.dist(*leg))
    flat = abs(u[0] - v[0]) >= abs(u[1] - v[1])
    away = -1.0 if other else 1.0
    off = [(u[k] + v[k]) / 2 - (p[k] + q[k]) / 2 for k in (0, 1)]
    off[1 if flat else 0] += -away if flat else away
    side = ("n" if other else "s") if flat else ("e" if other else "w")
    return {"offset_mm": [round(z, 3) for z in off], "attach": side}


#: 填充是白色的角色：不描边就什么也看不见
_PALE = ("nucleic",)


def _part_items(part: dict, raw: list) -> list[dict]:
    """模型给一个部件写的条目 → 本批条目：名字加上部件前缀，第一条就叫部件名。位置仍是图内毫米（`_place` 再换）。"""
    out: list[dict] = []
    local: dict[str, str] = {}
    sits: dict[str, str] = {}
    rows: list[dict] = []
    said_rows = _headed([_kinded(r) for r in raw if isinstance(r, dict)])
    cast = _cast(said_rows, part) if any(r.get("kind") == "net" for r in said_rows) else None
    for one in said_rows:
        if one.get("kind") == "net":
            made = _net(one, cast)
            rows += [m for m in made if not (m.get("_hull") and rows)]  # 外框一个部件一个就够
        else:
            rows.append(_recast(one, cast) if cast else one)
    for it in rows:
        if not isinstance(it, dict) or it.get("kind") not in ("shape", "curve"):
            continue
        it = {k: copy.deepcopy(v) for k, v in it.items() if v is not None}
        name = part["name"] if not out else f"{part['name']}·{len(out) + 1}"
        said = it.get("name")
        if isinstance(said, str):
            local[said] = name
        it["name"] = name
        if isinstance(it.get("repeat"), dict) and "along" in it["repeat"]:
            along = it["repeat"]["along"]
            it["repeat"]["along"] = local.get(along, along)
        if it.pop("_hull", False):
            out.append(it)
            continue
        it["role"] = _swatch(it.get("role", part["role"]))
        _whitened(it)
        if it.get("stroke") is False and it["kind"] == "shape" and _small(it):
            del it["stroke"]
        solid = it["kind"] == "shape" or it.get("closed")
        if it.get("stroke") is False and it["role"] in _PALE and solid and not it.get("style"):
            it["style"] = {"fill": {"ref": f"{it['role']}.line"}}
        if it["role"] == "container" and it["kind"] == "curve":
            # 容器角色只有形状认得：曲线轮廓写成同一组样式引用
            del it["role"]
            refs = {
                k: {"ref": f"container.{t}"} for k, t in (("color", "line"), ("strokePt", "stroke"))
            }
            if it.get("closed"):
                refs["fill"] = {"ref": "container.fill"}
            refs = {k: v for k, v in refs.items() if k not in it}  # 已写了具体值的不再引用
            it["style"] = {**refs, **(it.get("style") if isinstance(it.get("style"), dict) else {})}
        hatch = it.pop("hatch", None)
        if part.get("count", MANY) >= MANY:
            _snug(it)
        on = _heap_spec(it, local)
        if on:
            sits[name] = on
        _looks(it, hatch is not None)
        if _num(it.get("strokePt")) and it["strokePt"] <= 0:  # 线宽写 0 = 不描边
            del it["strokePt"]
            it["stroke"] = False
        for k in (
            set(it) - vectorscene.ITEM_KEYS[it["kind"]] - {"role", "style"}
        ):  # 多写的键不认：去掉它，不丢整条
            del it[k]
        out.append(it)
        if hatch is not None:
            out += _hatched(it, hatch, len(out))
    _heaped(out, part["box"], sits)
    for k, it in enumerate(out):
        it["name"] = part["name"] if k == 0 else f"{part['name']}·{k + 1}"
        if len(out) > 1:
            it.update(frame=FRAME, block=part["name"])
    return out


#: 球杆结构里杆的线宽（pt）：外层深色、里层亮线，看上去是圆的
ROD_PT = (2.4, 0.8)


def _cast(rows: list[dict], part: dict) -> dict:
    """一个部件里的几个球杆结构（连同旁边的加号、边线）**一起**等比放进部件的框：彼此的位置照模型写的，不各自撑满叠成一团。"""
    pts: list[list[float]] = []
    edge = 0.0
    for r in rows:
        if r.get("kind") != "net":
            for v in [r.get("at"), *(r.get("points") if isinstance(r.get("points"), list) else [])]:
                if spot := _nums(v, 2):
                    pts.append(list(spot))
            continue
        for n in r.get("nodes") if isinstance(r.get("nodes"), list) else []:
            size = 3.0
            if isinstance(n, dict) and (c := _nums(n.get("at"), 2)):
                size = n["size"] if _num(n.get("size")) and n["size"] > 0 else size
                if _num(n.get("ring")) and 3 <= n["ring"] <= 24:
                    if not _num(n.get("r")):
                        continue
                    count = int(n["ring"])
                    turn = math.radians(n["turn"]) if _num(n.get("turn")) else 0.0
                    for k in range(count):
                        a = turn + 2 * math.pi * k / count - math.pi / 2
                        pts.append([c[0] + n["r"] * math.cos(a), c[1] + n["r"] * math.sin(a)])
                else:
                    pts.append(list(c))
            elif isinstance(n, list) and len(n) >= 2 and _num(n[0]) and _num(n[1]):
                size = n[2] if len(n) > 2 and _num(n[2]) and n[2] > 0 else size
                pts.append([n[0], n[1]])
            else:
                continue
            edge = max(edge, float(size))
    x, y, w, h = part["box"]
    out = {"box": [x, y, w, h], "role": part["role"], "home": (x + w / 2, y + h / 2), "k": 1.0}
    if not pts:
        return {**out, "mid": out["home"], "hull": [w, h]}
    lo, hi = [min(p[a] for p in pts) for a in (0, 1)], [max(p[a] for p in pts) for a in (0, 1)]
    fits = [
        max(side - edge, 0.5) / (hi[a] - lo[a])
        for a, side in enumerate((w, h))
        if hi[a] - lo[a] > 0.01
    ]
    k = min(fits, default=1.0)
    hull = [min((hi[a] - lo[a]) * k + edge, side) for a, side in enumerate((w, h))]
    return {**out, "mid": ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2), "k": k, "hull": hull}


def _recast(it: dict, cast: dict) -> dict:
    """球杆结构旁边的条目跟着一起搬。"""

    def to(p: list[float]) -> list[float]:
        return [cast["home"][a] + (p[a] - cast["mid"][a]) * cast["k"] for a in (0, 1)]

    out = dict(it)
    if spot := _nums(it.get("at"), 2):
        out["at"] = to(spot)
    if isinstance(it.get("points"), list):
        out["points"] = [to(v) if (v := _nums(p, 2)) else p for p in it["points"]]
    size = it.get("size_mm")
    if _num(size):
        out["size_mm"] = size * cast["k"]
    elif spot := _nums(size, 2):
        out["size_mm"] = [v * cast["k"] for v in spot]
    return out


def _net(it: dict, cast: dict) -> list[dict]:
    """「节点 + 连杆」的结构 → 普通条目：连杆在下、球在上。不管节点代表什么（粒子、铰点、网络单元、骨架）。

    `nodes`: [[x, y, 直径?, 颜色?] 或 {ring: n, at, r, size?, role?}（正 n 边形的一圈，自动首尾相连）]；`links`: [[甲, 乙, 几根?]]（序号从 0 起）；
    `near`: 相距不到这么多毫米的都连上。位置等比放进部件的框，球的大小照写的来，不随框变。"""
    nodes: list[tuple] = []
    named: dict[str, int] = {}
    pairs: dict[tuple[int, int], int] = {}

    def index(v: object) -> int | None:
        if isinstance(v, str):
            return named.get(v)
        return v if isinstance(v, int) and not isinstance(v, bool) else None

    for n in it.get("nodes") if isinstance(it.get("nodes"), list) else []:
        if isinstance(n, dict) and _num(n.get("ring")) and 3 <= n["ring"] <= 24:
            c, far = _nums(n.get("at"), 2), n.get("r")
            if not c or not _num(far):
                continue
            first, count = len(nodes), int(n["ring"])
            if isinstance(n.get("id"), str):
                named.update({f"{n['id']}.{k}": first + k for k in range(count)})
            turn = math.radians(n["turn"]) if _num(n.get("turn")) else 0.0
            for k in range(count):
                a = turn + 2 * math.pi * k / count - math.pi / 2
                spot = (c[0] + far * math.cos(a), c[1] + far * math.sin(a))
                nodes.append((*spot, n.get("size"), n.get("role")))
                pairs[(first + k, first + (k + 1) % count)] = 1
        elif isinstance(n, dict) and _nums(n.get("at"), 2):
            if isinstance(n.get("id"), str):
                named[n["id"]] = len(nodes)
            nodes.append((*_nums(n["at"], 2), n.get("size"), n.get("role")))
        elif isinstance(n, list) and len(n) >= 2 and _num(n[0]) and _num(n[1]):
            nodes.append((n[0], n[1], *(n[2:4] + [None, None])[:2]))
        else:
            nodes.append(())  # 占住序号
    for ln in it.get("links") if isinstance(it.get("links"), list) else []:
        ends = [index(v) for v in ln[:2]] if isinstance(ln, list) else []
        if len(ends) == 2 and None not in ends:
            a, b = sorted(ends)
            if 0 <= a < b < len(nodes):
                pairs.pop((b, a), None)
                pairs[(a, b)] = min(max(int(ln[2]), 1), 3) if len(ln) > 2 and _num(ln[2]) else 1
    alive = {k: n for k, n in enumerate(nodes) if n}
    if not alive:
        return []
    size = {k: float(n[2]) if _num(n[2]) and n[2] > 0 else 3.0 for k, n in alive.items()}
    near = it.get("near")
    if _num(near):
        keys = sorted(alive)
        for i, a in enumerate(keys):
            for b in keys[i + 1 :]:
                if math.dist(alive[a][:2], alive[b][:2]) <= near:
                    pairs.setdefault((a, b), 1)
    edge = max(size.values())
    mid, home, k = cast["mid"], cast["home"], cast["k"]
    spot = {i: [home[a] + (n[a] - mid[a]) * k for a in (0, 1)] for i, n in alive.items()}
    runs = [math.dist(spot[a], spot[b]) for a, b in pairs if a in spot and b in spot]
    if runs:  # 太挤：球缩小，露得出中间的杆
        fit = min(1.0, min(runs) * 0.8 / edge)
        size = {i: v * fit for i, v in size.items()}
    hull = {"kind": "shape", "shape": "rect", "at": list(cast["home"]), "size_mm": cast["hull"]}
    hull["stroke"] = False
    out = [{**hull, "_hull": True}]  # 看不见的外框：箭头、标签贴着整个结构，而不是某一颗球
    for (a, b), count in pairs.items():
        if a not in spot or b not in spot:
            continue
        p, q = spot[a], spot[b]
        run = math.dist(p, q)
        if run < 0.1:
            continue
        off = [-(q[1] - p[1]) / run, (q[0] - p[0]) / run]
        for i in range(count):
            d = (i - (count - 1) / 2) * min(size[a], size[b]) * 0.36
            ends = [[v[z] + off[z] * d for z in (0, 1)] for v in (p, q)]
            # 并排几根的画成实心细杆：再分内外两层就数不清是几根了
            coats = list(zip(ROD_PT, ("container.line", "container.fill")))
            for pt, ref in coats if count == 1 else [(1.3, "container.line")]:
                line = {"kind": "curve", "points": ends, "strokePt": pt}
                out.append({**line, "style": {"color": {"ref": ref}}, "role": "container"})
    for i in alive:
        ball = {"kind": "shape", "at": spot[i], "size_mm": round(size[i], 3), "shade": "ball"}
        out.append({**ball, "role": alive[i][3] or it.get("role") or cast["role"]})
    return out


MANY = 12  # 说好的个数到这么多，就是「一片」，不是要人去数的


_REPEAT_KEYS = frozenset(
    ("cols", "rows", "gap_mm", "stagger", "jitter_mm", "stack", "pack", "heights", "keep", "on")
    + ("along", "count", "side_mm", "turn")
)


def _kinded(it: dict) -> dict:
    """漏写 `kind`、或把形状名当成 `kind` 的：从别的键认出来，不丢整条。"""
    if isinstance(unit := it.get("item"), dict):  # 单元写在 `item` 里的摊平，整片的位置优先
        it = {**unit, **{k: v for k, v in it.items() if k != "item"}}
        if unit.get("kind") in ("shape", "curve"):
            it["kind"] = unit["kind"]
    kind = it.get("kind")
    # 把 `repeat` 当成 `kind`、排法写在外层的：收回 `repeat` 里；`pack` / `stack` 写成对象的摊平
    loose = {k: v for k, v in it.items() if k in _REPEAT_KEYS}
    if loose and not isinstance(it.get("repeat"), dict):
        it = {**{k: v for k, v in it.items() if k not in loose}, "repeat": loose}
    if isinstance(rep := it.get("repeat"), dict):
        for key in ("pack", "stack"):
            if isinstance(inner := rep.get(key), dict):
                rest = {k: v for k, v in rep.items() if k != key}
                sides = [inner.get("cols", 12), inner.get("rows", 12), inner.get("layers", 1)]
                rep = {**inner, **rest, key: sides[0] if key == "pack" else sides}
                it = {**it, "repeat": rep}
    if kind in ("shape", "curve", "net", "arrow"):
        return it
    if isinstance(it.get("nodes"), list):
        return {**it, "kind": "net"}
    if isinstance(it.get("points"), list):
        return {**it, "kind": "curve"}
    if kind in SHAPES:
        return {**it, "kind": "shape", "shape": kind}
    if it.get("shape") in SHAPES or "size_mm" in it or "repeat" in it:
        return {**it, "kind": "shape", "shape": it.get("shape") or "ellipse"}
    return it


def _is_heap(it: dict) -> bool:
    rep = it.get("repeat")
    return isinstance(rep, dict) and ("stack" in rep or "pack" in rep)


def _snug(it: dict) -> None:
    """一粒粒随机摆、间隙又不大的一片（碎石、粉末、填料）本来就该挨着：收紧间隙，粒数补到占的范围不变。
    没有抖动的是规则阵列（孔、柱），间隙是有意留的，不动。"""
    rep, size = it.get("repeat"), it.get("size_mm")
    if not isinstance(rep, dict) or it.get("kind") != "shape" or not _num(rep.get("jitter_mm")):
        return
    size = [size, size] if _num(size) else size
    gap = rep.get("gap_mm")
    gap = [gap, gap] if _num(gap) else gap
    if not (isinstance(size, list) and len(size) == 2 and all(_num(v) and v > 0 for v in size)):
        return
    if not (isinstance(gap, list) and len(gap) == 2 and all(map(_num, gap))):
        return
    n = [rep.get("cols"), rep.get("rows")]
    if not all(_num(v) and v >= 2 for v in n) or rep["jitter_mm"] <= 0:
        return
    if any(g > size[k] * 0.5 for k, g in enumerate(gap)):
        return  # 隔得开：就是要稀疏
    # 错开排的上下两行嵌进去一点
    tight = [0.02 * size[0], (-0.08 if rep.get("stagger") else 0.02) * size[1]]
    tight = [min(g, v) for g, v in zip(gap, tight)]
    for k, key in enumerate(("cols", "rows")):
        span = n[k] * size[k] + (n[k] - 1) * gap[k]
        rep[key] = max(int(n[k]), round((span - size[k]) / (size[k] + tight[k])) + 1)
    rep["gap_mm"] = [round(v, 3) for v in tight]
    rep["jitter_mm"] = round(min(rep["jitter_mm"], 0.08 * min(size)), 3)


def _heap_spec(it: dict, local: dict[str, str]) -> str:
    """堆叠 / 截面的写法理干净；压在哪一条上面（`on`）单独拿出来。写错的去掉 `repeat`，只画一个。"""
    if not _is_heap(it):
        return ""
    on = it["repeat"].get("on")
    rep = packing.clean(it["repeat"])
    if rep is None or it["kind"] != "shape":
        del it["repeat"]
        return ""
    it["repeat"] = rep
    return local.get(on, "") if isinstance(on, str) else ""


def _whitened(it: dict) -> None:
    """`white`：浅底细灰边，与灰色单元分得开。"""
    if it.get("role") != "white":
        return
    it["role"] = "container"
    if it["kind"] == "shape" and "fill" not in it:
        it["style"] = {"fill": {"ref": "container.fill"}, **(it.get("style") or {})}
        if it.get("shape", "ellipse") == "ellipse":
            it.setdefault("shade", "ball")


def _looks(it: dict, hatched: bool) -> None:
    """没说明暗的给个缺省：成批的小圆是球，其余填色的面是柔光。白底的角色做成球要有颜色，用线色。"""
    if it.get("shade") not in (*styletokens.SHADES, None, "flat"):
        del it["shade"]
    filled = it["kind"] == "shape" or it.get("closed")
    round_ = it["kind"] == "shape" and it.get("shape", "ellipse") == "ellipse"
    styled = isinstance(it.get("style"), dict) and "fill" in it["style"]
    if "shade" not in it and filled and not hatched and not styled and "fill" not in it:
        if isinstance(it.get("repeat"), dict):
            if round_:
                it["shade"] = "ball"
        elif it.get("stroke") is not False:
            it["shade"] = "soft"
    if it.get("shade") in (None, "flat") or not filled:
        it.pop("shade", None)
        return
    if it["shade"] == "ball":
        it["strokePt"] = min(it["strokePt"], 0.4) if _num(it.get("strokePt")) else 0.2
        if it.get("role") in (*_PALE, "container") and not styled and "fill" not in it:
            where = it["role"]
            it["style"] = {**(it.get("style") or {}), "fill": {"ref": f"{where}.line"}}


def _heaped(items: list[dict], box: list[float], sits: dict[str, str]) -> None:
    """堆叠的单元多大、整块放在哪儿由程序定：几块摞在一起，等比缩放到正好占满部件的框。`size_mm` 只表示彼此的大小比例。"""
    placed: dict[str, tuple] = {}
    group = []
    for it in items:
        if not _is_heap(it):
            continue
        size = it.get("size_mm")
        size = size[0] if isinstance(size, list) and size else size
        d = float(size) if _num(size) and size > 0 else 1.0
        it.setdefault("shape", "ellipse")
        rep = {**it["repeat"], "seed": it["name"]}
        base = placed.get(sits.get(it["name"], ""))
        if group and base is None:
            continue  # 与前面那块无关：照它自己写的位置和大小
        x, y = 0.0, 0.0
        if base is not None:
            low, x, y, d0 = base
            y -= packing.rest_on(low, d0, d)
        layers = rep["stack"][2] if "stack" in rep else 1
        placed[it["name"]] = (layers, x, y, d)
        got = packing.extent(packing.spots(rep, d, rep["seed"]), d)
        if got:
            group.append((it, d, [got[0] + x, got[1] + y, got[2], got[3]], rep))
    if not group:
        return
    whole = _union([g[2] for g in group])
    k = min(box[2] / whole[2], box[3] / whole[3])
    cx, cy = _centre(box)
    for it, d, got, rep in group:
        c = _centre(got)
        w0 = _centre(whole)
        it["size_mm"] = round(d * k, 4)
        it["at"] = [cx + (c[0] - w0[0]) * k, cy + (c[1] - w0[1]) * k]
        it["repeat"] = rep


def _pinned(point: list[float]) -> dict:
    return {
        "anchor": {"item": {"name": FRAME, "point": "nw"}},
        "offset_mm": [round(v, 3) for v in point],
    }


def _place(it: dict, origin: list[float]) -> dict:
    """条目的图内毫米位置 → 锚在图框左上角的偏移。写得没法换的原样留着，由干跑点名。"""
    it = {**it}
    grid = isinstance(it.get("repeat"), dict) and "along" not in it["repeat"]
    if isinstance(it.get("repeat"), dict) and not grid:
        return it
    spot = _nums(it.get("at"), 2)
    if it["kind"] == "curve":
        it.pop("attach", None)
        box = vectorscene.curve_box(it)
        if box is not None:
            # 点写的就是它在图里的位置；另写了 `at` 的按中心挪过去
            c = spot or [box[0] + box[2] / 2, box[1] + box[3] / 2]
            it["at"] = _pinned([c[0] - origin[0], c[1] - origin[1]])
            it["attach"] = "center"
    elif spot:
        it["at"] = _pinned([spot[0] - origin[0], spot[1] - origin[1]])
    return it


class Bench:
    """干跑台：条目一起过一遍真正的 `add`（同一套求解、让位与核对），写错的点名丢掉，其余照收。"""

    def __init__(self, canvas: dict | None, context: dict | None) -> None:
        self.canvas = canvas or {"id": "c_draw", "page": {"w": 180, "h": 120}, "objects": []}
        self.context = context

    def try_ops(self, ops: list[dict]) -> tuple[dict | None, dict | None]:
        """→ `(方案, None)` 或 `(None, 第一个错误)`。"""
        res = ve.propose_memory(self.canvas, ops, context=self.context)
        # 有对象 = 补丁本身没问题；几何核对没过（`checks_failed`）不算写错，留给看图修正那一轮
        return (None, res["errors"][0]) if res.get("objects") is None else (res, None)

    def settle(
        self, frame: dict, items: list[dict]
    ) -> tuple[list[dict], dict | None, list[tuple[str, str]]]:
        """→ `(收下的条目, 方案, [(丢掉的条目名, 原因)])`。标签没处放时先退成固定位置，不丢。"""
        items, lost = list(items), []
        for _ in range(3 * len(items) + 4):
            if not items:
                break
            items = _lone(items)
            res, err = self.try_ops(add_ops(frame, items))
            if err is None:
                return items, res, lost
            code, field = str(err.get("code")), str(err.get("item") or err.get("field") or "")
            hit = _culprit(field, items)
            if hit is None:
                hit = self._first_bad(frame, items)
            if hit is None:
                return [], None, [*lost, (field, _why(err))]
            it = items[hit]
            if code == "label_no_room" and it["kind"] == "text" and "attach" not in it:
                # 没有不压叠的位置：放在目标正下方，宁可挤一点也不丢字
                pos = {
                    "anchor": {"item": {**it["at"]["anchor"]["item"], "point": "s"}},
                    "offset_mm": [0, 0.8],
                }
                items[hit] = {
                    **{k: v for k, v in it.items() if k != "place"},
                    "at": pos,
                    "attach": "n",
                }
                continue
            gone = {it["name"]}
            lost.append((it["name"], _why(err)))
            for later in items[hit + 1 :]:
                if gone & set(_refs(later)):
                    gone.add(later["name"])
                    lost.append((later["name"], f"它依附的「{it['name']}」没有画成"))
            items = [x for x in items if x["name"] not in gone]
        return [], None, lost

    def _first_bad(self, frame: dict, items: list[dict]) -> int | None:
        """错误没点名是哪一条（如「填充的写法不对」）：条目先声明后引用，前缀一段段试，二分找到第一条过不了的。"""
        lo, hi = 0, len(items)  # 前 lo 条能过、前 hi 条过不了
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if self.try_ops(add_ops(frame, _lone(items[:mid])))[1] is None:
                lo = mid
            else:
                hi = mid
        return hi - 1 if items else None


def _lone(items: list[dict]) -> list[dict]:
    """只剩一条的部件不另成一组（单成员组过不了可编辑性核对）。"""
    n: dict[str, int] = {}
    for it in items:
        if "block" in it:
            n[it["block"]] = n.get(it["block"], 0) + 1
    return [
        {k: v for k, v in it.items() if k not in ("frame", "block")}
        if n.get(it.get("block")) == 1
        else it
        for it in items
    ]


def _why(err: dict) -> str:
    code = str(err.get("code"))
    return f"{ve.ERROR_WORDS.get(code, code)} {ve.error_hint(err)}".strip()


def _refs(it: dict) -> list[str]:
    """条目依附的本批条目名（图框不算）。"""
    out = [
        pos["anchor"]["item"].get("name")
        for k in ("at", "from", "to")
        if isinstance(pos := it.get(k), dict)
        and isinstance((pos.get("anchor") or {}).get("item"), dict)
    ]
    rep = it.get("repeat")
    if isinstance(rep, dict) and isinstance(rep.get("along"), str):
        out.append(rep["along"])
    return [n for n in out if isinstance(n, str) and n != FRAME]


def _culprit(field: str, items: list[dict]) -> int | None:
    """错误里的条目名 → 下标。标签错误写成「标签>被压的对象」，批量重复的成员写成「名字 3」。"""
    field = field.split(">")[0].strip()
    best = None
    for i, it in enumerate(items):
        name = it["name"]
        if field == name:
            return i
        if field.startswith((f"{name} ", f"{name}:", f"{name}_")) and (
            best is None or len(name) > len(items[best]["name"])
        ):
            best = i
    return best


def add_ops(frame: dict, items: list[dict]) -> list[dict]:
    return [{"op": "add", "items": [frame, *items]}]


def check_block(raw: object, plan: dict, names: list[str], bench: Bench) -> tuple[dict, dict]:
    """一次回包 → `(部件名 → 收下的条目, 部件名 → [哪里不对])`。形状整个不对抛 `ValueError`。每个部件单独干跑，互不拖累。"""
    got = raw.get("parts") if isinstance(raw, dict) else None
    if isinstance(got, dict):  # 括号收早了、后面的部件落在最外层的也认
        got = {**{k: v for k, v in raw.items() if k in names and isinstance(v, list)}, **got}
    if isinstance(got, list):  # 写成列表的也认：[{name, items}]
        got = {
            r.get("name"): r.get("items")
            for r in got
            if isinstance(r, dict) and isinstance(r.get("name"), str)
        }
    if not isinstance(got, dict):
        raise ValueError("parts shape")
    by_name = {p["name"]: p for p in plan["parts"]}
    frame = _frame(plan, [0.0, 0.0, *plan["size"]])
    drawn: dict[str, list] = {}
    bad: dict[str, list[str]] = {}
    for name in names:
        part = {**by_name[name], "box": draw_box(by_name[name])}
        rows = got.get(name)
        items = _part_items(part, rows if isinstance(rows, list) else [rows] if rows else [])
        if items and "array" in part and _is_whole(by_name[name], items):
            part["box"] = by_name[name]["box"]
        if not items:
            bad[name] = ["没有画"]
            continue
        kept, res, lost = bench.settle(frame, [_place(it, [0.0, 0.0]) for it in items])
        why = [w for _n, w in lost]
        stay = {it["name"] for it in kept}
        items = [it for it in items if it["name"] in stay]
        if items and part["name"] not in stay:
            items = _rename_main(items, part["name"])
        if res is not None:
            why += _off_box(res, plan, part)
        if items:
            drawn[name] = _filled(items, part["box"])
        if why:
            bad[name] = why
    return drawn, bad


def _rename_main(items: list[dict], name: str) -> list[dict]:
    """主体没画成：第一条顶上来当主体（箭头、标签贴在它上面）。"""
    old = items[0]["name"]
    out = []
    for i, it in enumerate(items):
        it = copy.deepcopy(it)
        if i == 0:
            it["name"] = name
        if isinstance(it.get("repeat"), dict) and it["repeat"].get("along") == old:
            it["repeat"]["along"] = name
        out.append(it)
    if len(out) == 1:
        out[0] = {k: v for k, v in out[0].items() if k not in ("frame", "block")}
    return out


def _doc_box(o: dict) -> list[float]:
    x, y, w, h = ve.vectorgeom.rotated_box(o)
    return [x, y, w, h]


def _extent(items: list[dict]) -> list[float] | None:
    """这些条目实际画到哪儿（成片的、沿线排的也算进去）；算不出来回 None。"""
    boxes = []
    for i, it in enumerate(items):
        rep = it.get("repeat") if isinstance(it.get("repeat"), dict) else None
        if rep is None:
            line = _outline(it)
            if line and (it.get("stroke") is not False or _is_closed(line)):
                xs, ys = [p[0] for p in line], [p[1] for p in line]
                boxes.append([min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)])
        elif "along" in rep:
            home = next((x for x in items[:i] if x["name"] == rep["along"]), None)
            line = _outline(home) if home else []
            if line:
                xs, ys, far = [p[0] for p in line], [p[1] for p in line], _span(it) / 2
                off = far + abs(rep["side_mm"] if _num(rep.get("side_mm")) else 0.0)
                wide = max(xs) - min(xs) >= max(ys) - min(ys)
                ox, oy = (far, off) if wide else (off, far)
                boxes.append(
                    [
                        min(xs) - ox,
                        min(ys) - oy,
                        max(xs) - min(xs) + 2 * ox,
                        max(ys) - min(ys) + 2 * oy,
                    ]
                )
        elif _is_heap(it):
            c, size = _nums(it.get("at"), 2), it.get("size_mm")
            got = _num(size) and packing.extent(
                packing.spots(rep, size, rep.get("seed", it["name"])), size
            )
            if not c or not got:
                return None
            boxes.append([c[0] - got[2] / 2, c[1] - got[3] / 2, got[2], got[3]])
        elif half := _grid_half(it):
            line = _outline(_one(it)) if it.get("kind") == "curve" else []
            c = _nums(it.get("at"), 2) or [
                (min(p[k] for p in line) + max(p[k] for p in line)) / 2 for k in (0, 1)
            ]
            boxes.append([c[0] - half[0], c[1] - half[1], 2 * half[0], 2 * half[1]])
        else:
            return None
    return _union(boxes) if boxes else None


def _span(it: dict) -> float:
    size = it.get("size_mm")
    if it.get("kind") == "curve" and size is None:
        box = vectorscene.curve_box(it)
        return max(box[2:]) if box else 0.0
    return size if _num(size) else max(_nums(size, 2) or [0.0])


def _one(it: dict) -> dict:
    """成片重复的条目里的一个单元。"""
    return {k: v for k, v in it.items() if k != "repeat"}


def _grid_half(it: dict) -> list[float] | None:
    rep, size, at = it["repeat"], it.get("size_mm"), _nums(it.get("at"), 2)
    size = [size, size] if _num(size) else _nums(size, 2)
    if it.get("kind") == "curve" and (line := _outline(_one(it))):
        size = [max(p[k] for p in line) - min(p[k] for p in line) for k in (0, 1)]
        at = [min(p[k] for p in line) + size[k] / 2 for k in (0, 1)]
    gap = rep.get("gap_mm", 0.5)
    gap = [gap, gap] if _num(gap) else _nums(gap, 2)
    n = [rep.get(k, 1) for k in ("cols", "rows")]
    if not at or not size or not gap or not all(map(_num, n)):
        return None
    half = [(n[k] * size[k] + (n[k] - 1) * gap[k]) / 2 for k in (0, 1)]
    if rep.get("stagger"):
        half[0] += (size[0] + gap[0]) / 4
    return half


def _filled(items: list[dict], box: list[float]) -> list[dict]:
    """画得差一点没占满（或稍微出了）框的，挪到正好占满：框是照相接、对齐关系算准的，差一点就会露缝。
    差得多的不动，由 `_misfit` 点名重画。以主体或整个部件里更贴近框的那个为准（中心线、把手可以伸出去）。"""
    got = [b for b in (_extent(items[:1]), _extent(items)) if b and b[2] > 0.5 and b[3] > 0.5]
    if not got or any(map(_is_heap, items)):
        return items
    unseen = items[0].get("stroke") is False and not {"role", "style"} & set(items[0])
    if unseen and len(items) > 1:  # 球杆结构：已经等比放好，拉伸就变形
        return items
    src = min(got, key=lambda b: sum(abs(p - q) for p, q in zip(_corners(b), _corners(box))))
    near = all(
        abs(p - q) <= box[2 + k % 2] * _LOOSE + _LOOSE_MM
        for k, (p, q) in enumerate(zip(_corners(src), _corners(box)))
    )
    if not near:
        return items
    dst = list(box)
    size = items[0].get("size_mm")
    size = _nums(size, 2) if isinstance(size, list) else [size, size] if _num(size) else None
    alone = src == got[0] and (len(got) == 1 or src != got[1] or len(items) == 1)
    if (
        alone
        and "repeat" not in items[0]
        and items[0].get("kind") == "shape"
        and size
        and abs(size[0] - size[1]) < 1e-6
        and items[0].get("shape", "ellipse") != "rect"
    ):
        side = min(box[2], box[3])  # 圆仍是圆，放在框的正中
        c = _centre(box)
        dst = [
            c[0] - side * src[2] / max(src[2:]) / 2,
            c[1] - side * src[3] / max(src[2:]) / 2,
            side * src[2] / max(src[2:]),
            side * src[3] / max(src[2:]),
        ]
    return drawlayout.refit(items, src, dst)


def _headed(items: list[dict]) -> list[dict]:
    """用「一条直线 + 一个小三角」拼出来的箭头，换成一条自带箭头的线：颜色一致，也好改。"""
    out = list(items)
    for tip in items:
        pts = _outline(tip) if tip.get("kind") == "curve" and tip.get("closed") else []
        if (
            len(tip.get("points") or []) != 3
            or len(pts) < 3
            or {"repeat", "name", "hatch"} & set(tip)
        ):
            continue
        pts = [[float(v) for v in p[:2]] for p in tip["points"]]
        for i, it in enumerate(out):
            ends = [p for p in it.get("points") or [] if isinstance(p, list) and len(p) >= 2]
            if (
                len(ends) != len(it.get("points") or [])
                or it.get("kind") != "curve"
                or it.get("closed")
                or len(ends) < 2
                or "repeat" in it
            ):
                continue
            for at, prev, key in ((-1, -2, "headEnd"), (0, 1, "headStart")):
                if key in it:
                    continue
                e, back = ends[at][:2], ends[prev][:2]
                apex = max(pts, key=lambda p: math.dist(p, back))
                base = [p for p in pts if p is not apex]
                mid = [(base[0][k] + base[1][k]) / 2 for k in (0, 1)]
                tall = math.dist(mid, apex)
                run = math.dist(back, apex)
                # 三角比线短、不太宽，线头落在三角里、三角顺着线的方向；大三角是东西本身（支座、棱镜），不动
                if tall < 0.5 or run < tall * 2 or math.dist(*base) > tall * 1.6:
                    continue
                if min(math.dist(e, mid), math.dist(e, apex)) > tall * 0.4:
                    continue
                ahead = sum((apex[k] - mid[k]) * (apex[k] - back[k]) for k in (0, 1)) / tall / run
                if ahead < 0.95:
                    continue
                new = [list(p) for p in ends]
                new[at] = [*apex, *new[at][2:]]
                out[i] = {**it, "points": new, key: "triangle"}
                out = [x for x in out if x is not tip]
                break
            else:
                continue
            break
    return out


def _is_whole(part: dict, items: list[dict]) -> bool:
    """成片的部件，模型画的是整片而不是一个单元。"""
    got = _extent(items)
    if "array" not in part or not got:
        return False
    whole, cell = (
        sum(abs(p - q) for p, q in zip(_corners(got), _corners(b)))
        for b in (part["box"], draw_box(part))
    )
    return whole < cell


def _corners(b: list[float]) -> list[float]:
    return [b[0], b[1], b[0] + b[2], b[1] + b[3]]


def realized(plan: dict, drawn: dict[str, list]) -> dict[str, list]:
    """模型画的 → 整张图真正要的条目：照抄的复制过来，成片的铺开，相接的补严。"""
    by_name = {p["name"]: p for p in plan["parts"]}
    out: dict[str, list] = {}
    for p in plan["parts"]:
        src = by_name[p.get("like", p["name"])]
        items = drawn.get(src["name"])
        if not items:
            continue
        a, whole = p.get("array"), _is_whole(src, items)
        if a and not (whole and p is src):
            spots = drawlayout.cells(p["box"], a["cols"], a["rows"], a["gap_mm"])
        else:
            spots = [p["box"]]
        mine: list[dict] = []
        for k, spot in enumerate(spots):
            home = src["box"] if whole else draw_box(src)
            one = drawlayout.refit(items, home, spot, p.get("mirror", ""))
            mine += drawlayout.renamed(one, f"{p['name']} {k + 1}") if len(spots) > 1 else one
        if len(spots) > 1:
            mine = [{**it, "frame": FRAME, "block": p["name"]} for it in mine]
        if len(spots) > 1 or "like" in p:
            swap = {
                it["name"]: p["name"] if k == 0 else f"{p['name']}·{k + 1}"
                for k, it in enumerate(mine)
            }
            for it in mine:
                it["name"] = swap[it["name"]]
                if len(mine) > 1:
                    it.update(frame=FRAME, block=p["name"])
                if isinstance(it.get("repeat"), dict) and it["repeat"].get("along") in swap:
                    it["repeat"]["along"] = swap[it["repeat"]["along"]]
            if "like" in p and p["role"] != src["role"]:
                for it in mine:
                    if it.get("role") == src["role"]:
                        it["role"] = p["role"]
        out[p["name"]] = mine
    return out


def _profile(items: list[dict], side: str, lo: float, hi: float) -> list[float]:
    """主体朝 `side` 那一侧的边：在 `lo`–`hi` 之间取样，每处伸到哪儿。"""
    line = _outline(items[0]) if items else []
    if not _is_closed(line):
        return []
    out = []
    for n in range(1, 24):
        v = lo + (hi - lo) * n / 24
        hits = (
            _cuts(line, (v, 0.0), (0.0, 1.0)) if side in "ns" else _cuts(line, (0.0, v), (1.0, 0.0))
        )
        if not hits:
            return []
        out.append(hits[0] if side in "nw" else hits[-1])
    return out


def sealed(plan: dict, full: dict[str, list]) -> tuple[dict[str, list], list[str]]:
    """相接而交界不平的两个部件：较平的那个伸到对方凹处的最深处、垫在下面，交界就由不平的那条边说了算，不露缝。
    → `(条目, 部件的叠放顺序)`。"""
    full, order = dict(full), [p["name"] for p in plan["parts"]]
    boxes = {p["name"]: p["box"] for p in plan["parts"]}
    back = {"n": "s", "s": "n", "e": "w", "w": "e"}
    for rule in plan["layout"]:
        if rule["rule"] != "touch" or rule["gap_mm"] or rule in plan["unmet"]:
            continue
        side = rule["side"]
        k = 1 if side in "ns" else 0
        for a, b in zip(rule["parts"], rule["parts"][1:]):
            lo = max(boxes[n][1 - k] for n in (a, b))
            hi = min(boxes[n][1 - k] + boxes[n][3 - k] for n in (a, b))
            if a not in full or b not in full or hi - lo < 1.0:
                continue
            edges = {a: _profile(full[a], side, lo, hi), b: _profile(full[b], back[side], lo, hi)}
            if not all(edges.values()):
                continue
            wavy = max((a, b), key=lambda n: max(edges[n]) - min(edges[n]))
            flat = b if wavy == a else a
            deep_mm = max(edges[wavy]) - min(edges[wavy])
            # 圆、尖顶碰着一个面是相切，两侧本来就该空着；只有一小段挨着的也不是层与层的交界
            if (
                not 0.2 <= deep_mm <= boxes[wavy][k + 2] * 0.35
                or hi - lo < boxes[flat][3 - k] * 0.8
            ):
                continue
            grow = side if flat == a else back[side]  # 平的那个往哪边伸
            deep = max(edges[wavy]) if grow in "se" else min(edges[wavy])
            # 自己也起伏：拉长以后，最浅处也要够到对方最深处
            own = min(edges[flat]) if grow in "se" else max(edges[flat])
            still = boxes[flat][k] + (0 if grow in "se" else boxes[flat][k + 2])
            if abs(own - still) > 0.5:
                need = boxes[flat][k + 2] * abs(deep - still) / abs(own - still)
                deep = still + (need if grow in "se" else -need)
            if (
                abs(deep - (max(edges[flat]) if grow in "se" else min(edges[flat])))
                > boxes[wavy][k + 2] * 0.8
            ):
                continue
            old = boxes[flat]
            new = list(old)
            if grow in "se":
                new[k + 2] = max(old[k + 2], deep - old[k])
            else:
                new[k] = min(old[k], deep)
                new[k + 2] = old[k] + old[k + 2] - new[k]
            full[flat] = drawlayout.refit(full[flat], old, new)
            within = [n for n in order if n == flat or (n != wavy and _within(old, boxes[n]))]
            last = max(order.index(n) for n in within)
            if last > order.index(wavy):
                order.insert(last + 1, wavy)
                order.remove(wavy)
    return full, order


def _off_box(res: dict, plan: dict, part: dict) -> list[str]:
    frame = set(res["item_ids"].get(f"{FRAME}__box", []))
    objs = [o for o in res["changed"] if o["id"] not in frame]
    if not objs:
        return []
    got = _union([_doc_box(o) for o in objs])
    got = [got[0] - plan["at"][0], got[1] - plan["at"][1], got[2], got[3]]
    return ["位置或大小不对：" + why] if (why := _misfit(got, part["box"])) else []


def _misfit(got: list[float], box: list[float]) -> str:
    lx, ly = box[2] * _LOOSE + _LOOSE_MM, box[3] * _LOOSE + _LOOSE_MM
    out = (
        got[0] < box[0] - lx
        or got[1] < box[1] - ly
        or got[0] + got[2] > box[0] + box[2] + lx
        or got[1] + got[3] > box[1] + box[3] + ly
    )
    small = got[2] < box[2] * 0.4 and got[3] < box[3] * 0.4
    if not (out or small):
        return ""
    return f"实际占 {[round(v, 1) for v in got]}，清单里的框是 {[round(v, 1) for v in box]}"


# ------------------------------------------------------------------ 三、拼装
def _frame(plan: dict, box: list[float]) -> dict:
    """图框条目；`box` 是图内毫米（收紧过的范围），在原来的图框位置里居中。"""
    at = [plan["at"][k] + (plan["size"][k] - box[2 + k]) / 2 for k in (0, 1)]
    if box[2] > plan["size"][0] or box[3] > plan["size"][1]:  # 为了装下文字放大过的
        at = [max(0.0, min(at[k], plan["page"][k] - 0.4 - box[2 + k])) for k in (0, 1)]
    out = {
        "kind": "frame",
        "name": FRAME,
        "at_mm": [round(v, 3) for v in at],
        "size_mm": [round(v, 3) for v in box[2:]],
        "style": {"color": {"ref": "canvas"}},  # 外框只用来定位，不画出线来
    }
    if plan["title"]:
        out["title"] = plan["title"]
    return out


def _stacked(plan: dict, part: dict) -> bool:
    """上面或下面紧贴着别的部件（叠层、装配）：标签放两旁才不会写进邻居里。"""
    x, y, w, h = part["box"]
    for q in plan["parts"]:
        ox, oy, ow, oh = q["box"]
        if q is part or min(x + w, ox + ow) - max(x, ox) < min(w, ow) / 2:
            continue
        if -1.0 <= y - oy - oh < LABEL_MM or -1.0 <= oy - y - h < LABEL_MM:
            return True
    return False


def dim_ends(plan: dict, d: dict) -> tuple[list[float], list[float]]:
    """尺寸线的两端。标部件宽高的放在部件外侧、挡住别的东西较少的一边。"""
    if "part" not in d:
        return d["from"], d["to"]
    box = next(p["box"] for p in plan["parts"] if p["name"] == d["part"])
    k = 0 if d["axis"] == "w" else 1
    o = 1 - k
    ways = []
    for step in range(8):  # 近处有东西就再往外挪
        for sign in (1, -1):
            far = DIM_MM + 4.0 * step
            at = box[o] + box[o + 2] + far if sign > 0 else box[o] - far
            ends = [[0.0, 0.0], [0.0, 0.0]]
            for n in (0, 1):
                ends[n][k], ends[n][o] = box[k] + n * box[k + 2], at
            area = [0.0] * 4
            area[k], area[k + 2], area[o], area[o + 2] = box[k], box[k + 2], at - 3.0, 6.0
            hit = sum(_gap(area, q["box"]) == 0 for q in plan["parts"] if q["name"] != d["part"])
            hit += 0 if 2.0 <= at <= plan["size"][o] - 2.0 else 100
            ways.append((hit, step, -sign, ends))
    return tuple(min(ways)[3])


def _tight(plan: dict, drawn: dict[str, list]) -> list[float]:
    """内容实际占的范围（部件、标签、块标题、文字）加留白：清单里多留的空白收掉，不超出原来的图框。"""
    boxes = []
    for p in plan["parts"]:
        x, y, w, h = p["box"]
        room = LABEL_MM if "label" in p else 0.0
        boxes.append([x, y - room, w, h + 2 * room])
        if room and _stacked(plan, p):  # 一层层叠着的：右边留出写字的地方
            boxes.append([x + w, y, _wide(p["label"], 9) + 3.0, h])
    for d in plan["dims"]:
        (ax, ay), (bx, by) = dim_ends(plan, d)
        side = 0.0 if abs(ax - bx) >= abs(ay - by) else _wide(d["text"], 9) + 2.0
        boxes.append(
            [
                min(ax, bx) - 3 - side,
                min(ay, by) - 4,
                abs(ax - bx) + 6 + 2 * side,
                abs(ay - by) + 8,
            ]
        )
    for n in plan["notes"]:
        boxes.append([n["at"][0] - 8, n["at"][1] - 3, 16, 6])
    boxes += [panel_box(plan, b) for b in plan["blocks"] if "panel" in b]
    {b["name"]: min(p["box"][1] for p in parts_of(plan, b["name"])) for b in plan["blocks"]}
    for b in plan["blocks"]:
        if "heading" in b:
            boxes.append(_heading_box(plan, b))
    x, y, w, h = _union(boxes)
    x0, y0 = max(0.0, x - PAD_MM), max(0.0, y - PAD_MM)
    x1, y1 = min(plan["size"][0], x + w + PAD_MM), min(plan["size"][1], y + h + PAD_MM)
    return [x0, y0, max(x1 - x0, 10.0), max(y1 - y0, 10.0)]


def _sides(a: list[float], b: list[float]) -> tuple[str, str]:
    """连线从 `a` 的哪一侧出、接到 `b` 的哪一侧。一个包着另一个时两端取同一侧（从外缘进去 / 从里面出来）。"""
    (ax, ay), (bx, by) = _centre(a), _centre(b)
    dx, dy = bx - ax, by - ay
    gx = max(a[0] - b[0] - b[2], b[0] - a[0] - a[2])
    gy = max(a[1] - b[1] - b[3], b[1] - a[1] - a[3])
    across = gx >= gy if max(gx, gy) > 0 else abs(dx) >= abs(dy)
    fore = (
        ("e", "w")
        if across and dx >= 0
        else ("w", "e")
        if across
        else ("s", "n")
        if dy >= 0
        else ("n", "s")
    )
    if max(gx, gy) <= 0:
        holds = all(b[k] >= a[k] and b[k] + b[k + 2] <= a[k] + a[k + 2] for k in (0, 1))
        held = all(a[k] >= b[k] and a[k] + a[k + 2] <= b[k] + b[k + 2] for k in (0, 1))
        if holds or held:
            return (fore[0], fore[0]) if holds else (fore[1], fore[1])
    return fore


_SIDE_AT = {"n": (0.5, 0.0), "s": (0.5, 1.0), "w": (0.0, 0.5), "e": (1.0, 0.5)}


def _crossed(
    a: list[float], s: str, b: list[float], t: str, others: list[list[float]]
) -> tuple[int, float]:
    """从 `a` 的 `s` 侧到 `b` 的 `t` 侧的直线：有多少个取样点落在别的部件（和两端自己）里面、多长。"""
    p, q = ([r[k] + r[k + 2] * _SIDE_AT[v][k] for k in (0, 1)] for r, v in ((a, s), (b, t)))
    inner = [[r[0] + 0.5, r[1] + 0.5, r[2] - 1.0, r[3] - 1.0] for r in (a, b, *others)]
    pts = [tuple(p[k] + (q[k] - p[k]) * n / 24 for k in (0, 1)) for n in range(25)]
    return sum(any(_inside(z, r) for r in inner) for z in pts), math.dist(p, q)


_BACK = {"n": "s", "s": "n", "e": "w", "w": "e"}


def _abreast(ln: dict, links: list[dict], boxes: dict[str, list[float]]) -> float | None:
    """同一个外壳里一来一回的两条：后一条与前一条并排，不绕到外壳外面去。→ 往旁边挪多少（mm）；不是这种情形回 None。"""
    pair = ln["from"], ln["to"]
    if ln["blocks"] or not any(
        (o["to"], o["from"]) == pair and not o["blocks"] for o in links[: links.index(ln)]
    ):
        return None
    a, b = boxes[pair[0]], boxes[pair[1]]
    s, t = _sides(a, b)
    if _BACK.get(s) != t or _touching(a, b):
        return None
    k = 1 if s in "ew" else 0  # 并排的方向
    lap = min(a[k] + a[k + 2], b[k] + b[k + 2]) - max(a[k], b[k])
    if abs(_centre(a)[k] - _centre(b)[k]) > 1.0 or lap < 6.0:
        return None
    others = [v for n, v in boxes.items() if n not in pair]
    if not any(_gap(a, r) <= 0 and _gap(r, b) <= 0 for r in others):
        return None  # 各自独立的两样东西，不在同一个外壳里
    return round(lap * 0.38, 3)


def _route(a: list[float], b: list[float], others: list[list[float]]) -> tuple[str, str]:
    """两端各接哪一侧：先按相对位置取；那样会穿过别的部件时，换成穿得最少、最短的一对。"""
    best = _sides(a, b)
    if any(
        _touching(a, r) and _touching(r, b) and not _nested(a, r) and not _nested(r, b)
        for r in others
    ):
        return best
    if best[0] == best[1] or _crossed(a, best[0], b, best[1], others)[0] == 0:
        return best
    return min(
        ((s, t) for s in "nesw" for t in "nesw"), key=lambda v: _crossed(a, v[0], b, v[1], others)
    )


def _bend(
    a: list[float], b: list[float], others: list[list[float]], area: list[float]
) -> tuple[str, str, float]:
    """弯的连线：`(出的一侧, 接的一侧, 弯多少)`。挑穿过东西最少、不出图、最短、弯得最少的一条。"""
    inner = [[r[0] + 0.5, r[1] + 0.5, r[2] - 1.0, r[3] - 1.0] for r in (a, b, *others)]
    best, ways = _sides(a, b), []
    for s in "nesw":
        for t in "nesw":
            p, q = (
                (r[0] + r[2] * _SIDE_AT[v][0], r[1] + r[3] * _SIDE_AT[v][1])
                for r, v in ((a, s), (b, t))
            )
            if math.dist(p, q) < 3.0:
                continue
            for bend in (0.25, -0.25, 0.45, -0.45, 0.7, -0.7):
                line = scenecurves.flatten(scenecurves.bent(p, q, bend))
                pts = [
                    (u[0] + (v[0] - u[0]) * n / 4, u[1] + (v[1] - u[1]) * n / 4)
                    for u, v in zip(line, line[1:])
                    for n in range(4)
                ]
                hit = sum(any(_inside(z, r) for r in inner) for z in pts) / max(len(pts), 1)
                off = sum(not _inside(z, area) for z in pts) / max(len(pts), 1)
                ways.append(
                    (
                        round(hit + 10 * off, 2),  # 跑出去的会压到图例、外框，比穿过图形更糟
                        abs(bend) > 0.25,
                        (s, t) != best,
                        math.dist(p, q),
                        abs(bend),
                        s,
                        t,
                        bend,
                    )
                )
    return min(ways)[5:] if ways else (*best, 0.25)


def _on(name: str, point: str) -> dict:
    return {"anchor": {"item": {"name": name, "point": point}}}


def _step_boxes(plan: dict) -> dict[str, list[float]]:
    """步骤箭头看的范围：左右照块的框，上下照块里真正有东西的那一段（不然箭头飘在标题下面的空白里）。"""
    out = {}
    for b in plan["blocks"]:
        inner = _union([p["box"] for p in parts_of(plan, b["name"])])
        out[b["name"]] = [b["box"][0], inner[1], b["box"][2], inner[3]]
    return out


def _facing(plan: dict, boxes: dict, ln: dict) -> tuple[list[float], list[float]]:
    """上下两块之间：下面那块的标题也算它的一部分，箭头停在标题上方。"""
    pair = [boxes[ln["from"]], boxes[ln["to"]]]
    gx, gy = (
        max(pair[0][k] - pair[1][k] - pair[1][k + 2], pair[1][k] - pair[0][k] - pair[0][k + 2])
        for k in (0, 1)
    )
    if gy <= gx:
        return pair[0], pair[1]
    low = 0 if pair[0][1] > pair[1][1] else 1
    block = next(b for b in plan["blocks"] if b["name"] == (ln["from"], ln["to"])[low])
    if "heading" in block:
        x, y, w, h = pair[low]
        top = _heading_box(plan, block)[1]
        if top - sum(pair[1 - low][1::2]) >= 6.0:  # 塞得下箭头才让
            pair[low] = [x, top, w, y + h - top]
    return pair[0], pair[1]


def _block_arrow(a: list[float], b: list[float]) -> tuple[list[float], list[float]]:
    """一步到下一步的箭头：在两块之间的空当里，长 6–14 mm，对着两块中线。"""
    (ax, ay), (bx, by) = _centre(a), _centre(b)
    gx = max(a[0] - b[0] - b[2], b[0] - a[0] - a[2])
    gy = max(a[1] - b[1] - b[3], b[1] - a[1] - a[3])
    k = 0 if gx >= gy else 1
    sign = 1 if (bx - ax, by - ay)[k] >= 0 else -1
    near, far = (a, b) if sign > 0 else (b, a)
    mid = (near[k] + near[k + 2] + far[k]) / 2
    half = min(max((gx, gy)[k] - 3.0, 6.0), 14.0) / 2
    o = 1 - k
    lo, hi = max(a[o], b[o]), min(a[o] + a[o + 2], b[o] + b[o + 2])
    cross = (lo + hi) / 2 if hi > lo else (_centre(a)[o] + _centre(b)[o]) / 2
    p, q = [0.0, 0.0], [0.0, 0.0]
    p[k], q[k], p[o], q[o] = mid - sign * half, mid + sign * half, cross, cross
    return p, q


#: 步骤之间的宽箭头：身宽、头宽、头长（mm）
BROAD = (4.2, 8.4, 5.2)
_SOFT = {"fill": {"ref": "roles.soluble.line"}}  # 与图例、放大图底板同一色系
_PANEL = {"fill": {"ref": "roles.soluble.fill"}}


def _broad_arrow(name: str, p: list[float], q: list[float]) -> dict:
    """一步到下一步的宽箭头：由浅到深的一整块，`p` → `q` 横平竖直。"""
    run = math.dist(p, q)
    u = [(q[k] - p[k]) / run for k in (0, 1)]
    side = [-u[1], u[0]]
    body, wing, tip = (v * min(1.0, run / 10.0) for v in BROAD)

    def at(along: float, off: float) -> list:
        return [p[k] + u[k] * along + side[k] * off for k in (0, 1)]

    neck = run - tip
    ring = [
        (0, -body),
        (neck, -body),
        (neck, -wing),
        (run, 0),
        (neck, wing),
        (neck, body),
        (0, body),
    ]
    way = ("e" if u[0] > 0 else "w") if abs(u[0]) > abs(u[1]) else ("s" if u[1] > 0 else "n")
    line = {
        "kind": "curve",
        "name": name,
        "closed": True,
        "smooth": False,
        "points": [at(a, o / 2) for a, o in ring],
        "stroke": False,
        "shade": f"tint-{way}",
        "style": dict(_SOFT),
    }
    return _place(line, [0.0, 0.0])


def panel_box(plan: dict, block: dict) -> list[float]:
    """底板：块的框，至少包住块里的部件。"""
    inner = _union([p["box"] for p in parts_of(plan, block["name"])])
    x, y, w, h = _union([block["box"], [v + d for v, d in zip(inner, (-2, -2, 4, 4))]])
    x0, y0 = max(x, 0.0), max(y, 0.0)
    return [x0, y0, min(x + w, plan["size"][0]) - x0, min(y + h, plan["size"][1]) - y0]


def _panels(plan: dict, origin: list[float]) -> list[dict]:
    """块的浅色底板；放大图再加一片从原处张开到底板的扇面。都垫在最下面。"""
    boxes = {p["name"]: p["box"] for p in plan["parts"]}
    out = []
    for b in plan["blocks"]:
        if "panel" not in b:
            continue
        box = panel_box(plan, b)
        x, y, w, h = box
        side = "e"
        if src := boxes.get(b.get("zoom_of")):
            s, t = _sides(src, box)
            side = {"w": "e", "e": "w", "n": "s", "s": "n"}[t]
            k = 0 if s in "ew" else 1
            a = src[k] + (src[k + 2] if s in "es" else 0.0)
            c = box[k] + (box[k + 2] if t in "es" else 0.0)
            mid, half = _centre(src)[1 - k], src[3 - k] * 0.15
            near = [[a, mid - half], [a, mid + half]]
            far = [[c, box[1 - k] + box[3 - k]], [c, box[1 - k]]]
            ring = [v if k == 0 else v[::-1] for v in near + far]
            if abs(c - a) > 1.0:
                out.append(
                    _place(
                        {
                            "kind": "curve",
                            "name": f"{b['name']}·zoom",
                            "closed": True,
                            "smooth": False,
                            "points": ring,
                            "stroke": False,
                            "fillOpacity": 0.6,
                            "style": dict(_PANEL),
                        },
                        origin,
                    )
                )
        out.append(
            _place(
                {
                    "kind": "shape",
                    "shape": "rect",
                    "name": f"{b['name']}·panel",
                    "at": [x + w / 2, y + h / 2],
                    "size_mm": [w, h],
                    "stroke": False,
                    "shade": {"e": "w", "w": "e", "n": "s", "s": "n"}[side] if side else "soft",
                    "style": dict(_PANEL),
                },
                origin,
            )
        )
    return out


#: 单独一个运算符号：并列、合成的意思，写大些
_SIGNS = {"+", "＋", "−", "-", "=", "×"}


def _heading_pt(plan: dict) -> float:
    """块标题的字号：全图一致，最长的那条也不比自己那块宽。"""
    fit = [
        9.5 * b["box"][2] / max(_wide(b["heading"], 9.5), 1.0)
        for b in plan["blocks"]
        if "heading" in b
    ]
    return round(min(9.5, max(7.5, min(fit, default=9.5))), 1)


def _heading_box(plan: dict, block: dict) -> list[float]:
    """块标题占的地方。"""
    x, y, w, _h = block["box"]
    top = min(p["box"][1] for p in parts_of(plan, block["name"]))
    # 离内容不超过一行标签的距离；同一排的几块标题仍对齐
    row = [
        min(p["box"][1] for p in parts_of(plan, b["name"]))
        for b in plan["blocks"]
        if abs(b["box"][1] - y) < 2.0
    ]
    y = max(y, min([top, *row]) - HEADING_MM - LABEL_MM)
    wide = _wide(block["heading"], _heading_pt(plan))
    return [x + (w - wide) / 2, min(y, top - HEADING_MM), wide, HEADING_MM]


#: 图例一行的高度（mm）
LEGEND_ROW_MM = 6.0


def _ink(it: dict) -> tuple:
    style = it.get("style") if isinstance(it.get("style"), dict) else {}
    fill = style.get("fill")
    return it.get("role"), fill.get("ref") if isinstance(fill, dict) else None


def _swatches(plan: dict, drawn: dict[str, list]) -> list[tuple[dict, dict]]:
    """图例的色样与画面上的一致：画成球的是球、画成面的是方块、只有线条的是一段线；画面上没有的颜色不列。"""
    balls, areas, lines = set(), set(), set()
    for rows in drawn.values():
        for it in rows:
            if it.get("shade") == "ball":
                balls.add(_ink(it))
            elif it["kind"] == "shape" and it.get("stroke") is not False or it.get("closed"):
                areas.add(_ink(it))
            elif it["kind"] == "curve":
                lines.add(_ink(it)[0])
    out, seen = [], []
    for g in plan["legend"]:
        ball = {"kind": "shape", "size_mm": 4.0, "role": g["role"], "shade": "ball"}
        area = {"kind": "shape", "shape": "rect", "size_mm": [5.0, 3.6], "role": g["role"]}
        for it in (ball, area):
            _whitened(it)
            _looks(it, False)
        line = {"kind": "curve", "points": [[0, 0], [5, 0]], "role": g["role"], "strokePt": 1.5}
        if _ink(ball) in balls:
            out.append((g, ball))
        elif _ink(area) in areas:
            out.append((g, area))
        elif g["role"] in lines:
            out.append((g, line))
        elif not drawn:
            out.append((g, ball))
    for g, it in out:  # 长得一模一样的色样只留头一条：两个名字共用一种样子，读者分不清
        look = {k: v for k, v in it.items() if k != "at"}
        if look not in [s for _g, s in seen]:
            seen.append((g, look))
    return seen


def _legend(
    plan: dict, area: list[float], origin: list[float], drawn: dict[str, list]
) -> tuple[list[dict], list[dict]]:
    """图例：内容下方居中，色样 + 名字，放不下就折行。会把 `area` 往下放大。"""
    shown = _swatches(plan, drawn)
    rows = [g for g, _it in shown]
    if not rows:
        return [], []
    dot = 5.0
    wide = [dot + 2.0 + _wide(r["text"], 8.5) + 6.0 for r in rows]
    lines: list[list[int]] = [[]]
    for i, w in enumerate(wide):  # 一行放不下就折到下一行
        if lines[-1] and sum(wide[k] for k in lines[-1]) + w > area[2] - 8.0:
            lines.append([])
        lines[-1].append(i)
    tall = LEGEND_ROW_MM * len(lines) + 2.0
    gap = 2.0 if any("panel" in b for b in plan["blocks"]) else 0.0  # 与放大图的底色隔开
    top = area[1] + area[3] + gap
    area[3] += tall + 3.0 + gap
    mid = area[0] + area[2] / 2
    pill = {
        "kind": "shape",
        "shape": "rect",
        "name": "legend",
        "at": [mid, top + tall / 2],
        "size_mm": [max(sum(wide[k] for k in line) for line in lines) + 6.0, tall],
        "cornerRadius": 4.0,
        "stroke": False,
        "shade": "tint-e",
        "style": dict(_SOFT),
    }
    items, texts = [_place(pill, origin)], []
    for n, line in enumerate(lines):
        x = mid - sum(wide[k] for k in line) / 2 + 3.0
        y = top + 1.0 + LEGEND_ROW_MM * (n + 0.5)
        for k in line:
            it = {**shown[k][1], "name": f"legend {k + 1}", "at": [x + dot / 2, y]}
            items.append(_place(it, origin))
            texts.append(
                {
                    "kind": "text",
                    "name": f"legend {k + 1}·says",
                    "text": rows[k]["text"],
                    "at": _pinned([x + dot + 2.0 - origin[0], y - origin[1]]),
                    "attach": "w",
                    "sizePt": 8.5,
                    "bold": True,
                    "role": "text",
                }
            )
            x += wide[k]
    return items, texts


def _stand_in(part: dict) -> list[dict]:
    """没画成的部件：按清单里的框放一个简单形状，关系和标签仍有东西可接。"""
    x, y, w, h = part["box"]
    return [
        {
            "kind": "shape",
            "name": part["name"],
            "shape": "ellipse",
            "at": [x + w / 2, y + h / 2],
            "size_mm": [w, h],
            "role": part["role"],
        }
    ]


def _within(a: list[float], b: list[float]) -> bool:
    return all(a[k] - 0.5 <= b[k] and b[k] + b[k + 2] <= a[k] + a[k + 2] + 0.5 for k in (0, 1))


def _nested(a: list[float], b: list[float]) -> bool:
    return _within(a, b) or _within(b, a)


def _shown_by_place(plan: dict, ln: dict) -> bool:
    """位置已经把关系说清楚、不另画线的：一个在另一个里面，或贴着而且没有方向。贴着但有方向的（传热、受力）照画。"""
    if ln["blocks"]:
        return False
    a, b = (next(p["box"] for p in plan["parts"] if p["name"] == ln[k]) for k in ("from", "to"))
    return _nested(a, b) or (_touching(a, b) and ln["meaning"] == "link")


def _drawn_links(plan: dict) -> list[dict]:
    # 有个部件标着同样的字：它画的就是这个去向，不再画一遍
    boxes = {p["name"]: p["box"] for p in plan["parts"]}

    def said(ln: dict) -> bool:
        if ln["blocks"] or "label" not in ln:
            return False
        a, b = boxes[ln["from"]], boxes[ln["to"]]
        return any(
            p.get("label") == ln["label"]
            and p["name"] not in (ln["from"], ln["to"])
            and _inside(tuple(_centre(p["box"])), _union([a, b]))
            for p in plan["parts"]
        )

    def carried(ln: dict) -> bool:
        """一端本身就是顺着这个方向的细长东西（光束、管段、信号线）：它画的就是去向，贴着它不再叠一个箭头。"""
        if ln["blocks"] or not _touching(boxes[ln["from"]], boxes[ln["to"]]):
            return False
        k = 0 if _sides(boxes[ln["from"]], boxes[ln["to"]])[0] in "ew" else 1
        return any(boxes[ln[e]][k + 2] >= 3 * boxes[ln[e]][3 - k] for e in ("from", "to"))

    return [
        ln
        for ln in plan["links"]
        if not said(ln) and not carried(ln) and not _shown_by_place(plan, ln)
    ]


def _across(a: list[float], b: list[float]) -> tuple[list[float], list[float]]:
    """贴着的两个部件之间的箭头：跨过交界，两头各伸进去一截。→ 相对各自中心的偏移。"""
    s, _t = _sides(a, b)
    k, sign = (0, 1 if s == "e" else -1) if s in "ew" else (1, 1 if s == "s" else -1)
    o = 1 - k
    face = a[k] + a[k + 2] if sign > 0 else a[k]
    lo, hi = max(a[o], b[o]), min(a[o] + a[o + 2], b[o] + b[o + 2])
    cross = lo + (hi - lo) * 0.3 if hi > lo else (_centre(a)[o] + _centre(b)[o]) / 2
    out = []
    for r, way in ((a, -1), (b, 1)):
        p = [0.0, 0.0]
        p[k] = face + way * sign * min(max(r[k + 2] * 0.45, 3.0), 9.0)
        p[o] = cross
        out.append([round(p[z] - _centre(r)[z], 3) for z in (0, 1)])
    return out[0], out[1]


def link_name(ln: dict) -> str:
    return f"{ln['from']}→{ln['to']}" + ("" if ln["meaning"] == "flow" else f"·{ln['meaning']}")


#: 连线说明文字的条目名后缀（部件标签用 `·label`）
_LINK_LABEL = "·says"


def _beside(a: list[float], s: str, b: list[float], t: str, other: bool) -> dict | None:
    """直箭头：文字贴着它中点的一侧。"""
    p, q = ([r[k] + r[k + 2] * _SIDE_AT[v][k] for k in (0, 1)] for r, v in ((a, s), (b, t)))
    dx, dy = q[0] - p[0], q[1] - p[1]
    if abs(dy) < 6.0:
        return {"offset_mm": [0.0, 1.0 if other else -1.0], "attach": "n" if other else "s"}
    if abs(dx) < 6.0:
        return {"offset_mm": [-1.0 if other else 1.0, 0.0], "attach": "e" if other else "w"}
    right, left = (
        (([1.0, -1.0], "sw"), ([-1.0, 1.0], "ne"))
        if dx * dy > 0
        else (([1.0, 1.0], "nw"), ([-1.0, -1.0], "se"))
    )
    offset, attach = left if other else right
    return {"offset_mm": offset, "attach": attach}


def _touching(a: list[float], b: list[float]) -> bool:
    """两个部件贴着（或叠着）：中间塞不下箭头。"""
    return _gap(a, b) < TOUCH_MM


def label_name(part: dict) -> str:
    return f"{part['name']}·label"


def _label_sides(part: dict, rows: list, busy: set[str], stacked: bool = False) -> list[str]:
    """标签先试哪几侧：接着连线的侧排后面；横向展开的线条先放上下，左右两侧离线条太远。"""
    line = rows and rows[0].get("kind") == "curve" and not rows[0].get("closed")
    wide = part["box"][2] >= part["box"][3] * (1 if line else 4)
    order = "ewns" if stacked else "nsew" if wide else "ensw"
    return ["in", *sorted(order, key=lambda s: s in busy)]


def build(
    plan: dict,
    full: dict[str, list],
    auto: dict[str, int] | None = None,
    room: tuple = (0.0, 0.0, 0.0, 0.0),
) -> tuple[dict, list[dict]]:
    """清单 + 画好的部件 → `(图框条目, 其余条目)`。叠放：部件照清单顺序，连线在部件之上，文字最上。
    斜的直箭头，说明文字贴着它的中点放；`auto` 记着它压到过几次东西：
    一次换到线的另一侧，两次改由引擎让位。"""
    drawn, order = sealed(plan, _kept_inside(plan, full))
    area = _tight(plan, drawn)
    for k in (0, 1):  # `room`：左、上、右、下各再放宽多少；页面装不下就到页面为止
        more = min(room[k] + room[k + 2], max(0.0, plan["page"][k] - 0.8 - area[k + 2]))
        if more > 0:
            area[k] -= more * room[k] / (room[k] + room[k + 2])
            area[k + 2] += more
    origin = area[:2]
    inside = list(area)  # 弯的连线只在内容范围里绕，不绕到下方的图例上
    row = _legend(plan, area, origin, drawn)
    items: list[dict] = _panels(plan, origin)
    by_name = {p["name"]: p for p in plan["parts"]}
    for p in (by_name[n] for n in order):
        items += [_place(it, origin) for it in drawn.get(p["name"]) or _stand_in(p)]
    boxes = {p["name"]: p["box"] for p in plan["parts"]}
    blocks = _step_boxes(plan)
    items += row[0]
    texts: list[dict] = row[1]
    titles = [_heading_box(plan, b) for b in plan["blocks"] if "heading" in b]
    busy: dict[str, set[str]] = {}  # 部件的哪几侧接着连线：标签先放别的侧
    for ln in _drawn_links(plan):
        look = LINKS[ln["meaning"]]
        name = link_name(ln)
        if ln["blocks"]:
            p, q = _block_arrow(*_facing(plan, blocks, ln))
            ends_mm = (p, q)
            ends = [_pinned([v[0] - origin[0], v[1] - origin[1]]) for v in (p, q)]
        else:
            rest = [v for k, v in boxes.items() if k not in (ln["from"], ln["to"])] + titles
            bend = None
            aside = _abreast(ln, plan["links"], boxes)
            if aside is not None:
                ln = {k: v for k, v in ln.items() if k != "route"}
            if ln.get("route") == "elbow":
                bend = _elbow(boxes[ln["from"]], boxes[ln["to"]], rest)
                if bend is None:
                    ln = {k: v for k, v in ln.items() if k != "route"}
            s, t = bend[1:] if bend else _route(boxes[ln["from"]], boxes[ln["to"]], rest)
            lean = 0.25
            here = boxes[ln["from"]], boxes[ln["to"]]
            if aside is not None:
                s, t = _sides(*here)
            blocked = (
                aside is None
                and "route" not in ln
                and _crossed(here[0], s, here[1], t, rest)[0] > 1
            )
            if blocked and not _touching(*here) and not _nested(*here) and not _nested(*here[::-1]):
                between = any(_touching(here[0], r) and _touching(r, here[1]) for r in rest)
                if not between:
                    ln = {**ln, "route": "curve"}
            if ln.get("route") == "curve":
                s, t, lean = _bend(boxes[ln["from"]], boxes[ln["to"]], rest, inside)
            ends = []
            if _touching(boxes[ln["from"]], boxes[ln["to"]]):
                bend = None
                for part, off in zip(
                    (ln["from"], ln["to"]), _across(boxes[ln["from"]], boxes[ln["to"]])
                ):
                    ends.append({**_on(part, "center"), "offset_mm": off})
            for part, side in () if ends else ((ln["from"], s), (ln["to"], t)):
                spot = _on(part, side)
                if aside is not None:
                    spot["offset_mm"] = [0.0, aside] if side in "ew" else [aside, 0.0]
                elif off := _port(drawn.get(part) or [], side):
                    spot["offset_mm"] = off
                ends.append(spot)
            crossing = "offset_mm" in ends[0] and ends[0]["anchor"]["item"]["point"] == "center"
            busy.setdefault(ln["from"], set()).add(s)
            busy.setdefault(ln["to"], set()).add(t)
        it = {"kind": "arrow", "name": name, "from": ends[0], "to": ends[1], **look}
        if ln["blocks"] and ln["meaning"] in ("flow", "become"):
            it = _broad_arrow(
                name, [p[0] - origin[0], p[1] - origin[1]], [q[0] - origin[0], q[1] - origin[1]]
            )
        # 直的是原生箭头，弯的、折的才是连线路径
        if not ln["blocks"] and bend:
            it.update(kind="connector", route=bend[0])
        elif ln.get("route") == "curve" and it["kind"] == "arrow":
            it.update(kind="connector", route="curve", **({} if ln["blocks"] else {"bend": lean}))
        items.append(it)
        if "label" in ln:
            tag = {
                "kind": "text",
                "name": f"{name}{_LINK_LABEL}",
                "text": ln["label"],
                "at": _on(name, "center"),
                "role": "text.muted",
            }
            tried = (auto or {}).get(tag["name"], 0)
            if ln["blocks"]:
                a, b = blocks[ln["from"]], blocks[ln["to"]]
                tag.update(sizePt=9, bold=True, role="text", place=["n", "s"])
                if abs(ends_mm[1][1] - ends_mm[0][1]) > abs(ends_mm[1][0] - ends_mm[0][0]):
                    tag["place"] = ["w", "e"]
                tag["text"] = _wrapped(ln["label"], max(_gap(a, b) + 4.0, 16.0), 9)
            elif it["kind"] == "connector" and it["route"] == "curve" and tried < 2:
                spot = _on_arc(boxes[ln["from"]], s, boxes[ln["to"]], t, lean, tried == 1)
                tag["at"]["offset_mm"], tag["attach"] = spot["offset_mm"], spot["attach"]
            elif bend and tried < 2:
                spot = _on_leg(boxes[ln["from"]], boxes[ln["to"]], *bend, tried == 1)
                tag["at"]["offset_mm"], tag["attach"] = spot["offset_mm"], spot["attach"]
            elif it["kind"] == "arrow" and not crossing and tried < 2:
                run = _gap(boxes[ln["from"]], boxes[ln["to"]])
                tag["text"] = _wrapped(ln["label"], max(run - 2.0, 16.0), 8)
                if spot := _beside(boxes[ln["from"]], s, boxes[ln["to"]], t, tried == 1):
                    tag["at"]["offset_mm"], tag["attach"] = spot["offset_mm"], spot["attach"]
            texts.append(tag)
    for p in plan["parts"]:
        if "label" in p:
            texts.append(
                {
                    "kind": "text",
                    "name": label_name(p),
                    "text": p["label"],
                    "at": _on(p["name"], "center"),
                    "place": _label_sides(
                        p, drawn.get(p["name"]) or [], busy.get(p["name"], set()), _stacked(plan, p)
                    ),
                    "role": "text",
                }
            )
    for b in plan["blocks"]:
        if "heading" in b:
            c = _centre(_heading_box(plan, b))
            spot = [c[0] - origin[0], max(c[1] - origin[1], 1.0 + HEADING_MM / 2)]
            texts.append(
                {
                    "kind": "text",
                    "name": f"{b['name']}·heading",
                    "text": b["heading"],
                    "at": _pinned(spot),
                    "attach": "center",
                    "sizePt": _heading_pt(plan),
                    "bold": True,
                    "role": "text",
                }
            )
    if plan["border"]:
        items.insert(
            0,
            {
                "kind": "shape",
                "shape": "rect",
                "name": "border",
                "at": _pinned([area[2] / 2, area[3] / 2]),
                "size_mm": [area[2] - 1.0, area[3] - 1.0],
                "cornerRadius": 6.0,
                "strokePt": 1.2,
                "style": {"color": {"ref": "roles.membrane_protein.line"}},
            },
        )
    for i, n in enumerate(plan["notes"]):
        # 写在某个部件里面的锚在那个部件上：跟着它走，也不算压着它
        home = min(
            (p for p in plan["parts"] if _inside(tuple(n["at"]), p["box"])),
            key=lambda p: p["box"][2] * p["box"][3],
            default=None,
        )
        if home is None:
            at = _pinned([n["at"][0] - origin[0], n["at"][1] - origin[1]])
        else:
            c = _centre(home["box"])
            at = {
                **_on(home["name"], "center"),
                "offset_mm": [n["at"][0] - c[0], n["at"][1] - c[1]],
            }
        texts.append(
            {
                "kind": "text",
                "name": f"note {i + 1}",
                "text": n["text"],
                "at": at,
                "attach": "center",
                "role": "text.muted",
                **({"sizePt": 14, "bold": True} if n["text"] in _SIGNS else {}),
            }
        )
    for i, d in enumerate(plan["dims"]):
        name = f"dim {i + 1}"
        ends = [[v[k] for k in (0, 1)] for v in dim_ends(plan, d)]
        line = {
            "kind": "curve",
            "name": name,
            "points": ends,
            "strokePt": 0.5,
            "headStart": "stealth",
            "headEnd": "stealth",
            "style": {"color": {"ref": "arrow.line"}},
        }
        items.append(_place(line, origin))
        flat = abs(ends[0][0] - ends[1][0]) >= abs(ends[0][1] - ends[1][1])
        texts.append(
            {
                "kind": "text",
                "name": f"{name}·says",
                "text": d["text"],
                "at": _on(name, "center"),
                "place": ["n", "s"] if flat else ["e", "w"],
                "role": "text",
            }
        )
    for t in texts:
        if plan.get("_serif"):
            t["fontFamily"] = "serif"
        if vectorscene.is_stat_text(t["text"]):
            t["provenance"] = "user"  # 用户原话里有才收（`_stat_gate`），没有的会被点名丢掉
    return _frame(plan, area), items + texts


def _overhang(kept: list[dict], res: dict) -> tuple:
    """文字伸出图框多少（左、上、右、下，含 2 mm 留白）；都在里面回四个 0。"""
    boxes = _local_boxes(kept, res)
    edge = [
        _doc_box(o) for o in res["changed"] if o["id"] in res["item_ids"].get(f"{FRAME}__box", [])
    ]
    texts = [boxes[it["name"]] for it in kept if it["kind"] == "text" and it["name"] in boxes]
    if not edge or not texts:
        return (0.0, 0.0, 0.0, 0.0)
    (x, y, w, h), (tx, ty, tw, th) = _union(edge), _union(texts)
    out = (x - tx, y - ty, tx + tw - x - w, ty + th - y - h)
    return tuple(v + 2.0 if v > 0.1 else 0.0 for v in out)


def assemble(plan: dict, drawn: dict[str, list], bench: Bench) -> dict | None:
    """拼成一份补丁并在真画布上干跑 → `{ops, lost, found}`；连最后的兜底都落不下回 None。

    个别部件和别的凑在一起过不了的，整个部件换成简单形状再试，不拖垮整张图。"""
    drawn, full = dict(drawn), realized(plan, drawn)
    # 空白页上从头画的示意图用衬线字；页面上已有东西的跟着原来的字体
    plan = {**plan, "_serif": not bench.canvas.get("objects")}
    auto: dict[str, int] = {}
    room = (0.0, 0.0, 0.0, 0.0)
    seats: dict[str, dict] = {}
    for _ in range(len(plan["parts"]) + 2 * len(plan["links"]) + 4):
        frame, items = build(plan, full, auto, room)
        if seats:
            items = [{**it, **seats[it["name"]]} if it["name"] in seats else it for it in items]
            items = [{k: v for k, v in it.items() if v is not None} for it in items]
            items += [s["_lead"] for s in seats.values() if "_lead" in s]
            for it in items:
                it.pop("_lead", None)
        kept, res, lost = bench.settle(frame, items)
        if res is None:
            return None
        stay = {it["name"] for it in kept}
        broken = [p["name"] for p in plan["parts"] if p["name"] not in stay and p["name"] in full]
        if broken:
            full.pop(broken[0])
            drawn.pop(broken[0], None)
            continue
        found = problems(plan, full, kept, res)
        pinned = {it["name"] for it in kept if it["name"].endswith(_LINK_LABEL) and "attach" in it}
        hit = pinned & {n for f in found if f["kind"] == "check" for n in (f["item"], *f["with"])}
        hit = {n for n in hit if auto.get(n, 0) < 2}  # 两边都试过、也让引擎让过了：就这样
        if hit:
            auto = {**auto, **{n: auto.get(n, 0) + 1 for n in hit}}
            continue
        if not any(room) and any(room := _overhang(kept, res)):
            continue
        if not seats and (seats := _reseated(plan, kept, res, found)):
            continue
        kept, res = _grouped(plan, full, frame, kept, res, bench)
        found = problems(plan, full, kept, res)
        return {
            "ops": add_ops(frame, kept),
            "lost": lost,
            "found": found,
            "drawn": drawn,
            "scene_fingerprint": res.get("scene_fingerprint"),
        }
    return None


def _homes(plan: dict, full: dict[str, list], kept: list[dict]) -> dict[str, tuple]:
    """条目名 → 它该进的组（外 → 内）：步骤 ▸ 部件。部件的名字、引线跟着部件；连线和它的说明自成一组。"""
    owner = {it["name"]: p["name"] for p in plan["parts"] for it in full.get(p["name"]) or []}
    owner |= {p["name"]: p["name"] for p in plan["parts"]}
    owner |= {label_name(p): p["name"] for p in plan["parts"]}
    titles: dict[str, str] = {}
    for b in plan["blocks"]:
        said, n = b.get("heading") or b["name"], 1
        while (one := said if n == 1 else f"{said} {n}") in titles.values() or one in owner:
            n += 1
        titles[b["name"]] = one
    several = len(plan["blocks"]) > 1

    def block(name: str | None) -> tuple:
        return (titles[name],) if several and name in titles else ()

    home = {p["name"]: block(p["block"]) for p in plan["parts"]}
    ties, used = {}, {*titles.values(), *owner}
    for ln in plan["links"]:
        ends = {home.get(ln["from"]), home.get(ln["to"])}
        same = ends.pop() if len(ends) == 1 and not ln["blocks"] else ()
        said = ln.get("label")
        said = link_name(ln) if not said or said in used else said
        used.add(said)
        ties[link_name(ln)] = (*(same or ()), said)
    out: dict[str, tuple] = {}
    for it in kept:
        name = it["name"].removesuffix("·lead")
        stem = name.removesuffix(_LINK_LABEL)
        on = next((n for n in _refs(it) if n in owner), None)
        if name in owner or it.get("block") in home:
            who = owner.get(name) or it["block"]
            out[it["name"]] = (*home[who], who)
        elif stem in ties:
            out[it["name"]] = ties[stem]
        elif name.split("·")[0].split(" ")[0] == "legend":
            out[it["name"]] = ("legend",)
        elif name.startswith("dim "):
            out[it["name"]] = (name.removesuffix("·says"),)
        elif name.rsplit("·", 1)[0] in titles:  # 标题、底板、扇面
            out[it["name"]] = block(name.rsplit("·", 1)[0])
        elif on:  # 写在部件里的说明
            out[it["name"]] = (*home[owner[on]], owner[on])
        else:
            out[it["name"]] = ()
    return out


def _grouped(
    plan: dict, full: dict[str, list], frame: dict, kept: list[dict], res: dict, bench: Bench
) -> tuple[list[dict], dict]:
    """同一步骤、同一部件的东西排到一起成组。画面有一点变化就不做。"""
    by_id = {o["id"]: o for o in res["changed"]}
    ids = res.get("item_ids") or {}
    mine = {it["name"]: [by_id[i] for i in ids.get(it["name"], []) if i in by_id] for it in kept}
    parts = {it["name"] for p in plan["parts"] for it in full.get(p["name"]) or []}
    order, chains = drawgroups.arrange(
        [it["name"] for it in kept],
        _homes(plan, full, kept),
        {n: [b for o in objs for b in drawlabels.solid(o)] for n, objs in mine.items()},
        {it["name"]: _refs(it) for it in kept},
        {it["name"] for it in kept} - parts - {p["name"] for p in plan["parts"]},
        {n: len(objs) for n, objs in mine.items()},
    )
    by_name = {it["name"]: it for it in kept}
    new = []
    for n in order:
        it = {k: v for k, v in by_name[n].items() if k not in ("frame", "block")}
        new.append({**it, "frame": FRAME, "block": list(chains[n])} if chains[n] else it)
    before = _local_boxes(kept, res)
    for pin in (False, True):
        if pin:  # 名字的位置是引擎按先后让出来的：顺序变了就钉在原处
            new = [_held_still(it, before, _aligned(kept, res)) for it in new]
        got, err = bench.try_ops(add_ops(frame, new))
        if err is not None:
            continue
        now = _local_boxes(new, got)
        same = _aligned(new, got) == _aligned(kept, res) and now.keys() == before.keys()
        if same and all(abs(a - b) < 0.02 for n in now for a, b in zip(now[n], before[n])):
            return new, got
    return kept, res


def _aligned(kept: list[dict], res: dict) -> dict[str, str]:
    """文字条目 → 它靠哪边对齐。"""
    by_id = {o["id"]: o for o in res["changed"]}
    ids = res.get("item_ids") or {}
    texts = [(it["name"], by_id.get(next(iter(ids.get(it["name"], [])), ""))) for it in kept]
    return {n: o.get("align") or "left" for n, o in texts if o and o["type"] == "text"}


def _held_still(it: dict, boxes: dict[str, list[float]], align: dict[str, str]) -> dict:
    """引擎放好的名字钉在原处，照它对齐的那条边钉。"""
    who = next(iter(_refs(it)), None)
    if it["kind"] != "text" or "place" not in it or who not in boxes or it["name"] not in boxes:
        return it
    box, base = boxes[it["name"]], _centre(boxes[who])
    side = {"left": "w", "right": "e"}.get(align.get(it["name"], ""), "center")
    c = [{"w": box[0], "e": box[0] + box[2]}.get(side, _centre(box)[0]), _centre(box)[1]]
    at = {**_on(who, "center"), "offset_mm": [round(c[k] - base[k], 3) for k in (0, 1)]}
    return {**{k: v for k, v in it.items() if k != "place"}, "at": at, "attach": side}


def _reseated(plan: dict, kept: list[dict], res: dict, found: list[dict]) -> dict[str, dict]:
    """压着东西、离得太远的标签与连线说明：照画面上各样东西的真实位置另找空处 → `条目名 → 要改的键`。"""
    boxes = _local_boxes(kept, res)
    by_name = {it["name"]: it for it in kept}
    owner = {label_name(p): p["name"] for p in plan["parts"] if "label" in p}
    owner |= {f"{link_name(ln)}{_LINK_LABEL}": link_name(ln) for ln in _drawn_links(plan)}
    notes = {n: n for n in boxes if n.startswith("note ") and by_name[n]["kind"] == "text"}
    owner |= {n: n for n in notes if by_name[n]["text"] not in _SIGNS}
    bad = {n for f in found if f["kind"] == "check" for n in (f["item"], *f["with"])}
    bad |= {
        label_name(p)
        for p in plan["parts"]
        if any(f["kind"] == "far" and f["item"] == p["name"] for f in found)
    }
    home = {p["name"]: p["block"] for p in plan["parts"]}
    sheets = {b["name"]: boxes.get(f"{b['name']}·panel") for b in plan["blocks"]}

    def strangers(who: str) -> list[list[float]]:
        """别的块的底板：名字写上去就像是那一块里的东西。"""
        return [v for k, v in sheets.items() if v and who in home and k != home[who]]

    def others(who: str) -> list[list[float]]:
        return [boxes[n] for n in home if n != who and n in boxes]

    vague = {
        n
        for n, who in owner.items()
        if who in home and n in boxes and who in boxes
        and (
            drawlabels.unclear(boxes[n], boxes[who], others(who))
            or any(drawlabels.overlap(boxes[n], v) > 1.0 for v in strangers(who))
        )
    }  # fmt: skip
    move = []
    for name, who in owner.items():
        if name in boxes and who in boxes:
            far = name.endswith(_LINK_LABEL) and _gap(boxes[name], boxes[who]) > 6.0
            if name in bad or far or name in vague:
                move.append(name)
    if not move or f"{FRAME}__box" not in (res.get("item_ids") or {}):
        return {}
    ids = {i: n for n, got in res["item_ids"].items() for i in got}
    edge = _union([_doc_box(o) for o in res["changed"] if ids.get(o["id"]) == f"{FRAME}__box"])
    taken, mine, ground = [], {}, []
    for o in res["changed"]:
        name = ids.get(o["id"], "")
        if name in move or name == "border" or name == f"{FRAME}__box":
            if name in move:
                mine.setdefault(name, o)
            continue
        if name.endswith(("·panel", "·zoom")):
            continue
        if _pale(o):
            ground.append((name.split("·")[0], _doc_box(o)))
            continue
        weight = drawlabels.WORDS if o["type"] == "text" else 1.0
        taken += [(b, weight) for b in drawlabels.solid(o)]
    area = [edge[0] + 1.5, edge[1] + 1.5, edge[2] - 3.0, edge[3] - 3.0]
    plain = {p["name"] for p in plan["parts"] if _plain(p["name"], ids, res["changed"])}
    out: dict[str, dict] = {}
    # 目标小的先挑：它能放的地方少
    for name in sorted(move, key=lambda n: boxes[owner[n]][2] * boxes[owner[n]][3]):
        if name not in mine:
            continue
        who, o = owner[name], mine[name]
        size, target = o.get("sizePt", 8), boxes[who]
        link = name.endswith(_LINK_LABEL)
        whole = o["text"].replace("\n", " ")
        texts = list(dict.fromkeys((whole, _wrapped(whole, max(min(target[2], 30.0), 14.0), size))))
        sizes = [
            (
                max(_wide(row, size) for row in one.split("\n")) + 1.0,
                len(one.split("\n")) * size * 1.25 * 25.4 / 72,
            )
            for one in texts
        ]
        spots = [target]
        if name in notes:  # 自由文字说的是它原来那个点
            mid = _centre(target)
            spots = [[mid[0] - 0.5, mid[1] - 0.5, 1.0, 1.0]]
        if link:
            spots = [
                b
                for x in res["changed"]
                if ids.get(x["id"]) == who
                for dots in [drawlabels.solid(x)]
                for b in ([dots[len(dots) * k // 20] for k in (10, 7, 13, 5, 15)] if dots else [])
            ] or [target]
        rivals = [boxes[p["name"]] for p in plan["parts"] if p["name"] in boxes]
        rivals = [b for b in rivals if not link and b != target and not _nested(b, target)]
        rivals = [b for b in rivals if name not in notes and not _nested(target, b)]
        off = [(v, 0.5) for v in strangers(who)]
        # 浅色的大背景：包着这个东西的，名字可以写在上面；别的照样算挡着
        off += [(b, 0.01 if n != who and drawlabels.holds(b, target) else 1.0) for n, b in ground]
        got, which, near, gap = drawlabels.seat(
            spots, sizes, taken + off, area, who in plain, rivals
        )
        taken.append((got, drawlabels.WORDS))
        c, base = _centre(got), _centre(target)
        if name in notes or link and by_name[who]["kind"] != "arrow":
            at = _pinned([c[0] - edge[0], c[1] - edge[1]])
        else:
            at = {**_on(who, "center"), "offset_mm": [round(c[k] - base[k], 3) for k in (0, 1)]}
        out[name] = {"text": texts[which], "at": at, "attach": "center", "place": None}
        # 离得远、或者读者可能认错主人的，都拉一条引线指到自己身上
        doubt = who in home and drawlabels.unclear(got, target, others(who))
        # 写在包着它的大背景上：不指一下，就像是那片背景的名字
        upon = any(
            n != who and drawlabels.holds(b, target) and drawlabels.holds(b, got) for n, b in ground
        )
        doubt = doubt or upon
        if gap > drawlabels.LEAD_MM or doubt:
            tail, tip = drawlabels.lead(got, near)
            short = math.dist(tail, tip) < drawlabels.STUB_MM
            if short and gap <= drawlabels.LEAD_MM and not upon:
                continue
            if not link and name not in notes:
                tip = _on_edge([o for o in res["changed"] if ids.get(o["id"]) == who], tail, tip)
            mid = _centre(near)
            if doubt:  # 指进里面一点：贴着边的话，里外两层分不清说的是哪层
                far = math.dist(tip, mid) or 1.0
                step = min(1.2, far) / far
                tip = [tip[k] + (mid[k] - tip[k]) * step for k in (0, 1)]
            line = {
                "kind": "curve",
                "name": f"{name}·lead",
                "points": [[p[k] - edge[k] for k in (0, 1)] for p in (tail, tip)],
                "strokePt": 0.5,
                "style": {"color": {"ref": "arrow.line"}},
            }
            out[name]["_lead"] = _place(line, [0.0, 0.0])
            taken += [(b, 1.0) for b in drawlabels._dots([tail, tip])]
    return out


def _on_edge(own: list[dict], tail: list[float], tip: list[float]) -> list[float]:
    """引线指到轮廓上：形状不规则时，外接框的边上什么也没有。"""
    if len(own) != 1 or own[0]["type"] != "path" or own[0].get("fill") in (None, "none"):
        return tip
    rim = [_centre(b) for b in drawlabels.solid({**own[0], "fill": None})]
    return min(rim, key=lambda q: math.dist(q, tail), default=tip)


def _pale(o: dict) -> bool:
    """一大片浅色的底（地层、液体、外壳里面）：深色的字写在上面看得清。"""
    c = o.get("fill")
    return (
        o["type"] in ("shape", "path")
        and isinstance(c, str)
        and len(c) == 7
        and sum(int(c[k : k + 2], 16) for k in (1, 3, 5)) > 480
        and min(o["w"], o["h"]) > 8.0
        and o["w"] * o["h"] > 400.0
    )


def _plain(name: str, ids: dict[str, str], objs: list[dict]) -> bool:
    """只有一个浅色大图形的部件：字可以直接写在里面。"""
    own = [o for o in objs if ids.get(o["id"], "").split("·")[0] == name and o["type"] != "text"]
    if len(own) != 1 or own[0]["type"] != "shape" or own[0].get("shape") not in ("rect", "ellipse"):
        return False
    c = own[0].get("fill") or "#FFFFFF"
    return len(c) == 7 and sum(int(c[k : k + 2], 16) for k in (1, 3, 5)) > 480


# ------------------------------------------------------------------ 四、照清单核对
def _backdrop(name: object) -> bool:
    """底板、放大扇面、图例底：文字本来就写在它上面。"""
    return isinstance(name, str) and (name == "legend" or name.endswith(("·panel", "·zoom")))


def _says_across(plan: dict, name_of: dict, who: object, others: object) -> bool:
    """跨过交界的箭头，说明文字只能写在两端的部件上：和这两个部件重叠不算压字。"""
    met = {name_of.get(x) for x in [who, *(others or [])] if isinstance(x, str)}
    boxes = {p["name"]: p["box"] for p in plan["parts"]}
    return any(
        met <= {f"{link_name(ln)}{_LINK_LABEL}", ln["from"], ln["to"]}
        for ln in plan["links"]
        if not ln["blocks"] and _touching(boxes[ln["from"]], boxes[ln["to"]])
    )


def problems(plan: dict, drawn: dict[str, list], kept: list[dict], res: dict) -> list[dict]:
    """清单逐项核对 → `[{kind, item, why}]`：`part`（没画成、用简单形状顶着）、`count`（个数不对）、`link` / `text`（没落下来）、`far`（标签离得远）。"""
    stay = {it["name"] for it in kept}
    boxes = _local_boxes(kept, res)
    out = []
    for p in plan["parts"]:
        if p["name"] not in drawn:
            out.append({"kind": "part", "item": p["name"], "why": "没有画成，现在是一个简单形状"})
        elif "count" in p and "array" not in p:
            n = _count(drawn[p["name"]])
            more = n is not None and n > p["count"] >= MANY  # 补满了的一片，多几粒不算错
            if n is not None and not more and abs(n - p["count"]) > max(1, p["count"] * 0.3):
                out.append(
                    {
                        "kind": "count",
                        "item": p["name"],
                        "why": f"清单是 {p['count']} 个，画了 {n} 个",
                    }
                )
        if "label" in p:
            tag, box = boxes.get(label_name(p)), boxes.get(p["name"])
            if label_name(p) not in stay:
                out.append({"kind": "text", "item": p["label"], "why": "标签没有放下"})
            elif tag and box and _gap(tag, box) > LABEL_FAR_MM:
                out.append({"kind": "far", "item": p["name"], "why": "标签离它太远，周围太挤"})
    seen = {_same(p["what"]) for p in plan["parts"] if "label" in p}
    seen |= {_same(p["label"]) for p in plan["parts"] if "label" in p}
    seen |= {_same(g["text"]) for g in plan["legend"]}
    heads = {b["name"] for b in plan["blocks"] if "heading" in b}
    for p in plan["parts"]:
        alone = p["block"] in heads and sum(q["block"] == p["block"] for q in plan["parts"]) == 1
        if "label" not in p and not alone and (not p["what"] or _same(p["what"]) not in seen):
            out.append({"kind": "unnamed", "item": p["name"], "why": "图上没有写它是什么"})
    out += [
        {
            "kind": "unnamed",
            "item": f"{ln['from']}→{ln['to']}",
            "why": "这一步做了什么、发生了什么没有写",
        }
        for ln in plan["links"]
        if ln["blocks"] and "label" not in ln
    ]
    out += [
        {"kind": "link", "item": f"{ln['from']}→{ln['to']}", "why": "连线没有画成"}
        for ln in _drawn_links(plan)
        if link_name(ln) not in stay
    ]
    out += [
        {"kind": "link", "item": f"{ln['from']}→{ln['to']}", "why": "两端对不上清单里的部件"}
        for ln in plan["lost_links"]
    ]
    out += [
        {
            "kind": "layout",
            "item": "、".join(r["parts"]),
            "why": f"位置关系 {r['rule']} 与别的关系矛盾，没有照做",
        }
        for r in plan["unmet"]
    ]
    # 画布核对没过的（压字、箭头穿过东西……）：对象 id 换成条目名，模型才知道说的是谁
    name_of = {i: n for n, ids in (res.get("item_ids") or {}).items() for i in ids}
    for f in res.get("failed") or []:
        who = f.get("item")
        others = (f.get("detail") or {}).get("with") if isinstance(f.get("detail"), dict) else None
        if f.get("check") == "page" and name_of.get(who) == f"{FRAME}__box":
            continue  # 只用来定位、画不出来的外框；画得出来的东西各自都查
        if f.get("check") == "text" and _backdrop(name_of.get(who)):
            continue
        if f.get("check") == "text" and _says_across(plan, name_of, who, others):
            continue
        met = sorted(
            {name_of.get(x, "页面上原有的内容") for x in others or [] if isinstance(x, str)}
        )
        out.append(
            {
                "kind": "check",
                "item": name_of.get(who, str(who)),
                "with": met,
                "why": f"核对没过（{f.get('check')}）" + (f"，与{'、'.join(met)}" if met else ""),
            }
        )
    return out


def _count(items: list[dict]) -> int | None:
    """这个部件里最多的那种小东西画了几个；沿线按间距排的数不出来，回 None。"""
    most = len(items)
    for it in items:
        rep = it.get("repeat")
        if not isinstance(rep, dict):
            continue
        if _is_heap(it) or ("along" in rep and not _num(rep.get("count"))):
            return None
        n = rep.get("count") if "along" in rep else (rep.get("cols") or 1) * (rep.get("rows") or 1)
        most = max(most, int(n))
    return most


def _local_boxes(kept: list[dict], res: dict) -> dict[str, list[float]]:
    """条目名 → 落地后的外框。对象的锚点记录里写着它是哪个条目；批量重复的取整批。"""
    out: dict[str, list[float]] = {}
    ids = res.get("item_ids") or {}
    by_id = {o["id"]: o for o in res["changed"]}
    for it in kept:
        objs = [by_id[i] for i in ids.get(it["name"], []) if i in by_id]
        if objs:
            out[it["name"]] = _union([_doc_box(o) for o in objs])
    return out


# ------------------------------------------------------------------ 五、看图修正：只重画点名的部件
def _shown_drawn(names: list[str], drawn: dict[str, list]) -> dict:
    return {
        n: drawn[n] if len(drawn[n]) <= MAX_SHOWN else f"（{len(drawn[n])} 条，略；要改就整个重写）"
        for n in names
        if n in drawn
    }


def revise_block(plan: dict, drawn: dict[str, list], found: list[dict], with_image: bool) -> str:
    names = [p["name"] for p in plan["parts"]]
    return "\n".join(
        [
            "<revise>",
            "整张图已经拼好"
            + (
                "，附图是它现在的样子（可能还有页面上原有的内容）。"
                if with_image
                else "（这次没有截图，只凭下面的核对结果判断）。"
            ),
            "请对照用户的指令与清单检查：每样东西认不认得出来、大小和位置是否合适、该相接的有没有接上、有没有不该有的压叠、关系和相接对不对。"
            "再**当一个没看过指令的读者**从头看一遍：每样东西叫不叫得出名字？每个箭头说不说得出是什么作用？只看图能不能讲出 `story` 里的每一句？"
            '讲不出来的，缺字就给 `labels`: {"部件名" 或 "从→到": "要写的字"}（写空字符串 = 去掉多余、重复的字），缺画面就重画那个部件。',
            "**只重画需要改的部件**，每个写全；都合适就给空的 `parts`。",
            '只是位置、大小、对齐不对的**不要重画**：给 `boxes`: {"部件名": [x, y, w, h]}（图内毫米），或在 `layout` 里补位置关系'
            "（touch / align / inside / same_size / spread，写法同清单，第一个是基准），画好的内容由程序搬过去。"
            '标签、连线由程序跟着重排。输出：`{"parts": {…}, "labels": {…}, "boxes": {…}, "layout": […]}`。',
            "核对结果：" + _dumps([{"item": f["item"], "why": f["why"]} for f in found]),
            "现在的位置关系：" + _dumps(plan["layout"]),
            "现在的画法：" + _dumps(_shown_drawn(names, drawn)),
            "</revise>",
        ]
    )


def moved_plan(plan: dict, boxes: object, layout: object = None, labels: object = None) -> dict:
    """看图修正给的新框、新补的位置关系并进清单（只认已有的部件），重新算一遍位置。"""
    out = copy.deepcopy(plan)
    names = {p["name"] for p in out["parts"]}
    if isinstance(labels, dict):
        ends = {f"{ln['from']}→{ln['to']}": ln for ln in out["links"]}
        for who, one in [*((p["name"], p) for p in out["parts"]), *ends.items()]:
            if isinstance(labels.get(who), str):
                one["label"] = _scripts(_text(labels[who], 80))
                if not one["label"]:
                    del one["label"]
    if isinstance(boxes, dict):
        for p in out["parts"]:
            box = _rect(boxes.get(p["name"]), plan["size"])
            if box is not None:
                p["box"] = box
    more = drawlayout.clean(layout, lambda n: n if isinstance(n, str) and n in names else None)
    # 新说的压过旧的：同一条规则换掉原来那条
    out["layout"] = more + [r for r in out["layout"] if r not in more]
    return arranged(out)


def moved_items(old: dict, new: dict, drawn: dict[str, list]) -> dict[str, list]:
    """框变了、没有重画的部件：画好的条目搬进新的框。"""
    was = {p["name"]: p for p in old["parts"]}
    out = {}
    for p in new["parts"]:
        if items := drawn.get(p["name"]):
            q = was[p["name"]]
            a, b = (q["box"], p["box"]) if _is_whole(q, items) else (draw_box(q), draw_box(p))
            out[p["name"]] = drawlayout.refit(items, a, b)
    return out


def unhandled(plan: dict, found: list[dict], locale: str | None) -> list[dict]:
    """清单里没做到的，给用户看的一句话（方案卡「未能处理」一栏）。标签远近、个数出入不打扰用户。"""
    zh = str(locales.normalize_ui_locale(locale) or ("en" if locale else "zh")).startswith("zh")
    words = {
        "part": ("「{}」暂以简单形状代替", "“{}” is shown as a simple shape for now"),
        "link": ("「{}」之间的连线未能添加", "The connector “{}” could not be added"),
        "text": ("文字「{}」未能添加", "The text “{}” could not be added"),
    }
    return [
        {"reason": words[f["kind"]][0 if zh else 1].format(f["item"])}
        for f in found
        if f["kind"] in words
    ]
