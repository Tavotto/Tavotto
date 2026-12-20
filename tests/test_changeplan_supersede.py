"""执行中途追加消息与取消竞争（ADR 0243 §六 23–24，第一期第 9 项后端）。

* 取消竞争：已取消 / 已被替代的执行代次不得再申请网关任务、起进程或覆盖新结果（接力间隙、申请任务中、晚到结果三处）；
* 替代：旧代次停止后续计费、收尾并把半成品 / 已用预算 / 原请求交给新一代；补充在后、优先；预算不重置；
* 夹具沿用 `tests/test_changeplan_script.py` 的假 `engine_ai`，旧代次用「阻塞直到被取消」的假会话。
"""

# ruff: noqa: F811
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from tavotto.engine import changeplan as cp
from tests.test_changeplan_script import (  # noqa: F401
    NEW,
    SCRIPT,
    _cut,
    _script_post,
    plan_env,
    sc,
    wait,
)

HALF = b"# half\n" + SCRIPT.encode()


def _install(sc, monkeypatch, plan):
    """替换假 Agent：`plan[n]` 是第 n 次 `run` 的结局。`{"block": True, ...}` = 一直不出结局，直到被 `cancel`；
    只有 `keep_partial_on_cancel` 先于 `cancel` 调过，取消的结局才带半成品（与真桥一致）。"""
    m, _client, figs, state = sc
    st = SimpleNamespace(
        cancelled=[], keep=[], final=set(), live=None, first_poll_cancelled={}, on_run=None
    )

    def fake_run(agent, script, prompt, root, **kw):
        n = len(state["runs"])
        state["runs"].append((agent, script, prompt, kw))
        st.live = f"sid{n}"
        if st.on_run:
            st.on_run(n)
        return st.live

    def fake_cancel(sid, project=None):
        st.cancelled.append(sid)
        return True

    def fake_keep(sid):
        st.keep.append(sid)
        return True

    def fake_busy(_path):
        return st.live if st.live is not None and st.live not in st.final else None

    def outcome(sid, project):
        n = int(sid[3:])
        spec = plan[min(n, len(plan) - 1)]
        st.first_poll_cancelled.setdefault(sid, sid in st.cancelled)
        if spec.get("block") and sid not in st.cancelled:
            return None
        base = (figs / "fig.py").read_bytes()
        out = {
            "status": "done",
            "error": None,
            "outcome": "completed",
            "unmet": [],
            "new_bytes": NEW.encode(),
            "partial_bytes": NEW.encode(),
            "base_bytes": base,
            "base_sha256": "",
            "overreach": {},
            "spent_micro": 0,
            "spent_unknown": False,
            "request_budget_micro": None,
        }
        if spec.get("block"):
            out.update(
                status="cancelled",
                outcome=None,
                new_bytes=None,
                partial_bytes=spec.get("partial") if sid in st.keep else None,
                spent_micro=spec.get("spent", 0),
                spent_unknown=spec.get("spent_unknown", False),
                request_budget_micro=spec.get("budget"),
            )
        else:
            out.update(spec)
        st.final.add(sid)
        return out

    monkeypatch.setattr(m.engine_ai, "run", fake_run)
    monkeypatch.setattr(m.engine_ai, "cancel", fake_cancel)
    monkeypatch.setattr(m.engine_ai, "keep_partial_on_cancel", fake_keep)
    monkeypatch.setattr(m.engine_ai, "busy_session", fake_busy)
    monkeypatch.setattr(m.engine_ai, "plan_outcome", outcome)
    return st


