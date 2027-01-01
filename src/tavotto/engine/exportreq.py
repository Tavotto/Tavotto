"""统一导出请求 —— 「这一次导出到底要什么」全产品只有这一份定义。

改造前，「导出什么」这句话散在四个地方各说一遍：`ExportDialog.tsx` 拼一份
载荷、`app.api_export()` 从 `spec` 里逐个 `get()` 出自己的默认值、
`codex-plugin` 的 bridge 又一份、打包端点再一份。四份的**默认值并不一样**
（dpi 的兜底、stem 的清洗、格式的顺序），于是"同样一张图、同样的设置"在两条
入口下能出来两个不同的文件。

这个模块是那个唯一定义。它只做三件事，都不碰磁盘：

1. **规范化**：任意 JSON → `ExportRequest`（缺省值只有这里一份）；
2. **校验**：不合法的请求在**碰磁盘之前**变成结构化错误（`code` 是稳定枚举，
   不要去解析 message——那是给人看的）；
3. **命名**：文件名的跨平台合法性、扩展名补齐与去重、覆盖策略的枚举。

### 文件名规则是**严格同源对**

`web/src/lib/exportName.ts` 是同一套规则的 TS 实现（浏览器里输入的那一刻就要
给出就地提示，等一次网络往返再说"这个名字不行"太晚了）。两份实现由
`tests/golden/filename_vectors.json` 对齐，pytest 与 vitest 各跑一遍同一份向量
——与 `preflight` ↔ `preflight.ts`、`patchspec` ↔ Rust 完全一样的纪律。

**判据按最严的平台写**（Windows），不按当前运行平台写：项目会被拷到另一台
电脑上，一个在 macOS 上导出成功的 `Fig?1.pdf` 到了 Windows 上根本创建不出来。
"""

from __future__ import annotations

import math
import re
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from ..rendercore.ir import IRError, _crop as ir_crop
from . import chartmodel, chartprofile, documents, figcapture

# ------------------------------- 枚举 ---------------------------------------

#: 导出范围。**两个取值，不许有第三个**——"按原图" 与 "按画布" 是两套不同的
#: 尺寸语义（ADR 0028 / ADR 0031），中间没有插值。
SCOPE_ORIGINAL = "original"
SCOPE_CANVAS = "canvas"
SCOPES = (SCOPE_ORIGINAL, SCOPE_CANVAS)

#: 输出格式。`pdf` / `eps` / `svg` 是矢量载体，`png` / `tiff` 是位图载体。
#: **不许在这里加一个当前管线给不出真矢量的格式**（共享规则 §8：不得伪称矢量）。
#:
#: 顺序是结果的一部分（`outputs[]` 与界面上的清单逐项对上），所以新格式
#: **追加在后面**，不插进老的两个之间——老客户端只勾 pdf+png 时得到的顺序
#: 一个字节不变。
#:
#: `eps`（ADR 0046）在这张表里，但它**不是每条路都给得出**：画布合成没有
#: PostScript 写入器，所以画布合成（`scope=canvas`）与没有脚本的图给不出 EPS，只有
#: 引擎能重新运行脚本的那张图（`scope=original` + 注册表里有它的脚本）才由
#: matplotlib 直接序列化。**给不出的那一档如实报 `eps_not_for_canvas` /
#: `eps_needs_script`**，不拿栅格化后的位图裹一层 PostScript 冒充矢量。
FORMAT_PDF = "pdf"
FORMAT_PNG = "png"
FORMAT_SVG = "svg"
FORMAT_EPS = "eps"
FORMAT_TIFF = "tiff"
FORMATS = (FORMAT_PDF, FORMAT_PNG, FORMAT_EPS, FORMAT_TIFF, FORMAT_SVG)

#: 引擎**直接序列化**那条路（codex-plugin 的 `tavotto_export`）保留既有顺序。
#:
#: SVG（X03）追加进统一导出格式；支持的画布节点由 RenderCore 写出，原图由
#: worker 直接序列化。无法安全转换的来源逐项报错，不静默栅格化。
#: 两条入口认同一个集合，但此处 SVG 原先就在第三位，不能改变插件已有的输出顺序。
ENGINE_FORMATS = (FORMAT_PDF, FORMAT_PNG, FORMAT_SVG, FORMAT_EPS, FORMAT_TIFF)

#: 哪些格式是位图 —— 「PPI 只在位图输出时有意义」这句话的唯一判据。
RASTER_FORMATS = frozenset({FORMAT_PNG, FORMAT_TIFF})
VECTOR_FORMATS = frozenset({FORMAT_PDF, FORMAT_SVG, FORMAT_EPS})

#: 覆盖已有文件的策略。**默认 `ask`**：静默覆盖用户上一次的成果是不可逆的。
OVERWRITE_ASK = "ask"
OVERWRITE_REPLACE = "replace"
OVERWRITE_RENAME = "rename"
OVERWRITE_POLICIES = (OVERWRITE_ASK, OVERWRITE_REPLACE, OVERWRITE_RENAME)

#: 背景。`transparent` 只对位图有意义；PDF 的"透明"是不画白底矩形。
BACKGROUND_WHITE = "white"
BACKGROUND_TRANSPARENT = "transparent"
BACKGROUNDS = (BACKGROUND_WHITE, BACKGROUND_TRANSPARENT)

#: 检查策略。`block_on_error` = 有 error 就不导；`acknowledged` = 用户在界面上
#: 明确点过头，那次确认连同规则码一起进样式检查报告。
VALIDATION_BLOCK = "block_on_error"
VALIDATION_ACKNOWLEDGED = "acknowledged"
VALIDATION_POLICIES = (VALIDATION_BLOCK, VALIDATION_ACKNOWLEDGED)

#: 产物检查政策（统一实施包 U08，ADR 0068，D08）。`standard`（缺省）= 完整性与核心尺寸必须过，
#: 别的检查 unknown 只说明不拒绝；`strict` = 用户选择严格规范：必需项失败**或 unknown** 都按规范阻断，
#: 阈值来自 `profile_id` 指向的出版规范（`profilestore.resolve_spec`）。老客户端不发这一段 = standard。
INSPECTION_STANDARD = "standard"
INSPECTION_STRICT = "strict"
INSPECTION_POLICIES = (INSPECTION_STANDARD, INSPECTION_STRICT)

#: PPI 的合法区间。上限不是审美偏好：一张 180mm 宽的图在 2400 ppi 下是
#: 17000 px，占内存以 GB 计——那台机器会在合成中途被系统杀掉，而用户看到的
#: 是「导出没反应」。
PPI_MIN = 36
PPI_MAX = 1200
PPI_DEFAULT = 600

#: 文件名长度上限。Windows 的 `MAX_PATH` 是 260 **含整条路径**；给目录、
#: 扩展名和 `` (2)`` 这类去重后缀留出余量后，基名限 120。
FILENAME_MAX = 120

#: Windows 保留设备名（不区分大小写，带扩展名也一样被拒）。
_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)

