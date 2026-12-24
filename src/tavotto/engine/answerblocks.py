"""改图助手「提问」回答里的结构块（ADR 0245）：模型写的 `answer` 对象 → 规整后的结构块 + 等价的 Markdown 文字。

结构块是**可选的附加呈现**：开关（`ai.answer_blocks.enabled`，12-21 起默认开）开着、且请求带了 `answer_blocks` 时，系统提示才多一节
`PROMPT_RULES`；关着时提示逐字节不变。规整后的 `reply` 永远是完整的 Markdown（插件、上一轮对话、退回显示都读它），
`answer` 只给桌面端画结构块。

规整的原则是**纠正而不丢字**：状态不认识 → 不带图标照样显示；方案没写「点了发回的话」→ 用标题；超出条数的截掉（提示里写明了上限）。
唯一会整项去掉的是配色目录里没有的 id（模型编的，没有色值可画），计入 `dropped`。配色的名称与色值由这里从目录取出（`palettes.catalog`），
前端不再查第二份目录。
"""

from __future__ import annotations

import math
import re

from . import answerfacts, colorscale, config, palettes as palettes_mod
from .answerfacts import AnswerContext

KINDS = ("checks", "options", "palettes", "ask", "text")
#: 第二期（ADR 0245 第五节）：问热图 / 色条用什么色带时给 2–3 条色图。**单独开关** `ai.answer_blocks.colormaps`（12-21 起默认开）：
#: 关着时提示里没有这一种、模型写了也当不认识的主体丢掉（不出主体，lead 照常）
COLORMAPS_KIND = "colormaps"
#: 可推荐的色图：只取 cmap 白名单（`colorscale.CMAPS`，前端离线表同一份）里感知均匀或常用发散的；jet / turbo / hot 这类不推荐的不在内
COLORMAPS = {
    "viridis": "sequential",
    "cividis": "sequential",
    "magma": "sequential",
    "inferno": "sequential",
    "plasma": "sequential",
    "Greys": "sequential",
    "coolwarm": "diverging",
    "RdBu_r": "diverging",
}
assert set(COLORMAPS) <= set(colorscale.CMAPS)
MAX_COLORMAPS = 3
#: 第二期各件（ADR 0245 第五节）：各自单独开关；12-21 评测全过后都默认开（Desk c-d63a2b2477），只有显式 `False` 才关
SUB_DEFAULTS = {
    "colormaps": True,
    "point": True,
    "tune": True,
    "sketch": True,
    # 第三期（ADR 0245 第七节）：评测通过的四种 12-22 默认开（Desk c-bc2ebb28b3），只有显式 `False` 才关；
    # 带示意的方案没达标（9/15），仍默认关、只认显式 `True`
    "vision": True,
    "fit": True,
    "journals": True,
    "steps": True,
    "looks": False,
    # 方案缩略图（12-22 Desk c-9ae105af32 选 A）：方案附一组图内改动，桌面端按这张图渲染缩略图、点了直接套用；
    # 评测后 12-22 默认开（Desk c-f0ea981ae2），只有显式 `False` 才关
    "previews": True,
    # 对应关系核对（12-22 Desk c-d3514b44f1 定样子）：评测后 12-22 默认开（c-331bfcea6e），只有显式 `False` 才关
    "relations": True,
    # 可调数值的画布即时预览（12-22 Desk c-675aae202d 选 A）：每个数值附它管到的元素；评测后默认开（c-d96d2a1263）
    "tune_live": True,
}
#: 每个方案至多附几条改动（超了整组不要：方案该是一处小改动，不是一整张方案卡）
MAX_OPTION_CHANGES = 6
#: 第三期里由程序算数的三种主体（`answerfacts`）：模型只写 `{"kind": …}`，数据取本轮算好的 `AnswerContext`
VISION_KIND, FIT_KIND, JOURNALS_KIND = "vision", "fit", "journals"
RELATIONS_KIND = "relations"
#: 「程序算数」的主体：模型只挑种类，数据全由 `answerfacts` 给
COMPUTED_KINDS = (VISION_KIND, FIT_KIND, JOURNALS_KIND, RELATIONS_KIND)
FIT_TARGETS = ("single", "double")
STEPS_KIND = "steps"
MAX_STEPS = 6
#: 方案行左侧的小示意（前端 `answerSketches.tsx` 的 `AnswerLook`）：模型只挑 id
LOOKS = (
    "sig-bracket",
    "sig-stars",
    "sig-p",
    "legend-inside",
    # 图内四角（12-22 c-109fbfd9e3 A：「左上角」「右下角」不再只能配同一张「图内」）
    "legend-inside-tl",
    "legend-inside-tr",
    "legend-inside-bl",
    "legend-inside-br",
    "legend-outside",
    "legend-top",
    "err-bar",
    "err-band",
    "err-points",
)
TUNE_KIND = "tune"
#: 一个数值至多管到几个元素（超了整项不带目标：照旧点「确定」交给模型）
MAX_TUNE_TARGETS = 16
TUNE_UNITS = ("pt", "mm", "")
TUNE_SAMPLES = ("text", "line")
MAX_TUNE = 4
#: 预画好的示意图（前端 `answerSketches.tsx`）：模型只挑 id
SKETCHES = ("sd-sem", "linear-log")
#: 概念题里讲误差表示 / 显著性标法时的三联示意（c-109fbfd9e3 B）：跟着 `looks` 开关走（评测达标前默认关）
LOOK_SKETCHES = ("err-styles", "sig-styles")
STATUSES = ("ok", "warn", "fail")
# 纠正不丢字（ADR 0245 第三节）：提示里的字数（≤ 10 / 24 / 50 字……）只是给模型的写法要求，规整**不按它截断**——
# 超长照原样留着、界面换行。下面只是防失控输出的安全上限，正常回答碰不到。
MAX_LEAD = 80  # 只用于缺结论时从解释里挑一句（`_split_lead`），不截断模型给的 lead
HARD_CAP = 400
MAX_LABEL = MAX_VALUE = MAX_HINT = MAX_SAY = MAX_NOTE = HARD_CAP
MAX_TEXT = 2000
MAX_CHECKS = 8
MAX_OPTIONS = 4
MAX_PALETTES = 3
MAX_FIELDS = 4
MAX_FIELD_OPTIONS = 6
MAX_NEXT = 3
MAX_SERIES = 12

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def _s(v: object, limit: int) -> str:
    return _CONTROL.sub(" ", v).strip()[:limit] if isinstance(v, str) else ""


