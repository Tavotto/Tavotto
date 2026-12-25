"""v2 来源事实 → 预检能用的东西（ADR 0155 §14 修订，2026-11-17 用户拍板）。

纯函数、纯标准库：输入一份已验签的 v2 刊包，输出两样——

* `rules` / `sources`：**v1 同形**的期刊规则与来源（`journals.py` 的 rule / source 形状），
  前端叠到该刊的 v1 条目上之后走**现有**折叠与求值器（`journals.ts` 的 `overrideOf` 与两侧预检）；
  这里不判任何东西、不新增判据，只决定「哪些 v2 事实可以当 v1 规则用」。
* `confirm`：带文字条件（或名称条件判不出）、程序没法自动判断的数值要求，只给人看，不报警、不计数。

只折**无条件**（无 `conditions`、无 `condition_text`）、数值与方向相符、语气是必须 / 建议 / 偏好的事实（字体名单的偏好档除外，见 `FONT_FAMILY_FOLD_STRENGTHS`）；
**唯一的有条件例外**（ADR 0227 §五）：分辨率下限事实带单值 `conditions.image_kind`（只许再带 `V2_KIND_FOLD_RAW_KEYS` 里的原文写法键，没有 `condition_text`），
比较是 `gte`，或 `interval` 且下界是数、含下界（维护者 2026-12-01「窄规矩」：只在这三条路径上，含下界的区间下界算下限；无条件的区间照旧不折）→ 折成标量路径 `min_raster_dpi_<图类>`；
`image_origin` 等别的条件键一律不折；`eq` 不折；同一图类两个不同的下限不猜，全进 `confirm`。
成图最大高度另有一条窄规矩（ADR 0218 第 4 期，`_height_cap`）：大小开本各折一条、含图注的也折，几个上限取最大。
图文件最小宽度同样（`width_floor_mm`）：只认长度、大小两档图都算、原文是二选一 / 列举的不折，几个下限取最小。
期刊另写了**更希望**的分辨率（`_preferred_dpi`）→ 展示项 `info.preferred_raster_dpi`：导出初值取它，**不进判据**，最低值照旧判。
其余不折叠（示例、允许、通常不是约束，见 FACTS-V2.md）；语气没说清（`unspecified`）的数值要求只进 `confirm`。同一路径有两条不同的无条件值时不猜，全部进 `confirm`。
另出一项 `formats`（ADR 0218 第 4 期 `file_format`）：期刊列出了哪些本应用导得出的格式，只给导出提示用，不是判据，见 `format_lists`。
看护：`tests/test_journalfacts_fold.py` + `tests/golden/journal_v2_fold_vectors.json`；常量的出处与生成物守卫见 `tests/test_check_catalog.py`。
"""

from __future__ import annotations

import math
import re
from typing import Any

from .check_catalog import (
    HEIGHT_ADVISED_STRENGTHS,
    V2_COLUMN_FOLD_CONDITION_KEY,
    V2_COLUMN_FOLD_PATHS,
    V2_COLUMN_FOLD_QUALIFIER,
    V2_COLUMN_FOLD_RELATION,
    V2_COLUMN_FOLD_SUBJECT,
    V2_COLUMN_FOLD_UNITS,
    V2_CONFIRM_LISTS,
    V2_CONFIRM_RELATIONS,
    V2_CONFIRM_UNITS,
    V2_EXTRA_LISTABLE,
    V2_FOLDABLE,
    V2_FONT_FAMILY_FOLD_STRENGTHS,
    V2_FONT_INTERVAL_FOLD,
    V2_FONT_INTERVAL_TARGET,
    V2_HEIGHT_FOLD_CONDITION_KEY,
    V2_HEIGHT_FOLD_PATH,
    V2_HEIGHT_FOLD_PATHS,
    V2_HEIGHT_FOLD_QUALIFIER,
    V2_HEIGHT_FOLD_RELATIONS,
    V2_HEIGHT_FOLD_SUBJECTS,
    V2_HEIGHT_FOLD_UNITS,
    V2_KIND_FOLD_CONDITION_KEY,
    V2_KIND_FOLD_PATHS,
    V2_KIND_FOLD_QUALIFIER,
    V2_KIND_FOLD_RAW_KEYS,
    V2_KIND_FOLD_RELATIONS,
    V2_KIND_FOLD_SUBJECT,
    V2_KIND_FOLD_UNIT,
    V2_LISTABLE,
    V2_PANEL_LABEL_PATHS,
    V2_PANEL_LABEL_QUALIFIER,
    V2_PANEL_LABEL_SUBJECTS,
    V2_PRESCRIPTIVE,
    V2_STAGE,
    V2_WIDTH_MIN_FOLD_CONDITION_KEY,
    V2_WIDTH_MIN_FOLD_CONDITION_VALUES,
    V2_WIDTH_MIN_FOLD_MAX_MM,
    V2_WIDTH_MIN_FOLD_PATH,
    V2_WIDTH_MIN_FOLD_QUALIFIER,
    V2_WIDTH_MIN_FOLD_RELATIONS,
    V2_WIDTH_MIN_FOLD_SUBJECTS,
    V2_WIDTH_MIN_FOLD_UNITS,
)

#: v2 来源 id 在叠加后的目录里的前缀；前端靠它认出「这条出处来自 v2」（出处卡标版本）。
V2_SOURCE_PREFIX = "v2:"

# 下面这些常量的唯一出处是 `profiles/check_catalog.yaml`（ADR 0218 第 1 期：取值与之前手写的逐字相同，
# 每条的来由写在 yaml 的 annotations.engine_v2_binding 里）。这里只留原名，别处 import 不用改。
#: 只有这几种语气是「对作者的要求」，才可能折叠；示例 / 允许 / 通常既不折叠也不进确认。
PRESCRIPTIVE = V2_PRESCRIPTIVE
#: 「需要你确认」另收原文没说清语气的（`unspecified`）。
LISTABLE = V2_LISTABLE
#: 字体 / 字号的「举例」「约」也列出来（用户 2026-11-17 裁决）。
EXTRA_LISTABLE = V2_EXTRA_LISTABLE
#: 字体名单只折必须 / 建议，偏好档只进「需要你确认」（维护者 2026-11-28 当面同意，#2357）。
FONT_FAMILY_FOLD_STRENGTHS = V2_FONT_FAMILY_FOLD_STRENGTHS
#: (subject, relation, unit) → (v1 规则路径, v1 qualifier)。方向相符才折叠（同 `QUALIFIER_DIRECTION`）。
FOLDABLE = V2_FOLDABLE
#: 进「需要你确认」的数值要求的（主语 × 单位）闭集（界面词表 `journal.field.v2_<主语>_<单位>`）。
CONFIRM_UNITS = V2_CONFIRM_UNITS
CONFIRM_RELATIONS = V2_CONFIRM_RELATIONS
#: 名单型要求（色彩模式、文件格式、字体）：预检没有对应判据，只列出来给人看。
CONFIRM_LISTS = V2_CONFIRM_LISTS
#: v1 只有三档阶段：v2 的 unknown 等同 any，revision / accepted 并入 production（ADR 0218 §三）。
_STAGE = V2_STAGE


