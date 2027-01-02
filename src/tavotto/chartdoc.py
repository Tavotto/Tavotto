"""统一图表文档（试验）：两种来源同一个信封，同一个读取、校验、渲染与编辑入口。

信封::

    {"format": "tavotto.chart-document", "version": 1,
     "source": {"kind", "path", "sha256", "page"?, "figure"?},
     "scene": "<svg …>", "chart": {"model", "binding"},
     "source_overrides": [...],   # 来源自带的样式；「还原」回到这里，不写回
     "overrides": [...]}          # 用户的修改；写回只取它

打开、写回和可选的脚手架检查按 ``source.kind`` 分派到适配器；
校验、组合、编辑共用一条路径。适配器只被这里调用、不反向导入这里，提供三个函数：

- ``open_source(path, engine) -> {"scene": bytes, "chart", "overrides", "page"?, "figure"?}``
- ``plan(document, view) -> [record]``：每处用户修改一条写回记录；``view`` 给出
  ``before``（来源原样的属性值 {gid: {prop: value}}）与 ``owners``（gid → 模型对象）
- ``write(document, records, out_path)``：写原生副本

需要核对实际绘制结果时，适配器还可用 ``scaffold`` 包装 ``chartrender.scaffold``。

公开函数收发的都是文件路径，进程之间只靠文档与原文件传状态。
"""

from __future__ import annotations

import contextlib
import copy
import functools
import hashlib
import itertools
import json
import logging
import math
import os
import re
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from . import chartjob, chartrender

_log = logging.getLogger(__name__)

FORMAT = "tavotto.chart-document"
VERSION = 1
_DOCUMENT_KEYS = {
    "format",
    "version",
    "source",
    "scene",
    "chart",
    "source_overrides",
    "overrides",
}
_SOURCE_KEYS = {"kind", "path", "sha256", "page", "figure"}
_SUFFIX_KINDS = {".r": "r-script", ".opju": "opju", ".opj": "opju"}
# 数据单位的属性清单里保留六位小数，按原值核；其余长度类只保留两位，按同样的舍入核。
_OFF_PAGE = 0.002  # 页面宽高的比例，约半磅
_DATA_UNITS = {"minor_step", "major_step", "major_values", "xlim", "ylim", "pos_data"}
# 只有开关打开时才生效的属性：回读得到请求值也不算生效，要连开关一起核。
_GATED = {
    "major_step": ("major_mode", "step"),
    "minor_step": ("minor_mode", "step"),
    "major_values": ("major_mode", "fixed"),
}


class ChartDocError(ValueError):
    local_only: dict[str, str] | None = None

    def __init__(self, message: str, reason_code: str = "", **params):
        super().__init__(message)
        self.reason_code, self.params = reason_code, params


def _adapter(kind: str):
    if kind == "r-script":
        from . import chartdoc_r

        return chartdoc_r
    if kind == "opju":
        from . import chartdoc_origin

        return chartdoc_origin
    raise ChartDocError(f"不认识的来源类型：{kind!r}")


def _sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def new_document(kind, path, parts: dict) -> dict:
    source = {"kind": kind, "path": str(Path(path).resolve()), "sha256": _sha256(path)}
    for key in ("page", "figure"):
        if parts.get(key) is not None:
            source[key] = parts[key]
    return {
        "format": FORMAT,
        "version": VERSION,
        "source": source,
        "scene": parts["scene"].decode("utf-8"),
        "chart": {"model": parts["chart"]["model"], "binding": parts["chart"]["binding"]},
        "source_overrides": list(parts["overrides"]),
        "overrides": [],
    }


@contextlib.contextmanager
def _drawing_project():
    """画图用的项目目录；可复用时启用本进程的画图复用。"""
    with chartjob.project() as root:
        if not chartjob.is_reusing():
            yield root
            return
        from .engine import chartprocess

        with chartprocess.reuse_drawings(chartjob.drawings):
            yield root


def engine_identity() -> dict:
    """建模型时要写进去的计算环境身份。"""
    with chartjob.project() as root:
        return chartrender.engine_identity(root)


