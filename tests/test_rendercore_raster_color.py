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


def _profile(*, swap_red_green=False):
    from PIL import ImageCms

    icc = bytearray(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
    if swap_red_green:
        # 合成一份不依赖系统文件的有效 RGB 配置。只交换红绿原色，答案可手算，
        # 配置名称仍是 sRGB，不能看名字跳过转换。
        red, green = icc.index(b"rXYZ"), icc.index(b"gXYZ")
        icc[red : red + 4], icc[green : green + 4] = b"gXYZ", b"rXYZ"
    return bytes(icc)


@pytest.mark.parametrize("kind", ["png", "tiff", "jpeg"])
def test_tagged_photos_reach_the_same_srgb_in_preview_and_composition(kind):
    out = io.BytesIO()
    im = Image.new("RGBA", (32, 16), (60, 150, 30, 177))
    if kind == "jpeg":
        im = im.convert("RGB")
    im.save(out, format=kind, icc_profile=_profile(swap_red_green=True))
    data = out.getvalue()
    # 以原文件解码后的每个样本为准。JPEG 编码会改变样本值。
    raw = Image.open(io.BytesIO(data))
    r, g, b, *alpha = raw.split()
    expected = Image.merge(raw.mode, (g, r, b, *alpha)).tobytes()
    assert raw.tobytes() != expected
    assert rasterio.decode(data, kind).samples == expected
    assert rasterio.preview(data, kind, im.width, transparent=True).samples == expected
    if kind == "jpeg":
        assert rasterio.jpeg_passthrough(data, kind) is None


def test_a_valid_srgb_jpeg_keeps_its_compressed_pixels():
    out = io.BytesIO()
    im = Image.new("RGB", (32, 16), (60, 150, 30))
    im.save(out, format="JPEG", icc_profile=_profile())
    assert rasterio.jpeg_passthrough(out.getvalue(), "jpeg") is not None


@pytest.mark.filterwarnings("error:Palette images with Transparency")
def test_a_palette_is_expanded_with_alpha_before_applying_the_profile():
    im = Image.new("P", (2, 1))
    im.putpalette([60, 150, 30, 100, 208, 156])
    im.putdata([0, 1])
    out = io.BytesIO()
    im.save(
        out, format="PNG", icc_profile=_profile(swap_red_green=True), transparency=bytes([155, 0])
    )
    assert rasterio.decode(out.getvalue(), "png").samples == bytes(
        [150, 60, 30, 155, 208, 100, 156, 0]
    )


def test_a_broken_icc_profile_does_not_make_the_image_unreadable():
    out = io.BytesIO()
    rgba = (60, 150, 30, 177)
    Image.new("RGBA", (1, 1), rgba).save(out, format="PNG", icc_profile=b"invalid")
    assert rasterio.decode(out.getvalue(), "png").samples == bytes(rgba)


@pytest.mark.parametrize(
    "gamma,srgb,expected",
    [
        (100000, False, (168, 233, 205)),
        (60000, False, (126, 220, 177)),
        (45455, False, (100, 208, 156)),
        (100000, True, (100, 208, 156)),
    ],
)
def test_png_transfer_curve_is_applied_to_color_only(gamma, srgb, expected):
    from PIL.PngImagePlugin import PngInfo

    info = PngInfo()
    info.add(b"gAMA", struct.pack(">I", gamma))
    if srgb:
        info.add(b"sRGB", b"\0")
    out = io.BytesIO()
    Image.new("RGBA", (1, 1), (100, 208, 156, 72)).save(out, format="PNG", pnginfo=info)
    assert rasterio.decode(out.getvalue(), "png").samples == bytes((*expected, 72))
