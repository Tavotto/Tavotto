"""比对：图上画的（truth） vs 引擎说的（manifest） vs 界面显示的（vitest 取样）。

    python compare.py <目录>     # 读 *.json + *.ui.json，写 findings.json，打印汇总

规则只有一条：图上只有一个取值 → 显示的必须就是它；图上有多个取值 → 必须标「多个值」。
判不了的单独计数（`unjudged`），不当作通过。
"""

from __future__ import annotations

import collections
import json
import re
import sys
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import PathPatch
from matplotlib.path import Path as MPath
from matplotlib.transforms import Bbox

for _stream in (sys.stdout, sys.stderr):  # Windows 默认代码页写不出中文
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

N = 64
#: 形状一致的下限。两侧都归一到同一个框、按各自的画法落墨后比交并比；
#: 2026-12-23 实测：选择器 14 个图形与 matplotlib 同名标记比，除画错的 `*`（0.33）外都 ≥ 0.89；
#: 不同名的两两最高 0.85（六边形对圆）。圆与点只差大小，归一后不可分，不判。
SHAPE_MIN = 0.87


# ---------------------------------------------------------------- 形状落墨
def _raster(paths: list[tuple[MPath, bool]]) -> np.ndarray:
    """[(路径, 是否填充)] → N×N 布尔图；归一到最长边占 80%。"""
    pts = np.vstack(
        [
            p.interpolated(1).to_polygons(closed_only=False)[0]
            if len(p.vertices) < 3
            else np.vstack(p.to_polygons(closed_only=False))
            for p, _ in paths
        ]
    )
    lo, hi = pts.min(0), pts.max(0)
    span = float((hi - lo).max()) or 1.0
    mid = (lo + hi) / 2
    fig = Figure(figsize=(1, 1), dpi=N)
    canvas = FigureCanvasAgg(fig)
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_xlim(-0.625, 0.625)
    ax.set_ylim(-0.625, 0.625)
    ax.axis("off")
    for p, filled in paths:
        q = MPath((p.vertices - mid) / span, p.codes)
        ax.add_patch(PathPatch(q, fc="k" if filled else "none", ec="k", lw=72 * 0.09))
    canvas.draw()
    return np.asarray(canvas.buffer_rgba())[:, :, 0] < 128


@lru_cache(maxsize=None)
def _truth_raster(key: str, whole: bool = False):
    """`whole` = 半填充的另一半也填上（界面画成全空心时，两边都按填满的整个轮廓比）。"""
    shape = json.loads(key)
    rest = shape.get("open", [])
    paths = [] if whole else [(MPath(np.asarray(p, float)), False) for p in rest]
    for p in shape["polys"] + (rest if whole else []):
        a = np.asarray(p, float)
        # 三点以上且围出面积 = 会被填充；两点线段（x / +）只有描边
        area = 0.5 * abs(
            np.dot(a[:, 0], np.roll(a[:, 1], 1)) - np.dot(a[:, 1], np.roll(a[:, 0], 1))
        )
        paths.append((MPath(a), len(a) > 2 and area > 1e-3))
    return _raster(paths)


_NUM = r"-?\d*\.?\d+(?:e-?\d+)?"


def _svg_path(d: str) -> MPath:
    toks = re.findall(rf"[MLHVCQZ]|{_NUM}", d)
    v, c, i, cur, cmd = [], [], 0, (0.0, 0.0), "M"

    def num():
        nonlocal i
        i += 1
        return float(toks[i - 1])

    while i < len(toks):
        if re.fullmatch("[MLHVCQZ]", toks[i]):
            cmd = toks[i]
            i += 1
            if cmd == "Z":
                v.append(cur)
                c.append(MPath.CLOSEPOLY)
                continue
        if cmd in "ML":
            cur = (num(), num())
            c.append(MPath.MOVETO if cmd == "M" else MPath.LINETO)
            v.append(cur)
            cmd = "L"
        elif cmd in "HV":
            x = num()
            cur = (x, cur[1]) if cmd == "H" else (cur[0], x)
            v.append(cur)
            c.append(MPath.LINETO)
        else:
            n = 3 if cmd == "C" else 2
            pts = [(num(), num()) for _ in range(n)]
            v += pts
            c += [MPath.CURVE4 if n == 3 else MPath.CURVE3] * n
            cur = pts[-1]
    return MPath(np.asarray(v, float) * [1, -1], c)


