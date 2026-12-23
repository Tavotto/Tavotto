"""项目文件夹在打开之后被改名 / 挪走（B4）：保存永远不替用户把旧路径建回来。

判据的主语是**旧路径有没有被建出来、新位置的字节有没有被动**，不是端点回没回 409：

* `open_project(p)` → 保存 → `p.rename(p2)` → 再保存：409 `project_folder_missing`，`p` 不存在，`p2` 逐字节未变；
* 每一个往项目根下面写的入口（`atomicio` 的全部写法、`documentformat` 的目录创建、`svgstore` / `documentassets`
  的存储根、`projectroot.mkdirs`、导出目录）都过同一个守卫，**不是**只修 `/api/layouts` 一处；
* 自动保存退回本机槽位，用户最新的编辑不丢，响应说 `project_layout.state == "folder_missing"`；
* 合法情况不误伤：改名又改回来（同 inode）、身份拿不到（`st_ino == 0`）、同路径目录被同步盘 / git / 重新挂载重建
  （inode 变了但锚点与顶层名字还在）、用户重新选了同一个路径——都能继续存。身份变化只能**模拟**
  （替换 `projectroot._stat`），不在真实文件系统上造。
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from tavotto import app as m
from tavotto.engine import (
    atomicio,
    documentassets,
    documentformat,
    documents,
    exportjob,
    layoutdir,
    projectroot,
    svgstore,
)

PD = {
    "schema": 3,
    "project": {"id": "p", "name": "排版一"},
    "canvases": [
        {"id": "c1", "name": "Figure 1", "page": {"w": 10, "h": 10}, "objects": [], "guides": []}
    ],
    "activeCanvasId": "c1",
    "createdAt": 0,
    "updatedAt": 1,
}
OBJ = {"id": "r1", "type": "rect", "x": 0, "y": 0, "w": 5, "h": 5}


def _doc(updated=1, objects=()):
    d = json.loads(json.dumps(PD))
    d["updatedAt"] = updated
    d["canvases"][0]["objects"] = list(objects)
    return d


def _tree(root: Path) -> dict[str, str]:
    """目录里每个文件的相对路径 → sha1：用来断言新位置逐字节未变。"""
    return {
        p.relative_to(root).as_posix(): hashlib.sha1(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.fixture
def env(tmp_path, monkeypatch):
    m.reset_projects()
    data = tmp_path / "data"
    monkeypatch.setattr(m, "LAYOUT_DIR", data / "layouts")
    monkeypatch.setattr(m, "AUTOSAVE_DIR", data / "layouts" / documents.AUTOSAVE_DIRNAME)
    monkeypatch.setattr(m, "VERSIONS_DIR", data / "layouts" / "_versions")
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(data))
    monkeypatch.setattr(layoutdir, "WRITER_ENABLED", True)
    m.app.config["TESTING"] = True
    project = tmp_path / "proj"
    project.mkdir()
    (project / "plot.py").write_text("print('x')\n", encoding="utf-8")
    pj = m.open_project(str(project))["id"]
    yield m.app.test_client(), project, {"X-Tavotto-Project": pj}, tmp_path
    m.reset_projects()


def _save(client, h, doc=None, **params):
    qs = {"target": "project", **params}
    return client.post("/api/layouts/排版一", query_string=qs, json=doc or _doc(), headers=h)


def _put_autosave(client, h, doc_id, doc, spec=None):
    qs = {"project_write": json.dumps(spec if spec is not None else {})}
    return client.put(f"/api/autosave/{doc_id}", query_string=qs, json=doc, headers=h)


# --- 复现：旧路径被重新建出来 -------------------------------------------------------------------


def test_save_after_rename_is_refused_and_the_old_path_is_not_recreated(env):
    client, project, h, tmp_path = env
    first = _save(client, h, base_revision=m.REVISION_ABSENT)
    assert first.status_code == 200, first.get_json()
    moved = tmp_path / "proj-renamed"
    project.rename(moved)
    before = _tree(moved)

    again = _save(client, h, doc=_doc(2), base_revision=first.get_json()["revision"])

    assert again.status_code == 409, again.get_json()
    body = again.get_json()
    assert body["code"] == "project_folder_missing"
    assert "params" not in body and str(tmp_path) not in json.dumps(body, ensure_ascii=False)
    assert not project.exists(), "旧路径被保存动作重新建出来了"
    assert _tree(moved) == before, "新位置的字节被动了"


def test_save_after_the_folder_is_deleted_is_refused_too(env):
    import shutil

    client, project, h, _ = env
    first = _save(client, h, base_revision=m.REVISION_ABSENT)
    shutil.rmtree(project)
    r = _save(client, h, doc=_doc(2), base_revision=first.get_json()["revision"])
    assert r.status_code == 409 and r.get_json()["code"] == "project_folder_missing"
    assert not project.exists()


def test_renaming_the_folder_back_restores_saving_with_the_same_inode(env):
    client, project, h, tmp_path = env
    first = _save(client, h, base_revision=m.REVISION_ABSENT)
    moved = tmp_path / "proj-away"
    project.rename(moved)
    assert (
        _save(client, h, doc=_doc(2), base_revision=first.get_json()["revision"]).status_code == 409
    )
    moved.rename(project)
    r = _save(client, h, doc=_doc(2), base_revision=first.get_json()["revision"])
    assert r.status_code == 200, r.get_json()


# --- 自动保存：退回本机槽位，最新编辑不丢 -------------------------------------------------------


def test_autosave_falls_back_to_the_local_slot_and_reports_folder_missing(env):
    client, project, h, tmp_path = env
    assert _put_autosave(client, h, "d1", _doc(1, [OBJ])).status_code == 200
    moved = tmp_path / "moved"
    project.rename(moved)
    before = _tree(moved)
    newest = _doc(5, [OBJ, {**OBJ, "id": "r2"}])

    r = _put_autosave(client, h, "d1", newest)

    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["project_layout"]["state"] == "folder_missing"
    slot = json.loads(m._autosave_path("d1").read_text(encoding="utf-8"))
    assert [o["id"] for o in slot["canvases"][0]["objects"]] == ["r1", "r2"], "最新编辑没进本机槽位"
    assert not project.exists()
    assert _tree(moved) == before


def test_autosave_with_chart_or_svg_sources_still_writes_the_local_slot(env, monkeypatch):
    """`_freeze_document_sources` 往项目 `figure_snapshots/` 冻结：项目根没了时不能把整次自动保存带崩。"""
    client, project, h, tmp_path = env
    project.rename(tmp_path / "moved")

    def frozen(*_a, **_k):
        # 与真实冻结同一条路：存储根在项目里，建目录时撞守卫
        svgstore._root(create=True, storage_root=project / "tavottofile" / "figure_snapshots")
        return []

    monkeypatch.setattr(m, "_freeze_document_sources", frozen)
    r = _put_autosave(client, h, "d9", _doc(3, [OBJ]))
    assert r.status_code == 200, r.get_json()
    assert m._autosave_path("d9").is_file()
    assert not project.exists()


# --- 每一个写入口都过同一个守卫 ---------------------------------------------------------------


def _write_entries(root: Path):
    """项目根下面的全部写法：每个 callable 都对着一个**已被挪走**的根下的路径写。"""
    store = root / "tavottofile"
    return {
        "atomicio.write_bytes": lambda: atomicio.write_bytes(store / "a.json", b"{}"),
        "atomicio.write_json": lambda: atomicio.write_json(store / "a.json", {"a": 1}),
        "atomicio.write_bytes_if_absent": lambda: atomicio.write_bytes_if_absent(
            store / "b.json", b"{}"
        ),
        "atomicio.publish_file": lambda: _publish(atomicio.publish_file, store / "c.json"),
        "documentformat.named_dir": lambda: documentformat.named_dir(store, create=True),
        "documentformat.autosave_dir": lambda: documentformat.autosave_dir(store, create=True),
        "documentformat.versions_dir": lambda: documentformat.versions_dir(
            store, Path("unused"), create=True
        ),
        "svgstore._root": lambda: svgstore._root(
            create=True, storage_root=store / "figure_snapshots"
        ),
        "documentassets.source_directory": lambda: documentassets.source_directory(
            store, create=True
        ),
        "documentassets.origin_source_path": lambda: documentassets.origin_source_path(
            store, "a" * 64, create=True
        ),
        "projectroot.mkdirs": lambda: projectroot.mkdirs(store / "export" / "x"),
        "registry.write_config": lambda: _write_registry(root),
    }


def _publish(fn, dest: Path):
    # 临时文件与目标同目录：临时文件放在一个**存在的**位置不行（根已没了），所以放旁边的 scratch 里再发布
    scratch = dest.parent.parent.parent / "scratch" / dest.name
    scratch.parent.mkdir(parents=True, exist_ok=True)
    scratch.write_bytes(b"{}")
    try:
        fn(scratch, dest)
    finally:
        scratch.unlink(missing_ok=True)


def _write_registry(root: Path):
    from tavotto.engine import discover

    discover.write_config(root, {"version": 1, "scripts": {}})


@pytest.mark.parametrize(
    "entry", sorted(_write_entries(Path("/nonexistent-root-for-names")).keys())
)
def test_every_write_entry_refuses_a_moved_project_root(env, entry):
    client, project, h, tmp_path = env
    moved = tmp_path / "moved"
    project.rename(moved)
    before = _tree(moved)

    with pytest.raises(projectroot.ProjectFolderMissing):
        _write_entries(project)[entry]()

    assert not project.exists(), f"{entry} 把旧路径建回来了"
    assert _tree(moved) == before


def test_no_clobber_publishers_refuse_an_unrelated_replacement_directory(env, tmp_path):
    """`publish_file_if_absent` / `publish_directory_if_absent` 要求临时文件与目标同目录（根没了它们根本到不了这里）：
    所以它们的守卫要挡的是**原位换成了别的目录**——项目被挪走、原位新建了同名空壳，临时文件放在空壳的 `tavottofile/` 里。"""
    client, project, h, _ = env
    project.rename(tmp_path / "moved")
    store = project / "tavottofile"
    store.mkdir(parents=True)  # 空壳：没有注册表、没有原来的顶层名字
    tmp_file = store / ".x.tmp"
    tmp_file.write_bytes(b"{}")
    with pytest.raises(projectroot.ProjectFolderMissing):
        atomicio.publish_file_if_absent(tmp_file, store / "d.json")
    assert not (store / "d.json").exists()
    stage = store / ".stage"
    stage.mkdir()
    with pytest.raises(projectroot.ProjectFolderMissing):
        atomicio.publish_directory_if_absent(stage, store / "pkg")
    assert not (store / "pkg").exists()


def test_http_write_entries_refuse_a_moved_project_and_never_recreate_it(env):
    client, project, h, tmp_path = env
    moved = tmp_path / "moved"
    project.rename(moved)
    before = _tree(moved)

    responses = {
        "versions": client.post(
            "/api/versions/d1",
            json={
                "doc": {
                    "schema": 2,
                    "name": "x",
                    "page": {"w": 1, "h": 1},
                    "objects": [],
                    "guides": [],
                }
            },
            headers=h,
        ),
        "assets": client.post(
            "/api/assets/import?name=a.svg",
            data=b'<svg xmlns="http://www.w3.org/2000/svg" width="9" height="9"/>',
            content_type="application/octet-stream",
            headers=h,
        ),
        "data": client.post(
            "/api/data/import?name=a.csv",
            data=b"a,b\n1,2\n3,4\n5,6\n7,8\n",
            content_type="application/octet-stream",
            headers=h,
        ),
        "registry": client.put(
            "/api/registry", json={"script": "plot.py", "stems": ["a"], "entry": "main"}, headers=h
        ),
    }
    for name, r in responses.items():
        assert r.status_code == 409, (name, r.status_code, r.get_json())
        assert r.get_json()["code"] == "project_folder_missing", (name, r.get_json())
    assert not project.exists()
    assert _tree(moved) == before


# --- 合法情况不误伤 -------------------------------------------------------------------------------


class _Stat:
    def __init__(self, real: os.stat_result, ino=None, dev=None):
        self._real = real
        self.st_ino = real.st_ino if ino is None else ino
        self.st_dev = real.st_dev if dev is None else dev

    def __getattr__(self, name):
        return getattr(self._real, name)


def _fake_identity(monkeypatch, root: Path, *, ino=None, dev=None):
    real = os.stat

    def fake(path, *a, **k):
        info = real(path, *a, **k)
        if os.path.abspath(os.fspath(path)) == os.path.abspath(os.fspath(root)):
            return _Stat(info, ino=ino, dev=dev)
        return info

    monkeypatch.setattr(projectroot, "_stat", fake)


def test_a_rebuilt_same_path_project_with_its_anchors_is_recognised_and_saves(env, monkeypatch):
    """同步盘 / git checkout / 重新挂载：同路径、inode 变了，但注册表与 `tavottofile/` 都在、顶层名字还在。"""
    client, project, h, _ = env
    first = _save(client, h, base_revision=m.REVISION_ABSENT)
    assert first.status_code == 200
    _fake_identity(monkeypatch, project, ino=999_999_001, dev=77)
    r = _save(client, h, doc=_doc(2), base_revision=first.get_json()["revision"])
    assert r.status_code == 200, r.get_json()
    # 之后以新身份为基线：不再每次都重判
    assert _save(client, h, doc=_doc(3), base_revision=r.get_json()["revision"]).status_code == 200


def test_a_same_name_folder_without_the_projects_anchors_is_refused(env, monkeypatch, tmp_path):
    """用户把项目挪走、又在原位新建了一个同名空目录（或只有一个 `tavottofile/` 的残桩）：不是同一个项目。"""
    client, project, h, _ = env
    first = _save(client, h, base_revision=m.REVISION_ABSENT)
    moved = tmp_path / "moved"
    project.rename(moved)
    project.mkdir()
    (project / "tavottofile").mkdir()  # 残桩：只有 Tavotto 自己的目录名，没有注册表、没有别的
    r = _save(client, h, doc=_doc(2), base_revision=first.get_json()["revision"])
    assert r.status_code == 409 and r.get_json()["code"] == "project_folder_missing"
    assert list(project.rglob("*")) == [project / "tavottofile"], "残桩里被写进了东西"


def test_an_empty_replacement_directory_is_refused(env, tmp_path):
    client, project, h, _ = env
    first = _save(client, h, base_revision=m.REVISION_ABSENT)
    project.rename(tmp_path / "moved")
    project.mkdir()
    r = _save(client, h, doc=_doc(2), base_revision=first.get_json()["revision"])
    assert r.status_code == 409
    assert list(project.iterdir()) == []


def test_a_volume_without_file_ids_only_checks_existence(env, monkeypatch):
    """`st_ino == 0`（部分网络盘 / FAT）：拿不到身份就只判存在，不误判。"""
    client, project, h, _ = env
    projectroot.register(project, anchors=())
    _fake_identity(monkeypatch, project, ino=0)
    projectroot.rebaseline(project)  # 以「身份拿不到」为基线
    _fake_identity(monkeypatch, project, ino=123456)  # 之后某次读到了值：基线是 None，仍只判存在
    first = _save(client, h, base_revision=m.REVISION_ABSENT)
    assert first.status_code == 200, first.get_json()


def test_reopening_the_same_path_rebaselines_the_identity(env, monkeypatch, tmp_path):
    """用户在「重新选择文件夹」里选了同一个路径（走 `open_project` 的复用分支）：显式意图，身份重记。"""
    client, project, h, _ = env
    first = _save(client, h, base_revision=m.REVISION_ABSENT)
    moved = tmp_path / "moved"
    project.rename(moved)
    project.mkdir()  # 原位是个空目录：自动判不出来，会拒
    assert (
        _save(client, h, doc=_doc(2), base_revision=first.get_json()["revision"]).status_code == 409
    )
    m.open_project(str(project))  # 用户显式打开它
    r = _save(client, h, doc=_doc(2), base_revision=m.REVISION_ABSENT)
    assert r.status_code == 200, r.get_json()


def test_an_unreachable_network_drive_is_refused_then_recovers(env, monkeypatch):
    """网络盘 / 外置盘断开：`stat` 抛 OSError → 拒；重连（哪怕 `st_dev` 变了，锚点还在）→ 认下。"""
    client, project, h, _ = env
    first = _save(client, h, base_revision=m.REVISION_ABSENT)
    real = os.stat

    def unplugged(path, *a, **k):
        if os.path.abspath(os.fspath(path)) == os.path.abspath(os.fspath(project)):
            raise OSError(5, "Input/output error")
        return real(path, *a, **k)

    monkeypatch.setattr(projectroot, "_stat", unplugged)
    r = _save(client, h, doc=_doc(2), base_revision=first.get_json()["revision"])
    assert r.status_code == 409 and r.get_json()["code"] == "project_folder_missing"
    _fake_identity(monkeypatch, project, dev=4242)  # 重连：卷号变了
    r = _save(client, h, doc=_doc(2), base_revision=first.get_json()["revision"])
    assert r.status_code == 200, r.get_json()


def test_paths_outside_any_registered_project_are_untouched(tmp_path):
    projectroot.forget_all()
    assert projectroot.verify_root(tmp_path / "anywhere")
    atomicio.write_bytes(
        tmp_path / "deep" / "er" / "x.bin", b"1"
    )  # 首次运行的数据目录要能 parents=True


def test_export_job_reports_the_stable_code_for_a_moved_export_dir(env):
    assert "project_folder_missing" in exportjob.ERROR_CODES


def test_project_export_dir_and_launcher_and_plan_baseline_never_recreate_a_moved_root(env):
    """`config.project_export_dir` / `launchscript.write` / `planbaseline.accept` 原来各自 `mkdir(parents=True)`，
    顺手把被挪走的项目根（连同 `tavottofile/export`）重建出来（e2e 实测抓到的）。"""
    from tavotto.engine import config, launchscript, planbaseline

    client, project, h, tmp_path = env
    project.rename(tmp_path / "moved")
    fallback = tmp_path / "fallback-exports"
    assert (
        config.project_export_dir(project, fallback=fallback) == fallback
    )  # 守卫抛 OSError → 兜底目录
    planbaseline.accept(project / "tavottofile", "k")  # 写不进去不抛
    with pytest.raises(projectroot.ProjectFolderMissing):
        launchscript.write(project, "plot.py", "print(1)\n")
    assert not project.exists()


# 项目子树里的目录只许经 `projectroot.mkdirs`（或 atomicio 的写入口）建：裸 `mkdir(parents=True)` 会把被挪走的项目根重建成空壳。
# 下面这些模块的路径来自「项目文件夹」，新增的写入点必须走守卫；数据目录 / 缓存 / 临时目录下的 mkdir 不在此列。
_PROJECT_SUBTREE_MODULES = (
    "layoutannotate",
    "documentpackage",
    "changeplan",
    "scriptstyle",
    "runtimeasset",
    "scriptbackup",
    "svgstore",
    "documentassets",
    "documentformat",
    "exportjob",
    "config",
    "planbaseline",
    "launchscript",
)


def test_project_subtree_modules_have_no_raw_parents_mkdir():
    """裸 `mkdir(parents=True)` 只在两种情况下放行：同一个函数里先调了 `projectroot.check / mkdirs`（守卫在前），
    或者建的是数据目录 / 用户配置目录（白名单，逐条写明原因）。"""
    import ast

    root = Path(__file__).resolve().parent.parent / "src" / "tavotto" / "engine"
    # (模块, 函数) → 原因：路径不在项目文件夹里
    data_dir_sites = {
        ("config", "save"): "用户配置目录，不属于任何项目",
        (
            "scriptbackup",
            "_replace_locked",
        ): "镜像目录在本机数据目录里（项目里那一份走 `_new_dir` → projectroot.mkdirs）",
    }
    offenders: list[str] = []
    for name in _PROJECT_SUBTREE_MODULES:
        tree = ast.parse((root / f"{name}.py").read_text(encoding="utf-8"))
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            guarded = any(
                isinstance(c, ast.Call)
                and isinstance(c.func, ast.Attribute)
                and isinstance(c.func.value, ast.Name)
                and c.func.value.id == "projectroot"
                and c.func.attr in {"check", "mkdirs"}
                for c in ast.walk(fn)
            )
            for node in ast.walk(fn):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr in {"mkdir", "makedirs"}
                    and any(
                        kw.arg == "parents"
                        and isinstance(kw.value, ast.Constant)
                        and kw.value.value is True
                        for kw in node.keywords
                    )
                    and not guarded
                    and (name, fn.name) not in data_dir_sites
                ):
                    offenders.append(f"{name}.py:{node.lineno}（{fn.name}）")
    assert not offenders, "项目子树里的 mkdir(parents=True) 要先过 projectroot 守卫：" + ", ".join(
        offenders
    )
