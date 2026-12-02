"""改图助手的「图上的事实」：Tavotto 按渲染几何算好的、确定性的版面与数据事实（给修改方案模型看）。

模型只看得到元素表里的 `bbox`（整张图分数坐标），读不出「图例压没压住曲线」「右下角空不空」「收窄坐标范围会不会把数据藏掉」；
真机 2026-11-27 它把 `loc: lower right` 的图例说成压在曲线右上方，还建议把 0–60 收窄到 0–45。这里把这些事实先算好：

* 图幅；
* 每个顶层子图里图例 / 标题 / 轴标题 / 文字注释落在哪（坐标区右下角、坐标区外上方居中……）；
* 数据把子图 3×3 九宫格占了哪几格、哪几格是空白，每条曲线经过哪几格；
* 干涉检测（`interference.detect`）的结论，没问题时明说「图例没有压住数据」；
* 坐标范围与数据范围的关系（数据是否全在范围内）；
* 图例项与它代表的曲线 / 柱样式对不上的地方（`legend_style_mismatch`，与问题面板的 `legend-style-mismatch` 同一份事实），
  连同改得掉它的那条图例项属性（排在最前，多系列图上不被行数上限截掉）。只有来源确证（ADR 0219：创建图例时
  实际传入的就是那条已画系列）的项才有这一行；没确证的图例项不当错——作者单独设计的图例不是错。
* 元素之间的关系（ADR 0219：误差线 ↔ 系列、同一条件跨子图，以及图例核对结果的否定事实）——读 worker 写的
  manifest 只读字段 `relations`，不在这里重算（`relation_facts`）。上一条与这一条合成关系段，排在版面事实**之前**，
  合占配额 `MAX_RELATION_LINES` / `MAX_RELATION_CHARS`（没用完的还给版面事实）。manifest 里没有关系
  （没有确证的图例项 / 误差线 / 跨子图同名系列，或逃生口关掉）时输出与 `relations` 落地前逐字节相同。
* 数据本身的含义（ADR 0219 §九，第 4 期；`data_meaning_facts`）——每条画出来的系列的 x / y 变量名、单位、点数、是否经脚本变换
  （只有名字与结论，不含数值）。**只有改图助手的方案请求传 `data_meaning` 才有**：它不在 manifest 里，别的出口
  （审阅意见、插件宿主 Agent、画布对象编辑摘要、预检、诊断包、审阅分享）调 `figure_facts` 时不传，输出与今天逐字节相同。
  排在关系段之后、版面事实之前，占自己的配额 `MAX_DATA_MEANING_LINES` / `MAX_DATA_MEANING_CHARS`，且**额度不够先省它**：
  总预算先留给其余各段，剩多少给它多少。

预检（`preflight.run`）要规范 spec 与 profile，这里拿不到，所以不并进来；干涉检测只要 manifest。
只读 manifest，纯标准库；有界（`MAX_LINES` / `MAX_CHARS`）。数据坐标只对线性轴反推（对数 / 未知刻度不说范围）。
"""

from __future__ import annotations

import math

from . import interference as itf, preflight

MAX_LINES = 40
MAX_CHARS = 4000
#: 关系发现的分段配额（ADR 0219 §三）：总预算不变，关系段最多占这么多
MAX_RELATION_LINES = 12
MAX_RELATION_CHARS = 1200
#: 数据含义段的配额（ADR 0219 §九）：自己的上限，且只拿其余各段用剩的额度（先省它）
MAX_DATA_MEANING_LINES = 9
MAX_DATA_MEANING_CHARS = 1100
MAX_ANNOTATIONS = 6
#: 每条折线最多采样这么多点（线段按格子大小插值，防几何很大时变慢）
_MAX_SAMPLES = 6000

_COLS = ("左", "中", "右")
_ROWS = ("上", "中", "下")
_CELL_NAMES = tuple(
    ("中心" if (c, r) == ("中", "中") else f"{c}{r}") for r in _ROWS for c in _COLS
)  # 行优先：上行三格、中行、下行


def _axes_rect(el: dict) -> tuple[float, float, float, float] | None:
    return itf._rect(el.get("bbox"))


def position_word(box: tuple, ax: tuple) -> str:
    """元素框相对子图绘图区的位置词（y 向下）。中心落在框外 = 「坐标区外…」，否则 3×3 里的格子名。"""
    aw, ah = ax[2] - ax[0], ax[3] - ax[1]
    if aw <= 0 or ah <= 0:
        return ""
    u = ((box[0] + box[2]) / 2 - ax[0]) / aw
    v = ((box[1] + box[3]) / 2 - ax[1]) / ah
    if u < 0 or u > 1 or v < 0 or v > 1:
        side = (
            ("左侧" if u < 0 else "右侧")
            if abs(u - 0.5) > abs(v - 0.5)
            else ("上方" if v < 0 else "下方")
        )
        mid = ""
        if side in ("上方", "下方"):
            mid = "居中" if 1 / 3 <= u <= 2 / 3 else ("偏左" if u < 1 / 3 else "偏右")
        else:
            mid = "居中" if 1 / 3 <= v <= 2 / 3 else ("偏上" if v < 1 / 3 else "偏下")
        return f"坐标区外{side}{mid}"
    col = 0 if u < 1 / 3 else (2 if u > 2 / 3 else 1)
    row = 0 if v < 1 / 3 else (2 if v > 2 / 3 else 1)
    names = {
        (0, 0): "左上角",
        (1, 0): "上方居中",
        (2, 0): "右上角",
        (0, 1): "左侧居中",
        (1, 1): "正中",
        (2, 1): "右侧居中",
        (0, 2): "左下角",
        (1, 2): "下方居中",
        (2, 2): "右下角",
    }
    return "坐标区" + names[(col, row)]