def _svg_shapes(svg: str) -> list[dict]:
    """小图示里的每个图元：{path, fill, stroke, dash, marker}（颜色已解析 currentColor）。"""
    root = ET.fromstring(svg.replace('aria-hidden=""', ""))
    out: list[dict] = []

    clips = {
        c.get("id"): [float(c[0].get(k)) for k in ("x", "y", "width", "height")]
        for c in root.iter()
        if c.tag.split("}")[-1] == "clipPath" and c[0].tag.split("}")[-1] == "rect"
    }
    seq = iter(range(1, 99))

    def walk(el, color, in_g, m2=(0.0, 0.0, 1.0), opacity=None, clip=None):
        """`in_g` = 第几颗标记（0 = 不是标记）；`m2` = 平移与缩放；组上的不透明度与裁剪往下传。"""
        style = el.get("style") or ""
        m = re.search(r"color:\s*([^;]+)", style)
        if m:
            color = _css_hex(m.group(1))
        tag = el.tag.split("}")[-1]
        # 半填充的分隔线不参与形状比对（`glyphMark.test.tsx` 看着它）
        if tag == "clipPath" or el.get("data-marker-divide") is not None:
            return
        opacity = el.get("opacity") or opacity
        if m := re.match(r"url\(#(.+)\)", el.get("clip-path") or ""):
            clip = clips[m.group(1)]
        if tr := el.get("transform"):
            t = [float(x) for x in re.findall(_NUM, tr.split("scale")[0])]
            k = (
                [float(x) for x in re.findall(_NUM, tr.split("scale")[1])]
                if "scale" in tr
                else [1.0]
            )
            m2, in_g = (t[0], t[1], k[0]), next(seq)

        def col(name, default):
            x = el.get(name)
            if x is None:
                return default
            return color if x == "currentColor" else _css_hex(x)

        g = lambda k: float(el.get(k, 0))  # noqa: E731
        path = None
        if tag == "circle":
            t = MPath.unit_circle()
            path = MPath(t.vertices * g("r") + [g("cx"), -g("cy")], t.codes)
        elif tag == "rect":
            x, y, w, h = g("x"), g("y"), g("width"), g("height")
            path = MPath([(x, -y), (x + w, -y), (x + w, -y - h), (x, -y - h), (x, -y)])
        elif tag == "line":
            path = MPath([(g("x1"), -g("y1")), (g("x2"), -g("y2"))])
        elif tag == "path":
            path = _svg_path(el.get("d") or "")
        if path is not None:
            if clip and len(path.vertices):
                x, y, w, h = clip
                path = path.clip_to_bbox(Bbox([[x, -y - h], [x + w, -y]]), inside=True)
            path = MPath(path.vertices * m2[2] + [m2[0], -m2[1]], path.codes)
            out.append(
                {
                    "tag": tag,
                    "path": path,
                    "fill": col("fill", "inherit"),
                    "stroke": col("stroke", "none"),
                    "opacity": opacity or el.get("fill-opacity"),
                    "dash": el.get("stroke-dasharray"),
                    "marker": in_g,
                }
            )
        for k in el:
            walk(k, color, in_g, m2, opacity, clip)

    walk(root, None, 0)
    return out


def _css_hex(s: str) -> str:
    s = s.strip()
    if m := re.match(r"rgb\((\d+),\s*(\d+),\s*(\d+)\)", s):
        return "#%02x%02x%02x" % tuple(int(x) for x in m.groups())
    return s.lower()


def shape_score(truth_shape: dict, glyphs: list[dict]) -> float:
    # 空心不空心另有一项检查；这里只比形状，全是轮廓时也填满了比（细轮廓差一个像素就掉三成，门槛是按填满定的）
    hollow = all(g["fill"] == "none" for g in glyphs)
    a = _truth_raster(json.dumps(truth_shape), hollow)
    b = _raster([(g["path"], hollow or g["fill"] != "none") for g in glyphs])
    return float((a & b).sum() / max(1, (a | b).sum()))


# ---------------------------------------------------------------- 取值比对
def _close(a, b, tol) -> bool:
    return abs(float(a) - float(b)) <= tol


def judge_single(shown, mixed: bool, truth: list, same) -> str | None:
    """None = 一致；否则一句「怎么不一致」。"""
    if len(truth) > 1:
        return None if mixed else f"图上有 {len(truth)} 种取值 {truth[:4]}，只显示 {shown}"
    if mixed:
        return f"图上统一是 {truth[0]}，却标成多个值"
    return None if same(shown, truth[0]) else f"图上是 {truth[0]}，显示 {shown}"