def _text(v: object, limit: int) -> str:
    """保留换行（段落），去其余控制字符。"""
    if not isinstance(v, str):
        return ""
    return re.sub(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]", " ", v).strip()[:limit]


def _list(v: object) -> list:
    return v if isinstance(v, list) else []


def _why(it: dict) -> str:
    """配色 / 色图一项的说明。模型偶尔照方案行的样子多写一个 `detail`：并进来，不丢字（12-21 评测 hp1）。"""
    parts = [_s(it.get(k), MAX_HINT) for k in ("why", "detail")]
    return "；".join(p for p in parts if p)


def sub_enabled(name: str) -> bool:
    """第二期各件的开关 `ai.answer_blocks.<name>`：默认开的只有显式 `False` 才关，默认关的只认布尔 `True`；每次现读配置。"""
    ai = config.load().get("ai")
    blocks = ai.get("answer_blocks") if isinstance(ai, dict) else None
    v = blocks.get(name) if isinstance(blocks, dict) else None
    return v is not False if SUB_DEFAULTS[name] else v is True


def colormaps_enabled() -> bool:
    """色带（`ai.answer_blocks.colormaps`）：12-21 起**默认开**（维护者「都可以开始做」），只有显式 `False` 才关。"""
    return sub_enabled("colormaps")


def _num(v: object) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return round(f, 3) if f == f and abs(f) < 1e6 else None


def _tune_targets(raw: object, gids: frozenset[str] | None, dropped: list[str]) -> list[dict]:
    """一个数值管到的元素 `[{gid, prop}]`：只核形状与 gid 在不在表里，**一个不对整项不要**（只画一半会骗人）；
    属性与取值由 `changeplan.option_changes` 按这张图再核。"""
    if not isinstance(raw, list) or not 0 < len(raw) <= MAX_TUNE_TARGETS:
        return []
    out: list[dict] = []
    for t in raw:
        if not (
            isinstance(t, dict) and isinstance(t.get("gid"), str) and isinstance(t.get("prop"), str)
        ):
            return []
        if gids is not None and t["gid"] not in gids:
            dropped.append(_s("gid:" + t["gid"], 64))
            return []
        row = {"gid": t["gid"], "prop": t["prop"]}
        if row not in out:
            out.append(row)
    return out


def _tune(
    raw: object,
    live: bool = False,
    gids: frozenset[str] | None = None,
    dropped: list[str] | None = None,
) -> dict | None:
    """可调数值：每项一个数（`to`，建议值）+ 可选现值 `from`；单位 / 样字只认已知的，不认识的去掉不丢行。"""
    if not isinstance(raw, dict):
        return None
    items = []
    for it in _list(raw.get("items")):
        if len(items) >= MAX_TUNE:
            break
        if not isinstance(it, dict):
            continue
        label = _s(it.get("label"), MAX_LABEL)
        to = _num(it.get("to"))
        if not label or to is None:
            continue
        row: dict = {
            "label": label,
            "to": to,
            "unit": it.get("unit") if it.get("unit") in TUNE_UNITS else "",
        }
        frm = _num(it.get("from"))
        if frm is not None:
            row["from"] = frm
        if it.get("sample") in TUNE_SAMPLES:
            row["sample"] = it["sample"]
        if live:
            got = it.get("targets")
            # 只有一个数值时模型常把 targets 写到外面一层（评测 10/31），归属没有歧义，照样认；两个以上不猜
            if got is None and len(_list(raw.get("items"))) == 1:
                got = raw.get("targets")
            targets = _tune_targets(got, gids, dropped if dropped is not None else [])
            if targets:
                row["targets"] = targets
        items.append(row)
    if not items:
        return None
    return {"items": items, "say": _s(raw.get("say"), MAX_SAY)}


def _point(row: dict, it: dict, gids: frozenset[str] | None, dropped: list[str]) -> None:
    """指向元素：模型给的 gid 只认当前元素表里的；编的去掉 gid（计入 dropped），这一行照常留着。"""
    gid = it.get("gid")
    if not isinstance(gid, str) or not gid:
        return
    if gids is not None and gid in gids:
        row["gid"] = gid
    else:
        dropped.append(_s("gid:" + gid, 64))


def _colormaps(raw: object, dropped: list[str]) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for it in _list(raw):  # 先过滤再取前几条：编的名字不该把后面合法的挤掉
        if len(out) >= MAX_COLORMAPS:
            break
        if not isinstance(it, dict):
            continue
        cid = it.get("id")
        if not isinstance(cid, str) or cid not in COLORMAPS:
            if isinstance(cid, str) and cid:
                dropped.append(_s(cid, 64))
            continue
        if cid in seen:
            continue
        seen.add(cid)
        row: dict = {"id": cid, "family": COLORMAPS[cid], "why": _why(it)}
        if it.get("recommended") is True:
            row["recommended"] = True
        out.append(row)
    _first_true(out)
    return out


def palette_ids() -> list[str]:
    return [p["id"] for p in palettes_mod.catalog()["palettes"]]


