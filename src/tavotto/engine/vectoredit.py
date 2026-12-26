"""Agent 改画布上已有的矢量对象（ADR 0212 第 1 期）：选择器 + 补丁式写入（改字段、挪位置、删除）。

与 0208 的「加」同一条路：读排版 → 方案（服务端算出改后的对象、核对、**复述改了谁、从什么改成什么**）→ 写入（带回摘要、
锁里再核修订号、先存撤销副本）→ 一步撤销。写入与撤销共用 `layoutannotate.write_canvas` / `undo`，锁与冲突判据只有一份。

**能改什么**（维护者 2026-11-25 定）：画布上全部矢量对象（文字 / 箭头 / 形状 / 路径），含用户手画的；子图、图片与其它类型不在此列，
图内数据元素走 `apply_overrides`。

补丁是一列操作，每条只点名一个对象：

* `{"op": "set", "id", "set": {字段: 值}}`：字段只认字段表（`profiles/agent_objects.json`）里这一类的键 + 几何（x / y / w / h /
  rotationDeg）+ 名字 + 锁定 / 隐藏；值照字段表的上下限校验。不认识的键、越界的值整批拒；
* `{"op": "move", "id", "by_mm": [dx, dy]}`，或 `{"op": "move", "id", "to": 位置, "attach": 方位点 | "from" | "to"}`：
  位置写法与 0208 相同（锚点 + 偏移，数据点从导出实测）；箭头的 `attach: "to"` = 把箭头尖对到那里（整支平移，不改形）；
* `{"op": "delete", "id"}`；
* `{"op": "resize", "id" | "ids", "scale"}` 或 `{…, "w"?, "h"?}`，可带 `"keep": 方位点`（缺省 center）：改大小时那个点在页面上不动；
* 第 2 期「排」（与前端同一语义，见各函数注释）：`align`（对齐到选区 / 关键对象 / 子图 / 页面，按看得见的框）、`distribute`
  （等间距 / 按间距排）、`order`（前后层级）、`group` / `ungroup`（编组一层）、`rotate`（设绝对角度，绕框中心）。
* 第 3 期「几何」（内核是前端同一份 vecops.wasm，经 `engine/vecops.py`；语义在 `engine/vectorgeom.py`，照 `lib/pathfinder.ts`）：
  `pathfinder`（`ids` + `mode`：合并 / 减去顶层 / 相交 / 排除重叠 / 分割 / 修边…）、`offset`（旁边多一个偏移后的新路径）、
  `outline_stroke`（描边变成填充轮廓）、`simplify`（在容差内删多余锚点）。布尔 / 偏移收路径与封闭形状、轮廓化收路径 / 形状 /
  箭头（形状按 `vectorgeom.to_path_object` 先换成路径，照前端 `pathfinder.asPath`），简化只收路径；
  内核不可用 = `kernel_unavailable`，其余操作照常。
* `{"op": "convert_to_path", "ids": [...]}`：形状 / 箭头换成同 id 的路径（照前端 `actions.convertToPath`，画面逐点不动）。

* 第 4 期「路径锚点」（纯函数在 `engine/pathedit.py`，照 `lib/pathEdit.ts` 与 `store/pathActions.ts`）：`move_anchors` / `move_handle` /
  `add_anchors` / `delete_anchors` / `convert_anchors` / `average_anchors` / `cut_path` / `join_paths` / `reverse_path` / `make_compound` /
  `release_compound`。锚点地址 `{sp, i}`（场景 `vector_objects[].anchors` 给的同一套）含义是**这一条操作执行时**的状态，每条复述末尾写明「现为」
  各子路径的锚点数；只收 `path`（形状先 `convert_to_path`；`make_compound` 照前端也收封闭形状）。

核对只看这次动到的对象（改后的样子），画布上没动的文字当障碍；用户早就接受的地方不重新报。
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import time
from collections import Counter
from pathlib import Path

from . import (
    agentobjects,
    anchorfollow,
    doclock,
    drawtone,
    labelavoid,
    layoutannotate as la,
    mechanism,
    mechcheck,
    mechgroup,
    pathedit as pedit,
    prousage,
    scenecurves,
    styletokens,
    svgdraw,
    svgrevise,
    vecops,
    vectorcheck,
    vectorgeom,
    vectorscene,
)

#: 能改的对象类型（矢量对象）
EDITABLE_TYPES = ("text", "arrow", "shape", "path")
#: 字段表之外、编辑时额外允许的键（新建时不给 Agent，改已有对象时可以）
EDIT_ONLY = {"locked": {"kind": "bool"}, "hidden": {"kind": "bool"}}
#: 几何与名字（字段表 common 里除 id / type / groupPath 之外的键；编组走 `group` / `ungroup`）
GEOMETRY = ("x", "y", "w", "h", "rotationDeg", "name")

ERROR_CODES = (
    "bad_op",
    "unknown_object",
    "not_vector",
    "bad_field",
    "bad_value",
    "out_of_range",
    "duplicate_target",
    "kernel_unavailable",
    # 第 ③ 期（`add`）：求解器的错误码照搬（`vectorscene.ERROR_CODES`），另加三条本期特有的
    "needs_measurement",
    "ambiguous_ref",
    "label_no_room",
    "needs_confirmation",
    "provenance_data",
    "bad_item",
    "duplicate_name",
    "unknown_ref",
    "anchor_unresolvable",
    "panel_transformed",
    "bad_point",
    # 示意图（ADR 0220）：条目落地后过不了可编辑性核对
    "not_editable",
    # 全局样式变量（ADR 0223 §五）
    "unknown_token",
    "unknown_role",
    "bad_ref",
)

_KIND_WORD = {"text": "文字", "arrow": "箭头", "shape": "形状", "path": "路径"}

#: 编辑方案没出来时给 Agent / 模型的一句（码是 `ERROR_CODES`；index / field 在 errors 里）。插件与桌面改图助手共用这一份。
ERROR_WORDS = {
    "bad_op": "这条操作的写法不对",
    "unknown_object": "点名的对象 / 组不在这张画布上（id 取场景的 vector_objects）",
    "not_vector": "点名的不是矢量对象（子图、图片不在这里改）",
    "bad_field": "这一类对象没有这个字段",
    "bad_value": "值的类型或写法不对",
    "out_of_range": "值超出允许范围",
    "duplicate_target": "同一个对象在一条操作里点了两次",
    "label_no_room": "有标签放不下：它压在别的对象上，试遍了四个方向和引线外移也找不到不压叠的位置（点名见 field：标签>被压的对象）——换个目标、缩短文字、或把相邻对象挪开",
    "needs_measurement": "这条标注要锚在图里的数据点 / 元素上，这张图还没量过（本期只能锚在子图外框上：panel 方位点、box 框住子图）",
    "needs_confirmation": "统计标注（星号 / n.s. / p 值 / n）没写明来自你说的话，不由助手编：需要你确认",
    "provenance_data": "统计标注的来源写成了「数据」，这里没有数据上下文，不收：需要你确认",
    "bad_item": "这条标注的写法不对（kind 不认识 / 缺键 / 多了不认识的键 / 值不合法）",
    "duplicate_name": "同一批标注里有两个同名元素",
    "unknown_ref": "标注指向的子图 / 本批元素 / 画布对象不存在（子图短号取场景的 panels_by_ref；本批元素要先声明再引用；画布上已有的对象用场景里给的名字）",
    "ambiguous_ref": "`item` 锚点的名字在画布上指到了不止一个对象（显示名或组名重名）：改用场景里不重名的名字，或先给其中一个改名",
    "anchor_unresolvable": "这个锚点解不出位置",
    "panel_transformed": "这张子图旋转或翻转过：这一版只给它的外框",
    "bad_point": "方位点的名字不认识（nw n ne w center e sw s se；图内曲线 / 散点序列的元素锚点另可写 first / last）",
    "not_editable": "这批机理图对象落地后不够好改（一个东西被拆成几条、该用原生形状却画成路径、分组或命名不合规矩）：按 field 里的核对项修改后重来",
    # 全局样式变量（ADR 0223 §五）
    "unknown_token": "引用的样式变量不存在（路径见 field；可用的有 roles.<角色>.fill|line|stroke、stroke.thin|normal|bold、text.*、arrow.*、container.*、canvas 等）",
    "unknown_role": "`role` 不认识（形状用 color1 – color5、accent；文字另有 text / text.muted；箭头另有 arrow / arrow_accent）",
    "bad_ref": '样式引用的写法不对（只能写 {"ref": 路径}；fill / color 引用颜色类变量、strokePt 引用线宽类、sizePt 引用 text.size_pt；同一字段不能既写字面值又写引用）',
    "kernel_unavailable": "这台机器上的几何内核没装上：布尔 / 偏移 / 轮廓化 / 简化用不了，其余操作照常；告诉用户可在桌面里做这一步",
}


def error_hint(err: dict) -> str:
    """失败项里「具体错在哪、怎么改」的一句，中英两版（书面语）；没有可补的信息给空串。不回显输入的值，只点名条目、目标与界限。
    插件的编辑回包与桌面改图助手的失败原因共用这一份（紧跟在 `ERROR_WORDS` 那句之后）。"""
    code, field = err.get("code"), err.get("field")
    if code == "unknown_ref" and err.get("target"):
        t = err["target"]
        if err.get("forward"):
            return (
                f"「{t}」在本批里排在「{field}」之后才声明：请把被引用的条目放在前面（先声明、后引用）。"
                f' "{t}" is declared after "{field}" in this batch; put the referenced item before the items that refer to it.'
            )
        return (
            f"找不到「{t}」：本批里没有这个名字，画布上也没有同名对象；请改用本批先声明的条目名，或场景里给的名字。"
            f' "{t}" does not exist in this batch or on the canvas; use a name declared earlier in the batch, or a name from the scene.'
        )
    if code == "bad_item" and field and isinstance(err.get("detail"), str):
        return f"条目「{field}」写法不对的地方：{err['detail']}。"
    if (
        code == "out_of_range"
        and err.get("item")
        and (err.get("min") is not None or err.get("max") is not None)
    ):
        item, lo, hi = err["item"], err.get("min"), err.get("max")
        zh = (
            f"不小于 {lo}"
            if hi is None
            else (f"不大于 {hi}" if lo is None else f"在 {lo} 到 {hi} 之间")
        )
        en = (
            f"at least {lo}"
            if hi is None
            else (f"at most {hi}" if lo is None else f"between {lo} and {hi}")
        )
        return (
            f"条目「{item}」的 {field} 超出允许范围：请改成{zh}。"
            f' Item "{item}": {field} is out of range; it must be {en}.'
        )
    return ""


def _solve_detail(err: dict) -> dict:
    """求解错误里帮 Agent 改对的那几项；写法不对的另带具体是哪里（`error_hint` 念出来）。"""
    keys = ("target", "forward", *(("detail",) if err.get("code") == "bad_item" else ()))
    return {k: err[k] for k in keys if k in err}


def _new_object_error(e: dict, to_check: list, i: int) -> "EditError":
    """新对象校验没过 → `EditError`：下限 / 上限没守的给 `out_of_range`（带条目名与界限），其余仍是 `bad_value`。"""
    field, idx = e.get("field"), e.get("index")
    if e.get("code") != "out_of_range" or not isinstance(idx, int) or idx >= len(to_check):
        return EditError("bad_value", i, field)
    o = to_check[idx]
    spec = {
        **agentobjects.table()["common"],
        **agentobjects.table()["types"].get(o.get("type"), {}),
    }.get(field or "", {})
    extra = {"item": o.get("id")}
    extra.update({k: spec[k] for k in ("min", "max") if spec.get(k) is not None})
    return EditError("out_of_range", i, field, extra)


#: 补丁词汇的一份说明（给模型 / Agent 看的，**只此一处**）：插件 `tavotto_layout_edit_*` 的 `ops` 参数说明、改图助手的系统提示
#: （`engine/vectorplan.py`）都从这里取，加 / 改操作只改这里与 `apply_ops`。
OPS_DOC = (
    "补丁：一列操作，按顺序执行，服务端重算（不收算好的坐标）。每条 {op, …}："
    "set {id, set: {字段: 值}}（多个对象改成同样的值写 ids: [id, …] 代替 id，一条就够；描边、填充、线宽 strokePt、颜色 color、线型 dash（solid / dashed / dotted / longdash / dashdot / longdashdot；「改成虚线」写 dashed）、"
    "自定义虚线 dashPattern（数组，如 [4, 2]）、字号、文字、x/y/w/h、rotationDeg、name、locked、hidden；字段名用驼峰，与场景 style 里的一致）；"
    "move {id 或 ids, by_mm: [dx, dy]} 或 {id, to: 位置（同标注的锚点写法）, attach: 方位点 | from | to}（锚在它上面的箭头、连接线、标签会自动重新对准，不用另写 move）；delete {id 或 ids}；"
    "resize {id 或 ids, scale: 倍数} 或 {id 或 ids, w?, h?}（毫米；形状 / 箭头 / 路径放大缩小，中心不动，不用自己算 x / y；要让某一边或角不动另写 keep: 方位点，如 s = 底边不动；锚在它上面的箭头、标签自动跟着；文字的大小用 set 的 sizePt）；"
    'align {ids, mode: left/hcenter/right/top/vcenter/bottom, to?: "selection" | "page" | {key: id} | {panel: P1}}；'
    "distribute {ids, axis: h/v, gap_mm?}；order {id, to: front/back/forward/backward, alone?: true}（对象在组 / 示意图里时默认整组一起动；alone: true = 只动它自己、不越出它所在的组），或 {id, to: {above | below: 另一个对象的 id}}（只动它自己，放到那个对象的紧上面 / 紧下面；「放到 X 前面」写 above）；group {ids, name?}；"
    "ungroup {group}；rotate {id, deg}；pathfinder {ids, mode: unite/minus_front/minus_back/intersect/exclude/divide/"
    "trim/merge/crop}；offset {id, delta_mm, join?: miter/round/bevel}；outline_stroke {id}；simplify {id, tolerance_pt?}；"
    "convert_to_path {ids}（形状 / 箭头换成同 id 的路径）。布尔 / 偏移收路径与封闭形状，轮廓化另收直线 / 箭头，简化只收 path。"
    "rename_group {group, name}（改组名，写同组全部成员；name 空串 = 去掉名字；组 id 取场景 vector_objects 的 group）；"
    "add {items: [条目…]}（在画布上新增标注：箭头 / 文字 / 括号 / 外框 / 连线 / 形状 / 自由曲线，形状与曲线可以成批重复；一个 add 是一步；"
    "item 锚点可以引用本批里先声明的条目，也可以引用画布上已落地的对象——用场景里给的名字（对象显示名或组名），不要求同批声明）。"
    + vectorscene.ITEMS_DOC
    + mechanism.ITEMS_DOC
    + "路径锚点（只收 path，锚点地址 {sp, i} 取场景 vector_objects[].anchors，含义是这条操作执行时的状态）："
    "move_anchors {id, anchors, by_mm}；move_handle {id, anchor, which: in/out, to_mm, break_smooth?}；"
    "add_anchors {id, anchors?} 或 {id, at: {sp, seg, t}}；delete_anchors / average_anchors {id, anchors}；"
    "convert_anchors {id, anchors, to?: smooth/corner}；cut_path {id, anchors}；"
    "join_paths {id, anchors: [端点, 端点]} 或 {ids: [甲, 乙]}（留最后一个）；reverse_path {id}；"
    "make_compound {ids}；release_compound {id}。"
    "样式变量（全局样式，按角色而不是逐对象写死颜色）：条目写 role（形状：color1 – color5、accent；文字另有 text / text.muted；箭头另有 arrow / arrow_accent）"
    "或 style: {fill | color | strokePt | sizePt: {ref: 变量路径}}，服务端解析成字面值并记下引用；直接写字面值永远压过 role；"
    "set 里字段值写 {ref: 路径} = 把它挂回样式变量，写字面值 = 断开。"
    "示意图框 frame 默认就是 container 角色（线色 container.line、线宽 container.stroke，不涂底；要涂底写 style: {fill: {ref: container.fill}}）；"
    "frame 可带 tokens: {preset?, values?}（框级覆盖：只对这个框和框里的条目生效，叠在画布级之上）。"
)
#: 只给**读写排版文件**的入口（插件 `tavotto_layout_edit_*`）的补充说明：画布级样式变量要落到文件里，桌面内存里的改图助手没有这条路（`propose_memory` 拒收）
OPS_DOC_TOKENS = (
    "set_tokens {tokens?: {路径: 值}, preset?: color | gray, reset?: [路径], frame?: 示意图框名}（改画布级样式变量：引用它的对象全部跟着变，一次写入、一步撤销；"
    "被手动改过的对象保留原值并在复述里列出；带 frame = 只改这个示意图框的框级覆盖，框外不受影响，frame 写外框线显示名或框的组名）。"
)


class EditError(Exception):
    def __init__(
        self,
        code: str,
        index: int | None = None,
        field: str | None = None,
        extra: dict | None = None,
    ) -> None:
        assert code in ERROR_CODES, code
        super().__init__(code)
        self.code, self.index, self.field = code, index, field
        #: 帮 Agent 改对的定位信息（`target` / `forward` / `item` / `min` / `max`）；只放名字与界限，不回显输入的值
        self.extra = extra or {}

    def as_dict(self) -> dict:
        out: dict = {"code": self.code}
        if self.index is not None:
            out["index"] = self.index
        if self.field is not None:
            out["field"] = self.field
        out.update(self.extra)
        return out


# ------------------------------------------------------------------ 选


def _box(o: dict) -> list[float]:
    return [float(o.get("x", 0)), float(o.get("y", 0)), float(o.get("w", 0)), float(o.get("h", 0))]


#: 简述里带出当前值的字段种类：字号、线宽、颜色、填充、虚线、端型这类「改成多少」要看的现值；
#: 文字另有 `text`，几何在 `box_mm` / 锚点里，渐变与端点体积大不列
_STYLE_KINDS = {"number", "int", "bool", "color", "color_or_null", "enum", "dash_pattern"}


def _style(o: dict) -> dict:
    """对象此刻的样式值（只列对象上有的键）：模型要「字号翻倍」「把红箭头加粗」就得看得到现值（Codex #2303）。"""
    spec = agentobjects.table()["types"].get(o.get("type"), {})
    return {
        k: o[k] for k, f in spec.items() if k in o and k != "text" and f.get("kind") in _STYLE_KINDS
    }


def _brief(o: dict, objects: list[dict] | None = None) -> dict:
    out = {
        "id": o.get("id"),
        "type": o.get("type"),
        "name": o.get("name"),
        "text": o.get("text") if o.get("type") == "text" else None,
        "box_mm": _box(o),
        "by_agent": (o.get("anchor") or {}).get("by") == "agent",
        "locked": bool(o.get("locked")),
        "hidden": bool(o.get("hidden")),
        "group": (o.get("groupPath") or ([o["groupId"]] if o.get("groupId") else None)),
        "style": _style(o),
    }
    if objects is not None:
        # 组名（ADR 0208 前置 6.0）：这个对象组链上有名字的组 {组 id: 名字}（读法 `agentobjects.group_name_of`）；都没名字不加键
        names = {g: n for g in _gpath(o) if (n := agentobjects.group_name_of(objects, g))}
        if names:
            out["group_names"] = names
    if o.get("type") == "path":
        # 路径：每条子路径的闭合与锚点数（锚点地址 `{sp, i}` 的范围）；逐点清单由 `read_scene` 在预算内另附
        subs = vectorgeom.path_to_mm(o)
        out["anchor_count"] = sum(len(sp["nodes"]) for sp in subs)
        out["subpaths"] = [
            {"sp": k, "closed": sp["closed"], "count": len(sp["nodes"])}
            for k, sp in enumerate(subs)
        ]
        out["rotation_deg"] = float(o.get("rotationDeg") or 0.0)
    return out


#: 场景里锚点清单的预算：每个路径最多列多少个（点名了 `ids` 时放宽）、整次读取最多列多少个；超出的只给 `subpaths` 计数
ANCHORS_PER_PATH = 60
ANCHORS_PER_PATH_TARGETED = 200
ANCHORS_PER_SCENE = 400


def path_anchors(o: dict) -> list[dict]:
    """路径的锚点清单（页面 mm、已旋转，两位小数）：`{sp, i, at_mm, smooth}`，有曲线手柄的再带 `in_mm` / `out_mm`。
    下标与编辑操作的锚点地址是同一套（`vectorgeom.path_to_mm`）。"""
    out = []
    for si, sp in enumerate(vectorgeom.path_to_mm(o)):
        for k, n in enumerate(sp["nodes"]):
            row: dict = {
                "sp": si,
                "i": k,
                "at_mm": [round(v, 2) + 0.0 for v in pedit.rotate_point(o, n["p"])],
                "smooth": n["smooth"],
            }
            for key in ("in", "out"):
                if n[key] != n["p"]:
                    row[f"{key}_mm"] = [round(v, 2) + 0.0 for v in pedit.rotate_point(o, n[key])]
            out.append(row)
    return out


_QUERY_KEYS = ("ids", "types", "name", "text", "by_agent", "within", "anchored_to")


def check_query(query: object) -> dict:
    """选择条件的形状：不认识的键、写错类型的值抛 `EditError("bad_op", field=键)`（不悄悄当成「全选」）。"""
    if query is None:
        return {}
    if not isinstance(query, dict):
        raise EditError("bad_op", field="select")
    for k, v in query.items():
        ok = {
            "ids": lambda v: isinstance(v, list) and all(isinstance(x, str) for x in v),
            "types": lambda v: isinstance(v, list) and all(x in EDITABLE_TYPES for x in v),
            "name": lambda v: isinstance(v, str),
            "text": lambda v: isinstance(v, str),
            "by_agent": lambda v: isinstance(v, bool),
            "within": lambda v: (
                isinstance(v, list) and len(v) == 4 and all(agentobjects._is_num(x) for x in v)
            ),  # noqa: SLF001
            "anchored_to": lambda v: isinstance(v, str),
        }.get(k)
        if ok is None or not ok(v):
            raise EditError("bad_op", field=f"select.{k}")
    return dict(query)


