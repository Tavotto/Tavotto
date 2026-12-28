"""数据出图的**领域画法惯例**（ADR 0178 修订 2026-12-23）：横轴反向、阻抗谱等比例与虚部取负、0–1 对角参考线、不该当曲线画的列。

只看**已经定下的**列角色的名字（外加虚部的正负），名字明确才认，认不出 = 照旧；从不决定谁是横轴、谁是纵轴。
规则（`ai_data_recipe`）、模板与数据核对（`ai_data_template`）都从这里取，判据只有这一份。纯标准库、不进公共模块：结论写成脚本里的字面量。
"""

from __future__ import annotations

import re
import statistics
import unicodedata
from collections.abc import Iterable, Sequence

#: `FigureRecipe.convention` 的闭集
CONVENTIONS = (
    "reversed_x",
    "nyquist",
    "nyquist_negated",
    "unit_diagonal",
    "decision_curve",
    "null_zero",
    "null_one",
    "zero_line",
    "analytes",
    "phasor",
    "subjects",
    "survival",
    "kaplan_meier",
    "binned_errors",
    "qualified_errors",
)

_BINDING = re.compile(r"binding[\s_]*energ|结合能", re.I)
_KINETIC = re.compile(r"kinetic|动能", re.I)
_SHIFT = re.compile(r"chemical[\s_]*shift|化学位移", re.I)
_WAVENUMBER = re.compile(r"wave[\s_]*number|波数", re.I)
_RAMAN = re.compile(r"raman|拉曼", re.I)
_INFRARED = re.compile(
    r"transmittance|transmission|absorbance|reflectance|透过率|透射率|吸光度|反射率", re.I
)


def reversed_x(x: str | None, ys: Sequence[str]) -> bool:
    """横轴按惯例从大到小画吗：XPS 的结合能（动能不算）、NMR 的化学位移、红外的波数。
    波数要有一条纵轴写着透过率 / 吸光度 / 反射率才认（拉曼位移也用 cm⁻¹，是正向的）；裸的 `ppm`、`energy`、`cm-1` 不认。"""
    if not x:
        return False
    if _BINDING.search(x):
        return not _KINETIC.search(x)
    if _SHIFT.search(x):
        return True
    names = (x, *ys)
    return bool(
        _WAVENUMBER.search(x)
        and any(_INFRARED.search(y) for y in ys)
        and not any(_RAMAN.search(n) for n in names)
    )


_PRIME = r"['′’]"
_REAL = re.compile(rf"^(?:z{_PRIME}(?!{_PRIME})|z[\s_]*(?:real|re)\b|re\s*\(?z\)?|阻抗实部)", re.I)
_IMAG = re.compile(
    rf"^(?P<neg>[-−–]\s*)?(?:z(?:{_PRIME}{{2}}|[\"″”])|z[\s_]*(?:imag|im)\b|im\s*\(?z\)?|阻抗虚部)",
    re.I,
)


def nyquist(x: str | None, ys: Sequence[str]) -> bool:
    """阻抗谱的 Nyquist 图：横轴是阻抗实部、唯一的纵轴是虚部。两轴同一个量，等比例画，半圆才不变形；按频率（行的先后）连线。"""
    return bool(x and len(ys) == 1 and _REAL.search(x.strip()) and _IMAG.search(ys[0].strip()))


def negated_imag(x: str | None, ys: Sequence[str], values: Sequence[float | None]) -> bool:
    """Nyquist 图的纵轴按惯例是 −Z″。列名没写负号、而数值以负为主时取负再画（轴标题写明负号）；
    列名已写负号、或数值以正为主（多半已经取过负、说不清）时原样画。"""
    if not nyquist(x, ys) or _IMAG.search(ys[0].strip())["neg"]:
        return False
    got = [v for v in values if v is not None]
    return bool(got) and statistics.median(got) < 0


_FPR = re.compile(
    r"^(?:fpr|false[\s_]*positive[\s_]*rate|1\s*[-−–]\s*specificity|假阳性率|假正率)\b", re.I
)
_PREDICTED = re.compile(r"(?=.*(?:predict|预测))(?=.*(?:prob|risk|概率|风险))", re.I)
_OBSERVED = re.compile(r"observed|actual|fraction of positives|实际|观察|观测", re.I)
_TREAT_ALL = re.compile(r"^treat[\s_]*all$|^全部(?:治疗|干预)$", re.I)
_TREAT_NONE = re.compile(r"^treat[\s_]*none$|^(?:全不|均不|不)(?:治疗|干预)$", re.I)
_BIN_COUNT = re.compile(
    r"^(?:bin[\s_]*(?:count|size|n)|counts?|n|样本数|例数|频数)(?:\s*[(（].*)?$", re.I
)
_TAUC = re.compile(r"tauc", re.I)
_TAUC_SIDE = re.compile(r"tauc|photon[\s_]*energ|^h[vν]\b|band[\s_]*gap|光子能量|带隙|禁带", re.I)


def calibration(x: str | None, ys: Sequence[str]) -> bool:
    """校准曲线：横轴是预测概率 / 风险，纵轴里有实际发生的比例。"""
    return bool(x and _PREDICTED.search(x) and any(_OBSERVED.search(y) for y in ys))


def unit_diagonal(x: str | None, ys: Sequence[str]) -> bool:
    """要不要画 (0, 0)–(1, 1) 参考线：ROC（横轴是假阳性率）与校准曲线。取值都在 [0, 1] 由调用方核对——只看取值会误认累计分布。"""
    return bool(x and (_FPR.search(x.strip()) or calibration(x, ys)))


def decision_curve(ys: Sequence[str]) -> bool:
    """决策曲线：同时有 Treat all 与 Treat none 两条。各条都是净获益，画在同一格里才能比。"""
    return any(_TREAT_ALL.search(y.strip()) for y in ys) and any(
        _TREAT_NONE.search(y.strip()) for y in ys
    )


_RECALL = re.compile(r"^(?:recall|sensitivity|召回率|灵敏度)\b", re.I)
_NO_SKILL = re.compile(
    r"^(?:prevalence|no[\s_-]*skill|chance(?:[\s_-]*level)?|患病率|随机水平)$", re.I
)


def reference_curves(x: str | None, ys: Sequence[str]) -> dict[int, str]:
    """几条曲线里哪几条只是参照（决策曲线的 Treat all / none、PR 曲线的患病率）→ `{第几条: 线型}`；没有 = 空。画成灰色虚线，与要比较的模型分开。"""
    if decision_curve(ys):
        out = {i: "--" for i, y in enumerate(ys) if _TREAT_ALL.search(y.strip())}
        out |= {i: ":" for i, y in enumerate(ys) if _TREAT_NONE.search(y.strip())}
    elif x and _RECALL.search(x.strip()):
        out = {i: "--" for i, y in enumerate(ys) if _NO_SKILL.search(y.strip())}
    else:
        out = {}
    return out if len(out) < len(ys) else {}


def not_curves(x: str | None, ys: Sequence[str]) -> tuple[str, ...]:
    """这几列不是「对着横轴画的曲线」：① 对波长画吸光度的表里另放的 Tauc 图数据（光子能量、Tauc 值、带隙，它们有自己的横轴）；
    ② 校准曲线每个分箱的样本数。去掉它们之后至少还有一列，否则一列都不去。"""
    out: tuple[str, ...] = ()
    if x and any(_TAUC.search(y) for y in ys) and not _TAUC_SIDE.search(x):
        out = tuple(y for y in ys if _TAUC_SIDE.search(y))
    elif calibration(x, ys):
        out = tuple(y for y in ys if _BIN_COUNT.search(y.strip()) and not _OBSERVED.search(y))
    return out if len(out) < len(ys) else ()


# --------------------------------------------------------------------------- 列名说自己是一个组
_GROUP_NAME = re.compile(
    r"^(?:control|ctrl|treat(?:ment|ed)|untreated|baseline|reference|wild[\s_-]?type|wt|mutant|sham|mock|placebo|vehicle|pbs|naive|saline)(?![a-z])"
    r"|^(?:对照|处理|实验|模型|空白|假手术|安慰剂)组?",
    re.I,
)


def group_named(col: str) -> bool:
    """这一列的名字说的是一个组（对照、处理、基线、野生型……）：它是一组观测，不是横轴。"""
    return _GROUP_NAME.search(col.strip()) is not None


_LEVEL = re.compile(r"^(?P<n>\d+(?:\.\d+)?)\s*(?P<unit>[A-Za-zµμ%°][^\d]*)")


def zero_level(cols: Sequence[str]) -> bool:
    """每个列名都以「数 + 单位」开头（`0 ng/ml Dox`、`0.5 ng/mL Dox`），单位相同，而且第一列是 0：各列是各剂量 / 各时间点的一组观测，
    第一列是没加药的对照，不是横轴。"""
    found = [_LEVEL.match(c.strip()) for c in cols]
    if len(found) < 2 or not all(found):
        return False
    units = {(m["unit"].split() or [""])[0].lower() for m in found if m}
    return len(units) == 1 and float(found[0]["n"]) == 0 and any(float(m["n"]) for m in found)


#: 以加了 / 没加什么开头（`-drug`、`+Ypt10`），或以浓度 / 剂量加处理名开头（`5 µM EFV`、`250nM GDI-Ypt7 …`）
_SIGNED = re.compile(r"^[-+−–±]\s?[A-Za-z]")
_DOSED = re.compile(
    r"^\d+(?:\.\d+)?\s?(?:[pnuµμm]?M|(?:[pnuµμmk]?g)(?:/(?:[muµμ]?[lL]|kg))?|%)\s+[^\W\d]"
)
_UNTREATED = re.compile(
    r"^(?:uninfected|infected|uninduced|induced|mock|no[\s_-](?:drug|treatment))\b", re.I
)


def _combination_groups(cols: Sequence[str]) -> bool:
    """单独处理和组合同时出现。每个组合成分都要有单独列，每个单独列也要出现在组合中。
    例如 A-1、A-2、B、C、A + B、A + C。后缀只在核对名字时略过，列不合并。
    """
    if sum("+" in c for c in cols) < 2 or not unnamed_axis_free(cols):
        return False
    singles = set()
    mixtures = set()
    for col in cols:
        parts = tuple(part.strip() for part in col.split("+"))
        if not all(
            re.fullmatch(r"[\w.-]+", token) and any(ch.isalpha() for ch in token) for token in parts
        ):
            return False
        if len(parts) == 1:
            singles.add(re.sub(r"[-_]\d+$", "", parts[0]))
        elif len(set(parts)) != len(parts):
            return False
        else:
            mixtures.add(frozenset(parts))
    return len(mixtures) >= 2 and singles == set().union(*mixtures)


