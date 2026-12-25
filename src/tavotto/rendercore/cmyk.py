"""导出成品 RGB → CMYK（ADR 0256）：PDF 保持矢量与文字，TIFF 逐条带转换。

**整份转换或整份放弃**：认不出的写法一律抛 `Unconvertible`，调用方交付原来的 RGB 文件并如实标明；
绝不产出一部分 RGB、一部分 CMYK 的文件。结论只看成品本身（`measure` / `residual_rgb`），不看请求。

* 目标：随软件分发的 ISO Coated v2 300%（FOGRA39）；相对色度 + 黑点补偿；r = g = b 的中性色只用黑版。
* 纯灰（DeviceGray / CalGray / 单通道 ICC）与 CMYK 原样保留。
* PDF：只改颜色操作符、颜色空间、图片与渐变；文字与字体对象一个字节不动。

pikepdf / Pillow 只在函数里 import（Flask 父进程的 import 链上不带它们）。
"""

from __future__ import annotations

import hashlib
import io
import math
import struct
import zlib
from pathlib import Path
from typing import Callable

ICC_PATH = Path(__file__).resolve().parent.parent / "resources" / "icc" / "ISOcoated_v2_300_bas.ICC"
OUTPUT_CONDITION = "FOGRA39"

#: ImageCms 的常量数值（Pillow 10 与 13 的枚举名不同，数值相同）：相对色度、黑点补偿
_RELATIVE_COLORIMETRIC = 1
_BLACK_POINT_COMPENSATION = 0x2000

_NEUTRAL_TOL = 1e-3
#: 别的 RGB 配置文件里 r = g = b 换到 sRGB 后，三分量相差不超过这么多（0–255）才算中性色
_NEUTRAL_SPREAD = 2
#: 单黑版的灰：L* 低于它的部分压缩进 K100 能到的范围（见 `_Colors._black_curve`）
_NEUTRAL_KNEE = 0.35
_SHADING_SAMPLES = 1024
_SUBFUNCTION_SAMPLES = 256
#: 减色空间下与 RGB 表现一致的混合模式；其余（含不可分离模式）换了颜色空间就不是同一张图
_BLEND_OK = frozenset({"/Normal", "/Compatible", "/Multiply"})
_TEXT_SHOW = frozenset({"Tj", "TJ", "'", '"'})


class Unconvertible(Exception):
    """这份文件里有认不出（或换色会改变画面结构）的写法：整份不转。"""


def _noop() -> None:
    return None


# ---------------------------------------------------------------------------
# 颜色
# ---------------------------------------------------------------------------


class _Colors:
    """sRGB（或源文件自带的 ICC）→ 目标 CMYK。变换与单色结果按来源缓存。"""

    def __init__(self) -> None:
        try:
            from PIL import Image, ImageChops, ImageCms
        except ImportError as exc:  # 发行版自带的 Pillow 可能没编 littlecms
            raise Unconvertible(f"没有颜色管理模块：{exc}") from exc
        self.Image, self.Chops, self.Cms = Image, ImageChops, ImageCms
        self.icc = ICC_PATH.read_bytes()
        self._target = ImageCms.getOpenProfile(io.BytesIO(self.icc))
        self._transforms: dict[bytes | None, object] = {}
        self._cache: dict[tuple, list[float]] = {}
        self._black: object | None = None
        self._grays: dict[bytes, list[int | None]] = {}

    def _gray_levels(self, source: bytes | None):
        """源空间里 r = g = b = v 相当于 sRGB 的哪一级灰（下标 v）；None = 在那个配置文件里并不是中性色。

        「中性色只用黑版」的明暗表按 sRGB 建：别的配置文件（线性、伽马 1.8……）要先按它自己的曲线换过来。"""
        if source is None:
            return range(256)
        hit = self._grays.get(source)
        if hit is None:
            ramp = self.Image.new("RGB", (256, 1))
            ramp.putdata([(v, v, v) for v in range(256)])
            try:
                to_srgb = self.Cms.buildTransform(
                    self.Cms.getOpenProfile(io.BytesIO(source)),
                    self.Cms.createProfile("sRGB"),
                    "RGB",
                    "RGB",
                    renderingIntent=_RELATIVE_COLORIMETRIC,
                )
                raw = self.Cms.applyTransform(ramp, to_srgb).tobytes()
            except (self.Cms.PyCMSError, OSError, ValueError) as exc:
                raise Unconvertible(f"源色彩配置文件用不了：{exc}") from exc
            hit = []
            for v in range(256):
                px = raw[3 * v : 3 * v + 3]
                hit.append(round(sum(px) / 3) if max(px) - min(px) <= _NEUTRAL_SPREAD else None)
            self._grays[source] = hit
        return hit

    def _black_curve(self):
        """灰度 → 只用黑版时的 K（0–255 查找表）。

        取与四色转换同样明度（L*）的那一档黑，而不是 `K = 1 − 灰度`：后者在涂布纸上明显偏浅，位图里恰好
        r=g=b 的像素会和旁边差一级的像素分出深浅斑点。单黑版压不到四色黑那么深，所以暗部（膝点以下）
        线性压进「纯 K100 … 膝点」，保住层次；灰度 0 = K100。
        """
        if self._black is None:
            lab = self.Cms.createProfile("LAB")
            to_lab = self.Cms.buildTransform(
                self._target, lab, "CMYK", "LAB", renderingIntent=_RELATIVE_COLORIMETRIC
            )
            ramp = self.Image.new("CMYK", (256, 1))
            ramp.putdata([(0, 0, 0, k) for k in range(256)])
            k_light = self.Cms.applyTransform(ramp, to_lab).getchannel(0).tobytes()
            gray = self.Image.new("RGB", (256, 1))
            gray.putdata([(v, v, v) for v in range(256)])
            four = self.Cms.applyTransform(gray, self._transform(None))
            want = self.Cms.applyTransform(four, to_lab).getchannel(0).tobytes()
            darkest, floor = k_light[255], want[0]
            knee = max(_NEUTRAL_KNEE * 255, darkest)
            table = []
            for light in want:
                if light < knee and knee > floor:
                    light = darkest + (light - floor) * (knee - darkest) / (knee - floor)
                table.append(min(range(256), key=lambda k: (abs(k_light[k] - light), k)))
            table[0], table[255] = 255, 0
            self._black = table
        return self._black

    def _transform(self, source: bytes | None):
        hit = self._transforms.get(source)
        if hit is None:
            try:
                profile = (
                    self.Cms.createProfile("sRGB")
                    if source is None
                    else self.Cms.getOpenProfile(io.BytesIO(source))
                )
                hit = self.Cms.buildTransform(
                    profile,
                    self._target,
                    "RGB",
                    "CMYK",
                    renderingIntent=_RELATIVE_COLORIMETRIC,
                    flags=_BLACK_POINT_COMPENSATION,
                )
            except (self.Cms.PyCMSError, OSError, ValueError) as exc:
                raise Unconvertible(f"源色彩配置文件用不了：{exc}") from exc
            self._transforms[source] = hit
        return hit

    def one(self, rgb, source: bytes | None = None) -> list[float]:
        r, g, b = (min(1.0, max(0.0, float(v))) for v in rgb)
        if max(r, g, b) - min(r, g, b) < _NEUTRAL_TOL:
            level = self._gray_levels(source)[round((r + g + b) / 3 * 255)]
            if level is not None:
                return [0, 0, 0, round(self._black_curve()[level] / 255, 4)]
        key = (source, round(r * 255), round(g * 255), round(b * 255))
        hit = self._cache.get(key)
        if hit is None:
            px = self.Image.new("RGB", (1, 1), key[1:])
            out = self.Cms.applyTransform(px, self._transform(source)).getpixel((0, 0))
            hit = self._cache[key] = [round(v / 255, 4) for v in out]
        return hit

    def image(self, im, source: bytes | None = None):
        """RGB 图 → CMYK 图；r = g = b 的像素只用黑版。"""
        out = self.Cms.applyTransform(im, self._transform(source))
        r, g, b = im.split()
        spread = self.Chops.lighter(self.Chops.difference(r, g), self.Chops.difference(g, b))
        neutral = spread.point(lambda v: 255 if v == 0 else 0)
        levels = self._gray_levels(source)
        if None in levels:
            known = r.point([0 if level is None else 255 for level in levels])
            neutral = self.Chops.darker(neutral, known)
        if neutral.getbbox() is not None:
            zero = self.Image.new("L", im.size, 0)
            black = self._black_curve()
            key = r.point([black[level or 0] for level in levels])
            k_only = self.Image.merge("CMYK", (zero, zero, zero, key))
            out.paste(k_only, mask=neutral)
        return out


