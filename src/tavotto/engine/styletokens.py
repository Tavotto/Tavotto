"""全局样式变量（ADR 0223 §五，第 3 期 3a）：按**角色**命名的样式 token + 写入时解析、记引用。

- **缺省表**在 `profiles/style_tokens.json`（配色 C：白底、无暖调中性色；`gray` 是可切换的灰阶预设）。画布上只存**用户 / Agent 改过的值**：
  `canvas.styleTokens = {"preset"?: "gray", "values"?: {路径: 值}}`，缺省不写进文档（旧文档没有它 = 原样）。
- **写入时解析 + 记引用**（与 ADR §5.3 原文的「渲染 / 导出时解析」不同，见 ADR 修订节）：Agent 写 `role` 或 `style: {字段: {"ref": 路径}}`，
  服务端把引用解析成**字面值**写进对象（渲染 / 导出 / MCP / 旧版本读者都只认字面值，不多一条解析路径），同时在对象上记
  `styleRefs = {字段: {"ref": 路径, "v": 写入时的解析值}}`。
- **改 token 重写引用它的对象**（`apply_token_change`）：只重写「当前字面值 == 记录的 v」的字段；不相等 = 被用户 / 别的编辑路径手改过：
  不动它，并把这个字段的引用断开（旧版本 App 不认识 `styleRefs`，改字面值不会断开，所以靠这条护栏）。
纯标准库。"""

from __future__ import annotations

import copy
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

_TABLE = Path(__file__).resolve().parent.parent / "profiles" / "style_tokens.json"

PRESETS = ("color", "gray")
ROLES = ("membrane", "membrane_protein", "soluble", "nucleic", "organelle", "accent")
#: 给模型 / Agent 看的颜色名 → 上面的角色。角色的键是历史名字（文档里已经存着，不改），只在内部用：
#: 说明里只讲颜色 1–5 与强调色，不带任何学科的意思（2026-12-23 维护者：通用绘图，不偏某一领域）
SWATCHES = {**{f"color{i + 1}": r for i, r in enumerate(ROLES[:5])}, "accent": "accent"}
#: 条目的 `role` 简写除了上面的角色，还认这几个中性槽（只给文字 / 箭头用）
NEUTRAL_ROLES = ("text", "text.muted", "arrow", "arrow_accent", "container")

#: 对象 / 条目的样式字段 → 它能引用哪一类 token
FIELD_KINDS = {"fill": "color", "color": "color", "strokePt": "stroke", "sizePt": "size"}

_HEX = re.compile(r"#[0-9a-fA-F]{6}")


