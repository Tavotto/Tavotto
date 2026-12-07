"""多图排版助手离线评测（ADR 0235 §十一）：不调真模型，进 CI 的轻量用例由 `tests/test_layout_story_eval.py` 调用 `run()`。

三件事：

* **意图合法性**：构造合法 / 非法意图（`CASES`），核对规则（`layoutintent.check`）逐条红绿；
* **摘要体积**：2 / 3 / 4 / 6 / 8 张（再加 14 张验证降级）的合成画布，每图 ≤ `MAX_FIGURE_CHARS`、整份 ≤ `MAX_DIGEST_CHARS`，
  超过 12 张完整描述的降级且 `elided` 如实；量不到的图写 `measured: false`；
* **隐私看护**：在输入里**种哨兵**（数据值、脚本路径、刻度文字、标题、图内自由文字、显示名、组名、画布文字、没起名的曲线名），
  断言它们**不出现**在摘要与发给模型的整串提示里；隐私句列出的（文件名、轴标题、系列名）**必须在**。
  判据是「哨兵不出现」，**不是**「没有数字」：坐标轴范围本来就是数字。

返回 `{"ok": bool, "problems": [...], "sizes": {n: {...}}}`；问题为空才算过。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):  # Windows 被捕获 / 重定向时中文输出不丢（两条流都要钉）
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:  # 直接 `python evalset.py` 时
    sys.path.insert(0, str(ROOT / "src"))

from tavotto.engine import layoutarrange, layoutdigest, layoutintent  # noqa: E402

SIZES = (2, 3, 4, 6, 8)
SENTINELS = (
    "SENTINEL-DATA-VALUE-31415",
    "/Users/sentinel/SECRET-SCRIPT.py",
    "SENTINEL-TICK",
    "SENTINEL-TITLE",
    "SENTINEL-FREE-TEXT",
    "SENTINEL-DISPLAY-NAME",
    "SENTINEL-GROUP",
    "SENTINEL-CANVAS-TEXT",
    "SENTINEL-LABEL-DECOY",
    "SENTINEL-UNNAMED-CURVE",
)
EXPECTED_PRESENT = ("figs/fig1.py", "Time (min)", "Signal (a.u.)", "Sample 0")


def _el(gid, role, label=None, identity=None, **editable):
    el = {"gid": gid, "role": role, "bbox": [0.1, 0.1, 0.8, 0.8], "label": label}
    if identity:
        el["identity"] = identity
    if editable:
        el["editable"] = [{"prop": k, "value": v} for k, v in editable.items()]
    return el


def manifest(n_series: int = 2) -> dict:
    els = [
        _el("axes_0", "axes", xlim=[0, 60], ylim=[0, 100], xscale="linear", yscale="linear"),
        _el("axes_0.xlabel", "axis_label", "X 轴", text="Time (min)"),
        _el("axes_0.ylabel", "axis_label", "Y 轴", text="Signal (a.u.)"),
        _el("axes_0.title", "title", "标题", text="SENTINEL-TITLE"),
        _el("axes_0.tick", "ticklabel", "SENTINEL-TICK", text="SENTINEL-TICK"),
        _el("axes_0.text", "text", "SENTINEL-FREE-TEXT", text="SENTINEL-FREE-TEXT"),
        _el("axes_0.lines_u", "line", "曲线 SENTINEL-UNNAMED-CURVE"),  # 没起名：无 identity
        _el("axes_0.legend", "legend", "图例"),
    ]
    for i in range(n_series):
        els.append(_el(f"axes_0.lines_{i}", "line", f"曲线 “Sample {i}”", identity=f"h{i:02d}"))
    els[0]["editable"].append({"prop": "data_hint", "value": "SENTINEL-DATA-VALUE-31415"})
    return {"size_mm": [80, 60], "elements": els}


def canvas(n: int) -> dict:
    objs = []
    for i in range(1, n + 1):
        o = {
            "id": f"o_panel{i:03d}",
            "type": "panel",
            "x": 10 + (i - 1) % 2 * 90,
            "y": 10 + (i - 1) // 2 * 70,
            "w": 80,
            "h": 60,
            "fileId": f"figs/fig{i}.py",
            "fileKind": "pdf",
            "overrides": [],
        }
        if i == 1:
            o.update(
                name="SENTINEL-DISPLAY-NAME",
                script="/Users/sentinel/SECRET-SCRIPT.py",
                groupName="SENTINEL-GROUP",
            )
        objs.append(o)
    objs.append(
        {"id": "t1", "type": "text", "x": 1, "y": 1, "w": 5, "h": 5, "text": "SENTINEL-CANVAS-TEXT"}
    )
    # 序号标签：「(a)」形的进摘要（只文字本身）；长得像标签、后面带别的字的是普通画布文字，一个字都不许进
    objs.append({"id": "l1", "type": "text", "x": 11, "y": 11, "w": 6, "h": 4, "text": "(a)"})
    objs.append(
        {
            "id": "l2",
            "type": "text",
            "x": 101,
            "y": 11,
            "w": 40,
            "h": 4,
            "text": "(b) SENTINEL-LABEL-DECOY",
        }
    )
    return {"id": "c", "page": {"w": 200, "h": 40 + 70 * ((n + 1) // 2)}, "objects": objs}


def build_digest(n: int) -> tuple[dict, list[str]]:
    clean = layoutarrange.check_canvas(canvas(n))
    only = [o for o in clean["objects"] if o["type"] == "panel"]
    scope = [o["id"] for o in only]
    digest = layoutdigest.build(clean, scope=scope)
    panels = {
        f"P{i}": {"panel": o, "draw_manifest": manifest(8 if n >= 6 else 2)}
        for i, o in enumerate(only, start=1)
    }
    # 最后一张量不到：如实标注
    unmeasured = {f"P{n}": "no_script"}
    panels[f"P{n}"] = {"panel": only[-1]}
    return layoutdigest.with_measured(digest, panels, unmeasured), scope


def _size(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))


# (意图, 范围, 期望原因码 | None)；None = 合法
CASES: list[tuple[object, list[str], str | None]] = [
    (
        {"order": ["P2", "P1"], "compare": [["P1", "P2"]], "emphasis": "P2", "rationale": "x"},
        ["P1", "P2"],
        None,
    ),
    ({"rationale": "按位置排即可"}, ["P1", "P2"], None),
    ({"order": ["P1"], "rationale": "x"}, ["P1", "P2"], "intent_order_incomplete"),
    ({"order": ["P1", "P2", "P9"], "rationale": "x"}, ["P1", "P2"], "intent_unknown_ref"),
    (
        {"compare": [["P1", "P2"], ["P2", "P3"]], "rationale": "x"},
        ["P1", "P2", "P3"],
        "intent_compare_invalid",
    ),
    ({"emphasis": "P7", "rationale": "x"}, ["P1", "P2"], "intent_emphasis_invalid"),
    ({"order": ["P1", "P2"]}, ["P1", "P2"], "intent_no_rationale"),
    ({"order": ["P1", "P2"], "x_mm": 3, "rationale": "x"}, ["P1", "P2"], "intent_bad_shape"),
    ("先 P1 后 P2", ["P1", "P2"], "intent_bad_shape"),
]


def run() -> dict:
    problems: list[str] = []
    sizes: dict[int, dict] = {}
    for n in (*SIZES, 14):
        digest, scope = build_digest(n)
        per = [_size(f) for f in digest["figures"]]
        total = _size(digest)
        sizes[n] = {
            "max_figure_chars": max(per),
            "total_chars": total,
            "elided": digest.get("elided", 0),
        }
        if max(per) > layoutdigest.MAX_FIGURE_CHARS:
            problems.append(f"{n} 张：单图 {max(per)} 字超过上限")
        if total > layoutdigest.MAX_DIGEST_CHARS:
            problems.append(f"{n} 张：整份 {total} 字超过上限")
        last = digest["figures"][len(scope) - 1]
        if last.get("measured") is not False or last.get("unmeasured") != "no_script":
            problems.append(f"{n} 张：量不到的图没有如实标注")
        full = sum(1 for f in digest["figures"] if "legend" in f)
        if full > layoutdigest.MAX_FULL_FIGURES:
            problems.append(f"{n} 张：完整描述 {full} 张超过 {layoutdigest.MAX_FULL_FIGURES}")
        if n > layoutdigest.MAX_FULL_FIGURES and digest.get("elided", 0) < 1:
            problems.append(f"{n} 张：降级了却没记 elided")
        if digest["figures"][0].get("label") != "(a)":
            problems.append(f"{n} 张：第一张图已有的序号标签没有进摘要")
        if sum(1 for f in digest["figures"] if "label" in f) != 1:
            problems.append(f"{n} 张：标签数不对（只有第一张图有标签）")
        system, user = layoutarrange.build_prompt("排成一个故事", digest, max_chars=48_000)
        sent = system + user + json.dumps(digest, ensure_ascii=False)
        for s in SENTINELS:
            if s in sent:
                problems.append(f"{n} 张：哨兵 {s!r} 出现在发给模型的内容里")
        for want in EXPECTED_PRESENT:
            if want not in sent:
                problems.append(f"{n} 张：隐私句列出的 {want!r} 反而没有")
    for intent, scope, want in CASES:
        got, why = layoutintent.check(intent, scope)
        if why != want or (want is None) != (got is not None):
            problems.append(f"意图 {intent!r}：期望 {want}，得到 {why}")
    return {"ok": not problems, "problems": problems, "sizes": sizes}


if __name__ == "__main__":
    out = run()
    print(json.dumps(out, ensure_ascii=False, indent=1))
    sys.exit(0 if out["ok"] else 1)
