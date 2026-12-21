"""自动保存写进项目（ADR 0211 第二期 PR 2）：`PUT /api/autosave/<id>?project_write=…` 在开关后面把工作副本写进
`tavottofile/<名>.tavotto/layout.json`；本机槽位始终先写、写失败时仍在。开关关着时与改造前逐字相同。"""

from __future__ import annotations

import errno
import json
import sys
from pathlib import Path

import pytest

from tavotto import app as m
from tavotto.engine import atomicio, documents, layoutdir

OBJ = {"id": "r1", "type": "rect", "x": 0, "y": 0, "w": 5, "h": 5}


def _doc(name="排版一", objects=(OBJ,), updated=1):
    return {
        "schema": 3,
        "project": {"id": "p", "name": name},
        "canvases": [
            {
                "id": "c1",
                "name": "Figure 1",
                "page": {"w": 10, "h": 10},
                "objects": list(objects),
                "guides": [],
            }
        ],
        "activeCanvasId": "c1",
        "createdAt": 0,
        "updatedAt": updated,
    }


@pytest.fixture
def env(tmp_path, monkeypatch):
    m.reset_projects()
    data = tmp_path / "data"
    monkeypatch.setattr(m, "LAYOUT_DIR", data / "layouts")
    monkeypatch.setattr(m, "AUTOSAVE_DIR", data / "layouts" / documents.AUTOSAVE_DIRNAME)
    monkeypatch.setattr(m, "VERSIONS_DIR", data / "layouts" / "_versions")
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(data))
    m.app.config["TESTING"] = True
    project = tmp_path / "proj"
    project.mkdir()
    pj = m.open_project(str(project))["id"]
    yield m.app.test_client(), project, {"X-Tavotto-Project": pj}
    m.reset_projects()


@pytest.fixture
def writer_on(monkeypatch):
    monkeypatch.setattr(layoutdir, "WRITER_ENABLED", True)


@pytest.fixture
def writer_off(monkeypatch):
    """PR 3 起开关默认开；对拍改造前行为的用例显式关掉（`TAVOTTO_LAYOUT_DIR_WRITER=0` 同一档）。"""
    monkeypatch.setattr(layoutdir, "WRITER_ENABLED", False)
    monkeypatch.delenv(layoutdir.WRITER_ENV, raising=False)


def _put(client, h, doc_id, doc=None, spec=None, **extra):
    qs = dict(extra)
    if spec is not None:
        qs["project_write"] = json.dumps(spec)
    return client.put(f"/api/autosave/{doc_id}", query_string=qs, json=doc or _doc(), headers=h)


def _slot(doc_id):
    return m._autosave_path(doc_id)


def test_project_write_commits_the_same_edit_axis_to_server_binding(env, writer_on):
    client, _project, headers = env
    axis = {"editor_id": "editor_A", "sequence": 1}
    result = _put(
        client,
        headers,
        "bound",
        spec={},
        base_revision="absent",
        project_file_edit=json.dumps({"axis": axis, "base_axis": None, "base_revision": None}),
    )
    assert result.status_code == 200
    saved = result.get_json()
    assert saved["project_layout"]["state"] == "saved"
    assert saved["project_file"]["state"] == "bound"
    view = client.get("/api/layout-session/project-file/bound", headers=headers).get_json()
    assert view["edit"] == {"known": True, "axis": axis, "autosave_revision": saved["revision"]}
    assert view["binding"]["revision"] == saved["project_layout"]["revision"]
    assert view["binding"]["dirty"] is False


def test_project_write_metadata_failure_does_not_report_body_failure(env, writer_on, monkeypatch):
    client, project, headers = env

    def fail(*args, **kwargs):
        raise OSError("metadata unavailable")

    monkeypatch.setattr(m.engine_layoutsession, "commit_project_layout", fail)
    result = _put(
        client,
        headers,
        "bound",
        spec={},
        base_revision="absent",
        project_file_edit=json.dumps({"axis": None, "base_axis": None, "base_revision": None}),
    )
    assert result.status_code == 200
    saved = result.get_json()
    assert saved["project_layout"]["state"] == "saved"
    assert saved["project_file"] == {"state": "unavailable"}
    located = layoutdir.locate(project / "tavottofile", saved["project_layout"]["name"])
    assert located.current_revision() == saved["project_layout"]["revision"]
    assert atomicio.content_revision(_slot("bound")) == saved["revision"]


