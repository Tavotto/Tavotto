"""前向兼容（ADR 0238）：不认识的键原样保留；`requires` 含不认识的项 = 按「来自更新的 Tavotto」处理，零写盘。

两半：
* 保留——后端对文档是**透传**（`validate_document` 只查骨架、原样返回），自动保存 / 另存为 / 版本节点 / 项目包
  这些落盘与读回的字节里，每一层的未知键都在；
* 满足不了的 `requires`——载荷在 `validate_document` 被拒（code `schema_too_new`，与 schema 过新同一出口）；
  **盘上现有文件**含满足不了的 `requires` 时，自动保存 / 另存为 / 自动保存进项目都不覆盖它（一个字节不动）。
"""

# ruff: noqa: F811, F401 - fixture 从别的用例文件导入
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

from tavotto import app as m
from tavotto.engine import atomicio, documents, layoutdir
from tests.test_autosave_into_project import _put, _slot, env, writer_on  # noqa: F401

F = {"z": "future"}


def future_doc(**top):
    """顶层、project、每张画布、对象、页面、参考线、布局组都带一个「未来字段」。"""
    return {
        "schema": 3,
        "zTop": F,
        "project": {"id": "p", "name": "n", "zProject": F},
        "canvases": [
            {
                "id": "c1",
                "name": "A",
                "page": {"w": 10, "h": 10, "zPage": 1},
                "objects": [
                    {"id": "r1", "type": "rect", "x": 0, "y": 0, "w": 5, "h": 5, "zObj": F},
                    {
                        "id": "p1",
                        "type": "panel",
                        "fileId": "f.pdf",
                        "overrides": [{"gid": "g", "prop": "color", "value": "#111", "zOv": 1}],
                        "zPanel": 1,
                    },
                ],
                "guides": [{"id": "gd", "axis": "x", "pos": 5, "zGuide": 1}],
                "layoutGroups": [{"id": "lg", "kind": "row", "order": ["r1"], "zGroup": 1}],
                "zCanvas": F,
            },
            {
                "id": "c2",
                "name": "B",
                "page": {"w": 1, "h": 1},
                "objects": [],
                "guides": [],
                "zOther": F,
            },
        ],
        "activeCanvasId": "c1",
        "createdAt": 0,
        "updatedAt": 1,
        **top,
    }


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "LAYOUT_DIR", tmp_path / "layouts")
    monkeypatch.setattr(m, "AUTOSAVE_DIR", tmp_path / "layouts" / documents.AUTOSAVE_DIRNAME)
    monkeypatch.setattr(m, "VERSIONS_DIR", tmp_path / "layouts" / "_versions")
    monkeypatch.setattr(m, "PROJECTS", {})
    monkeypatch.setattr(m, "DEFAULT_PROJECT", None)
    m.app.config["TESTING"] = True
    return m.app.test_client()


# ----------------------------------------------------------------- 未知键原样保留


def test_autosave_put_get_roundtrip_keeps_every_unknown_key(client):
    assert client.put("/api/autosave/d_fut", json=future_doc()).status_code == 200
    assert json.loads(_slot_bytes("d_fut")) == future_doc()
    assert client.get("/api/autosave/d_fut").get_json() == future_doc()


def test_layout_save_keeps_every_unknown_key(client):
    r = client.post("/api/layouts/Paper", json=future_doc())
    assert r.status_code == 200, r.get_json()
    assert client.get("/api/layouts/Paper").get_json() == future_doc()


def test_version_nodes_keep_every_unknown_key(client):
    r = client.post("/api/versions/dv", json={"doc": future_doc(), "auto": True})
    assert r.status_code == 200, r.get_json()
    vid = r.get_json()["version"]["id"]
    assert client.get(f"/api/versions/dv/{vid}").get_json()["doc"] == future_doc()


def test_project_package_roundtrip_keeps_every_unknown_key(tmp_path, monkeypatch):
    figs = tmp_path / "figs"
    figs.mkdir()
    m.open_project(str(figs))
    monkeypatch.setattr(m, "EXPORT_DIR", tmp_path / "exports")
    m.app.config["TESTING"] = True
    c = m.app.test_client()
    try:
        doc = future_doc()
        doc["canvases"][0]["objects"] = [doc["canvases"][0]["objects"][0]]
        r = c.post("/api/package", json={"doc": doc, "stem": "t"})
        assert r.status_code == 200, r.get_json()
        pkg = figs / "tavottofile" / "export" / r.get_json()["name"]
        import io

        opened = c.post(
            "/api/package/open",
            data={"package": (io.BytesIO(pkg.read_bytes()), "p.tavopkg")},
            content_type="multipart/form-data",
        )
        assert opened.status_code == 200, opened.get_json()
        assert opened.get_json()["doc"] == doc
    finally:
        m.reset_projects()


