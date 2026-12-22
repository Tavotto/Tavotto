"""改图助手的确认卡（ADR 0248 §五）：只有界面上的点击能让对外动作执行，发出去的就是卡上那一份。

对端是 `tests/support/review_fakes.py` 的本地模拟；「没发出去」的主语是模拟服务端收到的请求。
"""

# ruff: noqa: F811 —— 夹具从别的测试模块导入后在形参里同名使用
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

import pytest

from tavotto import app as m
from tavotto.engine import agentconfirm, ai_bridge, ai_history, reviewinbox, reviewshare
from tavotto.engine.agenttools import builtin_groups, ondemand as od  # noqa: F401
from test_review_share import (  # noqa: F401
    CANARY_COMMENT,
    _isolated,
    make_png,
    on,
    pki_files,
    share_ok_in,
    srv,
    trust,
)

SID = "sess-confirm"


class Proc:
    def poll(self):
        return None


@pytest.fixture
def project(tmp_path):
    (tmp_path / "fig_a.py").write_text("print(1)\n", encoding="utf-8")
    ctx = m.open_project(str(tmp_path))
    yield ctx
    agentconfirm.forget(SID)


@pytest.fixture
def client(project, monkeypatch):
    shown = make_png(900, 600)
    monkeypatch.setattr(
        m, "_review_render", lambda target, render, edge: reviewshare.Rendered(shown, [])
    )
    with m.app.test_client() as c:
        c.shown = shown
        yield c


class Task:
    """一次内置任务里与确认卡有关的那部分：会话字典 + 按需取工具的会话。"""

    def __init__(self, project, *, owner=""):
        self.events: list[str] = []
        self.sess = {
            "id": SID,
            "status": "running",
            "proc": Proc(),
            "card_owner": owner,
            "card_project": project["id"],
        }
        self.context = od.Context(
            project=project["figures_dir"],
            script="fig_a.py",
            project_id=project["id"],
            figure={"id": "o1", "fileId": "fig_a.pdf", "overrides": []},
        )
        self.context.stem = "fig_a"
        self.context.ui = lambda event, data: self.events.append(event)
        self.agent = od.Session("figure_edit", context=self.context)
        self.reply = None
        for group in ("review",):
            assert self.send("more_tools", "load", {"group": group})["ok"]

    def send(self, name, mode, args):
        msg = {"type": "tool_request", "id": "r1", "name": name, "mode": mode, "args": args}
        emit = lambda event, data: self.events.append(event)  # noqa: E731
        return od.handle(
            self.agent,
            msg,
            confirm=lambda request: ai_bridge._confirm_card(self.sess, emit, request),  # noqa: SLF001
        )[0]

    def start(self, name, **args):
        self.thread = threading.Thread(
            target=lambda: setattr(self, "reply", self.send(name, "call", args)), daemon=True
        )
        self.thread.start()
        deadline = time.monotonic() + 10
        while agentconfirm.current(SID) is None:
            assert time.monotonic() < deadline and self.thread.is_alive(), self.reply
            time.sleep(0.02)
        return agentconfirm.current(SID)

    def done(self):
        self.thread.join(20)
        assert not self.thread.is_alive()
        return self.reply


def _url(project, tail=""):
    return f"/api/ai/confirm/{SID}{tail}?pj={project['id']}"


RENDER = {"original": {"figure_id": "fig_a.pdf", "w_mm": 80, "h_mm": 60, "overrides": []}}


def _show(client, project, card, render=RENDER):
    res = client.post(_url(project, "/render"), json={"card_id": card.id, "render": render})
    assert res.status_code == 200, res.get_json()


def _answer(client, project, card, answer="yes", render=RENDER):
    body = {"card_id": card.id, "answer": answer, **({"render": render} if render else {})}
    return client.post(_url(project, "/answer"), json=body)