#: 说「接受哪些文件格式」的主语。
FORMAT_SUBJECTS = ("file_format", "figure_format")
#: 只举例、只说通常的名单不算「列出」；`permitted`（也接受）要算——与折叠 / 确认清单的语气门不同。
_FORMAT_UNLISTED_STRENGTHS = ("example", "typical")
#: 原文里的格式名 → `exportreq.FORMATS`（顺序即输出顺序）。JPEG、Office 等导不出的不进表。
_FORMAT_NAMES = (
    ("pdf", re.compile(r"\bpdfs?\b|portable document format", re.I)),
    ("png", re.compile(r"\bpng\b|portable network graphic", re.I)),
    ("eps", re.compile(r"\bepsf?\b|encapsulated post ?script", re.I)),
    ("tiff", re.compile(r"\btiff?s?\b|tagged image file", re.I)),
    ("svg", re.compile(r"\bsvg\b|scalable vector graphic", re.I)),
)
#: 不是论文插图的对象：它们的格式名单与插图导出无关。只认写在 `artifact_type` 里的，拿不准的按「部分图」算。
_NOT_A_FIGURE = re.compile(
    r"graphic(al)? ?abstract|visual abstract|abstract (graphic|image)|\btoc\b|table of contents|\bcover\b"
    r"|\bvideos?\b|\bmovies?\b|\baudio\b|\banimations?\b|supplement|\btables?\b|\bhighlight|thumbnail",
    re.I,
)
#: 「figures and tables」这类连插图一起说的，仍然管插图。
_ALSO_FIGURES = re.compile(
    r"\b(figures?|graphs?|diagrams?|line ?art|illustrations?|charts?)\b", re.I
)
#: 「任何常见格式均可」：整刊不说「未列出」（按图类分开写的也算：拿不准就不提示）。
_ANY_FORMAT = re.compile(
    r"\b(any|all) (?:(?:standard|common|usual|major|image|graphics?|figure|file) )*(?:formats?|types?)\b",
    re.I,
)
#: 「任何格式都不收 / 除……外」这类句子不是「均可」。
_ANY_FORMAT_NEGATED = re.compile(r"\b(not|no|cannot|except|other than|unless)\b", re.I)


def format_names(value: Any) -> list[str]:
    """一份原文名单里本应用导得出的格式（去重，按导出格式的固定顺序）。"""
    names = [x for x in value if isinstance(x, str)] if isinstance(value, list) else []
    return [fmt for fmt, pattern in _FORMAT_NAMES if any(pattern.search(n) for n in names)]


def _names_of_condition(value: Any) -> list[str]:
    if isinstance(value, dict):
        value = value.get("value")
    items = value if isinstance(value, list) else [value]
    return [x for x in items if isinstance(x, str) and x.strip()]


def format_lists(facts: list[dict]) -> dict:
    """期刊的格式名单 → `{listed, partial, any}`（ADR 0218 第 4 期）。

    * `listed`：某条不带条件的名单里有它；`partial`：只在带条件（按图类等）的名单里有它；
    * `any`：原文写了任何常见格式均可。两张表都没有 = 期刊没列出，**不等于不收**，调用方不许说「不符合」。
    """
    listed: set[str] = set()
    partial: set[str] = set()
    anything = False
    for fact in facts:
        if fact.get("subject") not in FORMAT_SUBJECTS:
            continue
        if fact.get("origin") not in ("journal", "publisher"):
            continue
        objects = _names_of_condition((fact.get("conditions") or {}).get("artifact_type"))
        if objects and all(
            _NOT_A_FIGURE.search(x) and not _ALSO_FIGURES.search(x) for x in objects
        ):
            continue
        if fact.get("relation") == "text":
            quote = str(fact.get("quote") or "")
            if _ANY_FORMAT.search(quote) and not _ANY_FORMAT_NEGATED.search(quote):
                anything = True
            continue
        if fact.get("relation") != "in" or fact.get("strength") in _FORMAT_UNLISTED_STRENGTHS:
            continue
        (listed if _unconditional(fact) else partial).update(format_names(fact.get("value")))
    order = [fmt for fmt, _ in _FORMAT_NAMES]
    return {
        "listed": [f for f in order if f in listed],
        "partial": [f for f in order if f in partial - listed],
        "any": anything,
    }


#: 色彩模式名单里的写法（含来源里的错拼 `RBG` / `CYMK`）；灰度词不参与判定。
_RGB = re.compile(r"rgb|rbg|red, ?green", re.I)
_CMYK = re.compile(r"cmyk|cymk", re.I)
_GRAY = re.compile(r"gr[ae]y ?scales?|gr[ae]y|monochrome|黑白|灰度", re.I)
#: `artifact_type` 只是泛指插图 / 彩色图。照片、半色调、线稿、扫描件等是限定图类，不在内。
_ALL_COLOR_FIGURES = re.compile(
    r"(?:(?:print|digital) )?colou?r(?: (?:online|art|artworks?|files|graphics|(?:digital )?artwork|image files"
    r"|(?:illustration|figure|image)s?|illustrations \(electronic version\)|figures (?:and|or) photographs))?"
    r"|digital colou?r art|figures|illustrations|images|image files|illustration files"
    r"|彩图|彩色图|farbabbildungen|カラー図・写真",
    re.I,
)
#: `condition_text` 里把适用范围收窄到某类图的写法。
_NARROW_CONDITION = re.compile(
    r"halftone|half-tone|\btiff?\b|photograph|line ?art|line drawing|\bscan|bitmap|chemical|supplement|cover",
    re.I,
)
#: CMYK 要求本身只针对印刷版的写法。只说「为了印刷效果」之类的理由不算（认不出时按整刊要求说，不说「印刷版」）。
_PRINT_ONLY = re.compile(
    r"to (?:appear|be printed) (?:in )?(?:print|colou?r)?\b|should be printed in colou?r|print colou?r\b"
    r"|colou?r print(?:ing)?\b|for printing purposes|印刷(?:版|模式)",
    re.I,
)
#: RGB 那一条只针对在线版的写法。
_ONLINE_ONLY = re.compile(
    r"on-?line[- ]only|online only|for online\b|(?:electronic|web)[- ]only|仅(?:在线|网络)|网络版|电子版",
    re.I,
)
#: 「提供不了 RGB 时用 CMYK」：CMYK 是退路，不是要求。
_CMYK_FALLBACK = re.compile(r"\bif\b[^.]{0,30}\brgb\b[^.]{0,30}\b(?:can|un)", re.I)


def _color_text(fact: dict) -> str:
    return " ".join(str(fact.get(k) or "") for k in ("quote", "condition_text"))


def _all_color_figures(fact: dict) -> bool:
    """这条说的是全部（彩色）插图，不是某一类图。"""
    conditions = fact.get("conditions") or {}
    if any(k != "artifact_type" for k in conditions):
        return False
    if _NARROW_CONDITION.search(str(fact.get("condition_text") or "")):
        return False
    return all(
        _ALL_COLOR_FIGURES.fullmatch(x.strip())
        for x in _names_of_condition(conditions.get("artifact_type"))
    )


