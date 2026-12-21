"""像素预算不再是写死的数（2026-12-21 维护者：不能规定一亿像素这种上限）——按本机内存算 / 按真实约束定。

主语（各条不同）：
* 位图源解码两级预算：**当前进程里 `raster` 模块的两个常量**怎么来的（`hostmemory.pixel_budget`，下限是从前的固定值），
  以及内存变大它们跟着变（子进程里把 `os.sysconf` 换掉再 import——模块常量在 import 时定，不能在本进程里重载）。
* Pillow 的炸弹闸：`rasterio._open` 打开期间抬到预算、**打开之后一定还原**。
* 条带：整页 / 分带的分界 `DEFAULT_MAX_PIXELS` **与机器无关**（同一输入同一像素）；整页上限不再卡 5.12 亿；
  child 的 `RLIMIT_AS` 默认值随内存、不低于从前的 2 GiB。
变异反证（提交前手工做过）：把 `raster` 两个常量写回 64_000_000 / 160_000_000 → 下面第 1、2 条红；
把 `DEFAULT_MAX_TOTAL_PIXELS` 写回 512_000_000 → 整页上限两条红；去掉 `_open` 里的闸 → Pillow 闸那条红。
"""

from __future__ import annotations

import importlib.util
import os
import struct
import subprocess
import sys
import textwrap
import zlib
from pathlib import Path

import pytest

from tavotto import hostmemory
from tavotto.engine import exportreq
from tavotto.rendercore import banded, raster, rasterio, renderchild, renderhost

ROOT = Path(__file__).resolve().parent.parent
GIB = 1024**3
OLD_SOURCE, OLD_DOCUMENT, OLD_TOTAL = 64_000_000, 160_000_000, 512_000_000
posix_only = pytest.mark.skipif(
    sys.platform == "win32", reason="用 os.sysconf 换内存总量，Windows 走 ctypes"
)


def _with_memory(total_bytes: int, code: str) -> str:
    """在一个全新的解释器里把物理内存总量换成 `total_bytes` 再跑 `code`（模块常量在 import 时定）。"""
    prog = (
        f"import sys; sys.path.insert(0, {str(ROOT / 'src')!r})\n"
        "import os\n"
        "_real = os.sysconf\n"
        f"os.sysconf = lambda name: {{'SC_PHYS_PAGES': {total_bytes} // 4096, 'SC_PAGE_SIZE': 4096}}.get(name) or _real(name)\n"
        + textwrap.dedent(code)
    )
    out = subprocess.run(
        [sys.executable, "-c", prog], capture_output=True, text=True, encoding="utf-8", timeout=60
    )
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


# ---------------------------------------------------------------- 位图源：两级预算


def test_pixel_budget_is_memory_share_over_bytes_per_pixel_with_the_old_value_as_floor(monkeypatch):
    monkeypatch.setattr(hostmemory, "total_memory_bytes", lambda: 32 * GIB)
    assert hostmemory.pixel_budget(0.25, 20) == 8 * GIB // 20
    assert hostmemory.pixel_budget(0.25, 4, floor=OLD_DOCUMENT) == 8 * GIB // 4
    # 内存很小：下限顶住，不比从前更严
    monkeypatch.setattr(hostmemory, "total_memory_bytes", lambda: 1 * GIB)
    assert hostmemory.pixel_budget(0.25, 20, floor=OLD_SOURCE) == OLD_SOURCE
    # 读不到：按 8 GiB 算，不抛
    monkeypatch.setattr(hostmemory, "total_memory_bytes", lambda: None)
    assert hostmemory.pixel_budget(0.25, 20) == 8 * GIB // 4 // 20


def test_the_raster_budgets_are_derived_from_this_machine_not_the_old_fixed_numbers():
    assert raster.SOURCE_MAX_PIXELS == hostmemory.pixel_budget(
        raster._BUDGET_SHARE, raster.DECODE_PEAK_BYTES_PER_PIXEL, floor=OLD_SOURCE
    )
    assert raster.DOCUMENT_MAX_PIXELS == hostmemory.pixel_budget(
        raster._BUDGET_SHARE, raster.RETAINED_BYTES_PER_PIXEL, floor=OLD_DOCUMENT
    )
    # 从不比从前更严
    assert raster.SOURCE_MAX_PIXELS >= OLD_SOURCE and raster.DOCUMENT_MAX_PIXELS >= OLD_DOCUMENT
    # 一份文档装得下至少一张最大的源（否则单张预算是空话）
    assert raster.DOCUMENT_MAX_PIXELS >= raster.SOURCE_MAX_PIXELS


