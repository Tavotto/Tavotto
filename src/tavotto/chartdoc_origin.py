"""统一图表文档的 Origin 项目适配器：读入与写回都走产品现有的导入、保存接口，这里不另写一套。

保存流程长在应用入口里，适配器不反向导入它；应用启动时用 ``bind`` 把自己交进来。
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import tempfile
from pathlib import Path

_APP = None
_PAGE = "Graph1"
_ENV = ("TAVOTTO_CONFIG_DIR", "TAVOTTO_DATA_DIR")


def bind(flask_app) -> None:
    global _APP
    _APP = flask_app


@contextlib.contextmanager
def _session(path: Path):
    """在用完即弃的项目里导入原件；不碰用户的项目、配置与最近列表。"""
    from .engine import pool

    if _APP is None:
        raise RuntimeError("Origin 适配器需要应用先启动（import tavotto.app）")
    before = {name: os.environ.get(name) for name in _ENV}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        root = Path(folder).resolve() / "project"
        root.mkdir()
        for name in _ENV:
            os.environ[name] = str(Path(folder) / name.lower())
        try:
            client = _APP.test_client()
            # 不改默认项目：同一进程里别处打开着的项目不受影响。
            opened = _expect(
                client.post("/api/projects/open", json={"path": str(root), "default": False}), 200
            )
            client.environ_base["HTTP_X_TAVOTTO_PROJECT"] = opened["id"]
            asset = _expect(
                client.post(
                    f"/api/assets/import?name={path.stem}{path.suffix}", data=path.read_bytes()
                ),
                201,
            )
            yield client, root, asset["id"], asset["imported_chart"]
        finally:
            pool.shutdown_all(figures_dir=str(root), wait=True)
            for name, value in before.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value


def _expect(response, status):
    body = response.get_json()
    if response.status_code != status:
        detail = {k: v for k, v in (body or {}).items() if k in ("code", "error", "params")}
        raise ValueError(f"产品拒绝（{response.status_code}）：{detail}")
    return body


def open_source(path, engine):
    from . import chartbundle

    with _session(Path(path)) as (_, root, asset_id, page):
        if page["omissions"]:
            raise ValueError("这一页有读不出来的内容：" + "、".join(page["omissions"]))
        scene = chartbundle.extract_chart((root / asset_id).read_bytes()).source_svg
    return {
        "scene": scene,
        "chart": page["chart"],
        "overrides": page["overrides"],
        "page": _PAGE,
    }


def _native(path: Path, engine):
    """原件重新读一遍：模型、{(模型对象, 属性): 记录位置}、工作表列的记录。"""
    from .engine import originchart

    raw, fields, layout = path.read_bytes(), {}, {}
    _, chart, _, _ = originchart.import_view(
        raw, originchart.select_page(raw, _PAGE), engine, fields=fields, layout=layout
    )
    return chart, fields, layout


def plan(document, view):
    source = document["source"]
    path, model = Path(source["path"]), document["chart"]["model"]
    original, fields, layout = _native(path, model["engine"])
    owners = view["owners"]
    base = {"path": source["path"], "sha256": source["sha256"]}
    records = []
    for edit in document["overrides"]:
        gid, prop = edit["gid"], edit["prop"]
        owner = owners.get(gid)
        # 单根柱与它的系列是同一个模型对象；原件按系列存样式，柱没有自己的记录。
        member = any(o != gid and gid.startswith(o + ".") and owners[o] == owner for o in owners)
        field = None if member else fields.get((owner, prop))
        affected = [g for g, o in owners.items() if field and fields.get((o, prop)) == field]
        reason = ""
        if not field:
            reason = (
                "Origin 按整个系列存这个样式，没有单独某一项的记录"
                if member
                else "原件里没有找到存这个属性的记录"
            )
        records.append(
            {
                "source": base,
                "object": gid,
                "prop": prop,
                "before": view["before"].get(gid, {}).get(prop),
                "after": edit["value"],
                "locators": [f"bytes {field[0][0]}-{field[0][1]} {field[2]}"] if field else [],
                "affected": affected,
                "writable": field is not None,
                "reason": reason,
            }
        )
    return records + _data_records(base, original["model"], model, layout, owners)


def _data_records(base, original, model, layout, owners):
    """改过的工作表单元格，一格一条。"""
    records = []
    views = layout.get("worksheet_views", {})
    for name, cells in model["dataset"]["columns"].items():
        old = original["dataset"]["columns"].get(name, [])
        # 由它算出来的列（如差值列）画着的图形也会跟着变。
        derived = {d for d, of in model.get("column_differences", {}).items() if name in of}
        users = {
            "series:" + s["id"]
            for s in model["series"]
            if {name, *derived}
            & {s.get("x"), s.get("y"), s.get("sample_histogram", {}).get("group_column")}
        }
        for row, (before, after) in enumerate(zip(old, cells, strict=False)):
            if before == after:
                continue
            record = views[name][0] if name in views else None
            records.append(
                {
                    "source": base,
                    "object": f"column:{name}",
                    "prop": f"row {row}",
                    "before": before,
                    "after": after,
                    "locators": [f"bytes {record.start}-{record.end} row {row}"] if record else [],
                    "affected": [g for g, o in owners.items() if o in users],
                    "writable": record is not None,
                    "reason": "" if record else "原件里没有找到这一列的记录",
                }
            )
    return records


def write(document, records, out_path):
    path = Path(document["source"]["path"])
    with _session(path) as (client, _, asset_id, page):
        chart = document["chart"]
        if chart["binding"] != page["chart"]["binding"]:
            raise ValueError("文档的绑定和原件重新读出来的不一致")
        patches = [*page["overrides"]]
        replaced = {(e["gid"], e["prop"]) for e in document["overrides"]}
        patches = [e for e in patches if (e["gid"], e["prop"]) not in replaced]
        patches += document["overrides"]
        shown = _expect(
            client.post(
                "/api/engine/render",
                json={"id": asset_id, "chart": chart, "patches": patches, "inline_svg": True},
            ),
            200,
        )
        receipt = _expect(
            client.post(
                "/api/assets/origin-copy",
                json={
                    "id": asset_id,
                    "origin_source": page["origin_source"],
                    "chart": chart,
                    "patches": patches,
                    "chart_revision": shown["chart_revision"],
                },
            ),
            201,
        )
        data = (Path(receipt["export_dir"]) / receipt["file"]).read_bytes()
    if hashlib.sha256(data).hexdigest() == document["source"]["sha256"] and records:
        raise ValueError("写出的副本和原件一字不差，修改没有写进去")
    Path(out_path).write_bytes(data)
