"""推荐配色的系列判定与落成 override（ADR 0210 §四、§七）：`web/src/lib/palette/colorKeys.ts` + `plan.ts`
（以及它们用到的 `barColorGroups`、`aliasOverrides`）的 Python 同源。

**严格同源对**：哪些元素是数据系列、哪些跟着主体改、槽怎么分、哪一格算用户手改过，两侧必须逐项一致——
对拍向量 `tests/golden/palette_plan_vectors.json`（`tests/test_palette_plan.py` ↔
`web/src/lib/palette/plan.golden.test.ts`）。「这个元素是不是系列」的事实本身在引擎 manifest 里
（`engine/seriesrole`），两侧都只翻译不另判。向量里的字段名与 TS 相同（`panelId` / `bodyClass` / `followClass`）。

桌面独有、这里没有的：合并建议与中性灰的确认（用户在界面里点的）——色键表里已经存下的照用。
纯标准库。
"""

from __future__ import annotations

import json

from . import palettecolor as pc

#: 参与配色循环的系列角色 → 承接颜色的 prop（前端 `stylePresets.PALETTE_PROP`）
PALETTE_PROP = {"line": "color", "scatter": "facecolor", "bar_series": "facecolor"}
BODY_PROP = "facecolor"
_NULL = "null"


def _field(el: dict, prop: str) -> dict | None:
    return next((f for f in el.get("editable") or [] if f.get("prop") == prop), None)


def label_of(el: dict) -> str:
    f = _field(el, "label")
    v = f.get("value") if f else None
    return v if isinstance(v, str) else ""


def original_color(el: dict, prop: str) -> str | None:
    """脚本原色（有 override 时取 `value_original`），小写；不是字符串的不当作颜色。"""
    f = _field(el, prop)
    if f is None:
        return None
    v = f.get("value_original")
    if v is None:
        v = f.get("value")
    return v.lower() if isinstance(v, str) else None


def _axes_of(gid: str) -> str:
    return gid.split(".")[0]


def _editable(manifest: dict):
    by_gid = {e["gid"]: e for e in manifest.get("elements") or []}
    return lambda gid, prop: gid in by_gid and _field(by_gid[gid], prop) is not None


def bar_color_groups(el: dict, has) -> list[list[str]] | None:
    """脚本逐柱分了颜色的柱组：每种颜色一份各带那几根柱的 gid；整组同色 / 没有分组返回 None。"""
    if el.get("role") != "bar_series" or not el.get("palette_groups"):
        return None
    out: dict[int, list[str]] = {}
    for k, g in enumerate(el["palette_groups"]):
        gid = f"{el['gid']}.bar_{k}"
        if g >= 0 and has(gid, "facecolor"):
            out.setdefault(g, []).append(gid)
    groups = [out[g] for g in sorted(out)]
    return groups or None


def _target(el: dict):
    """这个元素在配色里承接颜色的那一格 `(prop, 是否主体)`；没有返回 None。"""
    if el.get("role") in ("fill", "patch") and el.get("palette_body") is True:
        return (BODY_PROP, True) if _field(el, BODY_PROP) else None
    prop = PALETTE_PROP.get(el.get("role"))
    if not prop or el.get("palette_series") is False or _field(el, prop) is None:
        return None
    return (prop, False)


