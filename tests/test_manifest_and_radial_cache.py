"""PR 3 缓存与索引优化回归测试：manifest 字体缓存、overrides pin 查表、RadialText 字体度量缓存。

核心不变量：
1. 开启单次 `_measure_manifest()` 字体缓存后，manifest JSON 与未开启缓存逐字节一致，
   且同一图内的 `_find_fonts_by_props` / `font_file_key` 重复调用显著收敛；
2. 缓存绝不跨渲染泄漏，字体属性修改、rcParams 族链原地改写、fontManager 重载/addfont、
   跨线程调用及磁盘字体文件原地替换都能立即失效、绝不返回旧字体；
3. `RadialText._get_layout()` 缓存 `(ascender, descender, units_per_EM)` 与无缓存路径的 SVG
   输出逐字节一致，并在字体属性/rcParams/fontManager/monkeypatch 变化时立即失效；
4. `overrides.apply()` 的 `_text_pins` 报错查表保留 `state.index` 首次出现的 gid 与 `"patch"` 兜底；
5. `tavotto.engine.chartsectors` 顶层导入不引入 `matplotlib`（守住 Flask 侧纯标准库边界）。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tavotto.engine import pool

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
ENGINE = SRC / "tavotto" / "engine"


def _worker_python() -> str:
    try:
        return pool.find_worker_python()
    except pool.WorkerError:
        pytest.skip("找不到装有 matplotlib 的 worker 解释器")


def _run_worker(code: str, *args: str, use_package_path: bool = False) -> dict:
    worker = _worker_python()
    pythonpath = str(SRC) if use_package_path else str(ENGINE)
    env = {
        **os.environ,
        "PYTHONPATH": pythonpath,
        "TAVOTTO_NO_TELEMETRY": "1",
    }
    proc = subprocess.run(
        [worker, "-c", code, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=90,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_measure_manifest_caches_font_lookups_and_matches_uncached_byte_for_byte():
    code = r"""
import inspect
import json
from unittest.mock import patch
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib import font_manager
import manifest, overrides

chain = overrides._family_chain("DejaVu Sans")
fig, axes = plt.subplots(2, 2, figsize=(8, 6), dpi=100)
rng = np.random.default_rng(7)
for i, ax in enumerate(axes.flat):
    x = np.linspace(0, 10, 20)
    ax.plot(x, np.sin(x + i), label=f"S{i}")
    ax.set_title(f"Panel ({i}) $\\alpha$", fontfamily=chain, fontweight="bold" if i % 2 else "normal")
    ax.set_xlabel("Time (s)", fontfamily=chain, fontstyle="italic" if i == 1 else "normal")
    ax.set_ylabel("Value", fontfamily=chain)
    ax.set_xticks(np.linspace(0, 10, 9))
    ax.set_yticks(np.linspace(-1, 1, 7))
    for t in ax.get_xticklabels() + ax.get_yticklabels():
        t.set_fontfamily(chain)
    if i == 0:
        im = ax.pcolormesh(rng.random((6, 6)))
        fig.colorbar(im, ax=ax)
    ax.legend(fontsize=7)

state = overrides.FigState(fig)
manifest.instrument(state)
# 预热一次布局与全局字体元数据缓存，让对比只测测量本身
manifest.build_manifest(state, "eq")
renderer = fig.canvas.get_renderer()

def run_measured(disable_cache: bool):
    orig_find = font_manager.FontManager._find_fonts_by_props
    orig_key = manifest.font_file_key
    counts = {"find": 0, "find_from_resolved": 0, "file_key": 0}

    def counted_find(self, prop, *args, **kwargs):
        counts["find"] += 1
        caller = inspect.currentframe().f_back
        if caller is not None and caller.f_code is manifest._resolved_font_paths.__code__:
            counts["find_from_resolved"] += 1
        return orig_find(self, prop, *args, **kwargs)

    def counted_key(*args, **kwargs):
        counts["file_key"] += 1
        return orig_key(*args, **kwargs)

    fn = manifest._measure_manifest.__wrapped__ if disable_cache else manifest._measure_manifest
    with (
        patch.object(font_manager.FontManager, "_find_fonts_by_props", counted_find),
        patch.object(manifest, "font_file_key", counted_key),
        manifest.ticklabel_memo(),
    ):
        data = fn(state, "eq", lambda _r: None, fig, renderer)
    return json.dumps(data, sort_keys=True, ensure_ascii=False), counts

