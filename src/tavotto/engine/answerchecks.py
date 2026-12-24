"""检查清单跟着图走（ADR 0245）：回答里带数字的检查项由程序认领，图改过之后按此刻的元素表重新量、重新判。

模型照旧写清单（提示词不变）。认领一行要同时满足：名称说的是程序量得了的一样东西（字号 / 线宽 / 图宽 / 色带），
**而且程序量出来的数与模型写的一致**——对不上就不认领，这一行保持模型写的样子。
判据按顺序取：提示里写明的目标（「提到 8 pt」）→ 出版规范，且判定与模型原来的一致 → 都没有就只更新数值、不下判定。

纯函数：不联网、不碰 worker。取数与预检共用同一套口径（`preflight` 的「只量画出来的字」「数据线」）。
"""

from __future__ import annotations

import math
import re

from . import answerblocks, answerfacts, preflight, profiles

FONT, LINE, WIDTH, CMAP = "font", "line", "width", "cmap"
MEASURES = (FONT, LINE, WIDTH, CMAP)
#: 字号的范围：名称里提到哪几样就量哪几样，都没提 = 图里全部文字
_ROLES = (
    ("legend_text", re.compile(r"图例|legend", re.I)),
    ("ticks", re.compile(r"刻度|tick", re.I)),
    ("axis_label", re.compile(r"轴标题|轴标签|轴名|坐标标签|axis (?:label|title)", re.I)),
    ("title", re.compile(r"(?<!轴)(?<!图例)标题|(?<!axis )(?<!legend )title", re.I)),
)
ROLES = tuple(r for r, _ in _ROLES)
#: 程序量不了或口径不同的范围：提到就不认领
_FONT_OTHER = re.compile(r"色条|色带|色标|星号|显著性|注释|标注|colou?rbar|annotation", re.I)
_LABEL = (
    (LINE, re.compile(r"线宽|线条宽度|线条粗细|线粗|line ?(?:width|weight|thickness)", re.I)),
    (FONT, re.compile(r"字号|font ?size|text size", re.I)),
    (WIDTH, re.compile(r"图幅|图宽|栏宽|宽度|figure (?:size|width)|^width", re.I)),
    (CMAP, re.compile(r"色带|色图|colou?r ?map", re.I)),
)
_LINE_OTHER = re.compile(r"边框|轴|刻度|网格|误差|spine|axis|axes|tick|grid|error", re.I)
#: 模型写的文字不限长度：数字与空白都封顶，正则的耗时才不会随超长的数字串平方增长
_N = r"(?<!\d)(\d{1,6}(?:\.\d{1,6})?)"
_S = r"\s{0,4}"
_PT = re.compile(rf"{_N}(?:{_S}[–—~～-]{_S}{_N})?{_S}(?:pt|磅)", re.I)
_MM = re.compile(rf"{_N}{_S}(?:mm|毫米)", re.I)
_SIZE = re.compile(rf"{_N}{_S}(?:mm)?{_S}[×xX*]{_S}{_N}{_S}(?:mm|毫米)")
#: 提示里的目标：动词后面紧跟的那个数（「比刻度 10 pt 小，提到 8 pt」只认 8）
_GOAL = re.compile(
    r"(?:提高到|加到|建议(?=\s*\d)|提升到|提到|调到|调至|调整到|改成|改为|改到|加大到|增大到|放大到|加粗到|统一到|统一为|统一成|缩到|减到|降到|至少|不小于|不低于|≥|increase to|raise to|reduce to|set to|at least)"
    r"[^\d，。；,;]{0,8}(\d+(?:\.\d+)?)(?:\s*[–—~～-]\s*(\d+(?:\.\d+)?))?\s*(?:pt|磅)",
    re.I,
)
#: 「与刻度统一」「和轴标题一样大」：目标是与另一处文字同一字号（「接近」「相近」「略小」说不准，不算）
_SAME = re.compile(
    r"(?:与|和|同|跟)(.{1,10}?)(?:的?字号|文字|大小)?(?:统一|一致|一样大|同大|同号|相同)(?!到|相近|接近)"
)
_UNIFORM = re.compile(r"(?:统一成|统一为|统一到|用|改成)(?:同一个?|一个|相同的?|一种)字号")
_VAGUE = re.compile(r"接近|相近|略小|左右一档|或")
_COLUMN = re.compile(r"(?:单栏|双栏|single|double)[^\d，。；,;]{0,6}(\d+(?:\.\d+)?)", re.I)
PT_TOL = 0.06
#: 线宽档位容差、字号上限缺席时的默认值：与 `preflight` 一致（界面发来的 `rules` 不带这两项）
PRESET_TOL_PT = 0.08
FALLBACK_MAX_FONT_PT = 72.0
MM_TOL = 1.0


