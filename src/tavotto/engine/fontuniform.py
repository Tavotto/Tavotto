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


# --------------------------------------------------------------------------- 统一字体（族）
#: 认得出的字体名（闭集；不在这里的名字一律不认 = 不核）。同一组里的名字视为同一种字体：
#: 度量兼容的替身（Nimbus Roman / Liberation Serif / TeX Gyre Termes 之于 Times New Roman 等）画出来就是那个样子
_FAMILY_GROUPS: tuple[tuple[str, ...], ...] = (
    (
        "Times New Roman",
        "Times",
        "Nimbus Roman",
        "Nimbus Roman No9 L",
        "Liberation Serif",
        "TeX Gyre Termes",
        "STIX Two Text",
        "STIXGeneral",
    ),
    ("Arial", "Helvetica", "Liberation Sans", "Nimbus Sans", "TeX Gyre Heros", "Arimo"),
    ("Calibri", "Carlito"),
    ("Cambria", "Caladea"),
    ("Georgia",),
    ("Garamond", "EB Garamond"),
    ("Palatino", "Palatino Linotype", "TeX Gyre Pagella", "URW Palladio L"),
    ("Verdana",),
    ("Tahoma",),
    ("Segoe UI",),
    ("Roboto",),
    ("Source Sans Pro", "Source Sans 3"),
    ("DejaVu Sans",),
    ("DejaVu Serif",),
    ("Courier New", "Courier", "Liberation Mono", "Nimbus Mono PS", "Cousine"),
    ("Consolas",),
    ("DejaVu Sans Mono",),
)
_GROUP_OF = {name.lower(): i for i, g in enumerate(_FAMILY_GROUPS) for name in g}
#: 长名字先试（「Times New Roman」不被「Times」截短；「DejaVu Sans Mono」不被「DejaVu Sans」截短）
_FAMILY_NAMES = re.compile(
    r"(?<![a-z])("
    + "|".join(re.escape(n) for n in sorted(_GROUP_OF, key=len, reverse=True))
    # 后面紧跟（同一行里）另一个英文单词的不算：「Arial Black」「Arial Narrow」是闭集外的另一种字体，不能认成前缀「Arial」
    + r")(?![a-z]|[ \t]+[a-z])\s*[,，、]?\s*",
    _FLAGS,
)
_SERIF_GROUPS = {0, 3, 4, 5, 6, 13}
_MONO_GROUPS = {14, 15, 16}
#: 泛称族名（脚本里写的 `font.family='serif'` 这类）：manifest 记的是脚本**请求**的族，不是解析后的字体，
#: 泛称只能按大类比——与目标同一大类的看不出对错（不算不一致），不同大类的才确定没改到
_GENERIC_CLASS = {"serif": "serif", "sans-serif": "sans", "sans": "sans", "monospace": "mono"}
_FAMILY_WORD = re.compile(r"字体|\bfonts?\b|typeface", _FLAGS)


def _class_of_group(i: int) -> str:
    return "mono" if i in _MONO_GROUPS else "serif" if i in _SERIF_GROUPS else "sans"


def target_family(instruction: object) -> str | None:
    """用户指令 → 「全图文字统一成这种字体」的目标字体名（闭集里的规范写法）；认不出回 None。
    与 `target_pt` 同样按小句、同样保守：点名字体的那一小句要有全称词与「字体」词、不许有限定范围 / 否定 / 例外；
    整句点名的字体只能是**一种**（同组的替身算一种；「把 Arial 改成 Times」不认）；其余小句须是统一字号的小句、
    单写的字号（「7pt」）或与文字无关的另一件事。"""
    if not isinstance(instruction, str) or not instruction.strip() or len(instruction) > 2000:
        return None
    text = instruction.strip()
    groups = {_GROUP_OF[m.group(1).lower()] for m in _FAMILY_NAMES.finditer(text)}
    if len(groups) != 1:
        return None
    named = False
    for clause in (c.strip() for c in _CLAUSES.split(text)):
        if not clause:
            continue
        if _FAMILY_NAMES.search(clause):
            if not (_SCOPE_ALL.search(clause) and _FAMILY_WORD.search(clause)):
                return None
            if _RESTRICT.search(clause) or _NEGATION.search(clause):
                return None
            named = True
        elif not (
            _clause_pt(clause) is not None
            or _BARE_SIZE.fullmatch(clause)
            or _side_clause_ok(clause)
        ):
            return None
    return _FAMILY_GROUPS[next(iter(groups))][0] if named else None