def _grid_title_edits(edits: list[dict]) -> list[dict]:
    """图例标题和标题文字指向同一对象。重画用最后一次设置，保留文档里的编辑地址。"""
    props = {"text": "title", "fontsize": "title_fontsize"}
    latest = {}
    for edit in edits:
        owner, _, part = edit["gid"].rpartition(".")
        if (
            part == "title"
            and edit["prop"] in props
            and re.fullmatch(r"axes_\d+\.legend|fig\.legend_\d+", owner)
        ):
            # 通过图例设置标题，清空和重新填入时标题框也一起收起和展开。
            edit = dict(edit, gid=owner, prop=props[edit["prop"]])
        key = edit["gid"], edit["prop"]
        latest.pop(key, None)
        latest[key] = edit
    # 清空标题后清单里没有这段文字。字重、颜色等留在文档，恢复标题时再生效。
    cleared = {
        gid + ".title" for (gid, prop), e in latest.items() if prop == "title" and e["value"] == ""
    }
    return [e for e in latest.values() if e["gid"] not in cleared]


def effective_overrides(document: dict, *, user: bool = True) -> list[dict]:
    """来源样式在前、用户修改在后。

    用户改了某对象的某属性，来源里同一对象及其子对象的同名样式让位——否则改整个系列时，
    逐柱记下的来源样式会压住用户的修改。
    """
    mine = document["overrides"] if user else []

    def replaced(edit):
        return any(
            edit["prop"] == own["prop"]
            and (edit["gid"] == own["gid"] or edit["gid"].startswith(own["gid"] + "."))
            for own in mine
        )

    edits = [e for e in document["source_overrides"] if not replaced(e)] + mine
    if mine and any("grid_layout" in g for g in document["chart"]["binding"].get("legend", ())):
        return _grid_title_edits(edits)
    return edits


def _draw(document: dict, edits: list[dict]):
    from . import svgscene
    from .engine import chartmodel, chartprofile

    scene = document["scene"].encode("utf-8")
    model, binding = document["chart"]["model"], document["chart"]["binding"]
    inventory = svgscene.scene_inventory(scene)
    chartmodel.verify_scene(
        binding, inventory["scene_digest"], {node["id"] for node in inventory["nodes"]}
    )
    adapter = _adapter(document["source"]["kind"])
    with _drawing_project() as root:
        return chartrender.compose_declared(
            scene,
            model,
            binding,
            chartrender.source_frame(scene, inventory),
            chartprofile.NATIVE_PROFILE,
            edits,
            scaffold=functools.partial(getattr(adapter, "scaffold", chartrender.scaffold), root),
        )


def _fields(manifest: dict) -> dict:
    return {
        element["gid"]: {f["prop"]: f.get("value") for f in element.get("editable", ())}
        for element in manifest["elements"]
    }


def _measured_fields(result: dict) -> dict:
    fields = _fields(result["manifest"])
    # 文字拖动坐标是画完后从对象量得的值，不在属性编辑框列表里。
    if positions := result.get("facts", {}).get("text_data_positions"):
        for element in result["manifest"]["elements"]:
            if element.get("drag_prop") == "pos_data":
                gid = element["gid"]
                kind, _, key = result["gid_roles"].get(gid, "").partition(":")
                if kind == "text" and key in positions:
                    fields[gid]["pos_data"] = positions[key]
    return fields


def _same(got, wanted, prop="") -> bool:
    if isinstance(wanted, bool) or isinstance(got, bool):
        return got is wanted
    if isinstance(wanted, (int, float)) and isinstance(got, (int, float)):
        if math.isclose(got, wanted, rel_tol=1e-6, abs_tol=5e-7):
            return True
        return prop not in _DATA_UNITS and got != 0 and got == round(wanted, 2)
    if isinstance(wanted, list) and isinstance(got, list):
        return len(got) == len(wanted) and all(_same(g, w, prop) for g, w in zip(got, wanted))
    if isinstance(wanted, str) and isinstance(got, str) and got != wanted:
        from matplotlib import colors

        if colors.is_color_like(got) and colors.is_color_like(wanted):
            return colors.to_rgba(got) == colors.to_rgba(wanted)
    return got == wanted


def _related(a: str, b: str) -> bool:
    return a.startswith(b + ".") or b.startswith(a + ".")


def _drawn_ticks(edit: dict, result: dict):
    """这根轴在画面上实际画出的 (主刻度, 次刻度) 位置；轴上没画刻度时返回 None。"""
    axes_gid, _, part = edit["gid"].partition(".")
    if not part.endswith("ticks"):
        return None
    facts = result.get("facts", {})
    role = result.get("gid_roles", {}).get(axes_gid, "")
    facts = facts.get("axes", {}).get(role.removeprefix("axes:"), facts)
    drawn = facts.get("ticks", {}).get(part[0], {})
    minor = sorted(drawn.get("minor", ()))
    major = sorted(
        t["value"]
        for t in drawn.get("ticks", ())
        if not any(math.isclose(t["value"], m, rel_tol=1e-9, abs_tol=1e-12) for m in minor)
    )
    return (major, minor) if major else None