def select(canvas: dict, query: dict | None = None) -> list[dict]:
    """画布上的矢量对象，按条件筛（条件之间是「且」）：`ids`、`types`、`name`（包含）、`text`（文字内容包含）、
    `by_agent`、`within`（画布毫米框 `[x, y, w, h]`，与对象框相交）、`anchored_to`（0208 锚点里指着的子图对象 id）。
    回每个对象的简述（id、类型、名字、文字、毫米框、是不是 Agent 加的、锁定 / 隐藏、所在组）。"""
    q = query or {}
    out = []
    all_objs = [o for o in canvas.get("objects") or [] if isinstance(o, dict)]
    for o in canvas.get("objects") or []:
        if not isinstance(o, dict) or o.get("type") not in EDITABLE_TYPES:
            continue
        if "ids" in q and o.get("id") not in q["ids"]:
            continue
        if "types" in q and o.get("type") not in q["types"]:
            continue
        if "name" in q and q["name"] not in str(o.get("name") or ""):
            continue
        if "text" in q and q["text"] not in str(o.get("text") or ""):
            continue
        if "by_agent" in q and ((o.get("anchor") or {}).get("by") == "agent") != bool(
            q["by_agent"]
        ):
            continue
        if "within" in q:
            x, y, w, h = (float(v) for v in q["within"])
            bx, by, bw, bh = _box(o)
            if bx > x + w or bx + bw < x or by > y + h or by + bh < y:
                continue
        if "anchored_to" in q:
            refs = {
                (a.get("data") or a.get("element") or {}).get("panel")
                or (a.get("panel") or {}).get("id")
                for a in (o.get("anchor") or {}).get("anchors") or []
            }
            if q["anchored_to"] not in refs:
                continue
        out.append(_brief(o, all_objs))
    return out


#: 场景里一页最多列多少个矢量对象（回包的 token 量）。一个对象的简述实测约 200–400 字节（紧凑 JSON，带样式的文字对象约 400），
#: 一页约 3–6 万字节（约 1–2 万 token）；路径的锚点清单另受下面的锚点预算约束。多出来的不丢：`offset` 翻页取，
#: 或用 `select` 缩小。
VECTOR_OBJECTS_SHOWN = 150

#: 插件桥用它认「这个引擎能翻页」（旧引擎没有这个常量 → 桥不传 `offset`）
SCENE_PAGING = True


def scene_objects(canvas: dict, refs: dict, query: dict, offset: int = 0) -> dict:
    """场景里的 `vector_objects`（`read_scene` 的那一段）：从一份**已在内存里的画布**现算，不读盘。
    桌面改图助手（ADR 0212 第 6 期）从前端给的内存快照用同一个函数，形状与插件读到的逐键相同。
    `refs` = 场景里子图短号 → 子图对象 id。
    `offset`：从筛出来的第几个开始列（从 0 数）。顺序是画布 `objects` 的顺序（叠放次序自下而上），同一份排版修订内不变；
    `vector_objects_total` 是筛出来的总数，与页无关。锚点预算按页算。"""
    q = dict(query)
    # `anchored_to` 收场景里的子图短号（P1）或子图对象 id：落盘的锚点记的是对象 id
    if q.get("anchored_to") in refs:
        q["anchored_to"] = refs[q["anchored_to"]]
    picked = select_objects(canvas, q)
    shown = picked[offset : offset + VECTOR_OBJECTS_SHOWN]
    by_id = {o.get("id"): o for o in canvas.get("objects") or [] if isinstance(o, dict)}
    cap = ANCHORS_PER_PATH_TARGETED if "ids" in q else ANCHORS_PER_PATH
    left, omitted = ANCHORS_PER_SCENE, False
    for b in shown:
        if b["type"] != "path":
            continue
        if b["anchor_count"] <= min(cap, left):
            b["anchors"] = path_anchors(by_id[b["id"]])
            left -= b["anchor_count"]
        else:
            omitted = True
    out = {"vector_objects": shown, "vector_objects_total": len(picked)}
    # 可引用名（ADR 0223 第 2 期先决 ①）：`add` 的 `item` 锚点可以指画布上已有的对象——用这里的 `name`（对象显示名）或 `groups[].name`（组名）；
    # `referable: false` = 名字重了，会回 `ambiguous_ref`
    objs = [o for o in canvas.get("objects") or [] if isinstance(o, dict)]
    table = vectorgeom.canvas_name_table(objs)
    for b in shown:
        if b.get("name"):
            b["referable"] = table.get(b["name"]) not in (None, vectorscene.AMBIGUOUS)
    group_names = {n for o in objs for n in (o.get("groupNames") or {}).values() if n}
    if group_names:
        out["groups"] = [
            {"name": n, "referable": table.get(n) not in (None, vectorscene.AMBIGUOUS)}
            for n in sorted(group_names)
        ]
    if omitted:
        out["anchors_note"] = (
            f"锚点清单只给不超过 {cap} 个锚点的路径、整次最多 {ANCHORS_PER_SCENE} 个；没列的路径只有 subpaths 里的计数，"
            "用 select {ids: [路径 id]} 单独读（单个路径放宽到 "
            f"{ANCHORS_PER_PATH_TARGETED} 个）；锚点更多的路径不列清单"
        )
    return out


def panel_refs(canvas: dict) -> dict:
    """子图短号（P1、P2…，按画布顺序）→ 子图对象 id；与 `layoutannotate.measure_panels` 的编号同一规则。"""
    return {
        f"P{n}": p.get("id")
        for n, p in enumerate(la._figure_panels(canvas), start=1)  # noqa: SLF001
    }


def memory_scene(canvas: dict, select: dict | None = None) -> dict:
    """内存快照：与 `read_scene` 的 `vector_objects` 一支同形，另带页面与子图短号表（桌面改图助手出方案的输入）。
    选择条件写错抛 `EditError("bad_op")`。"""
    return {
        **scene_objects(canvas, panel_refs(canvas), check_query(select)),
        "canvas_id": canvas.get("id"),
        "page": la._page(canvas),  # noqa: SLF001
        "panels_by_ref": panel_refs(canvas),
    }


def read_scene(
    project: str | Path,
    name: str,
    measure,
    *,
    canvas_id: str | None = None,
    select: dict | None = None,
    offset: int = 0,
) -> dict:
    """0208 的场景 + 画布上能改的矢量对象（`select` 筛；写错抛 `LayoutError("bad_select")`，不当成全选；
    `offset` 翻页，见 `scene_objects`）。"""
    query = None
    try:
        query = check_query(select)
    except EditError as exc:
        raise la.LayoutError("bad_select", field=exc.field) from exc

    def extend(canvas: dict, refs: dict) -> dict:
        return scene_objects(canvas, refs, query, offset)

    return la.read_scene(project, name, measure, canvas_id=canvas_id, extend=extend)


select_objects = select  # `read_scene` 的参数也叫 select


# ------------------------------------------------------------------ 改


def _spec_for(o: dict, field: str) -> dict | None:
    t = agentobjects.table()
    if field in EDIT_ONLY:
        return EDIT_ONLY[field]
    if field in GEOMETRY:
        return t["common"].get(field)
    return t["types"].get(o.get("type"), {}).get(field)


#: 模型常写的另一种字段写法 → 字段表里的名字：`add` 条目 / 对象描述（`agentobjects` 的 `_appearance`）用下划线
#: （`dash_pattern`、`line_cap`、`stroke_pt`），字段表是驼峰；线型在界面上叫「线型」，字段名是 `dash`（#2976）
_FIELD_ALIASES = {"line_style": "dash", "linestyle": "dash", "lineStyle": "dash"}


def _canonical_field(o: dict, field: str) -> str:
    """`set` 里的字段名 → 字段表里的名字：字段表认得的原样；不认得的先看别名，再看下划线写法转驼峰
    （`dash_pattern` → `dashPattern`），转出来仍不在这一类的字段表里就原样交还（照旧 `bad_field`）。"""
    if _spec_for(o, field) is not None or not isinstance(field, str):
        return field
    alt = _FIELD_ALIASES.get(field)
    if alt is None and "_" in field:
        head, *rest = field.split("_")
        alt = head + "".join(w[:1].upper() + w[1:] for w in rest)
    return alt if alt is not None and _spec_for(o, alt) is not None else field


def has_field(o: dict, field: object) -> bool:
    """这个对象能不能用 `set` 写这一项（认别名写法）。"""
    return isinstance(field, str) and _spec_for(o, _canonical_field(o, field)) is not None


def _point_of(o: dict, attach: str) -> tuple[float, float]:
    """对象上的一个点**画出来**在哪：框里的位置再绕框中心顺时针转 `rotationDeg`（与导出 `plan._object_transform`
    同一个方向）——转过的箭头按没转的框算尖端，挪完看得见的尖端会落在别处（Codex #2220）。"""
    x, y, w, h = _box(o)
    if o.get("type") == "arrow" and attach in ("from", "to"):
        p = o.get("start" if attach == "from" else "end") or {"rx": 0.0, "ry": 0.0}
        px, py = x + float(p["rx"]) * w, y + float(p["ry"]) * h
    elif attach in vectorscene.POINTS:
        fx, fy = vectorscene.POINTS[attach]
        px, py = x + fx * w, y + fy * h
    else:
        raise EditError("bad_op", field="attach")
    deg = float(o.get("rotationDeg") or 0.0)
    if not deg:
        return (px, py)
    cx, cy = x + w / 2, y + h / 2
    c, sn = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return (cx + (px - cx) * c - (py - cy) * sn, cy + (px - cx) * sn + (py - cy) * c)


def _label(o: dict) -> str:
    who = o.get("name") or (f"「{o.get('text')}」" if o.get("type") == "text" else None)
    kind = _KIND_WORD.get(o.get("type"), o.get("type"))
    x, y, w, h = _box(o)
    return f"{kind}{who or ''}（{o.get('id')}，约在 {x + w / 2:.0f}, {y + h / 2:.0f} mm）"


def _fmt(v: object) -> str:
    if isinstance(v, float):
        return f"{v:.3g}"
    if isinstance(v, (dict, list)):
        return "…"
    return str(v)


# ------------------------------------------------------------------ 排（第 2 期）：几何 / 组链的纯函数，与前端同一语义

_ALIGN_MODES = ("left", "hcenter", "right", "top", "vcenter", "bottom")
#: 模式 → (动词, 参照线名, 轴, 参照线在参照框里的位置系数)
_ALIGN_WORDS = {
    "left": ("左对齐", "左边", "x", 0.0),
    "hcenter": ("水平居中对齐", "水平中线", "x", 0.5),
    "right": ("右对齐", "右边", "x", 1.0),
    "top": ("顶对齐", "上边", "y", 0.0),
    "vcenter": ("垂直居中对齐", "垂直中线", "y", 0.5),
    "bottom": ("底对齐", "下边", "y", 1.0),
}
_ORDER_WORDS = {
    "front": "移到最上层",
    "back": "移到最下层",
    "forward": "上移一层",
    "backward": "下移一层",
}
_NDIGITS = 6

Rect4 = tuple[float, float, float, float]


def _vb(o: dict) -> Rect4:
    """看得见的外接框：照 `web/src/lib/geometry.visualBounds`（旋转过的对象绕框中心转出来再取外接矩形）。"""
    x, y, w, h = _box(o)
    deg = o.get("rotationDeg") or 0
    if not deg:
        return (x, y, w, h)
    rad = float(deg) * math.pi / 180
    c, s = abs(math.cos(rad)), abs(math.sin(rad))
    vw, vh = w * c + h * s, w * s + h * c
    return (x + w / 2 - vw / 2, y + h / 2 - vh / 2, vw, vh)


def _bounds(rects: list[Rect4]) -> Rect4:
    x = min(r[0] for r in rects)
    y = min(r[1] for r in rects)
    x2 = max(r[0] + r[2] for r in rects)
    y2 = max(r[1] + r[3] for r in rects)
    return (x, y, x2 - x, y2 - y)


def _gpath(o: dict) -> list[str]:
    """对象的组链（外 → 内）：照 `lib/groupTree.groupPathOf`（链与 groupId 对不上就只认 `[groupId]`）。"""
    g = o.get("groupId")
    if not g:
        return []
    p = o.get("groupPath")
    if (
        isinstance(p, list)
        and len(p) >= 2
        and p[-1] == g
        and all(isinstance(v, str) and v for v in p)
        and len(set(p)) == len(p)
    ):
        return list(p)
    return [g]


def _unit(o: dict) -> tuple[str, str]:
    """对象在画布顶层（不在组内编辑）的单元：最外层组，或它自己。"""
    p = _gpath(o)
    return ("g", p[0]) if p else ("o", str(o.get("id")))


def _normalize_deg(deg: float) -> float:
    """照 `geometry.normalizeRotationDeg`：保留 0.1°，规范到 (-180, 180]，0 → 0。"""
    r = math.floor(deg * 10 + 0.5) / 10
    q = ((r % 360) + 360) % 360
    if q > 180:
        q -= 360
    return 0.0 if q == 0 else round(q, 1)


class _State:
    """一次补丁在对象列表副本上的工作态。"""

    def __init__(
        self,
        objects: list[dict],
        panels: dict | None,
        page: dict | None,
        context: dict | None = None,
        tokens: object = None,
        memory: bool = False,
    ) -> None:
        self.out = copy.deepcopy(objects)
        #: 桌面内存路径（改图助手，`propose_memory`）：不读写文件，画布级样式变量不走这条路
        self.memory = memory
        #: 全局样式变量（ADR 0223 §五）：画布上改过的值 + 此刻生效的全部 token；`set_tokens` 会改它们
        self.tokens: dict = copy.deepcopy(styletokens.clean_overrides(tokens))
        self.eff = styletokens.effective(self.tokens)
        self.token_changed = False
        self.token_rewritten = 0
        self.token_kept: list[dict] = []
        #: 这批 `add` 里各条目（按名字）写了 role / 引用而记下的 `{字段: {ref, v}}`，落成对象时写到 `styleRefs`
        self.refmap: dict[str, dict] = {}
        #: `add` 核统计标注来源用：`{"instruction": 用户原话 | None, "confirmed": [条目名], "strict": bool}`；没给 = 插件路径（不核原话）
        self.context = context
        self.panels = panels or {}
        self.page = page
        self.deleted: list[str] = []
        self.touched: set[str] = set()
        self.changes: list[dict] = []
        self.echo: list[str] = []
        self.budgets = agentobjects.table()["budgets"]
        self.minted: set[str] = set()
        #: `draw_svg` 新增的对象 id：整张图自己的叠放与文字位置不按标注的规矩拦
        self.drawn: set[str] = set()
        #: `edit_drawing`：对象 id → 它画的是第几条关系（只给下一轮与核对用，不进对象）
        self.links: dict[str, str] = {}
        #: 这次补丁拆掉的组 id（写入层按它清布局组约束，#2244）
        self.ungrouped: set[str] = set()
        self.reindex()

    def reindex(self) -> None:
        self.index = {o.get("id"): i for i, o in enumerate(self.out) if isinstance(o, dict)}

    def live(self) -> list[dict]:
        return [o for o in self.out if isinstance(o, dict) and o.get("id") not in self.deleted]

    def set_order(self, live: list[dict]) -> None:
        gone = [o for o in self.out if not isinstance(o, dict) or o.get("id") in self.deleted]
        self.out = [*live, *gone]
        self.reindex()

    def set_field(self, o: dict, k: str, v: object) -> None:
        """写一个字段并记前后值；`v` 为 None = 去掉这个键（与前端落盘形态一致：缺省不写）。"""
        before = o.get(k)
        if before == v:
            return
        if v is None:
            o.pop(k, None)
        else:
            o[k] = v
        self.changes.append({"id": o["id"], "field": k, "before": before, "after": v})
        self.touched.add(o["id"])

    def set_path(self, o: dict, path: list[str]) -> None:
        """照 `groupTree.setGroupPath`：空 = 不在组里；一层只写 groupId，两层及以上才写 groupPath。"""
        self.set_field(o, "groupId", path[-1] if path else None)
        self.set_field(o, "groupPath", list(path) if len(path) >= 2 else None)
        # 名字只留在自己组链上的键里（同前端 `setGroupPath`）：拆掉的组、摘出去的层，名字一起走
        names = o.get("groupNames")
        if isinstance(names, dict):
            kept = {g: n for g, n in names.items() if g in path}
            if kept != names:
                self.set_field(o, "groupNames", kept or None)

    def shift(self, o: dict, dx: float, dy: float, i: int) -> None:
        for k, d in (("x", dx), ("y", dy)):
            if abs(d) < 1e-9:
                continue
            v = round(float(o.get(k, 0)) + d, _NDIGITS)
            spec = agentobjects.table()["common"][k]
            if agentobjects._check_value(spec, v, self.budgets) is not None:  # noqa: SLF001
                raise EditError("out_of_range", i, k)
            self.set_field(o, k, v)


def _pick(s: _State, i: int, ids: object, field: str, *, strict: bool) -> list[dict]:
    """点名的对象 + 它们顶层单元里的全部成员（前端选中成组对象 = 整组，`expandGroups`），按文档顺序。
    `strict`：组里有非矢量对象（子图 / 图片）就整批拒，因为这一步会改到它们。"""
    if (
        not isinstance(ids, list)
        or not ids
        or not all(isinstance(v, str) for v in ids)
        or len(set(ids)) != len(ids)
    ):
        raise EditError("bad_op", i, field)
    for v in ids:
        if v not in s.index or v in s.deleted:
            raise EditError("unknown_object", i, field)
        if s.out[s.index[v]].get("type") not in EDITABLE_TYPES:
            raise EditError("not_vector", i, field)
    live = s.live()
    units = {_unit(o) for o in live if o.get("id") in ids}
    members = [o for o in live if _unit(o) in units]
    if strict and any(o.get("type") not in EDITABLE_TYPES for o in members):
        raise EditError("not_vector", i, "group_member")
    return members


def _movable(s: _State, members: list[dict]) -> list[dict]:
    """照 `actions.movableTargets`：锁定的对象不动；组里只要有一个锁定，整组不动。"""
    locked_units = {_unit(o) for o in s.live() if o.get("locked") and _gpath(o)}
    return [o for o in members if not o.get("locked") and _unit(o) not in locked_units]


def _op_align(s: _State, i: int, op: dict) -> None:
    """`actions.alignSelectedTo` + `geometry.alignOneVisual`：量看得见的框，只平移 x / y；锁定的不动但算进参照框。"""
    if set(op) - {"op", "ids", "mode", "to"}:
        raise EditError("bad_op", i)
    mode = op.get("mode")
    if mode not in _ALIGN_MODES:
        raise EditError("bad_op", i, "mode")
    members = _pick(s, i, op.get("ids"), "ids", strict=True)
    to = op.get("to", "selection")
    key: dict | None = None
    if to == "selection":
        box, ref = _bounds([_vb(o) for o in members]), "选区"
    elif to == "page":
        pg = s.page or {}
        if not (pg.get("w", 0) > 0 and pg.get("h", 0) > 0):
            raise EditError("bad_op", i, "to")
        box, ref = (0.0, 0.0, float(pg["w"]), float(pg["h"])), "页面"
    elif isinstance(to, dict) and set(to) == {"key"}:
        key = next((o for o in members if o.get("id") == to["key"]), None)
        if key is None:  # 关键对象必须是点名的对象之一（前端的 primary 就在选区里）
            raise EditError("bad_op", i, "to")
        box, ref = _vb(key), f"关键对象{_short(key)}"
    elif isinstance(to, dict) and set(to) == {"panel"}:
        entry = s.panels.get(to["panel"]) if isinstance(to["panel"], str) else None
        if not entry:
            raise EditError("unknown_object", i, "to")
        box, ref = _box(entry["panel"]), f"子图 {to['panel']}"
    else:
        raise EditError("bad_op", i, "to")
    # 以关键对象为参照时它自己不动
    others = [o for o in members if o is not key]
    movable = [o for o in _movable(s, members) if o is not key]
    if not movable:
        raise EditError("bad_op", i, "locked" if others else "ids")
    for o in movable:
        vx, vy, vw, vh = _vb(o)
        dx = dy = 0.0
        if mode == "left":
            dx = box[0] - vx
        elif mode == "right":
            dx = box[0] + box[2] - vw - vx
        elif mode == "hcenter":
            dx = box[0] + (box[2] - vw) / 2 - vx
        elif mode == "top":
            dy = box[1] - vy
        elif mode == "bottom":
            dy = box[1] + box[3] - vh - vy
        else:
            dy = box[1] + (box[3] - vh) / 2 - vy
        s.shift(o, dx, dy, i)
    verb, edge, axis, frac = _ALIGN_WORDS[mode]
    line = (box[0] + frac * box[2]) if axis == "x" else (box[1] + frac * box[3])
    note = f"；{len(others) - len(movable)} 个锁定的没动" if len(others) > len(movable) else ""
    sep = " " if ref[-1].isascii() else ""
    s.echo.append(f"{verb} {len(movable)} 个对象到{ref}{sep}{edge}（{axis} = {line:.1f} mm）{note}")


def _short(o: dict) -> str:
    who = o.get("name") or (f"「{o.get('text')}」" if o.get("type") == "text" else None)
    return f"{_KIND_WORD.get(o.get('type'), o.get('type'))}{who or ''}"


