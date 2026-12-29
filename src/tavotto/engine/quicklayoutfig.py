"""图内排版（ADR 0199 §十二）的开源几何：认主坐标轴、认跟着走的元素、按确定规则摆它们、量验收指标。

一张图里本来就有好几个子图（`subplots` / `GridSpec` / 手摆的 `add_axes`）时，一键排版排的单位是**主坐标轴**。
本模块只读 manifest（精确几何，ADR 0128 / 0017），不碰文档、不判权益（`license.has` 只在 `quicklayout.py`）：

* `analyze(manifest)`：主轴（去 twin、去色条、去 inset）及各自的文字外沿；色条与宿主；跨几个轴的图级文字；
  脚本画的子图标签；认不出归属的图级元素（障碍物）。
* `solver_input(...)`：给闭源求解器的那一份——只有短号、角色、外框与数字，**不给文字内容**（ADR 0198 §三）。
* `follow(...)`：求解器挪了主轴之后，twin、色条、共享轴标题、子图标签按确定规则落到哪（开源侧摆，不交给求解器）。
* `check(...)`：ADR 0199 §六 的指标在轴这一级照量（从最终几何量，不信求解器自己的网格）。

坐标：manifest 的 `bbox` 是相对图幅的比例 `[x, y, w, h]`（y 向下）；本模块内部一律换成图幅 mm 的
`[x0, y0, x1, y1]`（y 向下）。`axes.position` 是 matplotlib 的 `[左, 下, 宽, 高]`（y 向上），只在落成覆盖时换。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace

PT_MM = 25.4 / 72.0
#: 认作「脚本画的子图标签」的文字：`(a)`、`a`、`A)`、`a.`——一个字母，可带括号 / 右括号 / 句点
LABEL_RE = re.compile(r"^\(?([A-Za-z])\)?\.?$")
_BOLD_LETTER = re.compile(r"^\$\\mathbf\{([A-Za-z])\}\$$")
# 子图标题里的序号。「(a) 文字」「a) 文字」「（a） 文字」；括号须成对。不留空格的只认带左括号的：半角后面要直接跟汉字
# 或大写字母（「(a)lpha」这种写法是在拼词），全角后面跟汉字或字母。
_TITLE_LETTER = re.compile(
    r"^(?:\((?=[A-Za-z]\))|（(?=[A-Za-z]）)|(?=[A-Za-z]\)[ \t]))([A-Za-z])"
    r"(?:\)(?:[ \t]+\S|(?=[A-Z\u3400-\u4dbf\u4e00-\u9fff]))"
    r"|）(?:[ \t]+\S|(?=[A-Za-z\u3400-\u4dbf\u4e00-\u9fff])))"
)
#: `ax.text` 写的收得更紧：半角括号后必须有空格，全角同上
_TEXT_LETTER = re.compile(
    r"^(?:\((?=[A-Za-z]\)[ \t])|（(?=[A-Za-z]）))([A-Za-z])"
    r"(?:\)[ \t]+\S|）(?:[ \t]+\S|(?=[A-Za-z\u3400-\u4dbf\u4e00-\u9fff])))"
)
#: 只写序号的子图标题：「(a)」「a)」「（a）」
_BRACKET_LETTER = re.compile(r"^(?:\(?(?=[A-Za-z]\))|（(?=[A-Za-z]）))([A-Za-z])[)）]$")
#: 整页连续编号最多编到第几个字母（a–t）；也是不从 a 起的序号认到哪为止
MAX_LETTERS = 20
#: 标签左上角到它那组轴文字外沿左上角之间的竖向空隙（mm）
LABEL_PAD_MM = 0.4
#: 两行的列分界相差不超过图宽的这个比例 = 本来就想对齐（手摆歪了一点），归同一列组
COL_CLASS_TOL = 0.08
#: 验收阈值（与 `quicklayout` 的多图版同一口径，ADR 0199 §六）
ALIGN_TOL_MM = 0.1 * PT_MM
GAP_TOL_MM = 0.1
EDGE_TOL_MM = 0.05
LABEL_TOL_MM = 0.1
#: 归属判据：文字与一个轴在另一维上重叠超过较短一方的这么多，才算覆盖它
COVER_RATIO = 0.5
#: 共享轴标题沿长边与一个轴的绘图区至少重叠这么多（mm），才算覆盖这个轴
COVER_MIN_MM = 1.0
#: 共享轴标题到它覆盖的那几个轴文字外沿的最小空隙（mm）：脚本原样里压着刻度文字的，排完至少空出这么多
SHARED_PAD_MM = 0.8
#: 计入一个轴文字外沿的角色（gid 以该轴 gid 为前缀的元素）
AXES_ROLES = frozenset({"axes", "axes3d"})
#: manifest 带这个键 = 装着的是旧版排版组件：认轴与让位一律照原来的做法（不认 3D 轴、跨行邻轴、靠边图例与共用色条让位）
LEGACY = "ql_legacy"


def axes_roles(manifest: dict) -> frozenset[str]:
    return frozenset({"axes"}) if manifest.get(LEGACY) else AXES_ROLES


INK_ROLES = frozenset({"ticks", "ticklabel", "axis_label", "title", "text", "legend"})


Rect = list[float]


def _finite(*vals: object) -> bool:
    return all(
        isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in vals
    )


def _rect(bbox: list, size: tuple[float, float]) -> Rect | None:
    if not (isinstance(bbox, list) and len(bbox) == 4 and _finite(*bbox)):
        return None
    w, h = size
    x, y, bw, bh = (float(v) for v in bbox)
    return [x * w, y * h, (x + bw) * w, (y + bh) * h]


def _union(rects: list[Rect]) -> Rect:
    return [
        min(r[0] for r in rects),
        min(r[1] for r in rects),
        max(r[2] for r in rects),
        max(r[3] for r in rects),
    ]


def _overlaps(a: Rect, b: Rect, eps: float = 1e-6) -> bool:
    return a[0] < b[2] - eps and b[0] < a[2] - eps and a[1] < b[3] - eps and b[1] < a[3] - eps


def _span_overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    inter = min(a1, b1) - max(a0, b0)
    small = min(a1 - a0, b1 - b0)
    return inter / small if small > 0 else 0.0


def _owner(gid: str) -> str | None:
    """`axes_3.xticks` → `axes_3`；图级元素（`fig.texts_0`）→ None。"""
    head, _, rest = gid.partition(".")
    return head if rest and head.startswith("axes_") else None


def _editable(e: dict, prop: str):
    for f in e.get("editable") or []:
        if f.get("prop") == prop:
            return f.get("value")
    return None


@dataclass
class MainAxes:
    gid: str
    plot: Rect  # 绘图区（mm）
    ink: Rect  # 自己的文字外沿：绘图区 + 刻度 / 轴标题 / 标题 / 轴里的文字 / 图例（mm）
    equal: bool  # 等比例轴：matplotlib 会在 position 框里再收缩，只参与排位、不计对齐
    twins: list[str] = field(default_factory=list)
    projected: bool = False
    row_peers: tuple[str, ...] = ()  # 跨行等比例轴的投影会缩到两排之间，保留同网格的邻轴
    col_peers: tuple[str, ...] = ()  # 跨列图与上下相邻的轴


@dataclass
class Colorbar:
    gid: str  # 色条**轴**的 gid（几何写它的 position）
    rect: Rect
    ink: Rect
    hosts: list[str]  # 主轴 gid
    vertical: bool


@dataclass
class SharedText:
    gid: str
    rect: Rect
    anchor: tuple[float, float]  # pos_frac 锚点（比例，y 向下）
    covers: list[str]
    side: str  # left / right / top / bottom


@dataclass
class Label:
    gid: str
    rect: Rect
    anchor: tuple[float, float]
    letter: int  # 0 = a
    group: str  # 这个标签管的那组轴里最先的那个主轴 gid


@dataclass
class Analysis:
    size: tuple[float, float]
    mains: list[MainAxes]
    colorbars: list[Colorbar]
    shared: list[SharedText]
    labels: list[Label]
    #: 认不出归属的图级元素：原地不动（按图幅比例跟着走），排完与谁重叠就整份作废
    obstacles: list[tuple[str, list[float]]]
    label_mode: str  # move（可独立挪动）/ attached（标题随轴走）/ canvas（在画布上加）
    #: 各主轴属于哪组（组 = 一个子图标签管的那几个轴；没有标签时每个轴自成一组）
    group_of: dict[str, str] = field(default_factory=dict)
    #: 一张图里有锁定的主轴（子轴的落位归父级 locator 管）：不排
    locked: bool = False
    #: inset（插图轴）：(gid, 外框 mm, 宿主主轴 gid)。没被拖过的由 locator 跟着宿主走；拖过的（有 position 覆盖、
    #: locator 已脱开）由 `plan_figure` 按宿主的同一仿射写新 position。验收也量它们
    insets: list[tuple[str, Rect, str]] = field(default_factory=list)
    edge_legends: dict[str, str] = field(default_factory=dict)
    attached: list[Label] = field(default_factory=list)
    legacy: bool = False

    @property
    def numbering(self) -> list[Label]:
        """整页连续编号时，轴标题里的字母也占号。只有 labels 里的序号单独落位。"""
        if self.label_mode == "attached":
            return self.attached
        return self.labels if self.label_mode == "move" else []


def _main_axes(
    elements: list[dict], size, roles=AXES_ROLES
) -> tuple[list[dict], dict[str, str], bool, set[str]]:
    """主轴：去色条轴、去 inset（`inset_of` 或外框完全落在另一个轴里）、twin 去重（与宿主外框相同、互为随行）。

    返回 `(主轴元素, twin / 子轴 gid → 主轴 gid, 有没有认不出归属的锁定轴, 锁定子轴的 gid)`。"""
    axes = [
        e
        for e in elements
        if e.get("role") in roles and not e.get("is_colorbar") and _rect(e.get("bbox"), size)
    ]

    def inside(a: dict, b: dict) -> bool:
        ra, rb = _rect(a["bbox"], size), _rect(b["bbox"], size)
        return (
            a is not b
            and ra[0] >= rb[0] - 1e-6
            and ra[1] >= rb[1] - 1e-6
            and ra[2] <= rb[2] + 1e-6
            and ra[3] <= rb[3] + 1e-6
            and (ra[2] - ra[0]) * (ra[3] - ra[1]) < (rb[2] - rb[0]) * (rb[3] - rb[1]) - 1e-6
        )

    cands = [
        a
        for a in axes
        if not a.get("inset_of")
        and a.get("resizable") is not False
        and not any(inside(a, b) for b in axes)
    ]
    mains: list[dict] = []
    twin_of: dict[str, str] = {}
    for a in cands:
        ra = _rect(a["bbox"], size)
        host = next(
            (
                m
                for m in mains
                if max(abs(p - q) for p, q in zip(_rect(m["bbox"], size), ra)) < 0.05
            ),
            None,
        )
        if host is not None:
            twin_of[a["gid"]] = host["gid"]
            continue
        mains.append(a)
    # 落位不归 Tavotto 管的轴（`secondary_xaxis` 这类子轴，由父轴的 locator 摆）：跟着贴着它的那个主轴走，
    # 文字计进那个主轴的外沿。认不出贴着谁 = 这张图不排
    locked = False
    children: set[str] = set()
    for a in axes:
        if a.get("resizable") is not False or a.get("inset_of") or a in mains:
            continue
        host = _adjacent_host(_rect(a["bbox"], size), mains, size)
        if host is None:
            locked = True
        else:
            twin_of[a["gid"]] = host
            children.add(a["gid"])
    return mains, twin_of, locked, children


def _adjacent_host(r: Rect, mains: list[dict], size) -> str | None:
    """贴着哪个主轴：与它一维的跨度基本重合、另一维紧挨着或落在里面（1 mm 内）的那一个。"""
    for m in mains:
        mr = _rect(m["bbox"], size)
        same_x = abs(r[0] - mr[0]) < 1.0 and abs(r[2] - mr[2]) < 1.0
        same_y = abs(r[1] - mr[1]) < 1.0 and abs(r[3] - mr[3]) < 1.0
        near_y = r[3] >= mr[1] - 1.0 and r[1] <= mr[3] + 1.0
        near_x = r[2] >= mr[0] - 1.0 and r[0] <= mr[2] + 1.0
        if (same_x and near_y) or (same_y and near_x):
            return m["gid"]
    return None


def equal_aspect(e: dict) -> bool:
    """3D 投影按实际绘图区的宽高比整体排位，不更改视角、投影或坐标范围。"""
    return e.get("role") == "axes3d" or _editable(e, "aspect") not in (None, "auto")


def _letter(text):
    return LABEL_RE.match(text) or _BOLD_LETTER.match(text)


def renumber(value: str, index: int) -> str:
    """只替换识别出的单个字符，保留标题正文、数学命令、括号、大小写和所有空白。"""
    text = value.strip()
    match = _letter(text) or _BRACKET_LETTER.match(text) or _TITLE_LETTER.match(text)
    if not match:
        return value
    pos = len(value) - len(value.lstrip()) + match.start(1)
    first = "A" if match.group(1).isupper() else "a"
    return value[:pos] + chr(ord(first) + index) + value[pos + 1 :]


def _nondata_text(e):
    # ax.text 写在数据点旁的文字也可以拖动。不能把显著性字母当成子图序号。
    return e.get("drag_prop") == "pos_frac" and "offset_pt" not in e and not e.get("is_callout")


def _label_candidates(elements: list[dict], size) -> list[tuple[dict, int, Rect]]:
    out = []
    for e in elements:
        if e.get("role") != "text" or not _nondata_text(e):
            continue
        text = str(_editable(e, "text") or "").strip()
        m = _letter(text)
        r = _rect(e.get("bbox"), size)
        anchor = e.get("anchor")
        if not m or r is None or not (isinstance(anchor, list) and len(anchor) == 2):
            continue
        out.append((e, ord(m.group(1).lower()) - 97, r))
    return out


def _series(letters: list[int]) -> bool:
    """整页其他图可能已占去前几个字母。从中途开始的只认到 t，排除 x、y 等变量。"""
    if len(letters) < 2:
        return False
    first = min(letters)
    return (first == 0 or max(letters) < MAX_LETTERS) and sorted(letters) == list(
        range(first, first + len(letters))
    )


def _title_at(e, size, plot: Rect) -> tuple[Rect, tuple[float, float]] | None:
    """文字贴在这个绘图区上方 = `(外框, 锚点)`；缺几何、压进绘图区或离得太远 = None。"""
    r = _rect(e.get("bbox"), size)
    anchor = e.get("anchor")
    if not r or not isinstance(anchor, list) or len(anchor) != 2 or not _finite(*anchor):
        return None
    x, y, right, bottom = plot
    if right <= x or bottom <= y or r[2] <= r[0] or r[3] <= r[1]:
        return None
    if r[3] > y + 0.5 or y - r[3] > max(5.0, (bottom - y) * 0.3):
        return None
    return r, (float(anchor[0]), float(anchor[1]))


def _attached_labels(elements, size, plots) -> list[Label]:
    """认完整的一组随轴标题序号。文字外沿随主轴测量，位置由脚本原来的变换控制。

    先认左上角的（左标题、`ax.text`）；那里一个带字母的都没有，才认居中 / 靠右的子图标题。"""
    if len(plots) < 2:
        return []
    out = {}
    styles = set()
    for e in elements:
        gid = e["gid"]
        owner = _owner(gid)
        if owner not in plots or not _nondata_text(e):
            continue
        native = e.get("role") == "title" and gid.endswith(".title_left")
        if not native and e.get("role") != "text":
            continue
        text = str(_editable(e, "text") or "").strip()
        # 半括号、半角括号后不留空格，只认子图标题。
        prefix = (_TITLE_LETTER if native else _TEXT_LETTER).match(text)
        # 裸大写 A / B 可能是实验组名。普通文本只有明确的「(a) 标题」格式才算。
        if not prefix and (not native or (len(text) == 1 and text.isupper())):
            continue
        match = prefix or _letter(text) or _BRACKET_LETTER.match(text)
        placed = _title_at(e, size, plots[owner])
        if not match or not placed:
            continue
        r, anchor = placed
        x, _, right, _ = plots[owner]
        if not -0.3 <= (r[0] - x) / (right - x) <= 0.15:
            continue
        if owner in out:
            return []
        styles.add((native, bool(prefix)))
        letter = ord(match.group(1).lower()) - 97
        out[owner] = Label(gid, r, anchor, letter, owner)
    if not out:
        return _set_title_labels(elements, size, plots)
    if (
        len(styles) != 1
        or len(out) != len(plots)
        or not _series([lab.letter for lab in out.values()])
    ):
        return []
    return list(out.values())


def _title_aligned(side: str, r: Rect, plot: Rect) -> bool:
    """子图标题是否还在它那种对齐方式该在的位置。"""
    x, _, right, _ = plot
    if side == "title":
        return abs(r[0] + r[2] - x - right) / 2 <= 0.15 * (right - x)
    if side == "title_left":
        return -0.3 <= (r[0] - x) / (right - x) <= 0.15
    return side == "title_right" and -0.15 <= (r[2] - right) / (right - x) <= 0.3


def single_title(manifest: dict) -> tuple[Label, str, bool] | None:
    """单主轴图的子图标题序号：`(序号, 哪种标题, 带不带正文)`。

    这里只说「像」：单张图上的 (a) 可能就是标题本身，认不认要看这次一起排的整批图（`quicklayout._batch_titles`）。
    图里有且只有一个带括号的序号标题，没有别的像序号的字母，才算。"""
    a = analyze(manifest)
    if len(a.mains) != 1:
        return None
    main = a.mains[0]
    elements = [e for e in manifest.get("elements") or [] if isinstance(e, dict) and e.get("gid")]
    if _label_candidates(elements, a.size):
        return None
    found = []
    for e in elements:
        role = e.get("role")
        if role not in ("title", "text") or not _nondata_text(e):
            continue
        text = str(_editable(e, "text") or "").strip()
        if role == "text":
            if _TEXT_LETTER.match(text):
                return None
            continue
        prefix = _TITLE_LETTER.match(text)
        match = prefix or _BRACKET_LETTER.match(text)
        if match:
            found.append((e, match, bool(prefix)))
        elif _letter(text) and not (len(text) == 1 and text.isupper()):
            return None
    if len(found) != 1:
        return None
    e, match, body = found[0]
    gid = e["gid"]
    placed = _title_at(e, a.size, main.plot)
    side = gid.removeprefix(main.gid + ".")
    if _owner(gid) != main.gid or not placed or not _title_aligned(side, placed[0], main.plot):
        return None
    r, anchor = placed
    return Label(gid, r, anchor, ord(match.group(1).lower()) - 97, main.gid), side, body


def _set_title_labels(elements, size, plots) -> list[Label]:
    """`ax.set_title` 居中（默认）或靠右的成套序号：带正文的（`_TITLE_LETTER`）或只写序号的（`_BRACKET_LETTER`）。

    比左标题收得紧，拿不准就不认：没有括号的字母不算；每个主轴恰好一个、全图同一种对齐、同样带或不带正文；
    同一张图的左标题里还有像序号的字母时，说不清哪套才是序号。"""
    out: dict[str, Label] = {}
    styles = set()
    for e in elements:
        gid = e["gid"]
        owner = _owner(gid)
        if owner not in plots or e.get("role") != "title" or not _nondata_text(e):
            continue
        text = str(_editable(e, "text") or "").strip()
        side = gid.removeprefix(owner + ".")
        if side == "title_left":
            if _TITLE_LETTER.match(text) or _BRACKET_LETTER.match(text):
                return []
            continue
        prefix = _TITLE_LETTER.match(text)
        match = prefix or _BRACKET_LETTER.match(text)
        if not match:
            continue
        placed = _title_at(e, size, plots[owner])
        if not placed or owner in out:
            return []
        r, anchor = placed
        if not _title_aligned(side, r, plots[owner]):
            return []
        styles.add((side, bool(prefix)))
        out[owner] = Label(gid, r, anchor, ord(match.group(1).lower()) - 97, owner)
    if (
        len(styles) != 1
        or len(out) != len(plots)
        or not _series([lab.letter for lab in out.values()])
    ):
        return []
    return list(out.values())


def _assign_labels(cands: list[tuple[dict, int, Rect]], plots: dict[str, Rect]) -> list[Label]:
    """认得出的脚本标签：字母连续、至少两个，每个都在某个主轴的左上方、各管各的轴。任何一条不满足 = 空（认不出）。

    不要求从 a 起：几张图排成一页时序号按整页连续编（`quicklayout._number_page`），再点一次要照样认得。不从 a 起的只认到
    `MAX_LETTERS`，后面的 u v w、x y z 多半是变量名。"""
    if not _series([c[1] for c in cands]):
        return []
    out: list[Label] = []
    for e, letter, r in cands:
        # 归属：标签中心在它左上方的主轴里，离轴左上角最近的那个
        cx, cy = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
        best = None
        for gid, p in plots.items():
            if cx <= (p[0] + p[2]) / 2 and cy <= (p[1] + p[3]) / 2:
                d = math.hypot(p[0] - cx, p[1] - cy)
                if best is None or d < best[0]:
                    best = (d, gid)
        if best is None:
            return []
        out.append(
            Label(
                gid=e["gid"],
                rect=r,
                anchor=(float(e["anchor"][0]), float(e["anchor"][1])),
                letter=letter,
                group=best[1],
            )
        )
    if len({lab.group for lab in out}) != len(out):
        return []  # 两个标签认到同一个轴
    return out


def legend_side(e: dict) -> str | None:
    """只认整图上明确靠边且没有自定锚点的图例，它的大小和到页边的距离才都按毫米保持。"""
    if e.get("role") != "legend" or not str(e.get("gid")).startswith("fig."):
        return None
    loc = _editable(e, "loc")
    if not isinstance(loc, str):
        return None
    if not any(
        f.get("prop") == "loc_anchor" and f.get("value") is None for f in e.get("editable") or []
    ):
        return None
    return {
        "center left": "left",
        "center right": "right",
        "upper center": "top",
        "lower center": "bottom",
    }.get(loc)


def edge_clearance(manifest: dict, gap: float) -> list[float] | None:
    """多图混排时，整图标题和贴边图例到绘图区之间还要放下刻度、轴标题和原有序号。

    文字位置由整张图的边缘决定。只用墨迹并集到轴线的距离反复回推，会每轮吃掉一点页边距，
    直到标题与刻度压在一起。这里只传四个最小距离，验收仍量真实墨迹。
    """
    if manifest.get(LEGACY) or not any(
        e.get("role") in ("legend", "text") and str(e.get("gid")).startswith("fig.")
        for e in manifest.get("elements") or []
    ):
        return None
    a = analyze(manifest)
    if not a.mains or not (a.edge_legends or a.shared):
        return None
    width, height = a.size
    plot = _union([m.plot for m in a.mains])
    ink = _union([m.ink for m in a.mains])
    deco = [max(0.0, (i - p) * sign) for p, i, sign in zip(plot, ink, (-1, -1, 1, 1), strict=True)]
    if a.labels:
        band = LABEL_PAD_MM + max(lab.rect[3] - lab.rect[1] for lab in a.labels)
        deco[1] = max(deco[1] + band, plot[1] - min(lab.rect[1] for lab in a.labels))
    reserve = [0.0] * 4

    def add(side, rect, space):
        i = ("left", "top", "right", "bottom").index(side)
        distance = (rect[2], rect[3], width - rect[0], height - rect[1])[i]
        reserve[i] = max(reserve[i], round(distance + space + deco[i], 4))

    for gid, rect in a.obstacles:
        if gid in a.edge_legends:
            add(a.edge_legends[gid], rect, gap)
    for shared in a.shared:
        if len(shared.covers) == len(a.mains):
            # follow 会让共享标题跟着轴移动并保留原有间距。当下已经留好的空白
            # 也要保留，否则内外两轮会轮流拉近标题和其他图。
            i = ("left", "top", "right", "bottom").index(shared.side)
            old = (plot[0], plot[1], width - plot[2], height - plot[3])[i]
            add(shared.side, shared.rect, SHARED_PAD_MM)
            reserve[i] = max(reserve[i], round(old, 4))
    return reserve if any(reserve) else None


def analyze(manifest: dict) -> Analysis:
    size_raw = manifest.get("size_mm")
    if not (isinstance(size_raw, list) and len(size_raw) == 2 and _finite(*size_raw)):
        raise ValueError("no size")
    size = (float(size_raw[0]), float(size_raw[1]))
    legacy = bool(manifest.get(LEGACY))
    roles = axes_roles(manifest)
    elements = [e for e in manifest.get("elements") or [] if isinstance(e, dict) and e.get("gid")]
    main_els, twin_of, locked, children = _main_axes(elements, size, roles)
    main_gids = {e["gid"] for e in main_els}
    main_of = {g: g for g in main_gids} | twin_of  # 轴 gid（含 twin）→ 主轴 gid
    cbar_axes = {e["gid"]: e for e in elements if e.get("role") == "axes" and e.get("is_colorbar")}
    inset_gids = {
        e["gid"]
        for e in elements
        if e.get("role") in roles and not e.get("is_colorbar") and e["gid"] not in main_of
    }

    # 可独立移动的标签须为连续、互异、至少两个的单字母，各能归到一个主轴。
    # 没有独立标签时才认随轴的左标题。这些也占整页编号，但不拆分、不单独移动。
    # 认不出（或图里根本没有）就照 §二 的约定在画布上加（维护者 2026-11-26 定）；认不出的那些「疑似标签」原地不动，
    # 图级的当障碍物（新加的画布标签与它们重叠 = 验收不过、整份作废），轴里的跟着它的轴走、计进那个轴的文字外沿
    cands = _label_candidates(elements, size)
    plots = {e["gid"]: _rect(e["bbox"], size) for e in main_els}
    labels = _assign_labels(cands, plots)
    # 轴里的 x、y 等变量不会单独构成编号，也不应挡住标题自带的完整编号。
    # 仍有别的疑似标签时不动标题，避免混淆两个系列。
    has_candidate = any(n < MAX_LETTERS or _owner(e["gid"]) not in plots for e, n, _ in cands)
    attached = [] if has_candidate else _attached_labels(elements, size, plots)
    label_mode = "move" if labels else "attached" if attached else "canvas"
    label_gids = {lab.gid for lab in labels}
    suspects = set() if labels else {c[0]["gid"] for c in cands}

    inks: dict[str, list[Rect]] = {
        g: [_rect(e["bbox"], size)] for g in main_gids for e in main_els if e["gid"] == g
    }
    cbar_inks: dict[str, list[Rect]] = {g: [_rect(e["bbox"], size)] for g, e in cbar_axes.items()}
    figure_level: list[dict] = []
    suspect_obstacles: list[tuple[str, Rect]] = []
    for e in elements:
        gid = e["gid"]
        role = e.get("role")
        r = _rect(e.get("bbox"), size)
        if r is None or gid in label_gids:
            continue
        own = _owner(gid)
        if own is None:
            if gid in suspects:
                suspect_obstacles.append((gid, r))
            elif role in ("text", "legend") and gid.startswith("fig"):
                figure_level.append(e)
            continue
        if role not in INK_ROLES:
            continue
        if own in cbar_inks:
            cbar_inks[own].append(r)
        elif own in main_of:
            inks[main_of[own]].append(r)
        # inset 里的文字落在宿主绘图区里，不计外沿

    mains = [
        MainAxes(
            gid=e["gid"],
            plot=_rect(e["bbox"], size),
            ink=_union(inks[e["gid"]]),
            equal=equal_aspect(e),
            projected=e.get("role") == "axes3d",
            # 子轴的落位归父轴的 locator，不写它的 position
            twins=sorted(t for t, h in twin_of.items() if h == e["gid"] and t not in children),
        )
        for e in main_els
    ]
    by_gid = {m.gid: m for m in mains}
    for m, el in zip(mains, main_els, strict=True):
        if legacy or not m.equal:
            continue
        # 轴仍在分配给它的方向上且与邻轴分离才认跨度；用户拖到别处时看实测位置。
        for i, key in enumerate(("col_peers", "row_peers")):
            j = 1 - i
            peers = [
                by_gid[g]
                for g in el.get(key) or ()
                if g in by_gid and (plots[g][j + 2] <= m.plot[j] or plots[g][j] >= m.plot[j + 2])
            ]
            if len(peers) > 1:
                span = _union([q.plot for q in peers])
                if _span_overlap(span[i], span[i + 2], m.plot[i], m.plot[i + 2]) >= COVER_RATIO:
                    if i == 0:
                        m.col_peers = tuple(q.gid for q in peers)
                    else:
                        m.row_peers = tuple(q.gid for q in peers)

    colorbars: list[Colorbar] = []
    obstacles: list[tuple[str, list[float]]] = list(suspect_obstacles)
    for e in elements:
        if e.get("role") != "colorbar":
            continue
        cax = e.get("geom_gid") or e["gid"].rsplit(".", 1)[0]
        if cax not in cbar_axes:
            continue
        raw_hosts = e.get("owner_gids") or ([e["host_gid"]] if e.get("host_gid") else [])
        hosts = sorted({main_of[h] for h in raw_hosts if h in main_of})
        rect = _rect(cbar_axes[cax]["bbox"], size)
        if not hosts or cbar_axes[cax].get("resizable") is False:
            obstacles.append((cax, _union(cbar_inks[cax])))
            continue
        colorbars.append(
            Colorbar(
                gid=cax,
                rect=rect,
                ink=_union(cbar_inks[cax]),
                hosts=hosts,
                vertical=(rect[3] - rect[1]) >= (rect[2] - rect[0]),
            )
        )
    insets: list[tuple[str, Rect, str]] = []
    for e in elements:
        if e["gid"] not in inset_gids or e.get("role") not in roles:
            continue
        r = _rect(e["bbox"], size)
        host = main_of.get(e.get("inset_of") or "")
        if host is None:
            host = next(
                (
                    m.gid
                    for m in mains
                    if r[0] >= m.plot[0] - 1e-6
                    and r[1] >= m.plot[1] - 1e-6
                    and r[2] <= m.plot[2] + 1e-6
                    and r[3] <= m.plot[3] + 1e-6
                ),
                None,
            )
        if host is not None:
            insets.append((e["gid"], r, host))

    group_of: dict[str, str] = {m.gid: m.gid for m in mains}
    if labels:
        heads = {lab.group: lab for lab in labels}
        for m in mains:
            if m.gid in heads:
                continue
            # 没有自己标签的轴：归到左上方最近的那个标签（实例里 (a) 管上面三个示意图）
            mx, my = (m.plot[0] + m.plot[2]) / 2, (m.plot[1] + m.plot[3]) / 2
            best = None
            for lab in labels:
                cx, cy = (lab.rect[0] + lab.rect[2]) / 2, (lab.rect[1] + lab.rect[3]) / 2
                if (
                    cx <= mx
                    and cy <= my
                    and _span_overlap(lab.rect[1], m.plot[3], m.plot[1], m.plot[3]) >= 0
                ):
                    head = by_gid[lab.group]
                    # 同一行（与标签管的那个轴纵向重叠）才归过去
                    if (
                        _span_overlap(head.plot[1], head.plot[3], m.plot[1], m.plot[3])
                        < COVER_RATIO
                    ):
                        continue
                    d = math.hypot(cx - m.plot[0], cy - m.plot[1])
                    if best is None or d < best[0]:
                        best = (d, lab.group)
            if best is not None:
                group_of[m.gid] = best[1]

    shared: list[SharedText] = []
    edge_legends = {}
    for e in figure_level:
        r = _rect(e["bbox"], size)
        if not legacy and e.get("role") == "legend":
            side = legend_side(e)
            if side and r[0] >= 0 and r[2] <= size[0] and r[1] >= 0 and r[3] <= size[1]:
                edge_legends[e["gid"]] = side
            obstacles.append((e["gid"], r))
            continue
        anchor = e.get("anchor")
        side, covers = _side_of(r, mains)
        whole = _whole_figure_side(e, r, mains, size)
        if whole and not _only_some(whole, r, covers if whole == side else [], mains, elements):
            side, covers = whole, sorted(m.gid for m in mains)
        if (
            (legacy and e.get("role") != "text")
            or e.get("drag_prop") != "pos_frac"
            or not (isinstance(anchor, list) and len(anchor) == 2)
            or side is None
        ):
            obstacles.append((e["gid"], r))
            continue
        shared.append(
            SharedText(
                gid=e["gid"],
                rect=r,
                anchor=(float(anchor[0]), float(anchor[1])),
                covers=covers,
                side=side,
            )
        )
    return Analysis(
        size=size,
        mains=mains,
        colorbars=colorbars,
        shared=shared,
        labels=labels,
        attached=attached,
        obstacles=obstacles,
        label_mode=label_mode,
        group_of=group_of,
        locked=locked,
        insets=insets,
        edge_legends=edge_legends,
        legacy=legacy,
    )


#: `fig.supxlabel` 这类整图标题固定在哪一侧
FIGURE_LABEL_SIDE = {"suptitle": "top", "supxlabel": "bottom", "supylabel": "left"}
#: 图级文字的中心离整图中线 / 全部子图并集中线不超过图幅的这个比例 = 它居中，管的是全部子图
CENTRED_FRAC = 0.01


def _whole_figure_side(e: dict, r: Rect, mains: list[MainAxes], size) -> str | None:
    """这段图级文字是不是全部子图共用的标题：是就回它在哪一侧。

    `fig.supxlabel` 这类 manifest 直接写明（`figure_label`）。手写的 `fig.text(0.5, …)`：整个落在全部子图的外侧、又居中，
    也算——只按「与哪几个轴重叠」猜的话，两列之间的短标题会只碰到其中一列，排完就跑到那一列底下去了。"""
    if len(mains) < 2:
        return None
    u = _union([m.plot for m in mains])
    eps = 0.05
    outside = {
        "top": r[3] <= u[1] + eps,
        "bottom": r[1] >= u[3] - eps,
        "left": r[2] <= u[0] + eps,
        "right": r[0] >= u[2] - eps,
    }
    kind = e.get("figure_label")
    if kind in FIGURE_LABEL_SIDE:
        side = FIGURE_LABEL_SIDE[kind]
        return side if outside[side] else None
    for side, out in outside.items():
        i = 0 if side in ("top", "bottom") else 1
        mid = (r[i] + r[i + 2]) / 2
        if out and min(abs(mid - size[i] / 2), abs(mid - (u[i] + u[i + 2]) / 2)) <= CENTRED_FRAC * size[i]:  # fmt: skip
            return side
    return None


def _only_some(side: str, r: Rect, covers: list[str], mains: list[MainAxes], elements) -> bool:
    """居中的轴标题其实只管 `covers` 那几个轴：同一边上别的轴自己画了同侧的轴标题，而它又整个落在 `covers` 的范围里。
    （中间两行共用一个 supylabel、最下面一行自己有纵轴标题。）总标题不适用。"""
    if side == "top" or not covers:
        return False
    i = 1 if side in ("left", "right") else 0
    u = _union([m.plot for m in mains if m.gid in covers])
    if min(r[i + 2], u[i + 2]) - max(r[i], u[i]) < 0.8 * (r[i + 2] - r[i]):
        return False  # 横跨在两列之间：不是哪一列的标题
    name = "ylabel" if i else "xlabel"
    titled = {_owner(e["gid"]) for e in elements if e.get("role") == "axis_label" and e["gid"].endswith("." + name)}  # fmt: skip
    return any(
        m.gid not in covers and m.gid in titled and _on_shared_edge(m, mains, side) for m in mains
    )


def _side_of(r: Rect, mains: list[MainAxes]) -> tuple[str | None, list[str]]:
    """图级文字在哪几个轴的哪一侧：在轴并集的左 / 右（与之纵向重叠的那几个轴）或上 / 下（横向重叠的）。认不出 = None。"""
    if not mains:
        return None, []
    eps = 0.05
    for side in ("left", "right", "top", "bottom"):
        # 覆盖 = 沿长边与这个轴的绘图区重叠至少 COVER_MIN_MM（跨两个轴的共享标题常各只压住每个轴的一小半）
        lo, hi = (1, 3) if side in ("left", "right") else (0, 2)
        covers = [
            m for m in mains if min(r[hi], m.plot[hi]) - max(r[lo], m.plot[lo]) >= COVER_MIN_MM
        ]
        if not covers:
            continue
        # 按绘图区判在哪一侧（脚本原样里共享轴标题常已压着刻度文字，按文字外沿判会认不出）
        u = _union([m.plot for m in covers])
        ok = {
            "left": r[2] <= u[0] + eps,
            "right": r[0] >= u[2] - eps,
            "top": r[3] <= u[1] + eps,
            "bottom": r[1] >= u[3] - eps,
        }[side]
        if ok:
            return side, sorted(m.gid for m in covers)
    return None, []


# ---------------------------------------------------------------------------
# 给求解器
# ---------------------------------------------------------------------------
def _on_shared_edge(m: MainAxes, cov: list[MainAxes], side: str) -> bool:
    """共享轴标题只占它所在那一侧最外面那一行 / 列的外沿：总标题（top）只算进最上面一行，
    supylabel（left）只算进最左一列。覆盖范围里其它轴不为它让地方，否则 2×2 的下一行也会空出一条总标题的高度。"""
    if side in ("top", "bottom"):
        edge = (
            min(cov, key=lambda q: q.plot[1])
            if side == "top"
            else max(cov, key=lambda q: q.plot[3])
        )
        return _span_overlap(m.plot[1], m.plot[3], edge.plot[1], edge.plot[3]) > 0
    edge = (
        min(cov, key=lambda q: q.plot[0]) if side == "left" else max(cov, key=lambda q: q.plot[2])
    )
    return _span_overlap(m.plot[0], m.plot[2], edge.plot[0], edge.plot[2]) > 0


def _bar_after(cb: Colorbar, union: Rect) -> bool:
    """同 follow：色条在宿主并集的右边（竖色条）或下边（横色条）。"""
    i = 0 if cb.vertical else 1
    return cb.rect[i] >= union[i + 2]


def _bar_lift(cb: Colorbar, cov: list[MainAxes], u: Rect, band: float) -> float:
    """顶上的横色条整体上移，给同一排自己的标题和子图标签留位置。预留与落位用同一个差值。"""
    if cb.vertical or _bar_after(cb, u) or not band:
        return 0.0
    top = min(q.ink[1] for q in cov)
    return max(0.0, cb.ink[3] + SHARED_PAD_MM + band - top)


def _reserve_bar(ink: Rect, m: MainAxes, cb: Colorbar, cov: list[MainAxes], band: float) -> None:
    """只给这一行（列）靠色条的宿主加并集之外的毫米数。跨格时不能只看全图最靠外的一个轴。"""
    i = 0 if cb.vertical else 1
    u = _union([q.plot for q in cov])
    after = _bar_after(cb, u)
    j = 1 - i
    p = m.plot
    # 共用色条的长边跟着并集伸缩，只有碰到两端的轴要给刻度文字的悬出部分让位。
    if p[j] == u[j]:
        ink[j] = min(ink[j], cb.ink[j])
    if p[j + 2] == u[j + 2]:
        ink[j + 2] = max(ink[j + 2], cb.ink[j + 2])
    for other in cov:
        r = other.plot
        if _span_overlap(p[j], p[j + 2], r[j], r[j + 2]) >= COVER_RATIO:
            between = r[i] >= p[i + 2] if after else r[i + 2] <= p[i]
            if between:
                return
    if after:
        ink[i + 2] = max(ink[i + 2], p[i + 2] + (cb.ink[i + 2] - u[i + 2]))
    else:
        ink[i] = min(ink[i], p[i] - (u[i] - cb.ink[i]) - _bar_lift(cb, cov, u, band))


def deco_ink(a: Analysis, m: MainAxes, label_band: float = 0.0) -> Rect:
    """排版时这个轴四周要让出的外沿：自己的文字 + 挂在它侧边的色条（含两端刻度）与共享轴标题。

    `label_band`：子图标签那一条带的高度（mm，含间距）。总标题（top）摞在标签上面，不与标签挤在同一条带里——
    居中的总标题横跨两列时会正好压到右边那列的标签。"""
    ink = list(m.ink)
    if m.projected:
        # 投影后的刻度与轴标题在缩放时也会移动。给下一轮的实测外沿留少量余量。
        ink = [v + (-0.15 if i < 2 else 0.15) for i, v in enumerate(ink)]
    by = {q.gid: q for q in a.mains}
    for cb in a.colorbars:
        if m.gid not in cb.hosts:
            continue
        if not a.legacy:
            _reserve_bar(ink, m, cb, [by[g] for g in cb.hosts], label_band)
        elif cb.vertical:
            ink[0], ink[2] = min(ink[0], cb.ink[0]), max(ink[2], cb.ink[2])
        else:
            ink[1], ink[3] = min(ink[1], cb.ink[1]), max(ink[3], cb.ink[3])
    x0, y0, x1, y1 = ink
    for s in a.shared:
        if m.gid not in s.covers or not _on_shared_edge(m, [by[g] for g in s.covers], s.side):
            continue
        # 按 `follow` 排完的位置计（离覆盖的那几个轴的文字外沿至少 SHARED_PAD_MM），不按脚本原样里压着刻度的位置
        u = _union([by[g].ink for g in s.covers])
        r = s.rect
        if s.side == "left":
            x0 = min(x0, m.ink[0] - max(SHARED_PAD_MM, u[0] - r[2]) - (r[2] - r[0]))
        elif s.side == "right":
            x1 = max(x1, m.ink[2] + max(SHARED_PAD_MM, r[0] - u[2]) + (r[2] - r[0]))
        elif s.side == "top":
            y0 = min(y0, m.ink[1] - max(SHARED_PAD_MM + label_band, u[1] - r[3]) - (r[3] - r[1]))
        else:
            y1 = max(y1, m.ink[3] + max(SHARED_PAD_MM, r[1] - u[3]) + (r[3] - r[1]))
    return [x0, y0, x1, y1]


def legend_only(manifest: dict, a: Analysis) -> set[str]:
    """专门腾出来放图例的主轴（关掉了坐标框，里面只有图例）：照样参与排位，但不是一个子图，不标序号。"""
    els = [e for e in manifest.get("elements") or [] if isinstance(e, dict) and e.get("gid")]
    out = set()
    for m in a.mains:
        kids = {str(e.get("role")) for e in els if _owner(e["gid"]) == m.gid}
        framed = any(e["gid"] == m.gid and e.get("spines") for e in els)
        if not framed and "legend" in kids and kids <= {"legend", "legend_text"}:
            out.add(m.gid)
    return out


def drop_labels_on(xy: list[list[float]], a: Analysis, skip: set[str]) -> list[list[float]]:
    """去掉落在 `skip` 这些主轴头上的画布标签（每个标签归离它最近的那个轴的文字外沿左上角）。"""
    if not skip:
        return xy
    return [
        p
        for p in xy
        if min(a.mains, key=lambda m: math.hypot(m.ink[0] - p[0], m.ink[1] - p[1])).gid not in skip
    ]


def _split_classes(rows, width: float) -> dict[str, int]:
    """每个主轴所在那一行的列组号（按**原图**几何认）：列数相同、各列分界也大致对得上的行归一组，排版时逐列对齐；
    分界明显错开的（上一行左宽右窄、下一行左窄右宽，`subplot_mosaic` 常见）各成一组，保持原来的宽窄。"""
    seen: list[tuple[list[float], int]] = []
    out: dict[str, int] = {}
    for row in rows:
        edges = [
            (max(m.plot[2] for m in p) + min(m.plot[0] for m in q)) / 2
            for p, q in zip(row, row[1:])
        ]
        tol = COL_CLASS_TOL * width
        cls = next(
            (
                c
                for e, c in seen
                if len(e) == len(edges) and all(abs(x - y) <= tol for x, y in zip(e, edges))
            ),
            None,
        )
        if cls is None:
            cls = len(seen)
            seen.append((edges, cls))
        out.update({m.gid: cls for col in row for m in col})
    return out


def column_classes(a: Analysis, source_boxes: dict[str, Rect] | None = None) -> dict[str, int]:
    """等比例轴排版后恰巧贴近邻行的列线，不能据此让本来独立的两排共用宽度。

    原值都是 matplotlib 方向的毫米框。只在完整、顺序与分组都能一一对应时参考。
    当前画布已经分开的列也不合并。只传给组件合并后的组号，不传原始坐标。
    """
    rows = layout_of(a.mains)
    current = _split_classes(rows, a.size[0])
    if (
        not source_boxes
        or "figure" not in source_boxes
        or len(rows) < 2
        or not any(m.equal for m in a.mains)
        or not all(m.gid in source_boxes for m in a.mains)
    ):
        return current
    _, _, width, height = source_boxes["figure"]
    initial = []
    for m in a.mains:
        left, bottom, w, h = source_boxes[m.gid]
        plot = [left, height - bottom - h, left + w, height - bottom]
        initial.append(replace(m, plot=plot))
    old_rows = layout_of(initial)

    def members(layout):
        return [[[m.gid for m in cell] for cell in row] for row in layout]

    if members(rows) != members(old_rows):
        return current
    original = _split_classes(old_rows, width)
    classes = {}
    return {
        gid: classes.setdefault((cls, original[gid]), len(classes)) for gid, cls in current.items()
    }


def opposing_columns(
    a: Analysis, sizes: dict[str, list[float]], levels: dict[str, int]
) -> dict[str, int] | None:
    """两列独立读数的重点恰好相反时，同向的行共用一条分隔线。

    共享坐标、图例、组合标签、复杂网格和原图指定的宽窄关系优先。
    等大看原稿，左右看当前几何。只用已有的列组号，组件不接收原始读数。
    """
    n = len(a.mains)
    if (
        n < 4
        or n % 2
        or len(levels) != n
        or a.locked
        or a.shared
        or a.colorbars
        or a.obstacles
        or a.insets
        or len(set(a.group_of.values())) != n
        or any(
            m.equal
            or m.twins
            or m.projected
            or m.row_peers
            or m.gid not in levels
            or m.gid not in sizes
            for m in a.mains
        )
    ):
        return None
    for lengths in zip(*(sizes[m.gid] for m in a.mains), strict=True):
        if min(lengths) <= 0 or max(lengths) > 1.02 * min(lengths):
            return None
    groups = {}
    for row in layout_of(a.mains):
        if len(row) != 2 or any(len(c) != 1 for c in row):
            return None
        left, right = (c[0].gid for c in row)
        first, second = levels[left], levels[right]
        if min(first, second) > 2 or max(first, second) < 4:
            return None
        groups[left] = groups[right] = int(second > first)
    return groups if len(set(groups.values())) == 2 else None


def has_spare_clearance(a: Analysis, clearance: dict[str, Rect], band: float) -> bool:
    """上一档刻度留下的保底间距比当前图实际用到的多出 0.2 mm。"""
    for m in a.mains:
        if not (saved := clearance.get(m.gid)):
            continue
        ink = deco_ink(a, m, band)
        for i, sign in enumerate((-1, -1, 1, 1)):
            if saved[i] > max(0.0, sign * (ink[i] - m.plot[i])) + 0.2:
                return True
    return False


def ink_shifted(
    a: Analysis, previous: dict[str, MainAxes], clearance: dict[str, Rect] | None = None
) -> bool:
    """刻度换档时记录外沿变化。连续放不下才给两档中更宽的那档留空间。"""
    changed = False
    total = [0.0, 0.0]
    for m in a.mains:
        old = previous[m.gid]
        for i, sign in enumerate((-1, -1, 1, 1)):
            before = sign * (old.ink[i] - old.plot[i])
            now = sign * (m.ink[i] - m.plot[i])
            total[i % 2] += abs(now - before)
            if abs(now - before) > 0.2:
                if clearance is None:
                    return True
                changed = True
                bounds = clearance.setdefault(m.gid, [0.0] * 4)
                bounds[i] = max(bounds[i], before, now)
    if clearance is not None:
        return changed

    # 单侧的变化很小时也要看整页。两行各多占 0.15 mm，复点时页高就会变
    # 0.3 mm。同一行的多个轴只算最高的，以免并列多图触发无用的重画。
    # 等比轴还会在四位小数的 position 框里再次居中。离阈值只差一个
    # 坐标步长时复核一次，以免上下两条边舍入后重新排版的实际位移超过 0.2 mm。
    equal = any(m.equal for m in a.mains)
    for dim, upper in enumerate(total):
        tolerance = 0.2 - min(EDGE_TOL_MM, a.size[dim] * 1e-4) if equal else 0.2
        if upper <= tolerance:
            continue
        delta = 0.0
        for group in _cluster(a.mains, dim, dim + 2):
            for i, sign in ((dim, -1), (dim + 2, 1)):
                old_edge = max(
                    sign * (previous[m.gid].ink[i] - previous[m.gid].plot[i]) for m in group
                )
                edge = max(sign * (m.ink[i] - m.plot[i]) for m in group)
                delta += edge - old_edge
                if abs(delta) > tolerance:
                    return True
    return False


def solver_input(
    a: Analysis,
    refs: dict[str, str],
    label_band: float = 0.0,
    classes: dict[str, int] | None = None,
    clearance: dict[str, Rect] | None = None,
) -> list[dict]:
    """主轴组（ADR 0199 §十二）：短号、外框、文字外沿（比例，x0,y0,x1,y1）、组号、是否等比例。不给文字。"""
    w, h = a.size
    groups = {g: i for i, g in enumerate(dict.fromkeys(a.group_of[m.gid] for m in a.mains))}
    out = []
    for m in a.mains:
        d = deco_ink(a, m, label_band)
        if clearance and m.gid in clearance:
            left, top, right, bottom = clearance[m.gid]
            d = [
                min(d[0], m.plot[0] - left),
                min(d[1], m.plot[1] - top),
                max(d[2], m.plot[2] + right),
                max(d[3], m.plot[3] + bottom),
            ]
        out.append(
            {
                "ref": refs[m.gid],
                "bbox": [
                    round(v, 6)
                    for v in (
                        m.plot[0] / w,
                        m.plot[1] / h,
                        (m.plot[2] - m.plot[0]) / w,
                        (m.plot[3] - m.plot[1]) / h,
                    )
                ],
                "ink": [
                    round(v, 6) for v in (m.ink[0] / w, m.ink[1] / h, m.ink[2] / w, m.ink[3] / h)
                ],
                "deco_ink": [round(v, 6) for v in (d[0] / w, d[1] / h, d[2] / w, d[3] / h)],
                "group": groups[a.group_of[m.gid]],
                "equal_aspect": m.equal,
                **({"row_peers": [refs[g] for g in m.row_peers]} if m.row_peers else {}),
                **({"col_class": classes[m.gid]} if classes is not None else {}),
            }
        )
    return out


# ---------------------------------------------------------------------------
# 跟着走的元素（开源侧按确定规则摆）
# ---------------------------------------------------------------------------
def _map_span(a0, a1, u0, u1, n0, n1):
    s = (n1 - n0) / (u1 - u0) if u1 > u0 else 1.0
    return n0 + (a0 - u0) * s, n0 + (a1 - u0) * s


def follow(
    a: Analysis, new_plot: dict[str, Rect], label_band: float = 0.0
) -> tuple[dict[str, Rect], list[tuple[str, Rect]]]:
    """主轴的新绘图区（mm，新图幅下）已定：算 twin / 色条轴的新外框，以及共享文字的新外框。

    * twin：与宿主同框。
    * 色条：长边方向跟着宿主并集按比例伸缩；保持自身粗细（mm）和间距，顶上的色条必要时让出标签带。
    * 共享轴标题：沿长边居中到它覆盖的那几个轴的并集；到这些轴自己文字外沿的 mm 距离不变
      （总标题至少让出 `label_band`，摞在子图标签上面，见 `deco_ink`）。
    返回 `({轴 gid: 新外框}, [(文字 gid, 新外框)])`。"""
    axes: dict[str, Rect] = {}
    by = {m.gid: m for m in a.mains}
    for m in a.mains:
        for t in m.twins:
            axes[t] = list(new_plot[m.gid])
    for cb in a.colorbars:
        hosts = [by[h] for h in cb.hosts]
        old_u = _union([m.plot for m in hosts])
        new_u = _union([new_plot[h] for h in cb.hosts])
        r = cb.rect
        if cb.vertical:
            y0, y1 = _map_span(r[1], r[3], old_u[1], old_u[3], new_u[1], new_u[3])
            if _bar_after(cb, old_u):
                x0 = new_u[2] + (r[0] - old_u[2])
            else:
                x0 = new_u[0] - (old_u[0] - r[0])
            axes[cb.gid] = [x0, y0, x0 + (r[2] - r[0]), y1]
        else:
            x0, x1 = _map_span(r[0], r[2], old_u[0], old_u[2], new_u[0], new_u[2])
            if _bar_after(cb, old_u):
                y0 = new_u[3] + (r[1] - old_u[3])
            else:
                lift = 0.0 if a.legacy else _bar_lift(cb, hosts, old_u, label_band)
                y0 = new_u[1] - (old_u[1] - r[1]) - lift
            axes[cb.gid] = [x0, y0, x1, y0 + (r[3] - r[1])]
    texts: list[tuple[str, Rect]] = []
    for s in a.shared:
        cov = [by[g] for g in s.covers]
        old_ink = _union([m.ink for m in cov])
        # 新的「自己的文字外沿」= 新绘图区按旧的 mm 装饰外扩（下一轮渲染再量真值）
        new_ink = _union(
            [
                [
                    new_plot[m.gid][0] - (m.plot[0] - m.ink[0]),
                    new_plot[m.gid][1] - (m.plot[1] - m.ink[1]),
                    new_plot[m.gid][2] + (m.ink[2] - m.plot[2]),
                    new_plot[m.gid][3] + (m.ink[3] - m.plot[3]),
                ]
                for m in cov
            ]
        )
        new_u = _union([new_plot[g] for g in s.covers])
        r = s.rect
        tw, th = r[2] - r[0], r[3] - r[1]
        if s.side in ("left", "right"):
            cy = (new_u[1] + new_u[3]) / 2
            if s.side == "left":
                x1 = new_ink[0] - max(SHARED_PAD_MM, old_ink[0] - r[2])
                nr = [x1 - tw, cy - th / 2, x1, cy + th / 2]
            else:
                x0 = new_ink[2] + max(SHARED_PAD_MM, r[0] - old_ink[2])
                nr = [x0, cy - th / 2, x0 + tw, cy + th / 2]
        else:
            cx = (new_u[0] + new_u[2]) / 2
            if s.side == "top":
                y1 = new_ink[1] - max(SHARED_PAD_MM + label_band, old_ink[1] - r[3])
                nr = [cx - tw / 2, y1 - th, cx + tw / 2, y1]
            else:
                y0 = new_ink[3] + max(SHARED_PAD_MM, r[1] - old_ink[3])
                nr = [cx - tw / 2, y0, cx + tw / 2, y0 + th]
        texts.append((s.gid, nr))
    return axes, texts


def map_inset(r: Rect, old_host: Rect, new_host: Rect) -> Rect:
    """拖过的 inset 跟着宿主绘图区按同一仿射走（相对宿主的比例位置与比例大小不变）。"""
    sx = (new_host[2] - new_host[0]) / (old_host[2] - old_host[0])
    sy = (new_host[3] - new_host[1]) / (old_host[3] - old_host[1])
    return [
        new_host[0] + (r[0] - old_host[0]) * sx,
        new_host[1] + (r[1] - old_host[1]) * sy,
        new_host[0] + (r[2] - old_host[0]) * sx,
        new_host[1] + (r[3] - old_host[1]) * sy,
    ]


def anchor_for(
    old_rect: Rect, old_anchor: tuple[float, float], old_size, new_rect: Rect, new_size
) -> list[float]:
    """`pos_frac` 定的是**锚点**（比例，y 向下），不是外框角：锚点到外框左上角的 mm 偏移在字号不变时不变。"""
    ax_mm = old_anchor[0] * old_size[0] - old_rect[0]
    ay_mm = old_anchor[1] * old_size[1] - old_rect[1]
    return [
        round((new_rect[0] + ax_mm) / new_size[0], 5),
        round((new_rect[1] + ay_mm) / new_size[1], 5),
    ]


def position_value(r: Rect, size) -> list[float]:
    """mm 外框（y 向下）→ matplotlib `position` `[左, 下, 宽, 高]`（比例，y 向上），4 位小数（与手动拖轴同）。"""
    w, h = size
    return [
        round(r[0] / w, 4),
        round(1.0 - r[3] / h, 4),
        round((r[2] - r[0]) / w, 4),
        round((r[3] - r[1]) / h, 4),
    ]


# ---------------------------------------------------------------------------
# 验收（从最终几何量）
# ---------------------------------------------------------------------------
def _cluster(items: list[MainAxes], lo: int, hi: int) -> list[list[MainAxes]]:
    """按 [lo, hi] 区间重叠（超过较短一方的一半）**传递地**归堆，堆按位置排。"""
    groups: list[list[MainAxes]] = []
    for m in sorted(items, key=lambda q: (q.plot[lo] + q.plot[hi]) / 2):
        hit = [
            g
            for g in groups
            if any(
                _span_overlap(m.plot[lo], m.plot[hi], o.plot[lo], o.plot[hi]) >= COVER_RATIO
                or (lo == 0 and (m.gid in o.col_peers or o.gid in m.col_peers))
                or (lo == 1 and (m.gid in o.row_peers or o.gid in m.row_peers))
                for o in g
            )
        ]
        merged = [m]
        for g in hit:
            merged += g
            groups.remove(g)
        groups.append(merged)
    groups.sort(key=lambda g: min(o.plot[lo] for o in g))
    return groups


def layout_of(mains: list[MainAxes]) -> list[list[list[MainAxes]]]:
    """按最终绘图区认版式：行（纵向重叠）→ 列（行内横向重叠）→ 列里自上而下叠着的轴。"""
    return [
        [sorted(c, key=lambda q: q.plot[1]) for c in _cluster(r, 0, 2)]
        for r in _cluster(mains, 1, 3)
    ]


def projection_widths(
    a: Analysis,
    pairs,
    tried: dict[str, int],
    *,
    readable: dict[str, float] | None = None,
    fitted: dict[str, float] | None = None,
) -> dict[str, float]:
    """同一条投影轴上，相邻数字拥挤时尝试略窄的绘图区，让自动定位器有机会用更稀的刻度。
    不改相机、定位器与数据范围。至少留 15 mm，至多三档，真正通过与否仍以重画为准。
    """
    out = {}
    for m in a.mains:
        if not m.projected or tried.get(m.gid, 0) >= 3:
            continue
        now = m.plot[2] - m.plot[0]
        width = round(now * 0.82, 4)
        # 复核时多出的零点几毫米可能让定位器换档。上一轮已有清楚的宽度，
        # 先回到那个宽度再让出舍入量，避免第二次点击把整列缩小近两成。
        previous = (readable or {}).get(m.gid)
        if previous and width < previous < now:
            width = round(previous - 0.05, 4)
        # 画布未变，单幅图上一次的投影可能已经避开了换档点。复用一次实测宽度，
        # 若仍有冲突，剩余轮数照常缩小。过小的手动图框不作为候选。
        existing = (fitted or {}).get(m.gid)
        if existing and not tried.get(m.gid) and now * 0.82**3 <= existing < now:
            width = round(existing, 4)
        if width < 15:
            continue
        if any(
            left.startswith(prefix) and right.startswith(prefix)
            for prefix in (f"{m.gid}.{dim}ticklabels_" for dim in "xyz")
            for left, right in pairs
        ):
            out[m.gid] = width
    return out


def tick_distances(p: Rect, q: Rect, i: int) -> tuple[float, float]:
    """相邻文字的实际中心距，以及两端再留出 0.3 mm 读数间隙所需的中心距。"""
    dist = abs(p[i] + p[i + 2] - q[i] - q[i + 2]) / 2
    need = (p[i + 2] - p[i] + q[i + 2] - q[i]) / 2 + 0.3
    return dist, need


def tick_minimums(
    a: Analysis, manifest: dict, pairs, *, vertical: bool = False
) -> dict[str, float]:
    """用相撞刻度的实际中心距估算所需宽度或高度。建议值只用于下一轮，仍要重画验收。"""
    i = int(vertical)
    key = ".yticklabels_" if vertical else ".xticklabels_"
    bounds = {e.get("gid"): _rect(e.get("bbox"), a.size) for e in manifest.get("elements") or []}
    lengths = {
        m.gid: m.plot[i + 2] - m.plot[i]
        for m in a.mains
        if not m.projected and not (vertical and m.equal)
    }
    # twin 和色条没有独立排位。前者随主轴缩放，后者的长边跟着所有宿主的并集。
    owners = {g: (m.gid,) for m in a.mains for g in [m.gid, *m.twins]}
    owners.update({b.gid: tuple(b.hosts) for b in a.colorbars if b.vertical == vertical})
    out = {}
    for left, right in pairs:
        g, sep, _ = left.partition(key)
        if not sep or g not in owners or not right.startswith(g + sep):
            continue
        p, q = bounds.get(left), bounds.get(right)
        if p and q:
            dist, need = tick_distances(p, q, i)
            if 0 < dist < need:
                for gid in owners[g]:
                    if gid in lengths:
                        length = round(lengths[gid] * need / dist, 4)
                        out[gid] = max(out.get(gid, 0.0), length)
    return out


def crowded_subrow(a: Analysis, gap: float) -> bool:
    """列内还有并排子图时，扣掉文字与必要间距，每幅平均不到 10 mm 就优先试宽版。"""
    by_gid = {m.gid: m for m in a.mains}
    for group in find_subrows(a.mains):
        row = [by_gid[g] for g in group]
        space = row[-1].plot[2] - row[0].plot[0]
        for left, right in zip(row, row[1:]):
            space -= left.ink[2] - left.plot[2] + gap + right.plot[0] - right.ink[0]
        if space < 10 * len(row):
            return True
    return False


def find_subrows(mains: list[MainAxes]) -> list[list[str]]:
    """跨格图 ABB / ACD 中，宽轴 B 会把 C、D 连成一列。记下列内原本左右并排的轴，顺序以原图为准。"""
    out = []
    for row in layout_of(mains):
        for col in row:
            if len(col) < 3:
                continue
            for band in _cluster(col, 1, 3):
                if len(band) < 2:
                    continue
                band.sort(key=lambda m: m.plot[0])
                if all(p.plot[2] <= q.plot[0] for p, q in zip(band, band[1:])):
                    out.append([m.gid for m in band])
    return out


def check(
    a: Analysis,
    *,
    gap: float,
    padding: float,
    canvas_labels: list[Rect] | None = None,
    uniform_labels: bool = True,
    classes: dict[str, int] | None = None,
    opposed: bool = False,
    label_grid: bool = False,
    subrows: list[list[str]] | None = None,
    tiers: list[list[MainAxes]] | None = None,
) -> list[dict]:
    """ADR 0199 §十二 的验收（轴这一级），版式从**最终几何**认（`layout_of`），不信求解器的网格：

    * 同一行各列最上面那个轴的上边、最下面那个轴的下边；各行打头那一列的轴左边；列数相同的行逐列左边：
      偏差 ≤ 0.1 pt（等比例轴不计）；
    * 同一行相邻两列（纵向有重叠的轴之间）、列内上下相邻两轴、上下相邻两行之间的文字外沿：≥ 图内间距 − 0.1 mm；
    * 一切文字外沿（含色条、共享轴标题、标签）到图框：≥ 留白 − 0.05 mm（图框 = 页边，图内排版时图铺满页宽）；
    * 主轴文字外沿、色条、共享文字、标签、障碍物两两不重叠；
    * 挪过的子图标签：底边到各自那组轴文字外沿顶的距离一致，管打头那一列各轴的标签左边对齐
      （`uniform_labels=False`：求解器为绕开障碍物让个别标签偏移不同时，只放宽这一条）。

    `classes`（`column_classes`，求解器回执认了才传）：逐列左边只在同一列组的行之间比。
    `label_grid`（求解器回执认了才传）：标签改按「同一行同高、同一列左对齐」验，不再要求离各自文字外沿一样远。"""
    bad: list[dict] = []
    w, h = a.size

    def spread(vals: list[float], metric: str) -> None:
        if len(vals) >= 2 and max(vals) - min(vals) > ALIGN_TOL_MM:
            bad.append({"metric": metric, "delta_mm": round(max(vals) - min(vals), 4)})

    def need(d: float, p: MainAxes, q: MainAxes) -> None:
        if d < gap - GAP_TOL_MM:
            bad.append({"metric": "gap", "refs": [p.gid, q.gid], "delta_mm": round(d - gap, 4)})

    # 列内小行先逐个实测，左右顺序按原图，外层再按这一小行的并集验收。
    # 后文的重叠、留白、插图仍看每一个真实的轴，不用代表框代替。
    if subrows and find_subrows(a.mains) != subrows:
        bad.append({"metric": "subrows"})
    by_gid = {m.gid: m for m in a.mains}
    for group in subrows or ():
        children = [by_gid.pop(g) for g in group]
        spread([m.plot[1] for m in children if not m.equal], "align_top")
        spread([m.plot[3] for m in children if not m.equal], "align_bottom")
        for p, q in zip(children, children[1:]):
            need(q.ink[0] - p.ink[2], p, q)
        by_gid[group[0]] = MainAxes(
            group[0],
            _union([m.plot for m in children]),
            _union([m.ink for m in children]),
            all(m.equal for m in children),
        )
    if tiers:
        # layoutflow 已按实测外沿还原分层，不能按投影重叠率误合并两排。
        rows = [[[m] for m in row] for row in tiers]
    else:
        rows = layout_of(list(by_gid.values()))
    for i, r in enumerate(rows):
        if not tiers or i == 0:
            spread([c[0].plot[1] for c in r if not c[0].equal], "align_top")
        if not tiers or i == 1:
            spread([c[-1].plot[3] for c in r if not c[-1].equal], "align_bottom")
    spread([m.plot[0] for r in rows for m in r[0] if not m.equal], "align_left")
    if opposed and classes:
        # 只允许中间的分隔线移动。按最终绘图区验收，不接受参照图反而更宽。
        spread([r[-1][0].plot[2] for r in rows], "align_right")
        for r in rows:
            if len(r) != 2 or any(len(c) != 1 for c in r):
                bad.append({"metric": "row_focus"})
                break
            side = classes[r[0][0].gid]
            widths = [m.plot[2] - m.plot[0] for (m,) in r]
            if side != classes[r[1][0].gid] or widths[side] + ALIGN_TOL_MM < widths[1 - side]:
                bad.append({"metric": "row_focus"})
        else:
            # 只核对同排的图距还不够。左上和右下若同时加宽过头，
            # 两列之间就再也画不出一条竖直分隔线，原来的左右关系也丢了。
            end = max(r[0][0].plot[2] for r in rows)
            start = min(r[1][0].plot[0] for r in rows)
            if end > start + ALIGN_TOL_MM:
                bad.append({"metric": "row_focus", "delta_mm": round(end - start, 4)})
    by_k: dict[tuple[int, int], list[list[list[MainAxes]]]] = {}
    for r in rows:
        by_k.setdefault((len(r), (classes or {}).get(r[0][0].gid, 0)), []).append(r)
    for (k, _cls), rs in by_k.items():
        if k >= 2 and len(rs) >= 2:
            for i in range(1, k):
                spread([m.plot[0] for r in rs for m in r[i] if not m.equal], "align_left")

    for r in rows:
        for left, right in zip(r, r[1:]):
            for p in left:
                for q in right:
                    if _span_overlap(p.ink[1], p.ink[3], q.ink[1], q.ink[3]) > 0:
                        need(q.ink[0] - p.ink[2], p, q)
        for col in r:
            for p, q in zip(col, col[1:]):
                need(q.ink[1] - p.ink[3], p, q)
    for upper, lower in zip(rows, rows[1:]):
        for p in (m for c in upper for m in c):
            for q in (m for c in lower for m in c):
                if tiers:
                    # 相邻两栏的内分隔可以错开，需同时检查斜对面的上下两图。
                    need(max(q.ink[1] - p.ink[3], q.ink[0] - p.ink[2], p.ink[0] - q.ink[2]), p, q)
                elif _span_overlap(p.ink[0], p.ink[2], q.ink[0], q.ink[2]) > 0:
                    need(q.ink[1] - p.ink[3], p, q)
    things: list[tuple[str, Rect]] = [(m.gid, m.ink) for m in a.mains]
    things += [(c.gid, c.ink) for c in a.colorbars]
    things += [(s.gid, s.rect) for s in a.shared]
    things += [(lab.gid, lab.rect) for lab in a.labels]
    things += [(f"canvas_label_{i}", r) for i, r in enumerate(canvas_labels or [])]
    # inset：不越出图框、不压别的轴的文字外沿（落在自己宿主的绘图区里本来就是它的位置）
    for g, r, host in a.insets:
        if (
            r[0] < -EDGE_TOL_MM
            or r[1] < -EDGE_TOL_MM
            or r[2] > w + EDGE_TOL_MM
            or r[3] > h + EDGE_TOL_MM
        ):
            bad.append({"metric": "inset_edge", "ref": g})
        for m in a.mains:
            if m.gid != host and _overlaps(r, m.ink):
                bad.append({"metric": "inset_overlap", "refs": [g, m.gid]})
    obstacles = [(g, r) for g, r in a.obstacles]
    # 留白只量我们摆的东西；障碍物是脚本原样、原地不动的元素，贴边不归这里管（重叠照样判）
    for g, r in things:
        edge = min(r[0], r[1], w - r[2], h - r[3])
        if edge < padding - EDGE_TOL_MM:
            bad.append({"metric": "edge", "ref": g, "mm": round(edge, 3)})
    allr = things + obstacles
    for i, (ga, ra) in enumerate(allr):
        for gb, rb in allr[i + 1 :]:
            if _overlaps(ra, rb):
                metric = "obstacle" if (ga, ra) in obstacles or (gb, rb) in obstacles else "overlap"
                bad.append({"metric": metric, "refs": [ga, gb]})
    if a.labels and uniform_labels and label_grid:
        rects = {lab.group: lab.rect for lab in a.labels}
        lines = []
        for row in rows:
            tops = []
            for col in row:
                m = col[0]
                label = rects.get(m.gid)
                if label is None:
                    continue
                # 跨行等比例图可以居中。它的序号要么贴着本图，要么仍与第一排共线。
                if m.row_peers and abs(m.ink[1] - label[3] - LABEL_PAD_MM) <= LABEL_TOL_MM:
                    continue
                tops.append(label[1])
            lines.append(tops)
        lines += [[rects[g][1] for g in group if g in rects] for group in subrows or ()]
        lines += [
            [rects[m.gid][0] for r in rs for m in r[i] if m.gid in rects]
            for (k, _cls), rs in by_k.items()
            for i in range(k)
        ]
        lines.append([rects[m.gid][0] for r in rows for m in r[0] if m.gid in rects])
        if any(len(v) >= 2 and max(v) - min(v) > LABEL_TOL_MM for v in lines):
            bad.append({"metric": "label_offset"})
    elif a.labels and uniform_labels:
        # 标签底边到它那组第一个轴文字外沿顶的距离全版一致；管着「打头的轴」的那几个标签左边对齐
        by = {m.gid: m for m in a.mains}
        dy = [lab.rect[3] - by[lab.group].ink[1] for lab in a.labels]
        leaders = {m.gid for r in rows for m in r[0]}
        xs = [lab.rect[0] for lab in a.labels if lab.group in leaders]
        if max(dy) - min(dy) > LABEL_TOL_MM or (xs and max(xs) - min(xs) > LABEL_TOL_MM):
            bad.append({"metric": "label_offset"})
    return bad