def _sample(colors: list[str], n: int) -> list[str]:
    if len(colors) <= n:
        return list(colors)
    if n <= 1:
        return colors[:1]
    return [colors[round(i * (len(colors) - 1) / (n - 1))] for i in range(n)]


def _first_true(items: list[dict]) -> None:
    """「推荐」至多一个：只留第一个。"""
    seen = False
    for it in items:
        if it.get("recommended"):
            if seen:
                it.pop("recommended")
            seen = True


def _checks(
    raw: object, gids: frozenset[str] | None = None, dropped: list[str] | None = None
) -> list[dict]:
    out = []
    for it in _list(raw)[:MAX_CHECKS]:
        if isinstance(it, str):
            it = {"label": it}
        if not isinstance(it, dict):
            continue
        label = _s(it.get("label"), MAX_LABEL)
        value = _loose_line(it.get("value"))[:MAX_VALUE]  # 模型偶尔直接写数字：照样显示
        if not label and not value:
            continue
        row: dict = {"label": label, "value": value}
        if it.get("status") in STATUSES:
            row["status"] = it["status"]
        hint = _s(it.get("hint"), MAX_HINT)
        if hint:
            row["hint"] = hint
        if dropped is not None:
            _point(row, it, gids, dropped)
        out.append(row)
    return out


def _options(
    raw: object,
    gids: frozenset[str] | None = None,
    dropped: list[str] | None = None,
    looks: bool = False,
    previews: bool = False,
) -> list[dict]:
    out = []
    for it in _list(raw)[:MAX_OPTIONS]:
        if isinstance(it, str):
            it = {"title": it}
        if not isinstance(it, dict):
            continue
        title = _s(it.get("title"), MAX_LABEL)
        detail = _s(it.get("detail"), MAX_HINT)
        if not title:
            title, detail = detail, ""  # 只写了说明没写名称：说明就是名称
        if not title:
            continue
        row: dict = {"title": title, "detail": detail, "say": _s(it.get("say"), MAX_SAY) or title}
        if it.get("recommended") is True:
            row["recommended"] = True
        if dropped is not None:
            _point(row, it, gids, dropped)
        if looks and it.get("look") in LOOKS:
            row["look"] = it["look"]
        if previews:
            changes = _option_changes(it.get("changes"))
            if changes:
                row["changes"] = changes
        out.append(row)
    _first_true(out)
    # 示意要么都有、要么都没有：只有一部分方案带图时版面参差，全部去掉（文字照常）。
    # 两个方案用了同一张示意也全部去掉：图看不出区别反而误导（12-22 评测：「左上角」「右下角」都配了 legend-inside）
    looked = [r.get("look") for r in out]
    if any(looked) and (not all(looked) or len(set(looked)) < len(looked)):
        for r in out:
            r.pop("look", None)
    return out


def _option_changes(raw: object) -> list[dict]:
    """方案附的改动只核形状（`{gid, prop, value}`，至多 `MAX_OPTION_CHANGES` 条，超了整组不要）；元素 / 属性 / 值由
    `changeplan.option_changes` 按这张图的元素表与改图方案同一份守卫逐条再核。"""
    if not isinstance(raw, list) or not raw or len(raw) > MAX_OPTION_CHANGES:
        return []
    out = []
    for c in raw:
        if not (
            isinstance(c, dict)
            and isinstance(c.get("gid"), str)
            and isinstance(c.get("prop"), str)
            and "value" in c
        ):
            return []
        out.append({"gid": c["gid"], "prop": c["prop"], "value": c["value"]})
    return out


def _steps(raw: object) -> list[dict]:
    out = []
    for it in _list(raw)[:MAX_STEPS]:
        if isinstance(it, str):
            it = {"text": it}
        if not isinstance(it, dict):
            continue
        text = _s(it.get("text"), MAX_HINT)
        if not text:
            continue
        row: dict = {"text": text}
        if it.get("done") is True:
            row["done"] = True
        out.append(row)
    return out if len(out) >= 2 else []


def palette_colors(pid: str, n: int) -> list[str] | None:
    """目录里这套配色给 `n` 个系列用的颜色；色数不够 = None（不循环复用）。"""
    pal = next((p for p in palettes_mod.catalog()["palettes"] if p["id"] == pid), None)
    if pal is None or len(pal["colors"]) < n:
        return None
    return pal["colors"][:n] if pal.get("kind") == "categorical" else _sample(pal["colors"], n)


def _palettes(raw: object, series: object, dropped: list[str]) -> tuple[list[dict], int]:
    by_id = {p["id"]: p for p in palettes_mod.catalog()["palettes"]}
    n = series if isinstance(series, int) and not isinstance(series, bool) else 4
    n = max(1, min(MAX_SERIES, n))
    out = []
    for it in _list(raw):
        if len(out) >= MAX_PALETTES:
            break
        if not isinstance(it, dict):
            continue
        pid = it.get("id")
        pal = by_id.get(pid) if isinstance(pid, str) else None
        if pal is None:
            if isinstance(pid, str) and pid:
                dropped.append(_s(pid, 64))
            continue
        colors = (
            pal["colors"][:n] if pal.get("kind") == "categorical" else _sample(pal["colors"], n)
        )
        row: dict = {
            "id": pal["id"],
            "name": pal["name"],
            "colors": colors,
            "why": _why(it),
        }
        if it.get("recommended") is True:
            row["recommended"] = True
        out.append(row)
    _first_true(out)
    return out, n


