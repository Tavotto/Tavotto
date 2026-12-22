"""评测集（ADR 0223 第 1 期）的入口。**不叫任何模型**：Aref / Mut 都是模拟与接线，记 `simulated: true`。

    TAVOTTO_FONTS_DIR=<批准字体目录> EVAL_RESULTS=results/<日期-标签> \\
    python scripts/eval/harness/hx_run.py list
    python scripts/eval/harness/hx_run.py run Aref [--no-perturb] [--only 题号]   # 标准答案走一遍评分：核对门过、组成 F1 / 轮廓 IoU / SSIM 满分，并量参数扰动与配方占比
    python scripts/eval/harness/hx_run.py run Mut  [--only 参考图号]               # 评分自检：故意写坏的变形必须被判低分（拦不下 = 评分有洞）
    python scripts/eval/harness/hx_run.py run Loop [--only 参考图号]               # 画—看—改闭环的工具层接线自检（ADR 0223 第 2 期）：真 plan → apply → render + 额度，不叫模型
    python scripts/eval/harness/hx_run.py run Replicate [--only 参考图号]          # B 类参考图复刻的工具层接线自检（ADR 0223 第 4 期）：真 attach → outline → plan → apply → render（对照图）→ finish，模拟「模型」，不叫任何真模型
    python scripts/eval/harness/hx_run.py run Edit [--only 题号]                  # C 类改参数的工具层接线自检：标准答案判成功、反例判失败且主类对得上，不叫模型
    python scripts/eval/harness/hx_run.py judge <文件.jsonl>                      # 给模型产出的批评分：每行 {"task": 题号, "items": [条目…]}（真模型接上以后用）
    python scripts/eval/harness/hx_run.py report

C 类题在 `judge` 里吃修改后的**完整条目批**；接线自检（`run Edit`）与真模型（`hx_agent.py`）改排版对象、从最终对象判（`hx_edit`）。结果每次运行一行 JSONL，存 `EVAL_RESULTS`（缺省 `results/`）。
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
RESULTS = Path(os.environ.get("EVAL_RESULTS") or (HERE / "results"))

import hx_common as C  # noqa: E402
import hx_edit as E  # noqa: E402
import hx_predicates as P  # noqa: E402
import hx_score as S  # noqa: E402

for _stream in (
    sys.stdout,
    sys.stderr,
):  # Windows 上被捕获 / 重定向时钉成 UTF-8（tests/test_windows_regressions.py）
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


def load_corpus() -> dict:
    return json.loads((HERE / "corpus.json").read_text(encoding="utf-8"))


def _refs(corpus: dict) -> dict:
    return {r["id"]: r for r in corpus["refs"]}


def truth_items(corpus: dict, task: dict) -> list[dict]:
    if task["type"] == "C":
        return task["reference"]
    return _refs(corpus)[task["ref"]][task.get("truth", "items")]


def _ref_of(corpus: dict, task: dict) -> dict:
    """题目的参考图；自带起点的 C 题没有参考图，按原生风格算。"""
    return _refs(corpus)[task["ref"]] if task.get("ref") else {"style": "native"}


def _gate(canvas: dict, items: list[dict]) -> tuple[dict, list[dict]]:
    res = C.propose(canvas, items)
    ok = bool(res.get("ok"))
    tag = canvas["objects"][0] if canvas["objects"] else None
    kept = tag is None or tag in (res.get("objects") or [])
    rec = {
        "ok": ok and kept,
        "plan_ok": ok,
        "originals_kept": kept,
        "code": res.get("code"),
        "errors": res.get("errors"),
    }
    if not ok:
        rec["why"] = _why(res)
    have = {o.get("id") for o in canvas["objects"]}
    # 只回新铺出来的对象：画布上原有的（用户那个「Fig. 1」标签）不进渲染与指标，否则它的位置会混进轮廓 IoU
    return rec, [o for o in (res.get("objects") or []) if o.get("id") not in have]


def _why(res: dict) -> str:
    """失败原因一句话：引擎的错误码 + 点名的字段，或没过的核对（检查名 + 对象名）。"""
    errs = res.get("errors") or []
    if errs and errs[0].get("code") != "checks_failed":
        return "; ".join(f"{e.get('code')}:{e.get('field') or ''}" for e in errs[:3])
    names = {o.get("id"): o.get("name") for o in res.get("changed") or []}
    bad = [
        f"{f.get('check')}:{names.get(f.get('item'), f.get('item'))}"
        for f in res.get("facts") or []
        if f.get("status") == "fail"
    ]
    return "checks_failed " + ", ".join(bad[:4])


def score(corpus: dict, task: dict, items: list[dict], *, perturb: bool = True) -> dict:
    """一份产出 → 一条记录（各指标并列，不合成总分）。"""
    import hx_render

    canvas = corpus["canvas"]
    t0 = time.time()
    ref = _ref_of(corpus, task)
    truth = truth_items(corpus, task)
    gate, objs = _gate(canvas, items)
    rec: dict = {
        "task": task["id"],
        "type": task["type"],
        "tier": task["tier"],
        "style": ref.get("style", "native"),
    }
    rec["gate"] = gate
    if not gate["ok"]:  # 硬门：不过 = 0 分，不看别的
        rec.update(success=False, wall_s=round(time.time() - t0, 2))
        return rec
    foreign = ref.get("style") == "foreign" and task["type"] != "C"
    if foreign:  # 外来风格：组成按 expect 清单，图像指标比参考图 PNG 本身
        rec["composition"] = S.composition_expect(ref["expect"], items)
        tgray = S.png_gray(HERE / ref["png"])
    else:
        rec["composition"] = S.composition(truth, items)
        _, tobjs = _gate(canvas, truth)
        tgray = S.objects_gray(tobjs, canvas["page"], hx_render)
    rec["shape"] = S.shape_similarity(tgray, S.objects_gray(objs, canvas["page"], hx_render))
    rec["editability"] = S.editability(items, objs)
    rec["audit"] = S.audit(objs, canvas["page"])
    rec["glyph_share"] = S.glyph_share(objs)  # 中性记录，不是加分项
    if perturb:
        rec["perturbation"] = S.perturbation(
            items, {}, lambda it: (lambda g: (g["ok"], g.get("why", "")))(_gate(canvas, it)[0])
        )
    rec["recognisable"] = S.NOT_APPLICABLE_RECOG
    hard = rec["audit"]["hard_fail"]
    if task["type"] == "C":
        got = P.evaluate(task, E.start_items(corpus, task), items)
        rec["predicates"] = got["checks"]
        rec["success"] = got["ok"] and not hard
    else:
        rec[
            "success"
        ] = not hard  # A / B：过门且没有硬失败即「画出来了」；好不好是上面那些并列指标，不在这里定
    rec["wall_s"] = round(time.time() - t0, 2)
    return rec


def _write(name: str, recs: list[dict]) -> Path:
    RESULTS.mkdir(parents=True, exist_ok=True)
    p = RESULTS / f"{name}.jsonl"
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs), encoding="utf-8")
    return p


def cmd_list(_a) -> int:
    c = load_corpus()
    for t in c["tasks"]:
        print(f"{t['id']:34s} {t['type']} {t['tier']:8s} {t['instruction'][:44]}")
    print(f"共 {len(c['refs'])} 张参考图、{len(c['tasks'])} 题")
    return 0


def cmd_aref(a) -> int:
    c = load_corpus()
    recs = []
    for t in c["tasks"]:
        if a.only and t["id"] != a.only:
            continue
        # 同一张参考图的 A / B 标准答案相同，扰动只在 A 上量一次
        r = score(c, t, truth_items(c, t), perturb=(not a.no_perturb and t["type"] != "B"))
        r["simulated"] = True
        recs.append(r)
        pz = r.get("perturbation") or {}
        print(
            f"{t['id']:34s} gate={'ok' if r['gate']['ok'] else 'FAIL'} "
            f"F1={r.get('composition', {}).get('f1')} IoU={r.get('shape', {}).get('edge_iou')} SSIM={r.get('shape', {}).get('ssim')} "
            f"扰动={(str(pz['passed']) + '/' + str(pz['n'])) if pz else '-'} 易编辑: 锚点占比={r.get('editability', {}).get('anchoring', {}).get('relative_share')} 硬失败={len(r.get('audit', {}).get('hard_fail', []))} success={r['success']}"
        )
    print("->", _write("Aref", recs))
    return 0 if all(r["success"] for r in recs) else 1


# ------------------------------------------------------------------ 变形（评分自检）


def _refers(it: dict, name: str) -> bool:
    return (
        f'"name": "{name}"' in json.dumps(it, ensure_ascii=False)
        or (it.get("embed") or {}).get("membrane") == name
    )


def _closure(items: list[dict], names: set[str]) -> set[str]:
    """删掉 `names` 之后还会悬空的条目一并删（锚在它们上面的零件 / 标签 / 箭头，以及嵌在它上面的蛋白），传递闭包。"""
    out = set(names)
    grew = True
    while grew:
        grew = False
        for it in items:
            if it["name"] not in out and any(_refers(it, n) for n in out):
                out.add(it["name"])
                grew = True
    return out


def mutants(items: list[dict]) -> list[dict]:
    """`{name, items, expect}`；`expect` = 这个变形必须让哪类指标变低：`composition`（组成 F1）/ `shape`（轮廓 IoU 或 SSIM）/ `gate`（核对门或硬失败审计不过）。"""
    out = []
    texts = [it for it in items if it.get("kind") == "text"]
    if texts:
        drop = _closure(items, {texts[0]["name"]})
        out.append(
            {
                "name": "drop-label",
                "items": [i for i in items if i["name"] not in drop],
                "expect": "composition",
            }
        )
    shapes = [it for it in items if it.get("kind") == "shape" and it["name"] not in {"frm"}]
    leafish = [it for it in shapes if "_" not in it["name"]]
    if leafish:
        g = leafish[-1]
        drop = _closure(items, {g["name"]})
        out.append(
            {
                "name": "drop-part",
                "items": [i for i in items if i["name"] not in drop],
                "expect": "composition",
            }
        )
        m = copy.deepcopy(items)
        tgt = next(i for i in m if i["name"] == g["name"])
        tgt["shape"] = "rect" if tgt.get("shape") != "rect" else "ellipse"
        out.append({"name": "swap-shape", "items": m, "expect": "composition"})
    movable = [
        it
        for it in shapes
        if isinstance(it.get("at"), dict)
        and "offset_mm" in it["at"]
        and _anchor_name(it["at"]) not in (None, "frm")
    ]
    if movable:
        m = copy.deepcopy(items)
        tgt = next(i for i in m if i["name"] == movable[0]["name"])
        ox, oy = tgt["at"]["offset_mm"]
        tgt["at"]["offset_mm"] = [ox + 9, oy + 7]
        out.append({"name": "shift-part", "items": m, "expect": "shape"})
    if shapes:
        m = copy.deepcopy(items)
        m.append(
            {
                "kind": "text",
                "name": "stray",
                "text": "杂项",
                "at": A(shapes[0]["name"], "center"),
                "attach": "center",
                "frame": "frm",
                "sizePt": 7,
            }
        )
        out.append({"name": "label-on-part", "items": m, "expect": "gate"})
    if texts:
        m = copy.deepcopy(items)
        t = texts[-1]["name"]
        m.append(
            {
                "kind": "arrow",
                "name": "through",
                "from": A(t, "w", (-6, 0)),
                "to": A(t, "e", (6, 0)),
                "head": "end",
                "frame": "frm",
            }
        )
        out.append({"name": "arrow-through-label", "items": m, "expect": "gate"})
    return out


def _anchor_name(pos: dict):
    return (((pos.get("anchor") or {}).get("item")) or {}).get("name")


A = C.A


def cmd_mut(a) -> int:
    import hx_render

    c = load_corpus()
    canvas = c["canvas"]
    recs, holes = [], 0
    for r in c["refs"]:
        if a.only and r["id"] != a.only:
            continue
        truth = r["items"]
        _, tobjs = _gate(canvas, truth)
        tgray = S.objects_gray(tobjs, canvas["page"], hx_render)
        for m in mutants(truth):
            gate, objs = _gate(canvas, m["items"])
            hard = S.audit(objs, canvas["page"])["hard_fail"] if gate["ok"] else []
            rec = {
                "ref": r["id"],
                "mutant": m["name"],
                "expect": m["expect"],
                "gate_ok": gate["ok"],
                "simulated": True,
            }
            if gate["ok"]:
                comp = S.composition(truth, m["items"])
                sim = S.shape_similarity(tgray, S.objects_gray(objs, canvas["page"], hx_render))
                rec.update(f1=comp["f1"], edge_iou=sim["edge_iou"], ssim=sim["ssim"])
            if m["expect"] == "gate":
                status = "caught" if (not gate["ok"] or hard) else "hole"
            elif not gate["ok"]:
                status = (
                    "unlanded"  # 铺不出来（被核对门拦下）：这次没法量指标，单列，不算拦下也不算漏
                )
            elif m["expect"] == "composition":
                status = "caught" if rec["f1"] < 1.0 else "hole"
            else:
                status = "caught" if (rec["edge_iou"] < 1.0 or rec["ssim"] < 1.0) else "hole"
            rec["status"] = status
            holes += status == "hole"
            recs.append(rec)
            print(
                f"{r['id']:24s} {m['name']:18s} 期望 {m['expect']:11s} {status:8s} { ({k: rec.get(k) for k in ('gate_ok', 'f1', 'edge_iou', 'ssim')}) }"
            )
    from collections import Counter

    print(dict(Counter(x["status"] for x in recs)))
    print(f"{len(recs)} 个变形，{holes} 个漏了 ->", _write("Mut", recs))
    return 1 if holes else 0


def cmd_judge(a) -> int:
    c = load_corpus()
    tasks = {t["id"]: t for t in c["tasks"]}
    recs = []
    for line in Path(a.file).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        r = score(c, tasks[row["task"]], row["items"], perturb=not a.no_perturb)
        r["simulated"] = False
        recs.append(r)
        print(r["task"], "success=", r["success"])
    print("->", _write(Path(a.file).stem + "-judged", recs))
    return 0


def cmd_loop(a) -> int:
    """闭环的工具层接线自检（**不叫任何模型、不起 Chrome**）：每张参考图的标准答案经插件的真工具层走一遍
    `tavotto_layout_scene → edit_plan → edit_apply → layout_render`，核对额度随回包一步步减少（方案 -1、写入 -1、截图 -1），
    再对一张图做「额度用完」演练：第 7 轮方案、第 3 次写入、第 13 张截图都被结构化拒绝，且给出下一步。记 `simulated: true`。"""
    import tempfile

    sys.path.insert(0, str(HERE.parents[2] / "codex-plugin" / "mcp"))
    from tavotto.engine import atomicio, drawingsession as ds

    c = load_corpus()
    recs = []
    for r in c["refs"]:
        if a.only and r["id"] != a.only:
            continue
        ds.reset()
        t0 = time.time()
        with tempfile.TemporaryDirectory(prefix="tavotto-hx-loop-") as tmp:
            proj = Path(tmp)
            store = proj / "tavottofile"
            store.mkdir()
            canvas = copy.deepcopy(c["canvas"])
            doc = {
                "schema": 3,
                "project": {"id": "p_hxloop01", "name": "t"},
                "canvases": [{**canvas, "guides": []}],
                "activeCanvasId": canvas["id"],
                "createdAt": 0,
                "updatedAt": 0,
            }
            atomicio.write_json(store / "排版.json", doc, indent=1)
            rec = {"ref": r["id"], "simulated": True, **_loop_one(proj, r, ds)}
        rec["wall_s"] = round(time.time() - t0, 2)
        recs.append(rec)
        print(
            f"{r['id']:28s} plan={rec.get('plan_ok')} apply={rec.get('apply_ok')} render={rec.get('render_ok')} 额度={rec.get('budget')}"
        )
    ref0 = next((x for x in c["refs"] if not a.only or x["id"] == a.only), None)
    if ref0 is not None:
        ds.reset()
        with tempfile.TemporaryDirectory(prefix="tavotto-hx-loop-") as tmp:
            proj = Path(tmp)
            (proj / "tavottofile").mkdir()
            canvas = copy.deepcopy(c["canvas"])
            atomicio.write_json(
                proj / "tavottofile" / "排版.json",
                {
                    "schema": 3,
                    "project": {"id": "p_hxloop01", "name": "t"},
                    "canvases": [{**canvas, "guides": []}],
                    "activeCanvasId": canvas["id"],
                    "createdAt": 0,
                    "updatedAt": 0,
                },
                indent=1,
            )
            drill = _loop_drill(proj, ref0, ds)
        recs.append({"drill": True, "simulated": True, **drill})
        print("额度用完演练：", drill)
    print("->", _write("Loop", recs))
    ok = all(
        x.get("ok", x.get("plan_ok") and x.get("apply_ok") and x.get("render_ok")) for x in recs
    )
    return 0 if ok else 1


def _tool(proj: Path, name: str, **args):
    from tavotto_mcp import server

    return server.call_tool(name, {"project_path": str(proj), "layout": "排版", **args})


def _loop_one(proj: Path, r: dict, ds) -> dict:
    os.environ["TAVOTTO_MCP_ROOTS"] = str(proj)
    scene = _tool(proj, "tavotto_layout_scene")["structuredContent"]
    ops = [{"op": "add", "items": r["items"]}]
    plan = _tool(proj, "tavotto_layout_edit_plan", ops=ops, base_revision=scene["base_revision"])
    psc = plan.get("structuredContent") or {}
    out = {
        "plan_ok": "isError" not in plan and bool(psc.get("ok")),
        "plan_budget": psc.get("drawing"),
    }
    if not out["plan_ok"]:
        return out
    apply = _tool(
        proj,
        "tavotto_layout_edit_apply",
        ops=ops,
        base_revision=scene["base_revision"],
        echo_digest=psc["echo_digest"],
    )
    asc = apply.get("structuredContent") or {}
    out["apply_ok"] = bool(asc.get("written"))
    rend = _tool(proj, "tavotto_layout_render")
    rsc = rend.get("structuredContent") or {}
    imgs = [b for b in rend.get("content", []) if b.get("type") == "image"]
    out["render_ok"] = (
        "isError" not in rend
        and len(imgs) == 1
        and rsc.get("facts", {}).get("objects_total", 0) > 0
    )
    out["facts_objects"] = rsc.get("facts", {}).get("objects_total")
    out["budget"] = rsc.get("drawing")
    d = out["budget"] or {}
    out["budget_ok"] = (d.get("rounds_left"), d.get("writes_left"), d.get("renders_left")) == (
        ds.ROUNDS_MAX - 1,
        ds.WRITES_MAX - 1,
        ds.RENDERS_MAX - 1,
    )
    out["plan_ok"] = out["plan_ok"] and out["budget_ok"]
    return out


def _loop_drill(proj: Path, r: dict, ds) -> dict:
    os.environ["TAVOTTO_MCP_ROOTS"] = str(proj)
    res = {}
    bad = [{"op": "nope"}]
    for _ in range(ds.ROUNDS_MAX):
        scene = _tool(proj, "tavotto_layout_scene")["structuredContent"]
        _tool(proj, "tavotto_layout_edit_plan", ops=bad, base_revision=scene["base_revision"])
    seventh = _tool(proj, "tavotto_layout_edit_plan", ops=bad, base_revision=scene["base_revision"])
    res["seventh_plan_refused"] = (
        seventh.get("isError") is True and seventh["structuredContent"].get("kind") == "rounds"
    )
    res["only_one_fallback_left"] = (
        seventh["structuredContent"].get("fallback_rejected") == ["补丁 nope"]
        and seventh["structuredContent"]["drawing"]["fallback_left"] is True
        and "best_version" not in seventh["structuredContent"]
    )
    for _ in range(ds.RENDERS_MAX):
        _tool(proj, "tavotto_layout_render")
    over = _tool(proj, "tavotto_layout_render")
    res["thirteenth_render_refused"] = (
        over.get("isError") is True and over["structuredContent"].get("kind") == "renders"
    )
    res.update(_best_version_drill(proj, r, ds))
    res["ok"] = all(res.values())
    return res


def _best_version_drill(proj: Path, r: dict, ds) -> dict:
    """额度用完时的「交付最好的一版」+ 会话级回到开始（ADR 0223 §3.4 / §3.5）：标准答案核过一轮 → 其余轮乱写 → 第 7 轮被拒、
    回包带 best_version → 原样交给现有 edit_apply 写入 → 回到开始后排版与开始前逐字节一致。"""
    from tavotto.engine import layoutannotate as la

    ds.reset()
    res: dict = {}
    before = la.open_layout(proj, "排版").revision
    scene = _tool(proj, "tavotto_layout_scene")["structuredContent"]
    ops = [{"op": "add", "items": r["items"]}]
    good = _tool(proj, "tavotto_layout_edit_plan", ops=ops, base_revision=scene["base_revision"])
    if not (good.get("structuredContent") or {}).get("ok"):
        return {"best_version_given": False}
    for _ in range(ds.ROUNDS_MAX - 1):
        _tool(
            proj,
            "tavotto_layout_edit_plan",
            ops=[{"op": "nope"}],
            base_revision=scene["base_revision"],
        )
    over = _tool(
        proj, "tavotto_layout_edit_plan", ops=[{"op": "nope"}], base_revision=scene["base_revision"]
    )
    bv = (over.get("structuredContent") or {}).get("best_version") or {}
    res["best_version_given"] = bv.get("source") == "candidate" and bv.get("ops") == ops
    if not res["best_version_given"]:
        return res
    done = _tool(
        proj,
        "tavotto_layout_edit_apply",
        ops=bv["ops"],
        base_revision=bv["base_revision"],
        echo_digest=bv["echo_digest"],
    )
    res["best_version_written"] = bool((done.get("structuredContent") or {}).get("written"))
    back = _tool(proj, "tavotto_layout_annotate_undo", session=True)
    res["rewind_to_start"] = (
        "isError" not in back and la.open_layout(proj, "排版").revision == before
    )
    return res


# ------------------------------------------------------------------ C 类：改参数的工具层接线（标准答案与反例，不叫模型）


def make_edit_project(corpus: dict, task: dict, dest: Path):
    """C 题的临时项目：起点落进排版文件。回 `(画布, {条目名: 对象 id})`。"""
    from tavotto.engine import atomicio

    canvas, names = E.land(corpus, task)
    (dest / "tavottofile").mkdir(parents=True, exist_ok=True)
    atomicio.write_json(
        dest / "tavottofile" / "排版.json",
        {
            "schema": 3,
            "project": {"id": "p_hxedit01", "name": "t"},
            "canvases": [{**canvas, "guides": []}],
            "activeCanvasId": canvas["id"],
            "createdAt": 0,
            "updatedAt": 0,
        },
        indent=1,
    )
    return canvas, names


def run_edit(corpus: dict, task: dict, ops: list) -> dict:
    """一串操作经真工具层 `scene → edit_plan → edit_apply → render` 改起点排版，再从最终对象判。"""
    import tempfile

    from tavotto.engine import drawingsession as ds, layoutannotate as la

    ds.reset()
    with tempfile.TemporaryDirectory(prefix="tavotto-hx-edit-") as tmp:
        proj = Path(tmp)
        canvas, names = make_edit_project(corpus, task, proj)
        os.environ["TAVOTTO_MCP_ROOTS"] = str(proj)
        items = E.start_items(corpus, task)
        real = E.resolve_ops(ops, canvas["objects"], names, items)
        scene = _tool(proj, "tavotto_layout_scene")["structuredContent"]
        plan = _tool(
            proj, "tavotto_layout_edit_plan", ops=real, base_revision=scene["base_revision"]
        )
        psc = plan.get("structuredContent") or {}
        rec: dict = {"plan_ok": "isError" not in plan and bool(psc.get("ok"))}
        rec["apply_ok"] = rec["render_ok"] = False
        if rec["plan_ok"]:
            done = _tool(
                proj,
                "tavotto_layout_edit_apply",
                ops=real,
                base_revision=scene["base_revision"],
                echo_digest=psc["echo_digest"],
            )
            rec["apply_ok"] = bool((done.get("structuredContent") or {}).get("written"))
            rend = _tool(proj, "tavotto_layout_render")
            rec["render_ok"] = "isError" not in rend
        else:
            rec["why"] = [e.get("code") for e in psc.get("errors") or []] or str(psc)[:300]
        final = la.open_layout(proj, "排版").doc["canvases"][0]["objects"]
    ds.reset()
    got = E.judge(task, canvas, names, items, final)
    hard = _new_hard_fails(canvas, final)
    rec.update(checks=got["checks"], hard_fail=hard, success=got["ok"] and not hard)
    codes = {e.get("code") for e in psc.get("errors") or []} if not rec["plan_ok"] else set()
    rec["failure"] = E.classify(
        got["checks"], hard_fail=hard, wrote=final != canvas["objects"], error_codes=codes
    )
    return rec


def _new_hard_fails(canvas: dict, final: list[dict]) -> list[str]:
    """改出来的硬失败（起点本来就有的不算在这次头上）。"""
    was = set(S.audit(canvas["objects"], canvas["page"])["hard_fail"])
    return [x for x in S.audit(final, canvas["page"])["hard_fail"] if x not in was]


def cmd_edit(a) -> int:
    """C 类接线自检（**不叫任何模型**）：每题的标准答案补丁必须判成功；每个反例必须判失败、主类对得上。记 `simulated: true`。"""
    sys.path.insert(0, str(HERE.parents[2] / "codex-plugin" / "mcp"))
    c = load_corpus()
    recs = []
    for t in c["tasks"]:
        if t["type"] != "C" or (a.only and t["id"] != a.only):
            continue
        cases = [
            {"name": "标准答案", "category": None, "ops": t["solution"]},
            *t["counterexamples"],
        ]
        for case in cases:
            t0 = time.time()
            r = run_edit(c, t, case["ops"])
            got = (r["failure"] or {}).get("category")
            # 反例「核对门没过」= 引擎拒收、一个字没写；其余反例必须真写进去了才算数
            ran = r["plan_ok"] and r["apply_ok"] and r["render_ok"]
            if case["category"] == E.GATE:
                ran = not r["plan_ok"]
            ok = ran and r["success"] == (case["category"] is None) and got == case["category"]
            recs.append(
                {
                    "task": t["id"],
                    "case": case["name"],
                    "expect": case["category"],
                    "ok": ok,
                    "simulated": True,
                    **r,
                    "wall_s": round(time.time() - t0, 2),
                }
            )
            bad = [f"{x['t']}: {x['detail']}" for x in r["checks"] if not x["ok"]]
            print(
                f"{t['id']:28s} {case['name']:16s} ok={ok} success={r['success']} 主类={got}"
                + ("" if ok else f" plan={r['plan_ok']} {r.get('why')} {bad} {r['hard_fail']}")
            )
    print(f"{sum(x['ok'] for x in recs)}/{len(recs)} ->", _write("Edit", recs))
    return 0 if recs and all(x["ok"] for x in recs) else 1


# ------------------------------------------------------------------ B 类：参考图复刻的工具层接线（模拟，不叫模型）


def mock_outline(items: list[dict]) -> dict:
    """**模拟的「模型」**：从标准答案条目机械地列一份结构清单（不看图、不是真识别）——只为走通接线。
    组成部分 = 除示意图框以外的每个条目名（名字超长的截断）；箭头 / 连接线两端锚在条目上的写成 connections；文字写成 texts。"""
    names = [str(it["name"])[:40] for it in items if it.get("kind") != "frame"]
    parts = [{"name": n} for n in dict.fromkeys(names)]
    have = {p["name"] for p in parts}

    def anchored(it: dict) -> list[str]:
        out = []
        for key in ("at", "from", "to", "start", "end"):
            ref = it.get(key)
            nm = (((ref or {}).get("anchor") or {}).get("item") or {}).get("name") if ref else None
            if isinstance(nm, str) and nm[:40] in have:
                out.append(nm[:40])
        return out

    conns, texts = [], []
    for it in items:
        if it.get("kind") in ("arrow", "connector"):
            ends = anchored(it)
            if len(ends) >= 2 and ends[0] != ends[1]:
                conns.append({"from": ends[0], "to": ends[1], "kind": str(it.get("kind"))})
        elif it.get("kind") == "text" and isinstance(it.get("text"), str) and it["text"].strip():
            texts.append({"text": it["text"].strip()[:80]})
    out: dict = {"parts": parts[:60]}
    if conns:
        out["connections"] = conns[:80]
    if texts:
        out["texts"] = texts[:60]
    return out


def _replicate_one(proj: Path, corpus: dict, task: dict, ds) -> dict:
    import shutil

    os.environ["TAVOTTO_MCP_ROOTS"] = str(proj)
    ref = _refs(corpus)[task["ref"]]
    items = ref["items"]
    foreign = ref.get("style") == "foreign"
    shutil.copyfile(
        HERE / ref["png"], proj / "参考图.png"
    )  # 临时项目目录里的副本（评测结束整个目录删掉）
    rec: dict = {"task": task["id"], "ref": ref["id"], "style": ref.get("style", "native")}
    att = _tool(proj, "tavotto_reference_attach", path=str(proj / "参考图.png"))
    asc = att.get("structuredContent") or {}
    rec["attach_ok"] = "isError" not in att and bool(asc.get("reference", {}).get("reference_id"))
    rec["attach_image"] = sum(1 for b in att.get("content", []) if b.get("type") == "image") == 1
    d0 = asc.get("drawing") or {}
    rec["attach_free_of_budget"] = (
        d0.get("rounds_left"),
        d0.get("writes_left"),
        d0.get("renders_left"),
    ) == (
        ds.ROUNDS_MAX,
        ds.WRITES_MAX,
        ds.RENDERS_MAX,
    )
    outline = mock_outline(items)
    out = _tool(proj, "tavotto_reference_outline", outline=outline)
    rec["outline_ok"] = "isError" not in out
    scene = _tool(proj, "tavotto_layout_scene")["structuredContent"]
    ops = [{"op": "add", "items": items}]
    plan = _tool(proj, "tavotto_layout_edit_plan", ops=ops, base_revision=scene["base_revision"])
    psc = plan.get("structuredContent") or {}
    rec["plan_ok"] = "isError" not in plan and bool(psc.get("ok"))
    rec["plan_has_outline"] = bool((psc.get("reference") or {}).get("outline"))
    if not rec["plan_ok"]:
        return rec
    done = _tool(
        proj,
        "tavotto_layout_edit_apply",
        ops=ops,
        base_revision=scene["base_revision"],
        echo_digest=psc["echo_digest"],
    )
    dsc = done.get("structuredContent") or {}
    rec["apply_ok"] = bool(dsc.get("written"))
    rec["apply_has_outline"] = bool((dsc.get("reference") or {}).get("outline"))
    rend = _tool(proj, "tavotto_layout_render")
    rsc = rend.get("structuredContent") or {}
    rec["render_sheet"] = "isError" not in rend and bool(rsc.get("reference_sheet"))
    rec["render_has_outline"] = bool((rsc.get("reference") or {}).get("outline"))
    # 模拟的「模型」对照：原生题全部复刻；外来风格的参考图用我们的原生形状近似，如实标 approximated
    cov = [
        {
            "part": p["name"],
            "status": "approximated",
            "note": "参考图是外来画法，这里用原生形状近似",
        }
        if foreign
        else {"part": p["name"], "status": "replicated"}
        for p in outline["parts"]
    ]
    fin = _tool(proj, "tavotto_reference_finish", coverage=cov)
    fsc = fin.get("structuredContent") or {}
    rec["finish_ok"] = "isError" not in fin and fsc.get("total") == len(outline["parts"])
    rec["honest_when_foreign"] = (not foreign) or (
        len(fsc.get("not_replicated") or []) == len(outline["parts"])
        and "只能近似" in fsc.get("honesty_note", "")
    )
    # 评分：同一份条目批过原有评分（核对门 / 硬失败 / 易编辑…），证明复刻流程没有绕开任何核对
    sc = score(corpus, task, items, perturb=False)
    rec["gate_ok"] = bool(sc["gate"]["ok"])
    rec["success"] = bool(sc.get("success"))
    return rec


def cmd_replicate(a) -> int:
    """B 类（按参考图复刻）工具层接线自检：每道 B 题走 `attach → outline → plan → apply → render（对照图）→ finish`，再过原评分。
    「模型」是模拟的（用标准答案批 + 机械列出的清单），记 `simulated: true`；**没有任何真模型调用**。"""
    import tempfile

    sys.path.insert(0, str(HERE.parents[2] / "codex-plugin" / "mcp"))
    from tavotto.engine import atomicio, drawingsession as ds

    c = load_corpus()
    recs = []
    for task in c["tasks"]:
        if task["type"] != "B" or (a.only and task["ref"] != a.only):
            continue
        ds.reset()
        t0 = time.time()
        with tempfile.TemporaryDirectory(prefix="tavotto-hx-rep-") as tmp:
            proj = Path(tmp)
            (proj / "tavottofile").mkdir()
            canvas = copy.deepcopy(c["canvas"])
            atomicio.write_json(
                proj / "tavottofile" / "排版.json",
                {
                    "schema": 3,
                    "project": {"id": "p_hxrep001", "name": "t"},
                    "canvases": [{**canvas, "guides": []}],
                    "activeCanvasId": canvas["id"],
                    "createdAt": 0,
                    "updatedAt": 0,
                },
                indent=1,
            )
            rec = {"simulated": True, **_replicate_one(proj, c, task, ds)}
        rec["wall_s"] = round(time.time() - t0, 2)
        rec["ok"] = all(
            rec.get(k)
            for k in (
                "attach_ok",
                "attach_image",
                "attach_free_of_budget",
                "outline_ok",
                "plan_ok",
                "plan_has_outline",
                "apply_ok",
                "apply_has_outline",
                "render_sheet",
                "render_has_outline",
                "finish_ok",
                "honest_when_foreign",
                "gate_ok",
                "success",
            )
        )
        recs.append(rec)
        print(f"{task['id']:34s} ok={rec['ok']}  {rec['wall_s']}s")
    ds.reset()
    print("->", _write("Replicate", recs))
    return 0 if recs and all(x["ok"] for x in recs) else 1


def _succeeded(r: dict) -> bool:
    """一行算不算成功。真模型行：`success`；旧结果没有这个键的，看 `status == OK`。失败一律计入分母。"""
    if "success" in r:
        return bool(r["success"])
    if "case" in r or "mutant" in r:
        return r.get("status") == "caught"
    return r.get("status") == "OK"


def cmd_report(_a) -> int:
    from collections import Counter

    for p in sorted(RESULTS.glob("*.jsonl")):
        rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
        ok = (lambda r: r.get("ok")) if rows and "case" in rows[0] else _succeeded
        print(
            f"{p.name:30s} {sum(bool(ok(r)) for r in rows)}/{len(rows)}  simulated={all(r.get('simulated') for r in rows)}"
        )
        if p.stem == "Agent":
            cats = Counter(r["failure"]["category"] for r in rows if r.get("failure"))
            unfiled = sum(not _succeeded(r) and not r.get("failure") for r in rows)
            said = [f"{E.LABELS[k]} {cats[k]}" for k in E.PRIORITY if cats[k]]
            if unfiled:
                said.append(f"未归类 {unfiled}")
            if said:
                print("    失败归因：" + "，".join(said))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    r = sub.add_parser("run")
    r.add_argument("mode", choices=["Aref", "Mut", "Loop", "Replicate", "Edit"])
    r.add_argument("--only")
    r.add_argument("--no-perturb", action="store_true")
    j = sub.add_parser("judge")
    j.add_argument("file")
    j.add_argument("--no-perturb", action="store_true")
    sub.add_parser("report")
    a = ap.parse_args()
    if a.cmd == "list":
        return cmd_list(a)
    if a.cmd == "run":
        modes = {"Aref": cmd_aref, "Mut": cmd_mut, "Loop": cmd_loop, "Replicate": cmd_replicate}
        return {**modes, "Edit": cmd_edit}[a.mode](a)
    if a.cmd == "judge":
        return cmd_judge(a)
    return cmd_report(a)


if __name__ == "__main__":
    sys.exit(main())