def color_modes(facts: list[dict]) -> dict[str, str]:
    """期刊的色彩模式要求 → `{事实 id: 结论}`（ADR 0218 第 4 期 `color_mode`）；没列出的事实不判。

    本应用的画布导出是 RGB。整刊合起来只有三种结论，挂在支持它的那几条事实上：

    * `rgb`：收 RGB，且没有任何一条「只要 CMYK」；
    * `cmyk`：只要 CMYK，没有任何一条收 RGB；
    * `print_cmyk`：CMYK 只对印刷版要求（两种写法：只有 CMYK 且都限印刷版；或在线版 RGB、印刷版 CMYK）。

    互相矛盾、只限某类图、只说灰度、纯文字的一律不判（宁可少报）。
    """
    rgb: list[dict] = []
    cmyk: list[dict] = []
    for fact in facts:
        if fact.get("subject") != "color_mode" or fact.get("relation") != "in":
            continue
        if fact.get("origin") not in ("journal", "publisher"):
            continue
        if fact.get("strength") in _FORMAT_UNLISTED_STRENGTHS:
            continue
        objects = _names_of_condition((fact.get("conditions") or {}).get("artifact_type"))
        if objects and all(
            _NOT_A_FIGURE.search(x) and not _ALSO_FIGURES.search(x) for x in objects
        ):
            continue
        names = " ".join(_names_of_condition(fact.get("value")))
        if _RGB.search(names):
            rgb.append(fact)
        elif _CMYK.search(names):
            if _CMYK_FALLBACK.search(_color_text(fact)):
                return {}
            if fact.get("strength") != "permitted":  # 「CMYK 也可以」不是只要 CMYK
                cmyk.append(fact)

    def marks(items: list[dict], verdict: str) -> dict[str, str]:
        return {f["id"]: verdict for f in items if _all_color_figures(f)}

    def printed(fact: dict) -> bool:
        return _PRINT_ONLY.search(_color_text(fact)) is not None

    if not cmyk:
        # 整刊要求只用灰度，与「收 RGB」矛盾
        gray_only = any(
            f.get("subject") == "color_mode"
            and f.get("relation") == "in"
            and f.get("strength") == "required"
            and _unconditional(f)
            and (values := _names_of_condition(f.get("value")))
            and all(_GRAY.fullmatch(v.strip()) for v in values)
            for f in facts
        )
        return {} if gray_only else marks(rgb, "rgb")
    general = [f for f in cmyk if _all_color_figures(f)]
    if not general:
        return {}
    if not rgb:
        return marks(general, "print_cmyk" if all(map(printed, general)) else "cmyk")
    online = all(_ONLINE_ONLY.search(_color_text(f)) and not printed(f) for f in rgb)
    if online and all(map(printed, cmyk)):
        return marks(general, "print_cmyk")
    return {}


#: 单个图文件大小上限认得的单位 →（十进制一档的字节数, 二进制一档的字节数）。`Mb` / `M` / `kb` 不认。
_FILE_SIZE_UNITS = {
    "KB": (1_000, 1024),
    "MB": (1_000_000, 1024**2),
    "GB": (1_000_000_000, 1024**3),
}
#: 只当建议的语气；举例、通常、允许不判。
_ADVISED_ONLY = ("recommended", "preferred")
_BINDING = ("required", "unspecified")
#: 原文说的是几个文件合计、超过某个大小时另发一份小图，或上限只管某一种格式：都不是每个图文件的上限。
_NOT_PER_FILE = re.compile(
    r"\b(total|combined|altogether|cumulative)\b|合计|总大小|总共|\bsmaller\b[^.]{0,30}\bfiles?\b"
    r"|\d ?[KMG]B in (?:pdf|eps|tiff?|jpe?g|png)\b",
    re.I,
)


#: 条件只是在说「每一个图文件」，不是另加的限制。别的写法（某类图、「ideally」、邮件发送…）一律当限制。
_PER_FILE_CONDITION = re.compile(
    r"individual (?:figure )?files|each (?:figure |single )?(?:file|figure)(?:/image)?|per file(?: attachment)?"
    r"|figures|images",
    re.I,
)


def _per_file_only(fact: dict) -> bool:
    conditions = fact.get("conditions") or {}
    if set(conditions) - {"artifact_type"}:
        return False
    said = [*_names_of_condition(conditions.get("artifact_type"))]
    if fact.get("condition_text"):
        said.append(str(fact["condition_text"]))
    return all(_PER_FILE_CONDITION.fullmatch(x.strip()) for x in said)


def file_size_cap(facts: list[dict]) -> dict | None:
    """期刊的单个图文件大小上限（ADR 0218 第 4 期 `file_size_max`）；没有可判的 = None。

    只认 `figure_file_size` 的 lt / lte、不带条件（或条件只是说「每个图文件」）的事实。有必须 / 未说明的取其中最大值，否则取建议里最大的。
    回 `{fact_id, same, pass_max, over_above}`：产物字节数 `<= pass_max` 才算符合，`> over_above` 才算超过，
    两者之间（期刊说的 MB 按 1000 还是 1024 不明）不下结论。`same` 是同一上限的其余事实，调用方并成一行。
    """
    found: list[tuple[tuple, dict, int, int]] = []
    for fact in facts:
        if fact.get("subject") != "figure_file_size" or fact.get("relation") not in ("lt", "lte"):
            continue
        if fact.get("origin") not in ("journal", "publisher") or not _per_file_only(fact):
            continue
        strength = fact.get("strength")
        if strength not in _BINDING + _ADVISED_ONLY:
            continue
        unit = _FILE_SIZE_UNITS.get(fact.get("unit"))
        value = fact.get("value")
        if unit is None or not _number(value) or value <= 0:
            continue
        quote = str(fact.get("quote") or "")
        if _NOT_A_FIGURE.search(quote) or _NOT_PER_FILE.search(quote):
            continue
        decimal, binary = value * unit[0], value * unit[1]
        inclusive = fact["relation"] == "lte"
        pass_max = math.floor(decimal) if inclusive else math.ceil(decimal) - 1
        rank = (strength in _BINDING, binary, inclusive, strength == "required")
        found.append((rank, fact, pass_max, math.floor(binary)))
    if not found:
        return None
    _, fact, pass_max, over_above = max(found, key=lambda x: x[0])
    # 数值相同的（「小于」与「不大于」之差只有 1 字节）是同一条要求，不另列一行
    same = [f["id"] for _, f, _, high in found if f is not fact and high == over_above]
    return {"fact_id": fact["id"], "same": same, "pass_max": pass_max, "over_above": over_above}


#: 字体嵌入认得的两种取值：只说嵌入；嵌入与转曲二选一。别的写法（含只要求转曲、禁止转曲）不判。
_FONT_EMBEDDING_VALUES = (["embedded"], ["embedded", "outlined"])


def font_embedding_requirement(facts: list[dict]) -> dict | None:
    """期刊对矢量文件字体嵌入的要求（ADR 0218 第 4 期 `font_embedding`）；没有可判的 = None。

    只认 `font_embedding` 的 `in`、取值是 `_FONT_EMBEDDING_VALUES` 之一、无单位、无条件文字，条件至多
    `image_representation=vector`。举例、通常、允许不判。只读结构化事实，不从引文里猜。
    回 `{fact_id, same}`：有必须 / 未说明的就取它（其中只说嵌入的优先），`same` 是其余几条，调用方并成一行。
    """
    found: list[tuple[tuple, dict]] = []
    for fact in facts:
        if fact.get("subject") != "font_embedding" or fact.get("relation") != "in":
            continue
        if fact.get("origin") not in ("journal", "publisher") or fact.get("unit") is not None:
            continue
        if fact.get("condition_text") or fact.get("conditions") not in (
            None,
            {},
            {"image_representation": "vector"},
        ):
            continue
        strength, value = fact.get("strength"), fact.get("value")
        if strength not in _BINDING + _ADVISED_ONLY:
            continue
        if value not in _FONT_EMBEDDING_VALUES:
            continue
        quote = str(fact.get("quote") or "")
        if _NOT_A_FIGURE.search(quote) and not _ALSO_FIGURES.search(quote):
            continue
        rank = (strength in _BINDING, len(value) == 1, strength == "required")
        found.append((rank, fact))
    if not found:
        return None
    _, fact = max(found, key=lambda x: x[0])
    return {"fact_id": fact["id"], "same": [f["id"] for _, f in found if f is not fact]}


