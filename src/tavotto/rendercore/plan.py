"""RenderPlan —— 从规范化的 `ExportRequest` 编译出 Render IR（统一实施包 U06，ADR 0059）。

04_ARCHITECTURE §2 那一行：*规范化原 ExportRequest、资源引用、顺序 / 单位 / 变换 / clip、
已排字形；无文件扫描 / 包安装 / 任意脚本*。这里做的就是这句话：

* **输入**只有三样：`exportreq.ExportRequest`（「要什么」的唯一定义，缺省值不在这里
  重复）、`sources.SourceResolver`（面板 → 冻结源）、`typography.FaceProvider`（族 →
  脸）。不读项目目录、不起子进程、不碰网络。
* **身份**复用 U01 的 `exportreq.render_plan_ref()`：`plan_identity` 由请求的渲染语义 +
  每个资源的语义坐标派生，字节 hash 单列（04 §3 三种身份不混）。本模块不再造第二个
  身份函数。
* **画布 → IR 的换算只在 `compile_page()` 一处**：毫米 → pt（`ir.mm2pt`），顶原点 y 向下 →
  左下原点 y 向上（`page_h_pt - y - h`），对象旋转 → `Group.transform`（CSS 顺时针 =
  y 向上空间里的负角）。写入器不知道毫米，也不再翻 y（RC-008）。
* **paint order = `objects` 的列表顺序**。`hidden` 的对象不进 IR，id 记在 `dropped_hidden`；
  同层顺序原样保留，不按 id / 类型排序（RC-009）。
* 文字经 `typography.layout_text()` 变成 `ShapedText`（已排字形），Arrow / Shape / Path（自由路径，
  ADR 0185）经 `geometry` 变成 `Path`，面板变成 `ImportedPage`（PDF）或 `Image`（位图）+ 一条
  `FileResource`（冻结源的语义身份 + 字节 hash）；面板的 crop / 旋转 / 翻转只记在节点上，
  落位的矩阵由写入器经 `placement.place()` 算（顺序合同只有那一份）。
* 编译完立刻 `ir.validate()`：非法数字 / 尺寸 / 资源引用在这里被拒，写入器只收合法的页。

`scope=original` 在 U06 没有生产者（页面尺寸要探源页，U08 接 probe），`compile_plan()`
对它抛 `PlanError("scope_not_compiled")`，不猜一个页面尺寸出来。

纯标准库。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

from ..engine import exportreq
from . import geometry, pathtext, typography, vertical
from .ir import (
    IDENTITY,
    RGB,
    FileResource,
    Glyph,
    GlyphRun,
    Group,
    Image,
    ImportedPage,
    Matrix,
    Node,
    Page,
    Paint,
    Path,
    Resource,
    ShapedText,
    Stroke,
    apply,
    compose,
    hex2rgb,
    is_native_svg,
    mm2pt,
    rotate_about,
    unsupported_for,
    validate,
)
from .sourcefont import UserFontUnavailable, parse_source_font
from .sources import FrozenSource, SourceError, SourceResolver
from .typography import FaceProvider, FaceSet, faces_for, synthesized

PLAN_ERROR_CODES = (
    "scope_not_compiled",  # scope=original 本切片不编译
    "bad_object",  # 对象缺必填字段 / 类型不认识
    "source",  # SourceResolver 抛的错（原 code 在 params["source_code"]）
    "fonts",  # 字体不可用（原 code 在 params["font_code"]）
)


class PlanError(ValueError):
    def __init__(self, code: str, message: str, params: dict | None = None) -> None:
        assert code in PLAN_ERROR_CODES, code
        super().__init__(message)
        self.code = code
        self.params = params or {}


@dataclass(frozen=True)
class CompiledPage:
    page: Page
    #: 被丢掉的 hidden 对象 id（按输入顺序）。
    dropped_hidden: tuple[str, ...]
    #: 编译期发现、但不阻断的事实：`[{code, object_id, ...}]`（缺字、落到 cjk 脸的字符）。
    problems: tuple[dict, ...]
    #: 用到的冻结源，按首次出现顺序（资源 key → FrozenSource）。
    sources: dict[str, FrozenSource]
    pdf_bookmark_titles: dict[int, str] = field(default_factory=dict)
    pdf_panel_layer_titles: dict[int, str] = field(default_factory=dict)
    pdf_annotation_indices: frozenset[int] = frozenset()
    pdf_annotation_text: tuple[str, ...] | None = None
    #: 给 SVG 用的那一页（ADR 0208 §七之三）：对象按文档的组嵌套、带名字、剪切组的蒙版只在组上写一次。
    #: **只有 SVG 看它**——PDF / EPS / 位图一律用 `page`（逐字节不变）。载荷里没有组也没有名字时 = None（用 `page`）。
    svg_page: Page | None = None


@dataclass(frozen=True)
class RenderPlan:
    """一次导出的完整计划：身份引用（U01 形状）+ IR + 每个格式的能力缺口。"""

    plan_ref: dict
    page: Page
    formats: tuple[str, ...]
    ppi: int | None
    background: str
    #: 格式 → `ir.unsupported_for()` 的结果（空表 = 这个格式能完整兑现）。
    unsupported: dict[str, list[dict]] = field(default_factory=dict)
    dropped_hidden: tuple[str, ...] = ()
    problems: tuple[dict, ...] = ()
    sources: dict[str, FrozenSource] = field(default_factory=dict)
    pdf_bookmark_titles: dict[int, str] = field(default_factory=dict)
    pdf_panel_layer_titles: dict[int, str] = field(default_factory=dict)
    pdf_annotation_indices: frozenset[int] = frozenset()
    pdf_annotation_text: tuple[str, ...] | None = None
    #: 见 `CompiledPage.svg_page`；None = SVG 也用 `page`
    svg_page: Page | None = None

    @property
    def plan_identity(self) -> str:
        return self.plan_ref["plan_identity"]


# ---------------------------------------------------------------------------
# 对象 → 节点
# ---------------------------------------------------------------------------
def _box_pt(o: dict, *, allow_zero: bool = False) -> tuple[float, float, float, float]:
    """对象框（毫米）→ pt。负的宽高一律拒；零宽 / 零高只有形状 / 箭头允许（一条水平线的框就是
    零高，路径照样合法），文字与面板在这里就拒——它们在降低成 IR 时会丢掉框的维度（文字变成
    基线点、面板的 rect 才会被 validate 拦），不在这里拦就没人拦了。"""
    oid = str(o.get("id", ""))
    what = o.get("id", o.get("type"))
    try:
        box = tuple(float(o[k]) for k in ("x_mm", "y_mm", "w_mm", "h_mm"))
    except (KeyError, TypeError, ValueError) as exc:
        raise PlanError(
            "bad_object", f"{what}: 缺 x_mm/y_mm/w_mm/h_mm 或不是数", {"id": oid}
        ) from exc
    if not all(math.isfinite(v) for v in box):
        raise PlanError("bad_object", f"{what}: x_mm/y_mm/w_mm/h_mm 必须是有限数", {"id": oid})
    x, y, w, h = box
    if w < 0 or h < 0 or (not allow_zero and (w == 0 or h == 0)):
        raise PlanError("bad_object", f"{what}: w_mm/h_mm 必须为正（{w} × {h}）", {"id": oid})
    return (mm2pt(x), mm2pt(y), mm2pt(w), mm2pt(h))


def _rotation_deg(o: dict, key: str = "rotation_deg") -> float:
    return float(o.get(key) or 0) % 360


def _box_to_page(x: float, y_top: float, page_h: float) -> Matrix:
    """框空间（原点框左上、y 向下）→ 页面空间（y 向上）：平移 + y 翻转。行列式 −1，可逆。"""
    return (1.0, 0.0, 0.0, -1.0, x, page_h - y_top)


def _object_transform(o: dict, page_h: float, key: str = "rotation_deg") -> Matrix:
    """框空间 → 页面空间，再绕框中心按画布语义（顺时针）旋转。"""
    x, y, w, h = _box_pt(o, allow_zero=True)
    m = _box_to_page(x, y, page_h)
    deg = _rotation_deg(o, key)
    if deg:
        m = compose(m, rotate_about(-deg, x + w / 2, page_h - (y + h / 2)))
    return m


def _panel_node(
    o: dict,
    page_h: float,
    resolver: SourceResolver,
    resources: dict[str, Resource],
    frozen: dict[str, FrozenSource],
) -> Node:
    try:
        fs = resolver.resolve(o)
    except SourceError as exc:
        raise PlanError(
            "source", str(exc), {"id": str(o.get("id", "")), "source_code": exc.code, **exc.params}
        ) from exc
    art = fs.artifact
    companion = fs.svg_representation()
    key = f"file:{art.bytes_sha256[:16]}:{art.semantic_identity()[7:23]}"
    if key not in resources:
        resources[key] = FileResource(
            source_id=art.source_id,
            kind=art.kind,
            sha256=art.bytes_sha256,
            origin=art.origin,
            semantic_identity=art.semantic_identity(),
            svg_sha256=companion.artifact.bytes_sha256 if companion is not None else None,
        )
        frozen[key] = fs
    x, y, w, h = _box_pt(o)
    rect = (x, page_h - y - h, w, h)
    crop = o.get("crop")
    crop_t = (
        (float(crop["x"]), float(crop["y"]), float(crop["w"]), float(crop["h"]))
        if isinstance(crop, dict)
        else None
    )
    opacity = o.get("opacity")
    opacity = 1.0 if opacity is None else max(0.0, min(1.0, float(opacity)))
    oid = str(o.get("id", ""))
    # 面板旋转限 90° 倍数（旧 facade 用户合同：非 90 倍数时 show_pdf_page / insert_image 不填满目标
    # 矩形，与画布语义对不上）；PDF 与位图同一条规则。
    rot = int(round(float(o.get("rotation") or 0) / 90.0)) * 90 % 360
    if art.kind == "pdf" or is_native_svg(art.kind, art.origin):
        return ImportedPage(
            resource=key,
            rect=rect,
            opacity=opacity,
            crop=crop_t,
            rotate_cw_deg=float(rot),
            flip_h=bool(o.get("flip_h")),
            flip_v=bool(o.get("flip_v")),
            object_id=oid,
        )
    return Image(
        resource=key,
        rect=rect,
        opacity=opacity,
        crop=crop_t,
        rotate_cw_deg=float(rot),
        flip_h=bool(o.get("flip_h")),
        flip_v=bool(o.get("flip_v")),
        object_id=oid,
    )


def _math_segments(box: dict, x: float, baseline_up: float, size: float) -> tuple:
    """公式排版结果（em、基线 y = 0、y 向上）→ 页面上的路径段（pt、y 向上）。"""
    out = []
    for seg in box["segments"]:
        op, coords = seg[0], seg[1:]
        pts = []
        for k in range(0, len(coords), 2):
            pts += [x + float(coords[k]) * size, baseline_up + float(coords[k + 1]) * size]
        out.append((op, *pts))
    return tuple(out)


def _vertical_nodes(
    block: typography.TextBlock,
    page_h: float,
    color: Paint,
    oid: str,
    resources: dict[str, Resource],
    children: list[Node],
    underlines: list[Path],
) -> None:
    """竖排（ADR 0163）：每一列的落笔。直立字一字一个单字形 `ShapedText`（笔位 = 列中线 x / 字格顶边 y，
    加上 HarfBuzz 已折好的竖排原点偏移）；侧躺段与公式放进 `Group(rotate_about(-90°, 起点))`——y 向上空间里
    −90° 是顺时针，起点处的横排基线转成向下的竖线，字头朝右。几何全是现成的 IR 节点，写入器不认识「竖排」。"""
    for col in block.columns:
        for item in col.items:
            pen = col.top + item.pos  # 页面 y 向下空间
            if item.kind == "upright":
                face = item.face
                key = f"font:{face.resource.face_id}"
                resources.setdefault(key, face.resource)
                k = item.size / face.resource.units_per_em
                for g in item.glyphs:
                    one = Glyph(g.gid, g.text, face.advance(g.gid))
                    run = GlyphRun(font=key, size=item.size, glyphs=(one,), **_synth_of(face))
                    children.append(
                        ShapedText(
                            col.cx + g.x_offset * k,
                            page_h - pen + g.y_offset * k,
                            (run,),
                            color,
                            oid,
                        )
                    )
                    pen += g.y_advance * k
                continue
            ox, oy = col.side_x, page_h - pen
            inner: list[Node] = []
            if item.kind == "side":
                piece = item.piece
                key = f"font:{piece.face.resource.face_id}"
                resources.setdefault(key, piece.face.resource)
                run = GlyphRun(
                    font=key,
                    size=piece.size,
                    glyphs=tuple(piece.glyphs),
                    rise=piece.rise,
                    actual_text=piece.actual_text,
                    invisible=piece.invisible,
                    **_synth_of(piece.face),
                )
                inner.append(ShapedText(ox, oy, (run,), color, oid))
            else:  # math
                box, _src = item.math
                segs = _math_segments(box, ox, oy, block.size)
                if segs:
                    inner.append(Path(segs, fill=color, object_id=oid))
                mp = item.piece
                if mp is not None:
                    key = f"font:{mp.face.resource.face_id}"
                    resources.setdefault(key, mp.face.resource)
                    run = GlyphRun(
                        font=key,
                        size=mp.size,
                        glyphs=tuple(mp.glyphs),
                        actual_text=mp.actual_text,
                        invisible=True,
                    )
                    inner.append(ShapedText(ox, oy, (run,), color, oid))
            if inner:
                children.append(
                    Group(tuple(inner), transform=rotate_about(-90.0, ox, oy), object_id=oid)
                )
        if block.underline and col.items:
            # 竖排的下划线：与横排同一条公式——画在（侧躺段的）基线「下面」0.11 字号；基线顺时针转了 90°，
            # 「下面」就是左边（浏览器的 vertical-rl 下划线也在列的左侧）
            ux = col.side_x - block.size * 0.11
            underlines.append(
                Path(
                    (("M", ux, page_h - col.top), ("L", ux, page_h - (col.top + col.length))),
                    stroke=Stroke(color, max(block.size * 0.06, 0.3)),
                    object_id=oid,
                )
            )


def _text_node(
    t: dict,
    page_h: float,
    faces: FaceSet,
    resources: dict[str, Resource],
    problems: list[dict],
    math: dict | None = None,
) -> Node | None:
    bx, by, bw, bh = _box_pt(t)  # 先校验框（缺字段 / 非有限数在这里就拒），再排版
    # 排向分派只在这里（ADR 0163）：typography 只排横排、不依赖 vertical，避免 import 环
    lay = (
        vertical.layout_text
        if t.get("writing_mode") == typography.WRITING_VERTICAL
        else typography.layout_text
    )
    block = lay(t, faces, math)
    if block is None:
        return None
    oid = str(t.get("id", ""))
    children: list[Node] = []
    bg, border = t.get("bg"), t.get("border_color")
    if bg or border:
        # TextView uses border-box. The stroke straddles its path, so inset
        # that path by half a stroke to keep the outside edge on the box.
        width = min(typography.text_border_pt(t), bw / 2, bh / 2)
        stroke = Stroke(Paint(hex2rgb(border)), width) if border else None
        inset = width / 2
        children.append(
            Path(
                geometry.rect_segments(
                    bx + inset, page_h - by - bh + inset, bw - width, bh - width
                ),
                fill=Paint(hex2rgb(bg)) if bg else None,
                stroke=stroke,
                object_id=oid,
            )
        )
    color = Paint(hex2rgb(block.color))
    underlines: list[Path] = []
    if block.columns:
        _vertical_nodes(block, page_h, color, oid, resources, children, underlines)
    for line in block.lines:
        # 一段 ShapedText 里的字形按 advance 首尾相接；公式在中间占了宽度时（`piece_x` 不再首尾相接）
        # 在那里断开、另起一段，从公式右边落笔
        runs: list[GlyphRun] = []
        run_x = line.x
        end_x = line.x
        for k, piece in enumerate(line.pieces):
            px = line.piece_x[k] if k < len(line.piece_x) else end_x
            if runs and abs(px - end_x) > 1e-6:
                children.append(ShapedText(run_x, page_h - line.baseline, tuple(runs), color, oid))
                runs = []
            if not runs:
                run_x = px
            key = f"font:{piece.face.resource.face_id}"
            resources.setdefault(key, piece.face.resource)
            runs.append(
                GlyphRun(
                    font=key,
                    size=piece.size,
                    glyphs=tuple(piece.glyphs),
                    rise=piece.rise,
                    actual_text=piece.actual_text,
                    invisible=piece.invisible,
                    **_synth_of(piece.face),
                )
            )
            end_x = px + piece.width
        if runs:
            children.append(ShapedText(run_x, page_h - line.baseline, tuple(runs), color, oid))
        # 公式（ADR 0152 PR 4）：matplotlib mathtext 排出的轮廓，用文字颜色填充；画布预览读同一份结果
        for mx, box, _src in line.math:
            segs = _math_segments(box, mx, page_h - line.baseline, block.size)
            if segs:
                children.append(Path(segs, fill=color, object_id=oid))
        if block.underline:
            uy = page_h - (line.baseline + block.size * 0.11)
            underlines.append(
                Path(
                    (("M", line.x, uy), ("L", line.x + line.width, uy)),
                    stroke=Stroke(color, max(block.size * 0.06, 0.3)),
                    object_id=oid,
                )
            )
    children.extend(underlines)
    if block.missing:
        problems.append({"code": "glyph_missing", "object_id": oid, "chars": list(block.missing)})
    if block.cjk_chars:
        problems.append({"code": "cjk_face", "object_id": oid, "chars": list(block.cjk_chars)})
    for src, why in block.math_failures:
        # 排不出来的公式按源码原样画了（不吞字），这里报出来：导出警告里看得见是哪一段、为什么
        problems.append(
            {"code": "math_unrenderable", "object_id": oid, "chars": [f"${src}$"], "why": why}
        )
    if not children:
        return None
    deg = _rotation_deg(t)
    transform = IDENTITY
    if deg:
        transform = rotate_about(-deg, bx + bw / 2, page_h - (by + bh / 2))
    return Group(tuple(children), transform=transform, object_id=oid)


def _shape_node(o: dict, page_h: float) -> Node | None:
    _x, _y, w, h = _box_pt(o, allow_zero=True)
    paths = (
        geometry.arrow_paths(o, w, h) if o.get("type") == "arrow" else geometry.shape_paths(o, w, h)
    )
    if not paths:
        return None  # 无边框又无填充的形状：什么都不画（ADR 0174）
    # 箭头的不透明度是整支箭头的透明组（杆与端型重叠处不叠深）；形状的描边不透明度在描边 Paint 上
    opacity = geometry.arrow_opacity(o) if o.get("type") == "arrow" else 1.0
    return Group(
        tuple(paths),
        transform=_object_transform(o, page_h),
        opacity=opacity,
        object_id=str(o.get("id", "")),
    )


def _path_node(o: dict, page_h: float) -> Node | None:
    """自由路径（ADR 0185）→ 一个带对象变换的组；几何在 `geometry.path_paths`（与前端 `pathGeom` 同源）。"""
    _x, _y, w, h = _box_pt(o, allow_zero=True)
    nodes = geometry.path_paths(o, w, h)
    if not nodes:
        return None  # 既不填也不描（或没有画得出的子路径）：什么都不画，与形状同一条
    return Group(
        tuple(nodes), transform=_object_transform(o, page_h), object_id=str(o.get("id", ""))
    )


def clip_outline(m: dict, page_h: float) -> tuple[tuple, str] | None:
    """剪切蒙版（ADR 0191）→ 页面空间（pt、y 向上）的裁剪轮廓与填充规则；画不出轮廓 = None。

    蒙版在载荷里一律是路径的几何（前端 `clipMask.maskAsPath`：形状先换成等价路径），轮廓 = `geometry.path_segments`
    的填充几何（框空间），再按对象变换（框 → 页面，绕框中心旋转）逐点换过去——与前端 `clipMask.maskOutline` 同一条规则。"""
    if not isinstance(m, dict):
        return None
    _x, _y, w, h = _box_pt(m, allow_zero=True)
    segs = geometry.path_segments(m, w, h)["fill"]
    if not segs:
        return None
    t = _object_transform(m, page_h)
    out = []
    for s in segs:
        if s[0] == "Z":
            out.append(("Z",))
            continue
        pts = [apply(t, s[i], s[i + 1]) for i in range(1, len(s), 2)]
        out.append((s[0], *[v for p in pts for v in p]))
    return tuple(out), geometry.read_path(m)["fill_rule"]


def _clipped(node: Node, clips: object, page_h: float) -> Node | None:
    """被剪切组裁的对象：外 → 内每个蒙版包一层 `Group(clip=…)`（外层在外）。一个蒙版画不出轮廓 = 全部裁掉，
    这个对象不画（与画布同一条）。真裁剪：PDF `W n`、SVG `<clipPath>`、EPS `clip`，位图由 PDF 栅格化，不栅格化矢量。"""
    if not isinstance(clips, list):
        raise PlanError("bad_object", "clip 必须是一个列表", {"id": getattr(node, "object_id", "")})
    oid = getattr(node, "object_id", "")
    for m in reversed(clips):
        outline = clip_outline(m, page_h)
        if outline is None:
            return None
        segs, rule = outline
        node = Group((node,), clip=Path(segs, fill_rule=rule), object_id=oid)
    return node


def _object_faces(o: dict, faces: FaceProvider, problems: list[dict]) -> FaceSet:
    """文字 / 路径文字对象用的那组脸（字体族、粗斜、原图字体）；取不到按 `fonts` 报出去。"""
    try:
        user_face, user_cjk = _user_faces(o, faces, problems)
        return faces_for(
            faces,
            o.get("font_family"),
            o.get("bold", False),
            o.get("italic", False),
            user_face=user_face,
            user_cjk=user_cjk,
        )
    except Exception as exc:  # noqa: BLE001 —— FontsUnavailable 之类要带 code 出去
        raise PlanError(
            "fonts",
            str(exc),
            {"id": str(o.get("id", "")), "font_code": getattr(exc, "code", "")},
        ) from exc


def path_text_auto_offset(o: dict, faces: FaceProvider) -> float:
    """路径文字的自动离线（pt）：与落字同一组脸、同一个式子（`pathtext.auto_offset_pt`）。属性栏的占位数从这里来。"""
    return pathtext.auto_offset_pt(o, _object_faces(o, faces, []).primary.descender)


def path_text_overflow(o: dict, faces: FaceProvider) -> bool:
    """开放路径上有没有放不下的字（与落字同一次排字、同一个 `pathtext.layout`）。画布在路径末端画红「+」用。"""
    fs = _object_faces(o, faces, [])
    _x, _y, w, h = _box_pt(o, allow_zero=True)
    pts, cum, closed = pathtext.path_of(o, w, h)
    if len(pts) < 2 or cum[-1] <= 0:
        return False
    block = typography.layout_text(pathtext.line_text(o), fs, None)
    if block is None or not block.lines:
        return False
    line = block.lines[0]
    advances = [
        g.x_advance * p.size / p.face.resource.units_per_em for p in line.pieces for g in p.glyphs
    ]
    return pathtext.layout(o, pts, closed, advances, pathtext.offset_pt(o, fs.primary.descender))[1]


def _path_text_node(
    o: dict,
    page_h: float,
    faces: FaceSet,
    resources: dict[str, Resource],
    problems: list[dict],
) -> Node | None:
    """路径文字（`pathtext`）：排成一行，再逐字落到路径上。每个字一个 `ShapedText`（基线原点在 0, 0），外面包一个组把字的
    局部空间（x 沿切线、y 向上 = 切线的左法线）放到框空间、再经对象变换放到页面——IR 与三个写入器都不用认识新东西。"""
    _x, _y, w, h = _box_pt(o, allow_zero=True)
    pts, cum, closed = pathtext.path_of(o, w, h)
    if len(pts) < 2 or cum[-1] <= 0:
        return None
    block = typography.layout_text(pathtext.line_text(o), faces, None)
    if block is None or not block.lines:
        return None
    line = block.lines[0]
    off = pathtext.offset_pt(o, faces.primary.descender)
    advances = [
        g.x_advance * p.size / p.face.resource.units_per_em for p in line.pieces for g in p.glyphs
    ]
    spots, _overflow = pathtext.layout(o, pts, closed, advances, off)
    oid = str(o.get("id", ""))
    color = Paint(hex2rgb(block.color))
    to_page = _object_transform(o, page_h)
    children: list[Node] = []
    k = 0
    for piece in line.pieces:
        key = f"font:{piece.face.resource.face_id}"
        resources.setdefault(key, piece.face.resource)
        for g in piece.glyphs:
            adv, spot = advances[k], spots[k]
            k += 1
            if spot is None or piece.invisible:
                continue
            mx, my, th = spot
            c, sn = math.cos(th), math.sin(th)
            # 局部（x 沿切线、y 向上）→ 框空间（y 向下）：x 轴 = (cos, sin)，y 轴 = (sin, −cos)；原点 = 中点往回退半个字宽
            # （中点已经在离线后的平行线上）
            local = (c, sn, sn, -c, mx - c * adv / 2, my - sn * adv / 2)
            run = GlyphRun(
                font=key,
                size=piece.size,
                glyphs=(g,),
                rise=piece.rise,
                actual_text=None,
                invisible=False,
                **_synth_of(piece.face),
            )
            children.append(
                Group(
                    (ShapedText(0.0, 0.0, (run,), color, oid),),
                    transform=compose(local, to_page),
                    object_id=oid,
                )
            )
    if block.missing:
        problems.append({"code": "glyph_missing", "object_id": oid, "chars": list(block.missing)})
    if not children:
        return None
    return Group(tuple(children), object_id=oid)


def _synth_of(face) -> dict[str, bool]:
    """这张脸要模拟的粗斜 → `GlyphRun` 的字段。"""
    return {
        "synth_bold": getattr(face, "synth_bold", False),
        "synth_italic": getattr(face, "synth_italic", False),
    }


def _user_faces(o: dict, provider: FaceProvider, problems: list[dict]):
    """对象带 `source_font`（ADR 0164）时给两个取脸函数 (取正文脸, 取 CJK 脸)，都是 `(粗, 斜) → 脸或 None`。
    用到才入场：不读这个对象用不上的字体文件。

    挑脸（ADR 0169 修订）：先要粗细对、再要斜体对；同族没有的粗斜由写入器模拟（`typography.SynthFace`）。
    不用更粗 / 更斜的兄弟顶常规；点名的那张脸本身是粗体时（字体族只有这一张）照用。

    **任何一环不过都不是错误**：保留文档里的名字、这一张脸回退，并往 `problems` 记一条
    `source_font_unavailable`（reason 是 `sourcefont.REASONS` 的闭集，同一张脸只记一条）。绝不改写文档、
    绝不换一张「名字像」的脸。provider 不认识用户脸（测试替身 / 没有本机字体能力的宿主）时等同 `not_found`。"""
    raw = o.get("source_font")
    sf, bad = parse_source_font(raw)
    oid = str(o.get("id", ""))
    if bad is not None:
        problems.append(_source_font_problem(oid, "", bad))
        return None, None
    if sf is None:
        return None, None
    admitted: dict[tuple[str, int], object] = {}

    def admit(ref):
        if ref.identity not in admitted:
            admitted[ref.identity] = _admit(provider, ref, oid, problems)
        return admitted[ref.identity]

    def pick(base, own_bold: bool, own_italic: bool, bold: bool, italic: bool):
        candidates = [(base, own_bold, own_italic)] + [
            (base.sibling(s.bold, s.italic), s.bold, s.italic)
            for s in base.siblings
            if (bold or not s.bold) and (italic or not s.italic)
        ]
        candidates.sort(key=lambda c: (c[1] != bold, c[2] != italic))
        for ref, face_bold, face_italic in candidates:
            face = admit(ref)
            if face is not None:
                return synthesized(face, bold and not face_bold, italic and not face_italic)
        return None

    def primary(bold: bool, italic: bool):
        return pick(sf.primary, sf.bold, sf.italic, bold, italic)

    def cjk(bold: bool, italic: bool):
        return pick(sf.cjk, False, False, bold, italic)

    return primary, (cjk if sf.cjk is not None else None)


def _admit(provider, ref, oid: str, problems: list[dict]):
    loader = getattr(provider, "user_face", None)
    try:
        if loader is None:
            raise UserFontUnavailable("not_found")
        return loader(ref)
    except UserFontUnavailable as exc:
        problems.append(_source_font_problem(oid, ref.family, exc.reason))
        return None


def _source_font_problem(oid: str, family: str, reason: str) -> dict:
    shown = f"{family} ({reason})" if family else reason
    return {
        "code": "source_font_unavailable",
        "object_id": oid,
        "reason": reason,
        "font": family,
        "chars": [shown],
    }


@dataclass(frozen=True)
class _SvgEntry:
    """给 SVG 页的一个对象：未裁剪的节点、组链（外 → 内的 id 与名字）、各层组自己的蒙版、没有归属的蒙版。"""

    node: Node
    path: tuple[str, ...]
    names: tuple[str, ...]
    group_clips: dict[str, Path]


def _str_list(v: object, what: str, oid: str) -> tuple[str, ...]:
    if not isinstance(v, (list, tuple)) or not all(isinstance(x, str) for x in v):
        raise PlanError("bad_object", f"{what} 必须是字符串列表", {"id": oid})
    return tuple(v)


def _svg_entry(o: dict, base: Node, clips: object, page_h: float, oid: str) -> _SvgEntry | None:
    """一个对象 → SVG 页的条目；蒙版画不出轮廓 = None（与 `_clipped` 同一条：整个对象不画）。"""
    path = _str_list(o.get("group_path") or [], "group_path", oid)
    if any(not g for g in path) or len(set(path)) != len(path):
        raise PlanError("bad_object", "group_path 不能有空项或重复项", {"id": oid})
    raw_names = o.get("group_names")
    names = _str_list(raw_names, "group_names", oid) if raw_names is not None else ()
    if names and len(names) != len(path):
        raise PlanError("bad_object", "group_names 必须与 group_path 一样长", {"id": oid})
    if not names:
        names = ("",) * len(path)
    group_clips: dict[str, Path] = {}
    loose: list[Path] = []
    if clips:
        if not isinstance(clips, list):
            raise PlanError("bad_object", "clip 必须是一个列表", {"id": oid})
        for m in clips:
            outline = clip_outline(m, page_h)
            if outline is None:
                return None
            clip = Path(outline[0], fill_rule=outline[1])
            gid = m.get("group") if isinstance(m, dict) else None
            if isinstance(gid, str) and gid in path and gid not in group_clips:
                group_clips[gid] = clip
            else:
                loose.append(clip)
    name = o.get("name")
    if name is not None:
        if not isinstance(name, str):
            raise PlanError("bad_object", "name 必须是字符串", {"id": oid})
        if name.strip():
            if isinstance(base, Group) and not base.semantic and not base.label:
                base = replace(base, label=name)
            else:
                base = Group((base,), label=name, object_id=oid)
    for clip in reversed(loose):  # 外 → 内：最里层先包（与 `_clipped` 同一顺序）
        base = Group((base,), clip=clip, object_id=oid)
    return _SvgEntry(base, path, names, group_clips)


def _svg_children(entries: list[_SvgEntry]) -> tuple[Node, ...]:
    """按 z 序把条目装成组树：z 序上连续、共享同一组链前缀的对象进同一个 `Group`。成员在 z 序里不连续的组
    拆成几段（绘制顺序一个都不挪，ADR 0191「不要求组成员在 z 序里连续」）。"""
    root: list[Node] = []
    # [组 id, 组名, 蒙版, 孩子]：组名取成员里第一个给出的（打开这个组的对象不一定带组名）
    stack: list[list] = []

    def close_to(n: int) -> None:
        while len(stack) > n:
            _gid, name, clip, kids = stack.pop()
            group = Group(tuple(kids), clip=clip, label=name, semantic=True)
            (stack[-1][3] if stack else root).append(group)

    for e in entries:
        k = 0
        while k < len(stack) and k < len(e.path) and stack[k][0] == e.path[k]:
            if not stack[k][1] and e.names[k]:
                stack[k][1] = e.names[k]
            if stack[k][2] is None and e.group_clips.get(e.path[k]) is not None:
                stack[k][2] = e.group_clips[e.path[k]]
            k += 1
        close_to(k)
        for i in range(k, len(e.path)):
            stack.append([e.path[i], e.names[i], e.group_clips.get(e.path[i]), []])
        (stack[-1][3] if stack else root).append(e.node)
    close_to(0)
    return tuple(root)


def compile_page(
    page_w_mm: float,
    page_h_mm: float,
    objects: list[dict],
    *,
    sources: SourceResolver,
    faces: FaceProvider,
    background: RGB | None = (1.0, 1.0, 1.0),
    math: dict | None = None,
    pdf_panel_bookmarks: bool = False,
    pdf_panel_layers: bool = False,
    pdf_annotation_layer: bool = False,
    pdf_text_attachment: bool = False,
) -> CompiledPage:
    """画布（毫米、顶原点、z 序对象列表）→ 已校验的 `Page`。

    `math`：标注公式的排版结果（`typography.math_key` → 结果），由调用方事先排好
    （`engine.mathtypeset.layouts_for`）。缺席 = 公式按源码原样画（ADR 0152 PR 4）。"""
    page_w, page_h = mm2pt(float(page_w_mm)), mm2pt(float(page_h_mm))
    resources: dict[str, Resource] = {}
    frozen: dict[str, FrozenSource] = {}
    problems: list[dict] = []
    dropped: list[str] = []
    children: list[Node] = []
    pdf_bookmark_titles: dict[int, str] = {}
    panel_layer_titles: dict[int, str] = {}
    annotation_indices: set[int] = set()
    annotation_text: list[str] = []
    entries: list[_SvgEntry] = []
    structured = False
    for o in objects:
        if not isinstance(o, dict):
            raise PlanError("bad_object", f"对象不是 dict: {o!r}")
        if o.get("hidden"):
            dropped.append(str(o.get("id", "")))
            continue
        kind = o.get("type")
        node: Node | None
        if kind == "panel":
            node = _panel_node(o, page_h, sources, resources, frozen)
        elif kind in ("text", "pathText"):
            fs = _object_faces(o, faces, problems)
            node = (
                _text_node(o, page_h, fs, resources, problems, math)
                if kind == "text"
                else _path_text_node(o, page_h, fs, resources, problems)
            )
        elif kind in ("arrow", "shape"):
            node = _shape_node(o, page_h)
        elif kind == "path":
            node = _path_node(o, page_h)
        else:
            raise PlanError(
                "bad_object", f"不认识的对象类型: {kind!r}", {"id": str(o.get("id", ""))}
            )
        base = node
        if node is not None and o.get("clip"):
            node = _clipped(node, o.get("clip"), page_h)
        if node is not None:
            if isinstance(base, (Image, ImportedPage)) and (
                pdf_panel_bookmarks or pdf_panel_layers
            ):
                title = o.get("bookmark_title")
                # Bind by emitted instance position, even when several panels share a source.
                title = title[:120] if isinstance(title, str) else ""
                title = "".join(ch for ch in title if ch.isprintable() or ch.isspace())
                title = " ".join(title.split())
                if pdf_panel_bookmarks:
                    pdf_bookmark_titles[len(children)] = title
                if pdf_panel_layers and base.opacity > 0:
                    # The same target rectangle holds the panel after crop, flip and
                    # quarter turns. A mask may further clip its emitted instructions.
                    x, y, w, h = base.rect
                    if max(0.0, x) < min(page_w, x + w) and max(0.0, y) < min(page_h, y + h):
                        panel_layer_titles[len(children)] = title
            if pdf_annotation_layer and kind != "panel":
                annotation_indices.add(len(children))
            if pdf_text_attachment and kind == "text":
                annotation_text.append(o["text"])
            children.append(node)
            # SVG 的那一页（ADR 0208 §七之三）：PDF / EPS / 位图用的 `children` 一个字节都不动，这里另攒一份
            structured = structured or bool(o.get("group_path")) or o.get("name") is not None
            assert base is not None
            entry = _svg_entry(o, base, o.get("clip"), page_h, str(o.get("id", "")))
            if entry is not None:
                entries.append(entry)
    page = validate(Page(page_w, page_h, tuple(children), resources, background))
    svg_page = (
        validate(Page(page_w, page_h, _svg_children(entries), resources, background))
        if structured
        else None
    )
    return CompiledPage(
        page,
        tuple(dropped),
        tuple(problems),
        frozen,
        pdf_bookmark_titles=pdf_bookmark_titles,
        pdf_panel_layer_titles=panel_layer_titles,
        pdf_annotation_indices=frozenset(annotation_indices),
        pdf_annotation_text=tuple(annotation_text) if pdf_text_attachment else None,
        svg_page=svg_page,
    )


def compile_plan(
    req: exportreq.ExportRequest,
    *,
    sources: SourceResolver,
    faces: FaceProvider,
    math: dict | None = None,
) -> RenderPlan:
    """`ExportRequest`（已规范化）→ `RenderPlan`。只编译 `scope=canvas`。"""
    if req.scope != exportreq.SCOPE_CANVAS or req.canvas is None:
        raise PlanError("scope_not_compiled", f"U06 只编译 scope=canvas（收到 {req.scope}）")
    src = req.canvas
    background: RGB | None = (
        None if req.background == exportreq.BACKGROUND_TRANSPARENT else (1.0, 1.0, 1.0)
    )
    compiled = compile_page(
        src.page_w_mm,
        src.page_h_mm,
        src.objects,
        sources=sources,
        faces=faces,
        background=background,
        math=math,
        pdf_panel_bookmarks=req.pdf_panel_bookmarks,
        pdf_panel_layers=req.pdf_panel_layers,
        pdf_annotation_layer=req.pdf_annotation_layer,
        pdf_text_attachment=req.pdf_text_attachment,
    )
    ref = exportreq.render_plan_ref(
        req,
        [
            source.artifact.to_payload()
            for fs in compiled.sources.values()
            for source in (fs, fs.svg_representation())
            if source is not None
        ],
    )
    return RenderPlan(
        plan_ref=ref,
        page=compiled.page,
        formats=tuple(req.formats),
        ppi=req.ppi,
        background=req.background,
        unsupported={fmt: unsupported_for(compiled.page, fmt) for fmt in req.formats},
        dropped_hidden=compiled.dropped_hidden,
        problems=compiled.problems,
        sources=compiled.sources,
        pdf_bookmark_titles=compiled.pdf_bookmark_titles,
        pdf_panel_layer_titles=compiled.pdf_panel_layer_titles,
        pdf_annotation_indices=compiled.pdf_annotation_indices,
        pdf_annotation_text=compiled.pdf_annotation_text,
        svg_page=compiled.svg_page,
    )


__all__ = [
    "CompiledPage",
    "PLAN_ERROR_CODES",
    "PlanError",
    "RenderPlan",
    "compile_page",
    "compile_plan",
]