def _until(pred, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return
        time.sleep(0.01)
    raise AssertionError("条件没有在时限内成立")


def _supersede(client, plan_id, **over):
    body = {"instruction": "SUPP-补充", "connection": "conn1", **over}
    return client.post(f"/api/change-plans/{plan_id}/supersede", json=body)


def _start_old(sc, st, instruction="ORIGINAL-原请求"):
    _m, client, _figs, state = sc
    resp = _script_post(client, instruction=instruction)
    assert resp.status_code == 202, resp.get_json()
    _until(lambda: len(state["runs"]) >= 1)
    return resp.get_json()["plan_id"]


BLOCK = {"block": True, "partial": HALF, "spent": 300_000, "budget": 1_000_000}


# --------------------------------------------------------------------------- 取消竞争（§六 23）
def test_cancel_in_the_relay_gap_does_not_start_the_next_round(sc, monkeypatch):
    """上一轮结束、下一轮还没起的间隙里取消：不再起下一轮（间隙在 `LOG.info("脚本修改方案接力…")` 与 `run_start = nxt` 之间）。"""
    m, client, _figs, state = sc
    _install(sc, monkeypatch, [_cut(1), {}])

    real_log = m.LOG

    class _Log:
        def __getattr__(self, name):
            real = getattr(real_log, name)

            def call(msg, *a, **k):
                if name == "info" and "接力" in str(msg):
                    for t in list(cp._TASKS.values()):
                        cp.discard(t.project, t.id)
                return real(msg, *a, **k)

            return call

    monkeypatch.setattr(m, "LOG", _Log())
    resp = _script_post(client)
    assert resp.status_code == 202
    _until(lambda: not cp._BY_FIGURE)
    assert len(state["runs"]) == 1, "取消之后不再起第二轮"


def test_cancelled_while_the_run_is_being_requested_cancels_at_once_and_makes_no_card(
    sc, monkeypatch
):
    """`engine_ai.run` 返回（申请网关任务 / 起进程）期间用户取消：拿到 sid 立刻 `cancel`、不等第一次轮询，也不出卡。"""
    m, client, _figs, state = sc
    st = _install(sc, monkeypatch, [{}])

    def cancel_now(_n):
        for t in list(cp._TASKS.values()):
            cp.discard(t.project, t.id)

    st.on_run = cancel_now
    resp = _script_post(client)
    pid = resp.get_json()["plan_id"]
    _until(lambda: not cp._BY_FIGURE and not cp._TASKS)
    assert st.cancelled == ["sid0"]
    assert st.first_poll_cancelled["sid0"] is True, "第一次轮询之前就已经取消了"
    assert client.get(f"/api/change-plans/{pid}").status_code == 404, "任务已作废，没有卡"
    assert len(state["runs"]) == 1


def test_a_late_result_of_a_superseded_task_is_not_published(sc, monkeypatch, tmp_path):
    """渲染完才被替代：晚到的结果不发布（与 cancelled 一样在 `_LOCK` 里拦），已完成的候选交给新一代当起点。"""
    m, client, _figs, state = sc
    _install(sc, monkeypatch, [{}])
    fake_render = m._change_plan_script_render
    holder: dict = {}

    def supersede_during_render(*a, **k):
        old = next(iter(cp._TASKS.values()))
        holder["old"] = old
        holder["new"], _ = cp.begin(old.project, old.figure, None, supersede=old, kind="script")
        return fake_render(*a, **k)

    monkeypatch.setattr(m, "_change_plan_script_render", supersede_during_render)
    resp = _script_post(client)
    pid = resp.get_json()["plan_id"]
    out = wait(client, pid)
    assert out["state"] == "failed" and out["code"] == "change_plan_superseded", out
    assert out.get("plan") is None
    assert cp.load(holder["old"].project, pid) is None, "什么都没落盘"
    assert holder["old"].handoff["start"] == NEW.encode(), "已完成的候选交给新一代"
    cp.finish(holder["new"])


def test_publish_refuses_a_superseded_task_like_a_cancelled_one(tmp_path, monkeypatch):
    monkeypatch.setattr(cp.config, "data_dir", lambda: tmp_path)
    task, _ = cp.begin("p1", "fig.py", None, kind="script")
    new, _ = cp.begin("p1", "fig.py", None, supersede=task, kind="script")
    assert task.superseded and cp.publish(task, "p1", {"id": task.id}, b"b", b"a") is False
    cp.finish(new)


# --------------------------------------------------------------------------- 登记（begin / finish）
def test_begin_supersede_only_takes_over_the_running_task_of_that_figure(tmp_path):
    a, _ = cp.begin("p2", "f.py", None, kind="script")
    other, _ = cp.begin("p2", "g.py", None, kind="script")
    with pytest.raises(cp.PlanFailure) as exc:
        cp.begin("p2", "f.py", None)
    assert exc.value.code == "change_plan_busy", "没给 supersede 行为不变"
    with pytest.raises(cp.PlanFailure):
        cp.begin("p2", "f.py", None, supersede=other)  # 不是这张图正在跑的那个
    b, created = cp.begin("p2", "f.py", None, supersede=a)
    assert created and a.superseded and not b.superseded
    assert cp._BY_FIGURE[("p2", "f.py")] == b.id, "新任务接管这张图"
    with pytest.raises(cp.PlanFailure):
        cp.begin("p2", "f.py", None, supersede=a)  # 已被替代的不能再被替代
    cp.finish(a, code="change_plan_superseded")
    assert cp._BY_FIGURE[("p2", "f.py")] == b.id, "旧代次收尾不放掉新任务的互斥"
    for t in (b, other):
        cp.finish(t)


def test_finish_sets_done_on_every_exit_path(tmp_path):
    ok, _ = cp.begin("p3", "a.py", None)
    bad, _ = cp.begin("p3", "b.py", None)
    assert not ok.done.is_set()
    cp.finish(ok)
    cp.finish(bad, code="change_plan_failed")
    assert ok.done.is_set() and bad.done.is_set()


# --------------------------------------------------------------------------- 替代（§六 24）
def test_supersede_hands_the_partial_over_and_merges_requests_supplement_last(sc, monkeypatch):
    _m, client, _figs, state = sc
    st = _install(sc, monkeypatch, [BLOCK, {}])
    old_id = _start_old(sc, st)
    resp = _supersede(client, old_id)
    assert resp.status_code == 202, resp.get_json()
    new_id = resp.get_json()["plan_id"]
    assert new_id != old_id
    out = wait(client, new_id)
    assert out["state"] == "ready", out
    old = wait(client, old_id)
    assert old["state"] == "failed" and old["code"] == "change_plan_superseded"
    assert old.get("plan") is None, "旧代次不出卡"
    assert st.keep == ["sid0"] and st.cancelled == ["sid0"], "先标记保留半成品、再取消"
    assert len(state["runs"]) == 2
    assert state["runs"][1][3]["plan_start"] == HALF, "新一代从旧代次的半成品起步"
    prompt = state["runs"][1][2]
    assert 0 <= prompt.index("ORIGINAL-原请求") < prompt.index("SUPP-补充"), "补充在后"
    assert "补充优先" in prompt or "后面的补充优先" in prompt


def test_supersede_does_not_reset_the_spent_budget(sc, monkeypatch):
    _m, client, _figs, state = sc
    st = _install(sc, monkeypatch, [BLOCK, {}])
    old_id = _start_old(sc, st)
    new_id = _supersede(client, old_id).get_json()["plan_id"]
    wait(client, new_id)
    assert state["runs"][1][3]["task_hooks"]["spend_cap_micro"] == 700_000, (
        "剩余额度 = 预算 − 旧代次已花"
    )


def test_restart_drops_old_requests_and_candidate_but_keeps_the_budget(sc, monkeypatch):
    _m, client, _figs, state = sc
    st = _install(sc, monkeypatch, [BLOCK, {}])
    old_id = _start_old(sc, st)
    resp = _supersede(client, old_id, restart=True)
    assert resp.status_code == 202
    out = wait(client, resp.get_json()["plan_id"])
    assert out["state"] == "ready", out
    run = state["runs"][1]
    assert run[3].get("plan_start") is None, "不继承候选"
    assert "ORIGINAL-原请求" not in run[2] and "SUPP-补充" in run[2], "不继承旧要求"
    assert run[3]["task_hooks"]["spend_cap_micro"] == 700_000, "仍继承已用预算"


def test_unknown_spend_of_the_old_generation_means_a_single_round(sc, monkeypatch):
    _m, client, _figs, state = sc
    blocked = {**BLOCK, "spent_unknown": True}
    st = _install(sc, monkeypatch, [blocked, _cut(2), {}])
    old_id = _start_old(sc, st)
    out = wait(client, _supersede(client, old_id).get_json()["plan_id"])
    assert len(state["runs"]) == 2, "旧代次结算不明：新代次不自动接力"
    assert out["state"] in ("ready", "failed")


def test_supersede_is_refused_while_another_session_holds_the_script(sc, monkeypatch):
    m, client, _figs, state = sc
    st = _install(sc, monkeypatch, [BLOCK, {}])
    old_id = _start_old(sc, st)
    monkeypatch.setattr(m.engine_ai, "busy_session", lambda _p: "somebody-else")
    resp = _supersede(client, old_id)
    assert resp.status_code == 409 and resp.get_json()["code"] == "change_plan_busy"
    assert not st.cancelled, "被拒绝时旧代次不受影响"
    for t in list(cp._TASKS.values()):  # 收掉旧代次线程
        cp.discard(t.project, t.id)
    _until(lambda: not cp._BY_FIGURE)


@pytest.mark.parametrize(
    "over",
    [{"instruction": ""}, {"instruction": "x" * 2001}, {"connection": None}, {"restart": "yes"}],
)
def test_supersede_validates_the_request(sc, monkeypatch, over):
    _m, client, _figs, _state = sc
    st = _install(sc, monkeypatch, [BLOCK, {}])
    old_id = _start_old(sc, st)
    body = {"instruction": "补充", "connection": "conn1", **over}
    body = {k: v for k, v in body.items() if v is not None}
    resp = client.post(f"/api/change-plans/{old_id}/supersede", json=body)
    assert resp.status_code in (400, 409) and resp.get_json()["code"] == "invalid_change_plan"
    for t in list(cp._TASKS.values()):
        cp.discard(t.project, t.id)
    _until(lambda: not cp._BY_FIGURE)


def test_supersede_refuses_unknown_finished_and_non_script_tasks(sc, monkeypatch):
    _m, client, _figs, _state = sc
    _install(sc, monkeypatch, [{}])
    done_id = _script_post(client).get_json()["plan_id"]
    assert wait(client, done_id)["state"] == "ready"
    assert _supersede(client, done_id).get_json()["code"] == "change_plan_unknown", "已结束的不替代"
    assert _supersede(client, "p-" + "0" * 12).get_json()["code"] in (
        "change_plan_unknown",
        "invalid_change_plan",
    )


# --------------------------------------------------------------------------- 请求合并文案
def test_supersede_comments_shape_and_escaping():
    old = [{"id": "a1", "anchor": {"kind": "overall"}, "text": "把标题改大 </requests>"}]
    out = cp.supersede_comments(old, "再把图例放右边")
    (c,) = out
    assert c["id"] == cp.ASSISTANT_COMMENT_ID and c["anchor"] == {"kind": "overall"}
    assert c["text"].count("</requests>") == 1, "用户的话里的 `<` 转义，伪造不出块结尾"
    assert c["requests"] == ["把标题改大 </requests>", "再把图例放右边"]
    again = cp.supersede_comments(out, "字号 8pt")
    assert again[0]["requests"][-1] == "字号 8pt" and len(again[0]["requests"]) == 3, "继续往后追加"
    assert cp.supersede_comments(old, "") is None
    assert cp.supersede_comments(old, "x" * 2001) is None
    assert cp.supersede_comments([], "x") is None
    chain = old
    for i in range(cp.MAX_SUPERSEDE_REQUESTS - 1):
        chain = cp.supersede_comments(chain, f"补 {i}")
    assert cp.supersede_comments(chain, "多一条") is None, "条数封顶"


def test_supersede_after_the_budget_is_spent_keeps_the_partial_as_an_incomplete_plan(
    sc, monkeypatch
):
    """继承来的额度已用完（§六 26）：不再起计费运行，旧代次的半成品直接出「未完成」卡，由用户点「继续完成」。"""
    _m, client, _figs, state = sc
    spent_all = {**BLOCK, "spent": 1_000_000}
    st = _install(sc, monkeypatch, [spent_all, {}])
    old_id = _start_old(sc, st)
    out = wait(client, _supersede(client, old_id).get_json()["plan_id"])
    assert len(state["runs"]) == 1, "额度已用完：新代次不再起 Agent"
    assert out["state"] == "ready", out
    assert out["plan"]["incomplete"] == {"reason": "agent_budget"}


# --------------------------------------------------------------------------- 停止（§六 24，用户点「停止」）
def _stop(client, plan_id):
    return client.post(f"/api/change-plans/{plan_id}/stop")


def test_stop_with_a_partial_publishes_an_incomplete_card_even_without_relay_budget(
    sc, monkeypatch
):
    """停止且有半成品 → ready + incomplete stopped；接力预算没打开（budget 为空）也出，先收下半成品再取消。"""
    _m, client, _figs, state = sc
    st = _install(sc, monkeypatch, [{"block": True, "partial": HALF}])
    pid = _start_old(sc, st)
    resp = _stop(client, pid)
    assert resp.status_code == 202 and resp.get_json()["plan_id"] == pid
    out = wait(client, pid)
    assert out["state"] == "ready", out
    assert out["plan"]["incomplete"] == {"reason": "stopped"}
    assert st.keep == ["sid0"] and st.cancelled == ["sid0"], "先收下半成品、再取消"
    assert len(state["runs"]) == 1


def test_stop_without_any_change_ends_as_change_plan_stopped(sc, monkeypatch):
    _m, client, _figs, _state = sc
    st = _install(sc, monkeypatch, [{"block": True, "partial": None}])
    pid = _start_old(sc, st)
    assert _stop(client, pid).status_code == 202
    out = wait(client, pid)
    assert out["state"] == "failed" and out["code"] == "change_plan_stopped", out
    assert out.get("plan") is None


def test_stop_after_the_round_completed_is_an_ordinary_plan(sc, monkeypatch):
    """停止落在这一轮已经正常做完之后：结果本来就完整，照常出卡（不标「未完成」），用完成的候选、不用半成品。"""
    _m, client, _figs, _state = sc
    st = _install(sc, monkeypatch, [{"partial_bytes": HALF}])
    st.on_run = lambda _n: [cp.stop(t.project, t.id) for t in list(cp._TASKS.values())]
    pid = _script_post(client).get_json()["plan_id"]
    out = wait(client, pid)
    assert out["state"] == "ready" and not out["plan"].get("incomplete"), out
    assert cp.script_new_bytes(cp._TASKS[pid].project, pid) == NEW.encode(), (
        "完成的候选优先于半成品"
    )


def test_stop_does_not_start_the_next_relay_round(sc, monkeypatch):
    """停止后不再起下一轮：本轮额度用完本可接力（预算已打开、有半成品），停止标记已置位时接力间隙不再起。"""
    m, client, _figs, state = sc
    _install(sc, monkeypatch, [_cut(1), {}])
    real_log = m.LOG

    class _Log:
        def __getattr__(self, name):
            real = getattr(real_log, name)

            def call(msg, *a, **k):
                if name == "info" and "接力" in str(msg):
                    for t in list(cp._TASKS.values()):
                        cp.stop(t.project, t.id)
                return real(msg, *a, **k)

            return call

    monkeypatch.setattr(m, "LOG", _Log())
    pid = _script_post(client).get_json()["plan_id"]
    out = wait(client, pid)
    assert len(state["runs"]) == 1, "停止之后不再起第二轮"
    assert out["state"] == "ready" and out["plan"]["incomplete"] == {"reason": "stopped"}, out


def test_stop_is_idempotent_and_ended_or_unknown_tasks_are_unknown(sc, monkeypatch):
    _m, client, _figs, _state = sc
    st = _install(sc, monkeypatch, [{"block": True, "partial": HALF}])
    pid = _start_old(sc, st)
    first, again = _stop(client, pid), _stop(client, pid)
    assert first.status_code == again.status_code == 202
    assert first.get_json() == again.get_json() or again.get_json()["stopped"] is True
    assert wait(client, pid)["state"] == "ready"
    ended = _stop(client, pid)
    assert ended.status_code == 404 and ended.get_json()["code"] == "change_plan_unknown"
    unknown = _stop(client, cp.new_plan_id())
    assert unknown.status_code == 404 and unknown.get_json()["code"] == "change_plan_unknown"


def test_stop_refuses_non_script_and_superseded_tasks(tmp_path):
    plain, _ = cp.begin("p9", "a.py", None)  # 非脚本方案（kind 为空）
    assert cp.stop("p9", plain.id) is None and not plain.stopped
    script, _ = cp.begin("p9", "b.py", None, kind="script")
    new, _ = cp.begin("p9", "b.py", None, supersede=script, kind="script")
    assert cp.stop("p9", script.id) is None, "已被替代的旧代次不再接受停止"
    assert cp.stop("p9", new.id) is new and new.stopped
    with pytest.raises(cp.PlanFailure):  # 已停止的不能再被替代
        cp.begin("p9", "b.py", None, supersede=new, kind="script")
    for t in (plain, script, new):
        cp.finish(t)


def test_stop_during_a_round_that_could_relay_stops_there(sc, monkeypatch):
    """本轮额度用完本可接力，但停止在这一轮期间已置位：不接力，直接用这一轮的半成品出「未完成」卡。"""
    _m, client, _figs, state = sc
    st = _install(sc, monkeypatch, [_cut(1), {}])
    st.on_run = lambda _n: [cp.stop(t.project, t.id) for t in list(cp._TASKS.values())]
    pid = _script_post(client).get_json()["plan_id"]
    out = wait(client, pid)
    assert len(state["runs"]) == 1
    assert out["state"] == "ready" and out["plan"]["incomplete"] == {"reason": "stopped"}, out


def test_stop_before_the_next_round_changes_anything_keeps_the_previous_rounds_progress(
    sc, monkeypatch
):
    """上一轮留下半成品、接力起了下一轮，用户在下一轮还没再改时停止：半成品正是上一轮的起点，仍要留下出「未完成」卡（不当成兜圈）。"""
    _m, client, _figs, state = sc
    half1 = _cut(1)["partial_bytes"]
    blocked = {"block": True, "partial": half1, "spent": 100_000, "budget": 1_000_000}
    st = _install(sc, monkeypatch, [_cut(1), blocked])
    st.on_run = lambda n: n == 1 and [cp.stop(t.project, t.id) for t in list(cp._TASKS.values())]
    pid = _script_post(client).get_json()["plan_id"]
    out = wait(client, pid)
    assert len(state["runs"]) == 2
    assert out["state"] == "ready" and out["plan"]["incomplete"] == {"reason": "stopped"}, out
    assert "+# half 1" in out["plan"]["groups"][0]["script"]["diff"], "留下的是上一轮的进度"