def test_project_write_receipt_cannot_replace_a_later_binding_intent(env, writer_on, monkeypatch):
    client, _project, headers = env
    commit = m.engine_layoutsession.commit_project_layout
    tickets = []

    def reserve_later(key, doc_id, expected, **kwargs):
        tickets.append(
            m.engine_layoutsession.reserve_project_file(
                key,
                doc_id,
                name="later",
                file="tavottofile/later.json",
                autosave_revision=expected["edit"]["autosave_revision"],
                axis=expected["edit"]["axis"],
            )
        )
        return commit(key, doc_id, expected, **kwargs)

    monkeypatch.setattr(m.engine_layoutsession, "commit_project_layout", reserve_later)
    response = _put(
        client,
        headers,
        "bound",
        spec={},
        base_revision="absent",
        project_file_edit=json.dumps({"axis": None, "base_axis": None, "base_revision": None}),
    )
    assert response.status_code == 200
    assert response.get_json()["project_layout"]["state"] == "saved"
    assert response.get_json()["project_file"] == {"state": "superseded"}
    assert tickets[0]["state"] == "reserved"
    view = client.get("/api/layout-session/project-file/bound", headers=headers).get_json()
    assert view["binding"] is None
    assert view["intent_sequence"] == tickets[0]["ticket"]["sequence"]


def test_edit_axis_advancing_during_the_write_still_binds_the_written_revision(
    env, writer_on, monkeypatch
):
    """写槽位时 axis=A，项目文件写成时 axis 已前进到 B：target 仍要指向刚写成的那一版。

    `commit_project_layout` 的 `expected` 是**写槽位那一刻**的服务端视图，而项目文件是在槽位锁
    **之外**写的——这中间用户完全可能又改了一笔。此前 `edit` 也参与比对，于是返回 `superseded`、
    target 停在旧版；下一次保存带着旧基线撞自己刚写下的那份，409 之后合并判据看不到「只有
    Agent 写过」而弹冲突框（2026-12-01 CI：agent-merge 196/238）。
    """
    client, _project, headers = env
    commit = m.engine_layoutsession.commit_project_layout
    later = {"editor_id": "editor_A", "sequence": 2}

    def advance_axis_then_commit(key, doc_id, expected, **kwargs):
        # 模拟「槽位锁放开之后用户又改了一笔」：再写一次槽位，axis 前进
        m.engine_layoutsession.commit_slot(
            doc_id,
            key,
            expected["edit"]["autosave_revision"],
            project_file_edit={
                "axis": later,
                "base_axis": expected["edit"]["axis"],
                "base_revision": expected["edit"]["autosave_revision"],
            },
            actual_base_revision=expected["edit"]["autosave_revision"],
        )
        return commit(key, doc_id, expected, **kwargs)

    monkeypatch.setattr(m.engine_layoutsession, "commit_project_layout", advance_axis_then_commit)
    axis = {"editor_id": "editor_A", "sequence": 1}
    response = _put(
        client,
        headers,
        "bound",
        spec={},
        base_revision="absent",
        project_file_edit=json.dumps({"axis": axis, "base_axis": None, "base_revision": None}),
    )
    assert response.status_code == 200
    saved = response.get_json()
    assert saved["project_layout"]["state"] == "saved"
    # 不是 superseded：正文已经写成，target 必须指向它
    assert saved["project_file"]["state"] == "bound"
    assert saved["project_file"]["binding"]["revision"] == saved["project_layout"]["revision"]
    view = client.get("/api/layout-session/project-file/bound", headers=headers).get_json()
    assert view["binding"]["revision"] == saved["project_layout"]["revision"]
    # 用户那笔更晚的编辑仍然如实记着（axis 没被这次回执倒回去）
    assert view["edit"]["axis"] == later


