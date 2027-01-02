"""SVG 计算图表的模型与身份契约（ADR 0182）——schema、校验、摘要与稳定错误码。

这里只放**判据**：`ChartModel` / `Binding` / `SourceDescriptor` 的形状、闭式
字段集、非有限数闸与身份摘要。I/O 与产品接线分别在后续批次（SG03 导入、
SG06 绑定流程、SG11 持久化）。前端的同源镜像在 `web/src/types/chartModel.ts`，
两侧共同消费 `tests/golden/chart_model_vectors.json`（唯一产生者
`scripts/gen_chart_model_vectors.py`，手改无效）。

设计要点（ADR 0182 §3）：
- **闭式字段集**：模型里没有任何可执行代码的容身之处——未知键直接拒绝，
  数值必须有限（NaN/Infinity 字面量在读入闸就死），字符串字段进闭集。
- **身份是摘要不是路径**：场景/模型/数据各算 sha256，身份不包含机器路径、
  不包含时间戳；两份模型等价当且仅当摘要相同。
- **版本关系显式**：模型带 `data_digest` 与 `scene_digest`；绑定带 `model_rev`
  ——数据或场景变了，旧绑定必须被真实消费方拒绝，不许按旧位置套新对象。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import re
import struct
import sys
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal
from io import BytesIO
from typing import Any

from . import boxstats, chartfields
from .chartfields import MAX_JSON_NODES
from .patchspec import make_patch, with_patch_value

#: 模型 schema 版本。次版本号向后兼容（新增可选字段），主版本号变化才拒读。
MODEL_SCHEMA = "tavotto.chart-model/1"
_MODEL_SCHEMA_RE = re.compile(r"^tavotto\.chart-model/([0-9]+)$")
#: 本构建能读的最高主版本。
_SUPPORTED_MAJOR = 1
_RGB = re.compile(r"#[0-9a-fA-F]{6}")

#: 来源种类闭集：figure = 可信 Figure 来源（有执行回执/配对身份，编辑走既有管线）；
#: declarative = 用户显式绑定的声明式模型（本文件定义的东西）。
SOURCE_FIGURE = "figure"
SOURCE_DECLARATIVE = "declarative"
SOURCE_KINDS = (SOURCE_FIGURE, SOURCE_DECLARATIVE)

#: 轴尺度闭集（v1；扩尺度 = 升次版本并同步两侧镜像与 golden vectors）。
SCALES = ("linear", "log")
LINE_CONNECTIONS = ("modified_bezier", "bspline", "delaunay", "akima")
VOLUME_SHAPES = ("box", "cylinder", "pyramid", "partial_pyramid", "cone", "partial_cone")
#: 轴维度闭集：numeric = 连续映射（线性/对数）；categorical = 类别位置（0..n-1），
#: `categories` 列出类目——类别轴绝不套连续数值映射（计划 SG06 禁令）。
AXIS_KINDS = ("numeric", "categorical", "ternary", "polar")
#: 系列种类闭集（v1；SG08/SG09 按同一条升版路径扩族）。
SERIES_KINDS = (
    "line",
    "scatter",
    "bar",
    "errorbar",
    "image",
    "band",
    "region",
    "contour",
    "pie",
    "chord",
)
#: 系列样式可写键闭集（与既有 override 词汇对齐，语义见 engine/overrides.py）。
SERIES_STYLE_KEYS = (
    "color",
    "linewidth",
    "linestyle",
    "marker",
    "markersize",
    "marker_stride",
    "marker_shading",
    "markerfacecolor",
    "markeredgecolor",
    "markeredgewidth",
    "alpha",
    "alpha_steps",
    "facecolor",
    "edgecolor",
    "visible",
    "hatch",
    "hatch_linewidth",
    "hatch_spacing_pt",
    "hatchcolor",
    "bar_width",
    "bar_width_fraction",
    "face_tint",
    "fill_opacity",
    "capsize",
    "cap_thickness",
    "error_direction",
    "label",
    "cmap",
    "vmin",
    "vmax",
)

#: 稳定错误码闭集（前后端同源；文案在 web/src/i18n/errors.json 落地时同步）。
ERROR_CODES = (
    "chart_model_unsupported",  # schema 主版本比本构建新
    "chart_model_invalid",  # 结构违反（detail 带字段级原因）
    "chart_source_mismatch",  # 绑定记录的场景摘要 ≠ 当前场景摘要
    "chart_data_changed",  # 数据摘要 ≠ 模型记录的摘要
    "chart_duplicate_id",  # axes/series id 重复
    "chart_binding_stale",  # 绑定的 model_rev < 当前模型 rev
    "chart_node_missing",  # 绑定的场景节点在当前场景里不存在
    "chart_data_invalid",  # 数据形状/缺失值不合法
    "chart_engine_mismatch",  # 计算环境身份与重放合同不一致
    "chart_page_bands_too_tall",  # 页面文字的条带加起来没给绘图区留下高度
)

_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class ChartModelError(ValueError):
    """模型/绑定/数据判据失败。`code` ∈ ERROR_CODES，`detail` 给字段级原因。"""

    def __init__(self, code: str, detail: str = "") -> None:
        if code not in ERROR_CODES:
            raise AssertionError(f"undisclosed error code: {code}")
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


# ---------------------------------------------------------------------------
# 摘要（身份唯一出处；两份模型等价 ⇔ 摘要相同）
# ---------------------------------------------------------------------------


_INT53 = 2**53


def identity_bytes(value: Any, out: list[bytes] | None = None) -> bytes:
    """摘要输入的规范化序列化——**不是 JSON**：类型标记 + 数值按 IEEE 754 位模式。

    为什么要离开 JSON 文本形态：Python 写 `1.0` 而 JS 写 `1`，浮点文本形态两侧
    永远对不齐。这里 1 与 1.0 是同一个值（同一标记），非整值用 big-endian double
    的 16 位十六进制（`struct.pack('>d')`），两侧逐位一致（web/src/types/chartModel.ts
    的 `identityBytes` 是本函数的镜像，改一侧必须同步另一侧与 golden vectors）。
    """
    if out is not None:
        _write_identity(value, out.append)
        return b"".join(out)
    buf = BytesIO()
    _write_identity(value, buf.write)
    return buf.getvalue()


def _write_items(items, write: Callable[[bytes], object]) -> None:
    # Bound temporary storage even for a whole worksheet. Leave custom
    # iterators and short arrays on the ordinary scalar path.
    block_size = 64
    if type(items) not in (list, tuple) or len(items) < block_size:
        for value in items:
            _write_identity(value, write)
        return
    for i in range(0, len(items), block_size):
        block = items[i : i + block_size]
        if all(type(v) is float and not v.is_integer() for v in block):
            # The separator is the next sample's "d" prefix, every 8 bytes.
            raw = struct.pack(f">{len(block)}d", *block)
            write(b"d" + binascii.hexlify(raw, b"d", 8))
        elif all(
            (type(v) is int or type(v) is float and v.is_integer()) and -_INT53 < v < _INT53
            for v in block
        ):
            write((b"i%d;" * len(block)) % tuple(block))
        else:
            for value in block:
                _write_identity(value, write)


def _write_identity(value: Any, write: Callable[[bytes], object]) -> None:
    if value is None:
        write(b"N")
    elif value is True or value is False:
        write(b"T" if value else b"F")
    elif isinstance(value, int):
        if -_INT53 < value < _INT53:
            write(b"i%d;" % value)
        else:  # 超出 JS 安全整数：按 double 记（精度在另一侧本来就守不住）
            write(b"d" + binascii.hexlify(struct.pack(">d", float(value))))
    elif isinstance(value, float):
        if value.is_integer() and -_INT53 < value < _INT53:
            write(b"i%d;" % int(value))
        else:
            write(b"d" + binascii.hexlify(struct.pack(">d", value)))
    elif isinstance(value, str):
        raw = value.encode("utf-8")
        write(b"s%d:%s" % (len(raw), binascii.hexlify(raw)))
    elif isinstance(value, (list, tuple)):
        write(b"[")
        _write_items(value, write)
        write(b"]")
    elif isinstance(value, dict):
        write(b"{")
        for key in sorted(value):
            if not isinstance(key, str):
                raise ChartModelError("chart_model_invalid", "identity keys must be strings")
            _write_identity(key, write)
            _write_identity(value[key], write)
        write(b"}")
    else:
        raise ChartModelError("chart_model_invalid", f"identity: unsupported value {type(value)!r}")


def digest_of(value: Any) -> str:
    # Large worksheet columns can be hashed without keeping one chunk per cell.
    digest = hashlib.sha256()
    _write_identity(value, digest.update)
    return digest.hexdigest()


def bytes_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------
# 读入闸：NaN/Infinity 字面量在读的时候就死（与 documents.loads_document 同一纪律）
# ---------------------------------------------------------------------------


def _reject_constant(token: str) -> Any:
    raise ChartModelError("chart_model_invalid", f"non-finite literal {token!r}")


def loads_model(text: str | bytes) -> Any:
    """解析模型/绑定 JSON；NaN / Infinity / -Infinity 一律 `chart_model_invalid`。"""
    try:
        return json.loads(text, parse_constant=_reject_constant)
    except ChartModelError:
        raise
    except (ValueError, TypeError) as exc:
        raise ChartModelError("chart_model_invalid", f"not JSON: {exc}") from exc


# Eight interior integer multiples (2 through 9) in a base-ten decade.
DEFAULT_LOG_MINOR_COUNT = 8


def row_group_levels(series, columns):
    group = series["row_groups"]
    if "column" in group:
        return columns.get(_str(group["column"], "group column"))
    # An ungrouped profile has one independent path per worksheet row.
    return range(1, len(columns[series["y"]]) + 1)


def supports_numeric_labels(axis, dim, *, divided=False):
    def has(key):
        return isinstance(axis.get(key), dict) and dim in axis[key]

    if any(has(k) for k in ("calendar_ticks", "tick_columns", "row_tick_labels", "fixed_ticks")):
        return False
    kind = axis.get("kind", "numeric")
    scale = axis.get(dim + "scale")
    if divided:
        # A categorical X axis can still have numeric Y values. Mirrored edges
        # share one formatter, and a separate edge may own a second divisor.
        numeric = kind == "numeric" or (kind == "categorical" and dim == "y")
        return (
            numeric
            and scale in ("linear", "log")
            and not (dim == "y" and "y_category_column" in axis)
            and not (dim == "x" and "right_y_of" in axis)
        )
    return (
        kind == "numeric"
        and scale == "linear"
        and not has("linear_ticks")
        and not has("secondary_ticks")
        and not (
            isinstance(axis.get("mirrored_tick_labels"), list)
            and dim in axis["mirrored_tick_labels"]
        )
    )


def windows_font_metrics(em):
    """Device-unit ascent, descent and internal leading of the supported Windows faces."""
    return tuple((v * em + 1024) // 2048 for v in (1854, 434, 1854 + 434 - 2048))


def device_font_em(fontsize, unit, scale=None):
    size = fontsize / unit
    if scale:
        # Some devices set the nominal height on a finer grid before
        # resolving the font in whole display units. Keep both roundings.
        size = math.floor(size * scale + 0.5) / scale
    return math.floor(size + 0.5)


def colorbar_font_metrics(layout, fontsize):
    em = device_font_em(fontsize, layout["unit_pt"], layout.get("em_scale"))
    return windows_font_metrics(em)


def colorbar_cell_dimensions(layout, fontsize, *, measure=None):
    """Return strip thickness, label clearance, endcap and upper inset in page points.

    Each font metric is rounded in device units before applying percentages.
    The importer and the live layout must use the same rounding at each step.
    """
    unit = layout["unit_pt"]
    em = device_font_em(fontsize, unit, layout.get("em_scale"))
    ascent, descent, leading = windows_font_metrics(em)
    cell = measure(em) if measure else None
    if cell is None:
        cell = ascent + descent + (leading if layout.get("include_leading", True) else 0)

    def length(key):
        return unit * ((cell * layout[key] + 50) // 100)

    strip = length("strip_percent")
    # End labels centre their strip on the label line. Both half-heights
    # are truncated separately, with a one-unit margin above the text.
    inset = max(0, (ascent + descent) // 2 + 1 - round(strip / unit) // 2)
    return (
        strip,
        length("pad_percent"),
        unit * round(cell * 0.30),
        unit * inset,
    )


def colorbar_left_inset(cell, edge, direction, length):
    """Distance from a scale's attachment to its first swatch, in page points."""
    if not edge["visible"] or edge["direction"] == "none" or direction not in ("out", "inout"):
        return 0.0
    arm = length / tick_mark_arms(direction)
    unit = cell["unit_pt"]
    return unit * round(arm * cell["left_tick_scale"] / unit)


def component_tick_label_offset(side, arm, outside, size, *, base):
    """Offset from an edge tick to its text anchor in page points, with Y down."""
    gap = arm * (1.75 if outside else 1.125)
    if base:
        return side * gap / 2, gap * math.sqrt(3) / 2 + size * 0.785
    return side * gap, size * 0.30


def ternary_base_clearance(size, arm, outside, unit):
    """Space from the base to the top of a vertex title's font cell in page points."""
    ascent, descent, _ = windows_font_metrics(round(size / unit))
    return arm * (math.sqrt(3) if outside else 1.125) + 1.2 * (ascent + descent) * unit


def tick_mark_arms(direction):
    """An inout marker spans two arms, one on either side of the axis."""
    return 2 if direction == "inout" else 1


def minor_tick_arm(major_arm, ratio, step=None):
    """Apply a relative mark size, optionally truncating each arm on a length grid."""
    length = major_arm * ratio
    if step is None:
        return length
    units = length / step
    # A layer rescale and its inverse can land just below a grid line.
    if not math.isfinite(units) or math.isclose(units, round(units), rel_tol=0, abs_tol=1e-9):
        return length
    return float(Decimal(math.floor(units)) * Decimal(str(step)))


def _finite(value: Any, where: str, index: int | None = None) -> float:
    # A worksheet may contain millions of values. Only format cell addresses on errors.
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            v = float(value)
            if math.isfinite(v):
                return v
        except OverflowError:
            pass
        reason = "must be finite"
    else:
        reason = "must be a number"
    if index is not None:
        where = f"{where}[{index}]"
    raise ChartModelError("chart_model_invalid", f"{where} {reason}")


def legend_caption(entry, metadata):
    """Resolve a legend caption from its owning worksheet column."""
    if link := entry.get("worksheet_label"):
        return worksheet_caption(link, entry["label"], metadata)
    return entry["label"]


def worksheet_caption(link, fallback, metadata):
    info = metadata.get(link["column"], {})
    if "comment_separator" in link:
        return info.get("comment", "") + link["comment_separator"] + info.get("label", "")
    label = info.get("label") or fallback
    if link["prefer_comment"] and info.get("comment"):
        label = info["comment"].splitlines()[0] or label
    if link["include_unit"] and info.get("unit"):
        label += " (" + info["unit"] + ")"
    return label


def caption_part(part, metadata):
    return part if isinstance(part, str) else worksheet_caption(part, part["fallback"], metadata)


def literal_dollars(text) -> bool:
    """Whether every dollar sign of a text is written ``\\$``: it shows as a dollar, not math."""
    return "$" in text and "$" not in text.replace(r"\$", "")


def page_caption(parts, metadata):
    return "".join(caption_part(part, metadata) for part in parts)


def axis_label(axis, dim, metadata):
    if link := axis.get("axis_label_links", {}).get(dim):
        return worksheet_caption(link, link["fallback"], metadata)
    return axis.get(dim + "label", "")


def worksheet_caption_parts(model):
    """Enumerate the same header references as the worksheet editing form."""
    for text in model.get("texts", ()):
        yield from (p for p in text.get("caption_parts", ()) if isinstance(p, dict))
    for axis in model["axes"]:
        yield from axis.get("axis_label_links", {}).values()
        for title in axis.get("spatial_titles", ()):
            if "worksheet_label" in title:
                yield title["worksheet_label"]
        for rows in axis.get("row_tick_labels", {}).values():
            if isinstance(rows, list):
                yield from (p for p in rows if isinstance(p, dict))


def depth_header_groups(model, binding=None):
    """Map each bound worksheet header to the plotted views sharing that header."""
    views = model.get("column_views", {})
    axes = {ax["id"]: ax for ax in model["axes"]}

    def owner(column):
        return views.get(column, {}).get("column", column)

    fields = {}
    stack_columns = set()
    for series in model["series"]:
        if series.get("bar_volume", {}).get("stack_by") == "comment":
            stack_columns.add(owner(series["y"]))
        if (projection := series_projection(axes, series["axes"])) and "source" in projection:
            fields.setdefault(owner(series["y"]), set()).add(projection["source"])
    metadata = model.get("column_metadata", {})
    floor_columns = set()
    # A depth tick can use the worksheet long name even while its stored
    # header is empty. Sliced views share that header with the full column.
    for axis in axes.values():
        floor = axis.get("depth_projection", {}).get("camera", {}).get("floor_axes", {})
        for entry in floor.get("headers", ()):
            floor_columns.add(owner(entry["column"]))
    caption_fields = {}
    for part in worksheet_caption_parts(model):
        cells = caption_fields.setdefault(owner(part["column"]), set())
        cells.add("label")
        if part["include_unit"]:
            cells.add("unit")
        if part["prefer_comment"]:
            cells.add("comment")
    for legend in (binding or {}).get("legend", ()):
        for entry in legend["entries"]:
            if link := entry.get("worksheet_label"):
                field = "comment" if link["prefer_comment"] else "label"
                cells = caption_fields.setdefault(owner(link["column"]), set())
                cells.add(field)
                if "comment_separator" in link:
                    cells.add("comment")
    groups = {}
    columns = model.get("dataset", {}).get("columns", metadata)
    for column in columns:
        key = owner(column)
        bound = fields.get(key, set()).intersection(metadata.get(column, {}))
        bound.update(caption_fields.get(key, ()))
        if key in stack_columns:
            bound.add("comment")
        if key in floor_columns:
            bound.add("label")
        for field in bound:
            groups.setdefault((key, field), []).append(column)
    return groups


def edited_depth_headers(model, edits, binding=None):
    """Apply edits to the owning column and every view represented in the model."""
    if not isinstance(edits, dict):
        raise ChartModelError("chart_data_invalid", "expected worksheet depth headers")
    groups = depth_header_groups(model, binding)
    result = dict(model.get("column_metadata", {}))
    for owner, fields in edits.items():
        if not isinstance(fields, dict) or not fields:
            raise ChartModelError("chart_data_invalid", "expected a bound worksheet header")
        for field, value in fields.items():
            aliases = groups.get((owner, field))
            if not aliases or not isinstance(value, str):
                raise ChartModelError("chart_data_invalid", "unknown worksheet depth header")
            for name in aliases:
                info = dict(result.get(name, {}))
                if value:
                    info[field] = value
                else:
                    info.pop(field, None)
                if info:
                    result[name] = info
                else:
                    result.pop(name, None)
    return result


def resolve_tick_captions(model, patches):
    """A column-name tick edits its header, including all linked views and titles.

    Only the original one-based locator gives a stable index-to-column mapping.
    An edited locator or composite label stays an ordinary text override.
    """
    metadata = model.get("column_metadata", {})
    if not any(p["prop"] == "text" and "ticklabels_" in p["gid"] for p in patches):
        return metadata, patches
    latest = {(p["gid"], p["prop"]): p["value"] for p in patches}
    views = model.get("column_views", {})
    changes = {}
    consumed = set()
    for index, axis in enumerate(model["axes"]):
        for dim, labels in axis.get("row_tick_labels", {}).items():
            if not isinstance(labels, list):
                continue
            prefix = f"axes_{index}.{dim}tick"
            if latest.get((prefix + "s", "major_mode")) != "fixed" or latest.get(
                (prefix + "s", "major_values")
            ) != list(range(1, len(labels) + 1)):
                continue
            for i, part in enumerate(labels):
                if not isinstance(part, dict) or part["include_unit"] or part["prefer_comment"]:
                    continue
                key = (f"{prefix}labels_{i}", "text")
                if key not in latest:
                    continue
                label = latest[key]
                if not isinstance(label, str) or not label:
                    continue
                column = part["column"]
                owner = views.get(column, {}).get("column", column)
                if owner in changes and changes[owner]["label"] != label:
                    raise ChartModelError(
                        "chart_data_invalid", "conflicting names for the same worksheet column"
                    )
                changes[owner] = {"label": label}
                consumed.add(key)
    if not changes:
        return metadata, patches
    return edited_depth_headers(model, changes), [
        p for p in patches if (p["gid"], p["prop"]) not in consumed
    ]


def series_projection(axes, owner):
    return axes[axes[owner].get("right_y_of", owner)].get("depth_projection")


def spatial_tick_dimensions(camera):
    """Tick owners of projected scales, including a shared pair of depth edges."""
    if "spatial_ticks" not in camera:
        return ()
    if edges := camera["spatial_ticks"].get("edges"):
        return tuple(d for d, pair in zip("xyz", edges, strict=True) if pair[0] == "both")
    if camera.get("base_xy_axes") or not camera.get("depth_labels", True):
        return ("x", "y")
    return ("x", "y", "z")


MAX_DEPTH_INTERVALS = 1000
MAX_MINOR_DIVISIONS = 256


def subdivision_count(major, minor):
    """Nearest representable count, measured in axis units."""
    ratio = min(MAX_MINOR_DIVISIONS, max(2, major / minor))
    divisions = min((math.floor(ratio), math.ceil(ratio)), key=lambda n: abs(major / n - minor))
    return divisions - 1


def decade_subdivisions(count):
    """Regular positions inside a decade as multiples of its lower endpoint."""
    if count in (1, 3, 4, 7):
        return [10 * j / (count + 1) for j in range(1, count + 1)]
    return [1 + 9 * j / (count + 1) for j in range(1, count + 1)]


def linear_interval_fields(step, count, *, major=True, retain_minor=False):
    """Editable linear tick defaults when a numeric axis changes scale."""
    values = dict(major_mode="step", major_step=step) if major else {}
    values["minor_visible"] = bool(count)
    if count or retain_minor:
        values.update(minor_mode="step", minor_step=subdivision_step(step, count))
    return values


def subdivision_step(step, count):
    """An interval between adjacent minor marks, in the same units as the major step.

    An axis with no stored subdivisions starts with a single mark on Show.
    """
    return step / (1 + (count or 1))


def depth_tick_defaults(projection, *, secondary=False):
    """One regular depth scale, with independent major and minor intervals.

    Two different Z scales share typography but have separate positions.
    For indexed axes, labels remain bound to integer worksheet positions.
    """
    camera = projection["camera"]
    ticks = camera.get("spatial_ticks", {})
    scale = projection.get("secondary_z") if secondary else projection
    if not scale or "z" not in spatial_tick_dimensions(camera) or "minor" not in ticks:
        return {}
    count = scale.get("minor_count", ticks["minor"]["depth_count"])
    step = scale["step"]
    return dict(
        major_mode="step",
        major_step=step,
        minor_visible=bool(count),
        minor_mode="step",
        minor_step=subdivision_step(step, count),
    )


def spatial_tick_properties(projection, dim):
    """Projected arms drawn by a given TickSet, with a separate depth subdivision count."""
    camera = projection["camera"]
    ticks = camera["spatial_ticks"]
    regular_depth = dim == "z" and bool(depth_tick_defaults(projection))
    props = {"color", "fontsize", "rotation", "weight", "axline_color", "axline_width"}
    if ticks["labels"] == "auto_numeric" or (regular_depth and "floor_axes" not in camera):
        props.add("format")
    if ticks["inward"] or ticks["outward"]:
        props.update(("direction", "length", "mark_color", "width"))
    if minor := ticks.get("minor"):
        if (dim != "z" or regular_depth or minor["depth_count"]) and (
            minor["inward"] or minor["outward"]
        ):
            props.update(("minor_length", "minor_mark_color", "minor_width"))
    elif "back_planes" in camera and dim != "z" and "length" in props:
        props.update(("minor_length", "minor_mark_color", "minor_width"))
    return props


def series_depth(projection, metadata, column):
    """Resolve a plane from the worksheet header shared by its fill and stroke."""
    label = metadata.get(column, {}).get(projection["source"])
    if not isinstance(label, str) or not re.fullmatch(
        r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", label
    ):
        raise ChartModelError("chart_data_invalid", "depth requires a numeric worksheet header")
    depth = float(label)
    low, high = projection["limits"]
    if not math.isfinite(depth):
        raise ChartModelError("chart_data_invalid", "expected a finite worksheet depth")
    if "camera" not in projection and not low <= depth <= high:
        return None
    level = (depth - low) / (high - low)
    if not math.isfinite(level):
        raise ChartModelError("chart_data_invalid", "worksheet depth exceeds the projection range")
    return level


def _is_rgb(value: Any) -> bool:
    return isinstance(value, str) and _RGB.fullmatch(value) is not None


def _str(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise ChartModelError("chart_model_invalid", f"{where} must be a non-empty string")
    return value


def _validate_caption_part(part):
    _keys(part, chartfields.CAPTION_FIELD_KEYS, "caption field")
    _str(part.get("column"), "caption column")
    _str(part.get("fallback"), "caption fallback")
    if not all(type(part.get(k)) is bool for k in ("include_unit", "prefer_comment")):
        raise ChartModelError("chart_model_invalid", "invalid worksheet caption options")


def _keys(obj: Any, allowed: tuple[str, ...], where: str) -> None:
    """闭式字段集：未知键拒绝（模型里没有可执行代码的容身之处）。"""
    if not isinstance(obj, dict):
        raise ChartModelError("chart_model_invalid", f"{where} must be an object")
    unknown = obj.keys() - allowed
    if unknown:
        raise ChartModelError("chart_model_invalid", f"{where}: unknown keys {sorted(unknown)}")


# ---------------------------------------------------------------------------
# ChartModel
# ---------------------------------------------------------------------------

DATE_INTERVALS = ("endpoints", "month", "days")
DATE_LABELS = ("iso_date", "iso_minute", "month_year", "md", "mdy", "mdy_minute")
MAX_CALENDAR_MONTHS = 1000


def _validate_number_format(spec):
    mode, digits = spec.get("mode"), spec.get("digits")
    if (
        mode not in chartfields.NUMBER_FORMAT_MODE_VALUES
        or type(digits) is not int
        or not (1 if mode == "significant" else 0) <= digits <= 15
    ):
        raise ChartModelError("chart_model_invalid", "invalid worksheet number precision")


def linked_style_property(prop, source_is_region):
    return "edgecolor" if prop == "color" and source_is_region else prop


def category_positions(values):
    return {value: i for i, value in enumerate(dict.fromkeys(values), 1)}


def tick_positions(binding, columns):
    if "ordinal_count" in binding:
        return range(1, binding["ordinal_count"] + 1)
    return columns[binding["column"]]


def floor_outline_segments(xs, ys, floor):
    """The left sample colours each stroke; the final sample owns the closing edge."""
    points = list(zip(xs, ys, strict=True))
    for i, (left, right) in enumerate(zip(points, points[1:])):
        yield [(xs[0], floor), left, right] if i == 0 else [left, right]
    yield [points[-1], (xs[-1], floor)]


def series_color_scale(series):
    for field in ("image_spec", "stroke_scale", "point_scale", "contour_scale"):
        if field in series:
            return series[field]
    return series.get("square_cells", {}).get("scale", {}) or series.get("pie", {}).get("scale", {})


def evenly_spaced_ticks(levels, count):
    """Include both end values exactly on a count-based colour scale."""
    low, high = levels[0], levels[-1]
    step = (high - low) / (count - 1)
    return [low, *(low + i * step for i in range(1, count - 1)), high]


def scaled_boundaries(levels, low, high):
    """Move a numeric colour scale without changing the relative widths of its bins."""
    width = levels[-1] - levels[0]
    span = high - low
    if not (0 < span < math.inf and 0 < width < math.inf):
        raise ValueError("A colour scale needs finite increasing bounds")
    if low == levels[0] and high == levels[-1]:
        return list(levels)
    # Uniform tables often carry the rounding error of repeated addition.
    # Reconstruct their exact fractions so a sample on a break stays in the
    # same bin after saving and opening the new endpoints.
    n = len(levels) - 1
    fractions = [(x - levels[0]) / width for x in levels[1:-1]]
    # Allow a few round-off units for subtracting, dividing and comparing.
    if all(abs(r - i / n) <= 4 * math.ulp(1.0) for i, r in enumerate(fractions, 1)):
        inside = [low + (span * i) / n for i in range(1, n)]
    else:
        inside = [low + span * r for r in fractions]
    result = [low, *inside, high]
    if not all(a < b for a, b in zip(result, result[1:])):
        raise ValueError("The colour scale cannot resolve every boundary")
    return result


def point_positions(values):
    if not isinstance(values[0], str):
        return values
    levels = category_positions(values)
    return [levels[value] for value in values]


def interval_coordinates(series, columns, axis):
    """Return the two painted edges while the worksheet keeps its independent observations."""
    xs, upper, lower = (columns[series[k]] for k in ("x", "y", "y2"))
    if all("" not in values for values in (xs, upper, lower)):
        return xs, upper, lower
    if series["missing_rows"] == "break":
        return tuple([math.nan if v == "" else v for v in values] for values in (xs, upper, lower))

    # Join each edge through its own observed points. At an X present on just
    # one edge, sample the other's straight stroke in the axis' display scale.
    from bisect import bisect_left

    edges = [
        sorted((x, y) for x, y in zip(xs, values, strict=True) if x != "" and y != "")
        for values in (upper, lower)
    ]
    if not all(edges):
        return [], [], []
    start, end = max(e[0][0] for e in edges), min(e[-1][0] for e in edges)
    positions = [
        x
        for x, a, b in zip(xs, upper, lower, strict=True)
        if x != "" and start <= x <= end and (a != "" or b != "")
    ]
    xlog, ylog = axis["xscale"] == "log", axis["yscale"] == "log"

    def sample(edge):
        xx, yy = zip(*edge, strict=True)
        result = []
        for x in positions:
            i = bisect_left(xx, x)
            if xx[i] == x:
                result.append(yy[i])
                continue
            a, b = xx[i - 1], xx[i]
            t = (
                (math.log(x) - math.log(a)) / (math.log(b) - math.log(a))
                if xlog
                else (x - a) / (b - a)
            )
            u, v = yy[i - 1], yy[i]
            result.append(
                math.exp((1 - t) * math.log(u) + t * math.log(v)) if ylog else (1 - t) * u + t * v
            )
        return result

    return positions, sample(edges[0]), sample(edges[1])


def solid_bar_plane(series):
    plane = series.get("bar_plane", {})
    return (
        plane if isinstance(plane, dict) and ("shape" in plane or "shape_source" in plane) else None
    )


def _solid_top_line(series):
    anchor = series.get("bar_anchor")
    return (
        series.get("kind") == "line" and isinstance(anchor, dict) and anchor.get("color") == "face"
    )


def spoke_angles(count, *, offset=0):
    """Clockwise worksheet spokes starting at the top of a circular radar chart."""
    return [(math.pi / 2 - (i + offset) * math.tau / count) % math.tau for i in range(count)]


def matrix_positions(grid, axis):
    """Return row-major centres of a rectangular cell grid in its own coordinates."""
    rows, cols = grid["shape"]
    x0, x1, y0, y1 = grid["extent"]
    if axis == "x":
        return [x0 + (i + 0.5) * (x1 - x0) / cols for i in range(cols)] * rows
    return [y0 + (j + 0.5) * (y1 - y0) / rows for j in range(rows) for _ in range(cols)]


def closed_paths(xs, ys):
    """Return each closed data-space line once, with its closing vertex derived."""
    ring, paths = [], []

    def close():
        if len(ring) < 3:
            raise ChartModelError("chart_data_invalid", "a closed outline needs three vertices")
        paths.append([*ring, ring[0]])
        ring.clear()

    for x, y in zip(xs, ys, strict=True):
        if x == "" or y == "":
            if x != "" or y != "":
                raise ChartModelError(
                    "chart_data_invalid", "both coordinates must separate outlines"
                )
            close()
        else:
            ring.append((x, y))
    close()
    return paths


def rounded_polar_interval(hi, lo, intervals):
    span = Decimal.from_float(hi) - Decimal.from_float(lo)
    value = abs(span) / intervals
    if not value:
        return Decimal(1)
    return value.quantize(Decimal(1).scaleb(value.adjusted() - 1), rounding=ROUND_HALF_UP)


def linked_ruler_edits(edits, axis_gid, *, expand):
    """Each polar scale and its marks use one pen, independently of the other scale."""
    aliases = {}
    for attr, mark in (("color", "mark_color"), ("linewidth", "width")):
        for dim, side in (("x", "top"), ("y", "left")):
            spine = axis_gid, f"spine_{side}_{attr}"
            tick = axis_gid + "." + dim + "ticks", mark
            aliases[spine] = aliases[tick] = (spine, tick)
    global_pens, local_pens = {}, {}
    for edit in edits:
        key = edit["gid"], edit["prop"]
        if key in aliases:
            local_pens[aliases[key][0]] = edit
        elif key[0] == axis_gid and key[1] in ("spine_color", "spine_linewidth"):
            global_pens[key[1]] = edit
        else:
            yield edit
    for prop, edit in global_pens.items():
        # As in spinemodel, an individual edge takes priority over the
        # global style. The panel has two pens and no third stored default.
        for side in ("top", "left"):
            spine = axis_gid, prop.replace("spine_", f"spine_{side}_")
            effective = local_pens.setdefault(spine, edit)
            if expand and side == "left":
                # A fresh inspector reads the aggregate colour/width from the left edge.
                yield with_patch_value(edit, effective["value"])
    for key, edit in local_pens.items():
        for gid, prop in aliases[key] if expand else (key,):
            yield {**edit, "gid": gid, "prop": prop}


def linked_arc_edits(edits, axis_gid, minor_ratio, *, expand):
    """Consolidate edits to the pen and arm length shared by an arc and its marks."""
    tick_gid = axis_gid + ".xticks"
    widths = (
        (axis_gid, "spine_top_linewidth"),
        (tick_gid, "width"),
        (tick_gid, "minor_width"),
        (axis_gid, "spine_linewidth"),
    )
    colors = ((axis_gid, "spine_top_color"), (axis_gid, "spine_color"))
    lengths = ((tick_gid, "length"), (tick_gid, "minor_length"))
    for edit in edits:
        key = (edit["gid"], edit["prop"])
        value = edit["value"]
        if key in widths:
            targets = widths
        elif key in colors:
            targets = colors
        elif key in lengths:
            targets = lengths
            if key == lengths[1]:
                value /= minor_ratio
        else:
            yield edit
            continue
        for gid, prop in targets if expand else targets[:1]:
            yield edit | make_patch(
                gid, prop, value * minor_ratio if prop == "minor_length" else value
            )


def decimal_grid_interval(end):
    """Automatic 2/5/10 increments for a calibrated decimal axis starting at zero."""
    extent = Decimal(str(end))
    decade = Decimal(1).scaleb(extent.adjusted())
    fraction = extent / decade
    if fraction < Decimal("2.1"):
        step = decade / 5
    elif fraction < Decimal("4.5"):
        step = decade / 2
    elif fraction < 9:
        step = decade
    else:
        step = 2 * decade
    return float(step) or end


def radial_grid_interval(end, step, count=None):
    """A counted radius uses the nearest 1/2/5 increment; manual intervals span up to ten divisions."""
    if count is None and step > 0 and 1 <= end / step <= 10:
        return step
    if count is not None and count <= 2:
        return end
    if count is not None and count <= 10:
        target = Decimal(str(end)) / (count - 1)
        decade = Decimal(1).scaleb(target.adjusted())
        # For an exact midpoint the saved scale uses the larger increment.
        choices = (decade * i for i in (10, 5, 2, 1))
        return float(min(choices, key=lambda v: abs(v - target))) or end
    return decimal_grid_interval(end)


def angular_interval(schedule):
    """Return the displayed interval for a counted or stepped angular scale."""
    count = schedule.get("count")
    if count is None:
        return schedule["step"]
    if count == 2:
        return schedule["end"]
    if 2 < count <= schedule["max_intervals"]:
        interval = float(rounded_polar_interval(schedule["end"], 0.0, count - 1))
        if math.isfinite(interval) and interval > 0:
            return interval
    return schedule["automatic_step"]


def calibrated_angles(values, scale):
    sign = -1 if scale["clockwise"] else 1
    start = math.radians(scale["zero_deg"])
    return [start + sign * math.tau * ((v % scale["period"]) / scale["period"]) for v in values]


def histogram_digest(values, groups, spec):
    """The two input columns and bin grid jointly identify a count series."""
    return digest_of(
        [values, groups, spec["start"], spec["step"], spec["bins"], spec["group_index"]]
    )


def interval_segments(center, low, high, cap=None, *, horizontal=False):
    """Draw each interval at its observed position. Cap widths are in axis units."""

    def segment(a, b, c, d):
        return (b, a, d, c) if horizontal else (a, b, c, d)

    for i, (x, start, end) in enumerate(zip(center, low, high, strict=True)):
        if cap is None:
            yield segment(x, start, x, end)
        else:
            left, right = x - cap[i] / 2, x + cap[i] / 2
            yield segment(left, end, right, end)
            yield segment(x, end, x, start)
            yield segment(left, start, right, start)


def _offset_points(series, columns):
    coords = zip(columns[series["x"]], columns[series["y"]], series["point_offsets"], strict=True)
    for i, (x, y, (dx, dy)) in enumerate(coords):
        if x != "" and y != "":
            yield i, x + dx, y + dy


def marker_order(series, columns):
    """Keep ranks for blank worksheet rows, but send only painted ranks to the renderer."""
    spec = series["row_order"]
    if "point_offsets" not in series or "missing_rows" not in series:
        return spec
    return dict(spec, rows=[spec["rows"][i] for i, _, _ in _offset_points(series, columns)])


def series_coordinates(series, columns, axes=None):
    """Draw and measure the same projected centres while retaining all worksheet components."""
    if interval := series.get("interval"):
        data = {key: columns[name] for key, name in interval.items()}
        xs, ys = [], []
        for a, b, c, d in interval_segments(**data, horizontal="orientation" in series):
            if xs:
                xs.append(math.nan)
                ys.append(math.nan)
            xs.extend((a, c))
            ys.extend((b, d))
        return xs, ys
    xs, ys = columns[series["x"]], columns[series["y"]]
    if "point_offsets" in series:
        rows = list(_offset_points(series, columns))
        return [x for _, x, _ in rows], [y for _, _, y in rows]
    if axes and series.get("region", {}).get("shape") == "panel_span":
        from .chartregions import panel_corners

        return panel_corners(series, columns, axes["xlim"], axes["ylim"])
    if "row_x_start" in series:
        first = series["row_x_start"]
        return list(range(first, first + len(xs))), ys
    if grid := series.get("bar_volume", {}).get("cell_grid"):
        return matrix_positions(grid, "x"), columns[series["y"]]
    if (axes or {}).get("row_tick_labels", {}).get("x") == series["x"] and (
        solid_bar_plane(series) or _solid_top_line(series)
    ):
        return list(range(1, len(xs) + 1)), ys
    if series.get("missing_rows") == "close":
        points = []
        for ring in closed_paths(xs, ys):
            if points:
                points.append((math.nan, math.nan))
            points.extend(ring)
        return tuple(zip(*points, strict=True))
    if series.get("missing_rows") == "break" and series["kind"] == "line":
        # A non-finite vertex is Matplotlib's pen lift. Keep it inside the
        # artist so one logical curve keeps its GID and its worksheet rows.
        return [math.nan if x == "" else x for x in xs], [math.nan if y == "" else y for y in ys]
    if series.get("skip_missing") or "missing_rows" in series:
        points = [(x, y) for x, y in zip(xs, ys, strict=True) if x != "" and y != ""]
        return [x for x, _ in points], [y for _, y in points]
    if "percentile_guide" in series:
        x = boxstats.percentile(sorted(xs), series["percentile_guide"])
        return [x, x], [0, 1]
    if spec := series.get("histogram_normal"):
        return boxstats.histogram_normal(xs, spec)
    if spec := series.get("sample_histogram"):
        groups = columns.get(spec.get("group_column"))
        cache = spec.get("cache")
        if cache and cache["digest"] == histogram_digest(xs, groups, spec):
            return boxstats.count_coordinates(spec["start"], spec["step"], cache["counts"])
        return boxstats.histogram(xs, spec, limit=MAX_JSON_NODES, groups=groups)
    if "stored_box_summary" in series:
        # Each measured observation occupies the same group position. Older
        # panels stored one identical X cell per observation at import time.
        return [xs[0]] * len(ys), ys
    span = series.get("event_span", {})
    if "end_column" in span and axes:
        other = "y" if span["axis"] == "x" else "x"
        if axes.get("row_tick_labels", {}).get(other) == series[other]:
            rows = list(range(1, len(ys) + 1))
            return (xs, rows) if other == "y" else (rows, ys)
    if spec := series.get("radial_bars"):
        from . import chartbars

        seats = [i + 0.5 for i in range(len(xs))]
        grouped = chartbars.grouped_category_positions(
            seats, columns[spec["group_column"]], spec["gap_fraction"]
        )
        return [seat * math.tau / len(xs) for seat in grouped], ys
    if series.get("orientation") == "horizontal":
        if spec := series.get("grouped_intervals"):
            from . import chartbars

            if group := spec.get("group_column"):
                return xs, chartbars.grouped_category_positions(
                    point_positions(ys), columns[group], spec["gap_fraction"]
                )
            return xs, chartbars.grouped_rows(ys, spec["gap_fraction"])[0]
        return xs, point_positions(ys)
    if series.get("region", {}).get("shape") == "radar_polygon":
        return spoke_angles(len(xs)), ys
    if axes and axes.get("kind") == "polar":
        if scale := axes["polar"].get("angle_scale"):
            angles = calibrated_angles(xs, scale)
            return [t + (math.pi if r < 0 else 0) for t, r in zip(angles, ys, strict=True)], [
                abs(r) for r in ys
            ]
        if "angular_category" in axes["polar"]:
            categories = category_positions(xs)
            angles = spoke_angles(axes["polar"]["angular_period"])
            return [angles[(categories[v] - 1) % len(angles)] for v in xs], point_positions(ys)
        # PolarAxes clips negative radii. The source locates them on the
        # opposite ray, while its colour scale still sees the signed value.
        return [math.radians(t) + (math.pi if r < 0 else 0) for t, r in zip(xs, ys, strict=True)], [
            abs(r) for r in ys
        ]
    if "point_scale" in series and "ternary" not in series:
        return point_positions(xs), point_positions(ys)
    if names := series.get("row_groups", {}).get("profile_columns"):
        return xs * len(ys), [
            v for row in zip(*(columns[k] for k in names), strict=True) for v in row
        ]
    for field in ("quartile_box", "notched_box"):
        if field in series:
            spec = series[field]
            if peers := spec.get("width_samples"):
                spec = dict(
                    spec, width=spec["width"] * len(ys) / max(len(columns[k]) for k in peers)
                )
            cache = spec.get("cache")
            if spec["part"] == "summary":
                half = spec["width"] / 2
                left, right = xs[0] - half, xs[0] + half
                slots, values = [left, left, right, right], [ys[3], ys[1], ys[1], ys[3]]
            elif cache and digest_of(ys) == cache["digest"]:
                values = cache["values"]
                part = spec["part"]
                if part in ("body", "median"):
                    half = spec["width"] / 2
                    left, right = xs[0] - half, xs[0] + half
                    if part == "body":
                        slots = [left, right, right, left]
                        values = [values[0], values[0], values[1], values[1]]
                    else:
                        slots, values = [left, right], values * 2
                else:
                    if part == "lower":
                        values = values[::-1]
                    slots = [xs[0]] * len(values)
                    if part in ("lower", "upper") and values[0] == values[1]:
                        slots, values = [], []
            else:
                bins = spec.get("binning", {}).get("cache")
                if bins and digest_of(ys) != bins["digest"]:
                    bins = None
                slots, values = boxstats.box_coordinates(
                    spec, xs[0], ys, notched=field == "notched_box", cached_bins=bins
                )
            return (
                (values, slots)
                if series[field].get("orientation") == "horizontal"
                else (slots, values)
            )
    if "sample_means" in series:
        import statistics

        names = series["sample_means"]["columns"]
        means = {k: statistics.mean(columns[k]) for k in set(names)}
        return xs, [means[k] for k in names]
    if "ternary" not in series:
        return xs, ys
    projection = series["ternary"]
    zs = columns[projection["z"]]
    left, right = (xs, zs) if projection["x_vertex"] == "left" else (zs, xs)
    horizontal, vertical = [], []
    for a, b, c in zip(left, ys, right, strict=True):
        # Scaling first also handles finite weights whose sum would overflow.
        peak = max(a, b, c)
        if peak == 0:
            continue  # The row stays in the worksheet but has no location in the triangle.
        a, b, c = a / peak, b / peak, c / peak
        total = a + b + c
        horizontal.append((c + 0.5 * b) / total)
        vertical.append(b / total)
    return horizontal, vertical


def opacity_level(alpha, steps):
    """The nearest representable level, including the transparent and opaque endpoints."""
    return round(alpha * steps)


def _validate_dash_stroke(stroke, *, page_units=False):
    _keys(
        stroke,
        chartfields.PAGE_DASH_STROKE_KEYS if page_units else chartfields.DASH_STROKE_KEYS,
        "dash stroke",
    )
    if "unit_pt" in stroke and not 0.001 <= _finite(stroke["unit_pt"], "drawing unit") <= 72:
        raise ChartModelError("chart_model_invalid", "invalid dash drawing unit")
    patterns = stroke.get("patterns")
    _keys(patterns, chartfields.DASH_STYLES_KEYS, "dash styles")
    if (
        not patterns
        or stroke.get("capstyle") not in chartfields.DASH_CAPSTYLE_VALUES
        or any(
            not isinstance(d, list)
            or not 2 <= len(d) <= 32
            or len(d) % 2
            or any(_finite(v, "dash length") <= 0 for v in d)
            for d in patterns.values()
        )
    ):
        raise ChartModelError("chart_model_invalid", "invalid dash stroke")


def _validate_gridlines(groups, *, projected, base_ticks):
    _keys(
        groups,
        chartfields.DEPTH_TICK_GROUP_KEYS
        if base_ticks
        else chartfields.PROJECTED_GRID_KEYS
        if projected
        else chartfields.TICK_GROUP_KEYS,
        "axes.gridlines",
    )
    for name, line in groups.items():
        _validate_grid_pen(line, f"axes.gridlines.{name}")


def drawing_coordinate_in_bounds(value, lo=0, hi=1):
    """Limit drawing endpoints in fractions of their frame, even on reversed axes."""
    return hi != lo and -100 <= (value - lo) / (hi - lo) <= 100


def _validate_grid_pen(line, where):
    _keys(line, chartfields.GRID_PEN_KEYS, where)
    if (
        type(line.get("visible")) is not bool
        or not _is_rgb(line.get("color"))
        or line.get("linestyle") not in chartfields.GRID_LINESTYLE_VALUES
        or _finite(line.get("linewidth"), where) < 0
    ):
        raise ChartModelError("chart_model_invalid", where)


def _validate_band_end_labels(axis, sources):
    where = "axes.band_end_labels"
    group = axis["band_end_labels"]
    _keys(group, chartfields.BAND_END_LABELS_KEYS, where)
    offset = group.get("offset_em")
    items = group.get("items")
    if (
        not axis.get("depth_projection", {}).get("camera")
        or not isinstance(items, list)
        or not items
        or len(items) > len(sources)
        or not 0 < _finite(group.get("fontsize"), where) <= 512
        or not isinstance(offset, list)
        or len(offset) != 2
        or any(abs(_finite(v, where)) > 328 for v in offset)
        or not (group.get("color") == "auto" or _is_rgb(_str(group.get("color"), where)))
        or any(type(group.get(k)) is not bool for k in ("bold", "white_out"))
    ):
        raise ChartModelError("chart_model_invalid", where)
    attached = set()
    for item in items:
        _keys(item, chartfields.BAND_END_LABEL_KEYS, where)
        sid = _str(item.get("series_end"), where)
        source = sources.get(sid)
        if (
            not source
            or not source.get("to_axis_floor")
            or source["axes"] != axis["id"]
            or sid in attached
            or type(item.get("visible")) is not bool
            or not isinstance(item.get("text"), str)
        ):
            raise ChartModelError("chart_model_invalid", where)
        ink = item.get("ink_series")
        if (group["color"] == "auto") != (ink is not None) or (
            ink is not None and sources.get(_str(ink, where), {}).get("kind") != "line"
        ):
            raise ChartModelError("chart_model_invalid", where)
        attached.add(sid)


def _validate_spatial_grid(grid, camera):
    where = "axes.spatial_major_grid"
    if not isinstance(grid, dict):
        raise ChartModelError("chart_model_invalid", where)
    _validate_grid_pen({k: v for k, v in grid.items() if k != "projection"}, where)
    if "projection" not in grid:
        return
    placement = grid["projection"]
    _keys(placement, chartfields.GRID_PROJECTION_KEYS, where)
    if "dash_stroke" in placement:
        _validate_dash_stroke(placement["dash_stroke"])
    faces = placement.get("faces")
    if (
        any(
            key in camera
            for key in ("back_planes", "floor_plane", "base_xy_axes", "floor_axes", "z_grid_faces")
        )
        or not isinstance(faces, list)
        or not faces
        or any(f not in chartfields.PROJECTED_GRID_FACE_VALUES for f in faces)
        or len(set(faces)) != len(faces)
        or ("sections" in faces) != bool(camera["planes"])
        or type(placement.get("depth")) is not bool
        or placement["depth"]
        and faces == ["sections"]
        or "depth_color" in placement
        and (not placement["depth"] or not _is_rgb(placement["depth_color"]))
    ):
        raise ChartModelError("chart_model_invalid", where)


def _validate_image_spec(spec):
    _keys(spec, chartfields.IMAGE_SPEC_KEYS, "image_spec")
    _validate_color_scale(spec)
    if "colorbar_tick_count" in spec:
        count = spec["colorbar_tick_count"]
        if (
            type(count) is not int
            or not 2 <= count <= 1024
            or "colorbar_ticks" in spec
            or "colorbar_rect" not in spec
        ):
            raise ChartModelError("chart_model_invalid", "invalid numeric colour scale tick count")
    if "masked_value" in spec:
        _finite(spec["masked_value"], "masked image value")
    if "cell_gaps" in spec:
        gaps = spec["cell_gaps"]
        if (
            "cell_groups" in spec
            or not isinstance(gaps, list)
            or len(gaps) != 2
            or any(not 0 <= _finite(v, "cell gap fraction") < 1 for v in gaps)
        ):
            raise ChartModelError("chart_model_invalid", "invalid matrix cell spacing")
    extent = spec.get("extent")
    if not isinstance(extent, list) or len(extent) != 4:
        raise ChartModelError("chart_model_invalid", "image extent needs four numbers")
    for v in extent:
        _finite(v, "extent")
    if extent[0] == extent[1] or extent[2] == extent[3]:
        raise ChartModelError("chart_model_invalid", "degenerate image")


def _validate_markers(markers, *, line=False):
    if not isinstance(markers, list) or not 1 <= len(markers) <= 1024:
        raise ChartModelError("chart_model_invalid", "invalid plot markers")
    for marker in markers:
        _keys(marker, chartfields.GROUP_MARKER_KEYS, "group marker")
        if not line and ("stroke_cap" in marker or "stroke_join" in marker):
            raise ChartModelError("chart_model_invalid", "group marker stroke style")
        if (
            "stroke_join" in marker and marker["stroke_join"] not in chartfields.STROKE_JOIN_VALUES
        ) or ("stroke_cap" in marker and marker["stroke_cap"] not in chartfields.LINE_CAP_VALUES):
            raise ChartModelError("chart_model_invalid", "invalid marker pen")
        if "offset_x" in marker and abs(_finite(marker["offset_x"], "marker offset")) > 10:
            raise ChartModelError("chart_model_invalid", "invalid horizontal marker offset")
        if "stem_bounds" in marker:
            bounds = marker["stem_bounds"]
            if (
                not isinstance(bounds, list)
                or len(bounds) != 2
                or not (
                    -10
                    <= _finite(bounds[0], "lower arm")
                    <= 0
                    <= _finite(bounds[1], "upper arm")
                    <= 10
                )
            ):
                raise ChartModelError("chart_model_invalid", "invalid marker stem bounds")
        native = "stroke_cap" in marker and marker.get("shape") in ("+", "x")
        stroked = (
            not native
            and marker.get("shape") in chartfields.STROKED_MARKER_SHAPE_VALUES
            or (marker.get("shape") == "*" and "stroke_width" in marker)
        )
        if "interior" in marker:
            if (
                not line
                or marker["interior"] not in chartfields.MARKER_INTERIOR_VALUES
                or marker.get("shape") not in chartfields.INTERIOR_MARKER_SHAPE_VALUES
            ):
                raise ChartModelError("chart_model_invalid", "invalid plot marker interior")
            stroked = True
        if stroked != ("stroke_width" in marker) or (
            stroked and not 0 < _finite(marker["stroke_width"], "symbol pen") <= 1
        ):
            raise ChartModelError("chart_model_invalid", "invalid plot marker pen")
        if "min_stroke" in marker and not (
            stroked and 0 < _finite(marker["min_stroke"], "symbol pen floor") <= 1
        ):
            raise ChartModelError("chart_model_invalid", "invalid plot marker pen")
        if (
            (
                not native
                and not stroked
                and marker.get("shape") not in chartfields.FILLED_MARKER_SHAPE_VALUES
            )
            or any(not 0 < _finite(marker.get(k), k) <= 10 for k in ("width", "height"))
            or abs(_finite(marker.get("offset_y"), "marker offset")) > 10
        ):
            raise ChartModelError("chart_model_invalid", "invalid plot marker")


def _validate_chord(sr, columns, axis, *, projected, sole_series):
    from . import chartchords

    _keys(sr, chartfields.CHORD_SERIES_KEYS, "chord series")
    spec = sr.get("chord")
    _keys(spec, chartfields.CHORD_KEYS, "chord")
    if (
        sr["kind"] != "chord"
        or axis.get("kind", "numeric") != "numeric"
        or projected
        or axis["xscale"] != "linear"
        or axis["yscale"] != "linear"
        or not sole_series
        or not 0 < _finite(spec.get("radius"), "chord radius") <= 10
        or not 0 < _finite(spec.get("thickness"), "chord thickness") < 1
        or not 0 <= _finite(spec.get("start_angle"), "chord start") < 360
        or not 0 <= _finite(spec.get("gap_angle"), "chord gap") < 360
        or not 0 < _finite(spec.get("tick_step"), "chord step")
        or any(not 0 < _finite(spec.get(k), k) <= 512 for k in ("label_fontsize", "tick_fontsize"))
        or not 0 <= _finite(spec.get("edgewidth"), "chord outline") <= 512
        or any(not 0 <= _finite(spec.get(k), k) <= 1 for k in ("link_alpha", "node_alpha"))
    ):
        raise ChartModelError("chart_model_invalid", "invalid chord sector or pen settings")
    _str(spec.get("fontfamily"), "chord font")
    inks = spec.get("colors")
    if (
        not isinstance(inks, list)
        or not 1 <= len(inks) <= 1024
        or not all(_is_rgb(c) for c in inks)
    ):
        raise ChartModelError("chart_model_invalid", "invalid chord node brushes")
    scale = spec.get("scale")
    _keys(scale, chartfields.PALETTE_KEYS, "chord colour scale")
    _validate_palette(scale)
    keys = [
        _str(v, "chord worksheet column")
        for v in (sr.get("x"), sr.get("y"), spec.get("weight"), spec.get("color_column"))
    ]
    if len(set(keys)) != 4 or any(k not in columns for k in keys):
        raise ChartModelError("chart_data_invalid", "unresolved chord data columns")
    xs, ys, weights, signed = (columns[k] for k in keys)
    if (
        not 1 <= len(xs) <= 16384
        or len({len(xs), len(ys), len(weights), len(signed)}) != 1
        or any(not isinstance(v, str) or not v for col in (xs, ys) for v in col)
        or any(type(v) not in (float, int) for col in (weights, signed) for v in col)
    ):
        raise ChartModelError("chart_data_invalid", "unaligned chord endpoint rows")
    try:
        chartchords.layout(xs, ys, weights, 0, math.radians(spec["gap_angle"]))
    except (ValueError, OverflowError) as exc:
        raise ChartModelError("chart_data_invalid", str(exc)) from exc


def _validate_square_cells(series, columns, axes):
    cells = series["square_cells"]
    _keys(cells, chartfields.SQUARE_CELLS_KEYS, "square cells")
    if (
        series["kind"] != "scatter"
        or axes.get("kind", "numeric") != "numeric"
        or axes["xscale"] != "linear"
        or axes["yscale"] != "linear"
        or series.keys() - chartfields.SQUARE_CELL_SERIES_KEYS
        or not isinstance(series.get("style", {}), dict)
        or series.get("style", {}).keys() - chartfields.ALPHA_STYLE_KEYS
        or _finite(cells.get("width_x"), "square width") < 0
        or not 0.001 <= _finite(cells.get("unit_pt"), "page unit") <= 72
        or _finite(cells.get("edgewidth"), "square outline width") < 0
        or cells.get("fill") not in chartfields.SQUARE_CELL_FILL_VALUES
    ):
        raise ChartModelError("chart_model_invalid", "invalid square symbol layer")
    if cells.get("edgecolor") != "none":
        _validate_scale_pen(cells.get("edgecolor"))
    label = cells.get("label")
    _keys(label, chartfields.SQUARE_LABEL_KEYS, "square label")
    if (
        label.get("anchor") not in chartfields.SQUARE_LABEL_ANCHOR_VALUES
        or not 0 < _finite(label.get("fontsize"), "label size") <= 512
        or not _str(label.get("fontfamily"), "label typeface")
        or label.get("fontweight") not in chartfields.FONT_WEIGHT_VALUES
        or not isinstance(label.get("offset_pt"), list)
        or len(label["offset_pt"]) != 2
    ):
        raise ChartModelError("chart_model_invalid", "invalid square label")
    for v in label["offset_pt"]:
        _finite(v, "label offset")
    if label.get("color") != "contrast":
        _validate_scale_pen(label.get("color"))
    if ("scale" in cells) != (cells["fill"] == "scale" or label["color"] == "contrast"):
        raise ChartModelError("chart_model_invalid", "unresolved square symbol palette")
    if any(not isinstance(series.get(k), str) or series[k] not in columns for k in ("x", "y")):
        raise ChartModelError("chart_data_invalid", "missing square coordinates")
    n = len(columns[series["x"]])
    if not n or any(
        len(columns[k]) != n or any(type(v) not in (int, float) for v in columns[k])
        for k in (series["x"], series["y"])
    ):
        raise ChartModelError("chart_data_invalid", "invalid square coordinates")
    if not 0 < len(columns.get(_str(label.get("column"), "label column"), [])) <= n:
        raise ChartModelError("chart_data_invalid", "unaligned square labels")
    if "scale" in cells:
        scale = cells["scale"]
        _keys(scale, chartfields.SQUARE_PALETTE_KEYS, "square palette")
        _validate_color_scale(scale)
        if "missing_color" not in scale:
            raise ChartModelError("chart_model_invalid", "missing square fill")
        values = columns.get(_str(scale.get("column"), "colour column"), [])
        if not 0 < len(values) <= n or any(v != "" and type(v) not in (int, float) for v in values):
            raise ChartModelError("chart_data_invalid", "unaligned square colours")
    if "cbar_node" in series and "colorbar_rect" not in cells.get("scale", {}):
        raise ChartModelError("chart_model_invalid", "unbound square colour scale")


def _validate_scale_pen(color):
    if not _is_rgb(_str(color, "colour scale pen")):
        raise ChartModelError("chart_model_invalid", "invalid colour scale pen colour")


def _validate_sector_rows(label, row_count):
    sizes = [label.get("fontsize")]
    rows = label.get("rows", {})
    if not isinstance(rows, dict) or len(rows) > row_count:
        raise ChartModelError("chart_model_invalid", "invalid sector labels")
    for row, style in rows.items():
        if (
            not isinstance(row, str)
            or not re.fullmatch(r"0|[1-9][0-9]{0,6}", row)
            or int(row) >= row_count
        ):
            raise ChartModelError("chart_model_invalid", "invalid sector label row")
        if style is None:
            continue
        _keys(style, chartfields.SECTOR_LABEL_STYLE_KEYS, "sector label override")
        if any(key in style and type(style[key]) is not bool for key in ("bold", "italic")):
            raise ChartModelError("chart_model_invalid", "invalid sector label font style")
        if "fontfamily" in style:
            _str(style["fontfamily"], "sector label font family")
        if "fontsize" in style:
            sizes.append(style["fontsize"])
        if (
            ("text" in style and (not isinstance(style["text"], str) or len(style["text"]) > 8192))
            or ("color" in style and not _is_rgb(_str(style["color"], "sector label ink")))
            or ("visible" in style and type(style["visible"]) is not bool)
        ):
            raise ChartModelError("chart_model_invalid", "invalid sector label style")
    if any(not 0 < _finite(size, "sector label fontsize") <= 1000 for size in sizes):
        raise ChartModelError("chart_model_invalid", "invalid sector label font size")


def _validate_color_scale(spec):
    _validate_palette(spec)
    if "colorbar_title" in spec and not isinstance(spec["colorbar_title"], str):
        raise ChartModelError("chart_model_invalid", "invalid colour scale title")
    if ("colorbar_rect" in spec) != ("colorbar_title" in spec):
        raise ChartModelError("chart_model_invalid", "incomplete image colour scale")
    if "colorbar_style" in spec:
        style = spec["colorbar_style"]
        _keys(style, chartfields.COLOUR_SCALE_STYLE_KEYS, "colour scale style")
        if not style or "colorbar_rect" not in spec:
            raise ChartModelError("chart_model_invalid", "colour scale style needs a scale")
        if "label_cell" in style:
            cell = style["label_cell"]
            _keys(cell, chartfields.COLOUR_SCALE_CELL_KEYS, "colour scale cell")
            if (
                not 1e-6 <= _finite(cell.get("unit_pt"), "cell unit") <= 1e4
                or any(
                    not 0 <= _finite(cell.get(key), key) <= 65535 or int(cell[key]) != cell[key]
                    for key in ("strip_percent", "pad_percent")
                )
                or type(cell.get("include_leading", True)) is not bool
                or (
                    "center_end_labels" in cell
                    and (
                        type(cell["center_end_labels"]) is not bool
                        or "horizontal_endcap_pt" not in spec
                    )
                )
                or not cell["strip_percent"]
                or not 0 < _finite(cell.get("em_scale", 1), "font grid scale") <= 100
                or ("top_pt" in cell) != bool(spec.get("horizontal_endcap_pt"))
                or (
                    "left_tick_scale" in cell
                    and (
                        not isinstance(style.get("edges"), dict)
                        or "left" not in style["edges"]
                        or not 0 < _finite(cell["left_tick_scale"], "left tick scale") <= 100
                    )
                )
            ):
                raise ChartModelError("chart_model_invalid", "invalid colour scale cell")
            if "top_pt" in cell:
                _finite(cell["top_pt"], "colour scale top")
        if "layer_anchor" in style:
            anchor = style["layer_anchor"]
            _keys(anchor, chartfields.COLOUR_SCALE_ATTACHMENT_KEYS, "colour scale attachment")
            for key in ("x", "y", "height", "unit_pt"):
                _finite(anchor.get(key), "colour scale attachment")
            edges = style.get("edges")
            horizontal = isinstance(edges, dict) and "top" in edges
            if (
                ("width" in anchor) != horizontal
                or _finite(anchor.get("width", 1), "colour scale attachment") <= 0
                or min(anchor["height"], anchor["unit_pt"]) <= 0
                or "horizontal_endcap_pt" in spec
            ):
                raise ChartModelError("chart_model_invalid", "invalid colour scale attachment")
        if "minus_sign" in style and (
            ("colorbar_significant_digits" not in spec and "colorbar_decimal_places" not in spec)
            or style["minus_sign"] not in chartfields.MINUS_SIGN_VALUES
        ):
            raise ChartModelError("chart_model_invalid", "invalid colour scale minus sign")
        if "title" in style:
            title = style["title"]
            _keys(title, chartfields.COLOUR_SCALE_TITLE_KEYS, "colour scale title")
            if "cell" in title:
                cell = title["cell"]
                _keys(cell, chartfields.COLOUR_SCALE_TITLE_CELL_KEYS, "colour scale title cell")
                offset = cell.get("offset")
                if (
                    not 1e-6 <= _finite(cell.get("unit_pt"), "title unit") <= 1e4
                    or not 0 < _finite(cell.get("em_scale", 1), "title grid scale") <= 100
                    or not isinstance(offset, list)
                    or len(offset) != 2
                    or any(abs(_finite(n, "title offset")) > 100 for n in offset)
                ):
                    raise ChartModelError(
                        "chart_model_invalid", "invalid colour scale title offset"
                    )
            if "side" in title and title["side"] not in chartfields.SCALE_TITLE_SIDE_VALUES:
                raise ChartModelError("chart_model_invalid", "invalid colour scale title side")
            _str(title.get("fontfamily"), "colour scale title font")
            _validate_scale_pen(title.get("color"))
            if (
                _finite(title.get("fontsize"), "title size") <= 0
                or _finite(title.get("gap"), "title gap") < 0
            ):
                raise ChartModelError(
                    "chart_model_invalid", "invalid colour scale title dimensions"
                )
        if "label_fontfamily" in style:
            _str(style["label_fontfamily"], "colour scale label font")
        if "outline_color" in style:
            _validate_scale_pen(style["outline_color"])
        if "outline_visible" in style and type(style["outline_visible"]) is not bool:
            raise ChartModelError("chart_model_invalid", "invalid colour scale outline visibility")
        for prop in ("outline_width", "label_pad"):
            if prop in style and _finite(style[prop], prop) < 0:
                raise ChartModelError("chart_model_invalid", "negative colour scale dimension")
        if "edges" in style:
            edges = style["edges"]
            _keys(edges, chartfields.SIDES_KEYS, "colour scale edges")
            if edges.keys() not in (
                set(chartfields.VERTICAL_SIDES_KEYS),
                set(chartfields.HORIZONTAL_SIDES_KEYS),
            ):
                raise ChartModelError("chart_model_invalid", "incomplete colour scale edges")
            for edge in edges.values():
                _keys(edge, chartfields.COLOUR_SCALE_EDGE_KEYS, "colour scale edge")
                if (
                    type(edge.get("visible")) is not bool
                    or type(edge.get("labels")) is not bool
                    or edge.get("direction") not in chartfields.SCALE_EDGE_DIRECTION_VALUES
                ):
                    raise ChartModelError("chart_model_invalid", "invalid colour scale edge")
                _validate_scale_pen(edge.get("color"))
                if any(_finite(edge.get(k), k) < 0 for k in ("width", "length")):
                    raise ChartModelError(
                        "chart_model_invalid", "negative colour scale tick dimension"
                    )
    if "colorbar_significant_digits" in spec:
        digits = spec["colorbar_significant_digits"]
        if "colorbar_rect" not in spec or type(digits) is not int or not 1 <= digits <= 15:
            raise ChartModelError("chart_model_invalid", "invalid colour scale tick precision")
    if "colorbar_decimal_places" in spec:
        places = spec["colorbar_decimal_places"]
        if (
            "colorbar_rect" not in spec
            or "colorbar_significant_digits" in spec
            or type(places) is not int
            or not 0 <= places <= 15
        ):
            raise ChartModelError("chart_model_invalid", "invalid fixed colour scale precision")
    if "colorbar_trim_zeros" in spec and (
        type(spec["colorbar_trim_zeros"]) is not bool or "colorbar_decimal_places" not in spec
    ):
        raise ChartModelError("chart_model_invalid", "trimming requires decimal places")
    if "colorbar_ticks" in spec:
        ticks = spec["colorbar_ticks"]
        if not isinstance(ticks, list) or not ticks or "colorbar_rect" not in spec:
            raise ChartModelError("chart_model_invalid", "invalid colour scale ticks")
        levels = set(spec["levels"])
        for i, tick in enumerate(ticks):
            if _finite(tick, "colour scale tick") not in levels or (i and tick <= ticks[i - 1]):
                raise ChartModelError("chart_model_invalid", "invalid colour scale tick boundary")
    if "colorbar_extend" in spec and (
        "colorbar_rect" not in spec
        or spec["colorbar_extend"] not in chartfields.COLORBAR_EXTEND_VALUES
    ):
        raise ChartModelError("chart_model_invalid", "invalid colour scale extensions")
    if "colorbar_rect" in spec:
        rect = spec["colorbar_rect"]
        if not isinstance(rect, list) or len(rect) != 4:
            raise ChartModelError("chart_model_invalid", "colour scale needs four bounds")
        for v in rect:
            _finite(v, "colorbar_rect")
        if min(rect[2:]) <= 0:
            raise ChartModelError("chart_model_invalid", "degenerate colour scale")

    if "horizontal_endcap_pt" in spec:
        cap = _finite(spec["horizontal_endcap_pt"], "colour scale endcap")
        rect = spec.get("colorbar_rect")
        if (
            rect is None
            or not 0 <= cap < rect[2] / 2
            or "colorbar_extend" not in spec
            or spec.get("colorbar_ticks") != [spec["levels"][0], spec["levels"][-1]]
            or "edges" in (spec.get("colorbar_style") or {})
        ):
            raise ChartModelError("chart_model_invalid", "invalid horizontal colour scale")


def _validate_palette(spec):
    for key in ("under", "over", "missing_color"):
        value = spec.get(key, "none")
        if value != "none" and not _is_rgb(value):
            raise ChartModelError("chart_model_invalid", f"image_spec.{key} must be a fill colour")
    if "palette" in spec:
        _str(spec["palette"], "image_spec.palette")
    levels, colors = spec.get("levels"), spec.get("colors")
    if (
        not isinstance(colors, list)
        or not 1 <= len(colors) <= 1024
        or not isinstance(levels, list)
        or len(levels) != len(colors) + 1
        or not all(_is_rgb(c) for c in colors)
    ):
        raise ChartModelError("chart_model_invalid", "invalid image colour intervals")
    for v in levels:
        _finite(v, "levels")
    if any(b <= a for a, b in zip(levels, levels[1:])):
        raise ChartModelError("chart_model_invalid", "unordered image colour intervals")


_GRID_FORMAT = {"float32le": "f", "float64le": "d"}
GRID_CELL_BYTES = {key: struct.calcsize("<" + fmt) for key, fmt in _GRID_FORMAT.items()}


def float_grid_row(values, encoding="float32le"):
    """Keep the source precision. A quiet NaN represents a missing cell."""
    return base64.b64encode(
        struct.pack(
            f"<{len(values)}{_GRID_FORMAT[encoding]}",
            *(math.nan if v is None else v for v in values),
        )
    ).decode("ascii")


def decode_float_row(row, max_cells, encoding="float32le"):
    width = GRID_CELL_BYTES[encoding]
    if not isinstance(row, str) or len(row) > 4 * ((width * max_cells + 2) // 3):
        raise ChartModelError("chart_data_invalid", "oversized packed matrix")
    try:
        data = base64.b64decode(row, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ChartModelError("chart_data_invalid", "invalid packed matrix row") from exc
    if (
        not data
        or len(data) % width
        or len(data) // width > max_cells
        or base64.b64encode(data).decode("ascii") != row
    ):
        raise ChartModelError("chart_data_invalid", "invalid packed row length or encoding")
    cells = []
    for (value,) in struct.iter_unpack("<" + _GRID_FORMAT[encoding], data):
        if math.isinf(value):
            raise ChartModelError("chart_data_invalid", "infinite packed matrix cell")
        cells.append(None if math.isnan(value) else value)
    return cells


def _decoded_rows(grid):
    rows = grid.get("values")
    encoding = grid["encoding"]
    if (
        not isinstance(encoding, str)
        or encoding not in _GRID_FORMAT
        or not isinstance(rows, list)
        or not rows
    ):
        raise ChartModelError("chart_data_invalid", "invalid matrix encoding")
    limit = MAX_JSON_NODES // len(rows)
    return (decode_float_row(row, limit, encoding) for row in rows)


def grid_values(grid):
    """Expose the same numeric matrix for dense JSON rows and packed binary rows."""
    return list(_decoded_rows(grid)) if "encoding" in grid else grid.get("values")


def _validate_grids(grids) -> tuple[dict[str, int], set[str]]:
    """Keep dimensions and missing-cell flags without decoding any row twice."""
    widths = {}
    missing = set()
    for name, grid in grids.items():
        _str(name, "grid name")
        _keys(grid, chartfields.GRID_KEYS, f"grids[{name!r}]")
        values = grid.get("values")
        if not isinstance(values, list) or not values:
            raise ChartModelError("chart_data_invalid", f"grid {name!r} must be non-empty")
        width = None
        rows = _decoded_rows(grid) if "encoding" in grid else values
        for r, row in enumerate(rows):
            if not isinstance(row, list) or not row:
                raise ChartModelError(
                    "chart_data_invalid", f"grid {name!r} row {r} must be non-empty"
                )
            if width is None:
                width = len(row)
            elif len(row) != width:
                raise ChartModelError("chart_data_invalid", f"grid {name!r} row {r} ragged")
            if None in row:
                missing.add(name)
            if "encoding" in grid:
                continue  # decode_float_row has already checked every binary cell.
            where = f"grid {name!r}[{r}]"
            for c, v in enumerate(row):
                if v is not None:
                    _finite(v, where, c)

        widths[name] = width
        if "labels" in grid:
            labels = grid["labels"]
            if (
                not isinstance(labels, list)
                or len(labels) != len(values)
                or any(
                    not isinstance(row, list)
                    or len(row) != width
                    or any(not isinstance(v, str) or any(c in v for c in "\t\r\n\0") for v in row)
                    for row in labels
                )
            ):
                raise ChartModelError(
                    "chart_data_invalid", "cell labels must match the numeric grid"
                )
    return widths, missing


def _validate_contour_axes(series, axis, grid, width):
    spec = series["image_spec"]
    coordinates = spec["contour_axes"]
    if (
        not isinstance(coordinates, list)
        or len(coordinates) != 2
        or axis.get("kind", "numeric") != "numeric"
        or axis["xscale"] != "linear"
        or "height_surface" in series
        or {"masked_value", "cell_groups", "cell_gaps"}.intersection(spec)
        or "labels" in grid
    ):
        raise ChartModelError("chart_model_invalid", "invalid contour grid geometry")
    for i, count in enumerate((width, len(grid["values"]))):
        samples = coordinates[i]
        if (
            not isinstance(samples, list)
            or len(samples) != count
            or count < 2
            or [samples[0], samples[-1]] != spec["extent"][2 * i : 2 * i + 2]
            or any(
                _finite(a, "grid coordinate") >= _finite(b, "grid coordinate")
                for a, b in zip(samples, samples[1:])
            )
        ):
            raise ChartModelError("chart_model_invalid", "inconsistent contour coordinates")


def _validate_cell_groups(spec, grid, columns, width):
    height = len(grid["values"])
    groups = spec["cell_groups"]
    _keys(groups, chartfields.CELL_GROUPS_KEYS, "cell_groups")
    if groups.get("edge_segments", True) is not True:
        raise ChartModelError("chart_model_invalid", "invalid cell edge drawing")
    if "triangle" in groups and (
        groups["triangle"] not in chartfields.CELL_TRIANGLE_VALUES or height != width
    ):
        raise ChartModelError("chart_model_invalid", "a triangular matrix requires a square grid")
    if "value_label_decimals" in groups:
        decimals = groups["value_label_decimals"]
        if type(decimals) is not int or not 0 <= decimals <= 15 or "labels" in grid:
            raise ChartModelError("chart_model_invalid", "invalid numeric cell labels")
    if "value_label_size" in groups and (
        "value_label_decimals" not in groups
        or not 0 < _finite(groups["value_label_size"], "cell label size") <= 512
    ):
        raise ChartModelError("chart_model_invalid", "invalid numeric cell label size")
    if "label_columns" in groups:
        _keys(groups["label_columns"], chartfields.XY_KEYS, "cell label columns")
        if not groups["label_columns"]:
            raise ChartModelError("chart_model_invalid", "empty cell label columns")
    if not 0 <= _finite(groups.get("gap_fraction"), "gap fraction") < 1:
        raise ChartModelError("chart_model_invalid", "invalid group gap fraction")
    for axis, count in (("x", width), ("y", height)):
        labels = groups.get(axis)
        if isinstance(labels, str):
            labels = columns.get(labels)
        if not isinstance(labels, list) or len(labels) != count:
            raise ChartModelError("chart_model_invalid", "group labels differ from grid size")
        for label in labels:
            if isinstance(label, str):
                _str(label, "group label")
            else:
                _finite(label, "group label")
        if axis in groups.get("label_columns", {}):
            key = _str(groups["label_columns"][axis], "cell label column")
            names = columns.get(key, [])
            if len(names) != count or not all(isinstance(v, str) and v for v in names):
                raise ChartModelError("chart_model_invalid", "cell labels differ from grid size")


MAX_TABLE_CELLS = 4096


def _validate_matrix_columns(sr, spec, columns):
    grid = spec["cell_grid"]
    _keys(grid, chartfields.MATRIX_COLUMN_GRID_KEYS, "matrix column grid")
    shape = grid.get("shape")
    extent = grid.get("extent")
    if (
        not isinstance(shape, list)
        or len(shape) != 2
        or any(type(n) is not int or n < 2 for n in shape)
        or math.prod(shape) != len(columns[sr["y"]])
        or not isinstance(extent, list)
        or len(extent) != 4
        or any(
            type(v) not in (int, float) or not -sys.float_info.max <= v <= sys.float_info.max
            for v in extent
        )
        or extent[0] == extent[1]
        or extent[2] == extent[3]
        or sr["x"] != sr["y"]
        or spec["y_column"] != sr["y"]
        or any(k in spec for k in ("height_colors", "stack_by", "width_source", "depth_axis"))
        or "baseline_column" in sr
    ):
        raise ChartModelError("chart_data_invalid", "invalid matrix column coordinates")
    _keys(grid.get("scale"), chartfields.PALETTE_KEYS, "matrix column palette")
    _validate_palette(grid["scale"])
    if not 0 < _finite(grid.get("depth_fraction", 1), "matrix bar depth") <= 1:
        raise ChartModelError("chart_model_invalid", "invalid matrix bar depth")
    if "manual_bins" in grid:
        bins = grid["manual_bins"]
        _keys(bins, chartfields.XY_KEYS, "manual bin sources")
        for dim in "xy":
            axis = bins.get(dim)
            _keys(axis, chartfields.BINNING_AXIS_KEYS, "binning axis")
            key = axis.get("column")
            if not isinstance(key, str) or key == sr["y"] or key not in columns:
                raise ChartModelError("chart_data_invalid", "Missing binning observations")
            for value in columns[key]:
                _finite(value, "binning observation")
            _finite(axis.get("start"), "bin beginning")
            if _finite(axis.get("step"), "bin width") <= 0:
                raise ChartModelError("chart_model_invalid", "Invalid bin width")
        if len(columns[bins["x"]["column"]]) != len(columns[bins["y"]["column"]]):
            raise ChartModelError("chart_data_invalid", "Unpaired binning observations")


def create_model(*, axes, series, dataset, scene_digest, engine, **sections) -> dict:
    """Validate a newly decoded scene and compute its first data digest once.

    A model with a stored digest must go through validate_model instead.
    """
    if sections.keys() & {"schema", "rev", "data_digest"}:
        raise ChartModelError("chart_model_invalid", "a new model cannot supply stored identity")
    model = dict(
        schema=MODEL_SCHEMA,
        rev=1,
        axes=axes,
        series=series,
        dataset=dataset,
        scene_digest=scene_digest,
        engine=engine,
        **sections,
    )
    model["data_digest"] = digest_of(_validated_dataset(model))
    return model


def validate_model(model: Any) -> dict:
    """校验一份 ChartModel（就地返回它），失败抛 `ChartModelError`。"""
    payload = _validated_dataset(model)
    if _str(model.get("data_digest"), "model.data_digest") != digest_of(payload):
        raise ChartModelError(
            "chart_data_changed", "model.data_digest does not match model.dataset"
        )
    return model


def _index_series(series, axes_by_id):
    """Resolve forward references once, preserving source order for group and style owners."""
    sources = {}
    members = {key: [] for key in axes_by_id}
    for i, sr in enumerate(series):
        _keys(sr, chartfields.SERIES_KEYS, f"series[{i}]")
        s_id = _str(sr.get("id"), f"series[{i}].id")
        if not _ID_RE.fullmatch(s_id):
            raise ChartModelError("chart_model_invalid", f"series[{i}].id malformed")
        if s_id in axes_by_id or s_id in sources:
            raise ChartModelError("chart_duplicate_id", f"series id {s_id!r}")
        if sr.get("kind") not in SERIES_KINDS:
            raise ChartModelError(
                "chart_model_invalid", f"series[{i}].kind must be one of {SERIES_KINDS}"
            )
        if not isinstance(sr.get("axes"), str) or sr["axes"] not in axes_by_id:
            raise ChartModelError(
                "chart_model_invalid", f"series[{i}].axes {sr.get('axes')!r} is not a known axis"
            )
        _str(sr.get("node"), f"series[{i}].node")
        sources[s_id] = sr
        members[sr["axes"]].append(sr)
    return sources, members


def _validated_dataset(model: Any) -> dict:
    """Check the entire model and return the canonical dataset covered by its digest."""
    _keys(model, chartfields.MODEL_KEYS, "model")
    schema = _str(model.get("schema"), "model.schema")
    m = _MODEL_SCHEMA_RE.fullmatch(schema)
    if m is None:
        raise ChartModelError("chart_model_invalid", f"model.schema {schema!r} malformed")
    if Decimal(m.group(1)) > _SUPPORTED_MAJOR:
        raise ChartModelError("chart_model_unsupported", f"{schema} > /{_SUPPORTED_MAJOR}")
    rev = model.get("rev")
    if isinstance(rev, bool) or not isinstance(rev, int) or rev < 1:
        raise ChartModelError("chart_model_invalid", "model.rev must be a positive int")
    if "metric_compatible_fonts" in model and model["metric_compatible_fonts"] is not True:
        raise ChartModelError("chart_model_invalid", "model.metric_compatible_fonts must be true")
    if "default_fontfamily" in model:
        _str(model["default_fontfamily"], "model.default_fontfamily")
    if "line_step" in model and not 0 < _finite(model["line_step"], "model.line_step") <= 10:
        raise ChartModelError("chart_model_invalid", "model.line_step must be in (0, 10]")
    if "long_minus" in model and not isinstance(model["long_minus"], bool):
        raise ChartModelError("chart_model_invalid", "model.long_minus must be a boolean")
    if "tick_label_arms" in model:
        arms = model["tick_label_arms"]
        _keys(arms, ("outward", "inward"), "tick label arms")
        for side in ("outward", "inward"):
            if _finite(arms.get(side), "tick label arms") < 0:
                raise ChartModelError("chart_model_invalid", "negative tick label arms")

    axes_by_id = _validate_axes(model)
    available_titles = _validate_texts(model, axes_by_id)
    axes = model["axes"]
    dataset = model.get("dataset")
    _keys(dataset, chartfields.DATASET_KEYS, "model.dataset")
    # The renderer and editor both read this map, including {} for a matrix-only page.
    columns = dataset.get("columns")
    grids = dataset.get("grids", {})
    if not isinstance(columns, dict):
        raise ChartModelError("chart_model_invalid", "model.dataset.columns must be an object")
    if not isinstance(grids, dict):
        raise ChartModelError("chart_model_invalid", "model.dataset.grids must be an object")
    series = model.get("series")
    if not isinstance(series, list):
        raise ChartModelError("chart_model_invalid", "model.series must be a list")
    if bool(series) != bool(columns or grids):
        raise ChartModelError("chart_model_invalid", "Plot series and their dataset must agree")

    _validate_worksheet_links(model, columns)
    columns_with_gaps = _validate_columns(columns, series, model.get("tables"))
    sources, members_by_axis = _index_series(series, axes_by_id)
    _validate_axis_columns(axes, columns, sources, available_titles)
    _validate_column_views(model, columns)
    grid_widths, grids_with_gaps = _validate_grids(grids)
    _validate_tables(model, columns, axes_by_id)
    _validate_projection_labels(axes, columns)

    _validate_series(
        model, axes_by_id, sources, members_by_axis, columns_with_gaps, grid_widths, grids_with_gaps
    )
    _validate_row_order(series, columns, axes_by_id)
    _validate_axis_titles(axes, sources, columns)
    _validate_text_sources(model.get("texts", ()), sources, columns)
    _str(model.get("scene_digest"), "model.scene_digest")
    engine = model.get("engine")
    _keys(engine, chartfields.ENGINE_KEYS, "model.engine")
    for k in chartfields.ENGINE_KEYS:
        _str(engine.get(k), f"model.engine.{k}")
    _validate_series_order(axes, members_by_axis)

    digest_payload = {"columns": columns}
    if grids:
        digest_payload["grids"] = grids
    return digest_payload


def _validate_axes(model):
    axes = model.get("axes")
    if not isinstance(axes, list) or not axes:
        raise ChartModelError("chart_model_invalid", "model.axes must be a non-empty list")
    series_list = model.get("series")
    volume_axes = (
        {
            s["axes"]
            for s in series_list
            if isinstance(s, dict)
            and ("bar_volume" in s or "height_surface" in s or solid_bar_plane(s))
            and isinstance(s.get("axes"), str)
        }
        if isinstance(series_list, list)
        else set()
    )
    axes_by_id = {}
    paired_hosts = set()
    for i, ax in enumerate(axes):
        _keys(ax, chartfields.AXES_KEYS, f"axes[{i}]")
        if "collapse_hidden_columns" in ax and type(ax["collapse_hidden_columns"]) is not bool:
            raise ChartModelError("chart_model_invalid", "invalid column spacing policy")
        if "data_visible" in ax and type(ax["data_visible"]) is not bool:
            raise ChartModelError("chart_model_invalid", "invalid axes data visibility")
        if "rotation" in ax and (
            not -180 <= _finite(ax["rotation"], "axes rotation") <= 180
            or ax.get("kind", "numeric") != "numeric"
            or "right_y_of" in ax
            or "depth_projection" in ax
        ):
            raise ChartModelError("chart_model_invalid", "invalid Cartesian axes rotation")
        ax_id = _str(ax.get("id"), f"axes[{i}].id")
        if not _ID_RE.fullmatch(ax_id):
            raise ChartModelError("chart_model_invalid", f"axes[{i}].id malformed")
        if ax_id in axes_by_id:
            raise ChartModelError("chart_duplicate_id", f"axes id {ax_id!r}")
        if "spatial_titles" in ax:
            _validate_spatial_titles(ax)
        if "depth_projection" in ax:
            _validate_depth_projection(ax, has_volume=ax_id in volume_axes)
        _validate_axis_frame(ax)
        if "y_axis_side" in ax and (
            ax["y_axis_side"] not in chartfields.Y_AXIS_SIDE_VALUES or "right_y_of" in ax
        ):
            raise ChartModelError("chart_model_invalid", "invalid independent Y axis side")
        if "right_y_of" in ax:
            host_id = _str(ax["right_y_of"], "shared X host")
            host = axes_by_id.get(host_id)
            geometry = (
                "rect",
                "xlim",
                "xscale",
                "invert_x",
                "kind",
                "category_column",
                "categories",
            )
            if (
                host is None
                or host_id in paired_hosts
                or "right_y_of" in host
                or "depth_projection" in host
                and "camera" not in host["depth_projection"]
                or host.get("kind", "numeric") not in ("numeric", "categorical")
                or any(ax.get(k) != host.get(k) for k in geometry)
            ):
                raise ChartModelError("chart_model_invalid", "incompatible right Y axis")
            paired_hosts.add(host_id)
        axes_by_id[ax_id] = ax
        _validate_tick_spacing(ax)
        _validate_tick_appearance(ax)
        _validate_tick_anchors(ax)
        _validate_axis_kind(ax, i)
    return axes_by_id


def _validate_spatial_titles(ax):
    titles = ax["spatial_titles"]
    if (
        not isinstance(titles, list)
        or not 1 <= len(titles) <= 6
        or not isinstance(ax.get("depth_projection"), dict)
        or "camera" not in ax["depth_projection"]
    ):
        raise ChartModelError("chart_model_invalid", "spatial titles require a camera")
    for title in titles:
        _keys(title, chartfields.SPATIAL_TITLE_KEYS, "spatial title")
        if (
            title.get("axis") not in chartfields.SPATIAL_TITLE_AXIS_VALUES
            or not isinstance(title.get("text"), str)
            or type(title.get("visible")) is not bool
            or not 0 < _finite(title.get("fontsize"), "spatial title size") <= 32767
            or _finite(title.get("tick_gap"), "spatial tick clearance") < 0
        ):
            raise ChartModelError("chart_model_invalid", "invalid spatial title")
        if (
            "tick_fontsize" in title
            and not 0 < _finite(title["tick_fontsize"], "spatial tick font size") <= 32767
        ):
            raise ChartModelError("chart_model_invalid", "invalid spatial tick font size")
        _finite(title.get("rotation"), "spatial title rotation")
        sides = title.get("sides")
        offsets = title.get("offset_em")
        if (
            not isinstance(sides, list)
            or len(sides) != 2
            or not isinstance(offsets, list)
            or len(offsets) != 2
        ):
            raise ChartModelError("chart_model_invalid", "invalid spatial title anchor")
        if "orientation" in title:
            cam = ax["depth_projection"].get("camera")
            if not isinstance(cam, dict) or "spatial_ticks" not in cam:
                raise ChartModelError("chart_model_invalid", "missing spatial title plane")
            if "floor_axes" in cam:
                anchored = (
                    title["axis"] in ("x", "z")
                    and all(type(v) in (int, float) and v in (0, 1) for v in sides)
                    and sides[0 if title["axis"] == "x" else 1] == 0
                )
            else:
                anchored = sides.count("front") == sides.count("back") == 1
            if (
                title["orientation"] not in chartfields.SPATIAL_TITLE_ORIENTATION_VALUES
                or not anchored
            ):
                raise ChartModelError("chart_model_invalid", "invalid spatial title plane")
        for side in sides:
            if (
                side not in chartfields.CAMERA_SIDE_VALUES
                and not 0 <= _finite(side, "spatial axis position") <= 1
            ):
                raise ChartModelError("chart_model_invalid", "invalid spatial axis position")
        for offset in offsets:
            _finite(offset, "spatial title offset")
        if "worksheet_label" in title:
            _validate_caption_part(title["worksheet_label"])
            if "header" in title or "column" in title:
                raise ChartModelError("chart_model_invalid", "ambiguous spatial title column")
        if "header" in title or "column" in title:
            _str(title.get("column"), "spatial title column")
            if title.get("header") not in chartfields.WORKSHEET_HEADER_VALUES:
                raise ChartModelError("chart_model_invalid", "invalid spatial title header")


def _validate_depth_projection(ax, *, has_volume):
    projection = ax["depth_projection"]
    _keys(projection, chartfields.DEPTH_PROJECTION_KEYS, "depth projection")
    if "grid_planes" in projection:
        planes = projection["grid_planes"]
        if (
            not isinstance(planes, list)
            or any(p not in chartfields.GRID_PLANE_VALUES for p in planes)
            or len(set(planes)) != len(planes)
        ):
            raise ChartModelError("chart_model_invalid", "invalid depth grid planes")
    if "floor_fill" in projection and not _is_rgb(_str(projection["floor_fill"], "floor colour")):
        raise ChartModelError("chart_model_invalid", "invalid depth floor colour")
    titles = projection.get("plane_titles", {})
    if projection.get("labels_in_plane", True) is not True or not isinstance(titles, dict):
        raise ChartModelError("chart_model_invalid", "invalid depth plane labels")
    for centre in titles.values():
        if not isinstance(centre, list) or len(centre) != 2:
            raise ChartModelError("chart_model_invalid", "expected a title centre pair")
        for v in centre:
            _finite(v, "title centre")
    if "camera" in projection:
        _validate_camera(projection, has_volume)
    for field in ("limits",) if "camera" in projection else ("limits", "offset"):
        pair = projection.get(field)
        if not isinstance(pair, list) or len(pair) != 2:
            raise ChartModelError("chart_model_invalid", "expected two projection values")
        for v in pair:
            _finite(v, field)
    if "secondary_z" in projection:
        secondary = projection["secondary_z"]
        _keys(secondary, chartfields.SECONDARY_DEPTH_AXIS_KEYS, "secondary depth axis")
        limits = secondary.get("limits")
        sides = secondary.get("sides")
        if (
            "axis_edges" not in projection.get("camera", {})
            or (
                "minor_count" in secondary
                and (
                    "minor" not in projection["camera"].get("spatial_ticks", {})
                    or type(secondary["minor_count"]) is not int
                    or not 0 <= secondary["minor_count"] < MAX_MINOR_DIVISIONS
                )
            )
            or not isinstance(limits, list)
            or len(limits) != 2
            or not isinstance(sides, list)
            or len(sides) != 2
            or any(side not in chartfields.CAMERA_SIDE_VALUES for side in sides)
            or ("spatial_ticks" in projection["camera"] and sides.count("front") != 1)
        ):
            raise ChartModelError("chart_model_invalid", "invalid secondary depth axis")
        lower, upper = (_finite(v, "secondary limit") for v in limits)
        spacing = _finite(secondary.get("step"), "secondary step")
        if (
            lower >= upper
            or spacing <= 0
            or (upper - lower) / spacing > MAX_DEPTH_INTERVALS
            or not all(math.isfinite(v / spacing) for v in limits)
        ):
            raise ChartModelError("chart_model_invalid", "invalid secondary depth ticks")
    low, high = projection["limits"]
    step = _finite(projection.get("step"), "depth step")
    if (
        low >= high
        or not math.isfinite(high - low)
        or step <= 0
        or (high - low) / step > MAX_DEPTH_INTERVALS
        or not math.isfinite(low / step)
        or not math.isfinite(high / step)
        or ("source" in projection or "camera" not in projection)
        and projection.get("source") not in chartfields.WORKSHEET_HEADER_VALUES
        or ax.get("kind", "numeric") != "numeric"
        and not (ax.get("kind") == "categorical" and "camera" in projection and has_volume)
        or "y_stack" in ax
        or "right_y_of" in ax
    ):
        raise ChartModelError("chart_model_invalid", "invalid depth projection")
    if "edges" in projection:
        edges = projection["edges"]
        _keys(edges, chartfields.DEPTH_EDGES_KEYS, "depth edges")
        for side in ("near", "far"):
            edge = edges.get(side)
            _keys(edge, chartfields.DEPTH_EDGE_KEYS, "depth edge")
            if (
                type(edge.get("visible")) is not bool
                or any(not _is_rgb(_str(edge.get(k), k)) for k in ("color", "label_color"))
                or any(_finite(edge.get(k), k) < 0 for k in ("linewidth", "length", "label_size"))
            ):
                raise ChartModelError("chart_model_invalid", "invalid depth edge style")
            if "label_shift_em" in edge:
                shift = edge["label_shift_em"]
                if not isinstance(shift, list) or len(shift) != 2:
                    raise ChartModelError("chart_model_invalid", "invalid depth label shift")
                for value in shift:
                    _finite(value, "depth label shift")


def _validate_camera(projection, has_volume):
    cam = projection["camera"]
    _keys(cam, chartfields.ORTHOGRAPHIC_CAMERA_KEYS, "orthographic camera")
    if "z_grid_faces" in cam:
        faces = cam["z_grid_faces"]
        if (
            "axis_edges" not in cam
            or not isinstance(faces, list)
            or len(faces) > 2
            or any(f not in chartfields.Z_GRID_FACE_VALUES for f in faces)
            or len(set(faces)) != len(faces)
        ):
            raise ChartModelError("chart_model_invalid", "invalid height grid faces")
    if "floor_plane" in cam and cam["floor_plane"] not in chartfields.FLOOR_PLANE_VALUES:
        raise ChartModelError("chart_model_invalid", "invalid floor plane")
    if "side_wall" in cam and (cam["side_wall"] is not True or "back_planes" in cam):
        raise ChartModelError("chart_model_invalid", "invalid side wall")
    if "back_planes" in cam:
        faces = cam["back_planes"]
        _keys(faces, chartfields.CAMERA_BACKPLANES_KEYS, "camera backplanes")
        if (
            not faces
            or "axis_edges" not in cam
            or any(
                not isinstance(ink, str)
                or ink != "none"
                and not re.fullmatch(r"#[a-fA-F0-9]{8}", ink)
                for ink in faces.values()
            )
        ):
            raise ChartModelError("chart_model_invalid", "invalid camera backplanes")
    if "light" in cam:
        light = cam["light"]
        _keys(light, chartfields.DIRECTIONAL_LIGHT_KEYS, "directional light")
        for key, minimum in (("direction", -1), ("rgb", 0)):
            vector = light.get(key)
            if (
                not isinstance(vector, list)
                or len(vector) != 3
                or any(not minimum <= _finite(v, key) <= 1 for v in vector)
            ):
                raise ChartModelError("chart_model_invalid", "invalid spatial light")
        if not math.isclose(math.hypot(*light["direction"]), 1, abs_tol=1e-6):
            raise ChartModelError("chart_model_invalid", "invalid light direction")
    if "floor_axes" in cam:
        floor = cam["floor_axes"]
        _keys(floor, chartfields.FIXED_FLOOR_AXES_KEYS, "fixed floor axes")
        if (
            "axis_edges" in cam
            or "spatial_ticks" not in cam
            or "floor_plane" in cam
            or floor.get("x_labels") not in chartfields.FLOOR_X_LABELS_VALUES
            or any(
                not isinstance(floor.get(d), list)
                or len(floor[d]) != 2
                or any(v not in chartfields.FLOOR_SIDE_CONTENT_VALUES for v in floor[d])
                for d in "xz"
            )
            or not isinstance(floor.get("grid"), list)
            or any(d not in chartfields.FLOOR_GRID_VALUES for d in floor["grid"])
            or len(set(floor["grid"])) != len(floor["grid"])
            or type(floor.get("frame", False)) is not bool
        ):
            raise ChartModelError("chart_model_invalid", "invalid fixed floor axes")
        if "headers" in floor:
            headers = floor["headers"]
            if not isinstance(headers, list) or not 0 < len(headers) <= 1000:
                raise ChartModelError("chart_model_invalid", "invalid depth headers")
            for entry in headers:
                _keys(entry, chartfields.DEPTH_LABEL_KEYS, "depth label")
                if not all(
                    isinstance(entry.get(k), str) and entry[k] for k in ("column", "fallback")
                ):
                    raise ChartModelError("chart_model_invalid", "invalid depth label")
    if "axis_edges" in cam:
        edges = cam["axis_edges"]
        ticks = cam.get("spatial_ticks")
        pinned = isinstance(ticks, dict) and "edges" in ticks
        if (
            not isinstance(edges, list)
            or len(edges) != 3
            or any(
                not isinstance(pair, list)
                or len(pair) != 2
                or pair[0] not in chartfields.CAMERA_SIDE_VALUES
                or (
                    pair[1] not in chartfields.CAMERA_SIDE_VALUES
                    and not (pinned and type(pair[1]) in (float, int) and pair[1] in (0, 1))
                )
                for pair in edges
            )
        ):
            raise ChartModelError("chart_model_invalid", "invalid spatial axis edges")
    if "base_xy_axes" in cam and (
        cam["base_xy_axes"] is not True
        or "spatial_ticks" not in cam
        or "floor_axes" in cam
        or "axis_edges" in cam
    ):
        raise ChartModelError("chart_model_invalid", "invalid projected XY axes")
    if "spatial_ticks" in cam:
        _validate_spatial_ticks(cam, projection)
    if "depth_labels" in cam and type(cam["depth_labels"]) is not bool:
        raise ChartModelError("chart_model_invalid", "invalid depth label visibility")
    if "front_ticks" in cam:
        front = cam["front_ticks"]
        _keys(front, ("length", "clearance"), "front ticks")
        if cam.get("depth_labels") is not False or any(
            _finite(front.get(key), "front tick size") <= 0 for key in ("length", "clearance")
        ):
            raise ChartModelError("chart_model_invalid", "invalid front ticks")
    if "clip_margin" in cam and (
        "clip_volume" not in cam or _finite(cam["clip_margin"], "clip margin") < 0
    ):
        raise ChartModelError("chart_model_invalid", "invalid data clipping margin")
    if "marker_scale" in cam and (
        "clip_volume" not in cam or _finite(cam["marker_scale"], "marker scale") <= 0
    ):
        raise ChartModelError("chart_model_invalid", "invalid spatial marker scale")
    if "clip_volume" in cam:
        bounds = cam["clip_volume"]
        if (
            not isinstance(bounds, list)
            or len(bounds) != 3
            or not all(
                isinstance(pair, list)
                and len(pair) == 2
                and _finite(pair[0], "clip minimum") < _finite(pair[1], "clip maximum")
                for pair in bounds
            )
        ):
            raise ChartModelError("chart_model_invalid", "invalid data clipping volume")
    if "perspective" in cam:
        lens = cam["perspective"]
        _keys(lens, chartfields.PERSPECTIVE_CAMERA_KEYS, "perspective camera")
        clip = lens.get("clip")
        if (
            _finite(lens.get("distance"), "camera distance") <= 0
            or not isinstance(clip, list)
            or len(clip) != 2
            or not 0 < _finite(clip[0], "near clip") < _finite(clip[1], "far clip")
        ):
            raise ChartModelError("chart_model_invalid", "invalid perspective camera")
    if "view" in cam:
        view = cam["view"]
        _keys(view, chartfields.ORTHOGRAPHIC_VIEW_KEYS, "orthographic view")
        for key, limit in (("elev", 90), ("azim", 180), ("roll", 180)):
            if abs(_finite(view.get(key), key)) > limit:
                raise ChartModelError("chart_model_invalid", "invalid camera angle")
    for field, rows, cols in (("basis", 3, 3), ("anchor", 1, 2), ("extent", 1, 2)):
        vectors = cam.get(field) if rows == 3 else [cam.get(field)]
        if not isinstance(vectors, list) or len(vectors) != rows:
            raise ChartModelError("chart_model_invalid", "invalid camera vectors")
        for vector in vectors:
            if not isinstance(vector, list) or len(vector) != cols:
                raise ChartModelError("chart_model_invalid", "invalid camera vector")
            for value in vector:
                if abs(_finite(value, field)) > 100 or field == "extent" and value < 0.0001:
                    raise ChartModelError("chart_model_invalid", "invalid camera extent or basis")
    if (
        "clip_volume" in cam
        or "axis_edges" in cam
        or "floor_axes" in cam
        or "base_xy_axes" in cam
        or has_volume
    ):
        (a, b, c), (d, e, f), (g, h, k) = cam["basis"]
        det = a * (e * k - f * h) - b * (d * k - f * g) + c * (d * h - e * g)
        norms = math.prod(max(map(abs, row)) for row in cam["basis"])
        if abs(det) <= 1e-12 * norms:
            raise ChartModelError("chart_model_invalid", "singular clipping volume basis")
    planes = cam.get("planes")
    if not isinstance(planes, list) or len(planes) > 1000:
        raise ChartModelError("chart_model_invalid", "invalid camera planes")
    for plane in planes:
        _keys(plane, chartfields.CAMERA_PLANE_KEYS, "camera plane")
        if ("value" in plane) == ("fraction" in plane):
            raise ChartModelError("chart_model_invalid", "plane requires one position")
        _finite(plane.get("value", plane.get("fraction")), "plane depth")
    palette = cam.get("palette", [])
    if ("group_source" in cam or "palette" in cam) and (
        cam.get("group_source") not in chartfields.CAMERA_GROUP_SOURCE_VALUES
        or not isinstance(palette, list)
        or not 0 < len(palette) <= 1024
    ):
        raise ChartModelError("chart_model_invalid", "invalid depth palette")
    for color in [
        *([] if cam.get("floor") == "none" else [cam.get("floor")]),
        *palette,
        *(p.get("color") for p in planes if p.get("color") != "none"),
    ]:
        if not _is_rgb(_str(color, "plane colour")):
            raise ChartModelError("chart_model_invalid", "invalid plane colour")
    if {"offset", "edges", "grid_planes", "floor_fill"}.intersection(projection):
        raise ChartModelError("chart_model_invalid", "conflicting depth projections")


def _validate_spatial_ticks(cam, projection):
    ticks = cam["spatial_ticks"]
    _keys(ticks, chartfields.PROJECTED_TICKS_KEYS, "projected ticks")
    if "edges" in ticks:
        edges = ticks["edges"]
        if (
            "axis_edges" not in cam
            or "secondary_z" in projection
            or "z_grid_faces" in cam
            or "back_planes" in cam
            or "depth_labels" in cam
            or "floor_plane" in cam
            or not isinstance(edges, list)
            or len(edges) != 3
            or any(
                not isinstance(pair, list)
                or len(pair) != 2
                or pair[0] not in chartfields.AXIS_EDGE_LINE_VALUES
                or pair[1] not in chartfields.AXIS_EDGE_PARTNER_VALUES
                for pair in edges
            )
            or not any(pair[0] == "both" for pair in edges)
        ):
            raise ChartModelError("chart_model_invalid", "invalid projected scale edges")
    if "minor" in ticks:
        minor = ticks["minor"]
        _keys(minor, chartfields.MINOR_TICKS_KEYS, "minor ticks")
        if (
            not ("axis_edges" in cam or "floor_axes" in cam)
            or not 0 <= _finite(minor.get("length"), "minor tick length") <= 6553.5
            or type(minor.get("inward")) is not bool
            or type(minor.get("outward")) is not bool
            or type(minor.get("depth_count")) is not int
            or not 0 <= minor["depth_count"] < MAX_MINOR_DIVISIONS
        ):
            raise ChartModelError("chart_model_invalid", "invalid projected minor ticks")
    if (
        not any(k in cam for k in ("base_xy_axes", "floor_axes", "axis_edges"))
        or any(pair[0] == pair[1] for pair in cam.get("axis_edges", ()))
        or not 0 <= _finite(ticks.get("length"), "tick length") <= 6553.5
        or type(ticks.get("inward")) is not bool
        or type(ticks.get("outward")) is not bool
        or type(ticks.get("marks_in_plane")) is not bool
        or type(ticks.get("labels_in_plane")) is not bool
        or (ticks.get("labels") == "auto_numeric" and "axis_edges" not in cam)
        or ticks.get("labels")
        not in (
            ("degrees_minutes", "numeric")
            if cam.get("base_xy_axes")
            else ("numeric", "worksheet", "auto_numeric")
        )
    ):
        raise ChartModelError("chart_model_invalid", "invalid projected ticks")


def _validate_axis_frame(ax):
    for key in ("bar_frame", "line_frame"):
        if key not in ax:
            continue
        frame = ax[key]
        fields = chartfields.PLOT_FRAME_KEYS
        _keys(frame, fields, key)
        if any(type(frame.get(k)) is not bool for k in fields):
            raise ChartModelError("chart_model_invalid", f"Invalid {key} options")
    if "tick_label_pad" in ax:
        pads = ax["tick_label_pad"]
        _keys(pads, chartfields.XY_KEYS, "tick label padding")
        for dim, pad in pads.items():
            if isinstance(pad, dict):
                _keys(pad, chartfields.TICK_LABEL_CLEARANCE_KEYS, "tick label clearance")
                if "anchor" in pad and (
                    dim != "x" or pad["anchor"] not in chartfields.TICK_LABEL_ANCHOR_VALUES
                ):
                    raise ChartModelError("chart_model_invalid", "invalid tick label anchor")
                for side in ("outward", "inward"):
                    if _finite(pad.get(side), "tick arm ratio") < 0:
                        raise ChartModelError(
                            "chart_model_invalid", "negative tick label clearance"
                        )
            else:
                _finite(pad, "tick label padding")
    if "clipped_spines" in ax:
        sides = ax["clipped_spines"]
        if (
            not isinstance(sides, list)
            or len(set(map(str, sides))) != len(sides)
            or any(side not in chartfields.SPINE_SIDE_VALUES for side in sides)
        ):
            raise ChartModelError("chart_model_invalid", "invalid clipped spines")
        if ax.get("kind") in ("polar", "ternary") or "frame_stroke" in ax:
            raise ChartModelError("chart_model_invalid", "clipped spines need a plain frame")
    if "grid_x_over_y" in ax and ax["grid_x_over_y"] is not True:
        raise ChartModelError("chart_model_invalid", "grid_x_over_y")
    if "axis_paint" in ax:
        painted = ax["axis_paint"]
        if (
            not isinstance(painted, list)
            or ax.get("kind") in ("polar", "ternary")
            or "frame_stroke" in ax
        ):
            raise ChartModelError("chart_model_invalid", "invalid axis paint")
        for entry in painted:
            _keys(entry, chartfields.AXIS_PAINT_KEYS, "axis paint")
            if (
                entry.get("side") not in chartfields.SPINE_SIDE_VALUES
                or entry.get("cap") not in chartfields.LINE_CAP_VALUES
            ):
                raise ChartModelError("chart_model_invalid", "invalid axis paint")
        if len({entry["side"] for entry in painted}) != len(painted):
            raise ChartModelError("chart_model_invalid", "repeated axis paint side")
    if "tick_label_baseline" in ax:
        below = ax["tick_label_baseline"]
        _keys(below, chartfields.TICK_BASELINE_KEYS, "tick label baseline")
        if ax.get("kind") in ("polar", "ternary") or _finite(below.get("x"), "tick baseline") < 0:
            raise ChartModelError("chart_model_invalid", "invalid tick label baseline")
        _finite(below.get("dx", 0), "tick label offset")
        if "align" in below and below["align"] not in chartfields.TITLE_ALIGN_HA_VALUES:
            raise ChartModelError("chart_model_invalid", "invalid tick label alignment")
    if "tick_label_shift" in ax:
        shifts = ax["tick_label_shift"]
        _keys(shifts, chartfields.XY_KEYS, "tick label shift")
        for pair in shifts.values():
            if not isinstance(pair, list) or len(pair) != 2:
                raise ChartModelError("chart_model_invalid", "invalid tick label shift")
            for value in pair:
                _finite(value, "tick label shift")
    for key in ("x_axis_at_y_min", "y_axis_at_x_min"):
        if key not in ax:
            continue
        edges = ax[key]
        _keys(edges, chartfields.ANCHORED_AXIS_KEYS, "anchored axis")
        for bound in ("lower", "upper"):
            pen = edges.get(bound)
            _keys(pen, chartfields.AXIS_PEN_KEYS, "axis pen")
            if (
                type(pen.get("visible")) is not bool
                or "labels" in pen
                and type(pen["labels"]) is not bool
                or _finite(pen.get("linewidth"), "axis pen width") < 0
                or not _is_rgb(pen.get("color"))
            ):
                raise ChartModelError("chart_model_invalid", "invalid anchored axis pen")


def _validate_fixed_ticks(ax, *, opposite=False):
    ticks = ax["opposite_ticks" if opposite else "fixed_ticks"]
    _keys(ticks, chartfields.XY_KEYS, "fixed ticks")
    if not ticks or ax.get("kind", "numeric") != "numeric":
        raise ChartModelError("chart_model_invalid", "invalid fixed tick axis")
    for dim, spec in ticks.items():
        _keys(spec, chartfields.FIXED_TICK_KEYS, "fixed tick sequences")
        scale = ax.get(dim + "scale")

        def has(key, dimension=dim):
            return isinstance(ax.get(key), dict) and dimension in ax[key]

        policies = (
            "linear_ticks",
            "log_ticks",
            "calendar_ticks",
            "tick_columns",
            "row_tick_labels",
        )
        if opposite:
            if not has("secondary_ticks"):
                raise ChartModelError("chart_model_invalid", "missing opposite edge")
        elif (
            scale not in ("linear", "log")
            or any(map(has, policies))
            or has("secondary_ticks")
            and not has("opposite_ticks")
        ):
            raise ChartModelError("chart_model_invalid", "conflicting tick policies")
        locations = set()
        for kind in ("major", "minor"):
            seq = spec.get(kind)
            if not isinstance(seq, list) or len(seq) > 2048 or (kind == "major" and not seq):
                raise ChartModelError("chart_model_invalid", "invalid fixed ticks")
            previous = None
            for value in seq:
                if kind == "major":
                    _keys(value, chartfields.NAMED_TICK_KEYS, "fixed tick")
                    if not isinstance(value.get("label"), str):
                        raise ChartModelError("chart_model_invalid", "invalid tick label")
                    value = value.get("value")
                value = _finite(value, "fixed tick")
                if (
                    (scale == "log" and value <= 0)
                    or value in locations
                    or (previous is not None and value <= previous)
                ):
                    raise ChartModelError("chart_model_invalid", "invalid fixed tick position")
                locations.add(value)
                previous = value


def _validate_tick_spacing(ax):
    if "fixed_ticks" in ax:
        _validate_fixed_ticks(ax)
    if "opposite_ticks" in ax:
        _validate_fixed_ticks(ax, opposite=True)
    if "tick_divisors" in ax:
        factors = ax["tick_divisors"]
        _keys(factors, chartfields.TICK_DIVISOR_KEYS, "tick divisors")
        if not factors:
            raise ChartModelError("chart_model_invalid", "empty tick divisors")
        for side, value in factors.items():
            dim = {"top": "x", "right": "y"}.get(side, side)
            if side != dim and (
                not isinstance(ax.get("secondary_ticks"), dict) or dim not in ax["secondary_ticks"]
            ):
                raise ChartModelError("chart_model_invalid", "missing secondary tick axis")
            if not supports_numeric_labels(ax, dim, divided=True) or not _finite(
                value, "tick divisor"
            ):
                raise ChartModelError("chart_model_invalid", "invalid tick divisor")
    if "hidden_bound_labels" in ax:
        _keys(ax["hidden_bound_labels"], chartfields.XY_KEYS, "hidden axis bound labels")
        for dim, bounds in ax["hidden_bound_labels"].items():
            if not supports_numeric_labels(ax, dim) or bounds not in (
                ["lower"],
                ["upper"],
                ["lower", "upper"],
            ):
                raise ChartModelError("chart_model_invalid", "invalid hidden axis bound labels")
    if "named_ticks" in ax:
        _keys(ax["named_ticks"], chartfields.XY_KEYS, "named ticks")
        for dim, ticks in ax["named_ticks"].items():
            if not supports_numeric_labels(ax, dim) or not isinstance(ticks, list) or not ticks:
                raise ChartModelError("chart_model_invalid", "invalid named tick axis")
            locations = set()
            for tick in ticks:
                _keys(tick, chartfields.NAMED_TICK_KEYS, "named tick")
                value = _finite(tick.get("value"), "named tick position")
                if value in locations or not isinstance(tick.get("label"), str):
                    raise ChartModelError("chart_model_invalid", "invalid named tick")
                locations.add(value)
    if "direction_arrows" in ax:
        arrows = ax["direction_arrows"]
        if not isinstance(arrows, list) or not 1 <= len(arrows) <= 256:
            raise ChartModelError("chart_model_invalid", "invalid direction arrows")
        linked_axes = set()
        for arrow in arrows:
            _keys(arrow, chartfields.DIRECTION_ARROW_KEYS, "direction arrow")
            if "space" in arrow and (
                arrow["space"] not in chartfields.ARROW_SPACE_VALUES
                or "tick_axis" in arrow
                or ax.get("kind", "numeric") != "numeric"
                or ax.get("xscale") != "linear"
                or ax.get("yscale") != "linear"
                or "depth_projection" in ax
            ):
                raise ChartModelError("chart_model_invalid", "invalid line coordinate space")
            if "tick_axis" in arrow:
                dim = arrow["tick_axis"]
                if (
                    ax.get("component_layout") not in chartfields.COMPONENT_LAYOUT_VALUES
                    or dim not in ("x", "y", "z")
                    or dim in linked_axes
                ):
                    raise ChartModelError("chart_model_invalid", "invalid component edge")
                linked_axes.add(dim)
            _validate_grid_pen(arrow.get("pen"), "direction arrow pen")
            for key in ("start", "end", "head_pt"):
                pair = arrow.get(key)
                if not isinstance(pair, list) or len(pair) != 2:
                    raise ChartModelError("chart_model_invalid", "invalid direction arrow geometry")
                for v in pair:
                    value = _finite(v, key)
                    if key != "head_pt" and arrow.get("space") == "data":
                        continue  # Apply the same bound once the axis limits are validated.
                    if not (
                        0 <= value <= 100
                        if key == "head_pt"
                        else drawing_coordinate_in_bounds(value)
                    ):
                        raise ChartModelError(
                            "chart_model_invalid", "invalid direction arrow geometry"
                        )
            if "dash_stroke" in arrow:
                if "space" not in arrow:
                    raise ChartModelError("chart_model_invalid", "invalid drawing dash")
                _validate_dash_stroke(arrow["dash_stroke"], page_units=True)
            if arrow["start"] == arrow["end"]:
                raise ChartModelError(
                    "chart_model_invalid", "direction arrow needs distinct endpoints"
                )
    if "component_layout" in ax and (
        ax.get("kind") != "ternary"
        or ax["component_layout"] not in chartfields.COMPONENT_LAYOUT_VALUES
        or not isinstance(ax.get("linear_ticks"), dict)
        or set(ax["linear_ticks"]) != {"x", "y", "z"}
    ):
        raise ChartModelError("chart_model_invalid", "cyclic labels need three component axes")
    if "linear_ticks" in ax:
        policies = ax["linear_ticks"]
        _keys(
            policies,
            chartfields.XYZ_KEYS if ax.get("kind") == "ternary" else chartfields.XY_KEYS,
            "linear ticks",
        )
        for dim, policy in policies.items():
            _keys(policy, chartfields.LINEAR_INTERVAL_POLICY_KEYS, "linear interval policy")
            maximum, minor = policy.get("max_intervals"), policy.get("minor_count")
            if (
                (dim != "z" and ax.get(dim + "scale") != "linear")
                or type(maximum) is not int
                or not 2 <= maximum <= 1000
                or type(minor) is not int
                or not 0 <= minor <= 255
            ):
                raise ChartModelError("chart_model_invalid", "invalid linear interval policy")
    if "calendar_ticks" in ax:
        calendars = ax["calendar_ticks"]
        _keys(calendars, chartfields.XY_KEYS, "date axes")
        for dim, cal in calendars.items():
            _keys(cal, chartfields.DATE_TICKS_KEYS, "date ticks")
            if (
                ax.get(dim + "scale") != "linear"
                or abs(_finite(cal.get("unix_day"), "date epoch")) > 4000000
                or cal.get("interval") not in DATE_INTERVALS
                or cal.get("label") not in DATE_LABELS
                or "include_end" in cal
                and (cal["interval"] != "days" or cal["include_end"] is not True)
                or not isinstance(cal.get("midpoint"), bool)
                or (cal["midpoint"] and cal["interval"] == "endpoints")
                or ("step_days" in cal) != (cal["interval"] == "days")
                or "step_days" in cal
                and (type(cal["step_days"]) is not int or not 1 <= cal["step_days"] <= 2**53 - 1)
                or "week_start" in cal
                and (
                    cal["interval"] != "days"
                    or type(cal["week_start"]) is not int
                    or not 0 <= cal["week_start"] <= 6
                )
                or any(
                    isinstance(ax.get(key), dict) and dim in ax[key]
                    for key in ("tick_columns", "decimal_exponents")
                )
            ):
                raise ChartModelError("chart_model_invalid", "Invalid date axis")
    if "log_ticks" in ax:
        policies = ax["log_ticks"]
        _keys(policies, chartfields.XY_KEYS, "log tick spacing")
        for dim, policy in policies.items():
            _keys(policy, chartfields.LOG_TICK_POLICY_KEYS, "log tick policy")
            if "linear_break" in policy:
                limits = policy["linear_break"]
                _keys(limits, chartfields.LINEAR_BREAK_KEYS, "linear axis break")
                if (
                    not policy.get("switchable")
                    or _finite(limits.get("low"), "break start")
                    >= _finite(limits.get("high"), "break end")
                    or any(
                        _finite(limits.get(k, 0), "break arm") < 0
                        for k in ("near_arm_pt", "far_arm_pt")
                    )
                ):
                    raise ChartModelError("chart_model_invalid", "invalid linear axis break")
            if "linear_region" in policy:
                region = policy["linear_region"]
                if (
                    not isinstance(region, list)
                    or len(region) != 2
                    or not all(_finite(v, "linear region") > 0 for v in region)
                    or not 0 < region[0] * float(region[1]) < math.inf
                ):
                    raise ChartModelError("chart_model_invalid", "invalid log axis linear region")
            if "minor_count" in policy or "decade_subs" in policy:
                count, subs = policy.get("minor_count"), policy.get("decade_subs")
                if (
                    type(count) is not int
                    or not 0 <= count <= 255
                    or not isinstance(subs, list)
                    or len(subs) != count
                    or not all(1 < _finite(v, "decade subdivision") < 10 for v in subs)
                    or any(a >= b for a, b in zip(subs, subs[1:]))
                ):
                    raise ChartModelError("chart_model_invalid", "invalid log minor ticks")
            if "label_subs" in policy:
                selected = policy["label_subs"]
                available = policy.get("decade_subs") or list(range(2, DEFAULT_LOG_MINOR_COUNT + 2))
                if (
                    "minor_count" not in policy
                    or not isinstance(selected, list)
                    or not 1 <= len(selected) <= len(available)
                    or any(
                        _finite(x, "labelled log subdivision") not in available for x in selected
                    )
                    or any(a >= b for a, b in zip(selected, selected[1:]))
                ):
                    raise ChartModelError(
                        "chart_model_invalid", "invalid labelled log subdivisions"
                    )
            scale = ax.get(dim + "scale")
            if (
                (
                    "switchable" in policy
                    and (
                        policy["switchable"] is not True
                        or "minor_count" not in policy
                        or policy.get("increment") == 0
                    )
                )
                or not (scale == "log" or (scale == "linear" and policy.get("switchable")))
                or policy.get("label_from", "lower") not in chartfields.LOG_LABEL_FROM_VALUES
                or _finite(policy.get("increment"), "log tick increment") < 0
                or _finite(policy.get("linear_decades"), "log tick threshold") < 0
                or type(policy.get("max_ticks")) is not int
                or not 2 <= policy["max_ticks"] <= 1000
            ):
                raise ChartModelError("chart_model_invalid", "invalid log tick spacing")


def _validate_tick_appearance(ax):
    if "decimal_digits" in ax:
        digits = ax["decimal_digits"]
        _keys(digits, chartfields.XY_KEYS, "decimal significant digits")
        for dim, value in digits.items():
            if (
                not isinstance(ax.get("decimal_exponents"), dict)
                or dim not in ax["decimal_exponents"]
                or type(value) is not int
                or not 1 <= value <= 15
            ):
                raise ChartModelError("chart_model_invalid", "invalid decimal significant digits")
    if "decimal_exponents" in ax:
        limits = ax["decimal_exponents"]
        _keys(limits, chartfields.XY_KEYS, "decimal exponent ranges")
        for pair in limits.values():
            if (
                not isinstance(pair, list)
                or len(pair) != 2
                or not all(type(n) is int and -308 <= n <= 308 for n in pair)
                or pair[0] > pair[1]
            ):
                raise ChartModelError("chart_model_invalid", "invalid decimal exponent range")
    if "right_ylabel_layout" in ax and (
        ("right_y_of" not in ax and ax.get("y_axis_side") != "right") or "left_ylabel_layout" in ax
    ):
        raise ChartModelError("chart_model_invalid", "invalid right title owner")
    for key in ("xlabel_tick_clearance", "left_ylabel_layout", "right_ylabel_layout"):
        if key not in ax:
            continue
        clearance = ax[key]
        has_alignment = isinstance(clearance, dict) and "alignment" in clearance
        _keys(
            clearance,
            chartfields.ALIGNED_TITLE_CLEARANCE_KEYS
            if key != "xlabel_tick_clearance" or has_alignment
            else chartfields.TITLE_CLEARANCE_KEYS,
            key,
        )
        if "arm_gap_pt" in clearance and _finite(clearance["arm_gap_pt"], "title arm gap") < 0:
            raise ChartModelError("chart_model_invalid", "invalid title arm gap")
        if "lift_em" in clearance and _finite(clearance["lift_em"], "title lift") < 0:
            raise ChartModelError("chart_model_invalid", "invalid title lift")
        # Only an aligned horizontal title is drawn from a share.
        if "offset_share" in clearance and not (
            key == "xlabel_tick_clearance"
            and has_alignment
            and -1 <= _finite(clearance["offset_share"], "title offset share") <= 1
        ):
            raise ChartModelError("chart_model_invalid", "invalid title offset share")
        if has_alignment:
            anchor = clearance["alignment"]
            _keys(anchor, chartfields.AXIS_TITLE_ALIGNMENT_KEYS, "axis title alignment")
            if (
                anchor.get("ha") not in chartfields.TITLE_ALIGN_HA_VALUES
                or anchor.get("va") not in chartfields.TITLE_ALIGN_VA_VALUES
            ):
                raise ChartModelError("chart_model_invalid", "invalid axis title alignment")
        if key != "xlabel_tick_clearance" or has_alignment:
            for name in ("fontfamily", "tick_fontfamily"):
                if name in clearance:
                    _str(clearance[name], name)
        if key != "xlabel_tick_clearance" or has_alignment or "offset_pt" in clearance:
            offset = clearance.get("offset_pt")
            if not isinstance(offset, list) or len(offset) != 2:
                raise ChartModelError("chart_model_invalid", "invalid axis title offset")
            for distance in offset:
                _finite(distance, "axis title offset")
        for side in ("outward", "inward"):
            if _finite(clearance.get(side), "xlabel tick clearance") < 0:
                raise ChartModelError("chart_model_invalid", "negative xlabel tick clearance")
    if "tick_geometry" in ax:
        geometry = ax["tick_geometry"]
        _keys(geometry, chartfields.TICK_GEOMETRY_KEYS, "tick geometry")
        if (
            not 0 < _finite(geometry.get("length_scale"), "tick length scale") <= 10
            or (
                "minor_arm_step" in geometry
                and _finite(geometry["minor_arm_step"], "minor arm step") <= 0
            )
            or not ax.get("tick_marks")
            or ax.get("kind", "numeric") not in ("numeric", "categorical")
            or "depth_projection" in ax
        ):
            raise ChartModelError("chart_model_invalid", "invalid planar tick geometry")
    if "date_tick_unit_pt" in ax and (
        not 0.001 <= _finite(ax["date_tick_unit_pt"], "date tick unit") <= 72
        or ax.get("calendar_ticks", {}).get("x", {}).get("interval") != "days"
        or "tick_geometry" not in ax
        or not isinstance(ax.get("tick_marks"), dict)
        or "x_major" not in ax["tick_marks"]
        or "x_axis_at_y_min" not in ax
    ):
        raise ChartModelError("chart_model_invalid", "invalid date tick grid")
    for key in ("minor_tick_length_ratio", "secondary_minor_tick_length_ratio"):
        if key not in ax:
            continue
        ratios = ax[key]
        _keys(ratios, chartfields.XY_KEYS, "minor tick length ratios")
        if key == "secondary_minor_tick_length_ratio" and (
            not isinstance(ax.get("secondary_ticks"), dict)
            or ratios.keys() - ax["secondary_ticks"].keys()
        ):
            raise ChartModelError("chart_model_invalid", "missing secondary tick edge")
        for value in ratios.values():
            if _finite(value, "minor tick length ratio") < 0:
                raise ChartModelError("chart_model_invalid", "invalid minor tick length ratio")
    if "mirrored_axis_pens" in ax:
        pens = ax["mirrored_axis_pens"]
        _keys(pens, chartfields.XY_KEYS, "mirrored axis pens")
        if not pens or ax.get("kind", "numeric") != "numeric":
            raise ChartModelError("chart_model_invalid", "mirrored pens require numeric axes")
        for pen in pens.values():
            _keys(pen, chartfields.MIRRORED_PEN_KEYS, "mirrored pen")
            widths = pen.get("tick_widths")
            if (
                pen.get("source") not in chartfields.MIRRORED_PEN_SOURCE_VALUES
                or not isinstance(widths, list)
                or any(level not in chartfields.TICK_LEVEL_VALUES for level in widths)
                or len(widths) != len(set(widths))
            ):
                raise ChartModelError("chart_model_invalid", "invalid mirrored pen")
    for option in ("mirrored_tick_labels", "zero_lines", "hidden_scales"):
        if option not in ax:
            continue
        dims = ax[option]
        if (
            not isinstance(dims, list)
            or (option == "mirrored_tick_labels" and not dims)
            or any(d not in chartfields.TICK_DIMENSION_VALUES for d in dims)
            or len(set(dims)) != len(dims)
        ):
            raise ChartModelError("chart_model_invalid", f"invalid {option} axes")
    if "hidden_axis_lines" in ax:
        sides = ax["hidden_axis_lines"]
        if (
            not isinstance(sides, list)
            or not sides
            or any(side not in chartfields.SPINE_SIDE_VALUES for side in sides)
            or len(set(sides)) != len(sides)
        ):
            raise ChartModelError("chart_model_invalid", "invalid hidden axis lines")
    if "secondary_ticks" in ax:
        edges = ax["secondary_ticks"]
        _keys(edges, chartfields.XY_KEYS, "secondary ticks")
        if not edges or ax.get("kind", "numeric") != "numeric":
            raise ChartModelError("chart_model_invalid", "secondary ticks require numeric axes")
        for dim, marks in edges.items():
            _keys(marks, chartfields.SECONDARY_TICK_MARKS_KEYS, "secondary tick marks")
            fixed_log = ax.get(dim + "scale") == "log" and dim in ax.get("opposite_ticks", {})
            if (
                (ax.get(dim + "scale") != "linear" and not fixed_log)
                or dim in ax.get("mirrored_tick_labels", ())
                or set(marks) != {"major", "minor"}
                or any(
                    value is not None and value not in chartfields.TICK_MARK_DIRECTION_VALUES
                    for value in marks.values()
                )
            ):
                raise ChartModelError("chart_model_invalid", "invalid secondary tick placement")
    if "tick_label_spines" in ax:
        inks = ax["tick_label_spines"]
        _keys(inks, chartfields.XY_KEYS, "axes.tick_label_spines")
        if ax.get("kind") == "polar":
            policy = ax.get("polar")
            if (
                not isinstance(policy, dict)
                or "rulers" not in policy
                or not inks
                or any(side != {"x": "top", "y": "left"}[dim] for dim, side in inks.items())
            ):
                raise ChartModelError("chart_model_invalid", "invalid polar label colour source")
        elif (
            not inks
            or ax.get("kind", "numeric") not in ("numeric", "categorical")
            or "depth_projection" in ax
            or any(
                side not in (("bottom", "top") if dim == "x" else ("left", "right"))
                for dim, side in inks.items()
            )
        ):
            raise ChartModelError("chart_model_invalid", "invalid tick label colour source")
    if "tick_marks" in ax:
        groups = ax["tick_marks"]
        camera = ax.get("depth_projection", {}).get("camera", {})
        depth_ticks = "z" in spatial_tick_dimensions(camera)
        _keys(
            groups,
            chartfields.DEPTH_TICK_GROUP_KEYS
            if depth_ticks or "z" in ax.get("linear_ticks", {})
            else chartfields.TICK_GROUP_KEYS,
            "axes.tick_marks",
        )
        for name, marks in groups.items():
            _keys(marks, chartfields.TICK_MARKS_KEYS, "tick marks")
            if (
                name.endswith("_minor")
                and "length" in marks
                and name[0] in ax.get("minor_tick_length_ratio", {})
            ):
                raise ChartModelError(
                    "chart_model_invalid", "minor tick has both a fixed and a relative length"
                )
            if "color" in marks:
                ink = _str(marks["color"], "tick mark color")
                if ink == "spine":
                    if (
                        ax.get("kind", "numeric") not in ("numeric", "categorical")
                        or "depth_projection" in ax
                        or name.startswith("z_")
                        or (marks.get("near") and marks.get("far"))
                    ):
                        raise ChartModelError(
                            "chart_model_invalid", "tick color needs a single source spine"
                        )
                elif not _is_rgb(ink):
                    raise ChartModelError("chart_model_invalid", "invalid tick mark color")
            if "cap" in marks and marks["cap"] not in chartfields.LINE_CAP_VALUES:
                raise ChartModelError("chart_model_invalid", "invalid tick mark cap")
            for prop in ("width", "length"):
                if prop in marks and _finite(marks[prop], "tick mark " + prop) < 0:
                    raise ChartModelError("chart_model_invalid", "invalid tick mark " + prop)
            if (
                (depth_ticks and name.startswith("z_") and marks.get("far"))
                or type(marks.get("near")) is not bool
                or type(marks.get("far")) is not bool
                or marks.get("direction") not in chartfields.TICK_MARK_DIRECTION_VALUES
            ):
                raise ChartModelError("chart_model_invalid", "invalid tick mark placement")


def _validate_axis_kind(ax, i):
    if "spatial_major_grid" in ax:
        if "camera" not in ax.get("depth_projection", {}) or "gridlines" in ax:
            raise ChartModelError(
                "chart_model_invalid", "spatial grid requires a camera and a single pen"
            )
        _validate_spatial_grid(ax["spatial_major_grid"], ax["depth_projection"]["camera"])
    if "gridlines" in ax:
        _validate_gridlines(
            ax["gridlines"],
            projected="depth_projection" in ax,
            base_ticks="z" in ax.get("linear_ticks", {}),
        )
    if "data_on_top" in ax and ax["data_on_top"] is not True:
        raise ChartModelError("chart_model_invalid", "data_on_top")
    if "labels_over_data" in ax and ax["labels_over_data"] is not True:
        raise ChartModelError("chart_model_invalid", "labels_over_data")
    if "clip_data" in ax and (ax["clip_data"] is not True or "data_on_top" not in ax):
        raise ChartModelError("chart_model_invalid", "clip_data")
    if "grid_on_top" in ax and (ax["grid_on_top"] is not True or "gridlines" not in ax):
        raise ChartModelError("chart_model_invalid", "grid_on_top")
    if "grid_dash_stroke" in ax:
        if (
            not ax.get("gridlines")
            or "camera" in ax.get("depth_projection", {})
            or (
                "polar" in ax
                and (
                    not isinstance(ax["polar"], dict)
                    or not ("radial_grid" in ax["polar"] or "angular_category" in ax["polar"])
                )
            )
        ):
            raise ChartModelError("chart_model_invalid", "expected planar grid pens")
        _validate_dash_stroke(ax["grid_dash_stroke"], page_units=True)
    if "reference_dash_stroke" in ax:
        if not ax.get("identity_line") and not ax.get("mean_lines"):
            raise ChartModelError("chart_model_invalid", "expected reference lines")
        _validate_dash_stroke(ax["reference_dash_stroke"], page_units=True)
    if "background" in ax:
        background = ax["background"]
        _keys(background, chartfields.AXES_BACKGROUND_KEYS, "axes.background")
        if (
            not _is_rgb(background.get("color"))
            or not 0 <= _finite(background.get("alpha"), "layer opacity") <= 1
        ):
            raise ChartModelError("chart_model_invalid", "invalid axes background")
    if "x_spans" in ax:
        spans = ax["x_spans"]
        if not isinstance(spans, list) or not spans:
            raise ChartModelError("chart_model_invalid", "expected horizontal highlight spans")
        for span in spans:
            _keys(span, chartfields.AXES_X_SPANS_KEYS, "axes.x_spans")
            if not (
                0
                <= _finite(span.get("left"), "span left")
                < _finite(span.get("right"), "span right")
                <= 1
                and 0 <= _finite(span.get("fill_alpha"), "span fill opacity") <= 1
                and _finite(span.get("linewidth"), "span linewidth") >= 0
                and type(span.get("visible")) is bool
                and all(_is_rgb(span.get(ink)) for ink in ("facecolor", "edgecolor"))
            ):
                raise ChartModelError("chart_model_invalid", "invalid horizontal highlight span")
    if "frame_stroke" in ax:
        stroke = ax["frame_stroke"]
        if isinstance(stroke, dict) and "follow_spine" in stroke:
            _keys(stroke, chartfields.LINKED_FRAME_KEYS, "axes.frame_stroke")
            if (
                stroke["follow_spine"] not in chartfields.SPINE_SIDE_VALUES
                or type(stroke.get("visible")) is not bool
            ):
                raise ChartModelError("chart_model_invalid", "invalid linked axes frame")
        else:
            _keys(stroke, chartfields.FRAME_STROKE_KEYS, "axes.frame_stroke")
            if (
                not _is_rgb(stroke.get("color"))
                or _finite(stroke.get("linewidth"), "frame linewidth") < 0
            ):
                raise ChartModelError("chart_model_invalid", "invalid axes frame stroke")
    rect = ax.get("rect")
    if (
        not isinstance(rect, list)
        or len(rect) != 4
        or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in rect)
    ):
        raise ChartModelError("chart_model_invalid", f"axes[{i}].rect must be [x,y,w,h]")
    for j, v in enumerate(rect):
        _finite(v, f"axes[{i}].rect[{j}]")
    if rect[2] <= 0 or rect[3] <= 0:
        raise ChartModelError("chart_model_invalid", f"axes[{i}].rect must be positive")
    for dim, key in enumerate(("xlim", "ylim")):
        lim = ax.get(key)
        if not isinstance(lim, list) or len(lim) != 2:
            raise ChartModelError("chart_model_invalid", f"axes[{i}].{key} must be [lo,hi]")
        lo = _finite(lim[0], f"axes[{i}].{key}[0]")
        hi = _finite(lim[1], f"axes[{i}].{key}[1]")
        if lo == hi:
            raise ChartModelError("chart_model_invalid", f"axes[{i}].{key} is empty")
        for side in (key[0], "top" if dim == 0 else "right"):
            if not (factor := ax.get("tick_divisors", {}).get(side)):
                continue
            scaled = lo / factor, hi / factor
            if (
                not all(map(math.isfinite, scaled))
                or scaled[0] == scaled[1]
                or (lo and not scaled[0])
                or (hi and not scaled[1])
            ):
                raise ChartModelError("chart_model_invalid", "unrepresentable divided axis range")
        for arrow in ax.get("direction_arrows", ()):
            if arrow.get("space") == "data":
                for point in (arrow["start"], arrow["end"]):
                    if not drawing_coordinate_in_bounds(float(point[dim]), lo, hi):
                        raise ChartModelError(
                            "chart_model_invalid", "line outside coordinate budget"
                        )
    for key in ("xscale", "yscale"):
        if ax.get(key) not in SCALES:
            raise ChartModelError("chart_model_invalid", f"axes[{i}].{key} must be one of {SCALES}")
    # log 轴的范围必须为正（负值/零 log 是无效模型，不许带着假范围进脚手架）
    for lim_key, scale_key in (("xlim", "xscale"), ("ylim", "yscale")):
        if ax.get(scale_key) == "log":
            lim = ax.get(lim_key)
            if any(float(v) <= 0 for v in lim):
                raise ChartModelError(
                    "chart_data_invalid", f"axes[{i}].{lim_key} must be positive on a log scale"
                )
    for key in ("invert_x", "invert_y"):
        if not isinstance(ax.get(key), bool):
            raise ChartModelError("chart_model_invalid", f"axes[{i}].{key} must be bool")
    for key in ("xlabel", "ylabel"):
        if key in ax and not isinstance(ax[key], str):
            raise ChartModelError("chart_model_invalid", f"axes[{i}].{key} must be a string")
    if "axis_label_links" in ax:
        links = ax["axis_label_links"]
        _keys(links, chartfields.XY_KEYS, "axis label links")
        if not links:
            raise ChartModelError("chart_model_invalid", "expected an axis label link")
        for dim, link in links.items():
            _validate_caption_part(link)
            if dim + "label" not in ax or (dim == "x" and "right_y_of" in ax):
                raise ChartModelError("chart_model_invalid", "missing linked axis label")
    kind = ax.get("kind", "numeric")
    if kind not in AXIS_KINDS:
        raise ChartModelError("chart_model_invalid", f"axes[{i}].kind must be one of {AXIS_KINDS}")
    if (kind == "polar") != ("polar" in ax):
        raise ChartModelError("chart_model_invalid", "polar axes require a projection policy")
    if "inner_angular_axis" in ax:
        pen = ax["inner_angular_axis"]
        _keys(pen, chartfields.INNER_ANGULAR_AXIS_KEYS, "inner angular axis")
        if (
            kind != "polar"
            or not isinstance(ax.get("polar"), dict)
            or "bar_inner_ratio" not in ax["polar"]
            or pen.get("units") not in chartfields.POLAR_RING_UNITS_VALUES
            or type(pen.get("visible")) is not bool
            or not _is_rgb(_str(pen.get("color"), "angular axis colour"))
            or _finite(pen.get("linewidth"), "angular axis width") < 0
        ):
            raise ChartModelError("chart_model_invalid", "invalid inner angular axis")
        _finite(pen.get("position"), "angular axis position")
    if kind == "polar":
        _validate_polar_axis(ax)
    if "category_column" in ax:
        if (
            kind != "categorical"
            or ax["xscale"] != "linear"
            or "categories" in ax
            or not isinstance(ax["category_column"], str)
            or not ax["category_column"]
        ):
            raise ChartModelError("chart_model_invalid", "invalid categorical column binding")
    elif kind == "categorical":
        cats = ax.get("categories")
        if (
            not isinstance(cats, list)
            or not cats
            or not all(isinstance(c, str) and c for c in cats)
        ):
            raise ChartModelError(
                "chart_model_invalid", f"axes[{i}].categories must be a non-empty string list"
            )


def _validate_polar_axis(ax):
    _keys(ax, chartfields.POLAR_AXES_KEYS, "polar axes")
    spec = ax["polar"]
    if not isinstance(spec, dict):
        raise ChartModelError("chart_model_invalid", "invalid polar policy")
    radar = "spoke_column" in spec
    categories = "angular_category" in spec
    matrix = "sector_column" in spec
    bars = "bar_inner_ratio" in spec
    if "angle_scale" in spec:
        _keys(spec, chartfields.CALIBRATED_POLAR_AXES_KEYS, "calibrated polar axes")
        if "radial_grid" in spec:
            grid = spec["radial_grid"]
            _keys(grid, chartfields.RADIAL_GRID_KEYS, "radial grid")
            if (
                "angular_ticks" not in spec
                or not ax.get("gridlines")
                or _finite(grid.get("step"), "radius increment") < 0
                or (
                    "count" in grid
                    and (type(grid["count"]) is not int or not 0 <= grid["count"] <= 65535)
                )
                or type(grid.get("minor_count")) is not int
                or not 0 <= grid["minor_count"] <= 255
            ):
                raise ChartModelError("chart_model_invalid", "invalid radial grid")
        scale = spec["angle_scale"]
        _keys(scale, chartfields.ANGULAR_SCALE_KEYS, "angular scale")
        if (
            _finite(scale.get("period"), "angular period") <= 0
            or not 0 <= _finite(scale.get("zero_deg"), "angular zero") < 360
            or type(scale.get("clockwise")) is not bool
        ):
            raise ChartModelError("chart_model_invalid", "invalid angular scale")
        if "angular_ticks" in spec:
            ticks = spec["angular_ticks"]
            _keys(ticks, chartfields.ANGULAR_TICKS_KEYS, "angular ticks")
            if "label_background" in ticks and (not _is_rgb(ticks["label_background"])):
                raise ChartModelError("chart_model_invalid", "invalid angular label background")
            if "rim" in ticks:
                rim = ticks["rim"]
                _keys(rim, chartfields.ANGULAR_RIM_KEYS, "angular rim")
                if (
                    type(rim.get("visible")) is not bool
                    or not _is_rgb(rim.get("color"))
                    or _finite(rim.get("linewidth"), "angular rim width") < 0
                    or any(
                        level not in rim
                        or rim[level] is not None
                        and rim[level] not in chartfields.TICK_MARK_DIRECTION_VALUES
                        for level in ("major", "minor")
                    )
                    or not 0
                    <= _finite(rim.get("outside_label_offset"), "angular outward label offset")
                    <= 5
                    or type(rim.get("minor_count")) is not int
                    or not 0 <= rim["minor_count"] <= 255
                    or not 0 < _finite(rim.get("length_scale"), "angular mark scale") <= 10
                    or not 0 < _finite(rim.get("minor_ratio"), "angular minor mark ratio") <= 1
                ):
                    raise ChartModelError("chart_model_invalid", "invalid angular rim")
            end = _finite(ticks.get("end"), "last angular value")
            step = _finite(ticks.get("step"), "angular tick interval")
            maximum = ticks.get("max_intervals")
            automatic = _finite(ticks.get("automatic_step"), "automatic angular interval")
            if (
                not 0 < end < scale["period"]
                or step <= 0
                or (
                    "count" in ticks
                    and (type(ticks["count"]) is not int or not 0 <= ticks["count"] <= 65535)
                )
                or type(maximum) is not int
                or not 1 <= maximum <= 256
                or not 0 < automatic <= end
                or end / automatic > maximum
                or not 0 <= _finite(ticks.get("inset_em"), "angular label inset") <= 20
                or not 0 <= _finite(ticks.get("mark_offset"), "angular mark offset") <= 5
            ):
                raise ChartModelError("chart_model_invalid", "invalid angular ticks")
    elif bars:
        _keys(spec, chartfields.RADIAL_BAR_AXES_KEYS, "radial bar axes")
        if not 0 <= _finite(spec["bar_inner_ratio"], "radial origin") <= 1:
            raise ChartModelError("chart_model_invalid", "invalid radial origin")
    elif matrix:
        _keys(spec, chartfields.MATRIX_POLAR_AXES_KEYS, "matrix polar axes")
        _str(spec["sector_column"], "sector column")
        if not _is_rgb(_str(spec.get("rim_color"), "polar rim colour")) or "width" not in ax.get(
            "tick_marks", {}
        ).get("x_major", {}):
            raise ChartModelError("chart_model_invalid", "invalid matrix rim stroke")
    elif categories:
        _keys(spec, chartfields.CATEGORICAL_POLAR_KEYS, "axes.polar")
        if "layer_scale" in spec and _finite(spec["layer_scale"], "polar layer scale") <= 0:
            raise ChartModelError("chart_model_invalid", "invalid polar layer scale")
        if "category_rim" in spec:
            rim = spec["category_rim"]
            _keys(rim, chartfields.CATEGORY_RIM_KEYS, "categorical polar rim")
            if (
                type(rim.get("visible")) is not bool
                or not _is_rgb(rim.get("color"))
                or _finite(rim.get("linewidth"), "polar rim width") < 0
                or _finite(rim.get("length"), "polar tick length") < 0
                or any(
                    level not in rim or rim[level] not in (None, "in", "out", "inout")
                    for level in ("major", "minor")
                )
            ):
                raise ChartModelError("chart_model_invalid", "invalid categorical polar rim")
        period = spec.get("angular_period")
        if (
            type(period) is not int
            or not 2 <= period <= 360
            or not 0 <= _finite(spec.get("inner_ratio"), "inner radius") <= 1
            or _finite(spec.get("radial_step"), "radial step") < 1
            or not float(spec["radial_step"]).is_integer()
            or not math.isfinite(ax["ylim"][1] - ax["ylim"][0])
        ):
            raise ChartModelError("chart_model_invalid", "invalid categorical polar scale")
        for key in ("angular_category", "radial_category"):
            _str(spec.get(key), key)
    elif radar:
        _keys(spec, chartfields.RADAR_KEYS, "axes.polar")
        if "rulers" in spec:
            rulers = spec["rulers"]
            _keys(rulers, chartfields.POLAR_RULERS_KEYS, "polar rulers")
            marks = ax.get("tick_marks", {})
            if (
                spec.get("label_angle_deg") != 90
                or not 0 < _finite(rulers.get("length_scale"), "arm scale") <= 10
                or not 0.001 <= _finite(rulers.get("unit_pt"), "device unit") <= 72
                or set(marks) != {"x_major", "y_major"}
                or marks["x_major"]["near"]
                or marks["y_major"]["far"]
                or any(not {"width", "length", "color"} <= pen.keys() for pen in marks.values())
            ):
                raise ChartModelError("chart_model_invalid", "invalid polar ruler placement")
            for direction in ("inward", "outward"):
                if not 0 <= _finite(rulers.get(direction), "ruler clearance") <= 10:
                    raise ChartModelError("chart_model_invalid", "invalid ruler clearance")
            for dim in ("x", "y"):
                offset = rulers.get(dim + "_offset_em")
                if (
                    not isinstance(offset, list)
                    or len(offset) != 2
                    or any(abs(_finite(v, "ruler label offset")) > 10 for v in offset)
                ):
                    raise ChartModelError("chart_model_invalid", "invalid ruler label offset")
        _str(spec["spoke_column"], "spoke column")
        step = _finite(spec.get("radial_step"), "radial step")
        if (
            step < 0
            or (not step and "rulers" not in spec)
            or not math.isfinite(ax["ylim"][1] - ax["ylim"][0])
        ):
            raise ChartModelError("chart_model_invalid", "invalid radial step")
    else:
        _keys(spec, chartfields.POLAR_INTERVALS_KEYS, "axes.polar")
        step = _finite(spec.get("angular_step_deg"), "angular step")
        intervals = spec.get("radial_intervals")
        if not 1 <= step <= 360 or type(intervals) is not int or not 1 <= intervals <= 100:
            raise ChartModelError("chart_model_invalid", "invalid polar intervals")
        if "angular_rim" in spec:
            rim = spec["angular_rim"]
            _keys(rim, chartfields.INTERVAL_RIM_KEYS, "angular rim")
            if (
                not _is_rgb(rim.get("color"))
                or not 0 <= _finite(rim.get("linewidth"), "angular rim width") <= 100
                or not 0 <= _finite(rim.get("length"), "angular mark length") <= 100
                or type(rim.get("minor_count")) is not int
                or not 0 <= rim["minor_count"] <= 255
                or any(
                    level not in rim or rim[level] not in (None, "in", "out", "inout")
                    for level in ("major", "minor")
                )
            ):
                raise ChartModelError("chart_model_invalid", "invalid angular rim")
        if "label_box" in spec:
            box = spec["label_box"]
            _keys(box, chartfields.POLAR_LABEL_BOX_KEYS, "polar label box")
            if any(
                not 0 <= _finite(box.get(key), "polar label gap") <= 200
                for key in chartfields.POLAR_LABEL_BOX_KEYS
            ):
                raise ChartModelError("chart_model_invalid", "invalid polar label box")
    angle = (
        0
        if categories or matrix or bars or "angle_scale" in spec
        else _finite(spec.get("label_angle_deg"), "label angle")
    )
    if (
        not 0 <= angle < 360
        or ax["xlim"] != [0, math.tau]
        or (not (radar or categories or matrix) and ax["ylim"][0] != 0)
        or ax["ylim"][1] <= ax["ylim"][0]
        or ax["xscale"] != "linear"
        or ax["yscale"] != "linear"
        or ax["invert_x"]
        or ax["invert_y"]
    ):
        raise ChartModelError("chart_model_invalid", "invalid full-circle polar axes")


def _validate_text_runs(runs):
    """Styles of the separately formatted runs of one editable page text."""
    _keys(runs, ("lines", "follow", "color", "pitch"), "page text runs")
    pitch = runs.get("pitch", [])
    if not isinstance(pitch, list):
        raise ChartModelError("chart_model_invalid", "page text line pitch must be a list")
    for step in pitch:
        if _finite(step, "page text line pitch") <= 0:
            raise ChartModelError("chart_model_invalid", "invalid page text line pitch")
    if type(runs.get("follow")) is not bool or not _is_rgb(runs.get("color")):
        raise ChartModelError("chart_model_invalid", "invalid page text runs")
    lines = runs.get("lines")
    if not isinstance(lines, list) or not all(isinstance(line, list) for line in lines):
        raise ChartModelError("chart_model_invalid", "page text runs must be lines")
    for run in (run for line in lines for run in line):
        _keys(run, chartfields.TEXT_RUN_KEYS, "page text run")
        if not isinstance(run.get("text"), str):
            raise ChartModelError("chart_model_invalid", "invalid page text run")
        if (
            run.get("weight", "bold") != "bold"
            or run.get("style", "italic") != "italic"
            or run.get("underline", True) is not True
            or not _is_rgb(run.get("color", "#000000"))
        ):
            raise ChartModelError("chart_model_invalid", "invalid page text run style")
        if "family" in run:
            _str(run["family"], "page text run font")
        if "scale" in run and _finite(run["scale"], "page text run scale") <= 0:
            raise ChartModelError("chart_model_invalid", "invalid page text run scale")


# 这些页面文字的位置由别处决定，不能同时占页边条带。
_PLACED_BY_OTHERS = frozenset(
    (
        "series_end",
        "bar_value",
        "cell_value",
        "data_anchor",
        "font_cell_edge",
        "base_tick_clearance",
    )
)


def reflow_page_bands(model, patches, legends=()):
    """带 ``band`` 的页面文字改了字号或行数时，按新高度让出绘图区。

    返回画图用的 ``(model, legends)``；没有条带或高度没变时两样都原样返回。上边的文字由页面上沿往下排，
    下边的由下沿往上排；绘图区（所有坐标轴）的那一边随总高移动，图例按各自的 ``plot_align``
    跟着绘图区走。
    用户自己摆过位置的覆盖项在画图时照常套用，压在这里算出的位置之上。
    """
    texts = model.get("texts", [])
    banded = [i for i, item in enumerate(texts) if "band" in item]
    if not banded:
        return model, legends
    edits = {(p["gid"], p["prop"]): p["value"] for p in patches}

    def now(i):
        item = texts[i]
        size = edits.get((f"fig.texts_{i}", "fontsize"), item["fontsize"])
        if type(size) not in (int, float) or not 0 < size < math.inf:
            size = item["fontsize"]
        words = edits.get((f"fig.texts_{i}", "text"), item["text"])
        if not isinstance(words, str):
            words = item["text"]
        return size, words.count("\n")

    placed, taken, moved = list(texts), {"top": 0.0, "bottom": 0.0}, False
    # 离各自页边近的先排。
    order = sorted(
        banded, key=lambda i: texts[i]["y"] * (1 if texts[i]["band"]["edge"] == "top" else -1)
    )
    for i in order:
        item, (size, breaks) = texts[i], now(i)
        band, old_size = item["band"], item["fontsize"]
        step = item.get("line_step", model.get("line_step", 1.2))
        lines = (breaks * size - item["text"].count("\n") * old_size) * step
        grown = band["em"] * (size - old_size) + lines
        if band["edge"] == "top":
            shift = taken["top"] + band["baseline_em"] * (size - old_size) + lines
        else:  # 末行基线贴着条带下沿
            shift = -taken["bottom"] + (band["baseline_em"] - band["em"]) * (size - old_size)
        taken[band["edge"]] += grown
        if shift:
            placed[i] = {**item, "y": item["y"] + shift}
        moved = moved or bool(shift or grown)
    if not moved:
        return model, legends
    result = {**model, "texts": placed}
    axes = model["axes"]
    top = min(ax["rect"][1] for ax in axes)
    bottom = max(ax["rect"][1] + ax["rect"][3] for ax in axes)
    height = bottom - top - taken["top"] - taken["bottom"]
    if height <= 0:
        raise ChartModelError("chart_page_bands_too_tall", "no height left for the plot")
    scale = height / (bottom - top)
    new_top = top + taken["top"]
    result["axes"] = [
        {
            **ax,
            "rect": [
                ax["rect"][0],
                new_top + (ax["rect"][1] - top) * scale,
                ax["rect"][2],
                ax["rect"][3] * scale,
            ],
        }
        for ax in axes
    ]

    def follow(key):
        if "rect" not in key:
            return key
        align = key.get("plot_align", 0.5)
        x, y, *size = key["rect"]
        return {**key, "rect": [x, y + (1 - align) * taken["top"] - align * taken["bottom"], *size]}

    legends = [follow(key) for key in legends]
    return result, legends


def _validate_texts(model, axes_by_id):
    texts = model.get("texts", [])
    if not isinstance(texts, list):
        raise ChartModelError("chart_model_invalid", "model.texts must be a list")
    text_ids = set()
    for item in texts:
        _keys(item, chartfields.PAGE_TEXT_KEYS, "page text")
        if "clip_to_axes" in item and (
            type(item["clip_to_axes"]) is not bool or "data_anchor" not in item
        ):
            raise ChartModelError("chart_model_invalid", "invalid text clipping")
        if "rotation_mode" in item and (
            item["rotation_mode"] != "anchor" or "data_anchor" not in item
        ):
            raise ChartModelError("chart_model_invalid", "invalid text rotation mode")
        if "caption_parts" in item:
            parts = item["caption_parts"]
            if (
                not isinstance(parts, list)
                or not any(isinstance(part, dict) for part in parts)
                or {"cell_value", "bar_value", "series_end", "data_anchor"}.intersection(item)
            ):
                raise ChartModelError("chart_model_invalid", "invalid worksheet caption")
            for part in parts:
                if isinstance(part, str):
                    continue
                _validate_caption_part(part)
            if page_caption(parts, {}) != item.get("text"):
                raise ChartModelError("chart_model_invalid", "worksheet caption fallback differs")
        if "font_cell_anchor" in item:
            anchor = item["font_cell_anchor"]
            _keys(anchor, chartfields.FONT_CELL_ANCHOR_KEYS, "font cell anchor")
            if (
                "font_cell_edge" not in item
                or _str(anchor.get("axes"), "font cell axes") not in axes_by_id
            ):
                raise ChartModelError("chart_model_invalid", "invalid font cell anchor")
            for dim in ("x", "y"):
                _finite(anchor.get(dim), "font cell coordinate")
        if "base_tick_clearance" in item:
            clear = item["base_tick_clearance"]
            _keys(clear, chartfields.BASE_TICK_CLEARANCE_KEYS, "base tick clearance")
            axis = axes_by_id.get(_str(clear.get("axes"), "tick clearance axes"))
            if (
                item.get("font_cell_edge") != "top"
                or (
                    "font_cell_anchor" in item
                    and item["font_cell_anchor"]["axes"] != clear.get("axes")
                )
                or _finite(clear.get("unit_pt"), "device unit") <= 0
                or not axis
                or axis.get("kind") != "ternary"
                or "z" not in axis.get("linear_ticks", {})
            ):
                raise ChartModelError("chart_model_invalid", "invalid base tick clearance")
        if "font_cell_edge" in item and (
            item["font_cell_edge"] not in chartfields.FONT_CELL_EDGE_VALUES
            or {"series_end", "data_anchor", "bar_value", "cell_value"}.intersection(item)
        ):
            raise ChartModelError("chart_model_invalid", "invalid page text font cell")
        if "end_at_right" in item and (
            item["end_at_right"] is not True or "series_end" not in item
        ):
            raise ChartModelError("chart_model_invalid", "right edge requires a series end label")
        if "cell_value" in item:
            cell = item["cell_value"]
            _keys(cell, chartfields.WORKSHEET_VALUE_LABEL_KEYS, "worksheet value label")
            _str(cell.get("column"), "value column")
            fmt = cell.get("number_format")
            _keys(fmt, chartfields.WORKSHEET_VALUE_FORMAT_KEYS, "worksheet value format")
            _validate_number_format(fmt)
            if (
                type(cell.get("row")) is not int
                or cell["row"] < 0
                or item.get("text") != ""
                or {"bar_value", "series_end"}.intersection(item)
                or (
                    "data_anchor" in item
                    and (
                        not isinstance(item["data_anchor"], dict)
                        or item["data_anchor"].get("space")
                        not in chartfields.TEXT_ANCHOR_SPACE_VALUES
                    )
                )
            ):
                raise ChartModelError("chart_model_invalid", "invalid worksheet value label")
        if "bar_value" in item:
            value = item["bar_value"]
            _keys(value, chartfields.BAR_VALUE_LABEL_KEYS, "bar value label")
            if "number_format" in value:
                _keys(value["number_format"], chartfields.BAR_VALUE_FORMAT_KEYS, "bar value format")
                if (
                    value["number_format"].get("minus_sign", "−")
                    not in chartfields.MINUS_SIGN_VALUES
                ):
                    raise ChartModelError("chart_model_invalid", "invalid minus sign")
                _validate_number_format(value["number_format"])
            if "end_label_column" in value:
                _str(value["end_label_column"], "bar end label column")
                if "number_format" in value:
                    raise ChartModelError("chart_model_invalid", "number format on a text label")
            if "page_unit_pt" in value and (
                value.get("at_end") is not True or _finite(value["page_unit_pt"], "page unit") <= 0
            ):
                raise ChartModelError("chart_model_invalid", "invalid bar label page unit")
            if "at_end" in value and (value["at_end"] is not True or "end_label_column" in value):
                raise ChartModelError("chart_model_invalid", "invalid bar end label")
            if "x_max_factor" in value:
                _finite(value["x_max_factor"], "axis limit factor")
                if "end_label_column" not in value:
                    raise ChartModelError("chart_model_invalid", "invalid axis-relative row label")
            _str(value.get("series"), "bar series")
            if (
                type(value.get("row")) is not int
                or value["row"] < 0
                or item.get("text") != ""
                or {"data_anchor", "series_end"}.intersection(item)
            ):
                raise ChartModelError("chart_model_invalid", "invalid bar value label")
        if "data_anchor" in item:
            anchor = item["data_anchor"]
            if (
                "series_end" in item
                or not isinstance(anchor, dict)
                or _str(anchor.get("axes"), "text axes") not in axes_by_id
            ):
                raise ChartModelError("chart_model_invalid", "invalid text data anchor")
            if "sample" in anchor:
                _keys(anchor, chartfields.SAMPLE_PERCENTILE_LABEL_KEYS, "sample percentile label")
                if "decimal_places" in anchor:
                    _validate_number_format({"mode": "fixed", "digits": anchor["decimal_places"]})
                _str(anchor["sample"], "sample column")
                _finite(anchor.get("y"), "label position")
                if (
                    "axis_fraction" in anchor and anchor["axis_fraction"] is not True
                ) or not 0 <= _finite(anchor.get("percentile"), "percentile") <= 100:
                    raise ChartModelError("chart_model_invalid", "invalid sample percentile label")
            elif "row" in anchor:
                _keys(anchor, chartfields.WORKSHEET_TEXT_ANCHOR_KEYS, "worksheet text anchor")
                if type(anchor["row"]) is not int or anchor["row"] < 0 or item.get("text") != "":
                    raise ChartModelError("chart_model_invalid", "invalid worksheet label row")
                for field in ("x_column", "y_column", "text_column"):
                    _str(anchor.get(field), "worksheet label column")
            else:
                _keys(anchor, chartfields.TEXT_DATA_ANCHOR_KEYS, "text data anchor")
                if (
                    "space" in anchor
                    and anchor["space"] not in chartfields.TEXT_ANCHOR_SPACE_VALUES
                ):
                    raise ChartModelError("chart_model_invalid", "unknown text coordinate space")
                for dim in ("x", "y"):
                    _finite(anchor.get(dim), "text data anchor " + dim)
        key = _str(item.get("id"), "text id")
        if not _ID_RE.fullmatch(key) or not isinstance(item.get("text"), str):
            raise ChartModelError("chart_model_invalid", "invalid page text")
        if key in text_ids:
            raise ChartModelError("chart_duplicate_id", "duplicate page text")
        text_ids.add(key)
        _str(item.get("node"), "page text node")
        for field in ("x", "y", "fontsize"):
            _finite(item.get(field), "page text " + field)
        color = _str(item.get("color"), "page text color")
        follows_line = ("series_end" in item or "bar_value" in item) and color == "auto"
        if item["fontsize"] <= 0 or not (follows_line or _is_rgb(color)):
            raise ChartModelError("chart_model_invalid", "invalid page text appearance")
        if "line_step" in item and _finite(item["line_step"], "page text line step") <= 0:
            raise ChartModelError("chart_model_invalid", "invalid page text line step")
        if "runs" in item:
            _validate_text_runs(item["runs"])
        if "band" in item:
            band = item["band"]
            _keys(band, chartfields.PAGE_BAND_KEYS, "page band")
            if (
                band.get("edge") not in chartfields.PAGE_BAND_EDGE_VALUES
                or _finite(band.get("em"), "page band em") <= 0
                or _finite(band.get("baseline_em"), "page band baseline") <= 0
                or _PLACED_BY_OTHERS.intersection(item)
            ):
                raise ChartModelError("chart_model_invalid", "invalid page band")

    available_titles = {
        t["id"]
        for t in texts
        if not {"series_end", "data_anchor", "bar_value", "cell_value"}.intersection(t)
    }
    for ax in axes_by_id.values():
        if "top_xlabel_layout" not in ax:
            continue
        policy = ax["top_xlabel_layout"]
        _keys(policy, chartfields.TOP_X_TITLE_KEYS, "top X title")
        title = _str(policy.get("text"), "top X title text")
        _str(policy.get("fontfamily"), "top X title default font")
        if (
            title not in available_titles
            or "x" not in ax.get("secondary_ticks", {})
            or any(
                _finite(policy.get(side), "top X title clearance") < 0
                for side in ("inward", "outward")
            )
        ):
            raise ChartModelError("chart_model_invalid", "invalid top X title layout")
        available_titles.remove(title)
    _validate_ranges(model, axes_by_id, text_ids)
    return available_titles


def _validate_ranges(model, axes_by_id, text_ids):
    if "translated_range" in model:
        link = model["translated_range"]
        _keys(link, chartfields.TRANSLATED_RANGE_KEYS, "translated range")
        dim = link.get("dimension")
        parent, child = (_str(link.get(k), k) for k in ("parent", "child"))
        if (
            dim not in chartfields.TRANSLATED_DIMENSION_VALUES
            or parent == child
            or any(
                k not in axes_by_id
                or axes_by_id[k].get("kind", "numeric") != "numeric"
                or axes_by_id[k][dim + "scale"] != "linear"
                for k in (parent, child)
            )
            or "range_views" in model
            or "shared_x_ranges" in model
        ):
            raise ChartModelError("chart_model_invalid", "invalid translated range")
        _finite(link.get("offset"), "axis offset")
    if "shared_x_ranges" in model:
        groups = model["shared_x_ranges"]
        if not isinstance(groups, list) or not groups or "range_views" in model:
            raise ChartModelError("chart_model_invalid", "invalid shared X ranges")
        assigned = set()
        for group in groups:
            if not isinstance(group, list) or len(group) < 2:
                raise ChartModelError("chart_model_invalid", "shared X range needs two axes")
            reference = None
            for name in group:
                axis = axes_by_id.get(_str(name, "shared X axis"))
                if axis is None or name in assigned or axis.get("kind", "numeric") != "numeric":
                    raise ChartModelError("chart_model_invalid", "invalid shared X axis")
                scale = (axis["xlim"], axis["xscale"], axis["invert_x"])
                if reference is not None and scale != reference:
                    raise ChartModelError("chart_model_invalid", "inconsistent shared X limits")
                reference = scale
                assigned.add(name)

    if "range_views" in model:
        views = model["range_views"]
        if not isinstance(views, list) or not views:
            raise ChartModelError("chart_model_invalid", "expected range views")
        overviews = set()
        details = set()
        captions = set()
        for view in views:
            _keys(view, chartfields.RANGE_VIEW_KEYS, "range view")
            overview = _str(view.get("overview"), "overview axes")
            detail = _str(view.get("detail"), "detail axes")
            caption = view.get("date_caption")
            if "date_caption" in view:
                _str(caption, "range caption")
            targets = [caption] if caption is not None else []
            if "resize_label" in view:
                label = view["resize_label"]
                _keys(label, chartfields.RANGE_PRESET_LABEL_KEYS, "range preset label")
                targets.append(_str(label.get("id"), "range preset label ID"))
                _str(label.get("text"), "range preset label text")
            idx = view.get("span")
            if (
                overview == detail
                or overview in details
                or detail in details
                or detail in overviews
                or detail not in axes_by_id
                or overview not in axes_by_id
                or axes_by_id[overview]["xscale"] != "linear"
                or axes_by_id[detail]["xscale"] != "linear"
                or (
                    caption is not None
                    and not axes_by_id[detail].get("calendar_ticks", {}).get("x")
                )
                or type(idx) is not int
                or not 0 <= idx < len(axes_by_id[overview].get("x_spans", ()))
                or len(set(targets)) != len(targets)
                or any(t not in text_ids or t in captions for t in targets)
            ):
                raise ChartModelError("chart_model_invalid", "invalid range view relationship")
            overviews.add(overview)
            details.add(detail)
            captions.update(targets)


def _validate_worksheet_links(model, columns):
    for ax in model["axes"]:
        floor = ax.get("depth_projection", {}).get("camera", {}).get("floor_axes", {})
        if any(entry["column"] not in columns for entry in floor.get("headers", ())):
            raise ChartModelError("chart_model_invalid", "unknown depth label column")
    if "column_differences" in model:
        differences = model["column_differences"]
        if (
            not isinstance(differences, dict)
            or not differences
            or not differences.keys() <= columns.keys()
        ):
            raise ChartModelError("chart_model_invalid", "unknown difference column")
        views = model.get("column_views", {})
        for target, pair in differences.items():
            if (
                not isinstance(pair, list)
                or len(pair) != 2
                or not all(
                    isinstance(k, str) and k in columns and k not in differences for k in pair
                )
                or not isinstance(views, dict)
                or target in views
                or any(isinstance(v, dict) and v.get("column") == target for v in views.values())
            ):
                raise ChartModelError("chart_model_invalid", "unresolved difference operands")
            result, left, right = (columns[k] for k in (target, *pair))
            if (
                not all(isinstance(col, list) and col for col in (result, left, right))
                or len(result) != len(left)
                or len(left) != len(right)
                or any(
                    type(v) not in (int, float) or not math.isfinite(v)
                    for col in (result, left, right)
                    for v in col
                )
                or any(y != a - b for y, a, b in zip(result, left, right, strict=True))
            ):
                raise ChartModelError(
                    "chart_data_invalid", "worksheet difference differs from operands"
                )
    if "column_metadata" in model:
        metadata = model["column_metadata"]
        if not isinstance(metadata, dict) or not metadata or not metadata.keys() <= columns.keys():
            raise ChartModelError("chart_model_invalid", "column metadata needs existing columns")
        for info in metadata.values():
            _keys(info, chartfields.COLUMN_METADATA_KEYS, "column metadata")
            if not info:
                raise ChartModelError("chart_model_invalid", "empty column metadata")
            for key, value in info.items():
                # result 标记「这一列只有结果、没有原始样本」，不能重算、不能改。
                if key != "result":
                    _str(value, "column metadata text")
                elif value is not True:
                    raise ChartModelError("chart_model_invalid", "result marker must be true")


def _validate_columns(columns, series, tables):
    nullable_columns = set()
    # A table can have intentionally blank cells. Plots sharing these
    # columns still require an explicit missing-data policy.
    if isinstance(tables, list):
        for table in tables:
            if isinstance(table, dict) and isinstance(table.get("columns"), list):
                nullable_columns.update(k for k in table["columns"] if isinstance(k, str))
    for item in series:
        if not isinstance(item, dict):
            continue
        if item.get("kind") == "bar" and "indexed_stack" in item and isinstance(item.get("y"), str):
            nullable_columns.add(item["y"])
        if item.get("skip_missing") is True or "missing_rows" in item:
            for key in ("x", "y", "y2"):
                if isinstance(item.get(key), str):
                    nullable_columns.add(item[key])
        cells = item.get("square_cells")
        if isinstance(cells, dict):
            for key in ("scale", "label"):
                column = cells.get(key)
                if isinstance(column, dict) and isinstance(column.get("column"), str):
                    nullable_columns.add(column["column"])
    columns_with_gaps = set()
    for name, col in columns.items():
        _str(name, "dataset column name")
        if not isinstance(col, list):
            raise ChartModelError(
                "chart_model_invalid", f"dataset column {name!r} must be an array"
            )
        where = f"dataset column {name!r}"
        for j, v in enumerate(col):
            if isinstance(v, str):
                # 文本列（类别/标签）：声明 categorical 轴的 categories / bar 的位置标签
                if not v:
                    columns_with_gaps.add(name)
                if not v and name not in nullable_columns:
                    raise ChartModelError("chart_data_invalid", f"{where}[{j}] empty string")
                continue
            _finite(v, where, j)
    return columns_with_gaps


def _validate_axis_columns(axes, columns, sources, available_titles):
    for ax in axes:
        if "mean_markers" in ax:
            spec = ax["mean_markers"]
            _keys(spec, chartfields.MEAN_MARKERS_KEYS, "mean markers")
            if (
                ax.get("kind", "numeric") != "numeric"
                or type(spec.get("visible")) is not bool
                or spec.get("marker") not in chartfields.SIMPLE_MARKER_SHAPE_VALUES
                or _finite(spec.get("markersize"), "mean marker size") <= 0
                or ("markeredgewidth" in spec) == ("edge_width_ratio" in spec)
                or not 0
                <= _finite(spec.get("edge_width_ratio", 0), "relative marker edge width")
                <= 1
                or _finite(spec.get("markeredgewidth", 0), "marker edge width") < 0
                or not isinstance(spec.get("samples"), list)
                or not spec["samples"]
            ):
                raise ChartModelError("chart_model_invalid", "invalid mean markers")
            for prop, special in (("markeredgecolor", "auto"), ("markerfacecolor", "none")):
                value = spec.get(prop)
                if value != special and (not _is_rgb(value)):
                    raise ChartModelError("chart_model_invalid", "invalid mean marker ink")
            for sample in spec["samples"]:
                _keys(sample, chartfields.MEAN_MARKER_KEYS, "mean marker")
                _finite(sample.get("x"), "mean marker x")
                owner = _str(sample.get("edge_series"), "mean marker edge source")
                source = sources.get(owner)
                if not source or source["kind"] != "band" or source["axes"] != ax["id"]:
                    raise ChartModelError("chart_model_invalid", "invalid mean marker edge source")
                column = _str(sample.get("column"), "mean marker column")
                if not columns.get(column) or any(
                    type(v) not in (int, float) for v in columns[column]
                ):
                    raise ChartModelError(
                        "chart_data_invalid", "mean marker requires numeric observations"
                    )
                if "cache" in sample:
                    cache = sample["cache"]
                    _keys(cache, chartfields.CACHED_MEAN_KEYS, "cached mean")
                    _finite(cache.get("value"), "cached mean")
                    if not isinstance(cache.get("digest"), str) or not re.fullmatch(
                        "[0-9a-f]{64}", cache["digest"]
                    ):
                        raise ChartModelError("chart_model_invalid", "invalid cached mean identity")
        if "bound_guides" in ax:
            bounds = ax["bound_guides"]
            _keys(bounds, chartfields.AXIS_BOUNDARY_GUIDES_KEYS, "axis boundary guides")
            if (
                not bounds
                or ax.get("kind", "numeric") not in ("numeric", "categorical")
                or "depth_projection" in ax
            ):
                raise ChartModelError("chart_model_invalid", "invalid axis boundary guides")
            for pen in bounds.values():
                _validate_grid_pen(pen, "axis boundary guide pen")
        if "power_guides" in ax:
            guides = ax["power_guides"]
            if (
                ax.get("kind", "numeric") != "numeric"
                or "depth_projection" in ax
                or not isinstance(guides, list)
                or not 1 <= len(guides) <= 256
            ):
                raise ChartModelError("chart_model_invalid", "invalid Cartesian reference lines")
            for guide in guides:
                _keys(guide, chartfields.POWER_GUIDE_KEYS, "power guide")
                if _finite(guide.get("factor"), "guide coefficient") <= 0 or _finite(
                    guide.get("exponent"), "guide exponent"
                ) not in (-1, 1):
                    raise ChartModelError("chart_model_invalid", "invalid power guide equation")
                _validate_grid_pen(guide.get("pen"), "power guide pen")
                if "caption_x" in guide and (
                    "caption" not in guide
                    or _finite(guide["caption_x"], "guide label abscissa") <= 0
                ):
                    raise ChartModelError("chart_model_invalid", "invalid guide label abscissa")
                if "caption" in guide:
                    key = _str(guide["caption"], "power guide caption")
                    if key not in available_titles:
                        raise ChartModelError("chart_model_invalid", "invalid power guide caption")
                    available_titles.remove(key)
        if "identity_line" in ax:
            guide = ax["identity_line"]
            _keys(guide, chartfields.IDENTITY_LINE_KEYS, "identity line")
            if ax.get("kind", "numeric") != "numeric" or "depth_projection" in ax:
                raise ChartModelError(
                    "chart_model_invalid", "identity line requires Cartesian axes"
                )
            _validate_grid_pen({**guide, "visible": True}, "identity line")
        if "mean_lines" in ax:
            _keys(ax["mean_lines"], chartfields.XY_KEYS, "axes.mean_lines")
            if not ax["mean_lines"] or ax.get("kind", "numeric") != "numeric":
                raise ChartModelError("chart_model_invalid", "mean line requires numeric axes")
            for line in ax["mean_lines"].values():
                _keys(line, chartfields.MEAN_LINE_KEYS, "mean line")
                names = line.get("columns")
                if (
                    not isinstance(names, list)
                    or not names
                    or not all(isinstance(k, str) for k in names)
                    or not _is_rgb(line.get("color"))
                    or line.get("linestyle") not in chartfields.GRID_LINESTYLE_VALUES
                    or _finite(line.get("linewidth"), "mean line width") < 0
                ):
                    raise ChartModelError("chart_model_invalid", "invalid mean line")
                if any(
                    k not in columns or any(isinstance(v, str) for v in columns[k])
                    for k in set(names)
                ):
                    raise ChartModelError(
                        "chart_data_invalid", "mean line requires numeric observations"
                    )
        if "category_column" in ax:
            labels = columns.get(ax["category_column"])
            if not labels or any(not isinstance(v, str) for v in labels):
                raise ChartModelError(
                    "chart_data_invalid", "categorical axis requires a text column"
                )
        if "angular_category" in ax.get("polar", {}):
            policy = ax["polar"]
            category_columns = [
                columns.get(policy[k]) for k in ("angular_category", "radial_category")
            ]
            if any(
                not col or not all(isinstance(v, str) and v for v in col) or len(set(col)) > 1024
                for col in category_columns
            ) or len(category_columns[0]) != len(category_columns[1]):
                raise ChartModelError("chart_data_invalid", "invalid polar category rows")
        if "y_category_column" in ax:
            key = ax["y_category_column"]
            if ax["yscale"] != "linear" or not isinstance(key, str):
                raise ChartModelError("chart_model_invalid", "invalid categorical Y column")
            labels = columns.get(key)
            if not labels or not all(isinstance(v, str) and v for v in labels):
                raise ChartModelError(
                    "chart_data_invalid", "categorical Y axis requires a text column"
                )
        if "tick_label_table" in ax:
            table = ax["tick_label_table"]
            _keys(table, chartfields.TICK_LABEL_TABLE_KEYS, "tick label table")
            names, keys = table.get("labels"), table.get("columns")
            content = table.keys() - {"labels", "columns", "padding_em"}
            if (
                not isinstance(names, list)
                or not 0 < len(names) <= 1024
                or not isinstance(keys, list)
                or len(names) != len(keys)
                or ax["xscale"] != "linear"
                or ax.get("kind", "numeric") != "numeric"
                or any(not isinstance(label, str) for label in names)
                or _finite(table.get("padding_em", 0), "tick label table padding") < 0
                or content not in ({"text"}, {"prefix", "suffix"})
                or any(not isinstance(table[k], str) for k in content)
            ):
                raise ChartModelError("chart_model_invalid", "invalid tick label table")
            if any(not isinstance(k, str) or k not in columns for k in keys):
                raise ChartModelError("chart_data_invalid", "missing tick label table input")
        if "row_tick_labels" in ax:
            _keys(ax["row_tick_labels"], chartfields.XY_KEYS, "worksheet tick labels")
            for dim, key in ax["row_tick_labels"].items():
                if (
                    ax[dim + "scale"] != "linear"
                    or ax.get("kind", "numeric") != "numeric"
                    or any(
                        dim in ax.get(k, {})
                        for k in ("decimal_exponents", "calendar_ticks", "log_ticks")
                    )
                ):
                    raise ChartModelError(
                        "chart_model_invalid", "invalid worksheet tick label axis"
                    )
                if isinstance(key, list):
                    if not 1 <= len(key) <= 1024:
                        raise ChartModelError("chart_model_invalid", "invalid indexed tick labels")
                    for part in key:
                        if not isinstance(part, str):
                            _validate_caption_part(part)
                            if part["column"] not in columns:
                                raise ChartModelError(
                                    "chart_data_invalid", "missing tick label column"
                                )
                    continue
                if isinstance(key, dict):
                    _keys(
                        key,
                        chartfields.NUMERIC_WORKSHEET_TICK_LABELS_KEYS,
                        "numeric worksheet tick labels",
                    )
                    _validate_number_format(key)
                    name = key.get("column")
                    if (
                        not isinstance(name, str)
                        or name not in columns
                        or not all(type(v) in (int, float) for v in columns[name])
                    ):
                        raise ChartModelError("chart_data_invalid", "invalid numeric tick column")
                elif key is not None and (
                    not isinstance(key, str)
                    or key not in columns
                    or not all(isinstance(v, str) for v in columns[key])
                ):
                    raise ChartModelError(
                        "chart_data_invalid", "invalid worksheet tick label column"
                    )
        if "tick_columns" in ax:
            _keys(ax["tick_columns"], chartfields.XY_KEYS, "tick columns")
            for dim, binding in ax["tick_columns"].items():
                _keys(binding, chartfields.TICK_COLUMN_KEYS, "tick column")
                if "unlabelled_step" in binding and (
                    binding.get("include_min")
                    or _finite(binding["unlabelled_step"], "unlabelled tick interval") <= 0
                ):
                    raise ChartModelError("chart_model_invalid", "invalid unlabelled tick interval")
                key = binding.get("column")
                if (
                    type(binding.get("include_min")) is not bool
                    or ax[dim + "scale"] != "linear"
                    or ax.get("kind", "numeric") != "numeric"
                ):
                    raise ChartModelError("chart_model_invalid", "invalid tick column axis")
                if "ordinal_count" in binding:
                    count = binding["ordinal_count"]
                    if "column" in binding or type(count) is not int or not 1 <= count <= 1024:
                        raise ChartModelError("chart_model_invalid", "invalid ordinal tick count")
                    continue
                if (
                    not isinstance(key, str)
                    or key not in columns
                    or not columns[key]
                    or any(isinstance(v, str) for v in columns[key])
                ):
                    raise ChartModelError(
                        "chart_data_invalid", "tick positions require a numeric column"
                    )


def _validate_column_views(model, columns):
    views = model.get("column_views", {})
    if not isinstance(views, dict):
        raise ChartModelError("chart_data_invalid", "invalid column views")
    for name, view in views.items():
        if not isinstance(view, dict) or set(view) != set(chartfields.COLUMN_VIEW_KEYS):
            raise ChartModelError("chart_data_invalid", "invalid column view")
        parent, start = view["column"], view["start"]
        if (
            name not in columns
            or not isinstance(parent, str)
            or parent not in columns
            or parent in views
            or type(start) is not int
            or start < 0
            or start + len(columns[name]) > len(columns[parent])
            or columns[parent][start : start + len(columns[name])] != columns[name]
        ):
            raise ChartModelError("chart_data_invalid", "column view differs from its source rows")


def _validate_tables(model, columns, axes_by_id):
    tables = model.get("tables", [])
    if not isinstance(tables, list):
        raise ChartModelError("chart_model_invalid", "page tables must be a list")
    table_ids = set()
    cell_count = 0
    for table in tables:
        _keys(table, chartfields.PAGE_TABLE_KEYS, "page table")
        key = _str(table.get("id"), "table id")
        if not _ID_RE.fullmatch(key):
            raise ChartModelError("chart_model_invalid", "invalid table id")
        if key in table_ids:
            raise ChartModelError("chart_duplicate_id", "duplicate table id")
        table_ids.add(key)
        _str(table.get("node"), "table node")
        if "axes" in table and _str(table["axes"], "table axes") not in axes_by_id:
            raise ChartModelError("chart_model_invalid", "unknown table axes")
        if "number_format" in table and table["number_format"] != chartfields.PAGE_TABLE_FORMAT:
            raise ChartModelError("chart_model_invalid", "unknown table number format")
        rect = table.get("rect")
        if not isinstance(rect, list) or len(rect) != 4:
            raise ChartModelError("chart_model_invalid", "invalid table rectangle")
        for v in rect:
            _finite(v, "table rectangle")
        if min(rect[2:]) <= 0:
            raise ChartModelError("chart_model_invalid", "empty table rectangle")
        keys = table.get("columns")
        if (
            not isinstance(keys, list)
            or not keys
            or not all(isinstance(k, str) and k in columns for k in keys)
        ):
            raise ChartModelError("chart_model_invalid", "unknown table data column")
        if (
            len(set(keys)) != len(keys)
            or len({len(columns[k]) for k in keys}) != 1
            or not columns[keys[0]]
        ):
            raise ChartModelError("chart_model_invalid", "invalid table columns")
        cell_count += len(keys) * len(columns[keys[0]])
        if cell_count > MAX_TABLE_CELLS:
            raise ChartModelError("chart_model_invalid", "page table cell budget exceeded")
        if "merged_rows" in table:
            merged = table["merged_rows"]
            rows = len(columns[keys[0]])
            if (
                len(keys) < 3
                or not isinstance(merged, list)
                or not 1 <= len(merged) <= rows
                or any(type(r) is not int or not 0 <= r < rows for r in merged)
                or merged != sorted(set(merged))
                or any(columns[k][r] != "" for r in merged for k in keys[2:])
            ):
                raise ChartModelError("chart_model_invalid", "invalid table row spans")
        widths = table.get("widths")
        if (
            not isinstance(widths, list)
            or len(widths) != len(keys)
            or not all(_finite(v, "table column width") > 0 for v in widths)
        ):
            raise ChartModelError("chart_model_invalid", "invalid table column widths")
        if not math.isfinite(sum(widths)):
            raise ChartModelError("chart_model_invalid", "unbounded table width")
        if not _is_rgb(_str(table.get("facecolor"), "table facecolor")):
            raise ChartModelError("chart_model_invalid", "invalid table facecolor")


def _validate_projection_labels(axes, columns):
    for ax in axes:
        if "spoke_column" in ax.get("polar", {}):
            labels = columns.get(ax["polar"]["spoke_column"])
            if (
                not labels
                or not 3 <= len(labels) <= 360
                or not all(isinstance(v, str) and v for v in labels)
            ):
                raise ChartModelError("chart_data_invalid", "radar requires worksheet spoke labels")
    if any(
        ("column" in t and t["column"] not in columns)
        or ("worksheet_label" in t and t["worksheet_label"]["column"] not in columns)
        for ax in axes
        for t in ax.get("spatial_titles", ())
    ):
        raise ChartModelError("chart_data_invalid", "missing spatial title column")


def _validate_series(
    model, axes_by_id, sources, members_by_axis, columns_with_gaps, grid_widths, grids_with_gaps
):
    """Validate references before dispatching to the plot-specific checks in draw order."""
    columns = model["dataset"]["columns"]
    grids = model["dataset"].get("grids", {})
    views = model.get("column_views", {})
    series = model["series"]
    styles = _StyleSources()
    bars = _BarSources()
    grouped_scatters = {}
    summary_targets = set()
    summary_inputs = set()
    contour_budget = chartfields.MAX_CONTOUR_CELLS
    for i, sr in enumerate(series):
        s_id = sr["id"]
        axis = axes_by_id[sr["axes"]]
        sole_series = len(members_by_axis[sr["axes"]]) == 1
        style = sr.get("style", {})
        _keys(style, SERIES_STYLE_KEYS, f"series[{i}].style")
        # Check references once before a family dispatches on them. Image
        # series use a grid, including surfaces with no x/y columns.
        if sr["kind"] == "image":
            if not isinstance(sr.get("grid"), str) or sr["grid"] not in grid_widths:
                raise ChartModelError(
                    "chart_data_invalid",
                    f"series[{i}].grid {sr.get('grid')!r} is not a dataset grid",
                )
        else:
            for key in ("x", "y"):
                if not isinstance(sr.get(key), str) or sr[key] not in columns:
                    raise ChartModelError(
                        "chart_data_invalid",
                        f"series[{i}].{key} {sr.get(key)!r} is not a dataset column",
                    )
        projection = series_projection(axes_by_id, sr["axes"])
        if "point_offsets" in sr:
            _validate_point_offsets(sr, axis, columns, projection)
        if "row_x_start" in sr:
            if (
                type(sr["row_x_start"]) is not int
                or not 1 <= sr["row_x_start"] <= 2**31
                or sr["kind"] not in ("bar", "line", "scatter")
                or projection
                or axis.get("kind", "numeric") != "numeric"
                or axis["xscale"] != "linear"
                or "x" not in axis.get("row_tick_labels", {})
                or "bar_width_fraction" in style
            ):
                raise ChartModelError("chart_model_invalid", "invalid worksheet row positions")
            _keys(sr, chartfields.ROW_POSITION_SERIES_KEYS, "worksheet row series")
            if len(columns[sr["x"]]) != len(columns[sr["y"]]) or any(
                isinstance(v, str) for v in columns[sr["y"]]
            ):
                raise ChartModelError("chart_data_invalid", "unaligned worksheet rows")
        if "separate_strokes" in sr and (
            sr["separate_strokes"] is not True
            or sr["kind"] != "line"
            or sr.get("missing_rows") != "break"
        ):
            raise ChartModelError(
                "chart_model_invalid", "independent strokes require a broken line"
            )
        if "missing_rows" in sr or "skip_missing" in sr:
            _validate_missing_rows(sr, axis, columns, projection)
        if "bar_volume" in sr or "bar_plane" in sr:
            _validate_solid_shape(sr)
        if "bar_volume" in sr:
            bars.volume(sr, axis, columns, style, projection)
        elif "bar_plane" in sr:
            bars.plane(sr, axis, columns, style, projection)
        elif "height_surface" in sr:
            _validate_height_surface(sr, axis, grids, projection, sole_series)
        elif projection and _solid_top_line(sr):
            _keys(sr, chartfields.COLUMN_TOP_SERIES_KEYS, "spatial column tops")
            _keys(sr["bar_anchor"], chartfields.COLUMN_TOP_ANCHOR_KEYS, "spatial column anchor")
        elif projection:
            if "source" not in projection:
                raise ChartModelError(
                    "chart_model_invalid", "curve requires a worksheet depth source"
                )
            spatial = "camera" in projection
            if sr["kind"] not in (
                ("line", "errorbar", "band") if spatial else ("line", "band")
            ) or not isinstance(sr.get("y"), str):
                raise ChartModelError("chart_model_invalid", "depth planes require curves")
            _keys(
                sr,
                chartfields.SPATIAL_CURVE_KEYS if spatial else chartfields.PROJECTED_CURVE_KEYS,
                "projected curve",
            )
            series_depth(
                projection,
                model.get("column_metadata", {}),
                sr["y"],
            )
        if "interval_scale_source" in sr or "stroke_scale" in sr:
            _validate_interval_scale(sr, axis, sources, style)
        if "square_cells" in sr:
            _validate_square_cells(sr, columns, axis)
        if "marker_geometry" in sr or "connection" in sr:
            _validate_line_geometry(sr, axis, columns, styles.with_linked_marker(sr, style))
        if "event_span" in sr:
            _validate_event_span(sr, axis, columns)
        if "band_gradient" in sr:
            gradient = sr["band_gradient"]
            _keys(gradient, chartfields.BAND_GRADIENT_KEYS, "band_gradient")
            vector, blend = gradient.get("vector"), gradient.get("blend")
            if (
                sr["kind"] != "band"
                or not _is_rgb(_str(gradient.get("end_color"), "gradient colour"))
                or not isinstance(vector, list)
                or len(vector) != 4
                or any(not 0 <= _finite(v, "gradient vector") <= 1 for v in vector)
                or vector[:2] == vector[2:]
                or not isinstance(blend, list)
                or not 2 <= len(blend) <= 256
                or any(not 0 <= _finite(v, "gradient blend") <= 1 for v in blend)
                or blend[0] != 0
                or blend[-1] != 1
            ):
                raise ChartModelError("chart_model_invalid", f"series[{i}].band_gradient")
        if "y_offset" in sr:
            if sr["kind"] != "line":
                raise ChartModelError("chart_model_invalid", "Y displacement requires a line")
            _finite(sr["y_offset"], f"series[{i}].y_offset")
        if "raster_extent" in sr or "image_spec" in sr:
            _validate_raster_style(sr, axis, style, projection, sole_series)
            if "contour_axes" in sr.get("image_spec", {}):
                grid = grids[sr["grid"]]
                width = grid_widths[sr["grid"]]
                contour_budget -= (
                    width * len(grid["values"]) * (len(sr["image_spec"]["levels"]) + 1)
                )
                if contour_budget < 0:
                    raise ChartModelError("chart_data_invalid", "contour grid budget exceeded")
                _validate_contour_axes(sr, axis, grid, width)
                if sr["grid"] in grids_with_gaps:
                    raise ChartModelError(
                        "chart_data_invalid", "contour grid needs dense finite samples"
                    )
        if sr["kind"] == "chord" or "chord" in sr:
            _validate_chord(
                sr,
                columns,
                axis,
                projected=bool(projection),
                sole_series=sole_series,
            )
        if sr["kind"] == "pie" or "pie" in sr:
            _validate_pie(sr, axis, columns, style, sole_series)
        _validate_series_coordinates(sr, axis, columns, columns_with_gaps, grids, grid_widths)
        bars.layout(sr, axis, columns)
        region = sr.get("region")
        radar = isinstance(region, dict) and region.get("shape") == "radar_polygon"
        _validate_polar_series(sr, axis, columns, grids, grid_widths, radar)
        _validate_ternary_series(sr, axis, columns)
        if "sample_means" in sr or "percentile_guide" in sr:
            _validate_sample_guides(sr, axis, columns)
        if "sample_histogram" in sr or "histogram_normal" in sr:
            _validate_histogram(sr, axis, columns)
        if "notched_box" in sr or "quartile_box" in sr:
            _validate_box_component(sr, axis, columns)
        if "box_summary" in sr or "stored_box_summary" in sr:
            _validate_box_summary(sr, columns, views, summary_inputs, summary_targets)
        if "row_groups" in sr:
            _validate_row_groups(sr, axis, axes_by_id, columns, style, grouped_scatters)
        if "bridge" in sr:
            _validate_bridge(sr, axis, columns, style, sole_series)
        if "signed_fill" in sr:
            _validate_signed_fill(sr, columns, style)
        contour = sr["kind"] == "contour"
        if contour != ("contour_scale" in sr):
            raise ChartModelError(
                "chart_model_invalid", "a contour needs a scalar column and levels"
            )
        if "stroke_scale" in sr or "point_scale" in sr or contour:
            _validate_mapped_scale(sr, axis, columns, style, sources, contour)
        if "width_column" in sr or "fill_scale" in sr:
            _validate_bar_scale(sr, axis, columns, style)
        styles.validate(sr, style, radar)
        if any(key in sr for key in ("dash_stroke", "line_cap", "line_join")):
            summary = sr.get("quartile_box", {}).get("part") == "summary"
            if (sr["kind"] != "line" and not summary) or any(
                key in sr for key in ("row_groups", "stroke_scale", "sample_means")
            ):
                raise ChartModelError("chart_model_invalid", "invalid dash stroke owner")
            if "line_cap" in sr and sr["line_cap"] not in chartfields.LINE_CAP_VALUES:
                raise ChartModelError("chart_model_invalid", "invalid line cap")
            if "line_join" in sr and sr["line_join"] not in chartfields.STROKE_JOIN_VALUES:
                raise ChartModelError("chart_model_invalid", "invalid line join")
            if "dash_stroke" in sr:
                _validate_dash_stroke(sr["dash_stroke"], page_units=not summary)
        if (
            sr["kind"] in ("scatter", "line")
            and not sr.keys() - chartfields.ERROR_SYMBOL_SERIES_KEYS
            and "marker_stride" not in style
            and not projection
        ):
            styles.symbol_parents[s_id] = sr
        if "error_anchor" in sr:
            anchor = sr["error_anchor"]
            _keys(anchor, chartfields.ERROR_ANCHOR_KEYS, "error anchor")
            parent = styles.symbol_parents.get(_str(anchor.get("symbol"), "error anchor symbol"))
            if (
                sr["kind"] != "errorbar"
                or not isinstance(sr.get("yerr"), str)
                or not sr["yerr"]
                or sr.keys() - chartfields.ANCHORED_ERROR_SERIES_KEYS
                or not parent
                or (parent["kind"] == "line" and "band_fill" not in anchor)
                or any(parent[k] != sr[k] for k in ("axes", "x", "y"))
                or "color" in anchor
                and (anchor["color"] != "edge" or "color" in style)
            ):
                raise ChartModelError("chart_model_invalid", "invalid error bar symbol parent")
            if "band_fill" in anchor:
                # A connected pair of bounds keeps the worksheet magnitudes.
                # Its brush is fixed or tinted from the live outline.
                fill = anchor["band_fill"]
                if (
                    not (
                        _is_rgb(fill)
                        or fill == "none"
                        or (type(fill) in (float, int) and 0 <= fill <= 100 and int(fill) == fill)
                    )
                    or style.get("linestyle") != "none"
                    or {"capsize", "cap_thickness"}.intersection(style)
                    or "style_sources" in sr
                    or (fill == "none" and "alpha" in style)
                ):
                    raise ChartModelError("chart_model_invalid", "invalid error band")
        if "bar_anchor" in sr:
            bars.anchor(sr, style)
        if "anchored_stack" in sr:
            _validate_anchored_stack(sr, axis, columns, style, projection)
        if "indexed_stack" in sr:
            bars.indexed_stack(sr, axis, columns, style)
        if sr["kind"] in ("bar", "errorbar") and "yerr" in sr:
            key = sr["yerr"]
            if not isinstance(key, str) or key not in columns:
                raise ChartModelError("chart_data_invalid", f"series[{i}].yerr must name a column")
            errors = columns[key]
            if (
                not errors
                or len(errors) != len(columns[sr["x"]])
                or len(errors) != len(columns[sr["y"]])
                or any(isinstance(v, str) or v < 0 for v in errors)
            ):
                raise ChartModelError(
                    "chart_data_invalid",
                    f"series[{i}] error magnitudes must be aligned and nonnegative",
                )
        if (
            not radar
            and (sr["kind"] == "region" or "region" in sr)
            and not {"notched_box", "quartile_box"}.intersection(sr)
        ):
            _validate_region_series(sr, axis, columns, style, grouped_scatters)
        _validate_band(sr, axis, columns, i)
        _validate_series_style(sr, axis, columns, style, i)
        if "reference_line" in sr:
            _validate_reference_line(sr, axis, columns, style)
        if "segment_heads" in sr:
            _validate_segment_heads(sr, axis, columns, style)

    _validate_axis_series(axes_by_id, members_by_axis, sources, columns)
    for sr in series:
        if "center_series" in sr.get("region", {}):
            center = sources.get(_str(sr["region"]["center_series"], "region centre"))
            if (
                not center
                or center["kind"] != "scatter"
                or {"ternary", "bar_anchor", "y_offset"}.intersection(center)
                or any(center[key] != sr[key] for key in ("axes", "x", "y"))
            ):
                raise ChartModelError(
                    "chart_model_invalid", "region centre markers must share its coordinates"
                )

    differences = model.get("column_differences", {})
    formula_columns = set(differences) | {k for pair in differences.values() for k in pair}
    if (summary_inputs | formula_columns) & summary_targets or summary_targets & {
        view["column"] for view in views.values()
    }:
        raise ChartModelError("chart_data_invalid", "box summary inputs must be observations")
    bars.verify_clearances()


def _validate_missing_rows(sr, axis, columns, projection):
    if "missing_rows" in sr:
        rings = (
            sr["kind"] == "region"
            and isinstance(sr.get("region"), dict)
            and sr["region"].get("shape") == "polygon"
            and sr["missing_rows"] == "break"
        )
        if (
            sr["missing_rows"] not in chartfields.MISSING_ROWS_VALUES
            or sr["missing_rows"] == "close"
            and sr["kind"] != "line"
            or (sr["kind"] not in ("line", "scatter", "band") and not rings)
            or axis.get("kind", "numeric") != "numeric"
            or projection
            or "connection" in sr
            and (sr["connection"] != "bspline" or sr["missing_rows"] == "close")
            or sr.keys() - chartfields.MISSING_ROWS_SERIES_KEYS
        ):
            raise ChartModelError(
                "chart_model_invalid", "missing rows require an ordinary numeric curve"
            )
    if "skip_missing" in sr:
        if (
            sr["skip_missing"] is not True
            or not projection
            or "camera" not in projection
            or sr["kind"] not in ("line", "band")
            or sr["kind"] == "band"
            and sr.get("to_axis_floor") is not True
        ):
            raise ChartModelError(
                "chart_model_invalid", "missing-row selection requires a spatial curve"
            )
    xy = columns[sr["x"]], columns[sr["y"]]
    if (
        not xy[0]
        or len(xy[0]) != len(xy[1])
        or any(isinstance(v, str) and v != "" for col in xy for v in col)
    ):
        raise ChartModelError("chart_data_invalid", "invalid nullable curve columns")
    if sr.get("missing_rows") == "close" or sr["kind"] == "region":
        closed_paths(*xy)


def _validate_solid_shape(sr):
    if "bar_volume" in sr:
        _keys(sr["bar_volume"], chartfields.BAR_VOLUME_KEYS, "spatial interval footprint")
    if spec := sr.get("bar_volume") or solid_bar_plane(sr):
        if "shape_source" in spec and (
            "shape" in spec
            or "width_source" not in spec
            or spec["shape_source"] != spec["width_source"]
        ):
            raise ChartModelError("chart_model_invalid", "unresolved spatial shape owner")
        if "shape" in spec and spec["shape"] not in VOLUME_SHAPES:
            raise ChartModelError("chart_model_invalid", "unknown spatial column shape")
        if "face_shading" in spec:
            shades = spec["face_shading"]
            if (
                not isinstance(shades, list)
                or len(shades) != 3
                or any(
                    not isinstance(pair, list)
                    or len(pair) != 2
                    or any(not 0 <= _finite(value, "face intensity") <= 1 for value in pair)
                    for pair in shades
                )
            ):
                raise ChartModelError("chart_model_invalid", "invalid spatial face shading")
        if "face_inset" in spec and not 0 <= _finite(spec["face_inset"], "face inset") <= 1:
            raise ChartModelError("chart_model_invalid", "invalid spatial face inset")


class _BarSources:
    """Earlier bars supply widths and coordinates. Error-bar clearances can point forward."""

    def __init__(self):
        self.stack_axes = {}
        self.stack_owners = {}
        self.indexed_bars = {}
        self.volume_widths = {}
        self.plane_widths = {}
        self.solid_planes = set()
        self.anchored_markers = {}
        self.clearances = []

    def volume(self, sr, axis, columns, style, projection):
        spec = sr["bar_volume"]
        if "height_colors" in spec:
            colors = spec["height_colors"]
            if (
                not isinstance(colors, list)
                or not 2 <= len(colors) <= 256
                or not all(_is_rgb(c) for c in colors)
            ):
                raise ChartModelError("chart_model_invalid", "invalid spatial colour ramp")
        _keys(style, chartfields.BAR_VOLUME_STYLE_KEYS, "spatial interval style")
        _keys(sr, chartfields.BAR_VOLUME_SERIES_KEYS, "spatial interval")
        if (
            not projection
            or "camera" not in projection
            or "source" in projection
            or sr["kind"] != "bar"
            or ("width_fraction" in spec) == ("width_source" in spec)
            or "depth_axis" in spec
            and (
                spec["depth_axis"] not in chartfields.DEPTH_AXIS_VALUES
                or "secondary_z" not in projection
            )
            or axis.get("xscale") != "linear"
            or axis.get("yscale") != "linear"
            or "width_fraction" in spec
            and not 0 < _finite(spec["width_fraction"], "bar footprint fraction") <= 1
        ):
            raise ChartModelError("chart_model_invalid", "invalid spatial interval")
        xy = [
            columns.get(_str(key, "spatial coordinate"))
            for key in (sr.get("x"), spec.get("y_column"), sr.get("y"))
        ]
        if (
            not all(xy)
            or len({len(c) for c in xy}) != 1
            or axis.get("y_category_column", spec["y_column"]) != spec["y_column"]
            or any(isinstance(v, str) for v in xy[2])
            or any(
                any(isinstance(v, str) for v in cells) and name != axis.get(binding)
                for cells, name, binding in (
                    (xy[0], sr["x"], "category_column"),
                    (xy[1], spec["y_column"], "y_category_column"),
                )
            )
        ):
            raise ChartModelError("chart_data_invalid", "unaligned spatial interval coordinates")
        coordinates = (sr["axes"], sr["x"], spec["y_column"])
        if "cell_grid" in spec:
            _validate_matrix_columns(sr, spec, columns)
        if "stack_by" in spec and (
            spec["stack_by"] not in chartfields.STACK_BY_VALUES
            or "baseline_column" in sr
            or "depth_axis" in spec
            or "height_colors" in spec
        ):
            raise ChartModelError("chart_model_invalid", "invalid spatial stack")
        coordinates += (spec.get("stack_by"),)
        if "width_fraction" in spec:
            self.volume_widths[sr["id"]] = coordinates
        elif self.volume_widths.get(_str(spec["width_source"], "bar width owner")) != coordinates:
            raise ChartModelError("chart_model_invalid", "unresolved spatial footprint owner")

    def plane(self, sr, axis, columns, style, projection):
        plane = sr["bar_plane"]
        _keys(plane, chartfields.BAR_PLANE_KEYS, "spatial bar plane")
        _keys(sr, chartfields.BAR_PLANE_SERIES_KEYS, "spatial bar")
        if (
            not projection
            or "camera" not in projection
            or "source" in projection
            or sr["kind"] != "bar"
            or plane.get("axes") not in chartfields.BAR_PLANE_AXES_VALUES
            or axis.get("xscale") != "linear"
            or axis.get("yscale") != "linear"
            or ("width_fraction" in plane) == ("width_source" in plane)
            or {"bar_width", "bar_width_fraction"} & style.keys()
        ):
            raise ChartModelError("chart_model_invalid", "invalid spatial bar plane")
        _finite(plane.get("position"), "fixed plane coordinate")
        coordinates = (sr["axes"], sr["x"])
        if "width_fraction" in plane:
            if not 0 <= _finite(plane["width_fraction"], "bar spacing fraction") <= 1:
                raise ChartModelError("chart_model_invalid", "invalid spatial bar width")
            self.plane_widths[sr["id"]] = coordinates
        elif self.plane_widths.get(_str(plane["width_source"], "bar width owner")) != coordinates:
            raise ChartModelError("chart_model_invalid", "unresolved shared spatial bar width")
        solid = solid_bar_plane(sr)
        if solid:
            if plane["axes"] != "xy" or (
                "shape_source" in plane and plane["shape_source"] not in self.solid_planes
            ):
                raise ChartModelError("chart_model_invalid", "invalid solid bar plane")
            if "depth_width" in plane and _finite(plane["depth_width"], "bar footprint depth") < 0:
                raise ChartModelError("chart_model_invalid", "negative bar footprint depth")
            if "key_edge" in plane and not _RGB.fullmatch(str(plane["key_edge"])):
                raise ChartModelError("chart_model_invalid", "invalid legend key edge")
            self.solid_planes.add(sr["id"])
            self.indexed_bars[sr["id"]] = (sr["axes"], sr["x"], sr["y"])
        elif any(key in plane for key in ("depth_width", "face_inset", "face_shading", "key_edge")):
            raise ChartModelError("chart_model_invalid", "face geometry requires solid bars")
        xs, ys = columns.get(sr["x"], []), columns.get(sr.get("y"), [])
        if (
            not xs
            or len(xs) != len(ys)
            or any(isinstance(v, str) for v in ys)
            or (
                not solid
                or sr["x"]
                not in (axis.get("row_tick_labels", {}).get("x"), axis.get("category_column"))
            )
            and any(isinstance(v, str) for v in xs)
        ):
            raise ChartModelError("chart_data_invalid", "unaligned spatial bar coordinates")

    def layout(self, sr, axis, columns):
        if "orientation" in sr and "interval" not in sr:
            _keys(sr, chartfields.HORIZONTAL_BAR_SERIES_KEYS, "horizontal bar")
            if (
                sr["orientation"] not in chartfields.SERIES_ORIENTATION_VALUES
                or sr["kind"] != "bar"
            ):
                raise ChartModelError("chart_model_invalid", "invalid horizontal bar")
            xs, ys = columns[sr["x"]], columns[sr["y"]]
            if (
                axis.get("kind", "numeric") != "numeric"
                or axis["xscale"] != "linear"
                or axis["yscale"] != "linear"
            ):
                raise ChartModelError("chart_model_invalid", "horizontal bars require linear axes")
            if (
                len(xs) != len(ys)
                or any(isinstance(v, str) for v in xs)
                or not axis.get("y_category_column")
                and any(isinstance(v, str) for v in ys)
            ):
                raise ChartModelError("chart_data_invalid", "invalid horizontal bar coordinates")
        if "grouped_intervals" in sr:
            spec = sr["grouped_intervals"]
            _keys(spec, chartfields.GROUPED_INTERVAL_BARS_KEYS, "grouped interval bars")
            colors = spec.get("colors")
            if (
                sr.get("orientation") != "horizontal"
                or ("baseline_column" in sr) == ("group_column" in spec)
                or axis.get("y_category_column") != sr["y"]
                or "labels_visible" in spec
                and type(spec["labels_visible"]) is not bool
                or not 0 <= _finite(spec.get("gap_fraction"), "row gap") < 1
                or not isinstance(colors, list)
                or not 1 <= len(colors) <= 1024
                or not all(_is_rgb(c) for c in colors)
            ):
                raise ChartModelError("chart_model_invalid", "invalid grouped interval bars")
            if "group_column" in spec:
                groups = columns.get(_str(spec["group_column"], "bar group column"), [])
                if len(groups) != len(columns[sr["y"]]) or not all(
                    isinstance(v, str) for v in groups
                ):
                    raise ChartModelError("chart_data_invalid", "unaligned bar group column")
            if "row_label_colors" in spec or "row_labels_visible" in spec:
                palette = spec.get("row_label_colors")
                if (
                    "group_column" not in spec
                    or type(spec.get("row_labels_visible")) is not bool
                    or not isinstance(palette, list)
                    or not 1 <= len(palette) <= 1024
                    or not all(_is_rgb(c) for c in palette)
                ):
                    raise ChartModelError("chart_model_invalid", "invalid grouped row labels")
        if "baseline_column" in sr:
            _keys(sr, chartfields.FLOATING_BAR_SERIES_KEYS, "floating bar")
            if sr["kind"] != "bar" or axis["yscale"] != "linear":
                raise ChartModelError("chart_model_invalid", "invalid floating bar")
            start = columns.get(_str(sr["baseline_column"], "bar baseline column"))
            end = columns[sr["x"] if "orientation" in sr else sr["y"]]
            if (
                start is None
                or "orientation" not in sr
                and any(isinstance(v, str) for v in columns[sr["x"]])
                or len(start) != len(end)
                or len(columns[sr["x"]]) != len(columns[sr["y"]])
                or any(
                    isinstance(a, str) or isinstance(b, str) or not math.isfinite(b - a)
                    for a, b in zip(start, end)
                )
            ):
                raise ChartModelError("chart_data_invalid", "invalid floating bar endpoints")
            if "orientation" not in sr:
                self.indexed_bars[sr["id"]] = (sr["axes"], sr["x"], sr["y"])
        if "bar_gradient" in sr:
            colors = sr["bar_gradient"]
            if (
                sr.get("orientation") != "horizontal"
                or "fill_scale" in sr
                or not isinstance(colors, list)
                or not 2 <= len(colors) <= 256
                or not all(_is_rgb(c) for c in colors)
            ):
                raise ChartModelError("chart_model_invalid", "invalid bar colour stops")

    def anchor(self, sr, style):
        anchor = sr["bar_anchor"]
        _keys(anchor, chartfields.BAR_ANCHOR_KEYS, "bar anchor")
        if "markers" in anchor or "stem_profiles" in anchor:
            if (
                sr["kind"] != "line"
                or anchor.get("order") != "x"
                or ("markers" in anchor and "stem_profiles" in anchor)
            ):
                raise ChartModelError(
                    "chart_model_invalid", "marker profiles need one column-top owner"
                )
            profiles = anchor["markers"] if "markers" in anchor else anchor["stem_profiles"]
            _validate_markers(profiles)
            if "stem_profiles" in anchor and any("stem_bounds" not in m for m in profiles):
                raise ChartModelError("chart_model_invalid", "missing error stem bounds")
        parent = self.indexed_bars.get(_str(anchor.get("series"), "bar anchor series"))
        if (
            sr["kind"] not in ("line", "scatter", "errorbar")
            or parent != (sr["axes"], sr["x"], sr["y"])
            or "y_offset" in sr
            or (
                "order" in anchor
                and (
                    anchor["order"] not in chartfields.BAR_ANCHOR_ORDER_VALUES
                    or sr["kind"] != "line"
                )
            )
            or "gaps" in anchor
            and (
                anchor["gaps"] is not True
                or sr["kind"] != "line"
                or set(anchor) != set(chartfields.GAP_ANCHOR_KEYS)
                or "connection" in sr
            )
            or (
                "marker_edge" in anchor
                and (
                    sr["kind"] != "errorbar"
                    or not isinstance(sr.get("yerr"), str)
                    or not sr["yerr"]
                )
            )
            or (
                "color" in anchor
                and (
                    not (
                        (anchor["color"] == "edge" and sr["kind"] == "errorbar")
                        or (
                            anchor["color"] == "face"
                            and sr["kind"] == "line"
                            and anchor["series"] in self.solid_planes
                        )
                    )
                    or "color" in style
                )
            )
        ):
            raise ChartModelError("chart_model_invalid", "incompatible bar anchor")
        if sr["kind"] in ("line", "scatter") and "marker_stride" not in style:
            self.anchored_markers[sr["id"]] = anchor["series"]
        if "marker_edge" in anchor:
            self.clearances.append((_str(anchor["marker_edge"], "error marker"), anchor["series"]))

    def indexed_stack(self, sr, axis, columns, style):
        self.indexed_bars[sr["id"]] = (sr["axes"], sr["x"], sr["y"])
        stack = sr["indexed_stack"]
        _keys(stack, chartfields.INDEXED_COLUMN_STACK_KEYS, "indexed column stack")
        steps = stack.get("span_steps")
        if (
            "x_mode" in stack
            and stack["x_mode"] not in chartfields.STACK_X_MODE_VALUES
            or "paint_order" in stack
            and stack["paint_order"] not in chartfields.STACK_PAINT_ORDER_VALUES
        ):
            raise ChartModelError("chart_model_invalid", "unknown column position or paint order")
        _str(stack.get("group"), "column stack group")
        width = _finite(stack.get("span"), "column cluster width")
        if "span_steps" in stack and (
            type(steps) is not int
            or not 1 <= steps <= 65535
            or not 0 < width <= 1
            or not math.isclose(width * steps, round(width * steps), rel_tol=0, abs_tol=1e-9)
            or round(width * steps) < 1
        ):
            raise ChartModelError("chart_model_invalid", "invalid column span resolution")
        host = axis.get("right_y_of", axis["id"])
        if (
            sr["kind"] != "bar"
            or not 0 < width <= 1
            or (axis.get("kind", "numeric") != "numeric" and axis.get("category_column") != sr["x"])
            or axis["xscale"] != "linear"
            or axis["yscale"] != "linear"
            or "bar_width" in style
            or self.stack_axes.setdefault(host, (sr["x"], width, steps)) != (sr["x"], width, steps)
            or self.stack_owners.setdefault((host, stack["group"]), axis["id"]) != axis["id"]
        ):
            raise ChartModelError("chart_model_invalid", "incompatible indexed column stack")
        if stack.get("x_mode") == "data" and (
            axis.get("kind", "numeric") != "numeric"
            or any(isinstance(v, str) for v in columns[sr["x"]])
        ):
            raise ChartModelError("chart_data_invalid", "data-positioned columns require numeric X")
        heights = columns[sr["y"]]
        if (
            len(heights) != len(columns[sr["x"]])
            or not heights
            or any(isinstance(v, str) and v != "" for v in heights)
        ):
            raise ChartModelError("chart_data_invalid", "unaligned stacked column heights")

    def verify_clearances(self):
        if any(self.anchored_markers.get(symbol) != parent for symbol, parent in self.clearances):
            raise ChartModelError("chart_model_invalid", "unknown error marker on this column")


def _validate_height_surface(sr, axis, grids, projection, sole_series):
    _keys(sr, chartfields.HEIGHT_SURFACE_SERIES_KEYS, "matrix height surface")
    spec = sr.get("image_spec")
    surface = sr["height_surface"]
    _keys(surface, chartfields.HEIGHT_SURFACE_KEYS, "matrix height surface")
    walls = surface.get("walls", [])
    if (
        (
            "walls" in surface
            and (
                not isinstance(walls, list)
                or len(walls) != 2
                or not all(c == "none" or _is_rgb(c) for c in walls)
            )
        )
        or sr["kind"] != "image"
        or not sole_series
        or "view" not in (projection or {}).get("camera", {})
        or not isinstance(spec, dict)
        or axis.get("kind", "numeric") != "numeric"
        or axis["xscale"] != "linear"
        or axis["yscale"] != "linear"
        or "right_y_of" in axis
        or {"cell_gaps", "cell_groups", "masked_value"}.intersection(spec)
        or "labels" in grids[sr["grid"]]
    ):
        raise ChartModelError("chart_model_invalid", "invalid matrix height surface")


def _validate_interval_scale(sr, axis, sources, style):
    if "interval_scale_source" in sr:
        source = _str(sr["interval_scale_source"], "interval colour scale")
        owner = sources.get(source)
        keys = (
            chartfields.INTERVAL_BAND_KEYS
            if sr["kind"] == "band"
            else chartfields.INTERVAL_LINE_KEYS
        )
        if (
            not owner
            or "stroke_scale" not in owner
            or owner["axes"] != sr["axes"]
            or "depth_projection" not in axis
            or sr["kind"] not in ("line", "band")
            or (sr["kind"] == "band" and not sr.get("to_axis_floor"))
            or sr.keys() - keys
            or style.keys() - chartfields.LINE_ALPHA_STYLE_KEYS
        ):
            raise ChartModelError("chart_model_invalid", "unresolved interval colour scale")
    if "stroke_scale" in sr and "depth_projection" in axis:
        if (
            not isinstance(sr["stroke_scale"], dict)
            or sr["stroke_scale"].get("column") != sr["y"]
            or "vectors" in sr["stroke_scale"]
        ):
            raise ChartModelError(
                "chart_model_invalid", "projected colour scale requires its own ordinates"
            )


def _validate_line_geometry(sr, axis, columns, style):
    if "marker_geometry" in sr:
        _keys(
            sr,
            chartfields.EVENT_SERIES_KEYS
            if "event_span" in sr
            else chartfields.MARKER_GEOMETRY_SERIES_KEYS,
            "scatter symbols",
        )
        geometry = sr["marker_geometry"]
        _validate_markers(geometry, line=True)
        shapes = {marker["shape"] for marker in geometry}
        if (
            sr["kind"] not in ("scatter", "line")
            or not isinstance(style.get("marker"), str)
            or style["marker"] not in shapes
            or len(geometry) != len(shapes)
        ):
            raise ChartModelError("chart_model_invalid", "unresolved scatter marker geometry")
    if "connection" in sr and (
        sr["kind"] != "line"
        or sr["connection"] not in LINE_CONNECTIONS
        or axis.get("kind", "numeric") != "numeric"
    ):
        raise ChartModelError("chart_model_invalid", "invalid line connection")
    if sr.get("connection") == "akima":
        if not _solid_top_line(sr):
            raise ChartModelError("chart_model_invalid", "Akima interpolation requires column tops")
        column = columns.get(_str(sr.get("x"), "Akima coordinates"), [])
        if axis.get("row_tick_labels", {}).get("x") != sr["x"] and not (
            all(not isinstance(x, str) for x in column)
            and (
                all(b > a for a, b in zip(column, column[1:]))
                or all(b < a for a, b in zip(column, column[1:]))
            )
        ):
            raise ChartModelError("chart_data_invalid", "Akima coordinates must be ordered")


def _validate_event_span(sr, axis, columns):
    span = sr["event_span"]
    _keys(span, chartfields.EVENT_SPAN_KEYS, "event span")
    if (
        sr["kind"] != "line"
        or any(key in sr for key in ("connection", "y_offset", "bar_anchor"))
        or not (
            axis.get("kind", "numeric") == "numeric"
            or (
                "angle_scale" in axis.get("polar", {})
                and span.get("axis") == "y"
                and "baseline" in span
            )
        )
        or span.get("axis") not in chartfields.EVENT_SPAN_AXIS_VALUES
        or axis.get(span["axis"] + "scale", "linear") != "linear"
        or sum(k in span for k in ("length", "baseline", "end_column")) != 1
        or "head_pt" in span
        and not {"end_column", "baseline"}.intersection(span)
        or (
            "filled_head" in span
            and ("head_pt" not in span or type(span["filled_head"]) is not bool)
        )
        or ("length" in span and _finite(span["length"], "event span length") <= 0)
    ):
        raise ChartModelError("chart_model_invalid", "invalid observation stroke")
    if "baseline" in span:
        _finite(span["baseline"], "event span baseline")
    if "end_column" in span:
        dim = span["axis"]
        other = "y" if dim == "x" else "x"
        names = [sr.get(dim), span["end_column"], sr.get(other)]
        if any(not isinstance(k, str) or k not in columns for k in names):
            raise ChartModelError("chart_data_invalid", "missing observation endpoint column")
        start, end, rows = (columns[k] for k in names)
        numbered = axis.get("row_tick_labels", {}).get(other) == sr.get(other)
        if (
            len(start) != len(end)
            or len(start) != len(rows)
            or not start
            or not all(type(v) in (int, float) for col in (start, end) for v in col)
            or not numbered
            and not all(type(v) in (int, float) for v in rows)
        ):
            raise ChartModelError("chart_data_invalid", "unaligned observation endpoints")
    if "head_pt" in span:
        head = span["head_pt"]
        if (
            not isinstance(head, list)
            or len(head) != 2
            or not all(_finite(v, "arrowhead points") >= 0 for v in head)
        ):
            raise ChartModelError("chart_model_invalid", "invalid observation arrowhead")


def _validate_raster_style(sr, axis, style, projection, sole_series):
    if "raster_extent" in sr:
        extent = sr["raster_extent"]
        if (
            sr["kind"] != "image"
            or "image_spec" in sr
            or "cbar_node" in sr
            or projection
            or axis.get("kind", "numeric") != "numeric"
            or axis["xscale"] != "linear"
            or axis["yscale"] != "linear"
            or not sole_series
            or not isinstance(extent, list)
            or len(extent) != 4
        ):
            raise ChartModelError("chart_model_invalid", "invalid continuous image plane")
        left, right, bottom, top = (_finite(v, "raster_extent") for v in extent)
        if left >= right or bottom >= top:
            raise ChartModelError("chart_model_invalid", "invalid continuous image extent")
    if "image_spec" in sr:
        if sr["kind"] != "image" or {"cmap", "vmin", "vmax"}.intersection(style):
            raise ChartModelError("chart_model_invalid", "conflicting image colour specification")
        _validate_image_spec(sr["image_spec"])
        if "cbar_node" in sr and "colorbar_rect" not in sr["image_spec"]:
            raise ChartModelError("chart_model_invalid", "image colour scale node has no rectangle")


def _validate_pie(sr, axis, columns, style, sole_series):
    spec = sr.get("pie")
    _keys(spec, chartfields.PIE_SECTORS_KEYS, "pie sectors")
    _keys(sr, chartfields.PIE_SERIES_KEYS, "pie series")
    _keys(style, chartfields.SECTOR_PEN_KEYS, "sector pen")
    scale = spec.get("scale")
    if "scale" in spec:
        _keys(scale, chartfields.COLOR_SCALE_KEYS, "sector scale")
        _validate_color_scale(scale)
    x_key = _str(sr.get("x"), "sector category")
    weight_key = _str(sr.get("y"), "sector weight")
    subcategories = spec.get("subcategories", [])
    if (
        ("scale" in spec or "sibling_lightness" in spec) != ("subcategories" in spec)
        or ("sibling_lightness" in spec and "scale" in spec)
        or (
            "continue_final_ramp" in spec
            and ("sibling_lightness" not in spec or type(spec["continue_final_ramp"]) is not bool)
        )
        or ("colors" in spec) == ("scale" in spec)
        or ("cbar_node" in sr and (not scale or "colorbar_rect" not in scale))
        or not isinstance(subcategories, list)
        or ("subcategories" in spec and not 1 <= len(subcategories) <= 15)
        or not all(isinstance(key, str) and key in columns for key in subcategories)
        or (subcategories and len({x_key, weight_key, *subcategories}) != len(subcategories) + 2)
        or ("labels" in spec and subcategories)
    ):
        raise ChartModelError("chart_model_invalid", "invalid hierarchical sector source")
    colors = scale["colors"] if scale else spec.get("colors")
    if (
        sr["kind"] != "pie"
        or not (
            style.get("edgecolor", "none") == "none"
            or _is_rgb(_str(style["edgecolor"], "sector outline"))
        )
        or _finite(style.get("linewidth", 0), "sector linewidth") < 0
        or axis.get("kind", "numeric") != "numeric"
        or any(axis[k] != "linear" for k in ("xscale", "yscale"))
        or not sole_series
        or not 0 < _finite(spec.get("radius"), "sector radius") <= 655.35
        or not 0 < _finite(spec.get("sweep_angle", 360), "sector sweep") <= 360
        or ("color_by_row" in spec and (spec["color_by_row"] is not True or subcategories or scale))
        or not 0 <= _finite(spec.get("hole_fraction", 0), "sector hole") < 1
        or ("min_label_percent" in spec and not subcategories)
        or not 0 <= _finite(spec.get("min_label_percent", 0), "minimum label percentage") <= 100
        or ("ring_gap" in spec and not subcategories)
        or _finite(spec.get("ring_gap", 0), "sector ring spacing") < -1
        or not 0 <= _finite(spec.get("start_angle"), "sector start") < 360
        or type(spec.get("clockwise")) is not bool
        or not isinstance(colors, list)
        or not 1 <= len(colors) <= 1024
        or not all(_is_rgb(c) for c in colors)
    ):
        raise ChartModelError("chart_model_invalid", "invalid pie frame or brush")
    xs = columns.get(x_key, [])
    ys = columns.get(weight_key, [])
    if (
        not xs
        or len(xs) != len(ys)
        or not all(isinstance(x, str) and x for x in xs)
        or len(set(xs)) > 1024
        or any(type(y) not in (int, float) or y < 0 for y in ys)
        or max(ys) <= 0
    ):
        raise ChartModelError(
            "chart_data_invalid", "expected aligned categories and nonnegative weights"
        )
    for key in subcategories:
        values = columns[key]
        if len(values) != len(xs) or not all(isinstance(v, str) and v for v in values):
            raise ChartModelError("chart_data_invalid", "unaligned sector category rows")
    if "sibling_lightness" in spec:
        steps = spec["sibling_lightness"]
        if (
            not isinstance(steps, list)
            or len(steps) != len(subcategories)
            or any(type(step) is not int or abs(step) > 240 for step in steps)
        ):
            raise ChartModelError("chart_model_invalid", "invalid sibling lightness steps")
    if "global_categories" in spec:
        keys = spec["global_categories"]
        if (
            not isinstance(keys, list)
            or not keys
            or any(key not in (x_key, *subcategories) for key in keys)
            or len(set(keys)) != len(keys)
        ):
            raise ChartModelError("chart_model_invalid", "invalid global category columns")
    if "sector_order" in spec:
        order = spec["sector_order"]
        if (
            not isinstance(order, dict)
            or not order
            or any(
                key not in (x_key, *subcategories)
                or not isinstance(rows, list)
                or not 1 <= len(rows) <= 1024
                or any(type(row) is not int or not 0 <= row < len(xs) for row in rows)
                or len(set(rows)) != len(rows)
                for key, rows in order.items()
            )
        ):
            raise ChartModelError("chart_model_invalid", "invalid sector row order")
    if subcategories:
        # Each distinct prefix creates an independent patch and optional label.
        # Bound the allocation before constructing the Matplotlib scene.
        paths = set()
        levels = [xs, *(columns[key] for key in subcategories)]
        for values in zip(*levels, strict=True):
            for depth in range(1, len(values) + 1):
                paths.add(values[:depth])
            if len(paths) > 1024:
                raise ChartModelError("chart_data_invalid", "too many pie sectors")
    if "labels" in spec:
        label = spec["labels"]
        centered = isinstance(label, dict) and "content" in label
        _keys(
            label,
            chartfields.CENTERED_SECTOR_LABEL_KEYS if centered else chartfields.SECTOR_LABEL_KEYS,
            "sector labels",
        )
        if "fontfamily" in label:
            families = label["fontfamily"]
            if not isinstance(families, list) or not 1 <= len(families) <= 16:
                raise ChartModelError("chart_model_invalid", "invalid sector label font families")
            for family in families:
                _str(family, "sector label font family")
        if "line_box" in label:
            box = label["line_box"]
            if (
                not isinstance(box, list)
                or len(box) != 3
                or any(not 0 < _finite(n, "sector label font metrics") <= 10 for n in box)
            ):
                raise ChartModelError("chart_model_invalid", "invalid sector label line box")
        if centered:
            if (
                label["content"] != "category"
                or type(label.get("bold")) is not bool
                or abs(_finite(label.get("radial_offset"), "sector label offset")) > 328
            ):
                raise ChartModelError("chart_model_invalid", "invalid centered sector labels")
        elif (
            not 0 <= _finite(label.get("distance"), "radial label distance") <= 10
            or type(label.get("decimals")) is not int
            or not 0 <= label["decimals"] <= 12
        ):
            raise ChartModelError("chart_model_invalid", "invalid sector labels")
        _validate_sector_rows(label, len(xs))
    if "ring_labels" in spec:
        policies = spec["ring_labels"]
        if (
            not subcategories
            or not isinstance(policies, list)
            or len(policies) != len(subcategories) + 1
        ):
            raise ChartModelError("chart_model_invalid", "invalid ring label policies")
        for policy in policies:
            if policy is None:
                continue
            _keys(policy, chartfields.RING_LABELS_KEYS, "ring labels")
            if (
                policy.get("content") not in chartfields.SECTOR_LABEL_CONTENT_VALUES
                or type(policy.get("bold")) is not bool
                or type(policy.get("decimals")) is not int
                or not 0 <= policy["decimals"] <= 12
                or not isinstance(policy.get("fontfamily"), str)
                or not policy["fontfamily"]
            ):
                raise ChartModelError("chart_model_invalid", "invalid ring label format")
            if abs(_finite(policy.get("radial_offset", 0), "ring label offset")) > 328:
                raise ChartModelError("chart_model_invalid", "invalid radial label offset")
            _validate_sector_rows(policy, len(xs))


def _validate_interval(sr, axis, columns):
    _keys(sr, chartfields.INTERVAL_SERIES_KEYS, "interval series")
    _keys(sr.get("style", {}), chartfields.INTERVAL_STYLE_KEYS, "interval style")
    spec = sr["interval"]
    _keys(spec, chartfields.INTERVAL_KEYS, "interval")
    horizontal = "orientation" in sr
    if (
        sr["kind"] != "line"
        or axis.get("kind", "numeric") != "numeric"
        or axis["xscale"] != "linear"
        or axis["yscale"] != "linear"
        or "y_stack" in axis
        or horizontal
        and sr["orientation"] not in chartfields.SERIES_ORIENTATION_VALUES
        or spec.get("center") != sr["y" if horizontal else "x"]
        or spec.get("high") != sr["x" if horizontal else "y"]
    ):
        raise ChartModelError("chart_model_invalid", "invalid interval coordinates")
    _str(spec.get("low"), "interval lower bound")
    n = len(columns[spec["center"]])
    for name in spec.values():
        values = columns.get(_str(name, "interval column"))
        if not values or len(values) != n or any(isinstance(v, str) for v in values):
            raise ChartModelError("chart_data_invalid", "unaligned interval columns")
    if any(a > b for a, b in zip(columns[spec["low"]], columns[spec["high"]])):
        raise ChartModelError("chart_data_invalid", "reversed interval")
    if "cap" in spec and any(
        w <= 0 or not math.isfinite(abs(x) + w / 2)
        for x, w in zip(columns[spec["center"]], columns[spec["cap"]])
    ):
        raise ChartModelError("chart_data_invalid", "invalid interval cap width")


def _validate_series_coordinates(sr, axis, columns, columns_with_gaps, grids, grid_widths):
    if "interval" in sr:
        _validate_interval(sr, axis, columns)
    if sr.get("kind") == "image":
        # 图像/网格系列：数据源是 grid，不是 x/y 列
        if "cell_groups" in sr.get("image_spec", {}):
            if axis.get("kind", "numeric") != "numeric" or (axis["xscale"], axis["yscale"]) != (
                "linear",
                "linear",
            ):
                raise ChartModelError(
                    "chart_model_invalid", "grouped cells require linear coordinates"
                )
            _validate_cell_groups(
                sr["image_spec"], grids[sr["grid"]], columns, grid_widths[sr["grid"]]
            )
    else:
        for key in ("x", "y"):
            if (
                sr[key] in columns_with_gaps
                and not sr.get("skip_missing")
                and "missing_rows" not in sr
                and (key != "y" or "indexed_stack" not in sr)
            ):
                raise ChartModelError(
                    "chart_data_invalid", "missing values require stacked column heights"
                )
        category = axis.get("category_column")
        y_category = axis.get("y_category_column")
        if (
            y_category
            and "bar_volume" not in sr
            and (
                ("point_scale" not in sr and sr.get("orientation") != "horizontal")
                or sr["y"] != y_category
            )
        ):
            raise ChartModelError("chart_data_invalid", "series must follow the Y category column")
        if category is not None and (
            sr["x"] != category
            or len(columns[category]) != len(columns[sr["y"]])
            or not y_category
            and any(isinstance(v, str) for v in columns[sr["y"]])
        ):
            raise ChartModelError("chart_data_invalid", "series must follow the category column")


def _validate_polar_series(sr, axis, columns, grids, grid_widths, radar):
    polar_spec = axis.get("polar", {})
    if ("radial_bars" in sr) != ("bar_inner_ratio" in polar_spec):
        raise ChartModelError("chart_model_invalid", "radial bars require a radial bar axis")
    if radar != ("spoke_column" in polar_spec):
        raise ChartModelError("chart_model_invalid", "radar polygons require a spoke axis")
    if radar:
        _keys(sr, chartfields.RADAR_SERIES_KEYS, "radar series")
        _keys(sr["region"], chartfields.RADAR_POLYGON_KEYS, "radar polygon")
        if sr["kind"] != "region" or sr["x"] != polar_spec["spoke_column"]:
            raise ChartModelError("chart_model_invalid", "radar must bind the spoke column")
        if len(columns[sr["x"]]) != len(columns[sr["y"]]) or any(
            isinstance(v, str) for v in columns[sr["y"]]
        ):
            raise ChartModelError("chart_data_invalid", "radar radii must match spoke rows")
    elif "radial_bars" in sr:
        _keys(sr, chartfields.RADIAL_BAR_SERIES_KEYS, "radial bars")
        spec = sr["radial_bars"]
        _keys(spec, chartfields.RADIAL_BAR_GROUPS_KEYS, "radial bar groups")
        groups = columns.get(_str(spec.get("group_column"), "bar group"))
        palette = spec.get("colors")
        if (
            sr["kind"] != "bar"
            or not isinstance(palette, list)
            or not 1 <= len(palette) <= 1024
            or not all(_is_rgb(color) for color in palette)
            or not 0 <= _finite(spec.get("gap_fraction"), "group gap") < 1
        ):
            raise ChartModelError("chart_model_invalid", "invalid grouped radial bars")
        xs, ys = columns[sr["x"]], columns[sr["y"]]
        if (
            not groups
            or not 2 <= len(xs) <= 360
            or not len(xs) == len(ys) == len(groups)
            or not all(isinstance(v, str) and v for v in (*xs, *groups))
            or any(isinstance(v, str) or v < 0 for v in ys)
        ):
            raise ChartModelError(
                "chart_data_invalid", "unaligned radial bar categories or heights"
            )
    elif "sector_column" in polar_spec:
        spec = sr.get("image_spec", {})
        ticks = columns.get(polar_spec["sector_column"])
        if (
            sr["kind"] != "image"
            or "extent" not in spec
            or {"cell_groups", "cell_gaps"}.intersection(spec)
            or "labels" in grids[sr["grid"]]
            or not ticks
            or not all(isinstance(v, str) for v in ticks)
            or not 2 <= len(ticks) <= 360
            or grid_widths[sr["grid"]] != len(ticks)
            or spec["extent"][:2] != [0.5, len(ticks) + 0.5]
            or not 0 <= spec["extent"][2] < spec["extent"][3]
            or axis["ylim"][0] < 0
        ):
            raise ChartModelError(
                "chart_model_invalid", "polar matrix needs one angular tick per grid column"
            )
    elif "angular_category" in polar_spec:
        if (
            sr["kind"] != "scatter"
            or not isinstance(sr.get("point_scale"), dict)
            or sr["point_scale"].get("category_color") is not True
            or sr["x"] != polar_spec["angular_category"]
            or sr["y"] != polar_spec["radial_category"]
        ):
            raise ChartModelError(
                "chart_model_invalid", "categorical polar points must bind both axis columns"
            )
    elif polar_spec:
        _keys(
            sr,
            chartfields.CALIBRATED_POLAR_SERIES_KEYS
            if "angle_scale" in polar_spec
            else chartfields.POLAR_SERIES_KEYS,
            "polar series",
        )
        if sr["kind"] not in ("line", "scatter"):
            raise ChartModelError("chart_model_invalid", "invalid polar series")
        xs, ys = columns[sr["x"]], columns[sr["y"]]
        if len(xs) != len(ys) or any(isinstance(v, str) for values in (xs, ys) for v in values):
            raise ChartModelError(
                "chart_data_invalid", "polar angles and radii require aligned numeric columns"
            )


def _validate_ternary_series(sr, axis, columns):
    if (axis.get("kind") == "ternary") != ("ternary" in sr):
        raise ChartModelError("chart_model_invalid", "ternary axes require three components")
    if "ternary" in sr:
        spec = sr["ternary"]
        _keys(spec, chartfields.TERNARY_SCATTER_KEYS, "ternary scatter")
        if (
            sr["kind"] != "scatter"
            or spec.get("x_vertex") not in chartfields.TERNARY_VERTEX_VALUES
            or axis["xscale"] != "linear"
            or axis["yscale"] != "linear"
            or any(key in sr for key in ("y_offset", "yerr", "bar_anchor"))
        ):
            raise ChartModelError("chart_model_invalid", "invalid ternary scatter projection")
        names = (sr["x"], sr["y"], spec.get("z"))
        if any(not isinstance(key, str) or key not in columns for key in names):
            raise ChartModelError("chart_data_invalid", "unresolved ternary component")
        components = [columns[key] for key in names]
        if (
            not components[0]
            or len({len(values) for values in components}) != 1
            or any(isinstance(value, str) or value < 0 for values in components for value in values)
        ):
            raise ChartModelError("chart_data_invalid", "expected aligned nonnegative compositions")


def _validate_sample_guides(sr, axis, columns):
    if "sample_means" in sr:
        spec = sr["sample_means"]
        _keys(spec, chartfields.SAMPLE_MEANS_KEYS, "sample means")
        names = spec.get("columns")
        if (
            sr["kind"] != "line"
            or axis.get("kind", "numeric") != "numeric"
            or sr.keys() - chartfields.SAMPLE_MEANS_SERIES_KEYS
            or not isinstance(names, list)
            or not names
            or not all(isinstance(k, str) for k in names)
            or names[0] != sr["y"]
            or not 0 <= _finite(spec.get("marker_gap", 0), "marker gap") <= 2
        ):
            raise ChartModelError("chart_model_invalid", "invalid sample mean series")
        if (
            len(columns[sr["x"]]) != len(names)
            or any(isinstance(v, str) for v in columns[sr["x"]])
            or any(
                not columns.get(k) or any(isinstance(v, str) for v in columns[k])
                for k in set(names)
            )
        ):
            raise ChartModelError("chart_data_invalid", "expected numeric samples and positions")
    if "percentile_guide" in sr:
        if (
            sr["kind"] != "line"
            or sr["x"] != sr["y"]
            or not 0 <= _finite(sr["percentile_guide"], "reference percentile") <= 100
            or sr.keys() - chartfields.PERCENTILE_GUIDE_SERIES_KEYS
        ):
            raise ChartModelError("chart_model_invalid", "invalid percentile reference")
        sample = columns.get(sr["x"])
        if not sample or any(type(v) not in (int, float) for v in sample):
            raise ChartModelError("chart_data_invalid", "missing reference observations")


def _validate_histogram(sr, axis, columns):
    normal = "histogram_normal" in sr
    field = "histogram_normal" if normal else "sample_histogram"
    recipe = sr[field]
    grouped = not normal and isinstance(recipe, dict) and recipe.get("normalization") == "count"
    _keys(
        recipe,
        chartfields.HISTOGRAM_NORMAL_KEYS
        if normal
        else chartfields.GROUPED_HISTOGRAM_KEYS
        if grouped
        else chartfields.SAMPLE_HISTOGRAM_KEYS,
        field,
    )
    if grouped:
        labels = columns.get(_str(recipe.get("group_column"), "histogram group column"))
        if (
            not labels
            or type(recipe.get("group_index")) is not int
            or type(recipe.get("group_count")) is not int
            or recipe["group_count"] * len(labels) > MAX_JSON_NODES
            or len(labels) != len(columns.get(sr["x"], []))
            or not all(isinstance(v, str) and v for v in labels)
            or not 0 <= recipe["group_index"] < recipe["group_count"] == len(set(labels))
        ):
            raise ChartModelError("chart_data_invalid", "unresolved histogram group")
    if (
        sr["kind"] not in (("line", "band") if normal else ("bar",))
        or (normal and axis.get("kind", "numeric") != "numeric")
        or sr["x"] != sr["y"]
        or sr.keys() - (*chartfields.LINKED_SERIES_KEYS, field)
        or (
            not normal
            and (type(recipe.get("bins")) is not int or not 1 <= recipe["bins"] <= MAX_JSON_NODES)
        )
        or _finite(recipe.get("step"), "bin width") <= 0
        or (not normal and not grouped and _finite(recipe.get("height"), "histogram height") <= 0)
    ):
        raise ChartModelError("chart_model_invalid", "invalid sample histogram")
    if not normal:
        _finite(recipe.get("baseline"), "histogram baseline")
    _finite(recipe.get("start"), "first bin edge")
    sample = columns.get(sr["x"])
    if not sample or any(type(v) not in (float, int) for v in sample):
        raise ChartModelError("chart_data_invalid", "histogram requires numeric observations")
    if grouped and "cache" in recipe:
        cache = recipe["cache"]
        _keys(cache, chartfields.STORED_GROUP_COUNTS_KEYS, "stored group counts")
        counts = cache.get("counts")
        if (
            not isinstance(cache.get("digest"), str)
            or not re.fullmatch("[0-9a-f]{64}", cache["digest"])
            or not isinstance(counts, list)
            or len(counts) != recipe["bins"]
            or any(type(n) is not int or n < 0 for n in counts)
            or not 1 <= sum(counts) <= MAX_JSON_NODES
        ):
            raise ChartModelError("chart_model_invalid", "invalid stored histogram counts")
        if cache["digest"] == histogram_digest(sample, labels, recipe):
            level = list(dict.fromkeys(labels))[recipe["group_index"]]
            if sum(counts) != labels.count(level):
                raise ChartModelError("chart_data_invalid", "stored histogram group size changed")
    try:
        budget = MAX_JSON_NODES // recipe["group_count"] if grouped else MAX_JSON_NODES
        boxstats.histogram_extent(sample, recipe, budget)
        if normal and (len(sample) < 2 or min(sample) == max(sample)):
            raise ValueError("A normal curve needs two distinct observations")
    except (OverflowError, ValueError) as exc:
        raise ChartModelError("chart_data_invalid", "invalid histogram intervals") from exc


def _validate_box_component(sr, axis, columns):
    field = "notched_box" if "notched_box" in sr else "quartile_box"
    spec = sr[field]
    if field == "quartile_box" and isinstance(spec, dict) and spec.get("part") == "summary":
        return _validate_summary_box(sr, spec, axis, columns)
    _keys(spec, chartfields.BOX_COMPONENT_KEYS, "box component")
    part = spec.get("part")
    kinds = {
        "body": "region",
        "outliers": "scatter",
        "mean": "scatter",
        **dict.fromkeys(("median", "lower", "upper", "low_cap", "high_cap"), "line"),
    }
    if field == "quartile_box":
        kinds.update(percentile_interval="line", sd_interval="line", binned_points="scatter")
        kinds.update(dict.fromkeys(("inner_outliers", "extreme_outliers"), "scatter"))
    if "cache" in spec:
        cache = spec["cache"]
        _keys(cache, chartfields.STORED_BOX_COMPONENT_KEYS, "stored box component")
        stored = cache.get("values")
        if (
            field != "quartile_box"
            or part not in chartfields.BOX_CACHED_PART_VALUES
            or not isinstance(cache.get("digest"), str)
            or not re.fullmatch("[0-9a-f]{64}", cache["digest"])
            or not isinstance(stored, list)
            or len(stored) != (1 if part in ("mean", "median") else 2)
        ):
            raise ChartModelError("chart_model_invalid", "invalid stored box component")
        for v in stored:
            _finite(v, "stored box value")
        if stored[0] > stored[-1]:
            raise ChartModelError("chart_model_invalid", "inverted stored range")
    if "markers" in spec:
        markers = spec["markers"]
        _validate_markers(markers)
        if (
            field != "quartile_box"
            or part not in chartfields.BOX_MARKER_PART_VALUES
            or len({m["shape"] for m in markers}) != len(markers)
        ):
            raise ChartModelError("chart_model_invalid", "invalid box symbol choices")
    if ("binning" in spec) != (part == "binned_points"):
        raise ChartModelError("chart_model_invalid", "expected a binned scatter specification")
    if "binning" in spec:
        bins = spec["binning"]
        _keys(bins, chartfields.DOT_BINS_KEYS, "dot bins")
        if "placement" in bins and bins["placement"] not in chartfields.DOT_BIN_PLACEMENT_VALUES:
            raise ChartModelError("chart_model_invalid", "unknown binned dot placement")
        if "cache" in bins:
            cache = bins["cache"]
            _keys(cache, chartfields.STORED_DOT_BINS_KEYS, "stored dot bins")
            occupied = cache.get("occupied")
            if (
                not isinstance(cache.get("digest"), str)
                or not re.fullmatch("[0-9a-f]{64}", cache["digest"])
                or type(cache.get("peak")) is not int
                or not 1 <= cache["peak"] <= MAX_JSON_NODES
                or not isinstance(occupied, list)
                or not occupied
                or any(type(i) is not int or abs(i) > 2 * MAX_JSON_NODES for i in occupied)
                or occupied != sorted(set(occupied))
            ):
                raise ChartModelError("chart_model_invalid", "invalid stored dot bins")
        _finite(bins.get("start"), "first dot bin")
        if (
            _finite(bins.get("step"), "dot bin width") <= 0
            or _finite(bins.get("height"), "dot stack height") <= 0
        ):
            raise ChartModelError("chart_model_invalid", "invalid dot bin geometry")
    if "whiskers" in spec and (
        field != "quartile_box" or spec["whiskers"] not in chartfields.BOX_WHISKERS_VALUES
    ):
        raise ChartModelError("chart_model_invalid", "unknown whisker rule")
    width = part in chartfields.BOX_WIDTH_PART_VALUES
    if "width_samples" in spec:
        peers = spec["width_samples"]
        if (
            field != "quartile_box"
            or not width
            or not isinstance(peers, list)
            or sr["y"] not in peers
            or any(not isinstance(k, str) or k not in columns for k in peers)
            or len(set(peers)) != len(peers)
        ):
            raise ChartModelError("chart_model_invalid", "invalid box width samples")
    if (
        not isinstance(part, str)
        or (
            "orientation" in spec
            and (
                field != "quartile_box"
                or spec["orientation"] not in chartfields.BOX_ORIENTATION_VALUES
            )
        )
        or kinds.get(part) != sr["kind"]
        or axis.get("kind", "numeric") != "numeric"
        or sr.keys() - (*chartfields.LINKED_SERIES_KEYS, field)
        or (
            "edge_width_ratio" in spec
            and (
                part != "mean"
                or not 0 <= _finite(spec["edge_width_ratio"], "marker edge ratio") <= 1
            )
        )
        or ("width" in spec) != width
        or (width and not _finite(spec["width"], "box width") > 0)
        or ("neck_fraction" in spec) != (part == "body" and field == "notched_box")
        or ("neck_fraction" in spec and not 0 < _finite(spec["neck_fraction"], "notch width") <= 1)
    ):
        raise ChartModelError("chart_model_invalid", "invalid notched box component")
    if (
        len(columns[sr["x"]]) != 1
        or len(columns[sr["y"]]) < 2
        or any(isinstance(v, str) for k in ("x", "y") for v in columns[sr[k]])
    ):
        raise ChartModelError(
            "chart_data_invalid", "expected a box position and numeric observations"
        )
    if "binning" in spec:
        try:
            boxstats.histogram_extent(columns[sr["y"]], spec["binning"], MAX_JSON_NODES)
        except (OverflowError, ValueError) as exc:
            raise ChartModelError("chart_data_invalid", "invalid dot bins") from exc


def _validate_box_summary(sr, columns, views, summary_inputs, summary_targets):
    if sr["kind"] != "scatter" or ("box_summary" in sr and "stored_box_summary" in sr):
        raise ChartModelError("chart_model_invalid", "invalid box summary")
    if "box_summary" in sr:
        spec = sr["box_summary"]
        sizes = chartfields.BOX_SUMMARY_SIZES.copy()
        _keys(spec, chartfields.BOX_SUMMARY_KEYS, "box summary")
        if (
            spec.get("quantile_method") not in chartfields.QUANTILE_METHOD_VALUES
            or not 0 <= _finite(spec.get("whisker_iqr"), "whisker IQR") <= 100
        ):
            raise ChartModelError("chart_model_invalid", "invalid box summary")
        if "median" in spec:
            sizes["median"] = 2
    else:
        spec = sr["stored_box_summary"]
        sizes = chartfields.STORED_BOX_SUMMARY_SIZES
        _keys(spec, chartfields.STORED_BOX_SUMMARY_KEYS, "stored box summary")
        if "calculation" in spec and spec["calculation"] != chartfields.BOX_CALCULATION:
            raise ChartModelError("chart_model_invalid", "unknown box percentile calculation")
        positions = spec.get("positions")
        if not isinstance(positions, list) or not 1 <= len(positions) <= 4:
            raise ChartModelError("chart_model_invalid", "invalid box position columns")
        if not isinstance(sr.get("x"), str) or sr["x"] not in positions:
            raise ChartModelError("chart_data_invalid", "missing box observation positions")
        x = columns.get(sr["x"], [])
        for name in positions:
            target = _str(name, "box position column")
            values = columns.get(target)
            if (
                not x
                or not values
                or target in summary_targets
                or target in views
                or any(type(v) not in (float, int) or v != x[0] for v in values)
            ):
                raise ChartModelError("chart_data_invalid", "invalid box sample positions")
            summary_targets.add(target)
    source = _str(sr.get("y"), "box observations")
    if not columns.get(source) or any(type(v) not in (int, float) for v in columns[source]):
        raise ChartModelError("chart_data_invalid", "invalid box observations")
    summary_inputs.add(source)
    for key, size in sizes.items():
        target = _str(spec.get(key), "box summary column")
        if (
            target in summary_targets
            or target in views
            or target not in columns
            or len(columns[target]) != size
            or any(type(v) not in (float, int) for v in columns[target])
        ):
            raise ChartModelError("chart_data_invalid", "invalid box summary output")
        summary_targets.add(target)


def _validate_row_groups(sr, axis, axes_by_id, columns, style, grouped_scatters):
    group = sr["row_groups"]
    _keys(group, chartfields.ROW_GROUPS_KEYS, "row groups")
    if "zorder" in group and not -5 <= _finite(group["zorder"], "group zorder") <= 50:
        raise ChartModelError("chart_model_invalid", "invalid group zorder")
    if "spokes" in group:
        spokes = group["spokes"]
        _keys(spokes, chartfields.GROUP_SPOKES_KEYS, "group spokes")
        if (
            sr["kind"] != "scatter"
            or spokes.get("center") not in chartfields.SPOKE_CENTER_VALUES
            or not 0 < _finite(spokes.get("linewidth"), "spoke width") <= 100
        ):
            raise ChartModelError("chart_model_invalid", "invalid centroid spokes")
    scatter = sr["kind"] == "scatter"
    if scatter:
        grouped_scatters[sr["id"]] = sr
    profiles = "profile_columns" in group
    if profiles and scatter:
        raise ChartModelError("chart_model_invalid", "profiles require a line series")
    if "marker_gap" in group:
        if (
            not profiles
            or "symbols" in group
            or not 0 < _finite(group["marker_gap"], "marker clearance") <= 10
        ):
            raise ChartModelError("chart_model_invalid", "invalid profile marker clearance")
    if scatter and ("dashes" in group or "symbols" not in group):
        raise ChartModelError("chart_model_invalid", "scatter groups require point symbols")
    if "symbols" in group:
        symbols = group["symbols"]
        _keys(
            symbols,
            chartfields.PROFILE_SYMBOLS_KEYS
            if profiles
            else chartfields.SCATTER_SYMBOLS_KEYS
            if scatter
            else chartfields.LINE_SYMBOLS_KEYS,
            "group symbols",
        )
        markers = symbols.get("markers")
        _validate_markers(markers)
        if "sequence_length" in symbols and (
            "fixed_shape" in symbols
            or type(symbols["sequence_length"]) is not int
            or not len(markers) <= symbols["sequence_length"] <= 1024
        ):
            raise ChartModelError("chart_model_invalid", "invalid group marker sequence")
        shapes = {m["shape"] for m in markers}
        if "fixed_shape" in symbols and (
            not isinstance(symbols["fixed_shape"], str) or symbols["fixed_shape"] not in shapes
        ):
            raise ChartModelError("chart_model_invalid", "unresolved fixed group marker")
        if "fixed_shape" in symbols or (
            isinstance(sr.get("style_sources"), dict) and "marker" in sr["style_sources"]
        ):
            if len(shapes) != len(markers):
                raise ChartModelError("chart_model_invalid", "ambiguous group marker shape")
        if "legend_marker_only" in symbols and type(symbols["legend_marker_only"]) is not bool:
            raise ChartModelError("chart_model_invalid", "invalid legend sample")
        if not (scatter or profiles) and any(
            not 0 <= _finite(symbols.get(key), "marker clearance") <= 10
            for key in ("gap", "legend_gap")
        ):
            raise ChartModelError("chart_model_invalid", "invalid marker clearance")
    group_style = (
        chartfields.SCATTER_GROUP_STYLE_KEYS
        if scatter
        else chartfields.LINE_GROUP_STYLE_KEYS
        if "symbols" in group or "marker_gap" in group
        else chartfields.LINE_ALPHA_STYLE_KEYS
    )
    colors, dashes = group.get("colors"), group.get("dashes", [[]] if scatter else None)
    if (
        sr["kind"] not in ("line", "scatter")
        or axis.get("kind", "numeric") != "numeric"
        or sr.keys() - chartfields.ROW_GROUP_SERIES_KEYS
        or (
            "style_sources" in sr
            and (
                not profiles
                or "symbols" not in group
                or not isinstance(sr["style_sources"], dict)
                or not sr["style_sources"]
                or sr["style_sources"].keys() - chartfields.SYMBOL_SOURCES_KEYS
                or ("marker" in sr["style_sources"] and "fixed_shape" in group["symbols"])
            )
        )
        or style.keys() - group_style
        or (
            ("symbols" in group or "marker_gap" in group)
            and "markersize" not in sr.get("style_sources", {})
            and _finite(style.get("markersize"), "marker size") <= 0
        )
        or not isinstance(colors, list)
        or not 1 <= len(colors) <= 1024
        or not all(_is_rgb(c) for c in colors)
        or not isinstance(dashes, list)
        or not 1 <= len(dashes) <= 1024
        or any(
            not isinstance(d, list)
            or len(d) % 2
            or len(d) > 32
            or any(_finite(v, "dash length") <= 0 for v in d)
            for d in dashes
        )
    ):
        raise ChartModelError("chart_model_invalid", "invalid grouped line appearance")
    if not profiles and ("column" not in group or "profile_axes" in group):
        raise ChartModelError("chart_model_invalid", "unresolved profile or group column")
    levels = row_group_levels(sr, columns)
    xs, ys = columns[sr["x"]], columns[sr["y"]]
    if (
        not levels
        or "column" not in group
        and len(levels) > 1024
        or not (
            all(isinstance(v, str) and v for v in levels)
            or (scatter or "column" not in group)
            and all(type(v) in (int, float) for v in levels)
        )
        or len(levels) != len(ys)
        or not profiles
        and len(xs) != len(ys)
        or any(isinstance(v, str) for col in (xs, ys) for v in col)
        or len(set(levels)) > 1024
        or (
            (
                not (scatter or profiles)
                or group.get("symbols", {}).get("sequence_length", 0)
                > len(group.get("symbols", {}).get("markers", []))
            )
            and "symbols" in group
            and len(set(levels)) > len(group["symbols"]["markers"])
        )
    ):
        raise ChartModelError("chart_data_invalid", "expected aligned grouped observations")
    if "profile_axes" in group:
        owners = group["profile_axes"]
        if (
            not isinstance(owners, list)
            or len(owners) != len(xs)
            or len(set(xs)) != len(xs)
            or any(
                not isinstance(owner, str)
                or owner not in axes_by_id
                or owner != sr["axes"]
                and axes_by_id[owner].get("right_y_of") != sr["axes"]
                for owner in owners
            )
        ):
            raise ChartModelError("chart_model_invalid", "unresolved profile ordinate")
    if profiles:
        names = group["profile_columns"]
        if (
            not isinstance(names, list)
            or len(names) != len(xs)
            or not names
            or names[0] != sr["y"]
            or sr["x"] in names
            or any(
                not isinstance(k, str)
                or k not in columns
                or len(columns[k]) != len(levels)
                or any(type(v) not in (int, float) for v in columns[k])
                for k in names
            )
            or len(set(names)) != len(names)
        ):
            raise ChartModelError(
                "chart_data_invalid", "expected one profile per named worksheet row"
            )


def _validate_bridge(sr, axis, columns, style, sole_series):
    _keys(sr, chartfields.BRIDGE_SERIES_KEYS, "bridge bars")
    spec = sr["bridge"]
    _keys(spec, chartfields.BRIDGE_KEYS, "bridge bars")
    colors = spec.get("colors")
    totals = spec.get("subtotal_rows")
    if (
        sr["kind"] != "bar"
        or sr.get("x") != axis.get("category_column")
        or axis.get("kind") != "categorical"
        or axis["xscale"] != "linear"
        or axis["yscale"] != "linear"
        or not isinstance(colors, list)
        or len(colors) != 3
        or not all(_is_rgb(c) for c in colors)
        or not isinstance(totals, list)
        or not all(type(i) is int and 0 <= i <= 999999999 for i in totals)
        or totals != sorted(set(totals))
        or {"color", "facecolor", "face_tint", "fill_opacity"}.intersection(style)
    ):
        raise ChartModelError("chart_model_invalid", "invalid cumulative column settings")
    if "group_column" in spec and not sole_series:
        raise ChartModelError(
            "chart_model_invalid", "all plots on a faceted axis need a common panel layout"
        )
    if "panel_header" in spec:
        header = spec["panel_header"]
        _keys(header, chartfields.PANEL_HEADER_KEYS, "panel header")
        if (
            "group_column" not in spec
            or not isinstance(header.get("label", ""), str)
            or type(header.get("fontsize")) not in (int, float)
            or not 0 < header["fontsize"] <= 256
            or not isinstance(header.get("fontfamily"), str)
            or not header["fontfamily"]
            or header.get("weight", "normal") not in chartfields.FONT_WEIGHT_VALUES
            or header.get("style", "normal") not in chartfields.FONT_STYLE_VALUES
            or not all(_is_rgb(header.get(k)) for k in ("fill", "color"))
        ):
            raise ChartModelError("chart_model_invalid", "invalid panel header")
    if "group_column" in spec:
        groups = columns.get(_str(spec["group_column"], "bridge group column"), [])
        if len(groups) != len(columns[sr["y"]]) or not all(
            isinstance(g, str) and g for g in groups
        ):
            raise ChartModelError("chart_data_invalid", "unaligned bridge panel groups")
        if len(set(groups)) * len(set(columns[sr["x"]])) > MAX_TABLE_CELLS:
            raise ChartModelError("chart_data_invalid", "too many panel category labels")


def _validate_signed_fill(sr, columns, style):
    inks = sr["signed_fill"]
    _keys(inks, chartfields.SIGNED_FILLS_KEYS, "signed fills")
    if (
        sr["kind"] != "bar"
        or "indexed_stack" in sr
        or "fill_scale" in sr
        or {"color", "facecolor", "face_tint", "fill_opacity"}.intersection(style)
        or any(
            not _is_rgb(_str(inks.get(k), "signed fill colour")) for k in ("positive", "negative")
        )
    ):
        raise ChartModelError("chart_model_invalid", "invalid signed column fills")
    heights = columns[sr["y"]]
    if (
        not heights
        or len(heights) != len(columns[sr["x"]])
        or any(isinstance(v, str) for v in heights)
    ):
        raise ChartModelError(
            "chart_data_invalid", "signed columns require numeric heights at each position"
        )


def _validate_mapped_scale(sr, axis, columns, style, sources, contour):
    polar_spec = axis.get("polar", {})
    points = "point_scale" in sr
    field = "contour_scale" if contour else "point_scale" if points else "stroke_scale"
    spec = sr[field]
    _keys(
        spec,
        chartfields.POINT_SCALE_KEYS
        if points
        else chartfields.CONTOUR_SCALE_KEYS
        if contour
        else chartfields.STROKE_SCALE_KEYS,
        "series colour scale",
    )
    _validate_color_scale(spec)
    density = points and "density" in spec
    if "diameter_step" in spec and (
        not density or not 1e-9 <= _finite(spec["diameter_step"], "symbol diameter step") <= 1
    ):
        raise ChartModelError("chart_model_invalid", "invalid symbol diameter step")
    if density and (
        spec["density"] not in chartfields.SCATTER_DENSITY_VALUES
        or "ternary" not in sr
        or set(spec)
        & {"column", "size_column", "size_key", "float32_diameter_unit", "category_color"}
        or not math.isfinite(spec["levels"][-1] - spec["levels"][0])
    ):
        raise ChartModelError("chart_model_invalid", "invalid derived point scale")
    series_keys = chartfields.DENSITY_SERIES_KEYS if density else chartfields.MAPPED_SERIES_KEYS
    style_keys = (
        chartfields.ALPHA_STYLE_KEYS if points or contour else chartfields.LINE_ALPHA_STYLE_KEYS
    )
    if (
        sr["kind"] != ("contour" if contour else "scatter" if points else "line")
        or not points
        and axis.get("kind", "numeric") not in ("numeric", "polar")
        or style.keys() - style_keys
        or sr.keys() - (*series_keys, field)
        or ("cbar_node" in sr and "colorbar_rect" not in spec)
    ):
        raise ChartModelError("chart_model_invalid", "conflicting mapped series properties")
    category_color = points and "category_color" in spec
    if category_color:
        if (
            spec["category_color"] is not True
            or spec.get("column") != sr["y"]
            or "angular_category" not in polar_spec
            or spec["levels"] != [i + 0.5 for i in range(len(spec["colors"]) + 1)]
            or not _is_rgb(_str(spec.get("edgecolor"), "bubble outline"))
            or not 0 <= _finite(spec.get("edgewidth"), "bubble outline width") <= 100
        ):
            raise ChartModelError("chart_model_invalid", "invalid categorical bubble scale")
    elif "edgecolor" in spec or "edgewidth" in spec:
        raise ChartModelError("chart_model_invalid", "unresolved mapped bubble outline")
    if points:
        factor = _finite(spec.get("diameter_factor"), "diameter scale")
        if (
            "float32_diameter_unit" in spec
            and _finite(spec["float32_diameter_unit"], "stored diameter unit") <= 0
        ):
            raise ChartModelError("chart_model_invalid", "invalid stored diameter unit")
        if factor <= 0 or density and not math.isfinite(factor * factor):
            raise ChartModelError("chart_model_invalid", "invalid bubble diameter scale")
        if "size_key" in spec:
            guide = spec["size_key"]
            _keys(guide, chartfields.BUBBLE_SIZE_GUIDE_KEYS, "bubble size guide")
            rect, values = guide.get("rect"), guide.get("values")
            if "range_count" in guide:
                count = guide["range_count"]
                if "values" in guide or type(count) is not int or not 2 <= count <= 32:
                    raise ChartModelError("chart_model_invalid", "invalid automatic size guide")
            elif (
                not isinstance(values, list)
                or not 1 <= len(values) <= 256
                or any(
                    _finite(v, "guide value") < 0 or not math.isfinite((v * factor) * (v * factor))
                    for v in values
                )
            ):
                raise ChartModelError("chart_model_invalid", "invalid bubble size guide values")
            if (
                not isinstance(rect, list)
                or len(rect) != 4
                or not all(math.isfinite(_finite(v, "guide bounds")) for v in rect)
                or min(rect[2:]) <= 0
                or "fontfamily" in guide
                and not (isinstance(guide["fontfamily"], str) and guide["fontfamily"])
                or not 0 < _finite(guide.get("fontsize"), "guide font") <= 256
                or type(guide.get("visible")) is not bool
                or type(guide.get("stepped_leader", False)) is not bool
            ):
                raise ChartModelError("chart_model_invalid", "invalid bubble size guide")
    keys = [] if category_color or density else [spec.get("column")]
    if "links" in spec:
        links = spec["links"]
        _keys(links, chartfields.LINKS_KEYS, "links")
        marker = sources.get(_str(links.get("markers"), "network marker source"))
        if (
            "vectors" in spec
            or axis.get("kind", "numeric") != "numeric"
            or "depth_projection" in axis
            or (axis["xscale"], axis["yscale"]) != ("linear", "linear")
            or not 0 <= _finite(links.get("curvature"), "link curvature") <= 0.5
            or not isinstance(links.get("transparency_percent"), list)
            or len(links["transparency_percent"]) != 2
            or any(type(v) is not int or not 0 <= v <= 100 for v in links["transparency_percent"])
            or not marker
            or marker.get("kind") != "line"
            or marker.keys() - chartfields.BASE_SERIES_KEYS
            or any(marker.get(k) != sr[k] for k in ("axes", "x", "y"))
            or not isinstance(marker.get("style"), dict)
            or marker["style"].get("marker") != "o"
            or marker["style"].get("linestyle") != "none"
            or _finite(links.get("page_unit_pt"), "link page unit") <= 0
        ):
            raise ChartModelError("chart_model_invalid", "invalid linked network geometry")
        refs = [links.get(k) for k in ("node_keys", "source", "target")] + [spec.get("column")]
        if any(not isinstance(key, str) or key not in columns for key in refs):
            raise ChartModelError("chart_data_invalid", "missing network worksheet column")
        names, starts, ends, weights = (columns[key] for key in refs)
        if (
            len(names) != len(columns[sr["x"]])
            or not all(isinstance(name, str) and name for name in names)
            or len(set(names)) != len(names)
            or not weights
            or len(starts) != len(weights)
            or len(ends) != len(weights)
            or any(type(w) not in (int, float) or abs(w) > 1 for w in weights)
        ):
            raise ChartModelError("chart_data_invalid", "invalid network rows or strengths")
        known = set(names)
        if any(a not in known or b not in known for a, b in zip(starts, ends)):
            raise ChartModelError("chart_data_invalid", "unresolved network endpoint")
        keys = []  # Strengths align to edge rows. XY aligns to node rows.
    if "vectors" in spec:
        vectors = spec["vectors"]
        _keys(vectors, chartfields.VECTORS_KEYS, "vectors")
        if (
            axis.get("kind", "numeric") != "numeric"
            or axis["xscale"] != "linear"
            or axis["yscale"] != "linear"
            or _finite(vectors.get("factor"), "vector scale") <= 0
            or (
                "page_unit_pt" in vectors
                and _finite(vectors["page_unit_pt"], "vector page unit") <= 0
            )
            or _finite(vectors.get("head_length_pt"), "arrowhead length") <= 0
            or not 0 < _finite(vectors.get("head_angle"), "arrowhead angle") < 180
        ):
            raise ChartModelError("chart_model_invalid", "invalid vector geometry")
        keys.extend((vectors.get("direction"), vectors.get("magnitude")))
    if points and not density:
        keys.append(spec.get("size_column"))
    if not category_color and (not points or "category_column" not in axis):
        keys.append(sr["x"])
    if not category_color and (not points or "y_category_column" not in axis):
        keys.append(sr["y"])
    for key in keys:
        if (
            not isinstance(key, str)
            or key not in columns
            or not columns[key]
            or len(columns[key]) != len(columns[sr["x"]])
            or any(isinstance(v, str) for v in columns[key])
        ):
            raise ChartModelError(
                "chart_data_invalid", "mapped series require aligned numeric columns"
            )
    if contour:
        if (axis.get("kind", "numeric"), axis["xscale"], axis["yscale"]) != (
            "numeric",
            "linear",
            "linear",
        ):
            raise ChartModelError("chart_model_invalid", "contours require linear XY axes")
        pairs = list(zip(columns[sr["x"]], columns[sr["y"]], strict=True))
        if len(pairs) < 3 or len(set(pairs)) != len(pairs):
            raise ChartModelError("chart_data_invalid", "contours need distinct finite XY samples")
        (x0, y0), (x1, y1) = pairs[:2]
        if not any((x1 - x0) * (y - y0) != (y1 - y0) * (x - x0) for x, y in pairs[2:]):
            raise ChartModelError("chart_data_invalid", "contour samples are collinear")
    if "vectors" in spec and any(
        v < 0 or not math.isfinite(v * vectors["factor"]) for v in columns[vectors["magnitude"]]
    ):
        raise ChartModelError("chart_data_invalid", "invalid vector length")
    if (
        points
        and not density
        and any(
            v < 0 or not math.isfinite((v * factor) * (v * factor))
            for v in columns[spec["size_column"]]
        )
    ):
        raise ChartModelError(
            "chart_data_invalid", "bubble diameters must yield finite nonnegative areas"
        )


def _validate_bar_scale(sr, axis, columns, style):
    if sr["kind"] != "bar" or "indexed_stack" in sr:
        raise ChartModelError("chart_model_invalid", "column binding requires independent bars")
    required = [sr["x"]] if "orientation" in sr else [sr["x"], sr["y"]]
    if "width_column" in sr:
        if (
            "grouped_intervals" in sr
            or "bar_width" in style
            or "bar_width_fraction" in style
            or axis["xscale"] != "linear"
        ):
            raise ChartModelError("chart_model_invalid", "conflicting column widths")
        required.append(sr["width_column"])
    if "fill_scale" in sr:
        scale = sr["fill_scale"]
        _keys(scale, chartfields.BAR_FILL_SCALE_KEYS, "bar fill scale")
        _validate_palette(scale)
        required.append(scale.get("column"))
    for key in required:
        if (
            not isinstance(key, str)
            or key not in columns
            or not columns[key]
            or len(columns[key]) != len(columns[sr["x"]])
            or any(isinstance(v, str) for v in columns[key])
        ):
            raise ChartModelError(
                "chart_data_invalid", "bar bindings require aligned numeric columns"
            )


class _StyleSources:
    """Only earlier plots may lend style properties to subsequent plots."""

    def __init__(self):
        self.bars = {}
        self.line_styles = {}
        self.symbol_parents = {}
        self.band_styles = {}
        self.fixed_group_shapes = {}
        self.region_ids = set()

    def with_linked_marker(self, sr, style):
        """A group member may draw its group head's symbol shape."""
        links = sr.get("style_sources")
        source = links.get("marker") if isinstance(links, dict) else None
        head = self.line_styles.get(source, {}) if isinstance(source, str) else {}
        return {"marker": head["marker"], **style} if "marker" in head else style

    def validate(self, sr, style, radar):
        s_id = sr["id"]
        if "style_sources" in sr:
            links = sr["style_sources"]
            _keys(links, chartfields.STYLE_SOURCE_KEYS, "linked series properties")
            for prop, source in links.items():
                source = _str(source, "linked series")
                if prop == "alpha" and source in self.bars and sr["kind"] in ("line", "errorbar"):
                    # An anchored interval or connector follows its own column's pen.
                    # A plain Y interval must use the source column itself.
                    anchor = sr.get("bar_anchor", {})
                    parent = (
                        self.bars.get(_str(anchor.get("series", source), "bar anchor series"))
                        if isinstance(anchor, dict)
                        else None
                    )
                    if (
                        not parent
                        or "error_anchor" in sr
                        or prop in style
                        or sr["kind"] == "line"
                        and not anchor
                        or prop not in self.bars[source].get("style", {})
                        or parent.get("style_sources", {}).get(prop, parent["id"]) != source
                        or any(parent.get(k) != sr.get(k) for k in ("axes", "x", "y"))
                    ):
                        raise ChartModelError("chart_model_invalid", "unresolved column opacity")
                    continue
                if sr["kind"] == "errorbar":
                    anchor = sr.get("error_anchor")
                    parent = (
                        self.symbol_parents.get(_str(anchor.get("symbol"), "error anchor symbol"))
                        if isinstance(anchor, dict)
                        else None
                    )
                    if (
                        prop != "alpha"
                        or not parent
                        or parent.get("style_sources", {}).get(prop, parent["id"]) != source
                        or prop not in self.line_styles.get(source, {})
                        or prop in style
                    ):
                        raise ChartModelError("chart_model_invalid", "unresolved error pen opacity")
                    continue
                if sr["kind"] == "band":
                    if (
                        prop not in ("alpha", "facecolor")
                        or prop not in self.band_styles.get(source, {})
                        or prop in style
                    ):
                        raise ChartModelError("chart_model_invalid", "unresolved linked band style")
                    continue
                if sr["kind"] == "bar":
                    if (
                        prop
                        not in (
                            "visible",
                            "facecolor",
                            "hatch",
                            "hatch_linewidth",
                            "hatchcolor",
                            "edgecolor",
                            "linewidth",
                            "alpha",
                        )
                        or prop
                        not in (
                            self.line_styles.get(source, {})
                            if "sample_histogram" in sr
                            and source in self.region_ids
                            and prop in ("facecolor", "edgecolor", "linewidth")
                            else self.bars.get(source, {}).get("style", {})
                        )
                        or prop in style
                    ):
                        raise ChartModelError("chart_model_invalid", "unresolved linked bar style")
                    continue
                if sr["kind"] == "line" and prop == "visible" and source in self.band_styles:
                    if "visible" not in self.band_styles[source] or "visible" in style:
                        raise ChartModelError("chart_model_invalid", "unresolved band visibility")
                    continue
                source_style = self.line_styles.get(source, {})
                source_prop = linked_style_property(prop, source in self.region_ids)
                if (
                    sr["kind"] not in ("region", "line", "scatter")
                    or prop in ("hatch", "hatch_linewidth", "hatchcolor")
                    or prop == "visible"
                    and not _solid_top_line(sr)
                    or (
                        prop == "facecolor"
                        and (sr["kind"] != "region" or source not in self.region_ids)
                    )
                    or (
                        sr["kind"] == "region"
                        and prop not in ("facecolor", "edgecolor", "linewidth", "alpha")
                        and not (radar and prop == "linestyle")
                    )
                    or (prop == "edgecolor" and sr["kind"] != "region")
                    or (prop == "linestyle" and sr["kind"] != "line" and not radar)
                    or source_prop not in source_style
                    or (
                        "row_groups" in sr
                        and prop == "markersize"
                        and _finite(source_style.get(source_prop), "marker size") <= 0
                    )
                    or (
                        "row_groups" in sr
                        and prop == "marker"
                        and self.fixed_group_shapes.get(source)
                        != {m["shape"] for m in sr["row_groups"]["symbols"]["markers"]}
                    )
                    or prop in style
                ):
                    raise ChartModelError("chart_model_invalid", "unresolved linked plot style")
        if sr["kind"] == "bar":
            self.bars[s_id] = sr
        if sr["kind"] == "band":
            self.band_styles[s_id] = style
        if sr["kind"] in ("line", "scatter", "region") and "style" in sr:
            if sr["kind"] == "region":
                self.region_ids.add(s_id)
            self.line_styles[s_id] = {
                k: v
                for k, v in style.items()
                if (
                    sr["kind"] != "region"
                    or k in ("facecolor", "edgecolor", "linewidth", "alpha")
                    or radar
                    and k == "linestyle"
                )
                and (k != "linestyle" or sr["kind"] == "line" or radar)
            }
        symbols = sr.get("row_groups", {}).get("symbols", {})
        if "fixed_shape" in symbols:
            self.line_styles.setdefault(s_id, {})["marker"] = symbols["fixed_shape"]
            self.fixed_group_shapes[s_id] = {m["shape"] for m in symbols["markers"]}


def _validate_anchored_stack(sr, axis, columns, style, projection):
    spec = sr["anchored_stack"]
    _keys(sr, chartfields.ANCHORED_COLUMN_SERIES_KEYS, "anchored column")
    _keys(spec, chartfields.ANCHORED_STACK_KEYS, "anchored stack")
    members = spec.get("members")
    if (
        sr["kind"] != "bar"
        or axis.get("kind", "numeric") != "numeric"
        or projection is not None
        or axis["xscale"] != "linear"
        or axis["yscale"] != "linear"
        or not isinstance(spec.get("anchor_y"), str)
        or not isinstance(members, list)
        or not 1 <= len(members) <= 64
        or not all(isinstance(k, str) for k in members)
        or len(set(members)) != len(members)
        or sr["y"] not in members
        or type(spec.get("normalize")) is not bool
        or not 0 < _finite(spec.get("width_fraction"), "anchored column width") <= 1
        or not 0 < _finite(spec.get("height_fraction"), "anchored column height") <= 1
        or style.keys() - chartfields.ANCHORED_COLUMN_STYLE_KEYS
    ):
        raise ChartModelError("chart_model_invalid", "invalid anchored column stack")
    rows = len(columns[sr["x"]])
    if not rows or any(
        k not in columns
        or len(columns[k]) != rows
        or any(type(v) not in (int, float) or (k in members and v < 0) for v in columns[k])
        for k in [sr["x"], spec["anchor_y"], *members]
    ):
        raise ChartModelError("chart_data_invalid", "invalid anchored stack observations")


def _validate_region_series(sr, axis, columns, style, grouped_scatters):
    spec = sr.get("region")
    polygon = isinstance(spec, dict) and spec.get("shape") in (
        "polygon",
        "polygon_exterior",
    )
    violin = isinstance(spec, dict) and spec.get("shape") == "half_violin"
    prediction = isinstance(spec, dict) and spec.get("shape") == "prediction_ellipses"
    span = isinstance(spec, dict) and spec.get("shape") == "panel_span"
    _keys(
        spec,
        chartfields.VIOLIN_KEYS
        if violin
        else chartfields.PREDICTION_ELLIPSES_KEYS
        if prediction
        else chartfields.INTERIOR_POLYGON_KEYS
        if polygon and spec["shape"] == "polygon"
        else chartfields.POLYGON_KEYS
        if polygon
        else chartfields.PANEL_SPAN_KEYS
        if span
        else chartfields.CENTERED_REGION_KEYS,
        "series.region",
    )
    if (
        sr["kind"] != "region"
        or spec.get("shape") not in chartfields.REGION_SHAPE_VALUES
        or axis.get("kind", "numeric") != "numeric"
    ):
        raise ChartModelError("chart_model_invalid", "invalid region definition")
    keys = [sr["x"], sr["y"]]
    if span:
        edges = spec.get("panel_edges")
        if (
            not isinstance(edges, list)
            or not 1 <= len(edges) <= 4
            or any(e not in chartfields.PANEL_EDGE_VALUES for e in edges)
            or len(set(edges)) != len(edges)
        ):
            raise ChartModelError("chart_model_invalid", "invalid panel span edges")
        for dim in "xy":
            values = columns[sr[dim]]
            if (
                len(values) + sum(e[0] == dim for e in edges) != 2
                or any(isinstance(v, str) for v in values)
                or len(values) == 2
                and values[0] >= values[1]
                or axis[dim + "scale"] == "log"
                and any(v <= 0 for v in values)
            ):
                raise ChartModelError("chart_data_invalid", "invalid panel span bounds")
        return
    if prediction:
        source = grouped_scatters.get(_str(spec.get("source"), "prediction source"))
        if (
            source is None
            or any(source[k] != sr[k] for k in ("x", "y", "axes"))
            or not 0 < _finite(spec.get("level"), "prediction level") < 1
            or type(spec.get("tint")) is not int
            or not 0 <= spec["tint"] <= 100
            or set(style) != set(chartfields.PREDICTION_STYLE_KEYS)
        ):
            raise ChartModelError(
                "chart_model_invalid", "invalid prediction ellipse source or style"
            )
    elif violin:
        position = _finite(spec.get("position"), "violin position")
        width = _finite(spec.get("width"), "violin width")
        if (
            "sample_bandwidth_sd" in spec
            and _finite(spec["sample_bandwidth_sd"], "violin bandwidth") <= 0
        ):
            raise ChartModelError("chart_model_invalid", "invalid violin bandwidth")
        endpoint = position - width if spec.get("side") in ("left", "bottom") else position + width
        if (
            sr["x"] != sr["y"]
            or spec.get("side") not in chartfields.VIOLIN_SIDE_VALUES
            or width <= 0
            or not math.isfinite(endpoint)
        ):
            raise ChartModelError("chart_model_invalid", "invalid half violin")
        if len(columns[sr["y"]]) < 2:
            raise ChartModelError("chart_data_invalid", "a violin needs two observations")
    elif not polygon:
        keys.extend([spec.get("radius_x"), spec.get("radius_y")])
    if any(not isinstance(k, str) or k not in columns for k in keys) or (
        len({len(columns[k]) for k in keys}) != 1
        or (polygon and len(columns[sr["x"]]) < 3)
        or ("missing_rows" not in sr and any(isinstance(v, str) for k in keys for v in columns[k]))
    ):
        raise ChartModelError("chart_data_invalid", "region requires matched numeric columns")
    if "interior_lines" in spec:
        if "missing_rows" in sr:
            raise ChartModelError("chart_model_invalid", "interior lines require one polygon")
        _validate_interior_lines(spec["interior_lines"], len(columns[sr["x"]]))


def _validate_band(sr, axis, columns, i):
    if "boundary_series" in sr and (sr["kind"] != "band" or "y_stack" not in axis):
        raise ChartModelError("chart_model_invalid", "Boundary traces require a stacked band")
    floor = "to_axis_floor" in sr
    if floor and (
        sr["to_axis_floor"] is not True
        or sr["kind"] != "band"
        or "y2" in sr
        or "boundary_series" in sr
    ):
        raise ChartModelError("chart_model_invalid", "band floor and sampled boundary conflict")
    if sr["kind"] == "band":
        y2 = sr["y"] if floor or "histogram_normal" in sr else sr.get("y2")
        if not isinstance(y2, str) or y2 not in columns:
            raise ChartModelError("chart_data_invalid", f"series[{i}].y2 must name a column")
        xs, ys, other = columns[sr["x"]], columns[sr["y"]], columns[y2]
        if not xs or not len(xs) == len(ys) == len(other):
            raise ChartModelError(
                "chart_data_invalid", f"series[{i}] band columns differ in length or are empty"
            )
        if "missing_rows" in sr and any("" in c for c in (xs, ys, other)):
            numeric_x = [v for v in xs if not isinstance(v, str)]
            if not (
                all(a < b for a, b in zip(numeric_x, numeric_x[1:]))
                or all(a > b for a, b in zip(numeric_x, numeric_x[1:]))
            ):
                raise ChartModelError(
                    "chart_data_invalid", "gapped interval boundaries need monotone X"
                )
            for dim, values in (("x", xs), ("y", (*ys, *other))):
                if axis[dim + "scale"] == "log" and any(
                    not isinstance(v, str) and v <= 0 for v in values
                ):
                    raise ChartModelError(
                        "chart_data_invalid", "gapped log intervals need positive coordinates"
                    )
        if axis.get("kind") == "categorical":
            if "categories" in axis and xs != axis["categories"]:
                raise ChartModelError("chart_data_invalid", f"series[{i}] band categories differ")
        elif any(
            isinstance(v, str)
            and not ((sr.get("skip_missing") or "missing_rows" in sr) and v == "")
            for v in xs
        ):
            raise ChartModelError("chart_data_invalid", f"series[{i}] band X must be numeric")
        if any(
            isinstance(v, str)
            and not ((sr.get("skip_missing") or "missing_rows" in sr) and v == "")
            for col in (ys, other)
            for v in col
        ):
            raise ChartModelError("chart_data_invalid", f"series[{i}] band Y must be numeric")
    elif "y2" in sr:
        raise ChartModelError("chart_model_invalid", f"series[{i}].y2 requires a band")


def _validate_series_style(sr, axis, columns, style, i):
    for k, v in style.items():
        if k == "visible":
            if type(v) is not bool or sr["kind"] not in (
                "bar",
                "line",
                "scatter",
                "band",
                "errorbar",
            ):
                raise ChartModelError("chart_model_invalid", "invalid series visibility")
        elif k == "hatch":
            if (
                sr["kind"] != "bar"
                or not isinstance(v, str)
                or not re.fullmatch(r"[/\\|+xXoO.*-]{0,32}", v)
            ):
                raise ChartModelError("chart_model_invalid", "invalid bar hatch pattern")
        elif k == "hatchcolor":
            if sr["kind"] != "bar" or not isinstance(v, str) or (v != "edge" and not _is_rgb(v)):
                raise ChartModelError("chart_model_invalid", "invalid hatch ink")
        elif k == "hatch_spacing_pt":
            if isinstance(v, dict):
                if not v or any(
                    not isinstance(pattern, str) or not re.fullmatch(r"([/\\x+|-])\1{0,2}", pattern)
                    for pattern in v
                ):
                    raise ChartModelError("chart_model_invalid", "invalid bar hatch spacing table")
                pitches = v.values()
            else:
                pitches = (v,)
            if sr["kind"] != "bar" or any(_finite(pitch, k) <= 0 for pitch in pitches):
                raise ChartModelError("chart_model_invalid", "invalid bar hatch spacing")
        elif k == "hatch_linewidth":
            if sr["kind"] != "bar" or _finite(v, k) < 0:
                raise ChartModelError("chart_model_invalid", "invalid bar hatch width")
        elif k == "cap_thickness":
            if sr["kind"] != "errorbar" or v != "linewidth" or "linewidth" not in style:
                raise ChartModelError("chart_model_invalid", "unresolved error cap pen")
        elif k in ("face_tint", "fill_opacity"):
            limit = 100 if k == "face_tint" else 1
            if (
                (sr["kind"] not in ("bar", "region"))
                or not 0 <= _finite(v, k) <= limit
                or "fill_scale" in sr
                or (
                    k == "face_tint"
                    and (
                        int(v) != v
                        or "facecolor" in style
                        or not _is_rgb(_str(style.get("edgecolor"), "bar outline"))
                    )
                )
            ):
                raise ChartModelError("chart_model_invalid", "incompatible series fill")
        elif k == "bar_width_fraction":
            if (
                sr["kind"] != "bar"
                or "indexed_stack" in sr
                or "bar_width" in style
                or axis.get("kind", "numeric") != "numeric"
                or axis["xscale"] != "linear"
                or _finite(v, "relative bar width") < 0
            ):
                raise ChartModelError("chart_model_invalid", "incompatible relative bar width")
            xs, ys = columns[sr["x"]], columns[sr["y"]]
            if (
                not xs
                or len(xs) != len(ys)
                or any(isinstance(v, str) for col in (xs, ys) for v in col)
            ):
                raise ChartModelError("chart_data_invalid", "unaligned numeric bar coordinates")
        elif k == "marker_shading":
            if sr["kind"] not in ("line", "scatter") or v != "sphere":
                raise ChartModelError("chart_model_invalid", f"series[{i}].style.marker_shading")
        elif k == "marker_stride":
            if (
                sr["kind"] not in ("line", "scatter")
                or type(v) not in (float, int)
                or not (1 <= v <= 65535 and v == int(v))
            ):
                raise ChartModelError("chart_model_invalid", f"series[{i}].style.marker_stride")
        elif k in ("markerfacecolor", "markeredgecolor"):
            if sr["kind"] not in ("line", "scatter") or not (
                k == "markerfacecolor" and v == "none" or _is_rgb(_str(v, "marker colour"))
            ):
                raise ChartModelError("chart_model_invalid", f"series[{i}].style.{k}")
        elif k == "alpha_steps":
            if (
                sr["kind"] not in ("line", "scatter", "errorbar", "bar", "band", "region")
                or type(v) not in (int, float)
                or not (1 <= v <= 65535 and v == int(v))
            ):
                raise ChartModelError("chart_model_invalid", f"series[{i}].style.alpha_steps")
        elif k in ("linewidth", "markersize", "markeredgewidth", "alpha", "capsize"):
            fv = _finite(v, f"series[{i}].style.{k}")
            if k == "markeredgewidth" and (fv < 0 or sr["kind"] not in ("line", "scatter")):
                raise ChartModelError("chart_model_invalid", f"series[{i}].style.markeredgewidth")
            if k == "capsize" and (fv < 0 or sr["kind"] not in ("bar", "errorbar")):
                raise ChartModelError("chart_model_invalid", f"series[{i}].style.capsize")
            if k == "alpha" and not 0.0 <= fv <= 1.0:
                raise ChartModelError(
                    "chart_model_invalid", f"series[{i}].style.alpha out of range"
                )
        if k == "error_direction" and (
            sr["kind"] not in ("bar", "errorbar")
            or not sr.get("yerr")
            or v not in chartfields.ERROR_DIRECTION_VALUES
        ):
            raise ChartModelError("chart_model_invalid", f"series[{i}].style.error_direction")
        if k in ("vmin", "vmax"):
            _finite(v, f"series[{i}].style.{k}")
    # Compare only after validating both endpoints, in either JSON key order.
    if "vmin" in style and "vmax" in style and style["vmin"] >= style["vmax"]:
        raise ChartModelError("chart_model_invalid", f"series[{i}].style requires vmin < vmax")


def _validate_axis_series(axes_by_id, members_by_axis, sources, columns):
    for ax in axes_by_id.values():
        if "band_end_labels" in ax:
            _validate_band_end_labels(ax, sources)
        if "curve_inks" in ax:
            inks = ax["curve_inks"]
            _keys(inks, chartfields.CURVE_INK_KEYS, "axis curve pens")
            if (
                not inks
                or "right_y_of" in ax
                or "depth_projection" in ax
                or "spine_fill_links" in ax
            ):
                raise ChartModelError("chart_model_invalid", "invalid axis curve pens")
            for sid in inks.values():
                source = sources.get(_str(sid, "axis curve source"))
                if (
                    not source
                    or source["kind"] != "line"
                    or "row_groups" in source
                    or source["axes"] != ax["id"]
                    or not _is_rgb(source.get("style", {}).get("color"))
                ):
                    raise ChartModelError("chart_model_invalid", "unresolved axis curve pen")
        if "spine_fill_links" in ax:
            links = ax["spine_fill_links"]
            _keys(links, chartfields.SIDES_KEYS, "spine fill links")
            if not links or "right_y_of" in ax or "depth_projection" in ax:
                raise ChartModelError("chart_model_invalid", "invalid spine fill links")
            for link in links.values():
                _keys(link, chartfields.SPINE_FILL_LINK_KEYS, "spine fill link")
                shade = _finite(link.get("shade"), "spine shade")
                source = sources.get(_str(link.get("series"), "spine source"))
                if (
                    not source
                    or source["kind"] != "bar"
                    or "indexed_stack" not in source
                    or axes_by_id[source["axes"]].get("right_y_of", source["axes"]) != ax["id"]
                    or not _is_rgb(source.get("style", {}).get("facecolor"))
                    or not 0 <= shade <= 100
                    or shade != int(shade)
                ):
                    raise ChartModelError("chart_model_invalid", "unresolved spine fill link")
        if ax.get("kind") == "ternary" and "linear_ticks" in ax:
            vertices = {sr["ternary"]["x_vertex"] for sr in members_by_axis[ax["id"]]}
            if len(vertices) != 1:
                raise ChartModelError("chart_model_invalid", "component grid needs one X vertex")
        if "y_stack" in ax:
            spec = ax["y_stack"]
            _keys(spec, chartfields.Y_STACK_KEYS, "y_stack")
            members = members_by_axis[ax["id"]]
            traces = [sr for sr in members if sr["kind"] != "band"]
            for band in (sr for sr in members if sr["kind"] == "band"):
                edges = band.get("boundary_series")
                if (
                    not isinstance(edges, list)
                    or len(edges) != 2
                    or edges[0] == edges[1]
                    or any(
                        not isinstance(key, str)
                        or (trace := sources.get(key)) is None
                        or trace["kind"] != "line"
                        or trace["axes"] != ax["id"]
                        or trace["x"] != band["x"]
                        or trace["y"] != band[dim]
                        for key, dim in zip(edges, ("y", "y2"), strict=True)
                    )
                ):
                    raise ChartModelError(
                        "chart_model_invalid",
                        "Stacked band boundaries must name their worksheet traces",
                    )
            starts = spec.get("group_starts")
            if (
                ax.get("kind", "numeric") != "numeric"
                or ax["yscale"] != "linear"
                or _finite(spec.get("gap_fraction"), "spectrum gap") < 0
                or not isinstance(starts, list)
                or not starts
                or starts[0] != 0
                or any(type(i) is not int or not 0 <= i < len(traces) for i in starts)
                or any(a >= b for a, b in zip(starts, starts[1:]))
                or any(
                    sr["kind"] != "line"
                    or ("event_span" in sr and "baseline" not in sr["event_span"])
                    or any(
                        k in sr
                        for k in (
                            "y_offset",
                            "connection",
                            "bar_anchor",
                            "ternary",
                            "row_groups",
                        )
                    )
                    for sr in traces
                )
            ):
                raise ChartModelError("chart_model_invalid", "Invalid stacked spectrum groups")

            if any(not columns[sr["y"]] for sr in traces):
                raise ChartModelError("chart_data_invalid", "Stacked spectra need observations")


def _validate_axis_titles(axes, sources, columns):
    if any(
        link["column"] not in columns
        for ax in axes
        for link in ax.get("axis_label_links", {}).values()
    ):
        raise ChartModelError("chart_data_invalid", "missing axis label column")
    for ax in axes:
        if "axis_label_sources" not in ax:
            continue
        choices = ax["axis_label_sources"]
        _keys(choices, chartfields.XY_KEYS, "automatic axis titles")
        if not choices:
            raise ChartModelError("chart_model_invalid", "missing automatic axis title")
        for dim, rows in choices.items():
            link = ax.get("axis_label_links", {}).get(dim)
            if not link or not isinstance(rows, list) or not rows:
                raise ChartModelError("chart_model_invalid", "missing axis title sources")
            seen = set()
            for row in rows:
                _keys(row, chartfields.AXIS_TITLE_SOURCE_KEYS, "axis title source")
                sid = _str(row.get("series"), "axis title series")
                _str(row.get("fallback"), "axis title fallback")
                sr = sources.get(sid)
                if (
                    not sr
                    or sr["axes"] != ax["id"]
                    or sr["kind"] not in ("line", "scatter", "bar")
                    or sid in seen
                    or not seen
                    and sr[dim] != link["column"]
                ):
                    raise ChartModelError("chart_model_invalid", "invalid axis title source")
                seen.add(sid)


def _validate_text_sources(texts, sources, columns):
    for item in texts:
        if any(
            isinstance(part, dict) and part["column"] not in columns
            for part in item.get("caption_parts", ())
        ):
            raise ChartModelError("chart_data_invalid", "missing worksheet caption column")
        if cell := item.get("cell_value"):
            values = columns.get(cell["column"], [])
            if cell["row"] >= len(values) or type(values[cell["row"]]) not in (int, float):
                raise ChartModelError("chart_data_invalid", "unresolved numeric label cell")
        if "bar_value" in item:
            value = item["bar_value"]
            if key := value.get("end_label_column"):
                cells = columns.get(key, ())
                if value["row"] >= len(cells) or not isinstance(cells[value["row"]], str):
                    raise ChartModelError("chart_data_invalid", "unresolved bar end label cell")
            bar = sources.get(value["series"], {})
            if "x_max_factor" in value and "row_label_colors" not in bar.get(
                "grouped_intervals", {}
            ):
                raise ChartModelError("chart_model_invalid", "missing row label palette")
            if (
                bar.get("orientation") != "horizontal"
                and "radial_bars" not in bar
                or value["row"] >= len(columns[bar["x"]])
            ):
                raise ChartModelError("chart_data_invalid", "unresolved bar value label")
        anchor = item.get("data_anchor", {})
        if "sample" in anchor:
            sample = columns.get(anchor["sample"])
            if not sample or any(type(v) not in (float, int) for v in sample):
                raise ChartModelError("chart_data_invalid", "missing label observations")
        if "row" in anchor:
            for field in ("x_column", "y_column", "text_column"):
                cells = columns.get(anchor[field], [])
                if anchor["row"] >= len(cells) or isinstance(cells[anchor["row"]], str) != (
                    field == "text_column"
                ):
                    raise ChartModelError("chart_data_invalid", "unresolved worksheet text anchor")
        if "series_end" in item:
            line = sources.get(_str(item["series_end"], "text line anchor"))
            if not line or line["kind"] != "line" or not columns[line["x"]]:
                raise ChartModelError(
                    "chart_model_invalid", "text endpoint must reference a sampled line"
                )


def _validate_row_order(series, columns, axes):
    """One permutation per contiguous block, preserving each series' own row order."""
    blocks = {}
    for i, sr in enumerate(series):
        if "row_order" not in sr:
            continue
        if sr["kind"] == "bar":
            axis = axes[sr["axes"]]
            if (
                axis.get("kind", "numeric") not in ("numeric", "categorical")
                or "depth_projection" in axis
            ):
                raise ChartModelError("chart_model_invalid", "row order requires planar bars")
            _keys(sr, chartfields.PLAIN_BAR_SERIES_KEYS, "ordered bar")
        else:
            keys = (
                chartfields.OFFSET_POINT_KEYS
                if "point_offsets" in sr
                else chartfields.ROW_ORDER_SERIES_KEYS
            )
            _keys(sr, keys, "ordered scatter")
        spec = sr["row_order"]
        _keys(spec, chartfields.ROW_ORDER_KEYS, "row order")
        group = _str(spec.get("group"), "row group")
        rows = spec.get("rows")
        # A stride omits rows, while spherical shading paints several passes
        # over the whole series. Neither has one marker per worksheet row.
        if (
            sr["kind"] not in ("scatter", "bar")
            or {"marker_stride", "marker_shading"}.intersection(sr.get("style", {}))
            or not isinstance(rows, list)
            or not rows
            or len(rows) != len(columns[sr["y"]])
        ):
            raise ChartModelError("chart_model_invalid", "expected one rank per mark")
        blocks.setdefault(group, []).append((i, sr))
    for head, block in blocks.items():
        start, first = block[0]
        if len(block) < 2 or first["id"] != head:
            raise ChartModelError("chart_model_invalid", "invalid row group head")
        count = sum(len(sr["row_order"]["rows"]) for _, sr in block)
        seen = set()
        for expected, (i, sr) in enumerate(block, start):
            if expected != i or sr["axes"] != first["axes"] or sr["kind"] != first["kind"]:
                raise ChartModelError("chart_model_invalid", "disconnected row group")
            previous = -1
            for rank in sr["row_order"]["rows"]:
                if type(rank) is not int or not previous < rank < count or rank in seen:
                    raise ChartModelError("chart_model_invalid", "invalid row permutation")
                seen.add(rank)
                previous = rank


def _validate_series_order(axes, members_by_axis):
    for ax in axes:
        if "series_order" not in ax:
            continue
        order = ax["series_order"]
        members = members_by_axis[ax["id"]]
        if (
            not isinstance(order, list)
            or len(order) < 2
            or len(order) > len(members)
            or any(
                not isinstance(group, list)
                or not group
                or not all(isinstance(s, str) for s in group)
                for group in order
            )
            or any(
                s["kind"] not in ("line", "scatter", "band") or "row_groups" in s for s in members
            )
            or sum(map(len, order)) != len(members)
            or {s for group in order for s in group} != {s["id"] for s in members}
        ):
            raise ChartModelError("chart_model_invalid", "Invalid series order")
        layers = {sid: i for i, group in enumerate(order) for sid in group}
        for sr in members:
            if "row_order" in sr and layers[sr["id"]] != layers[sr["row_order"]["group"]]:
                raise ChartModelError("chart_model_invalid", "marker group crosses layers")


def dumps_model(model: dict) -> str:
    """校验并序列化（往返入口：loads → validate → dumps 逐字节稳定）。"""
    return json.dumps(validate_model(model), sort_keys=True, indent=1, ensure_ascii=False) + "\n"


# ---------------------------------------------------------------------------
# Binding：场景节点 ↔ 模型对象，带代际
# ---------------------------------------------------------------------------

_OBJECT_RE = re.compile(r"^(axes|series|text|table):([a-z][a-z0-9_]{0,63})$")


_HEX_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")


def validate_legend_spec(legend: Any, model: dict) -> list:
    """校验绑定里的可选 ``legend`` 合同（就地返回它）；判据唯一出处。

    两个消费方：``validate_binding``（确认/载入/导出闸）与 worker 脚手架
    （``svgchart`` 不信任父进程，对照 ``validate_model`` 的既有先例）。判据：

    - ``id``：图例 role 名（``legend:<id>`` 进 chartmanifest），``_ID_RE`` 同款，
      多条 legend 之间唯一；
    - ``node``：旧 SVG 图例区域节点 id，legend 之间唯一；与绑定 entries 节点的
      互斥由 ``validate_binding`` 对照 entries 核对（这里没有 entries 可比）；
    - ``rect``：[x, y, w, h] 场景用户单位，与 axes.rect 同一判据（供脚手架按
      legend 盒左上角定位，语义冻结见 N4 计划 §5.3 方案 A）；
    - 可选 ``anchor`` 固定 rect 与图例盒的同一个角，文字变化后按该角排版；
    - ``entries``：每项 ``{index, label, series?}``——index 是用户确认的原始序
      （≥0、唯一）；label 是确认预览里旧图例该条目的显示文字（**随合同持久化**，
      冷重放确定性来自文档，不来自对旧 SVG 的再解析）；series 缺席 = custom
      （该条目保持脚本原样示意、不跟随任何系列），在场必须命中模型 series id
      （显式指认允许两条指到同一系列——同名同色多系列歧义由显式消解，不猜）。

    不允许只绑区域不列条目——区域绑了、条目未列就是半接。
    """
    if not isinstance(legend, list) or not legend:
        raise ChartModelError("chart_model_invalid", "binding.legend must be a non-empty list")
    series_by_id = {sr["id"]: sr for sr in model["series"]}
    series_order = {key: i for i, key in enumerate(series_by_id)}
    axis_ids = {ax["id"] for ax in model["axes"]}
    ids: set[str] = set()
    nodes: set[str] = set()
    for i, item in enumerate(legend):
        _keys(item, chartfields.LEGEND_KEYS, f"binding.legend[{i}]")
        if "anchor" in item and item["anchor"] not in chartfields.LEGEND_ANCHOR_VALUES:
            raise ChartModelError("chart_model_invalid", f"Unknown corner for binding.legend[{i}]")
        if (
            "handle_height" in item
            and not 0 < _finite(item["handle_height"], "legend handle height") <= 10
        ):
            raise ChartModelError("chart_model_invalid", "invalid legend handle height")
        if "sample_ink" in item and not 0 < _finite(item["sample_ink"], "legend sample ink") <= 1:
            raise ChartModelError("chart_model_invalid", "invalid legend sample ink")
        if "row_offset" in item:
            offset = item["row_offset"]
            if not (
                isinstance(offset, list)
                and len(offset) == 2
                and all(0 <= _finite(v, "legend row offset") <= 1 for v in offset)
            ):
                raise ChartModelError("chart_model_invalid", "invalid legend row offset")
        if "sample_box" in item:
            box = item["sample_box"]
            if not (
                isinstance(box, list)
                and len(box) == 3
                and abs(_finite(box[0], "legend sample shift")) <= 1
                and all(0 < _finite(v, "legend sample size") <= 3 for v in box[1:])
            ):
                raise ChartModelError("chart_model_invalid", "invalid legend sample box")
        if (
            "frame_outset" in item
            and not 0 <= _finite(item["frame_outset"], "legend frame outset") <= 10
        ):
            raise ChartModelError("chart_model_invalid", "invalid legend frame outset")
        if (
            "column_layout" in item
            and item["column_layout"] not in chartfields.LEGEND_COLUMN_LAYOUT_VALUES
        ):
            raise ChartModelError("chart_model_invalid", "invalid legend column layout")
        if (
            "label_metrics" in item
            and item["label_metrics"] not in chartfields.LEGEND_LABEL_METRICS_VALUES
        ):
            raise ChartModelError("chart_model_invalid", "invalid legend label metrics")
        if "title_align" in item and item["title_align"] not in (
            chartfields.LEGEND_TITLE_ALIGN_VALUES
        ):
            raise ChartModelError("chart_model_invalid", "invalid legend title alignment")
        if "plot_align" in item and not 0 <= _finite(item["plot_align"], "legend align") <= 1:
            raise ChartModelError("chart_model_invalid", "invalid legend alignment in the plot")
        if "title_gap" in item and not -1 <= _finite(item["title_gap"], "legend title gap") <= 10:
            raise ChartModelError("chart_model_invalid", "invalid legend title gap")
        if "key_background" in item:
            backing = item["key_background"]
            _keys(backing, chartfields.LEGEND_KEY_BACKGROUND_KEYS, "legend key background")
            color = backing.get("color")
            if not (color == "none" or isinstance(color, str) and _HEX_COLOR.fullmatch(color)):
                raise ChartModelError("chart_model_invalid", "invalid legend key background")
            if not 0 <= _finite(backing.get("inset"), "legend key inset") <= 1:
                raise ChartModelError("chart_model_invalid", "invalid legend key inset")
            if not -2 <= _finite(backing.get("rise", 0), "legend key rise") <= 2:
                raise ChartModelError("chart_model_invalid", "invalid legend key rise")
            if "edge" in backing:
                edge = backing["edge"]
                _keys(edge, chartfields.LEGEND_KEY_EDGE_KEYS, "legend key edge")
                if (
                    not _is_rgb(edge.get("color"))
                    or _finite(edge.get("width"), "key edge width") <= 0
                ):
                    raise ChartModelError("chart_model_invalid", "invalid legend key edge")
        if "follow_visibility" in item and type(item["follow_visibility"]) is not bool:
            raise ChartModelError("chart_model_invalid", "invalid legend visibility policy")
        if "frame_over_keys" in item and type(item["frame_over_keys"]) is not bool:
            raise ChartModelError("chart_model_invalid", "invalid legend frame paint order")
        if "row_padding" in item:
            padding = item["row_padding"]
            _keys(padding, chartfields.LEGEND_ROW_PADDING_KEYS, "legend row padding")
            for mode in chartfields.LEGEND_ROW_PADDING_KEYS:
                edges = padding.get(mode)
                if (
                    not isinstance(edges, list)
                    or len(edges) != 4
                    or any(not 0 <= _finite(value, "legend row inset") <= 10 for value in edges)
                ):
                    raise ChartModelError("chart_model_invalid", "invalid legend row padding")
        legend_id = _str(item.get("id"), f"binding.legend[{i}].id")
        if not _ID_RE.fullmatch(legend_id):
            raise ChartModelError("chart_model_invalid", f"binding.legend[{i}].id malformed")
        if legend_id in ids:
            raise ChartModelError("chart_duplicate_id", f"legend id {legend_id!r} twice")
        ids.add(legend_id)
        node = _str(item.get("node"), f"binding.legend[{i}].node")
        if node in nodes:
            raise ChartModelError("chart_duplicate_id", f"legend node {node!r} twice")
        nodes.add(node)
        rect = item.get("rect")
        if (
            not isinstance(rect, list)
            or len(rect) != 4
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in rect)
        ):
            raise ChartModelError(
                "chart_model_invalid", f"binding.legend[{i}].rect must be [x,y,w,h]"
            )
        for j, v in enumerate(rect):
            _finite(v, f"binding.legend[{i}].rect[{j}]")
        if rect[2] <= 0 or rect[3] <= 0:
            raise ChartModelError(
                "chart_model_invalid", f"binding.legend[{i}].rect must be positive"
            )
        entries = item.get("entries")
        if not isinstance(entries, list) or not entries:
            raise ChartModelError(
                "chart_model_invalid", f"binding.legend[{i}].entries must be a non-empty list"
            )
        if "axes" in item and _str(item["axes"], "legend axes") not in axis_ids:
            raise ChartModelError("chart_model_invalid", "Unknown legend axes")
        if "grid_layout" in item:
            _validate_legend_grid(item, entries)
        indexes: set[int] = set()
        for k, entry in enumerate(entries):
            _keys(entry, chartfields.LEGEND_ITEM_KEYS, f"binding.legend[{i}].entries[{k}]")
            ramp = entry.get("sample") == "colormap"
            if (
                "sample" in entry
                and (
                    entry["sample"] not in chartfields.LEGEND_SAMPLE_VALUES
                    or entry["sample"] == "none"
                    and "series" in entry
                )
            ) or (entry.get("sample") in ("colormap", "series_style") and "series" not in entry):
                raise ChartModelError("chart_model_invalid", "Conflicting legend sample source")
            index = entry.get("index")
            if isinstance(index, bool) or not isinstance(index, int) or index < 0:
                raise ChartModelError(
                    "chart_model_invalid",
                    f"binding.legend[{i}].entries[{k}].index must be a non-negative int",
                )
            if index in indexes:
                raise ChartModelError(
                    "chart_duplicate_id", f"binding.legend[{i}] entry index {index} twice"
                )
            indexes.add(index)
            # A sourced swatch or a reserved sample slot survives clearing its caption.
            label = entry.get("label")
            if not isinstance(label, str) or (
                not label and "series" not in entry and "sample" not in entry
            ):
                raise ChartModelError("chart_model_invalid", f"Invalid label in legend entry {k}")
            source = None
            if "series" in entry:
                where = f"binding.legend[{i}].entries[{k}]"
                sid = _str(entry["series"], f"{where}.series")
                source = series_by_id.get(sid)
                if source is None:
                    raise ChartModelError(
                        "chart_model_invalid", f"{where}.series {sid!r} is not in the model"
                    )
                # Matplotlib would silently drop a swatch bound to an image; its
                # key is instead a strip of the image's colour map.
                if (source["kind"] == "image") != ramp:
                    raise ChartModelError(
                        "chart_model_invalid",
                        f"{where}: an image series cannot be followed by a legend entry",
                    )
            if "members" in entry:
                _validate_region_sample(item, entry, source, series_by_id, series_order)
            elif "box_orientation" in entry:
                raise ChartModelError("chart_model_invalid", "missing legend box members")
            key_fill = False
            grouped = source is not None and (
                "row_groups" in source
                or "radial_bars" in source
                or source.get("point_scale", {}).get("category_color")
            )
            if "overlay" in entry:
                others = entry["overlay"]
                swatch = entry.get("sample") == "series_style"
                if (
                    not source
                    or ("sample" in entry and not swatch)
                    or "when_hidden" in entry
                    or not isinstance(others, list)
                    or not 1 <= len(others) <= 255
                    or not all(isinstance(s, str) for s in others)
                    or len({sid, *others}) != len(others) + 1
                    or sum(isinstance(e, dict) and e.get("series") == sid for e in entries) != 1
                ):
                    raise ChartModelError("chart_model_invalid", "invalid overlaid legend key")
                composite = "grid_layout" in item and _band_overlay(
                    source, [series_by_id.get(name) for name in others], swatch
                )
                if composite and source["kind"] == "bar":
                    band = series_by_id[others[0]]
                    key_fill = (
                        band["kind"] == "band" and band.get("style", {}).get("facecolor") == "none"
                    )
                if "members" in entry:
                    point = series_by_id.get(others[0])
                    composite = (
                        len(others) == 1
                        and point is not None
                        and point["kind"] == "scatter"
                        and point["axes"] == source["axes"]
                        and not any(key in point for key in ("point_scale", "row_groups"))
                    )
                    if not composite:
                        raise ChartModelError("chart_model_invalid", "invalid region overlay")
                if swatch and not composite:
                    if source["kind"] != "bar":
                        raise ChartModelError("chart_model_invalid", "overlay needs a bar swatch")
                    _keys(source, chartfields.PLAIN_BAR_SERIES_KEYS, "bar swatch")
                ribbon = "grid_layout" in item and source["kind"] == "band"
                names = others if swatch or ribbon else [sid, *others]
                for name in () if composite else names:
                    member = series_by_id.get(name)
                    if (
                        not member
                        or member["axes"] != source["axes"]
                        or member["kind"] not in ("line", "scatter")
                        or ribbon
                        and member["kind"] != "line"
                        or any(k in member for k in ("row_groups", "point_scale", "stroke_scale"))
                    ):
                        raise ChartModelError(
                            "chart_model_invalid", "invalid legend overlay source"
                        )
                    if swatch:
                        if member["kind"] == "scatter":
                            _keys(member, chartfields.BAR_OVERLAY_POINT_KEYS, "bar overlay")
                        elif "grid_layout" not in item or "interval" not in member:
                            raise ChartModelError("chart_model_invalid", "invalid bar overlay")
            if "sample_style" in entry and "members" not in entry:
                _validate_sample_style(entry, source, key_fill)
            if grouped or "member" in entry or "group_label" in entry:
                if (
                    (not grouped and (source is None or source["kind"] != "pie"))
                    or type(entry.get("member")) is not int
                    or not 0 <= entry["member"] < 1024
                    or ("group_label" in entry and entry["group_label"] is not True)
                ):
                    raise ChartModelError(
                        "chart_model_invalid", "invalid grouped line legend entry"
                    )
            if "worksheet_label" in entry:
                link = entry["worksheet_label"]
                _keys(link, chartfields.WORKSHEET_LEGEND_CAPTION_KEYS, "worksheet legend caption")
                if (
                    not isinstance(link.get("column"), str)
                    or link["column"] not in model["dataset"].get("columns", {})
                    or type(link.get("include_unit")) is not bool
                    or type(link.get("prefer_comment")) is not bool
                    or (
                        "comment_separator" in link
                        and (
                            not isinstance(link["comment_separator"], str)
                            or len(link["comment_separator"]) > 32
                            or link["include_unit"]
                            or link["prefer_comment"]
                        )
                    )
                    or "member" in entry
                ):
                    raise ChartModelError("chart_model_invalid", "invalid worksheet legend caption")
            if "when_hidden" in entry:
                fallback = series_by_id.get(
                    _str(entry["when_hidden"], "hidden column legend source")
                )
                if (
                    source is None
                    or fallback is None
                    or fallback["kind"] != "line"
                    or fallback.get("bar_anchor", {}).get("series") != source["id"]
                ):
                    raise ChartModelError(
                        "chart_model_invalid", "legend fallback must belong to its column"
                    )
    return legend


def validate_binding(binding: Any, model: dict) -> dict:
    """校验绑定并对照模型代际；失败抛 `ChartModelError`。"""
    _keys(binding, chartfields.BINDING_KEYS, "binding")
    rev = binding.get("model_rev")
    if isinstance(rev, bool) or not isinstance(rev, int) or rev < 1:
        raise ChartModelError("chart_model_invalid", "binding.model_rev must be a positive int")
    if rev != model.get("rev"):
        raise ChartModelError(
            "chart_binding_stale", f"binding rev {rev} != model rev {model.get('rev')}"
        )
    if binding.get("scene_digest") != model.get("scene_digest"):
        raise ChartModelError("chart_source_mismatch", "binding.scene_digest != model.scene_digest")
    entries = binding.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ChartModelError("chart_model_invalid", "binding.entries must be a non-empty list")
    known_axes = {f"axes:{ax['id']}" for ax in model["axes"]}
    known_series = {f"series:{sr['id']}" for sr in model["series"]}
    known_page_objects = {
        kind + ":" + item["id"]: item["node"]
        for kind in ("text", "table")
        for item in model.get(kind + "s", [])
    }
    bound_page_objects = set()
    seen_series: set[str] = set()
    seen_nodes: set[str] = set()
    for i, entry in enumerate(entries):
        _keys(entry, chartfields.ENTRY_KEYS, f"binding.entries[{i}]")
        obj = _str(entry.get("object"), f"binding.entries[{i}].object")
        if _OBJECT_RE.fullmatch(obj) is None or (
            obj not in known_axes and obj not in known_series and obj not in known_page_objects
        ):
            raise ChartModelError(
                "chart_model_invalid", f"binding.entries[{i}].object {obj!r} is not in the model"
            )
        # 系列与节点一一对应；轴区域可指定多个节点（普通 SVG 的轴框/刻度是散件）
        if obj in known_series:
            if obj in seen_series:
                raise ChartModelError("chart_duplicate_id", f"binding series {obj!r} twice")
            seen_series.add(obj)
        node = _str(entry.get("node"), f"binding.entries[{i}].node")
        if obj in known_page_objects:
            if node != known_page_objects[obj]:
                raise ChartModelError("chart_model_invalid", "page object binding differs")
            bound_page_objects.add(obj)
        if node in seen_nodes:
            raise ChartModelError("chart_duplicate_id", f"binding node {node!r} twice")
        seen_nodes.add(node)
    if bound_page_objects != set(known_page_objects):
        raise ChartModelError("chart_model_invalid", "missing page object binding")
    if "legend" in binding:
        legend = validate_legend_spec(binding["legend"], model)
        # 图例区域节点与绑定条目节点互斥：一个旧节点要么被系列/轴区域接管，
        # 要么是图例区域，不能同时是两者（组合端 targets 会重叠）。
        collisions = sorted(seen_nodes & {item["node"] for item in legend})
        if collisions:
            raise ChartModelError(
                "chart_duplicate_id",
                f"legend node collides with bound entries: {collisions}",
            )
    return binding


def verify_scene(binding: dict, scene_digest: str, scene_node_ids: set[str]) -> None:
    """真实消费方（替换器/导出）在动手前核对的门：场景没换、节点都在。"""
    if binding.get("scene_digest") != scene_digest:
        raise ChartModelError(
            "chart_source_mismatch", "scene bytes changed since the binding was confirmed"
        )
    missing = [e["node"] for e in binding["entries"] if e["node"] not in scene_node_ids]
    missing += [
        item["node"] for item in binding.get("legend", []) if item["node"] not in scene_node_ids
    ]
    if missing:
        raise ChartModelError("chart_node_missing", f"bound nodes absent from the scene: {missing}")


# ---------------------------------------------------------------------------
# 计算环境身份（重放合同：不同环境不得声称同一计算版本）
# ---------------------------------------------------------------------------


def engine_identity(matplotlib_version: str, numpy_version: str, tavotto_version: str) -> dict:
    """worker 在脚手架命令里回报的身份；形状固定，摘要进面板身份。"""
    identity = {
        "matplotlib": _str(matplotlib_version, "engine.matplotlib"),
        "numpy": _str(numpy_version, "engine.numpy"),
        "tavotto": _str(tavotto_version, "engine.tavotto"),
    }
    return identity


def engine_digest(identity: dict) -> str:
    _keys(identity, chartfields.ENGINE_KEYS, "engine")
    return digest_of(identity)


def panel_identity(
    source_kind: str, scene_sha: str, model: dict | None, binding: dict | None = None
) -> str:
    """一个计算面板的版本身份（透明字符串，消费方只比较不解析）。

    完整身份（N3）：来源 + 模型 + **绑定**——同一模型绑到不同区域（绑定不同）
    产生不同画面，必须是不同版本。``binding`` 缺省时只兼容 figure 来源；
    declarative 来源必须带绑定。
    """
    if source_kind not in SOURCE_KINDS:
        raise ChartModelError("chart_model_invalid", f"unknown source kind {source_kind!r}")
    if source_kind == SOURCE_FIGURE:
        return digest_of({"kind": SOURCE_FIGURE, "scene": scene_sha})
    if model is None:
        raise ChartModelError("chart_model_invalid", "declarative identity needs the model")
    if binding is None:
        raise ChartModelError("chart_model_invalid", "declarative identity needs the binding")
    return digest_of(
        {
            "kind": SOURCE_DECLARATIVE,
            "scene": scene_sha,
            "model": digest_of(model),
            "binding": digest_of(binding),
        }
    )


def _validate_point_offsets(sr, axis, columns, projection):
    _keys(sr, chartfields.OFFSET_POINT_KEYS, "offset points")
    pairs = sr["point_offsets"]
    if (
        sr["kind"] != "scatter"
        or axis.get("kind", "numeric") != "numeric"
        or projection
        or not isinstance(pairs, list)
        or sr.get("missing_rows", "break") != "break"
    ):
        raise ChartModelError("chart_model_invalid", "offsets require a Cartesian scatter")
    for pair in pairs:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ChartModelError("chart_model_invalid", "expected two point offsets")
        for d in pair:
            _finite(d, "point offset")
    for i, key in enumerate(("x", "y")):
        values = columns[sr[key]]
        if (
            not pairs
            or len(values) != len(pairs)
            or any(
                ("missing_rows" not in sr or v != "" or p[i] != 0)
                if isinstance(v, str)
                else not math.isfinite(v + p[i])
                for v, p in zip(values, pairs)
            )
        ):
            raise ChartModelError("chart_data_invalid", "offsets must match observations")


def _validate_summary_box(sr, spec, axis, columns):
    _keys(sr, (*chartfields.BASE_SERIES_KEYS, "quartile_box", "dash_stroke"), "summary box")
    _keys(spec, chartfields.SUMMARY_BOX_KEYS, "summary box")
    if (
        sr["kind"] != "region"
        or axis.get("kind", "numeric") != "numeric"
        or "orientation" in spec
        and spec["orientation"] != "horizontal"
        or _finite(spec.get("width"), "box width") <= 0
        or _finite(spec.get("cap_width", 0), "box cap") < 0
        or _finite(spec.get("median_width_ratio", 2), "median width") <= 0
    ):
        raise ChartModelError("chart_model_invalid", "invalid summary box")
    x, y = columns[sr["x"]], columns[sr["y"]]
    if len(x) != 1 or len(y) != 5 or any(isinstance(v, str) for v in x + y) or y != sorted(y):
        raise ChartModelError("chart_data_invalid", "expected one position and five ordered values")
    if "outliers" in spec:
        dots = spec["outliers"]
        _keys(dots, chartfields.SUMMARY_OUTLIER_KEYS, "outlier points")
        if "marker" in dots:
            _validate_markers([dots["marker"]], line=True)
        if (
            _finite(dots.get("markersize"), "outlier size") <= 0
            or _finite(dots.get("markeredgewidth"), "outlier pen") < 0
            or "color" in dots
            and not _is_rgb(dots["color"])
            or not 0 <= _finite(dots.get("alpha", 1), "outlier opacity") <= 1
        ):
            raise ChartModelError("chart_model_invalid", "invalid outlier style")
        key = dots.get("column")
        if (
            not isinstance(key, str)
            or not columns.get(key)
            or any(isinstance(v, str) for v in columns[key])
        ):
            raise ChartModelError("chart_data_invalid", "expected numeric outlier values")


def _validate_reference_line(series, axis, columns, style):
    _keys(series, chartfields.REFERENCE_LINE_SERIES_KEYS, "reference line series")
    _keys(style, chartfields.INTERVAL_STYLE_KEYS, "reference line pen")
    rule = series["reference_line"]
    _keys(rule, chartfields.REFERENCE_LINE_KEYS, "reference line")
    if series["kind"] != "line" or axis.get("kind", "numeric") != "numeric" or "y_stack" in axis:
        raise ChartModelError("chart_model_invalid", "reference lines require Cartesian axes")
    if set(rule) in ({"x"}, {"y"}):
        dim = next(iter(rule))
        value = _finite(rule[dim], "reference position")
        if series["x"] != series["y"] or axis[dim + "scale"] == "log" and value <= 0:
            raise ChartModelError("chart_model_invalid", "invalid reference position")
        values = value, value
    elif set(rule) == {"slope", "intercept"} and axis["xscale"] == axis["yscale"] == "linear":
        values = _finite(rule["slope"], "slope"), _finite(rule["intercept"], "intercept")
    else:
        raise ChartModelError("chart_model_invalid", "invalid reference equation")
    if any(columns[series[dim]] != [v] for dim, v in zip("xy", values)):
        raise ChartModelError("chart_data_invalid", "reference columns disagree")


def _validate_legend_grid(item, entries):
    grid = item["grid_layout"]
    _keys(grid, chartfields.LEGEND_GRID_KEYS, "legend grid")

    def numbers(values, count, minimum, maximum=math.inf):
        return (
            isinstance(values, list)
            and len(values) == count
            and all(minimum <= _finite(v, "legend dimension") <= maximum for v in values)
        )

    def track(values):
        return (
            isinstance(values, list)
            and values
            and all(_finite(v, "key minimum") > 0 for v in values)
        )

    def caption(name):
        if name not in grid:
            return True
        text = grid[name]
        _keys(text, chartfields.LEGEND_GRID_TEXT_KEYS, "legend caption")
        return (
            text.get("side") in chartfields.SIDES_KEYS
            and numbers(text.get("align"), 2, 0, 1)
            and numbers(text.get("padding"), 4, -math.inf)
            and numbers(text.get("metrics"), 2, 0)
            and text["metrics"][0] > 0
        )

    if not (
        "column_layout" not in item
        and track(grid.get("widths"))
        and track(grid.get("heights"))
        and len(grid["widths"]) * len(grid["heights"]) >= len(entries)
        and type(grid.get("by_row")) is bool
        and numbers(grid.get("gap"), 2, 0)
        and numbers(grid.get("padding"), 4, -math.inf)
        and caption("label")
        and caption("title")
        and grid.get("direction") in chartfields.LEGEND_GRID_DIRECTION_VALUES
        and _finite(grid.get("spacing"), "legend spacing") >= 0
        and numbers(grid.get("align"), 2, 0, 1)
        and numbers(grid.get("box_padding"), 4, -math.inf)
        and numbers(grid.get("position"), 2, 0, 1)
        and numbers(grid.get("justify"), 2, 0, 1)
        and 0 <= _finite(grid.get("sample_fraction", 0.8), "legend sample fraction") <= 1
    ):
        raise ChartModelError("chart_model_invalid", "invalid legend grid")


def _validate_sample_fill(style, *, members=False):
    keys = chartfields.LEGEND_REGION_STYLE_KEYS if members else chartfields.LEGEND_SAMPLE_FILL_KEYS
    _keys(style, keys, "legend sample")
    color = style.get("facecolor")
    if not _is_rgb(color) and not (members and color == "none"):
        raise ChartModelError("chart_model_invalid", "invalid legend sample fill")


def _validate_sample_style(entry, source, key_fill):
    style = entry["sample_style"]
    if key_fill:
        _validate_sample_fill(style)
        return
    _keys(style, chartfields.LEGEND_SAMPLE_STYLE_KEYS, "legend sample")
    if not (
        source
        and source["kind"] in ("line", "scatter")
        and "sample" not in entry
        and style
        and all(
            isinstance(style[k], str) and _HEX_COLOR.fullmatch(style[k])
            for k in ("color", "markerfacecolor")
            if k in style and style[k] != "none"
        )
        and style.get("marker", "none") in chartfields.LEGEND_SAMPLE_MARKER_VALUES
        and style.get("linestyle", "none") in chartfields.LEGEND_SAMPLE_LINE_VALUES
        and _finite(style.get("markersize", 0), "legend marker size") >= 0
        and _finite(style.get("linewidth", 0), "legend line width") >= 0
        and 0 <= _finite(style.get("alpha", 1), "legend opacity") <= 1
    ):
        raise ChartModelError("chart_model_invalid", "invalid legend sample style")


def _validate_region_sample(item, entry, source, by_id, order):
    def kind(series):
        if not series or series["kind"] != "region":
            return None
        if series.get("quartile_box", {}).get("part") == "summary":
            return "box"
        if series.get("region", {}).get("shape") == "polygon":
            return "polygon"

    ids, style = entry["members"], entry.get("sample_style")
    _validate_sample_fill(style, members=True)
    shape = kind(source)
    if (
        not shape
        or "grid_layout" not in item
        or "sample" in entry
        or not isinstance(ids, list)
        or not ids
        or ids[0] != source["id"]
        or not all(isinstance(k, str) and k in by_id for k in ids)
        or any(order[a] >= order[b] for a, b in zip(ids, ids[1:]))
        or any(kind(by_id[k]) != shape or by_id[k]["axes"] != source["axes"] for k in ids)
        or "box_orientation" in entry
        and (
            shape != "box"
            or entry["box_orientation"] not in chartfields.LEGEND_BOX_ORIENTATION_VALUES
        )
        or any(k not in style for k in chartfields.LEGEND_REGION_STYLE_KEYS)
        or style["edgecolor"] != "none"
        and not _is_rgb(style["edgecolor"])
        or style["linestyle"] not in chartfields.GRID_LINESTYLE_VALUES
        or _finite(style["linewidth"], "sample width") < 0
        or not 0 <= _finite(style["fill_opacity"], "sample opacity") <= 1
    ):
        raise ChartModelError("chart_model_invalid", "invalid region sample")


def _band_overlay(source, others, outline):
    """One grid swatch, its pen and optionally one adjacent plot sample."""
    if len(others) > 2:
        return False
    parts = []
    for member in [source, *others]:
        if (
            not member
            or member["axes"] != source["axes"]
            or {"row_groups", "point_scale", "stroke_scale", "interval"}.intersection(member)
        ):
            return False
        kind = member["kind"]
        if kind == "bar" and member.keys() - chartfields.PLAIN_BAR_SERIES_KEYS:
            return False
        if kind == "region" and member.get("region", {}).get("shape") == "polygon":
            kind = "band"
        parts.append(kind)
    if outline:
        return parts in (
            ["band", "line"],
            ["band", "line", "line"],
            ["bar", "band", "line"],
        )
    return parts in (
        ["band", "line"],
        ["band", "line", "scatter"],
        ["scatter", "band", "line"],
    )


def _validate_interior_lines(lines, vertices):
    _keys(lines, chartfields.INTERIOR_LINES_KEYS, "region.interior_lines")
    paths = lines.get("paths")
    if not isinstance(paths, list) or not 1 <= len(paths) <= chartfields.MAX_INTERIOR_PATHS:
        raise ChartModelError("chart_model_invalid", "invalid interior path count")
    remaining = chartfields.MAX_INTERIOR_VERTICES
    for path in paths:
        if (
            not isinstance(path, list)
            or not 2 <= len(path) <= remaining
            or any(type(i) is not int or not 0 <= i < vertices for i in path)
        ):
            raise ChartModelError("chart_model_invalid", "invalid interior vertex sequence")
        remaining -= len(path)
    if (
        ("color" in lines and not _is_rgb(lines["color"]))
        or ("linewidth" in lines and _finite(lines["linewidth"], "interior width") <= 0)
        or not 0 <= _finite(lines.get("alpha", 1), "interior opacity") <= 1
    ):
        raise ChartModelError("chart_model_invalid", "invalid interior stroke")
    if "dashes" in lines:
        dashes = lines["dashes"]
        if (
            not isinstance(dashes, list)
            or not 2 <= len(dashes) <= 32
            or len(dashes) % 2
            or any(_finite(v, "interior dash length") <= 0 for v in dashes)
        ):
            raise ChartModelError("chart_model_invalid", "invalid interior dash pattern")


def _validate_segment_heads(series, axis, columns, style):
    _keys(series, chartfields.SEGMENT_SERIES_KEYS, "segment series")
    _keys(style, chartfields.INTERVAL_STYLE_KEYS, "segment pen")
    heads = series["segment_heads"]
    _keys(heads, chartfields.SEGMENT_HEAD_KEYS, "segment heads")
    size = heads.get("head_pt")
    if (
        series["kind"] != "line"
        or axis.get("kind", "numeric") != "numeric"
        or "y_stack" in axis
        or heads.get("type") not in chartfields.SEGMENT_HEAD_VALUES
        or heads.get("ends") not in chartfields.SEGMENT_END_VALUES
        or not isinstance(size, list)
        or len(size) != 2
        or not all(_finite(v, "head dimension") > 0 for v in size)
        or "fill" in heads
        and (heads["type"] != "closed" or heads["fill"] != "none" and not _is_rgb(heads["fill"]))
    ):
        raise ChartModelError("chart_model_invalid", "invalid segment heads")
    for dim in "xy":
        data = columns[series[dim]]
        if len(data) != 2 or any(
            type(v) not in (int, float) or axis[dim + "scale"] == "log" and v <= 0 for v in data
        ):
            raise ChartModelError("chart_data_invalid", "expected two segment endpoints")


def _validate_tick_anchors(ax):
    if "x_axis_side" in ax and (
        ax["x_axis_side"] not in chartfields.X_AXIS_SIDE_VALUES
        or ax.get("kind", "numeric") != "numeric"
        or any(
            k in ax
            for k in (
                "depth_projection",
                "rotation",
                "right_y_of",
                "top_xlabel_layout",
                "x_axis_at_y_min",
                "xlabel_tick_clearance",
                "tick_label_baseline",
            )
        )
        or "x" in ax.get("mirrored_tick_labels", ())
    ):
        raise ChartModelError("chart_model_invalid", "invalid top axis placement")
    if (
        ax.get("y_axis_side") == "right"
        and ("tick_anchors" in ax or "opposite_ticks" in ax)
        and ("y_axis_at_x_min" in ax or "y" in ax.get("mirrored_tick_labels", ()))
    ):
        raise ChartModelError("chart_model_invalid", "conflicting right axis placement")
    if "tick_anchors" not in ax:
        return
    anchors = ax["tick_anchors"]
    _keys(anchors, chartfields.SPINE_SIDE_VALUES, "tick anchors")
    if (
        not anchors
        or ax.get("kind", "numeric") != "numeric"
        or any(
            k in ax
            for k in ("depth_projection", "rotation", "tick_label_shift", "tick_label_baseline")
        )
    ):
        raise ChartModelError("chart_model_invalid", "conflicting tick anchors")
    for side, anchor in anchors.items():
        _keys(anchor, chartfields.TICK_ANCHOR_KEYS, "tick anchor")
        dim = "x" if side in ("bottom", "top") else "y"
        primary = ax.get(dim + "_axis_side", "bottom" if dim == "x" else "left")
        if side != primary and dim not in ax.get("secondary_ticks", {}):
            raise ChartModelError("chart_model_invalid", "missing secondary tick anchor")
        for key in ("offset_pt", "align"):
            pair = anchor.get(key)
            if not isinstance(pair, list) or len(pair) != 2:
                raise ChartModelError("chart_model_invalid", "invalid tick anchor pair")
            for value in pair:
                _finite(value, "tick anchor component")
        if any(not 0 < _finite(anchor.get(key), key) <= 10 for key in ("cap_em", "line_step")):
            raise ChartModelError("chart_model_invalid", "invalid tick anchor metrics")
        if "title_gap_pt" in anchor:
            _finite(anchor["title_gap_pt"], "axis title gap")
            policy = {
                "bottom": "xlabel_tick_clearance",
                "left": "left_ylabel_layout",
                "top": "top_xlabel_layout",
                "right": "right_ylabel_layout",
            }
            if policy[side] in ax:
                raise ChartModelError("chart_model_invalid", "conflicting axis title clearance")
