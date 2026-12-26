"""出版规范 profile —— 规则的**唯一权威来源**是那份 canonical JSON。

    src/tavotto/profiles/publication.json

Python（预检、MCP server）与 TypeScript（画布预检、导出对话框）读的是**同一个
文件**：TS 侧经 `@profiles` 别名把它整份 import 进 bundle（web/vite.config.ts 与
vitest 各配一次别名），Python 侧走本模块。规则常量绝不能在两侧各写一份——那样
「双栏 150mm」改一处、另一处照旧放行，用户看到的是两个互相矛盾的体检结论。

本模块**只做加载 / 校验 / 合并 journal 覆盖**，不做任何检查逻辑（那在
`engine/preflight.py`）。纯标准库：Flask 父进程与 MCP server 都要 import 它，
worker 子进程用不到。

journal 覆盖（期刊自定义尺寸）是**浅合并 + 三个白名单子对象的深合并**：
`widths_mm` / `legend_policy` / `axis_policy` 里只覆盖点名的键，其余继承。
覆盖后的 profile 带 `derived_from` 与 `journal`，proof report 里据实写出来
——「这张图是按哪套规矩过的检」必须能从留档里读回来。
"""

from __future__ import annotations

import copy
import json
import os
import re
from pathlib import Path

#: 规范文件名（包内与仓库内同名，别处不得再放第二份）
PROFILE_FILE = "publication.json"
#: 覆盖整份规范文件的位置（企业/期刊自带一套时用）
PROFILE_ENV = "TAVOTTO_PROFILES_FILE"

#: 检查项在 profile 的 severity 表里没登记时的兜底等级。
#: **不允许静默降级成 suggestion**：新加的检查项忘了登记，用户会以为它通过了。
DEFAULT_SEVERITY = "warn"

#: 合法等级。error 默认阻止导出；warn 放行但必须展示；not_verifiable 需要
#: 显式确认并写进 proof；suggestion 只是建议。
SEVERITIES = ("error", "warn", "not_verifiable", "suggestion")
#: 后加的检查项在**旧规范快照里没有登记**时的等级（不走 DEFAULT_SEVERITY）。
#: 旧项目重新打开时保留存下的规范快照，新检查项缺席会被当成 warn；只是提示的项必须在这里钉住。
#: 与 `web/src/lib/profile.ts` 的 `UNREGISTERED_SEVERITY` 同源（Codex #2461）。
UNREGISTERED_SEVERITY = {
    "raster-dpi-kind-hint": "suggestion",
    "axis-label-missing": "suggestion",
    "font-family-serif": "suggestion",
    "canvas-text-not-verifiable": "not_verifiable",
    "figure-font-inconsistent": "suggestion",
    "page-height": "suggestion",
    "page-width-min": "suggestion",
    "panel-label-style": "suggestion",
}

#: profile 里**没写**字号下限时的兜底（pt）。与默认规范里那个数同值，而且
#: 全仓库只有这一处 —— 两个求值器都从这里取，界面一个字都不许自己写。
#: 严格同源对：`web/src/lib/profile.ts` 的同名常量，看护
#: `tests/test_profile_store.py::test_font_floor_fallback_is_one_number_on_both_sides`。
#:
#: **它不是「规范的下限」**：规范的下限在 profile 里（`min_effective_font_size_pt`
#: 与 `absolute_min_font_size_pt`）。这一条只在那两个键缺席时兜底，而缺席的
#: profile 走不过 `_REQUIRED` —— 也就是说它只可能被**没过校验的外来 spec**
#: 用到（MCP 直接喂进来的 dict）。那时宁可按默认规范判，也不许当作"没有下限"。
FALLBACK_MIN_FONT_SIZE_PT = 8.0

#: 字号下限判据的数值容差（pt）：`eff + FONT_FLOOR_TOL_PT >= floor` 算通过（含等号）。
#: 吸收 mm↔pt、图缩放（如 scale 0.75 / 1.33）带来的浮点噪声，让「8 pt 的字乘缩放
#: 再除回来得到 7.9996」不被判违规。0.005 pt 小于任何人能在 0.5 pt 步进编辑器里
#: 输入的差（最小一格 0.01 pt），又大于 pt↔mm 往返的实测误差（~1e-4）。
#: 严格同源对：`web/src/lib/profile.ts` 的同名常量。
FONT_FLOOR_TOL_PT = 0.005

