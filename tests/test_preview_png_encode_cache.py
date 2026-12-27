"""Tests for preview-only inline PNG encoding cache (`preview_hybrid.preview_png_encode_cache`)."""

from __future__ import annotations

import json
import os
import subprocess

import pytest

from tavotto.engine import pool

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENGINE_DIR = os.path.join(REPO, "src", "tavotto", "engine")


def _run_worker(script: str) -> dict:
    env = os.environ.copy()
    env["SOURCE_DATE_EPOCH"] = "0"
    proc = subprocess.run(
        [WORKER_PY, "-c", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_preview_png_encode_cache_byte_identical_and_skips_reencode():
    out = _run_worker(
        f"""
import io, json, sys, types
sys.path.insert(0, {ENGINE_DIR!r})
import matplotlib
matplotlib.use("Agg")
matplotlib.rcParams["svg.hashsalt"] = "png-cache-test"
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.backends import backend_svg
from PIL import Image as pil_image
import preview_hybrid as ph

# Pre-install wrapper and spy on the underlying encoder via _CachedSvgPngImage._materialize
with ph.preview_png_encode_cache():
    pass

orig_mat = ph._CachedSvgPngImage._materialize
mat_calls = [0]
def spy_mat(self):
    mat_calls[0] += 1
    return orig_mat(self)
ph._CachedSvgPngImage._materialize = spy_mat

def render_svg(fig, dpi=150, cached=False):
    buf = io.StringIO()
    if cached:
        with ph.preview_png_encode_cache():
            fig.savefig(buf, format="svg", dpi=dpi)
    else:
        fig.savefig(buf, format="svg", dpi=dpi)
    return buf.getvalue()

rng = np.random.default_rng(7)
cases = {{}}

# 1. imshow heatmap
fig1, ax1 = plt.subplots(figsize=(4, 3), dpi=150)
im1 = ax1.imshow(rng.normal(size=(260, 260)), cmap="viridis")
cases["imshow"] = fig1

# 2. hybrid rasterized scatter (non-contiguous flipped RGBA array)
fig2, ax2 = plt.subplots(figsize=(4, 3), dpi=150)
sc = ax2.scatter(rng.normal(size=3000), rng.normal(size=3000), c=rng.random(3000), s=3)
sc.set_rasterized(True)
cases["hybrid_scatter"] = fig2

# 3. figimage RGB uint8
fig3 = plt.figure(figsize=(4, 3), dpi=150)
fig3.figimage(rng.integers(0, 255, size=(220, 220, 3), dtype=np.uint8))
cases["figimage"] = fig3

results = {{}}
for name, fig in cases.items():
    ph._png_encode_cache.clear()
    ph._png_encode_cache_bytes = 0
    uncached1 = render_svg(fig, dpi=150, cached=False)
    uncached2 = render_svg(fig, dpi=150, cached=False)
    mat_calls[0] = 0
    miss = render_svg(fig, dpi=150, cached=True)
    calls_miss = mat_calls[0]
    mat_calls[0] = 0
    hit1 = render_svg(fig, dpi=150, cached=True)
    calls_hit1 = mat_calls[0]
    mat_calls[0] = 0
    hit2 = render_svg(fig, dpi=150, cached=True)
    calls_hit2 = mat_calls[0]
    dpi_uncached = render_svg(fig, dpi=200, cached=False)
    dpi_cached = render_svg(fig, dpi=200, cached=True)
    results[name] = {{
        "uncached_stable": uncached1 == uncached2,
        "miss_same": miss == uncached1,
        "hit1_same": hit1 == uncached1,
        "hit2_same": hit2 == uncached1,
        "calls_miss": calls_miss,
        "calls_hit1": calls_hit1,
        "calls_hit2": calls_hit2,
        "dpi_changed": dpi_uncached != uncached1,
        "dpi_same": dpi_cached == dpi_uncached,
    }}
    plt.close(fig)

# Outside preview_png_encode_cache() must pass straight through to PIL.Image.fromarray
outside_calls = [0]
orig_from = pil_image.fromarray
def count_from(*a, **kw):
    outside_calls[0] += 1
    return orig_from(*a, **kw)
fig4, ax4 = plt.subplots(figsize=(3, 2), dpi=150)
ax4.imshow(rng.normal(size=(200, 200)))
pil_image.fromarray = count_from
try:
    render_svg(fig4, dpi=150, cached=False)
finally:
    pil_image.fromarray = orig_from
    plt.close(fig4)

print(json.dumps({{"cases": results, "outside_calls": outside_calls[0]}}))
"""
    )
    assert out["outside_calls"] >= 1
    for name, c in out["cases"].items():
        assert c["uncached_stable"], (name, c)
        assert c["miss_same"], (name, c)
        assert c["hit1_same"], (name, c)
        assert c["hit2_same"], (name, c)
        assert c["calls_miss"] >= 1, (name, c)
        assert c["calls_hit1"] == 0, (name, c)
        assert c["calls_hit2"] == 0, (name, c)
        assert c["dpi_changed"] and c["dpi_same"], (name, c)


def test_preview_png_encode_cache_invalidation_bounds_and_gates():
    out = _run_worker(
        f"""
import io, json, sys, tempfile, types
from pathlib import Path
sys.path.insert(0, {ENGINE_DIR!r})
import numpy as np
from matplotlib.backends import backend_svg
from PIL import Image as pil_image
import preview_hybrid as ph

with ph.preview_png_encode_cache():
    pass

# 1. Single-pixel mutations across layouts (C-contig RGBA, flipped RGBA, RGB, 2D grayscale, F-order)
rng = np.random.default_rng(11)
base_rgba = rng.integers(0, 255, size=(120, 120, 4), dtype=np.uint8)
base_rgb = rng.integers(0, 255, size=(120, 120, 3), dtype=np.uint8)
base_gray = rng.integers(0, 255, size=(200, 200), dtype=np.uint8)

def encode_via_proxy(arr):
    buf = io.BytesIO()
    with ph.preview_png_encode_cache():
        backend_svg.Image.fromarray(arr).save(buf, format="png")
    return buf.getvalue()

def encode_direct(arr):
    buf = io.BytesIO()
    pil_image.fromarray(arr).save(buf, format="png")
    return buf.getvalue()

mutations = {{}}
for label, arr in [
    ("c_rgba", base_rgba.copy()),
    ("flip_rgba", base_rgba[::-1].copy()[::-1]),
    ("f_rgba", np.asfortranarray(base_rgba.copy())),
    ("rgb", base_rgb.copy()),
    ("gray_2d", base_gray.copy()),
]:
    ph._png_encode_cache.clear()
    ph._png_encode_cache_bytes = 0
    first = encode_via_proxy(arr)
    before_direct = encode_direct(arr)
    # Mutate first, middle, last pixels in place
    ok_all = first == before_direct
    for idx in [(0, 0), (arr.shape[0] // 2, arr.shape[1] // 2), (arr.shape[0] - 1, arr.shape[1] - 1)]:
        if arr.ndim == 3:
            arr[idx[0], idx[1], 0] ^= 0x55
        else:
            arr[idx[0], idx[1]] ^= 0x55
        got = encode_via_proxy(arr)
        exp = encode_direct(arr)
        ok_all = ok_all and (got == exp) and (got != first)
    mutations[label] = ok_all

# 2. Metadata collision check: identical raw bytes with different shape
raw = rng.integers(0, 255, size=200 * 200 * 4, dtype=np.uint8)
a1 = raw.reshape(200, 200, 4)
a2 = raw.reshape(100, 400, 4)
a3 = raw.reshape(400, 400)
ph._png_encode_cache.clear()
ph._png_encode_cache_bytes = 0
p1 = encode_via_proxy(a1)
p2 = encode_via_proxy(a2)
p3 = encode_via_proxy(a3)
no_collision = (p1 == encode_direct(a1)) and (p2 == encode_direct(a2)) and (p3 == encode_direct(a3)) and len({{p1, p2, p3}}) == 3

# 3. Entry cap bound
ph._png_encode_cache.clear()
ph._png_encode_cache_bytes = 0
cap = ph._PNG_ENCODE_CACHE_MAX_ENTRIES
peak = 0
for i in range(cap + 10):
    arr = np.full((100, 100, 4), i % 256, dtype=np.uint8)
    arr[0, 0, 1] = (i // 256) % 256
    encode_via_proxy(arr)
    peak = max(peak, len(ph._png_encode_cache))
entry_bounded = (peak == cap) and (len(ph._png_encode_cache) <= cap)

# 4. Oversized output not stored
old_max = ph._PNG_ENCODE_CACHE_MAX_BYTES
ph._png_encode_cache.clear()
ph._png_encode_cache_bytes = 0
ph._PNG_ENCODE_CACHE_MAX_BYTES = 16
try:
    encode_via_proxy(base_rgba)
    oversized_skipped = len(ph._png_encode_cache) == 0
finally:
    ph._PNG_ENCODE_CACHE_MAX_BYTES = old_max

# 5. Bypass on non-empty BytesIO, extra kwargs, file path, and runtime monkeypatch
ph._png_encode_cache.clear()
ph._png_encode_cache_bytes = 0
non_empty = io.BytesIO(b"HDR")
non_empty.seek(0, io.SEEK_END)
with ph.preview_png_encode_cache():
    backend_svg.Image.fromarray(base_rgba).save(non_empty, format="png")
non_empty_ok = non_empty.getvalue().startswith(b"HDR") and len(ph._png_encode_cache) == 0

with tempfile.TemporaryDirectory() as tmp:
    target = Path(tmp) / "bypass.png"
    with ph.preview_png_encode_cache():
        backend_svg.Image.fromarray(base_rgba).save(str(target), format="png")
    file_bypass_ok = target.stat().st_size > 0 and len(ph._png_encode_cache) == 0

kw_buf = io.BytesIO()
with ph.preview_png_encode_cache():
    backend_svg.Image.fromarray(base_rgba).save(kw_buf, format="png", compress_level=1)
kw_bypass_ok = len(kw_buf.getvalue()) > 0 and len(ph._png_encode_cache) == 0

# Runtime monkeypatch on PIL.Image.fromarray must bypass cache
encode_via_proxy(base_rgba)  # populate cache
mp_calls = [0]
orig_fa = pil_image.fromarray
def patched_fa(obj, *a, **kw):
    mp_calls[0] += 1
    return orig_fa(obj, *a, **kw)
pil_image.fromarray = patched_fa
try:
    encode_via_proxy(base_rgba)
finally:
    pil_image.fromarray = orig_fa
monkeypatch_bypass_ok = mp_calls[0] == 1

# 6. Signature gate rejects mismatched module or draw_image
fake_mod = types.SimpleNamespace(Image=object(), RendererSVG=types.SimpleNamespace(draw_image=lambda: None))
gate_rejects = ph._wrap_svg_image_module(fake_mod, pil_image) is None

print(json.dumps({{
    "mutations": mutations,
    "no_collision": no_collision,
    "entry_bounded": entry_bounded,
    "oversized_skipped": oversized_skipped,
    "non_empty_ok": non_empty_ok,
    "file_bypass_ok": file_bypass_ok,
    "kw_bypass_ok": kw_bypass_ok,
    "monkeypatch_bypass_ok": monkeypatch_bypass_ok,
    "gate_rejects": gate_rejects,
}}))
"""
    )
    assert all(out["mutations"].values()), out["mutations"]
    assert out["no_collision"]
    assert out["entry_bounded"]
    assert out["oversized_skipped"]
    assert out["non_empty_ok"]
    assert out["file_bypass_ok"]
    assert out["kw_bypass_ok"]
    assert out["monkeypatch_bypass_ok"]
    assert out["gate_rejects"]