def _op_distribute(s: _State, i: int, op: dict) -> None:
    """等间距 = `geometry.applyAlign` 的 hdist / vdist（两端不动，参照框是选区外接框）；
    给 `gap_mm` = `actions.setSelectionSpacing`（最左 / 最上的不动，其余依次贴上去）。量的都是看得见的框。"""
    if set(op) - {"op", "ids", "axis", "gap_mm"}:
        raise EditError("bad_op", i)
    axis = op.get("axis")
    if axis not in ("h", "v"):
        raise EditError("bad_op", i, "axis")
    members = _pick(s, i, op.get("ids"), "ids", strict=True)
    has_gap = "gap_mm" in op
    if len(op["ids"]) < (2 if has_gap else 3):
        raise EditError("bad_op", i, "ids")
    k, sz = (0, 2) if axis == "h" else (1, 3)
    kn = "x" if axis == "h" else "y"
    aw = "水平" if axis == "h" else "垂直"
    if has_gap:
        gap = op["gap_mm"]
        if not agentobjects._is_num(gap):  # noqa: SLF001
            raise EditError("bad_value", i, "gap_mm")
        gap = float(gap)
        if abs(gap) > s.budgets["max_coord_mm"]:
            raise EditError("out_of_range", i, "gap_mm")
        # 偏离前端：前端的精确间距不看锁定；Agent 这边有锁定成员就整批拒，不替用户挪锁住的东西
        if len(_movable(s, members)) != len(members):
            raise EditError("bad_op", i, "locked")
        ordered = sorted(members, key=lambda o: _vb(o)[k])
        cur = _vb(ordered[0])[k]
        for o in ordered:
            vb = _vb(o)
            s.shift(o, *((cur - vb[k], 0.0) if k == 0 else (0.0, cur - vb[k])), i)
            cur += vb[sz] + gap
        s.echo.append(
            f"{aw}按 {gap:.1f} mm 间距排 {len(members)} 个对象（最{'左' if k == 0 else '上'}的不动）"
        )
        return
    box = _bounds([_vb(o) for o in members])
    targets = _movable(s, members)
    if len(targets) < 2:
        raise EditError("bad_op", i, "locked")
    ordered = sorted(targets, key=lambda o: _vb(o)[k])
    total = sum(_vb(o)[sz] for o in ordered)
    gap = (box[sz] - total) / (len(ordered) - 1)
    cur = box[k]
    for o in ordered:
        vb = _vb(o)
        s.shift(o, *((cur - vb[k], 0.0) if k == 0 else (0.0, cur - vb[k])), i)
        cur += vb[sz] + gap
    s.echo.append(f"{aw}等间距分布 {len(ordered)} 个对象（间距 {gap:.1f} mm，{kn} 方向两端不动）")


def _order_alone(s: _State, i: int, o: dict, to: object, live: list[dict]) -> tuple[list, str]:
    """只动这一个对象（图层面板里拖一行，`actions.reorderObject`）→ `(新顺序, 复述)`。

    `to` 是 `{above | below: id}`：放到那个对象的紧上面 / 紧下面；是四个词之一：在它最内层的组里动，不越出这个组的其他成员。
    组里有示意图外框时最低只到外框线之上——框可能涂了底，再往下就被盖住、看不见了。"""
    rest = [m for m in live if m is not o]
    if isinstance(to, dict):
        where, ref = next(iter(to.items())) if len(to) == 1 else (None, None)
        if where not in ("above", "below") or not isinstance(ref, str) or ref == o["id"]:
            raise EditError("bad_op", i, "to")
        at = next((n for n, m in enumerate(rest) if m.get("id") == ref), None)
        if at is None:
            raise EditError("unknown_object", i, "to")
        rest.insert(at + (where == "above"), o)
        side = "上面" if where == "above" else "下面"
        return rest, f"把 {_label(o)} 放到 {_label(s.out[s.index[ref]])} 的{side}"
    path = _gpath(o)
    mates = [n for n, m in enumerate(rest) if not path or path[-1] in _gpath(m)]
    said = f"{'在组内' if path else ''}把 {_label(o)} {_ORDER_WORDS[to]}"
    floors = {f["id"] for f in _frame_outlines(rest)} if path else set()
    if not mates or o["id"] in {f["id"] for f in _frame_outlines([o])}:
        return live, said
    # `slot` = 插到 rest 里第几个之前；at = 它现在的位置
    at = next(n for n, m in enumerate(live) if m is o)
    low = max((n + 1 for n in mates if rest[n].get("id") in floors), default=mates[0])
    if to == "front":
        slot = mates[-1] + 1
    elif to == "back":
        slot = low
    elif to == "forward":
        slot = next((n + 1 for n in mates if n >= at), at)
    else:
        slot = max(next((n for n in reversed(mates) if n < at), at), min(low, at))
    rest.insert(slot, o)
    return rest, said


def _op_order(s: _State, i: int, op: dict, o: dict) -> None:
    """`actions.changeZOrder`：选中成组对象 = 整组一起动（组内非矢量成员也跟着，但不算「改了」）。
    `alone: true` 或 `to: {above | below: id}` = 只动这一个（`_order_alone`）。"""
    if set(op) - {"op", "id", "to", "alone"} or not isinstance(op.get("alone", False), bool):
        raise EditError("bad_op", i)
    to = op.get("to")
    if not isinstance(to, dict) and (not isinstance(to, str) or to not in _ORDER_WORDS):
        raise EditError("bad_op", i, "to")
    live = s.live()
    before = {m["id"]: n for n, m in enumerate(live)}
    if op.get("alone") or isinstance(to, dict):
        new, said = _order_alone(s, i, o, to, live)
        s.set_order(new)
        after = next(n for n, m in enumerate(new) if m is o)
        if after != before[o["id"]]:  # 被它让位的那些不算「改了」
            s.changes.append(
                {"id": o["id"], "field": "z", "before": before[o["id"]], "after": after}
            )
            s.touched.add(o["id"])
        s.echo.append(said)
        return
    members = _pick(s, i, [o["id"]], "id", strict=False)
    ids = {m["id"] for m in members}
    picked = [m for m in live if m["id"] in ids]
    rest = [m for m in live if m["id"] not in ids]
    if to == "front":
        new = rest + picked
    elif to == "back":
        new = picked + rest
    else:  # 与前端同一个单步：碰到同批的邻居就不动（避免互相挤压）
        step = 1 if to == "forward" else -1
        new = list(live)
        for m in reversed(live) if to == "forward" else live:
            if m["id"] not in ids:
                continue
            at = new.index(m)
            j = at + step
            if j < 0 or j >= len(new) or new[j]["id"] in ids:
                continue
            new.pop(at)
            new.insert(j, m)
    s.set_order(new)
    for n, m in enumerate(new):
        if before[m["id"]] != n and m.get("type") in EDITABLE_TYPES:
            s.changes.append({"id": m["id"], "field": "z", "before": before[m["id"]], "after": n})
            s.touched.add(m["id"])
    mates = f"（连同同组的 {len(members) - 1} 个）" if len(members) > 1 else ""
    s.echo.append(f"把 {_label(o)} {_ORDER_WORDS[to]}{mates}")


def _derive_gid(s: _State, i: int, member_ids: list[str]) -> str:
    """新组 id：格式与 `agentobjects.new_id("g", …)` 相同（`g_` + 8 位 `[a-z0-9]`），但由内容确定地派生——
    方案与写入各算一遍，摘要里的东西必须逐位一致，随机 id 会让「摘要对得上才写」永远对不上。"""
    taken = {o.get("id") for o in s.out if isinstance(o, dict)}
    taken |= {g for o in s.out if isinstance(o, dict) for g in _gpath(o)}
    seed = json.dumps([i, sorted(member_ids)], ensure_ascii=False)
    n = 0
    while True:
        h = hashlib.sha256(f"{seed}|{n}".encode()).digest()
        cand = "g_" + "".join(agentobjects._ID_ALPHABET[b % 36] for b in h[:8])  # noqa: SLF001
        if cand not in taken:
            return cand
        n += 1


def _op_group(s: _State, i: int, op: dict) -> None:
    """`actions.groupUnits`：选中的单元（对象或整组）收进一个新组，挂在顶层；成员挪成连续的一段、落在最上面那个的位置。"""
    if set(op) - {"op", "ids", "name"}:
        raise EditError("bad_op", i)
    name = op.get("name")
    if name is not None:
        # 与 `rename_group` / 前端 `renameGroup` 同一条：去首尾空白，空 = 不合法（不存只有空白的名字）
        name = name.strip() if isinstance(name, str) else name
        if not isinstance(name, str) or not name or len(name) > s.budgets["max_name_chars"]:
            raise EditError("bad_value", i, "name")
    members = _pick(s, i, op.get("ids"), "ids", strict=True)
    if len({_unit(o) for o in members}) < 2:
        raise EditError("bad_op", i, "ids")
    gid = _derive_gid(s, i, [m["id"] for m in members])
    ids = {m["id"] for m in members}
    new_paths = {m["id"]: [gid, *_gpath(m)] for m in members}
    if any(len(p) > s.budgets["max_group_depth"] for p in new_paths.values()):
        raise EditError("out_of_range", i, "groupPath")
    for m in members:
        s.set_path(m, new_paths[m["id"]])
        if name:  # 名字真存下来（此前只进复述）：新组的每个成员都带，同前端 `renameGroup`
            s.set_field(m, "groupNames", {**(m.get("groupNames") or {}), gid: name})
    live = s.live()
    pos = [n for n, m in enumerate(live) if m["id"] in ids]
    if pos[-1] - pos[0] != len(pos) - 1:  # 不连续：挪成一段，落在最上面那个的位置
        rest = [m for m in live if m["id"] not in ids]
        below = pos[-1] + 1 - len(pos)
        live = [*rest[:below], *[m for m in live if m["id"] in ids], *rest[below:]]
        s.set_order(live)
    tail = f"：组名 {name}" if name else ""
    s.echo.append(f"编组 {len(members)} 个对象{tail}")


def _op_rename_group(s: _State, i: int, op: dict) -> None:
    """`actions.renameGroup`：同组全部成员的 `groupNames[gid]` 一起写成同一个名字（一次、统一旧文档里不一致的名字）；空串 = 去掉。"""
    if set(op) - {"op", "group", "name"}:
        raise EditError("bad_op", i)
    gid = op.get("group")
    if not isinstance(gid, str) or not gid:
        raise EditError("bad_op", i, "group")
    name = op.get("name")
    if not isinstance(name, str) or len(name) > s.budgets["max_name_chars"]:
        raise EditError("bad_value", i, "name")
    name = name.strip()
    members = [o for o in s.live() if gid in _gpath(o)]
    if not members:
        raise EditError("unknown_object", i, "group")
    before = agentobjects.group_name_of(s.live(), gid)
    for o in members:
        names = dict(o.get("groupNames") or {})
        if name:
            names[gid] = name
        else:
            names.pop(gid, None)
        s.set_field(o, "groupNames", names or None)
    s.echo.append(
        f"组 {gid}：{before or '（无名）'} → {name or '（无名）'}（{len(members)} 个对象）"
    )


def _release_mask(s: _State, o: dict) -> None:
    for k in ("clipMask", "clipOff", "hidden"):
        s.set_field(o, k, None)


def _op_ungroup(s: _State, i: int, op: dict) -> None:
    """`actions.ungroupSelected`：只拆一层，成员（对象与子组）升到原来所在的那一层；拆剪切组时蒙版还原成普通可见对象。"""
    if set(op) - {"op", "group"}:
        raise EditError("bad_op", i)
    gid = op.get("group")
    if not isinstance(gid, str) or not gid:
        raise EditError("bad_op", i, "group")
    live = s.live()
    members = [o for o in live if gid in _gpath(o)]
    if not members:
        raise EditError("unknown_object", i, "group")
    for o in members:
        p = _gpath(o)
        if o.get("clipMask") and p[-1] == gid:
            _release_mask(s, o)
        s.set_path(o, [g for g in p if g != gid])
    # `releaseOrphanMasks`：剪切组里已经没有被裁的对象了，蒙版不再藏着；组里只剩它自己就连这一层组也拿掉
    for o in live:
        if not o.get("clipMask"):
            continue
        p = _gpath(o)
        mates = (
            [x for x in live if x is not o and not x.get("clipMask") and p[-1] in _gpath(x)]
            if p
            else []
        )
        if not mates:
            _release_mask(s, o)
            if p and not any(x is not o and p[-1] in _gpath(x) for x in live):
                s.set_path(o, p[:-1])
    s.ungrouped.add(gid)
    s.echo.append(f"取消编组 {gid}（{len(members)} 个对象升到上一层）")


def _op_resize(s: _State, i: int, op: dict, o: dict) -> None:
    """放大 / 缩小而 `keep` 那个方位点（缺省中心）在页面上不动；转过的对象按画出来的位置算（`_point_of`）。
    文字的框不决定字的大小，改字号走 `set sizePt`。"""
    if set(op) - {"op", "id", "scale", "w", "h", "keep"} or ("scale" in op) == bool(
        {"w", "h"} & set(op)
    ):
        raise EditError("bad_op", i)
    if o.get("type") == "text":
        raise EditError("bad_field", i, "text")
    keep = op.get("keep", "center")
    if not isinstance(keep, str) or keep not in vectorscene.POINTS:
        raise EditError("bad_op", i, "keep")
    scale = op.get("scale")
    if "scale" in op and (not agentobjects._is_num(scale) or scale <= 0):  # noqa: SLF001
        raise EditError("bad_value", i, "scale")
    was = _point_of(o, keep)
    for k in ("w", "h"):
        if scale is None and k not in op:
            continue
        v = op[k] if scale is None else round(float(o.get(k, 0)) * scale, _NDIGITS)
        err = agentobjects._check_value(  # noqa: SLF001
            agentobjects.table()["common"][k], v, s.budgets
        )
        if err is not None:
            raise EditError("out_of_range" if err == "out_of_range" else "bad_value", i, k)
        s.set_field(o, k, v)
    now = _point_of(o, keep)
    s.shift(o, was[0] - now[0], was[1] - now[1], i)
    size = (
        f"{'放大' if scale > 1 else '缩小'}到 {scale:g} 倍"
        if scale is not None
        else "、".join(f"{w}改成 {op[k]:g} mm" for k, w in (("w", "宽"), ("h", "高")) if k in op)
    )
    s.echo.append(f"{_label(o)}：{size}，{'中心' if keep == 'center' else keep + ' 点'}不动")


def _op_rotate(s: _State, i: int, op: dict, o: dict) -> None:
    """设绝对角度（`rotationDeg`，顺时针为正，绕框中心；x / y / w / h 不变）。落盘形态照 `normalizeRotationDeg`：
    保留 0.1°、规范到 (-180, 180]、0 = 不写这个字段。"""
    if set(op) - {"op", "id", "deg"} or "deg" not in op:
        raise EditError("bad_op", i)
    deg = op["deg"]
    if not agentobjects._is_num(deg):  # noqa: SLF001
        raise EditError("bad_value", i, "deg")
    err = agentobjects._check_value(  # noqa: SLF001
        agentobjects.table()["common"]["rotationDeg"], deg, s.budgets
    )
    if err is not None:
        raise EditError("out_of_range" if err == "out_of_range" else "bad_value", i, "deg")
    after = _normalize_deg(float(deg))
    before = float(o.get("rotationDeg") or 0.0)
    if after != before:
        s.set_field(o, "rotationDeg", after if after != 0 else None)
        s.changes[-1]["after"] = after  # 0 度不落盘，但复述里照实说转到 0
    s.echo.append(f"{_label(o)}：转到 {after:g}°（原 {before:g}°）")


# ------------------------------------------------------------------ 几何（第 3 期）：内核是前端同一份 wasm，语义照 `lib/pathfinder.ts`

_MODE_WORDS = {
    "unite": "合并",
    "minus_front": "减去顶层",
    "intersect": "相交",
    "exclude": "排除重叠",
    "divide": "分割",
    "trim": "修边",
    "merge": "合并同色",
    "crop": "裁剪",
    "minus_back": "减去后方",
}
_JOINS = ("miter", "round", "bevel")


def _kernel(i: int):
    """内核不可用（wasmtime 装不上 / 找不到 .wasm / ABI 对不上）= 这一类操作报错，其余操作照常。"""
    if not vecops.available():
        raise EditError("kernel_unavailable", i)
    return vecops


def _mint(s: _State, i: int, tag: str, seed: list[str], n: int, prefix: str = "p") -> str:
    """新对象 id：`<类型前缀>_` + 8 位 `[a-z0-9]`，由内容确定地派生（方案与写入各算一遍，摘要里的东西必须逐位一致）。"""
    taken = {o.get("id") for o in s.out if isinstance(o, dict)} | s.minted
    k = 0
    while True:
        h = hashlib.sha256(
            json.dumps([i, tag, seed, n, k], ensure_ascii=False).encode("utf-8")
        ).digest()
        cand = prefix + "_" + "".join(agentobjects._ID_ALPHABET[b % 36] for b in h[:8])  # noqa: SLF001
        if cand not in taken:
            s.minted.add(cand)
            return cand
        k += 1


def _operand(s: _State, i: int, oid: object, field: str, accept: str = "path") -> dict:
    """几何操作的操作数：未锁定、未隐藏的对象。`accept`：
    `path` = 只收路径（简化，照前端 `simplifyPaths`）；`closed` = 路径或封闭形状（布尔 / 偏移，照 `isPathfinderOperand`：
    直线 / 大括号 / 弧线与箭头不收 → `needs_closed`）；`stroke` = 路径、形状、箭头（轮廓化描边，照 `canOutlineStroke`）。
    形状 / 箭头由调用方经 `vectorgeom.as_path` 按「转为路径」那份几何换成路径再算。"""
    if not isinstance(oid, str) or oid not in s.index or oid in s.deleted:
        raise EditError("unknown_object", i, field)
    o = s.out[s.index[oid]]
    if o.get("type") not in EDITABLE_TYPES or o.get("type") == "text":
        raise EditError("not_vector", i, field)
    if o.get("locked"):
        raise EditError("bad_op", i, "locked")
    if o.get("hidden"):
        raise EditError("bad_op", i, "hidden")
    if accept == "path" and o.get("type") != "path":
        raise EditError("bad_op", i, "needs_path")
    if accept == "closed" and not vectorgeom.is_pathfinder_operand(o):
        raise EditError("bad_op", i, "needs_closed")
    return o


def _as_path(i: int, o: dict) -> dict:
    p = vectorgeom.as_path(o)
    if p is None:
        raise EditError("bad_op", i, "degenerate")
    return p


def _converted_note(o: dict) -> str:
    return "" if o.get("type") == "path" else "（先转为路径）"


def _op_convert_to_path(s: _State, i: int, op: dict) -> None:
    """`actions.convertToPath`：形状 / 箭头换成同 id 的路径（数组位置不动、画面逐点不动，几何照 `convertToPath.toPathObject`）。
    已经是路径的、文字报错（不悄悄跳过）；锁定 / 隐藏的照前端也能转。"""
    if set(op) - {"op", "ids"}:
        raise EditError("bad_op", i)
    ids = op.get("ids")
    if (
        not isinstance(ids, list)
        or not ids
        or not all(isinstance(v, str) for v in ids)
        or len(set(ids)) != len(ids)
    ):
        raise EditError("bad_op", i, "ids")
    for oid in ids:
        if oid not in s.index or oid in s.deleted:
            raise EditError("unknown_object", i, "ids")
        o = s.out[s.index[oid]]
        if o.get("type") not in EDITABLE_TYPES:
            raise EditError("not_vector", i, "ids")
        if not vectorgeom.can_convert_to_path(o):
            raise EditError("bad_op", i, "not_convertible")
    for oid in ids:
        o = s.out[s.index[oid]]
        made = vectorgeom.to_path_object(o)
        if made is None:
            raise EditError("bad_op", i, "degenerate")
        s.out[s.index[oid]] = vectorgeom.keep_identity(made, o)
        s.touched.add(oid)
        s.changes.append({"id": oid, "field": "type", "before": o.get("type"), "after": "path"})
        n = sum(len(sp["nodes"]) for sp in made["subpaths"])
        s.echo.append(f"转为路径 {_label(o)}：同一个对象（id 不变），{n} 个锚点")


def _count_check(s: _State, i: int) -> None:
    if len(s.live()) > s.budgets["max_objects"]:
        raise EditError("out_of_range", i, "objects")


def _land_plan(s: _State, i: int, live: list[dict], src: list[dict], plan: dict) -> None:
    """路径查找器 / 复合路径的落位方案（`vectorgeom.plan_replace`）落进工作态：原对象全删，结果放在最上面那个原对象原来的位置。"""
    removed = set(plan["remove"])
    new_live = [o for o in live if o.get("id") not in removed]
    new_live[plan["at"] : plan["at"]] = plan["add"]
    added = {o["id"] for o in plan["add"]}
    for o in src:
        if o["id"] not in added:
            s.deleted.append(o["id"])
            s.changes.append({"id": o["id"], "deleted": True})
    for o in plan["add"]:
        # 继承了原对象 id 的是「换掉」，其余是新长出来的
        s.changes.append(
            {"id": o["id"], "replaced" if o["id"] in plan["remove"] else "added": True}
        )
        s.touched.add(o["id"])
    s.set_order(new_live)
    _count_check(s, i)


def _op_pathfinder(s: _State, i: int, op: dict) -> None:
    """`pathfinder.runPathfinder` + `pathfinderActions.applyPlan`：选中的路径按 `mode` 运算；原对象全删，结果放在**最上面那个**
    原对象原来的数组位置（结果之间按内核给的从后往前排）；每个原对象的样式第一次被沿用时，那块结果继承它的 id 与名字。"""
    if set(op) - {"op", "ids", "mode"}:
        raise EditError("bad_op", i)
    mode = op.get("mode")
    if mode not in vectorgeom.PATHFINDER_MODES:
        raise EditError("bad_op", i, "mode")
    ids = op.get("ids")
    if (
        not isinstance(ids, list)
        or not all(isinstance(v, str) for v in ids)
        or len(set(ids)) != len(ids)
    ):
        raise EditError("bad_op", i, "ids")
    for v in ids:
        _operand(s, i, v, "ids", "closed")
    if len(ids) < 2:
        raise EditError("bad_op", i, "ids")
    live = s.live()
    # 数组顺序（从后往前），与前端 `operands` 同；形状按「转为路径」那份几何换成路径（结果继承它的 id = 换成路径）
    picked = [o for o in live if o.get("id") in set(ids)]
    src = [_as_path(i, o) for o in picked]
    kernel = _kernel(i)
    seed = sorted(ids)
    plan = vectorgeom.run_pathfinder(kernel, mode, live, src, lambda n: _mint(s, i, "pf", seed, n))
    if plan is None:
        raise EditError("bad_op", i, "empty_result")
    _land_plan(s, i, live, src, plan)
    shapes = any(o.get("type") != "path" for o in picked)
    s.echo.append(
        f"{_MODE_WORDS[mode]} {len(src)} 个{'对象' if shapes else '路径'}（{'、'.join(o['id'] for o in src)}）"
        f"{'（形状先转为路径）' if shapes else ''}"
        f"→ {len(plan['add'])} 个路径（{'、'.join(o['id'] for o in plan['add'])}）"
    )