#: 页面宽能取的范围（mm）。严格同源对：`web/src/lib/pageRange.ts` 的 `PAGE_MM_MIN` / `PAGE_MM_MAX`。
PAGE_MM_MIN = 10
PAGE_MM_MAX = 1000
#: 规则限定词闭集（期刊库 `journals.QUALIFIERS` 与栏位 `page_columns[].qualifier` 共用）。
#: 严格同源对：`web/src/lib/profile.ts` 的 `QUALIFIERS`。
QUALIFIERS = ("exact", "max", "min", "typical", "range", "recommended")
#: 按图类的分辨率下限（标量规则路径，ADR 0227 §五）。严格同源对：`web/src/lib/profile.ts` 的 `RASTER_DPI_KIND_KEYS`。
RASTER_DPI_KIND_KEYS = (
    "min_raster_dpi_line_art",
    "min_raster_dpi_photo",
    "min_raster_dpi_combination",
)
#: 成图最大高度（标量规则路径，ADR 0218 第 4 期）：不分开本 / 小开本 / 大开本。严格同源对：`profile.ts` 的 `MAX_HEIGHT_KEYS`。
MAX_HEIGHT_KEYS = ("max_height_mm", "max_height_small_mm", "max_height_large_mm")
#: 子图编号写法（ADR 0218 第 4 期）：必须与建议走不同键。严格同源对：`profile.ts` 同名常量。
PANEL_LABEL_CASE_KEYS = ("panel_label_case", "panel_label_case_advised")
PANEL_LABEL_BOLD_KEYS = ("panel_label_bold", "panel_label_bold_advised")
#: 建议性提示（`advisories`）的检查 id 与角色闭集。严格同源对：profile.ts 同名常量。
ADVISORY_CHECKS = ("font-size-recommended", "font-family-serif")
ADVISORY_ROLES = ("body_min", "script_min", "sans_required")
#: 字号类建议（`value_pt` 必填）与字体类建议（`fonts` 可选，`sans_required`）各用哪个角色；两侧同值
SIZE_ADVISORY_ROLES = ("body_min", "script_min")
FAMILY_ADVISORY_ROLES = ("sans_required",)

#: 名字里带这些词的字体算衬线（纯标准库、只按名字认；通用族 `serif` 自己就是衬线，`sans-serif` 不是）。
#: 与 `engine/overrides.py` 的 `_SERIF_NAME`（worker 侧、给随包中文字体挑 Serif / Sans 用）**同一张线索表**——
#: 那边不能被 Flask 父进程 import（要 matplotlib），所以这里是纯标准库的一份，`tests/test_font_family_serif.py` 钉两份相等。
#: 严格同源对：`web/src/lib/profile.ts` 的 `SERIF_FONT_NAME`。
SERIF_FONT_NAME = re.compile(
    r"(?<!sans )(?<!sans-)serif|times|stix|roman|georgia|garamond|palatino|cambria|tinos|minion|charter|song|ming|mincho",
    re.I,
)


def is_serif_font_name(name: object) -> bool:
    """这个字体族名是衬线吗（只按名字；空、非字符串、`sans-serif` / `monospace` 一律不是）。"""
    return isinstance(name, str) and SERIF_FONT_NAME.search(name.strip()) is not None


#: 期刊原话是不是明说「无衬线」：出现 sans-serif / sans serif，且去掉这些之后没有别的 serif（「serif or sans-serif」不算）。
#: 严格同源对：`profile.ts` 的 `textRequiresSansSerif`。
_SANS_WORD = re.compile(r"sans[\s-]?serif", re.I)


def text_requires_sans_serif(text: object) -> bool:
    if not isinstance(text, str) or _SANS_WORD.search(text) is None:
        return False
    return re.search(r"serif", _SANS_WORD.sub("", text), re.I) is None


#: journal 覆盖里允许深合并的子对象（其余键整体替换）
_DEEP_KEYS = (
    "widths_mm",
    "legend_policy",
    "axis_policy",
    "font_family",
    "cjk_fallback",
    "severity",
    "preferred_formats",
)

