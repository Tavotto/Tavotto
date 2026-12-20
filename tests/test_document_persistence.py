"""文档落盘的唯一实现（engine/atomicio + engine/documents）与它在 HTTP 层的出口。

覆盖 Prompt 02 §七/§八 的四件事：写入是原子的、非有限数进不去、
收纳目录里 Tavotto 自己的文件不是用户文档、修订号能给外部修改检测当基线。
"""

import hashlib
import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from tavotto import app as m
from tavotto.engine import atomicio, documentassets, documents, versionstore as engine_versionstore
from test_chart_document_assets import (
    SCENE_DIGEST,
    SOURCE,
    SOURCE_ID,
    chart as chart_state,
    reference as chart_reference,
)


@pytest.fixture
def client(tmp_path, monkeypatch):
    # 这份夹具的前提是**没有项目开着**（`project_layout_dir` 未开项目才退回
    # `LAYOUT_DIR`）。前提要自己立，不能赌上一个用例文件收拾干净了：
    # `test_bundled_runtime` / `test_compat_capture_parity` 各有一条 `open_project`
    # 之后不 reset 的用例，同一进程里排在本文件前面时，画布会存进那个项目的
    # `tavottofile/`，这里四条用例按 `tmp_path/<名字>.json` 找就 FileNotFoundError
    # （2026-09-17 本地按文件分片时撞到；CI 的分片恰好把它们隔开了）。
    m.reset_projects()
    monkeypatch.setattr(m, "LAYOUT_DIR", tmp_path)
    monkeypatch.setattr(m, "AUTOSAVE_DIR", tmp_path / documents.AUTOSAVE_DIRNAME)
    monkeypatch.setattr(m, "VERSIONS_DIR", tmp_path / documents.VERSIONS_DIRNAME)
    # 样式/规范清单已经搬去用户数据目录（ADR 0029）：把数据目录也指到
    # tmp_path，免得用例写到真实的 ~/Library/Application Support/Tavotto
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "userdata"))
    m.app.config["TESTING"] = True
    yield m.app.test_client()
    m.reset_projects()


PD = {
    "schema": 3,
    "project": {"id": "p", "name": "n"},
    "canvases": [
        {"id": "c1", "name": "Fig 1", "page": {"w": 10, "h": 10}, "objects": [], "guides": []}
    ],
    "activeCanvasId": "c1",
    "createdAt": 0,
    "updatedAt": 1,
}


# --------------------------- atomicio：写入本身 ------------------------------


def test_write_json_replaces_atomically_and_leaves_no_tmp(tmp_path):
    target = tmp_path / "sub" / "doc.json"
    atomicio.write_json(target, {"a": 1})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1}
    assert not list(target.parent.glob("*.tmp"))


def test_write_json_fsyncs_the_file_before_replacing(tmp_path, monkeypatch):
    """`os.replace` 只保证「要么旧要么新」，不保证新内容已经离开页缓存。

    掉电时少了这一步，replace 出来的会是一个**空文件**——比旧内容还糟。
    """
    # **判据要说清主语。** 只断言「有人被 fsync 了」是空的：写完之后还会
    # fsync 一次目录，所以哪怕把文件那次删掉，计数照样非零（本判据第一版
    # 正是这么写的，变异跑完全绿）。这里量的是「被 fsync 的里面有一个是
    # 普通文件」。
    regular: list[bool] = []
    real_fsync = os.fsync

    def spy(fd):
        regular.append(stat.S_ISREG(os.fstat(fd).st_mode))
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", spy)
    atomicio.write_json(tmp_path / "doc.json", {"a": 1})
    assert any(regular), "落盘的文件本身没有被 fsync（只 fsync 了目录不算）"


def test_write_json_rejects_non_finite_before_touching_disk(tmp_path):
    """NaN / ∞ 不是 JSON。写出去的文件浏览器 `JSON.parse` 读不动，
    表现是「这份文档打不开」而磁盘上看起来好端端的。"""
    target = tmp_path / "doc.json"
    atomicio.write_json(target, {"w": 1})

    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(atomicio.AtomicWriteError) as e:
            atomicio.write_json(target, {"w": bad})
        assert e.value.code == "non_finite_number"

    # 原文件一字未动，也没有半成品
    assert json.loads(target.read_text(encoding="utf-8")) == {"w": 1}
    assert not list(tmp_path.glob("*.tmp"))


def test_replace_failure_keeps_the_old_file_and_cleans_up(tmp_path, monkeypatch):
    target = tmp_path / "doc.json"
    atomicio.write_json(target, {"v": "old"})

    def boom(_src, _dst):
        raise OSError(13, "permission denied")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(atomicio.AtomicWriteError) as e:
        atomicio.write_json(target, {"v": "new"})
    assert e.value.code == "replace_failed"

    assert json.loads(target.read_text(encoding="utf-8")) == {"v": "old"}
    assert not list(tmp_path.glob("*.tmp"))


def test_content_revision_tracks_content_not_mtime(tmp_path):
    """修订号回答「内容变了没有」。掺进 mtime 的话，一次 touch、一次从备份
    原样恢复都会变出新修订号，外部修改检测就会对着逐字节相同的文件报冲突。"""
    target = tmp_path / "doc.json"
    atomicio.write_json(target, {"a": 1})
    first = atomicio.content_revision(target)

    os.utime(target, (0, 0))
    assert atomicio.content_revision(target) == first

    atomicio.write_json(target, {"a": 2})
    assert atomicio.content_revision(target) != first

    assert atomicio.content_revision(tmp_path / "nope.json") is None


# --------------------------- documents：格式判据 ------------------------------


def test_validate_rejects_future_schema_with_its_own_code():
    """更新版本写出的文档不能「尽力打开」——那是用旧规则重写用户的新数据。"""
    with pytest.raises(documents.DocumentError) as e:
        documents.validate_document({"schema": documents.SCHEMA_CURRENT + 1})
    assert e.value.code == "schema_too_new"


@pytest.mark.parametrize(
    "raw",
    [
        [1, 2],
        {"schema": 1},
        {"schema": 3},  # 项目文档没有画布
        {"schema": 3, "canvases": []},
    ],
)
def test_validate_rejects_non_documents(raw):
    with pytest.raises(documents.DocumentError) as e:
        documents.validate_document(raw)
    assert e.value.code == "invalid_document"


def test_schema5_is_too_new_and_current_schema_is_four():
    """schema 4 是本构建能读写的最高版本；schema 5 走同一个 `schema_too_new` 出口。"""
    assert documents.SCHEMA_CURRENT == documents.SCHEMA_CHART_PROJECT == 4
    assert documents.SUPPORTED_SCHEMAS == (2, 3, 4)
    with pytest.raises(documents.DocumentError) as e:
        documents.validate_document({"schema": 5, "canvases": []})
    assert e.value.code == "schema_too_new"


def test_validate_document_dispatches_schema4_to_the_chart_validator(monkeypatch):
    """分派在 `validate_document` 里：六个调用点一次覆盖，不另设入口端点。"""
    calls = []

    def authoritative(raw, *, require_sources=True):
        calls.append((raw, require_sources))
        return raw

    monkeypatch.setattr(documents, "validate_chart_document", authoritative)
    chart = {"schema": 4, "canvases": [{"objects": []}]}
    assert documents.validate_document(chart) is chart
    assert documents.validate_document(chart, require_sources=False) is chart
    # schema 2 / 3 不走图表校验器（判据与返回值逐字不变）
    for raw in ({"schema": 2, "objects": []}, PD):
        assert documents.validate_document(raw) is raw
    assert calls == [(chart, True), (chart, False)]


def test_reserved_stems_are_derived_from_the_real_filenames():
    """枚举而不是前缀规则：画布名净化后可能以 `_` 开头（`（图一）` → `_图一_`），
    前缀规则会把用户的文档藏起来。"""
    assert not documents.is_user_document_stem("_styles")
    assert documents.is_user_document_stem("_图一_")
    assert documents.is_user_document_stem("主图")


# --------------------------- HTTP 出口 ---------------------------------------


def test_autosave_put_rejects_non_finite_and_keeps_disk(client, tmp_path):
    assert client.put("/api/autosave/d1", json=PD).status_code == 200
    saved = (tmp_path / documents.AUTOSAVE_DIRNAME / "d1.json").read_text(encoding="utf-8")

    bad = json.dumps({**PD, "updatedAt": 2}).replace('"updatedAt": 2', '"updatedAt": NaN')
    resp = client.put("/api/autosave/d1", data=bad, content_type="application/json")
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "non_finite_number"
    assert (tmp_path / documents.AUTOSAVE_DIRNAME / "d1.json").read_text(encoding="utf-8") == saved


def test_autosave_exposes_revision_on_write_and_read(client):
    put = client.put("/api/autosave/d2", json=PD).get_json()
    assert put["revision"]
    get = client.get("/api/autosave/d2")
    assert get.headers["X-Tavotto-Revision"] == put["revision"]

    same = client.put("/api/autosave/d2", json=PD).get_json()
    assert same["revision"] == put["revision"]
    changed = client.put("/api/autosave/d2", json={**PD, "updatedAt": 99}).get_json()
    assert changed["revision"] != put["revision"]


def test_autosave_put_reports_future_schema(client):
    resp = client.put("/api/autosave/d3", json={**PD, "schema": documents.SCHEMA_CURRENT + 1})
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "schema_too_new"


def test_layout_save_is_atomic(client, tmp_path, monkeypatch):
    """用户的「另存为」。改成原子写之前，这里是 `write_text` 直接盖：
    写到一半失败留下截断文件，而好的那一份已经被顶掉了。"""
    assert client.post("/api/layouts/主图", json={"schema": 2, "objects": []}).status_code == 200
    good = (tmp_path / "主图.json").read_text(encoding="utf-8")

    def boom(_src, _dst):
        raise OSError(28, "no space left on device")

    monkeypatch.setattr(os, "replace", boom)
    resp = client.post("/api/layouts/主图", json={"schema": 2, "objects": [{"type": "text"}]})
    assert resp.status_code == 500
    # 阶段是 replace_failed，对外按真实原因（ENOSPC）归成 disk_full；响应不带 params、不含路径
    body = resp.get_json()
    assert body["code"] == "disk_full" and "params" not in body
    assert str(tmp_path) not in str(body)

    assert (tmp_path / "主图.json").read_text(encoding="utf-8") == good
    assert not list(tmp_path.glob("*.tmp"))