def _insert_after(s: _State, anchor_id: str, new: dict) -> None:
    live = s.live()
    at = next(n for n, o in enumerate(live) if o.get("id") == anchor_id)
    live.insert(at + 1, new)
    s.set_order(live)


def _op_offset(s: _State, i: int, op: dict) -> None:
    """`pathfinder.offsetPaths`：原对象不动，旁边多一个偏移后的新路径（紧挨着放在它上面）；正 = 往外扩、负 = 往里缩；
    拐角跟原对象的拐角（给了 `join` 就用它，只影响这一次偏移的几何）。"""
    if set(op) - {"op", "id", "delta_mm", "join"}:
        raise EditError("bad_op", i)
    orig = _operand(s, i, op.get("id"), "id", "closed")
    o = _as_path(i, orig)
    d = op.get("delta_mm")
    if not agentobjects._is_num(d) or not math.isfinite(d) or d == 0:  # noqa: SLF001
        raise EditError("bad_value", i, "delta_mm")
    if abs(d) > s.budgets["max_coord_mm"]:
        raise EditError("out_of_range", i, "delta_mm")
    join = op.get("join")
    if join is not None and join not in _JOINS:
        raise EditError("bad_value", i, "join")
    kernel = _kernel(i)
    nid = _mint(s, i, "off", [o["id"]], 0)
    src = {**o, "lineJoin": join} if join else o
    made = vectorgeom.offset_path(kernel, src, float(d), nid)
    if made is None:
        raise EditError("bad_op", i, "empty_result")
    if join:  # 新对象的样式仍是原对象的（`join` 只管这一次几何）
        if o.get("lineJoin") is None:
            made.pop("lineJoin", None)
        else:
            made["lineJoin"] = o["lineJoin"]
    _insert_after(s, o["id"], made)
    s.touched.add(nid)
    s.changes.append({"id": nid, "added": True})
    _count_check(s, i)
    way = "往外" if d > 0 else "往里"
    s.echo.append(
        f"偏移 {_label(orig)}：{way} {abs(float(d)):.3g} mm → 新路径 {nid}（在它上面；原对象不动）"
    )


def _op_outline_stroke(s: _State, i: int, op: dict) -> None:
    """`pathfinder.outlineStrokes`：描边画出来的那块面积变成一个填充对象（填充色 = 原描边色与不透明度，无描边）。
    原对象没有填充：轮廓同 id 换掉它；有填充：原对象留下、关掉描边，轮廓作为新对象紧挨着放在它上面。"""
    if set(op) - {"op", "id"}:
        raise EditError("bad_op", i)
    orig = _operand(s, i, op.get("id"), "id", "stroke")
    if not vectorgeom.can_outline_stroke(orig):
        raise EditError("bad_op", i, "no_stroke")
    o = _as_path(i, orig)
    kernel = _kernel(i)
    nid = _mint(s, i, "out", [o["id"]], 0)
    res = vectorgeom.outline_stroke(kernel, o, nid)
    if res is None:
        raise EditError("bad_op", i, "empty_result")
    replace, extra = res
    s.out[s.index[o["id"]]] = replace
    s.touched.add(o["id"])
    note = _converted_note(orig)
    if note and extra is not None:  # 有填充的形状：留下的那个已是转出来的路径
        s.changes.append(
            {"id": o["id"], "field": "type", "before": orig.get("type"), "after": "path"}
        )
    if extra is None:
        s.changes.append(
            {"id": o["id"], "field": "subpaths", "before": "stroke", "after": "outline"}
        )
        s.echo.append(f"轮廓化描边 {_label(orig)}{note}：描边变成填充轮廓（同一个对象，id 不变）")
    else:
        s.changes.append(
            {"id": o["id"], "field": "stroke", "before": o.get("stroke"), "after": False}
        )
        _insert_after(s, o["id"], extra)
        s.touched.add(nid)
        s.changes.append({"id": nid, "added": True})
        s.echo.append(
            f"轮廓化描边 {_label(orig)}{note}：原对象关掉描边，轮廓作为新路径 {nid} 放在它上面"
        )
        _count_check(s, i)


def _op_simplify(s: _State, i: int, op: dict) -> None:
    """`pathfinder.simplifyPaths`：在容差内删掉多余的锚点；同 id、旋转、样式都不变；一个锚点都省不掉 = 不算改动（复述里照实说）。"""
    if set(op) - {"op", "id", "tolerance_pt"}:
        raise EditError("bad_op", i)
    o = _operand(s, i, op.get("id"), "id")
    tol = op.get("tolerance_pt", vectorgeom.SIMPLIFY_TOLERANCE_PT)
    if not agentobjects._is_num(tol) or not 0 < tol <= 100:  # noqa: SLF001
        raise EditError("bad_value", i, "tolerance_pt")
    kernel = _kernel(i)
    made = vectorgeom.simplify_path(kernel, o, float(tol))
    if made is None:
        s.echo.append(f"{_label(o)}：没有可省的锚点（容差 {float(tol):g} pt），未改动")
        return
    count = lambda ob: sum(len(sp["nodes"]) for sp in ob["subpaths"])  # noqa: E731
    s.out[s.index[o["id"]]] = made
    s.touched.add(o["id"])
    s.changes.append({"id": o["id"], "field": "nodes", "before": count(o), "after": count(made)})
    s.echo.append(f"简化 {_label(o)}：锚点 {count(o)} → {count(made)}（容差 {float(tol):g} pt）")


# ------------------------------------------------------------------ 路径锚点（第 4 期）：纯函数在 `engine/pathedit.py`（照 `lib/pathEdit.ts`），这里只做校验、记账与复述
#
# 锚点地址 `{"sp": 第几条子路径, "i": 第几个}`（都从 0 数，下标与场景 `vector_objects[].paths` 给的同一套——`vectorgeom.path_to_mm`
# 的下标）；含义是**这一条操作执行时**的状态：前面的加 / 删 / 剪 / 连会让后面的下标变，每条复述末尾都写明「现为」各子路径的锚点数。
# 页面坐标（`by_mm` 位移、`to_mm` 点）是画出来的位置（已旋转）；对旋转过的路径按 `unrotate_*` 换到编辑空间再算。

_ANCHOR_WORDS = 12  # 复述里最多列几个锚点地址（其余写总数；复述进摘要，必须确定且有上限）
_CONVERT_TO = ("smooth", "corner")


def _addrs(refs: list[tuple[int, int]]) -> str:
    shown = "、".join(f"sp{sp}:i{k}" for sp, k in refs[:_ANCHOR_WORDS])
    return shown + (f" 等共 {len(refs)} 个" if len(refs) > _ANCHOR_WORDS else "")


def _anchor_count(subs: list[dict]) -> int:
    return sum(len(sp["nodes"]) for sp in subs)


def _shape_txt(subs: list[dict]) -> str:
    """各子路径的闭合与锚点数（下标 = 之后的锚点地址）"""
    kept = [sp for sp in subs if len(sp["nodes"]) >= 2]
    return "；".join(
        f"sp{k} {'闭合' if sp['closed'] else '开放'} {len(sp['nodes'])} 个"
        for k, sp in enumerate(kept)
    )


def _anchor_ref(i: int, v: object, field: str, subs: list[dict]) -> tuple[int, int]:
    if (
        not isinstance(v, dict)
        or set(v) != {"sp", "i"}
        or any(type(v[k]) is not int for k in ("sp", "i"))
    ):
        raise EditError("bad_value", i, field)
    sp, k = v["sp"], v["i"]
    if not (0 <= sp < len(subs) and 0 <= k < len(subs[sp]["nodes"])):
        raise EditError("bad_value", i, f"{field}:unknown")
    return (sp, k)


def _anchor_list(
    i: int, v: object, field: str, subs: list[dict], *, at_least: int = 1
) -> list[tuple[int, int]]:
    if not isinstance(v, list) or len(v) < at_least:
        raise EditError("bad_value", i, field)
    refs = [_anchor_ref(i, a, field, subs) for a in v]
    if len(set(refs)) != len(refs):
        raise EditError("bad_value", i, f"{field}:duplicate")
    return refs


def _page_xy(s: _State, i: int, v: object, field: str) -> tuple[float, float]:
    if not (isinstance(v, list) and len(v) == 2 and all(agentobjects._is_num(c) for c in v)):  # noqa: SLF001
        raise EditError("bad_value", i, field)
    if any(abs(c) > s.budgets["max_coord_mm"] for c in v):
        raise EditError("out_of_range", i, field)
    return (float(v[0]), float(v[1]))


def _path_target(s: _State, i: int, op: dict, allowed: set[str]) -> tuple[dict, list[dict]]:
    if set(op) - ({"op", "id"} | allowed):
        raise EditError("bad_op", i)
    o = _operand(s, i, op.get("id"), "id")
    return o, vectorgeom.path_to_mm(o)


def _check_path_result(s: _State, i: int, new: dict) -> None:
    """改后的对象仍要过字段表的值判据（手柄拖得太远 / 框退化时比例坐标会超限）与总量预算"""
    t = agentobjects.table()
    for k in ("x", "y", "w", "h"):
        if agentobjects._check_value(t["common"][k], new[k], s.budgets) is not None:  # noqa: SLF001
            raise EditError("out_of_range", i, k)
    if agentobjects._check_subpaths(new["subpaths"], s.budgets) is not None:  # noqa: SLF001
        raise EditError("out_of_range", i, "subpaths")


def _write_path(s: _State, i: int, o: dict, new: dict) -> None:
    """把改后的路径换进原对象（同 id、同位置）；记 x / y / w / h / 渐变的前后值，锚点用 `nodes` 记前后计数（不落进 PAINT_ONLY）"""
    _check_path_result(s, i, new)
    nb = sum(len(sp["nodes"]) for sp in o["subpaths"])
    for k in ("x", "y", "w", "h", "fillGradient", "strokeGradient"):
        if new.get(k) != o.get(k):
            s.set_field(o, k, new.get(k))
    if new["subpaths"] != o["subpaths"]:
        o["subpaths"] = new["subpaths"]
        s.touched.add(o["id"])
        s.changes.append(
            {"id": o["id"], "field": "nodes", "before": nb, "after": _anchor_count(new["subpaths"])}
        )
    if agentobjects._node_count(s.live()) > s.budgets["max_nodes"]:  # noqa: SLF001
        raise EditError("out_of_range", i, "nodes")


def _delete_path(s: _State, o: dict) -> None:
    s.deleted.append(o["id"])
    s.changes.append({"id": o["id"], "deleted": True})


def _finish_anchor_edit(
    s: _State, i: int, o: dict, before: list[dict], after: list[dict], what: str, extra: str = ""
) -> None:
    """一次锚点编辑收尾：没变 = 照实说；锚点删光 = 对象一起删；否则换进原对象。复述末尾写明现状（之后的锚点地址以它为准）。"""
    nb = _anchor_count(before)
    if after == before:
        s.echo.append(f"{what}：没有变化（未改动）{extra}")
        return
    new = vectorgeom.path_from_mm(o, after)
    if new is None:
        _delete_path(s, o)
        s.echo.append(f"{what}：锚点 {nb} → 0，路径画不出来了，一并删除")
        return
    _write_path(s, i, o, new)
    s.echo.append(
        f"{what}：锚点 {nb} → {_anchor_count(new['subpaths'])}（现为 {_shape_txt(after)}）{extra}"
    )


def _op_move_anchors(s: _State, i: int, op: dict) -> None:
    """平移锚点（连同两侧手柄）：`anchors` 点名、`by_mm` 是页面上的位移（对旋转过的路径换到编辑空间，照 `unrotateDelta`）"""
    o, subs = _path_target(s, i, op, {"anchors", "by_mm"})
    refs = _anchor_list(i, op.get("anchors"), "anchors", subs)
    d = _page_xy(s, i, op.get("by_mm"), "by_mm")
    if d == (0.0, 0.0):
        raise EditError("bad_value", i, "by_mm")
    after = pedit.move_anchors(subs, refs, pedit.unrotate_delta(o, d))
    _finish_anchor_edit(
        s,
        i,
        o,
        subs,
        after,
        f"移动锚点 {_label(o)} 的 {_addrs(refs)} 平移 ({d[0]:+.2f}, {d[1]:+.2f}) mm",
    )


def _op_move_handle(s: _State, i: int, op: dict) -> None:
    """拖一个手柄到页面上的点 `to_mm`：平滑点另一侧手柄保持共线；`break_smooth: true` 只动这一侧、锚点变尖角"""
    o, subs = _path_target(s, i, op, {"anchor", "which", "to_mm", "break_smooth"})
    ref = _anchor_ref(i, op.get("anchor"), "anchor", subs)
    which = op.get("which")
    if which not in ("in", "out"):
        raise EditError("bad_value", i, "which")
    pos = _page_xy(s, i, op.get("to_mm"), "to_mm")
    brk = op.get("break_smooth", False)
    if not isinstance(brk, bool):
        raise EditError("bad_value", i, "break_smooth")
    after = pedit.move_handle(subs, ref, which, pedit.unrotate_point(o, pos), brk)
    _finish_anchor_edit(
        s,
        i,
        o,
        subs,
        after,
        f"拖手柄 {_label(o)} 的 sp{ref[0]}:i{ref[1]} 的{'入' if which == 'in' else '出'}手柄"
        f"到 ({pos[0]:.2f}, {pos[1]:.2f}) mm{'，断开平滑' if brk else ''}",
    )


def _op_add_anchors(s: _State, i: int, op: dict) -> None:
    """加锚点（曲线一点不变）：`anchors` = 在每个锚点后面那一段的中点加一个；都不给 = 每一段的中点；
    或 `at: {sp, seg, t}` = 在第 sp 条子路径第 seg 段（锚点 seg → 下一个；闭合的最后一段回到 0）的参数 t（0–1 之间）处加一个"""
    o, subs = _path_target(s, i, op, {"anchors", "at"})
    if "anchors" in op and "at" in op:
        raise EditError("bad_op", i, "anchors")
    if "at" in op:
        at = op["at"]
        if (
            not isinstance(at, dict)
            or set(at) != {"sp", "seg", "t"}
            or type(at["sp"]) is not int
            or type(at["seg"]) is not int
            or not agentobjects._is_num(at["t"])  # noqa: SLF001
            or not 0 < at["t"] < 1
        ):
            raise EditError("bad_value", i, "at")
        if not (0 <= at["sp"] < len(subs)) or pedit.seg_ends(subs[at["sp"]], at["seg"]) is None:
            raise EditError("bad_value", i, "at:unknown")
        after = pedit.insert_anchor(subs, at["sp"], at["seg"], float(at["t"]))
        added = [(at["sp"], at["seg"] + 1)]
        skipped: list = []
        how = f"在 sp{at['sp']} 第 {at['seg']} 段 t={float(at['t']):.3g} 处"
    else:
        refs = _anchor_list(i, op["anchors"], "anchors", subs) if "anchors" in op else []
        after, added, skipped = pedit.add_anchors(subs, refs)
        how = f"在 {_addrs(refs)} 后面那一段的中点" if refs else "在每一段的中点"
    extra = ""
    if added:
        extra += f"；新锚点 {_addrs(added)}"
    if skipped:
        extra += f"；{_addrs(skipped)} 后面没有线段（开放路径的末端），没加"
    _finish_anchor_edit(s, i, o, subs, after, f"加锚点 {_label(o)} {how}", extra)


def _op_delete_anchors(s: _State, i: int, op: dict) -> None:
    """删锚点：闭合子路径剩不足 3 个变开放；子路径剩不足 2 个整条去掉（后面的子路径编号前移）；锚点删光 = 路径一起删"""
    o, subs = _path_target(s, i, op, {"anchors"})
    refs = _anchor_list(i, op.get("anchors"), "anchors", subs)
    after = pedit.delete_anchors(subs, refs)
    gone = [k for k, sp in enumerate(after) if len(sp["nodes"]) < 2]
    extra = (
        f"；子路径 {'、'.join(f'sp{k}' for k in gone)} 不足 2 个锚点，已去掉，后面的编号前移"
        if gone and len(gone) < len(after)
        else ""
    )
    _finish_anchor_edit(s, i, o, subs, after, f"删锚点 {_label(o)} 的 {_addrs(refs)}", extra)


def _op_convert_anchors(s: _State, i: int, op: dict) -> None:
    """转换锚点：`to: "smooth" | "corner"` 显式（缺省 = 桌面的「切换」：选中的全是平滑点 → 尖角，否则 → 平滑）。
    平滑 = 手柄沿「前一个 → 后一个锚点」的方向、长度取到相邻锚点距离的 1/3；尖角 = 手柄收回锚点"""
    o, subs = _path_target(s, i, op, {"anchors", "to"})
    refs = _anchor_list(i, op.get("anchors"), "anchors", subs)
    to = op.get("to")
    if to is not None and to not in _CONVERT_TO:
        raise EditError("bad_value", i, "to")
    after = pedit.convert_anchors(subs, refs, to)
    if to is None:
        to = "corner" if all(subs[sp]["nodes"][k]["smooth"] for sp, k in refs) else "smooth"
    _finish_anchor_edit(
        s,
        i,
        o,
        subs,
        after,
        f"转换锚点 {_label(o)} 的 {_addrs(refs)} → {'平滑' if to == 'smooth' else '尖角'}",
    )


def _op_average_anchors(s: _State, i: int, op: dict) -> None:
    """平均：选中的锚点（≥ 2 个）挪到它们的平均位置（两侧手柄跟着走）"""
    o, subs = _path_target(s, i, op, {"anchors"})
    refs = _anchor_list(i, op.get("anchors"), "anchors", subs, at_least=2)
    after = pedit.average_anchors(subs, refs)
    _finish_anchor_edit(s, i, o, subs, after, f"平均锚点 {_label(o)} 的 {_addrs(refs)}")


def _op_cut_path(s: _State, i: int, op: dict) -> None:
    """剪断（桌面的剪刀）：在选中的锚点处断开；相邻两个都选了 = 剪掉它们之间那一段。断出来的第一段留在原对象里（同 id），
    其余每段各成一个新路径对象（样式照搬、没有名字、紧挨着原对象往上放；id 由内容确定地派生）。开放路径的端点上断开等于没断。"""
    o, subs = _path_target(s, i, op, {"anchors"})
    refs = _anchor_list(i, op.get("anchors"), "anchors", subs)
    pieces = pedit.cut_at_anchors(subs, refs)
    if all(ps == [sp] for ps, sp in zip(pieces, subs)):
        s.echo.append(
            f"剪断 {_label(o)} 的 {_addrs(refs)}：没有可剪的（开放路径的端点上断开等于没断），未改动"
        )
        return
    keep = [ps[0] for ps in pieces if ps]
    extra = [p for ps in pieces for p in ps[1:]]
    nxt = vectorgeom.path_from_mm(o, keep)
    made = [m for m in (vectorgeom.path_from_mm(o, [sp]) for sp in extra) if m is not None]
    nb = _anchor_count(subs)
    what = f"剪断 {_label(o)} 的 {_addrs(refs)}"
    for n, m in enumerate(made):
        m["id"] = _mint(s, i, "cut", [o["id"]], n)
        m.pop("name", None)
        _check_path_result(s, i, m)
    # 落位：紧挨原对象往上、按断出的顺序（原对象被删光时，原来的位置给第一块）
    live = s.live()
    k = next(n for n, x in enumerate(live) if x.get("id") == o["id"])
    if nxt is None:
        _delete_path(s, o)
        live.pop(k)
        live[k:k] = made
    else:
        _write_path(s, i, o, nxt)
        live[k + 1 : k + 1] = made
    s.set_order(live)
    for m in made:
        s.touched.add(m["id"])
        s.changes.append({"id": m["id"], "added": True})
    _count_check(s, i)
    if agentobjects._node_count(s.live()) > s.budgets["max_nodes"]:  # noqa: SLF001
        raise EditError("out_of_range", i, "nodes")
    kept_txt = f"原对象现为 {_shape_txt(keep)}" if nxt is not None else "原对象没有可画的了，已删除"
    new_txt = "；".join(f"新路径 {m['id']}（{_anchor_count(m['subpaths'])} 个锚点）" for m in made)
    s.echo.append(
        f"{what}：锚点 {nb} → 原对象 {_anchor_count(keep)} + 新路径共 {sum(_anchor_count(m['subpaths']) for m in made)}；"
        f"{kept_txt}" + (f"；{new_txt}" if made else "")
    )


def _op_join_paths(s: _State, i: int, op: dict) -> None:
    """连接（桌面 ⌘J）两种写法：
    * `{id, anchors: [a, b]}`：同一个对象里两个**端点**（开放子路径的首 / 尾）——同一条子路径的两端 = 闭合；两条子路径的端点 = 连成一条；
    * `{ids: [甲, 乙]}`：两个路径对象，取离得最近的那一对开放端点相连，合成一个对象——留 `ids` 里**最后一个**的 id 与样式，另一个删掉。
    两端重合（< 1e-6 mm）就合成一个锚点，否则补一段直线。"""
    if "ids" in op:
        _join_objects(s, i, op)
        return
    o, subs = _path_target(s, i, op, {"anchors"})
    anchors = op.get("anchors")
    if not isinstance(anchors, list) or len(anchors) != 2:
        raise EditError("bad_value", i, "anchors")
    a, b = _anchor_list(i, anchors, "anchors", subs)
    for r in (a, b):
        if pedit.end_of(subs, r) is None:
            raise EditError("bad_value", i, "anchors:not_end")
    after = pedit.join_within(subs, a, b)
    what = "闭合" if a[0] == b[0] else "连接"
    _finish_anchor_edit(
        s, i, o, subs, after, f"{what} {_label(o)} 的 sp{a[0]}:i{a[1]} 与 sp{b[0]}:i{b[1]}"
    )


