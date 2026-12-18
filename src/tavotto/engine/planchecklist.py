"""修改方案的「要求清单」（ADR 0243 §二 3–7，第一期 PR 7）：纯函数，不起模型、不碰磁盘。

清单由本地持有：首次执行时从用户原话识别可独立处理的要求（统一字号、统一字体按 `fontuniform` 的小句判，其余整句记成一项 `other`），
每项关联原话片段与稳定编号（`r1` `r2` …，按「字号、字体、其余」排）。五种状态：

* `verified`：本地证据确认（字号 / 字体由 `fontuniform` 在脚本自身的 manifest 上核对，不齐就不是它）；
* `reported_done`：Agent 自报已做、本地无法独立确认；
* `pending`：本地核对不达标，或 Agent 自报「未做」；
* `blocked`：Agent 自报「无法做」；
* `unknown`：自报缺失、格式损坏、被截断，或本地核不了。

能本地量化的以本地为准（自报只记在 `claim` 里，不改状态）。Agent 只能更新状态，不能删项：清单永远是本地建的那几项，
自报里多出来的编号忽略、少报的项记 `unknown`。
"""

from __future__ import annotations

import re

from . import fontuniform

STATES = ("verified", "reported_done", "pending", "blocked", "unknown")

#: 每条原话片段与依据的长度上限（清单要落进 plan.json）
_TEXT_MAX = 200
_REASON_MAX = 80
#: 清单项数上限（原话最长 2000 字，小句再多也只记前几项；多出来的并进 `other`）
_MAX_ITEMS = 6

#: 续做时给 Agent 的固定文字（ADR 0243 §三 9）：只含编号、用户原话片段与核对反馈（`fontuniform.report` 同形状，在既有外发范围内）
LEFTOVER_HEADER = "\n\n[续做说明] 上一轮结束后，下列要求经核对仍未完成，请只补做这些，其余已改好的部分保持不变：\n"
#: 自报格式（ADR 0243 §二 4）：续做轮的最后一条回复按此逐项报告；只更新状态、不能增删项目
REPORT_HEADER = (
    "\n\n[完成情况] 请在本轮最后一条回复里逐项报告上面各项的完成情况，每项一行，格式为"
    "「编号 | 已做 或 未做 或 无法做 | 一句依据」，不要增删项目、不要改编号。项目如下：\n"
)

_CLAIMS = {"已做": "done", "未做": "todo", "无法做": "cannot"}
_REPORT_LINE = re.compile(
    r"^[\s>*\-•`|]*(r\d{1,3})\s*[|｜:：]\s*(已做|未做|无法做)\s*(?:[|｜:：]\s*(.*?))?[\s`|]*$",
    re.IGNORECASE,
)


def _clip(text: object, limit: int) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def build(instruction: object) -> list[dict]:
    """用户原话 → 清单（全部 `unknown`）。原话空 → 空清单。不另起模型调用。"""
    if not isinstance(instruction, str) or not instruction.strip():
        return []
    parts = fontuniform.requirement_parts(instruction)
    whole = instruction.strip()
    raw: list[tuple[str, str]] = []
    if fontuniform.target_pt(whole) is not None:
        raw.append(("font_size", parts["size"] or whole))
    if fontuniform.target_family(whole) is not None:
        raw.append(("font_family", parts["family"] or whole))
    if parts["rest"]:
        raw.append(("other", "，".join(parts["rest"])))
    items = []
    for i, (kind, text) in enumerate(raw[:_MAX_ITEMS], 1):
        items.append(
            {
                "id": f"r{i}",
                "kind": kind,
                "text": _clip(text, _TEXT_MAX),
                "state": "unknown",
                "check": None,
                "claim": None,
            }
        )
    return items


def _settle(item: dict) -> None:
    """按「本地核对 > Agent 自报 > 无」定状态。"""
    check, claim = item.get("check"), item.get("claim")
    if check == "even":
        item["state"] = "verified"
    elif check == "uneven":
        item["state"] = "pending"
    elif claim == "done":
        item["state"] = "reported_done"
    elif claim == "todo":
        item["state"] = "pending"
    elif claim == "cannot":
        item["state"] = "blocked"
    else:
        item["state"] = "unknown"