def test_edit_axis_advancing_during_the_write_leaves_the_binding_dirty(env, writer_on, monkeypatch):
    """写项目文件期间轴从 A 前进到 B：绑定记的是「写进去的那份是 A」，所以对 B 仍是 dirty。

    `commit_project_layout` 此前把 `synced_axis` 记成当前槽位轴 B，而 `revision` 对应的字节只含 A 的
    编辑：权威绑定对 B 报 `dirty: false`，持有 B 的客户端据此发布干净绑定，`bindingForReuse()`
    可能把较旧的命名文件重新载入、盖掉较新的工作副本（Codex P1，PR #2450）。
    """
    client, _project, headers = env
    commit = m.engine_layoutsession.commit_project_layout
    first = {"editor_id": "editor_A", "sequence": 1}
    later = {"editor_id": "editor_A", "sequence": 2}

    def advance_axis_then_commit(key, doc_id, expected, **kwargs):
        m.engine_layoutsession.commit_slot(
            doc_id,
            key,
            expected["edit"]["autosave_revision"],
            project_file_edit={
                "axis": later,
                "base_axis": expected["edit"]["axis"],
                "base_revision": expected["edit"]["autosave_revision"],
            },
            actual_base_revision=expected["edit"]["autosave_revision"],
        )
        return commit(key, doc_id, expected, **kwargs)

    monkeypatch.setattr(m.engine_layoutsession, "commit_project_layout", advance_axis_then_commit)
    response = _put(
        client,
        headers,
        "bound",
        spec={},
        base_revision="absent",
        project_file_edit=json.dumps({"axis": first, "base_axis": None, "base_revision": None}),
    )
    saved = response.get_json()
    assert saved["project_file"]["state"] == "bound"
    assert saved["project_file"]["edit"]["axis"] == later
    assert saved["project_file"]["binding"]["dirty"] is True
    view = client.get("/api/layout-session/project-file/bound", headers=headers).get_json()
    assert view["binding"]["dirty"] is True
    assert view["edit"]["axis"] == later


def test_commit_project_layout_with_an_invalid_written_axis_is_unconfirmed(env, writer_on):
    """回执里没有可核的「写入那一刻的轴」时不推进绑定，宁可不确认也不记非法 synced_axis。"""
    client, project, headers = env
    _put(
        client,
        headers,
        "bound",
        spec={},
        base_revision="absent",
        project_file_edit=json.dumps(
            {
                "axis": {"editor_id": "editor_A", "sequence": 1},
                "base_axis": None,
                "base_revision": None,
            }
        ),
    )
    ls = m.engine_layoutsession
    key = ls.project_key(project)
    before = ls.read_project_file(key, "bound")
    for bad in ("bad", {"editor_id": "editor_A"}, {"editor_id": "editor_A", "sequence": 0}):
        expected = json.loads(json.dumps(before))
        expected["edit"]["axis"] = bad
        out = ls.commit_project_layout(
            key, "bound", expected, name="n", file="f", revision=before["edit"]["autosave_revision"]
        )
        assert out == {"state": "unconfirmed"}
    assert ls.read_project_file(key, "bound") == before


def test_writer_off_ignores_project_write_and_matches_old_response(env, writer_off):
    client, project, h = env
    r = _put(client, h, "d1", spec={})
    assert r.status_code == 200
    assert "project_layout" not in r.get_json()
    assert _slot("d1").is_file()
    assert [p.name for p in (project / "tavottofile").iterdir() if p.name != "export"] == []
    assert client.get("/api/project", headers=h).get_json().get("autosave_into_project") is False


def test_default_is_on_and_the_env_switch_is_the_emergency_off(env, monkeypatch):
    client, project, h = env
    monkeypatch.delenv(layoutdir.WRITER_ENV, raising=False)
    assert client.get("/api/project", headers=h).get_json()["autosave_into_project"] is True
    assert _put(client, h, "d1", spec={}).get_json()["project_layout"]["state"] == "saved"
    monkeypatch.setenv(layoutdir.WRITER_ENV, "0")
    assert client.get("/api/project", headers=h).get_json()["autosave_into_project"] is False
    off = _put(client, h, "d2", spec={})
    assert "project_layout" not in off.get_json()