def _join_objects(s: _State, i: int, op: dict) -> None:
    if set(op) - {"op", "ids"}:
        raise EditError("bad_op", i)
    ids = op.get("ids")
    if (
        not isinstance(ids, list)
        or len(ids) != 2
        or not all(isinstance(v, str) for v in ids)
        or ids[0] == ids[1]
    ):
        raise EditError("bad_op", i, "ids")
    other, keep = (_operand(s, i, v, "ids") for v in ids)
    ks, os_ = vectorgeom.path_to_mm(keep), vectorgeom.path_to_mm(other)
    subs = pedit.join_objects(keep, ks, other, os_)
    if subs is None:
        raise EditError("bad_op", i, "no_open_ends")
    new = vectorgeom.path_from_mm(keep, subs)
    if new is None:
        raise EditError("bad_op", i, "empty_result")
    lab_k, lab_o = _label(keep), _label(other)
    nb = _anchor_count(ks) + _anchor_count(os_)
    # 先删被并掉的那个再换上合成的：总量预算按改后的整张画布量，别把它的锚点算两遍（Codex #2272）
    _delete_path(s, other)
    _write_path(s, i, keep, new)
    s.echo.append(
        f"连接 {lab_o} 与 {lab_k}：取最近的两个端点相连，合成一个路径，留 {keep['id']}（样式随它），删去 {other['id']}；"
        f"锚点 {nb} → {_anchor_count(new['subpaths'])}（现为 {_shape_txt(subs)}）"
    )


def _op_reverse_path(s: _State, i: int, op: dict) -> None:
    """反转方向：锚点倒过来排、进出手柄互换，曲线逐点不变；端型字段不跟着换（起点 / 终点换了头，箭头就指向另一边）"""
    o, _subs = _path_target(s, i, op, set())
    new = pedit.reverse_path(o)
    n = _anchor_count(vectorgeom.path_to_mm(o))
    o["subpaths"] = new["subpaths"]
    s.touched.add(o["id"])
    s.changes.append({"id": o["id"], "field": "nodes", "before": n, "after": n})
    s.echo.append(f"反转方向 {_label(o)}：起点与终点互换（锚点数 {n} 不变，端型字段没换）")


def _op_make_compound(s: _State, i: int, op: dict) -> None:
    """建立复合路径（桌面 ⌘8）：所有子路径并进**最靠后**那个对象（沿用它的样式、id 与名字），填充规则设成奇偶——重叠的地方挖空"""
    if set(op) - {"op", "ids"}:
        raise EditError("bad_op", i)
    ids = op.get("ids")
    if (
        not isinstance(ids, list)
        or len(ids) < 2
        or not all(isinstance(v, str) for v in ids)
        or len(set(ids)) != len(ids)
    ):
        raise EditError("bad_op", i, "ids")
    for v in ids:
        _operand(s, i, v, "ids", "closed")
    live = s.live()
    # 数组顺序（从后往前）；封闭形状照前端 `operands` 先转为路径
    src = [_as_path(i, o) for o in live if o.get("id") in set(ids)]
    seed = sorted(ids)
    subs = [sp for o in src for sp in vectorgeom.world_subpaths(o)]
    plan = vectorgeom.plan_replace(
        live, src, [{"key": 0, "subs": subs}], lambda n: _mint(s, i, "cmp", seed, n)
    )
    if plan is None:
        raise EditError("bad_op", i, "empty_result")
    plan["add"] = [{**p, "fillRule": "evenodd"} for p in plan["add"]]
    _land_plan(s, i, live, src, plan)
    s.echo.append(
        f"建立复合路径：{len(src)} 个路径（{'、'.join(o['id'] for o in src)}）→ {plan['add'][0]['id']}"
        f"（{len(subs)} 条子路径，样式随最靠后的那个，奇偶填充）"
    )


def _op_release_compound(s: _State, i: int, op: dict) -> None:
    """释放复合路径（桌面 ⌥⇧⌘8）：一个多子路径的路径拆成每条子路径一个对象，第一条留原 id；填充规则回到缺省"""
    o, subs = _path_target(s, i, op, set())
    if len(o.get("subpaths") or []) < 2:
        raise EditError("bad_op", i, "not_compound")
    live = s.live()
    plan = vectorgeom.plan_replace(
        live,
        [o],
        [{"key": 0, "subs": [sp]} for sp in vectorgeom.world_subpaths(o)],
        lambda n: _mint(s, i, "rel", [o["id"]], n),
    )
    if plan is None:
        raise EditError("bad_op", i, "empty_result")
    _land_plan(s, i, live, [o], plan)
    s.echo.append(
        f"释放复合路径 {_label(o)}：{len(subs)} 条子路径 → {len(plan['add'])} 个路径（{'、'.join(p['id'] for p in plan['add'])}）"
    )


# ------------------------------------------------------------------ 新增标注（ADR 0208 第 ③ 期）

#: 一个 `add` 最多多少个条目（体积；0208 的一批描述同量级）
MAX_ADD_ITEMS = 12
#: 含示意图框的 `add`（有 frame 条目，或任一条目带 `frame` 字段）：一幅机理图（框 + 零件 + 箭头 + 文字标签）
#: 用原生形状一个受体就要 3 条，复杂图过百；同一批里的条目互相锚定最稳，所以这种批放宽到 80（ADR 0223 第 2 期先决 ①，评测数据定）。
#: 跨批引用靠 `item` 锚点指向画布上已落地的对象（按显示名 / 组名），不必挤在一批里
MAX_MECH_ADD_ITEMS = 80
_TYPE_PREFIX = {"text": "t", "arrow": "a", "shape": "s", "path": "p"}


def _norm_text(v: object) -> str:
    return "".join(str(v).split()).lower()


def _stat_gate(s: _State, i: int, it: dict) -> None:
    """统计标注（星号 / n.s. / p 值 / n）的来源核对（ADR 0208 §四 / 第 ③ 期）。

    没给 `context`（插件路径）：照 0208 的旧口径，`solve` 只核「写没写来源」，并把它们列进 `statistical` 交宿主给用户确认。
    给了 `context`（桌面改图助手，模型出的补丁）：`provenance: "data"` 不收（这里没有数据上下文）；`provenance: "user"` 要在用户**原话**里
    核到这段文字，或被请求里的 `confirmed` 点名（用户在卡上点了「按我说的加」）；其余一律 `needs_confirmation`。"""
    if it.get("kind") != "text" or not vectorscene.is_stat_text(it.get("text", "")):
        return
    ctx = s.context
    if ctx is None:
        return
    name = str(it.get("name"))
    if name in (ctx.get("confirmed") or ()):
        it.setdefault("provenance", "user")
        return
    prov = it.get("provenance")
    if prov == "data":
        raise EditError("provenance_data", i, name)
    said = ctx.get("instruction")
    if prov == "user" and isinstance(said, str) and _norm_text(it.get("text")) in _norm_text(said):
        return
    raise EditError("needs_confirmation", i, name)


def _canvas_deps(
    items: list[dict], live: list[dict], resolutions: dict[str, list[tuple[str, str]]]
) -> dict[str, set[str]]:
    """每个条目的位置所依据的**画布对象 id**，按 `vectorscene.solve` 解析 `item` 锚点时**实际解析到的目标**算（`resolutions`：
    条目名 → `[(目标名, "batch" | "canvas")]`，按声明顺序、同批优先），不凭名字集合推断：
    指向画布对象的显示名 / 组名 → 该对象 id（组 = 所有成员 id）；指向本批条目 → 沿着那个条目的依赖传递（A 锚 B、B 锚画布对象 C，A 也依赖 C）。
    进方案的 `depends_on`：出方案后这些对象被挪 / 被删 = 新对象会落到旧位置，前端按基线核对把方案作废（同子图的做法）。"""
    ids = vectorgeom.canvas_name_ids(live)
    direct: dict[str, set[str]] = {}
    via: dict[str, set[str]] = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        name = str(it.get("name"))
        for nm, src in resolutions.get(name, []):
            if src == "batch":
                via.setdefault(name, set()).add(nm)
            elif nm in ids:
                ref = ids[nm]
                if "id" in ref:
                    direct.setdefault(name, set()).add(ref["id"])
                else:
                    gid = ref["group"]
                    for o in live:
                        if isinstance(o, dict) and gid in {
                            g for g in [o.get("groupId"), *(o.get("groupPath") or [])] if g
                        }:
                            direct.setdefault(name, set()).add(o["id"])
    out: dict[str, set[str]] = {}
    for it in items:
        name = str(it.get("name")) if isinstance(it, dict) else ""
        seen, stack, acc = set(), [name], set()
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            acc |= direct.get(cur, set())
            stack.extend(via.get(cur, set()))
        if acc:
            out[name] = acc
    return out


_SIDE_DX = {"e": 1.0, "w": -1.0, "n": 0.0, "s": 0.0}
_SIDE_DY = {"e": 0.0, "w": 0.0, "n": -1.0, "s": 1.0}
_ARROW_KINDS = ("arrow", "connector", "bracket")


def _refs_of(it: dict) -> frozenset:
    """这个条目的位置锚在哪些**本批条目**上（箭头 / 连线 / 括号的两端）：标签的 `skip`——挨着自己的箭头不算障碍。"""
    names = set()
    specs = [it.get(k) for k in ("from", "to", "at")] + list(it.get("between") or [])
    for pos in specs:
        a = (pos or {}).get("anchor") if isinstance(pos, dict) else None
        if isinstance(a, dict) and isinstance(a.get("item"), dict):
            names.add(a["item"].get("name"))
    return frozenset(n for n in names if isinstance(n, str))


def _label_obstacles(
    s: _State, prep, solved: dict, items: list[dict], moving: set[str]
) -> list[labelavoid.Obstacle]:
    """让位用的障碍物：画布已有对象（示意图框的外框线不算，它是容器）、本批机理图对象、本批其它对象；箭头取线段，其余取旋转后的外接框。
    `moving` = 正在让位的标签（它们自己的临时位置不算）。"""
    frame_words = tuple(mechgroup.role_word("frame", loc) for loc in ("zh", "en"))
    frame_ids = {
        o.get("id") for o in prep.objects if str(o.get("name") or "").startswith(frame_words)
    }
    by_item = {str(it.get("name")): it for it in items}
    back = {oid: name for name, oid in prep.anchor_ids.items()}
    obs: list[labelavoid.Obstacle] = []

    def add(name: str, o: dict, refs: frozenset = frozenset()) -> None:
        if o.get("type") == "arrow" and all(k in o for k in ("x", "y", "w", "h")):
            x, y, w, h = (float(o[k]) for k in ("x", "y", "w", "h"))
            a, b = o.get("start") or {"rx": 0, "ry": 0}, o.get("end") or {"rx": 1, "ry": 1}
            c, deg = (
                (x + w / 2, y + h / 2),
                vectorgeom.rotation_of(o),
            )  # 渲染几何：端点绕对象中心旋转后才是看得见的线
            p0 = vectorgeom.rotate_about((x + a["rx"] * w, y + a["ry"] * h), c, deg)
            p1 = vectorgeom.rotate_about((x + b["rx"] * w, y + b["ry"] * h), c, deg)
            obs.append(labelavoid.Obstacle(name, seg=(p0, p1), refs=refs))
        elif o.get("type") == "path" and (
            lines := [scenecurves.flatten(sp) for sp in vectorgeom.world_subpaths(o)]
        ):
            # 自由曲线 / 折线：按真实走向挡，不拿外接框（一条拱形的膜不该把它下面的空地全占了）
            ring = lines[0] if len(lines) == 1 and o.get("fill") else None
            for k, line in enumerate(lines):
                obs.append(
                    labelavoid.Obstacle(
                        name,
                        line=line,
                        filled=bool(o.get("fill")) and (ring is not None or k == 0),
                        refs=refs,
                        shape="path" if ring is not None else None,
                        stroke_pt=float(o.get("strokePt") or 0.0),
                    )
                )
        elif all(k in o for k in ("x", "y", "w", "h")):
            obs.append(
                labelavoid.Obstacle(
                    name,
                    box=vectorgeom.rotated_box(o),
                    refs=refs,
                    shape=(
                        o.get("shape")
                        if o.get("type") == "shape" and not o.get("rotationDeg")
                        else None
                    ),
                    stroke_pt=float(o.get("strokePt") or 0.0),
                )
            )

    for o in s.live():
        if o.get("type") == "panel" or o.get("hidden"):
            continue
        nm = str(o.get("name") or o.get("id"))
        if o.get("type") == "shape" and nm.startswith(frame_words):
            continue
        add(nm, o)
    for o in prep.objects:
        if o.get("id") in frame_ids:
            continue
        add(back.get(o.get("id")) or str(o.get("name") or o.get("id")), o)
    for o in solved["objects"]:
        nm = str(o.get("id"))
        if nm in moving:
            continue
        add(nm, o, _refs_of(by_item.get(nm, {})))
    return obs


def _avoid_labels(s: _State, i: int, items: list[dict], prep, solved: dict) -> tuple[list, dict]:
    """给参与让位的标签定位置：先放（`labelavoid.place`），改写条目，重新解，再核一遍——最终没有任何参与的标签压在别的东西上，否则 `label_no_room`。"""
    items = copy.deepcopy(items)
    for it in items:
        if it.get("kind") == "text" and "place" in it:
            if not labelavoid.valid_place(it["place"]) or not labelavoid.anchored_on_item(it):
                raise EditError("bad_item", i, str(it.get("name")))
    repeat_box = {n: r["box"] for n, r in (solved.get("repeats") or {}).items()}
    batch_names = {
        *mechanism.anchor_boxes(prep),
        *(str(o.get("id")) for o in solved["objects"]),
        *repeat_box,
    }
    table = vectorgeom.canvas_name_table(s.live())  # 画布上已落地对象的可引用名 → 外接框（#2434）
    resolved = solved.get("resolutions") or {}

    def canvas_target(it: dict) -> bool:
        """这个标签的 `item` 锚点**实际解析到的**是画布对象（求解时记录的，不按名字集合猜；同批后声明的同名条目不会误收）。"""
        tname = it["at"]["anchor"]["item"].get("name")
        return (
            (tname, "canvas") in resolved.get(str(it["name"]), [])
            and tname in table
            and table[tname] != vectorscene.AMBIGUOUS
        )

    movers = [
        it
        for it in items
        if labelavoid.participates(it)
        and (it["at"]["anchor"]["item"].get("name") in batch_names or canvas_target(it))
    ]
    moving = {str(it["name"]) for it in movers}
    obj_box = {str(o.get("id")): vectorgeom.rotated_box(o) for o in solved["objects"]}
    boxes = {**mechanism.anchor_boxes(prep), **obj_box, **repeat_box}
    frame_obj = next(
        (
            o
            for o in prep.objects
            if str(o.get("name") or "").startswith(
                tuple(mechgroup.role_word("frame", loc) for loc in ("zh", "en"))
            )
        ),
        None,
    )
    frame_bounds = vectorgeom.rotated_box(frame_obj) if frame_obj else None
    page = s.page or {}
    page_box = (0.0, 0.0, float(page["w"]), float(page["h"])) if page.get("w") else None
    obstacles = _label_obstacles(s, prep, solved, items, moving)
    labels = []
    placed = []
    final_box: dict[
        str, tuple
    ] = {}  # 已放好的标签的最终框：锚在它上面的标签按这个算目标（条目本来就是先声明后引用，顺序即拓扑序）
    for it in movers:
        spec = it["at"]["anchor"]["item"]
        if canvas_target(it):  # 目标是画布上已有的对象：按名字表里的框（画布没有「最终框」的变化）
            target = table[spec.get("name")]
        else:
            target = final_box.get(spec.get("name")) or boxes[spec.get("name")]
        me = obj_box[str(it["name"])]
        px, py = vectorscene._box_point(target, spec.get("point", "center"), str(it["name"]))  # noqa: SLF001
        refs = {
            str(o.get("name"))
            for o in items
            if o.get("kind") in _ARROW_KINDS and str(it["name"]) in _refs_of(o)
        }
        lab = labelavoid.Label(
            name=str(it["name"]),
            size=(me[2], me[3]),
            target=target,
            target_name=str(spec.get("name")),
            point=(px, py),
            point_name=str(spec.get("point", "center")),
            order=labelavoid.order_for(it.get("place"), str(spec.get("point", "center"))),
            bounds=(
                frame_bounds
                if str(it["name"]) in prep.free_groups
                else vectorgeom.rotated_box(prep.canvas_members[str(it["name"])])
                if str(it["name"]) in prep.canvas_members
                else page_box
            ),
            skip={str(it["name"]), *refs},
            # 容器目标缺省先试内侧；但标签被箭头 / 连线引用着（作者已经用引线把它连到目标上）、或 `place` 明写了列表时，按作者的意思放外面
            inside_first=not isinstance(it.get("place"), list) and not refs,
            gaps=(5.0, 8.0, 12.0) if refs else None,  # 被箭头引用的标签：和目标之间留出画箭头的地方
        )
        labels.append(lab)
        added: list[labelavoid.Obstacle] = []
        try:
            got = labelavoid.place([lab], obstacles, added)[0]
        except labelavoid.NoRoom as exc:
            raise EditError("label_no_room", i, f"{exc.label}>{exc.blocker}") from None
        obstacles.extend(added)  # 放好的标签（和它的引线）立刻成为后面标签的障碍物
        final_box[lab.name] = got["box"]
        placed.append(got)
    by_name = {p["name"]: p for p in placed}
    out: list[dict] = []
    for it in items:
        p = by_name.get(str(it.get("name")))
        if p is None:
            if it.get("kind") == "text":
                it.pop(
                    "place", None
                )  # `fixed`（或没有锚在本批对象上的）：位置原样，`place` 只是给让位看的
            out.append(it)
            continue
        it["at"] = {"anchor": it["at"]["anchor"], "offset_mm": p["offset_mm"]}
        it["attach"] = p["attach"]
        it.pop("place", None)
        out.append(it)
        if p["leader"]:
            spec = it["at"]["anchor"]["item"]
            lead = {
                "kind": "arrow",
                "name": f"{it['name']}_leader",
                "from": {"anchor": {"item": {"name": spec["name"], "point": p["side"]}}},
                # 引线的两端各留 0.5 mm：端点贴着文字框边会被「箭头压文字」的核对判成压住
                "to": {
                    "anchor": {"item": {"name": it["name"], "point": p["attach"]}},
                    "offset_mm": [-0.5 * _SIDE_DX[p["side"]], -0.5 * _SIDE_DY[p["side"]]],
                },
                "head": "none",
            }
            if str(it["name"]) in prep.free_groups:  # 引线和它的标签进同一个框 / 块
                prep.free_groups[lead["name"]] = list(prep.free_groups[str(it["name"])])
            out.append(lead)
    # 引线名不许与已有条目重名（重名就整批 bad_item，说清楚）
    names = [str(x.get("name")) for x in out]
    if len(names) != len(set(names)):
        raise EditError("duplicate_name", i, "leader")
    solved2 = vectorscene.solve(
        out,
        s.panels,
        page=s.page,
        known_items=mechanism.anchor_boxes(prep),
        canvas_items=vectorgeom.canvas_name_table(
            s.live()
        ),  # 跨批锚点（#2434）：重解也要认画布上的命名对象
        canvas_objects=s.live(),
    )
    if not solved2["ok"]:
        err = solved2["errors"][0]
        code = err.get("code")
        raise EditError(
            code if code in ERROR_CODES else "bad_item",
            i,
            err.get("item") or err.get("detail"),
            _solve_detail(err),
        )
    # 终验：重新解出来的几何下，参与的标签有没有压到东西（引用它的箭头随它移动，所以要用新几何核，不是第一次的）
    obstacles2 = _label_obstacles(
        s, prep, solved2, out, set()
    )  # 其它标签（含别的参与标签）的最终框也算障碍
    boxes2 = {str(o.get("id")): vectorgeom.rotated_box(o) for o in solved2["objects"]}
    for lab in labels:
        bad = labelavoid.blocker_of(
            boxes2[lab.name], obstacles2, lab.skip, lab.bounds, own=lab.name, lab=lab
        )
        if bad is not None:
            raise EditError("label_no_room", i, f"{lab.name}>{bad}")
    return out, solved2


def _anchor_links(objs: list[dict]) -> list[tuple[str, str]]:
    """`[(对象 id, 它的 item 锚点指向的对象 id)]`：取对象上持久锚点里记的目标 id——画布目标的 `id`（`stamp_canvas_refs` 补记，#2434）
    或同批目标的 `local_id`（铸 id 后补记）；两种都认，来源分开记。"""
    out = []
    for o in objs:
        if not (isinstance(o, dict) and o.get("id")):
            continue
        for e in (o.get("anchor") or {}).get("anchors") or []:
            spec = e.get("item")
            if not isinstance(spec, dict):
                continue
            tid = spec.get("id") if isinstance(spec.get("id"), str) else spec.get("local_id")
            if isinstance(tid, str):
                out.append((o["id"], tid))
    return out