#: 期刊更希望的分辨率：展示项，不折进 override（`journals.INFO_IDS`），导出初值读它（`journalExport.ts`）
PREFERRED_DPI_PATH = "info.preferred_raster_dpi"


def _unconditional(fact: dict) -> bool:
    return not fact.get("conditions") and not fact.get("condition_text")


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _kind_floor(fact: dict) -> tuple[str, float | int] | None:
    """带图类条件的分辨率下限事实 → (标量规则路径, 下限数)；不符合这条窄规矩就是 None。

    只认：主语 / 单位对、没有 `condition_text`、`conditions` 里 `image_kind` 是值集内的**单个字符串**、
    其余条件键都在原文写法白名单里；比较 `gte`（值是数），或 `interval` 且 `lower` 是数、`lower_inclusive` 为 true
    （不含下界的开区间、`lower` 缺席都不折）。条件值本身不看（原文写法如何不影响）。"""
    if fact.get("subject") != V2_KIND_FOLD_SUBJECT or fact.get("unit") != V2_KIND_FOLD_UNIT:
        return None
    if fact.get("condition_text") or fact.get("relation") not in V2_KIND_FOLD_RELATIONS:
        return None
    conditions = fact.get("conditions")
    if not isinstance(conditions, dict):
        return None
    kind = conditions.get(V2_KIND_FOLD_CONDITION_KEY)
    if not isinstance(kind, str) or kind not in V2_KIND_FOLD_PATHS:
        return None
    if any(k != V2_KIND_FOLD_CONDITION_KEY and k not in V2_KIND_FOLD_RAW_KEYS for k in conditions):
        return None
    value = fact["value"]
    if fact["relation"] == "interval":
        if not (isinstance(value, dict) and value.get("lower_inclusive") is True):
            return None
        value = value.get("lower")
    if not _number(value):
        return None
    return V2_KIND_FOLD_PATHS[kind], value


def _column_width(fact: dict) -> tuple[str, float] | None:
    """按栏的成图宽度（维护者 2026-12-16）→ (widths_mm.single / .double, 毫米数)；不符合就是 None。

    只认：主语 / 比较对（width eq）、单位在换算表里（mm / cm / in，cm × 10、in × 25.4、保留 1 位）、没有 `condition_text`、
    `conditions` **只有**一个键 column 且值是 single / double（1.5 栏、带文章类型等别的条件一律不折）。"""
    if (
        fact.get("subject") != V2_COLUMN_FOLD_SUBJECT
        or fact.get("relation") != V2_COLUMN_FOLD_RELATION
    ):
        return None
    factor = V2_COLUMN_FOLD_UNITS.get(fact.get("unit"))
    if factor is None or fact.get("condition_text") or not _number(fact["value"]):
        return None
    conditions = fact.get("conditions")
    if not isinstance(conditions, dict) or set(conditions) != {V2_COLUMN_FOLD_CONDITION_KEY}:
        return None
    column = conditions[V2_COLUMN_FOLD_CONDITION_KEY]
    if not isinstance(
        column, str
    ):  # 结构化条件（{relation, value} / 列表）不折，也不能拿去查表（不可哈希）
        return None
    path = V2_COLUMN_FOLD_PATHS.get(column)
    if path is None:
        return None
    # 统一保留 1 位、整数写成 int：182 mm 与 7.165 in（= 182.0 mm）是同一个值，不能因 repr 不同判成冲突
    mm = round(fact["value"] * factor, 1)
    return path, (int(mm) if mm == int(mm) else mm)


#: 上限把图注也算进去（「maximum height of 225 mm for figure and legend」）：图注占多高量不到。
_WITH_CAPTION = re.compile(
    r"\b(captions?|legends?|footnotes?)\b|headings and notes|图题|图注", re.I
)


#: 「只是说明含图注」的条件里还允许出现的词；剩下任何别的词（full-page、two columns、page length…）都算附加限制，不折。
_CAPTION_ONLY_PHRASES = re.compile(r"\bfinal pdf version\b|\bspace for\b|headings and notes", re.I)
_CAPTION_ONLY_WORDS = frozenset(
    "a all and any each figure figures for illustration illustrations includes including "
    "inclusive of the their with 最大 包括 包含 含 和 及 与".split()
)


def _only_mentions_caption(text: str) -> bool:
    """文字条件除了「连图注一起算」没有别的限制。认不出的词一律当限制：宁可留给用户确认。"""
    if _WITH_CAPTION.search(text) is None:
        return False
    rest = _WITH_CAPTION.sub(" ", _CAPTION_ONLY_PHRASES.sub(" ", text.lower()))
    return all(
        word in _CAPTION_ONLY_WORDS
        for word in re.findall(r"[a-z0-9]+|[含和及与]|[^\W\d_a-z]+", rest)
    )


def height_mm(fact: dict) -> float | int | None:
    """「不高于」的成图高度换算成毫米（保留 1 位）；不是这种事实 = None。只看主语 / 比较 / 单位 / 数值，不看条件。"""
    if (
        fact.get("subject") not in V2_HEIGHT_FOLD_SUBJECTS
        or fact.get("relation") not in V2_HEIGHT_FOLD_RELATIONS
    ):
        return None
    factor = V2_HEIGHT_FOLD_UNITS.get(fact.get("unit"))
    value = fact.get("value")
    if factor is None or not _number(value) or value <= 0:
        return None
    mm = round(value * factor, 1)
    return int(mm) if mm == int(mm) else mm


def height_includes_caption(fact: dict) -> bool:
    """这条高度上限连图注一起算：没超过也不能说「符合」。"""
    return any(
        _WITH_CAPTION.search(str(fact.get(k) or "")) is not None
        for k in ("quote", "condition_text")
    )


def _height_cap(fact: dict) -> tuple[str, float | int] | None:
    """成图最大高度（ADR 0218 第 4 期）→ (规则路径, 毫米数)；不符合就是 None。

    条件只认两种：`journal_size` 是 small / large（文字条件只许重说同一件事），或没有名称条件、文字条件只是说明含图注。
    图文摘要、按图类、按栏、「多数期刊」等一律不折。"""
    mm = height_mm(fact)
    if mm is None:
        return None
    conditions = fact.get("conditions") or {}
    text = str(fact.get("condition_text") or "").strip().lower()
    if not conditions:
        ok = not text or _only_mentions_caption(text)
        return (V2_HEIGHT_FOLD_PATH, mm) if ok else None
    if not isinstance(conditions, dict) or set(conditions) != {V2_HEIGHT_FOLD_CONDITION_KEY}:
        return None
    size = conditions[V2_HEIGHT_FOLD_CONDITION_KEY]
    path = V2_HEIGHT_FOLD_PATHS.get(size) if isinstance(size, str) else None
    if path is None or (
        text and text not in (f"{size}-sized journals", f"for {size}-sized journals")
    ):
        return None
    return path, mm