def apply_report(items: list[dict], reply: object, *, usable: bool = True) -> None:
    """Agent 本轮的自报（`reply` = 最后一条回复）→ 更新各项的 `claim` / `reason`。
    `usable` = False（输出被截断 / 这一轮没正常结束）：整份自报不采信，各项自报记 `unknown`。
    容错：缺失、格式损坏、只报了一部分 → 没报到的项 `unknown`；编号不在清单里的忽略；同一编号前后矛盾 → 该项 `unknown`；
    本地能核的项照旧以本地为准（自报只留在 `claim`）。"""
    found: dict[str, tuple[str, str]] = {}
    conflict: set[str] = set()
    if usable and isinstance(reply, str):
        for line in reply.splitlines():
            m = _REPORT_LINE.match(line.strip())
            if m is None:
                continue
            iid, claim = m.group(1).lower(), _CLAIMS[m.group(2)]
            reason = _clip(m.group(3) or "", _REASON_MAX)
            if iid in found and found[iid][0] != claim:
                conflict.add(iid)
            found.setdefault(iid, (claim, reason))
    for it in items:
        hit = None if it["id"] in conflict else found.get(it["id"])
        it["claim"] = hit[0] if hit else None
        if hit and hit[1]:
            it["reason"] = hit[1]
        else:
            it.pop("reason", None)
        _settle(it)


def apply_local(
    items: list[dict],
    script_manifests: object,
    preview_manifests: object,
    pt: float | None,
    family: str | None,
) -> dict:
    """本地核对（每轮重新核所有可核对项）。`script_manifests` = 候选脚本自己画出来的各图 manifest（不套用户 override：
    override 在方案之外、Agent 改不了，不拿它去催，ADR 0243 §二 7）；`preview_manifests` = 套了 override 的「改后」图的 manifest，
    只用来标 `masked`（脚本已齐、预览仍不齐 = 被 override 盖住）。
    → `{"size": [uneven…], "family": [uneven_family…]}`，没核的键是 None；看不出（没 manifest / 目标字体没装）= `check` 记 None。"""
    out: dict = {"size": None, "family": None}
    has_scripts = isinstance(script_manifests, dict) and bool(script_manifests)
    for it in items:
        if it["kind"] == "font_size" and pt is not None and has_scripts:
            bad = fontuniform.uneven(script_manifests, pt)
            out["size"] = bad
            it["check"] = "uneven" if bad else "even"
            if bad:
                it.pop("masked", None)
            elif fontuniform.uneven(preview_manifests, pt):
                it["masked"] = True
            else:
                it.pop("masked", None)
        elif it["kind"] == "font_family" and family and has_scripts:
            if not fontuniform.target_installed(script_manifests, family):
                it["check"] = None
                continue
            bad = fontuniform.uneven_family(script_manifests, family)
            out["family"] = bad
            it["check"] = "uneven" if bad else "even"
            if bad:
                it.pop("masked", None)
            elif fontuniform.uneven_family(preview_manifests, family):
                it["masked"] = True
            else:
                it.pop("masked", None)
        elif it["kind"] in ("font_size", "font_family"):
            it["check"] = None
        _settle(it)
    return out


def pending(items: list[dict]) -> list[dict]:
    return [it for it in items if it.get("state") == "pending"]


def leftover_text(items: list[dict], local: dict, pt: float | None, family: str | None) -> str:
    """续做时附给 Agent 的固定文字 + 未完成项（编号、原话片段、`fontuniform.report` 同形状的不齐清单）+ 自报格式与全部项目清单。"""
    lines = [LEFTOVER_HEADER.rstrip("\n") + "\n"]
    for it in pending(items):
        lines.append(f"- {it['id']}：{it['text']}\n")
        if it["kind"] == "font_size" and pt is not None and local.get("size"):
            lines.append(fontuniform.report(local["size"], pt) + "\n")
        if it["kind"] == "font_family" and family and local.get("family"):
            lines.append(fontuniform.report_family(local["family"], family) + "\n")
    lines.append(REPORT_HEADER.rstrip("\n") + "\n")
    for it in items:
        lines.append(f"- {it['id']}：{it['text']}\n")
    return "".join(lines).rstrip("\n")


def progress_key(items: list[dict], local: dict) -> tuple[int, int]:
    """进展度量（越小越好）：(未完成项数, 不齐的元素总数)。核对结果没有改善就不算进展（ADR 0243 §三 11）。"""
    bad = sum(int(g.get("count") or 0) for k in ("size", "family") for g in (local.get(k) or []))
    return len(pending(items)), bad