@posix_only
def test_a_bigger_machine_gets_bigger_budgets_and_the_worst_case_stays_within_half_of_memory():
    out = _with_memory(
        64 * GIB,
        """
        from tavotto.rendercore import raster
        print(raster.SOURCE_MAX_PIXELS, raster.DOCUMENT_MAX_PIXELS)
        """,
    )
    source, document = (int(x) for x in out.split())
    assert source == 16 * GIB // 20 and document == 16 * GIB // 4  # 64 GiB × 25% ÷ 每像素字节
    assert source > OLD_SOURCE * 10 and document > OLD_DOCUMENT * 10
    # 最坏峰值 = 已嵌的 4 B/px + 当前这张的 20 B/px，不超过物理内存的一半（预算的定义）
    assert (
        document * raster.RETAINED_BYTES_PER_PIXEL + source * raster.DECODE_PEAK_BYTES_PER_PIXEL
        <= 32 * GIB
    )
    small = _with_memory(
        2 * GIB,
        """
        from tavotto.rendercore import raster
        print(raster.SOURCE_MAX_PIXELS, raster.DOCUMENT_MAX_PIXELS)
        """,
    )
    assert small.split() == [str(OLD_SOURCE), str(OLD_DOCUMENT)]


# ---------------------------------------------------------------- Pillow 的炸弹闸


def _png_header_only(width: int, height: int) -> bytes:
    def chunk(tag: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body))
            + tag
            + body
            + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\x00" * 8))
        + chunk(b"IEND", b"")
    )


@pytest.mark.skipif(importlib.util.find_spec("PIL") is None, reason="没有 Pillow")
def test_pillows_own_bomb_gate_does_not_pre_empt_a_larger_budget_and_is_always_restored(
    monkeypatch,
):
    """Pillow 默认 89 M 报警、178.96 M 直接报错：不管预算多大，1.8 亿像素以上永远先被 Pillow 拒掉。预算放宽之后，
    读头必须能读到 2 亿像素的尺寸（由预算去判），而且闸打开后立刻还原（它是进程级全局，不能被我们改脏）。"""
    from PIL import Image

    data = _png_header_only(14_000, 14_000)  # 1.96 亿像素：Pillow 默认闸会报错
    before = Image.MAX_IMAGE_PIXELS
    monkeypatch.setattr(raster, "SOURCE_MAX_PIXELS", 400_000_000)
    assert rasterio.header_size(data, "png") == (14_000, 14_000)
    assert Image.MAX_IMAGE_PIXELS == before
    # 预算比它小时拒绝的是**预算**（解码前按头里的尺寸），不是 Pillow
    with pytest.raises(rasterio.RasterDecodeError) as exc:
        rasterio.decode(data, "png", max_pixels=100_000_000)
    assert exc.value.code == "raster_too_large" and "像素预算" in str(exc.value)
    assert Image.MAX_IMAGE_PIXELS == before
    # 超过预算两倍：Pillow 的闸（作后盾）仍响，同样是 raster_too_large
    monkeypatch.setattr(raster, "SOURCE_MAX_PIXELS", 60_000_000)
    with pytest.raises(rasterio.RasterDecodeError) as exc:
        rasterio.header_size(data, "png")
    assert exc.value.code == "raster_too_large"
    assert Image.MAX_IMAGE_PIXELS == before


@pytest.mark.skipif(importlib.util.find_spec("PIL") is None, reason="没有 Pillow")
def test_the_gate_is_restored_even_when_open_fails(monkeypatch):
    from PIL import Image

    before = Image.MAX_IMAGE_PIXELS
    monkeypatch.setattr(raster, "SOURCE_MAX_PIXELS", before * 4)
    with pytest.raises(rasterio.RasterDecodeError) as exc:
        rasterio.header_size(b"\x89PNG\r\n\x1a\ngarbage", "png")
    assert exc.value.code == "raster_unreadable"
    assert Image.MAX_IMAGE_PIXELS == before


# ---------------------------------------------------------------- RenderCore child / 条带


def test_the_banding_boundary_is_a_fixed_number_not_a_function_of_the_machine():
    """整页 / 分带的分界决定「同一输入同一份像素」（PDFium 按带渲染与整页渲染不逐字节相同，ADR 0077）：
    在内存小得多、大得多的机器上必须是同一个 6400 万。"""
    assert renderchild.DEFAULT_MAX_PIXELS == renderhost.DEFAULT_MAX_PIXELS == OLD_SOURCE
    if sys.platform == "win32":
        return
    for total in (2 * GIB, 512 * GIB):
        got = _with_memory(
            total,
            """
            from tavotto.rendercore import renderchild
            print(renderchild.DEFAULT_MAX_PIXELS)
            """,
        )
        assert int(got) == renderchild.DEFAULT_MAX_PIXELS, total