def _cells_of_points(pts: list[tuple[float, float]], ax: tuple) -> set[int]:
    aw, ah = ax[2] - ax[0], ax[3] - ax[1]
    out: set[int] = set()
    for x, y in pts:
        u, v = (x - ax[0]) / aw, (y - ax[1]) / ah
        if u < -1e-9 or u > 1 + 1e-9 or v < -1e-9 or v > 1 + 1e-9:
            continue
        out.add(min(2, max(0, int(v * 3))) * 3 + min(2, max(0, int(u * 3))))
    return out


def _paths_of(el: dict) -> list[dict]:
    geom = el.get("geometry")
    paths = geom.get("paths") if isinstance(geom, dict) else None
    return [p for p in paths if isinstance(p, dict)] if isinstance(paths, list) else []


def _clean_points(path: dict) -> list[tuple[float, float]]:
    out = []
    for p in path.get("points") or []:
        if isinstance(p, (list, tuple)) and len(p) == 2:
            x, y = itf._num(p[0]), itf._num(p[1])
            if x is not None and y is not None:
                out.append((x, y))
    return out


def _series_cells(el: dict, ax: tuple) -> set[int]:
    """一个数据元素经过绘图区的哪几格：折线按线段插值取样；闭合填充的（柱 / 面）按路径包围盒盖住的格子算。"""
    aw, ah = ax[2] - ax[0], ax[3] - ax[1]
    step = min(aw, ah) / 12  # 取样间距：格子边长的 1/4
    cells: set[int] = set()
    budget = _MAX_SAMPLES
    for path in _paths_of(el):
        pts = _clean_points(path)
        if not pts:
            continue
        if path.get("closed") and el.get("geometry", {}).get("fill") and len(pts) > 2:
            x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
            y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
            clipped = itf._intersect((x0, y0, x1, y1), ax)
            if clipped is not None:
                grid = [
                    (
                        clipped[0] + (clipped[2] - clipped[0]) * i / 4,
                        clipped[1] + (clipped[3] - clipped[1]) * j / 4,
                    )
                    for i in range(5)
                    for j in range(5)
                ]
                cells |= _cells_of_points(grid, ax)
            continue
        samples = list(pts)
        for (ax_, ay_), (bx_, by_) in zip(pts, pts[1:], strict=False):
            n = int(math.hypot(bx_ - ax_, by_ - ay_) / step) if step > 0 else 0
            n = min(n, 200)
            samples.extend(
                (ax_ + (bx_ - ax_) * k / (n + 1), ay_ + (by_ - ay_) * k / (n + 1))
                for k in range(1, n + 1)
            )
            if len(samples) > budget:
                break
        cells |= _cells_of_points(samples[:budget], ax)
    return cells


def _cell_list(cells: set[int]) -> str:
    return "、".join(_CELL_NAMES[i] for i in sorted(cells))


def _field(el: dict, prop: str):
    return itf._field(el, prop)


def _lim(el: dict, prop: str) -> tuple[float, float] | None:
    v = _field(el, prop)
    if isinstance(v, (list, tuple)) and len(v) == 2:
        a, b = itf._num(v[0]), itf._num(v[1])
        if a is not None and b is not None and a != b:
            return (a, b)
    return None


def linear_axes(el: dict) -> bool:
    """x、y 两轴都是已知的线性刻度（才能把画面分数坐标反推成数据坐标）。"""
    return _field(el, "xscale") == "linear" and _field(el, "yscale") == "linear"


def to_data(pt: tuple[float, float], ax: tuple, xlim: tuple, ylim: tuple) -> tuple[float, float]:
    """画面分数坐标（y 向下）→ 数据坐标（线性轴；`xlim` / `ylim` 的先后顺序即轴方向，反转轴也成立）。"""
    u = (pt[0] - ax[0]) / (ax[2] - ax[0])
    v = (ax[3] - pt[1]) / (ax[3] - ax[1])
    return (xlim[0] + u * (xlim[1] - xlim[0]), ylim[0] + v * (ylim[1] - ylim[0]))


