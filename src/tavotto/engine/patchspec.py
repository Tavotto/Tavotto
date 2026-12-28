"""Patch 规范化与内容寻址哈希——**唯一权威实现**（纯标准库）。

override patch 是「谁（gid）的哪个属性（prop）改成什么（value）」的全量列表。
同一份修改可以有无数种等价写法：条目顺序不同、同一个 (gid, prop) 写了两遍、
夹杂着前端没清干净的垃圾条目。要让「这两次渲染是不是同一件事」可判定
（缓存命中、幂等重放、supervisor 的请求去重），必须先把它压成唯一形态。

规范化的三条规则（**改任何一条都是破坏性变更**）：

1. **形状校验**：条目必须是对象，`gid`/`prop` 为非空字符串，`value` 是 JSON 值
   （null / bool / 整数 / 有限浮点 / 字符串 / 数组 / 键为字符串的对象）；
   可选的 `identity`（目标身份，ADR 0083）若出现必须是非空字符串。
   不合规的条目**不静默丢弃**——`canonicalize_with_diagnostics()` 把它们连同
   原因一起交出来，调用方才有机会把「前端发了脏数据」报出来。
2. **去重 last-wins**：同一个 (gid, prop) 只留最后一条（与 `overrides.apply`
   建 `new` 表时的语义一致：后写的赢）。
3. **排序**：按 (gid, prop) 字典序。这只决定**身份**，不决定应用顺序——
   几何优先级（size_mm → position → 其余）是 `overrides.apply` 内部的事，
   worker 应用的永远是**请求里那份原始列表**，不是这里排过序的。

`canonical_json()` 是确定性序列化：`sort_keys` + 无空格分隔符 +
`ensure_ascii=False`（UTF-8 原样出字），浮点走 Python 的最短往返 repr。
`patch_hash()` 就是它的 SHA-256。

**Rust supervisor（tavotto-workerd）必须逐字节复现这里的输出**，
golden vectors 在 `tests/golden/patch_vectors.json`；契约与已知的跨语言坑
（`1e-07` 的指数写法、int/float 之分、整数区间）见
`docs/adr/0003-worker-protocol-v1.md`。改任何一侧都必须同步另一侧 + 向量文件。

本模块被 Flask 父进程（`pool.py`）与 worker 子进程（`worker.py` 直接
`import patchspec`）共用，**只许纯标准库**，且不得使用相对 import
（worker 是把 engine 目录塞进 sys.path 后平铺 import 的）。
"""

from __future__ import annotations

import hashlib
import json
import math

#: 规范条目的键。`identity`（ADR 0083，目标身份）是**可选**的第四个：带了它，
#: 渲染结果就取决于它（对不上的那条不应用），所以它必须参与身份判定；没带的
#: 条目规范形与哈希与引入它之前逐字节相同（存量文档 / 基线里的 patch_hash 不变）。
#: 其余多出来的字段一律丢弃——真要再加，同样是两侧 + 向量一起改，不是这里悄悄放行。
_FIELDS = ("gid", "prop", "identity", "value")

#: 整数的安全区间 = i64。Python 整数是任意精度，JSON 也不限位数，但 Rust 侧
#: 的 serde_json 默认只认 i64/u64——放行一个 10^30 会让两边的序列化当场分叉。
#: override 的值是颜色 / 字号 / 分数坐标，撞不到这条线；撞到了就是脏数据。
_INT_MIN = -(2**63)
_INT_MAX = 2**63 - 1

#: 嵌套深度上限。value 合法的嵌套只有 pos_frac / endpoints_frac 这类一两层的
#: 数组，给到 32 已经绰绰有余；设上限是为了让恶意/损坏输入撞墙而不是递归爆栈。
_MAX_DEPTH = 32