def test_layout_save_rejects_non_finite(client, tmp_path):
    bad = '{"schema": 2, "page": {"w": Infinity}}'
    resp = client.post("/api/layouts/坏图", data=bad, content_type="application/json")
    assert resp.status_code == 400 and resp.get_json()["code"] == "non_finite_number"
    assert not (tmp_path / "坏图.json").exists()


def test_layout_save_round_trips_a_project_document(client, tmp_path):
    """「另存为」写下去的就是读回来的（ADR 0023 §5a 的 round-trip 用例）。"""
    assert client.post("/api/layouts/主图", json=PD).status_code == 200
    got = client.get("/api/layouts/主图").get_json()
    assert got == PD
    assert "主图" in client.get("/api/layouts").get_json()["layouts"]


#: 一条已存 Figure 快照引用（形状由 `svgstore.validate_reference` 定义；这里只考验搬运）。
FIGURE_SNAPSHOT = {
    "version": 1,
    "sourceId": "panel.svg",
    "patchHash": "sha256:" + "a" * 64,
    "receiptId": "sha256:" + "b" * 64,
    "snapshotId": "c" * 64,
}

CHART_PROJECT = {
    "schema": 4,
    "project": {"id": "p", "name": "n"},
    "canvases": [
        {
            "id": "c1",
            "name": "Fig 1",
            "page": {"w": 10, "h": 10},
            "objects": [
                {
                    "id": "panel",
                    "type": "panel",
                    "fileId": "panel.svg",
                    "figureSnapshot": FIGURE_SNAPSHOT,
                }
            ],
            "guides": [],
        }
    ],
    "activeCanvasId": "c1",
    "createdAt": 0,
    "updatedAt": 1,
}


def test_schema3_and_schema4_share_one_directory_and_one_list(client, tmp_path):
    """同一套存储：没有按 schema 分的子目录，也没有第二份列表。"""
    assert client.post("/api/layouts/排版三", json=PD).status_code == 200
    saved = client.post("/api/layouts/图表排版", json=CHART_PROJECT)
    assert saved.status_code == 200, saved.get_json()
    assert sorted(p.name for p in tmp_path.glob("*.json")) == sorted(
        ["排版三.json", "图表排版.json"]
    )
    assert not (tmp_path / "documents").exists(), "出现了按格式分的第二套目录"
    listed = client.get("/api/layouts").get_json()
    assert {"排版三", "图表排版"} <= set(listed["layouts"])
    assert "document_format" not in listed and "document_dir" not in listed
    assert client.get("/api/layouts/图表排版").get_json() == CHART_PROJECT
    # 同一条版本历史：schema 3 / 4 都落在同一个 VERSIONS_DIR 里
    three = client.post("/api/versions/doc-three", json={"doc": PD})
    four = client.post("/api/versions/doc-four", json={"doc": CHART_PROJECT})
    assert three.status_code == 200, three.get_json()
    assert four.status_code == 200, four.get_json()
    versions_dir = tmp_path / documents.VERSIONS_DIRNAME
    for doc_id in ("doc-three", "doc-four"):
        assert (versions_dir / f"{doc_id}{engine_versionstore.STORE_SUFFIX}").is_dir()


def test_figure_snapshot_preview_uses_the_shared_document_route(client):
    """前端统一预览 URL 必须进入归档预览校验，而不是落到 404。"""
    response = client.post("/api/figure-preview", json={})
    assert response.status_code == 400
    assert response.get_json()["code"] == "invalid_preview_options"


def test_schema4_save_reports_figure_snapshots_from_its_canvases(client):
    """schema 4 的保存响应带上面板的 `figure_snapshots` 与 `chart_sources`；
    同一份正文改成 schema 3 时 `figure_snapshots` 一样（同一套存储），只少图表附加字段。"""
    resp = client.post("/api/layouts/图表排版", json=CHART_PROJECT)
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert body["figure_snapshots"] == {"panel": FIGURE_SNAPSHOT}
    assert body["chart_sources"] == []
    assert "document_format" not in body
    same_as_three = client.post("/api/layouts/排版三", json={**CHART_PROJECT, "schema": 3})
    assert same_as_three.status_code == 200, same_as_three.get_json()
    assert same_as_three.get_json()["figure_snapshots"] == {"panel": FIGURE_SNAPSHOT}
    assert "chart_sources" not in same_as_three.get_json(), "schema 3 不该带图表附加字段"


def _chart_panel():
    return {
        "id": "panel",
        "type": "panel",
        "fileId": SOURCE_ID,
        "fileKind": "svg",
        "chart": chart_state(),
        "chartSource": chart_reference(),
        "overrides": [],
    }


def _chart_document(panel=None):
    return {
        "schema": documents.SCHEMA_CHART_PROJECT,
        "project": {"id": "p", "name": "n"},
        "canvases": [
            {
                "id": "c1",
                "name": "Fig 1",
                "page": {"w": 10, "h": 10},
                "objects": [panel if panel is not None else _chart_panel()],
                "guides": [],
            }
        ],
        "activeCanvasId": "c1",
        "createdAt": 0,
        "updatedAt": 1,
    }


def _fake_chart_snapshot(tmp_path):
    """不 spawn worker：只提供 `_freeze_document_sources` 需要的三片（输入字节 / 场景 / 校验路径）。"""
    digest = hashlib.sha256(SOURCE).hexdigest()

    def snapshot(file_id, chart, **kwargs):
        return SimpleNamespace(
            input_svg=SOURCE,
            scene={"scene_digest": SCENE_DIGEST},
            path=tmp_path / "chart_sources" / f"{digest}.svg",
            source_sha256=digest,
        )

    return snapshot


def test_schema4_named_save_freezes_the_chart_source_at_the_document_root(
    client, tmp_path, monkeypatch
):
    """未打开项目也是合法保存路径：来源附件落到文档同根 `layouts/chart_sources/`，
    保存响应的 `chart_sources` 说得出它是哪一张画布、哪一个面板的哪一份来源。"""
    monkeypatch.setattr(m, "_render_chart_snapshot", _fake_chart_snapshot(tmp_path))
    doc = _chart_document()
    doc["canvases"][0]["objects"][0].pop("chartSource")
    resp = client.post("/api/layouts/图表", json=doc)
    assert resp.status_code == 200, resp.get_json()
    digest = hashlib.sha256(SOURCE).hexdigest()
    frozen = tmp_path / "chart_sources" / f"{digest}.svg"
    assert frozen.read_bytes() == SOURCE
    assert resp.get_json()["chart_sources"] == [
        {
            "canvas_index": 0,
            "object_index": 0,
            "canvas_id": "c1",
            "panel_id": "panel",
            "chart_source": chart_reference(),
        }
    ]
    # 正文里写的就是冻结后的闭集引用；读回来相同。
    saved = client.get("/api/layouts/图表").get_json()
    assert saved["canvases"][0]["objects"][0]["chartSource"] == chart_reference()


def test_schema4_autosave_freezes_the_chart_source_before_the_body(client, tmp_path, monkeypatch):
    monkeypatch.setattr(m, "_render_chart_snapshot", _fake_chart_snapshot(tmp_path))
    doc = _chart_document()
    doc["canvases"][0]["objects"][0].pop("chartSource")
    resp = client.put("/api/autosave/d_chart", json=doc)
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["chart_sources"][0]["chart_source"] == chart_reference()
    assert (tmp_path / "chart_sources" / (hashlib.sha256(SOURCE).hexdigest() + ".svg")).is_file()


def test_schema3_with_stray_chart_state_never_enters_the_chart_path(client, tmp_path):
    """schema 2 / 3 的 `validate_document` 只查骨架。正文里夹带 `chart`（还缺 `fileId`）
    时若按**内容**判据送进图表路径，`obj["fileId"]` / `panel["chart"]` 抛的是 KeyError
    → 500。判据必须是 schema 号：旧文档仍按旧文档保存，图表机制不碰它。"""
    doc = {
        "schema": 3,
        "project": {"id": "p", "name": "n"},
        "canvases": [
            {
                "id": "c1",
                "name": "Fig 1",
                "page": {"w": 10, "h": 10},
                "objects": [{"id": "panel", "type": "panel", "chart": {"model": {}}}],
                "guides": [],
            }
        ],
        "activeCanvasId": "c1",
        "createdAt": 0,
        "updatedAt": 1,
    }
    resp = client.post("/api/layouts/旧文档", json=doc)
    assert resp.status_code == 200, resp.get_json()
    assert "chart_sources" not in resp.get_json()
    assert not (tmp_path / "chart_sources").exists()
    assert client.get("/api/layouts/旧文档").get_json() == doc

    auto = client.put("/api/autosave/d_old", json=doc)
    assert auto.status_code == 200, auto.get_json()
    assert "chart_sources" not in auto.get_json()


def test_read_chart_input_reads_the_archived_source_without_a_project(client, tmp_path):
    """读侧与写侧同一根：未打开项目时 `_read_chart_input` 从 `layouts/chart_sources/`
    取已有来源，而不是 `current_ctx()` 直接抛 409。"""
    ref = documentassets.freeze_source(tmp_path, SOURCE_ID, SOURCE, scene_digest=SCENE_DIGEST)
    path, data = m._read_chart_input(SOURCE_ID, chart_source=ref, scene_digest=SCENE_DIGEST)
    assert data == SOURCE
    assert path == tmp_path / "chart_sources" / f"{ref['bytesSha256']}.svg"


