"""C 类任务（改参数）的成败判据：**对条目批判**（不是对铺好的对象）。纯标准库，不碰高级版组件，所以单测在 CI 里就能跑。

真模型与工具层接线自检的产出是排版对象：`hx_edit.judge` 把对象读成条目样子后喂同一套谓词，隐含判据在那边按对象重写（容许引线跟随）。

主语：产出的条目批（`items`）与题目给的起点批（`start`）。条目按 `name` 对应。每条返回 `(通过, 一句说明)`，全部通过才算成功；另有两条每题隐含的：
`others_unchanged`（没点名的条目，种类与参数与起点相同）与 `nothing_dropped`（起点里的条目都还在，除非题目允许删）。
"""

from __future__ import annotations

from typing import Callable

Result = tuple[bool, str]
TOL = 0.02  # 相对容差


def _by_name(items: list[dict]) -> dict[str, dict]:
    return {it["name"]: it for it in items if isinstance(it, dict) and "name" in it}


def _param(item: dict, name: str, default=None):
    return (item.get("params") or {}).get(name, default)


def _close(a, b) -> bool:
    if (
        isinstance(a, bool)
        or isinstance(b, bool)
        or not isinstance(a, (int, float))
        or not isinstance(b, (int, float))
    ):
        return a == b
    return abs(a - b) <= TOL * max(1.0, abs(b))


def p_param_scaled(spec, start, got) -> Result:
    """`spec = {name, param, factor, base?}`：产出里该条目的参数 = 起点值（或 `base`，起点没写时的缺省）× `factor`。"""
    s, g = _by_name(start).get(spec["name"]), _by_name(got).get(spec["name"])
    if s is None or g is None:
        return False, f"找不到条目 {spec['name']}"
    base = _param(s, spec["param"], spec.get("base"))
    if base is None:
        return False, f"{spec['name']}.{spec['param']} 起点没写、题目也没给 base"
    want = base * spec["factor"]
    have = _param(g, spec["param"])
    return (
        have is not None and _close(have, want)
    ), f"{spec['name']}.{spec['param']} = {have}（要 {want:g}）"


def p_param_equals(spec, start, got) -> Result:
    g = _by_name(got).get(spec["name"])
    if g is None:
        return False, f"找不到条目 {spec['name']}"
    have = _param(g, spec["param"])
    return _close(
        have, spec["value"]
    ), f"{spec['name']}.{spec['param']} = {have!r}（要 {spec['value']!r}）"


def p_kind_changed(spec, start, got) -> Result:
    """`spec = {name, to}`：该条目的图元种类换成 `to`，且仍嵌在原来的膜上（`embed.membrane` 不变）。"""
    s, g = _by_name(start).get(spec["name"]), _by_name(got).get(spec["name"])
    if s is None or g is None:
        return False, f"找不到条目 {spec['name']}"
    if g.get("glyph") != spec["to"]:
        return False, f"{spec['name']} 的图元是 {g.get('glyph')}（要 {spec['to']}）"
    if (s.get("embed") or {}).get("membrane") != (g.get("embed") or {}).get("membrane"):
        return False, f"{spec['name']} 不在原来的膜上了"
    return True, f"{spec['name']} → {spec['to']}"


def p_count_delta(spec, start, got) -> Result:
    """`spec = {glyph | kind, delta}`：某种图元（`glyph`）或某种条目（`kind`，如 `shape`）的条目数比起点多 `delta`。"""
    key, val = ("glyph", spec["glyph"]) if "glyph" in spec else ("kind", spec["kind"])
    n0 = sum(1 for it in start if it.get(key) == val)
    n1 = sum(1 for it in got if it.get(key) == val)
    return n1 - n0 == spec["delta"], f"{val}：{n0} → {n1}（要 {n0 + spec['delta']}）"