def data_elements(manifest: dict, axes_gid: str) -> list[dict]:
    """某个顶层子图里、拿得到真实几何的数据元素（图像不算：它的「几何」是整块矩形）。"""
    return [
        e
        for e in manifest.get("elements") or []
        if isinstance(e, dict)
        and e.get("role") in itf.DATA_ROLES
        and e.get("role") != "image"
        # 画上去的装饰形状（框 / 矩形，role 也是 patch）不是数据：真数据的 patch（柱子）带数据指纹，装饰形状没有。
        # 真机 2026-11-27：绘图区外的一个矩形被算进数据范围，「数据到 86.8 min」，模型据此建议把横轴放宽到 90
        and (e.get("role") != "patch" or isinstance(e.get("data_fingerprint"), dict))
        and itf.owner_axes(str(e.get("gid", ""))) == axes_gid
        and itf.is_visible(e)
        and _paths_of(e)
    ]


def data_points(manifest: dict, axes_el: dict) -> list[tuple[float, float]]:
    """该子图全部数据点的数据坐标（含画在范围外、被裁掉的）；非线性轴 / 没有范围 / 没有几何给空表。"""
    ax = _axes_rect(axes_el)
    xlim, ylim = _lim(axes_el, "xlim"), _lim(axes_el, "ylim")
    if ax is None or xlim is None or ylim is None or not linear_axes(axes_el):
        return []
    if ax[2] <= ax[0] or ax[3] <= ax[1]:
        return []
    pts: list[tuple[float, float]] = []
    for d in data_elements(manifest, str(axes_el.get("gid", ""))):
        for path in _paths_of(d):
            pts.extend(to_data(p, ax, xlim, ylim) for p in _clean_points(path))
            if len(pts) > 200_000:
                return pts
    return pts


def _fmt(v: float, span: float = 1.0) -> str:
    """3 位有效数字；贴近 0 的浮点噪声（-1e-15）按 `span` 的 1e-6 归零。"""
    return "0" if abs(v) < abs(span) * 1e-6 else f"{v:.3g}"


def _name(el: dict, fallback: str) -> str:
    v = _field(el, "label")
    text = v if isinstance(v, str) and v.strip() else str(el.get("label") or fallback)
    return text.replace("\n", " ").strip()[:30]


MAX_LEGEND_MISMATCH = 6

_STYLE_WORD = {
    "color": "线色",
    "linestyle": "线型",
    "linewidth": "线宽",
    "marker": "标记形状",
    "markerfacecolor": "标记填充色",
    "markeredgecolor": "标记描边色",
    "facecolor": "填充色",
    "edgecolor": "边框色",
}


def legend_mismatch_facts(manifest: dict) -> list[str]:
    """图例项样式与曲线不一致的事实行（每项一行，至多 `MAX_LEGEND_MISMATCH` 行）：哪一项、哪个属性图例是什么 / 曲线是什么、怎么改。"""
    elements = [e for e in manifest.get("elements") or [] if isinstance(e, dict)]
    hidden = itf.hidden_legends(elements)
    out: list[str] = []
    for el in elements:
        if el.get("role") != "legend_text" or not itf.is_visible(el):
            continue
        gid = str(el.get("gid", ""))
        if itf.legend_of(gid) in hidden:
            continue
        # 只认 worker 确证的来源（ADR 0219）：0034 的 `legend_entry.source_gid` 可能是按样式 / 标签猜的
        source = preflight.legend_style_source(el)
        diffs = preflight.legend_style_diffs(el)
        if source is None or not diffs:
            continue
        parts = [
            f"{_STYLE_WORD.get(d['prop'], d['prop'])} 图例 {d.get('legend')} / 曲线 {d.get('source')}"
            for d in diffs
        ]
        fixes: list[str] = []
        stuck: list[str] = []
        for d in diffs:
            fix = d.get("fix")
            if isinstance(fix, dict) and isinstance(fix.get("prop"), str) and "value" in fix:
                text = f"{gid} 的 {fix['prop']} 设为 {fix['value']}"
                if text not in fixes:
                    fixes.append(text)
            else:
                stuck.append(_STYLE_WORD.get(d["prop"], d["prop"]))
        how = f"改法：{'；'.join(fixes)}" if fixes else ""
        if stuck:
            how += ("，" if how else "") + f"{'、'.join(stuck)}在图内改不了（要回脚本改句柄）"
        out.append(
            f"图例项「{preflight.legend_entry_text(el)}」（{gid}）与它代表的 {source} 样式不一致："
            + "；".join(parts)
            + (f"。{how}" if how else "")
        )
        if len(out) >= MAX_LEGEND_MISMATCH:
            break
    return out


#: 一条线的数据点多于这个数 = 连续曲线（拟合 / 模型 / 密采样），逐点加标记会糊成一串珠子（真机 2026-11-27）
DENSE_POINTS = 40


def point_count(el: dict) -> int | None:
    """这条数据线的原始点数（`data_fingerprint.parts.xy.shape[0]`；折线几何是抽稀过的，不能拿来数）。"""
    try:
        shape = el["data_fingerprint"]["parts"]["xy"]["shape"]
        return int(shape[0])
    except (KeyError, TypeError, ValueError, IndexError):
        return None


