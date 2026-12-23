"""改一处文字的字体只影响这一处的公式：不写进程级 `rcParams["mathtext.*"]`。"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from tavotto.engine import pool, scriptadjust

ROOT = Path(__file__).resolve().parents[1]

# 同一张图在不同进程里画：热态、全新重放、撤销后换 dpi 要逐像素一致。只用 matplotlib 自带的字体。
CHILD = r"""
import io, json, sys
sys.path.insert(0, sys.argv[1])
import matplotlib
import numpy as np
matplotlib.use("Agg")
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
import manifest, mixedtext, overrides

mode, out_path = sys.argv[2], sys.argv[3]
# 脚本自己的设置：公式走 custom 集，指向一种字体
matplotlib.rcParams.update({"mathtext.fontset": "custom", "mathtext.rm": "DejaVu Sans",
                            "mathtext.it": "DejaVu Sans:italic", "font.family": "DejaVu Sans"})
RC = {k: v for k, v in matplotlib.rcParams.items() if k.startswith("mathtext.")}

def make():
    fig = Figure(figsize=(5, 3.5), dpi=100)
    FigureCanvasAgg(fig)
    ax = fig.add_axes([.2, .2, .7, .65])
    ax.set(xscale="log", xlim=(1, 100))
    texts = {
        "title": ax.set_title(r"title $\mathrm{abc}_{600}$", fontsize=16),
        "ylabel": ax.set_ylabel(r"OD$_{600}$ $\mathrm{abc}$", fontsize=16),
        # 脚本自带 custom、没被改字体，正文字体与别处改成的字体同名
        "note": ax.text(2, .5, r"note $\mathrm{abc}_2$", family="DejaVu Serif", fontsize=16),
    }
    mixedtext.arm()
    state = overrides.FigState(fig)
    manifest.instrument(state)
    return state, texts

def shot(state, dpi=100):
    buf = io.BytesIO()
    state.fig.savefig(buf, format="rgba", dpi=dpi)
    return buf.getvalue()

def alone(state, texts, name):
    # 只取这一段文字占的那块像素（连位置一起比），不受别处改动影响
    image = np.frombuffer(shot(state), np.uint8).reshape(350, 500, 4)
    box = texts[name].get_window_extent(state.fig.canvas.get_renderer())
    x0, x1 = int(box.x0), int(box.x1) + 2
    y0, y1 = 350 - int(box.y1) - 2, 350 - int(box.y0) + 1
    return (x0, x1, y0, y1, image[max(y0, 0):y1, max(x0, 0):x1].tobytes())

def apply(state, patches):
    warnings = overrides.apply(state, patches)
    assert not warnings, warnings

def font(gid, value):
    return {"gid": gid, "prop": "fontfamily", "value": value}

TITLE = font("axes_0.title", "DejaVu Serif")
YLABEL = font("axes_0.ylabel", "DejaVu Sans Mono")
TICKS = font("axes_0.xticks", "DejaVu Serif")
PICK = font("axes_0.title", {"primary": "DejaVu Serif", "fallback": "DejaVu Sans"})
ALL = [TITLE, YLABEL, TICKS]
result = {}
if mode == "cold":
    state, texts = make()
    apply(state, ALL)
    with open(out_path, "wb") as f:
        f.write(shot(state))
else:
    state, texts = make()
    base = {n: alone(state, texts, n) for n in texts}
    base_full, base_dpi = shot(state), shot(state, dpi=137)

    apply(state, [TICKS])
    result["ticks_leave_others"] = all(alone(state, texts, n) == base[n] for n in texts)

    apply(state, [TITLE])
    title_only = alone(state, texts, "title")
    result["title_changed"] = title_only != base["title"]
    result["title_leaves_others"] = all(alone(state, texts, n) == base[n] for n in ("ylabel", "note"))
    apply(state, [PICK])
    result["selection_leaves_others"] = all(
        alone(state, texts, n) == base[n] for n in ("ylabel", "note"))

    apply(state, [YLABEL])
    ylabel_only = alone(state, texts, "ylabel")

    apply(state, ALL)
    result["two_fonts_title"] = alone(state, texts, "title") == title_only
    result["two_fonts_ylabel"] = alone(state, texts, "ylabel") == ylabel_only
    result["note_untouched"] = alone(state, texts, "note") == base["note"]
    elements = {e["gid"]: e for e in manifest.build_manifest(state, "fig")["elements"]}
    result["math_faces"] = [elements[g].get("math_face") for g in
                            ("axes_0.title", "axes_0.ylabel", "axes_0.texts_0")]
    with open(out_path, "wb") as f:
        f.write(shot(state))

    apply(state, [])
    result["undo"] = shot(state) == base_full
    result["undo_other_dpi"] = shot(state, dpi=137) == base_dpi
    result["rc_untouched"] = RC == {
        k: v for k, v in matplotlib.rcParams.items() if k.startswith("mathtext.")}
