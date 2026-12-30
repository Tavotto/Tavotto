"""可携带的声明式计算 SVG（ADR 0182 路径 C，纯标准库）。

包内只有原场景字节与闭式编辑状态，既不读文件也不恢复 Python 来源权限。
可见图摘要只检测「保留元数据却修改了图」；重放是否与可见图一致，仍须由
调用方实际计算并比对，摘要不是计算等价证人。

源 SVG 和模型均无压缩；解码前检查编码长度，避免解压炸弹与无界分配。
SVG 节点、深度、引用展开与内嵌图像预算沿用 svgcheck 的唯一安全边界。
"""

from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import io
import json
import re
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

from tavotto.engine import chartmodel, chartprofile
from tavotto.rendercore.svgcheck import (
    SVG_NS,
    SVGBudget,
    SVGError,
    check_image_data,
    parse_svg,
    strip_matplotlib_doctype,
)
from tavotto.svgscene import SceneError, build_node_index, scene_inventory

BUNDLE_SCHEMA = "tavotto.chart-bundle/1"
BUNDLE_SCHEMA_V2 = "tavotto.chart-bundle/2"
# v3（ADR 0240）：可见图是套用了画布呈现（裁剪 / 旋转 / 翻转 / 透明度 / 留白）的合成图。
# `rendered` 仍只核「保留元数据却改了图」；冷重放改核 `artwork`（按包重算的未合成图），
# `presentation` 是重新打开时还给面板的呈现。只有带呈现的导出写 v3，其余字节与 v1/v2 相同。
BUNDLE_SCHEMA_V3 = "tavotto.chart-bundle/3"
_PRESENTATION_KEYS = {"crop", "rotation", "flip_h", "flip_v", "opacity", "frame_mm", "pad_mm"}
BUNDLE_ATTRIBUTE = "data-tavotto-chart"
# 图自带的样式（ADR 0240 同一文件里的可选信息，不属于包载荷）：哪几条 override 是来源文件本来的样子、
# 不是用户改的。放在惰性 `<metadata>` 里——可见图摘要不含它、旧版读包时看不见它，缺省不写。
SOURCE_STYLES_ID = "tavotto-source-styles"
# 实测最大的页约 20 KB；超过上限的不写、读到了也整段忽略
MAX_SOURCE_STYLES_BYTES = 256 * 1024
_SVG_BUDGET = SVGBudget()
# 双层 base64（源字节在 JSON 中、JSON 在 XML 属性中）仍须留在静态 SVG 预算内。
MAX_SOURCE_BYTES = _SVG_BUDGET.max_bytes // 4
MAX_CHART_BYTES = chartprofile.MAX_STATE_BYTES
MAX_PAYLOAD_BYTES = ((MAX_SOURCE_BYTES + 2) // 3 * 4) + MAX_CHART_BYTES + 4096
MAX_ATTRIBUTE_CHARS = (MAX_PAYLOAD_BYTES + 2) // 3 * 4
MAX_JSON_DEPTH = chartprofile.MAX_JSON_DEPTH
MAX_JSON_NODES = chartprofile.MAX_JSON_NODES
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_SCHEMA = re.compile(r"tavotto\.chart-bundle/([1-9][0-9]*)\Z")

_HREFS = ("{http://www.w3.org/1999/xlink}href", "href")
_PNG_PREFIX = "data:image/png;base64,"
# matplotlib 没给 gid 的位图（如色条色带）按编码字节生成 id；套了呈现的合成图给它加来源前缀
_IMAGE_HASH_ID = re.compile(r"(?:tavotto-source-[0-9]+-)?(image[0-9a-f]{10})")
_BAR_SERIES = re.compile(r"axes_\d+\.barseries_\d+")


class ChartBundleError(ValueError):
    """有界、稳定的拒绝原因；既有模型与 SVG 错误码原样保留。"""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code, self.detail = code, detail
        super().__init__(f"{code}: {detail}" if detail else code)


@dataclass(frozen=True)
class ChartBundle:
    source_svg: bytes
    model: dict
    binding: dict
    rendered_svg_digest: str
    render_profile: str = chartprofile.LEGACY_PROFILE
    overrides: list[dict] = field(default_factory=list)
    # v3：冷重放比对的未合成图摘要（v1/v2 = 可见图摘要）与重新打开时还给面板的呈现
    artwork_digest: str | None = None
    presentation: dict | None = None
    # 来源自带的样式（`SOURCE_STYLES_ID`）；没写或认不出 = None
    source_overrides: list[dict] | None = None
    # 包内可见图里嵌的位图（已随 rendered_svg_digest 核过），重放核对用
    images: tuple[tuple[str, str], ...] = ()  # (data URI, id)

    @property
    def replay_digest(self) -> str:
        """`verify_replay` 比对的摘要：v3 是未合成图，v1/v2 是可见图本身。"""
        return self.artwork_digest or self.rendered_svg_digest

    @property
    def chart(self) -> dict:
        """按既有计算请求合同取模型/绑定；不含任何来源授权。"""
        return {"model": self.model, "binding": self.binding}


def _invalid(detail: str) -> None:
    raise ChartBundleError("chart_model_invalid", detail)


def _keys(value, expected: set[str], where: str) -> None:
    if not isinstance(value, dict) or set(value) != expected:
        _invalid(f"{where} has an invalid field set")


def _json_budget(value) -> None:
    try:
        chartprofile.check_json_budget(value, max_nodes=MAX_JSON_NODES, max_depth=MAX_JSON_DEPTH)
    except chartprofile.ChartProfileError as exc:
        raise ChartBundleError(exc.code, exc.detail) from exc


def _json_bytes(value) -> bytes:
    _json_budget(value)
    try:
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except (ValueError, TypeError, RecursionError, UnicodeError) as exc:
        raise ChartBundleError("chart_model_invalid", "chart is not finite UTF-8 JSON") from exc


def _loads(data: bytes):
    def pairs(items):
        out = {}
        for key, value in items:
            if key in out:
                _invalid("duplicate chart JSON key")
            out[key] = value
        return out

    def reject_constant(_token):
        _invalid("non-finite chart JSON number")

    try:
        value = json.loads(data, object_pairs_hook=pairs, parse_constant=reject_constant)
    except (ValueError, TypeError, RecursionError, UnicodeError) as exc:
        if isinstance(exc, ChartBundleError):
            raise
        raise ChartBundleError("chart_model_invalid", "invalid chart JSON") from exc
    _json_budget(value)
    return value


def _decode(value, maximum: int, where: str) -> bytes:
    if not isinstance(value, str):
        _invalid(f"{where} must be base64 text")
    if len(value) > (maximum + 2) // 3 * 4:
        raise ChartBundleError("svg_resource_limit", f"{where} budget exceeded")
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ChartBundleError("chart_model_invalid", f"invalid {where} base64") from exc
    if len(raw) > maximum:
        raise ChartBundleError("svg_resource_limit", f"{where} budget exceeded")
    return raw


def _svg(data: bytes) -> ET.Element:
    try:
        return parse_svg(strip_matplotlib_doctype(data))
    except SVGError as exc:
        raise ChartBundleError(exc.code) from exc


def _check_markers(root: ET.Element, *, source: bool = False) -> None:
    for node in root.iter():
        if BUNDLE_ATTRIBUTE in node.attrib and (source or node is not root):
            _invalid("nested chart bundles are not admitted")


def _visible_digest(root: ET.Element) -> str:
    """去惰性元数据、规范化 XML；不依赖进程的 ElementTree 前缀注册状态。"""
    root = copy.deepcopy(root)
    root.attrib.pop(BUNDLE_ATTRIBUTE, None)
    for parent in root.iter():
        for child in list(parent):
            if child.tag in ("metadata", f"{{{SVG_NS}}}metadata"):
                parent.remove(child)
    canonical = ET.canonicalize(
        ET.tostring(root, encoding="unicode"), rewrite_prefixes=True, with_comments=False
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _validate_chart(source_svg: bytes, chart: dict) -> tuple[dict, dict]:
    _keys(chart, {"model", "binding"}, "chart")
    raw = _json_bytes(chart)
    if len(raw) > MAX_CHART_BYTES:
        raise ChartBundleError("svg_resource_limit", "chart model budget exceeded")
    # 复制一份 JSON 值：输出不保留调用者的别名或自定义 Python 对象。
    chart = _loads(raw)
    try:
        model = chartmodel.validate_model(chart["model"])
        binding = chartmodel.validate_binding(chart["binding"], model)
        source_root = _svg(source_svg)
        _check_markers(source_root, source=True)
        # 场景物理尺寸也必须有效。节点索引不使用会在 5000 条截断的 UI 清单。
        scene = scene_inventory(source_svg)
        chartmodel.verify_scene(binding, scene["scene_digest"], set(build_node_index(source_root)))
    except (chartmodel.ChartModelError, SceneError) as exc:
        raise ChartBundleError(exc.code, exc.detail) from exc
    return model, binding


def validate_render_state(
    chart: dict, render_profile: str, overrides: object, *, version2: bool = False
) -> tuple[str, list[dict]]:
    try:
        profile = chartprofile.validate_profile(render_profile)
        if version2 or profile in chartprofile.NATIVE_PROFILES:
            _keys(chart, {"model", "binding"}, "chart")
            raw = _json_bytes({**chart, "render_profile": profile, "overrides": overrides})
            if len(raw) > MAX_CHART_BYTES:
                raise ChartBundleError("svg_resource_limit", "chart render state budget exceeded")
        edits = chartprofile.validate_overrides(
            overrides, render_profile=profile, max_bytes=MAX_CHART_BYTES
        )
    except chartprofile.ChartProfileError as exc:
        raise ChartBundleError(exc.code, exc.detail) from exc
    return profile, edits


def _finite(value, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        _invalid(f"{where} must be a finite number")
    if value in (float("inf"), float("-inf")):
        _invalid(f"{where} must be a finite number")
    return float(value)


def _presentation(value) -> dict:
    """呈现的闭集与取值（与导出请求 `original` 的同名字段同一判据；crop 判据即 RenderCore `ir._crop`）。"""
    from tavotto.rendercore.ir import IRError, _crop as ir_crop

    if (
        not isinstance(value, dict)
        or not set(value) <= _PRESENTATION_KEYS
        or "frame_mm" not in value
    ):
        _invalid("chart presentation has an invalid field set")
    out: dict = {}
    frame = value["frame_mm"]
    if not isinstance(frame, list) or len(frame) != 2:
        _invalid("chart presentation frame must be [w, h]")
    w, h = (_finite(v, "chart presentation frame") for v in frame)
    if not (w > 0 and h > 0):
        _invalid("chart presentation frame must be positive")
    out["frame_mm"] = [w, h]
    if "crop" in value:
        c = value["crop"]
        if not isinstance(c, dict) or set(c) != {"x", "y", "w", "h"}:
            _invalid("chart presentation crop must be {x, y, w, h}")
        crop = tuple(_finite(c[k], "chart presentation crop") for k in ("x", "y", "w", "h"))
        try:
            ir_crop(crop, "presentation.crop")
        except IRError as exc:
            raise ChartBundleError("chart_model_invalid", str(exc)) from exc
        if crop != (0.0, 0.0, 1.0, 1.0):
            out["crop"] = dict(zip(("x", "y", "w", "h"), crop))
    if "rotation" in value:
        r = value["rotation"]
        if isinstance(r, bool) or not isinstance(r, int) or r % 90:
            _invalid("chart presentation rotation must be a multiple of 90")
        if r % 360:
            out["rotation"] = r % 360
    for key in ("flip_h", "flip_v"):
        if key in value:
            if not isinstance(value[key], bool):
                _invalid(f"chart presentation {key} must be a boolean")
            if value[key]:
                out[key] = True
    if "opacity" in value:
        o = _finite(value["opacity"], "chart presentation opacity")
        if not 0.0 <= o <= 1.0:
            _invalid("chart presentation opacity must be within [0, 1]")
        if o < 1.0:
            out["opacity"] = o
    if "pad_mm" in value:
        # 单图留白（ADR 0161）：只用来在重新打开时把面板摆回留白里面，不参与重放
        pad = value["pad_mm"]
        if not isinstance(pad, list) or len(pad) != 4:
            _invalid("chart presentation pad must be [l, t, r, b]")
        pad = [_finite(v, "chart presentation pad") for v in pad]
        if any(pad):
            out["pad_mm"] = pad
    return out


def embed_chart(
    rendered_svg: bytes,
    source_svg: bytes,
    chart: dict,
    *,
    render_profile: str = chartprofile.LEGACY_PROFILE,
    overrides: object = (),
    artwork_svg: bytes | None = None,
    presentation: dict | None = None,
    source_overrides: object = None,
) -> bytes:
    """显式将自包含编辑数据嵌入产物；普通外观导出不应调用本函数。

    `artwork_svg` + `presentation`（ADR 0240）：`rendered_svg` 是套用了画布呈现的合成图时，
    另给按包重算的未合成图与呈现，写 v3；冷重放核 `artwork_svg` 的摘要。两者必须同给。

    原场景以精确字节保留，故模型/绑定继续引用同一来源摘要。产物再次经过
    静态 SVG 校验；超出完整产物预算时失败，绝不输出无法再次导入的包。
    缺省 legacy/空 edits 保留 v1 原字节；native 显式写出 v2 profile 和完整 edits。
    """
    if len(source_svg) > MAX_SOURCE_BYTES:
        raise ChartBundleError("svg_resource_limit", "chart source budget exceeded")
    profile, edits = validate_render_state(chart, render_profile, overrides)
    model, binding = _validate_chart(source_svg, chart)
    if (artwork_svg is None) != (presentation is None):
        _invalid("chart artwork and presentation must be given together")
    look = _presentation(presentation) if presentation is not None else None
    artwork = None
    if artwork_svg is not None:
        art_root = _svg(artwork_svg)
        _check_markers(art_root, source=True)
        artwork = _visible_digest(art_root)
    root = _svg(rendered_svg)
    _check_markers(root)
    root.attrib.pop(BUNDLE_ATTRIBUTE, None)
    payload = {
        "schema": BUNDLE_SCHEMA,
        "model": model,
        "binding": binding,
        "source": {
            "encoding": "base64",
            "bytes": len(source_svg),
            "sha256": hashlib.sha256(source_svg).hexdigest(),
            "svg": base64.b64encode(source_svg).decode("ascii"),
        },
        "rendered": {"canonical_sha256": _visible_digest(root)},
    }
    if profile in chartprofile.NATIVE_PROFILES:
        payload.update(schema=BUNDLE_SCHEMA_V2, render_profile=profile, overrides=edits)
    if artwork is not None:
        payload.update(
            schema=BUNDLE_SCHEMA_V3,
            render_profile=profile,
            overrides=edits,
            artwork={"canonical_sha256": artwork},
            presentation=look,
        )
    raw = _json_bytes(payload)
    if len(raw) > MAX_PAYLOAD_BYTES:
        raise ChartBundleError("svg_resource_limit", "chart bundle budget exceeded")
    root.set(BUNDLE_ATTRIBUTE, base64.b64encode(raw).decode("ascii"))
    if source_overrides:
        _, styles = validate_render_state(chart, profile, source_overrides)
        text = _json_bytes({"scene_digest": model["scene_digest"], "overrides": styles})
        if len(text) <= MAX_SOURCE_STYLES_BYTES:
            note = ET.SubElement(root, f"{{{SVG_NS}}}metadata", {"id": SOURCE_STYLES_ID})
            note.text = text.decode("utf-8")
    out = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    _svg(out)
    return out


def extract_chart(svg: bytes) -> ChartBundle | None:
    """校验并恢复包，零 I/O、零脚本执行。

    普通安全 SVG 返回 None。旧版只含 model/binding 的数据没有原场景，亦返回
    None，不声称具备冷恢复资格；它仍须是可解析的有界 JSON。新协议字段、摘要、
    来源或绑定不符均抛 ChartBundleError，调用方不可悄悄换回普通编辑来源。
    """
    root = _svg(svg)
    _check_markers(root)
    encoded = root.attrib.get(BUNDLE_ATTRIBUTE)
    if encoded is None:
        return None
    if len(encoded) > MAX_ATTRIBUTE_CHARS:
        raise ChartBundleError("svg_resource_limit", "chart bundle attribute budget exceeded")
    payload = _loads(_decode(encoded, MAX_PAYLOAD_BYTES, "chart bundle"))
    if isinstance(payload, dict) and set(payload) == {"model", "binding"}:
        return None
    keys = {"schema", "model", "binding", "source", "rendered"}
    if isinstance(payload, dict) and payload.get("schema") in (BUNDLE_SCHEMA_V2, BUNDLE_SCHEMA_V3):
        keys |= {"render_profile", "overrides"}
    if isinstance(payload, dict) and payload.get("schema") == BUNDLE_SCHEMA_V3:
        keys |= {"artwork", "presentation"}
    _keys(payload, keys, "chart bundle")
    schema = payload["schema"]
    match = _SCHEMA.fullmatch(schema) if isinstance(schema, str) else None
    if match is None:
        _invalid("invalid chart bundle schema")
    if schema not in (BUNDLE_SCHEMA, BUNDLE_SCHEMA_V2, BUNDLE_SCHEMA_V3):
        raise ChartBundleError("chart_model_unsupported", "unsupported chart bundle schema")
    versioned = schema in (BUNDLE_SCHEMA_V2, BUNDLE_SCHEMA_V3)
    profile, edits = validate_render_state(
        {"model": payload["model"], "binding": payload["binding"]},
        payload["render_profile"] if versioned else chartprofile.LEGACY_PROFILE,
        payload["overrides"] if versioned else [],
        version2=versioned,
    )
    artwork_digest = presentation = None
    if schema == BUNDLE_SCHEMA_V3:
        artwork = payload["artwork"]
        _keys(artwork, {"canonical_sha256"}, "chart artwork identity")
        artwork_digest = artwork["canonical_sha256"]
        if not isinstance(artwork_digest, str) or not _SHA256.fullmatch(artwork_digest):
            _invalid("invalid chart artwork digest")
        presentation = _presentation(payload["presentation"])
    source = payload["source"]
    _keys(source, {"encoding", "bytes", "sha256", "svg"}, "chart source")
    if source["encoding"] != "base64":
        _invalid("chart source encoding must be base64")
    size = source["bytes"]
    if isinstance(size, bool) or not isinstance(size, int) or not 0 < size <= MAX_SOURCE_BYTES:
        raise ChartBundleError("svg_resource_limit", "invalid chart source size")
    if not isinstance(source["sha256"], str) or not _SHA256.fullmatch(source["sha256"]):
        _invalid("invalid chart source digest")
    source_svg = _decode(source["svg"], MAX_SOURCE_BYTES, "chart source")
    if len(source_svg) != size or hashlib.sha256(source_svg).hexdigest() != source["sha256"]:
        raise ChartBundleError("chart_source_mismatch", "embedded chart source changed")
    rendered = payload["rendered"]
    _keys(rendered, {"canonical_sha256"}, "chart rendered identity")
    digest = rendered["canonical_sha256"]
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        _invalid("invalid chart rendered digest")
    if _visible_digest(root) != digest:
        raise ChartBundleError("chart_source_mismatch", "rendered SVG changed outside the chart")
    model, binding = _validate_chart(
        source_svg, {"model": payload["model"], "binding": payload["binding"]}
    )
    images = tuple((uri, node.get("id", "")) for node, _, uri in _image_links(root))
    return ChartBundle(
        source_svg,
        model,
        binding,
        digest,
        profile,
        edits,
        artwork_digest,
        presentation,
        _source_styles(root, model, binding, profile),
        images,
    )


def _source_styles(root: ET.Element, model: dict, binding: dict, profile: str) -> list | None:
    """读回来源样式。它只影响「哪些算用户改过」与「恢复整张图」退到哪，画面只由包决定；
    读不懂、有两段、有重复项或对不上原场景时整段当作没有，不拦打开。"""
    notes = [node for node in root if node.get("id") == SOURCE_STYLES_ID]
    if len(notes) != 1 or notes[0].text is None or len(notes[0]):
        return None
    try:
        raw = notes[0].text.encode("utf-8")
        if len(raw) > MAX_SOURCE_STYLES_BYTES:
            return None
        value = _loads(raw)
        if set(value) != {"scene_digest", "overrides"}:
            return None
        if value["scene_digest"] != model["scene_digest"]:
            return None
        chart = {"model": model, "binding": binding}
        styles = validate_render_state(chart, profile, value["overrides"])[1]
    except (ChartBundleError, TypeError, KeyError):
        return None
    keys = [(entry["gid"], entry["prop"]) for entry in styles]
    return styles if len(set(keys)) == len(keys) else None


def source_styles_for(bundle: ChartBundle, manifest: dict | None) -> list | None:
    """来源样式点名的对象都在按包画出来的图里才认，否则整段忽略。"""
    if bundle.source_overrides is None or not manifest:
        return None
    gids = {element["gid"] for element in manifest["elements"]}
    # 刻度组按 `<轴>.xticks` 寻址，清单里不一定单列：认它所属的轴
    gids |= {f"{gid}.{axis}ticks" for gid in tuple(gids) for axis in "xyz"}
    known = all(entry["gid"] in gids for entry in bundle.source_overrides)
    return bundle.source_overrides if known else None


def _split_partly_hidden_bars(root: ET.Element) -> None:
    """首根柱被单独隐藏时，1.0.3 把整组当成隐藏：组上只留一个空占位，各柱不归组。"""
    for parent in list(root.iter()):
        for group in list(parent):
            gid = group.get("id", "")
            # 组上只许有 id / class：带 transform、style、clip-path 的组拆掉会改画面，不认。
            if (
                not _BAR_SERIES.fullmatch(gid)
                or not set(group.attrib) <= {"id", "class"}
                or not len(group)
            ):
                continue
            if any(n.get("id") == f"{gid}.bar_0" and len(n) for n in group):
                continue
            _list_bars_one_by_one(root, gid, [n.get("id", "") for n in group])
            at = list(parent).index(group)
            parent[at : at + 1] = list(group)
            attributes = {"id": gid, "display": "none", "class": group.get("class", "")}
            ET.SubElement(parent, group.tag, attributes)


def _list_bars_one_by_one(root: ET.Element, series: str, members: list[str]) -> None:
    """根上的可调目标清单：1.0.3 在列了系列的地方，把各柱也逐根列在它前面。"""
    raw = root.get("data-tavotto-svg-targets")
    if raw is None:
        return
    try:
        targets = json.loads(raw)
        for owner, fields in targets.items():
            for listed in fields.values():
                # 系列自己那一项只列系列本身
                if owner != series and series in listed:
                    at = listed.index(series)
                    listed[at:at] = [
                        gid
                        for gid in members
                        if gid.startswith(f"{series}.bar_") and gid not in listed
                    ]
    except (ValueError, AttributeError, TypeError):
        return
    root.set("data-tavotto-svg-targets", json.dumps(targets, sort_keys=True, separators=(",", ":")))


def _as_first_release(root: ET.Element) -> ET.Element:
    """把重算结果改回 1.0.3 的写法，只供旧包的重放核对。

    #3219 起带首尾/连续空格的片段文字多写 `xml:space`；原场景声明过
    `color-interpolation` 时包装层多复位这一项（#3218）；只隐藏首根柱时新版仍把各柱归在系列组里
    （#3219）。这三样之外的任何差别照旧拒绝。
    """
    root = copy.deepcopy(root)
    for node in root.iter():
        style = node.get("style")
        if node.tag == f"{{{SVG_NS}}}g" and style:
            node.set(
                "style",
                ";".join(d for d in style.split(";") if d != "color-interpolation:initial"),
            )
        elif node.tag == f"{{{SVG_NS}}}text" and node.get("class", "").endswith("_native"):
            node.attrib.pop("{http://www.w3.org/XML/1998/namespace}space", None)
    _split_partly_hidden_bars(root)
    return root


def _image_links(root: ET.Element):
    for node in root.iter(f"{{{SVG_NS}}}image"):
        for name in _HREFS:
            if uri := node.get(name):
                yield node, name, uri


def _pixel_identity(uri: str) -> tuple | None:
    """PNG 的「画出来是什么」：解码后的尺寸、模式、像素，加上像素数据以外的全部数据块。

    同样的像素换一套压缩库（或换一版 Pillow）编出来的字节不同。超预算、解不开、不是 PNG
    一律 None，即按字节比。
    """
    if not uri.startswith(_PNG_PREFIX):
        return None
    from PIL import Image

    try:
        check_image_data(uri, _SVG_BUDGET)
        raw = base64.b64decode(re.sub(r"\s", "", uri[len(_PNG_PREFIX) :]), validate=True)
        with Image.open(io.BytesIO(raw), formats=["PNG"]) as image:
            image.load()
            pixels = hashlib.sha256(image.tobytes()).hexdigest()
            size, mode = image.size, image.mode
    except (SVGError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        return None
    extra, at = [], 8
    while at + 8 <= len(raw):
        end = at + 12 + int.from_bytes(raw[at : at + 4], "big")
        if raw[at + 4 : at + 8] != b"IDAT":
            extra.append(raw[at:end])
        at = end
    return size, mode, pixels, tuple(extra)


def _reuse_bundled_images(root: ET.Element, bundled: tuple[tuple[str, str], ...]) -> bool:
    """重算出的位图若与包内某张只差编码字节，换回包内那份；返回是否换过。

    由字节生成的 id 随之换回；别的属性一概不动，仍按原样参加核对。
    """
    originals = {uri for uri, _ in bundled}
    foreign = [link for link in _image_links(root) if link[2] not in originals]
    if not foreign or not bundled:
        return False
    known = {identity: (uri, gid) for uri, gid in bundled if (identity := _pixel_identity(uri))}
    changed = False
    for node, name, uri in foreign:
        if (identity := _pixel_identity(uri)) and identity in known:
            original, gid = known[identity]
            node.set(name, original)
            hashed = _IMAGE_HASH_ID.fullmatch(gid)
            if hashed and _IMAGE_HASH_ID.fullmatch(node.get("id", "")):
                node.set("id", hashed[1])
            changed = True
    return changed


def verify_replay(bundle: ChartBundle, rendered_svg: bytes) -> None:
    """核对调用方**实际重算**的完整 SVG 与包内可见图，失败不得继续恢复。

    应先按包内原始 model/binding、profile 和完整原序 overrides 重放并调用本函数，
    再处理用户本次请求的新编辑。摘要字段或复用包本身字节不能代替实际重放。
    """
    root = _svg(rendered_svg)
    _check_markers(root)

    def matches() -> bool:
        return bundle.replay_digest in (
            _visible_digest(root),
            _visible_digest(_as_first_release(root)),
        )

    if matches() or (_reuse_bundled_images(root, bundle.images) and matches()):
        return
    raise ChartBundleError("chart_source_mismatch", "computed SVG differs from bundled artwork")