COLOR = {
    "line": {"color": "color", "markerfacecolor": "marker_face", "markeredgecolor": "marker_edge"},
    "collection": {"facecolor": "face", "edgecolor": "edge"},
    "patch": {"facecolor": "face", "edgecolor": "edge"},
    "text": {"color": "color"},
}
NUMBER = {
    "line": {"linewidth": "linewidth", "markersize": "markersize"},
    "collection": {"linewidth": "linewidth", "size": "sizes"},
    "patch": {"linewidth": "linewidth"},
    "text": {"fontsize": "fontsize"},
}


def says_mixed(row: dict) -> bool:
    """这一行**界面上**标没标「多个值」：色块 / 开关带 `data-mixed`，数值框只把它写在占位里。"""
    return row["mixed"] or any(i["placeholder"] == "多个值" for i in row["inputs"])


def judge_blank(rep, where, prop: str, row: dict, truth: list, engine: str | None) -> None:
    """数值框空着：只看界面自己标了什么，不拿图上的事实替界面作证。"""
    mixed = says_mixed(row)
    if len(truth) > 1:
        problem = None if mixed else f"图上有 {len(truth)} 种取值 {truth[:4]}，空框且没标「多个值」"
    elif mixed:
        problem = f"图上统一是 {truth[0]}，却标成多个值"
    else:
        rep.skip("这一行没有数值")
        return
    rep.check(where, "属性栏", prop, problem, engine)


class Report:
    def __init__(self):
        self.findings: list[dict] = []
        #: 该跑通却没跑通的地方。与「查出不一致」不同：这是排查本身缺了一块，要判失败
        self.broken: list[str] = []
        self.count = collections.Counter()

    def check(
        self, where: dict, surface: str, prop: str, problem: str | None, engine: str | None = None
    ):
        self.count["judged"] += 1
        self.count[f"judged:{surface}"] += 1
        if problem:
            self.findings.append(
                {**where, "surface": surface, "prop": prop, "problem": problem, "engine": engine}
            )

    def skip(self, why: str):
        self.count["unjudged"] += 1
        self.count[f"unjudged:{why}"] += 1