def _value_problem(value: object, depth: int = 0) -> str:
    """value 不是合法 JSON 值时回一句机器可读的原因，合法回空串。"""
    if depth > _MAX_DEPTH:
        return "value_too_deep"
    if value is None or isinstance(value, (str, bool)):
        return ""
    if isinstance(value, int):  # bool 已在上面拦掉（bool 是 int 的子类）
        return "" if _INT_MIN <= value <= _INT_MAX else "int_out_of_range"
    if isinstance(value, float):
        # NaN / Infinity 不是 JSON 值。Python 的 json 默认会写出裸 `NaN`，
        # 任何严格解析器（serde_json 在内）都读不了——必须在入口挡掉。
        return "" if math.isfinite(value) else "non_finite_float"
    if isinstance(value, list):
        for item in value:
            problem = _value_problem(item, depth + 1)
            if problem:
                return problem
        return ""
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                return "non_string_object_key"
            problem = _value_problem(item, depth + 1)
            if problem:
                return problem
        return ""
    # tuple / set / bytes / numpy 标量……都走不到 JSON 里去（真要用先转成
    # 列表或数字，别指望这里替调用方猜）
    return f"unsupported_type:{type(value).__name__}"


def _brief(entry: object, limit: int = 200) -> str:
    """诊断里回显条目本体——只截一小段，别把整份脏数据塞进日志。"""
    text = repr(entry)
    return text if len(text) <= limit else text[:limit] + "…"


def make_patch(gid: str, prop: str, value: object, *, identity: str | None = None) -> dict:
    """Build one override without rounding its value or normalizing the batch."""
    item = {"gid": gid, "prop": prop, "value": value}
    if identity is not None:
        item["identity"] = identity
    return item


class SourcePatch(dict):
    """An override read from the source file, not derived from the user's edits."""


def from_source(patches) -> list[dict]:
    """Mark overrides where they are read or backfilled from the source file."""
    return [SourcePatch(patch) for patch in patches]


def with_patch_value(patch: dict, value: object) -> dict:
    """Keep target identity and any caller metadata when deriving an effective edit."""
    return patch | make_patch(patch["gid"], patch["prop"], value)


def canonicalize_with_diagnostics(
    patches: object,
) -> tuple[list[dict], list[dict]]:
    """规范化并同时交出被剔除的条目。

    回 `(canonical, dropped)`；`dropped` 每项形如
    `{"index": 3, "reason": "bad_gid", "entry": "…"}`（`index` 为 -1 表示
    整个 patches 就不是列表）。**剔除永远是可见的**——静默丢一条 patch，
    用户看到的是「我改了颜色但没生效」，没有任何线索。
    """
    if not isinstance(patches, (list, tuple)):
        return [], [{"index": -1, "reason": "patches_not_a_list", "entry": _brief(patches)}]

    dropped: list[dict] = []
    # (gid, prop) -> (identity 或 None, value)：last-wins 以**整条**为单位，
    # 后一条没带 identity 就是没有 identity，不从前一条继承
    merged: dict[tuple[str, str], tuple[str | None, object]] = {}
    for i, entry in enumerate(patches):
        if not isinstance(entry, dict):
            dropped.append({"index": i, "reason": "not_an_object", "entry": _brief(entry)})
            continue
        gid, prop = entry.get("gid"), entry.get("prop")
        if not isinstance(gid, str) or not gid:
            dropped.append({"index": i, "reason": "bad_gid", "entry": _brief(entry)})
            continue
        if not isinstance(prop, str) or not prop:
            dropped.append({"index": i, "reason": "bad_prop", "entry": _brief(entry)})
            continue
        if "value" not in entry:
            dropped.append({"index": i, "reason": "missing_value", "entry": _brief(entry)})
            continue
        identity = entry.get("identity")
        if "identity" in entry and (not isinstance(identity, str) or not identity):
            dropped.append({"index": i, "reason": "bad_identity", "entry": _brief(entry)})
            continue
        problem = _value_problem(entry["value"])
        if problem:
            dropped.append({"index": i, "reason": problem, "entry": _brief(entry)})
            continue
        merged[(gid, prop)] = (identity, entry["value"])  # last-wins

    canonical = [
        make_patch(gid, prop, value, identity=identity)
        for (gid, prop), (identity, value) in sorted(merged.items())
    ]
    return canonical, dropped


