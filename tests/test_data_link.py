"""项目关联外部数据文件夹（ADR 0178 修订 2026-12-10，`engine/datalink.py`）。

判据的主语：

* 「只读」量的是**关联文件夹的整棵树**（相对路径 / 字节 / mtime / 内容）在关联 → 列出 → 概览 → 出备选 → 缩略图 → 提交 → 断开
  这一整条链之前与之后逐项相等——不是只看某个函数有没有调 `open(..., "w")`；
* 「脚本写在项目里」量的是提交响应里的脚本 / 公共模块路径：在项目的 `tavotto_figures/`、不在关联文件夹里，脚本里的数据路径指回外部文件；
* 「越界挡住」量的是请求的**结局**：`..`、符号链接逃出关联文件夹、关联之外的绝对路径，一律 400 / `data_not_found`，响应里没有文件内容；
* 「失效不卡住」量的是状态与清单：关联文件夹没了 → `valid=false`，清单仍只有项目自己的数据、200，不报错。
"""

# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from tavotto.engine import datalink
from tests.test_ai_data_propose import (  # noqa: F401
    commit,
    needs_worker,
    project,
    propose,
    put,
    simple_rows,
    tree_state,
)

pytestmark = pytest.mark.skipif(os.name == "nt", reason="符号链接用例在 Windows 上要权限")


@pytest.fixture
def ext(tmp_path):
    """项目之外的数据文件夹（里面一份能画的 CSV、一份子目录里的 CSV）。"""
    d = tmp_path / "elsewhere" / "run1"
    put(d.parent, "run1/growth.csv", simple_rows())
    put(d.parent, "run1/sub/dose.csv", [["x", "y"], [1, 2], [2, 3], [3, 5]])
    return d


def link(client, path):
    return client.post("/api/ai/data-link", json={"path": str(path)})


def listing(client):
    r = client.get("/api/ai/data-files?formats=all")
    assert r.status_code == 200
    return r.get_json()


# =========================================================================== 关联与列出
def test_link_lists_external_files_under_the_mount_prefix_and_is_stored_in_the_project(
    project, ext
):
    m, client, figs, _ = project
    assert client.get("/api/ai/data-link").get_json() == {
        "linked": False,
        "valid": False,
        "name": None,
        "path": None,
    }
    r = link(client, ext)
    assert r.status_code == 200
    assert r.get_json() == {
        "linked": True,
        "valid": True,
        "name": "run1",
        "path": os.path.realpath(ext),
    }
    # 记录在项目自己的 tavottofile/ 里，不在关联文件夹里
    assert (figs / "tavottofile" / "data_link.json").is_file()
    assert not (ext / "tavottofile").exists()
    body = listing(client)
    assert body["link"]["valid"] is True
    assert [f["path"] for f in body["files"]] == ["@data/growth.csv", "@data/sub/dose.csv"]
    assert body["files"][0]["table"]["status"] == "ok"


def test_unlink_removes_only_the_record(project, ext):
    m, client, figs, _ = project
    link(client, ext)
    before = tree_state(ext)
    r = client.delete("/api/ai/data-link")
    assert r.get_json()["linked"] is False
    assert not (figs / "tavottofile" / "data_link.json").exists()
    assert tree_state(ext) == before
    assert listing(client)["files"] == []


def test_link_rejects_bad_requests(project, ext, tmp_path):
    m, client, figs, _ = project
    assert client.post("/api/ai/data-link", json={}).get_json()["code"] == "data_link_invalid"
    assert link(client, "relative/dir").get_json()["code"] == "data_link_invalid"
    assert link(client, tmp_path / "nope").get_json()["code"] == "data_link_not_found"
    f = ext / "growth.csv"
    assert link(client, f).get_json()["code"] == "data_link_not_found"  # 文件不是文件夹
    (figs / "inner").mkdir()
    assert link(client, figs.parent).get_json()["code"] == "data_link_overlaps_project"
    assert client.get("/api/ai/data-link").get_json()["linked"] is False


