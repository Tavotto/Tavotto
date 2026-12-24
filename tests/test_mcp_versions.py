"""版本时间线开放给宿主（ADR 0248 第 4 期）：`tavotto_versions`，经 MCP 真入口（`server.call_tool` / `tools/list`）。

判据的主语：

* **磁盘**：第一步（预览）之后排版文件与时间线一个字节没动；确认之后才换排版、才多一个「恢复前」节点；
* **回包的 `status` / `next` / `confirm_with`**：预览是 `needs_confirmation` + `next.action=ask_user`，`confirm_with` 照抄就能走第二步；
* **失败的 `next`**：预览之后排版变了 / 版本不存在 / 画布不在，各自指向可行的下一步；
* **越界**：项目在授权根之外、排版名越界一律拒；
* **存储**：存的版本落在桌面时间线同一个目录里，桌面的读法（`versionstore.read`）读得出来。

不起 worker、不探 5089；排版是手写的目录形态文件（清单里记着 docId，与桌面自动保存写下的一样）。
"""

# ruff: noqa: F811  — 夹具从别的测试模块导入后在用例形参里同名使用（pytest 的写法）
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "codex-plugin" / "mcp"))

from tavotto.engine import layoutdir, versionstore  # noqa: E402
from tavotto_mcp import bridge, server  # noqa: E402
from test_mcp_server import _body, _call, _clean_sessions, project  # noqa: E402, F401

DOC_ID = "d_mcpver01"


def _doc(n_panels: int) -> dict:
    return {
        "schema": 3,
        "project": {"id": "p_test0001", "name": "t"},
        "canvases": [
            {
                "id": "c_main0001",
                "name": "图版 1",
                "page": {"w": 120, "h": 80},
                "objects": [
                    {
                        "id": f"o_p{i}",
                        "type": "panel",
                        "x": 10.0,
                        "y": 10.0 + i,
                        "w": 30.0,
                        "h": 20.0,
                        "fileId": f"figures/f{i}.pdf",
                        "fileKind": "pdf",
                        "nativeW": 30,
                        "nativeH": 20,
                        "overrides": [],
                    }
                    for i in range(n_panels)
                ],
                "guides": [],
            }
        ],
        "activeCanvasId": "c_main0001",
        "createdAt": 0,
        "updatedAt": 0,
    }


@pytest.fixture
def layout_project(project):
    root = project.parent  # `project` 夹具返回 figures/，授权根是它的上一级
    store = root / "tavottofile"
    store.mkdir()
    layoutdir.write(store, "组图", _doc(1), doc_id=DOC_ID)
    return root


def _args(root, **kw):
    return {"project_path": str(root), "layout": "组图", **kw}


def _layout_bytes(root) -> bytes:
    return (root / "tavottofile" / "组图.tavotto" / "layout.json").read_bytes()


def _versions_files(root) -> list[tuple[str, bytes]]:
    d = root / "tavottofile" / "versions"
    return sorted((str(p.relative_to(d)), p.read_bytes()) for p in d.rglob("*") if p.is_file())


def test_the_tool_is_listed_with_a_short_description():
    t = {t["name"]: t for t in server._tools()}["tavotto_versions"]
    assert len(t["description"]) <= 250
    assert t["inputSchema"]["properties"]["mode"]["enum"] == ["save", "list", "restore"]
    assert set(t["inputSchema"]["required"]) == {"mode", "project_path", "layout"}


def test_save_then_list_reads_the_desktop_store(layout_project):
    res = _call("tavotto_versions", {"mode": "save", "name": "终稿前", **_args(layout_project)})
    assert not res.get("isError"), res
    saved = _body(res)["version"]
    node = versionstore.read(layout_project / "tavottofile" / "versions", DOC_ID, saved["id"])
    assert node["name"] == "终稿前" and node["named"] is True
    body = _body(_call("tavotto_versions", {"mode": "list", **_args(layout_project)}))
    assert [v["id"] for v in body["versions"]] == [saved["id"]]
    assert "/" not in json.dumps(body, ensure_ascii=False).replace("://", ""), "回包里不放绝对路径"


def test_restore_is_two_steps_and_the_first_one_writes_nothing(layout_project):
    a = _body(_call("tavotto_versions", {"mode": "save", "name": "A", **_args(layout_project)}))[
        "version"
    ]["id"]
    store = layout_project / "tavottofile"
    layoutdir.write(store, "组图", _doc(3), doc_id=DOC_ID)
    layout_before, files_before = _layout_bytes(layout_project), _versions_files(layout_project)

    first = _call("tavotto_versions", {"mode": "restore", "version_id": a, **_args(layout_project)})
    body = _body(first)
    assert body["status"] == "needs_confirmation" and body["executed"] is False
    assert body["next"]["action"] == "ask_user" and "恢复前" in body["next"]["question"]
    assert body["preview"]["change"]["objects"] == {"now": 3, "after": 1}
    assert _layout_bytes(layout_project) == layout_before
    assert _versions_files(layout_project) == files_before

    second = _call("tavotto_versions", {**body["confirm_with"], "mode": "restore"})
    assert not second.get("isError"), second
    out = _body(second)
    assert (out["undo"]["tool"], out["undo"]["args"]["mode"]) == ("tavotto_layout_annotate", "undo")
    assert _layout_bytes(layout_project) != layout_before
    doc = json.loads(_layout_bytes(layout_project))
    assert len(doc["canvases"][0]["objects"]) == 1
    assert out["before_restore"]["kind"] == "moment"

    undone = _call(
        "tavotto_layout_annotate_undo",
        {**_args(layout_project), **{"undo_token": out["undo_token"]}},
    )
    assert not undone.get("isError"), undone
    assert _layout_bytes(layout_project) == layout_before


