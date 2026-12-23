"""C 类（改参数）题的「落起点 → 跑操作 → 从最终排版对象判成败 → 失败归因」。不叫模型。

- **起点**：题目的条目批（新题自带 `start`，旧题取参考图的标准答案批）经 `vectoredit.propose_memory` 落成排版对象（`land`），
  可再跑一段 `setup_ops`（手改颜色），`below` 点名的条目排到下层。「条目名 → 对象 id」在落的时候记下，之后按 id 认对象。
- **判据**（`judge`）：同一批对象读成「条目样子」（`view`）喂 `hx_predicates` 里题目的谓词；再加 `final`（只有对象上量得出的几何）和每题隐含的几条。
- **归因**（`classify`）：参数没改对 / 联动没跟上 / 误改别的 / 画错结构 / 核对门没过 / 工具或额度错误。

**没点名的对象容许什么变化**（点名 = 非样式谓词点名的条目 + `may_touch`，和条目级口径一样整条豁免）：
- 样式、文字、尺寸一律不许变；样式谓词只豁免自己授权的字段（`fill_equals` → 那个对象的 `fill`；`stroke_min` → 形状 / 箭头 / 示意图框的线宽）；
- 没有锚点的对象位置不许变；
- **锚在别的对象上的箭头 / 标签 / 零件**：容许也**要求**按引线跟随的规则挪（`anchorfollow`：目标锚点挪了多少，它的落点就挪多少；
  目标的位置以**最终**排版为准）。跟着挪了不算误改；该挪没挪（或挪错了）记「联动没跟上」；不该挪却挪了记「误改别的」。模型用 `move` 手动挪到同一处也算对。
"""

from __future__ import annotations

import copy

import hx_common as C
import hx_predicates as P

PARAM, LINKAGE, COLLATERAL, STRUCTURE, GATE, TOOL = (
    "param",
    "linkage",
    "collateral",
    "structure",
    "gate",
    "tool",
)
LABELS = {
    PARAM: "参数没改对",
    LINKAGE: "联动没跟上",
    COLLATERAL: "误改别的",
    STRUCTURE: "画错结构",
    GATE: "核对门没过",
    TOOL: "工具或额度错误",
}
#: 一条记录有多类时取哪一类当主类（排在前面的优先：它在时后面几类多半是它的后果）
PRIORITY = (TOOL, GATE, STRUCTURE, PARAM, LINKAGE, COLLATERAL)
#: 引擎「核对没过」的错误码
GATE_CODES = {"checks_failed", "not_editable", "label_no_room"}

POS_TOL_MM = 0.5
SIZE_TOL_MM = 0.1
_GEOMETRY = {"x", "y", "w", "h", "start", "end"}
#: 不算「看得见的改动」的字段：几何单独比；名字 / 分组 / 锚点记录 / 样式引用是记账
_NOT_COMPARED = _GEOMETRY | {
    "id",
    "name",
    "anchor",
    "groupId",
    "groupPath",
    "groupNames",
    "styleRefs",
    "frameBox",
}
USER_TAG_NAME = "__user_tag"


# ------------------------------------------------------------------ 起点


def start_items(corpus: dict, task: dict) -> list[dict]:
    if "start" in task:
        return task["start"]
    return next(r for r in corpus["refs"] if r["id"] == task["ref"])["items"]