#: 原文说明这个数不是「导出图至少这么宽」：二选一（「或 1800 px / 25 英寸 / 7 英寸高」）、列举几个宽度
#: （下界之下的值本来合规）、非插图对象、只管竖图 / 小图。事实里没有结构化条件能认出它们，只能看原文。
_NOT_A_FLOOR = re.compile(
    r"\bor (?:be )?(?:at least |a minimum of |minimum )?\d[\d,.]*\s*(?:(?:pixels?|px)\b(?! ?(?:per\b|/))"
    r"|(?:inches |in\b |[\"”] ?)?(?:tall|wide at)\b)"
    r"|\d ?(?:mm|cm), ?\d|(?:mm|cm) ?或|\bor \d[\d.]* ?(?:mm|cm)\b"
    r"|graphical abstract|visual abstract|abstract (?:graphic|image)|\btoc\b|table of contents"
    r"|cover (?:image|art|figure)|thumbnail|photography files|图文摘要|封面|目次图"
    r"|\b(?:vertical|portrait)\b|竖图|小图",
    re.I,
)


def width_floor_mm(fact: dict) -> float | int | None:
    """图文件最小宽度（ADR 0218 第 4 期 width_min）换算成毫米；不是这种事实 = None。

    只认：主语是成图宽、`gte` / `gt` 或含下界区间的下界、单位 mm / cm / in（px、pt 是栏宽换算）、条件至多
    是 `figure_size` 大小两档且没有 `condition_text`、不超过 `V2_WIDTH_MIN_FOLD_MAX_MM`、原文过 `_NOT_A_FLOOR`。"""
    if (
        fact.get("subject") not in V2_WIDTH_MIN_FOLD_SUBJECTS
        or fact.get("relation") not in V2_WIDTH_MIN_FOLD_RELATIONS
        or fact.get("condition_text")
    ):
        return None
    conditions = fact.get("conditions") or {}
    if conditions and (
        not isinstance(conditions, dict)
        or set(conditions) != {V2_WIDTH_MIN_FOLD_CONDITION_KEY}
        or conditions[V2_WIDTH_MIN_FOLD_CONDITION_KEY] not in V2_WIDTH_MIN_FOLD_CONDITION_VALUES
    ):
        return None
    value = fact.get("value")
    if fact["relation"] == "interval":
        if not (isinstance(value, dict) and value.get("lower_inclusive") is True):
            return None
        value = value.get("lower")
    factor = V2_WIDTH_MIN_FOLD_UNITS.get(fact.get("unit"))
    if factor is None or not _number(value) or value <= 0:
        return None
    mm = round(value * factor, 1)
    if mm > V2_WIDTH_MIN_FOLD_MAX_MM or _NOT_A_FLOOR.search(str(fact.get("quote") or "")):
        return None
    return int(mm) if mm == int(mm) else mm


def _font_interval_floor(fact: dict) -> float | int | None:
    """字号区间的下界（维护者 2026-12-16「约 9–10 pt」按「建议 9 pt」）：font_size interval、pt、无条件、含下界。"""
    if (fact.get("subject"), fact.get("relation"), fact.get("unit")) != V2_FONT_INTERVAL_FOLD:
        return None
    if not _unconditional(fact):
        return None
    value = fact["value"]
    if not (
        isinstance(value, dict)
        and value.get("lower_inclusive") is True
        and _number(value.get("lower"))
    ):
        return None
    return value["lower"]


def _outside_bounds(fact: dict, dpi: float | int) -> bool:
    """这条无条件要求是否不容许 `dpi`：上下限（`lte` / `lt` / `gt`）与区间两端，开的端点连本身也不容许。

    `gte` 下限不在这里：它和「更希望」值相等时还要看语气与比较方式，见 `_preferred_dpi`。"""
    relation, value = fact["relation"], fact["value"]
    if relation == "interval":
        lower, upper = value["lower"], value["upper"]
        return (
            dpi < lower
            or dpi > upper
            or (dpi == lower and not value["lower_inclusive"])
            or (dpi == upper and not value["upper_inclusive"])
        )
    if relation == "lte":
        return dpi > value
    if relation == "lt":
        return dpi >= value
    return relation == "gt" and dpi <= value


def _preferred_dpi(facts: list[dict]) -> dict | None:
    """期刊更希望的位图分辨率（「最低 300，更希望 600」的 600）→ 那条事实；没有就是 None。只作导出建议，不是判据。

    只认：raster_dpi、dpi、无条件、`eq` / `gte`、语气 preferred / recommended、值是数；取最高的一条。
    只有一条 `gte` 时它自己就折成 `min_raster_dpi`，这里不重复；别的无条件下限不低于它（600 必须、300 更希望）、
    或它超出任一上限 / 区间（含开端点）时，都不建议。"""
    mine = [
        f
        for f in facts
        if f.get("subject") == "raster_dpi"
        and f.get("unit") == "dpi"
        and _unconditional(f)
        and f["stage"] in _STAGE
    ]
    wanted = [
        f
        for f in mine
        if f["strength"] in ("preferred", "recommended")
        and f["relation"] in ("eq", "gte")
        and _number(f["value"])
    ]
    if not wanted:
        return None
    # 同值时取 `eq`：`gte` 那条可能已经折成最低值，别让一条事实出现两次
    best = max(wanted, key=lambda f: (f["value"], f["relation"] == "eq"))
    top = best["value"]
    floors = {f["value"] for f in mine if f["relation"] == "gte"}
    if best["relation"] == "gte" and floors == {top}:
        return None
    if any(v > top or (v == top and best["relation"] == "eq") for v in floors):
        return None
    if any(_outside_bounds(f, top) for f in mine):
        return None
    return best


def _listable(fact: dict) -> bool:
    value = fact["value"]
    return (
        fact["subject"] in CONFIRM_LISTS
        and fact["relation"] == "in"
        and isinstance(value, list)
        and bool(value)
        and all(isinstance(x, str) and x.strip() for x in value)
    )


def _confirmable(fact: dict) -> bool:
    """能进「需要你确认」清单的事实：单位在表里的数值要求，或名单型（色彩模式 / 文件格式 / 字体）。"""
    return (
        fact.get("unit") in CONFIRM_UNITS.get(fact["subject"], ())
        and fact["relation"] in CONFIRM_RELATIONS
        and _number(fact["value"])
    ) or _listable(fact)


def _source_id(fact: dict) -> str:
    return f"{V2_SOURCE_PREFIX}{fact['source']}:{fact['origin']}"


def _rule(fact: dict, qualifier: str, value: Any) -> dict:
    """`value` 由调用方给：通常是事实原值，按窄规矩折的区间给下界（引文照旧逐字）。"""
    rule: dict[str, Any] = {
        "value": value,
        "src": _source_id(fact),
        "quote": fact["quote"],
        "qualifier": qualifier,
        "strength": fact["strength"],
        "stage": _STAGE[fact["stage"]],
    }
    for key in ("anchor", "mark", "derivation", "snapshot"):
        if key in fact:
            rule[key] = fact[key]
    return rule


