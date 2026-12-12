# ruff: noqa: F811, F401 - `api` / `_adapter_registration_is_cleaned` 是从别的测试文件导入的 fixture
"""「让 AI 整理数据」对关联的外部数据文件夹（`@data/…`）里的文件（ADR 0178 修订 2026-12-10、ADR 0215 修订）。

判据的主语：

* 「外部只读」量的是关联文件夹整棵树在 发起 → 试跑 → 采用 → 出图 → 提交 之前与之后逐字节相等；整理脚本与整理后的表落在**项目**的 `tavotto_figures/`；
* 「读白名单」量的是交给受限子进程的 `read_allow`：文件只有被整理的那一个，根里没有关联文件夹也没有它的上级；脚本读同一文件夹里的别的文件 = 被拦、判失败；
* 「越界挡住」量的是结局：符号链接逃逸、`..`、没有关联 / 关联失效，一律 400 `prepare_source_invalid`；
* 「不外发绝对路径」量的是模型**看到的全部内容**（首条消息、每一次请求的历史、工具结果）与落进候选 / 项目里的文本里，找不到金丝雀用户名与关联文件夹的真实位置。
全程假模型，绝不调真模型。
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

from tavotto.engine import ai_data_prepare as dp, datalink
from tavotto.engine.fixtools import trial
from test_ai_data_prepare import GOOD, RAW, Spy, call, turn
from test_ai_data_prepare_api import (  # noqa: F401 - fixture
    _adapter_registration_is_cleaned,
    api,
    post,
    use_model,
)
from test_ai_data_prepare_figure import (  # noqa: F401 - fixture
    _dirs,
    commit,
    needs_worker,
    propose,
    state_of,
    tree,
)

pytestmark = pytest.mark.skipif(os.name == "nt", reason="符号链接用例在 Windows 上要权限")

CANARY = "canary-user-7f3a"
LABEL = "@data/run1.log"
#: 试图把真实路径带出来的脚本：把源文件路径打到 stdout 与 stderr（模型能看到的试跑输出）
LEAKY = GOOD.replace(
    "src, dst = sys.argv[1], sys.argv[2]\n",
    'src, dst = sys.argv[1], sys.argv[2]\nprint("SRC", src, file=sys.stderr)\nprint("SRC", src)\n',
    1,
)
assert LEAKY != GOOD


class Recording(Spy):
    """剧本模型 + 记下发给它的一切：每次请求的整份历史与系统提示。"""

    def __init__(self, turns):
        super().__init__(turns)
        self.sent: list[str] = []

    def complete(self, *, history, **kw):
        self.sent.append(repr(kw) + repr(history))
        return super().complete(history=history, **kw)


@pytest.fixture
def ext(tmp_path, api):
    """项目之外的数据文件夹：路径里带金丝雀用户名；里面一份整理对象与一份旁边的「别的文件」。"""
    d = tmp_path / CANARY / "run1"
    d.mkdir(parents=True)
    (d / "run1.log").write_text(RAW, encoding="utf-8", newline="")
    (d / "neighbor.csv").write_text("secret,1\n", encoding="utf-8")
    _m, client, _figs, _state = api
    assert client.post("/api/ai/data-link", json={"path": str(d)}).status_code == 200
    return d


def start(client, monkeypatch, model, data=LABEL):
    use_model(monkeypatch, model)
    return post(client, "/api/ai/data-prepare/start", {"data": data})


def snapshot(base: Path) -> dict:
    return {
        p.relative_to(base).as_posix(): (
            (p.read_bytes(), p.stat().st_mtime_ns) if p.is_file() else None
        )
        for p in sorted(base.rglob("*"))
    }


def script_of(finish_plot=None):
    args = {"summary": "done"} if finish_plot is None else {"summary": "done", "plot": finish_plot}
    return [turn(call("create_file", content=GOOD)), turn(call("finish", **args))]


# =========================================================================== 整条流水
@needs_worker
def test_linked_file_runs_prepare_adopt_and_figure_without_writing_the_external_folder(
    api, ext, monkeypatch
):
    _m, client, figs, _state = api
    before_ext = snapshot(ext)
    before_proj = tree(figs)
    out = start(
        client,
        monkeypatch,
        Recording(
            [
                turn(call("sample_file", path=f"source/{LABEL}", mode="head")),
                *script_of({"y": ["temp_c"], "x": "time_s"}),
            ]
        ),
    ).get_json()
    assert out["state"] == "ready", out
    sid = out["sid"]
    assert snapshot(ext) == before_ext, "发起与试跑没有往关联文件夹写任何东西"

    r = client.post("/api/ai/data-figure/propose", json={"prepared": sid, "render": "lazy"})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["kind"] == "candidates"
    assert body["prepared"]["source_sha256"] == hashlib.sha256(RAW.encode()).hexdigest()
    assert snapshot(ext) == before_ext
    first = body["items"][0]
    assert client.get(first["thumbnail_url"]).status_code == 200

    c = commit(client, body["session"], first["id"])
    res = c.get_json()
    assert c.status_code == 200 and res["task"]["outcome"] == "completed", res
    assert res["data_check"] == "verified"
    # 外部只读：整棵树逐字节、逐 mtime 不变；一切新文件都在项目的 `tavotto_figures/`
    assert snapshot(ext) == before_ext
    figures = figs / "tavotto_figures"
    names = sorted(p.name for p in figures.iterdir())
    assert "run1_prepare.py" in names and "run1_prepared.csv" in names
    assert res["script"].startswith("tavotto_figures/")
    assert res["prepared"]["table"] == "tavotto_figures/run1_prepared.csv"
    assert not (ext / "tavotto_figures").exists()
    # 项目里别的文件没变（新增三样 + 注册表登记）
    after = tree(figs)
    for rel, data in before_proj.items():
        if rel != "tavotto_registry.json":
            assert after[rel] == data, rel
    # 整理后的表头只写文件名与 sha256；画图脚本读项目里的那张表
    table = (figures / "run1_prepared.csv").read_text(encoding="utf-8")
    assert table.startswith("# tavotto-prepared table")
    assert f"# source_sha256: {hashlib.sha256(RAW.encode()).hexdigest()}" in table
    assert CANARY not in table
    script = (figs / res["script"]).read_text(encoding="utf-8")
    assert "../tavotto_figures/run1_prepared.csv" in script and CANARY not in script
    assert state_of(client, sid) == "adopted"
    # 数据变了（核对 sha256）：采用之后外部原件被改，再出备选仍用已采用的表（不重读原件），原件身份核对只在采用前
    (ext / "run1.log").write_text(RAW + "x\n", encoding="utf-8")
    assert snapshot(ext) != before_ext


@needs_worker
def test_a_second_figure_after_adoption_reuses_the_table_inside_the_project(api, ext, monkeypatch):
    _m, client, figs, _state = api
    sid = start(
        client, monkeypatch, Recording(script_of({"y": ["temp_c"], "x": "time_s"}))
    ).get_json()["sid"]
    body = client.post(
        "/api/ai/data-figure/propose", json={"prepared": sid, "render": "lazy"}
    ).get_json()
    assert commit(client, body["session"], body["items"][0]["id"]).status_code == 200
    again = client.post(
        "/api/ai/data-figure/propose", json={"prepared": sid, "render": "lazy"}
    ).get_json()
    assert again["kind"] == "candidates"
    second = commit(client, again["session"], again["items"][0]["id"]).get_json()
    assert second["task"]["outcome"] == "completed", second
    assert second["prepared"]["reused_table"] is True
    assert second["script"].startswith("tavotto_figures/")


# =========================================================================== 读白名单
def test_the_restricted_process_may_read_only_the_one_external_file(api, ext, monkeypatch):
    _m, client, figs, _state = api
    seen: list[dict] = []
    real_run = trial.run_python

    def spy(*a, **kw):
        if kw.get("read_allow", {}).get("files"):
            seen.append(kw["read_allow"])
        return real_run(*a, **kw)

    monkeypatch.setattr(trial, "run_python", spy)
    out = start(client, monkeypatch, Recording(script_of())).get_json()
    assert out["state"] == "ready", out
    assert seen, "试跑用的读白名单没有被捕获"
    target = os.path.realpath(ext / "run1.log")
    for allow in seen:
        assert allow["files"] == [target]
        for root in allow["roots"]:
            # 白名单里没有关联文件夹，也没有它的任何上级
            assert not os.path.realpath(ext).startswith(os.path.realpath(root).rstrip("/") + "/")
            assert os.path.realpath(root) != os.path.realpath(ext)


def test_a_script_reading_a_neighbor_in_the_linked_folder_is_blocked(api, ext, monkeypatch):
    _m, client, figs, _state = api
    nosy = GOOD.replace(
        "src, dst = sys.argv[1], sys.argv[2]\n",
        "src, dst = sys.argv[1], sys.argv[2]\n"
        "import os\n"
        "open(os.path.join(os.path.dirname(src), 'neighbor.csv')).read()\n",
        1,
    )
    out = start(
        client,
        monkeypatch,
        Recording([turn(call("create_file", content=nosy)), turn(call("finish", summary="done"))]),
    ).get_json()
    assert out["state"] != "ready", out


# =========================================================================== 越界与失效
def test_symlink_escape_and_bad_labels_are_refused_with_the_same_code(
    api, ext, tmp_path, monkeypatch
):
    _m, client, figs, _state = api
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.log").write_text(RAW, encoding="utf-8")
    (ext / "escape.log").symlink_to(outside / "secret.log")
    (ext / "sub").symlink_to(outside, target_is_directory=True)
    for label in (
        "@data/escape.log",
        "@data/sub/secret.log",
        "@data/../outside/secret.log",
        "@data/missing.log",
        "@data/neighbor.csv/../../x",
    ):
        r = start(client, monkeypatch, Recording(script_of()), data=label)
        assert r.status_code == 400, (label, r.get_json())
        assert r.get_json()["code"] == "prepare_source_invalid", label


def test_no_link_or_a_broken_link_is_refused_not_stuck(api, tmp_path, ext, monkeypatch):
    _m, client, figs, _state = api
    client.delete("/api/ai/data-link")
    r = start(client, monkeypatch, Recording(script_of()))
    assert r.status_code == 400 and r.get_json()["code"] == "prepare_source_invalid"


def test_a_link_that_went_stale_is_refused_with_the_stable_code(api, ext, monkeypatch):
    _m, client, figs, _state = api
    stash = ext.parent / "moved"
    ext.rename(stash)
    r = start(client, monkeypatch, Recording(script_of()))
    assert r.status_code == 400 and r.get_json()["code"] == "prepare_source_invalid"


def test_credential_shaped_names_are_still_refused_in_the_linked_folder(api, ext, monkeypatch):
    _m, client, figs, _state = api
    (ext / ".env").write_text("TOKEN=1\n", encoding="utf-8")
    (ext / "id_rsa").write_text("not a key\n", encoding="utf-8")
    (ext / "password.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    for name in (".env", "id_rsa", "password.csv"):
        r = start(client, monkeypatch, Recording(script_of()), data=f"@data/{name}")
        assert r.status_code == 400, name


# =========================================================================== 不外发绝对路径
def test_nothing_sent_to_the_model_or_kept_in_the_candidate_carries_an_absolute_path(
    api, ext, tmp_path, monkeypatch
):
    _m, client, figs, _state = api
    model = Recording(
        [
            turn(call("sample_file", path=f"source/{LABEL}", mode="head")),
            turn(call("create_file", content=LEAKY)),
            turn(call("run_python", source=LABEL)),
            turn(call("finish", summary="done")),
        ]
    )
    out = start(client, monkeypatch, model).get_json()
    assert out["state"] == "ready", out
    sent = "\n".join(model.sent)
    results = "\n".join(repr(r) for turns in model.seen for r in turns)
    for blob in (sent, results):
        assert CANARY not in blob
        assert str(ext) not in blob and os.path.realpath(ext) not in blob
        assert str(tmp_path) not in blob
    assert "SRC" in results, "脚本打出了路径，模型只该看到占位后的标签"
    assert f"source/{LABEL}" in results
    # 会话的对话记录（给界面与反馈包的那份）同样没有
    got = client.get(f"/api/ai/data-prepare/{out['sid']}/transcript")
    assert got.status_code == 200
    talk = got.get_data(as_text=True)
    assert CANARY not in talk
    cand = dp.PREPARE_DIR
    for p in cand.rglob("*"):
        if p.is_file() and p.name in ("prepare.py", "meta.json"):
            text = p.read_text(encoding="utf-8", errors="replace")
            assert CANARY not in text.replace('"project"', ""), p


# =========================================================================== 换文件夹：同名文件是另一份数据
def test_sessions_of_the_old_folder_are_not_picked_up_by_a_same_named_file(
    api, ext, tmp_path, monkeypatch
):
    """换了关联文件夹，`@data/run1.log` 指向另一份数据：旧会话不能再被接回 / 读到，新文件能重新起；重选同一个文件夹不作废。"""
    m, client, figs, _state = api
    sessions = m.engine_ai_data_prepare_session.SESSIONS
    sid = start(client, monkeypatch, Recording(script_of())).get_json()["sid"]
    scope = sessions._by_id[sid].scope
    assert state_of(client, sid) == "ready"
    assert client.post("/api/ai/data-link", json={"path": str(ext)}).status_code == 200
    assert sessions.find_live(scope, LABEL)["sid"] == sid, "同一个文件夹再选一次：会话还在"

    other = tmp_path / "run2"
    other.mkdir()
    (other / "run1.log").write_text(RAW + "9,9\n", encoding="utf-8", newline="")
    assert client.post("/api/ai/data-link", json={"path": str(other)}).status_code == 200
    assert sessions.find_live(scope, LABEL) is None
    assert client.get(f"/api/ai/data-prepare/{sid}").status_code == 404
    assert start(client, monkeypatch, Recording(script_of())).get_json()["sid"] != sid


def test_unlinking_detaches_running_sessions_and_leaves_project_ones(api, ext):
    m, client, figs, _state = api
    ps = m.engine_ai_data_prepare_session
    scope = client.get("/api/project").get_json()["id"]
    py = sys.executable
    linked = ps.PrepareJob(
        sid="a" * 12, scope=scope, project_root=figs, source_rel=LABEL, python=py
    )
    own = ps.PrepareJob(
        sid="b" * 12, scope=scope, project_root=figs, source_rel="mine.log", python=py
    )
    ps.SESSIONS._by_id.update({linked.sid: linked, own.sid: own})
    assert client.delete("/api/ai/data-link").status_code == 200
    assert linked.detached and linked.cancel_requested, "在跑的旧会话：请求取消、对外不可见"
    assert not own.detached and not own.cancel_requested, "项目自己的数据不受影响"
    linked.state = own.state = ps.STATE_CANCELLED  # 收场后由清理摘掉，不占名额
    with ps.SESSIONS._lock:
        ps.SESSIONS._sweep_locked()
    assert linked.sid not in ps.SESSIONS._by_id and own.sid in ps.SESSIONS._by_id