def _op_add(s: _State, i: int, op: dict) -> None:
    """`add`：场景描述（0208 `_LAYOUT_ITEMS` 闭集）→ `vectorscene.solve` → 对象校验 → 追加在最上层。

    **不造第二套求解**：求解 / 对象校验 / 复述（`layoutannotate.describe`）/ 持久锚点都是 0208 那一份，这里只做三件事：
    ① 本期没量过的子图（`draw_manifest` 缺）上，数据 / 元素锚点一律 `needs_measurement`（其余照常，锚在子图外框上）；
    ② 统计标注来源核对（`_stat_gate`）；③ id 按（操作下标、条目名）确定地铸，方案与写入逐位一致。"""
    if set(op) - {"op", "items"}:
        raise EditError("bad_op", i)
    items = copy.deepcopy(op.get("items"))
    if not isinstance(items, list) or not items:
        raise EditError("bad_op", i, "items")
    has_mech = any(
        isinstance(it, dict) and (it.get("kind") == "frame" or it.get("frame")) for it in items
    )
    cap = MAX_MECH_ADD_ITEMS if has_mech else MAX_ADD_ITEMS
    if len(items) > cap:
        raise EditError("bad_op", i, f"items: at most {cap} per add")
    for it in items:
        if not isinstance(it, dict):
            raise EditError("bad_item", i, "items")
    # 全局样式变量：`role` / `style.<字段>: {ref}` 在这里解析成字面值（引用表**每个 add 操作重新开始**：条目名只在一个 add 里有意义，
    # 前面的 add 里同名条目的引用不能被后面写字面值的同名条目继承）
    # （`styleRefs` 记引用 + 写入时的值），后面的求解 / 校验只见字面值
    s.refmap = {}
    # 自动归框（ADR 0223 后续）：没写 `frame` 的免费条目，锚点全落在示意图框里就当作写了——先于样式变量展开，框级样式变量才套得到它们
    items, auto = mechanism.infer_membership(
        items, _canvas_frame_resolver(s.live()), _canvas_box_resolver(s.live())
    )
    # 示意图框级样式变量（ADR 0223 §5.3）：框条目可带 `tokens: {preset?, values?}`——只对这个框和框里的条目生效（叠在画布级之上），存在外框线对象上
    frame_items = [it for it in items if it.get("kind") == "frame"]
    frame_name = str(frame_items[0].get("name")) if frame_items else None
    frame_over: dict | None = None
    if frame_items and "tokens" in frame_items[0]:
        try:
            frame_over = styletokens.check_overrides(frame_items[0].pop("tokens")) or None
        except styletokens.TokenError as exc:
            raise EditError(
                exc.code if exc.code in ERROR_CODES else "bad_value", i, exc.field
            ) from None
    illustration = (s.context or {}).get("draw") is True
    if illustration and frame_over and frame_over.get("values"):
        frame_over["values"] = {
            path: drawtone.swatch(v) if styletokens.kind_of(path) == "color" else v
            for path, v in frame_over["values"].items()
        }
    frame_eff = styletokens.effective(s.tokens, frame_over) if frame_over else None
    for n, it in enumerate(items):
        in_frame = frame_name is not None and (
            it.get("kind") == "frame" or it.get("frame") == frame_name
        )
        canvas_frame = auto.canvas.get(
            str(it.get("name"))
        )  # 跨批归入画布上的框：按那个框的框级覆盖展开
        try:
            items[n], refs = styletokens.expand(
                it,
                frame_eff
                if (in_frame and frame_eff)
                else (
                    styletokens.effective(s.tokens, canvas_frame["styleTokens"])
                    if canvas_frame is not None and canvas_frame.get("styleTokens") is not None
                    else s.eff
                ),
                default_role="container" if it.get("kind") == "frame" else None,
            )
        except styletokens.TokenError as exc:
            raise EditError(
                exc.code if exc.code in ERROR_CODES else "bad_ref", i, exc.field
            ) from None
        if refs:
            key = str(items[n].get("name"))
            s.refmap[f"{key}__box" if items[n].get("kind") == "frame" else key] = refs
    # 示意图框（ADR 0220）：frame 条目在这里拆出来由 `mechanism` 处理，其余照旧
    try:
        prep = mechanism.prepare(
            items,
            locale=(s.context or {}).get("locale") or "zh",
            frame_overrides=frame_over,
            auto=auto,
        )
    except mechanism.MechanismError as exc:
        raise EditError("bad_item", i, exc.field) from None
    items = prep.free_items
    #: 每个条目依赖的子图（短号，P1…）：新对象的位置是按这些子图此刻的位置算出来的，方案里要回给前端核「出方案后子图没被挪过」
    dep_panels: dict[str, set[str]] = {}
    for it in items:
        name = str(it.get("name"))
        anchors = list(vectorscene._anchors_of(it))  # noqa: SLF001
        for t in it.get("fit") if isinstance(it.get("fit"), list) else []:
            if isinstance(t, dict) and "element" in t:
                anchors.append({"element": t["element"]})
            elif isinstance(t, dict) and isinstance(t.get("panel"), dict):
                anchors.append({"panel": t["panel"]})  # 贴着整张子图的框：同样依赖这张子图的位置
        for a in anchors:
            kind = next(iter(a), None) if isinstance(a, dict) else None
            spec = a.get(kind) if kind else None
            pid = (
                spec.get("panel")
                if kind in ("data", "element") and isinstance(spec, dict)
                else None
            )
            dep = (
                pid
                if pid
                else (spec.get("id") if kind == "panel" and isinstance(spec, dict) else None)
            )
            if isinstance(dep, str):
                dep_panels.setdefault(name, set()).add(dep)
            if kind in ("data", "element") and not (
                isinstance(pid, str) and (s.panels.get(pid) or {}).get("draw_manifest")
            ):
                raise EditError("needs_measurement", i, name)
        _stat_gate(s, i, it)
    if items:
        live = s.live()
        solved = vectorscene.solve(
            items,
            s.panels,
            page=s.page,
            known_items=mechanism.anchor_boxes(prep),
            canvas_items=vectorgeom.canvas_name_table(live),
            canvas_objects=live,
        )
        vectorgeom.stamp_canvas_refs(solved, items, live)
        if solved["ok"] and any(labelavoid.participates(it) for it in items):
            # 标签让位（ADR 0223 第 2 期先决 ②）：先用临时位置解出几何，按障碍物把参与的标签挪到不压叠的位置（改写条目的 offset / attach，必要时加引线），再解一遍
            items, solved = _avoid_labels(s, i, items, prep, solved)
            vectorgeom.stamp_canvas_refs(
                solved, items, live
            )  # 重解后的锚点记录要重新补画布目标的稳定 id
    else:  # 这一步只有示意图框
        solved = {"ok": True, "objects": [], "statistical": []}
    if not solved["ok"]:
        err = solved["errors"][0]
        code = err.get("code")
        raise EditError(
            code if code in ERROR_CODES else "bad_item",
            i,
            err.get("item") or err.get("detail"),
            _solve_detail(err),
        )
    free_locals = {o.get("id") for o in solved["objects"]}
    member_of = solved.get("member_of") or {}
    mechanism.spread_repeats(prep, member_of)
    # 机理图对象在前（框 = 背景），其余条目的对象（箭头、文字）在后：叠放顺序 背景 → 其余
    to_check = [
        *prep.objects,
        *mechanism.place_free_groups(
            prep, solved["objects"], (s.context or {}).get("locale") or "zh"
        ),
    ]
    canvas_deps = _canvas_deps(items, s.live(), solved.get("resolutions") or {})
    taken = {o.get("id") for o in s.out if isinstance(o, dict)} | s.minted
    for o in s.out:
        if isinstance(o, dict):
            taken |= {g for g in [o.get("groupId"), *(o.get("groupPath") or [])] if g}
    checked = agentobjects.validate_new_objects(to_check, taken_ids=taken)
    if not checked["ok"]:
        e = checked["errors"][0]
        raise _new_object_error(e, to_check, i)
    local_of = {real: local for local, real in checked["id_map"].items()}
    final = mechanism.finish(prep, checked)
    refs = {
        pid: (e.get("panel") or {}).get("id") for pid, e in s.panels.items() if isinstance(e, dict)
    }
    group_of = vectorscene.repeat_groups(solved, checked)
    sole = vectorscene.sole_repeats(solved)
    new_ids: dict[str, str] = {}
    minted: list[tuple[str, dict]] = []
    for obj in checked["objects"]:
        local = local_of.get(obj["id"], obj["id"])
        # 下标固定 0：取消勾选前面的步骤、剩下的 ops 重算时，新对象的 id 不变
        nid = _mint(s, 0, "add", [local], 0, _TYPE_PREFIX.get(obj.get("type"), "o"))
        new_ids[local] = nid
        anchor = la._persisted_anchor(local, solved, refs) if local in free_locals else None  # noqa: SLF001
        if anchor:
            # 同批 `item` 锚点：补记目标落成的对象 id 到 **`local_id`**（核对的「锚在谁身上」要靠它——核对看到的是铸好的 id，不是条目名）。
            # 目标条目先声明，id 已经铸好。持久锚点里的 `id` 只给**画布目标**（#2434 的口径：`stamp_canvas_refs` 补记画布对象 / 组的稳定 id），
            # 同批目标不写 `id`，两种来源不混在一个字段里。
            for entry in anchor["anchors"]:
                spec = entry.get("item")
                if isinstance(spec, dict) and "id" not in spec and "group" not in spec:
                    target = sole.get(spec.get("name"), spec.get("name"))
                    tid = new_ids.get(prep.anchor_ids.get(target, target))
                    if spec.get("name") in group_of:  # 锚在批量重复的整批上：目标是那个组
                        spec["group"] = group_of[spec["name"]]
                    elif tid:
                        spec["local_id"] = tid
        made = {**final.get(local, obj), "id": nid, **({"anchor": anchor} if anchor else {})}
        if local in prep.canvas_members:  # 跨批归入画布上已有的示意图框：沿用那个框的组链与组名
            made.update(mechanism.canvas_group_fields(prep.canvas_members[local], made))
        refs_here = {
            **(made.get("styleRefs") or {}),
            **s.refmap.get(member_of.get(local, local), {}),
        }
        if illustration:
            # 字面色、缺省角色和旧画布样式都已经解析为本次新增对象。保留引用，使用户以后
            # 还能通过角色统一换色；记下实际写入值，避免下次换色时误判为手改过。
            toned = drawtone.ink(made)
            for field, record in refs_here.items():
                if made.get(field) != toned.get(field) and made.get(field) == record.get("v"):
                    refs_here[field] = {**record, "v": toned[field]}
            made = toned
        if refs_here:
            made["styleRefs"] = refs_here  # 校验之后才挂：字段表里没有它，Agent 不能直接写
        minted.append((local, made))
    if prep.active:
        # 可编辑性核对（ADR 0208 §七之二 / ADR 0220 §六）：fail 不落地，warn / unknown 如实写进复述。
        # **只核机理图成员**：框、被放进框里的免费条目；不在框里的普通标注照 0208 原规则走（它们没有「角色 + 身份」名字，不归这里管）
        # 归入画布上不同框的成员按框分开核（`group_tree` 只认一个顶层组；各框本来就是各自的顶层组）
        parts: dict = {}
        for local, n in minted:
            if local in prep.member_locals:
                key = (
                    str(prep.canvas_members[local].get("id"))
                    if local in prep.canvas_members
                    else None
                )
                parts.setdefault(key, []).append(n)
        everything = [*s.live(), *[n for _l, n in minted]]
        verdict: dict = {"failed": [], "warned": [], "unknown": []}
        for members in parts.values() or [[]]:
            part = mechcheck.check(members, everything)
            for k in verdict:
                verdict[k] += part[k]
        if verdict["failed"]:
            f = verdict["failed"][0]
            raise EditError("not_editable", i, f"{f['check']}:{f.get('item')}")
        for line in prep.echo:
            s.echo.append(f"新增 {line}")
        s.echo.extend(prep.auto_echo)
        for w in verdict["warned"] + verdict["unknown"]:
            s.echo.append(f"提示 {w['check']}：{w['detail'].get('reason')}")
    for local, new in minted:
        s.out.append(new)
        s.reindex()
        nid = new["id"]
        s.touched.add(nid)
        item = member_of.get(local, local)
        deps = sorted(
            {
                real
                for pid in dep_panels.get(
                    item, set().union(*dep_panels.values()) if dep_panels else set()
                )
                if (real := refs.get(pid))
            }
            | canvas_deps.get(item, set())
        )
        change: dict = {"id": nid, "added": True}
        if deps:
            change["depends_on"] = (
                deps  # 新对象依赖的子图 / 画布对象 id：它们被动过或被删 = 这份方案对不上了
            )
        s.changes.append(change)
    for line in la.describe(items, solved, s.panels):
        s.echo.append(f"新增 {line['text']}")
    for st in solved.get("statistical") or []:
        s.echo.append(f"统计标注「{st['item']}」按你的话加（来源：{st.get('provenance')}）")


def _op_draw_svg(s: _State, i: int, op: dict) -> None:
    """`{op, svg}`：一整张图（`svgdraw`）。位置、大小、前后顺序都照原样落，不解锚点、不挪标签。"""
    if set(op) - {"op", "svg"}:
        raise EditError("bad_op", i)
    try:
        objs = svgdraw.drawn_objects(op.get("svg"), s.page)
    except svgdraw.SvgDrawError as exc:
        raise EditError("bad_item", i, "svg", {"detail": exc.detail}) from None
    taken = {o.get("id") for o in s.out if isinstance(o, dict)} | s.minted
    for o in s.out:
        if isinstance(o, dict):
            taken |= set(_gid_path(o))
    checked = agentobjects.validate_new_objects(objs, taken_ids=taken)
    if not checked["ok"]:
        raise _new_object_error(checked["errors"][0], objs, i)
    # 组 id 也由内容定：方案与应用各算一遍，要逐位一致
    gids = {g["id"]: _mint(s, 0, "draw_svg_group", g["path"], 0, "g") for g in checked["group_map"]}
    for local, obj in zip((o["id"] for o in objs), checked["objects"]):
        nid = _mint(s, 0, "draw_svg", [local], 0, _TYPE_PREFIX.get(obj["type"], "o"))
        new = {**obj, "id": nid}
        if obj.get("groupId"):
            new["groupId"] = gids[obj["groupId"]]
            new["groupNames"] = {gids[g]: n for g, n in obj["groupNames"].items()}
            if obj.get("groupPath"):
                new["groupPath"] = [gids[g] for g in obj["groupPath"]]
        s.out.append(new)
        s.touched.add(nid)
        s.drawn.add(nid)
        s.changes.append({"id": nid, "added": True})
    s.reindex()
    s.echo.append(f"新增一整张图：{len(objs)} 个对象")


def _op_edit_drawing(s: _State, i: int, op: dict) -> None:
    """`{op, passes: [[{old, new, all?}, …], …], ids?}`：把画布写成稿子、逐处替换、再读回来（`svgrevise`）。

    `passes` 一轮接一轮：后一轮对着前一轮改完的样子写。`ids` = 用户选中的那些，别的原有对象不动。
    没变的对象一项都不碰；位置照原样落，不解锚点。"""
    passes, ids = op.get("passes"), op.get("ids")
    if (
        set(op) - {"op", "passes", "ids"}
        or not isinstance(passes, list)
        or not passes
        or not (ids is None or (isinstance(ids, list) and all(isinstance(v, str) for v in ids)))
    ):
        raise EditError("bad_op", i)
    old = {o["id"] for o in s.live()}
    fixed = old - set(ids) if ids else set()
    for k, edits in enumerate(passes):
        live = s.live()
        only = {o["id"] for o in live} - fixed if fixed else None
        try:
            draft = svgrevise.write(live, s.page, only, s.links)
            new, missed = svgrevise.apply_edits(draft, edits)
            if missed:
                raise svgdraw.SvgDrawError(f"稿子里找不到要换的那一段：{missed[0][:80]}")
            got = svgrevise.read(draft, new, live, s.page, only)
        except svgdraw.SvgDrawError as exc:
            raise EditError("bad_item", i, "edits", {"detail": exc.detail}) from None
        _land_revision(s, i, k, live, got)
    now = {o["id"] for o in s.live()}
    n_new, n_gone = len(now - old), len(old - now)
    n_changed = len(s.touched & now & old)
    said = [(n_changed, "改动"), (n_new, "新增"), (n_gone, "删除")]
    s.echo.append(
        "修改这张图：" + ("、".join(f"{w} {n} 个对象" for n, w in said if n) or "没有变化")
    )


def _drop_lonely(order: list[dict], landed: list[dict]) -> None:
    """新画的东西里只有一个成员的新组不留（与导入 SVG 同一条规矩）。"""
    count = Counter(g for o in order for g in set(_gid_path(o)))
    for o in landed:
        path = [g for g in _gid_path(o) if count[g] > 1]
        names = {g: n for g, n in (o.get("groupNames") or {}).items() if g in path}
        for f in ("groupId", "groupPath", "groupNames"):
            o.pop(f, None)
        if path:
            o["groupId"] = path[-1]
            if len(path) > 1:
                o["groupPath"] = path
            if names:
                o["groupNames"] = names


def _land_revision(s: _State, i: int, k: int, live: list[dict], got: dict) -> None:
    """`svgrevise.read` 的结果落进状态：改字段、收新对象（发 id、归组）、删除、排前后。"""
    names = {g: n for o in live for g, n in (o.get("groupNames") or {}).items()}
    taken = {o.get("id") for o in s.out if isinstance(o, dict)} | s.minted
    for o in s.out:
        if isinstance(o, dict):
            taken |= set(_gid_path(o))
    fresh = [
        {**drawtone.ink(o), "id": f"n{n}"}
        for n, o in enumerate(r for r in got["rows"] if "id" not in r)
    ]
    # 已有的组写成 `=组 id`；空的组链不写
    fresh = [
        o if o.get("groupPath") else {f: v for f, v in o.items() if f != "groupPath"} for o in fresh
    ]
    landed: list[dict] = []
    if fresh:
        checked = agentobjects.validate_new_objects(fresh, taken_ids=taken)
        if not checked["ok"]:
            raise _new_object_error(checked["errors"][0], fresh, i)
        real: dict[str, str] = {}
        for g in checked["group_map"]:
            leaf = str(g["path"][-1])
            known = leaf[1:] if leaf.startswith("=") else ""
            real[g["id"]] = (
                known if known in taken else _mint(s, i, f"revise_group{k}", g["path"], 0, "g")
            )
            names.setdefault(real[g["id"]], leaf)
        for local, obj in zip((o["id"] for o in fresh), checked["objects"]):
            nid = _mint(s, i, f"revise{k}", [local], 0, _TYPE_PREFIX.get(obj["type"], "o"))
            path = [real[g] for g in _gid_path(obj)]
            new = {f: v for f, v in obj.items() if f not in ("groupId", "groupPath", "groupNames")}
            new["id"] = nid
            if path:
                new["groupId"] = path[-1]
                if len(path) > 1:
                    new["groupPath"] = path
                if shown := {g: names[g] for g in path if g in names}:
                    new["groupNames"] = shown
            landed.append(new)
    by_id = {o["id"]: o for o in live}
    changed = set(got["changed"])
    order: list[dict] = []
    waiting = iter(landed)
    for row in got["rows"]:
        if "id" not in row:
            new = next(waiting)
            order.append(new)
            s.touched.add(new["id"])
            s.drawn.add(new["id"])
            s.changes.append({"id": new["id"], "added": True})
            continue
        o = by_id[row["id"]]
        order.append(o)
        if o["id"] not in changed:
            continue
        s.drawn.add(o["id"])
        row = drawtone.ink(row, prior=o)
        for f in sorted(row.keys() | o.keys()):
            v = row.get(f)
            if o.get(f) == v:
                continue
            spec = _spec_for(o, f)
            if v is not None and spec is not None:
                err = agentobjects._check_value(spec, v, s.budgets)  # noqa: SLF001
                if err is not None:
                    raise EditError("out_of_range" if err == "out_of_range" else "bad_value", i, f)
            refs = o.get("styleRefs")
            if isinstance(refs, dict) and f in refs:  # 写了字面值 = 不再跟样式变量走
                s.set_field(o, "styleRefs", {a: b for a, b in refs.items() if a != f} or None)
            s.set_field(o, f, v)
    s.links = {o["id"]: n for o, n in zip(order, got["links"]) if n}
    kept = {o["id"] for o in order}
    for o in live:
        if o["id"] not in kept:
            s.deleted.append(o["id"])
            s.changes.append({"id": o["id"], "deleted": True})
    _drop_lonely(order, landed)
    s.out.extend(landed)
    s.set_order(order)


def _gid_path(o: dict) -> list[str]:
    path = o.get("groupPath")
    if isinstance(path, list) and path:
        return [g for g in path if isinstance(g, str)]
    gid = o.get("groupId")
    return [gid] if isinstance(gid, str) else []


def _frame_outlines(objs: list[dict]) -> list[dict]:
    """画布上的示意图框外框线：**按持久化的身份认**——带 `frameBox` 标记（`add` 新建时写）或带框级覆盖 `styleTokens` 的形状；
    更早的文档没有标记，退到显示名以「示意图框」词开头（只在找框时用，改名后认不出就按 id 指）。改名不影响有标记 / 有覆盖的框。"""
    words = la._frame_words()  # noqa: SLF001
    return [
        o
        for o in objs
        if isinstance(o, dict)
        and o.get("type") == "shape"
        and _gid_path(o)
        and (
            o.get("frameBox") is True
            or o.get("styleTokens") is not None
            or str(o.get("name") or "").startswith(words)
        )
    ]


def _canvas_box_resolver(live: list[dict]):
    """画布上 `item` 锚点名 → 外接框（口径同求解器的 `canvas_name_table`；重名 / 不存在 = None）。"""
    table = vectorgeom.canvas_name_table(live)

    def box(name: str):
        b = table.get(name)
        return None if b is None or b == vectorgeom.AMBIGUOUS else b

    return box


def _canvas_frame_resolver(live: list[dict]):
    """画布上的 `item` 锚点名（对象显示名 / 组名，口径同 `vectorgeom.canvas_name_table`）→ 它所在的示意图框外框线对象；
    不在框里 / 重名 / 跨了不止一个框 / 画布上没有框 = None。没有框时回 None（自动归框整个跳过）。"""
    outlines = _frame_outlines(live)
    if not outlines:
        return None
    table = vectorgeom.canvas_name_table(live)
    by_name: dict[str, list[dict]] = {}
    for o in live:
        if isinstance(o, dict) and isinstance(o.get("name"), str):
            by_name.setdefault(o["name"], []).append(o)

    def resolve(name: str) -> dict | None:
        if table.get(name) in (None, vectorgeom.AMBIGUOUS):
            return None
        objs = by_name.get(name, [])
        if len(objs) == 1:
            return _frame_of(objs[0], outlines)
        gids = {
            gid
            for o in live
            if isinstance(o, dict)
            for gid, gname in (o.get("groupNames") or {}).items()
            if gname == name and gid in _gid_path(o)
        }
        if len(gids) != 1:
            return None
        gid = next(iter(gids))
        frames = [
            _frame_of(o, outlines) for o in live if isinstance(o, dict) and gid in _gid_path(o)
        ]
        ids = {str(f.get("id")) for f in frames if f is not None}
        if not (frames and None not in frames and len(ids) == 1):
            return None
        # 锚在整个示意图框的组上（组名 = 框的组）：标签会被放到组外面，不是框里的内容，不自动归框
        return None if gid == _frame_gid(frames[0]) else frames[0]

    return resolve


