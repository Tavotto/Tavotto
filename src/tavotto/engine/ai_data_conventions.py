"""数据出图的**领域画法惯例**（ADR 0178 修订 2026-12-23）：横轴反向、阻抗谱等比例与虚部取负、0–1 对角参考线、不该当曲线画的列。

只看**已经定下的**列角色的名字（外加虚部的正负），名字明确才认，认不出 = 照旧；从不决定谁是横轴、谁是纵轴。
规则（`ai_data_recipe`）、模板与数据核对（`ai_data_template`）都从这里取，判据只有这一份。纯标准库、不进公共模块：结论写成脚本里的字面量。
"""

from __future__ import annotations

import re
import statistics
from collections.abc import Sequence

#: `FigureRecipe.convention` 的闭集
CONVENTIONS = ("reversed_x", "nyquist", "nyquist_negated", "unit_diagonal", "decision_curve")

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


def not_curves(x: str | None, ys: Sequence[str]) -> tuple[str, ...]:
    """这几列不是「对着横轴画的曲线」：① 对波长画吸光度的表里另放的 Tauc 图数据（光子能量、Tauc 值、带隙，它们有自己的横轴）；
    ② 校准曲线每个分箱的样本数。去掉它们之后至少还有一列，否则一列都不去。"""
    out: tuple[str, ...] = ()
    if x and any(_TAUC.search(y) for y in ys) and not _TAUC_SIDE.search(x):
        out = tuple(y for y in ys if _TAUC_SIDE.search(y))
    elif calibration(x, ys):
        out = tuple(y for y in ys if _BIN_COUNT.search(y.strip()) and not _OBSERVED.search(y))
    return out if len(out) < len(ys) else ()


__all__ = [
    "CONVENTIONS",
    "calibration",
    "decision_curve",
    "negated_imag",
    "not_curves",
    "nyquist",
    "reversed_x",
    "unit_diagonal",
]