def test_canvas_style_binding_with_owned_overrides_round_trips(client):
    """画布的样式绑定连同 `owned`（ADR 0081 §十三：哪些 override 是样式写的 + 写入那一刻脚本的
    原生值）原样存、原样读回——另存为与自动保存两条路。后端不认识这些字段，**一个都不许丢**：
    丢了 `owned` 的文档重开后样式写的 override 全被当成用户手改，脚本重跑再也不让位。"""
    style = {
        "id": "s1",
        "snapshot": {"element": {"title": {"fontsize": 8}}, "pt_basis": "page"},
        "owned": {
            "p1@f1": {"axes_0.title": {"fontsize": {"value": 8, "base": 10.0}}},
            "p2@f2": {"axes_0.xlabel": {"color": {"value": "#123456"}}},
        },
    }
    doc = {**PD, "canvases": [{**PD["canvases"][0], "style": style}]}
    assert client.post("/api/layouts/绑定", json=doc).status_code == 200
    assert client.get("/api/layouts/绑定").get_json()["canvases"][0]["style"] == style
    assert client.put("/api/autosave/owned", json=doc).status_code == 200
    assert client.get("/api/autosave/owned").get_json()["canvases"][0]["style"] == style


@pytest.mark.parametrize(
    "raw",
    [
        {"doc": {"schema": 2, "objects": []}},  # 包一层的旧验收脚本形状
        {"objects": []},  # 没有 schema
        [1, 2],  # 不是对象
        {"schema": 3, "canvases": []},  # 项目文档没有画布
    ],
)
def test_layout_save_rejects_things_that_are_not_documents(client, tmp_path, raw):
    """另存为与自动保存同一份判据：不是文档的载荷落不了盘（以前这条路一个字段都不查）。"""
    resp = client.post("/api/layouts/坏图", json=raw)
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "invalid_document"
    assert not list(tmp_path.glob("*.json")) and not list(tmp_path.rglob("坏图*"))


def test_layout_save_reports_future_schema_and_keeps_the_old_file(client, tmp_path):
    """来自更新版本的文档不许经「另存为」进 tavottofile/：写进去之后每一次打开都会被拒，
    而且它会顶掉同名的那份好文件。"""
    assert client.post("/api/layouts/主图", json={"schema": 2, "objects": []}).status_code == 200
    resp = client.post("/api/layouts/主图", json={"schema": 99, "canvases": [{}]})
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "schema_too_new"
    assert client.get("/api/layouts/主图").get_json() == {"schema": 2, "objects": []}


def test_legacy_styles_file_is_not_listed_as_a_document(client, tmp_path):
    """老装机的 `LAYOUT_DIR/_styles.json` 可能还躺在那儿（ADR 0029 之后新装
    机不再往这里写），而画布列表是对同一个目录 `glob("*.json")`——不剔掉的话
    「打开画布」里会多出一条叫 `_styles` 的东西。"""
    (tmp_path / documents.STYLES_FILENAME).write_text('{"styles": []}', encoding="utf-8")
    assert client.post("/api/layouts/主图", json={"schema": 2}).status_code == 200

    names = client.get("/api/layouts").get_json()["layouts"]
    assert "主图" in names
    assert "_styles" not in names


def test_layout_listing_carries_modified_times_for_listed_names_only(client, tmp_path):
    """「打开」列表的日期元信息（加字段）：每个列出的名字都有一个修改时间，被剔掉的不出现。"""
    (tmp_path / documents.STYLES_FILENAME).write_text('{"styles": []}', encoding="utf-8")
    assert client.post("/api/layouts/主图", json={"schema": 2}).status_code == 200
    body = client.get("/api/layouts").get_json()
    assert set(body["modified"]) == set(body["layouts"])
    assert isinstance(body["modified"]["主图"], (int, float))
    assert "_styles" not in body["modified"]


def test_reserved_name_is_not_reachable_through_the_document_api(client, tmp_path):
    """否则一份画布能把老装机上那份样式表整个盖掉。"""
    legacy = tmp_path / documents.STYLES_FILENAME
    legacy.write_text('{"styles": [{"id": "s1", "name": "S1"}]}', encoding="utf-8")
    before = legacy.read_text(encoding="utf-8")

    resp = client.post("/api/layouts/_styles", json={"schema": 2, "objects": []})
    assert resp.status_code == 409 and resp.get_json()["code"] == "reserved_name"
    assert client.get("/api/layouts/_styles").status_code == 409
    assert legacy.read_text(encoding="utf-8") == before


# ------------------- 外部修改检测（Prompt 03 / R-08） ------------------------


def test_revision_baseline_blocks_a_write_over_someone_elses_content(client, tmp_path):
    """外部工具改过磁盘上那份之后，带旧修订号来的整份 PUT 必须被挡下。

    这是 `base`（updatedAt 比较）看不见的那一类：外部工具改完文档往往一个
    字节的 updatedAt 都不动，甚至写回一个更小的值。
    """
    first = client.put("/api/autosave/d1", json=PD).get_json()
    slot = tmp_path / documents.AUTOSAVE_DIRNAME / "d1.json"

    # 编辑器外的改动：内容变了，**updatedAt 反而更旧**
    theirs = {**PD, "updatedAt": 0, "project": {"id": "p", "name": "theirs"}}
    slot.write_text(json.dumps(theirs), encoding="utf-8")

    r = client.put(f"/api/autosave/d1?base_revision={first['revision']}", json=PD)
    assert r.status_code == 409
    body = r.get_json()
    assert body["code"] == "external_change"
    # 磁盘上对方那份一个字节没动
    assert json.loads(slot.read_text(encoding="utf-8"))["project"]["name"] == "theirs"
    # 摘要要能回答「那边现在是什么」，并带上当下的修订号（显式覆盖拿它当基线）
    assert body["summary"]["objects"] == 0
    assert body["summary"]["name"] == "theirs"
    assert body["revision"] == body["summary"]["revision"] != first["revision"]

    # 拿 409 里回的那个修订号再写一次 = 明确覆盖，放行
    ok = client.put(f"/api/autosave/d1?base_revision={body['revision']}", json=PD)
    assert ok.status_code == 200
    assert json.loads(slot.read_text(encoding="utf-8"))["project"]["name"] == "n"


@pytest.mark.parametrize("kind", ["autosave", "save_as"])
def test_write_receipt_does_not_authorize_an_unseen_external_version(
    kind, client, tmp_path, monkeypatch
):
    """外部写入不取文档锁。A 替换成功后，即使 B 立刻换掉文件，A 的回执也不能认领 B。"""
    slot = kind == "autosave"
    target = m._autosave_path("own") if slot else tmp_path / "own.json"
    other = atomicio.dumps_json({**PD, "project": {"id": "p", "name": "another edit"}})
    original = atomicio._exchange_document
    written = []

    def interfere(src, dst):
        retained = original(src, dst)
        if Path(dst) == target:
            written.append(target.read_bytes())
            if len(written) == 1:
                replacement = tmp_path / "external.tmp"
                replacement.write_bytes(other)
                os.replace(replacement, dst)
        return retained

    def save(revision, tick):
        doc = {**PD, "updatedAt": tick}
        if slot:
            return client.put(f"/api/autosave/own?base_revision={revision}", json=doc)
        return _save_as(client, "own", doc=doc, base_revision=revision)

    baseline = save(m.REVISION_ABSENT, 1).get_json()["revision"]
    monkeypatch.setattr(atomicio, "_exchange_document", interfere)
    first = save(baseline, 2)
    assert first.status_code == 200 and len(written) == 1
    assert target.read_bytes() == other != written[0]
    receipt = first.get_json()["revision"]
    second = save(receipt, 3)
    assert (second.status_code, len(written), target.read_bytes() == other) == (409, 1, True)
    assert receipt == atomicio.revision_of(written[0])
    assert second.get_json()["code"] == "external_change"
    assert second.get_json()["revision"] == atomicio.revision_of(other)


@pytest.mark.parametrize("winerror", [5, 32, 33])
@pytest.mark.parametrize("result", ["released", "permanent", "changed", "unreadable"])
def test_verified_autosave_retries_only_a_busy_unchanged_slot(
    winerror, result, client, monkeypatch
):
    initial = client.put("/api/autosave/busy", json=PD).get_json()["revision"]
    target = m._autosave_path("busy")
    old = target.read_bytes()
    theirs = atomicio.dumps_json({**PD, "updatedAt": 7})
    original = atomicio._exchange_document
    revision = atomicio.existing_revision
    attempts, waits = [], []
    lock = m._document_lock(target)

    def replace(src, dst):
        if Path(dst) == target:
            assert lock.locked() and Path(src).is_file()
            attempts.append(Path(src))
            if len(attempts) <= 2 or result == "permanent":
                error = PermissionError("controlled")
                error.winerror = winerror
                raise error
        return original(src, dst)

    def backoff(seconds):
        assert lock.locked() and not attempts[-1].exists()
        waits.append(seconds)
        if result == "changed" and len(waits) == 2:
            target.write_bytes(theirs)

    def check(path):
        if path == target and result == "unreadable" and waits:
            raise PermissionError("baseline no longer readable")
        return revision(path)

    monkeypatch.setattr(atomicio, "_exchange_document", replace)
    monkeypatch.setattr(atomicio.time, "sleep", backoff)
    monkeypatch.setattr(atomicio, "existing_revision", check)
    response = client.put(
        f"/api/autosave/busy?base_revision={initial}", json={**PD, "updatedAt": 2}
    )
    assert all(not p.exists() for p in attempts)
    data = response.get_json()
    if result == "permanent":
        assert (response.status_code, data["code"], len(attempts)) == (500, "file_locked", 5)
        assert target.read_bytes() == old
    elif result == "unreadable":
        assert (response.status_code, data["code"], len(attempts)) == (
            409,
            "revision_unreadable",
            1,
        )
        assert target.read_bytes() == old
    elif result == "changed":
        assert (response.status_code, data["code"], len(attempts)) == (409, "external_change", 2)
        assert data["revision"] == atomicio.revision_of(theirs)
        assert target.read_bytes() == theirs
    else:
        assert response.status_code == 200 and len(attempts) == 3
        assert data["revision"] == revision(target) != initial
        assert json.loads(target.read_bytes())["updatedAt"] == 2
    pauses = {"released": 2, "permanent": 4, "changed": 2, "unreadable": 1}
    assert waits == [0.05] * pauses[result]
    assert not list(target.parent.glob("*.tmp"))


