"""「统一字号」指令的确定性核对（改脚本做的修改方案用，不碰模型）。

付费用户的真实事故：Agent 只改了脚本开头的 `rcParams`，脚本里十几处写死的 `fontsize=5.6` / `labelsize=6` /
`legend(fontsize=5.8)` 原样不动，于是「所有字体改为 7 pt」之后图上字号大小不一。这里只做两件事：

1. `target_pt(指令)`：从用户的一句话里**保守地**认出「全图文字统一成 X pt」。认不出就回 None（= 不核）。
2. `uneven(各图 manifest, X)`：改后画出来的可见文字里，字号不是 X 的元素按「角色 + 当前字号」归并，给 Agent 的反馈一行
   （不带图内文字原文；元素只给 gid，gid 里没有文字内容）。

识别规则（全部满足才认；任何一条存疑就不认——漏核只是退回原状，误核会逼 Agent 去违背用户的本意）：
* 指令里恰有**一个**带单位（pt / 磅 / point）的数值，且同一数值反复出现也算一个；
* 有全称词（所有 / 全部 / 全图 / 整张图 / 统一 / 一律 / all / every / uniform / unify），并且有字体词（字体 / 字号 / 文字 / font / text）；
* 没有限定范围的词：只 / 仅 / 除 / 不含 / 不包括 / except / only / excluding，也没有点名某一类文字
  （标题 / 轴 / 刻度 / 图例 / 色条 / 注释 / 标注 / 面板标签 / title / label / tick / legend / colorbar / annotation）；
* 数值直接修饰字号（「字体 / 字号 / 文字 / font / text」后紧跟至多 12 个连接字的「改为 / 设为 / 统一成 / to … X pt」，或「X pt 的字体」）；
  有否定 / 保持不变（不要、别、保持、不变、don't、keep、unchanged、not）或其他度量名词（间距、线宽、边距、spacing、linewidth、margin、padding 等）一律不认；
* 没有相对量：放大 / 缩小 / 增大 / 减小 / 加大 / 调大 / 调小 / 倍 / 比…大 / 比…小 / increase / decrease / larger / smaller /
  bigger / by；也没有范围或下限（至少 / 不小于 / 不大于 / 以上 / 以下 / 之间 / between / at least / at most / min / max）。
"""

from __future__ import annotations

import re

from . import preflight

#: 字号相等的容差（pt）。manifest 的字号取到 0.01，7 与 7.0 / 7.004 视为同一个
TOLERANCE_PT = 0.06

#: 同一行反馈里每种「角色 + 字号」最多列几个 gid
_GIDS_PER_GROUP = 3
#: 一份反馈最多列几组（再多只报还有几组）
_MAX_GROUPS = 8

#: 只按 ASCII 判词边界：`\b` 默认把汉字也算「字母」，「7pt大小」「所有font」里的 pt / font 会因此认不出来（付费用户原话就是「所有的字体都改为7pt大小」）
_FLAGS = re.IGNORECASE | re.ASCII

_SIZE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:pt\b|磅|points?\b)", _FLAGS)
_SCOPE_ALL = re.compile(
    r"所有|全部|全图|整张图|整个图|整体|统一|一律|\ball\b|\bevery\b|uniform|unify|unified",
    _FLAGS,
)
_FONT_WORD = re.compile(r"字体|字号|文字|\bfonts?\b|\btexts?\b", _FLAGS)
_RESTRICT = re.compile(
    r"只|仅|除|不含|不包括|不包含|except|\bonly\b|excluding|other than|without"
    r"|标题|轴|刻度|图例|色条|颜色条|注释|标注|面板标签|子图标签|\btitle|\blabel|\btick|legend|colorbar|annotation",
    _FLAGS,
)
_RELATIVE = re.compile(
    r"放大|缩小|增大|减小|加大|调大|调小|变大|变小|大一点|小一点|倍|比.{0,6}[大小]|"
    r"increase|decrease|larger|smaller|bigger|\bby\b|至少|不小于|不大于|不低于|不超过|以上|以下|之间|"
    r"between|at least|at most|\bmin\b|\bmax\b|[-+]\s*\d",
    _FLAGS,
)