def _cal_to_srgb(rgb, params) -> list[float]:
    """CalRGB（Gamma + Matrix，相对它自己的白点）→ sRGB。"""
    gamma = [float(v) for v in params.get("/Gamma", [1, 1, 1])]
    m = [float(v) for v in params.get("/Matrix", [1, 0, 0, 0, 1, 0, 0, 0, 1])]
    wx, wy, wz = (float(v) for v in params["/WhitePoint"])
    a, b, c = (max(0.0, float(v)) ** g for v, g in zip(rgb, gamma))
    x = m[0] * a + m[3] * b + m[6] * c
    y = m[1] * a + m[4] * b + m[7] * c
    z = m[2] * a + m[5] * b + m[8] * c
    # 白点适应到 D65（按 XYZ 缩放：CalRGB 在论文图里极少见，够用且不引入矩阵库）
    x, y, z = x * 0.95047 / wx, y / wy, z * 1.08883 / wz
    linear = (
        3.2404542 * x - 1.5371385 * y - 0.4985314 * z,
        -0.9692660 * x + 1.8760108 * y + 0.0415560 * z,
        0.0556434 * x - 0.2040259 * y + 1.0572252 * z,
    )
    out = []
    for v in linear:
        v = min(1.0, max(0.0, v))
        out.append(12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055)
    # 白点量化误差不该把中性色推进彩色通道；前提是三分量全满确实就是它自己的白点
    white = all(abs(sum(m[i::3]) - w) < 0.01 for i, w in enumerate((wx, wy, wz)))
    if white and max(rgb) - min(rgb) < _NEUTRAL_TOL and len(set(gamma)) == 1:
        out = [sum(out) / 3] * 3
    return out


# ---------------------------------------------------------------------------
# 颜色空间
# ---------------------------------------------------------------------------


class _Space:
    """`kind`：keep（灰 / CMYK，不动）、rgb、cal、indexed（RGB 调色板）、pattern（`base` = 底色空间）。"""

    def __init__(self, kind: str, *, icc=None, cal=None, base=None, hival=0, lookup=b"") -> None:
        self.kind, self.icc, self.cal, self.base = kind, icc, cal, base
        self.hival, self.lookup = hival, lookup

    @property
    def is_rgb(self) -> bool:
        return self.kind in ("rgb", "cal")

    def convert(self, colors: _Colors, comps) -> list[float]:
        if self.kind == "cal":
            return colors.one(_cal_to_srgb([float(v) for v in comps], self.cal))
        return colors.one(comps, self.icc)


_KEEP = _Space("keep")


def _classify(cs, resources=None, depth: int = 0) -> _Space:
    import pikepdf

    if depth > 6:
        raise Unconvertible("颜色空间嵌套过深")
    if isinstance(cs, pikepdf.Name):
        name = str(cs)
        if name in ("/DeviceGray", "/DeviceCMYK"):
            return _KEEP
        if name == "/DeviceRGB":
            return _Space("rgb")
        if name == "/Pattern":
            return _Space("pattern", base=_KEEP)
        named = resources.get("/ColorSpace") if resources is not None else None
        if named is not None and name in named:
            return _classify(named[name], resources, depth + 1)
        raise Unconvertible(f"认不出的颜色空间 {name}")
    if not isinstance(cs, pikepdf.Array) or len(cs) < 1:
        raise Unconvertible("认不出的颜色空间")
    head = str(cs[0])
    if head in ("/DeviceGray", "/DeviceCMYK", "/CalGray"):
        return _KEEP
    if head == "/DeviceRGB":
        return _Space("rgb")
    if head == "/ICCBased":
        n = int(cs[1].get("/N", 0))
        if n in (1, 4):
            return _KEEP
        data = cs[1].read_bytes()
        if n != 3 or data[16:20] != b"RGB ":
            raise Unconvertible("不是 RGB 的三通道 ICC 颜色空间")
        return _Space("rgb", icc=data)
    if head == "/CalRGB":
        return _Space("cal", cal=cs[1])
    if head == "/Pattern":
        base = _classify(cs[1], resources, depth + 1) if len(cs) > 1 else _KEEP
        return _Space("pattern", base=base)
    if head == "/Indexed":
        base = _classify(cs[1], resources, depth + 1)
        if base.kind == "keep":
            return _KEEP
        if not base.is_rgb:
            raise Unconvertible("认不出的索引颜色空间")
        hival = int(cs[2])
        lookup = cs[3]
        data = lookup.read_bytes() if isinstance(lookup, pikepdf.Stream) else bytes(lookup)
        if len(data) < 3 * (hival + 1):
            raise Unconvertible("索引调色板长度不够")
        return _Space("indexed", base=base, hival=hival, lookup=data)
    if head in ("/Separation", "/DeviceN"):
        if _classify(cs[2], resources, depth + 1).kind == "keep":
            return _KEEP  # 专色的替代色已是灰 / CMYK
        raise Unconvertible("专色的替代色是 RGB")
    raise Unconvertible(f"认不出的颜色空间 {head}")