def _num(v: object) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return float(v)


def _fmt(v: float) -> str:
    return f"{round(v, 1):g}"


def _line_widths(manifest: dict) -> list[float]:
    """数据线（不含柱的描边）此刻画出来的每一个线宽。"""
    return [
        w
        for el in answerfacts._elements(manifest)
        if el.get("role") != "bar"
        and preflight._is_data_line(el, str(el.get("role")))
        and el.get("palette_series") is not False
        and not answerfacts._hidden(el)
        and (w := _num(answerfacts._fields(el).get("linewidth", {}).get("value")))
    ]


def _measure(spec: dict, manifest: dict) -> tuple[float, float] | list[str] | None:
    """这一项此刻的值：`(最小, 最大)`，图宽是 `(宽, 高)`，色带是名字；图里没有这样东西 = None。"""
    kind = spec["measure"]
    if kind == FONT:
        roles = spec.get("roles")
        sizes = [
            s
            for el, s in preflight._iter_font_elements(
                manifest, preflight._hidden_legends(manifest)
            )
            if not roles or el.get("role") in roles
        ]
        return (min(sizes), min(sizes) if spec.get("least") else max(sizes)) if sizes else None
    if kind == LINE:
        ws = _line_widths(manifest)
        return (min(ws), max(ws)) if ws else None
    if kind == WIDTH:
        for el in answerfacts._elements(manifest):
            v = answerfacts._fields(el).get("size_mm", {}).get("value")
            if isinstance(v, list) and len(v) == 2 and _num(v[0]) and _num(v[1]):
                return float(v[0]), float(v[1])
        return None
    names = {
        str(answerfacts._fields(el)["cmap"].get("value"))
        for el in answerfacts._elements(manifest)
        if "cmap" in answerfacts._fields(el) and not answerfacts._hidden(el)
    }
    return sorted(names) or None


def _agrees(spec: dict, got, value: str) -> bool:
    """模型写的现值与程序量的是不是同一个数。"""
    kind = spec["measure"]
    if kind == CMAP:
        return len(got) == 1 and re.search(rf"(?<!\w){re.escape(got[0])}(?!\w)", value) is not None
    if kind == WIDTH:
        size = _SIZE.search(value)
        if size:
            return all(abs(float(size[i + 1]) - got[i]) <= MM_TOL for i in (0, 1))
        one = _MM.search(value)
        return one is not None and abs(float(one[1]) - got[0]) <= MM_TOL
    nums = [float(x) for m in _PT.finditer(value) for x in m.groups() if x]
    if not nums:
        return False
    if spec.get("roles") and len(spec["roles"]) == 1:  # 「6 pt（刻度 10 pt）」：第一处说的是它自己
        first = [float(x) for x in _PT.search(value).groups() if x]
        return abs(min(first) - got[0]) <= PT_TOL and abs(max(first) - got[1]) <= PT_TOL
    return abs(min(nums) - got[0]) <= PT_TOL and abs(max(nums) - got[1]) <= PT_TOL