def compare_rows(rep: Report, where, el, t, ui, names):
    kind = t["kind"]
    fields = {f["prop"]: f for f in el["editable"]}
    rows = ui["rows"]
    ink = kind != "line" or t["line"][0]

    def engine_says(prop, truth, same):
        f = fields.get(prop)
        if f is None:
            return "引擎没有这个字段"
        return judge_single(f.get("value"), bool(f.get("mixed")), truth, same)

    for prop, key in COLOR.get(kind, {}).items():
        if prop not in rows:
            continue
        if key not in t:
            rep.skip("图上没有这一样（没有标记）")
            continue
        if kind == "line" and prop == "color" and not ink:
            rep.skip("线本身没画")
            continue
        if prop == "markerfacecolor" and t.get("marker_unfillable"):
            rep.skip("这种标记没有面")
            continue
        if prop == "edgecolor" and t[key] == ["none"] and t["linewidth"] == [0.0]:
            rep.skip("描边线宽为 0")
            continue
        r = rows[prop]
        inp = [i for i in r["inputs"] if i["type"] == "color"]
        if not inp:
            rep.skip("这一行没有色块")
            continue
        shown = "none" if r["none"] else inp[0]["value"].lower()
        same = lambda a, b: str(a).lower() == b  # noqa: E731
        rep.check(
            where,
            "属性栏",
            prop,
            judge_single(shown, r["mixed"], t[key], same),
            engine_says(prop, t[key], same),
        )
    for prop, key in NUMBER.get(kind, {}).items():
        if prop not in rows or key not in t:
            continue
        r = rows[prop]
        inp = [i["value"] for i in r["inputs"] if i["type"] != "color" and i["value"] != ""]
        same = lambda a, b: _close(a, b, 0.051)  # noqa: E731
        if not inp:
            judge_blank(rep, where, prop, r, t[key], engine_says(prop, t[key], same))
            continue
        rep.check(
            where,
            "属性栏",
            prop,
            judge_single(inp[0], r["mixed"], t[key], same),
            engine_says(prop, t[key], same),
        )
    if "alpha" in rows and "alpha" in t:
        inp = [i["value"] for i in rows["alpha"]["inputs"] if i["value"] != ""]
        engine = engine_says("alpha", t["alpha"], lambda a, b: _close(a, b, 0.011))
        if not inp:
            judge_blank(rep, where, "alpha", rows["alpha"], t["alpha"], engine)
        else:
            same = lambda a, b: _close(float(a) / 100, b, 0.011)  # noqa: E731
            rep.check(
                where,
                "属性栏",
                "alpha",
                judge_single(inp[0], rows["alpha"]["mixed"], t["alpha"], same),
                engine,
            )
    if "visible" in rows and "visible" in t:
        states = [v for _, v in rows["visible"]["aria"] if v in ("true", "false", "mixed")]
        if states:
            rep.check(
                where,
                "属性栏",
                "visible",
                judge_single(
                    states[0],
                    rows["visible"]["mixed"] or states[0] == "mixed",
                    t["visible"],
                    lambda a, b: (a == "true") == b,
                ),
                engine_says("visible", t["visible"], lambda a, b: bool(a) == b),
            )
        else:
            rep.skip("显示开关读不出状态")
    if "marker" in rows and "has_marker" in t:
        prev = rows["marker"]["preview"]
        shapes = t.get("marker_shape") or []
        if not t["has_marker"][0]:
            rep.check(where, "属性栏", "marker", "图上没有标记，却画了标记图形" if prev else None)
        elif len(shapes) > 1:
            rep.check(
                where,
                "属性栏",
                "marker",
                None if not prev else f"图上有 {len(shapes)} 种标记，只画了一种",
            )
        elif not prev:
            rep.check(where, "属性栏", "marker", "图上有标记，属性栏没画出形状")
        elif shapes and shapes[0]:
            score = shape_score(shapes[0], _svg_shapes(prev))
            rep.check(
                where,
                "属性栏",
                "marker",
                None if score >= SHAPE_MIN else f"标记形状不同（重合度 {score:.2f}）",
            )
    if "linestyle" in rows and "line" in t and not t["line"][0]:
        txt = rows["linestyle"]["text"]
        rep.check(
            where,
            "属性栏",
            "linestyle",
            None if re.search("None|无|不画", txt) else f"图上没有连线，显示「{txt}」",
        )
    if "fontfamily" in rows:
        if "font" in (t.get("unjudged") or []) or not t.get("font"):
            rep.skip("公式 / 读不出实际字体")
        else:
            r = rows["fontfamily"]
            txt = f"{r['text']} {ui.get('notes') or ''}"
            ok = lambda fam: fam in txt or (names.get(fam) or "\0") in txt  # noqa: E731
            drawn = t["font"]
            if len(drawn) > 1:
                problem = (
                    None
                    if r["mixed"] or "多个" in txt or all(ok(f) for f in drawn)
                    else f"实际用了 {drawn}，只显示「{txt}」"
                )
            else:
                problem = (
                    None if ok(drawn[0]) or r["mixed"] else f"实际用 {drawn[0]} 画，显示「{txt}」"
                )
            face = el.get("face")
            rep.check(
                where,
                "属性栏",
                "fontfamily",
                problem,
                None if face == drawn[0] and len(drawn) == 1 else f"引擎报的实际字体是 {face}",
            )