def _ask(raw: object) -> dict | None:
    if not isinstance(raw, dict):
        return None
    fields = []
    for f in _list(raw.get("fields"))[:MAX_FIELDS]:
        if not isinstance(f, dict):
            continue
        label = _s(f.get("label"), MAX_LABEL)
        opts = []
        for o in _list(f.get("options")):
            o = _s(o, MAX_LABEL)
            if o and o not in opts:
                opts.append(o)
        opts = opts[:MAX_FIELD_OPTIONS]
        if not label or not opts:
            continue
        initial = f.get("initial")
        fields.append(
            {"label": label, "options": opts, "initial": initial if initial in opts else opts[0]}
        )
    if not fields:
        return None
    return {"fields": fields, "say": _s(raw.get("say"), MAX_SAY)}


def _next(raw: object) -> list[dict]:
    out = []
    for it in _list(raw)[:MAX_NEXT]:
        if not isinstance(it, dict):
            continue
        label = _s(it.get("label"), MAX_LABEL)
        if not label:
            continue
        out.append({"label": label, "say": _s(it.get("say"), MAX_SAY) or label})
    return out


#: 一项里哪些字段是给用户看的：前一组写成行首，后一组接在后面（gid / prop / say / id / 状态枚举都不是给人看的）
_HEAD_KEYS = ("label", "title", "name")
_TAIL_KEYS = ("value", "hint", "detail", "why", "text")
#: 主体里装着各项的字段：认识的种类用前两个，后几个是模型自己编的种类常见的写法
_ITEM_KEYS = ("items", "fields", "rows", "columns", "steps", "options")


def _loose_line(it: object) -> str:
    """一项 → 一行字；没有给人看的字就是空。"""
    if isinstance(it, list):  # 表格的一行
        return " | ".join(x for x in map(_loose_line, it) if x)
    if isinstance(it, (int, float)) and not isinstance(it, bool):
        return _fmt(it) if math.isfinite(it) else ""
    if not isinstance(it, dict):
        return _s(it, HARD_CAP)
    head = next((x for k in _HEAD_KEYS if (x := _s(it.get(k), HARD_CAP))), "")
    tail = [x for k in _TAIL_KEYS if (x := _loose_line(it.get(k)))]
    unit = f" {it['unit']}" if it.get("unit") in ("pt", "mm") else ""
    to = _loose_line(it.get("to"))
    if to:
        frm = _loose_line(it.get("from"))
        tail.insert(0, (f"{frm}{unit} → " if frm else "") + to + unit)
    opts = [x for o in _list(it.get("options")) if (x := _loose_line(o))]
    if opts:
        tail.append(" / ".join(opts))
    body = "；".join(tail)
    return f"**{head}**：{body}" if head and body else head or body


def _loose_text(main: object) -> str:
    """画不成卡片的主体 → 普通段落：把里面给用户看的字原样留下（ADR 0245 第三节「纠正而不丢字」）。没有字就是空。

    两类不留：目录里没有的配色 / 色图（带着编造的 `id`，画不出也叫不出名字，已计 `dropped`）；
    「程序算数」的主体只留解释文字，不留模型自己写的条目——那几种的数字只能由 `answerfacts` 给。"""
    if isinstance(main, str):
        return _text(main, MAX_TEXT)
    if isinstance(main, list):
        main = {"items": main}
    if not isinstance(main, dict):
        return ""
    kind = main.get("kind")
    parts = [_text(main.get("text"), MAX_TEXT)]
    if kind not in COMPUTED_KINDS:
        head = next((x for k in _HEAD_KEYS if (x := _s(main.get(k), HARD_CAP))), "")
        parts.insert(0, head)
        rows = [r for k in _ITEM_KEYS for r in _list(main.get(k))]
        if kind in ("palettes", COLORMAPS_KIND):
            rows = [r for r in rows if not (isinstance(r, dict) and isinstance(r.get("id"), str))]
        parts.append("\n".join(f"- {x}" for r in rows if (x := _loose_line(r))))
    return "\n\n".join(p for p in parts if p)[:MAX_TEXT]


