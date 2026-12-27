"""Offline checks for explicitly selected ranges on ungraded sheets in the public workbook set."""

from __future__ import annotations

import sys
import argparse
import csv
import hashlib
import json
import os
import shutil
import tempfile
from collections import Counter
from pathlib import Path

CASES = Path(__file__).with_suffix(".tsv")
DATA = CASES.resolve().parents[3] / "tests" / "fixtures" / "data_figure_cases" / "public"
BOOKS = {
    "47323": (
        "41467_2024_47323_MOESM3_ESM.xlsx",
        "0666b50f82e13b529d73157ed49070bdbf5e03c0cb23c9cf8009739df78d1997",
    ),
    "36305": (
        "41467_2023_36305_MOESM10_ESM.xlsx",
        "2ea9fa0822a8d0d9a4e5ccdbac1676e938c3d434b4f48902536a122b7224bd3e",
    ),
    "62284": (
        "41467_2025_62284_MOESM3_ESM.xlsx",
        "683c1b2b619ee75b8f55726bb5737c2d19fef9484b3369d40394bfcbcc0fa025",
    ),
    "76409": (
        "elife-76409-fig2-data1-v2.xlsx",
        "a1cf0bee8c05d90eabab2e4c8aefa3fefe4db6957b918d9c2f04d0bd79f1d05b",
    ),
    "47405": (
        "41467_2024_47405_MOESM11_ESM.xlsx",
        "af4ec0f3e13d0e985c031d57b149d61db5dee621fc30d494e6fe2962002684d8",
    ),
    "62446": (
        "41467_2025_62446_MOESM3_ESM.xlsx",
        "7d7029024feaa09396b2c8bf49e02625afe291f4d9a344b96128efed9a626add",
    ),
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cases(only=()):
    with CASES.open(encoding="utf-8", newline="") as fp:
        rows = list(csv.DictReader(fp, delimiter="\t"))
    ids = {r["id"] for r in rows}
    if len(ids) != len(rows) or not set(only or ()) <= ids:
        raise ValueError("Duplicate or unknown case ID")
    return [r for r in rows if not only or r["id"] in only]


def role(item, code, x, ys):
    v = item["values"]
    return (
        item["title_code"] == code
        and v["x"] == x
        and v["y"] == ys
        and not any(v.get(k) for k in ("group", "facet", "unit"))
    )


def counts(item):
    series = item.get("series_facts", {}).get("series", [])
    return {s["y"]: s["n"] for s in series}


def plain(item):
    return all(layer["summary"] == "none" for layer in item["values"]["layers"])


def individuals(items, code, x, names, ns):
    """Input order is subject-major. Zero means that the entire column was blank."""
    if len(items) != len(names) or len(ns) % len(names):
        return False
    for i, (item, name) in enumerate(zip(items, names)):
        expected = {f"Animal{j} · {name}": n for j, n in enumerate(ns[i :: len(names)], 1) if n}
        ys = item["values"]["y"]
        if not (
            sorted(ys) == sorted(expected)
            and role(item, code, x, ys)
            and item.get("quantity") == name
            and counts(item) == expected
            and plain(item)
            and [z["mark"] for z in item["values"]["layers"]]
            == (["points"] if code == "scatter" else ["line", "points"])
        ):
            return False
    return True


def reported(items, code, x, names, ns, titles):
    """Each block owns its time axis, measurements and author-supplied SEM."""
    if not len(items) == len(ns) == len(titles):
        return False
    y, err = names
    for item, n, title in zip(items, ns, titles):
        head = title + " · " if title else ""
        if not (
            role(item, code, head + x, [head + y])
            and item.get("error_source") == "column"
            and item.get("error_column") == head + err
            and item.get("error") == "sem"
            and item.get("error_stated")
            and item.get("quantity") == (title or None)
            and item.get("facts", {}).get("drawn") == n
            and plain(item)
        ):
            return False
    return True


def matches(case, items):
    if not items:
        return False
    kind, code = case["check"], case["plot"]
    x = case["x"] or None
    ys = case["y"].split("|")
    ns = [int(n) for n in case["counts"].split(",")]
    top = items[0]
    facts = top.get("facts") or {}
    skipped = top["unplotted"]["count"]
    if kind == "subjects":
        return individuals(items, code, x, ys, ns)
    if kind == "reports":
        titles = case["panels"].split("|") if case["panels"] != "-" else [""]
        return reported(items, code, x, ys, ns, titles)
    if kind == "cores":
        y, depth = ys
        return (
            len(items) == 2
            and role(top, code, x, [y])
            and role(items[1], "field_map", x, [depth])
            and items[1]["values"].get("color") == y
            and all(
                (it.get("facts") or {}).get("drawn") == ns[0] and it["unplotted"]["count"] == ns[1]
                for it in items
            )
        )
    if not role(top, code, x, ys):
        return False
    if kind == "reference":
        return facts.get("drawn") == ns[0] and skipped == ns[1] and plain(top)
    if kind in ("profile", "time"):
        return counts(top) == dict(zip(ys, ns, strict=True)) and plain(top)
    if kind == "measured_groups":
        if facts.get("drawn") != sum(ns) or skipped:
            return False
        return len(ns) == 1 or (
            top.get("error") == "sd"
            and facts.get("groups") == len(ns)
            and (facts.get("n_min"), facts.get("n_max")) == (min(ns), max(ns))
        )
    if kind == "conditions":
        return top["values"].get("stack") == ys and not skipped
    if kind not in ("test", "model", "labels"):
        raise ValueError(kind)
    return (
        facts.get("drawn") == ns[0]
        and not skipped
        and not top.get("error")
        and top["values"]["layers"] == [{"mark": "points", "summary": "none", "role": "main"}]
    )


def inspect(proposal, project, case, table, output):
    try:
        resp = proposal.propose(
            project,
            project="ranges",
            folder=None,
            table=table,
            sheet=case["sheet"],
            region=case["region"],
            render="lazy",
            understand=False,
        )
    except proposal.ProposeError as exc:
        return {"kind": exc.code, "matched": False}
    try:
        items = resp.get("items") or []
        images = []
        if output is not None:
            for index, item in enumerate(items, 1):
                png = proposal.ensure_thumbnail("ranges", resp["session"], item["id"])
                name = f"{case['id']}-{index}.png"
                shutil.copyfile(png, output / name)
                images.append(name)
        return {
            "kind": resp["kind"],
            "matched": matches(case, items),
            "images": images,
            "candidates": [
                {
                    k: item[k]
                    for k in (
                        "title_code",
                        "values",
                        "quantity",
                        "facts",
                        "series_facts",
                        "unplotted",
                        "error_source",
                        "error_stated",
                        "error",
                        "error_column",
                    )
                    if k in item
                }
                for item in items
            ],
        }
    finally:
        if session := resp.get("session"):
            proposal.discard("ranges", session)


def run(rows, output, tmp):
    os.environ.update(
        TAVOTTO_NO_TELEMETRY="1",
        TAVOTTO_DATA_DIR=str(tmp / "data"),
        TAVOTTO_CONFIG_DIR=str(tmp / "config"),
    )
    from tavotto.engine import ai_data_figure as reader, ai_data_propose as proposal

    results = {}
    for source, (filename, expected) in BOOKS.items():
        selected = [c for c in rows if c["source"] == source]
        if not selected:
            continue
        root = tmp / source
        root.mkdir()
        copy = root / filename
        shutil.copyfile(DATA / filename, copy)
        if digest(copy) != expected:
            raise ValueError(f"Unexpected workbook version for {filename}")
        for c in selected:
            try:
                answer = inspect(proposal, root, c, filename, output)
            except reader.DataSourceError as exc:
                answer = {"kind": exc.code, "matched": False}
            results[c["id"]] = answer
            print(
                c["id"],
                c["check"],
                answer["kind"],
                "ok" if answer["matched"] else "miss",
                flush=True,
            )
        if digest(copy) != expected:
            raise ValueError(f"Input changed for {filename}")
    if len(results) != len(rows):
        raise ValueError("Unknown source")
    return results


def compare(now, base):
    if now["manifest"] != base["manifest"] or now["results"].keys() != base["results"].keys():
        raise ValueError("Use the same selected_ranges.tsv and case IDs for both runs")
    before, after = ({k for k, v in d["results"].items() if v["matched"]} for d in (base, now))
    return {"gained": sorted(after - before), "lost": sorted(before - after)}


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--only", nargs="+", metavar="R001")
    parser.add_argument("--baseline", type=Path)
    parser.add_argument(
        "--render", action="store_true", help="Also render every candidate PNG via the worker."
    )
    args = parser.parse_args()
    rows = cases(args.only)
    args.out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="range-check-") as td:
        results = run(rows, args.out if args.render else None, Path(td))
    matched = [r for r in rows if results[r["id"]]["matched"]]
    report = {
        "manifest": digest(CASES),
        "total": len(rows),
        "matched": len(matched),
        "by_check": Counter(r["check"] for r in matched),
        "results": results,
    }
    if args.baseline:
        report["comparison"] = compare(
            report, json.loads(args.baseline.read_text(encoding="utf-8"))
        )
    (args.out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1, allow_nan=False) + "\n", encoding="utf-8"
    )
    print(f"{len(matched)}/{len(rows)} mappings match", report.get("comparison", ""))
    if report.get("comparison", {}).get("lost"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