def _std_ok(spec: dict, got, manifest: dict, rules: dict) -> bool | None:
    """按出版规范判；规范没规定 = None。字号与线宽照 `preflight` 的同一组判据：下限、上限、图例区间、线宽档位。"""
    kind = spec["measure"]
    if kind == CMAP:
        return all(n in answerblocks.COLORMAPS for n in got)
    if kind == WIDTH:
        cols = [_num(rules.get(k)) for k in ("single_column_width_mm", "double_column_width_mm")]
        cols = [c for c in cols if c]
        return any(abs(got[0] - c) <= MM_TOL for c in cols) if cols else None
    if kind == LINE:
        lo = _num(rules.get("min_line_width_pt"))
        raw = rules.get("line_widths_pt")
        presets = [float(v) for v in raw] if isinstance(raw, list) else []
        if lo is None and not presets:
            return None
        return (lo is None or got[0] >= lo - 1e-9) and (
            not presets
            or all(
                any(abs(w - v) <= PRESET_TOL_PT for v in presets) for w in _line_widths(manifest)
            )
        )
    keys = ("min_font_size_pt", "absolute_min_font_size_pt", "max_font_size_pt")
    strict, floor, biggest = (_num(rules.get(k)) for k in keys)
    llo, lhi = (_num(rules.get(f"legend_{k}_font_size_pt")) for k in ("min", "max"))
    legend = None
    if lhi is not None and "legend_text" in (spec.get("roles") or ROLES):
        legend = _measure({"measure": FONT, "roles": ["legend_text"]}, manifest)
    if strict is None and floor is None and biggest is None and legend is None:
        return None
    tol = profiles.FONT_FLOOR_TOL_PT
    ok = got[0] >= max(strict or 0.0, floor or 0.0) - tol and got[1] <= (
        biggest or FALLBACK_MAX_FONT_PT
    )
    # 图例另有一段区间（`legend-font-size`）：只看图例里的字
    return ok and (legend is None or (legend[0] >= (llo or 0.0) - 1e-9 and legend[1] <= lhi + 1e-9))


def _goal(spec: dict, got, hint: str) -> dict | None:
    """提示里写明的目标 → `{min}` / `{max}` / `{min, max}`（磅）、`{same: [范围]}`、`{uniform}`、`{any: [...]}`（毫米）、`{family}`；没写明、或此刻已经满足 = None。"""
    kind = spec["measure"]
    if kind == CMAP:
        div = re.search(r"发散|diverging", hint, re.I) or any(
            n in hint for n, f in answerblocks.COLORMAPS.items() if f == "diverging"
        )
        return {"family": "diverging"} if div else None
    if kind == WIDTH:
        mm = sorted({float(x) for x in _MM.findall(hint) + _COLUMN.findall(hint)})
        return {"any": mm[:4]} if mm and all(abs(got[0] - x) > MM_TOL for x in mm) else None
    goals = _GOAL.findall(hint)
    if not goals and kind == FONT and not _VAGUE.search(hint):
        same = _SAME.search(hint)
        roles = _roles(same[1]) if same else []
        if spec.get("roles") and roles and not set(roles) & set(spec["roles"]):
            return {"same": roles}
        if _UNIFORM.search(hint) and not spec.get("roles"):
            return {"uniform": True} if got[1] - got[0] > PT_TOL else None
    if len(goals) != 1:
        return None
    lo = float(goals[0][0])
    hi = float(goals[0][1] or lo)
    if goals[0][1]:  # 写明了区间（「提到 8–9 pt」）：两头都算数，改过了头同样不打勾
        lo, hi = sorted((lo, hi))
        out = got[0] < lo - PT_TOL or got[1] > hi + PT_TOL
        return {"min": lo, "max": hi} if out else None
    if got[0] < lo - PT_TOL:
        return {"min": lo}
    if got[1] > hi + PT_TOL:
        return {"max": hi}
    return None


def _met(goal: dict, got, manifest: dict) -> bool:
    if "family" in goal:
        return all(answerblocks.COLORMAPS.get(n) == goal["family"] for n in got)
    if "any" in goal:
        return any(abs(got[0] - x) <= MM_TOL for x in goal["any"])
    if "uniform" in goal:
        return got[1] - got[0] <= PT_TOL
    if "same" in goal:
        other = _measure({"measure": FONT, "roles": goal["same"]}, manifest)
        return other is not None and all(abs(a - b) <= PT_TOL for a in got for b in other)
    return got[0] >= goal.get("min", got[0]) - PT_TOL and got[1] <= goal.get("max", got[1]) + PT_TOL


def _roles(text: str) -> list[str]:
    return [r for r, rx in _ROLES if rx.search(text)]


def _spec(label: str) -> dict | None:
    kind = next((k for k, rx in _LABEL if rx.search(label)), None)
    if kind is None or (kind == LINE and _LINE_OTHER.search(label)):
        return None
    if kind != FONT:
        return {"measure": kind}
    if _FONT_OTHER.search(label):
        return None
    roles = _roles(label)
    # 「最小字号」只说最小的那个，不要求全图一样大
    least = {"least": True} if re.search(r"最小|minimum|smallest", label, re.I) else {}
    return {"measure": FONT, **({"roles": roles} if roles else {}), **least}