def test_writer_on_status_advertises_it(env, writer_on):
    client, _p, h = env
    assert client.get("/api/project", headers=h).get_json()["autosave_into_project"] is True


def test_without_project_write_nothing_is_written_even_with_writer_on(env, writer_on):
    client, project, h = env
    r = _put(client, h, "d1")
    assert r.status_code == 200
    assert "project_layout" not in r.get_json()
    assert not list((project / "tavottofile").glob("*.tavotto"))


def test_first_write_names_the_layout_after_the_document_and_records_doc_id(env, writer_on):
    client, project, h = env
    r = _put(client, h, "d1", spec={})
    out = r.get_json()["project_layout"]
    assert out["state"] == "saved" and out["name"] == "排版一"
    assert out["file"] == "tavottofile/排版一.json"
    d = project / "tavottofile" / "排版一.tavotto"
    assert out["revision"] == atomicio.revision_of((d / "layout.json").read_bytes())
    assert json.loads((d / "package_manifest.json").read_text(encoding="utf-8"))["doc_id"] == "d1"
    assert _slot("d1").is_file(), "本机槽位是崩溃缓冲，先写、不能少"
    # 另一份同名文档：重名加序号
    r2 = _put(client, h, "d2", doc=_doc(), spec={})
    assert r2.get_json()["project_layout"]["name"] == "排版一_2"


def test_followup_write_uses_the_binding_and_updates_in_place(env, writer_on):
    client, project, h = env
    first = _put(client, h, "d1", spec={}).get_json()["project_layout"]
    r = _put(
        client,
        h,
        "d1",
        doc=_doc(objects=(OBJ, {**OBJ, "id": "r2"}), updated=2),
        spec={"name": first["name"], "base": first["revision"]},
        base_revision=m.engine_atomicio.existing_revision(_slot("d1")),
    )
    out = r.get_json()["project_layout"]
    assert out["state"] == "saved" and out["name"] == first["name"]
    layout = project / "tavottofile" / "排版一.tavotto" / "layout.json"
    assert json.loads(layout.read_bytes())["updatedAt"] == 2
    assert sorted(p.name for p in (project / "tavottofile").glob("*.tavotto")) == ["排版一.tavotto"]


def test_unchanged_content_is_not_rewritten_but_a_real_change_is(env, writer_on):
    """手动保存 / 离开页面 / 切文档的冲刷会重发同一份、只有 `updatedAt` 在动：不重写（同步盘 / git 不该看到文件在动，
    修订号也不被无谓推进）；内容真变了才写。"""
    client, project, h = env
    first = _put(client, h, "d1", spec={}).get_json()["project_layout"]
    layout = project / "tavottofile" / "排版一.tavotto" / "layout.json"
    before = layout.stat().st_mtime_ns
    spec = {"name": first["name"], "base": first["revision"]}
    same = _put(client, h, "d1", doc=_doc(updated=99), spec=spec).get_json()["project_layout"]
    assert same["state"] == "saved" and same["revision"] == first["revision"]
    assert layout.stat().st_mtime_ns == before, "没有变化也重写了"
    changed = _put(
        client, h, "d1", doc=_doc(objects=(OBJ, {**OBJ, "id": "r2"}), updated=100), spec=spec
    )
    out = changed.get_json()["project_layout"]
    assert out["state"] == "saved" and out["revision"] != first["revision"]


