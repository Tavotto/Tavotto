"""参考图复刻（ADR 0223 §四）：接收参考图、结构清单、对照图、交付说明——**纯引擎侧、可核对**，不靠提示词里的「请别存盘」。

- **接收**（`intake`）：按**内容**认格式（PNG / JPEG / WebP / SVG / PDF 首页，不看后缀），体积缺省上限 `MAX_BYTES`（10 MB，超了给一句人话提示）；
  位图解码后**重新生成一张干净的 PNG**（方向按 EXIF 摆正、透明垫白底、不带 EXIF / GPS / 色彩配置 / 文字块，长边缩到 `REF_LONG_EDGE`），所以位置信息
  在结构上带不出去；`exif_removed` / `gps_removed` 只告诉你「原图里有过」，不含任何值。SVG 先过 ADR 0189 的受限解析器（`svgcheck.parse_svg(tolerant=True)`，与导入同一个：编辑器私有命名空间 / metadata 放过，
  脚本 / 外链 / 实体 / `foreignObject` / 事件属性一律拒）；渲染栈不认渐变，渐变引用换成中间色标的纯色（`gradient_flattened`）；再用 rendercore 画成图，**只当图片看，不执行**。PDF 只取首页，直接读用户那份文件、不复制。
- **只在内存**：接收结果存在 `drawingsession` 的账本里（同一幅图一份，闲置过期、进程退出即没），不写进文档、项目目录或数据目录，不进日志与诊断包。
  SVG 要经一份临时 PDF 才能交给渲染子进程——和 `layoutannotate.preview` 一样用 `TemporaryDirectory`，出来就删；渲染子进程另有 `render-*.rgba` 交换文件，也是用完即删。
  万一进程崩溃留下了，下次接收时 `sweep_stale` 清掉（只清自己的 `tavotto-refimg-*` 目录与 `render-*.rgba[.part]`、且超过 10 分钟的）。
- **两种入参**：`intake(path)`（路径要在授权范围内，桥用 `check_scope`）与 `intake_bytes(data)`（Agent 读了文件再传内容进来，`decode_base64` 先按编码长度挡 10 MB）。
- **结构清单**（`validate_outline`）：Agent 看图后写下的「组成部分（名字 / 数量 / 相对位置 / 包含）+ 连接 + 文字 + 风格线索」，引擎只核形状（名字唯一、引用对得上、
  长度有界），不判断「画得对不对」；清单存进账本，之后每个绘图工具的回包都带它作为对照基准。
- **对照图**（`compose_sheet`）：参考图与渲染截图各自等比缩放、居中放进**同样大小**的框，左右并排，降低模型「比大小」的误差。
- **交付说明**（`finish`）：清单里每个组成部分都要交代「复刻了 / 近似 / 没画」，近似与没画必须写一句原因；没交代全就拒绝（点名缺的）；
  产出 `not_replicated` 与一句人话 `honesty_note`，另带免费 / 高级版口径（沿用 `mechanism.licensed()`，不新造判定）。
- **不做位图描摹 / 自动矢量化**（§4.2）：这里没有任何把图转成路径的东西。

**样式映射**（§4.1 第 6 步，接第 3 期样式变量，`style_plan` / `style_report`）：缺省**不改任何样式变量**——复刻产物按角色写（`role` / `{ref}`），颜色、线宽、圆角、字号都跟当前画布 / 示意图框的样式变量一致；
清单 `style.line_weight` 只是挑线宽 token（`stroke.thin|normal|bold`），不写逐对象字面值；`corner_size` 目前只记在清单里（圆角还没有 token 绑定，不发提示）。用户要「保留参考图的配色」（`keep_reference_palette: true`）时，
Agent 在 `style.palette_map` 里给出「角色 → 参考图里的色值」，引擎只校验（路径与值都过 `styletokens.check_value`）并落成**示意图框级覆盖**（框条目的 `tokens` 或 `set_tokens.frame`），
对象仍逐个引用角色；`style.palette` 里列了却没对上任何角色的颜色，在交付说明里点名。
"""

from __future__ import annotations

import io
import re
from pathlib import Path

from ..rendercore import raster
from . import brand, locales

MAX_BYTES = 10 * 1024 * 1024  # 参考图体积上限（ADR 0223 §4.1 缺省）
REF_LONG_EDGE = 1000  # 参考图在会话里留的长边像素（与截图缺省同一量级）
REF_FALLBACK_EDGE = 800
REF_MAX_PNG_BYTES = 1_500_000  # 留存 PNG 超过它就降到 `REF_FALLBACK_EDGE`
# 位图解码前的像素预算：与 `rendercore.raster.SOURCE_MAX_PIXELS` 同一个值（按本机内存算，不再写死 6400 万）。
# `raster` 是纯标准库的叶子模块，import 它不会拉起渲染栈。
MAX_PIXELS = raster.SOURCE_MAX_PIXELS
SHEET_CELL = 800  # 对照图每一格的最大边
SHEET_GAP = 10
SHEET_MAX_BYTES = 1_500_000

KINDS = ("png", "jpeg", "webp", "svg", "pdf")

CODE_TOO_LARGE = "reference_too_large"
CODE_UNSUPPORTED = "reference_unsupported"
CODE_UNREADABLE = "reference_unreadable"
CODE_SVG_UNSAFE = "reference_svg_unsafe"
CODE_OUTLINE_INVALID = "reference_outline_invalid"
CODE_COVERAGE_INVALID = "reference_coverage_invalid"