def compare_glyph(rep: Report, where, surface, svg, t, *, legend: bool):
    """图例卡色样 / 小样张：形状、空心、颜色、连线、透明度。"""
    shapes = _svg_shapes(svg)
    if t.get("mapped"):
        rep.skip("颜色按数值映射")
        return
    if t["kind"] == "line":
        glyph = [s for s in shapes if s["marker"]]
        lines = [s for s in shapes if s not in glyph]
        if not t["line"][0]:
            rep.check(where, surface, "line", "图上没有连线，画了一条线" if lines else None)
        elif lines:
            rep.check(
                where,
                surface,
                "color",
                None
                if lines[0]["stroke"] in (t["color"][0], "var(--color-ink)")
                else f"图上是 {t['color'][0]}，画成 {lines[0]['stroke']}",
            )
        faces = t.get("marker_face", ["none"])
    else:
        glyph, faces = shapes, t["face"]
    has = t.get("has_marker", [False])[0]
    if t["kind"] == "patch":
        fills = {s["fill"] for s in glyph if s["tag"] == "rect"}
        want = faces[0]
        rep.check(
            where,
            surface,
            "fill",
            None
            if len(faces) > 1 or want in fills or "var(--color-ink)" in fills
            else f"图上填充是 {want}，画成 {sorted(fills)}",
        )
        return
    if not has:
        if t["kind"] == "line":
            rep.check(where, surface, "marker", "图上没有标记，画了标记" if glyph else None)
        return
    if not glyph:
        rep.check(where, surface, "marker", "图上有标记，没有画")
        return
    mshape = (t.get("marker_shape") or [None])[0]
    if mshape and len(t["marker_shape"]) == 1:
        one = (
            [g for g in glyph if g["marker"] == glyph[0]["marker"]]
            if glyph[0]["marker"]
            else glyph[:1]
        )
        score = shape_score(mshape, one)
        rep.check(
            where,
            surface,
            "marker",
            None if score >= SHAPE_MIN else f"标记形状不同（重合度 {score:.2f}）",
        )
    solid = [s["fill"] for s in glyph if s["fill"] != "none"]
    unfillable = t.get("marker_unfillable")
    if faces == ["none"] and not unfillable:
        rep.check(where, surface, "hollow", f"图上是空心，画成实心 {solid[0]}" if solid else None)
    elif len(faces) == 1 and faces != ["none"] and solid:
        rep.check(
            where,
            surface,
            "markercolor",
            None
            if solid[0] == faces[0] or solid[0].startswith("var(--color-ink")
            else f"图上标记是 {faces[0]}，画成 {solid[0]}",
        )
    elif len(faces) > 1:
        rep.check(
            where,
            surface,
            "markercolor",
            # × 与 + 这类只有线条，颜色在描边上
            None
            if len(set(solid or [s["stroke"] for s in glyph])) > 1
            else f"图上有 {len(faces)} 种颜色，只画了 {solid[:1]}",
        )
    if t["alpha"] != [1.0]:
        rep.check(
            where,
            surface,
            "alpha",
            None if any(s["opacity"] for s in shapes) else f"图上不透明度是 {t['alpha']}，没有体现",
        )


def compare_dir(d: Path, pattern: str = "*.json", spoil=None) -> Report:
    """`spoil` = 校准用：比对之前先把界面取样改坏（见 `spoiled`）。"""
    rep = Report()
    for f in sorted(d.glob(pattern)):
        if f.name.endswith(".ui.json") or f.name == "findings.json":
            continue
        data = json.loads(f.read_text(encoding="utf-8"))
        rep.count["scripts"] += 1
        if data.get("error"):
            rep.count["script_errors"] += 1
            if not data.get("expected_error"):
                rep.broken.append(f"{f.stem}：{data['error'][:200]}")
        ui_file = f.with_name(f.stem + ".ui.json")
        ui_all = json.loads(ui_file.read_text(encoding="utf-8")) if ui_file.exists() else {}
        if spoil:
            spoil(ui_all)
        for fig in data["figures"]:
            rep.count["figures"] += 1
            rep.count["pixel_ok"] += fig["pixels"]["ok"]
            rep.count["pixel_bad"] += len(fig["pixels"]["bad"])
            for gid, why in fig["pixels"]["bad"]:
                rep.findings.append(
                    {
                        "fig": fig["stem"],
                        "gid": gid,
                        "role": "取证",
                        "surface": "取证自查",
                        "prop": "pixels",
                        "problem": why,
                        "engine": None,
                    }
                )
            names = fig["manifest"].get("font_family_names") or {}
            ui = ui_all.get(fig["stem"], {})
            els = {e["gid"]: e for e in fig["manifest"]["elements"]}
            for gid, t in fig["truth"].items():
                if "error" in t:
                    rep.skip("取证失败")
                    rep.broken.append(f"{fig['stem']} {gid} 取证失败：{t['error'][:200]}")
                    continue
                if ui.get(gid, {}).get("error"):
                    rep.broken.append(f"{fig['stem']} {gid} 界面渲染抛错：{ui[gid]['error'][:200]}")
                if gid not in ui or ui[gid].get("error"):
                    rep.skip("界面没取样")
                    continue
                el = els[gid]
                where = {"fig": fig["stem"], "gid": gid, "role": el["role"]}
                compare_rows(rep, where, el, t, ui[gid], names)
                if (
                    ui[gid]["sample"]
                    and t["kind"] in ("line", "collection", "patch")
                    and el["role"] in ("line", "scatter", "bar_series", "bar")
                ):
                    compare_glyph(rep, where, "小样张", ui[gid]["sample"], t, legend=False)
            swatches = {k: v for u in ui.values() for k, v in u.get("swatches", {}).items()}
            for gid, arts in fig["handles"].items():
                if gid not in swatches:
                    rep.skip("图例卡没有这一行")
                    continue
                arts = [a for a in arts if a]
                if len(arts) != 1:
                    rep.skip("一格里画了多个图元")
                    continue
                compare_glyph(
                    rep,
                    {"fig": fig["stem"], "gid": gid, "role": "legend_text"},
                    "图例卡",
                    swatches[gid],
                    arts[0],
                    legend=True,
                )
    return rep