def _frame_gid(f: dict) -> str:
    """框自己的组：外框线所在的**最内层**组（框被编组进更大的组后，路径是 [外层…, 框]，不能取最外层）。"""
    return _gid_path(f)[-1]


def _frame_of(o: dict, outlines: list[dict]) -> dict | None:
    """对象所在的示意图框（外框线自己也算在框里）；不在任何框里 = None。"""
    path = _gid_path(o)
    for f in outlines:
        if _frame_gid(f) in path:
            return f
    return None


def _eff_for(s: _State, o: dict) -> dict:
    """对象此刻适用的生效变量：画布级叠上它所在示意图框的框级覆盖（`set` 把字段挂回 `{ref}` 用）。"""
    f = _frame_of(o, _frame_outlines(s.live()))
    return (
        styletokens.effective(s.tokens, f.get("styleTokens"))
        if f is not None and f.get("styleTokens") is not None
        else s.eff
    )


def _find_frame(s: _State, i: int, ref: object) -> dict:
    """`set_tokens.frame`：外框线 id / 外框线显示名 / 框的组名。找不到或不止一个点名拒绝。"""
    if not isinstance(ref, str) or not ref:
        raise EditError("bad_op", i, "frame")
    outlines = _frame_outlines(s.live())
    names = {f["id"]: {f["id"], f.get("name")} for f in outlines}
    for f in outlines:
        for gid, gname in (f.get("groupNames") or {}).items():
            if gid in _gid_path(f):
                names[f["id"]].add(gname)
    hit = [f for f in outlines if ref in names[f["id"]]]
    if len(hit) != 1:
        raise EditError("unknown_object" if not hit else "bad_op", i, ref)
    return hit[0]


def _op_set_tokens(s: _State, i: int, op: dict) -> None:
    """`set_tokens`：改样式变量（ADR 0223 §五）——`tokens: {路径: 值}`、`preset: color | gray`、`reset: [路径]`（去掉改动回到缺省）。
    不带 `frame` = 画布级；带 `frame`（示意图框的外框线 id / 显示名 / 组名）= 只改这个框的框级覆盖（叠在画布级之上，只影响框里的对象）。

    引用这些 token 的对象（`styleRefs`）跟着重写，一次修改 = 一步（同一次写入、同一个 undo_token）。只重写「当前字面值 == 记录的写入时的值」的字段；
    被手动改过的保留字面值并断开引用，复述里如实列出。"""
    if set(op) - {"op", "tokens", "preset", "reset", "frame"} or not (
        set(op) & {"tokens", "preset", "reset"}
    ):
        raise EditError("bad_op", i)
    if s.memory:  # 桌面内存路径（改图助手）：画布级变量不走这条路（面板里改）
        raise EditError("bad_op", i, "set_tokens")
    frame = _find_frame(s, i, op["frame"]) if "frame" in op else None
    base = frame.get("styleTokens") if frame is not None else s.tokens
    over = copy.deepcopy(styletokens.clean_overrides(base, explicit_color=frame is not None))
    vals = dict(over.get("values") or {})
    if "preset" in op:
        # 画布级 `color` = 缺省（去掉字段）；框级 `color` = 显式选缺省配色（压过画布上的灰阶，要保留）；框级 `inherit` = 回到跟画布走
        if op["preset"] not in (*styletokens.PRESETS, *(("inherit",) if frame is not None else ())):
            raise EditError("bad_value", i, "preset")
        if op["preset"] == "inherit" or (op["preset"] == "color" and frame is None):
            over.pop("preset", None)
        else:
            over["preset"] = op["preset"]
    if "tokens" in op:
        if not isinstance(op["tokens"], dict) or not op["tokens"]:
            raise EditError("bad_op", i, "tokens")
        for path, v in op["tokens"].items():
            try:
                styletokens.check_value(path, v)
            except styletokens.TokenError as exc:
                raise EditError(
                    exc.code if exc.code in ERROR_CODES else "bad_value", i, path
                ) from None
            vals[path] = v
    if "reset" in op:
        if not isinstance(op["reset"], list):
            raise EditError("bad_op", i, "reset")
        for path in op["reset"]:
            if styletokens.kind_of(path) is None:
                raise EditError("unknown_token", i, str(path))
            vals.pop(path, None)
    if vals:
        over["values"] = vals
    else:
        over.pop("values", None)
    outlines = _frame_outlines(s.live())
    # 这次改动前后，每个分区（画布级 / 各个框）的生效表：改画布级 = 不在框里的对象与框里没盖掉的变量；改框级 = 只有这个框里的对象
    old_canvas, new_canvas = s.tokens, (over if frame is None else s.tokens)
    parts: dict[object, tuple[dict, dict]] = {}
    for o in s.live():
        f = _frame_of(o, outlines)
        key = f["id"] if f is not None else None
        if key in parts:
            continue
        f_old = f.get("styleTokens") if f is not None else None
        f_new = over if (f is not None and frame is not None and f["id"] == frame["id"]) else f_old
        parts[key] = (
            styletokens.effective(old_canvas, f_old),
            styletokens.effective(new_canvas, f_new),
        )
    shown_old = styletokens.effective(old_canvas, base if frame is not None else None)
    shown_new = styletokens.effective(new_canvas, over if frame is not None else None)
    if frame is None:
        s.tokens = over
        s.token_changed = True
        s.eff = styletokens.effective(over)
    else:
        before = frame.get("styleTokens")
        if over:
            frame["styleTokens"] = over
        else:
            frame.pop("styleTokens", None)
        if before != frame.get("styleTokens"):
            s.changes.append(
                {"id": frame["id"], "field": "styleTokens", "before": before, "after": over or None}
            )
            s.touched.add(frame["id"])
    said = [
        f"样式变量 {p}：{_fmt(shown_old.get(p))} → {_fmt(shown_new.get(p))}"
        for p in shown_new
        if shown_new[p] != shown_old.get(p)
    ]
    rewritten = 0
    kept: list[dict] = []
    by_part: dict[object, list[dict]] = {k: [] for k in parts}
    for o in s.live():
        f = _frame_of(o, outlines)
        by_part[f["id"] if f is not None else None].append(o)
    for key, objs in by_part.items():
        old_e, new_e = parts[key]
        if old_e == new_e:
            continue
        rep_ = styletokens.apply_token_change(objs, old_e, new_e)
        for c in rep_["changes"]:
            s.changes.append(c)
            s.touched.add(c["id"])
        for k in rep_["kept"]:
            s.touched.add(k["id"])
        rewritten += rep_["rewritten"]
        kept.extend(rep_["kept"])
    s.token_rewritten += rewritten
    s.token_kept.extend(kept)
    if said:
        scope = f"示意图框「{frame.get('name')}」的" if frame is not None else ""
        tail = f"，{rewritten} 处引用它的样式跟着变"
        if kept:
            tail += f"，{len(kept)} 处因为被手动改过而保留原值（已不再跟样式变量走）"
        s.echo.append(scope + "；".join(said) + tail)
    else:
        s.echo.append("样式变量没有变化")


_ANCHOR_OPS = {
    "move_anchors": _op_move_anchors,
    "move_handle": _op_move_handle,
    "add_anchors": _op_add_anchors,
    "delete_anchors": _op_delete_anchors,
    "convert_anchors": _op_convert_anchors,
    "average_anchors": _op_average_anchors,
    "cut_path": _op_cut_path,
    "join_paths": _op_join_paths,
    "reverse_path": _op_reverse_path,
    "make_compound": _op_make_compound,
    "release_compound": _op_release_compound,
}


_OPS = (
    "add",
    "draw_svg",
    "edit_drawing",
    "set",
    "set_tokens",
    "move",
    "resize",
    "delete",
    "align",
    "distribute",
    "order",
    "group",
    "ungroup",
    "rename_group",
    "rotate",
    "pathfinder",
    "offset",
    "outline_stroke",
    "simplify",
    "convert_to_path",
    "move_anchors",
    "move_handle",
    "add_anchors",
    "delete_anchors",
    "convert_anchors",
    "average_anchors",
    "cut_path",
    "join_paths",
    "reverse_path",
    "make_compound",
    "release_compound",
)


#: 普通补丁不收的操作：只由桌面改图助手与 `drawhost`（宿主的整张图工具）发出，说明在 `svgdraw`，不在 `OPS_DOC` 里
WHOLE_FIGURE_OPS = ("draw_svg", "edit_drawing")

#: 改到对象几何的字段：`set` 写了它们 = 调用方自己把这个对象放好了
_PLACING_FIELDS = frozenset(anchorfollow.GEOMETRY)


def _one_spot(o: dict) -> bool:
    """只有一个落点的对象（文字、形状）：只改它的宽高不算「放好」，目标动了照样跟。"""
    return o.get("type") in ("text", "shape")


def _placed_ids(ops: list, objects: list) -> set[str]:
    """这一批里点名放好 / 改过形状的对象：引线跟随不碰它们（同一批里把目标和箭头各挪一次的写法，不会挪两次）。"""
    spots = {o.get("id") for o in objects if isinstance(o, dict) and _one_spot(o)}
    out: set[str] = set()
    for op in ops:
        if not isinstance(op, dict):
            continue
        kind, fields = op.get("op"), op.get("set")
        if (
            kind in ("move", "rotate", "resize")
            or kind in _ANCHOR_OPS
            or (kind == "set" and isinstance(fields, dict) and _PLACING_FIELDS & set(fields))
        ):
            ids = op.get("ids")
            named = {
                v
                for v in [op.get("id"), *(ids if isinstance(ids, list) else [])]
                if isinstance(v, str)
            }
            sized = kind == "resize" or (
                kind == "set" and not (_PLACING_FIELDS & set(fields)) - {"w", "h"}
            )
            out |= named - spots if sized else named
    return out


def _follow_anchors(s: _State, before: list[dict], placed: set[str]) -> None:
    """锚在被动过的对象上的引线 / 标签重新对准（`anchorfollow`）；改动记在挪了目标的那一步名下，桌面按步取消时一起取消。"""
    live = s.live()
    was = {o["id"]: o for o in before if isinstance(o, dict) and o.get("id")}
    own = {
        o["id"]
        for o in live
        if o.get("id") in was
        and any(o.get(k) != was[o["id"]].get(k) for k in anchorfollow.GEOMETRY)
    }
    if not own:
        return
    # 只改了宽高的标签 / 形状：位置还没人定，照样跟目标
    own -= {
        oid
        for oid in own
        if oid not in placed
        and _one_spot(o := s.out[s.index[oid]])
        and all(o.get(k) == was[oid].get(k) for k in anchorfollow.GEOMETRY if k not in ("w", "h"))
    }
    step = {c["id"]: c["op"] for c in s.changes if "op" in c and c.get("field") in _PLACING_FIELDS}
    last = max(step.values(), default=0)
    for oid, fields in anchorfollow.follow(before, live, own=own, fixed=placed).items():
        o, n = s.out[s.index[oid]], len(s.changes)
        for k, v in fields.items():
            s.set_field(o, k, v)
        if len(s.changes) == n:
            continue
        targets = {t for e in anchorfollow.entries_of(o) for t in anchorfollow.target_ids(e, live)}
        moved_by = max((step[t] for t in targets if t in step), default=last)
        step[oid] = moved_by
        for c in s.changes[n:]:
            c["op"] = moved_by
        s.echo.append(f"{_label(o)}：随所指的对象重新对准")


#: 一条可以点名多个对象（`ids` 代替 `id`）的操作：逐个对象各做一遍，仍算同一步
_MANY_OPS = ("set", "move", "resize", "delete")
#: 一条操作改了这么多个对象、说法又完全一样时，复述合成一句
_ECHO_MERGE_FROM = 4


def _resizes(op: object) -> bool:
    return isinstance(op, dict) and op.get("op") == "resize"


def _per_object(s: _State, i: int, op: dict) -> list[dict]:
    """`{op, ids: […]}` → 每个对象一条 `{op, id}`；没写 `ids` 的原样一条。`move` 到一个位置（`to`）只对单个对象有意义，不收 `ids`。"""
    if "ids" not in op:
        return [op]
    ids = op["ids"]
    if (
        "id" in op
        or "to" in op
        or not isinstance(ids, list)
        or not ids
        or not all(isinstance(v, str) for v in ids)
        or len(set(ids)) != len(ids)
    ):
        raise EditError("bad_op", i, "ids")
    for v in ids:
        if v not in s.index or v in s.deleted:
            raise EditError("unknown_object", i, "ids")
    rest = {k: v for k, v in op.items() if k != "ids"}
    return [{**rest, "id": v} for v in ids]


def _merge_echo(lines: list[str], labels: list[str]) -> list[str]:
    """一条操作改了许多对象：说法相同的合成「甲、乙、丙 等 N 个对象：…」，不同的各说各的。"""
    if len(lines) < _ECHO_MERGE_FROM:
        return lines
    said: dict[tuple[str, str], list[str]] = {}
    for line in lines:
        name = max((x for x in labels if x in line), key=len, default="")
        head, _, tail = line.partition(name) if name else (line, "", "")
        said.setdefault((head, tail), []).append(name)
    return [
        f"{head}{'、'.join(names[:3])}"
        + (f" 等 {len(names)} 个对象" if len(names) > 3 else "")
        + tail
        for (head, tail), names in said.items()
    ]


def apply_ops(
    objects: list[dict],
    ops: object,
    panels: dict | None = None,
    page: dict | None = None,
    *,
    context: dict | None = None,
    tokens: object = None,
    memory: bool = False,
) -> dict:
    """在一份对象列表的副本上跑补丁 → `{"objects": 改后的全部对象, "changed": [改后对象], "deleted": [id],
    "echo": [每条一句], "changes": [{id, field, before, after, op}], "order": [改后 id 顺序], "reordered": 顺序变了没有}`；
    有错抛 `EditError`（整批不动）。`page` = `{"w", "h"}`，`align` 对齐到页面用。"""
    if not isinstance(ops, list) or not ops:
        raise EditError("bad_op")
    s = _State(objects, panels, page, context, tokens, memory)
    budgets = s.budgets
    touched, changes, echo, deleted = s.touched, s.changes, s.echo, s.deleted
    ctx = vectorscene._Ctx(panels or {})  # noqa: SLF001 — 锚点解析与 0208 同一个
    tagged = 0

    def tag(op_index: int) -> None:
        # 每条 change 记下它是第几步操作产生的（0 起）：桌面方案卡按步勾选，取消某几步后用剩下的 ops 重算
        nonlocal tagged
        for c in changes[tagged:]:
            c["op"] = op_index
        tagged = len(changes)

    placed = _placed_ids(ops, objects)
    since = [dict(o) for o in s.out if isinstance(o, dict)]

    def settle() -> None:
        """引线跟随分段：到此为止的改动先跟完，后面的从这一刻的样子算起。"""
        nonlocal tagged, since
        _follow_anchors(s, since, placed)
        tagged = len(changes)
        since = [dict(o) for o in s.live()]

    def steps():
        """`(第几步, 操作)`：点名多个对象的一条拆成每个对象一条，下标不变（桌面按步取消时整条一起取消）。"""
        for k, whole in enumerate(ops):
            if k:
                tag(k - 1)
                # 改大小会连位置一起改：同一批里目标的移动要先 / 后各自跟完，否则标签被当成「自己放好了」而漏跟
                if _resizes(whole) or _resizes(ops[k - 1]):
                    settle()
            if not (isinstance(whole, dict) and whole.get("op") in _MANY_OPS and "ids" in whole):
                yield k, whole
                continue
            said, parts = len(echo), _per_object(s, k, whole)
            labels = [_label(s.out[s.index[p["id"]]]) for p in parts]
            for part in parts:
                yield k, part
            echo[said:] = _merge_echo(echo[said:], labels)

    for i, op in steps():
        if not isinstance(op, dict) or op.get("op") not in _OPS:
            raise EditError("bad_op", i)
        if (
            op["op"] in _ANCHOR_OPS
        ):  # 第 4 期：路径锚点（点名对象的校验在各自函数里，多对象的写 `ids`）
            _ANCHOR_OPS[op["op"]](s, i, op)
            continue
        if op["op"] == "add":
            # 新加的引线按目标此刻的位置画，之后再动目标也要跟：以 `add` 为界分段算
            settle()
            _op_add(s, i, op)
            since = [dict(o) for o in s.live()]
            continue
        if op["op"] in WHOLE_FIGURE_OPS:
            settle()
            (_op_draw_svg if op["op"] == "draw_svg" else _op_edit_drawing)(s, i, op)
            since = [dict(o) for o in s.live()]
            continue
        if op["op"] == "set_tokens":
            _op_set_tokens(s, i, op)
            continue
        if op["op"] in (
            "align",
            "distribute",
            "group",
            "ungroup",
            "rename_group",
            "pathfinder",
            "convert_to_path",
        ):
            {
                "convert_to_path": _op_convert_to_path,
                "align": _op_align,
                "distribute": _op_distribute,
                "group": _op_group,
                "ungroup": _op_ungroup,
                "rename_group": _op_rename_group,
                "pathfinder": _op_pathfinder,
            }[op["op"]](s, i, op)
            continue
        oid = op.get("id")
        if oid not in s.index or oid in deleted:
            raise EditError("unknown_object", i)
        o = s.out[s.index[oid]]
        if o.get("type") not in EDITABLE_TYPES:
            raise EditError("not_vector", i)
        label = _label(o)
        if op["op"] == "order":
            _op_order(s, i, op, o)
            continue
        if op["op"] == "rotate":
            _op_rotate(s, i, op, o)
            continue
        if op["op"] == "resize":
            _op_resize(s, i, op, o)
            continue
        if op["op"] in ("offset", "outline_stroke", "simplify"):
            {"offset": _op_offset, "outline_stroke": _op_outline_stroke, "simplify": _op_simplify}[
                op["op"]
            ](s, i, op)
            continue
        if op["op"] == "delete":
            if set(op) - {"op", "id"}:
                raise EditError("bad_op", i)
            deleted.append(oid)
            changes.append({"id": oid, "deleted": True})
            echo.append(f"删除 {label}")
            continue
        if op["op"] == "set":
            fields = op.get("set")
            if set(op) - {"op", "id", "set"} or not isinstance(fields, dict) or not fields:
                raise EditError("bad_op", i)
            said = []
            canon: dict = {}
            for k, v in fields.items():
                ck = _canonical_field(o, k)
                if ck in canon:  # 同一项写了两遍（如 dash 与 line_style）：不猜取哪个
                    raise EditError("bad_op", i, k)
                canon[ck] = v
            for k, v in canon.items():
                spec = _spec_for(o, k)
                if spec is None:
                    raise EditError("bad_field", i, k)
                bound = None
                if styletokens.is_ref(
                    v
                ):  # `{ref: 路径}`：解析成字面值 + 记引用（把这个字段（重新）挂回样式变量）
                    try:
                        v, bound = styletokens.bind(k, v["ref"], _eff_for(s, o))
                    except styletokens.TokenError as exc:
                        raise EditError(
                            exc.code if exc.code in ERROR_CODES else "bad_ref", i, exc.field or k
                        ) from None
                err = agentobjects._check_value(spec, v, budgets)  # noqa: SLF001 — 与新建同一份值判据
                if err is not None:
                    raise EditError("out_of_range" if err == "out_of_range" else "bad_value", i, k)
                before = o.get(k)
                if (
                    (s.context or {}).get("draw") is True
                    and v != before
                    and k in ("color", "fill")
                    and isinstance(v, str)
                ):
                    v = drawtone.swatch(v)
                    if bound is not None:
                        bound = {**bound, "v": v}
                refs = o.get("styleRefs")
                if bound is not None:
                    o["styleRefs"] = {**(refs if isinstance(refs, dict) else {}), k: bound}
                    touched.add(oid)
                elif (
                    isinstance(refs, dict) and k in refs
                ):  # 写了字面值 = 明说不跟样式变量走：断开这个字段的引用
                    del refs[k]
                    if not refs:
                        o.pop("styleRefs", None)
                    touched.add(oid)
                    if before == v:
                        said.append(f"{k} 不再跟样式变量走")
                if before == v:
                    continue
                o[k] = v
                changes.append({"id": oid, "field": k, "before": before, "after": v})
                said.append(f"{k} {_fmt(before)} → {_fmt(v)}")
                if bound is not None:
                    said[-1] += f"（样式变量 {bound['ref']}）"
            if said:
                touched.add(oid)
                echo.append(f"{label}：" + "，".join(said))
            continue
        # move
        if set(op) - {"op", "id", "by_mm", "to", "attach"} or ("by_mm" in op) == ("to" in op):
            raise EditError("bad_op", i)
        if "by_mm" in op:
            d = op["by_mm"]
            if not (
                isinstance(d, list) and len(d) == 2 and all(agentobjects._is_num(v) for v in d)
            ):  # noqa: SLF001
                raise EditError("bad_value", i, "by_mm")
            dx, dy = float(d[0]), float(d[1])
            how = f"平移 ({dx:+.2f}, {dy:+.2f}) mm"
        else:
            attach = op.get("attach", "center")
            try:
                tx, ty = vectorscene._position(op["to"], ctx, str(oid))  # noqa: SLF001
            except vectorscene.SceneError as exc:
                raise EditError("bad_value", i, f"to:{exc.code}") from exc
            ax, ay = _point_of(o, attach)
            dx, dy = tx - ax, ty - ay
            how = f"{attach} 对到 ({tx:.2f}, {ty:.2f}) mm"
        nx, ny = float(o.get("x", 0)) + dx, float(o.get("y", 0)) + dy
        for k, v in (("x", nx), ("y", ny)):
            if agentobjects._check_value(agentobjects.table()["common"][k], v, budgets) is not None:  # noqa: SLF001
                raise EditError("out_of_range", i, k)
        changes.append({"id": oid, "field": "x", "before": o.get("x"), "after": nx})
        changes.append({"id": oid, "field": "y", "before": o.get("y"), "after": ny})
        o["x"], o["y"] = nx, ny
        touched.add(oid)
        echo.append(f"{label}：{how}")
    tag(len(ops) - 1)
    _follow_anchors(s, since, placed)
    kept = [o for o in s.out if not (isinstance(o, dict) and o.get("id") in deleted)]
    changed = [o for o in kept if isinstance(o, dict) and o.get("id") in touched]
    first = [o.get("id") for o in objects if isinstance(o, dict) and o.get("id") not in deleted]
    order = [o.get("id") for o in kept if isinstance(o, dict)]
    return {
        "objects": kept,
        "changed": changed,
        "deleted": deleted,
        "echo": echo,
        "changes": changes,
        "order": order,
        "reordered": order != first,
        "ungrouped": sorted(s.ungrouped),
        "drawn": s.drawn,
        "links": s.links,
        #: 画布级样式变量：这批改过它（`set_tokens`）时给改后的整份（没有改动的值 = None，去掉字段），没改过不出现
        **(
            {"style_tokens": s.tokens or None, "tokens_kept": s.token_kept}
            if s.token_changed
            else {}
        ),
    }