def panel_refs(manifest: dict) -> tuple[list[dict], bool]:
    """一张面板里参与配色的格子（不含 `panelId`），以及有没有因为「图例对不上」放弃给主体上色。"""
    elements = manifest.get("elements") or []
    by_gid = {e["gid"]: e for e in elements}
    named_colors: dict[str, set] = {}
    for el in elements:
        t = _target(el)
        c = original_color(el, t[0]) if t and not t[1] and el.get("identity") else None
        if c is not None:
            named_colors.setdefault(_axes_of(el["gid"]), set()).add(c)

    def follows_body(e: dict) -> bool:
        src = (e.get("legend_entry") or {}).get("source_gid")
        src_el = by_gid.get(src) if src else None
        if src_el is not None:
            t = _target(src_el)
            return bool(t and t[1])
        c = original_color(e, "handle_color")
        return c is None or c not in named_colors.get(_axes_of(e["gid"]), set())

    bodies: dict[str, set] = {}
    legends: dict[str, list] = {}
    for el in elements:
        t = _target(el)
        ax = _axes_of(el["gid"])
        if t and t[1]:
            color = original_color(el, BODY_PROP)
            bodies.setdefault(ax, set()).add(color if color is not None else _NULL)
        elif (
            el.get("role") == "legend_text"
            and el.get("legend_entry") is not None
            and follows_body(el)
        ):
            legends.setdefault(ax, []).append(el)
    blocked_axes: set[str] = set()
    for ax, classes in bodies.items():
        entries = legends.get(ax, [])
        matched = any(original_color(e, "handle_color") in classes for e in entries)
        if len(classes) >= 2 and entries and not matched:
            blocked_axes.add(ax)

    def classes_of(ax: str):
        return None if ax in blocked_axes else bodies.get(ax)

    has = _editable(manifest)
    refs: list[dict] = []
    for el in elements:
        t = _target(el)
        if not t or (t[1] and _axes_of(el["gid"]) in blocked_axes):
            continue
        prop, body = t
        bars = None if body else bar_color_groups(el, has)
        if bars:
            for gids in bars:
                refs.append(
                    {
                        "gid": el["gid"],
                        "role": el["role"],
                        "prop": prop,
                        "name": label_of(el),
                        "bars": gids,
                    }
                )
            continue
        ref = {"gid": el["gid"], "role": el["role"], "prop": prop}
        if body:
            color = original_color(el, BODY_PROP)
            ref["bodyClass"] = color if color is not None else _NULL
        if el.get("identity") and not body:
            ref["identity"] = el["identity"]
        ref["name"] = label_of(el)
        refs.append(ref)
    for el in elements:
        prop = None
        role = el.get("role")
        if role == "linecoll" and el.get("palette_body_part") is True:
            prop = "color"
        elif role == "line" and el.get("palette_series") is False:
            prop = "color"
        elif role == "legend_text" and el.get("legend_entry") is not None and follows_body(el):
            prop = "handle_color"
        if not prop or _field(el, prop) is None:
            continue
        color = original_color(el, prop)
        classes = classes_of(_axes_of(el["gid"]))
        if color is None or not classes or color not in classes:
            continue
        refs.append(
            {
                "gid": el["gid"],
                "role": role,
                "prop": prop,
                "followClass": color,
                "name": "",
            }
        )
    return refs, bool(blocked_axes)


def collect_series(manifest: dict, panel_id: str) -> list[dict]:
    return [{"panelId": panel_id, **r} for r in panel_refs(manifest)[0]]


def unidentified(manifest: dict) -> bool:
    """认不出数据系列的图：没有任何一条系列 / 主体，而有数据型的面没人认领或主体因图例对不上放弃。"""
    refs, blocked = panel_refs(manifest)
    unclaimed = (manifest.get("palette_unclaimed") or 0) > 0
    return bool((unclaimed or blocked) and not any("followClass" not in r for r in refs))


def reconcile(table: dict, series: list[dict]) -> dict:
    """拿此刻的系列对一遍色键表：新身份各成一个新键（取最小空槽），已有的键原样不动。"""
    keys = [{**k, "identities": list(k["identities"])} for k in table["keys"]]
    key_of = {i: k for k in keys for i in k["identities"]}
    unlabeled: list[dict] = []
    members: dict[str, list[dict]] = {}
    for s in series:
        ident = s.get("identity")
        if not ident:
            unlabeled.append(s)
            continue
        k = key_of.get(ident)
        if k is None:
            used = {x["slot"] for x in keys if isinstance(x["slot"], int)}
            slot = 0
            while slot in used:
                slot += 1
            n = max(
                (int(x["key"][1:]) for x in keys if x["key"][:1] == "k" and x["key"][1:].isdigit()),
                default=0,
            )
            k = {"key": f"k{n + 1}", "slot": slot, "identities": [ident]}
            keys.append(k)
            key_of[ident] = k
        members.setdefault(k["key"], []).append(s)
    groups = [
        {"key": k["key"], "slot": k["slot"], "series": members[k["key"]]}
        for k in keys
        if k["key"] in members
    ]
    return {"table": {**table, "keys": keys}, "groups": groups, "unlabeled": unlabeled}