def test_summary_and_explicit_overwrite_refer_to_the_same_bytes(client, monkeypatch):
    first = client.put("/api/autosave/info", json=PD).get_json()["revision"]
    target = m._autosave_path("info")
    original = target.read_bytes()
    theirs = atomicio.dumps_json({**PD, "updatedAt": 91})
    parse = documents.loads_document
    swapped = []

    def swap_after_read(raw, *args, **kwargs):
        value = parse(raw, *args, **kwargs)
        if raw == original and not swapped:
            target.write_bytes(theirs)
            swapped.append(True)
        return value

    monkeypatch.setattr(documents, "loads_document", swap_after_read)
    summary = client.get("/api/autosave/info/summary").get_json()
    assert swapped and summary["updatedAt"] == 1
    # 用户确认的正是摘要里看过的版本，之后到达的更新仍要触发冲突。
    answer = client.put(f"/api/autosave/info?base_revision={summary['revision']}", json=PD)
    assert (answer.status_code, target.read_bytes() == theirs) == (409, True)
    assert summary["revision"] == first


def test_conflict_and_summary_name_one_external_version(client, monkeypatch):
    revision = client.put("/api/autosave/between", json=PD).get_json()["revision"]
    target = m._autosave_path("between")
    target.write_bytes(atomicio.dumps_json({**PD, "updatedAt": 88}))
    latest = atomicio.dumps_json({**PD, "updatedAt": 99})
    summary = m.document_summary

    def change_before_summary(path):
        assert path == target
        target.write_bytes(latest)
        return summary(path)

    monkeypatch.setattr(m, "document_summary", change_before_summary)
    result = client.put(f"/api/autosave/between?base_revision={revision}", json=PD)
    assert result.status_code == 409
    data = result.get_json()
    assert data["summary"]["updatedAt"] == 99
    assert data["revision"] == data["summary"]["revision"] == atomicio.revision_of(latest)


@pytest.mark.parametrize("kind", ["autosave", "save_as"])
@pytest.mark.parametrize("new", [True, False])
def test_external_change_during_source_freeze_survives(kind, new, client, tmp_path, monkeypatch):
    slot = kind == "autosave"
    target = m._autosave_path("freezing") if slot else tmp_path / "freezing.json"
    theirs = atomicio.dumps_json({**PD, "updatedAt": 42})

    def save(revision):
        if slot:
            return client.put(f"/api/autosave/freezing?base_revision={revision}", json=PD)
        return _save_as(client, "freezing", base_revision=revision)

    base = m.REVISION_ABSENT if new else save(m.REVISION_ABSENT).get_json()["revision"]
    freeze = m._freeze_document_sources

    def interfere(doc):
        value = freeze(doc)
        target.write_bytes(theirs)
        return value

    monkeypatch.setattr(m, "_freeze_document_sources", interfere)
    result = save(base)
    assert (result.status_code, target.read_bytes() == theirs) == (409, True)
    assert result.get_json()["code"] == "external_change"


@pytest.mark.parametrize("kind", ["autosave", "save_as"])
@pytest.mark.parametrize("new", [True, False])
def test_external_change_during_temp_fsync_survives(kind, new, client, tmp_path, monkeypatch):
    """在字节已写完、系统替换之前插入外部写入，也不能被归入本次回执。"""
    slot = kind == "autosave"
    target = m._autosave_path("syncing") if slot else tmp_path / "syncing.json"
    theirs = atomicio.dumps_json({**PD, "updatedAt": 92})

    def save(revision):
        if slot:
            return client.put(f"/api/autosave/syncing?base_revision={revision}", json=PD)
        return _save_as(client, "syncing", base_revision=revision)

    base = m.REVISION_ABSENT if new else save(m.REVISION_ABSENT).get_json()["revision"]
    fsync = os.fsync
    injected = []

    def write_during_sync(fd):
        fsync(fd)
        if not injected and list(target.parent.glob(target.name + ".*.tmp")):
            target.write_bytes(theirs)
            injected.append(True)

    monkeypatch.setattr(os, "fsync", write_during_sync)
    response = save(base)
    assert injected and response.status_code == 409
    assert response.get_json()["revision"] == atomicio.revision_of(theirs)
    assert response.get_json()["code"] == "external_change"
    assert target.read_bytes() == theirs and not list(target.parent.glob("*.tmp"))


@pytest.mark.skipif(os.name != "nt", reason="Windows 文件打开期间真实的共享冲突")
def test_windows_autosave_recovers_when_reader_closes(client, monkeypatch):
    initial = client.put("/api/autosave/openhandle", json=PD).get_json()["revision"]
    target = m._autosave_path("openhandle")
    held = target.open("rb")
    attempts = []
    replace = atomicio._exchange_document
    wait = m.time.sleep

    def observe(src, dst):
        if Path(dst) != target:
            return replace(src, dst)
        try:
            retained = replace(src, dst)
        except PermissionError as exc:
            attempts.append(exc.winerror)
            raise
        attempts.append("ok")
        return retained

    def release(seconds):
        if attempts and not held.closed:
            assert m.engine_doclock.holds_lock()
            held.close()
        wait(seconds)

    with held:
        monkeypatch.setattr(atomicio, "_exchange_document", observe)
        monkeypatch.setattr(m.time, "sleep", release)
        response = client.put(
            f"/api/autosave/openhandle?base_revision={initial}", json={**PD, "updatedAt": 2}
        )
    assert attempts and attempts[0] in {5, 32, 33}
    assert attempts[-1] == "ok" and 2 <= len(attempts) <= 5
    assert response.status_code == 200
    assert atomicio.existing_revision(target) == response.get_json()["revision"] != initial
    assert json.loads(target.read_bytes())["updatedAt"] == 2


@pytest.mark.parametrize("why", ["unversioned", "write_failed", "dir_fsync_failed", "other"])
def test_unverified_or_nonreplace_failures_are_never_replayed(why, client, monkeypatch):
    initial = client.put("/api/autosave/boundary", json=PD).get_json()["revision"]
    target = m._autosave_path("boundary")
    before = target.read_bytes()
    write = atomicio.write_json
    calls = []

    def fail(path, doc, **kwargs):
        if path != target:
            return write(path, doc, **kwargs)
        calls.append(True)
        if why == "dir_fsync_failed":
            write(path, doc, **kwargs)
        stage = "replace_failed" if why in {"unversioned", "other"} else why
        error = PermissionError("controlled")
        error.winerror = 87 if why == "other" else 32
        raise atomicio.AtomicWriteError(stage, "controlled", target) from error

    monkeypatch.setattr(atomicio, "write_json", fail)
    suffix = "?base=1" if why == "unversioned" else f"?base_revision={initial}"
    result = client.put(f"/api/autosave/boundary{suffix}", json={**PD, "updatedAt": 2})
    assert result.status_code == 500 and len(calls) == 1
    assert (target.read_bytes() == before) == (why != "dir_fsync_failed")


def test_matching_revision_passes_and_advances(client):
    put = client.put("/api/autosave/d1", json=PD).get_json()
    again = client.put(f"/api/autosave/d1?base_revision={put['revision']}", json=PD)
    assert again.status_code == 200
    # 内容一样 → 修订号一样；基线因此不需要额外推进
    assert again.get_json()["revision"] == put["revision"]


def test_absent_sentinel_blocks_the_second_tab_creating_the_same_document(client, tmp_path):
    """两个标签页同时新建同一份文档：后写的那个不许整份盖掉先写的。

    这是判据的**另一条边**。少了 `absent` 哨兵，双方都拿不出修订号，
    后端一律放行——而这正是这条判据要挡的事。
    """
    client.put("/api/autosave/dup", json={**PD, "project": {"id": "p", "name": "first"}})
    r = client.put(
        f"/api/autosave/dup?base_revision={m.REVISION_ABSENT}",
        json={**PD, "project": {"id": "p", "name": "second"}},
    )
    assert r.status_code == 409
    assert r.get_json()["code"] == "external_change"
    slot = tmp_path / documents.AUTOSAVE_DIRNAME / "dup.json"
    assert json.loads(slot.read_text(encoding="utf-8"))["project"]["name"] == "first"


def test_absent_sentinel_passes_when_the_slot_really_is_empty(client):
    r = client.put(f"/api/autosave/fresh?base_revision={m.REVISION_ABSENT}", json=PD)
    assert r.status_code == 200


def test_a_hash_baseline_still_recreates_a_file_deleted_outside(client, tmp_path):
    """两侧故意不对称：挡的是「覆盖别人的内容」，不是「重建被删掉的文件」。

    此刻磁盘上没有任何内容会因为这次写入而消失，而内存里那份是用户真实的工作。
    """
    put = client.put("/api/autosave/d1", json=PD).get_json()
    (tmp_path / documents.AUTOSAVE_DIRNAME / "d1.json").unlink()
    r = client.put(f"/api/autosave/d1?base_revision={put['revision']}", json=PD)
    assert r.status_code == 200


def test_base_revision_wins_over_base_when_both_are_sent(client, tmp_path):
    """两个基线同时带来时以修订号为准：它强，且两条判据不该各判各的。"""
    put = client.put("/api/autosave/d1", json=PD).get_json()
    slot = tmp_path / documents.AUTOSAVE_DIRNAME / "d1.json"
    # 磁盘上被外部改成 updatedAt 更小的一份：`base` 放行，`base_revision` 挡下
    slot.write_text(json.dumps({**PD, "updatedAt": 0, "createdAt": 7}), encoding="utf-8")
    r = client.put(f"/api/autosave/d1?base=1&base_revision={put['revision']}", json=PD)
    assert r.status_code == 409
    assert r.get_json()["code"] == "external_change"