def is_dense_line(el: dict) -> bool:
    n = point_count(el)
    return el.get("role") == "line" and n is not None and n > DENSE_POINTS


def _density_note(el: dict) -> str:
    n = point_count(el)
    if n is None or el.get("role") != "line":
        return ""
    if n > DENSE_POINTS:
        return f"；{n} 个点，是连续曲线（拟合 / 模型 / 密采样），不是一个个实测点——不要逐点加标记"
    return f"；{n} 个点"


_PROP_WORDS = {"color": "线色", "marker": "标记形状"}


def _values_text(detail: dict, props: list) -> str:
    values = detail.get("values") if isinstance(detail.get("values"), dict) else {}
    parts = []
    for p in props:
        v = values.get(p)
        if isinstance(v, list) and len(v) == 2:
            parts.append(f"{_PROP_WORDS.get(p, p)} {v[0]} ≠ {v[1]}")
    return "，".join(parts)


#: 关系段里算「不一致」的发现（有它们才加那句说明怎么处理的引导语）
_RELATION_ISSUE_CHECKS = (
    "errorbar-color-mismatch",
    "condition-style-mismatch",
    "colorbar-range-clipped",
    "twin-axis-color-mismatch",
    "colorbar-range-differs",
    "annotation-target-outside",
    "annotation-target-blank",
    "significance-marker-misplaced",
)
_CLIP_SIDE_WORDS = {"min": "低端", "max": "高端"}
_TWIN_PART_WORDS = {"label": "标签", "ticks": "刻度字"}
_PANEL_PROP_WORDS = {
    "gap": "跳号",
    "duplicate": "重号",
    "order": "顺序与阅读顺序不符",
    "case": "大小写不统一",
    "brackets": "括号 / 句点写法不统一",
    "size": "字号不统一",
    "weight": "粗细不统一",
}