def land(corpus: dict, task: dict) -> tuple[dict, dict[str, str]]:
    """起点 → `(画布, {条目名: 对象 id})`。引擎按条目顺序铺对象（示意图框在前），对不上类型就报错而不是猜。"""
    canvas = copy.deepcopy(corpus["canvas"])
    items = start_items(corpus, task)
    res = C.propose(canvas, items)
    if not res.get("ok"):
        raise ValueError(f"{task['id']}: 起点铺不出来: {res.get('errors')}")
    have = {o["id"] for o in canvas["objects"]}
    new = [o for o in res["objects"] if o["id"] not in have]
    ordered = [i for i in items if i["kind"] == "frame"] + [
        i for i in items if i["kind"] != "frame"
    ]
    want = {"frame": "shape", "shape": "shape", "text": "text", "arrow": "arrow"}
    if [want[i["kind"]] for i in ordered] != [o["type"] for o in new]:
        raise ValueError(f"{task['id']}: 条目与铺出来的对象对不上")
    names = {i["name"]: o["id"] for i, o in zip(ordered, new, strict=True)}
    canvas["objects"] = res["objects"]
    if task.get("below"):  # 这些条目画在其余新对象下面（紧跟示意图框）
        low = [names[n] for n in task["below"]]
        by_id = {o["id"]: o for o in canvas["objects"]}
        first = [o["id"] for o in canvas["objects"] if o["id"] in have] + [new[0]["id"]]
        rest = [o["id"] for o in new[1:] if o["id"] not in set(low)]
        canvas["objects"] = [by_id[i] for i in first + low + rest]
    if task.get("setup_ops"):
        ops = resolve_ops(task["setup_ops"], canvas["objects"], names, items)
        res = C.propose(canvas, None, ops=ops)
        if not res.get("ok"):
            raise ValueError(f"{task['id']}: setup_ops 没过: {res.get('errors')}")
        by_id = {o["id"]: o for o in canvas["objects"]} | {o["id"]: o for o in res["objects"]}
        canvas["objects"] = [by_id[o["id"]] for o in res["objects"]]
    return canvas, names


def resolve_ops(ops: list, objects: list[dict], names: dict[str, str], items: list[dict]) -> list:
    """题库里的操作 → 引擎的补丁。`@id:条目名` → 对象 id，`@name:条目名` → 对象显示名（`add` 里锚在已落地对象上用）；
    `@resize {id, size, keep}` → `set {x, y, w, h}`（`keep` 那个方位点原地不动）；`@set_kinds {kinds, set}` → 对这几种条目逐个 `set`。"""
    from tavotto.engine.vectorscene import POINTS

    by_id = {o["id"]: o for o in objects}

    def sub(v):
        if isinstance(v, dict):
            return {k: sub(x) for k, x in v.items()}
        if isinstance(v, list):
            return [sub(x) for x in v]
        if isinstance(v, str) and v.startswith("@id:"):
            return names[v[4:]]
        if isinstance(v, str) and v.startswith("@name:"):
            return by_id[names[v[6:]]]["name"]
        return v

    out = []
    for op in ops:
        op = sub(op)
        if op["op"] == "@resize":
            o = by_id[op["id"]]
            w, h = op["size"]
            px, py = POINTS[op["keep"]]
            box = {
                "x": round(o["x"] + px * (o["w"] - w), 6),
                "y": round(o["y"] + py * (o["h"] - h), 6),
                "w": w,
                "h": h,
            }
            out.append({"op": "set", "id": op["id"], "set": box})
        elif op["op"] == "@set_kinds":
            out += [
                {"op": "set", "id": names[i["name"]], "set": op["set"]}
                for i in items
                if i["kind"] in op["kinds"]
            ]
        else:
            out.append(op)
    return out


# ------------------------------------------------------------------ 对象 → 判据


def _center(o: dict) -> tuple[float, float]:
    return (o["x"] + o["w"] / 2, o["y"] + o["h"] / 2)


def view(o: dict, name: str, kind: str | None = None) -> dict:
    """一个排版对象读成 `hx_predicates` 认的条目样子（只含看得见的东西）。"""
    out = {
        "name": name,
        "kind": kind or o["type"],
        "shape": o.get("shape"),
        "size_mm": [round(o["w"], 4), round(o["h"], 4)],
        "text": o.get("text"),
        "fill": o.get("fill"),
        "color": o.get("color"),
        "strokePt": o.get("strokePt"),
        "head": o.get("head"),
    }
    return {k: v for k, v in out.items() if v is not None}


def match(start: dict, names: dict[str, str], final: list[dict]):
    """`(起点 {条目名: 对象}, 最终 {条目名: 对象}, 多出来的对象, 重建过的条目名)`。先按 id 认；id 没了而有同名新对象 = 删了重画，按名认并记下。"""
    start_by = {o["id"]: o for o in start["objects"]}
    s = {n: start_by[i] for n, i in names.items()}
    tagged = [o for o in start["objects"] if o["id"] not in set(names.values())]
    s |= {f"{USER_TAG_NAME}{k}": o for k, o in enumerate(tagged)}
    final_by = {o["id"]: o for o in final}
    g = {n: final_by[o["id"]] for n, o in s.items() if o["id"] in final_by}
    fresh = [o for o in final if o["id"] not in start_by]
    rebuilt = []
    for n, o in s.items():
        if n in g:
            continue
        same = [
            f
            for f in fresh
            if f.get("type") == o.get("type")
            and str(f.get("name", "")).split(" · ")[-1] in (n, str(o.get("name")).split(" · ")[-1])
        ]
        if len(same) == 1:
            g[n] = same[0]
            fresh.remove(same[0])
            rebuilt.append(n)
    return s, g, fresh, rebuilt