_REQUIRED = (
    "profile_id",
    "version",
    "widths_mm",
    "allowed_aspect_ratios",
    "font_family",
    "cjk_fallback",
    "default_font_size_pt",
    "min_effective_font_size_pt",
    "absolute_min_font_size_pt",
    "min_raster_dpi",
    "preferred_formats",
    "line_widths_pt",
    "axis_policy",
    "legend_policy",
    "palette_policy",
    "severity",
)


class ProfileError(ValueError):
    """规范文件坏了 / 要的 profile 不存在。调用方转成 4xx，绝不静默兜底。"""


def profiles_path() -> Path:
    """canonical JSON 的位置：环境变量覆盖 → 包内 → 源码树。

    包内那条走 `importlib.resources`：装成 wheel 之后 `__file__` 的上级是
    site-packages，源码树的相对路径不存在（开发态能跑、装完就崩是这类 bug
    的经典形态）。
    """
    override = (os.environ.get(PROFILE_ENV) or "").strip()
    if override:
        return Path(override)
    try:
        from importlib.resources import files

        cand = Path(str(files("tavotto").joinpath("profiles", PROFILE_FILE)))
        if cand.is_file():
            return cand
    except (ImportError, ModuleNotFoundError, TypeError, OSError):
        pass
    # 开发态兜底：engine/ 的上一级就是包目录
    return Path(__file__).resolve().parent.parent / "profiles" / PROFILE_FILE