def p_stroke_min(spec, start, got) -> Result:
    """`spec = {min_pt}`：每个图元条目的 `style.strokePt`、每个形状 / 箭头条目的 `strokePt` 都 ≥ `min_pt`（「整体换粗线条」；样式变量还没有，所以逐条写）。"""

    def pt(it):
        v = (
            (it.get("style") or {}).get("strokePt")
            if it.get("kind") == "glyph"
            else it.get("strokePt")
        )
        return float(v or 0)

    bad = [
        it["name"]
        for it in got
        if it.get("kind") in ("glyph", "shape", "arrow") and pt(it) < spec["min_pt"]
    ]
    return not bad, "全部线宽达标" if not bad else f"线宽不够：{bad}"


def p_size_scaled(spec, start, got) -> Result:
    """`spec = {name, factor, axis?}`：形状的 `size_mm`（`axis` 0 = 宽、1 = 高，缺省两维都算）= 起点 × `factor`。"""
    s, g = _by_name(start).get(spec["name"]), _by_name(got).get(spec["name"])
    if s is None or g is None or "size_mm" not in s or "size_mm" not in g:
        return False, f"找不到带尺寸的条目 {spec['name']}"
    axes = [spec["axis"]] if "axis" in spec else [0, 1]
    ok = all(_close(g["size_mm"][i], s["size_mm"][i] * spec["factor"]) for i in axes)
    return (
        ok,
        f"{spec['name']}.size_mm = {g['size_mm']}（起点 {s['size_mm']}，要 ×{spec['factor']:g}）",
    )


def p_fill_equals(spec, start, got) -> Result:
    g = _by_name(got).get(spec["name"])
    if g is None:
        return False, f"找不到条目 {spec['name']}"
    have = str(g.get("fill") or "").upper()
    return have == spec["to"].upper(), f"{spec['name']}.fill = {have}（要 {spec['to']}）"


def p_shape_changed(spec, start, got) -> Result:
    g = _by_name(got).get(spec["name"])
    if g is None:
        return False, f"找不到条目 {spec['name']}"
    return g.get("shape") == spec[
        "to"
    ], f"{spec['name']}.shape = {g.get('shape')}（要 {spec['to']}）"


def p_count_prefix(spec, start, got) -> Result:
    """`spec = {prefix, n}`：名字以 `prefix` 开头的条目共 `n` 个（「一串珠子缩短到 6 颗」）。"""
    n = sum(1 for it in got if str(it.get("name", "")).startswith(spec["prefix"]))
    return n == spec["n"], f"{spec['prefix']}*：{n} 个（要 {spec['n']}）"


def p_text_equals(spec, start, got) -> Result:
    g = _by_name(got).get(spec["name"])
    if g is None:
        return False, f"找不到条目 {spec['name']}"
    return g.get("text") == spec[
        "text"
    ], f"{spec['name']}.text = {g.get('text')!r}（要 {spec['text']!r}）"


def p_size_equals(spec, start, got) -> Result:
    """`spec = {name, size}`：该条目的 `size_mm` = 题目给的尺寸（绝对值，「壳厚改成 2 mm」这类）。"""
    g = _by_name(got).get(spec["name"])
    if g is None or "size_mm" not in g:
        return False, f"找不到带尺寸的条目 {spec['name']}"
    ok = all(_close(g["size_mm"][i], spec["size"][i]) for i in (0, 1))
    return ok, f"{spec['name']}.size_mm = {g['size_mm']}（要 {spec['size']}）"


def p_offset_shifted(spec, start, got) -> Result:
    """`spec = {name, d}`：该条目 `at.offset_mm` 比起点多 `d`。只在条目批上量得出（对象级由题目的 `final` 量位置）。"""
    s, g = _by_name(start).get(spec["name"]), _by_name(got).get(spec["name"])
    if s is None or g is None:
        return False, f"找不到条目 {spec['name']}"
    a, b = (s.get("at") or {}).get("offset_mm"), (g.get("at") or {}).get("offset_mm")
    if not a or not b:
        return False, f"{spec['name']} 没有 at.offset_mm"
    ok = all(_close(b[i], a[i] + spec["d"][i]) for i in (0, 1))
    return ok, f"{spec['name']}.at.offset_mm = {b}（起点 {a}，要 +{spec['d']}）"