def all_conditions(cols: Sequence[str]) -> bool:
    """至少三列，而且**每一个**列名都在说一种处理条件，其中至少两个写明加了什么（`-drug, uninfected, 5 µM EFV, 20 µM EFV`）：
    一列横轴都没有，各列是各条件的一组观测。只要有一列说的不是条件（时间、波长、编号）就不算。"""
    if _combination_groups(cols):
        return True
    treated = [bool(_SIGNED.match(c.strip()) or _DOSED.match(c.strip())) for c in cols]
    return (
        len(cols) >= 3
        and sum(treated) >= 2
        and all(t or group_named(c) or _UNTREATED.match(c.strip()) for t, c in zip(treated, cols))
    )


def _levels(names) -> bool:
    """全是数、又不是从 1 起连着的编号（`24`、`48`、`72`）：是时间点 / 剂量这样的水平。"""
    if not all(re.fullmatch(r"\d+(?:\.\d+)?", n) for n in names):
        return False
    return sorted(float(n) for n in names) != [float(k) for k in range(1, len(names) + 1)]


def level_grid(cols: Sequence[str]) -> bool:
    """每列是「组别 × 水平」的一格，水平是一串数（时间点、剂量）：各列必然是同一个量，量级差多少都一样。"""
    pairs = two_factors(cols)
    return pairs is not None and _levels({b for _, b in pairs})


def two_factors(cols: Sequence[str]) -> tuple[tuple[str, str], ...] | None:
    """每个列名都写成 `条件 | 组别`，或分层表头拼成的 `条件 · 组别`，而且两边恰好配成完整网格 → 逐列的 `(条件, 组别)`；否则 None。
    分层表头的下层是重复编号（`Sham · 1`）或在说横轴 / 坐标（`时间`、`x`）的不算；是别的一串数（`KPWT (hpi) · 24`、`· 48`、`· 72`）算水平。"""
    for sep in ("|", " · "):
        parts = [tuple(p.strip() for p in c.split(sep)) for c in cols]
        if any(len(p) != 2 or not all(p) for p in parts) or len(set(parts)) != len(parts):
            continue
        firsts, seconds = {a for a, _ in parts}, {b for _, b in parts}
        if len(firsts) < 2 or len(seconds) < 2 or len(firsts) * len(seconds) != len(parts):
            continue
        if sep != "|" and any(_NOT_A_GROUP.search(b) for b in seconds) and not _levels(seconds):
            continue
        return tuple((a, b) for a, b in parts)
    return tuple((q, g) for _c, q, g in quantity_groups(cols) or ()) or None


#: 图号（`Supplementary Fig. 6h`、`图 3b`）：说的是数据给哪张图用，不是量
_PANEL_HEAD = re.compile(
    r"^(?:(?:supp\w*\.?|extended data|ed)\s*)?(?:fig(?:ure)?s?\b\.?|panel\b|图)\s*[A-Za-z]?\d*\s*[A-Za-z]?\d*$",
    re.I,
)


def quantity_groups(cols: Sequence[str]) -> tuple[tuple[str, str, str], ...] | None:
    """几个指标各占相邻的几列，每个指标下面都是同样的几个组（`SAM size (μm2) · WT, SAM size (μm2) · KO, CLV3 domain (μm2) · WT, …`）
    → 逐列的 `(列名, 指标, 组名)`；否则 None。每个指标都写了单位、都不是横轴的叫法，组名里至少有一个对照：没有一列会是横轴。"""
    parts = [c.rpartition(" · ") for c in unmarked(cols)]
    if len(parts) < 4 or not all(h and g.strip() for h, _sep, g in parts):
        return None
    heads, names = [h.strip() for h, _s, _g in parts], [g.strip() for _h, _s, g in parts]
    order = list(dict.fromkeys(heads))
    groups = names[: heads.count(order[0])]
    if len(order) < 2 or len(groups) < 2 or len(set(groups)) < len(groups):
        return None
    if any(_NAME_UNIT.search(g) or _STAT_LEAF.search(g) for g in groups):
        return None
    if heads != [h for h in order for _ in groups] or names != groups * len(order):
        return None
    if not any(_COMPARED_TO.match(g) or group_named(g) for g in groups):
        return None
    short = {
        h: " · ".join(t for t in h.split(" · ") if not _PANEL_HEAD.match(t.strip())) or h
        for h in order
    }
    if len(set(short.values())) < len(order):
        short = {h: h for h in order}
    if any(
        not _NAME_UNIT.search(q) or pair_axis(q.rpartition(" · ")[2].strip())
        for q in short.values()
    ):
        return None
    return tuple((c, short[h], g) for c, h, g in zip(cols, heads, names))


#: 分层表头的下层是重复编号、坐标 / 时间，或统计量：不是组别
_NOT_A_GROUP = re.compile(
    r"^\W*(?:[\d.]+|[xyz]|n|p|time|dose|conc\w*|mean|average|avg|median|sd|sem|se|std|min|max|ci)(?![a-z])"
    r"|\d$|^(?:时间|剂量|浓度|均值|平均|标准|中位|最大|最小)",
    re.I,
)


#: 重名列补上的表格列号（`Depth (µm) (B)`）
_COLUMN_MARK = re.compile(r"\s\(([A-Z]{1,3})\)$")
#: 只有一列末尾带大写字母时分不出先后：这几个当单位（牛、开、伏、安、瓦、焦、特斯拉）
_UNIT_LETTERS = frozenset("NKVAWJT")
_NUMBERED_SUBJECT = re.compile(
    r"^(?:animal|mouse|rat|fish|fly|larva|embryo|worm|plant|donor|patient|participant|subject|cell|neuron|动物|小鼠|大鼠|患者|被试|受试者|供体|植株|细胞)[\s_#\-]*\d+$",
    re.I,
)
#: 分层表头的下层在说横轴，不是测量的量
_AXIS_LEAF = re.compile(
    r"^(?:time|t|x|dose|conc\w*|wavelength|wavenumbers?|frequency|distance|depth from|age|ph|时间|剂量|浓度|波长|波数|频率|距离)(?![a-z])",
    re.I,
)


#: 成对的两列里，前一列说的是横轴的量。只在「每两列一组」的名字证据里用：这些量单独出现时也常是测量值，不能放进 `_AXIS_LEAF`
_PAIR_AXIS = re.compile(
    r"^(?:potential|voltage|bias|strain|displacement|chemical shift|binding energy|photon energy|energy|raman shift|2\s*-?\s*(?:theta|θ)|q|angle|temperature"
    r"|电位|电势|电压|应变|位移|化学位移|结合能|拉曼位移|角度|温度)(?![a-z])",
    re.I,
)


def pair_axis(leaf: str) -> bool:
    return bool(_AXIS_LEAF.match(leaf) or _PAIR_AXIS.match(leaf))


def unmarked(cols: Sequence[str]) -> list[str]:
    """去掉重名列补上的列号，留下同样写法的单位（`力 (N)`、`温度 (K)`）。列号按表里的顺序递增，隔开的列数不会少于这里隔开的列数；
    几列写着同一个字母、或字母对不上先后的是单位，一个都不去。"""
    names = [c.strip() for c in cols]
    marks = [(i, m[1]) for i, c in enumerate(names) if (m := _COLUMN_MARK.search(c))]
    at = []
    for i, letters in marks:
        n = 0
        for ch in letters:
            n = n * 26 + ord(ch) - 64
        at.append(n - i)
    if any(b < a for a, b in zip(at, at[1:])) or (at and at[0] < 1):
        return names
    if len(marks) == 1 and marks[0][1] in _UNIT_LETTERS:
        return names
    return [_COLUMN_MARK.sub("", c) for c in names]


def same_leaf(cols: Sequence[str]) -> tuple[str, tuple[str, ...]] | None:
    """两层表头里下层全都相同（`WT · 速度 (µm/s)`、`KO · 速度 (µm/s)`）→ `(下层, 各列的上层)`；有一列没分层、下层不同或上层重名 = None。"""
    parts = [c.rpartition(" · ") for c in unmarked(cols)]
    heads = tuple(h.strip() for h, _sep, _leaf in parts)
    if len(cols) < 2 or not all(heads) or len(set(heads)) != len(heads):
        return None
    leaves = {leaf.strip() for _h, _sep, leaf in parts}
    return (leaves.pop(), heads) if len(leaves) == 1 else None


def numbered_subjects(cols: Sequence[str]) -> bool:
    """至少三列，每一列都是一个编了号的个体（`Animal1`、`小鼠 2`，或上层这样写、下层是同一个量）：同一个条件下的重复，不是几个条件。"""
    found = same_leaf(cols)
    names = found[1] if found else tuple(c.strip() for c in cols)
    return len(names) >= 3 and all(_NUMBERED_SUBJECT.match(n) for n in names)


def subject_panels(cols: Sequence[str]):
    """每个指标一套时钟和同一批有编号的个体。每一套都要有相同顺序的全部个体，量名不能重复。"""
    if len(cols) < 8:
        return ()
    starts = [i for i, c in enumerate(cols) if time_axis(c.rpartition(" · ")[2])]
    if not 2 <= len(starts) <= 4 or starts[0] != 0:
        return ()
    groups = []
    subjects = None
    seen = set()
    for i, stop in zip(starts, [*starts[1:], len(cols)]):
        members = cols[i + 1 : stop]
        found = same_leaf(members)
        if not found or not numbered_subjects(members):
            return ()
        quantity, names = found
        if not quantity or quantity in seen or (subjects is not None and names != subjects):
            return ()
        groups.append((i, quantity, tuple(members)))
        subjects = names
        seen.add(quantity)
    return tuple(groups)


def one_quantity_groups(cols: Sequence[str]) -> bool:
    """至少三列，两层表头的下层是同一个写了单位的量、上层各是一个名字（不是编号、不是编了号的个体）：每列是一组观测。"""
    found = same_leaf(cols)
    if found is None or len(cols) < 3 or numbered_subjects(cols):
        return False
    leaf, heads = found
    if not _NAME_UNIT.search(leaf) or _AXIS_LEAF.match(leaf):
        return False
    return not any(re.search(r"^\W*[\d.]+\W*$", h) for h in heads)