def relation_facts(manifest: object) -> list[str]:
    """`relations`（ADR 0219）→ 给改图助手的几行事实（不截断；配额由 `figure_facts` 管）。

    图例 ↔ 系列的不一致不在这里说——那是 `legend_mismatch_facts`（图例项元素上的 `legend_style_mismatch`，
    与问题面板同一份）；这里只按关系上的核对结果补一句否定事实，且**只对真比过的项**说（§三）：
    全部图例项都确证且比过 → 「都对得上」；部分 → 「已核对的 N 项未见不一致，其余未能确认来源」；
    一项都没比过、有不一致、`status` 不是 `ok` 或截断过 → 不说。误差线同理只数 `certain` 且颜色比过的。
    没有 `relations`、或一条关系 / 发现都没有 → 空表。"""
    if not isinstance(manifest, dict):
        return []
    rel = manifest.get("relations")
    if not isinstance(rel, dict) or rel.get("status") != "ok":
        return []
    relations = [r for r in rel.get("relations") or [] if isinstance(r, dict)]
    findings = [f for f in rel.get("findings") or [] if isinstance(f, dict)]
    if not relations and not findings:
        return []
    truncated = bool(rel.get("truncated"))
    names = {
        str(e.get("gid")): _name(e, str(e.get("gid")))
        for e in manifest.get("elements") or []
        if isinstance(e, dict)
    }

    def nm(gid: object) -> str:
        return names.get(str(gid), str(gid))

    lines: list[str] = []
    issues = [f for f in findings if f.get("check") in _RELATION_ISSUE_CHECKS]
    if issues:
        lines.append(
            "下面几行「关系」是 Tavotto 核对元素之间是否一致的结果（确定 = matplotlib 自己给出的对应；推断 = 只靠标签 / 位置对上，"
            "可能是作者有意的，先问再改）：用户问图有什么问题时要指出并说怎么修；笼统地让改好 / 按规范修改时每处不一致列一条待办并给出修正；"
            "用户只要具体改别处时不要擅改它们"
        )
    for f in findings:
        check = f.get("check")
        detail = f.get("detail") if isinstance(f.get("detail"), dict) else {}
        sure = "确定" if f.get("confidence") == "certain" else "推断"
        props = [p for p in f.get("props") or [] if isinstance(p, str)]
        if check == "errorbar-color-mismatch":
            values = detail.get("values") if isinstance(detail.get("values"), dict) else {}
            lines.append(
                f"关系（{sure}）：「{nm(f.get('subject'))}」的误差线颜色 {values.get('errorbar')} 不是它自己系列的颜色"
                f"（{values.get('series')}），却与「{nm(f.get('other'))}」同色——读者会把误差归到那个系列"
            )
        elif check == "condition-style-mismatch":
            lines.append(
                f"关系（{sure}）：同名系列「{detail.get('label') or nm(f.get('subject'))}」在不同子图里编码不一致："
                f"{_values_text(detail, props)}（前者是「{nm(f.get('subject'))}」、后者是「{nm(f.get('other'))}」；"
                "同名不一定是同一条件，问清再统一）"
            )
        elif check == "colorbar-range-clipped":
            values = detail.get("values") if isinstance(detail.get("values"), dict) else {}
            sides = "、".join(_CLIP_SIDE_WORDS.get(p, p) for p in props)
            # 建议的 extend 要并上已有的那一侧，不能把现有箭头改没了
            had = {"min": {"min"}, "max": {"max"}, "both": {"min", "max"}}.get(
                str(values.get("extend")), set()
            )
            want = had | set(props)
            ext = "'both'" if want >= {"min", "max"} else f"'{next(iter(want), 'both')}'"
            lines.append(
                f"关系（{sure}）：「{nm(f.get('subject'))}」的色标范围 {values.get('vmin')}–{values.get('vmax')} "
                f"截掉了数据（数据 {values.get('data_min')}–{values.get('data_max')}，{sides}超出），超出部分画成端点颜色、"
                f"色条在{sides}没有延伸箭头，读者看不出来——改法：放宽 vmin / vmax，或保留范围但给色条加 extend={ext}"
            )
        elif check == "twin-axis-color-mismatch":
            values = detail.get("values") if isinstance(detail.get("values"), dict) else {}
            parts = "和".join(_TWIN_PART_WORDS.get(p, p) for p in props)
            lines.append(
                f"关系（{sure}）：「{nm(f.get('subject'))}」所在坐标轴的{parts}着了 {values.get('axis')}，"
                f"那是另一根轴上「{nm(f.get('other'))}」的颜色，而这根轴上的数据是 {values.get('series')}——"
                f"读者会把那条线读到这根轴上；改法：把这根轴的{parts}改成 {values.get('series')} 或中性黑"
            )
        elif check == "colorbar-range-differs":
            values = detail.get("values") if isinstance(detail.get("values"), dict) else {}
            rng = values.get("range") if isinstance(values.get("range"), list) else []
            pair = "、".join(f"{r[0]}–{r[1]}" for r in rng if isinstance(r, list) and len(r) == 2)
            lines.append(
                f"关系（{sure}）：标签同为「{detail.get('label')}」的几条色条范围不同（{pair}）——若是同一个量，"
                "跨图比较颜色会误读，建议统一 vmin / vmax；也可能是作者有意分开，先问再改"
            )
        elif check == "panel-label-inconsistent":
            labels = [str(x) for x in detail.get("labels") or []]
            what = "、".join(_PANEL_PROP_WORDS.get(p, p) for p in props)
            lines.append(
                f"子图编号（推断，按文字与位置认的）：{' '.join(labels)}——{what}；"
                "若这些确是子图编号，建议从 a 起按阅读顺序（先上后下、先左后右）连续编号、写法统一"
            )
        elif check in ("annotation-target-outside", "annotation-target-blank"):
            values = detail.get("values") if isinstance(detail.get("values"), dict) else {}
            text = str(detail.get("text") or "").strip()
            lab = f"「{text}」" if text else "（无文字的）"
            at = (
                f"（{values.get('x')}, {values.get('y')}）"
                if isinstance(values.get("x"), str) and isinstance(values.get("y"), str)
                else ""
            )
            if check == "annotation-target-blank":
                gap = values.get("gap")
                far = (
                    f"，离最近的数据约有坐标区短边的 {round(gap * 100)}%"
                    if isinstance(gap, (int, float))
                    else ""
                )
                lines.append(
                    f"关系（{sure}）：标注{lab}的箭头指向{at or '的位置'}{far}，可能没有指到要标的点——核对 xy；"
                    "若本意就是指一片区域，不用改"
                )
            elif "hidden" in props:
                lines.append(
                    f"关系（{sure}）：标注{lab}指向的位置{at}超出了坐标范围，matplotlib 默认不画这种标注，它（文字与箭头）"
                    "在图上消失了——改法：改正 xy 或放宽坐标范围；确要指到范围外时给 annotate 加 annotation_clip=False"
                )
            else:
                lines.append(
                    f"关系（{sure}）：标注{lab}的箭头指向坐标范围之外{at}，指不到图中的数据——改法：核对 xy，或放宽坐标范围"
                )
        elif check == "significance-marker-misplaced":
            text = str(detail.get("text") or "").strip()
            what = []
            if "off_group" in props:
                what.append(
                    "所在横线有一端没有落在任何一根柱上，比较的可能不是图中的两组（核对横线两端的 x）"
                )
            if "below_line" in props:
                what.append("位于横线下方，与横线错位（一般放在横线正上方，va='bottom'）")
            if what:
                lines.append(f"显著性标记（推断，按位置认的）：「{text}」" + "；".join(what))
        elif check == "errorbar-meaning":
            stated = [s for s in detail.get("stated") or [] if isinstance(s, str)]
            if stated:
                lines.append(f"误差线：图中文字写明了代表 {' / '.join(stated)}")
            else:
                lines.append(
                    "误差线：图中没写误差线代表什么（SD / SEM / 置信区间）——不要猜；"
                    "用户问起时建议在图注或图例里写明"
                )
    unitless = [
        str((f.get("detail") or {}).get("label") or nm(f.get("subject")))
        for f in findings
        if f.get("check") == "axis-unit-missing" and isinstance(f.get("detail"), dict)
    ]
    if unitless:
        lines.append(
            "轴标签没写单位（推断，只提示不断言）："
            + "".join(f"「{u}」" for u in unitless)
            + "——若是有量纲的量，投稿一般要写单位（如「Time (s)」）；无量纲 / 计数 / 类别量不用写"
        )
    if truncated:
        return [ln.replace("\n", " ") for ln in lines]
    # 否定事实：只对真比过的说（ADR 0219 §三）
    entries = {
        str(e.get("gid"))
        for e in rel.get("entities") or []
        if isinstance(e, dict) and e.get("kind") == "legend_entry"
    }
    legend_rels = [
        r
        for r in relations
        if r.get("type") == "legend_entry->series" and r.get("confidence") == "certain"
    ]
    states = [r.get("check") for r in legend_rels]
    checked = sum(1 for st in states if st == "consistent")
    if checked and "mismatch" not in states:
        rest = len(entries) - checked
        if rest <= 0:
            lines.append(f"已核对：图例 {checked} 项与它代表的数据都对得上（不要凭空找这类问题）")
        else:
            lines.append(
                f"已核对的 {checked} 项图例未见不一致，其余 {rest} 项未能确认来源"
                "（不当错，也不要说整个图例已核对）"
            )
    err_rels = [
        r
        for r in relations
        if r.get("type") == "errorbar->series" and r.get("confidence") == "certain"
    ]
    if (
        err_rels
        and all(r.get("check") == "consistent" for r in err_rels)
        and not any(f.get("check") == "errorbar-color-mismatch" for f in findings)
    ):
        lines.append("已核对：误差线都与它自己的系列同色或用中性色（不要凭空找这类问题）")
    # 色条：consistent = 色标范围盖住全部数据；extended = 有数据在外但那一侧画了延伸箭头（读者看得出），都不算问题
    n_cbars = sum(
        1 for e in rel.get("entities") or [] if isinstance(e, dict) and e.get("kind") == "colorbar"
    )
    cb_states = [r.get("check") for r in relations if r.get("type") == "colorbar->mappable"]
    cb_ok = sum(1 for st in cb_states if st in ("consistent", "extended"))
    if (
        cb_ok
        and "clipped" not in cb_states
        and not any(f.get("check") == "colorbar-range-clipped" for f in findings)
    ):
        if cb_ok >= n_cbars:
            lines.append(
                "已核对：色条都把超出色标范围的数据交代清楚了（范围覆盖数据或画了延伸箭头；不要凭空找这类问题）"
            )
        else:
            lines.append(
                f"已核对的 {cb_ok} 条色条未见截掉数据，其余 {n_cbars - cb_ok} 条未能比较（不要说全部色条已核对）"
            )
    return [ln.replace("\n", " ") for ln in lines]