def _source(bundle: dict, fact: dict) -> dict:
    src = bundle["sources"][fact["source"]]
    out: dict[str, Any] = {
        "url": src["url"],
        "kind": src.get("kind", "html"),
        "retrieved": src["retrieved"],
        "coverage": "journal_specific" if fact["origin"] == "journal" else "publisher_general",
    }
    page = src.get("page")
    if type(page) is int and page >= 1:
        out["page"] = page
    return out


def _condition_text(fact: dict) -> str:
    """原文条件**逐字**；只有名称条件（没有 `condition_text`）时没有原文可引，留空——不拼技术键名给人看。"""
    text = fact.get("condition_text")
    return text if isinstance(text, str) and text.strip() else ""


def _confirm_item(bundle: dict, fact: dict, *, lower_bound: Any = None) -> dict:
    """`lower_bound` 只给按窄规矩算下限的区间：确认行露下界、比较写成 gte，引文照旧逐字。"""
    as_floor = lower_bound is not None
    return {
        "id": fact["id"],
        "subject": fact["subject"],
        "relation": "gte" if as_floor else fact["relation"],
        "value": lower_bound if as_floor else fact["value"],
        "unit": fact.get("unit"),
        "condition": _condition_text(fact),
        "quote": fact["quote"],
        "strength": fact["strength"],
        "stage": _STAGE.get(fact["stage"], "any"),
        **{key: fact[key] for key in ("anchor", "mark", "derivation", "snapshot") if key in fact},
        "source": _source(bundle, fact),
    }


# ------------------------------ 子图编号写法（ADR 0218 第 4 期 panel_label_style） ------------------------------
# 数据里只有原句，这里按句归一出两样：大小写与是否加粗。宁可认不出：只认「分图 / panel + 标注」的句子里明说的写法，
# 说得不止一种、自相矛盾、许可式、引用写法、要求不嵌编号的一律丢弃。新句式要加用例（`tests/test_journalfacts_fold.py`）。

#: 句子里在说分图
_LABEL_PANEL = re.compile(
    r"\bpanel(?:s|led|ed)?\b|\bsub-?(?:figures?|panels?|plots?)\b|\bmulti-?(?:part|panel)(?:ed)?\b|\bcomposite\b"
    r"|\bpart (?:figures?|labels?|letter(?:s|ing)?)\b|\b(?:figure|image|illustration)s? parts?\b"
    r"|\b(?:figures?|illustrations?|images?) (?:with|containing|consisting of|divided into) [\w ]{0,20}?parts?\b"
    r"|\bparts? (?:of|in|within) (?:a |the |each |any )?(?:(?:single|multi-?part|composite) )?(?:figures?|illustrations?|images?)\b"
    r"|分图|子图|小图|组图|拼图|分部图",
    re.I,
)
#: 句子里在说标注
_LABEL_VERB = re.compile(
    r"label|letter|identif|denot|designat|\bmark|indicat|\btag|distinguish|标|编号|序号|字母|注明|表示",
    re.I,
)
#: 正文怎样引用分图，不是图上怎么标
_LABEL_CITATION = re.compile(
    r"\b(?:in (?:the )?(?:main |body |manuscript )?text|cit(?:e|ed|es|ing|ation)|refer(?:s|red|ring)? to|referenced|mention)"
    r"|正文|引用|文中",
    re.I,
)
#: 许可式：不是要求
_LABEL_PERMISSIVE = re.compile(
    r"\b(?:may|can|could|might)\b(?! ?not\b)|\boptional|\beither\b|\bacceptable\b|\balso accept|可以|亦可|也可|均可",
    re.I,
)
#: 举例 / 解释（i.e.）：它后面的列举不算要求
_LABEL_EXAMPLE = re.compile(
    r"\be\.?\s?g\b|\bi\.\s?e\b|\bfor (?:example|instance)\b|\bsuch as\b|例如|比如|譬如|列如|(?<![假正例比])如(?![下上])",
    re.I,
)
#: 括号里的举例：里面写的粗体只是例子
_EXAMPLE_PARENTHESIS = re.compile(r"\([^()]*\be\.?\s?g\b[^()]*\)", re.I)
_LABEL_ADVICE = re.compile(r"\b(?:recommend|prefer|ideally|encourag|suggest)|建议|宜|最好", re.I)
_LOWER_WORD = re.compile(r"lower[- ]?case|\bsmall(?:er)? (?:[a-z]+ )?letters?\b|小写", re.I)
_UPPER_WORD = re.compile(
    r"upper[- ]?case|\bcapital(?:s\b| (?:[a-z]+ )?letters?\b|[- ]case)|大写", re.I
)
_CASE_MOD = r"(?:(?:bold|bold-?faced?|italic|roman|upright|english|latin|alphabetic(?:al)?|single)\b[ ,-]*){0,3}"
_CASE_NOUN = r"(?:letter(?:s|ing|ed)?\b|alphabet\w*|characters?\b|labels?\b|\(?[a-c]\)?(?![a-z]))"
_CASE_WORDS = {
    case: re.compile(
        rf"(?:{word})[ ,-]{{0,2}}(?:d )?{_CASE_MOD}{_CASE_NOUN}"
        rf"|(?:letter(?:s|ed|ing)?|label(?:s|l?ed|l?ing)?)\b[^.,:]{{0,20}}?\bin (?:{_CASE_MOD})(?:{bare})\b"
        rf"|(?:{zh})[^，,：:]{{0,10}}?字母|字母[^，,：:]{{0,6}}?(?:{zh})",
        re.I,
    )
    for case, word, bare, zh in (
        ("lower", r"lower[- ]?case|\bsmall", r"lower[- ]?case", "小写"),
        ("upper", r"upper[- ]?case|\bcapital", r"upper[- ]?case|capitals", "大写"),
    )
}
#: 这句还在说别的字（坐标轴、首字母大写）：大小写认不出归谁
_CASE_ELSEWHERE = re.compile(
    r"\bax[ie]s\b|\bfirst (?:letter|word)|\binitial\b|\bsentence case\b|首字母|坐标",
    re.I,
)
_CASE_NEGATED = re.compile(
    r"\b(?:not|never|avoid|rather than|instead of)\b[^.,;]{0,25}?(?:lower|upper|capital|small)|(?:不要|不用|不得|避免)[^，,]{0,6}?[大小]写",
    re.I,
)
#: 列举项之间的一段分隔。每个字符只有一种归法（空格只在紧跟标点、或后面是标点 / 左括号时算一段；连续的点整串算一段），
#: 所以不回溯：期刊原文是外部数据，不能让一句怪文字把匹配拖成指数级
_LIST_GAP = r"(?:[,、;/&-]| (?:(?<=[,、;/&-] )|(?<![,、;/&-] )(?=[,、;/&(\[-]))| and | or |…)"
#: 列举：`(a), (b)` / `A, B, C` / `a and b`
_LABEL_LIST = re.compile(
    r"(?<![A-Za-z0-9])[(\[]?([aA])[)\]]?(?=[ ,、;/&….-])"
    rf"{_LIST_GAP}*(?:\.{{2,}}{_LIST_GAP}+)*(?:\.{{2,}})?"
    r"[(\[]?([bB])(?![A-Za-z0-9])"
)
#: 列举直接接在「标成 / 用…标」后面，才按它认大小写
_LIST_LEAD = re.compile(
    r"(?:\b(?:label(?:s|l?ed|l?ing)?|letter(?:s|ed|ing)?|identif(?:y|ied)|designated?|marked|denoted?|indicated?)"
    r"(?: (?:as|with|by|using|in))?(?: (?:the )?letters?)?(?: in order)?"
    r"|(?:用|以|按|依次|标为|标注为?|标明|编号为?|字母))\s*[:：]?\s*$",
    re.I,
)
_BOLD_WORD = r"(?:bold(?:-?faced?)?\b|boldface\b)"
_BOLD_NEGATED = re.compile(
    rf"\b(?:not|no|without|avoid|never)\b(?: (?:be|use|using|in|a|the))* {_BOLD_WORD}|non-?bold|unbolded|(?:不要|不用|不得|避免|不)加粗",
    re.I,
)
_BOLD_NEAR = re.compile(
    rf"{_BOLD_WORD}[ ,-]*(?:(?:lower[- ]?case|upper[- ]?case|capital|small|roman|upright|sans[- ]serif|arial|helvetica|\d+(?:\.\d+)? ?[- ]?(?:pt|point)s?)[ ,-]*){{0,4}}"
    r"(?:letter(?:s|ing)?\b|labels?\b|capitals?\b|characters?\b|type\b|font\b|\(?[a-cA-C]\b)"
    r"|(?:letter(?:s|ed|ing)?|label(?:s|l?ed|l?ing)?)\b[^.,:]{0,40}?\bin (?:a )?(?:\d+[- ]?(?:pt|point) )?(?:(?:lower[- ]?case|upper[- ]?case|capital|roman) )?"
    rf"{_BOLD_WORD}"
    r"|(?:粗体|黑体|加粗)[^，,：:]{0,6}?(?:字母|编号|序号|分图号)|(?:字母|编号|序号|分图号|分图)[^，,：:]{0,10}?(?:粗体|黑体|加粗)",
    re.I,
)
_BOLD_OPEN = re.compile(rf"{_BOLD_WORD} or |\bor (?:in )?{_BOLD_WORD}|粗体或|或粗体", re.I)
#: 整刊要求编号不嵌在图里：写法一概不判
_NO_EMBEDDED_LABELS = re.compile(
    r"without (?:embedded |any |the )?(?:panel |part )?(?:labels?|letters?|lettering)\b"
    r"|(?:should|must) not (?:be )?(?:labell?ed|lettered) (?:with)?in"
    r"|should not have [^.]{0,40}?(?:letters|labels) embedded"
    r"|(?:do not|don't|not to) (?:include|add|embed|insert|put|place) [^.]{0,30}?(?:panel|part) (?:labels?|letters?|lettering)",
    re.I,
)
#: 条件里只许出现这些词，才算「只是在说分图 / 分图编号」。多出任何别的词（图文摘要、补充材料、某类图……）
#: 就可能是在收窄范围，这条不判——不能把它当成对所有图的要求
_LABEL_CONDITION_WORDS = frozenset(
    "a an the of in into for with within when if is are have has having contain contains containing"
    " figure figures fig figs panel panels part parts subfigure subfigures subpanel subpanels sub"
    " multi multipanel multipart multiple several composite compound divided"
    " label labels letter letters lettering tag tags identifier identifiers bold".split()
)
_LABEL_CONDITION_PART = re.compile(r"panel|part|sub-?figure", re.I)
_LABEL_CONDITION_ZH = re.compile(
    r"(?:图中|插图|图)?(?:包含|含有|含|有)?(?:多个)?(?:分图|子图)(?:编号|标签|序号)?(?:时)?"
)
_LABEL_ARTIFACT = re.compile(
    r"^(?:multi-?panel(?:led|ed)?|multi-?part|composite|compound) figures?$|^分图$", re.I
)