_NTH_ROW = re.compile(r"^(?P<word>[^\W\d][\w .\-]*?)\s*=\s*(?P<n>\d+)$")
#: 不写等号的只认专指重复的词：`Sample 1`、`Day 1` 可能是要比较的对象
_NTH_REPLICATE = re.compile(
    r"^(?P<word>(?:(?:biological|technical|bio|tech)[\s_]+)?rep(?:licate|eat)?s?|(?:生物学|技术)?重复)[\s_.#-]*(?P<n>\d+)$",
    re.I,
)
_COMPARED_TO = re.compile(
    r"^\W*(?:wt|wild[\s\-]?type|controls?|ctrl|ctl|sham|vehicle|placebo|untreated|mock|对照组?|野生型|假手术组?|安慰剂组?)(?![a-z])",
    re.I,
)


def nth_rows(cells: Iterable[str]) -> bool:
    """这一列每格都写着第几个样本（`n = 1`、`n = 2`…，`axon = 1`…，`Replicate 1`、`重复 2`…，从 1 起连着编号，至少两行）：行只是样本，不是横轴。"""
    # 数值通道常有上万行。只要遇到一个反例，这一列就不可能是连续样本编号。
    word = None
    count = 0
    for count, cell in enumerate(cells, 1):
        text = cell.strip()
        match = _NTH_ROW.match(text) or _NTH_REPLICATE.match(text)
        if not match:
            return False
        tag = match["word"].casefold()
        if word is not None and tag != word:
            return False
        word = tag
        try:
            if int(match["n"]) != count:
                return False
        except ValueError:  # 过长的数字串不是样本编号。
            return False
    return count >= 2


def _bare(names: Sequence[str]) -> bool:
    """都是光秃秃的名字：没写单位、不是编号 / 统计量 / 坐标，也不重复。"""
    return len(set(names)) == len(names) and not any(
        _NAME_UNIT.search(n) or _NOT_A_GROUP.search(n) for n in names
    )


def one_heading(cols: Sequence[str]) -> tuple[str, tuple[str, ...]] | None:
    """至少两列，上层是同一个量、下层各是一个组名（`Axons (%) · WT`、`Axons (%) · KO`）→ `(量, 组名)`；下层自己带单位（各是一个量）= None。"""
    parts = [c.rsplit(" · ", 1) for c in cols]
    if len(parts) < 2 or any(len(p) != 2 for p in parts) or len({p[0] for p in parts}) != 1:
        return None
    names = tuple(p[1].strip() for p in parts)
    return (parts[0][0], names) if _bare(names) else None


def headed_groups(cols: Sequence[str]) -> bool:
    """`one_heading`，而且上层写了单位：它说的是量，不是样品名（`Sample A · Stress`、`Sample A · Strain` 不算）。"""
    found = one_heading(cols)
    return found is not None and bool(_NAME_UNIT.search(found[0]))


_STAT_LEAF = re.compile(
    r"^\W*(?:[\d.]+$|(?:[xyz]|n|p|time|mean|average|avg|median|sd|sem|se|std|s\.d|s\.e|min|max|ci)(?![a-z]))"
    r"|^(?:时间|均值|平均|标准|中位|最大|最小)",
    re.I,
)


def sampled_groups(cols: Sequence[str]) -> bool:
    """各行已知只是第几个样本时，各列是不是几组：不重复、没写单位的名字（同一个量下面的组名也行，`pH6.8` 这样以数字结尾的也算），没有一列是统计量或坐标。"""
    parts = [c.rsplit(" · ", 1) for c in cols]
    heads = {p[0] for p in parts if len(p) == 2}
    if len(cols) < 2 or len({len(p) for p in parts}) != 1 or len(heads) > 1:
        return False
    names = [p[-1].strip() for p in parts]
    return len(set(names)) == len(names) and not any(
        _NAME_UNIT.search(n) or _STAT_LEAF.search(n) for n in names
    )


_GROUP_HEADING = re.compile(
    r"^(?:(?:treatment|study|experimental)[\s_]*)?(?:groups?|grp|arm)(?:[\s_]*(?:id|no\.?|code))?$"
    r"|^(?:组别|分组|组|处理组)(?:编码|编号)?$",
    re.I,
)


def group_heading(col: str) -> bool:
    """列名整个就是「组别」（`Group`、`Treatment group`、`组别`）：里面的 1 / 2 / 3 是组的编码，不是数值。"""
    return _GROUP_HEADING.match(col.strip()) is not None


def comparison_factor(col: str) -> bool:
    """写明组别、处理或基因型的类别名。"""
    return group_heading(col) or col.strip().casefold() in {
        "genotype",
        "treatment",
        "condition",
        "基因型",
        "处理",
        "实验条件",
    }


def plot_position(col: str) -> bool:
    """作图位置的简写。带物理单位的位置列不在内。"""
    return bool(re.fullmatch(r"(?:pos[_ ]?[xy]|[xy][ _]?pos)", col.strip(), re.I))


def analyte_factor(col: str) -> bool:
    """样本类别或实验条件。只匹配完整名称，排除 Conditioning time、Treatment intensity 等。"""
    return comparison_factor(col) or bool(
        re.fullmatch(
            r"(?:sample|specimen)[ _-]*(?:type|group)"
            r"|(?:experimental|treatment|exposure)[ _-]+condition"
            r"|trt|(?:pre[ _-]?)?conditioning|(?:样本|样品)(?:类型|组别)|预处理|处理条件",
            col.strip(),
            re.I,
        )
    )


def analyte_heading(col: str) -> bool:
    """各行注明测了哪种物质。没有把任意第二个类别（批次、地点等）当成被测物。"""
    return bool(
        re.fullmatch(
            r"(?:analyte|compound|metabolite|biomarker|element)(?:[ _-]*name)?"
            r"|(?:分析物|待测物|化合物|代谢物|生物标志物|元素)(?:名称)?",
            col.strip(),
            re.I,
        )
    )


def analyte_reading(col: str) -> bool:
    """列名明确说是读数，或以质量 / 物质的量每体积为单位。未知的数值列不猜。"""
    # 不接受括号内的任意说明（如 Value (SEM)、Value (dose)）。
    unit = r"(?:[fpnuµμmcdk]?(?:g|mol|l|m)|a\.?u\.?|ppm|ppb|cps)"
    units = rf"(?:{unit}(?:\s*(?:/|_|per)\s*{unit})?|(?:wt\.?\s*)?%)"
    return bool(
        re.fullmatch(
            r"(?:amount|abundance|signal|intensity|measurement|value|concentration|含量|浓度|强度|读数|测量值)"
            rf"(?:\s*(?:\({units}\)|\[{units}\]))?"
            r"|[fpnuµμm]?(?:g|mol)\s*(?:/|_|per)\s*[nuµμmdc]?l",
            col.strip(),
            re.I,
        )
    )


def grade_heading(col: str) -> bool:
    """列名明说是等级。连续的分数（score）不算。"""
    return re.search(r"(?:^|[\s_])(?:grade|grading)$|(?:分级|等级)$", col.strip(), re.I) is not None


def compared_pair(cols: Sequence[str]) -> bool:
    """只有两列，第一列明说是对照（`WT | KO`、`Control | Drug`），两列都没写单位：两组观测，不是一列随另一列变。"""
    return (
        len(cols) == 2
        and bool(_COMPARED_TO.match(cols[0].strip()))
        and _bare([c.strip() for c in cols])
    )


def quantity_pair(cols: Sequence[str]) -> bool:
    """两列，下层是同一个写了单位的量、上层是两个名字、其中一个是对照（`Control · Recoil velocity (µm/s)`、`Ablated · Recoil velocity (µm/s)`）：
    两组观测，不是一列随另一列变。没有对照的（两种方法各测一次）不算。"""
    found = same_leaf(cols)
    if found is None or len(cols) != 2 or not _NAME_UNIT.search(found[0]) or pair_axis(found[0]):
        return False
    return any(_COMPARED_TO.match(h) or group_named(h) for h in found[1])


def outer_blocks(cols: Sequence[str]) -> tuple[tuple[str, ...], ...] | None:
    """三层以上的表头、最外层不止一个名字（`accuracy · color · cong`……、`rt · color · cong`……）→ 按最外层分开的几块列；否则 None。
    最外层可能是几个不同的量，名字证明不了能共用一根轴。每块至少两列、各自相邻。"""
    parts = [[p.strip() for p in c.split(" · ")] for c in cols]
    if not parts or min(map(len, parts)) < 3 or not all(map(all, parts)):
        return None
    out, last = {}, None
    for p, c in zip(parts, cols):
        if p[0] in out and p[0] != last:
            return None
        out.setdefault(p[0], []).append(c)
        last = p[0]
    blocks = tuple(tuple(b) for b in out.values())
    return blocks if len(blocks) > 1 and min(map(len, blocks)) > 1 else None


def unnamed_axis_free(cols: Sequence[str]) -> bool:
    """至少三列，名字里看不出横轴：第一列不叫时间、波长、`x` 这类名字，没有一列是统计量，写了单位的各列单位都一样。只是名字这一半的证据，
    数值像不像同一种量、第一列有没有排序由调用方看（`groups_reading`）。"""
    names = [c.rpartition(" · ")[2].strip() or c for c in cols]
    return (
        len(cols) >= 3
        and not any(pair_axis(n) or _STAT_LEAF.search(n) for n in names)
        and len(told_units(names)) <= 1
    )


_COUNT_OR_P = re.compile(r"^(?:n\s*\(.*\)|p[\s_.\-]*val(?:ue)?s?\W*|p[\s_.\-]*adj)$", re.I)


def count_or_p(col: str) -> bool:
    """样本量或 P 值列（`n(cells)`、`P value*`）：统计附带的数，不是测量值。"""
    return _COUNT_OR_P.match(col.strip()) is not None


def report_header(columns: Sequence[str]) -> str | None:
    """检验报告的完整列序。单有 groups、P 值或方法名，不足以区分原始实验和统计输出。"""
    if not 3 <= len(columns) <= 5:
        return None
    names = [re.sub(r"[ ._-]+", "", c.casefold()) for c in columns]
    if (
        len(names) == 3
        and names[0] in ("col1", "treatment", "treatments")
        and names[2] == "groups"
        and not count_or_p(columns[1])
    ):
        return "letters"
    if names == ["response", "method", "marginal", "conditional"]:
        return "model"
    if (
        len(names) == 5
        and names[0] in ("independclaim", "independenceclaim")
        and names[1:] == ["testtype", "df", "critvalue", "pvalue"]
    ):
        return "claims"
    return None