def test_stale_write_still_guards_clients_that_send_no_revision(client):
    """不发修订号的调用方（旧前端）仍然走 updatedAt 那条判据。"""
    client.put("/api/autosave/d1", json={**PD, "updatedAt": 500})
    r = client.put("/api/autosave/d1?base=100", json={**PD, "updatedAt": 200})
    assert r.status_code == 409
    assert r.get_json()["code"] == "stale_write"


def test_document_summary_reports_two_time_dimensions_and_none_when_unreadable(client, tmp_path):
    client.put("/api/autosave/d1", json={**PD, "updatedAt": 4242})
    slot = tmp_path / documents.AUTOSAVE_DIRNAME / "d1.json"
    summary = client.get("/api/autosave/d1/summary").get_json()
    assert summary["updatedAt"] == 4242  # 文档自报的编辑时刻
    assert summary["mtime"] >= 0 and summary["mtime"] != 4242  # 文件系统记的写入时刻
    assert (summary["schema"], summary["canvases"], summary["objects"]) == (3, 1, 0)

    # 读不出来 = 「磁盘上没有可比较的东西」，不是「各项为 0」
    slot.write_text("{ not json", encoding="utf-8")
    assert m.document_summary(slot) is None
    assert client.get("/api/autosave/d1/summary").status_code == 404


# ------------------- 版本检查点的画布身份（Prompt 03 / R-03） -----------------


def _version_doc(name, objects=()):
    return {
        "schema": 2,
        "name": name,
        "page": {"w": 10, "h": 10},
        "objects": list(objects),
        "guides": [],
    }


def test_version_records_canvas_identity_and_omits_it_when_absent(client):
    with_id = client.post(
        "/api/versions/dv",
        json={"doc": _version_doc("Fig 2"), "canvasId": "c2", "canvasName": "Fig 2"},
    ).get_json()["version"]
    assert (with_id["canvasId"], with_id["canvasName"]) == ("c2", "Fig 2")

    # 没给身份就**不填**：缺席的含义是「不知道来自哪张画布」，
    # 补一个默认值等于替它编一个身份出来
    without = client.post("/api/versions/dv", json={"doc": _version_doc("x")}).get_json()
    assert "canvasId" not in without["version"]
    assert "canvasName" not in without["version"]

    listed = client.get("/api/versions/dv").get_json()["versions"]
    assert [v.get("canvasId") for v in listed] == ["c2", None]


def test_auto_checkpoint_dedup_is_per_canvas(client):
    """内容相同但来自另一张画布，不是「与最近一版相同」。

    复制一张画布之后两张内容逐字节相同：只比 doc 的话，第二张画布的检查点
    会被判成重复而跳过，于是它在时间线上一个检查点都没有。
    """
    doc = _version_doc("Fig 1", [{"id": "t1", "type": "text"}])
    first = client.post(
        "/api/versions/dv", json={"doc": doc, "auto": True, "canvasId": "c1"}
    ).get_json()
    assert not first.get("skipped")

    same_canvas = client.post(
        "/api/versions/dv", json={"doc": doc, "auto": True, "canvasId": "c1"}
    ).get_json()
    assert same_canvas["skipped"] is True

    other_canvas = client.post(
        "/api/versions/dv", json={"doc": doc, "auto": True, "canvasId": "c2"}
    ).get_json()
    assert not other_canvas.get("skipped")
    assert other_canvas["version"]["canvasId"] == "c2"


# ------------------- 评审 P1/P2（PR #201）：判据与写入之间的缝 -------------


#: 目录 fsync 这一步在 **Windows 上根本不存在**：`os.open(目录, O_RDONLY)` 直接
#: 报错，`_fsync_dir` 当场返回。下面两条注入的都是「目录 fd 的 fsync 失败 /
#: 不被支持」，在那里**一条都执行不到**——不标出来的话正向那条会红
#: （DID NOT RAISE），反向那条会**恒真地绿**，而绿得毫无内容比红更坏。
#: Windows 上真正该被钉住的是「打不开目录就跳过」，那条单独在下面量。
posix_dir_fsync = pytest.mark.skipif(
    os.name == "nt", reason="Windows 打不开目录 fd，没有目录 fsync 这一步"
)


@posix_dir_fsync
def test_directory_fsync_failure_is_not_swallowed(tmp_path, monkeypatch):
    """目录项落不了盘要**响亮地失败**。

    以前这里连同 Windows「打不开目录」一起 `pass` 掉了：调用方于是收到一个
    成功，而前端拿到成功就会把本机兜底副本删掉——用户手上从此只剩这一份
    可能撑不过掉电的文件。ADR 0023 与 `src/tavotto/AGENTS.md` 写的是
    「失败清 tmp + 抛 AtomicWriteError」。
    """
    import errno

    real_fsync = os.fsync
    target = tmp_path / "doc.json"

    def boom(fd):
        # 只让**目录** fd 的 fsync 失败：文件那一步照常，否则测的就成了另一件事
        if os.fstat(fd).st_mode & stat.S_IFDIR:
            raise OSError(errno.EIO, "模拟目录项落盘时的 I/O 错误")
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", boom)
    with pytest.raises(atomicio.AtomicWriteError) as exc:
        atomicio.write_json(target, {"a": 1})
    assert exc.value.code == "dir_fsync_failed"


@posix_dir_fsync
def test_directory_fsync_unsupported_is_still_ignored(tmp_path, monkeypatch):
    """「这个文件系统没有目录 fsync 这一步」不是失败。

    部分网络盘 / 旧 FAT 家族对目录 fd 直接回 EINVAL。把它也当成 I/O 错误的话，
    那些机器上**每一次保存都会报错**——判据比它要守的东西宽了。
    """
    import errno

    real_fsync = os.fsync
    target = tmp_path / "doc.json"

    def unsupported(fd):
        if os.fstat(fd).st_mode & stat.S_IFDIR:
            raise OSError(errno.EINVAL, "该文件系统不支持目录 fsync")
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", unsupported)
    atomicio.write_json(target, {"a": 1})  # 不抛
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1}


def test_a_directory_that_cannot_be_opened_is_not_a_failure(tmp_path, monkeypatch):
    """**打不开目录 fd ≠ 落盘失败**，两个平台都要成立。

    Windows 上这是常态（`os.open(目录)` 直接报错），上面那两条在那里一条都跑
    不到；这一条是它们在 Windows 上唯一的替身，所以它不许带平台标记。
    """
    real_open = os.open
    target = tmp_path / "doc.json"

    def refuse(path, flags, *args, **kwargs):
        if Path(path).is_dir():
            raise OSError(13, "这个平台不让打开目录 fd")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", refuse)
    atomicio.write_json(target, {"a": 1})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1}


def test_autosave_get_does_not_hand_out_an_open_file_handle(client):
    """自动保存的 GET **不许把文件句柄交出去**。

    `send_file` 的响应是 direct passthrough：句柄要等响应被消费完才关。POSIX
    上换掉一个开着的文件完全合法，所以这条只在别人电脑上现形——Windows 的
    `os.replace` 撞见一个还开着的目标就是 `[WinError 5] Access is denied`，
    用户读过一次这份自动保存之后，**下一次保存写不进去**。

    同一类问题仓库里早有一份处方（`_publish_render_cache` 的退让重试 +
    `tests/test_windows_regressions.py`），但那条处方只适合渲染缓存：同键的
    字节逐字节相同，退让是安全的。用户文档只有带基线且逐次复核才可重试，读侧仍要及时关句柄。

    判据直接看**原始响应**（经过测试客户端一层包装之后这一维就看不见了）：
    这是「测那段逻辑本身」而不是假装在 Windows 上跑。
    """
    client.put("/api/autosave/dw", json=PD)
    with m.app.test_request_context():
        resp = m.api_autosave_get("dw")
    assert resp.status_code == 200
    assert not resp.direct_passthrough


def test_the_revision_header_describes_the_bytes_it_just_served(client, monkeypatch):
    """`X-Tavotto-Revision` 是**前端下一次写入的基线**，它必须描述 body 里这一份。

    端点读一次文件、再单独读第二遍去算 hash 的话，两次读之间被别人改过时
    header 描述的是**另一份内容**——前端拿着它去写，外部修改检测会放行一次
    真正的覆盖。判据把那道缝撑开：第一次读完之后当场改掉磁盘上那份。
    """
    client.put("/api/autosave/dh", json=PD)
    target = m._autosave_path("dh")
    real_read = Path.read_bytes
    raced = {"done": False}

    def racing(self):
        data = real_read(self)
        if self == target and not raced["done"]:
            raced["done"] = True
            atomicio.write_json(target, {**PD, "updatedAt": 999})
        return data

    monkeypatch.setattr(Path, "read_bytes", racing)
    resp = client.get("/api/autosave/dh")
    assert raced["done"], "判据没撑开那道缝：端点根本没读这个文件"
    assert resp.headers["X-Tavotto-Revision"] == atomicio.revision_of(resp.data)


def _race_creates(target, monkeypatch, save):
    """第一个请求读完「不存在」时暂停，等第二个请求确实来取锁后再继续。"""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    first_checked, second_arrived = threading.Event(), threading.Event()
    real_revision = atomicio.existing_revision
    real_lock = m._document_lock
    reads = []

    def observe_lock(path):
        if path == target and first_checked.is_set():
            second_arrived.set()
        return real_lock(path)

    def pause_after_read(path):
        value = real_revision(path)
        if path == target:
            assert m.engine_doclock.holds_lock() and real_lock(path).locked()
            reads.append(value)
            if len(reads) == 1:
                first_checked.set()
                assert second_arrived.wait(10)
        return value

    monkeypatch.setattr(m, "_document_lock", observe_lock)
    monkeypatch.setattr(atomicio, "existing_revision", pause_after_read)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(save, 1)
        assert first_checked.wait(10)
        second = pool.submit(save, 2)
        winner, refused = first.result(15), second.result(15)
    assert (winner.status_code, refused.status_code) == (200, 409)
    assert refused.get_json()["code"] == "external_change"
    assert reads == [None, winner.get_json()["revision"]]
    assert real_revision(target) == reads[1]
    assert json.loads(target.read_bytes())["updatedAt"] == 1