def assign_unlabeled_slots(groups: list[dict], unlabeled: list[dict]) -> list[dict]:
    """没有图例名的系列：各图按 manifest 顺序取槽，跳过本图里有名字的组占了的槽；主体按原色分类共用一个槽。"""
    used: dict[str, set] = {}
    for g in groups:
        if not isinstance(g["slot"], int):
            continue
        for s in g["series"]:
            used.setdefault(s["panelId"], set()).add(g["slot"])
    nxt: dict[str, int] = {}
    body_slot: dict[tuple, int] = {}
    own: list[dict] = []
    for s in unlabeled:
        if "followClass" in s:
            continue
        key = (s["panelId"], s["bodyClass"]) if "bodyClass" in s else None
        if key is not None and key in body_slot:
            own.append({"series": s, "slot": body_slot[key]})
            continue
        taken = used.get(s["panelId"], set())
        n = nxt.get(s["panelId"], 0)
        while n in taken:
            n += 1
        nxt[s["panelId"]] = n + 1
        if key is not None:
            body_slot[key] = n
        own.append({"series": s, "slot": n})
    followers = []
    for s in unlabeled:
        if "followClass" not in s:
            continue
        slot = body_slot.get((s["panelId"], s["followClass"]))
        if slot is not None:
            followers.append({"series": s, "slot": slot})
    return own + followers


def canvas_slots(groups: list[dict], unlabeled: list[dict]) -> list:
    slots = [g["slot"] for g in groups]
    for u in assign_unlabeled_slots(groups, unlabeled):
        if u["slot"] not in slots:
            slots.append(u["slot"])
    return slots


# ------------------------------------------------------------------ override 地址


def effective_override(overrides: list[dict], gid: str, prop: str) -> dict | None:
    for o in reversed(overrides):
        if o.get("gid") == gid and o.get("prop") == prop:
            return o
    return None


def alias_covered(manifest: dict | None, gid: str, prop: str) -> list[tuple[str, str]]:
    """写广播端 `(gid, prop)` 会一并清掉的窄端地址（前端 `aliasOverrides.aliasCovered`）。"""
    by_gid = {e["gid"]: e for e in (manifest or {}).get("elements") or []}
    narrow = (by_gid.get(gid, {}).get("alias_covers") or {}).get(prop)
    if not narrow:
        return []
    covered: dict[tuple[str, str], None] = {}
    for nprop, gids in narrow.items():
        for g in gids:
            covered[(g, nprop)] = None

    def links(ident: str):
        el = by_gid.get(ident)
        if not el or prop not in (el.get("alias_pure") or []):
            return None
        return ((el.get("alias_covers") or {}).get(prop) or {}).get(prop)

    peers, seen = [gid], {gid}
    for member in peers:  # 遍历时允许往后追加
        for peer in links(member) or []:
            if peer in seen or member not in (links(peer) or []):
                continue
            seen.add(peer)
            peers.append(peer)
    for g in peers[1:]:
        covered[(g, prop)] = None
    return list(covered)