def test_the_image_on_the_card_is_the_image_that_is_sent(on, project, client, monkeypatch):
    sent = []
    real = reviewshare.start_share

    def spy(body, **kw):
        sent.append((dict(body), kw["renderer"](None, None, 0).png, kw["frame"]))
        return real(body, **kw)

    monkeypatch.setattr(reviewshare, "start_share", spy)
    task = Task(project)
    card = task.start("share_review", title="图一")
    assert card.kind == "share" and card.view == {"title": "图一"}
    assert client.get(_url(project)).get_json()["card"]["needs_preview"]
    # 画面还没出好：不能同意
    assert _answer(client, project, card).status_code == 409
    assert not on.calls
    _show(client, project, card)
    preview = client.get(_url(project, "/preview") + f"&card={card.id}").data
    assert preview == client.shown
    assert not on.calls, "出卡、出画面都不联网"
    assert _answer(client, project, card).status_code == 200
    reply = task.done()
    assert reply["ok"], reply
    ((body, png, frame),) = sent
    assert png == preview and body["title"] == "图一" and body["render"] == RENDER
    assert reviewinbox.for_target("figure", "fig_a", project["id"])["title"] == "图一"


@pytest.mark.parametrize(
    ("how", "code"),
    [
        ("no", "declined"),
        ("changed", "changed"),
        ("cancel", "cancelled"),
        ("timeout", "timeout"),
    ],
)
def test_nothing_is_sent_unless_the_user_confirms_this_exact_content(
    on, project, client, monkeypatch, how, code
):
    if how == "timeout":
        monkeypatch.setattr(agentconfirm, "TIMEOUT_S", 0.6)
    task = Task(project)
    card = task.start("share_review", title="t")
    _show(client, project, card)
    if how == "no":
        _answer(client, project, card, "no", None)
    elif how == "changed":
        moved = {"original": {**RENDER["original"], "w_mm": 81}}
        assert _answer(client, project, card, render=moved).status_code == 200
    elif how == "cancel":
        task.sess["status"] = "cancelled"
    reply = task.done()
    assert not reply["ok"] and reply["code"] == code, reply
    assert not on.calls
    assert agentconfirm.current(SID) is None
    assert _answer(client, project, card).status_code == 404, "过期的卡点不动"
    assert not on.calls


def test_reload_and_project_switch_keep_the_same_card_answerable(on, project, client, tmp_path):
    task = Task(project)
    card = task.start("share_review", title="t")
    _show(client, project, card)
    other = tmp_path / "other"
    other.mkdir()
    elsewhere = m.open_project(str(other))
    assert client.get(_url(elsewhere)).get_json()["card"] is None
    assert _answer(client, elsewhere, card).status_code == 404
    # 刷新 / 切回来：同一张卡、同一张画面
    again = client.get(_url(project)).get_json()["card"]
    assert (again["id"], again["preview"], again["needs_preview"]) == (card.id, True, False)
    _show(client, project, card, {"original": {**RENDER["original"], "w_mm": 99}})
    assert card.frozen[1] == RENDER, "画面一旦定下就不再换"
    assert _answer(client, project, card).status_code == 200
    assert task.done()["ok"]


def test_another_figure_cannot_be_put_on_the_card(on, project, client):
    task = Task(project)
    card = task.start("share_review", title="t")
    client.post(
        _url(project, "/render"),
        json={"card_id": card.id, "render": {"original": {"figure_id": "other.pdf"}}},
    )
    reply = task.done()
    assert reply["code"] == "failed" and not on.calls


def test_tool_arguments_cannot_stand_in_for_the_click(on, project, client):
    task = Task(project)
    for extra in ({"explicit_confirm": True}, {"send_token": "x"}, {"card_id": "x"}):
        reply = task.send("share_review", "call", {"title": "t", **extra})
        assert reply["code"] == "bad_arguments"
    assert agentconfirm.current(SID) is None and not on.calls
    # 没有页面登录可认的任务连卡都不出
    reply = od.handle(
        task.agent,
        {
            "type": "tool_request",
            "id": "r9",
            "name": "share_review",
            "mode": "call",
            "args": {"title": "t"},
        },
    )[0]
    assert reply["code"] == "confirmation_required" and not on.calls


@pytest.fixture
def shared(on, project):
    """这张图已经有一条链接和一条审阅意见。"""
    reviewshare.set_renderer(lambda *_: reviewshare.Rendered(make_png(), []))
    target = {"kind": "figure", "id": "fig_a"}
    assert share_ok_in(project["id"], target=target, render=RENDER)["stage"] == "done"
    reviewshare.dismiss()
    rec = reviewinbox.for_target("figure", "fig_a", project["id"])
    comment = on.reviewer_comment(rec["share_id"], "cm_1", CANARY_COMMENT)
    reviewshare.poll_once(force=True, share_id=rec["share_id"])
    return rec["share_id"], comment["id"]