cached_json, cached_counts = run_measured(disable_cache=False)
uncached_json, uncached_counts = run_measured(disable_cache=True)
print(json.dumps({
    "equal": cached_json == uncached_json,
    "cached": cached_counts,
    "uncached": uncached_counts,
    "cache_reset": manifest._MEASURE_FONT_CACHE.get() is None,
}))
"""
    res = _run_worker(code)
    assert res["equal"] is True
    assert res["cache_reset"] is True
    # 未缓存时每个文字元素都会经 _resolved_font_paths 重复查 3 次，开启缓存后收敛到极少数唯一属性组合。
    # 注意 matplotlib 3.11+ 的 Text._get_layout 本身会在 get_window_extent/text_block 阶段直接调用
    # _find_fonts_by_props（走外层 preview_font_paths），因此总次数受 matplotlib 版本影响，
    # 这里分别断言 _resolved_font_paths 来源的 10×+ 缩减与总调用次数的绝对下降。
    assert res["uncached"]["find_from_resolved"] >= 200
    assert res["cached"]["find_from_resolved"] <= 15
    assert res["cached"]["find_from_resolved"] * 10 < res["uncached"]["find_from_resolved"]
    assert res["cached"]["find"] <= res["uncached"]["find"] - 150
    assert res["cached"]["file_key"] < res["uncached"]["file_key"]


def test_measure_font_cache_isolates_across_renders_and_invalidates_on_changes(tmp_path):
    code = r"""
import json, shutil, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
import matplotlib as mpl
mpl.use("Agg")
from matplotlib import font_manager as fm
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
import manifest, overrides

root = Path(sys.argv[1])
sans_path = str(fm.findfont(fm.FontProperties(family=["DejaVu Sans"])))
serif_path = str(fm.findfont(fm.FontProperties(family=["DejaVu Serif"])))
out = {}

# 1. 异常退出后缓存必须归零，绝不泄漏到下次渲染
try:
    with manifest._measure_font_cache():
        manifest._resolved_font_paths(["DejaVu Sans"])
        raise RuntimeError("boom")
except RuntimeError:
    pass
out["cleared_after_error"] = manifest._MEASURE_FONT_CACHE.get() is None

# 2. 单次缓存内：属性原地改动 / rcParams 原地改写 / addfont / 线程隔离
orig_find = fm.FontManager._find_fonts_by_props
calls = [0]
def counted_find(self, prop, *args, **kwargs):
    calls[0] += 1
    return orig_find(self, prop, *args, **kwargs)

with patch.object(fm.FontManager, "_find_fonts_by_props", counted_find):
    with manifest._measure_font_cache():
        prop = fm.FontProperties(family=["sans-serif"])
        mpl.rcParams["font.sans-serif"] = ["DejaVu Sans"]
        p1 = manifest._resolved_font_paths(["sans-serif"], None, prop)
        c_after_first = calls[0]
        p2 = manifest._resolved_font_paths(["sans-serif"], None, prop)
        out["hit_same_prop"] = (p1 == p2) and (calls[0] == c_after_first)

        # 原地修改 weight，不能命中 Regular
        prop.set_weight("bold")
        p_bold = manifest._resolved_font_paths(["sans-serif"], None, prop)
        out["invalidated_on_weight"] = (p_bold != p1) and (calls[0] > c_after_first)

        # 原地修改 rcParams["font.sans-serif"]，必须立刻失效并切到 DejaVu Serif
        prop.set_weight("normal")
        c_before_rc = calls[0]
        mpl.rcParams["font.sans-serif"][:] = ["DejaVu Serif"]
        p_serif = manifest._resolved_font_paths(["sans-serif"], None, prop)
        out["invalidated_on_rcparams"] = (p_serif[0][0] == serif_path) and (calls[0] > c_before_rc)

        # addfont 改变 fontManager 注册表长度，必须立刻失效
        c_before_add = calls[0]
        fm.fontManager.addfont(sans_path)
        manifest._resolved_font_paths(["sans-serif"], None, prop)
        out["invalidated_on_addfont"] = calls[0] > c_before_add

        # 其他线程看不到当前线程的 ContextVar 缓存
        with ThreadPoolExecutor(max_workers=1) as pool:
            other_cache = pool.submit(manifest._MEASURE_FONT_CACHE.get).result(timeout=5)
        out["thread_isolated"] = other_cache is None

