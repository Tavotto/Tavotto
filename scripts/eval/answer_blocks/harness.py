"""ADR 0245 结构块打开条件评测：真实的改图助手提问管线（`changeplan.ask_model`：同一份系统提示、元素表、校验、`call_structured`），
只把连接换成评测用的 OpenCode Go（内置 AI 同款 `deepseek-v4.1-flash`）。

    python scripts/eval/answer_blocks/harness.py run --mode blocks --reps 5 [--split holdout] [--ids hj1,ha1]
    python scripts/eval/answer_blocks/harness.py run --mode plain --reps 2
    python scripts/eval/answer_blocks/harness.py report results/<文件>.jsonl [--plain results/<文件>.jsonl]

`run` 每次调用追加一行到 `results/<mode>-<时间>.jsonl`（含模型原样输出，**完整结果只留本机**，仓库里只提交 `report` 的汇总）。
密钥只从 `~/.config/tavotto-eval/opencode-go.key` 读，不落盘、不打印。图是 `corpus/figs.py` 里的合成图，不含任何用户数据。

`report` 按 ADR 0245「第一期打开条件」逐条判：
  1. 屏幕缺字 = 0：模型原样写在 `answer` 里、本该显示的每一段文字，都要出现在规整后生成的 `reply` 里（编造的配色 id 单独计）；
  2. 编造 id 去掉的项 ≤ 2%（占配色项）；
  3. 退回 ≤ 5%（开结构块却没出结构块，或整次失败）；
  4. 概念题误用结构块 ≤ 10%（主体不是 `text` / 只写结论）；
  5. 四类题（清单 / 配色 / 先问清 / 方案）用上对应结构块 ≥ 80%；
  6. P50 耗时 ≤ Markdown 的 1.5 倍（同一批题，给了 `--plain` 才判）。
第三期（ADR 0245 第七节，`--features vision,fit,journals,steps,looks`）另判：每类题命中 ≥ 80%、带示意的方案题每个方案都有示意 ≥ 80%、
程序算数的三种主体用错题 ≤ 10%、尺寸题的结论引用了算出的缩放比例或字号 ≥ 80%。题目里的 `standard` = 期刊 id，按期刊库组出与桌面端同口径的出版规范块。
`guard` 是每周看护（ADR 0245「看护」）：本周 `report --out` 的结果 + 上周 `guard --out` 的结果 → 连续两周没过的判据；
非空时由每周评测循环发卡请维护者批准，批准后内置 AI 网关下发 `"answer_blocks": "off"`。不调模型。
盲评（agy / 维护者）不在这里，看 `gallery` 子命令导出的页面。
"""

from __future__ import annotations

import argparse
import base64
import copy
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
FOUR = ("checks", "palettes", "ask", "options")
#: 第三期的题类（ADR 0245 第七节）与它们对应的开关
PHASE3 = ("vision", "fit", "journals", "steps", "looks", "relations")
#: 由程序算数的主体：别的题里出现 = 用错（`answerfacts` 只在有数据时才让它们出卡，这里量的是模型挑错）
COMPUTED = ("vision", "fit", "journals", "relations")
#: 不怪结构块的失败（`call_structured` 的结局码）：连不上、超时、额度、认证
INFRA_REASONS = ("transport", "timeout", "quota", "auth", "no_connection")
#: 一周里这类失败超过这个比例 = 没跑完整，不判超线
MAX_INFRA_SHARE = 0.10


def _tasks(split: str | None, ids: set[str] | None) -> list[dict]:
    ts = json.loads((HERE / "tasks.json").read_text(encoding="utf-8"))["tasks"]
    return [t for t in ts if (not split or t["split"] == split) and (not ids or t["id"] in ids)]


def _standard(journal_id: str | None) -> dict | None:
    """期刊 id → 与桌面 `changePlanStandard.standardRules` 同口径的出版规范块（只取第三期用到的几项）。"""
    if not journal_id:
        return None
    from tavotto.engine import journals

    p = journals.journal_profile(journal_id)
    label = {j["journal_id"]: j["label"] for j in journals.list_journals()}[journal_id]
    rules: dict = {}
    for k, v in (
        ("single_column_width_mm", (p.get("widths_mm") or {}).get("single")),
        ("double_column_width_mm", (p.get("widths_mm") or {}).get("double")),
        ("min_font_size_pt", p.get("min_effective_font_size_pt")),
        ("absolute_min_font_size_pt", p.get("absolute_min_font_size_pt")),
        ("min_raster_dpi", p.get("min_raster_dpi")),
    ):
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            rules[k] = v
    return {"name": label, "chosen": True, "journal_id": journal_id, "rules": rules, "issues": []}


