"""宿主插件的「按期刊调整样式」（ADR 0248 第 6 期，`tavotto_project_journal` 的 `mode = adjust_plan | adjust_apply`）。

**判据与写入都是桌面那一套**（严格同源对，`tests/golden/journal_adjust_vectors.json` 两侧各自对拍）：

- 要改什么：`lib/journalStyle`（`journal_targets` / `journal_edits`）、取数 `store/journalStyle.observe`、
  本机画得出的字体 `figureFamilyOptions`（`renderable_families`）；
- 页面 pt 换算：`lib/stylePresets` 的透镜（`to_page` / `to_script`）；
- 怎么落到画布：字号 / 线宽逐处写；字体按角色（`planStyle` / `effectiveChanges` 的字体部分）；`store/styleBinding`
  的写入与 `style.owned` 登记、`store/actions.writeStylePlan`。

**只改不合要求的**（Desk 卡 c-485b067c20）：字号 / 线宽逐个元素判页面上的值，不合的改到最近的界限，合要求的不动；
样式只改它自己写着且出界的值与字体。

**与桌面唯一的差别**（维护者 Desk 卡 c-ec90c64989，方案 C）：样式内容要变、画布又跟随着一套样式时，桌面原地改那套样式；
这里**新建一套专用样式**再绑定，不改任何已有样式。样式内容不用变时两侧都只写画布。

先出方案（`preview`，只读），用户同意后 `apply`：同一份计算、核 `base_revision` 与 `echo_digest`，建样式 → 写排版；
写排版失败就删掉刚建的样式。撤销走 `layoutannotate.undo`：还原排版后由 `release_style` 删掉那套样式（改过 / 别处在用则保留）。

纯标准库 + 引擎；不碰 Flask、不起 worker、不联网（manifest 由调用方渲好给进来）。
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from . import config, doclock, layoutannotate as la, layoutdir, layoutexport, profilestore

__all__ = ["AdjustError", "apply", "preview", "release_style"]

#: 字号类 / 线宽类 / 带字体的角色（`journalStyle.ts` 的 FONT_SIZE_SLOTS / LINE_WIDTH_SLOTS / FONT_FAMILY_ROLES）
FONT_SIZE_SLOTS = (
    ("text", "fontsize"),
    ("title", "fontsize"),
    ("axis_label", "fontsize"),
    ("ticks", "fontsize"),
    ("legend", "fontsize"),
    ("colorbar", "tick_fontsize"),
)
LINE_WIDTH_SLOTS = (
    ("line", "linewidth"),
    ("errorbar", "linewidth"),
    ("axes", "spine_linewidth"),
    ("ticks", "width"),
)
FONT_FAMILY_ROLES = ("text", "title", "axis_label", "ticks", "legend_text")

#: 以页面 pt 计的属性（`stylePresets.PAGE_PT_PROPS`）
PAGE_PT_PROPS = frozenset(
    {
        "fontsize",
        "title_fontsize",
        "tick_fontsize",
        "linewidth",
        "spine_linewidth",
        "handle_linewidth",
        "frame_linewidth",
        "outline_width",
        "width",
        "minor_width",
        "length",
        "minor_length",
        "markersize",
        "capsize",
        "cap_thickness",
        "spine_top_linewidth",
        "spine_right_linewidth",
        "spine_bottom_linewidth",
        "spine_left_linewidth",
        "grid_linewidth",
        "bbox_linewidth",
        "stroke_width",
        "handle_markersize",
        "axline_width",
        "arrow_width",
        "arrow_head",
        "mutation_scale",
        "labelpad",
    }
)

GENERIC_FAMILIES = ("serif", "sans-serif", "monospace")

#: `manifest_of(子图对象) -> (manifest, None) | (None, 原因码)`：带这张子图现有 override 渲出来的那份
ManifestOf = Callable[[dict], tuple[dict | None, str | None]]


class AdjustError(Exception):
    def __init__(self, code: str, **detail: object) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


# ------------------------------------------------------------------ 数值与比较


def _number(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _tidy(v: float):
    """整数值的浮点写成整数（与前端 JSON 写出来的一样）。"""
    return int(v) if isinstance(v, float) and v.is_integer() else v


def _to_fixed2(v: float):
    """JS `Number(v.toFixed(2))`：按二进制真值就近，正好半格往上。"""
    return _tidy(float(Decimal(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)))


def _round2(v: float):
    """JS `Math.round(v * 100) / 100`。"""
    return _tidy(math.floor(v * 100 + 0.5) / 100)


def to_script(prop: str, value, scale: float):
    if prop not in PAGE_PT_PROPS or not _number(value):
        return value
    if not math.isfinite(scale) or scale <= 0 or scale == 1:
        return value
    return _to_fixed2(value / scale)


def to_page(prop: str, value, scale: float):
    if prop not in PAGE_PT_PROPS or not _number(value):
        return value
    if not math.isfinite(scale) or scale <= 0 or scale == 1:
        return value
    return _to_fixed2(value * scale)


def _canonical(value) -> str:
    """`specBinding.sameRules` 的规范串：键序无关，`9` 与 `9.0` 同一个数。"""

    def norm(v):
        if isinstance(v, float):
            return _tidy(v)
        if isinstance(v, dict):
            return {k: norm(x) for k, x in v.items()}
        if isinstance(v, list):
            return [norm(x) for x in v]
        return v

    return json.dumps(norm(value), sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _same_reading(a, b) -> bool:
    if _number(a) and _number(b):
        return abs(a - b) < 0.005
    return _canonical(a) == _canonical(b)


# ------------------------------------------------------------------ 字体值


def _font_choice(value) -> dict | None:
    """`figureFontChoice.figureFontChoice`。"""
    if not isinstance(value, dict) or "primary" not in value:
        return None
    primary = value.get("primary")
    if not (
        primary is None
        or isinstance(primary, str)
        or (isinstance(primary, list) and all(isinstance(x, str) for x in primary))
    ):
        return None
    fallback = value.get("fallback")
    if not isinstance(fallback, str) or not fallback:
        return None
    return {"primary": primary, "fallback": fallback}


def _change_primary(value, nxt: str):
    """`changeFigureFont(value, 'primary', nxt)`。"""
    choice = _font_choice(value)
    fallback = choice["fallback"] if choice else None
    return {"primary": nxt, "fallback": fallback} if fallback else nxt


def _family_name(value) -> str | None:
    choice = _font_choice(value)
    if choice:
        value = choice["primary"]
    if isinstance(value, list):
        value = value[0] if value else None
    return value.strip() if isinstance(value, str) and value.strip() else None


def renderable_families(manifests: list[dict]) -> list[str]:
    """本机画得出的字体（`figureFamilyOptions` 的 options 减 unavailable）。"""
    out: dict[str, None] = dict.fromkeys(GENERIC_FAMILIES)
    for manifest in manifests:
        preferred: dict[str, None] = {}
        unavailable: set[str] = set()
        for el in manifest.get("elements") or []:
            for f in el.get("editable") or []:
                if f.get("prop") != "fontfamily":
                    continue
                preferred.update(dict.fromkeys(f.get("options") or []))
                unavailable.update(f.get("options_unavailable") or [])
        machine = manifest.get("font_families") or []
        missing = unavailable - set(machine)
        for name in [*preferred, *machine]:
            if name not in missing:
                out[name] = None
    return list(out)


# ------------------------------------------------------------------ 要改什么（`lib/journalStyle`）


def journal_targets(binding: dict | None) -> dict | None:
    if not isinstance(binding, dict):
        return None
    ref, src = binding.get("journalRef"), binding.get("journalSources")
    if not ref or not isinstance(src, dict):
        return None

    def num(key: str):
        s = src.get(key)
        if (
            isinstance(s, dict)
            and not s.get("unset")
            and _number(s.get("value"))
            and s["value"] > 0
        ):
            return s["value"]
        return None

    latin_src = src.get("font_family.latin_accepted")
    latin = None
    if (
        isinstance(latin_src, dict)
        and not latin_src.get("unset")
        and isinstance(latin_src.get("value"), list)
        and latin_src["value"]
    ):
        latin = [x for x in latin_src["value"] if isinstance(x, str) and x.strip()]
    t = {
        "journal": ref.get("label"),
        "minPt": num("min_effective_font_size_pt"),
        "maxPt": num("max_font_size_pt"),
        "latin": latin or None,
        "minLinePt": num("info.min_line_width_pt"),
    }
    if t["minPt"] is not None and t["maxPt"] is not None and t["minPt"] > t["maxPt"]:
        t["minPt"] = t["maxPt"] = None
    if all(t[k] is None for k in ("minPt", "maxPt", "latin", "minLinePt")):
        return None
    return t


def _bound_of(v, lo, hi):
    """出界的值该改到哪个界限；在界内 = None。"""
    if lo is not None and v < lo - 1e-6:
        return _round2(lo)
    if hi is not None and v > hi + 1e-6:
        return _round2(hi)
    return None


def journal_edits(
    style: dict | None,
    elements: list[dict],
    texts: list[dict],
    renderable: list[str],
    t: dict | None,
) -> dict:
    """`journalStyle.journalStyleEdits`：`{edits, styleWrites, patches, texts, kept}`。

    `elements`：`{panel, gid, role, prop, value（脚本值）, scale, protected}`。"""
    out: dict = {"edits": [], "styleWrites": [], "patches": [], "texts": [], "kept": []}
    if not t:
        return out
    el = (style or {}).get("element") or {}

    def own_of(role: str, prop: str):
        return (el.get(role) or {}).get(prop)

    def sizes(role: str, prop: str, lo, hi, positive_only: bool) -> None:
        entries: dict = {}

        def note(to, start) -> None:
            entries.setdefault(
                to,
                {
                    "kind": "element",
                    "role": role,
                    "prop": prop,
                    "value": to,
                    "from": _round2(start),
                },
            )

        for e in elements:
            if e["role"] != role or e["prop"] != prop:
                continue
            value = e["value"]
            if not _number(value) or (positive_only and value <= 0):
                continue
            page = to_page(prop, value, e["scale"])
            to = _bound_of(page, lo, hi)
            if to is None:
                continue
            script = to_script(prop, to, e["scale"])
            # 两位小数的换算回来已经是此刻的值：再写一次什么都不变
            if _same_reading(value, script):
                continue
            if e["protected"]:
                out["kept"].append({"panel": e["panel"], "gid": e["gid"], "prop": prop})
                continue
            out["patches"].append(
                {"panel": e["panel"], "gid": e["gid"], "prop": prop, "value": script}
            )
            note(to, page)
        own = own_of(role, prop)
        if _number(own) and not (positive_only and own <= 0):
            to = _bound_of(own, lo, hi)
            if to is not None:
                out["styleWrites"].append(
                    {"kind": "element", "role": role, "prop": prop, "value": to}
                )
                note(to, own)
        out["edits"] += entries.values()

    if t["minPt"] is not None or t["maxPt"] is not None:
        for role, prop in FONT_SIZE_SLOTS:
            sizes(role, prop, t["minPt"], t["maxPt"], False)
        # 画布标注只抬下限
        if t["minPt"] is not None:
            to, start = _round2(t["minPt"]), None
            for text in texts:
                if _bound_of(text["sizePt"], t["minPt"], None) is None:
                    continue
                out["texts"].append({"id": text["id"], "sizePt": to})
                start = text["sizePt"] if start is None else start
            own = ((style or {}).get("annotation") or {}).get("sizePt")
            if _number(own) and _bound_of(own, t["minPt"], None) is not None:
                out["styleWrites"].append({"kind": "annotation", "prop": "sizePt", "value": to})
                start = own if start is None else start
            if start is not None:
                out["edits"].append(
                    {"kind": "annotation", "prop": "sizePt", "value": to, "from": _round2(start)}
                )

    if t["minLinePt"] is not None:
        for role, prop in LINE_WIDTH_SLOTS:
            sizes(role, prop, t["minLinePt"], None, True)

    if t["latin"]:
        accepted = {x.lower() for x in t["latin"]}
        have = {x.lower(): x for x in renderable}
        pick = next((have[x.lower()] for x in t["latin"] if x.lower() in have), None)
        if pick:
            for role in FONT_FAMILY_ROLES:
                own = own_of(role, "fontfamily")
                raw = (
                    [own]
                    if own is not None
                    else [
                        e["value"]
                        for e in elements
                        if e["role"] == role and e["prop"] == "fontfamily"
                    ]
                )
                known = [n for n in map(_family_name, raw) if n]
                if not known or all(n.lower() in accepted for n in known):
                    continue
                start = next(n for n in known if n.lower() not in accepted)
                out["styleWrites"].append(
                    {"kind": "element", "role": role, "prop": "fontfamily", "value": pick}
                )
                out["edits"].append(
                    {
                        "kind": "element",
                        "role": role,
                        "prop": "fontfamily",
                        "value": pick,
                        "from": start,
                    }
                )
    return out


# ------------------------------------------------------------------ 画布取数


def _objects(canvas: dict, kind: str) -> list[dict]:
    return [o for o in canvas.get("objects") or [] if isinstance(o, dict) and o.get("type") == kind]


def _script_panels(canvas: dict) -> list[dict]:
    return [o for o in _objects(canvas, "panel") if o.get("script")]


def _is_sub_label(o: dict) -> bool:
    text = str(o.get("text") or "").strip()
    return (
        len(text) == 3
        and text[0] == "("
        and text[2] == ")"
        and text[1].isascii()
        and text[1].isalpha()
    )


def _field(el: dict, prop: str) -> dict | None:
    return next((f for f in el.get("editable") or [] if f.get("prop") == prop), None)


def observe(canvas: dict, manifests: dict, style: dict | None) -> list[dict]:
    """图上看到的元素（`journalStyle.observe`）。`style`：画布跟随的样式内容（没跟随 = None）。"""
    slots = [*FONT_SIZE_SLOTS, *LINE_WIDTH_SLOTS, *((r, "fontfamily") for r in FONT_FAMILY_ROLES)]
    binding = canvas.get("style")
    following = isinstance(binding, dict) and not binding.get("detached")
    out: list[dict] = []
    for panel in _objects(canvas, "panel"):
        manifest = manifests.get(panel.get("id"))
        if panel.get("hidden") or not manifest:
            continue
        scale = layoutexport.panel_scale(panel)
        overrides = panel.get("overrides") or []

        def push(gid, role, prop, value, *, panel=panel, scale=scale, overrides=overrides):
            out.append(
                {
                    "panel": panel.get("id"),
                    "gid": gid,
                    "role": role,
                    "prop": prop,
                    "value": value,
                    "scale": scale,
                    "protected": following
                    and _effective(overrides, gid, prop) >= 0
                    and _owned_live(binding, panel, gid, prop) is None,
                }
            )

        elements = manifest.get("elements") or []
        legend_without_size = False
        for el in elements:
            if el.get("role") == "legend" and _field(el, "fontsize") is None:
                legend_without_size = True
            for role, prop in slots:
                if el.get("role") != role:
                    continue
                f = _field(el, prop)
                if f is not None and f.get("value") is not None:
                    push(el.get("gid"), role, prop, f["value"])
        # 样式写了图例字号时，没有字号字段的图例看它的图例项（与样式的落点一致）
        if (
            legend_without_size
            and (((style or {}).get("element") or {}).get("legend") or {}).get("fontsize")
            is not None
        ):
            for el in elements:
                f = _field(el, "fontsize") if el.get("role") == "legend_text" else None
                if f is not None and f.get("value") is not None:
                    push(el.get("gid"), "legend", "fontsize", f["value"])
    return out


def journal_texts(canvas: dict) -> list[dict]:
    return [
        {"id": o.get("id"), "sizePt": o.get("sizePt")}
        for o in _objects(canvas, "text")
        if not o.get("hidden") and not _is_sub_label(o) and _number(o.get("sizePt"))
    ]


# ------------------------------------------------------------------ 新样式的内容


def _font_style_data(writes: list[dict]) -> dict | None:
    """没跟随样式时新建的那套：只含字体（字号 / 线宽逐个元素写，不进样式）。"""
    element = {
        e["role"]: {"fontfamily": e["value"]}
        for e in writes
        if e["kind"] == "element" and e["prop"] == "fontfamily"
    }
    return {"element": element, "pt_basis": "page"} if element else None


def _with_edit(data: dict, e: dict) -> dict:
    """`styleBinding.withEdit`：旧样式（没有 `pt_basis`）第一次被改时升级成按页面 pt 记。"""
    nxt = copy.deepcopy(data)
    nxt["pt_basis"] = "page"
    if e["kind"] == "element":
        element = nxt.get("element") or {}
        role = dict(element.get(e["role"]) or {})
        old, value = role.get(e["prop"]), e["value"]
        if e["prop"] == "fontfamily" and isinstance(value, str) and _font_choice(old):
            value = _change_primary(old, value)
        role[e["prop"]] = value
        element[e["role"]] = role
        nxt["element"] = element
    else:
        nxt["annotation"] = {**(nxt.get("annotation") or {}), e["prop"]: e["value"]}
    return nxt


def font_delta(prev: dict | None, nxt: dict) -> dict:
    """样式里要按角色铺到画布上的只有字体：`role → 值`，相对 `prev` 变了的那些（`presetDelta` 的字体部分）。"""
    before = (prev or {}).get("element") or {}
    out: dict = {}
    for role, props in (nxt.get("element") or {}).items():
        if "fontfamily" not in props:
            continue
        old = before.get(role) or {}
        if prev is not None and "fontfamily" in old:
            if _canonical(old["fontfamily"]) == _canonical(props["fontfamily"]):
                continue
        out[role] = props["fontfamily"]
    return out


# ------------------------------------------------------------------ 样式落到画布


def _effective(overrides: list, gid: str, prop: str) -> int:
    for i in range(len(overrides) - 1, -1, -1):
        if overrides[i].get("gid") == gid and overrides[i].get("prop") == prop:
            return i
    return -1


def _plan_panel(fonts: dict, manifest: dict) -> tuple:
    """一张图上字体要写的 `(patches, unmappable)`（`planStyle` 的字体部分）。"""
    patches: list[dict] = []
    unmappable: list[dict] = []
    elements = manifest.get("elements") or []

    def cannot(el: dict, reason: str) -> None:
        unmappable.append(
            {
                "gid": el.get("gid"),
                "element": el.get("label"),
                "prop": "fontfamily",
                "reason": reason,
            }
        )

    for role, value in fonts.items():
        for el in [e for e in elements if e.get("role") == role]:
            field = _field(el, "fontfamily")
            if field is None:
                cannot(el, "no_such_property")
                continue
            written = value
            if field.get("installed_family"):
                choice = _font_choice(value)
                if choice:
                    primary = choice["primary"]
                    written = primary[0] if isinstance(primary, list) and primary else primary
                elif isinstance(value, list):
                    written = value[0] if value else None
                if not isinstance(written, str) or not written:
                    cannot(el, "value_not_supported")
                    continue
            elif (
                field.get("strict_options")
                and (not isinstance(value, str) or value not in (field.get("options") or []))
            ) or (_font_choice(value) and not field.get("font_fallback_selection")):
                cannot(el, "value_not_supported")
                continue
            patches.append({"gid": el["gid"], "prop": "fontfamily", "value": written})

    if fonts.get("legend_text") is not None:
        for el in elements:
            title = (_field(el, "title") or {}).get("value") if el.get("role") == "legend" else None
            if isinstance(title, str) and title.strip():
                cannot(el, "legend_title_font")
    return patches, unmappable


def _current(panel: dict, manifest: dict, gid: str, prop: str):
    """此刻的值：生效的 override，没有就是 manifest 报的值。"""
    overrides = panel.get("overrides") or []
    i = _effective(overrides, gid, prop)
    if i >= 0:
        return overrides[i].get("value")
    el = next((e for e in manifest.get("elements") or [] if e.get("gid") == gid), None)
    return (_field(el, prop) or {}).get("value") if el else None


def _owned_live(style: dict | None, panel: dict, gid: str, prop: str) -> dict | None:
    """`styleOwned.ownedLive`：登记过，且那条 override 的值仍是样式写下的值。"""
    fig = f"{panel.get('id')}@{panel.get('fileId')}"
    entry = ((((style or {}).get("owned") or {}).get(fig) or {}).get(gid) or {}).get(prop)
    if entry is None:
        return None
    overrides = panel.get("overrides") or []
    i = _effective(overrides, gid, prop)
    if i < 0 or not _same_reading(overrides[i].get("value"), entry.get("value")):
        return None
    return entry


def style_plan(canvas: dict, manifests: dict, fonts: dict, *, keep_user_owned: bool) -> dict:
    """`changesFor(字体变化量, …)`：落到这张画布上，只留真会变的部分。"""
    style = canvas.get("style")
    panels, unmappable, kept = [], [], []
    for panel in _script_panels(canvas):
        manifest = manifests.get(panel.get("id"))
        if not manifest:
            continue
        patches, missed = _plan_panel(fonts, manifest)
        unmappable += [{"panel_id": panel.get("id"), **m} for m in missed]
        patches = [
            p
            for p in patches
            if not _same_reading(_current(panel, manifest, p["gid"], p["prop"]), p["value"])
        ]
        if keep_user_owned:
            overridden = {(o.get("gid"), o.get("prop")) for o in panel.get("overrides") or []}
            mine = [
                p
                for p in patches
                if (p["gid"], p["prop"]) not in overridden
                or _owned_live(style, panel, p["gid"], p["prop"]) is not None
            ]
            labels = {e.get("gid"): e.get("label") for e in manifest.get("elements") or []}
            kept += [
                {
                    "panel_id": panel.get("id"),
                    "gid": p["gid"],
                    "element": labels.get(p["gid"]),
                    "prop": p["prop"],
                    "reason": "hand_edited",
                }
                for p in patches
                if p not in mine
            ]
            patches = mine
        if patches:
            panels.append({"panel_id": panel.get("id"), "patches": patches})

    return {
        "panels": panels,
        "texts": [],
        "unmappable": unmappable,
        "kept": kept,
    }


def next_owned(canvas: dict, manifests: dict, plan: dict) -> dict | None:
    """写完之后的 `style.owned`（`ownedWrites` + `nextOwned`）：仍算数的旧登记 + 这一次写的。"""
    style = canvas.get("style")
    out: dict = {}

    def put(fig: str, gid: str, prop: str, entry: dict) -> None:
        out.setdefault(fig, {}).setdefault(gid, {})[prop] = entry

    by_fig = {f"{p.get('id')}@{p.get('fileId')}": p for p in _script_panels(canvas)}
    for fig, gids in ((style or {}).get("owned") or {}).items():
        panel = by_fig.get(fig)
        if panel is None:
            continue
        for gid, props in gids.items():
            for prop, entry in props.items():
                if _owned_live(style, panel, gid, prop) is not None:
                    put(fig, gid, prop, copy.deepcopy(entry))
    by_id = {p.get("id"): p for p in _script_panels(canvas)}
    for item in plan["panels"]:
        panel = by_id[item["panel_id"]]
        manifest = manifests.get(item["panel_id"]) or {}
        fields = {e.get("gid"): e for e in manifest.get("elements") or []}
        for p in item["patches"]:
            gid, prop = p["gid"], p["prop"]
            prev = _owned_live(style, panel, gid, prop)
            if prev is not None:
                base, known = prev.get("base"), "base" in prev
            else:
                f = (_field(fields[gid], prop) if gid in fields else None) or {}
                had = _effective(panel.get("overrides") or [], gid, prop) >= 0
                key = "value_original" if had else "value"
                base, known = f.get(key), key in f
            entry = {"value": p["value"], "base": base} if known else {"value": p["value"]}
            put(f"{panel.get('id')}@{panel.get('fileId')}", gid, prop, entry)
    return out or None


def _alias_clears(overrides: list, manifest: dict | None, patches: list) -> set:
    """一个量只留一个 override 地址（`lib/aliasOverrides.aliasClearPlan`）。"""
    if not manifest or not patches or not overrides:
        return set()
    by_gid = {e.get("gid"): e for e in manifest.get("elements") or []}
    written = {(p["gid"], p["prop"]) for p in patches}
    out: set = set()

    def clear(gid: str, prop: str) -> None:
        if (gid, prop) not in written and _effective(overrides, gid, prop) >= 0:
            out.add((gid, prop))

    def links(gid: str, prop: str) -> list:
        el = by_gid.get(gid) or {}
        if prop not in (el.get("alias_pure") or []):
            return []
        return ((el.get("alias_covers") or {}).get(prop) or {}).get(prop) or []

    for gid, prop in written:
        narrow = ((by_gid.get(gid) or {}).get("alias_covers") or {}).get(prop)
        if not narrow:
            continue
        for nprop, gids in narrow.items():
            for g in gids:
                clear(g, nprop)
        peers = [gid]
        for member in peers:
            for peer in links(member, prop):
                if peer not in peers and member in links(peer, prop):
                    peers.append(peer)
        for peer in peers[1:]:
            clear(peer, prop)
    for el in manifest.get("elements") or []:
        for bprop, narrow in (el.get("alias_covers") or {}).items():
            if bprop not in (el.get("alias_pure") or []):
                continue
            entries = [(g, nprop) for nprop, gids in narrow.items() for g in gids]
            if len(entries) == 1 and entries[0] in written:
                clear(el.get("gid"), bprop)
    return out


def _upsert(panel: dict, patches: list, manifest: dict | None) -> None:
    """`actions.upsertOverrides`：清别名、原地改生效的那条、只追加真正新的。"""
    overrides = list(panel.get("overrides") or [])
    clears = _alias_clears(overrides, manifest, patches)
    overrides = [o for o in overrides if (o.get("gid"), o.get("prop")) not in clears]
    for p in patches:
        i = _effective(overrides, p["gid"], p["prop"])
        prior = overrides[i].get("value") if i >= 0 else None
        value = p["value"]
        if p["prop"] == "fontfamily" and isinstance(value, str) and _font_choice(prior):
            value = _change_primary(prior, value)
        if i >= 0:
            overrides[i] = {**overrides[i], **p, "value": value}
        else:
            overrides.append({**p, "value": value})
    panel["overrides"] = overrides


def write_adjust(
    canvas: dict, manifests: dict, plan: dict, style_id: str | None, data: dict | None
) -> None:
    """把计划写进画布（原地改）：桌面那一次 commit。`data` 给了 = 画布改绑到 `style_id`。"""
    binding = canvas.get("style")
    following = isinstance(binding, dict) and not binding.get("detached")
    # 写 override 之前量基线
    owned = next_owned(canvas, manifests, plan) if data is not None or following else None
    by_id = {o.get("id"): o for o in canvas.get("objects") or [] if isinstance(o, dict)}
    if data is not None:
        style: dict = {"id": style_id, "snapshot": copy.deepcopy(data)}
        if owned:
            style["owned"] = owned
        canvas["style"] = style
    elif following:
        if owned:
            binding["owned"] = owned
        else:
            binding.pop("owned", None)
    for item in plan["panels"]:
        _upsert(by_id[item["panel_id"]], item["patches"], manifests.get(item["panel_id"]))
    for item in plan["texts"]:
        by_id[item["id"]]["sizePt"] = item["set"]["sizePt"]


def compute(canvas: dict, manifests: dict, library_data: dict | None) -> dict | None:
    """纯计算：这张画布按期刊要调什么。`library_data` = 样式库里画布跟随那条的现值（没有 = None）。

    回 `{journal, edits, following, data, plan, style_writes}`；期刊没写相关要求 = None。`edits` 空 = 都合要求。
    `data` = None 表示样式不用动，只写画布。"""
    targets = journal_targets(canvas.get("profile"))
    if not targets:
        return None
    style = canvas.get("style")
    following = style if isinstance(style, dict) and not style.get("detached") else None
    current = None
    if following:
        current = library_data if library_data is not None else following.get("snapshot") or {}
    rendered = [manifests[k] for k in sorted(manifests) if manifests[k]]
    found = journal_edits(
        current,
        observe(canvas, manifests, current),
        journal_texts(canvas),
        renderable_families(rendered),
        targets,
    )
    data, fonts = None, {}
    if following and found["styleWrites"]:
        data = current
        for e in found["styleWrites"]:
            data = _with_edit(data, e)
        data = profilestore._validate_data("style", data)  # noqa: SLF001 — 与存进库的那一份同一次清洗
        snapshot = following.get("snapshot") or {}
        reinterpreted = snapshot.get("pt_basis") != "page" and data.get("pt_basis") == "page"
        fonts = font_delta(None if reinterpreted else snapshot, data)
    elif not following:
        data = _font_style_data(found["styleWrites"])
        if data is not None:
            data = profilestore._validate_data("style", data)  # noqa: SLF001
            fonts = font_delta(None, data)
    plan = style_plan(canvas, manifests, fonts, keep_user_owned=following is not None)

    # 逐处写入并进计划（同一个 (gid, prop) 以逐处的为准）
    panels = {item["panel_id"]: list(item["patches"]) for item in plan["panels"]}
    for p in found["patches"]:
        rest = [
            x for x in panels.get(p["panel"], []) if (x["gid"], x["prop"]) != (p["gid"], p["prop"])
        ]
        panels[p["panel"]] = [*rest, {k: p[k] for k in ("gid", "prop", "value")}]
    plan["panels"] = [{"panel_id": pid, "patches": v} for pid, v in panels.items()]
    plan["texts"] += [{"id": t["id"], "set": {"sizePt": t["sizePt"]}} for t in found["texts"]]
    labels = {
        (pid, e.get("gid")): e.get("label")
        for pid, m in manifests.items()
        for e in (m or {}).get("elements") or []
    }
    plan["kept"] += [
        {
            "panel_id": k["panel"],
            "gid": k["gid"],
            "element": labels.get((k["panel"], k["gid"])),
            "prop": k["prop"],
            "reason": "hand_edited",
        }
        for k in found["kept"]
    ]
    return {
        "journal": targets["journal"],
        "edits": found["edits"],
        "following": following is not None,
        "style_writes": found["styleWrites"],
        "data": data,
        "plan": plan,
    }


# ------------------------------------------------------------------ 服务：预览 / 应用 / 撤销时删样式


def _open(project, layout: str, canvas_id, base_revision) -> tuple:
    lay = la.open_layout(project, layout)
    if base_revision and doclock.revision_conflict(base_revision, lay.revision):
        raise la.LayoutError("layout_changed", revision=lay.revision)
    canvas = la._canvas(lay.doc, canvas_id)  # noqa: SLF001 — 同一份画布选择
    if not journal_targets(canvas.get("profile")):
        binding = canvas.get("profile")
        if not (isinstance(binding, dict) and binding.get("journalRef")):
            raise AdjustError("journal_not_set")
    return lay, canvas


def _measure(canvas: dict, manifest_of: ManifestOf) -> tuple[dict, list[dict]]:
    manifests: dict = {}
    unmeasured: list[dict] = []
    for panel in _objects(canvas, "panel"):
        manifest, why = manifest_of(panel) if panel.get("script") else (None, "no_script")
        if manifest:
            manifests[panel.get("id")] = manifest
        else:
            unmeasured.append({"panel_id": panel.get("id"), "reason": why or "no_manifest"})
    return manifests, unmeasured


def _library_data(canvas: dict) -> dict | None:
    style = canvas.get("style")
    if not isinstance(style, dict) or style.get("detached"):
        return None
    record = profilestore.get_profile("style", str(style.get("id")))
    return record["data"] if record else None


def _style_name(journal: str) -> str:
    """新样式的默认名 = 期刊名（与桌面没跟随样式时新建的那份同名）；重名按样式库的规矩加序号。"""
    taken = {r["display_name"] for r in profilestore.list_profiles("style")}
    return profilestore._unique_name(journal, taken)  # noqa: SLF001


def _build(project, layout: str, manifest_of: ManifestOf, canvas_id, base_revision) -> tuple:
    lay, canvas = _open(project, layout, canvas_id, base_revision)
    manifests, unmeasured = _measure(canvas, manifest_of)
    result = compute(canvas, manifests, _library_data(canvas))
    out: dict = {
        "layout": layout,
        "canvas_id": canvas.get("id"),
        "base_revision": lay.revision,
        "journal": (canvas.get("profile") or {}).get("journalRef", {}).get("label"),
        "cannot_change": list(unmeasured),
    }
    if not result or not result["edits"]:
        out["nothing_to_change"] = True
        out["reason"] = "journal_has_no_requirements" if result is None else "already_meets"
        if result:
            visible = [o for o in _objects(canvas, "panel") if not o.get("hidden")]
            refs = {o.get("id"): f"P{i}" for i, o in enumerate(visible, start=1)}
            files = {o.get("id"): o.get("fileId") for o in visible}
            out["cannot_change"] += [
                {"ref": refs.get(k["panel_id"]), "file": files.get(k["panel_id"]), **k}
                for k in result["plan"]["kept"]
            ]
        return lay, canvas, manifests, None, out

    plan = result["plan"]
    visible = [o for o in _objects(canvas, "panel") if not o.get("hidden")]
    refs = {o.get("id"): f"P{i}" for i, o in enumerate(visible, start=1)}
    panels = {o.get("id"): o for o in _objects(canvas, "panel")}

    def figure(pid) -> dict:
        panel = panels.get(pid) or {}
        return {
            "panel_id": pid,
            "ref": refs.get(pid),
            "file": panel.get("fileId"),
            **({"hidden": True} if panel.get("hidden") else {}),
        }

    figures = []
    for item in plan["panels"]:
        panel = panels[item["panel_id"]]
        manifest = manifests[item["panel_id"]]
        labels = {e.get("gid"): e.get("label") for e in manifest.get("elements") or []}
        scale = layoutexport.panel_scale(panel)
        figures.append(
            {
                **figure(item["panel_id"]),
                "changes": [
                    {
                        "element": labels.get(p["gid"]),
                        "gid": p["gid"],
                        "prop": p["prop"],
                        "from": to_page(
                            p["prop"], _current(panel, manifest, p["gid"], p["prop"]), scale
                        ),
                        "to": to_page(p["prop"], p["value"], scale),
                    }
                    for p in item["patches"]
                ],
            }
        )
    texts = {o.get("id"): o for o in _objects(canvas, "text")}
    cannot = [{**figure(u["panel_id"]), "reason": u["reason"]} for u in unmeasured]
    # 标题本身是一个可改字体的图例文字元素（`<图例>.title`）时，这次已经写到它了：不再报「图例标题改不了」
    written = {
        (item["panel_id"], p["gid"])
        for item in plan["panels"]
        for p in item["patches"]
        if p["prop"] == "fontfamily"
    }
    missed = [
        m
        for m in plan["unmappable"]
        if not (
            m["reason"] == "legend_title_font" and (m["panel_id"], f"{m['gid']}.title") in written
        )
    ]
    cannot += [{**figure(m["panel_id"]), **m} for m in [*missed, *plan["kept"]]]
    data = result["data"]
    name = _style_name(result["journal"]) if data is not None else None
    out.update(
        {
            **({"style_name": name} if name else {}),
            "style_values": [
                {k: e[k] for k in ("kind", "role", "prop", "value") if k in e}
                for e in result["style_writes"]
                if data is not None
            ],
            "figures": figures,
            "canvas_texts": [
                {
                    "id": t["id"],
                    "text": str(texts[t["id"]].get("text") or "")[:40],
                    "changes": [
                        {"prop": k, "from": texts[t["id"]].get(k), "to": v}
                        for k, v in t["set"].items()
                    ],
                }
                for t in plan["texts"]
            ],
            "cannot_change": cannot,
            "replaces_style_binding": result["following"] and data is not None,
        }
    )
    digest_source = [canvas.get("id"), name, data, plan]
    out["echo_digest"] = hashlib.sha256(_canonical(digest_source).encode("utf-8")).hexdigest()[:16]
    return lay, canvas, manifests, result, out


def preview(
    project: str | Path,
    layout: str,
    manifest_of: ManifestOf,
    *,
    canvas_id: str | None = None,
    base_revision: str | None = None,
) -> dict:
    """只读：按期刊要改什么。没有可改的回 `nothing_to_change`。"""
    return _build(project, layout, manifest_of, canvas_id, base_revision)[4]


def apply(
    project: str | Path,
    layout: str,
    manifest_of: ManifestOf,
    *,
    base_revision: str,
    echo_digest: str,
    canvas_id: str | None = None,
) -> dict:
    """重算、核 `echo_digest`，（样式内容要变时）建一套新样式，写进排版：一次写入、一个撤销副本；写不进就删掉刚建的样式。"""
    lay, canvas, manifests, result, out = _build(
        project, layout, manifest_of, canvas_id, base_revision
    )
    if result is None or out.get("echo_digest") != echo_digest:
        raise AdjustError("echo_mismatch")
    data = result["data"]
    record = (
        profilestore.create_profile("style", data, out["style_name"]) if data is not None else None
    )

    def mutate(target: dict) -> None:
        write_adjust(
            target,
            manifests,
            result["plan"],
            record["id"] if record else None,
            record["data"] if record else None,
        )

    try:
        after, token = la.write_canvas(
            project,
            layout,
            lay,
            canvas.get("id"),
            mutate,
            undo_extra={"created_style": {"id": record["id"], "revision": record["revision"]}}
            if record
            else None,
        )
    except BaseException:
        if record:
            profilestore.delete_profile("style", record["id"])
        raise
    out.update({"written": True, "revision": after, "undo_token": token})
    if record:
        out["style"] = {"id": record["id"], "name": record["display_name"]}
    out.pop("echo_digest")
    out.pop("base_revision")
    return out


def _style_in_use(project: Path, style_id: str) -> bool:
    """这套样式还被哪份排版引用着吗：当前项目 + 最近项目的全部排版（含每一页）。读不了的排版按「在用」算。"""
    needle = json.dumps(style_id).encode("utf-8")
    roots = [Path(project), *(Path(e["path"]) for e in config.recent_projects())]
    seen: set = set()
    for root in roots:
        if root in seen:
            continue
        seen.add(root)
        base = config.project_store_dir(root)
        if not base.is_dir() or base.is_symlink():
            continue
        for loc in layoutdir.list_layouts(base):
            if loc.read_path is None:
                continue
            try:
                if needle in loc.read_path.read_bytes():
                    return True
            except OSError:
                return True
    return False


def release_style(project: str | Path, created: dict) -> dict:
    """撤销一次调整之后处理它新建的样式：没人改过、没别处在用 = 删；否则保留并说原因。"""
    record = profilestore.get_profile("style", str(created.get("id")))
    if record is None:
        return {"removed": False, "kept_because": "already_deleted"}
    out = {"id": record["id"], "name": record["display_name"], "removed": False}
    if record["revision"] != created.get("revision"):
        return {**out, "kept_because": "modified"}
    if _style_in_use(Path(project), record["id"]):
        return {**out, "kept_because": "in_use"}
    try:
        profilestore.delete_profile("style", record["id"])
    except (OSError, profilestore.ProfileStoreError):
        return {**out, "kept_because": "delete_failed"}
    return {**out, "removed": True}