def common_leaf(cols: Sequence[str]) -> str | None:
    """各列两层表头的下层全都相同 → 那个下层（上层重名也行）；否则 None。"""
    parts = [c.rpartition(" · ") for c in unmarked(cols)]
    leaves = {leaf.strip() for _h, _sep, leaf in parts}
    return leaves.pop() if parts and all(h for h, _s, _l in parts) and len(leaves) == 1 else None


def named_segments(cols: Sequence[str]) -> tuple[tuple[str, str, str], ...] | None:
    """一块表里左右并排放着几个条件，每个条件自己带一列横轴、后面跟着编了号的个体（`A · 时间, Animal1 · 深度, …, B · 时间, Animal1 · 深度, …`）
    → 逐列的 `(横轴列, 数值列, 条件名)`；否则 None。各条件的横轴同名、测量同名，条件不重名，每个条件至少三个个体。"""
    leaf_of = [c.rpartition(" · ")[2].strip() for c in unmarked(cols)]
    starts = [i for i, leaf in enumerate(leaf_of) if _AXIS_LEAF.match(leaf)]
    if len(starts) < 2 or starts[0] != 0:
        return None
    axes = same_leaf([cols[i] for i in starts])
    if axes is None:
        return None
    out = []
    for name, i, j in zip(axes[1], starts, [*starts[1:], len(cols)]):
        members = cols[i + 1 : j]
        if not numbered_subjects(members) or same_leaf(members) is None:
            return None
        out += [(cols[i], c, name) for c in members]
    return tuple(out) if common_leaf([c for _x, c, _n in out]) else None


def columns_are_groups(cols: Sequence[str]) -> bool:
    """列名本身就证明了每列是一组观测：全是处理条件、同一个量的各组，或「条件 | 组别」的完整网格。"""
    return all_conditions(cols) or one_quantity_groups(cols) or two_factors(cols) is not None


def repeated_axis(cols: Sequence[str]) -> str | None:
    """同一个横轴名在表头里重复写了几次（读表时加了列标：`化学位移 (ppm) (A)`、`化学位移 (ppm) (C)`）→ 那个名字；否则 None。"""
    names = set(unmarked(cols))
    return (
        next(iter(names)) if len(cols) > 1 and len(names) == 1 and pair_axis(min(names)) else None
    )


_CODED_GROUP = re.compile(r"(?<![\w.])(\d+)\s*[:：=]\s*[^\W\d]")


def coded_levels(col: str) -> frozenset[int]:
    """列名里写明了各个编码代表哪一组（`Group (0:placebo 1:L-Dopa)`）→ 那些编码；没写 = 空集。"""
    found = [int(m.group(1)) for m in _CODED_GROUP.finditer(col)]
    return frozenset(found) if len(found) >= 2 and len(set(found)) == len(found) else frozenset()


_LONGITUDE = re.compile(r"(?<![a-z])(?:lon|long|longitude)(?![a-z])|经度", re.I)
_LATITUDE = re.compile(r"(?<![a-z])(?:lat|latitude)(?![a-z])|纬度", re.I)


def map_points(x: str | None, y: str) -> bool:
    """横轴是经度、纵轴是纬度：画的是位置，不是两个量的关系。"""
    return bool(x and _LONGITUDE.search(x) and _LATITUDE.search(y))


def repeated_names(cols: Sequence[str]) -> tuple[tuple[str, str], ...] | None:
    """同一个列名在表头里连着写了几次（读表时加了列标：`Day 0 (E)`、`Day 0 (F)`、`Day 0 (G)`）→ `((列, 名字), …)`：同名的几列是同一个条件的重复。
    每一列都带列标、每个名字至少连着两列、不隔开再出现，才算；名字说的是横轴的不算（`时间 (A)`、`时间 (C)` 是几条曲线各自的横轴）。"""
    names = unmarked(cols)
    if any(n == c.strip() or not n or pair_axis(n) for n, c in zip(names, cols)):
        return None
    runs = [n for i, n in enumerate(names) if i == 0 or n != names[i - 1]]
    if len(set(runs)) != len(runs) or any(names.count(n) < 2 for n in runs):
        return None
    return tuple(zip(cols, names))


_NTH = re.compile(r"^(?P<name>.+) · n\s*=\s*(?P<n>\d+)$", re.I)


def nth_subjects(cols: Sequence[str]) -> tuple[tuple[str, str], ...] | None:
    """表头最下层写着第几个个体（`WT · n = 1`、`WT · n = 2`…，每个条件从 1 起连着编号）→ `((列, 条件), …)`；否则 None。"""
    out: list[tuple[str, str]] = []
    seen: dict[str, int] = {}
    for c in cols:
        m = _NTH.match(c.strip())
        if m is None or int(m["n"]) != seen.get(m["name"], 0) + 1:
            return None
        if out and out[-1][1] != m["name"] and m["name"] in seen:
            return None
        seen[m["name"]] = int(m["n"])
        out.append((c, m["name"]))
    return tuple(out) if out and min(seen.values()) >= 2 else None


_COUNT_OF = re.compile(r"^(?:#|no\.?|num|number|count)\s*of\s", re.I)


def count_of(col: str) -> bool:
    """列名在说「有几个……」（`# of Wingbeats`）：表里另有测量值时，不先画它。"""
    return bool(_COUNT_OF.match(col.strip()))


_REPEAT_COLUMN = re.compile(r"^(?:n|r|rep|replicate|repeat|重复)[\s_.\-#]*(\d+)$", re.I)


def repeat_columns(cols: Sequence[str]) -> bool:
    """至少三列，名字只有「第几次重复」（`n_1`、`n_2`…，序号从 1 起连续）。"""
    found = [_REPEAT_COLUMN.match(c.strip()) for c in cols]
    return (
        len(cols) >= 3 and all(found) and [int(m[1]) for m in found] == [*range(1, len(cols) + 1)]
    )


def diffraction_scans(xs: Sequence[str], ys: Sequence[str]) -> bool:
    """各样品分别给出衍射角与强度。不能由一个角度列推出其余各列的测量类型。"""
    angles, intensities = same_leaf(xs), same_leaf(ys)
    return bool(
        angles
        and intensities
        and angles[1] == intensities[1]
        and re.fullmatch(
            r"2\s*-?\s*(?:theta|θ)(?:\s*[(（\[]?(?:deg(?:rees?)?|°|度)[)）\]]?)?", angles[0], re.I
        )
        and re.fullmatch(
            r"(?:intensity|counts?|强度|衍射强度|计数)(?:\s*[(（\[][^)）\]]+[)）\]])?",
            intensities[0],
            re.I,
        )
    )


def difference_index(name: str) -> bool:
    """归一化差值型光谱指数。列名和取值都要核对，普通序号或任意无量纲量不算。"""
    return bool(
        re.fullmatch(
            r"ND(?:VI|WI|MI|RE|BI|SI)|normalized difference(?: [a-z ]+)? index|归一化差(?:值|异)?.*指数",
            name,
            re.I,
        )
    )


def temperature_reference(axis: str, level: str) -> bool:
    """室温有自己的标签。只有横轴也明确写着温度，才把 RT 识别为室温。"""
    return bool(
        re.fullmatch(r"rt|room temperature|ambient(?: temperature)?|常温|室温", level, re.I)
        and re.search(r"(?:\btemp(?:erature)?\b|温度|\b(?:pre)?treatment\s+t\b)", axis, re.I)
    )


def prediction_pairs(cols: Sequence[str], level: str) -> bool:
    """先写两种实际去向，再按同样顺序写出几对预测。文字水平要能对应到其中一种去向。"""
    if len(cols) not in (4, 6, 8) or any(not c.strip() for c in cols[:2]):
        return False
    targets = [c.split()[-1].casefold() for c in cols[:2]]
    if level.casefold() not in targets or len(set(targets)) != 2:
        return False
    pattern = re.compile(
        r"(?:(.+)[ _-])?([a-z]+)[ _-](?:prediction|predicted|forecast)(?:_\d+)?", re.I
    )
    for a, b in zip(cols[2::2], cols[3::2]):
        left, right = pattern.fullmatch(a), pattern.fullmatch(b)
        if not left or not right or left[1] != right[1]:
            return False
        if [left[2].casefold(), right[2].casefold()] != targets:
            return False
    return True


def response_counts(cols: Sequence[str]) -> bool:
    """每列各是一种反应的次数，不能只因为列名里有一个 n 就当成计数。"""
    return all(
        re.fullmatch(r"(?:number|nr\.?|count)[\s_\-]+[^\W\d_][\w \-]*|.+(?:次数|次數)", c, re.I)
        for c in cols
    )


def numbered_measures(cols: Sequence[str]) -> bool:
    """同名的一系列参数，从 1 起连续编号。不能据此把它们当成同一个量的重复测量。"""
    if len(cols) < 2:
        return False
    first = re.fullmatch(r"([^\W\d_][^\d]*)1", cols[0])
    return bool(first and all(c == f"{first[1]}{i}" for i, c in enumerate(cols, 1)))


def channel_index_name(cols: Sequence[str]) -> str | None:
    """同一个量的连续编号通道，末列明确写了这个量的合计。仅提出序号轴，能否采用还要逐行核对。"""
    if not 3 <= len(cols) <= 6 or any(len(c) > 160 for c in cols):
        return None
    *parts, total = (" ".join(c.split()) for c in cols)
    chinese = re.fullmatch(r"(?:总|合计)(光强|信号|功率|电流|振幅|强度)", total)
    if chinese:
        if all(c.replace(" ", "") == f"通道{i}{chinese[1]}" for i, c in enumerate(parts, 1)):
            return "观测序号"
        return None
    combined = re.fullmatch(r"(?:total|sum of) (.+?)(?: \(inset\))?", total, re.I)
    if not combined or not re.search(
        r"\b(signal|intensity|power|current|amplitude|flux|counts?)$", combined[1], re.I
    ):
        return None
    quantity = combined[1].casefold() + " "
    labels = set()
    for i, part in enumerate(parts, 1):
        name = part.casefold()
        if not name.startswith(quantity):
            return None
        m = re.fullmatch(
            r"((?:on|from|at) [a-z]+|channel|ch|sensor|probe|detector)[ _-]*([1-9])",
            name[len(quantity) :],
        )
        if not m or m[2] != str(i):
            return None
        labels.add(m[1])
    return "Observation index" if len(labels) == 1 else None