def _tick_fault(edit: dict, fields: dict, result: dict) -> str:
    """刻度类覆盖按画面上的位置与个数核；属性回读值不作数。空串 = 没问题。"""
    prop, wanted = edit["prop"], edit["value"]
    axes = fields.get(edit["gid"].partition(".")[0], {})
    if prop == "minor_step" and wanted == 0:
        if fields.get(edit["gid"], {}).get("minor_mode") == "step":
            return "次刻度间隔是 0，画出来的会是另一套自动次刻度"
        return ""
    if prop not in ("major_step", "minor_step", "major_values") or not wanted:
        return ""
    drawn = _drawn_ticks(edit, result)
    dim = edit["gid"].partition(".")[2][:1]
    if drawn is None or axes.get(dim + "scale", "linear") != "linear":
        return ""
    major, minor = drawn
    if prop == "major_values":
        low, high = sorted(axes.get(dim + "lim", (-math.inf, math.inf)))
        expected = sorted(v for v in wanted if low <= v <= high)
        return "" if _same(major, expected, prop) else "画面上的刻度位置或个数和给定值不一致"
    if prop == "major_step":
        fine = all(_same(b - a, wanted, prop) for a, b in zip(major, major[1:], strict=False))
    else:
        fine = _on_lattice(minor, major, wanted)
    return "" if fine else "画面上的刻度位置或个数和这个间隔对不上"


def _on_lattice(minor: list, major: list, step: float) -> bool:
    """次刻度是否正好铺满这个间隔的格点（落在主刻度上的格点由主刻度占着）。"""
    if not minor:
        return True
    drawn = sorted([*minor, *major])
    close = step * 1e-6
    return all(
        math.isclose((m - minor[0]) / step, round((m - minor[0]) / step), abs_tol=1e-6)
        for m in minor
    ) and all(
        any(abs(minor[0] + k * step - d) <= close for d in drawn)
        for k in range(round((minor[-1] - minor[0]) / step) + 1)
    )


def _unapplied(edits: list[dict], result: dict) -> list[str]:
    """回读核对：没有生效的覆盖项逐条列出来。"""
    fields, failed = _measured_fields(result), []
    # 整组关掉的对象不进清单：清单里确实没有它，就是关掉生效了，它的其它样式无从回读。
    hidden = {e["gid"] for e in edits if e["prop"] == "visible" and e["value"] is False}
    # 清空的文字同理：没有字的对象清单里不列。
    hidden |= {e["gid"] for e in edits if e["prop"] == "text" and e["value"] == ""}
    hidden -= set(fields)
    for index, edit in enumerate(edits):
        gid, prop = edit["gid"], edit["prop"]
        if gid in hidden:
            continue
        # 后面又有同属性的覆盖（自己、父级或子级）时，这一条的回读值不归它说了算。
        if any(
            later["prop"] == prop and (later["gid"] == gid or _related(later["gid"], gid))
            for later in edits[index + 1 :]
        ):
            continue
        have = fields.get(gid, {})
        gate = _GATED.get(prop)
        wanted = edit["value"]
        if (
            prop == "rotation"
            and wanted == -180
            and have.get(prop) == 180
            and result.get("gid_roles", {}).get(gid)
            in result.get("facts", {}).get("anchor_rotations", ())
        ):
            # Matplotlib reads both endpoints of this signed field as +180°.
            wanted = 180
        if prop not in have or not _same(have[prop], wanted, prop):
            failed.append(f"{gid}.{prop}")
        elif gate and have.get(gate[0]) != gate[1]:
            failed.append(f"{gid}.{prop}（需要 {gate[0]}={gate[1]}）")
        elif fault := _tick_fault(edit, fields, result):
            failed.append(f"{gid}.{prop}（{fault}）")
    return failed


