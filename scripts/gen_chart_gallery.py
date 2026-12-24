"""图库（数据抽屉「浏览图库」）的示例数据与样张：`python scripts/gen_chart_gallery.py [--check]`。

每条 = 一份自己写的确定性合成数据 + 用产品自己的出图链路渲染的一张图，写进 `web/src/components/datastudio/chartGallery/`
（`gallery.json` 与 `<id>.webp`）。用户在图库里看到的就是拿自己的数据会得到的样子；示例数据画不出那种画法时脚本报错退出。
`--check` 只核 `gallery.json` 与各条能否画出，不重写图片（位图随字体与 matplotlib 版本变，不比字节）。
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import random
import sys
import tempfile
from pathlib import Path

# 两条流都钉成 UTF-8：Windows 上被捕获/重定向时中文输出否则会丢（同 scripts/build_frontend.py）
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "web/src/components/datastudio/chartGallery"
WIDTH_PX = 720
#: 示例表在界面上露出的行数
HEAD_ROWS = 4
#: 从第几行起露出（谱的开头几行各个峰都是 0，看不出列里是什么）
FIRST_ROW = {"peak_fit": 60}


def _groups(names, means, sd, n, seed):
    rnd = random.Random(seed)
    return [(g, round(rnd.gauss(m, sd), 2)) for g, m in zip(names, means) for _ in range(n)]


def _time_course():
    rnd = random.Random(5)
    rows = []
    for group, top in (("Control", 1.4), ("Treated", 2.6)):
        for t in range(0, 25, 3):
            for rep in (1, 2, 3, 4):
                y = 0.3 + top * (1 - math.exp(-t / 8)) + rnd.gauss(0, 0.11)
                rows.append((t, group, rep, round(y, 3)))
    return rows


def _peaks():
    rnd = random.Random(8)
    rows = []
    for i in range(121):
        x = 292 - i / 12
        bg = 900 + 2.2 * i
        parts = [
            h * math.exp(-(((x - c) / w) ** 2))
            for h, c, w in ((4200, 284.8, 0.75), (1700, 286.3, 0.8), (900, 288.7, 0.8))
        ]
        fit = bg + sum(parts)
        rows.append(tuple(round(v, 1) for v in (fit + rnd.gauss(0, 45), bg, fit, *parts)))
        rows[-1] = (round(x, 3), *rows[-1])
    return rows


def _volcano():
    rnd = random.Random(12)
    rows = []
    for i in range(420):
        fc = rnd.gauss(0, 1.1)
        p = min(12, abs(fc) ** 1.7 * rnd.uniform(0.2, 1.9) + rnd.uniform(0, 0.5))
        kind = "n.s." if p < 1.301 or abs(fc) < 1 else ("Up" if fc > 0 else "Down")
        rows.append((f"G{i + 1}", round(fc, 3), round(p, 3), kind))
    return rows


def _agreement():
    rnd = random.Random(3)
    pairs = [(rnd.uniform(60, 140), rnd.gauss(1.2, 4)) for _ in range(48)]
    diff = [round(d, 2) for _, d in pairs]
    bias = sum(diff) / len(diff)
    sd = math.sqrt(sum((d - bias) ** 2 for d in diff) / (len(diff) - 1))
    fixed = tuple(round(v, 2) for v in (bias, bias + 1.96 * sd, bias - 1.96 * sd))
    return [(round(m, 1), d, *fixed) for (m, _), d in zip(pairs, diff)]


def _patterns():
    peaks = ((28.4, 1.0), (33.1, 0.45), (47.3, 0.7), (56.2, 0.5), (69.4, 0.2))
    rows = []
    for i in range(401):
        x = 20 + 0.15 * i
        row = []
        for k, share in enumerate((1.0, 0.8, 0.55)):
            y = 40 + 6 * math.sin(i * 1.7 + k)
            y += sum(
                900 * share * h * math.exp(-(((x - c - 0.25 * k) / 0.35) ** 2)) for c, h in peaks
            )
            row.append(round(y, 1))
        rows.append((round(x, 2), *row))
    return rows


def _matrix():
    rows = []
    for i in range(8):
        row = [round(2.2 * math.sin((i - 1.2 * j) / 2.1), 2) for j in range(6)]
        rows.append((f"Gene {i + 1}", *row))
    return rows


def _scatter():
    rnd = random.Random(12)
    xs = [round(rnd.uniform(2, 40), 1) for _ in range(46)]
    return [(x, round(8 + 0.9 * x + rnd.gauss(0, 4.2), 1)) for x in xs]


def _sizes(seed=4, n=180):
    rnd = random.Random(seed)
    return [(round(rnd.lognormvariate(3.0, 0.32), 1),) for _ in range(n)]


def _raster(seed=5):
    rnd = random.Random(seed)
    rows = []
    for g, at in (("Control", 0.12), ("Stimulus", 0.28)):
        for t in range(12):
            times = [rnd.uniform(-0.2, 0.8) for _ in range(4)] + [
                rnd.gauss(at, 0.05) for _ in range(6)
            ]
            rows += [(round(v, 3), f"{g[0]}{t + 1}", g) for v in sorted(times)]
    return rows


def _swarm(seed=6):
    rnd = random.Random(seed)
    rows = []
    for name, w in (
        ("Age", 0.9),
        ("Dose", -0.6),
        ("BMI", 0.35),
        ("Smoking", 0.2),
        ("Height", 0.08),
    ):
        for _ in range(60):
            v = rnd.gauss(0, 1)
            rows.append((name, round(w * v + rnd.gauss(0, 0.08), 3), round(50 + 10 * v, 1)))
    return rows


def _channels(seed=7):
    rnd = random.Random(seed)
    return [
        (
            round(0.02 * i, 2),
            f"Ch {k + 1}",
            round(12 * math.exp(-((0.02 * i - 1.0 - 0.08 * k) ** 2) / 0.01) + rnd.gauss(0, 1.2), 2),
        )
        for k in range(5)
        for i in range(150)
    ]


def _ridges():
    return [
        (round(0.1 * i, 1), day, round(math.exp(-((0.1 * i - at) ** 2) / (2 * w * w)) / w, 4))
        for day, at, w in (
            ("Day 0", 3.0, 0.7),
            ("Day 7", 4.2, 0.9),
            ("Day 14", 5.6, 1.0),
            ("Day 21", 6.6, 0.8),
        )
        for i in range(101)
    ]


def _arcs():
    return [
        (
            round(1 + r * (1 - math.cos(math.pi * i / 30)), 3),
            at,
            round(r * math.sin(math.pi * i / 30), 3),
            f"{at} mm",
        )
        for at, r in ((20, 1.0), (50, 1.6), (80, 2.3))
        for i in range(31)
    ]


def _tauc():
    rows = []
    for i in range(20):
        e = round(2.4 + 0.08 * i, 2)
        rows.append((300 + 20 * i, round(0.06 + 0.92 / (1 + math.exp((i - 5) / 0.9)), 3), e,
                     round(0.02 + 5.2 * max(0.0, e - 3.0) ** 1.6, 3),
                     round(5.5 * (e - 3.19), 3) if 9 <= i <= 17 else "", 3.19 if i == 0 else ""))  # fmt: skip
    return rows


def _swarm_groups():
    group = {
        "Age": "Patient",
        "BMI": "Patient",
        "Height": "Patient",
        "Dose": "Treatment",
        "Smoking": "Lifestyle",
    }
    return [(*r, group[r[0]]) for r in _swarm()]


def _ridges_at():
    return [(x, day, int(day.split()[1]), y) for x, day, y in _ridges()]


#: (id, 目的, 画法码, 表头, 行)
ITEMS = [
    ("points_mean", "compare_groups", "points_mean", ["Group", "Expression (a.u.)"],
     _groups(["Control", "Low", "High"], [2.1, 3.0, 4.4], 0.45, 8, 1)),
    ("box_points", "compare_groups", "box_points", ["Diet", "Body weight (g)"],
     _groups(["Standard", "High fat", "Low carb"], [24, 31, 26], 2.4, 24, 2)),
    ("points_err", "compare_groups", "points_err",
     ["Dose", "Wild type", "Wild type SD", "Mutant", "Mutant SD"],
     [("0 nM", 12.1, 1.1, 11.8, 1.3), ("10 nM", 18.4, 1.6, 13.0, 1.2),
      ("50 nM", 27.9, 2.1, 15.7, 1.5), ("100 nM", 33.2, 2.4, 17.1, 1.6)]),
    ("forest", "compare_groups", "forest", ["Subgroup", "Hazard ratio", "95% CI lower", "95% CI upper"],
     [("Overall", 0.78, 0.67, 0.91), ("Age < 65", 0.71, 0.57, 0.88), ("Age ≥ 65", 0.86, 0.69, 1.07),
      ("Female", 0.74, 0.58, 0.94), ("Male", 0.82, 0.66, 1.02)]),
    ("radar", "compare_groups", "radar", ["Metric", "Baseline", "Proposed"],
     [("Accuracy", 0.72, 0.91), ("Recall", 0.68, 0.86), ("Precision", 0.8, 0.88), ("Speed", 0.9, 0.74),
      ("Robustness", 0.6, 0.83)]),
    ("pie", "compare_groups", "pie", ["Component", "Share (%)"],
     [("Sand", 46), ("Silt", 31), ("Clay", 15), ("Organic", 8)]),
    ("line_band", "trend", "line_band", ["Time (h)", "Group", "Replicate", "Signal (a.u.)"], _time_course()),
    ("line_err", "trend", "line_err", ["Temperature (°C)", "Yield (%)", "Yield SD (%)"],
     [(20, 31.2, 2.0), (30, 42.8, 2.6), (40, 58.1, 2.2), (50, 71.6, 3.1), (60, 76.9, 2.4), (70, 69.3, 3.0)]),
    ("peak_fit", "trend", "peak_fit_raised",
     ["Binding Energy (eV)", "Raw", "Background", "Envelope", "C–C", "C–O", "C=O"], _peaks()),
    ("tauc", "trend", "tauc",
     ["Wavelength (nm)", "Absorbance (a.u.)", "Photon energy (eV)", "Tauc value", "Tauc fit", "Band gap (eV)"], _tauc()),
    ("signal_stack", "trend", "signal_stack", ["Time (s)", "Channel", "Amplitude (µV)"], _channels()),
    ("offset_lines", "trend", "offset_lines",
     ["2Theta (deg)", "Undoped Intensity (a.u.)", "2% Fe Intensity (a.u.)", "5% Fe Intensity (a.u.)"], _patterns()),
    ("curves_3d", "trend", "curves_3d", ["Zreal (Ω)", "Position (mm)", "-Zimag (Ω)", "Series"], _arcs()),
    ("scatter_fit", "relationship", "scatter_fit", ["Leaf area (cm²)", "Biomass (g)"], _scatter()),
    ("volcano", "relationship", "volcano",
     ["Gene", "Log2 FC", "-Log10 adj. P", "Significance"], _volcano()),
    ("bland_altman", "relationship", "scatter",
     ["Mean", "Difference", "Bias", "Upper LoA", "Lower LoA"], _agreement()),
    ("heatmap", "relationship", "heatmap", ["Gene", "S1", "S2", "S3", "S4", "S5", "S6"], _matrix()),
    ("bubble", "relationship", "bubble", ["Exposure", "Response", "Sample size"],
     [(0.8, 1.1, 8), (1.6, 1.9, 24), (2.4, 1.7, 12), (3.1, 2.9, 40), (4.2, 3.6, 18), (5.0, 3.2, 30), (6.1, 4.8, 55)]),
    ("beeswarm", "relationship", "beeswarm", ["Feature", "SHAP value", "Feature value"], _swarm()),
    ("shap_dashboard", "relationship", "shap_dashboard",
     ["Feature", "SHAP value", "Feature value", "Feature group"], _swarm_groups()),
    ("sankey", "relationship", "sankey", ["Source", "Target", "Value"],
     [("Screened", "Enrolled", 80), ("Screened", "Excluded", 40), ("Enrolled", "Drug", 42), ("Enrolled", "Placebo", 38),
      ("Drug", "Responder", 30), ("Drug", "Non-responder", 12), ("Placebo", "Responder", 11),
      ("Placebo", "Non-responder", 27)]),
    ("network", "relationship", "network", ["Source", "Target", "Weight"],
     [("Soil", "Root", 0.8), ("Root", "Leaf", 0.6), ("Leaf", "Yield", 0.9), ("Water", "Root", 0.7),
      ("Pest", "Leaf", -0.5), ("Water", "Pest", 0.3), ("Pest", "Yield", -0.7)]),
    ("hist", "distribution", "hist", ["Particle size (nm)"], _sizes()),
    ("density", "distribution", "density", ["Particle size (nm)"], _sizes()),
    ("ecdf", "distribution", "ecdf", ["Particle size (nm)"], _sizes()),
    ("event_raster", "distribution", "event_raster", ["Time (s)", "Trial", "Condition"], _raster()),
    ("ridgeline", "distribution", "ridgeline", ["Score", "Visit", "Density"], _ridges()),
    ("ridges_3d", "distribution", "ridges_3d", ["Score", "Visit", "Time (day)", "Density"], _ridges_at()),
]  # fmt: skip


def table_text(header, rows) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return buf.getvalue()


def _head(ident: str, rows) -> list[list[str]]:
    """界面上露出的几行；同一列的小数位补齐，数字才对得上。"""
    first = FIRST_ROW.get(ident, 0)
    cols = []
    for col in zip(*rows[first : first + HEAD_ROWS]):
        places = max(
            (len(str(v).partition(".")[2]) for v in col if isinstance(v, float)), default=0
        )
        cols.append([v if isinstance(v, str) else f"{v:.{places}f}" for v in col])
    return [list(r) for r in zip(*cols)]


def manifest() -> list[dict]:
    return [
        {
            "id": ident,
            "purpose": purpose,
            "code": code,
            "columns": header,
            "rows": _head(ident, rows),
        }
        for ident, purpose, code, header, rows in ITEMS
    ]


def render(write_images: bool) -> list[str]:
    from tavotto.engine import ai_data_propose as propose

    problems = []
    with tempfile.TemporaryDirectory(dir=os.environ["TAVOTTO_DATA_DIR"]) as tmp:
        for ident, _purpose, code, header, rows in ITEMS:
            folder = Path(tmp) / ident
            folder.mkdir()
            (folder / f"{ident}.csv").write_text(table_text(header, rows), encoding="utf-8")
            out = propose.propose(
                folder,
                project=ident,
                folder="",
                table=f"{ident}.csv",
                understand=False,
                render="lazy",
            )
            items = out.get("items") or []
            hit = next((i for i in items if i["title_code"] == code), None)
            if hit is None:
                problems.append(
                    f"{ident}: 备选里没有 {code}，有 {[i['title_code'] for i in items]}"
                )
                continue
            if not write_images:
                continue
            from PIL import Image

            propose.ensure_thumbnail(ident, out["session"], hit["id"])
            img = Image.open(propose.thumbnail_path(ident, out["session"], hit["id"])).convert(
                "RGB"
            )
            img.thumbnail((WIDTH_PX, WIDTH_PX))
            img.save(OUT / f"{ident}.webp", quality=88, method=6)
    return problems


def main(argv: list[str]) -> int:
    check = "--check" in argv
    sys.path.insert(0, str(ROOT / "src"))
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.setdefault("TAVOTTO_DATA_DIR", tmp)
        os.environ.setdefault("TAVOTTO_CONFIG_DIR", tmp)
        text = json.dumps(manifest(), ensure_ascii=False, indent=2) + "\n"
        path = OUT / "gallery.json"
        problems = []
        if check:
            if not path.is_file() or path.read_text("utf-8") != text:
                problems.append("gallery.json 与脚本不一致：重跑 scripts/gen_chart_gallery.py")
        else:
            OUT.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        problems += render(write_images=not check)
    for p in problems:
        print(p, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