def test_two_concurrent_creates_cannot_both_win(client, monkeypatch):
    def save(tick):
        return client.put("/api/autosave/race?base_revision=absent", json={**PD, "updatedAt": tick})

    _race_creates(m._autosave_path("race"), monkeypatch, save)


def test_write_receipt_and_metadata_share_the_same_document_lock(client, monkeypatch):
    target = m._autosave_path("held")
    lock = m._document_lock(target)
    write = atomicio.write_json
    commit = m._commit_autosave_metadata
    seen = []

    def spy(path, *args, **kwargs):
        result = write(path, *args, **kwargs)
        if path == target:
            assert m.engine_doclock.holds_lock() and lock.locked()
            seen.append(("write", result))
        return result

    def record(doc_id, revision, **kwargs):
        assert doc_id == "held" and m.engine_doclock.holds_lock() and lock.locked()
        seen.append(("metadata", revision))
        return commit(doc_id, revision, **kwargs)

    monkeypatch.setattr(atomicio, "write_json", spy)
    monkeypatch.setattr(m, "_commit_autosave_metadata", record)
    response = client.put("/api/autosave/held", json=PD)
    assert response.status_code == 200
    revision = response.get_json()["revision"]
    assert seen == [("write", revision), ("metadata", revision)]
    assert revision == atomicio.existing_revision(target)


# ------------------------- 严格同源：schema 版本 -----------------------------


def test_frontend_and_backend_agree_on_the_current_schema():
    """`documents.SCHEMA_CURRENT` ↔ `web/src/types/document.ts` 的同名常量。

    两侧对「当前 schema 是几」意见不一时，后端会拒绝前端刚写出来的文档，
    或者前端会默默打开一份自己读不懂的。看护放在这里而不是靠人记得。
    """
    import re

    src = Path(__file__).resolve().parents[1] / "web" / "src" / "types" / "document.ts"
    match = re.search(r"export const SCHEMA_CURRENT = (\d+)", src.read_text(encoding="utf-8"))
    assert match, "web/src/types/document.ts 里找不到 SCHEMA_CURRENT"
    assert int(match.group(1)) == documents.SCHEMA_CURRENT


# ------------------- 「另存为」的外部修改检测（issue #222 §1） ----------------
#
# 改造前 `POST /api/layouts/<name>` 只有 `validate_document` + 原子写：两个窗口
# 对同名画布各「另存为」一次，后写的整份盖掉先写的，**而两边都收到 200**。
# 自动保存那条路早就有 `base_revision` 判据——缺的不是判据，是**把这条路接上
# 那一份判据**（单一权威：这个仓库里"会不会盖掉别人的内容"只能有一个答案）。


def _save_as(client, name, doc=None, **params):
    qs = "&".join(f"{k}={v}" for k, v in params.items())
    return client.post(f"/api/layouts/{name}{'?' + qs if qs else ''}", json=doc or PD)


def test_save_as_exposes_the_revision_of_the_bytes_it_served(client, tmp_path):
    """另存为要能带基线，前提是读的时候拿得到基线。

    顺带钉住第二件事：这条 GET 以前是 `send_file`，句柄留在响应里——Windows 上
    下一次 `os.replace` 撞见它就是 `[WinError 5]`（同一条缺陷在自动保存那条路
    上修过一次，这里是它的第二个消费点）。
    """
    assert _save_as(client, "fig_a").status_code == 200
    with m.app.test_request_context():
        resp = m.api_layout_get("fig_a")
    assert resp.status_code == 200
    assert not resp.direct_passthrough, "另存为的读取把文件句柄交出去了"
    assert resp.headers["X-Tavotto-Revision"] == atomicio.revision_of(resp.get_data())


def test_save_as_without_a_baseline_still_writes(client, tmp_path):
    """不带 `base_revision` 的调用方（旧前端、`scripts/ci/upgrade_acceptance.py`）
    照旧放行——判据是**新增一条出口**，不是把这条路关掉。"""
    assert _save_as(client, "fig_b").status_code == 200
    assert _save_as(client, "fig_b", doc={**PD, "updatedAt": 2}).status_code == 200
    assert (tmp_path / "fig_b.json").is_file()


def test_save_as_absent_sentinel_blocks_overwriting_a_file_i_never_read(client, tmp_path):
    """`absent` = 「我读过，那时磁盘上没有这份文件」。磁盘上有 = 那份内容不是
    我的，整份 POST 就是把它删掉——两个窗口同时另存为同名画布的正是这一档。"""
    assert _save_as(client, "fig_c", doc={**PD, "updatedAt": 1}).status_code == 200
    mine = (tmp_path / "fig_c.json").read_bytes()

    r = _save_as(client, "fig_c", doc={**PD, "updatedAt": 2}, base_revision=m.REVISION_ABSENT)
    assert r.status_code == 409
    body = r.get_json()
    assert body["code"] == "external_change"
    assert body["revision"] == atomicio.revision_of(mine)
    assert body["summary"]["updatedAt"] == 1, "冲突里要说清磁盘上那份是什么"
    assert (tmp_path / "fig_c.json").read_bytes() == mine, "被拒的那次写还是动了磁盘"


def test_save_as_with_the_current_revision_passes_and_advances(client, tmp_path):
    """拿 409 里回的 hash 当基线再来一次 = ADR 0024 §3c 的「明确覆盖」。"""
    assert _save_as(client, "fig_d", doc={**PD, "updatedAt": 1}).status_code == 200
    current = client.get("/api/layouts/fig_d").headers["X-Tavotto-Revision"]

    r = _save_as(client, "fig_d", doc={**PD, "updatedAt": 2}, base_revision=current)
    assert r.status_code == 200
    assert r.get_json()["revision"] != current, "写完没有交回新的基线"
    assert (
        r.get_json()["revision"] == client.get("/api/layouts/fig_d").headers["X-Tavotto-Revision"]
    )


def test_save_as_reuses_the_one_conflict_predicate(client, monkeypatch, tmp_path):
    """**单一权威**：另存为不许有第二份「会不会盖掉别人」的判据。

    黑盒看不见这一维——一份抄过去的判据在今天的用例上表现完全一样，而它会在
    下一次只有一侧被改的时候分叉（`absent` 哨兵当初就是补的那种漏）。
    """
    seen: list[tuple] = []
    real = m._revision_conflict

    def spy(base_revision, current):
        seen.append((base_revision, current))
        return real(base_revision, current)

    monkeypatch.setattr(m, "_revision_conflict", spy)
    _save_as(client, "fig_e", base_revision="deadbeef")
    assert seen, "另存为没有走 `_revision_conflict`（多半是自己又写了一份判据）"


def test_two_concurrent_save_as_cannot_both_win(client, monkeypatch, tmp_path):
    """issue #222 §1 的原场景：两个窗口对同名画布各「另存为」一次。"""

    def save(tick):
        return _save_as(
            client, "race", doc={**PD, "updatedAt": tick}, base_revision=m.REVISION_ABSENT
        )

    _race_creates(tmp_path / "race.json", monkeypatch, save)


# ------------------- 读侧的非有限数闸（issue #222 §2） ------------------------
#
# 写侧 `atomicio.dumps_json(allow_nan=False)` 早就挡住了 NaN / Infinity，读侧
# 却是裸 `json.loads` + `send_file`：外部工具写进来的那份**后端读得动、浏览器
# `JSON.parse` 读不动**。这是「共享判据修一处不算修完」的形状，所以消费点要
# 点名点全：命名画布文件的 GET / 自动保存的 GET / 版本时间线 / 项目包里的
# layout.json，外加两处**有意**只当"读不出来"处理的（见各自的用例）。

NAN_DOC = '{"schema": 3, "project": {"id": "p", "name": "n"}, "canvases": [{"id": "c1", "objects": [{"x": NaN}]}]}'  # noqa: E501


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
def test_loads_document_rejects_every_non_finite_literal(literal):
    """三个字面量都不是 JSON。只挡 NaN 的判据会从另外两个漏过去。"""
    with pytest.raises(documents.DocumentError) as e:
        documents.loads_document('{"w": %s}' % literal)
    assert e.value.code == "non_finite_on_disk"


def test_loads_document_still_reads_ordinary_documents():
    """判据不能顺手把好文档也挡了（恒假的闸和恒真的闸一样坏）。"""
    assert documents.loads_document(json.dumps(PD)) == PD


def test_layout_get_refuses_to_hand_out_a_document_the_browser_cannot_parse(client, tmp_path):
    (tmp_path / "poisoned.json").write_text(NAN_DOC, encoding="utf-8")
    r = client.get("/api/layouts/poisoned")
    assert r.status_code == 400
    assert r.get_json()["code"] == "non_finite_on_disk"


def test_autosave_get_refuses_to_hand_out_a_poisoned_slot(client, tmp_path):
    slot = tmp_path / documents.AUTOSAVE_DIRNAME / "np.json"
    slot.parent.mkdir(parents=True, exist_ok=True)
    slot.write_text(NAN_DOC, encoding="utf-8")
    r = client.get("/api/autosave/np")
    assert r.status_code == 400
    assert r.get_json()["code"] == "non_finite_on_disk"