def prune_layout_groups(
    groups: object, objects: list[dict], *, deleted: bool, ungrouped: list[str]
) -> tuple[list | None, list[str]]:
    """补丁之后画布上的布局组约束（`canvas.layoutGroups`）还剩哪些——照前端（#2244）：

    * 删了对象（`deleteSelected`）：**所有**直属成员（`groupId` = 组 id）不足 2 个的布局组都去掉；
    * 拆了组（`ungroupSelected`）：被拆的组若也是布局组、成员不足 2 个，约束一并去掉。

    回 `(剩下的组 | None = 没有这个键, 去掉的组 id)`；没有可去的就原样回。"""
    if not isinstance(groups, list) or not groups:
        return (groups if isinstance(groups, list) else None), []
    gone = set(ungrouped)

    def members(gid: object) -> int:
        return sum(1 for o in objects if isinstance(o, dict) and o.get("groupId") == gid)

    kept, dropped = [], []
    for g in groups:
        gid = g.get("id") if isinstance(g, dict) else None
        short = members(gid) < 2
        if short and (deleted or gid in gone):
            dropped.append(str(gid))
        else:
            kept.append(g)
    return kept, dropped


def _exportable(o: dict) -> bool:
    t = agentobjects.table()
    req = [
        k
        for k, v in {**t["common"], **t["types"].get(o.get("type"), {})}.items()
        if v.get("required") and k != "id"
    ]
    return all(k in o for k in req)


def edit_digest(echo: list[str], ops: list) -> str:
    raw = json.dumps(
        {"echo": echo, "ops": ops}, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------------ 方案 / 写入


def _needs_panels(ops: object) -> list:
    """锚点挪动要的数据点请求（借 0208 的 `required_data_points`：把 `to` 当成一个元素的位置）。"""
    if not isinstance(ops, list):
        return []
    out: list = [
        {"kind": "text", "name": f"_op{i}", "at": op["to"]}
        for i, op in enumerate(ops)
        if isinstance(op, dict) and op.get("op") == "move" and "to" in op
    ]
    for op in ops:  # `add` 的数据锚点要的数据点（同一个 `required_data_points`）
        if isinstance(op, dict) and op.get("op") == "add" and isinstance(op.get("items"), list):
            out += [it for it in op["items"] if isinstance(it, dict)]
    return out


def _fact_key(f: dict) -> str:
    return json.dumps(
        [f.get("check"), f.get("item"), f.get("detail")],
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )


#: 只换颜色 / 名字 / 锁定这类不改占地的字段：改之前就有的问题仍是同一处，可以标 `preexisting`（ADR 0212 §四）。
#: 位置、尺寸、旋转、线宽、端型、字号字体、填充有无……任何会改变对象占地的字段变了，就按改后的样子完整核对（Codex #2254：
#: 「同一检查项 + 同一对象」不等于同一处——左边出页挪成右边出页、压着曲线的另一段，都是新问题）。
PAINT_ONLY = frozenset(
    {
        "name",
        "groupNames",  # 组名：不改占地（Codex #2367）；groupId / groupPath 不在此列——进出剪切组会改可见区域
        "locked",
        "color",
        "strokeOpacity",
        "fillOpacity",
        "fillGradient",
        "strokeGradient",
        "dash",
        "dashPattern",
        "borderColor",
        "underline",
    }
)


def _persisted_pos(o: dict, a: dict, id2ref: dict) -> dict | None:
    """落盘锚点（子图写的是对象 id）→ 场景位置写法（子图短号），解不了 → None。"""
    kind = next((k for k in ("data", "element", "panel") if k in a), None)
    if kind is None or not isinstance(a[kind], dict):
        return None
    spec = dict(a[kind])
    key = "id" if kind == "panel" else "panel"
    if spec.get(key) not in id2ref:
        return None
    spec[key] = id2ref[spec[key]]
    return {"anchor": {kind: spec}, "offset_mm": a.get("offset_mm", [0.0, 0.0])}


def _anchor_requests(canvas: dict) -> list:
    """画布上带 0208 锚点的对象要的数据点（核对时验锚点还成不成立用），写成 `required_data_points` 的描述。"""
    id2ref = {
        p.get("id"): f"P{n}"
        for n, p in enumerate(la._figure_panels(canvas), start=1)  # noqa: SLF001
    }
    out = []
    for o in canvas.get("objects") or []:
        if not isinstance(o, dict):
            continue
        for a in (o.get("anchor") or {}).get("anchors") or []:
            pos = _persisted_pos(o, a, id2ref) if isinstance(a, dict) and "data" in a else None
            if pos is not None:
                out.append({"kind": "text", "name": f"_anc{len(out)}", "at": pos})
    return out


def _check_items(objs: list[dict], ops: object, panels: dict) -> list[dict]:
    """核对要的「描述」：只用来认锚定端（锚在数据 / 元素上的那一端让出尖端余量，与新加时同一条判据）。

    候选两处：对象上落盘的 0208 锚点（`anchor.anchors[].role`）、这批补丁里 `move` 把 `from` / `to` 对到的锚点。
    **只认补丁跑完之后还成立的**：那一端此刻离锚点解出来的位置不超过锚点残差限——挪开了、转开了、被后面的操作改了形，
    就不再让余量（Codex #2254）。不给的话，Agent 加的、尖端本来就指着曲线的箭头，改个线宽都会被判成「遮了数据」。"""
    id2ref = {(e.get("panel") or {}).get("id"): ref for ref, e in panels.items()}
    ctx = vectorscene._Ctx(panels)  # noqa: SLF001
    cands: dict[tuple[str, str], dict] = {}
    for o in objs:
        for a in (o.get("anchor") or {}).get("anchors") or []:
            if isinstance(a, dict) and a.get("role") in ("from", "to"):
                pos = _persisted_pos(o, a, id2ref)
                if pos is not None:
                    cands[(o["id"], a["role"])] = pos
    ids = {o["id"] for o in objs}
    for op in ops if isinstance(ops, list) else []:
        if (
            isinstance(op, dict)
            and op.get("op") == "move"
            and op.get("id") in ids
            and op.get("attach") in ("from", "to")
            and isinstance(op.get("to"), dict)
        ):
            cands[(op["id"], op["attach"])] = op["to"]
    by: dict[str, dict] = {o["id"]: {"name": o["id"]} for o in objs}
    exported = {o["id"]: e for o, e in zip(objs, agentobjects.to_export_objects(objs))}
    for (oid, role), pos in cands.items():
        kind = next(iter(pos.get("anchor") or {}), None)
        if kind not in ("data", "element"):
            continue
        try:
            tx, ty = vectorscene._position(pos, ctx, oid)  # noqa: SLF001
        except vectorscene.SceneError:
            continue
        ax, ay = vectorcheck._actual(exported[oid], role, "center")  # noqa: SLF001
        if math.hypot(ax - tx, ay - ty) <= vectorcheck.RESIDUAL_MM:
            by[oid][role] = {"anchor": pos["anchor"]}
    return list(by.values())


#: 改了这些字段才重新核「字体族与图一致」：只有字体族本身。`vectorcheck` 的 style 核对只看字体族，改文字内容 / 颜色 / 字号
#: 不会引入新的字体族差异——对象原有的差异是「用户早就接受的」（ADR 0212 §四），只改文字就判失败会拦住正确的编辑（2026-12-16 维护者定）
STYLE_FIELDS = frozenset({"fontFamily"})


def _plan(
    canvas: dict,
    ops: object,
    measure,
    profile,
    context: dict | None = None,
    *,
    memory: bool = False,
    whole: bool = False,
) -> dict:
    if not (
        memory or whole
    ):  # 从零画整张图只走 `drawhost`（判权限、给写法、看图修正），普通补丁里不收
        for k, op in enumerate(ops if isinstance(ops, list) else ()):
            if isinstance(op, dict) and op.get("op") in WHOLE_FIGURE_OPS:
                return {"ok": False, "errors": [EditError("bad_op", k).as_dict()], "unmeasured": {}}
    # 子图总要量：改后的对象要核「不遮数据」；锚点挪动另要数据点
    panels, _refs, unmeasured = la.measure_panels(
        canvas, _needs_panels(ops) + _anchor_requests(canvas), measure
    )
    try:
        res = apply_ops(
            canvas.get("objects") or [],
            ops,
            panels,
            la._page(canvas),
            context=context,  # noqa: SLF001
            tokens=canvas.get("styleTokens"),
            memory=memory,
        )
    except EditError as exc:
        return {"ok": False, "errors": [exc.as_dict()], "unmeasured": unmeasured}
    changed = res["changed"]
    facts: list[dict] = []
    if changed:
        page = la._page(canvas)  # noqa: SLF001
        ids = {o["id"] for o in changed}
        existing = [
            o
            for o in res["objects"]
            if isinstance(o, dict)
            and o.get("type") == "text"
            and not o.get("hidden")
            and o.get("id") not in ids
        ]
        # 编组 / 拆组会连带改到组里的子图等非矢量对象：它们照写，但核对只看矢量对象
        visible = [o for o in changed if not o.get("hidden") and o.get("type") in EDITABLE_TYPES]
        # 字段表里必填的键缺了（外部工具写的、更老的文档）：导出转换读不成，这几个对象如实标「量不了」，不让整批崩
        unreadable = [o for o in visible if not _exportable(o)]
        for o in unreadable:
            facts.append(
                {
                    "check": "page",
                    "status": "unknown",
                    "item": o["id"],
                    "detail": {"reason": "incomplete_object"},
                }
            )
        visible = [o for o in visible if _exportable(o)]
        if visible:
            items = _check_items(visible, ops, panels)

            def run(objs: list[dict]) -> list[dict]:
                # 持久锚点里带着目标对象 id 的 `item` 锚点：核对据此知道「这个标签锚在谁身上」（标签与它自己的锚定目标不算互相压字；
                # 锚在目标上、整个落在包着目标的填充形状里的标签不算压那个形状，见 `vectorcheck`）
                links = _anchor_links(objs)
                # 没动的标签（`existing`，核对里叫 `canvas:<id>`）和它们的锚定目标也带进来：后续编辑只挪容器 / 改填充时，
                # 放好的容器内标签不能因为「它不在这次改动里」就被判成压字（按持久锚点里的目标对象 id 解析，不按名字）
                links += [(f"canvas:{k}", t) for k, t in _anchor_links(existing)]
                here = {o["id"] for o in objs}
                by_id = {o.get("id"): o for o in res["objects"] if isinstance(o, dict)}
                boxes = {}
                for _a, t in links:
                    if t not in here and isinstance(by_id.get(t), dict):
                        bx, by_, bw, bh = vectorgeom.rotated_box(by_id[t])
                        boxes[t] = (bx, by_, bx + bw, by_ + bh)
                solved = {"objects": [{"id": o["id"]} for o in objs], "anchors": []}
                return vectorcheck.check(
                    solved,
                    objs,
                    panels,
                    items,
                    page=page,
                    profile=profile,
                    existing_texts=existing,
                    anchored_to=links,
                    anchor_boxes=boxes,
                )["facts"]

            got = run(visible)
            # 改之前就已经这样的（用户手画的箭头本来就压着曲线、早就接受的一处压字）：不让它挡住这次编辑，
            # 标 `preexisting` 如实报（ADR 0212 §四「没动的不重新报」的同一个意思，按对象改前的样子再量一次）
            before_by = {o.get("id"): o for o in canvas.get("objects") or [] if isinstance(o, dict)}
            fields: dict[str, set] = {}
            for c in res["changes"]:
                fields.setdefault(c.get("id"), set()).add(c.get("field"))
            olds = [
                before_by[o["id"]]
                for o in visible
                if o["id"] in before_by
                and fields.get(o["id"], set()) <= PAINT_ONLY
                and not before_by[o["id"]].get("hidden")
                and _exportable(before_by[o["id"]])
            ]
            was = {_fact_key(f) for f in run(olds) if f["status"] == "fail"} if olds else set()
            for f in got:
                if f["status"] == "fail" and f.get("item") in res["drawn"]:
                    # 整张图里字写在底色块上、东西叠着画都是画法本身：不为一处压字退回整张图，看图修正那一轮再看（`svgdraw.findings`）
                    f = {**f, "status": "waived"}
                elif f["status"] == "fail" and _fact_key(f) in was:
                    f = {**f, "status": "preexisting"}
                elif (
                    f["status"] == "fail"
                    and f.get("check") == "style"
                    and f.get("item") in before_by
                    and not fields.get(f.get("item"), set()) & STYLE_FIELDS
                ):
                    # 字体族核对只报这次编辑引入的差异：没动字体族 / 文字的已有对象，挪位置、改线宽、改层级都不该
                    # 因为它本来的字体族与图不一致而被拦（「用户早就接受的」，ADR 0212 §四）
                    f = {**f, "status": "preexisting"}
                facts.append(f)
    failed = [f for f in facts if f["status"] == "fail"]
    groups, dropped = prune_layout_groups(
        canvas.get("layoutGroups"),
        res["objects"],
        deleted=bool(res["deleted"]),
        ungrouped=res["ungrouped"],
    )
    echo = list(res["echo"])
    if whole:
        # 整页 SVG 会按纸张缩放。对象数量一样也可能是两幅大小不同的图。
        # 提案和写入都经过这里，保留尺寸的完整精度以便 edit_digest 逐版核对。
        page = la._page(canvas)  # noqa: SLF001
        dims = " × ".join(str(page[k]).removesuffix(".0") for k in ("w", "h"))
        echo.append(f"页面 {dims} mm")
    if dropped:
        echo.append(
            f"布局组 {'、'.join(dropped)} 剩下的成员不足 2 个，排列约束一并去掉（对象原地不动）"
        )
    return {
        "ok": not failed,
        "objects": res["objects"],
        "layout_groups": groups,
        "layout_groups_dropped": dropped,
        "changed": changed,
        "deleted": res["deleted"],
        "changes": res["changes"],
        "echo": echo,
        "order": res["order"],
        "reordered": res["reordered"],
        "echo_digest": edit_digest(echo, ops),  # type: ignore[arg-type]
        "facts": facts,
        "failed": failed,
        "unverified": [f for f in facts if f["status"] == "unknown"],
        "unmeasured": unmeasured,
        **(
            {
                "style_tokens": res["style_tokens"],
                "style_tokens_changed": True,
                "tokens_kept": res["tokens_kept"],
            }
            if "style_tokens" in res
            else {}
        ),
        # 量过的子图的场景指纹（子图落位 + 这次导出绘制的 manifest）：桌面线程拿它核「量与出方案之间图没被改」
        "scene_fingerprint": vectorscene.scene_fingerprint(panels, la._page(canvas)),  # noqa: SLF001
        "errors": [{"code": "checks_failed"}] if failed else [],
    }


def propose(
    project: str | Path,
    name: str,
    ops: object,
    measure,
    *,
    base_revision: str,
    canvas_id: str | None = None,
    profile: dict | None = None,
) -> dict:
    """不写盘：算出改后的对象、核对、复述。"""
    lay = la.open_layout(project, name)
    if doclock.revision_conflict(base_revision, lay.revision):
        raise la.LayoutError("layout_changed", revision=lay.revision)
    canvas = la._canvas(lay.doc, canvas_id)  # noqa: SLF001
    return {"base_revision": lay.revision, **_plan(canvas, ops, measure, profile)}


def unmeasured_panel(panel: dict, requests: list) -> dict:  # noqa: ARG001
    """内存快照里量不了子图（后端读不到桌面内存里的数据与脚本）：只给外框，核对照常跑。"""
    raise la.PanelUnavailable("memory_snapshot")


def propose_memory(
    canvas: dict,
    ops: object,
    *,
    profile: dict | None = None,
    context: dict | None = None,
    measure=None,
) -> dict:
    """**不读盘、不写盘**：对一份内存里的画布（前端给的文档形态）算方案——`propose` 的同一个 `_plan`，只是子图量不了（只有外框）。
    桌面改图助手（ADR 0212 第 6 期）用；回的形状与 `propose` 相同（没有 `base_revision`：基线核对由前端按对象指纹做）。"""
    return _plan(canvas, ops, measure or unmeasured_panel, profile, context, memory=True)


def propose_drawing(canvas: dict, ops: list, measure) -> dict:
    """`drawhost` 的整张图：同一个 `_plan`，画布由调用方给（可能是还没有文件的空白页）。权限在 `drawhost` 判过。"""
    return _plan(canvas, ops, measure, None, whole=True)


def commit(
    project: str | Path,
    name: str,
    ops: object,
    measure,
    *,
    base_revision: str,
    echo_digest_seen: str,
    canvas_id: str | None = None,
    profile: dict | None = None,
    before_write=None,
    whole: bool = False,
) -> dict:
    """服务端重算、重核，摘要对得上才写；只换掉被点名的对象、删掉要删的，其余逐字节不动。"""
    t0 = time.monotonic()
    lay = la.open_layout(project, name)
    if doclock.revision_conflict(base_revision, lay.revision):
        raise la.LayoutError("layout_changed", revision=lay.revision)
    canvas = la._canvas(lay.doc, canvas_id)  # noqa: SLF001
    plan = _plan(canvas, ops, measure, profile, whole=whole)
    if not plan["ok"]:
        return {"written": False, "plan": plan}
    if plan["echo_digest"] != echo_digest_seen:
        raise la.LayoutError("echo_mismatch")
    new_by_id = {o["id"]: o for o in plan["changed"]}
    gone = set(plan["deleted"])

    def patch(target: dict) -> None:
        objs = target.get("objects") or []
        kept = [
            new_by_id.get(o.get("id"), o)
            for o in objs
            if not (isinstance(o, dict) and o.get("id") in gone)
        ]
        have = {o.get("id") for o in objs if isinstance(o, dict)}
        kept += [
            o for oid, o in new_by_id.items() if oid not in have
        ]  # 第 3 期：几何操作新长出来的对象
        if plan[
            "reordered"
        ]:  # 层级 / 编组挪了顺序：按方案里的顺序重排（同一份修订号，id 集合一致）
            rank = {oid: n for n, oid in enumerate(plan["order"])}
            kept.sort(
                key=lambda o: rank.get(o.get("id") if isinstance(o, dict) else None, len(rank))
            )
        target["objects"] = kept
        if plan.get(
            "style_tokens_changed"
        ):  # `set_tokens`：画布级样式变量一起写（没有改动的值 = 去掉字段）
            if plan["style_tokens"]:
                target["styleTokens"] = plan["style_tokens"]
            else:
                target.pop("styleTokens", None)
        # #2244：拆组 / 删除后成员不足的布局组约束（与前端同一规则）
        if plan["layout_groups_dropped"]:
            if plan["layout_groups"]:
                target["layoutGroups"] = plan["layout_groups"]
            else:
                target.pop("layoutGroups", None)

    after, token = la.write_canvas(project, name, lay, canvas.get("id"), patch, before_write)
    if prousage.has_paid_mechanism(ops, mechanism.RETIRED_KINDS):
        prousage.note("mechanism_diagram", ok=True, seconds=time.monotonic() - t0, project=project)
    return {
        "written": True,
        "revision": after,
        "changed": sorted(new_by_id),
        "deleted": sorted(gone),
        "undo_token": token,
        "plan": plan,
    }


def preview_edit(canvas: dict, plan: dict, panel_pdfs: dict[str, str]) -> dict | None:
    """改后的那一块局部图：画布换成方案里改后的全部对象（层级照方案），框住动到的对象改前与改后的位置
    （删掉的按删前的位置）。与 0208 的局部图同一条真合成；画不出来回 None。"""
    before = {o.get("id"): o for o in canvas.get("objects") or [] if isinstance(o, dict)}
    changed = plan.get("changed") or []
    ids = [o.get("id") for o in changed] + list(plan.get("deleted") or [])
    # 框按**看得见的**外接框（旋转过的绕中心转出来，照对齐用的 `_vb`）：只拿 x / y / w / h 会把转成竖的长箭头两头裁掉（Codex #2254）
    focus = [
        dict(zip(("x", "y", "w", "h"), _vb(o)))
        for o in [*changed, *(before.get(i) for i in ids)]
        if isinstance(o, dict) and all(agentobjects._is_num(o.get(k)) for k in ("x", "y", "w", "h"))  # noqa: SLF001
    ]
    if not focus:
        return None
    after = {**canvas, "objects": plan.get("objects") or []}
    return la.preview(after, [], panel_pdfs, focus=focus)
