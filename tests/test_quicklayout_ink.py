"""一键排版：排完才出现的文字重叠按字形复核（`engine/textink.py`，ADR 0199）。

图在 worker 解释器里真渲染，manifest 与画布 SVG 出自同一次；复核本身在测试进程里跑（只用标准库）。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tavotto.engine import interference, pool, quicklayout, textink

SRC = Path(textink.__file__).resolve().parents[2]
ENGINE_DIR = Path(textink.__file__).resolve().parent
try:
    WORKER_PY = pool.find_worker_python()
except Exception:  # noqa: BLE001
    WORKER_PY = None
pytestmark = pytest.mark.skipif(WORKER_PY is None, reason="no worker python with matplotlib")

DRIVER = r"""
import json, sys
from pathlib import Path
sys.path[:0] = [sys.argv[1], sys.argv[2]]
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import patheffects
import manifest, overrides
out, mode, cases = Path(sys.argv[3]), sys.argv[4], json.loads(sys.argv[5])

def figure(spec):
    plt.rcParams.update({"font.family": "DejaVu Sans", "svg.fonttype": spec.get("fonttype", "path")})
    w = spec["width"] / 25.4
    fig, axs = plt.subplots(2, 2, figsize=(w, w * spec.get("aspect", 0.8)), constrained_layout=True, squeeze=False)
    for letter, ax in zip("abcd", axs.flat):
        ax.plot([0, 1], [0, 1])
        ax.set_yticks([0, 1], spec.get("ticks"))
        ax.tick_params(labelsize=7)
        ax.set_xlabel("x$^2$", fontsize=8)
        ax.set_ylabel(spec.get("ylabel", "y"), fontsize=8)
        t = ax.text(*spec["at"], f"({letter})", transform=ax.transAxes, fontsize=8,
                    fontweight=spec.get("weight", "normal"), bbox=spec.get("box"))
        halo = [patheffects.Stroke(linewidth=2, foreground="white"), patheffects.Normal()]
        if spec.get("halo") == "letter":
            t.set_path_effects(halo)
        if spec.get("halo") == "ticks":
            for tick in ax.get_yticklabels():
                tick.set_path_effects(halo)
    return fig

def render_of(fig, name, with_svg=True):
    st = overrides.FigState(fig)
    manifest.instrument(st)
    n = [0]
    def render(patches):
        warned = overrides.apply(st, patches) or []
        n[0] += 1
        svg = out / f"{name}-{n[0]}.svg"
        with manifest.output_layers(st, "svg"):
            fig.savefig(svg)
        man = json.loads(json.dumps(manifest.build_manifest(st, "S"), default=float))
        return {"manifest": man, "warnings": [str(x) for x in warned], **({"svg_path": str(svg)} if with_svg else {})}
    return render

if mode == "render":
    print(json.dumps([render_of(figure(c), f"f{i}")([]) for i, c in enumerate(cases)]))
elif mode == "letters":
    from tavotto.engine import quicklayout as ql
    got = []
    for i, c in enumerate(cases):
        p = ql.Panel(key="k", rel_id="s.py", base=[], box=[0, 0, 1, 1], render=render_of(figure(c), f"l{i}"))
        ql._render(p, [])
        rects = lambda: [lab.rect for lab in ql.quicklayoutfig.analyze(p.manifest).labels]
        before, was = len(ql._new_overlaps(p, {})), rects()
        ql._clear_letters(p, {})
        got.append({"before": before, "after": len(ql._new_overlaps(p, {})), "was": was, "now": rects(),
                    "inside": ql._letters_inside(p.manifest), "patches": p.patches})
    print(json.dumps(got, default=float))
else:
    from tavotto.engine import quicklayout as ql
    ql.licensed = lambda: True
    def solver(payload):
        w, h = payload["figure"]["size_mm"]
        tw = payload["target"]["width_mm"]
        ops = [{"op": "figure.size", "ref": "f", "w": tw, "h": h * tw / w}]
        for a in payload["axes"]:  # 固定轴框，留出行列间距：标题不压进邻图
            x, y = a["bbox"][0] > 0.4, a["bbox"][1] > 0.4
            ops.append({"op": "axes.position", "ref": "f", "element_ref": a["ref"], "x": 0.63 if x else 0.071,
                        "y": 0.539 if y else 0.039, "w": 0.361 if x else 0.42, "h": 0.356 if y else 0.316})
        return {"ops": ops}
    got = []
    for with_svg in (True, False):
        p = ql.Panel(key="k", rel_id="s.py", base=[], box=[0, 0, 1, 1], render=render_of(figure(cases[0]), f"p{with_svg}", with_svg))
        seen = ql.quicklayoutfig.check
        ql.quicklayoutfig.check = lambda *a, **k: []  # 只看重叠这一条：假求解器不管间距
        try:
            ql.plan_figure(p, page={"w": 210, "h": 297, "margin": 0}, target="single", label_pt=8, fix_spec=False,
                           profile={"widths_mm": {"single": 66.0}, "severity": {}}, solver=solver)
            got.append("ok")
        except ql.QuickLayoutError as e:
            got.append(str(e))
        ql.quicklayoutfig.check = seen
    print(json.dumps(got))
