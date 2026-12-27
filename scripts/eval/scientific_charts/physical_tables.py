"""Check the visible coordinate and uncertainty mappings on published CSVs, without editing them."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import shutil
import sys
import tempfile
import urllib.request
from collections import Counter
from pathlib import Path
from urllib.parse import quote

CASES = Path(__file__).with_suffix(".tsv")
SOURCES = {
    "HEP": "HEPData/hepdata-converter/dee4664bfda9b014eec57881e83529f79ad250fb/"
    "hepdata_converter/testsuite/testdata/csv/full",
    "XU": "ZhijieXu2022/Dark-matter-halo-mass-functions-and-density-profiles-from-mass-and-energy-cascade/"
    "356f28f92ab45cd929677df1aeac331ff0e50582/csv",
}


def sources(cache, fetch, only):
    with CASES.open(encoding="utf-8", newline="") as f:
        reader = csv.reader(f, delimiter="\t")
        next(reader)
        cases = {key: record for key, *record in reader}
    if only and not set(only) <= cases.keys():
        raise SystemExit("Unknown case ID")
    for key, (header, rows, panels, digest, filename) in cases.items():
        if only and key not in only:
            continue
        source = key.split("-")[0]
        path = cache / source / filename
        if not path.exists():
            if not fetch:
                raise SystemExit(f"Missing {path}. Supply the source file or use --fetch.")
            url = f"https://raw.githubusercontent.com/{SOURCES[source]}/{quote(filename)}"
            with urllib.request.urlopen(url, timeout=60) as response:
                data = response.read(8 * 1024 * 1024)
            if hashlib.sha256(data).hexdigest() != digest:
                raise SystemExit(f"Unexpected download for {key}")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise SystemExit(f"Wrong file for {key}")
        yield key, path, digest, int(header), int(rows), panels


def read_xy(path, header, n, layout):
    """An independent read of every complete pair. No Tavotto analysis or row filling."""
    panels = []
    for word in layout.split():
        name, count = word.split(":")
        panels.extend([name] * int(count))
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        for _ in range(header - 1):
            next(reader)
        cols = next(reader)
        pairs = list(zip(cols[::2], cols[1::2], strict=True))
        if len(panels) != len(pairs) or len(set(pairs)) != len(pairs):
            raise ValueError(f"Wrong panel count in {path.name}")
        counts = Counter()
        forbidden = {p: set() for p in pairs}
        length = 0
        for row in reader:
            if not row:
                continue
            length += 1
            for pair, x, y in zip(pairs, row[::2], row[1::2], strict=True):
                xy = float(x), float(y)
                if all(map(math.isfinite, xy)):
                    counts[pair] += 1
                    for axis, value in zip("xy", xy):
                        if value <= 0:
                            forbidden[pair].add(axis)
    if length != n or set(counts) != set(pairs):
        raise ValueError(f"Missing series in {path.name}")
    return dict(zip(pairs, panels, strict=True)), counts, forbidden


def assess_xy(source, charts):
    panels, counts, forbidden = source
    seen = []
    for chart in charts:
        v = chart["values"]
        pairs = [tuple(p) for p in v.get("pairs", [])]
        layers = v.get("layers", [])
        if any(layer["mark"] == "fit_line" for layer in layers):
            return "additional fit"
        if {x for x, _ in panels}.intersection(v.get("y", [])):
            return "coordinate used as response"
        if not pairs or any(p not in panels for p in pairs):
            return "wrong coordinates"
        if not layers or any(
            layer["mark"] not in ("line", "points") or layer["summary"] != "none"
            for layer in layers
        ):
            return "added fit or aggregation"
        if v.get("panels"):
            if len(set(v["panels"])) != len(pairs):
                return "merged panels"
        elif len({panels[p] for p in pairs}) != 1:
            return "mixed quantities"
        scales = v.get("panel_scales", [v.get("scale", "linear")] * len(pairs))
        for p, scale in zip(pairs, scales, strict=True):
            if any(scale in (f"log_{axis}", "log_xy") for axis in forbidden[p]):
                return "nonpositive value on logarithmic axis"
        if chart["drawn"] != sum(counts[p] for p in pairs):
            return "point count"
        seen.extend(pairs)
    return None if seen == list(panels) else "incomplete or duplicated series"


def raw_points(v):
    return [(m["mark"], m["summary"]) for m in v["layers"]] == [("points", "none")]


def assess_bins(cols, n, charts):
    expected = list(zip(cols[4::2], cols[5::2], strict=True))
    for chart in charts:
        v = chart["values"]
        if v.get("x") != cols[0] or v.get("y") != [cols[3]]:
            return "bin limits used as responses"
        if v.get("bin_bounds") != cols[1:3] or chart["drawn"] != n:
            return "bin bounds or count"
        if not raw_points(v):
            return "unexpected line or aggregation"
    if [(q["plus"], q["minus"]) for q in charts] != expected:
        return "missing or mismatched uncertainties"
    return None


def assess_qualified(path, header, n, charts):
    """Each block has one measured point. A constant energy is not a trend."""
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    cols = rows[header - 1]
    fixed = rows[header][0]
    names = [i for i, row in enumerate(rows) if row == cols]
    if len(names) != n or any(rows[i + 1][0] != fixed for i in names):
        raise ValueError(f"Inconsistent measurement levels in {path.name}")
    prefix = rows[header - 2][0]
    if (
        any(len(rows[j - 1]) != 2 or rows[j - 1][0] != prefix for j in names)
        or len({rows[j - 1][1] for j in names}) != n
    ):
        raise ValueError(f"Missing or duplicate qualifiers in {path.name}")
    key = prefix.removeprefix("#:").strip()
    expected = list(zip(cols[2::2], cols[3::2], strict=True))
    for chart in charts:
        v = chart["values"]
        if v.get("x") != f"{key} ({cols[0]} = {fixed})" or v.get("y") != [cols[1]]:
            return "wrong condition or response"
        if chart["drawn"] != n or v.get("orient") != "h" or not raw_points(v):
            return "qualified estimate count or aggregation"
    if [(q["plus"], q["minus"]) for q in charts] != expected:
        return "missing or mismatched uncertainties"
    return None


def propose_all(folder):
    from tavotto.engine import ai_data_propose as p

    project = str(folder)
    outcome = p.propose(folder, project=project, folder=None, render="lazy", understand=False)
    session = outcome.get("session")
    views = []
    try:
        for i, item in enumerate(outcome.get("items", []), 1):
            key = item["id"]
            png = p.ensure_thumbnail(project, session, key)
            target = folder / f"{i}.png"
            shutil.copyfile(png, target)
            views.append(
                {
                    "title": item["title_code"],
                    "recommended": item["recommended"],
                    "values": item["values"],
                    "drawn": (item.get("facts") or {}).get("drawn"),
                    "plus": item.get("error_column"),
                    "minus": item.get("error_lower_column"),
                    "image": target.name,
                    "missing_glyphs": p.thumbnail_facts(project, session, key)["glyphs_missing"],
                }
            )
    finally:
        if session:
            p.discard(project, session)
    return {"kind": outcome["kind"], "reasons": outcome.get("reasons"), "views": views}


def run(args):
    results = {}
    for key, path, digest, header, rows, layout in sources(args.cache, args.fetch, args.only):
        folder = args.out / key
        folder.mkdir()
        shutil.copyfile(path, folder / path.name)
        record = propose_all(folder)
        views = record["views"]
        if not views:
            # Declining to plot one point is recorded separately from successfully plotting a table.
            issue = (
                "awaiting confirmation" if record["reasons"] == ["too_few_points"] else "no chart"
            )
        elif any(q["missing_glyphs"] for q in views):
            issue = "missing glyph"
        elif layout == "single":
            issue = assess_qualified(path, header, rows, views)
        elif layout == "bin":
            with path.open(encoding="utf-8-sig", newline="") as f:
                cols = next(row for i, row in enumerate(csv.reader(f), 1) if i == header)
            issue = assess_bins(cols, rows, views)
        else:
            reference = read_xy(path, header, rows, layout)
            record["source_points"] = sum(reference[1].values())
            issue = assess_xy(reference, views)
        results[key] = {**record, "sha256": digest, "issue": issue}
        print(key, len(views), issue or "mapped", flush=True)
    return results


def differences(before, after):
    hashes = {k: v["sha256"] for k, v in after.items()}
    if {k: v["sha256"] for k, v in before.items()} != hashes:
        raise ValueError("Case sets differ")
    old = {k for k in before if before[k]["issue"] is None}
    new = {k for k in after if after[k]["issue"] is None}
    return sorted(new - old), sorted(old - new)


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument(
        "--fetch", action="store_true", help="Download missing CSVs at pinned commits"
    )
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--only", nargs="+", help="Run a subset of IDs in the manifest")
    args = parser.parse_args()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(TAVOTTO_DATA_DIR=tmp, TAVOTTO_CONFIG_DIR=tmp, TAVOTTO_NO_TELEMETRY="1")
        results = run(args)
    (args.out / "report.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("All views", Counter(v["issue"] or "mapped" for v in results.values()))
    if args.baseline:
        before = json.loads(args.baseline.read_text(encoding="utf-8"))
        improved, lost = differences(before, results)
        print("Improved", improved, "Regressed", lost)
        if lost:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