def clean(
    raw: object,
    colormaps: bool | None = None,
    *,
    gids: frozenset[str] | set[str] | None = None,
    point: bool | None = None,
    tune: bool | None = None,
    sketch: bool | None = None,
    ctx: AnswerContext | None = None,
    vision: bool | None = None,
    fit: bool | None = None,
    journals: bool | None = None,
    steps: bool | None = None,
    looks: bool | None = None,
    previews: bool | None = None,
    relations: bool | None = None,
    tune_live: bool | None = None,
) -> tuple[dict | None, str, list[str]]:
    """模型的 `answer` → `(结构块或 None, 等价的 Markdown, 去掉的配色 / 色图 id 与编造的 gid)`。各开关缺省 = 现读配置；
    主体画不成卡片时里面的字改按普通段落给（`_loose_text`），第三项里记一条 `main:<种类>`；
    `gids` = 当前元素表（指向元素只认这里面的；None = 不知道，一律不带 gid）。

    结构块至少要有一句结论或一块主体，否则 None（调用方退回模型的 `reply`）。结论缺了、主体在：用主体的第一句顶上，不编字。"""
    dropped: list[str] = []
    if not isinstance(raw, dict):
        return None, "", dropped
    if "main" not in raw and "lead" not in raw and isinstance(raw.get("kind"), str):
        # 模型把主体直接当成了 answer（少了一层 main，12-21 评测 c1/c3/hc2）：包回去，不让整段回答消失
        raw = {"main": raw}
    out: dict = {}
    main = raw.get("main")
    if colormaps is None:
        colormaps = colormaps_enabled()
    point = sub_enabled("point") if point is None else point
    tune = sub_enabled("tune") if tune is None else tune
    sketch = sub_enabled("sketch") if sketch is None else sketch
    vision = sub_enabled("vision") if vision is None else vision
    fit = sub_enabled("fit") if fit is None else fit
    journals = sub_enabled("journals") if journals is None else journals
    steps = sub_enabled("steps") if steps is None else steps
    looks = sub_enabled("looks") if looks is None else looks
    previews = sub_enabled("previews") if previews is None else previews
    relations = sub_enabled("relations") if relations is None else relations
    tune_live = sub_enabled("tune_live") if tune_live is None else tune_live
    ctx = ctx or AnswerContext()
    mk = main.get("kind") if isinstance(main, dict) else None
    if mk == "sketch" and _s(main.get("text"), 1):
        # 模型偶尔把示意图当成主体种类（12-22 评测）：解释文字在，按概念解释画
        mk, main = "text", {**main, "kind": "text"}
    pd = dropped if point else None  # 指向关着：gid 一律不带，也不计编造
    gset = frozenset(gids) if gids is not None else None
    if mk == VISION_KIND:
        if vision and ctx.vision:  # 数据是本轮算好的；没算出来（不到两种颜色）只留结论
            out["main"] = {"kind": VISION_KIND, **ctx.vision}
    elif mk == FIT_KIND:
        if fit and ctx.fit:
            f = {"kind": FIT_KIND, **ctx.fit}
            ids = [c["id"] for c in ctx.fit["columns"]]
            t = main.get("target")
            # 要比的那一栏：模型说了且规范里有就用它，否则取缩放最少的一栏（按倍数比：×0.5 与 ×2 一样远）
            f["target"] = (
                t
                if t in FIT_TARGETS and t in ids
                else min(ctx.fit["columns"], key=lambda c: abs(math.log(c["scale"])))["id"]
            )
            out["main"] = f
    elif mk == JOURNALS_KIND:
        if journals and ctx.journals:
            out["main"] = {"kind": JOURNALS_KIND, **ctx.journals}
    elif mk == RELATIONS_KIND:
        if relations and ctx.relations:
            out["main"] = {"kind": RELATIONS_KIND, **ctx.relations}
    elif mk == STEPS_KIND:
        if steps:
            items = _steps(main.get("items"))
            if items:
                out["main"] = {"kind": STEPS_KIND, "items": items}
    elif tune and isinstance(main, dict) and main.get("kind") == TUNE_KIND:
        t = _tune(main, tune_live, gset, dropped)
        if t:
            out["main"] = {"kind": TUNE_KIND, **t}
    elif colormaps and isinstance(main, dict) and main.get("kind") == COLORMAPS_KIND:
        items = _colormaps(main.get("items"), dropped)
        if items:
            out["main"] = {"kind": COLORMAPS_KIND, "items": items}
    elif isinstance(main, dict) and main.get("kind") in KINDS:
        kind = main["kind"]
        if kind == "checks":
            items = _checks(main.get("items"), gset, pd)
            if items:
                out["main"] = {"kind": kind, "items": items}
        elif kind == "options":
            items = _options(main.get("items"), gset, pd, looks, previews)
            if items:
                out["main"] = {"kind": kind, "items": items}
        elif kind == "palettes":
            items, n = _palettes(main.get("items"), main.get("series"), dropped)
            if items:
                out["main"] = {"kind": kind, "series": n, "items": items}
        elif kind == "ask":
            ask = _ask(main)
            if ask:
                out["main"] = {"kind": kind, **ask}
        else:
            text = _text(main.get("text"), MAX_TEXT)
            if text:
                out["main"] = {"kind": kind, "text": text}
    loose = "" if "main" in out else _loose_text(main)
    if loose:
        out["main"] = {"kind": "text", "text": loose}
        dropped.append(_s(f"main:{mk if isinstance(mk, str) else type(main).__name__}", 64))
    lead = _s(raw.get("lead"), HARD_CAP)
    # 兜底留下的清单不拆：第一行是清单的一项，不是结论
    if not lead and out.get("main", {}).get("kind") == "text" and not loose.startswith("- "):
        lead, rest = _split_lead(out["main"]["text"])
        if rest:
            out["main"]["text"] = rest
        elif lead:
            del out["main"]
    if not lead and "main" not in out:
        return None, "", dropped
    out["lead"] = lead
    nxt = _next(raw.get("next"))
    if nxt:
        out["next"] = nxt
    note = _s(raw.get("note"), MAX_NOTE)
    if note:
        out["note"] = note
    sk = raw.get("sketch")
    if sk is None and isinstance(main, dict):
        sk = main.get("sketch")  # 模型常把 sketch 写进 main 里（12-21 评测 19/20 次）：一样认
    sk_ok = (sketch and sk in SKETCHES) or (looks and sk in LOOK_SKETCHES)
    if sk_ok and out.get("main", {}).get("kind", "text") == "text":
        out["sketch"] = sk  # 只是插图：解释文字照常在 text 里，Markdown 不另写
    return out, to_markdown(out), dropped