class ReferenceImageError(ValueError):
    """`code` 是机器可读的原因；`str(exc)` 是一句给用户 / Agent 的人话；`detail` 是结构化补充（不含图内容）。"""

    def __init__(self, code: str, message: str, **detail: object) -> None:
        super().__init__(message)
        self.code = code
        self.detail = detail


# ------------------------------------------------------------------ 接收


def sniff(data: bytes) -> str | None:
    """按内容认格式（不看后缀）；认不出 `None`。"""
    head = data[:16]
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if data[:1024].lstrip(b"\xef\xbb\xbf \t\r\n\x00").startswith(b"%PDF-") or head.startswith(
        b"%PDF-"
    ):
        return "pdf"
    start = data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n")
    if start.startswith((b"<?xml", b"<svg", b"<!--", b"<!DOCTYPE", b"<!doctype")) and (
        b"<svg" in data[:65536].lower()
    ):
        return "svg"
    return None


def _read_bounded(path: Path, max_bytes: int) -> bytes:
    size = path.stat().st_size
    if size > max_bytes:
        raise ReferenceImageError(
            CODE_TOO_LARGE,
            f"这张参考图有 {size / 1024 / 1024:.1f} MB，超过了 {max_bytes // 1024 // 1024} MB 的上限；"
            "请先缩小（比如导出成 1600 像素宽的 PNG）再给我。",
            bytes=size,
            limit=max_bytes,
        )
    with path.open("rb") as fh:
        data = fh.read(max_bytes + 1)
    if len(data) > max_bytes:  # stat 之后文件又长了
        raise ReferenceImageError(
            CODE_TOO_LARGE,
            f"这张参考图超过了 {max_bytes // 1024 // 1024} MB 的上限；请先缩小再给我。",
            limit=max_bytes,
        )
    if not data:
        raise ReferenceImageError(CODE_UNREADABLE, "这个文件是空的，没法当参考图。")
    return data


def _clean_png(im, long_edge: int) -> tuple[bytes, tuple[int, int], bool]:
    """任意 PIL 图 → 全新的 RGB PNG（不带任何元数据），长边不超过 `long_edge`（超体积再降一档）。回 `(字节, 尺寸, 是否降过)`。"""
    from PIL import Image

    rgb = Image.frombytes(
        "RGB", im.size, im.convert("RGB").tobytes()
    )  # 新建：`info` / EXIF / ICC 都不带过来
    downscaled = False
    for edge in (long_edge, REF_FALLBACK_EDGE, 600):
        cur = rgb
        scale = edge / max(rgb.size)
        if scale < 1.0:
            cur = rgb.resize(
                (max(1, round(rgb.width * scale)), max(1, round(rgb.height * scale))),
                Image.Resampling.LANCZOS,
            )
            downscaled = True
        buf = io.BytesIO()
        cur.save(buf, format="PNG")
        if len(buf.getvalue()) <= REF_MAX_PNG_BYTES or edge == 600:
            return buf.getvalue(), cur.size, downscaled
        downscaled = True
    raise AssertionError("unreachable")  # pragma: no cover


def _raster_png(data: bytes, kind: str, long_edge: int) -> dict:
    from PIL import Image, ImageOps

    from ..rendercore.rasterio import pillow_bomb_gate_at_budget

    try:
        # Pillow 自己的炸弹闸默认约 1.79 亿像素就拒；预算已按内存放宽，打开期间把闸临时抬到预算（记账仍是下面的 MAX_PIXELS）
        with pillow_bomb_gate_at_budget(Image):
            im = Image.open(io.BytesIO(data))
        fmt = {"png": "PNG", "jpeg": "JPEG", "webp": "WEBP"}[kind]
        if im.format != fmt:
            raise ReferenceImageError(CODE_UNREADABLE, "文件内容和它的格式对不上，读不出这张图。")
        if im.width * im.height > MAX_PIXELS:
            raise ReferenceImageError(
                CODE_TOO_LARGE,
                f"这张参考图有 {im.width}×{im.height} 像素，太大了；请先缩小（比如宽 2000 像素以内）再给我。",
                pixels=im.width * im.height,
            )
        exif = im.getexif()
        exif_removed = bool(exif) or bool(im.info.get("exif"))
        gps_removed = False
        try:
            gps_removed = bool(exif.get_ifd(0x8825))
        except Exception:  # noqa: BLE001 — 坏掉的 EXIF 不影响接收
            gps_removed = False
        try:
            im.seek(0)  # 动图只取第一帧
        except EOFError:
            pass
        im = ImageOps.exif_transpose(im)  # 方向摆正（之后元数据整个丢掉，不带方向标签）
        if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
            rgba = im.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.getchannel("A"))
            im = bg
        png, size, down = _clean_png(im, long_edge)
    except ReferenceImageError:
        raise
    except Image.DecompressionBombError as exc:
        raise ReferenceImageError(
            CODE_TOO_LARGE, "这张参考图的像素太多了，请先缩小再给我。"
        ) from exc
    except (OSError, ValueError, SyntaxError, EOFError) as exc:
        raise ReferenceImageError(CODE_UNREADABLE, "这张图读不出来（文件可能损坏）。") from exc
    return {
        "png": png,
        "size": size,
        "downscaled": down,
        "exif_removed": exif_removed,
        "gps_removed": gps_removed,
    }


def _png_of_buffer(buf, long_edge: int) -> dict:
    from PIL import Image

    mode = "RGBA" if buf.channels == 4 else "RGB"
    im = Image.frombytes(mode, (buf.width, buf.height), buf.samples, "raw", mode, buf.stride)
    if mode == "RGBA":
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.getchannel("A"))
        im = bg
    png, size, down = _clean_png(im, long_edge)
    return {
        "png": png,
        "size": size,
        "downscaled": down,
        "exif_removed": False,
        "gps_removed": False,
    }