def replicate_blocks(cols: Sequence[str]) -> bool:
    """至少两组、有重复后缀的样本编号（A_D1_R1、A_D1_R4…）。上层表头若存在，也必须与批次一一对应。
    允许缺号，只排除自动拿首尾两个样本做回归。不按序号配对，不补样本。
    """
    batches: dict[str, str] = {}
    members: dict[str, set[int]] = {}
    for col in cols:
        label, _, leaf = col.rpartition(" · ")
        prefix, _, number = leaf.rpartition("_")
        found = _REPEAT_COLUMN.fullmatch(number)
        if not prefix or not found or len(found[1]) > 5:
            return False
        if batches.setdefault(prefix, label) != label:
            return False
        index = int(found[1])
        used = members.setdefault(prefix, set())
        if index < 1 or index in used:
            return False
        used.add(index)
    levels = set(batches.values())
    return (
        len(members) >= 2
        and (levels == {""} or ("" not in levels and len(levels) == len(batches)))
        and all(len(ids) >= 2 for ids in members.values())
    )


def named_pairs(cols: Sequence[str]) -> tuple[str, ...] | None:
    """两层表头写明了每两列是一组 x / y（`A · 波数, A · 吸光度, B · 波数, B · 吸光度`）→ 各组的名字；否则 None。
    每一组的两列上层相同，各组的横轴下层相同且说的是横轴，纵轴下层相同，各组不重名。"""
    if len(cols) < 4 or len(cols) % 2:
        return None
    xs, ys = same_leaf(cols[0::2]), same_leaf(cols[1::2])
    if xs is None and (repeated_axis(cols[0::2]) is not None):
        names = tuple(unmarked(cols[1::2]))
        told = len(set(names)) == len(names) and not any(pair_axis(n) for n in names)
        return names if told else None
    if xs is None or ys is None or xs[1] != ys[1] or not pair_axis(xs[0]):
        return None
    return None if _AXIS_LEAF.match(ys[0]) else xs[1]


#: 同一个量在两个条件下各测一次时，列名里分开两列的那一对词（各自归到「先 / 后」）
_FIRST_WORDS = frozenset(
    "before pre baseline initial 前 之前 术前 治疗前 用药前 给药前 干预前 训练前".split()
)
_THEN_WORDS = frozenset(
    "after post followup endpoint final 后 之后 术后 治疗后 用药后 给药后 干预后 训练后".split()
)
_DAY_WORD = re.compile(r"(day|week|month|visit|session|d|w)\s*\d+", re.I)
_NAME_UNIT = re.compile(r"[)\]）】]\s*$")  # 以括号收尾：写着单位或说明


def paired_leaves(cols: Sequence[str]) -> bool:
    """每两列上层同名、下层各是同样的两个名字（`smooth · s, smooth · fMT, rough · s, rough · fMT`），而且下层不是组名、统计量、编号，
    也不是同一个量先后测的两次：可能是各组自带一列横轴，名字本身证明不了，要不要这样画由调用方看数值。"""
    if len(cols) < 4 or len(cols) % 2:
        return False
    a, b = same_leaf(cols[0::2]), same_leaf(cols[1::2])
    if a is None or b is None or a[1] != b[1] or a[0] == b[0]:
        return False
    leaves = (a[0], b[0])
    return not _condition_pair(*leaves) and not any(
        _STAT_LEAF.match(n)
        and not pair_axis(n)
        or _COMPARED_TO.match(n)
        or group_named(n)
        or re.search(r"\d$", n)
        for n in leaves
    )


def told_units(names: Sequence[str]) -> set[str]:
    """各列名末尾括号里写的是什么（`Length (mm)`、`Mass (g)` → `{mm, g}`）；写法不同就算不同的单位。"""
    found = (re.search(r"[(\[（【]([^()\[\]（）【】]*)[)\]）】]\s*$", n) for n in names)
    return {m[1].strip() for m in found if m}


def visit_times(names: Sequence[str]) -> bool:
    """同一量名下标出了两个递增的取样时间，单位和计时起点也要相同。"""
    if len(names) != 2:
        return False
    # S / mS 是电导，H 是电感。只放宽时间起点缩写、完整英语单词的大小写。
    pattern = r"(\d{1,6}(?:\.\d{1,6})?)\s*(ms|s|min|h|hr|(?i:hours?|days?)|[hd]\s*(?i:apf|pf|pi))"
    a, b = (re.fullmatch(pattern, v.strip()) for v in names)
    return bool(
        a
        and b
        and a[2].casefold().replace(" ", "") == b[2].casefold().replace(" ", "")
        and float(a[1]) < float(b[1])
    )


def numbered_visits(a: str, b: str) -> bool:
    """前后两个时点都写着数字，不能只凭编号或同为 PRE 就猜前后。"""
    visits = [re.fullmatch(r"(pre|post)\d{1,5}", v, re.I) for v in (a, b)]
    return {m[1].lower() for m in visits if m} == {"pre", "post"}


def _condition_pair(a: str, b: str) -> bool:
    x, y = a.casefold().replace("-", ""), b.casefold().replace("-", "")
    if numbered_visits(a, b):
        return True
    if {x, y} == {"past", "current"}:
        return True
    if {x, y} & _FIRST_WORDS and {x, y} & _THEN_WORDS:
        return True
    p, q = _DAY_WORD.fullmatch(a), _DAY_WORD.fullmatch(b)
    return p is not None and q is not None and p[1].lower() == q[1].lower()


def condition_levels(cols: Sequence[str]) -> tuple[tuple[str, ...], str] | None:
    """可分开比较的条件。编号系列须明说负荷、访视或时点，条件按原列的递增顺序。"""
    if len(cols) == 2:
        before, after = cols
        if (
            before.startswith("前")
            and after.startswith("后")
            and before[1:] == after[1:]
            and before[1:].strip()
        ):
            return ("前", "后"), before[1:].strip()
        return two_conditions(cols)
    found = [
        re.fullmatch(r"(load|visit|session|day|week|负荷|访视|时点)[ _-]*(\d+)", c.strip(), re.I)
        for c in cols
    ]
    if len(cols) < 3 or not all(found) or len({m[1].casefold() for m in found}) != 1:
        return None
    if any(len(m[2]) > 6 for m in found):
        return None
    levels = [int(m[2]) for m in found]
    return (tuple(cols), "") if levels == sorted(set(levels)) else None


def change_heading(name: str, metric: str) -> bool:
    """变化量明确点名同一指标。"""
    found = re.fullmatch(r"(?:[△Δ∆]|delta|change)[ _-]*(.+)", name.strip(), re.I)
    return bool(found and found[1].strip().casefold() == metric.strip().casefold())


def two_conditions(cols: Sequence[str]) -> tuple[tuple[str, str], str] | None:
    """两列是同一个量的两个条件吗 → `((条件一, 条件二), 量名)`；名字证明不了 = None。只认两种写法：
    ① 两层表头，上一层是同一个带单位的量（`Movement (cm) · CD`、`Movement (cm) · TD`），下一层是条件名（不是数字、不是带单位的另一个量）；
    ② 列名只差一个词，而且那一对词说的是先后（`score_pre` / `score_post`、`Day 1` / `Day 8`）。"""
    if len(cols) != 2 or cols[0] == cols[1]:
        return None
    heads = [c.rpartition(" · ") for c in cols]
    if heads[0][0] and heads[0][0] == heads[1][0]:
        a, b = heads[0][2].strip(), heads[1][2].strip()
        named = _NAME_UNIT.search(heads[0][0]) or _condition_pair(a, b)
        plain = not any(_NOT_A_GROUP.search(t) or _NAME_UNIT.search(t) for t in (a, b))
        return ((a, b), heads[0][0].strip()) if named and plain else None
    if all(_DAY_WORD.fullmatch(c.strip()) for c in cols):
        a, b = cols[0].strip(), cols[1].strip()
        return ((a, b), "") if _condition_pair(a, b) else None
    parts = [re.split(r"([\s_]+)", c.strip()) for c in cols]
    if len(parts[0]) != len(parts[1]):
        return None
    differ = [i for i, (p, q) in enumerate(zip(*parts)) if p != q]
    if len(differ) != 1:
        return None
    k = differ[0]
    a, b = parts[0][k], parts[1][k]
    if not _condition_pair(a, b):
        return None
    left = "".join(parts[0][:k]).rstrip(" _")
    right = "".join(parts[0][k + 1 :]).lstrip(" _")
    joint = parts[0][1] if len(parts[0]) > 1 else ""
    return (a, b), f"{left}{joint}{right}" if left and right else left or right


_SUBJECT = re.compile(
    r"^(?P<who>subject|subj|patient|participant|volunteer|animal|mouse|rat|donor|受试者|被试|患者|病人|志愿者|个体|动物|小鼠|大鼠|供体)[\s_\-#]*(?P<n>\d{1,4})$",
    re.I,
)


def subjects(cols: Sequence[str]) -> bool:
    """这几列（至少四列）是同一批对象的编号（`Subject 01`、`Subject 02`……）：每列是一个对象自己的轨迹。"""
    found = [_SUBJECT.match(c.strip()) for c in cols]
    if len(found) < 4 or not all(found):
        return False
    return len({m["who"].lower() for m in found}) == 1 and len({int(m["n"]) for m in found}) == len(
        found
    )


_PROFILE_AXIS = re.compile(
    r"^(?:(?:relative\s+)?(?:position|distance|time|depth)(?![a-z])|(?:相对)?(?:位置|距离|时间|深度))",
    re.I,
)


def subject_measures(cols: Sequence[str]) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """共享位置列。表头的上层按个体排列，每个个体下面都以相同顺序列出同一套带单位的量。"""
    if len(cols) < 9 or not _PROFILE_AXIS.match(cols[0]) or not _NAME_UNIT.search(cols[0]):
        return ()
    parts = [c.partition(" · ") for c in cols[1:]]
    names = list(dict.fromkeys(h for h, _, _ in parts))
    if not subjects(names):
        return ()
    labels = [leaf for h, _, leaf in parts if h == names[0]]
    if not 2 <= len(labels) <= 3 or len(set(labels)) != len(labels):
        return ()
    if any(
        not _NAME_UNIT.search(c)
        or _STAT_LEAF.search(c)
        or _PROFILE_AXIS.match(c)
        or " · " in c
        or re.search(r"\b(?:standard|error|sd|sem|ci)\b|标准差|标准误|误差", c, re.I)
        for c in labels
    ):
        return ()
    if list(cols[1:]) != [f"{h} · {y}" for h in names for y in labels]:
        return ()
    return tuple((y, tuple(cols[i :: len(labels)])) for i, y in enumerate(labels, 1))


