"""`RasterBuffer` 的形状合同（统一实施包 U07，ADR 0066）——纯模型，不需要候选包。

RC-051 的主语：**通道顺序 / stride / alpha 语义**。带行尾填充的缓冲区要被正确剥掉；alpha 只有 straight
一种；预乘 / 非 8 bit / 非 sRGB 在构造时就拒。
"""

from __future__ import annotations

import pytest

from tavotto.rendercore.raster import RasterBuffer, RasterError, original_grid


def _padded(width: int, height: int, channels: int, pad: int) -> tuple[bytes, int]:
    """每行 width×channels 个递增字节 + pad 个 0xEE 填充；返回 (samples, stride)。"""
    stride = width * channels + pad
    rows = []
    for y in range(height):
        row = bytes((y * 16 + i) % 256 for i in range(width * channels))
        rows.append(row + b"\xee" * pad)
    return b"".join(rows), stride


def test_original_density_distinguishes_measured_axes_from_rounded_millimetres():
    # 300 / 299 dpi 的差异虽小，却不可能由 0.001 mm 的舍入造成。转向后仍须分别记密度。
    mm = (25.4, 25.4)
    assert original_grid((300, 299), mm, mm, None, swaps=True).dpi_xy == pytest.approx((299, 300))
    # 1200 dpi 的窄条，两边的测量误差能由同一像素间距解释。
    size = (63, 3987)
    physical = tuple(round(n * 25.4 / 1200, 3) for n in size)
    grid = original_grid(size, physical, physical, None, swaps=False)
    assert grid.dpi_xy is None and grid.size_px == size


def test_rows_strip_the_padding_and_packed_is_height_times_row_bytes():
    samples, stride = _padded(3, 2, 4, pad=5)
    buf = RasterBuffer(3, 2, 4, samples, stride)
    rows = list(buf.rows())
    assert len(rows) == 2 and all(len(r) == 12 for r in rows)
    assert b"\xee" not in buf.packed()
    assert buf.packed() == rows[0] + rows[1]
    assert buf.pixel(1, 1) == (16 + 4, 16 + 5, 16 + 6, 16 + 7)


def test_a_compact_buffer_is_not_copied_by_packed():
    samples, stride = _padded(4, 3, 3, pad=0)
    buf = RasterBuffer(4, 3, 3, samples, stride)
    assert buf.packed() is samples


def test_split_alpha_separates_rgb_from_straight_alpha_and_none_for_rgb():
    samples, stride = _padded(2, 1, 4, pad=2)
    buf = RasterBuffer(2, 1, 4, samples, stride)
    rgb, alpha = buf.split_alpha()
    assert rgb == bytes([0, 1, 2, 4, 5, 6]) and alpha == bytes([3, 7])
    rgb3, none = RasterBuffer(2, 1, 3, bytes(range(6)), 6).split_alpha()
    assert rgb3 == bytes(range(6)) and none is None


@pytest.mark.parametrize(
    "kwargs, why",
    [
        (dict(width=0, height=1, channels=3, samples=b"", stride=0), "尺寸"),
        (dict(width=1, height=1, channels=2, samples=b"\0\0", stride=2), "通道"),
        (dict(width=2, height=1, channels=3, samples=b"\0" * 6, stride=5), "stride"),
        (dict(width=2, height=2, channels=3, samples=b"\0" * 11, stride=6), "字节"),
        (
            dict(width=1, height=1, channels=4, samples=b"\0" * 4, stride=4, premultiplied=True),
            "预乘",
        ),
        (dict(width=1, height=1, channels=3, samples=b"\0" * 3, stride=3, bit_depth=16), "bit"),
        (
            dict(width=1, height=1, channels=3, samples=b"\0" * 3, stride=3, colorspace="cmyk"),
            "srgb",
        ),
    ],
)
def test_malformed_buffers_are_rejected_at_construction(kwargs, why):
    with pytest.raises(RasterError):
        RasterBuffer(**kwargs)


def test_alpha_semantics_are_declared_straight_and_immutable():
    buf = RasterBuffer(1, 1, 4, b"\x10\x20\x30\x80", 4)
    assert buf.has_alpha and buf.premultiplied is False and buf.bit_depth == 8
    with pytest.raises(AttributeError):
        buf.premultiplied = True  # type: ignore[misc]