"""

#: 序号的常见写法：(轴坐标里的位置, 字重, 图宽 mm)。图宽取布局框擦到刻度「1」的那一档
SPELLINGS = {
    "low": {"at": [-0.15, 1.02], "width": 66},
    "low_wider": {"at": [-0.15, 1.02], "width": 80},  # 笔画擦到一丝：与上一条肉眼看不出差别
    "high": {"at": [-0.12, 1.04], "width": 70},
    "math_tick": {"at": [-0.15, 1.02], "width": 66, "ticks": ["0", "$10^{-1}$"]},
    "bold": {"at": [-0.18, 1.05], "weight": "bold", "width": 60},
}
#: 真的压在一起：序号落在刻度上；竖排轴标题顶进序号；带底框的序号盖住刻度
COLLIDING = {
    "on_the_tick": {"at": [-0.12, 0.92], "width": 85},
    "axis_title": {"at": [-0.40, 0.80], "ylabel": "intensity (a.u.)", "width": 60},
    "opaque_box": {
        "at": [-0.15, 1.02],
        "box": {"facecolor": "white", "edgecolor": "none", "pad": 1.5},
        "width": 60,
    },
}


def _drive(tmp_path, mode: str, cases: list[dict]):
    done = subprocess.run(
        [
            WORKER_PY,
            "-c",
            DRIVER,
            str(ENGINE_DIR),
            str(SRC),
            str(tmp_path),
            mode,
            json.dumps(cases),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


@pytest.fixture(scope="module")
def drawn(tmp_path_factory):
    halo = {f"halo_{who}": {**SPELLINGS["low"], "halo": who} for who in ("letter", "ticks")}
    specs = {**SPELLINGS, **COLLIDING, **halo, "as_text": {**SPELLINGS["low"], "fonttype": "none"}}
    got = _drive(tmp_path_factory.mktemp("ink"), "render", list(specs.values()))
    return dict(zip(specs, got, strict=True))


def _panel(resp: dict) -> quicklayout.Panel:
    p = quicklayout.Panel(key="k", rel_id="s.py", base=[], box=[0, 0, 1, 1], render=lambda _p: resp)
    quicklayout._render(p, [])
    return p


def _boxes(p) -> set:
    return {k for k in quicklayout._clashes(p.manifest) if k[0] == interference.CHECK_TEXT_OVERLAP}


@pytest.mark.parametrize("name", SPELLINGS)
def test_a_letter_whose_box_grazes_a_tick_is_not_a_new_overlap(drawn, name):
    p = _panel(drawn[name])
    assert _boxes(p), "布局框没擦到：这条用例没测到东西"
    assert quicklayout._new_overlaps(p, {}) == set()


@pytest.mark.parametrize("name", COLLIDING)
def test_text_that_really_collides_is_still_reported(drawn, name):
    p = _panel(drawn[name])
    assert _boxes(p)
    assert quicklayout._new_overlaps(p, {}) & _boxes(p)


def test_unreadable_glyphs_keep_the_box_verdict(drawn, tmp_path):
    want = _boxes(_panel(drawn["low"]))
    # 文字留成 <text>、没有 SVG、文件不见了、内容坏了、不是同一次渲染：都照布局框算
    broken = tmp_path / "broken.svg"
    broken.write_text("<svg", encoding="utf-8")
    assert quicklayout._new_overlaps(_panel(drawn["as_text"]), {}) == _boxes(
        _panel(drawn["as_text"])
    )
    for path in (None, str(tmp_path / "absent.svg"), str(broken), drawn["axis_title"]["svg_path"]):
        resp = {**drawn["low"], "svg_path": path}
        assert quicklayout._new_overlaps(_panel(resp), {}) == want, path


def test_an_overlap_the_figure_already_had_is_judged_by_its_growth(drawn):
    p = _panel(drawn["low"])
    was = quicklayout._clashes(p.manifest)
    assert quicklayout._new_overlaps(p, was) == set()
    grown = {k: v / 10 for k, v in was.items()}  # 原图就碰着、现在重了十倍：不按「没碰到」放过
    assert quicklayout._new_overlaps(p, grown) == _boxes(p)


def test_a_figure_alone_on_the_page_is_not_refused_over_a_grazing_box(tmp_path):
    """只有一张图的页面没有列可减：从前直接报排不成。反证：拿不到 SVG 时仍按布局框拒绝。"""
    with_glyphs, boxes_only = _drive(
        tmp_path, "figure", [{**SPELLINGS["low"], "width": 130}]
    )  # 130 → 66 mm
    assert with_glyphs == "ok"
    assert boxes_only.startswith("not_converged") and "clash" in boxes_only


@pytest.mark.parametrize("name", ["halo_letter", "halo_ticks"])
def test_text_with_path_effects_keeps_the_box_verdict(drawn, name):
    """描边文字在 SVG 里是带线宽的直接路径，量不全。"""
    p = _panel(drawn[name])
    assert _boxes(p)
    assert quicklayout._new_overlaps(p, {}) == _boxes(p)


def _glyph(gid: str, x: float, y: float, said: str = "", *, inner: str = "") -> str:
    """一段文字：(x, y) 起 4×4 mm 的实心方块当字形，前面是 matplotlib 写的原文注释。"""
    body = inner or f'<use xlink:href="#g" transform="translate({x} {y})"/>'
    return f'<g id="{gid}"><!-- {said} --><g>{body}</g></g>'


def _cleared(tmp_path, groups: list[str], *els: tuple) -> bool:
    path = tmp_path / "page.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        'viewBox="0 0 100 100"><defs><path id="g" d="M 0 0 L 4 0 L 4 4 L 0 4 z"/></defs>'
        + "".join(groups)
        + "</svg>",
        encoding="utf-8",
    )
    elements = [
        {
            "gid": g,
            "role": role,
            "editable": [{"prop": "text", "value": text}],
            "bbox": [v / 100 for v in box],
        }
        for g, role, text, box in els
    ]
    pair = tuple(e["gid"] for e in elements)
    man = {"size_mm": [100, 100], "elements": elements}
    return textink.clear_pairs(man, str(path), [pair]) == {pair}


STROKED = '<path d="M 10 10 L 30 10 L 30 14 L 10 14 z" style="stroke: #fff; stroke-width: 2"/>'
LETTER = ("t", "text", "(a)", [10, 10, 20, 6])
TICK = ("tick", "ticklabel", "1", [28, 10, 6, 6])


def test_glyphs_of_another_text_never_stand_in(tmp_path):
    mine, tick = _glyph("t", 11, 11, "(a)"), _glyph("text_1", 29.5, 11, "1")
    assert _cleared(tmp_path, [mine, tick], LETTER, TICK)  # 两边都认得：没碰到
    # 自己量不了的文字（描边），框里恰好有一段刻度：不许拿刻度顶替
    inside = _glyph("text_2", 12, 11, "0")
    assert not _cleared(tmp_path, [_glyph("t", 0, 0, inner=STROKED), inside, tick], LETTER, TICK)
    assert not _cleared(tmp_path, [inside, tick], LETTER, TICK)
    # 一部分是字形、一部分是描边路径：墨迹不全
    mixed = _glyph(
        "t", 0, 0, inner='<use xlink:href="#g" x="0" transform="translate(11 11)"/>' + STROKED
    )
    assert not _cleared(tmp_path, [mixed, tick], LETTER, TICK)
    # 刻度自己描边，框里另有一段无名文字；或同样的原文有两段；或原文对不上
    halo = '<path d="M 28 10 L 33 10 L 33 14 L 28 14 z" style="stroke: #fff"/>'
    assert not _cleared(tmp_path, [mine, _glyph("text_1", 0, 0, inner=halo), _glyph("text_2", 29.5, 11, "1")], LETTER, TICK)  # fmt: skip
    assert not _cleared(tmp_path, [mine, tick, _glyph("text_2", 29.4, 11, "1")], LETTER, TICK)
    assert not _cleared(tmp_path, [mine, _glyph("text_1", 29.5, 11, "7")], LETTER, TICK)
    # 同一个编号出现两次
    assert not _cleared(tmp_path, [mine, _glyph("t", 25, 11, "(a)"), tick], LETTER, TICK)


def test_letters_that_really_hit_a_tick_are_nudged_clear_together(tmp_path):
    """真压到刻度：四个序号一起挪开一点，彼此仍对齐、不出图幅。没压着的一个像素都不动；挪不开的放回原处。"""
    hit = {"at": [-0.12, 0.98], "width": 85}
    fine, stuck = SPELLINGS["low"], {**hit, "ylabel": "intensity (a.u.)", "at": [-0.35, 0.50]}
    moved, still, back = _drive(tmp_path, "letters", [hit, fine, stuck])
    assert moved["before"] and not moved["after"] and moved["inside"]
    steps = {
        (round(b[0] - a[0], 1), round(b[1] - a[1], 1))
        for a, b in zip(moved["was"], moved["now"], strict=True)
    }
    assert len(moved["now"]) == 4 and len(steps) == 1, steps
    assert steps <= {(float(x), float(y)) for x, y in quicklayout.LETTER_STEPS_MM}
    assert not still["before"] and still["patches"] == []
    assert back["before"] and back["after"] == back["before"] and back["patches"] == []