def _replies(srv):
    return [c for c in srv.calls if "replies" in str(c)]


def test_reply_and_update_wait_for_the_click_reading_and_resolving_do_not(
    on, project, client, shared
):
    share_id, cid = shared
    task = Task(project)
    read = task.send("review_feedback", "call", {})
    assert read["ok"] and CANARY_COMMENT in read["content"]
    assert task.send("resolve_review", "call", {"comment_id": cid, "resolved": True})["ok"]
    assert agentconfirm.current(SID) is None

    card = task.start("reply_review", comment_id=cid, text="改好了")
    assert card.view["body"] == "改好了" and card.view["author"]
    assert not _replies(on)
    _answer(client, project, card, "no", None)
    assert task.done()["code"] == "declined" and not _replies(on)

    # 拒过的那一句不再弹；改了内容才重新问
    card = task.start("reply_review", comment_id=cid, text="改好了，请再看")
    _answer(client, project, card, render=None)
    assert task.done()["ok"]
    assert len(_replies(on)) == 1 and "改好了" in json.dumps(
        reviewinbox.comment_of(share_id, cid), ensure_ascii=False
    )

    card = task.start("share_review")
    assert card.kind == "update" and card.view["title"]
    _show(client, project, card)
    _answer(client, project, card)
    reply = task.done()
    assert reply["ok"] and json.loads(reply["content"])["version"] == 2


def test_link_stopped_while_waiting_sends_nothing(on, project, client, shared):
    share_id, cid = shared
    task = Task(project)
    card = task.start("reply_review", comment_id=cid, text="x")
    reviewshare.revoke(share_id)
    _answer(client, project, card, render=None)
    reply = task.done()
    assert reply["code"] == "changed" and not _replies(on)


def test_waiting_time_is_counted_so_it_can_be_left_out_of_the_task_budget(project):
    card = agentconfirm.Card(kind="reply", view={})
    card.session = SID
    agentconfirm.ask(card, alive=lambda: True, notify=lambda _c: None, timeout=0.5)
    assert card.outcome == agentconfirm.EXPIRED and agentconfirm.waited(SID) >= 0.5


def test_a_declined_card_is_not_shown_again_in_the_same_task(on, project, client):
    task = Task(project)
    card = task.start("share_review", title="t")
    _answer(client, project, card, "no", None)
    assert task.done()["code"] == "declined"
    again = task.send("share_review", "call", {"title": "t"})
    assert again["code"] == "declined" and "already declined" in again["content"]
    assert agentconfirm.current(SID) is None and not on.calls
    # 内容不同照常问
    other = task.start("share_review", title="另一个标题")
    _answer(client, project, other, "no", None)
    assert task.done()["code"] == "declined"


def test_blank_or_overlong_titles_never_reach_a_card(on, project, client):
    task = Task(project)
    for title in ("   ", "长" * (reviewshare.TITLE_MAX + 1)):
        reply = task.send("share_review", "call", {"title": title})
        assert reply["code"] == "bad_arguments" and agentconfirm.current(SID) is None


def test_another_browser_can_only_turn_down_this_one_card(on, project, client, monkeypatch):
    """修复卡那边「别的登录点取消 = 结束整个会话」；助手的确认卡只拒这一次，任务照常、下一张卡照常问。"""
    monkeypatch.setattr(m, "_card_login", lambda: "second")
    task = Task(project, owner="first")
    card = task.start("share_review", title="图一")
    assert _answer(client, project, card).status_code == 403
    assert _answer(client, project, card, "no", None).status_code == 200
    assert task.done()["code"] == "declined" and not on.calls
    assert task.sess["status"] == "running"
    again = task.start("share_review", title="图二")
    _answer(client, project, again, "no", None)
    assert task.done()["code"] == "declined"


def test_only_actions_that_really_happened_are_recorded(on, project, client, shared, monkeypatch):
    """`outward` 是终态「发送了回复 / 更新了审阅链接」的依据：拒绝、发送失败都不许记。"""
    _share_id, cid = shared
    task = Task(project)
    task.start("reply_review", comment_id=cid, text="a")
    _answer(client, project, agentconfirm.current(SID), "no", None)
    assert task.done()["code"] == "declined" and task.context.outward == []

    with monkeypatch.context() as patch:
        patch.setattr(reviewshare, "reply", lambda *_: {"ok": False, "failure": "network"})
        card = task.start("reply_review", comment_id=cid, text="b")
        _answer(client, project, card, render=None)
        assert not task.done()["ok"] and task.context.outward == []

    for text in ("c", "d"):
        card = task.start("reply_review", comment_id=cid, text=text)
        _answer(client, project, card, render=None)
        assert task.done()["ok"]
    card = task.start("share_review")
    _show(client, project, card)
    _answer(client, project, card)
    assert task.done()["ok"]
    assert task.context.outward == ["reply_sent", "review_updated"]


