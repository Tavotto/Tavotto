"""评测一张带两套电荷态的整图。离线读源稿，只输出检查结果，不接触项目与账户。"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from tavotto.engine import drawdetail, drawstyle, svgdraw

PAGE = {"w": 180, "h": 128}
ROOT = Path(__file__).with_name("vacancy")
REQUIRED = {
    "4.10 Å",
    "3.94 Å",
    "7.64 × 10⁻⁶",
    "2.25 × 10⁻⁸",
    "8.17 × 10⁻¹⁸",
    "4.48 × 10⁻¹⁵",
}


def read_drawing() -> dict:
    sheet = (ROOT / "sheet.svg").read_text(encoding="utf-8").strip()
    request = drawdetail.read(sheet, svgdraw.detail_source)
    if request is None:
        raise ValueError("missing local sections")
    pieces = [
        {"id": path.stem, "svg": path.read_text(encoding="utf-8").strip()}
        for path in sorted(ROOT.glob("*.svg"))
        if path.stem != "sheet"
    ]
    return drawdetail.complete(request, {"parts": pieces}, svgdraw.detail_source)


def expected_ends() -> dict:
    # 电荷守恒。电子俘获与空穴发射减少一单位电荷，反向过程增加一单位电荷。
    sites = ("Site_2plus", "Site_plus", "Site_neutral")
    model = ("Defect_plus", "Defect_zero", "Defect_minus")
    result = {}
    for level in (0, 1):
        a, b = sites[level : level + 2]
        result[1 + 2 * level] = a, b
        result[2 + 2 * level] = b, a
        a, b = model[level : level + 2]
        for i, pair in enumerate(((a, b), (b, a), (b, a), (a, b))):
            result[5 + 4 * level + i] = pair
    return {n: (a.replace("_", " "), b.replace("_", " ")) for n, (a, b) in result.items()}


def paints(rows):
    for row in rows:
        for kind in ("fill", "color"):
            if color := row.get(kind):
                yield color
        for kind in ("fillGradient", "strokeGradient"):
            for stop in (row.get(kind) or {}).get("stops", ()):
                yield stop["color"]


def muted(color: str) -> bool:
    # 独立重算接受条件。原照、原文、对照色板不参与。
    channels = bytes.fromhex(color.removeprefix("#"))
    spread = max(channels) - min(channels)
    return spread <= 150 and spread * 100 <= max(channels) * 65


def report() -> dict:
    art = read_drawing()
    text = art["svg"]
    rows = svgdraw.drawn_objects(text, PAGE)
    links = svgdraw.shown_links(text, PAGE)
    labels = Counter(o["text"] for o in rows if o["type"] == "text")
    issues = []
    ends = {v["n"]: (v["from"], v["to"]) for v in links}
    if ends != expected_ends() or len(links) != 12:
        issues.append("清单的两套电荷态或编号有误")
    for v in links:
        if v["issue"] or not v["boxes"] or v.get("symbol", "→") != "→":
            issues.append(f"应单独检查第 {v['n']} 条连线")
    for term in sorted(REQUIRED):
        if labels[term] != 1:
            issues.append(f"{term} 应为一处可改的文字")
    if art["instances"] != {"Local_cell": 2, "Doubly_positive_site": 1, "Singly_positive_site": 1}:
        issues.append("局部投影的共用部分或前排结构数量有误")
    outside = sorted({color for color in paints(rows) if not muted(color)})
    if outside:
        issues.append(f"超出新绘色范围 {outside}")
    names = {o["groupPath"][0].replace("_", " ") for o in rows if o.get("groupPath")}
    if not {"Local projection", "Vacancy captures", "Amphoteric defect"} <= names:
        issues.append("局部、四条俘获路线和八个过程须独立分组")
    return {
        "objects": len(rows),
        "live_labels": labels.total(),
        "placed": art["instances"],
        "relationships": len(links),
        "to_read": drawstyle.feedback(rows) + svgdraw.findings(rows, PAGE),
        "errors": issues,
    }


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    result = report()
    print(json.dumps(result, indent=2, ensure_ascii=False))
    raise SystemExit(1 if result["errors"] else 0)