print(json.dumps(result))
"""


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    try:
        worker = pool.find_worker_python()
    except pool.WorkerError:
        pytest.skip("no matplotlib worker")
    temp = tmp_path_factory.mktemp("math-font")

    def run(mode: str) -> tuple[dict, bytes]:
        out = temp / f"{mode}.rgba"
        proc = subprocess.run(
            [worker, "-c", CHILD, str(ROOT / "src/tavotto/engine"), mode, str(out)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={**os.environ, "MPLCONFIGDIR": str(temp / "mpl"), "TAVOTTO_NO_TELEMETRY": "1"},
            timeout=90,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout.strip().splitlines()[-1]), out.read_bytes()

    result, hot = run("hot")
    _, cold = run("cold")
    return result | {"hot_equals_cold": hot == cold}


def test_a_font_edit_leaves_other_formulas_alone(probe):
    assert probe["title_changed"]
    for key in ("ticks_leave_others", "title_leaves_others", "selection_leaves_others"):
        assert probe[key], key
    assert probe["note_untouched"]


def test_two_texts_keep_their_own_formula_fonts(probe):
    assert probe["two_fonts_title"] and probe["two_fonts_ylabel"]
    assert probe["math_faces"] == ["DejaVu Serif", "DejaVu Sans Mono", "DejaVu Sans"]


def test_undo_and_fresh_replay_match(probe):
    for key in ("undo", "undo_other_dpi", "rc_untouched", "hot_equals_cold"):
        assert probe[key], key


# matplotlib 私有接口缺失或换了形状：引擎与导出脚本都退回写 rcParams，照常改字体、画得出图
FALLBACK = r"""
import io, sys, types, warnings
sys.path.insert(0, sys.argv[1])
import matplotlib
matplotlib.use("Agg")
from matplotlib import _mathtext, mathtext, rcsetup
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

missing = sys.argv[2]
if missing == "UnicodeFonts":
    del _mathtext.UnicodeFonts
elif missing == "_validators":
    del rcsetup._validators
else:
    # 删掉它 matplotlib 自己就排不了公式；换成只读映射，模拟「形状不符」
    mathtext.MathTextParser._font_type_mapping = types.MappingProxyType(
        dict(mathtext.MathTextParser._font_type_mapping))
import manifest, overrides

def make():
    fig = Figure(figsize=(4, 3), dpi=72)
    FigureCanvasAgg(fig)
    ax = fig.add_axes([.2, .2, .7, .65])
    ax.set(xscale="log", xlim=(1, 100))
    return fig, ax, ax.set_title(r"T$_1$"), ax.set_ylabel(r"Y$_2$")

def draw(fig):
    fig.savefig(io.BytesIO(), format="png")

def check(texts, math_set):
    assert math_set == "custom"
    assert all(t.get_math_fontfamily() == "custom" for t in texts)
    assert "DejaVu Serif" in matplotlib.rcParams["mathtext.rm"]

fig, ax, title, ylabel = make()
state = overrides.FigState(fig)
manifest.instrument(state)
patches = [{"gid": g, "prop": "fontfamily", "value": "DejaVu Serif"}
           for g in ("axes_0.title", "axes_0.ylabel", "axes_0.xticks")]
assert not overrides.apply(state, patches)
draw(fig)
check([title, ylabel, *state.index["axes_0.xticks"].labels], overrides._mathtext_font_set("DejaVu Serif"))
manifest.build_manifest(state, "fig")
assert not overrides.apply(state, [])
draw(fig)

for part in ("rm", "it", "bf", "sf"):
    matplotlib.rcParams["mathtext." + part] = matplotlib.rcParamsDefault["mathtext." + part]
runtime = {}
exec(open(sys.argv[3], encoding="utf-8").read(), runtime)
fig, ax, title, ylabel = make()
runtime["_font_to"](title, ["DejaVu Serif"], "DejaVu Serif")
runtime["_font_pick"](ylabel, "DejaVu Serif", "DejaVu Sans")
draw(fig)
check([title, ylabel], runtime["_math_custom"]("DejaVu Serif"))
print("ok")
"""


@pytest.mark.parametrize("missing", ["UnicodeFonts", "_validators", "_font_type_mapping"])
def test_missing_private_hooks_fall_back_to_rcparams(tmp_path, missing):
    try:
        worker = pool.find_worker_python()
    except pool.WorkerError:
        pytest.skip("no matplotlib worker")
    runtime = tmp_path / "export_runtime.py"
    runtime.write_text(scriptadjust._needed("_font_to _font_pick _math_custom"), encoding="utf-8")
    proc = subprocess.run(
        [worker, "-c", FALLBACK, str(ROOT / "src/tavotto/engine"), missing, str(runtime)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "MPLCONFIGDIR": str(tmp_path / "mpl"), "TAVOTTO_NO_TELEMETRY": "1"},
        timeout=90,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip().endswith("ok")