_TOTAL_ERROR = re.compile(
    r"^(?:total|sum|overall)[\s_]*(?:sd|sem|se|std|error)$|^(?:合计|总计|总和|总量)[\s_]*(?:标准差|标准误|误差|sd|sem)$",
    re.I,
)


def total_error(col: str) -> bool:
    """各部分合计的误差（`Total_SD`）：画在堆叠柱的顶上。"""
    return _TOTAL_ERROR.search(col.strip()) is not None


#: 名字里的统计量（`Mean_Ra`、`P95 Ra`）；`p1`、`p2`、`p3` 只是编号，不是分位数
_STATISTIC = re.compile(
    r"(?<![a-z])(mean|average|avg|median|mode|min|max|minimum|maximum|range|iqr|rms|p(?:5|10|20|25|50|75|80|90|95|97|98|99)|q[1-4]|\d{1,2}th)(?![a-z])"
    r"|(平均|均值|中位|最大|最小|分位)",
    re.I,
)
#: 说明「这是整体的一个部分」的词；几列要用同一个词
_PART = re.compile(
    r"(?<![a-z])(phase|layer|component|constituent|compartment|fraction|portion|part|segment)s?(?![a-z])"
    r"|(组分|成分|部分|物相|相(?![对关似比位应])|层|段)",
    re.I,
)
#: 可以相加的量；部分的名字里除了编号、单位和这些词，不能再有别的共同的词（`Layer 1 roughness` 加不起来）
_ADDITIVE = re.compile(
    r"^(?:mean|average|avg|平均|均值|thickness|mass|weight|volume|area|amount|content|length|height|count|counts|number|duration|time|厚度?|质量|重量|体积|面积|含量|长度|用量|数量|时长)$",
    re.I,
)


def mixed_statistics(names: Sequence[str]) -> bool:
    """几列是同一批数据的不同统计量（均值、中位数、P95）：加起来没有意义。各列都写着同一个统计量（`Mean A`、`Mean B`）不算。"""
    said = {m[0].casefold() if (m := _STATISTIC.search(n.replace("_", " "))) else "" for n in names}
    return len(said) > 1


def several_statistics(names: Sequence[str]) -> bool:
    """名字里至少写着两种不同的统计量（`Mean`、`Median`、`P95`）。`Q1`–`Q4` 也可能是四个季度，不算。"""
    said = {m[0].casefold() for n in names if (m := _STATISTIC.search(n.replace("_", " ")))}
    return len({w for w in said if not re.fullmatch(r"q[1-4]", w)}) > 1


def additive_parts(names: Sequence[str], units: Sequence[str]) -> bool:
    """几列的名字说明它们是同一个整体的几个部分（`Phase A / B / C`、`Layer_A_nm / Layer_B_nm`）。同单位、表里有 `Total_SD` 都不算证据。
    `units` 是认得的单位写法。名字说不清 = False。"""
    if len(names) < 2 or mixed_statistics(names):
        return False
    words = [
        m[0].casefold().rstrip("s") if (m := _PART.search(n.replace("_", " "))) else None
        for n in names
    ]
    if None in words or len(set(words)) != 1:
        return False
    split = [
        [t for t in re.split(r"[\s_\-./()（）\[\]]+", _PART.sub(" ", n.replace("_", " "))) if t]
        for n in names
    ]
    shared = set(split[0]).intersection(*split[1:])
    if any(t not in units and t not in "%‰" and not _ADDITIVE.match(t) for t in shared):
        return False
    return all(set(t) - shared for t in split)


_PHASOR = re.compile(
    r"phasor|(?<![a-z])flim(?![a-z])|fluorescence[\s_-]*lifetime|相量|荧光寿命", re.I
)


def phasor(x: str | None, y: str, names: Sequence[str | None]) -> bool:
    """荧光寿命的相量图：横轴就叫 `G`、纵轴就叫 `S`，**而且**列名、工作表名或文件名（`names`）写明了是相量 / 荧光寿命。
    两个字母也可能是增长与存活评分，单凭它们不认。取值在 0–1 里由调用方核。"""
    if x != "G" or y != "S":
        return False
    return any(n and _PHASOR.search(n.replace("_", " ")) for n in names)


_TIME_AXIS = re.compile(
    r"(?<![a-z])(?:time|days?|weeks?|months?|years?|hours?|hrs?|elapsed|follow[\s_-]*up)(?![a-z])"
    r"|时间|随访|小时|[天周月年]数|^[天周月年]$|[(（]\s*[天周月年时]\s*[)）]",
    re.I,
)
# `survivin` 是一种蛋白，不是生存
_SURVIVAL = re.compile(r"surviv(?!in)|生存|存活", re.I)


def time_axis(x: str) -> bool:
    """横轴名在说时间（天 / 周 / 月 / 年 / 时 / elapsed / follow-up）。"""
    return _TIME_AXIS.search(x) is not None


# 只用于随访的时间列名：单凭它就认逐个体记录是生存记录
_FOLLOW_UP = re.compile(r"days?[\s_-]*elapsed|follow[\s_-]*up|随访|存活天数|生存天数", re.I)


def follow_up_axis(x: str) -> bool:
    return _FOLLOW_UP.search(x) is not None


def survival_named(names: Sequence[str | None]) -> bool:
    """列名 / 工作表名 / 文件名里有一个写着生存、存活。"""
    return any(_SURVIVAL.search(n) for n in names if n)


_LIFETIME = re.compile(r"life[\s_-]*spans?(?![a-z])|kaplan|寿命", re.I)


def lifetime_named(names: Sequence[str | None]) -> bool:
    """写着生存、存活或寿命：逐个个体记录的生存表要有这样的文字才直接画成生存曲线。"""
    names = [n for n in names if n]
    return survival_named(names) or any(_LIFETIME.search(n) for n in names)


# --------------------------------------------------------------------------- 分峰拟合（原始数据、背景、包络线、各个峰都在表里）
_PF_RAW = re.compile(
    r"^(?:raw|measured|experimental|exp|observed|counts?|cps|intensity)(?![a-z])|^(?:原始|实测|实验)",
    re.I,
)
_PF_BACKGROUND = re.compile(
    r"^(?:background|bkgd?|bg|baseline|backgnd)(?![a-z])|^(?:背景|背底|基线)", re.I
)
_PF_ENVELOPE = re.compile(
    r"envelope|^(?:cumulative|total|sum|overall)[\s_]*(?:fit|peak)|^fit(?:ted|ting)?(?:[\s_]*(?:sum|curve|counts|intensity))?$|包络|^(?:总)?拟合(?:曲线)?$",
    re.I,
)
_PF_RESIDUAL = re.compile(r"^resid|残差", re.I)


def peak_columns(cols: Sequence[str]) -> tuple[str, str, str, tuple[str, ...]] | None:
    """`(原始, 背景, 包络线, (各个峰…))`；认不准 = None。原始、背景、包络线要各恰好一列，残差不算峰，其余的列都当峰（至少一个）。"""
    rest = [c for c in cols if not _PF_RESIDUAL.search(c.strip())]
    found = []
    for pattern in (_PF_ENVELOPE, _PF_BACKGROUND, _PF_RAW):
        mine = [c for c in rest if pattern.search(c.strip())]
        if len(mine) != 1:
            return None
        found.append(mine[0])
        rest.remove(mine[0])
    return (found[2], found[1], found[0], tuple(rest)) if rest else None


#: 包络线与「背景 + 各峰」对得上的容差，和两种读法的误差至少要差多少倍才分得清
PEAK_FIT_TOL = 0.02
PEAK_FIT_APART = 5.0


def peak_relation(
    background: Sequence[float], envelope: Sequence[float], peaks: Sequence[Sequence[float]]
) -> str | None:
    """各峰的列里含不含背景，由包络线来证：`relative` = 包络 ≈ 背景 + Σ峰；`absolute` = 包络 ≈ 背景 + Σ(峰 − 背景)；都对不上或分不清 = None。
    误差取各点绝对差的中位数，相对包络线高出背景的最大高度。"""
    height = max((e - b for e, b in zip(envelope, background)), default=0.0)
    if height <= 0:
        return None
    rows = list(zip(background, envelope, *peaks))
    near = [r for r in rows if r[1] - r[0] > 0.05 * height]  # 峰脚以外两种读法都接近背景，分不出来
    if len(near) < 5:
        return None
    relative = statistics.median(abs(b + sum(p) - e) for b, e, *p in near) / height
    absolute = statistics.median(abs(b + sum(v - b for v in p) - e) for b, e, *p in near) / height
    best, other = sorted((relative, absolute))
    if best > PEAK_FIT_TOL or other < PEAK_FIT_APART * max(best, 1e-9):
        return None
    return "relative" if relative < absolute else "absolute"


# --------------------------------------------------------------------------- 森林图（估计值 + 现成的置信区间）
_CI = re.compile(r"(?<![a-z])ci(?![a-z])|confidence|credible|(?<![a-z])[lu]cl(?![a-z])|置信", re.I)
_LOW = re.compile(r"(?<![a-z])(?:low|lower|lo|lcl|ll|min)(?![a-z])|下限|下界", re.I)
_HIGH = re.compile(r"(?<![a-z])(?:high|upper|hi|ucl|ul|max)(?![a-z])|上限|上界", re.I)
_ESTIMATE = re.compile(
    r"(?<![a-z])(?:estimate|est|effect|coef(?:ficient)?|beta|smd|md|or|hr|rr|irr)(?![a-z])|ratio|difference|估计|效应|系数|比值|风险比|差值",
    re.I,
)
_RATIO = re.compile(
    r"(?<![a-z])(?:or|hr|rr|irr|(?:odds|hazard|risk|rate)[\s_]*ratio)(?![a-z])|比值比|风险比|危险比",
    re.I,
)
_LOGGED = re.compile(r"(?<![a-z])(?:log|ln)", re.I)
_DIFFERENCE = re.compile(
    r"(?<![a-z])(?:smd|md|beta|coef(?:ficient)?)(?![a-z])|difference|差值|系数", re.I
)


