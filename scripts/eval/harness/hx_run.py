"""评测集（ADR 0223 第 1 期）的入口。**不叫任何模型**：Aref / Mut 都是模拟与接线，记 `simulated: true`。

    TAVOTTO_FONTS_DIR=<批准字体目录> EVAL_PRO_SRC=<高级版组件源码> EVAL_RESULTS=results/<日期-标签> \\
    python scripts/eval/harness/hx_run.py list
    python scripts/eval/harness/hx_run.py run Aref [--no-perturb] [--only 题号]   # 标准答案走一遍评分：核对门过、组成 F1 / 轮廓 IoU / SSIM 满分，并量参数扰动与配方占比
    python scripts/eval/harness/hx_run.py run Mut  [--only 参考图号]               # 评分自检：故意写坏的变形必须被判低分（拦不下 = 评分有洞）
    python scripts/eval/harness/hx_run.py judge <文件.jsonl>                      # 给模型产出的批评分：每行 {"task": 题号, "items": [条目…]}（真模型接上以后用）
    python scripts/eval/harness/hx_run.py report

C 类题的「产出」是修改后的**完整条目批**（第 2 期有了改参数的工具再换成补丁）。结果每次运行一行 JSONL，存 `EVAL_RESULTS`（缺省 `results/`）。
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
    ref = _refs(corpus)[task["ref"]]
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
        # 没有图元的批不去取图元清单：原生评测不依赖闭源组件（没装高级版也能跑）
        cat = C.catalog() if any(it.get("kind") == "glyph" for it in items) else {}
        rec["perturbation"] = S.perturbation(
            items, cat, lambda it: (lambda g: (g["ok"], g.get("why", "")))(_gate(canvas, it)[0])
        )
    rec["recognisable"] = S.NOT_APPLICABLE_RECOG
    hard = rec["audit"]["hard_fail"]
    if task["type"] == "C":
        got = P.evaluate(task, _refs(corpus)[task["ref"]]["items"], items)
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


def cmd_report(_a) -> int:
    for p in sorted(RESULTS.glob("*.jsonl")):
        rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
        key = "success" if rows and "success" in rows[0] else "status"
        ok = (
            (lambda r: r.get("success"))
            if key == "success"
            else (lambda r: r.get("status") == "caught")
        )
        print(
            f"{p.name:30s} {sum(bool(ok(r)) for r in rows)}/{len(rows)}  simulated={all(r.get('simulated') for r in rows)}"
        )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    r = sub.add_parser("run")
    r.add_argument("mode", choices=["Aref", "Mut"])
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
        return cmd_aref(a) if a.mode == "Aref" else cmd_mut(a)
    if a.cmd == "judge":
        return cmd_judge(a)
    return cmd_report(a)


if __name__ == "__main__":
    sys.exit(main())
