"""Check worksheet choices, confirmations, quantities and display labels on 23 fixed requests."""

from __future__ import annotations

import sys
import argparse
import ast
import hashlib
import json
import os
import shutil
import tempfile
from collections import Counter
from pathlib import Path

CASES = Path(__file__).with_suffix(".json")
DATA = CASES.resolve().parents[3] / "tests" / "fixtures" / "data_figure_cases" / "public"
PROJECT = "panel-check"
POINTS = [{"mark": "points", "summary": "none", "role": "main"}]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cases(only=()):
    data = json.loads(CASES.read_text(encoding="utf-8"))
    ids = [q["id"] for q in data["requests"]]
    if len(set(ids)) != len(ids) or set(only or ()) - set(ids):
        raise ValueError("Unknown or repeated case ID in panel audit")
    return data["books"], [q for q in data["requests"] if not only or q["id"] in only]


def script_labels(script):
    """Read constants, not Python expressions supplied by a worksheet."""
    labels = {}
    for node in ast.parse(script).body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        name = node.targets[0]
        if isinstance(name, ast.Name) and name.id in {"XLABEL", "YLABEL", "YLABELS"}:
            labels[name.id] = ast.literal_eval(node.value)
    return labels


def matches(case, answer):
    action = case["action"]
    items = answer.get("items") or []
    if action == "abstain":
        return (
            answer["kind"] == "nothing"
            and not items
            and not answer.get("listed")
            and not answer.get("menu")
            and answer.get("reasons") == ["too_few_points"]
        )
    if not items or answer["kind"] != "candidates" or (action == "confirm") != answer["confirmed"]:
        return False
    if case.get("menu") and case["menu"] not in (answer.get("menu") or ""):
        return False
    top = items[0]
    values = top["values"]
    counts = answer.get("numeric", {})
    if case["check"] == "samples":
        groups = case["stack"]
        return (
            top["title_code"] == "points_mean"
            and values.get("stack") == values.get("y") == groups
            and values["layers"][0]["mark"] == "jitter"
            and values["layers"][0]["summary"] == "none"
            and top["labels"].get("YLABEL") == case["quantity"]
            and [counts.get(c) for c in groups] == case["n"]
        )
    if case["check"] == "sites":
        return (
            top["title_code"] == "scatter"
            and values.get("x") == case["x"]
            and values.get("y") == case["y"]
            and values.get("group") == "Source"
            and values["layers"] == POINTS
            and top.get("facts", {}).get("drawn") == case["count"]
            and [top["labels"].get(k) for k in ("XLABEL", "YLABEL")] == case["labels"]
            and answer.get("sources") == case["sources"]
            and answer.get("skipped") == case["omitted"]
        )
    if case["check"] == "clocks":
        if len(items) != len(case["series"]):
            return False
        for item, series in zip(items, case["series"]):
            ys = [series["name"] + " · " + c for c in series["columns"]]
            if not (
                item["title_code"] == "scatter"
                and item["values"].get("x") == case["x"]
                and item["values"].get("y") == ys
                and item["values"]["layers"] == POINTS
                and item.get("quantity") == series["name"] == item["labels"].get("YLABEL")
                and item["labels"].get("XLABEL") == case["xlabel"]
                and item["labels"].get("YLABELS") == series["columns"]
                and all(counts.get(name) == series["count"] for name in ys)
            ):
                return False
        return True
    if case["check"] not in ("format", "control"):
        raise ValueError(case["check"])
    pos = case.get("index", 0)
    if pos >= len(items):
        return False
    item = items[pos]
    labels = item["labels"]
    if case.get("alternative"):
        if not (
            len(items) == 2
            and items[1]["title_code"] == case["alternative"]
            and items[1]["values"].get("x") == case["x"]
            and items[1]["values"].get("y") == case["y"]
            and all(counts.get(c) == case["rows"] for c in [case["x"], *case["y"]])
            and labels.get("YLABELS") == case["labels"][2:]
        ):
            return False
    if case.get("error") and (item.get("error_source"), item.get("error_column")) != (
        "column",
        case["error"],
    ):
        return False
    return (
        item["title_code"] == case["plot"]
        and item["values"].get("x") == case["x"]
        and item["values"].get("y") == case["y"]
        and [labels.get("XLABEL"), labels.get("YLABEL")] == case["labels"][:2]
    )