#: 单独写的字号小句（「所有字体改为 Times New Roman，7pt」里的「7pt」）
_BARE_SIZE = re.compile(r"(?:字号\s*)?" + _NUM + r"\s*(?:大小)?", _FLAGS)


def _first_family(value: object) -> str:
    """manifest 的 `fontfamily` 可能是列表或逗号分隔：取第一个（matplotlib 也按它优先）。"""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    if not isinstance(value, str):
        return ""
    return value.split(",")[0].strip().strip("'\"")


def _family_differs(requested: str, target: str) -> bool | None:
    """`requested`（manifest 里脚本请求的族）与目标字体是不是确定不同：True = 不同、False = 相同、None = 看不出（泛称同大类 / 认不得的名字）。"""
    want = _GROUP_OF.get(target.lower())
    if want is None or not requested:
        return None
    low = requested.lower()
    if low in _GENERIC_CLASS:
        return True if _GENERIC_CLASS[low] != _class_of_group(want) else None
    got = _GROUP_OF.get(low)
    if got is not None:
        return got != want
    # 闭集外的具体字体名（某个装在本机的字体）：只要不是目标组的前缀写法，就是确定不同
    return not any(
        low == n or n.startswith(low + " ") for n in (x.lower() for x in _FAMILY_GROUPS[want])
    )


def target_installed(manifests: object, target: str) -> bool:
    """目标字体（或它的替身）在出图的那台机器上装着吗（manifest 的 `font_families`）。看不出来按没装算：
    没装的字体 Agent 怎么改脚本都画不出来，拿它去催只会白费那一轮修正。"""
    want = _GROUP_OF.get(target.lower())
    if want is None or not isinstance(manifests, dict):
        return False
    names = {n.lower() for n in _FAMILY_GROUPS[want]}
    for man in manifests.values():
        fams = man.get("font_families") if isinstance(man, dict) else None
        if isinstance(fams, list) and any(isinstance(f, str) and f.lower() in names for f in fams):
            return True
    return False


def uneven_family(manifests: object, family: str) -> list[dict]:
    """改后各图里**画出来的**文字中，请求的字体确定不是 `family` 的，按 `(role, 请求的族)` 归并：`[{role, family, count, gids}]`。
    公式（mathtext）的字体不核（用户 12-16 裁决：公式用 STIX 一类不算没改到）；泛称与目标同一大类的看不出对错，不算；
    目标字体在那台机器上没装 = 整条不核（空）。"""
    if not isinstance(manifests, dict) or not target_installed(manifests, family):
        return []
    groups: dict[tuple[str, str], dict] = {}
    for stem, man in sorted(manifests.items()):
        if not isinstance(man, dict):
            continue
        for el, _size in preflight._iter_font_elements(man, preflight._hidden_legends(man)):
            if _empty_text(el) or _pure_math(el):
                continue
            requested = _first_family(preflight._field(el, "fontfamily"))
            if not _family_differs(requested, family):
                continue
            role = str(el.get("role") or "")
            g = groups.setdefault((role, requested), {"count": 0, "gids": []})
            g["count"] += 1
            if len(g["gids"]) < _GIDS_PER_GROUP:
                prefix = f"{stem}:" if len(manifests) > 1 else ""
                g["gids"].append(prefix + str(el.get("gid") or ""))
    return [
        {"role": role, "family": fam, "count": g["count"], "gids": g["gids"]}
        for (role, fam), g in sorted(groups.items())
    ]


