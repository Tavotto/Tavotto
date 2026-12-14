"""把照片或实验图变成 8 位预览 / 合成源时，颜色和透明区必须仍与原图相同。"""

import io
import struct
import zlib

import pytest

from tavotto.rendercore import rasterio

Image = pytest.importorskip("PIL.Image")


def _png_with_key(depth, color, pixels, key, *, interlaced=False):
    def chunk(tag, body):
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 1, depth, color, 0, 0, interlaced))
        + chunk(b"tRNS", key)
        + chunk(b"IDAT", zlib.compress(b"\0" + pixels))
        + chunk(b"IEND", b"")
    )


@pytest.mark.parametrize("mode,endian", [("I;16", "<"), ("I;16B", ">")])
def test_tiff_endianness_does_not_change_the_grayscale_preview_or_export(mode, endian):
    out = io.BytesIO()
    image = Image.frombytes(mode, (2, 1), struct.pack(endian + "HH", 0x47FD, 0xD400))
    image.save(out, format="TIFF")
    data = out.getvalue()
    expected = bytes([0x47] * 3 + [0xD4] * 3)
    assert rasterio.decode(data, "tif").samples == expected
    assert rasterio.preview(data, "tif", 2).samples == expected


@pytest.mark.parametrize(
    "depth,color,pixels,key,expected",
    [
        (2, 0, b"\x60", b"\0\1", (85, 170)),
        (4, 0, b"\x12", b"\0\1", (17, 34)),
        (16, 0, b"\x47\x92\x47\x93", b"\x47\x92", (71, 71)),
        (16, 2, b"\x47\x92" * 5 + b"\x47\x93", b"\x47\x92" * 3, (71, 71)),
        (16, 2, b"\0\1" * 5 + b"\0\2", b"\0\1" * 3, (0, 0)),
    ],
)
def test_png_transparency_compares_the_source_value_before_quantization(
    depth, color, pixels, key, expected
):
    # 16 位的两个像素高八位相同。只比较高八位会错误地把第二个点也挖掉。
    data = _png_with_key(depth, color, pixels, key)
    buf = rasterio.decode(data, "png")
    assert buf.channels == 4
    assert buf.samples == bytes([expected[0]] * 3 + [0] + [expected[1]] * 3 + [255])
    assert rasterio.preview(data, "png", 2).samples == bytes([255] * 3 + [expected[1]] * 3)


def test_interlaced_rgb16_checks_both_bytes_and_the_original_pixel_budget():
    # 2×1 Adam7 的第一个和第二个点各成一行。低八位相同，高八位不同。
    key = b"\x47\x92" * 3
    pixels = key + b"\0" + b"\x48\x92" + key[2:]
    data = _png_with_key(16, 2, pixels, key, interlaced=True)
    with pytest.raises(rasterio.RasterDecodeError, match="2×1"):
        rasterio.decode(data, "png", max_pixels=1)
    assert rasterio.decode(data, "png", max_pixels=2).samples == b"GGG\0HGG\xff"