def inspect(case, root, menu, render_to):
    from tavotto.engine import ai_data_figure as reader, ai_data_propose as proposal

    source = dict(table=case["file"], sheet=case["sheet"], region=case["region"])
    path = root / case["file"]

    def request(**extra):
        return proposal.propose(
            root,
            project=PROJECT,
            folder=None,
            render="lazy",
            understand=False,
            hint=case.get("hint"),
            **source,
            **extra,
        )

    reply = request()
    confirm = (
        case["action"] == "confirm"
        and reply["kind"] == "nothing"
        and reply.get("reasons") == ["too_few_points"]
        and reply.get("params", {}).get("n") == 2
    )
    if confirm:
        reply = request(answers={"few_points": "draw"})
    try:
        report = dict(
            menu=menu, kind=reply["kind"], confirmed=confirm, reasons=reply.get("reasons"), items=[]
        )
        entries = reply.get("items") or []
        if not entries:
            return report
        summary = None
        if case["check"] in ("samples", "sites", "clocks") or case.get("rows"):
            summary = reader.inspect_data_source(
                path, sheet=case["sheet"], region=case["region"], v2=True
            )
            report["numeric"] = {
                col: sum(reader.parse_cell(row[i])[0] == "numeric" for row in summary.rows)
                for i, col in enumerate(summary.columns)
            }
        for i, raw in enumerate(entries, 1):
            session, item = proposal.get_item(PROJECT, reply["session"], raw["id"])
            script = session.dir / "tavotto_figures" / (item.stem + ".py")
            view = {
                k: raw[k]
                for k in (
                    "title_code",
                    "values",
                    "facts",
                    "quantity",
                    "error_source",
                    "error_column",
                )
                if k in raw
            }
            view["labels"] = script_labels(script.read_text(encoding="utf-8"))
            if i == 1 and case["check"] == "sites" and "Source" in summary.columns:
                index = summary.columns.index("Source")
                report["sources"] = list(dict.fromkeys(row[index] for row in summary.rows))
                report["skipped"] = proposal.unplotted_rows(summary, item.recipe)
            if render_to:
                png = proposal.ensure_thumbnail(PROJECT, reply["session"], raw["id"])
                filename = f"{case['id']}-{i}.png"
                shutil.copyfile(png, render_to / filename)
                view["image"] = filename
                view["sha256"] = digest(render_to / filename)
            report["items"].append(view)
        return report
    finally:
        if session_id := reply.get("session"):
            proposal.discard(PROJECT, session_id)


def run(books, rows, tmp, render_to=None):
    os.environ.update(
        TAVOTTO_NO_TELEMETRY="1",
        TAVOTTO_DATA_DIR=str(tmp / "data"),
        TAVOTTO_CONFIG_DIR=str(tmp / "config"),
    )
    from tavotto.engine import (
        ai_data_figure as reader,
        ai_data_layout as layout,
        ai_data_propose as proposal,
    )

    results = {}
    for index, name in enumerate(dict.fromkeys(q["file"] for q in rows)):
        root = tmp / str(index)
        root.mkdir()
        path = root / name
        shutil.copyfile(DATA / name, path)
        if digest(path) != books[name]:
            raise ValueError(f"Workbook differs: {name}")
        choices = {}
        for q in rows:
            if q["file"] != name:
                continue
            sheet = q["sheet"]
            try:
                if q["region"] and sheet not in choices:
                    choices[sheet] = {
                        v["region"]: v["title"] for v in layout.data_blocks(path, sheet)
                    }
                menu = choices.get(sheet, {}).get(q["region"], "")
                result = inspect(q, root, menu, render_to)
                result["listed"] = q["region"] in choices.get(sheet, {})
                result["matched"] = matches(q, result)
            except (reader.DataSourceError, proposal.ProposeError) as exc:
                result = {"kind": exc.code, "matched": False}
            results[q["id"]] = result
            print(
                q["id"],
                q["check"],
                result["kind"],
                "ok" if result["matched"] else "miss",
                flush=True,
            )
        if digest(path) != books[name]:
            raise ValueError(f"Input changed: {name}")
    return results


def compare(now, base):
    if now["manifest"] != base["manifest"] or now["results"].keys() != base["results"].keys():
        raise ValueError("Use the same panel_context.json and case IDs for both runs")
    old, new = ({k for k, v in item["results"].items() if v["matched"]} for item in (base, now))
    return {"gained": sorted(new - old), "lost": sorted(old - new)}


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--only", nargs="+", metavar="C01")
    parser.add_argument("--render", action="store_true")
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    books, rows = cases(args.only)
    args.out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="panel-check-") as td:
        results = run(books, rows, Path(td), args.out if args.render else None)
    matched = [q for q in rows if results[q["id"]]["matched"]]
    report = dict(
        manifest=digest(CASES),
        results=results,
        total=len(rows),
        matched=len(matched),
        by_check=Counter(q["check"] for q in matched),
    )
    if args.baseline:
        report["comparison"] = compare(
            report, json.loads(args.baseline.read_text(encoding="utf-8"))
        )
    (args.out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1, allow_nan=False) + "\n", encoding="utf-8"
    )
    print(f"{len(matched)}/{len(rows)} matched", report.get("comparison", ""))
    if report.get("comparison", {}).get("lost"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