class TokenError(Exception):
    """样式变量写法有误（`code`：unknown_token / unknown_role / bad_ref / bad_value；`field`：点名的字段或路径）。"""

    def __init__(self, code: str, field: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.field = field


@lru_cache(maxsize=1)
def _table() -> dict:
    return json.loads(_TABLE.read_text(encoding="utf-8"))


def defaults(preset: str = "color") -> dict[str, Any]:
    t = _table()
    out = dict(t["color"])
    if preset == "gray":
        out.update(t["gray"])
    return out


def kind_of(path: str) -> str | None:
    """token 的值类别：color / stroke / size / length / alpha / family；不是已知路径回 None。"""
    if path not in _table()["color"]:
        return None
    if path.endswith(".stroke") or path.startswith("stroke."):
        return "stroke"
    if path == "text.size_pt":
        return "size"
    if path.startswith("radius."):
        return "length"
    if path == "fill.alpha":
        return "alpha"
    if path == "text.family":
        return "family"
    return "color"


_RANGE = {"stroke": (0.05, 20.0), "size": (1.0, 200.0), "length": (0.0, 50.0), "alpha": (0.0, 1.0)}


def check_value(path: str, v: object) -> None:
    """路径已知、值合这一类（颜色 `#RRGGBB`、数值在合理范围、字体族三选一）；不合抛 `TokenError`。"""
    kind = kind_of(path)
    if kind is None:
        raise TokenError("unknown_token", path)
    if kind == "color":
        ok = isinstance(v, str) and _HEX.fullmatch(v) is not None
    elif kind == "family":
        ok = v in ("sans", "serif", "mono")
    else:
        lo, hi = _RANGE[kind]
        ok = isinstance(v, int | float) and not isinstance(v, bool) and lo <= v <= hi and v == v
    if not ok:
        raise TokenError("bad_value", path)


def clean_overrides(raw: object, *, explicit_color: bool = False) -> dict:
    """读画布上的 `styleTokens`：形状不对 / 值不合的条目一律当没有（文档是用户的，绝不因为一个坏值让整张画布打不开）。

    `explicit_color`：框级覆盖里的 `preset: "color"` 是**显式选了缺省配色**（压过画布上的灰阶），要保留；画布级的 `color` 就是缺省，当没有。"""
    if not isinstance(raw, dict):
        return {}
    out: dict = {}
    if raw.get("preset") in PRESETS and (raw["preset"] != "color" or explicit_color):
        out["preset"] = raw["preset"]
    vals = raw.get("values")
    if isinstance(vals, dict):
        good = {}
        for k, v in vals.items():
            try:
                check_value(k, v)
            except TokenError:
                continue
            good[k] = v
        if good:
            out["values"] = good
    return out


def effective(overrides: object, *more: object) -> dict[str, Any]:
    """缺省表（含预设）叠上画布上改过的值 = 此刻生效的全部 token。

    再给的层（示意图框级覆盖，ADR 0223 §5.3）依次叠在后面、后面的赢：预设取最靠后给了预设的那一层，值逐条叠加（框里的值压过画布的值）。"""
    layers = [clean_overrides(overrides)] + [clean_overrides(o, explicit_color=True) for o in more]
    preset = "color"
    for lay in layers:
        preset = lay.get("preset", preset)
    eff = defaults(preset)
    for lay in layers:
        eff.update(lay.get("values") or {})
    return eff


def check_overrides(raw: object) -> dict:
    """**严格**校验一份框级覆盖（框条目的 `tokens`）：只许 `preset` / `values`，值要合这一类；不合抛 `TokenError`（点名）。回清洗后的覆盖
    （显式的 `preset: "color"` 保留：它压过画布上的灰阶）。"""
    if not isinstance(raw, dict) or set(raw) - {"preset", "values"}:
        raise TokenError("bad_value", "tokens")
    if "preset" in raw and raw["preset"] not in PRESETS:
        raise TokenError("bad_value", "preset")
    vals = raw.get("values")
    if vals is not None:
        if not isinstance(vals, dict):
            raise TokenError("bad_value", "values")
        for k, v in vals.items():
            check_value(k, v)
    return clean_overrides(raw, explicit_color=True)


def resolve(ref: object, eff: dict) -> Any:
    if not isinstance(ref, str) or ref not in eff:
        raise TokenError("unknown_token", str(ref))
    return eff[ref]


def is_ref(v: object) -> bool:
    return isinstance(v, dict) and set(v) == {"ref"}


def bind(field: str, path: object, eff: dict) -> tuple[Any, dict]:
    """字段引用 token：回（解析出的字面值, 要记的 `{"ref", "v"}`）。字段类别与 token 类别对不上抛 `bad_ref`。"""
    want = FIELD_KINDS.get(field)
    if want is None:
        raise TokenError("bad_ref", field)
    if isinstance(path, str) and path not in eff and f"roles.{path}" in eff:
        path = f"roles.{path}"  # `membrane.fill` = `roles.membrane.fill`
    value = resolve(path, eff)
    if kind_of(path) != want:  # type: ignore[arg-type]
        raise TokenError("bad_ref", f"{field}:{path}")
    return value, {"ref": path, "v": value}


def role_refs(role: object, item_kind: str) -> dict[str, str]:
    """`role` 简写 → {字段: token 路径}。形状用「填充 + 线色 + 线宽」，文字只管颜色，箭头 / 连线管线色 + 线宽。
    `container`（容器：示意图框外框、细胞外壳这类包住别的东西的框）：示意图框只管线色 + 线宽（填充缺省不涂，要涂另写引用）；形状三项都管。"""
    role = SWATCHES.get(role, role) if isinstance(role, str) else role
    if role == "container":
        if item_kind == "frame":
            return {"color": "container.line", "strokePt": "container.stroke"}
        if item_kind == "shape":
            return {
                "fill": "container.fill",
                "color": "container.line",
                "strokePt": "container.stroke",
            }
        raise TokenError("unknown_role", "container")
    if item_kind == "frame":
        raise TokenError("unknown_role", str(role))  # 示意图框只有 container 一个角色
    if item_kind == "text":
        if role == "text":
            return {"color": "text.color"}
        if role == "text.muted":
            return {"color": "text.muted"}
        if role in ROLES:
            return {"color": f"roles.{role}.line"}
    elif item_kind in ("arrow", "connector", "bracket"):
        if role == "arrow":
            return {"color": "arrow.line", "strokePt": "stroke.bold"}
        if role == "arrow_accent":
            return {"color": "arrow.accent", "strokePt": "stroke.bold"}
        if role in ROLES:
            return {"color": f"roles.{role}.line", "strokePt": f"roles.{role}.stroke"}
    elif role in ROLES:
        return {
            "fill": f"roles.{role}.fill",
            "color": f"roles.{role}.line",
            "strokePt": f"roles.{role}.stroke",
        }
    raise TokenError("unknown_role", str(role))


EXPAND_KINDS = ("shape", "curve", "text", "arrow", "connector", "bracket", "frame")


def expand(item: dict, eff: dict, *, default_role: str | None = None) -> tuple[dict, dict]:
    """把条目里的 `role` / `style.<字段>: {ref}` 解析成字面值：回（新条目——不再含 `role` 与引用, 记录 `{字段: {"ref","v"}}`）。

    优先级：条目里**直接写的字面值** > `style` 里的引用 > `role` 展开 > `default_role`（示意图框按 `container`）。
    不是 `EXPAND_KINDS` 的条目（框、图 …）原样返回（写了 `role` 由它们自己的校验拒绝）。"""
    kind = item.get("kind")
    if kind not in EXPAND_KINDS:
        return item, {}
    it = copy.deepcopy(item)
    # 自由曲线：闭合的与形状同一套（填充 + 线色 + 线宽），不闭合的只有线
    open_curve = kind == "curve" and not (it.get("closed") is True or it.get("fill"))
    kind = "connector" if open_curve else "shape" if kind == "curve" else kind
    # 引用直接写在字段上（`fill: {ref: …}`）与写在 `style` 里同一个意思
    loose = {
        k: it[k] for k in FIELD_KINDS if is_ref(it.get(k)) and k not in (it.get("style") or {})
    }
    if loose and isinstance(it.get("style", {}), dict):
        it = {k: v for k, v in it.items() if k not in loose}
        it["style"] = {**(it.get("style") or {}), **loose}
    style = it.get("style") if isinstance(it.get("style"), dict) else {}
    if "style" in it and not isinstance(it["style"], dict):
        raise TokenError("bad_ref", "style")
    explicit = {k for k in FIELD_KINDS if k in it and not is_ref(it[k])}
    plan: dict[str, str] = {}
    role = it.pop("role", None)
    if role is not None:
        plan.update(role_refs(role, str(kind)))
    elif default_role is not None:
        plan.update(role_refs(default_role, str(kind)))
    for k, v in list(style.items()):
        if is_ref(v):
            if k not in FIELD_KINDS:
                raise TokenError("bad_ref", k)
            if k in it and not is_ref(it[k]):
                raise TokenError("bad_ref", f"{k}: literal and ref both given")
            plan[k] = v["ref"]
            del style[k]
    it.pop("style", None)
    for k in list(style):  # `style` 里写的字面值提到顶层
        if k not in FIELD_KINDS:
            raise TokenError("bad_ref", k)
        if k in it:
            raise TokenError("bad_ref", f"{k}: given twice")
        it[k] = style[k]
        explicit.add(k)
    refs: dict[str, dict] = {}
    for field, path in plan.items():
        if field in explicit and field not in {
            k for k, v in (item.get("style") or {}).items() if is_ref(v)
        }:
            continue  # 直接写的字面值压过 role / 缺省角色
        value, rec = bind(field, path, eff)
        it[field] = value
        refs[field] = rec
    return it, refs


#: 明暗的写法（条目的 `shade`）：`ball` 球面高光、`soft` 上亮下暗的柔光、四个方向 = 往那边渐深
SHADES = ("ball", "soft", "n", "s", "e", "w")
#: 只给程序自己画的宽箭头、图例底用：拿深色（描边那一档）调出的一层淡彩，比填充色饱满、比描边色轻
TINTS = tuple(f"tint-{k}" for k in "nsew")


def _mix(a: str, b: str, t: float) -> str:
    x, y = ([int(c[i : i + 2], 16) for i in (1, 3, 5)] for c in (a, b))
    return "#" + "".join(f"{round(p + (q - p) * t):02X}" for p, q in zip(x, y))


def shaded(fill: object, shade: object) -> dict | None:
    """填充色 + 明暗写法 → 画布对象的 `fillGradient`（ADR 0186 的字段）；不是 `#rrggbb` 回 None。"""
    if not (isinstance(fill, str) and _HEX.fullmatch(fill)) or shade not in SHADES + TINTS:
        return None
    white, black = "#FFFFFF", "#000000"

    def stops(*rows: tuple[float, str]) -> list[dict]:
        return [{"offset": o, "color": c} for o, c in rows]

    if shade == "ball":
        rows = ((0.0, _mix(fill, white, 0.88)), (0.45, fill), (1.0, _mix(fill, black, 0.5)))
        return {"kind": "radial", "center": [0.36, 0.32], "radius": 0.72, "stops": stops(*rows)}
    if shade == "soft":
        rows = ((0.0, _mix(fill, white, 0.45)), (1.0, _mix(fill, black, 0.06)))
        return {"kind": "linear", "from": [0.0, 0.0], "to": [0.0, 1.0], "stops": stops(*rows)}
    tint, way = shade in TINTS, shade[-1]
    a, b = {
        "e": ([0.0, 0.0], [1.0, 0.0]),
        "w": ([1.0, 0.0], [0.0, 0.0]),
        "s": ([0.0, 0.0], [0.0, 1.0]),
        "n": ([0.0, 1.0], [0.0, 0.0]),
    }[way]
    return {
        "kind": "linear",
        "from": a,
        "to": b,
        "stops": stops((0.0, _mix(fill, white, 0.86)), (1.0, _mix(fill, white, 0.62)))
        if tint
        else stops((0.0, _mix(fill, white, 0.8)), (1.0, fill)),
    }


def reshade(o: dict, old_fill: object) -> None:
    """填充色换了：由旧颜色算出来的明暗照新颜色重算（用户自己调过的渐变不动）。"""
    grad = o.get("fillGradient")
    if grad:
        for shade in SHADES + TINTS:
            if grad == shaded(old_fill, shade):
                if new := shaded(o.get("fill"), shade):
                    o["fillGradient"] = new
                return


def lighten(hexcolor: object, fallback: str = "#f8eddf") -> str:
    """往白里混 40 %（疏水核心底带色）；不是 `#rrggbb` 用 `fallback`。旧文档的疏水底带还引用着这个**派生色**算法：引用记录带 `derive: "lighten"` 时，改变量按它重算。"""
    if isinstance(hexcolor, str) and _HEX.fullmatch(hexcolor):
        rgb = [int(hexcolor[i : i + 2], 16) for i in (1, 3, 5)]
        return "#" + "".join(f"{round(c + (255 - c) * 0.40):02x}" for c in rgb)
    return fallback


_DERIVE = {"lighten": lighten}


def derived(rec: dict, token_value: object) -> object:
    """引用记录里 token 值 → 对象字段值：没有 `derive` 就是它本身；有就套那个函数（派生色随变量一起重算）。"""
    fn = _DERIVE.get(rec.get("derive")) if isinstance(rec, dict) else None
    return fn(token_value) if fn else token_value


def apply_token_change(objects: list[dict], old: dict, new: dict) -> dict:
    """token 变了：重写引用它的对象（**原地改 `objects`**）。回 `{"changes": [...], "rewritten": 个数, "kept": [{id, field}]}`。

    只动「引用的 token 值真的变了」的字段：当前字面值 == 记录的 `v` → 写新值并更新记录；不相等 = 被手改过 → 保留字面值、断开这个字段的引用。"""
    changes: list[dict] = []
    kept: list[dict] = []
    rewritten = 0
    for o in objects:
        refs = o.get("styleRefs") if isinstance(o, dict) else None
        if not isinstance(refs, dict):
            continue
        for field, rec in list(refs.items()):
            if not isinstance(rec, dict) or rec.get("ref") not in new:
                continue
            path = rec["ref"]
            new_v = derived(rec, new[path])
            if new_v == derived(rec, old.get(path)):
                continue  # 这个 token 没变（派生色按派生后的值比）
            if o.get(field) != rec.get("v"):
                del refs[field]  # 被手改过：不冲掉，断开
                kept.append({"id": o.get("id"), "field": field})
                continue
            before = o.get(field)
            o[field] = new_v
            rec["v"] = new_v
            changes.append({"id": o.get("id"), "field": field, "before": before, "after": new_v})
            if field == "fill" and o.get("fillGradient"):
                was = o["fillGradient"]
                reshade(o, before)
                if o["fillGradient"] != was:
                    row = {"id": o.get("id"), "field": "fillGradient"}
                    changes.append({**row, "before": was, "after": o["fillGradient"]})
            rewritten += 1
        if not refs:
            o.pop("styleRefs", None)
    return {"changes": changes, "rewritten": rewritten, "kept": kept}