def test_emptying_an_existing_working_copy_is_written_and_not_resurrected(env, writer_on):
    """Codex #2277 P1：「空白不写」只管**新建**。删光最后一个对象后，已有的工作副本必须收到空文档，
    否则 layout.json 停在删除之前，换电脑 / 挪走重开会把删掉的对象找回来。"""
    client, project, h = env
    first = _put(client, h, "d1", spec={}).get_json()["project_layout"]
    layout = project / "tavottofile" / "排版一.tavotto" / "layout.json"
    assert json.loads(layout.read_bytes())["canvases"][0]["objects"]
    spec = {"name": first["name"], "base": first["revision"]}
    out = _put(client, h, "d1", doc=_doc(objects=(), updated=5), spec=spec).get_json()[
        "project_layout"
    ]
    assert out["state"] == "saved" and out["revision"] != first["revision"]
    assert json.loads(layout.read_bytes())["canvases"][0]["objects"] == []
    # 全新的本机（槽位与会话状态都没了）：候选就是这份空的工作副本，不会退回删除之前的内容
    _slot("d1").unlink()
    items = client.get("/api/layout-session/project-history", headers=h).get_json()["items"]
    mine = [i for i in items if i["doc_id"] == "d1"]
    assert len(mine) == 1 and mine[0]["objects"] == 0
    assert mine[0]["work"]["revision"] == out["revision"]


def test_empty_document_creates_nothing(env, writer_on):
    client, project, h = env
    out = _put(client, h, "d1", doc=_doc(objects=()), spec={}).get_json()["project_layout"]
    assert out == {"state": "skipped"}
    assert not list((project / "tavottofile").glob("*.tavotto"))
    assert _slot("d1").is_file()


def test_external_change_is_not_overwritten_and_slot_keeps_our_version(env, writer_on):
    client, project, h = env
    first = _put(client, h, "d1", spec={}).get_json()["project_layout"]
    layout = project / "tavottofile" / "排版一.tavotto" / "layout.json"
    theirs = atomicio.dumps_json(_doc(name="git pull 来的", updated=50), indent=1)
    layout.write_bytes(theirs)
    mine = _doc(updated=3)
    r = _put(client, h, "d1", doc=mine, spec={"name": first["name"], "base": first["revision"]})
    out = r.get_json()["project_layout"]
    assert out["state"] == "external_change" and out["revision"] == atomicio.revision_of(theirs)
    assert out["summary"]["schema"] == 3
    assert layout.read_bytes() == theirs, "覆盖了外部修改"
    assert json.loads(_slot("d1").read_bytes())["updatedAt"] == 3, "本机缓冲保不住这边的版本"
    # 带上外部那份的修订号再写（用户在冲突岔口选了覆盖之后）：通过
    again = _put(client, h, "d1", doc=mine, spec={"name": first["name"], "base": out["revision"]})
    assert again.get_json()["project_layout"]["state"] == "saved"


def test_lost_binding_is_recognised_by_manifest_doc_id_only_while_the_hint_matches(env, writer_on):
    client, project, h = env
    first = _put(client, h, "d1", spec={}).get_json()["project_layout"]
    # 绑定没了（不带 name / base）：按清单 docId 找回同一个目录，提示修订号对得上 → 写进去，不另起一份
    r = _put(client, h, "d1", doc=_doc(updated=2), spec={}).get_json()["project_layout"]
    assert r["state"] == "saved" and r["name"] == first["name"]
    # 目录被外部改过（提示对不上）→ 不覆盖
    layout = project / "tavottofile" / "排版一.tavotto" / "layout.json"
    layout.write_bytes(atomicio.dumps_json(_doc(updated=99), indent=1))
    r = _put(client, h, "d1", doc=_doc(updated=3), spec={}).get_json()["project_layout"]
    assert r["state"] == "external_change"
    assert json.loads(layout.read_bytes())["updatedAt"] == 99


def test_read_only_failure_is_reported_and_the_local_slot_survives(env, writer_on, monkeypatch):
    client, _p, h = env

    def refuse(*a, **k):
        raise atomicio.AtomicWriteError("replace_failed", "ro", Path("x")) from OSError(
            errno.EROFS, "ro"
        )

    monkeypatch.setattr(layoutdir, "write", refuse)
    r = _put(client, h, "d1", spec={})
    assert r.status_code == 200
    assert r.get_json()["project_layout"] == {"state": "read_only"}
    assert _slot("d1").is_file(), "写进项目失败时本机那份必须还在"


def test_unwritable_project_folder_is_read_only_without_touching_it(env, writer_on, monkeypatch):
    client, project, h = env
    monkeypatch.setattr(m.os, "access", lambda *a, **k: False)
    assert _put(client, h, "d1", spec={}).get_json()["project_layout"] == {"state": "read_only"}
    assert not list((project / "tavottofile").glob("*.tavotto"))