def _points(o: dict) -> list[tuple[float, float]]:
    from tavotto.engine import anchorfollow

    return anchorfollow._arrow_ends(o) if o.get("type") == "arrow" else [_center(o)]  # noqa: SLF001


def _expected(start_objs: list[dict], final: list[dict], sobj: dict) -> dict:
    """锚着别人的对象按引线跟随**应当**在哪：它自己退回起点样子，别的全按最终排版，只让它跟。"""
    from tavotto.engine import anchorfollow

    hybrid = [o for o in final if o.get("id") != sobj["id"]] + [sobj]
    fixed = {o["id"] for o in hybrid} - {sobj["id"]}
    got = anchorfollow.follow(start_objs, hybrid, fixed=fixed).get(sobj["id"])
    if not got:
        return sobj
    return {k: v for k, v in {**sobj, **got}.items() if v is not None}


def _far(a, b) -> bool:
    return abs(a[0] - b[0]) > POS_TOL_MM or abs(a[1] - b[1]) > POS_TOL_MM


def _final_check(spec: dict, s: dict, g: dict) -> tuple[bool, str]:
    from tavotto.engine.vectorscene import POINTS

    t = spec["t"]
    names = spec.get("names") or [spec.get("name")]
    if (
        t == "run_kept"
    ):  # 一串珠子缩短：剩下的是原来连着的一段，样子和位置都没变（从哪一端去掉都行）
        left = [i for i, n in enumerate(names) if n in g]
        if not left or left[-1] - left[0] + 1 != len(left):
            return False, f"剩下的不是连着的一段：{[names[i] for i in left]}"
        off = [
            names[i]
            for i in left
            if _far(_center(s[names[i]]), _center(g[names[i]]))
            or any(abs(s[names[i]][k] - g[names[i]][k]) > SIZE_TOL_MM for k in ("w", "h"))
            or any(s[names[i]].get(k) != g[names[i]].get(k) for k in ("fill", "color", "strokePt"))
        ]
        return not off, f"剩下的被改过：{off}" if off else "剩下的是原来连着的一段"
    missing = [n for n in [*names, *([spec["ref"]] if "ref" in spec else [])] if n not in g]
    if missing:
        return False, f"找不到对象 {missing}"
    bad = []
    for n in names:
        if t == "size_kept":
            got, want = (g[n]["w"], g[n]["h"]), (s[n]["w"], s[n]["h"])
        elif t == "center_rel":
            d = spec.get("d", [0, 0])
            c, r = _center(g[n]), _center(g[spec["ref"]])
            got, want = (c[0] - r[0], c[1] - r[1]), tuple(d)
        elif t == "moved_by":
            a, b = _center(s[n]), _center(g[n])
            got, want = (b[0] - a[0], b[1] - a[1]), tuple(spec["d"])
        else:  # center_kept / point_kept
            px, py = POINTS[spec.get("point", "center")]
            got = (g[n]["x"] + px * g[n]["w"], g[n]["y"] + py * g[n]["h"])
            want = (s[n]["x"] + px * s[n]["w"], s[n]["y"] + py * s[n]["h"])
        axes = [spec["axis"]] if "axis" in spec else [0, 1]
        if any(abs(got[i] - want[i]) > POS_TOL_MM for i in axes):
            bad.append(f"{n} {tuple(round(v, 2) for v in got)}≠{tuple(round(v, 2) for v in want)}")
    return not bad, "；".join(bad) or f"{t} 达标"