def alias_clear_plan(
    overrides: list[dict], manifest: dict | None, patches: list[dict]
) -> list[tuple[str, str]]:
    """这一批 patch 要连带清掉的 (gid, prop)（前端 `aliasOverrides.aliasClearPlan`）：一个量只留一个 override 地址。"""
    if not manifest or not patches or not overrides:
        return []
    written = {(p["gid"], p["prop"]) for p in patches}
    out: dict[tuple[str, str], None] = {}

    def clear(gid: str, prop: str) -> None:
        if (gid, prop) not in written and effective_override(overrides, gid, prop) is not None:
            out[(gid, prop)] = None

    for patch in patches:
        for gid, prop in alias_covered(manifest, patch["gid"], patch["prop"]):
            clear(gid, prop)
    for e in manifest.get("elements") or []:
        for bprop, narrow in (e.get("alias_covers") or {}).items():
            if bprop not in (e.get("alias_pure") or []):
                continue
            entries = [(g, np_) for np_, gids in narrow.items() for g in gids]
            if len(entries) == 1 and entries[0] in written:
                clear(e["gid"], bprop)
    return list(out)


def apply_writes(
    overrides: list[dict], manifest: dict | None, patches: list[dict], removals: list[dict]
) -> list[dict]:
    """计划落到一份 override 列表上（前端 `writePaletteOverrides`：先删、清另一个地址、原地改值 / 追加）。"""
    gone = {(r["gid"], r["prop"]) for r in removals}
    out = [dict(o) for o in overrides if (o["gid"], o["prop"]) not in gone]
    clears = set(alias_clear_plan(out, manifest, patches))
    out = [o for o in out if (o["gid"], o["prop"]) not in clears]
    for p in patches:
        hit = effective_override(out, p["gid"], p["prop"])
        if hit is None:
            out.append(dict(p))
        else:
            hit.update(p)
    return out


# ------------------------------------------------------------------ 计划（plan.ts）


def _same(a, b) -> bool:
    if isinstance(a, str) and isinstance(b, str):
        return a.lower() == b.lower()
    return type(a) is type(b) and a == b


def merge_owned(table_owned: list, canvas_owned: list | None) -> list:
    """色键表的登记并上画布的 `paletteOwned`（前端 `plan.mergeOwned`）：同一格以表里的为准。"""
    out: dict[tuple, dict] = {}
    for o in [*(canvas_owned or []), *table_owned]:
        out[(o["panel"], o["gid"], o["prop"])] = o
    return list(out.values())