def _fmt(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


_SENTENCE_END = re.compile(r"[。！？!?](?=\s|$)|[。！？]")


def _split_lead(text: str) -> tuple[str, str]:
    """缺结论时从解释里取一句作结论，**不截断**：第一行放得下就用第一行，否则取放得下的第一句；
    一句都放不下就不另造结论（返回空），整段留作解释。返回 (结论, 剩下的解释)。"""
    first, _, rest = text.partition("\n")
    first = first.strip()
    if len(first) <= MAX_LEAD:
        return first, rest.strip()
    m = _SENTENCE_END.search(first)
    if m and m.end() <= MAX_LEAD:
        return first[: m.end()].strip(), (
            first[m.end() :].strip() + ("\n" + rest if rest.strip() else "")
        ).strip()
    return "", text.strip()


_STATUS_WORD = {"ok": "符合", "warn": "需注意", "fail": "不符合"}
_MODE_WORD = {"normal": "正常视觉", "deutan": "绿色弱", "protan": "红色弱", "gray": "黑白打印"}


def to_markdown(a: dict) -> str:
    """结构块 → 等价的 Markdown（插件、上一轮对话、退回显示都用它）。每一段用户在结构块里看得到的文字都在这里出现。"""
    parts = [a["lead"]] if a.get("lead") else []
    main = a.get("main") or {}
    kind = main.get("kind")
    lines: list[str] = []
    if kind == "checks":
        for i, c in enumerate(main["items"], 1):
            tail = "；".join(
                x for x in (_STATUS_WORD.get(c.get("status", ""), ""), c.get("hint", "")) if x
            )
            lines.append(
                f"{i}. **{c['label']}**：{c['value']}".rstrip("：")
                + (f"（{tail}）" if tail else "")
            )
    elif kind == "options":
        for i, o in enumerate(main["items"], 1):
            rec = "（推荐）" if o.get("recommended") else ""
            lines.append(f"{i}. **{o['title']}**{rec}：{o['detail']}".rstrip("："))
    elif kind == "palettes":
        for i, p in enumerate(main["items"], 1):
            rec = "（推荐）" if p.get("recommended") else ""
            lines.append(f"{i}. **{p['name']}**{rec}：{p['why']}".rstrip("："))
    elif kind == TUNE_KIND:
        for t in main["items"]:
            u = f" {t['unit']}" if t["unit"] else ""
            fr = f"{_fmt(t['from'])}{u} → " if "from" in t else ""
            lines.append(f"- **{t['label']}**：{fr}{_fmt(t['to'])}{u}")
    elif kind == COLORMAPS_KIND:
        for i, c in enumerate(main["items"], 1):
            rec = "（推荐）" if c.get("recommended") else ""
            fam = "发散" if c["family"] == "diverging" else "连续"
            lines.append(f"{i}. **{c['id']}**（{fam}）{rec}：{c['why']}".rstrip("："))
    elif kind == "ask":
        for f in main["fields"]:
            lines.append(f"- **{f['label']}**：{' / '.join(f['options'])}（先选 {f['initial']}）")
    elif kind == "text":
        lines.append(main["text"])
    elif kind == STEPS_KIND:
        for i, st in enumerate(main["items"], 1):
            lines.append(f"{i}. {st['text']}" + ("（已满足）" if st.get("done") else ""))
    elif kind == VISION_KIND:
        names = [x["name"] for x in main["series"]]
        for r in main["rows"]:
            word = _MODE_WORD[r["mode"]]
            if r["pairs"]:
                bad = "、".join(f"{names[i]} 与 {names[j]}" for i, j in r["pairs"])
                lines.append(f"- **{word}**：{bad} 几乎分不开")
            else:
                lines.append(f"- **{word}**：都分得开")
    elif kind == FIT_KIND:
        lines.append(f"- **现在**：{_fmt(main['width_mm'])} mm")
        for c in main["columns"]:
            word = "单栏" if c["id"] == "single" else "双栏"
            font = (
                f"，最小的字 {_fmt(main['font_pt'])} pt → {_fmt(c['font_pt'])} pt"
                if "font_pt" in c and "font_pt" in main
                else ""
            )
            lines.append(f"- **{word}**：{_fmt(c['mm'])} mm（{round(c['scale'] * 100)}%{font}）")
        if "limit_pt" in main:
            lines.append(f"- **规范最小字号**：{_fmt(main['limit_pt'])} pt")
    elif kind == RELATIONS_KIND:
        lines += [f"- {answerfacts.relation_text(r)}" for r in main["rows"]]
        if main.get("more"):
            lines.append(f"- 另有 {main['more']} 处")
        lines += [f"- {answerfacts._REL_OK_WORD[o['type']]}" for o in main["ok"]]
    elif kind == JOURNALS_KIND:
        heads = [j["label"] for j in main["journals"]]
        lines.append("| | " + " | ".join(heads) + " |")
        lines.append("|---" * (len(heads) + 1) + "|")
        for r in main["rows"]:
            cells = [answerfacts.cell(r["id"], v) for v in r["values"]]
            lines.append(f"| {answerfacts._ROW_WORD[r['id']][0]} | " + " | ".join(cells) + " |")
    if lines:
        parts.append("\n".join(lines))
    if a.get("next"):
        parts.append("可以接着说：" + "、".join(f"「{n['label']}」" for n in a["next"]))
    if a.get("note"):
        parts.append(a["note"])
    return "\n\n".join(parts)


PROMPT_RULES_HEAD = (
    "\n## 回答提问时用结构块（`answer`）\n"
    "`intent` 为 `question` 时**不写 `reply`**，改写 `answer` 对象，界面会把它画成清单、可点的方案、色块或小表单：\n"
    '`{"lead": 一句结论, "main": 主体（可省）, "next": 下一步按钮（可省）, "note": 一句出处或提醒（可省）}`。\n'
    "- `lead`：先给结论（≤ 50 字），能一句话答完就只写 `lead`。\n"
    "- `main` 至多一块，按问题选一种（`kind`）：\n"
    '  - `checks`——对照规范 / 期刊逐项检查：`{"kind": "checks", "items": [{"label": 项目（≤ 10 字）, "value": 图里的现值, "status": "ok" | "warn" | "fail", "hint": 要求或怎么改（可省，≤ 24 字）}]}`，'
    "只列要改的项（不符合在前、需注意在后），符合的至多再列 2 行作对照，合计不超过 8 行；可改可不改的个人偏好不放进清单；"
    "全部符合就不用清单，`lead` 直说。`lead` 里说了几处，清单里要改的就是几处。\n"
    '  - `options`——2–3 个互斥的改法：`{"kind": "options", "items": [{"title": 名称（≤ 10 字）, "detail": 一句说明（≤ 24 字）, "say": 用户点了它就替用户说的那句修改指令, "recommended": true（至多一个）}]}`。\n'
    '  - `palettes`——问配色 / 色带时 2–3 套配色：`{"kind": "palettes", "series": 图里的系列数, "items": [{"id": 配色目录 id, "why": 为什么（≤ 24 字）, "recommended": true（至多一个）}]}`；'
    "`id` **只能**取下面目录里的，色块由界面画，不要写色值。\n"
    '  - `ask`——要用户先定 2 个以上的参数才能往下做时：`{"kind": "ask", "fields": [{"label": 参数名, "options": [2–4 个短选项], "initial": 默认选项}], "say": 用户点「确定」时替用户说的话（选的值会接在后面）}`。\n'
    "    修改指令缺了**图里推不出、又必须由用户定**的数值（项目没选期刊时的目标尺寸、「我们组的标准」这类没给出的数值）时，不要猜着改，也不要在文字里反问：`intent` 用 `question`，不出修改，用 `ask` 列出要定的参数（每个给 2–4 个常见取值，`initial` 选最常用的），`say` 写成补全后的那句修改指令。能从图或常规推出合理值的（如「统一字号」就统一成图里最常见的字号）照常直接改。\n"
    '  - `text`——**概念 / 原理 / 为什么**这类解释性的问题：`{"kind": "text", "text": 一段连贯的解释（≤ 120 字，可用 **粗体**；先说规律、再说这张图，不复述图上已有的文字）}`。不要把解释拆成清单或方案。用户要自己拿主意的概念问题（如误差棒用 SD 还是 SEM），也先用 `text` 讲清区别和各自的适用情形，不用 `ask`。\n'
    '- `next`：1–2 个下一步，`[{"label": 按钮上的字（≤ 8 字）, "say": 点了替用户说的修改指令}]`；主体已经是 `options` / `palettes` / `ask` 时不写。'
    "第一个按钮对准最要紧的那一处（清单里第一条不符合的）；结论是「不用改」「保持即可」时不写 `next`。\n"
    "- `say` 写成用户自己会说的修改指令（「把图例移到左上角」），点了就当作用户的下一句话发给你。\n"
    "- `note`：一句出处或提醒；清单或方案之外还有值得一提的次要发现（如叠加原始数据点、补统计标注）时，写成「另外，……」放在这里（≤ 60 字），不要丢掉。\n"
    "- 文字仍用读图的人看得懂的话，不写参数名、属性名、gid；`answer` 里的每句话都会显示给用户，不要重复同一句。\n"
)


COLORMAPS_RULE = (
    '- 色带：问热图、色条、连续数值用什么色带时，`main` 改用 `colormaps`——2–3 条色图：`{"kind": "colormaps", "items": [{"id": 色图名, "why": 为什么（≤ 24 字）, "recommended": true（至多一个）}]}`；'
    "`id` **只能**取：<SEQ>（连续，数值从低到高）；<DIV>（发散，数据有中心值如 0、对照时用）。色块由界面画。"
    "`palettes` 只用于分类配色（几组线、柱、点）。\n"
)


POINT_RULE = (
    "- "
    + '指向元素：`checks` 的每一项、`options` 的每一个方案，说的是图里某一个元素时，加 `"gid"`（只能取 `<elements>` 表里的 gid），用户把鼠标停在这一行上，画布会把它框出来；说的是整张图、多个元素或拿不准时不写。'
    + "\n"
)
TUNE_RULE = (
    "- "
    + '`tune`——建议把一两个数值改成多少、用户可能想自己再调时（字号、线宽、点的大小）：`{"kind": "tune", "items": [{"label": 名称（≤ 10 字）, "unit": "pt" | "mm" | "", "from": 图里的现值, "to": 建议值, "sample": "text"（字号）| "line"（线宽）| 省略}], "say": 用户点「确定」时替用户说的话（调好的值会接在后面）}`，至多 4 项。只有一个确定改法、不需要再调时仍用 `options`。'
    + "\n"
)
SKETCH_RULE = (
    "- "
    + '示意图：`main` 为 `text` 的概念题，讲的正是下面之一时，加 `"sketch": 示意图 id`，界面在解释下面画一张预画好的示意图：`sd-sem`（SD 与 SEM 的区别）、`linear-log`（线性轴与对数轴的区别）。其余不写。'
    + "\n"
)


VISION_RULE = (
    "- "
    + '色觉对照：问颜色色盲 / 色弱读者分不分得清、黑白打印分不分得开时，`main` 写 `{"kind": "vision"}`（只写这一个键），界面按 `<figure_facts>` 里的「色觉模拟」画出各系列在几种色觉下的色块。`lead` 照那句事实下结论，不要自己推测颜色；没有那句事实时不用这种。'
    + "\n"
)
FIT_RULE = (
    "- "
    + '印刷尺寸：问图放进单栏 / 双栏会不会太小、字够不够大、印出来多大时，`main` 写 `{"kind": "fit", "target": "single" | "double"（问的是哪一栏）}`，界面按 `<figure_facts>` 里的「印刷尺寸」画出图宽与栏宽的比例和缩放后的样字。`lead` 照那句事实说缩放比例和缩放后的字号；没有那句事实时不用这种。'
    + "\n"
)
JOURNALS_RULE = (
    "- "
    + '期刊对照：用户问两三本期刊对图的要求有什么不同时，`main` 写 `{"kind": "journals"}`，界面按 `<figure_facts>` 里的「期刊要求」画成对照表。`lead` 只说最主要的一两处差别，数字照那句事实写；没有那句事实时不用这种。'
    + "\n"
)
STEPS_RULE = (
    "- "
    + '`steps`——问「怎么做」、要分几步完成、而且有的步骤只能用户自己做时：`{"kind": "steps", "items": [{"text": 一步（≤ 30 字）, "done": true（图里已经满足的步骤，可省）}]}`，2–6 步；能直接改完的事仍出修改方案，不写步骤。`next` 写成「帮我完成第 N 步」这类你能代做的那几步。'
    + "\n"
)
LOOKS_RULE = (
    "- "
    + '`options` 的方案是下面这几种画法之一时，每个方案加 `"look": 示意 id`，界面在方案左边画一张小示意（要加就每个方案都加，且各方案的示意互不相同）：显著性标法 `sig-bracket`（括号加星号）/ `sig-stars`（只标星号）/ `sig-p`（写精确 p 值）；图例位置 `legend-inside-tl` / `legend-inside-tr` / `legend-inside-bl` / `legend-inside-br`（图内左上 / 右上 / 左下 / 右下）/ `legend-outside`（图外右侧）/ `legend-top`（图上方）；误差表示 `err-bar`（误差棒）/ `err-band`（误差带）/ `err-points`（叠加原始数据点）。'
    + "\n- "
    + '概念题（`main` 为 `text`）讲的是误差棒 / 误差带 / 原始数据点怎么选，或几种显著性标法的区别时，加 `"sketch": "err-styles"` 或 `"sig-styles"`，界面在解释下面画三联示意。'
    + "\n"
)


PREVIEWS_RULE = (
    "- "
    + '`options` 的方案能用 `<elements>` 里的属性直接做到时（图例位置、字号、线宽、颜色、显隐等），每个方案加 `"changes": [{"gid": 元素gid, "prop": 属性, "value": 新值}]`'
    + "（与 `groups` 里的改动同一格式，gid 逐字照抄，至多 6 条），界面按这张图画出改完的缩略图，用户点了直接套用。"
    + "要改脚本或数据的方案（显著性标法、误差表示、加子图等）不加；只有一部分方案做得到时，做得到的加、其余不加。"
    + "\n"
)


TUNE_LIVE_RULE = (
    "- "
    + '可调数值对应的元素：`tune` 的一项能用 `<elements>` 里的属性直接做到时，加 `"targets": [{"gid": 元素gid, "prop": 属性}]`，列全这个数值管到的每一个元素（gid 与属性名逐字照抄，至多 16 个），用户调数时画布会照着重画，点「确定」直接套用；要改脚本的、对不上元素的不加。'
    + "\n"
)
RELATIONS_RULE = (
    "- "
    + '对应关系：`<figure_facts>` 里有「对应关系核对」那一句、用户问图有什么问题、图例 / 误差棒 / 颜色对不对得上时，`main` 写 `{"kind": "relations"}`（只写这一个键），界面按那句事实一行一处列出来，两端的样式由界面画，用户点一行就让你出修正。`lead` 说有几处、最要紧的是哪一处；图里还有别的问题时用一句「另外，……」写进 `note`。逐项对照期刊或规范的检查仍用 `checks`；没有那句事实时不用这种。'
    + "\n"
)


def answer_of(obj: dict) -> object:
    """模型输出里的回答对象。偶尔漏写外层 `answer`、把 `lead` / `main` 直接放在最外层（12-22 评测 1/40）：一样认。"""
    ans = obj.get("answer")
    if isinstance(ans, dict):
        if not obj.get("reply") and not any(k in ans for k in ("lead", "main", "kind")):
            return {"main": ans}  # 三个键一个都没有：里面若有给用户看的字，由 `clean` 留下
        return ans
    if ans and isinstance(ans, (str, list)) and not obj.get("reply"):
        return {"main": ans}  # 回答直接写成一段话 / 一串条目：当主体，由 `clean` 按普通段落留下
    if isinstance(obj.get("lead"), str) and not obj.get("reply"):
        return {k: obj[k] for k in ("lead", "main", "next", "note", "sketch") if k in obj}
    return obj.get("answer")


_NO_NEXT = "主体已经是 `options` / `palettes` / `ask` 时不写"
assert _NO_NEXT in PROMPT_RULES_HEAD


def prompt_rules(colormaps: bool | None = None) -> str:
    """开关开着时追加到改图助手系统提示的一节（配色目录 id 现取，目录变了提示跟着变）。`colormaps`（缺省现读开关）关着时这一节与第一期逐字节相同。"""
    if colormaps is None:
        colormaps = colormaps_enabled()
    extra = ""
    if colormaps:
        seq = "、".join(k for k, v in COLORMAPS.items() if v == "sequential")
        div = "、".join(k for k, v in COLORMAPS.items() if v == "diverging")
        extra = COLORMAPS_RULE.replace("<SEQ>", seq).replace("<DIV>", div)
    # 第二期其余三件：各自开关开着才加（关着时与之前逐字节相同）
    extra += (TUNE_RULE if sub_enabled("tune") else "") + (
        POINT_RULE if sub_enabled("point") else ""
    )
    extra += SKETCH_RULE if sub_enabled("sketch") else ""
    # 第三期（ADR 0245 第七节）：各自开关开着才加；全关时与第二期逐字节相同
    for name, rule in (
        ("vision", VISION_RULE),
        ("fit", FIT_RULE),
        ("journals", JOURNALS_RULE),
        ("steps", STEPS_RULE),
        ("looks", LOOKS_RULE),
        ("previews", PREVIEWS_RULE),
        ("relations", RELATIONS_RULE),
        ("tune_live", TUNE_LIVE_RULE),
    ):
        # `tune_live` 只是给 `tune` 补一个字段：`tune` 关着时单独说它没有意义
        on = sub_enabled(name) and (name != "tune_live" or sub_enabled("tune"))
        extra += rule if on else ""
    head = PROMPT_RULES_HEAD
    # 对应关系的每一行本身就是可点的修正，不再另给按钮（12-22 Desk c-34186a8ba8）
    if sub_enabled("relations"):
        head = head.replace(_NO_NEXT, _NO_NEXT.replace("`ask`", "`ask` / `relations`"))
    return head + extra + "- 配色目录 id：" + "、".join(palette_ids()) + "\n"