# 名字中要有完整的统计量，不能只凭 d、g、delta 猜。
_STANDARDIZED_DIFFERENCE = re.compile(
    r"(?<![a-z])(?:cohen(?:['’]?s)?[ _-]+d|hedges(?:['’]s?)?[ _-]+g|glass(?:['’]s?)?[ _-]+(?:delta|Δ))(?![a-z])",
    re.I,
)
_INTERVAL_LEVEL = re.compile(r"(\d+(?:\.\d+)?)\s*[%％]")
_CREDIBLE = re.compile(r"credible", re.I)


def standardized_only(name: str) -> bool:
    """这个列名只凭标准化效应量的名字才算估计值（没有写估计 / 效应 / 差值之类的词）。"""
    return bool(_STANDARDIZED_DIFFERENCE.search(name)) and not _ESTIMATE.search(name)


_INTERVAL_FILLER = re.compile(
    r"(?<![a-z])(?:limits?|bounds?|intervals?|level|of|the|for)(?![a-z])|区间|限|界|的",
    re.I,
)


def _plain_name(name: str) -> str:
    return re.sub(r"[\W_]+", "", name.replace("’", "'").replace("'", "")).casefold()


#: 「估计值」这个词本身不区分是谁的区间（拆格生成的 `X estimate` 与 `X 95% CI low` 同属 X）
_ESTIMATE_WORD = re.compile(r"(?<![a-z])(?:estimate|est)(?![a-z])|估计值|估计", re.I)


def interval_owner(bound: str, units: set[str]) -> str:
    """上下限列名里写明的「这是谁的区间」（去掉置信、上下限、水平、单位这些词之后剩下的名字）；没写 = 空串。"""
    text = re.sub(
        r"[（(]([^（）()]*)[）)]",
        lambda m: " " if _plain_name(m[1]) in units else f" {m[1]} ",
        bound,
    )
    for pattern in (_INTERVAL_LEVEL, _CI, _LOW, _HIGH, _INTERVAL_FILLER, _ESTIMATE_WORD):
        text = pattern.sub(" ", text)
    text = re.sub(r"(?<![a-z\d])\d+(?:\.\d+)?(?![a-z\d])", " ", text, flags=re.I)
    owner = _plain_name(text)
    return "" if owner == "值" else owner


def interval_names(nums: Sequence[str]) -> tuple[str, str, str] | None:
    """`(估计值, 下限, 上限)` 三列的名字；认不准 = None。上下限要各恰好一列、名字里写明是置信区间（`CI Low`、`LCL`、`95% 置信下限`）：
    只写 `Lower` / `Upper` 不认（可能是范围、一致性界限）。估计值要恰好一列写着估计 / 效应 / 比值 / 差值。"""
    lo = [c for c in nums if _CI.search(c) and _LOW.search(c) and not _HIGH.search(c)]
    hi = [c for c in nums if _CI.search(c) and _HIGH.search(c) and not _LOW.search(c)]
    est = [c for c in nums if _ESTIMATE.search(c) and not _CI.search(c)]
    if not est:  # 标准化效应只在没有别的估计量时认，不和普通估计列抢同一组区间
        est = [c for c in nums if _STANDARDIZED_DIFFERENCE.search(c) and not _CI.search(c)]
    if len(lo) != 1 or len(hi) != 1:
        return None
    others = [c for c in nums if not _CI.search(c)]
    units = {_plain_name(u) for c in others for u in re.findall(r"[（(]([^（）()]*)[）)]", c)}
    owners = {interval_owner(c, units) for c in (lo[0], hi[0])}
    if owners != {""}:
        # 写明了归属就只配它：两端不一致、或找不到那一列估计量 = 不拼
        est = [
            c
            for c in others
            if (_ESTIMATE.search(c) or _STANDARDIZED_DIFFERENCE.search(c))
            and len(owners) == 1
            and owners
            & {
                _plain_name(_ESTIMATE_WORD.sub(" ", c)),
                _plain_name(_ESTIMATE_WORD.sub(" ", re.sub(r"[（(][^（）()]*[）)]", " ", c))),
            }
        ]
    if len(est) != 1:
        return None
    # 不能把不同置信水平，或后验可信区间与置信区间的两端拼在一起。
    if bool(_CREDIBLE.search(lo[0])) != bool(_CREDIBLE.search(hi[0])):
        return None
    levels = {float(level) for c in (lo[0], hi[0]) for level in _INTERVAL_LEVEL.findall(c)}
    if len(levels) > 1:
        return None
    return est[0], lo[0], hi[0]


_NULL_COLUMN = re.compile(
    r"^(?:ref(?:erence)?|null)(?:[\s_]*(?:line|value))?$|^(?:参考|无效)(?:线|值)$", re.I
)


def null_column(
    name: str, values: Sequence[float | None], lows: Sequence[float | None]
) -> str | None:
    """表里自带的参考线：名叫 `Reference` / `Null` / `参考值`、整列都是 0 或都是 1（1 = 比值，下限要全为正）。"""
    got = set(values)
    if not _NULL_COLUMN.search(name.strip()) or got not in ({0.0}, {1.0}):
        return None
    if got == {0.0}:
        return "null_zero"
    return "null_one" if all(v is not None and v > 0 for v in lows) else None


def null_value(est: str, lows: Sequence[float | None]) -> str | None:
    """「没有效应」在哪：比值（OR / HR / RR）是 1（对数轴，左右对称），取过对数的比值、差值、回归系数是 0；名字说不清 = None，不画参考线。"""
    if _RATIO.search(est):
        if _LOGGED.search(est):
            return "null_zero"
        return "null_one" if lows and all(v is not None and v > 0 for v in lows) else None
    return "null_zero" if _DIFFERENCE.search(est) or _STANDARDIZED_DIFFERENCE.search(est) else None


# --------------------------------------------------------------------------- Bland-Altman（两种方法的差值对均值）
_AGREE_MEAN = re.compile(r"^(?:mean|average|avg)(?![a-z])(?!.*diff)|^(?:均值|平均)(?!.*差)", re.I)
_AGREE_DIFF = re.compile(r"^diff(?:erence)?s?(?![a-z])|^差值?(?!异)", re.I)
_AGREE_BIAS = re.compile(r"^bias(?![a-z])|^mean[\s_]*diff|^偏倚|^平均差", re.I)
_AGREE_LIMIT = re.compile(r"(?<![a-z])loa(?![a-z])|limits?[\s_]*of[\s_]*agreement|一致性界限", re.I)


def agreement_names(nums: Sequence[str]) -> tuple[str, str, str, str, str] | None:
    """`(均值, 差值, 偏倚, 下界限, 上界限)` 五列的名字，各恰好一列；缺一个就 = None——界限不替用户算。"""
    limits = [c for c in nums if _AGREE_LIMIT.search(c)]
    found = [
        [c for c in nums if c not in limits and _AGREE_MEAN.search(c.strip())],
        [c for c in nums if c not in limits and _AGREE_DIFF.search(c.strip())],
        [c for c in nums if c not in limits and _AGREE_BIAS.search(c.strip())],
        [c for c in limits if _LOW.search(c) and not _HIGH.search(c)],
        [c for c in limits if _HIGH.search(c) and not _LOW.search(c)],
    ]
    if any(len(f) != 1 for f in found):
        return None
    mean, diff, bias, lower, upper = (f[0] for f in found)
    return mean, diff, bias, lower, upper


#: 角色词、界限的算法说明（95%、±1.96 SD）与连接词：去掉之后剩下的才是「这是谁的」
_AGREE_LEVEL = re.compile(
    r"\d+(?:\.\d+)?\s*%|[+\-−–±]*\s*(?:1\.96|2)?\s*[x×*·]?\s*(?:(?<![a-z])s\.?d\.?(?![a-z])|标准差)",
    re.I,
)
_AGREE_ROLE = re.compile(
    r"(?<![a-z])(?:mean|average|avg|diff(?:erence)?s?|bias|loa|limits?|agreement)(?![a-z])"
    r"|一致性界限|平均差|均值|平均|差值|偏倚|^差",
    re.I,
)
_AGREE_FILLER = re.compile(
    r"(?<![a-z])(?:of|the|for|in|between|and|vs|versus|minus|values?|methods?|groups?)(?![a-z])|方法|[与和及减的组值]",
    re.I,
)
_AGREE_PAIR = re.compile(
    r"\w\s*(?:[-−–]|(?<![a-z])(?:vs|versus|minus|and)(?![a-z])|[与和减])\W*\w", re.I
)


_AGREE_BRACKET = re.compile(r"[(（\[【]([^()（）\[\]【】]*)[)）\]】]")
_AGREE_SIDE = re.compile(f"{_LOW.pattern}|{_HIGH.pattern}", re.I)


def agreement_without_level(name: str) -> str:
    """去掉界限的算法说明（`(-1.96 SD)`、`95%`）。要在取单位之前做：`LoA (mV) (-1.96 SD)` 的单位不在末尾。"""

    def note(m: re.Match) -> str:
        if not _AGREE_LEVEL.search(m[1]):
            return m[0]
        left = m[1]
        for pattern in (_AGREE_LEVEL, _AGREE_ROLE, _AGREE_FILLER):
            left = pattern.sub(" ", left)
        return m[0] if re.search(r"\w", left) else " "

    text = _AGREE_LEVEL.sub(" ", _AGREE_BRACKET.sub(note, name))
    return re.sub(r"\s+", " ", text).strip(" _")


def _agreement_rest(name: str) -> str:
    text = unicodedata.normalize("NFKC", name).replace("_", " ")
    text = _AGREE_LEVEL.sub(" ", text)
    # 只有界限列有「下 / 上」这个角色，且只去紧挨着 LoA 的那一个；别处的 low / high 是对象的名字（`Difference low-dose`）
    if (limit := _AGREE_LIMIT.search(text)) and (sides := list(_AGREE_SIDE.finditer(text))):
        side = min(sides, key=lambda m: max(limit.start() - m.end(), m.start() - limit.end()))
        text = f"{text[: side.start()]} {text[side.end() :]}"
    return _AGREE_ROLE.sub(" ", text)


def agreement_owner(name: str) -> tuple[str, ...]:
    """列名里写明的「这是谁的均值 / 差值 / 偏倚 / 界限」（传进来的名字要先去掉单位）；没写 = 空。次序保留：A−B 与 B−A 的偏倚符号相反。"""
    return tuple(re.findall(r"\w+", _AGREE_FILLER.sub(" ", _agreement_rest(name)).casefold()))