#: 刻度的间隔 / 位置只在对应的模式下生效：值属性 → (模式属性, 它要的模式)
_TICK_SWITCHES = {
    "major_step": ("major_mode", "step"),
    "major_values": ("major_mode", "fixed"),
    "minor_step": ("minor_mode", "step"),
}


def tick_switch(prop: str) -> str | None:
    """这个刻度值属性要配的模式属性。"""
    return _TICK_SWITCHES.get(prop, (None, None))[0]


def complete_tick_modes(
    patches: list[dict], fields_of, previous: object = ()
) -> tuple[list[dict], list[dict], list[dict]]:
    """AI / MCP 入口用：调用方给了刻度间隔或位置、没给模式时补上模式。

    引擎对只存着间隔的 override 一直按「模式没开」处理，已存排版靠这一点保持原样，
    所以补全只能发生在调用方提出修改的地方，不能进渲染。`fields_of(gid)` 回该元素
    此刻可改的属性名；`previous` 是会话里已经在用的列表，原样带回来的「只有间隔」
    不补。同一属性写了几次时只看最后那条（与 `canonicalize` 同一条 last-wins），等价的
    两份列表补出来一样；补的那几条接在末尾。返回 `(patches, added, conflicts)`：`added`
    是补上的模式，`conflicts` 是给了间隔却又把模式指到别处、因而不会生效的值。
    """
    final = {(p["gid"], p["prop"]): p for p in patches}  # last-wins
    given = {key: p["value"] for key, p in final.items()}
    before = {(p["gid"], p["prop"]): p["value"] for p in previous or ()}
    added: dict[tuple[str, str], dict] = {}
    conflicts = []
    for patch in final.values():
        gid, prop, value = patch["gid"], patch["prop"], patch["value"]
        if prop not in _TICK_SWITCHES:
            continue
        switch, wanted = _TICK_SWITCHES[prop]
        # 0 / 空列表是「沿用当前刻度」，没有要求任何东西
        if not value or switch not in fields_of(gid):
            continue
        mode = given.get((gid, switch))
        if mode is None:
            if (gid, prop) in before and before[gid, prop] == value and (gid, switch) not in before:
                continue
            if (
                switch == "major_mode"
                and given.get((gid, "major_step"))
                and given.get((gid, "major_values"))
            ):
                conflicts.append({"gid": gid, "prop": prop, "value": value, "mode": None})
                continue
            added[gid, switch] = make_patch(gid, switch, wanted, identity=patch.get("identity"))
        elif mode != wanted:
            conflicts.append({"gid": gid, "prop": prop, "value": value, "mode": mode})
    rows = list(added.values())
    return [*patches, *rows], rows, conflicts


def canonicalize(patches: object) -> list[dict]:
    """规范化后的 patch 列表（不关心被剔除了什么时用这个）。"""
    return canonicalize_with_diagnostics(patches)[0]


def canonical_json(patches: object) -> str:
    """确定性序列化：同一份修改的任何等价写法都得到同一个字符串。

    * `sort_keys=True` —— 键序固定为 gid < prop < value；**对嵌套对象同样
      生效**（value 里的 `{"b":…,"a":…}` 会被写成 `{"a":…,"b":…}`），
      所以 `json.dumps(canonicalize(x))` 不等于这里的输出，别自己拼
    * `separators=(",", ":")` —— 不留任何空白
    * `ensure_ascii=False` —— 中文 / µ / ⁻¹ 原样出字（编码时统一 UTF-8）
    * `allow_nan=False` —— 非有限浮点已在规范化时剔除，这里是第二道保险
    """
    return json.dumps(
        canonicalize(patches),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def patch_hash(patches: object) -> str:
    """`"sha256:" + sha256(canonical_json(...).encode("utf-8")).hexdigest()`。

    带算法前缀是为了将来能换算法而不必猜这串十六进制是什么。
    """
    digest = hashlib.sha256(canonical_json(patches).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"