def test_windows_transient_denial_is_retried_and_never_judged_read_only(monkeypatch, tmp_path):
    monkeypatch.setattr(layoutdir.sys, "platform", "win32")
    calls = []
    sleeps = []

    baseline = atomicio.ExpectedRevision("initial")

    def flaky(store, stem, data, *, doc_id=None, expected):
        assert expected is baseline
        calls.append(1)
        if len(calls) < 3:
            raise atomicio.AtomicWriteError(
                "replace_failed", "denied", Path("x")
            ) from PermissionError(errno.EACCES, "denied")
        return "rev"

    monkeypatch.setattr(layoutdir, "write", flaky)
    assert (
        layoutdir.write_retrying(tmp_path, "a", {}, expected=baseline, sleep=sleeps.append) == "rev"
    )
    assert sleeps == list(layoutdir.RETRY_DELAYS)
    exc = atomicio.AtomicWriteError("replace_failed", "d", Path("x"))
    exc.__cause__ = PermissionError(errno.EACCES, "d")
    assert layoutdir.classify_write_failure(exc, platform="win32") == "transient"
    assert layoutdir.classify_write_failure(exc, platform="linux") == "read_only"
    assert layoutdir.classify_write_failure(exc, platform="darwin") == "read_only"
    ro = atomicio.AtomicWriteError("replace_failed", "d", Path("x"))
    ro.__cause__ = OSError(errno.EROFS, "ro")
    assert layoutdir.classify_write_failure(ro, platform="win32") == "read_only"


def test_persistent_transient_failure_reports_busy_not_read_only(env, writer_on, monkeypatch):
    client, _p, h = env
    monkeypatch.setattr(layoutdir.sys, "platform", "win32")
    monkeypatch.setattr(layoutdir, "RETRY_DELAYS", (0, 0))

    def denied(*a, **k):
        raise atomicio.AtomicWriteError("replace_failed", "d", Path("x")) from PermissionError(
            errno.EACCES, "d"
        )

    monkeypatch.setattr(layoutdir, "write", denied)
    r = _put(client, h, "d1", spec={})
    assert r.get_json()["project_layout"] == {"state": "busy"}
    assert _slot("d1").is_file()


@pytest.mark.skipif(sys.platform == "win32", reason="符号链接需要权限")
def test_symlinked_layout_directory_is_refused(env, writer_on, tmp_path):
    client, project, h = env
    outside = tmp_path / "outside"
    outside.mkdir()
    (project / "tavottofile" / "排版一.tavotto").symlink_to(outside, target_is_directory=True)
    r = _put(client, h, "d1", spec={"name": "排版一", "base": None})
    assert r.get_json()["project_layout"]["state"] == "refused"
    assert list(outside.iterdir()) == []


def test_history_lists_the_working_copy_when_the_local_slot_is_gone(env, writer_on):
    client, project, h = env
    first = _put(client, h, "d1", spec={}).get_json()["project_layout"]
    # 挪走 / 换电脑：本机槽位与会话状态都没了，只剩项目里的目录
    _slot("d1").unlink()
    items = client.get("/api/layout-session/project-history", headers=h).get_json()["items"]
    mine = [i for i in items if i["doc_id"] == "d1"]
    assert len(mine) == 1
    work = mine[0]["work"]
    assert work["name"] == first["name"] and work["revision"] == first["revision"]
    assert mine[0]["mode"] in ("node", "copy") and mine[0]["objects"] == 1


def test_history_has_no_working_copy_without_a_directory_layout(env):
    client, _p, h = env
    _put(client, h, "d1")
    items = client.get("/api/layout-session/project-history", headers=h).get_json()["items"]
    assert all("work" not in i for i in items)