def _cmyk_space(space: _Space, colors: _Colors, pdf):
    """RGB 系颜色空间换成什么对象；不用换回 None。"""
    import pikepdf

    if space.is_rgb:
        return pikepdf.Name.DeviceCMYK
    if space.kind == "pattern" and space.base.is_rgb:
        return pikepdf.Array([pikepdf.Name.Pattern, pikepdf.Name.DeviceCMYK])
    if space.kind == "indexed":
        table = bytearray()
        for i in range(space.hival + 1):
            comps = [v / 255 for v in space.lookup[3 * i : 3 * i + 3]]
            table += bytes(round(v * 255) for v in space.base.convert(colors, comps))
        return pikepdf.Array(
            [
                pikepdf.Name.Indexed,
                pikepdf.Name.DeviceCMYK,
                space.hival,
                pikepdf.String(bytes(table)),
            ]
        )
    return None


# ---------------------------------------------------------------------------
# 渐变函数
# ---------------------------------------------------------------------------


def _bits(data: bytes, pos: int, width: int) -> int:
    first, last = pos // 8, (pos + width + 7) // 8
    if last > len(data):
        raise Unconvertible("数据流长度不够")
    chunk = int.from_bytes(data[first:last], "big")
    return (chunk >> ((last - first) * 8 - pos % 8 - width)) & ((1 << width) - 1)


def _evaluate(fn, x: float) -> list[float]:
    """一元 PDF 函数（0 采样 / 2 指数 / 3 拼接，或它们的数组）在 x 处的值。"""
    import pikepdf

    if isinstance(fn, pikepdf.Array):
        return [v for part in fn for v in _evaluate(part, x)]
    kind = int(fn["/FunctionType"])
    d0, d1 = float(fn["/Domain"][0]), float(fn["/Domain"][1])
    if len(fn["/Domain"]) != 2:
        raise Unconvertible("多元渐变函数")
    x = min(d1, max(d0, x))
    if kind == 2:
        n = float(fn["/N"])
        c0 = [float(v) for v in fn.get("/C0", [0])]
        c1 = [float(v) for v in fn.get("/C1", [1])]
        out = [a + (x**n) * (b - a) for a, b in zip(c0, c1)]
    elif kind == 3:
        bounds = [float(v) for v in fn["/Bounds"]]
        parts = fn["/Functions"]
        i = 0
        while i < len(bounds) and x >= bounds[i]:
            i += 1
        lo = d0 if i == 0 else bounds[i - 1]
        hi = d1 if i == len(bounds) else bounds[i]
        e0, e1 = float(fn["/Encode"][2 * i]), float(fn["/Encode"][2 * i + 1])
        out = _evaluate(parts[i], e0 if hi == lo else e0 + (x - lo) * (e1 - e0) / (hi - lo))
    elif kind == 0:
        size = int(fn["/Size"][0])
        bps = int(fn["/BitsPerSample"])
        rng = [float(v) for v in fn["/Range"]]
        n_out = len(rng) // 2
        enc = [float(v) for v in fn.get("/Encode", [0, size - 1])]
        dec = [float(v) for v in fn.get("/Decode", rng)]
        data = fn.read_bytes()
        t = enc[0] + (x - d0) * (enc[1] - enc[0]) / (d1 - d0 or 1)
        t = min(size - 1, max(0.0, t))
        i0 = int(math.floor(t))
        i1 = min(size - 1, i0 + 1)
        top = (1 << bps) - 1
        out = []
        for j in range(n_out):
            a = _bits(data, (i0 * n_out + j) * bps, bps)
            b = _bits(data, (i1 * n_out + j) * bps, bps)
            v = (a + (t - i0) * (b - a)) / top
            out.append(dec[2 * j] + v * (dec[2 * j + 1] - dec[2 * j]))
    else:
        raise Unconvertible(f"渐变函数类型 {kind}")
    if "/Range" in fn:
        rng = [float(v) for v in fn["/Range"]]
        out = [min(rng[2 * j + 1], max(rng[2 * j], v)) for j, v in enumerate(out)]
    return out


def _sampled(pdf, colors: _Colors, fn, space: _Space, domain, count: int):
    import pikepdf

    d0, d1 = float(domain[0]), float(domain[1])
    data = bytearray()
    for i in range(count):
        comps = _evaluate(fn, d0 + (d1 - d0) * i / (count - 1))
        if len(comps) != 3:
            raise Unconvertible("渐变函数的分量数与颜色空间不符")
        data += bytes(round(v * 255) for v in space.convert(colors, comps))
    stream = pikepdf.Stream(pdf, zlib.compress(bytes(data)))
    stream.Filter = pikepdf.Name.FlateDecode
    stream.FunctionType = 0
    stream.Domain = [d0, d1]
    stream.Range = [0, 1] * 4
    stream.Size = [count]
    stream.BitsPerSample = 8
    return pdf.make_indirect(stream)


