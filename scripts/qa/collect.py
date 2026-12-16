#!/usr/bin/env python3
"""夜跑卡点聚合（影子运行）：读一个或多个夜跑运行目录，把重复出现的卡点聚成问题，写 issues.json + digest.md。

    python scripts/qa/collect.py ~/TavottoNovice --out /tmp/qa-collect
    python scripts/qa/collect.py ~/TavottoNovice/20261215-060041 ~/TavottoNovice/20261216-060056 --out ...

只产出文件：不开 issue、不发通知、不改夜跑的任何判定。设计依据：Astra 方案第 1 项 B 节（卡点指纹与聚合规则）。

## 指纹

Astra 的口径是「功能区域 + 操作阶段 + 控件稳定标识 + 错误码或异常类型」。`results.json` 里没有这几个字段，只有
模型判定出的 ``stuck_points``（kind / what 自由文字 / steps 步号）、逐步日志与机器计数，所以按能拿到的落地：

* **控件稳定标识** ← `what` 里引号（「」）引用的界面原文，规范化后（数字换成 N、去掉文件名与省略号）当「锚点」。
  同一个问题不同晚的措辞会变，但引用的界面原文基本不变（「没认准」「N pt」「待生成」）。一个卡点取一个主锚点：
  先看它在多少个不同运行里出现过（越多越像同一个问题），再看长度；出现在超过三分之一卡点里的锚点按「泛用」降权。
* **错误码或异常类型** ← 机器记录的：页面报错（`page_errors`）、渲染失败（`metrics.render_failed`）、没跑起来的任务
  （`failure`）、被拦闭集码（`blocked_codes`，只记设计之外的）。这些是**机器确认**，不靠模型。
* **功能区域 / 操作阶段** 不进指纹（进了就把同一问题拆开：模型每晚走的步数不同），只作为证据维度保留：
  区域由任务 id 对应，阶段由卡点第一个步号推（≤2 步=入口，否则操作中）。
* 任务 id、日期、版本是证据维度：**跨任务同一处只算一项**。

局限（影子阶段需要知道）：锚点靠模型引用界面原文，模型换了说法就会拆成两项；指纹含数据本身的分布（df），所以问题 id 会随
输入变动，不适合跨时间当持久键——持久化与「已有 issue 追加证据 / 修复后重开」留给后续期；`why` 里的质量观察（文字被截断等）
走一张很小的词表，只有词表里的才认。

## 分流（影子）

* 机器确认的错误：第一次出现就是 ``repro``（待复现）；没跑起来的任务是 ``infra``（基础设施，不进产品队列）。
* 只有模型看到的卡点：最近 5 个**有效运行日**里出现 ≥3 天才 ``escalate``，否则 ``watch``。
* 「模型自己点错」单列 ``misclick``，永远不升级。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import novice_runs as nr  # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

WINDOW_DAYS = 5
ESCALATE_DAYS = 3
MISCLICK = "模型自己点错"

#: 任务 id → 功能区域（只作证据维度）
AREA = {
    "line-from-csv": "数据出图",
    "merge-runs": "数据出图",
    "four-figures": "排版",
    "missing-package": "脚本准备",
    "data-elsewhere": "脚本准备",
    "write-then-read": "脚本准备",
    "recolor-bars": "图内编辑",
    "edit-and-export": "图内编辑与导出",
}

#: 设计上就会走到的被拦闭集码（失败路径任务本来就要被拦），不当成错误
EXPECTED_BLOCKS = {"write-then-read": {"safe_file_operation_blocked"}}

#: 太泛、不足以认出一个具体卡点的引用
STOP_ANCHORS = {
    "素材",
    "画布",
    "数据",
    "图标按钮",
    "详情",
    "稍后",
    "取消",
    "属性",
    "确定",
    "关闭",
    "项目",
    "多选",
    "导出",
    "检查",
}

#: `why` 与卡点文字里的质量观察词表：(标签, 正则)。只认这里列出的；这是启发式，写明在 issues.json 的 ``source``。
QUALITY = [
    ("文字被截断", re.compile(r"截断|裁切|被裁|裁掉|超出图框|显示不全")),
    (
        "字号或数值两处不一致",
        re.compile(r"(两处|字号|数值)[^。]{0,12}不一致|(字号|数值)[^。]{0,16}修改是否生效"),
    ),
]
_NEGATED = re.compile(r"(没有|并无|不再|未)[^，。]{0,4}(截断|裁切|被裁|裁掉|超出图框)")

_QUOTE = re.compile(r"[「“]([^」”]{1,60})[」”]")
_FILE = re.compile(r"\S*\.(?:py|csv|pdf|png|json|txt|xlsx|svg)\b")
_NUM = re.compile(r"\d+(?:\.\d+)?")

RANK = {"repro": 0, "escalate": 1, "infra": 2, "watch": 3, "misclick": 4}
LABEL = {
    "repro": "待复现",
    "escalate": "升级",
    "infra": "基础设施",
    "watch": "观察",
    "misclick": "模型点错",
}


def norm_anchor(text: str) -> str | None:
    t = text.replace("…", "").replace("...", "")
    t = _FILE.sub(" ", t)
    t = _NUM.sub("N", t)
    t = re.sub(r"\s+", " ", t).strip(" 。，、：:；;.!！?？\"'")
    if len(t) < 2 or not re.search(r"[^N\s]", t) or t in STOP_ANCHORS:
        return None
    return t


def anchors_of(what: str) -> list[str]:
    out: list[str] = []
    for q in _QUOTE.findall(what):
        a = norm_anchor(q)
        if a and a not in out:
            out.append(a)
    return out


def norm_msg(text: str, limit: int = 60) -> str:
    """机器信息规范化：路径、数字、十六进制不进指纹。"""
    t = re.sub(r"(?:[A-Za-z]:)?[/\\][^\s'\"]+", "<path>", text)
    t = re.sub(r"0x[0-9a-fA-F]+|\b[0-9a-f]{8,}\b", "<hex>", t)
    t = _NUM.sub("N", t)
    return re.sub(r"\s+", " ", t).strip()[:limit]


def first_step(steps: object) -> int | None:
    m = re.search(r"\d+", str(steps or ""))
    return int(m.group()) if m else None


def stage_of(step: int | None) -> str:
    if step is None:
        return "未知"
    return "入口" if step <= 2 else "操作中"


def quality_label(text: str) -> str | None:
    for label, rx in QUALITY:
        for sent in re.split(r"[。；\n]", text):
            if rx.search(sent) and not _NEGATED.search(sent):
                return label
    return None


def shot_for(run: nr.Run, task: str, step: int | None) -> str | None:
    d = run.path / "shots" / task
    if not d.is_dir():
        return None
    if step is not None and (p := d / f"{step:02d}.png").is_file():
        return str(p)
    pngs = sorted(d.glob("*.png"))
    return str(pngs[-1]) if pngs else None


def occurrences(run: nr.Run) -> list[dict]:
    """一个运行里的所有卡点出现。每条：fp 以外的原始材料；指纹在聚合时才定（锚点要看全体）。"""
    occ: list[dict] = []
    for row in run.rows or []:
        if not isinstance(row, dict) or "id" not in row:
            continue
        tid = row["id"]
        base = {"run": run.name, "day": run.day, "task": tid, "area": AREA.get(tid, "其他")}

        def add(source: str, **kw: object) -> None:
            occ.append({**base, "source": source, **kw})

        if "failure" in row:
            add(
                "infra",
                kind="没跑起来",
                text=str(row["failure"])[:200],
                key=f"infra|没跑起来|{norm_msg(str(row['failure']), 50)}",
                step=None,
                stage="运行时",
                shot=None,
                logs=[
                    str(p)
                    for p in (run.path / f"{tid}-backend.log", run.path / f"{tid}-browser.log")
                    if p.is_file()
                ],
            )
            continue
        verdict = row.get("verdict") if isinstance(row.get("verdict"), dict) else {}
        # ── 机器确认 ──
        seen_err: set[str] = set()
        for x in row.get("log") or []:
            for e in x.get("page_errors") or []:
                k = f"machine|页面报错|{norm_msg(str(e))}"
                if k in seen_err:
                    continue
                seen_err.add(k)
                add(
                    "machine",
                    kind="页面报错",
                    text=str(e)[:200],
                    key=k,
                    step=x.get("step"),
                    stage="运行时",
                    shot=shot_for(run, tid, x.get("step")),
                )
        m = row.get("metrics") or {}
        if m.get("render_failed"):
            add(
                "machine",
                kind="渲染失败",
                text=f"渲染请求失败 {m['render_failed']} 次（成功 {m.get('render_ok', 0)} 次）",
                key="machine|渲染失败|figure",
                step=None,
                stage="运行时",
                shot=shot_for(run, tid, None),
            )
        for code in m.get("blocked_codes") or []:
            if code not in EXPECTED_BLOCKS.get(tid, set()):
                add(
                    "machine",
                    kind="被拦",
                    text=f"被拦下，码 {code}",
                    key=f"machine|被拦|{code}",
                    step=None,
                    stage="运行时",
                    shot=shot_for(run, tid, None),
                )
        # ── 模型看到的 ──
        for sp in verdict.get("stuck_points") or []:
            what = str(sp.get("what", ""))
            step = first_step(sp.get("steps"))
            kind = str(sp.get("kind", "")) or "未分类"
            base_occ = {
                "kind": kind,
                "text": what,
                "step": step,
                "stage": stage_of(step),
                "shot": shot_for(run, tid, step),
            }
            add(
                "misclick" if kind == MISCLICK else "model",
                **base_occ,
                anchors=anchors_of(what),
                quality=quality_label(what),
            )
        if verdict.get("completed") is False:
            add(
                "model",
                kind="没做成",
                text=str(verdict.get("why", ""))[:200],
                step=None,
                stage="结果",
                shot=shot_for(run, tid, None),
                anchors=[],
                forced=f"没做成:{tid}",  # 判定为没做成本身就是任务专属的观察
            )
        if label := quality_label(str(verdict.get("why", ""))):
            add(
                "model",
                kind="质量观察",
                text=str(verdict["why"])[:200],
                step=None,
                stage="结果",
                shot=shot_for(run, tid, None),
                anchors=[],
                forced=label,
            )
    return occ


def assign_keys(points: list[dict]) -> None:
    """给模型观察的卡点定指纹（主锚点）。其余来源（机器 / 基础设施）已经带 key。"""
    model = [o for o in points if o["source"] in ("model", "misclick")]
    runs_with: dict[str, set[str]] = {}
    count: Counter[str] = Counter()
    for o in model:
        for a in set(o.get("anchors") or []):
            runs_with.setdefault(a, set()).add(o["run"])
            count[a] += 1
    n = len(model)

    def generic(a: str) -> bool:
        return n >= 10 and count[a] / n > 1 / 3

    for o in model:
        cls = "misclick" if o["source"] == "misclick" else "model"
        if o.get("forced"):
            o["key"] = f"{cls}|{o['forced']}"
        elif o.get("quality"):
            o["key"] = f"{cls}|{o['quality']}"
        elif o.get("anchors"):
            best = min(o["anchors"], key=lambda a: (generic(a), -len(runs_with[a]), -len(a), a))
            o["key"] = f"{cls}|{best}"
        else:
            o["key"] = f"{cls}|无锚点|{o['kind']}|{o['task']}"


def build(runs: list[nr.Run], window: int = WINDOW_DAYS, threshold: int = ESCALATE_DAYS) -> dict:
    valid = [r for r in runs if r.valid]
    valid_days = sorted({r.day for r in valid})
    win = valid_days[-window:]
    points = [o for r in valid for o in occurrences(r)]
    assign_keys(points)
    groups: dict[str, list[dict]] = {}
    for o in points:
        groups.setdefault(o["key"], []).append(o)
    issues = []
    for key, occ in groups.items():
        source = occ[0]["source"]
        days = sorted({o["day"] for o in occ})
        in_win = [d for d in days if d in win]
        if source == "machine":
            triage = "repro"
        elif source == "infra":
            triage = "infra"
        elif source == "misclick":
            triage = "misclick"
        else:
            triage = "escalate" if len(in_win) >= threshold else "watch"
        # 最短证据：步号最小的那条（没有步号的排后面），再取最新的一次
        best = min(
            occ,
            key=lambda o: (
                o.get("step") is None,
                o.get("step") or 0,
                o["shot"] is None,
                tuple(-ord(c) for c in o["run"]),
            ),
        )
        evidence = [p for p in [best.get("shot"), *best.get("logs", [])] if p]
        issues.append(
            {
                "id": "qa-" + _short_hash(key),
                "fingerprint": key,
                "triage": triage,
                "source": {
                    "model": "模型观察",
                    "misclick": "模型观察",
                    "machine": "机器确认",
                    "infra": "执行",
                }[source],
                "kinds": dict(Counter(o["kind"] for o in occ)),
                "areas": sorted({o["area"] for o in occ}),
                "stages": sorted({o["stage"] for o in occ}),
                "tasks": sorted({o["task"] for o in occ}),
                "first_seen": min(o["run"] for o in occ),
                "last_seen": max(o["run"] for o in occ),
                "days_seen": days,
                "days_in_window": in_win,
                "valid_days_total": len(valid_days),
                "occurrences": len(occ),
                "summary": min((o["text"] for o in occ if o["text"]), key=len, default="")[:140],
                "evidence": evidence,
            }
        )
    issues.sort(
        key=lambda i: (RANK[i["triage"]], -len(i["days_in_window"]), -i["occurrences"], i["id"])
    )
    return {
        "mode": "shadow",
        "note": "影子运行：不开 issue、不发通知；判据待维护者确认",
        "window_days": win,
        "escalate_threshold": threshold,
        "valid_days": valid_days,
        "runs": [r.name for r in runs],
        "skipped_runs": [
            {"run": r.name, "why": r.problem or "没有任何任务跑起来"} for r in runs if not r.valid
        ],
        "issues": issues,
    }


def _short_hash(s: str) -> str:
    import hashlib

    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:8]


def digest(result: dict) -> str:
    iss = result["issues"]
    counts = Counter(i["triage"] for i in iss)
    head = (
        f"# 夜跑卡点摘要（影子）\n\n有效运行日 {len(result['valid_days'])} 天，窗口 {len(result['window_days'])} 天"
        f"（{', '.join(result['window_days']) or '无'}）；"
        + "、".join(f"{LABEL[k]} {counts[k]}" for k in RANK if counts[k])
        + "。\n"
    )
    lines = [head]
    for sec, keys in (
        ("需要看的", ("repro", "escalate", "infra")),
        ("还在观察", ("watch",)),
        ("模型自己点错（不升级）", ("misclick",)),
    ):
        part = [i for i in iss if i["triage"] in keys]
        if not part:
            continue
        lines.append(f"## {sec}\n")
        for i in part:
            ev = i["evidence"][0] if i["evidence"] else "无"
            lines.append(
                f"- [{LABEL[i['triage']]}] {label_of(i)}｜{i['summary'][:60]}｜"
                f"{short(i['first_seen'])}→{short(i['last_seen'])}｜窗口内 {len(i['days_in_window'])} 天"
                f"（共 {len(i['days_seen'])}/{i['valid_days_total']} 天）｜{'、'.join(i['tasks'])}｜{ev}"
            )
        lines.append("")
    return "\n".join(lines)


def label_of(issue: dict) -> str:
    rest = issue["fingerprint"].split("|", 1)[1]
    return rest.replace("无锚点|", "（无引用原文）") if rest.startswith("无锚点|") else rest


def short(run_name: str) -> str:
    return f"{run_name[4:6]}-{run_name[6:8]}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="夜跑卡点聚合（影子；只产出文件）")
    ap.add_argument("runs", nargs="+", type=Path, help="运行目录，或装着运行目录的根")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--window", type=int, default=WINDOW_DAYS)
    ap.add_argument("--threshold", type=int, default=ESCALATE_DAYS)
    a = ap.parse_args(argv)
    runs = nr.discover(a.runs)
    result = build(runs, a.window, a.threshold)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "issues.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    (a.out / "digest.md").write_text(digest(result), encoding="utf-8")
    print(f"{len(runs)} 个运行、{len(result['issues'])} 个问题 → {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