@pytest.mark.skipif(
    sys.platform == "win32" or __import__("os").geteuid() == 0, reason="需要 POSIX 权限位且非 root"
)
def test_real_read_only_store_directory_is_read_only_and_slot_survives(env, writer_on):
    """真文件系统：`tavottofile/` 没有写权限时，暂存目录 `mkdir` 直接抛 PermissionError（不是 AtomicWriteError）——
    也要判成 read_only，而不是笼统的 failed（界面那行灰字靠它）。"""
    client, project, h = env
    store = project / "tavottofile"
    store.chmod(0o555)
    try:
        r = _put(client, h, "d1", spec={})
    finally:
        store.chmod(0o755)
    assert r.get_json()["project_layout"] == {"state": "read_only"}
    assert _slot("d1").is_file()
    assert not list(store.glob("*.tavotto"))


@pytest.mark.parametrize("phase", ["before_write", "retry", "fsync"])
def test_project_autosave_rechecks_the_original_version_on_publication(
    phase, env, writer_on, monkeypatch
):
    client, project, headers = env
    first = _put(client, headers, "d1", spec={}).get_json()["project_layout"]
    path = layoutdir.locate(project / "tavottofile", first["name"]).read_path
    assert path and atomicio.existing_revision(path) == first["revision"]
    theirs = atomicio.dumps_json(_doc(name="外部", updated=88))
    injected, calls = [], []
    write, sync = layoutdir.write, atomicio.os.fsync

    def other_editor():
        assert m.engine_doclock.holds_lock()
        path.write_bytes(theirs)
        injected.append(path.read_bytes())

    def compete(*args, **kwargs):
        calls.append(True)
        if not injected and phase != "fsync":
            other_editor()
            if phase == "retry":
                raise OSError(errno.EBUSY, "brief")
        return write(*args, **kwargs)

    def during_sync(fd):
        sync(fd)
        if phase == "fsync" and not injected and list(path.parent.glob("layout.json.*.tmp")):
            other_editor()

    monkeypatch.setattr(layoutdir, "RETRY_DELAYS", (0, 0))
    monkeypatch.setattr(layoutdir, "write", compete)
    monkeypatch.setattr(atomicio.os, "fsync", during_sync)
    reply = _put(
        client,
        headers,
        "d1",
        doc=_doc(objects=(OBJ, {**OBJ, "id": "mine"}), updated=2),
        spec={"name": first["name"], "base": first["revision"]},
        base_revision=atomicio.existing_revision(_slot("d1")),
    )
    assert injected == [theirs]
    assert len(calls) == (2 if phase == "retry" else 1)
    assert reply.status_code == 200
    assert json.loads(_slot("d1").read_bytes())["updatedAt"] == 2
    assert atomicio.existing_revision(_slot("d1")) == reply.get_json()["revision"]
    out = reply.get_json()["project_layout"]
    assert (out["state"], path.read_bytes() == theirs) == ("external_change", True)
    assert out["revision"] == out["summary"]["revision"] == atomicio.revision_of(theirs)
    assert out["summary"]["name"] == "外部"


def test_project_autosave_does_not_replay_a_published_body(env, writer_on, monkeypatch):
    client, project, headers = env
    first = _put(client, headers, "d1", spec={}).get_json()["project_layout"]
    path = layoutdir.locate(project / "tavottofile", first["name"]).read_path
    assert path
    calls = []
    sync = atomicio._fsync_dir

    def fail_once(directory):
        if directory == path.parent:
            calls.append(json.loads(path.read_bytes())["updatedAt"])
            if len(calls) == 1:
                raise atomicio.AtomicWriteError(
                    "dir_fsync_failed", "controlled", path
                ) from OSError(errno.EBUSY, "controlled")
        return sync(directory)

    monkeypatch.setattr(atomicio, "_fsync_dir", fail_once)
    monkeypatch.setattr(layoutdir, "RETRY_DELAYS", (0, 0))
    reply = _put(
        client,
        headers,
        "d1",
        doc=_doc(objects=(OBJ, {**OBJ, "id": "mine"}), updated=2),
        spec={"name": first["name"], "base": first["revision"]},
        base_revision=atomicio.existing_revision(_slot("d1")),
    )
    assert calls and calls[0] == 2
    assert json.loads(_slot("d1").read_bytes())["updatedAt"] == 2
    assert (len(calls), reply.status_code, reply.get_json()["project_layout"]["state"]) == (
        1,
        200,
        "failed",
    )