def twin_axis_facts(manifest: object) -> list[str]:
    """双轴归属（ADR 0219 §三）：哪条数据看哪根轴。中性事实，排在版面事实**之后**、额度不够先省它。"""
    if not isinstance(manifest, dict):
        return []
    rel = manifest.get("relations")
    if not isinstance(rel, dict) or rel.get("status") != "ok" or rel.get("truncated"):
        return []
    names = {
        str(e.get("gid")): _name(e, str(e.get("gid")))
        for e in manifest.get("elements") or []
        if isinstance(e, dict)
    }
    by_axis: dict[str, list[str]] = {}
    side: dict[str, str] = {}
    for r in rel.get("relations") or []:
        if not isinstance(r, dict) or r.get("type") != "series->axis":
            continue
        ax = str(r.get("to"))
        by_axis.setdefault(ax, []).append(names.get(str(r.get("from")), str(r.get("from"))))
        if isinstance(r.get("side"), str):
            side[ax] = r["side"]
    if not by_axis:
        return []
    words = {"left": "左轴", "right": "右轴", "top": "上轴", "bottom": "下轴"}
    # 轴名用元素表的显示名（孪生轴是「子图 1（右轴）」），一张图里有几组双轴也分得开；没有显示名才退回左 / 右
    parts = [
        f"{names.get(ax) or words.get(side.get(ax, ''), ax)}："
        + "、".join(f"「{n}」" for n in series[:6])
        for ax, series in sorted(by_axis.items())
    ]
    return ["双轴归属（确定）：" + "；".join(parts)]


_DM_REL_WORDS = {
    "same": "与文件里该列一致",
    "changed": "数值经脚本变换过（与文件里该列不同，怎么变的不知道）",
}


def _dm_axis_text(axis: str, item: object) -> str | None:
    if not isinstance(item, dict) or not isinstance(item.get("name"), str):
        return None
    text = f"{axis} 是「{item['name']}」"
    unit = item.get("unit")
    if isinstance(unit, str) and unit:
        text += f"（单位 {unit}）"
    rel = _DM_REL_WORDS.get(item.get("rel"))
    if rel:
        text += f"，{rel}"
    return text