# 3. 两次 _measure_font_cache() 之间原地替换 fname 锁定的字体文件，不能返回旧 sha256 或旧字形脸
copy_font = root / "mutable.ttf"
shutil.copyfile(sans_path, copy_font)
with manifest._measure_font_cache():
    s1 = manifest.face_sources("Hello", ["DejaVu Sans"], str(copy_font))
sha1 = s1["face_src"]["sha256"]
fam1 = s1["face_src"]["family"]

# 原地覆盖为不同字节（DejaVu Serif），退出上次作用域后缓存已清空，新作用域必须读出新 sha256 与新族名
shutil.copyfile(serif_path, copy_font)
with manifest._measure_font_cache():
    s2 = manifest.face_sources("Hello", ["DejaVu Sans"], str(copy_font))
sha2 = s2["face_src"]["sha256"]
fam2 = s2["face_src"]["family"]
out["file_replaced_fresh_sha"] = (sha1 != sha2) and (fam1 != fam2)

print(json.dumps(out))
"""
    res = _run_worker(code, str(tmp_path))
    assert res["cleared_after_error"] is True
    assert res["hit_same_prop"] is True
    assert res["invalidated_on_weight"] is True
    assert res["invalidated_on_rcparams"] is True
    assert res["invalidated_on_addfont"] is True
    assert res["thread_isolated"] is True
    assert res["file_replaced_fresh_sha"] is True


def test_radial_text_cache_reuses_metrics_and_invalidates_on_font_changes():
    code = r"""
import io, json
from unittest.mock import patch
import matplotlib as mpl
mpl.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager as fm
from tavotto.engine import chartsectors

n_outer = 24
series = {
    "x": "cat",
    "y": "val",
    "pie": {
        "radius": 0.9,
        "start_angle": 90,
        "clockwise": True,
        "subcategories": ["sub"],
        "colors": ["#4e79a7", "#f28e2b", "#e15759", "#76b7b2"],
        "sibling_lightness": [12],
        "ring_labels": [
            {"content": "category", "decimals": 1, "fontsize": 9, "bold": True, "fontfamily": "DejaVu Sans"},
            {"content": "category_value", "decimals": 1, "fontsize": 7, "bold": False, "fontfamily": "DejaVu Sans"},
        ],
    },
}
columns = {
    "cat": [f"G{i // 6}" for i in range(n_outer)],
    "sub": [f"S{i}" for i in range(n_outer)],
    "val": [float((i % 5) + 1) for i in range(n_outer)],
}

def render_svg():
    fig, ax = plt.subplots(figsize=(5, 5), dpi=100)
    _, labels, _ = chartsectors.add(ax, series, columns, 1.0)
    buf = io.BytesIO()
    with mpl.rc_context({"svg.hashsalt": "radial-cache-test", "svg.fonttype": "path"}):
        fig.savefig(buf, format="svg", metadata={"Date": None, "Creator": None})
    svg = buf.getvalue()
    plt.close(fig)
    return svg, labels

def uncached_metrics(prop, font_manager, _mpl):
    font = font_manager.get_font(font_manager.findfont(prop))
    return font.ascender, font.descender, font.units_per_EM

svg_cached, _ = render_svg()
with patch.object(chartsectors, "_radial_font_metrics", uncached_metrics):
    svg_uncached, _ = render_svg()

# 统计 _radial_font_metrics 实际调用 findfont 的次数与各种失效路径
chartsectors._RADIAL_FONT_CACHE = None
orig_findfont = fm.findfont
calls = [0]
def counted_findfont(prop, *args, **kwargs):
    calls[0] += 1
    return orig_findfont(prop, *args, **kwargs)

