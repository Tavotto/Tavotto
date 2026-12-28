"""插件侧「直接排」（ADR 0235 第 4 期）：把排版意图交给一键排版的求解（高级版 `quick-layout`），并把方案写进排版文件。

**与桌面是同一份规矩的两份实现（严格同源对）**：`apply_plan_to_canvas` ↔ 前端 `quickLayoutActions.applyPlanToDoc` /
`landPanelResult`（图的落位、旧序号标签的换新、离开布局组、页面跟着内容），共用黄金向量
`tests/golden/layout_arrange_apply_vectors.json`。两侧唯一**有意不同**的是：桌面还要注销「样式写的」登记
（`style.owned`，文档级、不在画布里）与写网格记忆（`quickLayout`，同样不在 `objects` 里）；插件写的是单张画布，这两样留给桌面
打开后自己核对（网格记忆按图的位置核，挪过就自动失效）。

写入与撤销复用 `layoutannotate`（`write_canvas` / `undo`）：先复述（`echo` + `echo_digest`）、带着摘要才写、基线修订号不对不写；
桌面那边靠 `agent_additions` + 前端 `agentMerge` 三方合并（位置字段被桌面碰过的就不并）。
本模块不起 worker、不判授权（`quicklayout.plan` 自己判），出图由调用方给的 `render_for` 提供。
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import random
import re
import string
from collections.abc import Callable

from . import (
    brand,
    doclock,
    layoutannotate as la,
    layoutdigest,
    layoutintent,
    preflight,
    profiles as profiles_mod,
    profilestore,
    quicklayout,
)

LOG = logging.getLogger(__name__)

#: 外扩多少 mm 内的旧序号标签算「这张图的」（与前端 `applyPlanToDoc` 同一个数）
LABEL_NEAR_MM = quicklayout.LABEL_NEAR_MM
#: 方案复述里最多列多少行（体积）
MAX_ECHO_LINES = 12
_SUB_LABEL = re.compile(r"^\([a-z]\)$", re.IGNORECASE)
_ALPHABET = string.ascii_lowercase + string.digits


class ArrangeApplyError(Exception):
    """方案作废。`code`：`not_licensed` / `unavailable` / `too_few` / `invalid_plan` / `not_converged` / `render_failed` /
    `pro_outdated` / `bad_intent` / `no_figures`（`quicklayout.QuickLayoutError` 的码原样带出）。"""

    def __init__(self, code: str, detail: str = "", why: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        #: 同一个码下的具体原因（`quicklayout.QuickLayoutError.why`：目前只有 `legend_overlap`）
        self.why = why


FEATURE = quicklayout.FEATURE

#: 失败码 → 给 Agent 的一句话（稳定码在 `BridgeError.code` 里：`arrange_<码>`）
FAILURE_TEXT = {
    "unavailable": f"{brand.PRO_NAME}组件此刻不可用（没安装或起不来），这次没排；稍后再试，或让用户在 {brand.PRODUCT_NAME} 里更新{brand.PRO_NAME}。",
    "too_few": "能参与排版的图不足两张（位图、旋转 / 翻转、冻结的图和没有脚本的图只当固定盒子）。",
    "invalid_plan": "求解器给的方案没通过核对，整份作废、没写。",
    "not_converged": "这几张图没能排出一个稳妥的版面，没写；可以减少张数或先统一各图的尺寸再试。",
    "render_failed": "有图渲染失败，没写。",
    "pro_outdated": f"已安装的{brand.PRO_NAME}组件太旧，不认这条命令；请用户更新{brand.PRO_NAME}。",
    "bad_intent": "意图没通过核对（order / compare / emphasis 必须引用范围内的短号，每张图恰好一次），整份没用；改正后重出方案。",
    "figure_obstacle": "有图里放不开的元素，没写。",
    "page_too_small": "页面放不下这几张图，没写。",
}


def failure_text(code: str, why: str = "") -> str:
    if code == "not_converged" and why == "legend_overlap":
        return "有图的图例压住了数据或刻度，自动挪位后仍有重叠，没写；可以先缩短图例文字或调整图例再试。"
    return FAILURE_TEXT.get(code, "这次没能直接排，没写。")


def pro_required_result(locale: str | None = "zh") -> dict:
    """未授权时的结构化结果（**不是错误**、一个字没写）：工具层 `_pro_required` 原样转给 Agent。"""
    return {
        "ok": False,
        "code": "pro_required",
        "feature": FEATURE,
        "message": (
            f"Direct arranging is a {brand.PRO_NAME} feature; layout suggestions, per-figure edits and reading the layout digest remain free."
            if locale == "en"
            else f"直接排版是{brand.PRO_NAME}功能；排版建议、逐图修改和读排版摘要仍然免费。"
        ),
        "learn_more": {
            "label": f"了解{brand.PRO_NAME}" if locale != "en" else f"Learn about {brand.PRO_NAME}",
            "url": brand.premium_page_url(locale),
        },
    }


# ------------------------------------------------------------------ 与前端同源的纯函数


def is_sub_label(obj: object) -> bool:
    """画布文字是不是「(a)」形的序号标签（`stylePresets.isSubLabel`）。"""
    return (
        isinstance(obj, dict)
        and obj.get("type") == "text"
        and isinstance(obj.get("text"), str)
        and _SUB_LABEL.match(obj["text"].strip()) is not None
    )


def visible_box(crop: dict | None, b: list[float]) -> list[float]:
    """整图框 → 页面上的可见框（被裁剪的图按 crop 取一块；没裁剪原样）。"""
    if not crop:
        return list(b)
    x, y, w, h = b
    return [x + crop["x"] * w, y + crop["y"] * h, w * crop["w"], h * crop["h"]]


def full_from_visible(crop: dict | None, b: list[float]) -> list[float]:
    """页面上的可见框 → 整图框（`visible_box` 的逆）。"""
    if not crop:
        return list(b)
    x, y, vw, vh = b
    w = vw / crop["w"]
    h = vh / crop["h"]
    return [x - crop["x"] * w, y - crop["y"] * h, w, h]


def _box_of(o: dict) -> list[float]:
    return [float(o.get("x", 0)), float(o.get("y", 0)), float(o.get("w", 0)), float(o.get("h", 0))]


def _effective(overrides: list, gid: str, prop: str) -> dict | None:
    """生效的那条 override（重复时是最后一条）。"""
    for o in reversed(overrides):
        if isinstance(o, dict) and o.get("gid") == gid and o.get("prop") == prop:
            return o
    return None


def land_panel_result(obj: dict, patches: list, box: list[float]) -> None:
    """一张图的方案结果落进对象：全量覆盖 + 整图框（mm）；页面上落可见框（`landPanelResult`，不含 `releaseOwned`）。"""
    nxt = [dict(p) for p in patches]
    obj["overrides"] = nxt
    x, y, w, h = visible_box(obj.get("crop"), list(box))
    crop = obj.get("crop")
    full_w = w / crop["w"] if crop else w
    full_h = h / crop["h"] if crop else h
    size = (_effective(nxt, "figure", "size_mm") or {}).get("value")
    sw, sh = (size[0], size[1]) if isinstance(size, list) and len(size) >= 2 else (None, None)
    obj["x"], obj["y"] = x, y
    native_w, native_h = obj.get("nativeW") or 0, obj.get("nativeH") or 0
    if (
        native_w > 0
        and native_h > 0
        and isinstance(sw, (int, float))
        and isinstance(sh, (int, float))
        and not isinstance(sw, bool)
        and not isinstance(sh, bool)
        and sw > 0
        and sh > 0
    ):
        obj["w"] = (full_w * native_w / sw) * (crop["w"] if crop else 1)
        obj["h"] = (full_h * native_h / sh) * (crop["h"] if crop else 1)
    else:
        obj["w"], obj["h"] = w, h


def new_id(prefix: str, taken: set[str]) -> str:
    """`{prefix}_{8 位小写字母数字}`（与前端 `newId` 同形），不与 `taken` 撞。"""
    while True:
        cand = f"{prefix}_" + "".join(random.choice(_ALPHABET) for _ in range(8))  # noqa: S311
        if cand not in taken:
            taken.add(cand)
            return cand


#: 画布文字的默认族（前端 `CANVAS_TEXT_DEFAULT_FAMILY`）：规范只收衬线时，序号标签不写 `fontFamily`，跟这一族
CANVAS_TEXT_DEFAULT_FAMILY = "serif"


def _spec_of_binding(binding: object, fallback_id: str | None = None) -> dict:
    """画布上的出版规范绑定 → 实际生效的规范（前端 `specBinding.resolveDocumentSpec` 的同序实现，预检同一份）。

    快照（没选「跟着全局走」）> 全局现值（内置 + 用户自建，`profilestore.resolve_spec`）> 选了跟随但全局没了时的快照 >
    默认内置规范。期刊覆盖一律经 `profiles.merge_journal`（唯一合并实现）。"""
    b = binding if isinstance(binding, dict) else {}
    pid = b.get("id") if isinstance(b.get("id"), str) and b.get("id") else None
    journal = b.get("journal") if isinstance(b.get("journal"), dict) else None
    snapshot = b.get("snapshot") if isinstance(b.get("snapshot"), dict) else None

    def from_snapshot() -> dict:
        return profiles_mod.merge_journal(snapshot, journal) if journal else snapshot  # type: ignore[arg-type]

    if snapshot is not None and b.get("follow") is not True:
        return from_snapshot()
    if pid:
        try:
            return profilestore.resolve_spec(pid, journal)
        except (profilestore.ProfileStoreError, profiles_mod.ProfileError):
            pass
    if snapshot is not None:
        return from_snapshot()
    try:
        return profiles_mod.load(pid if pid in _builtin_ids() else fallback_id, journal)
    except profiles_mod.ProfileError:
        return profiles_mod.load()


def check_spec_of_binding(binding: object) -> dict:
    """画布的**检查依据**（前端 `specBinding.resolveCheckSpec` 同序）：同一套绑定解析，只有回退是通用可读性。"""
    b = binding if isinstance(binding, dict) else {}
    check = profiles_mod.check_profile_id()
    if not b.get("id") and not isinstance(b.get("snapshot"), dict):
        journal = b.get("journal") if isinstance(b.get("journal"), dict) else None
        try:
            return profiles_mod.load(check, journal)
        except profiles_mod.ProfileError:
            return profiles_mod.load(check)
    return _spec_of_binding(b, check)


def _builtin_ids() -> list[str]:
    try:
        return profiles_mod.all_profile_ids()
    except profiles_mod.ProfileError:
        return []


def sub_label_family(canvas: dict) -> dict:
    """序号标签的字体族取舍（前端 `actions.subLabelFamily`）：当前规范没限定拉丁字体、或收 `sans-serif` = 写无衬线；
    只收衬线 = 不写 `fontFamily`（跟文档默认族）；其余（都不收）= 仍写无衬线，留给预检提示。"""
    fam = _spec_of_binding(canvas.get("profile")).get("font_family") or {}
    accepted = {str(x).lower() for x in (fam.get("latin_accepted") or [])}
    if not accepted or "sans-serif" in accepted:
        return {"fontFamily": "sans-serif"}
    if CANVAS_TEXT_DEFAULT_FAMILY in accepted:
        return {}
    return {"fontFamily": "sans-serif"}


def make_sub_label(
    index: int,
    x: float,
    y: float,
    ident: str,
    family: dict | None = None,
    spec: dict | None = None,
) -> dict:
    """新的序号标签对象（`makeSubLabel`：画布文字默认值 + 无衬线；族跟当前规范，见 `sub_label_family`；
    大小写与粗体按期刊写法，期刊没写 = 小写加粗，见 `preflight.panel_label_writing`）。"""
    return {
        "id": ident,
        "type": "text",
        "text": preflight.panel_label_text(index, spec or {}),
        "x": x,
        "y": y,
        "w": 10,
        "h": 5,
        "sizePt": 10,
        "color": "#000000",
        "align": "left",
        **(family if family is not None else {"fontFamily": "sans-serif"}),
        "bold": preflight.panel_label_writing(spec or {})["bold"],
    }


def apply_plan_to_canvas(
    canvas: dict, res: dict, *, id_for: Callable[[set[str]], str] | None = None
) -> None:
    """把一份 `quicklayout.plan` 的成功结果写进一张画布（就地改；`applyPlanToDoc`）。

    顺序与前端一致：① 换掉这次拿到新标签的那几张图原范围里的旧序号标签；② 参与排版的图离开布局组（少于 2 个成员的组连同约束移除）；
    ③ 每张图落位；④ 新标签；⑤ 页面跟着内容收紧（至少包得住没参与排版的对象；不置 `userSized`）。"""
    objects: list = canvas.setdefault("objects", [])
    labelled = {lab["key"] for lab in res.get("labels") or []}
    before = [
        full_from_visible(o.get("crop"), _box_of(o))
        for o in objects
        if isinstance(o, dict) and o.get("type") == "panel" and o.get("id") in labelled
    ]

    placed = {p["key"] for p in res.get("panels") or []}
    others = [_box_of(o) for o in layoutdigest.figure_panels(canvas) if o.get("id") not in placed]

    def within(x: float, y: float, boxes: list, pad: float) -> bool:
        return any(
            bx - pad <= x <= bx + bw + pad and by - pad <= y <= by + bh + pad
            for bx, by, bw, bh in boxes
        )

    def near(x: float, y: float) -> bool:
        # 落在没参与排版的图里的序号是那张图的，不因为挨得近就换掉
        if within(x, y, others, 0) and not within(x, y, before, 0):
            return False
        return within(x, y, before, LABEL_NEAR_MM)

    objects[:] = [
        o
        for o in objects
        if not (is_sub_label(o) and near(float(o.get("x", 0)), float(o.get("y", 0))))
    ]
    moving = {p["key"] for p in res.get("panels") or []}
    groups = canvas.get("layoutGroups")
    gids: set[str] = set()
    if isinstance(groups, list):
        known = {g.get("id") for g in groups if isinstance(g, dict)}
        for o in objects:
            if o.get("id") in moving and o.get("groupId") and o["groupId"] in known:
                gids.add(o["groupId"])
                o.pop("groupId", None)
    if gids and isinstance(groups, list):
        dead = {
            g["id"]
            for g in groups
            if g.get("id") in gids and sum(1 for o in objects if o.get("groupId") == g["id"]) < 2
        }
        for o in objects:
            if o.get("groupId") in dead:
                o.pop("groupId", None)
        kept = [g for g in groups if g.get("id") not in dead]
        if kept:
            canvas["layoutGroups"] = kept
        else:
            canvas.pop("layoutGroups", None)
    for p in res.get("panels") or []:
        obj = next((o for o in objects if o.get("id") == p["key"]), None)
        if isinstance(obj, dict) and obj.get("type") == "panel":
            land_panel_result(obj, p["patches"], p["box"])
    taken = {str(o.get("id")) for o in objects if isinstance(o, dict)}
    make_id = id_for or (lambda t: new_id("t", t))
    family = sub_label_family(canvas) if res.get("labels") else None
    spec = _spec_of_binding(canvas.get("profile")) if res.get("labels") else None
    for i, lab in enumerate(res.get("labels") or []):
        objects.append(
            make_sub_label(lab.get("index", i), lab["x"], lab["y"], make_id(taken), family, spec)
        )
    page = canvas.setdefault("page", {})
    margin = page.get("margin") or 0
    need_w, need_h = float(res["page"]["w"]), float(res["page"]["h"])
    for o in objects:
        if o.get("id") in moving or o.get("hidden"):
            continue
        need_w = max(need_w, float(o.get("x", 0)) + float(o.get("w", 0)) + margin)
        need_h = max(need_h, float(o.get("y", 0)) + float(o.get("h", 0)) + margin)
    page["w"], page["h"] = need_w, need_h


# ------------------------------------------------------------------ 方案：意图 → 求解 → 落到画布副本


def solvable(panel: dict, scripted: bool) -> bool:
    """能不能参与求解（`resizable` + 锁定）：脚本出图、没旋转 / 翻转、不是位图、没锁；其余只当固定盒子。"""
    if panel.get("locked") or panel.get("fileKind") == "raster":
        return False
    if panel.get("rotation") in (90, 180, 270) or panel.get("flipH") or panel.get("flipV"):
        return False
    if panel.get("figureSnapshot") or panel.get("figureOrigin"):
        return False
    return bool(panel.get("fileId")) and scripted


def intent_by_id(intent: dict | None, refs: dict[str, str]) -> dict | None:
    """工具给的意图（面板用 `P1…` 短号）→ 核对 → 换成画布对象 id；不合规 `ArrangeApplyError("bad_intent")`（整份不用）。没给 = None。"""
    if not intent:
        return None
    clean, why = layoutintent.check(intent, list(refs))
    if clean is None:
        raise ArrangeApplyError("bad_intent", why or "")
    out = {
        "order": [refs[r] for r in clean.get("order") or []],
        "compare": [[refs[r] for r in g] for g in clean.get("compare") or []],
        "emphasis": refs[clean["emphasis"]] if clean.get("emphasis") else None,
        "rationale": clean.get("rationale"),
    }
    for k in ("span", "placement"):  # 主图的大小与方位（ADR 0235 2026-12-09 修订）：没说就不带
        if k in clean:
            out[k] = clean[k]
    return out


def _letters_in(panel: dict, render_for: Callable) -> list[int]:
    """不参与排版的图里脚本自带的序号；渲不了 = 当它没有，不为此拦下整次排版。"""
    try:
        got = render_for(panel)
        if got is None:
            return []
        resp = got[1](list(panel.get("overrides") or []))
        return quicklayout.own_letters(resp.get("manifest"))
    except Exception:  # noqa: BLE001 — 见上
        LOG.info("读不到固定图自带的序号", exc_info=True)
        return []


def solve(
    canvas: dict,
    scope: list[str],
    intent: dict | None,
    *,
    render_for: Callable[[dict], tuple[str, Callable[[list], dict]] | None],
    solver: Callable[[dict], dict] | None = None,
    pro_api: int | None = None,
    pro_caps: frozenset[str] | None = None,
) -> dict:
    """在画布副本上跑一次一键排版的求解，回 `quicklayout.plan` 的成功结果（只算不写）。

    `render_for(面板对象)` → `(rel_id, render)`，`render(patches)` 带这组覆盖渲一次并回 manifest；回 None = 这张图渲不了，当固定盒子。
    `intent`（已是对象 id）随请求带下去，由 `quicklayout.plan` 按组件版本走档 1 / 档 2。失败抛 `ArrangeApplyError`。"""
    if not quicklayout.licensed():  # 没有授权先拒：不为一个注定不写的方案起 worker
        raise ArrangeApplyError("not_licensed")
    in_scope = set(scope)
    panels, fixed, others = [], [], []
    for o in layoutdigest.figure_panels(canvas):
        if o.get("id") not in in_scope:
            others.append(o)
            continue
        got = render_for(o) if solvable(o, True) else None
        if got is None:
            fixed.append({"key": o["id"], "box": _box_of(o)})
            others.append(o)
            continue
        rel_id, render = got
        panels.append(
            quicklayout.Panel(
                key=o["id"],
                rel_id=rel_id,
                base=list(o.get("overrides") or []),
                box=full_from_visible(o.get("crop"), _box_of(o)),
                render=render,
            )
        )
    if len(panels) < 2:
        raise ArrangeApplyError("too_few")
    # 不参与排版的图（锁定、不在范围里）已经用掉的字母：只读它们，不改
    letters = [{"box": _box_of(o), "letters": _letters_in(o, render_for)} for o in others]
    texts = [
        {"text": o["text"], "x": float(o.get("x", 0)), "y": float(o.get("y", 0))}
        for o in canvas.get("objects") or []
        if is_sub_label(o) and not o.get("hidden")
    ]
    used = quicklayout.used_letters([list(p.box) for p in panels], letters, texts)
    pg = canvas.get("page") or {}
    try:
        return quicklayout.guarded(
            panels,
            lambda ps, caps: quicklayout.plan(
                ps,
                fixed,
                page={
                    "w": float(pg.get("w", 0)),
                    "h": float(pg.get("h", 0)),
                    "margin": pg.get("margin") or 0,
                },
                target="double",
                gap_mm=3.0,
                profile={"severity": {}},
                label_pt=10.0,
                fix_spec=False,
                canvas="keep",
                solver=solver,
                intent=intent,
                pro_api=pro_api,
                pro_caps=caps,
                taken=used,
            ),
            pro_caps,
        )
    except quicklayout.QuickLayoutError as exc:
        raise ArrangeApplyError(exc.code, str(exc), exc.why) from exc


#: 主图方位 → 复述里的说法（插件 Agent 读；界面那句在前端 i18n）
SIDE_TEXT = {"left": "左侧", "top": "上方", "right": "右侧", "bottom": "下方"}


def layout_line(facts: object, by_id: dict[str, str]) -> str | None:
    """按**求解结果**说版面的那一行（`quicklayout.plan` 回的 `intent.layout`，ADR 0235 2026-12-09 修订）；说不出 = None。

    Agent 向用户描述版面时只能转述这一行（工具结果的提示里写明），不能凭意图或自己的推断说位置。"""
    if not isinstance(facts, dict):
        return None
    try:
        text = f"实际版面：{int(facts['rows'])} 行 {int(facts['cols'])} 列"
    except (KeyError, TypeError, ValueError):
        return None
    main = facts.get("main")
    if isinstance(main, dict) and main.get("key") in by_id:
        sr, sc = main.get("span") or (1, 1)
        text += f"；主图 {by_id[main['key']]} 占 {int(sr)} 行 {int(sc)} 列"
        if main.get("side") in SIDE_TEXT:
            text += f"，位于{SIDE_TEXT[main['side']]}"
    return text + "。"


def echo_lines(before: dict, after: dict, res: dict, refs: dict[str, str]) -> list[str]:
    """方案复述（给 Agent 对照用户原话核一遍）：每张图从哪到哪、标签、意图的处置。"""
    by_id = {v: k for k, v in refs.items()}
    b = {o["id"]: o for o in before.get("objects") or [] if isinstance(o, dict)}
    lines: list[str] = []
    for o in after.get("objects") or []:
        if not (isinstance(o, dict) and o.get("type") == "panel" and o.get("id") in by_id):
            continue
        old = b.get(o["id"])
        if old is None:
            continue
        mv = [round(old.get(k, 0), 1) for k in "xywh"], [round(o.get(k, 0), 1) for k in "xywh"]
        if mv[0] != mv[1]:
            lines.append(f"{by_id[o['id']]}：{mv[0]} → {mv[1]}（x, y, 宽, 高，mm）")
    it = res.get("intent")
    if isinstance(it, dict):
        if it.get("applied"):
            lines.append(f"按意图排（{'组件原生' if it.get('tier') == 2 else '按位置骨架'}）")
            if it.get("dropped"):
                lines.append("没做到的：" + "、".join(str(x) for x in it["dropped"]))
        else:
            lines.append(f"意图没排成（{it.get('reason')}）：已按图的位置排")
    page_b, page_a = before.get("page") or {}, after.get("page") or {}
    if (page_b.get("w"), page_b.get("h")) != (page_a.get("w"), page_a.get("h")):
        lines.append(
            f"页面 {page_b.get('w')}×{page_b.get('h')} → {page_a.get('w')}×{page_a.get('h')} mm"
        )
    n_new = sum(1 for o in after.get("objects") or [] if is_sub_label(o)) - sum(
        1 for o in before.get("objects") or [] if is_sub_label(o)
    )
    if res.get("labels"):
        lines.append(f"序号标签 {len(res['labels'])} 个（旧的同位置标签换新，净增 {n_new}）")
    # 实际版面放第一行（体积截断时不丢它）：Agent 只按这一行向用户描述版面
    layout = layout_line(it.get("layout") if isinstance(it, dict) else None, by_id)
    if layout:
        lines.insert(0, layout)
    return lines[:MAX_ECHO_LINES]


def echo_digest(echo: list[str], after: dict) -> str:
    """复述 + 排完之后的整张画布的摘要：写入时必须带回它；输入变了（图被改、意图换了）摘要就变。"""
    raw = json.dumps(
        {
            "echo": echo,
            "objects": after.get("objects"),
            "page": after.get("page"),
            "groups": after.get("layoutGroups"),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def propose(
    project,
    name: str,
    intent: dict | None,
    *,
    render_for: Callable[[dict], tuple[str, Callable[[list], dict]] | None],
    base_revision: str,
    canvas_id: str | None = None,
    scope: list[str] | None = None,
    solver: Callable[[dict], dict] | None = None,
    pro_api: int | None = None,
    pro_caps: frozenset[str] | None = None,
    id_for: Callable[[set[str]], str] | None = None,
) -> dict:
    """出方案：只算不写。回 `{ok, echo, echo_digest, intent, revision, canvas, _res}`（`canvas` 是排好之后的画布副本，写入时重算）。"""
    lay = la.open_layout(project, name)
    if base_revision and doclock.revision_conflict(base_revision, lay.revision):
        raise la.LayoutError("layout_changed", revision=lay.revision)
    canvas = la._canvas(lay.doc, canvas_id)  # noqa: SLF001
    refs = layoutdigest.refs_of(canvas)
    ids = scope or list(refs.values())
    res = solve(
        canvas, ids, intent, render_for=render_for, solver=solver, pro_api=pro_api,
        pro_caps=pro_caps,
    )  # fmt: skip
    after = copy.deepcopy(canvas)
    apply_plan_to_canvas(after, res, id_for=id_for)
    lines = echo_lines(canvas, after, res, refs)
    return {
        "ok": True,
        "echo": lines,
        "echo_digest": echo_digest(lines, after),
        "intent": res.get("intent"),
        "revision": lay.revision,
        "canvas_id": canvas.get("id"),
        "canvas": after,
        "res": res,
    }


def commit(
    project,
    name: str,
    intent: dict | None,
    *,
    render_for: Callable[[dict], tuple[str, Callable[[list], dict]] | None],
    base_revision: str,
    echo_digest_seen: str,
    canvas_id: str | None = None,
    scope: list[str] | None = None,
    solver: Callable[[dict], dict] | None = None,
    pro_api: int | None = None,
    pro_caps: frozenset[str] | None = None,
    id_for: Callable[[set[str]], str] | None = None,
    before_write: Callable[[], None] | None = None,
) -> dict:
    """服务端重新求解、重新核对，复述摘要对得上才写；一次写入 = 一个 `undo_token`（`layoutannotate.undo` 撤销）。

    新标签的 id 是随机的，所以摘要不含 id（`echo_digest` 里标签对象带 id，这里用固定 id 工厂重算两次保证同一份）。"""
    counter = {"n": 0}

    def stable(taken: set[str]) -> str:
        counter["n"] += 1
        cand = f"t_arr{counter['n']:05d}"
        taken.add(cand)
        return cand

    first = propose(
        project, name, intent, render_for=render_for, base_revision=base_revision,
        canvas_id=canvas_id, scope=scope, solver=solver, pro_api=pro_api, pro_caps=pro_caps,
        id_for=stable,
    )  # fmt: skip
    if first["echo_digest"] != echo_digest_seen:
        raise la.LayoutError("echo_mismatch")
    lay = la.open_layout(project, name)
    final = first["canvas"]

    def mutate(target: dict) -> None:
        target["objects"] = final["objects"]
        target["page"] = final["page"]
        if final.get("layoutGroups"):
            target["layoutGroups"] = final["layoutGroups"]
        else:
            target.pop("layoutGroups", None)

    # 新标签换成真随机 id（落盘的 id 不该是可预测的占位）
    taken = {
        str(o.get("id"))
        for o in final["objects"]
        if isinstance(o, dict) and not str(o.get("id", "")).startswith("t_arr")
    }
    for o in final["objects"]:
        if isinstance(o, dict) and str(o.get("id", "")).startswith("t_arr"):
            o["id"] = new_id("t", taken)
    after_rev, token = la.write_canvas(project, name, lay, final.get("id"), mutate, before_write)
    moved = [p["key"] for p in first["res"].get("panels") or []]
    return {
        "written": True,
        "revision": after_rev,
        "undo_token": token,
        "moved": moved,
        "plan": {k: first[k] for k in ("ok", "echo", "echo_digest", "intent")},
    }