def plan_palette(
    table: dict,
    palette: dict,
    groups: list[dict],
    panels: list[dict],
    *,
    unlabeled: list[dict] = (),
    yields=lambda panel, gid, prop: False,
    covers=lambda panel, gid, prop: [],
    catalog_neutral: str | None = None,
) -> dict:
    """把色键表落成 override。`panels` = `[{id, overrides}]`。回
    `{panels: [{id, patches, removals}], owned, skipped, uncolored}`；只出计划，不写。"""
    by_id = {p["id"]: p for p in panels}

    def k_of(o: dict) -> tuple:
        return (o["panel"], o["gid"], o["prop"])

    prev = {k_of(o): o for o in table.get("owned") or []}
    patches_of: dict[str, list] = {}
    written: dict[tuple, dict] = {}
    removed: dict[tuple, dict] = {}
    skipped: list[dict] = []
    uncolored: list[str] = []

    entries = [{"key": g["key"], "slot": g["slot"], "series": g["series"]} for g in groups]
    for u in assign_unlabeled_slots(groups, list(unlabeled)):
        s = u["series"]
        suffix = f":{s['bars'][0]}" if s.get("bars") else ""
        entries.append(
            {
                "key": f"unlabeled:{s['panelId']}:{s['gid']}{suffix}",
                "slot": u["slot"],
                "series": [s],
            }
        )
    for g in entries:
        color = pc.color_for_slot(g["slot"], palette, catalog_neutral)
        if color is None:
            uncolored.append(g["key"])
            continue
        for s in g["series"]:
            panel = by_id.get(s["panelId"])
            if panel is None:
                continue
            gid, prop = s["gid"], s["prop"]
            k = (s["panelId"], gid, prop)
            cur = effective_override(panel["overrides"], gid, prop)
            mine = prev.get(k)
            if (
                cur is not None
                and not (mine is not None and _same(cur["value"], mine["value"]))
                and not yields(panel, gid, prop)
            ):
                skipped.append(s)
                continue
            if s.get("bars"):
                if cur is not None:
                    removed[k] = {"panel": s["panelId"], "gid": gid, "prop": prop}
                edited = False
                for bgid in s["bars"]:
                    bk = (s["panelId"], bgid, prop)
                    bar = effective_override(panel["overrides"], bgid, prop)
                    bar_mine = prev.get(bk)
                    if (
                        bar is not None
                        and not (bar_mine is not None and _same(bar["value"], bar_mine["value"]))
                        and not yields(panel, bgid, prop)
                    ):
                        edited = True
                        continue
                    written[bk] = {
                        "panel": s["panelId"],
                        "gid": bgid,
                        "prop": prop,
                        "value": color,
                    }
                    if bar is not None and _same(bar["value"], color):
                        continue
                    patches_of.setdefault(s["panelId"], []).append(
                        {"gid": bgid, "prop": prop, "value": color}
                    )
                if edited:
                    skipped.append(s)
                continue
            member_edited = any(
                effective_override(panel["overrides"], ng, np_) is not None
                and not yields(panel, ng, np_)
                for ng, np_ in covers(panel, gid, prop)
            )
            if member_edited:
                skipped.append(s)
                continue
            written[k] = {"panel": s["panelId"], "gid": gid, "prop": prop, "value": color}
            if cur is not None and _same(cur["value"], color):
                continue
            patches_of.setdefault(s["panelId"], []).append(
                {"gid": gid, "prop": prop, "value": color}
            )

    owned = list(written.values())
    for k, o in prev.items():
        if k in written or k in removed:
            continue
        panel = by_id.get(o["panel"])
        cur = effective_override(panel["overrides"], o["gid"], o["prop"]) if panel else None
        if cur is not None and _same(cur["value"], o["value"]):
            owned.append(o)

    out_panels = []
    for p in panels:
        patches = patches_of.get(p["id"], [])
        removals = [
            {"gid": r["gid"], "prop": r["prop"]} for r in removed.values() if r["panel"] == p["id"]
        ]
        if patches or removals:
            out_panels.append({"id": p["id"], "patches": patches, "removals": removals})
    return {"panels": out_panels, "owned": owned, "skipped": skipped, "uncolored": uncolored}


def read_table(raw: object) -> dict | None:
    """从文档里读色键表（前端 `readColorKeys`）：形状不对整份当没有，不认的条目逐条丢掉。"""
    if not isinstance(raw, dict):
        return None
    version = raw.get("version")
    if version != 1 or isinstance(version, bool):
        return None
    if not isinstance(raw.get("scheme"), str) or not isinstance(raw.get("keys"), list):
        return None
    seen_key: set = set()
    seen_id: set = set()
    seen_slot: set = set()
    keys = []
    for k in raw["keys"]:
        if not isinstance(k, dict):
            continue
        key, slot, idents = k.get("key"), k.get("slot"), k.get("identities")
        if not isinstance(key, str) or key in seen_key or not isinstance(idents, list):
            continue
        ok_slot = slot == "neutral" or (
            isinstance(slot, int)
            and not isinstance(slot, bool)
            and slot >= 0
            and slot not in seen_slot
        )
        if not ok_slot:
            continue
        ids = [x for x in idents if isinstance(x, str) and x not in seen_id]
        if not ids:
            continue
        seen_id.update(ids)
        if isinstance(slot, int):
            seen_slot.add(slot)
        seen_key.add(key)
        keys.append({"key": key, "slot": slot, "identities": ids})
    owned = [
        o
        for o in (raw.get("owned") if isinstance(raw.get("owned"), list) else [])
        if isinstance(o, dict)
        and all(isinstance(o.get(f), str) for f in ("panel", "gid", "prop", "value"))
    ]
    return {"version": 1, "scheme": raw["scheme"], "keys": keys, "owned": owned}


def owned_key(o: dict) -> str:
    """稳定的去重键（落盘记录用）。"""
    return json.dumps([o["gid"], o["prop"], str(o["value"]).lower()], ensure_ascii=False)