PREDICATES: dict[str, Callable[..., Result]] = {
    "size_equals": p_size_equals,
    "offset_shifted": p_offset_shifted,
    "param_scaled": p_param_scaled,
    "param_equals": p_param_equals,
    "kind_changed": p_kind_changed,
    "count_delta": p_count_delta,
    "stroke_min": p_stroke_min,
    "size_scaled": p_size_scaled,
    "fill_equals": p_fill_equals,
    "shape_changed": p_shape_changed,
    "count_prefix": p_count_prefix,
    "text_equals": p_text_equals,
}


def _named(spec: dict) -> set[str]:
    return {spec[k] for k in ("name",) if k in spec}


_SIG_KEYS = (
    "kind", "glyph", "params", "shape", "size_mm", "at", "from", "to", "embed", "at_mm", "text",
    "head", "fill", "color", "strokePt", "style",
)  # fmt: skip
#: 谓词点名的条目：整条豁免比较（它本来就要改）。样式类谓词不在此列——它们只豁免自己授权的字段（见 `_exempt`）
_STYLE_PREDICATES = ("fill_equals", "stroke_min")


def _sig(it: dict, exempt: frozenset = frozenset()) -> dict:
    """条目的比较签名：所有字段，除去 `exempt` 里的（`style.strokePt` 表示 `style` 字典里的线宽）。"""
    out = {k: it.get(k) for k in _SIG_KEYS if k not in exempt}
    if "style.strokePt" in exempt:
        st = out.get("style")
        out["style"] = (
            {k: v for k, v in st.items() if k != "strokePt"} if isinstance(st, dict) else {}
        )
    return out


def _exempt(task: dict, it: dict) -> frozenset:
    """只豁免题目授权的那几个条目的那几个字段：`fill_equals` → 该条目的 `fill`；`stroke_min` → 形状 / 箭头 / 图元条目的线宽。其余照比。"""
    out: set = set()
    for p in task["predicates"]:
        if p["t"] == "fill_equals" and p["name"] == it.get("name"):
            out.add("fill")
        if p["t"] == "stroke_min" and it.get("kind") in ("shape", "arrow", "glyph"):
            out |= {"strokePt", "style.strokePt"}
    return frozenset(out)


def implicit(task: dict, start: list[dict], got: list[dict]) -> list[dict]:
    """每题隐含的三条。`touch` = 题目允许整条改的条目名（点名的非样式谓词 + 题目另列的 `may_touch`）；样式谓词只豁免自己授权的字段。"""
    touch = set(task.get("may_touch") or [])
    for spec in task["predicates"]:
        if spec["t"] not in _STYLE_PREDICATES:
            touch |= _named(spec)
    allow_add = {
        (p.get("glyph") or p.get("kind"))
        for p in task["predicates"]
        if p["t"] == "count_delta" and p["delta"] > 0
    }
    s, g = _by_name(start), _by_name(got)
    dropped = [n for n in s if n not in g and n not in touch]
    changed = [
        n
        for n, it in s.items()
        if n not in touch
        and n in g
        and _sig(it, _exempt(task, it)) != _sig(g[n], _exempt(task, it))
    ]
    extra = [
        n for n in g if n not in s and (g[n].get("glyph") or g[n].get("kind")) not in allow_add
    ]
    return [
        {
            "t": "nothing_dropped",
            "ok": not dropped,
            "detail": "起点的条目都还在" if not dropped else f"被删：{dropped}",
        },
        {
            "t": "others_unchanged",
            "ok": not changed,
            "detail": "没点名的条目原样" if not changed else f"被改：{changed}",
        },
        {
            "t": "nothing_extra",
            "ok": not extra,
            "detail": "没有多出来的条目" if not extra else f"多出：{extra}",
        },
    ]


def evaluate(task: dict, start: list[dict], got: list[dict]) -> dict:
    checks = []
    for spec in task["predicates"]:
        ok, detail = PREDICATES[spec["t"]](spec, start, got)
        checks.append({"t": spec["t"], "ok": bool(ok), "detail": detail})
    checks += implicit(task, start, got)
    return {"ok": all(c["ok"] for c in checks), "checks": checks}