#: Windows 上非法的字符 + 路径分隔符。`/` 在 POSIX 上也是分隔符，
#: 两个平台的并集才是"拷到哪台机器都建得出来"。
_ILLEGAL_CHARS = '<>:"/\\|?*'

#: 输入里允许被识别并剥掉的扩展名。**只剥我们自己会产出的那几个** ——
#: 用户把图叫做 `v1.2` 时不能把 `.2` 当扩展名剥掉。`tif` 是 `tiff` 的常见
#: 别名：我们只产出 `.tiff`，但用户顺手打的 `.tif` 同样得吃掉。
_STRIPPABLE_EXTS = ("pdf", "png", "svg", "tif", "tiff", "jpg", "jpeg", "eps")


#: 本模块会发出的**全部**错误码。
#:
#: 它不是文档的复制品，是**门禁的扫描面**：`tests/test_error_codes.py` 直接读
#: 这个元组（不是正则扫源码——`_one_of()` 的 code 是个变量，正则看不见它，
#: 而看不见的门禁等于没有门禁）。新增一个 code 不加进这里，两种语言的文案
#: 就不会被要求补齐，英文界面上会冷不丁蹦出一句中文。
ERROR_CODES = (
    "script_export_not_for_canvas",
    "bad_request",
    "bad_scope",
    "bad_overwrite",
    "bad_background",
    "bad_policy",
    "bad_formats",
    "no_format",
    "unsupported_format",
    "bad_ppi",
    "ppi_out_of_range",
    "bad_geometry",
    "bad_filename",
    "bad_validation",
    "bad_objects",
    "missing_original",
    "missing_figure",
    "bad_overrides",
    "name_exhausted",
    "bad_inspection",
    "bad_merge",
    "bad_pad",
    "bad_look",
)


