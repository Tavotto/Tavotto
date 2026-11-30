"""生成 corpus.json（评测集题库；以 JSON 为准入库，本脚本是出处，改题改这里再重新生成）。

    python scripts/eval/harness/hx_build_corpus.py          # 写 corpus.json
    python scripts/eval/harness/hx_build_corpus.py --check  # 只核对 corpus.json 与本脚本一致（单测用）

**不需要高级版组件**：题库只含条目批（`items`）、题面与判据；几何由本地真组件在评测时现场铺。第 1 期 10 张参考图 × 三类任务：
A 按描述画（10）· B 按参考图复刻（10）· C 改参数（7，起点 = 某张参考图的标准答案批，产出 = 修改后的**完整条目批**——第 2 期有了改参数的工具再换成补丁）。
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
OUT = HERE / "corpus.json"

import hx_predicates as P  # noqa: E402
import hx_refs  # noqa: E402
from hx_common import PAGE, A, base_canvas  # noqa: E402
from hx_native import shp  # noqa: E402

for _stream in (
    sys.stdout,
    sys.stderr,
):  # Windows 上被捕获 / 重定向时钉成 UTF-8（tests/test_windows_regressions.py）
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

B_INSTRUCTION = "照这张参考图，在画布上复刻出同样的机理图：图元、相对位置、标签和箭头都要一致。"


def _item(items: list[dict], name: str) -> dict:
    return next(it for it in items if it.get("name") == name)


def _c_tasks() -> list[dict]:
    refs = {r["id"]: r for r in hx_refs.REFS}
    out = []

    def task(tid, rid, instruction, predicates, edit, may_touch=None):
        start = refs[rid]["items"]
        ref_items = copy.deepcopy(start)
        edit(ref_items)
        out.append(
            {
                "id": tid,
                "type": "C",
                "tier": refs[rid]["tier"],
                "ref": rid,
                "instruction": instruction,
                "predicates": predicates,
                "may_touch": may_touch or [],
                "reference": ref_items,
            }
        )

    def halve(items):
        _item(items, "mem")["size_mm"][0] = 33.0
        _item(items, "mem_core")["size_mm"][0] = 31.4
        _item(items, "rec")["at"]["offset_mm"][0] = 16.5

    task("C-s01-halve-membrane", "s01-single-receptor", "把细胞膜缩短一半（受体仍在膜的正中）。",
         [{"t": "size_scaled", "name": "mem", "axis": 0, "factor": 0.5}], halve, ["mem_core", "rec"])  # fmt: skip

    def bigger_head(items):
        _item(items, "rec_head")["size_mm"] = [12.0, 12.0]

    task("C-s01-bigger-head", "s01-single-receptor", "把受体胞外的头放大一倍。",
         [{"t": "size_scaled", "name": "rec_head", "factor": 2}], bigger_head)  # fmt: skip

    def recolor(items):
        _item(items, "ion_out")["fill"] = "#DA7452"

    task("C-s02-accent-ion", "s02-ion-channel", "把胞外的钠离子换成强调色（#DA7452）填充。",
         [{"t": "fill_equals", "name": "ion_out", "to": "#DA7452"}], recolor)  # fmt: skip

    def bigger(items):
        for n in ("lig1", "lig2"):
            _item(items, n)["size_mm"] = [7.2, 7.2]

    task("C-m01-bigger-ligands", "m01-egfr-three-step", "把两个 EGF 配体都放大到原来的两倍。",
         [{"t": "size_scaled", "name": n, "factor": 2} for n in ("lig1", "lig2")], bigger)  # fmt: skip

    def squarify(items):
        _item(items, "enz")["shape"] = "rect"

    task("C-m02-square-kinase", "m02-gpcr-cascade", "把激酶（最右边那个）画成矩形。",
         [{"t": "shape_changed", "name": "enz", "to": "rect"}], squarify)  # fmt: skip

    def more_ions(items):
        i = items.index(_item(items, "i1"))
        items.insert(i, shp("o5", "ellipse", A("mem", "n", (-4, -12)), (3.2, 3.2), "soluble"))

    task("C-m03-one-more-ion", "m03-ion-gradient", "胞外再多加一个钠离子（一个圆点）。",
         [{"t": "count_delta", "kind": "shape", "delta": 1}], more_ions)  # fmt: skip

    def thick(items):
        for it in items:
            if it.get("kind") in ("shape", "arrow"):
                it["strokePt"] = 1.5

    task("C-c01-thick-lines", "c01-cell-organelles", "整体换成粗线条风格：所有形状和箭头的线宽不小于 1.5 pt。",
         [{"t": "stroke_min", "min_pt": 1.5}], thick)  # fmt: skip

    def shorter(items):
        for k in range(7, 11):
            items.remove(_item(items, f"act{k}"))

    task("C-n03-shorter-actin", "n03-integrin-actin", "把肌动蛋白丝缩短到 6 颗珠子。",
         [{"t": "count_prefix", "prefix": "act", "n": 6}], shorter, [f"act{k}" for k in range(7, 11)])  # fmt: skip

    def thicker(items):
        _item(items, "mem")["size_mm"][1] = 7.8
        _item(items, "mem_core")["size_mm"][1] = 3.3

    task("C-n10-thicker-membrane", "n10-membrane-proteins", "把细胞膜加厚到原来的 1.5 倍（宽度不变）。",
         [{"t": "size_scaled", "name": "mem", "axis": 1, "factor": 1.5}], thicker, ["mem_core"])  # fmt: skip

    def rename(items):
        _item(items, "t_mr")["text"] = "信使 RNA"

    task("C-n04-rename-mrna", "n04-transcription", "把「mRNA」这个标签改成「信使 RNA」。",
         [{"t": "text_equals", "name": "t_mr", "text": "信使 RNA"}], rename)  # fmt: skip
    return out


def build() -> dict:
    refs = hx_refs.REFS
    tasks: list[dict] = []
    for r in refs:
        tasks.append(
            {
                "id": f"A-{r['id']}",
                "type": "A",
                "tier": r["tier"],
                "ref": r["id"],
                "instruction": r["describe"],
            }
        )
    for r in refs:
        tasks.append(
            {
                "id": f"B-{r['id']}",
                "type": "B",
                "tier": r["tier"],
                "ref": r["id"],
                "image": f"refs/{r['id']}.png",
                "instruction": B_INSTRUCTION,
            }
        )
    for r in refs:
        if r.get("items_glyph"):
            tasks.append(
                {
                    "id": f"AG-{r['id']}",
                    "type": "A",
                    "tier": r["tier"],
                    "ref": r["id"],
                    "truth": "items_glyph",
                    "instruction": r["describe"] + "（可以用高级版的内置图元来画。）",
                }
            )
    tasks += _c_tasks()
    # C 类的标准答案必须过自己的判据（条目级，不要组件）
    byref = {r["id"]: r for r in refs}
    for t in tasks:
        if t["type"] == "C":
            got = P.evaluate(t, byref[t["ref"]]["items"], t["reference"])
            assert got["ok"], (t["id"], got)
    return {
        "version": 1,
        "page": PAGE,
        "canvas": base_canvas(hx_refs.PAGE),
        "refs": [
            {
                "id": r["id"],
                "tier": r["tier"],
                "title": r["title"],
                "style": r["style"],
                **(
                    {"style_note": r["style_note"], "svg": r["svg"], "expect": r["expect"]}
                    if r["style"] == "foreign"
                    else {}
                ),
                "png": f"refs/{r['id']}.png",
                "provenance": f"refs/{r['id']}.provenance.json",
                "items": r["items"],
                **({"items_glyph": r["items_glyph"]} if r.get("items_glyph") else {}),
            }
            for r in refs
        ],
        "tasks": tasks,
    }


def main() -> int:
    text_ = json.dumps(build(), ensure_ascii=False, indent=1) + "\n"
    if "--check" in sys.argv:
        return 0 if OUT.read_text(encoding="utf-8") == text_ else 1
    OUT.write_text(text_, encoding="utf-8")
    c = json.loads(text_)
    print(f"写出 {OUT}（{len(c['refs'])} 张参考图、{len(c['tasks'])} 题）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