def test_a_new_link_is_recorded_as_created(on, project, client):
    task = Task(project)
    card = task.start("share_review", title="t")
    _show(client, project, card)
    _answer(client, project, card)
    assert task.done()["ok"] and task.context.outward == ["review_shared"]


def test_the_timeout_sentences_name_the_real_timeout():
    """界面那两句写着「超过 10 分钟」：改了 `TIMEOUT_S` 必须同时改十一种语言的文字。"""
    minutes, rest = divmod(int(agentconfirm.TIMEOUT_S), 60)
    assert rest == 0
    files = sorted((Path(__file__).parent.parent / "web/src/i18n/locales").glob("*/ai.json"))
    assert len(files) == 11
    for path in files:
        confirm = json.loads(path.read_text("utf-8"))["confirm"]
        for key in ("nothingSent", "nothingChanged"):
            assert re.search(rf"(?<!\d){minutes}(?!\d)", confirm[key]), (path.parent.name, key)


def _start_history(monkeypatch, tmp_path, project):
    monkeypatch.setattr(ai_history, "DB_PATH", tmp_path / "h.sqlite3")
    ai_history.record_start(
        {
            "id": SID,
            "provider": "builtin",
            "script": "fig_a.py",
            "project": project["figures_dir"],
            "prompt": "p",
        }
    )


def _send_reply(task, client, project, cid):
    card = task.start("reply_review", comment_id=cid, text="改好了")
    _answer(client, project, card, render=None)
    assert task.done()["ok"]


@pytest.mark.parametrize("status", ["failed", "timeout", "cancelled"])
def test_what_was_sent_is_still_reported_when_the_task_does_not_finish(
    on, project, client, shared, monkeypatch, tmp_path, status
):
    """发出去之后任务失败 / 超时 / 被停止：结局与历史行仍带着「发送了回复」。"""
    _start_history(monkeypatch, tmp_path, project)
    task = Task(project)
    task.context.save_outward = lambda items: ai_history.set_outward(SID, items)
    _send_reply(task, client, project, shared[1])
    sess = {"id": SID, "status": status, "diff": "", "changed": False, "transcript": [],
            "refresh": None, "error": None, "od_context": task.context}  # fmt: skip
    ai_bridge._finish_session(sess)  # noqa: SLF001
    assert sess["task"]["outward"] == ["reply_sent"]
    row = ai_history.get(SID)
    assert (row["status"], row["outward"]) == (status, ["reply_sent"])
    assert ai_bridge._restored_task(row)["task"]["outward"] == ["reply_sent"]  # noqa: SLF001


def test_what_was_sent_survives_the_app_quitting_before_the_task_ends(
    on, project, client, shared, monkeypatch, tmp_path
):
    """做成那一刻就落库：没走到收尾、下次启动把行收成 interrupted，仍读得出。"""
    _start_history(monkeypatch, tmp_path, project)
    task = Task(project)
    task.context.save_outward = lambda items: ai_history.set_outward(SID, items)
    _send_reply(task, client, project, shared[1])
    monkeypatch.setattr(ai_history, "OWNER_TOKEN", "next-start")
    assert ai_history.mark_interrupted_running() == 1
    row = ai_history.get(SID)
    assert (row["status"], row["outward"]) == ("interrupted", ["reply_sent"])


def test_retrying_after_a_reply_was_sent_asks_again_and_sends_nothing_by_itself(
    on, project, client, shared
):
    """「重试」= 同一句话开一个新任务：模型再调回复工具也只是出一张新卡。"""
    first = Task(project)
    _send_reply(first, client, project, shared[1])
    sent = len(_replies(on))
    retry = Task(project)
    card = retry.start("reply_review", comment_id=shared[1], text="改好了")
    assert card.kind == "reply" and len(_replies(on)) == sent
    _answer(client, project, card, "no", None)
    assert retry.done()["code"] == "declined" and len(_replies(on)) == sent