# ---------------------------------------------------------------- 校准
#: 工具自己还准不准：`figs/cal_bad.py` 每一类都有代表，把它的**界面取样**逐类改坏，每一类都必须报出来。
#: 不靠产品里的真错来校准——真错修掉之后就没有东西可报，工具瞎了也看不出来。
EXPECTED = {
    ("属性栏", "line", "marker"),
    ("属性栏", "scatter", "facecolor"),
    ("属性栏", "scatter", "size"),
    ("属性栏", "bar_series", "alpha"),
    ("属性栏", "bar_series", "visible"),
    ("属性栏", "bar_series", "linewidth"),
    ("属性栏", "ticks", "fontfamily"),
    ("属性栏", "axis_label", "fontfamily"),
    ("图例卡", "legend_text", "marker"),
    ("图例卡", "legend_text", "hollow"),
    ("图例卡", "legend_text", "line"),
    ("小样张", "scatter", "marker"),
    ("小样张", "line", "alpha"),
}
_DOT = '<g transform="translate(0 0)"><circle cx="6" cy="6" r="3" fill="#1f77b4" /></g>'
_LINE = '<line x1="1" y1="6" x2="23" y2="6" stroke="#1f77b4" />'
_WRONG = f'<svg viewBox="0 0 24 12" fill="none">{_LINE}{_DOT}</svg>'


def spoiled(ui_all: dict) -> None:
    """界面取样改坏：多个值只说第一个，标记一律画成带线的实心圆，不提实际用的字体。"""
    first = {"facecolor": "#ff0000", "size": "170", "alpha": "100"}
    for fig in ui_all.values():
        for el in fig.values():
            for prop, row in el["rows"].items():
                says = [i["placeholder"] for i in row["inputs"]] + [row["text"]]
                if row["mixed"] or any("多个值" in x for x in says):
                    row["mixed"] = False
                    row["inputs"] = [
                        {**i, "value": first.get(prop, ""), "placeholder": ""}
                        for i in row["inputs"]
                    ]
                    row["text"] = row["text"].replace("多个值", "DejaVu Sans")
                row["aria"] = [[k, "true" if v == "mixed" else v] for k, v in row["aria"]]
                if row["preview"]:
                    row["preview"] = _WRONG
            el["notes"] = ""
            el["swatches"] = dict.fromkeys(el["swatches"], _WRONG)
            el["sample"] = el["sample"] and _WRONG


def calibration_misses(d: Path) -> list[str]:
    rep = compare_dir(d, "cal_bad.json", spoiled)
    got = {(f["surface"], f["role"], f["prop"]) for f in rep.findings}
    return [" · ".join(k) for k in sorted(EXPECTED - got)]


if __name__ == "__main__":
    d = Path(sys.argv[1])
    rep = compare_dir(d)
    (d / "findings.json").write_text(
        json.dumps(
            {"count": rep.count, "findings": rep.findings, "broken": rep.broken},
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    print(dict(rep.count))
    groups = collections.defaultdict(list)
    for f in rep.findings:
        groups[(f["surface"], f["role"], f["prop"])].append(f)
    for key, items in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        figs = {i["fig"] for i in items}
        ex = items[0]
        print(
            f"{len(items):4d} 处 / {len(figs):3d} 图  {' · '.join(key)}  例：{ex['fig']} {ex['gid']}：{ex['problem']}"
        )
    if not (d / "cal_bad.json").exists():
        raise SystemExit("缺校准图 cal_bad，结果不可信")
    misses = calibration_misses(d)
    print(
        f"校准：{'漏检 ' + '；'.join(misses) if misses else f'{len(EXPECTED)} 类改坏的取样全部查出'}"
    )
    for why in rep.broken:
        print(f"没跑通：{why}")
    # 发现不一致不算失败（只报告）；工具自己漏检、或有该跑通的没跑通才算
    raise SystemExit(1 if misses or rep.broken else 0)