#: 否定 / 保持不变 / 例外：指令里出现任何一个就不认（「不要把所有字体改成 7pt」「所有字体保持不变，间距改为 7pt」）
_NEGATION = re.compile(
    r"不要|不用|不必|不需|无需|别|勿|不得|不能|不可|没有|保持|维持|不变|原样|"
    r"don'?t|do not|never|\bnot\b|\bno\b|keep|unchanged|leave|without|instead",
    _FLAGS,
)
#: 其他度量名词：出现就不认（数值可能修饰的是它们，不是字号）
_OTHER_MEASURE = re.compile(
    r"间距|线宽|线条|边距|边框|宽度|高度|长度|粗细|点大小|标记|留白|\bpadding|\bmargin|spacing|line ?width|"
    r"line ?weight|marker|tick ?length|\bpad\b|\bwidth|\bheight|\blength|\bgap\b|\bsize of (?!the )(?!text|font)",
    _FLAGS,
)
_NUM = r"(\d+(?:\.\d+)?)\s*(?:pt\b|磅|points?\b)"
_FONT = r"(?:字体|字号|文字|fonts?|font ?size|text)"
#: 紧邻结构：字体词 + 至多 12 个非数字非标点字符（只许夹连接 / 动词）+ 数值；或 数值 + 「的」+ 字体词
_ADJACENT = (
    re.compile(_FONT + r"[^\d,，。;；.!！?？]{0,12}?" + _NUM, _FLAGS),
    re.compile(_NUM + r"\s*(?:的|大小的)?\s*" + _FONT, _FLAGS),
)


#: 小句分隔：用户常把几件互不相干的要求写在一句里（「字号统一 7 pt、坐标从 4.5 起、图例与注释框换位」），按小句分开判
_CLAUSES = re.compile(r"[，,；;。！!？?、\n]+")
#: 例外 / 限定词：出现在任何一个小句里，都可能是给「全图统一」开的口子，整句不认
_EXCEPT = re.compile(r"除|不含|不包括|不包含|只|仅|except|\bonly\b|excluding|other than", _FLAGS)
#: 点名某一类文字（与 `_RESTRICT` 的后半同一批）
_CATEGORY = re.compile(
    r"标题|轴|刻度|图例|色条|颜色条|注释|标注|面板标签|子图标签|\btitle|\blabel|\btick|legend|colorbar|annotation",
    _FLAGS,
)


#: 大小 / 字号的说法（不带单位也算）：数字、大、小、号、粗细、size / bigger / smaller …
_SIZE_HINT = re.compile(
    r"\d|大|小|号|粗|细|\bsize|\bbig|\bsmall|\blarge|\bbold|\bpt\b|\bpoints?\b", _FLAGS
)


_SIZE_WORD = re.compile(r"号|大一|小一|大些|小些|\bsize|bigger|smaller|larger", _FLAGS)


def _clause_pt(text: str) -> float | None:
    """单个小句：是不是「全图文字统一成 X pt」。规则见模块说明（同一小句里任何存疑一律不认）。"""
    values = {float(m.group(1)) for m in re.finditer(_NUM, text, _FLAGS)}
    if len(values) != 1:
        return None
    value = next(iter(values))
    if not 1 <= value <= 100:
        return None
    if not (_SCOPE_ALL.search(text) and _FONT_WORD.search(text)):
        return None
    if _RESTRICT.search(text) or _RELATIVE.search(text):
        return None
    if _NEGATION.search(text) or _OTHER_MEASURE.search(text):
        return None
    # 每一处带单位的数值都得是字号的紧邻修饰；任何一处游离的数值（修饰别的东西）就不认
    covered = {m.start(1) for rx in _ADJACENT for m in rx.finditer(text)}
    if any(m.start(1) not in covered for m in re.finditer(_NUM, text, _FLAGS)):
        return None
    return value


def _side_clause_ok(text: str) -> bool:
    """统一字号那一小句之外的小句，是不是**与文字无关的另一件事**（可以放过）：
    提到字体 / 字号、有例外 / 否定 / 保持不变 / 相对量的都不是（「图例保持原字号」「除了标题」可能就是给统一开的口子）；
    带 pt 数值的只放过「别的度量 + 不点名文字类别」（「线宽 1 pt」），点名了类别的（「标题 9 pt」）不放过。"""
    if _FONT_WORD.search(text) or _EXCEPT.search(text) or _NEGATION.search(text):
        return False
    if _RELATIVE.search(text):
        return False
    if re.search(_NUM, text, _FLAGS):
        return bool(_OTHER_MEASURE.search(text)) and not _CATEGORY.search(text)
    # 点名了某类文字、又带数字或大小 / 字号的说法（「标题大一号」「title size 12」，单位省略了也算）：可能是给统一开的口子
    if _CATEGORY.search(text) and _SIZE_HINT.search(text):
        return False
    # 不点名类别、单说大小的（「再大一号」「size 9」）同样不放过
    if _SIZE_WORD.search(text):
        return False
    return True


