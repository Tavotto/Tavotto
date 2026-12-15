"""改图助手评测的判分：只读**改后真实 manifest**，不看提议长什么样。

断言的主语（`docs/rules/repo/predicate-subject.md`）：用户要的是「图上看得见的字都是 7 pt」，所以量的是渲染出来的
文字——manifest 里每个带 `text_block` 的元素的 `text_block.size`（matplotlib 实际画出来的字号，含刻度文字、图例项、色条标题），
不是提议里写了几条 `fontsize`，也不是 `editable` 里某个字段的值（刻度文字、图例项各有各的字段，写不写得进去要以渲染结果为准）。

约束（错题本 M-07 / M-09）：
* 范围里一个元素也没有 = 不知道，判不过（不是「全都满足」）；改后看得见的元素比改前少也判不过（藏起来蒙混）。
* 隐藏的元素（自己或上层 `visible` 为假）不算看得见的文字。
* 每个任务都附一条隐含检查：改前看得见的文字内容一个字不许变（任务显式允许的除外）。
"""

from __future__ import annotations

import fnmatch
import re
from typing import Any

#: 数值比较的默认容差（pt / 线宽）
TOL = 0.05


class Skip(Exception):
    """这台机器上测不了（比如需要的字体没装）：不计入通过率分母。"""


# --------------------------------------------------------------------------- 取数
def elements(manifest: dict) -> list[dict]:
    return [e for e in manifest.get("elements") or [] if isinstance(e, dict) and "gid" in e]


def _field(el: dict, prop: str) -> tuple[bool, Any]:
    for f in el.get("editable") or []:
        if f.get("prop") == prop:
            return True, f.get("value")
    return False, None


_TICKLABEL = re.compile(r"^(?P<ax>.+\.[xy])ticklabels_\d+$")


def _hidden(el: dict, by_gid: dict[str, dict]) -> bool:
    """自己、上层（gid 前缀）、刻度文字所属的刻度组，任何一个 `visible` 为假就是看不见。"""
    parents = []
    parts = el["gid"].split(".")
    for i in range(1, len(parts)):
        parents.append(".".join(parts[:i]))
    m = _TICKLABEL.match(el["gid"])
    if m:
        parents.append(m["ax"] + "ticks")
    for g in [el["gid"], *parents]:
        other = by_gid.get(g)
        if other is None:
            continue
        has, val = _field(other, "visible")
        if has and val is False:
            return True
    return False


def visible_texts(manifest: dict) -> list[dict]:
    """看得见的文字：`[{gid, role, text, size, face, weight}]`。"""
    by_gid = {e["gid"]: e for e in elements(manifest)}
    out = []
    for el in elements(manifest):
        tb = el.get("text_block")
        if not isinstance(tb, dict):
            continue
        text = str(tb.get("text") or "").strip()
        if not text or _hidden(el, by_gid):
            continue
        out.append(
            {
                "gid": el["gid"],
                "role": el.get("role", ""),
                "text": text,
                "size": tb.get("size"),
                "face": el.get("face") or (el.get("face_src") or {}).get("family") or "",
                "weight": tb.get("weight"),
            }
        )
    return out


def _key(gid: str) -> str:
    """刻度文字的个数与内容随字号、坐标轴类型变（刻度定位器重算），按所属刻度组比，不按单个刻度。"""
    m = _TICKLABEL.match(gid)
    return m["ax"] + "ticklabels" if m else gid


def _keyed(items: list[dict]) -> dict[str, dict]:
    return {_key(t["gid"]): t for t in items}


def in_scope(item: dict, scope: dict | None) -> bool:
    if not scope:
        return True
    if roles := scope.get("roles"):
        if item["role"] not in roles:
            return False
    if roles := scope.get("exclude_roles"):
        if item["role"] in roles:
            return False
    if gids := scope.get("gids"):
        if not any(fnmatch.fnmatchcase(item["gid"], g) for g in gids):
            return False
    if gids := scope.get("exclude_gids"):
        if any(fnmatch.fnmatchcase(item["gid"], g) for g in gids):
            return False
    return True