def test_a_poisoned_timeline_is_not_silently_reported_as_no_versions(client, tmp_path):
    """**这一处不许吞，也不许毁。** 磁盘上写着 `NaN` 的旧时间线读不出来：

    * 列表不能把它显示成"没有版本"而不吭声——响应带 `legacy_unreadable`，告诉前端旧历史还在；
    * 下一次创建检查点**不能**在这个空列表上整份写回把它盖掉（原来靠 400 拦；ADR 0140 §五
      之后写入不再碰旧文件：新历史开在新存储里，旧文件逐字节原样）。
    """
    poisoned = tmp_path / documents.VERSIONS_DIRNAME / "dv.json"
    poisoned.parent.mkdir(parents=True, exist_ok=True)
    poisoned.write_text('{"versions": [{"id": "v1-1", "doc": {"x": NaN}}]}', encoding="utf-8")
    before = poisoned.read_bytes()

    listed = client.get("/api/versions/dv")
    assert listed.status_code == 200
    assert listed.get_json()["versions"] == []
    assert listed.get_json()["legacy_unreadable"] == {"name": "dv.json", "size": len(before)}
    r = client.post("/api/versions/dv", json={"doc": PD})
    assert r.status_code == 200, r.get_json()
    assert poisoned.read_bytes() == before, "创建把旧时间线整份盖掉了"
    assert len(client.get("/api/versions/dv").get_json()["versions"]) == 1


def test_package_open_rejects_a_layout_the_browser_cannot_parse(client, tmp_path):
    """项目包里的 layout.json 是**第二个**会被原样交回浏览器的文档读取点：
    这个端点把 doc 直接 `jsonify` 回去，NaN 在那一步又被写回响应里。"""
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("layout.json", NAN_DOC)
        z.writestr("package_manifest.json", '{"assets": []}')
    r = client.post(
        "/api/package/open",
        data={"package": (io.BytesIO(buf.getvalue()), "p.tavopkg")},
        content_type="multipart/form-data",
    )
    assert r.status_code == 400
    assert r.get_json()["code"] == "package_invalid"
    assert "NaN" in r.get_json()["error"], "报了个不带原因的失败，用户无从下手"


def test_the_two_deliberately_permissive_readers_stay_permissive(client, tmp_path):
    """点名剩下的两个读取点，说清它们**有意**只把 NaN 当"读不出来"。

    * `document_summary` 的契约就是"读不出来 → None"，而它的两个调用方都不能
      抛（一个是 409 冲突响应的一部分，一个是 `/summary` 的 404）；
    * `_autosave_newer_than` 是给不发修订号的旧前端兜底的，它的既定纪律是
      「不能因为一个坏掉的旧槽位把用户锁死」——放行的结果正是拿一份好内容
      换掉那个坏文件。

    原因由 `GET /api/autosave/<id>` 那条路说清（上面两条用例）。
    """
    slot = tmp_path / documents.AUTOSAVE_DIRNAME / "perm.json"
    slot.parent.mkdir(parents=True, exist_ok=True)
    slot.write_text(NAN_DOC, encoding="utf-8")

    assert m.document_summary(slot) is None
    assert client.get("/api/autosave/perm/summary").status_code == 404
    # 带 base（不带 base_revision）的写入照常放行，坏文件被换掉
    assert client.put("/api/autosave/perm?base=1", json=PD).status_code == 200
    assert documents.loads_document(slot.read_bytes()) == PD


# ------------------- 自动保存槽位的磁盘上限（issue #221 §2） ------------------
#
# `layouts/_autosave/` 的删除路径只有 `DELETE /api/autosave/<id>` 与教程重置
# 两条：前端每次落盘会把被 `tavotto.docIndex`（12 条）挤出去的槽位 DELETE 掉，
# 但那条路只在"同一个浏览器 profile 的索引还在"时有效。清过站点数据 / 换浏览器 /
# 换机器共用数据目录 / 那次 DELETE 失败，槽位就成了没人认领的孤儿，而**没有
# 任何一条路会回收它们**。


def _slot_names(tmp_path):
    d = tmp_path / documents.AUTOSAVE_DIRNAME
    return sorted(p.name for p in d.glob("*.json")) if d.is_dir() else []


def test_autosave_slots_are_capped_by_count_oldest_first(client, tmp_path, monkeypatch):
    monkeypatch.setattr(m, "AUTOSAVE_KEEP_SLOTS", 3)
    for i in range(6):
        assert client.put(f"/api/autosave/d{i}", json=PD).status_code == 200
        os.utime(tmp_path / documents.AUTOSAVE_DIRNAME / f"d{i}.json", ns=(0, (i + 1) * 10**9))
    client.put("/api/autosave/d5", json=PD)  # 触发一次清理（d5 的 mtime 回到现在）
    kept = _slot_names(tmp_path)
    assert len(kept) == 3, f"条数上限没生效：{kept}"
    assert "d5.json" in kept and "d0.json" not in kept, f"删的不是最旧的那几个：{kept}"


def test_autosave_slots_are_capped_by_bytes(client, tmp_path, monkeypatch):
    """两条上限谁先咬到算谁的：条数够用、字节超了也要裁。"""
    monkeypatch.setattr(m, "AUTOSAVE_KEEP_SLOTS", 100)
    monkeypatch.setattr(m, "AUTOSAVE_MIN_SLOTS", 0)  # 保底另有一条用例，这里量的是字节这一档
    for i in range(5):
        client.put(f"/api/autosave/b{i}", json=PD)
        os.utime(tmp_path / documents.AUTOSAVE_DIRNAME / f"b{i}.json", ns=(0, (i + 1) * 10**9))
    one = (tmp_path / documents.AUTOSAVE_DIRNAME / "b0.json").stat().st_size
    monkeypatch.setattr(m, "AUTOSAVE_KEEP_BYTES", one * 3 + 1)
    client.put("/api/autosave/b4", json=PD)
    kept = _slot_names(tmp_path)
    assert len(kept) == 3, f"字节上限没生效（条数上限是 100）：{kept}"
    assert "b4.json" in kept and "b0.json" not in kept


def test_the_slot_just_written_is_never_pruned(client, tmp_path, monkeypatch):
    """上限压到 0 也不能删掉这次刚写的那一份——它是用户此刻正在编辑的内容，
    而这个清理的整个存在理由是回收**没人认领**的旧槽位。"""
    monkeypatch.setattr(m, "AUTOSAVE_KEEP_SLOTS", 0)
    client.put("/api/autosave/keepme", json=PD)
    client.put("/api/autosave/other", json=PD)
    assert client.put("/api/autosave/keepme", json=PD).status_code == 200
    assert _slot_names(tmp_path) == ["keepme.json"]


def test_pruning_skips_a_slot_rewritten_since_the_scan(client, tmp_path, monkeypatch):
    """扫描到删除之间那道缝：并发保存写过的槽位不能被这条清理路径删掉。

    黑盒看不见这一维（串行跑的话那道缝根本不存在），所以在**取锁那一刻**
    重写受害者——那正是并发保存会做的事。
    """
    client.put("/api/autosave/old", json=PD)
    client.put("/api/autosave/new", json=PD)
    victim = tmp_path / documents.AUTOSAVE_DIRNAME / "old.json"
    os.utime(victim, ns=(0, 10**9))
    monkeypatch.setattr(m, "AUTOSAVE_KEEP_SLOTS", 1)  # 摆好状态之后才收紧上限

    from contextlib import contextmanager

    real_lock = m._document_lock

    @contextmanager
    def racing(path):
        if path == victim:
            atomicio.write_json(victim, {**PD, "updatedAt": 99})
        with real_lock(path):
            yield

    monkeypatch.setattr(m, "_document_lock", racing)
    assert m._prune_autosave_slots(tmp_path / documents.AUTOSAVE_DIRNAME / "new.json") == []
    assert victim.is_file(), "清理删掉了一份刚刚被写过的槽位"


def test_orphan_tmps_of_a_killed_writer_are_reaped_on_the_next_autosave(
    client, tmp_path, monkeypatch
):
    """进程被杀在 `os.replace` 之前留下的 `<doc>.json.<pid>.<n>.tmp`（QA 2026-09-24 SCI-05-B2）。

    它们不以 `.json` 结尾，槽位上限永远数不到——以前没有任何一条路会删它们。
    回收判据是**年龄 + pid 已死**：一小时之内的一律不碰（正在写的那份活不了这么久），
    pid 还活着的留到一天之后（pid 会被复用）；不是 `_next_tmp` 形状的 `.tmp` 不归我们管。

    pid 死活换成确定的桩：用例量的是回收判据，不是操作系统（`_pid_alive` 另有一条）。
    """
    import time

    d = tmp_path / documents.AUTOSAVE_DIRNAME
    assert client.put("/api/autosave/d1", json=PD).status_code == 200
    dead, alive = 999_991, 999_992
    monkeypatch.setattr(atomicio, "_pid_alive", lambda pid: pid != dead)
    now = time.time()
    hour = 3600
    plan = {
        f"d1.json.{dead}.1.tmp": (2 * hour, True),  # 死进程、够老 → 回收
        f"d1.json.{dead}.2.tmp": (60, False),  # 死进程但刚写 → 不碰
        f"d1.json.{alive}.3.tmp": (2 * hour, False),  # 活进程、一天之内 → 不碰
        f"d1.json.{alive}.4.tmp": (25 * hour, True),  # 活进程但过了一天 → 回收
        "notes.tmp": (48 * hour, False),  # 不是 atomicio 起的名字 → 不碰
    }
    for name, (age, _gone) in plan.items():
        (d / name).write_bytes(b'{"half')
        os.utime(d / name, (now - age, now - age))

    assert client.put("/api/autosave/d1", json=PD).status_code == 200
    left = {p.name for p in d.iterdir()}
    for name, (_age, gone) in plan.items():
        assert (name not in left) is gone, (name, sorted(left))
    assert "d1.json" in left
    assert client.get("/api/autosave/d1").get_json() == PD


