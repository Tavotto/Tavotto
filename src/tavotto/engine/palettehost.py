"""推荐配色开放给宿主插件（ADR 0248 第 5 期，工具 `tavotto_palette`：`mode = list | apply`）。

只做一张打开的图（会话）的事：**色值**来自 `engine/palettes`（与桌面同一份目录），**哪些元素是数据系列、槽怎么分、
哪一格算用户手改过、写哪几条 override** 来自 `engine/paletteplan`（前端的同源对），排序与色觉判定来自
`engine/palettecolor`。本模块只把它们接到「一个会话 = 一张面板」上；不写任何东西——写入走桥的 `apply_overrides`。

画布级色键表：会话绑定着排版子图时，调用方把那张画布的 `colorKeys`（与样式登记 `style.owned`）传进来，同名系列
沿用画布上已有的槽、画布样式写的颜色让配色接手；没有绑定就是一张空表。合并建议与中性灰确认是界面里的动作，这里不做。

纯标准库 + 引擎，不碰 Flask、不起 worker。
"""

from __future__ import annotations

from . import palettecolor as pc, paletteplan as pp, palettes

MODES = ("list", "apply")
#: 单张图的「面板 id」：色键表里的 `owned` 按面板记，没有排版绑定时就用这一个
SESSION_PANEL = "session"
#: 会话上记「配色写过哪些值」的上限（落盘记录里的线索）
OWNED_HISTORY_LIMIT = 512
#: `series` 列表最多回几条（超出只给总数）
SERIES_LIMIT = 40

CODE_UNKNOWN_PALETTE = "palette_unknown"
CODE_NO_SERIES = "palette_no_series"
CODE_TOO_FEW_COLORS = "palette_too_few_colors"
ERROR_CODES = (CODE_UNKNOWN_PALETTE, CODE_NO_SERIES, CODE_TOO_FEW_COLORS)


class PaletteHostError(Exception):
    def __init__(self, code: str, **detail) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


def _same(a, b) -> bool:
    return isinstance(a, str) and isinstance(b, str) and a.lower() == b.lower()


def style_yields(style_owned: dict | None):
    """画布样式写下、仍归样式的那一格不算用户手改（前端 `styleOwned.ownedLive`）。`style_owned` = 这个面板的 `{gid: {prop: {value}}}`。"""

    def yields(panel: dict, gid: str, prop: str) -> bool:
        e = ((style_owned or {}).get(gid) or {}).get(prop)
        if not isinstance(e, dict):
            return False
        o = pp.effective_override(panel["overrides"], gid, prop)
        return o is not None and _same(o.get("value"), e.get("value"))

    return yields


def _state(
    manifest: dict, overrides: list, table_raw: object, history: list, panel_id: str
) -> dict:
    """这张图此刻的系列、色键表、组与「配色写的」登记。"""
    stored = pp.read_table(table_raw)
    table = stored or {"version": 1, "scheme": "", "keys": [], "owned": []}
    owned = [o for o in table["owned"] if o["panel"] != panel_id]
    marks = [o for o in table["owned"] if o["panel"] == panel_id] + [
        {**h, "panel": panel_id} for h in history or []
    ]
    mine: dict[tuple, dict] = {}
    for m in marks:
        cur = pp.effective_override(overrides, m["gid"], m["prop"])
        if cur is not None and _same(cur.get("value"), m.get("value")):
            mine[(m["gid"], m["prop"])] = {
                "panel": panel_id,
                "gid": m["gid"],
                "prop": m["prop"],
                "value": cur["value"],
            }
    table = {**table, "owned": owned + list(mine.values())}
    series = pp.collect_series(manifest, panel_id)
    rec = pp.reconcile(table, series)
    return {
        "stored": stored,
        "series": series,
        "table": rec["table"],
        "groups": rec["groups"],
        "unlabeled": rec["unlabeled"],
        "mine": mine,
    }


def _no_series(manifest: dict) -> PaletteHostError:
    return PaletteHostError(CODE_NO_SERIES, unidentified=pp.unidentified(manifest))


def _slot_map(state: dict) -> dict[int, object]:
    """`id(series)` → 槽。"""
    out: dict[int, object] = {}
    for g in state["groups"]:
        for s in g["series"]:
            out[id(s)] = g["slot"]
    for u in pp.assign_unlabeled_slots(state["groups"], state["unlabeled"]):
        out[id(u["series"])] = u["slot"]
    return out


def _current_color(by_gid: dict, ref: dict):
    el = by_gid.get(ref["bars"][0] if ref.get("bars") else ref["gid"])
    f = next((f for f in (el or {}).get("editable") or [] if f.get("prop") == ref["prop"]), None)
    return f.get("value") if f else None


def _series_rows(manifest: dict, overrides: list, state: dict, yields, panel: dict) -> list[dict]:
    by_gid = {e["gid"]: e for e in manifest.get("elements") or []}
    slots = _slot_map(state)
    rows = []
    for s in state["series"]:
        if "followClass" in s:
            continue
        gids = s.get("bars") or [s["gid"]]
        edited = any(
            pp.effective_override(overrides, g, s["prop"]) is not None
            and (g, s["prop"]) not in state["mine"]
            and not yields(panel, g, s["prop"])
            for g in gids
        )
        row = {
            "gid": s["gid"],
            "role": s["role"],
            "name": s["name"],
            "prop": s["prop"],
            "color": _current_color(by_gid, s),
            "slot": slots.get(id(s)),
        }
        if s.get("bars"):
            row["bars"] = list(s["bars"])
        if "bodyClass" in s:
            row["body"] = True
        if edited:
            row["user_edited"] = True
        rows.append(row)
    return rows