def test_a_changed_layout_after_the_preview_is_refused_with_a_way_forward(layout_project):
    a = _body(_call("tavotto_versions", {"mode": "save", "name": "A", **_args(layout_project)}))[
        "version"
    ]["id"]
    layoutdir.write(layout_project / "tavottofile", "组图", _doc(2), doc_id=DOC_ID)
    confirm = _body(
        _call("tavotto_versions", {"mode": "restore", "version_id": a, **_args(layout_project)})
    )["confirm_with"]
    # 预览之后用户（桌面）又改了一次排版
    layoutdir.write(layout_project / "tavottofile", "组图", _doc(4), doc_id=DOC_ID)
    before = _layout_bytes(layout_project)
    res = _call("tavotto_versions", confirm)
    assert res["isError"] is True
    body = _body(res)
    assert body["code"] == "layout_changed"
    assert body["next"]["tool"] == "tavotto_versions" and body["next"]["args"]["mode"] == "restore"
    assert _layout_bytes(layout_project) == before


def test_a_tampered_digest_is_refused(layout_project):
    a = _body(_call("tavotto_versions", {"mode": "save", "name": "A", **_args(layout_project)}))[
        "version"
    ]["id"]
    layoutdir.write(layout_project / "tavottofile", "组图", _doc(2), doc_id=DOC_ID)
    confirm = _body(
        _call("tavotto_versions", {"mode": "restore", "version_id": a, **_args(layout_project)})
    )["confirm_with"]
    before = _layout_bytes(layout_project)
    res = _call("tavotto_versions", {**confirm, "echo_digest": "0" * 16})
    assert res["isError"] is True and _body(res)["code"] == "echo_mismatch"
    assert _body(res)["next"]["args"]["mode"] == "restore"
    res = _call("tavotto_versions", {**confirm, "echo_digest": None} | {"base_revision": ""})
    assert res["isError"] is True
    assert _layout_bytes(layout_project) == before


def test_unknown_version_points_at_list(layout_project):
    res = _call(
        "tavotto_versions", {"mode": "restore", "version_id": "v1-1", **_args(layout_project)}
    )
    body = _body(res)
    assert res["isError"] is True and body["code"] == "version_not_found"
    assert body["next"]["args"]["mode"] == "list"


def test_a_layout_the_desktop_never_saved_asks_the_user_to_open_it(project):
    root = project.parent
    store = root / "tavottofile"
    store.mkdir()
    layoutdir.write(store, "组图", _doc(1), doc_id=None)
    res = _call("tavotto_versions", {"mode": "save", "name": "x", **_args(root)})
    body = _body(res)
    assert res["isError"] is True and body["code"] == "version_timeline_missing"
    assert body["next"]["action"] == "ask_user"
    assert not (store / "versions").exists()


def test_paths_outside_the_authorized_roots_are_refused(layout_project, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    res = _call(
        "tavotto_versions", {"mode": "list", "project_path": str(outside), "layout": "组图"}
    )
    assert res["isError"] is True
    res = _call(
        "tavotto_versions",
        {"mode": "list", "project_path": str(layout_project), "layout": "../组图"},
    )
    assert res["isError"] is True
    assert _body(res)["code"] in ("layout_not_found", "layout_outside_project")


def test_bad_arguments_are_refused_before_touching_disk(layout_project):
    for args in (
        {"mode": "nope"},
        {"mode": "save"},  # 缺 name
        {"mode": "restore"},  # 缺 version_id
        {"mode": "list", "limit": 0},
        {"mode": "restore", "version_id": "v1-1", "explicit_confirm": "yes"},
    ):
        res = _call("tavotto_versions", {**args, **_args(layout_project)})
        assert res["isError"] is True, args
    assert not (layout_project / "tavottofile" / "versions").exists()


def test_the_tool_disappears_when_the_engine_cannot_serve_it(monkeypatch):
    monkeypatch.setattr(bridge, "versions_available", lambda: False)
    assert "tavotto_versions" not in {t["name"] for t in server._tools()}
    res = _call("tavotto_versions", {"mode": "list", "project_path": ".", "layout": "x"})
    assert res["isError"] is True and _body(res)["code"] == "versions_unavailable"
