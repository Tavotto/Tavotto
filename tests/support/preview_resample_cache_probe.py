"""在 **worker 解释器**里跑的探针：预览 SVG 那一遍的重采样缓存（`preview_hybrid.preview_resample_cache`）。

`tests/` 跑在 Flask 的 .venv 里、import 不动 matplotlib；这里在 worker 那一侧如实报事实，
判定归 `tests/test_preview_resample_cache.py`。退出码恒为 0（除非探针自己崩了）。

「预览没变旧」的尺子是**同一时刻、同一张 figure 不开缓存再画一遍**，逐字节比 SVG
（`svg.hashsalt` 钉住，否则 clip-path id 每次都不一样）。每个改动还要证明它真的改变了
画面——改了个不影响像素的属性，「开缓存与不开相同」就恒等成立。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sys

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(_REPO, "src", "tavotto", "engine"))

import matplotlib  # noqa: E402

matplotlib.use("Agg")
matplotlib.rcParams["svg.hashsalt"] = "tavotto-probe"
import matplotlib.image as mimage  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

import preview_hybrid as ph  # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

DPI = 100


class _CountingImage:
    """数**真正干活的** C 重采样 `_image.resample`：缓存装在 `_resample` 上，数它自己等于数缓存。"""

    def __init__(self, real):
        self._real = real
        self.calls = 0

    def resample(self, *a, **k):
        self.calls += 1
        return self._real.resample(*a, **k)

    def __getattr__(self, name):
        return getattr(self._real, name)


COUNTER = _CountingImage(mimage._image)
mimage._image = COUNTER


def _svg(fig, *, cached, dpi=DPI):
    buf = io.BytesIO()
    COUNTER.calls = 0
    if cached:
        with ph.preview_resample_cache():
            fig.savefig(buf, format="svg", dpi=dpi)
    else:
        fig.savefig(buf, format="svg", dpi=dpi)
    return re.sub(rb"<dc:date>.*?</dc:date>", b"", buf.getvalue()), COUNTER.calls


def _rng():
    return np.random.default_rng(0)


# ---- 基础图：各走 `_make_image` 的一条分支 -------------------------------------------------


def rgb_uint8():
    f, ax = plt.subplots(figsize=(4, 3))
    im = ax.imshow(_rng().integers(0, 255, (700, 900, 3), dtype=np.uint8), interpolation="lanczos")
    return f, im


def scalar_masked():
    f, ax = plt.subplots(figsize=(4, 3))
    a = _rng().random((700, 900))
    a = np.ma.masked_where(a > 0.95, a)
    im = ax.imshow(a, cmap="viridis", interpolation="lanczos")
    return f, im


def alpha_array():
    f, ax = plt.subplots(figsize=(4, 3))
    a = _rng().random((700, 900))
    im = ax.imshow(a, alpha=np.linspace(0.2, 1, a.size).reshape(a.shape), interpolation="bicubic")
    return f, im


def origin_lower_nearest():
    f, ax = plt.subplots(figsize=(4, 3))
    im = ax.imshow(_rng().random((700, 900)), origin="lower", interpolation="nearest")
    return f, im


def auto_interp():
    f, ax = plt.subplots(figsize=(4, 3))
    im = ax.imshow(_rng().random((1400, 1800)))
    return f, im


def rgba_stage():
    f, ax = plt.subplots(figsize=(4, 3))
    im = ax.imshow(_rng().random((700, 900)), interpolation="lanczos", interpolation_stage="rgba")
    return f, im


def data_stage():
    # 标量数据在 data 阶段重采样：进 `_resample` 的是 MaskedArray，另有一次 mask 的重采样，
    # 调用方会就地改那次的返回值（`out_alpha[out_mask] = 1`）
    # 遮一整块而不是随机散点：lanczos 会把 mask 的 NaN 扩散到核覆盖的每个输出像素，散点 mask
    # 让整张图全透明，改什么都「看不出变化」
    f, ax = plt.subplots(figsize=(4, 3))
    a = np.ma.array(_rng().random((700, 900)))
    a[100:250, 200:450] = np.ma.masked
    im = ax.imshow(a, cmap="viridis", interpolation="lanczos", interpolation_stage="data")
    return f, im


def figimage():
    f = plt.figure(figsize=(4, 3))
    im = f.figimage(_rng().random((600, 800)), cmap="magma", resize=False)
    return f, im


BASES = {
    "rgb_uint8": rgb_uint8,
    "scalar_masked": scalar_masked,
    "alpha_array": alpha_array,
    "origin_lower_nearest": origin_lower_nearest,
    "auto_interp": auto_interp,
    "rgba_stage": rgba_stage,
    "data_stage": data_stage,
    "figimage": figimage,
}


# ---- 改动：缓存键的每一维各一条（漏一维 = 那一条变旧） ------------------------------------


def _inplace_data(f, im):
    a = im.get_array()
    a[100:400, 100:500] = 0.0
    im.set_data(a)


def _position(f, im):
    im.axes.set_position([0.3, 0.3, 0.4, 0.4])


def _subpixel_shift(f, im):
    # 只动变换里的平移：输出尺寸不变（图整个在轴内），重采样的相位变了
    left, right, bottom, top = im.get_extent()
    im.set_extent((left + 0.37, right + 0.37, bottom, top))


def _roomy(f, im):
    # 给 `subpixel_shift` 留边：轴比图宽，平移不改变裁剪后的输出尺寸
    im.axes.set_xlim(-100, 1000)
    im.axes.set_ylim(800, -100)


MUTATIONS = {
    "cmap": lambda f, im: im.set_cmap("plasma"),
    "clim": lambda f, im: im.set_clim(0.2, 0.6),
    "alpha_scalar": lambda f, im: im.set_alpha(0.4),
    "alpha_array": lambda f, im: im.set_alpha(
        np.linspace(1, 0.1, im.get_array().size).reshape(im.get_array().shape)
    ),
    "interpolation": lambda f, im: im.set_interpolation("bicubic"),
    # 3.8 默认就是 data、3.10 起默认 auto（缩小时落到 rgba）：换成与当前不同的那一个
    "interpolation_stage": lambda f, im: im.set_interpolation_stage(
        "rgba"
        if getattr(im, "get_interpolation_stage", lambda: im._interpolation_stage)() == "data"
        else "data"
    ),
    "resample": lambda f, im: im.set_resample(False),
    "filternorm": lambda f, im: im.set_filternorm(False),
    "filterrad": lambda f, im: im.set_filterrad(1.0),
    "origin": lambda f, im: setattr(im, "origin", "lower"),
    "extent": lambda f, im: im.set_extent((0, 450, 0, 700)),
    "axes_position": _position,
    "subpixel_shift": _subpixel_shift,
    "data_inplace": _inplace_data,
    "mask": lambda f, im: im.set_data(np.ma.masked_where(im.get_array() > 0.5, im.get_array())),
}
#: 每个改动在两张底图上各做一次（rgba 阶段 / data 阶段各走 `_make_image` 的一半）；
#: 两张都得「与不开缓存相同」，至少一张得「真的改变了画面」
MUTATION_BASES = ("scalar_masked", "data_stage")
#: 改动之前先摆好的场景（不算改动本身）
MUTATION_PREP = {"subpixel_shift": _roomy}


def _base_case(name):
    f, im = BASES[name]()
    off1, calls_off = _svg(f, cached=False)
    on_miss, calls_miss = _svg(f, cached=True)
    on_hit, calls_hit = _svg(f, cached=True)
    # 第二次命中：命中时若直接交出缓存里那份，调用方就地一改，这一遍就是脏的
    on_hit2, _ = _svg(f, cached=True)
    off2, calls_off2 = _svg(f, cached=False)
    # 换 dpi：输出尺寸 / 变换都变了
    dpi_on, _ = _svg(f, cached=True, dpi=150)
    dpi_off, _ = _svg(f, cached=False, dpi=150)
    plt.close(f)
    return {
        "calls_uncached": calls_off,
        "calls_miss": calls_miss,
        "calls_hit": calls_hit,
        "calls_uncached_after": calls_off2,
        "miss_same_as_uncached": on_miss == off1,
        "hit_same_as_uncached": on_hit == off1,
        "hit2_same_as_uncached": on_hit2 == off1,
        "uncached_stable": off1 == off2,
        "dpi_same_as_uncached": dpi_on == dpi_off,
        "dpi_changed_picture": dpi_on != on_hit,
    }


def _mutation_case(name):
    out = {}
    for base in MUTATION_BASES:
        f, im = BASES[base]()
        if name in MUTATION_PREP:
            MUTATION_PREP[name](f, im)
        before, _ = _svg(f, cached=True)  # 暖缓存：改动之前那一版已经在缓存里
        MUTATIONS[name](f, im)
        after_on, _ = _svg(f, cached=True)
        after_off, _ = _svg(f, cached=False)
        plt.close(f)
        out[base] = {
            "same_as_uncached": after_on == after_off,
            "changed_picture": after_off != before,
        }
    return out


# ---- 直接调 `_resample`：matplotlib 自己从不传的实参（`alpha=`）也得在键里 -----------------


def _direct():
    """缓存的是一个函数，契约就按函数的实参逐维验：每一维单独扰动一次，开缓存与原函数逐元素相同。"""
    from matplotlib.transforms import Affine2D

    wrapped = mimage._resample
    original = wrapped.__wrapped__
    f, ax = plt.subplots()
    im = ax.imshow(np.zeros((2, 2)), interpolation="lanczos")
    rng = _rng()
    data = rng.random((600, 700)).astype(np.float32)
    base = {
        "data": data,
        "out_shape": (200, 230),
        "transform": Affine2D().scale(230 / 700, 200 / 600),
        "kwargs": {},
    }

    def bump(a):
        b = a.copy()
        b[300, 350] += 0.5
        return b

    masked = np.ma.masked_where(data > 0.9, data)
    perturb = {
        "data": lambda c: {**c, "data": bump(c["data"])},
        "dtype": lambda c: {**c, "data": c["data"].astype(np.float64)},
        "mask": lambda c: {**c, "data": np.ma.masked_where(data > 0.5, data)},
        "out_shape": lambda c: {**c, "out_shape": (201, 230)},
        "transform": lambda c: {**c, "transform": c["transform"] + Affine2D().translate(0.37, 0)},
        "alpha_kw": lambda c: {**c, "kwargs": {"alpha": 0.5}},
        "resample_kw": lambda c: {**c, "kwargs": {"resample": False}},
    }
    knobs = {
        "interpolation": (
            lambda: im.set_interpolation("bicubic"),
            lambda: im.set_interpolation("lanczos"),
        ),
        "filternorm": (lambda: im.set_filternorm(False), lambda: im.set_filternorm(True)),
        "filterrad": (lambda: im.set_filterrad(1.0), lambda: im.set_filterrad(4.0)),
        "resample_getter": (lambda: im.set_resample(False), lambda: im.set_resample(None)),
        "origin": (lambda: setattr(im, "origin", "lower"), lambda: setattr(im, "origin", "upper")),
    }
    # 3.11 起 `_resample` 只在 nearest 时按 origin 翻数据，且只在输出像素正好落在两个输入像素的
    # 分界上时结果才不同：整 2 倍缩小让每个输出像素都落在分界上
    nearest = {
        "origin_nearest": (
            lambda: setattr(im, "origin", "lower"),
            lambda: setattr(im, "origin", "upper"),
        ),
    }

    def run(fn, c):
        return fn(im, c["data"], c["out_shape"], c["transform"], **c["kwargs"])

    def same(a, b):
        return a.shape == b.shape and a.dtype == b.dtype and np.array_equal(a, b, equal_nan=True)

    out = {}
    for start in ("plain", "masked"):
        start_case = dict(base) if start == "plain" else {**base, "data": masked}
        for name, fn in perturb.items():
            with ph.preview_resample_cache():
                before = run(wrapped, start_case)  # 暖缓存
                changed_case = fn(start_case)
                cached = run(wrapped, changed_case)
            truth = run(original, changed_case)
            out[f"{start}:{name}"] = {
                "same": same(cached, truth),
                "changed": not same(truth, before),
            }
        for name, (set_, reset) in knobs.items():
            with ph.preview_resample_cache():
                before = run(wrapped, start_case)
                set_()
                cached = run(wrapped, start_case)
            truth = run(original, start_case)
            reset()
            out[f"{start}:{name}"] = {
                "same": same(cached, truth),
                "changed": not same(truth, before),
            }
        im.set_interpolation("nearest")
        on_edges = {**start_case, "out_shape": (300, 350), "transform": Affine2D().scale(0.5)}
        for name, (set_, reset) in nearest.items():
            with ph.preview_resample_cache():
                before = run(wrapped, on_edges)
                set_()
                cached = run(wrapped, on_edges)
            truth = run(original, on_edges)
            reset()
            out[f"{start}:{name}"] = {
                "same": same(cached, truth),
                "changed": not same(truth, before),
            }
        im.set_interpolation("lanczos")
    plt.close(f)
    return out


def _gate():
    def reads_something_new(image_obj, data, out_shape, transform, *, resample=None, alpha=1):
        return image_obj.get_brand_new_knob()

    real = mimage._resample
    return {
        "installed": getattr(real, "__wrapped__", None) is not None,
        "real_resample_recognised": ph._wrap_resample(getattr(real, "__wrapped__", real))
        is not None,
        "unknown_read_rejected": ph._wrap_resample(reads_something_new) is None,
        "not_a_function_rejected": ph._wrap_resample(None) is None,
    }


def _store_gate():
    """超过上限的输出不进缓存，**也不先拷一份**（Codex #530：先拷再判 = 多分配一份任意大的内存）。

    走完整的包装路径（未命中 → 原函数 → 写缓存）：拷贝发生在哪一层是实现细节，判据只问「这次调用拷了几份」。
    数的是 `copy()` 的调用次数——tracemalloc 看不见 numpy 的数据缓冲区（第一版拿它量，两边峰值都是几百字节）。
    """
    from matplotlib.transforms import Affine2D

    class _Spy(np.ndarray):
        copies = 0

        def copy(self, *a, **k):
            _Spy.copies += 1
            return super().copy(*a, **k)

    real = mimage._resample.__wrapped__

    def spying_resample(image_obj, data, out_shape, transform, *, resample=None, alpha=1):
        return real(image_obj, data, out_shape, transform, resample=resample, alpha=alpha).view(
            _Spy
        )

    f, ax = plt.subplots()
    im = ax.imshow(np.zeros((2, 2)), interpolation="lanczos")
    # 独有的一份数据：同一份数据与尺寸在 `_direct()` 里已经进过缓存，命中了就走不到写入那一步
    data = np.random.default_rng(530).random((610, 700)).astype(np.float32)
    old_names, old_max = ph._RESAMPLE_KNOWN_NAMES, ph._RESAMPLE_CACHE_MAX_BYTES
    ph._RESAMPLE_KNOWN_NAMES = old_names | set(spying_resample.__code__.co_names)
    try:
        wrapped = ph._wrap_resample(spying_resample)

        def call(out_shape):
            _Spy.copies = 0
            with ph.preview_resample_cache():
                wrapped(
                    im, data, out_shape, Affine2D().scale(out_shape[1] / 700, out_shape[0] / 600)
                )
            return _Spy.copies

        ph._RESAMPLE_CACHE_MAX_BYTES = 1  # 什么都放不下
        before = len(ph._resample_cache)
        copies_oversized = call((200, 230))
        stored_oversized = len(ph._resample_cache) != before
        ph._RESAMPLE_CACHE_MAX_BYTES = old_max
        copies_fits = call((201, 230))  # 活的尺子：放得下的那次确实拷了一份
    finally:
        ph._RESAMPLE_KNOWN_NAMES, ph._RESAMPLE_CACHE_MAX_BYTES = old_names, old_max
        plt.close(f)
    return {
        "copies_oversized": copies_oversized,
        "copies_fits": copies_fits,
        "stored_oversized": stored_oversized,
    }


def _input_side():
    """输入这一侧（Codex #530 第二轮）：非连续输入算键时不整份拷贝；同样的内容换一种内存布局照样命中；
    超过输入上限的直通不缓存。"""
    from matplotlib.transforms import Affine2D

    f, ax = plt.subplots()
    im = ax.imshow(np.zeros((2, 2)), interpolation="lanczos")
    base = np.random.default_rng(7).random((1200, 900, 4)).astype(np.float32)
    strided = base[:, ::2]  # 不连续的视图，600×450 的逻辑大小
    t = Affine2D().scale(0.3)
    biggest = {"n": 0}
    real = np.ascontiguousarray

    def spy(a, *args, **kw):
        out = real(a, *args, **kw)
        biggest["n"] = max(biggest["n"], out.nbytes)
        return out

    token = ph._resample_cache_on.set(True)
    np.ascontiguousarray = spy
    try:
        key = ph._resample_key(im, strided, (300, 200), t, (), {})
    finally:
        np.ascontiguousarray = real
        ph._resample_cache_on.reset(token)
    wrapped = mimage._resample
    with ph.preview_resample_cache():
        COUNTER.calls = 0
        wrapped(im, strided, (300, 200), t)
        wrapped(im, real(strided), (300, 200), t)  # 同样的内容、连续布局
        hits_across_layouts = COUNTER.calls == 1
        old = ph._RESAMPLE_CACHE_MAX_INPUT_BYTES
        ph._RESAMPLE_CACHE_MAX_INPUT_BYTES = strided.nbytes - 1
        try:
            over_cap_key = ph._resample_key(im, strided, (300, 200), t, (), {})
        finally:
            ph._RESAMPLE_CACHE_MAX_INPUT_BYTES = old
    # 超上限的 MaskedArray：算键时连 mask 都不许碰（Codex #530 第三轮：先造 mask 再判上限）
    touched = {"n": 0}
    real_getmask, real_getmaskarray = np.ma.getmask, np.ma.getmaskarray

    def touch(fn):
        def inner(*a, **k):
            touched["n"] += 1
            return fn(*a, **k)

        return inner

    big_masked = np.ma.masked_array(np.zeros((700, 500), dtype=np.float32))  # mask 是 nomask
    token = ph._resample_cache_on.set(True)
    old = ph._RESAMPLE_CACHE_MAX_INPUT_BYTES
    np.ma.getmask, np.ma.getmaskarray = touch(real_getmask), touch(real_getmaskarray)
    try:
        ph._RESAMPLE_CACHE_MAX_INPUT_BYTES = big_masked.data.nbytes - 1
        over_cap_masked_key = ph._resample_key(im, big_masked, (300, 200), t, (), {})
        mask_touched_over_cap = touched["n"]
        ph._RESAMPLE_CACHE_MAX_INPUT_BYTES = old
        in_cap_masked_key = ph._resample_key(im, big_masked, (300, 200), t, (), {})
        mask_touched_in_cap = touched["n"] - mask_touched_over_cap
    finally:
        np.ma.getmask, np.ma.getmaskarray = real_getmask, real_getmaskarray
        ph._RESAMPLE_CACHE_MAX_INPUT_BYTES = old
        ph._resample_cache_on.reset(token)
    plt.close(f)
    row_bytes = strided[0].nbytes
    return {
        "key_made": key is not None,
        "biggest_copy": biggest["n"],
        "row_bytes": row_bytes,
        "input_bytes": strided.nbytes,
        "hits_across_layouts": hits_across_layouts,
        "over_cap_passthrough": over_cap_key is None,
        "over_cap_masked_passthrough": over_cap_masked_key is None,
        "mask_touched_over_cap": mask_touched_over_cap,
        "in_cap_masked_key_made": in_cap_masked_key is not None,
        "mask_touched_in_cap": mask_touched_in_cap,
    }


def _entry_cap():
    """条目数有上界（Codex #530）：连续写入远多于上限的小输出，缓存里的条目数不超过上限；
    活的尺子：写入过程中条目数确实涨到了上限（不是根本没存进去）。"""
    saved = dict(ph._resample_cache)
    saved_bytes = ph._resample_cache_bytes
    peak = 0
    try:
        for i in range(ph._RESAMPLE_CACHE_MAX_ENTRIES * 3):
            ph._resample_store(("tiny", i), np.zeros((2, 2), dtype=np.float32))
            peak = max(peak, len(ph._resample_cache))
        final = len(ph._resample_cache)
        newest_kept = ("tiny", ph._RESAMPLE_CACHE_MAX_ENTRIES * 3 - 1) in ph._resample_cache
    finally:
        ph._resample_cache.clear()
        ph._resample_cache.update(saved)
        ph._resample_cache_bytes = saved_bytes
    return {
        "cap": ph._RESAMPLE_CACHE_MAX_ENTRIES,
        "peak": peak,
        "final": final,
        "newest_kept": newest_kept,
    }


def _fast_key_adversarial():
    """分块流式 SHA-256（`<= 64 KiB` 复用暂存区）的对抗用例。

    覆盖四类风险：
    1. 原地改写 1 个像素（首 / 中 / 尾），涵盖 C 连续、3D 跨步、F 序、负步长；
    2. 绝不信任 `flags.writeable=False`：包含维护者在 #3470 指出的两个 NumPy 反例
       （两次绘制之间 `write=True -> 改像素 -> write=False`；以及冻结前已存在可写别名视图
       `v = b[:]; b.setflags(write=False); v[0] = 7`），以及可写 base 链与 `bytearray` 缓冲，
       全部必须失效并产出更新后的像素；
    3. 相同原始字节但 shape / dtype / 逻辑排列 / mask 不同的数组永不碰撞，广播 0 步长视图不炸且同内容命中；
    4. 非连续数组算摘要的暂存缓冲严格受限于 `_RESAMPLE_NONCONTIG_SCRATCH_BYTES`（含超宽行递归路径）。
    """
    from matplotlib.transforms import Affine2D

    wrapped = mimage._resample
    original = wrapped.__wrapped__
    f, ax = plt.subplots()
    im = ax.imshow(np.zeros((2, 2)), interpolation="lanczos")
    out_shape = (120, 140)
    tf = Affine2D().scale(140 / 700, 120 / 600)

    def _byte_eq(a, b):
        return a.shape == b.shape and a.dtype == b.dtype and a.tobytes() == b.tobytes()

    def _sha256_of(arr):
        h = hashlib.sha256()
        ph._hash_array(h, arr)
        return h.digest()

    # ---- 1. 单像素原地改写（首 / 中 / 尾），每次必须失效且与原函数逐字节一致 ----
    single_pixel = {}
    rng = np.random.default_rng(2026)

    def _check_single_pixel(name, arr, positions, mutate_fn):
        with ph.preview_resample_cache():
            prev = wrapped(im, arr, out_shape, tf)
            # 活的尺子：未改动前的第二次调用确实命中缓存
            COUNTER.calls = 0
            hit = wrapped(im, arr, out_shape, tf)
            warm_hit = COUNTER.calls == 0 and _byte_eq(hit, prev)
        per_pos = {}
        for pos_name, idx in positions:
            mutate_fn(arr, idx)
            with ph.preview_resample_cache():
                COUNTER.calls = 0
                got = wrapped(im, arr, out_shape, tf)
                calls = COUNTER.calls
            truth = original(im, arr, out_shape, tf)
            per_pos[pos_name] = {
                "invalidated": calls >= 1,
                "byte_identical": _byte_eq(got, truth),
                "changed_output": not _byte_eq(got, prev),
            }
            prev = truth
        single_pixel[name] = {"warm_hit": warm_hit, "positions": per_pos}

    def _bump_f32(a, idx):
        a[idx] = np.float32(a[idx] + 50.0)

    def _flip_u8(a, idx):
        a[idx] = np.uint8(int(a[idx]) ^ 0xFF)

    _check_single_pixel(
        "c_contig_f32",
        rng.random((600, 700), dtype=np.float32),
        [("first", (0, 0)), ("middle", (300, 350)), ("last", (599, 699))],
        _bump_f32,
    )
    _check_single_pixel(
        "c_contig_rgba_u8",
        rng.integers(0, 255, (600, 700, 4), dtype=np.uint8),
        [("first", (0, 0, 0)), ("middle", (300, 350, 1)), ("last", (599, 699, 2))],
        _flip_u8,
    )
    strided_base = rng.integers(0, 255, (600, 1400, 4), dtype=np.uint8)
    _check_single_pixel(
        "strided_3d_u8",
        strided_base[:, ::2],
        [("first", (0, 0, 0)), ("middle", (300, 350, 2)), ("last", (599, 699, 0))],
        _flip_u8,
    )
    _check_single_pixel(
        "f_order_f32",
        np.asfortranarray(rng.random((600, 700), dtype=np.float32)),
        [("first", (0, 0)), ("middle", (300, 350)), ("last", (599, 699))],
        _bump_f32,
    )
    neg_base = rng.random((600, 700), dtype=np.float32)
    _check_single_pixel(
        "neg_stride_f32",
        neg_base[::-1, ::-1],
        [("first", (0, 0)), ("middle", (300, 350)), ("last", (599, 699))],
        _bump_f32,
    )

    # ---- 2. 绝不信任 writeable=False（含 #3470 两个 NumPy 绕过反例） ----
    # 反例 A：两次 draw 之间切可写 -> 改值 -> 切回只读（期间不触发任何 draw）
    toggle_between = rng.random((600, 700), dtype=np.float32)
    toggle_between.setflags(write=False)
    with ph.preview_resample_cache():
        tb_before = wrapped(im, toggle_between, out_shape, tf)
    toggle_between.setflags(write=True)
    toggle_between[0, 0] = np.float32(toggle_between[0, 0] + 100.0)
    toggle_between[300, 350] = np.float32(toggle_between[300, 350] + 100.0)
    toggle_between.setflags(write=False)
    with ph.preview_resample_cache():
        COUNTER.calls = 0
        tb_after = wrapped(im, toggle_between, out_shape, tf)
        tb_calls = COUNTER.calls
    tb_truth = original(im, toggle_between, out_shape, tf)

    # 反例 B：冻结前留下的可写别名视图 v = b[:]；b.base is None 且 b.flags.writeable is False
    b_owned = rng.random((600, 700), dtype=np.float32)
    v_alias = b_owned[:]
    b_owned.setflags(write=False)
    with ph.preview_resample_cache():
        alias_before = wrapped(im, b_owned, out_shape, tf)
    v_alias[0, 0] = np.float32(7.0)
    v_alias[300, 350] = np.float32(7.0)
    with ph.preview_resample_cache():
        COUNTER.calls = 0
        alias_after = wrapped(im, b_owned, out_shape, tf)
        alias_calls = COUNTER.calls
    alias_truth = original(im, b_owned, out_shape, tf)

    # 只读视图（单层 / 多层）背后可写 base
    w_base = rng.random((600, 700), dtype=np.float32)
    ro_view = w_base[:]
    ro_view.setflags(write=False)
    ro_nested = ro_view[::-1, ::-1]
    ro_nested.setflags(write=False)

    with ph.preview_resample_cache():
        ro_v_before = wrapped(im, ro_view, out_shape, tf)
        ro_n_before = wrapped(im, ro_nested, out_shape, tf)
    w_base[300, 350] = np.float32(w_base[300, 350] + 80.0)
    with ph.preview_resample_cache():
        COUNTER.calls = 0
        ro_v_after = wrapped(im, ro_view, out_shape, tf)
        ro_v_calls = COUNTER.calls
        COUNTER.calls = 0
        ro_n_after = wrapped(im, ro_nested, out_shape, tf)
        ro_n_calls = COUNTER.calls
    ro_v_truth = original(im, ro_view, out_shape, tf)
    ro_n_truth = original(im, ro_nested, out_shape, tf)

    # bytearray 底层缓冲即使视图标为只读也绝不缓存旧图
    ba = bytearray(rng.integers(0, 255, 600 * 700, dtype=np.uint8).tobytes())
    ba_view = np.frombuffer(ba, dtype=np.uint8).reshape(600, 700)
    ba_view.setflags(write=False)
    with ph.preview_resample_cache():
        ba_before = wrapped(im, ba_view, out_shape, tf)
    ba[300 * 700 + 350] ^= 0xFF
    with ph.preview_resample_cache():
        COUNTER.calls = 0
        ba_after = wrapped(im, ba_view, out_shape, tf)
        ba_calls = COUNTER.calls
    ba_truth = original(im, ba_view, out_shape, tf)

    # 同一内容：只读、可写 C 序、可写 F 序、只读 F 序必须算出完全一致的 SHA-256 摘要
    ro_owned = rng.random((600, 700), dtype=np.float32)
    ro_owned.setflags(write=False)
    ro_f = np.asfortranarray(ro_owned)
    ro_f.setflags(write=False)
    mut_c = ro_owned.copy()
    mut_f = np.asfortranarray(ro_owned)
    d_ro_c = _sha256_of(ro_owned)
    cross_layout_digest_match = d_ro_c == _sha256_of(mut_c) == _sha256_of(mut_f) == _sha256_of(ro_f)

    readonly_safety = {
        "toggle_between_draws_invalidated": tb_calls >= 1
        and _byte_eq(tb_after, tb_truth)
        and not _byte_eq(tb_after, tb_before),
        "preexisting_alias_invalidated": b_owned.base is None
        and not b_owned.flags.writeable
        and alias_calls >= 1
        and _byte_eq(alias_after, alias_truth)
        and not _byte_eq(alias_after, alias_before),
        "ro_view_invalidated": ro_v_calls >= 1
        and _byte_eq(ro_v_after, ro_v_truth)
        and not _byte_eq(ro_v_after, ro_v_before),
        "ro_nested_invalidated": ro_n_calls >= 1
        and _byte_eq(ro_n_after, ro_n_truth)
        and not _byte_eq(ro_n_after, ro_n_before),
        "bytearray_invalidated": ba_calls >= 1
        and _byte_eq(ba_after, ba_truth)
        and not _byte_eq(ba_after, ba_before),
        "cross_layout_digest_match": cross_layout_digest_match,
    }

    # ---- 3. 同字节不同 shape / dtype / 逻辑布局 / mask 永不碰撞 + 0 步长广播安全 ----
    token = ph._resample_cache_on.set(True)
    try:
        raw_sq = rng.random((600, 600), dtype=np.float32)
        raw_rect = rng.random((600, 700), dtype=np.float32)
        k_rect_a = ph._resample_key(im, raw_rect, out_shape, tf, (), {})
        k_rect_b = ph._resample_key(im, raw_rect.reshape(700, 600), out_shape, tf, (), {})
        k_f32 = ph._resample_key(im, raw_rect, out_shape, tf, (), {})
        k_u32 = ph._resample_key(im, raw_rect.view(np.uint32), out_shape, tf, (), {})
        k_be = ph._resample_key(im, raw_rect.view(np.dtype(">f4")), out_shape, tf, (), {})
        raw_u8 = rng.integers(0, 127, (600, 700), dtype=np.uint8)
        k_u8 = ph._resample_key(im, raw_u8, out_shape, tf, (), {})
        k_i8 = ph._resample_key(im, raw_u8.view(np.int8), out_shape, tf, (), {})

        k_sq = ph._resample_key(im, raw_sq, out_shape, tf, (), {})
        k_sq_t = ph._resample_key(im, raw_sq.T, out_shape, tf, (), {})
        k_sq_flip_y = ph._resample_key(im, raw_sq[::-1, :], out_shape, tf, (), {})
        k_sq_flip_x = ph._resample_key(im, raw_sq[:, ::-1], out_shape, tf, (), {})
        k_sq_f = ph._resample_key(im, np.asfortranarray(raw_sq), out_shape, tf, (), {})

        # plain vs MaskedArray(nomask) vs MaskedArray(mask=all_False) vs MaskedArray(mask=1px)
        k_plain = ph._resample_key(im, raw_rect, out_shape, tf, (), {})
        k_nomask = ph._resample_key(im, np.ma.masked_array(raw_rect), out_shape, tf, (), {})
        m_false = np.zeros(raw_rect.shape, dtype=bool)
        k_mask_false = ph._resample_key(
            im, np.ma.masked_array(raw_rect, mask=m_false), out_shape, tf, (), {}
        )
        m_first = m_false.copy()
        m_first[0, 0] = True
        k_mask_first = ph._resample_key(
            im, np.ma.masked_array(raw_rect, mask=m_first), out_shape, tf, (), {}
        )
        m_last = m_false.copy()
        m_last[-1, -1] = True
        k_mask_last = ph._resample_key(
            im, np.ma.masked_array(raw_rect, mask=m_last), out_shape, tf, (), {}
        )

        # 0 步长广播数组（2D 广播与 1-row 广播均不能在 memoryview.cast 上炸）
        bcast_2d = np.broadcast_to(rng.random((1, 700), dtype=np.float32), (600, 700))
        bcast_1r = np.broadcast_to(rng.random((700,), dtype=np.float32), (1, 700))
        bcast_key_matches_contig = ph._resample_key(
            im, bcast_2d, out_shape, tf, (), {}
        ) == ph._resample_key(im, np.ascontiguousarray(bcast_2d), out_shape, tf, (), {})
        bcast_1r_digest_matches = _sha256_of(bcast_1r) == _sha256_of(np.ascontiguousarray(bcast_1r))
    finally:
        ph._resample_cache_on.reset(token)

    with ph.preview_resample_cache():
        bcast_cached = wrapped(im, bcast_2d, out_shape, tf)
    bcast_truth = original(im, bcast_2d, out_shape, tf)

    # ---- 4. 非连续暂存区严格受限于 _RESAMPLE_NONCONTIG_SCRATCH_BYTES（含超宽行） ----
    # 三处一起量：`np.empty` 的暂存区、`np.ascontiguousarray` 的整行拷贝、喂给哈希的每一块。
    # 只量 `np.empty` 时，把实现换回「逐行 ascontiguousarray().tobytes()」一样是 0，查不出来。
    max_scratch = {"n": 0}
    real_empty = np.empty
    real_ascontiguous = np.ascontiguousarray

    def _note(nbytes):
        max_scratch["n"] = max(max_scratch["n"], nbytes)

    def spy_empty(shape, dtype=float, *a, **k):
        out_arr = real_empty(shape, dtype=dtype, *a, **k)
        _note(out_arr.nbytes)
        return out_arr

    def spy_ascontiguous(a, *args, **k):
        out_arr = real_ascontiguous(a, *args, **k)
        if not np.shares_memory(out_arr, a):
            _note(out_arr.nbytes)
        return out_arr

    class _SpyDigest:
        def __init__(self):
            self._h = hashlib.sha256()

        def update(self, chunk):
            _note(memoryview(chunk).nbytes)
            self._h.update(chunk)

        def digest(self):
            return self._h.digest()

    def _measured(hash_array, arr):
        """(摘要, 这一次用到的最大一块字节数)。"""
        max_scratch["n"] = 0
        h = _SpyDigest()
        np.empty, np.ascontiguousarray = spy_empty, spy_ascontiguous
        try:
            hash_array(h, arr)
        finally:
            np.empty, np.ascontiguousarray = real_empty, real_ascontiguous
        return h.digest(), max_scratch["n"]

    def _row_copy_hash(digest, arr):
        """反证用：改动前的逐行整份拷贝。"""
        for row in arr:
            digest.update(np.ascontiguousarray(row).tobytes())

    wide_strided = rng.random((2, 400_000), dtype=np.float32)[:, ::2]  # 单行 800 KB > 64 KB
    d_s3, scratch_s3 = _measured(ph._hash_array, strided_base[:, ::2])
    d_wide, scratch_wide = _measured(ph._hash_array, wide_strided)
    d_row_copy, scratch_row_copy = _measured(_row_copy_hash, wide_strided)
    max_scratch_bytes = max(scratch_s3, scratch_wide)

    scratch_ok = (
        0 < min(scratch_s3, scratch_wide)
        and max_scratch_bytes <= ph._RESAMPLE_NONCONTIG_SCRATCH_BYTES
        and d_s3 == _sha256_of(np.ascontiguousarray(strided_base[:, ::2]))
        and d_wide == _sha256_of(np.ascontiguousarray(wide_strided))
    )

    plt.close(f)
    return {
        "single_pixel": single_pixel,
        "readonly_safety": readonly_safety,
        "collisions": {
            "diff_shape_distinct": k_rect_a is not None and k_rect_a != k_rect_b,
            "diff_dtype_distinct": len({k_f32, k_u32, k_be}) == 3 and k_u8 != k_i8,
            "transpose_and_flips_distinct": len({k_sq, k_sq_t, k_sq_flip_y, k_sq_flip_x}) == 4,
            "f_order_same_content_hits": k_sq == k_sq_f,
            "mask_variants_distinct": len(
                {k_plain, k_nomask, k_mask_false, k_mask_first, k_mask_last}
            )
            == 5,
            "broadcast_safe_and_exact": bcast_key_matches_contig
            and bcast_1r_digest_matches
            and _byte_eq(bcast_cached, bcast_truth),
        },
        "scratch_bounded": scratch_ok,
        "max_scratch_bytes": max_scratch_bytes,
        "row_copy_scratch_bytes": scratch_row_copy,
        "row_copy_same_digest": d_row_copy == d_wide,
        "scratch_limit": ph._RESAMPLE_NONCONTIG_SCRATCH_BYTES,
    }


def main():
    # 先装一次（第一次进 `preview_resample_cache` 时装），再测
    _svg(plt.figure(), cached=True)
    out = {
        "matplotlib": matplotlib.__version__,
        "bases": {name: _base_case(name) for name in BASES},
        "mutations": {name: _mutation_case(name) for name in MUTATIONS},
        "direct": _direct(),
        "reads_origin": "origin" in mimage._resample.__wrapped__.__code__.co_names,
        "gate": _gate(),
        "store_gate": _store_gate(),
        "input_side": _input_side(),
        "entry_cap": _entry_cap(),
        "fast_key_adversarial": _fast_key_adversarial(),
    }
    print(json.dumps(out))


if __name__ == "__main__":
    main()