def target_pt(instruction: object) -> float | None:
    """用户指令 → 「全图文字统一成这个 pt」的目标值；认不出回 None。规则见模块说明。
    按小句判：恰有统一字号的小句（同一个值），其余小句都得是与文字无关的另一件事（`_side_clause_ok`）；
    数值必须**直接修饰字号**，出现否定 / 保持不变 / 例外 / 点名某类文字的字号一律不认：宁可漏认，不可误认。"""
    if not isinstance(instruction, str) or not instruction.strip() or len(instruction) > 2000:
        return None
    found = set()
    for clause in (c.strip() for c in _CLAUSES.split(instruction.strip())):
        if not clause:
            continue
        value = _clause_pt(clause)
        if value is not None:
            found.add(value)
        elif not _side_clause_ok(clause):
            return None
    return next(iter(found)) if len(found) == 1 else None


_MENTIONS = re.compile(
    r"字体|字号|文字|磅|(?<![a-z])pt(?![a-z])|\bfonts?\b|fontsize|font size|typeface", _FLAGS
)


def mentions_font(instruction: object) -> bool:
    """指令里提到了字体 / 字号（宽口径，只用来决定要不要附「写死字号一起改」那句提示；不提就不附，其余指令的提示词逐字不变）。"""
    return isinstance(instruction, str) and bool(_MENTIONS.search(instruction))


def _empty_text(el: dict) -> bool:
    """文字元素的字是空的（空标题 / 没写标签的轴 / 色条）：画不出东西，字号多少都不算。"""
    for f in el.get("editable") or []:
        if f.get("prop") in ("text", "label") and isinstance(f.get("value"), str):
            if not f["value"].strip():
                return True
    return False


def uneven(manifests: object, pt: float) -> list[dict]:
    """改后各图 manifest（`{stem: manifest}`）里，**画出来的**文字字号不等于 `pt` 的元素，按 `(role, size)` 归并：
    `[{role, size, count, gids}]`（字号小到大、同字号按角色排）。量的是 `preflight._iter_font_elements` 同一批元素
    （图例 / 色条里画出来的字各自带真实字号，容器上的字号设置器不重复量）。manifest 不是预期形状 = 空（不核）。"""
    if not isinstance(manifests, dict):
        return []
    groups: dict[tuple[str, float], dict] = {}
    for stem, man in sorted(manifests.items()):
        if not isinstance(man, dict):
            continue
        hidden = preflight._hidden_legends(man)
        for el, size in preflight._iter_font_elements(man, hidden):
            if _empty_text(el) or abs(size - pt) <= TOLERANCE_PT:
                continue
            role = str(el.get("role") or "")
            g = groups.setdefault((role, round(size, 2)), {"count": 0, "gids": []})
            g["count"] += 1
            if len(g["gids"]) < _GIDS_PER_GROUP:
                prefix = f"{stem}:" if len(manifests) > 1 else ""
                g["gids"].append(prefix + str(el.get("gid") or ""))
    return [
        {"role": role, "size": size, "count": g["count"], "gids": g["gids"]}
        for (role, size), g in sorted(groups.items(), key=lambda kv: (kv[0][1], kv[0][0]))
    ]


def coverage(manifests: object, pt: float) -> tuple[int, int]:
    """`(matched, reached)`：画出来的可见文字元素总数，以及其中字号已等于 `pt` 的个数。
    隐藏的（`visible=false`、图例整体藏起来、刻度文字关了显示）与空文字不计入两者——它们画不出东西，既不算没做到，也不触发修正。"""
    if not isinstance(manifests, dict):
        return 0, 0
    matched = reached = 0
    for man in manifests.values():
        if not isinstance(man, dict):
            continue
        for el, size in preflight._iter_font_elements(man, preflight._hidden_legends(man)):
            if _empty_text(el):
                continue
            matched += 1
            reached += abs(size - pt) <= TOLERANCE_PT
    return matched, reached


def report(items: list[dict], pt: float) -> str:
    """`uneven` 的结果 → 给 Agent 的一段话（英文，与内置执行器 `check` 的其余报告同一语言）；没有不一致 = 空串。
    只有角色、字号、个数与 gid，没有图内文字。"""
    if not items:
        return ""
    parts = [
        f"{it['role']} {it['size']:g} pt x{it['count']} ({', '.join(it['gids'])})"
        for it in items[:_MAX_GROUPS]
    ]
    more = f"; (+{len(items) - _MAX_GROUPS} more groups)" if len(items) > _MAX_GROUPS else ""
    return (
        f"font_size_not_uniform: the user asked for every text to be {pt:g} pt, but these drawn texts still differ: "
        + "; ".join(parts)
        + more
        + ". Changing rcParams alone is not enough: also edit the explicit fontsize / labelsize / size / "
        "prop={'size': ...} literals in the script that produce them, then check again."
    )