def _slot_bytes(doc_id):
    return m._autosave_path(doc_id).read_bytes()


# --------------------------------------------------------- requires：载荷被拒（schema_too_new 同一出口）

BAD_REQUIRES = [["x"], ["", "a"], "x", None, {"0": "x"}, [1], [["x"]]]


@pytest.mark.parametrize("requires", BAD_REQUIRES)
@pytest.mark.parametrize("schema", [3, 4])
def test_validate_refuses_unsupported_requires_like_a_newer_schema(requires, schema):
    doc = {**future_doc(), "schema": schema, "requires": requires}
    with pytest.raises(documents.DocumentError) as exc:
        documents.validate_document(doc)
    assert exc.value.code == "schema_too_new"


@pytest.mark.parametrize("requires", [[], None])
def test_empty_or_absent_requires_is_fine_and_kept_verbatim(requires):
    doc = future_doc()
    if requires is not None:
        doc["requires"] = requires
    assert documents.validate_document(doc) is doc
    assert ("requires" in doc) == (requires is not None)


@pytest.mark.parametrize("requires", BAD_REQUIRES)
def test_write_endpoints_refuse_a_payload_with_unsupported_requires_and_write_nothing(
    client, requires
):
    doc = {**future_doc(), "requires": requires}
    for call in (
        lambda: client.put("/api/autosave/d_x", json=doc),
        lambda: client.post("/api/layouts/Paper", json=doc),
        lambda: client.post("/api/versions/dv", json={"doc": doc, "auto": True}),
    ):
        r = call()
        assert r.status_code == 400 and r.get_json()["code"] == "schema_too_new"
    assert not m._autosave_path("d_x").exists()
    assert not (Path(m.LAYOUT_DIR) / "Paper.json").exists()


# ------------------------------------------- requires：盘上现有文件不许被覆盖（一个字节不动）


def _plant(path: Path, requires=("x",)):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(json.dumps({**future_doc(), "requires": list(requires)}).encode("utf-8"))
    return path.read_bytes()


def test_autosave_put_does_not_overwrite_a_slot_that_needs_newer_features(client):
    before = _plant(m._autosave_path("d_new"))
    # 不带基线 / 带对得上的基线：都不许盖
    for qs in ({}, {"base_revision": atomicio.existing_revision(m._autosave_path("d_new"))}):
        r = client.put("/api/autosave/d_new", query_string=qs, json=future_doc())
        assert r.status_code == 409 and r.get_json()["code"] == "document_requires_newer"
        assert m._autosave_path("d_new").read_bytes() == before


def test_layout_save_does_not_overwrite_a_file_that_needs_newer_features(client):
    before = _plant(Path(m.LAYOUT_DIR) / "Paper.json")
    r = client.post("/api/layouts/Paper", json=future_doc())
    assert r.status_code == 409 and r.get_json()["code"] == "document_requires_newer"
    assert (Path(m.LAYOUT_DIR) / "Paper.json").read_bytes() == before


