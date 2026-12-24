"""结构块形状的同源对（ADR 0245）：`answerblocks.clean` 的输出 ↔ 前端 `ChangePlanAnswer` 与 `AnswerBlocks` 组件。

两侧各读 `tests/golden/answer_blocks.json`，不读对方源码（前端：`web/src/components/changePlan/answerBlocks.golden.test.tsx`）。
`answer` 与 `enums` 由本侧实现生成，`texts` 是手写的「屏幕上必须看得到的字」。改了形状或加了种类：
先改后端，跑 `python tests/test_answer_blocks_golden.py` 重写文件，再改前端，两侧都过才算数。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from tavotto.engine import answerblocks as ab, answerfacts as af

HERE = Path(__file__).parent
GOLDEN = HERE / "golden" / "answer_blocks.json"
GIDS = frozenset({"ax0.legend", "ax0.title"})
SWITCHES = {name: True for name in ab.SUB_DEFAULTS}


def _el(gid: str, role: str, **fields) -> dict:
    editable = [{"prop": k, "value": v} for k, v in fields.items()]
    return {"gid": gid, "role": role, "label": gid, "editable": editable}


FIGURE = {
    "elements": [
        _el("l1", "line", color="#d62728", label="对照"),
        _el("l2", "line", color="#2ca02c", label="低剂量"),
        _el("fig", "figure", size_mm=[131, 90]),
        _el("t1", "ticklabel", fontsize=8),
    ]
}
NATURE = {
    "name": "Nature",
    "chosen": True,
    "rules": {"single_column_width_mm": 89, "double_column_width_mm": 183, "min_font_size_pt": 7},
}


#: 期刊对照写死：这里守的是形状。取真实期刊库的话，每改一次期刊规则这份样例就过期一次（取数由 `test_answerfacts.py` 看护）
JOURNALS = {
    "journals": [{"id": "nature", "label": "Nature"}, {"id": "science", "label": "Science"}],
    "rows": [
        {"id": "single_mm", "values": [89.0, None], "differs": True},
        {"id": "double_mm", "values": [183.0, None], "differs": True},
        {"id": "min_font_pt", "values": [None, 5.0], "differs": True},
        {"id": "min_dpi", "values": [300.0, 300.0], "differs": False},
    ],
    "rev": 1,
}


def _ctx() -> af.AnswerContext:
    worker = json.loads(
        (HERE / "fixtures" / "answer_relations_worker.json").read_text(encoding="utf-8")
    )
    return af.AnswerContext(
        vision=af.vision(FIGURE),
        fit=af.fit(FIGURE, NATURE),
        journals=copy.deepcopy(JOURNALS),
        relations=af.relations(worker["RelLegend"]),
    )


#: (名字, 模型写的 `answer`, 屏幕上必须看得到的字)
CASES: list[tuple[str, dict, list[str]]] = [
    (
        "checks",
        {
            "lead": "2 处要改。",
            "main": {
                "kind": "checks",
                "items": [
                    {"label": "图宽", "value": "120 mm", "status": "fail", "hint": "单栏 89 mm"},
                    {"label": "字号", "value": "6 pt", "status": "warn", "gid": "ax0.title"},
                    {"label": "分辨率", "value": "矢量", "status": "ok"},
                    "线太细",
                ],
            },
            "next": [{"label": "按单栏改", "say": "把图宽改成 89 mm"}],
            "note": "依据作者指南",
        },
        ["2 处要改。", "图宽", "120 mm", "单栏 89 mm", "字号", "6 pt", "分辨率", "矢量", "线太细"]
        + ["按单栏改", "依据作者指南"],
    ),
    (
        "options",
        {
            "lead": "两种放法。",
            "main": {
                "kind": "options",
                "items": [
                    {
                        "title": "移到左上角",
                        "detail": "那里没有数据",
                        "say": "把图例移到左上角",
                        "recommended": True,
                        "gid": "ax0.legend",
                        "look": "legend-inside-tl",
                    },
                    {"title": "移到图外", "detail": "曲线全露出", "look": "legend-outside"},
                ],
            },
        },
        ["两种放法。", "移到左上角", "那里没有数据", "移到图外", "曲线全露出"],
    ),
    (
        "palettes",
        {
            "lead": "换一套。",
            "main": {
                "kind": "palettes",
                "series": 3,
                "items": [{"id": "okabe-ito", "why": "色盲安全", "recommended": True}],
            },
        },
        ["换一套。", "色盲安全"],
    ),
    (
        "colormaps",
        {
            "lead": "用发散色带。",
            "main": {
                "kind": "colormaps",
                "items": [{"id": "RdBu_r", "why": "正负对称"}, {"id": "viridis", "why": "均匀"}],
            },
        },
        ["用发散色带。", "RdBu_r", "正负对称", "viridis", "均匀"],
    ),
    (
        "ask",
        {
            "lead": "先定参数。",
            "main": {
                "kind": "ask",
                "fields": [{"label": "栏宽", "options": ["单栏", "双栏"], "initial": "双栏"}],
                "say": "按规格改",
            },
        },
        ["先定参数。", "栏宽", "双栏"],
    ),
    (
        "tune",
        {
            "lead": "字号偏小。",
            "main": {
                "kind": "tune",
                "items": [
                    {
                        "label": "标题字号",
                        "unit": "pt",
                        "from": 6,
                        "to": 7,
                        "sample": "text",
                        "targets": [{"gid": "ax0.title", "prop": "fontsize"}],
                    },
                    {"label": "线宽", "unit": "pt", "to": 1.5, "sample": "line"},
                ],
                "say": "按这些数值改",
            },
        },
        ["字号偏小。", "标题字号", "线宽"],
    ),
    (
        "text",
        {
            "lead": "用 SD。",
            "main": {"kind": "text", "text": "SD 说明分散程度。"},
            "sketch": "sd-sem",
        },
        ["用 SD。", "SD 说明分散程度。"],
    ),
    (
        "steps",
        {
            "lead": "分两步。",
            "main": {"kind": "steps", "items": [{"text": "拆成系列", "done": True}, "加右轴"]},
        },
        ["分两步。", "拆成系列", "加右轴"],
    ),
    ("vision", {"lead": "分不开。", "main": {"kind": "vision"}}, ["分不开。", "对照", "低剂量"]),
    (
        "fit",
        {"lead": "字会变小。", "main": {"kind": "fit", "target": "single"}},
        ["字会变小。", "131", "89"],
    ),
    (
        "journals",
        {"lead": "栏宽不同。", "main": {"kind": "journals"}},
        ["栏宽不同。", "Nature", "Science"],
    ),
    (
        "relations",
        {"lead": "有 2 处。", "main": {"kind": "relations"}},
        ["有 2 处。", "Control", "Low dose"],
    ),
    (
        "loose",
        {
            "lead": "结论。",
            "main": {"kind": "table", "items": [{"label": "字号", "value": "5 pt"}]},
        },
        ["结论。", "字号", "5 pt"],
    ),
    ("lead only", {"lead": "不用改。"}, ["不用改。"]),
]


def build() -> dict:
    ctx = _ctx()
    cases = []
    for name, raw, texts in CASES:
        answer, _, _ = ab.clean(raw, gids=GIDS, ctx=ctx, **SWITCHES)
        cases.append({"name": name, "answer": answer, "texts": texts})
    return {
        "enums": {
            "kinds": sorted(
                {*ab.KINDS, ab.COLORMAPS_KIND, ab.TUNE_KIND, ab.STEPS_KIND, *ab.COMPUTED_KINDS}
            ),
            "looks": sorted(ab.LOOKS),
            "sketches": sorted((*ab.SKETCHES, *ab.LOOK_SKETCHES)),
        },
        "cases": cases,
    }


def test_the_golden_file_is_what_clean_produces():
    assert json.loads(GOLDEN.read_text(encoding="utf-8")) == json.loads(json.dumps(build()))


def test_every_kind_has_a_case():
    got = build()
    kinds = {(c["answer"].get("main") or {}).get("kind") for c in got["cases"]} - {None}
    assert kinds == set(got["enums"]["kinds"])


if __name__ == "__main__":
    GOLDEN.write_text(json.dumps(build(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
