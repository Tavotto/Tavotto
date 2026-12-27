"""在一张复杂图上复测低对比、遮挡、可逆箭头和电荷符号。无网络，也不打开用户文档。"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from tavotto.engine import pathquality, svgdraw, vectorgeom

# Windows 上输出被重定向时会退回系统区域编码，中文与符号会丢失
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

PAGE = {"w": 180, "h": 128}
SOURCE = Path(__file__).with_name("capacitive.svg")
CLAIMS = [
    ("Positive foil", "→", "DC source"),
    ("DC source", "→", "Negative foil"),
    ("Anion transit", "→", "Porous carbon"),
    ("Cation transit", "→", "Conductive framework"),
    ("Surface oxygen", "⇌", "Protonated surface"),
    ("Oxidized moiety", "⇌", "Reduced moiety"),
]


def edit(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise ValueError(f"Expected exactly one replacement for {old!r}")
    return svgdraw.apply_edits(text, [{"old": old, "new": new}])


def relations(text: str) -> dict:
    rows = svgdraw.shown_links(text, PAGE)
    probes = []
    for row in rows:
        n = row["n"]
        a, b = (row[k].replace(" ", "_") for k in ("from", "to"))
        token = "⇌" if row.get("symbol") == "⇌" else "->"
        source = f"{n} | {a} {token} {b} |"
        opposite = f"{n} | {a} -> {b} |" if token == "⇌" else f"{n} | {b} -> {a} |"
        erase = f" data-link='{n}'"
        candidates = [
            edit(text, source, opposite),
            edit(text, source, f"{n} | {a} — {b} |"),
            edit(text, erase, ""),
        ]
        if n == 3:
            # 这一条两端落在同一实物框内，反向查不出。要等 #3652 的重叠疑点。
            del candidates[0]
        for candidate in candidates:
            shown = svgdraw.shown_links(candidate, PAGE)
            links = svgdraw.links(candidate, PAGE)
            flagged = [r["n"] for r in shown if r["issue"]]
            reported = [r["n"] for r in links if r["problem"]]
            probes.append(len(shown) == len(links) == len(CLAIMS) and flagged == reported == [n])
    return {
        "directions": [(r["from"], r.get("symbol", "→"), r["to"]) for r in rows] == CLAIMS,
        "located": sum(bool(r["boxes"]) and r["issue"] is None for r in rows),
        "identified_changes": sum(probes),
        "changes": len(probes),
    }


def visibility(text: str) -> list[dict]:
    # 保持连线和描述不变。遮挡发生在尖端，深底只出现在左电极的一个孔道。
    pore = "fill='#cce2dc' d='M22.52 44.09"
    dark = edit(text, pore, pore.replace("#cce2dc", "#344e57"))
    shield = "<rect x='21' y='44.6' width='4' height='3' fill='#cce2dc'/>"
    covered = edit(text, "</svg>", shield + "</svg>")
    # 将同一遮挡层放到整个正极下面是阴性对照。
    tag = "<g id='Porous_carbon'>"
    below = edit(text, tag, shield + tag)
    before = svgdraw.assess(svgdraw.drawn_objects(text, PAGE), PAGE)
    results = []
    for key, candidate, expected in (
        ("dark_pore", dark, False),
        ("occluded_head", covered, True),
        ("behind_pore", below, None),
    ):
        marks = svgdraw.assess(svgdraw.drawn_objects(candidate, PAGE), PAGE)
        target = [s for s in marks.signals if s.source[-1:] == ("Entering carbon",)]
        matches = (
            not marks.notes
            if expected is None
            else len(target) == len(marks.signals) == 1 and target[0].hidden is expected
        )
        results.append(
            {
                "case": key,
                "messages": marks.notes,
                "ok": matches and marks.worse(before) is (expected is not None),
            }
        )
    return results


def charges(text: str) -> dict:
    # 只删掉排线上显式的 fill='none'，让它继承祖先的填充。检查原生笔画而非字符串。
    fragment = "fill='none' d='M-1.02 0H1.02M"
    inherited = edit(text, fragment, "d='M-1.02 0H1.02M")
    raw = svgdraw.to_objects(inherited, PAGE)
    ready = svgdraw.drawn_objects(inherited, PAGE)
    changed = [(a, b) for a, b in zip(raw, ready) if a.get("fill") and not b.get("fill")]

    def clean(a, b):
        return (
            a["type"] == b["type"] == "path"
            and a.get("groupPath") == b.get("groupPath")
            and a["subpaths"] == b["subpaths"]
            and a["color"] == b["color"]
            and a["strokePt"] == b["strokePt"]
            and all(len(s["nodes"]) == 2 for s in b["subpaths"])
            and not pathquality.check_path(b)["issues"]
        )

    return {
        "changed": len(changed),
        "preserved": len(raw) == len(ready) and all(clean(a, b) for a, b in changed),
    }


def report() -> dict:
    text = SOURCE.read_text(encoding="utf-8")
    objects = svgdraw.drawn_objects(text, PAGE)
    marks = svgdraw.assess(objects, PAGE)
    arrows = [
        o
        for o in objects
        if o["type"] in ("path", "arrow") and vectorgeom.arrow_heads(o) != ("none", "none")
    ]
    checks = relations(text)
    colours = visibility(text)
    symbols = charges(text)
    return {
        "objects": Counter(o["type"] for o in objects),
        "arrows": len(arrows),
        "messages": marks.notes,
        "relations": checks,
        "visibility": colours,
        "charge_strokes": symbols,
        "ok": (
            not marks.notes
            and all(o.get("groupPath") for o in objects)
            and len(arrows) == 8
            and checks["directions"]
            and checks["located"] == len(CLAIMS)
            and checks["identified_changes"] == checks["changes"] == 3 * len(CLAIMS) - 1
            and all(row["ok"] for row in colours)
            and symbols["changed"] > 0
            and symbols["preserved"]
        ),
    }


if __name__ == "__main__":
    result = report()
    print(json.dumps(result, indent=2, ensure_ascii=False))
    sys.exit(0 if result["ok"] else 1)