def test_a_readable_plain_file_on_disk_is_still_overwritten(client):
    """守卫只认「盘上那份含满足不了的 requires」：普通文件、坏文件照旧能被盖。"""
    p = m._autosave_path("d_plain")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{not json", encoding="utf-8")
    assert client.put("/api/autosave/d_plain", json=future_doc()).status_code == 200
    _plant(p, requires=())
    assert client.put("/api/autosave/d_plain", json=future_doc()).status_code == 200


def test_autosave_into_project_does_not_overwrite_a_layout_that_needs_newer_features(
    env, writer_on
):
    client, project, h = env
    first = _put(client, h, "d1", doc=future_doc(), spec={}).get_json()["project_layout"]
    assert first["state"] == "saved"
    layout = project / "tavottofile" / f"{first['name']}.tavotto" / "layout.json"
    layout.write_bytes(json.dumps({**future_doc(), "requires": ["x"]}).encode("utf-8"))
    before = layout.read_bytes()
    current = layoutdir.locate(project / "tavottofile", first["name"]).current_revision()
    out = _put(
        client,
        h,
        "d1",
        doc=future_doc(updated=2),
        spec={"name": first["name"], "base": current},
        base_revision=atomicio.existing_revision(_slot("d1")),
    ).get_json()["project_layout"]
    assert out["state"] == "refused"
    assert layout.read_bytes() == before


def test_agent_layout_access_refuses_a_layout_that_needs_newer_features(tmp_path):
    """Agent / MCP 的读写都从 `layoutannotate.open_layout` 进（批注、矢量补丁、脚本样式同一个入口）：
    满足不了的 `requires` 与 schema 过新同一档（`layout_format_unsupported`），盘上字节不动。"""
    from tavotto.engine import layoutannotate

    path = layoutannotate.layout_target(tmp_path, "Paper")
    before = _plant(path)
    with pytest.raises(layoutannotate.LayoutError) as exc:
        layoutannotate.open_layout(tmp_path, "Paper")
    assert exc.value.code == "layout_format_unsupported"
    assert path.read_bytes() == before
    # 没有 requires 的同形文档照常打开
    path.write_bytes(json.dumps(future_doc()).encode("utf-8"))
    assert layoutannotate.open_layout(tmp_path, "Paper").doc["zTop"] == F


# --------------------------------------------------------------- 同源对


def test_known_requires_is_the_same_literal_on_both_sides():
    """后端 `KNOWN_REQUIRES` ↔ 前端 `types/document.ts` 的 `KNOWN_REQUIRES`（现为空集；以后加项两侧一起加）。"""
    src = (Path(__file__).resolve().parents[1] / "web/src/types/document.ts").read_text(
        encoding="utf-8"
    )
    hit = re.search(
        r"export const KNOWN_REQUIRES: ReadonlySet<string> = new Set<string>\((\[[^\]]*\])\)", src
    )
    assert hit, "document.ts 里找不到 KNOWN_REQUIRES 的字面量"
    assert set(ast.literal_eval(hit.group(1).replace("'", '"'))) == set(documents.KNOWN_REQUIRES)


# --------------------------------------------------------- 项目包导入：schema 没变、只多了未知 requires


def _requires_package(requires):
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("layout.json", json.dumps({**future_doc(), "requires": requires}))
        z.writestr("package_manifest.json", json.dumps({"kind": "tavotto-package", "version": 1}))
    buf.seek(0)
    return buf


def test_package_with_unknown_requires_says_newer_and_writes_nothing(tmp_path, monkeypatch):
    figs = tmp_path / "figs"
    figs.mkdir()
    m.open_project(str(figs))
    m.app.config["TESTING"] = True
    c = m.app.test_client()
    try:
        before = sorted(p.relative_to(figs).as_posix() for p in figs.rglob("*"))
        r = c.post(
            "/api/package/open",
            data={"package": (_requires_package(["future-feature"]), "p.tavopkg")},
            content_type="multipart/form-data",
        )
        body = r.get_json()
        assert r.status_code == 400, body
        assert body["code"] == "package_requires_newer", body
        assert body.get("params") in (None, {}), body
        assert sorted(p.relative_to(figs).as_posix() for p in figs.rglob("*")) == before
    finally:
        m.reset_projects()


def test_chart_package_with_unknown_requires_is_refused_on_the_direct_path(tmp_path, monkeypatch):
    """图表包的检视 / 安装不经 `/api/package/open`，直接校验 schema 4——那条路也必须拒绝。"""
    import io
    import zipfile

    from tavotto.engine import chartpackage, packagebudget
    from tests.test_chart_document_assets import document, freeze

    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    storage = tmp_path / "project"
    sealed = tmp_path / "a.tavotto"
    budget = packagebudget.input_budget()
    chartpackage.write_chart_package(sealed, document(freeze(storage)), storage, budget=budget)

    def repack(requires):
        buf = io.BytesIO()
        with zipfile.ZipFile(sealed) as src, zipfile.ZipFile(buf, "w") as out:
            for name in src.namelist():
                data = src.read(name)
                if name == "layout.json":
                    data = json.dumps({**json.loads(data), "requires": requires}).encode()
                out.writestr(name, data)
        return buf.getvalue()

    # 正面对照：同样重打包、没有必需功能的照常打开
    with chartpackage.inspect_chart_package(repack([]), budget=budget) as prepared:
        assert prepared.document["requires"] == []
    with pytest.raises(chartpackage.PackageError) as caught:
        with chartpackage.inspect_chart_package(repack(["future-feature"]), budget=budget):
            pass
    assert "schema_too_new" in (caught.value.code, *caught.value.params.values())