def _convert_function(pdf, colors: _Colors, fn, space: _Space, domain, depth: int = 0):
    """RGB 渐变函数 → CMYK 采样函数。拼接函数保留分段点（硬色阶不糊），逐段重采样。"""
    import pikepdf

    if depth > 6:
        raise Unconvertible("渐变函数嵌套过深")
    if isinstance(fn, pikepdf.Array):
        return _sampled(pdf, colors, fn, space, domain, _SHADING_SAMPLES)
    if int(fn["/FunctionType"]) == 3:
        return pikepdf.Dictionary(
            FunctionType=3,
            Domain=fn["/Domain"],
            Bounds=fn["/Bounds"],
            Encode=fn["/Encode"],
            Functions=[
                _convert_function(pdf, colors, sub, space, sub["/Domain"], depth + 1)
                for sub in fn["/Functions"]
            ],
        )
    count = _SUBFUNCTION_SAMPLES if depth else _SHADING_SAMPLES
    return _sampled(pdf, colors, fn, space, fn["/Domain"], count)


def _convert_mesh(colors: _Colors, shading, space: _Space) -> tuple[bytes, list]:
    """网格渐变（4–7 型）逐点换色：坐标位原样搬，颜色写成 8 位 CMYK。回 (数据, Decode)。"""
    kind = int(shading["/ShadingType"])
    bpc = int(shading["/BitsPerCoordinate"])
    bpv = int(shading["/BitsPerComponent"])
    bpf = int(shading["/BitsPerFlag"]) if kind != 5 else 0
    decode = [float(v) for v in shading["/Decode"]]
    if len(decode) != 10:
        raise Unconvertible("网格渐变的分量数与颜色空间不符")
    data = shading.read_bytes()
    out = bytearray()
    pos = 0
    total = len(data) * 8
    top = (1 << bpv) - 1
    # 每个记录至少要这么多位；不足的尾巴是填充
    minimum = bpf + 2 * bpc + 3 * bpv if kind in (4, 5) else bpf + 16 * bpc + 6 * bpv
    while total - pos >= minimum:
        flag = _bits(data, pos, bpf) if bpf else 0
        pos += bpf
        if kind in (4, 5):
            points, n_colors = 1, 1
        else:
            points = (12 if kind == 6 else 16) - (4 if flag & 3 else 0)
            n_colors = 2 if flag & 3 else 4
        acc, n = flag, bpf
        for _ in range(points * 2):
            acc = (acc << bpc) | _bits(data, pos, bpc)
            pos += bpc
            n += bpc
        for _ in range(n_colors):
            comps = []
            for j in range(3):
                lo, hi = decode[4 + 2 * j], decode[5 + 2 * j]
                comps.append(lo + _bits(data, pos, bpv) / top * (hi - lo))
                pos += bpv
            for v in space.convert(colors, comps):
                acc = (acc << 8) | round(v * 255)
                n += 8
        pad = -n % 8
        out += (acc << pad).to_bytes((n + pad) // 8, "big")
        pos += -pos % 8
    return bytes(out), decode[:4] + [0.0, 1.0] * 4


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------


class _Pdf:
    def __init__(self, pdf, colors: _Colors, check: Callable[[], None]) -> None:
        self.pdf, self.colors, self.check = pdf, colors, check
        self.seen: set = set()
        #: 没有自带资源表的内容流 → 第一次遇到它时调用处的颜色空间表
        self.borrowed: dict = {}
        #: (写回目标, 资源, 是不是页面内容流)
        self.streams: list[tuple[object, object, bool]] = []
        self.images: list = []
        self.shadings: list = []
        self.spaces: list[tuple[object, str, object]] = []  # (ColorSpace 资源字典, 名, 资源)
        self.groups: list = []
        self.inline = 0

    def _first(self, obj) -> bool:
        # 直接对象没有身份（每次取到的都是新的包装，`id` 会重用），不去重：里面的间接对象自会挡住重复与成环
        if not obj.is_indirect:
            return True
        if obj.objgen in self.seen:
            return False
        self.seen.add(obj.objgen)
        return True

    def own_resources(self, obj, caller):
        """内容流用的资源表。没有自带的按调用处解释；几处调用的颜色空间表不同，就没有唯一的读法。"""
        if "/Resources" in obj:
            return obj["/Resources"]
        spaces = caller.get("/ColorSpace") if caller is not None else None
        if obj.is_indirect:
            first = self.borrowed.setdefault(obj.objgen, spaces)
            if (first is None) != (spaces is None) or (first is not None and first != spaces):
                raise Unconvertible("没有资源表的内容流被几处不同的颜色空间引用")
        return caller

    # -- 第一遍：找出所有要动的对象（不改任何东西） --------------------------
    def collect(self) -> None:
        for page in self.pdf.pages:
            self.check()
            resources = page.resources
            self.streams.append((page, resources, True))
            self.resources(resources)
            self.group(page.obj)
            if "/Thumb" in page.obj:
                del page.obj["/Thumb"]
            for annot in page.obj.get("/Annots", []):
                self.annotation(annot, resources)

    def group(self, holder) -> None:
        group = holder.get("/Group")
        if group is not None and "/CS" in group:
            space = _classify(group["/CS"])
            if space.is_rgb:
                self.groups.append(group)
            elif space.kind != "keep":
                raise Unconvertible("透明组的颜色空间认不出")

    def annotation(self, annot, resources) -> None:
        import pikepdf

        for key in ("/C", "/IC"):
            value = annot.get(key)
            if value is not None and len(value) == 3:
                annot[key] = pikepdf.Array(self.colors.one([float(v) for v in value]))
        mk = annot.get("/MK")
        if mk is not None:
            for key in ("/BC", "/BG"):
                if key in mk and len(mk[key]) == 3:
                    mk[key] = pikepdf.Array(self.colors.one([float(v) for v in mk[key]]))
        if "/DA" in annot and b" rg" in bytes(annot["/DA"]).lower():
            raise Unconvertible("表单域的缺省外观是 RGB")
        appearance = annot.get("/AP")
        if appearance is None:
            return
        for entry in appearance.values():
            if isinstance(entry, pikepdf.Stream):
                self.form(entry, resources)
            else:
                for state in entry.values():
                    self.form(state, resources)

    def form(self, form, parent) -> None:
        resources = self.own_resources(form, parent)
        if not self._first(form):
            return
        if "/Ref" in form or "/OPI" in form:
            raise Unconvertible("引用型表单对象")
        self.streams.append((form, resources, False))
        self.resources(resources)
        self.group(form)

    def resources(self, res) -> None:
        import pikepdf

        if res is None or not self._first(res):
            return
        self.check()
        spaces = res.get("/ColorSpace")
        if spaces is not None:
            for name in list(spaces.keys()):
                if name in ("/DefaultRGB", "/DefaultGray", "/DefaultCMYK"):
                    raise Unconvertible("资源里重定义了设备颜色空间")
                self.spaces.append((spaces, name, res))
        for xobject in dict(res.get("/XObject", {})).values():
            subtype = str(xobject.get("/Subtype", ""))
            if subtype == "/Form":
                self.form(xobject, res)
            elif subtype == "/Image":
                if self._first(xobject):
                    self.images.append((xobject, res))
            else:
                raise Unconvertible(f"外部对象类型 {subtype}")
        for pattern in dict(res.get("/Pattern", {})).values():
            tiling = int(pattern["/PatternType"]) == 1
            own = self.own_resources(pattern, res) if tiling else None
            if not self._first(pattern):
                continue
            if tiling:
                self.streams.append((pattern, own, False))
                self.resources(own)
            else:
                self.shading(pattern["/Shading"], res)
                self.extgstate(pattern.get("/ExtGState"), res)
        for shading in dict(res.get("/Shading", {})).values():
            self.shading(shading, res)
        for state in dict(res.get("/ExtGState", {})).values():
            self.extgstate(state, res)
        for font in dict(res.get("/Font", {})).values():
            if str(font.get("/Subtype", "")) != "/Type3":
                continue
            own = self.own_resources(font, res)
            if self._first(font):
                for proc in font["/CharProcs"].values():
                    if isinstance(proc, pikepdf.Stream) and self._first(proc):
                        self.streams.append((proc, own, False))
                self.resources(own)

    def shading(self, shading, res) -> None:
        if self._first(shading):
            self.shadings.append((shading, res))

    def extgstate(self, state, res) -> None:
        import pikepdf

        if state is None or not self._first(state):
            return
        blend = state.get("/BM")
        if blend is not None:
            names = blend if isinstance(blend, pikepdf.Array) else [blend]
            if str(names[0]) not in _BLEND_OK:
                raise Unconvertible(f"混合模式 {names[0]}")
        if bool(state.get("/OP", False)) or bool(state.get("/op", False)):
            raise Unconvertible("叠印")
        for key in ("/TR", "/TR2"):
            if key in state and str(state[key]) not in ("/Identity", "/Default"):
                raise Unconvertible("传递函数")
        if "/Font" in state:
            raise Unconvertible("图形状态里指定字体")
        mask = state.get("/SMask")
        if isinstance(mask, pikepdf.Dictionary):
            form = mask["/G"]
            if str(mask.get("/S", "")) == "/Luminosity":
                # 亮度蒙版里换色会改变蒙版本身：里面必须本来就没有 RGB
                if _form_has_rgb(form, res):
                    raise Unconvertible("亮度蒙版里有 RGB")
                return
            self.form(form, res)

    # -- 第二遍：改内容流（按原资源解释颜色） --------------------------------
    def rewrite(self) -> list:
        import pikepdf

        writes = []
        for target, resources, is_page in self.streams:
            self.check()
            instructions = list(pikepdf.parse_content_stream(target))
            changed, out = self.operators(instructions, resources, is_page)
            if changed:
                writes.append((target, is_page, pikepdf.unparse_content_stream(out)))
        return writes

    def operators(self, instructions, resources, is_page):
        import pikepdf

        Op = pikepdf.Operator
        # 页面从 DeviceGray 起步；表单 / 图案继承调用处的颜色空间，这里不知道
        initial = _KEEP if is_page else None
        state = {"f": initial, "s": initial}
        stack: list[dict] = []
        out, changed = [], False
        for item in instructions:
            if isinstance(item, pikepdf.ContentStreamInlineImage):
                replaced = self.inline_image(item, resources)
                if replaced is None:
                    out.append(item)
                else:
                    out.append(replaced)
                    changed = True
                continue
            operands, op = list(item.operands), str(item.operator)
            side = "s" if op in ("RG", "G", "K", "CS", "SC", "SCN") else "f"
            if op == "q":
                stack.append(dict(state))
            elif op == "Q":
                if stack:
                    state = stack.pop()
            elif op in ("rg", "RG"):
                state[side] = _KEEP
                new = self.colors.one([float(v) for v in operands])
                out.append((new, Op("K" if op == "RG" else "k")))
                changed = True
                continue
            elif op in ("g", "G", "k", "K"):
                state[side] = _KEEP
            elif op in ("cs", "CS"):
                state[side] = _classify(operands[0], resources)
                if str(operands[0]) == "/DeviceRGB":
                    out.append(([pikepdf.Name.DeviceCMYK], Op(op)))
                    changed = True
                    continue
            elif op in ("sc", "scn", "SC", "SCN"):
                space = state[side]
                if space is None:
                    raise Unconvertible("颜色空间继承自调用处")
                if space.is_rgb:
                    out.append((space.convert(self.colors, operands[:3]), Op(op)))
                    changed = True
                    continue
                if space.kind == "pattern" and space.base.is_rgb and len(operands) == 4:
                    new = space.base.convert(self.colors, operands[:3])
                    out.append(([*new, operands[3]], Op(op)))
                    changed = True
                    continue
            out.append(item)
        return changed, out

    def inline_image(self, item, resources):
        """RGB 的行内图改写成外部图像对象（之后与其它图片一起换色）；灰 / CMYK / 蒙版回 None。"""
        import pikepdf

        image = item.iimage
        if image.image_mask:
            return None
        cs = image.obj.get("/ColorSpace")
        if cs is None:
            raise Unconvertible("行内图没有颜色空间")
        space = _classify(cs, resources)
        if space.kind == "keep":
            return None
        # 下面按 DeviceRGB 抽成图像对象：带自己的配置文件 / 校准参数的不能这么读，整份不转
        if space.kind != "rgb" or space.icc is not None:
            raise Unconvertible("行内图用了 DeviceRGB 以外的颜色空间")
        if "/Decode" in image.obj or "/DecodeParms" in image.obj:
            raise Unconvertible("认不出的行内图")
        if image.filters not in ([], ["/FlateDecode"]):
            raise Unconvertible("行内图的压缩方式认不出")
        # `unparse()` = `BI…ID\n<原数据>EI`，各版本 pikepdf 都有（`read_raw_bytes` 要 10.17，`read_bytes` 对
        # 小于 3 pt 的图会抛错）
        data = image.unparse().split(b"\nID\n", 1)[1][:-2]
        need = image.width * image.height * 3
        if image.filters:
            data = zlib.decompressobj().decompress(data, need)
        if len(data) < need:
            raise Unconvertible("行内图数据长度不够")
        stream = pikepdf.Stream(self.pdf, zlib.compress(data[:need]))
        stream.Filter = pikepdf.Name.FlateDecode
        stream.Type = pikepdf.Name.XObject
        stream.Subtype = pikepdf.Name.Image
        stream.Width, stream.Height = image.width, image.height
        stream.BitsPerComponent = image.bits_per_component
        stream.ColorSpace = pikepdf.Name.DeviceRGB
        stream = self.pdf.make_indirect(stream)
        if resources is None:
            raise Unconvertible("行内图所在的内容流没有资源表")
        if "/XObject" not in resources:
            resources["/XObject"] = pikepdf.Dictionary()
        self.inline += 1
        name = f"/TvInline{self.inline}"
        resources["/XObject"][name] = stream
        self.images.append((stream, resources))
        return ([pikepdf.Name(name)], pikepdf.Operator("Do"))

    # -- 第三遍：图片、渐变、颜色空间资源、透明组 ------------------------------
    def apply(self, writes: list) -> None:
        import pikepdf

        for image, resources in self.images:
            self.check()
            self.image(image, resources)
        for shading, resources in self.shadings:
            self.check()
            self.shade(shading, resources)
        # 先全部按原样算出新值再写：同一张表里一项可能引用另一项
        new_spaces = [
            (table, name, _cmyk_space(_classify(table[name], res), self.colors, self.pdf))
            for table, name, res in self.spaces
        ]
        for table, name, value in new_spaces:
            if value is not None:
                table[name] = value
        for group in self.groups:
            group["/CS"] = pikepdf.Name.DeviceCMYK
        for target, is_page, data in writes:
            if is_page:
                target.obj["/Contents"] = self.pdf.make_indirect(
                    pikepdf.Stream(self.pdf, zlib.compress(data), Filter=pikepdf.Name.FlateDecode)
                )
            else:
                target.write(zlib.compress(data), filter=pikepdf.Name.FlateDecode)

    def image(self, obj, resources) -> None:
        import pikepdf

        if bool(obj.get("/ImageMask", False)):
            return
        if "/ColorSpace" not in obj:
            raise Unconvertible("图片没有声明颜色空间")
        space = _classify(obj["/ColorSpace"], resources)
        smask = obj.get("/SMask")
        if smask is not None and "/Matte" in smask:
            raise Unconvertible("带预乘底色的软蒙版")
        if "/Alternates" in obj:
            del obj["/Alternates"]
        if space.kind == "keep":
            return
        if isinstance(obj.get("/Mask"), pikepdf.Array):
            raise Unconvertible("按颜色抠图的图片")
        if space.kind == "indexed":
            obj["/ColorSpace"] = _cmyk_space(space, self.colors, self.pdf)
            return
        if not space.is_rgb or space.kind == "cal":
            raise Unconvertible("认不出的图片颜色空间")
        width, height = int(obj["/Width"]), int(obj["/Height"])
        if int(obj.get("/BitsPerComponent", 0)) != 8:
            raise Unconvertible("不是 8 位的 RGB 图片")
        filters = obj.get("/Filter")
        names = (
            []
            if filters is None
            else [str(f) for f in filters]
            if isinstance(filters, pikepdf.Array)
            else [str(filters)]
        )
        Image = self.colors.Image
        if names and names[-1] == "/DCTDecode":
            parms = obj.get("/DecodeParms")
            for p in parms if isinstance(parms, pikepdf.Array) else [parms]:
                if isinstance(p, pikepdf.Dictionary) and "/ColorTransform" in p:
                    raise Unconvertible("JPEG 指定了颜色变换")
            raw = obj.read_raw_bytes()
            if names == ["/FlateDecode", "/DCTDecode"]:
                raw = zlib.decompress(raw)
            elif names != ["/DCTDecode"]:
                raise Unconvertible("图片的压缩方式认不出")
            with Image.open(io.BytesIO(raw)) as src:
                if src.mode != "RGB" or src.size != (width, height):
                    raise Unconvertible("JPEG 与图片字典对不上")
                im = src.convert("RGB")
        else:
            data = obj.read_bytes()
            if len(data) < width * height * 3:
                raise Unconvertible("图片数据长度不够")
            im = Image.frombytes("RGB", (width, height), data[: width * height * 3])
        decode = obj.get("/Decode")
        if decode is not None:
            d = [float(v) for v in decode]
            if d != [0, 1, 0, 1, 0, 1]:
                bands = [
                    band.point(
                        [
                            round(255 * (d[2 * i] + v / 255 * (d[2 * i + 1] - d[2 * i])))
                            for v in range(256)
                        ]
                    )
                    for i, band in enumerate(im.split())
                ]
                im = Image.merge("RGB", bands)
        out = self.colors.image(im, space.icc)
        obj.write(zlib.compress(out.tobytes()), filter=pikepdf.Name.FlateDecode)
        obj["/ColorSpace"] = pikepdf.Name.DeviceCMYK
        for key in ("/Decode", "/DecodeParms"):
            if key in obj:
                del obj[key]

    def shade(self, shading, resources) -> None:
        import pikepdf

        space = _classify(shading["/ColorSpace"], resources)
        if space.kind == "keep":
            return
        if not space.is_rgb:
            raise Unconvertible("认不出的渐变颜色空间")
        kind = int(shading["/ShadingType"])
        if "/Function" in shading:
            if kind == 1:
                raise Unconvertible("二元函数渐变")
            fn = shading["/Function"]
            domain = shading.get("/Domain") if kind in (2, 3) else None
            if domain is None:
                domain = fn[0]["/Domain"] if isinstance(fn, pikepdf.Array) else fn["/Domain"]
            shading["/Function"] = _convert_function(self.pdf, self.colors, fn, space, domain)
        elif kind in (4, 5, 6, 7):
            data, decode = _convert_mesh(self.colors, shading, space)
            shading.write(zlib.compress(data), filter=pikepdf.Name.FlateDecode)
            shading["/BitsPerComponent"] = 8
            shading["/Decode"] = decode
        else:
            raise Unconvertible(f"渐变类型 {kind}")
        shading["/ColorSpace"] = pikepdf.Name.DeviceCMYK
        if "/Background" in shading:
            shading["/Background"] = space.convert(self.colors, list(shading["/Background"]))


# ---------------------------------------------------------------------------
# 核验（独立于上面的遍历：只看成品里还剩什么）
# ---------------------------------------------------------------------------


def _content_has_rgb(target, resources=None) -> bool:
    import pikepdf

    for item in pikepdf.parse_content_stream(target):
        if isinstance(item, pikepdf.ContentStreamInlineImage):
            image = item.iimage
            if image.image_mask:
                continue
            cs = image.obj.get("/ColorSpace")
            if cs is None or _classify(cs, resources).kind != "keep":
                return True
            continue
        op = str(item.operator)
        if op in ("rg", "RG"):
            return True
        if op in ("cs", "CS") and str(item.operands[0]) == "/DeviceRGB":
            return True
    return False


def _value_has_rgb(value, depth: int = 0) -> bool:
    """直接对象树里有没有 RGB 系颜色空间（间接子对象另在 `pdf.objects` 里轮到它）。"""
    import pikepdf

    if depth > 20:
        return False
    if isinstance(value, pikepdf.Name):
        return str(value) in ("/DeviceRGB", "/CalRGB", "/Lab", "/DefaultRGB")
    if isinstance(value, pikepdf.Array):
        if len(value) == 2 and str(value[0]) == "/ICCBased":
            return int(value[1].get("/N", 0)) == 3
        children = list(value)
    elif isinstance(value, (pikepdf.Dictionary, pikepdf.Stream)):
        children = []
        for key, child in value.items():
            if key == "/DefaultRGB":
                return True
            children.append(child)
    else:
        return False
    return any(
        _value_has_rgb(child, depth + 1)
        for child in children
        if not getattr(child, "is_indirect", False)
    )


def _form_has_rgb(form, parent, seen: set | None = None) -> bool:
    import pikepdf

    seen = set() if seen is None else seen
    if form.objgen in seen:
        return False
    seen.add(form.objgen)
    res = form.get("/Resources", parent)
    if _content_has_rgb(form, res) or _value_has_rgb(form.get("/Group", pikepdf.Array())):
        return True
    if res is None:
        return False
    for xobject in dict(res.get("/XObject", {})).values():
        if str(xobject.get("/Subtype", "")) == "/Form":
            if _form_has_rgb(xobject, res, seen):
                return True
        elif "/ColorSpace" in xobject and _classify(xobject["/ColorSpace"], res).kind != "keep":
            return True
    for key in ("/Pattern", "/Shading", "/ColorSpace"):
        for item in dict(res.get(key, {})).values():
            if _value_has_rgb(item):
                return True
    return False


def residual_rgb(pdf) -> list[str]:
    """成品里还剩的 RGB 写法（空 = 一处不剩）。"""
    import pikepdf

    found: list[str] = []
    for obj in pdf.objects:
        if not isinstance(obj, (pikepdf.Dictionary, pikepdf.Stream, pikepdf.Array)):
            continue
        if _value_has_rgb(obj):
            found.append(f"space:{obj.objgen[0]}")
        if not isinstance(obj, (pikepdf.Dictionary, pikepdf.Stream)):
            continue
        if isinstance(obj, pikepdf.Stream) and (
            str(obj.get("/Subtype", "")) == "/Form" or obj.get("/PatternType") == 1
        ):
            if _content_has_rgb(obj, obj.get("/Resources")):
                found.append(f"stream:{obj.objgen[0]}")
        if "/CharProcs" in obj:
            for proc in obj["/CharProcs"].values():
                if _content_has_rgb(proc, obj.get("/Resources")):
                    found.append(f"glyph:{obj.objgen[0]}")
        if "/Rect" in obj and any(k in obj and len(obj[k]) == 3 for k in ("/C", "/IC")):
            found.append(f"annot:{obj.objgen[0]}")
    for n, page in enumerate(pdf.pages, 1):
        if _content_has_rgb(page, page.resources):
            found.append(f"page:{n}")
    return found


def signature(pdf) -> tuple:
    """换色前后必须一样的部分：页数与页框、每个内容流里的文字绘制指令、字体与字体程序。"""
    import pikepdf

    pages = [
        tuple(str(page.obj.get(k, "")) for k in ("/MediaBox", "/CropBox", "/Rotate"))
        for page in pdf.pages
    ]
    text: list[str] = []
    fonts: list[str] = []
    for obj in pdf.objects:
        if isinstance(obj, pikepdf.Stream) and str(obj.get("/Subtype", "")) == "/Form":
            text.append(_text_digest(obj))
        if isinstance(obj, pikepdf.Dictionary) and str(obj.get("/Type", "")) == "/Font":
            fonts.append(f"{obj.get('/BaseFont', '')} {obj.get('/Subtype', '')}")
        if isinstance(obj, pikepdf.Dictionary) and str(obj.get("/Type", "")) == "/FontDescriptor":
            for key in ("/FontFile", "/FontFile2", "/FontFile3"):
                if key in obj:
                    fonts.append(hashlib.sha256(obj[key].read_bytes()).hexdigest())
    for page in pdf.pages:
        text.append(_text_digest(page))
    return tuple(pages), tuple(sorted(text)), tuple(sorted(fonts))


def _text_digest(target) -> str:
    import pikepdf

    digest = hashlib.sha256()
    for item in pikepdf.parse_content_stream(target):
        if isinstance(item, pikepdf.ContentStreamInlineImage):
            continue
        op = str(item.operator)
        if op in _TEXT_SHOW or op in ("Tf", "Tm", "Td", "TD", "T*", "Tr"):
            digest.update(pikepdf.unparse_content_stream([item]))
            digest.update(b"\n")
    return digest.hexdigest()


def _add_output_intent(pdf, icc: bytes) -> None:
    import pikepdf

    profile = pikepdf.Stream(pdf, zlib.compress(icc), Filter=pikepdf.Name.FlateDecode, N=4)
    intent = pikepdf.Dictionary(
        Type=pikepdf.Name.OutputIntent,
        S=pikepdf.Name.GTS_PDFX,
        OutputConditionIdentifier=pikepdf.String(OUTPUT_CONDITION),
        RegistryName=pikepdf.String("http://www.color.org"),
        Info=pikepdf.String("ISO Coated v2 300% (basICColor)"),
        DestOutputProfile=pdf.make_indirect(profile),
    )
    pdf.Root["/OutputIntents"] = pikepdf.Array([pdf.make_indirect(intent)])


def convert_pdf(src: Path, dst: Path, *, check: Callable[[], None] = _noop) -> None:
    """`src` → CMYK 的 `dst`。任何认不出的写法都抛异常，此时 `dst` 不可用、`src` 原样。"""
    import pikepdf

    from .pdfsemantic import TEXT_ATTACHMENT, attach_canvas_text, read_canvas_text

    colors = _Colors()
    with pikepdf.open(src) as pdf:
        before = signature(pdf)
        # 画布文字附件带页面指纹：换色前核对得上的，换色后按新页面重算一次
        texts = read_canvas_text(pdf) if TEXT_ATTACHMENT in pdf.attachments else None
        work = _Pdf(pdf, colors, check)
        work.collect()
        work.apply(work.rewrite())
        _add_output_intent(pdf, colors.icc)
        if texts is not None:
            del pdf.attachments[TEXT_ATTACHMENT]
            attach_canvas_text(pdf, texts)
        check()
        pdf.save(
            str(dst),
            object_stream_mode=pikepdf.ObjectStreamMode.disable,
            compress_streams=False,
            deterministic_id=True,
            min_version="1.5",
        )
    with pikepdf.open(dst) as out:
        left = residual_rgb(out)
        if left:
            raise Unconvertible(f"转换后仍有 RGB：{left[:5]}")
        if signature(out) != before:
            raise Unconvertible("转换后页面、文字或字体变了")
        if texts is not None and read_canvas_text(out) != texts:
            raise Unconvertible("转换后画布文字附件对不上")


# ---------------------------------------------------------------------------
# TIFF
# ---------------------------------------------------------------------------


def _tiff_tags(fh) -> dict[int, list]:
    """第一个 IFD 里的整数 / 有理数标签（只读头与 IFD，不把像素读进内存）。"""
    fh.seek(0)
    head = fh.read(8)
    if head[:4] != b"II*\x00":
        raise Unconvertible("不是小端 TIFF")
    fh.seek(struct.unpack("<I", head[4:])[0])
    (n,) = struct.unpack("<H", fh.read(2))
    entries = fh.read(12 * n)
    tags: dict[int, list] = {}
    for i in range(n):
        tag, typ, count = struct.unpack("<HHI", entries[12 * i : 12 * i + 8])
        if typ not in (3, 4, 5):
            continue
        size = {3: 2, 4: 4, 5: 8}[typ] * count
        raw = entries[12 * i + 8 : 12 * i + 12]
        if size > 4:
            fh.seek(struct.unpack("<I", raw)[0])
            raw = fh.read(size)
        if typ == 5:
            pairs = struct.unpack(f"<{2 * count}I", raw[:size])
            tags[tag] = [pairs[k] / (pairs[k + 1] or 1) for k in range(0, 2 * count, 2)]
        else:
            tags[tag] = list(struct.unpack(f"<{count}{'H' if typ == 3 else 'I'}", raw[:size]))
    return tags


def convert_tiff(src: Path, dst: Path, *, check: Callable[[], None] = _noop) -> None:
    """本应用写出的 RGB / RGBA TIFF（Deflate 条带）→ CMYK TIFF。透明像素先按白底合成；密度与压缩不变。"""
    from .. import tiffwrite

    colors = _Colors()
    Image = colors.Image
    with open(src, "rb") as fh:
        tags = _tiff_tags(fh)
        width, height = tags[256][0], tags[257][0]
        channels = tags[277][0]
        if channels not in (3, 4) or tags.get(259, [0])[0] != tiffwrite.COMPRESSION_DEFLATE:
            raise Unconvertible("认不出的 TIFF")
        inch = tags.get(296, [1])[0] == tiffwrite.RESUNIT_INCH
        writer = tiffwrite.TiffStreamWriter(
            dst,
            width,
            height,
            4,
            dpi=tags[282][0] if inch else None,
            dpi_y=tags[283][0] if inch else None,
            cmyk_icc=colors.icc,
        )
        try:
            done = 0
            for offset, count in zip(tags[273], tags[279]):
                check()
                fh.seek(offset)
                data = zlib.decompress(fh.read(count))
                rows = min(tags[278][0], height - done)
                mode = "RGB" if channels == 3 else "RGBA"
                im = Image.frombytes(mode, (width, rows), data)
                if channels == 4:
                    white = Image.new("RGBA", im.size, (255, 255, 255, 255))
                    im = Image.alpha_composite(white, im).convert("RGB")
                writer.feed(colors.image(im).tobytes(), rows)
                done += rows
            writer.close()
        except BaseException:
            writer.abort()
            raise


# ---------------------------------------------------------------------------
# 成品结论
# ---------------------------------------------------------------------------


def measure(path: Path, fmt: str) -> str:
    """打开成品看它到底是什么：`cmyk` 或 `rgb`。读不出、剩一处 RGB、没有输出意图都算 `rgb`。"""
    try:
        if fmt == "pdf":
            import pikepdf

            with pikepdf.open(path) as pdf:
                intents = pdf.Root.get("/OutputIntents")
                ok = (
                    intents is not None
                    and int(intents[0]["/DestOutputProfile"]["/N"]) == 4
                    and not residual_rgb(pdf)
                )
        elif fmt == "tiff":
            with open(path, "rb") as fh:
                tags = _tiff_tags(fh)
            ok = tags.get(262) == [5] and tags.get(277) == [4]
        else:
            ok = False
    except Exception:  # noqa: BLE001 —— 量不出就不说是 CMYK
        return "rgb"
    return "cmyk" if ok else "rgb"