def _pdf_first_page(path: Path, long_edge: int) -> dict:
    from ..rendercore import facade

    try:
        buf = facade.host().render(path, width_px=long_edge, page=0, transparent=False)
    except Exception as exc:  # noqa: BLE001 — 渲染子进程的各种失败都是「读不出」，不回显内部细节
        raise ReferenceImageError(
            CODE_UNREADABLE, "这份 PDF 读不出来（加密、损坏或不是 PDF）。"
        ) from exc
    return _png_of_buffer(buf, long_edge)


_URL_REF = re.compile(r"url\(\s*['\"]?#([^)'\"\s]+)['\"]?\s*\)")
_SVG_NS = "http://www.w3.org/2000/svg"


def _flatten_gradients(root) -> bool:
    """渲染栈的 SVG 翻译器不认渐变 / 图案这类「画笔服务」：把对它们的引用换成**中间那个色标**的纯色（参考图只是给模型看的）。回「有没有换过」。"""
    servers = {}
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag in ("linearGradient", "radialGradient") and el.get("id"):
            stops = [c for c in el if c.tag.rsplit("}", 1)[-1] == "stop"]
            color = "#808080"
            if stops:
                st = stops[len(stops) // 2]
                color = st.get("stop-color") or ""
                if not color:
                    m = re.search(r"stop-color\s*:\s*([^;]+)", st.get("style") or "")
                    color = m.group(1).strip() if m else "#808080"
            servers[el.get("id")] = color
    if not servers:
        return False
    changed = False

    def sub(value: str) -> str:
        nonlocal changed

        def one(m):
            nonlocal changed
            if m.group(1) in servers:
                changed = True
                return servers[m.group(1)]
            return m.group(0)

        return _URL_REF.sub(one, value)

    for el in root.iter():
        for key in ("fill", "stroke", "style"):
            v = el.get(key)
            if v and "url(" in v:
                el.set(key, sub(v))
    return changed


def _svg_image(data: bytes, long_edge: int) -> dict:
    import tempfile
    import xml.etree.ElementTree as ET

    from .. import svgasset
    from ..rendercore import facade, pdfwriter, svgcheck, svgir

    try:
        # ADR 0189 的受限解析器（与导入同一个，tolerant 只放过编辑器私有命名空间 / metadata / 无作用 CSS；脚本、外链、实体、事件属性一律拒）
        root = svgcheck.parse_svg(svgasset.strip_matplotlib_doctype(data), tolerant=True)
        flattened = _flatten_gradients(root)
        ET.register_namespace("", _SVG_NS)
        ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
        svg, size = svgasset.inspect_bytes(ET.tostring(root, encoding="utf-8"))
    except (svgcheck.SVGError, svgasset.UnsupportedSVG) as exc:
        reason = getattr(exc, "code", None) or str(getattr(exc, "params", {}).get("reason"))
        raise ReferenceImageError(
            CODE_SVG_UNSAFE,
            "这个 SVG 里有不能当图片看的内容（脚本、外部引用或不受支持的写法），所以没有打开；请换一张 PNG / JPG，或让它导出成纯图形的 SVG。",
            reason=str(reason),
        ) from exc
    w_pt, h_pt = float(size["w_pt"]), float(size["h_pt"])
    if not (w_pt > 0 and h_pt > 0):
        raise ReferenceImageError(CODE_UNREADABLE, "这个 SVG 没有可用的画幅。")
    px_w = long_edge if w_pt >= h_pt else max(8, round(long_edge * w_pt / h_pt))
    try:
        faces = facade.provider()
        files: dict[str, bytes] = {}
        page, _ = svgir.svg_to_ir(svg, w_pt, h_pt, faces, files=files)
        with tempfile.TemporaryDirectory(prefix=TEMP_PREFIX) as tmp:
            pdf = Path(tmp) / "ref.pdf"
            pdfwriter.write_pdf(page, pdf, faces, files)
            buf = facade.host().render(pdf, width_px=px_w, transparent=False)
    except Exception as exc:  # noqa: BLE001
        raise ReferenceImageError(
            CODE_UNREADABLE, "这个 SVG 画不出来（写法太复杂或有问题）。"
        ) from exc
    out = _png_of_buffer(buf, long_edge)
    out["gradient_flattened"] = flattened
    return out


def _decode_any(data: bytes, kind: str, long_edge: int, pdf_path: Path | None) -> dict:
    if kind in ("png", "jpeg", "webp"):
        return _raster_png(data, kind, long_edge)
    if kind == "svg":
        return _svg_image(data, long_edge)
    if pdf_path is not None:
        return _pdf_first_page(pdf_path, long_edge)
    import tempfile

    # 以内容传进来的 PDF：渲染子进程只认文件，放进一份临时目录里（出来就删）
    with tempfile.TemporaryDirectory(prefix=TEMP_PREFIX) as tmp:
        p = Path(tmp) / "ref.pdf"
        p.write_bytes(data)
        return _pdf_first_page(p, long_edge)


def _finish_intake(data: bytes, pdf_path: Path | None, long_edge: int) -> dict:
    kind = sniff(data)
    if kind is None:
        raise ReferenceImageError(
            CODE_UNSUPPORTED,
            "参考图只收 PNG / JPG / WebP / SVG / PDF（PDF 取第一页）。",
            kinds=list(KINDS),
        )
    out = _decode_any(data, kind, long_edge, pdf_path)
    w, h = out.pop("size")
    return {
        "gradient_flattened": False,
        **out,
        "width": w,
        "height": h,
        "source_kind": kind,
        "source_bytes": len(data),
    }


def intake(path: str | Path, *, max_bytes: int = MAX_BYTES, long_edge: int = REF_LONG_EDGE) -> dict:
    """读一张参考图 → `{png, width, height, source_kind, source_bytes, downscaled, exif_removed, gps_removed}`。

    `png` 是**干净的**（无元数据）、缩过的 PNG 字节，只给会话内存用；调用方不得把它写盘。"""
    sweep_stale()
    p = Path(path)
    return _finish_intake(_read_bounded(p, max_bytes), p, long_edge)


def intake_bytes(
    data: bytes, *, max_bytes: int = MAX_BYTES, long_edge: int = REF_LONG_EDGE
) -> dict:
    """同 `intake`，图片内容由调用方直接给（Agent 读了用户的文件再传进来，路径不必在授权范围内）；同一个上限、同一套去元数据与受限解析。"""
    sweep_stale()
    if len(data) > max_bytes:
        raise ReferenceImageError(
            CODE_TOO_LARGE,
            f"这张参考图超过了 {max_bytes // 1024 // 1024} MB 的上限；请先缩小（比如导出成 1600 像素宽的 PNG）再给我。",
            limit=max_bytes,
        )
    if not data:
        raise ReferenceImageError(CODE_UNREADABLE, "这张图是空的，没法当参考图。")
    return _finish_intake(data, None, long_edge)


def decode_base64(text: object, *, max_bytes: int = MAX_BYTES) -> bytes:
    """`data_base64` → 字节。先按编码后的长度挡一道（不先解出一整份超大内容），再严格解码。"""
    import base64
    import binascii

    if not isinstance(text, str) or not text.strip():
        raise ReferenceImageError(CODE_UNREADABLE, "data_base64 要是图片内容的 base64 文字。")
    if len(text) > (max_bytes * 4) // 3 + 1024:
        raise ReferenceImageError(
            CODE_TOO_LARGE,
            f"这张参考图超过了 {max_bytes // 1024 // 1024} MB 的上限；请先缩小再给我。",
            limit=max_bytes,
        )
    try:
        return base64.b64decode("".join(text.split()), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ReferenceImageError(CODE_UNREADABLE, "data_base64 不是合法的 base64。") from exc


TEMP_PREFIX = "tavotto-refimg-"
STALE_AFTER_S = 600.0


def sweep_stale(max_age_s: float = STALE_AFTER_S) -> int:
    """兜底：清掉系统临时目录里**过期的**渲染临时物（本模块的 `tavotto-refimg-*` 目录、渲染子进程的 `render-*.rgba[.part]` 交换文件）。
    正常路径它们用完即删；只有进程崩溃 / 被杀才会残留。只动这两种名字、只清超过 `max_age_s` 的，别的一概不碰。回清掉几个。"""
    import shutil
    import tempfile
    import time

    n = 0
    now = time.time()
    try:
        entries = list(Path(tempfile.gettempdir()).iterdir())
    except OSError:
        return 0
    for p in entries:
        name = p.name
        mine_dir = name.startswith(TEMP_PREFIX)
        mine_file = name.startswith("render-") and name.endswith((".rgba", ".rgba.part"))
        if not (mine_dir or mine_file):
            continue
        try:
            if p.is_symlink() or now - p.stat().st_mtime < max_age_s:
                continue
            if mine_dir and p.is_dir():
                shutil.rmtree(p)
                n += 1
            elif mine_file and p.is_file():
                p.unlink()
                n += 1
        except OSError:
            continue
    return n


# ------------------------------------------------------------------ 对照图


def compose_sheet(ref_png: bytes, render_png: bytes, cell: int = SHEET_CELL) -> dict:
    """参考图（左）与渲染截图（右）并排：各自等比缩放（可放大到格子的 2 倍以内的缩放）、居中放进**同样大小**的框。

    回 `{png, width, height, cell, downscaled}`；超过 `SHEET_MAX_BYTES` 就把格子缩小再来。"""
    from PIL import Image

    a = Image.open(io.BytesIO(ref_png)).convert("RGB")
    b = Image.open(io.BytesIO(render_png)).convert("RGB")
    cur = cell
    downscaled = False
    while True:

        def fit(im):
            s = min(cur / im.width, cur / im.height)
            return im.resize(
                (max(1, round(im.width * s)), max(1, round(im.height * s))),
                Image.Resampling.LANCZOS,
            )

        fa, fb = fit(a), fit(b)
        fh = max(fa.height, fb.height)
        sheet = Image.new("RGB", (cur * 2 + SHEET_GAP, fh), (255, 255, 255))
        grey = Image.new("RGB", (SHEET_GAP // 2, fh), (210, 210, 210))
        sheet.paste(grey, (cur + SHEET_GAP // 4, 0))
        sheet.paste(fa, ((cur - fa.width) // 2, (fh - fa.height) // 2))
        sheet.paste(fb, (cur + SHEET_GAP + (cur - fb.width) // 2, (fh - fb.height) // 2))
        buf = io.BytesIO()
        sheet.save(buf, format="PNG")
        if len(buf.getvalue()) <= SHEET_MAX_BYTES or cur <= 400:
            return {
                "png": buf.getvalue(),
                "width": sheet.width,
                "height": sheet.height,
                "cell": cur,
                "downscaled": downscaled,
            }
        cur = max(400, int(cur * 0.75))
        downscaled = True


# ------------------------------------------------------------------ 结构清单

MAX_PARTS = 60
MAX_CONNECTIONS = 80
MAX_TEXTS = 60
_HEX = re.compile(r"#[0-9a-fA-F]{6}")
_PART_KEYS = {"name", "count", "position", "inside", "note"}
_CONN_KEYS = {"from", "to", "kind", "label"}
_TEXT_KEYS = {"text", "near"}
_STYLE_KEYS = {
    "line",
    "fill",
    "palette",
    "corner",
    "gradient",
    "keep_reference_palette",
    "note",
    "palette_map",
    "line_weight",
    "corner_size",
}
LINE_WEIGHTS = ("thin", "normal", "bold")
CORNER_SIZES = ("small", "medium")
MAX_PALETTE_MAP = 12
_TOP_KEYS = {"parts", "connections", "texts", "style"}


def _s(v: object, limit: int) -> str | None:
    return v.strip() if isinstance(v, str) and 0 < len(v.strip()) <= limit else None


#: 清单里 `palette_map` 能写的角色 → {字段: 样式变量路径}（引擎的 `styletokens` 里的角色与中性槽）
_NEUTRAL_PATHS = {
    "arrow": {"line": "arrow.line"},
    "arrow_accent": {"line": "arrow.accent"},
    "text": {"line": "text.color"},
    "container": {
        "fill": "container.fill",
        "line": "container.line",
        "stroke": "container.stroke",
    },
}
_BASE_ROLES = ("membrane", "membrane_protein", "soluble", "nucleic", "organelle", "accent")


def _role_paths(role: str) -> dict[str, str] | None:
    if role in _BASE_ROLES:
        return {
            "fill": f"roles.{role}.fill",
            "line": f"roles.{role}.line",
            "stroke": f"roles.{role}.stroke",
        }
    return _NEUTRAL_PATHS.get(role)


def _check_palette_map(raw: object) -> tuple[list[dict], list[str]]:
    """`style.palette_map`：`[{role, fill?, line?, stroke?}]`——角色必须是已知角色，颜色 `#RRGGBB`，线宽 pt 在样式变量允许的范围，至少给一项；角色不重复。"""
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_PALETTE_MAP:
        return [], [
            f"style.palette_map 要是 1–{MAX_PALETTE_MAP} 条 {{role, fill?, line?, stroke?}}"
        ]
    problems: list[str] = []
    out: list[dict] = []
    seen: set[str] = set()
    for i, e in enumerate(raw):
        if not isinstance(e, dict) or set(e) - {"role", "fill", "line", "stroke"}:
            problems.append(f"style.palette_map[{i}] 只许 role / fill / line / stroke")
            continue
        role = e.get("role")
        paths = _role_paths(role) if isinstance(role, str) else None
        if paths is None:
            problems.append(f"style.palette_map[{i}].role「{role}」不是已知角色")
            continue
        if role in seen:
            problems.append(f"style.palette_map 里角色「{role}」重复")
            continue
        seen.add(role)
        item: dict = {"role": role}
        for field in ("fill", "line", "stroke"):
            if field not in e:
                continue
            v = e[field]
            if field not in paths:
                problems.append(f"style.palette_map[{i}]：角色「{role}」没有 {field}")
            elif field == "stroke":
                if isinstance(v, bool) or not isinstance(v, int | float) or not 0.05 <= v <= 20.0:
                    problems.append(f"style.palette_map[{i}].stroke 要是 0.05–20 的线宽（pt）")
                else:
                    item[field] = float(v)
            elif isinstance(v, str) and _HEX.fullmatch(v):
                item[field] = v.upper()
            else:
                problems.append(f"style.palette_map[{i}].{field} 要是 #RRGGBB 颜色")
        if len(item) == 1:
            problems.append(
                f"style.palette_map[{i}]：角色「{role}」要至少给 fill / line / stroke 一项"
            )
        out.append(item)
    return out, problems


def validate_outline(raw: object) -> tuple[dict, list[str]]:
    """结构清单的形状核对（不判断画得对不对）：回 `(规整后的清单, 问题列表)`；有问题时清单是空壳。

    `{parts: [{name, count?, position?, inside?, note?}], connections?: [{from, to, kind?, label?}],
    texts?: [{text, near?}], style?: {line?, fill?, palette?: [#RRGGBB…], corner?, gradient?, keep_reference_palette?, note?}}`；
    名字唯一，`inside` / `from` / `to` / `near` 必须是清单里的组成部分，未知字段点名。"""
    problems: list[str] = []
    if not isinstance(raw, dict):
        return {}, ["清单必须是对象 {parts: [...], connections?, texts?, style?}"]
    for k in raw:
        if k not in _TOP_KEYS:
            problems.append(f"未知字段 {k}")
    parts_raw = raw.get("parts")
    if not isinstance(parts_raw, list) or not parts_raw:
        problems.append("parts 要列出参考图里的组成部分（至少一个）")
        return {}, problems
    if len(parts_raw) > MAX_PARTS:
        problems.append(f"parts 最多 {MAX_PARTS} 个（合并同类的，数量写进 count）")
        return {}, problems
    parts: list[dict] = []
    names: set[str] = set()
    for i, p in enumerate(parts_raw):
        if not isinstance(p, dict):
            problems.append(f"parts[{i}] 必须是对象")
            continue
        for k in p:
            if k not in _PART_KEYS:
                problems.append(f"parts[{i}] 未知字段 {k}")
        name = _s(p.get("name"), 40)
        if name is None:
            problems.append(f"parts[{i}].name 要写一个 1–40 字的名字")
            continue
        if name in names:
            problems.append(f"组成部分重名：{name}")
            continue
        names.add(name)
        clean: dict = {"name": name, "count": 1}
        if "count" in p:
            c = p["count"]
            if isinstance(c, bool) or not isinstance(c, int) or not 1 <= c <= 999:
                problems.append(f"parts[{i}].count 要是 1–999 的整数")
            else:
                clean["count"] = c
        for key, limit in (("position", 80), ("note", 120)):
            if key in p:
                v = _s(p[key], limit)
                if v is None:
                    problems.append(f"parts[{i}].{key} 要是 1–{limit} 字的文字")
                else:
                    clean[key] = v
        if "inside" in p:
            v = _s(p["inside"], 40)
            if v is None:
                problems.append(f"parts[{i}].inside 要写包含它的那个组成部分的名字")
            else:
                clean["inside"] = v
        parts.append(clean)
    for p in parts:
        if "inside" in p and (p["inside"] not in names or p["inside"] == p["name"]):
            problems.append(f"{p['name']} 的 inside「{p['inside']}」不是清单里的另一个组成部分")
    conns: list[dict] = []
    conns_raw = raw.get("connections", [])
    if not isinstance(conns_raw, list) or len(conns_raw) > MAX_CONNECTIONS:
        problems.append(f"connections 要是列表，最多 {MAX_CONNECTIONS} 条")
        conns_raw = []
    for i, c in enumerate(conns_raw):
        if not isinstance(c, dict):
            problems.append(f"connections[{i}] 必须是对象")
            continue
        for k in c:
            if k not in _CONN_KEYS:
                problems.append(f"connections[{i}] 未知字段 {k}")
        a, b = _s(c.get("from"), 40), _s(c.get("to"), 40)
        if a not in names or b not in names:
            problems.append(f"connections[{i}] 的 from / to 要是清单里的组成部分名字")
            continue
        item = {"from": a, "to": b}
        for key, limit in (("kind", 20), ("label", 40)):
            if key in c:
                v = _s(c[key], limit)
                if v is None:
                    problems.append(f"connections[{i}].{key} 要是 1–{limit} 字的文字")
                else:
                    item[key] = v
        conns.append(item)
    texts: list[dict] = []
    texts_raw = raw.get("texts", [])
    if not isinstance(texts_raw, list) or len(texts_raw) > MAX_TEXTS:
        problems.append(f"texts 要是列表，最多 {MAX_TEXTS} 条")
        texts_raw = []
    for i, t in enumerate(texts_raw):
        if not isinstance(t, dict):
            problems.append(f"texts[{i}] 必须是对象")
            continue
        for k in t:
            if k not in _TEXT_KEYS:
                problems.append(f"texts[{i}] 未知字段 {k}")
        txt = _s(t.get("text"), 80)
        if txt is None:
            problems.append(f"texts[{i}].text 要是 1–80 字的文字（照参考图原样抄）")
            continue
        item = {"text": txt}
        if "near" in t:
            near = _s(t["near"], 40)
            if near not in names:
                problems.append(f"texts[{i}].near 要是清单里的组成部分名字")
            else:
                item["near"] = near
        texts.append(item)
    style: dict = {}
    style_raw = raw.get("style", {})
    if not isinstance(style_raw, dict):
        problems.append("style 必须是对象")
        style_raw = {}
    for k, v in style_raw.items():
        if k not in _STYLE_KEYS:
            problems.append(f"style 未知字段 {k}")
        elif k in ("gradient", "keep_reference_palette"):
            if isinstance(v, bool):
                style[k] = v
            else:
                problems.append(f"style.{k} 要是 true / false")
        elif k == "palette_map":
            clean_map, map_problems = _check_palette_map(v)
            if map_problems:
                problems.extend(map_problems)
            else:
                style[k] = clean_map
        elif k == "line_weight":
            if v in LINE_WEIGHTS:
                style[k] = v
            else:
                problems.append("style.line_weight 要是 thin / normal / bold")
        elif k == "corner_size":
            if v in CORNER_SIZES:
                style[k] = v
            else:
                problems.append("style.corner_size 要是 small / medium")
        elif k == "palette":
            if (
                isinstance(v, list)
                and 1 <= len(v) <= 8
                and all(isinstance(c, str) and _HEX.fullmatch(c) for c in v)
            ):
                style[k] = [c.upper() for c in v]
            else:
                problems.append("style.palette 要是最多 8 个 #RRGGBB 颜色")
        else:
            sv = _s(v, 120)
            if sv is None:
                problems.append(f"style.{k} 要是 1–120 字的文字")
            else:
                style[k] = sv
    if problems:
        return {}, problems
    out: dict = {"parts": parts}
    if conns:
        out["connections"] = conns
    if texts:
        out["texts"] = texts
    if style:
        out["style"] = style
    return out, []


# ------------------------------------------------------------------ 交付说明

STATUSES = ("replicated", "approximated", "missing")


def finish(
    outline: dict,
    coverage: object,
    *,
    written: bool,
    licensed: bool,
    used_pro: bool,
    style_gaps: object = None,
) -> dict:
    """交付时的诚实说明：清单里每个组成部分都要交代「复刻了 / 近似 / 没画」，近似与没画必须写一句原因。

    回 `{coverage, not_replicated, replicated, total, style_gaps, honesty_note, edition, written, warning?}`；没交代全 / 写法不对抛 `ReferenceImageError(reference_coverage_invalid)`，
    点名缺的与多的。`licensed` / `used_pro` 来自现有判定（`mechanism.licensed()` 与本幅图写入过的条目里有没有 glyph / graph），这里不新造。"""
    names = [p["name"] for p in outline["parts"]]
    problems: list[str] = []
    seen: dict[str, dict] = {}
    if not isinstance(coverage, list):
        raise ReferenceImageError(
            CODE_COVERAGE_INVALID,
            "coverage 要是列表：清单里每个组成部分一条 {part, status, note?}。",
        )
    for i, c in enumerate(coverage):
        if not isinstance(c, dict):
            problems.append(f"coverage[{i}] 必须是对象")
            continue
        part = c.get("part")
        status = c.get("status")
        note = _s(c.get("note"), 200)
        if part not in names:
            problems.append(f"coverage[{i}].part「{part}」不在结构清单里")
            continue
        if part in seen:
            problems.append(f"「{part}」交代了不止一次")
            continue
        if status not in STATUSES:
            problems.append(f"「{part}」的 status 要是 replicated / approximated / missing")
            continue
        if status != "replicated" and note is None:
            problems.append(f"「{part}」没有完全复刻，要用一句话写明原因（note）")
            continue
        seen[part] = {"part": part, "status": status, **({"note": note} if note else {})}
    missing = [n for n in names if n not in seen]
    if missing:
        problems.append("还没交代的组成部分：" + "、".join(missing))
    gaps: list[str] = []
    if style_gaps is not None:
        if not isinstance(style_gaps, list) or len(style_gaps) > 10:
            problems.append("style_gaps 要是最多 10 句话的列表")
        else:
            for g in style_gaps:
                gs = _s(g, 120)
                if gs is None:
                    problems.append("style_gaps 里每一句要是 1–120 字的文字")
                else:
                    gaps.append(gs)
    if problems:
        raise ReferenceImageError(
            CODE_COVERAGE_INVALID, "；".join(problems), problems=problems, missing=missing
        )
    cov = [seen[n] for n in names]
    not_rep = [c for c in cov if c["status"] != "replicated"]
    note = honesty_note(not_rep, gaps, len(names))
    out: dict = {
        "coverage": cov,
        "not_replicated": not_rep,
        "replicated": len(names) - len(not_rep),
        "total": len(names),
        "style_gaps": gaps,
        "honesty_note": note,
        "edition": edition(licensed=licensed, used_pro=used_pro),
        "written": written,
    }
    if not written:
        out["warning"] = "这幅图还没有写入过任何东西：先用 tavotto_layout_*_apply 写入，再交付。"
    return out


def honesty_note(not_replicated: list[dict], style_gaps: list[str], total: int) -> str:
    """交付时那一句诚实说明（Agent 照着对用户说，可以润色但不能删掉没复刻的项）。"""
    if not not_replicated and not style_gaps:
        return (
            f"参考图里列的 {total} 个组成部分都画出来了；这是照着参考图的结构、比例和关系重画的示意图，"
            "不保证和参考图逐像素一致，每个对象都可以单独改。"
        )
    bits = []
    for c in not_replicated:
        verb = "只能近似" if c["status"] == "approximated" else "没有画"
        bits.append(f"「{c['part']}」{verb}（{c.get('note', '')}）")
    text = (
        f"参考图里有 {len(not_replicated)} 处没能完全复刻：" + "、".join(bits) + "。"
        if bits
        else ""
    )
    if style_gaps:
        text += "风格上：" + "；".join(style_gaps) + "。"
    return text + "其余按参考图的结构、比例和关系重画，不保证逐像素一致，每个对象都可以单独改。"


def edition(*, licensed: bool, used_pro: bool, locale: str | None = "zh") -> dict:
    """免费 / Pro 口径（ADR 0223 §七 方案 A）：示意图框 + 文字 + 箭头免费；用到图元（glyph / recipe / embed）算高级版。"""
    pro = brand.PRO_NAME
    # 只有简体中文界面给中文（文案只有中 / 英两份；繁体中文界面给英文，不给简体）
    en = not locales.is_simplified_chinese(locale)
    if used_pro:
        scope = (
            f"This figure uses component-grammar glyphs, which are a {pro} feature."
            if en
            else f"这幅图用到了部件语法图元，属于{pro}功能。"
        )
    elif licensed:
        scope = (
            f"This figure uses only the free frames, text and arrows; {pro} can draw it closer with component-grammar glyphs."
            if en
            else f"这幅图只用了免费的示意图框、文字和箭头；{pro}可以用部件语法图元画得更像。"
        )
    else:
        scope = (
            f"The free edition can only approximate frames, text and arrows; organelles and proteins in the reference need glyphs, which are a {pro} feature."
            if en
            else f"免费版只能得到示意图框、文字和箭头的近似；参考图里的细胞器、蛋白等要用图元才画得像，那是{pro}功能。"
        )
    return {"licensed": bool(licensed), "used_pro_parts": bool(used_pro), "scope": scope}


# ------------------------------------------------------------------ 样式映射（ADR 0223 §4.1 第 6 步，接 3a / 3b 样式变量）


def style_plan(outline: dict) -> dict:
    """结构清单的 `style` → 怎么落到样式变量上（只算、不写）。

    - 缺省**照搬参考图配色**（2026-12-04 用户定）：清单给了 `palette_map` 而没写 `keep_reference_palette`，按 true 处理；**明写 `false` 才**走画布样式变量
      （`palette = "canvas"`，`frame_tokens = None`——对象按角色写，颜色线宽圆角字号全跟画布 / 框的样式变量）；
    - 照搬（`keep_reference_palette` 为 true 或没写、且给了 `palette_map`）：`palette = "reference"`，`frame_tokens = {"values": {路径: 值}}`——Agent 把它放进示意图框条目的 `tokens`
      （新框）或 `set_tokens {frame, tokens}`（已有的框），**只写框级覆盖**，对象仍引用角色；每个值都再过 `styletokens.check_value`；
    - `line_weight` 只给线宽 token 提示（`stroke.thin|normal|bold`），不覆盖变量；`corner_size` 只记录、不发提示（`styletokens` 里圆角还没有字段绑定）；
    - `unmatched_colors`：`style.palette` 里列了、却没出现在任何 `palette_map` 里的颜色。"""
    from . import styletokens

    st = outline.get("style") or {}
    mapped = st.get("palette_map") or []
    explicit = st.get("keep_reference_palette")
    keep = bool(explicit) if explicit is not None else bool(mapped)  # 没写：给了色值对应就照搬
    values: dict[str, object] = {}
    used: set[str] = set()
    if keep:
        for e in mapped:
            paths = _role_paths(e["role"]) or {}
            for field, path in paths.items():
                if field in e:
                    styletokens.check_value(path, e[field])
                    values[path] = e[field]
                    if isinstance(e[field], str):
                        used.add(e[field].upper())
    unmatched = [c for c in st.get("palette", []) if c.upper() not in used] if keep else []
    hints: dict[str, str] = {}
    if st.get("line_weight"):
        hints["strokePt"] = f"stroke.{st['line_weight']}"
    plan: dict = {
        "palette": "reference" if keep and values else "canvas",
        "frame_tokens": {"values": values} if keep and values else None,
        "item_hints": hints,
        "unmatched_colors": unmatched,
    }
    if keep and not values:
        plan["warning"] = (
            "keep_reference_palette 为 true 但 style.palette_map 没给任何「角色 → 色值」，这次仍按画布样式变量。"
        )
    elif explicit is None and not mapped and st.get("palette"):
        plan["warning"] = (
            "style.palette 只列了参考图的颜色，没给 palette_map（角色 → 色值），没法照搬，这次按画布样式变量；"
            "要照搬参考图配色，请补上 palette_map 再调一次 tavotto_reference_outline。"
        )
    if mapped and explicit is False:
        plan["warning"] = (
            "style.keep_reference_palette 明写了 false，palette_map 不用；这次按画布样式变量（要照搬参考图配色就去掉它或写 true）。"
        )
    plan["how"] = "对象逐个写 role（或 style 里的 {ref}），不要写死颜色。" + (
        "保留参考配色：把 frame_tokens 作为示意图框条目的 tokens（新框），或用 set_tokens {frame: 框名, tokens: frame_tokens.values}（已有的框）——只改这个框，框外与画布不受影响。"
        if plan["frame_tokens"]
        else "颜色、线宽、圆角、字号都跟当前画布 / 示意图框的样式变量一致。"
    )
    return plan


def _session_frames(canvas: dict | None, touched_ids: object) -> list[dict]:
    """这次复刻写入动过的示意图框外框线（有 `frameBox` 标记或带框级覆盖、且 id 在挂着参考图期间被写入动过）。"""
    ids = set(touched_ids) if isinstance(touched_ids, list | tuple | set) else set()
    return [
        o
        for o in (canvas or {}).get("objects") or []
        if isinstance(o, dict)
        and o.get("id") in ids
        and o.get("type") == "shape"
        and (o.get("frameBox") is True or o.get("styleTokens") is not None)
    ]


def _frame_override_present(frames: list[dict], values: dict) -> bool:
    for o in frames:
        have = (o.get("styleTokens") or {}).get("values") or {}
        if have and all(have.get(k) == v for k, v in values.items()):
            return True
    return False


def style_report(outline: dict, canvas: dict | None, touched_ids: object = None) -> dict:
    """交付时的样式说明：用了哪套（画布样式 / 参考配色 / 没法核对）、框级覆盖是不是真落在**这次复刻的示意图框**上、哪些颜色没对上角色。

    只看挂着参考图期间写入动过的框（`touched_ids`），别的框恰好有同样的值不算；一个这样的框都找不到时不声称用了参考配色（`palette_used: "unverified"`）。"""
    plan = style_plan(outline)
    values = (plan["frame_tokens"] or {}).get("values") or {}
    frames = _session_frames(canvas, touched_ids)
    applied: bool | None = _frame_override_present(frames, values) if values else False
    if values and not frames:
        applied = None
    if plan["palette"] == "reference" and applied:
        used = "reference"
        note = "配色用了参考图提取的一套，只写在这次复刻的示意图框的样式变量覆盖里，对象仍引用角色；框外与画布的样式变量不受影响。"
    elif plan["palette"] == "reference" and applied is None:
        used = "unverified"
        note = "你要保留参考图的配色，但没能找到这次复刻写下的示意图框，没法核对配色是否真的落到了框上（不能说已经保留）。"
    elif plan["palette"] == "reference":
        used = "canvas"
        note = "你要保留参考图的配色，但这次复刻的示意图框上没有找到对应的框级覆盖，所以实际用的是画布的样式变量。"
    else:
        used = "canvas"
        note = "颜色、线宽、圆角、字号按当前画布的样式变量，没有照参考图改色。"
        if outline.get("style", {}).get("palette") and not plan["frame_tokens"]:
            note += "要照搬参考图配色，清单里要给 palette_map（角色 → 色值），且不要写 keep_reference_palette: false。"
    if plan["unmatched_colors"]:
        note += "参考图里没对上角色的颜色：" + "、".join(plan["unmatched_colors"]) + "。"
    return {
        "palette_requested": plan["palette"],
        "palette_used": used,
        "frame_override_applied": applied,
        "unmatched_colors": plan["unmatched_colors"],
        "note": note,
    }