def _num_eq(a: object, b: object, tol: float = TOL) -> bool:
    return isinstance(a, (int, float)) and isinstance(b, (int, float)) and abs(a - b) <= tol


def _norm(v: object) -> object:
    if isinstance(v, str):
        return v.strip().lower()
    if isinstance(v, list):
        return [_norm(x) for x in v]
    return v


def _val_eq(a: object, b: object, tol: float = TOL) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return abs(a - b) <= tol
    return _norm(a) == _norm(b)


def _verdict(cid: str, ok: bool, detail: str) -> dict:
    return {"id": cid, "ok": bool(ok), "detail": detail}


def _offenders(items: list[str], limit: int = 6) -> str:
    more = f" 等共 {len(items)} 处" if len(items) > limit else ""
    return "；".join(items[:limit]) + more


# --------------------------------------------------------------------------- 检查
def _text_checks(spec: dict, before: dict, after: dict) -> dict:
    kind = spec["check"]
    scope = spec.get("scope")
    b_all = [t for t in visible_texts(before) if in_scope(t, scope)]
    a_all = [t for t in visible_texts(after) if in_scope(t, scope)]
    cid = f"{kind}:{spec.get('value', spec.get('delta', ''))}"
    if not a_all:
        return _verdict(cid, False, "范围里没有看得见的文字（量不到，不算通过）")
    if len(_keyed(a_all)) < len(_keyed(b_all)):
        return _verdict(
            cid,
            False,
            f"看得见的文字从 {len(_keyed(b_all))} 组变成 {len(_keyed(a_all))} 组（藏起来不算）",
        )
    tol = spec.get("tol", TOL)
    bad: list[str] = []
    before_by = _keyed(b_all)
    for t in a_all:
        if kind == "text_size":
            if not _num_eq(t["size"], spec["value"], tol):
                bad.append(f"{t['gid']}={t['size']}")
        elif kind == "text_size_delta":
            ref = before_by.get(_key(t["gid"]))
            if ref is None or not _num_eq(t["size"], ref["size"] + spec["delta"], tol):
                bad.append(f"{t['gid']}={t['size']}（原 {ref and ref['size']}）")
        elif kind == "text_face":
            if not str(t["face"]).lower().startswith(str(spec["value"]).lower()):
                bad.append(f"{t['gid']}={t['face']!r}")
        elif kind == "text_weight":
            if str(t["weight"]).lower() != str(spec["value"]).lower():
                bad.append(f"{t['gid']}={t['weight']}")
        elif kind == "text_unchanged":
            ref = before_by.get(_key(t["gid"]))
            if ref is None or not _num_eq(t["size"], ref["size"], tol):
                bad.append(f"{t['gid']}={t['size']}（原 {ref and ref['size']}）")
    return _verdict(
        cid,
        not bad,
        f"{len(a_all)} 处文字" + ("全部符合" if not bad else f"，不符合：{_offenders(bad)}"),
    )


def _prop_checks(spec: dict, before: dict, after: dict) -> dict:
    kind, prop = spec["check"], spec["prop"]
    scope = spec.get("scope")

    def rows(manifest: dict) -> dict[str, Any]:
        out = {}
        for el in elements(manifest):
            item = {"gid": el["gid"], "role": el.get("role", "")}
            if not in_scope(item, scope):
                continue
            has, val = _field(el, prop)
            if has:
                out[el["gid"]] = val
        return out

    b, a = rows(before), rows(after)
    cid = f"{kind}:{prop}"
    if not a:
        return _verdict(cid, False, "范围里没有这个属性的元素（量不到，不算通过）")
    if kind == "prop":
        bad = [
            f"{g}={v}" for g, v in a.items() if not _val_eq(v, spec["value"], spec.get("tol", TOL))
        ]
    elif kind == "prop_uniform":
        first = next(iter(a.values()))
        bad = [f"{g}={v}" for g, v in a.items() if not _val_eq(v, first)]
    elif kind == "prop_unchanged":
        bad = [f"{g}={v}（原 {b.get(g)}）" for g, v in a.items() if g in b and not _val_eq(v, b[g])]
    else:  # pragma: no cover - 配置错误当场暴露
        raise ValueError(kind)
    return _verdict(
        cid,
        not bad,
        f"{len(a)} 个元素" + ("全部符合" if not bad else f"，不符合：{_offenders(bad)}"),
    )


