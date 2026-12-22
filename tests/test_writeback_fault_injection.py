# ruff: noqa: F811 — pytest 夹具按名注入，参数名与导入的夹具同名是有意的
"""写入事务的故障注入矩阵（ADR 0244 第二期 F 类）：脚本写回（ADR 0094）与排版 / 项目保存。

夹具与五条统一断言在 `support/faultkit.py`；这里只负责「把真实入口接上去、每个注入阶段一条」。
已有的单点用例（test_write_back.py / test_document_persistence.py）保留——它们钉具体的错误码与文案，
本文件钉的是**同一条规则在每个阶段都成立**：原件字节完整 / 没报成功 / 撤故障后能重做 / 重开状态一致 /
部分成功如实报告。新入口（捕获、导出、AI 应用……）照 `run_fault_case` 的签名加参数化即可。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from support.faultkit import FaultInjector, Outcome, enospc, run_fault_case
from tavotto import app as m
from tavotto.engine import atomicio, layoutdir
from tavotto.engine.pool import WorkerError
from test_write_back import (  # noqa: F401 — client 是 pytest 夹具
    _figs,
    _leftovers,
    _pair,
    _use,
    client,
)

# =============================== 脚本写回（ADR 0094） ===============================
#: 写回的备份不是「原件」，而是产物：快照时跳过（备份目录里的东西另有 `_backup_files` 断言）。
_BACKUPS = ("original_backups", "tavottofile")


def _wb_setup(client, tmp_path, monkeypatch):
    figs = _figs(tmp_path)
    hot, fresh = _pair(figs, tmp_path)
    discarded = _use(monkeypatch, hot, fresh)
    return figs, fresh, discarded


def _wb_attempt(client):
    def call() -> Outcome:
        r = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
        return Outcome(ok=r.status_code == 200, body={**r.get_json(), "_status": r.status_code})

    return call


def _baked(figs: Path) -> dict:
    return m.load_baked(m.PROJECTS[m._project_id(figs.resolve())])


# Windows 上 `atomicio._fsync_dir` 打不开目录就直接返回（那里本就没有目录 fsync 这一步），
# 注入的故障永远不会触发——与 test_write_back.py 的同类用例一样在 Windows 上跳过。
_NO_DIR_FSYNC = pytest.mark.skipif(
    sys.platform == "win32", reason="Windows 上打不开目录，没有目录 fsync 这一步"
)

#: (阶段, 第几次命中, 失败落在哪个目标, 期望)——对应事务 prepare→verify→commit 的每一处
_WB_CASES = [
    # verify：一次性 worker 导出 PDF / PNG 时崩溃（staging 已写下半成品）
    pytest.param("export", 1, "pdf", "rolled_back", id="verify-export-pdf"),
    pytest.param("export", 1, "png", "rolled_back", id="verify-export-png"),
    # commit 前半：备份拷贝 / 备份与 staging 的 fsync（任何原件都还没动）
    pytest.param("backup_copy", 1, None, "rolled_back", id="backup-copy-1st"),
    pytest.param("backup_copy", 2, None, "rolled_back", id="backup-copy-2nd"),
    pytest.param("fsync_file", 1, None, "rolled_back", id="fsync-backup-1st"),
    pytest.param("fsync_file", 2, None, "rolled_back", id="fsync-staging-1st"),
    pytest.param("fsync_file", 4, None, "rolled_back", id="fsync-staging-2nd"),
    pytest.param(
        "fsync_dir", 1, None, "rolled_back", id="fsync-dir-before-replace", marks=_NO_DIR_FSYNC
    ),
    # commit 替换：第 1 个就失败 / 第 2 个失败（第 1 个必须从备份回滚）
    pytest.param("replace", 1, "Fig1.pdf", "rolled_back", id="replace-1st"),
    pytest.param("replace", 1, "Fig1.png", "rolled_back", id="replace-2nd-rolls-1st-back"),
]


@pytest.mark.parametrize(("stage", "nth", "match", "expect"), _WB_CASES)
def test_write_back_fault_at_every_stage(client, tmp_path, monkeypatch, stage, nth, match, expect):
    figs, fresh, discarded = _wb_setup(client, tmp_path, monkeypatch)
    inj = FaultInjector(monkeypatch)
    if stage == "export":  # 自定义阶段：挂在 verify 段一次性 worker 的 export 上，key = 格式
        inj.hook("export", fresh, "export", key=lambda *a, **k: k.get("fmt") or a[3])

    def report(outcome: Outcome) -> None:
        # ⑤ 如实报告：走到 409，且「仍处于已换掉状态的文件」为空（回滚成功）
        body = outcome.body
        assert isinstance(body, dict), f"入口把异常直接抛成了 500：{body!r}"
        assert body["_status"] == 409, body  # 写回事务任一环失败一律 409（不是 500）
        assert m.load_baked(m.PROJECTS[m._project_id(figs.resolve())]) == {}, "失败不许入账"
        assert body.get("updated", []) == []
        assert body.get("rollback_failed", []) == []
        assert discarded, "一次性 worker 必须被回收"

    def reopen(phase: str) -> None:
        # ④ 重开（重新打开项目）后：磁盘状态与登记一致
        m.reset_projects()
        m.open_project(str(figs))
        if phase == "after_fault":
            assert (figs / "Fig1.pdf").read_bytes() != b"NEW-pdf"
            assert _baked(figs) == {}
        else:
            assert (figs / "Fig1.pdf").read_bytes() == b"NEW-pdf"
            assert (figs / "Fig1.png").read_bytes() == b"NEW-png"
            assert _baked(figs)["Fig1"]["versions"], "成功才入账"

    run_fault_case(
        inj,
        stage=stage,
        root=figs,
        exclude=_BACKUPS,
        attempt=_wb_attempt(client),
        retry=_wb_attempt(client),
        reopen=reopen,
        report=report,
        # verify 段的失败是 worker 协议错误（子进程崩 / 超时 / 缺依赖），其余阶段是文件系统错误
        exc=WorkerError("injected: worker crashed", "") if stage == "export" else enospc(),
        nth=nth,
        match=match,
        expect=expect,
    )
    assert _leftovers(figs) == []


@_NO_DIR_FSYNC
def test_write_back_dir_fsync_after_replace_still_succeeds_and_keeps_both_new(
    client, tmp_path, monkeypatch
):
    """replace 之后目录项落盘失败：合同是照常成功、记 ERROR、绝不回滚半边（committed_ok）。"""
    figs, fresh, _ = _wb_setup(client, tmp_path, monkeypatch)
    inj = FaultInjector(monkeypatch)

    def both_replaced() -> bool:
        return (figs / "Fig1.png").read_bytes() == b"NEW-png"

    def report(outcome: Outcome) -> None:
        assert sorted(outcome.body["updated"]) == ["Fig1.pdf", "Fig1.png"]
        assert (figs / "Fig1.pdf").read_bytes() == b"NEW-pdf", "已换的不许被回滚成旧的"

    def reopen(phase: str) -> None:
        m.reset_projects()
        m.open_project(str(figs))
        assert (figs / "Fig1.pdf").read_bytes() == b"NEW-pdf"
        assert (figs / "Fig1.png").read_bytes() == b"NEW-png"

    run_fault_case(
        inj,
        stage="fsync_dir",
        root=figs,
        exclude=_BACKUPS,
        attempt=_wb_attempt(client),
        retry=_wb_attempt(client),
        reopen=reopen,
        report=report,
        when=both_replaced,
        expect="committed_ok",
    )


# ============================ 排版保存（/api/layouts/<name>） ============================
_DOC_OLD = {
    "schema": 3,
    "project": {"id": "p", "name": "old"},
    "canvases": [
        {"id": "c1", "name": "Fig 1", "page": {"w": 10, "h": 10}, "objects": [], "guides": []}
    ],
    "activeCanvasId": "c1",
    "createdAt": 0,
    "updatedAt": 1,
}
_DOC_NEW = {**_DOC_OLD, "project": {"id": "p", "name": "new"}, "updatedAt": 2}

_LAYOUT_CASES = [
    pytest.param("tmp_write", "rolled_back", id="tmp-write"),
    pytest.param("fsync_file", "rolled_back", id="fsync-file"),
    pytest.param("replace", "rolled_back", id="replace"),
    # replace 已成功、目录项没落盘：入口如实报失败（不能报成功让前端删掉本机兜底副本），且正文是完整的某一版
    pytest.param(
        "fsync_dir", "committed_failed", id="fsync-dir-after-replace", marks=_NO_DIR_FSYNC
    ),
]


@pytest.fixture
def layout_client(tmp_path, monkeypatch):
    m.reset_projects()
    monkeypatch.setattr(m, "LAYOUT_DIR", tmp_path / "data_layouts")
    monkeypatch.setattr(m, "AUTOSAVE_DIR", tmp_path / "data_layouts" / "_autosave")
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "userdata"))
    m.app.config["TESTING"] = True
    yield m.app.test_client()
    m.reset_projects()


@pytest.mark.parametrize(("stage", "expect"), _LAYOUT_CASES)
def test_layout_save_fault_at_every_stage(layout_client, tmp_path, monkeypatch, stage, expect):
    root = tmp_path / "data_layouts"
    assert layout_client.post("/api/layouts/主图", json=_DOC_OLD).status_code == 200
    inj = FaultInjector(monkeypatch)

    def save() -> Outcome:
        r = layout_client.post("/api/layouts/主图", json=_DOC_NEW)
        return Outcome(ok=r.status_code == 200, body=r.get_json())

    def loaded() -> dict:
        r = layout_client.get("/api/layouts/主图")
        assert r.status_code == 200, r.get_json()
        return r.get_json()

    def report(outcome: Outcome) -> None:
        body = outcome.body
        assert body.get("ok") is not True
        assert str(tmp_path) not in json.dumps(body, ensure_ascii=False), "错误体不含本机路径"

    def reopen(phase: str) -> None:
        doc = loaded()  # 读得回来 = 不是截断文件
        if phase == "after_retry":
            assert doc == _DOC_NEW
        elif expect == "rolled_back":
            assert doc == _DOC_OLD
        else:
            assert doc in (_DOC_OLD, _DOC_NEW)

    run_fault_case(
        inj,
        stage=stage,
        root=root,
        exclude=("_autosave", "_versions"),
        attempt=save,
        retry=save,
        reopen=reopen,
        report=report,
        exc=enospc(),
        match="主图.json" if stage in ("tmp_write", "replace") else None,
        # 目录 fsync：只在 replace 之后的那一次（正文已换成新版）才算
        when=(
            (lambda: json.loads((root / "主图.json").read_text(encoding="utf-8")) == _DOC_NEW)
            if stage == "fsync_dir"
            else None
        ),
        expect=expect,
    )


# ========================== 项目内排版保存（?target=project） ==========================
_PROJECT_CASES = [*_LAYOUT_CASES]
if sys.platform != "win32":  # 只有 POSIX 在交换前先把临时文件挪到保留名
    _PROJECT_CASES.append(pytest.param("prepare", "rolled_back", id="prepare-exchange"))


@pytest.mark.parametrize(
    ("stage", "expect"),
    [*_PROJECT_CASES, pytest.param("manifest", "committed_ok", id="replace-manifest-hint")],
)
def test_project_layout_save_fault_at_every_stage(tmp_path, monkeypatch, stage, expect):
    _check_project_save(tmp_path, monkeypatch, stage, expect, directory=True)


@pytest.mark.parametrize(("stage", "expect"), _PROJECT_CASES)
def test_single_file_project_save_fault_at_every_stage(tmp_path, monkeypatch, stage, expect):
    _check_project_save(tmp_path, monkeypatch, stage, expect, directory=False)


def _check_project_save(tmp_path, monkeypatch, stage, expect, *, directory):
    m.reset_projects()
    monkeypatch.setenv(layoutdir.WRITER_ENV, "1" if directory else "0")
    monkeypatch.setattr(m, "LAYOUT_DIR", tmp_path / "data_layouts")
    monkeypatch.setattr(m, "AUTOSAVE_DIR", tmp_path / "data_layouts" / "_autosave")
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "userdata"))
    m.app.config["TESTING"] = True
    client = m.app.test_client()
    project = tmp_path / "proj"
    project.mkdir()
    pj = m.open_project(str(project))["id"]
    hdr = {"X-Tavotto-Project": pj}
    url = "/api/layouts/排版一?target=project"
    try:
        first = client.post(url + "&base_revision=" + m.REVISION_ABSENT, json=_DOC_OLD, headers=hdr)
        assert first.status_code == 200, first.get_json()
        rev = first.get_json()["revision"]
        logical = project / first.get_json()["file"]
        loc = layoutdir.locate(logical.parent, logical.stem)
        target = loc.layout_file if directory else logical
        assert loc.read_path == target
        if stage == "manifest":
            manifest = loc.directory / layoutdir.MANIFEST_FILE
            manifest_before = manifest.read_bytes()
        inj = FaultInjector(monkeypatch)
        if stage == "replace":
            # 正文交换不经过 os.replace。只拦 os.replace 在 Windows 上会误击
            # 后写的清单提示，在 POSIX 上会误击交换前暂存。
            def exchange_key(src, dest):
                assert dest == target
                assert json.loads(src.read_bytes()) == _DOC_NEW
                assert json.loads(dest.read_bytes()) == _DOC_OLD
                return dest.name

            inj.hook("replace", atomicio, "_exchange_document", key=exchange_key)

        def save() -> Outcome:
            r = client.post(url + f"&base_revision={rev}", json=_DOC_NEW, headers=hdr)
            return Outcome(ok=r.status_code == 200, body=r.get_json())

        def loaded() -> dict:
            r = client.get("/api/layouts/排版一", headers=hdr)
            assert r.status_code == 200, r.get_json()
            return r.get_json()

        def report(outcome: Outcome) -> None:
            if stage == "manifest":
                assert outcome.body["revision"] == atomicio.revision_of(target.read_bytes())
                assert manifest.read_bytes() == manifest_before
                return
            assert outcome.body.get("ok") is not True
            assert str(tmp_path) not in json.dumps(outcome.body, ensure_ascii=False)

        def reopen(phase: str) -> None:
            doc = loaded()
            if phase == "after_retry" and stage == "manifest":
                current = json.loads(manifest.read_bytes())
                assert current["layout_revision"] == atomicio.revision_of(target.read_bytes())
            if phase == "after_retry" or stage == "manifest":
                assert doc == _DOC_NEW
            elif expect == "rolled_back":
                assert doc == _DOC_OLD
            else:
                assert doc in (_DOC_OLD, _DOC_NEW)

        def new_is_on_disk() -> bool:
            return json.loads(target.read_bytes()) == _DOC_NEW

        match = {
            "tmp_write": target.name,
            "replace": target.name,
            "manifest": layoutdir.MANIFEST_FILE,
            "prepare": "recover-",
        }
        run_fault_case(
            inj,
            stage="replace" if stage in ("manifest", "prepare") else stage,
            match=match.get(stage),
            root=project,
            attempt=save,
            retry=lambda: _retry_fresh(client, url, hdr, loaded),
            reopen=reopen,
            report=report,
            exc=enospc(),
            when=new_is_on_disk if stage == "fsync_dir" else None,
            expect=expect,
        )
    finally:
        m.reset_projects()


def _retry_fresh(client, url, hdr, loaded) -> Outcome:
    """重试：用磁盘上**现在**的修订号作基线（前端失败后重读再存的做法）。"""
    cur = client.get("/api/layouts/排版一", headers=hdr)
    rev = cur.headers.get("X-Tavotto-Revision") or cur.headers.get("ETag")
    q = url + (f"&base_revision={rev}" if rev else "")
    r = client.post(q, json=_DOC_NEW, headers=hdr)
    return Outcome(ok=r.status_code == 200, body=r.get_json())