def data_meaning_facts(manifest: object, meaning: object) -> list[str]:
    """数据含义段（ADR 0219 §九）：`meaning` = `figcapture.read_data_meaning` 的结果；按它记的 gid 对上 manifest 里的系列，
    说「x / y 是什么变量、单位、点数、是否经脚本变换」。认不出的不说（不猜）、没有对上的 gid 丢掉。没有可说的 → 空表。"""
    if not isinstance(manifest, dict) or not isinstance(meaning, dict):
        return []
    elements = {
        e.get("gid"): e
        for e in manifest.get("elements") or []
        if isinstance(e, dict) and "gid" in e
    }
    axes_list = [e for e in elements.values() if itf.is_top_level_axes(e)]
    multi = len(axes_list) > 1
    rows: list[str] = []
    for row in meaning.get("series") or []:
        if not isinstance(row, dict) or row.get("gid") not in elements:
            continue
        el = elements[row["gid"]]
        parts = [
            t for t in (_dm_axis_text("x", row.get("x")), _dm_axis_text("y", row.get("y"))) if t
        ]
        if not parts:
            continue
        n = point_count(el)
        tag = ""
        if multi:
            owner = elements.get(itf.owner_axes(str(row["gid"])))
            if owner is not None:
                tag = f"[{_name(owner, str(owner.get('gid')))}] "
        rows.append(
            f"{tag}「{_name(el, str(row['gid']))}」："
            + "；".join(parts)
            + (f"；共 {n} 点" if n is not None else "")
        )
    if not rows:
        return []
    return [
        "数据含义（Tavotto 在用户电脑上从脚本与数据文件算出，只有变量名、单位、点数与是否经脚本变换，不含数值；没写的就是认不出，不要猜）",
        *rows,
    ]


def _capped(lines: list[str], max_lines: int, max_chars: int) -> list[str]:
    out: list[str] = []
    used_chars = 0
    for line in lines[:max_lines]:
        line = line.replace("\n", " ")
        if used_chars + len(line) + 1 > max_chars:
            break
        used_chars += len(line) + 1
        out.append(line)
    return out