def agreement_owners_match(diff: str, refs: Sequence[str]) -> bool | None:
    """偏倚与界限是不是这一列差值的：True = 四列写明一致、或都没写是谁的（表里只有一列差值）；False = 写着不同的对象；
    None = 有的写明有的没写、或一边写得更细，光看名字定不了。"""
    owner, stated = agreement_owner(diff), [agreement_owner(r) for r in refs]
    every = [o for o in (owner, *stated) if o]
    for i, a in enumerate(every):
        for b in every[i + 1 :]:
            if a != b and not (set(a) < set(b) or set(b) < set(a)):
                return False
    return True if all(o == owner for o in stated) else None


def agreement_axes_match(mean: str, diff: str) -> bool:
    """均值与差值能不能配成一对：写着不同的对象（`Mean B` 对 `Difference A`）= 不能。差值写的是两种方法之差（`A - B`）而均值写的是
    测量的量（`Mean glucose`）时不算冲突。"""
    a, b = set(agreement_owner(mean)), set(agreement_owner(diff))
    if a <= b or b <= a:
        return True
    pair = _AGREE_PAIR.search
    return bool(pair(_agreement_rest(diff))) and not pair(_agreement_rest(mean))


# --------------------------------------------------------------------------- 几条曲线之间的关系（只看列名）
_BRACKET_TAIL = re.compile(r"\s*[(（\[【]([^()（）\[\]【】]*)[)）\]】]\s*$")
_FIT_TAIL = re.compile(r"[\s_\-]*[(（\[]?(?:fit|fitted|fitting|拟合|拟合曲线)[)）\]]?\s*$", re.I)


def _folded(name: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", name)).strip().casefold()


def fit_pairs(ys: Sequence[str]) -> dict[int, int]:
    """`X` 与 `X Fit`（`_fit` / `(fit)` / `拟合`）是一对：`{拟合列下标: 实测列下标}`。去掉尾缀后要与另一列的名字**恰好相同**、一对一；
    只有 `Fit` 一列、`Fit Envelope`、`Profit` 都不算。拟合值来自用户的表，这里不做任何拟合。"""
    at = {_folded(y): i for i, y in enumerate(ys)}
    out: dict[int, int] = {}
    for i, y in enumerate(ys):
        m = _FIT_TAIL.search(y)
        if not m or not m.start() or not re.match(r"[\s_\-(（\[拟]", y[m.start() :]):
            continue
        base = at.get(_folded(y[: m.start()]))
        if base is not None and base != i:
            out[i] = base
    return out if len(set(out.values())) == len(out) and not set(out) & set(out.values()) else {}


#: 「数值 + 单位」写在名字里的条件（150 °C、2 mM、10 min）。没有单位的编号（Sample 1、Cycle 2）不是条件的大小
_CONDITION = re.compile(
    r"(?<![\w.])([-−]?\d+(?:\.\d+)?)\s*(°\s*C|℃|C|K|nM|[uµμ]M|mM|M|mg/mL|[uµμ]g/mL|ng/mL|wt%|at%|%|ms|s|min|h|days?|d|mV|V|mT|T|rpm|bar|kPa|MPa|GPa|Pa|mW|W|Hz|kHz)(?![\w/])"
)
ORDERED_MIN = 3


def ordered_series(ys: Sequence[str]) -> list[int] | None:
    """几条曲线是同一个条件的几个水平（`150 C PL`、`175 C PL`、`200 C PL`）→ 每条的大小次序（0 = 最小）；不是 = None。
    去掉那个「数值 + 单位」之后名字要完全相同、单位相同、数值各不相同、至少 `ORDERED_MIN` 条。括号里的数不认：那多半是结果（拟合出的寿命）。"""
    if len(ys) < ORDERED_MIN:
        return None
    vals, rests = [], set()
    for y in ys:
        plain = re.sub(r"[(（\[【][^()（）\[\]【】]*[)）\]】]", " ", y)
        found = list(_CONDITION.finditer(plain))
        if len(found) != 1:
            return None
        m = found[0]
        vals.append(float(m[1].replace("−", "-")))
        rests.add((_folded(plain[: m.start()] + " " + plain[m.end() :]), _folded(m[2])))
    if len(rests) != 1 or len(set(vals)) != len(vals):
        return None
    rank = sorted(vals)
    return [rank.index(v) for v in vals]


#: viridis 上等距的 13 个取样点，只取前 3/4（再往后太浅，白底上看不清）；小的深、大的浅，灰度打印也分得出次序
_RAMP = (
    "#440154",
    "#48186a",
    "#472d7b",
    "#424086",
    "#3b528b",
    "#33638d",
    "#2c728e",
    "#26828e",
    "#21918c",
    "#1f9f88",
    "#27ad81",
    "#3dbc74",
    "#5cc863",
)


def ramp(n: int) -> list[str]:
    """`n` 条有序曲线的颜色：五条以内只用前十档（每条对白底的对比都不低于 3），更多用到 75%。"""
    last = 9 if n <= 5 else len(_RAMP) - 1
    return [_RAMP[round(i * last / (n - 1))] for i in range(n)] if n > 1 else [_RAMP[0]]


#: 列名里没写单位时，只有这些词当纵轴标题（量的名字）；`Imaging model` / `Clinical model` 的共同词 `model` 不是量
_QUANTITY = frozenset(
    """counts count yield intensity absorbance transmittance reflectance signal current voltage potential
    conductivity capacitance concentration temperature pressure strain stress accuracy loss
    强度 计数 吸光度 透过率 透射率 反射率 电流 电压 温度 浓度 应力 应变 准确率 损失""".split()
)


_SETTING = re.compile(r"\[\s*([A-Za-zα-ωΑ-Ω]\w*)\s*=\s*([-+]?\d+(?:\.\d+)?)\s*\]$")


def _parameter_series(ys: Sequence[str]) -> tuple[str, list[str]] | None:
    """如 Power (mW) [d=0.2]、[d=0.5]、[d=1]。只有第一列有量名，参数同名且水平互异。"""
    if len(ys) < 3 or not (first := _SETTING.search(ys[0])):
        return None
    title = ys[0][: first.start()].strip()
    if not title or not _BRACKET_TAIL.search(title) or "[" in title:
        return None
    levels = {float(first[2])}
    for col in ys[1:]:
        if not (m := _SETTING.fullmatch(col)) or m[1] != first[1]:
            return None
        levels.add(float(m[2]))
    if len(levels) != len(ys):
        return None
    return title, [first[0], *ys[1:]]


_SIGNAL_OF = re.compile(
    r"((?i:intensity|absorbance|transmittance|reflectance|counts?)\s*"
    r"\(((?i:a\.?u\.?|counts?|cps)|[mµμu]?V|%)\))\s+(?i:of)\s+(\S(?:.*\S)?)"
)


def signal_of(column: str) -> tuple[str, str, str] | None:
    """量名和单位在样品名前，如 Intensity (a.u.) of sample A。保留原列名供查列。"""
    m = _SIGNAL_OF.fullmatch(column)
    if not m or _BRACKET_TAIL.search(m[3]) or _FIT_TAIL.search(m[3]):
        return None
    return m[1], m[2], m[3]


def shared_quantity(ys: Sequence[str]) -> tuple[str, list[str]] | None:
    """几条曲线的共同量名 → `(纵轴标题, 每条在图例里的短名)`；没有 = None。

    名字末尾的整词相同（`150 C PL Intensity (a.u.)`、`175 C PL Intensity (a.u.)` → `PL Intensity (a.u.)`，图例只写 `150 C`、`175 C`）。
    括号里的单位要全都相同；没写单位时共同词的最后一个得是量的名字（`_QUANTITY`）。只有单位相同、没有共同量名仍不写标题（#2944）。
    短名会变空或重名时图例保留原名。"""
    if len(ys) < 2:
        return None
    if series := _parameter_series(ys):
        return series
    if signals := [sig for y in ys if (sig := signal_of(y))]:
        if len(signals) != len(ys) or len({title for title, _, _ in signals}) != 1:
            return None
        names = [name for _, _, name in signals]
        if len({name.casefold() for name in names}) != len(ys):
            return None
        return signals[0][0], names
    tails = [_BRACKET_TAIL.search(y) for y in ys]
    units = {m[1].strip() if m else None for m in tails}
    if len(units) != 1:
        return None
    unit = units.pop()
    bodies = [(y[: m.start()] if m else y).split() for y, m in zip(ys, tails)]
    k = 0
    while all(len(b) > k for b in bodies) and len({b[-1 - k].casefold() for b in bodies}) == 1:
        k += 1
    # `150 C PL`：C 是前面那个数的单位，留在各条的名字里，不进标题
    if k and any(len(b) > k and _CONDITION.fullmatch(f"{b[-k - 1]} {b[-k]}") for b in bodies):
        k -= 1
    if not k:
        return None
    part = bodies[0][-k:]
    if not unit and part[-1].casefold() not in _QUANTITY:
        return None
    if len("".join(part)) < 3 and not re.search(r"[^\x00-\x7f]", part[-1]):
        return None
    if not re.search(r"[^\W\d_]", part[-1]) or _FIT_TAIL.fullmatch(part[-1]):
        return None
    short = [" ".join(b[:-k]) for b in bodies]
    if any(not n for n in short) or len({n.casefold() for n in short}) != len(short):
        short = list(ys)
    if part[0] == "·":  # 分层表头分隔符不属于共同量名
        part = part[1:]
    title = " ".join(part)
    return (f"{title} ({unit})" if unit else title), short


def different_quantity(title: str, other: str) -> bool:
    """另一个指标必须写明量名。编号、不同单位、不同分隔符都不能单独证明是另一种量。"""

    def quantity(name):
        words = re.findall(r"[^\W_]+", _folded(_BRACKET_TAIL.sub("", name)))
        return words[-1] if words else ""

    a, b = quantity(title), quantity(other)
    known = _QUANTITY | {"selectivity", "conversion", "efficiency", "选择性", "转化率", "效率"}
    return a in known and b in known and a != b


__all__ = [
    "CONVENTIONS",
    "calibration",
    "decision_curve",
    "fit_pairs",
    "reference_curves",
    "negated_imag",
    "not_curves",
    "nyquist",
    "ordered_series",
    "ramp",
    "reversed_x",
    "shared_quantity",
    "different_quantity",
    "unit_diagonal",
]
