"""统一图表文档（试验）：两种来源同一个信封，同一个读取、校验、渲染与编辑入口。

信封::

    {"format": "tavotto.chart-document", "version": 1,
     "source": {"kind", "path", "sha256", "page"?},
     "scene": "<svg …>", "chart": {"model", "binding"},
     "source_overrides": [...],   # 来源自带的样式；「还原」回到这里，不写回
     "overrides": [...]}          # 用户的修改；写回只取它

只有 ``open_source`` 与写回（``write_copy``、记录里的定位）按 ``source.kind`` 分派到适配器；
校验、渲染、编辑不看来源。适配器只被这里调用、不反向导入这里，提供三个函数：

- ``open_source(path, engine) -> {"scene": bytes, "chart", "overrides", "page"?}``
- ``plan(document, view) -> [record]``：每处用户修改一条写回记录；``view`` 给出
  ``before``（来源原样的属性值 {gid: {prop: value}}）与 ``owners``（gid → 模型对象）
- ``write(document, records, out_path)``：写原生副本

公开函数收发的都是文件路径，进程之间只靠文档与原文件传状态。
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import math
import os
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from . import chartrender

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
_SOURCE_KEYS = {"kind", "path", "sha256", "page"}
_SUFFIX_KINDS = {".r": "r-script", ".opju": "opju", ".opj": "opju"}
# 只有开关打开时才生效的属性：回读得到请求值也不算生效，要连开关一起核。
_GATED = {
    "major_step": ("major_mode", "step"),
    "minor_step": ("minor_mode", "step"),
    "major_values": ("major_mode", "fixed"),
}


class ChartDocError(ValueError):
    pass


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
    if parts.get("page") is not None:
        source["page"] = parts["page"]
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
def _project():
    """渲染子进程要一个项目目录来挑解释器；文档本身不带项目，借一个空的临时目录。"""
    with tempfile.TemporaryDirectory() as folder:
        yield Path(folder)


def engine_identity() -> dict:
    """建模型时要写进去的计算环境身份。"""
    with _project() as root:
        return chartrender.engine_identity(root)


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

    return [e for e in document["source_overrides"] if not replaced(e)] + mine


def _draw(document: dict, edits: list[dict]):
    from . import svgscene
    from .engine import chartmodel, chartprofile

    scene = document["scene"].encode("utf-8")
    model, binding = document["chart"]["model"], document["chart"]["binding"]
    inventory = svgscene.scene_inventory(scene)
    chartmodel.verify_scene(
        binding, inventory["scene_digest"], {node["id"] for node in inventory["nodes"]}
    )
    with _project() as root:
        return chartrender.compose_declared(
            scene,
            model,
            binding,
            chartrender.source_frame(scene, inventory),
            chartprofile.NATIVE_PROFILE,
            edits,
            scaffold=functools.partial(chartrender.scaffold, root),
        )


def _fields(manifest: dict) -> dict:
    return {
        element["gid"]: {f["prop"]: f.get("value") for f in element.get("editable", ())}
        for element in manifest["elements"]
    }


def _same(got, wanted) -> bool:
    if isinstance(wanted, bool) or isinstance(got, bool):
        return got is wanted
    if isinstance(wanted, (int, float)) and isinstance(got, (int, float)):
        return math.isclose(got, wanted, rel_tol=1e-6, abs_tol=1e-3)
    if isinstance(wanted, list) and isinstance(got, list):
        return len(got) == len(wanted) and all(map(_same, got, wanted))
    if isinstance(wanted, str) and isinstance(got, str) and got != wanted:
        from matplotlib import colors

        if colors.is_color_like(got) and colors.is_color_like(wanted):
            return colors.to_rgba(got) == colors.to_rgba(wanted)
    return got == wanted


def _related(a: str, b: str) -> bool:
    return a.startswith(b + ".") or b.startswith(a + ".")


def _unapplied(edits: list[dict], manifest: dict) -> list[str]:
    """回读核对：没有生效的覆盖项逐条列出来。"""
    fields, failed = _fields(manifest), []
    for index, edit in enumerate(edits):
        gid, prop = edit["gid"], edit["prop"]
        # 后面又有同属性的覆盖（自己、父级或子级）时，这一条的回读值不归它说了算。
        if any(
            later["prop"] == prop and (later["gid"] == gid or _related(later["gid"], gid))
            for later in edits[index + 1 :]
        ):
            continue
        have = fields.get(gid, {})
        gate = _GATED.get(prop)
        if prop not in have or not _same(have[prop], edit["value"]):
            failed.append(f"{gid}.{prop}")
        elif gate and have.get(gate[0]) != gate[1]:
            failed.append(f"{gid}.{prop}（需要 {gate[0]}={gate[1]}）")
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
    ):
        raise ChartDocError("文档的来源记录不对")
    chart = document["chart"]
    chartmodel.validate_model(chart["model"])
    chartmodel.validate_binding(chart["binding"], chart["model"])
    for key in ("source_overrides", "overrides"):
        chartbundle.validate_render_state(chart, chartprofile.NATIVE_PROFILE, document[key])
    edits = effective_overrides(document)
    svg, result = _draw(document, edits)
    if failed := _unapplied(edits, result["manifest"]):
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


def _answer(action) -> dict:
    """产品各层的拒绝都带着说明抛异常；这里统一成 {ok, reason}。"""
    try:
        extra = action() or {}
    except Exception as exc:  # noqa: BLE001 —— 试验入口：任何失败都回原因，不许吞成成功
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}
    return {"ok": True, "reason": "", **extra}


def open_source(source_path, doc_out) -> dict:
    def action():
        kind = _SUFFIX_KINDS.get(Path(source_path).suffix.lower())
        parts = _adapter(kind).open_source(Path(source_path), engine_identity())
        document = new_document(kind, source_path, parts)
        _checked(document)
        _save(document, doc_out)

    return _answer(action)


def validate(doc_path) -> dict:
    return _answer(lambda: _checked(_read(doc_path)) and None)


def render(doc_path, svg_out) -> dict:
    return _answer(lambda: Path(svg_out).write_bytes(_checked(_read(doc_path))[0]) and None)


def values(document: dict, *, user: bool = True) -> dict:
    """画面上各对象当前的属性值 {gid: {prop: value}}；``user=False`` 是来源原样。"""
    return _fields(_draw(document, effective_overrides(document, user=user))[1]["manifest"])


def _plan(document: dict) -> list[dict]:
    drawn = _draw(document, effective_overrides(document, user=False))[1]
    view = {"before": _fields(drawn["manifest"]), "owners": drawn["gid_roles"]}
    return _adapter(document["source"]["kind"]).plan(document, view)


def _legend_samples(svg: bytes, manifest: dict) -> dict:
    """{系列 gid: [它在图例里的样本元素 id]}：图例组里紧挨着该项文字之前的图形。"""
    owners = {
        element["gid"]: entry["source_gid"]
        for element in manifest["elements"]
        if (entry := element.get("legend_entry"))
    }
    samples: dict[str, list[str]] = {}
    root = ET.fromstring(svg)
    for legend in (e["gid"] for e in manifest["elements"] if e.get("role") == "legend"):
        pending: list[str] = []
        for node in root.iterfind(f".//*[@id='{legend}']/*"):
            ident = node.get("id", "")
            if ident in owners:
                samples.setdefault(owners[ident], []).extend(pending)
                pending = []
            elif not ident.startswith("text_"):
                pending.append(ident)
    return samples


def _objects(document: dict, svg: bytes, result: dict) -> list[dict]:
    model = document["chart"]["model"]
    series = {f"series:{item['id']}": item for item in model["series"]}
    columns = model["dataset"]["columns"]
    metadata = model["dataset"].get("column_metadata", {})
    samples = _legend_samples(svg, result["manifest"])
    roles, members = result["gid_roles"], result["svg_members"]
    found, series_gids = [], {}
    for element in result["manifest"]["elements"]:
        gid = element["gid"]
        item = series.get(roles.get(gid))
        if item is None:
            continue
        parent = series_gids.get(item["id"])
        if parent is not None and element["role"] != "bar":
            continue
        value_column = item["x" if item.get("orientation") == "horizontal" else "y"]
        entry = {
            "id": gid,
            "type": "series",
            "series_id": item["id"],
            "series_name": item.get("style", {}).get("label", ""),
            "category_index": None,
            "value": None,
            "svg_id": gid,
            "recomputable": not metadata.get(value_column, {}).get("result", False),
            "legend_svg_ids": samples.get(gid, []),
        }
        if parent is None:
            series_gids[item["id"]] = gid
        else:
            index = int(gid.rsplit("_", 1)[1])
            del entry["legend_svg_ids"]
            entry.update(
                type="bar",
                category_index=index,
                value=columns[value_column][index],
                svg_id=members[gid][0],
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
        _checked(document)
        records = _plan(document)
        _save(document, doc_out)
        return {"records": [r for r in records if (r["object"], r["prop"]) in changed]}

    return {"records": [], **_answer(action)}


def reset(doc_path, object_id, doc_out) -> dict:
    """还原一个对象：只丢掉用户对它（及其子对象）的修改，来源样式原样保留。"""

    def action():
        document = _read(doc_path)
        document["overrides"] = [
            e
            for e in document["overrides"]
            if e["gid"] != object_id and not e["gid"].startswith(object_id + ".")
        ]
        _checked(document)
        _save(document, doc_out)

    return _answer(action)


def set_data(doc_path, column, row, value, doc_out) -> dict:
    return {"ok": False, "reason": "尚未实现"}


def set_bins(doc_path, series_id, step, doc_out) -> dict:
    return {"ok": False, "reason": "尚未实现"}


def write_copy(doc_path, out_path) -> dict:
    """写原生副本：原件没变、每条记录都可写才动笔；任何一步失败都不留下 ``out_path``。"""
    records: list[dict] = []

    def action():
        document = _read(doc_path)
        _checked(document)
        source, out = document["source"], Path(out_path)
        if _sha256(source["path"]) != source["sha256"]:
            raise ChartDocError("原文件在打开之后变过了")
        if out.exists():
            raise ChartDocError("目标文件已经存在")
        adapter = _adapter(source["kind"])
        records.extend(_plan(document))
        if blocked := [r for r in records if not r["writable"]]:
            raise ChartDocError(
                "；".join(f"{r['object']}.{r['prop']}：{r['reason']}" for r in blocked)
            )
        with tempfile.TemporaryDirectory(dir=out.parent) as folder:
            staged = Path(folder) / out.name
            adapter.write(document, records, staged)
            os.replace(staged, out)

    return {**_answer(action), "records": records}