def _label_sentences(quote: str) -> list[str]:
    text = quote.replace("（", "(").replace("）", ")")
    text = re.sub(
        r"\b(e\.\s?g|i\.\s?e|etc|eg|ie|Figs?|pts?|approx)\.",
        lambda m: m.group(1) + "·",
        text,
        flags=re.I,
    )
    return [c.replace("·", ".") for c in re.split(r"(?<=[.!?])\s+|[;。；！？]", text) if c.strip()]


def panel_label_reading(sentence: str) -> dict[str, str | bool | None]:
    """一句原文说的编号写法：`case` = lower / upper，`bold` = True / False；值为 None = 说了不止一种（整刊丢掉这一项）。

    认不出 = 不带那个键。"""
    s = sentence
    if not (_LABEL_PANEL.search(s) and _LABEL_VERB.search(s)) or _LABEL_CITATION.search(s):
        return {}
    out: dict[str, str | bool | None] = {}
    lower, upper = _LOWER_WORD.search(s), _UPPER_WORD.search(s)
    lists = list(_LABEL_LIST.finditer(s))
    if lower and upper:
        if re.search(
            r"\bor\b|\beither\b|或",
            s[min(lower.start(), upper.start()) : max(lower.end(), upper.end())],
            re.I,
        ):
            out["case"] = None
    elif _LABEL_PERMISSIVE.search(s):
        return {}
    elif not _CASE_ELSEWHERE.search(s) and not _CASE_NEGATED.search(s):
        if lower or upper:
            case = "lower" if lower else "upper"
            if any(m.group(1).islower() != (case == "lower") for m in lists):
                out["case"] = None  # 文字说法与列举自相矛盾
            elif _CASE_WORDS[case].search(s):
                out["case"] = case
        else:
            example = _LABEL_EXAMPLE.search(s)
            found = {
                "lower" if m.group(1) == "a" else "upper"
                for m in lists
                if m.group(1).islower() == m.group(2).islower()
                and _LIST_LEAD.search(s[: m.start()])
                and not (example and example.start() < m.start())
            }
            if found:
                out["case"] = found.pop() if len(found) == 1 else None
    if _LABEL_PERMISSIVE.search(s):
        return out
    s = _EXAMPLE_PARENTHESIS.sub("", s)
    if _BOLD_NEGATED.search(s):
        out["bold"] = False
    elif _BOLD_OPEN.search(s):
        out["bold"] = None
    elif _BOLD_NEAR.search(s):
        out["bold"] = True
    return out


def _label_condition(text: str) -> bool:
    text = text.strip()
    if _LABEL_CONDITION_ZH.fullmatch(text):
        return True
    words = re.findall(r"[^\W_]+", text.lower())
    return bool(_LABEL_CONDITION_PART.search(text)) and _LABEL_CONDITION_WORDS.issuperset(words)


def _label_scope(fact: dict) -> bool:
    """这条事实的条件是不是只在说「分图 / 分图编号」。别的条件、认不全的条件一律不判。"""
    text = fact.get("condition_text")
    if text and not _label_condition(text):
        return False
    for key, value in (fact.get("conditions") or {}).items():
        if not isinstance(value, str):
            return False
        if key == "text_role" and (value == "panel_label" or _label_condition(value)):
            continue
        if key == "artifact_type" and _LABEL_ARTIFACT.search(value):
            continue
        return False
    return True


#: 规则路径 → 它说的是哪一样（`case` / `bold`）
PANEL_LABEL_RULE_KEYS = {
    path: key for key, paths in V2_PANEL_LABEL_PATHS.items() for path in paths.values()
}