def report_family(items: list[dict], family: str) -> str:
    """`uneven_family` 的结果 → 给 Agent 的一段话（英文，与 `report` 同一语言）；没有不一致 = 空串。只有角色、请求的族、个数与 gid。"""
    if not items:
        return ""
    parts = [
        f"{it['role']} '{it['family']}' x{it['count']} ({', '.join(it['gids'])})"
        for it in items[:_MAX_GROUPS]
    ]
    more = f"; (+{len(items) - _MAX_GROUPS} more groups)" if len(items) > _MAX_GROUPS else ""
    return (
        f"font_family_not_uniform: the user asked for every text to use {family}, but these drawn texts request another font: "
        + "; ".join(parts)
        + more
        + ". Changing rcParams alone is not enough: also edit the explicit family= / fontfamily= / fontname= / "
        "fontproperties literals in the script that produce them (math in $...$ may keep its math font), then check again."
    )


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
    # 句中点名的字体名（连同后面的逗号）先拿掉：「所有字体改为 Times New Roman，7pt」→「所有字体改为7pt」
    text = _FAMILY_NAMES.sub("", instruction.strip())
    found = set()
    for clause in (c.strip() for c in _CLAUSES.split(text)):
        if not clause:
            continue
        value = _clause_pt(clause)
        if value is not None:
            found.add(value)
        elif not _side_clause_ok(clause):
            return None
    return next(iter(found)) if len(found) == 1 else None


def requirement_parts(instruction: object) -> dict:
    """要求清单用（ADR 0243 §二 3）：把指令按小句拆成 `{"size": 统一字号的原话片段 | None, "family": 统一字体的原话片段 | None,
    "rest": [其余小句原文]}`。是否识别出统一字号 / 字体完全由 `target_pt` / `target_family` 决定（本函数只负责找出对应的原话片段，
    不另立判据）；没识别出的，整句都在 `rest`。同一小句可以同时是字号与字体的片段。"""
    out: dict = {"size": None, "family": None, "rest": []}
    if not isinstance(instruction, str) or not instruction.strip():
        return out
    text = instruction.strip()
    has_pt = target_pt(text) is not None
    has_family = target_family(text) is not None
    if not (has_pt or has_family):
        out["rest"] = [text]
        return out
    sizes: list[str] = []
    families: list[str] = []
    for clause in (c.strip() for c in _CLAUSES.split(text)):
        if not clause:
            continue
        hit = False
        if has_family and _FAMILY_NAMES.search(clause):
            families.append(clause)
            hit = True
        if has_pt and (
            _clause_pt(_FAMILY_NAMES.sub("", clause)) is not None or _BARE_SIZE.fullmatch(clause)
        ):
            sizes.append(clause)
            hit = True
        if not hit:
            out["rest"].append(clause)
    out["size"] = "，".join(sizes) or None
    out["family"] = "，".join(families) or None
    return out


_MENTIONS = re.compile(
    r"字体|字号|文字|磅|(?<![a-z])pt(?![a-z])|\bfonts?\b|fontsize|font size|typeface", _FLAGS
)


def mentions_font(instruction: object) -> bool:
    """指令里提到了字体 / 字号（宽口径，只用来决定要不要附「写死字号一起改」那句提示；不提就不附，其余指令的提示词逐字不变）。"""
    return isinstance(instruction, str) and bool(_MENTIONS.search(instruction))


_MATH_ONLY = re.compile(r"\s*(?:\$[^$]*\$\s*)+")


def _pure_math(el: dict) -> bool:
    """整段都是公式（`$x$`、对数刻度的 `$10^{2}$`）：画它的是公式字体（`math_face`），不是正文字体，统一字体不核它
    （用户 12-16 裁决：公式字体不算没改到）。正文与公式混排的照常核（正文部分用的是正文字体）；
    带 `math_face` 却拿不到文字的（刻度）按纯公式算。"""
    if not el.get("math_face"):
        return False
    for f in el.get("editable") or []:
        if f.get("prop") in ("text", "label") and isinstance(f.get("value"), str):
            return _MATH_ONLY.fullmatch(f["value"]) is not None
    return True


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
