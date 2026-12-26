"""Audit the recommended chart for each fixed projection of a public R table."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path

SOURCE = "https://raw.githubusercontent.com/vincentarelbundock/Rdatasets/1dcc2bf5f955cc1224a3e1307256e1fe86b68dae/csv/datasets"
CASES = Path(__file__).with_name("cases.txt")
# Study, estimate and bounds. False means that inventing an interval is forbidden.
INTERVALS = [
    ("Cohen’s d", "95% CI lower", "95% CI upper", True),
    ("Hedges' g", "CI low", "CI high", True),
    ("Glass’s delta", "CI low", "CI high", True),
    ("OR", "90% CI lower", "95% CI upper", False),
    ("HR", "lower confidence limit", "upper credible limit", False),
    ("Odds ratio", "95% CI lower", "95% CI upper", True),
    ("Effect", "Lower", "Upper", False),
    ("Cohen's d", "CI lo", "CI hi", True),
]


def cases(cache):
    for line in CASES.read_text(encoding="utf-8").splitlines():
        family, name, *cols = line.split()
        path = cache / f"{name}.csv"
        if not path.exists():
            with urllib.request.urlopen(f"{SOURCE}/{name}.csv", timeout=30) as response:
                path.write_bytes(response.read())
        with path.open(encoding="utf-8", newline="") as f:
            rows = [[r[c] for c in cols] for r in csv.DictReader(f)]
        yield name, family, cols, rows
    for est, lo, hi, valid in INTERVALS:
        yield (
            "interval",
            "interval" if valid else "no_interval",
            ["Study", est, lo, hi],
            [
                ["A", "0.6", "0.4", "0.8"],
                ["B", "1.2", "1", "1.5"],
                ["C", "0.9", "0.5", "1.3"],
                ["D", "0.8", "0.6", "1.1"],
            ],
        )


def assess(family, cols, rows, item):
    """Use the rendered recipe's fields, not the proposed roles."""
    v = item["values"]
    if family == "no_interval":
        return [] if v["family"] != "interval" else ["incompatible bounds"]
    misses = []
    if v["family"] != family:
        misses.append("family")
    x, y, group = cols[0], cols[1:2], cols[2] if len(cols) > 2 else None
    if family == "distribution":
        x, y = None, cols
    if family == "interval":
        y, group = cols[1:], None
    if (v["x"], v["y"], v["group"]) != (x, y, group):
        misses.append("columns")
    if item.get("facts", {}).get("drawn") != sum(all(row) for row in rows):
        misses.append("complete rows")
    if not item["coverage"]["any_checked"]:
        misses.append("no fingerprint")
    if family in ("relationship", "comparison") and not item["coverage"]["raw_checked"]:
        misses.append("raw points")
    return misses


def run(out, cache):
    from tavotto.engine import ai_data_propose as propose

    results = {}
    for n, (name, family, cols, rows) in enumerate(cases(cache), 1):
        key = f"{n:02}-{name}"
        folder = out / key
        folder.mkdir()
        buf = io.StringIO()
        csv.writer(buf).writerows([cols, *rows])
        data = buf.getvalue().encode()
        (folder / "input.csv").write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        result = propose.propose(
            folder, project=str(folder), folder=None, render="lazy", understand=False
        )
        top = next((i for i in result.get("items", []) if i["recommended"]), None)
        if top is None:
            results[key] = {
                "sha256": digest,
                "misses": ["no recommendation"],
                "kind": result["kind"],
            }
            continue
        png = propose.ensure_thumbnail(str(folder), result["session"], top["id"])
        shutil.copyfile(png, folder / "top.png")
        results[key] = {
            "sha256": digest,
            "misses": assess(family, cols, rows, top),
            "method": top["title_code"],
            "values": top["values"],
        }
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    args.out.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(TAVOTTO_DATA_DIR=tmp, TAVOTTO_CONFIG_DIR=tmp, TAVOTTO_NO_TELEMETRY="1")
        results = run(args.out.resolve(), args.cache)
    (args.out / "report.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    passed = {k for k, v in results.items() if not v["misses"]}
    print(len(passed), "/", len(results))
    if args.baseline:
        old = json.loads(args.baseline.read_text(encoding="utf-8"))
        if old.keys() != results.keys() or any(
            old[k]["sha256"] != v["sha256"] for k, v in results.items()
        ):
            raise SystemExit("Case sets differ")
        before = {k for k, v in old.items() if not v["misses"]}
        print("Improved", sorted(passed - before), "Regressed", sorted(before - passed))
        if before - passed:
            raise SystemExit(1)


if __name__ == "__main__":
    # Windows pipes use the system encoding unless both streams opt into UTF-8.
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    main()