def judge(task: dict, start: dict, names: dict[str, str], items: list[dict], final: list[dict]):
    """从最终排版对象判一道 C 题。`start` = `land` 回的画布，`items` = 起点条目批。"""
    s, g, fresh, rebuilt = match(start, names, final)
    kinds = {i["name"]: i["kind"] for i in items}
    sv = [view(o, n, kinds.get(n)) for n, o in s.items()]
    gv = [view(o, n, kinds.get(n)) for n, o in g.items()]
    gv += [view(o, str(o.get("name") or o["id"]).split(" · ")[-1]) for o in fresh]
    checks = []

    def add(t: str, ok: bool, detail: str, category: str) -> None:
        checks.append({"t": t, "ok": bool(ok), "detail": detail, "category": category})

    for spec in task["predicates"]:
        if not spec.get("items_only"):  # 条目写法上的判据（offset_mm…）对象上没有，由 `final` 顶替
            add(spec["t"], *P.PREDICATES[spec["t"]](spec, sv, gv), spec.get("category", PARAM))
    for spec in task.get("final") or []:
        add(spec["t"], *_final_check(spec, s, g), spec.get("category", PARAM))

    exempt = set(task.get("may_touch") or [])
    style: dict[str, set] = {}
    for spec in task["predicates"]:
        if spec["t"] == "fill_equals":
            style.setdefault(spec["name"], set()).add("fill")
        elif spec["t"] == "stroke_min":
            for n, k in kinds.items():
                if k in ("shape", "arrow", "frame"):
                    style.setdefault(n, set()).add("strokePt")
        elif "name" in spec:
            exempt.add(spec["name"])
    allow_add = {
        p["kind"] for p in task["predicates"] if p["t"] == "count_delta" and p["delta"] > 0
    }

    dropped = [n for n in s if n not in g and n not in exempt]
    add("nothing_dropped", not dropped, f"被删：{dropped}" if dropped else "起点的对象都还在", COLLATERAL)  # fmt: skip
    extra = [str(o.get("name") or o["id"]) for o in fresh if o.get("type") not in allow_add]
    add("nothing_extra", not extra, f"多出：{extra}" if extra else "没有多出来的对象", COLLATERAL)

    changed, lagging = [], []
    for n, a in s.items():
        b = g.get(n)
        if b is None or n in exempt:
            continue
        skip = _NOT_COMPARED | style.get(n, set())
        fields = sorted(k for k in (set(a) | set(b)) - skip if a.get(k) != b.get(k))
        if a.get("type") not in ("text", "arrow"):
            fields += [k for k in ("w", "h") if abs(a[k] - b[k]) > SIZE_TOL_MM]
        if fields:
            changed.append(f"{n}:{'/'.join(fields)}")
        anchored = bool((a.get("anchor") or {}).get("anchors"))
        want = _expected(start["objects"], final, a) if anchored else a
        for p0, pw, pg in zip(_points(a), _points(want), _points(b), strict=True):
            if not _far(pw, pg):
                continue
            if _far(p0, pw):
                lagging.append(n)
            else:
                changed.append(f"{n}:位置")
            break
    add("others_unchanged", not changed, f"被改：{changed}" if changed else "没点名的对象原样", COLLATERAL)  # fmt: skip
    add("leaders_follow", not lagging, f"没跟上目标：{lagging}" if lagging else "锚着的对象都跟上了", LINKAGE)  # fmt: skip
    return {"ok": all(c["ok"] for c in checks), "checks": checks, "rebuilt": rebuilt}


# ------------------------------------------------------------------ 归因


def classify(
    checks: list[dict],
    *,
    hard_fail: list | None = None,
    wrote: bool = True,
    error_codes: set | list = (),
    tool_error: bool = False,
) -> dict | None:
    """失败归因 → `{"category": 主类, "all": [...]}`；没失败回 None。`wrote` = 排版比起点有变化。

    一个字都没写进去时，判据全挂只是「没做」的后果：按为什么没写归类（工具 / 额度 → 核对门 → 参数没改对）。"""
    cats = {c["category"] for c in checks if not c["ok"]}
    if hard_fail:
        cats.add(STRUCTURE)
    failed = bool(cats) or tool_error
    if not failed:
        return None
    if tool_error or "drawing_budget_exhausted" in error_codes:
        cats.add(TOOL)
    if not wrote:
        if TOOL in cats:
            cats = {TOOL}
        elif GATE_CODES & set(error_codes):
            cats = {GATE}
        else:  # 什么都没做：C 题是参数没改对，A / B 是画错结构（没画出来）
            cats = {STRUCTURE} if STRUCTURE in cats else {PARAM}
    main = next(c for c in PRIORITY if c in cats)
    return {"category": main, "all": [c for c in PRIORITY if c in cats]}