class ExportRequestError(ValueError):
    """请求不合法。`code` 是稳定枚举，`params` 供界面拼本地化文案。"""

    def __init__(self, code: str, message: str, params: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.params = params or {}


# ---------------------------- 文件名（同源对） --------------------------------


#: 首尾空白的判定集合。**写死一份，不用 `str.strip()`**：Python 的 `strip()`
#: 与 JavaScript 的 `trim()` 认的字符集**不一样**（`\ufeff` 只有 JS 认，
#: `\x1c`–`\x1f` 只有 Python 认）。靠各自的内建函数，两侧对
#: `"\ufeffFig"` 会给出不同的答案，而那正是 golden 向量存在的意义。
_EDGE_WHITESPACE = frozenset(" \t\n\r\v\f\u00a0\u1680\u2028\u2029\u202f\u205f\u3000\ufeff") | {
    chr(c) for c in range(0x2000, 0x200B)
}


def check_filename(name: str) -> str | None:
    """文件名基名合不合法。合法回 `None`，否则回**稳定错误码**。

    回码不回文案：文案要按界面语言本地化，而判据要能进 golden 向量逐字比对。
    顺序是判据的一部分（同一个名字可能同时犯两条，两侧必须报同一条）。
    """
    if not name:
        return "empty"
    if name[0] in _EDGE_WHITESPACE or name[-1] in _EDGE_WHITESPACE:
        # 首尾空白单独一档：用户看不见它，而"这个名字已经存在"之类的后续判断
        # 会因为它而给出看起来自相矛盾的结论
        return "whitespace_edge"
    if len(name) > FILENAME_MAX:
        return "too_long"
    for ch in name:
        if ord(ch) < 32 or ord(ch) == 127:
            return "control_char"
    for ch in name:
        if ch in _ILLEGAL_CHARS:
            return "illegal_char"
    if set(name) <= {"."}:
        # `.` 与 `..` 先于尾点判：它们是目录引用，说"名字不能以点结尾"
        # 只会让人再试一次 `..`。两条规则都要够得着，否则其中一条是死的
        return "dot_only"
    if name.endswith("."):
        # Windows 会**静默**把尾点吃掉：用户存的 `Fig1.` 变成 `Fig1`，
        # 下一次同名导出于是"莫名其妙"撞车
        return "trailing_dot"
    stem = name.split(".", 1)[0].upper()
    if stem in _RESERVED_NAMES:
        return "reserved_name"
    return None


def strip_output_extension(name: str, formats: tuple[str, ...] = FORMATS) -> str:
    """把用户顺手打上的输出扩展名剥掉，避免 `Fig 1.pdf.pdf`。

    只剥**我们自己会产出**的扩展名，且一次只剥一层：`Fig.pdf.pdf` → `Fig.pdf`
    是错的（那才是用户真的想要的名字里带个 `.pdf` 的极少数情况？不——一次
    只剥一层的理由是可预期：剥到底的话 `data.tar.gz.png` 会变成 `data.tar`）。
    """
    lowered = name.lower()
    known = {e.lower() for e in _STRIPPABLE_EXTS} | {f.lower() for f in formats}
    for ext in known:
        suffix = "." + ext
        if lowered.endswith(suffix) and len(name) > len(suffix):
            return name[: -len(suffix)]
    return name


def output_name(base: str, fmt: str) -> str:
    """基名 + 格式 → 文件名。**补扩展名只有这一处**。"""
    return f"{base}.{fmt}"


def dedupe_name(base: str, fmt: str, taken) -> str:
    """`rename` 策略下的去重名：`Fig 1 (2).pdf`、`Fig 1 (3).pdf`…

    `taken` 是一个 `name -> bool` 的判定（磁盘存在性或本批已占用），由调用方
    给——这个模块不碰磁盘。
    """
    name = output_name(base, fmt)
    if not taken(name):
        return name
    n = 2
    while True:
        candidate = output_name(f"{base} ({n})", fmt)
        if not taken(candidate):
            return candidate
        n += 1
        if n > 9999:  # 不可能发生；但无界循环在一个写盘路径上不可接受
            raise ExportRequestError("name_exhausted", "无法为这个文件名找到可用的编号", {})


#: 旧契约（`stem`）沿用的清洗：非字/非连字符/非中日韩一律折成下划线。
#: **只给旧路径用**——新路径不偷偷改用户输入的名字，而是当场告诉他哪里不行。
_LEGACY_STEM = re.compile(r"[^\w\-一-鿿]+")


def legacy_stem(raw: str | None) -> str:
    return _LEGACY_STEM.sub("_", raw or "composed") or "composed"


# ------------------------------- 请求 ---------------------------------------


@dataclass(frozen=True)
class CanvasSource:
    """`scope=canvas`：页面尺寸 + z 序对象列表（底 → 顶）。"""

    page_w_mm: float
    page_h_mm: float
    objects: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class OriginalSource:
    """`scope=original`：一张图自己。

    **没有 x/y/w/h，也没有页面尺寸** —— 那正是这个 scope 的定义：图幅由
    `OriginalOutputSpec`（ADR 0028）说了算，画布上的落位与缩放一个字不算数。
    `ignored` 是被忽略的变换清单，原样带进样式检查报告：**忽略而不说等于骗人**。
    """

    figure_id: str
    overrides: list[dict] = field(default_factory=list)
    w_mm: float | None = None
    h_mm: float | None = None
    px_w: int | None = None
    px_h: int | None = None
    #: 源的形态：`figure`（引擎可重渲染）/ `vector` / `raster` / `unknown`
    source_kind: str = "unknown"
    ignored: tuple[str, ...] = ()
    source_policy: str | None = None
    expected_source: dict | None = None
    figure_snapshot: dict | None = None
    figure_origin: dict | None = None
    #: 来源驱动采用（ADR 0139 §五）：用户确认时那份重画的字节摘要；带真实编辑的请求必须带它
    confirmed_reconstruction_sha256: str | None = None
    #: 画布上的标注（text / arrow / shape，QA-WIN-20）：**坐标已由前端换算到原图图幅**（图左上角为原点、mm），
    #: 且只含可见对象；图幅之外的部分由页面裁掉。为空 = 纯原图导出（请求与输出与从前逐字节相同）。
    #: 不带 x/y/w/h 之外的版面字段——页面就是图幅（`w_mm` × `h_mm`，非空时必填）。
    objects: tuple[dict, ...] = ()
    #: SVG 计算图表状态（ADR 0182，仅 fileKind === 'svg'）：模型 + 绑定。
    #: 存在时 original 导出的 SVG 格式交付**组合后的**编辑版（服务端从不可变来源
    #: 快照重算），其余格式按 svg_asset 现有规则交付或拒绝。
    chart: dict | None = None
    #: 缺省维持历史 v1 零编辑重放；原生协议携带完整原序 overrides。
    chart_render_profile: str | None = None
    #: `objects` 里前几个画在图的**下面**（图层树里放到图之下的标注）；其余在图上。`objects` 本身按 z 序（底 → 顶）。
    objects_below: int = 0
    #: 单图留白（ADR 0161 §3）：`(l, t, r, b)` mm，可为负（负值由页面裁掉）。缺席或全 0 = `()`，请求与输出与从前逐字节相同。
    #: 非零时页面 = `w_mm + l + r` × `h_mm + t + b`、面板落在 `(l, t)`，走带标注的合成路径（没有标注也走）；
    #: `objects` 的坐标已由前端换算到页面坐标（以页面左上为原点）。非零时 `w_mm` / `h_mm` 必填。
    pad_mm: tuple[float, float, float, float] | tuple[()] = ()
    #: 精确 INPUT SVG 的不可变文档资源引用；存在时必须与图表和来源 ID 同源。
    chart_source: dict | None = None
    #: 图自带的样式（导入时记下、不是用户改的那几条），随可编辑 SVG 带走
    source_overrides: list | None = None
    #: 裁这张图的剪切蒙版轮廓（ADR 0191），外 → 内；坐标与 `objects` 同一套（页面 mm）。为空 = 不裁（请求与输出与从前
    #: 逐字节相同）。非空时走带标注的合成路径（没有标注也走），图外面包同样的 `Group(clip=…)`（`plan._clipped`）。
    clip: tuple[dict, ...] = ()
    #: 画布上这张图的呈现（所见即所得，ADR 0028 §6，2026-12-13）：裁剪（归一化、顶原点、相对源图，与 RenderCore
    #: `placement` 同一约定）/ 90° 步进顺时针旋转 / 翻转 / 透明度。原样落进合成路径的面板节点（`plan._panel_node`），
    #: 顺序只在 `placement.place` 一处。全缺省 = 不套用（请求与输出与从前逐字节相同）。缩放不在此列：图幅仍是 `w_mm` × `h_mm`。
    crop: tuple[float, float, float, float] | None = None
    rotation: int = 0
    flip_h: bool = False
    flip_v: bool = False
    opacity: float = 1.0

    @property
    def has_look(self) -> bool:
        """带了画布上的裁剪 / 旋转 / 翻转 / 透明度（任一）。"""
        return (
            self.crop is not None
            or self.rotation != 0
            or self.flip_h
            or self.flip_v
            or self.opacity < 1.0
        )

    @property
    def box_mm(self) -> tuple[float, float] | None:
        """这张图在导出页面上占的框（mm）：图幅 × 裁剪，90°/270° 时宽高对调；没有图幅时 `None`。"""
        if not (self.w_mm and self.h_mm):
            return None
        w, h = float(self.w_mm), float(self.h_mm)
        if self.crop is not None:
            w, h = w * self.crop[2], h * self.crop[3]
        return (h, w) if self.rotation in (90, 270) else (w, h)

    def look_fields(self) -> dict:
        """面板节点 / 身份 / 回显里的呈现字段：只带非缺省的（全缺省 = 空 dict）。"""
        return {
            **({"crop": dict(zip("xywh", self.crop))} if self.crop is not None else {}),
            **({"rotation": self.rotation} if self.rotation else {}),
            **({"flip_h": True} if self.flip_h else {}),
            **({"flip_v": True} if self.flip_v else {}),
            **({"opacity": self.opacity} if self.opacity < 1.0 else {}),
        }

    @property
    def page_mm(self) -> tuple[float, float] | None:
        """页面尺寸（mm）：图在页面上的框（`box_mm`）+ 留白；没有图幅时 `None`。无留白、无呈现时就是图幅。"""
        box = self.box_mm
        if box is None:
            return None
        left, top, right, bottom = self.pad_mm or (0.0, 0.0, 0.0, 0.0)
        return box[0] + left + right, box[1] + top + bottom


#: 多页 PDF 一次最多合几页。上限不是审美：每页各走一次单页导出，几百页的作业是在卡住 worker。
MERGE_PAGES_MAX = 200


@dataclass(frozen=True)
class MergePdf:
    """把若干张图合成**一个多页 PDF**（#1370，PdfPages 导出）。

    `pages` 按页序给出每一页的来源（与 `original` 同一个形状，各带自己的 overrides / 快照引用），
    页序由请求定、后端不改：前端按 `pdf_pages.page_stems` 的顺序传。同一张图出现多次 = 这一页按页序重复放
    （不做快照、只提示：重复的页取同一份单页导出）。只在 `scope=original` 且格式恰为 `pdf` 时合法；
    此时请求的 `original` 就是第一页的来源（调用方不传 `original`）。
    """

    pages: tuple[OriginalSource, ...]

    def to_payload(self) -> dict:
        """回执里写明页数与页序（figure_id 按页序）。"""
        return {
            "page_count": len(self.pages),
            "figure_ids": [p.figure_id for p in self.pages],
        }


@dataclass(frozen=True)
class InspectionPolicy:
    """产物检查政策：`mode` ∈ `INSPECTION_POLICIES`；`profile_id` 只在 strict 下有意义（阈值出处）。"""

    mode: str = INSPECTION_STANDARD
    profile_id: str | None = None

    def to_payload(self) -> dict:
        return {"mode": self.mode, "profile_id": self.profile_id}


@dataclass(frozen=True)
class ExportRequest:
    scope: str
    formats: tuple[str, ...]
    filename: str
    #: **只在有位图格式时是数字**，否则是 `None`。`None` 与 `600` 是两个不同的
    #: 答案：前者说的是"这次导出里 PPI 没有意义"，把它压成一个默认数字，界面
    #: 就会去显示一个不影响任何东西的设置（T-49 同款）。
    ppi: int | None
    background: str
    overwrite: str
    validation_policy: str
    acknowledged: tuple[str, ...]
    include_report: bool
    document_id: str | None
    document_revision: str | None
    canvas: CanvasSource | None = None
    original: OriginalSource | None = None
    #: 旧契约（`stem` + 时间戳后缀）。新界面一律 `False`。
    legacy_naming: bool = False
    #: 产物检查政策（U08）。缺省 standard；老客户端没有这一段。
    inspection: InspectionPolicy = field(default_factory=InspectionPolicy)
    #: 合成一个多页 PDF（#1370）；`None` = 现有的单图导出。
    merge_pdf: MergePdf | None = None
    #: 同时导出一份写进了这些调整的脚本（ADR 0171）。只有 `scope=original` 才可能为真。
    include_script: bool = False
    #: 「EPS 按不透明导出」：EPS 里的画布标注把半透明压成 100%（颜色不变，不和白色混），其余格式照旧保留。
    #: 只对 `scope=original` 有意义；缺省 False 时请求、计划身份与产物与从前逐字节相同。
    eps_opaque: bool = False
    #: 「文字转为轮廓」（ADR 0144 修订 2026-12-21）：这次的 SVG 把文字画成字形轮廓，不写 `<text>`。
    #: 只在格式里有 SVG 时可能为真；缺省 False 时请求、计划身份与产物与从前逐字节相同。
    svg_outline_text: bool = False
    #: 画布 PDF 的四项附加：`normalize` 缺省全开（旧契约除外）；显式 False 才关。非画布 PDF 恒为 False
    pdf_panel_bookmarks: bool = False
    pdf_panel_layers: bool = False
    pdf_annotation_layer: bool = False
    pdf_text_attachment: bool = False

    @property
    def has_raster(self) -> bool:
        return any(f in RASTER_FORMATS for f in self.formats)

    @property
    def has_vector(self) -> bool:
        return any(f in VECTOR_FORMATS for f in self.formats)

    def to_payload(self) -> dict:
        """回给界面的形态（结果里要回显这次用的到底是什么设置）。"""
        return {
            "scope": self.scope,
            "formats": list(self.formats),
            "filename": self.filename,
            "ppi": self.ppi,
            "background": self.background,
            "overwrite": self.overwrite,
            "validation_policy": self.validation_policy,
            "acknowledged": list(self.acknowledged),
            "include_report": self.include_report,
            "document_id": self.document_id,
            "document_revision": self.document_revision,
            "figure_id": self.original.figure_id if self.original else None,
            "inspection": self.inspection.to_payload(),
            **({"merge_pdf": self.merge_pdf.to_payload()} if self.merge_pdf is not None else {}),
            **({"eps_opaque": True} if self.eps_opaque else {}),
            **({"svg_outline_text": True} if self.svg_outline_text else {}),
            **({"pdf_panel_bookmarks": True} if self.pdf_panel_bookmarks else {}),
            **({"pdf_panel_layers": True} if self.pdf_panel_layers else {}),
            **({"pdf_annotation_layer": True} if self.pdf_annotation_layer else {}),
            **({"pdf_text_attachment": True} if self.pdf_text_attachment else {}),
            **(
                {"expected_source": self.original.expected_source}
                if self.original and self.original.expected_source is not None
                else {}
            ),
            **(
                {"source_policy": self.original.source_policy}
                if self.original and self.original.source_policy is not None
                else {}
            ),
            **(
                {"confirmed_reconstruction_sha256": (self.original.confirmed_reconstruction_sha256)}
                if self.original and self.original.confirmed_reconstruction_sha256 is not None
                else {}
            ),
            **(
                {"figure_snapshot": self.original.figure_snapshot}
                if self.original and self.original.figure_snapshot is not None
                else {}
            ),
            **(
                {"figure_origin": self.original.figure_origin}
                if self.original and self.original.figure_origin is not None
                else {}
            ),
            **(
                {"chart_source": self.original.chart_source}
                if self.original and self.original.chart_source is not None
                else {}
            ),
        }


# ------------------------------ RenderPlan 引用 ------------------------------
#: RenderPlan 引用形态的版本（统一实施包 U01，ADR 0053）。加可选字段不升。
RENDER_PLAN_VERSION = 1

#: 进 `plan_identity` 的请求字段——**渲染语义**那一部分。`filename` / `overwrite` /
#: `include_report` / `document_*` 是交付与记账，不改变画出来的像素，所以不在列。
_PLAN_IDENTITY_FIELDS = ("scope", "formats", "ppi", "background")


def render_plan_ref(req: ExportRequest, resources: list[dict]) -> dict:
    """RenderPlan **引用**：规范化的 ExportRequest + 资源引用 + 公开身份。

    U01 只做引用与身份，不做渲染（04 §2：无文件扫描 / 包安装 / 任意脚本）。
    `resources` 是 `figcapture.SourceArtifact.to_payload()` 的列表——每个面板
    的源图产物；这里**只引用**它们的语义身份与字节 hash，不打开文件。

    `plan_identity` 由请求的渲染语义 + 每个资源的语义坐标（`source_id` / `origin` /
    `kind` / 回执的**公开**身份 `receipt_identity` / `patch_hash`）派生；`receipt_id`
    （由私有失效键 + generation 派生）只作实例元数据留在 `resources` 里、**不进**身份
    ——否则同一语义在另一台机器或下一代会话上就是另一个「公开」身份（Codex #451 P2）。
    资源的字节 hash 单列在 `input_bytes` 里（04 §3：最终文件 hash 是另一个字段，
    不回写进身份形成自引用）。
    """
    import hashlib
    import json

    if not isinstance(resources, list) or not all(isinstance(r, dict) for r in resources):
        raise ValueError("resources 必须是 SourceArtifact payload 的列表")
    refs = []
    semantic_refs = []
    for r in resources:
        for key in ("source_id", "origin", "kind", "bytes_sha256"):
            if not r.get(key):
                raise ValueError(f"资源引用缺 {key}: {r!r}")
        if r["origin"] == "execution" and not r.get("receipt_identity"):
            raise ValueError(f"execution 资源必须带回执的公开身份 receipt_identity: {r!r}")
        semantic = {
            "source_id": r["source_id"],
            "origin": r["origin"],
            "kind": r["kind"],
            "receipt_identity": r.get("receipt_identity"),
            "patch_hash": r.get("patch_hash"),
            **(
                {"render_revision": r["render_revision"]}
                if r["origin"] == figcapture.ORIGIN_DECLARATIVE
                else {}
            ),
        }
        semantic_refs.append(semantic)
        refs.append(
            {**semantic, "receipt_id": r.get("receipt_id"), "generation": r.get("generation")}
        )
    semantic = {k: getattr(req, k) for k in _PLAN_IDENTITY_FIELDS}
    semantic["formats"] = list(req.formats)
    if req.canvas is not None:
        semantic["canvas"] = {
            "page_w_mm": req.canvas.page_w_mm,
            "page_h_mm": req.canvas.page_h_mm,
            # A private execution reference selects the input; the resolved
            # resource's public receipt identity supplies render semantics.
            "objects": [
                {k: v for k, v in obj.items() if k not in ("figure_origin", "bookmark_title")}
                for obj in req.canvas.objects
            ],
        }
    if req.original is not None:
        semantic["original"] = {
            "figure_id": req.original.figure_id,
            "overrides": req.original.overrides,
            "w_mm": req.original.w_mm,
            "h_mm": req.original.h_mm,
            "px_w": req.original.px_w,
            "px_h": req.original.px_h,
            "source_kind": req.original.source_kind,
            **({"objects": list(req.original.objects)} if req.original.objects else {}),
            **(
                {"objects_below": req.original.objects_below}
                if req.original.objects and req.original.objects_below
                else {}
            ),
            **({"pad_mm": list(req.original.pad_mm)} if req.original.pad_mm else {}),
            **req.original.look_fields(),
            **({"chart": req.original.chart} if req.original.chart is not None else {}),
            **(
                {"chart_render_profile": req.original.chart_render_profile}
                if req.original.chart_render_profile is not None
                else {}
            ),
            **(
                {"chart_source": req.original.chart_source}
                if req.original.chart_source is not None
                else {}
            ),
            **(
                {"source_overrides": req.original.source_overrides}
                if req.original.source_overrides
                else {}
            ),
            **({"clip": list(req.original.clip)} if req.original.clip else {}),
            **(
                {"expected_source": req.original.expected_source}
                if req.original.expected_source is not None
                else {}
            ),
            **(
                {"source_policy": req.original.source_policy}
                if req.original.source_policy is not None
                else {}
            ),
            **(
                {"confirmed_reconstruction_sha256": (req.original.confirmed_reconstruction_sha256)}
                if req.original.confirmed_reconstruction_sha256 is not None
                else {}
            ),
        }
    if req.eps_opaque:
        semantic["eps_opaque"] = True
    if req.svg_outline_text:
        semantic["svg_outline_text"] = True
    if req.merge_pdf is not None:
        semantic["merge_pdf"] = [
            {
                "figure_id": p.figure_id,
                "overrides": p.overrides,
                **({"pad_mm": list(p.pad_mm)} if p.pad_mm else {}),
                **p.look_fields(),
                **({"clip": list(p.clip)} if p.clip else {}),
                **({"chart": p.chart} if p.chart is not None else {}),
                **(
                    {"chart_render_profile": p.chart_render_profile}
                    if p.chart_render_profile is not None
                    else {}
                ),
                **({"chart_source": p.chart_source} if p.chart_source is not None else {}),
            }
            for p in req.merge_pdf.pages
        ]
    canon = json.dumps(
        {
            "render_plan_version": RENDER_PLAN_VERSION,
            "request": semantic,
            "resources": semantic_refs,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return {
        "render_plan_version": RENDER_PLAN_VERSION,
        "plan_identity": "sha256:" + hashlib.sha256(canon.encode("utf-8")).hexdigest(),
        "request": req.to_payload(),
        "resources": refs,
        "input_bytes": [
            {"source_id": r["source_id"], "bytes_sha256": r["bytes_sha256"]} for r in resources
        ],
    }


def _one_of(value: Any, allowed: tuple[str, ...], default: str, code: str) -> str:
    if value is None:
        return default
    text = str(value)
    if text not in allowed:
        # params 只放 `value`：文案里列不下全部合法取值，而
        # `test_placeholders_match_the_params_the_backend_sends` 要求
        # 占位符与 params **逐个对上**——多给一个用不上的键就是一条假承诺
        raise ExportRequestError(
            code, f"不认识的取值：{text}（合法值：{allowed}）", {"value": text}
        )
    return text


def _formats(raw: Any, allowed: tuple[str, ...], *, allow_empty: bool = False) -> tuple[str, ...]:
    """`allow_empty`：这次还要一份修改后的脚本（ADR 0171），不选任何图片格式也是一次合法的导出。"""
    if allow_empty and not raw:
        return ()
    if raw is None:
        raise ExportRequestError("no_format", "至少要选一种输出格式", {})
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        raise ExportRequestError("bad_formats", "格式必须是一个列表", {})
    seen: list[str] = []
    for f in raw:
        text = str(f).lower()
        if text not in allowed:
            raise ExportRequestError(
                "unsupported_format", f"不支持的格式：{text}", {"format": text}
            )
        if text not in seen:
            seen.append(text)
    if not seen:
        raise ExportRequestError("no_format", "至少要选一种输出格式", {})
    # 顺序固定成枚举的顺序：结果里的 outputs[] 与界面上的清单要能逐项对上，
    # 而请求里的顺序取决于用户点勾选框的先后——那不是一个稳定的身份
    return tuple(f for f in allowed if f in seen)


def _ppi(raw: Any, *, has_raster: bool) -> int | None:
    if not has_raster:
        # 只出 PDF 时 PPI 无意义。**回 None 而不是回默认值**，
        # 界面据此把整行藏起来（§五：PPI 只在位图输出时出现）
        return None
    if raw is None:
        return PPI_DEFAULT
    try:
        value = int(float(raw))
    except (TypeError, ValueError) as exc:
        raise ExportRequestError(
            "bad_ppi", f"分辨率不是一个数：{raw!r}", {"value": str(raw)}
        ) from exc
    if value < PPI_MIN or value > PPI_MAX:
        raise ExportRequestError(
            "ppi_out_of_range",
            f"分辨率要在 {PPI_MIN}–{PPI_MAX} 之间",
            {"value": value, "min": PPI_MIN, "max": PPI_MAX},
        )
    return value


def _float(raw: Any, name: str) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ExportRequestError("bad_geometry", f"{name} 不是一个数", {"field": name}) from exc
    if value <= 0 or value != value or value in (float("inf"), float("-inf")):
        raise ExportRequestError("bad_geometry", f"{name} 必须是正的有限数", {"field": name})
    return value


def _source_basis(source, patches=()):
    try:
        return figcapture.artifact_request(
            source.get("source_policy"), source.get("expected_source"), patches
        )
    except figcapture.ArtifactContextError as exc:
        raise ExportRequestError(
            exc.code, str(exc), {"reason": exc.reason, "retryable": exc.retryable}
        ) from exc


def _figure_snapshot(source):
    if "figure_snapshot" not in source:
        return None
    from .svgstore import validate_reference

    try:
        return validate_reference(source["figure_snapshot"])
    except ValueError as exc:
        raise ExportRequestError("bad_request", "Invalid Figure snapshot reference", {}) from exc


def _figure_origin(source, source_id):
    if "figure_origin" not in source:
        return None
    if any(
        key in source
        for key in (
            "chart",
            "chart_source",
            "source_policy",
            "expected_source",
            "confirmed_reconstruction_sha256",
        )
    ):
        raise ExportRequestError("bad_request", "Conflicting Figure sources", {})
    from .svgstore import validate_origin

    try:
        return validate_origin(source["figure_origin"], source_id=source_id)
    except (ValueError, TypeError, RecursionError) as exc:
        raise ExportRequestError("bad_request", "Invalid historical Figure input", {}) from exc


#: `original.objects` 里允许的类型：标注（ADR 0185 加自由路径 `path`、M6 加路径文字 `pathText`）。面板不许（图自己就是 `figure_id`；
#: 第二张图是整版的事）。
ORIGINAL_OBJECT_TYPES = ("text", "arrow", "shape", "path", "pathText")


def _original_objects(source: dict) -> tuple[dict, ...]:
    raw = source.get("objects")
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ExportRequestError("bad_objects", "original.objects 必须是一个列表", {})
    objects = []
    for obj in raw:
        if not isinstance(obj, dict) or obj.get("type") not in ORIGINAL_OBJECT_TYPES:
            raise ExportRequestError(
                "bad_objects",
                "original.objects 只能是 text / arrow / shape / path / pathText 标注",
                {},
            )
        objects.append(obj)
    if objects and not (source.get("w_mm") and source.get("h_mm")):
        raise ExportRequestError("bad_objects", "带标注的原图导出必须给出原图图幅 w_mm / h_mm", {})
    return tuple(objects)


def _pad_mm(source: dict) -> tuple[float, float, float, float] | tuple[()]:
    """`original.pad_mm: [l, t, r, b]`（mm，可为负）→ 元组；缺席或全 0 → `()`（与没有这个键逐字节相同）。

    页面（图幅 + 留白）必须是正的有限数，否则 `bad_pad`：碰磁盘之前拒绝。
    """
    raw = source.get("pad_mm")
    if raw is None:
        return ()
    bad = ExportRequestError(
        "bad_pad", "original.pad_mm 必须是四个有限数 [左, 上, 右, 下]（mm）", {}
    )
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        raise bad
    vals = []
    for v in raw:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise bad
        vals.append(float(v))
    if not any(vals):
        return ()
    if not (source.get("w_mm") and source.get("h_mm")):
        raise ExportRequestError("bad_pad", "带留白的原图导出必须给出原图图幅 w_mm / h_mm", {})
    page_w = float(source["w_mm"]) + vals[0] + vals[2]
    page_h = float(source["h_mm"]) + vals[1] + vals[3]
    if not (page_w > 0 and page_h > 0):
        raise ExportRequestError(
            "bad_pad",
            "留白（负值为裁切）让页面尺寸不再是正数",
            {},
        )
    return tuple(vals)


def _original_look(source: dict) -> tuple:
    """`crop` / `rotation` / `flip_h` / `flip_v` / `opacity`（画布上的呈现，ADR 0028 §6）。

    缺席 = 不套用。不合法一律 `bad_look`（碰磁盘之前）：crop 的判据与 RenderCore `ir._crop` 同一条
    （同源对 `tests/golden/crop_bounds_vectors.json`），rotation 只收 90° 倍数，opacity 在 [0, 1]。
    带呈现时必须给图幅（页面要按裁后 / 转后的框算）。
    """
    bad = ExportRequestError("bad_look", "original 的裁剪 / 旋转 / 翻转 / 透明度不合法", {})
    raw_crop = source.get("crop")
    crop = None
    if raw_crop is not None:
        if not isinstance(raw_crop, dict):
            raise bad
        vals = []
        for k in "xywh":
            v = raw_crop.get(k)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise bad
            vals.append(float(v))
        try:
            ir_crop(tuple(vals), "original.crop")
        except IRError as exc:
            raise bad from exc
        crop = None if tuple(vals) == (0.0, 0.0, 1.0, 1.0) else tuple(vals)
    rot_raw = source.get("rotation", 0) or 0
    if (
        isinstance(rot_raw, bool)
        or not isinstance(rot_raw, (int, float))
        or not math.isfinite(rot_raw)
    ):
        raise bad
    if float(rot_raw) % 90 != 0:
        raise bad
    rotation = int(float(rot_raw)) % 360
    flips = []
    for k in ("flip_h", "flip_v"):
        v = source.get(k, False)
        if v is None:
            v = False
        if not isinstance(v, bool):
            raise bad
        flips.append(v)
    op_raw = source.get("opacity", 1.0)
    if op_raw is None:
        op_raw = 1.0
    if (
        isinstance(op_raw, bool)
        or not isinstance(op_raw, (int, float))
        or not math.isfinite(op_raw)
    ):
        raise bad
    if not 0.0 <= float(op_raw) <= 1.0:
        raise bad
    opacity = float(op_raw)
    look = crop is not None or rotation or any(flips) or opacity < 1.0
    if look and not (source.get("w_mm") and source.get("h_mm")):
        raise ExportRequestError(
            "bad_look", "带裁剪 / 旋转 / 翻转 / 透明度的原图导出必须给出图幅 w_mm / h_mm", {}
        )
    return crop, rotation, flips[0], flips[1], opacity


def _objects_below(source: dict, count: int) -> int:
    raw = source.get("objects_below")
    if raw is None:
        return 0
    if isinstance(raw, bool) or not isinstance(raw, int) or not 0 <= raw <= count:
        raise ExportRequestError("bad_objects", "objects_below 必须是 0 到标注个数之间的整数", {})
    return raw


def _chart_state(raw: Any) -> dict | None:
    """只冻结已验证的模型/绑定；无字段的旧请求保持原合同。"""
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) != {"model", "binding"}:
        raise ExportRequestError("chart_model_invalid", "chart 必须包含 model 和 binding", {})
    try:
        chartmodel.validate_model(raw["model"])
        chartmodel.validate_binding(raw["binding"], raw["model"])
    except chartmodel.ChartModelError as exc:
        raise ExportRequestError(exc.code, exc.detail, {}) from exc
    return deepcopy(raw)


def _chart_render_state(source: dict) -> tuple[dict | None, str | None, list[dict]]:
    """图表使用同一 profile/完整 edits 判据；普通来源保留既有过滤合同。"""
    chart = _chart_state(source.get("chart"))
    if chart is None:
        if "chart_render_profile" in source:
            raise ExportRequestError("chart_model_invalid", "chart profile requires chart", {})
        return None, None, []
    try:
        profile = (
            chartprofile.validate_profile(source["chart_render_profile"])
            if "chart_render_profile" in source
            else None
        )
        edits = chartprofile.validate_overrides(
            source.get("overrides", []), render_profile=profile or chartprofile.LEGACY_PROFILE
        )
    except chartprofile.ChartProfileError as exc:
        raise ExportRequestError(exc.code, exc.detail, {}) from exc
    return chart, profile, edits


def _chart_source(source: dict, chart: dict | None, source_id: object) -> dict | None:
    if "chart_source" not in source:
        return None
    if chart is None:
        raise ExportRequestError("chart_model_invalid", "chart source requires chart", {})
    try:
        return deepcopy(
            documents.validate_chart_source(
                source["chart_source"],
                source_id=source_id if isinstance(source_id, str) else "",
                scene_digest=chart["model"]["scene_digest"],
            )
        )
    except documents.DocumentError as exc:
        raise ExportRequestError(exc.code, exc.message, {}) from exc


def _chart_canvas_object(source: dict) -> dict:
    if not any(key in source for key in ("chart", "chart_render_profile", "chart_source")):
        return source
    if source.get("type") != "panel":
        if "chart_render_profile" in source:
            raise ExportRequestError("chart_model_invalid", "chart profile requires panel", {})
        if "chart_source" in source:
            raise ExportRequestError("chart_model_invalid", "chart source requires panel", {})
    chart, _profile, edits = _chart_render_state(source)
    chart_source = _chart_source(source, chart, source.get("id"))
    return {
        **source,
        "chart": chart,
        **({"overrides": edits} if chart is not None and "overrides" in source else {}),
        **({"chart_source": chart_source} if chart_source is not None else {}),
    }


def _source_overrides(source: dict, chart: dict | None, profile: str | None) -> list | None:
    """图自带的样式（`original.source_overrides`）：与 `overrides` 同一判据，缺席或空 = 没有。"""
    if not source.get("source_overrides"):
        return None
    if chart is None:
        raise ExportRequestError("chart_model_invalid", "source overrides require chart", {})
    try:
        return chartprofile.validate_overrides(
            source["source_overrides"], render_profile=profile or chartprofile.LEGACY_PROFILE
        )
    except chartprofile.ChartProfileError as exc:
        raise ExportRequestError(exc.code, exc.detail, {}) from exc


def _original_clip(source: dict) -> tuple[dict, ...]:
    """`original.clip`（ADR 0191）：裁这张图的蒙版轮廓，一律是路径的几何；缺席 = 不裁。带它必须给出图幅。"""
    raw = source.get("clip")
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(
        isinstance(m, dict) and m.get("type") == "path" for m in raw
    ):
        raise ExportRequestError("bad_objects", "original.clip 只能是路径轮廓的列表", {})
    if raw and not (source.get("w_mm") and source.get("h_mm")):
        raise ExportRequestError(
            "bad_objects", "带剪切蒙版的原图导出必须给出原图图幅 w_mm / h_mm", {}
        )
    return tuple(raw)


def _original_source(source: Any) -> OriginalSource:
    """`original` 段（以及多页 PDF 里每一页的来源）→ `OriginalSource`。**一份解析，两处用**。"""
    if not isinstance(source, dict):
        raise ExportRequestError("missing_original", "按原图导出缺少 original 段", {})
    figure_id = str(source.get("figure_id") or "")
    if not figure_id:
        raise ExportRequestError("missing_figure", "按原图导出没有说是哪一张图", {})
    origin = _figure_origin(source, figure_id)
    chart, profile, edits = _chart_render_state(source)
    if chart is not None:
        overrides = edits
        frozen_overrides = edits
    else:
        overrides = source.get("overrides") or []
        if not isinstance(overrides, list):
            raise ExportRequestError("bad_overrides", "overrides 必须是一个列表", {})
        frozen_overrides = [o for o in overrides if isinstance(o, dict)]
    objects = _original_objects(source)
    crop, rotation, flip_h, flip_v, opacity = _original_look(source)
    out = OriginalSource(
        crop=crop,
        rotation=rotation,
        flip_h=flip_h,
        flip_v=flip_v,
        opacity=opacity,
        objects=objects,
        clip=_original_clip(source),
        objects_below=_objects_below(source, len(objects)),
        pad_mm=_pad_mm(source),
        figure_id=figure_id,
        source_policy=source.get("source_policy"),
        expected_source=_source_basis(source, overrides),
        figure_snapshot=_figure_snapshot(source),
        figure_origin=origin,
        confirmed_reconstruction_sha256=source.get("confirmed_reconstruction_sha256"),
        overrides=frozen_overrides,
        w_mm=float(source["w_mm"]) if source.get("w_mm") else None,
        h_mm=float(source["h_mm"]) if source.get("h_mm") else None,
        px_w=int(source["px_w"]) if source.get("px_w") else None,
        px_h=int(source["px_h"]) if source.get("px_h") else None,
        source_kind=str(source.get("source_kind") or "unknown"),
        ignored=tuple(str(x) for x in (source.get("ignored") or [])),
        chart=chart,
        chart_render_profile=profile,
        chart_source=_chart_source(source, chart, figure_id),
        source_overrides=_source_overrides(source, chart, profile),
    )
    page = out.page_mm
    if (out.pad_mm or out.has_look) and page is not None and not (page[0] > 0 and page[1] > 0):
        raise ExportRequestError("bad_pad", "留白（负值为裁切）让页面尺寸不再是正数", {})
    return out


def _merge_pdf(spec: dict, formats: tuple[str, ...]) -> MergePdf | None:
    """`merge_pdf: {pages: [<original 段>, …]}` → `MergePdf`；没有这个键 = `None`。

    不合法的组合一律 `bad_merge`（在碰磁盘之前）：格式不是恰好 `pdf`（SVG / PNG 没有「多页」，
    混在一起会让同一个文件名对应两种东西）、同时带了 `original`（第一页的来源只有 `pages[0]` 一处）、
    页数为 0 或超过 `MERGE_PAGES_MAX`。页内的错误沿用 `original` 的码（`missing_figure` / `bad_overrides` …）。
    """
    raw = spec.get("merge_pdf")
    if raw is None:
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("pages"), list):
        raise ExportRequestError("bad_merge", "merge_pdf 必须是 {pages: [...]}", {})
    if formats != (FORMAT_PDF,):
        raise ExportRequestError("bad_merge", "多页 PDF 只能和 pdf 格式一起导出", {})
    if spec.get("original") is not None:
        raise ExportRequestError("bad_merge", "多页 PDF 的第一页来源只能在 pages 里给", {})
    pages = raw["pages"]
    if not pages or len(pages) > MERGE_PAGES_MAX:
        raise ExportRequestError("bad_merge", f"多页 PDF 的页数要在 1–{MERGE_PAGES_MAX} 之间", {})
    return MergePdf(pages=tuple(_original_source(p) for p in pages))


def normalize(spec: dict, *, allowed_formats: tuple[str, ...] = FORMATS) -> ExportRequest:
    """任意 JSON → `ExportRequest`。**缺省值只有这一处**。

    旧契约（`stem` / `items[]` + `texts[]` / 没有 `scope`）在这里被抬成新形状，
    `legacy_naming=True` 让它继续拿到带时间戳的文件名——老标签页与 CI 脚本
    的行为一个字节不变，新界面则拿到用户自己起的名字。

    `allowed_formats` 是**这个消费点**认的格式集合（缺省 `FORMATS`；引擎直接
    序列化那条路传 `ENGINE_FORMATS`）。它只决定"认不认"与顺序，其余规则一份。
    """
    if not isinstance(spec, dict):
        raise ExportRequestError("bad_request", "请求体不是一个对象", {})

    if spec.get("source_policy") is not None:
        raise ExportRequestError(
            "artifact_source_unavailable",
            "Source policy belongs to each source.",
            {"reason": "unsupported_render_state", "retryable": False},
        )
    legacy = "filename" not in spec
    scope = _one_of(spec.get("scope"), SCOPES, SCOPE_CANVAS, "bad_scope")
    # 修改后的脚本（ADR 0171）属于「这一张图」：画布 / 多页 PDF 是版面，不是哪个脚本画出来的。
    # 旧契约没有这个选项，发了也不认（它的文件名规则里没有这种产物）
    include_script = bool(spec.get("include_edited_script")) and not legacy
    if include_script and (scope != SCOPE_ORIGINAL or spec.get("merge_pdf") is not None):
        raise ExportRequestError("script_export_not_for_canvas", "整版导出不能附带脚本", {})
    formats = _formats(spec.get("formats"), allowed_formats, allow_empty=include_script)
    canvas_pdf = scope == SCOPE_CANVAS and FORMAT_PDF in formats
    # 画布 PDF 的书签 / 面板图层 / 标注图层 / 文字附件：缺省全开（12-05 维护者「全部都默认启用，不加开关」），
    # 显式 False 才关；旧契约（legacy）仍缺省关，老客户端的产物逐字节不变
    pdf_extras_default = canvas_pdf and not legacy
    pdf_panel_bookmarks = spec.get("pdf_panel_bookmarks", pdf_extras_default)
    if type(pdf_panel_bookmarks) is not bool or (pdf_panel_bookmarks and not canvas_pdf):
        raise ExportRequestError("bad_request", "PDF panel bookmarks require a canvas PDF", {})
    pdf_panel_layers = spec.get("pdf_panel_layers", pdf_extras_default)
    if type(pdf_panel_layers) is not bool or (pdf_panel_layers and not canvas_pdf):
        raise ExportRequestError("bad_request", "PDF panel layers require a canvas PDF", {})
    pdf_annotation_layer = spec.get("pdf_annotation_layer", pdf_extras_default)
    if type(pdf_annotation_layer) is not bool or (pdf_annotation_layer and not canvas_pdf):
        raise ExportRequestError("bad_request", "PDF annotation layers require a canvas PDF", {})
    pdf_text_attachment = spec.get("pdf_text_attachment", pdf_extras_default)
    if type(pdf_text_attachment) is not bool or (pdf_text_attachment and not canvas_pdf):
        raise ExportRequestError("bad_request", "PDF text attachments require a canvas PDF", {})
    # 「EPS 按不透明导出」：只认严格的 True（不是真值），旧契约与整版导出没有这个选项
    eps_opaque = spec.get("eps_opaque") is True and not legacy and scope == SCOPE_ORIGINAL
    # 「SVG 文字转为轮廓」：同样只认严格的 True；不导 SVG 时这个选项没有对象，按没选处理（请求逐字节不变）
    svg_outline_text = spec.get("svg_outline_text") is True and not legacy and FORMAT_SVG in formats
    has_raster = any(f in RASTER_FORMATS for f in formats)
    ppi = _ppi(spec.get("ppi", spec.get("dpi")), has_raster=has_raster)

    if legacy:
        filename = legacy_stem(spec.get("stem"))
    else:
        raw_name = str(spec.get("filename") or "")
        filename = strip_output_extension(raw_name, formats)
        bad = check_filename(filename)
        if bad is not None:
            raise ExportRequestError("bad_filename", f"文件名不合法（{bad}）", {"reason": bad})

    overwrite_raw = spec.get("overwrite")
    if isinstance(overwrite_raw, bool):
        # 旧契约里 `overwrite` 是个布尔（`scripts/smoke_app.py` 至今这么发）
        overwrite_raw = OVERWRITE_REPLACE if overwrite_raw else None
    overwrite = _one_of(
        overwrite_raw,
        OVERWRITE_POLICIES,
        # 旧路径带时间戳，天生撞不了车；新路径默认问一句
        OVERWRITE_REPLACE if legacy else OVERWRITE_ASK,
        "bad_overwrite",
    )

    background = _one_of(spec.get("background"), BACKGROUNDS, BACKGROUND_WHITE, "bad_background")
    validation = spec.get("validation") or {}
    if not isinstance(validation, dict):
        raise ExportRequestError("bad_validation", "validation 必须是一个对象", {})
    policy = _one_of(validation.get("policy"), VALIDATION_POLICIES, VALIDATION_BLOCK, "bad_policy")
    acknowledged = tuple(
        str(c) for c in (validation.get("acknowledged") or []) if isinstance(c, (str, int))
    )

    inspection_raw = spec.get("inspection")
    if inspection_raw is None:
        inspection = InspectionPolicy()
    elif isinstance(inspection_raw, dict):
        mode = _one_of(
            inspection_raw.get("mode"), INSPECTION_POLICIES, INSPECTION_STANDARD, "bad_inspection"
        )
        pid = inspection_raw.get("profile_id")
        inspection = InspectionPolicy(mode=mode, profile_id=str(pid) if pid else None)
    else:
        raise ExportRequestError("bad_inspection", "inspection 必须是一个对象", {"value": ""})

    canvas = original = merge_pdf = None
    if scope == SCOPE_CANVAS:
        if spec.get("merge_pdf") is not None:
            raise ExportRequestError("bad_merge", "多页 PDF 只能按原图导出", {})
        source = spec.get("canvas") if isinstance(spec.get("canvas"), dict) else spec
        objects = source.get("objects")
        if objects is None:  # 更老的契约：items[] + texts[]（文字恒在最上）
            objects = [{"type": "panel", **it} for it in (spec.get("items") or [])] + [
                {"type": "text", **t} for t in (spec.get("texts") or [])
            ]
        if not isinstance(objects, list):
            raise ExportRequestError("bad_objects", "objects 必须是一个列表", {})
        for obj in objects:
            if isinstance(obj, dict):
                _source_basis(obj, obj.get("overrides"))
                _figure_snapshot(obj)
                _figure_origin(obj, obj.get("id"))
        canvas = CanvasSource(
            page_w_mm=_float(source.get("page_w_mm"), "page_w_mm"),
            page_h_mm=_float(source.get("page_h_mm"), "page_h_mm"),
            objects=[_chart_canvas_object(o) for o in objects if isinstance(o, dict)],
        )
    else:
        merge_pdf = _merge_pdf(spec, formats)
        if merge_pdf is not None:
            original = merge_pdf.pages[0]
        else:
            original = _original_source(spec.get("original"))

    return ExportRequest(
        scope=scope,
        formats=formats,
        filename=filename,
        ppi=ppi,
        background=background,
        overwrite=overwrite,
        validation_policy=policy,
        acknowledged=acknowledged,
        include_report=bool(spec.get("include_style_check_report") or spec.get("proof")),
        merge_pdf=merge_pdf,
        document_id=str(spec["document_id"]) if spec.get("document_id") else None,
        document_revision=(
            str(spec["document_revision"]) if spec.get("document_revision") else None
        ),
        canvas=canvas,
        original=original,
        legacy_naming=legacy,
        inspection=inspection,
        include_script=include_script,
        eps_opaque=eps_opaque,
        svg_outline_text=svg_outline_text,
        pdf_panel_bookmarks=pdf_panel_bookmarks,
        pdf_panel_layers=pdf_panel_layers,
        pdf_annotation_layer=pdf_annotation_layer,
        pdf_text_attachment=pdf_text_attachment,
    )