def panel_label_rules(facts: list[dict]) -> list[tuple[str, dict, str | bool]]:
    """一本刊的子图编号写法 → `[(规则路径, 出处事实, 值)]`；必须 / 未说明与建议 / 偏好走不同路径。"""
    own = [f for f in facts if f.get("origin") in ("journal", "publisher")]
    for fact in own:
        if (
            fact.get("strength") in _FORMAT_UNLISTED_STRENGTHS
            or fact.get("strength") == "permitted"
        ):
            continue
        for sentence in _label_sentences(str(fact.get("quote") or "")):
            if _LABEL_PANEL.search(sentence) and _NO_EMBEDDED_LABELS.search(sentence):
                return []
    seen: dict[str, list[tuple[bool, dict, str | bool | None]]] = {}
    for fact in own:
        if (
            fact.get("subject") not in V2_PANEL_LABEL_SUBJECTS
            or fact.get("strength") not in LISTABLE
            or fact.get("stage") not in _STAGE
            or not _label_scope(fact)
        ):
            continue
        for sentence in _label_sentences(str(fact.get("quote") or "")):
            advised = fact["strength"] in HEIGHT_ADVISED_STRENGTHS or bool(
                _LABEL_ADVICE.search(sentence)
            )
            for key, value in panel_label_reading(sentence).items():
                seen.setdefault(key, []).append((advised, fact, value))
    out = []
    for key, paths in V2_PANEL_LABEL_PATHS.items():
        items = seen.get(key) or []
        values = {value for _, _, value in items}
        if len(values) != 1 or None in values:
            continue
        advised, fact, value = min(
            items,
            key=lambda x: (
                x[0],
                x[1].get("subject") != "figure_guidance_text",
                str(x[1].get("id")),
            ),
        )
        out.append((paths["advised" if advised else "required"], fact, value))
    return out


def fold(bundle: dict) -> dict:
    """把一份已校验的 v2 刊包折成 `{rules, sources, confirm, formats}`（见模块说明）。"""
    facts = [
        f
        for f in bundle.get("facts", [])
        if f.get("origin") in ("journal", "publisher")
        and (
            f.get("strength") in LISTABLE
            or f.get("strength") in EXTRA_LISTABLE.get(f.get("subject"), ())
        )
    ]
    candidates: dict[str, list[tuple[dict, str, Any]]] = {}
    heights: dict[str, list[tuple[dict, str, Any]]] = {}
    floors: list[tuple[dict, str, Any]] = []
    confirm: list[dict] = []
    for fact in facts:
        floor = _kind_floor(fact)
        if floor is not None and fact["strength"] in PRESCRIPTIVE and fact["stage"] in _STAGE:
            candidates.setdefault(floor[0], []).append((fact, V2_KIND_FOLD_QUALIFIER, floor[1]))
            continue
        column = _column_width(fact)
        if column is not None and fact["strength"] in PRESCRIPTIVE and fact["stage"] in _STAGE:
            candidates.setdefault(column[0], []).append((fact, V2_COLUMN_FOLD_QUALIFIER, column[1]))
            continue
        height = _height_cap(fact)
        if height is not None and fact["strength"] in PRESCRIPTIVE and fact["stage"] in _STAGE:
            heights.setdefault(height[0], []).append((fact, V2_HEIGHT_FOLD_QUALIFIER, height[1]))
            continue
        width = width_floor_mm(fact)
        if width is not None and fact["strength"] in PRESCRIPTIVE and fact["stage"] in _STAGE:
            floors.append((fact, V2_WIDTH_MIN_FOLD_QUALIFIER, width))
            continue
        font_floor = _font_interval_floor(fact)
        if font_floor is not None and fact["strength"] in PRESCRIPTIVE and fact["stage"] in _STAGE:
            # 只作建议（qualifier recommended → advisories body_min），不是判据
            candidates.setdefault(V2_FONT_INTERVAL_TARGET[0], []).append(
                (fact, V2_FONT_INTERVAL_TARGET[1], font_floor)
            )
            continue
        key = (fact["subject"], fact["relation"], fact.get("unit"))
        target = FOLDABLE.get(key)
        foldable = (
            target is not None
            and fact["strength"] in PRESCRIPTIVE
            and (fact["subject"] != "font_family" or fact["strength"] in FONT_FAMILY_FOLD_STRENGTHS)
            and _unconditional(fact)
            and fact["stage"] in _STAGE
            and (
                (fact["subject"] == "font_family")
                and isinstance(fact["value"], list)
                and bool(fact["value"])
                and all(isinstance(x, str) and x.strip() for x in fact["value"])
                or (fact["subject"] != "font_family" and _number(fact["value"]))
            )
        )
        if foldable and target is not None:
            candidates.setdefault(target[0], []).append((fact, target[1], fact["value"]))
            continue
        if _confirmable(fact):
            confirm.append(_confirm_item(bundle, fact))
    for path, items in heights.items():
        # 同一本刊几个高度上限：取最大的一条，宁可少报（与「两个值就不猜」不同，ADR 0218 第 4 期）
        candidates[path] = [max(items, key=lambda x: x[2])]
    if floors:
        # 几个下限取最小（含大小两档图的取小的那档），同样宁可少报；数值相同时硬性语气优先
        candidates[V2_WIDTH_MIN_FOLD_PATH] = [
            min(floors, key=lambda x: (x[2], x[0]["strength"] in HEIGHT_ADVISED_STRENGTHS))
        ]
    rules: dict[str, dict] = {}
    sources: dict[str, dict] = {}
    for path in sorted(candidates):
        items = candidates[path]
        values = {repr(value) for _, _, value in items}
        if len(values) > 1:
            # 同一项两个不同的无条件值：不猜，全交给人确认（数值型与名单型——字体——都进；形状进不了清单的才丢）
            for fact, _, value in items:
                if fact["relation"] == "interval":
                    # 区间的下界按窄规矩算下限：确认行也只露这个数（比较写成 gte），引文照旧逐字
                    confirm.append(_confirm_item(bundle, fact, lower_bound=value))
                elif _listable(fact) or _number(fact["value"]):
                    confirm.append(_confirm_item(bundle, fact))
            continue
        fact, qualifier, value = items[0]
        # `fact_id` 挂在**规则**上：同一来源 + origin 下的多条事实（如分辨率与线宽）共用一个来源条目，
        # 挂在来源上会被后一条覆盖（Codex #2331）。期刊线索（ADR 0213）用 `v2:<fact id>` 指认是哪条事实
        rules[path] = {**_rule(fact, qualifier, value), "fact_id": fact["id"]}
        sources[_source_id(fact)] = _source(bundle, fact)
    for path, fact, value in panel_label_rules(bundle.get("facts", [])):
        rules[path] = {**_rule(fact, V2_PANEL_LABEL_QUALIFIER, value), "fact_id": fact["id"]}
        sources[_source_id(fact)] = _source(bundle, fact)
    best = _preferred_dpi(facts)
    if best is not None:
        rules[PREFERRED_DPI_PATH] = {
            **_rule(best, "recommended", best["value"]),
            "fact_id": best["id"],
        }
        sources[_source_id(best)] = _source(bundle, best)
        # 已经作为建议列出来了，「需要你确认」里不再重复同一条
        confirm = [row for row in confirm if row["id"] != best["id"]]
    return {
        "rules": rules,
        "sources": sources,
        "confirm": confirm,
        "formats": format_lists(bundle.get("facts", [])),
    }