def run(args: argparse.Namespace) -> None:
    tmp = Path(tempfile.mkdtemp(prefix="answer-blocks-eval-"))
    os.environ["TAVOTTO_CONFIG_DIR"] = str(tmp / "cfg")
    os.environ["TAVOTTO_DATA_DIR"] = str(tmp / "data")
    from tavotto.engine import ai_connections, changeplan, config, pool

    feats = {"enabled": True}
    if getattr(args, "colormaps", False):  # 第二期色带（单独开关，Desk c-1c88a0466e）
        feats["colormaps"] = True
    for f in (getattr(args, "features", "") or "").split(
        ","
    ):  # 第二期其余三件（Desk c-d86db9cb3c）
        if f:
            feats[f] = True
    config.set_ai_settings({"answer_blocks": feats})

    key = (
        Path("~/.config/tavotto-eval/opencode-go.key")
        .expanduser()
        .read_text(encoding="utf-8")
        .strip()
    )
    cid, err, _ = ai_connections.add_connection(
        {"vendor": "opencode-go", "api_key": key, "model": "deepseek-v4.1-flash"}
    )
    if err:
        sys.exit(f"connection: {err}")
    proj = tmp / "proj"
    proj.mkdir()
    (proj / "figs.py").write_text(
        (HERE / "corpus" / "figs.py").read_text(encoding="utf-8"), encoding="utf-8"
    )
    w = pool.one_shot("figs.py", str(proj), "main")
    w.ensure_built()
    tasks = _tasks(args.split, set(args.ids.split(",")) if args.ids else None)
    manifests = {f: w.override(f, [])["manifest"] for f in sorted({t["fig"] for t in tasks})}

    last: dict = {}
    real = changeplan._CALL

    def spy(**kw):
        # 缺字检查的基准必须是模型的**原样输出**：`StructuredResult.value` 已经过 validate 规整，拿它比只能比出自己（Codex P1，#3110）
        validate = kw["validate"]

        def capture(obj):
            last["raw"] = copy.deepcopy(obj)
            return validate(obj)

        last["raw"] = None
        res = real(**{**kw, "validate": capture})
        last.update(
            inp=res.input_tokens,
            out=res.output_tokens,
            call_ok=res.ok,
            reason=res.reason,
        )
        return res

    changeplan._CALL = spy
    path = HERE / "results" / f"{args.mode}-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    path.parent.mkdir(exist_ok=True)
    with path.open("a", encoding="utf-8") as out:
        for rep in range(args.reps):
            for t in tasks:
                last.clear()
                t0 = time.time()
                row: dict = {"id": t["id"], "rep": rep, "mode": args.mode}
                try:
                    p = changeplan.ask_model(
                        changeplan.assistant_comments(t["q"], None),
                        manifests[t["fig"]],
                        source="assistant",
                        selection={"connection": cid},
                        blocks=args.mode == "blocks",
                        standard=_standard(t.get("standard")),
                    )
                    row.update(
                        ok=True,
                        intent=p.get("intent"),
                        reply=p.get("reply"),
                        answer=p.get("answer"),
                        dropped=p.get("answer_dropped"),
                    )
                    _thumbs(w, t, rep, p.get("answer"), path)
                except changeplan.PlanFailure as e:
                    row.update(ok=False, code=e.args[0] if e.args else str(e))
                row.update(sec=round(time.time() - t0, 1), **last)
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                out.flush()
                print(
                    t["id"],
                    rep,
                    "answer" if row.get("answer") else "-",
                    row.get("sec"),
                    row.get("code", ""),
                    flush=True,
                )
    pool.discard(w)
    print(path)


