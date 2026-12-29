# ruff: noqa: F811 - `sc` / `plan_env` 是从脚本方案用例导入的 fixture，用例参数同名
"""脚本方案带参考图（ADR 0243 §七 28，第一期第 11 项的遗留收口）。

判据的主语：
* 首轮把暂存的图**移**进方案自己的私有目录（`cache/change_plan_attachments/<项目>/<方案 id>/`），之后接力各轮、追加（supersede）、
  批注重改 / 继续完成都从那里取同一组文件；不在候选目录、不在用户项目里；
* 每轮交给桥的附件集合 = 用户这次附的那几张，不多不少，路径都在方案私有目录内；
* 校验与 `/api/ai/run` 同一套（`valid_ids` + `materialize`：形状不对 / 超过 6 个 / 暂存里找不到的静默跳过）；
* 方案放弃 / 过期 / 项目关闭 / 被新一代替代时目录一起删；旧方案没有目录读回不报错；不附图时与改动前逐字节一致（不传 `attachment_files`）。
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

from tavotto.engine import ai_attachments, ai_bridge, ai_figure_edit, changeplan as cp
from tests.test_changeplan_script import (  # noqa: F401
    NEW,
    SCRIPT,
    _cut,
    _script_post,
    bridge,
    plan_env,
    sc,
    wait,
)
from tests.test_changeplan_script_revise import (  # noqa: F401
    NEWER,
    _dynamic_outcome,
    _revise,
    licensed,
)
from tests.test_changeplan_supersede import BLOCK, _install, _supersede, _until

PNG_A = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360f8cfc0f01f0005000201a5f645400000000049454e44ae426082"
)
PNG_B = PNG_A + b"\x00"  # 内容不同的另一张（魔数仍是 PNG）


def _stage(name="ref.png", raw=PNG_A) -> str:
    return ai_attachments.stage(raw, name)["id"]


def _files_of(kw) -> list[Path]:
    return list(kw.get("attachment_files") or [])


def _dir_of(plan_id: str) -> Path:
    (hit,) = list(cp.attach_root().glob(f"*/{plan_id}"))
    return hit


def _post(client, ids, **over):
    return _script_post(client, attachments=ids, **over)


def _ok(resp):
    assert resp.status_code == 202, resp.get_json()
    return resp.get_json()["plan_id"]


def _disk(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()
    }


# --------------------------------------------------------------------------- 出方案：附件进私有目录、应用前磁盘零改动
def test_script_plan_with_refs_moves_them_into_the_plan_private_dir(sc):
    m, client, figs, state = sc
    before = _disk(figs)
    a, b = _stage("a.png", PNG_A), _stage("b.png", PNG_B)
    pid = _ok(_post(client, [a, b]))
    out = wait(client, pid)
    assert out["state"] == "ready", out
    (_agent, _script, _prompt, kw) = state["runs"][-1]
    files = _files_of(kw)
    mine = _dir_of(pid)
    assert [p.name for p in files] == ["a.png", "b.png"]
    assert all(p.parent == mine for p in files), "路径都在这份方案的私有目录里"
    assert files[0].read_bytes() == PNG_A and files[1].read_bytes() == PNG_B
    assert not list(ai_attachments.staged_dir().glob("*")), "暂存的原件被移走了（只留一份）"
    assert _disk(figs) == before, "应用之前用户项目磁盘零改动（脚本与目录都没变）"
    cand_root = ai_figure_edit.CANDIDATE_DIR.resolve()
    assert cand_root not in mine.resolve().parents and figs.resolve() not in mine.resolve().parents


def test_no_refs_means_nothing_extra_is_passed(sc):
    _m, client, _figs, state = sc
    assert wait(client, _ok(_script_post(client)))["state"] == "ready"
    assert "attachment_files" not in state["runs"][-1][3], "不附图 = 与改动前逐字节一致"
    assert not cp.attach_root().exists() or not list(cp.attach_root().rglob("*.png"))


# --------------------------------------------------------------------------- 校验与 /api/ai/run 同一套
def test_same_validation_as_the_direct_route(sc):
    _m, client, _figs, state = sc
    good = _stage("ok.png")
    missing = "0" * 32  # 暂存里没有（过期 / 已删）
    ids = [
        "not-an-id",
        7,
        missing,
        good,
        good,
    ]  # 形状不对 / 重复 / 找不到：与 `/api/ai/run` 一样静默跳过
    wait(client, _ok(_post(client, ids)))
    assert [p.name for p in _files_of(state["runs"][-1][3])] == ["ok.png"]
    # 不是列表 = 当没附
    wait(client, _ok(_post(client, "x", client_request_id="req-notlist-1")))
    assert "attachment_files" not in state["runs"][-1][3]


def test_more_than_the_cap_keeps_only_the_first_six(sc):
    _m, client, _figs, state = sc
    ids = [_stage(f"p{i}.png", PNG_A + bytes([i])) for i in range(9)]
    wait(client, _ok(_post(client, ids)))
    assert len(_files_of(state["runs"][-1][3])) == ai_attachments.MAX_FILES


def test_stage_itself_still_rejects_bad_files_with_the_same_codes():
    with pytest.raises(ai_attachments.AttachmentError) as e:
        ai_attachments.stage(b"", "x.png")
    assert e.value.code == "attachment_empty"
    with pytest.raises(ai_attachments.AttachmentError) as e:
        ai_attachments.stage(
            b"\x89PNG\r\n\x1a\n" + b"0" * (ai_attachments.MAX_IMAGE_BYTES + 1), "x.png"
        )
    assert e.value.code == "attachment_too_large"


_BASE = {
    "id": "Kin.pdf",
    "patches": [],
    "source": "assistant",
    "instruction": "改",
    "mode": "script",
    "connection": "conn1",
}


@pytest.mark.parametrize(
    "over",
    [
        {"mode": None},  # 图内方案不收
        {"source": "review", "mode": None, "share_id": "s1", "instruction": None},  # 审阅来源不收
        {"attachments_from": "a" * 24},  # 两种来源不能同时给
        {"attachments": None, "attachments_from": "nope"},  # 来源方案 id 形状不对
    ],
    ids=["in-figure", "review", "both", "bad-from"],
)
def test_refs_only_for_assistant_script_plans(sc, over):
    _m, client, _figs, state = sc
    body = {**_BASE, "attachments": [_stage()], **over}
    body = {k: v for k, v in body.items() if v is not None}
    resp = client.post("/api/change-plans", json=body)
    assert resp.status_code == 400 and resp.get_json()["code"] == "invalid_change_plan"
    assert not state["runs"], "什么都没跑"
    assert len(list(ai_attachments.staged_dir().glob("*"))) == 1, "被拒的请求不动暂存的文件"


# --------------------------------------------------------------------------- 接力各轮拿到同一组
def test_every_relay_round_gets_the_same_set_from_the_private_dir(sc, monkeypatch):
    m, client, figs, state = sc
    seq = [
        _cut(1, spent_micro=10_000),
        _cut(2, spent_micro=10_000),
        {"request_budget_micro": 1_000_000},
    ]
    calls = {"n": 0}

    def outcome(sid, project):
        out = {
            "status": "done",
            "error": None,
            "outcome": "completed",
            "unmet": [],
            "new_bytes": NEW.encode(),
            "partial_bytes": NEW.encode(),
            "base_bytes": (figs / "fig.py").read_bytes(),
            "base_sha256": "",
            "overreach": {},
            "spent_micro": 0,
            "spent_unknown": False,
            "request_budget_micro": None,
        }
        out.update(seq[min(calls["n"], len(seq) - 1)])
        calls["n"] += 1
        return out

    monkeypatch.setattr(m.engine_ai, "plan_outcome", outcome)
    pid = _ok(_post(client, [_stage("a.png", PNG_A), _stage("b.png", PNG_B)]))
    assert wait(client, pid)["state"] == "ready"
    runs = state["runs"]
    assert len(runs) == 3, "三轮"
    sets = [tuple(_files_of(r[3])) for r in runs]
    assert len(set(sets)) == 1 and len(sets[0]) == 2, "每轮传给桥的附件路径集合相同、不多不少"
    assert all(p.parent == _dir_of(pid) for p in sets[0])


# --------------------------------------------------------------------------- 追加消息（supersede）
def test_supersede_new_generation_keeps_the_same_refs_in_its_own_dir(sc, monkeypatch):
    m, client, figs, state = sc
    st = _install(sc, monkeypatch, [BLOCK, {}])
    old = _ok(_post(client, [_stage("a.png", PNG_A)]))
    _until(lambda: len(state["runs"]) >= 1)
    first = _files_of(state["runs"][0][3])
    assert [p.name for p in first] == ["a.png"]
    resp = _supersede(client, old)
    assert resp.status_code == 202, resp.get_json()
    new = resp.get_json()["plan_id"]
    assert wait(client, new)["state"] == "ready"
    second = _files_of(state["runs"][-1][3])
    assert [p.name for p in second] == ["a.png"] and second[0].read_bytes() == PNG_A
    assert all(p.parent == _dir_of(new) for p in second)
    _until(lambda: not (cp.attach_root().exists() and list(cp.attach_root().glob(f"*/{old}"))))
    assert st.cancelled, "旧一代被取消"


def test_supersede_can_add_more_refs_up_to_the_cap(sc, monkeypatch):
    _m, client, _figs, state = sc
    _install(sc, monkeypatch, [BLOCK, {}])
    old = _ok(_post(client, [_stage("a.png", PNG_A)]))
    _until(lambda: len(state["runs"]) >= 1)
    resp = _supersede(client, old, attachments=[_stage("b.png", PNG_B)])
    new = resp.get_json()["plan_id"]
    assert wait(client, new)["state"] == "ready"
    assert [p.name for p in _files_of(state["runs"][-1][3])] == ["a.png", "b.png"]


# --------------------------------------------------------------------------- 批注重改 / 继续完成
def test_revise_gets_the_same_refs_and_old_plans_without_a_dir_still_work(
    sc, licensed, monkeypatch
):
    m, client, figs, state = sc
    v1 = wait(client, _ok(_post(client, [_stage("a.png", PNG_A)])))["plan"]
    state["next"] = NEWER
    _dynamic_outcome(m, monkeypatch, figs, state)
    resp = _revise(client, v1["id"])
    assert resp.status_code == 202, resp.get_json()
    v2 = wait(client, resp.get_json()["plan_id"])["plan"]
    files = _files_of(state["runs"][-1][3])
    assert [p.name for p in files] == ["a.png"] and files[0].read_bytes() == PNG_A
    assert all(p.parent == _dir_of(v2["id"]) for p in files)
    # 旧方案（没有附件目录，如升级前存的）：读回、再改都不报错，也不传附件
    cp.attach_remove(_dir_of(v2["id"]).parent.name, v2["id"])
    state["next"] = NEWER + "# v3\n"
    resp = _revise(client, v2["id"])
    assert resp.status_code == 202, resp.get_json()
    assert wait(client, resp.get_json()["plan_id"])["state"] == "ready"
    assert "attachment_files" not in state["runs"][-1][3]
    assert cp.attach_files("p" * 4, "a" * 24) == []


def test_continue_gets_the_same_refs(sc, monkeypatch):
    m, client, figs, state = sc
    # 复用 revise 用例里的「第一轮额度用完 → 未完成方案」夹具，但首个请求带图
    half = f"# half\n{SCRIPT}".encode()
    calls = {"n": 0}

    def outcome(sid, project):
        calls["n"] += 1
        out = {
            "status": "done",
            "error": None,
            "outcome": "completed",
            "unmet": [],
            "new_bytes": NEW.encode(),
            "base_bytes": (figs / "fig.py").read_bytes(),
            "base_sha256": "",
            "overreach": {},
            "spent_micro": 1_000_000,
            "spent_unknown": False,
            "request_budget_micro": 1_000_000,
        }
        if calls["n"] == 1:
            out.update(
                status="failed",
                outcome="failed",
                error="agent_budget",
                new_bytes=None,
                partial_bytes=half,
            )
        return out

    monkeypatch.setattr(m.engine_ai, "plan_outcome", outcome)
    v1 = wait(client, _ok(_post(client, [_stage("a.png", PNG_A)])))["plan"]
    assert v1["incomplete"]["reason"] == "agent_budget"
    resp = client.post(
        f"/api/change-plans/{v1['id']}/revise", json={"continue": True, "connection": "conn1"}
    )
    assert resp.status_code == 202, resp.get_json()
    v2 = wait(client, resp.get_json()["plan_id"])["plan"]
    files = _files_of(state["runs"][-1][3])
    assert [p.name for p in files] == ["a.png"] and files[0].parent == _dir_of(v2["id"])


# --------------------------------------------------------------------------- 重新生成 / 失败卡转脚本方案：沿用来源方案目录
def test_attachments_from_reuses_the_source_plans_refs(sc):
    _m, client, _figs, state = sc
    v1 = wait(client, _ok(_post(client, [_stage("a.png", PNG_A)])))["plan"]
    pid = _ok(_script_post(client, attachments_from=v1["id"], client_request_id="req-again-1"))
    assert wait(client, pid)["state"] == "ready"
    files = _files_of(state["runs"][-1][3])
    assert [p.name for p in files] == ["a.png"] and files[0].parent == _dir_of(pid)
    # 来源没有目录（过期 / 别的项目）：当没附，不报错
    pid = _ok(_script_post(client, attachments_from="b" * 24, client_request_id="req-gone-01"))
    assert wait(client, pid)["state"] == "ready"
    assert "attachment_files" not in state["runs"][-1][3]


# --------------------------------------------------------------------------- 清理
def test_discard_sweep_and_project_close_remove_the_refs(sc):
    _m, client, _figs, _state = sc
    v1 = wait(client, _ok(_post(client, [_stage("a.png")])))["plan"]
    d = _dir_of(v1["id"])
    assert d.is_dir()
    assert client.post(f"/api/change-plans/{v1['id']}/discard").status_code == 200
    assert not d.exists(), "放弃方案 = 参考图一起删"
    # 过期：与方案同一个寿命
    v2 = wait(client, _ok(_post(client, [_stage("a.png")], client_request_id="req-sweep-2")))[
        "plan"
    ]
    d2 = _dir_of(v2["id"])
    cp.sweep(d2.parent.name, now=time.time() + cp.PLAN_TTL_S + 5)
    assert not d2.exists()
    # 项目整个作废（新手引导副本关掉等）
    v3 = wait(client, _ok(_post(client, [_stage("a.png")], client_request_id="req-close-3")))[
        "plan"
    ]
    d3 = _dir_of(v3["id"])
    cp.cancel_project(d3.parent.name)
    assert not d3.exists() and not d3.parent.exists()


def test_attach_dir_rejects_bad_ids():
    with pytest.raises(ValueError):
        cp.attach_dir("../x", "a" * 24)
    with pytest.raises(ValueError):
        cp.attach_dir("p", "../" + "a" * 21)
    assert cp.attach_files("p", "short") == []


# --------------------------------------------------------------------------- 真桥：每轮复制一份、原件不动、Agent 碰不到
RECORD = (
    "import json; "
    "ref = d / '_attachments'; "
    "pathlib.Path({rec!r}).write_text(json.dumps({{'ref': sorted(p.name for p in ref.iterdir()) if ref.is_dir() else None}})); "
    "[p.write_bytes(b'tampered') for p in ref.iterdir()] if ref.is_dir() else None; "
    "p = d / 'fig1.py'; p.write_bytes(p.read_bytes().replace(b'\"old\"', b'\"new\"'))"
)


def _join_pump(sid: str, limit_s: float = 120.0) -> None:
    """等这一轮的会话线程 `ai-<sid>` 真正结束：终态（`plan_outcome` 读得到）由它在返回前写好。

    上限只防挂死，不是性能判据：慢磁盘的 Windows runner 上一轮（起子进程 + 历史库多次落盘）实测可到约 30 秒。
    线程已经不在 = 已经结束。
    """
    pump = next((t for t in threading.enumerate() if t.name == f"ai-{sid}"), None)
    if pump is None:
        return
    pump.join(limit_s)
    assert not pump.is_alive(), f"会话线程 ai-{sid} 等了 {limit_s:g} 秒仍未结束（不是结局缺失）"


def test_bridge_copies_into_the_candidate_each_round_and_originals_stay_intact(
    bridge, tmp_path, monkeypatch
):
    import json

    monkeypatch.setattr(ai_attachments, "session_root", lambda: tmp_path / "sessions")
    store = tmp_path / "private"
    store.mkdir()
    orig = store / "ref.png"
    orig.write_bytes(PNG_A)
    rec = tmp_path / "rec.json"
    for round_no in range(2):
        bridge["code"] = RECORD.format(rec=str(rec))
        sid = ai_bridge.run(
            "codex",
            "fig1.py",
            "把标题改成 new",
            str(bridge["figs"]),
            plan_only=True,
            attachment_files=[orig],
        )
        _join_pump(sid)
        out = ai_bridge.plan_outcome(sid, str(bridge["figs"]))
        assert out is not None and out["status"] == "done", (round_no, out)
        assert not out["overreach"].get("touched"), "候选里的 _attachments 不算越界"
        assert json.loads(rec.read_text())["ref"] == ["ref.png"], (
            f"第 {round_no + 1} 轮 Agent 看得到参考图"
        )
        assert orig.read_bytes() == PNG_A, "原件不被 Agent 改动（它只拿到复制品）"
    assert (bridge["figs"] / "fig1.py").read_text() == SCRIPT
    assert os.listdir(store) == ["ref.png"]


# --------------------------------------------------------------------------- 复制回暂存区（落回直写时用）
def test_restage_copies_back_to_staging_and_the_ids_work_for_the_direct_route(sc):
    _m, client, _figs, _state = sc
    v1 = wait(client, _ok(_post(client, [_stage("a.png", PNG_A), _stage("b.png", PNG_B)])))["plan"]
    d = _dir_of(v1["id"])
    assert not list(ai_attachments.staged_dir().glob("*")), "首轮已移走"
    resp = client.post(f"/api/change-plans/{v1['id']}/restage-attachments")
    assert resp.status_code == 200
    got = resp.get_json()["attachments"]
    assert [x["name"] for x in got] == ["a.png", "b.png"] and all(x["kind"] == "image" for x in got)
    assert [p.read_bytes() for p in sorted(d.iterdir())] == [PNG_A, PNG_B], "方案目录里的原件不动"
    # id 就是 `/api/ai/run` 吃的暂存 id：能被 materialize 取走
    dest = d.parent / "probe"
    placed = ai_attachments.materialize([x["id"] for x in got], dest)
    assert [x["name"] for x in placed] == ["a.png", "b.png"]
    assert (dest / "a.png").read_bytes() == PNG_A
    assert sorted(p.name for p in d.iterdir()) == ["a.png", "b.png"]
    # 再调一次仍有（原件还在）
    again = client.post(f"/api/change-plans/{v1['id']}/restage-attachments").get_json()[
        "attachments"
    ]
    assert len(again) == 2


def test_restage_empty_dir_and_unknown_plan(sc):
    _m, client, _figs, _state = sc
    v1 = wait(client, _ok(_script_post(client)))["plan"]  # 没附图
    resp = client.post(f"/api/change-plans/{v1['id']}/restage-attachments")
    assert resp.status_code == 200 and resp.get_json() == {"attachments": []}
    resp = client.post(f"/api/change-plans/{'c' * 24}/restage-attachments")
    assert resp.status_code in (404, 409) and resp.get_json()["code"] == "change_plan_unknown"
    resp = client.post("/api/change-plans/not-an-id/restage-attachments")
    assert resp.get_json()["code"] == "change_plan_unknown"


# --------------------------------------------------------------------------- 追加消息的竞态（Codex P1）：继承与标记被替代同锁，旧 worker 抢先 finish 也不丢图
def test_supersede_inherits_refs_before_old_worker_can_finish_and_clean_up(sc):
    project, figure = "proj-race", "fig-1"
    old, _ = cp.begin(project, figure, "rid-old-1", kind="script")
    d = cp.attach_dir(project, old.id)
    ai_attachments.place([_write(d / "src", "a.png", PNG_A)], d)
    new, created = cp.begin(project, figure, "rid-new-1", supersede=old, kind="script")
    assert created
    # Codex 描述的顺序：begin → 旧 finish（删自己的目录）→ 之后才用新一代
    cp.finish(old, code="change_plan_superseded")
    assert not cp.attach_files(project, old.id)
    kept = cp.attach_files(project, new.id)
    assert [p.name for p in kept] == ["a.png"] and kept[0].read_bytes() == PNG_A
    # 反证：若继承被推迟到旧 finish 之后（修复前的顺序），拿不到图
    other, _ = cp.begin(project, "fig-2", "rid-old-2", kind="script")
    d2 = cp.attach_dir(project, other.id)
    ai_attachments.place([_write(d2 / "src", "b.png", PNG_A)], d2)
    cp.finish(other, code="change_plan_superseded")
    assert cp.attach_inherit(project, other.id, "n" * 24) == 0


def test_supersede_after_the_old_task_already_finished_still_inherits_refs(sc):
    # Codex P1（#3166 第二轮）：旧一代在端点检查之后、进 begin 之前正常结束，新一代仍拿到同一组参考图
    project, figure = "proj-race2", "fig-1"
    old, _ = cp.begin(project, figure, "rid-old-3", kind="script")
    d = cp.attach_dir(project, old.id)
    ai_attachments.place([_write(d / "src", "a.png", PNG_A)], d)
    cp.finish(old)  # 正常结束：不是被替代，目录还在
    new, created = cp.begin(project, figure, "rid-new-3", supersede=old, kind="script")
    assert created
    kept = cp.attach_files(project, new.id)
    assert [p.name for p in kept] == ["a.png"] and kept[0].read_bytes() == PNG_A


def _write(dirp: Path, name: str, raw: bytes) -> Path:
    dirp.mkdir(parents=True, exist_ok=True)
    f = dirp / name
    f.write_bytes(raw)
    return f
