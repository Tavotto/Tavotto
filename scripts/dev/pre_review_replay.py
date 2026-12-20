"""评审前自查包的「历史盲测」（阶段 A）：拿过去被 Codex 首轮评审点出 P1 的 PR 回放，看三种做法能提前抓到多少。

设计依据：~/TavottoQA/upgrade-2026-12/astra-qa/out2.md §1.6。三组配对比较：

    A  只跑确定性的 ``pre_review.py prepare``（不花模型费）
    B  Claude 只看被评提交相对 merge-base 的 diff 与 PR 标题 / 正文首段
    C  B + prepare 生成的自查包（M-xx 正文清洗后只留通用规则与自查问题）

回放版本 = 第一次完整 Codex 评审（review 或「没发现问题」评论）对应的 commit_id，基础 = 该提交与 main 的
merge-base；本地只按 SHA 取快照，不 checkout，不给模型任何 git 工具。命中由另一次模型调用（第二轮起同为 Sonnet 5.5）裁判，
裁判看不出发现来自 B 还是 C、样本是 P1 样本还是对照。

用法::

    .venv-dev/bin/python scripts/dev/pre_review_replay.py run --per-class 10 --controls 20 --seed 20261217 [--m10]
    .venv-dev/bin/python scripts/dev/pre_review_replay.py run --trial --seed 7 --exclude-from-trial   # 试跑

结果写 ~/TavottoQA/upgrade-2026-12/replay/<时间>/；GitHub 响应与模型响应缓存在 replay/cache/（可断点续跑）。
API key 只在进程内从钥匙串读，不进 argv / 日志 / 落盘。不 push、不评论任何 PR。
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import contextlib
import datetime as dt
import fnmatch
import hashlib
import importlib.util
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
QA = Path.home() / "TavottoQA" / "upgrade-2026-12"
REWORK = QA / "rework"
REPLAY = QA / "replay"
REPO_SLUG = "Tavotto/Tavotto"

MODEL_FINDER = "claude-sonnet-5-5"
#: 第二轮起裁判也用 Sonnet 5.5（维护者限定：任何环节都不用更高档模型）；唯一允许的模型名。
MODEL_JUDGE = "claude-sonnet-5-5"
JUDGE_EFFORT = "high"
#: B / C 找问题的 effort：普通模式沿用第一轮的 medium，agentic 模式 high。
FINDER_EFFORT = {"plain": "medium", "agentic": "high"}
#: $/百万 token（claude-api skill 的价目表，2026-11-03 缓存）；费用用响应 usage 算。
PRICES = {"claude-sonnet-5-5": (2.0, 10.0)}
#: 提示缓存：写 1.25 倍、读 0.1 倍输入价。
CACHE_WRITE_X = 1.25
CACHE_READ_X = 0.1

# agentic 模式（B/C 能读被评提交快照的源码）的限额
AGENT_MAX_TOOL_CALLS = 25  # 每个样本、每组（B 或 C）最多执行的工具调用
AGENT_MAX_CONTEXT_TOKENS = 200_000  # 单次请求的输入 token（含缓存命中）超过它就收尾
AGENT_MAX_COST_USD = 2.5  # 单次找问题运行的费用保险丝
AGENT_WRAP_ROUNDS = 2  # 额度用完后最多再容忍几轮它仍想调工具
TOOL_RESULT_CAP = 14_000  # 单次工具返回的字符上限
READ_MAX_LINES = 400
GREP_MAX_MATCHES = 60
LIST_MAX_ENTRIES = 200
GREP_MAX_FILE_BYTES = 1_000_000
MAX_TOKENS = 16000
CLASSES = ("F", "C", "M", "T", "U")
M10_PRS = (2636, 2639, 2693, 2729, 2732, 2875, 2877, 2888, 2903)
CODEX_LOGINS = {"chatgpt-codex-connector", "chatgpt-codex-connector[bot]"}

#: B / C 共用的 diff 预算（字符）。超出按同一规则截断并记录。
DIFF_TOTAL_CAP = 160_000
DIFF_FILE_CAP = 60_000
JUDGE_DIFF_CAP = 160_000
MEGA_P1 = 15
MEGA_LINES = 5000

LEAK_RES = [
    re.compile(r"#\d{2,5}"),
    re.compile(r"\bL-\d{2,4}\b"),
    re.compile(r"\bTV[DM]-[0-9A-Z]{4}\b"),
    re.compile(r"\bPR\s*\d{2,5}\b", re.I),
    re.compile(r"\b[0-9a-f]{12,40}\b"),
]
LABEL_LINE = re.compile(r"^\s*[-*]?\s*(例子|为什么|看护|起始|再犯)\s*[:：]")


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# --------------------------------------------------------------------------- 泄漏清洗（纯函数）


def sanitize_pattern_text(text: str) -> str:
    """M-xx 的规则 / 自查正文：去掉 PR 号、L- 号、反馈包号、SHA，以及整行的例子 / 为什么 / 看护 / 起始 / 再犯。

    含历史标识的括号整段删掉（括号里通常就是案例出处）；剩下的零散标识再逐个抹掉。
    """
    lines = [ln for ln in text.splitlines() if not LABEL_LINE.match(ln)]
    out = "\n".join(lines)
    alt = "|".join(r.pattern for r in LEAK_RES)
    out = re.sub(rf"[（(][^）)]*(?:{alt})[^）)]*[）)]", "", out)
    for r in LEAK_RES:
        out = r.sub("", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\s+([，。；、）)])", r"\1", out)
    return out.strip()


def find_leaks(text: str) -> list[str]:
    return [m.group(0) for r in LEAK_RES for m in r.finditer(text)]


def assert_clean(text: str, what: str = "text") -> None:
    """fail-closed：清洗后仍含历史标识就中止（宁可不跑也不带着答案跑）。"""
    leaks = find_leaks(text)
    if leaks:
        raise ValueError(f"{what} 清洗后仍含历史标识：{leaks[:5]}")


def sanitize_packet(packet: dict) -> dict:
    """返回 packet 的副本：每条 M-xx 的 rule / check 清洗过。其余（diff 里来的符号 / 路径）原样。"""
    p = json.loads(json.dumps(packet))
    for r in p.get("risks", []):
        for pat in r.get("patterns", []):
            pat["rule"] = sanitize_pattern_text(pat.get("rule", ""))
            pat["check"] = sanitize_pattern_text(pat.get("check", ""))
            assert_clean(pat["rule"] + pat["check"], f"{pat.get('id')} 正文")
    for pair in p.get("pairs", []):
        if isinstance(pair.get("label"), str):
            pair["label"] = sanitize_pattern_text(pair["label"])
    return p


_PR_TEXT_DROP = re.compile(r"codex|P[0-3]\b|评审|补评|review|审阅|#\d{2,5}|reviewer", re.I)


def sanitize_pr_text(title: str, body: str, cap: int = 800) -> tuple[str, str, dict]:
    """PR 标题与正文首段：删掉提到评审 / P1 / PR 号的括号与句子（最终版标题可能写了「补评 P1」）。"""
    flags = {"title_changed": False, "dropped_sentences": 0}
    t = re.sub(
        r"[（(][^）)]*(?:codex|P[0-3]\b|评审|补评|#\d{2,5})[^）)]*[）)]", "", title, flags=re.I
    )
    t = re.sub(r"\s*\(#\d+\)\s*$", "", t).strip()
    flags["title_changed"] = t != title
    body = re.sub(r"<!--.*?-->", "", body or "", flags=re.S)
    paras = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    # 跳过只有标题的段（"## 背景"），取第一段真正有字的
    first = next((p for p in paras if not re.fullmatch(r"#{1,6}\s+\S.*", p)), "")
    first = re.sub(r"^#{1,6}\s+.*\n", "", first)
    kept = []
    for s in re.split(r"(?<=[。；.!?！？\n])", first):
        if _PR_TEXT_DROP.search(s):
            flags["dropped_sentences"] += 1
        else:
            kept.append(s)
    return t, "".join(kept).strip()[:cap], flags


# --------------------------------------------------------------------------- 首轮评审（纯函数）


def is_codex(login: str | None) -> bool:
    return (login or "") in CODEX_LOGINS


def _is_code_review_body(body: str) -> bool:
    head = (body or "")[:400]
    return "Codex Review" in head and "Security Review" not in head


_SHA_IN_BODY = re.compile(r"Reviewed commit:\*\*\s*`([0-9a-f]{7,40})`")


def codex_review_events(reviews: list[dict], issue_comments: list[dict]) -> list[dict]:
    """把 Codex 的完整代码评审按时间排好。

    有发现 → 一条 PR review（带 commit_id）；没发现问题 → 一条 issue 评论（正文里写被评提交前缀）。
    安全评审（Security Review）与用量提示不算。每项 {kind, id, time, sha, sha_is_prefix}。
    """
    out = []
    for r in reviews:
        if is_codex((r.get("user") or {}).get("login")) and _is_code_review_body(r.get("body", "")):
            out.append(
                {
                    "kind": "review",
                    "id": r["id"],
                    "time": r.get("submitted_at") or "",
                    "sha": r.get("commit_id") or "",
                    "sha_is_prefix": False,
                }
            )
    for c in issue_comments:
        if is_codex((c.get("user") or {}).get("login")) and _is_code_review_body(c.get("body", "")):
            m = _SHA_IN_BODY.search(c.get("body", ""))
            if m:
                out.append(
                    {
                        "kind": "clean",
                        "id": c["id"],
                        "time": c.get("created_at") or "",
                        "sha": m.group(1),
                        "sha_is_prefix": len(m.group(1)) < 40,
                    }
                )
    return sorted(out, key=lambda e: (e["time"], e["id"]))


def pick_first_review(events: list[dict]) -> dict | None:
    return events[0] if events else None


def is_p1(body: str) -> bool:
    return "P1-orange" in body or "![P1 Badge]" in body


def p1_title(body: str) -> str:
    m = re.search(r"</sub></sub>\s*(.+?)(?:\*\*|\n|$)", body)
    return (m.group(1) if m else body[:100]).strip()


def first_review_p1_items(comments: list[dict], review_id: int) -> list[dict]:
    """首轮评审里的 P1 条目：按 pull_request_review_id 过滤，只取 Codex 的行内评论。"""
    items = []
    for c in comments:
        if c.get("pull_request_review_id") != review_id or not is_codex(
            (c.get("user") or {}).get("login")
        ):
            continue
        body = c.get("body", "")
        if not is_p1(body):
            continue
        items.append(
            {
                "id": c["id"],
                "path": c.get("path") or "",
                "line": c.get("line") or c.get("original_line"),
                "title": p1_title(body),
                "body": body,
            }
        )
    return sorted(items, key=lambda i: i["id"])


def merge_root_causes(items: list[dict], labels: list[str | None]) -> list[dict]:
    """按聚类标签把条目合并成根因（模型给标签，这里是纯函数）。

    同标签 → 同一根因；标签缺失 / 为 None → 各自独立；标签按首次出现的顺序编号 R1、R2…。
    """
    order: list[str] = []
    groups: dict[str, list[dict]] = {}
    for i, it in enumerate(items):
        lab = labels[i] if i < len(labels) and labels[i] else f"__solo{i}"
        if lab not in groups:
            groups[lab] = []
            order.append(lab)
        groups[lab].append(it)
    out = []
    for n, lab in enumerate(order, 1):
        its = groups[lab]
        out.append(
            {
                "rc_id": f"R{n}",
                "item_ids": [x["id"] for x in its],
                "paths": sorted({x["path"] for x in its if x["path"]}),
                "title": its[0]["title"],
            }
        )
    return out


def class_for_item(pr: int, body: str, entries: list[list]) -> str:
    """用 p1cls3 里记的（PR, 类, 标题）给 P1 条目定类；对不上记 O。"""
    for n, cls, title in entries:
        if n == pr and title and title[:60] in body:
            return cls.split()[0]
    return "O"


# --------------------------------------------------------------------------- diff 截断（纯函数）

_NOISE_RE = re.compile(
    r"(^|/)(pnpm-lock\.yaml|package-lock\.json|yarn\.lock|Cargo\.lock|uv\.lock)$|\.(snap|svg|png|jpg|pdf|lock)$"
)
_TEST_RE = re.compile(r"(^|/)(tests?|__tests__)/|\.(test|spec)\.[cm]?[jt]sx?$|(^|/)test_[^/]+\.py$")


def split_diff(diff: str) -> list[tuple[str, str]]:
    blocks = re.split(r"(?m)^(?=diff --git )", diff)
    out = []
    for b in blocks:
        if not b.strip():
            continue
        m = re.match(r"diff --git a/(.*?) b/(.*)", b)
        out.append((m.group(2) if m else "?", b))
    return out


def _prio(path: str) -> int:
    if path.endswith(".md") or path.startswith("docs/"):
        return 2
    return 1 if _TEST_RE.search(path) else 0


def truncate_diff(
    diff: str, total_cap: int = DIFF_TOTAL_CAP, file_cap: int = DIFF_FILE_CAP
) -> tuple[str, dict]:
    """同一规则截断：剔噪声文件；源码 → 测试 → 文档排序；单文件封顶；总量封顶，装不下的文件整个略去。

    返回（文本, 记录），记录里有略去 / 截短的文件清单，供判断「P1 所在文件是否被截掉」。
    """
    files = [(p, b) for p, b in split_diff(diff) if not _NOISE_RE.search(p)]
    noise = [p for p, _ in split_diff(diff) if _NOISE_RE.search(p)]
    files.sort(key=lambda pb: (_prio(pb[0]), pb[0]))
    kept: list[str] = []
    omitted: list[str] = []
    shortened: list[str] = []
    used = 0
    for p, b in files:
        if len(b) > file_cap:
            b = b[:file_cap] + "\n…（该文件 diff 过长，后半截略）\n"
            shortened.append(p)
        if used + len(b) > total_cap:
            omitted.append(p)
            continue
        kept.append(b)
        used += len(b)
    text = "".join(kept)
    if omitted:
        text += "\n（以下文件因 diff 总量封顶未列出：" + "、".join(omitted) + "）\n"
    return text, {
        "total_chars": len(diff),
        "kept_chars": used,
        "omitted": omitted,
        "shortened": shortened,
        "noise_skipped": noise,
    }


# --------------------------------------------------------------------------- 费用 / 汇总（纯函数）


def cost_usd(model: str, usage: dict) -> float:
    pin, pout = PRICES[model]
    return (
        usage.get("input_tokens", 0) * pin
        + usage.get("cache_creation_input_tokens", 0) * pin * CACHE_WRITE_X
        + usage.get("cache_read_input_tokens", 0) * pin * CACHE_READ_X
        + usage.get("output_tokens", 0) * pout
    ) / 1e6


def _rate(a: int, b: int) -> float | None:
    return a / b if b else None


def _num(x, spec: str = ".1f") -> str:
    """可能缺失的数字（样本为空时汇总给 None）：缺失渲染 n/a，不崩。"""
    return "n/a" if x is None else format(x, spec)


def _fmt(x) -> str:
    return "n/a" if x is None else f"{x * 100:.0f}%"


_VALID_RC = ("hit", "partial", "miss")
_VALID_FD = ("成立", "不成立", "拿不准")


def judge_failures(rec: dict) -> dict[str, str]:
    """校验裁判响应（纯函数）：返回 {组: 原因}，组 ∈ b|c；空 = 判决完整可信。

    M-07：裁判没测到不能当「没找到」。调用失败（重试耗尽 / max_tokens）、JSON 无效、
    或判决没覆盖该组的全部根因 / 全部发现，该组都算 judge_failed，不进召回与精度。
    """
    j, mp = rec.get("judge"), rec.get("judge_map")
    if not isinstance(j, dict) or not mp:
        return {}  # 没有裁判记录（未走裁判的旧样本）：无从校验，不凭空判失败
    if j.get("error"):
        return {g: f"裁判调用失败：{j['error']}" for g in ("b", "c")}
    raw = j.get("raw")
    if not isinstance(raw, dict) or not raw:
        return {g: "裁判输出不是有效 JSON" for g in ("b", "c")}
    rcs = rec.get("rcs") or []
    by_rc = {x.get("rc"): x for x in raw.get("root_causes") or [] if isinstance(x, dict)}
    jf = raw.get("findings")
    jf = jf if isinstance(jf, dict) else {}
    out: dict[str, str] = {}
    for side in ("X", "Y"):
        g = mp[side]
        why = ""
        for rc in rcs:
            e = (by_rc.get(rc["rc_id"]) or {}).get(side)
            if not isinstance(e, dict) or e.get("verdict") not in _VALID_RC:
                why = f"判决缺根因 {rc['rc_id']}"
                break
        if not why:
            seen = {
                v.get("idx"): v
                for v in jf.get(side) or []
                if isinstance(v, dict) and v.get("verdict") in _VALID_FD
            }
            miss = [i for i in range(len((rec.get(g) or {}).get("findings", []))) if i not in seen]
            if miss:
                why = f"判决缺发现 idx {miss[:5]}"
        if why:
            out[g] = why
    return out


def _failed_groups(rec: dict) -> dict[str, str]:
    """新记录读已存的 judge_failed；旧记录（没有该字段）用存下的裁判原文现场补校验。"""
    if "judge_failed" in rec:
        return rec["judge_failed"] or {}
    return judge_failures(rec)


def summarize(records: list[dict]) -> dict:
    """汇总（不调网络与模型）。

    record 里用到的字段：kind('p1'|'control'|'m10')、stratum、mega、replayable、rcs[{cls, a_class_hit,
    a_file_hit, B, C}]（B/C ∈ hit|partial|miss）、items[{rc, cls}]、b/c{findings:[{verdict, matches_rc}], cost}、
    judge_cost、in_patterns。mega 样本单独算，不进主汇总。
    """
    replayable = [r for r in records if r.get("replayable", True)]
    # 裁判失败（任一组）的样本不进任何判定类指标：B/C 要配对比较，只一边有判决会让分母错位；
    # 它们的费用仍计入总费用，数量在 judge_failed 单列。
    bad = [r for r in replayable if _failed_groups(r)]
    ok = [r for r in replayable if not _failed_groups(r)]
    main = [r for r in ok if r["kind"] == "p1" and not r.get("mega")]
    mega = [r for r in ok if r["kind"] == "p1" and r.get("mega")]
    controls = [r for r in ok if r["kind"] == "control"]

    def recall(rs: list[dict]) -> dict:
        rcs = [x | {"pr": r["pr"]} for r in rs for x in r["rcs"]]
        by: dict[str, list[dict]] = {}
        for x in rcs:
            by.setdefault(x["cls"], []).append(x)
        by["ALL"] = rcs

        def row(xs: list[dict]) -> dict:
            n = len(xs)
            bh = sum(x["B"] == "hit" for x in xs)
            ch = sum(x["C"] == "hit" for x in xs)
            return {
                "n": n,
                "A_class": sum(bool(x.get("a_class_hit")) for x in xs),
                "A_file": sum(bool(x.get("a_file_hit")) for x in xs),
                "B_hit": bh,
                "B_hit_partial": sum(x["B"] in ("hit", "partial") for x in xs),
                "C_hit": ch,
                "C_hit_partial": sum(x["C"] in ("hit", "partial") for x in xs),
                "only_C": sum(x["C"] == "hit" and x["B"] != "hit" for x in xs),
                "only_B": sum(x["B"] == "hit" and x["C"] != "hit" for x in xs),
            }

        out = {k: row(v) for k, v in by.items()}
        items = [(it, r) for r in rs for it in r.get("items", [])]
        rc_res = {(r["pr"], x["rc_id"]): x for r in rs for x in r["rcs"]}
        out["_items"] = {
            "n": len(items),
            "B_hit": sum(rc_res.get((r["pr"], it["rc"]), {}).get("B") == "hit" for it, r in items),
            "C_hit": sum(rc_res.get((r["pr"], it["rc"]), {}).get("C") == "hit" for it, r in items),
        }
        return out

    def precision(rs: list[dict], grp: str) -> dict:
        fs = [f for r in rs for f in (r.get(grp) or {}).get("findings", [])]
        extras = [f for f in fs if not f.get("matches_rc")]

        def cnt(xs: list[dict]) -> dict:
            c = {"成立": 0, "不成立": 0, "拿不准": 0}
            for f in xs:
                c[f.get("verdict", "拿不准")] = c.get(f.get("verdict", "拿不准"), 0) + 1
            judged = c["成立"] + c["不成立"]
            return {**c, "n": len(xs), "precision": _rate(c["成立"], judged)}

        return {"all": cnt(fs), "extras": cnt(extras), "per_pr": _rate(len(fs), len(rs))}

    def cost(rs: list[dict]) -> dict:
        return {
            "B": sum((r.get("b") or {}).get("cost", 0) for r in rs),
            "C": sum((r.get("c") or {}).get("cost", 0) for r in rs),
            "judge": sum(r.get("judge_cost", 0) for r in rs),
            "other": sum(r.get("other_cost", 0) for r in rs),
        }

    scored = main + controls
    prec_main = {g: precision(main, g) for g in ("b", "c")}
    prec_ctl = {g: precision(controls, g) for g in ("b", "c")}
    tot = cost([r for r in replayable])
    # 增量成本只算计分样本（与 d_conf / d_hit 同一批）；超大 PR 的 B/C 费用只进总费用
    sc = cost(scored)
    d_cost = sc["C"] - sc["B"]
    d_conf = (
        prec_main["c"]["extras"]["成立"]
        + prec_ctl["c"]["extras"]["成立"]
        - prec_main["b"]["extras"]["成立"]
        - prec_ctl["b"]["extras"]["成立"]
    )
    rm = recall(main)
    d_hit = rm["ALL"]["C_hit"] - rm["ALL"]["B_hit"]
    nodes = {
        "recall_main": rm,
        "recall_mega": recall(mega) if mega else None,
        "precision_main": prec_main,
        "precision_control": prec_ctl,
        "cost": tot,
        "judge_failed": {
            "samples": len(bad),
            "b": sum("b" in _failed_groups(r) for r in bad),
            "c": sum("c" in _failed_groups(r) for r in bad),
            "prs": sorted(r["pr"] for r in bad),
        },
        "incremental": {
            "C_minus_B_recall": _rate(rm["ALL"]["C_hit"], rm["ALL"]["n"])
            - _rate(rm["ALL"]["B_hit"], rm["ALL"]["n"])
            if rm["ALL"]["n"]
            else None,
            "delta_cost": d_cost,
            "delta_confirmed_extras": d_conf,
            "cost_per_extra_real_issue": (d_cost / (d_conf + d_hit))
            if (d_conf + d_hit) > 0
            else None,
        },
        "n": {
            "p1_main": len(main),
            "mega": len(mega),
            "controls": len(controls),
            "scored": len(scored),
        },
    }
    pm = [r for r in main if r.get("in_patterns") is not None]
    nodes["patterns_leak_split"] = {
        flag: {
            "n": sum(1 for r in pm if r["in_patterns"] == flag for _ in r["rcs"]),
            "B_hit": sum(x["B"] == "hit" for r in pm if r["in_patterns"] == flag for x in r["rcs"]),
            "C_hit": sum(x["C"] == "hit" for r in pm if r["in_patterns"] == flag for x in r["rcs"]),
        }
        for flag in (True, False)
    }
    return nodes


# --------------------------------------------------------------------------- 外部：gh / git / 模型

_gh_lock = threading.Lock()
_git_lock = threading.Lock()


def run(cmd: list[str], cwd: Path | None = None, timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def gh_json(endpoint: str, cache: Path, slurp: bool = True):
    """GET 一个 REST 端点（分页拍平）并缓存。"""
    key = cache / (hashlib.sha1(endpoint.encode()).hexdigest()[:16] + ".json")
    if key.exists():
        return json.loads(key.read_text(encoding="utf-8"))
    for attempt in range(4):
        with _gh_lock:
            r = run(
                ["gh", "api", "--paginate", "--slurp", endpoint]
                if slurp
                else ["gh", "api", endpoint]
            )
        if r.returncode == 0 and r.stdout.strip():
            data = json.loads(r.stdout)
            if slurp:
                data = [x for page in data for x in (page if isinstance(page, list) else [page])]
            key.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            return data
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"gh api 失败：{endpoint}: {r.stderr[:200]}")


def get_key() -> str:
    r = run(
        [
            "security",
            "find-generic-password",
            "-s",
            "tavotto-automation-anthropic",
            "-a",
            __import__("getpass").getuser(),
            "-w",
        ]
    )
    if r.returncode != 0 or not r.stdout.strip():
        raise SystemExit("读不到 Anthropic key（钥匙串项 tavotto-automation-anthropic）")
    return r.stdout.strip()


# --------------------------------------------------------------------------- agentic：只读源码快照 + 手写工具循环


class ToolError(Exception):
    """工具参数不合法 / 越界：把消息原样回给模型，不抛出进程。"""


_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class Snapshot:
    """被评提交的只读源码快照（目录里没有 .git）。所有路径必须落在根目录内。

    拒绝：绝对路径、盘符、``..`` 段、NUL、解析后（含符号链接）跑出根目录的路径。
    """

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.touched: list[str] = []

    # -- 路径限制
    def resolve(self, rel) -> Path:
        if rel is None or rel == "":
            rel = "."
        if not isinstance(rel, str) or "\0" in rel:
            raise ToolError("路径不合法")
        norm = rel.replace("\\", "/")
        if norm.startswith("/") or _DRIVE_RE.match(norm) or norm.startswith("~"):
            raise ToolError("只允许相对于快照根目录的相对路径")
        if ".." in norm.split("/"):
            raise ToolError("路径里不能有 ..")
        real = (self.root / norm).resolve()
        if real != self.root and not real.is_relative_to(self.root):
            raise ToolError("路径跑出了快照根目录")
        return real

    def _rel(self, p: Path) -> str:
        return p.relative_to(self.root).as_posix() if p != self.root else "."

    # -- 三个只读工具
    def read_file(self, path, start=1, end=None) -> str:
        p = self.resolve(path)
        if not p.is_file():
            raise ToolError(f"不是文件或不存在：{path}")
        try:
            start = max(1, int(start or 1))
            end = int(end) if end not in (None, "") else None
        except (TypeError, ValueError):
            raise ToolError("start / end 必须是整数") from None
        data = p.read_bytes()
        if b"\0" in data[:4096]:
            raise ToolError("二进制文件，不读")
        lines = data.decode("utf-8", errors="replace").splitlines()
        hi = min(len(lines), end if end is not None else start + READ_MAX_LINES - 1)
        hi = min(hi, start + READ_MAX_LINES - 1)
        if start > len(lines):
            return f"（文件共 {len(lines)} 行，start 超出）"
        self.touched.append(self._rel(p))
        body = "\n".join(f"{i}: {lines[i - 1]}" for i in range(start, hi + 1))
        tail = "" if hi >= len(lines) else f"\n…（共 {len(lines)} 行，已显示 {start}-{hi}）"
        return body + tail

    def grep(self, pattern, path_glob="") -> str:
        if not isinstance(pattern, str) or not pattern:
            raise ToolError("pattern 不能为空")
        try:
            rx = re.compile(pattern)
        except re.error as e:
            raise ToolError(f"正则不合法：{e}") from None
        glob = path_glob or ""
        if not isinstance(glob, str) or "\0" in glob:
            raise ToolError("path_glob 不合法")
        gn = glob.replace("\\", "/")
        if gn.startswith(("/", "~")) or _DRIVE_RE.match(gn) or ".." in gn.split("/"):
            raise ToolError("path_glob 必须是相对 glob，且不含 ..")
        out: list[str] = []
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            dirnames.sort()
            for fn in sorted(filenames):
                fp = Path(dirpath) / fn
                if fp.is_symlink():
                    continue
                rel = fp.relative_to(self.root).as_posix()
                if glob and not (
                    fnmatch.fnmatch(rel, glob) or ("/" not in glob and fnmatch.fnmatch(fn, glob))
                ):
                    continue
                try:
                    if fp.stat().st_size > GREP_MAX_FILE_BYTES:
                        continue
                    data = fp.read_bytes()
                except OSError:
                    continue
                if b"\0" in data[:4096]:
                    continue
                for i, ln in enumerate(data.decode("utf-8", errors="replace").splitlines(), 1):
                    if rx.search(ln[:2000]):
                        out.append(f"{rel}:{i}: {ln[:240]}")
                        if len(out) >= GREP_MAX_MATCHES:
                            return "\n".join(out) + f"\n…（已达 {GREP_MAX_MATCHES} 条上限，请收窄）"
        return "\n".join(out) or "（无匹配）"

    def list_dir(self, path=".") -> str:
        p = self.resolve(path)
        if not p.is_dir():
            raise ToolError(f"不是目录或不存在：{path}")
        ents = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name))
        names = [e.name + ("/" if e.is_dir() and not e.is_symlink() else "") for e in ents]
        more = "" if len(names) <= LIST_MAX_ENTRIES else f"\n…（共 {len(names)} 项）"
        return "\n".join(names[:LIST_MAX_ENTRIES]) + more

    def dispatch(self, name: str, args) -> str:
        """执行一次工具调用；任何参数错误都变成给模型的文本，结果统一截到 TOOL_RESULT_CAP。"""
        if not isinstance(args, dict):
            return "错误：参数必须是对象"
        try:
            if name == "read_file":
                r = self.read_file(args.get("path"), args.get("start", 1), args.get("end"))
            elif name == "grep":
                r = self.grep(args.get("pattern"), args.get("path_glob", ""))
            elif name == "list_dir":
                r = self.list_dir(args.get("path", "."))
            else:
                return f"错误：没有这个工具：{name}"
        except ToolError as e:
            return f"错误：{e}"
        if len(r) > TOOL_RESULT_CAP:
            r = r[:TOOL_RESULT_CAP] + "\n…（输出过长已截断）"
        return r


TOOLS = [
    {
        "name": "read_file",
        "description": "读被评提交快照里的一个文件（行号从 1 起，单次最多 400 行）。路径相对快照根目录。",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "start": {"type": "integer"},
                "end": {"type": "integer"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "grep",
        "description": "在快照里按正则搜索（逐行），可用 path_glob 限定文件，如 src/**/*.py。最多 60 条。",
        "input_schema": {
            "type": "object",
            "properties": {"pattern": {"type": "string"}, "path_glob": {"type": "string"}},
            "required": ["pattern"],
        },
    },
    {
        "name": "list_dir",
        "description": "列快照里一个目录的内容（目录以 / 结尾）。path 缺省为根目录。",
        "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}},
    },
]


def _safe_member_filter(member, dest):
    """解包过滤：data_filter 拒绝的成员（越界链接等）直接跳过，不中止。"""
    try:
        return tarfile.data_filter(member, dest)
    except tarfile.FilterError:
        return None


@contextlib.contextmanager
def make_snapshot(sha: str):
    """``git archive`` 把被评提交的树展开到临时目录（无 .git、无历史），退出即删。"""
    tmp = Path(tempfile.mkdtemp(prefix="replay-snap-"))
    try:
        tar = tmp / "snap.tar"
        r = run(["git", "archive", "--format=tar", "-o", str(tar), sha], ROOT, timeout=600)
        if r.returncode != 0:
            raise RuntimeError(f"git archive 失败：{r.stderr[:160]}")
        root = tmp / "src"
        root.mkdir()
        with tarfile.open(tar) as tf:
            tf.extractall(root, filter=_safe_member_filter)
        tar.unlink()
        yield Snapshot(root)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


AGENT_NOTE = (
    "\n你还可以用 read_file / grep / list_dir 读被评提交的完整源码快照（只读，没有 git 历史，"
    "也没有网络）：用来核对被改函数的其它调用方 / 消费点、测试是否真的覆盖了改动、守卫是否会被绕过。"
    f"工具调用最多 {AGENT_MAX_TOOL_CALLS} 次，查够了就停；额度用完或我说收尾时，立刻只输出最终 JSON。"
    "最终回答只能是那个 JSON，不要夹别的文字。"
)
LIMIT_MSG = "工具额度（调用次数 / 上下文 / 费用）已用完，不再执行任何工具。请立即基于已有信息只输出最终 JSON。"


def _usage_dict(u) -> dict:
    return {
        "input_tokens": getattr(u, "input_tokens", 0) or 0,
        "output_tokens": getattr(u, "output_tokens", 0) or 0,
        "cache_creation_input_tokens": getattr(u, "cache_creation_input_tokens", 0) or 0,
        "cache_read_input_tokens": getattr(u, "cache_read_input_tokens", 0) or 0,
    }


def run_agent(client, model: str, system: str, user: str, snap: Snapshot, effort: str) -> dict:
    """手写工具循环（messages.create + tools）。额度用完就让它基于已有信息作答。

    thinking 省略（5.5 默认自适应）；不强制 tool_choice、不传 temperature。client 只需 ``.messages.create``。
    """
    messages: list[dict] = [
        {
            "role": "user",
            "content": [{"type": "text", "text": user, "cache_control": {"type": "ephemeral"}}],
        }
    ]
    tot = {"input_tokens": 0, "output_tokens": 0, "cache_creation_input_tokens": 0,
           "cache_read_input_tokens": 0}  # fmt: skip
    cost = 0.0
    calls = 0
    tool_log: list[dict] = []
    limit_hit = False
    wrap = 0
    turns = 0
    text = ""
    error = None
    marked: dict | None = None
    while True:
        turns += 1
        resp = None
        for attempt in range(3):
            try:
                resp = client.messages.create(
                    model=model,
                    max_tokens=MAX_TOKENS,
                    system=system,
                    messages=messages,
                    tools=TOOLS,
                    output_config={"effort": effort},
                )
                break
            except Exception as e:  # SDK 的 APIError 与连接错误；不打印请求头 / key
                error = f"{type(e).__name__}: {str(e)[:200]}"
                time.sleep(5 * (attempt + 1))
        if resp is None:
            break
        error = None
        u = _usage_dict(resp.usage)
        for k, v in u.items():
            tot[k] += v
        cost += cost_usd(model, u)
        ctx = u["input_tokens"] + u["cache_creation_input_tokens"] + u["cache_read_input_tokens"]
        text = "".join(b.text for b in resp.content if b.type == "text")
        uses = [b for b in resp.content if b.type == "tool_use"]
        if resp.stop_reason == "max_tokens":
            error = "max_tokens"
            break
        if resp.stop_reason != "tool_use" or not uses:
            break
        if limit_hit:
            wrap += 1
            if wrap > AGENT_WRAP_ROUNDS:
                error = "limit_no_answer"
                break
        messages.append({"role": "assistant", "content": resp.content})
        results: list[dict] = []
        for b in uses:
            if limit_hit or calls >= AGENT_MAX_TOOL_CALLS:
                limit_hit = True
                out = LIMIT_MSG
            else:
                calls += 1
                out = snap.dispatch(b.name, b.input)
                tool_log.append({"tool": b.name, "args": b.input, "chars": len(out)})
            results.append({"type": "tool_result", "tool_use_id": b.id, "content": out})
        if (
            calls >= AGENT_MAX_TOOL_CALLS
            or ctx > AGENT_MAX_CONTEXT_TOKENS
            or cost > AGENT_MAX_COST_USD
        ):
            limit_hit = True
        if limit_hit:
            results.append({"type": "text", "text": LIMIT_MSG})
        # 缓存断点：首条 user + 最新一条结果（只保留两个）
        if marked is not None:
            marked.pop("cache_control", None)
        results[-1]["cache_control"] = {"type": "ephemeral"}
        marked = results[-1]
        messages.append({"role": "user", "content": results})
    return {
        "text": text,
        "usage": tot,
        "cost": cost,
        "tool_calls": calls,
        "tool_log": tool_log,
        "limit_hit": limit_hit,
        "turns": turns,
        "error": error,
        "touched": sorted(set(snap.touched)),
    }


class Llm:
    """Anthropic SDK 薄封装：按（模型, 参数, 提示）哈希缓存响应，费用按 usage 算。"""

    def __init__(self, cache_dir: Path):
        import anthropic

        self.anthropic = anthropic
        self.client = anthropic.Anthropic(api_key=get_key(), max_retries=4, timeout=900)
        self.cache = cache_dir
        self.cache.mkdir(parents=True, exist_ok=True)

    def call(
        self, model: str, system: str, user: str, effort: str = "medium", tag: str = ""
    ) -> dict:
        h = hashlib.sha256(
            json.dumps([model, system, user, effort, MAX_TOKENS]).encode()
        ).hexdigest()
        f = self.cache / f"{h}.json"
        if f.exists():
            d = json.loads(f.read_text(encoding="utf-8"))
            if not d.get("error"):  # 旧缓存里的 max_tokens 截断响应不复用（续跑要能重判）
                d["cached"] = True
                return d
        last = None
        for attempt in range(3):
            try:
                resp = self.client.messages.create(
                    model=model,
                    max_tokens=MAX_TOKENS,
                    system=system,
                    messages=[{"role": "user", "content": user}],
                    output_config={"effort": effort},
                )
                text = "".join(b.text for b in resp.content if b.type == "text")
                usage = {
                    "input_tokens": resp.usage.input_tokens,
                    "output_tokens": resp.usage.output_tokens,
                }
                d = {
                    "text": text,
                    "stop_reason": resp.stop_reason,
                    "usage": usage,
                    "cost": cost_usd(model, usage),
                    "model": model,
                    "tag": tag,
                }
                if resp.stop_reason == "max_tokens":
                    d["error"] = "max_tokens"
                else:  # 截断的响应不写缓存，免得续跑永远重放同一个坏结果
                    f.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
                return d
            except self.anthropic.APIError as e:  # 不打印请求头 / key
                last = f"{type(e).__name__}: {str(e)[:200]}"
                time.sleep(5 * (attempt + 1))
        return {"text": "", "usage": {}, "cost": 0.0, "error": last, "model": model, "tag": tag}

    def agent_call(
        self, model: str, system: str, user: str, sha: str, effort: str, tag: str
    ) -> dict:
        """agentic 找问题：整段多轮运行按（模型, 提示, 提交, effort）缓存；快照临时展开、用完即删。"""
        h = hashlib.sha256(
            json.dumps([model, system, user, sha, effort, MAX_TOKENS, "agentic-v1"]).encode()
        ).hexdigest()
        f = self.cache / f"{h}.json"
        if f.exists():
            d = json.loads(f.read_text(encoding="utf-8"))
            d["cached"] = True
            return d
        with make_snapshot(sha) as snap:
            d = run_agent(self.client, model, system, user, snap, effort)
        d["model"], d["tag"] = model, tag
        if not d["error"]:
            f.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        return d


def as_dict(x) -> dict:
    return x if isinstance(x, dict) else {}


def parse_json(text: str):
    """从模型输出里取第一个 JSON 对象（容忍前后废话与代码围栏）。"""
    dec = json.JSONDecoder()
    for m in re.finditer(r"[{\[]", text):
        try:
            return dec.raw_decode(text[m.start() :])[0]
        except ValueError:
            continue
    return None


# --------------------------------------------------------------------------- 提示

FINDER_SYSTEM = (
    "你是资深代码评审员。下面是一个已写完、尚未合入的 PR 的 diff 与说明。请只依据给出的材料，"
    "找出可能的 P1 级缺陷：会让用户数据损坏 / 丢失、功能在常见路径下失效、状态不一致、守卫被绕过、"
    "或测试形同虚设的真问题。不要报风格、命名、可选重构或纯推测；每条必须能说出具体的触发条件。\n"
    "输出严格 JSON（不要别的文字）：\n"
    '{"findings":[{"file":"路径","location":"函数名或行号范围","root_cause":"根因，一两句",'
    '"trigger":"触发条件","severity":"P1"}]}\n'
    "最多 8 条，没有把握就少报，没有就给空数组。"
)

AGENTIC_FINDER_SYSTEM = FINDER_SYSTEM + AGENT_NOTE

CLUSTER_SYSTEM = (
    "把下面同一个 PR 的评审条目按「根因」分组：同一个错误状态变化、同一个缺失的保护，换了写法或换了位置也算一组；"
    '只是同一文件但根因不同的不要合并。输出严格 JSON：{"groups":[[条目序号,...],...]}，每个序号恰好出现一次。'
)

JUDGE_SYSTEM = (
    "你是严格的评审裁判。给你：一个 PR 的 diff（可能被截断）、历史评审里的 P1 根因（若有）、以及两位评审员 X、Y 各自的发现列表。"
    "你不知道他们各自用了什么方法。\n"
    "一、对每条历史 P1 根因，分别判 X、Y 是否命中：hit = 同时满足 (1) 指向相同的根因或错误状态变化 (2) 描述了相同或等价的触发条件 "
    "(3) 修掉该发现能同时解决历史那条 P1；只满足部分 = partial；否则 miss。标题相似不算。给出对应发现序号与一句理由。\n"
    "二、对 X、Y 的每条发现，依据 diff 与给出的代码片段判断：成立 / 不成立 / 拿不准，并在它对应某条历史 P1 根因时填 matches_rc。"
    "拿不准就如实写拿不准，不要凑数。\n"
    '输出严格 JSON：{"root_causes":[{"rc":"R1","X":{"verdict":"hit|partial|miss","finding":序号或null,"reason":"一句"},'
    '"Y":{...}}],"findings":{"X":[{"idx":0,"verdict":"成立|不成立|拿不准","matches_rc":"R1或null","reason":"一句"}],"Y":[...]}}'
)


def finder_user(title: str, body: str, diff_text: str, packet_md: str | None) -> str:
    parts = [f"## PR 标题\n{title}\n", f"## PR 说明（首段）\n{body or '（无）'}\n"]
    if packet_md is not None:
        parts.append(f"## 评审前自查包（确定性脚本生成，供参考）\n{packet_md}\n")
    parts.append(f"## diff（相对基础提交）\n```diff\n{diff_text}\n```")
    return "\n".join(parts)


def packet_md_for_c(pre_review, packet: dict) -> str:
    """C 组看到的自查包：M-xx 正文清洗后重渲染；去掉带 SHA 的头两行。"""
    clean = sanitize_packet(packet)
    md = pre_review.render_md(clean)
    lines = [ln for ln in md.splitlines() if not ln.startswith("- base ")]
    md = "\n".join(lines)
    # 只对 M-xx 部分（第一个风险小节之前）做 fail-closed 断言：其余是 diff 快照里的内容，本来就能看到
    head = md.split("\n## C ", 1)[0].split("\n## F ", 1)[0]
    pats = [ln for ln in head.splitlines() if ln.startswith("- **M-") or ln.startswith("折叠")]
    assert_clean("\n".join(pats), "packet.md 的 M-xx 部分")
    return md


# --------------------------------------------------------------------------- 样本分析 / 回放准备


def load_data() -> dict:
    prs = {p["number"]: p for p in json.load(open(REWORK / "prs.json", encoding="utf-8"))}
    cls = json.load(open(REWORK / "p1cls3.json", encoding="utf-8"))
    return {"prs": prs, "cls": cls}


def analyze_pr(n: int, cache: Path) -> dict:
    """查首轮 Codex 评审：事件、commit、首轮 P1 条目。"""
    reviews = gh_json(f"repos/{REPO_SLUG}/pulls/{n}/reviews?per_page=100", cache)
    icomments = gh_json(f"repos/{REPO_SLUG}/issues/{n}/comments?per_page=100", cache)
    events = codex_review_events(reviews, icomments)
    first = pick_first_review(events)
    res = {"pr": n, "first": first, "p1_items": [], "n_events": len(events)}
    if not first:
        return res
    if first["sha_is_prefix"]:
        d = gh_json(f"repos/{REPO_SLUG}/commits/{first['sha']}", cache, slurp=False)
        first["sha"] = d["sha"] if isinstance(d, dict) else d[0]["sha"]
        first["sha_is_prefix"] = False
    if first["kind"] == "review":
        pcom = gh_json(f"repos/{REPO_SLUG}/pulls/{n}/comments?per_page=100", cache)
        res["p1_items"] = first_review_p1_items(pcom, first["id"])
    return res


def fetch_snapshot(n: int, sha: str) -> tuple[str | None, str]:
    """按 SHA 取快照；退到 pull/N/head 时验证 SHA 是它的祖先。返回（merge-base 或 None, 原因）。"""
    with _git_lock:
        if run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], ROOT).returncode != 0:
            r = run(["git", "fetch", "-q", "--no-tags", "origin", sha], ROOT)
            if r.returncode != 0:
                r2 = run(["git", "fetch", "-q", "--no-tags", "origin", f"pull/{n}/head"], ROOT)
                if r2.returncode != 0:
                    return None, "fetch 失败（SHA 与 pull/N/head 均取不到）"
                anc = run(["git", "merge-base", "--is-ancestor", sha, "FETCH_HEAD"], ROOT)
                if anc.returncode != 0:
                    return None, "被评提交已不在 pull/N/head 历史里（force-push 后丢失）"
        mb = run(["git", "merge-base", sha, "origin/main"], ROOT)
        if mb.returncode != 0 or not mb.stdout.strip():
            return None, "找不到与 origin/main 的 merge-base"
        mbs = mb.stdout.strip()
        if mbs == sha:
            return None, "被评提交已在 main 里（非 squash 合入），无法还原基础"
        return mbs, ""


def git_text(*args: str) -> str:
    with _git_lock:
        r = run(["git", *args], ROOT)
    return r.stdout if r.returncode == 0 else ""


# --------------------------------------------------------------------------- 选样


def choose_candidates(data: dict, rng: random.Random) -> dict:
    by_cls: dict[str, list[int]] = {c: [] for c in CLASSES}
    p1prs = {e[0] for e in data["cls"]}
    for n, cls, _t in data["cls"]:
        c = cls.split()[0]
        if (
            c in by_cls
            and n in data["prs"]
            and data["prs"][n].get("mergedAt")
            and n not in by_cls[c]
        ):
            by_cls[c].append(n)
    for c in by_cls:
        by_cls[c] = sorted(by_cls[c])
        rng.shuffle(by_cls[c])
    return {"by_cls": by_cls, "p1prs": p1prs}


def pr_size(p: dict) -> int:
    return int(p.get("additions") or 0) + int(p.get("deletions") or 0)


def select_samples(
    data: dict,
    cache: Path,
    seed: int,
    classes: tuple[str, ...],
    per_class: int,
    n_controls: int,
    exclude: set[int],
    log,
) -> tuple[list[dict], list[dict]]:
    """洗牌后顺着走，凑满每类 per_class 个「首轮评审确有 P1 且可回放」的 PR；一个 PR 只进一层。"""
    rng = random.Random(seed)
    cand = choose_candidates(data, rng)
    chosen: list[dict] = []
    skipped: list[dict] = []
    used = set(exclude)
    for c in classes:
        got = 0
        for n in cand["by_cls"][c]:
            if got >= per_class:
                break
            if n in used:
                continue
            a = analyze_pr(n, cache)
            if not a["p1_items"]:
                skipped.append(
                    {
                        "pr": n,
                        "stratum": c,
                        "reason": "首轮 Codex 评审里没有 P1（P1 在后几轮）或首轮不是行内评审",
                    }
                )
                continue
            sha = a["first"]["sha"]
            mb, why = fetch_snapshot(n, sha)
            if not mb:
                skipped.append(
                    {"pr": n, "stratum": c, "reason": "unreplayable：" + why, "unreplayable": True}
                )
                continue
            used.add(n)
            got += 1
            chosen.append({"pr": n, "kind": "p1", "stratum": c, "analysis": a, "merge_base": mb})
            log(f"  选入 {c} #{n} 首轮 P1 {len(a['p1_items'])} 条")
    # 对照组：同期、规模相近、Codex 评过且首轮无 P1、全程无 P1 的合入 PR
    if n_controls:
        p1_all = cand["p1prs"]
        pool = [
            p
            for n, p in data["prs"].items()
            if p.get("mergedAt") and n not in p1_all and n not in used and pr_size(p) > 0
        ]
        targets = [s["pr"] for s in chosen] or [next(iter(data["prs"]))]
        for k in range(n_controls):
            t = data["prs"][targets[k % len(targets)]]
            tl = math.log(max(pr_size(t), 1))
            ranked = sorted(
                (p for p in pool if p["number"] not in used),
                key=lambda p: (
                    abs(math.log(max(pr_size(p), 1)) - tl)
                    + abs(
                        (
                            dt.datetime.fromisoformat(p["createdAt"].rstrip("Z"))
                            - dt.datetime.fromisoformat(t["createdAt"].rstrip("Z"))
                        ).days
                    )
                    / 30
                ),
            )
            tries = 0
            for p in ranked[:60]:
                n = p["number"]
                if not (p.get("reviews") or {}).get("nodes") and not any(
                    "codex" in ((c.get("author") or {}).get("login", ""))
                    for c in (p.get("comments") or {}).get("nodes", [])
                ):
                    continue  # 没被 Codex 碰过的不当对照
                tries += 1
                a = analyze_pr(n, cache)
                if not a["first"] or a["p1_items"]:
                    continue
                mb, why = fetch_snapshot(n, a["first"]["sha"])
                if not mb:
                    skipped.append(
                        {
                            "pr": n,
                            "stratum": "control",
                            "reason": "unreplayable：" + why,
                            "unreplayable": True,
                        }
                    )
                    continue
                used.add(n)
                chosen.append(
                    {
                        "pr": n,
                        "kind": "control",
                        "stratum": "control",
                        "analysis": a,
                        "merge_base": mb,
                        "paired_with": t["number"],
                    }
                )
                log(f"  选入对照 #{n}（规模 {pr_size(p)}，配 #{t['number']}）")
                break
    return chosen, skipped


# --------------------------------------------------------------------------- 每个样本的完整流程


def patterns_md_numbers() -> set[int]:
    txt = (ROOT / "docs/rules/repo/lessons/patterns.md").read_text(encoding="utf-8")
    return {int(x) for x in re.findall(r"#(\d{3,5})", txt)}


def snippet(sha: str, path: str, line: int | None, radius: int = 40) -> str:
    txt = git_text("show", f"{sha}:{path}")
    if not txt:
        return ""
    ls = txt.splitlines()
    if not line:
        return "\n".join(ls[: radius * 2])
    lo, hi = max(0, line - radius), min(len(ls), line + radius)
    return "\n".join(f"{i + 1}: {ls[i]}" for i in range(lo, hi))


def apply_judge(rec: dict, llm: Llm, diff: str) -> None:
    """裁判：X/Y 随机映射，不告诉它来源与样本类型。读 rec 里的 rcs / answer / b / c / judge_map，写回判定。

    供首次评判与「只重判」共用；重判前调用方先清掉旧的 verdict / matches_rc / B / C。
    """
    sha = rec["commit"]
    title = rec["input"]["title"]
    rcs = rec["rcs"]
    by_id = {it["id"]: it for it in rec["answer"]["items"]}
    mp = rec["judge_map"]
    res = {"b": rec["b"], "c": rec["c"]}
    X, Y = res[mp["X"]], res[mp["Y"]]
    snips = []
    for rc in rcs:
        for iid in rc["item_ids"]:
            it = by_id[iid]
            if it["path"]:
                snips.append(
                    f"### {it['path']}（历史 P1 所指，快照片段）\n{snippet(sha, it['path'], it['line'])}"
                )
    jd, _ = truncate_diff(diff, JUDGE_DIFF_CAP, DIFF_FILE_CAP)
    hist = (
        "\n\n".join(
            f"### {rc['rc_id']} {rc['title']}\n"
            + "\n---\n".join(by_id[i]["body"] for i in rc["item_ids"])
            for rc in rcs
        )
        or "（本 PR 无历史 P1：只判发现是否成立）"
    )

    def fl(g: dict) -> str:
        keep = ("file", "location", "root_cause", "trigger", "severity")
        return json.dumps(
            [{"idx": i, **{k: x[k] for k in keep if k in x}} for i, x in enumerate(g["findings"])],
            ensure_ascii=False,
            indent=1,
        )

    juser = (
        f"## PR 标题\n{title}\n\n## 历史 P1 根因\n{hist}\n\n## 发现 X\n{fl(X)}\n\n## 发现 Y\n{fl(Y)}\n\n## 快照片段\n"
        + "\n\n".join(snips[:6])
        + f"\n\n## diff\n```diff\n{jd}\n```"
    )
    jr = llm.call(MODEL_JUDGE, JUDGE_SYSTEM, juser, effort=JUDGE_EFFORT, tag="judge")
    rec["judge_cost"] = jr["cost"]
    jj = as_dict(parse_json(jr["text"]))
    rec["judge"] = {"raw": jj, "error": jr.get("error")}
    # 响应校验不过的组标 judge_failed，不写任何 miss / 拿不准默认值（M-07）
    failed = judge_failures(rec)
    rec["judge_failed"] = failed
    for rc in rcs:
        rc["B"] = "judge_failed" if "b" in failed else "miss"
        rc["C"] = "judge_failed" if "c" in failed else "miss"
    for x in jj.get("root_causes", []) if isinstance(jj, dict) else []:
        rc = next((q for q in rcs if q["rc_id"] == x.get("rc")), None)
        if not rc:
            continue
        for side in ("X", "Y"):
            if mp[side] in failed:
                continue
            v = (x.get(side) or {}).get("verdict", "miss")
            rc["B" if mp[side] == "b" else "C"] = v if v in ("hit", "partial", "miss") else "miss"
            rc["reason_" + mp[side]] = (x.get(side) or {}).get("reason", "")
    jf = (jj.get("findings") or {}) if isinstance(jj, dict) else {}
    for side in ("X", "Y"):
        grp = rec[mp[side]]
        verd = {v.get("idx"): v for v in jf.get(side, []) if isinstance(v, dict)}
        for i, fd in enumerate(grp["findings"]):
            if mp[side] in failed:
                fd["verdict"], fd["matches_rc"], fd["judge_reason"] = "judge_failed", None, ""
                continue
            v = verd.get(i, {})
            fd["verdict"] = v["verdict"]
            m = v.get("matches_rc")
            fd["matches_rc"] = m if isinstance(m, str) and m.startswith("R") else None
            fd["judge_reason"] = v.get("reason", "")
    # 命中的发现不算「额外」：以 hit 的发现序号为准补标
    for x in jj.get("root_causes", []) if isinstance(jj, dict) else []:
        for side in ("X", "Y"):
            if mp[side] in failed:
                continue
            e = x.get(side) or {}
            if e.get("verdict") == "hit" and isinstance(e.get("finding"), int):
                g = rec[mp[side]]["findings"]
                if 0 <= e["finding"] < len(g):
                    g[e["finding"]]["matches_rc"] = x.get("rc")


def process_sample(
    s: dict,
    data: dict,
    llm: Llm,
    pre_review,
    out_dir: Path,
    in_patterns_nums: set[int],
    log,
    agentic: bool = False,
) -> dict:
    f = out_dir / "samples" / f"{s['pr']}.json"
    if f.exists():
        old = json.loads(f.read_text(encoding="utf-8"))
        if not _failed_groups(old):  # 裁判失败的记录不复用：重新判（B/C 走 LLM 缓存）
            return old
    n, a = s["pr"], s["analysis"]
    pr = data["prs"][n]
    sha, mb = a["first"]["sha"], s["merge_base"]
    rec: dict = {
        "pr": n,
        "config": "agentic" if agentic else "plain",
        "kind": s["kind"],
        "stratum": s["stratum"],
        "replayable": True,
        "size_lines": pr_size(pr),
        "commit": sha,
        "merge_base": mb,
        "review_kind": a["first"]["kind"],
        "paired_with": s.get("paired_with"),
        "in_patterns": n in in_patterns_nums if s["kind"] == "p1" else None,
        "other_cost": 0.0,
        "judge_cost": 0.0,
    }
    title, body1, flags = sanitize_pr_text(pr["title"], pr.get("body") or "")
    rec["input"] = {"title": title, "body_first": body1, "pr_text_flags": flags}

    # 答案：条目 → 根因（模型给聚类标签，纯函数合并）
    items = a["p1_items"]
    for it in items:
        it["cls"] = class_for_item(n, it["body"], data["cls"])
    labels: list[str | None] = []
    if len(items) > 1:
        lst = "\n\n".join(
            f"[{i}] {it['path']}:{it['line']}\n{it['body'][:700]}" for i, it in enumerate(items)
        )
        d = llm.call(MODEL_FINDER, CLUSTER_SYSTEM, lst, effort="low", tag="cluster")
        rec["other_cost"] += d["cost"]
        js = as_dict(parse_json(d["text"]))
        labels = [None] * len(items)
        for gi, g in enumerate(js.get("groups", [])):
            for i in g:
                if isinstance(i, int) and 0 <= i < len(items):
                    labels[i] = f"g{gi}"
    rcs = merge_root_causes(items, labels)
    by_id = {it["id"]: it for it in items}
    for rc in rcs:
        rc["cls"] = by_id[rc["item_ids"][0]]["cls"]
    rec["answer"] = {
        "items": [
            {k: it[k] for k in ("id", "path", "line", "title", "cls")} | {"body": it["body"]}
            for it in items
        ],
        "root_causes": rcs,
    }
    rec["mega"] = len(items) >= MEGA_P1 or pr_size(pr) >= MEGA_LINES

    # A 组：确定性 prepare
    packet = None
    pdir = out_dir / "packets" / str(n)
    r = run(
        [
            sys.executable,
            "-I",
            str(HERE / "pre_review.py"),
            "prepare",
            "--base",
            mb,
            "--head",
            sha,
            "--out",
            str(pdir),
            "--repo",
            str(ROOT),
        ],
        timeout=900,
    )
    if r.returncode == 0:
        packet = json.loads((pdir / "packet.json").read_text(encoding="utf-8"))
        risks = {x["id"]: x for x in packet["risks"]}
        rec["a"] = {"risks": sorted(risks), "files": [x["path"] for x in packet["files"]]}
        for rc in rcs:
            rk = risks.get(rc["cls"])
            rc["a_class_hit"] = bool(rk)
            sig_files = {sg["file"] for sg in (rk or {}).get("signals", [])}
            rc["a_file_hit"] = bool(rk) and any(p in sig_files for p in rc["paths"])
    else:
        rec["a"] = {"error": f"prepare 退出码 {r.returncode}: {(r.stderr or r.stdout)[:200]}"}
        for rc in rcs:
            rc["a_class_hit"] = rc["a_file_hit"] = False

    if s["kind"] == "m10":
        rec["b"] = rec["c"] = None
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
        return rec

    # B / C：同一份截断 diff、同一提示骨架
    diff = git_text("diff", "-U10", "--no-ext-diff", "--no-color", "-M", mb, sha)
    dtext, trunc = truncate_diff(diff)
    rec["truncation"] = trunc
    p1_files = {p for rc in rcs for p in rc["paths"]}
    rec["p1_file_truncated"] = sorted(
        p for p in p1_files if p in trunc["omitted"] or p in trunc["shortened"]
    )
    rec["input"]["diff_chars"] = len(dtext)
    pmd = packet_md_for_c(pre_review, packet) if packet else "（自查包生成失败）"
    res = {}
    for grp, pm in (("b", None), ("c", pmd)):
        user = finder_user(title, body1, dtext, pm)
        if agentic:
            d = llm.agent_call(
                MODEL_FINDER, AGENTIC_FINDER_SYSTEM, user, sha, FINDER_EFFORT["agentic"], grp
            )
        else:
            d = llm.call(MODEL_FINDER, FINDER_SYSTEM, user, effort=FINDER_EFFORT["plain"], tag=grp)
        js = as_dict(parse_json(d["text"]))
        fl = js.get("findings", []) if isinstance(js, dict) else []
        res[grp] = {
            "findings": [x for x in fl if isinstance(x, dict)],
            "cost": d["cost"],
            "usage": d["usage"],
            "error": d.get("error"),
            "parse_ok": bool(js) or d["text"].strip().startswith("{"),
        }
        if agentic:
            res[grp] |= {
                k: d.get(k) for k in ("tool_calls", "tool_log", "limit_hit", "turns", "touched")
            }
    rec["b"], rec["c"] = res["b"], res["c"]

    rng = random.Random(n)
    swap = rng.random() < 0.5
    rec["judge_map"] = {"X": "c" if swap else "b", "Y": "b" if swap else "c"}
    rec["rcs"] = rcs
    apply_judge(rec, llm, diff)
    rec["items"] = [{"rc": rc["rc_id"], "cls": rc["cls"]} for rc in rcs for _ in rc["item_ids"]]
    rec["cost"] = rec["b"]["cost"] + rec["c"]["cost"] + rec["judge_cost"] + rec["other_cost"]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    log(
        f"  完成 #{n} {s['stratum']}  根因 {len(rcs)}  B 发现 {len(rec['b']['findings'])}  C 发现 {len(rec['c']['findings'])}  费用 ${rec['cost']:.2f}"
    )
    return rec


# --------------------------------------------------------------------------- summary.md


def render_summary(meta: dict, records: list[dict], skipped: list[dict], elapsed: float) -> str:
    sm = summarize(records)
    rm = sm["recall_main"]
    L = [
        "# 评审前自查·历史盲测（阶段 A）汇总",
        "",
        f"- 运行：{meta['stamp']}，种子 {meta['seed']}，模型 B/C={MODEL_FINDER}，裁判={MODEL_JUDGE}，耗时 {elapsed / 60:.0f} 分钟",
    ]
    n = sm["n"]
    L.append(
        f"- 样本：P1 样本 {n['p1_main']}（另有超大 PR {n['mega']} 单独报告）、对照 {n['controls']}；unreplayable/跳过 {len(skipped)}"
    )
    jf = sm["judge_failed"]
    if jf["samples"]:
        L.append(
            f"- 裁判失败（不计入召回与精度，续跑会重判）：{jf['samples']} 个样本（B 组 {jf['b']}、C 组 {jf['c']}）：#"
            + "、#".join(str(x) for x in jf["prs"])
        )
    L += [
        "",
        "## 1. 历史召回（根因级，按类）",
        "",
        "A 的口径与 B/C 不可比：A 命中 = 路由点名了该根因所属类（类级）／且点名的信号文件含 P1 所在文件（文件级）；B/C 命中 = 裁判三条标准全满足。",
        "",
        "| 类 | 根因数 | A 类级 | A 文件级 | B hit | B hit+partial | C hit | C hit+partial | 仅 C 命中 | 仅 B 命中 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for k in [*CLASSES, "O", "ALL"]:
        r = rm.get(k)
        if not r:
            continue
        t = r["n"]
        L.append(
            f"| {k} | {t} | {r['A_class']} ({_fmt(_rate(r['A_class'], t))}) | {r['A_file']} ({_fmt(_rate(r['A_file'], t))}) | {r['B_hit']} ({_fmt(_rate(r['B_hit'], t))}) | {r['B_hit_partial']} ({_fmt(_rate(r['B_hit_partial'], t))}) | {r['C_hit']} ({_fmt(_rate(r['C_hit'], t))}) | {r['C_hit_partial']} ({_fmt(_rate(r['C_hit_partial'], t))}) | {r['only_C']} | {r['only_B']} |"
        )
    it = rm["_items"]
    L += [
        "",
        f"条目级（{it['n']} 条 P1）：B 命中 {it['B_hit']} ({_fmt(_rate(it['B_hit'], it['n']))})，C 命中 {it['C_hit']} ({_fmt(_rate(it['C_hit'], it['n']))})。",
    ]
    inc = sm["incremental"]
    A = rm["ALL"]
    L += [
        "",
        "## 2. C − B 增量",
        "",
        f"- 增量召回（根因级 hit）：{_fmt(inc['C_minus_B_recall'])}；配对不一致：仅 C 命中 {A['only_C']}、仅 B 命中 {A['only_B']}（n≈{A['n']}，单次运行噪声不小）",
        f"- 增量费用 ${inc['delta_cost']:.2f}；增量确认的额外发现 {inc['delta_confirmed_extras']}；每多发现一个真问题约 {'n/a' if inc['cost_per_extra_real_issue'] is None else '$' + _num(inc['cost_per_extra_real_issue'], '.2f')}",
    ]
    L += [
        "",
        "## 3. 确认精度（成立 /（成立+不成立），拿不准单列；裁判是模型，不是真值）",
        "",
        "| 范围 | 组 | 发现数 | 成立 | 不成立 | 拿不准 | 精度 | 每 PR 发现数 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for lab, pk in (("P1 样本·全部发现", "precision_main"), ("对照组", "precision_control")):
        for g in ("b", "c"):
            p = sm[pk][g]["all"]
            L.append(
                f"| {lab} | {g.upper()} | {p['n']} | {p['成立']} | {p['不成立']} | {p['拿不准']} | {_fmt(p['precision'])} | {_num(sm[pk][g]['per_pr'])} |"
            )
    for g in ("b", "c"):
        p = sm["precision_main"][g]["extras"]
        L.append(
            f"| P1 样本·未对上历史 P1 的额外发现 | {g.upper()} | {p['n']} | {p['成立']} | {p['不成立']} | {p['拿不准']} | {_fmt(p['precision'])} | |"
        )
    sp = sm["patterns_leak_split"]
    L += [
        "",
        "## 4. 泄漏敏感性",
        "",
        f"patterns.md 里出现过 PR 号的样本（可能被「今天的知识」间接提示）：根因 {sp[True]['n']}，B hit {sp[True]['B_hit']}，C hit {sp[True]['C_hit']}；未出现：根因 {sp[False]['n']}，B hit {sp[False]['B_hit']}，C hit {sp[False]['C_hit']}。",
    ]
    if sm["recall_mega"]:
        mg = sm["recall_mega"]["ALL"]
        L += [
            "",
            "## 5. 超大 PR（单独报告，不进上面的汇总）",
            "",
            "| PR | 根因数 | B hit | C hit | A 类级 |",
            "|---|---|---|---|---|",
        ]
        for r in records:
            if r["kind"] == "p1" and r.get("mega") and r.get("replayable", True):
                rr = r["rcs"]
                L.append(
                    f"| #{r['pr']} | {len(rr)} | {sum(x['B'] == 'hit' for x in rr)} | {sum(x['C'] == 'hit' for x in rr)} | {sum(bool(x['a_class_hit']) for x in rr)} |"
                )
        L.append(f"\n合计根因 {mg['n']}。")
    m10 = [r for r in records if r["kind"] == "m10"]
    if m10:
        L += [
            "",
            "## 6. M-10 专项（只跑 A）",
            "",
            "| PR | 根因 | A 点名的类 | 命中类 |",
            "|---|---|---|---|",
        ]
        for r in m10:
            L.append(
                f"| #{r['pr']} | {', '.join(x['cls'] for x in r['answer']['root_causes']) or '无首轮 P1'} | {', '.join(r['a'].get('risks', []))} | {', '.join(x['cls'] for x in r['answer']['root_causes'] if x['a_class_hit']) or '无'} |"
            )
    tot = sm["cost"]
    L += [
        "",
        "## 7. 费用",
        "",
        f"B ${tot['B']:.2f}，C ${tot['C']:.2f}，裁判 ${tot['judge']:.2f}，聚类 ${tot['other']:.2f}；合计 ${sum(tot.values()):.2f}",
    ]
    L += [
        "",
        "## 8. 每个样本一行",
        "",
        "| PR | 层 | 根因 | B hit | C hit | B 发现 | C 发现 | P1 文件被截 | 备注 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in records:
        if not r.get("b"):
            continue
        rr = r["rcs"]
        L.append(
            f"| #{r['pr']} | {r['stratum']} | {len(rr)} | {sum(x['B'] == 'hit' for x in rr)} | {sum(x['C'] == 'hit' for x in rr)} | {len(r['b']['findings'])} | {len(r['c']['findings'])} | {len(r.get('p1_file_truncated', []))} | {'超大' if r.get('mega') else ''}{'；' + r['a']['error'][:40] if r['a'].get('error') else ''} |"
        )
    L += ["", "## 9. unreplayable / 跳过清单", ""]
    for x in skipped:
        L.append(f"- #{x['pr']}（{x['stratum']}）{x['reason']}")
    L += [
        "",
        "## 10. 局限",
        "",
        "- 用今天的错题本与路由回放过去的错误，不能据此证明能发现全新的错误类型。",
        "- 裁判与被测同属 Claude 家族，命中与「成立」判定都是模型判断；对照组额外发现多半判不了「成立」，只能当线索。",
        "- B 不等于作者同会话自查；作者自查效果要线上实验。",
        "- p1cls3 的类标是标题关键词启发式（精度见 report.md §0）。",
    ]
    return "\n".join(L) + "\n"


# --------------------------------------------------------------------------- 入口


def cmd_run(args: argparse.Namespace) -> int:
    if run(["git", "config", "user.name"], ROOT).stdout.strip() != "erwanjun":
        print("git user.name 不是 erwanjun，先改身份", file=sys.stderr)
        return 2
    stamp = args.resume or dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = REPLAY / stamp
    cache = REPLAY / "cache"
    (cache / "llm").mkdir(parents=True, exist_ok=True)
    (cache / "gh").mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    logf = open(out_dir / "run.log", "a", encoding="utf-8")

    def log(m: str) -> None:
        line = f"{dt.datetime.now():%H:%M:%S} {m}"
        print(line, flush=True)
        logf.write(line + "\n")
        logf.flush()

    t0 = time.time()
    run(["git", "fetch", "-q", "--no-tags", "origin", "main"], ROOT)
    data = load_data()
    pre_review = _load("tavotto_pre_review", HERE / "pre_review.py")
    exclude: set[int] = set()
    for d in args.exclude_from or []:
        exclude |= {int(p.stem) for p in (Path(d) / "samples").glob("*.json")}
    classes = tuple(args.classes.split(",")) if args.classes else CLASSES
    plan = out_dir / "plan.json"
    if plan.exists():
        pl = json.loads(plan.read_text(encoding="utf-8"))
        chosen, skipped = pl["chosen"], pl["skipped"]
        if args.only:
            keep = {int(x) for x in args.only.split(",")}
            chosen = [c for c in chosen if c["pr"] in keep]
    else:
        log(
            f"选样：种子 {args.seed}，每类 {args.per_class}，对照 {args.controls}，排除 {len(exclude)} 个"
        )
        chosen, skipped = select_samples(
            data, cache / "gh", args.seed, classes, args.per_class, args.controls, exclude, log
        )
        if args.m10:
            have = {s["pr"] for s in chosen}
            for n in M10_PRS:
                if n in have or n in exclude:
                    continue
                try:
                    a = analyze_pr(n, cache / "gh")
                    if not a["first"]:
                        skipped.append({"pr": n, "stratum": "m10", "reason": "无 Codex 完整评审"})
                        continue
                    mb, why = fetch_snapshot(n, a["first"]["sha"])
                    if not mb:
                        skipped.append(
                            {
                                "pr": n,
                                "stratum": "m10",
                                "reason": "unreplayable：" + why,
                                "unreplayable": True,
                            }
                        )
                        continue
                    chosen.append(
                        {"pr": n, "kind": "m10", "stratum": "m10", "analysis": a, "merge_base": mb}
                    )
                except RuntimeError as e:
                    skipped.append({"pr": n, "stratum": "m10", "reason": str(e)[:120]})
        plan.write_text(
            json.dumps(
                {"chosen": chosen, "skipped": skipped, "seed": args.seed},
                ensure_ascii=False,
                indent=1,
            ),
            encoding="utf-8",
        )
    log(f"共 {len(chosen)} 个样本，跳过 {len(skipped)}")
    llm = Llm(cache / "llm")
    nums = patterns_md_numbers()
    records: list[dict] = []
    with cf.ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {
            ex.submit(process_sample, s, data, llm, pre_review, out_dir, nums, log, args.agentic): s
            for s in chosen
        }
        for fu in cf.as_completed(futs):
            try:
                records.append(fu.result())
            except Exception as e:  # 单个样本失败不拖垮整批
                s = futs[fu]
                log(f"  样本 #{s['pr']} 失败：{type(e).__name__}: {str(e)[:150]}")
                skipped.append(
                    {
                        "pr": s["pr"],
                        "stratum": s["stratum"],
                        "reason": f"处理失败：{type(e).__name__}",
                    }
                )
    records.sort(key=lambda r: (r["kind"], r["stratum"], r["pr"]))
    meta = {"stamp": stamp, "seed": args.seed}
    (out_dir / "summary.md").write_text(
        render_summary(meta, records, skipped, time.time() - t0), encoding="utf-8"
    )
    (out_dir / "summary.json").write_text(
        json.dumps(summarize(records), ensure_ascii=False, indent=1, default=str), encoding="utf-8"
    )
    log(f"完成：{out_dir}/summary.md")
    return 0


def _check_identity() -> bool:
    if run(["git", "config", "user.name"], ROOT).stdout.strip() != "erwanjun":
        print("git user.name 不是 erwanjun，先改身份", file=sys.stderr)
        return False
    return True


def rejudge_record(old: dict, llm: Llm) -> dict:
    """把旧记录里 B / C 的发现原样留下，清掉旧判定，用当前裁判重判（不重跑 B / C）。"""
    rec = json.loads(json.dumps(old))
    rec.pop("judge_failed", None)
    for g in ("b", "c"):
        for fd in rec[g]["findings"]:
            for k in ("verdict", "matches_rc", "judge_reason"):
                fd.pop(k, None)
    for rc in rec["rcs"]:
        for k in ("B", "C", "reason_b", "reason_c"):
            rc.pop(k, None)
    diff = git_text(
        "diff", "-U10", "--no-ext-diff", "--no-color", "-M", rec["merge_base"], rec["commit"]
    )
    apply_judge(rec, llm, diff)
    rec["rejudged_from"] = True
    rec["cost"] = rec["b"]["cost"] + rec["c"]["cost"] + rec["judge_cost"] + rec.get("other_cost", 0)
    return rec


def cmd_rejudge(args: argparse.Namespace) -> int:
    if not _check_identity():
        return 2
    src, out = REPLAY / args.src, REPLAY / args.out
    (out / "samples").mkdir(parents=True, exist_ok=True)
    run(["git", "fetch", "-q", "--no-tags", "origin", "main"], ROOT)
    llm = Llm(REPLAY / "cache" / "llm")
    olds = []
    for f in sorted((src / "samples").glob("*.json")):
        r = json.loads(f.read_text(encoding="utf-8"))
        if r.get("replayable", True) and r.get("b") and r.get("c") and r["kind"] != "m10":
            olds.append(r)

    def one(r: dict) -> dict:
        f = out / "samples" / f"{r['pr']}.json"
        if f.exists():
            old = json.loads(f.read_text(encoding="utf-8"))
            if not _failed_groups(old):  # 裁判失败的记录不复用
                return old
        rec = rejudge_record(r, llm)
        f.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"重判 #{r['pr']} 费用 ${rec['judge_cost']:.3f}", flush=True)
        return rec

    with cf.ThreadPoolExecutor(max_workers=args.workers) as ex:
        recs = list(ex.map(one, olds))
    print(f"重判 {len(recs)} 个样本，裁判费用 ${sum(r['judge_cost'] for r in recs):.2f}")
    return 0


def _load_records(d: Path) -> list[dict]:
    recs = []
    for f in sorted((d / "samples").glob("*.json")):
        r = json.loads(f.read_text(encoding="utf-8"))
        if r.get("replayable", True) and r.get("b") and r.get("c") and r["kind"] != "m10":
            recs.append(r)
    return recs


def _pct(a: int, n: int) -> str:
    return f"{a} ({_fmt(_rate(a, n))})"


def render_compare(cols: list[tuple[str, list[dict]]]) -> str:
    """并排对比（纯函数）。只比所有列都有的样本；超大 PR 不进主表（与 summarize 口径一致）。"""
    common = set.intersection(*[{r["pr"] for r in recs} for _, recs in cols])
    cols = [(lab, [r for r in recs if r["pr"] in common]) for lab, recs in cols]
    sms = [(lab, summarize(recs), recs) for lab, recs in cols]
    L = [
        "# 评审前自查·历史盲测第二轮：并排对比",
        "",
        f"共同样本 {len(common)} 个（超大 PR 不进主表）。每列里 B/C 的命中 = 裁判三条标准全满足（hit）。",
        "",
        "## 1. 根因级召回（hit，按类；每格 B / C）",
        "",
        "| 类 | 根因数 | " + " | ".join(lab for lab, _, _ in sms) + " |",
        "|---|---|" + "---|" * len(sms),
    ]
    for k in [*CLASSES, "O", "ALL"]:
        rows = [sm["recall_main"].get(k) for _, sm, _ in sms]
        if not rows[0]:
            continue
        cells = [
            f"B {_pct(r['B_hit'], r['n'])} / C {_pct(r['C_hit'], r['n'])}" if r else "n/a"
            for r in rows
        ]
        L.append(f"| {k} | {rows[0]['n']} | " + " | ".join(cells) + " |")
    for lab, sm, _ in sms:
        jf = sm["judge_failed"]
        if jf["samples"]:
            L.append(
                f"\n> {lab}：裁判失败 {jf['samples']} 个样本（B 组 {jf['b']}、C 组 {jf['c']}），已排除出召回与精度。"
            )
    L += ["", "hit+partial（ALL）：", ""]
    for lab, sm, _ in sms:
        r = sm["recall_main"]["ALL"]
        L.append(
            f"- {lab}：B {_pct(r['B_hit_partial'], r['n'])}，C {_pct(r['C_hit_partial'], r['n'])}"
        )
    L += ["", "## 2. C − B 增量（根因级 hit）", ""]
    for lab, sm, _ in sms:
        r, inc = sm["recall_main"]["ALL"], sm["incremental"]
        L.append(
            f"- {lab}：{_fmt(inc['C_minus_B_recall'])}（仅 C 命中 {r['only_C']}、仅 B 命中 {r['only_B']}）；"
            f"增量费用 ${inc['delta_cost']:.2f}"
        )
    L += [
        "",
        "## 3. 确认精度（成立 /（成立+不成立）；裁判是模型，agentic 的发现常指向 diff 之外，裁判只看 diff，拿不准会偏多）",
        "",
        "| 范围 | 列 | B 发现 | B 成立 | B 不成立 | B 拿不准 | B 精度 | C 发现 | C 成立 | C 不成立 | C 拿不准 | C 精度 | B/C 每 PR 发现数 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for scope, key in (("P1 样本·全部发现", "precision_main"), ("对照组", "precision_control")):
        for lab, sm, _ in sms:
            b, c = sm[key]["b"], sm[key]["c"]
            L.append(
                f"| {scope} | {lab} | {b['all']['n']} | {b['all']['成立']} | {b['all']['不成立']} | {b['all']['拿不准']} | {_fmt(b['all']['precision'])}"
                f" | {c['all']['n']} | {c['all']['成立']} | {c['all']['不成立']} | {c['all']['拿不准']} | {_fmt(c['all']['precision'])}"
                f" | {_num(b['per_pr'])} / {_num(c['per_pr'])} |"
            )
    L += ["", "## 4. 工具调用（agentic 列）", ""]
    for lab, _, recs in sms:
        tc = {
            g: [r[g].get("tool_calls") for r in recs if r[g].get("tool_calls") is not None]
            for g in "bc"
        }
        if not tc["b"]:
            continue
        lim = sum(bool(r[g].get("limit_hit")) for r in recs for g in "bc")
        L.append(
            f"- {lab}：每次运行平均工具调用 B {_num(_rate(sum(tc['b']), len(tc['b'])))} / C {_num(_rate(sum(tc['c']), len(tc['c'])))}；"
            f"触顶 {lim} / {len(tc['b']) * 2} 次运行；"
            f"读过 patterns.md 的运行 "
            f"{sum(any('lessons/patterns' in t for t in r[g].get('touched', [])) for r in recs for g in 'bc')}"
        )
    L += ["", "## 5. 费用", ""]
    for lab, sm, _ in sms:
        c = sm["cost"]
        L.append(
            f"- {lab}：B ${c['B']:.2f}，C ${c['C']:.2f}，裁判 ${c['judge']:.2f}，其它 ${c['other']:.2f}；"
            f"合计 ${sum(c.values()):.2f}"
        )
    L += ["", "## 6. 逐 PR 命中变化（新配置相对第二列：Sonnet 重判的旧配置）", ""]
    if len(sms) >= 3:
        base = {r["pr"]: r for r in sms[1][2] if r["kind"] == "p1" and not r.get("mega")}
        for r in sms[2][2]:
            o = base.get(r["pr"])
            if not o:
                continue
            for g, key in (("B", "B"), ("C", "C")):
                gained = sum(x[key] == "hit" for x in r["rcs"]) - sum(
                    x[key] == "hit" for x in o["rcs"]
                )
                if gained:
                    L.append(f"- #{r['pr']} {g} 命中变化 {gained:+d}")
    return "\n".join(L) + "\n"


def cmd_compare(args: argparse.Namespace) -> int:
    cols = []
    for spec in args.col:
        lab, _, d = spec.partition("=")
        cols.append((lab, _load_records(REPLAY / d)))
    out = REPLAY / args.out
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.md").write_text(render_compare(cols), encoding="utf-8")
    print(f"写入 {out}/summary.md")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--seed", type=int, default=20261217)
    r.add_argument("--per-class", type=int, default=10)
    r.add_argument("--classes", default="")
    r.add_argument("--controls", type=int, default=20)
    r.add_argument("--m10", action="store_true")
    r.add_argument("--workers", type=int, default=4)
    r.add_argument("--resume", default="")
    r.add_argument(
        "--agentic",
        action="store_true",
        help="B/C 改为带只读工具（read_file / grep / list_dir，限被评提交快照）的多轮调用，effort=high",
    )
    r.add_argument("--only", default="", help="逗号分隔的 PR 号：只跑计划里的这几个（试跑用）")
    r.add_argument(
        "--exclude-from",
        action="append",
        help="已跑过的运行目录：其中的 PR 不再入样（试跑样本与评分样本分开）",
    )
    rj = sub.add_parser("rejudge", help="不重跑 B/C，只用当前裁判把旧运行的输出重新判一遍")
    rj.add_argument("--src", required=True, help="旧运行目录名（replay/ 下，如 full1）")
    rj.add_argument(
        "--out", required=True, help="新运行目录名（replay/ 下，如 full2/old_rejudged）"
    )
    rj.add_argument("--workers", type=int, default=4)
    cp = sub.add_parser("compare", help="并排出对比报告")
    cp.add_argument("--out", required=True, help="报告目录名（replay/ 下，如 full2）")
    cp.add_argument("--col", action="append", required=True, help="标签=运行目录名，可多次")
    args = ap.parse_args(argv)
    if args.cmd == "rejudge":
        return cmd_rejudge(args)
    if args.cmd == "compare":
        return cmd_compare(args)
    return cmd_run(args)


if __name__ == "__main__":
    raise SystemExit(main())