def test_the_total_cap_admits_the_largest_sheet_at_the_highest_ppi_the_app_allows():
    """整页上限只防失控的尺寸：A0（841 × 1189 mm）按 `PPI_MAX` 导出必须放得下（从前的 5.12 亿放不下，A1 @ 1200 也不行）。"""
    a0 = round(841 / 25.4 * exportreq.PPI_MAX) * round(1189 / 25.4 * exportreq.PPI_MAX)
    a1 = round(594 / 25.4 * exportreq.PPI_MAX) * round(841 / 25.4 * exportreq.PPI_MAX)
    assert a1 > OLD_TOTAL > 0  # 造题自检：这些页在旧上限下确实被拒
    assert renderchild.DEFAULT_MAX_TOTAL_PIXELS >= a0 > a1
    assert renderhost.RenderHost().max_total_pixels == renderchild.DEFAULT_MAX_TOTAL_PIXELS


def test_banded_export_passes_the_old_total_cap_check_before_any_band_is_requested(tmp_path):
    """主语：`write_banded` 在起第一带之前的整页判据。800 M 像素（> 旧 5.12 亿）现在放行到「开始渲染第一带」。"""

    class Reached(Exception):
        pass

    class FakeHost:
        max_pixels = renderhost.DEFAULT_MAX_PIXELS
        max_total_pixels = renderhost.DEFAULT_MAX_TOTAL_PIXELS

        def render(self, *a, **kw):
            raise Reached

    size = (40_000, 20_000)
    assert size[0] * size[1] > OLD_TOTAL
    with pytest.raises(Reached):
        banded.write_banded(
            FakeHost(),
            tmp_path / "x.pdf",
            dpi=1200.0,
            size_px=size,
            page_size_pt=(2400.0, 1200.0),
            transparent=False,
            png=tmp_path / "x.png",
        )
    # 而超过上限的仍在起第一带之前就拒
    FakeHost.max_total_pixels = size[0] * size[1] - 1
    with pytest.raises(renderchild.RenderChildError) as exc:
        banded.write_banded(
            FakeHost(),
            tmp_path / "x.pdf",
            dpi=1200.0,
            size_px=size,
            page_size_pt=(2400.0, 1200.0),
            transparent=False,
            png=tmp_path / "x.png",
        )
    assert exc.value.code == "pixel_budget_exceeded"


def test_the_child_address_space_limit_follows_memory_and_never_drops_below_2_gib():
    assert renderchild.DEFAULT_MEMORY_LIMIT_BYTES >= 2 * GIB
    if sys.platform == "win32":
        return
    big = _with_memory(
        64 * GIB,
        """
        from tavotto.rendercore import renderchild
        print(renderchild.DEFAULT_MEMORY_LIMIT_BYTES)
        """,
    )
    assert int(big) == 48 * GIB
    small = _with_memory(
        1 * GIB,
        """
        from tavotto.rendercore import renderchild
        print(renderchild.DEFAULT_MEMORY_LIMIT_BYTES)
        """,
    )
    assert int(small) == 2 * GIB


@pytest.mark.skipif(
    importlib.util.find_spec("pypdfium2") is None or importlib.util.find_spec("pikepdf") is None,
    reason="本解释器里没有 pypdfium2 / pikepdf（候选包只装在 rc-venv）——这里是 not_run，不是绿",
)
def test_a_real_child_renders_a_band_of_a_page_larger_than_the_old_total_cap(tmp_path):
    """真 child、默认预算：整页约 8 亿像素（旧上限 5.12 亿会 `pixel_budget_exceeded`），取其中 8 行的一带。"""
    u06 = ROOT / "docs" / "implementation" / "tavotto-foundation" / "evidence" / "u06" / "u06.pdf"
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "src"), env.get("PYTHONPATH", "")])
    host = renderhost.RenderHost(env=env, default_timeout=60, scratch_dir=tmp_path)
    try:
        size = host.size(u06)
        w_pt, h_pt = float(size["width_pt"]), float(size["height_pt"])
        dpi = (800_000_000 / (w_pt * h_pt)) ** 0.5 * 72  # 整页约 8 亿像素
        full = (round(w_pt * dpi / 72), round(h_pt * dpi / 72))
        assert full[0] * full[1] > OLD_TOTAL
        band = host.render(u06, dpi=dpi, page_size_pt=(w_pt, h_pt), band=(0, 8))
        assert (band.width, band.height) == (full[0], 8)
    finally:
        host.close()
