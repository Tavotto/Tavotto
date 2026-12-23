"""示意图框（ADR 0220）：解析 `frame` 条目、把免费条目归进框、命名分组、铸对象。全部免费，不判权益、不调闭源组件。

预制图元（`glyph`：膜、受体、细胞器……）、现写配方与通路图 `graph` 已撤掉（维护者 2026-12-22：不做图元，见 ADR 0220 的修订）：
示意图用原生的形状、箭头、文字画。收到这两种条目一律按 `bad_item` 拒并说清改用什么，不静默丢。
**旧文档里已有的图元对象**就是带 `glyph` 字段的普通路径：照常显示、编辑、导出，字段原样保留。
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from typing import Callable

from . import (
    agentobjects,
    mechgroup,
    vectorgeom,
    vectorscene,
)

#: 由本模块处理的条目种类；`RETIRED_KINDS` 是撤掉的，认得出来才能把话说清楚
KINDS = ("frame",)
RETIRED_KINDS = ("glyph", "graph")
MAX_FRAMES = 1
FRAME_STROKE_PT = 0.75
FRAME_COLOR = "#8a8780"
_FRAME_KEYS = {"kind", "name", "title", "at_mm", "size_mm", "fill", "color", "strokePt"}
#: `vectoredit.OPS_DOC` 的 `add` 接在 `vectorscene.ITEMS_DOC` 后面的那一段（机理图条目词汇的**唯一**说明）。免费用户的工具说明里也有它，
#: 调用回结构化 `pro_required`。位置用画布毫米（`at_mm`，框内条目也是画布毫米，没有「局部坐标」概念）。
ITEMS_DOC = (
    "示意图框：frame {name, title?, at_mm: [x, y], size_mm: [w, h], fill?}（一个带名字的组 + 一个外框形状；一个 add 最多一个）；"
    "示意图里的东西（细胞、分子、器件、仪器……）用 curve、shape、arrow、text、connector 这些原生条目拼，没有预制图元。"
    "同一个 add 里的箭头 / 文字 / 形状可以用 `item` 锚点贴到示意图框或别的条目上（{anchor: {item: {name: 条目的 name, point: nw|n|ne|w|center|e|sw|s|se}}, offset_mm?}）；"
    "文字不能压在别的对象上，要贴着放；含示意图框的 add 最多 80 条（其余 12 条）。"
    "箭头 / 文字 / 形状 / 曲线 / 括号 / 外框可带 frame（框的 name）/ block（框下的结构块名）进同一个示意图框；位置全锚在框或框内条目上的，frame 可省，自动归入（frame: null = 不归）。"
    "名字由引擎按「角色 + 身份」生成并固化，同批重名自动加序号；落地后过可编辑性核对，不过整批不落地（not_editable）。"
)

#: 收到撤掉的条目种类时回的话（`bad_item` 的 field，原样念给模型）
RETIRED_HINT = "没有预制图元，请用 shape / arrow / text 条目拼"


class MechanismError(Exception):
    """条目写法不对（`code` 恒为 `bad_item`，`field` 指到哪个条目）。"""

    def __init__(self, code: str, field: str | None = None) -> None:
        super().__init__(code if field is None else f"{code}: {field}")
        self.code, self.field = code, field


#: 框线对象 id 的后缀（`名__box`）；框的条目名不许以它结尾，免得对象 id 撞车
RESERVED_SUFFIX = "__box"


def is_mechanism_item(it: object) -> bool:
    return isinstance(it, dict) and it.get("kind") in KINDS


def _finite(*vals: object) -> bool:
    return all(
        isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in vals
    )


def _pair(v: object, positive: bool = False) -> list[float] | None:
    if not (isinstance(v, (list, tuple)) and len(v) == 2 and _finite(*v)):
        return None
    out = [float(v[0]), float(v[1])]
    lim = agentobjects.table()["budgets"]["max_coord_mm"]
    if positive and not (all(x > 0 for x in out) and all(x <= lim for x in out)):
        return None
    if not positive and not all(abs(x) <= lim for x in out):
        return None
    return out


# ------------------------------------------------------------------ 编排
@dataclass
class Prepared:
    """`prepare` 的结果：交给 0208 求解器的免费条目、本模块造好的对象（名字链形态的 `groupPath`，由 `agentobjects` 铸 id）、
    免费条目要进哪个框 / 块。"""

    free_items: list
    objects: list = field(default_factory=list)
    free_groups: dict = field(default_factory=dict)  # 条目名 → [组名, …]
    has_frame: bool = False
    echo: list = field(default_factory=list)
    names: mechgroup.Names = field(default_factory=mechgroup.Names)
    frame_group: str | None = None
    frame_overrides: dict | None = None  # 要写到外框线上的 `styleTokens`
    style_extra: dict = field(
        default_factory=dict
    )  # 局部 id → 校验之后才挂的额外字段（`styleTokens`）
    anchor_ids: dict = field(
        default_factory=dict
    )  # 条目名 → 它落成的对象局部 id（框）：免费条目的 `item` 锚点按它查，不靠名字后缀
    auto_members: list = field(
        default_factory=list
    )  # 没写 `frame`、按锚点自动归入本批示意图框的免费条目名（已并进 `free_groups`）
    canvas_members: dict = field(
        default_factory=dict
    )  # 条目名 → 画布上已有的示意图外框线对象：锚点全落在那个框里的条目按它归组（跨批；组 id 沿用画布上的）
    auto_echo: list = field(
        default_factory=list
    )  # 自动归框的复述行（「N 个条目按锚点归入示意图框「…」」）

    @property
    def member_locals(self) -> set[str]:
        """机理图成员的局部 id：框线、放进框里的免费条目（可编辑性核对只作用于它们）。"""
        return {o["id"] for o in self.objects} | set(self.free_groups) | set(self.canvas_members)

    @property
    def active(self) -> bool:
        return bool(self.objects or self.free_groups or self.has_frame or self.canvas_members)


@dataclass
class AutoMembership:
    """`infer_membership` 的结果：同批归框的条目名（已在返回的条目里写上 `frame`）与跨批归框的条目名 → 画布上的外框线对象。"""

    names: list = field(default_factory=list)
    canvas: dict = field(default_factory=dict)


def _opted_out(it: dict) -> bool:
    """`frame: null`（且没写 `block`）= Agent 明确说这个条目不归示意图框：不自动归框，也不当作点名了框。"""
    return "frame" in it and it["frame"] is None and "block" not in it


def _base_name(name: str, repeats: set[str]) -> str:
    """`颗粒 3`（批量重复里的第 3 个）→ `颗粒`；别的名字原样。"""
    head, _, k = name.rpartition(" ")
    return head if head in repeats and k.isdigit() else name


def _item_refs(it: dict) -> list[tuple] | None:
    """条目所有位置锚点（`at` / `from` / `to` / `between`，`box` 的 `fit`）指到的 `(item 名, 方位点, 偏移)`，按出现顺序（`fit` 没有方位点 / 偏移，给 None）；
    有任何一个位置不是 `item` 锚点（子图 / 图内元素 / 数据点 / 写坏了）或根本没有位置 = None（这样的条目不自动归框）。"""
    refs: list[tuple] = []

    def one(spec: object, pos: object = None) -> bool:
        if isinstance(spec, dict) and set(spec) == {"item"} and isinstance(spec["item"], dict):
            name = spec["item"].get("name")
            if isinstance(name, str) and name:
                if pos is None:
                    refs.append((name, None, None))
                else:
                    off = pos.get("offset_mm") if isinstance(pos, dict) else None
                    refs.append((name, spec["item"].get("point", "center"), off))
                return True
        return False

    poses = [it[k] for k in ("at", "from", "to") if k in it]
    if "between" in it:
        if not isinstance(it["between"], list):
            return None
        poses += it["between"]
    for pos in poses:
        anchor = pos.get("anchor") if isinstance(pos, dict) else None
        if not one(anchor, pos):
            return None
    rep = it.get("repeat")
    if isinstance(rep, dict) and isinstance(rep.get("along"), str):  # 沿着谁排，就跟着谁归框
        refs.append((rep["along"], None, None))
    if "fit" in it:
        if not isinstance(it["fit"], list):
            return None
        for target in it["fit"]:
            if not one(target):
                return None
    return refs or None


#: 落点判框内的容差（毫米）
_INSIDE_TOL_MM = 0.5


def _lands_inside(ref: tuple, target_box: tuple | None, rect: tuple | None) -> bool:
    """直接锚在框（或画布上框内对象）上的位置：「方位点 + offset_mm」算出的落点在框矩形里（容差 0.5 mm）。
    没有方位点（`box` 的 `fit`）、偏移写坏了、几何未知 = 不拦（保持按锚点判）。"""
    _name, point, off = ref
    if point is None or target_box is None or rect is None:
        return True
    try:
        px, py = vectorscene._box_point(target_box, point, None)  # noqa: SLF001
        dx, dy = (float(off[0]), float(off[1])) if isinstance(off, (list, tuple)) else (0.0, 0.0)
    except (vectorscene.SceneError, TypeError, ValueError, IndexError):
        return True
    x, y, w, h = rect
    t = _INSIDE_TOL_MM
    return x - t <= px + dx <= x + w + t and y - t <= py + dy <= y + h + t


def _canvas_frame_title(outline: dict) -> str:
    """画布上框的标题：外框线所在最内层组的名字去掉「示意图 · 」这样的角色词前缀（认不出前缀就整个名字）。"""
    chain = agentobjects._group_path_of(outline)  # noqa: SLF001
    gname = str((outline.get("groupNames") or {}).get(chain[-1] if chain else "", "") or "")
    for loc in ("zh", "en"):
        prefix = mechgroup.name_for("frame", None, loc) + mechgroup.vocabulary()["separator"]
        if gname.startswith(prefix) and len(gname) > len(prefix):
            return gname[len(prefix) :]
    return gname or str(outline.get("name") or "")


def canvas_group_fields(outline: dict, own: dict | None = None) -> dict:
    """进了画布上已有的框，新对象带的组字段：沿用外框线自己的组链与组名（不新铸组）。
    `own` = 新对象：它自己已经在一个组里（批量重复）时，那个组接在外框线的组下面。"""
    chain = [g for g in agentobjects._group_path_of(outline)]  # noqa: SLF001
    names = copy.deepcopy(outline.get("groupNames") or {})
    if own and own.get("groupId"):
        chain.append(own["groupId"])
        names.update(own.get("groupNames") or {})
        return {"groupId": chain[-1], "groupPath": chain, "groupNames": names}
    out: dict = {}
    if outline.get("groupId"):
        out["groupId"] = outline["groupId"]
    if outline.get("groupPath"):
        out["groupPath"] = list(outline["groupPath"])
    if names:
        out["groupNames"] = names
    return out


def infer_membership(
    items: list,
    canvas_frame_of: Callable[[str], dict | None] | None = None,
    canvas_box_of: Callable[[str], tuple | None] | None = None,
) -> tuple[list, AutoMembership]:
    """没写 `frame` / `block` 的免费条目，位置锚点**全部**是 `item` 锚点、且全都落在示意图框里，就当作写了 `frame`。

    - 本批有框：锚点全落在框本身、已归入框的本批条目上 → 返回的条目里补上 `frame: <框名>`。
      条目按声明顺序引用（求解器也只认先声明的），一遍就够；递归闭包自然成立（归入的条目马上算框的成员）。
    - 本批没有框：`canvas_frame_of(名字)` 认画布上已有的对象（显示名 / 组名）属于哪个示意图框（外框线对象），
      锚点全落在同一个框里（或已按此归入的本批条目上）→ 记进 `AutoMembership.canvas`，由调用方沿用那个框的组。
    - 任何一个锚点落在别处（子图 / 图内元素 / 数据点 / 框外的画布对象或本批条目）= 不归，行为与不推断时完全一样。
    - 几何：直接锚在框上（跨批：画布上框内对象上）的位置，落点（方位点 + `offset_mm`）要在框矩形内（容差 0.5 mm），
      否则不归——锚在框边外的图例 / 说明自然不归；锚在已归入的本批条目上的沿用它的归属，不重算。
    显式写了 `frame` / `block` 的不碰。"""
    auto = AutoMembership()
    frames = [it for it in items if isinstance(it, dict) and it.get("kind") == "frame"]
    fname = frames[0].get("name") if frames else None
    if frames and not (isinstance(fname, str) and fname):
        return items, auto
    if not frames and canvas_frame_of is None:
        return items, auto
    frect = None
    if frames:
        at, size = _pair(frames[0].get("at_mm")), _pair(frames[0].get("size_mm"), positive=True)
        frect = (at[0], at[1], size[0], size[1]) if at and size else None
    member: set[str] = {fname} if frames else set()  # 同批：框和已归入框的条目名
    where: dict[str, dict] = {}  # 跨批：已归入某个画布框的本批条目名 → 外框线
    declared: set[str] = set()  # 已声明的本批条目名（同名时本批优先于画布）
    out = list(items)
    repeats = {
        str(it.get("name")) for it in items if isinstance(it, dict) and it.get("repeat") is not None
    }
    for n, it in enumerate(items):
        if not isinstance(it, dict):
            continue
        name = it.get("name")
        if is_mechanism_item(it):
            if isinstance(name, str):
                declared.add(name)
            continue
        if frames and isinstance(name, str) and it.get("frame") == fname:
            member.add(
                name
            )  # 显式归框的免费条目也是成员：锚在它上面的条目跟着归（几何以显式归属为准）
        refs = None if ("frame" in it or "block" in it) else _item_refs(it)
        refs = [(_base_name(r[0], repeats), *r[1:]) for r in refs] if refs else refs
        if isinstance(name, str) and refs:
            if frames:
                if all(
                    r[0] in member and (r[0] != fname or _lands_inside(r, frect, frect))
                    for r in refs
                ):
                    out[n] = {**it, "frame": fname}
                    member.add(name)
                    auto.names.append(name)
            else:
                found = []
                for ref in refs:
                    r = ref[0]
                    if r in where:
                        found.append(where[r])
                    elif r in declared:
                        found = []
                        break
                    else:
                        o = canvas_frame_of(r)  # type: ignore[misc]
                        rect = vectorgeom.rotated_box(o) if o is not None else None
                        box = canvas_box_of(r) if canvas_box_of else None
                        if o is None or not _lands_inside(ref, box, rect):
                            found = []
                            break
                        found.append(o)
                if found and len({str(o.get("id")) for o in found}) == 1:
                    where[name] = auto.canvas[name] = found[0]
        if isinstance(name, str):
            declared.add(name)
    return out, auto


def prepare(
    items: list,
    *,
    locale: str = "zh",
    frame_overrides: dict | None = None,
    canvas_frame_of: Callable[[str], dict | None] | None = None,
    canvas_box_of: Callable[[str], tuple | None] | None = None,
    auto: AutoMembership | None = None,
) -> Prepared:
    """把一批 `add` 条目里的 `frame` 拆出来处理，其余原样还给 0208 求解器。
    没写 `frame` 的免费条目按锚点自动归框（`infer_membership`；调用方已经推断过就传 `auto`，这里不再算第二遍）。"""
    if auto is None:
        items, auto = infer_membership(items, canvas_frame_of, canvas_box_of)
    for it in items:
        if isinstance(it, dict) and it.get("kind") in RETIRED_KINDS:
            raise MechanismError("bad_item", f"{it.get('name')}: {RETIRED_HINT}")
    frames = [it for it in items if is_mechanism_item(it)]
    stray = [
        it
        for it in items
        if not is_mechanism_item(it)
        and isinstance(it, dict)
        and ("block" in it or ("frame" in it and not _opted_out(it)))
    ]
    if not frames:
        if stray:
            raise MechanismError("bad_item", str(stray[0].get("name")))  # 点名了框，却没有框
        bare = Prepared(
            free_items=[
                {k: v for k, v in it.items() if k != "frame"}
                if isinstance(it, dict) and _opted_out(it)
                else it
                for it in items
            ],
            canvas_members=dict(auto.canvas),
        )
        _auto_echo(bare, auto, None)
        return bare
    out = Prepared(free_items=[])
    #: 示意图框级样式变量（ADR 0223 §5.3）：框级覆盖存在外框线对象的 `styleTokens` 上
    out.frame_overrides = frame_overrides
    loc = mechgroup.locale_of(locale)
    if len(frames) > MAX_FRAMES:
        raise MechanismError("bad_item", "items")
    n = frames[0].get("name")
    if not isinstance(n, str) or not n:
        raise MechanismError("bad_item", str(n))
    if n.endswith(RESERVED_SUFFIX):  # 框线对象的 id 用这个后缀，条目名不许撞
        raise MechanismError("bad_item", f"{n}: name may not end with {RESERVED_SUFFIX}")
    frame_group: str | None = None
    frame_name: str | None = None
    if frames:
        fr = frames[0]
        name = fr["name"]
        if set(fr) - _FRAME_KEYS:
            raise MechanismError("bad_item", name)
        title, at, size = (
            fr.get("title"),
            _pair(fr.get("at_mm")),
            _pair(fr.get("size_mm"), positive=True),
        )
        if (title is not None and not isinstance(title, str)) or at is None or size is None:
            raise MechanismError("bad_item", name)
        fill = fr.get("fill")
        if fill is not None and not isinstance(fill, str):
            raise MechanismError("bad_item", name)
        for key, ok in (
            ("color", isinstance(fr.get("color"), str)),
            ("strokePt", _finite(fr.get("strokePt")) and not isinstance(fr.get("strokePt"), bool)),
        ):
            if key in fr and not ok:
                raise MechanismError("bad_item", name)
        frame_name = name
        # 组名有长度上限：标题长了只截组名，不让框里的每个条目都过不了校验
        most = agentobjects.table()["budgets"]["max_local_id_chars"]
        frame_group = mechgroup.name_for("frame", title or name, loc)[:most].strip()
        out.has_frame = True
        out.anchor_ids[name] = f"{name}__box"
        out.objects.append(
            {
                "id": f"{name}__box",
                "type": "shape",
                "shape": "rect",
                "x": at[0],
                "y": at[1],
                "w": size[0],
                "h": size[1],
                "strokePt": fr.get("strokePt", FRAME_STROKE_PT),
                "color": fr.get("color", FRAME_COLOR),
                "fill": fill,
                "name": out.names.unique(mechgroup.name_for("frame_box", title or name, loc)),
                "groupPath": [frame_group],
            }
        )
        #: 外框线的持久化身份：`frameBox` 标记（改名后仍认得出是示意图框）+ 框级样式变量覆盖（有就带）。校验之后才挂（字段表里没有它们）
        out.style_extra[f"{name}__box"] = {
            "frameBox": True,
            **({"styleTokens": copy.deepcopy(frame_overrides)} if frame_overrides else {}),
        }
        out.echo.append(
            f"示意图框「{title or name}」{size[0]:g}×{size[1]:g} mm，在 ({at[0]:g}, {at[1]:g})"
        )
    for it in items:
        if is_mechanism_item(it):
            continue
        ref = it.get("frame") if isinstance(it, dict) else None
        block = it.get("block") if isinstance(it, dict) else None
        if isinstance(it, dict) and _opted_out(
            it
        ):  # `frame: null`：明确不归框（框边上的图例 / 说明）
            out.free_items.append({k: v for k, v in it.items() if k != "frame"})
        elif isinstance(it, dict) and ("frame" in it or "block" in it):
            # 一层组写名字；整图流程自己排好的几层组写成列表（外 → 内）
            inner = block if isinstance(block, list) else [block] if block else []
            if (
                ref != frame_name
                or frame_group is None
                or not all(isinstance(g, str) and g for g in inner)
            ):
                raise MechanismError("bad_item", str(it.get("name")))
            clean = {k: v for k, v in it.items() if k not in ("frame", "block")}
            out.free_items.append(clean)
            out.free_groups[str(it.get("name"))] = [frame_group, *inner]
        else:
            out.free_items.append(it)
    out.frame_group = frame_group
    out.auto_members = list(auto.names)
    _auto_echo(out, auto, (frames[0].get("title") or frame_name) if frames else None)
    return out


def _auto_echo(prep: Prepared, auto: AutoMembership, title: str | None) -> None:
    """复述「N 个条目按锚点归入示意图框「…」」（Agent 没写 `frame` 而被归框的条目；同批一行，跨批按画布上的框各一行）。"""
    if auto.names and title is not None:
        prep.auto_echo.append(f"{len(auto.names)} 个条目按锚点归入示意图框「{title}」")
    by_frame: dict[str, list] = {}
    for _name, o in auto.canvas.items():
        by_frame.setdefault(str(o.get("id")), []).append(o)
    for objs in by_frame.values():
        prep.auto_echo.append(
            f"{len(objs)} 个条目按锚点归入示意图框「{_canvas_frame_title(objs[0])}」"
        )


def anchor_boxes(prep: Prepared) -> dict:
    """示意图框落位后的外接框 `{条目名: (x, y, w, h)}`：同一批的免费条目（箭头、文字、形状）用 `item` 锚点贴上去。
    按 `prep.anchor_ids`（条目名 → 对象局部 id）的显式映射查，不靠对象 id 的名字后缀。
    """
    by_id = {o.get("id"): o for o in prep.objects if isinstance(o, dict)}
    out = {}
    for name, oid in prep.anchor_ids.items():
        o = by_id.get(oid)
        if o is None:
            continue
        x, y, w, h = vectorgeom.rotated_box(o)
        out[name] = (x, y, w, h)
    return out


def spread_repeats(prep: Prepared, member_of: dict[str, str]) -> None:
    """批量重复的条目落成很多个对象：每个成员跟着条目进同一个框 / 块（条目自己没有对象）。"""
    for local, name in member_of.items():
        if name in prep.free_groups:
            prep.free_groups[local] = list(prep.free_groups[name])
        if name in prep.canvas_members:
            prep.canvas_members[local] = prep.canvas_members[name]


def place_free_groups(prep: Prepared, free_objects: list[dict], locale: str = "zh") -> list[dict]:
    """免费条目求解出来的对象按条目名进框 / 块（名字链形态的 `groupPath`，之后和框线一起交给 `agentobjects` 铸 id）；
    进了框而没有名字的，按「角色 + 身份」补名字（文字用它的内容，其余用条目名；同批重名加序号）。"""
    loc = mechgroup.locale_of(locale)
    out = []
    for o in free_objects:
        chain = prep.free_groups.get(o.get("id"))
        if not chain and o.get("id") not in prep.canvas_members:
            out.append(o)
            continue
        new = dict(o)  # 画布上的框：组沿用，铸 id 之后再挂
        # 批量重复自带一个组：接在框 / 块下面，组名照对象的命名规矩
        own = [mechgroup.name_for(str(o.get("type")), g, loc) for g in o.get("groupPath") or []]
        if chain or own:
            new["groupPath"] = [*(chain or []), *(g for g in own if g not in (chain or []))]
        if not (isinstance(o.get("name"), str) and o["name"].strip()):
            ident = (
                str(o.get("text"))[:24]
                if o.get("type") == "text" and o.get("text")
                else str(o.get("id"))
            )
            new["name"] = prep.names.unique(mechgroup.name_for(str(o.get("type")), ident, loc))
        out.append(new)
    return out


def finish(prep: Prepared, checked: dict) -> dict:
    """`agentobjects.validate_new_objects` 之后：把字段表之外的字段（`frameBox`、框级 `styleTokens`）写到铸好 id 的对象上。
    返回 `{局部 id: 对象}`（调用方再换成最终 id）。"""
    by_local = {}
    inv = {real: local for local, real in checked["id_map"].items()}
    for o in checked["objects"]:
        local = inv.get(o["id"], o["id"])
        new = copy.deepcopy(o)
        if local in prep.style_extra:
            new.update(copy.deepcopy(prep.style_extra[local]))
        by_local[local] = new
    return by_local


def catalog_view(_family: object = None, search: object = None) -> dict:
    """旧插件的 `tavotto_mechanism_catalog` 还会来问（新插件没有这个工具）：回结构化的「没有图元」，不让它误报成「请升级 Tavotto」。"""
    return {"ok": False, "code": "retired", "message": f"{RETIRED_HINT}。", "kinds": []}