def _load_document() -> dict:
    path = profiles_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ProfileError(f"出版规范文件读不到: {path}") from exc
    except ValueError as exc:
        raise ProfileError(f"出版规范文件不是合法 JSON（{path}）: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("profiles"), dict):
        raise ProfileError(f"出版规范文件缺少 profiles 对象: {path}")
    return data


#: 形状判据的三张表。**只登记真的会被下游解引用的键**——判据宽过它要守的
#: 东西同样是缺陷。这些键的形状不对不是"多一条警告"：`buildPresets()` 上
#: `preferred_formats.vector.includes(...)`、求值器上 `legend_policy` 的取
#: 值查询，形状不对就是那一屏当场崩掉，而载荷是用户导进来的一份 JSON。
_OBJECT_KEYS = (
    "widths_mm",
    "font_family",
    "cjk_fallback",
    "axis_policy",
    "legend_policy",
    "palette_policy",
    "severity",
    "preferred_formats",
)
#: 必须是数字。**只管形状，不管取值范围**——`journal` 把
#: `absolute_min_font_size_pt` 覆盖成 `0.0` 是「不设下限」这个合法意思
#: （golden 向量里就有一条），要求它为正等于把一条真实用法判成非法。判据
#: 窄过它要守的东西同样是缺陷，只是这次的表现是假红而不是假绿。
_NUMBER_KEYS = (
    "default_font_size_pt",
    "min_effective_font_size_pt",
    "absolute_min_font_size_pt",
    "min_raster_dpi",
)
#: `preferred_formats` 里被 `.includes()` 的那三张表
_FORMAT_LIST_KEYS = ("vector", "raster", "export_default")


def _is_number(value: object) -> bool:
    """`True` 不是 1。Python 里 `isinstance(True, int)` 成立，而一份
    `{"min_raster_dpi": true}` 的 spec 会一路走到求值器里去比大小。"""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _validate(profile: dict, pid: str) -> None:
    missing = [k for k in _REQUIRED if k not in profile]
    if missing:
        raise ProfileError(f"profile {pid} 缺少字段: {', '.join(missing)}")
    if profile.get("profile_id") != pid:
        raise ProfileError(
            f"profile 的键与 profile_id 不一致: {pid} != {profile.get('profile_id')}"
        )
    for key in _OBJECT_KEYS:
        if not isinstance(profile.get(key), dict):
            raise ProfileError(f"profile {pid} 的 {key} 必须是对象")
    for key in _NUMBER_KEYS:
        if not _is_number(profile.get(key)):
            raise ProfileError(f"profile {pid} 的 {key} 必须是数字")
    for key in ("allowed_aspect_ratios", "line_widths_pt"):
        if not isinstance(profile.get(key), list):
            raise ProfileError(f"profile {pid} 的 {key} 必须是数组")
    if not all(_is_number(x) for x in profile["line_widths_pt"]):
        raise ProfileError(f"profile {pid} 的 line_widths_pt 必须全是数字")
    fmts = profile["preferred_formats"]
    for key in _FORMAT_LIST_KEYS:
        value = fmts.get(key)
        if value is None:
            continue
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            raise ProfileError(f"profile {pid} 的 preferred_formats.{key} 必须是字符串数组")
    # 可选键：缺席 / null = 没规定；写了就得是数（数据线最细线宽，journal-base-v1 才带 0）
    lw_floor = profile.get("min_line_width_pt")
    if lw_floor is not None and not _is_number(lw_floor):
        raise ProfileError(f"profile {pid} 的 min_line_width_pt 必须是数字或缺席")
    # 可选键：按图类的分辨率下限（ADR 0227）、最小宽度与最大高度（ADR 0218；缺席 / null / 0 = 没规定，journal-base-v1 才带 0）
    for key in (*RASTER_DPI_KIND_KEYS, *MAX_HEIGHT_KEYS, "min_width_mm"):
        floor = profile.get(key)
        if floor is not None and not _is_number(floor):
            raise ProfileError(f"profile {pid} 的 {key} 必须是数字或缺席")
    for key in PANEL_LABEL_CASE_KEYS:
        if profile.get(key) not in (None, "lower", "upper"):
            raise ProfileError(f"profile {pid} 的 {key} 必须是 lower / upper 或缺席")
    for key in PANEL_LABEL_BOLD_KEYS:
        if profile.get(key) not in (None, True, False):
            raise ProfileError(f"profile {pid} 的 {key} 必须是布尔值或缺席")
    dpi = fmts.get("export_dpi_default")
    if dpi is not None and not _is_number(dpi):
        raise ProfileError(f"profile {pid} 的 preferred_formats.export_dpi_default 必须是数字")
    for key, value in profile["severity"].items():
        if value not in SEVERITIES:
            raise ProfileError(f"profile {pid} 的 severity[{key}] 不是合法等级: {value!r}")
    _validate_page_columns(profile.get("page_columns"), pid)
    _validate_advisories(profile.get("advisories"), pid)
    widths = profile["widths_mm"]
    for key in ("single", "double"):
        # null = 这份规范没规定该栏宽（期刊底 journal-base-v1 就是这样：不拿占位数字
        # 冒充规定）；写了就必须是正数。严格同源对：profile.ts `validateSpecShape`。
        if widths.get(key) is None:
            continue
        if not _is_number(widths[key]) or widths[key] <= 0:
            raise ProfileError(f"profile {pid} 的 widths_mm.{key} 必须是正数或 null")


def _validate_page_columns(cols: object, pid: str) -> None:
    """可选的有序栏位表 `[{id, label:{zh,en}, width_mm, qualifier}]`（期刊自有栏位）。"""
    if cols is None:
        return
    if not isinstance(cols, list):
        raise ProfileError(f"profile {pid} 的 page_columns 必须是数组")
    seen: set[str] = set()
    for i, c in enumerate(cols):
        w = f"profile {pid} 的 page_columns[{i}]"
        if not isinstance(c, dict):
            raise ProfileError(f"{w} 必须是对象")
        cid = c.get("id")
        if not isinstance(cid, str) or not cid.strip() or cid in seen:
            raise ProfileError(f"{w}.id 必须是非空且不重复的字符串")
        seen.add(cid)
        label = c.get("label")
        if not isinstance(label, dict) or not all(
            isinstance(label.get(k), str) and label[k].strip() for k in ("zh", "en")
        ):
            raise ProfileError(f"{w}.label 必须是 {{zh, en}} 两个非空字符串")
        width = c.get("width_mm")
        if not _is_number(width) or not PAGE_MM_MIN <= width <= PAGE_MM_MAX:
            raise ProfileError(f"{w}.width_mm 必须在 {PAGE_MM_MIN}–{PAGE_MM_MAX} mm 内")
        if c.get("qualifier", "exact") not in QUALIFIERS:
            raise ProfileError(f"{w}.qualifier 不在闭集里")


def _validate_advisories(adv: object, pid: str) -> None:
    """可选的建议性提示表（期刊库折叠生成；只产生 suggestion 级提示，不是判据）。"""
    if adv is None:
        return
    if not isinstance(adv, list):
        raise ProfileError(f"profile {pid} 的 advisories 必须是数组")
    for i, a in enumerate(adv):
        w = f"profile {pid} 的 advisories[{i}]"
        if not isinstance(a, dict):
            raise ProfileError(f"{w} 必须是对象")
        if a.get("check") not in ADVISORY_CHECKS or a.get("role") not in ADVISORY_ROLES:
            raise ProfileError(f"{w}.check / role 不在闭集里")
        if (a["check"] == "font-family-serif") != (a["role"] in FAMILY_ADVISORY_ROLES):
            raise ProfileError(f"{w}.check 与 role 不配套")
        if a["role"] in FAMILY_ADVISORY_ROLES:
            fonts = a.get("fonts")
            if fonts is not None and (
                not isinstance(fonts, list)
                or not all(isinstance(f, str) and f.strip() for f in fonts)
            ):
                raise ProfileError(f"{w}.fonts 必须是非空字符串数组")
        elif not _is_number(a.get("value_pt")) or a["value_pt"] <= 0:
            raise ProfileError(f"{w}.value_pt 必须是正数")
        for k in ("journal", "quote"):
            if not isinstance(a.get(k), str) or not a[k].strip():
                raise ProfileError(f"{w}.{k} 必须是非空字符串")


def derive_page_columns(profile: dict) -> list[dict]:
    """下游读栏位的**唯一形状**：写了 `page_columns` 就用它，否则由 `widths_mm` 派生
    「单栏 / 双栏」两档（没规定的那档不出现）。严格同源对：`profile.ts` 的 `derivePageColumns`。"""
    cols = profile.get("page_columns")
    if isinstance(cols, list) and cols:
        return [c for c in cols if isinstance(c, dict)]
    widths = profile.get("widths_mm") or {}
    out = []
    for cid, zh, en in (("single", "单栏", "Single column"), ("double", "双栏", "Double column")):
        w = widths.get(cid)
        if _is_number(w):
            out.append(
                {
                    "id": cid,
                    "label": {"zh": zh, "en": en},
                    "width_mm": w,
                    "qualifier": "exact",
                }
            )
    return out


def validate_spec(profile: object, pid: str | None = None) -> dict:
    """校验一份**任意来源**的规范（用户自建 / 导入 / 期刊覆盖后的结果）。

    内置规范走 `load()` 时已经过同一条判据；这里是给 `profilestore` 用的
    公开入口——用户自己编的规范必须过**同一套**校验，否则「内置严、自建松」
    会让同一张图在两条路上得到不同结论。
    """
    if not isinstance(profile, dict):
        raise ProfileError("规范必须是对象")
    got = profile.get("profile_id")
    target = pid if pid is not None else (got if isinstance(got, str) and got else "custom")
    if not isinstance(got, str) or not got:
        profile = {**profile, "profile_id": target}
    _validate(profile, target)
    return profile


def merge_journal(base: dict, journal: dict) -> dict:
    """期刊覆盖的**唯一合并实现**（浅合并 + 白名单子对象深合并）。"""
    return _deep_merge(base, journal)


def list_profiles() -> list[dict]:
    """全部可用 profile 的摘要（界面下拉用）。

    `listed: false` 的 profile（如期刊底 `journal-base-v1`，ADR 0155）只是别的东西的
    底，不是一份可选规范——不进列表，但 `load()` 照常取得到。
    严格同源对：`web/src/lib/profile.ts` 的 `listProfiles()`。
    """
    doc = _load_document()
    out = []
    for pid, profile in doc["profiles"].items():
        if profile.get("listed") is False:
            continue
        out.append(
            {
                "profile_id": pid,
                "version": profile.get("version", ""),
                "label": profile.get("label", pid),
                "source": profile.get("source", ""),
            }
        )
    return sorted(out, key=lambda p: p["profile_id"] != doc.get("default_profile"))


def all_profile_ids() -> list[str]:
    """**可解析**的内置 profile id（含 `listed:false` 的底，如 `journal-base-v1`）。

    「可列出」（`list_profiles`，给下拉用）与「可解析」是两件事：隐藏的底不进下拉，
    但按 id 取规范（预检 / 导出 / MCP 走 `profilestore.resolve_spec`）必须取得到。
    """
    return list(_load_document()["profiles"])


def default_profile_id() -> str:
    doc = _load_document()
    pid = doc.get("default_profile")
    if pid not in doc["profiles"]:
        raise ProfileError(f"default_profile 指向不存在的 profile: {pid!r}")
    return pid


def check_profile_id() -> str:
    """**检查依据**的内置回退（ADR 0029 修订 2026-12-10）：画布没绑规范、也没选期刊时按它检查。

    与「样式默认」`default_profile_id()`（新画布的字体 / 页宽 / 导出默认）是两件事：后者仍是 `lab-publication-v1`，
    前者是 `readability-v1`（通用可读性）。同源对：`web/src/lib/profile.ts` 的 `CHECK_PROFILE_ID`
    ↔ `web/src/lib/specBinding.resolveCheckSpec`；JSON 里没写 `check_default_profile` 的旧文件退回样式默认（行为与从前相同）。
    """
    doc = _load_document()
    pid = doc.get("check_default_profile")
    if pid is None:
        return default_profile_id()
    if pid not in doc["profiles"]:
        raise ProfileError(f"check_default_profile 指向不存在的 profile: {pid!r}")
    return pid


def _deep_merge(base: dict, patch: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in patch.items():
        if key in _DEEP_KEYS and isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = {**out[key], **value}
        else:
            out[key] = copy.deepcopy(value)
    return out


def load(profile_id: str | None = None, journal: dict | None = None) -> dict:
    """取一份可直接喂给 preflight 的 profile。

    `journal` 是期刊自定义覆盖（如 `{"widths_mm": {"double": 178.0}}`）。
    合并结果带 `derived_from` / `journal`，proof report 会原样写出去。
    """
    doc = _load_document()
    pid = profile_id or doc.get("default_profile")
    if pid not in doc["profiles"]:
        raise ProfileError(
            f"没有这个出版规范: {pid!r}（可用: {', '.join(sorted(doc['profiles']))}）"
        )
    profile = copy.deepcopy(doc["profiles"][pid])
    _validate(profile, pid)
    if not journal:
        return profile
    if not isinstance(journal, dict):
        raise ProfileError("journal 覆盖必须是对象")
    merged = _deep_merge(profile, journal)
    # 覆盖不许换身份：profile_id/version 永远是被覆盖的那一份的
    merged["profile_id"] = profile["profile_id"]
    merged["version"] = profile["version"]
    merged["derived_from"] = pid
    merged["journal"] = copy.deepcopy(journal)
    _validate(merged, pid)
    return merged


def severity_of(profile: dict, check_id: str) -> str:
    """检查项的等级；没登记的按 DEFAULT_SEVERITY（不是静默通过）。"""
    value = (profile.get("severity") or {}).get(check_id)
    if value in SEVERITIES:
        return value
    return UNREGISTERED_SEVERITY.get(check_id, DEFAULT_SEVERITY)


def display_label(profile: dict) -> str:
    """Neutral output label for the exact historical built-in label; never mutate snapshots.

    Keep in sync with web/src/lib/profile.ts and the shared label vectors.
    """
    label = profile.get("label", "")
    if (
        profile.get("profile_id") == "journal-base-v1"
        and label == "期刊底（期刊未规定的项一律不判）"
    ):
        return "期刊检查基础"
    return label


def stamp(profile: dict) -> dict:
    """proof report / MCP 响应里的 profile 身份戳。"""
    out = {
        "profile_id": profile.get("profile_id"),
        "profile_version": profile.get("version"),
        "label": display_label(profile),
    }
    if profile.get("journal"):
        out["journal"] = profile["journal"]
        out["derived_from"] = profile.get("derived_from")
    if profile.get("journal_ref"):
        out["journal_ref"] = profile["journal_ref"]
    return out