def figure_facts(manifest: object, data_meaning: object = None) -> list[str]:
    """→ 一行一条的中文事实（至多 `MAX_LINES` 行、`MAX_CHARS` 字）。manifest 读不懂 / 没有子图给空表。

    `data_meaning`：数据含义（`figcapture.read_data_meaning` 的结果，ADR 0219 §九）——**只有改图助手的方案请求传**；不传 / 空 = 与它落地前
    逐字节相同。"""
    if not isinstance(manifest, dict):
        return []
    elements = [e for e in manifest.get("elements") or [] if isinstance(e, dict)]
    lines: list[str] = []
    fig = next((e for e in elements if e.get("role") == "figure"), None)
    size = manifest.get("size_mm")
    if size is None and fig is not None:
        size = _field(fig, "size_mm")
    if isinstance(size, (list, tuple)) and len(size) == 2 and all(itf._num(s) for s in size):
        lines.append(
            f"图幅 {_fmt(size[0])} × {_fmt(size[1])} mm（宽 × 高；受期刊栏宽约束，用户没明说就不要改）"
        )
    # 关系段（ADR 0219 §三）排在版面事实之前（总预算从头截断，排在末尾的会最先被砍）：先是图例不一致与改法
    # （`legend_mismatch_facts`，原样、至多 `MAX_LEGEND_MISMATCH` 行），再是 `relations` 的其余几行，合计占
    # `MAX_RELATION_LINES` 行 / `MAX_RELATION_CHARS` 字的配额，没用完的还给版面事实
    try:
        legend_lines = legend_mismatch_facts(manifest)
    except Exception:  # noqa: BLE001  事实只是辅助
        legend_lines = []
    lines.extend(legend_lines)
    try:
        used = sum(len(ln.replace("\n", " ")) + 1 for ln in legend_lines)
        lines.extend(
            _capped(
                relation_facts(manifest),
                max(0, MAX_RELATION_LINES - len(legend_lines)),
                max(0, MAX_RELATION_CHARS - used),
            )
        )
    except Exception:  # noqa: BLE001  事实只是辅助：关系读不懂就少说
        pass
    meaning_at = len(lines)  # 数据含义段插在这里：关系段之后、版面事实之前
    try:
        findings = itf.detect(manifest)
    except Exception:  # noqa: BLE001  事实只是辅助，几何读不懂就少说，不拖垮出方案
        findings = []
    axes_list = [e for e in elements if itf.is_top_level_axes(e) and _axes_rect(e) is not None]
    multi = len(axes_list) > 1
    for axes in axes_list:
        gid = str(axes.get("gid", ""))
        ax = _axes_rect(axes)
        assert ax is not None
        tag = f"[{_name(axes, gid)}] " if multi else ""
        owned = [
            e
            for e in elements
            if itf.owner_axes(str(e.get("gid", ""))) == gid and itf.is_visible(e)
        ]
        # ---- 位置 ----
        for e in owned:
            role = e.get("role")
            if role not in ("legend", "title", "axis_label", "text"):
                continue
            box = itf.visible_rect(e) if role == "legend" else itf._rect(e.get("bbox"))
            if box is None:
                continue
            word = position_word(box, ax)
            if not word:
                continue
            if role == "legend":
                loc = _field(e, "loc")
                lines.append(f"{tag}图例在{word}" + (f"（loc: {loc}）" if loc else ""))
            elif role == "title":
                lines.append(f"{tag}标题在{word}")
            elif role == "axis_label":
                end = str(e.get("gid", "")).rsplit(".", 1)[-1]
                title = {"xlabel": "X 轴标题", "ylabel": "Y 轴标题"}.get(end, "轴标题")
                lines.append(f"{tag}{title}在{word}")
        notes = [e for e in owned if e.get("role") == "text"]
        for e in notes[:MAX_ANNOTATIONS]:
            box = itf._rect(e.get("bbox"))
            if box is not None:
                lines.append(f"{tag}文字「{_name(e, '文字')}」在{position_word(box, ax)}")
        # ---- 数据占格 ----
        series = [(d, _series_cells(d, ax)) for d in data_elements(manifest, gid)]
        if series:
            used: set[int] = set()
            for _d, cells in series:
                used |= cells
            empty = set(range(9)) - used
            lines.append(
                f"{tag}数据占据：{_cell_list(used) or '无'}；空白：{_cell_list(empty) if empty else '没有'}"
                "（把绘图区分成 3×3 格，左上为起点）"
            )
            for d, cells in series[:8]:
                lines.append(
                    f"{tag}「{_name(d, str(d.get('gid')))}」经过：{_cell_list(cells) or '（在绘图区外）'}"
                    + _density_note(d)
                )
        # ---- 坐标范围 vs 数据范围 ----
        pts = data_points(manifest, axes)
        xlim, ylim = _lim(axes, "xlim"), _lim(axes, "ylim")
        if pts and xlim and ylim:
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            ex, ey = (max(xlim) - min(xlim)) * 1e-3, (max(ylim) - min(ylim)) * 1e-3
            sx, sy = max(max(xs) - min(xs), ex), max(max(ys) - min(ys), ey)
            xr = f"x {_fmt(min(xs), sx)}–{_fmt(max(xs), sx)}"
            yr = f"y {_fmt(min(ys), sy)}–{_fmt(max(ys), sy)}"
            cur = f"x {_fmt(min(xlim), sx)}–{_fmt(max(xlim), sx)}、y {_fmt(min(ylim), sy)}–{_fmt(max(ylim), sy)}"
            out_x = any(x < min(xlim) - ex or x > max(xlim) + ex for x in xs)
            out_y = any(y < min(ylim) - ey or y > max(ylim) + ey for y in ys)
            if out_x or out_y:
                which = "、".join(n for n, o in (("x", out_x), ("y", out_y)) if o)
                lines.append(
                    f"{tag}数据范围 {xr}、{yr}；当前坐标范围 {cur}：{which} 方向有数据在范围外，没显示出来"
                )
            else:
                lines.append(
                    f"{tag}数据范围 {xr}、{yr}；当前坐标范围 {cur}：数据全部在范围内（再收窄会把数据藏起来）"
                )
        # ---- 干涉结论 ----
        for leg in (e for e in owned if e.get("role") == "legend"):
            hit = [
                f
                for f in findings
                if f["id"] == itf.CHECK_LEGEND_OVER_DATA
                and f["gids"]
                and f["gids"][0] == leg.get("gid")
            ]
            if not hit:
                lines.append(f"{tag}图例没有压住数据（已按真实几何核对）")
    for f in findings[:8]:
        lines.append(f"检测到：{f['text']}")
    if (
        not any(f["id"] in (itf.CHECK_TEXT_OVERLAP, itf.CHECK_TEXT_OVER_AXES) for f in findings)
        and axes_list
    ):
        lines.append("文字之间没有互相重叠，也没有文字压进别的子图的绘图区")
    try:
        lines.extend(twin_axis_facts(manifest))
    except Exception:  # noqa: BLE001  事实只是辅助
        pass
    if data_meaning:
        # 额度不够先省它：其余各段先按今天的口径占满，数据含义段只拿剩下的（不从尾部截断，免得它把版面事实挤掉）
        try:
            used = sum(len(ln.replace("\n", " ")) + 1 for ln in lines)
            room_lines, room_chars = MAX_LINES - len(lines), MAX_CHARS - used
            extra = _capped(
                data_meaning_facts(manifest, data_meaning),
                max(0, min(MAX_DATA_MEANING_LINES, room_lines)),
                max(0, min(MAX_DATA_MEANING_CHARS, room_chars)),
            )
            # 只有标题没有内容的段不要
            if len(extra) > 1:
                lines[meaning_at:meaning_at] = extra
        except Exception:  # noqa: BLE001  事实只是辅助
            pass
    return _capped(lines, MAX_LINES, MAX_CHARS)