def _checked(document: dict):
    """唯一的校验入口：信封、模型、绑定、场景、覆盖项，最后实际画一遍并回读。"""
    from . import chartbundle
    from .engine import chartmodel, chartprofile

    if not isinstance(document, dict) or set(document) != _DOCUMENT_KEYS:
        raise ChartDocError("文档字段不对")
    if document["format"] != FORMAT or document["version"] != VERSION:
        raise ChartDocError("认不出的文档格式或版本")
    source = document["source"]
    if (
        not isinstance(source, dict)
        or not set(source) <= _SOURCE_KEYS
        or not {"kind", "path", "sha256"} <= set(source)
        or source["kind"] not in _SUFFIX_KINDS.values()
        or ("figure" in source and (type(source["figure"]) is not int or source["figure"] < 1))
    ):
        raise ChartDocError("文档的来源记录不对")
    chart = document["chart"]
    chartmodel.validate_model(chart["model"])
    chartmodel.validate_binding(chart["binding"], chart["model"])
    for key in ("source_overrides", "overrides"):
        chartbundle.validate_render_state(chart, chartprofile.NATIVE_PROFILE, document[key])
    edits = effective_overrides(document)
    svg, result = _draw(document, edits)
    if failed := _unapplied(edits, result):
        raise ChartDocError("这些样式没有生效：" + "、".join(failed))
    return svg, result