with patch.object(fm, "findfont", counted_findfont):
    mpl.rcParams["font.sans-serif"] = ["DejaVu Sans"]
    p_sans = fm.FontProperties(family=["sans-serif"], size=8)
    m1 = chartsectors._radial_font_metrics(p_sans, fm, mpl)
    c1 = calls[0]
    m2 = chartsectors._radial_font_metrics(p_sans.copy(), fm, mpl)
    hit_reuse = (m1 == m2) and (calls[0] == c1)

    # 改动字重 -> 必须重新查找
    p_bold = fm.FontProperties(family=["sans-serif"], size=8, weight="bold")
    chartsectors._radial_font_metrics(p_bold, fm, mpl)
    invalidated_weight = calls[0] > c1

    # 原地改 rcParams["font.sans-serif"] -> 必须失效并取新字体度量
    c_rc = calls[0]
    mpl.rcParams["font.sans-serif"][:] = ["DejaVu Serif"]
    m_serif = chartsectors._radial_font_metrics(p_sans, fm, mpl)
    serif_font = fm.get_font(orig_findfont(fm.FontProperties(family=["DejaVu Serif"])))
    expected_serif = (serif_font.ascender, serif_font.descender, serif_font.units_per_EM)
    invalidated_rc = (calls[0] > c_rc) and (m_serif == expected_serif)

    # fontManager.addfont -> 必须失效
    c_add = calls[0]
    fm.fontManager.addfont(orig_findfont(fm.FontProperties(family=["DejaVu Sans"])))
    chartsectors._radial_font_metrics(p_sans, fm, mpl)
    invalidated_addfont = calls[0] > c_add

    # 替换整个 fontManager 实例 -> 必须失效
    c_reload = calls[0]
    old_fm = fm.fontManager
    try:
        fm.fontManager = fm.FontManager()
        chartsectors._radial_font_metrics(p_sans, fm, mpl)
        invalidated_reload = calls[0] > c_reload
    finally:
        fm.fontManager = old_fm

    # fname 锁定文件路径绕过缓存，每次直查
    fname = orig_findfont(fm.FontProperties(family=["DejaVu Sans"]))
    p_file = fm.FontProperties(fname=fname)
    c_file0 = calls[0]
    chartsectors._radial_font_metrics(p_file, fm, mpl)
    c_file1 = calls[0]
    chartsectors._radial_font_metrics(p_file, fm, mpl)
    bypass_file = (c_file1 == c_file0 + 1) and (calls[0] == c_file1 + 1)

print(json.dumps({
    "svg_equal": svg_cached == svg_uncached,
    "hit_reuse": hit_reuse,
    "invalidated_weight": invalidated_weight,
    "invalidated_rc": invalidated_rc,
    "invalidated_addfont": invalidated_addfont,
    "invalidated_reload": invalidated_reload,
    "bypass_file": bypass_file,
}))
"""
    res = _run_worker(code, use_package_path=True)
    assert res["svg_equal"] is True
    assert res["hit_reuse"] is True
    assert res["invalidated_weight"] is True
    assert res["invalidated_rc"] is True
    assert res["invalidated_addfont"] is True
    assert res["invalidated_reload"] is True
    assert res["bypass_file"] is True


def test_overrides_apply_pinned_patch_size_error_reports_first_matching_gid():
    code = r"""
import json
from unittest.mock import patch
import matplotlib
matplotlib.use("Agg")
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.patches import Rectangle
import manifest, overrides

fig = Figure(figsize=(4, 3), dpi=100)
FigureCanvasAgg(fig)
ax = fig.subplots()
r1 = Rectangle((0.1, 0.1), 0.2, 0.2)
r2 = Rectangle((0.5, 0.5), 0.2, 0.2)
ax.add_patch(r1)
ax.add_patch(r2)
state = overrides.FigState(fig)
manifest.instrument(state)

# r1 在 state.index 里挂两个别名，验证报错保留先登记的 gid；r2 不在 state.index 里，验证兜底 "patch"
state.index.clear()
state.index["axes_0.patch_first"] = r1
state.index["axes_0.patch_alias"] = r1

r1._mm_size_frac = (0.2, 0.2)
r2._mm_size_frac = (0.2, 0.2)
overrides._text_pins(fig)[r1] = ((0.1, 0.1), None)
overrides._text_pins(fig)[r2] = ((0.5, 0.5), None)

def fake_place(artist, _pos):
    artist._mm_size_error = "bad bounds"

with patch.object(overrides, "_place_patch", fake_place):
    warnings = overrides.apply(state, [])

print(json.dumps({"warnings": warnings}))
"""
    res = _run_worker(code)
    assert res["warnings"] == [
        "应用失败 axes_0.patch_first.size_frac: bad bounds",
        "应用失败 patch.size_frac: bad bounds",
    ]


def test_chartsectors_import_keeps_matplotlib_lazy():
    env = {**os.environ, "PYTHONPATH": str(SRC), "TAVOTTO_NO_TELEMETRY": "1"}
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; import tavotto.engine.chartsectors; print('matplotlib' in sys.modules)",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "False"