def _palette_row(ranked: dict, sources: dict, recommended: str) -> dict:
    p = ranked["palette"]
    closest = ranked["closest"]
    row = {
        "id": p["id"],
        "name": p["name"],
        "source": sources.get(p["source"], {}).get("name", p["source"]),
        "license": p["license"],
        "kind": p["kind"],
        "colors": list(p["colors"]),
        "enough_colors": not ranked["tooFew"],
        # 正常 + 红弱 / 绿弱 / 蓝黄弱下任意两组色差都过门槛（桌面卡片上的「四种色觉下都能分开」）
        "distinct_in_all_vision": ranked["fits"],
        "min_delta_e": None if closest is None else round(closest["deltaE"], 1),
    }
    if closest is not None and not ranked["fits"]:
        row["closest_vision"] = closest["vision"]
    if ranked["lowContrast"]:
        row["low_contrast_on_white"] = ranked["lowContrast"]
    if ranked["mono"]:
        row["near_monochrome"] = True
    if p.get("style_of"):
        row["style_of"] = p["style_of"]
    if p["id"] == recommended:
        row["recommended"] = True
    return row


def list_palettes(
    manifest: dict,
    overrides: list,
    *,
    table: object = None,
    style_owned: dict | None = None,
    history: list | None = None,
    panel_id: str = SESSION_PANEL,
) -> dict:
    """可用配色（按桌面的推荐顺序）与这张图可上色的系列。只读。"""
    state = _state(manifest, overrides, table, history or [], panel_id)
    panel = {"id": panel_id, "overrides": overrides}
    yields = style_yields(style_owned)
    series = _series_rows(manifest, overrides, state, yields, panel)
    slots = pp.canvas_slots(state["groups"], state["unlabeled"])
    cat = palettes.catalog()
    recommended = pc.initial_scheme(slots, cat["palettes"])
    out = {
        "series": series[:SERIES_LIMIT],
        "series_count": len(series),
        "colors_needed": sum(1 for s in slots if isinstance(s, int)),
        "palettes": [
            _palette_row(r, cat["sources"], recommended)
            for r in pc.rank_palettes(slots, cat["palettes"])
        ],
    }
    if len(series) > SERIES_LIMIT:
        out["series_truncated"] = True
    if not series:
        out["unidentified"] = pp.unidentified(manifest)
    if state["stored"] and state["stored"]["scheme"]:
        out["canvas_scheme"] = state["stored"]["scheme"]
    return out


def plan_apply(
    manifest: dict,
    overrides: list,
    palette_id: str,
    *,
    table: object = None,
    style_owned: dict | None = None,
    history: list | None = None,
    panel_id: str = SESSION_PANEL,
) -> dict:
    """选用 `palette_id` 要写的东西：回 `{palette, patches（全量列表）, changes, removals, skipped, owned, canvas_scheme?}`。"""
    palette = palettes.palette(palette_id)
    if palette is None:
        raise PaletteHostError(CODE_UNKNOWN_PALETTE, palette_id=palette_id)
    state = _state(manifest, overrides, table, history or [], panel_id)
    if not state["series"]:
        raise _no_series(manifest)
    panel = {"id": panel_id, "overrides": overrides}
    plan = pp.plan_palette(
        state["table"],
        palette,
        state["groups"],
        [panel],
        unlabeled=state["unlabeled"],
        yields=style_yields(style_owned),
        covers=lambda _p, gid, prop: pp.alias_covered(manifest, gid, prop),
    )
    if plan["uncolored"]:
        slots = pp.canvas_slots(state["groups"], state["unlabeled"])
        numeric = [s for s in slots if isinstance(s, int)]
        fit = [
            r["palette"]["id"]
            for r in pc.rank_palettes(slots, palettes.catalog()["palettes"])
            if not r["tooFew"]
        ]
        raise PaletteHostError(
            CODE_TOO_FEW_COLORS,
            palette_id=palette_id,
            colors=len(palette["colors"]),
            colors_needed=max(numeric) + 1,
            alternatives=fit[:5],
        )
    entry = plan["panels"][0] if plan["panels"] else {"patches": [], "removals": []}
    new = pp.apply_writes(overrides, manifest, entry["patches"], entry["removals"])
    names = {s["gid"]: s["name"] for s in state["series"] if "followClass" not in s}
    out = {
        "palette": {
            "id": palette["id"],
            "name": palette["name"],
            "colors": list(palette["colors"]),
        },
        "patches": new,
        "changes": entry["patches"],
        "removals": entry["removals"],
        "skipped": [
            {"gid": s["gid"], "name": names.get(s["gid"], ""), "reason": "user_edited"}
            for s in plan["skipped"]
        ],
        "owned": [
            {"gid": o["gid"], "prop": o["prop"], "value": o["value"]}
            for o in plan["owned"]
            if o["panel"] == panel_id
        ],
    }
    scheme = state["stored"]["scheme"] if state["stored"] else ""
    if scheme:
        out["canvas_scheme"] = scheme
    return out


def extend_history(history: list, new: list) -> list:
    """配色写过的值累加（去重、有界）：撤销回上一套配色后，那几个值仍认得是配色写的、可以换。"""
    out = {pp.owned_key(o): o for o in [*(history or []), *new]}
    return list(out.values())[-OWNED_HISTORY_LIMIT:]