def _read(doc_path) -> dict:
    try:
        return json.loads(Path(doc_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ChartDocError(f"读不出文档：{exc}") from exc


def _save(document: dict, doc_path) -> None:
    Path(doc_path).write_text(
        json.dumps(document, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )


class _Unexpected(ChartDocError):
    def __init__(self, reason_code: str):
        super().__init__(reason_code)
        self.reason_code, self.params = reason_code, {}


@contextlib.contextmanager
def _adapting(reason_code: str):
    """适配器里没料到的异常换成稳定代码，原异常进日志；适配器自己的拒绝原样放行。"""
    try:
        yield
    except Exception as exc:
        from .engine import chartmodel

        if getattr(exc, "reason_code", "") or isinstance(exc, chartmodel.ChartModelError):
            raise  # already says what is wrong
        _log.exception("chart adapter failed: %s", reason_code)
        raise _Unexpected(reason_code) from exc


def _answer(action) -> dict:
    """产品各层的拒绝都带着说明抛异常；这里统一成 {ok, reason}。"""
    try:
        extra = action() or {}
    except Exception as exc:  # noqa: BLE001 —— 试验入口：任何失败都回原因，不许吞成成功
        if code := getattr(exc, "reason_code", ""):
            answer = {"ok": False, "reason": code, "code": code, "params": exc.params}
            # 仅本机界面可读。日志、诊断、写回记录和文档都不能包含这个字段。
            if local := getattr(exc, "local_only", None):
                answer["local_only"] = local
            return answer
        from .engine import chartmodel

        if isinstance(exc, chartmodel.ChartModelError):
            return {"ok": False, "reason": str(exc), "code": exc.code, "params": {}}
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}
    return {"ok": True, "reason": "", **extra}


def open_source(source_path, doc_out, figure=None) -> dict:
    """打开源文件中指定的一张图。图号从 1 起，按脚本实际绘图的顺序。"""

    def action():
        kind = _SUFFIX_KINDS.get(Path(source_path).suffix.lower())
        adapter, engine = _adapter(kind), engine_identity()
        Path(source_path).stat()  # a missing file is not the adapter's failure
        with _adapting("chart_open_failed"):
            if figure is None:
                parts = adapter.open_source(Path(source_path), engine)
            elif kind == "r-script":
                parts = adapter.open_source(Path(source_path), engine, figure=figure)
            else:
                raise ChartDocError("来源不支持按图号打开", "chart_open_failed")
            document = new_document(kind, source_path, parts)
            with chartjob.reusing():
                _checked(document)
        _save(document, doc_out)
        chartjob.forget(str(Path(doc_out).resolve()))
        return {"notices": parts.get("notices", [])}

    return _answer(action)


def validate(doc_path) -> dict:
    return _answer(lambda: _checked(_read(doc_path)) and None)


def render(doc_path, svg_out) -> dict:
    return _answer(lambda: Path(svg_out).write_bytes(_checked(_read(doc_path))[0]) and None)


def values(document: dict, *, user: bool = True) -> dict:
    """画面上各对象当前的属性值 {gid: {prop: value}}；``user=False`` 是来源原样。"""
    return _measured_fields(_draw(document, effective_overrides(document, user=user))[1])


def _plan(document: dict) -> list[dict]:
    drawn = _draw(document, effective_overrides(document, user=False))[1]
    view = {"before": _measured_fields(drawn), "owners": drawn["gid_roles"]}
    return _adapter(document["source"]["kind"]).plan(document, view)


def _legend_members(binding: dict, roles: dict, manifest: dict) -> dict:
    """Bind the other members to a specific text slot, never to the entire series."""
    groups = {
        f"legend:{legend['id']}": sorted(legend["entries"], key=lambda e: e["index"])
        for legend in binding.get("legend", ())
        if any("members" in key for key in legend["entries"])
    }
    if not groups:
        return {}
    gids = {}
    for element in manifest["elements"]:
        gid = element["gid"]
        if role := roles.get(gid):
            if role in groups and element.get("role") != "legend":
                continue
            gids.setdefault(role, gid)
    shared = {}
    for role, entries in groups.items():
        if parent := gids.get(role):
            for row, key in enumerate(entries):
                members = key.get("members")
                if members and f"series:{members[0]}" in gids:
                    shared[f"{parent}.texts_{row}"] = [
                        gid for sid in members if (gid := gids.get(f"series:{sid}"))
                    ]
    return shared


def _legend_samples(svg: bytes, manifest: dict, shared=None) -> dict:
    """按图例文字的绑定，把每格样本的 SVG 元素 id 分给所属系列。"""
    owners = {
        element["gid"]: entry.get("source_gid")
        for element in manifest["elements"]
        if (entry := element.get("legend_entry"))
    }
    samples: dict[str, list[str]] = {}
    shared = shared or {}
    keys = {}
    root, fields = ET.fromstring(svg), _fields(manifest)
    for legend in (e["gid"] for e in manifest["elements"] if e.get("role") == "legend"):
        pending: list[str] = []
        nodes = root.findall(f".//*[@id='{legend}']/*")
        # 格子图例先画所有键再画文字。每格有自己的文字槽，隐藏、空白或
        # 重排的文字都不能把样本移到相邻系列。
        slots = [
            n
            for n in nodes
            if n.get("id", "").startswith(legend + ".texts_") and n.get("id").endswith(".key")
        ]
        if slots:
            for slot in slots:
                gid = slot.get("id").removesuffix(".key")
                marks = [part.get("id") for part in slot if part.get("id")]
                owner = owners.get(gid)
                if members := shared.get(gid):
                    # Hidden labels still have a key. An explicitly rebound
                    # sample, however, no longer belongs to the old members.
                    owner = owner or members[0]
                    if owner == members[0]:
                        keys[gid] = marks
                if owner:
                    samples.setdefault(owner, []).extend(marks)
            continue
        if fields[legend].get("frameon"):
            nodes = nodes[1:]  # 第一个子节点是图例的底框，不是样本
        for node in nodes:
            ident = node.get("id", "")
            if not ident:  # 底色之类不带 id 的图形不是样本
                continue
            if ident in owners:
                if owner := owners[ident]:
                    samples.setdefault(owner, []).extend(pending)
                pending = []
            elif not ident.startswith(("text_", legend + ".")):  # 标题不是样本
                pending.append(ident)
    # Keep each series' own keys first, followed by the declared shared slots.
    for gid, members in shared.items():
        if marks := keys.get(gid):
            for other in members[1:]:
                samples[other] = list(dict.fromkeys([*samples.get(other, ()), *marks]))
    return samples


def _shown(text: str) -> str:
    r"""A name as a reader sees it: a dollar sign written ``\$`` shows alone."""
    from .engine import chartmodel

    return text.replace(r"\$", "$") if chartmodel.literal_dollars(text) else text


def _objects(document: dict, svg: bytes, result: dict) -> list[dict]:
    from .engine import chartmodel

    model = document["chart"]["model"]
    series = {f"series:{item['id']}": item for item in model["series"]}
    columns = model["dataset"]["columns"]
    metadata = model.get("column_metadata", {})
    roles, members = result["gid_roles"], result["svg_members"]
    shared = _legend_members(document["chart"].get("binding", {}), roles, result["manifest"])
    samples = _legend_samples(svg, result["manifest"], shared)
    found, series_gids = [], {}
    for element in result["manifest"]["elements"]:
        gid = element["gid"]
        item = series.get(roles.get(gid))
        if item is None:
            continue
        parent = series_gids.get(item["id"])
        if parent is not None and element["role"] != "bar":
            continue
        along = 0 if item.get("orientation") == "horizontal" else 1
        value_column = item["x" if along == 0 else "y"]
        label = metadata.get(value_column, {}).get("label") or value_column
        entry = {
            "id": gid,
            "type": "series",
            "series_id": item["id"],
            "series_name": _shown(item.get("style", {}).get("label") or label),
            "category_index": None,
            "value": None,
            "svg_id": gid,
            "recomputable": not metadata.get(value_column, {}).get("result", False),
            "legend_svg_ids": samples.get(gid, []),
        }
        if parent is None:
            series_gids[item["id"]] = gid
            if item["kind"] == "bar" and not members[gid]:
                entry["svg_id"] = None
            if "row_order" in item and len(members[gid]) > 1:
                entry["svg_ids"] = members[gid]
                if item["kind"] == "bar":
                    # An interleaved series has no single enclosing SVG group.
                    # Keep its stable object ID and point to a real DOM node.
                    entry["svg_id"] = result["manifest"]["svg_targets"][gid]["style"][0]
        else:
            index = int(gid.rsplit("_", 1)[1])
            del entry["legend_svg_ids"]
            entry.update(
                type="bar",
                category_index=index,
                value=chartmodel.series_coordinates(item, columns)[along][index],
                svg_id=members[gid][0] if members[gid] else None,
            )
        found.append(entry)
    return found


def objects(doc_path) -> list[dict]:
    document = _read(doc_path)
    return _objects(document, *_checked(document))


def edit(doc_path, edits, doc_out) -> dict:
    """``edits=[{object, prop, value}]``；生效才存盘，并给出这几条的写回记录。"""

    def action():
        document = _read(doc_path)
        changed = {(e["object"], e["prop"]): e["value"] for e in edits}
        document["overrides"] = [
            e for e in document["overrides"] if (e["gid"], e["prop"]) not in changed
        ] + [{"gid": gid, "prop": prop, "value": value} for (gid, prop), value in changed.items()]
        _page_bands(document)
        with chartjob.reusing():
            _, result = _checked(document)
            notices = _off_page_notices(document, result)
            records = _plan(document)
        _save(document, doc_out)
        status = _check_later(doc_path, doc_out, document, records, changed)
        records = [r for r in records if (r["object"], r["prop"]) in changed]
        return {"records": records, "notices": notices, "copy": status}

    return {"records": [], "notices": [], **_answer(action)}


def _check_later(doc_path, doc_out, document: dict, records=None, changed=None) -> dict:
    """试写副本放到后台；同一份文档只核最后一次。结论用 ``copy_status(seq)`` 取。"""
    ours_now, before = str(Path(doc_out).resolve()), str(Path(doc_path).resolve())
    if records == []:
        return chartjob.submit(ours_now, came_from=before)
    document, planned = copy.deepcopy(document), copy.deepcopy(records)

    def check():
        records = [] if planned is None else planned

        def attempt():
            if planned is None:  # 还原和改数据不必当场出记录
                records.extend(_plan(document))
            _try_copy(document, records)

        with chartjob.reusing():
            said = _answer(attempt)
        ours = [r for r in records if changed is None or (r["object"], r["prop"]) in changed]
        if said["ok"]:
            return dict(state="ok", records=ours)
        code, reason = said.get("code", ""), said["reason"]
        # 说不出原因的意外是“没核成”，不能当成“写不出”
        broke = code == "chart_write_failed" or not (code or reason.startswith("ChartDocError"))
        blocked = next((r["reason"] for r in records if not r["writable"]), "")
        return dict(
            state="failed" if broke else "refused",
            code=(code or "chart_copy_check_failed") if broke else (code or blocked),
            params=said.get("params", {}),
            reason=reason,
            records=ours,
            local_only=said.get("local_only"),
        )

    return chartjob.submit(ours_now, check, came_from=before)


def copy_status(seq: int, wait: float = 0.0) -> dict:
    """某次编辑的“能否写出副本”：``{seq, state, code, params, reason, records}``。

    ``state``：pending / ok / refused / failed / superseded（后面又改过）/ unknown。
    ``wait`` 秒内等它出结论。可选的 ``local_only`` 只供本机显示，禁止记入日志和诊断。
    """
    return chartjob.status(seq, wait)


def _page_bands(document: dict) -> None:
    """页面文字让不出位置时按原因拒绝：在本进程里先算一遍，机器码不经画图进程转手。"""
    from .engine import chartmodel

    chart = document["chart"]
    keys = chart["binding"].get("legend", ())
    chartmodel.reflow_page_bands(chart["model"], effective_overrides(document), keys)


def _off_page(result: dict) -> dict:
    """各处页面文字与图例超出页面的量（占页面宽高的比例）。"""
    over = {}
    for element in result["manifest"]["elements"]:
        gid = element["gid"]
        if (gid.startswith("fig.texts_") or gid.endswith(".legend")) and "bbox" in element:
            x, y, width, height = element["bbox"]
            over[gid] = max(-x, -y, x + width - 1, y + height - 1, 0.0)
    return over


def _off_page_notices(document: dict, result: dict) -> list[dict]:
    """改了之后有文字伸出页面、会被裁掉：只说明，不拦。打开时就在页外的不算。"""
    over = _off_page(result)
    if not any(over.values()):
        return []
    before = _off_page(_draw(document, document["source_overrides"])[1])
    out = [gid for gid, value in over.items() if value > before.get(gid, 0.0) + _OFF_PAGE]
    return [dict(code="chart_text_off_page", params={"objects": out})] if out else []


def _try_copy(document: dict, records: list[dict]) -> None:
    """编辑当下就按存回的做法写一份试试，结论与存回一致；试写的文件随手删掉。"""
    if not records:
        return
    with tempfile.TemporaryDirectory() as folder:
        _make_copy(document, records, Path(folder) / Path(document["source"]["path"]).name)


def _make_copy(
    document: dict, records: list[dict], staged: Path, destination: Path | None = None
) -> None:
    """写出副本并核对。存回和编辑时的预判共用这一个判断。"""
    source = document["source"]
    if _sha256(source["path"]) != source["sha256"]:
        raise ChartDocError("原文件在打开之后变过了")
    if blocked := [r for r in records if not r["writable"]]:
        raise ChartDocError("；".join(f"{r['object']}.{r['prop']}：{r['reason']}" for r in blocked))
    adapter = _adapter(source["kind"])
    with _adapting("chart_write_failed"):
        try:
            if source["kind"] == "r-script":
                home = str(destination or Path(source["path"]).parent)
                adapter.write(document, records, staged, home=home)
                digest = _sha256(staged)
                _check_copy(document, adapter, staged, home)
                # 重新运行脚本也可能改变文件本身，核对过的字节才能落盘。
                if _sha256(staged) != digest:
                    raise ChartDocError(
                        "核对期间副本有变动", "r_copy_not_reopenable", why="chart_write_failed"
                    )
            else:
                adapter.write(document, records, staged)
        except ValueError as refused:
            _say_which(records, refused)
            raise


def reset(doc_path, object_id, doc_out) -> dict:
    """还原一个对象：只丢掉用户对它（及其子对象）的修改，来源样式原样保留。"""

    def action():
        document = _read(doc_path)
        document["overrides"] = [
            e
            for e in document["overrides"]
            if e["gid"] != object_id and not e["gid"].startswith(object_id + ".")
        ]
        with chartjob.reusing():
            _checked(document)
        _save(document, doc_out)
        return {"copy": _check_later(doc_path, doc_out, document)}

    return _answer(action)


def _rebind(document: dict, **changes) -> None:
    """改数据走产品唯一的数据编辑路径（校准、系列与节点身份保持不变）。"""
    from . import svgscene
    from .engine import chartbind

    inventory = svgscene.scene_inventory(document["scene"].encode("utf-8"))
    document["chart"] = chartbind.edit_bound_data(
        document["chart"], inventory["scene_digest"], inventory["nodes"], **changes
    )


def set_data(doc_path, column, row, value, doc_out) -> dict:
    def action():
        document = _read(doc_path)
        dataset = document["chart"]["model"]["dataset"]
        columns = {name: list(cells) for name, cells in dataset["columns"].items()}
        if column not in columns or not 0 <= row < len(columns[column]):
            raise ChartDocError(f"没有这个单元格：{column}[{row}]")
        info = document["chart"]["model"].get("column_metadata", {}).get(column, {})
        if info.get("result") and columns[column][row] != value:
            raise ChartDocError(
                "This column holds results without their samples",
                reason_code="chart_data_results_only",
                column=column,
            )
        columns[column][row] = value
        rows = itertools.zip_longest(*columns.values(), fillvalue="")
        table = [list(columns), *rows]
        _rebind(document, dataset_text="\n".join("\t".join(map(str, r)) for r in table))
        with chartjob.reusing():
            _checked(document)
        _save(document, doc_out)
        return {"copy": _check_later(doc_path, doc_out, document)}

    return _answer(action)


def set_bins(doc_path, series_id, step, doc_out) -> dict:
    """换分箱宽度：起点与覆盖范围不变，箱数随之增减。只管计算，写回另说。"""

    def action():
        document = _read(doc_path)
        series = {s["id"]: s for s in document["chart"]["model"]["series"]}
        spec = series.get(series_id, {}).get("sample_histogram")
        if spec is None:
            raise ChartDocError(f"{series_id} 不是由样本分箱算出来的系列")
        if not step > 0:
            raise ChartDocError("分箱宽度必须大于 0")
        spec["bins"] = math.ceil(spec["step"] * spec["bins"] / step - 1e-9)
        spec["step"] = step
        spec.pop("cache", None)
        _checked(document)
        _save(document, doc_out)
        return {"copy": _check_later(doc_path, doc_out, document)}

    return _answer(action)


# 只说来源版面把部件放在哪里、不说部件长什么样的字段
_LAYOUT = {"position", "loc_anchor"}


def _looks(document: dict) -> dict:
    """{(部件, 字段): (对象, 值)}：画面上除版面以外的一切。

    页面文字按它是什么（标题、副标题、图注）认；清空的与没有是一回事。
    """
    ids = [t["id"] for t in document["chart"]["model"].get("texts", [])]
    found = {}
    for gid, fields in values(document).items():
        part = gid
        if at := re.fullmatch(r"fig\.texts_(\d+)", gid):
            if isinstance(fields.get("text"), str) and not fields["text"].strip():
                continue
            part = "text:" + ids[int(at[1])]
        unlined = fields.get("linewidth") == 0 or fields.get("edgecolor") == "none"
        for name, value in fields.items():
            if unlined and name in ("edgecolor", "linewidth"):
                continue  # 没有描边时，两项里另一项写什么都一样
            if name not in _LAYOUT:  # 美元号写成 ``\\$`` 显示的仍是美元号
                found[part, name] = (gid, _shown(value) if isinstance(value, str) else value)
    return found


def _check_copy(document: dict, adapter, copied: Path, home: str) -> None:
    """副本要能重新打开，样式逐项相同，画出来和预览一致。"""
    try:
        parts = adapter.open_source(
            copied, engine_identity(), home, figure=document["source"].get("figure")
        )
    except Exception as exc:
        if code := getattr(exc, "reason_code", ""):
            refused = ChartDocError("副本打不开", "r_copy_not_reopenable", why=code)
            refused.local_only = getattr(exc, "local_only", None)
            raise refused from exc
        raise
    again = new_document(document["source"]["kind"], copied, parts)
    want, got = _looks(document), _looks(again)
    differing = [
        dict(object=(want.get(key) or got[key])[0], prop=key[1])
        for key in sorted(set(want) | set(got))
        if key not in want or key not in got or not _same(got[key][1], want[key][1], key[1])
    ]
    if differing:
        raise ChartDocError("副本和预览不一致", "r_copy_differs", fields=differing)
    preview = _draw(document, effective_overrides(document))[0]
    if adapter.picture_differs(parts["source_marks"], preview):
        raise ChartDocError("副本画出来和预览不一致", "r_copy_differs", fields=[])


def write_copy(doc_path, out_path) -> dict:
    """写原生副本：原件没变、每条记录都可写才动笔；任何一步失败都不留下 ``out_path``。"""
    records: list[dict] = []

    def action():
        document = _read(doc_path)
        _checked(document)
        out = Path(out_path)
        if out.exists():
            raise ChartDocError("目标文件已经存在")
        records.extend(_plan(document))
        with tempfile.TemporaryDirectory(dir=out.parent) as folder:
            staged = Path(folder) / out.name
            _make_copy(document, records, staged, out.parent.resolve())
            os.replace(staged, out)
        return {"notices": []}

    return {**_answer(action), "records": records}


def _say_which(records: list[dict], refused) -> None:
    """The adapter wrote and then found the copy wrong: say which edits cannot go in."""
    code = getattr(refused, "reason_code", "")
    if not code.startswith("r_copy_"):
        return
    named = [(f["object"], f["prop"]) for f in refused.params.get("fields", [])]
    hit = [
        r
        for r in records
        if any(
            prop == r["prop"] and (gid == r["object"] or gid.startswith(r["object"] + "."))
            for gid, prop in named
        )
    ]
    for record in hit or records:  # a difference no single edit names is all of theirs
        record.update(writable=False, reason=code)
