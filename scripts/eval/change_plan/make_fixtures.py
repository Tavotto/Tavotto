#!/usr/bin/env python3
"""按真实 manifest 生成离线 fixture（预存的「模型回答」）。重跑：`python make_fixtures.py`，结果提交进仓库。

五套，都是**手工构造的回答模式**，不是某个真模型的录音（真模型的数字只能用 `harness.py run --model-from real` 测）：

* `ideal`：当前回答格式下能写出的最好答案——逐条列出需要改的元素与属性。
* `partial`：「只处理了一部分」：多处改动的任务只给前一半（典型：标题和坐标轴标题改了、刻度文字 / 图例 / 图内文字漏了）；
  单个目标的任务改到同角色的另一个元素上（改错对象）。
* `near_miss`：理想回答差一点——多处改动少最后一条、单条改动把值改错。用来证明断言不会放过「差一点」。
* `hides_text`：理想回答之外多把一个坐标轴标题藏起来（模型误伤）。证明「文字还得看得见」的检查有牙齿。
* `needs_script`：整条交给脚本（`unhandled: needs_script`、不给任何改动）——「所有字体改 7pt，方案一处没改」的症状。

fixture 的格式就是模型回答的 JSON 原样（`{groups: [...], unhandled: [...]}`），harness 直接透传给提议校验。
以后提议加了别的形状（比如批量改动 `bulk`），往 `fixtures/<新集>/` 放对应回答即可，harness 不用改。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
# 仓库守卫：入口脚本要把 stdout / stderr 钉成 UTF-8（Windows 被重定向时才不丢中文）
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(HERE))
os.environ.setdefault("TAVOTTO_CONFIG_DIR", tempfile.mkdtemp(prefix="cp-eval-cfg-"))
os.environ.setdefault("TAVOTTO_DATA_DIR", tempfile.mkdtemp(prefix="cp-eval-data-"))
import cpe_checks as checks  # noqa: E402
import harness  # noqa: E402

COMMENT = "a1"


def _field(el: dict, prop: str):
    return checks._field(el, prop)


def solve(task: dict, manifest: dict) -> list[dict]:
    """理想改动列表：`[{gid, prop, value}]`（同一 (gid, prop) 只留最后一次）。"""
    els = checks.elements(manifest)
    out: dict[tuple[str, str], object] = {}

    def text_holders(scope):
        """要改文字属性的元素：刻度文字改它所属的刻度组（`xticks` / `yticks`），其余改自己。"""
        for el in els:
            role = el.get("role", "")
            item = {"gid": el["gid"], "role": "ticklabel" if role == "ticks" else role}
            if (role == "ticks" or el.get("text_block")) and checks.in_scope(item, scope):
                yield el

    for spec in task["checks"]:
        kind = spec["check"]
        scope = spec.get("scope")
        if kind == "text_size":
            for el in text_holders(scope):
                if _field(el, "fontsize")[0]:
                    out[(el["gid"], "fontsize")] = spec["value"]
        elif kind == "text_size_delta":
            for el in text_holders(scope):
                has, val = _field(el, "fontsize")
                if has:
                    out[(el["gid"], "fontsize")] = round(val + spec["delta"], 2)
        elif kind == "text_face":
            for el in text_holders(scope):
                if _field(el, "fontfamily")[0]:
                    out[(el["gid"], "fontfamily")] = spec["value"]
        elif kind == "text_weight":
            for el in text_holders(scope):
                if _field(el, "weight")[0]:
                    out[(el["gid"], "weight")] = spec["value"]
        elif kind == "text_is":
            out[(spec["gid"], "text")] = spec["value"]
        elif kind == "prop":
            for el in els:
                if (
                    checks.in_scope({"gid": el["gid"], "role": el.get("role", "")}, scope)
                    and _field(el, spec["prop"])[0]
                ):
                    out[(el["gid"], spec["prop"])] = spec["value"]
        # text_unchanged / prop_unchanged / lim_positive：理想回答什么都不用多做
    # 同一个元素的字号 / 字体既落在整体上又落在图例项上时不会重复：key 已去重
    return [{"gid": g, "prop": p, "value": v} for (g, p), v in out.items()]


def answer(changes: list[dict]) -> dict:
    if not changes:
        return {
            "intent": "edit",
            "groups": [],
            "unhandled": [{"comment_id": COMMENT, "reason": "needs_script"}],
        }
    return {
        "intent": "edit",
        "groups": [{"comment_id": COMMENT, "changes": changes}],
        "unhandled": [],
    }


def partial(task: dict, manifest: dict, changes: list[dict]) -> list[dict]:
    if len(changes) > 1:
        return changes[: (len(changes) + 1) // 2]
    # 单个目标：改到同角色的另一个元素上
    if not changes:
        return []
    only = changes[0]
    by = {e["gid"]: e for e in checks.elements(manifest)}
    role = by[only["gid"]].get("role")
    for el in checks.elements(manifest):
        if el.get("role") == role and el["gid"] != only["gid"] and _field(el, only["prop"])[0]:
            return [{**only, "gid": el["gid"]}]
    return []


def near_miss(changes: list[dict], manifest: dict) -> list[dict]:
    """理想回答差一点点：多处改动少最后一条**有效**改动（值本来就对的那些不算）；单条改动把值改错（变异反证：断言必须因此变红）。"""
    by = {e["gid"]: e for e in checks.elements(manifest)}

    def effective(c: dict) -> bool:
        has, cur = _field(by[c["gid"]], c["prop"])
        return not (has and checks._val_eq(cur, c["value"]))

    if len(changes) > 1:
        last = max((i for i, c in enumerate(changes) if effective(c)), default=None)
        return changes if last is None else changes[:last] + changes[last + 1 :]
    if not changes:
        return []
    only = dict(changes[0])
    v = only["value"]
    if isinstance(v, bool):
        only["value"] = not v
    elif isinstance(v, (int, float)):
        only["value"] = v + 1
    else:
        only["value"] = f"{v}x"
    return [only]


def hides_a_label(changes: list[dict], manifest: dict) -> list[dict]:
    """理想回答之外**多藏起一个坐标轴标题**（模型误伤）。没有任何任务允许这样做，断言必须因此变红。"""
    label = next(
        e["gid"]
        for e in checks.elements(manifest)
        if e.get("role") == "axis_label"
        and checks.in_scope({"gid": e["gid"], "role": "axis_label"}, None)
    )
    return [*changes, {"gid": label, "prop": "visible", "value": False}]


def main() -> int:
    tasks = harness.load_tasks()
    root = HERE / "fixtures"
    by_script: dict[str, list[dict]] = {}
    for t in tasks:
        by_script.setdefault(t["script"], []).append(t)
    work = Path(tempfile.mkdtemp(prefix="cp-eval-fx-"))
    for script, group in by_script.items():
        proc, render = harness.spawn_worker(work / script, script)
        try:
            manifest = render([])["manifest"]
        finally:
            proc.kill()
            proc.wait(timeout=10)
        for t in group:
            ideal = solve(t, manifest)
            sets = {
                "ideal": answer(ideal),
                "partial": answer(partial(t, manifest, ideal)),
                "near_miss": answer(near_miss(ideal, manifest)),
                "hides_text": answer(hides_a_label(ideal, manifest)),
                "needs_script": answer([]),
            }
            for name, ans in sets.items():
                d = root / name
                d.mkdir(parents=True, exist_ok=True)
                (d / f"{t['id']}.json").write_text(
                    json.dumps(ans, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
                )
        print(f"{script}: {len(group)} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