def _thumbs(w, task: dict, rep: int, answer: dict | None, path: Path) -> None:
    """方案缩略图（`--features previews`）：每个方案附的改动照桌面端同样渲染一张，存到结果旁边，供人工核「图与文字一致」。"""
    main = (answer or {}).get("main") or {}
    items = main.get("items") if main.get("kind") == "options" else None
    if not items or not all(it.get("changes") for it in items):
        return
    from tavotto.engine import changeplan

    d = path.with_suffix("")
    d.mkdir(exist_ok=True)
    for i, it in enumerate(items):
        patches = [{"gid": c["gid"], "prop": c["prop"], "value": c["value"]} for c in it["changes"]]
        try:
            snap = w.preview_png_snapshot(task["fig"], patches, changeplan.OPTION_THUMB_WIDTH)
        except Exception as e:  # noqa: BLE001  只是给人看的旁证
            print("thumb failed", task["id"], e, flush=True)
            return
        (d / f"{task['id']}-{rep}-{i + 1}.png").write_bytes(base64.b64decode(snap["png"]))


def _visible(raw: object) -> list[str]:
    """模型原样 `answer` 里本该显示给用户的文字（不含按钮背后的 say、id、状态枚举、下拉里没选中的项）。"""
    if not isinstance(raw, dict):
        return []
    s: list[str] = []

    def add(v: object) -> None:
        if isinstance(v, str) and v.strip():
            s.append(v.strip())

    add(raw.get("lead"))
    add(raw.get("note"))
    for n in raw.get("next") or []:
        if isinstance(n, dict):
            add(n.get("label"))
    m = raw.get("main")
    if isinstance(m, (str, list)):  # 主体写成一段话 / 一串条目（没有外层对象）：里面的字一样该显示
        m = {"text": m} if isinstance(m, str) else {"items": m}
    if isinstance(m, dict):
        add(m.get("text"))
        for it in m.get("items") or []:
            add(it)
            if isinstance(it, dict):
                for k in ("label", "value", "hint", "title", "detail", "why", "text"):
                    add(it.get(k))
        for f in m.get("fields") or []:
            if isinstance(f, dict):
                add(f.get("label"))
    return s


def _raw_answer(row: dict) -> object:
    """模型原样的回答；直接写成一段话 / 一串条目的，与 `answerblocks.answer_of` 一样当成主体（不然这种回答丢了字也量不到）。"""
    raw = (row.get("raw") or {}).get("answer")
    return {"main": raw} if raw and isinstance(raw, (str, list)) else raw


def _raw_items(row: dict) -> list:
    raw = _raw_answer(row)
    main = raw.get("main") if isinstance(raw, dict) else None
    items = main.get("items") if isinstance(main, dict) else None
    return items if isinstance(items, list) else []


def _kind(row: dict) -> str | None:
    """开结构块那次实际用上的主体：`none` = 只写了结论；`edit` = 当修改指令直接出了修改（不是退回）；None = 没出结构块（退回 / 失败）。"""
    a = row.get("answer")
    if row.get("ok") and not a and row.get("intent") in ("edit", "todos"):
        return "edit"
    if not row.get("ok") or not a:
        return None
    return (a.get("main") or {}).get("kind", "none")


def _norm(s: str) -> str:
    return "".join(s.split())


def _option_pairs(r: dict) -> list[tuple[dict, dict]]:
    """规整后的方案行与模型原样的方案行按标题配对（规整会丢掉没标题的行，不能按下标配）。"""
    if _kind(r) != "options":
        return []
    by_title = {it.get("title"): it for it in _raw_items(r) if isinstance(it, dict)}
    return [(it, by_title.get(it["title"]) or {}) for it in r["answer"]["main"]["items"]]


