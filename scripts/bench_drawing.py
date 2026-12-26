"""用固定的 SVG 和画布对象测绘图引擎。无模型、无网络、无写回，也不计样本准备时间。

从工作区根目录运行，或把本脚本的绝对路径交给另一版的 Python，设好对应的 PYTHONPATH。
结果包含输入与输出的摘要，用同一组样本比较两版时先核对它们。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import statistics
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from tavotto.engine import svgdraw, svgrevise

PAGE = {"w": 180, "h": 120}


class Sample(NamedTuple):
    inputs: object
    run: Callable[[], object]
    verify: Callable[[object], bool]


def _drawing(body: str) -> str:
    return f"<svg viewBox='0 0 180 120'>{body}</svg>"


def arrows(count: int, *, bent: bool = False, interleaved: bool = False) -> str:
    """同组同色、箭杆和三角先分开或交错写，互不遮挡。"""
    shafts, tips = [], []
    for i in range(count):
        x, y = 4 + 21 * (i % 8), 7 + 9 * (i // 8)
        segment = "c3 -2 8 0 12 0" if bent else "h12"
        shafts.append(
            f"<path d='M{x} {y}{segment}' stroke='#516375' fill='none' stroke-width='.5'/>"
        )
        tips.append(f"<path d='M{x + 12} {y - 0.85}v1.7l2 -.85Z' fill='#516375'/>")
    body = "".join(a + b for a, b in zip(shafts, tips)) if interleaved else "".join(shafts + tips)
    return _drawing(f"<g id='Transport'>{body}</g>")


def _connections(count: int, **kwargs) -> Sample:
    text = arrows(count, **kwargs)

    def verify(rows):
        return len(rows) == count and all(o.get("headEnd") == "triangle" for o in rows)

    return Sample(text, lambda: svgdraw.to_objects(text, PAGE), verify)


def layout(count: int = 480) -> list[dict]:
    """重复部件，分布在多层命名组中。首个圆片的颜色只出现一次。"""
    return [
        {
            "id": f"s_{i:08d}",
            "type": "shape",
            "shape": "ellipse",
            "x": 6 + i % 30 * 5.6,
            "y": 10 + i // 30 * 5.6,
            "w": 3.5,
            "h": 3.5,
            "color": "#244c5e",
            "strokePt": 0.5,
            "fill": "#1a536c" if not i else "#e5eded",
            "groupId": f"g_unit{i // 6}",
            "groupPath": ["g_layer", f"g_unit{i // 6}"],
            "groupNames": {"g_layer": "Film", f"g_unit{i // 6}": f"Unit {i // 6}"},
        }
        for i in range(count)
    ]


def _revision(*, hidden: bool = False) -> Sample:
    objects = layout()
    if hidden:
        for item in objects[1::2]:
            item["hidden"] = True
    old = svgrevise.write(objects, PAGE)
    assert old.count("#1a536c") == 1
    new = old.replace("#1a536c", "#b05644")

    def verify(result):
        rows = result["rows"]
        return (
            len(rows) == len(objects)
            and result["changed"] == [objects[0]["id"]]
            and rows[0]["fill"] == "#b05644"
            and all(a is b for a, b in zip(rows[1:], objects[1:]))
        )

    return Sample((old, new, objects), lambda: svgrevise.read(old, new, objects, PAGE), verify)


def _review() -> Sample:
    """只测关系核对。两端相同、编号不同，逐个检查高亮框。"""
    rows = "\n".join(f"{n} | A -> B | transport" for n in range(1, 41))
    edges = []
    for i in range(1, 41):
        y = 6 + i * 2.5
        edges.append(
            f"<g data-link='{i}'><path d='M24 {y}H152' fill='none' stroke='#37516b' stroke-width='.5'/>"
            f"<path d='M152 {y - 0.85}v1.7l2 -.85Z' fill='#37516b'/></g>"
        )
    source = _drawing(
        f"<desc>{rows}</desc>"
        "<g id='A'><rect x='12' y='4' width='11' height='106'/></g>"
        "<g id='B'><rect x='155' y='4' width='11' height='106'/></g>" + "".join(edges)
    )

    def verify(result):
        return len(result) == 40 and all(not row["issue"] and row["boxes"] for row in result)

    return Sample(source, lambda: svgdraw.shown_links(source, PAGE), verify)


def _compound() -> Sample:
    d = "".join(f"M{6 + 4 * (i % 40)} {20 + 5 * (i // 40)}h1.5" for i in range(240))
    source = _drawing(f"<path d='{d}' stroke='#516375' stroke-width='.3' fill='none'/>")
    return Sample(
        source,
        lambda: svgdraw.to_objects(source, PAGE),
        lambda rows: len(rows) == 1 and len(rows[0]["subpaths"]) == 240,
    )


CASES = {
    "simple": lambda: _connections(4, interleaved=True),
    "network": lambda: _connections(64),
    "curved": lambda: _connections(40, bent=True),
    "texture": _compound,
    "patch": _revision,
    "hidden": lambda: _revision(hidden=True),
    "review": _review,
}


def _fingerprint(data: object) -> str:
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _p95(values: list):
    return sorted(values)[math.ceil(0.95 * len(values)) - 1]


def _summary(ns: list[int]) -> dict:
    def ms(x):
        return round(x / 1_000_000, 4)

    return {
        "p50": ms(statistics.median(ns)),
        "p95": ms(_p95(ns)),
        "samples": [ms(x) for x in ns],
    }


def measure(name: str, sample: Sample, warmup: int, repeats: int) -> dict:
    cpu, wall = [], []
    before = _fingerprint(sample.inputs)
    expected = None
    for i in range(-warmup, repeats):
        start = time.perf_counter_ns()
        process = time.process_time_ns()
        result = sample.run()
        elapsed = time.process_time_ns() - process
        total = time.perf_counter_ns() - start
        if not sample.verify(result):
            raise ValueError(f"{name}: invalid result")
        digest = _fingerprint(result)
        if expected is not None and expected != digest:
            raise ValueError(f"{name}: non-deterministic output")
        expected = digest
        if i >= 0:
            cpu.append(elapsed)
            wall.append(total)
    if _fingerprint(sample.inputs) != before:
        raise ValueError(f"{name}: input changed")
    return {"input": before, "output": expected, "cpu_ms": _summary(cpu), "wall_ms": _summary(wall)}


def _pooled(runs: list[dict], name: str, clock: str) -> dict:
    samples = []
    for record in runs:
        timings = record["cases"][name][clock]["samples"]
        if not timings or len(timings) != record["repeats"]:
            raise ValueError(f"{name}: incomplete {clock}")
        if any(not math.isfinite(t) or t < 0 for t in timings):
            raise ValueError(f"{name}: invalid {clock}")
        samples.extend(timings)
    return {"p50": statistics.median(samples), "p95": _p95(samples), "n": len(samples)}


def compare(before: list[dict], after: list[dict]) -> dict:
    """汇总交替跑的多份原始结果。只比较输入、输出和环境匹配的两组，不丢弃慢样本。"""
    if not before or len(before) != len(after):
        raise ValueError("use the same non-zero number of runs on both sides")
    records = before + after
    first = before[0]
    for record in records:
        for key in ("python", "platform", "warmup", "repeats"):
            if record[key] != first[key]:
                raise ValueError(f"different {key}")
        if not first["cases"] or record["cases"].keys() != first["cases"].keys():
            raise ValueError("different cases")
    result = {}
    for name, case in first["cases"].items():
        for key in ("input", "output"):
            if any(r["cases"][name][key] != case[key] for r in records):
                raise ValueError(f"{name}: different {key}")
        result[name] = {
            "input": case["input"],
            "output": case["output"],
            **{
                version: {metric: _pooled(runs, name, metric) for metric in ("wall_ms", "cpu_ms")}
                for version, runs in (("before", before), ("after", after))
            },
        }
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES, action="append")
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--repeats", type=int, default=21)
    parser.add_argument("--before", type=Path, nargs="+", help="原版本的若干份 JSON")
    parser.add_argument("--after", type=Path, nargs="+", help="新版本的若干份 JSON")
    args = parser.parse_args()
    if args.before or args.after:
        if not (args.before and args.after) or args.case:
            parser.error("use --before and --after together without --case")

        def read(paths):
            return [json.loads(p.read_text(encoding="utf-8")) for p in paths]

        try:
            summary = compare(read(args.before), read(args.after))
        except (KeyError, TypeError, ValueError, OSError) as exc:
            parser.error(str(exc))
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0
    if args.warmup < 0 or args.repeats < 1:
        parser.error("warmup must be >= 0, repeats must be >= 1")
    result = {
        "python": platform.python_version(),
        "platform": sys.platform,
        "warmup": args.warmup,
        "repeats": args.repeats,
        "cases": {k: measure(k, CASES[k](), args.warmup, args.repeats) for k in args.case or CASES},
    }
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    # Windows 的管道与文件重定向可能使用本地代码页。测试导入时保留宿主的输出设置。
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