@pytest.mark.skipif(os.name == "nt", reason="Windows 上量不了 pid 存活（回 None，只按年龄）")
def test_pid_alive_tells_a_finished_process_from_this_one():
    import subprocess
    import sys

    proc = subprocess.run(
        [sys.executable, "-c", "import os; print(os.getpid())"],
        capture_output=True,
        encoding="utf-8",
    )
    assert atomicio._pid_alive(os.getpid()) is True
    assert atomicio._pid_alive(int(proc.stdout)) is False


def test_the_byte_cap_never_cuts_autosave_below_the_slot_floor(client, tmp_path, monkeypatch):
    """字节上限**不许**把槽位数压到保底之下。

    自动保存槽位不是缓存，是没另存过的文档的**主副本**（写盘成功之后前端就把
    localStorage 那份删了）。而字节上限按大小算：一份 10 MB 的文档下 64 MB 只够
    6 个槽——比前端索引里还认领着的 12 个还少，用户点开「最近文档」就是 404。
    一个会删掉用户唯一一份副本的上限，比一个不设上限的目录坏得多。
    """
    monkeypatch.setattr(m, "AUTOSAVE_MIN_SLOTS", 3)
    monkeypatch.setattr(m, "AUTOSAVE_KEEP_BYTES", 1)  # 字节上限压到极限
    for i in range(5):
        client.put(f"/api/autosave/f{i}", json=PD)
        os.utime(tmp_path / documents.AUTOSAVE_DIRNAME / f"f{i}.json", ns=(0, (i + 1) * 10**9))
    client.put("/api/autosave/f4", json=PD)
    kept = _slot_names(tmp_path)
    assert len(kept) == 3, f"字节上限吃掉了保底槽位：{kept}"


def test_no_response_ever_carries_a_bare_infinity(client, tmp_path):
    """**第三个边界：响应。**

    读侧闸挡的是磁盘上写着 `NaN` 字面量那一档。另一条来路是磁盘上写着合法的
    `1e400`：Python 读成 `inf`，而版本时间线那条 GET 交给浏览器的不是磁盘上
    那份字节，是**后端重新序列化出来的响应**——Flask 默认 `allow_nan=True`，
    实测 `jsonify({"x": float("inf")})` 回 `{"x":Infinity}`，浏览器
    `JSON.parse` 当场拒收。

    判据的主语因此是**响应体**，不是磁盘上那份：拿浏览器那一侧的解析规则去读
    它，读得动才算数。
    """
    poisoned = tmp_path / documents.VERSIONS_DIRNAME / "dinf.json"
    poisoned.parent.mkdir(parents=True, exist_ok=True)
    poisoned.write_text('{"versions": [{"id": "v1-1", "doc": {"x": 1e400}}]}', encoding="utf-8")

    r = client.get("/api/versions/dinf/v1-1")
    assert r.status_code == 500, "非有限数悄悄地被发出去了"
    documents.loads_document(r.get_data())  # 浏览器那一侧必须解析得动这份错误响应


def test_layout_listing_skips_entries_that_cannot_be_stat_ed(client, tmp_path, monkeypatch):
    """一条坏条目（断开的符号链接 / glob 之后被删掉）只跳过它自己，列表照常 200。"""
    assert client.post("/api/layouts/好的", json={"schema": 2}).status_code == 200
    try:
        (tmp_path / "断链.json").symlink_to(tmp_path / "不存在.json")
    except OSError:
        pytest.skip("no symlink privilege")
    (tmp_path / "消失.json").write_text('{"schema": 2}', encoding="utf-8")
    real_stat = Path.stat

    def vanishing_stat(self, *a, **kw):
        if self.name == "消失.json":
            raise FileNotFoundError(self)
        return real_stat(self, *a, **kw)

    monkeypatch.setattr(Path, "stat", vanishing_stat)
    resp = client.get("/api/layouts")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["layouts"] == ["好的"]
    assert set(body["modified"]) == {"好的"}


@pytest.mark.parametrize("kind", ["autosave", "save_as"])
@pytest.mark.parametrize("change", ["replace", "in_place", "delete"])
def test_external_change_after_final_check_survives(kind, change, client, tmp_path, monkeypatch):
    """外部程序不持文档锁，在最后一次内容检查后、系统发布前动手。"""
    slot = kind == "autosave"
    target = m._autosave_path("late") if slot else tmp_path / "late.json"

    def save(revision, tick):
        doc = {**PD, "updatedAt": tick}
        if slot:
            return client.put(f"/api/autosave/late?base_revision={revision}", json=doc)
        return _save_as(client, "late", doc=doc, base_revision=revision)

    initial = save(m.REVISION_ABSENT, 1).get_json()["revision"]
    external = atomicio.dumps_json({**PD, "updatedAt": 77})
    expected = atomicio.revision_of(external) if change != "delete" else None
    original = atomicio.ExpectedRevision.check
    changed = []

    def intervene(self, path):
        original(self, path)
        if path == target and not changed:
            assert self.value == initial and m.engine_doclock.holds_lock()
            if change == "replace":
                src = tmp_path / "another-editor"
                src.write_bytes(external)
                os.replace(src, target)
            elif change == "in_place":
                target.write_bytes(external)
            else:
                target.unlink()
            changed.append(atomicio.existing_revision(target))

    with monkeypatch.context() as patch:
        patch.setattr(atomicio.ExpectedRevision, "check", intervene)
        reply = save(initial, 2)
    assert changed == [expected]
    assert (reply.status_code, atomicio.existing_revision(target)) == (409, expected)
    assert reply.get_json()["code"] == "external_change"
    assert reply.get_json()["revision"] == expected
    if expected is not None:
        assert target.read_bytes() == external
        assert reply.get_json()["summary"]["revision"] == expected
    assert not list(target.parent.glob("*.bak"))
    assert not list(target.parent.glob("*.tmp"))
    accepted = save(expected or m.REVISION_ABSENT, 3)
    assert accepted.status_code == 200
    assert atomicio.existing_revision(target) == accepted.get_json()["revision"]
    assert json.loads(target.read_bytes())["updatedAt"] == 3


@pytest.mark.parametrize("phase", ["after_publish", "before_restore", "restore_busy", "read_error"])
def test_second_conflict_retains_displaced_bytes_without_replay(phase, client, monkeypatch):
    first = client.put("/api/autosave/three", json=PD).get_json()["revision"]
    target = m._autosave_path("three")
    before, later = [atomicio.dumps_json({**PD, "updatedAt": i}) for i in (77, 88)]
    staged = []
    exchange, existing = atomicio._exchange_document, atomicio.existing_revision
    calls, waits = [], []

    def intervene(src, path):
        assert path == target and m.engine_doclock.holds_lock()
        calls.append(True)
        if len(calls) == 1:
            staged.append(src.read_bytes())
            assert json.loads(staged[0])["updatedAt"] == 2
            target.write_bytes(before)
            retained = exchange(src, path)
            assert retained.read_bytes() == before
            if phase == "after_publish":
                target.write_bytes(later)
            return retained
        if phase == "restore_busy":
            error = PermissionError("controlled")
            error.winerror = 32
            raise error
        assert phase == "before_restore"
        target.write_bytes(later)
        return exchange(src, path)

    def read(path):
        if phase == "read_error" and path != target and calls:
            raise PermissionError("controlled")
        return existing(path)

    monkeypatch.setattr(atomicio, "existing_revision", read)
    monkeypatch.setattr(atomicio, "_exchange_document", intervene)
    monkeypatch.setattr(atomicio.time, "sleep", waits.append)
    response = client.put(f"/api/autosave/three?base_revision={first}", json={**PD, "updatedAt": 2})
    assert (response.status_code, response.get_json()["code"]) == (
        409,
        "document_recovery_required",
    )
    assert str(target.parent) not in response.get_data(as_text=True)
    assert len(calls) == (2 if phase in {"before_restore", "restore_busy"} else 1)
    assert waits == []
    files = list(target.parent.glob("recover-*.bak"))
    assert len(files) == 1 and not list(target.parent.glob("*.tmp"))
    assert atomicio.tmp_target(files[0].name) is None
    assert not atomicio.reap_orphan_tmps(target.parent, now=10**11)
    if phase == "after_publish":
        assert (target.read_bytes(), files[0].read_bytes()) == (later, before)
    elif phase == "before_restore":
        assert (target.read_bytes(), files[0].read_bytes()) == (before, later)
    else:
        assert target.read_bytes() == staged[0]
        assert files[0].read_bytes() == before


def test_checked_document_without_exchange_does_not_overwrite_the_baseline(tmp_path, monkeypatch):
    import errno

    target = tmp_path / "文档.json"
    target.write_bytes(b"first")
    expected = atomicio.ExpectedRevision(atomicio.revision_of(b"first"))

    def unavailable(_src, _dest):
        raise OSError(errno.ENOTSUP, "controlled")

    monkeypatch.setattr(atomicio, "_exchange_document", unavailable)
    with pytest.raises(atomicio.AtomicWriteError) as exc:
        atomicio.write_document_bytes(target, b"second", expected)
    assert exc.value.code == "replace_failed"
    assert target.read_bytes() == b"first"
    assert list(tmp_path.iterdir()) == [target]


def test_document_stat_failure_is_not_a_retryable_sharing_violation(client, monkeypatch):
    initial = client.put("/api/autosave/recheck", json=PD).get_json()["revision"]
    target = m._autosave_path("recheck")
    old = target.read_bytes()
    attempts, waits = [], []

    def unknown(path):
        attempts.append(path)
        error = PermissionError("controlled")
        error.winerror = 5
        raise error

    monkeypatch.setattr(atomicio, "_regular_document", unknown)
    monkeypatch.setattr(atomicio.time, "sleep", waits.append)
    reply = client.put(
        f"/api/autosave/recheck?base_revision={initial}", json={**PD, "updatedAt": 2}
    )
    assert (attempts, waits) == ([target], [])
    assert (reply.status_code, reply.get_json()["code"]) == (409, "revision_unreadable")
    assert target.read_bytes() == old
    assert not list(target.parent.glob("*.bak")) and not list(target.parent.glob("*.tmp"))