def test_link_to_the_project_itself_or_a_subfolder_is_not_an_error(project, ext):
    """#2859：选项目自己的目录 / 里面的子目录不是死胡同——数据本来就在项目里，等同「用项目自己的数据」，不报错、不写记录。"""
    m, client, figs, _ = project
    (figs / "inner").mkdir()
    (figs / "growth.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    for folder in (figs, figs / "inner"):
        resp = link(client, folder)
        assert resp.status_code == 200
        assert resp.get_json()["linked"] is False
    assert client.get("/api/ai/data-link").get_json()["linked"] is False
    assert [f["path"] for f in listing(client)["files"]] == ["growth.csv"]
    # 之前关联过外部文件夹：改选项目自己的目录 = 以项目自己的数据为准，断开外部那份
    assert link(client, ext).get_json()["linked"] is True
    assert link(client, figs).get_json()["linked"] is False
    assert client.get("/api/ai/data-link").get_json()["linked"] is False


def test_link_endpoints_follow_the_feature_switch(project, ext):
    m, client, figs, state = project
    state["taf"] = False
    assert client.get("/api/ai/data-link").status_code == 404
    assert link(client, ext).status_code == 404
    assert client.delete("/api/ai/data-link").status_code == 404


# =========================================================================== 读取与越界
def test_overview_and_digest_read_through_the_mount(project, ext):
    m, client, figs, _ = project
    link(client, ext)
    r = client.get("/api/ai/data-overview", query_string={"path": "@data/growth.csv"})
    assert r.status_code == 200
    body = r.get_json()
    assert body["status"] == "ok" and body["path"] == "@data/growth.csv" and body["rows"] == 18
    r = client.get("/api/ai/data-overview", query_string={"path": "@data/sub/dose.csv"})
    assert r.get_json()["path"] == "@data/sub/dose.csv"
    d = client.get("/api/ai/data-figure/data-digest", query_string={"table": "@data/growth.csv"})
    assert d.status_code == 200 and len(d.get_json()["sha256"]) == 64


@pytest.mark.parametrize(
    "path",
    [
        "@data/../secret.csv",
        "@data/sub/../../secret.csv",
        "@data/nope.csv",
        "../elsewhere/run1/growth.csv",
    ],
)
def test_reads_outside_the_linked_folder_are_refused(project, ext, path):
    m, client, figs, _ = project
    (ext.parent / "secret.csv").write_text("a,b\n1,2\n3,4\n", encoding="utf-8")
    link(client, ext)
    r = client.get("/api/ai/data-overview", query_string={"path": path})
    assert r.status_code == 400
    assert "1,2" not in r.get_data(as_text=True)


def test_symlink_escape_from_the_linked_folder_is_refused(project, ext, tmp_path):
    m, client, figs, _ = project
    outside = tmp_path / "outside"
    put(tmp_path, "outside/secret.csv", [["a", "b"], [1, 2], [3, 4], [5, 6]])
    os.symlink(outside, ext / "escape")  # 目录链接指到关联文件夹之外
    os.symlink(outside / "secret.csv", ext / "leak.csv")  # 文件链接
    link(client, ext)
    names = [f["path"] for f in listing(client)["files"]]
    assert all("escape" not in n and "leak" not in n for n in names)  # 清单不跟随链接
    for p in ("@data/escape/secret.csv", "@data/leak.csv"):
        r = client.get("/api/ai/data-overview", query_string={"path": p})
        assert r.status_code == 400, p
        d = client.get("/api/ai/data-figure/data-digest", query_string={"table": p})
        assert d.get_json() == {"sha256": None}, p
    assert datalink.resolve(figs, "@data/escape/secret.csv") is None
    assert datalink.resolve(figs, "@data/leak.csv") is None
    r = propose(client, folder="@data/escape")
    assert r.status_code == 400


def test_a_linked_folder_that_is_itself_a_symlink_to_outside_is_followed_once_at_link_time(
    project, ext, tmp_path
):
    """用户选的就是它（选择对话框里看到的文件夹）：关联时 realpath 一次，之后一切都钉在那份真实路径里。"""
    m, client, figs, _ = project
    alias = tmp_path / "alias"
    os.symlink(ext, alias)
    s = link(client, alias).get_json()
    assert s["path"] == os.path.realpath(ext)


def test_project_paths_are_unchanged_by_the_link(project, ext):
    m, client, figs, _ = project
    put(figs, "mine/own.csv", simple_rows())
    link(client, ext)
    paths = [f["path"] for f in listing(client)["files"]]
    assert paths == ["mine/own.csv", "@data/growth.csv", "@data/sub/dose.csv"]
    r = client.get("/api/ai/data-overview", query_string={"path": "mine/own.csv"})
    assert r.get_json()["rows"] == 18


# =========================================================================== 失效与恢复
def test_a_missing_folder_is_reported_as_invalid_and_never_breaks_the_listing(project, ext):
    m, client, figs, _ = project
    put(figs, "mine/own.csv", simple_rows())
    link(client, ext)
    shutil.rmtree(ext)
    s = client.get("/api/ai/data-link").get_json()
    assert s["linked"] is True and s["valid"] is False and s["name"] == "run1"
    body = listing(client)
    assert body["link"]["valid"] is False
    assert [f["path"] for f in body["files"]] == ["mine/own.csv"]
    r = client.get("/api/ai/data-overview", query_string={"path": "@data/growth.csv"})
    assert r.status_code == 400 and r.get_json()["code"] == "data_not_found"
    assert propose(client, folder="@data").status_code in (400, 404)


def test_moving_project_and_data_together_recovers_through_the_relative_path(
    project, ext, tmp_path
):
    m, client, figs, _ = project
    link(client, ext)
    rec = datalink.read(figs)
    assert rec is not None and rec["relative"]
    # 绝对路径失效、相对路径仍指得到（项目与数据一起挪到了别处）
    moved = tmp_path / "moved"
    shutil.copytree(figs.parent, moved)
    shutil.rmtree(ext)
    assert datalink.linked_root(moved / "figures") == Path(
        os.path.realpath(moved / "elsewhere" / "run1")
    )


def test_a_corrupt_record_is_treated_as_not_linked(project):
    m, client, figs, _ = project
    store = figs / "tavottofile"
    store.mkdir(exist_ok=True)
    (store / "data_link.json").write_text("{not json", encoding="utf-8")
    assert client.get("/api/ai/data-link").get_json()["linked"] is False
    assert listing(client)["files"] == []


def test_relinking_replaces_the_folder(project, ext, tmp_path):
    m, client, figs, _ = project
    link(client, ext)
    other = tmp_path / "other"
    put(tmp_path, "other/b.csv", simple_rows())
    link(client, other)
    assert [f["path"] for f in listing(client)["files"]] == ["@data/b.csv"]


# =========================================================================== 不暴露给代理
def test_no_agent_or_mcp_surface_can_link_a_folder():
    root = Path(__file__).resolve().parents[1]
    for sub in ("codex-plugin", "src/tavotto/agent_runner", "src/tavotto/mcp"):
        base = root / sub
        if not base.exists():
            continue
        for p in base.rglob("*"):
            if p.is_file() and p.suffix in {".py", ".json", ".md", ".ts", ".js"}:
                assert "data-link" not in p.read_text(encoding="utf-8", errors="ignore"), p


# =========================================================================== 端到端：外部文件夹零写入，脚本写在项目里
@needs_worker
def test_propose_and_commit_from_the_linked_folder_write_only_inside_the_project(project, ext):
    m, client, figs, _ = project
    link(client, ext)
    before_ext = tree_state(ext)
    # 前端的发法：不给 folder、table 是清单里的路径；响应里的路径也要还是带前缀的那个
    r = client.post(
        "/api/ai/data-figure/propose",
        json={"table": "@data/growth.csv", "render": "lazy"},
    )
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["kind"] == "candidates", body
    assert body["items"][0]["values"]["table"] == "@data/growth.csv"
    first = body["items"][0]
    t = client.get(first["thumbnail_url"])
    assert t.status_code == 200 and t.mimetype == "image/png"
    assert tree_state(ext) == before_ext  # 出备选 + 缩略图：外部文件夹一个字节都没动

    c = commit(client, body["session"], first["id"])
    assert c.status_code == 200, c.get_json()
    out = c.get_json()
    assert out["task"]["outcome"] == "completed", out
    # 脚本与公共模块在项目的 tavotto_figures/ 里，不在关联文件夹里
    assert out["script"].startswith("tavotto_figures/"), out["script"]
    assert (figs / out["script"]).is_file() and (figs / out["module"]).is_file()
    assert not (ext / "tavotto_figures").exists()
    script = (figs / out["script"]).read_text(encoding="utf-8")
    assert os.path.realpath(ext).replace(os.sep, "/") in script  # 数据路径指回外部文件
    # 整条链走完，关联文件夹逐字节、逐 mtime 不变；断开也一样
    assert tree_state(ext) == before_ext
    client.delete("/api/ai/data-link")
    assert tree_state(ext) == before_ext


@needs_worker
def test_merged_propose_from_the_linked_folder_keeps_prefixed_paths(project, ext):
    m, client, figs, _ = project
    put(ext.parent, "run1/growth2.csv", simple_rows())
    link(client, ext)
    before = tree_state(ext)
    r = client.post(
        "/api/ai/data-figure/propose",
        json={
            "tables": [{"path": "@data/growth.csv"}, {"path": "@data/growth2.csv"}],
            "render": "lazy",
        },
    )
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert [s["path"] for s in body["sources"]] == ["@data/growth.csv", "@data/growth2.csv"]
    c = commit(client, body["session"], body["items"][0]["id"])
    assert c.status_code == 200, c.get_json()
    out = c.get_json()
    assert out["script"].startswith("tavotto_figures/") and (figs / out["script"]).is_file()
    assert tree_state(ext) == before
    script = (figs / out["script"]).read_text(encoding="utf-8")
    assert os.path.realpath(ext).replace(os.sep, "/") + "/growth2.csv" in script


def test_mixed_inside_and_outside_tables_are_not_folded(project, ext):
    m, client, figs, _ = project
    put(figs, "mine/own.csv", simple_rows())
    link(client, ext)
    r = client.post(
        "/api/ai/data-figure/propose",
        json={"tables": [{"path": "mine/own.csv"}, {"path": "@data/growth.csv"}], "render": "lazy"},
    )
    assert r.status_code != 500
    assert "elsewhere" not in r.get_data(as_text=True)


def test_frontend_mount_constant_matches_the_backend():
    """严格同源对：前端 `DATA_LINK_MOUNT` 与后端 `datalink.MOUNT` 是同一个字面量。"""
    api = (Path(__file__).resolve().parents[1] / "web" / "src" / "lib" / "api.ts").read_text(
        encoding="utf-8"
    )
    assert f"export const DATA_LINK_MOUNT = '{datalink.MOUNT}'" in api