def bind(answer: dict, manifest: object, standard: dict | None) -> None:
    """给清单里认领得了的行附 `live`（量什么、按什么判）；就地改。"""
    main = answer.get("main")
    if not isinstance(main, dict) or main.get("kind") != "checks" or not isinstance(manifest, dict):
        return
    rules = (standard or {}).get("rules") or {}
    for row in main["items"]:
        spec = _spec(row["label"])
        got = _measure(spec, manifest) if spec else None
        if got is None or not _agrees(spec, got, row["value"]):
            continue
        status = row.get("status")
        std = _std_ok(spec, got, manifest, rules)
        goal = _goal(spec, got, row.get("hint", "")) if status in ("warn", "fail") else None
        if goal:
            spec["goal"] = goal
        elif status and std is not None and std == (status == "ok"):
            spec["goal"] = {"standard": True}
        row["live"] = spec


def clean_spec(raw: object) -> dict | None:
    """界面带回来的 `live`：形状不对 = None。"""
    if (
        not isinstance(raw, dict)
        or set(raw) - {"measure", "roles", "least", "goal"}
        or raw.get("measure") not in MEASURES
    ):
        return None
    roles, goal = raw.get("roles"), raw.get("goal")
    if roles is not None and (
        not isinstance(roles, list) or not roles or set(map(str, roles)) - set(ROLES)
    ):
        return None
    if raw.get("least") not in (None, True):
        return None
    if goal is None:
        return raw
    if not isinstance(goal, dict):
        return None
    if set(goal) == {"min", "max"}:
        ok = raw["measure"] in (FONT, LINE) and all(_num(x) is not None for x in goal.values())
        return raw if ok else None
    if len(goal) != 1:
        return None
    ((k, v),) = goal.items()
    good = (
        (k in ("min", "max") and _num(v) is not None and raw["measure"] in (FONT, LINE))
        or (
            k == "any"
            and raw["measure"] == WIDTH
            and isinstance(v, list)
            and 0 < len(v) <= 4
            and all(_num(x) for x in v)
        )
        or (k == "family" and raw["measure"] == CMAP and v == "diverging")
        or (
            k == "same"
            and raw["measure"] == FONT
            and isinstance(v, list)
            and v
            and not set(map(str, v)) - set(ROLES)
        )
        or (k == "uniform" and raw["measure"] == FONT and v is True)
        or (k == "standard" and v is True)
    )
    return raw if good else None


def refresh(rows: object, manifest: object, standard: dict | None) -> list[dict | None]:
    """`rows` = 界面带回来的 `[{live, value, status?}]`，逐行重新量，一一对应。

    `{}` = 与模型写的还是同一个数、同一个判定，那一行照旧；`{value, ok?}` = 变了（`ok` 缺席 = 没有判据，只更新数值）；
    None = 没认领，或这样东西已经不在图里。"""
    rules = (standard or {}).get("rules") or {}
    out: list[dict | None] = []
    for raw in rows if isinstance(rows, list) else []:
        spec = clean_spec(raw.get("live")) if isinstance(raw, dict) else None
        got = _measure(spec, manifest) if spec and isinstance(manifest, dict) else None
        if got is None:
            out.append(None)
            continue
        goal = spec.get("goal")
        ok = None
        if goal:
            ok = (
                _std_ok(spec, got, manifest, rules)
                if "standard" in goal
                else _met(goal, got, manifest)
            )
        value = raw.get("value")
        if (
            isinstance(value, str)
            and _agrees(spec, got, value)
            and (ok is None or ok == (raw.get("status") == "ok"))
        ):
            out.append({})
            continue
        if spec["measure"] == CMAP:
            row: dict = {"value": "、".join(got)}
        elif spec["measure"] == WIDTH:
            # 照原来的写法：只写了宽的仍只写宽
            both = isinstance(value, str) and re.search(r"[×xX*]\s*\d", value)
            row = {"value": f"{_fmt(got[0])}{f' × {_fmt(got[1])}' if both else ''} mm"}
        else:
            lo, hi = _fmt(got[0]), _fmt(got[1])
            row = {"value": f"{lo} pt" if lo == hi else f"{lo}–{hi} pt"}
        if ok is not None:
            row["ok"] = ok
        out.append(row)
    return out