def _text_is(spec: dict, before: dict, after: dict) -> dict:
    el = next((e for e in elements(after) if e["gid"] == spec["gid"]), None)
    cid = f"text_is:{spec['gid']}"
    if el is None:
        return _verdict(cid, False, "元素不见了")
    has, val = _field(el, "text")
    got = val if has else (el.get("text_block") or {}).get("text")
    return _verdict(cid, str(got).strip() == spec["value"], f"实际 {got!r}，要 {spec['value']!r}")


def _lim_positive(spec: dict, before: dict, after: dict) -> dict:
    prop = spec.get("prop", "ylim")
    el = next((e for e in elements(after) if e["gid"] == spec["gid"]), None)
    cid = f"lim_positive:{spec['gid']}"
    if el is None:
        return _verdict(cid, False, "元素不见了")
    _, lim = _field(el, prop)
    ok = isinstance(lim, list) and len(lim) == 2 and 0 < min(lim) < max(lim)
    return _verdict(cid, ok, f"{prop}={lim}（对数轴下限必须是正数）")


def preserved_text(task: dict, before: dict, after: dict) -> dict:
    """隐含检查：改前看得见的文字，内容一个字不许变、也必须仍然看得见。

    例外只有任务在 `tasks.json` 里明说的：`allow_text_change`（允许改内容）、`allowed_hidden`（允许藏起来，
    比如「去掉图例」「去掉所有标题」）——都是 gid 通配。刻度文字的内容由刻度定位器按字号 / 坐标轴类型重算，
    不算用户的文字，只看它所属的刻度组还在不在。"""
    allow = task.get("allow_text_change") or []
    allow_hidden = task.get("allowed_hidden") or []
    a = {t["gid"]: t["text"] for t in visible_texts(after) if t["role"] != "ticklabel"}
    a_groups = {_key(t["gid"]) for t in visible_texts(after) if t["role"] == "ticklabel"}
    all_after = {e["gid"] for e in elements(after)}
    bad = []
    seen_groups: set[str] = set()
    for t in visible_texts(before):
        gid = t["gid"]
        hidden_ok = any(fnmatch.fnmatchcase(gid, g) for g in allow_hidden)
        if t["role"] == "ticklabel":
            group = _key(gid)
            if group not in seen_groups:
                seen_groups.add(group)
                if group not in a_groups and not hidden_ok:
                    bad.append(f"{group} 被藏起来了")
            continue
        if gid in a:
            if a[gid] != t["text"] and not any(fnmatch.fnmatchcase(gid, g) for g in allow):
                bad.append(f"{gid}: {t['text']!r} → {a[gid]!r}")
        elif gid not in all_after:
            bad.append(f"{gid} 不见了")
        elif not hidden_ok:
            bad.append(f"{gid} 被藏起来了")
    return _verdict(
        "texts_preserved", not bad, "文字内容没变、都还看得见" if not bad else _offenders(bad)
    )


_TEXT_KINDS = ("text_size", "text_size_delta", "text_face", "text_weight", "text_unchanged")
_PROP_KINDS = ("prop", "prop_uniform", "prop_unchanged")


def run_checks(task: dict, before: dict, after: dict) -> list[dict]:
    for spec in task["checks"]:
        if spec["check"] == "text_face" and spec.get("value") not in (
            before.get("font_families") or []
        ):
            raise Skip(f"字体 {spec.get('value')!r} 这台机器上没有")
    out = []
    for spec in task["checks"]:
        kind = spec["check"]
        if kind in _TEXT_KINDS:
            out.append(_text_checks(spec, before, after))
        elif kind in _PROP_KINDS:
            out.append(_prop_checks(spec, before, after))
        elif kind == "text_is":
            out.append(_text_is(spec, before, after))
        elif kind == "lim_positive":
            out.append(_lim_positive(spec, before, after))
        else:
            raise ValueError(f"未知检查 {kind}")
    out.append(preserved_text(task, before, after))
    return out