def report(args: argparse.Namespace) -> None:
    tasks = {t["id"]: t for t in _tasks(None, None)}
    rows = [
        json.loads(line)
        for line in Path(args.file).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    plain = (
        [
            json.loads(line)
            for line in Path(args.plain).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if args.plain
        else []
    )
    res: dict = {"file": Path(args.file).name, "splits": {}}
    for split in ("all", "dev", "holdout"):
        rs = [r for r in rows if split == "all" or tasks[r["id"]]["split"] == split]
        if not rs:
            continue
        missing: list[dict] = []
        for r in rs:
            raw = _raw_answer(r)
            if not r.get("ok") or not r.get("answer") or not isinstance(raw, dict):
                continue
            ids_dropped = set(r.get("dropped") or [])
            md = _norm(r.get("reply") or "")
            for s in _visible(raw):
                if _norm(s) not in md and not any(i in s for i in ids_dropped):
                    missing.append({"id": r["id"], "rep": r["rep"], "text": s[:60]})
        pal_items = sum(
            len(_raw_items(r))
            for r in rs
            if _kind(r) in ("palettes", "colormaps")
            or any(not d.startswith("main:") for d in r.get("dropped") or [])
        )
        dropped = sum(
            len([d for d in (r.get("dropped") or []) if not d.startswith(("gid:", "main:"))])
            for r in rs
        )
        # 第二期：指向元素 / 可调数值 / 示意图
        gid_bad = sum(
            len([d for d in (r.get("dropped") or []) if d.startswith("gid:")]) for r in rs
        )
        listy = [r for r in rs if _kind(r) in ("checks", "options")]
        gid_ok = sum(1 for r in listy for it in r["answer"]["main"]["items"] if it.get("gid"))
        pointed = [r for r in listy if any(it.get("gid") for it in r["answer"]["main"]["items"])]
        tune_q = [r for r in rs if tasks[r["id"]]["cat"] == "tune"]
        tune_hit = [r for r in tune_q if _kind(r) in tasks[r["id"]]["expect"]]
        sk_q = [r for r in rs if tasks[r["id"]].get("sketch")]
        sk_hit = [
            r for r in sk_q if (r.get("answer") or {}).get("sketch") == tasks[r["id"]]["sketch"]
        ]
        sk_other = [
            r for r in rs if tasks[r["id"]]["cat"] == "concept" and not tasks[r["id"]].get("sketch")
        ]
        sk_misuse = [r for r in sk_other if (r.get("answer") or {}).get("sketch")]
        fallback = [r for r in rs if _kind(r) is None]
        # 网络 / 额度 / 超时这类失败不是结构块的问题：每周看护据此判「这周没跑完整」，不当超线（`guard`）
        infra = [r for r in rs if not r.get("ok") and r.get("reason") in INFRA_REASONS]
        used = [r for r in rs if _kind(r) not in (None, "none", "edit", "text")]
        concept = [r for r in rs if tasks[r["id"]]["cat"] == "concept"]
        misuse = [
            r for r in concept if _kind(r) not in ("text", "none", None)
        ]  # 失败（None）已计入退回，不重复算误用
        four = [r for r in rs if tasks[r["id"]]["cat"] in FOUR]
        hit = [r for r in four if _kind(r) in tasks[r["id"]]["expect"]]
        # 「先问清」（Desk c-4613c54435）：只该出表单的题（期望只有 ask）命中率；对照指令（control）不该反问
        ask_only = [r for r in rs if tasks[r["id"]]["expect"] == ["ask"]]
        ask_hit = [r for r in ask_only if _kind(r) == "ask"]
        control = [r for r in rs if tasks[r["id"]]["cat"] == "control"]
        cmap_q = [r for r in rs if tasks[r["id"]]["cat"] == "colormaps"]
        cmap_hit = [r for r in cmap_q if _kind(r) in tasks[r["id"]]["expect"]]
        pal_q = [r for r in rs if tasks[r["id"]]["cat"] == "palettes"]
        # 只算真正的分类配色题（期望里没有色带的）；p2「热图用什么色带」本来就是色带题（Desk c-e658f80d69）
        pal_misroute = [
            r
            for r in pal_q
            if _kind(r) == "colormaps" and "colormaps" not in tasks[r["id"]]["expect"]
        ]
        misask = [r for r in control if _kind(r) not in ("edit", None)]
        per_cat = {
            c: f"{sum(_kind(r) in tasks[r['id']]['expect'] for r in rs if tasks[r['id']]['cat'] == c)}/{sum(tasks[r['id']]['cat'] == c for r in rs)}"
            for c in (*FOUR, "concept", "control")
        }
        s = {
            "n": len(rs),
            "missing_text": len(missing),
            "missing_examples": missing[:5],
            "dropped_ids": f"{dropped}/{pal_items}",
            # 主体画不成卡片、改按普通段落显示的次数（字没丢，但卡片没出来）
            "loose_body": sum(
                any(d.startswith("main:") for d in r.get("dropped") or []) for r in rs
            ),
            "fallback": f"{len(fallback)}/{len(rs)}",
            "infra_errors": len(infra),
            "blocks_used": f"{len(used)}/{len(rs)}",
            "concept_misuse": f"{len(misuse)}/{len(concept)}",
            "four_kind_hit": f"{len(hit)}/{len(four)}",
            "per_category_hit": per_cat,
            "ask_form_hit": f"{len(ask_hit)}/{len(ask_only)}",
            "control_misask": f"{len(misask)}/{len(control)}",
            "colormap_hit": f"{len(cmap_hit)}/{len(cmap_q)}",
            "gid_invented": f"{gid_bad}/{gid_bad + gid_ok}",
            "pointed_answers": f"{len(pointed)}/{len(listy)}",
            "tune_hit": f"{len(tune_hit)}/{len(tune_q)}",
            "sketch_hit": f"{len(sk_hit)}/{len(sk_q)}",
            "sketch_misuse": f"{len(sk_misuse)}/{len(sk_other)}",
            "palettes_to_colormaps": f"{len(pal_misroute)}/{len(pal_q)}",
            "p50_sec": statistics.median(r["sec"] for r in rs),
            "lead_over_50": sum(len(((r.get("answer") or {}).get("lead") or "")) > 50 for r in rs),
        }
        ok = {
            "1 屏幕缺字 = 0": len(missing) == 0,
            "2 编造 id ≤ 2%": dropped <= 0.02 * max(pal_items, 1),
            "3 退回 ≤ 5%": len(fallback) <= 0.05 * len(rs),
            "4 概念题误用 ≤ 10%": len(misuse) <= 0.10 * max(len(concept), 1),
            "5 四类命中 ≥ 80%": len(hit) >= 0.80 * max(len(four), 1),
        }
        if ask_only:
            ok["7 表单命中 ≥ 80%"] = len(ask_hit) >= 0.80 * len(ask_only)
        if control:
            ok["8 对照题误问 ≤ 10%"] = len(misask) <= 0.10 * len(control)
        if args.features and "point" in args.features:
            ok["11 编造 gid ≤ 2%"] = gid_bad <= 0.02 * max(gid_bad + gid_ok, 1)
            ok["12 清单 / 方案回答指向元素 ≥ 30%"] = len(pointed) >= 0.30 * max(len(listy), 1)
        if args.features and "tune" in args.features and tune_q:
            ok["13 可调数值题命中 ≥ 80%"] = len(tune_hit) >= 0.80 * len(tune_q)
        if args.features and "sketch" in args.features and sk_q:
            ok["14 示意图题命中 ≥ 80%"] = len(sk_hit) >= 0.80 * len(sk_q)
            ok["15 别的概念题误用示意图 ≤ 10%"] = len(sk_misuse) <= 0.10 * max(len(sk_other), 1)
        if cmap_q:
            ok["9 色带题命中 ≥ 80%"] = len(cmap_hit) >= 0.80 * len(cmap_q)
            ok["10 分类配色题拐到色带 ≤ 10%"] = len(pal_misroute) <= 0.10 * max(len(pal_q), 1)
        if plain:
            ids = {r["id"] for r in rs}
            ps = [r["sec"] for r in plain if r["id"] in ids and r.get("ok")]
            if ps:
                s["plain_p50_sec"] = statistics.median(ps)
                ok["6 P50 ≤ 1.5 × Markdown"] = s["p50_sec"] <= 1.5 * s["plain_p50_sec"]
        # 第三期（ADR 0245 第七节）
        feats3 = set((args.features or "").split(",")) & set(PHASE3)
        for cat in sorted(feats3):
            qs = [r for r in rs if tasks[r["id"]]["cat"] == cat]
            if not qs:
                continue
            if cat == "looks":
                got = [
                    r
                    for r in qs
                    if _kind(r) == "options"
                    and all(it.get("look") for it in r["answer"]["main"]["items"])
                ]
            else:
                got = [r for r in qs if _kind(r) in tasks[r["id"]]["expect"]]
            s[f"{cat}_hit"] = f"{len(got)}/{len(qs)}"
            ok[f"16 {cat} 题命中 ≥ 80%"] = len(got) >= 0.80 * len(qs)
        if feats3 & set(COMPUTED):
            others = [r for r in rs if tasks[r["id"]]["cat"] not in COMPUTED]
            wrong = [r for r in others if _kind(r) in COMPUTED]
            s["computed_misuse"] = f"{len(wrong)}/{len(others)}"
            ok["17 算数主体用错题 ≤ 10%"] = len(wrong) <= 0.10 * max(len(others), 1)
        if "fit" in feats3:
            fq = [r for r in rs if tasks[r["id"]]["cat"] == "fit" and _kind(r) == "fit"]
            cited = []
            for r in fq:
                m = r["answer"]["main"]
                col = next((c for c in m["columns"] if c["id"] == m["target"]), m["columns"][0])
                marks = {f"{round(col['scale'] * 100)}%", f"{col['scale']:g}"}
                if "font_pt" in col:
                    marks.add(f"{col['font_pt']:g}")
                if any(x in (r["answer"].get("lead") or "") for x in marks):
                    cited.append(r)
            s["fit_lead_cites"] = f"{len(cited)}/{len(fq)}"
            if fq:
                ok["18 尺寸结论引用算出的数 ≥ 80%"] = len(cited) >= 0.80 * len(fq)
        if "previews" in (args.features or "").split(","):
            # 方案缩略图（Desk c-9ae105af32）：模型附的改动有多少过了校验；能落成改动的题有多少每个方案都带了
            raw_rows = [
                it
                for r in rs
                for it, raw in _option_pairs(r)
                if isinstance(raw.get("changes"), list) and raw["changes"]
            ]
            kept = [it for it in raw_rows if it.get("changes")]
            s["preview_changes_valid"] = f"{len(kept)}/{len(raw_rows)}"
            if raw_rows:
                ok["19 方案附的改动通过校验 ≥ 80%"] = len(kept) >= 0.80 * len(raw_rows)
            pq = [r for r in rs if tasks[r["id"]].get("previewable")]
            full = [
                r
                for r in pq
                if _kind(r) == "options"
                and all(it.get("changes") for it in r["answer"]["main"]["items"])
            ]
            s["preview_coverage"] = f"{len(full)}/{len(pq)}"
            if pq:
                ok["20 能落成改动的方案题每个方案都带改动 ≥ 70%"] = len(full) >= 0.70 * len(pq)
        if "tune_live" in (args.features or "").split(","):
            # 可调数值的画布预览（Desk c-675aae202d）：每个数值都对上了图里元素的回答占多少（对不上就照旧交给模型，不出错只是少了预览）
            tq = [r for r in rs if _kind(r) == "tune"]
            bound = [r for r in tq if all(it.get("targets") for it in r["answer"]["main"]["items"])]
            s["tune_bound"] = f"{len(bound)}/{len(tq)}"
            if tq:
                ok["21 可调数值每项都对上图里的元素 ≥ 80%"] = len(bound) >= 0.80 * len(tq)
        s["pass"] = ok
        res["splits"][split] = s
    text = json.dumps(res, ensure_ascii=False, indent=1)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")


def guard_verdict(cur: dict, prev: dict | None) -> dict:
    """每周看护（ADR 0245「看护」）：本周 `report` 的全量（`splits.all`）+ 上周 `guard` 的结果 → 本周结论。

    * `incomplete`：网络 / 额度类失败超过 `MAX_INFRA_SHARE`，不判超线，也不打断连续计数（沿用上周的 `over`）；
    * `over`：本周没过的判据（编号 + 名字）；
    * `two_weeks`：本周与上一次完整的一周都没过的判据——非空就该发卡请维护者批准暂停（`pause`）。"""
    s = cur["splits"]["all"]
    incomplete = s.get("infra_errors", 0) > MAX_INFRA_SHARE * s["n"]
    over = [] if incomplete else sorted(k for k, ok in s["pass"].items() if not ok)
    last = (prev or {}).get("over") or []
    two = [] if incomplete else [k for k in over if k in last]
    return {
        "file": cur.get("file"),
        "n": s["n"],
        "incomplete": incomplete,
        "over": last if incomplete else over,
        "two_weeks": two,
        "pause": bool(two),
        "numbers": {
            k: s.get(k)
            for k in ("blocks_used", "fallback", "missing_text", "dropped_ids", "infra_errors")
        },
    }


def guard(args: argparse.Namespace) -> None:
    cur = json.loads(Path(args.report).read_text(encoding="utf-8"))
    prev = json.loads(Path(args.prev).read_text(encoding="utf-8")) if args.prev else None
    text = json.dumps(guard_verdict(cur, prev), ensure_ascii=False, indent=1)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")


def _ctx_from(answer: dict | None):
    from tavotto.engine.answerfacts import AnswerContext

    m = dict((answer or {}).get("main") or {})
    kind = m.pop("kind", None)
    m.pop("target", None)
    return AnswerContext(**{kind: m}) if kind in COMPUTED else AnswerContext()


def rescore(args: argparse.Namespace) -> None:
    """规整改了之后：拿存下的模型原样输出（`raw.answer`）重新过一遍 `answerblocks.clean`，写一份新结果——不再调模型。"""
    from tavotto.engine import answerblocks as ab

    rows = [
        json.loads(line)
        for line in Path(args.file).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    for r in rows:
        raw = _raw_answer(r)
        if r.get("ok") and isinstance(raw, dict):
            feats = set((args.features or "").split(","))
            # 元素表没存：原结果里留下的 gid 都是当时校验过的，就拿它们当合法集合（编造的当时已去掉、记在 dropped 里）
            old = (r.get("answer") or {}).get("main") or {}
            gids = {
                it["gid"] for it in old.get("items") or [] if isinstance(it, dict) and it.get("gid")
            }
            answer, md, dropped = ab.clean(
                raw,
                colormaps=args.colormaps or None,
                gids=gids,
                point="point" in feats,
                tune="tune" in feats,
                sketch="sketch" in feats,
                # 第三期：程序算的三种主体要本轮的数据，离线重算拿不到——照搬原结果里的那份
                ctx=_ctx_from(r.get("answer")),
                **{k: k in feats for k in PHASE3},
            )
            dropped = dropped + [
                d for d in (r.get("dropped") or []) if d.startswith("gid:") and d not in dropped
            ]
            r["answer"] = answer
            r["dropped"] = dropped or None
            if answer:
                r["reply"] = md
    out = Path(args.out or str(args.file).replace(".jsonl", "-rescored.jsonl"))
    out.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )
    print(out)


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--mode", choices=("blocks", "plain"), required=True)
    r.add_argument("--reps", type=int, default=5)
    r.add_argument("--split", choices=("dev", "holdout"))
    r.add_argument("--ids")
    r.add_argument(
        "--features",
        help="打开第二 / 三期的几件：point,tune,sketch,vision,fit,journals,steps,looks",
    )
    r.add_argument(
        "--colormaps",
        action="store_true",
        help="打开色带这一种结构块（ai.answer_blocks.colormaps）",
    )
    r.set_defaults(fn=run)
    p = sub.add_parser("report")
    rs = sub.add_parser("rescore", help="规整改了之后离线重算（不调模型）")
    rs.add_argument("file")
    rs.add_argument("--out")
    rs.add_argument("--colormaps", action="store_true")
    rs.add_argument(
        "--features", help="开着的几件：point,tune,sketch,vision,fit,journals,steps,looks,previews"
    )
    rs.set_defaults(fn=rescore)
    p.add_argument("file")
    p.add_argument("--plain")
    p.add_argument(
        "--features",
        help="按哪几件的判据报告：point,tune,sketch,vision,fit,journals,steps,looks,previews",
    )
    p.add_argument("--out")
    p.set_defaults(fn=report)
    g = sub.add_parser(
        "guard", help="每周看护：本周 report + 上周 guard → 连续两周超线的判据（不调模型）"
    )
    g.add_argument("report")
    g.add_argument("--prev", help="上周 guard 的输出")
    g.add_argument("--out")
    g.set_defaults(fn=guard)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
