"""离线复测「绘制机理图」的关系清单。见同目录 README。不调用模型，不写项目。"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from xml.sax.saxutils import escape

from tavotto.engine import svgdraw

CASES = Path(__file__).with_name("cases.json")
DEFAULT_PAGE = {"w": 180, "h": 120}


def names(value: str) -> str:
    return re.sub(r"[\s_]+", " ", value.strip()).casefold()


def expected(case: dict) -> dict[int, tuple[str, str, str]]:
    """题签用单空格分隔，独立于产品的宽松解析器。"""
    edges = {}
    for line in case["links"]:
        number, pair, _reason = line.split(" | ")
        left, symbol, right = pair.split(" ")
        if int(number) in edges or symbol not in {"->", "—", "⇌", "↔", "⊣"}:
            raise ValueError(line)
        if left not in case["groups"] or right not in case["groups"]:
            raise ValueError(line)
        edges[int(number)] = (names(left), "→" if symbol == "->" else symbol, names(right))
    return edges


def inspect(case: dict, svg: str, page: dict) -> dict:
    """逐号比较作者指定的实体、方向、关系种类，报告组与正文中仍要人看的部分。

    不把无法识别的图、不可定位的线或未核对的语义算作通过。
    """
    out = {"key": case["key"], "doi": case["doi"], "human_review": case["check"]}
    try:
        objects = svgdraw.to_objects(svg, page)
    except svgdraw.SvgDrawError as exc:
        return {**out, "status": "unreadable", "detail": str(exc)}
    got = svgdraw.shown_links(svg, page)
    listed = {k["n"]: k for k in got}
    required = expected(case)
    groups = {names(g) for o in objects for g in o.get("groupPath", ())}
    missing_groups = [g for g in case["groups"] if names(g) not in groups]
    gaps = []
    for n, endpoints in required.items():
        edge = listed.get(n)
        if not edge:
            gaps.append({"n": n, "code": "not_listed"})
            continue
        actual = (names(edge["from"]), edge.get("symbol", "→"), names(edge["to"]))
        if actual != endpoints:
            gaps.append({"n": n, "code": "other_relation", "expected": endpoints, "got": actual})
        if edge["issue"]:
            gaps.append({"n": n, "code": edge["issue"]})
        elif not edge.get("boxes"):
            gaps.append({"n": n, "code": "no_geometry"})
        if not edge["what"].strip():
            gaps.append({"n": n, "code": "no_explanation"})
    for n in sorted(listed.keys() - required.keys()):
        gaps.append({"n": n, "code": "unexpected"})
    return {
        **out,
        "status": "mismatch" if missing_groups or gaps else "review",
        "objects": len(objects),
        "expected": len(required),
        "listed": len(listed),
        "missing_groups": missing_groups,
        "gaps": gaps,
        "edges": got,
        "findings": svgdraw.findings(objects, page),
        "editing_review": case["review"],
    }


def _shaft(d: str) -> str:
    return f"<path d='{d}' stroke='#264764' stroke-width='0.5' fill='none'/>"


def _arrow(y: int, reverse: bool = False) -> str:
    a, b, end = (148, 34, 32) if reverse else (32, 146, 148)
    return _shaft(f"M{a} {y}H{b}") + (
        f"<path d='M{b} {y - 0.85}L{end} {y}L{b} {y + 0.85}Z' fill='#264764'/>"
    )


def _single_edge(line: str, mark: str) -> str:
    number, pair, _reason = line.split(" | ")
    left, _, right = pair.split(" ")
    return (
        "<svg viewBox='0 0 180 120'>"
        f"<desc>{escape(line)}</desc>"
        f"<g id='{left}'><circle cx='21' cy='60' r='9'/>"
        "<text x='21' y='61' text-anchor='middle' font-size='3' fill='white'>A</text></g>"
        f"<g id='{right}'><circle cx='159' cy='60' r='9'/>"
        "<text x='159' y='61' text-anchor='middle' font-size='3' fill='white'>B</text></g>"
        f"<g data-link='{number}'>{mark}</g></svg>"
    )


def controls(case: dict) -> list[dict]:
    """一条关系一次，两端几何相同，只改变标记。无清单的题不用不存在的箭头凑分母。"""
    line = _shaft("M32 60H148")
    pair = _arrow(58) + _arrow(62, reverse=True)
    stop = line + _shaft("M148 58V62")
    samples = {
        "->": (_arrow(60), _arrow(60, reverse=True), "reversed"),
        "⇌": (pair, _arrow(60), "terminal"),
        "↔": (pair, _arrow(60), "terminal"),
        "⊣": (stop, _arrow(60), "terminal"),
        "—": (line, _arrow(60), "terminal"),
    }
    results = []
    for spec in case["links"]:
        number, relation, _what = spec.split(" | ")
        _left, symbol, _right = relation.split()
        correct, altered, issue = samples[symbol]
        for body, want in ((correct, None), (altered, issue)):
            actual = svgdraw.shown_links(_single_edge(spec, body), DEFAULT_PAGE)
            observed = actual[0] if len(actual) == 1 else {}
            valid = (
                observed.get("n") == int(number)
                and observed.get("symbol", "→") == ("→" if symbol == "->" else symbol)
                and observed.get("issue") == want
                and bool(observed.get("boxes"))
            )
            results.append(
                {
                    "key": case["key"],
                    "line": spec,
                    "expect": want,
                    "observed": observed.get("issue") if observed else "not_listed",
                    "status": "matched" if valid else "mismatch",
                }
            )
    return results


def run(cases: list[dict], folder: Path | None, page: dict) -> list[dict]:
    if folder is None:
        return [item for case in cases for item in controls(case)]
    results = []
    for case in cases:
        path = folder / (case["key"] + ".svg")
        if path.is_file():
            results.append(inspect(case, path.read_text(encoding="utf-8"), page))
        else:
            results.append({"key": case["key"], "status": "missing_file"})
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input", type=Path, help="模型给的完整 SVG 所在目录，省略时只跑端点正反例"
    )
    parser.add_argument("--mm", type=float, nargs=2, default=(180, 120), metavar=("W", "H"))
    parser.add_argument("--case", action="append", dest="keys", help="只查指定的题，可重复")
    args = parser.parse_args()
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    if args.keys:
        unknown = sorted(set(args.keys) - {c["key"] for c in cases})
        if unknown:
            parser.error(f"题号不存在 {unknown}")
        cases = [case for case in cases if case["key"] in args.keys]
    w, h = args.mm
    if not (0 < w < float("inf") and 0 < h < float("inf")):
        parser.error("页面宽高须为正的有限数")
    rows = run(cases, args.input, {"w": w, "h": h})
    counts = Counter(k["status"] for k in rows)
    print(json.dumps({"counts": counts, "results": rows}, indent=2, ensure_ascii=False))
    return int(any(k not in {"matched", "review"} for k in counts))


if __name__ == "__main__":
    # Windows 的管道与文件重定向可能使用本地代码页。测试导入时保留宿主的输出设置。
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