@pytest.mark.parametrize("sync_fails", [False, True])
def test_project_ambiguous_exchange_does_not_lose_the_recovery_notice(
    sync_fails, env, writer_on, monkeypatch
):
    client, project, headers = env
    first = _put(client, headers, "d1", spec={}).get_json()["project_layout"]
    path = layoutdir.locate(project / "tavottofile", first["name"]).read_path
    assert path and path.is_file()
    early = atomicio.dumps_json(_doc(name="before", updated=88))
    late = atomicio.dumps_json(_doc(name="after", updated=99))
    exchange, sync = atomicio._exchange_document, atomicio._fsync_dir
    publications, syncs = [], []

    def compete(src, dest):
        if dest != path:
            return exchange(src, dest)
        publications.append(True)
        path.write_bytes(early)
        retained = exchange(src, dest)
        path.write_bytes(late)
        return retained

    def fail(directory):
        if directory == path.parent:
            syncs.append(True)
            if sync_fails:
                raise atomicio.AtomicWriteError(
                    "dir_fsync_failed", "controlled", directory
                ) from OSError(errno.EBUSY, "controlled")
        sync(directory)

    monkeypatch.setattr(atomicio, "_exchange_document", compete)
    monkeypatch.setattr(atomicio, "_fsync_dir", fail)
    reply = _put(
        client,
        headers,
        "d1",
        doc=_doc(name="my copy", updated=2),
        spec={"name": first["name"], "base": first["revision"]},
        base_revision=atomicio.existing_revision(_slot("d1")),
    )
    assert publications == [True] and syncs == [True]
    assert reply.status_code == 200
    assert reply.get_json()["revision"] == atomicio.existing_revision(_slot("d1"))
    assert json.loads(_slot("d1").read_bytes())["updatedAt"] == 2
    assert path.read_bytes() == late
    (retained,) = path.parent.glob("recover-*.bak")
    assert retained.read_bytes() == early
    assert reply.get_json()["project_layout"] == {
        "state": "recovery_required",
        "name": first["name"],
        "base": first["revision"],
    }


def _transient():
    return atomicio.AtomicWriteError("replace_failed", "denied", Path("x"))


def test_first_save_retry_resumes_its_own_partial_publication(monkeypatch, tmp_path):
    """首次保存发布了目录、占位建失败（瞬时）：重试补占位，不能把自己写的 layout.json 当外部改动。"""
    monkeypatch.setattr(layoutdir, "classify_write_failure", lambda *_a, **_k: "transient")
    fired = []

    def hook(point):
        if point == "dir_published" and not fired:
            fired.append(1)
            raise _transient() from PermissionError(errno.EACCES, "denied")

    monkeypatch.setattr(layoutdir, "FAULT_HOOK", hook)
    doc = {"a": 1}
    rev = layoutdir.write_retrying(
        tmp_path, "n", doc, expected=atomicio.ExpectedRevision(None), sleep=lambda _d: None
    )
    assert fired and rev == atomicio.revision_of(atomicio.dumps_json(doc, indent=1))
    assert layoutdir.locate(tmp_path, "n").state == layoutdir.DIR
    assert (tmp_path / "n.json").is_file()


def test_first_save_retry_does_not_adopt_a_newer_external_revision(monkeypatch, tmp_path):
    monkeypatch.setattr(layoutdir, "classify_write_failure", lambda *_a, **_k: "transient")

    def hook(point):
        if point == "dir_published":
            (tmp_path / "n.tavotto" / "layout.json").write_bytes(b'{"other": true}')
            raise _transient() from PermissionError(errno.EACCES, "denied")

    monkeypatch.setattr(layoutdir, "FAULT_HOOK", hook)
    with pytest.raises(atomicio.RevisionChanged):
        layoutdir.write_retrying(
            tmp_path, "n", {"a": 1}, expected=atomicio.ExpectedRevision(None), sleep=lambda _d: None
        )
    assert (tmp_path / "n.tavotto" / "layout.json").read_bytes() == b'{"other": true}'
